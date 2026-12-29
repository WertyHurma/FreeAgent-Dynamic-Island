"""Short-lived notification windows used outside Windows Action Center."""
import ctypes
import os
import psutil
from ctypes import wintypes as w

u = ctypes.windll.user32
enum_callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u.MonitorFromWindow.restype = w.HANDLE


class Monitor(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("rect", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


def window_text(hwnd, func):
    buf = ctypes.create_unicode_buffer(512)
    func(hwnd, buf, len(buf))
    return buf.value

MESSENGERS = {"telegram.exe": "Telegram", "ayugram.exe": "Telegram",
              "discord.exe": "Discord", "discordptb.exe": "Discord",
              "discordcanary.exe": "Discord", "vesktop.exe": "Discord"}


def popup_windows(silent, single=None):
    result = []
    def visit(hwnd, _):
        try:
            if not u.IsWindowVisible(hwnd):
                return
            style = u.GetWindowLongW(hwnd, -20)
            # Ignore ordinary windows, tooltips, and interactive call windows.
            if not style & 8:
                return
            rect = w.RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
                return
            x, y, right, bottom = rect.left, rect.top, rect.right, rect.bottom
            scale = (ctypes.windll.user32.GetDpiForWindow(hwnd) or 96) / 96
            if not (190 <= (right-x)/scale <= 540 and 46 <= (bottom-y)/scale <= 340):
                return
            owner = w.DWORD()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            pid = owner.value
            if pid == os.getpid():
                return
            exe = psutil.Process(pid).name().lower()
            app = MESSENGERS.get(exe)
            shell = exe in ("shellexperiencehost.exe", "shellhost.exe") and window_text(hwnd, u.GetClassNameW) in ("Windows.UI.Core.CoreWindow", "ControlCenterWindow")
            if app and not style & 0x08000000 and not (
                    app == "Telegram" and style & 0x80 and not u.GetWindowLongW(hwnd, -16) & 0x00C00000):
                return
            if not app and not shell:
                return
            monitor = Monitor(ctypes.sizeof(Monitor))
            if not u.GetMonitorInfoW(w.HANDLE(u.MonitorFromWindow(hwnd, 2)), ctypes.byref(monitor)):
                return
            if min(abs(monitor.work.right-right), abs(monitor.work.left-x)) > 96 * scale:
                return
            if silent:
                ctypes.windll.user32.ShowWindowAsync(hwnd, 0)
            else:
                from .native import call
                # Read only structured sender and message elements.
                # Never OCR a popup or use the whole window caption as a fallback.
                if shell:
                    return
                try:
                    detail = call("popup_text", hwnd=hwnd)
                except RuntimeError:
                    detail = ""
                if not detail or detail.casefold() == app.casefold():
                    if app != "Telegram":
                        return
                    detail = "Новое сообщение"
                if app == "Telegram":
                    u.ShowWindowAsync(hwnd, 0)
                result.append(((hwnd, pid, shell), app, detail))
        except (psutil.Error, OSError):
            pass
    if single:
        visit(single, 0)
    else:
        u.EnumWindows(enum_callback(lambda hwnd, arg: visit(hwnd, arg) or True), 0)
    return result

# EVENT_OBJECT_SHOW is delivered on the Qt thread, outside the source process.
ShowEvent = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
u.SetWinEventHook.restype = w.HANDLE
u.UnhookWinEvent.argtypes = [w.HANDLE]


class PopupListener:
    def __init__(self, controller):
        self.controller = controller
        self.callback = ShowEvent(self.shown)
        self.handle = None
        self.handle = u.SetWinEventHook(0x8002, 0x8002, None, self.callback, 0, 0, 2)

    def shown(self, hook, event, hwnd, obj, child, thread, tick):
        if not hwnd or obj or child or not self.handle:
            return
        if self.controller.w.sound_page.until:
            popup_windows(True, hwnd)
        elif self.controller.w.settings.show_alerts and u.GetWindowLongW(hwnd, -20) & 8:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(100, self.controller.check_alerts)

    def close(self):
        if self.handle:
            u.UnhookWinEvent(self.handle)
            self.handle = None


def normalized(text):
    return " ".join(text.replace(" · ", " ").casefold().split())


def matching_text(first, second):
    a, b = normalized(first), normalized(second)
    return bool(a and b and (a == b or (min(len(a), len(b)) >= 5 and (a in b or b in a))))


def open_notification(app, body, source, message=""):
    """Invoke the original toast so the messenger chooses the conversation."""
    from .native import call
    if isinstance(source, int):
        try:
            if call("notice_activate", app, id=source):
                return True
        except (RuntimeError, OSError):
            pass
        finally:
            call("notice_dismiss", id=source)
        source = None
    candidates = popup_windows(False, source[0]) if source else []
    for identity, name, current in candidates:
        title, _, detail = current.partition("\n")
        if name != app or identity != source or normalized(title) != normalized(body):
            continue
        if message and normalized(detail) != normalized(message):
            continue
        hwnd, pid, shell = identity
        if shell:
            continue
        # The target can be recycled. Only use the live, revalidated custom toast.
        owner, rect = w.DWORD(), w.RECT()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not u.IsWindowVisible(hwnd) or not u.GetClientRect(hwnd, ctypes.byref(rect)):
            continue
        point = ((rect.bottom // 2) << 16) | (rect.right // 2)
        return bool(u.PostMessageW(hwnd, 0x0201, 1, point) and u.PostMessageW(hwnd, 0x0202, 0, point))
    # A dismissed or expired notification cannot be invoked. Preserve window state.
    import win32gui
    import win32process
    windows = []
    def collect(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindowLong(hwnd, -20) & 0x80:
            return
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if MESSENGERS.get(psutil.Process(pid).name().lower()) == app:
                windows.append(hwnd)
        except psutil.Error:
            pass
    win32gui.EnumWindows(collect, None)
    if windows:
        import win32con
        hwnd = windows[0]
        # SW_RESTORE also unmaximizes an already visible window.
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
        if body and body != "Новое сообщение":
            try:
                if call("select_chat", body, hwnd=hwnd, app=app, message=message):
                    return True
            except RuntimeError:
                pass
        return False
    return False
