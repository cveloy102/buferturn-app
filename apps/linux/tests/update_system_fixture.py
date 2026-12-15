"""Privileged DEB exercise restricted to a blank disposable GitHub runner."""
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess as sp
import sys
import tempfile

home = Path.home()
if (os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true"
        or os.getenv("BUFER_DISPOSABLE_UPDATE_TEST") != "1" or os.getuid() == 0
        or not str(home).startswith(os.getenv("RUNNER_TEMP", "!") + "/")
        or os.getenv("XDG_RUNTIME_DIR") != str(home) or not os.getenv("DBUS_SESSION_BUS_ADDRESS")
        or os.getenv("XDG_DATA_HOME") != str(home / "data")
        or os.getenv("XDG_CONFIG_HOME") != str(home / "config")):
    raise SystemExit("Requires a blank and explicitly disposable hosted runner/session.")
source = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(source), str(source / "tests")]
from cryptography.hazmat.primitives.asymmetric import rsa
from history import persistent_history, link_path
from preferences import AUTOSTART, autostart_path, set_flag
from sync import Clip, b64, SyncClient
from test_updater import key_pin, signed
from update_deb import (DEB_FILE, HELPER, MANIFEST_FILE, RUN_ROOT, client_directory, file_exclusive,
                        installed_version)
from vault import Vault
import pexpect

PKG = "buferturn"
APP = "/usr/bin/buferturn"
DPKG = "/usr/bin/dpkg"
DEB = "/usr/bin/dpkg-deb"
OLD = "1.0.0-rc.2"
NEW = "1.0.0-rc.3"
FIXTURE_USER = "buferrcfixture"


def run(*args, **kwargs):
    return sp.run(args, check=True, timeout=100, **kwargs)


def sudo(*args):
    return run("/usr/bin/sudo", "-n", *args)


def sha(p):
    return hashlib.sha256(p.read_bytes()).digest()


def build(folder, pin, ver):
    shutil.copytree(source, folder, ignore=shutil.ignore_patterns("dist", "__pycache__", "*.pyc"))
    identity = folder / "update_identity.py"
    before = identity.read_text()
    assert 'UPDATE_MODE = "off"' in before and 'PUBLIC_KEY_SPKI_BASE64 = ""' in before
    identity.write_text(before.replace('UPDATE_MODE = "off"', 'UPDATE_MODE = "github-public"')
                       .replace('PUBLIC_KEY_SPKI_BASE64 = ""', f'PUBLIC_KEY_SPKI_BASE64 = "{pin}"'))
    run(str(folder / "build-deb.sh"), "--candidate", ver.split("-", 1)[1], cwd=folder,
        env={**os.environ, "BUFER_SOURCE_COMMIT": os.environ["GITHUB_SHA"]})
    dist = list((folder / "dist").glob("*.deb"))
    assert len(dist) == 1
    return dist[0]


def wrong_arch(deb, tmp):
    folder = tmp / "metadata-fixture"
    run(DEB, "--raw-extract", str(deb), str(folder))
    control = folder / "DEBIAN/control"
    before = control.read_text()
    assert "\nArchitecture: all\n" in before
    control.write_text(before.replace("\nArchitecture: all\n", "\nArchitecture: amd64\n"))
    modified = tmp / "wrong-arch.deb"
    run(DEB, "--root-owner-group", "--build", str(folder), str(modified))
    return modified.read_bytes()


def try_helper(wire, payload, expect_ok):
    with client_directory() as folder:
        for name, data in ((MANIFEST_FILE, wire), (DEB_FILE, payload)):
            with file_exclusive(folder / name) as out:
                out.write(data)
        # CI is a disposable admin-owned VM, with no user's Polkit GUI agent.
        process = sp.run(["/usr/bin/sudo", "-n", "/usr/bin/env", f"PKEXEC_UID={os.getuid()}",
                          str(HELPER), folder.name], stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=65)
        assert (process.returncode == 0) == expect_ok, process.returncode


AUTH_DRIVER = r"""
# This code runs as the disposable non-root account, never as the package helper.
# Use the platform's separate agent rather than pkexec's affected internal one:
# https://github.com/polkit-org/polkit/issues/686
import os
from pathlib import Path
import re
import select
import subprocess as sp
import sys

if os.geteuid() == 0 or len(sys.argv) != 2 or not re.fullmatch(r"buferturn-update\.[a-f0-9]{8}", sys.argv[1]):
    raise SystemExit("Invalid disposable Polkit invocation")
start_time = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
ready, inherited = os.pipe()
agent = sp.Popen(["/usr/bin/pkttyagent", "--process", f"{os.getpid()},{start_time}",
                  "--notify-fd", str(inherited)], pass_fds=[inherited])
os.close(inherited)
try:
    readable, _, _ = select.select([ready], [], [], 8)
    if not readable or os.read(ready, 1) or agent.poll() is not None:
        raise SystemExit("Unable to register a native unprivileged Polkit agent")
    run = sp.run(["/usr/bin/pkexec", "--disable-internal-agent",
                  "/usr/lib/buferturn/apply-deb-update", sys.argv[1]], stdin=sp.DEVNULL, timeout=35)
    raise SystemExit(run.returncode)
finally:
    os.close(ready)
    if agent.poll() is None:
        agent.terminate()
    try:
        agent.wait(3)
    except sp.TimeoutExpired:
        agent.kill()
        agent.wait()
"""


def native_polkit(stage_folder, wire, package, password, approve):
    """The real system Polkit terminal agent, using a disposable test admin."""
    raw = stage_folder / "prompt-manifest"
    blob = stage_folder / "prompt-package"
    raw.write_bytes(wire)
    blob.write_bytes(package)
    runtime = Path("/run/user") / str(int(sp.check_output(["/usr/bin/id", "-u", FIXTURE_USER])))
    folder = runtime / ("buferturn-update." + secrets.token_hex(4))
    sudo("/usr/bin/install", "-d", "-m", "0700", "-o", FIXTURE_USER, str(runtime))
    sudo("/usr/bin/install", "-d", "-m", "0700", "-o", FIXTURE_USER, str(folder))
    for source_file, target_name in ((raw, MANIFEST_FILE), (blob, DEB_FILE)):
        sudo("/usr/bin/install", "-m", "0600", "-o", FIXTURE_USER, str(source_file), str(folder / target_name))
    fixture_source = stage_folder / "fixture-native-agent.py"
    fixture_source.write_text(AUTH_DRIVER)
    installed_driver = Path("/home") / FIXTURE_USER / "fixture-native-agent.py"
    sudo("/usr/bin/install", "-m", "0644", str(fixture_source), str(installed_driver))
    child = pexpect.spawn("/usr/bin/sudo", [
        "-n", "/usr/sbin/runuser", "-u", FIXTURE_USER, "--",
        "/usr/bin/python3", "-I", str(installed_driver), folder.name,
    ], env={**os.environ, "LANG": "C", "LC_ALL": "C"}, encoding="utf-8", echo=False, timeout=15)
    try:
        outcome = child.expect([r"(?i)password:", r"(?i)choose identity[^\r\n]*:", pexpect.EOF, pexpect.TIMEOUT])
        if outcome == 1:
            number = re.search(r"(?m)^\s*(\d+)\.\s*[^\r\n]*\b" + FIXTURE_USER + r"\b", child.before)
            assert number, "Polkit did not list the assigned fixture administrator"
            child.sendline(number.group(1))
            outcome = child.expect([r"(?i)password:", pexpect.EOF, pexpect.TIMEOUT])
        assert outcome == 0, "Polkit did not present a real password challenge"
        intro = child.before
        if approve:
            child.sendline(password)
        else:
            child.sendcontrol("d")
        observed = child.expect([pexpect.EOF, pexpect.TIMEOUT])
        if observed and not approve:
            child.sendcontrol("c")
            child.expect(pexpect.EOF)
        else:
            assert observed == 0
        tail = child.before
        status = child.wait()
        evidence = (intro + tail).replace(password, "[redacted]")
        flags = [line.strip() for line in evidence.splitlines()
                 if ("AUTHENTICATION " in line or "Error" in line or "authorized" in line or "Authenticating as" in line)]
        print("Native Polkit request phase =", "approve" if approve else "cancel",
              "exit =", status, "signal =", child.signalstatus,
              "installed =", installed_version(), "outcome =", " | ".join(flags)[:500], flush=True)
        child.close()
        assert (status == 0) == approve, "Polkit authorization did not match the selected outcome"
    finally:
        if child.isalive():
            child.close(force=True)



def main():
    assert not Path(APP).exists() and not HELPER.exists(), "not a blank runner"
    assert sp.run(["/usr/bin/dpkg-query", "--show", PKG], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode != 0
    uid = os.getuid()
    runtime = RUN_ROOT / str(uid)
    if not runtime.exists():
        sudo("/usr/bin/install", "-d", "-m", "0700", "-o", str(uid), str(runtime))
    info = runtime.lstat()
    assert stat.S_ISDIR(info.st_mode) and info.st_uid == uid and not info.st_mode & 0o077

    sudo("/usr/sbin/useradd", "--create-home", "--shell", "/bin/bash", "--groups", "sudo", FIXTURE_USER)
    disposable_password = secrets.token_urlsafe(24)
    sp.run(["/usr/bin/sudo", "-n", "/usr/sbin/chpasswd"],
           input=(FIXTURE_USER + ":" + disposable_password + "\n").encode(),
           stdout=sp.DEVNULL, stderr=sp.DEVNULL, check=True, timeout=20)
    sudo("/usr/bin/systemctl", "start", "polkit.service")

    # Invented files in the old namespaces, not any user or server data.
    old_markers = []
    for label in ("buferturn", "buferturn-feed-qa"):
        path = home / "data" / label / "linked.v1"
        path.parent.mkdir(parents=True)
        path.write_bytes(("old synthetic marker: " + label).encode())
        old_markers.append(path)
    assert not link_path().exists()
    old_key_files = [(path, sha(path), path.stat().st_ino) for path in old_markers]
    code = "dt2." + b64(bytes(range(1, 33))) + "." + b64(bytes(range(33, 65)))
    address = "https://example.test/no-requests"
    want = SyncClient(address, code).device_digest
    Vault().save_link(link_path(), address, code)
    h = persistent_history()
    clip = Clip(1, b"synthetic clipboard survives system DEB maintenance")
    h.add(clip)
    set_flag(autostart_path(), AUTOSTART, True)
    profile = old_key_files + [(p, sha(p), p.stat().st_ino) for p in (link_path(), h.path, autostart_path())]

    def unchanged():
        assert all(sha(p) == digest and p.stat().st_ino == inode for p, digest, inode in profile)
        assert Vault().restore_link(link_path()).device_digest == want
        assert persistent_history().records == h.records
        assert clip.payload not in h.path.read_bytes()

    def running(ver):
        assert installed_version() == ver.replace("-", "~", 1)
        assert sp.check_output([APP, "--version"], text=True).strip() == "BuferTURN " + ver
        run("/usr/bin/desktop-file-validate", "/usr/share/applications/io.buferturn.app.desktop")
        unchanged()

    signer = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pin = key_pin(signer)
    with tempfile.TemporaryDirectory(dir=home, prefix="release-fixture-") as folder:
        tmp = Path(folder)
        old, new = build(tmp / "rc2", pin, OLD), build(tmp / "rc3", pin, NEW)
        baseline = sha(old)
        data = new.read_bytes()
        wire = signed(signer, data, ver=NEW, build=9903)
        legacy_qa = Path(os.environ["BUFER_LEGACY_QA_DEB"])
        legacy_rc = Path(os.environ["BUFER_LEGACY_RC_DEB"])
        sudo(DPKG, "--install", str(legacy_qa))
        sudo(DPKG, "--install", str(old))
        running(OLD)
        assert Path("/usr/bin/buferturn-feed-qa").exists()
        run("/usr/bin/desktop-file-validate", "/usr/share/applications/ru.hl100.BuferTurnFeedQA.desktop")
        # Legacy arguments cannot activate the permanent application.
        run(APP, "--autostart", env={**os.environ, "DISPLAY": ""})
        print("Linux RC: clean RC.2 installed side by side with old QA", flush=True)
        sudo(DPKG, "--remove", PKG)
        sudo(DPKG, "--install", str(legacy_rc))
        sudo(DPKG, "--install", str(old))
        running(OLD)
        print("Linux RC: legacy RC.1 system replacement did not consume either earlier profile", flush=True)

        arch = wrong_arch(new, tmp)
        for rejected, payload in (
            (wire.split(b"signature=")[0], data),
            (wire.replace(b"repo=cveloy", b"repo=xcveloy"), data),
            (wire, data[:-1] + bytes([data[-1] ^ 1])),
            (signed(signer, arch, ver=NEW, build=9903), arch),
            (signed(signer, old.read_bytes(), ver=NEW, build=9903), old.read_bytes()),
            (signed(signer, data, ver=OLD, build=9902), data),
        ):
            try_helper(rejected, payload, False)
            running(OLD)
        print("Linux RC fixture: helper refused unsigned, tampered, wrong architecture/version, replay", flush=True)

        native_polkit(tmp, wire, data, disposable_password, approve=False)
        running(OLD)
        native_polkit(tmp, wire, data, disposable_password, approve=True)
        running(NEW)
        print("Linux RC: actual non-root Polkit prompt denied then authenticated; RC.2 → RC.3 profile preserved", flush=True)

        try_helper(signed(signer, old.read_bytes(), ver=OLD, build=9902), old.read_bytes(), False)
        running(NEW)
        assert sha(old) == baseline
        # This explicit sandbox recovery is separate from the updater's no-downgrade path.
        sudo(DPKG, "--force-downgrade", "--install", str(old))
        running(OLD)
        print("Linux RC fixture: automatic downgrade refused, explicit known RC.2 recovery passed", flush=True)


if __name__ == "__main__":
    main()
