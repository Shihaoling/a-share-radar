import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import market_fundamentals_history as h
from pipeline.stock_api import _Failure

NOW = datetime(2026, 12, 3, 12, 23, 40, tzinfo=ZoneInfo("Asia/Shanghai"))
DAY = "2026-12-01"
DAYS = [DAY, "2026-12-02"]


class HistoryTests(unittest.TestCase):
    def test_weekend_index_deferral_uses_only_one_existing_spare_slot(self):
        early = datetime(2026,12,20,15,47,8,tzinfo=NOW.tzinfo)
        late = early.replace(second=40)
        mark = self.cache / "index-yield.json"
        self.assertFalse(h.resume_index_slot(self.cache, late))
        h.publish(mark,{"minute":early.isoformat(timespec="minutes")})
        for wrong in (early,early.replace(second=28),late.replace(second=50),
                      late+timedelta(minutes=5),late+timedelta(days=1)):
            self.assertFalse(h.resume_index_slot(self.cache, wrong))
        self.assertTrue(h.resume_index_slot(self.cache,late))
        self.assertFalse(h.resume_index_slot(self.cache,late))
        h.publish(mark,{"minute":early.isoformat(timespec="minutes")})
        h.publish(self.cache/"last-reservation.json",{"started_at":early.timestamp()})
        self.assertFalse(h.resume_index_slot(self.cache,late))
        self.assertFalse(mark.exists())

    def test_weekend_retry_runs_only_when_an_index_request_was_yielded(self):
        early = datetime(2026,12,20,15,47,8,tzinfo=NOW.tzinfo)
        index = self.root / "index-daily/000001.SH.json"
        index.parent.mkdir()
        h.publish(index,{})
        attempted=[]
        def request(client,*args):
            client.admission_at=early.isoformat()
            client.count=int(bool(attempted))
            attempted.append(client)
            return True
        with (patch.object(sys,"argv",["history","--cache",str(self.cache),"--snapshots",str(self.root)]),
              patch.dict(os.environ,{"RADAR_SERVICE_GATE_FILE":str(self.gate)}),
              patch.object(h,"shanghai_now",return_value=early) as clock,
              patch.object(h,"run",return_value={}),
              patch("benchmark_history.step",return_value=False),
              patch("index_activity.step",side_effect=request),
              patch("valuation_archive.step") as other):
            h.main()
            clock.return_value=early.replace(second=40)
            h.main()
            h.main()
            self.assertEqual(len(attempted),2)
            clock.return_value=early+timedelta(minutes=5)
            h.main()
            clock.return_value=clock.return_value.replace(second=40)
            h.main()
            self.assertEqual(len(attempted),3)
            other.assert_not_called()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.output = self.root / "market.json"
        self.gate = self.root / "gate.json"

    def tick(self, fetch, *, now=NOW):
        return h.run(self.cache, self.output, self.root / "snapshots", now, fetch=fetch, days=DAYS)

    def test_idle_preflight_preserves_benchmark_slots_and_wakes_on_change(self):
        root=self.root/"state"
        gate=root/"relay/rate-gate.json"
        private=gate.parent/"market-fundamentals/history"
        snapshots=root/"asset-research/valuation-history"
        for path in (private/"rows.json",private/"checkpoint.json",
                     snapshots/"index-daily/000001.SH.json",root/"quote-output/market-fundamentals.json"):
            h.publish(path,{"sample":1})
        self.assertFalse(h.scheduled_idle(gate,NOW))
        soon=(NOW+timedelta(seconds=62)).timestamp()
        retry={"margin":{"2026-12-01":soon,"past":NOW.timestamp()-5}}
        stamp=h.idle_until(NOW,retry)
        self.assertEqual(stamp,soon)
        self.assertLessEqual(h.idle_until(NOW,{}),NOW.timestamp()+300)
        status=dict(outcome="waiting_for_missing_data",updated_at=NOW.isoformat(),idle_until=stamp)
        h.publish(private/"status.json",status)
        self.assertTrue(h.scheduled_idle(gate,NOW+timedelta(seconds=35)))
        self.assertFalse(h.scheduled_idle(gate,NOW+timedelta(seconds=62)))
        self.assertFalse(h.scheduled_idle(gate,NOW.replace(minute=22)))
        self.assertFalse(h.scheduled_idle(None,NOW))
        path=private/"checkpoint.json"
        future=(private/"status.json").stat().st_mtime_ns+20000000
        os.utime(path,ns=(future,future))
        self.assertFalse(h.scheduled_idle(gate,NOW))
        h.publish(private/"status.json",dict(status,target={"api":"daily"}))
        self.assertFalse(h.scheduled_idle(gate,NOW))
        (private/"status.json").write_text("[")
        self.assertFalse(h.scheduled_idle(gate,NOW))

    def test_dates_offhours_window_and_closed_market(self):
        days = h.history_window(NOW)
        self.assertNotIn("2026-12-03", days)
        self.assertEqual(days[-1], "2026-12-02")
        self.assertIn("2023-12-04", days)
        self.assertNotIn("2024-01-01", days)
        for hour, minute in ((9, 0), (11, 50), (12, 50), (15, 5), (16, 25)):
            self.assertTrue(h.protected_session(NOW.replace(hour=hour, minute=minute)))
        for hour, minute in ((12, 5), (12, 49), (17, 0)):
            self.assertFalse(h.protected_session(NOW.replace(hour=hour, minute=minute)))

    def test_range_receipts_resume_and_backoff_without_false_coverage(self):
        calls = []
        def fetch(api, params):
            calls.append((api, params))
            if api == "margin":
                return [{"trade_date": "20261201", "exchange_id": ex, "rzye": 3} for ex in h.market.EXCHANGES]
            return []
        status = self.tick(fetch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], ("margin", {"start_date": "20261201", "end_date": "20261202"}))
        self.assertEqual(status["coverage"]["financing_balance"], 1)
        self.assertEqual(h.read_packet(self.cache / "history/rows.json")["history"][0]["financing_balance"], 9)
        generation = h.read_packet(self.output)["generated_at"]
        self.tick(fetch, now=NOW + timedelta(minutes=1))
        self.assertEqual(calls[-1][0], "daily_info")
        self.assertEqual(h.read_packet(self.output)["generated_at"], generation)
        self.tick(fetch, now=NOW + timedelta(days=8))
        self.assertEqual(calls[-1], ("margin", {"start_date": "20261202", "end_date": "20261202"}))

    def test_live_period_reuses_disk_receipt_and_does_not_contact_provider(self):
        h.publish(self.cache / "margin.json", {DAY: dict.fromkeys(h.market.EXCHANGES, 2)})
        status = self.tick(lambda *a: self.fail("unexpected request"), now=NOW.replace(hour=10))
        self.assertEqual(status["outcome"], "protected_market_session")
        self.assertEqual(status["coverage"]["financing_balance"], 1)

    def test_deferred_start_does_not_mark_source_missing(self):
        def busy(*args):
            raise _Failure("priority_window", deferred=True)
        result = self.tick(busy)
        self.assertEqual(result["target"]["api"], "margin")
        asked = []
        self.tick(lambda api, p: asked.append(api) or [], now=NOW + timedelta(minutes=1))
        self.assertEqual(asked, ["margin"])

    def test_imported_volume_retains_only_regular_volume_from_before_field_existed(self):
        old = "2026-03-09"
        new = "2026-07-06"
        records = {"SH": {"count": 2100, "regular": 15100}, "SZ": {"count": 2600, "regular": 13400}}
        h.publish(self.cache / "history/imported-volume.json", {old: records, new: records})
        result = h.merged_receipts(self.cache, {}, {old, new})["daily-volume"]
        self.assertEqual(result, {old: records})
        self.assertFalse(h.market.matching_volume_coverage(result[old], {"SH": 2099, "SZ": 2600}))

    @staticmethod
    def ordinary_rows():
        return [{"ts_code":f"{600000+i}.SH" if i<1800 else f"{i-1800:06d}.SZ",
                 "trade_date":"20260706","vol":4,"amount":6,"ah_vol":None if i<716 else 0,
                 "ah_amount":None if i<716 else 0,"pct_chg":1 if i<1300 else -1 if i<4000 else 0}
                for i in range(4100)]

    def test_exchange_turnover_reference_excludes_depositary_receipts_and_does_not_fill_a_gap(self):
        day="2026-07-06"
        r={key:{} for key in h.RECEIPTS}
        r["margin"][day]={"SSE":1,"SZSE":2,"BSE":3}
        r["stock-totals"][day]={"stock_counts":{"SH":1800,"SZ":2300,"BJ":400},
            "stock_count":4500,"pe_ttm":13,"dividend_yield":2,"float_market_cap":11,"pb":1}
        data=self.ordinary_rows()
        h.collect("daily",[day],r,self.root,lambda *a:data)
        def assembled():
            return h.market.assemble([day],r,r["stock-totals"],NOW)["history"][0]
        previous={day:{**assembled(),"market_cap":4,"trading_volume":4}}
        def task(retry=None):
            return h.next_task([day],r,previous,{"fields:daily":{day:NOW.timestamp()+3600},**(retry or {})},NOW)
        self.assertEqual(task(),("daily_info",[day],None))
        def receipt(pairs):
            return [{"ts_code":code,"trade_date":"20260706","amount":amount} for code,amount in pairs]
        h.collect("daily_info",[day],r,self.root,lambda *a:receipt([("SH_A",13.5),("SH_STAR",1.5),("SZ_MAIN",971)]))
        self.assertEqual(task(),("sz_daily_info",[day],None))
        h.collect("sz_daily_info",[day],r,self.root,lambda *a:receipt([("主板A股",500000000),("创业板A股",None)]))
        self.assertNotIn("board_amounts",assembled())
        self.assertIsNone(task({"sz_daily_info-amount":{day:NOW.timestamp()+300}}))
        h.collect("sz_daily_info",[day],r,self.root,lambda *a:receipt([("创业板A股",200000000)]))
        entry=assembled()
        self.assertIsNone(entry["trading_amount"])
        self.assertEqual(entry["board_amounts"],{"SH_A":1350000000,"SH_STAR":150000000,
                                                "主板A股":500000000,"创业板A股":200000000})
        self.assertIsNone(task())
        h.publish(self.cache/"history/rows.json",{"history":[entry]})
        with patch.object(h.market,"history_sessions",return_value=[day]):
            out=h.market.publish_history(self.cache,self.root/"result.json",NOW)["history"][0]
        self.assertEqual(out["board_amounts"],entry["board_amounts"])
        h.collect("daily",[day],r,self.root,lambda *a:[{**e,"ah_amount":3,"ah_vol":3} for e in data])
        revised=h.market.assemble([day],r,r["stock-totals"],NOW,[out])["history"][0]
        self.assertNotIn("board_amounts",revised)
        self.assertEqual(revised["trading_amount"],4100*9*1000)

    def test_incomplete_after_close_does_not_hide_verified_breadth(self):
        day="2026-07-06"
        records={key:{} for key in h.RECEIPTS}
        records["margin"][day]={"SSE":1100}
        sample={"stock_counts":{"SH":1800,"SZ":2300,"BJ":350},"stock_count":4450,
                "pe_count":3687,"pe_ttm":17,"dividend_count":3000,"dividend_yield":2.3}
        records["stock-totals"][day]=sample
        data=self.ordinary_rows()
        self.assertTrue(h.collect("daily",[day],records,self.root,lambda *a:data))
        self.assertNotIn(day,records["daily-volume"])
        entry=h.market.assemble([day],records,records["stock-totals"],NOW)["history"][0]
        self.assertIsNone(entry["trading_volume"])
        self.assertIsNone(entry["trading_amount"])
        self.assertIsNone(entry["financing_balance"])
        self.assertEqual(entry["incomplete_volume"]["missing"],{"SH":716,"SZ":0})
        self.assertEqual(entry["incomplete_amount"]["regular"],4100*6*1000)
        self.assertEqual(entry["incomplete_volume"]["regular"],4100*4*100)
        self.assertEqual(entry["advancing_pct"],round(1300/4100*100,6))
        self.assertEqual((entry["up_count"],entry["down_count"],entry["flat_count"]),(1300,2700,100))
        h.publish(self.cache/"history/rows.json",{"history":[entry]})
        with patch.object(h.market,"history_sessions",return_value=[day]):
            out=h.market.publish_history(self.cache,self.root/"result.json",NOW)["history"][0]
        self.assertEqual(out["exchanges"],["SSE"])
        self.assertEqual(out["incomplete_amount"],entry["incomplete_amount"])
        self.assertIsNone(out["trading_amount"])
        complete=[{**r,"ah_vol":1,"ah_amount":1} for r in data]
        h.collect("daily",[day],records,self.root,lambda *a:complete)
        records["margin"][day].update(SZSE=2100,BSE=4)
        revised=h.market.assemble([day],records,records["stock-totals"],NOW,[out])
        with patch.object(h.market,"history_sessions",return_value=[day]):
            final=h.market.publish_history(self.cache,self.root/"result.json",NOW,recent=revised)["history"][0]
        self.assertNotIn("incomplete_amount",final)
        self.assertNotIn("incomplete_volume",final)
        self.assertEqual(final["trading_volume"],4100*5*100)
        self.assertEqual(final["trading_amount"],4100*7*1000)
        self.assertEqual(final["financing_balance"],3204)

    def test_partial_postclose_is_reported_separately_and_never_chained_to_older_partial(self):
        day="2026-07-06"
        sample={"SH":1800,"SZ":2300}
        data=self.ordinary_rows()
        data[1000].update(ah_vol=1.26,ah_amount=1.003)
        data[-1].update(ah_vol=2.5,ah_amount=10.001)
        evidence=h.market.daily_support(data,day,sample)
        self.assertEqual(evidence["volume"]["reported_after"],376)
        self.assertEqual(evidence["amount"]["reported_after"],11004)
        row={"stock_counts":sample}
        h.market.add_support(row,evidence)
        legacy={k:v for k,v in row["incomplete_amount"].items() if k!="reported_after"}
        h.market.retain_disclosures(row,{"incomplete_amount":legacy})
        self.assertEqual(row["incomplete_amount"]["reported_after"],11004)
        self.assertIsNone(row.get("trading_amount"))
        h.market.retain_disclosures(row,{"incomplete_amount":dict(legacy,missing={"SH":717,"SZ":0})})
        self.assertNotIn("reported_after",row["incomplete_amount"])
        without=h.market.daily_support([{**r,"ah_vol":None,"ah_amount":None} for r in data],day,sample)
        self.assertNotIn("reported_after",without["volume"])
        self.assertNotIn("reported_after",without["amount"])
        zeros=h.market.daily_support(self.ordinary_rows(),day,sample)
        self.assertEqual(zeros["amount"]["reported_after"],0)

    def test_breadth_rejects_mixed_days_and_missing_or_duplicate_names(self):
        day="2026-07-06"
        sample={"SH":1800,"SZ":2300}
        data=self.ordinary_rows()
        for altered in (data[1:], [data[1], *data[1:]], [{**data[0],"trade_date":"20260707"}, *data[1:]]):
            self.assertEqual(h.market.daily_support(altered,day,sample),{})
        data[0]["pct_chg"]=None
        result=h.market.daily_support(data,day,sample)
        self.assertNotIn("advancing_pct",result)
        self.assertEqual(result["volume"]["missing"]["SH"],716)
        self.assertEqual(h.market.daily_support(data,day,{**sample,"SZ":2301}),{})

    def test_prior_success_can_upgrade_once_without_starting_another_queue(self):
        records={k:{} for k in h.RECEIPTS}
        records["stock-totals"][DAY]={"stock_counts":{"SH":1800,"SZ":2300,"BJ":180}}
        prior={DAY:{"financing_balance":12,"market_cap":140,"float_market_cap":110,"pb":1.5}}
        hold={DAY:NOW.timestamp()+6*86400}
        retry={"daily":hold,"fields:daily":hold}
        for api in h.market.SECTIONS:
            retry[api]=hold
        self.assertEqual(h.next_task([DAY],records,prior,retry,NOW),("daily",[DAY],None))
        retry["daily-support"]=hold
        self.assertIsNone(h.next_task([DAY],records,prior,retry,NOW))
        retry.pop("daily-support")
        retry["daily"]={DAY:NOW.timestamp()+3600}
        self.assertIsNone(h.next_task([DAY],records,prior,retry,NOW))

    def test_paginated_cross_section_saved_and_resumed_without_second_request(self):
        records = {key: {} for key in h.RECEIPTS}
        offsets = []
        def fetch(api, params):
            offsets.append(params["offset"])
            return [{"ts_code": f"60000{i}.SH", "trade_date": "20261201"} for i in range(2)] if not params["offset"] else []
        with patch.object(h, "PAGE_SIZE", 2):
            self.assertFalse(h.collect("daily_basic", [DAY], records, self.root, fetch))
            self.assertEqual(offsets, [0])
            self.assertTrue(h.collect("daily_basic", [DAY], records, self.root, fetch))
            self.assertEqual(offsets, [0, 2])
        self.assertNotIn(DAY, records["stock-totals"])

    def test_old_coverage_upgrades_recent_session_once_without_starving_live_queue(self):
        records = {k:{} for k in h.RECEIPTS}
        stocks = {"stock_counts":{"SH":2300,"SZ":2500,"BJ":200}, "pb":1.6}
        records["stock-totals"] = {DAY:stocks}
        completed = {DAY:{"market_cap":24,"financing_balance":2,"trading_volume":5}}
        retry = {"daily_basic":{DAY:NOW.timestamp()+86400}}
        self.assertEqual(h.next_task([DAY],records,completed,retry,NOW),("daily_basic",[DAY],None))
        retry["fields:daily_basic"] = retry["daily_basic"]
        self.assertEqual(h.next_task([DAY],records,completed,retry,NOW),("daily",[DAY],None))
        retry["fields:daily"] = retry["daily_basic"]
        self.assertIsNone(h.next_task([DAY],records,completed,retry,NOW))

    def test_weekend_catchup_obeys_pressure_and_leaves_interval_for_priority_jobs(self):
        weekend = NOW.replace(day=13, hour=14, minute=25, second=8)
        status = {"expected_sessions": 728, "coverage": {"float_market_cap": 726, "trading_amount": 411}}
        h.publish(self.cache / "history/status.json", status)
        self.assertFalse(h.weekend_backlog(NOW, status))
        self.assertTrue(h.weekend_backlog(weekend, status))
        self.assertFalse(h.weekend_backlog(weekend, {**status, "expected_sessions": 416}))
        for minute, second in ((10,18), (11,18), (23,28), (26,50)):
            with self.assertRaisesRegex(_Failure, "scheduled_priority_job"):
                h.check_history_slot(weekend.replace(minute=minute, second=second), accelerated=True)
        with self.assertRaisesRegex(_Failure, "missed_history_slot"):
            h.check_history_slot(weekend.replace(second=18))
        client = h.HistoryClient(self.cache, self.gate, self.root / "ledger", weekend)
        def hit(when):
            with patch.object(h, "shanghai_now", return_value=when), patch("pipeline.data_service.time.time", return_value=when.timestamp()):
                event = client.reserve("daily", {"primary": True})
            data = h.read_packet(self.gate)
            data["usage"]["recent"][-1]["outcome"] = "ok"
            h.publish(self.gate, data)
            return event
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(self.gate)}), patch.object(sys, "argv", ["market_fundamentals_history.py"]):
            for second in (9,18,28,40,50):
                self.assertTrue(hit(weekend.replace(second=second)))
            with self.assertRaisesRegex(_Failure, "history_minute_budget"):
                hit(weekend + timedelta(minutes=1))
            data = h.read_packet(self.gate)
            data["usage"]["recent"][-1]["outcome"] = "provider_429"
            h.publish(self.gate, data)
            with self.assertRaisesRegex(_Failure, "history_minute_budget"):
                hit(weekend + timedelta(minutes=1,seconds=10))

    def test_priority_ledger_and_primary_cooldown_yield_without_starting(self):
        ledger = self.root / "ledger.sqlite"
        with closing(sqlite3.connect(ledger)) as db:
            db.execute("CREATE TABLE recovery_gaps(kind, missing_since, last_seen, resolved_at)")
            db.execute("INSERT INTO recovery_gaps VALUES('quote', ?, ?, NULL)",
                       (NOW.timestamp() - 1800, NOW.timestamp()))
            db.commit()
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(self.gate)}), patch.object(h, "shanghai_now", return_value=NOW):
            client = h.HistoryClient(self.cache, self.gate, ledger, NOW)
            with self.assertRaisesRegex(_Failure, "urgent_quote_gap"):
                client.reserve("daily", {"primary": True})
            self.assertFalse(self.gate.exists())
            self.assertTrue(h.urgent_gaps(ledger, NOW))
            self.assertFalse(h.urgent_gaps(ledger, NOW + timedelta(minutes=11)))
            with closing(sqlite3.connect(ledger)) as db:
                db.execute("UPDATE recovery_gaps SET resolved_at=1")
                db.commit()
            h.publish(self.gate, {"primary_until": NOW.timestamp() + 60, "primary_code": "upstream_cooldown"})
            with patch("pipeline.data_service.time.time", return_value=NOW.timestamp()), self.assertRaisesRegex(_Failure, "upstream_cooldown"):
                client.reserve("daily", {"primary": True})
            self.assertFalse(h.read_packet(self.gate).get("request_window"))

    def test_ledger_unavailable_differs_from_real_gap_or_expired_slot(self):
        ledger = self.root / "broken.sqlite3"
        ledger.write_text("invalid SQLite header")
        with self.assertRaisesRegex(_Failure, "priority_ledger_unavailable"):
            h.urgent_gaps(ledger, NOW)
        client = h.HistoryClient(self.cache, self.gate, ledger, NOW)
        for when, reason in ((NOW.replace(second=45), "missed_history_slot"),
                             (NOW.replace(hour=10), "protected_market_session"),
                             (NOW.replace(minute=17), "scheduled_priority_job")):
            with patch.object(h, "shanghai_now", return_value=when), self.assertRaisesRegex(_Failure, reason):
                client.reserve("margin", {"primary": True})
            self.assertEqual(client.admission_at, when.isoformat(timespec="milliseconds"))

    def test_second_slot_uses_actual_gate_reservation_with_rolling_minute_budget(self):
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(self.gate)}), patch.object(sys, "argv", ["market_fundamentals_history.py"]):
            client = h.HistoryClient(self.cache, self.gate, self.root / "ledger", NOW)
            early = NOW.replace(second=8)
            gate = lambda when: patch("pipeline.data_service.time.time", return_value=when.timestamp())
            with patch.object(h, "shanghai_now", return_value=early), gate(early):
                first = client.reserve("margin", {"primary": True})
            # Simulate a restarted worker without its local receipt. The durable gate still wins.
            (self.cache / "history/last-reservation.json").unlink()
            with patch.object(h, "shanghai_now", return_value=NOW), gate(NOW), self.assertRaisesRegex(_Failure, "history_minute_budget"):
                client.reserve("daily", {"primary": True})
            later = early + timedelta(minutes=1)
            with patch.object(h, "shanghai_now", return_value=later), gate(later):
                self.assertGreater(client.reserve("daily", {"primary": True}), first)
            self.assertEqual(len(h.read_packet(self.gate)["request_window"]), 1)

    def test_native_client_admission_releases_regular_locks_and_validates_real_columns(self):
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(self.gate)}), patch.object(h, "shanghai_now", return_value=NOW):
            client = h.HistoryClient(self.cache, self.gate, self.root / "ledger", NOW)
            fields = ["rzye", "trade_date", "exchange_id"]
            observed = client.decode_rows({"code": 0, "data": {"fields": fields, "items": [[12, "20261201", "SSE"]]}},
                                          "margin", primary=True)
            self.assertEqual(observed[0], {"rzye": 12, "trade_date": "20261201", "exchange_id": "SSE"})
            with self.assertRaisesRegex(_Failure, "invalid_payload"):
                client.decode_rows({"code": 0, "data": {"fields": ["wrong"], "items": [[]]}}, "margin", primary=True)
            with h.idle_lock(self.gate.with_suffix(".lock")), self.assertRaisesRegex(_Failure, "source_queue_busy"):
                client.reserve("margin", {"primary": True})
            with patch("pipeline.data_service.time.time", return_value=NOW.timestamp()):
                self.assertIsInstance(client.reserve("margin", {"primary": True}), int)
            for path in (self.cache / "collector.lock", self.gate.with_suffix(".lock")):
                with h.idle_lock(path):
                    pass
            with self.assertRaisesRegex(_Failure, "history_minute_budget"):
                client.reserve("margin", {"primary": True})
