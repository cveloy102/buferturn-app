"""Run a real XFCE panel, settings daemon and WM on an isolated Xvfb."""
import os
from pathlib import Path
import subprocess as sp
import time

from gi.repository import Gio, GLib

home = Path.home()
if (str(home) != os.getenv("XDG_RUNTIME_DIR") or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS")
        or home / "config" != Path(os.environ["XDG_CONFIG_HOME"])):
    raise SystemExit("Run via tests/desktops.sh only")

config = home / "config/xfce4/xfconf/xfce-perchannel-xml"
config.mkdir(parents=True, exist_ok=True)
(config / "xsettings.xml").write_text("""
<channel name="xsettings" version="1.0">
  <property name="Xft" type="empty">
    <property name="DPI" type="int" value="156"/>
  </property>
  <property name="Net" type="empty">
    <property name="ThemeName" type="string" value="Adwaita"/>
    <property name="IconThemeName" type="string" value="Adwaita"/>
  </property>
</channel>""")
tray_size = int(os.getenv("BUFER_TEST_TRAY_SIZE", "24"))
assert tray_size in (16, 24)
(config / "xfce4-panel.xml").write_text(f"""
<channel name="xfce4-panel" version="1.0">
 <property name="configver" type="int" value="2"/>
 <property name="panels" type="array">
  <value type="int" value="1"/>
  <property name="panel-1" type="empty">
   <property name="position" type="string" value="p=6;x=0;y=0"/>
   <property name="length" type="uint" value="100"/>
   <property name="position-locked" type="bool" value="true"/>
   <property name="icon-size" type="uint" value="{tray_size}"/>
   <property name="size" type="uint" value="40"/>
   <property name="plugin-ids" type="array">
     <value type="int" value="1"/><value type="int" value="2"/>
   </property>
  </property>
 </property>
 <property name="plugins" type="empty">
  <property name="plugin-1" type="string" value="separator">
    <property name="expand" type="bool" value="true"/>
    <property name="style" type="uint" value="0"/>
  </property>
  <property name="plugin-2" type="string" value="systray">
    <property name="square-icons" type="bool" value="true"/>
    <property name="icon-size" type="int" value="{tray_size}"/>
    <property name="auto-size" type="bool" value="false"/>
  </property>
 </property>
</channel>""")


def wait_for(get, label, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := get():
            return result
        time.sleep(.1)
    raise RuntimeError(label)


def x(*args):
    return sp.run(["xdotool", *args], stdout=sp.PIPE, text=True, timeout=4).stdout.strip()


def window():
    return x("search", "--onlyvisible", "--name", "^BuferTURN$")


def tray(key):
    try:
        result = bus.call_sync("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                               "org.freedesktop.DBus.Properties", "Get",
                               GLib.Variant("(ss)", ("org.kde.StatusNotifierWatcher", key)),
                               None, Gio.DBusCallFlags.NONE, 1500, None)
        return result.unpack()[0]
    except GLib.Error:
        return None


processes = []


def launch(*args):
    process = sp.Popen(args)
    processes.append(process)
    return process


bus = Gio.bus_get_sync(Gio.BusType.SESSION)
try:
    launch("xfsettingsd", "--no-daemon")
    launch("xfwm4", "--compositor=off")
    time.sleep(1)
    launch("xfce4-panel", "--disable-wm-check")
    wait_for(lambda: tray("IsStatusNotifierHostRegistered"), "XFCE tray unavailable")
    launcher = os.environ["BUFER_TEST_LAUNCHER"]
    client = launch(launcher)
    items = wait_for(lambda: tray("RegisteredStatusNotifierItems"), "no SNI registration")
    assert len(items) == 1
    owner, path = items[0].split("/", 1)
    def icon_prop(name):
        return bus.call_sync(owner, "/" + path, "org.freedesktop.DBus.Properties", "Get",
                             GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", name)),
                             None, Gio.DBusCallFlags.NONE, 1500, None).unpack()[0]

    assert not icon_prop("IconName"), "Xfce must use the native-size trial pixmaps"
    pixmaps = {side: bytes(data) for side, h, data in icon_prop("IconPixmap") if side == h}
    assert sorted(pixmaps) == [16, 24, 32, 48]
    pixels = pixmaps[tray_size]
    assert len(pixels) == 4 * tray_size ** 2
    argb = list(zip(*[pixels[i::4] for i in range(4)]))
    light = sum(a > 210 and r > 225 and g > 210 and b > 195 for a, r, g, b in argb)
    red = sum(a > 210 and r > 225 and g < 120 and b < 120 for a, r, g, b in argb)
    assert light > tray_size and red > tray_size, (tray_size, light, red)
    print(f"XFCE tray supplied {tray_size}px pixmap: {light} cream and {red} red opaque pixels")
    time.sleep(.65)
    initial = window().splitlines()
    assert len(initial) == 1, "cold launch vanished or duplicated during Xfce tray registration"
    x("windowactivate", "--sync", initial[0], "key", "Escape")
    wait_for(lambda: not window(), "Escape did not hide the tray panel")
    time.sleep(.3)
    if capture := os.getenv("BUFER_TEST_TRAY_CAPTURE"):
        output = Path(capture).resolve()
        assert output.parent.parent == Path("/tmp") and output.parent.name.startswith("tmp.")
        sp.run(["import", "-window", "root", "-crop", "64x40+1856+0", "+repage", str(output)],
               check=True, timeout=5)
    # This fixture has a 40px bar at the top, exactly one icon, pinned right.
    for offset in (20, 12, 30, 40):
        x("mousemove", str(1920 - offset), "20", "click", "1")
        time.sleep(.45)
        if window():
            break
    wid = wait_for(window, "actual XFCE tray click did not open the panel", 2)
    geometry = dict(line.split("=", 1) for line in x("getwindowgeometry", "--shell", wid).splitlines())
    left, top, width, height = (int(geometry[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
    print("XFCE tray panel at 156 DPI:", left, top, width, height)
    assert 500 <= width <= 700 and 600 <= height <= 900
    assert 40 <= top <= 64 and 0 <= 1920 - left - width <= 20
    x("windowactivate", "--sync", wid, "key", "Escape")
    wait_for(lambda: not window(), "Escape did not hide the panel")
    sp.run([launcher], check=True, timeout=5)
    wid = wait_for(window, "second launch did not present running instance")
    assert len(wid.splitlines()) == 1
    x("windowactivate", "--sync", wid, "key", "ctrl+q")
    assert client.wait(timeout=5) == 0
    print("Linux: virtual Xfce/xfwm4, 156 DPI, real tray click and relaunch passed")
finally:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except sp.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
