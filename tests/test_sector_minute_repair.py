"""Observed ticks, primary minute bars and certified daily prices are distinct."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if sys.platform == "win32":
    raise unittest.SkipTest("The cloud directory uses POSIX file locking")

DEPLOY=Path(__file__).resolve().parents[1]/"deploy/tencent-preview"
with patch.object(sys,"path",[str(DEPLOY),*sys.path]):
    import minute_recovery as recovery
    import sector_minute_repair as repair
    from relay_quotes import publish
    from sector_quotes import SectorFeed, publish_sector_closes

DAY="2026-12-21"
NOW=datetime.fromisoformat(DAY+"T20:24:55+08:00")
A,B="980018.SZ","399901.SZ"


class DirectoryMinutes(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        (self.root/"relay").mkdir()
        self.out=self.root/"quote-output"
        self.feed=SectorFeed(self.root/"relay",self.out,{c:c for c in (A,B)},publish)
        self.window=recovery.elapsed_minutes(DAY,NOW)
        self.quotes=[]
        self.bars=[]
        for code,price in ((A,100.),(B,200.)):
            for key in sorted(self.window.bar_ends | self.window.expected):
                if not key.endswith("13:00"):
                    self.bars.append({"ts_code":code,"trade_time":key.replace("T"," ")+":00","close":price})
                if key.endswith("10:04") or (code==A and key[11:]>"14:57"):
                    continue
                self.quotes.append(dict(id=code,price=price+.01,quote_date=DAY,change_pct=1.2,
                                         quote_timestamp=key+":07+08:00",timestamp_quality="source_reported"))
        self.feed.update(None,set(),self.quotes,NOW)
        self.calls=[]
    def read(self,code):
        return json.loads((self.out/"sector-intraday"/(code+".json")).read_bytes())
    def step(self,rows=None,now=NOW,callback=None):
        def request(params):
            self.calls.append(params)
            if callback:
                callback()
            return self.bars if rows is None else rows
        return repair.step(self.root,self.feed.codes,publish,recovery.elapsed_minutes,lambda:now,request)
    def test_two_codes_one_request_fill_only_gaps_then_stop(self):
        original=dict(self.read(A)["points"])
        result=self.step()
        self.assertEqual(result,dict(session=DAY,requested=2,verified=2,added=5))
        self.assertEqual(self.calls[0]["ts_code"],A+","+B)
        self.assertLessEqual(self.calls[0]["limit"],8000)
        q=self.read(A)
        self.assertEqual(len(q["points"]),242)
        self.assertEqual(q["points"][-1],[DAY+"T15:00:00+08:00",100])
        self.assertEqual(q["recovery_source"],"idx_mins")
        self.assertTrue(dict(q["points"]).items() >= original.items())
        self.assertNotIn(DAY+"T13:00",q["recovered_minutes"])
        self.assertEqual(self.read(B)["recovered_minutes"],[DAY+"T10:04"])
        self.assertIsNone(self.step())
        with closing(sqlite3.connect(self.feed.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM samples").fetchone()[0],479)
            self.assertEqual(db.execute("SELECT count(*) FROM sector_recovery").fetchone()[0],5)
        self.assertEqual(len(self.calls),1)
    def test_delayed_observation_takes_priority_and_survives_restart(self):
        self.step()
        changed=dict(self.quotes[0],quote_timestamp=DAY+"T10:04:39+08:00",price=100.02)
        self.feed.update(None,set(),[changed],NOW)
        again=SectorFeed(self.root/"relay",self.out,self.feed.codes,publish)
        again.update(None,set(),[],NOW)
        q=self.read(A)
        self.assertEqual(len(q["points"]),242)
        self.assertNotIn(DAY+"T10:04",q["recovered_minutes"])
        self.assertEqual(dict(q["points"])[changed["quote_timestamp"]],100.02)
    def test_conflicts_wrong_day_and_wrong_curve_do_not_cross_codes(self):
        self.step([dict(r,close=101.) if r["ts_code"]==A else r for r in self.bars]+[
            {"ts_code":B,"trade_time":DAY+" 10:04:00","close":213.},
            {"ts_code":B,"trade_time":"2026-12-18 10:04:00","close":200.}])
        for code in (A,B):
            self.assertNotIn("recovered_minutes",self.read(code))
        self.assertIsNone(self.step())
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.step(now=NOW.replace(hour=21))["verified"],2)
    def test_evening_only_and_cannot_publish_to_new_session(self):
        self.assertIsNone(self.step(now=NOW.replace(hour=14)))
        self.assertIsNone(self.step(now=NOW.replace(hour=21,minute=0)))
        self.assertEqual(self.calls,[])
        def rollover():
            self.feed.update(None,set(),[],NOW.replace(day=22,hour=9))
        self.assertIsNone(self.step(now=NOW.replace(day=22,hour=1),callback=rollover))
        self.assertEqual(self.read(A)["trade_date"],"2026-12-22")
        self.assertEqual(self.read(A)["points"],[])
    def test_missing_thirteen_oclock_not_fabricated(self):
        with closing(sqlite3.connect(self.feed.database)) as db, db:
            db.execute("DELETE FROM samples WHERE id=? AND minute=?",(A,DAY+"T13:00"))
        self.step()
        self.assertEqual(len(self.read(A)["points"]),241)
        self.assertIsNone(self.step())
        self.assertEqual(len(self.calls),1)
    def test_closed_day_is_separate_from_last_observation(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source)")
            db.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?)",[
                ("sector",A,DAY,100.03,100,.03,"index_daily"),("sector",B,DAY,200.,190,4.,"estimate")])
            self.assertEqual(publish_sector_closes(db,self.root,DAY,NOW,self.feed.codes,publish),1)
            db.execute("UPDATE bars SET source='index_daily' WHERE code=?",(B,))
            self.assertEqual(publish_sector_closes(db,self.root,DAY,NOW,self.feed.codes,publish),1)
        q={r["id"]:r for r in json.loads((self.out/"sector-quotes.json").read_bytes())["sectors"]}
        self.assertEqual(q[A]["daily_quote"]["price"],100.03)
        self.assertEqual(q[A]["price"],100.01)
        self.assertNotIn("daily_quote",q[B])

    def test_overnight_session_keeps_its_own_date_including_new_bars(self):
        pre=NOW.replace(day=22,hour=1)
        self.feed.update(None,set(),[],pre)
        self.assertEqual(self.step(now=pre)["added"],5)
        q=self.read(A)
        self.assertEqual(q["trade_date"],"2026-12-22")
        self.assertEqual(q["points"],[])
        self.assertEqual(q["previous_session"]["trade_date"],DAY)
        self.assertEqual(len(q["previous_session"]["points"]),242)

    def test_advance_hint_never_makes_a_reference_call_or_bypasses_cooldown(self):
        from contextlib import ExitStack
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(recovery.SCHEMA)
        now=NOW.replace(hour=0,minute=5,second=55)
        with ExitStack() as stack:
            for name,value in dict(STATE=self.root,SOURCE=self.root/"dashboard.json",credential_matches=lambda _:True).items():
                stack.enter_context(patch.object(recovery,name,value))
            client=stack.enter_context(patch.object(recovery,"DirectoryClient"))
            stack.enter_context(patch.object(repair,"step",return_value=None))
            gate=stack.enter_context(patch.object(recovery,"gate_state",return_value=(90,0,"cooldown")))
            due=stack.enter_context(patch.object(recovery.market_clock,"history_due",return_value=None))
            path=self.root/"relay/sector-minute-window.json"
            recovery.fill_directory(db,"stub",lambda:now)
            self.assertFalse(path.exists())
            gate.return_value=(0,0,"")
            recovery.fill_directory(db,"stub",lambda:now)
            self.assertFalse(path.exists())
            due.return_value=("399107.SZ",["2026-12-22"],["2026-12-22"])
            recovery.fill_directory(db,"stub",lambda:now)
            self.assertEqual(json.loads(path.read_bytes())["pending_at"],now.timestamp())
            client.assert_not_called()

    def test_worker_shares_index_budget_and_sets_a_short_directory_marker(self):
        from contextlib import ExitStack
        publish(self.root/"sector-catalog.json",{"schema_version":1,"items":[{"code":A},{"code":B}]})
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(recovery.SCHEMA)
        with ExitStack() as stack:
            for name,value in dict(STATE=self.root,SOURCE=self.root/"dashboard.json",credential_matches=lambda _:True,
                                   gate_state=lambda _: (0,0,"")).items():
                stack.enter_context(patch.object(recovery,name,value))
            client=stack.enter_context(patch.object(recovery,"DirectoryClient"))
            client.return_value.last=recovery.time.monotonic()
            client.return_value.request_primary.return_value=self.bars
            recovery.fill_directory(db,"stub",lambda:NOW)
            client.return_value.request_primary.assert_called_once()
            self.assertEqual(client.return_value.request_primary.call_args.args[0],"idx_mins")
            self.assertEqual(json.loads((self.root/"relay/sector-minute-window.json").read_bytes())["pending_at"],NOW.timestamp())
            self.assertGreater(float(recovery.meta(db,"next_request")),NOW.timestamp()+57)
            recovery.fill_directory(db,"stub",lambda:NOW)
            client.return_value.request_primary.assert_called_once()
            self.assertEqual(len(self.read(A)["points"]),242)

    def test_transport_failure_moves_beyond_one_batch_and_splits_retries(self):
        def fail():
            raise repair._Failure("transport_error",60)
        with self.assertRaises(repair._Failure):
            self.step(callback=fail)
        self.assertIsNone(self.step())
        self.assertEqual(self.calls[0]["ts_code"],A+","+B)
        with patch.object(repair,"BATCH",2):
            result=self.step(now=NOW.replace(minute=28))
        self.assertEqual(self.calls[-1]["ts_code"],A)
        self.assertEqual(result["verified"],1)
        self.assertEqual(self.step(now=NOW.replace(minute=30))["verified"],1)
        self.assertEqual(self.calls[-1]["ts_code"],B)

    def test_busy_gate_has_no_receipt_and_no_backoff(self):
        def fail():
            raise repair._Failure("relay_busy",deferred=True)
        with self.assertRaises(repair._Failure):
            self.step(callback=fail)
        self.assertEqual(self.step()["verified"],2)
