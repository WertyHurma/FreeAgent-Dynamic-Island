"""Windows integration: acrylic/DWM, topmost, autorun, shortcuts, icons."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap

from .config import app_root

AUTORUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTORUN_NAME = "FreeagentOverlay"
LEGACY_AUTORUN_NAME = "HurmaOverlay"

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _RGBQUAD(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", wintypes.BYTE),
        ("rgbGreen", wintypes.BYTE),
        ("rgbRed", wintypes.BYTE),
        ("rgbReserved", wintypes.BYTE),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", _RGBQUAD * 1)]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", wintypes.LPVOID),
    ]


def apply_acrylic(hwnd: int) -> None:
    """Enable real Windows acrylic + rounded corners when available (Win11),
    with graceful fallback to DWM blur on Win10."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwm = ctypes.windll.dwmapi
        margins = _MARGINS(-1, -1, -1, -1)
        dwm.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))

        dark = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(dark), 4)  # dark mode

        # DWMWA_SYSTEMBACKDROP_TYPE = 38; 3 = transient window (acrylic)
        acrylic = ctypes.c_int(3)
        if dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 38, ctypes.byref(acrylic), 4) != 0:
            # Windows 10 fallback: DwmEnableBlurBehindWindow
            class _DWM_BLURBEHIND(ctypes.Structure):
                _fields_ = [
                    ("dwFlags", wintypes.DWORD),
                    ("fEnable", wintypes.BOOL),
                    ("hRgnBlur", wintypes.HRGN),
                    ("fTransitionOnMaximized", wintypes.BOOL),
                ]

            user32 = ctypes.windll.user32
            rgn = user32.CreateRectRgn(0, 0, 1, 1)
            bb = _DWM_BLURBEHIND(0x1 | 0x2, True, rgn, False)
            dwm.DwmEnableBlurBehindWindow(wintypes.HWND(hwnd), ctypes.byref(bb))
            user32.DeleteObject(rgn)

        # DWMWA_WINDOW_CORNER_PREFERENCE = 33; 2 = round
        corner = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(corner), 4)
    except Exception:
        pass


def apply_rounded_region(hwnd: int, width: int, height: int, radius: int = 26) -> None:
    """Clip the native window (including DWM acrylic backdrop) to rounded corners."""
    if sys.platform != "win32" or not hwnd or width <= 0 or height <= 0:
        return
    try:
        r = max(4, min(radius, height // 2, width // 2))
        user32 = ctypes.windll.user32
        region = user32.CreateRoundRectRgn(0, 0, width + 1, height + 1, r * 2, r * 2)
        user32.SetWindowRgn(wintypes.HWND(hwnd), wintypes.HRGN(region), True)
    except Exception:
        pass


def set_topmost(hwnd: int, enabled: bool) -> None:
    """Toggle Always-on-Top without recreating the native window (no flicker)."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        ctypes.windll.user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(HWND_TOPMOST if enabled else HWND_NOTOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception:
        pass


def sync_web_window(owner: int, satellite: int, enabled: bool) -> None:
    """Keep the browser immediately above its owner, below unrelated foreground windows."""
    if sys.platform != "win32" or not owner or not satellite:
        return
    user = ctypes.windll.user32
    user.GetWindow.restype = wintypes.HWND
    parent, browser = wintypes.HWND(owner), wintypes.HWND(satellite)
    if not user.IsWindow(parent) or not user.IsWindow(browser):
        return
    GWL_EXSTYLE, WS_EX_TOPMOST = -20, 0x00000008
    GW_HWNDPREV, SWP_NOOWNERZORDER = 3, 0x0200
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER

    def topmost(handle):
        return bool(user.GetWindowLongW(handle, GWL_EXSTYLE) & WS_EX_TOPMOST)

    if topmost(parent) != enabled:
        set_topmost(owner, enabled)
    if topmost(browser) != enabled:
        level = HWND_TOPMOST if enabled else HWND_NOTOPMOST
        user.SetWindowPos(browser, wintypes.HWND(level), 0, 0, 0, 0, flags)
    previous = user.GetWindow(parent, GW_HWNDPREV)
    if previous == satellite:
        return
    # Inserting after a topmost HWND can promote a normal window. HWND_TOP
    # instead selects the front of the current non-topmost band.
    if not previous or (not enabled and topmost(wintypes.HWND(previous))):
        previous = HWND_TOPMOST if enabled else 0
    user.SetWindowPos(browser, wintypes.HWND(previous), 0, 0, 0, 0, flags)


def autostart_command() -> str:
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}"'
    pyw = exe.with_name("pythonw.exe")
    launcher = pyw if pyw.exists() else exe
    return f'"{launcher}" "{app_root() / "main.py"}"'


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTORUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, AUTORUN_NAME)
            return bool(value)
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTORUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, AUTORUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, AUTORUN_NAME)
            except FileNotFoundError:
                pass


def control_app(path: str, sound: bool) -> str:
    import psutil
    target = os.path.normcase(os.path.realpath(resolve_shortcut(path)))
    pids = {p.pid for p in psutil.process_iter(['exe']) if p.info['exe'] and
            os.path.normcase(os.path.realpath(p.info['exe'])) == target and p.pid != os.getpid()}
    if not pids:
        return "Программа не запущена"
    if sound:
        from pycaw.pycaw import AudioUtilities
        volumes = [s.SimpleAudioVolume for s in AudioUtilities.GetAllSessions() if s.ProcessId in pids]
        if not volumes:
            return "Нет активного аудиосеанса"
        mute = not all(v.GetMute() for v in volumes)
        for volume in volumes:
            volume.SetMute(mute, None)
        return "Звук выключен" if mute else "Звук включён"
    import win32gui, win32process, win32con
    windows = []
    def collect(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] in pids:
            windows.append(hwnd)
    win32gui.EnumWindows(collect, None)
    for hwnd in windows:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return "Запрошено закрытие" if windows else "Нет открытых окон"


def resolve_shortcut(path: str) -> str:
    """Resolve a .lnk shortcut to its target; return the path unchanged otherwise."""
    if not path.lower().endswith(".lnk") or sys.platform != "win32":
        return path
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(path)
        return shortcut.TargetPath or path
    except Exception:
        return path


def extract_file_icon(path: str, size: int = 64) -> QPixmap | None:
    """Extract the first icon of an .exe or .lnk via Win32/GDI, return QPixmap."""
    if sys.platform != "win32":
        return None
    target = resolve_shortcut(path)
    if not os.path.isfile(target):
        return None

    shell32 = ctypes.windll.shell32
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    shell32.ExtractIconExW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int,
        ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.HICON), wintypes.UINT,
    ]
    user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
    gdi32.GetObjectW.argtypes = [wintypes.HGDIOBJ, ctypes.c_int, wintypes.LPVOID]
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        wintypes.LPVOID, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
    ]
    user32.DestroyIcon.argtypes = [wintypes.HICON]

    large = wintypes.HICON()
    small = wintypes.HICON()
    try:
        shell32.ExtractIconExW(
            ctypes.c_wchar_p(target), 0, ctypes.byref(large), ctypes.byref(small), 1
        )
        hicon = large.value or small.value
        if not hicon:
            return None

        info = _ICONINFO()
        if not user32.GetIconInfo(wintypes.HICON(hicon), ctypes.byref(info)):
            return None
        hbm = info.hbmColor or info.hbmMask
        if not hbm:
            return None

        bm = _BITMAP()
        gdi32.GetObjectW(wintypes.HGDIOBJ(hbm), ctypes.sizeof(bm), ctypes.byref(bm))
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0 or w > 512 or h > 512:
            return None

        hdc = user32.GetDC(None)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf = ctypes.create_string_buffer(w * h * 4)
        ok = gdi32.GetDIBits(
            wintypes.HDC(hdc),
            wintypes.HBITMAP(hbm),
            0,
            h,
            buf,
            ctypes.byref(bmi),
            0,  # DIB_RGB_COLORS
        )
        user32.ReleaseDC(None, hdc)
        if not ok:
            return None

        image = QImage(buf.raw, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        # Some legacy icons have an all-zero alpha channel in hbmColor.
        alpha_empty = all((image.pixel(x, y) >> 24) == 0 for x in range(0, w, 4) for y in range(0, h, 4))
        if alpha_empty:
            image = image.convertToFormat(QImage.Format.Format_RGB32)
        return QPixmap.fromImage(image).scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    except Exception:
        return None
    finally:
        if large.value:
            user32.DestroyIcon(wintypes.HICON(large.value))
        if small.value:
            user32.DestroyIcon(wintypes.HICON(small.value))


def make_tray_icon() -> QIcon:
    import sys
    from pathlib import Path
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return QIcon(str(root / "FreeAgent.ico"))


def open_path(path: str) -> None:
    """Launch an .exe or a shortcut using the shell."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        os.system(f'start "" "{path}"')
