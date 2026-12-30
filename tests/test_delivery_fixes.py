import unittest
from unittest.mock import patch
from PyQt6.QtCore import QPointF, QPoint, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import (QApplication, QComboBox, QDateTimeEdit, QDoubleSpinBox,
    QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)
from hurma_overlay.ui.wheel import PageWheel
from hurma_overlay.notifications import conversation, open_notification, Search


class DeliveryFixes(unittest.TestCase):
    def test_discord_isolated_channel(self):
        self.assertEqual(conversation("Discord", "\u2068Автор\u2069 (\u2068#\u2068║общий\u2069, Сервер)"),
                         ("Автор", "║общий"))

    def test_telegram_username(self):
        with patch("os.startfile") as start:
            self.assertTrue(open_notification("Telegram", "Анна (@anna_test)", None))
            start.assert_called_once_with("tg://resolve?domain=anna_test")

    def test_tray_search(self):
        def show(visit, arg):
            visit(42, arg)
        with patch("win32gui.EnumWindows") as enum, patch(
                "hurma_overlay.notifications.relaunch",return_value=True) as launch, patch(
                "hurma_overlay.notifications.time.sleep"), patch("win32gui.IsWindowVisible",return_value=True), patch(
                "win32gui.GetWindowLong",return_value=0), patch("win32process.GetWindowThreadProcessId",return_value=(0, 7)), patch(
                "psutil.Process") as proc, patch("win32gui.GetForegroundWindow",return_value=42), patch(
                "win32gui.IsIconic",return_value=False), patch("hurma_overlay.native.call",return_value=False):
            proc.return_value.name.return_value = "Discord.exe"
            enum.side_effect = lambda visit, arg: show(visit, arg) if launch.called else None
            self.assertEqual(open_notification("Discord", "Имя (#канал, Сервер)", 7),
                             Search(42, "Discord", "#канал"))
            launch.assert_called_once_with("Discord")

    def test_wheel(self):
        app = QApplication.instance() or QApplication([])
        wheel = PageWheel(app)
        app.installEventFilter(wheel)
        area = QScrollArea()
        try:
            page = QWidget()
            layout = QVBoxLayout(page)
            widgets = [QComboBox(),QSpinBox(),QDoubleSpinBox(),QDateTimeEdit(),QSlider()]
            widgets[0].addItems(["a","b"])
            for w in widgets:
                layout.addWidget(w)
            layout.addStretch()
            page.resize(260,1000)
            area.resize(300,300)
            area.setWidget(page)
            area.show()
            for w in widgets:
                w.setFocus()
                self.assertEqual(w.focusPolicy(), Qt.FocusPolicy.StrongFocus)
                bar = area.verticalScrollBar()
                bar.setValue(0)
                value = w.currentIndex if isinstance(w,QComboBox) else w.dateTime if isinstance(w,QDateTimeEdit) else w.value
                before = value()
                event = QWheelEvent(QPointF(3,3),w.mapToGlobal(QPointF(3,3)),QPoint(),QPoint(0,-120),
                    Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier,Qt.ScrollPhase.ScrollUpdate,False)
                app.sendEvent(w,event)
                self.assertEqual(value(),before)
                self.assertGreater(bar.value(),0)
        finally:
            app.removeEventFilter(wheel)
            area.close()
