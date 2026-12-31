import json
import unittest
import sys
from pathlib import Path
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"deploy/tencent-preview")]
import market_clock as clock
import research_clock as rc
import research_visuals as visuals
import research_native as native
from research_assistant import chat, parse_request, validate_answer
from research_assistant_skills import Published
from research_windows import Range
from research_series import Series, Target
from pipeline.calendar import previous_trading_day

Q="帮我看下目前的两市成交额相对往日此刻是增加了还是降低了"
DAY="2026-12-30"
NOW=datetime.fromisoformat(DAY+"T10:30:43+08:00")
E=10**8

def snapshot(day=DAY,t="10:30:36",value=200):
    return dict(date=day,as_of=day+"T"+t+"+08:00",settled=t[:5]=="15:00",
                advancing=4,declining=3,flat=1,advancing_pct=50,trading_volume=100*E,trading_amount=value*E,
                sh_amount=value*E*.4,sz_amount=value*E*.6,sh_volume=60*E,sz_volume=40*E)

class ClockTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store=self.store=Published(NOW,Path(tmp.name),Path(tmp.name))
        self.folder=store.state/"relay/market-clock"
        self.days=list(clock.sessions(previous_trading_day(NOW.date()),20))
        self.feed=dict(source="sxdata_relay",trade_date=DAY,market_pulse=snapshot(),
                       last_close_pulse=snapshot(self.days[0],"15:00:00",723))
        store.cache[store.out,"stock-quotes.json"]=self.feed
        self.rows=[dict(date=d,sh_amount=241*E,sz_amount=482*E,sh_volume=241*E,sz_volume=241*E,
                        up_count=6,down_count=1,flat_count=1,advancing_pct=75)
                   for d in self.days]
        store.cache[store.out,"market-fundamentals.json"]={"history":self.rows}
        for k,code in enumerate(clock.CODES):
            store.cache[self.folder,code+".json"]={d:[[(i+1)*(1+k)*E,(i+1)*E] for i in range(241)] for d in self.days}
        store.cache[self.folder,DAY+".json"]={m:snapshot(t=m+":31",value=value) for m,value in
                                         (("10:27",195),("10:29",199),("10:30",200),("10:31",201))}
        self.sh,self.sz=[store.cache[self.folder,code+".json"] for code in clock.CODES]

    def ask(self,q=Q,last=None):
        events=[]
        req=parse_request(json.dumps(dict(question=q,page_context={"page":"overview"},
                         history=[{"role":"user","text":last},{"role":"assistant","text":"回答"}] if last else [])))
        def fail(*a,**kw):
            self.fail("A local comparison must not consume a model or a search request")
        fail.native_tools=True
        chat(req,None,lambda k,**v:events.append((k,v)),now=self.store.now,snapshots=lambda t:self.store,model=fail)
        self.assertEqual(events[-1][0],"answer")
        return events[-1][1]

    def card(self,**kw):
        return self.ask(**kw)["progress"]["visuals"]["comparisons"][0]

    def test_actual_question_uses_this_minute_not_the_closing_total(self):
        r=self.ask()
        self.assertIn("10:30:36",r["answer"])
        self.assertIn("增加 17.00 亿元（9.29%）",r["answer"])
        self.assertNotIn("723",r["answer"])
        self.assertEqual(r["sources"][0]["count"],21)
        c=r["progress"]["visuals"]["comparisons"][0]
        self.assertEqual(c["history"],[[d,183] for d in reversed(self.days)])
        self.assertEqual([b["observed"] for b in c["baselines"]],[1,5,20])
        self.assertEqual(c["trace"],[["10:27",195,174],["10:28",None,177],["10:29",199,180],["10:30",200,183]])

    def test_scope_clock_followups_and_joint_metrics(self):
        self.assertEqual(self.card(q="那成交量呢",last=Q)["current"],100)
        self.assertEqual(self.card(q="那只看沪市呢",last=Q)["current"],80)
        self.assertEqual(self.card(q="那10:29呢",last=Q)["current"],199)
        self.assertEqual(self.card(q="那和前天比呢",last=Q)["history"],[[self.days[1],183]])
        q="深市成交量和成交额比前 5 个交易日同一时刻增了多少"
        cards=self.ask(q)["progress"]["visuals"]["comparisons"]
        self.assertEqual([(c["unit"],c["current"],len(c["history"]),c["history"][-1][1]) for c in cards],
                         [("亿股",40,5,61),("亿元",120,5,122)])
        self.assertEqual(rc.parse("昨天下午两点半和今天两市成交额比").hm,"14:30")
        self.assertEqual(rc.parse("两市成交额比昨天上午十点零五分").hm,"10:05")
        self.assertEqual(rc.parse("两市成交额比昨天上午收盘").hm,"11:30")

    def test_no_zero_fill_on_date_mismatch_scale_gap_or_incomplete_market(self):
        self.sz.pop(self.days[0])
        self.rows[1]["sh_volume"]*=100
        self.sh[self.days[2]].pop()
        self.rows.append(self.rows[3])
        self.sz[self.days[4]][10][0]=-1
        r=self.ask()
        self.assertIn("15/20",r["answer"])
        c=r["progress"]["visuals"]["comparisons"][0]
        self.assertEqual(c["history"][-5:],[[d,None] for d in reversed(self.days[:5])])
        self.assertEqual(c["baselines"],[dict(label="前 20 日中可比的 15 日均值",days=20,observed=15,value=183,upper=186)])
        self.assertFalse(c["trace"])
        self.sh.clear()
        r=self.ask()
        self.assertNotIn("visuals",r["progress"])
        self.assertIn("无法判断",r["answer"])
        self.assertIn("不能直接",r["answer"])
        self.assertNotIn("增加",r["answer"])

    def test_wrong_time_and_premature_close(self):
        self.assertIn("还没到",self.ask("今天两市成交额14:35比昨天")["answer"])
        self.assertIn("交易时段",self.ask("今天两市成交额12:35比昨天")["answer"])
        self.assertIn("暂无",self.ask("今天两市成交额10:28比昨天")["answer"])
        self.feed["market_pulse"]["as_of"]=DAY+"T10:55:00+08:00"
        self.assertNotIn("visuals",self.ask()["progress"])
        self.store.now=NOW.replace(hour=15)
        self.feed["market_pulse"]=dict(snapshot(t="15:00:00"),settled=False)
        self.assertIn("收盘确认",self.ask()["answer"])

    def test_off_hours_breadth_and_recent_snapshot(self):
        self.assertNotIn("visuals",self.ask("两市上涨家数跟昨天比")["progress"])
        self.store.now=NOW.replace(hour=16)
        self.feed["market_pulse"]=snapshot(t="15:00:00",value=700)
        self.feed["last_close_pulse"].update(advancing=6,declining=1,advancing_pct=75)
        r=self.ask("两市上涨家数和上涨占比比往常如何")
        self.assertIn("下降 25.00 个百分点",r["answer"])
        self.assertEqual(self.card()["history"][-1],[self.days[0],723])
        self.store.now=NOW.replace(hour=8)
        self.assertEqual(self.card()["date"],self.days[0])
        self.assertIn("当前休市",self.ask()["answer"])

    def test_recovered_history_only_for_completed_day(self):
        for d in [self.sh,self.sz]:
            d[DAY]=d[self.days[0]]
        self.rows.append(dict(self.rows[0],date=DAY))
        q="今天两市成交额10:20比昨天同期"
        self.assertNotIn("visuals",self.ask(q)["progress"])
        self.store.now=NOW.replace(hour=16)
        self.assertEqual(self.card(q=q)["current"],153)
        self.rows[-1]['sh_amount']=0
        self.assertNotIn("visuals",self.ask(q)["progress"])

    def test_minute_boundaries_take_precedence_after_close(self):
        for d in (self.sh,self.sz):
            d[DAY]=d[self.days[0]]
        self.rows.append(dict(self.rows[0],date=DAY))
        self.store.now=NOW.replace(hour=17)
        # Later intra-minute samples exist for both days. Neither may
        # replace the corresponding reconciled minute boundary.
        self.store.cache[self.folder,self.days[0]+".json"]={"10:30":snapshot(self.days[0],"10:30:57",211)}
        q="两市成交额10:30比往日同时如何"
        reply=self.ask(q)
        c=reply["progress"]["visuals"]["comparisons"][0]
        self.assertEqual((c["current"],c["at"]),(183,"10:30:00"))
        self.assertEqual(c["history"][-1],[self.days[0],183])
        self.assertEqual(c["trace"],[[t,3*(i+1),3*(i+1)] for i,t in enumerate(clock.TAPE[:61])])
        self.assertNotIn("upper",c["baselines"][0])
        self.assertIn("持平",reply["answer"])
        self.assertNotIn("秒数可能不同",reply["answer"])
        self.assertEqual(self.card(q="沪市成交额上午十点零五分比昨天")["current"],36)
        self.assertEqual(self.card(q="深市收盘成交额比昨天")["current"],482)
        self.assertEqual(len(self.card()["trace"]),241)
        self.assertNotIn("13:00",[r[0] for r in self.card()["trace"]])

    def test_mid_minute_bracket_never_asserts_a_direction_inside_it(self):
        self.feed["market_pulse"]=snapshot(value=184)
        r=self.ask()
        self.assertIn("暂不能判断增减",r["answer"])
        self.assertNotIn("增加",r["answer"])
        self.assertNotIn("减少",r["answer"])
        self.assertIn("183.00 亿元 至 186.00 亿元",r["answer"])
        base=r["progress"]["visuals"]["comparisons"][0]["baselines"][0]
        self.assertEqual((base["value"],base["upper"]),(183,186))
        self.assertIsNone(rc.other_end("11:30",snapshot(t="11:30:57")))
        self.assertIsNone(rc.other_end("15:00",snapshot(t="15:00:01")))
        self.assertIsNone(rc.other_end("10:56",snapshot(t="10:56:00")))
        self.assertEqual(rc.other_end("09:30",snapshot(t="09:30:42")),"09:31")
        self.feed["market_pulse"]=snapshot(value=182)
        self.assertIn("减少 1.00 亿元",self.ask()["answer"])

    def test_extended_matching_clock_and_chained_followups(self):
        days=list(clock.sessions(previous_trading_day(NOW.date()),60))
        for d in days[20:]:
            for table in (self.sh,self.sz):
                table[d]=table[days[0]]
            self.rows.append(dict(self.rows[0],date=d))
        query="沪深两市10:29成交额比近六十个交易日同一时刻"
        card=self.card(q=query)
        self.assertEqual(len(card["history"]),60)
        self.assertEqual(card["history"][0],[days[-1],180])
        self.assertEqual(card["baselines"][-1]["observed"],60)
        prior=[dict(role="user",text=t) for t in (query,"那只看沪市呢","那成交量呢")]
        follow=rc.parse("那换成上午十点半呢",prior)
        self.assertEqual((follow.scope,follow.count,follow.metrics,follow.hm),("sh",60,("volume",),"10:30"))
        self.assertIsNone(rc.parse("那看两点呢",prior+[dict(role="user",text="看下最新研报")]))
        self.assertIsNone(rc.parse("沪深两市10:30成交额比近61个交易日同一时刻"))
        self.assertEqual(rc.parse("两市成交额同刻对比").count,20)
        self.assertEqual(rc.parse("换成三十个交易日",prior).count,30)

    def test_preserve_other_scopes(self):
        for q in ["贵州茅台成交额比昨天同期多吗","分析股票000001成交量","沪深300成交额比昨天","沪深两市与北交所成交额同比",
                  "同花顺A股指数成交量同期","两市成交额是历史最高吗","昨天贵州茅台成交额","昨日创业板成交额比平时如何",
                  "2025年两市成交额和往日同时相比","沪深两市今天成交流入净额比昨天","盘中成交额分位","大盘为何成交额比历史低，原因是什么",
                  "两市近一个月成交额","两市成交额相比近40天","两市的成交额比昨天和上周增加多少"]:
            self.assertIsNone(rc.parse(q),q)
        self.assertIsNone(rc.parse("那贵州茅台成交额呢",[{"role":"user","text":Q}]))

    def test_no_chart_on_direct_request(self):
        for suffix in ["纯文字","只需要文字","不用画图","不要可视化","别附图","一句话回答"]:
            self.assertNotIn("visuals",self.ask(Q+"，"+suffix)["progress"],suffix)
        self.assertFalse(visuals.text_only("不要只用文字，画一张图"))

class VisualChoices(unittest.TestCase):
    def test_style_chosen_without_a_drawing_request_keeps_grounding(self):
        interval=Range("2026-12-28","2026-12-29",("2026-12-28","2026-12-29"),"")
        s=Series(Target("index","000001.SH","上证指数"),"close","收盘","点",interval,
                 {"2026-12-28":3000,"2026-12-29":3010},"收盘")
        box=SimpleNamespace(cards={},handles={"S1":s,"S2":s},refs={"S1":1,"S2":2},sources=[{"ref":1},{"ref":2}])
        raw=dict(answer="指数收盘在 3010 点 [1]。",used_items=[],visuals=[dict(series="S1",style="bars"),
             dict(series="S2",style="compare"),dict(series="S1",style="trend",data=[1]),dict(series="S3",style="x")])
        result=native._clean(raw,box,validate_answer)
        self.assertEqual(result["visuals"],{"S1":"bars","S2":"compare"})
        views=visuals.cited_charts(box,{1},plan=result["visuals"])
        self.assertEqual(len(views),1)
        self.assertTrue(views[0]["bars"])
        self.assertEqual(views[0]["points"][-1],["2026-12-29",3010])
        self.assertFalse(visuals.cited_charts(box,{1})[0].get("bars"))
        for plan in (None,"svg",{},[{"series":[],"style":"bars"}],[{"series":"S1","style":"code"}],
                     [{"series":"S1","style":"trend","data":[]}],raw["visuals"]*5):
            self.assertFalse(visuals.presentation(plan,box))
