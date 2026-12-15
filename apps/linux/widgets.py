"""Small native GTK widgets. None of the pasted data is parsed as markup."""
import datetime
from functools import lru_cache
from pathlib import Path
import re

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

def style(widget, name):
    if name:
        widget.get_style_context().add_class(name)
    return widget


def box(vertical=False, spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=spacing)


def label(text, css=None, compact=False):
    widget = Gtk.Label(label=text, xalign=0)
    if compact:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
        widget.set_max_width_chars(24)
        widget.set_single_line_mode(True)
        widget.set_hexpand(True)
    return style(widget, css)


def message(text, css="small"):
    widget = label(text, css)
    widget.set_line_wrap(True)
    widget.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    widget.set_max_width_chars(30)
    widget.set_hexpand(True)
    return widget


@lru_cache(maxsize=24)
def _link_glyph_data(kind, size):
    # Rasterize simple artwork at the actual GTK scale; use native widgets
    # instead of relying on an emoji or the active theme's link icon.
    paths = {
        "web-link-kind": ('<g transform="rotate(-45 12 12)"><path d="M9 8H6a4 4 0 0 0 0 8h3'
                          'm6-8h3a4 4 0 0 1 0 8h-3M8 12H16"/></g>'),
        "open-link-arrow": '<path d="M7 17 17 7m-7 0h7v7"/>',
    }
    source = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
              '<g fill="none" stroke="#E8E4D9" stroke-width="2.1" stroke-linecap="round"'
              ' stroke-linejoin="round">' + paths[kind] + '</g></svg>')
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.set_size(size, size)
    loader.write(source.encode("ascii"))
    loader.close()
    return loader.get_pixbuf()


def link_glyph(kind, size):
    icon = Gtk.Image.new_from_pixbuf(_link_glyph_data(kind, size))
    icon.set_name(kind)
    return icon


def button(text, action, css=None, icon=None, hint=None):
    control = Gtk.Button(label=text) if not icon else Gtk.Button()
    if icon:
        control.add(icon if isinstance(icon, Gtk.Image)
                    else Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
    else:
        control.get_child().set_ellipsize(Pango.EllipsizeMode.END)
    control.get_accessible().set_name(text)
    if hint or icon:
        control.set_tooltip_text(hint or text)
    control.connect("clicked", lambda *_: action())
    return style(control, css)


def stamp(ms):
    try:
        when = datetime.datetime.fromtimestamp(ms / 1000)
    except (OSError, OverflowError, ValueError):
        return "Время неизвестно"
    return when.strftime("%d.%m  %H:%M")


def size_text(n):
    if n < 1024:
        return f"{n} Б"
    return f"{n / 1024:.1f} КиБ" if n < 1048576 else f"{n / 1048576:.1f} МиБ"


def text_preview(clip):
    # Plain Gtk.Label, not markup; avoid decoding megabytes just to paint one row.
    text = " ".join(clip.payload[:512].decode("utf-8", "ignore").split())
    return text[:100] or "Пробельные символы"


def load_style(provider, ratio):
    # GTK scales logical pixels for GDK_SCALE, not an Xfce Xft DPI override.
    source = Path(__file__).with_name("style.css").read_text(encoding="utf-8")
    def scale(match):
        n = int(match.group(1))
        return f"{round(n * ratio) if n > 1 else n}px"
    provider.load_from_data(re.sub(r"(\d+)px", scale, source).encode())


def scaled_image(picture, w, h):
    src = GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(picture.pixels), GdkPixbuf.Colorspace.RGB, True,
        8, *picture.size, picture.size[0] * 4)
    factor = min(1.0, w / src.get_width(), h / src.get_height())
    if factor < 1:
        src = src.scale_simple(max(1, round(src.get_width() * factor)),
                               max(1, round(src.get_height() * factor)),
                               GdkPixbuf.InterpType.BILINEAR)
    return Gtk.Image.new_from_pixbuf(src)


def group_row(entry, ratio, copy, context, open_links):
    row = style(Gtk.ListBoxRow(), "clip")
    row.entry = entry
    line = box(spacing=round(11 * ratio))
    token = style(box(), "token")
    token.set_size_request(round(46 * ratio), round(40 * ratio))
    token.set_valign(Gtk.Align.CENTER)
    token.set_hexpand(False)
    clip = entry.clip
    if entry.thumbnail:
        picture = entry.thumbnail
        title = f"PNG  ·  {picture.width} × {picture.height}"
        symbol = scaled_image(picture, round(43 * ratio), round(36 * ratio))
    else:
        title = text_preview(clip)
        symbol = (link_glyph("web-link-kind", round(20 * ratio)) if entry.links
                  else label("Aa", "mono"))
    symbol.set_halign(Gtk.Align.CENTER)
    symbol.set_hexpand(True)
    token.add(symbol)
    line.add(token)
    info = box(True, round(3 * ratio))
    info.set_valign(Gtk.Align.CENTER)
    info.add(label(title, "title", True))
    info.add(label(f"{stamp(entry.item.created_at)}   ·   {size_text(len(clip.payload))}", "mono", True))
    line.add(info)
    if entry.links:
        arrow = link_glyph("open-link-arrow", round(16 * ratio))
        opener = button("Открыть ссылку", lambda: open_links(row), "copy", arrow,
                        hint="Открыть ссылку · Ctrl+O")
        opener.set_valign(Gtk.Align.CENTER)
        line.add(opener)
    action = button("Скопировать", lambda: copy(clip), "copy", "edit-copy-symbolic",
                    hint="Скопировать · Ctrl+C")
    action.set_valign(Gtk.Align.CENTER)
    line.add(action)
    row.add(line)
    row.get_accessible().set_name(title)

    row.connect("popup-menu", lambda *_: context(row))
    return row


def save_png(path, clip):
    """Atomic replacement at an explicitly confirmed location; do not follow a symlink."""
    import os
    from tempfile import NamedTemporaryFile

    if clip.kind != 2 or not path.is_absolute():
        raise ValueError("PNG destination")
    # Keep temporary bytes on the same filesystem and private, even with a permissive umask.
    temp = NamedTemporaryFile(dir=path.parent, prefix=".buferturn-qa-", delete=False)
    try:
        with temp:
            temp.write(clip.payload)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
