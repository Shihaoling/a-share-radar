from datetime import date, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"))

from global_indices import completed_bars, merge
from global_intraday import due, merge_series, session, sina_series, tencent_series, with_previous_close


class GlobalIndexTests(unittest.TestCase):
    def test_repeated_final_tick_skips_publication_but_price_corrections_do_not(self):
        import global_intraday as intraday
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        stamp = "2026-12-28T16:00:00-05:00"
        now = datetime.fromisoformat("2026-12-29T05:03:00+08:00")
        tick = dict(date="2026-12-28", provider="sina", points=[[stamp,5200]])
        saved = dict(global_intraday={"SPX":tick}, daily_revision="published")
        with TemporaryDirectory() as root, patch.object(intraday,"OUTPUT",Path(root)/"daily.json"), \
             patch.object(intraday,"read_daily",return_value=saved), \
             patch.object(intraday,"read_series",side_effect=lambda k,t: tick if k=="SPX" else None) as data, \
             patch.object(intraday,"publish_daily") as publish:
            intraday.run(now)
            publish.assert_not_called()
            saved.pop("daily_revision")
            intraday.run(now)
            publish.assert_called_once()
            saved["daily_revision"]="published"
            publish.reset_mock()
            corrected = dict(tick,points=[[stamp,5201]])
            data.side_effect = lambda k,t: corrected if k=="SPX" else None
            intraday.run(now)
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[1]["global_intraday"]["SPX"],corrected)
            self.assertEqual(saved["global_intraday"]["SPX"]["points"],[[stamp,5200]])

    def test_minutes_can_share_but_never_replace_an_unrelated_archive(self):
        import json
        from tempfile import TemporaryDirectory
        from market_daily import publish_daily
        from request_usage import index_market
        with TemporaryDirectory() as root:
            file = Path(root)/"daily.json"
            def publish_and_read(daily):
                publish_daily(file, daily)
                saved = json.loads(file.read_bytes())
                self.assertEqual(index_market(saved)["daily_revision"], saved["daily_revision"])
                return saved

            snapshot = publish_and_read(dict(schema_version=1, source="sxdata_daily", trade_date="2026-12-28",
                bars={"sh000001":{"2026-12-28":dict(date="2026-12-28", close=3414.15)}}, stocks={}))
            minute = publish_and_read(dict(snapshot, global_intraday={"SPX":{"points":[["2026-12-28T13:36:00-05:00",5317]]}}))
            self.assertEqual(snapshot["daily_revision"], minute["daily_revision"])
            for change in [dict(stocks={"000001.SZ":dict(close=12)}), dict(trade_date="2026-12-29"),
                           dict(global_indices={"SPX":{"history":[dict(date="2026-12-28", close=5317)]}})]:
                fresh = publish_and_read(dict(minute, **change))
                self.assertNotEqual(minute["daily_revision"], fresh["daily_revision"])

    def test_same_close_with_partial_daily_receipt_preserves_official_move_only_until_corrected(self):
        from global_indices import needs_refresh
        now = datetime.fromisoformat("2026-12-19T10:00:00+08:00")
        row = {"ts_code":"SPX", "trade_date":"20261218", "close":5050.1}
        full = dict(row, pct_chg=1.002)
        def update(saved, *rows):
            return merge(saved, {"SPX":completed_bars(rows, "SPX", now)})
        good = update({}, full)
        self.assertFalse(needs_refresh("SPX", now, good["SPX"]))
        self.assertEqual(update(good, row), good)
        self.assertEqual(update({}, full, row), good)
        self.assertEqual(update({}, row, full), good)
        corrected = update(good, dict(row, close=4950))
        self.assertIsNone(corrected["SPX"]["history"][-1]["change_pct"])
        self.assertTrue(needs_refresh("SPX", now, corrected["SPX"]))
        final = update(corrected, dict(row, close=4950, pct_chg=-1))
        self.assertEqual(final["SPX"]["history"][-1]["change_pct"], -1)
        self.assertFalse(needs_refresh("SPX", now, final["SPX"]))

    def test_ambiguous_duplicate_global_closes_are_isolated_by_day_and_recover(self):
        now = datetime.fromisoformat("2026-12-19T10:00:00+08:00")
        first = {"ts_code":"HSI", "trade_date":"20261217", "close":20000, "pre_close":20010}
        row = dict(first, trade_date="20261218", close=20100, pre_close=20000, pct_chg=.5)
        for other in (dict(row, close=19900), dict(row, pre_close=21400), dict(row, pct_chg=-.5)):
            for batch in ([row, first, other, row], [other, first, row]):
                self.assertEqual(list(completed_bars(batch, "HSI", now)), ["2026-12-17"])
        clean = completed_bars([first, row, dict(row, pct_chg=None)], "HSI", now)
        self.assertEqual(clean["2026-12-18"]["change_pct"], .5)

    def test_sina_explicit_date_change_cannot_create_a_false_end_tick(self):
        from global_indices import reference_at_close
        now = datetime.fromisoformat("2026-12-19T10:00:00+08:00")
        opening = {"date":"2026-12-18", "m":"09:30:00", "price":5020, "prevclose":5000}
        latest = {"m":"15:59:00", "price":5050}
        rows = [opening, latest, dict(opening, date="20261217"), {"m":"16:00:00", "price":4950}]
        def read(batch):
            return sina_series({"result":{"status":{"code":0}, "data":[batch]}}, "US", now)
        saved = read(rows)
        self.assertEqual(saved["points"][-1], ["2026-12-18T15:59:00-05:00", 5050])
        self.assertIsNone(reference_at_close({"global_intraday":{"SPX":saved}}, "SPX", now))
        clean = read([opening, latest, {"date":"20261218", "m":"16:00:00", "price":5050}])
        repaired = merge_series(saved, clean)
        tick = reference_at_close({"global_intraday":{"SPX":repaired}}, "SPX", now)
        self.assertEqual(tick["change_pct"], 1)

    def test_only_conflicting_exact_timestamps_in_one_global_feed_are_ignored(self):
        now = datetime.fromisoformat("2026-12-19T10:00:00+08:00")
        opening = {"date":"2026-12-18", "m":"09:30:05", "price":5020.1}
        second = {"m":"09:30:47", "price":5020.15}
        close = {"m":"16:00:00", "price":5050}
        def read(rows):
            return sina_series({"result":{"status":{"code":0}, "data":[rows]}}, "US", now)
        good = read([opening, second, close])
        conflict = read([opening, second, close, dict(close, price=4950), dict(close, price=4950)])
        self.assertEqual([p[1] for p in conflict["points"]], [5020.1, 5020.15])
        self.assertEqual(merge_series(good, conflict), good)
        self.assertEqual(merge_series(conflict, good), good)

    def test_us_daily_bar_becomes_usable_after_the_local_close(self):
        rows = [
            {"ts_code": "SPX", "trade_date": "20261120", "close": 4020, "pre_close": 4000},
            {"ts_code": "SPX", "trade_date": "20261121", "close": 5010},
            {"ts_code": "DJI", "trade_date": "20261120", "close": 9000},
        ]
        before = datetime.fromisoformat("2026-11-21T04:59:00+08:00")
        after = datetime.fromisoformat("2026-11-21T05:01:00+08:00")
        self.assertFalse(completed_bars(rows, "SPX", before))
        bars = completed_bars(rows, "SPX", after)
        self.assertEqual(list(bars), ["2026-11-20"])
        self.assertAlmostEqual(bars["2026-11-20"]["change_pct"], .5)

    def test_partial_fetch_preserves_other_markets_and_existing_sessions(self):
        saved = {
            "SPX": {"history": [{"date":"2026-11-19","close":4000}]},
            "HSI": {"history": [{"date":"2026-11-20","close":22100}]},
        }
        result = merge(saved, {"SPX":{"2026-11-20":{"date":"2026-11-20","close":4010}}})
        self.assertEqual(result["HSI"], saved["HSI"])
        self.assertEqual([row["close"] for row in result["SPX"]["history"]], [4000, 4010])
        self.assertEqual(result["SPX"]["market"], "US")

    def test_global_sessions_follow_local_hours_and_known_early_closures(self):
        check = lambda market, stamp: due(market, datetime.fromisoformat(stamp))
        self.assertFalse(check("US", "2026-11-20T22:29:00+08:00"))
        self.assertTrue(check("US", "2026-11-20T22:31:00+08:00"))
        self.assertTrue(check("US", "2026-07-08T21:31:00+08:00"))
        self.assertFalse(check("US", "2026-11-26T22:45:00+08:00"))
        self.assertFalse(check("HK", "2026-11-20T12:30:00+08:00"))
        self.assertEqual(session("US", date(2026, 11, 27))[-1][-1].hour, 13)
        self.assertEqual(session("HK", date(2026, 12, 24))[-1][-1].hour, 12)

    def test_missing_previous_close_uses_only_the_previous_local_session(self):
        entry = {"date": "2026-10-20", "provider": "tencent"}
        friday = {"date": "2026-10-16", "close": 22000, "complete": True}
        older = {"date": "2026-10-15", "close": 22100, "complete": True}
        self.assertEqual(with_previous_close(entry, "HK", [older, friday])["previous_close"], 22000)
        self.assertEqual(with_previous_close(entry, "HK", [older]), entry)
        self.assertEqual(with_previous_close({**entry, "previous_close": 21900}, "HK", [friday])["previous_close"], 21900)

    def test_late_official_close_repairs_existing_intraday_without_another_tick(self):
        import json
        import os
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import market_daily
        target = "2026-10-20"  # Monday was a Hong Kong holiday.
        prior = "2026-10-16"
        entry = {"date":target, "provider":"tencent", "points":[[target+"T16:10:00+08:00",22200]]}
        intraday = {"HSI":entry, "HKTECH":dict(entry, previous_close=21900), "HKAH":entry}
        bar = {"date":prior, "close":22000, "complete":True, "change_pct":.6}
        updates = {"HSI":{prior:bar}, "HKTECH":{prior:bar},
                   "HKAH":{"2026-10-15":dict(bar,date="2026-10-15")}}
        now = datetime.fromisoformat("2026-10-20T18:15:00+08:00")
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY":root}), \
             patch.object(market_daily, "OUTPUT", Path(root)/"daily.json"), \
             patch.object(market_daily, "shanghai_now", return_value=now), \
             patch.object(market_daily.global_indices, "collect", side_effect=[updates,{},{}]):
            (Path(root)/"primary-data-token").write_text("ac"*28)
            market_daily.publish(market_daily.OUTPUT, {"global_intraday":intraday})
            market_daily.refresh_global()
            packet = market_daily.read_daily()
            saved = packet["global_intraday"]
            self.assertEqual(saved["HSI"],dict(entry,previous_close=22000))
            self.assertEqual(saved["HKTECH"]["previous_close"],21900)
            self.assertNotIn("previous_close",saved["HKAH"])
            # Existing official receipts can fix an older file even if the
            # gap-only probe has no new network work. No-op checks do not publish.
            saved["HSI"].pop("previous_close")
            market_daily.publish(market_daily.OUTPUT,packet)
            market_daily.refresh_global()
            self.assertEqual(market_daily.read_daily()["global_intraday"]["HSI"]["previous_close"],22000)
            with patch.object(market_daily,"publish") as write:
                market_daily.refresh_global()
            write.assert_not_called()

    def test_timestamped_series_keeps_trading_date_while_ignoring_out_of_session_ticks(self):
        now = datetime.fromisoformat("2026-11-22T12:00:00+08:00")
        packet = {"code":0,"data":{"hkHSI":{"data":{"date":"20261120","data":[
            "0920 100","0930 110","1200 115","1230 117","1300 123","1608 125","1831 129",
        ]}}}}
        hk = tencent_series(packet, "hkHSI", now)
        self.assertEqual(hk["date"], "2026-11-20")
        self.assertEqual([row[1] for row in hk["points"]], [110,115,123,125])
        self.assertEqual(hk["points"][-1][0], "2026-11-20T16:08:00+08:00")

        response = {"result":{"status":{"code":0},"data":[[
            {"date":"2026-11-20","m":"09:30:00","price":"4010","prevclose":"3990"},
            {"m":"15:59:00","price":"4050"},{"m":"16:00:00","price":"4060"},{"m":"16:02:00","price":"4070"},
        ]]}}
        us = sina_series(response, "US", now)
        self.assertEqual(us["date"], "2026-11-20")
        self.assertEqual(us["points"][-1], ["2026-11-20T16:00:00-05:00", 4060])
        self.assertEqual(merge_series(us, {**us, "date":"2026-11-19"}), us)
        during = datetime.fromisoformat("2026-11-20T23:00:00+08:00")
        opening = sina_series(response, "US", during)
        self.assertEqual(opening["points"], [["2026-11-20T09:30:00-05:00",4010]])
        self.assertEqual(opening["previous_close"], 3990)

    def test_hk_auction_early_close_and_holidays_are_shared(self):
        from global_indices import last_completed
        self.assertFalse(session("HK", date(2027,2,8)))
        self.assertFalse(session("HK", date(2027,12,27)))
        self.assertEqual(session("HK", date(2027,2,5))[-1][-1].hour,12)
        hk = [{"ts_code":"HSI","trade_date":"20261224","close":21400,"pre_close":21100}]
        self.assertFalse(completed_bars(hk,"HSI",datetime.fromisoformat("2026-12-24T12:09:59+08:00")))
        self.assertIn("2026-12-24",completed_bars(hk,"HSI",datetime.fromisoformat("2026-12-24T12:10:00+08:00")))
        self.assertEqual(last_completed("HK",datetime.fromisoformat("2027-02-10T16:05:00+08:00")).date(),date(2027,2,5))
        self.assertEqual(last_completed("US",datetime.fromisoformat("2026-11-28T01:59:00+08:00")).date(),date(2026,11,25))
        self.assertEqual(last_completed("US",datetime.fromisoformat("2026-11-28T02:00:00+08:00")).date(),date(2026,11,27))
        self.assertFalse(completed_bars([{"ts_code":"SPX","trade_date":"20261126","close":4123}],
                                      "SPX",datetime.fromisoformat("2026-11-28T02:01:00+08:00")))

    def test_preopen_pass_requests_only_missing_us_daily_closes(self):
        from global_indices import INDICES, collect, last_completed
        timer = Path(__file__).resolve().parents[1]/"deploy/tencent-preview/ashare-global-indices.timer"
        self.assertIn("OnCalendar=Mon..Fri *-*-* 09:03:27 Asia/Shanghai", timer.read_text().splitlines())
        for day in ("2026-12-29", "2026-12-25", "2026-07-07", "2026-12-28"):
            now = datetime.fromisoformat(day+"T09:03:27+08:00")
            saved = {code:{"history":[{"date":last_completed(mkt,now).date().isoformat(),
                     "complete":True,"close":3000,"change_pct":0}]} for code,(_,mkt) in INDICES.items()}
            calls=[]
            def request(api,params):
                self.assertEqual(api,"index_global")
                calls.append((params["ts_code"],params["end_date"]))
                return []
            collect(now,request,saved,scheduled=True)
            self.assertFalse(calls)
            stamp = saved["IXIC"]["history"][0]
            stamp["complete"]=False
            collect(now,request,saved,scheduled=True)
            self.assertEqual(calls,[("IXIC",stamp["date"].replace("-",""))])

    def test_only_missing_quotes_at_weekend_and_primary_reconciliation_after_close(self):
        from global_indices import INDICES, collect
        now = datetime.fromisoformat("2026-12-12T22:12:00+08:00")
        saved = {k:{"history":[{"date":"2026-12-11","complete":True,"close":3000,"change_pct":0}]} for k in INDICES}
        called=[]
        def request(kind,params):
            self.assertEqual(kind,"index_global")
            code=params["ts_code"]
            self.assertEqual(params["end_date"],"20261211")
            called.append(code)
            return [{"ts_code":code,"trade_date":"20261211","close":3102,"pre_close":3000}]
        self.assertFalse(collect(now,request,saved,scheduled=True))
        self.assertFalse(called)
        saved["DJI"]["history"][0].update(date="2026-12-10")
        saved["SPX"]["history"][0].update(change_pct=None)
        update=collect(now,request,saved,scheduled=True)
        self.assertCountEqual(called,["SPX","DJI"])
        self.assertEqual(update["DJI"]["2026-12-11"]["close"],3102)
        called.clear()
        collect(datetime.fromisoformat("2026-12-12T07:15:01+08:00"),request,merge(saved,update),scheduled=True)
        self.assertCountEqual(called,["SPX","DJI","IXIC"])

    def test_compass_does_not_confuse_last_tick_and_published_daily(self):
        from market_compass import global_closes
        at=datetime.fromisoformat("2026-12-12T18:00:00+08:00")
        rows=[{"date":"2026-12-10","complete":True,"change_pct":1.1,"close":3000}]
        intraday={"date":"2026-12-11","provider":"sina","previous_close":3000,
                  "points":[["2026-12-11T15:59:00-05:00",3030]]}
        data={"global_indices":{"SPX":{"history":rows}},"global_intraday":{"SPX":intraday}}
        self.assertEqual(global_closes(data,at)["date"],"2026-12-10")
        intraday["points"][0][0]="2026-12-11T16:00:00-05:00"
        ref=global_closes(data,at)
        self.assertIn("盘末分时参考",ref["text"])
        self.assertEqual(ref["date"],"2026-12-11")
        self.assertEqual(ref["closes"][0]["change_pct"],1.0)
        self.assertEqual(len(rows),1)
        intraday["previous_close"]=2990
        self.assertEqual(global_closes(data,at)["date"],"2026-12-10")
        intraday["previous_close"]=3000
        rows.append({"date":"2026-12-11","complete":True,"change_pct":.97,"close":3029.1})
        result=global_closes(data,at)
        self.assertNotIn("分时",result["text"])
        self.assertEqual(result["closes"][0]["change_pct"],.97)
