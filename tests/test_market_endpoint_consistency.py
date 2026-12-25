"""Keep the assistant's dated statistics aligned with both overview charts."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from research_assistant import chat, parse_request
from research_assistant_skills import Published


DAY="2026-12-18"
BASE="2026-12-17"


def history(n):
    d=date.fromisoformat(DAY)
    result=[]
    while len(result)<n:
        if d.weekday()<5:
            result.append({"date":d.isoformat(),"pe_ttm":16-len(result)%7,"pb":1.5})
        d-=timedelta(days=1)
    return result[::-1]


class EndpointConsistency(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now=datetime.fromisoformat(DAY+"T15:01:00+08:00")
        self.store=Published(self.now,Path(folder.name),Path(folder.name))
        self.rows=history(7)
        self.provide("market-fundamentals.json",dict(history=self.rows,methodology={}))

    def provide(self,name,value):
        self.store.cache[self.store.out,name]=value

    def pulse(self):
        row=dict(as_of=DAY+"T15:00:00+08:00",settled=True,date=DAY,
                 trading_amount=1.3e12,sh_amount=.5e12,sz_amount=.8e12,
                 trading_volume=800e8,sh_volume=350e8,sz_volume=450e8,
                 advancing=3112,flat=100,declining=1788,advancing_pct=62.24,
                 estimates=dict(stock_count=5500,base_date=BASE,pe_ttm=18.5,pb=1.8))
        self.provide("stock-quotes.json",dict(source="sxdata_relay",trade_date=DAY,market_pulse=row))

    def ask(self,question,**fields):
        context=dict(page="overview",subjects=[dict(type="index",code="000001.SH")],**fields)
        packet=parse_request(json.dumps(dict(question=question,page_context=context)).encode())
        events=[]
        def reject(*args,**kwargs):
            self.fail("a checked chart reading must not trigger a generated answer")
        chat(packet,"",lambda kind,**message:events.append((kind,message)),now=self.now,
             snapshots=lambda _:self.store,model=reject)
        kind,result=events[-1]
        self.assertEqual(kind,"answer")
        self.assertEqual(result["sources"][0]["date"],DAY)
        return result["answer"]

    def chart(self,key):
        return self.ask("图中的均线和分位是多少？",market_metric=key,market_day=DAY,
                        market_from=self.rows[0]["date"],market_average=5)

    def glance(self):
        return self.ask("这个指标的历史分位是多少？",reading=dict(view="glance",key="pe_ttm",day=DAY))

    def test_provisional_close_is_readable_but_not_an_official_reference(self):
        self.pulse()
        self.rows.pop()
        for key,label in (("pe_ttm","18.50倍"),("pb","1.80倍"),("advancing_pct","62.24%"),
                          ("trading_amount","1.3000 万亿元")):
            with self.subTest(key=key):
                text=self.chart(key)
                self.assertIn(label,text)
                self.assertIn("15:00:00",text)
                self.assertIn("暂不计入",text)
                self.assertNotIn("分位为",text)
                self.assertNotIn("日均值为",text)

    def test_same_day_handoff_is_per_indicator(self):
        self.pulse()
        del self.rows[-1]["pb"]
        self.assertIn("暂不计入",self.chart("pb"))
        pe=self.chart("pe_ttm")
        for text in ("16.00倍","5 日均值为 14.00倍","区间分位为 100.0%"):
            self.assertIn(text,pe)
        self.assertNotIn("估算",pe)
        self.rows[-1]["pb"]=1.6
        self.assertIn("5 日均值为 1.52倍",self.chart("pb"))

    def test_historical_snapshot_breaks_mean_but_preserves_other_fields(self):
        self.rows[-2]["_snapshots"]={"pe_ttm":"估算"}
        pe=self.chart("pe_ttm")
        self.assertIn("均线在该日留空",pe)
        self.assertIn("6 个可比交易日",pe)
        self.assertIn("5 日均值为 1.50倍",self.chart("pb"))

    def test_glance_rank_uses_matched_published_signal_and_its_coverage(self):
        self.rows[:]=history(728)
        sample=dict(through=DAY,valid_days=701,total_days=728,percentile=51.6)
        sample["from"]=self.rows[0]["date"]
        signal=dict(id="valuation",pe_ttm=16,date=DAY,history=sample)
        self.provide("market-reading.json",{"signals":[signal]})
        self.assertIn("51.6%",self.glance())
        self.assertIn("701 个可比",self.glance())
        for change in (dict(date=BASE),dict(pe_ttm=17),dict(history=None),dict(id="other")):
            with self.subTest(change=change):
                self.provide("market-reading.json",dict(signals=[{**signal,**change}]))
                self.assertNotIn("分位为",self.glance())
        for change in ({"from":"2020-01-01"},dict(through=BASE),dict(total_days=699,valid_days=691),
                       dict(valid_days=570),dict(valid_days=729),dict(percentile=101),dict(percentile=False)):
            with self.subTest(change=change):
                modified={**signal,"history":{**sample,**change}}
                self.provide("market-reading.json",dict(signals=[modified]))
                self.assertNotIn("分位为",self.glance())
        self.provide("market-reading.json",dict(signals=[signal]))
        self.rows[:]=self.rows[-20:]
        self.assertNotIn("分位为",self.glance())
        self.provide("market-reading.json",{})
        text=self.glance()
        self.assertIn("16.00倍",text)
        self.assertIn("暂无经核实",text)
        self.assertIn("区间分位为",self.chart("pe_ttm"))

    def test_estimate_does_not_inherit_matching_pe_percentile(self):
        self.rows[:]=history(728)[:-1]
        self.pulse()
        signal=dict(id="valuation",pe_ttm=18.5,date=DAY,history={
            "from":self.rows[0]["date"],"through":DAY,"valid_days":701,"total_days":728,"percentile":72.2})
        self.provide("market-reading.json",{"signals":[signal]})
        text=self.glance()
        self.assertIn("18.50倍",text)
        self.assertNotIn("72.2",text)
