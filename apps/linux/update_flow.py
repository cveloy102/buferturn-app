"""Client-side update orchestration. Privilege elevation remains in the OS."""
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile
import stat
import subprocess as sp
import time

from update_deb import (HELPER, PKEXEC, SAFE_ENV, client_directory, configured_policy,
                        export_digest_deb, how_installed, installed_digest_identity,
                        installed_version, stage_for_client)
from update_meta import UpdateError
from update_transport import GitHub, find_offer

AUTO_INTERVAL = 24 * 60 * 60
GDEBI = Path("/usr/bin/gdebi-gtk")
DISPLAY_ENV = ("HOME", "USER", "LOGNAME", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
               "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LANG", "LC_ALL")


@dataclass(frozen=True)
class ManualHandoff:
    path: Path
    opened: bool


def recognized_gdebi(query=sp.run):
    """Accept only the verified distro binary or its exact root-owned Ubuntu symlink."""
    try:
        original = GDEBI.lstat()
        if original.st_uid != 0:
            return False
        files = [GDEBI]
        effective = GDEBI
        if stat.S_ISLNK(original.st_mode):
            # Ubuntu's gdebi package links here. Do not resolve arbitrary symlink chains.
            if os.readlink(GDEBI) != "../share/gdebi/gdebi-gtk":
                return False
            effective = Path("/usr/share/gdebi/gdebi-gtk")
            files.append(effective)
        info = effective.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111:
            return False
        for folder in {parent for item in files for parent in item.parents}:
            status = folder.lstat()
            if status.st_uid != 0 or status.st_mode & 0o022 or not stat.S_ISDIR(status.st_mode):
                return False
        result = query(["/usr/bin/dpkg-query", "--search", *map(str, files)], stdout=sp.PIPE,
                       stderr=sp.DEVNULL, check=True, timeout=5, env=SAFE_ENV)
        owned = [b"gdebi: " + os.fsencode(file) for file in files]
        return sorted(result.stdout.splitlines()) == sorted(owned)
    except (OSError, sp.SubprocessError):
        return False


def launch_debian_frontend(path, recognized=recognized_gdebi, invoke=sp.run):
    if os.geteuid() == 0 or not recognized():
        return False
    env = {key: os.environ[key] for key in DISPLAY_ENV if key in os.environ}
    env["PATH"] = SAFE_ENV["PATH"]
    try:
        # Opening a local file is interactive by default; no app-controlled privilege path.
        result = invoke([str(GDEBI), os.fspath(path)], stdin=sp.DEVNULL, stdout=sp.DEVNULL,
                        stderr=sp.DEVNULL, env=env)
        return result.returncode == 0
    except OSError:
        return False


def launch_system_installer(stage_name):
    env = {k: os.environ[k] for k in DISPLAY_ENV if k in os.environ}
    env["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    # pkexec supplies the real native authorization dialog and its own cleaned root environment.
    try:
        process = sp.run([str(PKEXEC), str(HELPER), stage_name],
                         stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, env=env)
    except OSError:
        raise UpdateError("no-installer") from None
    if process.returncode:
        raise UpdateError("cancelled" if process.returncode in (126, 127) else "install")


def _stamp_path():
    root = Path(os.getenv("XDG_CACHE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".cache"
    return root / "io.buferturn.app/update-checked-v1"


class CheckSchedule:
    def __init__(self, path=None, now=time.time):
        self.path = _stamp_path() if path is None else path
        self.now = now
        self.last = self._load()

    def _load(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or not 1 <= info.st_size <= 16):
                    return 0
                text = file.read(17)
                return int(text) if text.isdigit() else 0
        except (OSError, ValueError):
            return 0

    def due(self):
        return not 0 <= self.now() - self.last < AUTO_INTERVAL

    def started(self):
        self.last = int(self.now())
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            folder = self.path.parent
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                return
            if self.path.is_symlink():
                return
            with tempfile.NamedTemporaryFile(dir=folder, prefix=".update-check-", delete=False) as file:
                name = file.name
                try:
                    file.write(str(self.last).encode("ascii"))
                    file.flush()
                    os.replace(name, self.path)
                finally:
                    Path(name).unlink(missing_ok=True)
        except OSError:
            # Checking cannot depend on a writable XDG cache.
            pass


class UpdateService:
    def __init__(self, policy, transport, launcher=launch_system_installer, directory=client_directory,
                 deb_frontend=launch_debian_frontend, digest_export=export_digest_deb,
                 digest_installed=installed_digest_identity):
        self.policy = policy
        self.transport = transport
        self.launcher = launcher
        self.directory = directory
        self.deb_frontend = deb_frontend
        self.digest_export = digest_export
        self.digest_installed = digest_installed

    @classmethod
    def from_build(cls):
        try:
            policy = configured_policy()
            if not policy or not how_installed(policy, __file__):
                return None
            return cls(policy, GitHub(policy))
        except (UpdateError, OSError):
            return None

    def find(self, cancelled):
        return find_offer(self.policy, self.transport, cancelled)

    def prepare(self, offer, cancelled, progress, folder):
        if self.policy.mode == "github-digest":
            self.revalidate_offer(offer, cancelled)
        return stage_for_client(self.policy, self.transport, offer, cancelled, progress, folder)

    def revalidate_offer(self, offer, cancelled):
        try:
            still_offered = self.find(cancelled)
        except UpdateError as exc:
            if str(exc) in ("metadata", "signature", "not-newer"):
                raise UpdateError("release-changed") from None
            raise
        if still_offered != offer:
            raise UpdateError("release-changed")

    def install(self, offer, folder):
        if self.policy.mode == "github-digest":
            if self.digest_installed() != (self.policy.current.debian, self.policy.build):
                raise UpdateError("not-installed")
            path, build = self.digest_export(offer, folder, self.policy.build)
            if self.digest_installed() != (self.policy.current.debian, self.policy.build):
                raise UpdateError("not-installed")
            opened = self.deb_frontend(path)
            # An installer window or activation alone is not proof of system installation.
            if opened and self.digest_installed() == (offer.meta.ver.debian, build):
                return None
            return ManualHandoff(path, opened)
        if self.policy.mode != "github-public":
            raise UpdateError("metadata")
        # The separate signed, legacy mode keeps its independent root-side verification.
        self.launcher(folder.name)
        if installed_version() != offer.meta.ver.debian:
            raise UpdateError("install")
