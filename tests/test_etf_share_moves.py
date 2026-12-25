"""Ensure a net share estimate can never be reported as two cash flows."""
from pathlib import Path
import tempfile
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"deploy/tencent-preview")]
import etf_share_moves as moves
import fund_quarter_flows as quarter


class ETFShareMoveTests(unittest.TestCase):
    def test_native_units_dates_and_duplicates(self):
        code = "510300.SH"
        base = {"ts_code":code,"trade_date":"20261130","total_share":115.1234,"nav":2.5}
        result = moves.clean_balances([base, dict(base,trade_date="20261127")],"2026-11-30")
        self.assertEqual(result,{code:(1151234,2.5,None)})
        stale = moves.clean_balances([dict(base,nav_trade_date="20261127")],"2026-11-30")
        self.assertEqual(stale,{code:(1151234,None,None)})
        self.assertFalse(moves.clean_balances([base,base],"2026-11-30"))

    def test_threshold_split_filter_and_gross_amount_absence(self):
        codes = [f"51{i:04}.SH" for i in range(12)]
        catalog = {code:{"name":code} for code in codes}
        old = {code:(200_000_000,1,1) for code in codes}
        new = dict(old)
        new[codes[0]] = (210_000_000,1.1,1.1)
        new[codes[1]] = (190_000_001,1,1)
        new[codes[2]] = (100_000_000,None,1)
        new[codes[3]] = (400_000_000,0.5,0.5)
        new[codes[4]] = (300_000_000,1,1)
        splits={"checked_on":"2026-12-01","oldest":"2026-08-01","events":[[codes[4][:6],"2026-11-30"]]}
        board, entries = moves.snapshot(catalog,"2026-11-27","2026-11-30",old,new,splits)
        self.assertEqual(board["counts"],{"increases":1,"decreases":1})
        self.assertEqual(board["increases"][0]["code"],codes[0])
        self.assertEqual(board["decreases"][0]["code"],codes[2])
        self.assertEqual(board["coverage"]["compared"],10)
        self.assertNotIn(codes[3],entries)
        self.assertNotIn(codes[4],entries)
        series=moves.etf_series(entries[codes[0]],"2026-11-30","2026-11-27")
        self.assertEqual([e["net"] for e in series],[10_000_000,11_000_000])
        self.assertTrue(all(e["inflow"] is None and e["outflow"] is None for e in series))
        self.assertEqual(len(moves.etf_series(entries[codes[2]],"2026-11-30","2026-11-27")),1)
        self.assertIsNone(moves.snapshot(catalog,"2026-11-27","2026-11-30",{},new,splits))

    def test_broad_panel_fixed_sample_uses_each_days_net_asset_value(self):
        dates = ["2026-12-04","2026-12-07","2026-12-08","2026-12-09","2026-12-10","2026-12-11"]
        codes = list(moves.REFERENCE_PRODUCTS)+["000005.SZ"]
        catalog = {c:{"name":c,"index_code":"000300.SH"} for c in codes}
        catalog["990001.SH"]={"index_code":"000300.SH","name":"沪深300增强ETF"}
        catalog["990002.SH"]={"index_code":"unrelated","name":"沪深300行业ETF"}
        sample = {d:{c:{"estimated_net_amount":n*(1 if c!=codes[0] else -2)} for c in catalog}
                  for n,d in enumerate(dates[1:],1)}
        sample[dates[1]][codes[4]]["estimated_net_amount"]=None
        r = moves.broad_market(catalog,dates,sample)
        self.assertEqual((r["daily"]["compared"],r["daily"]["eligible"]), (5,5))
        self.assertEqual(r["daily"]["estimated_net_amount"],10)
        w = r["five_day"]
        self.assertEqual((w["compared"],w["eligible"],w["positive_days"],w["negative_days"]),(4,5,5,0))
        self.assertEqual(w["estimated_net_amount"],15)
        self.assertEqual(w["reference_net_amount"],15)
        self.assertEqual(sum(x["estimated_net_amount"] for x in w["series"]),15)
        self.assertEqual(w["indices"][0]["estimated_net_amount"],15)
        from broad_etf_evidence import broad_evidence
        packet = {"previous_date":dates[-2],"as_of":dates[-1],"broad_market":r}
        self.assertEqual(broad_evidence(packet)["five_day"]["reference_net_amount"],15)
        self.assertEqual(broad_evidence(dict(packet,as_of="2026-12-12")),{})
        w["series"][0]["estimated_net_amount"] += 5
        self.assertNotIn("five_day",broad_evidence(packet))
        del sample[dates[2]][codes[0]]
        self.assertNotIn("five_day",moves.broad_market(catalog,dates,sample))
        self.assertNotIn("five_day",moves.broad_market(catalog,["2026-12-03",*dates[1:]],sample))
        del sample[dates[-1]][codes[1]]
        self.assertNotIn("reference_products",moves.broad_market(catalog,dates,sample)["daily"])

    def test_saturday_supplement_respects_latest_trading_day(self):
        from datetime import datetime
        now = datetime.fromisoformat("2026-12-12T12:37:23")
        dates = ["2026-12-10","2026-12-11"]
        packet = {"as_of":dates[-1],"previous_date":dates[0],"coverage":{"ratio":.998},
                  "broad_market":{"daily":{"compared":140}}}
        self.assertTrue(moves.weekend_complete(now,dates,packet))
        self.assertFalse(moves.weekend_complete(now.replace(hour=8),dates,packet))
        self.assertFalse(moves.weekend_complete(now,dates,dict(packet,as_of=dates[0])))
        self.assertFalse(moves.weekend_complete(now,dates,dict(packet,coverage={"ratio":.8})))

    def test_reported_quarter_precision_and_nulls(self):
        self.assertEqual(quarter.shares("9,268.71"),926_871_000_000)
        self.assertIsNone(quarter.shares("--"))
        q={"period_start":"2026-07-01","as_of":"2026-09-30","items":{"000001":[0,None]}}
        series=moves.quarter_series("000001.OF",q)[0]
        self.assertEqual(series["inflow"],0)
        self.assertEqual(series["precision_shares"],1_000_000)
        self.assertIsNone(series["outflow"])
        self.assertIsNone(series["net"])

    def test_legacy_cache_and_public_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            path=folder/"etf_share_size-2026-11-30"
            r={"ts_code":"510300.SH","trade_date":"20261130","total_share":100,"nav":4}
            moves.publish(path/"0000000.json",{"rows":[r]})
            moves.publish(path/"complete.json",{"rows":1})
            self.assertIn("510300.SH",moves.balances(folder,"2026-11-30",folder/"private"))
            file=folder/"public"/"f.json"
            moves.publish_public(file,{"schema_version":1})
            self.assertEqual(file.stat().st_mode & 0o777,0o644)
            file.chmod(0o600)
            moves.publish_public(file,{"schema_version":1})
            self.assertEqual(file.stat().st_mode & 0o777,0o644)


if __name__ == '__main__':
    unittest.main()
