"""GTK clipboard IO: one explicit action, no PRIMARY selection or background reader."""
from io import BytesIO

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
from PIL import Image

from sync import Clip, MAX_PAYLOAD, is_pairing_material, clean_png

DENIED = {"application/x-keepass", "application/x-secret", "x-kde-cutselection",
          "x-special/gnome-copied-files", "text/uri-list",
          "x-kde-passwordmanagerhint", "application/x-kde-passwordmanagerhint",
          "application/x-keepassxc", "application/x-keepassxc-password"}
TEXT_ATOMS = ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain;charset=UTF-8", "text/plain")
UNAVAILABLE = "Нет доступа к буферу. Активируй панель."
UNSUPPORTED = "Нужен текст или одиночное изображение PNG."
PROTECTED = "Защищённые данные не добавлены."
TOO_LARGE = "Фрагмент больше 5 МиБ."


def pixbuf(clip, thumb=False, scale=1):
    with Image.open(BytesIO(clip.payload), formats=["PNG"]) as source:
        if thumb:
            edge = int(32 * scale)
            source.thumbnail((edge, edge))
        image = source.convert("RGBA")
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB, True,
        8, image.width, image.height, image.width * 4)


def write_clipboard(clip):
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    if not clipboard:
        raise RuntimeError("no clipboard")
    if clip.kind == 1:
        clipboard.set_text(clip.payload.decode("utf-8"), -1)
    else:
        clipboard.set_image(pixbuf(clip))


def read_clipboard(done, failed=None):
    """Acquire one snapshot. Late replies and changes of owner invalidate the read."""
    finished = False
    watch = None
    board = None

    def finish(clip=None, error=UNSUPPORTED):
        nonlocal finished
        if finished:
            return
        finished = True
        GLib.source_remove(timer)
        if watch is not None:
            board.disconnect(watch)
        if clip is None and failed:
            failed(error)
        else:
            done(clip)

    def decode(kind, payload):
        if finished:
            return
        if len(payload) > MAX_PAYLOAD:
            finish(error=TOO_LARGE)
            return
        if kind == 1 and is_pairing_material(payload):
            finish(error=PROTECTED)
            return
        try:
            clip = Clip(kind, clean_png(payload) if kind == 2 else payload)
        except Exception:
            finish()
        else:
            finish(clip)

    def selection_received(board, selection, kind):
        if finished:
            return
        try:
            size = selection.get_length() if selection else -1
            if size > MAX_PAYLOAD:
                finish(error=TOO_LARGE)
            elif size <= 0:
                finish()
            else:
                decode(kind, bytes(selection.get_data()))
        except Exception:
            finish(error=UNAVAILABLE)

    def targets_received(board, atoms, *args):
        if finished:
            return
        try:
            names = {atom.name(): atom for atom in (atoms or [])}
            if not names:
                finish(error=UNAVAILABLE)
            elif DENIED.intersection(name.lower() for name in names):
                finish(error=PROTECTED)
            elif "image/png" in names:
                board.request_contents(names["image/png"], selection_received, 2)
            elif target := next((name for name in TEXT_ATOMS if name in names), None):
                board.request_contents(names[target], selection_received, 1)
            elif names.keys() & {"STRING", "TEXT", "COMPOUND_TEXT"}:
                # Legacy X selections need GTK's character set conversion.
                board.request_text(lambda _, text, *a: decode(1, (text or "").encode("utf-8")))
            else:
                finish()
        except Exception:
            finish(error=UNAVAILABLE)

    timer = GLib.timeout_add_seconds(8, lambda: finish(error="Буфер не ответил. Повтори попытку."))
    try:
        board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        # Disconnect at completion: no background collection and no stale owner metadata.
        watch = board.connect("owner-change", lambda *_: finish(error="Буфер изменился. Повтори."))
        board.request_targets(targets_received)
    except Exception:
        finish(error=UNAVAILABLE)
