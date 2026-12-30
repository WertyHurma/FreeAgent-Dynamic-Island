"""Opt-in Windows installer updates from FreeAgent's public GitHub releases only."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from . import __version__
from .storage import data_root


REPO = "WertyHurma/FreeAgent-Dynamic-Island"
RELEASES = f"https://github.com/{REPO}/releases"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
_MAX_META = 1024 * 1024
_MAX_EXE = 768 * 1024 * 1024
_CHUNK = 256 * 1024
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}\Z")
_SHA = re.compile(r"[a-f0-9]{64}\Z")
_CDN = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{1257D3F9-9588-483E-8CC5-0423D3C4B03C}_is1"


class UpdateError(Exception):
    """Only sanitized messages (no redirect tokens or untrusted release content) reach the UI."""


def _safe(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except UpdateError:
            raise
        except HTTPError as exc:
            code = exc.code
            exc.close()
            raise UpdateError(f"GitHub не выполнил запрос (HTTP {code}). Повторите позже.") from None
        except Exception:
            raise UpdateError("Не удалось проверить или подготовить обновление. Проверьте сеть и доступ к папке данных.") from None
    return call


def _numbers(version):
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise UpdateError("Некорректный номер версии FreeAgent.")
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True, slots=True)
class Update:
    version: str
    notes: str = ""
    size: int = 0
    sha256: str = ""

    def __post_init__(self):
        _numbers(self.version)

    @property
    def tag(self):
        return "v" + self.version

    @property
    def page_url(self):
        return f"{RELEASES}/tag/{self.tag}"

    @property
    def filename(self):
        return f"FreeAgent-Setup-{self.tag}.exe"

    @property
    def asset_url(self):
        return f"{RELEASES}/download/{self.tag}/{self.filename}"

    @property
    def auto_available(self):
        return (type(self.size) is int and 0 < self.size <= _MAX_EXE
                and isinstance(self.sha256, str) and bool(_SHA.fullmatch(self.sha256)))


def _parse(raw, current):
    if not isinstance(raw, dict) or type(raw.get("draft")) is not bool or type(raw.get("prerelease")) is not bool:
        raise UpdateError("GitHub вернул неполное описание релиза.")
    tag = raw.get("tag_name")
    if (raw["draft"] or raw["prerelease"] or not isinstance(tag, str) or not tag.startswith("v")
            or not _VERSION.fullmatch(tag[1:]) or _numbers(tag[1:]) <= _numbers(current)):
        return None
    body = raw.get("body")
    notes = "".join(c for c in body[:8000].replace("\r\n", "\n").replace("\r", "\n")
                    if c == "\n" or not unicodedata.category(c).startswith("C"))[:4000] if isinstance(body, str) else ""
    manual = Update(tag[1:], notes.strip())
    assets = raw.get("assets")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == manual.filename] if isinstance(assets, list) else []
    if len(matches) != 1:
        return manual
    asset = matches[0]
    digest = asset.get("digest")
    if (asset.get("browser_download_url") != manual.asset_url or asset.get("state") != "uploaded"
            or not isinstance(digest, str) or not re.fullmatch("sha256:[a-fA-F0-9]{64}", digest)):
        return manual
    result = Update(manual.version, manual.notes, asset.get("size"), digest[7:].lower())
    return result if result.auto_available else manual


def _cdn_url(url):
    if not isinstance(url, str) or any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        return False
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.netloc.lower() in _CDN and not u.fragment
                and bool(re.fullmatch(r"/github-production-release-asset(?:-[a-zA-Z0-9]+)?/[a-zA-Z0-9_/-]+", u.path))
                and all(p not in (".", "..") for p in u.path.split("/")))
    except ValueError:
        return False


class _Redirect(HTTPRedirectHandler):
    max_redirections = 3
    max_repeats = 1

    def __init__(self, allow_asset=False):
        super().__init__()
        self.allow_asset = allow_asset

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allow_asset or not _cdn_url(newurl):
            raise UpdateError("GitHub перенаправил запрос на неподтверждённый адрес.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def _response(url, asset=False):
    headers = {"User-Agent": f"FreeAgent/{__version__}", "Accept-Encoding": "identity",
               "Accept": "application/octet-stream" if asset else "application/vnd.github+json"}
    req = Request(url, headers=headers)
    with build_opener(_Redirect(asset)).open(req, timeout=20) as r:
        if (r.status != 200 or (r.geturl() != url and not (asset and _cdn_url(r.geturl())))
                or r.headers.get("Content-Encoding", "identity").lower() != "identity"):
            raise UpdateError("Небезопасный или неполный ответ GitHub.")
        yield r


def _chunks(r, limit, deadline, expected=None):
    header = r.headers.get("Content-Length")
    if header is not None:
        if not re.fullmatch(r"[0-9]{1,12}", header):
            raise UpdateError("Некорректная длина ответа GitHub.")
        length = int(header)
        if length > limit or (expected is not None and length != expected):
            raise UpdateError("Размер загрузки не соответствует описанию релиза.")
    total = 0
    while True:
        if time.monotonic() >= deadline:
            raise UpdateError("Истекло время ожидания обновления.")
        block = r.read1(min(_CHUNK, limit + 1 - total))
        if not block:
            break
        total += len(block)
        if total > limit:
            raise UpdateError("Ответ превышает допустимый размер.")
        yield block
    if (expected is not None and total != expected) or (header is not None and total != int(header)):
        raise UpdateError("Загрузка прервалась до получения всех данных.")


@_safe
def check_update(current_version=__version__):
    """No account/token needed. A newer release without a verifiable asset is manual-only."""
    try:
        with _response(LATEST) as r:
            raw = json.loads(b"".join(_chunks(r, _MAX_META, time.monotonic()+45)))
    except HTTPError as exc:
        if exc.code == 404:
            exc.close()
            return None
        raise
    return _parse(raw, current_version)


def _regular(p):
    try:
        s = p.lstat()
    except OSError:
        return False
    return stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT


def is_installed():
    """A copied portable folder is not an Inno installation; never probe the network."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    import winreg
    exe = Path(sys.executable)
    try:
        if exe.name.lower() != "freeagent.exe" or not exe.is_absolute() or not _regular(exe):
            return False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            location, kind = winreg.QueryValueEx(key, "InstallLocation")
        folder = Path(location)
        return (kind == winreg.REG_SZ and folder.is_absolute() and folder == exe.parent
                and any(_regular(p) for p in folder.glob("unins[0-9][0-9][0-9].exe")))
    except (OSError, ValueError, TypeError):
        return False


def _require(update):
    if (not isinstance(update, Update) or not update.auto_available
            or _numbers(update.version) <= _numbers(__version__)):
        raise UpdateError("Нет проверенного установщика более новой версии.")
    if not is_installed():
        raise UpdateError("Портативная или исходная версия: используйте официальную страницу релиза.")


@contextmanager
def _pinned(path, directory=False):
    # Hold the actual Windows object, not just a resolved path. Do not permit
    # deletion/rename, or opening a verified executable for writing until launch.
    import win32con as c
    import win32file as w
    flags = 0x00200000 | (c.FILE_FLAG_BACKUP_SEMANTICS if directory else 0)  # OPEN_REPARSE_POINT
    share = c.FILE_SHARE_READ | (c.FILE_SHARE_WRITE if directory else 0)
    handle = w.CreateFile(str(path), 0 if directory else c.GENERIC_READ, share, None, c.OPEN_EXISTING, flags, None)
    try:
        info = w.GetFileInformationByHandle(handle)
        if (info[0] & c.FILE_ATTRIBUTE_REPARSE_POINT or bool(info[0] & c.FILE_ATTRIBUTE_DIRECTORY) != directory
                or (not directory and info[7] != 1)):
            raise UpdateError("Объект кэша обновлений не является обычным локальным файлом или папкой.")
        yield
    finally:
        handle.Close()


@contextmanager
def _cache(create):
    root = data_root()
    if not root.is_absolute() or root.drive.startswith("\\") or ".." in root.parts:
        raise UpdateError("Для обновления нужна обычная локальная папка AppData.")
    folder = root / "updates"
    with ExitStack() as stack:
        # Open each ancestor without following links; the parent stays pinned
        # while the child is checked/created. Only create our two own folders.
        for part in (*reversed(folder.parents), folder):
            if create and part in (root, folder):
                part.mkdir(exist_ok=True)
            stack.enter_context(_pinned(part, directory=True))
        yield folder


def _verified(path, update):
    if path.stat().st_size != update.size:
        raise UpdateError("Размер установщика изменился. Установка отменена.")
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != update.sha256:
        raise UpdateError("SHA-256 установщика не совпадает. Установка отменена.")


@_safe
def download_update(update, progress=None):
    _require(update)
    with _cache(create=True) as folder:
        target = folder / update.filename
        if os.path.lexists(target):
            with _pinned(target):
                try:
                    _verified(target, update)
                except UpdateError:
                    pass  # Replace a stale regular cached file only after verifying the new one.
                else:
                    if progress is not None:
                        progress(update.size, update.size)
                    return target
        tmp = None
        try:
            with _response(update.asset_url, asset=True) as r:
                with tempfile.NamedTemporaryFile(dir=folder, prefix=".freeagent-", suffix=".part", delete=False) as out:
                    tmp = Path(out.name)
                    digest, total = hashlib.sha256(), 0
                    for buf in _chunks(r, update.size, time.monotonic()+1200, expected=update.size):
                        out.write(buf)
                        digest.update(buf)
                        total += len(buf)
                        if progress is not None and progress(total, update.size) is False:
                            raise UpdateError("Скачивание отменено.")
                    if digest.hexdigest() != update.sha256:
                        raise UpdateError("SHA-256 загрузки не совпадает. Файл не будет запущен.")
                    out.flush()
                    os.fsync(out.fileno())
            if os.path.lexists(target) and not _regular(target):
                raise UpdateError("Недопустимый файл в кэше обновлений.")
            os.replace(tmp, target)
            with _pinned(target):
                _verified(target, update)
            return target
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


@_safe
def launch_update(update, path):
    """Call only after the user's explicit install confirmation. No shell or silent mode."""
    _require(update)
    with _cache(create=False) as folder:
        target = folder / update.filename
        if Path(path) != target:
            raise UpdateError("Нельзя запустить файл за пределами кэша FreeAgent.")
        with _pinned(target):
            _verified(target, update)
            subprocess.Popen([str(target), "/NORESTART"], executable=str(target), shell=False,
                             cwd=str(Path(sys.executable).parent), close_fds=True)
