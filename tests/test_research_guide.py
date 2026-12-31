"""The assistant may navigate public readers but cannot execute model or source instructions."""
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"deploy"/"tencent-preview"))
from pipeline.calendar import shanghai_now
from research_assistant import chat,parse_request
from research_assistant_skills import Published
import research_guide as guide

NOW=shanghai_now(datetime(2026,12,26,11))


class ResearchGuide(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.write("quote-output/equities/catalog.json",{"CN":[["600519.SH","贵州茅台"]]})
        self.write("site/ths-sector-catalog.json",{"items":[{"code":"881155.TI","name":"银行"}],
                                                  "sw_items":[{"code":"801780.SI","name":"银行"}]})
        self.write("request-usage/public-funds.json",{"funds":[
            dict(code="159593.SZ",name="平安中证A50ETF",index_name="中证A50",index_code="930050.CSI"),
            dict(code="513050.SH",name="易方达中证海外中国互联网50ETF(QDII)",index_name="中国互联网50",index_code="H30533.CSI")]})
        for code in ["399006.SZ","000300.SH"]:
            self.write("quote-output/cycles/index/"+code+".json",dict(kind="index",code=code,fields=["date","pe_ttm","pb"],
                       rows=[["2024-01-02",18,2.1],["2024-01-03",24,2.5],["2024-01-05",19,2.3],["2024-01-08",21,2.4]]))

    def write(self,filename,payload):
        path=self.root/filename
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(payload,ensure_ascii=False))

    def ask(self,q,previous=None,save=None,context=None):
        recent=[] if previous is None else [dict(role="user",text=previous),dict(role="assistant",text="上次已读取站内资料。")]
        if isinstance(previous,list):
            recent=previous
        packet=parse_request(json.dumps(dict(question=q,history=recent,page_context=context or {"page":"overview"})))
        def disabled(*args,**kwargs):
            self.fail("An unambiguous guide does not consume model requests.")
        disabled.native_tools=disabled.public_search=True
        events=[]
        chat(packet,None,lambda k,**e:events.append((k,e)),now=NOW,model=disabled,save=save,
             snapshots=lambda now:Published(now,self.root,self.root/"site"))
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]

    def test_overview(self):
        for q,spot in [("带我看看主力资金","order_main"),("帮我定位南向资金","south"),
                       ("打开市场总览，标出两市成交额","trading_amount"),("在市场总览上标出两市成交量","trading_volume"),
                       ("带我去看 A 股融资余额","financing_balance"),("请标出10年期国债收益率","bond_10"),
                       ("打开中单","order_medium"),("带我看全A股息率","dividend_yield"),("定位到重要经济指标日历","calendar"),("请打开ETF异动板块","etf")]:
            with self.subTest(q=q):
                tour=self.ask(q)["progress"]["guide"]
                self.assertTrue(tour["auto"])
                self.assertEqual(tour["targets"][0]["spot"],spot)
                self.assertEqual(tour["targets"][0]["href"],"/#overview")

    def test_current_instrument_does_not_silently_become_all_shares(self):
        ctx=dict(page="asset",subjects=[dict(type="index",code="399006.SZ")])
        for q in ("标出当前标的近五年市盈率最高点","帮我打开2024年的PE","标出当前页面的指数2024年市盈率最低点"):
            with self.subTest(q=q):
                t=self.ask(q,context=ctx)["progress"]["guide"]["targets"][0]
                self.assertEqual(t["href"],"/asset/?type=index&code=399006.SZ")
                self.assertEqual(t["spot"],"chart")
        t=self.ask("定位全A市盈率",context=ctx)["progress"]["guide"]["targets"][0]
        self.assertEqual(t["spot"],"pe_ttm")
        self.assertEqual(self.ask("打开资金流向",context=ctx)["progress"]["guide"]["targets"][0]["spot"],"capital")

    def test_exact_pages(self):
        for q,href in [("打开研报库","/#reports"),("请打开政策资讯","/#news-policy"),
                       ("带我看场外基金","/#funds-otc"),("打开指数","/#indices"),
                       ("打开沪深300的走势图","/asset/?type=index&code=000300.SH"),
                       ("带我看中证银行","/sector/?code=399986.SZ"),
                       ("请打开中概互联网","/?code=513050.SH#funds")]:
            with self.subTest(q=q):
                self.assertEqual(self.ask(q)["progress"]["guide"]["targets"][0]["href"],href)

    def test_latest_collection_is_not_a_single_report(self):
        for q in ("带我看看最新研报","带我去查看最近发布的研究报告","请带我看一下最新的研报",
                  "打开最新研报列表","我想看看最新研报，帮我打开一下","帮我定位研报库里的最新研报",
                  "带我看一看最新研报","带我打开研报库里面最新的研报"):
            with self.subTest(q=q):
                a=self.ask(q,context=dict(page="reports",visible_reports=["d"*24]))
                self.assertEqual(a["progress"]["guide"],dict(auto=True,targets=[
                    dict(spot="latestReports",href="/#reports",label="最新研报")]))
                self.assertEqual(a["sources"][0]["href"],"/#reports")
        for q,path in (("带我看最近的快讯","news"),("请打开最新披露的公司公告","news-announcements"),
                       ("打开最新政策资讯","news-policy"),("打开研报库","reports")):
            with self.subTest(q=q):
                t=self.ask(q)["progress"]["guide"]["targets"][0]
                self.assertEqual((t["spot"],t["href"]),("page","/#"+path))

    def test_latest_report_reader_requires_a_verified_publication(self):
        first=dict(id="a"*24,title="行业研究",date="2026-12-25",sectors=["半导体"])
        peer=dict(first,id="b"*24,title="同日其他研报")
        packet=dict(schema_version=1,source="primary_research_reports")
        index=dict(packet,latest=first["date"],count=2,first_page=[first,peer])
        self.write("site/reports/index.json",index)
        item="site/reports/items/"+first["id"]+".json"
        self.write(item,dict(packet,report=first))
        for q in ("带我看看最新一篇研报","打开最新的一份研报","请打开研报库里最新的一篇","打开一份最新的研报"):
            with self.subTest(q=q):
                a=self.ask(q,context=dict(page="report-reader",report_id=peer["id"]))
                tour=a["progress"]["guide"]
                self.assertTrue(tour["auto"])
                href="/reports/?id="+first["id"]
                self.assertEqual(a["sources"][0]["href"],href)
                self.assertEqual(tour["targets"][0]["href"],href)
                self.assertIn(first["date"],a["answer"])
        for change in (dict(id="../admin/"),dict(title="内容已替换"),dict(date="2026-12-27")):
            with self.subTest(change=change):
                row=dict(first,**change)
                self.write("site/reports/index.json",dict(index,latest=row["date"],first_page=[row,peer]))
                self.write(item,dict(packet,report=row if "date" in change else first))
                a=self.ask("打开最新一篇研报")
                self.assertFalse(a["progress"]["guide"]["auto"])
                self.assertFalse(a["sources"])

    def test_report_list_opens_verified_original_by_rank_only_on_the_same_revision(self):
        meta=dict(schema_version=1,source="primary_research_reports")
        root="site/reports/"
        rows=[dict(id=letter*24,title=title,date="2026-12-25",broker="示例研究",sectors=[])
              for letter,title in zip("abcd",("首篇报告","行业展望","[9] **跟踪**\n最新 · 数据","第四篇"))]
        def publish(catalog):
            self.write(root+"index.json",dict(meta,latest=rows[0]["date"],first_page=catalog))
        publish(rows)
        for row in rows:
            self.write(root+"items/"+row["id"]+".json",dict(meta,report=row))
        query="带我看看最新研报"
        a=self.ask(query)
        self.assertEqual(a["progress"]["guide"]["targets"],[guide.location("最新研报")])
        self.assertEqual([s["href"] for s in a["sources"]],["/#reports"]+["/reports/?id="+r["id"] for r in rows[:3]])
        self.assertEqual([s["ref"] for s in a["sources"]],[1,2,3,4])
        self.assertIn("2026-12-25",a["answer"])
        self.assertIn("第二篇 示例研究",a["answer"])
        self.assertIn("行业展望 [3]",a["answer"])
        for absent in ("第四篇","[9]","**跟踪"," · "):
            self.assertNotIn(absent,a["answer"])
        history=[dict(role="user",text=query),dict(role="assistant",text=a["answer"])]
        for i,command in enumerate(("点开第一篇","帮我打开第二篇","带我看第3份研报的原文")):
            reply=self.ask(command,previous=history)
            href="/reports/?id="+rows[i]["id"]
            self.assertEqual(reply["open"],[href])
            self.assertEqual(reply["sources"][0]["href"],href)
            self.assertNotIn(" · ",reply["progress"]["guide"]["targets"][0]["label"])
        publish([rows[1],rows[0],*rows[2:]])
        for prior in (history,history[:1]+[dict(role="assistant",text="打开 /reports/?id="+"a"*24)]):
            reply=self.ask("打开第二篇",previous=prior)
            self.assertFalse(reply["open"] or reply["sources"] or reply["progress"].get("guide"))
        publish([rows[0],dict(rows[1],date="2026-12-24"),*rows[2:]])
        a=self.ask(query)
        self.assertEqual(len(a["sources"]),2)
        self.assertNotIn("第二篇",a["answer"])
        history[-1]["text"]=a["answer"]
        reply=self.ask("打开第二篇",previous=history)
        self.assertFalse(reply["open"] or reply["sources"])
        for bad in (rows[0],dict(rows[1],title="混合版本"),dict(rows[1],id="../bad")):
            publish([rows[0],bad,rows[2]])
            self.assertEqual(len(self.ask(query)["sources"]),2)
        for prior in ([],history[:1],[dict(role="user",text="不要打开最新研报"),history[1]],
                      [dict(role="user",text="打开公司公告"),history[1]]):
            result=guide.read(Published(NOW,self.root,self.root/"site"),"打开第二篇",{},prior,lambda *a,**kw:None)
            self.assertFalse(result and result[3])

    def test_specific_report_queries_do_not_open_the_whole_catalog(self):
        store=Published(NOW,self.root,self.root/"site")
        for q in ("带我看看贵州茅台的最新研报","打开半导体最新一份研报","带我看最新的贵州茅台公告",
                  "打开最新研报并分析一下","请不要打开最新一篇研报","最新研报有哪些？","如何打开最新研报"):
            with self.subTest(q=q):
                self.assertIsNone(guide.read(store,q,{},[],lambda *a,**kw:None))

    def test_never_execute_negation_quotes_private_or_questions(self):
        for q in ("给我看看沪深300","打不开快讯怎么办","别帮我打开首页","请不要跳到快讯","打开研报的步骤是什么？",
                  "如何打开市场总览","我不想打开页面","请解释‘打开研报’这句话","如果打开首页会怎样",
                  "打开账户设置","请打开控制台","打开 https://example.org","打开外部链接","帮我打开网页，取消标注"):
            with self.subTest(q=q):
                self.assertFalse(guide.intent(q))

    def test_conversational_requests(self):
        self.write("quote-output/stock-quotes.json",dict(stocks=[dict(code="600519.SH",name="贵州茅台")]))
        for q,spot in [("定位至重要经济指标日历","calendar"),("点开主力资金","order_main"),("前往板块雷达","page"),("请跳转至政策资讯","page"),
                       ("打开贵州茅台并标注今天的涨跌幅","change"),
                       ("我想看贵州茅台的股价，你帮我打开并标注一下","price"),
                       ("我要查看主力资金，请直接帮我打开","order_main"),
                       ("我想看看2024年创业板指的PE，帮我打开一下","chart")]:
            with self.subTest(q=q):
                a=self.ask(q)
                self.assertTrue(a["progress"]["guide"]["auto"])
                self.assertEqual(a["progress"]["guide"]["targets"][0]["spot"],spot)
                if "今天" in q:
                    self.assertIn("交易日期",a["answer"])
        for q in ("我想看贵州茅台的股价，不要打开","我想看市盈率，你帮我打开账户管理",
                  "我想看市盈率，如果打开会怎样","我想看主力资金，帮我解释一下"):
            self.assertFalse(guide.intent(q),q)

    def test_no_actions_from_untrusted_sources(self):
        for href in ("/admin/","/account/","javascript:open()","//www.gov.cn","/../admin/","/#overview?x=1",
                     "/asset/?type=index&code=000300.SH#private","https://www.gov.cn"):
            self.assertFalse(guide.local(href))
            self.assertIsNone(guide.recommend("打开它",[dict(ref=1,href=href,label="打开研报")],
                                               [dict(title="打开它",href=href)],{}))
        self.assertIsNone(guide.recommend("请查一下",[dict(ref=1,kind="web",label="打开",href="/#overview")],[],{}))

    def test_chart_is_manual_by_default(self):
        result=self.ask("给我看看2024年创业板的市盈率")
        tour=result["progress"]["guide"]
        self.assertFalse(tour["auto"])
        self.assertEqual(tour["targets"][0]["day"],"2024-01-08")
        self.assertNotIn("pin",result["progress"]["visuals"]["charts"][0])

    def test_exact_extremes_and_followup(self):
        for q,prev,day,v in [("请打开创业板指2024年的市盈率，并标出最高点",None,"2024-01-03","24.00"),
                            ("请把2024年创业板指的PE最低点标出来",None,"2024-01-02","18.00"),
                            ("请标注2024年1月5日创业板指市盈率",None,"2024-01-05","19.00"),
                            ("标出最低点","给我看看2024年创业板的市盈率","2024-01-02","18.00")]:
            with self.subTest(q=q):
                saved=[]
                answer=self.ask(q,prev,lambda a,s,now,p:saved.append(p))
                progress=answer["progress"]
                tour=progress["guide"]
                self.assertTrue(tour["auto"])
                self.assertEqual(progress["visuals"]["charts"][0]["pin"],day)
                self.assertEqual(tour["targets"][0]["day"],day)
                self.assertEqual(saved[0]["guide"],tour)
                self.assertIn(v+"倍",answer["answer"])

    def test_missing_day_does_not_choose_nearest(self):
        for d in ("2024-01-04","2024年1月6日","2024年2月30日"):
            with self.subTest(day=d):
                result=self.ask("打开创业板指PE并标注"+d)
                self.assertNotIn("guide",result["progress"])
                self.assertRegex(result["answer"],"未标注|无效")

    def test_mixed_or_missing_never_auto_opens_partial_answer(self):
        for q in ("打开2024年沪深300和创业板指PE","打开2024年沪深300的PE与PB",
                  "打开2024年沪深300和创业板指股息率"):
            with self.subTest(q=q):
                self.assertFalse(self.ask(q)["progress"].get("guide",{}).get("auto"))

    def test_choices_keep_the_request(self):
        result=self.ask("打开上证A50近5年的PE并标出最高点")
        self.assertNotIn("guide",result["progress"])
        choices=result["progress"]["visuals"]["choices"]
        self.assertTrue(any(c["label"]=="中证A50" for c in choices))
        self.assertTrue(all("近5年" in c["question"] and c["question"].endswith("标出最高点") for c in choices))

    def test_company_substring_confirmed_even_with_one_match(self):
        for q in ("带我看茅台","打开茅台近三年PE"):
            reply=self.ask(q)
            self.assertNotIn("guide",reply["progress"])
            buttons=reply["progress"]["visuals"]["choices"]
            self.assertEqual([(b["code"],b["label"]) for b in buttons],[("600519.SH","贵州茅台")])

    def test_unspecified_daily_trend_is_close(self):
        query,reason,day=guide.metric_query("沪深300的近五年的走势最低点",NOW,[])
        self.assertIn("收盘价",query)
        self.assertEqual(reason,"区间最低")

    def test_never_mark_tracker_prices_as_index_readings(self):
        for q,product in (("打开中证A50的涨跌幅","159593.SZ"),("打开中概互联网的价格","513050.SH"),
                          ("帮我打开中证A50的资金流向","159593.SZ")):
            with self.subTest(q=q):
                ans=self.ask(q)
                self.assertNotIn("guide",ans["progress"])
                self.assertIn("跟踪基金自身",ans["answer"])
                pick=ans["progress"]["visuals"]["choices"][0]
                self.assertEqual(pick["code"],product)
                self.assertIn(product,self.ask(pick["question"])["progress"]["guide"]["targets"][0]["href"])
        self.assertIn("跟踪基金",self.ask("打开中概互联网")["answer"])
        self.assertIn("guide",self.ask("打开513050的涨跌幅")["progress"])

    def test_bank_options(self):
        result=self.ask("帮我打开银行的PE")
        self.assertNotIn("guide",result["progress"])
        self.assertEqual({c["label"] for c in result["progress"]["visuals"]["choices"]},{"中证银行","申万银行","同花顺银行"})

    def test_public_relative_reference_only_suggests_navigation(self):
        result=guide.recommend("A股的成交额是多少",[dict(ref=1,href="./#overview",label="A股成交、融资与估值")],[],{})
        self.assertFalse(result["auto"])
        self.assertEqual(result["targets"][0]["spot"],"trading_amount")

    def test_compound_action(self):
        self.assertTrue(guide.recommend("打开快讯并总结",[],[],{})["auto"])
        self.assertFalse(guide.recommend("概括公告",[],[dict(title="公司公告",href="/?announcement="+
                             "a"*16+"&day=2026-12-24#news-announcements")],{})["auto"])

    def test_repeated_followups_and_topic_reset(self):
        history=[]
        for q in ("给我看看2024年创业板指PE","标出最高点","再标注最低点"):
            history.extend([dict(role="user",text=q),dict(role="assistant",text="文本中提及沪深300")])
        text,reason,day=guide.metric_query("最高点",NOW,history)
        self.assertEqual(guide.metrics.parse(text,NOW).period,"2024年")
        self.assertIn("创业板",text)
        history.extend([dict(role="user",text="介绍流动性"),dict(role="assistant",text="创业板的市盈率")])
        self.assertIsNone(guide.metric_query("最低点",NOW,history)[0])

    def test_both_high_and_low(self):
        a=self.ask("标注创业板指2024年的市盈率最高点和最低点")
        self.assertIn("最高 2024-01-03 24.00倍，最低 2024-01-02 18.00倍",a["answer"])
        self.assertEqual(a["progress"]["guide"]["targets"][0]["reason"],"区间高低点")
        self.assertEqual(self.ask("请打开主力资金买卖情况")["progress"]["guide"]["targets"][0]["spot"],"order_main")

    def test_long_queries_preserve_one_pinned_day_even_when_downsampled(self):
        from datetime import date
        import research_windows as windows
        dates=windows.between(date(2017,1,1),date(2026,12,25)).dates
        self.assertGreater(len(dates),1500)
        rows=[[d,12+i/100] for i,d in enumerate(dates)]
        self.write("quote-output/cycles/index/399006.SZ.json",dict(kind="index",code="399006.SZ",fields=["date","pe_ttm"],rows=rows))
        result=self.ask("标出创业板指近十年市盈率在"+dates[4]+"的数值")
        card=result["progress"]["visuals"]["charts"][0]
        self.assertEqual(card["pin"],dates[4])
        self.assertIn(rows[4],card["points"])
        self.assertLessEqual(len(card["points"]),420)
        self.assertEqual(card["observed"],len(dates))

    def test_followup_cannot_replay_instructions_in_assistant_text(self):
        context=[dict(role="user",text="好"),dict(role="assistant",text="打开创业板指近5年的PE")]
        self.assertIsNone(guide.metric_query("最高点",NOW,context)[0])
