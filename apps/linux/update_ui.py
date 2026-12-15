"""Small GTK update notice and explicit two-step installation dialog."""
from dataclasses import dataclass, field
from pathlib import Path
import threading
import time

from gi.repository import GLib, Gtk

from update_deb import LIB_DIR
from update_flow import CheckSchedule, ManualHandoff, UpdateService
from update_identity import CURRENT_VERSION, UPDATE_MODE
from update_meta import UpdateError
from widgets import box, button, label, message, style

ERRORS = {
    "offline": "Не удалось связаться с сервером обновлений. Попробуйте позже.",
    "signature": "Не удалось проверить подпись обновления. Пакет не установлен.",
    "metadata": "Данные обновления не прошли проверку. Пакет не установлен.",
    "unexpected-destination": "Неожиданный адрес загрузки. Установка остановлена.",
    "package": "Пакет не прошёл проверку или не сохранился. Установка остановлена.",
    "not-newer": "Установлена та же версия или более новая.",
    "not-installed": "Системный пакет изменился. Откройте BuferTURN заново.",
    "no-installer": "Системное подтверждение недоступно. Установка не запускалась.",
    "cancelled": "Обновление отменено.",
    "release-changed": "Релиз изменился или больше недоступен. Проверьте обновления заново.",
    "install": "Системная установка не подтверждена. Проверьте пакет перед повтором.",
}
UNKNOWN = "Не удалось закончить обновление."


@dataclass
class Job:
    offer: object
    dlg: Gtk.Dialog
    description: Gtk.Label
    detail: Gtk.Label
    progress: Gtk.ProgressBar
    primary: Gtk.Button
    secondary: Gtk.Button
    phase: str = "offer"
    cancel: threading.Event = field(default_factory=threading.Event)
    allow_install: threading.Event = field(default_factory=threading.Event)
    handoff: threading.Event = field(default_factory=threading.Event)


class UpdateView:
    def __init__(self, panel, service=None, schedule=None):
        self.panel = panel
        self.service = service if service is not None else UpdateService.from_build()
        self.schedule = (schedule or CheckSchedule()) if self.service else None
        self.digest_mode = bool(self.service and getattr(self.service.policy, "mode", "") == "github-digest")
        self.latest = None
        self.checking = None
        self.job = None
        self.applied = None
        self.banner = style(box(), "update-notice")
        self.banner.set_no_show_all(True)
        summary = box(True, 1)
        summary.add(label("Доступно обновление", "title", True))
        self.version = label("", "mono", True)
        summary.add(self.version)
        summary.set_hexpand(True)
        self.banner.add(summary)
        self.banner.add(button("Обновить", self.open_dialog, hint="Посмотреть проверенное обновление"))
        self.banner.hide()

    def _render(self):
        if self.latest and self.applied is None and not self.panel.confirming:
            self.version.set_text(self.latest.meta.ver.original)
            for child in self.banner.get_children():
                child.show_all()
            self.banner.show()
        else:
            self.banner.hide()

    def opened(self):
        self._render()
        if self.service and not self.panel.paused:
            self.check(manual=False)

    def settings(self, form):
        form.add(label("ОБНОВЛЕНИЯ", "mono", True))
        if not self.service:
            form.add(label("Версия " + CURRENT_VERSION, "title", True))
            if Path(__file__).resolve().parent != LIB_DIR:
                info = "Установка только для этого пользователя. Системное обновление здесь не применяется."
            elif UPDATE_MODE == "off":
                info = "Проверка обновлений выключена в этом закрытом кандидате."
            else:
                info = "Проверка обновлений недоступна в этой установке."
            form.add(message(info))
            return
        form.add(label("Версия " + self.service.policy.current.original, "title", True))
        if self.applied:
            form.add(button("Перезапустить BuferTURN", self.restart, "primary"))
        else:
            form.add(button("Проверить обновления", lambda: self.check(manual=True)))
            if self.latest:
                form.add(button("Подробнее об обновлении", self.open_dialog))

    def check(self, manual=False):
        if (not self.service or not self.panel.window.get_visible() or self.job or self.applied
                or self.checking or self.panel.modal or self.panel.confirming):
            return
        if not manual and not self.schedule.due():
            return
        cancel = self.checking = threading.Event()
        if manual:
            self.panel.status("Проверяем обновления…")

        def received(offer, error):
            self.checking = None
            if cancel.is_set():
                return
            self.latest = offer
            self._render()
            if manual:
                if offer:
                    self.panel.status("Обновление найдено.")
                else:
                    self.panel.status(ERRORS.get(error, UNKNOWN) if error else "Новых обновлений нет.")

        def run():
            try:
                self.schedule.started()
                offer = self.service.find(cancel.is_set)
            except Exception as exc:
                GLib.idle_add(received, None, str(exc) if isinstance(exc, UpdateError) else "unknown")
            else:
                GLib.idle_add(received, offer, None)

        threading.Thread(target=run, daemon=True).start()

    def open_dialog(self):
        p = self.panel
        if (not self.latest or self.job or p.modal or p.confirming or p.busy
                or not p.window.get_visible()):
            return
        offer = self.latest
        dlg = style(Gtk.Dialog(title="Обновление BuferTURN", transient_for=p.window, modal=True), "bufer")
        dlg.set_default_size(p.px(370), -1)
        area = style(box(True, p.px(10)), "chrome")
        area.add(label("[ BUFERTURN / ОБНОВЛЕНИЕ ]", "kicker", True))
        title = message("Новая версия " + offer.meta.ver.original, "headline")
        detail = message(f"Сейчас {self.service.policy.current.original} → станет {offer.meta.ver.original}. "
                         "История, связь с устройствами и настройки сохранятся.")
        area.add(title)
        area.add(detail)
        progress = Gtk.ProgressBar()
        progress.set_no_show_all(True)
        progress.get_accessible().set_name("Загрузка обновления")
        area.add(progress)
        controls = box(spacing=p.px(8))
        primary = button("Скачать", lambda: self.advance(), "primary")
        secondary = button("Отмена", lambda: self.dismiss())
        for control in (primary, secondary):
            control.set_hexpand(True)
            controls.add(control)
        area.add(controls)
        dlg.get_content_area().add(area)
        self.job = Job(offer, dlg, title, detail, progress, primary, secondary)
        p.modal = dlg
        p.exchange.hide()
        dlg.connect("delete-event", self._delete)
        dlg.connect("response", lambda _, r: self.dismiss() if r in (
            Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT, Gtk.ResponseType.CLOSE) else None)
        dlg.show_all()
        secondary.grab_focus()

    def _delete(self, *_):
        self.dismiss()
        return True

    def blocking_exit(self):
        return bool(self.job and self.job.phase == "system")

    def dismiss(self):
        job = self.job
        if not job or self.blocking_exit():
            return
        job.cancel.set()
        self.job = None
        if self.panel.modal is job.dlg:
            self.panel.modal = None
        job.dlg.destroy()
        self.panel._watch()

    def advance(self):
        job = self.job
        if not job:
            return
        if job.phase in ("offer", "failed"):
            if job.phase == "failed":
                offer = job.offer
                self.dismiss()
                self.latest = offer
                self.open_dialog()
                job = self.job
                if not job:
                    return
            job.phase = "downloading"
            job.description.set_text("Загрузка обновления")
            job.detail.set_text("Скачаем пакет и сверим SHA-256 с GitHub." if self.digest_mode
                                else "Скачаем пакет и проверим подпись.")
            job.primary.set_sensitive(False)
            job.progress.set_fraction(0)
            job.progress.show()
            threading.Thread(target=self._download, args=(job,), daemon=True).start()
        elif job.phase == "verified":
            job.phase = "rechecking"
            job.primary.set_sensitive(False)
            job.description.set_text("Проверяем доступность релиза")
            job.detail.set_text("После проверки откроется системное подтверждение.")
            job.allow_install.set()
        elif job.phase == "recheck":
            self.dismiss()
            self.check(manual=True)
        elif job.phase == "installed":
            self.restart()
        elif job.phase == "manual":
            self.dismiss()

    def _download(self, job):
        last = 0.0

        def progress(done, total):
            nonlocal last
            now = time.monotonic()
            if done == total or now - last >= .08:
                last = now
                GLib.idle_add(self._progress, job, done / total)

        error = result = None
        try:
            with self.service.directory() as folder:
                self.service.prepare(job.offer, job.cancel.is_set, progress, folder)
                GLib.idle_add(self._verified, job)
                deadline = time.monotonic() + 300
                while not job.allow_install.wait(.1):
                    if job.cancel.is_set() or time.monotonic() >= deadline:
                        raise UpdateError("cancelled")
                if job.cancel.is_set():
                    raise UpdateError("cancelled")
                self.service.revalidate_offer(job.offer, job.cancel.is_set)
                GLib.idle_add(self._system_prompt, job)
                handoff_limit = time.monotonic() + 10
                while not job.handoff.wait(.1):
                    if job.cancel.is_set() or time.monotonic() >= handoff_limit:
                        raise UpdateError("cancelled")
                if not job.cancel.is_set():
                    result = self.service.install(job.offer, folder)
        except Exception as exc:
            error = str(exc) if isinstance(exc, UpdateError) else "unknown"
        GLib.idle_add(self._complete, job, error, result)

    def _system_prompt(self, job):
        if self.job is not job or job.cancel.is_set():
            return
        job.phase = "system"
        job.secondary.set_sensitive(False)
        job.description.set_text("Системная установка")
        job.detail.set_text("Откроем системный установщик или покажем готовый DEB." if self.digest_mode
                            else "Подтвердите установку или откажитесь в системном окне.")
        job.handoff.set()

    def _progress(self, job, current):
        if self.job is job and job.phase == "downloading":
            job.progress.set_fraction(min(1.0, max(0.0, current)))

    def _verified(self, job):
        if self.job is not job or job.cancel.is_set():
            return
        job.phase = "verified"
        job.progress.set_fraction(1)
        job.description.set_text("Пакет проверен")
        evidence = ("SHA-256 совпадает с GitHub. Подтвердите установку отдельно."
                    if self.digest_mode else "Подпись проверена. ОС отдельно запросит разрешение.")
        job.detail.set_text(f"Версия {self.service.policy.current.original} → {job.offer.meta.ver.original}. " + evidence)
        job.primary.set_label("Установить")
        job.primary.get_accessible().set_name("Установить")
        job.primary.set_sensitive(True)
        job.secondary.grab_focus()

    def _complete(self, job, error, result=None):
        if self.job is not job:
            return
        job.secondary.set_sensitive(True)
        job.progress.hide()
        job.primary.set_sensitive(True)
        if error is not None:
            job.phase = "failed"
            job.description.set_text("Обновление не установлено")
            job.detail.set_text(ERRORS.get(error, UNKNOWN))
            if error == "release-changed":
                self.latest = None
                self._render()
                job.primary.set_label("Проверить заново")
                job.primary.get_accessible().set_name("Проверить заново")
                job.phase = "recheck"
            else:
                job.primary.set_label("Повторить")
                job.primary.get_accessible().set_name("Повторить")
            return
        if isinstance(result, ManualHandoff):
            job.phase = "manual"
            job.description.set_text("Установка не подтверждена" if result.opened else "Проверенный DEB готов")
            job.detail.set_text("Откройте файл в системном менеджере пакетов. Без графического "
                                "установщика используйте sudo apt install с полным путём ниже. "
                                "Подтвердите установку сами. Файл доступен до выхода из сеанса:\n\n"
                                + str(result.path))
            job.detail.set_selectable(True)
            job.primary.set_label("Готово")
            job.primary.get_accessible().set_name("Готово")
            return
        self.applied = job.offer.meta.ver.original
        self.latest = None
        self._render()
        job.phase = "installed"
        job.description.set_text("Обновление установлено")
        job.detail.set_text("Чтобы открыть новую версию, перезапустите BuferTURN.")
        job.primary.set_label("Перезапустить")
        job.primary.get_accessible().set_name("Перезапустить")
        job.secondary.set_label("Позже")
        job.secondary.get_accessible().set_name("Позже")
        job.secondary.grab_focus()

    def restart(self):
        if self.applied and not self.blocking_exit():
            self.panel.app.restart_requested = True
            self.panel.app.quit()

    def shutdown(self):
        if self.checking:
            self.checking.set()
        if self.job and not self.blocking_exit():
            self.job.cancel.set()
