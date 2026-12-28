"""Independent horizon, data provenance, roll-forward and publication checks."""
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/tencent-preview'))
from cycle_history import pack
import index_percentiles as ranks


def packet(code, fields):
    return dict(code=code, kind='index', metrics=[
        dict(key=k, points=[dict(date=d,value=v) for d,v in data.items()]) for k,data in fields.items()
    ])


class PercentileMathTest(unittest.TestCase):
    def test_midrank_and_no_current_or_nonpositive_observations(self):
        d = {'2020-06-01': 30,'2021-01-04': 7,'2021-04-05': -90,'2021-06-09': 0,
             '2025-01-05': 5,'2025-06-01': 10,'2025-08-03': 15,'2025-09-01': 10,'2026-01-05': 10}
        p = ranks.describe(d,'pe_ttm')['periods']
        self.assertEqual(p['1'],dict(first='2025-01-05',last='2025-09-01',low=5,high=15,median=10,count=4,rank=50))
        self.assertEqual(p['5']['count'],4)
        self.assertEqual(p['10']['count'],6)
        self.assertEqual(p['0']['count'],6)
        self.assertEqual(p['0']['rank'],50)
        self.assertEqual(ranks.start_date('2024-02-29',1),'2023-02-28')

    def test_actual_zero_is_not_missing_and_short_series_is_not_ranked(self):
        d={'2025-03-03':4,'2025-04-02':3,'2025-05-01':2}
        self.assertIsNone(ranks.describe(d,'pb')['periods']['5']['rank'])
        for last, expected in ((.5,0),(7,100),(0,None),(-1,None)):
            result=ranks.describe({**d,'2025-05-21':last},'pb')
            self.assertEqual(result['periods']['5']['rank'],expected)

    def test_same_month_and_separate_estimates_do_not_overweight_hsi(self):
        v=packet('HSI',{'pe':{'2025-12-31':2,'2026-01-09':3,'2026-01-30':7,'2026-02-27':4,
                              '2026-03-03':1,'2026-03-19':4}})
        v['metrics'][0]['estimates']=[['2026-03-20',6,'2026-03-19']]
        v['metrics'][0]['points'].append(dict(date='2026-03-21',value=100,estimated=True))
        pe,pb=ranks.native_series('HSI',v,{},'2026-03-22')
        self.assertIsNone(pb)
        self.assertEqual(pe['date'],'2026-03-19')
        self.assertEqual(pe['periods']['1']['count'],3)
        self.assertEqual(pe['periods']['1']['rank'],50)

    def test_prefer_rolling_and_never_splice_static_prior(self):
        code='000300.SH'
        history={'2026-01-02':{'pe':101,'pe_ttm':7,'pb':.8},
                 '2026-01-03':{'pe_ttm':8,'pb':.9},'2026-01-06':{'pe_ttm':6},
                 '2026-01-07':{'pe_ttm':90,'pe':41,'pb':1},'2027-01-01':{'pe_ttm':20}}
        daily=packet(code,{'pe_ttm':{'2026-01-07':7}})
        pe,pb=ranks.native_series(code,daily,history,'2026-01-07')
        self.assertEqual((pe['value'],pe['field'],pe['periods']['1']['rank']),(7,'pe_ttm',50))
        self.assertEqual(pb['periods']['1']['count'],2)
        daily['metrics'][0]['points'][0]['value']=-2
        plain,_=ranks.native_series(code,daily,history,'2026-01-07')
        self.assertEqual(plain['field'],'pe')
        self.assertEqual(plain['periods']['1']['count'],1)
        self.assertIsNone(plain['periods']['1']['rank'])

    def test_issuer_yield_is_not_pb_anchor_is_not_raw(self):
        rec=dict(code='930050',source='CSI',launch='2024-01-02',rows=[
            ['2023-12-29',11,1.2,None,None],['2024-01-02',12,2,None,None],
            ['2024-01-03',13,2,None,'TR'],['2024-01-04',19,5,'2024-01-03',None],
            ['2024-01-05',None,2,None,None],['2024-01-06',8,7,None,None]])
        p=ranks.issuer_pe('930050.CSI',rec,'2024-01-05')
        self.assertEqual((p['value'],p['date'],p['periods']['0']['count']),(13,'2024-01-03',1))
        with self.assertRaises(ValueError):
            ranks.issuer_pe('930050.CNI',rec,'2024-01-05')

    def test_duplicate_and_older_inputs(self):
        v=packet('HSI',{'pe':{'2026-02-27':4}})
        v['metrics'][0]['points'].append(dict(date='2026-02-27',value=5))
        with self.assertRaises(ValueError):
            ranks.native_series('HSI',v,{},'2026-03-22')
        def one(day):
            return [dict(code='HSI',pe=ranks.describe({day:3},'pe'),pb=None)]
        with self.assertRaises(ValueError):
            ranks.check_coverage(one('2026-02-27'),one('2025-02-27'))


class BoardPublicationTest(unittest.TestCase):
    def test_dual_code_search_missing_column_and_no_network(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def write(rel, obj):
                path=root/rel
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps(obj))
            codes=['000300.SH','399300.SZ','000016.SH','HKTECH','SPX','IXIC']
            write('request-usage/public-index-directory.json',dict(schema=1,index=[[c,c] for c in codes],
                                                                  reference=[['930050.CSI','A50']]))
            for code in codes:
                write('quote-output/valuation-history/index/'+code+'.json',packet(code,{'pe':{'2026-03-19':4}}))
            for sub,filename in [('cycles','cycles'),('issuer-series','benchmarks')]:
                folder=root/'asset-research'/sub
                folder.mkdir(parents=True)
                conn=sqlite3.connect(folder/(filename+'.sqlite3'))
                try:
                    if sub=='cycles':
                        conn.execute('CREATE TABLE parts(symbol,feed,batch,body)')
                        conn.execute('INSERT INTO parts VALUES(?,?,?,?)',
                                     ('000300.SH','index_dailybasic','a',pack([['2026-03-19',8,9,1.4]])))
                    else:
                        conn.execute('CREATE TABLE benchmarks(ticker,body)')
                        conn.execute('INSERT INTO benchmarks VALUES (?,?)',
                                     ('930050',pack(dict(code='930050',source='CSI',rows=[['2026-03-19',15,3,None,None]]))))
                    conn.commit()
                finally:
                    conn.close()
            p=ranks.refresh(root,until='2026-03-19')
            self.assertEqual(len(p['items']),6)
            self.assertEqual(p['items'][0]['aliases'],['399300.SZ'])
            self.assertEqual(p['items'][0]['pb']['value'],1.4)
            self.assertIsNone(p['items'][-1]['pb'])
            public=root/'quote-output/index-percentiles.json'
            before=public.read_bytes()
            self.assertEqual(json.loads(before),p)
            write('request-usage/public-index-directory.json',{})
            with self.assertRaises(ValueError):
                ranks.refresh(root,until='2026-03-20')
            self.assertEqual(public.read_bytes(),before)


class ValuationReadingTest(unittest.TestCase):
    def setUp(self):
        from research_assistant_skills import Published
        from research_metric_catalog import parse_page
        from datetime import datetime
        self.store=Published(datetime.now())
        self.parse=parse_page
        self.ctx=dict(page='valuations',asset_kind='index',metric='index_ranks',index_years='5')

    def test_only_published_metrics_and_known_codes(self):
        s=self.store
        pe=ranks.describe({'2024-01-01':9,'2024-01-05':12,'2024-04-01':3,'2024-04-10':8},'pe_ttm')
        s.cache[s.out,'index-percentiles.json']={'items':[
            dict(code='930050.CSI',name='中证A50',frequency='day',pe=pe,pb=None),
            dict(code='000300.SH',name='沪深300',frequency='day',pe=pe,pb=pe)]}
        c=self.parse(dict(self.ctx,visible_indices=['000300.SH','../../x','930050.CSI','930050.CSI'],
                          selected_index='930050.CSI',pe=9911))
        self.assertEqual(c['visible_indices'],['000300.SH','930050.CSI'])
        self.assertNotIn('pe',c)
        e=s.valuations([],None,c)
        self.assertEqual(e.count,2)
        row=e.facts['first_results'][0]
        self.assertEqual(row['code'],'930050.CSI')
        self.assertEqual(row['pe']['percentile'],33.33)
        self.assertIsNone(row['pb'])
        self.assertEqual(s.valuations(['沪深300'],None,c).count,1)
        self.assertEqual(s.valuations([], '2019-01-01',c).count,0)
        self.assertNotIn('index_years',self.parse(dict(c,index_years='22')))

    def test_industry_names_in_new_and_legacy_filters(self):
        s=self.store
        def row(code,tax,kind='sector'):
            return dict(kind=kind,code=code,taxonomy=tax,name='测试',
                        metrics={'pe':dict(value=7.2,as_of='2026-12-24',percentile=25)})
        s.cache[s.out/'valuation-history','catalog.json']=dict(items=[
            row('801780.SI','申万行业'),row('881001.TI','同花顺板块'),row('884122.TI','同花顺板块'),
            row('000006.SH','交易所指数板块'),row('600036.SH','A股','stock'),row('600519.SH','A股','stock')])
        s.cache[s.site,'sector-catalog.json']={'items':[dict(code='000006.SH',kind='industry')]}
        s.cache[s.site,'ths-sector-catalog.json']={'items':[dict(code=c,kind='I') for c in ['881001.TI','884122.TI']]}
        s.cache[s.out/'equities','industries.json']={'groups':[['801780.SI','银行','2026-12-24',['600036.SH']]]}
        for name,code in [('申万行业','801780.SI'),('申万一级','801780.SI'),('同花顺行业','881001.TI'),
                          ('同花顺细分行业','884122.TI'),('交易所行业指数','000006.SH'),('银行','600036.SH')]:
            c=self.parse(dict(self.ctx,asset_kind='stock' if name=='银行' else 'sector',taxonomy=name,metric='pe'))
            e=s.valuations([],None,c)
            self.assertEqual(e.count,1,name)
            self.assertEqual(e.facts['first_results'][0]['code'],code)
