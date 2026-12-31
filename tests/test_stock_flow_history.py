"""Individual flow evidence must add up to the verified daily book."""
from datetime import datetime
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import stock_flow_history as history
import capital_flows
from pipeline.stock_api import _Failure
from relay_quotes import publish
from test_daily_flows import sample_rows, DAY, PREV


def when(hour=21):
    return datetime.fromisoformat(DAY+f"T{hour:02}:13:12+08:00")


def fixture(day=DAY):
    rows = sample_rows()
    for row in rows:
        row.update(trade_date=day.replace("-", ""))
    zero = {k: 0 for k in rows[0] if k.endswith("_amount")}
    rows.append(dict(rows[0], ts_code="605999.SH"))
    rows[-1].update(zero)
    rows.extend(dict(rows[0], ts_code=f"92010{i}.BJ", net_mf_amount=0) for i in range(8))
    return capital_flows.source_packet("moneyflow", rows, day)


class StockOrderHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.today = fixture()
        cls.previous = fixture(PREV)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.output = base/"quote-output"
        self.cache = base/"cache"
        self.overview = self.output/"capital-flows/overview.json"
        self.folder = self.cache/"stock-history"
        self.status = self.folder/"progress.json"
        publish(self.overview, {"target_session":DAY,"history":[
            {"date":p["day"], "a":p["summary"]} for p in (self.previous,self.today)]})
        publish(self.cache/"moneyflow.json",self.today)

    def collect(self, request, **kwargs):
        return history.collect(self.output,self.cache,"fields",clock=when,request=request,**kwargs)

    def test_transfer_only_whole_cross_section(self):
        seen = []
        def fetch(day, *args):
            seen.append(day)
            return self.previous
        self.assertEqual(self.collect(fetch),2)
        self.assertEqual(self.collect(fetch),2)
        self.assertEqual(seen,[PREV])
        rows = json.loads((self.folder/(DAY+".json")).read_text())["items"]
        self.assertEqual(rows["600000.SH"], [2300000,2000000,930000])
        self.assertEqual(rows["605999.SH"], [])
        self.assertEqual(rows["920100.BJ"], [2300000,2000000,None])
        self.assertEqual(history.read_packet(self.status)["verified"][DAY]["total"],4909)

    def test_reject_mixed_or_unbalanced_cached_values(self):
        ref = self.today["summary"]
        items = dict(self.today["items"])
        code = "600000.SH"
        for first in (dict(items[code][0], as_of=PREV), dict(items[code][0], currency="HKD")):
            changed = {**items,code:[first,*items[code][1:]]}
            with self.assertRaises(ValueError):
                history.extract(dict(self.today,items=changed),ref)
        items.pop(code)
        with self.assertRaises(ValueError):
            history.extract(dict(self.today,items=items),ref)
        with self.assertRaises(ValueError):
            history.extract(self.previous,ref)

    def test_market_hours_and_busy_turn_never_fetch(self):
        def fail(*args):
            self.fail("not an idle turn")
        self.assertIsNone(history.collect(self.output,self.cache,"fields",clock=lambda:when(10),request=fail))
        self.assertFalse(self.status.exists())
        self.assertEqual(self.collect(fail,permit=False),1)
        self.assertEqual(history.collect(self.output,self.cache,"fields",clock=lambda:when(16),request=fail),1)

    def test_missing_repaired_file_is_rebuilt_from_snapshot(self):
        self.collect(None,permit=False)
        (self.folder/(DAY+".json")).unlink()
        self.collect(None,permit=False)
        self.assertIn(DAY,history.read_packet(self.status)["verified"])
        self.assertTrue((self.folder/(DAY+".json")).exists())

    def test_cooldown_and_unverified_source_cannot_change_the_book(self):
        before = self.overview.read_bytes()
        def backoff(*args):
            self.assertEqual(history.read_packet(self.cache/"history-slot.json")["day"],PREV)
            raise _Failure("cooldown",2700,deferred=True)
        self.assertEqual(self.collect(backoff),1)
        self.assertFalse((self.cache/"history-slot.json").exists())
        self.assertEqual(history.read_packet(self.status)["retry"][PREV], when().timestamp()+2700)
        self.collect(lambda *a:self.fail("retry hold"))
        self.status.unlink()
        self.assertEqual(self.collect(lambda *a:self.today),1)
        self.assertEqual(history.read_packet(self.status)["jobs"][PREV],"unconfirmed")
        self.assertEqual(self.overview.read_bytes(),before)
        self.assertFalse((self.folder/(PREV+".json")).exists())

    def test_resumable_terminal_page_under_the_shared_gate(self):
        rows = sample_rows()
        for r in rows:
            r["trade_date"] = PREV.replace("-","")
        sequence = []
        def reader(query, stop, fields):
            sequence.append((query["offset"],query["limit"],fields))
            if len(sequence)==1:
                return rows
            if len(sequence)==2:
                raise _Failure("collector_busy",deferred=True)
            return []
        ref = capital_flows.daily_flows.domestic(rows, PREV)
        publish(self.overview, {"target_session":DAY, "history":[{"date":PREV,"a":ref}]})
        with patch.object(history.flow_history,"fetch",reader):
            self.assertEqual(self.collect(history.fetch_day),0)
            self.assertTrue((self.cache/"partial"/(PREV+".json")).is_file())
            self.assertEqual(self.collect(history.fetch_day),1)
            self.assertFalse((self.cache/"partial"/(PREV+".json")).is_file())
        self.assertEqual(sequence,[(0,6000,"fields"),(4900,6000,"fields"),(4900,6000,"fields")])

    def test_dates_reject_future_unknown_and_repeats(self):
        self.assertEqual(history.schedule({"target_session":"2028-01-01"},when()),([],{}))
        self.assertEqual(history.schedule({"target_session":"2026-12-20"},when()),([],{}))
        book = history.read_packet(self.overview)
        book["history"] *= 2
        with self.assertRaises(ValueError):
            history.schedule(book,when())

    def test_sparse_public_shards_have_no_filled_missing_days(self):
        self.collect(lambda *a:self.previous)
        self.assertEqual(history.project(self.output,self.cache,clock=when), 2)
        path = self.output/"capital-flows/stock-history-000.json"
        data = history.read_packet(path)
        self.assertEqual(data["columns"], ["large_buy","large_sell","active_net"])
        self.assertEqual(data["source"],"moneyflow")
        self.assertEqual(len(data["sessions"]),60)
        self.assertEqual(data["sessions"][-2:], [PREV,DAY])
        self.assertTrue(all(c[3:6]=="000" for c in data["items"]))
        self.assertEqual(data["items"]["600000.SH"][-3:],[None,[2300000,2000000,930000],[2300000,2000000,930000]])
        self.assertEqual(data["verified"][-3:],[False,True,True])
        before = path.stat().st_mtime_ns
        self.assertIsNone(history.project(self.output,self.cache,clock=when))
        self.assertEqual(before,path.stat().st_mtime_ns)
        for bad in ("6000.SH", "000000.HK", "../../600001.SH", "600000.SH\n", None):
            with self.assertRaises(ValueError):
                history.shard(bad)

    def test_tampered_observation_cannot_replace_public_shard(self):
        self.collect(None,permit=False)
        with patch.object(history,"publish",wraps=publish) as save:
            damaged = self.folder/(DAY+".json")
            row = history.read_packet(damaged)
            row["items"]["600000.SH"][0] += 1
            publish(damaged,row)
            with self.assertRaisesRegex(ValueError,"integrity"):
                history.project(self.output,self.cache,clock=when)
        self.assertEqual(save.call_count,1)
        self.assertEqual(save.call_args.args[0],self.status)
        self.assertFalse(history.read_packet(self.status)["verified"])
        self.assertFalse((self.output/"capital-flows/stock-history-000.json").exists())

    def test_only_three_numeric_digits_are_public(self):
        rule = next(line.split('"')[1] for line in
                    (Path(history.__file__).parent/"nginx.conf").read_text().splitlines()
                    if "stock-history-" in line)
        import re
        self.assertTrue(re.fullmatch(rule,"/data/capital-flows/stock-history-312.json"))
        for name in ("app","-01","02","1234","../","001.json.gz","progress"):
            self.assertFalse(re.fullmatch(rule,"/data/capital-flows/stock-history-"+name+".json"))
