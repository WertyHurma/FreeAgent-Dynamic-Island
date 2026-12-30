import os
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from hurma_overlay import agent
from hurma_overlay.assistant_api import Request, GIGA_ENDPOINT as ENDPOINT
from hurma_overlay.config import Settings
from hurma_overlay.ui.pages import AiPage

app = QApplication.instance() or QApplication([])


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.worker = SimpleNamespace(messages=[{"role":"user","content":"тест"}],
                                      request=Request(), entries=[])

    def test_limit_and_hidden_feedback(self):
        contexts = []
        def complete(messages):
            contexts.append(list(messages))
            return "[CMD:FIND:example]"
        with patch.object(agent, "execute", return_value=r"D:\example") as execute:
            answer = agent.loop(self.worker, complete, lambda *args: True)
        self.assertEqual(execute.call_count, 3)
        self.assertEqual(contexts[0][0]["role"], "system")
        self.assertIn("Результат инструмента", str(contexts[1][-1]))
        self.assertEqual(len(self.worker.messages), 1)
        self.assertNotIn("[CMD:", answer)
        self.assertIn("лимит", answer)

    def test_channel_search_and_fallback(self):
        from urllib.parse import quote_plus
        real = agent.call
        for name, expected in [("Rust", "https://www.youtube.com/@Rust"),
                               ("Мой канал", "https://www.youtube.com/results?search_query=" + quote_plus("Мой канал"))]:
            def bridge(action, arg):
                if action == "web_search":
                    return [{"title":"Rust", "url":"https://www.youtube.com/@Rust/videos", "snippet":"demo"}]
                return real(action, arg)
            contexts = []
            answers = iter([f"[CMD:WEB_SEARCH:youtube канал {name}][CMD:LAUNCH:vk]",
                            "Открываю [CMD:LAUNCH:https://youtube.com/@fake]"])
            def complete(messages):
                contexts.append(messages)
                return next(answers)
            with patch.object(agent, "call", bridge), patch.object(os, "startfile") as launch:
                answer = agent.loop(self.worker, complete, lambda *args: True)
                launch.assert_called_once_with(expected)
            self.assertIn("Результат инструмента WEB_SEARCH: Rust — https://www.youtube.com/@Rust/videos — demo",
                          str(contexts[-1][-1]))
            self.assertNotIn("[CMD:", answer)

    def test_history_and_json(self):
        import json
        from hurma_overlay.assistant_api import REMINDER
        self.worker.messages = [{"role":"user","content":"открой вк"}]
        with patch.object(os, "startfile") as launch:
            for i in range(7):
                answer = agent.loop(self.worker, lambda _: "Открываю [CMD:LAUNCH:ВК]", lambda *args: True)
                self.assertNotIn("[CMD:", answer)
                self.worker.messages.extend([{"role":"assistant", "content":self.worker.api_reply},
                                             {"role":"user", "content":"открой вк"}])
            self.assertEqual(launch.call_count, 7)
        request = self.worker.request
        with patch.object(request, "post", side_effect=[{"access_token":"sample"},
                {"choices":[{"message":{"content":"OK"}}]}]) as post:
            agent.loop(self.worker, lambda m: request.complete(ENDPOINT, "model", "demo", m), None)
            messages = json.loads(post.call_args.args[1])["messages"]
        self.assertEqual(len(messages), 10)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[-2]["content"], "Открываю [CMD:LAUNCH:ВК]")
        self.assertEqual(messages[-1]["content"], "открой вк" + REMINDER)
        self.assertNotIn(REMINDER, str(self.worker.messages))

    def test_silence_timer_and_shutdown(self):
        agent.call("dnd", enabled=True)
        try:
            self.assertEqual(agent.call("alerts"), [])
        finally:
            agent.call("dnd", enabled=False)
        from unittest.mock import Mock, call
        from hurma_overlay.ui import sound
        page = sound.SoundPage("#aaaaaa", Mock())
        self.addCleanup(page.deleteLater)
        page.actions = Mock()
        volume = Mock()
        volume.GetMute.side_effect = [False, True, False, True]
        with patch.object(sound, "call") as native, patch.object(
                sound, "sessions", return_value={"Telegram":{"test":volume}}):
            page.stop()
            native.assert_not_called()
            page.start(1)
            page.until = time.time() - 2
            page.tick()
            page.start(1)
            page.stop()
            page.stop()
            self.assertEqual(native.call_args_list, [call("dnd", enabled=True),
                                                    call("dnd", enabled=False)] * 2)
            self.assertEqual(volume.SetMute.call_args_list, [call(1, None), call(0, None)] * 2)
            self.assertEqual(page.actions.silence.call_count, 2)

    def test_declined_command(self):
        def deny(*args):
            raise agent.Declined()
        with patch.object(agent, "run_process") as run:
            answer = agent.loop(self.worker, lambda _: "[CMD:PS:Write-Output 1]", deny)
            run.assert_not_called()
        self.assertIn("отменено", answer)

    def test_local_powershell(self):
        result = agent.execute("PS", "Write-Output 'проверка'", lambda *args: True,
                               self.worker.request, [])
        self.assertIn("проверка", result)

    def test_screenshot_preview_and_upload(self):
        image = "data:image/png;base64,AAAA"
        events = []
        contexts = []
        answers = iter(["[CMD:SCREENSHOT]", "На экране окно"])
        def complete(messages):
            contexts.append(list(messages))
            return next(answers)
        def ui(title, payload):
            events.append((title, payload))
            return image if title == "@screen" else True
        text = agent.loop(self.worker, complete, ui)
        self.assertEqual(events[-1][1], image)
        self.assertEqual(contexts[-1][-1]["content"][0]["image_url"]["url"], image)
        self.assertNotIn(image, text)
        self.assertNotIn(image, str(self.worker.messages))

    def test_no_upload_without_approval(self):
        def ui(title, payload):
            if title.startswith("Отправить"):
                raise agent.Declined()
        with patch.object(agent, "execute", return_value="private result"), patch.object(
                agent, "system_prompt", return_value={}) as _:
            from unittest.mock import Mock
            complete = Mock(return_value="[CMD:FIND:test]")
            result = agent.loop(self.worker, complete, ui)
            self.assertEqual(complete.call_count, 1)
            self.assertNotIn("private result", result)

    def test_kill_and_power_cancel(self):
        def deny(*args):
            raise agent.Declined()
        with patch.object(agent, "run_process") as run:
            for tag in ("[CMD:KILL:test.exe]", "[CMD:POWER:RESTART:1]"):
                result = agent.loop(self.worker, lambda _: tag, deny)
                self.assertIn("отменено", result)
            run.assert_not_called()

    def test_launcher(self):
        from pathlib import Path
        path = str(Path(__file__).resolve())
        self.assertEqual(agent.resolve("проба", [{"name":"Проба","path":path}]), path)
        self.assertEqual(agent.resolve("https://example.com/a?b=1&c=2", []), "https://example.com/a?b=1&c=2")

    def test_endpoint(self):
        self.assertTrue(agent.enabled(ENDPOINT))
        self.assertFalse(agent.enabled(ENDPOINT.replace(".ru/", ".ru.invalid/")))

    def test_ui_feedback(self):
        settings = Settings()
        settings.ai_api_key = "demo"
        page = AiPage("#aaaaaa", settings)
        self.addCleanup(page.deleteLater)
        answers = iter(["Проверяю [CMD:PS:Write-Output 42]", "Ответ 42"])
        calls = []
        def complete(*args):
            calls.append(list(args[-1]))
            return next(answers)
        with patch.object(Request, "complete", complete), patch.object(agent, "run_process", return_value="42"):
            page.input.setPlainText("тест")
            page.send()
            approvals = []
            deadline = time.monotonic() + 5
            while page._worker and time.monotonic() < deadline:
                app.processEvents()
                if page.agent_panel.pending:
                    approvals.append(page.agent_panel.preview.toPlainText())
                    page.agent_panel.resolve(True)
                time.sleep(.005)
            if page._worker:
                page.submit_or_stop()
                self.fail("worker stalled")
            self.assertEqual(approvals, ["Write-Output 42", "42"])
            self.assertEqual(len(calls), 2)
            self.assertIn("Ответ 42", page.chat.toPlainText())
            self.assertNotIn("[CMD:", page.chat.toPlainText())
            self.assertIn("[CMD:PS:Write-Output 42]", page.history[-1]["content"])
            self.assertNotIn("Результат инструмента", str(page.history))
