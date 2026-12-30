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
