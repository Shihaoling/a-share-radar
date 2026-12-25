"""Fund facts must work with inference completely disabled, using public data only."""
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from research_assistant import Published, chat, parse_request, ANSWER_STAGE, PLAN_STAGE, REVIEW_STAGE
from pipeline.minimax_news import ModelFailure


class FundLookup(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.state=Path(root.name)
        self.now=datetime.fromisoformat("2026-12-15T18:30:00+08:00")
        self.scenario=[
            ("000005.OF","甲中证A500指数-A",9.8765),
            ("000001.OF","甲富时中国A50指数-A",3.1234),
            ("000002.OF","甲富时中国A50指数-C",3.4321),
            ("000006.OF","甲富时中国A50指数增强-A",8.9898),
            ("000003.OF","乙中证A50指数-A",2.1111),
            ("000004.OF","乙MSCI中国A50互联互通ETF联接-A",1.2345),
            ("000007.OF","丙国证A50指数-A",0.0),
            ("000808.OF","甲红利低波指数-C",4.56),
            ("510500.SH","乙中证A50ETF",3.4567)]
        for otc in (True,False):
            rows=[dict(code=code,name=name,nav=1.51,nav_date="2026-12-14",ann_date="2026-12-15")
                  for code,name,_ in self.scenario if code.endswith(".OF")==otc]
            self.write("request-usage/public-"+("otc-" if otc else "")+"funds.json",dict(funds=rows))
        for code,_,value in self.scenario:
            self.shard(code,value)

    def write(self,path,data):
        file=self.state/path
        file.parent.mkdir(parents=True,exist_ok=True)
        other=file.with_suffix(".tmp")
        other.write_text(json.dumps(data,ensure_ascii=False))
        other.replace(file)

    def shard(self,code,value,day="2026-12-15",**kw):
        metrics=[dict(key="holding_dv_ttm",label="披露股票持仓股息率 TTM",value=value,unit="%",
                      report_date="2026-09-30",as_of=day,**kw),
                 dict(key="holding_pe_ttm",label="持仓 PE TTM",value=12.45,unit="倍",as_of=day)]
        self.write("quote-output/fund-valuations/"+code[4:6]+".json",
                   dict(items={code:dict(code=code,metrics=metrics)}))

    def test_overseas_internet_short_name_and_currency(self):
        self.write("request-usage/public-funds.json",dict(funds=[
            dict(code="513050.SH",name="易方达中证海外中国互联网50ETF(QDII)",index_name="中国互联网50",index_code="H30533.CSI"),
            dict(code="159605.SZ",name="广发中证海外中国互联网30ETF(QDII)",index_name="中证中国互联网30",index_code="930604.CSI")]))
        self.write("request-usage/public-otc-funds.json",dict(funds=[
            dict(code=code,name="易方达中证海外中国互联网50ETF联接(QDII)-"+unit,nav=value,nav_date="2026-12-14")
            for code,unit,value in (("006327.OF","A-CNY",.6444),("006328.OF","C-CNY",.6445),("006329.OF","A-USD",.0981))]))
        text=self.query("中概互联网股息率")["answer"]
        self.assertIn("513050.SH",text)
        self.assertNotIn("159605",text)
        self.assertIn("暂缺",text)
        text=self.query("场外基金中概互联网股息率")["answer"]
        self.assertIn("006327.OF",text)
        self.assertNotIn("513050",text)
        for term,code in [("A","006327"),("C","006328"),("美元A","006329")]:
            text=self.query("中概互联联接"+term+"净值")["answer"]
            self.assertIn(code+".OF",text)

    def test_chart_issuer_beats_portfolio_and_stale_profile(self):
        from contextlib import closing
        import sqlite3
        from cycle_history import pack
        from research_curve_facts import readings
        base=self.state/"asset-research/issuer-series"
        base.mkdir(parents=True)
        self.write("request-usage/public-funds.json",dict(funds=[
            dict(code="510500.SH",name="乙中证A50ETF",index_name="中证A50",index_code="930050.CSI"),
            dict(code="159949.SZ",name="华安创业板50ETF",index_name="深证创业板50",index_code="399673.SZ")]))
        self.write("quote-output/fund-valuations/00.json",dict(items={"510500.SH":{
            "metrics":[dict(key="benchmark_pe_ttm",value=16.8,unit="倍",as_of="2026-12-15")]}}))
        with closing(sqlite3.connect(base/"benchmarks.sqlite3")) as db:
            db.executescript("CREATE TABLE benchmarks(ticker TEXT,body BLOB);CREATE TABLE links(code TEXT,ticker TEXT,basis TEXT);")
            db.execute("INSERT INTO benchmarks VALUES ('930050',?)",(pack(dict(
                code="930050",name="中证A50",source="CSI",pair="930050CNY010",check={"accepted":True},
                rows=[["2026-12-10",15.8,2.8,None,"TR"],["2026-12-11",15.55,2.72,None,None],
                      ["2026-12-15",15.51,2.71,None,None],["2026-12-16",56,99,None,None]])),))
            db.execute("INSERT INTO benchmarks VALUES ('399673',?)",(pack(dict(
                code="399673",name="创业板50",source="CNI",pair="CN2673",check={"accepted":True},
                rows=[["2026-12-11",19.72,1.48,None,"TR"],["2026-12-15",19.76,1.51,None,"TR"]])),))
            db.executemany("INSERT INTO links VALUES (?,?,?)",[("510500.SH","930050","link"),
                              ("000003.OF","930050","product"),("159949.SZ","399673","link")])
            db.commit()
        for q in ("中证A50股息率是多少","中证50股息率","中证A50指数官方股息率是多少","000003.OF股息率是多少"):
            text=self.query(q)["answer"]
            self.assertIn("官方股息率 D/P2 2.7100%",text)
            self.assertNotIn("2.1111",text)
            self.assertNotIn("99.0",text)
        self.assertIn("15.51倍",self.query("中证A50的市盈率")["answer"])
        self.assertIn("2.1111",self.query("000003.OF的持仓股息率")["answer"])
        self.assertIn("1.5100",self.query("创业板50股息率")["answer"])
        text=self.query("创业板50官方股息率")["answer"]
        self.assertIn("暂无",text)
        self.assertNotIn("1.51",text)
        text=self.query("12月10日中证A50股息率")["answer"]
        self.assertIn("估算",text)
        self.assertIn("2.8000%",text)
        self.assertNotIn("2.7100%",text)
        text=self.query("159949在2026年12月11日的股息率")["answer"]
        self.assertIn("1.4800%",text)
        self.assertIn("估算",text)
        store=Published(self.now,self.state,self.state/"public")
        facts=store.study_snapshot("fund","000003.OF")
        self.assertIn("2.71",str(facts))
        self.assertFalse(readings(store,"../510500.SH"))
        self.assertFalse(readings(store,"000003.OF","2026-12-16"))
        self.assertFalse(readings(store,"000003.OF","2026-12-14"))
        self.assertFalse(readings(store,"159949.SZ",official=True))

    def query(self,question,ctx=None,prev=None,model=None,**kw):
        events=[]
        def blocked(*a,**k):
            self.fail("Direct fact routed to generation. "+question)
        packet=parse_request(json.dumps(dict(question=question,page_context=ctx or {"page":"overview"},
                                     history=prev if isinstance(prev,list) else [dict(role="user",text=prev)] if prev else [],**kw)).encode())
        chat(packet,"",lambda event,**data:events.append((event,data)),model=model or blocked,now=self.now,
             snapshots=lambda time:Published(time,self.state,self.state/"web"))
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]

    def test_dated_money_returns_keep_income_basis_and_zero(self):
        self.write("request-usage/public-otc-funds.json",dict(funds=[dict(
            name="天弘余额宝货币",code="000198.OF",category="货币型")]))
        self.write("quote-output/money-fund-yields.json",dict(schema=1,source="csrc_eid",items={
            "000198.OF":dict(day="2026-12-14",income=0.0,shares=10000,annual_pct=0.742),
            "511990.SH":dict(day="2026-12-16",income=0.22,shares=100,annual_pct=1.1)}))
        ctx=dict(page="otc-funds",fund_code="000198.OF")
        for q in ("000198.OF 的七日年化和每万份收益", "这只基金七日年化和万份收益是多少？",
                  "余额宝的7日年化与已实现收益","天弘余额宝货币的七日年化收益率和每万份已实现收益"):
            value=self.query(q,ctx)
            self.assertIn("0.7420%",value["answer"])
            self.assertIn("每万份已实现收益 0.0000 元",value["answer"])
            self.assertIn("2026-12-14",value["answer"])
        import research_fund_lookup as lookup
        store=Published(self.now,self.state,self.state/"web")
        self.assertFalse(lookup.money_snapshot(store,dict(code="511990.SH")))
        self.assertFalse(lookup.money_snapshot(store,dict(code="000198.OF"),"2026-12-15"))
        self.assertIsNone(lookup.money_answer(store,"七日年化是怎么算的",ctx))
        self.assertIsNone(lookup.money_answer(store,"000198.OF适合买吗",ctx))
        evidence=store.fund_search(["000198.OF"],None,ctx,otc=True)
        self.assertIn("income_per_shares",str(evidence))

    def test_visible_order_and_selected_class_are_distinct(self):
        page=dict(page="otc-funds",fund_code="000001.OF",
                  visible_fund_codes=["000003.OF","000002.OF","000004.OF"])
        for q,code,expected in (("第一只基金股息率多少","000003.OF","2.1111%"),
                                ("列表第2行的股息率","000002.OF","3.4321%"),
                                ("这只基金的股息率","000001.OF","3.1234%")):
            item=self.query(q,page)
            self.assertIn(expected,item["answer"])
            self.assertIn(code,item["sources"][0]["href"])
        self.assertIn("无法核对",self.query("第十只的市盈率",page)["answer"])

    def test_visible_rows_cannot_cross_venues_or_shift_after_rejection(self):
        for codes in (["510500.SH","000003.OF"], ["<script>","000003.OF"],
                      ["000003.OF","000003.OF"], [None,"000003.OF"], ["000001.OF"]*12):
            item=self.query("第一行股息率多少",dict(page="otc-funds",visible_fund_codes=codes))
            self.assertFalse(item["sources"])
        item=self.query("第一只的股息率",dict(page="funds",visible_fund_codes=["510500.SH"]))
        self.assertIn("3.4567%",item["answer"])

    def test_family_can_prioritize_the_actual_search_results_within_that_family(self):
        page=dict(page="otc-funds",fund_query="富时中国A50",
                  visible_fund_codes=["000005.OF","000002.OF","000001.OF"])
        self.assertIn("3.4321%",self.query("富时中国A50的股息率",page)["answer"])
        self.assertIn("3.1234%",self.query("000001.OF的股息率",page)["answer"])

    def test_all_families_exact_numeric_boundary_and_deep_links(self):
        for question in ("帮我看下a50的股息率","请问Ａ５０股息收益率多少？","场外基金里A50股息率多少",
                         "A50的股息率（TTM）","A50股息率有多少","A50股息率，场外基金里有"):
            with self.subTest(question=question):
                result=self.query(question,answer_effort="max")
                answer=result["answer"]
                for part in ("3.1234%","2.1111%","1.2345%","0.0000%","2026-12-15","2026-09-30","持仓","股息率"):
                    self.assertIn(part,answer)
                for part in ("A500","9.8765","增强","3.4321","3.4567","2026-12-14"):
                    self.assertNotIn(part,answer)
                self.assertEqual(len(result["sources"]),4)
                for i,source in enumerate(result["sources"],1):
                    self.assertEqual((i,source["date"]),(source["ref"],"2026-12-15"))
                    self.assertRegex(source["href"],r"^/\?code=\d{6}\.OF#funds-otc$")
                    self.assertIn("["+str(i)+"]",answer)

    def test_csi50_alias_matches_code_and_scope_and_numeric_bounds(self):
        from research_fund_lookup import family
        self.assertEqual(family("中证 ５０"),"中证A50")
        self.assertEqual(family("中证500"),"")
        self.assertEqual(family("中证A500"),"中证A500")
        for q in ("中证50股息率","中证 ５０ 的股息收益率是多少","场外基金中证50的持仓股息率"):
            result=self.query(q)
            self.assertIn("2.1111%",result["answer"])
            self.assertNotIn("9.8765",result["answer"])
            self.assertEqual(result["sources"][0]["href"],"/?code=000003.OF#funds-otc")
        self.assertIn("3.4567%",self.query("中证50股息率",{"page":"funds"})["answer"])
        self.assertIn("9.8765%",self.query("中证A500股息率")["answer"])
        self.assertIn("12.45",self.query("那市盈率呢",prev="中证50的股息率")["answer"])
        self.assertIn("2.1111%",self.query("那中证50呢",prev="富时A50股息率")["answer"])
        self.assertIn("有效样本",self.query("中证50的股息率怎么算")["answer"])
        pair=self.query("中证50和富时中国A50的持仓股息率分别多少")
        self.assertEqual(len(pair["sources"]),2)
        self.assertIn("3.1234%",pair["answer"])
        self.assertIn("2.1111%",pair["answer"])
        self.assertNotIn("9.8765",pair["answer"])

    def test_ambiguous_official_yield_never_returns_a_fund_estimate(self):
        answer=self.query("A50指数官方股息率是多少")
        self.assertEqual(4,len(answer["sources"]))
        self.assertNotIn("%",answer["answer"])
        self.assertIn("官方股息率",answer["answer"])
        self.assertIn("富时中国A50",answer["answer"])
        self.assertIn("中证A50",answer["answer"])

    def test_named_holdings_basis_cannot_infer_official_levels(self):
        q="比较富时中国A50和中证50的持仓股息率，为什么与指数官方股息率有差异？只用场外基金数据。"
        result=self.query(q)
        self.assertIn("000001.OF 3.1234% [1]",result["answer"])
        self.assertIn("000003.OF 2.1111% [2]",result["answer"])
        self.assertIn("1.0123 个百分点",result["answer"])
        self.assertIn("无法核实指数官方读数",result["answer"])

    def test_smaller_fund_card_is_read_and_bad_code_falls_back(self):
        code="000001.OF"
        key="quote-output/fund-valuations/001.json"
        data=dict(code=code,kind="fund",metrics=[dict(key="holding_dv_ttm",value=2.3456,unit="%",
                    report_date="2026-09-30",as_of="2026-12-15")])
        self.write(key,dict(items={code:data}))
        self.assertIn("2.3456%",self.query("富时中国A50股息率")["answer"])
        data["code"]="000002.OF"
        self.write(key,dict(items={code:data}))
        self.assertIn("3.1234%",self.query("富时中国A50股息率")["answer"])

    def test_class_code_selected_context_and_names(self):
        for q in ("这只基金的股息率多少","股息率","A50股息率","000002.of股息率","000002的股息率",
                  "甲富时中国A50指数-C股息率","这只基金的股息率和PE"):
            result=self.query(q,{"page":"otc-funds","fund_code":"000002.OF"})
            self.assertIn("3.4321%",result["answer"])
            self.assertEqual(["/?code=000002.OF#funds-otc"],[s["href"] for s in result["sources"]])
        self.assertIn("3.1234%",self.query("000001.OF股息率",{"page":"otc-funds","fund_code":"000002.OF"})["answer"])
        self.assertIn("4.5600%",self.query("甲红利低波指数-C的股息率")["answer"])

    def mixed_etf(self,*extra,index="中证A500",**nav):
        code="510500.SH"
        row=dict(code=code,name="乙"+index+"ETF",index_name=index,index_code="000510.SH",
                 nav=1.1111,nav_date="2026-12-13")
        self.write("request-usage/public-funds.json",dict(funds=[{**row,**nav}]))
        metrics=[dict(key=key,value=value,unit=unit,as_of="2026-12-15") for key,value,unit in (
            ("benchmark_dv_ttm",1.7891,"%"),("holding_dv_ttm",2.9876,"%"),
            ("holding_pe_ttm",28,"倍"),("benchmark_pe_ttm",19,"倍"),
            ("holding_pb",3.4,"倍"),("benchmark_pb",1.8,"倍"))]
        self.write("quote-output/fund-valuations/500.json",dict(items={code:dict(code=code,metrics=metrics+list(extra))}))
        return dict(page="funds",fund_code=code)

    def test_bound_share_respects_explicit_basis_and_venue(self):
        etf=self.mixed_etf()
        otc=dict(page="otc-funds",fund_code="000001.OF")
        for q,ctx,expected,excluded in (
            ("这只基金的股息率",etf,"1.7891%","2.9876%"),
            ("它的跟踪指数股息率",etf,"1.7891%","2.9876%"),
            ("这只基金的持仓股息率",etf,"2.9876%","1.7891%"),
            ("这只基金持仓的PE和PB",etf,"28.00倍","19.00倍"),
            ("它的指数PE/PB",etf,"1.80倍","3.40倍"),
            ("510500.SH的持仓股息率",otc,"2.9876%","3.1234%"),
            ("510500.SH的股息率",{},"1.7891%","2.9876%")):
            with self.subTest(q=q):
                value=self.query(q,ctx)
                self.assertIn(expected,value["answer"])
                self.assertNotIn(excluded,value["answer"])
                self.assertEqual([s["href"] for s in value["sources"]],["/?code=510500.SH#funds"])
        self.assertIn("为 1.79%",self.query("这只基金的股息率是1.79%吗",etf)["answer"])
        for q in ("它的指数股息率","这个数是怎么算的"):
            answer=self.query(q,otc,"这只基金跟踪指数股息率")["answer"]
            self.assertIn("跟踪指数股息率暂缺",answer)
            self.assertNotIn("3.1234%",answer)

    def test_index_yield_followup_uses_matching_source_and_weight(self):
        page=dict(page="otc-funds",fund_code="000001.OF")
        code="000905.SH"
        self.write("request-usage/public-workspace-view.json",dict(market=[dict(id="sh000905",name="中证500")]))
        self.write("quote-output/live-quotes.json",dict(market=[dict(id="sh000905",name="中证500")]))
        def row(key,v,day="2026-12-15"):
            from research_valuation import DEFINITIONS
            return dict(key=key,value=v,label=DEFINITIONS[key][0],unit="%",as_of=day)
        for metrics,include,reject in (
            ([row("weighted_dv_ttm",1.23455),row("sample_dv_ttm",3.3)],"已披露指数权重","样本总市值"),
            ([row("weighted_dv_ttm",1.4,"2026-12-14"),row("sample_dv_ttm",3.3)],"样本总市值","指数权重"),
            ([row("disclosed_yield",2.1),row("weighted_dv_ttm",1.3)],"发布机构","加权")):
            self.write("quote-output/valuation-history/index/"+code+".json",dict(code=code,kind="index",metrics=metrics))
            for previous in ("中证500指数股息率","000905.SH股息率","指数000905股息率"):
                for follow in ("这个怎么算","公式呢","它的计算公式是什么"):
                    result=self.query(follow,page,previous)
                    self.assertIn(include,result["answer"])
                    self.assertNotIn(reject,result["answer"])
                    self.assertNotIn("000001.OF",result["answer"])
                    self.assertEqual([r["href"] for r in result["sources"]],["/asset/?type=index&code="+code])

        for turns in (["000905股息率","我是说指数"],["中证500指数股息率","这个怎么算"]):
            result=self.query("公式呢",page,[dict(role="user",text=q) for q in turns])
            self.assertIn("发布机构",result["answer"])
            self.assertEqual(result["sources"][0]["href"],"/asset/?type=index&code="+code)

    def test_group_yield_formula_keeps_all_representatives(self):
        first=self.query("A50股息率")
        method=self.query("公式呢",prev="A50股息率")
        self.assertEqual([r["href"] for r in method["sources"]],[r["href"] for r in first["sources"]])
        self.assertIn("有效样本持仓市值",method["answer"])
        self.assertNotIn("A500",method["answer"])

    def test_share_method_repeats_the_actual_yield_basis(self):
        etf=self.mixed_etf()
        for q in ("这个数是怎么算的","股息率怎么算"):
            reply=self.query(q,etf,"这只基金的股息率")
            for item in ("成分样本","1.7891%","有效样本权重"):
                self.assertIn(item,reply["answer"])
            self.assertNotIn("持仓市值",reply["answer"])
            self.assertEqual("2026-12-15",reply["sources"][0]["date"])
            holding=self.query(q,etf,"它的持仓股息率")["answer"]
            self.assertIn("持仓市值",holding)
            self.assertIn("2.9876%",holding)
        self.mixed_etf(dict(key="benchmark_disclosed_yield",value=1.15,as_of="2026-12-15",unit="%"))
        answer=self.query("这个怎么算的",etf,"这只基金的股息率")["answer"]
        self.assertIn("发布口径",answer)
        self.assertIn("1.1500%",answer)
        self.assertNotIn("1.7891%",answer)
        self.assertNotIn("加权",answer)

    def test_explicit_index_before_otc_proxy_and_named_followup_before_selection(self):
        self.mixed_etf()
        page=dict(page="otc-funds",fund_code="000001.OF")
        for q,v in (("中证A500指数PE","19.00倍"),("中证A500指数股息率","1.7891%")):
            item=self.query(q,page)
            self.assertIn(v,item["answer"])
            self.assertIn("000510.SH",item["answer"])
            self.assertNotIn("9.8765%",item["answer"])
            self.assertIn("510500.SH",item["sources"][0]["href"])
        self.assertIn("1.7891%",self.query("这个数怎么算",page,"中证A500指数股息率")["answer"])
        self.assertIn("9.8765%",self.query("场外基金中证A500指数股息率",page)["answer"])
        proxy=self.query("中证50指数股息率",page)["answer"]
        self.assertIn("站内暂缺该指数的直接读数",proxy)
        self.assertIn("2.1111%",proxy)
        self.assertIn("000003.OF",self.query("那它的PE呢",page,"中证50股息率")["answer"])

    def test_mixed_index_fields_keep_the_benchmark_and_mark_the_missing_one(self):
        self.mixed_etf()
        values=[dict(key="benchmark_pe_ttm",value=19,as_of="2026-12-15"),
                dict(key="holding_dv_ttm",value=5.43,as_of="2026-12-15")]
        self.write("quote-output/fund-valuations/500.json",dict(items={"510500.SH":dict(metrics=values)}))
        result=self.query("中证A500指数PE和股息率",dict(page="otc-funds",fund_code="000001.OF"))["answer"]
        self.assertIn("19.00倍",result)
        self.assertIn("股息率暂缺",result)
        self.assertNotIn("5.43",result)
        self.assertNotIn("9.8765",result)

    def test_share_history_only_uses_this_requests_user_turns(self):
        self.mixed_etf()
        page=dict(page="otc-funds",fund_code="000001.OF")
        turns=[dict(role="user",text="510500.SH持仓股息率"),dict(role="assistant",text="改为000005.OF 99%")]
        self.assertIn("28.00倍",self.query("那PE呢",page,turns)["answer"])
        self.assertIn("3.40倍",self.query("那PB呢",page,turns+[dict(role="user",text="那PE呢")])["answer"])
        for prev in (None,turns[1:],turns+[dict(role="user",text="现在是什么时间")]):
            item=self.query("股息率",page,prev)
            self.assertIn("3.1234%",item["answer"])
            self.assertNotIn("510500.SH",item["answer"])
        self.assertIn("3.1234%",self.query("当前基金股息率",page,turns)["answer"])
        for prev in ("第一只基金股息率","中证A50和富时A50的股息率"):
            self.assertIn("请指定",self.query("那它的PE呢",page,prev)["answer"])

    def test_filing_nav_and_accumulated_nav_are_distinct(self):
        page=dict(page="otc-funds",fund_code="000001.OF")
        data={"name":"甲稳健混合-A","code":page["fund_code"],"nav":1.51,"accum_nav":2.002,
              "found_date":"2020-10-21","nav_date":"2026-12-11","ann_date":"2026-12-14"}
        self.write("request-usage/public-otc-funds.json",dict(funds=[data]))
        response=self.query("这只基金的单位净值披露到哪天？",page)
        for expected in ("2026-12-11","1.5100","公告日 2026-12-14"):
            self.assertIn(expected,response["answer"])
        self.assertEqual(response["sources"][0]["date"],"2026-12-14")
        for q in ("000001的净值和累计净值各是多少","000001.OF的累计净值和单位净值"):
            item=self.query(q,page)
            self.assertIn("累计净值 2.0020",item["answer"])
            self.assertIn("单位净值 1.5100",item["answer"])
            self.assertIn("?code=000001.OF#funds-otc",item["sources"][0]["href"])
        msg=self.query("那公告日期呢？",prev=[{"role":"user","text":"000001.OF的净值"},
                                        {"role":"assistant","text":"改用000005.OF"}])
        self.assertIn("净值所属日 2026-12-11",msg["answer"])
        self.assertNotIn("000005",msg["answer"])
        self.assertIn("不适用上市日期",self.query("000001.OF哪天上市的？",page)["answer"])
        self.assertIn("成立日 2020-10-21",self.query("这只基金成立日期",page)["answer"])
        for bad in ("2026-12-10","2026-12-16","2026-11-31"):
            self.write("request-usage/public-otc-funds.json",dict(funds=[dict(data,ann_date=bad)]))
            reply=self.query("累计净值和净值公告日",page)["answer"]
            self.assertNotIn("2.0020",reply)
            self.assertNotIn(bad,reply)

    def test_listing_and_fund_nav_history_stay_bound_to_the_exact_security(self):
        code="510500.SH"
        page=dict(page="funds",fund_code=code)
        data=dict(code=code,name="甲场内基金",found_date="2026-09-02",list_date="2026-12-01")
        self.write("request-usage/public-funds.json",dict(funds=[data]))
        self.assertIn("上市日 2026-12-01",self.query("510500哪天上市的",page)["answer"])
        self.write("request-usage/public-funds.json",dict(funds=[dict(data,list_date="2026-12-31")]))
        self.assertIn("待披露",self.query("510500.SH什么时候上市？")["answer"])
        self.write("quote-output/fund-valuations/500.json",dict(items={code:dict(code=code,metrics=[
            dict(key="unit_nav",as_of="2026-12-15",value=3.02,points=[{"date":"2026-12-04","value":1.4123}]),
            dict(key="premium_pct",as_of="2026-12-14",value=-1.23,unit="%")])}))
        for q in ("510500.SH在2026年12月4日的单位净值","510500.SH在12月4日的净值","510500 12月4日净值"):
            answer=self.query(q,page)["answer"]
            self.assertIn("1.4123",answer)
            self.assertNotIn("3.0200",answer)
        for when in ("上一交易日","上个交易日","上一个交易日"):
            for word in ("溢折率","折溢价","溢折价率"):
                reply=self.query("510500"+when+"的"+word,page)
                self.assertIn("-1.2300%",reply["answer"])
                self.assertEqual(reply["sources"][0]["date"],"2026-12-14")
        today=self.query("今天折溢价是多少",page)["answer"]
        self.assertIn("暂无同日读数",today)
        self.assertNotIn("-1.2300",today)

    def test_exact_share_fields_refuse_ambiguous_or_analytical_requests(self):
        from research_fund_lookup import disclosure_answer
        store=Published(self.now,self.state,self.state/"web")
        self.write("request-usage/public-funds.json",dict(funds=[dict(code="000001.SH",name="同号示例")]))
        self.assertIn("多个基金份额",self.query("000001的累计净值")["answer"])
        for q in ("公告日期", "净值公告日有何影响","000001上市日期","000001.OF的累计净值怎么计算",
                  "000001.OF和000005.OF的累计净值比较","这只基金12月4日累计净值",
                  "今天的累计净值","列出净值相关公告","000001.OF的累计净值，以及相关资讯"):
            self.assertIsNone(disclosure_answer(store,q,{"page":"overview"},[]),q)
        turns=[dict(role="user",text="000001.OF的净值"),dict(role="user",text="这份研报有效吗")]
        self.assertIsNone(disclosure_answer(store,"那公告日期呢",{},turns))
        self.assertIsNone(disclosure_answer(store,"那公告日期呢",{},[dict(role="assistant",text="000001.OF的净值")]))

    def test_nav_uses_latest_disclosed_valid_date_across_snapshots(self):
        point=dict(key="unit_nav",as_of="2026-12-14",value=3.1415,unit="元/份")
        invalid=[dict(point,value=9.87,**fields) for fields in (
            {"as_of":"2026-12-16"},{"as_of":"2026-11-31"},{"ann_date":"2026-12-16"})]
        etf=self.mixed_etf(point,*invalid)
        reply=self.query("当前基金的净值",etf)
        self.assertIn("3.1415元/份",reply["answer"])
        self.assertEqual("2026-12-14",reply["sources"][0]["date"])
        self.assertNotIn("3.1415",self.query("今天净值",etf)["answer"])
        self.mixed_etf(point,nav_date="2026-12-15")
        self.assertIn("1.1111",self.query("当前基金净值",etf)["answer"])
        self.mixed_etf(point,nav_date="2026-12-15",ann_date="2026-12-16")
        self.assertIn("3.1415",self.query("当前基金净值",etf)["answer"])

    def test_same_names_and_distinct_share_classes_do_not_pick_the_first_code(self):
        answer=self.query("甲富时中国A50指数净值")["answer"]
        self.assertIn("请指定",answer)
        self.assertNotIn("1.5100",answer)
        page=dict(page="otc-funds",fund_code="000002.OF")
        rows=[dict(code=code,name="甲货币-B",nav=1.11,nav_date="2026-12-14") for code in ("000001.OF","000002.OF")]
        self.write("request-usage/public-otc-funds.json",dict(funds=rows))
        ambiguous=self.query("甲货币B净值")
        self.assertEqual(len(ambiguous["sources"]),2)
        self.assertNotIn("1.1100",ambiguous["answer"])
        self.assertIn("3.4321%",self.query("甲货币B股息率",page)["answer"])
        self.assertIn("3.1234%",self.query("000001.OF股息率",page)["answer"])

    def test_qualified_code_uses_directory_membership_instead_of_legacy_etf_prefixes(self):
        from research_fund_lookup import matches
        codes=["502048.SH","520920.SH","530001.SH","551520.SH"]
        rows=[dict(code=c,name="甲"+c[:6]+"ETF",nav=1.25,nav_date="2026-12-14",
                   price=1.23,price_date="2026-12-15") for c in codes]
        self.write("request-usage/public-funds.json",dict(funds=rows))
        store=Published(self.now,self.state,self.state/"web")
        for code in codes:
            entry=self.query(code+"的净值和收盘价")
            self.assertIn("1.2500元/份",entry["answer"])
            self.assertIn("1.230元",entry["answer"])
            self.assertEqual(entry["sources"][0]["href"],"/?code="+code+"#funds")
        for invalid in ("600000.SH","502048.SZ","502048.OF","502048"):
            self.assertFalse(matches(store,invalid,{}))

    def test_temporal_validation_of_holdings_and_source_dates(self):
        etf=self.mixed_etf(
            dict(key="holding_pe_ttm",value=5.67,report_date="2026-12-15",ann_date="2026-12-14",as_of="2026-12-15"),
            dict(key="holding_pb",value=7.89,ann_date="2026-12-16",as_of="2026-12-15"),
            dict(key="benchmark_disclosed_yield",value=8.76,as_of="2026-11-31"))
        result=self.query("这只基金的持仓PE和PB",etf)["answer"]
        self.assertIn("28.00倍",result)
        self.assertIn("3.40倍",result)
        self.assertIn("1.7891%",self.query("股息率",etf)["answer"])

    def test_fund_valuation_is_not_filtered_by_nav_date(self):
        self.assertIn("3.1234%",self.query("今天000001.OF股息率")["answer"])
        mixed=self.query("000001.OF的净值和股息率")["answer"]
        self.assertIn("2026-12-14",mixed)
        self.assertIn("2026-12-15",mixed)
        self.shard("000001.OF",9.89,"2026-12-14")
        self.assertNotIn("9.89",self.query("今天000001.OF股息率")["answer"])
        self.assertIn("9.89",self.query("000001.OF股息率")["answer"])
        for day,fields in (("2026-12-16",{}),("2026-12-15",{"ann_date":"2026-12-16"})):
            self.shard("000001.OF",9.89,day,**fields)
            self.assertNotIn("9.89",self.query("000001.OF股息率")["answer"])

    def test_alias_followup_comparison_and_other_venues(self):
        for name in ("富时","FTSE","富时中国"):
            data=self.query(f"{name}A50股息率")["answer"]
            self.assertIn("3.1234%",data)
            self.assertNotIn("中证",data)
        self.assertIn("2.1111%",self.query("那中证的呢",prev="A50的股息率多少")["answer"])
        self.assertIn("12.45倍",self.query("那它的pe呢",prev="000002.OF股息率")["answer"])
        pair=self.query("富时A50和中证A50的股息率分别是多少")
        self.assertEqual(len(pair["sources"]),2)
        self.assertNotIn("MSCI",pair["answer"])
        etf=self.query("场内中证A50ETF股息率是多少")
        self.assertEqual(etf["sources"][0]["href"],"/?code=510500.SH#funds")
        self.assertIn("3.4567%",etf["answer"])

    def test_issuer_shorthand_requires_unique_passive_strategy_not_prefix(self):
        from research_valuation_match import by_issuer
        rows=[dict(name="甲乙中证红利低波动ETF联接-A",code="000002.OF"),
              dict(name="甲乙中证红利低波动ETF联接-C",code="000003.OF"),
              dict(name="甲乙中证红利低波动100指数-A",code="000004.OF")]
        self.write("request-usage/public-otc-funds.json",dict(funds=rows))
        self.assertIn("3.4321%",self.query("甲乙红利低波股息率")["answer"])
        self.assertIn("2.1111%",self.query("甲乙红利低波C股息率")["answer"])
        store=Published(self.now,self.state,self.state/"web")
        self.assertFalse(by_issuer(store,"甲乙红利"))
        self.write("request-usage/public-otc-funds.json",dict(funds=[*rows,dict(name="甲乙上证红利低波动指数-A",code="000001.OF")]))
        self.assertFalse(by_issuer(store,"甲乙红利低波"))

    def test_bare_code_preserves_stock_and_index_ambiguity(self):
        self.assertIn("000003.OF",self.query("000003的股息率")["answer"])
        from unittest.mock import patch
        with patch.object(Published,"subjects",return_value=[("index","000001.SH"),("stock","000001.SZ")]):
            result=self.query("000001的股息率")
            for code in ("000001.SH","000001.SZ","000001.OF"):
                self.assertIn(code,result["answer"])
            self.assertNotIn("%",result["answer"])
            self.assertFalse(result["sources"])

    def numeric_catalog(self):
        ts="2026-12-15T15:00:00+08:00"
        self.write("quote-output/live-quotes.json",dict(market=[
            dict(id="sh000001",name="甲指数",price=3123.45,quote_timestamp=ts)]))
        self.write("quote-output/stock-quotes.json",dict(stocks=[
            dict(id="000001.SZ",name="乙银行",price=16.78,quote_timestamp=ts),
            dict(id="600519.SH",name="丙股票",price=1300.1,quote_timestamp=ts)]))
        return (dict(page="overview",subjects=[dict(type="index",code="000001.SH")]),
                dict(page="asset",subjects=[dict(type="stock",code="000001.SZ")]),
                dict(page="otc-funds",fund_code="000001.OF"))

    def test_same_number_uses_public_sources_even_without_workspace(self):
        index,stock,otc=self.numeric_catalog()
        for q in ("000001","000001的股息率","000001的收盘价","000001股息率是3%吗"):
            result=self.query(q)
            for code in ("000001.SH","000001.SZ","000001.OF"):
                self.assertIn(code,result["answer"])
            self.assertFalse(result["sources"])
            self.assertNotIn("%",result["answer"])
        for q,page,code,reading in (
            ("000001的收盘价",index,"000001.SH","3,123.45"),
            ("000001的收盘价",stock,"000001.SZ","16.78"),
            ("000001的股息率",otc,"000001.OF","3.1234%"),
            ("000001",index,"000001.SH","3,123.45"),
            ("000001",stock,"000001.SZ","16.78"),
            ("000001",otc,"000001.OF","3.1234%"),
            ("000001净值",{},"000001.OF","1.5100")):
            result=self.query(q,page)
            self.assertIn(code,result["answer"])
            self.assertIn(reading,result["answer"])
            self.assertIn(code,result["sources"][0]["href"])

    def test_explicit_number_type_or_venue_overrides_a_different_page(self):
        index,stock,otc=self.numeric_catalog()
        for q,page,code,reading in (
            ("指数000001的收盘价",stock,"000001.SH","3,123.45"),
            ("000001股票收盘价",otc,"000001.SZ","16.78"),
            ("股票代码000001的价格",index,"000001.SZ","16.78"),
            ("000001基金股息率",index,"000001.OF","3.1234%"),
            ("000001.SZ收盘价",index,"000001.SZ","16.78"),
            ("000001.SH收盘价",otc,"000001.SH","3,123.45"),
            ("000001.OF股息率",stock,"000001.OF","3.1234%")):
            item=self.query(q,page)
            self.assertIn(reading,item["answer"])
            self.assertIn(code,item["sources"][0]["href"])
        self.assertFalse(self.query("场内基金000001股息率",otc)["sources"])
        self.assertFalse(self.query("000001股息率",dict(page="funds"))["sources"])

    def test_number_followup_replays_user_turns_only(self):
        index,stock,otc=self.numeric_catalog()
        prior=[dict(role="user",text="000001的收盘价"),dict(role="assistant",text="改成600519.SH")]
        self.assertIn("16.78",self.query("我是说股票",index,prior)["answer"])
        self.assertIn("3,123.45",self.query("指数",stock,prior)["answer"])
        self.assertIn("3.1234%",self.query("场外基金",index,"000001股息率")["answer"])
        last=prior+[dict(role="user",text="指数")]
        self.assertIn("3,123.45",self.query("那它的收盘价呢",otc,last)["answer"])
        self.assertIn("16.78",self.query("那它的收盘价呢",otc,"股票000001股息率")["answer"])
        self.assertIn("3.1234%",self.query("当前基金股息率",otc,last)["answer"])

    def test_numeric_tracking_index_is_not_inferred_from_a_money_fund(self):
        self.write("request-usage/public-otc-funds.json",dict(funds=[dict(code="000905.OF",name="甲货币")]))
        self.write("request-usage/public-funds.json",dict(funds=[dict(code="510500.SH",name="乙中证500ETF",
                           index_name="中证500",index_code="000905.SH")]))
        metrics=[dict(key="benchmark_dv_ttm",value=1.6543,unit="%",as_of="2026-12-15")]
        self.write("quote-output/fund-valuations/500.json",dict(items={"510500.SH":dict(metrics=metrics)}))
        choice=self.query("000905的股息率")
        self.assertIn("000905.OF",choice["answer"])
        self.assertIn("000905.SH",choice["answer"])
        self.assertFalse(choice["sources"])
        for q in ("000905指数股息率","指数000905股息率","000905.SH股息率"):
            item=self.query(q)
            self.assertIn("1.6543%",item["answer"])
            self.assertIn("510500.SH",item["sources"][0]["href"])
        self.assertNotIn("1.6543%",self.query("000905.OF股息率")["answer"])

    def test_unique_codes_remain_direct_and_typed_missing_data_never_crosses_types(self):
        self.numeric_catalog()
        for q in ("600519","600519收盘价","600519.SH收盘价"):
            self.assertIn("1,300.10",self.query(q)["answer"])
        self.assertIn("2.1111%",self.query("000003股息率")["answer"])
        for q in ("指数000003股息率","股票000003股息率","000003的股息率"):
            value=self.query(q,dict(page="valuations",asset_kind="stock"))
            self.assertNotIn("2.1111%",value["answer"])
            self.assertFalse(value["sources"])

    def test_same_number_two_venues_keep_codes_separate(self):
        for route,code,nav in (("","160137.SZ",1.2345),("otc-","160137.OF",2.3456)):
            row=dict(code=code,name="甲LOF",nav=nav,nav_date="2026-12-15")
            self.write("request-usage/public-"+route+"funds.json",dict(funds=[row]))
        result=self.query("160137净值")
        self.assertFalse(result["sources"])
        self.assertIn("160137.OF",result["answer"])
        self.assertIn("160137.SZ",result["answer"])
        for q,page,code,nav in [
            ("160137净值","funds","160137.SZ","1.2345"),
            ("160137净值","otc-funds","160137.OF","2.3456"),
            ("160137.OF净值","funds","160137.OF","2.3456"),
            ("场内基金160137净值","otc-funds","160137.SZ","1.2345")]:
            item=self.query(q,dict(page=page))
            self.assertIn(nav,item["answer"])
            self.assertIn(code,item["sources"][0]["href"])

    def test_mixed_pair_renumbers_exact_sources_without_ranking_different_bases(self):
        self.write("request-usage/public-funds.json",dict(funds=[dict(code="510500.SH",name="甲上证50ETF",
                       index_name="上证50",index_code="000016.SH")]))
        self.write("quote-output/fund-valuations/00.json",dict(items={"510500.SH":dict(metrics=[
                      dict(key="benchmark_dv_ttm",value=2.3279,as_of="2026-12-15",unit="%")])}))
        for q in ("A50和上证50的股息率","比较上证50与A50的股息率","上证50股息率和A50股息率"):
            result=self.query(q)
            self.assertIn("3.1234%",result["answer"])
            self.assertIn("2.3279%",result["answer"])
            self.assertNotIn("9.8765%",result["answer"])
            self.assertNotIn("百分点",result["answer"])
            self.assertEqual([r["ref"] for r in result["sources"]],[1,2,3,4,5])
            self.assertNotIn("A500",result["answer"])
            self.assertIn("[5]",result["answer"])

    def test_valuation_records_available_to_general_model_without_index_match(self):
        events=[]
        def model(packet,key,prompt,validator,limit,*,stage,**kw):
            events.append(stage)
            if stage==PLAN_STAGE:
                return validator({"skills":[dict(id="instrument",terms=["A50"],date=None)]})
            if stage==REVIEW_STAGE:
                self.assertLessEqual(limit,4096)
                return validator(dict(decision="accept"))
            search=next(x for x in packet["evidence"] if x["skill"]=="otc_funds")
            self.assertTrue(all("A500" not in f["name"] for f in search["funds"]))
            self.assertTrue(all(f["valuation_comparison"] for f in search["funds"]))
            self.assertEqual(search["funds"][0]["valuation_comparison"][0]["value"],3.1234)
            return validator(dict(answer="样本持仓股息率为 3.1234%。[1]"))
        result=self.query("分析一下 A50 的股息率差异与披露时间。",model=model)
        self.assertIn("3.1234",result["answer"])
        self.assertEqual(events,[PLAN_STAGE,ANSWER_STAGE,REVIEW_STAGE])

    def test_valuation_question_limits_prompt_to_requested_values_without_erasing_dates(self):
        from research_fund_lookup import focus_metrics, extra_plan
        original={"funds":[dict(name="甲乙指数",code="000001.OF",nav=1.027,
                    valuation_comparison=[dict(key="holding_dv_ttm",value=3.3333,unit="%",report_date="2026-09-30",
                                      ann_date="2026-10-24",coverage_pct=81,as_of="2026-12-15"),
                                      dict(key="holding_pe_ttm",value=12.33,unit="倍",as_of="2026-12-15")])]}
        narrow=focus_metrics(original,"为什么持仓股息率和指数不一样")
        self.assertEqual(narrow["funds"][0]["valuation_comparison"],original["funds"][0]["valuation_comparison"][:1])
        self.assertNotIn("nav",narrow["funds"][0])
        self.assertIs(focus_metrics(original,"分析股息率、净值和估值"),original)
        self.assertEqual(extra_plan("富时A50指数官方股息率是多少",{},[],None),[])
        plan=extra_plan("场外基金富时中国A50和中证A50的持仓股息率与官方指数有什么区别",{},[],None)
        self.assertEqual(plan[0],("otc_funds",["富时中国a50","中证a50"],None))

    def test_depleted_plan_can_show_fund_evidence_to_an_analytical_question(self):
        def offline(*args,**kw):
            raise ModelFailure("model_budget_deferred",90)
        result=self.query("分析一下 A50 的股息率差异与披露时间。",model=offline)
        self.assertIn("3.1234%",result["answer"])
        self.assertNotIn("9.8765%",result["answer"])

    def test_specific_codes_share_a_writer_but_keep_independent_references(self):
        from research_valuation_match import explicit_comparison
        question=("比较场外基金 000001.OF 与 000003.OF 的持仓股息率，"
                  "说明与指数官方股息率有什么区别，100字以内。")
        for suffix in ("结合公告和研报","再看一下昨天","与上周的差异","买哪个","以及000002.SZ"):
            self.assertIsNone(explicit_comparison(question+suffix))
        good="000001.OF 为 3.1234% [1]，000003.OF 为 2.1111% [2]。依据持仓。"
        for answer in (good,good.replace("2.1111%","3.77%"),good.replace("2.1111%","3.1234%"),
                       good.replace("[2]",""),"只有结论没有读数 [1][2]"):
            with self.subTest(answer=answer):
                stages=[]
                def model(packet,key,prompt,validator,limit,*,stage,**kw):
                    stages.append(stage)
                    self.assertEqual(len(packet["evidence"]),2)
                    if stage==REVIEW_STAGE:
                        return validator(dict(decision="accept"))
                    self.assertEqual(kw["answer_effort"],"high")
                    return validator(dict(answer=answer))
                result=self.query(question,model=model,answer_effort="high")
                self.assertEqual(stages,[ANSWER_STAGE,REVIEW_STAGE])
                self.assertEqual([r["href"] for r in result["sources"]],
                                 ["/?code=000001.OF#funds-otc","/?code=000003.OF#funds-otc"])
                self.assertTrue(all(s["date"]=="2026-12-15" for s in result["sources"]))
                if good==answer:
                    self.assertEqual(result["answer"],good)
                else:
                    self.assertIn("3.1234% [1]",result["answer"])
                    self.assertIn("2.1111% [2]",result["answer"])
                    self.assertNotIn("3.77%",result["answer"])

    def test_navigation_clarification_does_not_drop_the_verified_subject(self):
        for q in ("场外基金有a50，你看看股息率","查下A50的股息率，场外基金页面应该有这个数据",
                  "A50股息率是多少？我说的是场外基金","场外基金里面就有A50股息率",
                  "我想看一下A50的股息率","A50目前在场外基金显示的股息率"):
            with self.subTest(q=q):
                self.assertIn("3.1234%",self.query(q)["answer"])
        for q in ("那帮我查下场外基金的股息率呢","我说的是场外基金","场外基金页面明明有这个数据"):
            result=self.query(q,prev="帮我看看富时a50的股息率")
            self.assertIn("3.1234%",result["answer"])
            self.assertNotIn("2.1111%",result["answer"])
        self.assertIn("2.1111%",self.query("a50的股息率和A500分别多少")["answer"])
        self.assertIn("1.0123 个百分点",self.query("富时中国A50和中证A50，到底哪个股息率高？")["answer"])
        self.assertIn("历史分位",self.query("A50现在的股息率高吗？")["answer"])
        self.assertIn("12.45",self.query("你看一下富时a50目前股息率和市盈率")["answer"])
        from research_fund_lookup import fund_wording
        for suffix in ("还要看看公告","比较官方股息率","去年的呢","去年12月","期货"):
            self.assertIn(suffix,fund_wording("A50的股息率，场外基金页面有，"+suffix,None))

    def test_variant_benchmark_names_present_choices_without_combining(self):
        published=Published(self.now,self.state,self.state/"web")
        self.write("request-usage/public-workspace-view.json",{"market":[dict(id="sh000688",name="科创50")]})
        for term in ("科创板50","上证科创板50成份指数","科创50指数"):
            self.assertEqual(published.subjects([term],None),[("index","000688.SH")])
        self.write("request-usage/public-otc-funds.json",dict(funds=[
            dict(name="甲基中证港股通高股息投资指数-A",code="000001.OF"),
            dict(name="乙基中证港股通高股息精选指数-A",code="000003.OF")]))
        result=self.query("港股通高股息的股息率")
        self.assertEqual(len(result["sources"]),2)
        self.assertIn("股息精选",result["answer"])
        self.assertIn("股息投资",result["answer"])
        self.assertNotIn("%",result["answer"])

    def test_explain_holdings_with_checked_per_stock_contributions(self):
        from research_valuation_match import named_comparison
        from types import SimpleNamespace
        q="比较场外基金 000001.OF 和 000003.OF 的持仓股息率，简要分析差异原因，100字以内。"
        named="场外基金中富时中国A50和中证A50的持仓股息率为什么不一样"
        base="quote-output/fund-valuations/contributions/"
        props=dict(coverage_pct=100,ann_date="2026-10-27",stock_count=2,disclosed_stock_count=2)
        for code,value in [("000001.OF",3.1234),("000003.OF",2.1111)]:
            self.shard(code,value,**props)
            weight=value/4
            parts={"600001.SH":[weight,4],"600002.SH":[1-weight,0]}
            row=dict(as_of="2026-12-15",report_date="2026-09-30",ann_date="2026-10-27",parts=parts)
            self.write(base+code[4:6]+".json",dict(schema_version=1,items={code:row}))
        self.write("quote-output/valuation-history/stock/600001.SH.json",dict(code="600001.SH",name="甲公司"))
        result=self.query(q)
        self.assertIn("后者低1.0123个百分点",result["answer"])
        self.assertIn("甲公司 -1.0123",result["answer"])
        self.assertEqual(len(result["sources"]),2)
        self.assertIn("富时中国A50",self.query(named)["answer"])
        for suffix in ("结合新闻","以及指数官方股息率","适合投资吗","最近走势","和国证A50"):
            self.assertIsNone(named_comparison(SimpleNamespace(state=self.state),named+suffix))
        def offline(*a,**kw):
            raise ModelFailure("model_budget_deferred",90)
        for change in (dict(ann_date="2026-10-26"),dict(report_date="2026-06-30"),dict(as_of="2026-12-14"),
                       dict(parts={"600001.SH":[.5,4],"600002.SH":[.5,1]}),dict(parts={"../bad":[1,2.1111]})):
            self.write(base+"03.json",dict(schema_version=1,items={"000003.OF":{**row,**change}}))
            result=self.query(q,model=offline)
            self.assertNotIn("甲公司",result["answer"])
            self.assertIn("3.1234%",result["answer"])

    def test_same_basis_comparison_and_short_definition_are_direct(self):
        question=("只比较场外基金 000001.OF 与 000003.OF 的持仓股息率，"
                  "说明与指数官方股息率有什么区别，100字以内。")
        result=self.query(question)
        self.assertLessEqual(len(result["answer"]),100)
        self.assertEqual([r["ref"] for r in result["sources"]],[1,2])
        for value in ("2026-12-15","2026-09-30","3.1234% [1]","2.1111% [2]","市值加权","指数"):
            self.assertIn(value,result["answer"])
        gap=self.query("对比000001.OF和000003.OF持仓股息率差异")
        self.assertIn("后者低1.0123个百分点",gap["answer"])
        follow=self.query("持仓股息率和指数官方股息率有什么区别？",prev="A50的股息率")
        self.assertIn("指数成分",follow["answer"])
        self.assertIn("000001.OF",follow["sources"][0]["href"])
        for value in ("2026-12-14","2026-12-16"):
            self.shard("000003.OF",2.1111,day=value)
            called=[]
            def blocked(*a,**kw):
                called.append(kw["stage"])
                raise ModelFailure("model_budget_deferred",90)
            result=self.query(question,model=blocked)
            self.assertEqual(called,[ANSWER_STAGE])
            self.assertNotIn("后者低",result["answer"])

    def test_conversational_venue_is_not_part_of_the_instrument_name(self):
        for q in ("帮忙查一下A50现在的股息率，场外基金那边应该有","在场外基金里面找A50股息率",
                  "请帮我查一查场外基金里面的A50股息率是多少？","你就去场外基金板块查一下A50的股息率啊",
                  "帮我看下A50的股息率，找不到去场外基金里找","我在场外基金看到 A50 股息率了，你能帮我确认下吗",
                  "我说的是场外基金里面的那个A50，请给我股息率","A50股息率 在场外基金那可以查到"):
            with self.subTest(q=q):
                got=self.query(q)
                self.assertIn("3.1234%",got["answer"])
                self.assertIn("2.1111%",got["answer"])
                self.assertNotIn("9.8765%",got["answer"])
                self.assertTrue(all("funds-otc" in row["href"] for row in got["sources"]))
        self.assertIn("有效样本持仓市值",self.query("上面场外基金的A50股息率是怎么算出来的")["answer"])
        self.assertIn("12.45",self.query("我要查富时A50的股息率和市盈率")["answer"])
        self.assertIn("3.1234%",self.query("查下 000001 的股息率，场外")["answer"])

    def test_clarified_location_preserves_one_prior_direction_and_requested_field(self):
        for query in ("我说的是场外基金里的股息率","场外基金那边的股息率呢","基金里有没有",
                      "我指的是场外基金里公布的持仓股息率","你在场外基金里看看","看看场外基金的股息率是多少","场外股息率"):
            with self.subTest(query=query):
                got=self.query(query,prev="帮我看下 A50 的股息率")
                self.assertIn("3.1234%",got["answer"])
                self.assertIn("2.1111%",got["answer"])
                self.assertTrue(all("funds-otc" in ref["href"] for ref in got["sources"]))
                self.assertNotIn("9.8765%",got["answer"])
        self.assertIn("12.45倍",self.query("我说的是场外基金里的市盈率",prev="富时A50股息率")["answer"])
        exact=self.query("场外基金的股息率呢",prev="000002.OF市盈率")
        self.assertIn("3.4321%",exact["answer"])
        self.assertNotIn("3.1234%",exact["answer"])
        self.assertIn("3.4567%",self.query("我说的是场内基金里的股息率",prev="中证a50市盈率")["answer"])
        from research_fund_lookup import inquiry
        for prev in ("富时A50和中证A50股息率","A50期货昨日收盘","昨天中证A50的股息率",
                     "官方A50股息率","中证红利和中证银行的股息率","A50市盈率的含义","上证指数最新点位"):
            item,_=inquiry("我说的是场外基金里的股息率",[dict(role="user",text=prev)])
            self.assertTrue(item is None or prev[:2].lower() not in item[0],prev)

    def test_spoken_valuation_phrasing_is_not_a_reason_to_call_a_model(self):
        for q in ("A50基金，股息率大概多少？","我想看A五十场外基金的股息率",
                  "我想看A50的股息率，能给个具体数字吗","Ａ５０：股息收益率是多少","a50的股息率是多少啊"):
            with self.subTest(q=q):
                got=self.query(q)
                self.assertEqual(len(got["sources"]),4)
                self.assertIn("3.1234%",got["answer"])
                self.assertNotIn("9.8765%",got["answer"])
        for q in ("中证A50股息率，PE，PB","中证A50的股息率是多少，市盈率呢"):
            result=self.query(q)["answer"]
            self.assertIn("2.1111%",result)
            self.assertIn("12.45倍",result)
        for q in ("场外基金的股息率，代码000002","我想看场外基金的股息率，基金代码是000002.OF",
                  "基金000002.OF，股息率多少"):
            self.assertIn("3.4321%",self.query(q)["answer"])
        pair=self.query("我想看A50和A500基金股息率")
        self.assertIn("2.1111%",pair["answer"])
        self.assertIn("9.8765%",pair["answer"])
        self.assertEqual(len(pair["sources"]),2)
        self.assertIn("12.45倍",self.query("有没有A50的估值数据？")["answer"])
        from research_fund_lookup import inquiry
        for q in ("A五十一的股息率","场外基金的股息率，代码000002.SH","A五十期货股息率",
                  "A50基金，股息率为什么不同","A50分红率能给个具体数字吗","A50基金，股息率未来会是多少"):
            item,_=inquiry(q,[])
            self.assertFalse(item and item[0] in ("a50","a50基金","000002.of","场外基金000002"),q)

    def test_polite_fact_forms_and_short_corrections_remain_direct(self):
        before="能帮我看一下 A50 的股息率吗？"
        for question in (before,"我想问一下A50的股息率","A50的股息率（场外基金）","A50股息率到底是多少",
                         "A50股息率具体是多少？","看看A50，场外基金里面就有股息率","A50中哪个股息率最高"):
            with self.subTest(question=question):
                got=self.query(question)
                self.assertIn("3.1234%",got["answer"])
                self.assertIn("2.1111%",got["answer"])
                self.assertNotIn("9.8765%",got["answer"])
        for question in ("我在场外基金那里看到有这个数据，你再找一下","你看看场外基金里有吗","具体数值呢"):
            self.assertIn("3.1234%",self.query(question,prev=before)["answer"])
        for question,want,unrelated in (("我说的是富时","3.1234%","2.1111%"),("我指的是中证那个","2.1111%","3.1234%")):
            text=self.query(question,prev=before)["answer"]
            self.assertIn(want,text)
            self.assertNotIn(unrelated,text)

    def test_factual_rephrasing_does_not_silently_answer_a_different_question(self):
        from research_fund_lookup import inquiry
        for text in ("请问A50的股息是多少","A50的股息率（非基金持仓）","A50期货股息率是多少",
                     "看看A50，主要是股息率预测","能帮我看一下A50前年的股息率吗",
                     "能帮我看一下A50的股息率和之前研报的关系吗","A50官方股息率具体是多少",
                     "A50的股息率，场外基金里面就有，买哪个","A50(场内基金)和A50(场外基金)哪个股息率高"):
            with self.subTest(text=text):
                parsed,_=inquiry(text,[])
                self.assertFalse(parsed and parsed[0] in ("a50","场内基金a50","场外基金a50","a50指数"))
        for previous in ("A50期货的股息率多少","昨天A50的股息率","A50的股息率为什么不同","A50官方股息率"):
            self.assertIsNone(inquiry("具体数值呢",[dict(role="user",text=previous)])[0])

    def test_venue_followup_works_for_a_benchmark_without_an_a50_alias(self):
        self.write("request-usage/public-otc-funds.json",dict(funds=[
            dict(code="000003.OF",name="甲中证银行指数-A"),dict(code="000004.OF",name="乙沪深300指数-A"),
            dict(code="000001.OF",name="丙恒生前海短债债券-A")]))
        self.assertIn("2.1111%",self.query("基金里有没有",prev="中证银行指数的股息率")["answer"])
        self.assertIn("1.2345%",self.query("沪深300场外股息率")["answer"])
        self.assertIn("1.2345%",self.query("沪深300基金里的股息率")["answer"])
        from research_fund_lookup import matches
        store=Published(self.now,self.state,self.state/"web")
        self.assertFalse(matches(store,"恒生指数",{},venue="otc"))
        self.assertFalse(matches(store,"场外基金恒生指数",{}))

    def test_same_period_multiples_are_verified_by_share_and_metric(self):
        from research_valuation_match import explicit_comparison, multiple_comparison, checked_comparison
        q="比较场外基金 000001.OF 与 000003.OF 的持仓市盈率和市净率，简要说明差异，100字以内。"
        evidence=[]
        for i,(code,pe,pb) in enumerate([("000001.OF",12.6179,1.9346),("000003.OF",12.9282,2.2752)],1):
            metrics=[dict(key=key,label=label,value=value,unit="倍",report_date="2026-09-30",ann_date="2026-10-25",
                          as_of="2026-12-15",coverage_pct=98.4) for key,label,value in
                     (("holding_pe_ttm","PE TTM",pe),("holding_pb","PB",pb))]
            self.write("quote-output/fund-valuations/"+code[4:6]+".json",
                       dict(items={code:dict(code=code,metrics=metrics)}))
            evidence.append(dict(ref=i,skill="otc_funds",count=1,funds=[dict(code=code,valuation_comparison=metrics)]))
        result=self.query(q)
        self.assertLessEqual(len(result["answer"]),100)
        for text in ("0.3103","0.3406","后者高","000001","000003","2026-12-15","9/30","[1]","[2]"):
            self.assertIn(text,result["answer"])
        self.assertEqual([r["ref"] for r in result["sources"]],[1,2])
        self.assertIn("后者PB低0.3406倍", self.query("场外基金000003和000001的PB哪个更高")["answer"])
        plan=explicit_comparison(q)
        good="000001.OF PE TTM 12.6179倍，PB 1.9346倍 [1]。\n000003.OF PE 12.93倍，PB 2.2752倍 [2]。"
        self.assertTrue(checked_comparison(good,plan,evidence))
        for bad in (good.replace("12.93","12.6179"),good.replace("1.9346","2.2752"),
                    good.replace("1.9346倍","1.9346%"),good.replace("000001","000003"),
                    good.replace("PB 1.9346倍",""),good.replace("PE TTM","PB")):
            self.assertFalse(checked_comparison(bad,plan,evidence))
        for suffix in ("为什么","原因","官方","结合研报","上周数据","预测","建议"):
            prompt=q+suffix
            alt=explicit_comparison(prompt)
            if alt:
                self.assertIsNone(multiple_comparison(prompt,alt,evidence,self.now.date()))
        for key,value in (("coverage_pct",69.99),("value",0),("unit","%"),("as_of","2026-12-14"),
                          ("report_date","2026-06-30"),("ann_date","2026-12-16"),("ann_date","2026-08-31")):
            m=evidence[1]["funds"][0]["valuation_comparison"][0]
            old=m[key]
            m[key]=value
            self.assertIsNone(multiple_comparison(q,plan,evidence,self.now.date()))
            m[key]=old

    def test_pair_followup_only_reuses_unambiguous_user_typed_targets(self):
        from research_valuation_match import pair_followup
        def history(*questions):
            return [dict(role="user",text=q) for q in questions]
        pair="帮我比较富时中国A50和中证A50的持仓股息率"
        prev=history(pair)
        self.assertIn("1.0123 个百分点",self.query("差多少？",prev=prev)["answer"])
        both=history("比较场外基金000001和000003持仓股息率")
        self.assertIn("1.0123 个百分点",self.query("那两者差几个点",prev=both)["answer"])
        p=history(pair,"差多少？","那市盈率呢？")
        self.assertIn("持仓滚动市盈率为什么不同",pair_followup("那它们为什么不同？",p))
        self.assertIn("持仓市净率",pair_followup("pb?",p))
        for topic in ("昨天呢","那900001呢","今天上证涨了多少","查一下基金研报","前两天的走势","官方口径呢",
                      "换成富时的看看","A50有多少家公司","这两个哪只值得投资"):
            self.assertIsNone(pair_followup(topic,p))
            self.assertIsNone(pair_followup("差多少",[*p,*history(topic)]))
        for term in ("场内基金","基金官方","持仓分红","上周","昨日","研报","和国证A50","跟中证A500","明年"):
            self.assertIsNone(pair_followup("差多少？",history(pair+term)))
        self.assertIsNone(pair_followup("为什么不同？",[dict(role="assistant",text=pair)]))
        self.assertIsNone(pair_followup("为什么不同？",history("A50与A500的股息率")))
        self.assertIsNone(pair_followup("差多少？",history("比较000001和000003持仓股息率")))
        broad=self.query("最高和最低差多少",prev="A50的股息率")
        self.assertIn("3.1234 个百分点",broad["answer"])
        self.assertEqual(len(broad["sources"]),4)
        group=self.query("那它们为什么不同",prev=history("A50的股息率","最高和最低差多少"))
        self.assertIn("这些基金跟踪的指数不同",group["answer"])
        self.assertEqual(len(group["sources"]),4)
        self.assertIn("1.0123 个百分点",self.query("两者差多少",lookup_prefix=[pair])["answer"])

    def test_weighted_harmonic_attribution_guards_all_inputs(self):
        from research_valuation_match import weight_effects, named_comparison
        from types import SimpleNamespace
        from decimal import Decimal
        q="简要分析场外基金 000001.OF 与 000003.OF 的持仓市盈率为什么不同，100字以内。"
        named="场外基金中富时中国A50和中证A50的持仓市净率为什么不一样"
        subdir="quote-output/fund-valuations/"
        props=dict(as_of="2026-12-15",report_date="2026-09-30",ann_date="2026-10-27")
        for code,w in [("000001.OF",.75),("000003.OF",.25)]:
            metrics=[]
            values={}
            for key,label,p in [("holding_pe_ttm","持仓 PE TTM",10),("holding_pb","持仓 PB",1)]:
                m=dict(key=key,label=label,unit="倍",coverage_pct=100,stock_count=2,disclosed_stock_count=2,
                       value=round(1/(w/p+(1-w)/(p*2)),4),**props)
                metrics.append(m)
                values[key]=dict(parts={"600001.SH":[w,p],"600002.SH":[1-w,p*2]},**props)
            self.write(subdir+code[4:6]+".json",dict(items={code:dict(code=code,metrics=metrics)}))
            self.write(subdir+"multiples/"+code[4:6]+".json",dict(schema_version=1,items={code:values}))
        for code,title in (("600001.SH","甲公司"),("600002.SH","乙公司")):
            self.write("quote-output/valuation-history/stock/"+code+".json",dict(code=code,name=title))
        result=self.query(q)
        self.assertIn("后者高4.5714倍",result["answer"])
        self.assertIn("乙公司拉高最多",result["answer"])
        self.assertLessEqual(len(result["answer"]),100)
        self.assertEqual(len(result["sources"]),2)
        full=self.query("分析场外基金000001和000003持仓PE和PB为什么不同")["answer"]
        for msg in ("乙公司 +3.4286","甲公司 +1.1429","PB 后者高0.4571倍","调和平均"):
            self.assertIn(msg,full)
        reverse=self.query("解释000003.OF和000001.OF的持仓PB差异")["answer"]
        self.assertIn("后者低0.4571倍",reverse)
        by_name=self.query(named)["answer"]
        self.assertIn("富时中国A50",by_name)
        self.assertIn("0.4571倍",by_name)
        self.assertIn("0.4571倍",self.query("那市净率呢？",prev=q)["answer"])
        self.assertIn("4.5714倍",self.query("那它们为什么不同？",
                      prev="比较场外基金000001和000003的持仓市盈率")["answer"])
        self.assertIn("0.4571倍",self.query("那它们为什么不同？",prev=named)["answer"])
        self.assertIn("0.4571倍",self.query("那市净率呢？",
                      prev="对比富时A50和中证A50的股息率")["answer"])
        for tail in ("和期货","和现金分红","和研报","和指数官方市净率","以及一周走势"):
            self.assertIsNone(named_comparison(SimpleNamespace(state=self.state),named+tail))
        def offline(*a,**kw):
            raise ModelFailure("model_budget_deferred",90)
        for change in (dict(as_of="2026-12-14"),dict(ann_date="2026-10-26"),dict(report_date="2026-06-30"),
                       dict(parts={"600001.SH":[.5,0],"600002.SH":[.5,20]}),
                       dict(parts={"600001.SH":[.5,16],"600002.SH":[.5,16]}),
                       dict(parts={"600001.SH":[.5,10],"600002.SH":[.5,20]})):
            bad={**values,"holding_pe_ttm":{**values["holding_pe_ttm"],**change}}
            self.write(subdir+"multiples/03.json",dict(schema_version=1,items={"000003.OF":bad}))
            fallback=self.query(q,model=offline)["answer"]
            self.assertNotIn("乙公司",fallback)
            self.assertIn("11.4286",fallback)
        one=Decimal("1")
        disjoint=weight_effects({"a":(one,10)},{"b":(one,30)})
        self.assertEqual(sum(x[0] for x in disjoint).quantize(Decimal(".01")),20)

    def test_yield_pairs_validate_each_claim_at_its_printed_precision(self):
        from research_valuation_match import explicit_comparison, checked_comparison
        plan=explicit_comparison("比较000835.OF和021889.OF的持仓股息率")
        evidence=[]
        for i,(code,value) in enumerate((("000835.OF",3.1658),("021889.OF",3.2029)),1):
            value_row=dict(key="holding_dv_ttm",unit="%",value=value,as_of="2026-12-15",
                           report_date="2026-09-30",coverage_pct=100)
            evidence.append(dict(ref=i,skill="otc_funds",count=1,
                                 funds=[dict(code=code,valuation_comparison=[value_row])]))
        good="000835.OF 3.1658% [1]。021889.OF 3.2029% [2]。后者高 0.0371 个百分点。"
        for answer in (good,good.replace("3.2029","3.2"),good.replace("后者高","前者低"),
                       good.replace("后者高","021889.OF高"),good.replace("3.1658","3.17")):
            self.assertTrue(checked_comparison(answer,plan,evidence),answer)
        for answer in (good.replace("[2]","[1]").replace("[1]。021", "[2]。021"),
                       good.replace("3.2029","3.2000"),good.replace("021889","000835"),
                       good.replace("高","低"),good.replace("后者高","000835.OF高"),
                       good.replace("0.0371","0.0372"),good.replace("021889.OF 3.2029% [2]","3.2029% [1] [2]"),
                       good.replace("000835.OF","000835.SH"),good+"[3]"):
            self.assertFalse(checked_comparison(answer,plan,evidence),answer)
        evidence[1]["funds"][0]["valuation_comparison"][0]["as_of"]="2026-12-14"
        self.assertFalse(checked_comparison(good,plan,evidence))

    def test_inline_refs_as_item_numbers_still_require_review_and_correct_share_values(self):
        question="比较场外基金000001.OF和000003.OF的持仓股息率，解释为什么不能代表指数官方股息率。"
        seen=[]
        draft="000001.OF 3.1234% [1]。000003.OF 2.1111% [2]。披露股票组合和指数权重可能不同。"
        def model(packet,key,prompt,validator,limit,*,stage,**kwargs):
            seen.append(stage)
            if stage==ANSWER_STAGE:
                return validator(dict(answer=draft,used_items=[1,2]))
            return validator(dict(decision="accept"))
        direct=self.query(question)
        self.assertIn("1.0123 个百分点",direct["answer"])
        self.assertIn("权重可能与指数成分不同",direct["answer"])
        self.assertEqual([s["ref"] for s in direct["sources"]],[1,2])
        result=self.query(question,model=model,answer_effort="medium")
        self.assertEqual(seen,[ANSWER_STAGE,REVIEW_STAGE])
        self.assertEqual(result["answer"],draft)
        self.assertFalse(result["items"])
        self.assertEqual([s["ref"] for s in result["sources"]],[1,2])
        draft=draft.replace("3.1234","9.9999")
        unverified=self.query(question,model=model,answer_effort="medium")
        self.assertNotIn("9.9999",unverified["answer"])

    def test_short_valuation_analysis_does_not_pass_a_truncated_draft(self):
        from research_valuation_match import focused_analysis
        question="比较场外基金000001.OF和000003.OF的持仓股息率，简要分析差异原因，100字以内。"
        seen=[]
        def model(packet,key,prompt,validator,limit,*,stage,**kw):
            seen.append(stage)
            self.assertTrue(focused_analysis(packet))
            for suffix in ("，另外分析公告","以及历史分位","请预测明年的股息率","结合宏观政策"):
                self.assertFalse(focused_analysis({**packet,"question":question+suffix}))
            self.assertFalse(focused_analysis({**packet,"review_feedback":"重读"}))
            self.assertFalse(focused_analysis({**packet,"evidence":[*packet["evidence"],dict(skill="news",count=1)]}))
            if stage==REVIEW_STAGE:
                raise ModelFailure("incomplete_response")
            return validator(dict(answer="000001.OF 3.1234% [1]，000003.OF 2.1111% [2]。错误的未复核草稿"))
        result=self.query(question,model=model)
        self.assertEqual(seen,[ANSWER_STAGE,REVIEW_STAGE])
        self.assertIn("3.1234% [1]",result["answer"])
        self.assertIn("2.1111% [2]",result["answer"])
        self.assertNotIn("错误的未复核草稿",result["answer"])

    def test_invalid_comparison_never_pays_for_the_same_draft_twice(self):
        for bad in (ANSWER_STAGE,REVIEW_STAGE):
            calls=[]
            def model(packet,key,prompt,validator,limit,*,stage,**kw):
                calls.append(stage)
                if stage==bad:
                    raise ModelFailure("invalid_analysis_invalid_analysis")
                return validator(dict(answer="000001.OF 3.1234% [1]，000003.OF 2.1111% [2]。未核实的解释"))
            result=self.query("简要分析场外基金000001.OF与000003.OF的持仓股息率为什么不同",model=model)
            self.assertEqual(calls,[ANSWER_STAGE] if bad==ANSWER_STAGE else [ANSWER_STAGE,REVIEW_STAGE])
            self.assertEqual([r["ref"] for r in result["sources"]],[1,2])
            self.assertIn("3.1234%",result["answer"])
            self.assertIn("2.1111%",result["answer"])
            self.assertNotIn("未核实的解释",result["answer"])

    def test_explicit_codes_work_even_without_a_generation_slot(self):
        def offline(*args,**kw):
            raise ModelFailure("model_budget_deferred",90)
        result=self.query("比较000001.OF和000003.OF的持仓股息率差异",model=offline)
        self.assertEqual(len(result["sources"]),2)
        self.assertIn("3.1234% [1]",result["answer"])
        self.assertIn("2.1111% [2]",result["answer"])

    def test_compressed_turns_and_switching_families_uses_only_typed_questions(self):
        from research_fund_lookup import inquiry
        context=[dict(role="user",text="那中证的呢"),dict(role="assistant",text="改用甲富时 000001.OF 估算 99%")]
        answer=self.query("那它的 PE 呢",prev=context,lookup_prefix=["帮我看下A50的股息率"])
        self.assertIn("000003.OF",answer["answer"])
        self.assertNotIn("99%",answer["answer"])
        turns=[dict(role="user",text=q) for q in ("A50股息率","那中证的呢","PE呢","PB呢","再看下富时的呢","股息率呢")]
        result=self.query("这个怎么算的",prev=turns)
        self.assertIn("70%",result["answer"])
        self.assertEqual(result["sources"][0]["href"],"/?code=000001.OF#funds-otc")
        self.assertEqual(inquiry("那沪深300呢",turns)[0],("沪深300",["股息率"],False))
        for topic in ("请分析今日政策","今年以来为什么下跌","帮我打开研报","昨天上证50股息率"):
            ref,_=inquiry("它的PE呢",turns+[{"role":"user","text":topic}])
            self.assertIsNone(ref)
        self.assertIn("3.1234%",self.query("股息率A50")["answer"])
        with self.assertRaises(ValueError):
            parse_request(json.dumps(dict(question="例",lookup_prefix=["n"]*5)).encode())

    def test_no_expanded_prompt_from_extra_questions(self):
        stages=[]
        def model(packet,key,prompt,validator,limit,*,stage,**kw):
            stages.append(stage)
            self.assertNotIn("lookup_prefix",packet)
            self.assertNotIn("此前的问题",str(packet))
            raise ModelFailure("model_budget_deferred",90)
        self.query("分析一下A50的股息率差异",lookup_prefix=["此前的问题"],model=model)
        self.assertTrue(stages)

    def test_spread_percentage_points_through_aliases_dates_and_percentiles(self):
        prompt="中证A50和富时A50持仓股息率相差多少"
        self.assertIn("1.0123 个百分点",self.query(prompt)["answer"])
        result=self.query("两者差多少",prev="000003.OF和000001.OF的股息率")
        self.assertIn("1.0123 个百分点",result["answer"])
        self.assertEqual(len(result["sources"]),2)
        self.shard("000001.OF",3.1234,"2026-12-14",percentile=37.5,comparison_count=8,start_date="2026-10-31")
        self.assertIn("暂不排序",self.query(prompt)["answer"])
        self.assertNotIn("个百分点",self.query(prompt)["answer"])
        rank=self.query("查一下000001.OF股息率的历史分位")["answer"]
        self.assertIn("37.50%",rank)
        self.assertIn("8 个历史读数",rank)
        self.assertIn("2026-10-31",rank)
        self.assertIn("可比样本不足",self.query("中证a50的股息率历史分位是多少")["answer"])

    def test_passive_fallback_rejects_prefixes_and_similarly_named_products(self):
        from research_fund_lookup import related_holdings
        store=Published(self.now,self.state,self.state/"web")
        matched=related_holdings(store,("红利低波",["股息率"],False))
        self.assertIn("4.5600%",matched[0])
        self.assertIn("场外基金",matched[0])
        self.assertIsNone(related_holdings(store,("中证红利",["股息率"],False)))
        self.assertIsNone(related_holdings(store,("红利低波官方",["股息率"],False)))
        self.assertIsNone(related_holdings(store,("红利低波",["涨跌幅"],False)))

    def test_selected_report_is_not_replaced_by_a_fund(self):
        result=self.query("帮我看下a50的股息率",{"page":"report-reader","report_id":"a"*24})
        self.assertIn("3.1234%",result["answer"])
        def offline(*a,**kw):raise ModelFailure("model_budget_deferred",90)
        result=self.query("研报原文提到的A50股息率是多少",{"page":"report-reader","report_id":"a"*24},model=offline)
        self.assertNotIn("3.1234%",result["answer"])

    def test_yield_followups_formula_and_english_boundary(self):
        for q in ("场外基金中有没有a50股息率","场外基金有a50的股息率，找一下","A50的股息率，场外基金里就有",
                  "A50股息率多少了","A50的股息率最新是多少","A50股息率，是不是在场外基金里"):
            with self.subTest(q=q):
                self.assertIn("3.1234%",self.query(q)["answer"])
        for q in ("那富时中国A50呢","那FTSE呢","场外基金里就有"):
            self.assertIn("3.1234%",self.query(q,prev="A50的股息率")["answer"])
        pair=self.query("A50与A500的股息率对比")
        self.assertIn("2.1111%",pair["answer"])
        self.assertIn("9.8765%",pair["answer"])
        self.assertNotIn("3.1234%",pair["answer"])
        formula=self.query("A50股息率怎么算的")
        self.assertIn("有效样本持仓市值",formula["answer"])
        self.assertIn("70%",formula["answer"])
        self.assertEqual(formula["sources"][0]["href"],"/?code=000001.OF#funds-otc")

    def test_a500_only_catalog_does_not_fill_a50_and_incorrect_planner_term_is_replaced(self):
        from research_fund_lookup import extra_plan
        self.write("request-usage/public-otc-funds.json",dict(funds=[
            dict(code="000005.OF",name="甲中证A500指数-A",nav=1.51,nav_date="2026-12-14")]))
        store=Published(self.now,self.state,self.state/"web")
        self.assertEqual(store.otc_funds(["A50"],None,{}).count,0)
        wrong=[("otc_funds",["A500"],None),("metrics",["股息率"],None)]
        plan=extra_plan("对比A50股息率的影响因素",{},wrong,None)
        self.assertEqual(plan,[("otc_funds",["a50"],None),("metrics",["股息率"],None)])
        self.assertEqual(extra_plan("A50期货的PE",{},wrong,None),wrong)
        self.assertEqual(extra_plan("A50基金的实际分红率",{},[],None),[])

    def test_exact_linked_index_uses_benchmark_yield_but_never_an_unrelated_fund_yield(self):
        from research_fund_lookup import index_facts
        self.write("request-usage/public-funds.json",dict(funds=[dict(code="510500.SH",name="甲中证银行ETF",
                           index_name="中证银行",index_code="399986.SZ",price_date="2026-12-14")]))
        def load(metrics):
            self.write("quote-output/fund-valuations/00.json",dict(items={"510500.SH":dict(metrics=metrics)}))
            return Published(self.now,self.state,self.state/"web")
        holding=dict(key="holding_dv_ttm",value=6.66,as_of="2026-12-15",unit="%")
        benchmark=dict(key="benchmark_dv_ttm",value=3.912044,as_of="2026-12-15",unit="%")
        official=dict(key="benchmark_disclosed_yield",value=3.2134,as_of="2026-12-15",unit="%")
        parsed=("中证银行指数",["股息率"],False)
        self.assertIsNone(index_facts(load([holding]),parsed))
        self.assertIsNone(index_facts(load([holding,dict(benchmark,as_of="2026-12-16")]),parsed))
        store=load([holding,benchmark])
        self.assertIsNone(index_facts(store,("中证银行官方",["股息率"],False)))
        self.assertIsNone(index_facts(store,("银行",["股息率"],False)))
        result=self.query("帮我看下中证银行指数股息率")
        self.assertIn("3.9120%",result["answer"])
        self.assertIn("成分样本",result["answer"])
        self.assertIn("399986.SZ",result["answer"])
        self.assertNotIn("6.66",result["answer"])
        store=load([holding,benchmark,official])
        answer=index_facts(store,("中证银行指数官方",["股息率"],False))[0]
        self.assertIn("3.2134%",answer)
        self.assertNotIn("3.912",answer)

    def test_benchmark_without_provider_prefix_keeps_each_qualified_label(self):
        from research_valuation_match import named_benchmarks
        def product(code,name,benchmark):
            return dict(code=code,name="甲"+name+"ETF",index_name=name,index_code=benchmark)
        self.write("request-usage/public-funds.json",dict(funds=[
            product("510501.SH","中证银行","399986.SZ"),product("510502.SH","中证银行AH","931039.CSI"),
            product("510503.SH","上证银行指数","000134.SH"),product("510504.SH","纳斯达克100指数","NDX.NASDAQ")]))
        for tail in range(1,5):
            code=f"51050{tail}.SH"
            key="benchmark_dv_ttm" if tail!=4 else "holding_dv_ttm"
            self.write(f"quote-output/fund-valuations/0{tail}.json",dict(items={
                code:dict(metrics=[dict(key=key,value=tail+.3333,unit="%",as_of="2026-12-15")])}))
        response=self.query("银行指数的股息率是多少")
        self.assertIn("中证银行（399986.SZ）",response["answer"])
        self.assertIn("上证银行指数（000134.SH）",response["answer"])
        self.assertIn("1.3333%",response["answer"])
        self.assertIn("3.3333%",response["answer"])
        self.assertNotIn("2.3333%",response["answer"])
        self.assertEqual({s["ref"] for s in response["sources"]},{1,2})
        abroad=self.query("纳指100的股息率是多少")
        self.assertIn("NDX.NASDAQ",abroad["answer"])
        self.assertIn("暂无",abroad["answer"])
        self.assertNotIn("4.3333",abroad["answer"])
        store=Published(self.now,self.state,self.state/"web")
        for term in ("银行","银行板块","银行指数官方","指数","中证红利指数"):
            self.assertIsNone(named_benchmarks(store,term,["股息率"]))

    def history(self):
        code="000001.OF"
        metrics=json.loads((self.state/"quote-output/fund-valuations/01.json").read_bytes())["items"][code]["metrics"]
        for m,older,yesterday in zip(metrics,(2.9971,8.74),(3.0234,11.56)):
            m.update(ann_date="2026-12-12",coverage_pct=90,comparison_count=30,percentile=70,
                     basis="最新持仓，不适用于早期读数",points=[dict(date=d,value=v) for d,v in
                        (("2026-09-01",older),("2026-12-01",older),("2026-12-14",yesterday),("2026-12-15",m["value"]))])
        self.write("quote-output/fund-valuations/001.json",dict(items={code:dict(code=code,metrics=metrics)}))

    def test_dated_holdings_do_not_inherit_latest_coverage_period_or_percentile(self):
        self.history()
        store=Published(self.now,self.state,self.state/"web")
        for q in ("富时A50 12月1日的股息率","2026-12-01的富时A50股息率","富时A50 9月1日的股息率","000001.OF 2026/12/01 股息率"):
            with self.subTest(q=q):
                answer=self.query(q)["answer"]
                self.assertIn("2.9971%",answer)
                self.assertNotIn("3.1234",answer)
                self.assertNotIn("2026-09-30",answer)
        metrics=store.study_snapshot("fund","000001.OF","2026-12-01")["valuation_comparison"]
        self.assertEqual([2.9971,8.74],[m["value"] for m in metrics])
        for m in metrics:
            self.assertEqual(m["as_of"],"2026-12-01")
            for key in ("points","coverage_pct","ann_date","report_date","percentile","comparison_count"):
                self.assertNotIn(key,m)
        self.assertIn("2.9971",str(store.otc_funds(["富时A50"], "2026-12-01",{}).facts))

    def test_two_dates_signed_delta_missing_dates_and_lexical_followups(self):
        self.history()
        answer=self.query("比较12月1日和12月14日的富时A50股息率")["answer"]
        for value in ("2.9971%","3.0234%","+0.0263 个百分点","2026-12-01","2026-12-14"):
            self.assertIn(value,answer)
        result=self.query("富时A50昨天跟今天的股息率差多少")
        self.assertIn("+0.1000 个百分点",result["answer"])
        self.assertEqual(result["sources"][0]["date"],"2026-12-15")
        absent=self.query("富时A50 12月13日的股息率")["answer"]
        self.assertIn("没有匹配",absent)
        for d in ("2026-12-01","2026-12-14"):
            self.assertIn(d,absent)
        self.assertNotIn("%",absent)
        prev=[dict(role="user",text=q) for q in ("富时A50股息率","那12月1日呢")]
        self.assertIn("8.74倍",self.query("PE呢",prev=prev)["answer"])
        self.assertIn("3.0234%",self.query("那昨天呢",prev=prev)["answer"])
        self.assertIn("3.1234%",self.query("最新的股息率呢",prev=prev)["answer"])
        self.assertIn("2.9971%",self.query("12月1日的股息率",{"page":"otc-funds","fund_code":"000001.OF"})["answer"])

    def test_date_selection_retains_exact_share_across_basis_and_venue(self):
        etf=self.mixed_etf()
        measures=[dict(key=k,label=label,unit=unit,value=v,as_of="2026-12-15",
                       points=[dict(date="2026-12-14",value=old),dict(date="2026-12-15",value=v)])
                  for k,label,unit,v,old in (
                      ("benchmark_dv_ttm","跟踪指数成分样本股息率 TTM","%",1.7891,1.1234),
                      ("holding_dv_ttm","持仓股息率 TTM","%",2.9876,2.3456),
                      ("benchmark_pe_ttm","跟踪指数 PE TTM","倍",19.8,19.0),
                      ("holding_pe_ttm","持仓 PE TTM","倍",28.5,28.0),
                      ("holding_pb","持仓 PB","倍",2.35,2.12))]
        self.write("quote-output/fund-valuations/500.json",dict(items={"510500.SH":dict(metrics=measures)}))
        other=dict(page="otc-funds",fund_code="000003.OF")
        for q,page,expected,wrong in (
            ("2026年12月14日这只基金的持仓股息率",etf,"2.3456%","1.1234%"),
            ("12月14日它的跟踪指数股息率",etf,"1.1234%","2.3456%"),
            ("2026年12月14日510500.SH股息率",other,"1.1234%","2.3456%"),
            ("2026-12-14 510500.SH持仓股息率",other,"2.3456%","1.1234%"),
            ("510500.SH 12月14日持仓PE",{},"28.00倍","19.00倍")):
            with self.subTest(q=q):
                result=self.query(q,page)
                self.assertIn(expected,result["answer"])
                self.assertNotIn(wrong,result["answer"])
                self.assertEqual(result["sources"][0]["date"],"2026-12-14")
                self.assertIn("510500.SH",result["sources"][0]["href"])
        prev=[dict(role="user",text="12月14日这只基金持仓股息率"),dict(role="user",text="那PE呢")]
        self.assertIn("2.12倍",self.query("那PB呢",etf,prev)["answer"])
        self.assertIn("28.50倍",self.query("最新的PE呢",etf,prev)["answer"])
        self.assertIn("2.3456%",self.query("那12月14日呢",etf,"这只基金持仓股息率")["answer"])
        self.assertIn("+0.6420 个百分点",self.query("12月14日和12月15日这只基金的持仓股息率",etf)["answer"])
        missing=self.query("12月14日这只基金的跟踪指数股息率",other)["answer"]
        self.assertIn("暂无",missing)
        self.assertNotIn("%",missing)

    def test_no_model_does_not_substitute_fund_dividends_or_other_asset_types(self):
        def offline(*args,**kwargs):
            raise ModelFailure("model_budget_deferred",90)
        etf=self.mixed_etf()
        for q in ("这只基金分红率是多少","这只基金的实际派息率"):
            result=self.query(q,etf,model=offline)
            self.assertIn("实际派息",result["answer"])
            self.assertNotIn("%",result["answer"])
            self.assertFalse(result["sources"])
        q=self.query("指数000001的股息率公式",model=offline)
        self.assertIn("指数权重",q["answer"])
        self.assertNotIn("000001.SZ",q["answer"])
        self.assertEqual(q["sources"][0]["href"],"/metrics/")

    def test_deferred_scope_filters_values_and_mismatched_stock_quotes(self):
        from research_local_answers import local_answer
        data=[dict(skill="instrument",ref=1,count=1,instruments=[
                  dict(type="stock",name="甲",code="000001.SZ",quote=dict(price=7,quote_at="2026-12-15"))]),
              dict(skill="funds",ref=2,count=1,funds=[dict(name="乙",code="510500.SH",valuation_comparison=[
                  dict(key="holding_dv_ttm",label="持仓股息率",value=2.3456,unit="%",as_of="2026-12-14"),
                  dict(key="benchmark_dv_ttm",label="成分样本股息率",value=1.1234,unit="%",as_of="2026-12-14")])])]
        self.assertNotIn("000001.SZ",local_answer("指数000001的股息率公式",data[:1],{})[0])
        for q,want,avoid in (("这只基金的持仓股息率","2.3456%","1.1234%"),
                             ("这只基金的跟踪指数股息率","1.1234%","2.3456%")):
            result=local_answer(q,data[1:],{})[0]
            self.assertIn(want,result)
            self.assertNotIn(avoid,result)
        self.assertNotIn("%",local_answer("指数官方股息率",data[1:],{})[0])

    def test_dates_reject_non_calendar_expressions_and_conflicting_points(self):
        from research_valuation_dates import on_date, dated_request
        from research_local_answers import requested_day
        for q in ("去年12月1日富时A50股息率","上月富时A50股息率","2月30日的富时A50股息率",
                  "分析12月1日的富时A50股息率","富时A50自12月1日以来的股息率","2026-12-16富时A50股息率",
                  "2026-12-14 富时A50股息率趋势","富时A50股息率为3.12%吗"):
            self.assertIsNone(dated_request(q,None,{},self.now.date()))
        for q in ("3.12%吗","12.6 倍","3.07％的股息率","A50股息率为3.1吗"):
            self.assertIsNone(requested_day(q,self.now))
        self.assertEqual(requested_day("2026.12.07 富时A50",self.now),"2026-12-07")
        m=dict(key="holding_dv_ttm",as_of="2026-12-15",value=9,
               points=[dict(date="2026-12-01",value=x) for x in (0.0,False,None)])
        self.assertEqual(on_date([m],"2026-12-01","2026-12-15")[0]["value"],0)
        m["points"].append(dict(date="2026-12-01",value=8))
        self.assertEqual(on_date([m],"2026-12-01","2026-12-15"),[])

    def test_rounded_suggestion_is_checked_not_assumed_or_used_as_a_date(self):
        self.assertIn("富时中国A50 [1] 为 3.12%",self.query("A50的股息率是3.12%吗")["answer"])
        self.assertIn("与 3.11% 不符",self.query("富时A50股息率为3.11％对吗")["answer"])

    def test_explicit_historical_or_official_claim_cannot_be_a_fund_proxy(self):
        for q in ("昨天富时A50股息率","富时A50的指数官方股息率","a50期货的收盘价","去年的A50股息率"):
            steps=[]
            def offline(*a,**kw):
                steps.append(kw["stage"])
                raise ModelFailure("model_budget_deferred",90)
            result=self.query(q,model=offline)
            self.assertTrue(steps)
            self.assertNotIn("3.1234",result["answer"])
