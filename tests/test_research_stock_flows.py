"""Published stock money flows do not borrow market data, trading days or units."""
from datetime import datetime, date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from pipeline.calendar import shanghai_now
import research_series as series
import research_stock_flows as tape
import research_calculations as calculations
import research_windows as windows
from research_assistant_skills import Published
from research_assistant import parse_request,chat

NOW=shanghai_now(datetime(2026,12,31,18))
CODE="600519.SH"
CTX={"page":"asset","subjects":[{"type":"stock","code":CODE}]}


class Tape(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.days=list(windows.trailing(date(2026,12,31),10).dates)
        self.store=Published(NOW,self.root,self.root/"site")
        self.folder=self.store.out/"capital-flows"
        self.packet=dict(source="moneyflow",schema_version=1,columns=tape.COLUMNS,currency="CNY",
            sessions=self.days,target_session=self.days[-1],verified=[True]*10,
            items={CODE:[[20000,30000,None]]*5+[[30000,10000,-10000]]*4+[[50000,70000,0]]})
        self.put()
        self.store.cache[(self.store.out/"equities","catalog.json")]={"CN":[[CODE,"贵州茅台"],["000001.SZ","平安银行"]]}
    def put(self):
        self.store.cache[(self.folder,"stock-history-519.json")]=self.packet
    def ask(self,q,old=(),ctx=None):
        history=[]
        for prev in old:
            history.extend([dict(role="user",text=prev),dict(role="assistant",text="已核实")])
        packet=parse_request(json.dumps(dict(question=q,history=history,page_context=ctx or {"page":"overview"})))
        def never(*args,**kwargs):
            self.fail("A precise local read must not require a model call")
        never.native_tools=never.public_search=True
        events=[]
        chat(packet,None,lambda k,**kw:events.append((k,kw)),now=NOW,model=never,snapshots=lambda now:self.store)
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]
    def test_exact_names_same_currency(self):
        for subject in ("贵州茅台","600519","600519.sh","当前标的"):
            record=series.open_series(self.store,dict(kind="stock",subject=subject,metric="stock_large_net",window=5),CTX)
            self.assertEqual((record.target.code,record.unit),(CODE,"万元"))
            self.assertEqual(calculations.summary(record)["net"],6)
            self.assertEqual(record.header()["observed"],5)
        for metric,value in (("stock_large_buy",17),("stock_large_sell",11)):
            record=series.open_series(self.store,dict(kind="stock",subject=CODE,metric=metric,window=5),{})
            self.assertEqual(calculations.summary(record)["sum"],value)
        with self.assertRaises(ValueError):
            series.open_series(self.store,dict(kind="stock",subject=CODE,metric="main",window=5),{})
        with self.assertRaises(ValueError):
            series.open_series(self.store,dict(kind="market",subject=CODE,metric="stock_large_net",window=5),{})
    def test_equal_windows_signed_net_and_optional_chart(self):
        query="帮我看一下 600519.SH 最近5个交易日的大单净额，和前一个等长区间比有什么变化？"
        result=self.ask(query)
        for piece in ("贵州茅台","+6.00 万元","−5.00 万元","增加 11.00 万元","净流入 4 日","净流出 1 日"):
            self.assertIn(piece,result["answer"])
        self.assertEqual(result["sources"][0]["href"],"/asset/?type=stock&code=600519.SH#stock-flow-tape")
        chart=result["progress"]["visuals"]["charts"][0]
        self.assertTrue(chart["bars"])
        self.assertEqual(chart["points"][-1],["2026-12-31",-2])
        self.assertNotIn("visuals",self.ask("只要文字，贵州茅台最近5天主力资金净额是多少")["progress"])
    def test_followup_changes_one_dimension(self):
        q="贵州茅台近十个交易日的主力资金净流入"
        r=self.ask("换成主动净额",[q])
        card=r["progress"]["visuals"]["charts"][0]
        self.assertEqual((card["expected"],card["observed"],card["points"][-1][1]),(10,5,0))
        r=self.ask("那5日呢",[q,"换成主动净额"])
        self.assertIn("主动净额合计 −4.00 万元",r["answer"])
        self.assertIn("贵州茅台",self.ask("这只股票近5天主力资金净流入是多少",ctx=CTX)["answer"])
    def test_incomplete_period_is_not_compared(self):
        self.packet["verified"][0]=False
        self.packet["items"][CODE][6]=[]
        self.packet["items"][CODE][7]=None
        r=self.ask("贵州茅台近5个交易日的大单净额，和前一个等长区间比有什么变化")
        for piece in ("3 日有值","1 日无成交","4/5 日","暂不计算差额"):
            self.assertIn(piece,r["answer"])
        self.assertEqual(r["progress"]["visuals"]["charts"][0]["points"][1][1],None)
    def test_no_turnover_and_suppressed_active_field(self):
        self.packet["items"][CODE][-1]=[]
        result=self.ask("贵州茅台最新大单净额")
        self.assertIn("无成交",result["answer"])
        self.assertNotIn("visuals",result["progress"])
        self.packet["items"][CODE][-1]=[10000,50000,None]
        self.assertIn("没有单独披露",self.ask("贵州茅台最新主动净额")["answer"])
    def test_day_cutoffs(self):
        self.store.now=shanghai_now(datetime(2026,12,31,10))
        self.assertNotIn("2026-12-31",tape.read(self.store,CODE))
        self.assertIn("还未发布",self.ask("贵州茅台今日大单净额")["answer"])
        self.store.now=shanghai_now(datetime(2027,1,1,18))
        self.assertIn("没有可核对",self.ask("贵州茅台今日大单净额")["answer"])
        self.assertIn("2026-12-31",self.ask("贵州茅台最新大单净额")["answer"])
    def test_incompatible_inputs_and_dates(self):
        for patch in (dict(currency="HKD"),dict(source="quote"),dict(sessions=[self.days[1]]+self.days[1:]),
                      dict(verified=[True]*9+[1]),dict(target_session=self.days[-2]),dict(columns=["abc"]),
                      dict(items={CODE:[[1,1,False]]*10}),dict(items={CODE:[[-1,1,3]]*10})):
            self.store.cache[(self.folder,"stock-history-519.json")]={**self.packet,**patch}
            with self.assertRaises(ValueError):
                tape.read(self.store,CODE)
        for code in ("12345.HK","../../"+CODE,None):
            with self.assertRaises(ValueError):
                tape.read(self.store,code)
    def test_delegate_multi_subject_and_analytics(self):
        for query in ("贵州茅台和平安银行近5日主力资金净流入","两市主力资金最近五天","贵州茅台的主动净额与股价相关性",
                      "贵州茅台最近5天和20天的主动净额","换成格力电器的主动净额","贵州茅台的超大单净额",
                      "贵州茅台的大单买入额和大单卖出额","板块资金流向","两市成交额相对往日此刻是增加了还是降低了"):
            self.assertIsNone(tape.request(self.store,query,CTX,[{"role":"user","text":"贵州茅台今日主力资金"}]),query)
        self.assertIsNone(tape.request(self.store,"那5日呢",{},[{"role":"user","text":"贵州茅台大单净额"},{"role":"user","text":"最新研报"}]))
    def test_route_to_stock_tape(self):
        for q in ("打开贵州茅台的资金走势","带我看看600519.SH的资金流向","请定位贵州茅台的主动净额"):
            plan=self.ask(q)["progress"]["guide"]
            self.assertTrue(plan["auto"])
            self.assertEqual(plan["targets"][0]["spot"],"capital")
            self.assertTrue(plan["targets"][0]["href"].endswith(CODE))
