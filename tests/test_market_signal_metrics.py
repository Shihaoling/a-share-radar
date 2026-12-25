from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))

from market_fundamentals import METHOD, history_sessions
from market_signal_metrics import metric_signals


class TestMarketSignals(unittest.TestCase):
    through = date(2026, 12, 9)

    def test_turnover_amount_baseline_uses_twenty_verified_sums_independent_of_volume(self):
        rows=[dict(date=day,trading_volume=100,sh_volume=70,sz_volume=30,volume_basis="same",
                   trading_amount=200,sh_amount=120,sz_amount=80,amount_basis="same")
              for day in history_sessions(self.through)[-21:]]
        rows[-1].update(trading_amount=300,sh_amount=220)
        def latest():
            return metric_signals({"history":rows},{},self.through)[0]
        self.assertEqual(latest()["amount_comparison"]["vs_median_pct"],50)
        rows[-10]["trading_amount"]=1000
        self.assertNotIn("amount_comparison",latest())
        self.assertIn("volume_comparison",latest())
        rows[-10].update(trading_amount=200,trading_volume=None)
        self.assertEqual(latest()["amount_comparison"]["vs_median_pct"],50)
        self.assertNotIn("volume_comparison",latest())
        rows[-1]["sh_amount"]=None
        self.assertNotIn("amount",latest())

    def test_partial_exchange_margin_is_not_a_three_market_observation(self):
        rows=[dict(date="2026-12-08",financing_balance=100,market_cap=1000,exchanges=["SSE","SZSE","BSE"]),
              dict(date="2026-12-09",financing_balance=12,market_cap=1000,exchanges=["SSE"])]
        item,=metric_signals({"history":rows},{},self.through)
        self.assertEqual((item["date"],item["balance"],item["ratio_pct"]),("2026-12-08",100,10))
        self.assertEqual(metric_signals({"history":rows[-1:]},{},self.through),[])

    def test_turnover_requires_both_exchanges_and_the_same_basis_for_change(self):
        basis = "交易所汇总"
        rows = [
            {"date": "2026-12-08", "trading_volume": 1000, "sh_volume": 400, "sz_volume": 600, "volume_basis": basis},
            {"date": "2026-12-09", "trading_volume": 1200, "sh_volume": 400, "sz_volume": 800, "volume_basis": basis},
            {"date": "2026-12-10", "trading_volume": 2400, "sh_volume": 1500, "sz_volume": 900, "volume_basis": basis},
        ]
        item, = metric_signals({"history": rows}, {}, self.through)
        self.assertEqual((item["date"], item["comparison_date"], item["change_pct"]), ("2026-12-09", "2026-12-08", 20))
        rows[1]["volume_basis"] = "逐股汇总，含盘后固定成交，不含大宗"
        item, = metric_signals({"history": rows}, {}, self.through)
        self.assertEqual(item["date"], "2026-12-09")
        self.assertNotIn("change_pct", item)
        rows[1]["sz_volume"] = None
        item, = metric_signals({"history": rows}, {}, self.through)
        self.assertEqual(item["date"], "2026-12-08")

    def test_financing_comparison_and_ratio_retain_their_own_dates(self):
        exchanges = ["SSE", "SZSE", "BSE"]
        rows = [{"date": "2026-12-08", "financing_balance": 2e12,
                 "market_cap": 100e12, "exchanges": exchanges},
                {"date": "2026-12-09", "financing_balance": 2.1e12, "exchanges": exchanges}]
        item, = metric_signals({"history": rows}, {}, self.through)
        self.assertEqual((item["date"], item["ratio_date"], item["ratio_pct"]), ("2026-12-09", "2026-12-08", 2))
        self.assertEqual(item["change_yuan"], 1e11)
        self.assertIn("12月8日融资余额占", item["text"])
        rows[1]["market_cap"] = 84e12
        item, = metric_signals({"history": rows}, {}, self.through)
        self.assertEqual((item["ratio_date"], item["ratio_pct"]), ("2026-12-09", 2.5))

    def test_financing_ratio_compares_each_factor_and_uses_true_sessions(self):
        days=history_sessions(self.through)[-21:]
        def row(d, balance, cap):
            return dict(date=d,exchanges=["SSE","SZSE","BSE"],stock_count=5500,
                        stock_counts={"SH":2350,"SZ":2850,"BJ":300},float_market_cap=cap,
                        financing_balance=balance,market_cap=120e12)
        rows=[row(d,2e12,100e12) for d in days]
        rows[-2]=row(days[-2],1.8e12,78e12)
        rows[-1]=row(days[-1],1.9e12,90e12)
        def results():
            return metric_signals({"history":rows,"methodology":METHOD},{},self.through)[0]
        windows=results()["windows"]
        self.assertEqual(set(windows),{"1","5","10","20"})
        self.assertEqual(windows["5"]["start"],days[-6])
        self.assertEqual(windows["5"]["through"],days[-1])
        self.assertEqual((windows["5"]["balance_pct"],windows["5"]["cap_pct"]),(-5,-10))
        self.assertAlmostEqual(windows["5"]["change_pp"],1.9/90*100-2,places=5)
        self.assertIn("降幅更大",windows["5"]["explanation"])
        self.assertIn("反而下降",windows["1"]["explanation"])
        self.assertIn("个百分点",results()["text"])
        rows[-8]["exchanges"]=["SSE","SZSE"]
        self.assertEqual(set(results()["windows"]),{"1","5"})
        del rows[-3]
        self.assertEqual(set(results()["windows"]),{"1"})
        rows[-1]["stock_counts"]["BJ"]=1
        self.assertNotIn("windows",results())

    def test_financing_comparison_skips_different_method_and_unpaired_date(self):
        rows=[dict(date=d,exchanges=["SSE","SZSE","BSE"],stock_count=5500,
                   stock_counts={"SH":2350,"SZ":2850,"BJ":300},float_market_cap=90e12,financing_balance=1.9e12)
              for d in history_sessions(self.through)[-6:]]
        bad={**METHOD,"float_market_cap":"other"}
        item=metric_signals({"history":rows,"methodology":bad},{},self.through)[0]
        self.assertNotIn("windows",item)
        rows[-1]["float_market_cap"]=None
        item=metric_signals({"history":rows,"methodology":METHOD},{},self.through)[0]
        self.assertNotIn("windows",item)
        self.assertEqual(item["float_date"],rows[-2]["date"])

    def test_valuation_percentile_requires_broad_coverage_and_consistent_methodology(self):
        sessions = history_sessions(self.through)
        rows = []
        for index, day in enumerate(sessions):
            rows.append({"date": day, "pe_ttm": 9 + (index % 2) * 8, "pe_count": 3500,
                         "stock_count": 5000, "stock_counts": {"SH": 2050, "SZ": 2700, "BJ": 250}})
        rows[-1]["pe_ttm"] = 14
        fundamentals = {"history": rows, "methodology": {"pe_ttm": METHOD["pe_ttm"]}}
        item, = metric_signals(fundamentals, {}, self.through)
        self.assertEqual(item["pe_ttm"], 14)
        self.assertEqual(item["history"]["valid_days"], len(sessions))
        self.assertAlmostEqual(item["history"]["percentile"], 50, delta=.2)
        self.assertIn("3,500/5,000", item["text"])
        item, = metric_signals({**fundamentals, "history": rows[-100:]}, {}, self.through)
        self.assertIsNone(item["history"])
        item, = metric_signals({**fundamentals, "methodology": {}}, {}, self.through)
        self.assertIsNone(item["history"])
        rows[-1]["stock_counts"]["BJ"] = 0
        item, = metric_signals(fundamentals, {}, self.through)
        self.assertIsNone(item["history"])

    def test_share_yield_and_ten_year_rate_use_a_common_date_only(self):
        rows = [{"date": "2026-12-08", "dividend_yield": 2.35}, {"date": "2026-12-09", "dividend_yield": 2.50}]
        bonds = {"source": "chinabond", "tenors": ["10年", "30年"], "years": {"2026": [
            {"date": "2026-12-08", "rates": [1.90, 2.22]}, {"date": "2026-12-10", "rates": [1.95, 2.30]},
        ]}}
        item, = metric_signals({"history": rows}, bonds, self.through)
        self.assertEqual((item["date"], item["spread_pp"]), ("2026-12-08", 0.45))
        item, = metric_signals({"history": rows[1:]}, bonds, self.through)
        self.assertNotIn("spread_pp", item)
        self.assertIn("12月9日全A股息率", item["text"])
        self.assertIn("12月8日中债10年期国债收益率", item["text"])


if __name__ == "__main__":
    unittest.main()
