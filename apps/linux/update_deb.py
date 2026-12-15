"""DEB package verification and the only supported installation layout."""
from contextlib import contextmanager
import hashlib
import secrets
import hmac
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import tempfile
import time

from update_identity import (CURRENT_BUILD, CURRENT_VERSION, PUBLIC_KEY_SPKI_BASE64, UPDATE_CHANNEL,
                             UPDATE_MODE, UPDATE_REPO)
from update_meta import (ARCH, MAX_INTEGER, MAX_MANIFEST, PACKAGE, Policy, UpdateError,
                         expected_asset, positive, version)
from update_transport import DigestOffer

LIB_DIR = Path("/usr/lib/buferturn")
HELPER = LIB_DIR / "apply-deb-update"
PKEXEC = Path("/usr/bin/pkexec")
RUN_ROOT = Path("/run/user")
STAGE_PREFIX = "buferturn-update."
STAGE_NAME = re.compile(STAGE_PREFIX.replace(".", r"\.") + r"[a-z0-9_]{8}")
DEB_FILE = "payload.deb"
MANIFEST_FILE = "update.txt"
BUILD_FIELD = "X-Buferturn-Build"
HANDOFF_DIR = "buferturn-verified-update"
SAFE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}


def configured_policy():
    return Policy.configured(UPDATE_MODE, UPDATE_REPO, UPDATE_CHANNEL, CURRENT_VERSION,
                             CURRENT_BUILD, PUBLIC_KEY_SPKI_BASE64)


def how_installed(policy, path, query=sp.run):
    """Never overwrite the separate per-user QA, source or Flatpak launches."""
    try:
        if Path(path).resolve().parent != LIB_DIR:
            return False
        if policy.mode == "github-digest":
            return installed_digest_identity(query) == (policy.current.debian, policy.build)
        return (policy.mode == "github-public" and PKEXEC.is_file() and HELPER.is_file()
                and os.access(PKEXEC, os.X_OK) and os.access(HELPER, os.X_OK)
                and installed_version(query) == policy.current.debian)
    except (OSError, UpdateError):
        return False


def installed_version(query=sp.run):
    try:
        result = query(["/usr/bin/dpkg-query", "--show",
                        "--showformat=${db:Status-Abbrev}\n${Package}\n${Version}\n${Architecture}\n",
                        PACKAGE], stdout=sp.PIPE, stderr=sp.DEVNULL, env=SAFE_ENV, check=True, timeout=8)
        status, name, ver, arch = result.stdout.decode("ascii").splitlines()
        if status != "ii " or name != PACKAGE or arch != ARCH:
            raise UpdateError("not-installed")
        return ver
    except (OSError, ValueError, sp.SubprocessError):
        raise UpdateError("not-installed") from None


def installed_digest_identity(query=sp.run):
    try:
        result = query(["/usr/bin/dpkg-query", "--show",
                        "--showformat=${db:Status-Abbrev}\n${Package}\n${Version}\n${Architecture}\n"
                        "${X-Buferturn-Build}\n", PACKAGE], stdout=sp.PIPE, stderr=sp.DEVNULL,
                       env=SAFE_ENV, check=True, timeout=8)
        status, name, ver, arch, build = result.stdout.decode("ascii").splitlines()
        if status != "ii " or name != PACKAGE or arch != ARCH:
            raise UpdateError("not-installed")
        return ver, positive(build, MAX_INTEGER)
    except (OSError, ValueError, UpdateError, sp.SubprocessError):
        raise UpdateError("not-installed") from None


def deb_metadata(path, meta, run=sp.run, *, current_build=None):
    """Read concrete DEB control fields; never extract or invoke package code."""
    try:
        keys = ["Package", "Version", "Architecture"]
        if current_build is not None:
            keys.append(BUILD_FIELD)
        result = run(["/usr/bin/dpkg-deb", "--field", os.fspath(path), *keys],
                     stdout=sp.PIPE, stderr=sp.DEVNULL, env=SAFE_ENV, check=True, timeout=12)
        lines = result.stdout.decode("ascii").splitlines()
        expected = {"Package": PACKAGE, "Version": meta.ver.debian, "Architecture": ARCH}
        fields = {}
        for line in lines:
            key, sep, value = line.partition(": ")
            if not sep or key not in keys or key in fields:
                raise UpdateError("package")
            fields[key] = value
        build = fields.pop(BUILD_FIELD, None)
        if fields != expected:
            raise UpdateError("package")
        if current_build is not None:
            try:
                build = positive(build, MAX_INTEGER)
            except UpdateError:
                raise UpdateError("package") from None
            if build <= current_build:
                raise UpdateError("not-newer")
        return build
    except (OSError, ValueError, sp.SubprocessError):
        raise UpdateError("package") from None


def copy_verified(src, out, meta, cancelled=lambda: False, progress=lambda *_: None):
    """Cap bytes at verified size plus one, then verify the exact bytes written."""
    done = 0
    digest = hashlib.sha256()
    deadline = time.monotonic() + 180
    while True:
        if cancelled():
            raise UpdateError("cancelled")
        if time.monotonic() > deadline:
            raise UpdateError("offline")
        chunk = src.read(min(65536, meta.size + 1 - done))
        if not chunk:
            break
        done += len(chunk)
        if done > meta.size:
            raise UpdateError("package")
        if out is not None:
            out.write(chunk)
        digest.update(chunk)
        progress(done, meta.size)
    if cancelled():
        raise UpdateError("cancelled")
    if done != meta.size or not hmac.compare_digest(digest.hexdigest(), meta.sha256):
        raise UpdateError("package")
    if out is not None:
        out.flush()
        os.fsync(out.fileno())


def file_exclusive(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def _assert_private(fd, uid, as_directory):
    status = os.fstat(fd)
    good_type = (stat.S_ISDIR if as_directory else stat.S_ISREG)(status.st_mode)
    if not good_type or status.st_uid != uid or status.st_mode & 0o077:
        raise UpdateError("package")
    if not as_directory and status.st_nlink != 1:
        raise UpdateError("package")


def check_runtime(uid, runtime=RUN_ROOT):
    """Open the expected user's private runtime without following a symlink."""
    base_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    d = os.open(runtime, base_flags)
    try:
        s = os.fstat(d)
        if runtime == RUN_ROOT and (s.st_uid != 0 or s.st_mode & 0o022):
            raise UpdateError("package")
        fd = os.open(str(uid), base_flags, dir_fd=d)
        try:
            _assert_private(fd, uid, as_directory=True)
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(d)


@contextmanager
def open_user_stage(uid, name, runtime=RUN_ROOT):
    if type(uid) is not int or uid <= 0 or uid >= 2**32 - 1 or not STAGE_NAME.fullmatch(name):
        raise UpdateError("package")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    top = check_runtime(uid, runtime)
    try:
        fd = os.open(name, flags, dir_fd=top)
        try:
            _assert_private(fd, uid, as_directory=True)
            yield fd
        finally:
            os.close(fd)
    finally:
        os.close(top)


@contextmanager
def read_user_file(dir_fd, name, uid, size_limit):
    if name not in (MANIFEST_FILE, DEB_FILE):
        raise UpdateError("package")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=dir_fd)
    try:
        _assert_private(fd, uid, as_directory=False)
        if not 1 <= os.fstat(fd).st_size <= size_limit:
            raise UpdateError("package")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


def stage_for_client(policy, transport, offer, cancelled, progress, temp_directory):
    """Download only after consent; the explicit build mode decides the evidence."""
    digest = policy.mode == "github-digest"
    if digest:
        if not isinstance(offer, DigestOffer) or not policy.may_offer(offer.meta.ver):
            raise UpdateError("metadata")
        meta = offer.meta
    else:
        meta = policy.verify(offer.manifest)
        if meta != offer.meta:
            raise UpdateError("metadata")
        with file_exclusive(temp_directory / MANIFEST_FILE) as out:
            out.write(offer.manifest)
            out.flush()
            os.fsync(out.fileno())
    deb = temp_directory / DEB_FILE
    with transport.payload(offer.asset_id, meta.size, cancelled) as src, file_exclusive(deb) as dest:
        copy_verified(src, dest, meta, cancelled, progress)
    if digest:
        return deb_metadata(deb, meta, current_build=policy.build)
    return deb_metadata(deb, meta)


@contextmanager
def client_directory(uid=None, runtime=RUN_ROOT):
    uid = os.getuid() if uid is None else uid
    parent_fd = check_runtime(uid, runtime)
    try:
        # The user's runtime has already been checked; root will pin the directory and
        # files again using independent fd-based lookups before touching any package.
        with tempfile.TemporaryDirectory(dir=runtime / str(uid), prefix=STAGE_PREFIX) as temp:
            yield Path(temp)
    finally:
        os.close(parent_fd)


def _handoff_temp(dir_fd):
    name = ".pending-" + secrets.token_hex(12)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(name, flags, 0o600, dir_fd=dir_fd)
    return name, os.fdopen(fd, "wb")


def _clear_stale_handoffs(dir_fd, filename):
    for entry in os.listdir(dir_fd):
        if entry == filename or not entry.startswith("BuferTURN-") or not entry.endswith("-linux-all.deb"):
            continue
        try:
            if expected_asset(version(entry[len("BuferTURN-"):-len("-linux-all.deb")])) == entry:
                os.unlink(entry, dir_fd=dir_fd)
        except (OSError, UpdateError):
            # Nothing outside this app-specific private directory is cleaned.
            pass


def export_digest_deb(offer, folder, current_build, uid=None, runtime=RUN_ROOT):
    """Copy and hash checked bytes into our private runtime for native/manual handoff."""
    if not isinstance(offer, DigestOffer) or offer.meta.asset != expected_asset(offer.meta.ver):
        raise UpdateError("metadata")
    uid = os.getuid() if uid is None else uid
    if not uid or folder != runtime / str(uid) / folder.name:
        raise UpdateError("package")
    filename = offer.meta.asset
    top = check_runtime(uid, runtime)
    try:
        try:
            os.mkdir(HANDOFF_DIR, 0o700, dir_fd=top)
        except FileExistsError:
            pass
        export = os.open(HANDOFF_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=top)
        try:
            _assert_private(export, uid, as_directory=True)
            temporary, out = _handoff_temp(export)
            try:
                with out, open_user_stage(uid, folder.name, runtime) as staged:
                    with read_user_file(staged, DEB_FILE, uid, offer.meta.size) as data:
                        copy_verified(data, out, offer.meta)
                    os.fchmod(out.fileno(), 0o400)
                private = runtime / str(uid) / HANDOFF_DIR
                build = deb_metadata(private / temporary, offer.meta, current_build=current_build)
                os.replace(temporary, filename, src_dir_fd=export, dst_dir_fd=export)
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                with os.fdopen(os.open(filename, flags, dir_fd=export), "rb") as final:
                    _assert_private(final.fileno(), uid, as_directory=False)
                    copy_verified(final, None, offer.meta)
                _clear_stale_handoffs(export, filename)
            finally:
                try:
                    os.unlink(temporary, dir_fd=export)
                except FileNotFoundError:
                    pass
        finally:
            os.close(export)
    finally:
        os.close(top)
    return private / filename, build
