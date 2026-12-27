import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import release_check as release


class ReleaseTests(unittest.TestCase):
    def test_exchange_calendar_is_checked_before_a_release(self):
        from datetime import date
        status=release.calendar_status(date(2026,12,25))
        self.assertEqual(status["through"],dict(CN=2027,HK=2027,US=2027))
        self.assertFalse(status["update_due"])
        self.assertTrue(release.calendar_status(date(2027,12,1))["update_due"])
        with self.assertRaisesRegex(ValueError,"2028"):
            release.calendar_status(date(2028,1,3))

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def put(self, name, data=b"ok"):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_inventory_checks_only_config_and_code(self):
        self.put("web/index.html")
        self.put("web/data/report.js")
        self.put("web/admin/.temp.js")
        self.put("web/._index.html")
        self.put("web/assets/old.js")
        self.put("web/reports/pdfjs-1/wasm/openjpeg.wasm")
        file = self.put("web/admin/control.js")
        (self.root/"web/external.js").symlink_to(file)
        (self.root/"web/alias").symlink_to(file.parent, target_is_directory=True)
        self.put("pipeline/trend_snapshot.py")
        self.put("pipeline/stock_api.py")
        self.put(release.DEPLOY+"/ashare-service.service")
        self.put(release.DEPLOY+"/relay-active.json")
        self.put(release.DEPLOY+"/private.json")
        self.put(release.DEPLOY+"/auth.token")
        files = release.components(self.root/release.DEPLOY, self.root/"pipeline",
                                   self.root/"web", self.root/"web/admin", self.root/release.DEPLOY)
        self.assertEqual(set(files), {"pipeline/stock_api.py", "web/index.html", "web/admin/control.js",
                                     "systemd/ashare-service.service", release.DEPLOY+"/relay-active.json",
                                     "web/reports/pdfjs-1/wasm/openjpeg.wasm"})

    def test_suite_removal_or_source_change_invalidates_check(self):
        with self.assertRaisesRegex(ValueError, "regression suite"):
            release.sources(self.root)
        for names in release.ESSENTIAL.values():
            for suite in names:
                self.put("tests/test_"+suite+".py")
        original = self.put("web/index.html")
        files, source = release.sources(self.root)
        self.assertEqual(files["web/index.html"], release.digest(b"ok"))
        self.put("tests/asset.js")
        self.assertNotEqual(release.sources(self.root)[1], source)
        original.write_bytes(b"changed")
        self.assertNotEqual(files, release.sources(self.root)[0])

    def test_missing_compressed_asset_is_an_error(self):
        sha = release.digest(b"ok")
        manifest = {"index_sha256": sha, "reader": {"sha256": sha}, "assets": {}}
        self.put("index.html")
        self.put("reports/index.html")
        manifest["details"]={}
        for page in ("asset","sector"):
            self.put(page+"/index.html")
            manifest["details"][page]={"path":page+"/index.html","sha256":sha}
        for name in ("style", "early", "main", "sections", "tools", "insights", "detailstyle", "detailcore"):
            path = f"assets/workbench-{name}.0011223344556677.js"
            self.put(path)
            info = {"path": path, "sha256": sha, "encoded": {}}
            for ext in ("gz", "br"):
                stream = self.put(path+"."+ext)
                info["encoded"][ext] = {"path": path+"."+ext, "sha256": sha}
            manifest["assets"][name] = info
        self.put("manifest.json", json.dumps(manifest).encode())
        self.assertEqual(len(release.built_files(self.root)), 28)
        early = manifest["assets"]["early"]
        early["embedded"] = True
        for entry in early.pop("encoded").values():
            (self.root/entry["path"]).unlink()
        self.put("manifest.json", json.dumps(manifest).encode())
        self.assertEqual(len(release.built_files(self.root)), 26)
        stream.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            release.built_files(self.root)
        stream.unlink()
        with self.assertRaisesRegex(ValueError, "integrity"):
            release.built_files(self.root)

    def test_receipt_verifies_every_file_but_tolerates_cached_assets(self):
        sha = release.digest(b"ok")
        expected = {"web/index.html": sha, "web/app.js": sha}
        record = {"schema": 1, "files": expected, "git": None}
        record["id"] = release.fingerprint(record)
        ok = release.verify(record, {**expected, "web/assets/old.js": sha, "systemd/host.conf": sha})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["matched"], 2)
        self.assertEqual(ok["extra_units"], ["systemd/host.conf"])
        bad = release.verify(record, {"web/app.js": release.digest(b"bad")})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["matched"], 0)
        self.assertEqual(bad["changed"], ["web/app.js"])
        self.assertEqual(bad["missing"], ["web/index.html"])
        with self.assertRaisesRegex(ValueError, "installed"):
            release.verify(record, {"web/app.js": "not_a_hash"})
        with self.assertRaisesRegex(ValueError, "release record"):
            release.verify({**record, "git": {}}, expected)

    def test_private_receipts_cannot_be_written_to_web(self):
        with patch.object(release, "ROOT", self.root), patch.object(release.shutil, "which", return_value="node"):
            with self.assertRaisesRegex(ValueError, "private"):
                release.prepare(self.root/"web"/"diagnostics")
        self.assertFalse((self.root/"web").exists())
