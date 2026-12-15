"""GLib polling is scoped to the visible group page; no periodic clipboard IO."""
from threading import Event, Thread

from gi.repository import GLib

from feed import Schedule, Snapshot, download
from history import now_ms


def revoked(exc):
    return isinstance(exc, ConnectionError) and exc.args == ("relay", 401)


class Exchange:
    def __init__(self, changed, on_revoke):
        self.changed = changed
        self.on_revoke = on_revoke
        self.client = None
        self.snapshot = Snapshot()
        self.status = "idle"
        self.schedule = Schedule()
        self.visible = False
        self.timer = None
        self.flight = None

    def reset(self, client=None):
        self.hide()
        self.client = client
        self.snapshot = Snapshot()
        self.schedule = Schedule()
        self.status = "idle"
        self.changed()

    def hide(self):
        self.visible = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.flight:
            self.flight.set()

    def show(self):
        if not self.client:
            return
        self.visible = True
        self.schedule.request()
        self._arm()

    def prune(self):
        fresh = self.snapshot.fresh(now_ms())
        if fresh is not self.snapshot:
            self.snapshot = fresh
            self.changed()

    def _arm(self):
        if self.visible and not self.flight:
            if self.timer:
                GLib.source_remove(self.timer)
            self.timer = GLib.timeout_add(self.schedule.delay_ms(), self._poll)

    def _poll(self):
        self.timer = None
        if not self.visible or self.flight:
            return
        self.schedule.started()
        self.flight = cancelled = Event()
        client, previous = self.client, self.snapshot
        if self.status == "idle":
            self.status = "loading"
            self.changed()

        def run():
            try:
                result = download(client, previous, cancelled.is_set, now_ms())
            except Exception as exc:
                GLib.idle_add(finish, None, revoked(exc))
            else:
                GLib.idle_add(finish, result, False)

        def finish(snapshot, rejected):
            self.flight = None
            if rejected and self.client is client:
                self.on_revoke()
                return
            if self.client is client and not cancelled.is_set() and self.visible:
                self.schedule.complete(snapshot is not None)
                if snapshot is not None:
                    self.snapshot = snapshot.fresh(now_ms())
                    self.status = "online"
                else:
                    # Preserve the last authenticated view on network failure, not on a 401.
                    self.snapshot = self.snapshot.fresh(now_ms())
                    self.status = "offline"
                self.changed()
            self._arm()

        Thread(target=run, daemon=True).start()
