import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from hurma_overlay.config import Settings
from hurma_overlay.ui.pages import AiPage, AiRequestWorker
from hurma_overlay.system import make_tray_icon

app = QApplication.instance() or QApplication([])


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.page = AiPage("#aaaaaa", Settings(ai_provider="custom", ai_endpoint="https://example.org/v1"))
        self.addCleanup(self.page.deleteLater)
        start = patch.object(AiRequestWorker, "start")
        start.start()
        self.addCleanup(start.stop)

    def test_isolated_task(self):
        page = self.page
        page.tasks.button(2).click()
        page.input.setPlainText("sample")
        page.send()
        worker = page._worker
        self.assertIsNone(worker.entries)
        self.assertEqual(worker.messages[0]["role"], "system")
        worker.finished_ok.emit("result")
        worker.finished.emit()
        self.assertFalse(page.history)
        self.assertIn("result", page.chat.toPlainText())

    def test_stop_and_late_reply(self):
        p = self.page
        p.input.setPlainText("old")
        p.send()
        worker = p._worker
        p.submit_or_stop()
        worker.finished_ok.emit("obsolete")
        worker.finished.emit()
        self.assertNotIn("obsolete", p.chat.toPlainText())
        p.restore_request()
        self.assertEqual(p.input.toPlainText(), "old")
        p.clear()
        self.assertFalse(p.input.toPlainText())
        self.assertEqual(p.workspace.currentIndex(), 0)

    def test_failed_attachment(self):
        p = self.page
        p._attached_file = ("demo.txt", "demo")
        p.send()
        worker = p._worker
        worker.failed.emit("offline")
        worker.finished.emit()
        p.input.setPlainText("draft")
        p.restore_request()
        self.assertEqual(p.input.toPlainText(), "draft")
        p.input.clear()
        p.restore_request()
        self.assertEqual(p._attached_file, ("demo.txt", "demo"))
        self.assertFalse(p.history)

    def test_provider_change(self):
        p = self.page
        p.history.append({"role":"user", "content":"old"})
        p.settings.ai_endpoint = "https://example.net/v1"
        p.input.setPlainText("new")
        p.send()
        worker = p._worker
        self.assertEqual(worker.messages, [{"role":"user", "content":"new"}])
        p.submit_or_stop()
        worker.finished.emit()

    def test_icon(self):
        icon = make_tray_icon()
        for size in (16, 32, 48, 256):
            image = icon.pixmap(size, size).toImage()
            self.assertFalse(image.isNull())
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
