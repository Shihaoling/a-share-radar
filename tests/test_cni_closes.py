"""The source's exact date, currency unit and neighbours must all match."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

if sys.platform=="win32":
    raise unittest.SkipTest("cloud collector requires fcntl")

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"), *sys.path]):
    import cni_closes as c
    import market_gap_recovery
    import cycle_history as history
    from cycle_inputs import save_parts
    from recovery_priority import GapLedger
    from sector_quotes import SectorFeed
    from relay_quotes import publish
    from research_factors import trusted_daily_source

CODE = "980027.SZ"
DAY = "2026-12-21"
NOW = datetime.fromisoformat(DAY+"T21:14:03+08:00")
DATES = ("2026-12-17","2026-12-18",DAY)
CANDLES = [
    ["2026-12-21",2109.0362,2122.7378,2061.6504,2060.9419,2109.0362,46.6775,"2.26%",250.90,707.12],
    ["2026-12-18",2062.3587,2122.3607,2117.4285,2054.1810,2062.3587,-34.6692,"-1.65%",250.55,723.44],
    ["2026-12-17",2097.0279,2119.1986,2106.1037,2091.1452,2097.0279,-.8788,"-0.04%",217.76,597.05],
]
DOC = dict(code=200,data=dict(indexCode=CODE[:6],
        item="timestamp current high open low close chg percent amount volume".split(),data=CANDLES))
PAST = {DATES[0]:dict(close=2097.0279,volume=597049486.,amount=21776081716.98),
        DATES[1]:dict(close=2062.3587,volume=723435415.,amount=25055163368.54)}
LIVE = dict(id=CODE,quote_date=DAY,quote_timestamp=DAY+"T15:00:08+08:00",
        timestamp_quality="source_reported",previous_close=2062.3587,open=2061.65,
        price=2109.036,high=2122.738,low=2060.942,volume=707123600.,amount=25090100400.)
REPORT = {"trade_date":DAY, "checks":[dict(local=False,issues={},at=DAY+"T21:00:27+08:00")],
    "daily":{"exchange_sector":{"missing":[CODE,"000812.SH","399905.SZ"]}},
    "last_exact":{CODE:DAY+"T21:00:39+08:00"}}


class OfficialCNI(unittest.TestCase):
    def test_only_gaps_from_a_finished_evening_primary_sweep(self):
        self.assertEqual(c.targets(REPORT,NOW),[(DAY,CODE)])
        self.assertEqual(c.targets(REPORT,NOW+timedelta(hours=6)),[(DAY,CODE)])
        for when in [NOW.replace(hour=16),NOW.replace(minute=1),NOW+timedelta(hours=13),NOW+timedelta(days=1)]:
            self.assertFalse(c.targets(REPORT,when))
        for altered in [dict(last_exact={}),dict(checks=[]),dict(checks=[dict(local=True,at=DAY+"T21:03")]),
                        dict(checks=[dict(local=False,at=DAY+"T21:00",issues=dict(daily="gate"))])]:
            self.assertFalse(c.targets({**REPORT,**altered},NOW))
        self.assertFalse(c.official_close("exchange_sector","000812.SH",123,c.CNI_SOURCE))
        self.assertFalse(c.official_close("stock",CODE,123,c.CNI_SOURCE))
        self.assertTrue(trusted_daily_source(c.CNI_SOURCE))

    def test_validated_units_and_partial_quantity(self):
        point=c.validate(CODE,DAY,DOC,PAST,LIVE)
        self.assertEqual(point[:2],[DAY,2109.0362])
        self.assertAlmostEqual(point[2],100*(2109.0362/2062.3587-1),places=5)
        self.assertEqual(point[3:],[707120000,25090000000,2061.6504,2122.7378,2060.9419,2062.3587])
        past=deepcopy(PAST)
        past[DATES[1]]['amount']/=10000
        self.assertEqual(c.validate(CODE,DAY,DOC,past,LIVE)[3:5],[707120000,None])
        self.assertEqual(c.validate(CODE,DAY,DOC,PAST,{**LIVE,"volume":70712})[3:5],[None,25090000000])

    def test_wrong_date_code_unfinished_or_wrong_close_rejected(self):
        for key,value in [("id","980028.SZ"),("quote_timestamp",DAY+"T14:59:57+08:00"),
                          ("timestamp_quality","received"),("open",2100),("high",3400),("previous_close",2062.35)]:
            with self.assertRaises(ValueError):
                c.validate(CODE,DAY,DOC,PAST,{**LIVE,key:value})
        for i,j,value in [(0,0,DATES[1]),(0,1,2110),(0,2,2000),(0,4,2110),(0,6,-2),(0,7,"NaN%"),
                          (0,7,"5%"),(1,5,2062),(2,5,0)]:
            doc=deepcopy(DOC)
            doc["data"]["data"][i][j]=value
            with self.assertRaises(ValueError):
                c.validate(CODE,DAY,doc,PAST,LIVE)
        with self.assertRaises(ValueError):
            c.validate("980028.SZ",DAY,DOC,PAST,LIVE)

    def setup_databases(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.research=self.root/"asset-research"/"research.sqlite3"
        self.research.parent.mkdir()
        (self.root/"relay").mkdir()
        self.out=self.root/"quote-output"
        publish(self.research.parent/"evening-gap-report.json",REPORT)
        SectorFeed(self.root/"relay",self.out,{CODE:CODE},publish).update(None,set(),[LIVE],NOW)
        self.ledger=GapLedger(state=self.root)
        self.ledger.observe("quote",["daily|"+DAY+"|"+CODE],now=NOW.timestamp())
        with closing(sqlite3.connect(self.research)) as db, db:
            db.executescript("""CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source,
                PRIMARY KEY(kind,code,day)); CREATE TABLE assets(kind,code);""")
            db.execute("INSERT INTO assets VALUES('sector',?)",(CODE,))
        self.archive=sqlite3.connect(":memory:")
        self.addCleanup(self.archive.close)
        self.archive.executescript(history.SCHEMA)
        with self.archive:
            save_parts(self.archive,"index_daily",1,{CODE:[
                [d,v["close"],None,v["volume"],v["amount"]] for d,v in PAST.items()]})
        self.read=Mock(return_value=DOC)

    def run_step(self,now=NOW):
        return c.step(self.archive,self.root,now,read=self.read,catalog={CODE:CODE})

    def test_publish_without_overwriting_live_observation_or_future_primary(self):
        self.setup_databases()
        self.assertTrue(self.run_step())
        self.assertFalse(self.run_step())
        self.read.assert_called_once_with(CODE,DATES[0],DAY)
        record,=json.loads((self.out/"sector-quotes.json").read_bytes())["sectors"]
        self.assertEqual((record["price"],record["quote_timestamp"]),(LIVE["price"],LIVE["quote_timestamp"]))
        self.assertEqual(record["daily_quote"]["price"],2109.0362)
        self.assertEqual(record["daily_quote"]["provider"],c.CNI_SOURCE)
        self.assertFalse(self.ledger.open_keys("quote","daily|"))
        series,_=history.read_series(self.archive,"sector",CODE)
        self.assertEqual(series[DAY]["amount"],25090000000)
        with self.archive:
            save_parts(self.archive,"index_daily",2,{CODE:[[DAY,2109.03621,2.263,707123610,25090100309]]})
        series,_=history.read_series(self.archive,"sector",CODE)
        self.assertEqual(series[DAY]["close"],2109.03621)
        self.assertEqual(series[DAY]["amount"],25090100309)

    def test_late_primary_settles_during_issuer_cooldown_after_midnight(self):
        self.setup_databases()
        self.read.side_effect = TimeoutError()
        when = NOW.replace(hour=23,minute=55)
        self.assertTrue(self.run_step(when))
        with closing(sqlite3.connect(self.research)) as db, db:
            db.execute("INSERT INTO bars VALUES('sector',?,?,2109.0362,2062.3587,2.263,'index_daily')",(CODE,DAY))
        next_day = when+timedelta(minutes=10)
        SectorFeed(self.root/"relay",self.out,{CODE:CODE},publish).update(None,set(),[],next_day)
        self.assertFalse(self.run_step(when+timedelta(minutes=10)))
        self.assertFalse(self.ledger.open_keys("quote","daily|"))
        current=json.loads((self.out/"sector-quotes.json").read_bytes())
        self.assertEqual(current["trade_date"],next_day.date().isoformat())
        record,=current["sectors"]
        self.assertEqual(record["quote_timestamp"],LIVE["quote_timestamp"])
        self.assertTrue(record["stale"])
        self.assertEqual(record["daily_quote"]["quote_date"],DAY)
        self.assertEqual(record["daily_quote"]["price"],2109.0362)
        self.assertEqual(self.read.call_count,1)

    def test_late_issuer_retries_without_spinning_or_marking_complete(self):
        self.setup_databases()
        self.read.side_effect=[TimeoutError(),DOC]
        self.assertTrue(self.run_step())
        self.assertFalse(self.run_step(NOW+timedelta(minutes=59)))
        self.assertTrue(self.ledger.open_keys("quote","daily|"))
        self.assertTrue(self.run_step(NOW+timedelta(minutes=60)))
        self.assertEqual(self.read.call_count,2)

    def test_other_collectors_have_priority_even_during_request(self):
        self.setup_databases()
        def race(*args):
            with closing(sqlite3.connect(self.research)) as db,db:
                db.execute("INSERT INTO bars VALUES('sector',?,?,2109,2062,2.2,'index_daily')",(CODE,DAY))
            return DOC
        self.read.side_effect=race
        self.assertTrue(self.run_step())
        self.assertFalse(self.run_step())
        self.assertEqual(self.read.call_count,1)
        self.assertNotIn(DAY,history.read_series(self.archive,"sector",CODE)[0])
