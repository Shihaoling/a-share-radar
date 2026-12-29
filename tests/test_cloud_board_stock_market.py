from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'deploy/tencent-preview')]
import relay_quotes as relay
from board_stock_market import StockMarketBatches, StockUniverse, StockBatchArchive

AT = datetime.fromisoformat('2026-11-19T13:21:11.123456+08:00')


def stocks(n):
    return {f'{i:06d}.SZ':f'{i:06d}.SZ' for i in range(1,n+1)}


def quote(code, now):
    return dict(id=code, price=9.25, previous_close=9, change_pct=(9.25/9-1)*100, provider='stock_api',
                quote_date=now.date().isoformat(), quote_timestamp=now.isoformat(timespec='seconds'),
                timestamp_quality='source_reported')


class MarketTests(unittest.TestCase):
    def test_failed_supplement_returns_to_wildcard_but_failed_wildcard_keeps_priority(self):
        pool = stocks(600)
        core = dict(list(pool.items())[:359])
        for error in ('transport_error', 'budget_exhausted'):
            with self.subTest(error=error):
                worker = StockMarketBatches()
                full = worker.choose(pool, core, set(), 100)
                worker.finish(full, pool.keys()-{'000585.SZ'}, core, 100, listed=pool)
                sweep = worker.choose(pool, core, set(), 130)
                self.assertEqual(sweep.kind, 'supplement')
                worker.unavailable(sweep, error, 130)
                self.assertEqual(worker.choose(pool, core, set(), 219), full)
                worker.finish(full, pool.keys()-{'000585.SZ'}, core, 219, listed=pool)
                self.assertEqual(worker.choose(pool, core, set(), 309), full)
                self.assertEqual(worker.choose(pool, core, set(), 310), sweep)
                worker.unavailable(sweep, error, 310)
                # Even after a host pause longer than the sweep interval,
                # recheck the market before acting on the old gap again.
                self.assertEqual(worker.choose(pool, core, set(), 700), full)
                worker.unavailable(full, error, 700)
                self.assertIsNone(worker.choose(pool, core, set(), 790))

    def test_isolated_transport_failure_after_fresh_wildcard_preserves_market_turn(self):
        pool = stocks(600)
        core = dict(list(pool.items())[:359])
        for consecutive in (False, True):
            engine = StockMarketBatches()
            first = engine.choose(pool, core, set(), 100)
            engine.finish(first, set(pool), core, 100, listed=pool, fresh_core=246)
            failed = engine.choose(pool, core, set(), 130)
            engine.unavailable(failed, "transport_error", 130)
            # Choosing a plan does not send or consume a permit. The gate may
            # defer this slot, so asking again must return the same decision.
            self.assertEqual(engine.choose(pool, core, set(), 159), first)
            recovered = engine.choose(pool, core, set(), 160)
            self.assertEqual(recovered, first)
            if consecutive:
                engine.unavailable(recovered, "transport_error", 160)
                self.assertIsNone(engine.choose(pool, core, set(), 190))
                engine.finish(None, set(core), core, 190)
                self.assertEqual(engine.choose(pool, core, set(), 220).kind, "group")
                self.assertEqual(engine.split_until, 160+engine.fallback_seconds)
            else:
                engine.finish(recovered, set(pool), core, 160, listed=pool, fresh_core=300)
                self.assertEqual(engine.market_response_failures, 0)
                self.assertEqual(engine.choose(pool, core, set(), 190), first)

    def test_market_retry_does_not_take_priority_from_new_demand_or_unverified_receipts(self):
        pool = stocks(600)
        core = dict(list(pool.items())[:350])
        for case in ("stale","old","partial","omitted","demand","watch","budget","settling","reopen","rollback"):
            with self.subTest(case=case):
                engine = StockMarketBatches()
                broad = engine.choose(pool, core, set(), 100)
                seen = set(pool)
                if case == "partial":
                    seen.difference_update(list(pool)[-40:])
                if case == "omitted":
                    seen.remove("000001.SZ")
                if case == "watch":
                    seen.remove("000599.SZ")
                engine.finish(broad, seen, core, 100, fresh_core=150 if case=="stale" else 320)
                engine.unavailable(broad, "budget_exhausted" if case=="budget" else "transport_error", 130)
                requested = {**core,"000001.BJ":"000001.BJ"} if case=="demand" else core
                watched = {"000599.SZ"} if case=="watch" else set()
                now = 176 if case=="old" else 99 if case=="rollback" else 160
                if case=="reopen":
                    engine.reopen(now)
                    self.assertIsNone(engine.recent_market)
                    self.assertEqual(engine.choose(pool,requested,watched,now),broad)
                else:
                    self.assertIsNone(engine.choose(pool,requested,watched,now,settling=case=="settling"))

    def test_supplements_follow_verified_listings_and_keep_explicit_detail_requests(self):
        worker,pool=StockMarketBatches(),stocks(600)
        base=dict(list(pool.items())[:340])
        listed=set(list(pool)[:520])
        plan=worker.choose(pool,base,set(),100)
        worker.finish(plan,listed,base,100,listed=listed)
        self.assertEqual(worker.choose(pool,base,set(),130),plan)
        # Post-IPO details and active listings must stay eligible. A quote
        # returned for an older member is still accepted by the wildcard.
        worker.finish(plan,listed-{"000510.SZ"},base,140,listed=listed,watched={"000585.SZ"})
        extra=worker.choose(pool,base,set(),170)
        self.assertEqual(extra.kind,"supplement")
        self.assertEqual(extra.symbols.keys()-base.keys(),{"000510.SZ","000585.SZ"})

    def test_viewing_a_missing_stock_does_not_disable_its_exact_request(self):
        pool = stocks(600)
        core = dict(list(pool.items())[:340])
        for symbol in ('000585.SZ', '000001.SZ'):
            with self.subTest(symbol=symbol):
                worker = StockMarketBatches()
                # relay_quotes merges recent details into base, but the wildcard
                # selector never sends those codes explicitly.
                watched = {symbol: symbol}
                base = {**core, **watched}
                market = worker.choose(pool, base, set(), 100)
                worker.finish(market, pool.keys()-watched.keys(), core, 100, listed=pool, watched=watched)
                self.assertEqual(worker.choose(pool, base, set(), 130, settling=True), market)
                sweep = worker.choose(pool, base, set(), 130)
                self.assertEqual(sweep.kind, 'supplement')
                self.assertIsNone(sweep.selector)
                self.assertEqual(sweep.symbols, base)
                worker.unavailable(sweep, 'rate_limited', 130)
                self.assertEqual(worker.choose(pool, base, set(), 160), sweep)
                worker.finish(sweep, set(base), core, 160)
                self.assertEqual(worker.supplement_due[symbol], (340, 0))
                self.assertEqual(worker.choose(pool, base, set(), 339), market)
                self.assertEqual(worker.choose(pool, base, set(), 340), sweep)
                worker.finish(sweep, base.keys()-watched.keys(), core, 340)
                self.assertEqual(worker.supplement_due[symbol], (700, 1))
                self.assertEqual(worker.choose(pool, base, set(), 699), market)
                worker.finish(market, set(pool), core, 699, listed=pool, watched=watched)
                self.assertEqual(worker.choose(pool, base, set(), 700), market)

    def test_viewing_a_gap_does_not_consume_a_second_slot_or_bypass_the_roster(self):
        pool, worker = stocks(600), StockMarketBatches()
        core = dict(list(pool.items())[:479])
        watched = {'000585.SZ': '000585.SZ'}
        market = worker.choose(pool, core, set(), 100)
        # A visitor opens this detail between two batches. A full priority
        # set has no room for extras, but the watched code is already in it.
        worker.finish(market, pool.keys()-watched.keys(), core, 100, listed=pool)
        base = {**core, **watched}
        self.assertEqual(worker.choose(pool, {**base, '000590.SZ': '000590.SZ'}, set(), 130).kind, 'whole')
        retired = {c: c for c in pool if c not in watched}
        self.assertEqual(worker.choose(retired, base, set(), 130).kind, 'whole')
        sweep = worker.choose(pool, base, set(), 130)
        self.assertEqual(sweep.kind, 'supplement')
        self.assertEqual(len(sweep.symbols), 480)
        self.assertEqual(sweep.symbols, base)
        worker.finish(market, pool.keys()-{'000001.SZ'}, core, 160, listed=pool)
        self.assertEqual(worker.choose(pool, core, set(), 190).kind, 'whole')

    def test_reopen_rechecks_the_market_before_trying_old_gaps(self):
        pool, worker = stocks(600), StockMarketBatches()
        core = dict(list(pool.items())[:350])
        gap = {'000580.SZ'}
        for prior, current in [('2026-12-18T11:30:42', '2026-12-18T13:00:10'),
                               ('2026-12-18T15:00:42', '2026-12-21T09:30:10')]:
            close = datetime.fromisoformat(prior+'+08:00').timestamp()
            opening = datetime.fromisoformat(current+'+08:00').timestamp()
            market = worker.choose(pool, core, set(), close, settling=True)
            worker.finish(market, pool.keys()-gap, core, close, listed=pool)
            worker.reopen(opening)
            first = worker.choose(pool, core, set(), opening)
            self.assertEqual(first, market)
            # A resumption does not need another exact-code request.
            worker.finish(first, set(pool), core, opening, listed=pool)
            self.assertEqual(worker.choose(pool, core, set(), opening+30), market)
        worker.finish(first, set(), core, opening+60, listed=pool)
        worker.reopen(opening+90)
        self.assertIsNone(worker.choose(pool, core, set(), opening+90))
        self.assertEqual(worker.split_until, opening+60+worker.fallback_seconds)

    def test_a_viewed_gap_can_share_a_sweep_without_inheriting_a_halted_stocks_wait(self):
        pool, worker = stocks(600), StockMarketBatches()
        core = dict(list(pool.items())[:350])
        halted, newly_opened, missed_core = '000580.SZ', '000581.SZ', '000003.SZ'
        market = worker.choose(pool, core, set(), 100)
        worker.finish(market, pool.keys()-{halted}, core, 100, listed=pool)
        sweep = worker.choose(pool, core, set(), 130)
        worker.finish(sweep, set(core), core, 130)
        self.assertEqual(worker.next_supplement, 490)
        watched = {newly_opened: newly_opened}
        base = {**core, **watched}
        new_market = worker.choose(pool, base, set(), 250)
        gaps = {halted, newly_opened, missed_core}
        worker.finish(new_market, pool.keys()-gaps, core, 250, listed=pool, watched=watched)
        self.assertEqual(worker.choose(pool, base, set(), 309), new_market)
        exact = worker.choose(pool, base, set(), 310)
        self.assertEqual(exact.kind, 'supplement')
        self.assertEqual(exact.symbols, base)
        self.assertIn(missed_core, exact.symbols)
        self.assertNotIn(halted, exact.symbols)
        worker.finish(exact, set(base), core, 310)
        self.assertEqual(worker.supplement_due[halted], (490, 1))
        worker.reopen(320)
        worker.finish(new_market, pool.keys()-gaps, core, 320, listed=pool, watched=watched)
        self.assertEqual(worker.choose(pool, base, set(), 489), new_market)
        merged = worker.choose(pool, base, set(), 490)
        self.assertEqual(merged.kind, 'supplement')
        self.assertEqual(merged.symbols.keys(), base.keys()|{halted})

    def test_another_open_detail_cannot_extend_or_erase_a_prior_backoff(self):
        pool, worker = stocks(600), StockMarketBatches()
        core = dict(list(pool.items())[:350])
        a, b = '000580.SZ', '000581.SZ'
        listed = set(pool)-{a, b}
        observed = listed
        both = {a: a, b: b}
        market = worker.choose(pool, core, set(), 100)
        worker.finish(market, observed, core, 100, listed=listed, watched={a})
        first = worker.choose(pool, {**core, a: a}, set(), 130, listed=listed)
        worker.finish(first, set(core), core, 130)
        worker.finish(market, observed, core, 250, listed=listed, watched=both)
        second = worker.choose(pool, {**core, **both}, set(), 310, listed=listed)
        worker.finish(second, core.keys()|{b}, core, 310)
        self.assertEqual(worker.supplement_due[a], (490, 1))
        worker.finish(market, observed, core, 340, listed=listed)
        self.assertEqual(worker.supplement_due[a], (490, 1))
        worker.finish(market, observed|{a}, core, 370, listed=listed)
        self.assertNotIn(a, worker.supplement_due)

    def test_unverified_rosters_do_not_spend_turns_on_historical_codes(self):
        pool, worker = stocks(600), StockMarketBatches()
        core = dict(list(pool.items())[:350])
        listed = set(list(pool)[:520])
        watched = {'000585.SZ': '000585.SZ'}
        market = worker.choose(pool, core, set(), 100)
        worker.finish(market, listed, core, 100, listed=set())
        self.assertEqual(worker.choose(pool, core, set(), 130, listed=set()), market)
        # An explicit, still-active detail remains eligible. Its exemption
        # must disappear if the detail expires before the next stock slot.
        base = {**core, **watched}
        worker.finish(market, listed, core, 130, listed=listed, watched=watched)
        self.assertEqual(worker.choose(pool, core, set(), 160, listed=listed), market)
        sweep = worker.choose(pool, base, set(), 160, listed=set())
        self.assertEqual(sweep.kind, 'supplement')
        self.assertEqual(sweep.symbols, base)

    def test_source_dedup_unopened_board_and_bad_roster(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'names.json').write_text(json.dumps({'600000.SH':'a','999999.HK':'other market'}))
            roster = root/'members/885864.TI.json'
            roster.parent.mkdir()
            packet = dict(source='sxdata_sector_members',status='ready',code='885864.TI',
                          members=[{'code':c} for c in ['600000.SH','920002.BJ','invalid']])
            roster.write_text(json.dumps(packet))
            universe = StockUniverse(root/'names.json',roster.parent)
            universe.refresh(100)
            self.assertEqual(set(universe.codes),{'600000.SH','920002.BJ'})
            roster.write_text('{')
            universe.refresh(200)
            self.assertEqual(set(universe.codes),{'600000.SH','920002.BJ'})
            roster.write_text(json.dumps(dict(packet,members=[{'code':'600001.SH'}])))
            universe.refresh(300)
            self.assertEqual(set(universe.codes),{'600000.SH','600001.SH'})

    def test_wildcard_reuses_single_stock_slot_and_sweeps_missing_lower_frequency(self):
        worker = StockMarketBatches()
        pool = stocks(620)
        core = dict(list(pool.items())[:354])
        missing = set(list(pool)[-60:])
        primary = worker.choose(pool,core,set(),100)
        self.assertEqual(primary.selector,'3*.SZ,6*.SH,0*.SZ,9*.BJ')
        worker.unavailable(primary,'rate_limited',100)
        self.assertEqual(primary,worker.choose(pool,core,set(),160))
        worker.finish(primary,pool.keys()-missing,core,160)
        self.assertEqual(worker.choose(pool,core,set(),190,settling=True),primary)
        sweep = worker.choose(pool,core,set(),190)
        self.assertEqual(sweep.kind,'supplement')
        self.assertEqual(set(sweep.symbols),core.keys()|missing)
        worker.finish(sweep,core.keys(),core,190)
        self.assertEqual(worker.choose(pool,core,set(),220),primary)

    def test_sparse_empty_sweeps_back_off_but_a_new_gap_can_reset_the_wait(self):
        worker, pool = StockMarketBatches(), stocks(520)
        core = dict(list(pool.items())[:350])
        market = worker.choose(pool, core, set(), 0)
        for stamp, wait in ((100,360), (460,900), (1360,1800)):
            worker.finish(market, pool.keys()-{'000520.SZ'}, core, stamp)
            sweep = worker.choose(pool, core, set(), stamp)
            self.assertEqual(sweep.kind,'supplement')
            worker.finish(sweep, set(core), core, stamp)
            self.assertEqual(worker.next_supplement,stamp+wait)
            self.assertEqual(worker.choose(pool,core,set(),stamp+179).kind,'whole')
        worker.finish(market, pool.keys()-{'000519.SZ','000520.SZ'}, core, 1400)
        self.assertEqual(worker.next_supplement,1580)
        sweep = worker.choose(pool,core,set(),1580)
        worker.finish(sweep, set(core)|{'000519.SZ'}, core,1580)
        self.assertEqual(worker.next_supplement,1760)

    def test_multi_page_supplement_tracks_each_code_and_new_gaps(self):
        worker, pool = StockMarketBatches(), stocks(5968)
        core = dict(list(pool.items())[:359])
        missing = set(list(pool)[-390:])
        whole = worker.choose(pool,core,set(),0)
        attempted = set()
        for stamp in (100,280,460,640):
            worker.finish(whole,pool.keys()-missing,core,stamp)
            sweep = worker.choose(pool,core,set(),stamp)
            self.assertEqual(sweep.kind,'supplement')
            targets = sweep.symbols.keys()-core.keys()
            self.assertTrue(targets & (missing-attempted))
            self.assertLessEqual(len(sweep.symbols),480)
            self.assertFalse(any(worker.supplement_due.get(c,(0,0))[0]>stamp for c in targets))
            attempted.update(targets)
            worker.finish(sweep,set(core),core,stamp)
        self.assertEqual(attempted,missing)
        self.assertEqual(len(worker.supplement_due),390)
        # Keep the staggered 30-second whole-market turns between actual attempts.
        self.assertEqual(worker.choose(pool,core,set(),641),whole)
        fresh = "000580.SZ"
        missing.add(fresh)
        worker.finish(whole,pool.keys()-missing,core,650)
        picked=worker.choose(pool,core,set(),830)
        self.assertIn(fresh,picked.symbols)
        worker.finish(picked, set(core)|{fresh},core,830)
        self.assertEqual(worker.supplement_due[fresh],(1010,0))
        self.assertTrue(any(misses==2 for _,misses in worker.supplement_due.values()))
        worker.finish(whole,pool.keys()-missing|{fresh},core,870)
        self.assertNotIn(fresh,worker.supplement_due)
        self.assertNotIn(fresh,worker.missing)
        self.assertEqual(worker.choose(pool,core,set(),1800,settling=True),whole)

    def test_no_advance_on_bad_supplement_and_multi_page_rate_recovers(self):
        worker,pool=StockMarketBatches(),stocks(5968)
        core=dict(list(pool.items())[:359])
        missing=set(list(pool)[-390:])
        whole=worker.choose(pool,core,set(),0)
        worker.finish(whole,pool.keys()-missing,core,0)
        first=worker.choose(pool,core,set(),30)
        worker.finish(first,set(),core,30)
        self.assertFalse(worker.supplement_due)
        self.assertEqual(worker.choose(pool,core,set(),210),first)
        checks=0
        for stamp in range(210,7201,30):
            picked=worker.choose(pool,core,set(),stamp)
            if picked.kind=='whole':
                worker.finish(picked,pool.keys()-missing,core,stamp)
            else:
                checks+=1
                worker.finish(picked,set(core),core,stamp)
        self.assertLess(checks,25)
        self.assertEqual(set(worker.supplement_due),missing)
        self.assertEqual({misses for _,misses in worker.supplement_due.values()},{3})

    def test_large_priority_batch_retains_good_rows_and_counts_bad_rows_without_logging_payload(self):
        client, receipt = Mock(route='primary'), {}
        row = dict(ts_code="000001.SZ", name="stock", trade_time="2026-11-19 13:21:10",
                   close=10,pre_close=9,high=11,low=9,open=10,vol=123,amount=1230)
        client.request.return_value=[row,dict(row,ts_code="000002.SZ",high=2),{"ts_code":"000003.SZ"},{}]
        with patch.object(relay,'relay_client',return_value=nullcontext(client)) as session, patch.object(
                relay,'shanghai_now',return_value=AT):
            rows=relay.collect('fixture','rt_k',stocks(359),5,receipt=receipt)
        session.assert_called_once_with('fixture',timeout=8,min_gap_seconds=5,quotes=True)
        self.assertEqual([r['id'] for r in rows],['000001.SZ'])
        self.assertEqual(receipt["rejected"],{"invalid_bar":1, "invalid_field":1})
        self.assertEqual((receipt['received'],receipt['accepted'],receipt['ignored']),(4,1,1))
        self.assertNotIn("fixture",str(receipt))
        self.assertNotIn("000001",str(receipt))

    def test_longer_full_market_timeout_and_small_batch_with_one_request(self):
        for api,selector,limit in [('rt_k',StockMarketBatches.full_selector,9),
                                   ('rt_k','6*.SH',5),('rt_k',None,5),('rt_idx_k','*.SH',5)]:
            client = Mock()
            client.request.return_value = []
            with patch.object(relay,'relay_client',return_value=nullcontext(client)) as session:
                with self.assertRaises(relay._Failure):
                    relay.collect('fixture',api,{'600000.SH':'600000.SH'},6,selector=selector)
            session.assert_called_once_with('fixture',timeout=limit,min_gap_seconds=6,quotes=True)
            client.request.assert_called_once_with(api,{'ts_code':selector or '600000.SH'})

    def test_truncated_venue_falls_back_to_bounded_exact_pages_without_starving_core(self):
        worker = StockMarketBatches()
        pool = stocks(900)
        core = dict(list(pool.items())[:50])
        primary = worker.choose(pool,core,set(),10)
        worker.finish(primary, set(core), core, 10)
        self.assertIsNone(worker.choose(pool,core,set(),20))
        worker.finish(None,set(core),core,20)
        shard = worker.choose(pool,core,set(),30)
        self.assertEqual(shard.selector,'0*.SZ')
        worker.finish(shard,set(list(pool)[:250]),core,30)
        seen = set()
        for stamp in range(40,200,20):
            self.assertIsNone(worker.choose(pool,core,set(),stamp))
            worker.finish(None,set(core),core,stamp)
            page = worker.choose(pool,core,set(),stamp+10)
            self.assertIsNone(page.selector)
            self.assertLessEqual(len(page.symbols),400)
            returned = set(list(page.symbols)[:250])
            worker.finish(page,returned,core,stamp+10)
            seen.update(returned)
        self.assertEqual(seen,set(pool))

    def test_archive_replays_distinct_source_times_and_collision_without_overwrite(self):
        with TemporaryDirectory() as folder:
            archive = StockBatchArchive(Path(folder))
            for at in [AT-timedelta(days=3), AT-timedelta(days=1), AT, AT]:
                archive.record([quote('600000.SH',at-timedelta(seconds=21))],at)
            self.assertFalse((Path(folder)/'2026-11-16').exists())
            self.assertTrue((Path(folder)/'2026-11-18').exists())
            files = sorted((Path(folder)/'2026-11-19').glob('*.json.gz'))
            self.assertEqual(len(files),2)
            obj = json.loads(gzip.decompress(files[0].read_bytes()))
            self.assertEqual(obj['received_at'],AT.isoformat())
            self.assertEqual(obj['stocks'][0]['previous_close'],9)
            self.assertEqual(obj['stocks'][0]['quote_timestamp'],(AT-timedelta(seconds=21)).isoformat(timespec='seconds'))

    def test_unopened_roster_updates_without_extra_api_or_expanded_public_feed(self):
        with TemporaryDirectory() as folder, ExitStack() as mocks:
            state = Path(folder)
            src = state/'view.json'
            public = state/'quote-output'
            pool = stocks(520)
            core = next(iter(pool))
            relay.publish(src,{'market':[],'sectors':[{'id':'801780.SI','stocks':[{'provider':'stock_api','ts_code':core}]}]})
            relay.publish(public/'sector-members/885864.TI.json', {
                'code':'885864.TI','source':'sxdata_sector_members','status':'ready','members':[{'code':c} for c in pool]})
            (state/'primary-data-token').write_text("ac"*28)
            mocks.enter_context(patch.dict('os.environ', {'CREDENTIALS_DIRECTORY':str(state),
                   'RADAR_EXPECTED_PRIMARY_KEY_SHA256':sha256(b"ac"*28).hexdigest()}))
            mocks.enter_context(patch.multiple(relay,STATE=state,SOURCE=src))
            mocks.enter_context(patch('market_daily.read_daily',return_value={}))
            mocks.enter_context(patch('market_daily.merge_daily'))
            mocks.enter_context(patch.object(relay,'shanghai_now',return_value=AT))
            mocks.enter_context(patch.object(relay,'restore_gate_cooldowns'))
            mocks.enter_context(patch.object(relay.QuoteSchedule,'admit',side_effect=['rt_k']))
            collect = mocks.enter_context(patch.object(relay,'collect',return_value=[quote(c,AT) for c in pool]))
            mocks.enter_context(patch.object(relay.time,'sleep',side_effect=StopIteration))
            with self.assertRaises(StopIteration):
                relay.start(SimpleNamespace(diagnostic=False,close_snapshot=False))
            collect.assert_called_once()
            self.assertEqual(collect.call_args.kwargs['selector'],'3*.SZ,6*.SH,0*.SZ,9*.BJ')
            self.assertEqual(len(json.loads((public/'board-stock-quotes.json').read_bytes())['stocks']),520)
            self.assertEqual([r['id'] for r in json.loads((public/'stock-quotes.json').read_bytes())['stocks']],[core])
            self.assertEqual(len(list((state/'asset-research/stock-batches').glob('*/*.json.gz'))),1)
