from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import capital_flows as flows
from pipeline.stock_api import _Failure

DAY = "2026-12-01"
RAW = {**dict.fromkeys(flows.STOCK_FIELDS, 1), "trade_date": "20261201",
       "ts_code": "600000.SH", "net_mf_amount": -3.5}


class CapitalFlowTests(unittest.TestCase):
    def test_units_net_and_missing(self):
        buy_sell, large, net = flows.stock_series(RAW, DAY)
        self.assertEqual((buy_sell["inflow"], buy_sell["outflow"], buy_sell["net"]), (40000, 40000, None))
        self.assertEqual((net["inflow"], net["outflow"], net["net"]), (None, None, -35000))
        self.assertEqual((large["inflow"], large["outflow"], large["net"]), (20000, 20000, None))
        incomplete = flows.stock_series({**RAW, "buy_sm_amount": None, "net_mf_amount": 0}, DAY)
        self.assertIsNone(incomplete[0]["inflow"])
        self.assertEqual(incomplete[-1]["net"], 0)
        ths = {"ts_code": "888888.TI", "net_buy_amount": "2.01", "net_sell_amount": 3,
               "net_amount": -1, "trade_date": "20261201"}
        sector = flows.source_packet("moneyflow_cnt_ths", [ths], DAY)["items"]["888888.TI"][0]
        self.assertEqual((sector["inflow"], sector["outflow"], sector["net"]), (201000000, 300000000, -100000000))
        with self.assertRaises(_Failure):
            flows.source_packet("moneyflow", [RAW], "2026-11-30")

    def test_exclude_funds_and_non_cny(self):
        rows = [{**RAW, "ts_code": c} for c in ["600000.SH", "510300.SH", "200001.SZ", "00700.HK"]]
        self.assertEqual(list(flows.source_packet("moneyflow", rows, DAY)["items"]), ["600000.SH"])

    def test_bse_zero_filled_net_column_and_dated_fallback(self):
        prior_day = "2026-11-30"
        rows = [{**RAW, "ts_code": f"92000{i}.BJ", "trade_date": "20261130", "net_mf_amount": 0}
                for i in range(6)]
        prior = flows.source_packet("moneyflow", rows, prior_day)
        self.assertEqual([r["key"] for r in prior["items"]["920002.BJ"]], ["trade","large_trade"])
        rows[-1]["net_mf_amount"] = 20
        self.assertEqual(flows.source_packet("moneyflow", rows, prior_day)["items"]["920002.BJ"][-1]["net"], 0)
        current = flows.source_packet("moneyflow", [RAW], DAY)
        with tempfile.TemporaryDirectory() as tmp:
            def fetch(api, params):
                return rows if params["offset"] == 0 else []
            result = flows.latest_bse(Path(tmp), current, fetch)
            self.assertEqual(result["920002.BJ"][0]["as_of"], prior_day)
            self.assertNotIn("920002.BJ", current["items"])
            result = flows.latest_bse(Path(tmp), current, lambda *_: self.fail("fetch after cached session"))
            self.assertIn("920002.BJ", result)

    def test_aggregation_uses_same_day_individual_amounts_not_weights(self):
        codes = ["600000.SH", "600001.SH", "600002.SH", "600003.SH", "00700.HK"]
        rows = [{**RAW, "ts_code": c} for c in codes[:-1]]
        packet = flows.source_packet("moneyflow", rows, DAY)
        roster = {"code": "000001.SH", "method": "index_weight", "status": "ready",
                  "as_of": "2026-11-30", "members": [{"code": c} for c in codes]}
        results = flows.aggregate("000001.SH", roster, packet)
        self.assertEqual(results[0]["coverage"]["pct"], 80)
        self.assertEqual(results[0]["inflow"], 160000)
        self.assertEqual(results[1]["inflow"], 80000)
        self.assertEqual(results[-1]["net"], -140000)
        self.assertFalse(flows.aggregate("000001.SH", {**roster, "as_of":"2026-12-02"}, packet))
        self.assertFalse(flows.aggregate("000001.SH", {**roster, "status":"partial"}, packet))
        packet["items"][codes[0]][0]["as_of"] = "2026-11-30"
        self.assertEqual([r["key"] for r in flows.aggregate("000001.SH",roster,packet)], ["large_trade", "active_net"])

    def test_roster_validation_and_pagination(self):
        row = {"index_code":"000001.SH","con_code":"600000.SH","trade_date":"20261130","weight":100}
        self.assertFalse(flows.weight_packet("000001.SH", [row,row], "2026-11-30"))
        self.assertFalse(flows.weight_packet("000001.SH", [{**row,"weight":40}], "2026-11-30"))
        self.assertTrue(flows.weight_packet("000001.SH", [row], "2026-11-30"))
        with self.assertRaises(_Failure):
            flows.all_rows(lambda _api, _params: [row], "index_weight", {})

    def test_shards_retain_old_dates_and_empty_funds(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(flows,"BUCKETS",["00","intl"]):
            p = Path(tmp)
            items = {k:{} for k in flows.KINDS}
            items["stock"]["600000.SH"] = flows.stock_series(RAW, DAY)
            flows.publish_shards(p, items, DAY)
            items["stock"].clear()
            flows.publish_shards(p, items, "2026-12-02")
            self.assertEqual(flows.read_packet(p/"stock-trade-00.json")["items"]["600000.SH"]["series"][0]["as_of"], DAY)
            self.assertEqual(flows.read_packet(p/"fund-trade-00.json")["items"], {})
            self.assertEqual(flows.shard("HSI"), "intl")


if __name__ == "__main__":
    unittest.main()
