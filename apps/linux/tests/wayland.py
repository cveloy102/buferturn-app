"""Exercise GTK selection ownership against a compositor with a virtual input seat."""
from io import BytesIO
import os
from pathlib import Path
import subprocess as sp
import sys
import time

from PIL import Image

if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR") or not os.getenv("DBUS_SESSION_BUS_ADDRESS")
        or os.getenv("WLR_BACKENDS") != "headless"
        or not os.getenv("WAYLAND_DISPLAY", "").startswith("wayland-")
        or not os.getenv("SWAYSOCK", "").startswith(str(Path.home()) + "/sway-ipc.")):
    raise SystemExit("Run via tests/desktops.sh only")

sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, Gtk, Gdk, GLib
from fixture import connect

app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
app.activate()
ui = app.panel
assert not ui.x11
group = connect(ui)
clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)


def wait_for(predicate, desc, timeout=5):
    end = time.monotonic() + timeout
    context = GLib.MainContext.default()
    while not predicate():
        if time.monotonic() > end:
            raise TimeoutError(f"{desc}; active={ui.window.is_active()}, "
                               f"records={len(ui.rows)}, status={ui.banner.get_text()}")
        context.iteration(False)
        time.sleep(.002)


def run(args, data=None, capture=False):
    # The GTK main loop must run while wl-paste requests data and wtype owns the seat.
    with sp.Popen(args, stdin=sp.PIPE if data else None, stdout=sp.PIPE if capture else sp.DEVNULL) as cmd:
        if data:
            cmd.stdin.write(data)
            cmd.stdin.close()
        try:
            wait_for(lambda: cmd.poll() is not None, args[0])
            assert cmd.returncode == 0, args[0]
            if capture:
                return cmd.stdout.read()
        finally:
            if cmd.poll() is None:
                cmd.kill()


def select(mime, data):
    run(["wl-copy", "--type", mime], data)
    # Dispatch the owner change before asking GTK to fetch a new offer.
    end = time.monotonic() + .15
    wait_for(lambda: time.monotonic() >= end, "Wayland offer dispatch")
    if mime == "image/png":
        wait_for(clipboard.wait_is_image_available, "Wayland image ownership")
    else:
        wait_for(lambda: clipboard.wait_for_text() == data.decode(), "Wayland text ownership")


def read(mime):
    return run(["wl-paste", "--no-newline", "--type", mime], capture=True)


def key(stroke):
    wait_for(ui.window.is_active, "Wayland focus")
    run(["wtype", "-s", "120", "-M", "ctrl", "-s", "40", "-k", stroke,
         "-s", "40", "-m", "ctrl", "-s", "120"])


# Headless Sway starts with no keyboard. Attach a virtual one before asserting focus.
wait_for(ui.window.get_mapped, "Wayland surface")
run(["wtype", "-s", "100", "-k", "Shift_L", "-s", "100"])
text = "Синтетический буфер → BuferTURN\n".encode()
target = "text/plain;charset=utf-8"
select(target, text)
key("v")
wait_for(lambda: len(ui.rows) == 1, "Wayland feed import")
select(target, b"temporary")
key("c")
wait_for(lambda: ui.banner.get_text() == "Скопировано в буфер", "Wayland text copy")
assert read(target) == text, "Wayland text round trip"
png = BytesIO()
Image.new("RGBA", (13, 9), (33, 99, 77, 120)).save(png, format="PNG")
select("image/png", png.getvalue())
key("v")
wait_for(lambda: len(ui.rows) == 2, "Wayland PNG import")
select(target, b"temporary")
key("c")
wait_for(lambda: ui.banner.get_text() == "Скопировано в буфер", "Wayland image copy")
with Image.open(BytesIO(read("image/png"))) as result:
    assert result.size == (13, 9)
    assert result.convert("RGBA").getpixel((0, 0)) == (33, 99, 77, 120)
ui.window.destroy()
print("Linux: virtual Sway/Wayland clipboard text and transparent PNG round trips passed")
