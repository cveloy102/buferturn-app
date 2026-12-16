"""Generate only synthetic native-window samples, never desktop screenshots."""
import os
from pathlib import Path
import sys
import subprocess
import time
from unittest.mock import patch

if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR") or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS") or os.getenv("GDK_BACKEND") != "x11"):
    raise SystemExit("Use tests/capture.sh only")
sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, Gtk, Gdk, GLib
from fixture import connect, example_png
from sync import Clip


def settle():
    end = time.monotonic() + .36
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        context.iteration(False)
        time.sleep(.002)


def capture(name, window=None):
    win = window or ui.window
    w, h = win.get_size()
    surface = Gdk.pixbuf_get_from_window(win.get_window(), 0, 0, w, h)
    path = Path(sys.argv[1]) / (name + "-" + os.environ["BUFER_TEST_DPI"] + ".png")
    surface.savev(str(path), "png", [], [])
    print("GTK synthetic", name, w, h, flush=True)
    if not window:
        assert (w, h) == win.get_size_request(), (name, w, h, win.get_size_request())
        assert not ui.close_btn.get_visible()
        assert not ui.navigation.get_child().get_layout().is_ellipsized(), name
        if ui.listbox:
            assert not ui.primary.get_child().get_layout().is_ellipsized(), name
            assert not ui.body.get_children()[1].get_layout().is_ellipsized(), name


app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(os.environ["BUFER_TEST_DPI"]) * 1024)
# No WM owns focus on this disposable Xvfb. Drop PointerRoot away from
# the central fallback window before it moves to the tray corner: otherwise
# X synthesizes a focus-out, unlike the real Xfce tray fixture.
subprocess.run(["xdotool", "mousemove", "8", "8"], check=True, timeout=3)
with patch("panel.Tray"):
    app.activate()  # Keep the mock host stable while taking tray-mode samples.
ui = app.panel
ui._set_tray(True)
settle()
assert ui.empty.get_mapped() and ui.tray_ready
capture("unpaired")
ui.show_page("settings")
settle()
capture("pairing")
group = connect(ui)
group.put(example_png())
group.put(Clip(1, "Тестовая запись · Linux QA".encode()))
group.put(Clip(1, "Тестовая запись · другое устройство".encode()))
settle()
assert len(ui.rows) == 3, ui.exchange.status
capture("feed")
examples = connect(ui)
examples.put(example_png())
examples.put(Clip(1, "Обычная текстовая заметка".encode()))
examples.put(Clip(1, "Документация: https://example.com/guide".encode()))
settle()
assert len(ui.rows) == 3 and sum(bool(row.links) for row in ui.rows) == 1
capture("link-types")
font = ui.brand.get_children()[1].get_children()[0]
print("Title font:", font.get_layout().get_context().get_font_description().to_string())
ui.show_page("settings")
settle()
capture("settings")
ui.show_page("feed")
settle()


def viewer():
    try:
        capture("preview", ui.modal)
    finally:
        ui.modal.response(3)


GLib.timeout_add(350, viewer)
ui.preview(ui.rows[2])
ui.window.destroy()
