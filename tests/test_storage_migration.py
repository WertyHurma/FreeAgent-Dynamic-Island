"""Synthetic migration fixtures; never read the owner's legacy data."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from hurma_overlay import storage


CONFIG = b'{"weather_city":"fixture","panel_width":900,"ai_provider":"test","opacity":77,"reminders":[]}'


@unittest.skipUnless(os.name == "nt", "Windows migration uses a Windows file lock")
class StorageMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(self.temp)
        self.old = self.base / "old portable"
        self.root = self.base / "Roaming" / "FreeAgent"
        self.old.mkdir()
        (self.old / "FreeAgent.exe").touch()

    def put(self, base, rel, data=b"fixture"):
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def migrate(self, *sources):
        storage.prepare_storage(self.root, list(sources or (self.old,)))

    def test_move_known_files_and_leave_unrelated_files(self):
        note = b'{"id":"abc","body":"fixture"}'
        fixtures = {"notes/abc.json": note, "notes/photos/0123456789abcdef01234567.png": b"photo",
                    "config.json": CONFIG, "launcher.json": b"[]",
                    "notes.txt": b"note", "fonts/user.ttf": b"font",
                    "lyrics/local.lrc": b"fixture", "web_profile/cache/a": b"profile",
                    "vault.meta": b"meta", "vault.enc": b"opaque", "album_art.png": b"image",
                    "devices.json": b"[]", "notification-status.log": b"log"}
        for n, data in fixtures.items():
            self.put(self.old, n, data)
        for n in ("other.txt", "notes/other.json", "local-ai/llama-completion.exe", "fonts/tool.exe"):
            self.put(self.old, n)
        self.migrate()
        for n, data in fixtures.items():
            self.assertEqual((self.root / n).read_bytes(), data, n)
        self.assertFalse((self.old / "config.json").exists())
        self.assertTrue((self.old / "notes/other.json").exists())
        for n in ("other.txt", "notes/other.json", "local-ai", "fonts/tool.exe"):
            self.assertFalse((self.root / n).exists())

    def test_destination_wins_for_files_and_whole_browser_profile(self):
        for n in ("config.json", "web_profile/Preferences"):
            self.put(self.root, n, b"current")
            self.put(self.old, n, CONFIG if n == "config.json" else b"old")
        self.put(self.old, "web_profile/Cookies")
        self.put(self.old, "notes.txt")
        self.migrate()
        self.assertEqual((self.root / "config.json").read_bytes(), b"current")
        self.assertTrue((self.old / "config.json").exists())
        self.assertFalse((self.root / "web_profile/Cookies").exists())
        self.assertTrue((self.root / "notes.txt").exists())

    def test_one_time_marker_does_not_resurrect_deleted_data(self):
        self.put(self.old, "notes.txt")
        self.migrate()
        (self.root / "notes.txt").unlink()
        self.put(self.old, "notes.txt", b"v1 still running")
        self.migrate()
        self.assertFalse((self.root / "notes.txt").exists())

    def test_no_vault_mixing(self):
        self.put(self.root, "vault.meta", b"new salt")
        self.put(self.old, "vault.meta", b"old salt")
        self.put(self.old, "vault.enc")
        self.migrate()
        self.assertFalse((self.root / "vault.enc").exists())
        self.assertTrue((self.old / "vault.enc").exists())

    def test_unrelated_cwd_ignored_recognized_old_cwd_can_follow(self):
        unrelated = self.base / "unrelated"
        self.put(unrelated, "config.json", b'{"theme":"blue"}')
        old_cwd = self.base / "old cwd"
        cfg = self.put(old_cwd, "config.json",
                json.dumps(dict(weather_city="fixture", panel_width=900, ai_provider="test")).encode())
        self.migrate(unrelated, self.old, old_cwd)
        self.assertTrue((unrelated / "config.json").exists())
        self.assertFalse(cfg.exists())
        self.assertIn(b"panel_width", (self.root / "config.json").read_bytes())

    def test_interruption_never_publishes_partial_file_and_retries(self):
        self.put(self.old, "config.json", CONFIG)
        def broken_copy(src, tmp):
            Path(tmp).write_bytes(b"partial")
            raise OSError("synthetic write failure")
        with patch.object(storage.shutil, "copyfile", broken_copy), self.assertRaises(OSError):
            self.migrate()
        self.assertFalse((self.root / "config.json").exists())
        self.assertFalse((self.root / storage._MARK).exists())
        self.assertTrue((self.old / "config.json").exists())
        self.migrate()
        self.assertEqual((self.root / "config.json").read_bytes(), CONFIG)

    def test_junction_under_notes_not_traversed(self):
        outside = self.base / "unrelated"
        self.put(outside, "private.png", b"not ours")
        (self.old / "notes").mkdir()
        junction = self.old / "notes/photos"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True)
        if result.returncode:
            self.skipTest("Junction creation unavailable")
        self.migrate()
        self.assertTrue((outside / "private.png").exists())
        self.assertFalse((self.root / "notes/photos/private.png").exists())

    def test_unrelated_config_beside_executable_is_not_imported(self):
        old = self.put(self.old, "config.json", b'{"unrelated":true}')
        note = self.put(self.old, "notes.txt")
        self.migrate()
        self.assertTrue(old.exists() and note.exists())
        self.assertFalse((self.root / "config.json").exists())
        self.assertFalse((self.root / "notes.txt").exists())

    def test_installer_hint_works_when_installed_app_and_cwd_are_elsewhere(self):
        installed = self.base / "new install"
        self.put(installed, "FreeAgent.exe")
        self.put(self.old, "config.json", CONFIG)
        with patch.object(storage, "app_root", return_value=installed), \
                patch.object(storage, "_installer_hint", return_value=self.old), \
                patch.object(Path, "cwd", return_value=self.base):
            storage.prepare_storage(root=self.root)
        self.assertEqual((self.root / "config.json").read_bytes(), CONFIG)

    def test_explicit_folder_ignored_if_unrecognized(self):
        other = self.base / "not freeagent"
        self.put(other, "config.json", b"{}")
        with self.assertRaises(ValueError):
            storage.prepare_storage(self.root, [], explicit=other)
        self.assertFalse((self.root / "config.json").exists())

    def test_startup_migrates_before_window_and_import_does_not(self):
        source = self.put(self.old, "config.json", CONFIG)
        repo = Path(__file__).resolve().parents[1]
        env = dict(os.environ, APPDATA=str(self.root.parent), PYTHONPATH=str(repo),
                   LOCALAPPDATA=str(self.base / "Local"), QT_QPA_PLATFORM="offscreen",
                   PYTHONDONTWRITEBYTECODE="1")
        # No IslandWindow, workers, native focus profile or live config/credentials.
        program = """
import sys
from pathlib import Path
from unittest.mock import patch
from hurma_overlay import config
from hurma_overlay.storage import app_root
from hurma_overlay.local_ai import ENGINE
import main
root, old = map(Path, sys.argv[1:])
assert config.CONFIG_FILE == root/'config.json'
assert ENGINE.parent.parent == app_root()
assert not config.CONFIG_FILE.exists()
sys.argv = ['FreeAgent.exe','--migrate-from',str(old)]
with patch('hurma_overlay.ui.main_window.IslandWindow', side_effect=SystemExit(0)):
    main.main()
"""
        result = subprocess.run([sys.executable, "-c", program, str(self.root), str(self.old)],
                                cwd=self.base, env=env, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-1200:])
        self.assertFalse(source.exists())
        self.assertEqual((self.root / "config.json").read_bytes(), CONFIG)
