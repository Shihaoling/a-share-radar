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
            opening=dict(rows()[0],trade_time=DAY+" 09:30:00",vol=5,amount=23)
            self.assertEqual(clock.collect(path,task,NOW,lambda p:[opening,*rows()],publish),1)
            self.assertNotEqual(clock.history_due(path,NOW)[0],CODE)
            self.assertEqual(clock.collect(path,task,NOW,lambda p:[],publish),1)
            result=read_packet(path/(CODE+".json"))[DAY]
            self.assertEqual(len(result),241)
            self.assertEqual(result[0],[23,5])
            self.assertEqual(result[-1],[2400023,240005])

    def test_extended_window_only_at_night_and_preserves_complete_sessions(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            now=NOW.replace(hour=23)
            days=list(clock.sessions(now.date(),61))
            values=[[i+1,i+1] for i in range(241)]
            for code in clock.CODES:
                publish(path/(code+".json"),{d:values for d in days[:21]})
            self.assertIsNone(clock.history_due(path,NOW))
            task=clock.history_due(path,now)
            self.assertEqual(task,(CODE,days,days[21:41]))
            def get(params):
                self.assertEqual(params["start_date"][:10],days[40])
                self.assertEqual(params["end_date"][:10],days[21])
                return [dict(ts_code=CODE,trade_time=d+" "+hm+":00",amount=25,vol=4,close=6)
                        for d in task[2] for hm in clock.TAPE]
            self.assertEqual(clock.collect(path,task,now,get,publish),41)
            self.assertEqual(read_packet(path/(CODE+".json"))[DAY],values)
            self.assertEqual(clock.history_due(path,now)[0],clock.CODES[1])
            publish(path/(clock.CODES[1]+".json"),{d:values for d in days})
            self.assertIsNone(clock.history_due(path,now+timedelta(minutes=2)))
            n=now+timedelta(minutes=3)
            next_task=clock.history_due(path,n)
            self.assertEqual(next_task,(CODE,days,days[41:]))
            clock.collect(path,next_task,n,lambda args:[],publish)
            self.assertIsNone(clock.history_due(path,n+timedelta(minutes=10)))
            self.assertEqual(len(read_packet(path/(CODE+".json"))),41)

    def test_scattered_holes_never_fetch_a_multi_month_response(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            now=NOW.replace(hour=22)
            days=list(clock.sessions(now.date(),61))
            values=[[i+1,i+1] for i in range(241)]
            for code in clock.CODES:
                publish(path/(code+".json"),{d:values for d in days[1:-1]})
            self.assertEqual(clock.history_due(path,now)[2],[days[0]])

    def test_auction_is_required_once_and_checked_independently(self):
        r=rows()
        opening=dict(r[0],trade_time=DAY+" 09:30:00",vol=900,amount=1600)
        self.assertFalse(clock.prefix(r,CODE,{DAY},NOW,auction=True))
        with_open=[opening,*r,opening]
        curve=clock.prefix(with_open,CODE,{DAY},NOW,auction=True)[DAY]
        self.assertEqual(curve[0],[1600,900])
        self.assertEqual(curve[1],[11600,1900])
        self.assertFalse(clock.prefix(with_open+[dict(opening,vol=42)],CODE,{DAY},NOW,auction=True))
        self.assertFalse(clock.prefix(with_open+[dict(opening,trade_time=DAY+" 13:00:00")],CODE,{DAY},NOW,auction=True))
        daily=dict(date=DAY,sh_amount=2403300,sh_volume=240999)
        self.assertTrue(clock.usable(curve,DAY,"sh",daily))
        for bad in (curve[:-1],curve[1:]+[curve[0]],curve[:-1]+[[2390500,240100]],curve[:-1]+[[2402110,24090000]]):
            self.assertFalse(clock.usable(bad,DAY,"sh",daily))
        self.assertFalse(clock.usable(curve,DAY,"sz",daily))
        self.assertFalse(clock.usable(curve,"2026-12-28","sh",daily))
