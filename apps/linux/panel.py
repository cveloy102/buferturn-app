"""BuferTURN · one native GTK group feed. No clipboard monitor or background sync."""
import os
from pathlib import Path
import ssl
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from desktop import read_clipboard, write_clipboard
from exchange import Exchange, revoked
from feed import picture
from history import earlier_profile_exists, link_path, unlink_path
from links import open_link
from preferences import AUTOSTART, PAUSED, autostart_path, managed, pause_path, set_flag
from sync import Enrollment
from tray import Tray, metrics, placement
from update_ui import UpdateView
from vault import Vault
from widgets import (style, box, label, message, button, group_row, load_style,
                     text_preview, scaled_image, save_png)


def failure_text(exc, default):
    # Never show raw exceptions, tokens or endpoints in logs/messages.
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "Сертификат HTTPS не прошёл проверку."
    if isinstance(exc, ConnectionError) and len(exc.args) == 2 and exc.args[0] == "relay":
        return {401: "Неверный код или доступ отозван.",
                404: "Запись уже удалена.",
                413: "Сервер отклонил размер фрагмента.",
                503: "Сервер занят. Повтори позже."}.get(exc.args[1], default)
    return default


LINK_FAILURE = "Не удалось открыть ссылку. Проверьте браузер по умолчанию."


class Panel:
    paused = False

    def __init__(self, app):
        self.app = app
        self.uri_launcher = self._platform_open_uri
        self.client = self.pending = None
        self.paused = pause_path().exists()
        self.pending_restore = link_path().exists()
        # The unsubmitted pair exists only in the two GTK entries, never in settings.
        self.pair_fields = None
        self.exchange = Exchange(self._changed, self._revoked)
        self.busy = False
        self.page = "feed"
        self.confirming = False
        self.modal = None
        self.listbox = None
        self.rows = ()
        self.tray_ready = False
        self.last_hide = 0
        self.visibility_epoch = 0
        self.anchor = (0, 0)
        self.layer = None
        self.window = None
        self.scale = 0
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.x11 = "X11" in Gdk.Display.get_default().__gtype__.name
        self.content = style(box(True), "chrome")
        self.banner = message("")
        self.banner.set_lines(2)
        self.banner.set_ellipsize(Pango.EllipsizeMode.END)
        self.body = box(True)
        self.body.set_vexpand(True)
        self._build_header()
        self.updates = UpdateView(self, getattr(app, "update_service", None), getattr(app, "update_schedule", None))
        self.content.add(self.updates.banner)
        self.content.add(self.body)
        footer = box(True, 3)
        footer.add(self.banner)
        footer.add(label("ЗАШИФРОВАНО · ТОЛЬКО ВАША ГРУППА", "caption", True))
        self.content.add(footer)
        self._new_window()
        self.show_page("feed")
        connection = app.get_dbus_connection()
        if connection:
            try:
                self.tray = Tray(connection, self.toggle, self._set_tray, self.present, self.quit_app)
            except GLib.Error:
                self._set_tray(False)
        GLib.timeout_add_seconds(30, self._expire)
        Gtk.Settings.get_default().connect("notify::gtk-xft-dpi", self._rescale)
        self.app.connect("shutdown", lambda *_: self.exchange.hide())
        self.app.connect("shutdown", lambda *_: self.updates.shutdown())

    def px(self, value):
        return max(1, round(self.scale * value))

    def _build_header(self):
        self.header = box()
        self.brand = box(True)
        self.brand.add(label("[ БУФЕР ОБМЕНА / LINUX ]", "kicker", True))
        word = box(spacing=0)
        word.add(label("BuferTURN", "brand"))
        word.add(style(label("_", "brand"), "accent"))
        self.brand.add(word)
        drag_area = Gtk.EventBox()
        drag_area.set_visible_window(False)
        drag_area.add(self.brand)
        drag_area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        drag_area.connect("button-press-event", self._drag)
        self.header.add(drag_area)
        self.navigation = button("Настройки", self.toggle_settings, hint="Настройки · Ctrl+,")
        self.navigation.set_valign(Gtk.Align.CENTER)
        self.header.add(self.navigation)
        self.close_btn = button("Выйти", self.close, "copy", "window-close-symbolic")
        self.close_btn.set_no_show_all(True)
        self.close_btn.set_valign(Gtk.Align.CENTER)
        self.close_btn.show()
        self.close_btn.get_child().show()
        self.header.add(self.close_btn)
        self.content.add(self.header)

    def _drag(self, widget, event):
        if event.button == 1 and not self.layer and not self.tray_ready:
            self.window.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _new_window(self):
        previous = self.window
        self.minimized = False
        self.window = Gtk.ApplicationWindow(application=self.app, title="BuferTURN")
        win = style(self.window, "bufer")
        win.set_decorated(False)
        win.set_icon_name("io.buferturn.app")
        screen = win.get_screen()
        if screen.is_composited() and screen.get_rgba_visual():
            win.set_visual(screen.get_rgba_visual())
            style(win, "rgba")
        win.set_resizable(False)
        win.set_position(Gtk.WindowPosition.NONE if self.tray_ready else Gtk.WindowPosition.CENTER)
        win.set_skip_taskbar_hint(self.tray_ready)
        win.set_keep_above(self.tray_ready)
        self.layer = None
        if self.tray_ready and not self.x11:
            try:
                gi.require_version("GtkLayerShell", "0.1")
                from gi.repository import GtkLayerShell as ls
                if ls.is_supported() and hasattr(ls, "set_keyboard_mode"):
                    ls.init_for_window(win)
                    ls.set_layer(win, ls.Layer.OVERLAY)
                    ls.set_keyboard_mode(win, ls.KeyboardMode.ON_DEMAND)
                    self.layer = ls
            except (ValueError, ImportError, AttributeError):
                pass
        win.connect("delete-event", self.close)
        win.connect("key-press-event", self._key)
        win.connect("focus-out-event", self._blur)
        win.connect("window-state-event", self._window_state)
        win.connect("notify::scale-factor", self._rescale)
        if previous:
            previous.remove(self.content)
        win.add(self.content)
        self._position()
        if previous:
            if previous.get_visible():
                self.present(*self.anchor)
            previous.destroy()

    def _set_tray(self, ready):
        if self.tray_ready != ready:
            self.tray_ready = ready
            self.close_btn.set_visible(not ready)
            if self.x11:
                # The SNI host often appears just after a regular menu launch.
                # Changing XIDs during startup can make xfwm focus the obsolete
                # window and immediately dismiss its replacement via _blur.
                win = self.window
                win.set_skip_taskbar_hint(ready)
                win.set_keep_above(ready)
                win.set_position(Gtk.WindowPosition.NONE if ready else Gtk.WindowPosition.CENTER)
                self._position()
            else:
                # Wayland layer-shell roles must be chosen before mapping.
                self._new_window()
            if not ready:
                self.startup_fallback()  # Never expose a hidden feed on tray loss.

    def _rescale(self, *args):
        if self.window:
            GLib.idle_add(self._position)

    def _position(self):
        x, y = self.anchor
        if (x, y) == (-1, -1):
            x, y = 0, 0
        win = self.window
        display = win.get_display()
        monitor = None
        if self.tray_ready and (x, y) != (0, 0):
            monitor = display.get_monitor_at_point(x, y)
        elif win.get_window():
            monitor = display.get_monitor_at_window(win.get_window())
        monitor = monitor or display.get_primary_monitor() or display.get_monitor(0)
        if not monitor:
            return
        work = monitor.get_workarea()
        dpi = Gtk.Settings.get_default().get_property("gtk-xft-dpi") / 1024
        w, h, ratio = metrics(work, dpi, monitor.get_scale_factor())
        ratio = max(.75, min(ratio, w / 380, h / 420))
        if self.scale != ratio:
            self.scale = ratio
            load_style(self.css, ratio)
            self.header.set_spacing(self.px(8))
            self.brand.set_spacing(self.px(3))
            self.content.set_spacing(self.px(11))
            self.body.set_spacing(self.px(8))
            self.navigation.set_size_request(self.px(100), -1)
            if self.page == "feed" and self.listbox:
                self._rows(force=True)
        win.set_size_request(w, h)
        if not self.tray_ready:
            return
        if (x, y) == (0, 0):
            x, y = work.x + work.width, work.y
        if self.x11:
            win.move(*placement(x, y, work, w, h))
        elif self.layer:
            ls = self.layer
            ls.set_monitor(win, monitor)
            top = y < work.y + work.height // 2
            left = x < work.x + work.width // 2
            for edge, active in ((ls.Edge.TOP, top), (ls.Edge.LEFT, left),
                                 (ls.Edge.BOTTOM, not top), (ls.Edge.RIGHT, not left)):
                ls.set_anchor(win, edge, active)
                ls.set_margin(win, edge, 6)

    def startup_fallback(self):
        if not self.tray_ready and not self.window.get_visible():
            if self.pair_fields is None:
                self.show_page("welcome")
            self.window.show_all()
            self.window.present()

    def present(self, x=0, y=0):
        self.anchor = (x, y)
        if self.page == "welcome":
            self.show_page("feed")
        self.exchange.prune()
        self._position()
        self.window.show_all()
        self.window.present()
        self.updates.opened()
        if self.pending_restore and not self.busy:
            self.pending_restore = False
            self._open_saved()
        else:
            self._watch()

    def _hide(self, keep_pairing=False):
        self.visibility_epoch += 1
        self.exchange.hide()
        self.window.hide()
        if (self.page != "feed" or self.confirming) and not (keep_pairing and self.pair_fields):
            self.show_page("feed")
        if not self.busy:
            self.status("")

    def toggle(self, x, y):
        if self.modal:
            return
        if self.window.get_visible() and self.tray_ready:
            # Coming back from the app that supplied the other field is not
            # cancellation. A deliberate tray toggle may hide, but not reset it.
            if self.pair_fields and not self.window.is_active():
                self.present(x, y)
            else:
                self._hide(keep_pairing=True)
        elif time.monotonic() - self.last_hide > 0.18:
            self.present(x, y)

    def quit_app(self):
        if not self.updates.blocking_exit():
            self.app.quit()

    def close(self, *args):
        if self.tray_ready:
            self._hide()
        else:
            self.quit_app()
        return True

    def _blur(self, win, event):
        # Do not destroy a dialog or discard pairing fields on a keyring prompt.
        if (win is self.window and win.get_visible() and self.tray_ready
                and not self.modal and self.page == "feed"):
            self.last_hide = time.monotonic()
            self._hide()
        return False

    def toggle_settings(self):
        if self.busy:
            return
        if self.page == "welcome":
            self.present()
        elif self.confirming:
            self.show_page(self.page)
        else:
            self.show_page("settings" if self.page == "feed" else "feed")

    def _key(self, win, event):
        state = event.state & Gtk.accelerator_get_default_mod_mask()
        key = Gdk.keyval_to_lower(event.keyval)
        if key == Gdk.KEY_Escape:
            if self.confirming or self.page == "settings":
                self.toggle_settings()
            else:
                self.close()
            return True
        if state == Gdk.ModifierType.CONTROL_MASK:
            # Keep shortcuts on the same physical keys in Russian layouts.
            if event.group and event.hardware_keycode:
                keymap = Gdk.Keymap.get_for_display(win.get_display())
                result = keymap.translate_keyboard_state(event.hardware_keycode, state, 0)
                if result[0]:
                    key = Gdk.keyval_to_lower(result[1])
            key = {Gdk.KEY_Cyrillic_es: Gdk.KEY_c, Gdk.KEY_Cyrillic_em: Gdk.KEY_v,
                   Gdk.KEY_Cyrillic_shorti: Gdk.KEY_q, Gdk.KEY_Cyrillic_shcha: Gdk.KEY_o, Gdk.KEY_Cyrillic_be: Gdk.KEY_comma}.get(key, key)
            if key == Gdk.KEY_q:
                self.quit_app()
                return True
            if key == Gdk.KEY_comma:
                self.toggle_settings()
                return True
        if self.page != "feed" or self.busy or self.confirming or self.modal:
            return False  # Let the focused settings entry handle its own paste.
        row = self.listbox.get_selected_row()
        if state == Gdk.ModifierType.CONTROL_MASK:
            if key == Gdk.KEY_v:
                self.paste()
            elif key == Gdk.KEY_c and row:
                self.copy(row.entry.clip)
            elif key == Gdk.KEY_o and row and row.entry.links:
                self.choose_link(row, Gtk.get_current_event())
            else:
                return False
            return True
        if not row:
            return False
        if key == Gdk.KEY_Menu or (key == Gdk.KEY_F10 and state == Gdk.ModifierType.SHIFT_MASK):
            return self.context(row)
        if state:
            return False
        if key in (Gdk.KEY_Up, Gdk.KEY_Down):
            idx = max(0, min(len(self.rows) - 1, row.get_index() + (1 if key == Gdk.KEY_Down else -1)))
            target = self.listbox.get_row_at_index(idx)
            self.listbox.select_row(target)
            target.grab_focus()
        elif isinstance(win.get_focus(), Gtk.Button):
            return False
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.copy(row.entry.clip)
        elif key == Gdk.KEY_space and row.entry.thumbnail:
            self.preview(row.entry)
        else:
            return False
        return True

    def _window_state(self, win, event):
        if win is self.window and event.changed_mask & Gdk.WindowState.ICONIFIED:
            self.minimized = bool(event.new_window_state & Gdk.WindowState.ICONIFIED)
            self._watch()
        return False

    def _watch(self):
        if (self.window.get_visible() and not self.minimized and self.page == "feed" and not self.confirming
                and not self.busy and not self.paused and not self.modal and self.client):
            self.exchange.show()
        else:
            self.exchange.hide()

    def _expire(self):
        self.exchange.prune()
        return True

    def status(self, text):
        self.banner.set_text(text)
        self.banner.set_tooltip_text(text or None)
        self.banner.get_accessible().set_name(text)

    def _busy(self, value):
        self.busy = value
        self.navigation.set_sensitive(not value)
        self.body.set_sensitive(not value)
        self._watch()

    def _clear_body(self):
        if self.pair_fields:
            for field in self.pair_fields:
                field.set_text("")
            self.pair_fields = None
        self.visibility_epoch += 1
        self.exchange.hide()
        self.listbox = None
        self.rows = ()
        for child in self.body.get_children():
            child.destroy()
        self.status("")

    def _navigation(self, caption):
        self.navigation.set_label(caption)
        self.navigation.get_child().set_ellipsize(Pango.EllipsizeMode.END)
        self.navigation.get_accessible().set_name(caption)
        self.navigation.set_tooltip_text(caption + (" · Ctrl+," if caption == "Настройки" else " · Esc"))

    def show_page(self, page, note=None):
        self._clear_body()
        self.page = page
        self.confirming = False
        self._navigation("Назад" if page == "settings" else "Настройки")
        if page == "settings":
            self.settings()
        elif page == "feed":
            self._feed()
        elif page == "welcome":
            self.body.add(message("Буфер обмена между устройствами", "headline"))
            self.body.add(message("Здесь нет системного трея. Закрытие панели завершит программу."))
            self.body.add(button("Открыть BuferTURN", self.present, "primary"))
        self.body.show_all()
        self.updates._render()
        if note:
            self.status(note)
        self._watch()

    def _feed(self):
        if self.paused:
            caption, action = "Возобновить обмен", self.toggle_pause
            help_text = "Во время паузы новые записи не передаются."
        elif self.client:
            caption, action = "Вставить из буфера    ↳", self.paste
            help_text = "Вставленное увидят устройства этой группы."
        else:
            caption, action = "Подключить устройство", self.toggle_settings
            help_text = "Один код подключает этот ПК к вашей группе."
        self.primary = button(caption, action, "primary",
                              hint="Отправить текст или PNG в группу · Ctrl+V" if action == self.paste else None)
        self.body.add(self.primary)
        self.body.add(style(label(help_text, "small", True), "help"))
        head = box()
        head.add(label("ЛЕНТА ГРУППЫ", "mono", True))
        self.connection = label("", "small")
        head.add(self.connection)
        self.body.add(head)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_vexpand(True)
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.connect("row-activated", self._activated)
        self.listbox.connect("button-press-event", self._pressed)
        self.empty = message("")
        self.empty.set_justify(Gtk.Justification.CENTER)
        self.empty.set_xalign(.5)
        self.empty.set_valign(Gtk.Align.CENTER)
        self.empty.set_vexpand(True)
        self.empty.show()
        self.listbox.set_placeholder(self.empty)
        self.scroller.add(self.listbox)
        self.body.add(self.scroller)
        self._changed()

    def _pressed(self, view, event):
        # GTK 3 dispatches pointer events to the list's event window, not ListBoxRow.
        row = view.get_row_at_y(int(event.y))
        if not row:
            return False
        if event.button == 3:
            view.select_row(row)
            return self.context(row, event)
        if (event.button == 1 and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS
                and row.entry.clip.kind == 1):
            self.copy(row.entry.clip)
            return True
        return False

    def _activated(self, _listbox, row):
        if row.entry.thumbnail:
            self.preview(row.entry)

    def _changed(self):
        if not self.listbox or self.page != "feed" or self.confirming:
            return
        state = self.exchange.status
        if self.paused:
            status, empty = "Пауза", "Обмен приостановлен."
        elif not self.client:
            status, empty = "Не подключено", "Подключите этот ПК, чтобы видеть общие записи."
        elif state == "online":
            status, empty = "В сети", "Пока нет записей. Вставьте текст или PNG."
        elif state == "offline":
            status, empty = "Нет связи", "Сервер недоступен. Повторим автоматически."
        else:
            status, empty = "Подключение", "Открываем ленту…"
        self.connection.set_text("●  " + status)
        ctx = self.connection.get_style_context()
        for css in ("mint", "warn"):
            ctx.remove_class(css)
        if self.client and not self.paused:
            if state == "online":
                ctx.add_class("mint")
            elif state == "offline":
                ctx.add_class("warn")
        self.empty.set_text(empty)
        self._rows()
        if state == "offline":
            self.status("Нет связи. Показаны сохранённые в памяти записи." if self.rows else "")
        elif self.exchange.snapshot.unreadable:
            self.status("Часть записей не удалось расшифровать или проверить.")
        elif self.banner.get_text().startswith(("Нет связи.", "Часть записей")):
            self.status("")

    def _rows(self, force=False):
        rows = self.exchange.snapshot.rows
        if not force and rows == self.rows:
            return
        selected = self.listbox.get_selected_row()
        focused = selected is not None and selected.has_focus()
        # At the head, follow the newest item. Else preserve the user's selection.
        keep = selected.entry.item.id if selected and (selected.get_index() or focused) else None
        for child in self.listbox.get_children():
            child.destroy()
        self.rows = rows
        current = None
        for entry in rows:
            row = group_row(entry, self.scale, self.copy, self.context, self.choose_link)
            self.listbox.add(row)
            if entry.item.id == keep:
                current = row
        self.listbox.show_all()
        if rows:
            current = current or self.listbox.get_row_at_index(0)
            self.listbox.select_row(current)
            if focused or self.window.get_focus() is self.navigation:
                current.grab_focus()
            if keep is None:
                self.scroller.get_vadjustment().set_value(0)

    def paste(self):
        """One focused gesture is one upload. A delayed or superseded read cannot send."""
        if self.paused or self.busy or self.page != "feed" or self.confirming or self.modal:
            return
        if not self.window.get_visible():
            return
        if not self.client:
            self.show_page("settings")
            return
        client, epoch = self.client, self.visibility_epoch
        self._busy(True)
        self.status("Читаем буфер…")

        def received(clip=None, error=None):
            self._busy(False)
            if (self.visibility_epoch != epoch or self.client is not client or self.paused
                    or not self.window.get_visible()):
                self.status("Вставка отменена.")
                return
            if error or clip is None:
                self.status(error or "Буфер недоступен.")
                return
            self.work("Добавляем в группу…", lambda: client.put(clip),
                      lambda _: self.status("Добавлено в общую ленту."),
                      "Отправка не подтверждена. Проверьте соединение.")

        read_clipboard(received, lambda error: received(error=error))

    def copy(self, clip):
        try:
            write_clipboard(clip)
        except Exception:
            self.status("Буфер недоступен. Повторите копирование.")
            return False
        self.status("Скопировано в буфер")
        if self.tray_ready:
            self._hide()
        return True

    def _platform_open_uri(self, uri):
        return Gtk.show_uri_on_window(self.window, uri, Gtk.get_current_event_time())

    def _active_row(self, row):
        return (self.client and self.page == "feed" and not self.busy and not self.confirming
                and self.window.get_visible() and row.get_parent() is self.listbox)

    def _open_uri(self, row, uri):
        # A stale menu must not act on a different group or a replaced list row.
        if not self._active_row(row) or uri not in row.entry.links:
            return False
        if not open_link(uri, self.uri_launcher):
            self.status(LINK_FAILURE)
            return False
        if self.tray_ready:
            self._hide()
        return True

    def _popup_feed_menu(self, menu, row, event):
        self.modal = menu
        self.exchange.hide()

        def dismissed(*_):
            if self.modal is menu:
                self.modal = None
                self._watch()
            menu.destroy()

        menu.connect("selection-done", dismissed)
        menu.show_all()
        if event and event.type == Gdk.EventType.BUTTON_PRESS:
            menu.popup_at_pointer(event)
        else:
            menu.popup_at_widget(row, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, event)
        return True

    def _link_choices(self, menu, row):
        for number, uri in enumerate(row.entry.links, 1):
            item = Gtk.MenuItem()
            caption = Gtk.Label(label=f"{number}. {uri}", xalign=0)
            caption.set_single_line_mode(True)
            caption.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            caption.set_max_width_chars(54)
            item.add(caption)
            item.connect("activate", lambda _, chosen=uri: self._open_uri(row, chosen))
            menu.append(item)
        return menu

    def choose_link(self, row, event=None):
        if self.modal or not self._active_row(row) or not row.entry.links:
            return False
        if len(row.entry.links) == 1:
            return self._open_uri(row, row.entry.links[0])
        return self._popup_feed_menu(self._link_choices(Gtk.Menu(), row), row,
                                     event or Gtk.get_current_event())

    def context(self, row, event=None):
        if self.modal or self.busy or self.confirming:
            return False
        entry = row.entry
        menu = Gtk.Menu()

        def add(caption, callback):
            item = Gtk.MenuItem.new_with_label(caption)
            item.connect("activate", lambda *_: callback())
            menu.append(item)

        add("Скопировать", lambda: self.copy(entry.clip))
        if len(entry.links) == 1:
            add("Открыть ссылку", lambda: self._open_uri(row, entry.links[0]))
        elif entry.links:
            item = Gtk.MenuItem.new_with_label("Открыть ссылку")
            item.set_submenu(self._link_choices(Gtk.Menu(), row))
            menu.append(item)
        if entry.thumbnail:
            add("Просмотреть", lambda: self.preview(entry))
            add("Сохранить PNG…", lambda: self.save(entry.clip))
        if not self.paused and self.client:
            add("Удалить из группы…", lambda: self.remove_remote(entry.clip))
        return self._popup_feed_menu(menu, row, event or Gtk.get_current_event())

    def remove_remote(self, clip):
        if self.paused or not self.client or self.busy:
            return
        client = self.client
        ids = self.exchange.snapshot.matching(clip)
        if not ids:
            return

        def remove(cancelled):
            for item_id in ids:
                if cancelled.is_cancelled() or self.client is not client:
                    return
                try:
                    client.delete(item_id)
                except ConnectionError as exc:
                    if exc.args != ("relay", 404):
                        raise

        def submit():
            if self.paused or self.client is not client:
                return
            self.show_page("feed")
            self.work("Удаляем…", remove, lambda _: self.status("Удалено из общей ленты."),
                      "Не удалось подтвердить удаление всех копий.", cancel_between=True)

        self.confirm("Удалить из группы?", submit,
                     f"Совпадающих записей: {len(ids)}. Они исчезнут на всех устройствах "
                     "после обновления. Системный буфер и сохранённые файлы останутся.",
                     confirm_label="Удалить")

    def confirm(self, title, action, detail, confirm_label):
        self._clear_body()
        self.confirming = True
        self.updates._render()
        self._navigation("Назад")
        self.body.add(message(title, "headline"))
        self.body.add(message(detail))
        self.body.add(button(confirm_label, action, "primary"))
        cancel = button("Отмена", lambda: self.show_page(self.page))
        self.body.add(cancel)
        self.body.show_all()
        cancel.grab_focus()

    def settings(self):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        form = box(True, self.px(10))
        scroll.add(form)
        self.body.add(scroll)
        form.add(label("СЕРВЕР HTTPS", "mono", True))
        if not self.client and not self.pending and not link_path().exists() and earlier_profile_exists():
            form.add(message("Старый профиль не изменён. Для подключения этой версии нужен новый код."))
        if self.client:
            form.add(label(self.client.address, "title", True))
            form.add(label("ID УСТРОЙСТВА", "mono", True))
            form.add(label(self.client.device_digest[:12], "title", True))
            form.add(message("Отключение удалит ключ с этого ПК. Отзыв доступа выполняется на сервере."))
            form.add(button("Отключить устройство", lambda: self.confirm(
                "Отключить устройство?", self.disconnect,
                "Для следующего подключения понадобится новый код.", "Отключить"), "danger"))
        elif self.pending:
            form.add(label(self.pending.client.address, "title", True))
            form.add(message("Подключение не подтверждено. Можно повторить с тем же кодом."))
            retry = button("Повторить подключение", self._activate_pending, "primary")
            retry.set_sensitive(not self.paused)
            form.add(retry)
            form.add(button("Отменить привязку", self.disconnect))
        elif link_path().exists() or unlink_path().exists():
            form.add(message("Связка ключей закрыта или недоступна."))
            if link_path().exists():
                form.add(button("Открыть связку ключей", self._open_saved, "primary"))
            form.add(button("Забыть подключение", lambda: self.confirm(
                "Удалить сохранённый ключ?", self.disconnect,
                "Понадобится новый код. Остальные устройства не изменятся.", "Забыть"), "danger"))
        else:
            address = Gtk.Entry()
            address.set_placeholder_text("https://…")
            address.set_max_length(2048)
            address.get_accessible().set_name("Адрес HTTPS")
            form.add(address)
            form.add(label("ОДНОРАЗОВЫЙ КОД · ct2", "mono", True))
            code = Gtk.Entry()
            code.get_accessible().set_name("Одноразовый код")
            code.set_visibility(False)
            code.set_max_length(128)
            code.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            code.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
            code.set_placeholder_text("Код для этого устройства")
            form.add(code)
            self.pair_fields = (address, code)
            remember = Gtk.CheckButton.new_with_label("Сохранить ключ в связке Linux")
            remember.set_active(True)
            form.add(remember)

            def submit(*_):
                # Keep the masked invitation for a corrected URL or keyring retry.
                # Successful validation navigates away and _clear_body discards it.
                self.connect(address.get_text().strip(), code.get_text().strip(), remember.get_active())

            activate = button("Подключить устройство", submit, "primary")
            activate.set_sensitive(not self.paused)
            address.connect("activate", lambda *_: code.grab_focus())
            code.connect("activate", submit)
            form.add(activate)
        pause = button("Возобновить обмен" if self.paused else "Приостановить обмен", self.toggle_pause)
        form.add(pause)
        startup = Gtk.CheckButton.new_with_label("Запускать при входе")
        try:
            startup.set_active(managed(autostart_path(), AUTOSTART))
            startup.connect("toggled", self.toggle_autostart)
        except OSError:
            startup.set_sensitive(False)
            startup.set_tooltip_text("Файл автозапуска создан не BuferTURN.")
        form.add(startup)
        self.updates.settings(form)
        if self.tray_ready:
            form.add(button("Выйти из BuferTURN", self.quit_app))

    def toggle_pause(self):
        if self.busy:
            return
        try:
            set_flag(pause_path(), PAUSED, not self.paused)
        except OSError:
            self.status("Не удалось изменить режим. Проверьте права на настройки.")
            return
        self.paused = not self.paused
        self.show_page("feed", "Обмен приостановлен." if self.paused else "Обмен возобновлён.")

    def toggle_autostart(self, check):
        try:
            set_flag(autostart_path(), AUTOSTART, check.get_active())
        except OSError:
            self.show_page("settings", "Не удалось изменить автозапуск.")
            return
        self.status("Автозапуск включён." if check.get_active() else "Автозапуск выключен.")

    def _open_saved(self):
        def loaded(client):
            self.client = client
            self.exchange.reset(client)
            self.show_page("feed")
        self.work("Открываем связку ключей…", lambda token: Vault(token).restore_link(link_path()),
                  loaded, "Проверьте связку ключей в настройках.", keyring=True)

    def _revoked(self):
        # A late 401 must also invalidate an open per-item viewer.
        if self.modal:
            if isinstance(self.modal, Gtk.Menu):
                self.modal.popdown()
            else:
                self.modal.response(Gtk.ResponseType.CANCEL)
        self.disconnect(rejected=True)

    def work(self, pending, operation, success, failure="Проверьте сервер и код доступа.",
             keyring=False, cancel_between=False):
        """Keep transport and keyring work off the GTK loop; discard late callbacks."""
        if self.busy:
            return
        self._busy(True)
        self.status(pending)
        token = Gio.Cancellable.new()

        def release():
            self._busy(False)

        def timeout():
            token.cancel()
            release()
            self.status("Связка ключей не ответила." if keyring else failure)

        timer = GLib.timeout_add_seconds(45 if keyring else 30, timeout)

        def finish(ok, result):
            if token.is_cancelled():
                return
            GLib.source_remove(timer)
            release()
            if ok == "revoked":
                self._revoked()
            elif ok:
                success(result)
            else:
                self.status(result)

        def run():
            try:
                result = operation(token) if keyring or cancel_between else operation()
            except Exception as exc:
                rejected = not keyring and revoked(exc)
                GLib.idle_add(finish, "revoked" if rejected else False, failure_text(exc, failure))
            else:
                GLib.idle_add(finish, True, result)

        threading.Thread(target=run, daemon=True).start()

    def connect(self, address, code, remember=True):
        if self.paused or self.busy or self.client or self.pending:
            return
        try:
            pending = Enrollment(address, code)
        except ValueError:
            self.status("Проверьте адрес HTTPS и одноразовый код ct2.")
            return

        def ready(_=None):
            self.pending = pending
            self._activate_pending()

        if remember:
            def save(token):
                Vault(token).save_link(link_path(), address, pending.credential)

            self.work("Проверяю связку ключей…", save, ready,
                      "Код не использован. Откройте связку ключей или снимите флажок.",
                      keyring=True)
        else:
            self.confirm("Подключить до выхода?", ready,
                         "Ключ останется только в памяти. После выхода понадобится новый "
                         "одноразовый код для этого устройства.", confirm_label="Подключить")

    def _activate_pending(self):
        if self.paused or self.busy or not self.pending:
            return

        def connected(client):
            self.pending = None
            self.client = client
            self.exchange.reset(client)
            self.show_page("feed", "Устройство подключено.")

        self.show_page("settings")
        self.work("Подключаю устройство…", self.pending.activate, connected,
                  "Сервер не ответил. Повторите с тем же кодом.")

    def disconnect(self, rejected=False):
        note = "Обмен отключён"
        if rejected:
            note = ("Доступ отозван. Подключите устройство заново." if self.client
                    else "Код истёк или уже использован. Нужен новый.")
        self.client = self.pending = None
        self.pending_restore = False
        self.exchange.reset()
        try:
            if link_path().exists():
                link_path().replace(unlink_path())
        except OSError:
            self.show_page("settings", "Не удалось отключить сохранённое подключение.")
            return
        page = "settings" if rejected else "feed"
        self.show_page(page, note)
        if unlink_path().exists():
            self.work("Удаляю подключение…", lambda token: Vault(token).forget_link(link_path()),
                      lambda _: self.show_page(page, note),
                      "Связь отключена. Осталось удалить ключ в настройках.", keyring=True)

    def preview(self, entry):
        if not entry.thumbnail or self.busy or self.confirming:
            return
        self.exchange.hide()
        monitor = self.window.get_display().get_monitor_at_window(self.window.get_window())
        work = monitor.get_workarea()
        w = min(work.width - 40, self.px(720))
        h = min(work.height - 60, self.px(540))
        dialog = Gtk.Dialog(title="BuferTURN · PNG", transient_for=self.window, modal=True)
        dialog.set_decorated(False)
        dialog.set_resizable(False)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        style(dialog, "bufer")
        self.modal = dialog
        area = style(box(True, self.px(12)), "chrome")
        area.add(label(f"PNG  ·  {entry.thumbnail.width} × {entry.thumbnail.height}", "mono"))
        stage = style(box(), "image-stage")
        stage.set_size_request(max(160, min(w - 60, self.px(480))), min(h // 2, self.px(320)))
        try:
            image = picture(entry.clip, bounds=(max(80, w - self.px(64)), max(80, h - self.px(148))))
        except Exception:
            dialog.destroy()
            self.modal = None
            self.status("Не удалось открыть PNG.")
            self._watch()
            return
        preview = scaled_image(image, *image.size)
        preview.set_hexpand(True)
        stage.add(preview)
        area.add(stage)
        actions = box(spacing=self.px(8))
        for title, response in (("Скопировать", 1), ("Сохранить PNG…", 2), ("Закрыть", 3)):
            btn = button(title, lambda r=response: dialog.response(r), "primary" if response == 1 else None)
            btn.set_hexpand(True)
            actions.add(btn)
        area.add(actions)
        dialog.get_content_area().add(area)

        def shortcut(_, event):
            if event.state & Gdk.ModifierType.CONTROL_MASK:
                k = Gdk.keyval_to_lower(event.keyval)
                if k in (Gdk.KEY_c, Gdk.KEY_Cyrillic_es):
                    dialog.response(1)
                    return True
                if k in (Gdk.KEY_s, Gdk.KEY_Cyrillic_yeru):
                    dialog.response(2)
                    return True
            return False

        dialog.connect("key-press-event", shortcut)
        try:
            dialog.show_all()
            result = None
            while self.client:
                result = dialog.run()
                if result != 2 or not self.client:
                    break
                self.save(entry.clip, dialog)
        finally:
            dialog.destroy()
            self.modal = None
        if result == 1 and self.client:
            self.copy(entry.clip)
        self._watch()

    def save(self, clip, parent=None):
        self.exchange.hide()
        dialog = Gtk.FileChooserDialog(title="Сохранить PNG", transient_for=parent or self.window,
                                       action=Gtk.FileChooserAction.SAVE, modal=True)
        self.modal = dialog
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Сохранить", Gtk.ResponseType.ACCEPT)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_local_only(True)
        dialog.set_current_name("BuferTURN-" + time.strftime("%Y%m%d-%H%M%S") + ".png")
        fmt = Gtk.FileFilter()
        fmt.set_name("PNG")
        fmt.add_mime_type("image/png")
        dialog.add_filter(fmt)
        try:
            if dialog.run() == Gtk.ResponseType.ACCEPT and self.client:
                path = Path(dialog.get_filename())
                if path.suffix.lower() != ".png":
                    self.status("Для сохранения укажите расширение .png.")
                    return
                save_png(path, clip)
                self.status("PNG сохранён.")
        except (ValueError, TypeError, OSError):
            self.status("Не удалось сохранить PNG.")
        finally:
            dialog.destroy()
            self.modal = parent
            if parent and not self.client:
                parent.response(Gtk.ResponseType.CANCEL)
            self._watch()


def register_fonts():
    """Private Fontconfig application fonts. Never install fonts into the desktop."""
    from ctypes import CDLL, c_char_p, c_int, c_void_p
    from os import fsencode
    try:
        fontconfig = CDLL("libfontconfig.so.1")
        add = fontconfig.FcConfigAppFontAddFile
        add.argtypes, add.restype = [c_void_p, c_char_p], c_int
        for font in Path(__file__).with_name("fonts").glob("*.ttf"):
            add(None, fsencode(font))
    except (OSError, AttributeError):
        pass  # The CSS also has system fallbacks.


class App(Gtk.Application):
    panel = None
    autostart = False
    restart_requested = False

    def do_activate(self):
        if not self.panel:
            register_fonts()
            self.panel = Panel(self)
            if self.autostart:
                GLib.timeout_add(1800, self.panel.startup_fallback)
                return
        self.panel.present()


def main(autostart=False):
    GLib.set_application_name("BuferTURN")
    GLib.set_prgname("buferturn")
    app = App(application_id="io.buferturn.app")
    app.autostart = autostart
    result = app.run(["buferturn"])
    if app.restart_requested:
        # Fixed system launcher; no release string, arbitrary URL or command is evaluated.
        os.execv("/usr/bin/buferturn", ["/usr/bin/buferturn", "--autostart-production"])
    return result
