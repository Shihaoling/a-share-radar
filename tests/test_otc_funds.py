import json
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "deploy/tencent-preview")]
import otc_funds as otc

NOW = datetime.fromisoformat("2026-12-01T21:17:00+08:00")


class OtcFundsTests(unittest.TestCase):
    def test_compact_search_is_complete_and_supplement_is_independently_keyed(self):
        funds = [
            dict(code="000070.OF", name="🚀中证A50-C", manager="示例基金", category="指数",
                 nav_date="2026-11-25", nav=1.0256, accum_nav=1.0567, ann_date="2026-11-26"),
            dict(code="000081.OF", name="🚀中证A50-A", manager="示例基金", category="指数",
                 nav_date="2026-11-26", nav=1.0234, ann_date="2026-11-27"),
            dict(code="900001.OF", name="乙货币基金", category="货币型"),
        ]
        packet = dict(schema_version=1, market="O", generated_at=NOW.isoformat(),
                      catalog_as_of=NOW.isoformat(), categories={"指数": 2, "货币型": 1},
                      errors=["private-error"], gap_cursor="private-position", funds=funds)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"otc.json"
            index = otc.publish_search(path, packet)
            self.assertEqual(index, json.loads((Path(root)/"otc-search.json").read_bytes()))
            self.assertEqual(index, json.loads((Path(root)/"otc-search-stream.json").read_bytes()))
            values = json.loads((Path(root)/"otc-values.json").read_bytes())
            self.assertEqual(index["revision"], values["revision"])
            self.assertNotIn("private-", json.dumps([index, values]))
            self.assertEqual((index["fund_count"],index["nav_count"],index["manager_count"]),(3,2,1))
            self.assertEqual(index["latest_nav_date"],"2026-11-26")
            self.assertNotIn("nav", index)
            self.assertNotIn("names", values)
            self.assertEqual(values["steps"],[70,11,899920])
            self.assertEqual(values["nav"],[1.0256,1.0234,None])
            self.assertEqual(values["accum_nav"],[1.0567,None,None])
            reconstructed, code, name = {}, 0, ""
            for i, step in enumerate(index["steps"]):
                code += step
                prefix = name.encode("utf-16-le")[:2*index["prefix"][i]].decode("utf-16-le")
                name = prefix + index["names"][i]
                field, refs = index["nav_date"]
                reconstructed[f"{code:06d}.OF"] = name, field[refs[i]]
            self.assertEqual(reconstructed,{r["code"]:(r["name"],r.get("nav_date")) for r in funds})
            stamp = (Path(root)/"otc-search.json").stat().st_mtime_ns
            self.assertEqual(otc.publish_search(path, packet), index)
            self.assertEqual((Path(root)/"otc-search.json").stat().st_mtime_ns, stamp)
            funds[1]["nav"] = 1.0312
            self.assertNotEqual(otc.publish_search(path, packet)["revision"], index["revision"])
            with self.assertRaises(ValueError):
                otc.publish_search(path, {**packet,"funds":funds+[funds[0]]})
            with self.assertRaises(ValueError):
                otc.publish_search(path, {**packet,"funds":[dict(code="000001.SH",name="错误市场")]})

    def test_stream_covers_every_marker_and_default_page_without_repeating_codes(self):
        rows = [dict(code=f"{i:06d}.OF", name=f"混合份额{i}", manager="普通基金", category="混合型",
                     nav=1.125, nav_date="2026-11-27", private="private-note") for i in range(75)]
        for i, term in enumerate(otc.INDEX_TERMS, 32):
            rows[i]["manager" if i % 2 else "name"] += term.upper()
        rows[61]["name"] = "🚀,\n\"Ｅ　ＴＦ\""
        rows[62]["manager"] = "Ａ\ufeff５０"
        rows[74]["nav_date"] = "2026-11-30"
        packet = dict(schema_version=1, market="O", generated_at=NOW.isoformat(),
                      catalog_as_of=NOW.isoformat(), categories={"混合型": len(rows)},
                      errors=["private-error"], gap_cursor="private-position", funds=rows[::-1])
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"otc.json"
            index = otc.publish_search(path, packet)
            preview = otc.publish_preview(path, packet, revision=index["revision"])
            stream = path.with_name("otc-search-stream.json")
            raw = stream.read_bytes()
            self.assertEqual(raw.count(b",\n"), 1)
            self.assertNotIn(b"private-", raw)
            front, rest = json.loads(raw)
            self.assertEqual(front, json.loads(raw[1:].split(b",\n", 1)[0]))
            self.assertEqual([front["source_part"], rest["source_part"]], ["index-v1", "other-v1"])
            self.assertEqual(tuple(front["index_terms"]), otc.INDEX_TERMS)
            self.assertEqual(preview["revision"], index["revision"])
            groups = []
            for part in (front, rest):
                for key in ("revision", "generated_at", "catalog_as_of", "latest_nav_date", "nav_count", "manager_count"):
                    self.assertEqual(part[key], index[key])
                self.assertEqual(part["total_count"], len(rows))
                codes, code = set(), 0
                for step in part["steps"]:
                    code += step
                    codes.add(f"{code:06d}.OF")
                self.assertEqual(len(codes), part["fund_count"])
                groups.append(codes)
            defaults = {r["code"] for r in preview["funds"]}
            self.assertIn(rows[74]["code"], defaults)
            marked = {rows[i]["code"] for i in [*range(32, 32+len(otc.INDEX_TERMS)), 61, 62]}
            self.assertEqual(groups[0], defaults | marked)
            self.assertFalse(groups[0] & groups[1])
            self.assertEqual(groups[0] | groups[1], {row["code"] for row in rows})
            stamp = stream.stat().st_mtime_ns
            otc.publish_search(path, packet)
            self.assertEqual(stream.stat().st_mtime_ns, stamp)
            rows[74]["nav"] += .0001
            updated = otc.publish_search(path, packet)
            self.assertNotEqual(index["revision"], updated["revision"])
            self.assertEqual({part["revision"] for part in json.loads(stream.read_bytes())}, {updated["revision"]})

    def test_preview_prefers_recent_nav_and_keeps_complete_catalogue_counts(self):
        funds = [{"code": f"{i:06d}.OF", "nav": 1.1, "manager": "同一管理人",
                  "nav_date": "2026-12-02" if i == 34 else "2026-12-01"} for i in range(35)]
        packet = {"schema_version": 1, "market": "O", "generated_at": NOW.isoformat(),
                  "catalog_as_of": NOW.isoformat(), "categories": {"混合型": 35}, "funds": funds}
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "otc.json"
            preview = otc.publish_preview(base, packet)
            self.assertEqual(preview, json.loads((Path(folder) / "otc-preview.json").read_text()))
        self.assertEqual(preview["fund_count"], 35)
        self.assertEqual(preview["nav_count"], 35)
        self.assertEqual(preview["manager_count"], 1)
        self.assertEqual(preview["funds"][0]["code"], "000034.OF")
        self.assertEqual(len(preview["funds"]), 30)

    def test_paging_until_empty_and_ignored_offset(self):
        rows = [{"ts_code": f"{i:06d}.OF"} for i in range(5)]
        call = lambda _api, params: rows[params["offset"]:params["offset"] + 2]
        self.assertEqual(otc.all_pages(call, "fund_basic", {}), rows)
        with self.assertRaisesRegex(otc._Failure, "invalid_pagination"):
            otc.all_pages(lambda _api, _params: rows, "fund_basic", {})

    def test_real_share_codes_split_categories_and_keep_latest_filed_nav(self):
        def entry(code, name, kind):
            return {"ts_code": code, "name": name, "fund_type": kind, "market": "O", "status": "L", "found_date": "20200101"}
        funds = otc.catalog_rows([entry("000001.OF", "混合FOF-A", "混合型"), entry("000002.OF", "国际债券(QDII)-C", "债券型"),
                                  entry("000003.SH", "场内基金", "混合型"), entry("000004.OF", "C类", "货币型")], "2026-12-01")
        self.assertEqual([r["category"] for r in funds.values()], ["FOF", "QDII", "货币型"])
        def nav(day, ann, value):
            return {"ts_code": "000001.OF", "nav_date": day, "ann_date": ann, "unit_nav": value, "accum_nav": 1.8}
        otc.apply_nav(funds, [nav("20191231", "20200102", 2.2)], "2019-12-31", "2026-12-01")
        self.assertNotIn("nav", funds["000001.OF"])
        otc.apply_nav(funds, [nav("20261130", "20261201", 1.2), nav("20261130", "20261130", 1.1),
                              nav("20261130", "20261202", 8)], "2026-11-30", "2026-12-01")
        otc.apply_nav(funds, [nav("20261127", "20261130", 1.0)], "2026-11-27", "2026-12-01")
        self.assertEqual(funds["000001.OF"]["nav"], 1.2)
        self.assertEqual(funds["000001.OF"]["ann_date"], "2026-12-01")
        self.assertNotIn("nav", funds["000002.OF"])
        otc.apply_nav(funds, [{"ts_code":"000002.OF", "nav_date":"20190101", "ann_date":"20190102",
                              "unit_nav":1.2}], "2019-01-01", "2026-12-01")
        self.assertNotIn("nav", funds["000002.OF"])

    def test_rotating_gap_search_preserves_old_nav_date_and_skips_money_market(self):
        catalog = [{"ts_code": f"{n:06d}.OF", "market":"O", "status":"L", "name": f"基金{n}",
                    "fund_type": "货币型" if n == 1 else "混合型"} for n in range(1, 12)]
        get_codes = []
        def fetch(api, params):
            if api == "fund_basic":
                return [] if params["offset"] else catalog
            if "ts_code" not in params:
                return []
            if params["offset"]:
                return []
            codes = params["ts_code"].split(",")
            get_codes.extend(codes)
            return [{"ts_code":code, "nav_date":"20261030", "ann_date":"20261102", "unit_nav":1.18}
                    for code in codes]
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "otc.json"
            first = otc.collect(file, NOW, fetch)
            self.assertEqual(len(get_codes), 8)
            followup = otc.collect(file, NOW + timedelta(minutes=1), fetch)
            self.assertEqual(len(get_codes), 10)
            self.assertNotIn("000001.OF", get_codes)
            self.assertEqual(sum(f.get("nav_date") == "2026-10-30" for f in followup["funds"]), 10)
            self.assertNotIn("nav", first["funds"][0])

    def test_partial_network_failure_preserves_snapshot_and_dates(self):
        catalog = [{"ts_code":"000001.OF", "name":"基金A", "market":"O", "status":"L"}]
        def fetch(api, params):
            if params["offset"]:
                return []
            if api == "fund_basic":
                return catalog
            return [{"ts_code":"000001.OF", "nav_date":params["nav_date"], "ann_date":"20261201", "unit_nav": 1.01}]
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "published.json"
            data = otc.collect(file, now=NOW, fetch=fetch)
            self.assertEqual(data["funds"][0]["nav_date"], "2026-12-01")
            saved = file.read_bytes()
            index, values = (file.with_name("published-"+part+".json") for part in ("search","values"))
            pair = index.read_bytes(), values.read_bytes()
            self.assertEqual(json.loads(pair[0])["revision"],json.loads(pair[1])["revision"])
            stream = file.with_name("published-search-stream.json")
            before = stream.read_bytes()
            self.assertEqual(json.loads(file.with_name("published-preview.json").read_bytes())["revision"],
                             json.loads(pair[0])["revision"])
            def fail(_api, _params):
                raise otc._Failure("rate_limited")
            with self.assertRaises(otc._Failure):
                otc.collect(file, now=NOW + timedelta(minutes=10), fetch=fail)
            self.assertEqual(file.read_bytes(), saved)
            self.assertEqual((index.read_bytes(),values.read_bytes()),pair)
            self.assertEqual(stream.read_bytes(), before)
