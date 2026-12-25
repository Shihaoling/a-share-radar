from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
from asset_research import intraday_liquidity


class LiveLiquidityTests(unittest.TestCase):
    def test_unknown_units_and_untrusted_time(self):
        now = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
        quote = {"provider":"stock_api", "quote_date":"2026-12-01", "quote_timestamp":now.isoformat(),
                 "amount":0, "volume":390, "volume_unit":"unknown"}
        self.assertEqual(set(intraday_liquidity(quote,now)), {"amount"})
        self.assertEqual(intraday_liquidity({**quote,"quote_timestamp":"2026-12-01T23:00:00+08:00"},now), {})
        self.assertEqual(intraday_liquidity({**quote,"basis":"estimate"},now), {})

    def test_member_totals_show_observed_coverage_and_unit(self):
        now = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
        samples = [{"quote_at":now.isoformat(),"volume":100,"amount":1030} for _ in range(4)]
        holding = {"roster_complete":True,"total_count":5,"members":samples}
        rows = intraday_liquidity({},now,holding)
        self.assertEqual(rows["amount"]["value"],4120)
        self.assertEqual(rows["volume"]["unit"],"股")
        self.assertIn("4/5",rows["volume"]["label"])
        self.assertEqual(intraday_liquidity({},now,{**holding,"total_count":6}),{})
