"""Pointer/keyboard interaction, isolated on Xvfb. No user clipboard or global shortcut."""
import os
from pathlib import Path
import subprocess as sp
import sys
import time

if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR") or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS") or os.getenv("GDK_BACKEND") != "x11"):
    raise SystemExit("Use ./smoke.sh only")
sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, Gtk, Gdk, GLib
from gi.repository import GdkX11
from fixture import connect, example_png
from sync import Clip


def settle(duration=.28):
    end = time.monotonic() + duration
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        context.iteration(False)
        time.sleep(.002)


def click(widget, button=1, count=1):
    x, y = widget.translate_coordinates(ui.window, widget.get_allocated_width() // 2,
                                       widget.get_allocated_height() // 2)
    sp.run(["xdotool", "mousemove", "--window", xid, str(x), str(y), "click",
            "--repeat", str(count), "--delay", "70", str(button)], check=True, timeout=4)
    settle()


app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
app.activate()
ui = app.panel
settle()
xid = str(GdkX11.X11Window.get_xid(ui.window.get_window()))
sp.run(["xdotool", "windowfocus", "--sync", xid], check=True, timeout=4)
settle()
assert ui.empty.get_mapped() and ui.empty.get_allocated_height() > 5, "unpaired instruction missing"
group = connect(ui)
group.put(example_png())
group.put(Clip(1, b"clipboard text"))
settle()
text, picture = ui.listbox.get_children()
assert not ui.empty.get_mapped()
board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
board.set_text("unrelated", -1)
settle()
click(text)
assert board.wait_for_text() == "unrelated", "single text click should just select"
settle()
click(text, count=2)
assert board.wait_for_text() == "clipboard text", "double-click did not copy"
board.set_text("unchanged", -1)
settle()
dialogs = []


def close_dialog():
    if ui.modal:
        dialogs.append(True)
        ui.modal.response(3)


GLib.timeout_add(450, close_dialog)
click(picture)
settle()
assert dialogs and board.wait_for_text() == "unchanged", "preview changed clipboard"
click(picture, button=3)
assert isinstance(ui.modal, Gtk.Menu), "right-click menu"
assert "Сохранить PNG…" in [item.get_label() for item in ui.modal.get_children()]
sp.run(["xdotool", "key", "Escape"], check=True, timeout=3)
settle()
assert not ui.modal
click(picture.get_child().get_children()[-1])
assert board.wait_is_image_available(), "copy button"
assert len(group.list_items()) == 2, "copy must not upload"
ui.window.destroy()
print("Linux: X11 single selection, double-click copy, PNG preview, context menu and copy icon passed")
