"""Factual checks for the overview flow tape, including incomplete disclosures."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import capital_flows
import daily_flows as flows
import personal_workspace as workspace

DAY = "2026-12-21"
PREV = "2026-12-18"


def sample_rows():
    amounts = {f"{side}_{size}_amount": 100 for side in flows.SIDES for size in flows.SIZE}
    amounts.update(buy_elg_amount=130, sell_md_amount=120, sell_sm_amount=110,
                   trade_date=DAY.replace("-", ""), net_mf_amount=93)
    return [dict(amounts, ts_code=f"{start+i:06}.{suffix}") for start, suffix, count in
            [(600000, "SH", 2000), (603000, "SH", 200), (0, "SZ", 2700)] for i in range(count)]


def hk(market, buy="30,691.27", sell="29,212.38", total="59,903.65"):
    return {"market": market+" Southbound", "tradingDay": 1, "date": DAY, "content": [
        {"table": {"classname": "tradingTable", "schema": [["Sell Turnover","Total Turnover","Buy Turnover"]],
                   "tr": [{"td":[[v]]} for v in (sell,total,buy)]}}]}


def feed(data):
    return ("\ufefftabData = "+json.dumps(data)+";\n").encode()


class TestDailyFlows(unittest.TestCase):
    def test_four_tiers_use_amounts_not_active_total(self):
        rows=sample_rows()
        n=len(rows)
        data=flows.domestic(rows+[dict(rows[0],ts_code=code) for code in
                            ("920003.BJ","510300.SH","00700.HK","900999.SH")],DAY)
        self.assertEqual((data["date"],data["matched"],data["currency"]),(DAY,n,"CNY"))
        self.assertEqual(data["main"],flows.legs(2300000*n,2000000*n))
        self.assertEqual(data["medium"]["net"],-200000*n)
        self.assertEqual(data["small"]["net"],-100000*n)
        self.assertEqual(sum(data[k]["net"] for k in ("main","medium","small")),0)
        self.assertEqual(capital_flows.source_packet("moneyflow",rows,DAY)["summary"],data)

    def test_incomplete_duplicate_wrong_date_and_unmatched(self):
        rows=sample_rows()
        self.assertIsNone(flows.domestic(rows[:2200],DAY))
        self.assertIsNone(flows.domestic(rows+[rows[0]],DAY))
        self.assertIsNone(flows.domestic(rows,PREV))
        for i,value in enumerate((None, -20, 130, "NaN", True)):
            rows[i]["buy_sm_amount"]=value
        self.assertEqual(flows.domestic(rows,DAY)["matched"],len(rows)-5)
        for row in rows[:110]:
            row["sell_lg_amount"]=None
        self.assertIsNone(flows.domestic(rows,DAY))

    def test_hong_kong_two_independent_channels(self):
        sh,sz=hk("SSE"),hk("SZSE","13,884.13","14,012.07","27,896.20")
        payload=feed([sz,{"market":"SSE Northbound"},sh])
        result=flows.parse_south(payload,DAY)
        self.assertEqual(result["currency"],"HKD")
        self.assertEqual((result["buy"],result["sell"],result["net"]),
                         (44575400000,43224450000,1350950000))
        self.assertEqual(result["sz"]["net"],-127940000)
        with patch.object(flows,"_hkex",side_effect=[ValueError(),result]) as call:
            self.assertEqual(flows.southbound(DAY),result)
            self.assertIn("/chi/",call.call_args.args[0])
        for value in (b"\0"*100,payload+b"fetch('invalid')",feed([sh]),feed([sh,sz,sh]),
                      feed([sh,{**sz,"date":PREV}]),feed([sh,{**sz,"tradingDay":0}]),
                      feed([sz,hk("SSE",total="100")]),feed([sz,hk("SSE",buy="-")])):
            with self.assertRaises(ValueError):
                flows.parse_south(value,DAY)
        closed=feed([{**r,"tradingDay":0} for r in (sh,sz)])
        self.assertEqual(flows.parse_south(closed,DAY),{"date": DAY,"closed": True})

    def test_latest_arrival_and_same_day_repair(self):
        prev={"date":PREV,"a":{"date":PREV,"matched":5220}}
        old=flows.merge(PREV,{},[prev])
        def broken(_):raise TimeoutError()
        def unused(_):self.fail("prior mainland data is complete")
        packet=flows.advance(DAY,old,{"day":PREV,"summary":prev["a"]},unused,broken)
        self.assertEqual(packet["history"],[prev,{"date":DAY}])
        records={"day":DAY,"summary":{"date":DAY,"matched":5223}}
        full=flows.advance(DAY,packet,records,unused,lambda day:{"date":day,"net":123})
        self.assertEqual(full["history"][-1]["a"],records["summary"])
        self.assertEqual([d["south"]["date"] for d in full["history"]],[PREV,DAY])
        smaller=deepcopy(records)
        smaller["summary"]["matched"]=5000
        self.assertEqual(flows.advance(DAY,full,smaller,unused,broken),full)
        self.assertEqual(flows.merge(PREV,full,[{"date":DAY,"south":{"date":DAY,"closed":True}}]),full)

    def test_no_implicit_rollover(self):
        old=flows.merge(DAY,{},[{"date":"2026-12-17"}])
        history=old["history"]
        self.assertEqual([r["date"] for r in history],["2026-12-17",PREV,DAY])
        def repair(day):
            self.assertEqual(day,PREV)
            return {"date":day,"matched":5111}
        packet=flows.advance(DAY,old,{},repair,lambda day:{"date":day,"net":1})
        self.assertEqual(packet["history"][1]["a"]["matched"],5111)
        self.assertNotIn("a",packet["history"][-1])

    def test_legacy_custom_layout_keeps_order(self):
        old=[x for x in reversed(workspace.SECTIONS) if x!="flows"]
        saved={"order":old,"hidden":["calendar"]}
        new=workspace.check_order(saved)
        self.assertEqual(new["order"][new["order"].index("reading")+1],"flows")
        self.assertEqual([x for x in new["order"] if x!="flows"],old)
        self.assertEqual(new["hidden"],["calendar"])


if __name__ == "__main__":
    unittest.main()

class TestIdleRepair(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        from datetime import datetime
        import flow_history
        self.worker=flow_history
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.now=datetime.fromisoformat("2026-12-30T16:20:00+08:00")
        self.end="2026-12-29"
        self.days=list(flows.sessions(self.end,60))
        self.path=self.root/"capital-flows/overview.json"
        self.path.parent.mkdir()
        self.put(26)

    def test_idle_client_real_lock_and_shared_request_admission(self):
        import os
        from pipeline.stock_api import _Failure
        env={"RADAR_SERVICE_GATE_FILE":str(self.root/"rate-gate.json")}
        client=self.worker.Idle("",{"max_requests":1},self.now)
        with patch.dict(os.environ,env),patch.object(self.worker,"shanghai_now",return_value=self.now):
            first=client.reserve("moneyflow",{"primary":True,"bulk":True})
            self.assertIsNotNone(first)
            with self.assertRaises(_Failure) as denied:
                client.reserve("moneyflow",{"primary":True,"bulk":True})
            self.assertTrue(denied.exception.deferred)
            self.assertTrue((self.root/"rate-gate.quotes.lock").is_file())
            self.assertEqual(len(json.loads((self.root/"rate-gate.json").read_text())["request_window"]),1)

    def put(self,n):
        packet=flows.merge(self.end,{},[dict(date=d,a={"date":d,"matched":5200},
                             south={"date":d,"closed":True}) for d in self.days[:n]])
        self.path.write_text(json.dumps(packet))
        return packet

    def test_repair_extends_beyond_existing_26_sessions(self):
        def a(day,*args):return {"date":day,"matched":5000}
        def south(day):return {"date":day,"closed":True}
        for _ in range(34):
            self.worker.run(self.root,self.root/"history","stub",clock=lambda:self.now,read_a=a,read_south=south)
        out=json.loads(self.path.read_text())
        self.assertEqual([d["date"] for d in out["history"]],list(reversed(self.days)))
        self.assertEqual(self.worker.plan(out,{},self.now),{})
        self.assertIsNone(self.worker.run(self.root,self.root/"history","stub",clock=lambda:self.now,
                          read_a=lambda *args:self.fail("no gap"),read_south=lambda *args:self.fail("no gap")))

    def test_backoff_is_per_day_and_per_channel(self):
        def a(day,*args):return {}
        status=self.worker.run(self.root,self.root/"history","stub",clock=lambda:self.now,read_a=a,
                                read_south=lambda day:{"date":day,"closed":True})
        packet=json.loads(self.path.read_text())
        self.assertNotIn("a",packet["history"][0])
        self.assertTrue(packet["history"][0]["south"]["closed"])
        self.assertEqual(self.worker.plan(packet,status,self.now),dict(a=self.days[27],south=self.days[27]))
        self.assertEqual(self.worker.plan(packet,{},self.now),dict(a=self.days[26],south=self.days[27]))
        self.assertFalse(self.worker.allowed(self.now.replace(hour=14)))
        self.assertFalse(self.worker.allowed(self.now.replace(minute=18)))

    def test_late_hkex_release_keeps_refilling_history_during_the_hold(self):
        now=self.now.replace(minute=40)
        end=now.date().isoformat()
        packet=flows.merge(end,self.put(26),[dict(date=end,a={"date":end,"matched":5200})])
        self.path.write_text(json.dumps(packet))
        self.assertEqual(self.worker.plan(packet,{},self.now)["south"],self.days[26])
        self.assertEqual(self.worker.plan(packet,{},now)["south"],end)
        def lag(day):
            raise OSError("upstream has no daily file yet")
        state=self.worker.run(self.root,self.root/"history","test",clock=lambda:now,read_a=lambda *a:None,read_south=lag)
        self.assertEqual(self.worker.plan(packet,state,now)["south"],self.days[26])
        self.assertEqual(self.worker.plan(packet,state,now.replace(hour=17,minute=41))["south"],end)
        self.assertEqual(self.worker.plan(packet,state,now.replace(hour=19,minute=18))["south"],self.days[26])
        # An explicit non-trading status is a valid receipt, not a zero amount.
        packet["history"][-1]["south"]={"date":end,"closed":True}
        self.assertEqual(self.worker.plan(packet,{},now)["south"],self.days[26])

    def test_stock_limit_terminal_and_no_other_feed_change(self):
        samples=sample_rows()
        calls=[]
        def page(query,*args):
            calls.append((query["limit"],query["offset"]))
            return samples[query["offset"]:query["offset"]+query["limit"]]
        for fetch in (lambda:self.worker.domestic(DAY,self.root,self.now,"test",page),
                      lambda:capital_flows.all_rows(lambda api,q:page(q),"moneyflow",{})):
            calls.clear()
            self.assertTrue(fetch())
            self.assertEqual(calls,[(6000,0),(6000,len(samples))])
        calls.clear()
        capital_flows.all_rows(lambda api,q:page(q),"moneyflow_ind_ths",{})
        self.assertEqual(calls,[(2500,0),(2500,2500),(2500,len(samples))])

    def test_hint_visible_only_during_the_a_share_read_even_if_deferred(self):
        from datetime import timedelta
        from history_cadence import flow_waiting
        from pipeline.stock_api import _Failure
        gate=self.root/"relay/rate-gate.json"
        cache=gate.parent/"capital-flows"
        def busy(*args):
            self.assertTrue(flow_waiting(self.now,gate))
            self.assertFalse(flow_waiting(self.now-timedelta(seconds=1),gate))
            self.assertFalse(flow_waiting(self.now+timedelta(seconds=56),gate))
            raise _Failure("collector_busy",deferred=True)
        def south(d):
            self.assertFalse(flow_waiting(self.now,gate))
            return {"date":d,"closed":True}
        result=self.worker.run(self.root,cache,"stub",clock=lambda:self.now,read_a=busy,read_south=south)
        self.assertFalse(flow_waiting(self.now,gate))
        self.assertEqual(result["jobs"]["a"][1],"collector_busy")
        self.assertEqual(result["coverage"],dict(a=26,south=27))

    def test_replay_confirmed_page_and_never_release_truncation(self):
        from pipeline.stock_api import _Failure
        samples=sample_rows()
        calls=[]
        def initial(query,*args):
            if query["offset"]:raise _Failure("busy",deferred=True)
            return samples[:2000]
        with self.assertRaises(_Failure):
            self.worker.domestic(DAY,self.root,self.now,"test",initial)
        def next_page(query,*args):
            offset=query["offset"]
            calls.append(offset)
            return samples[offset:offset+2000]
        result=self.worker.domestic(DAY,self.root,self.now,"test",next_page)
        self.assertEqual(result["matched"],len(samples))
        self.assertEqual(calls,[2000,4000,len(samples)])
        with self.assertRaises(_Failure):
            self.worker.domestic(DAY,self.root,self.now,"test",lambda *args:samples[:200])
