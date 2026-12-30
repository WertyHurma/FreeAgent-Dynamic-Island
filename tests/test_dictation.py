import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from hurma_overlay.config import Settings
from hurma_overlay.ui.pages import AiPage

app = QApplication.instance() or QApplication([])


class DictationTests(unittest.TestCase):
    def setUp(self):
        self.page = AiPage("#aaaaaa", Settings())
        self.page.input.setPlainText("Черновик")
        self.voice = self.page.dictation
        self.audio = patch("PyQt6.QtMultimedia.QAudioSource").start()
        devices = patch("PyQt6.QtMultimedia.QMediaDevices").start()
        devices.defaultAudioInput.return_value.isNull.return_value = False
        patch.object(self.voice, "read_audio", return_value=b"").start()
        self.call = patch("hurma_overlay.ui.dictation.call").start()
        self.call.return_value = {"text": "один", "done": False}
        self.addCleanup(patch.stopall)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.voice.cancel)

    def test_cancel(self):
        self.voice.mic.click()
        self.assertEqual(self.page.input.toPlainText(), "Черновик один")
        self.voice.cancel()
        self.assertEqual(self.page.input.toPlainText(), "Черновик")
        self.assertFalse(self.page.input.isReadOnly())
        self.audio.return_value.stop.assert_called_once()

    def test_keep(self):
        self.voice.mic.click()
        self.call.return_value = {"text": "один два", "done": True}
        self.voice.mic.click()
        self.assertEqual(self.page.input.toPlainText(), "Черновик один два")
        self.assertFalse(self.voice.active)

    def test_send_waits_for_final(self):
        self.voice.mic.click()
        self.page.send_btn.click()
        with patch.object(self.page, "send") as send:
            self.call.return_value = {"text": "два", "done": True}
            self.voice.poll()
            send.assert_called_once()
            self.assertEqual(self.page.input.toPlainText(), "Черновик два")

    def test_drag(self):
        prompt = self.page.tools.prompt
        self.addCleanup(prompt.hide)
        prompt.display("Проба")
        start = prompt.pos()
        QTest.mousePress(prompt, Qt.MouseButton.LeftButton, pos=QPoint(40, 20))
        QTest.mouseMove(prompt, QPoint(60, 30))
        QTest.mouseRelease(prompt, Qt.MouseButton.LeftButton, pos=QPoint(60, 30))
        self.assertEqual(prompt.pos(), start + QPoint(20, 10))
