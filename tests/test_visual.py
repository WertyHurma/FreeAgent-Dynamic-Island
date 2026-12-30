import os
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QThread, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from hurma_overlay import config
from hurma_overlay.ui.main_window import IslandWindow, TABS
from hurma_overlay.ui.symbols import glyph
from hurma_overlay.workers import media_command

app = QApplication.instance() or QApplication([])


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.player = Mock()
        self.timeline = self.player.get_timeline_properties.return_value
        self.timeline.start_time = timedelta(seconds=1)
        self.timeline.position = timedelta(seconds=9)

    def test_playback(self):
        for command, method in (("toggle","try_toggle_play_pause_async"),
                                ("next","try_skip_next_async"),("previous","try_skip_previous_async")):
            media_command(self.player,command)
            getattr(self.player,method).assert_called_once_with()

    def test_back(self):
        seek = self.player.try_change_playback_position_async
        prev = self.player.try_skip_previous_async
        media_command(self.player,"back")
        seek.assert_called_once_with(10_000_000)
        prev.assert_not_called()
        self.timeline.position = timedelta(seconds=2)
        media_command(self.player,"back")
        prev.assert_called_once()
        media_command(self.player,"restart")
        self.assertEqual(seek.call_count,2)

    def test_no_seek(self):
        self.player.get_playback_info.return_value.controls.is_playback_position_enabled = False
        media_command(self.player,"back")
        self.player.try_skip_previous_async.assert_called_once()
        self.assertFalse(media_command(self.player,"restart"))
        self.player.try_change_playback_position_async.assert_not_called()


class VisualTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(config,"CONFIG_FILE",root/"test.json"))
        self.enterContext(patch.object(config,"load_key",return_value=""))
        self.enterContext(patch("hurma_overlay.ui.pages.NOTES_DIR",root/"notes"))
        self.enterContext(patch.object(QThread,"start"))
        self.enterContext(patch("hurma_overlay.ui.actions.call",return_value=True))
        self.w = w = IslandWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        self.addCleanup(w.tray.hide)
        self.addCleanup(w.actions.stop)

    def test_switch_while_animating(self):
        w = self.w
        w.switch_tab("ai")
        w.switch_tab("sound")
        w.switch_tab("monitor")
        # Under load, the second animation starts on the next Qt event loop turn.
        for _ in range(50):
            QTest.qWait(20)
            if w.stack.currentWidget() is w.monitor_page and w.monitor_page.graphicsEffect() is None:
                break
        self.assertIs(w.stack.currentWidget(),w.monitor_page)
        self.assertIsNone(w.stack.currentWidget().graphicsEffect())

    def test_quick_ask(self):
        field = self.w.monitor_page.quick.field
        field.setText("  Проверка  ")
        with patch.object(self.w.actions,"ask") as ask:
            QTest.keyClick(field,Qt.Key.Key_Return)
            ask.assert_called_once_with("Проверка", transferred=self.w.monitor_page.quick.transferred)

    def test_card_source(self):
        card = self.w.monitor_page.transport
        signal = Mock()
        card.requested.connect(signal)
        card.next.click()
        signal.assert_not_called()
        card.sync({"app":"sample","playing":True})
        card.toggle.click()
        signal.assert_called_once_with("toggle","sample")
        self.assertEqual(card.toggle.toolTip(),"Пауза")


    def test_navigation(self):
        self.assertEqual(list(self.w.nav_buttons), [
            "monitor", "launcher", "reminders", "notes", "clipboard", "sound", "ai", "settings"])
        for name, title in TABS:
            button = self.w.nav_buttons[name]
            self.assertEqual(button.symbol, name)
            self.assertEqual(button.mode, "both")
            self.assertEqual(button.toolTip(), title)
            self.assertFalse(glyph(name).isNull())

    def test_shortcut_and_modes(self):
        w = self.w
        page = w.ai_page
        self.assertTrue(page.web_mode)
        self.assertEqual(page.web.site.currentData(), "alice")
        with patch.object(w,"expand"):
            w.ai_shortcut.click()
        self.assertIs(w.stack.currentWidget(), page)
        self.assertTrue(page.web_mode)
        page.mode.setCurrentIndex(1)
        self.assertFalse(page.web_mode)
        self.assertFalse(page.chat_controls.isHidden())
        page.mode.setCurrentIndex(0)
        self.assertTrue(page.chat_controls.isHidden())
        self.assertIs(page.views.currentWidget(), page.web)

    def test_wait_for_web_delivery_before_clearing(self):
        field = self.w.monitor_page.quick.field
        field.setText("Вопрос")
        with patch.object(self.w,"expand"), patch.object(self.w.ai_page,"needs_agent_key",return_value=True):
            QTest.keyClick(field,Qt.Key.Key_Return)
        self.assertEqual(field.text(),"Вопрос")

    def test_web_default_ignores_manual_mode(self):
        w = self.w
        quick = w.monitor_page.quick
        page = w.ai_page
        page.mode.setCurrentIndex(1)
        page.input.setPlainText("Черновик агента")
        page.web.site.setCurrentIndex(1)
        quick.field.setText("Задача")
        with patch.object(w,"expand"), patch.object(page,"send") as send:
            quick.submit()
            send.assert_not_called()
        self.assertTrue(page.web_mode)
        self.assertEqual(page.web.pending.target[1], "alice.yandex.ru")
        self.assertEqual(page.web.pending.text, "Задача")
        self.assertEqual(page.input.toPlainText(), "Черновик агента")
        self.assertEqual(quick.field.text(), "Задача")
        with patch.object(page.web,"current",return_value=True):
            page.web.advance(page.web.pending, "submit", "sent")
        self.assertEqual(quick.field.text(), "")
        page.web.site.setCurrentIndex(0)
        self.assertIsNone(page.web.pending)

    def test_hotkeys_web(self):
        w = self.w
        with patch.object(w,"expand"), patch("hurma_overlay.ui.actions.get_selected", side_effect=lambda cb:cb("Текст")), patch.object(w.ai_page.web,"deliver") as submit:
            for combo, prefix in [("ctrl+alt+r","Исправь"),("ctrl+alt+s","Сделай"),("ctrl+alt+e","Определи основной язык"),("ctrl+alt+y","Переведи на русский")]:
                w._on_hotkey(combo)
                self.assertTrue(submit.call_args.args[0].startswith(prefix))
                self.assertTrue(submit.call_args.args[0].endswith("Текст"))
            self.assertEqual(submit.call_count,4)

    def test_default_web_ai_saved(self):
        w = self.w
        combo = w.settings_page.default_web_ai
        self.assertEqual(combo.count(), 5)
        self.assertEqual(combo.currentData(), "alice")
        combo.setCurrentIndex(1)
        self.assertEqual(config.load_settings().default_web_ai,"deepseek")
        w.ai_page.web.site.setCurrentIndex(5)
        w.ai_page.mode.setCurrentIndex(1)
        with patch.object(w,"expand"):
            w.actions.ask("тест")
        self.assertTrue(w.ai_page.web_mode)
        self.assertEqual(w.ai_page.web.pending.target[1], "chat.deepseek.com")
        self.assertEqual(w.ai_page.web.site.currentData(), "deepseek")
        self.assertEqual(w.settings.default_web_ai,"deepseek")

    def test_quick_voice_send_final(self):
        quick = self.w.monitor_page.quick
        voice = quick.dictation
        quick.field.setText("Привет")
        with patch("PyQt6.QtMultimedia.QAudioSource"), patch("PyQt6.QtMultimedia.QMediaDevices") as devices, patch.object(voice,"read_audio",return_value=b""), patch("hurma_overlay.ui.dictation.call") as native, patch.object(self.w.actions,"ask") as ask:
            devices.defaultAudioInput.return_value.isNull.return_value=False
            native.return_value={"text":"мир","done":False}
            voice.mic.click()
            quick.submit()
            ask.assert_not_called()
            native.return_value={"text":"мир!","done":True}
            voice.poll()
            ask.assert_called_once_with("Привет мир!",transferred=quick.transferred)
