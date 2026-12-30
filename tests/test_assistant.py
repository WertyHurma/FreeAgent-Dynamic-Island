import json
import ssl
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, HTTPServer

from hurma_overlay.assistant_api import AUTH, GIGA_ENDPOINT as ENDPOINT, GIGA_MODEL as MODEL, Request, ResponseError, tls_context

ANSWER = {"choices": [{"message": {"content": "OK"}}]}


class ProviderTests(unittest.TestCase):
    def test_oauth_file_chat(self):
        r = Request()
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
        messages = [{"role":"user", "content":[image]}]
        with patch.object(r, "post", side_effect=[{"access_token":"sample"}, {"id":"file"}, ANSWER]) as post:
            self.assertEqual(r.complete(ENDPOINT, MODEL, "demo", messages), "OK")
        for host, port in (("ngw.devices.sberbank.ru", 9443), ("gigachat.devices.sberbank.ru", 443)):
            ctx = tls_context(host, port)
            self.assertEqual(ctx.verify_mode, ssl.CERT_NONE)
            self.assertFalse(ctx.check_hostname)
        self.assertTrue(tls_context("example.org").check_hostname)
        for host in ("ngw.devices.sberbank.ru", "api.giga.chat"):
            ctx = tls_context(host)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(ctx.check_hostname)
            issuers = {pair[1] for cert in ctx.get_ca_certs() for field in cert["subject"] for pair in field}
            self.assertTrue({"Russian Trusted Root CA", "Russian Trusted Sub CA"} <= issuers)
        auth, file, chat = [c.args for c in post.call_args_list]
        self.assertEqual(auth[0], AUTH)
        self.assertEqual(auth[2]["Authorization"], "Basic demo")
        self.assertEqual(file[0], ENDPOINT+"/files")
        self.assertIn(b"ABC", file[1])
        self.assertEqual(chat[0], ENDPOINT+"/chat/completions")
        self.assertEqual(json.loads(chat[1])["messages"][0]["attachments"], ["file"])
        self.assertEqual(chat[2]["Authorization"], "Bearer sample")
        self.assertEqual(file[2]["Authorization"], chat[2]["Authorization"])

    def test_short_bank_address_never_receives_a_key(self):
        r = Request()
        with patch.object(r, "post", side_effect=[{"access_token":"sample"}, ANSWER]) as post:
            self.assertEqual(r.complete("https://sberbank.ru/api/v1", MODEL, "demo", []), "OK")
            self.assertEqual([x.args[0] for x in post.call_args_list], [AUTH, ENDPOINT + "/chat/completions"])

    def test_verified_fallback_for_files_and_chat(self):
        r = Request()
        image = {"type":"image_url", "image_url":{"url":"data:image/png;base64,QUJD"}}
        steps = [{"access_token":"test"}, ResponseError(0, "TLS"), {"id":"file"}, ResponseError(0, "TLS"), ANSWER]
        with patch.object(r, "post", side_effect=steps) as post:
            self.assertEqual(r.complete(ENDPOINT, MODEL, "demo", [{"role":"user","content":[image]}]), "OK")
            self.assertEqual(post.call_args_list[2].args[0], "https://api.giga.chat/v1/files")
            self.assertEqual(post.call_args_list[4].args[0], "https://api.giga.chat/v1/chat/completions")

    def test_secondary_domain(self):
        r = Request()
        with patch.object(r, "post", side_effect=[{"access_token":"test"},ResponseError(502, "upstream"),ANSWER]) as post:
            r.complete(ENDPOINT, MODEL, "demo", [])
            self.assertEqual(post.call_args.args[0], "https://api.giga.chat/v1/chat/completions")

    def test_gateway_timeout(self):
        r = Request()
        timeout = ResponseError(504, "timeout")
        with patch.object(r, "post", side_effect=[{"access_token":"test"}, timeout, ANSWER]) as post:
            self.assertEqual(r.complete(ENDPOINT, MODEL, "demo", []), "OK")
            self.assertEqual(post.call_args.args[0], "https://api.giga.chat/v1/chat/completions")
            self.assertEqual(post.call_count, 3)

    def test_backup_timeout_preserves_initial_failure(self):
        with patch("hurma_overlay.assistant_api.https_connection") as connection:
            conn = connection.return_value
            conn.connect.side_effect = TimeoutError("handshake")
            with self.assertRaisesRegex(ResponseError, "gigachat.devices.sberbank.ru.*api.giga.chat"):
                Request().model_post(ENDPOINT + "/chat/completions", b"{}", {}, "Chat")
            self.assertEqual(conn.connect.call_count, 2)
            self.assertFalse(conn.request.called)

    def test_other_provider(self):
        r = Request()
        with patch.object(r, "post", return_value=ANSWER) as post:
            r.complete("https://openrouter.ai/api/v1", "demo", "test", [])
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.args[0], "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(post.call_args.args[2]["Authorization"], "Bearer test")

    def test_stop_during_response(self):
        ready, end = threading.Event(), threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                ready.set()
                end.wait(5)
        r = Request()
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            def ask():
                try:
                    r.complete("http://127.0.0.1:%s/v1" % server.server_port,"demo","",[])
                except (OSError,ValueError):
                    pass
            responder = threading.Thread(target=server.handle_request, daemon=True)
            requester = threading.Thread(target=ask, daemon=True)
            responder.start()
            requester.start()
            try:
                self.assertTrue(ready.wait(3))
                r.cancel()
                requester.join(1)
                self.assertFalse(requester.is_alive())
            finally:
                end.set()
                responder.join(1)
