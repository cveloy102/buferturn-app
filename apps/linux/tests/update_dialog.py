"""Native GTK dialog validation with an in-memory transport and fake installer."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR")
        or os.getenv("GDK_BACKEND") != "x11"
        or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS")):
    raise SystemExit("Use the isolated smoke.sh session")
sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, GLib
from update_flow import ManualHandoff
from update_meta import UpdateError, version


def until(predicate, seconds=4):
    due = time.monotonic() + seconds
    while time.monotonic() < due:
        if outcome := predicate():
            return outcome
        GLib.MainContext.default().iteration(False)
        time.sleep(.002)
    raise AssertionError("GTK updater state transition not observed")


class FixtureService:
    def __init__(self):
        self.policy = SimpleNamespace(current=version("1.0.0-feed.qa.4"), mode=(
            "github-digest" if os.getenv("BUFER_DIGEST_GTK_FIXTURE") else "github-public"))
        self.offer = SimpleNamespace(meta=SimpleNamespace(ver=version("1.0.0-feed.qa.5")))
        self.exit_state = None
        self.calls = []
        self.waiting = threading.Event()

    def find(self, cancelled):
        self.calls.append("check")
        return self.offer

    @contextmanager
    def directory(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
            yield Path(folder)

    def prepare(self, offer, cancelled, progress, path):
        assert offer is self.offer and path.is_relative_to(Path.home())
        self.calls.append("download")
        progress(100, 100)

    def revalidate_offer(self, offer, cancelled):
        self.calls.append("recheck")
        if self.exit_state == "withdrawn":
            raise UpdateError("release-changed")
        if self.exit_state == "hold":
            self.waiting.set()
            cut = time.monotonic() + 3
            while not cancelled() and time.monotonic() < cut:
                time.sleep(.02)
            assert cancelled()
            raise UpdateError("cancelled")

    def install(self, offer, path):
        assert path.is_dir()
        self.calls.append("system-confirmation")
        if self.exit_state == "denied":
            raise UpdateError("cancelled")
        if self.exit_state == "manual":
            return ManualHandoff(Path.home() / "BuferTURN-fixture.deb", False)
        self.calls.append("installed")


class Schedule:
    checked = False

    def due(self):
        return not self.checked

    def started(self):
        self.checked = True


app = App(application_id="io.buferturn.app")
service = FixtureService()
app.update_service, app.update_schedule = service, Schedule()
assert app.register(None) and not app.get_is_remote()
with patch("panel.Tray"):
    app.activate()
view = app.panel.updates
until(lambda: view.latest and view.banner.get_visible())
assert service.calls == ["check"]
assert any(getattr(w, "get_label", lambda: None)() == "Обновить" for w in view.banner.get_children())

view.open_dialog()
assert view.job.phase == "offer"
view.job.secondary.clicked()
assert service.calls == ["check"] and not view.job


def ready(previous_failure=False):
    if not previous_failure:
        view.open_dialog()
    view.job.primary.clicked()
    until(lambda: view.job.phase == "verified")


ready()
assert service.calls == ["check", "download"]
view.job.secondary.clicked()
assert not view.job and "system-confirmation" not in service.calls

service.exit_state = "hold"
ready()
view.job.primary.clicked()
until(service.waiting.is_set)
assert view.job.secondary.get_sensitive()
view.job.secondary.clicked()
assert not view.job and "system-confirmation" not in service.calls

service.exit_state = "withdrawn"
ready()
view.job.primary.clicked()
until(lambda: view.job.phase == "recheck")
assert not view.latest and not view.banner.get_visible()
assert "system-confirmation" not in service.calls
view.job.primary.clicked()
until(lambda: view.latest and view.banner.get_visible())

service.exit_state = "denied"
ready()
view.job.primary.clicked()
until(lambda: view.job.phase == "failed")
assert service.calls[-2:] == ["recheck", "system-confirmation"] and "installed" not in service.calls

if view.digest_mode:
    service.exit_state = "manual"
    ready(previous_failure=True)
    assert "SHA-256" in view.job.detail.get_text()
    view.job.primary.clicked()
    until(lambda: view.job.phase == "manual")
    assert not view.applied and "BuferTURN-fixture.deb" in view.job.detail.get_text()
    assert "sudo apt install" in view.job.detail.get_text()
    assert view.job.detail.get_selectable()
    view.job.primary.clicked()
    assert not view.job
    service.exit_state = None
    ready()
else:
    service.exit_state = None
    ready(previous_failure=True)
view.job.primary.clicked()
until(lambda: view.job.phase == "installed")
assert service.calls[-3:] == ["recheck", "system-confirmation", "installed"]
assert not view.banner.get_visible() and view.applied == "1.0.0-feed.qa.5"
view.dismiss()
app.panel.window.destroy()
print("GTK updater: available notice, explicit download/install, decline, revoked release, and completion passed")
