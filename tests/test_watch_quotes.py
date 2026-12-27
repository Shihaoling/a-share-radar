import json
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import watch_quotes as watch


class WatchListTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.index={"kind":"index","code":"000001.SH","threshold":1,"pinned":False}
        self.stock=dict(self.index,kind="stock")
        self.sector=dict(self.index,kind="sector",code="884261.TI")
        self.fund=dict(self.index,kind="fund",code="510300.SH",pinned=True)

    def feed(self, name, payload, origin=None):
        _,rel,source,field=next(f for f in watch.FEEDS if f[1].endswith("/"+name+".json"))
        path=self.root/rel
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps({field:payload,"source":origin or source,"schema_version":1}))

    def collect(self, when, rows=None):
        packet=watch.snapshot(self.root,rows or [self.index],datetime.fromisoformat(when).timestamp())
        return packet["entries"]

    def test_live_hk_and_etf_snapshots_require_the_same_quote_day(self):
        day="2026-12-21"
        ts=day+"T14:49:08+08:00"
        company=dict(self.stock,code="00700.HK")
        for name,payload in (("equities/hk",dict(schema_version=1,source="hk_equity_quote",
            day=day,fields=["price","change_pct","quote_timestamp"],items={"00700.HK":[342,3.8,ts]})),
            ("etf-liquidity",dict(source="rt_etf_k",trade_date=day,
            items={"510300.SH":{"quote":{"change_pct":-1.9,"as_of":ts}}}))):
            target=self.root/"quote-output"/(name+".json")
            target.parent.mkdir(exist_ok=True,parents=True)
            target.write_text(json.dumps(payload))
        rows=self.collect(ts,[company,self.fund])
        self.assertEqual({r["quote"]["change_pct"] for r in rows},{3.8,-1.9})
        self.assertTrue(all(r["triggered"] for r in rows))
        self.assertFalse(any(r["triggered"] for r in self.collect("2026-12-22T10:50:00+08:00",[company,self.fund])))

    def test_auction_on_a_short_hk_day_overrides_last_tick_for_watch_list(self):
        code="03328.HK"
        day="2026-12-24"
        feed={"day":day,"schema_version":1,"source":"hk_equity_quote",
              "fields":["price","change_pct","quote_timestamp"],
              "items":{code:[8,-2,day+"T11:59:59+08:00"]},
              "hkex_close":{"source":"hkex","day":day,"session_end":day+"T12:10:00+08:00",
                            "items":{code:[9,1.25,day]}}}
        out=watch.project(feed,"stock","items")
        self.assertEqual(out["stock",code][1:3],(1.25,"收盘"))
        self.assertEqual(out["stock",code][0].hour,12)
        feed["hkex_close"]["day"]="2026-12-23"
        self.assertEqual(watch.project(feed,"stock","items")["stock",code][1:3],(-2,"分时"))

    def test_last_close_wins_without_yesterday_or_stale_trigger(self):
        row={"id":"sh000001","quote_date":"2026-12-11","quote_timestamp":"2026-12-11T14:58:30+08:00",
             "change_pct":-1.312}
        self.feed("live-quotes",[row])
        stamp="2026-12-11T14:59:00+08:00"
        self.assertTrue(self.collect(stamp)[0]["triggered"])
        self.assertIsNone(self.collect("2026-12-11T14:57:31+08:00")[0]["quote"])
        self.assertFalse(self.collect("2026-12-11T15:04:01+08:00")[0]["triggered"])
        self.feed("live-quotes",[dict(row,stale=True)])
        self.assertFalse(self.collect(stamp)[0]["triggered"])
        self.feed("daily-market",{"sh000001":{"2026-12-11":{"date":"2026-12-11","complete":True,"change_pct":1.0}}})
        close=self.collect("2026-12-11T15:05:00+08:00")[0]
        self.assertTrue(close["triggered"])
        self.assertEqual(close["quote"]["basis"],"收盘")
        weekend=self.collect("2026-12-12T10:36:32+08:00")[0]
        self.assertFalse(weekend["triggered"])
        self.assertTrue(weekend["quote"]["at"].startswith("2026-12-11"))

    def test_coverage_missing_and_sources(self):
        t="2026-12-11T10:31:00+08:00"
        row={"quote_at":t,"change_pct":1.5,"quoted_count":7,"total_count":10}
        self.feed("board-live-summary",{self.sector["code"]:row})
        self.assertIsNone(self.collect(t,[self.sector])[0]["quote"])
        self.feed("board-live-summary",{self.sector["code"]:dict(row,quoted_count=8)})
        value=self.collect(t,[self.sector])[0]
        self.assertTrue(value["triggered"])
        self.assertEqual(value["quote"]["basis"],"成分估算")
        data=[{"id":self.stock["code"],"quote_date":t[:10],"quote_timestamp":t,"change_pct":2.1}]
        self.feed("board-stock-quotes",data,"other_source")
        self.assertIsNone(self.collect(t,[self.stock])[0]["quote"])
        self.feed("board-stock-quotes",data)
        self.assertTrue(self.collect(t,[self.stock])[0]["triggered"])
        self.assertIsNone(self.collect(t,[self.index])[0]["quote"])

    def test_verified_close_overrides_a_stale_quote_without_looking_ahead(self):
        import sqlite3
        from contextlib import closing
        path=self.root/"asset-research/research.sqlite3"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as db,db:
            db.execute("CREATE TABLE bars(kind TEXT,code TEXT,day TEXT,pct_chg REAL,source TEXT,PRIMARY KEY(kind,code,day))")
            db.executemany("INSERT INTO bars VALUES(?,?,?,?,?)",[
                ("stock",self.stock["code"],"2026-12-11",1.0711,"equity_cache"),
                ("stock",self.stock["code"],"2026-12-14",4.9,"daily"),
                ("index",self.index["code"],"2026-12-11",6.1,"unverified")])
        stale={"id":self.stock["code"],"quote_date":"2026-12-11","stale":True,
            "quote_timestamp":"2026-12-11T14:09:00+08:00","change_pct":-1.02}
        self.feed("stock-quotes",[stale])
        before=self.collect("2026-12-11T14:57:10+08:00",[self.stock])[0]
        self.assertEqual(before["quote"]["basis"],"分时")
        self.assertFalse(before["triggered"])
        close=self.collect("2026-12-11T15:05:00+08:00",[self.stock])[0]
        self.assertTrue(close["triggered"])
        self.assertAlmostEqual(close["quote"]["change_pct"],1.0711)
        weekend=self.collect("2026-12-13T13:55:00+08:00",[self.stock])[0]
        self.assertFalse(weekend["triggered"])
        self.assertAlmostEqual(weekend["quote"]["change_pct"],1.0711)
        self.assertIsNone(self.collect("2026-12-13T13:55:00+08:00")[0]["quote"])

    def test_fund_and_local_market_time(self):
        self.feed("public-funds",[{"code":"510300.SH","price_kind":"daily_close",
            "price_date":"2026-12-11","pct_chg":-1.8}])
        self.assertFalse(self.collect("2026-12-11T10:00:00+08:00",[self.fund])[0]["triggered"])
        self.assertTrue(self.collect("2026-12-11T15:04:00+08:00",[self.fund])[0]["triggered"])
        self.feed("daily-market",{})
        file=self.root/"quote-output/daily-market.json"
        packet=json.loads(file.read_bytes())
        packet["global_indices"]={"SPX":{"history":[]}}
        t="2026-12-12T03:21:00+08:00"
        packet["global_intraday"]={"SPX":{"date":"2026-12-11","previous_close":100,"points":[[t,102]]}}
        file.write_text(json.dumps(packet))
        row=self.collect(t,[dict(self.index,code="SPX")])[0]
        self.assertTrue(row["triggered"])
        self.assertAlmostEqual(row["quote"]["change_pct"],2)
        self.assertTrue(row["quote"]["at"].startswith("2026-12-11"))
