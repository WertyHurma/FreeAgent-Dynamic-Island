# FreeAgent Windows onedir release. Build with build-freeagent.ps1.
import json
import re
from pathlib import Path
from zipfile import ZipFile

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH)
stage = root / ".check"
datas = [
    (str(root / "FreeAgent.ico"), "."),
    (str(root / "vendor/PresentMon-LICENSE.txt"), "."),
    (str(root / "LICENSE"), "."),
    (str(root / "hurma_overlay/gigachat_ca.pem"), "hurma_overlay"),
    (str(root / "hurma_overlay/russian_root.pem"), "hurma_overlay"),
]
# Only an explicitly supplied Google *installed/desktop* client may ship. Never
# package a user's authorised-user token, a web/server secret or a service key.
def desktop_client_asset(path):
    if not path.exists() and not path.is_symlink():
        print("WARNING: no root credentials.json; Google sign-in is unconfigured. iCal remains available.")
        return []
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON keys")
        return obj
    try:
        stat = path.lstat()
        if (not path.is_file() or path.is_symlink() or
                getattr(stat, "st_file_attributes", 0) & 0x400 or stat.st_size > 16384):
            raise ValueError()
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
        if not isinstance(data, dict) or set(data) != {"installed"}:
            raise ValueError()
        c = data["installed"]
        if not isinstance(c, dict) or set(c) - {
            "client_id", "client_secret", "project_id", "auth_uri", "token_uri",
            "redirect_uris", "auth_provider_x509_cert_url",
        }:
            raise ValueError()
        if not (re.fullmatch(r"[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", c["client_id"])
                and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", c["client_secret"])
                and c["auth_uri"] in {"https://accounts.google.com/o/oauth2/auth",
                                      "https://accounts.google.com/o/oauth2/v2/auth"}
                and c["token_uri"] == "https://oauth2.googleapis.com/token"):
            raise ValueError()
        if "project_id" in c and not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", c["project_id"]):
            raise ValueError()
        if "auth_provider_x509_cert_url" in c and c["auth_provider_x509_cert_url"] != "https://www.googleapis.com/oauth2/v1/certs":
            raise ValueError()
        redirects = c.get("redirect_uris", [])
        if not isinstance(redirects, list) or any(
                not re.fullmatch(r"http://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?/?", uri)
                for uri in redirects):
            raise ValueError()
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise SystemExit("Invalid root credentials.json: expected a Google desktop client with official endpoints and no token data.") from None
    return [(str(path), ".")]

datas += desktop_client_asset(root / "credentials.json")
discovery_dir = "googleapiclient/discovery_cache/documents/"
calendar_doc = discovery_dir + "calendar.v3.json"
datas += collect_data_files("googleapiclient.discovery_cache", includes=["documents/calendar.v3.json"])

# Select only the shipped Vosk files, never other contents of the build cache.
for archive, prefix, target, suffix in [
    ("vosk-ru.zip", "vosk-model-small-ru-0.22/", "model", ""),
    ("vosk-0.3.45-py3-none-win_amd64.whl", "vosk/", "vosk", ".dll"),
]:
    with ZipFile(root / "vendor" / archive) as source:
        for name in source.namelist():
            if name.startswith(prefix) and not name.endswith("/") and name.endswith(suffix):
                relative = Path("speech") / target / name[len(prefix):]
                datas.append((str(stage / relative), str(relative.parent)))

a = Analysis(
    [str(root / "main.py")], pathex=[str(root)],
    binaries=[(str(stage / "rust-target/release/freeagent.dll"), "."),
              (str(root / "vendor/PresentMon.exe"), ".")],
    datas=datas,
    hiddenimports=["PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets",
                   "comtypes.stream", "win32timezone", "googleapiclient.discovery",
                   "google_auth_oauthlib.flow", "google_auth_httplib2",
                   "google.oauth2.credentials", "google.auth.transport.requests",
                   *collect_submodules("winrt"), *collect_submodules("pycaw")],
)
# PyInstaller's Google hook pulls 100+ MiB of unrelated API documents; keep Calendar v3.
a.datas = [entry for entry in a.datas
           if not entry[0].replace(chr(92), "/").startswith(discovery_dir)
           or entry[0].replace(chr(92), "/") == calendar_doc]
# QtWebEngineCore's PyInstaller hook collects the helper process, locales and resources.
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FreeAgent",
          console=False, icon=str(root / "FreeAgent.ico"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="FreeAgent", upx=False)
