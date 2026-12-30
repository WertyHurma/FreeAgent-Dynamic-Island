"""Offline release/update checks. Synthetic bytes only; no real installer or GitHub calls."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

from hurma_overlay import updater as u

PAYLOAD = b"FreeAgent test fixture; this is not an executable." * 20
VERSION = "9.4.2"


def metadata():
    info = u.Update(VERSION)
    return {"tag_name": info.tag, "draft":False, "prerelease":False, "body":"Release notes",
            "assets":[{"name":info.filename, "browser_download_url":info.asset_url, "state":"uploaded",
                       "digest":"sha256:" + hashlib.sha256(PAYLOAD).hexdigest(), "size":len(PAYLOAD)}]}


class Response(io.BytesIO):
    def __init__(self, payload, url, *, size=None, status=200):
        super().__init__(payload)
        self.status, self.url = status, url
        self.headers = {"Content-Length":str(size)} if size is not None else {}

    def geturl(self):
        return self.url


class ReleaseMetadataTests(unittest.TestCase):
    def test_numeric_strict_stable_only(self):
        src = metadata()
        for tag in ("v1.0.0", "v2.0.0", "v2.1.0-rc.1", "v2.1", "2.1.0", "v02.1.0", "v2.1.0+local"):
            self.assertIsNone(u._parse(dict(src, tag_name=tag), "2.0.0"), tag)
        for field in ("draft", "prerelease"):
            self.assertIsNone(u._parse(dict(src, **{field:True}), "2.0.0"))
        self.assertEqual(u._parse(dict(src, tag_name="v2.10.0"), "2.9.9").version, "2.10.0")

    def test_missing_digest_mismatch_duplicate_asset_or_invalid_size_is_manual_only(self):
        for changes in ({"digest":None}, {"digest":"sha1:"+"a"*40}, {"name":"FreeAgent.exe"},
                        {"size":False}, {"size":0}, {"size":u._MAX_EXE+1}, {"state":"open"},
                        {"browser_download_url":"https://example.invalid/file.exe"}):
            raw = metadata()
            raw["assets"][0].update(changes)
            info = u._parse(raw, "2.0.0")
            self.assertFalse(info.auto_available)
            self.assertEqual(info.page_url, u.RELEASES + "/tag/v" + VERSION)
        raw = metadata()
        raw["assets"] *= 2
        self.assertFalse(u._parse(raw, "2.0.0").auto_available)
        self.assertTrue(u._parse(metadata(), "2.0.0").auto_available)

    def test_do_not_use_untrusted_ui_url_and_bound_notes(self):
        raw = dict(metadata(), html_url="https://example.invalid/other", body="a\u202eb\r\nc\x01"+"x"*6000)
        info = u._parse(raw, "2.0.0")
        self.assertTrue(info.notes.startswith("ab\nc"))
        self.assertLessEqual(len(info.notes), 4000)
        self.assertNotIn("invalid", info.page_url)

    def test_response_requests_only_fixed_endpoint_and_no_auth(self):
        opener = Mock()
        opener.open.return_value = Response(json.dumps(metadata()).encode(), u.LATEST)
        with patch.object(u, "build_opener", return_value=opener):
            self.assertTrue(u.check_update().auto_available)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, u.LATEST)
        self.assertNotIn("Authorization", request.headers)
        self.assertLessEqual(opener.open.call_args.kwargs["timeout"], 30)

    def test_size_redirect_and_unexpected_response_rejected(self):
        for response in (Response(b"x"*(u._MAX_META+1), u.LATEST),
                         Response(b"{}", "http://example.invalid/foo"), Response(b"{}",u.LATEST,status=206)):
            opener = Mock()
            opener.open.return_value = response
            with patch.object(u, "build_opener", return_value=opener), self.assertRaises(u.UpdateError):
                u.check_update()
        good = "https://release-assets.githubusercontent.com/github-production-release-asset/123/abc-def?sig=temporary"
        req = Request(u.Update(VERSION).asset_url)
        self.assertEqual(u._Redirect(True).redirect_request(req,None,302,"",{},good).full_url, good)
        for url in (good.replace("https:", "http:"), good.replace(".com/", ".com.example.invalid/"),
                    good.replace("https://", "https://u@"), good.replace("/123/", "/../"),
                    good.replace("github-production-release-asset", "other"), "file:///C:/unrelated.exe"):
            with self.assertRaises(u.UpdateError):
                u._Redirect(True).redirect_request(req,None,302,"",{},url)
        with self.assertRaises(u.UpdateError):
            u._Redirect(False).redirect_request(req,None,302,"",{},good)

    def test_install_requires_actual_frozen_exe_matching_registry_and_uninstaller(self):
        import winreg
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            exe = folder / "FreeAgent.exe"
            exe.write_text("inert")
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(exe)), \
                    patch.object(winreg, "OpenKey") as reg, patch.object(winreg, "QueryValueEx") as value:
                value.return_value = (str(folder), winreg.REG_SZ)
                self.assertFalse(u.is_installed())
                (folder/"unins000.exe").write_text("inert")
                self.assertTrue(u.is_installed())
                self.assertIn("1257D3F9-9588-483E-8CC5-0423D3C4B03C", reg.call_args.args[1])
                value.return_value = (str(folder/"different"), winreg.REG_SZ)
                self.assertFalse(u.is_installed())
            self.assertFalse(u.is_installed())


@unittest.skipUnless(os.name == "nt", "Windows handle checks")
class UpdateCacheTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        roaming = self.base / "Roaming"
        roaming.mkdir()
        self.enterContext(patch.dict(os.environ, APPDATA=str(roaming)))
        self.root = roaming/"FreeAgent"
        self.info = u._parse(metadata(), "2.0.0")
        self.target = self.root/"updates"/self.info.filename
        self.installed = self.enterContext(patch.object(u,"is_installed",return_value=True))
        self.net = self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("no network")))
        self.spawn = self.enterContext(patch.object(u.subprocess,"Popen"))

    def tearDown(self):
        self.net.assert_not_called()

    def fetch(self, payload=PAYLOAD, declared=None, progress=None):
        @contextmanager
        def response(url,asset=False):
            assert url == self.info.asset_url and asset
            yield Response(payload,url,size=declared)
        with patch.object(u,"_response",response):
            return u.download_update(self.info,progress=progress)

    def test_verified_download_progress_reuse_and_pinned_launch(self):
        progress = Mock()
        target = self.fetch(declared=len(PAYLOAD),progress=progress)
        self.assertEqual(target, self.target)
        self.assertEqual(target.read_bytes(), PAYLOAD)
        progress.assert_called_with(len(PAYLOAD),len(PAYLOAD))
        with patch.object(u,"_response",side_effect=AssertionError("no second download")):
            self.assertEqual(u.download_update(self.info),target)
        def simulated_createprocess(cmd, **kwargs):
            self.assertEqual(cmd,[str(target),"/NORESTART"])
            self.assertEqual(kwargs["executable"],str(target))
            self.assertFalse(kwargs["shell"])
            # No writable second handle during verification and CreateProcess.
            with self.assertRaises(PermissionError):
                with target.open("r+b"):
                    pass
        self.spawn.side_effect = simulated_createprocess
        u.launch_update(self.info,target)
        self.spawn.assert_called_once()

    def test_bad_hash_wrong_size_short_read_oversize_never_published(self):
        for data,length in ((b"x"*len(PAYLOAD),len(PAYLOAD)), (PAYLOAD[:-1],None),
                            (PAYLOAD+b"x",None), (PAYLOAD,len(PAYLOAD)+1)):
            with self.assertRaises(u.UpdateError):
                self.fetch(data,length)
            self.assertFalse(self.target.exists())
            self.assertEqual(list(self.target.parent.glob("*.part")),[])
        self.spawn.assert_not_called()

    def test_cancellation_and_failed_redownload_preserve_existing_file(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"previous")
        with self.assertRaises(u.UpdateError):
            self.fetch(progress=lambda received,total:False)
        self.assertEqual(self.target.read_bytes(),b"previous")
        self.assertEqual(list(self.target.parent.glob("*.part")),[])
        self.spawn.assert_not_called()

    def test_launch_rechecks_full_digest_path_and_installed_mode(self):
        target=self.fetch()
        target.write_bytes(b"x"*len(PAYLOAD))
        with self.assertRaises(u.UpdateError):
            u.launch_update(self.info,target)
        with self.assertRaises(u.UpdateError):
            u.launch_update(self.info,self.base / self.info.filename)
        self.installed.return_value=False
        with self.assertRaises(u.UpdateError):
            self.fetch()
        with self.assertRaises(u.UpdateError):
            u.launch_update(self.info,target)
        self.spawn.assert_not_called()

    def test_manual_only_and_downgrade_cannot_download(self):
        for item in (u.Update(VERSION),u.Update("1.0.0","",len(PAYLOAD),self.info.sha256)):
            with self.assertRaises(u.UpdateError):
                u.download_update(item)
        self.assertFalse(self.target.exists())

    def test_hardlinked_cached_file_is_rejected(self):
        self.target.parent.mkdir(parents=True)
        original=self.base/"other"
        original.write_bytes(PAYLOAD)
        os.link(original,self.target)
        with self.assertRaises(u.UpdateError):
            self.fetch()
        with self.assertRaises(u.UpdateError):
            u.launch_update(self.info,self.target)
        self.assertEqual(original.read_bytes(),PAYLOAD)
        self.spawn.assert_not_called()

    def test_junction_cache_parent_is_not_followed(self):
        outside=self.base/"unrelated"
        outside.mkdir()
        # cmd's junction helper is needed only for this temporary fixture. No installer runs.
        with patch.object(u.subprocess,"Popen",ORIGINAL_POPEN):
            result=subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(self.root),str(outside)],
                                  capture_output=True)
        if result.returncode:
            self.skipTest("Windows junction not available")
        with self.assertRaises(u.UpdateError):
            self.fetch()
        self.assertEqual(list(outside.iterdir()),[])
        self.spawn.assert_not_called()


ORIGINAL_POPEN = subprocess.Popen
