"""FreeAgent — Windows Dynamic Island overlay.

Run: python main.py
"""

from __future__ import annotations

import sys
import traceback

from PyQt6.QtWidgets import QApplication

from hurma_overlay import __version__
from hurma_overlay.ui.main_window import IslandWindow


def main() -> int:
    if sys.argv[1:] == ["--check-agent"]:
        from hurma_overlay.native import call
        from hurma_overlay.agent import channel_target
        parsed = call("agent_parse", "OK [CMD:LAUNCH:ЮТУБ][CMD:WEB_SEARCH:youtube канал test]")
        return int(parsed["text"] != "OK" or parsed["actions"] != [
            ["LAUNCH", "https://www.youtube.com"], ["WEB_SEARCH", "youtube канал test"]]
            or channel_target("youtube канал test", []) != "https://www.youtube.com/results?search_query=test")

    if sys.argv[1:] == ["--check-gigachat-tls"]:
        from hurma_overlay.assistant_api import check_tls
        return check_tls()
    app = QApplication(sys.argv)
    app.setApplicationName("FreeAgent")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    try:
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
        try:
            call("alerts_stop")
        finally:
            call("focus_stop")


if __name__ == "__main__":
    raise SystemExit(main())
