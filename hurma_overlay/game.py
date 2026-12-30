"""Foreground game classification and read-only RTSS v2 samples."""
import ctypes as c
from functools import lru_cache
from pathlib import Path
import struct
import psutil

GAMES = set("""
cs2 csgo dota2 valorant-win64-shipping fortniteclient-win64-shipping
r5apex r5apex_dx12 gta5 gta5_enhanced rdr2 cyberpunk2077 robloxplayerbeta
minecraft.windows eldenring overwatch leagueoflegends escapefromtarkov
rustclient genshinimpact starrail rainbow6 rainbow6_vulkan rainbow6_dx11
witcher3 eurotrucks2 acs pubg tslgame hl2 deadlock warframe.x64 destiny2
worldoftanks worldoftanks64 tanks wot blitz brawlhalla osu! osu terraria
bg3 bg3_dx11 wow wowclassic pathofexile pathofexilesteam cod warthunder
geometrydash rocketleague subnautica forzahorizon5
""".split())


def is_game(path, extras=""):
    exe = Path(path)
    name = exe.stem.casefold()
    if name in {x.strip().lower().removesuffix(".exe") for x in extras.split(",") if x.strip()}:
        return True
    if name in GAMES or name.endswith(("-win64-shipping", "-wingdk-shipping", "_gtaprocess")):
        return True
    if any(x in name for x in ("launcher", "crash", "helper", "webview", "editor", "setup", "updater", "wallpaper", "anticheat")):
        return False
    parts = {p.casefold() for p in exe.parts}
    return bool(parts & {"steamapps", "xboxgames", "gog games", "epic games", "riot games", "battlestate games", "ubisoft game launcher"}) and name not in {"steam", "riotclientux", "upc", "uplay", "unrealengine"}


@lru_cache(maxsize=32)
def game_process(pid, created, extras):
    proc = psutil.Process(pid)
    path = proc.exe()
    if is_game(path, extras):
        return True
    if proc.name().lower() in ("javaw.exe", "java.exe"):
        return any("minecraft" in arg.lower() for arg in proc.cmdline())
    return Path(path).with_name("UnityPlayer.dll").exists() and Path(path).with_suffix("").with_name(Path(path).stem + "_Data").is_dir()


def current_game(extras):
    from .native import optional
    result = optional("game", ",".join(GAMES) + "," + extras.casefold())
    if isinstance(result, int):
        return result
    if isinstance(result, dict):
        return foreground_game(result["check"], extras)
    import win32gui, win32process
    hwnd = win32gui.GetForegroundWindow()
    return foreground_game(win32process.GetWindowThreadProcessId(hwnd)[1], extras) if hwnd else 0


def foreground_game(pid, extras):
    try:
        if pid and game_process(pid, psutil.Process(pid).create_time(), extras):
            return pid
    except (psutil.Error, OSError, ValueError):
        pass
    return 0


def parse_sample(buf, pid, now):
    if struct.unpack_from("<I", buf)[0] != pid:
        return None
    start, end, frames = struct.unpack_from("<III", buf, 268)
    elapsed = (end - start) & 0xffffffff
    if start and 0 < elapsed <= 5000 and frames and ((now - end) & 0xffffffff) < 3000:
        return round(1000 * frames / elapsed)
    if len(buf) >= 284 and end and ((now - end) & 0xffffffff) < 1500:
        micros = struct.unpack_from("<I", buf, 280)[0]
        if 100 <= micros <= 1000000:
            return round(1000000 / micros)


kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenFileMappingW.argtypes = [c.c_ulong, c.c_int, c.c_wchar_p]
kernel.OpenFileMappingW.restype = c.c_void_p
kernel.MapViewOfFile.argtypes = [c.c_void_p, c.c_ulong, c.c_ulong, c.c_ulong, c.c_size_t]
kernel.MapViewOfFile.restype = c.c_void_p
kernel.UnmapViewOfFile.argtypes = [c.c_void_p]
kernel.CloseHandle.argtypes = [c.c_void_p]


def ensure_rtss():
    """Ask the Windows shell to start the installed meter with its declared permissions."""
    if any((p.info["name"] or "").lower() == "rtss.exe" for p in psutil.process_iter(["name"])):
        return "RTSS запущен"
    path = Path(r"C:\Program Files (x86)\RivaTuner Statistics Server\RTSS.exe")
    if not path.is_file():
        return "RTSS не установлен. Для PresentMon нужен доступ к журналам производительности."
    launch = c.WinDLL("shell32").ShellExecuteW
    launch.restype = c.c_ssize_t
    code = launch(None, "open", str(path), None, str(path.parent), 0)
    if code <= 32:
        raise RuntimeError("Windows не запустила RTSS. Откройте RTSS перед игрой.")
    return "RTSS запускается. Если счётчик не появился, перезапустите игру."


def rtss_fps(pid):
    handle = kernel.OpenFileMappingW(4, False, "RTSSSharedMemoryV2")
    if not handle:
        return None
    view = None
    try:
        view = kernel.MapViewOfFile(handle, 4, 0, 0, 20)
        if not view:
            return None
        magic, version, stride, offset, count = struct.unpack("<5I", c.string_at(view, 20))
        if magic != 0x52545353 or version >> 16 != 2 or stride < 280 or offset + stride * count > 128 << 20:
            return None
        kernel.UnmapViewOfFile(view)
        view = kernel.MapViewOfFile(handle, 4, 0, 0, offset + stride * count)
        if view:
            for i in range(count):
                entry = view + offset + i * stride
                if c.c_uint32.from_address(entry).value == pid:
                    return parse_sample(c.string_at(entry, min(stride, 284)), pid, kernel.GetTickCount())
    finally:
        if view:
            kernel.UnmapViewOfFile(view)
        kernel.CloseHandle(handle)
