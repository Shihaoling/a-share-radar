from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from research_assistant import chat, parse_request
from research_assistant_skills import Published
from research_fast import personal_trade_request
from research_metric_catalog import parse_page
from research_panel_reading import TENORS, request


READ="图中这个指标的数值和口径是什么？"
DAY="2026-12-18"
PREV="2026-12-17"
THREE=["SSE","SZSE","BSE"]


class ReadingTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=datetime(2026,12,20,0,45,tzinfo=ZoneInfo("Asia/Shanghai"))
        self.store=Published(self.now,self.root,self.root)

    def provide(self,name,value):
        path=self.store.out/name
        self.store.cache[(path.parent,path.name)]=value

    def market(self,*rows):
        self.provide("market-fundamentals.json",dict(schema_version=1,as_of=DAY,history=list(rows),
                                                    methodology={"pe_ttm":"按盈利样本计算"}))

    def index(self,code,*rows,liquidity=None):
        self.provide("valuation-history/index/"+code+".json",
                     dict(kind="index",code=code,schema_version=1,metrics=list(rows),liquidity=liquidity or {}))

    def selected(self,view,key,day=DAY,code="000001.SH",question=READ):
        ctx={"page":"overview","reading":{"view":view,"key":key,"day":day,"value":998877},
             "subjects":[{"type":"index","code":code}],
             "market_metric":"market_cap","market_day":"2026-08-01"}
        packet=parse_request(json.dumps({"question":question,"page_context":ctx}).encode())
        self.assertNotIn("market_metric",packet["page_context"])
        self.assertNotIn("998877",json.dumps(packet))
        events=[]
        def reject(*a,**kw):
            self.fail("generated answer during verified lookup")
        chat(packet,"",lambda kind,**payload:events.append((kind,payload)),
             now=self.now,snapshots=lambda _:self.store,model=reject)
        kind,item=events[-1]
        self.assertEqual(kind,"answer")
        self.assertNotIn("998877",item["answer"])
        return item["answer"],item.get("sources") or []

    def test_glance_fields_use_their_own_day_without_falling_back_to_latest(self):
        self.market({"date":PREV,"pe_ttm":15.8},{"date":DAY,"pe_ttm":15.9})
        text,links=self.selected("glance","pe_ttm",PREV,question="这个指标怎么算的？")
        self.assertIn("15.80倍",text)
        self.assertIn("盈利样本",text)
        self.assertNotIn("15.90",text)
        self.assertEqual(links[0]["date"],PREV)
        self.market({"date":DAY,"pe_ttm":15.9},{"date":DAY,"pe_ttm":15.9})
        self.assertFalse(self.selected("glance","pe_ttm")[1])

    def test_chart_rank_ignores_incomplete_volume_and_other_accounting_methods(self):
        self.market(*[dict(date=f"2026-12-{i}",amount_basis="X" if i==12 else "Y",
                           trading_amount=i*1e8,sh_amount=3e8,sz_amount=(i-3-int(i==13))*1e8) for i in range(12,19)])
        text,_=self.selected("glance","trading_amount",question="这里的区间分位怎么算的？")
        self.assertIn("5 个可比",text)
        self.assertIn("100.0%",text)

    def test_margin_change_requires_complete_neighbouring_sessions(self):
        monday={"date":"2026-12-21","financing_balance":1e12+1.4e8,"exchanges":THREE}
        self.now=self.store.now=datetime(2026,12,21,23,30,tzinfo=ZoneInfo("Asia/Shanghai"))
        self.market({"date":PREV,"financing_balance":1e12,"exchanges":THREE},monday)
        self.assertFalse(self.selected("glance","margin_change",monday["date"])[1])
        friday={"date":DAY,"financing_balance":1e12,"exchanges":THREE[:2]}
        self.market(friday,monday)
        self.assertFalse(self.selected("glance","margin_change",monday["date"])[1])
        self.market({**friday,"exchanges":THREE},monday)
        text,_=self.selected("glance","margin_change",monday["date"])
        self.assertIn("增加 1.40 亿元",text)
        self.assertIn(DAY,text)

    def test_bonds_and_spread_match_exact_tenor_date_and_net_out_not_prices(self):
        self.market({"date":DAY,"dividend_yield":2.3})
        row={"date":PREV,"rates":[.9,1.1,1.2,1.3,1.5255,2.4]}
        bond={"source":"chinabond","as_of":DAY,"tenors":list(TENORS),"years":{"2026":[row]}}
        self.provide("china-bond-yields.json",bond)
        self.assertFalse(self.selected("glance","spread")[1])
        self.assertIn("1.5255%",self.selected("bond","4",PREV,question="当前收益率是多少？")[0])
        row["date"]=DAY
        text,_=self.selected("glance","spread")
        self.assertIn("0.77 个百分点",text)
        self.assertIn("2.3000%",text)
        self.market({"date":DAY,"dividend_yield":2.3,"_snapshots":{"dividend_yield":"估算"}})
        self.assertFalse(self.selected("glance","spread")[1])
        bond["tenors"].reverse()
        self.assertFalse(self.selected("bond","4")[1])

    def test_etf_changes_are_counts_not_capital_flows(self):
        sample={"as_of":DAY,"previous_date":PREV,"counts":{"increases":1,"decreases":0},
                "increases":[{"name":"样本ETF","previous_shares":5e8,"current_shares":7e8,"delta_shares":2e8}],
                "decreases":[],"threshold":{"description":"达到数量或比例阈值。"}}
        self.provide("etf-share-moves.json",sample)
        text,_=self.selected("glance","etf")
        self.assertIn("增加 1 只",text)
        self.assertIn("2.00 亿份",text)
        self.assertIn("资金身份",text)
        self.assertFalse(self.selected("glance","etf",PREV)[1])
        sample["counts"]["decreases"]=2
        self.assertFalse(self.selected("glance","etf")[1])

    def test_us_index_uses_exact_history_date_and_latest_per_requested_field(self):
        self.index("SPX",dict(key="pe",unit="倍",label="市盈率",as_of=PREV,value=21.6,
                              points=[dict(date="2026-12-16",value=21.2),dict(date=PREV,value=21.6)]),
                   dict(key="disclosed_yield",unit="%",label="指数股息率",value=1.2,as_of=DAY))
        text,sources=self.selected("index","pe","2026-12-16","SPX")
        self.assertIn("21.20倍",text)
        self.assertIn("index=SPX",sources[0]["href"])
        latest,_=self.selected("index","pe",PREV,"SPX","市盈率和股息率分别是多少？")
        for part in (PREV,DAY,"21.60倍","1.20%"):
            self.assertIn(part,latest)
        self.assertFalse(self.selected("index","pe","2026-12-15","SPX")[1])
        self.assertFalse(self.selected("index","pe","2026-12-20","SPX")[1])

    def test_missing_index_values_never_borrow_from_whole_market(self):
        self.market(dict(date=DAY,financing_balance=1e12,exchanges=THREE))
        self.index("HSI",liquidity={"amount":dict(value=78e8,label="成交额",unit="港元",as_of=DAY)})
        text,links=self.selected("index","financing_balance",None,"HSI","这个指标为什么没有数据")
        self.assertIn("恒生指数",text)
        self.assertIn("暂不可用",text)
        self.assertNotIn("万亿",text)
        self.assertEqual(links,[])
        self.assertIn("78.00 亿港元",self.selected("index","amount",DAY,"HSI")[0])

    def test_pair_lookup_preserves_actual_units_days_and_coverage(self):
        self.index("399006.SZ",liquidity={
            "amount":dict(value=131787519785.66,unit="元",label="成交额",as_of=DAY,source="index_daily"),
            "volume":dict(value=2129821274,unit="股",label="成交量",as_of=PREV,source="index_daily")})
        for q in ("这个指数的成交额和成交量是多少？","成交量、成交额分别是多少？",
                  "创业板指的成交额、成交量呢","请问创业板指数成交量与成交额各是多少？"):
            text,links=self.selected("index","amount",DAY,"399006.SZ",q)
            for part in ("创业板指","1,317.88 亿元","21.30 亿股",DAY,PREV):
                self.assertIn(part,text)
            self.assertEqual(links[0]["date"],DAY)
        text,_=self.selected("index","volume",PREV,"399006.SZ","图中的成交额和成交量是多少")
        self.assertNotIn(DAY,text)
        self.assertIn("暂不可用",text)

    def test_index_graph_selects_the_dated_official_amount(self):
        self.index("399006.SZ",liquidity={"amount":dict(value=131787519785.66,label="成交额",unit="元",
            as_of=DAY,source="index_daily",points=[dict(date=PREV,value=153201000000),dict(date=DAY,value=131787519785.66)])})
        text,links=self.selected("index","amount",PREV,"399006.SZ","图中的成交额是多少")
        self.assertIn("1,532.01 亿元",text)
        self.assertIn("指数正式日线",text)
        self.assertNotIn(DAY,text)
        self.assertEqual(links[0]["date"],PREV)

    def test_named_lookup_disambiguates_selected_and_other_indices(self):
        ctx={"page":"overview","subjects":[{"type":"index","code":"HSI"}]}
        self.assertEqual(request("沪深300指数成交量和成交额是多少",ctx)["code"],"000300.SH")
        self.assertEqual(request("该指数的市盈率、股息率及总市值",ctx)["fields"],["pe","dividend","market_cap"])
        self.assertEqual(request("所选指数成交额",ctx)["code"],"HSI")
        for q in ("中证50指数成交额","该指数的成交额为什么下降","成交量和成交额是多少","恒生科技etf股息率","成交额与成交量的区别",
                  "这个指数的成交量和成交额明天会怎样","该指数今天成交量和成交额","推荐下这个指数"):
            self.assertIsNone(request(q,ctx))
        self.assertIsNone(request("中证500股息率",{"page":"funds"}))

    def test_amount_and_volume_only_use_compatible_fresh_quote_fields(self):
        self.index("000001.SH",liquidity={"amount":dict(value=71e8,unit="元",label="成交额",as_of=PREV)})
        live={"id":"sh000001","quote_timestamp":DAY+"T14:38:12+08:00","quote_date":DAY,
              "amount":73e8,"volume":15e8,"provider":"stock_api","volume_unit":"unknown"}
        self.provide("live-quotes.json",{"trade_date":DAY,"source":"sxdata_relay","market":[live]})
        text,_=self.selected("index","amount")
        self.assertIn("73.00 亿元",text)
        self.assertIn("14:38:12",text)
        self.assertFalse(self.selected("index","volume")[1])
        live["volume_unit"]="share"
        self.assertIn("15.00 亿股",self.selected("index","volume")[0])

    def test_ambiguous_or_unsafe_selections_do_not_affect_unrelated_questions(self):
        index={"type":"index","code":"HSI"}
        sample={"page":"overview","subjects":[index],"reading":{"view":"index","key":"pe","day":DAY}}
        for item in [{"key":"../../../"},{"key":{}},{"view":[]},{"day":"2026-11-31"},{"day":-1}]:
            self.assertNotIn("reading",parse_page({**sample,"reading":{**sample["reading"],**item}}))
        for subjects in [[{"type":"index","code":"../../"}],[index,{"type":"index","code":"SPX"}]]:
            self.assertNotIn("reading",parse_page({**sample,"subjects":subjects}))
        for q in ("帮我分析指数","请概括当前页面","上证50股息率","美国十年国债收益率是多少","中证50股息率","推荐股票"):
            self.assertIsNone(request(q,parse_page(sample)))

    def test_trading_questions_and_terminology_remain_distinct(self):
        for q in ("能买银行吗","我现在可以买银行吗？","该不该卖ETF"):
            self.assertTrue(personal_trade_request(q))
        for q in ("能买几股","融资买入是什么意思","可以卖出多少股的规则是什么","统计今天谁在买银行"):
            self.assertFalse(personal_trade_request(q))
