"""End-to-end guardrails for per-turn computations, follow-ups and review cost."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch
from statistics import correlation, mean
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy"/"tencent-preview"))
from pipeline.calendar import shanghai_now
from pipeline import minimax_news as transport
from pipeline.minimax_prompts import PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE
from research_assistant import chat, parse_request, validate_answer
from research_assistant_skills import Published
from research_toolbox import Toolbox, TOOLS
import research_series as series
import research_flows as flows
import research_windows as windows
import research_native as native
import research_quant as quant
import research_calculations as calc

MONTH=dict(subject="沪深",metric="extra",window="近一个月")
INDEX=dict(subject="上证指数",metric="change_pct",window="近一个月")
Q="近一个月沪深超大单净流入和净流出的交易日分组，上证指数平均涨跌幅及上涨比例分别是多少？"
EX="如果去掉净流入最多的那一天呢？剩下的合计和日均是怎样的？"
SECRET="private_not_to_save"


def functions(*pairs):
    return {"_function_reply":{"role":"assistant","content":"","reasoning_content":SECRET,
            "tool_calls":[{"type":"function","id":"t"+str(i),"function":{"name":name,"arguments":json.dumps(args,ensure_ascii=False)}}
                          for i,(name,args) in enumerate(pairs)]}}


def reply(text):
    return {"answer":text,"used_items":[]}


class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=shanghai_now(datetime(2026,12,24,17,0))
        self.days=list(windows.window("近一个月",self.now).dates)
        self.x=[1]*len(self.days)
        self.x[0],self.x[2],self.x[7]=6,-9,-2
        self.y=[2 if v>0 else -1 for v in self.x]
        self.book=dict(date=self.days[-1],schema_version=1,currency="CNY",source=flows.SOURCE,
                       columns=list(flows.KEYS),history=[
                           [d,v*10**8,v*10**8,0,-v*10**8,0] for d,v in zip(self.days,self.x)])
        self.write("capital-flows/order-history.json",self.book)
        self.write("capital-flows/intraday.json",dict(self.book,closing="net",snapshot={},points=[],history=self.book["history"][-1:]))
        self.chart={"kind":"index","code":"000001.SH","fields":["date","close","change_pct","pe_ttm"],
                    "rows":[[d,100+i,y,13+i/10] for i,(d,y) in enumerate(zip(self.days,self.y))]}
        self.write("cycles/index/000001.SH.json",self.chart)
        self.events=[]
        self.calls=[]
        self.saved=[]

    def write(self,name,obj):
        file=self.root/"quote-output"/name
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text(json.dumps(obj),encoding="utf-8")

    def store(self,now):
        return Published(now,self.root,self.root/"site")

    def box(self,q=Q):
        return Toolbox(self.store(self.now),{"page":"overview"},q,lambda *a,**k:None,monotonic()+40)

    def ask(self,q,responses,previous=None,**extra):
        sequence=iter(responses)
        def model(packet,key,prompt,validator,limit,*,stage,**options):
            self.calls.append((stage,options,packet))
            result=next(sequence,None)
            if result is None:
                self.fail(f"unnecessary call {stage}")
            if isinstance(result,Exception):
                raise result
            return result if "_function_reply" in result else validator(result)
        model.native_tools=True
        history=[{"role":"user","text":previous},{"role":"assistant","text":"旧日期、旧计算不要沿用"}] if previous else []
        p=parse_request(json.dumps({"question":q,"history":history,"page_context":{"page":"overview"},**extra}))
        chat(p,None,lambda kind,**v:self.events.append((kind,v)),now=self.now,snapshots=self.store,
             model=model,save=lambda *v:self.saved.append(v))
        self.assertEqual(self.events[-1][0],"answer")
        self.assertEqual(len(self.saved),1)
        self.assertNotIn(SECRET,str((self.events,self.saved)))
        self.assertNotIn("tool_call",str(self.saved))
        return self.events[-1][1]

    def test_direct_month_uses_no_model(self):
        r=self.ask("超大单近一个月的情况如何",[])
        self.assertIn("14.00",r["answer"])
        self.assertIn("22 个交易日",r["answer"])
        self.assertEqual(len(r["sources"]),1)
        v=r["progress"]["visuals"]
        self.assertEqual(v["layout"],"flow")
        self.assertEqual([p[1] for p in v["charts"][0]["points"]],self.x)

    def test_unanswered_named_asset_survives_native_fallback(self):
        q="分析近一个月上证指数、无此指数的市盈率和变化原因"
        result=self.ask(q,[functions(("read_series",dict(INDEX,metric="pe")),
                                      ("resolve_asset",dict(subject="无此指数"))),
                           transport.ModelFailure("assistant_timeout",0)])
        self.assertIn("无此指数",result["answer"])
        self.assertIn("未匹配",result["answer"])
        self.assertEqual(len(result["sources"]),1)
        self.assertEqual(result["progress"]["visuals"]["charts"][0]["code"],"000001.SH")

    def test_incomplete_month_uses_subtotal(self):
        self.book["history"].pop(4)
        self.write("capital-flows/order-history.json",self.book)
        b=self.box()
        r=b.execute("read_series",MONTH)
        self.assertEqual((r["observed"],r["expected"],r["missing_dates"]),(21,22,[self.days[4]]))
        self.assertEqual(r["stats"]["net"],13)
        self.assertAlmostEqual(r["stats"]["mean"],round(13/21,6))
        self.assertFalse(r["stats"]["streak"]["up"][1]<=self.days[4]<=r["stats"]["streak"]["up"][2])
        self.assertIn("已知小计",quant.partial(b,{"question":"超大单"})["answer"])

    def test_aliases_and_defaults_share_one_actual_read(self):
        b=self.box()
        with patch.object(series,"_orders",wraps=series._orders) as read:
            one=b.execute("read_series",MONTH)
            duplicate=b.execute("read_series",dict(subject="两市",metric="超大单",window="近1个月",kind="flow"))
            self.assertEqual(read.call_count,1)
        self.assertTrue(duplicate["repeated"])
        self.assertEqual(duplicate["series"],one["series"])
        b.execute("read_series",INDEX)
        self.assertTrue(b.execute("read_series",dict(INDEX,subject="000001.SH",kind="index"))["repeated"])
        self.assertEqual(len(b.sources),2)
        left=dict(op="by_sign",a="S1",b="S2")
        b.execute("calculate",left)
        self.assertTrue(b.execute("calculate",{**left,"a":"s1","lag":0})["repeated"])
        self.assertEqual(len(b.ops),1)
        b.execute("calculate",{**left,"lag":1})
        self.assertEqual(len(b.ops),2)
        self.assertEqual(b.execute("read_series",{**MONTH,"window":"近20个交易日"})["observed"],20)
        self.assertEqual(len(self.box().handles),0)

    def test_independent_same_day_and_next_observation(self):
        b=self.box()
        for args in (MONTH,INDEX):
            b.execute("read_series",args)
        for lag in (0,1):
            r=b.execute("calculate",dict(op="by_sign",a="S1",b="S2",lag=lag))["result"]
            rows=list(zip(self.x,self.y[lag:]))
            self.assertEqual(r["matched"],len(rows))
            expected=correlation(*zip(*rows))
            self.assertAlmostEqual(r["pearson_r"],expected,places=5)
            for label,pred in (("when_A_positive",1),("when_A_negative",-1)):
                daily=[v for x,v in rows if x*pred>0]
                self.assertAlmostEqual(r[label]["mean"],mean(daily),places=5)
                self.assertEqual(r[label]["up_count"],sum(v>0 for v in daily))
        self.assertEqual(r["right_first"],self.days[1])
        self.assertEqual(r["right_last"],self.days[-1])

    def test_missing_quote_does_not_skip_a_session(self):
        self.chart["rows"].pop(7)
        self.write("cycles/index/000001.SH.json",self.chart)
        b=self.box()
        for args in (MONTH,INDEX):
            b.execute("read_series",args)
        r=b.execute("calculate",dict(op="by_sign",a="S1",b="S2",lag=1))["result"]
        self.assertEqual(r["matched"],20)
        self.assertEqual(r["left_unmatched"],2)
        self.assertEqual(r["when_A_negative"]["up_count"],2)


    def test_selection_alone_finishes_pure_exclusion(self):
        r=self.ask(EX,[functions(("read_series",MONTH))],"超大单近一个月的情况如何")
        self.assertEqual([x[0] for x in self.calls],[PLAN_STAGE])
        self.assertIn("8.00",r["answer"])
        self.assertIn("0.38",r["answer"])
        self.assertIn("21 个交易日",r["answer"])
        self.assertEqual(len(r["sources"]),1)
        self.assertTrue(all("复核" not in v.get("label","") for k,v in self.events))

    def test_followup_uses_lag_and_needs_no_second_model(self):
        r=self.ask("那第二天呢？",[functions(("read_series",MONTH),("read_series",INDEX))],Q)
        self.assertEqual(len(self.calls),1)
        self.assertIn("21 组",r["answer"])
        self.assertIn("尚无下一交易日",r["answer"])
        self.assertIn("次一交易日",r["answer"])
        self.assertIn("[1][2]",r["answer"])
        self.assertEqual([i["ref"] for i in r["sources"]],[1,2])

    def test_respects_user_selected_answer_effort_and_omits_spent_tools(self):
        r=self.ask(Q,[functions(("read_series",MONTH),("read_series",INDEX)),
                      reply("净流入日平均涨 2.00%，净流出日平均跌 1.00%。[1,2]")],answer_effort="high")
        self.assertEqual([s for s,*_ in self.calls],[PLAN_STAGE,ANSWER_STAGE])
        stage,options,payload=self.calls[1]
        self.assertEqual(options["answer_effort"],"high")
        self.assertFalse(options["exchange"]["tools"])
        self.assertFalse(options["exchange"]["prior"])
        self.assertNotIn(SECRET,str(payload))
        self.assertEqual(payload["evidence"][-1]["op"],"by_sign")
        self.assertIn("[1][2]",r["answer"])

    def test_insufficient_data_can_prompt_another_read(self):
        r=self.ask("近一个月上证指数和超大单的相关系数是多少？",[
            functions(("read_series",MONTH)),functions(("read_series",INDEX))])
        self.assertEqual(len(self.calls),2)
        prior=self.calls[1][1]["exchange"]["prior"]
        self.assertEqual([t["role"] for t in prior],["assistant","tool"])
        self.assertEqual(prior[0]["tool_calls"][0]["id"],prior[1]["tool_call_id"])
        self.assertEqual(json.loads(prior[1]["content"])["ref"],1)
        self.assertEqual(len(r["sources"]),2)

    def test_duplicate_batch_no_loop_no_fake_sources(self):
        r=self.ask("近一个月超大单的净流入有什么异常，解释原因",[
            functions(("read_series",MONTH)),functions(("read_series",dict(MONTH,subject="沪深两市"))),
            reply("沪深超大单累计净流入 14.00 亿元。[1]")])
        self.assertFalse(self.calls[-1][1]["exchange"]["tools"])
        self.assertEqual(len(self.calls),3)
        self.assertEqual(len(r["sources"]),1)
        self.assertEqual(sum(e.get("label","").startswith("读取沪深") for k,e in self.events),1)
        self.assertNotIn("复核",str(r["progress"]))

    def test_bad_number_gets_one_correction_only(self):
        r=self.ask("近一个月沪深超大单净流入的中位数与均值",[
            functions(("read_series",MONTH)),reply("净流入 840.31 亿元。[1]"),
            reply("区间日均净流入 0.64 亿元，中位数 1.00 亿元。[1]")])
        self.assertEqual([s for s,*_ in self.calls],[PLAN_STAGE,ANSWER_STAGE,REVIEW_STAGE])
        self.assertIn("0.64",r["answer"])
        self.assertNotIn("840.31",str(self.saved))

    def test_failure_publishes_only_grounded_data(self):
        r=self.ask("分析近一个月超大单的变化及原因",[
            functions(("read_series",MONTH)),transport.ModelFailure("assistant_timeout",0)])
        self.assertIn("14.00",r["answer"])
        self.assertNotIn("融资",r["answer"])
        self.assertNotIn("原因是",r["answer"])
        self.assertEqual(len(r["sources"]),1)

    def test_do_not_show_unverified_amount_or_unknown_ref(self):
        r=self.ask("分析近一个月沪深超大单净流入原因",[
            functions(("read_series",MONTH)),reply("净流出14.00亿元。[1]"),reply("图上99.78亿元。[4]")])
        self.assertNotIn("99.78",r["answer"])
        self.assertNotIn("[4]",r["answer"])
        self.assertIn("净流入 14.00",r["answer"])
        self.assertEqual(len(self.calls),3)

    def test_followup_periods_and_secondary_operations(self):
        b=self.box("剔除净流入最高的两天后呢")
        b.execute("read_series",MONTH)
        spec=quant.requested_operation(b)
        self.assertEqual(spec["n"],2)
        result=quant.complete_batch(b)["result"]
        self.assertEqual(result["remaining"]["count"],20)
        self.assertEqual(result["remaining"]["sum"],7)
        self.assertIsNone(quant.complete_batch(b))
        self.assertEqual(len(b.ops),1)
        a=b.handles["S1"]
        self.assertEqual(calc.calculate(a,"count",relation="negative")["count"],2)
        self.assertEqual(calc.calculate(a,"sum")["net"],14)
        self.assertEqual(calc.calculate(a,"top",n=1)["selected"],[[self.days[0],6]])
        self.assertEqual(calc.calculate(a,"bottom",n=1)["selected"],[[self.days[2],-9]])
        self.assertEqual(len(calc.calculate(a,"group",by="month")["groups"]),2)

    def test_allocations_and_units_cannot_overlap(self):
        b=self.box()
        b.execute("read_series",MONTH)
        b.execute("read_series",dict(MONTH,metric="main"))
        b.execute("read_series",INDEX)
        self.assertIn("重叠",b.execute("calculate",dict(a="S1",b="S2",op="add"))["error"])
        self.assertIn("单位",b.execute("calculate",dict(a="S1",b="S3",op="difference"))["error"])
        self.assertIn("不可逐日相加",b.execute("calculate",dict(a="S3",op="sum"))["error"])
        self.assertIn("error",b.execute("calculate",dict(a="S3",op="drawdown")))
        self.assertIn("error",b.execute("calculate",dict(a="S1",op="exclude",n=500)))
        self.assertIn("error",b.execute("calculate",dict(a="S77",op="median")))
        self.assertEqual(b.ops,[])

    def test_allowlist_and_no_cross_market_substitution(self):
        b=self.box()
        for op,args in (("sql",{"sql":"test"}),("read_series",dict(MONTH,url="any")),
                        ("read_series",dict(MONTH,subject="../stock")),("read_series",dict(MONTH,subject="恒生指数")),
                        ("read_series",dict(MONTH,subject="中证银行")),("read_series",dict(MONTH,subject="当前标的")),
                        ("read_series",dict(MONTH,metric="north")),("lookup",dict(skill="admin",terms=[])),
                        ("lookup",dict(skill="market",terms=[],date="2026-12-25")),
                        ("calculate",dict(op="mean",a="S1",n=False))):
            with self.subTest(op=op,args=args):
                self.assertIn("error",b.execute(op,args))
        self.assertFalse(b.sources)
        self.assertFalse(b.handles)

    def test_trade_and_internal_fields_not_exposed(self):
        r=self.ask("我今天要不要买入中国银行？",[])
        self.assertIn("不能替",r["answer"])
        packet=parse_request(json.dumps({"question":"a","exchange":{"tools":["x"]},"messages":[{"role":"tool"}]}))
        self.assertNotIn("exchange",packet)
        self.assertNotIn("messages",packet)
        self.assertFalse(native.locally_checked({"question":"查一下"},"<think> [1]",[{"ref":1,"skill":"market","count":1}],1))

    def test_material_check_spares_simple_lookups_and_flags_attribution(self):
        evidence=[{"ref":1,"skill":"news","count":1,"articles":[{"date":"2026-12-24","title":"甲公司发布财务报告"}]}]
        good="12月24日，甲公司发布财务报告。[1]"
        p={"question":"简要概括甲公司的快讯"}
        self.assertTrue(native.locally_checked(p,good,evidence,1))
        self.assertFalse(native.locally_checked(p,good.replace("24","22"),evidence,1))
        self.assertFalse(native.locally_checked(p,good.replace("[1]","[2]"),evidence,1))
        self.assertFalse(native.locally_checked(p,"这项消息直接导致市场上涨。[1]",evidence,1))
        self.assertFalse(native.locally_checked({"question":"复核公告和快讯是否冲突"},good,evidence,1))
        self.assertFalse(native.locally_checked(p,good,evidence,1,pair=True))
        self.assertFalse(native.locally_checked(p,good,evidence,1,report_id="nonexistent"))


    def test_drawdown_values_and_days_use_close_not_point_returns(self):
        prices=[100,112,104,114,88]+[108]*17
        for row,v in zip(self.chart["rows"],prices):
            row[1]=v
        self.write("cycles/index/000001.SH.json",self.chart)
        self.write("cycles/index/000300.SH.json",dict(self.chart,code="000300.SH",
                    rows=[[d,110 if i<3 else 99,0,15] for i,d in enumerate(self.days)]))
        q="近一个月沪深300最大回撤出现在什么时候？和上证指数比呢？"
        r=self.ask(q,[functions(("read_series",dict(INDEX,subject="沪深300",metric="close")),
                                  ("read_series",dict(INDEX,metric="close")))])
        self.assertIn("22.81%",r["answer"])
        self.assertIn("10.00%",r["answer"])
        self.assertIn(self.days[3],r["answer"])
        self.assertIn(self.days[4],r["answer"])
        self.assertNotIn("新闻",r["answer"])
        self.assertEqual(len(self.calls),1)

    def test_percentile_is_le_based_and_latest_has_own_date(self):
        self.chart["rows"][-1][3]=None
        self.chart["rows"][-2][3]=14.0
        self.write("cycles/index/000001.SH.json",self.chart)
        b=self.box("近一个月上证指数市盈率处于什么分位")
        r=b.execute("read_series",dict(INDEX,metric="pe"))
        self.assertEqual(r["observed"],21)
        self.assertAlmostEqual(r["stats"]["percentile_le"],12/21*100,places=5)
        mode=quant.simple_scope(b,dict(question=b.question))
        self.assertEqual(mode,"percentile")
        text=quant.result_text(b,mode)
        self.assertIn("57.1%",text)
        self.assertIn(self.days[-2],text)
        self.assertIn("21/22",text)
        self.assertFalse(quant.simple_scope(b,dict(question="近一年上证指数市盈率处于什么分位")))
        self.assertFalse(quant.simple_scope(b,dict(question="近一个月上证指数市盈率处于什么分位，有什么意义？")))

    def test_fund_benchmark_separates_estimates_from_first_party(self):
        packet={"daily_valuations":{"benchmark":{"code":"930050","source":"CSI","name":"中证A50",
               "rows":[[self.days[-2],15,2.5,None,self.days[-4]],[self.days[-1],16,2.72,None,None]]}}}
        s=series.Target("index","930050.CSI","中证A50","159593.SZ")
        data,est,title,basis,daily=series._valuation(s,packet,"dv_ttm",False)
        self.assertEqual(list(data.values()),[2.5,2.72])
        self.assertEqual(est,{self.days[-2]})
        clean=series._valuation(s,packet,"dv_ttm",True)
        self.assertEqual(clean[0],{self.days[-1]:2.72})
        self.assertEqual(clean[1],set())
        packet["daily_valuations"]["benchmark"]["code"]="000905"
        with self.assertRaises(ValueError):
            series._valuation(s,packet,"dv_ttm",False)

    def test_monthly_disclosures_are_not_filled_with_estimates(self):
        packet={"metrics":[{"key":"pe","points":[{"date":"2026-11-30","value":20}],
                             "estimates":[["2026-12-01",22,"2026-11-30"]]}]}
        t=series.Target("index","HKTECH","恒生科技")
        data,est,_,_,daily=series._valuation(t,packet,"pe",False)
        self.assertEqual(data,{"2026-11-30":20})
        self.assertFalse(est or daily)
        t=series.Target("index","HSI","恒生指数")
        self.assertEqual(series._valuation(t,packet,"pe",False)[1],{"2026-12-01"})
        self.assertEqual(series._valuation(t,packet,"pe",True)[1],set())

    def test_repeated_same_document_never_adds_another_source(self):
        from research_assistant_skills import Evidence
        b=self.box()
        hit=Evidence("站内快讯","/#news",self.days[-1],1,{"articles":[{"title":"上市公司公告更新"}]})
        with patch("research_toolbox.lookup",return_value=hit) as read:
            r=b.execute("lookup",dict(skill="news",terms=["AI","科技"]))
            self.assertEqual(r["ref"],1)
            self.assertTrue(b.execute("lookup",dict(skill="news",terms=["ai","科技","AI"]))["repeated"])
            self.assertTrue(b.execute("lookup",dict(skill="news",terms=["人工智能"]))["repeated"])
            self.assertEqual(len(b.sources),1)
            self.assertEqual(read.call_count,2)

    def test_non_repeating_read_on_independent_followups(self):
        b=self.box()
        first=b.execute("read_series",MONTH)
        self.book["history"][2][1:]=[10**8,10**8,0,-10**8,0]
        self.write("capital-flows/order-history.json",self.book)
        second=self.box().execute("read_series",MONTH)
        self.assertEqual(second["stats"]["net"]-first["stats"]["net"],10)

    def test_only_registered_tools_forwarded_to_inference(self):
        packet={"question":Q,"tools":["shell"],"messages":[{"role":"assistant"}]}
        msg=functions(("read_series",MONTH))["_function_reply"]
        response=json.dumps({"choices":[{"finish_reason":"tool_calls","message":msg}],
                             "usage":{"prompt_tokens":120,"completion_tokens":13,"total_tokens":133,
                                      "extra":"private"}}).encode()
        with patch.object(transport,"_fetch_reply",return_value=(response,{})) as fetch:
            result=transport._infer_article({"title":"test","full_text":"","digest_articles":[packet]},
                {"model":transport.DEFAULT_MODEL,"_assistant_exchange":{"tools":TOOLS,"prior":[]}},
                "test",prompt=native.PLAN_PROMPT,validator=validate_answer,stage=PLAN_STAGE)
            sent=json.loads(fetch.call_args.args[0].data)
        self.assertEqual([m["role"] for m in sent["messages"]],["system","user"])
        self.assertEqual([t["function"]["name"] for t in sent["tools"]],["read_series","calculate","lookup","resolve_asset"])
        self.assertNotIn("extra",result["usage"])
        self.assertEqual(result["usage"]["total_tokens"],133)
        self.assertEqual(result["_function_reply"],msg)

    def test_transport_rejects_untrusted_roles_and_malformed_tool_calls(self):
        base={"messages":[]}
        self.assertFalse(transport._assistant_exchange(base,{"_assistant_exchange":{"tools":TOOLS}},"news_analysis"))
        self.assertNotIn("tools",base)
        with self.assertRaises(transport.ModelFailure):
            transport._assistant_exchange(base,{"_assistant_exchange":{"tools":[],"prior":[{"role":"system"}]}},PLAN_STAGE)
        msg=functions(("read_series",MONTH))["_function_reply"]
        msg["tool_calls"]*=2
        with self.assertRaises(ValueError):
            transport._function_reply(msg)
        msg=functions(("read_series",MONTH))["_function_reply"]
        msg["tool_calls"][0]["function"]["arguments"]="x"*2201
        with self.assertRaises(ValueError):
            transport._function_reply(msg)

    def test_tool_budget_and_reservation(self):
        b=self.box()
        for i in range(12):
            b.execute("read_series",MONTH)
        self.assertIn("预算",b.execute("read_series",INDEX)["error"])
        self.assertEqual(len(b.handles),1)
        b=self.box()
        b.deadline=monotonic()-1
        self.assertIn("预算",b.execute("read_series",MONTH)["error"])
        self.assertFalse(b.sources)

    def test_empty_news_and_announcements_do_not_use_unrequested_old_report(self):
        self.write("board-stock-quotes.json",{"stocks":[{"name":"贵州茅台","code":"600519.SH"}]})
        self.write("company-announcements-week.json",{"week_start":"2026-12-21","announcements":[
            {"date":"2026-12-21","name":"其他公司","title":"交易情况","code":"600001.SH"}]})
        p=self.root/"request-usage"
        p.mkdir()
        (p/"public-news.json").write_text(json.dumps({"articles":[{"title":"另一条资讯","published_at":"2026-12-24T10:00:00+08:00"}]}))
        result=self.ask("请结合近期公告和快讯，简要概括贵州茅台最近有什么值得关注的变化，注明日期和来源。",[])
        self.assertIn("未检索到贵州茅台",result["answer"])
        self.assertIn("2026-12-21",result["answer"])
        self.assertIn("2026-12-24",result["answer"])
        self.assertNotIn("研报",str(result))
        self.assertEqual(result["sources"],[])

    def test_nested_periods_reuse_the_full_range_including_signed_amounts(self):
        q="怎么看近一个月沪深超大单累计流向和最近5天的差异？请解释差异，不用查新闻。"
        b=self.box(q)
        with patch.object(series,"_orders",wraps=series._orders) as read:
            month=b.execute("read_series",MONTH)
            recent=b.execute("read_series",dict(MONTH,window="近5日"))
            self.assertEqual(read.call_count,1)
        self.assertEqual(recent["stats"]["net"],5)
        self.assertEqual(month["segments"]["earlier"]["net"],9)
        self.assertEqual(month["segments"]["recent"]["net"],5)
        self.assertEqual(month["segments"]["earlier"]["observed"],17)
        self.assertTrue(native._segments_ready(b,{"question":q}))
        self.assertFalse(native._segments_ready(b,{"question":q+"再看看主力"}))
        self.assertFalse(native._segments_ready(b,{"question":q+"要对照板块新闻"}))
        out=self.ask(q,[functions(("read_series",MONTH)),reply("前段净流入9.00亿元，最近5天净流入5.00亿元。[1]")])
        self.assertEqual(len(self.calls),2)
        self.assertNotIn("lookup",[t["function"]["name"] for t in self.calls[0][1]["exchange"]["tools"]])
        self.assertEqual(self.calls[1][1]["exchange"]["tools"],[])
        self.assertIn("前段",out["answer"])

    def test_admin_exposes_the_actual_prompts(self):
        from minimax_prompt_catalog import prompt_item
        for stage,code in ((PLAN_STAGE,native.PLAN_PROMPT),(ANSWER_STAGE,native.ANSWER_PROMPT),(REVIEW_STAGE,native.REVIEW_PROMPT)):
            item=prompt_item(stage,{"note":"注意日期"})
            self.assertIn(code,item["tool_prompt"])
            self.assertIn("注意日期",item["tool_prompt"])
            if stage==ANSWER_STAGE:
                self.assertIn(native.FINAL_PROMPT,item["computed_prompt"])
                self.assertIn("注意日期",item["computed_prompt"])


if __name__=="__main__":
    unittest.main()
