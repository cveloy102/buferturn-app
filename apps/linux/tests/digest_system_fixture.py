"""Real DEB packages and Secret Service, only on a disposable hosted Linux runner."""
import base64
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import time

home = Path.home()
source = Path(__file__).resolve().parents[1]
probe = sys.argv[1:2] == ["--probe-gdebi"]
if (os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or os.environ.get("BUFER_DISPOSABLE_DIGEST_TEST") != "1"
        or not home.is_relative_to(Path(os.environ["RUNNER_TEMP"]))
        or os.environ.get("XDG_RUNTIME_DIR") != str(home)
        or (probe and ("xvfb-run." not in os.environ.get("XAUTHORITY", "") or len(sys.argv) != 3))
        or (not probe and os.environ.get("DISPLAY")) or os.environ.get("WAYLAND_DISPLAY")
        or os.getuid() == 0 or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")):
    raise SystemExit("Hosted fixture required; never run on a connected user computer")

APP = "/usr/bin/buferturn"
LIB = Path("/usr/lib/buferturn")
ACTION = Path("/usr/share/polkit-1/actions/io.buferturn.app.install-update.policy")
OLD = "1.0.0-rc.2"
NEW = "1.0.0-rc.3"
UID = os.getuid()


def run(*args):
    return sp.check_output(args, timeout=60, stderr=sp.STDOUT)


def apt_install(package):
    # Explicit separate OS install in the VM; this is not called by BuferTURN.
    try:
        # APT's archive reader still needs to acquire an explicit local path; --no-download
        # incorrectly drops that path on Ubuntu. Disable repository lists instead.
        run("/usr/bin/sudo", "-n", "/usr/bin/apt-get", "-o", "Dir::Etc::sourcelist=/dev/null",
            "-o", "Dir::Etc::sourceparts=-", "--no-install-recommends",
            "--yes", "install", str(package))
    except sp.CalledProcessError as exc:
        raise RuntimeError(exc.output.decode("utf-8", errors="replace")) from None


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def probe_gdebi(path):
    sys.path.insert(0, str(LIB))
    from update_flow import launch_debian_frontend

    # App's normal launcher with a probe that deliberately never clicks Install.
    def observe(args, **kwargs):
        child = sp.Popen(args, **kwargs)
        try:
            expiry = time.monotonic() + 15
            while child.poll() is None and time.monotonic() < expiry:
                search = sp.run(["/usr/bin/xdotool", "search", "--onlyvisible", "--pid", str(child.pid)],
                                capture_output=True, text=True, timeout=2)
                for window in search.stdout.splitlines():
                    title = run("/usr/bin/xdotool", "getwindowname", window).decode().lower()
                    if any(key in title for key in ("buferturn", "package installer", "gdebi")):
                        print("Linux GitHub digest: native GDebi window opened with explicit action; no install clicked")
                        return sp.CompletedProcess(args, 0)
                time.sleep(.2)
            raise AssertionError(f"Native GDebi window not observed (exit={child.poll()})")
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)

    assert launch_debian_frontend(path, invoke=observe)


def main():
    dist = source / "dist/github-digest"
    baseline = dist / f"BuferTURN-{OLD}-linux-all.deb"
    target = dist / f"BuferTURN-{NEW}-linux-all.deb"
    apt_install(baseline)
    assert not (LIB / "apply-deb-update").exists() and not ACTION.exists()
    sys.path.insert(0, str(LIB))
    from update_deb import client_directory, export_digest_deb, installed_digest_identity
    from update_flow import ManualHandoff, UpdateService, recognized_gdebi
    from history import persistent_history, link_path
    from preferences import AUTOSTART, autostart_path, set_flag
    from sync import Clip, SyncClient
    from vault import Vault

    # Make source tests available only after importing the installed app-side modules.
    sys.path.insert(1, str(source / "tests"))
    from test_digest_updater import FakeTransport, release

    service = UpdateService.from_build()
    assert service and service.policy.mode == "github-digest" and service.policy.build == 9902
    assert installed_digest_identity() == ("1.0.0~rc.2", 9902)
    assert recognized_gdebi(), "Expected the distro-owned native installer to be discoverable"
    assert run(APP, "--version").decode().strip() == "BuferTURN " + OLD
    run("/usr/bin/desktop-file-validate", "/usr/share/applications/io.buferturn.app.desktop")

    code = "dt2." + b64(bytes(range(1, 33))) + "." + b64(bytes(range(33, 65)))
    url = "https://example.invalid/local-fixture-do-not-connect"
    expected = SyncClient(url, code).device_digest
    Vault().save_link(link_path(), url, code)
    history = persistent_history()
    clip = Clip(1, b"synthetic digest-only package upgrade fixture")
    history.add(clip)
    set_flag(autostart_path(), AUTOSTART, True)
    markers = [(p, sha(p), p.stat().st_ino) for p in (link_path(), history.path, autostart_path())]

    runtime = home / "private-runtime"
    (runtime / str(UID)).mkdir(parents=True, mode=0o700)
    payload = target.read_bytes()
    service.transport = FakeTransport([release(NEW, data=payload)], b"", payload)
    service.directory = lambda: client_directory(UID, runtime)
    service.digest_export = lambda offer, directory, build: export_digest_deb(offer, directory, build, UID, runtime)
    # This is a headless VM; prove fallback returns a verified file without sudo.
    service.deb_frontend = lambda _: False
    offered = service.find(lambda: False)
    with service.directory() as stage:
        service.prepare(offered, lambda: False, lambda *_: None, stage)
        service.revalidate_offer(offered, lambda: False)
        handoff = service.install(offered, stage)
    assert isinstance(handoff, ManualHandoff) and not handoff.opened
    assert sha(handoff.path) == sha(target)
    assert installed_digest_identity() == ("1.0.0~rc.2", 9902), "The app must not install itself"
    print("Linux GitHub digest: RC.2 clean install, real dpkg-owned GDebi detected, fallback produces verified RC.3 DEB")
    gui_error = None
    try:
        outcome = run("/usr/bin/xvfb-run", "-a", "/usr/bin/python3", "-I", str(Path(__file__).resolve()),
                      "--probe-gdebi", str(handoff.path))
    except sp.CalledProcessError as exc:
        gui_error = exc.output.decode("utf-8", errors="replace")
    else:
        print(outcome.decode().strip())
    assert installed_digest_identity() == ("1.0.0~rc.2", 9902), "Opening GDebi must not install"

    apt_install(handoff.path)
    assert installed_digest_identity() == ("1.0.0~rc.3", 9903)
    assert run(APP, "--version").decode().strip() == "BuferTURN " + NEW
    assert all(sha(p) == digest and p.stat().st_ino == inode for p, digest, inode in markers)
    assert Vault().restore_link(link_path()).device_digest == expected
    assert persistent_history().records == history.records and clip.payload not in history.path.read_bytes()
    assert not (LIB / "apply-deb-update").exists() and not ACTION.exists()
    run("/usr/bin/desktop-file-validate", "/usr/share/applications/io.buferturn.app.desktop")
    print("Linux GitHub digest: manual platform apt RC.2 -> RC.3, original Secret Service, launcher and encrypted history preserved")
    if gui_error is not None:
        raise RuntimeError(gui_error)


if __name__ == "__main__":
    if probe:
        probe_gdebi(Path(sys.argv[2]))
    else:
        main()
