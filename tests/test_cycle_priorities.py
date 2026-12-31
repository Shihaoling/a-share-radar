"""Archive priority, date boundaries and source precedence without external I/O."""
from contextlib import closing
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))

import cycle_collect as collect
import cycle_history as history
import cycle_inputs as inputs
import cycle_priorities as priority
import market_directory as directory

NOW=collect.shanghai_now(datetime(2026,12,21,21,45))


class TestSeriesCoverage(unittest.TestCase):
    def setUp(self):
        sandbox=TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.path=Path(sandbox.name)

    def write(self,path,record):
        target=self.path/path
        target.parent.mkdir(exist_ok=True,parents=True)
        target.write_text(json.dumps(record))

    def test_leaders_are_dated_validated_and_deduplicated(self):
        end="2026-12-21"
        names=["002027.SZ","600519.SH","300750.SZ","688981.SH","000001.SZ"]
        stocks={code:{"as_of":end} for code in [*names,"999999.SH","00700.HK"]}
        stocks[names[-1]]["as_of"]="2026-12-18"
        def board(key,*members):
            return dict(id=key,as_of=end,leaders=[{"id":v}for v in members])
        snapshot=dict(expected_date=end,source="trend_observations",stocks=stocks,boards=[
            board("801730.SI",names[0],names[1],"00700.HK"),
            board("881111.TI",names[2],names[1],names[4]),
            board("000004.SH",names[3],"999999.SH"),board("000999.SH",names[2])])
        directory=dict(stock={k:"" for k in names},sector={"801730.SI":"传媒","881111.TI":"云计算","000004.SH":"其他"})
        path=self.path/"trends.json"
        self.write("trends.json",snapshot)
        self.assertEqual(priority.representative_stocks(path,directory,end,collect.TECH),(names[0],names[2],names[1],names[3]))
        self.assertFalse(priority.representative_stocks(path,directory,"2026-12-18",collect.TECH))
        self.assertFalse(priority.representative_stocks(path,directory,"2027-01-05",collect.TECH))
        self.write("trends.json",dict(snapshot,expected_date={}))
        self.assertFalse(priority.representative_stocks(path,directory,end,collect.TECH))

    def test_reused_code_never_inherits_old_nav_and_prelisting_nav_is_distinct(self):
        listed=dict(funds=[dict(name="ETF",code="510000.SH",found_date="2015-01-06",list_date="2015-01-08")])
        otc=dict(funds=[dict(name="T",code="510000.OF",found_date="2015-01-07"),
                        dict(name="no",code="51000X.OF",found_date="2015-01-01")])
        info=directory.fund_dates(listed,otc)
        self.assertEqual(info["dates"],{"510000.SH":["2015-01-06","2015-01-08"],"510000.OF":["2015-01-07",""]})
        self.write("request-usage/market-fund-dates.json",info)
        path=self.path/"asset-research/cycles/cycles.sqlite3"
        path.parent.mkdir(parents=True)
        dates=["2015-01-0"+str(d) for d in range(5,10)]
        with closing(sqlite3.connect(path)) as db,db:
            collect.setup(db)
            inputs.save_parts(db,"fund_nav",1,{c:[[d,i+1] for i,d in enumerate(dates)] for c in info["dates"]})
            inputs.save_parts(db,"fund_daily",2,{"510000.SH":[[d,i+2] for i,d in enumerate(dates)]})
        data=history.packet("fund","510000.SH",state=self.path)
        self.assertEqual(data["fields"],["date","close","unit_nav","premium_pct"])
        self.assertEqual(data["rows"],[[dates[1],None,2,None],[dates[2],None,3,None],[dates[3],5,4,25],[dates[4],6,5,20]])
        other=history.packet("fund","510000.OF",state=self.path)
        self.assertEqual(other["rows"],[[dates[2],3],[dates[3],4],[dates[4],5]])

    def test_premium_uses_only_same_share_same_day_and_omits_reset(self):
        days={
            "2022-07-01":{"close":2.35,"unit_nav":2.35},
            "2022-07-04":{"close":2.384,"unit_nav":.5992},
            "2022-07-05":{"close":.61,"unit_nav":.61,"previous_close":.596},
            "2022-07-06":{"close":.86,"unit_nav":.67,"previous_close":.61},
            "2022-07-07":{"close":.88},
            "2022-07-08":{"unit_nav":.68},
        }
        self.assertEqual(history.append_premiums(days),["2022-07-04"])
        self.assertEqual(days["2022-07-01"]["premium_pct"],0)
        self.assertEqual(days["2022-07-04"],{"close":2.384,"unit_nav":.5992})
        self.assertAlmostEqual(days["2022-07-06"]["premium_pct"],28.35821)
        self.assertFalse(any("premium_pct" in days[d] for d in ("2022-07-07","2022-07-08")))
        cash={"2026-09-30":{"close":100.007,"unit_nav":1.0}}
        self.assertEqual(history.append_premiums(cash),["2026-09-30"])
        self.assertNotIn("premium_pct",cash["2026-09-30"])

    def test_sparse_quarterly_pairs_use_both_reported_nav_series(self):
        sparse={"2023-12-29":dict(close=1.437,unit_nav=1.4381,accum_nav=1.3066),
                "2024-03-29":dict(close=1.346,unit_nav=.6705,accum_nav=1.2184),
                "2024-06-28":dict(close=.607,unit_nav=.607,accum_nav=1.103)}
        self.assertEqual(history.append_premiums(sparse),["2024-03-29"])
        self.assertEqual(sparse["2024-06-28"]["premium_pct"],0)
        # A real premium at comparable units must not disappear.
        cases={"2025-01-06":dict(close=1,unit_nav=1,accum_nav=1),
               "2025-01-07":dict(close=1.03,unit_nav=.71,accum_nav=.71)}
        self.assertFalse(history.append_premiums(cases))
        self.assertEqual(cases["2025-01-07"]["premium_pct"],45.07042)

    def test_current_reference_has_own_calendar_valuation_and_start(self):
        fund="510300.SH"
        master=directory.fund_dates(dict(funds=[
            dict(code=fund,name="测试",list_date="2025-02-17",index_code="000300.SH",index_name="沪深300"),
            dict(code="510000.SH",name="相似名称",index_name="沪深300"),
            dict(code="510001.SH",name="另一个指数",index_code="399300.CSI"),
        ]),dict(funds=[]))
        self.write("request-usage/market-fund-dates.json",master)
        path=self.path/"asset-research/cycles/cycles.sqlite3"
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db,db:
            collect.setup(db)
            inputs.save_parts(db,"fund_daily",1,{fund:[["2025-02-17",2.345]]})
            inputs.save_parts(db,"index_dailybasic",1,{"000300.SH":[["2015-01-05",12,13,2,71],["2015-01-07",14,None,1.7]]})
        p=history.packet("fund",fund,state=self.path)
        self.assertEqual(p["start"],"2025-02-17")
        self.assertNotIn("pe",p["fields"])
        ref=p["benchmark"]
        self.assertEqual(ref["fields"],["date","pe_ttm","pe","pb"])
        self.assertEqual(ref["rows"],[["2015-01-05",12,13,2],["2015-01-07",14,None,1.7]])
        self.assertEqual(ref["missing"],["2015-01-06"])
        for code in ("510000.SH","510001.SH","510300.OF"):
            self.assertNotIn("benchmark",history.packet("fund",code,state=self.path))

    def test_exact_hang_seng_link_uses_publisher_months_only(self):
        master=directory.fund_dates(dict(funds=[
            dict(code="513180.SH",name="恒科",index_code="HSTECH.HI",index_name="恒生科技"),
            dict(code="513181.SH",name="其他科技",index_code="HSSCITI.HI",index_name="恒生科技")
        ]),dict(funds=[]))
        self.write("request-usage/market-fund-dates.json",master)
        points=[dict(date="2026-09-30",value=28),dict(date="2026-11-30",value=30)]
        self.write("quote-output/valuation-history/index/HKTECH.json",
                   dict(kind="index",code="HKTECH",metrics=[dict(key="pe",unit="倍",points=points)]))
        b=history.packet("fund","513180.SH",state=self.path)["benchmark"]
        self.assertEqual((b["code"],b["reference"],b["rows"]),("HKTECH","HSTECH.HI",[]))
        self.assertEqual([p.get("value")for p in b["metrics"][0]["points"]],[28,None,30])
        self.assertNotIn("benchmark",history.packet("fund","513181.SH",state=self.path))

    def test_preserve_quarter_end_nav_but_only_mark_exchange_holidays(self):
        path=self.path/"asset-research/cycles/cycles.sqlite3"
        path.parent.mkdir(parents=True)
        etf,otc="510300.SH","510300.OF"
        dates=["2024-06-28","2024-06-30","2024-07-01","2024-07-03"]
        with closing(sqlite3.connect(path)) as db,db:
            collect.setup(db)
            inputs.save_parts(db,"fund_nav",1,{c:[[d,i+1] for i,d in enumerate(dates)] for c in (etf,otc)})
            inputs.save_parts(db,"fund_daily",2,{etf:[[dates[0],2],[dates[-1],3]]})
        data=history.packet("fund",etf,state=self.path)
        self.assertEqual(data["nav_non_sessions"],["2024-06-30"])
        self.assertEqual(data["missing"],["2024-07-02"])
        self.assertEqual(data["rows"][1],["2024-06-30",None,2,None])
        self.assertNotIn("nav_non_sessions",history.packet("fund",otc,state=self.path))
        self.assertNotIn("nav_non_sessions",history.packet("stock",etf,state=self.path))

    def test_no_intermarket_joins_anchor_all_dates_and_favour_liquid_trackers(self):
        recent="2026-12-21"
        listed=dict(funds=[dict(name="红利ETF",code=c,price_date=d,index_code=i,turnover_cny=a) for c,d,i,a in
                         (("515111.SH",recent,"300",30),("515112.SH",recent,"300",4000),
                          ("515113.SH","2026-07-01","500",5000),("515114.OF",recent,"600",8000))])
        off=dict(funds=[dict(name=n,code=c,found_date=b,nav_date=recent)for n,c,b in (
            ("中证银行指数-A","515114.OF","2019-01-01"),("中证银行指数-C","515115.OF","2020-01-01"),
            ("中证银行指数-A","515116.OF","2020-01-01"),("中证银行指数-HKD","515117.OF","2018-01-01"))])
        self.write("request-usage/public-funds.json",listed)
        self.write("request-usage/public-otc-funds.json",off)
        self.assertEqual(list(priority.focused_funds(self.path/"request-usage",recent)),[
            ("fund_daily","515112.SH"),("fund_nav","515114.OF"),("fund_nav","515115.OF")])
        days=collect.days_until(recent)
        self.assertEqual(sorted(priority.dispersed(days)),days)
        self.assertEqual(len({d[:4] for d in list(priority.dispersed(days))[:12]}),12)
        cat=defaultdict(dict)
        cat["sector"]={"886033.TI":"共封装光学(CPO)","885959.TI":"PCB概念"}
        with patch.object(collect,"STATE",self.path),patch.object(collect,"recent_assets",return_value=()):
            jobs=list(collect.job_plan(NOW,cat))
        navdays=[j.first for j in jobs if j.feed=="fund_nav" and not j.symbol]
        self.assertEqual(sorted(navdays),days)
        for code in (*collect.ETF,"515112.SH"):
            focus=[j for j in jobs if j.symbol==code]
            self.assertEqual([j.feed for j in focus],["fund_daily","fund_nav"])
            self.assertEqual(focus[1].params(),dict(ts_code=code,start_date="20150101",end_date="20261221"))
            self.assertNotEqual(focus[0].key(),focus[1].key())
        self.assertEqual([j.feed for j in jobs if j.symbol=="515114.OF"],["fund_nav"])
        self.assertFalse(any(j.symbol=="515114.SH" for j in jobs))
        self.assertLess(next(i for i,j in enumerate(jobs) if j.symbol=="886033.TI"),150)
        self.assertLess(next(i for i,j in enumerate(jobs) if j.symbol=="515114.OF"),400)

    def test_archives_rotate_pending_calls_even_when_monthly_pass_is_far_ahead(self):
        cat=defaultdict(dict)
        cat["sector"]={"980027.SZ":"储能电池","000812.SH":"能源","000813.SH":"材料"}
        end="2026-12-21"
        leaders=("601001.SH","601002.SH","601003.SH")
        anchors=collect.ranks(collect.days_until(end))[0]
        recorded={collect.Job(f,d,d).key() for d in anchors[:70]
                  for f in ("daily","daily_basic","fund_nav","fund_daily","ths_daily")}
        recorded.update(["index_daily/000812.SH/2015-01-01","daily/601001.SH/2015-01-01"])
        with patch.object(collect,"STATE",self.path),patch.object(collect,"recent_assets",return_value=()), \
                patch.object(collect,"representative_stocks",return_value=leaders), \
                patch.object(collect,"overview_gaps",return_value=([],[])):
            jobs=list(collect.job_plan(NOW,cat,recorded=recorded))
        start=next(i for i,j in enumerate(jobs) if j.symbol in leaders)
        self.assertEqual([j.symbol for j in jobs[start:start+6]],
                         ["601002.SH","000813.SH","","601003.SH","980027.SZ",""])
        self.assertEqual(jobs[start+2].first,anchors[70])
        self.assertEqual(len([j for j in jobs if j.symbol=="980027.SZ"]),1)
        self.assertEqual(len([j for j in jobs if j.feed=="fund_nav" and not j.symbol]),len(anchors)-70+sum(
            len(group) for group in collect.ranks(collect.days_until(end))[1:]))

    def test_capitalisation_has_its_own_turn_and_hot_themes_are_validated(self):
        cat=defaultdict(dict)
        cat["sector"]={"885011.TI":"甲","885022.TI":"乙","000812.SH":"能源","000813.SH":"材料"}
        hot={"trade_date":"2026-12-21","items":[{"code":"885022.TI"},{"code":"885022.TI"},
                  {"code":"885999.TI"}, None, {"code":"000812.SH"},{"code":[]}]}
        def plan(day):
            self.write("sector-hot.json",dict(hot,trade_date=day))
            caps=["2022-01-04","2022-01-05","2022-03-29","2022-05-27","2023-12-15"]
            with patch.object(collect,"PUBLIC",self.path),patch.object(collect,"STATE",self.path),\
                    patch.object(collect,"recent_assets",return_value=()),\
                    patch.object(collect,"representative_stocks",return_value=()),\
                    patch.object(collect,"overview_gaps",return_value=(caps,[])):
                return list(collect.job_plan(NOW,cat))
        jobs=plan("2026-12-21")
        names=[job.symbol for job in jobs]
        self.assertNotIn("885999.TI",names)
        self.assertEqual(names.count("885022.TI"),1)
        self.assertLess(names.index("885022.TI"),names.index("000812.SH"))
        start=names.index("000812.SH")
        self.assertEqual([(j.feed,j.first) for j in jobs[start+1:start+3]],
                         [("daily_basic","2015-01-05"),("daily_basic","2023-12-15")])
        self.assertEqual(names[start+3],"000813.SH")
        names=[job.symbol for job in plan("2026-12-18")]
        self.assertGreater(names.index("885022.TI"),names.index("000812.SH"))

    def test_night_notice_covers_pending_fund_and_industry_without_stealing_a_cooled_slot(self):
        now=NOW.replace(hour=23,minute=22,second=20)
        cases=[("fund_daily",0),("fund_nav",0),("ths_daily",0),("sw_daily",0),("index_dailybasic",0),
               ("daily",0),("fund_daily",30)]
        for feed,cool in cases:
            events=[]
            class Client(collect.ArchiveClient):
                def request_primary(self,api,params,**options):
                    events.append(api)
                    return []
            day="2026-12-18"
            with closing(sqlite3.connect(":memory:")) as db,patch.object(collect,"shanghai_now",return_value=now),\
                    patch.object(collect,"ArchiveClient",Client),patch.object(collect,"archive_blocked",return_value=False),\
                    patch.object(collect,"closing_publication",return_value=None),patch.object(collect,"inputs",return_value={}),\
                    patch.object(collect,"options",return_value=iter([collect.Job(feed,day,day)])),\
                    patch.object(collect,"gate_state",return_value=(cool,0,'')),patch.object(collect,"store",return_value=0),\
                    patch.object(collect,"PUBLIC",self.path),patch.object(collect,"ARCHIVE",self.path):
                collect.setup(db)
                collect.collect(db,announce=lambda t:events.append(t))
            self.assertEqual(events,[] if cool else [now,feed])
    def test_old_nav_pages_yield_one_slot_and_resume_exactly_once(self):
        def run(day,other):
            now=NOW.replace(hour=22,minute=22,second=20)
            jobs=[collect.Job("fund_nav",day,day),other,collect.Job("daily","2018-05-08","2018-05-08")]
            calls=[]
            class Stub(collect.ArchiveClient):
                def request_primary(self,api,params,**options):
                    calls.append((api,params.get("offset",0)))
                    return []
            def save(db,job,rows,stamp):
                if job.feed=="fund_nav" and job.first==day and not job.offset:
                    db.execute("INSERT INTO pages VALUES(?,?,?,?)",(job.key(),3900,"000001.OF",b""))
                    return "page"
                return 1
            with closing(sqlite3.connect(":memory:")) as db,patch.object(collect,"shanghai_now",return_value=now),\
                patch.object(collect,"ArchiveClient",Stub),patch.object(collect,"archive_blocked",return_value=False),\
                patch.object(collect,"closing_publication",return_value=None),\
                patch.object(collect,"inputs",return_value={}),patch.object(collect,"options",return_value=iter(jobs)),\
                patch.object(collect,"gate_state",return_value=(0,0,'')),patch.object(collect,"store",side_effect=save),\
                patch.object(collect,"PUBLIC",self.path),patch.object(collect,"ARCHIVE",self.path):
                collect.setup(db)
                collect.collect(db)
            return calls
        other=collect.Job("daily_basic","2019-12-10","2019-12-10")
        old=[("fund_nav",0),("daily_basic",0),("fund_nav",3900),("daily",0)]
        self.assertEqual(run("2018-12-31",other),old)
        self.assertEqual(run("2026-12-18",other),[old[0],old[2],old[1],old[3]])
        self.assertEqual(run("2019-12-31",collect.Job("fund_nav","2018-12-31","2018-12-31")),
                         [old[0],old[2],old[0],old[3]])

    def test_verified_closes_only_fill_the_matching_family_and_no_estimates(self):
        from closing_universe import CSI_SOURCE,CNI_SOURCE
        path=self.path/"research.sqlite3"
        rows=[("sector","000812.SH",CSI_SOURCE),("sector","980027.SZ",CNI_SOURCE),
              ("sector","801730.SI","sxdata_daily"),("index","000001.SH","sxdata_daily"),
              ("sector","000999.SH",CSI_SOURCE),("stock","000812.SH",CSI_SOURCE),
              ("sector","000813.SH","estimate"),("sector","881998.TI","index_daily")]
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source)")
            db.executemany("INSERT INTO bars VALUES(?,?,'2015-01-05',12,10,20,?)",rows)
        for n,(kind,code,origin) in enumerate(rows):
            series={}
            history.append_research(path,kind,code,series,{})
            self.assertEqual(len(series),int(n<4),(kind,code,origin))
            if series:
                self.assertEqual(series["2015-01-05"]["close"],12)

    def test_verified_old_valuations_reuse_existing_units_never_overwrite_raw(self):
        day="2026-12-18"
        path="stock-"+day+".json"
        code="600000.SH"
        self.write(path,dict(trade_date=day,items={
            code:dict(pe_ttm=7.5,pb=-1,market_cap=125.123456,turnover_rate=0,dv_ttm=4.4),
            "600000.SI":dict(pe_ttm=80),"600001.SH":dict(pe_ttm=True)}))
        self.write("stock-2026-12-17.json",dict(trade_date=day,items={code:dict(pe_ttm=3)}))
        self.write("stock-2026-12-21.json",dict(trade_date="2026-12-21",items={code:dict(pe_ttm=3)}))
        with closing(sqlite3.connect(":memory:")) as db:
            collect.setup(db)
            self.assertEqual(priority.cache_stock_values(db,NOW,self.path,minimum=1),1)
            self.assertEqual(priority.cache_stock_values(db,NOW,self.path,minimum=1),0)
            self.assertEqual(collect.flush_due(db,NOW,force=True),1)
            old,sources=history.read_series(db,"stock",code)
            self.assertEqual(sources,{"stock_valuation":day})
            self.assertEqual(old[day],dict(pe_ttm=7.5,pb=-1,market_cap=125.123456,turnover_rate=0,dv_ttm=4.4))
            inputs.save_parts(db,"daily_basic",1,{code:[[day,101,7.79]]})
            fresh,sources=history.read_series(db,"stock",code)
            self.assertEqual(fresh[day],dict(close=101,pe_ttm=7.79))
            self.assertNotIn("stock_valuation",sources)

    def test_publication_does_not_turn_early_empty_into_a_two_hour_delay(self):
        with closing(sqlite3.connect(":memory:")) as db:
            collect.setup(db)
            def at(h,m):
                return NOW.replace(hour=h,minute=m,second=3)
            def due(h,m):
                return collect.closing_publication(db,at(h,m))
            self.assertIsNone(due(19,21))
            first=due(19,22)
            self.assertEqual(first.params(),{"trade_date":"20261221"})
            collect.enqueue_receipt(db,first,at(18,45),"empty",0,7200)
            self.assertEqual(due(19,22),first)
            collect.enqueue_receipt(db,first,at(19,22),"empty",0,7200)
            self.assertIsNone(due(19,30))
            self.assertEqual(due(19,43),first)
            collect.enqueue_receipt(db,first,at(19,43),"ok",1400,collect.DONE)
            self.assertIsNone(due(21,1))
            self.assertEqual(due(21,8),first)
            collect.enqueue_receipt(db,first,at(21,8),"ok",1400,collect.DONE)
            self.assertIsNone(due(23,59))
            self.assertIsNone(collect.closing_publication(db,at(21,8).replace(day=20)))
            self.assertTrue(collect.archive_blocked(at(21,0),self.path/"ledger",publishing=True))

    def test_side_publication_respects_known_symbols_and_preserves_verified_values(self):
        day="2026-12-21"
        job=collect.Job("ths_daily",day,day)
        folder=self.path
        cat={"sector":{"885959.TI":"PCB概念","886033.TI":"CPO"}}
        good=dict(ts_code="885959.TI",trade_date="20261221",close=123,pct_change=3)
        other={**good,"ts_code":"886033.TI"}
        rows=[good,other,{**other,"close":125},{**good,"ts_code":"000001.SH"},
              {**good,"trade_date":"20261218","close":119}]
        self.assertEqual(collect.publish_current_rows(job,rows,cat,NOW,folder),1)
        saved=folder/"sector-reference.json"
        initial=saved.read_bytes()
        self.assertEqual(set(json.loads(initial)["quotes"]),{"885959.TI"})
        self.assertFalse(collect.publish_current_rows(job,[],cat,NOW,folder))
        self.assertFalse(collect.publish_current_rows(job,rows,cat,NOW.replace(day=22),folder))
        self.assertEqual(initial,saved.read_bytes())
        self.assertEqual(collect.publish_current_rows(job,[other],cat,NOW,folder),1)
        self.assertEqual(set(json.loads(saved.read_bytes())["quotes"]),set(cat["sector"]))

    def test_publication_gate_reserves_only_one_due_call_no_backlog(self):
        calls=[]
        now=NOW.replace(hour=19,minute=22,second=5)
        class Stub(collect.ArchiveClient):
            def request_primary(self,api,params,**options):
                calls.append((api,params,self.publishing))
                return [{"ts_code":"885959.TI","trade_date":"20261221","close":64.37,"pct_change":4.2}]
        with closing(sqlite3.connect(":memory:")) as db,patch.object(collect,"shanghai_now",return_value=now),\
             patch.object(collect,"ArchiveClient",Stub),patch.object(collect,"urgent_gaps",return_value=True),\
             patch.object(collect,"inputs",return_value={"sector":{"885959.TI":"PCB概念"}}),\
             patch.object(collect,"gate_state",return_value=(0,0,'')),\
             patch.object(collect,"PUBLIC",self.path),patch.object(collect,"ARCHIVE",self.path):
            collect.setup(db)
            collect.collect(db)
            collect.collect(db)
            self.assertEqual(calls,[("ths_daily",{"trade_date":"20261221"},True)])
            self.assertTrue((self.path/"sector-reference.json").exists())
            series,_=history.read_series(db,"sector","885959.TI")
            self.assertEqual(series["2026-12-21"]["close"],64.37)
