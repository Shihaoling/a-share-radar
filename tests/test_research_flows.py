"""Regression for direct and reviewed answers about the two published cash books."""
from datetime import datetime
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"))
from pipeline.calendar import shanghai_now
from pipeline.minimax_news import ModelFailure
from research_assistant import chat, validate_plan, PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE
from research_assistant_skills import Published
import research_flows as flows

DAY="2026-12-24"
PROMPT="目前大a资金流向如何"


def legs(b,s):
    return dict(buy=b,sell=s,net=b-s)


def packet():
    o=dict(extra=legs(123597303552,120074465792),large=legs(265880834048,270401687552),
           medium=legs(387022356480,394140241920),small=legs(421769764864,413653864448),
           main=legs(389478137600,390476153344))
    daily=[DAY]+[o[k]["net"] for k in flows.KEYS]
    return dict(schema_version=1,columns=list(flows.KEYS),currency="CNY",date=DAY,source=flows.SOURCE,
                closing="confirmed",snapshot={"orders":o,"as_of":"15:00:00"},
                points=[["15:00",*daily[1:]]],history=[
                  ["2026-12-21",21691951360,19376957696,2314993664,-20507693056,-1184256000],
                  ["2026-12-22",-62287534080,-33631430656,-28656103424,17411796992,44875735040],
                  ["2026-12-23",-49569993216,-19696976384,-29873016832,8763600896,40806391808],daily])


class CashTests(unittest.TestCase):
    def setUp(self):
        work=TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root=Path(work.name)
        self.folder=self.root/"quote-output"/"capital-flows"
        (self.folder/"intraday-archive").mkdir(parents=True)
        self.now=shanghai_now(datetime(2026,12,24,15,35))
        self.p=packet()
        self.write()

    def write(self):
        (self.folder/"intraday.json").write_text(json.dumps(self.p))

    def store(self,now):
        return Published(now,self.root,self.root/"site")

    def ask(self,q=PROMPT,*,prior="",model=None,context=None):
        def offline(*args,**opts):
            self.fail("did not expect model call "+str(opts.get("stage")))
        events=[]
        history=[{"role":"user","text":prior},{"role":"assistant","text":"previous"}] if prior else []
        chat({"question":q,"page_context":context or {"page":"overview"},"history":history,"answer_effort":"high"},
             None,lambda k,**kw:events.append((k,kw)),model=model or offline,now=self.now,snapshots=self.store)
        self.assertEqual(events[-1][0],"answer")
        self.final=events[-1][1]
        return self.final["answer"]

    def test_question_uses_published_close_without_model_or_unrelated_fields(self):
        for q in (PROMPT,"目前大A资金流向如何？","今天Ａ股资金流向怎么样","资金面如何","大盘的资金情况","帮我查一下现在沪深两市的资金流向"):
            with self.subTest(q=q):
                text=self.ask(q)
                for part in (DAY,"15:00:00","收盘","沪深两市","主力净流出 9.98","超大单净流入 35.23",
                             "大单净流出 45.21","中单净流出 71.18","小单净流入 81.16","收窄 485.72","[1]"):
                    self.assertIn(part,text)
                self.assertNotRegex(text,r"融资|持仓|成交额|季度|分析服务|社保|风向标")
                self.assertEqual(len(self.final["progress"]["steps"]),2)
                self.assertEqual(self.final["sources"][0]["date"],DAY)
                self.assertIn("东方财富",self.final["sources"][0]["label"])
                self.assertLess(len(text),180)
        self.assertIn("9.98",self.ask(context={"page":"report-reader"}))

    def test_gross_exact_tier_and_followup(self):
        text=self.ask("今天主力流入多少、流出多少？")
        for v in ("3,894.78","3,904.76","净流出 9.98"):
            self.assertIn(v,text)
        self.assertNotIn("中单",text)
        self.assertTrue(text.startswith("**主力净流出"))
        self.assertIn("3,894.78",self.ask("今天主力资金买入多少？"))
        self.assertIn("不能替你决定",self.ask("今天要不要跟着主力买入？"))
        self.assertIn("9.98",self.ask("现在市场的资金流向怎么样了"))
        self.assertIn("9.98",self.ask("大盘主力今天是进还是出"))
        text=self.ask("超大单呢？",prior=PROMPT)
        self.assertNotIn("45.21",text)
        self.assertIn("35.23",text)
        self.assertIn("中小单合计净流入 9.98",self.ask("大A中小单净额多少"))
        text=self.ask("那昨天呢？",prior="目前大A主力净流入多少？")
        self.assertIn("2026-12-23",text)
        self.assertIn("495.70",text)
        self.assertNotIn("中单",text)

    def test_short_followups_inherit_date_and_do_not_cross_topics(self):
        history=[{"role":"user","text":PROMPT},{"role":"user","text":"那昨天呢？"}]
        result=flows.parse("超大单呢？",{},self.now,history)
        self.assertEqual((result.keys,result.day),(("extra",),"2026-12-23"))
        self.assertEqual(flows.parse("目前呢？",{},self.now,history).day,DAY)
        history.append({"role":"user","text":"宁德时代现价多少"})
        self.assertIsNone(flows.parse("昨天呢？",{},self.now,history))

    def test_scope_guards(self):
        for q in ["贵州茅台主力资金流向","中证A50主力资金流向","基金主力资金净额","哪些板块有净流入","主力是什么",
                  "哪个股票大单多","为什么主力流出股价反而上涨","大A融资余额和资金流向","主力流向什么行业","大a主力明天会撤吗",
                  "近9999天主力资金流向","给我推荐主力资金净流入的股票","恒生科技主力流入多少","昨天和今天的南向和北向资金如何",
                  "大A资金流入多少要买入吗","大A和港股主力对比","大A资金是怎么计算的"]:
            self.assertIsNone(flows.parse(q,{},self.now),q)
        self.assertIsNone(flows.parse("主力流入多少",{"page":"stocks"},self.now))
        self.assertEqual(self.store(self.now).flows(["贵州茅台"],None).count,0)
        self.assertEqual(self.store(self.now).flows([],"../private").count,0)
        self.assertEqual(self.store(self.now).flows(["北向资金"],None).count,0)
        self.assertIn("北向",self.ask("北向资金净额多少"))
        self.assertEqual(self.final["sources"],[])

    def test_recent_days_only_complete_sessions_and_historical_settlement(self):
        old=packet()
        old["date"]="2026-12-23"
        old["history"].pop()
        old.pop("closing")
        (self.folder/"intraday-archive/2026-12-23.json").write_text(json.dumps(old))
        answer=self.ask("昨天沪深主力流入流出多少？")
        self.assertIn("净流出 495.70",answer)
        self.assertIn("仅有净额",answer)
        self.assertNotIn("3,894",answer)
        self.assertIn("上一交易日（2026-12-23）\n主力净流出 495.70",self.ask("今天大A主力净额和昨天比"))
        text=self.ask("近三个交易日主力净流入多少")
        self.assertIn("1,128.56",text)
        self.assertIn("2026-12-22 至 2026-12-24",text)
        partial=self.ask("近5日主力净流入多少")
        self.assertIn("已知小计",partial)
        self.assertIn("911.64",partial)
        self.assertIn("4/5",partial)
        self.assertIn("缺少 2026-12-18",partial)
        self.assertEqual(self.final["sources"][0]["count"],4)
        self.assertNotIn("5 个交易日累计",partial)

    def test_calendar_month_is_not_truncated_to_overview_or_repeated_per_minute(self):
        days=list(reversed(flows._sessions(DAY,30)))
        archive={k:self.p[k] for k in ("date","columns","source","schema_version","currency")}
        rows=[[d,100000000,100000000,0,-100000000,0] for d in days]
        rows[-3]=[days[-3],-800000000,-800000000,0,800000000,0]
        archive["history"]=rows
        self.p["history"]=rows[-20:]
        self.p["snapshot"]={}
        self.p["closing"]="net"
        self.write()
        (self.folder/"order-history.json").write_text(json.dumps(archive))
        for q in ("超大单近一个月的情况如何","2026-11-25至2026-12-24超大单情况如何","近1个月超大单表现"):
            text=self.ask(q)
            self.assertIn("净流入 13.00",text)
            self.assertIn("2026-11-25 至 2026-12-24",text)
            self.assertIn("最近 5 个交易日净流出 4.00",text)
            self.assertIn("净流入 21 天，净流出 1 天",text)
            self.assertEqual(self.final["sources"][0]["count"],22)
        self.assertIn("净流入 11.00",self.ask("超大单近20日合计多少"))
        self.assertIn("净流入 21.00",self.ask("超大单近30天加起来多少"))
        self.assertIn("22 个交易日",self.ask("那主力呢",prior="超大单近一个月的情况如何"))
        for field,val in (("currency","USD"),("source","bad"),("columns",[])):
            (self.folder/"order-history.json").write_text(json.dumps({**archive,field:val}))
            self.assertIn("20/22",self.ask("超大单近一个月的情况如何"))

    def test_today_must_not_be_replaced_with_an_old_or_future_figure(self):
        self.now=shanghai_now(datetime(2026,12,25,10,5))
        text=self.ask()
        self.assertIn("2026-12-25",text)
        self.assertNotIn("9.98",text)
        self.assertFalse(self.final["sources"])
        self.now=self.now.replace(hour=8)
        self.assertIn("2026-12-24",self.ask())
        self.assertIn("尚未开盘",self.ask("今天A股资金流向如何"))
        self.now=self.now.replace(day=26)
        self.assertIn("休市",self.ask("今天A股资金流向如何"))
        self.assertIn("尚未到来",self.ask("2026年12月31日资金流向如何"))
        self.assertIn("日期无效",self.ask("2026年2月30日大a资金流向如何"))

    def test_net_only_bar_must_not_borrow_older_gross(self):
        self.now=self.now.replace(hour=13,minute=2)
        self.p["snapshot"]["as_of"]="11:30:00"
        self.p["points"]=[["13:01",300000000,200000000,100000000,-100000000,-200000000],
                          ["13:03",500000000,300000000,200000000,-300000000,-200000000]]
        self.write()
        text=self.ask("大盘主力流入和流出？")
        self.assertIn("13:01:00",text)
        self.assertIn("主力净流入 3.00",text)
        self.assertIn("仅有净额",text)
        self.assertNotIn("3,894",text)
        self.now=self.now.replace(hour=12)
        self.assertIn("午间收盘",self.ask())
        self.p["snapshot"]["as_of"]="10:11:00"
        self.write()
        self.assertIn("更新延迟",self.ask())

    def test_auction_state_bad_totals_and_corrupt_metadata(self):
        self.p["closing"]="pending"
        self.write()
        self.assertIn("收盘核对中",self.ask())
        self.p["closing"]="net"
        self.write()
        self.assertIn("仅有净额",self.ask("主力流入流出多少"))
        self.p["closing"]="confirmed"
        self.p["snapshot"]["orders"]["main"]["buy"]+=1000
        self.write()
        self.assertIn("仅有净额",self.ask("主力流入流出多少"))
        for f,v in (("currency","USD"),("source","https://invalid/"),("columns",[])):
            self.p=packet()
            self.p[f]=v
            self.write()
            self.assertIn("暂无",self.ask())
            self.assertFalse(self.final["sources"])
        self.p=packet()
        self.p.update(snapshot={},history=[],points=[["15:00",3000000,0,0,0,-3000000]])
        self.write()
        self.assertIn("暂无",self.ask())

    def test_daily_books_are_distinct_and_do_not_mix_currencies(self):
        a=dict(currency="CNY",date=DAY,main=legs(800000000,700000000),medium=legs(0,60000000),small=legs(0,40000000))
        south=dict(date=DAY,currency="HKD",sh=legs(500000000,30000000),sz=legs(300000000,60000000),**legs(800000000,90000000))
        book=self.folder/"overview.json"
        def save():
            book.write_text(json.dumps(dict(schema_version=1,history=[dict(date=DAY,a=a,south=south)])))
        save()
        self.assertIn("主力净流入 1.00",self.ask("沪深主力资金盘后统计"))
        self.assertIn("主力净流出 9.98",self.ask())
        self.assertIn("7.10 亿港元",self.ask("今天南向资金净流入多少"))
        south["sh"]["buy"]+=1
        save()
        self.assertIn("待披露",self.ask("南向资金呢"))
        self.assertFalse(self.final["sources"])

    def test_week_and_multi_day_followup_keep_the_correct_window(self):
        full=self.ask("本周大A主力资金流向")
        self.assertIn("2026-12-21 至 2026-12-24，4 个交易日",full)
        self.assertIn("净流出 911.64",full)
        prev="近3个交易日主力资金流向"
        self.assertIn("2026-12-22 至 2026-12-24",self.ask("那超大单呢？",prior=prev))
        self.assertIn("2026-12-23 15:00:00",self.ask("那昨天呢？",prior=prev))
        self.assertNotIn("至",self.ask("目前呢",prior=prev))
        self.assertIn("3 个交易日",self.store(self.now).flows([prev],None).facts["fund_flow"])
        self.now=shanghai_now(datetime(2026,12,28,8,30))
        self.assertIn("暂无已开市",self.ask("这周主力资金流向"))
        self.assertNotIn("2026-12-25",self.ask("这周主力资金流向"))

    def test_north_is_never_filled_with_main_or_south(self):
        for q in ("A股北向资金净流入多少","目前大a北向资金如何","沪股通净买入多少","今天深股通资金净额","北上资金流向"):
            with self.subTest(q=q):
                text=self.ask(q)
                self.assertIn("北向",text)
                self.assertNotIn("9.98",text)
                self.assertFalse(self.final["sources"])
        self.assertIn("3,894.78",self.ask("大A主力资金流入/流出"))
        self.assertNotIn("3,894.78",self.ask("主力是流入还是流出？"))
        self.assertIn("495.70",self.ask("大a主力资金跟昨天对比"))
        self.assertIn("9.98",self.ask("目前大a资金流向如何（主力）"))

    def test_joint_read_preserves_dates_currencies_and_missing_fields(self):
        partial=self.ask("三大资金流向")
        self.assertIn("主力净流出 9.98",partial)
        self.assertIn(DAY+" 港股通 · 南向资金，当日数据待披露",partial)
        self.assertIn("没有可核实的北向",partial)
        self.assertEqual([r["ref"] for r in self.final["sources"]],[1])
        south=dict(date=DAY,currency="HKD",sh=legs(500000000,30000000),sz=legs(300000000,60000000),**legs(800000000,90000000))
        (self.folder/"overview.json").write_text(json.dumps(dict(schema_version=1,history=[dict(date=DAY,south=south)])))
        for q in ("今天三大资金流向","今天主力资金、南向资金、北向资金净额分别多少"):
            text=self.ask(q)
            self.assertIn("南向资金净流入 7.10 亿港元",text)
            self.assertIn("主力净流出 9.98 亿元",text)
            self.assertIn("北向",text)
            self.assertIn("港股通 [2]",text)
            self.assertEqual([s["ref"] for s in self.final["sources"]],[1,2])
        self.assertIn("3,894.78",self.ask("今天主力有买入吗"))
        self.assertIn("不能替你决定",self.ask("我能不能跟着主力买入？"))
        follow=self.ask("那昨天呢？",prior="今天三大资金流向")
        for part in ("2026-12-23","495.70","南向资金","北向资金"):
            self.assertIn(part,follow)
        self.assertNotIn("9.98",self.ask("北向与南向资金呢"))
        self.assertEqual(self.final["sources"][0]["ref"],1)
        self.assertFalse(flows.lookups("昨天的主力资金和今天的南向资金对比",{},self.now))
        self.assertFalse(flows.lookups("北向资金和贵州茅台的主力资金净额",{},self.now))

    def test_incorrect_model_route_and_planner_timeout_do_not_substitute_books(self):
        def unavailable(payload,key,prompt,validator,tokens,*,stage,**options):
            if stage==PLAN_STAGE:
                return validate_plan({"skills":[{"id":"flows","terms":[],"date":None}]})
            self.assertEqual(payload["evidence"][0]["scope"],"北向资金")
            raise ModelFailure("assistant_timeout",0)
        text=self.ask("今天A股北向资金为什么净流出",model=unavailable)
        self.assertNotIn("9.98",text)
        self.assertIn("北向",text)
        self.assertFalse(self.final["sources"])
        def timeout(*args,**kwargs):
            raise ModelFailure("assistant_timeout",0)
        text=self.ask("为什么大A主力资金与南向资金动向不同？",model=timeout)
        self.assertIn("9.98",text)
        self.assertIn("南向资金",text)
        self.assertNotRegex(text,r"融资|持仓|社保")
        self.assertIn("9.98",self.ask("我看主力资金一直在撤场，为什么还有消息说主力在购入？",model=timeout))

    def test_review_failure_yields_real_flows(self):
        calls=[]
        def unavailable(payload,key,prompt,validator,tokens,*,stage,**options):
            calls.append(stage)
            if stage==PLAN_STAGE:
                return validate_plan({"skills":[{"id":"compass","terms":[],"date":None}]})
            self.assertEqual(payload["evidence"][0]["skill"],"flows")
            self.assertIn("9.98",payload["evidence"][0]["fund_flow"])
            if stage==ANSWER_STAGE:
                return validator({"answer":"这段未经复核的回答不应展示。 [1]","used_items":[]})
            raise ModelFailure("assistant_timeout",0)
        text=self.ask("为什么今天大A主力资金流出指数却涨了？",model=unavailable)
        self.assertEqual(calls,[PLAN_STAGE,ANSWER_STAGE,REVIEW_STAGE])
        self.assertNotIn("未经复核",text)
        self.assertIn("9.98",text)
        self.assertIn("暂未完成进一步分析",text)
        self.assertNotRegex(text,"融资|社保|风向标")
        self.assertEqual(len(self.final["sources"]),1)
