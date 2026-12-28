"""Stock and fund distributions must remain distinct from portfolio yields."""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from research_assistant import Published, chat, parse_request
import research_dividends as cash


class DividendResearch(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.state = Path(root.name)
        self.now = datetime.fromisoformat("2026-12-28T17:00:00+08:00")
        self.etf = dict(page="funds",fund_code="510880.SH")
        self.otc = dict(page="otc-funds",fund_code="000001.OF")
        self.asset = dict(page="asset",subjects=[dict(type="stock",code="600036.SH")])
        self.write("quote-output/equities/catalog.json",
                   dict(CN=[["600036.SH","甲银行"],["000001.SZ","乙银行"]],HK=[["03968.HK","甲银行"]]))
        self.write("request-usage/public-funds.json",dict(funds=[dict(code="510880.SH",name="红利ETF")]))
        self.write("request-usage/public-otc-funds.json",dict(funds=[dict(code="000001.OF",name="甲基金A")]))
        self.entry = dict(events=[
            dict(ex="2027-01-04",cash=.3,pay="2027-01-11"),
            dict(ex="2026-12-25",cash=.2,pay="2027-01-05",rate=2,prior=["2026-12-24",10.]),
            dict(ex="2026-02-02",cash=.1,rate=1,prior=["2026-01-30",10.]),
            dict(ex="2025-01-03",cash=.02)],
            currency="CNY",anchor=["2026-12-25",12.],
            trailing=dict(cash=.3,count=2,rate=2.5,start="2025-12-25"))
        for code in ("510880.SH","000001.OF"):
            self.publish("fund",code,self.entry)
        self.publish("stock","600036.SH",self.entry)
        self.publish("stock","03968.HK",{**self.entry,"currency":"HKD"})
        self.publish("stock","000001.SZ",dict(events=[],currency="CNY"))
        self.store = Published(self.now,self.state,self.state/"site")

    def write(self,key,packet):
        path = self.state/key
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(packet))

    def publish(self,kind,code,item,stamp="2026-12-28"):
        self.write(f"quote-output/cash-dividends/{kind}/{code.split('.')[0][-3:]}.json",
                   dict(schema_version=1,kind=kind,as_of=stamp,items={code:item}))

    def ask(self,question,page):
        def blocked(*args,**kwargs):
            self.fail("Simple distribution lookup requested inference")
        blocked.native_tools = blocked.public_search = True
        packet=parse_request(json.dumps(dict(question=question,page_context=page)).encode())
        events=[]
        chat(packet,"",lambda event,**fields:events.append((event,fields)),model=blocked,
             now=self.now,snapshots=lambda now:self.store)
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]

    def test_selected_fund_and_explicit_other_share_use_their_own_records(self):
        result=self.ask("这只基金分红率是多少？",self.etf)
        self.assertIn("2.50%",result["answer"])
        self.assertIn("单次分红率 2.00%",result["answer"])
        self.assertIn("每份0.2元",result["answer"])
        self.assertEqual(result["sources"][0]["href"],"/?code=510880.SH#funds")
        self.assertEqual(result["progress"]["visuals"]["charts"][0]["amounts"],
                         [["2026-12-25",2],["2026-02-02",1]])
        other=self.ask("000001.OF最近一年分红率怎么算",self.etf)
        self.assertIn("单位净值",other["answer"])
        self.assertIn("0.3 ÷ 12",other["answer"])
        self.assertEqual(other["sources"][0]["href"],"/?code=000001.OF#funds-otc")
        self.assertIn("未复权收盘价",self.ask("这只ETF的分红率怎么算",self.etf)["answer"])

    def test_duplicate_names_and_fund_stock_codes_request_one_click_confirmation(self):
        result=self.ask("今年甲银行的分红记录",{"page":"overview"})
        self.assertFalse(result["sources"])
        choices=result["progress"]["visuals"]["choices"]
        self.assertEqual([r["code"]for r in choices],["600036.SH","03968.HK"])
        for option in choices:
            selected=self.ask(option["question"],{"page":"overview"})
            self.assertIn("2026 年 2 笔",selected["answer"])
            self.assertIn("派息日暂缺",selected["answer"])
            self.assertNotIn("2025-01-03",selected["answer"])
            self.assertIn(option["code"],selected["sources"][0]["href"])
        self.assertIn("港元",selected["answer"])
        ambiguous=self.ask("000001分红",{"page":"overview"})
        self.assertEqual(len(ambiguous["progress"]["visuals"]["choices"]),2)
        self.assertIn("港元",self.ask("港股甲银行现金分红",self.asset)["answer"])
        self.assertNotIn("港元",self.ask("A股甲银行现金分红",self.asset)["answer"])

    def test_upcoming_payments_include_past_ex_dates_but_not_paid_cash(self):
        pay=self.ask("这只股票下次什么时候派息",self.asset)["answer"]
        self.assertIn("2027-01-05预计派息",pay)
        self.assertNotIn("2027-01-11",pay)
        ex=self.ask("下次除息日",self.asset)["answer"]
        self.assertIn("2027-01-04",ex)
        self.assertNotIn("分红率",ex)
        self.assertNotIn("0%",self.ask("000001.SZ分红率",self.etf)["answer"])

    def test_unrelated_intents_and_unknown_names_do_not_use_current_symbol(self):
        for q in ("基金持仓股息率","跟踪指数分红","其他标的分红率","买入分红股票吗","近5年分红走势",
                  "这只ETF的分红率和指数股息率对比","2026年11月的分红","分红率预测","../../000001.OF分红"):
            self.assertIsNone(cash.answer(self.store,q,self.etf),q)
        self.assertIsNone(cash.answer(self.store,"派息率",self.asset))

    def test_invalid_shards_and_unsupported_values_are_not_evidence(self):
        for code in ("../600036.SH","600036.SH/..",None):
            self.assertIsNone(cash.record(self.store,"stock",code))
        self.publish("stock","600036.SH",self.entry,stamp="2027-01-01")
        self.assertIsNone(cash.answer(self.store,"现金分红",self.asset))
        for key,value in (("pay","2026-12-23"),("rate",5),("cash",False)):
            rows=list(self.entry["events"])
            rows[1]={**rows[1],key:value}
            self.publish("stock","600036.SH",{**self.entry,"events":rows})
            store=Published(self.now,self.state,self.state/"site")
            self.assertIsNone(cash.answer(store,"现金分红",self.asset))

    def test_only_targeted_current_lookups_add_cash_context(self):
        self.assertNotIn("cash_distributions",self.store.study_snapshot("fund","510880.SH"))
        self.store.distributions_enabled = True
        result=self.store.study_snapshot("fund","510880.SH")["cash_distributions"]
        self.assertEqual(result["upcoming"][0]["ex"],"2027-01-04")
        self.assertEqual(result["recent"][0]["ex"],"2026-12-25")
        self.assertNotIn("cash_distributions",self.store.study_snapshot("fund","510880.SH","2025-01-03"))
