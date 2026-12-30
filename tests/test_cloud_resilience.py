"""Offline regressions for the cloud workers that share upstream inputs."""
from contextlib import closing, nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pipeline import minimax_news
from pipeline import data_service

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"), *sys.path]):
    import market_daily
    import cloud_models


class CloudResilienceTests(unittest.TestCase):
    def test_five_second_pacing_applies_only_between_two_live_quote_requests(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {
            "RADAR_SERVICE_GATE_FILE": str(Path(root) / "gate.json")
        }), patch.object(data_service.time, "time", return_value=100):
            data_service.sent("rt_idx_k")
            self.assertEqual(data_service.gate_state("rt_k", 5)[1], 5)
            self.assertEqual(data_service.gate_state("news", 5)[1], 6)
            self.assertEqual(data_service.gate_state("rt_k")[1], 6)
            data_service.sent("news")
            self.assertEqual(data_service.gate_state("rt_idx_k", 5)[1], 6)
            data_service.failed("news", 120, host=True)
            self.assertEqual(data_service.gate_state("rt_idx_k", 5)[0], 120)

    def test_minimax_quota_is_shared_until_retry_after(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {
            "RADAR_MINIMAX_COOLDOWN_DB": str(Path(root) / "new/guard.sqlite3")
        }), patch.object(minimax_news, "_infer_article") as upstream, patch.object(minimax_news.time, "time") as now:
            now.return_value = 1000
            upstream.side_effect = minimax_news.ModelFailure("http_429_plan_or_quota", 900)
            with self.assertRaisesRegex(minimax_news.ModelFailure, "http_429"):
                minimax_news.infer_article({}, {}, "fixture")
            now.return_value = 1005
            with self.assertRaisesRegex(minimax_news.ModelFailure, "shared_model_cooldown") as blocked:
                minimax_news.infer_article({}, {}, "fixture")
            self.assertEqual(blocked.exception.retry, 895)
            self.assertEqual(upstream.call_count, 1)
            now.return_value = 1900
            upstream.side_effect = None
            upstream.return_value = {"ready": True}
            self.assertEqual(minimax_news.infer_article({}, {}, "fixture"), {"ready": True})

    def test_daily_partial_stock_batch_gets_one_bounded_followup(self):
        now = datetime.fromisoformat("2026-11-18T20:00:00+08:00")
        codes = ["000001.SZ", "000002.SZ"]
        def row(code):
            return dict(ts_code=code, trade_date="20261118", close=10, total_mv=100, pe_ttm=5, pb=2)
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": root}):
            base = Path(root)
            (base / "primary-data-token").write_text("ac"*28)
            source = base / "view.json"
            source.write_text(json.dumps({"market": [], "sectors": [{"id":"example", "stocks":[{"ts_code":c} for c in codes]}]}))
            client = Mock()
            client.request.side_effect = [[row(codes[0])], [row(codes[1])]]
            with patch.object(market_daily, "SOURCE", source), patch.object(market_daily, "OUTPUT", base/"daily.json"), \
                 patch.object(market_daily, "shanghai_now", return_value=now), \
                 patch.object(market_daily, "relay_client", return_value=nullcontext(client)):
                for _ in range(3):
                    market_daily.refresh()
                self.assertEqual(set(market_daily.read_daily()["stocks"]), set(codes))
                self.assertEqual(client.request.call_count, 2)

    def test_older_partial_cap_overlay_preserves_newer_quote_and_history(self):
        entity = {"id":"m", "market_cap_date":"2026-11-17", "market_cap":20,
                  "market_cap_history":[{"date":"2026-11-17","value":20}]}
        market_daily.merge_daily({"market":[entity]}, {"bars":{}, "stocks":{}, "market_caps":{"m":{"2026-11-16":10}}})
        self.assertEqual(entity["market_cap"], 20)
        self.assertEqual(len(entity["market_cap_history"]), 2)

    def test_daily_wait_commits_previous_bars_and_next_wake_skips_complete(self):
        now=datetime.fromisoformat("2026-12-18T15:41:00+08:00")
        client=Mock(route="primary")
        reads=[]
        def read(api,q):
            if api!="index_daily":
                return []
            reads.append(q["ts_code"])
            return [dict(ts_code=q["ts_code"],trade_date="20261218",open=100,high=103,
                         low=99,close=102,pre_close=100,change=2,pct_chg=2,vol=120,amount=960)]
        client.request.side_effect=read
        with TemporaryDirectory() as raw:
            root=Path(raw)
            (root/"view.json").write_text(json.dumps({"market":[{"id":"sh000001"},{"id":"sz399006"}],"sectors":[]}))
            with patch.object(market_daily,"OUTPUT",root/"output.json"), \
                 patch.object(market_daily,"SOURCE",root/"view.json"), \
                 patch.object(market_daily,"STOCK_CAPS",root/"caps.json"), \
                 patch.object(market_daily,"primary_token",return_value="fixture"), \
                 patch.object(market_daily,"shanghai_now",return_value=now), \
                 patch.object(market_daily,"relay_client",return_value=nullcontext(client)):
                with patch.object(market_daily,"monotonic",side_effect=[0,1,2,3,220]):
                    market_daily.refresh()
                self.assertEqual(reads,["000001.SH"])
                self.assertTrue(market_daily.full_bar(market_daily.read_daily()["bars"]["sh000001"]["2026-12-18"]))
                market_daily.refresh()
                self.assertEqual(reads,["000001.SH","399006.SZ"])
                self.assertTrue(market_daily.full_bar(market_daily.read_daily()["bars"]["sz399006"]["2026-12-18"]))

    def test_sz_backup_close_does_not_promote_exchange_wide_amount(self):
        now = datetime.fromisoformat("2026-12-18T15:41:00+08:00")
        source = {"market":[{"id":"sz399001"},{"id":"sz399006"},{"id":"sh000001"}],"sectors":[]}
        client = Mock()
        def request(api, query):
            if api != "index_daily":
                return []
            return [dict(ts_code=query["ts_code"],trade_date="20261218",open=100,high=103,
                         low=99,close=102,pre_close=100,change=2,pct_chg=2,
                         vol=120,amount=2400 if client.route=="backup" else 960)]
        client.request.side_effect = request
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": root}):
            base = Path(root)
            (base/"primary-data-token").write_text("ac"*28)
            (base/"view.json").write_text(json.dumps(source))
            with patch.object(market_daily, "SOURCE", base/"view.json"), \
                 patch.object(market_daily, "OUTPUT", base/"daily-market.json"), \
                 patch.object(market_daily, "STOCK_CAPS", base/"caps.json"), \
                 patch.object(market_daily, "shanghai_now", return_value=now), \
                 patch.object(market_daily, "relay_client", return_value=nullcontext(client)):
                def latest(code):
                    return market_daily.read_daily()["bars"][code]["2026-12-18"]
                client.route = "backup"
                market_daily.refresh()
                for code in ("sz399001","sz399006"):
                    row=latest(code)
                    self.assertEqual(row["close"],102)
                    self.assertFalse(market_daily.full_bar(row))
                    self.assertNotIn("amount",row)
                    self.assertNotIn("volume",row)
                self.assertTrue(market_daily.full_bar(latest("sh000001")))
                client.route = "primary"
                market_daily.refresh()
                for code in ("sz399001","sz399006"):
                    self.assertTrue(market_daily.full_bar(latest(code)))
                    self.assertEqual(latest(code)["amount"],960)
                    self.assertEqual(latest(code)["upstream_provider"],"primary")
                self.assertEqual(latest("sh000001")["amount"],2400)

    def test_recovery_price_does_not_block_complete_official_volume_or_sector_valuation(self):
        from market_gap_recovery import publish_closes
        from valuation_liquidity import read_latest
        day = "2026-12-18"
        now = datetime.fromisoformat(day+"T19:21:00+08:00")
        source = {"market":[{"id":"sh000001"}], "sectors":[{"id":"801780.SI","taxonomy":"SW2021"}]}
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": root}):
            base = Path(root)
            (base/"primary-data-token").write_text("ac"*28)
            (base/"view.json").write_text(json.dumps(source))
            out = base/"quote-output"
            out.mkdir()
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE TABLE bars (kind,code,day,close,pre_close,pct_chg,source)")
                db.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?)", [
                    ("index","000001.SH",day,102,100,2,"index_daily"),
                    ("sector","801780.SI",day,102,100,2,"sw_daily")])
                publish_closes(db,base,source,day,now.replace(minute=5))
            shared = dict(trade_date="20261218",open=100,high=103,low=99,close=102,vol=120,amount=260)
            index = dict(shared,ts_code="000001.SH",pre_close=100,change=2,pct_chg=2)
            sw = dict(shared,ts_code="801780.SI",name="bank",pct_change=2,
                      total_mv=19000,float_mv=10000,pe=6.1,pb=.7)
            client = Mock()
            with patch.object(market_daily,"SOURCE",base/"view.json"), \
                 patch.object(market_daily,"OUTPUT",out/"daily-market.json"), \
                 patch.object(market_daily,"STOCK_CAPS",out/"caps.json"), \
                 patch.object(market_daily,"shanghai_now",return_value=now) as clock, \
                 patch.object(market_daily,"relay_client",return_value=nullcontext(client)):
                saved = market_daily.read_daily()["bars"]
                client.request.side_effect = lambda api,p: {
                    "index_daily":[dict(index, high=98)], "sw_daily":[sw,dict(sw, close=101)]
                }.get(api,[])
                market_daily.refresh()
                self.assertEqual(market_daily.read_daily()["bars"], saved)
                # A structurally valid bar with a conflicting price or percentage
                # cannot replace an earlier official receipt.
                client.request.side_effect = lambda api,p: {
                    "index_daily":[dict(index, close=101, change=1, pct_chg=1)],
                    "sw_daily":[dict(sw, pct_change=-2)]
                }.get(api,[])
                clock.return_value = now.replace(minute=51)
                market_daily.refresh()
                self.assertEqual(market_daily.read_daily()["bars"], saved)
                client.request.side_effect = lambda api,p: {"index_daily":[index],"sw_daily":[sw]}.get(api,[])
                clock.return_value = now.replace(hour=20)
                market_daily.refresh()
                repaired = market_daily.read_daily()["bars"]
                self.assertTrue(repaired["sh000001"][day]["complete"])
                self.assertEqual(repaired["801780.SI"][day]["vendor_pe"], 6.1)
                self.assertEqual(repaired["801780.SI"][day]["available_at"], now.replace(minute=5).isoformat())
                self.assertEqual(repaired["801780.SI"][day]["fetched_at"], clock.return_value.isoformat())
                latest = read_latest(base,out)
                self.assertEqual(latest["index"]["000001.SH"]["amount"]["value"], 260000)
                self.assertEqual(latest["sector"]["801780.SI"]["volume"]["value"], 1200000)
                clock.return_value = datetime.fromisoformat("2026-12-21T07:41:00+08:00")
                market_daily.refresh()
                calls = [call.args[0] for call in client.request.call_args_list]
                self.assertEqual((calls.count("index_daily"),calls.count("sw_daily")), (3,3))

    def test_preopen_recovers_previous_session_without_issuing_a_forecast(self):
        now = datetime.fromisoformat("2026-11-19T08:41:00+08:00")
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": root}):
            folder = Path(root)
            (folder/"primary-data-token").write_text("ac"*28)
            source = folder/"view.json"
            source.write_text(json.dumps({"market":[{"id":"sh000001"}], "sectors":[]}))
            client = Mock()
            bar = dict(ts_code="000001.SH",trade_date="20261118",open=10,high=11,low=9,close=10,
                       pre_close=10,change=0,pct_chg=0,vol=1,amount=10)
            client.request.side_effect = lambda api, params: [bar] if api=="index_daily" else []
            output = folder/"models.json"
            output.write_text(json.dumps({"daily_forecast":{"status":"archived"}}))
            with patch.object(market_daily,"SOURCE",source), patch.object(market_daily,"OUTPUT",folder/"daily.json"), \
                 patch.object(market_daily,"shanghai_now",return_value=now), \
                 patch.object(market_daily,"relay_client",return_value=nullcontext(client)), \
                 patch.object(market_daily,"STOCK_CAPS",folder/"caps.json"), \
                 patch.object(cloud_models,"STATE",folder), patch.object(cloud_models,"shanghai_now",return_value=now):
                market_daily.refresh()
                recovered = market_daily.read_daily()["bars"]["sh000001"]["2026-11-18"]
                self.assertEqual(recovered["fetched_at"], now.isoformat())
                self.assertEqual(client.request.call_args_list[0].args[1]["end_date"], "20261118")
                cloud_models.main()
                self.assertEqual(json.loads(output.read_text())["daily_forecast"]["status"],"archived")
                with closing(sqlite3.connect(folder/"model/inputs.sqlite3")) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM factors").fetchone()[0],0)

    def test_mainland_requests_leave_publication_lock_available_and_keep_concurrent_writes(self):
        import fcntl
        import runpy
        import relay_common
        import relay_quotes
        import pipeline.calendar
        now = datetime.fromisoformat("2026-12-18T15:41:00+08:00")
        day = now.date().isoformat()
        with TemporaryDirectory() as root, patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": root}):
            base = Path(root)
            (base/"primary-data-token").write_text("ac"*28)
            source = base/"view.json"
            source.write_text(json.dumps({"market":[{"id":"sh000001"}], "sectors":[]}))
            out = base/"quote-output/daily-market.json"
            out.parent.mkdir()
            index = dict(ts_code="000001.SH",trade_date="20261218",open=100,high=103,low=99,
                         close=102,pre_close=100,change=2,pct_chg=2,vol=120,amount=260)
            tick = {"HSI":{"date":day,"points":[[day+"T15:41:30+08:00",20400]]}}
            other = {"date":day,"close":105}
            def send(api, params):
                if api != "index_daily":
                    return []
                with out.with_suffix(".lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
                    relay_quotes.publish(out, {"trade_date":day,"bars":{"801780.SI":{day:other}},
                        "stocks":{}, "global_intraday":tick, "global_indices":{"HSI":{"history":[]}}})
                with out.with_suffix(".collector.lock").open("a") as other_worker:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(other_worker,fcntl.LOCK_EX|fcntl.LOCK_NB)
                return [index]
            client = Mock()
            client.request.side_effect = send
            script = market_daily.__file__
            with patch.object(relay_common,"STATE",base), patch.object(relay_quotes,"SOURCE",source), \
                 patch.object(relay_common,"relay_client",return_value=nullcontext(client)), \
                 patch.object(pipeline.calendar,"shanghai_now",return_value=now), patch.object(sys,"argv",[script]):
                runpy.run_path(script,run_name="__main__")
            result = json.loads(out.read_text())
            self.assertEqual(result["global_intraday"], tick)
            self.assertIn("HSI", result["global_indices"])
            self.assertEqual(result["bars"]["801780.SI"][day], other)
            self.assertTrue(result["bars"]["sh000001"][day]["complete"])
            # An old job cannot roll a later successful publication back.
            newer = dict(result, trade_date="2026-12-21")
            newer["bars"]["sh000001"]["2026-12-21"] = {"date":"2026-12-21","close":106}
            relay_quotes.publish(out, newer)
            before = out.read_bytes()
            client.reset_mock()
            with patch.object(market_daily,"SOURCE",source), patch.object(market_daily,"OUTPUT",out), \
                 patch.object(market_daily,"STOCK_CAPS",out.parent/"caps.json"), \
                 patch.object(market_daily,"shanghai_now",return_value=now), \
                 patch.object(market_daily,"relay_client",return_value=nullcontext(client)):
                market_daily.refresh()
            self.assertEqual(out.read_bytes(), before)
            client.request.assert_not_called()

    def test_model_factors_only_use_dated_current_nonrumor_articles(self):
        now = datetime.fromisoformat("2026-11-18T14:00:00+08:00")
        article = {"llm_analysis":{"status":"ready","sector_impacts":[{"sector_code":"example","direction":"positive"}]}}
        with TemporaryDirectory() as root, patch.object(cloud_models, "STATE", Path(root)):
            out = Path(root) / "news-output"
            out.mkdir()
            (out / "news.json").write_text(json.dumps({"trade_date":"2026-11-18", "model_revision":"r1",
                "articles":[article, {**article, "credibility":"rumor"}], "recent_articles":[article]}))
            self.assertEqual(cloud_models.latest_news_factors(now), ("r1", {"example":{"mean":1, "count":1}}))
