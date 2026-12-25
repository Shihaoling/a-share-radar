"""Validate the offline paired-series recovery before any live publication."""
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from copy import deepcopy

from scripts import restore_index_minute_nets as restore
import order_flows as flow
import index_orders as io
import index_order_minutes as worker


DAY = "2026-12-24"


class RestoreIndexMinutes(unittest.TestCase):
    def setUp(self):
        self.n = {k:v for v,k in enumerate(io.INDICES,1)}

    def fetch(self, a, b):
        market,code,name=io.INDICES[a]
        lines=[]
        for j,hm in enumerate(flow.CLOCK,1):
            size=(self.n[a]+self.n[b])*j
            fields=",".join(str(n*size)+".0" for n in (12,-5,-7,-3,15))
            lines.append(f"{DAY} {hm},{fields}")
        return dict(rc=0,data=dict(market=market,code=code,name=name,klines=lines))

    def packet(self, key):
        return dict(schema_version=1,date=DAY,code=key,source=io.h5.PAGE,currency="CNY",
                    columns=flow.COLUMNS,samples=[],history=[[DAY,*[x*self.n[key]*240 for x in (12,15,-3,-7,-5)]]])

    def test_complete_tapes_no_synthetic_pairs_and_no_rollover(self):
        recovered=restore.recover(DAY,self.fetch,self.packet)
        self.assertEqual(set(recovered),set(io.INDICES))
        for key,packet in recovered.items():
            published=deepcopy(packet)
            data=published.pop("minute_net")
            self.assertEqual(published,self.packet(key))
            self.assertEqual(len(data["points"]),240)
            self.assertEqual(data["points"][-1][1:],published["history"][-1][1:])
            self.assertEqual([row[0] for row in data["points"][119:121]],["11:30","13:01"])
            next_day=flow.datetime.fromisoformat("2026-12-25T09:30:06+08:00")
            self.assertNotIn("minute_net",io.update(key,next_day,packet))

    def test_no_interpolation_wrong_date_or_cross_symbol(self):
        a,b=restore.PAIRS[0]
        for change in ("missing","duplicate","symbol","day","odd","empty"):
            data=self.fetch(a,a)
            lines=data["data"]["klines"]
            if change=="missing":lines.pop()
            if change=="duplicate":lines[0]=lines[1]
            if change=="symbol":data["data"]["code"]=io.INDICES[b][1]
            if change=="day":lines[52]=lines[52].replace(DAY,"2026-12-23")
            if change=="odd":lines[0]=DAY+" 09:31,24,-9,-15,-6,30"
            if change=="empty":lines[0]=DAY+" 09:31,24,,-14,-6,30"
            with self.subTest(change=change),self.assertRaises(ValueError):
                restore.parse(data,a,DAY,2)

    def test_peer_and_day_must_reconcile(self):
        def incorrect(a,b):
            data=self.fetch(a,b)
            if a!=b:data["data"]["klines"][0]=DAY+" 09:31,12,-5,-7,-3,15"
            return data
        with self.assertRaisesRegex(ValueError,"unverified"):
            restore.recover(DAY,incorrect,self.packet)
        def wrong(key):
            p=self.packet(key)
            p["history"][-1][3]+=1_000_000
            return p
        with self.assertRaises(ValueError):
            restore.recover(DAY,self.fetch,wrong)

    def setup_repair(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.data=root/"public"
        self.store=root/"private"
        self.urls={url:pair for pair,url in worker.URLS.items()}
        self.calls=[]
        for key in self.n:
            flow.publish(self.data/f"index-orders-{key}.json",self.packet(key))

    def after(self,at="19:08:17",read=None,day=DAY,**kw):
        def request(url):
            pair=self.urls[url]
            self.calls.append(pair)
            return self.fetch(*pair)["data"]
        now=flow.datetime.fromisoformat(day+"T"+at+"+08:00")
        return worker.repair(now,read or request,output=self.data,archive=self.store,pause=lambda _:None,**kw)

    def test_timer_only_replays_missing_and_uses_checked_copy_on_interruption(self):
        self.setup_repair()
        self.assertFalse(self.after("15:04:50"))
        self.assertFalse(self.after(day="2026-12-26"))
        self.assertEqual(self.calls,[])
        result=self.after()
        self.assertEqual(len(set(self.calls)),9)
        self.assertEqual(sorted(result["updated"]),sorted(io.INDICES))
        self.assertEqual(sum(v["net"] for v in result["indices"].values()),6*240)
        self.assertEqual(result["deferred"],[])
        before={p:p.stat().st_mtime_ns for p in self.data.iterdir()}
        self.assertEqual(self.after("20:08:17")["requests"],0)
        self.assertEqual({p:p.stat().st_mtime_ns for p in self.data.iterdir()},before)
        flow.publish(self.data/"index-orders-sh000300.json",self.packet("sh000300"))
        self.assertEqual(self.after("21:08:17")["updated"],["sh000300"])
        self.assertEqual(len(self.calls),9)
        self.assertEqual(len(list(self.data.iterdir())),6)
        self.assertEqual(self.after(day="2026-12-25")["requests"],0)

    def test_pair_failure_wrong_day_correction_and_throttle_are_isolated(self):
        self.setup_repair()
        a,b=restore.PAIRS[1]
        def bad(url):
            value=self.fetch(*self.urls[url])["data"]
            if self.urls[url]==(a,b):
                value["klines"][22]=value["klines"][22].replace(DAY,"2026-12-25")
            return value
        result=self.after(read=bad)
        self.assertEqual(result["deferred"],[a+"-"+b])
        self.assertEqual(len(result["updated"]),4)
        for k in (a,b):
            self.assertEqual(json.loads((self.data/f"index-orders-{k}.json").read_bytes()),self.packet(k))
        unavailable=Mock(side_effect=OSError("no connection"))
        self.assertEqual(self.after(read=unavailable)["requests"],1)
        self.assertEqual(self.after(read=unavailable,blocked=lambda:True)["requests"],0)
        unavailable.assert_called_once()
        self.assertEqual(self.after()["requests"],3)
        file=self.data/f"index-orders-{a}.json"
        saved=json.loads(file.read_bytes())
        amended=saved["history"][-1][1:6]
        amended[0]+=100000
        amended[1]+=100000
        now=flow.datetime.fromisoformat(DAY+"T18:21:17+08:00")
        changed=io.update(a,now,saved,None,{DAY:amended})
        self.assertNotIn("minute_net",changed)
        flow.publish(file,changed)
        self.assertEqual(self.after()["deferred"],[a+"-"+b])
        self.assertEqual(json.loads(file.read_bytes()),changed)

    def test_intervening_new_observation_never_overwritten(self):
        self.setup_repair()
        key=restore.PAIRS[0][0]
        latest=dict(self.packet(key),source_time=DAY+"T15:10:10+08:00")
        def advance(url):
            flow.publish(self.data/f"index-orders-{key}.json",latest)
            return self.fetch(*self.urls[url])["data"]
        result=self.after(read=advance)
        self.assertEqual(len(result["updated"]),4)
        self.assertEqual(flow.read_packet(self.data/f"index-orders-{key}.json"),latest)
