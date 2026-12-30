import json
import os
import unittest
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QImage
from hurma_overlay import config, agent
from hurma_overlay.assistant_api import ENDPOINT, MODEL, KEY_HINT, GIGA_ENDPOINT, GIGA_MODEL, Request
from hurma_overlay.ui.pages import AiPage, SettingsPage, AiRequestWorker
from hurma_overlay.ui.actions import Controller

app = QApplication.instance() or QApplication([])


class ProfileTests(unittest.TestCase):
    def test_migration(self):
        with TemporaryDirectory() as folder, patch.object(config, "CONFIG_FILE", Path(folder)/"config.json"):
            for endpoint, model, key, expected in [
                (GIGA_ENDPOINT, GIGA_MODEL, "", "gigachat"),
                (GIGA_ENDPOINT, GIGA_MODEL, "demo", "gigachat"),
                (GIGA_ENDPOINT, "other", "", "custom"),
                ("https://example.org/v1", "other", "", "custom"),
            ]:
                config.CONFIG_FILE.write_text(json.dumps(dict(ai_endpoint=endpoint, ai_model=model, provider_version=1)))
                with patch.object(config, "load_key", return_value=key):
                    settings = config.load_settings()
                self.assertEqual(settings.ai_provider, expected)
                self.assertEqual(settings.ai_api_key, key)
                self.assertEqual(settings.ai_endpoint, ENDPOINT if expected == "gigachat" else endpoint)
                self.assertEqual(settings.ai_model, MODEL if expected == "gigachat" else model)

    def test_old_proxy_key_stays_separate(self):
        with TemporaryDirectory() as folder, patch.object(config, "CONFIG_FILE", Path(folder)/"config.json"):
            url = "https://example.org/v1"
            config.CONFIG_FILE.write_text(json.dumps(dict(ai_provider="custom", ai_endpoint=url,
                ai_model="gemini-2.5-flash", provider_version=2, web_chat_site="qwen", last_tab="translate")))
            with patch.object(config, "load_key", side_effect={url:"old", ENDPOINT:"new"}.get):
                settings = config.load_settings()
                self.assertEqual((settings.ai_endpoint, settings.ai_api_key), (ENDPOINT, "new"))
                self.assertEqual(settings.ai_other_endpoint, url)
                self.assertEqual(settings.web_chat_site, "alice")
                self.assertEqual(settings.last_tab, "monitor")

    def test_prompt_examples_parse(self):
        examples = agent.system_prompt()["content"].split("Примеры отдельных запросов")[1]
        actions = set()
        for line in examples.splitlines():
            if " → " in line:
                parsed = agent.call("agent_parse", line.split(" → ")[1])
                self.assertEqual(len(parsed["actions"]), 1, line)
                actions.add(parsed["actions"][0][0])
        self.assertEqual(actions, set("LAUNCH WEB_SEARCH FIND OPEN_PATH KILL WINDOW VOL MEDIA CLIPBOARD SCREENSHOT POWER TIMER NOTE PS".split()))

    def test_guide(self):
        from PyQt6.QtWidgets import QDialog, QLabel
        from PyQt6.QtCore import QTimer
        page = SettingsPage("#aaaaaa", 90, False, "ctrl+a", "ctrl+b", False, False, False,
                            config.Settings(always_on_top=False), defaultdict(lambda: lambda *args: None))
        self.addCleanup(page.deleteLater)
        self.assertTrue(page.custom_api.isHidden())
        self.assertFalse(page.key_help.isHidden())
        self.assertEqual(page.provider_combo.count(), 2)
        captured = []
        def inspect():
            dialog = QApplication.activeModalWidget()
            captured.extend([dialog.styleSheet(), " ".join(x.text() for x in dialog.findChildren(QLabel))])
            dialog.accept()
        QTimer.singleShot(30, inspect)
        page._key_help()
        self.assertIn("#161922", captured[0])
        self.assertIn("https://developers.sber.ru/studio", captured[1])
        self.assertIn("Authorization key", captured[1])

    def test_no_key(self):
        page = AiPage("#aaaaaa", config.Settings())
        self.addCleanup(page.deleteLater)
        page.input.setPlainText("тест")
        page.send()
        self.assertIn(KEY_HINT, page.chat.toPlainText())
        self.assertIsNone(page._worker)
        page.clear()
        page.mode.setCurrentIndex(1)
        w = SimpleNamespace(ai_page=page, expand=lambda: None, switch_tab=lambda name: None)
        Controller.capture(SimpleNamespace(w=w), False, agent=True)
        self.assertIn(KEY_HINT, page.chat.toPlainText())

    def test_switch(self):
        settings = config.Settings(ai_provider="custom", ai_endpoint="https://example.org", ai_model="test", ai_api_key="demo")
        with patch("hurma_overlay.ui.pages.load_key", return_value=""):
            page = SettingsPage("#aaaaaa", 90, False, "ctrl+a", "ctrl+b", False, False, False,
                                settings, defaultdict(lambda: lambda *args: None))
        self.addCleanup(page.deleteLater)
        page.provider_combo.setCurrentIndex(0)
        self.assertEqual(page.endpoint_edit.text(), ENDPOINT)
        self.assertEqual(page.model_edit.text(), MODEL)
        self.assertFalse(page.apikey_edit.text())
        page.provider_combo.setCurrentIndex(1)
        self.assertEqual(page.apikey_edit.text(), "demo")

        page.ai_page = SimpleNamespace(_worker=None, history=[])
        page.provider_combo.setCurrentIndex(0)
        page.apikey_edit.setText("test-secret")
        keys = {"https://example.org": "demo"}
        with TemporaryDirectory() as folder, patch.object(config, "CONFIG_FILE", Path(folder)/"config.json"), \
                patch("hurma_overlay.ui.actions.run", lambda fn, done, failed: done(fn())), \
                patch("hurma_overlay.ui.pages.save_key", keys.__setitem__), \
                patch.object(config, "load_key", keys.get):
            page._save_ai()
            saved = config.load_settings()
            self.assertEqual(saved.ai_api_key, "test-secret")
            self.assertNotIn("test-secret", config.CONFIG_FILE.read_text(encoding="utf8"))
            self.assertEqual(saved.ai_other_endpoint, "https://example.org")
            self.assertTrue(page.custom_api.isHidden())
            page.provider_combo.setCurrentIndex(1)
            self.assertFalse(page.custom_api.isHidden())
            page.endpoint_edit.setText("https://proxy.example.net/")
            page._save_ai()
            self.assertNotIn("https://proxy.example.net", keys)
            page._save_ai()
            self.assertEqual(keys["https://proxy.example.net"], "demo")
            page.provider_combo.setCurrentIndex(1)
            page._save_ai()
            saved = config.load_settings()
            self.assertEqual(saved.ai_api_key, "demo")
            self.assertEqual(saved.ai_other_endpoint, ENDPOINT)

    def test_vision(self):
        page = AiPage("#aaaaaa", config.Settings(ai_api_key="demo"))
        self.addCleanup(page.deleteLater)
        image = QImage(10, 10, QImage.Format.Format_RGB32)
        image.fill(0)
        page._paste_image([image])
        page.input.setPlainText("Что здесь?")
        with patch.object(AiRequestWorker, "start"):
            page.send(shortcut=True)
        worker = page._worker
        self.assertIsNotNone(worker.entries)
        base = "https://example.com/v1"
        for endpoint in (base, base + "/", base + "/chat/completions/", "https://example.org/"):
            with patch.object(Request, "post", return_value={"choices":[{"message":{"content":"OK"}}]}) as post:
                result = agent.loop(worker, lambda m: worker.request.complete(endpoint, MODEL, "demo", m), None)
                self.assertEqual(result, "OK")
                url, body, headers, _ = post.call_args.args
                self.assertEqual(url, (base if endpoint.startswith(base) else "https://example.org") + "/chat/completions")
                self.assertEqual(headers["Authorization"], "Bearer demo")
                data = json.loads(body)
                self.assertEqual(set(data), {"model", "messages", "stream"})
                system, user = data["messages"]
                self.assertEqual(system["role"], "system")
                self.assertIn("[CMD:WEB_SEARCH:", system["content"])
                part = user["content"][1]
                self.assertEqual(part["type"], "image_url")
                self.assertTrue(part["image_url"]["url"].startswith("data:image/jpeg;base64,/9j/"))
        worker.finished.emit()
