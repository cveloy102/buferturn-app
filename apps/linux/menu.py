"""Static DBusMenu for SNI hosts. Never include a preview, address or credential."""
from gi.repository import Gio, GLib

PATH = "/Menu"
PROPERTIES = {
    "Version": ("u", 4), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"),
    "IconThemePath": ("as", []),
}
METHODS = {
    "GetLayout": (["i", "i", "as"], ["u", "(ia{sv}av)"]),
    "GetGroupProperties": (["ai", "as"], ["a(ia{sv})"]),
    "GetProperty": (["i", "s"], ["v"]),
    "Event": (["i", "s", "v", "u"], []),
    "EventGroup": (["a(isvu)"], ["ai"]),
    "AboutToShow": (["i"], ["b"]),
    "AboutToShowGroup": (["ai"], ["ai", "ai"]),
}
XML = '<node><interface name="com.canonical.dbusmenu">' + "".join(
    f'<property name="{name}" type="{kind}" access="read"/>'
    for name, (kind, _) in PROPERTIES.items()
) + "".join(
    f'<method name="{name}">' +
    "".join(f'<arg type="{t}" direction="in"/>' for t in inputs) +
    "".join(f'<arg type="{t}" direction="out"/>' for t in outputs) + '</method>'
    for name, (inputs, outputs) in METHODS.items()
) + '</interface></node>'

ITEMS = {
    0: {"children-display": GLib.Variant("s", "submenu")},
    1: {"label": GLib.Variant("s", "Открыть BuferTURN")},
    2: {"label": GLib.Variant("s", "Выйти")},
}


def fields(item, names):
    return {key: value for key, value in ITEMS[item].items() if not names or key in names}


class TrayMenu:
    def __init__(self, connection, show, quit_app):
        self.actions = {1: show, 2: quit_app}
        self.info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.registration = connection.register_object(
            PATH, self.info.interfaces[0], self._call, self._get, None)

    @staticmethod
    def _get(conn, sender, path, interface, name):
        return GLib.Variant(*PROPERTIES[name])

    def _call(self, conn, sender, path, interface, method, params, invocation):
        args = params.unpack()
        try:
            if method == "GetLayout":
                parent, depth, names = args
                children = []
                if parent == 0 and depth != 0:
                    children = [GLib.Variant("(ia{sv}av)", (i, fields(i, names), []))
                                for i in self.actions]
                reply = (1, (parent, fields(parent, names), children))
            elif method == "GetGroupProperties":
                ids, names = args
                reply = ([(i, fields(i, names)) for i in (ids or ITEMS) if i in ITEMS],)
            elif method == "GetProperty":
                reply = (ITEMS[args[0]][args[1]],)
            elif method == "AboutToShow":
                reply = (False,)
            elif method == "AboutToShowGroup":
                reply = ([], [i for i in args[0] if i not in ITEMS])
            else:
                events = [args] if method == "Event" else args[0]
                errors = []
                for item, name, _, _ in events:
                    if item not in ITEMS:
                        errors.append(item)
                    elif name == "clicked" and item in self.actions:
                        GLib.idle_add(self.actions[item])
                reply = (errors,) if method == "EventGroup" else ()
            signature = "(" + "".join(METHODS[method][1]) + ")"
            invocation.return_value(GLib.Variant(signature, reply))
        except KeyError:
            invocation.return_dbus_error("com.canonical.dbusmenu.UnknownItem", "No such menu entry")
