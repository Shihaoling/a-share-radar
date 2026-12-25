"""Publication checks, source precedence and cooperative scheduling."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import cycle_collect as c
import cycle_history as history
import cycle_issuer_history as issuer
from cycle_inputs import save_parts

CODE="399286.SZ"
CSI="000812.SH"
NOW=c.shanghai_now(datetime(2026,12,22,0,20,5))
END="2026-12-21"
DAYS=list(history.known_sessions("CN",2026))
DAYS=DAYS[DAYS.index(END)-89:DAYS.index(END)+1]
ANCHORS={d:(100+i,True) for i,d in enumerate(DAYS) if i>=60}
FIELDS=["timestamp","current","high","open","low","close","chg","percent","amount","volume","avg"]


def example(code=CODE,days=DAYS):
    cni=code.endswith(".SZ")
    rows=[]
    for i,d in enumerate(days):
        v=100+i
        pct=round(100/(v-1),2)
        if cni:
            rows.append([d,v,v+1,v-.3,v-1,v,1,str(pct)+"%",1.21,2.53,None])
        else:
            rows.append(dict(tradeDate=d.replace("-",""),indexCode=code[:6],
                             open=v-.3,high=v+1,low=v-1,close=v,change=1,changePct=pct,
                             tradingValue=1.21,tradingVol=2530000))
    if cni:
        return dict(code=200,data=dict(indexCode=code[:6],item=FIELDS,data=rows[::-1]))
    return dict(code=200,success=True,data=rows)


def sample(code=CODE,**kwargs):
    return dict(dict(id=code,quote_date=END,quote_timestamp=END+"T15:00:05+08:00",
                     timestamp_quality="source_reported",price=189,volume=2530000,
                     amount=121000000),**kwargs)


class PublisherTests(unittest.TestCase):
    def test_annual_alias_receipt_does_not_freeze_at_old_year(self):
        from unittest.mock import patch
        from pipeline.stock_api import _Failure
        clock=c.shanghai_now(datetime(2027,1,5,0,20))
        self.assertEqual(list(c.domestic_windows("2027-01-04")),
            [(c.START,"2026-12-31"),("2027-01-01","2027-01-04")])
        with TemporaryDirectory() as temp,closing(self.fixture(Path(temp),CSI)) as db, \
                patch.object(c,"STATE",Path(temp)):
            catalog={"sector":{CSI:"细分机械"}}
            stamp=int(clock.timestamp())
            with db:
                issuer.receipt(db,"index_daily/"+CSI+"/"+c.START,stamp,86400,0,"empty")
                issuer.receipt(db,"csi_alias/"+CSI+"/"+c.START,stamp,60*86400,2907,"ok")
            self.assertFalse(list(c.alias_archive(db,catalog,clock)))
            with db:
                issuer.receipt(db,"index_daily/"+CSI+"/2027-01-01",stamp,86400,0,"empty")
            job,=c.alias_archive(db,catalog,clock)
            self.assertEqual(job.last,"2027-01-04")
            self.assertEqual(job.key(),"csi_alias/"+CSI+"/2027-01-01")
            self.assertEqual(job.first,sorted(ANCHORS)[-20])
            days=[d for d in c.days_until(job.last) if d>=job.first]
            first=ANCHORS[days[0]][0]
            rows=[dict(trade_date=d.replace("-",""),ts_code=job.symbol,close=first+i,pre_close=first+i-1,
                       open=first+i,high=first+i+1,low=first+i-1,pct_chg=round(100/(first+i-1),4),
                       amount=121000,vol=25300) for i,d in enumerate(days)]
            for bad in (rows[:-1],rows[:-2]+rows[-1:],[*rows[:-1],dict(rows[-1],pre_close=1000)]):
                with self.assertRaises(_Failure):
                    c.store(db,job,bad,clock)
            with db:
                self.assertEqual(c.store(db,job,rows,clock),len(rows))
            self.assertFalse(list(c.alias_archive(db,catalog,clock)))
            self.assertEqual(history.packet("sector",CSI,state=Path(temp))["sources"]["index_csi_alias"],job.last)
            self.assertEqual(db.execute("SELECT count FROM receipts WHERE tag=?",
                             ("csi_alias/"+CSI+"/"+c.START,)).fetchone()[0],2907)

    def test_overlap_uses_original_direct_closes_and_daily_units_are_independent(self):
        for code in (CODE,CSI):
            p=example(code)
            values=issuer.verified_history(code,p,END,ANCHORS,sample(code))
            self.assertEqual(values[0], [DAYS[0],100,1.01,2530000,121000000,99.7,101,99,None])
            self.assertEqual(values[1][-1],100)
            self.assertEqual(issuer.verified_history(code,p,END,ANCHORS,{})[0][3:5],[None,None])
            self.assertEqual(issuer.verified_history(code,p,END,ANCHORS,sample(code,volume=25300))[0][3:5],
                             [None,121000000])
            self.assertEqual(issuer.verified_history(code,p,END,ANCHORS,sample(code,amount=1210))[0][3:5],
                             [2530000,None])
            for wrong in ({d:(v,False) for d,(v,_) in ANCHORS.items()},
                          {**ANCHORS,END:(189.25,True)},dict(list(ANCHORS.items())[-19:])):
                with self.assertRaises(ValueError):
                    issuer.verified_history(code,p,END,wrong,{})
            with self.assertRaises(ValueError):
                issuer.verified_history(CSI if code==CODE else CODE,p,END,ANCHORS,{})

    def test_rejects_malformed_ohlc_change_dates_and_id(self):
        for field,bad in [(0,DAYS[-1]),(0,"2030-01-01"),(1,105),(2,1),(5,None),
                          (6,1.07),(7,"nan%"),(7,"1.23"),(8,-1)]:
            p=example()
            p["data"]["data"][8][field]=bad
            with self.assertRaises((ValueError,TypeError)):
                issuer.verified_history(CODE,p,END,ANCHORS,{})
        p=example(CSI)
        p["data"][5]["indexCode"]="000813"
        with self.assertRaises(ValueError):
            issuer.verified_history(CSI,p,END,ANCHORS,{})
        with self.assertRaises(ValueError):
            issuer.verified_history("399297.SZ",example(),END,ANCHORS,{})
        for bad in ("000001.SZ","00700.HK","399286.SZ?a", "../../", "399286.SZ/"):
            with self.assertRaises(ValueError):
                issuer.endpoint(bad,"2015-01-05",END)

    def test_weekend_excluded_and_unobserved_session_not_created(self):
        p=example(CSI)
        prior=next(i for i,d in enumerate(DAYS[:40]) if datetime.fromisoformat(d).weekday()==4)
        extra=deepcopy(p["data"][prior])
        extra["tradeDate"]=(datetime.fromisoformat(DAYS[prior])+issuer.timedelta(days=1)).strftime("%Y%m%d")
        p["data"].insert(prior+1,extra)
        p["data"].pop(41)
        rows=issuer.verified_history(CSI,p,END,ANCHORS,sample(CSI))
        self.assertEqual(len(rows),89)
        self.assertEqual(rows[40][0],DAYS[41])
        self.assertIsNone(rows[40][-1])

    def fixture(self,path,code=CODE):
        folder=path/"asset-research"
        (folder/"cycles").mkdir(parents=True)
        with closing(sqlite3.connect(folder/"research.sqlite3")) as bars:
            bars.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source)")
            with bars:
                bars.executemany("INSERT INTO bars VALUES('sector',?,?,?,?,?,'index_daily')",
                                 [(code,d,price+.0001,price-1,100/(price-1))
                                  for d,(price,_) in ANCHORS.items()])
        db=sqlite3.connect(folder/"cycles/cycles.sqlite3")
        c.setup(db)
        with db:
            issuer.receipt(db,"index_daily/"+code+"/"+c.START,int(NOW.timestamp())-53,1800,
                           0,"transport_error")
        (path/"quote-output").mkdir()
        (path/"quote-output/sector-quotes.json").write_text(json.dumps(dict(sectors=[sample(code)])))
        return db

    def test_primary_retry_intact_history_visible_then_superseded(self):
        for code in [CODE,CSI]:
            with TemporaryDirectory() as temp,closing(self.fixture(Path(temp),code)) as db:
                fetch=Mock(return_value=example(code))
                raw=db.execute("SELECT * FROM receipts WHERE tag LIKE 'index_daily/%'").fetchall()
                self.assertTrue(issuer.step(db,Path(temp),[code],NOW,fetch=fetch))
                self.assertEqual(raw,db.execute("SELECT * FROM receipts WHERE tag LIKE 'index_daily/%'").fetchall())
                self.assertFalse(issuer.step(db,Path(temp),[code],NOW,fetch=fetch))
                fetch.assert_called_once_with(code,"2015-01-01",END)
                results=history.packet("sector",code,state=Path(temp))
                self.assertEqual(len(results["rows"]),90)
                self.assertEqual(results["rows"][-1][1],189.0001)
                self.assertEqual(results["issuer_coverage"]["close"],[DAYS[0],DAYS[59]])
                self.assertEqual(results["issuer_coverage"]["amount"],[DAYS[0],END])
                with db:
                    save_parts(db,"index_daily",1,{code:[[d,700+i,0,901,902,699+i,701+i,698+i,699+i]
                                                        for i,d in enumerate(DAYS)]})
                current=history.packet("sector",code,state=Path(temp))
                self.assertNotIn("issuer_coverage",current)
                self.assertEqual(current["rows"][0][1],700)

    def test_single_hole_requires_neighbors_and_validates_turnover(self):
        dates=("2021-05-10","2021-05-11","2021-05-12")
        for code in (CODE,CSI):
            with closing(sqlite3.connect(":memory:")) as db:
                c.setup(db)
                with db:
                    save_parts(db,"index_daily",1,{code:[[dates[0],100,0,2530000,121000000],
                         [dates[2],102,0,2530000,121000000,101,103,101,101]]})
                    issuer.receipt(db,"index_daily/"+code+"/"+c.START,int(NOW.timestamp())-60,
                                   86400,2800,"ok")
                fetch=Mock(return_value=example(code,dates))
                self.assertTrue(issuer.step(db,Path("unused"),[code],NOW,fetch=fetch))
                fetch.assert_called_once_with(code,dates[0],dates[2])
                values=history.read_series(db,"sector",code)[0]
                self.assertEqual(values[dates[1]]["amount"],121000000)
                self.assertEqual(values[dates[1]]["close"],101)
                self.assertFalse(issuer.step(db,Path("unused"),[code],NOW,fetch=fetch))

    def test_after_host_denial_no_second_request_and_primary_gate_unmodified(self):
        with TemporaryDirectory() as temp,closing(self.fixture(Path(temp))) as db:
            fetch=Mock(side_effect=issuer.Pause())
            for late in (NOW.replace(hour=10),NOW.replace(hour=18),NOW.replace(second=35)):
                self.assertFalse(issuer.step(db,Path(temp),[CODE],late,fetch=fetch))
            self.assertTrue(issuer.step(db,Path(temp),[CODE],NOW,fetch=fetch))
            self.assertFalse(issuer.step(db,Path(temp),[CODE],NOW,fetch=fetch))
            self.assertEqual(fetch.call_count,1)
            retry=db.execute("SELECT retry FROM receipts WHERE tag='issuer/hold/SZ'").fetchone()
            self.assertEqual(retry[0],int(NOW.timestamp())+21600)
            self.assertFalse(db.execute("SELECT 1 FROM parts").fetchone())

    def test_does_not_preempt_primary_except_during_confirmed_outage(self):
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            stamp=int(NOW.timestamp())
            self.assertFalse(list(issuer.queue(db,[CODE],NOW)))
            for i in range(4):
                issuer.receipt(db,"index_daily/39900"+str(i)+".SZ/"+c.START,stamp-180,180,0,"timeout")
            self.assertEqual(list(issuer.queue(db,[CODE],NOW)),[(CODE,None,None)])
            issuer.receipt(db,"index_daily/399008.SZ/"+c.START,stamp-50,3600,2907,"ok")
            self.assertFalse(list(issuer.queue(db,[CODE],NOW)))

    def test_alternate_csi_series_requires_empty_primary_pending_and_matching_history(self):
        from unittest.mock import patch
        from pipeline.stock_api import _Failure
        with TemporaryDirectory() as temp,closing(self.fixture(Path(temp),CSI)) as db:
            catalog={"sector":{CSI:"细分机械","000811.SH":"No suffix conversion"}}
            self.assertFalse(list(c.alias_archive(db,catalog,NOW)))
            with db:
                for code in catalog["sector"]:
                    issuer.receipt(db,"index_daily/"+code+"/"+c.START,int(NOW.timestamp())-50,600,0,"empty")
            self.assertFalse(list(c.alias_archive(db,catalog,NOW.replace(hour=10))))
            jobs=list(c.alias_archive(db,catalog,NOW))
            self.assertEqual(len(jobs),1)
            job=jobs[0]
            self.assertEqual(job.params(),dict(ts_code="000812.CSI",start_date="20150101",end_date="20261221"))
            rows=[dict(trade_date=d.replace("-",""),ts_code=job.symbol,close=100+i,pre_close=99+i,
                       open=100+i,high=101+i,low=99+i,pct_chg=round(100/(99+i),4),
                       amount=121000,vol=25300) for i,d in enumerate(DAYS)]
            with patch.object(c,"STATE",Path(temp)):
                for wrong in ([dict(rows[0],ts_code="000813.CSI"),*rows[1:]],
                              [*rows,rows[1]],rows[-10:],[dict(rows[0],close=403),*rows[1:]],
                              [*rows[:-1],dict(rows[-1],close=189.05)]):
                    with self.assertRaises(_Failure):
                        c.store(db,job,wrong,NOW)
                self.assertFalse(db.execute("SELECT 1 FROM parts").fetchone())
                with db:
                    self.assertEqual(c.store(db,job,rows,NOW),len(DAYS))
            self.assertFalse(list(c.alias_archive(db,catalog,NOW)))
            self.assertEqual(db.execute("SELECT status FROM receipts WHERE tag LIKE 'index_daily/%'").fetchone(),
                             ("empty",))
            packet=history.packet("sector",CSI,state=Path(temp))
            self.assertEqual(len(packet["rows"]),90)
            self.assertEqual(packet["sources"]["index_csi_alias"],END)
            self.assertEqual(packet["rows"][0][packet["fields"].index("amount")],121000000)
            self.assertEqual(packet["rows"][0][packet["fields"].index("volume")],2530000)
            with db:
                save_parts(db,"index_daily",2,{CSI:[[DAYS[0],100.001]]})
            self.assertEqual(history.packet("sector",CSI,state=Path(temp))["rows"][0][1],100.001)

    def test_slow_pages_do_not_starve_industries_and_themes_at_night(self):
        from collections import defaultdict
        from unittest.mock import patch
        cat=defaultdict(dict)
        cat["sector"]={"881004.TI":"食品","885002.TI":"电气","700010R.TI":"能源全收益",
                       "700010.TI":"能源","399282.SZ":"服务"}
        recorded={"ths_daily/885591.TI/2015-01-01"}
        def sample_jobs(now):
            with patch.object(c,"representative_stocks",return_value=()),\
                    patch.object(c,"overview_gaps",return_value=(["2022-02-14","2022-02-18",
                                                               "2022-02-21"],[])),\
                    patch.object(c,"recent_assets",return_value=()),\
                    patch.object(c,"viewed_funds",return_value=()),\
                    patch.object(c,"focused_funds",return_value=()):
                return list(c.job_plan(now,cat,recorded=recorded))
        cold=sample_jobs(NOW.replace(hour=16))
        self.assertGreater(next(i for i,j in enumerate(cold) if j.symbol=="881004.TI"),1000)
        for clock in (NOW,NOW.replace(minute=21)):
            jobs=sample_jobs(clock)
            start=next(i for i,j in enumerate(jobs) if j.symbol=="881004.TI")
            self.assertLess(start,300)
            self.assertEqual(jobs[start+1].feed,"daily_basic")
            self.assertEqual({j.symbol for j in jobs[start+2:start+4]},{"399282.SZ",""})
            self.assertEqual([j.symbol for j in jobs if j.symbol.endswith(".TI")],
                             ["881004.TI","885002.TI","700010.TI","700010R.TI"])
