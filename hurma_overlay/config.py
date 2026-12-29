"""Persistent application settings (JSON next to the program)."""

from __future__ import annotations

import json
from .assistant_api import ENDPOINT, MODEL
from .credentials import load_key, save_key
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def app_root() -> Path:
    """Directory where config and data files live — next to the program."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = app_root()
CONFIG_FILE = ROOT / "config.json"
LAUNCHER_FILE = ROOT / "launcher.json"
NOTES_DIR = ROOT / "notes"
NOTES_FILE = ROOT / "notes.txt"  # legacy migration
VAULT_FILE = ROOT / "vault.enc"
VAULT_META_FILE = ROOT / "vault.meta"
ALBUM_ART_FILE = ROOT / "album_art.png"
DEVICES_FILE = ROOT / "devices.json"

# Curated palette + any custom QColor is supported.
ACCENTS: dict[str, str] = {
    "Лаванда": "#8B8CFF",
    "Индиго": "#6C7BFF",
    "Лёд": "#66C6FF",
    "Бирюза": "#45D6E8",
    "Мята": "#5EE0B0",
    "Изумруд": "#3DDC84",
    "Лайм": "#B7E45C",
    "Лимон": "#FFD95E",
    "Янтарь": "#FFB86C",
    "Персик": "#FF9E7D",
    "Коралл": "#FF7B8A",
    "Роза": "#FF5FA2",
    "Маджента": "#E56BFF",
    "Фиолет": "#A97BFF",
    "Сталь": "#9FB3C8",
    "Белый": "#E8ECF5",
}


@dataclass
class Settings:
    opacity: int = 94              # 50..100 %
    always_on_top: bool = True
    hotkey: str = "ctrl+shift+o"       # show / hide overlay
    collapse_hotkey: str = "ctrl+alt+c"
    autostart: bool = False
    accent: str = "#8B8CFF"
    rainbow: bool = True               # iridescent animated border/glow
    palette: dict[str, str] = field(default_factory=dict)
    show_tray_message: bool = True
    last_tab: str = "monitor"
    weather_city: str = "Москва"
    weather_lat: float = 55.7558
    weather_lon: float = 37.6173
    weather_cache: dict[str, Any] | None = None
    ai_endpoint: str = ENDPOINT
    ai_model: str = MODEL
    ai_api_key: str = ""
    timer_font: str = "Segoe UI Variable"
    idle_mode: int = 0
    discord_timer: bool = True
    ai_auto_accept: bool = False
    music_mode: int = 0
    lyric_files: dict[str, str] = field(default_factory=dict)
    translate_mode: int = 0
    translate_hotkey: str = "ctrl+alt+y"
    capture_key: str = "ctrl+shift+i"
    ocr_key: str = "ctrl+shift+y"
    rewrite_key: str = "ctrl+alt+r"
    summary_key: str = "ctrl+alt+s"
    english_key: str = "ctrl+alt+e"
    region_english_key: str = "ctrl+shift+e"
    game_processes: str = ""
    pin_key: str = "ctrl+alt+p"
    prompt_key: str = "ctrl+alt+h"
    ping_host: str = "8.8.8.8"
    show_fps: bool = True
    show_alerts: bool = True
    notice_seconds: float = 5.5
    alert_filter: str = ""
    capture_prompt: str = "Разбери содержимое экрана и дай короткую подсказку на русском."


def load_settings() -> Settings:
    defaults = Settings()
    if not CONFIG_FILE.exists():
        return defaults
    try:
        raw: dict[str, Any] = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    data = asdict(defaults)
    for key in data:
        if key in raw:
            data[key] = raw[key]
    try:
        # Legacy "clear" buttons stored an empty string. Keep custom bindings.
        for name in data:
            if name.endswith(("hotkey", "_key")) and name != "ai_api_key" and not data[name]:
                combo = getattr(defaults, name)
                if combo and combo not in data.values():
                    data[name] = combo
        if ("provider_version" not in raw and not data["ai_api_key"]
                and data["ai_endpoint"].startswith(("http://localhost:", "http://127.0.0.1:"))
                and data["ai_model"].split(":")[0] in ("llama3.2", "deepseek-r1", "qwen2.5vl")):
            data.update(ai_endpoint=ENDPOINT, ai_model=MODEL)
        if data["ai_api_key"]:
            save_key(data["ai_endpoint"], data["ai_api_key"])
        else:
            data["ai_api_key"] = load_key(data["ai_endpoint"])
        s = Settings(**data)
        try:
            s.notice_seconds = max(1.0, min(30.0, float(s.notice_seconds)))
        except (ValueError, TypeError):
            s.notice_seconds = defaults.notice_seconds
        s.opacity = max(50, min(100, int(s.opacity)))
        if not isinstance(s.palette, dict):
            s.palette = {}
        s.palette = {str(k): str(v) for k, v in s.palette.items()}
        return s
    except (TypeError, ValueError):
        return defaults


def write_settings(settings: Settings) -> None:
    from uuid import uuid4
    tmp = CONFIG_FILE.with_suffix(f".{uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(dict(asdict(settings), ai_api_key="", provider_version=1),
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_FILE)
    finally:
        tmp.unlink(missing_ok=True)


def save_settings(settings: Settings) -> None:
    try:
        write_settings(settings)
    except OSError:
        pass


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data: Any) -> None:
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
