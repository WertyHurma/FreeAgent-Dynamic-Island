"""FreeAgent — Windows Dynamic Island overlay.

Run: python main.py
"""

from __future__ import annotations

import sys
import traceback

from PyQt6.QtWidgets import QApplication

from hurma_overlay import __version__



def main() -> int:
    if sys.argv[1:] == ["--check-web-overlay"]:
        import os
        from tempfile import TemporaryDirectory
        from hurma_overlay.storage import data_root
        previous = os.environ["APPDATA"]
        with TemporaryDirectory(ignore_cleanup_errors=True) as storage:
            try:
                os.environ["APPDATA"] = storage
                data_root().mkdir()
                return _run()
            finally:
                os.environ["APPDATA"] = previous
    return _run()


def _run() -> int:
    if sys.argv[1:] == ["--check-agent"]:
        from hurma_overlay.native import call
        from hurma_overlay.agent import channel_target
        parsed = call("agent_parse", "OK [CMD:LAUNCH:ЮТУБ][CMD:WEB_SEARCH:youtube канал test]")
        return int(parsed["text"] != "OK" or parsed["actions"] != [
            ["LAUNCH", "https://www.youtube.com"], ["WEB_SEARCH", "youtube канал test"]]
            or channel_target("youtube канал test", []) != "https://www.youtube.com/results?search_query=test")

    if sys.argv[1:] == ["--check-updater"]:
        # Exercise the bundled release parser and Windows file verification offline.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib
        from hurma_overlay import updater
        sample = b"FreeAgent offline updater diagnostic"
        version = updater.Update("2.0.1")
        sha = hashlib.sha256(sample).hexdigest()
        metadata = dict(tag_name=version.tag, draft=False, prerelease=False, body="Offline",
                        assets=[dict(name=version.filename, browser_download_url=version.asset_url,
                                     state="uploaded", size=len(sample), digest="sha256:" + sha)])
        info = updater._parse(metadata, "2.0.0")
        if not info or not info.auto_available or updater._parse(metadata, "2.0.1") is not None:
            return 1
        with TemporaryDirectory() as folder:
            path = Path(folder) / info.filename
            path.write_bytes(sample)
            with updater._pinned(path):
                updater._verified(path, info)
        return 0

    if sys.argv[1:] == ["--check-google-calendar"]:
        # Validate frozen SDK/discovery without credentials or any network request.
        from googleapiclient.discovery import build
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        import httplib2

        def no_network(*args, **kwargs):
            raise RuntimeError("Calendar diagnostic must remain offline")

        http = httplib2.Http(timeout=3)
        http.request = no_network
        service = build("calendar", "v3", http=http, static_discovery=True,
                        cache_discovery=False)
        try:
            request = service.events().list(calendarId="primary", maxResults=1)
            return int("/calendars/primary/events" not in request.uri)
        finally:
            service.close()

    if sys.argv[1:] == ["--check-gigachat-tls"]:
        from hurma_overlay.assistant_api import check_tls
        return check_tls()
    import ctypes
    from hurma_overlay.system import make_tray_icon
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FreeAgent.Desktop")
    from PyQt6.QtCore import Qt
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    from hurma_overlay.ui.theme import SCROLLBARS
    from hurma_overlay.ui.wheel import PageWheel
    wheel_filter = PageWheel(app)
    app.installEventFilter(wheel_filter)
    app.setStyleSheet(SCROLLBARS)
    app.setWindowIcon(make_tray_icon())
    app.setApplicationName("FreeAgent")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    if sys.argv[1:] == ["--check-web-overlay"]:
        from hurma_overlay.web_check import check
        try:
            check()
        except Exception:
            traceback.print_exc()
            return 1
        return 0

    from hurma_overlay.storage import prepare_storage
    from PyQt6.QtWidgets import QMessageBox
    try:
        args = sys.argv[1:]
        if "--migrate-from" in args and (len(args) != 2 or args[0] != "--migrate-from"):
            raise ValueError("Use: FreeAgent.exe --migrate-from <folder>")
        prepare_storage(explicit=args[1] if args[:1] == ["--migrate-from"] else None)
    except (OSError, ValueError) as exc:
        # Never start with empty defaults after an incomplete legacy migration.
        QMessageBox.critical(None, "FreeAgent", "Не удалось подготовить папку данных. "
                             "Закройте старую версию FreeAgent и повторите запуск.\n" + str(exc))
        return 1

    try:
        from hurma_overlay.ui.main_window import IslandWindow
        window = IslandWindow()
        window.show()
    except Exception:
        traceback.print_exc()
        return 1

    from hurma_overlay.native import call
    def restore_notifications():
        try:
            call("focus_stop")
        except RuntimeError:
            # Retry in finally while the Windows runtime is still available.
            traceback.print_exc()
    app.aboutToQuit.connect(restore_notifications)
    try:
        try:
            profile = call("focus_start")
            if profile != "Microsoft.QuietHoursProfile.AlarmsOnly":
                window.toast("Windows не подтвердила скрытие баннеров")
        except RuntimeError:
            window.toast("Не удалось скрыть баннеры Windows. Включите «Не беспокоить» в Windows.")
        return app.exec()
    finally:
        from hurma_overlay.native import optional
        optional("alerts_stop")
        optional("focus_stop")


if __name__ == "__main__":
    raise SystemExit(main())
