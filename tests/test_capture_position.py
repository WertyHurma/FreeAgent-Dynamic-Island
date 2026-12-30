import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from hurma_overlay import config
from hurma_overlay.ui.actions import Region
from hurma_overlay.ui.main_window import IslandWindow

app = QApplication.instance() or QApplication([])


class CaptureTests(unittest.TestCase):
    def select(self, ask=True):
        screen = Mock()
        screen.geometry.return_value = screen.availableGeometry.return_value = QRect(0, 0, 640, 400)
        shot = QPixmap(640, 400)
        shot.fill(Qt.GlobalColor.green)
        screen.grabWindow.return_value = shot
        self.done = Mock()
        self.region = Region(screen, self.done, ask_question=ask)
        QTest.mousePress(self.region, Qt.MouseButton.LeftButton, pos=QPoint(490, 260))
        QTest.mouseRelease(self.region, Qt.MouseButton.LeftButton, pos=QPoint(625, 370))

    def test_wait_for_question(self):
        self.select()
        edit = self.region.question
        bar = edit.parentWidget().geometry()
        self.assertTrue(self.region.available.contains(bar))
        self.assertFalse(self.region.box.intersects(bar))
        edit.setText("   ")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.done.assert_not_called()
        edit.setText("  What is here? ")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.done.assert_called_once()
        image, text = self.done.call_args.args
        self.assertEqual(text, "What is here?")
        self.assertEqual(image.size(), self.region.box.size())
        self.assertEqual(image.pixelColor(0, 0).green(), 255)

    def test_escape(self):
        self.select()
        QTest.keyClick(self.region.question, Qt.Key.Key_Escape)
        self.done.assert_called_once_with(None, "")

    def test_ocr_no_prompt(self):
        self.select(False)
        self.done.assert_called_once()
        self.assertIsNone(self.region.question)
        self.assertFalse(self.done.call_args.args[0].isNull())


class PositionTests(unittest.TestCase):
    def setUp(self):
        self.w = IslandWindow.__new__(IslandWindow)
        QWidget.__init__(self.w)
        self.w.settings = config.Settings()
        self.addCleanup(self.w.deleteLater)

    def test_resize_restore_and_bounds(self):
        area = app.primaryScreen().availableGeometry()
        self.assertEqual(self.w._pill_rect(200, 40).top(), area.top() + 12)
        x, y = area.center().x() - 70, area.center().y()
        self.w.settings.pill_center_x = x
        self.w.settings.pill_top_y = y
        with TemporaryDirectory() as tmp, patch.object(config, "CONFIG_FILE", Path(tmp)/"settings.json"), patch.object(config, "load_key", return_value=""):
            config.write_settings(self.w.settings)
            self.w.settings = config.load_settings()
        for width in (176, 255, 360, 176):
            rect = self.w._pill_rect(width, 40)
            self.assertEqual((rect.x() + width // 2, rect.y()), (x, y))
        self.w.settings.pill_center_x = area.right()
        self.w.settings.pill_top_y = area.bottom()
        self.assertTrue(area.contains(self.w._pill_rect(366, 80)))

    def test_panel_grips_persist_size(self):
        from hurma_overlay.ui.main_window import PanelGrip
        w = self.w
        w._expanded = True
        with TemporaryDirectory() as tmp, patch.object(config, "CONFIG_FILE", Path(tmp)/"settings.json"), \
                patch.object(config, "load_key", return_value=""), patch.object(IslandWindow, "paintEvent"):
            w.setGeometry(10, 10, 900, 600)
            w.show()
            for sides in ("l", "r", "t", "b", "lt", "rt", "lb", "rb"):
                grip = PanelGrip(w, sides)
                grip.show()
                QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
                grip.bounds = QRect(0, 0, 1920, 1080)
                QTest.mouseMove(grip, QPoint(12 if "l" in sides else -8, 12 if "t" in sides else -8))
                QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
                saved = config.load_settings()
                self.assertEqual((saved.panel_width, saved.panel_height), (w.width(), w.height()))
            self.assertGreaterEqual(w.width(), 820)
            self.assertGreaterEqual(w.height(), 480)
            w.hide()

    def test_drag_expand_collapse(self):
        from PyQt6.QtCore import QPropertyAnimation
        from hurma_overlay.ui.main_window import PILL_H
        w = self.w
        w.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        w._drag_active = w._drag_moved = w._expanded = w.notice_active = False
        w.ai_page = Mock()
        w.view_stack = Mock()
        w.panel_view, w.pill_view = QWidget(), QWidget()
        w._pill_width = lambda: 176
        w._geometry_anim = QPropertyAnimation(w, b"geometry", w)
        w._geometry_anim.finished.connect(w._geometry_finished)
        w.setGeometry(w._pill_rect(176, PILL_H))
        with patch.object(IslandWindow, "paintEvent", return_value=None), patch("hurma_overlay.ui.main_window.save_settings") as save:
            w.show()
            original = w.geometry()
            QTest.mousePress(w, Qt.MouseButton.LeftButton, pos=QPoint(28, 15))
            QTest.mouseMove(w, QPoint(106, 101))
            QTest.mouseRelease(w, Qt.MouseButton.LeftButton, pos=QPoint(28, 15))
            save.assert_called_once()
            moved = w.geometry()
            self.assertNotEqual(original.topLeft(), moved.topLeft())
            w.expand()
            ready = w.ai_page.web.set_panel_ready
            ready.assert_called_once_with(False)
            w.collapse()
            ready.assert_called_with(False)
            w.expand()
            QTest.qWait(400)
            ready.assert_called_with(True)
            w.collapse()
            ready.assert_called_with(False)
            QTest.qWait(400)
            self.assertEqual(w.geometry(), moved)
            w.hide()

