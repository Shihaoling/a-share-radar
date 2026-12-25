"""Exchange opening reads cannot change the canonical snapshot or its dates."""
from copy import deepcopy
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "deploy/tencent-preview")]
from listed_directory import build_directory, directory_path, publish_directory
from relay_quotes import publish


def sample():
    return {"generated_at": "2026-12-20T02:22:01+08:00", "schema_version": 1,
            "sectors": [{"code": "1", "name": "能源"}], "funds": [
                {"code": f"{i:06d}.SH", "name": "基金" + str(i), "tags": [{"type": "index"}],
                 "price": i / 10, "test": [False, 0, None][i % 3], **({"nav": None} if i == 3 else {})}
                for i in range(12)]}


class ListedDirectoryTests(unittest.TestCase):
    def test_roundtrip_missing_null_numeric_bool_and_array(self):
        original = sample()
        compact = build_directory(deepcopy(original))
        self.assertEqual((compact["width"], compact["count"]), (6, 12))
        restored = [{} for _ in range(compact["count"])]
        for key, col in compact["columns"].items():
            if isinstance(col, list):
                for i, value in enumerate(col):
                    restored[i][key] = value
            else:
                for i, idx in enumerate(col["ids"]):
                    if idx >= 0:
                        restored[i][key] = col["values"][idx]
        self.assertEqual(json.dumps({**compact["meta"], "funds": restored}, sort_keys=True),
                         json.dumps(original, sort_keys=True))
        self.assertEqual(compact["columns"]["test"]["ids"][:3], [0, 1, 2])

    def test_invalid_catalogue_does_not_get_a_quick_read(self):
        for patch in ({"schema_version": 2}, {"funds": []}, {"generated_at": "2026-12-20"},
                      {"fund_count": 50}, {"funds": [sample()["funds"][0]] * 2}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                build_directory({**sample(), **patch})
        for field in ({"code": "000123.OF"}, {"name": " "}, {"__proto__": {}}, {"constructor": None},
                      {"values": float("nan")}, {"prototype": [1]}, {"A-B": 1}, {"a"*49: 1}):
            with self.subTest(field=field), self.assertRaises(ValueError):
                packet = sample()
                packet["funds"][0].update(field)
                build_directory(packet)

    def test_optional_read_invalidated_even_on_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "public-funds.json"
            fast = directory_path(output)
            packet = sample()
            self.assertEqual(publish_directory(output, packet, publish), "ready")
            self.assertEqual(json.loads(fast.read_bytes()), build_directory(packet))
            packet["generated_at"] = "2026-12-21T21:22:00+08:00"

            def disk_problem(path, data):
                if path == fast and "columns" in data:
                    raise OSError("interrupted")
                publish(path, data)

            self.assertEqual(publish_directory(output, packet, disk_problem), "fallback:OSError")
            self.assertEqual(json.loads(fast.read_bytes()), {"status": "refreshing"})
            self.assertEqual(json.loads(output.read_bytes()), packet)
            self.assertEqual(publish_directory(output, packet, publish), "ready")
            self.assertEqual(json.loads(fast.read_bytes()), build_directory(packet))

    def test_bad_fast_read_cannot_prevent_publishing_full_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "public-funds.json"
            path = directory_path(output)
            publish_directory(output, sample(), publish)
            packet = {**sample(), "schema_version": 2}

            def read_only_alternative(target, data):
                if target == path:
                    raise OSError("unavailable")
                publish(target, data)

            self.assertEqual(publish_directory(output, packet, read_only_alternative), "fallback:ValueError")
            self.assertFalse(path.exists())
            self.assertEqual(json.loads(output.read_bytes()), packet)

    def test_web_route_limited_to_exact_public_read(self):
        config = (ROOT / "deploy/tencent-preview/nginx.conf").read_text()
        self.assertEqual(config.count("location = /data/funds-list.json {"), 2)
        self.assertEqual(config.count("request-usage/public-funds-list.json;"), 2)
