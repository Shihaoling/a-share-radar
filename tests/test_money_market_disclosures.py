"""Money fund returns are not NAVs. Verify codes, release dates and units."""
from datetime import datetime
from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import cycle_history as cycles
import money_market_disclosures as cash
import money_market_history as sampler


DAY="2020-12-18"
CHECKED="2020-12-18T22:37:00+08:00"
def report(**changes):
    raw=dict(code="000009",shortName="某某货币A",gainPer="0.2749",
             valuationDate=DAY,yearSevenDayYieldRatePercent="1.1440%",
             yearSevenDayYieldRate="0.01144")
    raw.update(changes)
    return raw


class TestReturns(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.dir=self.root/"request-usage"
        self.dir.mkdir()
        self.otc=dict(code="000009.OF",name="某某货币-A",category="货币型",found_date="2018-01-02")
        self.etf=dict(code="511880.SH",tags=[dict(type="cash")],name="某某货币ETF-A")
        self.save("public-funds",dict(funds=[self.etf,dict(code="159001.SZ",tags=[])]))
        self.save("public-otc-funds",dict(funds=[self.otc,dict(code="000011.OF",category="股票型")]))
        self.funds=cash.eligible(self.root)
        self.path=self.root/cash.DB
        self.path.parent.mkdir()
        self.db=sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        cash.init(self.db)

    def save(self, name, obj):
        (self.dir/(name+".json")).write_text(json.dumps(obj))

    def add(self,*rows,day=DAY):
        return cash.ingest(self.db,self.funds,day,list(rows),CHECKED,True)

    def test_income_units_and_annual_rate(self):
        for suffix,n in [("",10000),("（每百份）",100),("(每百万份)",1000000),("（每万份）",10000)]:
            with self.subTest(n=n):
                self.assertEqual(cash.measure(report(gainPer="-0.0030"+suffix)),
                                 dict(shares=n,income=-0.003,annual_pct=1.144))
        self.assertEqual(cash.measure(report(gainPer="0.0000",yearSevenDayYieldRatePercent="")),
                         dict(shares=10000,income=0))
        self.assertEqual(cash.measure(report(gainPer=None,yearSevenDayYieldRate="0",
                                            yearSevenDayYieldRatePercent="0.0000%")),dict(annual_pct=0))
        for raw in [report(gainPer="0.32（每千份）"),report(yearSevenDayYieldRate="1.144"),
                    report(yearSevenDayYieldRatePercent="0.01144"),report(yearSevenDayYieldRate="NaN"),
                    report(gainPer="无"),report(gainPer="",yearSevenDayYieldRatePercent="")]:
            self.assertIsNone(cash.measure(raw))

    def test_only_one_share_class_can_receive_a_value(self):
        self.assertEqual(set(self.funds),{"000009","511880"})
        self.assertEqual(self.add(report(code="159001"),report(code="000011"),report(code="000009.OF"),
                                  report(code="00009"),report(shortName="某某货币B"),
                                  report(valuationDate="2019-02-03")),0)
        self.assertEqual(self.add(report(),report(),report(gainPer="0.1333")),0)
        self.assertEqual(self.add(report(shortName="某某货币B",gainPer="0.1333"),report(),
                                  report(shortName="某某货币ETF",code="511880",gainPer="0.32（每百份）")),2)
        self.save("public-funds",dict(funds=[dict(self.etf,code="000009.SZ")]))
        self.assertEqual(cash.eligible(self.root),{})
        with self.assertRaises(ValueError):
            self.add(report(),day="2020-12-19")

    def test_publication_has_no_synthetic_nav(self):
        self.add(report())
        day="2020-12-15"
        self.add(report(valuationDate=day,gainPer="0.24（每百万份）"),day=day)
        self.assertEqual(cash.export(self.db,self.root,self.funds),1)
        path=self.root/cash.PUBLIC
        before=path.stat().st_mtime_ns
        self.assertEqual(json.loads(path.read_text())["items"]["000009.OF"],
                         dict(day=DAY,shares=10000,income=0.2749,annual_pct=1.144))
        self.add(report(gainPer=""),report(valuationDate="2050-12-10"))
        cash.export(self.db,self.root,self.funds)
        self.assertEqual(path.stat().st_mtime_ns,before)
        data=cycles.packet("fund","000009.OF",state=self.root)
        self.assertEqual(data["fields"],["date"])
        self.assertEqual(data["rows"],[])
        self.assertEqual(data["sources"]["csrc_eid"],DAY)
        self.assertEqual([(m["key"],len(m["points"])) for m in data["metrics"]],
                         [("cash_yield_7d",2),("cash_income_10000",1),("cash_income_1000000",1)])
        self.save("market-fund-dates",dict(schema=1,dates={"000009.OF":[DAY,""]}))
        self.assertEqual(len(cycles.packet("fund","000009.OF",state=self.root)["metrics"]),2)
        self.path.rename(self.path.with_suffix(".old"))
        self.assertNotIn("metrics",cycles.packet("fund","000009.OF",state=self.root))

    def test_safe_daily_paging(self):
        def page(n,values):
            return dict(iTotalDisplayRecords=str(n),aaData=values)
        deadline=time.monotonic()+600
        with patch.object(cash.time,"sleep"), patch.object(cash,"fetch") as fetch:
            fetch.side_effect=[page(21,[report()]*20),page(22,[report(),report()])]
            rows,stable=cash.pages(DAY,deadline)
            self.assertEqual(len(rows),22)
            self.assertFalse(stable)
            fetch.side_effect=[page(1,[report(valuationDate="2020-12-17")])]
            with self.assertRaises(ValueError):
                cash.pages(DAY,deadline)
            with self.assertRaises(TimeoutError):
                cash.pages(DAY,0)
            self.assertEqual(fetch.call_count,3)
            fetch.side_effect=[page(21,[report()]*17),page(21,[report()])]
            rows,stable=cash.pages(DAY,deadline)
            self.assertEqual(len(rows),18)
            self.assertFalse(stable)
            self.assertEqual(fetch.call_args.args,(DAY,20))

    def test_inside_empty_page_cannot_hide_following_disclosures(self):
        def page(n,count):
            return dict(iTotalDisplayRecords=n,aaData=[report()]*count)
        with patch.object(cash.time,"sleep"), patch.object(cash,"fetch") as fetch:
            fetch.side_effect=[page(43,20),page(0,0),page(43,14),page(43,3)]
            rows,stable=cash.pages(DAY,time.monotonic()+180)
            self.assertEqual([args.args[1] for args in fetch.call_args_list],[0,20,20,40])
            self.assertEqual(len(rows),37)
            self.assertFalse(stable)

    def test_backfill_only_extends_history_and_runs_outside_daily_ingest(self):
        now=datetime.fromisoformat(CHECKED)
        dates=list(sampler.dates(now.date()))
        self.assertEqual(dates[0],"2015-01-05")
        self.assertIn("2017-12-29",dates)
        self.assertNotIn("2020-12-31",dates)
        self.assertEqual(len(dates),len(set(dates)))
        self.assertEqual(sampler.window(now),0)
        self.assertGreater(sampler.window(now.replace(hour=23)),7*3600)
        self.assertEqual(sampler.window(now.replace(hour=8)),0)
        self.add(report())
        older="2018-12-28"
        rows=[report(valuationDate=older,code="511880",gainPer="0.0201（每百份）"),
              report(valuationDate=older)]
        self.assertEqual(sampler.sample(self.db,self.funds,older,rows,False,CHECKED),2)
        self.assertEqual(cash.export(self.db,self.root,self.funds),1)
        self.assertEqual(json.loads((self.root/cash.PUBLIC).read_text())["items"]["000009.OF"]["day"],DAY)
        self.assertIn("抽样",cash.history(self.root,"000009.OF")[0]["basis"])
        self.assertEqual(cash.history(self.root,"511880.SH")[1]["key"],"cash_income_100")
        with self.assertRaises(ValueError):
            sampler.sample(self.db,self.funds,DAY,[report()],False,CHECKED)

    def test_nav_and_session_budgets(self):
        moment=datetime.fromisoformat(CHECKED)
        self.assertEqual(cash.plan(self.db,moment)[0],DAY)
        self.assertEqual(cash.plan(self.db,moment.replace(hour=10)),[])
        self.assertNotIn(DAY,cash.plan(self.db,moment.replace(hour=20)))
        self.add(report())
        self.assertNotIn(DAY,cash.plan(self.db,moment))
        morning=moment.replace(day=19,hour=7,minute=55)
        self.assertIn(DAY,cash.plan(self.db,morning))
        cash.ingest(self.db,self.funds,DAY,[report()],morning.isoformat(),True)
        self.assertNotIn(DAY,cash.plan(self.db,morning.replace(day=20)))
