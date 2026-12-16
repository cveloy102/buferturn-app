"""Drive the installed GTK controls against an independent synthetic TLS peer."""
from io import BytesIO
import os
from pathlib import Path
import sys
import subprocess as sp
import time
from unittest.mock import patch
from urllib.parse import urlsplit
from PIL import Image

url = os.environ["BUFERTEST_URL"]
if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR") or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS") or not Path(os.environ["SSL_CERT_FILE"]).is_file()
        or urlsplit(url).hostname not in ("127.0.0.1", "::1", "localhost")):
    raise SystemExit("Use server.tests.loopback with tests/gui-relay.sh only")

sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, Gtk, Gdk, GLib
from history import history_path, link_path, unlink_path
from gi.repository import GdkX11
from sync import Clip, SyncClient
from vault import Vault

app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
app.activate()
ui = app.panel
board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)


def wait_for(predicate, desc, timeout=8):
    end = time.monotonic() + timeout
    context = GLib.MainContext.default()
    while not predicate():
        if time.monotonic() > end:
            raise TimeoutError(f"{desc}: {ui.banner.get_text()}")
        context.iteration(False)
        time.sleep(.002)


def flush():
    end = time.monotonic() + .15
    wait_for(lambda: time.monotonic() >= end and not ui.busy, "pending UI operation")


def descendants(widget):
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield child
            yield from descendants(child)


def click(caption):
    button = next(w for w in descendants(ui.body) if isinstance(w, Gtk.Button)
                  and w.get_label() == caption)
    assert button.is_sensitive(), caption
    button.clicked()
    flush()


flush()
peer = SyncClient(url, os.environ["BUFERTEST_CODE"])
assert not ui.client and not ui.rows and not link_path().exists()


def key(stroke):
    xid = str(GdkX11.X11Window.get_xid(ui.window.get_window()))
    sp.run(["xdotool", "windowfocus", "--sync", xid, "key", "--clearmodifiers", stroke],
           check=True, timeout=4)
    flush()


def offer(mime, payload):
    sp.run(["xclip", "-selection", "clipboard", "-t", mime, "-i"],
           check=True, input=payload, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
    flush()


def offered_original(clip):
    if clip.kind == 1:
        assert board.wait_for_text() == clip.payload.decode()
    else:
        pixbuf = board.wait_for_image()
        assert pixbuf.get_width() == 13 and pixbuf.get_height() == 9
        assert bytes(pixbuf.get_pixels()[:4]) == bytes([33, 99, 77, 120])


click("Подключить устройство")
entries = [w for w in descendants(ui.body) if isinstance(w, Gtk.Entry)]
entries[0].set_text(url)
entries[1].set_text(os.environ["BUFERTEST_INVITE"])
assert not entries[1].get_visibility()
click("Подключить устройство")
assert ui.client is not None, ui.banner.get_text()
assert ui.client.device_digest != peer.device_digest
assert Vault().restore_link(link_path()).device_digest == ui.client.device_digest
assert link_path().read_bytes() == b""
wait_for(lambda: ui.exchange.status == "online", "first poll")
assert ui.page == "feed" and not ui.rows
print("Linux: manual invitation entry, activation over HTTPS and Secret Service passed")

png = BytesIO()
Image.new("RGBA", (13, 9), (33, 99, 77, 120)).save(png, format="PNG")
data = (Clip(1, "Синтетический буфер → BuferTURN\n".encode()), Clip(2, png.getvalue()))
for clip in data:
    offer("UTF8_STRING" if clip.kind == 1 else "image/png", clip.payload)
    assert not peer.list_items(), "merely copying must not send"
    key("ctrl+v")
    wait_for(lambda: len(ui.rows) == 1, "paste reaches group")
    received = peer.get(peer.list_items()[0])
    assert received == clip
    for item in peer.list_items():
        peer.delete(item.id)
    # Two equal payloads from the independent peer have different IDs, but one visible row.
    peer.put(clip)
    item_id = peer.put(clip)
    offer("UTF8_STRING", b"unrelated replacement")
    ui.show_page("settings")
    assert not ui.exchange.visible
    ui.show_page("feed")
    wait_for(lambda: ui.rows and ui.rows[0].item.id == item_id, "visible refresh")
    assert board.wait_for_text() == "unrelated replacement", "refresh must not replace data"
    assert len(ui.rows) == 1 and len(ui.exchange.snapshot.entries) == 2
    key("ctrl+c")
    offered_original(clip)
    if clip.kind == 2:
        assert ui.rows[0].thumbnail
        offer("UTF8_STRING", b"do not replace")
        GLib.timeout_add(200, lambda: ui.modal.response(3))
        ui.listbox.emit("row-activated", ui.listbox.get_selected_row())
        assert not ui.modal and board.wait_for_text() == "do not replace"
        # Drive the native file chooser to a new file under the isolated HOME.
        dest = Path.home() / "roundtrip.png"
        def choose():
            ui.modal.set_current_folder(str(dest.parent))
            ui.modal.set_current_name(dest.name)
            GLib.timeout_add(400, lambda: ui.modal.response(Gtk.ResponseType.ACCEPT))
        GLib.timeout_add(300, choose)
        ui.save(clip)
        assert dest.read_bytes() == clip.payload and dest.stat().st_mode & 0o777 == 0o600
        assert board.wait_for_text() == "do not replace"
    ui.remove_remote(clip)
    assert ui.confirming and len(peer.list_items()) == 2
    click("Удалить")
    wait_for(lambda: not ui.rows, "delete all visible duplicates")
    assert not peer.list_items()
print("Linux: X11 Ctrl+V/C, text, transparent PNG, preview/save, independent TLS peer and dedup passed")
assert not history_path().exists(), "QA must not create an offline clipboard archive"

offer("UTF8_STRING", b"ct2.private")
key("ctrl+v")
assert not peer.list_items()
ui.toggle_pause()
assert ui.paused and not ui.exchange.visible
offer("UTF8_STRING", b"never queue this")
key("ctrl+v")
assert not peer.list_items()
ui.toggle_pause()
wait_for(lambda: ui.exchange.flight is None and ui.exchange.timer is not None
         and ui.exchange.schedule.delay_ms() > 9000, "fresh cadence")
record = peer.put(Clip(1, b"visible automatic refresh"))
started = time.monotonic()
wait_for(lambda: ui.rows and ui.rows[0].item.id == record, "automatic refresh", 20)
elapsed = time.monotonic() - started
assert 11 < elapsed < 20, elapsed
print("Linux: visible-only passive refresh after", round(elapsed, 2), "seconds")
ui._hide()
assert not ui.exchange.visible and not ui.exchange.timer
with patch.object(ui.client, "list_items", side_effect=OSError("simulated offline")):
    ui.present()
    wait_for(lambda: ui.exchange.status == "offline", "offline backoff")
    assert ui.rows and ui.exchange.schedule.delay_ms() > 25000
ui._hide()
# Once the connection returns, a fresh open must re-query and show the new
# record without replacing the clipboard or re-sending a local value.
offer("UTF8_STRING", b"unrelated while disconnected")
after = peer.put(Clip(1, b"post-offline record"))
ui.present()
wait_for(lambda: ui.exchange.status == "online" and ui.rows and ui.rows[0].item.id == after,
         "recover after offline")
assert board.wait_for_text() == "unrelated while disconnected"
assert len(peer.list_items()) == 2
peer.delete(after)
print("Linux: immediate real TLS recovery on reopen after simulated outage passed")
ui._hide()
with patch.object(ui.client, "list_items", side_effect=ConnectionError("relay", 401)):
    ui.present()
    wait_for(lambda: not ui.client and not ui.busy, "401 cleanup")
assert not ui.exchange.snapshot.rows and not ui.rows and ui.page == "settings"
assert not link_path().exists() and not unlink_path().exists()
peer.delete(record)
ui.window.destroy()
print("Linux: no capture while paused, offline cache, simulated revocation and key removal passed")
