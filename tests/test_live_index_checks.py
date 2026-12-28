"""Index overlays require a current or lunch snapshot and fail closed on bad identity."""
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

if sys.platform == "win32":
    raise unittest.SkipTest("Uses POSIX service workers")
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import index_live_checks as live
import minute_recovery as minute


class DisplayMinutes(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(minute.SCHEMA+"""
            CREATE TABLE samples(id,minute,source_stamp,price,change_pct,PRIMARY KEY(id,minute));
        """)
        self.t = datetime.fromisoformat("2026-12-28T11:12:12+08:00")
        self.day = "2026-12-28"
        self.code = "000001.SH"
        self.ident = "sh000001"
        self.codes = {self.code:self.ident}
        self.slots = minute.elapsed_minutes(self.day,self.t)
        self.missing = {self.day+"T10:43", self.day+"T10:57", self.day+"T11:11"}
        self.raw = {k:3500.001 for k in self.slots.expected-self.missing}
        self.header = [""]*36
        self.header[0:5] = ["1","上证指数","000001","3500.00","3450"]
        self.header[30] = "20261228111209"
        self.header[33:35] = ["3508.38","3492.56"]
        self.bars = [k[11:16].replace(":","")+" 3500.00 9 12345" for k in sorted(
            self.slots.expected | {self.day+"T11:12",self.day+"T11:13"})]
        self.entry = {"data":{"date":"20261228","data":self.bars},"qt":{self.ident:self.header}}
        self.packet = {"code":0,"data":{self.ident:self.entry}}
        with self.db:
            self.db.executemany("INSERT INTO samples VALUES(?,?,?,?,NULL)",[
                (self.ident,label,label+":31+08:00",val) for label,val in self.raw.items()])
            self.db.execute("INSERT INTO samples VALUES(?,?,?,?,NULL)", (
                self.ident,"2026-12-25T15:00","2026-12-25T15:00:00+08:00",3450.003))
            self.db.execute("INSERT INTO minute_recovery_tasks(day,id,code) VALUES(?,?,?)",
                            (self.day, self.ident, self.code))
            for i,key in enumerate([self.ident,"sz399001","sh000300"]):
                self.db.execute("INSERT INTO minute_recovery_last_response VALUES(?,?,?,0,0,0)",
                                (self.day,key,(self.t-timedelta(minutes=2+i*10)).isoformat()))
        self.reader = Mock(return_value=self.packet)

    def fill(self):
        return live.fill(self.db,self.t,self.codes,self.slots,lambda:self.t,
                         read=self.reader,deadline=float("inf"),pause=lambda _:None)

    def project(self):
        with TemporaryDirectory() as temp:
            return minute.project(self.db,Path(temp)/"packet.json",self.codes,self.t,"waiting")

    def test_closed_missing_only_and_later_primary_precedence(self):
        before = self.db.execute("SELECT * FROM samples ORDER BY minute").fetchall()
        self.assertEqual(self.fill(),2)
        self.assertEqual(self.fill(),0)
        self.reader.assert_called_once_with(self.ident)
        self.assertEqual(self.db.execute("SELECT * FROM samples ORDER BY minute").fetchall(),before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM minute_recovery").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT complete FROM minute_recovery_tasks").fetchone()[0],0)
        self.assertEqual(self.slots.expected-minute.seen_minutes(self.db,self.ident,self.day),self.missing)
        packet = self.project()
        self.assertEqual(packet["coverage"]["missing_symbol_minutes"],3)
        self.assertEqual(packet["coverage"]["display_missing_symbol_minutes"],1)
        self.assertEqual(packet["coverage"]["display_supplement_minutes"],2)
        self.assertEqual(packet["supplement_sources"][self.ident],
                         {self.day+"T10:43":"tencent", self.day+"T10:57":"tencent"})
        self.assertEqual([row[0][11:16] for row in packet["series"][self.ident]],["10:43","10:57"])
        with self.db:
            self.db.execute("INSERT INTO samples VALUES(?,?,?,?,NULL)",
                (self.ident,self.day+"T10:43",self.day+"T10:43:13+08:00",3500.32))
            self.db.execute("INSERT INTO minute_recovery VALUES(?,?,?,?,?,?)",
                (self.ident,self.day+"T10:57",self.day+"T10:57:00+08:00",3500.55,self.code,self.t.isoformat()))
        latest=self.project()
        self.assertEqual(latest["series"][self.ident],[[self.day+"T10:57:00+08:00",3500.55]])
        self.assertNotIn("supplement_sources",latest)
        self.assertNotIn("display_supplement_minutes",latest["coverage"])

    def test_empty_gate_is_evidence_not_an_absence_of_requests(self):
        self.assertTrue(live.eligible(self.db,self.t))
        with self.db:
            self.db.execute("UPDATE minute_recovery_last_response SET response_rows=50 WHERE id=?",(self.ident,))
        self.assertFalse(live.eligible(self.db,self.t))
        self.assertEqual(self.fill(),0)
        with self.db:
            self.db.execute("DELETE FROM minute_recovery_last_response WHERE id=?",(self.ident,))
        self.assertFalse(live.eligible(self.db,self.t))
        self.assertEqual(self.fill(),0)
        self.reader.assert_not_called()

    def test_reject_wrong_code_prior_day_future_duplicate_price_and_insufficient_match(self):
        def check(doc,raw=None):
            return live.verify_snapshot(doc,self.code,self.t,self.raw if raw is None else raw,3450)
        for i,v in [(0,"51"),(2,"000002"),(3,"3501.13"),(4,"3450.01"),(30,"20251228111209"),
                    (30,"20261228111309"),(30,"20261228110101"),(33,"3499.43"),(34,"nan")]:
            packet=deepcopy(self.packet)
            packet["data"][self.ident]["qt"][self.ident][i]=v
            with self.assertRaises(ValueError):
                check(packet)
        for change in ["wrong-day","duplicate","far-future","lunch","price","disorder"]:
            packet=deepcopy(self.packet)
            data=packet["data"][self.ident]["data"]
            if change=="wrong-day":data["date"]="20261225"
            elif change=="duplicate":data["data"].append(self.bars[-1])
            elif change=="far-future":data["data"].append("1114 3500.00")
            elif change=="lunch":data["data"].append("1215 3500.00")
            elif change=="price":data["data"][42]="1012 3599.00"
            else:data["data"][4:8]=list(reversed(data["data"][4:8]))
            with self.assertRaises(ValueError):
                check(packet)
        for raw in [dict(list(self.raw.items())[:35]),{t:4100 for t in self.raw}]:
            with self.assertRaises(ValueError):
                check(self.packet,raw)

    def test_lunch_header_keeps_ticking_but_the_bar_clock_stops(self):
        self.bars.extend(f"11{m} 3500.00" for m in range(14,31))
        lunch = self.t.replace(hour=12,minute=31)
        for at in ("113500", "122959", "123100"):
            with self.subTest(at=at):
                self.header[30] = "20261228"+at
                points,stamp = live.verify_snapshot(self.packet,self.code,lunch,self.raw,3450)
                self.assertEqual(stamp, self.day+"T11:30:00+08:00")
                self.assertEqual(max(points), self.day+"T11:28")
                self.assertIn(self.day+"T10:43",points)
        for at in ("112855","123116","130000"):
            self.header[30] = "20261228"+at
            with self.assertRaises(ValueError):
                live.verify_snapshot(self.packet,self.code,lunch,self.raw,3450)
        self.header[30] = "20261228123100"
        for end in ("1129", "1131", "1300"):
            self.bars[-1] = end+" 3500.00"
            with self.assertRaises(ValueError):
                live.verify_snapshot(self.packet,self.code,lunch,self.raw,3450)
        self.bars[-1] = "1130 3500.01"
        with self.assertRaises(ValueError):
            live.verify_snapshot(self.packet,self.code,lunch,self.raw,3450)

    def test_market_break_and_denial_handling(self):
        self.bars.extend(f"11{m} 3500.00" for m in range(14,31))
        self.header[30]="20261228113000"
        lunch = self.t.replace(hour=12,minute=31)
        points,_=live.verify_snapshot(self.packet,self.code,lunch,self.raw,3450)
        self.assertIn(self.day+"T10:43",points)
        self.assertNotIn(self.day+"T11:30",points)
        with self.assertRaises(ValueError):
            live.verify_snapshot(self.packet,self.code,lunch.replace(hour=13),self.raw,3450)
        self.reader.side_effect=HTTPError("https://example.invalid/",429,"",{},None)
        self.assertEqual(self.fill(),0)
        self.assertFalse(live.eligible(self.db,self.t))
        self.assertEqual(self.db.execute("SELECT outcome FROM index_display_checks").fetchone()[0],"limited")

    def test_late_primary_row_while_reading_is_not_overwritten(self):
        def after(_):
            with self.db:
                self.db.execute("INSERT INTO samples VALUES(?,?,?,?,NULL)",
                    (self.ident,self.day+"T10:43",self.day+"T10:43:20+08:00",3498))
            return self.packet
        self.reader.side_effect=after
        self.assertEqual(self.fill(),1)
        rows=live.overlays(self.db,self.ident,self.day)
        self.assertEqual(rows,[(self.day+"T10:57",3500)])
