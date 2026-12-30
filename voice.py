"""Track only Discord's default RTC connection. Screen shares have a separate stream."""
import os
import re
import time
from datetime import datetime
from pathlib import Path

import psutil
from PyQt6.QtCore import QThread, pyqtSignal

_EVENT = re.compile(
    rb"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\][^\n]{0,80}?"
    rb"\[RTCConnection\(\d+, default\)\] "
    rb"(?:RTC connection state: \w+ => (RTC_CONNECTED|DISCONNECTED|RTC_DISCONNECTED)"
    rb"|(Destroy RTCConnection|Disconnected from RTC|\[VOICE_DISCONNECT\])|(Updating channel:))"
)


class VoiceLog:
    def __init__(self, directory):
        self.directory = directory
        self.started = None
        self.position = None
        self.tail = b""

    def consume(self, data, process_start=0):
        data = self.tail + data
        for match in _EVENT.finditer(data):
            if match[2] == b"RTC_CONNECTED" or match[4]:
                if self.started is None:
                    try:
                        stamp = datetime.strptime(match[1].decode(), "%Y-%m-%d %H:%M:%S.%f").timestamp()
                        if stamp >= process_start - 2:
                            self.started = stamp
                    except ValueError:
                        continue
            else:
                self.started = None
        self.tail = data.rsplit(b"\n", 1)[-1][-256:]

    def read(self, process_start):
        # Current Discord writes RTC lifecycle events to the renderer log.
        # The WebRTC transport logs can rotate several times during a single call.
        path = self.directory / "renderer_js.log"
        previous = self.directory / "renderer_js.old.log"
        if not path.exists():
            path = self.directory / "discord-webrtc_0"
            previous = self.directory / "discord-webrtc_1"
        with path.open("rb") as current:
            stat = os.fstat(current.fileno())
            if self.position is None:
                if previous.exists() and previous.stat().st_mtime >= process_start:
                    self.consume(previous.read_bytes(), process_start)
                    self.tail = b""
            elif self.position[0] == stat.st_ino and self.position[1] <= stat.st_size:
                current.seek(self.position[1])
            else:
                self.tail = b""
            self.consume(current.read(), process_start)
            self.position = (stat.st_ino, current.tell())
        return self.started


def discord_capture_active():
    """Query session state only. Audio samples never enter the overlay."""
    from comtypes import CLSCTX_ALL
    from pycaw.utils import AudioUtilities, IAudioSessionManager2, IAudioSessionControl2
    devices = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(1, 1)
    for j in range(devices.GetCount()):
        try:
            raw = devices.Item(j).Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
            sessions = raw.QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
            for i in range(sessions.GetCount()):
                ctl = sessions.GetSession(i).QueryInterface(IAudioSessionControl2)
                if ctl.GetState() == 1 and ctl.GetProcessId():
                    proc = psutil.Process(ctl.GetProcessId())
                    if proc.name().lower() in ("discord.exe", "discordptb.exe", "discordcanary.exe", "vesktop.exe"):
                        return proc.exe()
        except Exception:
            continue
    return ""


class VoiceWorker(QThread):
    changed = pyqtSignal(str, int)

    def run(self):
        import ctypes
        com = ctypes.windll.ole32
        initialized = com.CoInitializeEx(None, 2) in (0, 1)
        try:
            self.track()
        finally:
            if initialized:
                com.CoUninitialize()

    def track(self):
        logs = {}
        capture_since = None
        last_active = 0
        active = ""
        last = None
        while not self.isInterruptionRequested():
            clients = {}
            for proc in psutil.process_iter(["name", "create_time"]):
                name = (proc.info["name"] or "").lower()
                if name in ("discord.exe", "discordptb.exe", "discordcanary.exe"):
                    try:
                        key = name[:-4]
                        start = proc.info["create_time"]
                        if start and (key not in clients or start < clients[key][0]):
                            clients[key] = (start, proc.exe())
                    except psutil.Error:
                        continue
            result = ("", 0)
            for key, (start, exe) in clients.items():
                if key not in logs or logs[key][0] != start:
                    logs[key] = (start, VoiceLog(Path(os.environ["APPDATA"]) / key / "logs"))
                try:
                    since = logs[key][1].read(start)
                except OSError:
                    continue
                if since is not None and since >= start - 2:
                    result = (exe, max(0, int(time.time() - since)))
                    break
            if not result[0]:
                try:
                    capture = discord_capture_active()
                except Exception:
                    capture = ""
                now = time.monotonic()
                if capture:
                    if capture != active or capture_since is None:
                        capture_since = now
                    active, last_active = capture, now
                elif now - last_active > 3:
                    active, capture_since = "", None
                if active and capture_since is not None:
                    result = (active, int(now - capture_since))
            if result != last:
                self.changed.emit(*result)
                last = result
            self.msleep(500)
