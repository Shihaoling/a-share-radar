"""Observed exchange minutes, immutable samples and latest-quote recovery."""
from contextlib import ExitStack, closing, nullcontext
from datetime import date, datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform == "win32":
    raise unittest.SkipTest("The Tencent worker uses POSIX file locking")

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"), *sys.path]):
    import relay_quotes as relay
    import minute_recovery


DAY = "2026-11-19"
INDEX = "sh000001"


def now(clock):
    return datetime.fromisoformat(f"{DAY}T{clock}+08:00")


def quote(clock, price, symbol=INDEX):
    return {"id": symbol, "quote_timestamp": now(clock).isoformat(), "price": price, "change_pct": 1.0}


class RelayRecoveryTests(unittest.TestCase):
    def test_last_close_revision_releases_lock_even_when_sample_already_exists(self):
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            path = Path(tmp)/"history.sqlite3"
            from contextlib import closing
            relay_db = stack.enter_context(closing(sqlite3.connect(path)))
            worker_db = stack.enter_context(closing(sqlite3.connect(path, timeout=.02)))
            relay_db.execute("PRAGMA journal_mode=WAL")
            relay_db.execute("""CREATE TABLE samples(id,minute,stamp,price,change_pct,
                                PRIMARY KEY(id,minute)) WITHOUT ROWID""")
            intraday = {**quote("15:00:00", 103, "801010.SI"), "quote_date":DAY, "estimate_phase":"intraday"}
            close = {**intraday, "price":104, "estimate_phase":"close"}
            saved = {}
            self.assertEqual(relay.store_estimates(relay_db, [intraday], saved), (True, True))
            self.assertEqual(relay.store_estimates(relay_db, [close], saved), (True, False))
            self.assertFalse(relay_db.in_transaction)
            with worker_db:
                worker_db.execute("BEGIN IMMEDIATE")
                self.assertEqual(worker_db.execute("SELECT price FROM samples").fetchall(), [(103,)])
            self.assertEqual(relay.store_estimates(relay_db, [intraday], saved), (False, False))
            self.assertEqual(saved["801010.SI"], close)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE samples(id TEXT, minute TEXT, source_stamp TEXT, price REAL, change_pct REAL,
                                 PRIMARY KEY(id,minute)) WITHOUT ROWID;
            CREATE TABLE retries(api TEXT,minute TEXT,due TEXT,error TEXT,status TEXT,PRIMARY KEY(api,minute))
                                 WITHOUT ROWID;
        """)

    def retry(self, api, clock, status="awaiting_retry"):
        self.db.execute("INSERT INTO retries VALUES (?,?, '', 'rate_limited', ?)", (api, f"{DAY}T{clock}", status))

    def statuses(self, api):
        return dict(self.db.execute("SELECT substr(minute,12),status FROM retries WHERE api=?", (api,)))

    def test_midnight_does_not_discard_real_samples_while_archiver_is_still_on_yesterday(self):
        previous=date(2026,11,18)
        self.db.execute("INSERT INTO samples VALUES (?,?,?,?,?)",
            (INDEX,"2026-11-18T09:30","2026-11-18T09:30:06+08:00",100,.5))
        with TemporaryDirectory() as folder:
            destination=Path(folder)/"today-intraday.json"
            for clock in ("00:00:00","00:00:25","09:15:30","09:29:59","09:30:00","11:32:00","15:01:00"):
                with self.subTest(clock=clock):
                    phase=relay.market_session(now(clock))["phase"]
                    name=relay.chart_session(DAY,previous,phase)
                    relay.publish_intraday(destination,self.db,name,[INDEX],overview_ids={INDEX})
                    current=json.loads(destination.read_bytes())
                    self.assertEqual(current,json.loads(destination.with_name("overview-index-intraday.json").read_bytes()))
                    if clock<"09:30:00":
                        self.assertEqual((current["trade_date"],len(current["series"][INDEX])),("2026-11-18",1))
                    else:
                        self.assertEqual((current["trade_date"],current["series"]),(DAY,{}))
            self.assertEqual(relay.chart_session("2026-11-21",date(2026,11,20),"closed"),"2026-11-20")

    def test_shenwan_estimates_use_previous_caps_and_verified_stock_closes(self):
        codes = ["600001.SH", "600002.SH", "600003.SH", "600004.SH"]
        previous = date(2026, 11, 18)
        sector = {"id": "801780.SI", "taxonomy": "SW2021", "stocks": [{"ts_code": c} for c in codes],
                  "daily_quote": {"quote_date": previous.isoformat(), "price": 100}}
        caps = dict(zip(codes, (40, 30, 20, 10)))
        stamp = DAY + "T14:57:03+08:00"
        live = {c: {"quote_date": DAY, "quote_timestamp": stamp, "change_pct": 1.0} for c in codes[:3]}
        with TemporaryDirectory() as folder, patch.object(relay, "previous_trading_day", return_value=previous):
            intraday, = relay.board_estimates([sector], live, DAY, caps)
            self.assertEqual((intraday["change_pct"], intraday["weight_coverage"], intraday["estimate_phase"]), (1, .9, "intraday"))
            close_path = Path(folder)/"close.json.gz"
            rows = [{"ts_code": c, "trade_date": DAY, "pct_chg": r} for c,r in zip(codes, (-2,-1,0,1))]
            rows.append({"ts_code": codes[0], "trade_date": previous.isoformat(), "pct_chg": 80})
            with gzip.open(close_path, "wt") as stream:
                json.dump({"trade_date": DAY, "complete": True, "rows": rows}, stream)
            closed, = relay.board_estimates([sector], relay.completed_stock_quotes(close_path, DAY), DAY, caps, phase="close")
            self.assertEqual((closed["change_pct"], closed["estimate_phase"]), (-1, "close"))
            self.assertEqual(closed["price"], 99)
            self.assertEqual(closed["quote_timestamp"], DAY+"T15:00:00+08:00")
            self.assertEqual(relay.completed_stock_quotes(close_path, previous.isoformat()), {})

    def test_late_index_quote_fills_chart_and_model_source_without_regressing_latest(self):
        self.retry("rt_idx_k", "10:00")
        self.retry("rt_idx_k", "10:01")
        latest = {INDEX: {"id": INDEX}}
        with self.db:
            self.assertTrue(relay.store_quotes(self.db, "rt_idx_k", [quote("10:02:16", 102)], latest, [INDEX]))
        self.assertEqual(self.statuses("rt_idx_k")["10:01"], "unrecoverable")
        with self.db:
            self.assertTrue(relay.store_quotes(self.db, "rt_idx_k", [quote("10:01:54", 101)], latest, [INDEX]))
            self.assertFalse(relay.store_quotes(self.db, "rt_idx_k", [quote("10:01:01", 99)], latest, [INDEX]))
        self.assertEqual(latest[INDEX], quote("10:02:16", 102))
        self.assertEqual(self.statuses("rt_idx_k"), {"10:00": "unrecoverable", "10:01": "recovered"})
        rows = self.db.execute("SELECT id,source_stamp,price FROM samples WHERE minute=?", (f"{DAY}T10:01",)).fetchall()
        self.assertEqual(rows, [(INDEX, now("10:01:54").isoformat(), 101)])
        with TemporaryDirectory() as folder:
            path = Path(folder)/"today-intraday.json"
            relay.publish_intraday(path, self.db, DAY, {INDEX}, overview_ids={INDEX})
            chart = json.loads(path.read_text())
            light = json.loads(path.with_name("overview-index-intraday.json").read_text())
            self.assertEqual(chart, light)
        self.assertEqual(chart["series"][INDEX], [[now("10:01:54").isoformat(), 101], [now("10:02:16").isoformat(), 102]])
        self.assertEqual(chart["last_sample"], now("10:02:16").isoformat())

    def test_overview_includes_same_day_backfills_without_changing_live_model_or_clock(self):
        self.db.executescript(minute_recovery.SCHEMA)
        observed = now("10:01:27").isoformat()
        bar = now("10:02:00").isoformat()
        with self.db:
            self.db.execute("INSERT INTO samples VALUES (?,?,?,?,?)", (INDEX, observed[:16], observed, 106, 2))
            rows = [(INDEX, bar[:16], bar, 101),
                    (INDEX, observed[:16], now("10:01:00").isoformat(), 900),
                    (INDEX, now("10:03:00").isoformat()[:16], bar, 901),
                    ("not-visible", bar[:16], bar, 902)]
            self.db.executemany("INSERT INTO minute_recovery VALUES (?,?,?,?,'000001.SH','')", rows)
        with TemporaryDirectory() as folder:
            full = Path(folder)/"today-intraday.json"
            light = full.with_name("overview-index-intraday.json")
            relay.publish_intraday(full, self.db, DAY, {INDEX}, overview_ids={INDEX})
            main = json.loads(full.read_bytes())
            small = json.loads(light.read_bytes())
            self.assertEqual(small.pop("recovered"), {INDEX:[[bar,101]]})
            self.assertEqual(main, small)
            self.assertEqual(small["last_sample"], observed)
            self.assertEqual(small["series"][INDEX], [[observed,106]])
            relay.publish_intraday(full, self.db, "2026-11-20", {INDEX}, overview_ids={INDEX})
            self.assertNotIn("recovered", json.loads(light.read_bytes()))
        self.assertFalse(self.db.in_transaction)

    def test_only_a_confirmed_short_transport_pause_changes_the_recorded_deadline(self):
        for reason,delay,expected in [("transport_error",18,18),("transport_error",60,60),
                                      ("rate_limited",18,60),("http_error",180,180)]:
            with self.subTest(reason=reason,delay=delay):
                at=now("10:43:08")
                relay.queue_retry(self.db,"rt_idx_k",at,delay,reason)
                stamp,error,status=self.db.execute("SELECT due,error,status FROM retries").fetchone()
                self.assertEqual((datetime.fromisoformat(stamp)-at).total_seconds(),expected)
                self.assertEqual((error,status),(reason,"awaiting_retry"))

    def test_stock_retry_records_observation_without_claiming_stock_history(self):
        self.retry("rt_k", "10:01")
        latest = {"600000.SH": quote("10:02:20", 12, "600000.SH")}
        with self.db:
            self.assertFalse(relay.store_quotes(self.db, "rt_k", [quote("10:01:45", 11, "600000.SH")], latest, [INDEX]))
        self.assertEqual(latest["600000.SH"]["price"], 12)
        self.assertEqual(self.statuses("rt_k")["10:01"], "observed_snapshot_only")
        self.assertEqual(self.db.execute("SELECT count(*) FROM samples").fetchone()[0], 0)

    def test_overview_keeps_later_ticks_after_a_new_minute_and_restart_without_rewriting_model_inputs(self):
        day = "2026-12-18"  # Friday
        latest = {}
        def observed(clock, price, ident=INDEX):
            return dict(id=ident, quote_timestamp=day+"T"+clock+"+08:00", quote_date=day, price=price,
                        provider="stock_api", timestamp_quality="source_reported", change_pct=1)
        first = observed("09:30:04", 100)
        second = observed("09:30:36", 102)
        next_minute = observed("09:31:04", 101)
        close = observed("15:00:00", 103)
        last = observed("15:00:06", 104)
        self.db.executescript(minute_recovery.SCHEMA)
        with self.db:
            self.assertTrue(relay.store_quotes(self.db, "rt_idx_k", [first], latest, [INDEX]))
            # Start on an old database. Only the restored latest quote can supplement its minute.
            relay.prepare_index_chart(self.db, date(2026,12,17))
            self.assertTrue(relay.save_index_chart(self.db, [second], {INDEX}))
            for reject in (first, second, observed("09:30:23", 99), next_minute,
                           {**second, "price": 200}, {**second, "price": 0},
                           {**observed("09:30:58", 144), "timestamp_quality":"minute_backfill"},
                           {**observed("09:30:59", 144), "quote_date":"2026-12-17"}):
                self.assertFalse(relay.save_index_chart(self.db, [reject], {INDEX}))
            self.assertTrue(relay.store_quotes(self.db, "rt_idx_k", [next_minute, close, last], latest, [INDEX]))
            self.assertTrue(relay.save_index_chart(self.db, [last], {INDEX}))
        self.assertFalse(self.db.in_transaction)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            full, small = root/"today-intraday.json", root/"overview-index-intraday.json"
            relay.publish_intraday(full, self.db, day, {INDEX}, overview_ids={INDEX})
            original = [[q["quote_timestamp"],q["price"]] for q in (first,next_minute,close)]
            visible = [[q["quote_timestamp"],q["price"]] for q in (second,next_minute,last)]
            self.assertEqual(json.loads(full.read_bytes())["series"][INDEX], original)
            self.assertEqual(json.loads(small.read_bytes())["series"][INDEX], visible)
            with closing(sqlite3.connect(root/"reopen.db")) as disk:
                self.db.backup(disk)
            with closing(sqlite3.connect(root/"reopen.db")) as disk:
                with disk:
                    relay.prepare_index_chart(disk, date.fromisoformat(day))
                for weekend in (date(2026,12,19), date(2026,12,20), date(2026,12,21)):
                    saved = minute_recovery.previous_session(disk, {"000001.SH":INDEX}, weekend)
                    self.assertEqual(saved, {"trade_date":day,"series":{INDEX:visible},"recovered":{}})
                relay.publish_intraday(full, disk, "2026-12-21", {INDEX}, overview_ids={INDEX})
                self.assertFalse(json.loads(small.read_bytes())["series"])
                self.assertIsNone(json.loads(small.read_bytes())["last_sample"])
                with disk:
                    relay.prepare_index_chart(disk, date(2026,12,21))
                self.assertEqual(disk.execute("SELECT count(*) FROM index_chart_later").fetchone()[0], 0)
                self.assertEqual(disk.execute("SELECT count(*) FROM samples").fetchone()[0], 3)

    def test_recovery_requires_persisted_index_sample_and_rechecks_legacy_statuses(self):
        for minute in ("10:00", "10:01"):
            self.retry("rt_idx_k", minute, "recovered")
        self.retry("rt_k", "10:00", "recovered")
        self.db.executemany("INSERT INTO samples VALUES(?,?,?,?,?)", [
            ("801780.SI", f"{DAY}T10:00", now("10:00:11").isoformat(), 88, .3),
            (INDEX, f"{DAY}T10:01", now("10:01:11").isoformat(), 88, .3)])
        relay.reconcile_retry_history(self.db, [INDEX])
        relay.settle_retries(self.db, "rt_idx_k", {f"{DAY}T10:00"}, [INDEX])
        self.assertEqual(self.statuses("rt_idx_k"), {"10:00": "unverified", "10:01": "recovered"})
        self.assertEqual(self.statuses("rt_k"), {"10:00": "observed_snapshot_only"})
        self.db.execute("UPDATE retries SET status='awaiting_retry' WHERE minute=?", (f"{DAY}T10:01",))
        relay.store_quotes(self.db, "rt_idx_k", [quote("10:02:02", 90)], {}, [INDEX])
        self.assertEqual(self.statuses("rt_idx_k")["10:01"], "recovered")

    def test_one_response_can_supply_multiple_real_source_times_for_one_symbol(self):
        base = {"ts_code": "000001.SH", "name": "上证指数", "open": 100, "high": 103,
                "low": 95, "pre_close": 100, "vol": 30, "amount": 50}
        client = Mock()
        client.request.return_value = [
            {**base, "trade_time": f"{DAY} 10:02:12", "close": 102},
            {**base, "trade_time": f"{DAY} 10:01:45", "close": 101},
            {**base, "trade_time": f"{DAY} 10:01:45", "close": 101.5},
            {**base, "trade_time": f"{DAY} 10:06:15", "close": 99}]
        with patch.object(relay, "relay_client", return_value=nullcontext(client)), \
                patch.object(relay, "shanghai_now", return_value=now("10:02:30")):
            rows = relay.collect("fixture", "rt_idx_k", {"000001.SH": INDEX})
        client.request.assert_called_once_with("rt_idx_k", {"ts_code": "000001.SH"})
        self.assertEqual([(r["quote_timestamp"],r["price"]) for r in rows],
                         [(now("10:02:12").isoformat(), 102), (now("10:01:45").isoformat(), 101)])
        latest = {}
        relay.store_quotes(self.db, "rt_idx_k", rows, latest, [INDEX])
        self.assertEqual(latest[INDEX]["price"], 102)
        self.assertEqual(self.db.execute("SELECT count(*) FROM samples").fetchone()[0], 2)

    def test_day_rollover_preserves_evidence_after_later_same_minute_request_failed(self):
        relay.store_quotes(self.db, "rt_idx_k", [quote("14:59:04", 102)], {}, [INDEX])
        self.retry("rt_idx_k", "14:58")
        self.retry("rt_idx_k", "14:59")
        self.retry("rt_k", "14:59")
        relay.expire_prior_day_retries(self.db, "2026-11-20", [INDEX])
        self.assertEqual(self.statuses("rt_idx_k"), {"14:58": "unrecoverable", "14:59": "recovered"})
        self.assertEqual(self.statuses("rt_k"), {"14:59": "unrecoverable"})

    def test_restart_rollover_outage_and_fresh_quotes_publish_without_fabricating_fields(self):
        yesterday = "2026-11-18"
        board_a, board_b, board_c = list(relay.INDUSTRIES)[:3]
        stock = "600000.SH"

        def observed(symbol, day, clock, price):
            return {"id": symbol, "price": price, "change_pct": .8, "quote_date": day,
                    "quote_timestamp": f"{day}T{clock}+08:00", "timestamp_quality": "source_reported",
                    "provider": "stock_api", "open": 88}

        with TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder)
            (root/"relay").mkdir()
            for code in (board_a, board_b, board_c):
                for minute, price in [("14:58", 86), ("14:59", 89)]:
                    self.db.execute("INSERT INTO samples VALUES (?,?,?,?,?)",
                        (code, yesterday+"T"+minute, yesterday+"T"+minute+":03+08:00", price, .8))
            self.db.commit()
            disk = sqlite3.connect(root/"relay/minute-observations.sqlite3")
            self.db.backup(disk)
            disk.close()
            pub = root/"quote-output"
            relay.publish(pub/"live-quotes.json", {"source": "sxdata_relay", "market": [], "sectors": [
                {"id": board_a}, observed(board_b, yesterday, "14:59:58", 93), observed(board_c, yesterday, "14:58:20", 87)]})
            relay.publish(pub/"stock-quotes.json", {"source": "sxdata_relay", "stocks": [observed(stock, yesterday, "14:59:11", 38)]})
            relay.publish(root/"view.json", {"market": [], "sectors": [{"id": "801780.SI",
                "stocks": [{"provider": "stock_api", "ts_code": stock}]}]})
            (root/"primary-data-token").write_text("ac"*28)
            stack.enter_context(patch.dict("os.environ", {"CREDENTIALS_DIRECTORY": folder,
                "RADAR_EXPECTED_PRIMARY_KEY_SHA256": sha256(b"ac"*28).hexdigest()}))
            stack.enter_context(patch.object(sys, "path", [str(Path(relay.__file__).parent), *sys.path]))
            stack.enter_context(patch("market_daily.read_daily", return_value={}))
            stack.enter_context(patch("market_daily.merge_daily"))
            stack.enter_context(patch.multiple(relay, STATE=root, SOURCE=root/"view.json"))
            clock = [datetime.fromisoformat(yesterday+"T15:01:00+08:00")]
            stack.enter_context(patch.object(relay, "shanghai_now", side_effect=lambda: clock[0]))
            stack.enter_context(patch.object(relay, "restore_gate_cooldowns"))
            stack.enter_context(patch.object(relay.QuoteSchedule, "admit", side_effect=[None, "rt_idx_k", "rt_idx_k", "rt_k"]))
            collector = stack.enter_context(patch.object(relay, "collect", side_effect=[
                relay._Failure("transport_error", 60), [observed(board_a, DAY, "09:35:00", 100)],
                [observed(stock, DAY, "09:35:05", 39)]]))
            snapshots = []

            def next_tick(_delay):
                snapshots.append(tuple(json.loads((pub/(name+".json")).read_text()) for name in
                                       ("live-quotes", "stock-quotes", "today-intraday")))
                clock[0] = now("09:35:10")
                if len(snapshots) == 4:
                    raise StopIteration

            stack.enter_context(patch.object(relay.time, "sleep", side_effect=next_tick))
            with self.assertRaises(StopIteration):
                relay.start(SimpleNamespace(diagnostic=False, close_snapshot=False))
        self.assertEqual(collector.call_count, 3)
        live, stocks, intraday = snapshots[1]
        self.assertEqual(live["trade_date"], DAY)
        boards = {row["id"]: row for row in live["sectors"]}
        for code in (board_a, board_b, board_c):
            self.assertTrue(boards[code]["stale"])
            self.assertEqual(boards[code]["quote_date"], yesterday)
        self.assertEqual(boards[board_a]["price"], 89)
        self.assertEqual(boards[board_b]["price"], 93)
        self.assertEqual(boards[board_b]["open"], 88)
        self.assertEqual(boards[board_c]["price"], 89)
        for board in [boards[board_a], boards[board_c]]:
            self.assertFalse({"open", "high", "low", "volume", "previous_close"}.intersection(board))
            self.assertEqual(board["quote_timestamp"], yesterday+"T14:59:03+08:00")
        self.assertTrue(stocks["stocks"][0]["stale"])
        self.assertEqual(stocks["stocks"][0]["quote_date"], yesterday)
        self.assertEqual(stocks["board_estimates"], [])
        self.assertEqual(intraday["series"], {})
        fresh = next(row for row in snapshots[2][0]["sectors"] if row["id"] == board_a)
        self.assertEqual((fresh["price"], fresh["quote_date"]), (100, DAY))
        self.assertFalse(fresh.get("stale", False))
        self.assertEqual(snapshots[2][2]["series"][board_a], [[DAY+"T09:35:00+08:00", 100]])
        self.assertEqual(snapshots[3][1]["stocks"][0]["price"], 39)
        self.assertFalse(snapshots[3][1]["stocks"][0].get("stale", False))
