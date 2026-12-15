"""Synthetic GTK link controls on the disposable smoke X11 display."""
import os
from pathlib import Path
import subprocess as sp
import sys
import time

if (str(Path.home()) != os.getenv("XDG_RUNTIME_DIR")
        or "xvfb-run." not in os.getenv("XAUTHORITY", "")
        or os.getenv("GDK_BACKEND") != "x11"
        or not os.getenv("DBUS_SESSION_BUS_ADDRESS")):
    raise SystemExit("Use smoke.sh only.")

sys.path.insert(0, str(Path(os.environ["BUFER_TEST_LAUNCHER"]).resolve().parent))
import gi
gi.require_version("GdkX11", "3.0")
from gi.repository import GdkX11
from fixture import connect, example_png
from panel import App, Gtk, Gdk, GLib, LINK_FAILURE
from sync import Clip


def settle(predicate=lambda: False, seconds=.35):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not predicate():
        GLib.MainContext.default().iteration(False)
        time.sleep(.002)


def click(widget, button=1, count=1):
    x, y = widget.translate_coordinates(ui.window, widget.get_allocated_width() // 2,
                                       widget.get_allocated_height() // 2)
    sp.run(["xdotool", "mousemove", "--window", xid, str(x), str(y), "click",
            "--repeat", str(count), "--delay", "70", str(button)], check=True, timeout=4)
    settle()


def key(chord):
    sp.run(["xdotool", "key", chord], check=True, timeout=4)
    settle()


def action(row, name):
    return next((w for w in row.get_child().get_children()
                 if isinstance(w, Gtk.Button) and w.get_accessible().get_name() == name), None)


app = App(application_id="io.buferturn.app")
assert app.register(None) and not app.get_is_remote()
app.activate()
ui = app.panel
settle()
xid = str(GdkX11.X11Window.get_xid(ui.window.get_window()))
sp.run(["xdotool", "windowfocus", "--sync", xid], check=True, timeout=4)
group = connect(ui)
first = "Читать https://example.test/read?a=%2F&b=2#about."
several = "https://first.test/a and (http://second.test/Example_(page))."
unsafe = "file:///sandbox javascript:alert(1) https://allowed.test/%0A"
group.put(example_png())
group.put(Clip(1, "Обычный текст".encode()))
group.put(Clip(1, unsafe.encode()))
group.put(Clip(1, several.encode()))
group.put(Clip(1, first.encode()))
opened = []
ui.uri_launcher = lambda url: opened.append(url) or True
settle(lambda: len(ui.listbox.get_children()) == 5, 5)
single, multiple, denied, plain, png = ui.listbox.get_children()
assert not opened, "rendering or refresh opened a link"

def leading(row):
    return row.get_child().get_children()[0].get_children()[0]

for row in (single, multiple):
    glyph = leading(row)
    assert isinstance(glyph, Gtk.Image) and glyph.get_name() == "web-link-kind"
    assert glyph.get_pixbuf().get_width() == round(20 * ui.scale) and not glyph.get_can_focus()
for row in (denied, plain):
    assert isinstance(leading(row), Gtk.Label) and leading(row).get_text() == "Aa"
    assert action(row, "Открыть ссылку") is None
thumb = leading(png)
assert isinstance(thumb, Gtk.Image) and thumb.get_name() != "web-link-kind"
assert thumb.get_pixbuf().get_width() > 0 and action(png, "Открыть ссылку") is None
clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
clip.set_text("unchanged", -1)
settle()
icon = action(single, "Открыть ссылку")
assert icon is not None and icon.get_visible() and "Ctrl+O" in icon.get_tooltip_text()
assert icon.get_child().get_name() == "open-link-arrow"
assert action(denied, "Открыть ссылку") is None
click(icon)
assert opened == ["https://example.test/read?a=%2F&b=2#about"]
assert clip.wait_for_text() == "unchanged"
click(action(single, "Скопировать"))
assert clip.wait_for_text() == first and len(opened) == 1
ui.listbox.select_row(single)
single.grab_focus()
key("ctrl+o")
assert len(opened) == 2 and opened[0] == opened[1]
clip.set_text("unchanged", -1)
settle()
key("ctrl+c")
assert clip.wait_for_text() == first and len(opened) == 2
click(single.get_child().get_children()[1], count=2)
assert clip.wait_for_text() == first and len(opened) == 2
click(action(multiple, "Открыть ссылку"))
assert len(opened) == 2 and isinstance(ui.modal, Gtk.Menu)
choices = ui.modal.get_children()
assert len(choices) == 2
assert "second.test" in choices[1].get_child().get_text()
menu = ui.modal
_, mx, my = menu.get_window().get_origin()
ox, oy = choices[1].translate_coordinates(menu, choices[1].get_allocated_width() // 2,
                                          choices[1].get_allocated_height() // 2)
sp.run(["xdotool", "mousemove", str(mx + ox), str(my + oy), "click", "1"],
       check=True, timeout=4)
settle()
assert not ui.modal, "choice menu did not close"
assert len(opened) == 3 and opened[-1] == "http://second.test/Example_(page)"
assert clip.wait_for_text() == first
click(single.get_child().get_children()[1], button=3)
item = next(w for w in ui.modal.get_children() if w.get_label() == "Открыть ссылку")
ui.uri_launcher = lambda _: False
item.activate()
settle()
assert ui.banner.get_text() == LINK_FAILURE
assert len(opened) == 3 and len(group.list_items()) == 5
if ui.modal:
    ui.modal.popdown()
ui.window.destroy()
print("Linux: correct Aa/chain/PNG row kinds; explicit GTK link button, Ctrl+O, multiple-choice and context, no browser fallback, copy unchanged passed")
