import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QWidget
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from hurma_overlay.config import Settings
from hurma_overlay.ui.main_window import IslandWindow
from hurma_overlay.ui.actions import Controller
from hurma_overlay.agent import execute, Declined
from hurma_overlay.assistant_api import Request
from hurma_overlay.notifications import open_notification

app = QApplication.instance() or QApplication([])


class CapsuleTests(unittest.TestCase):
    def setUp(self):
        w = IslandWindow.__new__(IslandWindow)
        QWidget.__init__(w)
        self.w = w
        w.settings = Settings()
        w.sound_page = SimpleNamespace(until=0)
        w.game_active = w._voice_active = w._pill_has_music = False
        w._expanded = True
        w._phase = 0
        w._drag_active = False
        w.actions = Mock()
        w.pill_view = w._build_pill()
        w._update_idle()
        self.addCleanup(w.deleteLater)

    def test_preferences_saved(self):
        import tempfile
        from pathlib import Path
        from hurma_overlay import config
        from hurma_overlay.ui.capsule import Preferences
        from hurma_overlay.ui.pages import SettingsPage
        from PyQt6.QtWidgets import QVBoxLayout
        with tempfile.TemporaryDirectory() as temp, patch.object(config, "CONFIG_FILE", Path(temp)/"prefs.json"):
            self.assertFalse(self.w.settings.ai_auto_accept)
            prefs = Preferences(self.w, self.w.settings, QVBoxLayout(self.w), self.w._update_idle)
            prefs.idle.setCurrentIndex(2)
            prefs.discord_timer.setChecked(False)
            SettingsPage._auto_accept(self.w, True)
            with patch.object(config, "load_key", return_value=""):
                saved = config.load_settings()
            self.assertFalse(saved.discord_timer)
            self.assertEqual(saved.idle_mode, 2)
            self.assertTrue(saved.ai_auto_accept)

    def test_marquee(self):
        w = self.w
        w._pill_has_music = True
        w._update_idle()
        w.pill_music.show()
        w.settings.music_mode = 4
        width = w._pill_width()
        label = w.pill_music_label
        label.setText("Long track title " * 25)
        w.pill_view.resize(width, 40)
        w.pill_view.show()
        QTest.qWait(30)
        self.assertEqual(w._pill_width(), width)
        self.assertEqual(label.scroll.state(), label.scroll.State.Running)
        label.scroll.setCurrentTime(1400)
        self.assertGreater(label.scroll.currentValue(), 0)
        label.setText(label.text())
        self.assertGreater(label.scroll.currentValue(), 0)
        label.setText("OK")
        self.assertEqual(label.scroll.state(), label.scroll.State.Stopped)
        w.pill_view.hide()

    def test_idle(self):
        w = self.w
        self.assertRegex(w.pill_clock.text(), r"^\d\d:\d\d$")
        self.assertEqual(w._pill_width(), 176)
        self.assertFalse(w.pill_brand.isHidden())
        self.assertTrue(w.pill_weather.isHidden())
        w._voice_active = True
        w._update_idle()
        self.assertFalse(w.badge.isHidden())
        w.settings.discord_timer = False
        w._update_idle()
        self.assertTrue(w.badge.isHidden())
        w.settings.discord_timer = True
        w.settings.idle_mode = 1
        w._tick_clock()
        w._update_idle()
        self.assertFalse(w.badge.isHidden())
        self.assertEqual(len(w.pill_clock.text()), 8)
        w.game_active = True
        w._update_idle()
        self.assertTrue(w.pill_clock.isHidden())
        w.game_active = False
        w._pill_has_music = True
        w._update_idle()
        self.assertTrue(w.pill_brand.isHidden())
        self.assertTrue(w.pill_divider.isHidden())
        self.assertFalse(w.badge.isHidden())
        w._pill_has_music = False
        w._update_idle()
        self.assertFalse(w.pill_brand.isHidden())
        self.assertFalse(w.badge.isHidden())
        w._pill_has_music = True
        w._update_idle()
        self.assertTrue(w.pill_clock.isHidden())

    def test_renderer_voice_session(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from datetime import datetime
        from hurma_overlay.voice import VoiceLog
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "discord-webrtc_0").write_bytes(b"transport packet")
            renderer = root / "renderer_js.log"
            prefix = b"[2026-12-29 12:00:00.000] [info]  [RTCConnection(123, "
            join = b"default)] RTC connection state: RTC_CONNECTING => RTC_CONNECTED\n"
            leave = b"default)] Destroy RTCConnection\n"
            renderer.write_bytes(prefix + join)
            log = VoiceLog(root)
            start = datetime(2026, 12, 29, 12).timestamp()
            self.assertEqual(log.read(start - 5), start)
            with renderer.open("ab") as f:
                f.write(prefix + leave.replace(b"default", b"stream"))
            self.assertEqual(log.read(start - 5), start)
            with renderer.open("ab") as f:
                f.write(prefix + leave)
            self.assertIsNone(log.read(start - 5))

    def test_old_idle_setting_does_not_hide_voice(self):
        import tempfile
        from pathlib import Path
        from hurma_overlay import config
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"idle_discord": false}')
            with patch.object(config, "CONFIG_FILE", path), patch.object(config, "load_key", return_value=""):
                self.w.settings = config.load_settings()
            self.w._voice_active = True
            self.w._update_idle()
            self.assertFalse(self.w.badge.isHidden())
            self.assertEqual(self.w._pill_width(), 298)

    def test_click(self):
        w = self.w
        w.show_notice("Telegram", "Аня · Как дела?")
        self.assertEqual(w.notice.body, "Аня")
        self.assertEqual(w.notice.message, "Как дела?")
        self.assertNotIn("Как дела", w.notice.toolTip() + w.notice.accessibleName() + w.notice.text())
        QTest.mouseClick(w.notice, Qt.MouseButton.LeftButton)
        w.actions.activate_notice.assert_called_once()
        w.hide_notice()
        self.assertFalse(w.notice_active)
        self.assertEqual(w.notice.body, "")

    def test_duplicate(self):
        ctrl = Controller.__new__(Controller)
        ctrl.w = self.w
        ctrl.inbox = Mock()
        ctrl.last_message = -1e10
        ctrl.current_notice = None
        ctrl.w.sound_page = SimpleNamespace(until=0)
        ctrl.banner = Mock()
        ctrl.banner.isVisible.return_value = False
        ctrl.next_alert = Mock()
        ctrl.popup_seen, ctrl.recent_alerts, ctrl.pending = set(), {}, []
        item = ("Telegram", "Аня · Как дела?")
        key = (13, 20, False)
        ctrl.update_alerts(([(12, *item)], [(key, *item)]))
        ctrl.update_alerts(([], [(key, *item)]))
        self.assertEqual(ctrl.pending, [("Telegram", "Аня", 12, "Как дела?")])

    def test_message_scroll_and_reset(self):
        from hurma_overlay.ui.notice import Notice
        notice = Notice()
        self.addCleanup(notice.deleteLater)
        for app in ("Telegram", "Discord"):
            notice.display(app, "Анна", "Длинное сообщение " * 12, 3)
            self.assertEqual(notice.scroll.currentValue(), 0)
            notice.scroll.setCurrentTime(1500)
            self.assertGreater(notice.scroll.currentValue(), 0)
            notice.display(app, "Аня", "Как дела?")
            self.assertEqual(notice.scroll.currentValue(), 0)
            self.assertEqual(notice.scroll.state(), notice.scroll.State.Stopped)
            notice.clear()
            self.assertEqual(notice.message, "")

    def test_silent_notifications(self):
        ctrl = Controller.__new__(Controller)
        ctrl.w = self.w
        ctrl.inbox = Mock()
        ctrl.last_message = -1e10
        ctrl.current_notice = None
        ctrl.w.sound_page.until = 100
        ctrl.pending = []
        ctrl.popup_seen, ctrl.recent_alerts = set(), {}
        ctrl.update_alerts(([[12, "Discord", "Имя"]], []))
        ctrl.inbox.add.assert_called_once()
        ctrl.w.show_notice("Telegram", "Аня")
        self.assertFalse(ctrl.w.notice_active)
        self.assertEqual(ctrl.pending, [])
        self.assertTrue(ctrl.w.notice.isHidden())

    def test_messenger_activation_preserves_window_state(self):
        import win32con
        for app in ("Telegram", "Discord"):
            for minimized in (False, True):
                with self.subTest(app=app, minimized=minimized), patch("win32gui.EnumWindows",
                        side_effect=lambda visit, arg: visit(42, arg)), patch(
                        "win32gui.IsWindowVisible", return_value=True), patch(
                        "win32gui.GetWindowLong", return_value=0), patch(
                        "win32process.GetWindowThreadProcessId", return_value=(1, 2)), patch(
                        "psutil.Process") as process, patch(
                        "win32gui.IsIconic", return_value=minimized), patch(
                        "win32gui.ShowWindow") as show, patch("win32gui.SetForegroundWindow") as focus:
                    process.return_value.name.return_value = app + ".exe"
                    with patch("win32gui.GetForegroundWindow", side_effect=[0,42]), patch("hurma_overlay.native.call", return_value=True) as action:
                        self.assertTrue(open_notification(app, "Анна", None))
                        action.assert_called_once_with("select_chat", "Анна", hwnd=42, app=app, message="")
                    if minimized:
                        show.assert_called_once_with(42, win32con.SW_RESTORE)
                    else:
                        show.assert_not_called()
                    focus.assert_called_once_with(42)

    def test_direct_chat_without_center(self):
        from unittest.mock import call
        with patch("hurma_overlay.native.call", return_value=True) as native, patch(
                "hurma_overlay.ui.actions.send_keys") as keys, patch("win32gui.EnumWindows") as windows:
            for app in ("Discord", "Telegram"):
                native.reset_mock()
                self.assertTrue(open_notification(app, "Анна", 17, "Привет"))
                self.assertEqual(native.call_args_list, [
                    call("notice_activate", app, id=17)])
            keys.assert_not_called()
            windows.assert_not_called()

    def test_expired_notice_does_not_open_center(self):
        with patch("hurma_overlay.native.call", return_value=False), patch(
                "hurma_overlay.ui.actions.send_keys") as keys, patch("win32gui.EnumWindows"), patch("hurma_overlay.notifications.relaunch", return_value=False):
            self.assertFalse(open_notification("Telegram", "Аня", 17, "Привет"))
            keys.assert_not_called()

    def test_scroll_speed_is_independent_of_length(self):
        from hurma_overlay.ui.notice import Notice, START_PAUSE_MS
        card = Notice()
        self.addCleanup(card.deleteLater)
        for count in (12, 30):
            card.display("Telegram", "Аня", "Сообщение " * count, 1)
            card.scroll.setCurrentTime(START_PAUSE_MS + 1000)
            self.assertAlmostEqual(card.scroll.currentValue(), 40, delta=.1)
            self.assertGreater(card.display_ms, card.scroll.duration())

    def test_auto(self):
        ui = Mock()
        execute("VOL", "50", ui, Request(), [], True)
        ui.assert_called_once_with("@VOL", "50")
        ui.side_effect = Declined()
        for op, arg in [("PS", "Write-Output 1"), ("POWER", "LOCK:0"), ("SCREENSHOT", "")]:
            with self.assertRaises(Declined):
                execute(op, arg, ui, Request(), [], True)
