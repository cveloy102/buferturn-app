"""A StatusNotifierItem without clipboard data or network-facing interfaces."""
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, GdkPixbuf, Gtk

from menu import PATH, TrayMenu

WATCHER = "org.kde.StatusNotifierWatcher"
OBJECT = "/StatusNotifierItem"
PROPS = {
    "Category": ("s", "ApplicationStatus"),
    "Id": ("s", "buferturn"),
    "Title": ("s", "BuferTURN"),
    "Status": ("s", "Active"),
    "IconName": ("s", "edit-paste"),
    "IconPixmap": ("a(iiay)", []),
    "ItemIsMenu": ("b", False),
    "Menu": ("o", PATH),
    "WindowId": ("u", 0),
    "ToolTip": ("(sa(iiay)ss)", ("edit-paste", [], "BuferTURN", "Открыть буфер обмена")),
}
XML = """<node><interface name="org.kde.StatusNotifierItem">""" + "".join(
    f'<property name="{k}" type="{kind}" access="read"/>' for k, (kind, _) in PROPS.items()
) + "".join(
    f'<method name="{m}"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>'
    for m in ("Activate", "SecondaryActivate", "ContextMenu")
) + """<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
</interface></node>"""


def metrics(work, dpi, monitor_scale):
    """GDK already scales logical pixels; only compensate extra text DPI (e.g. Xfce)."""
    ratio = max(1.0, min(2.0, dpi / 96 / max(1, monitor_scale)))
    return (min(round(420 * ratio), max(1, work.width - 12)),
            min(round(520 * ratio), max(1, work.height - 12)), ratio)


def placement(x, y, work, width, height):
    """Clamp to the logical workarea, also on negative-origin and vertical monitors."""
    gap_x = min(6, max(0, (work.width - width) // 2))
    gap_y = min(6, max(0, (work.height - height) // 2))
    left, top = work.x + gap_x, work.y + gap_y
    right = work.x + work.width - gap_x - width
    bottom = work.y + work.height - gap_y - height
    return max(left, min(right, x - width // 2)), (
        top if y < work.y + work.height // 2 else max(top, bottom)
    )


def tray_properties():
    """SNI expects network-order ARGB, not GdkPixbuf's RGBA."""
    properties = PROPS.copy()
    icon = "io.buferturn.app"
    theme = Gtk.IconTheme.get_default()
    if theme and theme.has_icon(icon):
        properties["IconName"] = ("s", icon)
        properties["ToolTip"] = ("(sa(iiay)ss)", (icon, [], "BuferTURN", "Открыть буфер обмена"))
    local = Path(__file__).resolve().parent
    trial = local / "icons/qa-copies-tray.svg"
    path = trial if trial.is_file() else local / (icon + ".svg")
    if not path.is_file():
        path = local.parents[1] / "share/icons/hicolor/scalable/apps" / (icon + ".svg")
    if path.is_file():
        try:
            variants = []
            for side in (16, 24, 32, 48):
                png = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), side, side, True)
                src = png.get_pixels()
                if png.get_n_channels() == 4 and len(src) == side * side * 4:
                    argb = bytearray(len(src))
                    for target, source in enumerate((3, 0, 1, 2)):
                        argb[target::4] = src[source::4]
                    variants.append((side, side, bytes(argb)))
            properties["IconPixmap"] = ("a(iiay)", variants)
            if variants and path == trial:
                # The stock-size pixmaps show the larger glyph, not a rescaled dock icon.
                properties["IconName"] = ("s", "")
                properties["ToolTip"] = ("(sa(iiay)ss)", ("", variants, "BuferTURN", "Открыть буфер обмена"))
        except GLib.Error:
            pass  # The host can still use the standard theme name.
    return properties


class Tray:
    def __init__(self, connection, on_click, on_state, show, quit_app):
        self.on_click, self.on_state = on_click, on_state
        self.proxy = self.owner = None
        self.properties = tray_properties()
        self.menu = TrayMenu(connection, show, quit_app)
        self.info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.registration = connection.register_object(
            OBJECT, self.info.interfaces[0], self._call, self._get, None)
        self.watch = Gio.bus_watch_name_on_connection(
            connection, WATCHER, Gio.BusNameWatcherFlags.NONE, self._found, self._lost)

    def _get(self, conn, sender, path, interface, name):
        return GLib.Variant(*self.properties[name])

    def _call(self, conn, sender, path, interface, method, params, invocation):
        invocation.return_value(None)
        if method != "Scroll":
            self.on_click(*params.unpack())

    def _found(self, conn, name, owner):
        self.owner = owner
        Gio.DBusProxy.new(conn, Gio.DBusProxyFlags.NONE, None, owner, "/StatusNotifierWatcher",
                          WATCHER, None, self._ready, owner)

    def _lost(self, *args):
        self.owner = self.proxy = None
        self.on_state(False)

    def _ready(self, conn, result, owner):
        try:
            proxy = Gio.DBusProxy.new_finish(result)
            if owner != self.owner:
                return
            self.proxy = proxy
            proxy.call("RegisterStatusNotifierItem", GLib.Variant("(s)", (OBJECT,)),
                       Gio.DBusCallFlags.NONE, 3000, None, self._registered)
        except GLib.Error:
            if self.owner == owner:
                self.on_state(False)

    def _registered(self, proxy, result):
        try:
            proxy.call_finish(result)
        except GLib.Error:
            if proxy is self.proxy:
                self.on_state(False)
            return
        if proxy is self.proxy:
            proxy.connect("g-properties-changed", self._state)
            proxy.connect("g-signal", self._signal)
            self._state(proxy)

    def _signal(self, proxy, sender, name, args):
        if proxy is self.proxy and name in ("StatusNotifierHostRegistered",
                                            "StatusNotifierHostUnregistered"):
            self.on_state(name == "StatusNotifierHostRegistered")

    def _state(self, proxy, *args):
        if args and "IsStatusNotifierHostRegistered" not in args[0].unpack() and (
                "IsStatusNotifierHostRegistered" not in args[1]):
            return
        if proxy is self.proxy:
            active = proxy.get_cached_property("IsStatusNotifierHostRegistered")
            self.on_state(bool(active and active.unpack()))
