"""Background QThreads: hardware, Win32 hotkeys, weather, now-playing media."""

from __future__ import annotations

import ctypes
import json
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from ctypes import wintypes
from typing import Any

import psutil
from PyQt6.QtCore import QThread, pyqtSignal



# ---------- Win32 hotkey mapping ----------

WM_HOTKEY = 0x0312
WM_APP_WAKE = 0x8001
WM_QUIT = 0x0012

MODIFIERS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "win": 0x0008}
SPECIAL_VK = {
    "space": 0x20, "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "return": 0x0D,
    "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "pageup": 0x21, "pagedown": 0x22, "home": 0x24, "end": 0x23,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
    "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, "medianext": 0xB0, "mediaprev": 0xB1,
}


def hotkey_to_vk(combo: str) -> tuple[int, int] | None:
    """Convert 'ctrl+shift+o' / 'f9' / 'alt+space' into (modifiers, virtual key)."""
    if not combo:
        return None
    mods, vk = 0, 0
    for token in combo.lower().replace(" ", "").split("+"):
        if token in ("control", "ctrl"):
            mods |= MODIFIERS["ctrl"]
        elif token in ("shift",):
            mods |= MODIFIERS["shift"]
        elif token in ("alt",):
            mods |= MODIFIERS["alt"]
        elif token in ("meta", "win", "super", "cmd"):
            mods |= MODIFIERS["win"]
        elif token in SPECIAL_VK:
            vk = SPECIAL_VK[token]
        elif len(token) == 1 and token.isalnum():
            vk = ord(token.upper())
        elif token.startswith("f") and token[1:].isdigit() and 1 <= int(token[1:]) <= 24:
            vk = 0x6F + int(token[1:])
        else:
            return None
    return (mods, vk) if vk else None


def hotkey_available(mods: int, vk: int) -> bool:
    user32 = ctypes.windll.user32
    if not user32.RegisterHotKey(None, 100, mods, vk):
        return False
    user32.UnregisterHotKey(None, 100)
    return True


# ---------- Hardware monitoring ----------

def _device_names():
    import winreg
    cpu = gpu = ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            cpu = " ".join(winreg.QueryValueEx(key, "ProcessorNameString")[0].split())
    except OSError:
        pass
    try:
        import win32com.client
        wmi = win32com.client.Dispatch("WbemScripting.SWbemLocator").ConnectServer(".", r"root\cimv2")
        names = [str(x.Name) for x in wmi.ExecQuery("SELECT Name FROM Win32_VideoController")]
        gpu = next((name for name in names if "NVIDIA" in name), names[0] if names else "")
    except Exception:
        pass
    return cpu, gpu


def _gpu_metrics(name):
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, creationflags=0x08000000,
        )
        if result.returncode == 0 and result.stdout.strip():
            name, load, temp = result.stdout.splitlines()[0].rsplit(",", 2)
            def number(s):
                return float(s) if s.strip().replace(".", "", 1).isdigit() else None
            return name.strip(), number(load), number(temp)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    # LibreHardwareMonitor / OpenHardwareMonitor sensor providers.
    try:
        import win32com.client
        locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
        for namespace in (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"):
            try:
                wmi = locator.ConnectServer(".", namespace)
                sensors = {}
                for s in wmi.ExecQuery("SELECT Name, SensorType, Value FROM Sensor WHERE Name LIKE 'GPU%'"):
                    if s.Value is not None and s.SensorType in ("Temperature", "Load"):
                        if s.Name == "GPU Core" or s.SensorType not in sensors:
                            sensors[s.SensorType] = float(s.Value)
                if sensors:
                    return name, sensors.get("Load"), sensors.get("Temperature")
            except Exception:
                continue
    except Exception:
        pass
    return name, None, None



class MonitorWorker(QThread):
    """Hardware metrics, collected off the GUI thread."""

    data_ready = pyqtSignal(dict)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._running = True
        self._tick = 0

    def stop(self) -> None:
        self._running = False
        self.wait(2500)

    def run(self) -> None:
        import pythoncom
        pythoncom.CoInitialize()
        try:
            self._monitor()
        finally:
            pythoncom.CoUninitialize()

    def _monitor(self):
        cpu_name, gpu_name = _device_names()
        psutil.cpu_percent(interval=None)
        from .native import optional
        optional("metrics")
        prior, last = psutil.net_io_counters(), time.monotonic()
        while self._running:
            self._tick += 1
            try:
                metrics = optional("metrics")
                if metrics:
                    cpu, used, total = metrics
                    if cpu is None:
                        cpu = psutil.cpu_percent(interval=None)
                else:
                    cpu = psutil.cpu_percent(interval=None)
                    vm = psutil.virtual_memory()
                    used, total = vm.used, vm.total
                current, now = psutil.net_io_counters(), time.monotonic()
                rx, tx = current.bytes_recv-prior.bytes_recv, current.bytes_sent-prior.bytes_sent
                down, up = optional("rates", down=rx, up=tx, elapsed=now-last) or [
                    max(0, v) * 8 / 1e6 / max(.001, now-last) for v in (rx, tx)]
                prior, last = current, now
                gpu = optional("gpu")
                if gpu:
                    load, temp = gpu
                else:
                    gpu_name, load, temp = _gpu_metrics(gpu_name)
                data: dict[str, Any] = {
                    "cpu_load": round(cpu, 1),
                    "cpu_name": cpu_name,
                    "gpu_name": gpu_name,
                    "gpu_load": load,
                    "gpu_temp": temp,
                    "ram_percent": round(100 * used / total, 1),
                    "ram_used": round(used / (1024 ** 3), 1),
                    "down": down, "up": up,
                    "ram_total": round(total / (1024 ** 3), 1),
                }
                self.data_ready.emit(data)
            except Exception:
                pass
            self.msleep(1000)


# ---------- Reliable global hotkeys via Win32 RegisterHotKey ----------

class HotkeyWorker(QThread):
    """Registers global hotkeys in a dedicated thread with its own Win32 message pump.

    Unlike a low-level WH_KEYBOARD_LL hook inside a QThread, RegisterHotKey works
    reliably because we pump GetMessageW in the very thread that registered it.
    """

    triggered = pyqtSignal(str)
    unavailable = pyqtSignal(str)

    def __init__(self, hotkeys: dict[int, str], parent=None) -> None:
        super().__init__(parent)
        self._hotkeys = dict(hotkeys)
        self._running = True
        self._thread_id = 0
        self._registered: set[int] = set()

    def set_hotkeys(self, hotkeys: dict[int, str]) -> None:
        self._hotkeys = dict(hotkeys)
        if self._thread_id and self.isRunning():
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_APP_WAKE, 0, 0)

    def stop(self) -> None:
        self._running = False
        if self._thread_id and self.isRunning():
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self.wait(2500)

    def run(self) -> None:
        user32 = ctypes.windll.user32
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        active = {}
        from .native import optional

        def bind(slot, parsed=None):
            options = dict(mods=parsed[0], vk=parsed[1]) if parsed else {}
            result = optional("hotkey", slot=slot, **options)
            if result is not None:
                return result
            if parsed:
                return user32.RegisterHotKey(None, slot, parsed[0] | 0x4000, parsed[1])
            return user32.UnregisterHotKey(None, slot)

        def register(mapping: dict[int, str]) -> None:
            for slot, old in list(active.items()):
                if mapping.get(slot) != old:
                    bind(slot)
                    self._registered.discard(slot)
                    del active[slot]
            for slot, combo in mapping.items():
                if slot in active:
                    continue
                parsed = hotkey_to_vk(combo)
                if parsed and bind(slot, parsed):
                    self._registered.add(slot)
                    active[slot] = combo
                else:
                    self.unavailable.emit(combo)

        try:
            register(self._hotkeys)
            msg = wintypes.MSG()
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    slot = int(msg.wParam)
                    combo = active.get(slot)
                    if combo and combo == self._hotkeys.get(slot) and hotkey_to_vk(combo) == (
                            msg.lParam & 0xF, (msg.lParam >> 16) & 0xFFFF):
                        self.triggered.emit(combo)
                elif msg.message == WM_APP_WAKE:
                    register(self._hotkeys)
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for slot in list(self._registered):
                bind(slot)
            self._registered.clear()


# ---------- Weather (Open-Meteo, no API key) ----------

WMO_DESCRIPTIONS = {
    0: ("☀️", "Ясно"), 1: ("🌤️", "Малооблачно"), 2: ("⛅", "Переменная облачность"),
    3: ("☁️", "Облачно"), 45: ("🌫️", "Туман"), 48: ("🌫️", "Изморозь"),
    51: ("🌦️", "Морось"), 53: ("🌦️", "Морось"), 55: ("🌧️", "Морось"),
    56: ("🌧️", "Ледяная морось"), 57: ("🌧️", "Ледяная морось"),
    61: ("🌧️", "Небольшой дождь"), 63: ("🌧️", "Дождь"), 65: ("🌧️", "Сильный дождь"),
    66: ("🌧️", "Ледяной дождь"), 67: ("🌧️", "Ледяной дождь"),
    71: ("🌨️", "Небольшой снег"), 73: ("❄️", "Снег"), 75: ("❄️", "Сильный снег"),
    77: ("❄️", "Снежные зёрна"), 80: ("🌦️", "Ливень"), 81: ("🌧️", "Ливень"),
    82: ("⛈️", "Сильный ливень"), 85: ("🌨️", "Снегопад"), 86: ("❄️", "Сильный снегопад"),
    95: ("⛈️", "Гроза"), 96: ("⛈️", "Гроза с градом"), 99: ("⛈️", "Сильная гроза"),
}


def _http_json(url: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "FreeagentOverlay/1.0"})
    with urllib.request.urlopen(req, timeout=7) as resp:
        return json.loads(resp.read().decode("utf-8"))


def geocode_city(name: str) -> tuple[str, float, float] | None:
    try:
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
            {"name": name, "count": 1, "language": "ru", "format": "json"}
        )
        results = _http_json(url).get("results") or []
        if not results:
            return None
        r = results[0]
        return r["name"], float(r["latitude"]), float(r["longitude"])
    except Exception:
        return None


def fetch_weather(lat: float, lon: float, city: str) -> dict[str, Any] | None:
    try:
        url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
            "latitude": lat, "longitude": lon,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min",
            "timezone": "auto", "forecast_days": 1,
        })
        raw = _http_json(url)
        cur = raw["current"]
        code = int(cur.get("weather_code", 0))
        icon, desc = WMO_DESCRIPTIONS.get(code, ("🌡️", "Неизвестно"))
        return {
            "city": city,
            "temp": round(float(cur["temperature_2m"]), 1),
            "feels": round(float(cur.get("apparent_temperature", cur["temperature_2m"])), 1),
            "humidity": int(cur.get("relative_humidity_2m", 0)),
            "wind": round(float(cur.get("wind_speed_10m", 0)), 1),
            "icon": icon,
            "description": desc,
            "max": round(float(raw["daily"]["temperature_2m_max"][0]), 1),
            "min": round(float(raw["daily"]["temperature_2m_min"][0]), 1),
            "updated": time.strftime("%H:%M"),
        }
    except Exception:
        return None


class WeatherWorker(QThread):
    weather_ready = pyqtSignal(dict)

    def __init__(self, lat: float, lon: float, city: str, cached: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self.lat, self.lon, self.city = lat, lon, city
        self.cached = cached
        self._running = True
        self._wake = threading.Event()

    def set_location(self, lat: float, lon: float, city: str) -> None:
        self.lat, self.lon, self.city = lat, lon, city
        self._wake.set()

    def stop(self) -> None:
        self._running = False
        self._wake.set()
        self.wait(3000)

    def run(self) -> None:
        while self._running:
            data = fetch_weather(self.lat, self.lon, self.city)
            if data:
                self.cached = data
                self.weather_ready.emit(data)
            elif self.cached:
                self.weather_ready.emit(self.cached)
            self._wake.wait(15 * 60)
            self._wake.clear()


# ---------- Now playing (Windows SMTC via WinRT) ----------

def media_command(session, command):
    """Run on the SMTC worker that owns the session shown in the card."""
    info = session.get_playback_info()
    controls = info.controls
    if command == "toggle":
        if controls.is_play_pause_toggle_enabled:
            return session.try_toggle_play_pause_async().get()
        import winrt.windows.media.control as mc
        if info.playback_status == mc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING:
            return session.try_pause_async().get()
        return session.try_play_async().get()
    if command == "next":
        return session.try_skip_next_async().get()
    if command == "previous":
        return session.try_skip_previous_async().get()
    if command in ("restart", "back"):
        if controls.is_playback_position_enabled:
            clock = session.get_timeline_properties()
            seconds = (clock.position - clock.start_time).total_seconds()
            if getattr(info.playback_status, "name", "") == "PLAYING":
                age = time.time() - clock.last_updated_time.timestamp()
                if 0 < age < 86400:
                    seconds += age * (info.playback_rate or 1)
            if command == "restart" or seconds >= 3 or not controls.is_previous_enabled:
                start = round(clock.start_time.total_seconds()*10_000_000)
                if session.try_change_playback_position_async(start).get():
                    return True
        if command == "back":
            return session.try_skip_previous_async().get()
    return False


class MediaWorker(QThread):
    media_ready = pyqtSignal(dict)
    rejected = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._running = True
        from queue import Queue
        self.commands = Queue(maxsize=8)
        self.wake = threading.Event()
        self._last_art: bytes | None = None

    def control(self, command, source):
        from queue import Full
        try:
            self.commands.put_nowait((command,source))
            self.wake.set()
        except Full:
            self.rejected.emit("Плеер занят")

    def wait_for_input(self):
        self.wake.wait(2)
        self.wake.clear()

    def stop(self) -> None:
        self._running = False
        self.wake.set()
        self.wait(3000)

    def run(self) -> None:
        try:
            import winrt.windows.media.control as mc
            import winrt.windows.storage.streams as st

            manager = mc.GlobalSystemMediaTransportControlsSessionManager.request_async().get()
        except Exception:
            return

        empty = {"title": "", "artist": "", "album": "", "playing": False, "art": b"", "app": ""}
        from queue import Empty
        session = None
        while self._running:
            try:
                while self._running:
                    try:
                        command, source = self.commands.get_nowait()
                    except Empty:
                        break
                    try:
                        if not session or source != session.source_app_user_model_id:
                            self.rejected.emit("Плеер изменился. Повторите команду")
                        elif not media_command(session, command):
                            self.rejected.emit("Плеер не поддерживает эту команду")
                    except Exception:
                        self.rejected.emit("Не удалось управлять плеером")
                session = manager.get_current_session()
                active = mc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
                if not session or session.get_playback_info().playback_status != active:
                    session = next((s for s in manager.get_sessions()
                                    if s.get_playback_info().playback_status == active), session)
                if not session:
                    self.media_ready.emit(empty)
                    self.wait_for_input()
                    continue
                info = session.get_playback_info()
                playing = bool(info and info.playback_status == active)
                props = session.try_get_media_properties_async().get()
                title = props.title or ""
                artist = props.artist or ""
                album = props.album_title or ""

                art = b""
                ref = props.thumbnail
                if ref and (title or artist):
                    try:
                        stream = ref.open_read_async().get()
                        size = stream.size
                        if 0 < size < 4 * 1024 * 1024:
                            reader = st.DataReader(stream)
                            reader.load_async(size).get()
                            buf = bytearray(size)
                            reader.read_bytes(buf)
                            raw = bytes(buf)
                            if raw != self._last_art:
                                self._last_art = raw
                            art = self._last_art
                    except Exception:
                        pass

                position = None
                duration = None
                rate = 1
                try:
                    timeline = session.get_timeline_properties()
                    duration = timeline.end_time.total_seconds() or None
                    position = timeline.position.total_seconds()
                    rate = info.playback_rate or 1
                    if playing:
                        age = time.time() - timeline.last_updated_time.timestamp()
                        if 0 < age < 86400:
                            position += age * rate
                    if timeline.end_time.total_seconds() > 0:
                        position = min(position, timeline.end_time.total_seconds())
                except Exception:
                    pass
                self.media_ready.emit({
                    "position": position,
                    "duration": duration,
                    "rate": rate,
                    "title": title, "artist": artist, "album": album,
                    "playing": playing, "art": art,
                    "app": session.source_app_user_model_id or "",
                })
            except Exception:
                self.media_ready.emit(empty)
            self.wait_for_input()
