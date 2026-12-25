"""ETF minute chart: true timestamps, source arbitration and day changes."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cycle_collect as c
import etf_minutes as m
from pipeline.calendar import shanghai_now
from pipeline.stock_api import _Failure

CODE="513050.SH"
DAY="2026-12-21"


def at(clock,day=DAY):
    return shanghai_now(datetime.fromisoformat(day+"T"+clock))


def snapshot(clock="15:00:01",day=DAY,px=.881,source=2):
    q=dict(price=px,pre_close=.854,as_of=at(clock,day).isoformat())
    return dict(trade_date=day,source="rt_etf_k",
                items={CODE:dict(quote=q,source=m.SOURCES[source])})


def bar(clock,px=.881):
    return dict(ts_code=CODE,trade_time=DAY+" "+clock,close=px,high=px+.002,low=px-.002)


class EtfMinutes(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        (self.root/"relay").mkdir()
        self.end=at("17:35:10")

    def put(self,*args,**kwargs):
        return m.record(snapshot(*args,**kwargs),self.end,state=self.root)

    def get(self,now=None):
        return m.packet(CODE,now or self.end,state=self.root)

    def test_primary_points_supersede_observations_and_older_times_never_replace_newer(self):
        self.assertIsNone(m.packet("00700.HK",self.end,state=self.root))
        self.assertFalse(self.get()["points"])
        self.assertFalse((self.root/"relay"/m.FILE).exists())
        self.assertEqual(self.put("13:07:35",source=1),1)
        self.put("13:07:27",px=.865)
        self.put("13:07:24",px=.868)
        self.put("13:07:37",source=1)
        self.put("13:08:04",source=1)
        self.assertFalse(self.put("13:08:04",source=1))
        self.assertEqual(self.get()["previous_close"],.854)
        self.assertEqual(self.get()["points"],[["13:07:27",.865,"rt_etf_k"],["13:08:04",.881,"tencent"]])
        self.assertEqual(len(self.get(at("13:08:02"))["points"]),1)

    def test_breaks_and_stale_quotes_not_remapped_to_current_clock(self):
        for stamp in ("09:29:59","11:31:00","12:50:45","15:01:00","17:36:00"):
            self.assertFalse(self.put(stamp))
        self.assertFalse(self.put(day="2026-12-18"))
        self.assertFalse(self.put(px=0))
        self.assertFalse(self.put(px=float("inf")))
        self.put("11:30:19")
        self.put("13:00:10")
        self.put("15:00:01")
        self.assertEqual([p[0] for p in self.get()["points"]],["11:30:19","13:00:10","15:00:01"])
        self.assertEqual(len(self.get(at("09:14","2026-12-22"))["points"]),3)
        self.assertFalse(self.get(at("09:30","2026-12-22"))["points"])
        self.assertEqual(m.session_day(at("16:55","2026-12-20")),"2026-12-18")
        self.assertIsNone(m.session_day(at("09:31","2099-01-15")))

    def test_historical_bar_controls_and_exact_time(self):
        self.put("13:01:23",px=.879)
        rows=[bar("15:00:00"),bar("13:01:00",.875)]
        self.assertEqual(m.archive(CODE,DAY,rows,snapshot(),self.end,state=self.root),2)
        self.put("13:01:55",px=.885)
        self.assertEqual(self.get()["points"],[["13:01:00",.875,m.API],["15:00:00",.881,m.API]])
        for invalid in ([bar("15:00:00",.889)],[bar("11:00:00")],
                        rows+[bar("13:01:00",.877)],rows+[bar("12:30:00")],
                        rows+[dict(rows[0],ts_code="159915.SZ")],
                        rows+[dict(rows[0],trade_time="2026-12-18 15:00:00")]):
            with self.assertRaises(_Failure):
                m.archive(CODE,DAY,invalid,snapshot(),self.end,state=self.root)
        self.assertEqual(len(self.get()["points"]),2)
        with self.assertRaises(_Failure):
            m.archive(CODE,DAY,rows,snapshot(),at("15:01"),state=self.root)

    def test_opening_halt_requires_the_right_notice_day_and_consistent_trades(self):
        code="159941.SZ"
        def read(clock="17:30",day=DAY):
            return m.packet(code,at(clock,day),state=self.root)
        self.assertNotIn("resumed_at",read())
        m.save([(DAY,631,code,0,1.54,1.5,3),(DAY,631,CODE,0,1.54,1.5,3)],self.root)
        self.assertEqual(read()["resumed_at"],"10:30")
        self.assertIn("www.gffunds.com.cn",read()["notice_url"])
        self.assertEqual(read()["points"],[["10:31:00",1.54,"etf_mins"]])
        self.assertNotIn("resumed_at",self.get())
        self.assertNotIn("resumed_at",read("10:30"))
        self.assertEqual(read("09:25","2026-12-22")["resumed_at"],"10:30")
        m.save([("2026-12-22",631,code,0,1.54,1.5,3),(DAY,599,code,0,1.54,1.5,2)],self.root)
        self.assertNotIn("resumed_at",read(day="2026-12-22"))
        self.assertNotIn("notice_url",read())

    def test_bounded_maintenance_and_failure_isolation(self):
        for d in ("2026-12-16","2026-12-17","2026-12-18",DAY):
            m.record(snapshot("14:30",d),at("17:00",d),state=self.root)
        m.trim(self.end,state=self.root)
        self.assertFalse(self.get(at("17:00","2026-12-16"))["points"])
        for d in ("2026-12-17","2026-12-18",DAY):
            self.assertTrue(self.get(at("17:00",d))["points"])
        with patch.object(m,"connect",side_effect=sqlite3.OperationalError):
            self.assertEqual(self.put(),0)

    def test_viewed_shares_never_use_otc_minutes_and_preserve_core_budget(self):
        reference=snapshot()
        viewed=[("fund_daily",CODE),("fund_nav","000198.OF")]
        for i in range(5):
            code=f"15901{i}.SZ"
            viewed.append(("fund_daily",code))
            reference["items"][code]=reference["items"][CODE]
        expected=[CODE,"159010.SZ","159011.SZ","159012.SZ","159013.SZ"]
        self.assertEqual([j.symbol for j in c.etf_jobs(self.end,reference,viewed)],expected)
        self.assertFalse(list(c.etf_jobs(at("11:00"),reference,viewed)))

    def test_idle_job_is_a_single_selected_day_outside_live_trading(self):
        self.assertFalse(list(c.etf_jobs(at("11:00"),snapshot())))
        self.assertFalse(list(c.etf_jobs(self.end,snapshot(day="2026-12-18"))))
        self.assertFalse(list(c.etf_jobs(self.end,snapshot("14:59:59"))))
        job,=list(c.etf_jobs(self.end,snapshot()))
        self.assertEqual(job.params(),dict(ts_code=CODE,freq="1min",start_date=DAY+" 09:30:00",
                                           end_date=DAY+" 15:00:00"))
        with closing(sqlite3.connect(":memory:")) as db, patch.object(c,"read_packet",return_value=snapshot()), \
                patch.object(m,"archive",return_value=241) as store:
            c.setup(db)
            self.assertEqual(c.store(db,job,[bar("15:00:00")],self.end),241)
            store.assert_called_once()
            self.assertEqual(db.execute("SELECT count,status FROM receipts").fetchone(),(241,"ok"))
