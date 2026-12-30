import unittest
import sys
from pathlib import Path
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"deploy/tencent-preview")]
import market_clock as clock
from relay_quotes import publish
from research_valuation import read_packet

DAY="2026-12-29"
NOW=datetime.fromisoformat(DAY+"T15:30:00+08:00")
CODE=clock.CODES[0]

def rows():
    return [dict(ts_code=CODE,trade_time=DAY+" "+hm+":00",vol=1000,amount=10000,close=10)
            for hm in clock.LABELS]

def sample(hm):
    return dict(date=DAY,as_of=DAY+"T"+hm+"+08:00",settled=hm>="15:00:00",advancing=3,
              declining=1,flat=0,advancing_pct=75,trading_volume=1000,trading_amount=5000,
              sh_amount=3000,sz_amount=2000,sh_volume=600,sz_volume=400)

class MarketArchive(unittest.TestCase):
    def test_unordered_duplicates_lunch_and_conflicting_bar(self):
        r=rows()
        curve=clock.prefix([*reversed(r),r[0]],CODE,{DAY},NOW)[DAY]
        self.assertEqual(len(curve),240)
        self.assertEqual(curve[-1],[2400000,240000])
        self.assertEqual(curve[120],[1210000,121000])
        for bad in (r[:40]+r[41:],r+[dict(r[40],vol=2)]):
            self.assertEqual(len(clock.prefix(bad,CODE,{DAY},NOW)[DAY]),40)
        self.assertFalse(clock.prefix(r,clock.CODES[1],{DAY},NOW))
        self.assertFalse(clock.prefix(r,CODE,{"2026-12-25"},NOW))
        self.assertFalse(clock.prefix(r+[dict(r[0],trade_time=DAY+" 09:30:00")],CODE,{DAY},NOW))
        self.assertEqual(len(clock.prefix(r,CODE,{DAY},NOW.replace(hour=11,minute=23))[DAY]),113)

    def test_record_and_checked_date(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            for stamp in ("14:21:47","14:21:05","14:21:56","15:00:06"):
                clock.record(path,sample(stamp),NOW,publish)
            clock.record(path,dict(sample("14:20:32"),sh_amount=100),NOW,publish)
            clock.record(path,sample("14:19:33"),NOW-timedelta(days=1),publish)
            seen=read_packet(path/(DAY+".json"))
            self.assertEqual(list(seen),["14:21","15:00"])
            self.assertTrue(seen["14:21"]["as_of"].endswith("21:56+08:00"))

    def test_clock_requests_rotate_and_empty_never_erases(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            task=clock.history_due(path,NOW)
            self.assertEqual(task[0],CODE)
            self.assertEqual(clock.collect(path,task,NOW,lambda p:rows(),publish),1)
            self.assertNotEqual(clock.history_due(path,NOW)[0],CODE)
            self.assertEqual(clock.collect(path,task,NOW,lambda p:[],publish),1)
            self.assertEqual(len(read_packet(path/(CODE+".json"))[DAY]),240)
