import gzip
import json
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'deploy/tencent-preview')]
from asset_research import ResearchStore
from relay_quotes import watched_stocks

NOW=datetime.fromisoformat("2026-11-19T11:30:30+08:00")


class ResearchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        public=self.root/'public'
        self.save(public/'view.json',{'market':[{'id':'sh000300','name':'沪深300','history':[
            {'date':'2026-11-17','close':4000}]}], 'sectors':[]})
        self.save(public/'sector-catalog.json',{'items':[{'code':'000685.SH','name':'科创芯片'}]})
        self.save(self.root/'sector-directory/stock-names.json',{'000001.SZ':'平安银行'})
        self.store=ResearchStore(self.root,public,self.root/'runtime')
        self.q=dict(id='000001.SZ',name='平安银行',price=12,previous_close=10,open=11,low=10,high=12,
                    change_pct=20,quote_date='2026-11-19',quote_timestamp='2026-11-19T11:30:00+08:00')
        self.save(self.store.out/'live-quotes.json',{'market':[{**self.q,'id':'sh000300','price':10.2,'change_pct':2}]})

    @staticmethod
    def save(p,obj):
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(json.dumps(obj))

    def test_partial_feeds_recover_and_stock_demand_is_bounded(self):
        self.assertIsNone(self.store.instrument('stock','999999.SZ',NOW))
        self.assertIsNone(self.store.instrument('index','000001.SZ',NOW))
        packet=self.store.instrument('stock','000001.SZ',NOW)
        self.assertIsNone(packet['price'])
        path=self.store.private/'live-watch.json'
        self.assertEqual(watched_stocks(path,NOW),{'000001.SZ':'000001.SZ'})
        self.save(self.store.out/'stock-quotes.json',{'stocks':[self.q]})
        packet=self.store.instrument('stock','000001.SZ',NOW)
        values={m['key']:m['value'] for m in packet['metrics']}
        self.assertEqual(packet['price'],12)
        self.assertAlmostEqual(values['amplitude_pct'],20)
        self.assertAlmostEqual(values['relative_hs300_pp'],18)
        self.save(self.store.out/'stock-quotes.json',{'stocks':[]})
        self.assertEqual(self.store.instrument('stock','000001.SZ',NOW)['price'],12)
        later=datetime.fromisoformat('2026-11-19T11:35:00+08:00')
        self.assertEqual(watched_stocks(path,later),{})

    def test_partial_close_corrections_do_not_inherit_incompatible_previous_changes(self):
        code,day='885100.TI','2026-11-18'
        with closing(self.store.db()) as db,db:
            def update(close,**fields):
                self.store.put_bars(db,'sector',code,[dict(date=day,close=close,**fields)],'ths_daily')
                bar=self.store.history(db,'sector',code,day)[-1]
                return bar,self.store.quote_fields({},bar)
            update(101,pre_close=100,pct_chg=1)
            same,_=update(101.0)
            self.assertEqual((same['pre_close'],same['pct_chg']),(100,1))
            changed,quote=update(95)
            self.assertEqual((changed['pre_close'],quote['price'],quote['change_pct']),(None,95,None))
            _,quote=update(95,pre_close=100,pct_chg=-5)
            self.assertEqual((quote['price'],quote['change_pct']),(95,-5))
            changed,quote=update(95,pre_close=90)
            self.assertIsNone(changed['pct_chg'])
            self.assertAlmostEqual(quote['change_pct'],100*(95/90-1))
            changed,quote=update(95,pct_chg=-1)
            self.assertIsNone(changed['pre_close'])
            self.assertEqual(quote['change_pct'],-1)

    def test_one_broken_publication_does_not_block_other_series(self):
        member=self.store.out/'sector-members/000685.SH.json'
        self.save(member,{'members':[None]})
        self.save(self.store.out/'sector-quotes.json',{'sectors':[{**self.q,'id':'000685.SH'}]})
        out=self.store.instrument('sector','000685.SH',NOW)
        self.assertEqual(out['price'],12)
        self.assertTrue(any(m['value'] is None and m['key']=='breadth_up_pct' for m in out['metrics']))
        self.save(self.store.out/'sector-quotes.json',{'sectors':'broken'})
        self.assertEqual(self.store.instrument('sector','000685.SH',NOW)['price'],12)
        self.save(self.store.out/'sector-members/000686.SH.json',{'members':[{'code':'834683.NQ','name':'爹地宝贝'}]})
        self.store.sync_prices()
        self.assertEqual(self.store.instrument('stock','834683.NQ',NOW)['name'],'爹地宝贝')
        self.save(member,{'members':[{'code':'000001.SZ','name':'平安银行'}]})
        self.store.sync_prices()
        self.assertEqual(self.store.instrument('stock','000001.SZ',NOW)['name'],'平安银行')

    def test_source_close_ingestion_and_marked_coverage(self):
        p=self.root/'runtime/data/equity/daily/20261117.json.gz'
        p.parent.mkdir(parents=True)
        row={'ts_code':'000001.SZ','date':'2026-11-17','close':11,'pre_close':10,'pct_chg':10}
        with gzip.open(p,'wt') as f:
            json.dump({'rows':[row],'trade_date':'2026-11-17','complete':False,'row_count':1},f)
        self.store.sync_prices()
        self.store.sync_prices()
        packet=self.store.instrument('stock','000001.SZ',NOW)
        self.assertEqual((packet['quote_basis'],packet['quote_at'],packet['price']),('close','2026-11-17',11))
        with closing(self.store.db()) as db, db:
            self.assertEqual(db.execute('SELECT complete FROM coverage').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM bars WHERE kind='stock'").fetchone()[0],1)

    def test_website_does_not_wait_for_write_lock_and_retries_demand(self):
        import time
        self.save(self.store.out/'stock-quotes.json', {'stocks':[self.q]})
        path = self.store.private/'live-watch.json'
        with closing(self.store.db()) as writer:
            writer.execute("BEGIN IMMEDIATE")
            start = time.monotonic()
            packet = self.store.instrument('stock','000001.SZ', NOW)
            self.assertLess(time.monotonic()-start, 1.5)
            self.assertFalse(path.exists())
            self.assertEqual(packet["price"], 12)
            self.assertIn(("stock", "000001.SZ"), self.store.pending_views)
            writer.rollback()
        self.store.flush_watches()
        self.assertFalse(self.store.pending_views)
        self.assertIn('000001.SZ', watched_stocks(path,NOW))

    def test_retry_after_reading_an_existing_quote_uses_named_rows(self):
        from datetime import timedelta
        self.save(self.store.out/'stock-quotes.json',{'stocks':[self.q]})
        self.store.instrument('stock','000001.SZ',NOW)
        later=NOW+timedelta(seconds=61)
        self.store.defer_watch('stock','000001.SZ',later)
        self.store.flush_watches()
        self.assertFalse(self.store.pending_views)
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT stamp FROM watched WHERE kind='stock' AND code='000001.SZ'").fetchone()[0],
                             later.timestamp())
            self.assertEqual(self.store.observed(db,'stock','000001.SZ')['price'],12)

    def test_capture_health_is_private_and_failures_do_not_stop_independent_tasks(self):
        from asset_research import CaptureCycle
        from datetime import timedelta
        from unittest.mock import patch
        cycle=CaptureCycle(self.store)
        health=self.store.private/"capture-health.json"
        with patch.object(self.store.intraday,"capture",side_effect=TypeError("private content")), \
             patch.object(self.store,'capture_members') as boards, \
             patch.object(self.store,'flush_watches',side_effect=ValueError("stock ID")), \
             patch.object(self.store.intraday,"expire") as expire:
            cycle.tick(NOW)
            cycle.tick(NOW+timedelta(seconds=4))
            self.assertEqual(boards.call_count,2)
            self.assertEqual(expire.call_count,2)
            payload=json.loads(health.read_text())
            self.assertEqual(payload["errors"],{"intraday":"TypeError","watches":"ValueError"})
            self.assertEqual(payload["last_ok"]["boards"],NOW.timestamp())
            self.assertNotIn("private content",health.read_text())
            self.assertNotIn("stock ID",health.read_text())
            self.assertFalse((self.store.out/health.name).exists())
        cycle.tick(NOW+timedelta(seconds=8))
        after=json.loads(health.read_text())
        self.assertEqual(after["errors"],{})
        self.assertEqual(after["last_ok"]["intraday"],NOW.timestamp()+8)
        self.assertEqual(after["failures"]["watches"],2)

    def test_chart_preferences_admit_only_published_fund_shares(self):
        from datetime import timedelta
        import cycle_collect as worker
        self.save(self.root/'request-usage/market-fund-dates.json',{
            "schema":1, "dates":{"000198.OF":["2013-01-01",""],
               "511990.SH":["2013-01-01","2013-01-03"],
               "159000.SZ":["2027-01-01","2027-01-01"]}})
        for code in ("000198.OF","511990.SH","600000.SH","159000.SZ","000198.SH","../511990.SH"):
            self.store.note_fund_series(code,NOW)
        self.assertEqual(set(self.store.pending_views),{("fund","000198.OF"),("fund","511990.SH")})
        self.assertFalse(worker.viewed_funds(NOW,self.store.private))
        self.store.flush_watches()
        self.assertEqual(worker.viewed_funds(NOW,self.store.private),[
            ("fund_nav","000198.OF"),("fund_daily","511990.SH"),("fund_nav","511990.SH")])
        self.assertFalse(worker.viewed_funds(NOW+timedelta(hours=25),self.store.private))
        self.store.note_fund_series("000198.OF",NOW+timedelta(seconds=60))
        self.assertFalse(self.store.pending_views)
        self.assertFalse((self.store.private/"live-watch.json").exists())
        later=NOW+timedelta(hours=26)
        self.store.note_fund_series("000198.OF",later)
        self.store.flush_watches()
        with closing(self.store.db()) as db:
            rows=db.execute("SELECT code,stamp FROM watched WHERE kind='fund'").fetchall()
            self.assertEqual([(r[0],r[1]) for r in rows],
                [("000198.OF",later.replace(second=0).timestamp())])

    def test_read_only_does_not_publish_watch_or_mutate_and_close_beats_early_tick(self):
        day = '2026-11-19'
        q = {**self.q, 'quote_timestamp':day+'T14:09:52+08:00'}
        self.save(self.store.out/'stock-quotes.json', {'stocks':[q]})
        with closing(self.store.db()) as db, db:
            db.execute("INSERT OR REPLACE INTO bars VALUES('stock','000001.SZ',?,11.2,10,12,'sxdata_daily')", (day,))
        now = datetime.fromisoformat('2026-11-21T11:20:00+08:00')
        quick = self.store.instrument('stock','000001.SZ',now,quote_only=True)
        self.assertEqual((quick['price'],quick['change_pct'],quick['quote_at']),(11.2,12,day))
        self.assertNotIn('chart',quick)
        packet = self.store.instrument('stock','000001.SZ',now,read_only=True)
        self.assertEqual((packet['quote_basis'],packet['price'],packet['change_pct']), ('close',11.2,12))
        self.assertFalse((self.store.out/'asset-research/stock/000001.SZ.json').exists())
        with closing(self.store.db()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM watched").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM last_quotes").fetchone()[0],0)
        self.assertFalse((self.store.private/'live-watch.json').exists())
        live = self.store.instrument('stock','000001.SZ',now)
        self.assertEqual((live['quote_basis'], live['price'],live['quote_at']), ('close',11.2,day))

    def test_reported_index_previous_close_fills_only_prior_session_and_yields_to_daily(self):
        day = '2026-11-19'
        row = {**self.q, 'id':'sh000300', 'price':3984.487, 'previous_close':3983.7667,
               'provider':'stock_api', 'timestamp_quality':'source_reported',
               'quote_timestamp':day+'T14:57:03+08:00'}
        available = day+'T15:03:00+08:00'
        packet = {'schema_version':1, 'source':'sxdata_relay', 'trade_date':day,
                  'generated_at':available, 'market':[None, row]}
        self.save(self.store.out/'live-quotes.json', packet)
        now = datetime.fromisoformat(available)
        self.store.sync_prices(now)
        def bars():
            with closing(self.store.db()) as db, db:
                return [tuple(r) for r in db.execute('SELECT day,close,source FROM bars ORDER BY day')]
        self.assertEqual(bars(), [('2026-11-17',4000,'saved_daily'),
                                  ('2026-11-18',3983.7667,'sxdata_rt_idx_k.pre_close')])
        with closing(self.store.db()) as db, db:
            evidence = db.execute('SELECT * FROM index_close_evidence').fetchone()
            self.assertEqual(tuple(evidence), ('000300.SH','2026-11-18',3983.7667,'sxdata_rt_idx_k.pre_close',
                                               row['quote_timestamp'],available))

        self.save(self.store.out/'daily-market.json', {'bars':{'sh000300':{'2026-11-18':
            {'date':'2026-11-18','close':3983.77}}}})
        self.store.sync_prices(now)
        self.save(self.store.out/'live-quotes.json', {**packet,'market':[{**row,'previous_close':3983.78}]})
        self.store.sync_prices(now)
        self.assertEqual(bars()[-1], ('2026-11-18',3983.77,'sxdata_daily'))

    def test_index_previous_close_uses_verified_calendar_and_market_source(self):
        # First session following the National Day closure.
        day = '2026-10-08'
        at = day+'T09:35:00+08:00'
        now = datetime.fromisoformat(at)
        row = {**self.q, 'id':'sh000300', 'provider':'stock_api', 'timestamp_quality':'source_reported',
               'quote_date':day, 'quote_timestamp':at}
        packet = {'schema_version':1,'source':'sxdata_relay','trade_date':day,'generated_at':at,'market':[row]}
        invalid = [
            {**packet,'source':'estimate'}, {**packet,'trade_date':'2027-10-08'}, {**packet,'trade_date':'2026-10-07'},
            {**packet,'generated_at':day+'T09:40:00+08:00'}, {**packet,'generated_at':day+'T09:30:00+08:00'},
            *({**packet,'market':[{**row,**changed}]} for changed in (
                {'id':'000300.SH'}, {'id':'sh000001'}, {'kind':'etf'}, {'provider':'other'},
                {'timestamp_quality':'estimated'}, {'quote_date':'2026-09-30'},
                {'quote_timestamp':'2026-09-30T15:00:00+08:00'}, {'quote_timestamp':day+'T09:30:00'},
                {'previous_close':None}, {'previous_close':float('inf')}, {'previous_close':0}))]
        path = self.store.out/'live-quotes.json'
        for bad in invalid:
            with self.subTest(packet=bad):
                self.save(path, bad)
                self.store.sync_prices(now)
                with closing(self.store.db()) as db, db:
                    self.assertEqual(db.execute('SELECT count(*) FROM index_close_evidence').fetchone()[0], 0)
        self.save(path, packet)
        self.store.sync_prices(now)
        with closing(self.store.db()) as db, db:
            self.assertEqual(tuple(db.execute('SELECT day,close FROM index_close_evidence').fetchone()), ('2026-09-30',10))
