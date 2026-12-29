"""Reference dates, ownership and raw-first rules for daily valuation charts."""
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import math
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'deploy/tencent-preview')]
import benchmark_yields as b
import cni_yields as cni
import daily_valuations as scheduler
import holding_archive as archive
import holding_series as h
import hsi_daily_pe as hsi
import issuer_series as csi
from relay_quotes import publish

DATES=['2026-12-21','2026-12-22','2026-12-23']


class IssuerTests(unittest.TestCase):
    def test_reference_codes_are_read_only_and_issuer_bound(self):
        with TemporaryDirectory() as t:
            state=Path(t)
            root=state/"asset-research/issuer-series"
            root.mkdir(parents=True)
            path=root/"benchmarks.sqlite3"
            body=dict(code="H30533",name="中国互联网50",source="CSI",rows=[["2026-12-24",19,1.2,None,None]],
                      private_marker="not public")
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE benchmarks(ticker TEXT,body BLOB)")
                db.execute("CREATE TABLE facts(name TEXT,body TEXT)")
                db.execute("INSERT INTO benchmarks VALUES (?,?)",("H30533",b.pack(body)))
                db.execute("INSERT INTO benchmarks VALUES (?,?)",("930050",b.pack(body)))
                db.commit()
            self.assertEqual(b.reference_directory(path),[["H30533.CSI","中国互联网50"]])
            series=b.daily(state,"index","H30533.CSI")["benchmark"]
            self.assertEqual(series["relation"],"issuer")
            self.assertEqual(series["rows"],body["rows"])
            self.assertNotIn("private_marker",series)
            for kind,code in (("index","H30533.CNI"),("index","930050.CSI"),("sector","H30533.CSI"),
                              ("fund","H30533.CSI"),("index","../H30533.CSI")):
                self.assertEqual(b.daily(state,kind,code),{})

    def test_no_different_codes_revised_quotes_or_conflicting_fields(self):
        row={'indexCode':'000300','indexNameCn':'沪深300','tradeDate':'20261221','close':4012,'peg':12.31}
        self.assertEqual(csi.prices([row],row['indexCode'],DATES[-1])[1],{DATES[0]:[4012,12.31]})
        for qs in ([{**row,'indexCode':'399905'}],[row,{**row,'peg':13}], [{**row,'tradeDate':'20261225'}]):
            with self.assertRaises(ValueError):
                csi.prices(qs,'000300',DATES[-1])
        self.assertIsNone(csi.num(False,zero=True))
        self.assertEqual(csi.num(0,zero=True),0)
        self.assertIsNone(csi.num(0))

    def test_unique_currency_and_gross_return_partner(self):
        partner=dict(indexCode="H00300",indexNameCn="沪深300全收益",indexNameEn="CSI 300 TRI")
        self.assertEqual(csi.gross_symbol([partner]),"H00300")
        self.assertEqual(csi.gross_symbol([partner,dict(partner,indexCode='H00301')]),"")
        for cn,en in [('a净收益','CSI 300 NTR'),('a港币全收益','CSI 300 HKD TRI'),('a全收益','CSI 300 USD TRI')]:
            self.assertFalse(csi.gross_symbol([dict(partner,indexNameCn=cn,indexNameEn=en)]))
        self.assertEqual(csi.gross_symbol([dict(indexCode='000888',indexNameCn='上证收益',indexNameEn='SSE TR')],'000001'),'000888')

    def test_pe_and_yield_use_only_previous_original_not_future_estimates(self):
        p={'code':'000300','name':'沪深300','prices':{'2026-12-04':[100,None],'2026-12-07':[100,10],
            '2026-12-09':[110,None],'2026-12-14':[100,None],'2026-12-21':[101,None],
            '2026-12-22':[120,12],'2026-12-23':[122,None]},
            'table':{'2026-12-07':[8,8,3,2.2],'2026-12-22':[8,8,3,0]}}
        rows={r[0]:r[1:] for r in b.series_for(p)['rows']}
        self.assertNotIn('2026-12-04',rows)
        self.assertEqual(rows['2026-12-09'],[11,2,'2026-12-07','2026-12-07'])
        self.assertNotIn('2026-12-21',rows)
        self.assertEqual(rows['2026-12-22'],[12,0,None,None])
        self.assertEqual(rows['2026-12-23'][1:], [0,'2026-12-22','2026-12-22'])

    def test_true_cash_pair_break_disallows_every_window_covering_it(self):
        days=h.calendar('2025-01-02','2026-03-27')
        data=dict(name='模拟指数',code='000300',gross_symbol='H00300',launch=days[0],
                  prices={d:[100,11] for d in days},
                  gross={d:100 if i<150 else 100/.98 for i,d in enumerate(days)})
        expected=b.cash_proxy(data)
        self.assertEqual(expected[days[-1]],2)
        self.assertNotIn(days[205],expected)
        data['table']={d:[12,12,3,2.01] for d in days[-15:]}
        good=b.series_for(data)
        self.assertTrue(good['check']['accepted'])
        self.assertEqual(good['rows'][-1][2:], [2.01,None,None])
        self.assertEqual(good['rows'][-16][2:],[2,None,'TR'])
        data['table']={d:[12,12,3,4.4] for d in days[-15:]}
        bad=b.series_for(data)
        self.assertFalse(bad['check']['accepted'])
        self.assertIsNone(bad['rows'][-16][2])
        del data['gross'][days[180]]
        self.assertNotIn(days[-1],b.cash_proxy(data))

    def test_different_a50_indices_or_companies_never_cross(self):
        a=dict(name='中证A50-A',manager='甲基金管理有限公司',found_date='2025-05-05',category='股票型',style='指数')
        all_funds={'000001.OF':a,'000002.OF':dict(a,name='中证A50-C'),
                   '000003.OF':dict(a,name='中证A50-Y',manager='乙基金'),
                   '000004.OF':dict(a,name='富时A50-A',index_code='FTSE.GI'),
                   '000005.OF':dict(a,name='中证A50-D',found_date='2025-12-03'),
                   '510300.SH':dict(index_code='399300.SZ')}
        links=b.resolve(all_funds,{'930050','000300'},{'000001':[('930050','20250505','甲基金管理有限公司','-')]})
        self.assertEqual(links,{'000001.OF':('930050','product'),'000002.OF':('930050','class'),
                                '510300.SH':('000300','link')})

    def test_raw_supplement_retries_partial_then_stops_after_denial(self):
        with TemporaryDirectory() as t:
            d=Path(t)
            (d/'csi').mkdir()
            (d/'csi/000300.json').write_text('{}')
            publish(d/'check-csi.json',{'checked':{'000300':{'state':'partial','asof':DATES[1]}}})
            with patch.object(csi,'gather',side_effect=csi.Pause("403")) as fetch:
                csi.collect(cache=d,keys=['000300','000001'],interval=0)
                csi.collect(cache=d,keys=['000300','000001'],interval=0)
            self.assertEqual(fetch.call_count,1)
            self.assertIn('retry_after',csi.read_packet(d/'check-csi.json'))

    def test_non_mainland_calendars_and_leg_identity(self):
        hk={"code":"931637","full":"中证港股通互联网指数","currency":"HKD"}
        self.assertEqual(csi.market_for(hk),"HK")
        self.assertEqual(csi.market_for(dict(hk,full="沪深港宽基")),"CN")
        self.assertEqual(csi.market_for(dict(code="930604",currency="CNY")),"CROSS")
        self.assertTrue(csi.session("2026-10-05","HK"))
        self.assertFalse(csi.session("2026-10-05"))
        self.assertFalse(csi.session("2026-12-25","HK"))
        self.assertTrue(csi.session("2026-12-25"))
        start=date(2025,1,2)
        days=[str(start+timedelta(days=i)) for i in range(694) if csi.session(str(start+timedelta(days=i)),"HK")]
        data=dict(hk,name="港股通互联网",gross_symbol="H31637",launch=days[0],
                  prices={d:[100,11] for d in days},gross={d:100 if i<310 else 100/.98 for i,d in enumerate(days)})
        self.assertEqual(b.cash_proxy(data)[days[-1]],2)
        del data["gross"]["2026-10-05"]
        self.assertNotIn(days[-1],b.cash_proxy(data))
        funds={f"15960{i}.SZ":{"index_code":k} for i,k in enumerate(
               ("399673.SZ","399673.CSI","970081.CNI","970081.SZ","970081.CSI","399673.CNI","980081.CNI","399673.SH"))}
        self.assertEqual(b.resolve(funds,{"399673","970081","980081"},{}),
            {"159600.SZ":("399673","link"),"159602.SZ":("970081","link"),"159606.SZ":("980081","link")})

    def test_hk_refetch_replaces_both_legs_before_marking_calendar(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            through="2026-10-06"
            pair="H31637"
            key="931637"
            info=dict(code=key,full="中证港股通互联网指数",currency="HKD",name="互联网",launch="2015-01-01",
                      gross_symbol=pair,products_checked=through,prices={"2026-09-30":[98,10]},
                      gross={"2026-09-30":101},table={through:[None,None,None,1]})
            publish(root/"csi"/(key+".json"),info)
            def source(url):
                if url.endswith("indicator.xls"):
                    raise OSError("table offline")
                self.assertIn("startDate=20140101",url)
                k=pair if pair in url else key
                rows=[dict(indexCode=k,indexNameCn="样本",tradeDate=d,close=100+i,peg=11)
                      for i,d in enumerate(("20261005","20261006"))]
                return json.dumps(dict(code=200,success=True,data=rows)).encode()
            packet=csi.gather(root,key,through,source)
            self.assertEqual(packet["calendar"],"HK")
            self.assertEqual(packet["prices"]["2026-10-05"],[100,11])
            self.assertEqual(packet["gross"]["2026-10-05"],100)
            self.assertIn("2026-09-30",packet["prices"])

    def test_ssga_fund_binding_and_no_false_ttm(self):
        codes={"513500.SH":dict(index_code="SPX.OTH",index_name="标普500"),
               "159941.SZ":dict(index_code="NDX.NASDAQ",index_name="纳斯达克100"),
               "000003.OF":dict(index_code="SPX.OTH",index_name="标普500"),
               "513000.SH":dict(index_code="SPX.OTH",index_name="纳斯达克100"),
               "513001.SH":dict(index_code="IXIC.OTH",index_name="标普500")}
        self.assertEqual(b.resolve(codes,{"SPX"},{}),{"513500.SH":("SPX","link")})
        from research_curve_facts import value
        us=dict(code="SPX",source="SSGA",currency="USD",name="标普500",
                prices={"2026-12-18":[99,None],"2026-12-21":[100,20],"2026-12-22":[110,None],
                        "2026-12-23":[120,None],"2026-12-25":[101,15]},
                table={"2026-12-22":[None,None,None,1.2]})
        curve=b.series_for(us)
        self.assertEqual(curve["rows"],[["2026-12-21",20,None,None,None],
                                       ["2026-12-22",22,1.2,"2026-12-21",None],
                                       ["2026-12-23",24,1.1,"2026-12-21","2026-12-22"]])
        metrics=value(curve,None,DATES[-1])
        self.assertIn("预示股息率",metrics["benchmark_disclosed_yield"]["label"])
        self.assertNotIn("TTM",metrics["benchmark_pe"]["label"])
        self.assertTrue(metrics["benchmark_pe"]["estimated"])
        self.assertEqual(value(curve,None,DATES[-1],official=True)["benchmark_pe"]["as_of"],DATES[0])

    def test_shenzhen_pair_enforces_official_identity(self):
        sample=dict(indexCode='399606',indexName='创业板R',indexEName='ChiNext TRI',
                    item=['close','timestamp'],data=[[123.4,DATES[0]]])
        self.assertEqual(cni.quotes(sample,'399606','创业板R',DATES[-1],'ChiNext TRI'),{DATES[0]:123.4})
        with self.assertRaises(ValueError):
            cni.quotes(sample,'399606','创业板R',DATES[-1],'Shenzhen TRI')

    def test_hsi_dividend_inverse_and_archive_precedence(self):
        raw=('日报\nTrade Date\tIndex\tIndex Currency\tIndex Close\tPE Ratio (times)\tDividend Yield (%)\n'
             '20261221\tHang Seng Index 恒生指數\tHKD\t20000\t13\t3.2\n').encode('utf-16')
        row=hsi.parse(raw,DATES[0])
        with TemporaryDirectory() as t:
            root=Path(t)
            publish(root/hsi.ARCHIVE,dict(code='HSI',days={DATES[0]:row}))
            prices={d:v for d,v in zip(DATES,[19999,22000,20000])}
            pts=hsi.dividends(root,[{'date':DATES[0],'value':9}],{},prices,DATES[1])
            self.assertEqual(prices[DATES[0]],20000)
            self.assertEqual(pts[0]['value'],3.2)
            self.assertEqual(hsi.estimates(pts,prices,DATES[1],dividend=True),[[DATES[1],2.9091,DATES[0]]])


class HoldingTests(unittest.TestCase):
    def test_no_leakage_low_coverage_and_zero_yields(self):
        import numpy as np
        period='2026-09-30'
        portfolio={(period,DATES[1]):{'a':70,'b':30},(period,DATES[2]):{'unknown':51}}
        grid=np.array([[[13,5],[10,0],[12,4]],[[17,1],[-1,np.nan],[20,2]]])
        rows=h.curve(portfolio,period,'',{'a':0,'b':1},DATES,grid)
        self.assertEqual(rows,[[DATES[1],10,0,DATES[1],70,70]])
        self.assertFalse(h.curve(portfolio,period,DATES[2],{'a':0,'b':1},DATES,grid))
        self.assertAlmostEqual(h.weighted([.5,.5],grid)[0][2],15)

    def test_raw_basic_precedes_same_day_secondary_and_receipt_can_fill_a_missing_day(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE parts(symbol,feed,batch,body)')
            db.executemany("INSERT INTO parts VALUES('x',?,0,?)",[
                ('daily_basic',b.pack([[DATES[0],100,11,1,1,0]])),
                ('stock_valuation',b.pack([[DATES[0],13,1,1,2],[DATES[1],12,1,1,3.5]]))])
            self.assertEqual(h.observations(db,'x',DATES[0],DATES[2]),{DATES[0]:(11,0),DATES[1]:(12,3.5)})

    def test_next_filing_supersedes_even_if_empty(self):
        with TemporaryDirectory() as t:
            root=Path(t)
            (root/'holdings').mkdir()
            for p,ann,rows in [('20260630','2026-07-23',[[d,12,4,'2026-07-23',94,92] for d in ['2026-10-21','2026-10-22']]),
                               ('20260930','2026-10-22',[])]:
                with closing(sqlite3.connect(root/'holdings'/(p+'.sqlite3'))) as db:
                    db.executescript(h.SCHEMA)
                    db.execute('INSERT INTO curves VALUES(?,?,?)',('000001.OF',ann,b.pack(rows)))
                    db.commit()
            self.assertEqual([x[0] for x in b.portfolio(root,'000001.OF')],['2026-10-21'])

    def test_archive_has_immutable_groups_and_bounded_intervals(self):
        self.assertEqual(list(archive.quarters(date(2026,12,24)))[:4],['20260930','20260630','20260331','20251231'])
        for at in ['2026-12-24T09:30','2026-12-24T14:45','2026-12-24T16:55']:
            self.assertEqual(scheduler.available(csi.shanghai_now(datetime.fromisoformat(at))),0)
        self.assertGreater(scheduler.available(csi.shanghai_now(datetime.fromisoformat("2026-12-24T20:30"))),3600)
        with TemporaryDirectory() as t:
            state=Path(t)
            a={'found_date':'2025-01-01','category':'股票型'}
            for book,entries in [('funds',[dict(a,code='510300.SH')]),('otc-funds',[
                    dict(a,code='000001.OF'),dict(a,code='000002.OF',found_date='2026-05-01'),
                    dict(a,code='000003.OF',category='货币型')])]:
                publish(state/'request-usage'/('public-'+book+'.json'),{'funds':entries})
            plan=archive.portfolio_plan('20260331',state/'cache',state,historical=True)
            self.assertEqual(plan,[['510300.SH','000001.OF']])

    def test_quarter_snapshot_pins_wal_and_never_writes(self):
        with TemporaryDirectory() as t, closing(sqlite3.connect(Path(t)/"series.db")) as writer:
            path=Path(t)/"series.db"
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(),("wal",))
            writer.execute("CREATE TABLE parts(value INTEGER)")
            writer.execute("INSERT INTO parts VALUES(1)")
            writer.commit()
            with h.stock_snapshot(path) as reader:
                writer.execute("INSERT INTO parts VALUES(2)")
                writer.commit()
                self.assertEqual(reader.execute("SELECT * FROM parts").fetchall(),[(1,)])
                with self.assertRaises(sqlite3.OperationalError):
                    reader.execute("INSERT INTO parts VALUES(3)")
            writer.close()
            with h.stock_snapshot(path) as reader:
                self.assertEqual(reader.execute("SELECT * FROM parts").fetchall(),[(1,),(2,)])

    def test_busy_wal_open_retries_but_missing_schema_does_not(self):
        with TemporaryDirectory() as t:
            path=Path(t)/"series.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE parts(a INTEGER)")
            busy=sqlite3.OperationalError("busy")
            busy.sqlite_errorcode=sqlite3.SQLITE_BUSY
            with patch.object(h,"sqlite_read",side_effect=[busy,h.sqlite_read(path)]) as read, \
                    patch.object(h.time,"sleep") as wait, h.stock_snapshot(path):
                self.assertEqual(read.call_count,2)
                wait.assert_called_once_with(1)
            with patch.object(h.time,"sleep") as wait, self.assertRaises(sqlite3.OperationalError):
                with h.stock_snapshot(Path(t)/"absent"):
                    self.fail("missing database")
            self.assertEqual(wait.call_count,2)
            self.assertFalse((Path(t)/"absent").exists())

    def test_large_portfolio_batch_records_pages_before_finishing_group(self):
        with TemporaryDirectory() as t:
            root=Path(t)
            period="20231231"
            path=root/"reports"/("coverage-"+period+".json")
            elapsed=[0]
            def fetch(api,params,batch,*args):
                if not elapsed[0]:
                    batch.mkdir(parents=True)
                    (batch/"0000000.json").write_text('{"rows":[{}]}')
                    elapsed[0]=121
                else:
                    current=json.loads(path.read_bytes())
                    self.assertEqual((current["group"],current["pages"],current["complete"]),(0,1,0))
                    (batch/"complete.json").write_text('{"rows":1}')
            with patch.object(archive,"portfolio_plan",return_value=[["000001.OF"]]), \
                    patch.object(archive,"pages",side_effect=fetch) as calls, \
                    patch.object(archive,"MIN_FREE",0), \
                    patch.object(archive.time,"monotonic",side_effect=lambda:elapsed[0]), \
                    patch.object(archive.time,"sleep"), \
                    patch.object(archive,"build",return_value={"period":"2023-12-31","rows":14}):
                self.assertTrue(archive.ingest(period,root,root,300))
                self.assertEqual(calls.call_count,2)
                self.assertEqual(json.loads(path.read_bytes())["phase"],"published")

    def test_archive_resumes_after_all_partitions_without_refetching(self):
        with TemporaryDirectory() as t:
            root=Path(t)
            period="20260331"
            batch=root/"reports"/("batches-"+period)/"00000"
            batch.mkdir(parents=True)
            (batch/"complete.json").write_text("{}")
            receipt=root/"reports"/("coverage-"+period+".json")
            stats={"period":"2026-03-31","sessions":90,"rows":901}
            with patch.object(archive,"portfolio_plan",return_value=[["000001.OF"]]), \
                    patch.object(archive,"pages") as pages, \
                    patch.object(archive,"build",side_effect=[sqlite3.OperationalError("busy"),stats]):
                with self.assertRaises(sqlite3.OperationalError):
                    archive.ingest(period,root,root,float("inf"))
                saved=json.loads(receipt.read_bytes())
                self.assertEqual((saved["phase"],saved["remaining"]),("deferred",0))
                self.assertTrue(archive.ingest(period,root,root,float("inf")))
                saved=json.loads(receipt.read_bytes())
                self.assertEqual((saved["phase"],saved["archive"]),("published",stats))
                pages.assert_not_called()

    def test_valuation_services_can_use_wal_while_stock_database_is_read_only(self):
        folder="/var/lib/ashare-radar-preview/asset-research/cycles"
        for task in ("holding-archive","daily-valuations"):
            config=(ROOT/"deploy/tencent-preview"/("ashare-"+task+".service")).read_text()
            self.assertIn("ProtectSystem=strict",config)
            self.assertRegex(config,r"(?m)^ReadWritePaths=-?"+folder+"$")
            self.assertRegex(config,r"(?m)^ReadOnlyPaths=-?"+folder+r"/cycles\.sqlite3 ")
            self.assertNotIn("ReadWritePaths=/var/lib/ashare-radar-preview\n",config)
