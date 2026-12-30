"""Consent, scheduling and GUI delivery with no live network, installer or settings writes."""
import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton
from hurma_overlay.config import Settings
from hurma_overlay.ui import updates as ui

app = QApplication.instance() or QApplication([])
app.setQuitOnLastWindowClosed(False)


class UpdatePanelTests(unittest.TestCase):
    def setUp(self):
        self.release = SimpleNamespace(tag="v9.1.3", version="9.1.3", auto_available=True,
                                       page_url=ui.RELEASES + "/tag/v9.1.3",
                                       notes="<b>текст из релиза</b>", size=20_000)
        self.check = self.enterContext(patch.object(ui.updater, "check_update", return_value=self.release))
        self.download = self.enterContext(patch.object(ui.updater, "download_update"))
        self.launch = self.enterContext(patch.object(ui.updater, "launch_update"))
        self.save = self.enterContext(patch.object(ui, "save_settings"))
        self.open = self.enterContext(patch.object(ui.QDesktopServices, "openUrl", return_value=True))
        self.installed = self.enterContext(patch.object(ui.updater, "is_installed", return_value=True))

    def panel(self, *, frozen=True):
        with patch.object(ui.sys, "frozen", frozen, create=True):
            panel = ui.UpdatePanel(Settings())
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.stop)
        return panel

    def wait(self, until):
        for _ in range(300):
            if until():
                return
            QTest.qWait(10)
        self.fail("UI operation timed out")

    def click(self, panel, text):
        dlg = panel._dialog
        self.assertIsNotNone(dlg)
        next(button for button in dlg.buttons() if button.text() == text).click()
        app.processEvents()

    def test_delayed_periodic_opt_out(self):
        panel = self.panel()
        panel.start()
        self.assertTrue(panel._timer.isActive())
        self.assertEqual(panel._timer.interval(), 20_000)
        self.check.assert_not_called()
        self.check.return_value = None
        panel._automatic()
        self.wait(lambda: not panel._busy)
        self.assertEqual(panel._timer.interval(), 6 * 60 * 60 * 1000)
        self.assertIn("Новых стабильных", panel.status.text())
        panel.auto.setChecked(False)
        self.assertFalse(panel._timer.isActive())
        self.assertFalse(panel.settings.auto_check_updates)
        self.save.assert_called_once_with(panel.settings)
        panel._automatic()
        self.assertEqual(self.check.call_count, 1)

    def test_later_and_once_per_session(self):
        panel = self.panel()
        panel.toast = Mock()
        panel.check(manual=False)
        self.wait(lambda: panel._dialog is not None)
        self.assertEqual(panel._dialog.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(panel._dialog.detailedText(), self.release.notes)
        self.assertEqual(panel._dialog.defaultButton().text(), "Позже")
        panel.toast.assert_called_once_with(f"Доступно обновление FreeAgent {self.release.version}")
        self.click(panel, "Позже")
        panel.check(manual=False)
        self.wait(lambda: not panel._busy)
        self.assertIsNone(panel._dialog)
        self.download.assert_not_called()
        self.launch.assert_not_called()
        panel.check_button.click()
        self.wait(lambda: panel._dialog is not None)
        self.click(panel, "Позже")
        self.assertEqual(panel.toast.call_count, 1)

    def test_manual_approval_uses_worker_and_closes_normally(self):
        panel = self.panel()
        exited = Mock()
        panel.quit_for_setup.connect(exited)
        threads = []
        def download(release, progress):
            threads.append(threading.get_ident())
            progress(500, 1000)
            return "test-only-path"
        self.download.side_effect = download
        self.launch.side_effect = lambda *args: threads.append(threading.get_ident())
        panel.check_button.click()
        self.wait(lambda: panel._dialog is not None)
        self.download.assert_not_called()
        self.click(panel, "Обновить")
        self.wait(lambda: exited.called)
        self.assertTrue(threads and all(i != threading.get_ident() for i in threads))
        self.launch.assert_called_once_with(self.release, "test-only-path")
        exited.assert_called_once()
        self.assertIsNone(panel._download_dialog)

    def test_cancelling_download_never_launches_even_if_cache_result_arrives(self):
        for cache_finishes in (False, True):
            with self.subTest(cache_finishes=cache_finishes):
                panel = self.panel()
                exited = Mock()
                panel.quit_for_setup.connect(exited)
                started, resume = threading.Event(), threading.Event()
                self.addCleanup(resume.set)
                callback_results = []
                def slow_download(release, progress):
                    started.set()
                    resume.wait(3)
                    callback_results.append(progress(500, 1000))
                    if cache_finishes:
                        return "cache-was-ready"
                    raise ui.updater.UpdateError("Скачивание отменено.")
                self.download.side_effect = slow_download
                panel.check_button.click()
                self.wait(lambda: panel._dialog is not None)
                self.click(panel, "Обновить")
                self.wait(started.is_set)
                cancel = panel._download_dialog.findChild(QPushButton)
                self.assertEqual(cancel.text(), "Отменить загрузку")
                cancel.click()
                resume.set()
                self.wait(lambda: not panel._busy)
                self.assertEqual(callback_results, [False])
                self.assertIn("Загрузка отменена", panel.status.text())
                self.assertTrue(panel.check_button.isEnabled())
                self.assertIsNone(panel._dialog)
                self.assertIsNone(panel._download_dialog)
                self.launch.assert_not_called()
                exited.assert_not_called()

    def test_no_duplicate_network_or_late_offer(self):
        panel = self.panel()
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.check.side_effect = lambda: (gate.wait(3), self.release)[1]
        panel.check(manual=False)
        panel.check(manual=True)
        self.assertFalse(panel.check_button.isEnabled())
        panel.auto.setChecked(False)
        gate.set()
        self.wait(lambda: not panel._busy)
        self.assertEqual(self.check.call_count, 1)
        self.assertIsNone(panel._dialog)

    def test_source_no_background_network(self):
        self.installed.return_value = False
        panel = self.panel(frozen=False)
        panel.start()
        self.assertFalse(panel._timer.isActive())
        panel._automatic()
        self.check.assert_not_called()
        panel.check_button.click()
        self.wait(lambda: panel._dialog is not None)
        self.click(panel, "Открыть релиз")
        self.assertEqual(self.open.call_args.args[0].toString(), ui.RELEASES)
        self.download.assert_not_called()
        self.launch.assert_not_called()

    def test_frozen_portable_autocheck_only_offers_official_link(self):
        self.installed.return_value = False
        panel = self.panel()
        panel.start()
        self.assertTrue(panel._timer.isActive())
        self.assertFalse(panel.auto.isHidden())
        self.check.assert_not_called()
        panel._automatic()
        self.wait(lambda: panel._dialog is not None)
        self.assertNotIn("Обновить", [b.text() for b in panel._dialog.buttons()])
        self.open.assert_not_called()
        self.click(panel, "Открыть релиз")
        self.assertEqual(self.open.call_args.args[0].toString(), ui.RELEASES)
        panel.auto.setChecked(False)
        self.assertFalse(panel._timer.isActive())
        self.download.assert_not_called()
        self.launch.assert_not_called()

    def test_missing_digest_does_not_offer_install(self):
        self.release.auto_available = False
        panel = self.panel()
        panel.check_button.click()
        self.wait(lambda: panel._dialog is not None)
        self.assertNotIn("Обновить", [b.text() for b in panel._dialog.buttons()])
        self.click(panel, "Позже")
        self.download.assert_not_called()
        self.open.assert_not_called()

    def test_rejected_file_keeps_app_running(self):
        panel = self.panel()
        exited = Mock()
        panel.quit_for_setup.connect(exited)
        self.download.side_effect = ui.updater.UpdateError("Проверка не пройдена")
        panel.check(manual=True)
        self.wait(lambda: panel._dialog is not None)
        self.click(panel, "Обновить")
        self.wait(lambda: not panel._busy)
        self.assertTrue(panel.check_button.isEnabled())
        self.assertIn("Проверка не пройдена", panel.status.text())
        if panel._dialog is not None:
            panel._dialog.reject()
        self.launch.assert_not_called()
        exited.assert_not_called()

    def test_network_error_is_plain_and_retryable(self):
        panel = self.panel()
        self.check.side_effect = ui.updater.UpdateError("Нет связи")
        panel.check_button.click()
        self.wait(lambda: not panel._busy)
        self.assertTrue(panel.check_button.isEnabled())
        self.assertIn("Нет связи", panel.status.text())
        self.assertEqual(panel.status.textFormat(), Qt.TextFormat.PlainText)
        self.assertIsNone(panel._dialog)
        self.download.assert_not_called()
