"""Publication windows are separate from API attempts and from the browser clock."""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "deploy/tencent-preview"), str(ROOT / "scripts")]
from quote_cadence import Cadence, WINDOWS
from request_usage import write_snapshot
import quote_cadence_report as audit


DAY = "2026-12-18"
NEXT = "2026-12-21"


def stamp(clock, day=DAY):
    return f"{day}T{clock}+08:00"


def epoch(clock, day=DAY):
    return datetime.fromisoformat(stamp(clock, day)).timestamp()


def feed(meter, tick, at, day=DAY):
    item = {"id":"600101.SH", "price":12.34, "timestamp_quality":"exchange_timestamp",
            "quote_timestamp":stamp(tick, day)}
    meter.observe("board-stock-quotes", {"source":"sxdata_relay", "trade_date":day,
                                        "stocks":[item]}, epoch(at, day))


def exercise(meter):
    for tick, at in (("09:58:59","09:59:00"), ("09:59:29","09:59:31"),
                     ("09:59:29","09:59:38"), ("09:59:20","09:59:43"),
                     ("09:59:59","10:00:00"), ("10:00:54","10:01:00"), ("10:01:59","10:02:01"),
                     ("14:28:59","14:29:00"), ("14:29:40","14:29:46"),
                     ("14:29:59","14:30:00"), ("14:30:42","14:31:01")):
        feed(meter, tick, at)


class QuoteWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.file = self.folder / "quote-histograms.json"
        self.archive = self.folder / "quote-cadence" / (DAY + ".json")
        self.meter = Cadence(self.file)

    def test_nonoverlapping_views_count_by_later_publication_and_skip_lunch(self):
        exercise(self.meter)
        summary = self.meter.summary()
        views = summary["windows"]
        self.assertEqual(set(views), {"day", *WINDOWS})
        self.assertFalse(summary["window_partial"])
        self.assertEqual({key:(rows[0]["updates"], rows[0]["pairs"], rows[0]["median"],
                                rows[0]["p95"], rows[0]["within60"]) for key, rows in views.items()},
                         {"opening":(2,1,31,31,100), "late_morning":(3,3,60,61,66.67),
                          "early_afternoon":(2,1,46,46,100), "closing":(2,2,14,61,50),
                          "day":(9,7,46,61,71.43)})
        self.assertEqual(views["day"][0]["over60"], 2)
        self.assertEqual(views["day"][0]["regressed"], 1)
        self.assertEqual(views["day"][0]["repeated"], 1)
        self.assertEqual(views["opening"][0]["repeated"], 1)
        for field, value in summary["groups"][0].items():
            self.assertEqual(views["day"][0][field], value)
        self.assertEqual(set(summary["periods"]), {"opening","morning","afternoon"})

    def test_zero_volume_and_same_timestamp_remain_visible_without_fabricated_pairs(self):
        def etfs(tick, at, volume=0, cash=0):
            def share(count, amount, reported=tick):
                return {"volume":{"value":count,"as_of":stamp(tick)},
                        "amount":{"value":amount,"as_of":stamp(reported),"unit":"元"}}
            self.meter.observe("etf-liquidity", dict(source="rt_etf_k", trade_date=DAY, items={
                "512001.SH":share(volume,cash), "512002.SH":share(10,1e8),
                "512003.SH":share(11,1e7), "512004.SH":share(1,2e8,"09:20:00"),
                "512005.SH":{"volume":None}, "512006.SH":{"volume":{"value":float("inf")}},
            }),epoch(at))
        etfs("09:25:00","09:30:01")
        etfs("09:30:02","09:30:05")
        etfs("09:30:02","09:30:35")
        etfs("09:30:56","09:31:05")
        etfs("09:31:40","09:31:45",10,1e7)
        etfs("09:31:40","13:00:15",10,1e7)
        etfs("13:00:30","13:00:35",20,1e8)
        report = self.meter.summary()
        self.assertEqual({row["group"] for row in report["groups"]}, {"etf", "etf_active"})
        rows = {row["group"]:row for row in report["windows"]["day"]}
        self.assertEqual((rows["etf"]["updates"], rows["etf"]["pairs"]), (16,8))
        self.assertEqual((rows["etf_zero"]["updates"], rows["etf_zero"]["pairs"]), (2,1))
        self.assertEqual((rows["etf_zero"]["carried"], rows["etf_zero"]["repeated"]), (1,1))
        self.assertEqual((rows["etf_other"]["updates"], rows["etf_other"]["pairs"]), (5,2))
        self.assertEqual((rows["etf_active"]["updates"], rows["etf_active"]["pairs"]), (5,2))
        self.assertEqual((rows["etf_unknown"]["updates"], rows["etf_unknown"]["pairs"]), (4,2))
        self.assertEqual(rows["etf"]["carried"], 8)
        self.assertEqual(rows["etf"]["repeated"], 4)
        self.assertEqual(rows["etf"]["p95"], 60)
        self.assertTrue(self.meter.save(write_snapshot))
        self.assertEqual(Cadence(self.file).summary(), report)
        self.assertNotIn("51200", self.file.read_text())

    def test_only_carry_forward_has_no_percentile(self):
        self.meter.observe("etf-liquidity",dict(source="rt_etf_k",trade_date=DAY,
            items={"512100.SH":{"volume":{"value":0,"as_of":stamp("09:25:00")}}}),epoch("09:30:03"))
        data = self.meter.summary()["windows"]["opening"]
        self.assertEqual({row["group"] for row in data}, {"etf","etf_zero"})
        for row in data:
            self.assertEqual((row["updates"],row["pairs"],row["carried"]), (0,0,1))
            self.assertIsNone(row["within60"])
            self.assertIsNone(row["p95"])
            self.assertIsNone(row["last_at"])
        self.assertTrue(self.meter.save(write_snapshot))
        self.assertEqual(self.meter.summary(), Cadence(self.file).summary())

    def test_correction_on_the_same_etf_timestamp_does_not_create_an_active_tick(self):
        def tick(source, ready, amount):
            row = {"volume":{"value":10,"as_of":stamp(source)},
                   "amount":{"value":amount,"unit":"元","as_of":stamp(source)}}
            self.meter.observe("etf-liquidity",dict(source="rt_etf_k",trade_date=DAY,
                items={"512100.SH":row}),epoch(ready))
        tick("09:30:01","09:30:02",1e7)
        tick("09:30:01","09:30:25",1e8)
        tick("09:30:40","09:30:48",1e8)
        tick("09:31:01","09:31:15",1e8)
        tick("09:31:40","09:31:45",None)
        tick("09:32:01","09:32:09",1e8)
        rows = {row["group"]:row for row in self.meter.summary()["windows"]["opening"]}
        self.assertEqual((rows["etf"]["updates"],rows["etf"]["pairs"]), (5,4))
        active = rows["etf_active"]
        self.assertEqual((active["updates"],active["pairs"],active["repeated"],active["p95"]), (3,1,1,27))
        self.assertTrue(self.meter.save(write_snapshot))
        self.assertEqual(self.meter.summary(), Cadence(self.file).summary())

    def test_last_auction_observation_respects_file_grace_and_first_pair_after_lunch(self):
        feed(self.meter, "11:30:00", "11:31:12")
        feed(self.meter, "11:30:00", "12:00:00")
        feed(self.meter, "11:30:00", "13:00:01")
        feed(self.meter, "13:00:00", "13:00:04")
        feed(self.meter, "14:59:59", "15:00:07")
        feed(self.meter, "15:00:00", "15:01:59")
        feed(self.meter, "15:00:08", "15:02:00")
        views = self.meter.summary()["windows"]
        self.assertEqual(views["late_morning"][0]["updates"], 1)
        self.assertEqual(views["early_afternoon"][0]["pairs"], 0)
        self.assertEqual(views["closing"][0]["pairs"], 2)
        self.assertEqual(views["day"][0]["updates"], 4)
        self.assertEqual(views["closing"][0]["last_at"], epoch("15:01:59"))
        self.assertEqual(views["closing"][0]["lag90"], 119)

    def test_cohort_switches_do_not_inflate_the_residual_etf_distribution(self):
        for at, amount in (("09:59:00",1e6), ("09:59:20",1e6), ("09:59:45",None),
                           ("10:00:05",None), ("10:00:35",1e7), ("10:01:15",1e7),
                           ("13:00:05",1e7), ("14:29:35",1e7), ("14:30:00",1e8),
                           ("14:30:40",1e8), ("14:31:05",None), ("14:31:25",None)):
            row = {"volume":{"value":12,"as_of":stamp(at)},
                   "amount":{"value":amount,"unit":"元","as_of":stamp(at)}}
            self.meter.observe("etf-liquidity", dict(source="rt_etf_k", trade_date=DAY,
                items={"512100.SH":row}), epoch(at))
        views = self.meter.summary()["windows"]
        rows = {r["group"]:r for r in views["day"]}
        self.assertEqual((rows["etf"]["updates"],rows["etf"]["pairs"]), (12,10))
        other = rows["etf_other"]
        self.assertEqual((other["updates"],other["pairs"],other["median"],other["p95"]), (6,3,40,5370))
        self.assertEqual((rows["etf_unknown"]["pairs"],rows["etf_unknown"]["p95"]), (2,20))
        self.assertEqual((rows["etf_active"]["pairs"],rows["etf_active"]["p95"]), (1,40))
        self.meter.save(write_snapshot)
        self.assertEqual(self.meter.summary(), Cadence(self.file).summary())
        saved = json.loads(self.file.read_bytes())["window_counters"]
        for key in WINDOWS:
            self.assertNotIn("gaps",saved[key].get("etf_other", {}))
        self.assertEqual(saved["closing"]["etf"]["switches"], {"25":2})

    def test_checkpoint_compactness_restore_and_no_restart_gap(self):
        exercise(self.meter)
        self.assertTrue(self.meter.save(write_snapshot))
        before = self.meter.summary()
        checkpoint = json.loads(self.file.read_bytes())
        self.assertEqual(checkpoint["schema"], 1)
        self.assertNotIn("600101", self.file.read_text())
        for key in WINDOWS:
            self.assertEqual("gaps" in checkpoint["window_counters"][key]["universe"], key == "closing")
        meter = Cadence(self.file)
        self.assertEqual(meter.summary(), before)
        feed(meter, "14:30:42", "14:31:10")
        self.assertEqual(meter.summary(), before)
        feed(meter, "14:36:59", "14:37:05")
        self.assertEqual(meter.summary()["windows"]["day"][0]["pairs"], 7)
        feed(meter, "14:37:30", "14:37:34")
        self.assertEqual(meter.summary()["windows"]["day"][0]["pairs"], 8)

    def test_legacy_or_invalid_extension_keeps_original_panels_until_next_session(self):
        exercise(self.meter)
        self.meter.save(write_snapshot)
        expected = self.meter.summary()
        checkpoint = json.loads(self.file.read_bytes())
        checkpoint["window_counters"]["closing"]["universe"]["gaps"]["45"] = 1
        for packet in (checkpoint, {k:v for k,v in checkpoint.items() if k != "window_counters"}):
            write_snapshot(self.file, packet)
            meter = Cadence(self.file)
            report = meter.summary()
            self.assertTrue(report["window_partial"])
            self.assertIsNone(report["windows"])
            for field in ("groups", "periods", "day"):
                self.assertEqual(report[field], expected[field])
            feed(meter, "14:32:00", "14:32:10")
            self.assertTrue(meter.summary()["window_partial"])
            feed(meter, "09:30:01", "09:30:04", NEXT)
            self.assertFalse(meter.summary()["window_partial"])
            self.assertEqual(meter.summary()["windows"]["day"][0]["updates"], 1)
            self.assertTrue(meter.save(write_snapshot))
            self.assertIsNone(json.loads(self.archive.read_bytes())["windows"])

    def test_archive_after_scan_grace_is_atomic_and_retried_once_on_failure(self):
        exercise(self.meter)
        self.meter.scan(self.folder, epoch("15:02:29"))
        self.meter.save(write_snapshot)
        self.assertFalse(self.archive.exists())
        self.meter.scan(self.folder, epoch("15:02:30"))
        def denied(path, data):
            self.assertEqual(path, self.archive)
            raise OSError
        self.assertFalse(self.meter.save(denied))
        self.assertTrue(self.meter.save(write_snapshot))
        packet = json.loads(self.archive.read_bytes())
        self.assertEqual(packet["kind"], "quote-cadence-day")
        self.assertEqual(packet["windows"], self.meter.summary()["windows"])
        self.assertNotIn("600101", self.archive.read_text())
        for meter in (self.meter, Cadence(self.file)):
            meter.scan(self.folder, epoch("15:04:00"))
            self.assertTrue(meter.save(denied))

    def test_directory_review_preserves_missing_sessions_and_prefers_one_copy_per_day(self):
        exercise(self.meter)
        self.meter.scan(self.folder, epoch("15:03:00"))
        self.meter.save(write_snapshot)
        sunday = datetime.fromisoformat("2026-12-20").date()
        result = audit.report(self.folder, days=2, through=sunday)
        self.assertEqual([(row["day"], row["source"]) for row in result["days"]],
                         [("2026-12-17","missing"), (DAY,"archive")])
        feed(self.meter, "09:30:00", "09:30:04", NEXT)
        self.meter.save(write_snapshot)
        result = audit.report(self.folder)
        self.assertEqual([(row["day"], row["source"]) for row in result["days"]],
                         [("2026-12-17","missing"), (DAY,"archive"), (NEXT,"checkpoint")])
        self.assertEqual(result["days"][1]["views"]["day"][0]["pairs"], 7)
        self.assertEqual(result["days"][2]["views"]["day"][0]["pairs"], 0)
        self.assertIn("本交易日缺少发布记录", "\n".join(audit.markdown(result)))
        self.assertIn("71.43%", "\n".join(audit.markdown(result)))
        self.assertNotIn("600101", json.dumps(result))
        self.archive.rename(self.archive.with_name("2026-12-17.json"))
        with self.assertRaises(ValueError):
            audit.report(self.folder)

    def test_offline_batches_and_attempts_do_not_masquerade_as_updates(self):
        exercise(self.meter)
        self.meter.save(write_snapshot)
        checkpoint = json.loads(self.file.read_bytes())
        del checkpoint["window_counters"]
        write_snapshot(self.file, checkpoint)
        batch_log, attempt_log = self.folder/"batches.json", self.folder/"attempts.json"
        batch = dict(api="rt_idx_k", route="primary", event="quote_batch",
                     started_at=stamp("09:59:55"), status="stale", wait_ms=14, request_ms=450,
                     collected_at=stamp("09:59:56.800"), published_at=stamp("10:00:00.050"))
        write_snapshot(batch_log, {"preview-relay":[
            batch, dict(api="rt_idx_k",route=None,event="request_deferred",started_at=stamp("10:01:00"),
                        wait_ms=50,request_ms=4),
            {**batch,"started_at":stamp("12:01:00")}, {**batch,"started_at":stamp("10:01:01",NEXT)}
        ], "policy":"not-for-reporting"})
        write_snapshot(attempt_log, {"quotes":[
            [epoch("09:59:56"),"rt_idx_k","primary","timeout",4200],
            [epoch("10:00:01"),"rt_idx_k","backup","ok",430],
            [epoch("14:30:01"),"rt_etf_k","primary","limited",740],
            [epoch("15:01:00"),"rt_idx_k","backup","ok",1],
        ]})
        result = audit.report(self.file, batches=batch_log, attempts=attempt_log)
        day, = result["days"]
        self.assertTrue(day["window_partial"])
        self.assertEqual(set(day["views"]), {"day","opening","morning","afternoon"})
        self.assertEqual(day["views"]["day"][0]["pairs"], 7)
        row, = day["batches"]["day"]
        self.assertEqual((row["events"],row["deferred"],row["returned"],row["stale"]), (2,1,1,1))
        self.assertEqual(row["wait"]["p95_ms"], 50)
        self.assertEqual(row["request"]["n"], 1)
        self.assertEqual(day["batches"]["opening"][0]["publish"]["p95_ms"], 3250)
        self.assertEqual(day["attempts"]["opening"][0]["timeout"], 1)
        self.assertEqual(day["attempts"]["late_morning"][0]["route"], "backup")
        self.assertEqual(day["attempts"]["closing"][0]["limited"], 1)
        self.assertEqual(sum(a["requests"] for a in day["attempts"]["day"]), 3)
        self.assertNotIn("not-for-reporting", json.dumps(result))
        self.assertIn("旧版记录", "\n".join(audit.markdown(result)))

    def test_invalid_archive_cannot_publish_private_or_negative_fields(self):
        exercise(self.meter)
        self.meter.scan(self.folder, epoch("15:03:00"))
        self.meter.save(write_snapshot)
        data = json.loads(self.archive.read_bytes())
        row = data["windows"]["day"][0]
        row["source_key"] = "not-for-reporting"
        write_snapshot(self.archive, data)
        self.assertNotIn("not-for-reporting",json.dumps(audit.report(self.archive)))
        row["updates"] = -5
        write_snapshot(self.archive, data)
        with self.assertRaises(ValueError):
            audit.report(self.archive)


if __name__ == "__main__":
    unittest.main()
