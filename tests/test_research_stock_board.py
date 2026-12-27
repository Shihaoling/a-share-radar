"""The stock screen supplies identifiers, never financial facts or links."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"))
from unittest.mock import Mock

import research_stock_board as board
from research_assistant_skills import Published
from research_assistant import chat, parse_request, instrument_fact
from research_metric_catalog import parse_page


class StockBoardTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now=datetime.fromisoformat("2026-12-21T13:45:00+08:00")
        self.root=Path(tmp.name)
        self.store=Published(self.now,self.root,self.root)
        self.stub=Mock(side_effect=AssertionError("unexpected external request"))
        self.market=self.root/"quote-output/equities"
        self.market.mkdir(parents=True)
        def put(file,value):
            (self.market/file).write_text(json.dumps(value))
        put("catalog.json",{"HK":[["00700.HK","腾讯控股"],["09988.HK","阿里巴巴-W"],
                                     ["01810.HK","小米集团"],["03690.HK","美团-W"]],
                             "CN":[["600519.SH","贵州茅台"]]})
        self.t="2026-12-21T13:44:52+08:00"
        self.feed={"schema":1,"day":"2026-12-21","fields":["price","change_pct","quote_timestamp","amount","pe","annual_yield"],
              "items":{"00700.HK":[500,1.2,self.t,1.3e9,16.27,2.48],
                       "09988.HK":[121.1,-1.24,self.t,2.34e9,11.89,None],
                       "01810.HK":[29,None,self.t,None,None,None],
                       "03690.HK":[60,99,"2026-12-21T13:50:00+08:00",1e11,9,1]}}
        put("hk.json",self.feed)
        put("cn.json",{**self.feed,"items":{"600519.SH":[1150,0,self.t,3e9]}})
        self.context={"page":"stocks","section":"internet","day":"2026-12-21",
                      "subjects":[dict(type="stock",code=c,name="bad",price=9999) for c in (
                          "00700.HK","09988.HK","01810.HK","03690.HK","600519.SH","00700.HK","../x","00127.HK")]}

    def ask(self,question="请概括当前页面。"):
        packet=parse_request(json.dumps({"question":question,"page_context":self.context}))
        events=[]
        chat(packet,"test",lambda kind,**values:events.append((kind,values)),now=self.now,
             model=self.stub,snapshots=lambda _:self.store)
        self.assertEqual(events[-1][0],"answer")
        self.stub.assert_not_called()
        return events[-1][1]

    def test_board_currency_is_per_counter_not_per_exchange(self):
        catalog=self.market/"catalog.json"
        data=json.loads(catalog.read_text())
        data["HK"][0].append("CNY")
        data["HK"][1].append("USD")
        catalog.write_text(json.dumps(data))
        answer=self.ask()["answer"]
        self.assertIn("13.00 亿人民币元",answer)
        self.assertIn("23.40 亿美元",answer)
        self.assertNotIn("亿港元",answer)
        statement=instrument_fact("腾讯最新价格",self.store)
        self.assertIn("500.00人民币元",statement[0])
        self.assertEqual(board.hk_snapshot(self.store,"09988.HK",None)["currency"],"美元")

    def test_visible_only_no_future_and_never_read_browser_values(self):
        current=parse_page(self.context)
        self.assertEqual(len(current["subjects"]),3)
        self.assertEqual(len(current["visible_stocks"]),4)
        self.assertNotIn("bad",json.dumps(current))
        answer=self.ask()
        self.assertIn("1 只上涨，1 只下跌，0 只持平",answer["answer"])
        self.assertIn("2 只暂无",answer["answer"])
        self.assertIn("阿里巴巴-W",answer["answer"])
        self.assertIn("23.40 亿港元",answer["answer"])
        self.assertNotIn("美团",answer["answer"])
        self.assertEqual(answer["sources"][0]["href"],"/#stocks")

    def test_filtered_and_empty_and_incorrect_day(self):
        self.context["section"]="CN"
        self.assertIn("1 只持平",self.ask("当前页涨跌分布如何？")["answer"])
        self.assertIn("30.00 亿元",self.ask("本页成交额最高的是谁？")["answer"])
        self.context["day"]="2026-12-18"
        self.assertNotIn("30.00",self.ask()["answer"])
        self.context["subjects"]=[]
        self.assertFalse(self.ask()["sources"])

    def test_issuer_short_name_and_hkd(self):
        for term in ("腾讯","腾讯控股","00700","HK00700","00700.HK"):
            self.assertEqual(self.store.subjects([term],None),[("stock","00700.HK")])
        source=self.store.instrument(["腾讯"],None,compact=True)
        info=source.facts["instruments"][0]
        self.assertEqual(info["quote"]["price"],500)
        self.assertEqual(info["currency"],"港元")
        self.assertEqual(info["liquidity"]["amount"]["unit"],"港元")
        for query,term in [("腾讯最新价格","500.00港元"),("腾讯市盈率","16.27"),("腾讯股息率","2.4800%")]:
            res=instrument_fact(query,self.store)
            self.assertTrue(res,query)
            self.assertIn(term,res[0])
        self.assertFalse(board.hk_snapshot(self.store,"00700.HK","2026-12-18"))

    def test_hk_stock_quote_aliases_and_receipts(self):
        answer=self.ask("今日港股腾讯的股价、成交额是多少？")["answer"]
        self.assertIn("500.00港元",answer)
        self.assertIn("13.00亿港元",answer)
        self.assertIn("香港时间",answer)
        self.assertIn("500.00港元",self.ask("腾讯股价")["answer"])

    def test_board_and_assistant_resolve_official_prices_only_after_session_end(self):
        day=self.feed["day"]
        self.feed["hkex_close"]={"source":"hkex","day":day,"session_end":day+"T16:10:00+08:00",
                                 "items":{"00700.HK":[499,-1.75,day,1.4e9,None,None]}}
        (self.market/"hk.json").write_text(json.dumps(self.feed))
        self.assertEqual(board.row(self.store,"HK","00700.HK",day)["price"],500)
        self.now=self.store.now=datetime.fromisoformat(day+"T16:45:00+08:00")
        self.assertEqual(board.row(self.store,"HK","00700.HK",day)["price"],499)
        text=self.ask("腾讯今日收盘价是多少")["answer"]
        self.assertIn("499.00港元",text)
        self.assertNotIn("500.00港元",text)
        self.assertIn("港交所收盘",self.ask()["answer"])

    def test_hk_stock_close_during_auction(self):
        self.now=self.store.now=datetime.fromisoformat("2026-12-21T16:06:00+08:00")
        self.feed["items"]["00700.HK"][2]="2026-12-21T16:04:22+08:00"
        (self.market/"hk.json").write_text(json.dumps(self.feed))
        self.store.asset_cache["stock","00700.HK",True]={
            "type":"stock","code":"00700.HK","quote_basis":"close","price":888,
            "quote_at":"2026-12-21","chart":{"daily":{"rows":[{"day":"2026-12-21","raw_close":888}]}}}
        answer=self.ask("腾讯今日收盘价是多少")["answer"]
        self.assertIn("16:04:22",answer)
        self.assertIn("收盘价尚未确认",answer)
        self.assertNotIn("888",answer)
        self.assertNotIn("收盘价格",answer)
        self.now=self.store.now=datetime.fromisoformat("2026-12-21T16:20:00+08:00")
        answer=self.ask("腾讯今日收盘价是多少")["answer"]
        self.assertIn("收盘价格 888.00港元",answer)
        self.assertNotIn("500",answer)
        self.assertIn("暂无可核实",self.ask("腾讯市盈率")["answer"])
