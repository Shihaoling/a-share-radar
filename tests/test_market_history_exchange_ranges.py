import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import market_fundamentals_history as h


class ExchangeRangeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 12, 3, 17, 44, 48, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.days = h.history_window(self.now)
        h.publish(self.root / "margin.json", {d: dict.fromkeys(h.market.EXCHANGES, 7) for d in self.days})

    def tick(self, fetch):
        return h.run(self.root, self.root / "report.json", self.root / "snapshots", self.now,
                     days=self.days, fetch=fetch)

    def test_four_category_requests_with_partial_volume_do_not_block_other_categories(self):
        calls = []
        def fetch(api, query):
            calls.append((api, query))
            section = query["ts_code"]
            volume = None if api == "sz_daily_info" else 1.5
            return [{"trade_date": d.replace("-", ""), "ts_code": section, "vol": volume, "total_mv": 4}
                    for d in self.days]

        for _ in range(4):
            self.tick(fetch)
        for (api, query), expected in zip(calls, (("daily_info", "SH_A"), ("daily_info", "SH_STAR"),
                                                   ("sz_daily_info", "主板A股"), ("sz_daily_info", "创业板A股"))):
            self.assertEqual((api, query["ts_code"]), expected)
            self.assertEqual(query["start_date"], self.days[0].replace("-", ""))
            self.assertEqual(query["end_date"], self.days[-1].replace("-", ""))
        checkpoint = h.read_packet(self.root / "history/checkpoint.json")
        day = self.days[0]
        self.assertEqual(checkpoint["records"]["daily_info-vol"][day], {"SH_A": 150000000, "SH_STAR": 150000000})
        self.assertEqual(checkpoint["records"]["sz_daily_info"][day], {"主板A股": 4, "创业板A股": 4})
        self.assertNotIn(day, checkpoint["records"]["sz_daily_info-vol"])
        self.assertEqual(self.tick(lambda *_: [])["target"]["api"], "daily_basic")

    def test_ignored_filter_keeps_only_verified_fields_and_resumes_in_small_ranges(self):
        first, last = self.days[0], self.days[-1]
        def ignores_filter(api, query):
            self.assertEqual(query["ts_code"], "SH_A")
            return [{"ts_code": "SH_STAR", "trade_date": last.replace("-", ""), "total_mv": 2, "vol": 3},
                    {"ts_code": "SH_A", "trade_date": "19970102", "total_mv": 999, "vol": 999}]
        self.assertEqual(self.tick(ignores_filter)["outcome"], "exchange_filter_unsupported")
        saved = h.read_packet(self.root / "history/checkpoint.json")
        self.assertEqual(saved["range_only"], ["daily_info"])
        self.assertEqual(saved["records"]["daily_info"], {last: {"SH_STAR": 200000000}})
        queries = []
        self.tick(lambda _, q: queries.append(q) or [])
        self.assertEqual(queries, [{"start_date": first.replace("-", ""),
                                    "end_date": self.days[h.BATCH_DAYS - 1].replace("-", "")}])

    def test_anchors_precede_seeded_volume_and_remaining_days(self):
        days = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-31", "2024-02-01", "2024-02-29"]
        records = {k: {} for k in h.RECEIPTS}
        records["daily-volume"][days[2]] = {}
        prior = dict.fromkeys(days, {"financing_balance": 1, "market_cap": 1, "trading_volume": 1})
        order = []
        while task := h.next_task(days, records, prior, {}, self.now):
            api, (day,), section = task
            self.assertEqual(api, "daily_basic")
            order.append(day)
            records["stock-totals"][day] = {"stock_counts": {}}
        self.assertEqual(order, [days[i] for i in (0, 3, 5, 2, 1, 4)])
