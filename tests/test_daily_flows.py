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
