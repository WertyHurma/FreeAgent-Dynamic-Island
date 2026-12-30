"""FreeAgent-owned storage; never use the process CWD for new data."""
import filecmp
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile


def app_root():
    """Installation (or source) directory, for read-only resources only."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def data_root():
    roaming = Path(os.environ["APPDATA"])
    if not roaming.is_absolute():
        raise ValueError("APPDATA must be an absolute path")
    return roaming / "FreeAgent"


_FILES = ("config.json", "launcher.json", "notes.txt", "devices.json",
          "album_art.png", "notification-status.log")
_MARK = ".migrated-v2"
_VAULT = ("vault.meta", "vault.enc")


def _plain(path, directory=False):
    """Do not follow legacy symlinks, junctions or other reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode))


def _known_folder(path):
    if not _plain(path, True):
        return False
    # Even beside FreeAgent.exe in Downloads, config.json may belong to another
    # program. v1 wrote the full Settings record. Prefer its signature over filename.
    cfg = path / "config.json"
    if os.path.lexists(cfg):
        if not _plain(cfg) or cfg.stat().st_size > 16 * 1024 * 1024:
            return False
        try:
            old = json.loads(cfg.read_text(encoding="utf-8-sig"))
            return isinstance(old, dict) and any(keys <= old.keys() for keys in (
                {"weather_city", "panel_width", "ai_provider"},
                {"hotkey", "always_on_top", "collapse_hotkey", "opacity"}))
        except (ValueError, UnicodeError):
            return False
    return _plain(path / "FreeAgent.exe") or (_plain(path / "main.py")
            and _plain(path / "hurma_overlay", True) and _plain(path / "hurma_overlay" / "config.py"))


def _copy_file(src, dst, stage, *, keep=False):
    if not _plain(src) or dst.exists() or dst.is_symlink():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not _plain(dst.parent, True):
        raise OSError("Unexpected data directory link: " + dst.parent.name)
    before = src.stat()
    tmp = stage / "file.part"
    shutil.copyfile(src, tmp)
    after = src.stat()
    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
        raise OSError("Legacy file changed during migration: " + src.name)
    # stage is on the same volume; Windows rename cannot replace an existing file.
    tmp.rename(dst)
    if not keep:
        try:
            src.unlink()
        except OSError:
            pass  # The published copy is complete; leave a read-only/locked original.


def _copy_profile(src, dst, stage):
    if not _plain(src, True) or dst.exists() or dst.is_symlink():
        return
    def ignore(folder, names):
        return [n for n in names if not (_plain(Path(folder) / n) or _plain(Path(folder) / n, True))]
    # A Chromium profile is one database set. Never merge with a newer profile
    # or publish a half-copied tree. Retain the v1 source as a recovery copy.
    tmp = stage / "profile"
    shutil.copytree(src, tmp, ignore=ignore, copy_function=shutil.copyfile)
    tmp.rename(dst)


def _import(src, root, stage):
    identified = _plain(src / "config.json")
    for name in _FILES[1:]:
        # A legacy folder without its settings may contain a generic notes.txt
        # or album_art.png belonging to another app. Never remove those originals.
        _copy_file(src / name, root / name, stage, keep=not identified)
    for folder, pattern in (("notes", "*.json"), ("notes/photos", "*.png"),
                            ("fonts", "*"), ("lyrics", "*.lrc")):
        if not _plain(src / folder.split("/")[0], True) or not _plain(src / folder, True):
            continue
        if not _plain(root / folder.split("/")[0], True) and os.path.lexists(root / folder.split("/")[0]):
            raise OSError("Unexpected data directory: " + folder)
        for file in (src / folder).glob(pattern):
            if folder == "fonts" and file.suffix.lower() not in (".ttf", ".otf"):
                continue
            if folder == "notes/photos" and (len(file.stem) != 24 or
                    any(c not in "0123456789abcdef" for c in file.stem.lower())):
                continue  # FreeAgent names its own photo attachments with 12 random bytes.
            if folder == "notes" and _plain(file):
                try:
                    note = json.loads(file.read_text(encoding="utf-8-sig"))
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(note, dict) or note.get("id") != file.stem:
                    continue
            # Explicit paths to custom lyrics (including in config) stay valid.
            _copy_file(file, root / folder / file.name, stage, keep=folder in ("lyrics", "fonts"))
    # Salt/metadata and ciphertext are inseparable. A partial prior copy may be
    # resumed only when its existing member matches this source byte for byte.
    if all(_plain(src / n) for n in _VAULT) and all(
            not os.path.lexists(root / n) or (_plain(root / n) and
            filecmp.cmp(src / n, root / n, shallow=False)) for n in _VAULT):
        for n in _VAULT:
            _copy_file(src / n, root / n, stage, keep=True)
    _copy_profile(src / "web_profile", root / "web_profile", stage)
    # Keep config.json available for legacy-directory recognition until all other data is safe.
    _copy_file(src / "config.json", root / "config.json", stage)
    for name in ("notes/photos", "notes", "fonts"):
        directory = src / name
        if _plain(src / name.split("/")[0], True) and _plain(directory, True):
            try:
                directory.rmdir()  # only empty directories
            except OSError:
                pass


def _installer_hint():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\FreeAgent\Setup") as key:
            value, kind = winreg.QueryValueEx(key, "LegacyDataDirV1")
        if kind == winreg.REG_SZ and isinstance(value, str):
            path = Path(value)
            if path.is_absolute() and not path.drive.startswith("\\") and _plain(path / "FreeAgent.exe"):
                return path
    except OSError:
        pass
    return None


def prepare_storage(root=None, candidates=None, explicit=None):
    """Called on normal launch, never on import or for self-checks."""
    import msvcrt
    root = data_root() if root is None else root
    root.mkdir(parents=True, exist_ok=True)
    if not _plain(root, True):
        raise OSError("Unexpected FreeAgent data directory link")
    marker = root / _MARK
    if marker.is_file() and explicit is None:
        return
    if explicit is not None:
        explicit = Path(explicit).absolute()
        if not _known_folder(explicit):
            raise ValueError("Not a recognized FreeAgent v1 data directory")
        candidates = [explicit]
    elif candidates is None:
        hint = _installer_hint()
        candidates = [app_root(), *([hint] if hint is not None else []), Path.cwd()]
    # Kernel releases this byte-range lock if another instance crashes.
    with (root / ".migration.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            if marker.is_file() and explicit is None:
                return
            for src in dict.fromkeys(candidates):
                if src.resolve() == root.resolve() or not _known_folder(src):
                    continue
                if not any(os.path.lexists(src / n) for n in (*_FILES, *_VAULT,
                           "notes", "web_profile", "fonts", "lyrics")):
                    continue
                with tempfile.TemporaryDirectory(prefix=".migrate-", dir=root) as tmp:
                    _import(src, root, Path(tmp))
                break  # Do not mix unrelated v1 profiles from different locations.
            marker.touch(exist_ok=True)
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
