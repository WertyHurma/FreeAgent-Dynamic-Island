"""Offline Google Calendar contract. All files are synthetic, all API calls are mocked."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
import httplib2
from hurma_overlay import google_calendar as gc

UTC = timezone.utc
START = datetime(2027, 1, 1, 10, tzinfo=timezone(timedelta(hours=3)))
END = START + timedelta(minutes=45)
CLIENT = {"installed": {"client_id": "123-fixture.apps.googleusercontent.com", "client_secret": "fixture-only",
          "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": gc.TOKEN_URI}}
ACCOUNT = "primary-fixture@example.invalid"
ID = "11223344556677889900112233445566"


def http_error(code):
    return HttpError(httplib2.Response({"status": str(code)}), b'{"error":{"message":"do-not-display-fixture"}}')


def credential(*, expired=False, granted=None):
    return Credentials("fixture-access", refresh_token="fixture-refresh", client_id=CLIENT["installed"]["client_id"],
             client_secret="fixture-only", token_uri=gc.TOKEN_URI, scopes=[gc.SCOPE], granted_scopes=granted,
             expiry=datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=-1 if expired else 1))


def event(**changes):
    return dict({"id": ID, "status": "confirmed", "etag": '"fixture-tag"', "summary": "Sample",
          "description": "Synthetic note", "start": {"dateTime": START.isoformat()},
          "end": {"dateTime": END.isoformat()}}, **changes)


class CalendarBackendTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, APPDATA=str(base / "Roaming")))
        self.socket = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("no network")))
        self.browser = self.enterContext(patch("webbrowser.open", side_effect=AssertionError("no browser")))
        self.cal = gc.GoogleCalendar()
        self.cal.root.mkdir(parents=True)
        self.override = self.cal.root / "credentials.json"
        self.override.write_text(json.dumps(CLIENT), encoding="utf-8")
        self.svc = MagicMock()
        self.svc.__enter__.return_value = self.svc
        self.svc.calendars.return_value.get.return_value.execute.return_value = {"id": ACCOUNT}
        self.api = self.svc.events.return_value
        self.transport = self.enterContext(patch.object(gc, "_service", return_value=self.svc))
        self.cal._save(credential())

    def tearDown(self):
        self.socket.assert_not_called()
        self.browser.assert_not_called()

    def test_credential_lookup_dev_frozen_appdata_and_invalid_override(self):
        self.override.unlink()
        project = self.cal.root.parent / "dev"
        bundled = self.cal.root.parent / "bundled"
        for folder in (project, bundled):
            folder.mkdir()
            cfg = dict(CLIENT["installed"], client_secret=folder.name)
            (folder / "credentials.json").write_text(json.dumps({"installed": cfg}))
        with patch.object(gc, "app_root", return_value=project):
            self.assertEqual(gc._desktop_client(self.cal.root)["installed"]["client_secret"], "dev")
        with patch.object(gc.sys, "_MEIPASS", str(bundled), create=True), patch.object(gc.sys, "frozen", True, create=True):
            self.assertEqual(gc._desktop_client(self.cal.root)["installed"]["client_secret"], "bundled")
            self.override.write_text("{")
            with self.assertRaises(gc.CalendarError):
                gc._desktop_client(self.cal.root)
            self.override.write_text(json.dumps(CLIENT))
            self.assertEqual(gc._desktop_client(self.cal.root), CLIENT)

    def test_bad_client_types_and_untrusted_endpoints_cannot_start_login(self):
        for bad in ({"web": CLIENT["installed"]}, {"type": "service_account"}, {"refresh_token": "fixture"},
                    {"installed": dict(CLIENT["installed"], token_uri="https://invalid.example/token")},
                    {"installed": dict(CLIENT["installed"], auth_uri="https://invalid.example/auth")}):
            self.override.write_text(json.dumps(bad))
            with patch.object(gc.InstalledAppFlow, "from_client_config") as make, self.assertRaises(gc.CalendarError):
                self.cal.login()
            make.assert_not_called()

    def test_interactive_login_only_via_loopback_and_atomic_token(self):
        self.cal.disconnect()
        self.assertFalse(self.cal.has_token())
        flow = MagicMock()
        flow.run_local_server.return_value = credential(granted=[gc.SCOPE])
        with patch.object(gc.InstalledAppFlow, "from_client_config", return_value=flow) as make:
            self.assertEqual(self.cal.login(), ACCOUNT)
        self.assertEqual(make.call_args.kwargs, {"scopes": [gc.SCOPE], "autogenerate_code_verifier": True})
        opts = flow.run_local_server.call_args.kwargs
        self.assertEqual((opts["host"], opts["port"], opts["access_type"]), ("127.0.0.1", 0, "offline"))
        self.assertGreater(opts["timeout_seconds"], 0)
        self.assertIsNone(opts["authorization_prompt_message"])
        self.assertTrue(self.cal.has_token())
        self.assertEqual(self.cal.token_file, self.cal.root / "google_calendar_token.json")
        self.assertNotIn("client_secret", json.loads(self.cal.token_file.read_text()))
        self.assertEqual(list(self.cal.root.glob("*.tmp")), [])

    def test_denied_scope_and_interrupted_save_leave_previous_token(self):
        before = self.cal.token_file.read_bytes()
        flow = MagicMock()
        flow.run_local_server.return_value = credential(granted=["different-scope"])
        with patch.object(gc.InstalledAppFlow, "from_client_config", return_value=flow), self.assertRaises(gc.CalendarError):
            self.cal.login()
        self.assertEqual(self.cal.token_file.read_bytes(), before)
        with patch.object(gc.os, "replace", side_effect=OSError("fixture write failure")), self.assertRaises(OSError):
            self.cal._save(credential())
        self.assertEqual(self.cal.token_file.read_bytes(), before)
        self.assertFalse(list(self.cal.root.glob("*.tmp")))

    def test_refresh_restore_and_disconnect_without_interactive_login(self):
        self.cal._save(credential(expired=True))
        def refresh(c, request):
            c.token = "refreshed-fixture"
            c.expiry = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
        with patch.object(Credentials, "refresh", refresh), patch.object(gc.InstalledAppFlow, "from_client_config") as make:
            self.assertEqual(self.cal.account_id(), ACCOUNT)
            make.assert_not_called()
        self.assertEqual(json.loads(self.cal.token_file.read_text())["token"], "refreshed-fixture")
        self.cal.disconnect()
        self.assertFalse(self.cal.has_token())
        self.assertTrue(self.override.exists())
        with self.assertRaises(gc.CalendarError):
            self.cal.account_id()

    def test_revoked_refresh_and_wrong_saved_scope_do_not_leak_details(self):
        self.cal._save(credential(expired=True))
        with patch.object(Credentials, "refresh", side_effect=RefreshError("do-not-display-fixture")), \
                self.assertRaises(gc.CalendarError) as failure:
            self.cal.account_id()
        self.assertNotIn("do-not-display", str(failure.exception))
        raw = json.loads(self.cal.token_file.read_text())
        raw["scopes"] = []
        self.cal.token_file.write_text(json.dumps(raw))
        with self.assertRaises(gc.CalendarError):
            self.cal.account_id()
        self.transport.assert_not_called()

    def test_pagination_empty_page_then_timed_recurring_and_all_day(self):
        self.api.list.return_value.execute.side_effect = [
            {"items": [], "nextPageToken": "next"},
            {"items": [event(recurringEventId="series-id"),
                       event(id="day", start={"date": "2027-01-01"}, end={"date": "2027-01-02"}),
                       {"id": "cancelled", "status": "cancelled"}]}]
        rows = self.cal.list_events(START, END)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["start"].timestamp(), START.timestamp())
        self.assertEqual(rows[0]["description"], "Synthetic note")
        self.assertTrue(rows[0]["recurring"])
        self.assertEqual(rows[0]["account_id"], ACCOUNT)
        self.assertTrue(rows[1]["all_day"])
        self.assertEqual((rows[1]["start"], rows[1]["end"]), (date(2027, 1, 1), date(2027, 1, 2)))
        first, second = [c.kwargs for c in self.api.list.call_args_list]
        self.assertEqual(first["calendarId"], "primary")
        self.assertTrue(first["singleEvents"])
        self.assertEqual(second["pageToken"], "next")
        self.assertEqual(first["timeMin"], START.astimezone(UTC).isoformat())

    def test_fetch_timezone_and_repeated_page_token(self):
        self.assertEqual(gc._moment({"dateTime": "2027-07-01T08:00:00", "timeZone": "America/New_York"}).timestamp(),
                         datetime(2027, 7, 1, 12, tzinfo=UTC).timestamp())
        self.api.list.return_value.execute.return_value = {"nextPageToken": "same"}
        with self.assertRaises(gc.CalendarError):
            self.cal.list_events(START, END)
        self.assertEqual(self.api.list.call_count, 2)

    def test_insert_and_idempotent_conflict_same_marker_only(self):
        self.api.insert.return_value.execute.return_value = event()
        self.assertEqual(self.cal.insert("Name", START, END, "memo", client_id=ID, account_id=ACCOUNT)["id"], ID)
        body = self.api.insert.call_args.kwargs["body"]
        self.assertEqual((body["summary"], body["description"], body["id"]), ("Name", "memo", ID))
        self.assertEqual(body["start"], {"dateTime": START.isoformat()})
        self.api.insert.return_value.execute.side_effect = http_error(409)
        self.api.get.return_value.execute.return_value = event(extendedProperties=body["extendedProperties"])
        self.assertEqual(self.cal.insert("retry", START, END, client_id=ID)["id"], ID)
        self.api.get.return_value.execute.return_value = event()
        with self.assertRaises(gc.CalendarError):
            self.cal.insert("conflict", START, END, client_id=ID)
        self.api.patch.assert_not_called()

    def test_patch_preserves_duration_description_other_fields_and_checks_etag(self):
        self.api.get.return_value.execute.return_value = event()
        req = self.api.patch.return_value
        req.headers = {}
        req.execute.return_value = event()
        moved = START + timedelta(hours=2)
        self.cal.update(ID, start=moved, summary="changed", account_id=ACCOUNT)
        args = self.api.patch.call_args.kwargs
        self.assertEqual(args["eventId"], ID)
        self.assertEqual(set(args["body"]), {"start", "end", "summary"})
        self.assertEqual(gc._moment(args["body"]["end"]).timestamp() - moved.timestamp(), 2700)
        self.assertEqual(req.headers["If-Match"], '"fixture-tag"')

    def test_all_day_patch_preserves_exclusive_duration(self):
        raw = event(start={"date":"2027-01-01"}, end={"date":"2027-01-04"})
        self.api.get.return_value.execute.return_value = raw
        self.api.patch.return_value.execute.return_value = raw
        self.cal.update(ID, start=date(2027, 2, 2))
        self.assertEqual(self.api.patch.call_args.kwargs["body"]["end"], {"date":"2027-02-05"})

    def test_wrong_account_never_mutates(self):
        for call in (lambda: self.cal.insert("x", START, END, account_id="other"),
                     lambda: self.cal.update(ID, summary="x", account_id="other"),
                     lambda: self.cal.delete(ID, account_id="other")):
            with self.assertRaises(gc.CalendarError):
                call()
        self.api.insert.assert_not_called()
        self.api.patch.assert_not_called()
        self.api.delete.assert_not_called()

    def test_get_delete_only_treat_confirmed_missing_as_missing(self):
        for status in (404, 410):
            self.api.get.return_value.execute.side_effect = http_error(status)
            self.api.delete.return_value.execute.side_effect = http_error(status)
            self.assertIsNone(self.cal.get(ID))
            self.cal.delete(ID, account_id=ACCOUNT)
        self.api.get.return_value.execute.side_effect = http_error(403)
        with self.assertRaises(gc.CalendarError) as error:
            self.cal.get(ID)
        self.assertNotIn("do-not-display", str(error.exception))
        self.api.delete.return_value.execute.side_effect = None
        self.cal.delete(ID, account_id=ACCOUNT)
        self.api.delete.assert_called_with(calendarId="primary", eventId=ID)
