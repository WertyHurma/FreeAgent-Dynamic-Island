"""Prepare the pinned offline assets for a FreeAgent build from local archives."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

root = Path(__file__).resolve().parent / ".check"
archives = {
    "vosk-0.3.45-py3-none-win_amd64.whl": "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac",
    "vosk-ru.zip": "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4",
}

for filename, checksum in archives.items():
    source = root.parent / "vendor" / filename
    if sha256(source.read_bytes()).hexdigest() != checksum:
        raise SystemExit(f"Unexpected checksum for {source}")
    with ZipFile(source) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            if name.startswith("vosk-model-small-ru-0.22/"):
                target = root / "speech/model" / name.split("/", 1)[1]
            elif name.startswith("vosk/") and name.endswith(".dll"):
                target = root / "speech" / name
            else:
                continue
            if not target.resolve().is_relative_to((root / "speech").resolve()):
                raise ValueError(name)
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(archive.read(name))
