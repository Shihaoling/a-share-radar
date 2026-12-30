"""Test idle admissions without starting a source service."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"deploy/tencent-preview")]
import stock_opportunities as spare
import relay_common
from pipeline.stock_api import _Failure

DAY="2026-12-30"
NOW=datetime.fromisoformat(DAY+"T10:01:52+08:00")
CODE="000001.SZ"



class RepairScheduling(unittest.TestCase):
    def setUp(self):
        import history_cadence
        self.guard=history_cadence.repair_turn
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.gate=root/"relay/rate-gate.json"
        self.stock=root/"asset-research/spare-repair.json"
        self.cash=root/"relay/capital-flows/history-progress.json"
        for f in (self.stock,self.cash):
            f.parent.mkdir(parents=True)
        self.now=NOW.replace(hour=16,minute=4,second=30)

    def test_release_reserves_the_gap_but_does_not_occupy_the_hour(self):
        t=self.now
        self.assertTrue(self.guard(t,self.gate))
        self.assertFalse(self.guard(t.replace(second=29),self.gate))
        self.assertTrue(self.guard(t.replace(second=24),self.gate,6))
        self.assertTrue(self.guard(t.replace(second=36),self.gate,flows=True))
        self.assertFalse(self.guard(t.replace(second=41),self.gate))
        self.assertTrue(self.guard(t.replace(hour=15,minute=52,second=31),self.gate))
        self.assertFalse(self.guard(t.replace(hour=19),self.gate))
        self.assertFalse(self.guard(t+timedelta(days=3),self.gate))
        self.stock.write_text('{"date":"2026-12-30","published":"16:04:37"}')
        self.assertFalse(self.guard(t,self.gate))

    def test_leave_one_repair_tick_only_while_needed(self):
        t=self.now.replace(minute=5,second=39)
        self.stock.write_text('{"date":"2026-12-29"}')
        self.assertFalse(self.guard(t,self.gate))
        self.stock.write_text('{"date":"2026-12-30"}')
        self.assertTrue(self.guard(t,self.gate))
        self.assertTrue(self.guard(t.replace(second=32),self.gate,6))
        for test in (t.replace(second=31),t.replace(second=46),t.replace(minute=18),
                     t.replace(minute=27),t.replace(hour=18,minute=45)):
            self.assertFalse(self.guard(test,self.gate))
        self.stock.write_text('{"date":"2026-12-30","pause":9999999999}')
        self.assertFalse(self.guard(t,self.gate))
        self.assertTrue(self.guard(self.now,self.gate))

    def test_no_self_deferral_or_stale_reservations(self):
        t=self.now.replace(second=9)
        for a in (44,60):
            self.cash.write_text('{"coverage":{"a":%d},"goal":60,"updated_at":"2026-12-30T16:03:04+08:00"}'%a)
            self.assertEqual(self.guard(t,self.gate),a<60)
            self.assertFalse(self.guard(t,self.gate,flows=True))
            self.assertFalse(self.guard(t+timedelta(minutes=1),self.gate))
            self.assertFalse(self.guard(t+timedelta(minutes=15),self.gate))

class Opportunities(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.db=sqlite3.connect(self.root/"research.sqlite3")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE chart_points(kind,code,day,minute,stamp,price,PRIMARY KEY(kind,code,day,minute));
            CREATE TABLE board_stock_bases(day,code,previous_close);
            CREATE TABLE watched(kind,code,stamp);
            CREATE TABLE receipts(tag TEXT PRIMARY KEY, retry);
        """)
        self.db.execute("INSERT INTO board_stock_bases VALUES(?,?,?)",(DAY,CODE,6))
        self.db.execute("INSERT INTO chart_points VALUES('stock',?,?,?,?,?)",
                        (CODE,DAY,DAY+"T09:31",DAY+"T09:31:24+08:00",6))
        self.db.commit()

    def test_released_slots_disjoint_from_other_sources(self):
        count=0
        for start in (NOW.replace(hour=9,minute=30),NOW.replace(hour=13,minute=0)):
            for i in range(120):
                at=start+timedelta(minutes=i)
                for second in (22,52):
                    t=at.replace(second=second)
                    lanes=([relay_common.collection_due(t), relay_common.collection_due(t,announcements=True),
                            t.minute%10 in (1,3,4,8,9)] if second==22 else [not i%2,t.minute==17])
                    self.assertEqual(sum(lanes)+bool(spare.slot(t)),1,t)
                    count+=bool(spare.slot(t))
                    self.assertIsNone(spare.slot(t+timedelta(seconds=2)))
        self.assertEqual(count,140)
        self.assertIsNone(spare.slot(NOW.replace(hour=12)))

    def test_no_overwriting_observations_or_future_or_conflicting_bars(self):
        def bar(t,v=10,c=CODE,d=DAY):
            return dict(ts_code=c,freq="1MIN",time=d+" "+t+":00",close=v)
        sample=[bar("09:31"),bar("09:32"),bar("09:33"),bar("09:33",7),bar("09:35",c="600000.SH"),
               bar("09:37",d="2026-12-29"),bar("10:02"),bar("09:22"),bar("09:48",float("nan")),
               dict(bar("09:49"),freq="5MIN")]
        self.assertEqual(spare.repair(self.db,CODE,NOW,sample),(2,1))
        self.assertEqual(spare.repair(self.db,CODE,NOW,sample),(2,0))
        self.assertEqual(self.db.execute("select price from chart_points order by stamp").fetchall(),[(6,),(10,)])

    def test_real_cooldown_never_retries_today(self):
        client=Mock()
        client.request_primary.side_effect=_Failure("api_denied",86400)
        state={}
        with patch.object(spare,"gate_state",return_value=(0,0,None)),patch.object(spare,"historical",return_value="daily"):
            with self.assertRaises(_Failure):
                spare.live(self.root,NOW,client,state)
            self.assertEqual(spare.live(self.root,NOW+timedelta(minutes=2),client,state),"daily")
            self.assertEqual(client.request_primary.call_count,1)
            self.assertGreaterEqual(state["pause"],NOW.timestamp()+86400)

    def test_close_recovery_waits_for_terminal_bar(self):
        client=Mock()
        at=NOW.replace(hour=15,minute=12,second=37)
        rows=[dict(ts_code=CODE,trade_time=DAY+" "+m+":00",close=8) for m in spare.stock.MINUTES]
        for sample,ready in (([],False),(rows[:-1],False),(rows,True)):
            client.request_primary.return_value=sample
            self.assertEqual(spare.publication(self.root,at,client)[1],ready)

    def test_prior_receipt_avoids_duplicates(self):
        job=spare.archive_job(self.db,NOW,[CODE])
        self.assertEqual((job.feed,job.last),("daily","2026-12-29"))
        self.db.execute("insert into receipts values(?,?)",(job.key(),NOW.timestamp()+3600))
        second=spare.archive_job(self.db,NOW,[CODE])
        self.assertEqual(second.feed,"daily_basic")

    def test_complete_returned_schema_and_alternate_time_field(self):
        c=spare.SpareClient(NOW)
        for stamp in ("time","trade_time"):
            fields=["ts_code",stamp,"close","vol","amount"]
            row=[CODE,DAY+" 09:32:00",10,253,2530]
            r=c.decode_rows(dict(code=0,data=dict(fields=fields,items=[row])),spare.LIVE,primary=True)
            self.assertEqual(spare.completed(r,CODE,NOW),{(CODE,"09:32"):10})
        with self.assertRaises(_Failure):
            c.decode_rows(dict(code=0,data=dict(fields=["price"],items=[[1]])),spare.LIVE,primary=True)
        with self.assertRaises(_Failure):
            c.decode_rows(dict(code=2002),spare.LIVE,primary=True)

    def test_after_hours_wait_for_the_release_then_yield_the_slots(self):
        root=self.root/"asset-research"
        root.mkdir()
        path=root/"spare-repair.json"
        scheduled=NOW.replace(hour=16,minute=4,second=36)
        extra=scheduled.replace(second=44)
        self.assertTrue(spare.publication_slot(scheduled))
        self.assertIsNone(spare.slot(scheduled))
        self.assertTrue(spare.slot(extra))
        self.assertFalse(spare.publication_slot(extra))
        for at in (extra.replace(minute=18),extra.replace(minute=27),extra.replace(hour=18,minute=45),
                   extra.replace(hour=19),extra.replace(minute=40,second=4),extra.replace(second=46)):
            self.assertIsNone(spare.slot(at))
        with patch.object(spare,"primary_token",return_value=True),patch.object(spare,"live") as live, \
                patch.object(spare,"publication",side_effect=[_Failure("collector_busy",deferred=True),
                    ("publication 15:00 0",False),("publication 15:00 961",True)]) as probe:
            live.return_value="awaiting_history"
            self.assertTrue(spare.dispatch(self.root,scheduled))
            self.assertTrue(spare.read_packet(path).get("pending_check"))
            self.assertTrue(spare.dispatch(self.root,extra))
            self.assertNotIn("pending_check",spare.read_packet(path))
            self.assertTrue(spare.dispatch(self.root,extra+timedelta(minutes=1)))
            self.assertEqual(live.call_count,1)
            self.assertFalse(spare.dispatch(self.root,scheduled+timedelta(minutes=10)))
            self.assertTrue(spare.dispatch(self.root,extra+timedelta(minutes=10)))
            self.assertEqual(probe.call_count,3)
            self.assertEqual(live.call_count,1)
            self.assertTrue(spare.read_packet(path).get("published"))

    def test_published_sweep_resumes_only_due_symbols_on_the_existing_check(self):
        root=self.root/"asset-research"
        root.mkdir()
        t=NOW.replace(hour=16,minute=44,second=36)
        db=sqlite3.connect(root/"research.sqlite3")
        self.addCleanup(db.close)
        db.executescript(spare.stock.SCHEMA+"CREATE TABLE board_stock_bases(day,code,previous_close);")
        db.execute("INSERT INTO board_stock_bases VALUES(?,?,?)",(DAY,CODE,7))
        db.commit()
        spare.publish(root/"spare-repair.json",dict(date=DAY,published=NOW.replace(hour=16).isoformat()))
        with patch.object(spare,"primary_token",return_value="test"),patch.object(spare,"publication") as probe:
            self.assertTrue(spare.dispatch(self.root,t.replace(second=44)))
            self.assertFalse(spare.dispatch(self.root,t))
            for retry,coverage,skip in ((20,30,True),(-1,80,False),(-1,240,True)):
                db.execute("INSERT OR REPLACE INTO stock_history_jobs VALUES(?,?,?,?,?,?)",
                           (DAY,CODE,0,t.timestamp()+retry,coverage,"sample"))
                db.commit()
                self.assertEqual(spare.dispatch(self.root,t),skip)
            db.execute("DELETE FROM stock_history_jobs")
            db.commit()
            spare.publish(root/"evening-stock-suspensions.json",dict(trade_date=DAY,codes=[CODE]))
            self.assertTrue(spare.dispatch(self.root,t))
            probe.assert_not_called()

    def test_one_retry_only_and_never_bypass_backoff(self):
        root=self.root/"asset-research"
        root.mkdir()
        path=root/"spare-repair.json"
        scheduled=NOW.replace(hour=15,minute=32,second=37)
        extra=scheduled.replace(second=44)
        with patch.object(spare,"primary_token",return_value=True),patch.object(spare,"live",return_value="ok") as live, \
                patch.object(spare,"publication",side_effect=[_Failure("relay_busy",deferred=True),
                    _Failure("relay_busy",deferred=True),_Failure("rate_limited",1200)]) as probe:
            for at in (scheduled,extra,extra+timedelta(minutes=1),scheduled+timedelta(minutes=20),extra+timedelta(minutes=20)):
                self.assertTrue(spare.dispatch(self.root,at))
            self.assertNotIn("pending_check",spare.read_packet(path))
            self.assertEqual(probe.call_count,3)
            self.assertEqual(live.call_count,2)

    def test_recent_selection_rotates_beyond_thirty_and_skips_spent_slots(self):
        self.db.executemany("INSERT INTO watched VALUES('stock',?,?)",[
            (f"60{i:04}.SH",NOW.timestamp()-i) for i in range(90)])
        s={}
        visited=set()
        for i in range(4):
            codes,watch=spare.candidates(self.db,NOW,s)
            self.assertIn("600000.SH",watch)
            visited.update(watch)
        self.assertEqual(len(visited),90)
        after=NOW.replace(hour=15,minute=43,second=44)
        s={"checked":{CODE:NOW.timestamp()}}
        self.assertIsNone(spare.choose(self.db,after,[CODE],set(),s))
        self.assertEqual(spare.choose(self.db,after,[CODE],set(),{}),CODE)

    def test_lock_and_preemption(self):
        with patch.dict(spare.os.environ,{"RADAR_SERVICE_GATE_FILE":str(self.root/"gate.json")}), \
             patch.object(spare,"reserve_request",return_value=(0,0,None,17)) as m, \
             patch.object(spare,"shanghai_now",return_value=NOW+timedelta(seconds=5)) as clock:
            client=spare.SpareClient(NOW)
            with self.assertRaises(_Failure):
                client.reserve("daily",{})
            self.assertFalse(m.called)
            clock.return_value=NOW
            self.assertEqual(client.reserve("daily",{}),17)
            self.assertEqual(m.call_count,1)
