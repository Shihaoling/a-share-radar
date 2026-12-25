from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import order_flows as orders
import order_push as stream


def packet(m,c,stamp):
    row=dict(f57=c,f107=m,f86=stamp,f135=25000000,f136=75000000,f137=-50000000)
    for k,(b,s) in enumerate(((10,45),(15,30),(37,25),(48,10))):
        for i,v in enumerate((b,s,b-s)):
            row["f"+str(138+3*k+i)]=v*1000000
    return dict(data=row,rc=0,full=1)


class TestOrderStreams(unittest.TestCase):
    def setUp(self):
        self.now=datetime.fromisoformat("2026-12-24T13:35:17+08:00")
        self.t=int(self.now.timestamp())

    def test_relative_deltas_require_bound_full_quote_and_money(self):
        p=packet(1,"000001",self.t)
        retained,row=stream.parse(p,1,"000001",{})
        self.assertEqual(row["f72"],-15000000)
        self.assertEqual(row["f62"],-50000000)
        update=dict(full=0,rc=0,data=dict(f86=self.t+3,f147=49000000,f149=39000000))
        self.assertEqual(stream.parse(update,1,"000001",retained)[1]["f84"],39000000)
        self.assertIsNone(stream.parse(dict(update,data=dict(f86=self.t+4)),1,"000001",retained)[1])
        for values in (dict(f57="399001"),dict(f107=0),dict(f138=0),dict(f138=None),dict(f137=0),dict(f86=self.t-1)):
            with self.assertRaises((KeyError,TypeError,ValueError)):
                stream.parse(dict(p,data={**p["data"],**values}),1,"000001",retained)
        with self.assertRaises(ValueError):
            stream.parse(update,1,"000001",{})

    def test_both_legs_must_be_present_current_and_synchronous(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            for lag in (33,13,4):
                for m,c in stream.CODES:
                    p=packet(m,c,self.t-lag*m)
                    stream.publish(root/(c+".json"),stream.parse(p,m,c,{})[1])
                    if m and lag==33:self.assertIsNone(stream.paired(root,self.now))
                if lag>12:self.assertIsNone(stream.paired(root,self.now))
            self.assertEqual(stream.paired(root,self.now)["as_of"],"13:35:13")
            calls=[]
            def offline(url):
                calls.append(url)
                raise OSError()
            p=orders.collect(self.now,output=root/'data',live_root=root,fetch=offline)
            self.assertNotIn(orders.SNAPSHOT,calls)
            self.assertEqual(p["snapshot"]["orders"]["main"]["net"],-100000000)
            (root/"399001.json").write_text("[")
            self.assertIsNone(stream.paired(root,self.now))
            self.assertEqual(orders.collect(self.now,output=root/'data',live_root=root,fetch=offline),p)
            self.assertIn(orders.SNAPSHOT,calls)

    def test_one_connected_market_reserves_only_the_second_http_slot(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            t=self.now.replace(second=47)
            row=stream.parse(packet(0,"399001",int(t.timestamp())),0,"399001",{})[1]
            stream.publish(root/"399001.json",row)
            self.assertEqual(stream.single_leg(root,t),"399001")
            calls=[]
            def offline(url):
                calls.append(url)
                raise OSError()
            p=orders.collect(t,output=root/'data',live_root=root,fetch=offline)
            self.assertNotIn("snapshot",p)
            self.assertNotIn(orders.SNAPSHOT,calls)
            orders.collect(t.replace(minute=36,second=17),output=root/'data',live_root=root,fetch=offline)
            self.assertEqual(calls.count(orders.SNAPSHOT),1)
            orders.collect(t.replace(minute=36),output=root/'data',live_root=root,fetch=offline)
            self.assertEqual(calls.count(orders.SNAPSHOT),2)

    def test_clock(self):
        self.assertGreater(stream.remaining(self.now),0)
        for t in ("09:29","11:45","12:58","15:02"):
            self.assertEqual(stream.remaining(datetime.fromisoformat("2026-12-24T"+t+":00+08:00")),0)
        self.assertEqual(stream.remaining(datetime.fromisoformat("2026-12-26T13:01:00+08:00")),0)
