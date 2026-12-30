"""GigaChat and OpenAI-compatible requests. No credentials in redirects or logs."""
import base64
import http.client
import json
import re
from pathlib import Path
import select
import time
import socket
import ssl
import threading
from urllib.parse import urlsplit
import uuid

KEY_HINT = "Чтобы помощник заработал, укажите бесплатный ключ GigaChat в настройках AI"
GIGA_ENDPOINT = "https://gigachat.devices.sberbank.ru/api/v1"
GIGA_MODEL = "GigaChat-2-Max"
ENDPOINT, MODEL = GIGA_ENDPOINT, GIGA_MODEL
AUTH = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
HOSTS = {"gigachat.devices.sberbank.ru", "api.giga.chat"}

ACTION = re.compile(
    r"\b(?:откр[оы]|най(?:ди|ти)|поиск|поищи|запус|включ|выключ|отключ|"
    r"закр[оы]|громкост|звук|скриншот|снимок|перезагру|заблокиру|сверн|разверн|"
    r"переключ|скопир|сохрани|созда|постав|таймер|убав|прибав|сдела|покаж|"
    r"приглуш|останов|выполн|заверш|удал|увелич|уменьш|воспроизвед|пауза)", re.I)
REMINDER = ("\n[Системное напоминание: если запрос требует действия на ПК, обязательно вставь "
            "соответствующий тег [CMD:...], не пиши просто «Открываю» без тега.]")


def provider_endpoint(endpoint):
    address = endpoint.strip().rstrip("/")
    url = urlsplit(address)
    if (url.scheme == "https" and url.netloc.lower() in ("sberbank.ru", "www.sberbank.ru")
            and not url.query and not url.fragment):
        return GIGA_ENDPOINT
    return address


def tls_context(host, port=None):
    if ((host == urlsplit(AUTH).hostname and port == 9443)
            or (host == urlsplit(GIGA_ENDPOINT).hostname and port in (None, 443))):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context()
    if host in HOSTS or host == urlsplit(AUTH).hostname:
        bundle = Path(__file__).with_name("gigachat_ca.pem")
        ctx.load_verify_locations(cadata=bundle.read_text(encoding="ascii"))
    return ctx


def check_tls():
    """Probe the packaged HTTP transport without sending credentials or messages."""
    failures = 0
    for bit, url in enumerate((AUTH, GIGA_ENDPOINT, "https://api.giga.chat/v1")):
        u = urlsplit(url)
        try:
            conn = https_connection(u)
            try:
                conn.connect()
            finally:
                conn.close()
        except OSError:
            failures |= 1 << bit
    return failures


def https_connection(u):
    host = u.hostname.rstrip(".")
    return http.client.HTTPSConnection(host, u.port, context=tls_context(host, u.port), timeout=15)


class ResponseError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Request:
    def __init__(self):
        self.stopped = threading.Event()
        self.conn = None

    def cancel(self):
        self.stopped.set()
        sock = getattr(self.conn, "sock", None)
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def check(self):
        if self.stopped.is_set():
            raise InterruptedError("Запрос остановлен")

    def post(self, url, data, headers, stage):
        self.check()
        u = urlsplit(url)
        if u.scheme == "https":
            conn = https_connection(u)
        elif u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"):
            conn = http.client.HTTPConnection(u.hostname, u.port, timeout=15)
        else:
            raise ValueError("Нужен HTTPS или локальный сервер.")
        self.conn = conn
        try:
            try:
                conn.connect()
            except ssl.SSLCertVerificationError as exc:
                raise ResponseError(0, f"{stage} · {u.hostname}: не удалось подтвердить сертификат сервера "
                                    f"({exc.verify_message}). Проверьте дату Windows и сертификаты сетевого прокси.") from exc
            except TimeoutError as exc:
                raise ResponseError(0, f"{stage} · Не удалось подключиться к {u.hostname} за 15 секунд. "
                                    "Проверьте соединение и повторите запрос.") from exc
            self.check()
            conn.sock.settimeout(120)
            conn.request("POST", u.path, body=data, headers={"Accept":"application/json", **headers})
            # On Winsock, shutdown() alone may leave a buffered status-line read blocked.
            deadline = time.monotonic() + 120
            while not (isinstance(conn.sock, ssl.SSLSocket) and conn.sock.pending()):
                self.check()
                if select.select([conn.sock], [], [], .10)[0]:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("Сервер не ответил за 120 секунд")
            self.check()
            reply = conn.getresponse()
            if not 200 <= reply.status < 300:
                reason = {400:"Проверьте параметры запроса", 401:"Проверьте ключ", 403:"Нет доступа к модели",
                          404:"Проверьте адрес и модель", 429:"Превышен лимит запросов",
                          504:"Сервис не ответил вовремя. Повторите запрос позже"}.get(reply.status, "Ошибка сервера")
                raise ResponseError(reply.status, f"{stage} · HTTP {reply.status}. {reason}.")
            raw = reply.read(16 * 1024 * 1024)
            self.check()
            return json.loads(raw)
        finally:
            conn.close()
            self.conn = None

    def model_post(self, url, data, headers, stage):
        try:
            return self.post(url, data, headers, stage)
        except ResponseError as error:
            if not url.startswith(GIGA_ENDPOINT + "/") or error.status not in (0, 404, 502, 503, 504):
                raise
            self.check()
            try:
                return self.post("https://api.giga.chat/v1" + url[len(GIGA_ENDPOINT):], data, headers, stage)
            except ResponseError as fallback:
                raise ResponseError(fallback.status, f"{error} Резервный адрес: {fallback}") from fallback

    def upload(self, base, data_url, auth):
        meta, encoded = data_url.split(",", 1)
        mime = meta.split(";")[0].removeprefix("data:")
        if mime not in ("image/png", "image/jpeg", "image/webp", "image/bmp"):
            raise ValueError("Для GigaChat выберите PNG, JPEG, BMP или WebP.")
        ext = mime.split("/")[1]
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\ngeneral\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="image.{ext}"\r\n'
                f'Content-Type: {mime}\r\n\r\n').encode() + base64.b64decode(encoded, validate=True)
        body += f"\r\n--{boundary}--\r\n".encode()
        return self.model_post(base+"/files", body, {**auth, "Content-Type":"multipart/form-data; boundary="+boundary},
                         "Загрузка изображения")["id"]

    def complete(self, endpoint, model, key, messages):
        base = provider_endpoint(endpoint).removesuffix("/chat/completions")
        u = urlsplit(base)
        giga = (u.hostname or "").rstrip(".") in HOSTS
        if not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("Проверьте Endpoint.")
        if giga and (u.scheme != "https" or u.port not in (443, None)):
            raise ValueError("Для GigaChat необходим HTTPS на порту 443.")
        if giga and not key.strip():
            raise ValueError(KEY_HINT)
        if not u.path and giga:
            base += "/api/v1" if u.hostname == "gigachat.devices.sberbank.ru" else "/v1"
        if giga:
            credentials = key.strip().removeprefix("Basic ").strip()
            key = self.post(AUTH, b"scope=GIGACHAT_API_PERS",
                            {"Authorization":"Basic "+credentials, "RqUID":str(uuid.uuid4()),
                             "Content-Type":"application/x-www-form-urlencoded"}, "Авторизация")["access_token"]
        auth = {"Authorization":"Bearer "+key} if key else {}
        normalized = []
        for msg in messages:
            if giga and isinstance(msg["content"], list):
                parts = msg["content"]
                ids = [self.upload(base, x["image_url"]["url"], auth) for x in parts if x["type"]=="image_url"]
                msg = dict(msg, content="\n".join(x["text"] for x in parts if x["type"]=="text")
                           or "Опиши изображение.", attachments=ids)
            normalized.append(msg)
        if giga and normalized and normalized[0]["role"] == "system" and "[CMD:LAUNCH:" in normalized[0]["content"]:
            last = normalized[-1]
            text = last["content"]
            if (last["role"] == "user" and not text.startswith("[Результат инструмента")
                    and ACTION.search(text.partition("\n\n--- Файл:")[0])):
                normalized[-1] = dict(last, content=text + REMINDER)
        data = json.dumps(dict(model=model, messages=normalized, stream=False), ensure_ascii=False).encode()
        response = self.model_post(base+"/chat/completions", data, {**auth, "Content-Type":"application/json"}, "Чат")
        choices = response.get("choices") or []
        content = (choices[0].get("message") or {}).get("content") if choices else None
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Модель не вернула текст ответа. Попробуйте изменить запрос.")
        return content
