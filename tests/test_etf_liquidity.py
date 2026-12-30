import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / 'deploy/tencent-preview'))
from etf_liquidity import shanghai_now, trading_window, update, project, markets, split, slot_delay


class EtfLiquidity(unittest.TestCase):
    def setUp(self):
        self.now = shanghai_now(datetime(2026,12,1,10,30,55))
        self.a, self.b, self.sz = '510300.SH','511130.SH','159915.SZ'
        self.allowed = {self.a,self.b,self.sz}

    def quote(self, code, time='10:30:00', v=2500, cash=10400.5):
        return dict(ts_code=code, trade_time='2026-12-01 '+time, vol=v, amount=cash)

    def test_appends_each_market_preserves_timestamp_and_native_units(self):
        snap = update({},[self.quote(self.a),self.quote(self.b,'09:46:20'),self.quote('501075.SH')],self.allowed,'SH',self.now)
        self.assertEqual(set(snap['items']),{self.a,self.b})
        self.assertEqual(snap['items'][self.a]['volume']['value'],2500)
        self.assertEqual(snap['items'][self.b]['amount']['as_of'],'2026-12-01T09:46:20+08:00')
        self.assertEqual(snap['items'][self.b]['amount']['unit'],'元')
        both = update(snap,[self.quote(self.sz)],self.allowed,'SZ',self.now)
        self.assertEqual(set(both['items']), self.allowed)
        self.assertIs(update(both,[self.quote(self.a,'10:29:30',v=2)],self.allowed,'SH',self.now), both)

    def test_empty_stale_future_and_invalid_records_preserve_previous(self):
        old = {'trade_date':'2026-11-30','items':{self.a:{}}}
        self.assertIs(update(old,[self.quote(self.a,'10:13:00'),self.quote(self.b,'10:31:10'),
            self.quote(self.b,v=-2),self.quote(self.a,cash=float('nan'))],self.allowed,'SH',self.now),old)
        out = update(old,[self.quote(self.sz)],self.allowed,'SZ',self.now)
        self.assertEqual(set(out['items']),{self.sz})

    def test_one_combined_fetch_checks_both_exchanges_independently(self):
        selected=markets(self.now,{})
        self.assertEqual(selected,("SH","SZ"))
        rows=[self.quote(self.a), self.quote(self.b), self.quote(self.sz)]
        packet,receipt,missing=project({},rows,self.allowed,selected,self.now)
        self.assertEqual(set(packet["items"]),self.allowed)
        self.assertEqual(receipt["SH"]["valid"],2)
        self.assertFalse(missing)
        self.assertIs(project(packet,rows,self.allowed,selected,self.now)[0],packet)
        bad=[self.quote(self.sz), self.quote(self.a,"10:12:00"),None,{},self.quote(self.b,v=-1)]
        partial,_,missing=project({},bad,self.allowed,selected,self.now)
        self.assertEqual(set(partial["items"]),{self.sz})
        self.assertEqual(missing,["SH"])
        old=dict(packet,trade_date="2026-11-30")
        short,_,missing=project(old,[self.quote(self.sz),self.quote(self.a)],self.allowed,selected,self.now)
        self.assertEqual(missing,["SH"])
        self.assertNotIn(self.b,short["items"])

    def test_combined_cycle_issues_one_request_only_and_no_same_minute_retry(self):
        from unittest.mock import patch
        import etf_liquidity as feed
        with patch.object(feed,"shanghai_now",side_effect=lambda dt=None: shanghai_now(dt) if dt else self.now), \
                patch.object(feed,"read",return_value={}), patch.object(feed,"eligible_codes",return_value=self.allowed), \
                patch.object(feed,"relay_client") as connection, patch.object(feed,"publish") as send:
            client=connection.return_value.__enter__.return_value
            client.request_primary.return_value=[self.quote(self.a)]
            feed.main()
            client.request_primary.assert_called_once_with("rt_etf_k",{"ts_code":"5*.SH,1*.SZ"})
            self.assertEqual(send.call_count,2)
            self.assertEqual(send.call_args_list[0].args[0],feed.OUTPUT)
            self.assertEqual(send.call_args_list[1].args[0],feed.ROUTING)
            self.assertEqual(feed.markets(self.now+timedelta(minutes=1),send.call_args.args[1]),("SZ",))

    def test_split_prioritizes_missing_next_then_rejoins(self):
        for minute in (0,1):
            now=self.now+timedelta(minutes=minute)
            for preferred in ("SH","SZ"):
                route=split(now,preferred)
                chosen=[markets(now+timedelta(minutes=i),route) for i in range(1,12)]
                self.assertEqual(chosen[0],(preferred,))
                self.assertNotEqual(chosen[1],chosen[0])
                self.assertEqual(chosen[:2]*5,chosen[:10])
                self.assertEqual(chosen[-1],("SH","SZ"))

    def test_schedule_and_after_close_validation(self):
        close = self.now.replace(hour=19)
        self.assertFalse(trading_window(close))
        self.assertFalse(trading_window(self.now.replace(hour=12)))
        self.assertTrue(trading_window(self.now))
        batch = update({},[self.quote(self.a,'15:00:02')], self.allowed,'SH',close)
        self.assertEqual(batch['items'][self.a]['volume']['as_of'],'2026-12-01T15:00:02+08:00')

    def test_bounded_retries_when_a_venue_lacks_auction_trades(self):
        from etf_liquidity import pending_close
        late=self.now.replace(hour=15,minute=9)
        self.assertTrue(trading_window(late))
        self.assertFalse(trading_window(late.replace(minute=11)))
        self.assertTrue(pending_close({},self.allowed,late))
        packet={"trade_date":late.date().isoformat(),"items":{c:{"quote":{"as_of":"2026-12-01T15:00:00+08:00"}}
                                                            for c in self.allowed}}
        self.assertFalse(pending_close(packet,self.allowed,late))
        packet["items"][self.a]["quote"]["as_of"]="2026-12-01T14:56:51+08:00"
        self.assertTrue(pending_close(packet,self.allowed,late))
        self.assertTrue(trading_window(late.replace(hour=11,minute=34)))

    def test_late_or_blocked_slot_cannot_steal_the_next_window(self):
        for sec in (16,46):
            start=self.now.replace(second=sec)
            self.assertEqual(slot_delay(start,start,(0,0)),0)
            self.assertEqual(slot_delay(start,start+timedelta(seconds=3),(0,1)),4)
            self.assertGreaterEqual(slot_delay(start,start,(10,2)),10)
            self.assertGreater(slot_delay(start,start+timedelta(seconds=31),(0,0)),4)
        start=self.now.replace(second=0)
        self.assertEqual(slot_delay(start,start,(0,0)),14)
        for hour,minute in ((11,30),(15,0)):
            after = start.replace(hour=hour,minute=minute,second=49)
            self.assertEqual(slot_delay(after,after,(0,0)),0)

    def test_combined_shortfall_prefers_missing_exchange_on_following_slot(self):
        for slot,delta in ((16,30),(46,30)):
            now=self.now.replace(second=slot)
            for preferred in ('SH','SZ'):
                route=split(now,preferred)
                self.assertEqual(markets(now+timedelta(seconds=delta),route),(preferred,))
                self.assertNotEqual(markets(now+timedelta(seconds=60),route),(preferred,))

    def test_unchanged_and_empty_trades_are_not_new_quotes(self):
        rows=[self.quote(self.a,cash=0,v=0),self.quote(self.b)]
        snap=project({},rows,self.allowed,("SH",),self.now)[0]
        out,info,_=project(snap,[rows[0],self.quote(self.b,"10:29:51")],self.allowed,("SH",),self.now)
        self.assertIs(out,snap)
        self.assertEqual((info["SH"]["repeated"],info["SH"]["older"],info["SH"]["inactive"]),(1,1,1))

    def test_split_follows_real_sends_across_cutoffs_and_survives_a_missed_slot(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch
        import etf_liquidity as feed

        @contextmanager
        def connection(*args, **kwargs):
            client = SimpleNamespace(route=None)
            def send(api, params):
                client.route="primary"
                selector=params["ts_code"]
                starts.append(selector)
                code=self.sz if selector=="1*.SZ" else self.a
                return [self.quote(code,current.strftime("%H:%M:00"))]
            client.request_primary=send
            yield client

        with patch.dict(feed.os.environ,INVOCATION_ID="offline"), \
                patch.object(feed,"shanghai_now",side_effect=lambda dt=None: shanghai_now(dt) if dt else current), \
                patch.object(feed,"read",side_effect=lambda path: state.get(path,{})), \
                patch.object(feed,"eligible_codes",return_value=self.allowed), \
                patch.object(feed,"relay_client",side_effect=connection), \
                patch.object(feed,"gate_state",side_effect=lambda _: (0,5 if current.second==16 else 0,"")), \
                patch.object(feed,"publish",side_effect=lambda path,data:state.update({path:data})):
            for hour,minute in ((10,9),(11,29),(14,59)):
                with self.subTest(hour=hour):
                    state, starts = {}, []
                    start = current = self.now.replace(hour=hour,minute=minute,second=46)
                    feed.main()  # Combined returned SH only.
                    deadline=state[feed.ROUTING]["until"]
                    for elapsed in ([30,60,90,120] if hour==10 else [63,123]):
                        current=start+timedelta(seconds=elapsed)
                        feed.main()
                    self.assertEqual(starts,["5*.SH,1*.SZ","1*.SZ","5*.SH"])
                    self.assertEqual(set(state[feed.OUTPUT]["items"]),{self.a,self.sz})
                    self.assertEqual(state[feed.ROUTING]["until"],deadline)
                    self.assertEqual(markets(datetime.fromisoformat(deadline),state[feed.ROUTING]),("SH","SZ"))

    def test_legacy_route_alternates_the_two_remaining_closing_slots(self):
        for hour,minute in ((11,29),(14,59)):
            before=self.now.replace(hour=hour,minute=minute,second=49)
            for venue in ("SH","SZ"):
                route=split(before,venue)
                self.assertEqual(markets(before+timedelta(minutes=1),route),(venue,))
                self.assertNotEqual(markets(before+timedelta(minutes=2),route),(venue,))

if __name__=='__main__':
    unittest.main()


class EtfPrices(unittest.TestCase):
    def setUp(self):
        self.now = shanghai_now(datetime(2026,12,1,10,30,55))
        self.code = "513050.SH"
        self.data = dict(ts_code=self.code, close=1.025, pre_close=1.0, high=1.03, low=0.98,
                         open=0.99, vol=1000, amount=1016.8, trade_time="2026-12-01 10:30:35")

    def snapshot(self, old=None, **values):
        return update(old or {}, [{**self.data, **values}], {self.code}, "SH", self.now)

    def test_actual_trade_and_previous_close(self):
        packet = self.snapshot()
        row = packet["items"][self.code]
        self.assertEqual(row["quote"], dict(price=1.025, pre_close=1, high=1.03, low=0.98, open=0.99,
                                            as_of="2026-12-01T10:30:35+08:00", change_pct=2.5))
        self.assertEqual(row["amount"]["value"],1016.8)
        self.assertIs(self.snapshot(packet, close=0.98, trade_time="2026-12-01 10:29:35"),packet)

    def test_zero_invalid_or_inconsistent_prices_are_not_invented(self):
        for change in (dict(close=0),dict(close=True),dict(close=float("nan")),dict(vol=0)):
            row = self.snapshot(**change)["items"][self.code]
            self.assertNotIn("quote",row)
        quote=self.snapshot(pre_close=0,low=1.026)["items"][self.code]["quote"]
        self.assertEqual(set(quote),{"as_of","price"})
        self.assertEqual(self.snapshot(close=0.98)["items"][self.code]["quote"]["change_pct"],-2.0)
