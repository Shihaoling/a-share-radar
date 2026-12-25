"""History cache contracts: completed sessions, published-code filtering and resumability."""
from datetime import datetime
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "deploy/tencent-preview")]
import fund_history

NOW = datetime.fromisoformat("2026-11-25T16:00:00+08:00")
CODE = "588170.SH"


class FakeClient:
    def __init__(self, calls, rows):
        self.calls = calls
        self.rows = rows

    def request(self, api, params):
        self.calls.append((api, params))
        return self.rows(params["trade_date"])


class FundHistoryTests(unittest.TestCase):
    def test_target_days_use_completed_sessions_oldest_first(self):
        days = fund_history.target_days(NOW, 4)
        self.assertEqual(days, ["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25"])
        morning = fund_history.target_days(datetime.fromisoformat("2026-11-25T10:00:00+08:00"), 2)
        self.assertEqual(morning, ["2026-11-23", "2026-11-24"])

    def test_clean_day_keeps_only_published_codes_on_the_matching_date(self):
        rows = [
            {"ts_code": CODE, "trade_date": "20261125", "close": 0.616},
            {"ts_code": "512800.SH", "trade_date": "20261125", "close": 1.234},
            {"ts_code": CODE, "trade_date": "20261124", "close": 0.6},
            {"ts_code": CODE, "trade_date": "20261125", "close": 0},
            {"ts_code": "999999.SZ", "trade_date": "20261125", "close": 9.9},
        ]
        self.assertEqual(fund_history.clean_day(rows, "2026-11-25", {CODE}), {CODE: 0.616})

    def test_collect_fetches_missing_days_and_publishes(self):
        with TemporaryOutput() as output:
            calls = []
            rows = lambda day: [{"ts_code": CODE, "trade_date": day.replace("-", ""), "close": 0.6}]
            with patch.dict("os.environ", {"PRIMARY_DATA_TOKEN": "ab" * 28}):
                status = fund_history.collect(NOW, snapshot={"funds": [{"code": CODE}]},
                    client_factory=lambda _: FakeClient(calls, rows),
                    max_requests=40, output=output)
            self.assertEqual(status, "success")
            self.assertEqual(len(calls), 40)
            payload = json.loads(output.read_text())
            self.assertEqual(payload["status"], "success")
            self.assertEqual(len(payload["days"]), 40)
            self.assertEqual(payload["days"][-1], {"date": "2026-11-25", "close": {CODE: 0.6}})

    def test_collect_reuses_complete_cache_without_network(self):
        with TemporaryOutput() as output:
            cached = fund_history.build_payload(
                [{"date": day, "close": {CODE: 0.6}} for day in fund_history.target_days(NOW)],
                NOW.isoformat(timespec="seconds"), "success")
            fund_history.publish(output, cached)
            calls = []
            with patch.dict("os.environ", {"PRIMARY_DATA_TOKEN": "ab" * 28}):
                status = fund_history.collect(NOW, snapshot={"funds": [{"code": CODE}]},
                    client_factory=lambda _: FakeClient(calls, lambda day: []),
                    max_requests=40, output=output)
            self.assertEqual(status, "success")
            self.assertEqual(calls, [])

    def test_expanded_catalog_backfills_legacy_day_once_even_with_suspension(self):
        day = "2026-11-25"
        old, new, suspended = CODE, "512800.SH", "159201.SZ"
        with TemporaryOutput() as output:
            cached = fund_history.build_payload([{"date": day, "close": {old: 0.6}}], NOW.isoformat(), "partial")
            fund_history.publish(output, cached)
            calls = []
            def rows(stamp):
                return [{"ts_code": new, "trade_date": stamp, "close": 1.23}]
            snapshot = {"funds": [{"code": code, "list_date": day} for code in (old, new, suspended)]}
            with patch.dict("os.environ", {"PRIMARY_DATA_TOKEN": "ab" * 28}):
                for _ in range(2):
                    fund_history.collect(NOW, snapshot=snapshot, client_factory=lambda _: FakeClient(calls, rows),
                                         max_requests=1, output=output)
            self.assertEqual(len(calls), 1)
            self.assertEqual(json.loads(output.read_text())["days"][0]["close"], {old: 0.6, new: 1.23})

    def test_new_unlisted_name_does_not_invalidate_known_history(self):
        with TemporaryOutput() as output:
            calls = []
            def rows(stamp):
                return [{"ts_code": CODE, "trade_date":stamp,"close":1.23}]
            snapshot = {"funds":[{"code":CODE, "list_date":"2026-11-25"}]}
            with patch.dict("os.environ", {"PRIMARY_DATA_TOKEN":"ab" * 28}):
                for i in range(2):
                    fund_history.collect(NOW, snapshot=snapshot, client_factory=lambda _:FakeClient(calls,rows),
                                         max_requests=1, output=output)
                    snapshot["funds"].append({"code":"588123.SH","list_date":None,"price_date":None})
            self.assertEqual(len(calls),1)
            self.assertEqual(json.loads(output.read_text())["days"][0]["close"],{CODE:1.23})

    def test_directory_closes_are_visible_before_full_archive_without_reclassifying_ticks(self):
        import cycle_history
        day=NOW.date().isoformat()
        def item(code,**kwargs):
            row=dict(code=code,price_kind="daily_close",price_date=day,price=.99,
                     data_sources={"price":fund_history.DOCS["fund_daily"]})
            row.update(kwargs)
            return row
        sample=dict(generated_at=NOW.isoformat(),provider="stock_api",funds=[
            item(CODE),item("513050.SH",list_date="2026-11-26"),
            item("159920.SZ",price_date="2026-11-24"),item("510300.SH",price_kind="trade"),
            item("510500.SH",data_sources={"price":fund_history.DOCS["etf_share_size"]}),
            item("001111.OF"),item("510050.SH",price=float("nan"))])
        with TemporaryOutput() as file:
            base=file.parent/"session"
            output=base/"request-usage/public-fund-history.json"
            add=fund_history.merge_published_closes
            for time in (NOW.replace(hour=11),NOW.replace(hour=15,minute=29),NOW.replace(day=26)):
                self.assertEqual(add(sample,time,output=output),0)
            self.assertFalse(output.exists())
            self.assertEqual(add(sample,NOW,output=output),1)
            published=json.loads(output.read_bytes())
            self.assertEqual(published["status"],"partial")
            self.assertEqual(published["days"],[dict(date=day,close={CODE:.99})])
            self.assertNotIn(day,published.get("catalog_scopes",{}))
            self.assertEqual(add(sample,NOW,output=output),0)
            def read():
                return cycle_history.packet("fund",CODE,state=base)
            self.assertEqual(read()["rows"],[[day,.99]])
            # The regular refresh still verifies the incomplete publication
            # and invalidates the reader's file cache.
            sample["funds"]=[item(CODE,list_date=day)]
            calls=[]
            with patch.dict("os.environ",{"PRIMARY_DATA_TOKEN":"cd"*28}):
                status=fund_history.collect(NOW.replace(hour=18),snapshot=sample,
                    client_factory=lambda _:FakeClient(calls,lambda d:[
                        {"ts_code":CODE,"trade_date":d,"close":1.01}]),output=output)
            self.assertEqual((len(calls),status),(1,"success"))
            self.assertEqual(read()["rows"],[[day,1.01]])
            self.assertEqual(add(sample,NOW,output=output),0)

    def test_directory_does_not_replace_a_confirmed_same_day_price_or_newer_files(self):
        with TemporaryOutput() as output:
            day=NOW.date().isoformat()
            payload=fund_history.build_payload([dict(date=day,close={CODE:1.52})],NOW.isoformat(),"success")
            fund_history.publish(output,payload)
            sample=dict(provider="stock_api",generated_at=NOW.isoformat(),funds=[
                dict(code=CODE,price=1.09,price_date=day,price_kind="daily_close",
                     data_sources={"price":fund_history.DOCS["fund_daily"]})])
            self.assertEqual(fund_history.merge_published_closes(sample,NOW.replace(hour=20),output=output),0)
            self.assertEqual(json.loads(output.read_bytes()),payload)

    def test_collect_waits_for_a_published_snapshot(self):
        with TemporaryOutput() as output:
            status = fund_history.collect(NOW, snapshot={}, output=output)
            self.assertEqual(status, "pending")
            self.assertFalse(output.exists())


class TemporaryOutput:
    def __enter__(self):
        import tempfile
        self._temp = tempfile.TemporaryDirectory()
        self.path = Path(self._temp.name) / "fund-history.json"
        return self.path

    def __exit__(self, *_):
        self._temp.cleanup()


if __name__ == "__main__":
    unittest.main()
