"""Long history ingestion: dates, native units, low priority and sparse charts."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cycle_collect as c
import cycle_history as history
import cycle_inputs as i
from pipeline.stock_api import _Failure


DAY="2015-01-05"
CODE="000001.SH"
STAMP=c.shanghai_now(datetime(2026,12,21,20))


def row(code=CODE,day=DAY,**fields):
    return dict(ts_code=code,trade_date=day.replace("-",""),**fields)


class CycleTest(unittest.TestCase):
    def test_foreign_index_disclosures_keep_actual_dates_gaps_and_valid_sources(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"quote-output/valuation-history/index/HKTECH.json"
            path.parent.mkdir(parents=True)
            url="https://www.hsi.com.hk/content/dam/wpb/hsil/en_hk/monthly_roundup/content/20250303T000000.pdf#page=8"
            m={"key":"pe","unit":"倍","basis":"月报","points":[
                {"date":"2024-12-31","value":-9.5,"source_url":"https://invalid.example.com/"},
                {"date":"2025-02-28","value":14,"source_url":url},
                {"date":"2025-03-01","value":16}]}
            data=dict(kind="index",code="HKTECH",metrics=[m])
            path.write_text(json.dumps(data))
            p=history.packet("index","HKTECH",state=root)
            self.assertFalse(p["rows"])
            item,=p["metrics"]
            self.assertEqual(item["points"],[
                {"date":"2024-12-31","value":-9.5},
                {"date":"2025-01-28","value":None,"missing":True},
                {"date":"2025-02-28","value":14,"source_url":url}])
            path.write_text(json.dumps(dict(data,code="HSI")))
            self.assertNotIn("metrics",history.packet("index","HKTECH",state=root))
            path.write_bytes(b"{")
            self.assertNotIn("metrics",history.packet("index","HKTECH",state=root))
            self.assertFalse(history.disclosed_metrics(root,"../stock"))


    def test_hsi_annual_source_is_constrained_to_year_and_official_page(self):
        import valuation_hk_monthly as hk
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"quote-output/valuation-history/index/HSI.json"
            path.parent.mkdir(parents=True)
            source=hk.book_link(2015)
            pts=[dict(date=d,value=11.42,source_url=u) for d,u in [
                ("2015-01-30",source),("2015-02-27",hk.book_link(2016)),
                ("2015-03-31",source.replace("www.hkex","test.hkex"))]]
            path.write_text(json.dumps(dict(kind="index",code="HSI",metrics=[
                dict(key="pe",unit="倍",points=pts)])))
            m,=history.disclosed_metrics(root,"HSI")
            self.assertIn("港交所",m["basis"])
            self.assertEqual([p.get("source_url") for p in m["points"]],[source,None,None])

    def test_valid_windows_and_non_synthetic_dates(self):
        self.assertTrue(history.valid_date("2015-01-05"))
        self.assertFalse(history.valid_date("2015-01-01"))
        self.assertFalse(history.valid_date("2020-01-31"))
        self.assertTrue(history.valid_date("2015-01-02","HK"))
        self.assertFalse(history.valid_date("2015-01-03","HK"))
        self.assertEqual(len(c.days_until("2026-12-18")),2907)
        days=c.days_until("2026-12-18")
        anchors,weeks,rest=c.ranks(days)
        self.assertEqual(set(anchors+weeks+rest),set(days))
        self.assertEqual(len(anchors+weeks+rest),len(days))
        self.assertIn("2015-01-30",anchors)
        self.assertNotIn("2026-12-18",anchors)
        self.assertNotIn("2016-01-01",anchors)

    def test_prioritize_cap_gap_without_promoting_live_values_or_mixing_volumes(self):
        days=["2021-11-12","2021-11-15","2023-03-01","2023-03-02","2023-03-03"]
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"fundamentals.json"
            self.assertEqual(c.overview_gaps(days,path),([],[]))
            path.write_text(json.dumps({"as_of":days[-2],"market_cap":999,"history":[
                {"date":days[-3],"market_cap":150,"trading_volume":40,"volume_basis":"交易所汇总"},
                {"date":days[-2],"market_cap":125,"trading_volume":60,"volume_basis":"逐股合计"},
                {"date":days[-1],"market_cap":300}]}))
            caps,volume=c.overview_gaps(days,path)
            self.assertEqual(caps,[days[1],days[-1]])
            self.assertEqual(volume,[days[1],days[-3],days[-1]])
            jobs=list(c.market_probes(caps,volume))
            self.assertEqual({j.first for j in jobs},{days[1],days[-1]})
            self.assertTrue(all(j.first==j.last and not j.symbol for j in jobs))
            self.assertEqual({j.feed for j in jobs},{"daily","daily_basic"})

    def test_overseas_holiday_repetitions_excluded_on_read_and_import(self):
        for m,n in (("US",3009),("HK",2945)):
            self.assertEqual(sum(d<="2026-12-18" for y in range(2015,2027)
                                 for d in history.known_sessions(m,y)),n)
        for code,d in (("SPX","2024-12-25"),("DJI","2020-11-26"),("HSI","2023-09-08")):
            with self.subTest(code=code):
                # Simply testing for zero change would lose genuine trades.
                r=[row(code,d,close=10),row(code,"2024-12-24",close=10,pre_close=10)]
                x=i.normalize("index_global",r,"2020-01-01","2026-12-18",symbol=code)
                self.assertEqual([(q[0],q[1]) for q in x[code]],[("2024-12-24",10)])
                with closing(sqlite3.connect(":memory:")) as db:
                    c.setup(db)
                    i.save_parts(db,"index_global",1,{code:[[d,10],["2024-12-24",10]]})
                    days,sources=history.read_series(db,"index",code)
                    self.assertEqual(list(days),["2024-12-24"])
                    self.assertEqual(sources,{"index_global":"2024-12-24"})

    def test_duplicate_date_mismatch_and_nonpositive_value(self):
        rows=[row(close=10),row(close=12),row(day="2015-01-01",close=12),
              row(day="2015-01-06",close=-1)]
        self.assertFalse(i.normalize("index_daily",rows,"2015-01-01","2015-01-06",symbol=CODE))
        with self.assertRaises(_Failure):
            i.normalize("index_daily",[row(code="000300.SH",close=11)],DAY,DAY,symbol=CODE)
        with self.assertRaises(_Failure):
            i.normalize("index_daily",[row(close=11)],"2026-01-01","2026-01-31",symbol=CODE)

    def test_per_provider_turnover_scaling_and_valuation_unit(self):
        codes={"index_daily":CODE,"index_dailybasic":CODE,"daily_basic":"600000.SH","fund_daily":"510300.SH",
               "sw_daily":"801780.SI","ths_daily":"881121.TI","index_global":"HKTECH"}
        for feed,code in codes.items():
            r=row(code,close=10,pre_close=8,amount=12,vol=234,pe_ttm=17,total_mv=12560000000,high=12,low=9)
            values=i.normalize(feed,[r],DAY,DAY,symbol=code)
            h=dict(zip(history.FIELDS[feed],values[code][0][1:]))
            if "amount" in h:
                self.assertEqual(h["amount"],120000 if feed in ("index_global","sw_daily") else 12000)
            if "volume" in h:
                self.assertEqual(h["volume"],2340000 if feed=="sw_daily" else 23400)
            if "market_cap" in h:
                self.assertEqual(h["market_cap"],1256000 if feed in ("daily_basic","sw_daily") else 125.6)
        self.assertIsNone(i.observations("index_global",r,DAY,"HSI")[3])

    def test_issuer_gap_needs_trade_dates_matching_closes_and_confirmed_turnover_units(self):
        from cycle_index_repair import verified_csi
        dates = ("2021-05-10","2021-05-11","2021-05-12")
        days = {dates[0]:dict(close=100,amount=1253000000,volume=610),
                dates[2]:dict(close=104,previous_close=102,amount=1264000000,volume=615)}
        packet = dict(success=True,code="200",data=[dict(indexCode="000510",tradeDate=d.replace("-",""),
             open=99,high=110,low=98,changePct=2,close=cl,tradingValue=amt,tradingVol=v)
             for d,cl,amt,v in zip(dates,(100,102,104),(12.53,15.11,12.64),(610,690,615))])
        def get():
            return verified_csi("000510.SH",packet,dates,days)
        point=get()
        self.assertEqual(point[:5],[dates[1],102,2,690,1511000000])
        days[dates[0]]["volume"]=61000
        self.assertIsNone(get()[3])
        self.assertEqual(get()[4],point[4])
        days[dates[2]]["amount"]=1259505000
        self.assertIsNone(get()[4])
        for key,value in [("close",100),("tradeDate","20210512"),("indexCode","000300"),("low",101)]:
            old=packet["data"][1][key]
            packet["data"][1][key]=value
            with self.assertRaises(ValueError):
                get()
            packet["data"][1][key]=old
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            i.save_parts(db,"index_csi_gap",2,{"000510.SH":[point]})
            i.save_parts(db,"index_daily",3,{"000510.SH":[[dates[1],102.002]]})
            values,_=history.read_series(db,"index","000510.SH")
            self.assertEqual(values[dates[1]]["close"],102.002)
            self.assertEqual(values[dates[1]]["amount"],1511000000)

    def test_cni_trade_volume_uses_reported_millions_and_exact_market(self):
        from cycle_index_repair import verified_cni
        dates = ("2021-05-10","2021-05-11","2021-05-12")
        days = {dates[0]:dict(close=100,amount=1253000000,volume=6102000),
                dates[2]:dict(close=104,previous_close=102,amount=1264000000,volume=6151000)}
        data = {"indexCode":"399001","item":["timestamp","current","high","open","low","close","percent","amount","volume"],
                "data":[[d,cl,110,99,98,cl,"2%",a,v]
                     for d,cl,a,v in zip(reversed(dates),(104,102,100),(12.64,15.11,12.53),(6.15,6.90,6.10))]}
        response = dict(code=200,data=data)
        result=verified_cni("399001.SZ",response,dates,days)
        self.assertEqual(result[3:5],[6900000,1511000000])
        days[dates[2]]["volume"]=615100
        self.assertIsNone(verified_cni("399001.SZ",response,dates,days)[3])
        with self.assertRaises(ValueError):
            verified_cni("399001.SH",response,dates,days)
        data["data"][1][0]=dates[0]
        with self.assertRaises(ValueError):
            verified_cni("399001.SZ",response,dates,days)

    def test_local_nav_uses_whole_snapshots_and_late_revisions_only(self):
        with TemporaryDirectory() as root, closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            folder = Path(root)
            path = folder/("fund_nav-"+DAY)
            path.mkdir()
            a = dict(ts_code="000001.OF",nav_date="20150105",ann_date="20150106",unit_nav=.995)
            b = {**a,"ts_code":"000011.OF","unit_nav":1.02}
            c.publish(path/"complete.json",{"rows":2})
            c.publish(path/"0000000.json",{"rows":[a]})
            self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            c.publish(path/"0000001.json",{"rows":[b]})
            self.assertEqual(c.cached_nav(db,STAMP,folder),2)
            self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            c.flush_due(db,STAMP,force=True)
            data,_ = history.read_series(db,"fund","000001.OF")
            self.assertEqual(data[DAY],{"unit_nav":.995})
            valid = dict(schema_version=1,nav_date=DAY,count=2,
                         checked_at=STAMP.isoformat(),rows=[{**a,"accum_nav":1.2},b])
            c.publish(path/"validated-nav.json",valid)
            self.assertEqual(c.cached_nav(db,STAMP,folder),2)
            c.flush_due(db,STAMP,force=True)
            data,_ = history.read_series(db,"fund","000001.OF")
            self.assertEqual(data[DAY],{"unit_nav":.995,"accum_nav":1.2})
            self.assertFalse(history.read_series(db,"fund","000001.SH")[0])
            self.assertEqual(db.execute("select count(*) from receipts").fetchone()[0],1)

    def test_nav_replacement_with_equal_timestamps_retries_then_stays_quiet(self):
        import os
        with TemporaryDirectory() as root, closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            folder = Path(root)
            path = folder/("fund_nav-"+DAY)
            path.mkdir()
            stamp = 1_750_000_000_000_000_000
            def put(name, value):
                dest = path/name
                c.publish(dest,value)
                os.utime(dest,ns=(stamp,stamp))
            a = dict(ts_code="000001.OF",nav_date="20150105",ann_date="20150106",unit_nav=.995)
            b = dict(a,ts_code="000011.OF")
            put("complete.json",{"rows":2})
            put("0000000.json",{"rows":[a]})
            self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            put("0000001.json",{"rows":[b]})
            self.assertEqual(c.cached_nav(db,STAMP,folder),2)
            self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            for value in (1.23,1.24):
                put("validated-nav.json",dict(schema_version=1,nav_date=DAY,count=2,
                    checked_at=STAMP.isoformat(),rows=[dict(a,accum_nav=value),b]))
                self.assertEqual(c.cached_nav(db,STAMP,folder),2)
                self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            c.flush_due(db,STAMP,force=True)
            rows,_=history.read_series(db,"fund","000001.OF")
            self.assertEqual(rows[DAY]["accum_nav"],1.24)

    def test_local_nav_ignores_wrong_dates_conflicted_shares_and_future_filings(self):
        with TemporaryDirectory() as root, closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            folder = Path(root)
            path = folder/("fund_nav-"+DAY)
            path.mkdir()
            a = dict(ts_code="000001.OF",nav_date="20150105",ann_date="20150106",unit_nav=.995)
            c.publish(path/"complete.json",{"rows":1})
            c.publish(path/"0000000.json",{"rows":[{**a,"nav_date":"20150102"}]})
            self.assertEqual(c.cached_nav(db,STAMP,folder),0)
            valid = dict(schema_version=1,nav_date=DAY,count=4,
                         checked_at=STAMP.isoformat(),rows=[a,{**a,"unit_nav":1.12},
                         {**a,"ts_code":"000003.OF","ann_date":"20261222"},
                         {**a,"ts_code":"000002.OF"}])
            c.publish(path/"validated-nav.json",valid)
            self.assertEqual(c.cached_nav(db,STAMP,folder),1)
            c.flush_due(db,STAMP,force=True)
            self.assertFalse(history.read_series(db,"fund","000001.OF")[0])
            self.assertTrue(history.read_series(db,"fund","000002.OF")[0])
            self.assertFalse(history.read_series(db,"fund","000003.OF")[0])

    def test_reported_losses_are_not_dropped_from_history(self):
        raw = row("399998.SZ",pe=-72.3163,pe_ttm=-61.4598,pb=4.8529)
        v=i.observations("index_dailybasic",raw,DAY,"399998.SZ")
        self.assertEqual(v[1:4],[-61.4598,-72.3163,4.8529])
        raw.update(pe=0,pe_ttm=None)
        self.assertEqual(i.observations("index_dailybasic",raw,DAY,"399998.SZ")[1:3],[None,None])
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(history.SCHEMA)
            db.execute("pragma user_version=1")
            ok=c.Job("index_dailybasic",c.START,DAY,"399998.SZ",tag="index_dailybasic/399998.SZ/"+c.START)
            c.enqueue_receipt(db,ok,STAMP,"ok",11,3600)
            c.setup(db)
            self.assertEqual(db.execute("select retry from receipts").fetchone()[0],0)
            c.enqueue_receipt(db,ok,STAMP,"ok",11,3600)
            c.setup(db)
            self.assertGreater(db.execute("select retry from receipts").fetchone()[0],0)

    def test_identical_benchmark_valuation_match_is_field_specific(self):
        dates = history.known_sessions("CN",2020)[:65]
        middle = dates[32]
        per = {d:dict(close=120,previous_close=121,amount=123000,volume=90,pe=12,pb=1.04) for d in dates}
        days = {d:dict(v) for d,v in per.items()}
        del days[middle]["pe"], days[middle]["pb"]
        days[dates[8]]["pb"]=1.05
        self.assertEqual(history.supplement_dual("399016.SZ",days,per),{})
        self.assertEqual(history.supplement_dual("399300.SZ",days,per),{"pe":[middle]})
        self.assertEqual(days[middle]["pe"],12)
        self.assertNotIn("pb",days[middle])
        del days[middle]["pe"]
        days[middle]["close"]=121
        self.assertFalse(history.supplement_dual("399300.SZ",days,per))

    def test_exchange_membership_is_time_aware(self):
        self.assertEqual(len(i.components("daily_info","2019-07-19")),1)
        self.assertEqual(len(i.components("daily_info","2019-07-22")),2)
        self.assertEqual(len(i.components("sz_daily_info","2021-04-02")),3)
        self.assertEqual(len(i.components("sz_daily_info","2021-04-06")),2)
        self.assertEqual(len(i.components("margin","2023-02-10")),2)
        self.assertEqual(len(i.components("margin","2023-02-13")),3)
        sz=[row(code,vol=230,amount=1800,total_mv=600000000) for code in ("中小板","主板A股","创业板")]
        self.assertNotIn(DAY,i.sheets("sz_daily_info",sz[1:],DAY,DAY))
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            for feed,rows in (("sz_daily_info",sz),("daily_info",[row("SH_A",vol=1,amount=2,total_mv=12)]),
                              ("margin",[row(exchange_id=ex,rzye=15000000) for ex in ("SSE","SZSE")])):
                c.store(db,c.Job(feed,DAY,DAY),rows,STAMP)
            days,_=history.read_market(db)
            self.assertEqual(days[DAY]["trading_volume"],100000690)
            self.assertEqual(days[DAY]["market_cap"],3000000000)
            self.assertEqual(days[DAY]["financing_pct"],1)

    def test_spare_slots_not_blocked_overnight_by_opening_minute(self):
        with TemporaryDirectory() as root:
            ledger=Path(root)/'priority.db'
            now=STAMP.replace(hour=17,minute=20,second=10)
            with closing(sqlite3.connect(ledger)) as q:
                q.execute("create table recovery_gaps(kind,gap_key,missing_since,last_seen,resolved_at)")
                q.execute("insert into recovery_gaps values('quote','index_minute|2026-12-21|sh000001',?,?,null)",
                          (now.timestamp()-1400,now.timestamp()))
                q.commit()
                self.assertTrue(c.urgent_gaps(ledger,now))
                self.assertFalse(c.archive_blocked(now,ledger))
                for s in (0,1,47,49,55,59):
                    self.assertTrue(c.archive_blocked(now.replace(second=s),ledger))
                for h in (19,20,21):
                    self.assertTrue(c.archive_blocked(now.replace(hour=h,minute=0),ledger))
                q.execute("insert into recovery_gaps values('quote','stock|2026-12-21|601988.SH',?,?,null)",
                          (now.timestamp()-1400,now.timestamp()))
                q.commit()
                self.assertTrue(c.archive_blocked(now,ledger))

    def test_priority_uses_only_public_codes_already_in_local_views(self):
        with TemporaryDirectory() as root:
            catalog={"stock":{"600000.SH":""},"sector":{"881002.TI":""}}
            with closing(sqlite3.connect(Path(root)/"research.sqlite3")) as conn:
                conn.execute("CREATE TABLE watched(kind,code,stamp)")
                conn.executemany("INSERT INTO watched VALUES(?,?,?)", [
                    ("sector","881002.TI",STAMP.timestamp()-6),("stock","600000.SH",STAMP.timestamp()),
                    ("stock","600001.SH",STAMP.timestamp()),("stock","100000",STAMP.timestamp())])
                conn.commit()
            self.assertEqual(c.recent_assets(STAMP,catalog,Path(root)),
                             [("daily_basic","600000.SH"), ("daily","600000.SH"), ("ths_daily","881002.TI")])

    def test_only_known_trading_days_are_unobserved(self):
        rows=[["2015-01-09",4],["2015-01-13",5]]
        self.assertEqual(history.missing_sessions(CODE,rows),["2015-01-12"])
        self.assertFalse(history.missing_sessions("006327.OF",rows))
        self.assertEqual(history.missing_sessions("00700.HK",rows),["2015-01-12"])
        self.assertFalse(history.missing_sessions("00700.HK",[["2023-08-31"],["2023-09-04"]]))
        self.assertFalse(history.missing_sessions("HSI",[["2023-09-07"],["2023-09-11"]]))
        self.assertFalse(history.missing_sessions("SPX",[["2025-01-08"],["2025-01-10"]]))
        self.assertFalse(history.missing_sessions("HKTECH",[["2026-12-24"],["2026-12-28"]]))

    def test_exchange_sums_never_spliced_with_individual_turnover(self):
        with closing(sqlite3.connect(":memory:")) as db,db:
            c.setup(db)
            i.save_market(db,"daily_info",{DAY:{"sh_amount":1,"sh_volume":2}})
            i.save_market(db,"sz_daily_info",{DAY:{"sz_amount":10,"sz_volume":20}})
            i.save_market(db,"daily_basic",{DAY:{"sh_count":3,"sz_count":4}})
            i.save_market(db,"daily",{DAY:{"daily_amount":10,"daily_volume":20,
                                           "advances":4,"daily_sh":3,"daily_sz":4}})
            days,_=history.read_market(db)
            self.assertEqual(days[DAY]["trading_amount"],11)
            self.assertEqual(days[DAY]["individual_amount"],10)
            self.assertEqual(days[DAY]["trading_volume"],22)
            self.assertEqual(days[DAY]["individual_volume"],20)

    def test_merge_local_research_and_overview_without_price_or_basis_changes(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            path=root/"asset-research/research.sqlite3"
            path.parent.mkdir()
            with closing(sqlite3.connect(path)) as db,db:
                db.execute("CREATE TABLE bars(kind,code,day,close,pre_close,pct_chg,source)")
                db.executemany("INSERT INTO bars VALUES('index',?,?,?,?,?,?)",
                   [(CODE,DAY,12,10,20,"index_daily"),(CODE,"2015-01-06",60,55,1,"estimate")])
            p=history.packet("index",CODE,state=root)
            self.assertEqual(len(p["rows"]),1)
            self.assertEqual(p["rows"][0][1],12)
            series={DAY:{"close":13}}
            history.append_research(path,"index",CODE,series,{})
            self.assertEqual(series[DAY],{"close":13})
            q=root/"quote-output/market-fundamentals.json";q.parent.mkdir()
            q.write_text(json.dumps({"as_of":DAY,"history":[{"date":DAY,"market_cap":88,
                "trading_volume":25,"volume_basis":"逐股普通成交","trading_amount":23,
                "amount_source":"daily.amount+ah_amount.v1"},{"date":"2015-01-06","market_cap":77}]}))
            records={DAY:{"trading_volume":30}}
            history.append_overview(q,records,{})
            self.assertEqual(records,{DAY:{"market_cap":88,"trading_volume":30,"individual_volume":25,
                                           "individual_amount":23}})

    def test_daily_index_verified_repair_is_bounded_and_primary_has_precedence(self):
        import cycle_index_repair as repair
        dates=("2021-05-10","2021-05-11","2021-05-12")
        day0,day1,day2=dates
        rows=[[day0,10,10.11,11,9,99],[day1,10.3,10.5,10.8,10.1,64],
              [day2,10.9,11.4,11.55,10.8,92]]
        data={"data":{"sh000001":{"day":rows}}}
        neighbors={day0:dict(close=10.111,volume=9900),day1:dict(pe_ttm=16),
                   day2:dict(previous_close=10.498,close=11.399,volume=9200)}
        self.assertEqual(list(repair.candidates(neighbors)),[dates])
        p=repair.verified("sh000001",data,dates,neighbors)
        self.assertEqual((p[0],p[1],p[3],p[4]),(day1,10.5,6400,None))
        rows[1][2]=10.6
        with self.assertRaises(ValueError):
            repair.verified("sh000001",data,dates,neighbors)
        rows[1][2]=10.5
        values=[[d,12] for d in c.days_until(day0)[:-1]]+[[day0,10.111,None,9900],
                [day2,11.399,None,9200,None,None,None,None,10.498]]
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            i.save_parts(db,"index_daily",1,{CODE:values})
            seen=[]
            def fetch(url):
                seen.append(url)
                return data
            self.assertTrue(repair.step(db,["untrusted",CODE],STAMP,fetch=fetch))
            self.assertFalse(repair.step(db,[CODE],STAMP,fetch=fetch))
            self.assertEqual(len(seen),1)
            self.assertIn("sh000001,day,2021-05-10,2021-05-12,10,",seen[0])
            self.assertEqual(history.read_series(db,"index",CODE)[0][day1]["close"],10.5)
            i.save_parts(db,"index_daily",2,{CODE:[[day1,10.498]]})
            self.assertEqual(history.read_series(db,"index",CODE)[0][day1]["close"],10.498)

    def test_international_increment_retries_when_last_close_delayed(self):
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            old=c.Job("index_global","2022-01-01","2026-12-18","HKTECH")
            old_bar=row("HKTECH","2026-12-18",close=9)
            c.store(db,old,[old_bar],STAMP)
            def plan():
                return [j for j in c.overseas_jobs(STAMP,c.overseas_receipts(db))
                        if j.symbol=="HKTECH" and j.last>"2022-01-01"]
            near,=plan()
            self.assertEqual((near.first,near.last),("2026-12-10","2026-12-21"))
            c.store(db,near,[old_bar],STAMP)
            self.assertEqual(plan(),[near])
            status,retry=db.execute("SELECT status,retry FROM receipts WHERE tag=?",(near.key(),)).fetchone()
            self.assertEqual((status,retry),("lagging",int(STAMP.timestamp())+3600))
            c.store(db,near,[old_bar,row("HKTECH","2026-12-21",close=10)],STAMP)
            self.assertFalse(plan())
            self.assertEqual(history.read_series(db,"index","HKTECH")[0]["2026-12-21"]["close"],10)

    def test_overdue_transport_retry_can_wait_for_headers_only_in_a_quiet_slot(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(history.SCHEMA)
            job=c.Job("index_daily",DAY,"2026-12-21","399286.SZ")
            now=STAMP.replace(hour=23,minute=30,second=4)
            self.assertEqual(c.archive_timeout(db,job,now,3),16)
            for reason in ("ok","permission_denied","empty","rate_limited"):
                c.enqueue_receipt(db,job,now,reason,0,0)
                self.assertEqual(c.archive_timeout(db,job,now,3),16)
            c.enqueue_receipt(db,job,now,"transport_error",0,180)
            self.assertEqual(c.archive_timeout(db,job,now,3),16)
            later=now.replace(minute=33)
            for sec,expected in ((3,16),(4,28),(30,26),(39,17),(40,16),(46,16)):
                t=later.replace(second=sec)
                self.assertEqual(c.archive_timeout(db,job,t,3),expected)
                self.assertEqual(c.archive_timeout(db,job,t,6),16)
            self.assertEqual(db.total_changes,5)

    def test_transport_gaps_are_retried_without_relaxing_source_limits(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(history.SCHEMA)
            job=c.Job("fund_nav",DAY,DAY)
            protected=c.Job("fund_nav","2016-01-04","2016-01-04")
            c.enqueue_receipt(db,job,STAMP,"transport_error",0,21600)
            c.enqueue_receipt(db,protected,STAMP,"permission_denied",0,21600)
            c.setup(db)
            self.assertEqual(dict(db.execute("SELECT tag,retry-updated FROM receipts")),
                             {job.key():180,protected.key():21600})
            db.execute("INSERT INTO pages VALUES(?,?,?,?)",(job.key(),3900,"006327.OF",b""))
            transient=_Failure("transport_error",60)
            self.assertEqual(c.retry_job(db,job,STAMP,transient),600)
            self.assertEqual(c.resume(db,job).offset,3900)
            self.assertEqual(c.retry_job(db,job,STAMP,transient),1800)
            self.assertFalse(c.resume(db,job).offset)
            self.assertEqual(c.retry_job(db,job,STAMP,transient),7200)
            self.assertEqual(c.retry_job(db,job,STAMP,_Failure("rate_limited",9900)),9900)
            self.assertEqual(c.retry_job(db,job,STAMP,_Failure("permission_denied",86400)),86400)
            fresh=c.Job("fund_nav","2026-12-18","2026-12-18")
            db.execute("INSERT INTO pages VALUES(?,?,?,?)",(fresh.key(),3900,"006327.OF",b""))
            self.assertEqual(c.retry_job(db,fresh,STAMP,transient),180)
            self.assertFalse(c.resume(db,fresh).offset)
            self.assertEqual(c.retry_job(db,fresh,STAMP,_Failure("transport_error",21600)),21600)
            c.setup(db)
            self.assertEqual(db.execute("SELECT retry-updated FROM receipts WHERE tag=?",
                                        (fresh.key(),)).fetchone()[0],21600)

    def test_primary_protection(self):
        for hr,minute in ((9,35),(11,31),(12,55),(15,23),(16,38)):
            with patch.object(c,"shanghai_now",return_value=STAMP.replace(hour=hr,minute=minute)),\
                 patch.object(c,"reserve_request") as calls,patch.dict(c.os.environ,{"RADAR_SERVICE_GATE_FILE":"x.json"}):
                with self.assertRaises(_Failure):
                    c.ArchiveClient("",{},STAMP).reserve("daily",{"primary":True})
                calls.assert_not_called()

    def test_join_by_date_multiple_markets_and_resume(self):
        with TemporaryDirectory() as d:
            path=Path(d)/"asset-research/cycles/cycles.sqlite3"
            path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as db:
                c.setup(db)
                for feed,values in (("index_daily",[row(close=100),row(day="2015-01-07",close=110)]),
                                    ("index_dailybasic",[row(day="2015-01-06",pe_ttm=17)])):
                    job=c.Job(feed,DAY,"2015-01-07",CODE)
                    c.store(db,job,values,STAMP)
                    db.commit()
                plan=iter([job])
                with patch.object(c,"job_plan",return_value=plan),patch.object(c,"recent_jobs",return_value=[]):
                    self.assertFalse(list(c.options(db,STAMP,defaultdict(dict),set())))
            packet=history.packet("index",CODE,state=Path(d))
            self.assertEqual(packet["fields"],["date","close","pe_ttm"])
            self.assertEqual(packet["rows"],[[DAY,100,None],["2015-01-06",None,17],["2015-01-07",110,None]])
            self.assertFalse(history.packet("stock",CODE,state=Path(d))["rows"])
            self.assertIsNone(history.packet("index","00700.HK",state=Path(d)))
            for s in ("/data/cycles/index/../../../etc/passwd.json","/data/cycles/market/CN.html",
                      "/data/cycles/stock/HK.json.exe","/data/cycles/stock/00700.HK.json?"):
                self.assertIsNone(history.ROUTE.fullmatch(s))

    def test_nav_pages_are_atomic_and_do_not_mix_share_classes(self):
        codes=["006327.OF","006328.OF","006327.SH"]
        rows=[dict(ts_code=k,nav_date="20150105",unit_nav=1+i*.01,ann_date="20150106") for i,k in enumerate(codes)]
        with closing(sqlite3.connect(":memory:")) as db,patch.dict(c.PAGES,{"fund_nav":2}):
            c.setup(db)
            j=c.Job("fund_nav",DAY,DAY)
            self.assertEqual(c.store(db,j,rows[:2],STAMP),"page")
            self.assertEqual(c.resume(db,j).offset,2)
            self.assertEqual(db.execute("select count(*) from pending").fetchone()[0],0)
            with self.assertRaises(_Failure):
                c.store(db,c.resume(db,j),rows[:2],STAMP)
            self.assertEqual(c.store(db,c.resume(db,j),rows[2:],STAMP),3)
            c.flush_due(db,STAMP,force=True)
            for i2,k in enumerate(codes):
                series,_=history.read_series(db,"fund",k)
                self.assertEqual(series[DAY]["unit_nav"],1+i2*.01)
                self.assertNotIn("close",series[DAY])
            self.assertEqual(c.resume(db,j).offset,0)

    def test_different_cadence_cannot_double_count_a_session(self):
        with closing(sqlite3.connect(":memory:")) as db:
            c.setup(db)
            i.save_parts(db,"daily",1,{"000001.SZ":[[DAY,12,None,3,8]]})
            i.save_parts(db,"daily",2,{"000001.SZ":[[DAY,12,None,3,9]]})
            i.save_parts(db,"daily_basic",3,{"000001.SZ":[[DAY,12,18]]})
            values,_=history.read_series(db,"stock","000001.SZ")
            self.assertEqual(len(values),1)
            self.assertEqual(values[DAY],{"close":12,"pe_ttm":18,"volume":3,"amount":9})
