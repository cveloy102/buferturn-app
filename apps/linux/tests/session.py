"""A real GTK surface and a simulated D-Bus tray host, no real user session."""
import os
from pathlib import Path
import sys
import subprocess
import time

backend = sys.argv[1]
if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR") or not os.getenv("DBUS_SESSION_BUS_ADDRESS")
        or os.environ["GDK_BACKEND"] != backend
        or (backend == "x11" and "xvfb-run." not in os.getenv("XAUTHORITY", ""))
        or (backend == "wayland" and os.getenv("WAYLAND_DISPLAY") != "wayland-bufer-fixture"
            and os.getenv("WLR_BACKENDS") != "headless")):
    raise SystemExit("Run via smoke.sh only")

sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
from panel import App, Gtk, Gdk, GLib
from gi.repository import Gio
from tray import WATCHER, OBJECT
from sync import Clip
from fixture import connect, example_png
from preferences import autostart_path, pause_path

WATCH_XML = """<node><interface name="org.kde.StatusNotifierWatcher">
 <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
 <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
 <signal name="StatusNotifierHostRegistered"/>
 <signal name="StatusNotifierHostUnregistered"/>
</interface></node>"""


def wait_for(predicate, desc, timeout=4):
    end = time.monotonic() + timeout
    context = GLib.MainContext.default()
    while not predicate():
        if time.monotonic() >= end:
            raise TimeoutError(desc)
        context.iteration(False)
        time.sleep(.002)


def settle():
    end = time.monotonic() + .25
    wait_for(lambda: time.monotonic() >= end, "GTK layout")


def registered(conn, sender, path, interface, method, params, invocation):
    assert params.unpack()[0] == OBJECT
    registrations.append(sender)
    invocation.return_value(None)


def activate(x, y):
    results = []

    def done(conn, result):
        results.append(conn.call_finish(result))

    host.call(registrations[-1], OBJECT, "org.kde.StatusNotifierItem", "Activate",
              GLib.Variant("(ii)", (x, y)), None, Gio.DBusCallFlags.NONE, 2000, None, done)
    wait_for(lambda: results, "tray activation")
    settle()


app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
if "BUFER_TEST_DPI" in os.environ:
    Gtk.Settings.get_default().set_property("gtk-xft-dpi", int(os.environ["BUFER_TEST_DPI"]) * 1024)
app.activate()
ui = app.panel
wait_for(lambda: ui.window.get_mapped(), "fallback panel")
settle()
assert backend.lower() in Gdk.Display.get_default().__gtype__.name.lower()
assert not ui.tray_ready and not ui.window.get_skip_taskbar_hint()
group = connect(ui)
group.put(example_png())
group.put(Clip(1, ("Тест → " + "А" * 2048).encode()))
wait_for(lambda: len(ui.rows) == 2, "initial group rows")
monitor = ui.window.get_display().get_monitor(0)
work = monitor.get_workarea()
for page in ("feed", "settings", "feed"):
    ui.show_page(page)
    settle()
    w, h = ui.window.get_size()
    print(backend, "DPI", os.getenv("BUFER_TEST_DPI", "system"), "scale", ui.window.get_scale_factor(),
          page, w, h, "work area", work.width, work.height)
    assert 300 <= w <= work.width and 240 <= h <= work.height, page

def descendants(widget):
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield child
            yield from descendants(child)


ui.toggle_pause()
assert ui.paused and pause_path().is_relative_to(Path.home()) and pause_path().is_file()
assert ui.rows and not ui.exchange.visible
ui.toggle_pause()
assert not ui.paused and not pause_path().exists()
ui.show_page("settings")
startup = next(w for w in descendants(ui.body) if isinstance(w, Gtk.CheckButton)
               and "Запускать" in w.get_label())
assert not startup.get_active() and not autostart_path().exists()
startup.set_active(True)
assert autostart_path().is_relative_to(Path.home())
launcher = Path(os.environ["BUFER_TEST_LAUNCHER"]).absolute()
user_link = Path.home() / ".local/bin/buferturn"
command = str(user_link) if launcher == user_link else "/usr/bin/buferturn"
assert f"Exec={command} --autostart-production" in autostart_path().read_text().splitlines()
subprocess.run(["desktop-file-validate", str(autostart_path())], check=True, timeout=4)
startup.set_active(False)
assert not autostart_path().exists()
ui.show_page("feed")
print("Linux: explicit pause and isolated XDG autostart toggles passed")

registrations = []
host = Gio.DBusConnection.new_for_address_sync(
    os.environ["DBUS_SESSION_BUS_ADDRESS"],
    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
    None, None)
info = Gio.DBusNodeInfo.new_for_xml(WATCH_XML)
registration = host.register_object("/StatusNotifierWatcher", info.interfaces[0], registered,
                                    lambda *_: GLib.Variant("b", True), None)
fallback = ui.window
owner = Gio.bus_own_name_on_connection(host, WATCHER, Gio.BusNameOwnerFlags.NONE, None, None)
wait_for(lambda: registrations and ui.tray_ready, "tray registration")
settle()
assert ui.window.get_skip_taskbar_hint()
if backend == "x11":
    assert ui.window is fallback, "late tray registration replaced the X11 window"
if backend == "wayland" and os.getenv("WLR_BACKENDS") == "headless":
    assert ui.layer is not None, "Sway must exercise GtkLayerShell"
    print("Linux: GtkLayerShell active")
ui.close()
ui.startup_fallback()
assert not ui.window.get_visible()
assert not ui.exchange.visible
settle()
for top in (True, False):
    x, y = work.x + work.width - 18, work.y + (4 if top else work.height - 4)
    if backend == "x11":
        # Xvfb has no window manager. With PointerRoot focus a pointer left in
        # the previous test window can synthesize focus-out as the new panel
        # moves. Place it on the simulated tray button, like a real activation.
        scale = ui.window.get_scale_factor()
        subprocess.run(["xdotool", "mousemove", str(x * scale), str(y * scale)],
                       check=True, timeout=3)
    activate(x, y)
    assert ui.window.get_mapped(), (top, ui.window.get_visible(), ui.tray_ready, ui.last_hide)
    if backend == "x11":
        x, y = ui.window.get_position()
        w, h = ui.window.get_size()
        assert work.x <= x <= work.x + work.width - w, (x, w)
        expected = work.y + (6 if top else work.height - h - 6)
        assert abs(y - expected) <= 2, (y, expected)
    activate(40, 4)
    assert not ui.window.get_visible()
Gio.bus_unown_name(owner)
wait_for(lambda: not ui.tray_ready and ui.window.get_mapped(), "fallback after tray disappeared")
assert not ui.window.get_skip_taskbar_hint()
assert len(ui.exchange.snapshot.rows) == 2
assert ui.page == "welcome" and not ui.exchange.visible
# The user's flow: paste the masked invitation first, leave the panel to
# copy the address, then return via the tray. No real token, request or file.
from history import link_path
from sync import b64
ui.client = None
ui.exchange.reset()
ui.show_page("settings")
ui._set_tray(True)
settle()
address, code = [w for w in descendants(ui.body) if isinstance(w, Gtk.Entry)]
nonsecret = "ct2." + b64(bytes(range(32))) + "." + b64(bytes(range(32, 64)))
code.set_text(nonsecret)
assert not code.get_visibility()
ui._blur(ui.window, None)
ui.toggle(30, 4)
settle()
if not ui.window.get_visible():
    ui.toggle(30, 4)
    settle()
assert ui.window.get_mapped() and ui.page == "settings"
assert code.get_text() == nonsecret and not code.get_visibility()
address.set_text("http://example.invalid/plaintext")
code.emit("activate")
assert ui.page == "settings" and not ui.busy and not ui.client and not ui.pending
assert code.get_text() == nonsecret and not link_path().exists()
ui.toggle_settings()  # Explicit Back / Esc drops the draft.
assert ui.page == "feed" and not code.get_text() and not address.get_text()
ui.toggle_settings()
assert not any(w.get_text() for w in descendants(ui.body) if isinstance(w, Gtk.Entry))
print("Linux:", backend, "masked pairing draft: blur, tray return, invalid URL and explicit cancel passed")
ui.window.destroy()
host.unregister_object(registration)
host.close_sync(None)
print("Linux:", backend, "GTK fallback, SNI callbacks and host-loss recovery passed")
