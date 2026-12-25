"""Minute lookup, missing points, market-local clocks, date safety and chat routing."""
from datetime import datetime
from pathlib import Path
import sys
import unittest
import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import research_intraday as it
from research_assistant import chat
from research_assistant_skills import Published
from research_fast import plain
from research_metric_catalog import parse_page

NOW=datetime.fromisoformat("2026-12-13T15:30:00+08:00")
CN="000001.SH"
DAY="2026-12-11"
CTX={"page":"overview","subjects":[{"type":"index","code":CN}],"chart":"指数分时"}


def fixture():
    return {"daily-market.json":{"bars":{"sh000001":{"2026-12-10":{"date":"2026-12-10","close":100,"complete":True}}},
            "global_intraday":{
              "HSI":{"date":DAY,"previous_close":50,"points":[[DAY+"T09:30:00+08:00",52],
                    [DAY+"T15:58:00+08:00",49],[DAY+"T12:30:00+08:00",104],[DAY+"T16:10:00+08:00",48]]},
              "SPX":{"date":DAY,"previous_close":100,"points":[[DAY+"T15:59:00-05:00",101],
                    ["2026-12-12T05:00:00+08:00",102],[DAY+"T16:01:00-05:00",105]]}}},
            "minute-recovery.json":{"previous_session":{"trade_date":DAY,"series":{"sh000001":[
                 [DAY+"T09:30:20+08:00",104],[DAY+"T09:30:09+08:00",103],[DAY+"T11:42:00+08:00",999],
                 [DAY+"T14:57:03+08:00",98],["2026-12-10T10:46:00+08:00",1000]]},
                 "recovered":{"sh000001":[[DAY+"T09:30:40+08:00",110],[DAY+"T15:00:00+08:00",97]]}}},
            "live-quotes.json":{"market":[{"quote_date":"2026-12-09","id":"sh000001","previous_close":111}]},
            "overview-index-intraday.json":{}}


class Minute(unittest.TestCase):
    def test_global_daily_reference_pins_the_same_index_on_open(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            store=Published(NOW,root,root/"web")
            store.out.mkdir(parents=True,exist_ok=True)
            packet=dict(global_indices={code:dict(history=[dict(date=DAY,close=128,change_pct=1.25)])
                                        for code in ("HSI","SPX")})
            (store.out/"daily-market.json").write_text(json.dumps(packet))
            for code,question in (("HSI","恒生指数涨跌幅"),("SPX","标普500点位")):
                events=[]
                chat(dict(question=question,page_context={"page":"overview"}),"test",
                     lambda kind,**data:events.append(data),now=NOW,snapshots=lambda _:store,
                     model=lambda *a,**kw:self.fail("unexpected model call"))
                self.assertEqual(events[-1]["sources"][0]["href"],f"/?index={code}#overview")

    def setUp(self):
        self.data=fixture()
        self.store=Mock(now=NOW,out=Path("."))
        self.store.load.side_effect=lambda d,k:self.data[k]

    def test_precise_lookup_and_intent_grammar(self):
        for question in ("上证指数12月11日14:30点位和涨跌幅","这个指数下午2点30分多少点？",
                         "14:30有没有数据","最近一个交易日上证指数14点30分点位"):
            req=it.parse(plain(question),CTX)
            self.assertEqual((req[0],req[2]),(CN,870))
        for question in ("港股涨吗","预测未来恒生指数振幅","这个指数14:06为什么涨了","美股消息对上证指数的影响",
                         "恒生指数最近5日振幅","上证指数14:99多少点","上证指数和沪深300的分时表现",
                         "这只指数涨跌幅","今天沪指昨天的振幅","上证指数14:08能买吗"):
            self.assertIsNone(it.parse(plain(question),CTX),question)
        self.assertIsNone(it.parse("这个指数的分时高点",dict(CTX,comparison={"selected":"two"})))
        self.assertIsNone(it.parse("14:30多少点",dict(CTX,chart="日线")))
        self.assertIsNone(it.parse("当前指数振幅",dict(CTX,subjects=[])))

    def test_actual_timestamp_no_substitution_or_cross_day(self):
        row=it.snapshot(self.store,CN)
        self.assertEqual((row["date"],row["count"],row["missing_minutes"]),(DAY,3,239))
        self.assertEqual((row["previous_close"],row["change_points"],row["change_pct"]),(100,-3,-3))
        self.assertEqual((row["high"],row["low"],row["amplitude_pct"]),(104,97,7))
        self.assertEqual(row["basis"],"分钟补采")
        first=it.snapshot(self.store,CN,at=570)
        self.assertEqual(first["time"],"09:30:20")
        self.assertEqual(first["price"],104)
        self.assertEqual(first["basis"],"分时采样")
        self.assertNotIn("high",first)
        for when,t,err in [(None,571,"未采集"),("今天",570,"休市"),("2026-12-10",570,"暂无"),
                           ("12月15日",600,"尚未到达"),("2月30日",570,"日期无效"),(None,720,"不在交易")]:
            self.assertIn(err,it.snapshot(self.store,CN,when,t)["error"])
        self.data["daily-market.json"]["bars"]["sh000001"]["2026-12-10"]["complete"]=False
        self.assertNotIn("change_pct",it.snapshot(self.store,CN))
        self.assertNotIn("amplitude_pct",it.snapshot(self.store,CN))

    def test_hk_lunch_and_us_session_timestamp(self):
        h=it.snapshot(self.store,"HSI")
        self.assertEqual((h["count"],h["missing_minutes"],h["amplitude_pct"]),(3,339,8))
        self.assertIn("不在交易",it.snapshot(self.store,"HSI",at=12*60+15)["error"])
        us=it.snapshot(self.store,"SPX")
        self.assertEqual((us["date"],us["time"],us["change_pct"]),(DAY,"16:00:00",2))
        self.store.now=datetime.fromisoformat("2026-12-12T04:59:58+08:00")
        self.assertIn("尚未",it.snapshot(self.store,"SPX","今日",960)["error"])
        self.assertEqual(it.snapshot(self.store,"SPX","今天")["price"],101)
        self.assertEqual(it.snapshot(self.store,"SPX","今天")["zone"],"纽约时间")

    def test_us_early_close_dst_and_open_session_waiting(self):
        self.store.now=datetime.fromisoformat("2026-11-28T09:30:00+08:00")
        self.assertIn("不在交易",it.snapshot(self.store,"SPX",None,781)["error"])
        self.store.now=datetime.fromisoformat("2026-07-10T21:40:00+08:00")
        self.data["daily-market.json"]["global_intraday"]["SPX"]={"date":"2026-07-10","points":[
            ["2026-07-10T21:32:15+08:00",109],["2026-07-10T09:41:00-04:00",99]]}
        result=it.snapshot(self.store,"SPX")
        self.assertEqual((result["time"],result["price"],result["missing_minutes"]),("09:32:15",109,10))
        self.store.now=datetime.fromisoformat("2026-12-14T09:31:00+08:00")
        for code in (CN,"HSI"):
            waiting=it.snapshot(self.store,code)
            self.assertEqual(waiting["date"],"2026-12-14")
            self.assertIn("暂无",waiting["error"])

    def test_direct_chat_does_not_invoke_model(self):
        for question,parts in [("帮我看下恒生指数最近一个交易日最高最低，振幅是多少？",("香港时间","8.00%","52.00","48.00")),
              ("标普500指数 2026-12-11 分时概况",("纽约时间","16:00:00","102.00")),
              ("上证指数14:57点位",("14:57:03","98.00","-2.00%")),
              ("这个指数的分时涨跌点数",("上证指数","分钟补采","-3.00")),
              ("分时高点和振幅是多少？",("上证指数","104.00","7.00%")),
              ("上证指数2026-12-11 09:31有数据吗？",("未采集到数据",))]:
            ev=[]
            chat(dict(question=question,page_context=parse_page(CTX),history=[]),None,
                 lambda kind,**row:ev.append((kind,row)),now=NOW,model=Mock(side_effect=AssertionError(question)),
                 snapshots=lambda _:self.store)
            self.assertEqual(ev[-1][0],"answer")
            text=ev[-1][1]["answer"]
            for part in parts:
                self.assertIn(part,text)
            self.assertEqual(len(ev[-1][1]["sources"]),int("未采集到数据" not in text))
            if ev[-1][1]["sources"]:
                key="HSI" if "恒生" in text else "SPX" if "标普" in text else "sh000001"
                self.assertEqual(ev[-1][1]["sources"][0]["href"],"/?index="+key+"#overview")
