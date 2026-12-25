import json
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'deploy/tencent-preview')]

from asset_research import ResearchStore
import cycle_history
from market_directory import build, long_names
from relay_quotes import publish


class SearchTests(unittest.TestCase):
    def test_name_from_same_code_only(self):
        names = {"600519.SH":["600519.SH", "XD贵州茅"], "600132.SH":["600132.SH","XD重庆啤"]}
        long_names(names, {"600519.SH":"贵州茅台", "600132.SH":"别的公司"})
        self.assertEqual(names["600519.SH"][1], "XD贵州茅台")
        self.assertEqual(names["600132.SH"][1], "XD重庆啤")

    def test_public_fields_and_labels(self):
        rows = [{"kind":"index","name":c,"code":c} for c in ("399986.SZ","000510.SH")]
        rows += [dict(kind="sector", name="中证银行",code="399986.SZ",taxonomy="交易所指数板块")]
        rows += [dict(kind="sector",name="同花顺金仓30全收益",code="700051R.TI",taxonomy="同花顺板块")]
        listed = {"token":"secret", "funds":[dict(code="513050.SH", name="基金",index_code="000510.SH",
                                               index_name="中证A500",token="secret")]}
        otc = {"funds":[dict(name="错别",code="../"),dict(name="甲",code="000001.OF"),dict(name="乙",code="000001.OF"),
                        dict(name="联接",code="006327.OF")]}
        packet = build({"items":rows},listed,otc)
        self.assertEqual(packet["index"],[["399986.SZ","中证银行"],["000510.SH","中证A500"]])
        self.assertEqual(packet["sector"][1][0],"700051R.TI")
        self.assertNotIn("secret", json.dumps(packet))
        self.assertEqual(packet["otc"],[["006327.OF","联接"]])

    def test_new_index_bar_does_not_use_future_days(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            store = ResearchStore(state, state/"public", state/"runtime")
            publish(store.out/"equities/search.json", {"index":[["000016.SH","上证50"]]})
            location = store.private/"cycles"
            location.mkdir()
            with closing(sqlite3.connect(location/"cycles.sqlite3")) as db, db:
                db.executescript(cycle_history.SCHEMA)
                bars = [["2026-11-17",2400,1.1],["2026-11-18",2600,8.33],["2026-11-19",2900,9.0]]
                db.execute("INSERT INTO parts VALUES (?,?,?,?)", ("000016.SH","index_daily",1,cycle_history.pack(bars)))
            now = datetime.fromisoformat("2026-11-19T11:30:30+08:00")
            for options in (dict(),dict(read_only=True),dict(quote_only=True)):
                d = store.instrument("index","000016.SH",now,**options)
                self.assertEqual((d["price"],d["change_pct"],d["name"]),(2600,8.33,"上证50"))
            self.assertIsNone(store.instrument("index","000017.SH",now))
