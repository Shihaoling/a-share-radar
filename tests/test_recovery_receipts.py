"""Confirm dated receipts remain useful after restarts and manual rechecks."""
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"deploy/tencent-preview")]
import recovery_receipts as receipts
from recovery_priority import GapLedger
from relay_quotes import publish
import market_gap_recovery as sweep
from request_usage import recovery_runs
from research_assistant import chat, parse_request

DAY = "2026-12-18"
BASE = datetime.fromisoformat(DAY+"T19:00:26+08:00")
NOW = datetime.fromisoformat("2026-12-20T10:00:00+08:00")


class RecoveryReceipts(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root/"asset-research"
        self.folder.mkdir()

    def test_next_timer_across_holidays_and_timezones(self):
        self.assertEqual(receipts.next_window(BASE),DAY+"T20:00:23+08:00")
        self.assertEqual(receipts.next_window(datetime.fromisoformat("2026-12-18T12:00:22+00:00")),
                         DAY+"T20:00:23+08:00")
        for now in (BASE+timedelta(hours=2),NOW):
            self.assertEqual(receipts.next_window(now),"2026-12-21T19:00:23+08:00")

    def test_scheduled_failure_does_not_get_rewritten_by_manual_success(self):
        with patch.object(sweep,"_daily",side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.Error):
                sweep.run(self.root,{},DAY,BASE,object(),scheduled=True)
        with patch.object(sweep,"_daily",return_value={"daily":{"ths":{"missing":["884253.TI"]}}}):
            sweep.run(self.root,{},DAY,BASE+timedelta(minutes=2),None)
            sweep.run(self.root,{},DAY,BASE+timedelta(minutes=4),object(),scheduled=True)
            sweep.run(self.root,{},DAY,BASE+timedelta(hours=1),object(),scheduled=True)
        row = receipts.schedule(self.folder,now=NOW.timestamp())[0]["slots"]
        self.assertEqual(row["19"]["status"],"failed")
        self.assertEqual(row["19"]["issues"],{"sweep":"database_busy"})
        self.assertEqual(row["20"]["missing"],1)
        self.assertEqual(row["20"]["status"],"ready")
        self.assertNotIn("database is locked",json.dumps(row))

    def test_slot_timeout_first_attempt_and_legacy_status_are_separate(self):
        source = [
            dict(at=BASE.isoformat(),status="running"),
            dict(at=(BASE+timedelta(hours=1)).isoformat(),status="exited",origin="journal",
                 finished_at=(BASE+timedelta(hours=1,seconds=17)).isoformat(),missing=20,raw="private"),
            dict(at=(BASE+timedelta(hours=2)).isoformat(),status="unknown",issues={"sweep":"private"}),
            dict(at="2026-12-20T19:00:31+08:00",status="ready"),
            dict(at="2026-12-16T21:00:26",status="exited",origin="journal")]
        publish(self.folder/receipts.SLOTS,source)
        windows = receipts.schedule(self.folder,now=NOW.timestamp())
        slots=windows[0]["slots"]
        self.assertEqual(len(windows),1)
        self.assertEqual(set(slots),{"19","20"})
        self.assertEqual(slots["19"]["status"],"interrupted")
        self.assertEqual(slots["20"]["seconds"],17)
        self.assertNotIn("missing",slots["20"])
        self.assertNotIn("private",json.dumps(windows))

    def board_report(self):
        codes=["884253.TI","886109.TI"]
        report={"trade_date":DAY,
                "checks":[dict(at=BASE.isoformat(),suspensions=0,exact=0,daily={"ths":dict(new=0,missing=2)})],
                "daily":{"ths":{"missing":codes}},
                "gap_details":{codes[0]:dict(estimate_points=0,history="no_history",raw="private"),
                               codes[1]:dict(estimate_points=242,history="older",last_daily="2026-10-09",
                                             last_exact=BASE.isoformat()),
                               "secret":dict(history="no_history")}}
        publish(self.folder/"evening-gap-report.json",report)
        with closing(sqlite3.connect(self.folder/"research.sqlite3")) as db,db:
            db.execute("CREATE TABLE assets(kind,code,name,PRIMARY KEY(kind,code))")
            db.executemany("INSERT INTO assets VALUES('sector',?,?)",
                           [(codes[0],"其他银行"),(codes[1],"行业Ⅳ(A股)")])
        ledger=GapLedger(state=self.root)
        ledger.observe("quote",["daily|"+day+"|"+code for day in
                                ("2026-12-17",DAY,"2026-12-19","2026-12-21") for code in codes],now=BASE)
        return ledger

    def test_board_scope_ignores_later_dates_and_post_sweep_settlements(self):
        ledger = self.board_report()
        snapshot = recovery_runs(self.root)
        self.assertEqual(snapshot["boards_pending"],2)
        self.assertEqual([r["name"] for r in snapshot["boards"]],["其他银行","行业Ⅳ(A股)"])
        self.assertEqual([r["open_days"] for r in snapshot["boards"]],[2,2])
        self.assertNotIn("private",json.dumps(snapshot))
        ledger.resolve("quote",["daily|"+DAY+"|884253.TI"],now=BASE+timedelta(minutes=5))
        with patch("request_usage.time.time",return_value=NOW.timestamp()):
            after = recovery_runs(self.root)
        self.assertEqual(after["boards_pending"],1)
        self.assertEqual(after["checks"][-1]["missing"],2)
        self.assertEqual(after["boards"][0]["code"],"886109.TI")

    def test_verified_console_only_reports_a_selected_symbol_or_actual_hour(self):
        self.board_report()
        data=recovery_runs(self.root)
        data["windows"]=[dict(day=DAY,slots={"19":dict(status="failed",issues={"sweep":"database_busy"}),
                                              "20":{"status":"partial"},"21":{"status":"ready"}})]
        def ask(q,allowed=True):
            events=[]
            packet=parse_request(json.dumps(dict(question=q,page_context={"page":"admin"})).encode())
            chat(packet,"stub",lambda kind,**kw:events.append(kw),now=NOW,
                 read_console=lambda:{"relay":{"recovery_runs":data}} if allowed else None,
                 model=lambda *a,**kw:self.fail("no private operations data should reach the model"))
            return events[-1]
        answer=ask("周五晚上7、8、9点盘后补采为什么失败？")["answer"]
        for word in (DAY,"19 点失败","写锁","20 点部分完成","21 点核对完成"):
            self.assertIn(word,answer)
        only=ask("12月18日20点盘后补采怎么样？")["answer"]
        self.assertIn("20 点部分完成",only)
        self.assertNotIn("19 点",only)
        self.assertIn("其他银行",ask("同花顺板块日线缺口还有多少")["answer"])
        self.assertIn("2 个交易日",ask("884253.TI的补采进度")["answer"])
        self.assertIn("无法仅凭此确认",ask("885959.TI的日线缺口")["answer"])
        guest=ask("884253.TI的补采进度",False)
        self.assertFalse(guest["sources"])
        self.assertNotIn("其他银行",guest["answer"])
