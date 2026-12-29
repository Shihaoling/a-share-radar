"""Offline minute recovery tests with an observed-quote database and an in-memory provider."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/tencent-preview"))
import minute_recovery as recovery
from pipeline.calendar import SHANGHAI


class RecoveryTests(unittest.TestCase):
    day = "2026-11-19"
    code = "000001.SH"
    symbol = "sh000001"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.output = self.path / "minute-recovery.json"
        self.db = sqlite3.connect(self.path / "quotes.sqlite3")
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE samples(id TEXT,minute TEXT,source_stamp TEXT,price REAL,change_pct REAL,
                                PRIMARY KEY(id,minute)) WITHOUT ROWID""")
        self.now = self.at("09:34")
        self.symbols = {self.code: self.symbol}
        self.calls = []
        self.response = []
        self.error = None

    def at(self, time, day=None):
        return datetime.fromisoformat(f"{day or self.day}T{time}").replace(tzinfo=SHANGHAI)

    def observe(self, minute, price=12.1, symbol=None, day=None):
        stamp = self.at(minute, day)
        self.db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,NULL)",
                        (symbol or self.symbol, stamp.isoformat()[:16], stamp.isoformat(), price))
        self.db.commit()

    def row(self, minute, price=12.3, code=None, day=None):
        return {"ts_code": code or self.code, "trade_time": self.at(minute, day).isoformat(), "close": price}

    def request(self, api, params):
        self.calls.append((api, params))
        if self.error:
            raise self.error
        return self.response

    @contextmanager
    def client(self, borrow_slot):
        yield self

    def cycle(self, client=None):
        result = recovery.run(self.db, self.output, self.symbols, client or self.client, lambda: self.now)
        payload = json.loads(self.output.read_text())
        self.assertEqual(payload["status"], result["status"])
        return payload

    def test_preopen_keeps_previous_close_separate_until_open(self):
        self.now = self.at("15:05")
        self.observe("09:30")
        self.observe("14:57", 12.5)
        self.response = [self.row("15:00", 12.8)]
        self.cycle()
        tomorrow = "2026-11-20"
        for time in ("00:00", "09:29:59"):
            archive = recovery.project(self.db, self.output, self.symbols, self.at(time, tomorrow), "waiting")
            self.assertEqual(archive["trade_date"], tomorrow)
            self.assertEqual(archive["series"], {})
            self.assertIsNone(archive["last_sample"])
            self.assertEqual(archive["coverage"]["recovered_symbol_minutes"], 0)
            prior = archive["previous_session"]
            self.assertEqual(prior["trade_date"], self.day)
            self.assertEqual(prior["series"][self.symbol][-1], [self.at("14:57").isoformat(), 12.5])
            self.assertEqual(prior["recovered"][self.symbol][-1], [self.at("15:00").isoformat(), 12.8])
        opening = recovery.project(self.db, self.output, self.symbols, self.at("09:30", tomorrow), "waiting")
        self.assertNotIn("previous_session", opening)
        self.assertEqual(opening["series"], {})

    def test_repeated_checks_preserve_publication_until_a_real_change(self):
        self.observe("09:30")
        self.cycle()
        def show(at):
            return recovery.project(self.db, self.output, self.symbols, self.at(at, "2026-11-20"), "waiting")
        first = show("00:01")
        with patch.object(recovery, "publish") as write:
            self.assertEqual(show("08:45"), first)
            write.assert_not_called()
        self.observe("14:58")
        after = show("09:00")
        self.assertNotEqual(after["generated_at"], first["generated_at"])
        self.assertEqual(len(after["previous_session"]["series"][self.symbol]), 2)
        for content in ("bad", "[]", '{"generated_at":""}', json.dumps(dict(after,generated_at="2028-03-15T00:00:00+08:00"))):
            self.output.write_text(content)
            self.assertEqual(show("09:01")["generated_at"], self.at("09:01", "2026-11-20").isoformat())
            self.assertEqual(json.loads(self.output.read_bytes())["previous_session"], after["previous_session"])

    def test_partial_recovery_remains_available_during_late_live_publication(self):
        self.observe("09:31", price=50)
        self.response = [None, {}, self.row("09:31", 8), self.row("09:33", 11),
                         self.row("09:33", 11), self.row("09:34", float("nan")), self.row("09:35"),
                         self.row("09:32:32"), self.row("11:45"), self.row("09:32", code="399001.SZ"),
                         self.row("09:32", day="2026-11-18")]
        result = self.cycle()
        self.assertEqual(self.calls, [("idx_mins", {"ts_code": self.code, "freq": "1min", "start_date":
                                    self.day+" 09:30:00", "end_date": self.day+" 09:34:00", "limit": 300})])
        self.assertEqual(result["series"], {self.symbol: [[self.at("09:33").isoformat(), 11.0]]})
        self.assertEqual(result["source"], "sxdata_minute_recovery")
        self.assertEqual(result["last_sample"], self.at("09:33").isoformat())
        self.assertEqual(result["coverage"], {"elapsed_minutes": 4, "symbols": 1, "expected_symbol_minutes": 4,
                                              "missing_symbol_minutes": 2, "recovered_symbol_minutes": 1})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(self.db.execute("SELECT available_at FROM minute_recovery").fetchone()[0], self.now.isoformat())
        self.assertEqual(self.db.execute("SELECT price FROM samples").fetchall(), [(50.0,)])
        self.observe("09:33:38", price=15)
        after = self.cycle()
        self.assertEqual(after["series"], result["series"])
        self.assertEqual(after["last_sample"], result["last_sample"])
        self.assertEqual(after["coverage"]["recovered_symbol_minutes"], 1)
        self.assertEqual(after["coverage"]["missing_symbol_minutes"], 2)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.db.execute("SELECT price FROM samples WHERE minute LIKE '%09:33'").fetchone(), (15.0,))

    def test_only_an_unused_intraday_turn_yields_after_independent_empty_replies(self):
        self.db.executescript(recovery.SCHEMA)
        current = self.at("10:39").replace(second=22)
        def submit(ident, ts, rows):
            self.db.execute("INSERT OR REPLACE INTO minute_recovery_last_response VALUES(?,?,?,?,0,0)",
                            (self.day, ident, ts.isoformat(), rows))
        for i in range(2):
            submit(str(i), current-timedelta(minutes=5+i*10), 0)
        check = lambda at=current: recovery.empty_intraday_slot(self.db, at)
        self.assertFalse(check())
        submit("2",current-timedelta(minutes=23),0)
        self.assertTrue(check())
        for clock in ("10:43","11:39","13:09","15:09","20:09"):
            self.assertFalse(check(self.at(clock)))
        submit("3",current-timedelta(minutes=2),20)
        self.assertFalse(check())
        submit("3",current-timedelta(minutes=2),0)
        self.db.execute("INSERT INTO minute_recovery_tasks(day,id,code) VALUES(?,?,?)",
                        ("2026-11-18",self.symbol,self.code))
        self.assertFalse(check())

    def test_last_success_counts_empty_invalid_known_and_new_minutes_on_existing_database(self):
        self.observe("09:31:45")
        self.cycle()
        # Restore the pre-diagnostics layout with an existing task and unchanged samples.
        self.db.execute("DROP TABLE minute_recovery_last_response")
        self.db.commit()
        query = """SELECT received_at,response_rows,valid_minutes,added_minutes
                   FROM minute_recovery_last_response WHERE day=? AND id=?"""
        cases = [
            ([], (0, 0, 0)),
            ([self.row("09:32:20"), self.row("09:32", code="399001.SZ")], (2, 0, 0)),
            ([self.row("09:31"), self.row("09:31")], (2, 1, 0)),
            ([self.row("09:31"), self.row("09:32"), self.row("09:32")], (3, 2, 1)),
        ]
        for rows, expected in cases:
            self.now += timedelta(hours=2)
            self.response = rows
            self.cycle()
            last = self.db.execute(query, (self.day, self.symbol)).fetchone()
            self.assertEqual(last, (self.now.isoformat(), *expected))
        self.now += timedelta(hours=2)
        self.error = recovery._Failure("transport_error", 60)
        self.cycle()
        self.assertEqual(self.db.execute(query, (self.day, self.symbol)).fetchone(), last)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM minute_recovery_last_response").fetchone(), (1,))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM samples").fetchone(), (1,))

    def test_full_clock_coverage_skips_provider_and_excludes_lunch(self):
        self.now = self.at("17:31")
        window = recovery.elapsed_minutes(self.day, self.now)
        self.assertEqual(len(window.expected), 240)
        self.assertTrue(all(m not in window.expected for m in
                            (self.day+"T11:30", self.day+"T12:00", self.day+"T15:00")))
        self.db.executemany("INSERT INTO samples VALUES (?,?,?,?,NULL)",
                            ((self.symbol, s, s+":01+08:00", 21) for s in window.expected))
        result = self.cycle()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["coverage"]["missing_symbol_minutes"], 0)
        self.assertEqual(self.calls, [])

    def test_neighboring_real_timestamps_do_not_fill_missing_opening_clock_minute(self):
        self.now = self.at("09:32:30")
        self.observe("09:31:55")
        self.response = [self.row("09:32")]
        result = self.cycle()
        self.assertEqual(result["coverage"]["elapsed_minutes"], 2)
        self.assertEqual(result["coverage"]["missing_symbol_minutes"], 1)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["series"][self.symbol], [[self.at("09:32").isoformat(), 12.3]])
        self.assertEqual(self.db.execute("SELECT complete FROM minute_recovery_tasks").fetchone(), (0,))

    def test_rollover_fairly_rotates_today_and_old_pending_partial(self):
        yesterday = "2026-11-18"
        self.symbols["399001.SZ"] = "sz399001"
        self.observe("10:00", day=yesterday)
        self.now = self.at("15:42", yesterday)
        self.response = [self.row("09:31", day=yesterday)]
        first = self.cycle()
        self.assertEqual(first["trade_date"], yesterday)
        self.assertTrue(first["series"])
        self.now = self.at("10:02")
        self.response = []
        previous = self.cycle()
        self.assertEqual(previous["trade_date"], self.day)
        self.assertEqual(previous["series"], {})
        self.assertIsNone(previous["last_sample"])
        self.now += timedelta(seconds=61)
        self.cycle()
        self.assertEqual([q["start_date"][:10] for _, q in self.calls], [yesterday, yesterday, self.day])
        self.now += timedelta(seconds=61)
        self.cycle()
        self.assertEqual(self.calls[-1][1]["start_date"][:10], yesterday)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM minute_recovery_tasks WHERE complete=0").fetchone()[0], 4)

    def test_tied_jobs_prioritize_homepage_then_yield_to_untried_industries(self):
        self.symbols = {"000032.SH": "000032.SH", "399001.SZ": "sz399001",
                        "000300.SH": "sh000300", "000001.SH": "sh000001"}
        for _ in self.symbols:
            self.cycle()
            # Older tasks are eligible again, but still follow each untried task.
            self.now += timedelta(minutes=6)
        codes = [params["ts_code"] for api, params in self.calls]
        self.assertEqual(codes[0], "000001.SH")
        self.assertEqual(set(codes[1:3]), {"399001.SZ", "000300.SH"})
        self.assertEqual(codes[3:], ["000032.SH"])
        self.assertTrue(all(api == "idx_mins" for api, params in self.calls))

    def test_ledger_tracks_only_missing_elapsed_observations(self):
        book = recovery.GapLedger(state=self.path)
        self.db.executescript(recovery.SCHEMA)
        recovery.seed_tasks(self.db,self.symbols,self.now.date())
        key = recovery.gap_key(self.day,self.symbol)
        # A previous process incorrectly enrolled this date at midnight.
        book.observe("quote",[key],now=self.at("00:01").timestamp())
        def check(clock,missing):
            recovery.register_gaps(self.db,book,self.at(clock))
            self.assertEqual(book.open_keys("quote","index_minute|"), [key] if missing else [])
        check("08:45",False)
        check("09:30",False)
        check("09:31",True)
        self.observe("09:30")
        check("09:31",False)
        check("09:32",True)
        self.assertFalse(self.db.execute("SELECT complete FROM minute_recovery_tasks WHERE day=?",(self.day,)).fetchone()[0])

    def test_real_gap_ledger_does_not_sort_untried_indices_behind_repeat_tasks(self):
        self.now=self.at("17:15")
        book=recovery.GapLedger(self.path/"ranking.db")
        self.symbols={"000032.SH":"000032.SH","399001.SZ":"sz399001",
                      "000300.SH":"sh000300","000001.SH":"sh000001"}
        for _ in range(5):
            recovery.run(self.db,self.output,self.symbols,self.client,lambda:self.now,ledger=book)
            self.now+=timedelta(minutes=6)
        codes=[params["ts_code"] for api,params in self.calls]
        self.assertEqual(codes[0],self.code)
        self.assertEqual(set(codes[1:3]),{"399001.SZ","000300.SH"})
        # The headline gets one revisit after 15 min, then yields again.
        self.assertEqual(codes[3:],[self.code,"000032.SH"])

    def test_opening_only_check_yields_to_other_indices_without_inventing_a_tick(self):
        self.now=self.at("17:15")
        window=recovery.elapsed_minutes(self.day,self.now)
        self.observe("09:30:05")
        self.response=[self.row(t[11:]) for t in sorted(window.bar_ends)]
        def check(_):
            self.fail("no previous close")
        def cycle():
            return recovery.run(self.db,self.output,self.symbols,self.client,lambda:self.now,supplement=check)
        coverage=cycle()["coverage"]
        self.assertEqual((coverage["missing_bar_end_minutes"],coverage["missing_opening_minutes"]),(0,1))
        result=self.db.execute("SELECT outcome,complete FROM minute_recovery_tasks").fetchone()
        self.assertEqual(result,("awaiting_opening",0))
        self.now+=timedelta(minutes=20)
        self.symbols["399001.SZ"]="sz399001"
        self.response=[]
        cycle()
        self.assertEqual([q["ts_code"] for _,q in self.calls],[self.code,"399001.SZ"])
        self.assertNotIn(self.day+"T13:00",recovery.seen_minutes(self.db,self.symbol,self.day))

    def test_legacy_counter_cannot_strand_an_opening_without_a_receipt(self):
        self.now=self.at("17:15")
        window=recovery.elapsed_minutes(self.day,self.now)
        self.response=[self.row(t[11:]) for t in sorted(window.bar_ends)]
        def cycle():
            recovery.run(self.db,self.output,self.symbols,self.client,lambda:self.now,supplement=lambda _:None)
        cycle()
        with self.db:
            self.db.execute("DELETE FROM minute_recovery_full_bars")
            self.db.execute("UPDATE minute_recovery_tasks SET retry_at=0,outcome='partial'")
        self.now+=timedelta(minutes=20)
        cycle()
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM minute_recovery_full_bars").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT outcome FROM minute_recovery_tasks").fetchone()[0],
                         "awaiting_opening")

    def test_provider_cooldown_persists_with_empty_jobs_and_true_attempt_counts(self):
        self.symbols["399001.SZ"] = "sz399001"
        self.error = recovery._Failure("rate_limited", 7200, host=True)
        self.assertEqual(self.cycle()["status"], "cooldown")
        self.assertEqual(self.db.execute("SELECT SUM(attempts) FROM minute_recovery_tasks").fetchone(), (1,))
        self.now += timedelta(hours=1)
        self.assertEqual(self.cycle()["status"], "cooldown")
        self.assertEqual(len(self.calls), 1)
        self.now = self.at("13:00")
        self.error = None
        self.cycle()
        self.assertEqual(len(self.calls), 2)
        self.assertNotEqual(self.calls[0][1]["ts_code"], self.calls[1][1]["ts_code"])
        self.assertEqual(self.db.execute("SELECT SUM(complete) FROM minute_recovery_tasks").fetchone(), (0,))

    def test_worker_rate_limit_survives_reopen_and_lunch_only_recovers_closed_bars(self):
        self.symbols["399001.SZ"] = "sz399001"
        self.cycle()
        self.now += timedelta(seconds=59)
        reopened = sqlite3.connect(self.path / "quotes.sqlite3")
        try:
            recovery.run(reopened, self.output, self.symbols, self.client, lambda: self.now)
        finally:
            reopened.close()
        self.assertEqual(len(self.calls), 1)
        self.now += timedelta(seconds=1)
        self.cycle()
        self.assertEqual(len(self.calls), 2)
        self.now = self.at("12:20")
        result = self.cycle()
        self.assertEqual(result["coverage"]["elapsed_minutes"], 120)
        self.assertEqual(self.calls[-1][1]["end_date"], self.day + " 11:30:00")
        self.assertEqual(len(self.calls), 3)

    def test_busy_relay_and_shared_cooldown_do_not_consume_any_attempt(self):
        gate = self.path / "gate.json"
        with patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(gate)}):
            with gate.with_suffix(".lock").open("a") as held:
                recovery.fcntl.flock(held, recovery.fcntl.LOCK_EX | recovery.fcntl.LOCK_NB)
                self.assertEqual(self.cycle(lambda borrow: recovery.low_priority_client("test", borrow))["status"], "waiting")
            with patch.object(recovery, "gate_state", return_value=(1800, 0, "rate_limited")):
                result = self.cycle(lambda borrow: recovery.low_priority_client("test", borrow))
        self.assertEqual(result["status"], "cooldown")
        self.assertEqual(self.db.execute("SELECT SUM(attempts) FROM minute_recovery_tasks").fetchone(), (0,))
        self.assertEqual(recovery.meta(self.db, "next_request"), "")

    def test_busy_archive_cannot_make_open_hours_or_fresh_deferrals_block(self):
        gate = self.path / "shared.lock"
        with (gate.open("a") as held, gate.open("a") as probe,
              patch.object(signal, "setitimer") as alarm):
            recovery.fcntl.flock(held, recovery.fcntl.LOCK_EX)
            for minute, borrow in (("09:28", True), ("10:09", True), ("12:00", True),
                                   ("15:04", True), ("19:03", False), ("23:59", True)):
                with self.assertRaises(recovery._Failure) as failure:
                    recovery.take_recovery_slot(probe, borrow, self.at(minute))
                self.assertEqual(failure.exception.code, "relay_busy")
            with (patch.object(signal, "getitimer", return_value=(1.5, 0)),
                  self.assertRaises(recovery._Failure)):
                recovery.take_recovery_slot(probe, True, self.at("19:09"))
            alarm.assert_not_called()

    def test_evening_wait_times_out_without_spending_an_attempt_or_losing_priority(self):
        gate = self.path / "shared-gate.json"
        previous = signal.getsignal(signal.SIGALRM)
        self.now = self.at("19:03")
        with (patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(gate)}),
              patch.object(recovery, "shanghai_now", side_effect=lambda: self.now),
              patch.object(recovery, "EVENING_LOCK_WAIT", .04),
              gate.with_suffix(".lock").open("a") as held):
            recovery.fcntl.flock(held, recovery.fcntl.LOCK_EX)
            for minute in ("19:03", "19:08"):
                self.now = self.at(minute)
                result = self.cycle(lambda borrow: recovery.low_priority_client("test", borrow))
                self.assertEqual(result["status"], "waiting")
        self.assertEqual(float(recovery.meta(self.db, "busy_since")), self.at("19:03").timestamp())
        self.assertEqual(recovery.meta(self.db, "next_request"), "")
        self.assertEqual(self.db.execute("SELECT SUM(attempts) FROM minute_recovery_tasks").fetchone(), (0,))
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
        self.assertEqual(signal.getsignal(signal.SIGALRM), previous)

    def test_evening_wait_rechecks_cooldown_and_releases_lock_before_download(self):
        gate = self.path / "shared-gate.json"
        lock_path = gate.with_suffix(".lock")
        previous = signal.getsignal(signal.SIGALRM)
        real_timer = signal.setitimer
        with (patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(gate)}),
              patch.object(recovery, "shanghai_now", return_value=self.at("20:10")),
              lock_path.open("a") as held, lock_path.open("a") as other):
            def arm(which, seconds):
                value = real_timer(which, seconds)
                if seconds:
                    release.start()
                return value

            for cooldown in (30, 0):
                recovery.fcntl.flock(held, recovery.fcntl.LOCK_EX)
                release = threading.Timer(.025, recovery.fcntl.flock, (held, recovery.fcntl.LOCK_UN))
                with (patch.object(signal, "setitimer", side_effect=arm),
                      patch.object(recovery, "gate_state", return_value=(cooldown, 0, "rate_limited"))):
                    if cooldown:
                        with self.assertRaises(recovery._Failure) as failure:
                            with recovery.low_priority_client("test", True):
                                self.fail("cooldown was ignored")
                        self.assertEqual(failure.exception.code, "rate_limited")
                        self.assertTrue(failure.exception.deferred)
                    else:
                        with recovery.low_priority_client("test", True) as client:
                            with self.assertRaises(BlockingIOError):
                                recovery.fcntl.flock(other, recovery.fcntl.LOCK_EX | recovery.fcntl.LOCK_NB)
                            client.reserve(recovery.API, {"primary": True})
                            recovery.fcntl.flock(other, recovery.fcntl.LOCK_EX | recovery.fcntl.LOCK_NB)
                            self.assertEqual(json.loads(gate.read_text())["last_api"], recovery.API)
                release.join()
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
                self.assertEqual(signal.getsignal(signal.SIGALRM), previous)

    def test_five_second_live_traffic_yields_one_bounded_slot_after_persistent_deferrals(self):
        from pipeline import data_service, stock_api

        gate = self.path / "shared-gate.json"
        starts = []
        def admit(api, params):
            stock_api._service_before(api, 11, 6)
            starts.append(self.now.timestamp())
            return [self.row("09:32")]
        def advance(seconds):
            self.now += timedelta(seconds=seconds)
        with (patch.dict(os.environ, {"RADAR_SERVICE_GATE_FILE": str(gate)}),
              patch.object(recovery.time, "time", side_effect=lambda: self.now.timestamp()),
              patch.object(recovery.time, "monotonic", side_effect=lambda: self.now.timestamp()),
              patch.object(recovery.time, "sleep", side_effect=advance),
              patch.object(recovery, "IndexMinuteClient") as client):
            client.return_value.request.side_effect = admit
            client.return_value.last = None
            for tick in range(6):
                self.now = self.at("10:00") + timedelta(minutes=tick)
                # A batch took the latest five-second realtime slot one second ago.
                gate.write_text(json.dumps({"last": self.now.timestamp()-1, "last_api": "rt_k"}))
                result = self.cycle(lambda borrow: recovery.low_priority_client("test", borrow))
                if tick < 5:
                    self.assertEqual(starts, [])
            self.assertEqual(starts, [self.at("10:05:05").timestamp()])
            self.assertEqual(result["coverage"]["recovered_symbol_minutes"], 1)
            self.assertEqual(data_service.gate_state("rt_k", 5)[1], 6)
            self.assertEqual(self.db.execute("SELECT sum(attempts) FROM minute_recovery_tasks").fetchone(), (1,))
            self.assertEqual(float(recovery.meta(self.db, "next_request")), starts[0] + 60)

    def test_response_spanning_midnight_preserves_previous_date_and_receipt_time(self):
        self.now = self.at("23:59:58")
        client = self
        @contextmanager
        def midnight(borrow_slot):
            class Delayed:
                def request(_, api, params):
                    client.now += timedelta(seconds=4)
                    return [client.row("14:58")]
            yield Delayed()
        result = self.cycle(midnight)
        self.assertEqual(result["trade_date"], "2026-11-20")
        self.assertEqual(result["series"], {})
        row = self.db.execute("SELECT source_stamp,available_at FROM minute_recovery").fetchone()
        self.assertEqual(row, (self.at("14:58").isoformat(), self.now.isoformat()))

    def test_end_labelled_response_retains_two_closes_and_retries_true_opening_gaps(self):
        self.now = self.at("16:00")
        window = recovery.elapsed_minutes(self.day, self.now)
        self.observe("09:31", price=50)
        self.response = [self.row(label[11:]) for label in sorted(window.bar_ends)]
        result = self.cycle()
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["coverage"]["recovered_symbol_minutes"], 239)
        self.assertEqual(result["coverage"]["missing_symbol_minutes"], 2)
        points = dict(result["series"][self.symbol])
        self.assertIn(self.at("11:30").isoformat(), points)
        self.assertIn(self.at("15:00").isoformat(), points)
        # Simulate a closed task from an old database and re-evaluate it on upgrade.
        self.db.execute("UPDATE minute_recovery_tasks SET complete=1,retry_at=?", (self.now.timestamp()+86400,))
        self.db.execute("DELETE FROM minute_recovery_meta WHERE key='coverage_policy'")
        self.db.commit()
        self.now += timedelta(minutes=2)
        self.cycle()
        self.assertEqual(self.db.execute("SELECT complete,no_progress,attempts FROM minute_recovery_tasks").fetchone(),
                         (0, 1, 2))
        self.now += timedelta(seconds=61)
        self.cycle()
        self.assertEqual(len(self.calls), 2)
        self.now += timedelta(minutes=30)
        self.response = [self.row("09:30"), self.row("13:00")]
        result = self.cycle()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["coverage"]["missing_symbol_minutes"], 0)
        self.assertEqual(self.db.execute("SELECT complete,attempts FROM minute_recovery_tasks").fetchone(), (1, 3))
        self.now += timedelta(hours=1)
        self.cycle()
        self.assertEqual(len(self.calls), 3)

    def test_full_historical_bar_response_closes_source_task_without_filling_clock_gaps(self):
        self.now = self.at("21:30")
        slots = recovery.elapsed_minutes(self.day, self.now)
        self.response = [self.row(label[11:]) for label in sorted(slots.bar_ends)]
        self.observe("09:30:03")
        self.cycle()
        self.now = self.at("08:30", "2026-11-20")
        self.response = []
        self.cycle()
        row = self.db.execute("SELECT complete,outcome FROM minute_recovery_tasks WHERE day=?", (self.day,)).fetchone()
        self.assertEqual(row, (1, "full_source_bars"))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(slots.expected-recovery.seen_minutes(self.db, self.symbol, self.day), {self.day+"T13:00"})

    def test_conflicting_source_instant_stays_open_until_a_clean_response(self):
        self.now = self.at("19:05")
        slots = recovery.elapsed_minutes(self.day,self.now)
        rows = [self.row(label[11:],12.345) for label in sorted(slots.expected)]
        # The same source timestamp in UTC conflicts with the exchange stamp.
        # A later repeat cannot vote it back in. Two other seconds are distinct.
        rows.extend([{**self.row("14:59",12.8),"trade_time":self.day+"T06:59:00Z"},
                     self.row("14:59",12.345),self.row("14:59:05",12.4),
                     self.row("14:59:47",12.6),self.row("14:59",50,code="399001.SZ")])
        for sample in (rows,reversed(rows)):
            points = recovery.minute_points(sample,self.code,self.day,self.now,"1min")
            self.assertEqual([(p["timestamp"][11:19],p["price"]) for p in points[-2:]],
                             [("14:59:05",12.4),("14:59:47",12.6)])
            self.assertEqual(len(points),241)
        self.observe("14:58:03",12.35)
        self.response = rows
        self.cycle()
        self.assertEqual(slots.expected-recovery.seen_minutes(self.db,self.symbol,self.day),{self.day+"T14:59"})
        self.assertEqual(self.db.execute("SELECT complete FROM minute_recovery_tasks").fetchone(),(0,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM minute_recovery WHERE minute LIKE '%14:58'").fetchone(),(0,))
        self.now = self.at("20:05")
        self.response = [self.row("14:59",12.5),self.row("14:59",12.500)]
        self.cycle()
        self.assertEqual(self.db.execute("SELECT complete,attempts FROM minute_recovery_tasks").fetchone(),(1,2))
        self.assertEqual(self.db.execute("SELECT price FROM minute_recovery WHERE minute LIKE '%14:59'").fetchone(),(12.5,))
        self.assertEqual(self.db.execute("SELECT price FROM samples").fetchone(),(12.35,))
        self.now = self.at("21:05")
        self.cycle()
        self.assertEqual(len(self.calls),2)

    def test_conflicting_end_label_never_certifies_all_historical_bars(self):
        self.now=self.at("21:30")
        slots=recovery.elapsed_minutes(self.day,self.now)
        self.response=[self.row(label[11:]) for label in sorted(slots.bar_ends)]+[self.row("15:00",13.6)]
        self.cycle()
        self.assertEqual(self.db.execute("SELECT count(*) FROM minute_recovery_full_bars").fetchone(),(0,))
        self.now=self.at("08:30","2026-11-20")
        self.response.pop()
        self.cycle()
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM minute_recovery_full_bars").fetchone(),(1,))
        self.now += timedelta(hours=1)
        self.cycle()
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.db.execute("SELECT complete,outcome FROM minute_recovery_tasks WHERE day=?",
                                         (self.day,)).fetchone(),(1,"full_source_bars"))

    def test_legacy_241_unique_labels_are_closed_but_240_ambiguous_labels_retry(self):
        self.now = self.at("21:30")
        slots = recovery.elapsed_minutes(self.day,self.now)
        self.response = [self.row(label[11:]) for label in sorted(slots.bar_ends | {self.day+"T09:30"})]
        self.cycle()
        with self.db:
            self.db.execute("DELETE FROM minute_recovery_full_bars")
        self.now = self.at("08:30","2026-11-20")
        self.cycle()
        self.assertEqual(len(self.calls),1)
        previous = self.db.execute("SELECT outcome FROM minute_recovery_tasks WHERE day=?", (self.day,)).fetchone()
        self.assertEqual(previous[0],"full_source_bars")
        with self.db:
            self.db.execute("UPDATE minute_recovery_tasks SET complete=0 WHERE day=?", (self.day,))
            self.db.execute("UPDATE minute_recovery_last_response SET valid_minutes=240")
        self.now += timedelta(minutes=1)
        self.response = []
        self.cycle()
        self.assertEqual(len(self.calls),2)
        self.assertFalse(self.db.execute("SELECT complete FROM minute_recovery_tasks WHERE day=?", (self.day,)).fetchone()[0])

    def test_homepage_post_close_rechecks_then_leaves_other_symbols_a_turn(self):
        self.symbols.update({"399001.SZ":"sz399001","000032.SH":"000032.SH"})
        self.now = self.at("14:58")
        self.cycle()
        with self.db:
            self.db.execute("UPDATE minute_recovery_tasks SET retry_at=?,no_progress=6 WHERE id=?",
                            (self.at("18:58").timestamp(),self.symbol))
        self.now = self.at("15:01")
        self.cycle()
        self.assertEqual(self.calls[-1][1]["ts_code"],self.code)
        self.assertEqual(self.calls[-1][1]["end_date"],self.day+" 15:00:00")
        retry = self.db.execute("SELECT retry_at FROM minute_recovery_tasks WHERE id=?",(self.symbol,)).fetchone()[0]
        self.assertEqual(retry,self.at("15:16").timestamp())
        self.now += timedelta(minutes=2)
        self.cycle()
        self.assertNotEqual(self.calls[-1][1]["ts_code"],self.code)
        self.now = self.at("15:16")
        self.cycle()
        self.assertEqual(self.calls[-1][1]["ts_code"],self.code)

    def test_calendar_seed_catches_downtime_without_weekends(self):
        self.observe("15:00", day="2026-11-13")
        self.cycle()
        days = [r[0] for r in self.db.execute("SELECT DISTINCT day FROM minute_recovery_tasks ORDER BY day")]
        self.assertEqual(days, ["2026-11-13", "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19"])
        self.assertEqual(len(self.calls), 1)

    def test_changed_market_universe_enrolls_today_and_preserves_earlier_queue(self):
        self.observe("09:32", day="2026-11-18")
        self.cycle()
        market = [{"id": self.symbol}, {"id": "sz399001"}, {"id": "ignored", "kind": "etf"}]
        updated = recovery.index_symbols(market)
        self.assertEqual(updated["399001.SZ"], "sz399001")
        self.assertNotIn("ignored", updated.values())
        with self.assertRaises(ValueError):
            recovery.index_symbols([{"id": "invalid"}])
        self.symbols["399001.SZ"] = updated["399001.SZ"]
        self.now += timedelta(seconds=61)
        self.cycle()
        query = "SELECT day FROM minute_recovery_tasks WHERE id=? ORDER BY day"
        self.assertEqual(self.db.execute(query, ("sz399001",)).fetchall(), [(self.day,)])
        self.now = self.at("10:20", "2026-11-24")
        self.symbols["000300.SH"] = "sh000300"
        self.cycle()
        self.assertEqual(self.db.execute(query, ("sh000300",)).fetchall(), [("2026-11-24",)])
        self.assertEqual(self.db.execute(query, ("sz399001",)).fetchall(),
                         [(self.day,), ("2026-11-20",), ("2026-11-23",), ("2026-11-24",)])

    def test_live_universe_has_exact_exchange_ids(self):
        data = json.loads((ROOT / "web/data/view.json").read_text())
        symbols = recovery.index_symbols(data["market"])
        self.assertEqual(symbols["000001.SH"], "sh000001")
        self.assertEqual(symbols["399001.SZ"], "sz399001")
        self.assertEqual(symbols["000032.SH"], "000032.SH")
        self.assertTrue(all(code.endswith((".SH", ".SZ")) for code in symbols))
