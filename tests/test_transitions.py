import os
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QThread, Qt, QRect
from PyQt6.QtWidgets import QApplication
from hurma_overlay import config
from hurma_overlay.ui.main_window import IslandWindow
from hurma_overlay.ui.widgets import rounded_path


class TransitionTests(unittest.TestCase):
    def test_rounding_cache(self):
        rect = QRect(1, 1, 919, 629)
        path = rounded_path(rect, 27)
        self.assertIs(path, rounded_path(QRect(rect), 27))
        self.assertIsNot(path, rounded_path(rect.adjusted(0, 0, -1, 0), 27))

    def test_content_and_border(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp, patch.object(config, "CONFIG_FILE", Path(temp)/"prefs.json"),                 patch.object(QThread, "start"), patch("hurma_overlay.ui.actions.call", return_value=True):
            w = IslandWindow()
            w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            try:
                w.show()
                anim = w._geometry_anim
                self.assertFalse(w._border_timer.isActive())
                w.expand()
                self.assertEqual(anim.duration(), 170)
                initial = w.panel_view.size()
                for ms in range(1, 90, 4):
                    anim.setCurrentTime(ms)
                    self.assertTrue(w.panel_view.isHidden())
                    self.assertEqual(w.panel_view.size(), initial)
                    self.assertFalse(w._border_timer.isActive())
                w.collapse()
                anim.setCurrentTime(60)
                w.expand()
                anim.setCurrentTime(anim.duration())
                self.assertTrue(w.panel_view.isVisible())
                self.assertTrue(w._border_timer.isActive())
                self.assertEqual(w._border_timer.interval(), 33)
                w.hide()
                self.assertFalse(w._border_timer.isActive())
                w.show()
                self.assertTrue(w._border_timer.isActive())
                w.set_rainbow(False)
                self.assertFalse(w._border_timer.isActive())
                w.set_rainbow(True)
                self.assertTrue(w._border_timer.isActive())
                w.collapse()
                self.assertTrue(w.panel_view.isHidden())
                self.assertFalse(w._border_timer.isActive())
                anim.setCurrentTime(anim.duration())
                self.assertTrue(w.pill_view.isVisible())
            finally:
                w.hide()
                w.tray.hide()
                w.actions.stop()
                w.deleteLater()
