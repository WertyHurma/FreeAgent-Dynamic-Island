import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QThread, Qt
from PyQt6.QtWidgets import QApplication, QPushButton
from hurma_overlay import config
from hurma_overlay.ui.actions import HOTKEYS
from hurma_overlay.ui.main_window import IslandWindow


class HotkeyDefaults(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "config.json"
        self.enterContext(patch.object(config, "CONFIG_FILE", self.file))
        self.enterContext(patch.object(config, "load_key", return_value=""))

    def test_old_empty_bindings(self):
        values = {name: "" for name, _ in HOTKEYS}
        values["ocr_key"] = "ctrl+u"
        self.file.write_text(json.dumps(values))
        saved = config.load_settings()
        self.assertEqual(saved.ocr_key, "ctrl+u")
        self.assertEqual(saved.collapse_hotkey, "ctrl+alt+c")
        for name, _ in HOTKEYS:
            self.assertTrue(getattr(saved, name))

    def test_summary_command_and_capsule(self):
        self.app = QApplication.instance() or QApplication([])
        self.enterContext(patch.object(QThread, "start"))
        self.enterContext(patch("hurma_overlay.ui.actions.call", return_value=True))
        w = IslandWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.addCleanup(w.actions.stop)
        self.addCleanup(w.tray.hide)
        self.addCleanup(w.hide)
        w.show()
        with patch("hurma_overlay.ui.actions.get_selected", side_effect=lambda cb: cb("sample")), \
                patch.object(w.actions, "ask") as ask:
            w._on_hotkey("ctrl+alt+s")
            self.assertEqual(ask.call_args.args[0], "sample")
            self.assertIn("по пунктам", ask.call_args.kwargs["instruction"])
        w.actions.update_alerts(([[11,"Discord","First","Long message " * 12], [12,"Telegram","Second","Hi"]], []))
        self.assertTrue(w.notice.message.startswith("Long message"))
        self.assertIn("First", w.notice.text())
        self.assertIs(w.pill_stack.currentWidget(), w.notice)
        self.assertGreater(w.actions.notice_timer.interval(), 5500)
        self.assertGreater(w.actions.notice_timer.interval(), w.notice.scroll.duration())
        w.settings_page.notice_duration.setValue(2.5)
        self.assertEqual(config.load_settings().notice_seconds, 2.5)
        w.actions.notice_timer.stop()
        w.actions.finish_notice()
        self.assertIn("Second", w.notice.text())
        self.assertEqual(w.actions.notice_timer.interval(), 2500)
        self.assertEqual(w.notice.app, "Telegram")
        self.assertEqual(w.notice.message, "Hi")
        self.assertIs(w.pill_stack.currentWidget(), w.notice)
        w.actions.silence()
        self.assertTrue(w.notice.isHidden())
        self.assertIs(w.pill_stack.currentWidget(), w.pill_content)

    def test_reset_restores_each_binding(self):
        self.app = QApplication.instance() or QApplication([])
        self.enterContext(patch.object(QThread, "start"))
        self.enterContext(patch("hurma_overlay.workers.hotkey_available", return_value=True))
        self.enterContext(patch("hurma_overlay.ui.actions.call", return_value=True))
        defaults = config.Settings()
        custom = config.Settings()
        for i, (name, _) in enumerate(HOTKEYS, 1):
            setattr(custom, name, f"ctrl+shift+f{i}")
        config.save_settings(custom)
        w = IslandWindow()
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.addCleanup(w.actions.stop)
        self.addCleanup(w.tray.hide)
        page = w.settings_page
        page.cb["toast"] = lambda _: None
        buttons = [b for b in page.findChildren(QPushButton) if b.text()=="Сбросить"]
        self.assertEqual(len(buttons), len(HOTKEYS))
        with patch.object(w.hotkey_worker, "set_hotkeys") as register:
            for i, (name, _) in enumerate(HOTKEYS, 1):
                buttons[i-1].click()
                expected = getattr(defaults, name)
                self.assertTrue(expected)
                self.assertEqual(page.fields[name].text(), expected.upper())
                self.assertEqual(getattr(config.load_settings(), name), expected)
                self.assertEqual(register.call_args.args[0][i], expected)
