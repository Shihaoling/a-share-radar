"""Real SQLite stores with deterministic, incomplete provider replies."""
from contextlib import closing, redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"deploy/tencent-preview")]
import stock_minute_recovery as recovery
from asset_research import ResearchStore
from recovery_priority import GapLedger

DAY = "2026-12-18"
NOW = datetime.fromisoformat(DAY+"T19:00:23+08:00").timestamp()


def bar(code, minute="09:31", close=7.1):
    return dict(ts_code=code, trade_time=DAY+" "+minute+":00", close=close)


class MinuteRecoveryTests(unittest.TestCase):
    def test_bulk_wait_happens_before_feature_slot_and_never_delays_the_next_minute(self):
        for t,w in [("11:49:12",0),("11:49:13",11),("11:49:21.5",2.5),("11:49:24",0),
                    ("11:50:15",0),("14:18:13",0),("19:22:00",18)]:
            with self.subTest(t=t):
                at=datetime.fromisoformat(DAY+"T"+t+"+08:00")
                self.assertEqual(recovery.archive_pause(at),w)

    def fixture(self, n=4):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = ResearchStore(self.root,self.root/"public",self.root/"runtime")
        self.store.out.mkdir()
        path = self.store.out/"sector-members"
        path.mkdir()
        self.codes = [f"{600000+i}.SH" for i in range(n)]
        (path/"885001.TI.json").write_text(json.dumps(dict(
            code="885001.TI",status="ready",members=[{"code":code} for code in self.codes])))
        with closing(self.store.db()) as db, db:
            db.executescript(recovery.SCHEMA)
            db.executemany("INSERT INTO bars VALUES('stock',?,?,20,19,5,'daily')",[(c,DAY) for c in self.codes])
        self.ledger = GapLedger(state=self.root)

    def run_slot(self, provider, hour=0, budget=85, **kw):
        elapsed = [0.]
        def read(params):
            result = provider(params["ts_code"].split(","))
            elapsed[0] += 40
            return result
        with patch.object(recovery.time,"time",side_effect=lambda: NOW+hour*3600+elapsed[0]), \
                patch.object(recovery.time,"monotonic",side_effect=lambda: elapsed[0]), redirect_stdout(StringIO()):
            recovery.recover(self.root, DAY, read, ledger=self.ledger, budget=budget, **kw)
        return json.loads((self.root/"asset-research/stock-minute-recovery-report.json").read_text())

    def test_three_windows_cover_the_tail_before_a_second_pass(self):
        self.fixture(72)
        seen = []
        def read(codes):
            seen.extend(codes)
            return [bar(c) for c in codes]
        for h,n in enumerate([48,72,72]):
            report = self.run_slot(read,h)
            self.assertEqual(len(set(seen)),n)
        self.assertEqual(sorted(seen[:72]),self.codes)
        self.assertEqual(report["complete_stock_minutes"],0)
        self.assertEqual(sum(r["attempts"] for r in self.ledger.pending("quote")),144)
        self.assertEqual(len(self.ledger.open_keys("quote","stock_minute|")),72)

    def test_unrelated_codes_cannot_schedule_the_same_batch(self):
        self.fixture()
        calls = []
        def read(codes):
            calls.append(codes)
            self.assertEqual(len(calls),1)
            return [bar("601111.SH"),bar(codes[0],"12:15"),bar(codes[2],close=0),None]
        result = self.run_slot(read,budget=1250)
        self.assertEqual(result["last_run"]["unmatched_reply"],1)
        self.assertEqual(len(self.ledger.open_keys("quote","stock_minute|")),4)

    def test_missing_subset_is_retried_without_repeating_satisfied_symbols(self):
        self.fixture()
        sizes = []
        def read(codes):
            sizes.append(len(codes))
            return [bar(c,minute) for c in codes[:2] for minute in recovery.MINUTES]
        reply = self.run_slot(read,budget=200)
        self.assertEqual(sizes,[4,2])
        self.assertEqual(reply["complete_stock_minutes"],4)
        self.assertEqual(reply["board_minutes_added"],240)
        self.assertEqual(self.ledger.open_keys("quote","stock_minute|"),[])

    def test_job_flag_without_corresponding_bars_is_not_a_receipt(self):
        self.fixture()
        self.run_slot(lambda codes: [bar(c) for c in codes])
        with closing(self.store.db()) as db,db:
            db.execute("UPDATE stock_history_jobs SET coverage=240,outcome='complete'")
        report = self.run_slot(lambda codes: [],1)
        self.assertEqual(report["complete_stock_minutes"],0)
        self.assertEqual(len(self.ledger.open_keys("quote","stock_minute|")),4)

    def test_restart_after_commit_without_ack_and_without_sector_write(self):
        self.fixture()
        class Interrupted(BaseException):
            pass
        with patch.object(self.ledger,"resolve",side_effect=Interrupted), self.assertRaises(Interrupted):
            self.run_slot(lambda codes: [bar(c,t) for c in codes for t in recovery.MINUTES])
        self.assertEqual(len(self.ledger.open_keys("quote","stock_minute|")),4)
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM stock_history_minutes").fetchone()[0],960)
            self.assertEqual(db.execute("SELECT count(*) FROM board_history_recovered").fetchone()[0],0)
        roster = self.store.out/"sector-members/885001.TI.json"
        changed = json.loads(roster.read_bytes())
        changed["members"] = [dict(code="600001.SH")]
        roster.write_text(json.dumps(changed))
        with redirect_stdout(StringIO()):
            recovery.recover(self.root, "2026-12-21", lambda _: self.fail("unexpected download"), ledger=self.ledger)
        self.assertEqual(self.ledger.open_keys("quote","stock_minute|"),[])
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*),min(total) FROM constituent_minutes WHERE day=?",
                                        (DAY,)).fetchone()[:], (240,4))
        self.assertFalse((self.root/"asset-research/pending-boards"/(DAY+".json")).exists())

    def test_no_expired_rows_or_missing_coverage_is_read_only(self):
        self.fixture()
        self.run_slot(lambda codes: [bar(c,t) for c in codes for t in recovery.MINUTES])
        with closing(self.store.db()) as db:
            db.execute("BEGIN IMMEDIATE")
            result = self.run_slot(lambda _: self.fail("duplicate request"),1)
        self.assertEqual(result["complete_stock_minutes"],4)

    def test_before_commit_cannot_resolve_and_a_locked_ledger_cannot_block_a_quote(self):
        self.fixture()
        def all_bars(codes):
            return [bar(c,t) for c in codes for t in recovery.MINUTES]
        with patch.object(recovery,"store_minutes",side_effect=sqlite3.OperationalError("busy")), \
                self.assertRaises(sqlite3.OperationalError):
            self.run_slot(all_bars)
        self.assertEqual(len(self.ledger.open_keys("quote","stock_minute|")),4)
        with patch.object(self.ledger,"observe",side_effect=sqlite3.OperationalError("busy")):
            report = self.run_slot(all_bars,1)
        self.assertEqual(report["last_run"]["ledger_deferred"],1)
        self.assertEqual(report["complete_stock_minutes"],4)
        self.run_slot(lambda _: self.fail("unnecessary request"),2)
        self.assertEqual(self.ledger.open_keys("quote","stock_minute|"),[])

    def test_midday_rejects_future_rows_and_conflicting_bars(self):
        self.fixture()
        result = self.run_slot(lambda codes: [bar(c,"13:04") for c in codes] + [
            bar(codes[0]),bar(codes[0],close=10)],morning_only=True)
        self.assertEqual(result["complete_stock_minutes"],0)
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM stock_history_minutes").fetchone()[0],0)
