from datetime import date,datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
from research_assistant import parse_request,chat
from research_assistant_skills import Published
import research_stock_minutes as minutes
import research_series as series
import research_windows as windows

NOW=shanghai_now(datetime(2026,12,31,18))
CODE="600519.SH"
CTX={"page":"asset","subjects":[{"type":"stock","code":CODE}]}
QUERY="600519.SH 在 2026-12-31 的 09:31，股价和前5个交易日的相同时刻相比如何？"


class MinuteHistory(unittest.TestCase):
    def setUp(self):
        root=TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store=Published(NOW,Path(root.name),Path(root.name)/"www")
        self.store.cache[(self.store.out/"equities","catalog.json")]={"CN":[[CODE,"贵州茅台"],["000001.SZ","平安银行"]]}
        self.days=windows.trailing(date(2026,12,31),6).dates
        self.data={d:dict(previous_close=10,opening=None if i==1 else 9+i,
                          prices=[10+i+k/100 for k in range(240)])
                   for i,d in enumerate(self.days)}
        for method,hook in (("books",lambda root,now:self.data),
                            ("read",lambda root,c,d,index:self.data.get(d) if c==CODE else None)):
            mock=patch.object(minutes.archive,method,side_effect=hook)
            self.addCleanup(mock.stop)
            mock.start()

    def ask(self,question,old=(),context=CTX):
        history=[]
        for prev in old:
            history.extend([dict(role="user",text=prev),dict(role="assistant",text="已核实")])
        packet=parse_request(json.dumps(dict(question=question,history=history,page_context=context)))
        def never(*args,**kwargs):
            self.fail("Exact readings are served locally")
        never.native_tools=never.public_search=True
        events=[]
        chat(packet,None,lambda k,**kw:events.append((k,kw)),now=self.store.now,model=never,snapshots=lambda now:self.store)
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]

    def test_close_observation_disclosure_only_when_queried(self):
        self.data["2026-12-31"]["close_source"]=minutes.archive.OBSERVED
        self.assertNotIn("当日留存",self.ask(QUERY)["answer"])
        self.assertIn("12-31 的 15:00 采用当日留存",self.ask(QUERY.replace("09:31","15:00"))["answer"])

    def test_selected_minute_has_an_independent_baseline(self):
        item=self.ask(QUERY)
        self.assertIn("15.00 元",item["answer"])
        self.assertIn("均值为 12.00 元",item["answer"])
        self.assertIn("+25.00%",item["answer"])
        self.assertIn("未复权",item["answer"])
        self.assertTrue(item["sources"][0]["href"].endswith(CODE+"#minute-2026-12-31-0931"))
        chart=item["progress"]["visuals"]["charts"][0]
        self.assertEqual(chart["prior_mean"],12)
        self.assertEqual(chart["mean"],12.5)
        self.assertEqual(chart["points"][-1],["2026-12-31",15])
        self.assertNotIn("visuals",self.ask("只要文字，"+QUERY)["progress"])

    def test_missing_days_omitted_and_gaps_visible(self):
        del self.data[self.days[2]]
        self.assertIn("前 5 个交易日同一时刻有 4 日可核实",self.ask(QUERY)["answer"])
        card=self.ask(QUERY)["progress"]["visuals"]["charts"][0]
        self.assertEqual(card["points"][2],[self.days[2],None])
        self.assertEqual((card["expected"],card["observed"]),(6,5))
        self.assertIn("4 日可核实",self.ask(QUERY.replace("09:31","09:32"))["answer"])

    def test_changing_time_and_metric(self):
        a=self.ask("那下午2点呢？",[QUERY])
        self.assertIn("14:00",a["answer"])
        self.assertIn("16.79 元",a["answer"])
        a=self.ask("那上午10点半涨跌幅呢",[QUERY,"那下午2点呢？"])
        self.assertIn("+55.90%",a["answer"])
        self.assertIn("个百分点",a["answer"])
        self.assertTrue(a["progress"]["visuals"]["charts"][0]["bars"])
        a=self.ask("这只股票近五天上午10点的股价")
        self.assertEqual(a["sources"][0]["count"],5)

    def test_only_exact_market_slots(self):
        for hhmm,v in (("0930",14),("0931",15),("1130",16.19),("1301",16.20),("1500",17.39)):
            s=series.open_series(self.store,{"kind":"stock","metric":"stock_price_"+hhmm,
                                             "subject":"贵州茅台","window":6},CTX)
            self.assertAlmostEqual(s.data[self.days[-1]],v)
            self.assertEqual(len(s.data),5 if hhmm=="0930" else 6)
        self.assertIn("没有独立",self.ask("600519 12:30股价")["answer"])
        for metric,kind,window in (("stock_price_1300","stock",5),("stock_price_1030","market",5),
                                   ("stock_change_1131","stock",5),("stock_price_1000","stock",61)):
            with self.assertRaises(ValueError):
                series.open_series(self.store,dict(kind=kind,subject=CODE,metric=metric,window=window),CTX)

    def test_current_day_and_market_closures(self):
        self.store.now=shanghai_now(datetime(2026,12,31,11))
        self.assertIn("还未归档",self.ask("贵州茅台今天9:31股价")["answer"])
        self.store.now=shanghai_now(datetime(2027,1,1,15))
        self.assertIn("没有可核对",self.ask("贵州茅台今天9:31股价")["answer"])
        self.assertIn("2026-12-31",self.ask("贵州茅台12月31日9:31股价")["answer"])
        self.assertIn("暂无已核验",self.ask("平安银行12月31日09:31股价")["answer"])

    def test_no_cross_asset_or_complex_intent_capture(self):
        for q in ("帮我看下目前的两市成交额相对往日此刻是增加了还是降低了","贵州茅台10:30成交额跟往日相比",
                  "贵州茅台与平安银行10:30的股价","600519当日9:31和14:00股价涨幅","贵州茅台14:30股票价格为什么上涨",
                  "10:30股价","贵州茅台11:00股价与资金的关系","贵州茅台和000001.SZ 10:30股价",
                  "贵州茅台11:30的股价和涨幅","帮我比较贵州茅台在12月30日和12月31日的10:20股价"):
            self.assertIsNone(minutes.spec(self.store,q,{},[]),q)
        self.assertIsNone(minutes.spec(self.store,"那14点呢",CTX,[dict(role="user",text="两市成交额如何")]))
