from datetime import datetime
import gzip
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import order_h5 as h5
import order_flows as flow
from test_order_flows import when,quote,bars


def directory():
    rows=quote()['diff']
    rows[0]['f14']='上证指数'
    rows[1]['f14']='深证成指'
    return dict(total=3,diff=[dict(f12='899050',f13=0),*rows])


class H5Feed(unittest.TestCase):
    def test_one_clock_for_both_markets_and_no_other_codes(self):
        t=when()
        rows=directory()
        merged=h5.verified(lambda url:rows,flow.SNAPSHOT,t)
        self.assertEqual(len(merged['diff']),2)
        self.assertEqual(flow.snapshot(merged,t)['orders']['main']['net'],-100000000)
        for bad in [dict(rows,total=41),dict(total=2,diff=rows['diff'][:2]),dict(total=3,diff=[*rows['diff'][1:],rows['diff'][1]])]:
            with self.assertRaises(ValueError):h5.exchanges(bad)
        rows['diff'][1]['f124']-=13
        with self.assertRaises(ValueError):h5.verified(lambda url:rows,flow.SNAPSHOT,t)
        rows['diff'][2]['f14']='深证100'
        with self.assertRaises(ValueError):h5.exchanges(rows)

    def test_no_future_minute_and_no_oversized_unzip(self):
        raw=b'{"rc":0,"data":{"test":1}}'
        self.assertEqual(h5.decode(gzip.compress(raw)),h5.decode(raw))
        with self.assertRaises(ValueError):h5.decode(gzip.compress(b"x"*90001))
        data=bars("2026-12-23 10:22","2026-12-23 10:23")
        r=h5.verified(lambda _:data,flow.MINUTES,when())
        self.assertEqual(flow.nets(r,when())[-1][0],"10:22")

    def test_days_are_matched_by_date_not_position(self):
        a=bars('2026-12-21','2026-12-22','2026-12-23')
        b=dict(bars('2026-12-22','2026-12-23'),market=0,code='399001')
        data=h5.daily([a,b],'2026-12-23')
        self.assertEqual(flow.nets(data,when('15:05:00'),True),[
            [d,-200000000,-140000000,-60000000,48000000,152000000] for d in ['2026-12-22','2026-12-23']])
        with self.assertRaises(ValueError):h5.daily([b,a],'2026-12-23')
        b['klines'][-1]='2026-12-23,1,2,3'
        with self.assertRaises(ValueError):h5.daily([a,b],'2026-12-23')
