"""Cash ledger regressions. All gateways and dates are fixture controlled."""
from datetime import datetime
from pathlib import Path
import json
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'deploy/tencent-preview')]
import cash_distributions as cd
import distribution_sources as ds
import distribution_maintenance as dm

TODAY = '2026-12-28'
NOW = datetime.fromisoformat(TODAY+'T21:30:00+08:00')
MA = '600519.SH'
LOF = '510880.SH'
OTC = '000001.OF'
HK = '00700.HK'


def implemented(**kwargs):
    return dict(dict(ts_code=MA, end_date='20260930', ann_date='20261128', div_proc='实施',
                     imp_ann_date='20261212', record_date='20261217', ex_date='20261218',
                     pay_date='20261218', cash_div_tax=25.6, stk_div=0), **kwargs)


def calendar(**kwargs):
    return dict(dict(SECUCODE=MA, REPORT_DATE='2026-09-30', EX_DIVIDEND_DATE='2026-12-18',
                     ASSIGN_PROGRESS='实施分配', PRETAX_BONUS_RMB=256,
                     EQUITY_RECORD_DATE='2026-12-17', NOTICE_DATE='2026-12-12'), **kwargs)


def hk(**kwargs):
    return dict(dict(SECURITY_CODE='00700', IS_BFP='0', NOTICE_DATE='2026-03-18',
                     EX_DIVIDEND_DATE='2026/05/15', DIVIDEND_DATE='2026/06/01',
                     TRANSFER_END_DATE='2026/05/16-2026/05/19', REPORT_TYPE='年度分配',
                     YEAR='2025', PLAN_EXPLAIN='每股派港币5.3元'), **kwargs)


class Distributions(unittest.TestCase):
    def test_one_special_dividend_under_both_fiscal_and_meeting_dates(self):
        a=dict(source="primary",period="2025-09-30",ann="2026-02-04",record="2026-02-10",
               ex="2026-02-11",pay="2026-02-11",cash=.03)
        for changes, count in (({},1), (dict(period="2025-12-31"),2), (dict(cash=.02),2),
                               (dict(ann="2026-02-05"),2), (dict(record="2026-02-09"),2),
                               (dict(pay="2026-02-12"),2), (dict(shift=True),2)):
            b={**a,"period":"2026-01-08",**changes}
            items={cd.identity(MA,r):dict(r) for r in (b,a)}
            cd.collapse_period_aliases(items)
            self.assertEqual(len(items),count)
            if count==1:
                self.assertNotIn("period",next(iter(items.values())))
                self.assertEqual(sum(row["cash"] for row in items.values()),.03)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.base = cd.cache_root(self.state)
        self.data = {MA: dict(market='cn', currency='CNY'),
                     HK: dict(market='hk', currency='HKD'),
                     LOF: dict(market='fund', currency='CNY'),
                     OTC: dict(market='fund', currency='CNY')}
        self.numbers = {LOF[:6]: [LOF], OTC[:6]: [OTC]}

    def event(self, r, market='cn', source=None):
        return cd.decode(r, market, source or market, self.data, self.numbers, TODAY)

    def test_cash_units_and_reporting_period_dedup(self):
        a = self.event(calendar())[1]
        b = self.event(implemented(), 'cn', 'primary')[1]
        self.assertEqual(a['cash'], b['cash'])
        self.assertEqual(a['cash'], 25.6)
        self.assertEqual(cd.identity(MA, a), cd.identity(MA, b))
        self.assertNotEqual(cd.identity(MA, a), cd.identity(MA, {**a, 'period': '2026-06-30'}))
        for row in (cd.merge(a, b), cd.merge(b, a)):
            self.assertEqual((row['pay'], row['cash'], row['source']), ('2026-12-18', 25.6, 'primary'))

    def test_excludes_unimplemented_future_disclosures_and_noncash(self):
        for row in (implemented(div_proc='预案'), implemented(div_proc='股东大会通过'),
                    implemented(cash_div_tax=None, stk_div=0.4), implemented(cash_div_tax=True),
                    implemented(imp_ann_date='20270101'), implemented(cash_div_tax='nan'),
                    implemented(pay_date='20261201'), implemented(ex_date='20260230')):
            self.assertIsNone(self.event(row, 'cn', 'primary'))
        self.data[MA]['since'] = '2026-12-19'
        self.assertIsNone(self.event(calendar()))

    def test_hk_dates_actual_fx_and_cash_alternative(self):
        row = self.event(hk(), 'hk')[1]
        self.assertEqual((row['pay'], row['cash']), ('2026-06-01', 5.3))
        self.assertNotIn('record', row)
        moved = self.event(hk(PLAN_EXPLAIN='每股派人民币2.51元（相当于港币2.9003元）'), 'hk')[1]
        self.assertEqual((moved['ccy'], moved['cash'], moved['original']), ('HKD', 2.9003, ['CNY', 2.51]))
        self.assertEqual(cd.extract_hk('每股派美元1元(相当于港币7元(计算值))'), {'USD': 1})
        for text in ('每十股派港币10元','每股派送1股','不分配','每股派港币0.2元,每股派港币0.1元'):
            self.assertFalse(cd.extract_hk(text))
        self.assertFalse(self.event(hk(IS_BFP='1'), 'hk'))
        self.assertFalse(self.event(hk(NOTICE_DATE=None, EX_DIVIDEND_DATE='2027/01/04', DIVIDEND_DATE=None),'hk'))

    def test_distinct_disclosures_with_the_same_dates(self):
        rows = [hk(), hk(YEAR='2024'), hk(REPORT_TYPE='特别分配'),
                hk(REPORT_TYPE='特别分配', NOTICE_DATE='2026-03-19')]
        self.assertEqual(len({dm._recent_key('hk', row) for row in rows}), 4)
        events = [self.event(row, 'hk')[1] for row in rows]
        self.assertEqual(len({cd.identity(HK, item) for item in events}), 4)
        self.assertEqual(cd.identity(HK, events[-1]), cd.identity(HK, {**events[-1], 'cash': 1.1}))

    def test_only_match_funds_by_verified_class(self):
        row = ['510880', '红利ETF', '2026-01-20', '2026-01-21', '0.143', '2026-01-26']
        self.assertEqual(self.event(row,'fund')[1]['cash'], .143)
        self.numbers['510880'].append('510880.OF')
        self.assertIsNone(self.event(row,'fund'))
        primary = dict(ts_code=LOF, imp_anndate='20260116', ex_date='20260121',
                       div_proc='实施', pay_date='20260126', div_cash=.143)
        self.assertEqual(self.event(primary, 'fund', 'primary')[0], LOF)
        self.assertEqual(cd.fund_currency('美元债ETF联接-A-CNY'), 'CNY')
        self.assertEqual(cd.fund_currency('美元债ETF联接-A-USD-现钞'), 'USD')
        self.assertEqual(cd.fund_currency('某基金港币份额'), 'HKD')

    def test_trailing_exclusive_boundary_not_future_or_annualized(self):
        info = {**self.data[HK], 'anchor':[TODAY, 200]}
        data = [{'cash':1,'ex':'2025-12-28'}, {'cash':.3,'ex':'2025-12-29'},
                {'cash':.5,'ex':TODAY,'pay':'2027-01-06'}, {'cash':2,'ex':'2027-01-06'}]
        years = {2025, 2026}
        self.assertEqual(cd.trailing(info, data, years, set())[0],
                         dict(cash=.8, count=2, rate=.4, start='2025-12-28'))
        self.assertEqual(cd.trailing(info, data, {2026}, set())[1], 'partial')
        self.assertEqual(cd.trailing(info, data, years, {TODAY})[1], 'partial')
        data[1]['ccy'] = 'USD'
        self.assertEqual(cd.trailing(info, data, years, set())[1], 'currency')
        data[1].update(ccy='HKD',shift=True)
        self.assertEqual(cd.trailing(info, data, years, set())[1], 'units')
        self.assertEqual(cd.past_year('2024-02-29'), '2023-02-28')

    def test_historical_price_not_close_of_ex_day(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE parts (symbol TEXT, feed TEXT, batch INTEGER, body BLOB)')
            for code, feed, prior in [(OTC,'fund_nav',1.1),(LOF,'fund_daily',3.217),(LOF,'fund_nav',2.74),
                                      (MA,'daily',1512)]:
                rows = [['2026-01-20',prior],['2026-01-21',50]]
                db.execute('INSERT INTO parts VALUES(?,?,?,?)',(code, feed, 1, zlib.compress(json.dumps(rows).encode())))
            for code, expected in [(OTC,1.1),(LOF,3.217),(MA,1512)]:
                items = [dict(ex='2026-01-21',cash=.143),dict(ex='2026-03-22',cash=.143),
                         dict(ex='2027-01-01',cash=.143)]
                cd.attach_prices(code, self.data[code], items, {}, TODAY, (db,None))
                self.assertEqual(items[0]['prior'], ['2026-01-20',expected])
                self.assertAlmostEqual(items[0]['rate'], 14.3/expected, places=5)
                self.assertFalse(any('prior'in r for r in items[1:]))
            with patch.object(cd, 'previous_points', return_value={}) as lookup:
                cached = dict(currency='CNY', events=items)
                fresh = [dict(ex='2026-01-21',cash=.286)]
                cd.attach_prices(MA, self.data[MA], fresh, cached, TODAY, (db,None))
                self.assertEqual(lookup.call_args.args[2], set())
                self.assertEqual(fresh[0]['prior'],items[0]['prior'])
                self.assertAlmostEqual(fresh[0]['rate'],2*items[0]['rate'], places=5)


    def test_only_complete_history_replaces_good_year(self):
        base = self.base
        path = base/'archive'/'fund'/'2025.gz'
        ds.save(path, dict(rows=['good']))
        def interrupted(*args):
            if args[2] == 1:
                return 2, [['000001']]
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            ds.fetch_year(base,'fund',2025,resume=False,delay=0,fetch=interrupted)
        self.assertEqual(ds.read(path)['rows'], ['good'])
        for raw in ('var pageinfo=[1,100,1];var jjfh_data=alert(1);var jjfh_jjgs=[]',
                    'var pageinfo=[2,100,2];var jjfh_data=[];var jjfh_jjgs=[]'):
            with self.assertRaises(ValueError):
                ds.fund_page(raw, 2025, 1)
        valid='var pageinfo=[1, 100, 1]; var jjfh_data=[["000001","A","2025-05-15","2025-05-15","0.05","2025-05-17","1"]];var jjfh_jjgs=[];'
        self.assertEqual(ds.fund_page(valid,2025,1)[1][0][4], '0.05')

    def test_primary_filter_and_empty_result_preserve_confirmed_data(self):
        for entries in ([implemented()], []):
            dm.primary_date(self.base,'cn','ex_date','2026-12-18',NOW,lambda *_:entries)
        stash = self.base/'primary/cn/exdate-2026-12-18.gz'
        self.assertEqual(ds.read(stash)['rows'][0]['ts_code'], MA)
        with self.assertRaises(ValueError):
            dm.primary_date(self.base,'cn','ex_date','2026-12-18',NOW,
                            lambda *_:[implemented(ex_date='20261219')])
        self.assertEqual(ds.read(stash)['rows'][0]['ex_date'],'20261218')
        self.assertFalse(dm.outside_market(NOW.replace(hour=11)))
        self.assertTrue(dm.outside_market(NOW))
        calls = []
        def busy(api, payload):
            calls.append(api)
            raise dm._Failure('rate_limited')
        self.assertEqual(dm.update_dates(self.base,NOW,busy), 1)
        self.assertEqual(calls, ['dividend'])

    def test_backfill_respects_session_coverage_and_gate(self):
        stamps = {'2025-06-30': 100, '2026-05-28': 4, '2026-11-18': 2,
                  '2026-12-28': 5, '2026-11-16': 8, 'bad': 7}
        ds.save(self.base/'unresolved-pay.gz',dict(as_of=TODAY,cn=stamps,fund={'2015-04-15': 2}))
        asked = []
        def request(api, params):
            self.assertEqual(api, 'dividend')
            asked.append(params['ex_date'])
            return []
        self.assertEqual(dm.backfill_dates(self.base,NOW.replace(hour=10),request),0)
        self.assertEqual(dm.backfill_dates(self.base,NOW,request,limit=2),2)
        self.assertEqual(asked,['20261116','20261228'])
        for f in (self.base/'primary/cn').glob('*.gz'):
            import os
            os.utime(f, (NOW.timestamp(), NOW.timestamp()))
        self.assertEqual(dm.pending_dates(self.base, NOW),['2026-11-18','2026-05-28','2025-06-30'])
        def denied(*args):
            raise dm._Failure('rate_limited')
        self.assertEqual(dm.backfill_dates(self.base,NOW,denied),1)
        self.assertEqual(dm.backfill_dates(self.base,NOW,request,budget=0),0)
        self.assertEqual(dm.pending_dates(self.base,NOW,'fund'),['2015-04-15'])

    def test_recent_refresh_only_replaces_verified_pages(self):
        page1 = [LOF[:6], '场内', TODAY, TODAY, '0.12', '2026-12-31']
        page2 = [OTC[:6], '场外', '2026-12-17', '2026-12-17', '0.01', '2026-12-20']
        calls = []
        def fetch(market, year, page, recent):
            self.assertTrue(recent)
            calls.append((market, page))
            if market == 'cn':
                return 1, [calendar()]
            if market == 'hk':
                return 1, [hk()]
            return 2, [page1 if page == 1 else page2]
        dm.update_disclosures(self.base, NOW, fetch, delay=0)
        dm.update_disclosures(self.base, NOW, fetch, delay=0)
        self.assertEqual(calls, [('hk',1),('cn',1),('fund',1),('fund',2)])
        cash = self.base/'recent/fund/2026.gz'
        self.assertEqual(ds.read(cash)['rows'], [page1, page2])
        snapshot = cash.read_bytes()
        def changed(market, year, page, recent):
            if market=='fund' and page==2:
                return 3, [page2]
            return fetch(market,year,page,recent)
        from datetime import timedelta
        dm.update_disclosures(self.base, NOW+timedelta(days=1), changed, delay=0)
        self.assertEqual(cash.read_bytes(),snapshot)

    def test_all_markets_published_by_full_code_including_no_cash(self):
        def write(relative, value):
            path = self.state/relative
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(json.dumps(value))
        write('quote-output/equities/catalog.json',{'CN':[[MA,'A','CNY','2001-08-27']],
                                                   'HK':[[HK,'B','HKD','2004-06-16']]})
        for name, key in [('cn',MA),('hk',HK)]:
            write('quote-output/equities/'+name+'.json',
                  dict(fields=['quote_timestamp','price'],items={key:[TODAY+'T15:00:00+08:00',200]}))
        write('request-usage/public-funds.json',dict(funds=[dict(code=LOF,name='ETF',price_date=TODAY,price=1)]))
        write('request-usage/public-otc-funds.json',dict(funds=[dict(code=OTC,name='A',nav_date=TODAY,nav=2)]))
        for m, rows in [('cn',[calendar(),calendar(),calendar(REPORT_DATE='2026-06-30')]),
                        ('hk',[hk()]),('fund',[[LOF[:6],'基金','2026-01-20','2026-01-21','0.143','2026-01-26']])]:
            for y in (2025,2026):
                ds.save(self.base/f'archive/{m}/{y}.gz',dict(year=y,source=m,updated=TODAY,rows=rows if y==2026 else []))
        dm.store_rows(self.base,'cn',[implemented()], 'sample',NOW)
        report = cd.publish_directory(self.state,TODAY)
        dest = self.state/'quote-output/cash-dividends'
        self.assertEqual(report['cn']['events'], 2)
        self.assertEqual(report['cn']['primary'], 1)
        self.assertEqual(report['fund']['securities'], 2)
        for asset, code, pct in [('fund',LOF,14.3),('stock',HK,2.65),('stock',MA,25.6)]:
            row = cd.read_object(dest/cd.shard(code,asset))['items'][code]
            self.assertEqual(row['trailing']['rate'],pct)
        self.assertEqual(cd.read_object(dest/'fund/001.json')['items'][OTC]['events'], [])
        original = (dest/'stock/519.json').read_bytes()
        write('request-usage/public-otc-funds.json',dict(funds=[dict(code=OTC,name='A',nav_date='2025-10-10',nav=2)]))
        cd.publish_directory(self.state,TODAY)
        self.assertIsNone(cd.read_object(dest/'fund/001.json')['items'][OTC]['anchor'])
        write('request-usage/public-otc-funds.json',{})
        with self.assertRaises(ValueError):
            cd.publish_directory(self.state,TODAY)
        write('request-usage/public-otc-funds.json',dict(funds=[dict(code=OTC,name='A',nav_date=TODAY,nav=2)]))
        write('quote-output/equities/catalog.json',{})
        with self.assertRaises(ValueError):
            cd.publish_directory(self.state,TODAY)
        self.assertEqual(original, (dest/'stock/519.json').read_bytes())

    def test_share_changes_use_one_basis_and_do_not_double_count_providers(self):
        row = calendar(BONUS_IT_RATIO=4)
        other = implemented(stk_div=.4)
        cd.record_share_change(row, 'cn', self.data, TODAY)
        cd.record_share_change(other, 'primary', self.data, TODAY)
        cd.record_share_change(calendar(REPORT_DATE='2026-06-30', EX_DIVIDEND_DATE='2026-06-30',
                                        BONUS_IT_RATIO=5, NOTICE_DATE='2026-06-21',
                                        PRETAX_BONUS_RMB=None), 'cn', self.data, TODAY)
        info = {**self.data[MA], 'anchor':[TODAY,10]}
        first = {'ex':'2026-06-01', 'cash':2.1}
        second = {'ex':'2026-12-18', 'cash':1.4, 'shift':True}
        r, _ = cd.trailing(info,[first, second],{2025,2026},set())
        self.assertEqual(r['adjustments'], [['2026-06-30',.5],['2026-12-18',.4]])
        self.assertEqual((r['cash'],r['rate']), (2,20))

    def test_hk_pricing_timestamp_and_special_cash(self):
        with sqlite3.connect(':memory:') as hkdb:
            hkdb.execute('CREATE TABLE prices(code TEXT, day TEXT, close REAL)')
            hkdb.executemany('INSERT INTO prices VALUES(?,?,?)',[(HK,'2026-12-24',100),(HK,'2027-01-02',120)])
            info = dict(market='hk',currency='HKD',anchor=None)
            cd.close_fallback(HK,info,{},(None,hkdb),TODAY)
            self.assertEqual(info['anchor'],['2026-12-24',100])
            event = self.event(hk(REPORT_TYPE='特别分配'),'hk')[1]
            self.assertTrue(cd.trailing(info,[event],{2025,2026},set())[0]['special'])
            info['anchor']=None
            cd.close_fallback(HK,info,{},(None,hkdb),'2027-02-02')
            self.assertIsNone(info['anchor'])
