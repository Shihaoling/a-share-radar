"""Minute books are lazy, price-only, timestamp checked and independent of raw expiry."""
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json,sqlite3,sys,tempfile,unittest,zlib
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
import stock_minute_books as m

NOW=shanghai_now(datetime(2026,12,31,19,7))
DAY="2026-12-31"
CODE="600519.SH"


class Archive(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.src=self.root/"asset-research/research.sqlite3"
        self.out=self.src.parent/m.FOLDER
        self.src.parent.mkdir()
        self.prices=[12.0+i/100 for i in range(240)]
        with closing(sqlite3.connect(self.src)) as db,db:
            db.executescript("""
                CREATE TABLE coverage(kind,day,complete,rows);
                CREATE TABLE bars(kind,code,day,close,pre_close,PRIMARY KEY(kind,code,day));
                CREATE TABLE stock_history_minutes(day,code,minute,close,PRIMARY KEY(day,code,minute));
                CREATE TABLE stock_history_jobs(day,code,attempted,coverage,outcome,PRIMARY KEY(day,code));
            """)
            db.execute("INSERT INTO coverage VALUES('stock',?,1,1)",(DAY,))
            db.execute("INSERT INTO bars VALUES('stock',?,?,?,?)",(CODE,DAY,self.prices[-1],11.96))
            db.execute("INSERT INTO stock_history_jobs VALUES(?,?,?,240,'complete')",(DAY,CODE,1))
            db.executemany("INSERT INTO stock_history_minutes VALUES(?,?,?,?)",(
                 (DAY,CODE,t,v) for t,v in zip((*m.EXPECTED,"09:30","13:00"),[*self.prices,12.41,33.01])))
    def sql(self,cmd,args=()):
        with closing(sqlite3.connect(self.src)) as db,db:
            db.execute(cmd,args)
    def build(self):
        info=m.build_one(self.src,self.out,DAY,NOW)
        m.reconcile(self.out,NOW)
        return info
    def query(self,query="view=minutes&day="+DAY,code=CODE,now=NOW):
        return m.response(self.root,code,query,now)
    def test_lossless_opening_lunch_and_source_retirement(self):
        info=self.build()
        self.assertEqual((info["stocks"],info["minutes"]),(1,240))
        self.assertIsNone(self.build())
        self.assertEqual(self.query("view=minutes")["sessions"],[DAY])
        self.assertNotIn("signature",self.query("view=minutes"))
        self.sql("DELETE FROM stock_history_minutes")
        self.sql("DELETE FROM stock_history_jobs")
        record=self.query()
        self.assertEqual((record["previous_close"],record["opening"]),(11.96,12.41))
        self.assertEqual(record["prices"],self.prices)
        self.assertEqual(m.EXPECTED[119:121],("11:30","13:01"))
        self.assertEqual(self.query(code="000656.SZ")["status"],"no_verified_series")
    def test_failure_never_overwrites_complete_book(self):
        self.build()
        self.sql("UPDATE stock_history_jobs SET attempted=5")
        self.sql("UPDATE bars SET close=7")
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(self.query()["prices"],self.prices)
        self.assertFalse(list(self.out.glob(".seal-*")))
    def test_guard_unknown_codes_clock_and_foreign_route(self):
        self.build()
        for code in ("../600519.SH","00000.HK","006327.OF","600519.SH ","0",None):
            self.assertIsNone(self.query(code=code))
        for query in ("view=minutes&day=2026-12-30","view=minutes&day=../archive","view=minutes&day=2026-12-31&x=1",
                      "view=minutes&day=2026-02-30","view=minutes&day=2026-12-31&day=2026-12-31"):
            self.assertIsNone(self.query(query=query))
        self.assertEqual(self.query("view=minutes",now=NOW.replace(hour=14))["sessions"],[])
        self.assertIsNone(self.query(now=NOW.replace(hour=11)))
    def test_incomplete_session_not_backfilled_or_interpolated(self):
        self.sql("DELETE FROM stock_history_minutes WHERE minute='11:30'")
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(self.query("view=minutes")["sessions"],[])
    def test_never_use_a_provisional_daily_close(self):
        self.sql("UPDATE coverage SET complete=0")
        self.assertIsNone(self.build())
        self.assertIsNone(self.query())
    def test_no_untrusted_bytes_or_wrong_key(self):
        self.build()
        with closing(sqlite3.connect(self.out/(DAY+".sqlite3"))) as db,db:
            db.execute("UPDATE instrument SET checksum='invalid'")
        self.assertEqual(self.query()["status"],"no_verified_series")
        for payload in ([11,12,3,*self.prices],[11,12,14.39,*self.prices[:-1]],[11,12,14.39,None,*self.prices[1:]]):
            blob=zlib.compress(json.dumps(payload).encode())
            with self.assertRaises(ValueError):
                m.decode(CODE,DAY,blob,m.digest(CODE,DAY,blob))
        blob=zlib.compress(b"0"*1000000)
        with self.assertRaises(ValueError):
            m.decode(CODE,DAY,blob,m.digest(CODE,DAY,blob))
    def test_deadline_maintenance_and_disk_reserve(self):
        with self.assertRaises(TimeoutError):
            m.build_one(self.src,self.out,DAY,NOW,deadline=-1)
        with patch("stock_minute_books.shutil.disk_usage") as usage:
            usage.return_value.free=0
            self.assertIsNone(m.maintain(self.root,NOW))
            usage.return_value.free=12*1024**3
            self.assertIsNone(m.maintain(self.root,NOW.replace(hour=14)))
            self.assertIsNone(m.maintain(self.root,NOW.replace(minute=6)))
            self.assertEqual(m.maintain(self.root,NOW),1)
        self.assertEqual(self.query()["prices"],self.prices)
    def test_rolling_retention_only_expires_owned_books(self):
        self.build()
        old=self.out/(DAY+".sqlite3")
        unrelated=self.out/"2025-06-03.sqlite3"
        unrelated.write_bytes(b"not our archive")
        other=NOW.replace(year=2027,month=5,day=5)
        self.assertNotIn(DAY,m.books(self.root,other))
        self.assertTrue(old.exists())
        m.reconcile(self.out,other)
        self.assertTrue(unrelated.exists())
        # No new receipts means no destructive work.
        self.assertTrue(old.exists())
    def test_opening_is_optional_and_a_lunch_tick_is_not_a_regular_close(self):
        self.sql("DELETE FROM stock_history_minutes WHERE minute='09:30'")
        self.build()
        self.assertIsNone(self.query()["opening"])
        self.assertEqual(len(self.query()["prices"]),240)
