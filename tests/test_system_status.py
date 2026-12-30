"""System text rendering using a real Qt offscreen window and synthetic events only."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QEvent, QPointF, QPropertyAnimation, QRect
from PyQt6.QtGui import QEnterEvent
from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout
from hurma_overlay.config import Settings
from hurma_overlay.ui.main_window import IslandWindow, PILL_H
from hurma_overlay.ui.widgets import SystemStatus, Toast
from hurma_overlay.ui.notice import Notice, WIDTH, HEIGHT

app = QApplication.instance() or QApplication([])


class SystemMessageTests(unittest.TestCase):
    def setUp(self):
        w = IslandWindow.__new__(IslandWindow)
        QWidget.__init__(w)
        self.w = w
        w.settings = Settings()
        w.sound_page = SimpleNamespace(until=0)
        w.game_active = w._voice_active = w._pill_has_music = False
        w._expanded = w._drag_active = False
        w._phase = 0
        w.actions = Mock()
        w.pill_view = w._build_pill()
        layout = QVBoxLayout(w)
        layout.setSizeConstraint(layout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(w.pill_view)
        w._geometry_anim = QPropertyAnimation(w, b"geometry", w)
        w.setGeometry(w._pill_rect(w._pill_width(), PILL_H))
        w.show()
        self.addCleanup(w.deleteLater)

    def finish_morph(self):
        anim = self.w._geometry_anim
        if anim.state() == anim.State.Running:
            anim.setCurrentTime(anim.duration())

    def test_short_message_restores_current_music_and_voice_state(self):
        w = self.w
        w.toast("Готово")
        self.assertIs(w.pill_stack.currentWidget(), w.status_line)
        self.assertEqual(w._pill_width(), 176)
        self.assertEqual(w.status_line.scroll.state(), w.status_line.scroll.State.Stopped)
        w._voice_active = w._pill_has_music = True
        w.status_line.timeout.timeout.emit()
        self.assertIs(w.pill_stack.currentWidget(), w.pill_content)
        self.assertFalse(w._status_active)
        self.assertEqual(w._pill_width(), 406)
        self.assertEqual(w.status_line.accessibleName(), "")

    def test_measured_width_then_scroll_full_plain_text(self):
        w = self.w
        medium = "Клавиша уже используется."
        w.toast(medium)
        line = w.status_line
        expected = min(line.MAX_WIDTH, max(176, line.fontMetrics().horizontalAdvance(medium) + line.SIDE_SPACE))
        self.assertEqual(w._pill_width(), expected)
        self.assertGreaterEqual(line.timeout.interval(), 2500)
        self.assertEqual(line.scroll.state(), line.scroll.State.Stopped)
        text = "Ошибка: <проверьте путь> " * 24
        w.toast(text)
        self.finish_morph()
        self.assertEqual(w.width(), line.MAX_WIDTH)
        self.assertEqual(line.message, text.strip())
        self.assertEqual(line.accessibleName(), text.strip())
        self.assertNotIn("<проверьте", line.toolTip())
        self.assertGreaterEqual(line.timeout.interval(), 5500)
        self.assertLessEqual(line.timeout.interval(), line.MAX_MS)
        self.assertGreater(line.timeout.interval(), line.scroll.duration())
        line.scroll.setCurrentTime(1600)
        offset = line.scroll.currentValue()
        self.assertGreater(offset, 0)
        w._sync_pill_size()
        self.assertEqual(line.scroll.currentValue(), offset)
        line.scroll.setCurrentTime(line.scroll.duration())
        self.assertEqual(line.scroll.currentValue(), 1)

    def test_hover_holds_readable_full_text_and_replacement_stops_old_timer(self):
        w = self.w
        w.toast("Сообщение " * 65)
        line = w.status_line
        line.enterEvent(QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
        self.assertFalse(line.timeout.isActive())
        self.assertEqual(line.scroll.state(), line.scroll.State.Paused)
        line.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertTrue(line.timeout.isActive())
        w.toast("OK")
        self.assertEqual(line.scroll.state(), line.scroll.State.Stopped)
        self.assertLess(line.timeout.interval(), 5500)
        self.assertEqual(line.message, "OK")

    def test_secondary_monitor_bounds_anchor_and_timeout_restoration(self):
        w = self.w
        area = QRect(-325, -150, 320, 480)
        monitor = Mock()
        monitor.availableGeometry.return_value = area
        for cx in (area.left()+2, area.right()-1):
            w.settings.pill_center_x, w.settings.pill_top_y = cx, area.top()+13
            with patch.object(QApplication, "screenAt", return_value=monitor), \
                 patch("hurma_overlay.ui.main_window.save_settings") as save:
                original = w._pill_rect(176, PILL_H)
                w.setGeometry(original)
                w.toast("Длинная ошибка " * 35)
                self.assertTrue(area.contains(w._geometry_anim.endValue()))
                self.assertEqual(w._geometry_anim.endValue().width(), area.width())
                self.assertEqual(w.status_line.target_width, area.width())
                self.finish_morph()
                w.status_line.timeout.timeout.emit()
                self.finish_morph()
                self.assertEqual(w.geometry(), original)
                self.assertEqual(w.settings.pill_center_x, cx)
                save.assert_not_called()

    def test_messenger_preempts_status_without_losing_click_or_preview_privacy(self):
        w = self.w
        w.toast("Системный статус")
        with patch("hurma_overlay.ui.notice.messenger_icon", return_value=None):
            w.show_notice("Telegram", "Отправитель", "Приватное сообщение")
        self.assertTrue(w.notice_active)
        self.assertFalse(w._status_active)
        self.assertIs(w.pill_stack.currentWidget(), w.notice)
        self.assertEqual(w._pill_width(), WIDTH)
        self.assertNotIn("Приватное", w.notice.accessibleName() + w.notice.toolTip())
        self.assertEqual(w._toast_popup().message, "Системный статус")
        w.toast("Ещё статус")
        self.assertIs(w.pill_stack.currentWidget(), w.notice)
        w.notice.clicked.emit()
        w.actions.activate_notice.assert_called_once()
        w.hide_notice()
        self.assertIs(w.pill_stack.currentWidget(), w.pill_content)

    def test_banner_dnd_hidden_and_expanded_fallback(self):
        w = self.w
        banner = Toast(w, top=True)
        banner.display("Не удалось закрепить окно")
        self.assertEqual(w.status_line.message, "Не удалось закрепить окно")
        self.assertTrue(banner.isHidden())
        w.hide()
        self.assertFalse(w._status_active)
        w._expanded = True
        popup = w._toast_popup()
        w.toast("Статус в панели " * 9)
        self.assertFalse(popup.isHidden())
        self.assertEqual(popup.width(), min(SystemStatus.MAX_WIDTH, w.screen().availableGeometry().width()))
        self.assertTrue(w.screen().availableGeometry().contains(popup.geometry()))
        w.sound_page.until = 1
        w.toast("Заглушено")
        self.assertNotEqual(popup.message, "Заглушено")

    def test_render_changes_with_marquee_and_keeps_a_stable_frame(self):
        w = self.w
        w.toast("HEAD: " + "sample message " * 22 + " :TAIL")
        self.finish_morph()
        app.processEvents()
        line = w.status_line
        line.scroll.setCurrentTime(0)
        first = line.grab().toImage()
        line.scroll.setCurrentTime(line.scroll.duration())
        last = line.grab().toImage()
        self.assertFalse(first.isNull())
        self.assertEqual(first.size(), last.size())
        self.assertNotEqual(first, last)
        self.assertEqual(line.width(), SystemStatus.MAX_WIDTH)

    def test_long_reminder_scrolls_title_and_respects_available_width(self):
        card = Notice()
        self.addCleanup(card.deleteLater)
        card.display("Напоминание", "Описание напоминания " * 25, "", 1, available_width=315)
        self.assertEqual(card.preferred_width, 315)
        self.assertEqual((card.width(), card.height()), (315, HEIGHT))
        self.assertGreaterEqual(card.display_ms, 5500)
        self.assertLessEqual(card.display_ms, SystemStatus.MAX_MS)
        card.scroll.setCurrentTime(1600)
        self.assertGreater(card.scroll.currentValue(), 0)
        card.display("Напоминание", "Кофе", "", 1, available_width=600)
        self.assertEqual(card.preferred_width, WIDTH)
        self.assertEqual(card.scroll.state(), card.scroll.State.Stopped)
