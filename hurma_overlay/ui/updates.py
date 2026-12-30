"""Consent-first update UI. Network and installer verification never run on the Qt thread."""
import sys
from threading import Event, Thread
from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressDialog, QPushButton, QVBoxLayout,
)
from .. import __version__, updater
from ..config import save_settings

RELEASES = updater.RELEASES


class UpdatePanel(QFrame):
    quit_for_setup = pyqtSignal()
    _completed = pyqtSignal(str, object, str)
    _progress = pyqtSignal(int)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.frozen = bool(getattr(sys, "frozen", False))
        self.installed = updater.is_installed()
        self.setObjectName("glassRow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.addWidget(QLabel(f"Обновления FreeAgent · v{__version__}"))
        self.auto = QCheckBox("Проверять обновления при запуске и каждые 6 часов")
        self.auto.setChecked(settings.auto_check_updates)
        self.auto.setVisible(self.frozen)
        layout.addWidget(self.auto)
        controls = QHBoxLayout()
        self.check_button = QPushButton("Проверить обновления")
        self.check_button.clicked.connect(lambda: self.check(manual=True))
        controls.addWidget(self.check_button)
        releases = QPushButton("Релизы на GitHub")
        releases.clicked.connect(lambda: self._open(RELEASES))
        controls.addWidget(releases)
        controls.addStretch()
        layout.addLayout(controls)
        self.status = QLabel("Обновления устанавливаются только с вашего согласия." if self.installed
                             else "Для этой копии обновления доступны на странице релизов.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._busy = False
        self._seen = set()
        self._dialog = None
        self._download_dialog = None
        self._download_cancel = None
        self._running = False
        self._stop = Event()
        stop = self._stop
        self.destroyed.connect(lambda: stop.set())
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._automatic)
        self.auto.toggled.connect(self._toggle)
        self._completed.connect(self._finished)
        self._progress.connect(self._show_progress)

    def start(self):
        # Only packaged apps poll. Portable users get a release link, never an installer.
        self._running = True
        QApplication.instance().aboutToQuit.connect(self.stop)
        self._schedule()

    def stop(self):
        self._stop.set()
        self._timer.stop()

    def _toggle(self, checked):
        self.settings.auto_check_updates = checked
        save_settings(self.settings)
        self._schedule()

    def _schedule(self):
        self._timer.stop()
        if self._running and self.frozen and self.auto.isChecked() and not self._stop.is_set():
            self._timer.start(20_000)

    def _automatic(self):
        if self.frozen and self.auto.isChecked() and not self._stop.is_set():
            self._timer.start(6 * 60 * 60 * 1000)
            self.check(manual=False)

    def _work(self, kind, fn):
        self._busy = True
        self.check_button.setEnabled(False)

        def worker():
            try:
                result, error = fn(), ""
            except updater.UpdateError as exc:
                result, error = None, str(exc)
            except Exception:
                result, error = None, "Не удалось завершить операцию обновления."
            if not self._stop.is_set():
                self._completed.emit(kind, result, error)
        Thread(target=worker, name="FreeAgent updater", daemon=True).start()

    def check(self, *, manual):
        if self._stop.is_set() or self._busy:
            return
        if self._dialog is not None:
            if manual:
                self._dialog.raise_()
                self._dialog.activateWindow()
            return
        self.status.setText("Проверяю официальный релиз на GitHub…")
        self._work("manual" if manual else "auto", updater.check_update)

    def _finished(self, kind, result, error):
        if self._stop.is_set():
            return
        cancelled = kind == "download" and self._download_cancel.is_set()
        if kind == "download":
            # Decide on the GUI thread, after any accepted cancel. No installer
            # worker is started by the download worker, even on a cache hit.
            self._download_cancel = None
            if not error and not cancelled:
                update, path = result
                self._download_dialog.setCancelButton(None)
                self._show_progress(100)
                self._work("install", lambda: updater.launch_update(update, path))
                return
        self._busy = False
        self.check_button.setEnabled(True)
        if self._download_dialog is not None:
            self._download_dialog.close()
            self._download_dialog.deleteLater()
            self._download_dialog = None
        if cancelled:
            self.status.setText("Загрузка отменена. FreeAgent продолжает работу.")
        elif error:
            self.status.setText("Ошибка: " + error)
            if kind in ("download", "install"):
                dialog = self._dialog = QMessageBox(QMessageBox.Icon.Warning, "Обновление FreeAgent",
                                                    "", QMessageBox.StandardButton.Ok, self.window())
                dialog.setTextFormat(Qt.TextFormat.PlainText)
                dialog.setText(error)
                def dismissed(_result):
                    self._dialog = None
                    dialog.deleteLater()
                dialog.finished.connect(dismissed)
                dialog.open()
        elif kind == "install":
            self.status.setText("Установщик запущен. Закрываю FreeAgent…")
            self.quit_for_setup.emit()
        elif result is None:
            self.status.setText(f"Новых стабильных версий нет. Текущая версия: {__version__}.")
        else:
            self.status.setText(f"Доступна версия {result.version}.")
            if kind == "manual" or (self.auto.isChecked() and result.tag not in self._seen):
                self._seen.add(result.tag)
                if kind == "auto":
                    toast = getattr(self.window(), "toast", None)
                    if callable(toast):
                        toast(f"Доступно обновление FreeAgent {result.version}")
                self._offer(result)

    def _offer(self, update):
        can_install = self.installed and update.auto_available
        dialog = self._dialog = QMessageBox(self.window())
        dialog.setWindowTitle("Обновление FreeAgent")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Доступна FreeAgent {update.version}. Сейчас установлена {__version__}.")
        if can_install:
            size = f"{update.size / (1024 * 1024):.1f} МБ"
            dialog.setInformativeText(f"Скачать установщик ({size}), проверить его и открыть мастер установки? "
                                      "После запуска мастера FreeAgent закроется.")
        else:
            dialog.setInformativeText("Откройте официальный релиз, чтобы обновить эту копию вручную.")
        if update.notes:
            dialog.setDetailedText(update.notes[:4000])
        confirm = dialog.addButton("Обновить" if can_install else "Открыть релиз",
                                   QMessageBox.ButtonRole.AcceptRole)
        later = dialog.addButton("Позже", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(later)
        dialog.setEscapeButton(later)

        def decided(_result):
            self._dialog = None
            if dialog.clickedButton() is confirm and not self._stop.is_set():
                if can_install:
                    self._install(update)
                else:
                    self._open(update.page_url if self.installed else RELEASES)
            dialog.deleteLater()
        dialog.finished.connect(decided)
        dialog.open()

    def _open(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self.status.setText("Не удалось открыть страницу. " + url)

    def _install(self, update):
        if self._busy or self._stop.is_set():
            return
        self.status.setText("Загружаю установщик…")
        progress_dialog = self._download_dialog = QProgressDialog(self.window())
        progress_dialog.setWindowTitle("Обновление FreeAgent")
        progress_dialog.setLabelText("Загружаю установщик…")
        progress_dialog.setRange(0, 100)
        cancel = self._download_cancel = Event()
        def cancel_requested():
            if self._download_cancel is cancel:
                cancel.set()
                self.status.setText("Отменяю загрузку…")
        progress_dialog.setCancelButtonText("Отменить загрузку")
        progress_dialog.canceled.connect(cancel_requested)
        progress_dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        progress_dialog.setAutoClose(False)
        progress_dialog.setAutoReset(False)
        progress_dialog.setValue(0)
        progress_dialog.show()

        def download():
            last = -1
            def progress(received, total):
                nonlocal last
                if self._stop.is_set() or cancel.is_set():
                    return False
                pct = min(100, max(0, received * 100 // max(1, total)))
                if pct != last:
                    self._progress.emit(pct)
                    last = pct
            path = updater.download_update(update, progress=progress)
            return update, path
        self._work("download", download)

    def _show_progress(self, percent):
        if not self._stop.is_set() and not (self._download_cancel and self._download_cancel.is_set()):
            label = "Проверяю установщик…" if percent == 100 else f"Загрузка установщика: {percent}%"
            self.status.setText(label)
            if self._download_dialog is not None:
                self._download_dialog.setLabelText(label)
                self._download_dialog.setValue(percent)
