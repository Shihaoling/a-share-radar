"""After-hours primary retries and verified, display-only index minutes."""
from datetime import datetime,timedelta
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

if sys.platform=="win32":
    raise unittest.SkipTest("the recovery worker uses POSIX locks")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import minute_recovery as minute
import index_minute_checks as checks


class ClosingIndexTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.fromisoformat("2026-12-21T21:36:00+08:00")
        self.day="2026-12-21"
        self.code="000032.SH"
        self.sym="sh000032"
        self.symbols={self.code:self.code}
        self.slots=minute.elapsed_minutes(self.day,self.now)
        self.labels=sorted(self.slots.expected|self.slots.bar_ends)
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(minute.SCHEMA+"""
            CREATE TABLE samples(id,minute,source_stamp,price,change_pct,PRIMARY KEY(id,minute));
        """)
        with self.db:
            self.db.executemany("INSERT INTO samples VALUES(?,?,?,?,NULL)",
                [(self.code,k,k+":04+08:00",110.003) for k in self.labels if k[-5:] not in ('10:02','10:03','14:59')])
            self.db.execute("INSERT INTO samples VALUES(?,?,?,100.004,NULL)",
                (self.code,"2026-12-18T15:00","2026-12-18T15:00:03+08:00"))
            self.db.execute("""INSERT INTO minute_recovery_tasks
                (day,id,code,outcome,attempts,no_progress,retry_at)
                VALUES(?,?,?,'no_new_minutes',9,9,?)""",(self.day,self.code,self.code,self.now.timestamp()+600))
            self.db.execute("INSERT INTO minute_recovery_last_response VALUES(?,?,?,0,0,0)",
                 (self.day,self.code,self.day+"T21:17:00+08:00"))
        quote=['']*36
        quote[0:5]=['1','上证能源','000032','110','100']
        quote[30]='20261221160857'
        quote[33:35]=['113.4','108.8']
        data=[k[-5:].replace(':','')+' 110.00 345 67123' for k in self.labels]
        self.row=dict(qt={self.sym:quote},data=dict(date="20261221",data=data))
        self.response=dict(code=0,data={self.sym:self.row})
        self.read=Mock(return_value=self.response)

    def fill(self):
        return checks.recover(self.db,self.now,self.symbols,self.slots,lambda:self.now,read=self.read)

    def test_primary_timing_does_not_skip_any_of_the_three_evening_checks(self):
        for start,end in (("16:04","19:03"),("19:03","20:03"),("20:34","21:03")):
            t=datetime.fromisoformat(self.day+"T"+start+":00+08:00")
            self.assertEqual((t+timedelta(seconds=minute.evening_delay(self.day,t,14400))).strftime("%H:%M"),end)
            self.assertEqual(minute.evening_delay(self.day,t,300),300)
            self.assertEqual(minute.evening_delay("2026-12-18",t,14400),14400)
        self.assertEqual(minute.evening_delay(self.day,self.now,14400),14400)

    def test_fills_only_absent_minutes_and_records_provider_without_touching_samples(self):
        self.db.execute("INSERT INTO minute_recovery VALUES(?,?,?,?,?,?)",
            (self.code,self.day+"T10:03",self.day+"T10:03:00+08:00",110.004,self.code,self.now.isoformat()))
        self.db.commit()
        before=self.db.execute("SELECT * FROM samples ORDER BY minute").fetchall()
        self.assertEqual(self.fill(),self.code)
        self.assertIsNone(self.fill())
        self.read.assert_called_once_with(self.sym)
        self.assertEqual(before,self.db.execute("SELECT * FROM samples ORDER BY minute").fetchall())
        self.assertEqual(len(minute.seen_minutes(self.db,self.code,self.day)),242)
        with TemporaryDirectory() as tmp:
            packet=minute.project(self.db,Path(tmp)/"minute.json",self.symbols,self.now,"waiting")
        self.assertEqual(packet['status'],'ready')
        self.assertEqual(packet['supplement_sources'][self.code],
                {self.day+"T10:02":"tencent",self.day+"T14:59":"tencent"})
        self.assertEqual([r[1] for r in packet['series'][self.code]],[110,110.004,110])
        self.assertEqual(self.db.execute("SELECT response_rows,valid_minutes FROM minute_recovery_last_response").fetchone(),(0,0))

    def test_waits_for_actual_empty_post_21_reply_and_never_forces_cooldown(self):
        self.now=self.now.replace(hour=20)
        self.assertIsNone(self.fill())
        self.now=self.now.replace(hour=21)
        for sql in ("UPDATE minute_recovery_tasks SET no_progress=2",
                    "UPDATE minute_recovery_tasks SET no_progress=9,outcome='rate_limited'",
                    "UPDATE minute_recovery_last_response SET response_rows=2",
                    "UPDATE minute_recovery_tasks SET outcome='no_new_minutes'",
                    "UPDATE minute_recovery_last_response SET response_rows=0,received_at='2026-12-21T20:10:00+08:00'"):
            self.db.execute(sql)
            self.assertIsNone(self.fill())
        self.read.assert_not_called()

    def test_date_ticker_outlier_duplicate_close_and_fresh_quotes_guard(self):
        original=json.dumps(self.response)
        for change in (
            lambda q,r:q.__setitem__(2,'000033'),lambda q,r:q.__setitem__(4,'105'),
            lambda q,r:q.__setitem__(30,'20261218160001'),lambda q,r:q.__setitem__(3,'109.99'),
            lambda q,r:r.update(date='20261218'),lambda q,r:r["data"].__setitem__(32,"1002 188"),
            lambda q,r:r['data'].__setitem__(110,'1201 110'),lambda q,r:r['data'].__setitem__(-1,'1500 111'),
            lambda q,r:r['data'].__setitem__(2,'0931 110'),lambda q,r:r['data'].__setitem__(3,'0933 NaN'),
            lambda q,r:r['data'].__setitem__(slice(4,96),[x[:5]+'112' for x in r['data'][4:96]])):
            res=json.loads(original)
            data=res['data'][self.sym]
            change(data["qt"][self.sym],data["data"])
            self.read.return_value=res
            self.assertIsNone(self.fill())
            self.db.execute("DELETE FROM index_minute_checks")
        self.assertEqual(self.read.call_count,11)
        self.assertFalse(self.db.execute("SELECT 1 FROM minute_recovery").fetchall())
        self.assertRaises(ValueError,checks.exchange_symbol,'000032.SZ')

    def test_true_opening_point_after_complete_bars_accepts_exact_primary_previous_close(self):
        self.now=self.now.replace(hour=17)
        prev="2026-12-18T15:00"
        with self.db:
            self.db.execute("DELETE FROM samples WHERE minute IN (?,?)",(prev,self.day+"T13:00"))
            for t in [prev,self.day+"T10:02",self.day+"T10:03",self.day+"T14:59"]:
                self.db.execute("INSERT INTO minute_recovery VALUES (?,?,?,?,?,?)",
                    (self.code,t,t+":00+08:00",100.004 if t==prev else 110.003,self.code,self.now.isoformat()))
            self.db.execute("UPDATE minute_recovery_tasks SET outcome='awaiting_opening'")
            self.db.execute("UPDATE minute_recovery_last_response SET response_rows=240,valid_minutes=240")
        self.assertIsNone(self.fill())  # receipt is required
        self.db.execute("INSERT INTO minute_recovery_full_bars VALUES(?,?,?)",(self.day,self.code,self.now.isoformat()))
        self.db.execute("INSERT INTO index_minute_sources VALUES (?,?,?,?)",(self.code,prev,'tencent',self.sym))
        self.assertIsNone(self.fill())  # secondary cannot corroborate itself
        self.read.assert_not_called()
        self.db.execute("DELETE FROM index_minute_sources")
        self.assertEqual(self.fill(),self.code)
        self.assertEqual(self.db.execute("SELECT minute,provider FROM index_minute_sources").fetchall(),
                         [(self.day+"T13:00","tencent")])
        self.assertEqual(self.db.execute("SELECT complete FROM minute_recovery_tasks").fetchone(),(1,))

    def test_secondary_limits_and_race_with_real_quote(self):
        self.read.side_effect=HTTPError("https://example.com/",429,"limited",{},None)
        self.assertIsNone(self.fill())
        self.now+=timedelta(minutes=70)
        self.assertIsNone(self.fill())
        self.assertEqual(self.read.call_count,1)
        self.db.execute("DELETE FROM index_minute_checks")
        def read(sym):
            stamp=self.day+"T10:02"
            self.db.execute("INSERT INTO samples VALUES(?,?,?,?,NULL)",(self.code,stamp,stamp+":42+08:00",109.98))
            self.db.commit()
            return self.response
        self.read.side_effect=read
        self.assertEqual(self.fill(),self.code)
        self.assertEqual(self.db.execute("select count(*) from minute_recovery").fetchone(),(2,))
        self.assertFalse(self.db.execute("select * from minute_recovery where minute like '%T10:02'").fetchall())
