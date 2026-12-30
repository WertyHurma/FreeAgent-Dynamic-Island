"""Local encrypted password vault (Fernet + PBKDF2-HMAC-SHA256).

Master password is never stored on disk. Two files live in the per-user FreeAgent data directory:
  vault.meta — random salt + encrypted verification token
  vault.enc  — encrypted JSON with entries
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .config import VAULT_FILE, VAULT_META_FILE

ITERATIONS = 210_000
VERIFIER = b"HURMA_VAULT_V1"


class VaultError(Exception):
    pass


class Vault:
    def __init__(self) -> None:
        self._fernet: Fernet | None = None
        self._entries: list[dict[str, str]] = []

    @property
    def exists(self) -> bool:
        return VAULT_META_FILE.exists() and VAULT_FILE.exists()

    @property
    def unlocked(self) -> bool:
        return self._fernet is not None

    @property
    def entries(self) -> list[dict[str, str]]:
        return list(self._entries)

    @staticmethod
    def _key(password: str, salt: bytes) -> Fernet:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=ITERATIONS,
        )
        return Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8"))))

    def create(self, password: str) -> None:
        if len(password) < 4:
            raise VaultError("Мастер-пароль слишком короткий (минимум 4 символа)")
        salt = os.urandom(16)
        fernet = self._key(password, salt)
        meta = {
            "salt": base64.b64encode(salt).decode("ascii"),
            "verifier": fernet.encrypt(VERIFIER).decode("ascii"),
        }
        VAULT_META_FILE.write_text(json.dumps(meta), encoding="utf-8")
        self._fernet = fernet
        self._entries = []
        self.save()

    def unlock(self, password: str) -> None:
        if not self.exists:
            raise VaultError("Хранилище ещё не создано")
        try:
            meta: dict[str, str] = json.loads(VAULT_META_FILE.read_text(encoding="utf-8"))
            salt = base64.b64decode(meta["salt"])
            fernet = self._key(password, salt)
            if fernet.decrypt(meta["verifier"].encode("ascii")) != VERIFIER:
                raise VaultError("Неверный мастер-пароль")
            raw = VAULT_FILE.read_bytes()
            data = json.loads(fernet.decrypt(raw).decode("utf-8")) if raw.strip() else []
        except (InvalidToken, ValueError, KeyError, OSError):
            raise VaultError("Неверный мастер-пароль или повреждённое хранилище") from None

        if not isinstance(data, list):
            raise VaultError("Повреждённое хранилище")
        self._fernet = fernet
        self._entries = [e for e in data if isinstance(e, dict)]

    def lock(self) -> None:
        self._fernet = None
        self._entries = []

    def save(self) -> None:
        if self._fernet is None:
            raise VaultError("Хранилище заблокировано")
        payload = json.dumps(self._entries, ensure_ascii=False).encode("utf-8")
        VAULT_FILE.write_bytes(self._fernet.encrypt(payload))

    def add(self, service: str, login: str, password: str, note: str = "") -> dict[str, str]:
        entry = {
            "id": os.urandom(8).hex(),
            "service": service.strip(),
            "login": login.strip(),
            "password": password,
            "note": note.strip(),
        }
        self._entries.append(entry)
        self.save()
        return entry

    def update(self, entry_id: str, service: str, login: str, password: str, note: str = "") -> None:
        for entry in self._entries:
            if entry.get("id") == entry_id:
                entry.update(
                    service=service.strip(),
                    login=login.strip(),
                    password=password,
                    note=note.strip(),
                )
                self.save()
                return

    def remove(self, entry_id: str) -> None:
        self._entries = [e for e in self._entries if e.get("id") != entry_id]
        self.save()

    def reset(self, password: str) -> None:
        """Delete the old vault and create a new empty one."""
        for path in (VAULT_FILE, VAULT_META_FILE):
            try:
                path.unlink()
            except OSError:
                pass
        self.create(password)
