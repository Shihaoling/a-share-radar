"""History reads, provenance and reply presentation for the research assistant."""
from datetime import date, datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy"/"tencent-preview"))
from pipeline.calendar import shanghai_now
from research_assistant import Handler, chat, parse_compression, parse_request
from research_assistant_history import History, UnknownConversation
from research_assistant_skills import Published
import research_metric_answers as answers
import research_series as rs
import research_visuals as views
import research_windows as windows

QUESTION="24年银行、中证a50、沪深300、中概互联网的pe是多少"
FULL="2024年中证银行、中证A50、沪深300、中概互联网的PE是多少？"
NAMES=["中证银行","中证A50","沪深300","中概互联网 · 中国互联网50"]
CODES=["399986.SZ","930050.CSI","000300.SH","H30533.CSI"]
NOW=shanghai_now(datetime(2026,12,26,11))


class MetricAnswers(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.write("site/ths-sector-catalog.json",{
            "items":[{"code":"881155.TI","name":"银行"}],"sw_items":[{"code":"801780.SI","name":"银行"}]})
        self.write("request-usage/public-funds.json",{"funds":[
            dict(code="159593.SZ",name="平安中证A50ETF",index_name="中证A50",index_code=CODES[1]),
            dict(code="510050.SH",name="华夏上证50ETF",index_name="上证50",index_code="000016.SH"),
            dict(code="159338.SZ",name="中证A500ETF",index_name="中证A500",index_code="000510.SH"),
            dict(code="513050.SH",name="易方达中证海外中国互联网50ETF(QDII)",index_name="中国互联网50",index_code=CODES[3])]})
        self.cn=windows.between(date(2024,1,1),date(2024,12,31))
        self.cross=windows.between(date(2024,1,1),date(2024,12,31),"CROSS")
        for i,(kind,code) in enumerate([("sector",CODES[0]),("fund","159593.SZ"),("index",CODES[2]),("fund","513050.SH")]):
            period=self.cross if i==3 else self.cn
            rows=[[d,10+i+j/100,2+i,None,None] for j,d in enumerate(period.dates)]
            rows.append(["2025-01-02",128,12,None,None])
            book=dict(source="CSI",code=CODES[i].split(".")[0],name=NAMES[i],rows=rows)
            # The wrapper quotes are intentionally different from its benchmark.
            self.curve(kind,code,dict(fields=["date","close","pb"],rows=[[d,88,1+i] for d in period.dates],
                                     daily_valuations=dict(benchmark=book)))
        self.curve("sector","801780.SI",dict(fields=["date","pe_ttm"],rows=[["2024-12-31",10]]))
        self.curve("fund","510050.SH",dict(fields=["date","close"],rows=[["2024-12-31",3]],
                   daily_valuations=dict(benchmark=dict(code="000016",name="上证50",source="CSI",
                       rows=[["2024-12-31",11,None,None,None],["2025-01-02",12,None,None,None]]))))
        self.state=lambda now:Published(now,self.root,self.root/"site")

    def write(self,name,data):
        path=self.root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")

    def curve(self,kind,code,data):
        self.write(f"quote-output/cycles/{kind}/{code}.json",dict(kind=kind,code=code,**data))

    def ask(self,q,h=(),save=None,**extras):
        packet=parse_request(json.dumps(dict(question=q,history=list(h),page_context=extras.pop("page_context",{"page":"funds"}),**extras)))
        events=[]
        def forbidden(*a,**kw):
            self.fail("An exact read must not call the model")
        forbidden.native_tools=True
        chat(packet,None,lambda k,**v:events.append((k,v)),now=NOW,model=forbidden,snapshots=self.state,save=save)
        self.assertEqual(events[-1][0],"answer")
        self.assertLessEqual(len(events[-1][1]["answer"]),2400)
        return events[-1][1]

    @staticmethod
    def turns(q,event):
        return [{"role":"user","text":q},{"role":"assistant","text":event["answer"]}]

    def test_directory_benchmark_links_keep_subject_dates_and_issuer_series(self):
        from benchmark_yields import pack
        from contextlib import closing
        import sqlite3
        refs=[[CODES[1],"中证A50"],[CODES[3],"中国互联网50"]]
        self.write("request-usage/public-index-directory.json",dict(schema=1,reference=refs))
        directory=self.root/"asset-research/issuer-series"
        directory.mkdir(parents=True)
        with closing(sqlite3.connect(directory/"benchmarks.sqlite3")) as conn:
            conn.execute("CREATE TABLE benchmarks (ticker TEXT PRIMARY KEY,body BLOB)")
            for (code,name),dates in zip(refs,(self.cn.dates,self.cross.dates)):
                series=dict(code=code[:6],name=name,source="CSI",rows=[
                    [day,19.4,1.5,None,None] for day in (*dates,"2026-12-24","2026-12-25")])
                conn.execute("INSERT INTO benchmarks VALUES (?,?)",(code[:6],pack(series)))
            conn.commit()
        context=dict(page="asset",subjects=[dict(type="index",code=CODES[1])])
        event=self.ask(FULL,page_context=context)
        charts=event["progress"]["visuals"]["charts"]
        self.assertEqual([s["code"] for s in charts],CODES)
        self.assertEqual([s["observed"] for s in charts],[242,242,242,259])
        self.assertEqual([s["href"] for s in event["sources"]],[
            ("/sector/?code=" if code==CODES[0] else "/asset/?type=index&code=")+code+
            "#issuer_pe_ttm/2024-01-02/2024-12-31" for code in CODES])
        for question,interval in (("2024年中证A50的PE","2024-01-02/2024-12-31"),
                                  ("这个指数近5年PE","2024-01-02/2026-12-25"),
                                  ("930050.CSI的pe","2026-12-24/2026-12-25")):
            with self.subTest(question=question):
                answer=self.ask(question,page_context=context)
                self.assertEqual(answer["sources"][0]["href"],"/asset/?type=index&code=930050.CSI#issuer_pe_ttm/"+interval)
                self.assertEqual(answer["progress"]["visuals"]["charts"][0]["points"][-1][1],19.4)

    def test_click_and_typed_confirmation_use_all_names_and_actual_calendars(self):
        event=self.ask(QUESTION)
        choices=event["progress"]["visuals"]["choices"]
        self.assertEqual({r["code"] for r in choices}, {"399986.SZ","881155.TI","801780.SI"})
        self.assertTrue(choices[0]["primary"])
        self.assertEqual(choices[0]["question"],FULL)
        h=self.turns(QUESTION,event)
        for q in ("是的","确认","中证银行",FULL):
            with self.subTest(q=q):
                result=self.ask(q,h)
                charts=result["progress"]["visuals"]["charts"]
                self.assertEqual([s["name"] for s in charts],NAMES)
                self.assertEqual([s["code"] for s in charts],CODES)
                self.assertEqual([s["observed"] for s in charts],[242,242,242,259])
                self.assertEqual([s["expected"] for s in charts],[242,242,242,259])
                self.assertEqual([s["ref"] for s in result["sources"]],[1,2,3,4])
                self.assertEqual([s["date"] for s in result["sources"]],["2024-12-31"]*4)
                self.assertIn("513050.SH",result["sources"][-1]["href"])
                self.assertEqual([r["points"][-1][0] for r in charts],["2024-12-31"]*4)
                self.assertAlmostEqual(charts[-1]["mean"],14.29,8)
                self.assertNotIn("128.00",result["answer"])
                self.assertIn("259/259",result["answer"])
                self.assertLessEqual(len(result["progress"]["steps"]),2)
                self.assertLess(len(json.dumps(result).encode()),45000)
        alternate=self.ask(next(c["question"] for c in choices if c["code"]=="801780.SI"),h)
        self.assertIn("申万银行",alternate["answer"])
        self.assertEqual(alternate["progress"]["visuals"]["charts"][0]["code"],"801780.SI")

    def test_legacy_confirmation_and_followups_never_drop_unrelated_names(self):
        h=self.turns(QUESTION,{"answer":"请确认所指的标的。站内匹配到中证银行（399986.SZ）。"})
        for q,year in (("是的",2024),("那25年呢",2025),("那PB呢",2025),("那24年股息率呢",2024)):
            event=self.ask(q,h)
            self.assertTrue(event["answer"].startswith(str(year)),event["answer"])
            self.assertEqual([r["name"] for r in event["progress"]["visuals"]["charts"]],NAMES)
            h+=self.turns(q,event)
        self.assertIsNone(answers.follow_request("是的",h,NOW))
        self.assertIsNone(answers.follow_request("那PB呢",h+self.turns("你好",dict(answer="你好")),NOW))

    def test_near_names_are_choices_and_never_silently_substituted(self):
        q="上证a50近5年的PE"
        e=self.ask(q,page_context={"page":"overview"})
        view=e["progress"]["visuals"]
        self.assertNotIn("未匹配",e["answer"])
        self.assertNotIn("charts",view)
        self.assertEqual(e["sources"],[])
        self.assertIn("近5年",view["prompt"])
        self.assertIn("PE",view["prompt"])
        self.assertIn("？",view["prompt"])
        choices=view["choices"]
        self.assertEqual([c["code"] for c in choices],["930050.CSI","000016.SH"])
        self.assertFalse(any(c.get("primary") for c in choices))
        h=self.turns(q,e)
        self.assertEqual(self.ask("是的",h)["progress"]["visuals"]["choices"],choices)
        for i, inputs in enumerate((("中证a50","是中证Ａ５０","我说的是中证A50","930050","930050.CSI","第一个","中证A50的PE"),
                                    ("上证50","第二个","000016","000016.SH"))):
            expected=self.ask(choices[i]["question"],h)
            chart=expected["progress"]["visuals"]["charts"][0]
            self.assertEqual(chart["code"],choices[i]["code"])
            self.assertEqual(chart["metric"],"PE TTM")
            self.assertEqual(chart["expected"],1212)
            self.assertEqual(chart["observed"],(243,2)[i])
            self.assertNotEqual(chart["points"][-1][1],3)
            for text in inputs:
                with self.subTest(text=text):
                    result=self.ask(text,h)
                    self.assertEqual(result["progress"]["visuals"],expected["progress"]["visuals"])
                    self.assertEqual(result["sources"],expected["sources"])
        other=self.ask("沪深300",h)
        self.assertEqual(other["progress"]["visuals"]["charts"][0]["code"],CODES[2])
        self.assertIn("近5年",other["answer"])

    def test_old_miss_and_old_point_answer_resume_the_original_query(self):
        h=self.turns("上证a50近5年的PE",dict(answer="近5年\n\n上证a50 · PE　未匹配到标的，请补充全名或代码"))
        fixed=self.ask("中证a50",h)
        self.assertEqual(fixed["progress"]["visuals"]["charts"][0]["expected"],1212)
        point="中证A50（930050.CSI）\n2026-12-25\n官方PE TTM 15.39倍 [1]"
        h+=self.turns("中证a50",dict(answer=point))
        self.assertEqual(self.ask("那近5年呢",h)["answer"],fixed["answer"])
        self.assertEqual(self.ask("中证A50",h)["answer"],fixed["answer"])
        self.assertIsNone(answers.follow_request("沪深300",h+self.turns("你好",dict(answer="你好")),NOW,self.state(NOW)))
        self.assertIsNone(answers.follow_request("为什么估值高",h,NOW,self.state(NOW)))

    def test_typed_corrections_retain_the_list_official_filter_and_subsequent_changes(self):
        q="24年沪深300、上证a50、中概互联网的官方PE和股息率"
        e=self.ask(q)
        h=self.turns(q,e)
        first=e["progress"]["visuals"]["choices"][0]
        self.assertIn("沪深300、中证A50、中概互联网",first["question"])
        selected=self.ask("中证a50",h)
        self.assertEqual(selected["answer"],self.ask(first["question"],h)["answer"])
        self.assertIn("仅官方披露",selected["answer"])
        self.assertEqual([v["code"] for v in selected["progress"]["visuals"]["charts"][::2]],
                         [CODES[2],CODES[1],CODES[3]])
        h+=self.turns("中证a50",selected)
        changed=self.ask("换成25年呢",h)
        self.assertIn("2025年 · 仅官方披露",changed["answer"])
        self.assertEqual(len(changed["progress"]["visuals"]["charts"]),6)

    def test_correction_with_new_dates_and_metric_survives_another_turn(self):
        q="上证a50近5年的PE"
        h=self.turns(q,self.ask(q))
        for edit in ("换成中证a50近三年的PB","那中证a50的PE呢"):
            answer=self.ask(edit,h)
            c=answer["progress"]["visuals"]
            self.assertEqual(c["heading"],"近三年" if "PB" in edit else "近5年")
            self.assertEqual(c["charts"][0]["metric"],"PB" if "PB" in edit else "PE TTM")
            year=self.ask("2024年呢",h+self.turns(edit,answer))
            self.assertEqual(year["progress"]["visuals"]["charts"][0]["code"],CODES[1])
            self.assertEqual(year["progress"]["visuals"]["heading"],"2024年")

    def test_only_close_public_names_suggested_and_open_question_when_none(self):
        q="沪申300近五年市盈率"
        e=self.ask(q)
        self.assertEqual([c["code"] for c in e["progress"]["visuals"]["choices"]],[CODES[2]])
        self.assertIn("沪深300",self.ask("是的",self.turns(q,e))["answer"])
        self.write("quote-output/stock-quotes.json",dict(stocks=[dict(code="600519.SH",name="贵州茅台")]))
        stock=self.ask("2024年贵州茅苔的股价")
        self.assertEqual(stock["progress"]["visuals"]["choices"][0]["code"],"600519.SH")
        for q in ("2024年上证A51的PE","2024年完全不存在的指数的PE","2024年99999999的PE"):
            e=self.ask(q)
            self.assertFalse(e["progress"]["visuals"].get("choices"))
            self.assertIn("？",e["answer"])
            self.assertIn("全名或代码",e["answer"])
            self.assertNotIn("未匹配",e["answer"])
            self.assertEqual(self.ask("中证A50",self.turns(q,e))["progress"]["visuals"]["charts"][0]["expected"],242)

    def test_account_history_after_compression_does_not_need_model_prose(self):
        db=History(self.root/"history.db")
        ident=None
        for q in ("上证a50近5年的PE","中证a50","那2024年呢","换成近5年"):
            packet=db.context("owner",ident,for_lookup=True)
            e=self.ask(q,packet["history"])
            ident=db.append("owner",ident,q,e["answer"],e["sources"],NOW.isoformat(),progress=e["progress"])["id"]
        self.assertTrue(db.checkpoint("owner",ident,0,"压缩文本不包含具体标的。"))
        packet=db.context("owner",ident,for_lookup=True)
        self.assertEqual(packet["lookup_prefix"],["上证a50近5年的PE","中证a50"])
        result=self.ask("那PB呢",packet.pop("history"),**packet)
        chart=result["progress"]["visuals"]["charts"][0]
        self.assertEqual((chart["code"],chart["metric"]),("930050.CSI","PB"))
        self.assertEqual(result["progress"]["visuals"]["heading"],"近5年")
        with self.assertRaises(UnknownConversation):
            db.context("other",ident,for_lookup=True)

    def test_unknown_unreadable_and_no_column_have_separate_rows(self):
        e=self.ask("2024年沪深300、完全不存在的指数、中概互联网、中证银行的PE和PB分别是多少")
        charts=e["progress"]["visuals"]["charts"]
        self.assertEqual(len(charts),8)
        self.assertIn("未匹配",charts[2]["problem"])
        self.assertIn("中概互联网",charts[4]["name"])
        self.assertIn("problem",charts[5])
        self.assertTrue(all("points" not in charts[i] for i in (2,3,5)))
        self.assertEqual([s["ref"] for s in e["sources"]],[1,2,3,4,5])
        self.assertEqual(e["answer"].count("完全不存在的指数"),2)
        with patch.object(rs,"_history",return_value={}):
            e=self.ask(FULL)
            self.assertEqual(len(e["progress"]["visuals"]["charts"]),4)
            self.assertEqual(e["sources"],[])
            self.assertIn("无法读取",e["answer"])

    def test_no_wrong_benchmark_or_etf_close_for_an_index(self):
        data=dict(source="CSI",code="930050",name="不匹配",rows=[["2024-12-31",999,None,None,None]])
        self.curve("fund","513050.SH",dict(fields=["date","close"],rows=[["2024-12-31",101]],
                                         daily_valuations=dict(benchmark=data)))
        result=self.ask("24年中概互联网的PE和收盘价")
        self.assertFalse(result["sources"])
        self.assertNotIn("999",result["answer"])
        self.assertNotIn("101",result["answer"])
        self.assertEqual(result["answer"].count("中概互联网"),2)
        for query in ("中概互联网","中国互联网50","中证海外中国互联网50指数","中概互联50"):
            self.assertEqual(rs.resolve(self.state(NOW),"auto",query,{})[0].code,"H30533.CSI")
        self.assertEqual(rs.resolve(self.state(NOW),"auto","中概互联ETF",{})[0].kind,"fund")
        self.assertFalse(rs.resolve(self.state(NOW),"auto","中概互联网500",{}))


    def test_session_dates_for_overseas_benchmark_not_listing_exchange(self):
        self.assertIn("2024-02-16",self.cross.dates)
        self.assertNotIn("2024-02-16",self.cn.dates)
        self.assertIn("2024-03-29",self.cn.dates)
        self.assertNotIn("2024-03-29",self.cross.dates)
        self.assertEqual(windows.latest(shanghai_now(datetime(2024,12,31,17)),"CROSS"),date(2024,12,30))
        self.assertEqual(windows.latest(shanghai_now(datetime(2025,1,1,8)),"CROSS"),date(2024,12,31))
        store=self.state(NOW)
        args=dict(subject="513050.SH",start="2024-01-01",end="2024-12-31")
        self.assertEqual(rs.open_series(store,dict(args,metric="close"),{}).venue,"CN")
        self.assertEqual(rs.open_series(store,dict(args,metric="pe"),{}).venue,"CROSS")

    def test_history_stores_views_but_only_plain_text_goes_back_to_model(self):
        db=History(self.root/"test.db")
        def persist(text,sources,now,progress):
            return db.append("owner",None,FULL,text,sources,now.isoformat(),progress=progress)
        result=self.ask(FULL,save=persist)
        ident=result["conversation"]["id"]
        row=db.view("owner",ident)["turns"][0]
        self.assertEqual(row["progress"]["visuals"],result["progress"]["visuals"])
        with self.assertRaises(UnknownConversation):
            db.view("other",ident)
        context=db.context("owner",ident)
        self.assertNotIn("points",str(context))
        self.assertEqual(context["history"][-1]["text"],result["answer"])

    def test_five_year_chinext_daily_line_retains_a_compatible_preview(self):
        days=windows.between(date(2021,12,26),date(2026,12,25)).dates
        rows=[[day,10+i/100] for i,day in enumerate(days)]
        self.curve("index","399006.SZ",dict(fields=["date","pe_ttm"],rows=rows))
        result=self.ask("给我看看近5年的创业板市盈率",page_context={"page":"overview"})
        chart=result["progress"]["visuals"]["charts"][0]
        self.assertEqual((chart["code"],chart["observed"],len(rows)),("399006.SZ",1212,1212))
        self.assertEqual(sorted(chart["points"]+chart["other_days"]),rows)
        self.assertLessEqual(len(chart["points"]),420)
        self.assertEqual(len(chart["ranks"]),len(chart["points"]))
        self.assertEqual(chart["percentile"],100)
        many=self.ask("近5年创业板指、沪深300的市盈率")
        self.assertTrue(all("other_days" not in c for c in many["progress"]["visuals"]["charts"]))

    def test_older_browser_previews_do_not_pollute_history_or_reissue_the_query(self):
        from io import BytesIO
        from unittest.mock import Mock
        event=self.ask(FULL)
        original=event["answer"]
        for support in ("1","pending",None):
            handler=Mock(headers={"X-Guanlan-Views":support},wfile=BytesIO())
            Handler.stream(handler,lambda emit:emit("answer",**event))
            wire=json.loads(handler.wfile.getvalue())
            self.assertEqual(wire["progress"],event["progress"])
            self.assertEqual(event["answer"],original)
            self.assertEqual(wire["answer"].count("走势简图"),0 if support=="1" else 4)
            self.assertEqual("打开新页" in wire["answer"],support is None)
            self.assertLessEqual(len(wire["answer"]),2400)
            req=parse_request(json.dumps(dict(question="那25年呢？",history=self.turns(FULL,wire))))
            self.assertEqual(req["history"][1]["text"],original)
            turns=[dict(question=FULL,answer=wire["answer"])]*4
            compressed=parse_compression(json.dumps({"turns":turns}))
            self.assertEqual(compressed["turns"][0]["answer"],original)

    def test_preview_keeps_gaps_and_missing_names_and_respects_size_limits(self):
        samples=[["2024-01-02",3],["2024-01-03",None],["2024-01-04",3]]
        line=dict(points=samples,low=samples[0],high=samples[-1])
        view=dict(layout="metrics",charts=[line,dict(problem="未匹配")])
        answer="2024年\n\n已知标的 [1]\n\n未知标的未匹配"
        preview=views.text_preview(answer,view,old_tab=True)
        self.assertIn("▄·▄",preview)
        self.assertIn("未知标的未匹配",preview)
        self.assertEqual(views.without_preview(preview),answer)
        long="长"*(2400-len(answer))+answer
        self.assertEqual(views.text_preview(long,view,old_tab=True),long)
        self.assertEqual(views.text_preview(answer,dict(choices=[])),answer)

    def test_nulls_estimates_and_disclosures_are_honest(self):
        data={"source":"CSI","code":"000300","name":"沪深300","rows":[
            ["2024-01-02",10,1.23,None,None],["2024-01-04",20,1.34,None,"TR"]]}
        self.curve("index",CODES[2],dict(fields=["date"],rows=[],daily_valuations=dict(benchmark=data)))
        event=self.ask("24年沪深300股息率")
        chart=event["progress"]["visuals"]["charts"][0]
        self.assertEqual(chart["points"],[["2024-01-02",1.23],["2024-01-03",None],["2024-01-04",1.34,1]])
        self.assertEqual((chart["estimated"],chart["observed"],chart["expected"]),(1,2,242))
        self.assertAlmostEqual(chart["mean"],1.285)
        self.assertIn("估算",event["answer"])
        official=self.ask("24年沪深300官方股息率")["progress"]["visuals"]["charts"][0]
        self.assertEqual(official["points"],[["2024-01-02",1.23]])
        self.curve("index","HKTECH",dict(fields=["date"],rows=[],metrics=[
            dict(key="pe",points=[dict(date="2026-11-30",value=20),dict(date="2026-10-30",value=19)])]))
        chart=self.ask("恒生科技的PE")["progress"]["visuals"]["charts"][0]
        self.assertEqual(chart["observed"],2)
        self.assertNotIn("expected",chart)
        self.assertEqual(chart["points"][-1],["2026-11-30",20])

    def test_long_histories_bound_output_but_keep_endpoints_and_extrema(self):
        days=windows.between(date(2015,1,1),date(2026,12,25)).dates
        data={d:5 for d in days}
        data[days[42]]=9
        data[days[408]]=1
        data.pop(days[142])
        s=rs.Series(rs.Target("index","000300.SH","沪深300"),"pe","PE","倍",
                    windows.Range(days[0],days[-1],days,"近12年"),data,"来源")
        view=views.chart(s,1)
        self.assertNotIn("other_days",views.chart(s,1,detailed=True))
        self.assertLessEqual(len(view["points"]),views.MAX_POINTS)
        self.assertEqual(view["observed"],len(days)-1)
        self.assertEqual(view["mean"],5)
        self.assertTrue(view["sampled"])
        ranks={p[0]:r for p,r in zip(view["points"],view["ranks"])}
        self.assertEqual(ranks[days[42]],100)
        self.assertEqual(ranks[days[408]],round(100/len(data),2))
        self.assertIsNone(ranks[days[142]])
        self.assertEqual([view["points"][i][0] for i in (0,-1)],[days[0],days[-1]])
        for row in ([days[42],9],[days[408],1],[days[142],None]):
            self.assertIn(row,view["points"])

    def test_current_context_requires_matching_date_value_and_source(self):
        store=self.state(NOW)
        text="2024-12-31 沪深300 市盈率 14.41倍 [1]"
        source={"date":"2024-12-31","label":"沪深300","href":"/asset/?type=index&code=000300.SH","ref":1}
        def render(answer,**kwargs):
            return answers.recent_charts(store,"沪深300的PE是多少",answer,[dict(source,**kwargs)])
        self.assertEqual(render(text)[0]["points"][-1],["2024-12-31",14.41])
        self.assertFalse(render(text.replace("14.41","99.99")))
        self.assertFalse(render(text,href="https://untrusted.invalid/"))
        self.assertFalse(render(text,date="2024-12-30"))
        self.assertFalse(render(text,ref=2))
        # The analyst can introduce a helpful metric without a chart keyword in the query.
        q="分析沪深300近期表现"
        self.assertEqual(answers.recent_charts(store,q,text,[source])[0]["points"][-1],["2024-12-31",14.41])
        self.assertFalse(answers.recent_charts(store,q+" 只要文字",text,[source]))
        self.assertFalse(answers.recent_charts(store,q,text.replace("14.41","18.40"),[source]))

    def test_other_questions_retain_their_own_routes(self):
        for q in ("银行股为什么PE低","分析近三年的沪深300与银行的股息率",
                  "24年沪深300市盈率和收益率相关吗","24年银行PE怎么算",
                  "近一个月超大单的情况如何","2024年中证A50与沪深300哪个更便宜",
                  "PE 和 PB 分别说明什么？","股息率高应该买入吗？","2024年中证银行基金持仓PE",
                  "2024年12月14日中证A50的PE","2024年新闻中提到的沪深300市盈率"):
            self.assertIsNone(answers.parse(q,NOW),q)
        self.assertIsNone(answers.follow_request("是的",[],NOW))
        self.assertFalse(views.choice("x","/not-an-id","x"))
        self.assertFalse(views.choice("x","000300.SH","x"*1001))
        self.assertFalse(views.clarification("沪深300","请访问别的网站",[]))

    def test_ticker_clarification_only_replaces_ambiguous_part(self):
        choices=views.clarification("请问000001的股息率","000001 有多个匹配项。请指定完整代码或类型，例如 指数 000001.SH、股票 000001.SZ。",[])
        self.assertEqual([c["question"] for c in choices],["请问000001.SH的股息率","请问000001.SZ的股息率"])
