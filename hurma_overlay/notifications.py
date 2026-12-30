"""Short-lived notification windows used outside Windows Action Center."""
import re
import ctypes
import os
import psutil
import time
import subprocess
from pathlib import Path
from typing import NamedTuple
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
            if not single and not u.IsWindowVisible(hwnd):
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
            if silent and shell:
                return
            if app:
                from .native import call
                # Read only structured sender and message elements.
                # Never OCR a popup or use the whole window caption as a fallback.
                if shell:
                    return
                try:
                    detail = call("popup_text", hwnd=hwnd, recheck=bool(single))
                except RuntimeError:
                    detail = ""
                if not detail or detail.casefold() == app.casefold():
                    if app != "Telegram":
                        return
                    detail = "Новое сообщение"
                if not single and (silent or app == "Telegram"):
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
        if self.controller.w.settings.show_alerts and u.GetWindowLongW(hwnd, -20) & 8:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(100, self.controller.check_alerts)

    def close(self):
        if self.handle:
            u.UnhookWinEvent(self.handle)
            self.handle = None


def normalized(text):
    return " ".join(text.replace(" · ", " ").casefold().split())


def group_text(text):
    return " ".join(re.sub(r"[·:,()—–•\u200e\u200f]", " ", text.casefold()).split())


def matching_text(first, second):
    a, b = group_text(first), group_text(second)
    if not a or not b:
        return first.strip() == second.strip() and bool(first.strip())
    if a == b:
        return True
    # A group banner can swap the channel and sender. Do not equate messages
    # just because one is a substring of the other.
    return sorted(a.split()) == sorted(b.split()) and len(a.split()) >= 3


class NotificationId(int):
    def __new__(cls, value, stamp, sender="", group="", popup=None):
        obj = super().__new__(cls, value)
        obj.stamp = stamp
        obj.sender, obj.group, obj.popup = sender, group, popup
        return obj


def target(source):
    if isinstance(source, NotificationId):
        return dict(id=int(source), stamp=source.stamp)
    return dict(id=source)


def conversation(app, title):
    title = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", title).strip()
    if app == "Discord":
        channel = re.search(r"(?:^|[ (])#([^@,\s)]+)", title)
        if channel:
            return title[:channel.start()].split(" (", 1)[0].strip(" ·—:"), channel[1]
    if " @ " in title:
        sender, group = title.rsplit(" @ ", 1)
        return sender.strip(), group.strip()
    if app == "Telegram":
        group = re.fullmatch(r"(.+) \((.+)\)", title)
        if group:
            return group[1], group[2]
    return title, ""


def chat_name(app, title):
    sender, group = conversation(app, title)
    return group or sender


def open_notification(app, body, source, message=""):
    """Invoke the original toast so the messenger chooses the conversation."""
    from .native import call
    chat = getattr(source, "group", "") or getattr(source, "sender", "") or chat_name(app, body)
    if isinstance(source, int):
        try:
            if call("notice_activate", app, **target(source)):
                return True
        except (RuntimeError, OSError):
            pass
        source = getattr(source, "popup", None)
    candidates = popup_windows(False, source[0]) if source else []
    for identity, name, current in candidates:
        from .ui.notice import split_notice
        title, detail = split_notice(current)
        if name != app or identity != source or normalized(title) != normalized(body):
            continue
        if message and normalized(detail) != normalized(message):
            continue
        hwnd, pid, shell = identity
        if shell or title == "Новое сообщение":
            continue
        # The target can be recycled. Only use the live, revalidated custom toast.
        owner, rect = w.DWORD(), w.RECT()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not u.GetClientRect(hwnd, ctypes.byref(rect)):
            continue
        point = ((rect.bottom // 2) << 16) | (rect.right // 2)
        if u.PostMessageW(hwnd, 0x0201, 1, point) and u.PostMessageW(hwnd, 0x0202, 0, point):
            return True
    if app not in ("Telegram", "Discord"):
        return False
    if app == "Telegram":
        username = re.fullmatch(r"(?:.*?\s+)?\(?@([A-Za-z][A-Za-z0-9_]{3,31})\)?", chat)
        if username:
            try:
                os.startfile("tg://resolve?domain=" + username[1])
                return True
            except OSError:
                pass
    hwnd = restore_messenger(app)
    if not hwnd or chat.casefold() in ("", "новое сообщение", "telegram", "discord", "new message"):
        return False
    try:
        if call("select_chat", chat, hwnd=hwnd, app=app, message=message):
            return True
    except (RuntimeError, OSError):
        pass
    if app == "Discord" and (getattr(source, "group", "") or conversation(app, body)[1]):
        chat = "#" + chat.lstrip("#")
    return Search(hwnd, app, " ".join(chat.split())[:200])


class Search(NamedTuple):
    hwnd: int
    app: str
    chat: str


def relaunch(app):
    for proc in psutil.process_iter(["name", "exe"]):
        if MESSENGERS.get((proc.info["name"] or "").lower()) != app or not proc.info["exe"]:
            continue
        exe = Path(proc.info["exe"])
        if MESSENGERS.get(exe.name.lower()) != app or not exe.is_file():
            continue
        updater = Path(os.environ.get("LOCALAPPDATA", "")) / "Discord" / "Update.exe"
        args = [str(exe)]
        if app == "Discord" and exe.parent.parent == updater.parent and updater.is_file():
            args = [str(updater), "--processStart", "Discord.exe"]
        try:
            subprocess.Popen(args)
            return True
        except OSError:
            continue
    return False


def restore_messenger(app):
    import win32gui, win32process, win32con, pywintypes
    windows = []
    def collect(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindowLong(hwnd, -20) & 0x08000080:
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if MESSENGERS.get(psutil.Process(pid).name().lower()) == app:
                windows.append(hwnd)
        except (psutil.Error, OSError, pywintypes.error):
            pass

    def size(handle):
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        return (right-left)*(bottom-top)

    launched = False
    for attempt in range(16):
        windows.clear()
        win32gui.EnumWindows(collect, None)
        if windows:
            try:
                hwnd = max(windows, key=size) if len(windows)>1 else windows[0]
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                if win32gui.GetForegroundWindow() != hwnd:
                    win32gui.SetForegroundWindow(hwnd)
                if win32gui.GetForegroundWindow() == hwnd:
                    return hwnd
            except pywintypes.error:
                pass
        if not launched and (not windows or attempt >= 3):
            if not relaunch(app):
                break
            launched = True
        time.sleep(.1)
    return None


def notice_level(hwnd, *, restore=None, tick=False):
    from .native import optional
    old = optional("notice_level", hwnd=hwnd, restore=restore, tick=tick)
    if old is not None:
        return old
    import win32gui
    import win32con as wc
    mask = wc.WS_EX_TOOLWINDOW | wc.WS_EX_TOPMOST | 0x08000000
    style = win32gui.GetWindowLong(hwnd, wc.GWL_EXSTYLE)
    wanted = mask if restore is None else restore & mask
    win32gui.SetWindowLong(hwnd, wc.GWL_EXSTYLE, (style & ~mask) | wanted)
    z = wc.HWND_TOPMOST if wanted & wc.WS_EX_TOPMOST else wc.HWND_NOTOPMOST
    win32gui.SetWindowPos(hwnd, z, 0, 0, 0, 0, wc.SWP_NOACTIVATE | wc.SWP_NOSIZE | wc.SWP_NOMOVE)
    return style & mask


def foreground_screen():
    from PyQt6.QtWidgets import QApplication
    if QApplication.platformName() == "windows":
        import win32gui, win32api, pywintypes
        try:
            hwnd = win32gui.GetForegroundWindow()
            if hwnd:
                monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Device"]
                for screen in QApplication.screens():
                    if screen.name().split("\\")[-1] == monitor.split("\\")[-1]:
                        return screen
        except pywintypes.error:
            pass  # Foreground window closed during the lookup.
    return QApplication.primaryScreen()
