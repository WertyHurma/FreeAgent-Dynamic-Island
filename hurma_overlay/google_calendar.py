"""Google Calendar for the signed-in user's primary calendar. Blocking API: use a worker."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import wraps
import json
import logging
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading

import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .storage import app_root, data_root


SCOPE = "https://www.googleapis.com/auth/calendar"
TOKEN_URI = "https://oauth2.googleapis.com/token"
_AUTH_URIS = {"https://accounts.google.com/o/oauth2/auth", "https://accounts.google.com/o/oauth2/v2/auth"}
_FIELDS = "id,etag,status,summary,description,start,end,recurringEventId,recurrence,extendedProperties/private"
_LOCK = threading.RLock()


class CalendarError(Exception):
    """Safe to display: never includes a URL, token, client JSON, or event body."""


def _operation(method):
    @wraps(method)
    def safe(self, *args, **kwargs):
        try:
            with _LOCK:
                return method(self, *args, **kwargs)
        except CalendarError:
            raise
        except RefreshError:
            raise CalendarError("Google не обновил токен. Проверьте сеть или войдите заново.") from None
        except HttpError as exc:
            status = exc.resp.status
            detail = {401: "Нужен повторный вход.", 403: "Проверьте разрешения и включение Calendar API.",
                      404: "Событие не найдено.", 409: "Конфликт события.",
                      412: "Событие изменилось. Обновите список.",
                      429: "Слишком много запросов. Попробуйте позже."}.get(status, "Попробуйте позже.")
            raise CalendarError(f"Ошибка Google Calendar ({status}). {detail}") from None
        except Exception:
            raise CalendarError("Не удалось выполнить запрос Google Calendar. Проверьте сеть, доступ к файлам и повторите.") from None
    return safe


def _regular(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(s.st_mode) and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _json(path, label):
    if _regular(path) and path.stat().st_size <= 128 * 1024:
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(obj, dict):
                return obj
        except (ValueError, UnicodeError):
            pass
    raise CalendarError("Не удалось прочитать " + label + ".")


def _desktop_client(root):
    override = root / "credentials.json"
    if os.path.lexists(override):
        path = override
    else:
        folder = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else app_root()
        path = folder / "credentials.json"
    if not os.path.lexists(path):
        raise CalendarError(r"Поместите credentials.json типа «Приложение для ПК» в %APPDATA%\FreeAgent.")
    data = _json(path, "credentials.json")
    cfg = data.get("installed")
    if (set(data) != {"installed"} or not isinstance(cfg, dict)
            or cfg.get("auth_uri") not in _AUTH_URIS or cfg.get("token_uri") != TOKEN_URI
            or not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", str(cfg.get("client_id", "")), re.ASCII)
            or not isinstance(cfg.get("client_secret"), str) or not cfg["client_secret"].strip()):
        raise CalendarError("Нужен OAuth-клиент Google типа «Приложение для ПК» с официальными адресами Google.")
    # Never pass through optional external endpoint, environment or client type overrides.
    return {"installed": {k: cfg[k] for k in ("client_id", "client_secret", "auth_uri", "token_uri")}}


def _authorized(creds):
    scopes = creds.granted_scopes if creds.granted_scopes is not None else creds.scopes
    if isinstance(scopes, str):
        scopes = scopes.split()
    if SCOPE not in (scopes or ()):
        raise CalendarError("Доступ к календарю не предоставлен. Повторите вход с разрешением Google Calendar.")


def _service(creds):
    http = AuthorizedHttp(creds, http=httplib2.Http(timeout=25))
    return build("calendar", "v3", http=http, cache_discovery=False, static_discovery=True)


def _primary(service):
    value = service.calendars().get(calendarId="primary", fields="id").execute().get("id")
    if not isinstance(value, str) or not value:
        raise CalendarError("Google не вернул идентификатор основного календаря.")
    return value


def _moment(obj):
    if obj.get("dateTime"):
        value = datetime.fromisoformat(obj["dateTime"].replace("Z", "+00:00"))
        if value.utcoffset() is None:
            # On Windows Qt has IANA time zones even without Python's optional tzdata.
            from PyQt6.QtCore import QDateTime, QTimeZone
            zone = QTimeZone(obj.get("timeZone", "").encode())
            local = QDateTime(value.date(), value.time(), zone)
            if not zone.isValid() or not local.isValid():
                raise CalendarError("Google вернул время без известного часового пояса.")
            value = datetime.fromtimestamp(local.toMSecsSinceEpoch() / 1000, timezone.utc)
        return value.astimezone()
    return date.fromisoformat(obj["date"])


def _event(raw, account):
    return dict(id=raw["id"], account_id=account, summary=raw.get("summary") or "Без названия",
                description=raw.get("description", ""), start=_moment(raw["start"]), end=_moment(raw["end"]),
                all_day="date" in raw["start"], recurring=bool(raw.get("recurringEventId") or raw.get("recurrence")))


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise CalendarError("Укажите время с часовым поясом.")
    return value.astimezone(timezone.utc)


def _bounds(start, end):
    if isinstance(start, datetime) and isinstance(end, datetime):
        if _utc(end) > _utc(start):
            return {"start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}
    elif type(start) is date and type(end) is date and end > start:
        return {"start": {"date": start.isoformat()}, "end": {"date": end.isoformat()}}
    raise CalendarError("Дата окончания должна быть позже начала и того же типа.")


def _title(summary):
    if not isinstance(summary, str) or not summary.strip():
        raise CalendarError("Укажите название события.")
    return summary.strip()


def _identifier(value):
    if not isinstance(value, str) or not value or len(value) > 1100 or re.search(r"[\s/?#\\\x00-\x1f]", value):
        raise CalendarError("Неверный идентификатор события.")
    return value


class GoogleCalendar:
    def __init__(self):
        self.root = data_root()
        self.token_file = self.root / "google_calendar_token.json"

    def has_token(self):
        return _regular(self.token_file)

    def _save(self, creds):
        _authorized(creds)
        if not creds.refresh_token:
            raise CalendarError("Google не выдал токен для фонового обновления. Повторите вход с согласием.")
        raw = json.loads(creds.to_json())
        blob = {k: raw[k] for k in ("token", "refresh_token", "expiry", "client_id") if k in raw}
        blob["scopes"] = [SCOPE]
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, prefix=".google-token-",
                                         suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            try:
                json.dump(blob, f)
                f.flush()
                os.fsync(f.fileno())
            except BaseException:
                f.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp, self.token_file)
        finally:
            tmp.unlink(missing_ok=True)

    def _restore(self):
        if not self.has_token():
            raise CalendarError("Войдите в Google Calendar.")
        cfg = _desktop_client(self.root)["installed"]
        raw = _json(self.token_file, "google_calendar_token.json")
        scopes = raw.get("scopes")
        if (raw.get("client_id") != cfg["client_id"] or not isinstance(scopes, list) or SCOPE not in scopes
                or not isinstance(raw.get("refresh_token"), str) or not raw["refresh_token"]):
            raise CalendarError("Токен не соответствует OAuth-клиенту или разрешениям. Войдите заново.")
        # Reconstruct only the known OAuth type; never load credentials from an arbitrary URL/type.
        info = {k: raw[k] for k in ("token", "refresh_token", "expiry", "client_id") if k in raw}
        info.update(client_secret=cfg["client_secret"], token_uri=TOKEN_URI)
        return Credentials.from_authorized_user_info(info, scopes=[SCOPE])

    @_operation
    def login(self):
        cfg = _desktop_client(self.root)
        flow = InstalledAppFlow.from_client_config(cfg, scopes=[SCOPE], autogenerate_code_verifier=True)
        # Prevent third-party INFO/DEBUG records from containing callback query parameters or token bodies.
        loggers = [logging.getLogger(n) for n in ("google_auth_oauthlib.flow", "requests_oauthlib.oauth2_session",
                   "oauthlib.oauth2.rfc6749.clients.base", "oauthlib.oauth2.rfc6749.parameters")]
        levels = [logger.level for logger in loggers]
        try:
            for logger in loggers:
                logger.setLevel(max(logging.WARNING, logger.getEffectiveLevel()))
            creds = flow.run_local_server(host="127.0.0.1", port=0, timeout_seconds=180, open_browser=True,
                    authorization_prompt_message=None, success_message="FreeAgent: you can close this tab.",
                    access_type="offline", prompt="select_account consent")
        finally:
            for logger, level in zip(loggers, levels):
                logger.setLevel(level)
            flow.oauth2session.close()
        _authorized(creds)
        with _service(creds) as service:
            account = _primary(service)
        self._save(creds)  # Keep a previous working account intact if consent/identity verification failed.
        return account

    @_operation
    def disconnect(self):
        self.token_file.unlink(missing_ok=True)

    @contextmanager
    def _session(self, expected=None):
        creds = self._restore()
        if not creds.valid:
            request = Request()
            try:
                creds.refresh(request)
            finally:
                request.session.close()
            self._save(creds)
        previous = (creds.token, creds.refresh_token, creds.expiry)
        with _service(creds) as service:
            try:
                account = _primary(service)
                if expected is not None and account != expected:
                    raise CalendarError("Это событие связано с другим аккаунтом Google.")
                yield service.events(), account
            finally:
                if (creds.token, creds.refresh_token, creds.expiry) != previous:
                    self._save(creds)  # AuthorizedHttp can also refresh on HTTP 401.

    @_operation
    def account_id(self):
        with self._session() as (_, account):
            return account

    @_operation
    def list_events(self, start, end):
        start, end = _utc(start), _utc(end)
        if end <= start:
            raise CalendarError("Неверный диапазон дат.")
        with self._session() as (events, account):
            opts = dict(calendarId="primary", timeMin=start.isoformat(), timeMax=end.isoformat(), timeZone="UTC",
                        singleEvents=True, orderBy="startTime", showDeleted=False, maxResults=500,
                        fields=f"nextPageToken,items({_FIELDS})")
            rows, seen = [], set()
            while True:
                page = events.list(**opts).execute()
                rows.extend(_event(raw, account) for raw in page.get("items", []) if raw.get("status") != "cancelled")
                token = page.get("nextPageToken")
                if not token:
                    return rows
                if token in seen:
                    raise CalendarError("Google повторил страницу календаря. Обновите список.")
                seen.add(token)
                opts["pageToken"] = token

    @staticmethod
    def _get(events, event_id):
        try:
            raw = events.get(calendarId="primary", eventId=_identifier(event_id), timeZone="UTC",
                             fields=_FIELDS).execute()
        except HttpError as exc:
            if exc.resp.status in (404, 410):
                return None
            raise
        return raw if raw.get("status") != "cancelled" else None

    @_operation
    def get(self, event_id, *, account_id=None):
        with self._session(account_id) as (events, account):
            raw = self._get(events, event_id)
            return _event(raw, account) if raw is not None else None

    @_operation
    def insert(self, summary, start, end, description="", *, client_id=None, account_id=None):
        body = dict(summary=_title(summary), description=description, **_bounds(start, end))
        if client_id is not None:
            if not isinstance(client_id, str) or not re.fullmatch(r"[0-9a-v]{5,1024}", client_id):
                raise CalendarError("Неверный идентификатор нового события.")
            body.update(id=client_id, extendedProperties={"private": {"freeagentCreationId": client_id}})
        with self._session(account_id) as (events, account):
            try:
                raw = events.insert(calendarId="primary", body=body, fields=_FIELDS).execute()
            except HttpError as exc:
                if exc.resp.status != 409 or not client_id:
                    raise
                raw = self._get(events, client_id)
                if not raw or raw.get("extendedProperties", {}).get("private", {}).get("freeagentCreationId") != client_id:
                    raise CalendarError("Не удалось подтвердить ранее созданное событие. Ничего не перезаписано.") from None
            return _event(raw, account)

    @_operation
    def update(self, event_id, *, summary=None, start=None, end=None, description=None, account_id=None):
        with self._session(account_id) as (events, account):
            old = self._get(events, event_id)
            if old is None:
                raise CalendarError("Событие уже удалено из Google Calendar.")
            body = {}
            if summary is not None:
                body["summary"] = _title(summary)
            if description is not None:
                body["description"] = description
            if start is not None or end is not None:
                a, b = _moment(old["start"]), _moment(old["end"])
                start = a if start is None else start
                if end is None:
                    if isinstance(start, datetime) and isinstance(a, datetime) and isinstance(b, datetime):
                        end = (_utc(start) + (_utc(b) - _utc(a))).astimezone()
                    elif type(start) is date and type(a) is date and type(b) is date:
                        end = start + (b - a)
                    else:
                        raise CalendarError("При смене типа события укажите дату окончания.")
                body.update(_bounds(start, end))
            if not body:
                return _event(old, account)
            req = events.patch(calendarId="primary", eventId=event_id, body=body, fields=_FIELDS)
            if old.get("etag"):
                req.headers["If-Match"] = old["etag"]
            return _event(req.execute(), account)

    @_operation
    def delete(self, event_id, *, account_id=None):
        with self._session(account_id) as (events, _):
            try:
                events.delete(calendarId="primary", eventId=_identifier(event_id)).execute()
            except HttpError as exc:
                if exc.resp.status not in (404, 410):
                    raise
