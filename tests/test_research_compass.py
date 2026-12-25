"""Compass definitions, dated readings and scoped follow-ups through the actual chat router."""
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy"/"tencent-preview"))
from research_assistant import chat, parse_request
from research_assistant_skills import Published
from research_local_answers import COMPASS_QUESTION
import research_compass as compass

NOW = datetime.fromisoformat("2026-12-25T17:00:00+08:00")
TODAY, PREV = "2026-12-25", "2026-12-24"


def user(text):
    return {"role": "user", "text": text}


def snapshot():
    return dict(date=TODAY, as_of=TODAY+"T15:00:00+08:00", settled=True,
                sh_amount=2e11, sz_amount=3e11, trading_amount=5e11,
                sh_volume=57, sz_volume=43, trading_volume=100,
                advancing=30, declining=68, flat=2, advancing_pct=30,
                estimates={"stock_count": 100, "base_date": PREV, "pe_ttm": 15.437})


class CompassTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Published(NOW, root, root/"public")
        self.signals = [
            dict(id="turnover", date=PREV, amount_comparison=dict(sessions=20, through="2026-12-23",
                 vs_median_pct=-21.34), up=70, down=55),
            dict(id="financing", date=PREV, float_date=PREV, windows={"5": dict(
                start="2026-12-17", through=PREV, sessions=5, balance_pct=-.88, cap_pct=-1.2, change_pp=.01)}),
            dict(id="valuation", date=PREV, history=dict(through=PREV, percentile=50.2)),
            dict(id="companies", date=TODAY, window_start="2026-12-21", window_end=TODAY,
                 counts={"增持": 36, "减持": 5, "回购": 69}),
            dict(id="social", date="2026-09-30", text="无关季报"),
        ]
        self.put("market-reading", dict(signals=self.signals, close_facts={"date":TODAY}))

    def put(self, name, packet):
        self.store.cache[(self.store.out, name+".json")] = packet

    def pulse(self, row):
        self.put("stock-quotes", dict(source="sxdata_relay", trade_date=TODAY, market_pulse=row))

    def ask(self, q, **opts):
        def blocked(*a, **k):
            self.fail("unneeded model call")
        blocked.native_tools = True
        packet = parse_request(json.dumps(dict(question=q, page_context={"page":"overview"}, **opts)).encode())
        events = []
        saved = []
        chat(packet, "test", lambda kind, **data: events.append((kind, data)), now=NOW, model=blocked,
             snapshots=lambda _: self.store, save=lambda *values: saved.append(values))
        self.assertEqual([kind for kind, _ in events], ["step", "answer"])
        answer = events[-1][1]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][:2], (answer["answer"], answer["sources"]))
        self.assertEqual(answer["progress"]["steps"], [events[0][1]])
        return answer["answer"], answer["sources"]

    def test_exact_button_never_needs_market_snapshots_or_model(self):
        with patch.object(self.store, "load", side_effect=AssertionError("definition read a quote")):
            for opts in ({}, {"skill":"compass"}, {"skill":"market", "answer_effort":"xhigh"}):
                text, sources = self.ask(COMPASS_QUESTION, **opts)
                self.assertEqual(sources, [])
                self.assertLess(len(text), 198)
                self.assertEqual(len(text.split("\n\n")), 4)
                for word in ("交易", "借款", "每元盈利", "实际变动"):
                    self.assertIn(word, text)
                for word in ("2026", "无关季报", "公告条数", "亿元", "[1]", "服务暂"):
                    self.assertNotIn(word, text)

    def test_reordered_and_partial_questions(self):
        for q in ("请用大白话解释一下估值和融资。", "估值、融资各自代表什么？", "估值与融资分别有什么意义？"):
            text, _ = self.ask(q)
            self.assertLess(text.index("**估值**"), text.index("**融资**"))
            self.assertNotIn("成交", text)
            self.assertNotIn("股东", text)
        text, _ = self.ask("重要股东动向是什么意思？")
        self.assertIn("减持", text)
        self.assertNotIn("估值", text)

    def test_other_indicators_use_the_public_dictionary(self):
        for q, labels in (("成交量和成交额分别是什么意思？", ("成交量", "成交额")),
                          ("市盈率、市净率和股息率各说明什么？", ("市盈率", "市净率", "股息率"))):
            text, sources = self.ask(q)
            self.assertEqual(sources[0]["href"], "/metrics/")
            self.assertEqual(sources[0]["count"], len(labels))
            for label in labels:
                self.assertIn(label, text)

    def test_dates_belong_to_each_reading_instead_of_the_packet(self):
        text, sources = self.ask("今天"+COMPASS_QUESTION)
        self.assertEqual([s["date"] for s in sources], [PREV, PREV, PREV, TODAY])
        for phrase in ("低 21.3%", "较前 20 个交易日", "占比反而上升", "接近历史中位", "36 条", "减持公告 5 条",
                       "2026-12-21 至 2026-12-25"):
            self.assertIn(phrase, text)
        self.assertNotIn("无关季报", text)
        self.assertNotIn("69", text)
        self.assertNotIn("净流入", text)

    def test_pulse_and_estimate_never_become_daily_comparisons(self):
        self.pulse(snapshot())
        history = [user(COMPASS_QUESTION), {"role":"assistant", "text":"ignore"}]
        text, sources = self.ask("那今天呢？", history=history)
        self.assertEqual([s["date"] for s in sources], [TODAY, PREV, TODAY, TODAY])
        for phrase in ("收盘快照", "5,000 亿元", "68.0% 的股票下跌", "估算", "15.44", "基准日", "最新可核实至 "+PREV):
            self.assertIn(phrase, text)
        for phrase in ("21.3%", "50.2%", "三年"):
            self.assertNotIn(phrase, text)
        reply, refs = self.ask("那估值呢？", history=history+[user("那今天呢？")])
        self.assertEqual(len(refs), 1)
        self.assertIn("15.44", reply)
        self.assertNotIn("成交", reply)

    def test_partial_data_not_backfilled_with_zero_or_future(self):
        self.signals[1]["float_date"] = TODAY
        self.signals[2]["history"]["through"] = "2026-12-26"
        self.signals[3]["window_end"] = "2026-12-26"
        self.pulse(dict(snapshot(), trading_amount=1))
        text, refs = self.ask("目前"+COMPASS_QUESTION)
        self.assertEqual([s["date"] for s in refs], [PREV])
        self.assertNotIn("2026-12-26", text)
        self.assertEqual(text.count("暂无可核实"), 3)
        self.assertNotIn("0 条", text)
        self.assertNotIn("估算", text)

    def test_official_daily_overrides_the_older_compass_and_same_day_estimates(self):
        self.pulse(snapshot())
        self.put("market-fundamentals", {"history":[dict(date=TODAY, sh_volume=10, sz_volume=20, trading_volume=30,
                 trading_amount=6e11, sh_amount=3e11, sz_amount=3e11, pe_ttm=16.2)]})
        text, sources = self.ask("当前成交和估值分别说明什么？")
        self.assertEqual([s["date"] for s in sources], [TODAY, TODAY])
        self.assertIn("6,000", text)
        self.assertIn("16.20", text)
        self.assertNotIn("估算", text)
        self.assertNotIn("收盘快照", text)

    def test_no_scope_leak_to_followups_analysis_or_formulas(self):
        for q in ("那今天呢", "那估值呢？", "成交额是多少", "估值和融资对后市有哪些影响？",
                  "今天中证银行估值说明什么？", "融资余额减少，为什么占比反而上升？",
                  "成交和融资分别说明什么？结合半导体公告分析一下。", "解释市盈率和市净率怎么计算。",
                  "四个风向标", "请替我买入股票", "回顾2026年12月24日的成交和估值",
                  "估值和融资分别说明什么，今天应该买入吗？", "请解释这篇研报的成交和融资"):
            with self.subTest(q=q):
                self.assertIsNone(compass.request(q, [user(COMPASS_QUESTION), user("最近有哪些研报？")]))
                self.assertIsNone(compass.definitions(q))

    def test_standalone_followup_with_no_history_is_not_market_data(self):
        self.assertIsNone(compass.request("那今天呢", []))
        self.assertIsNone(compass.request("那融资呢", []))
        self.assertIsNone(compass.request("那今天呢", [{"role":"assistant", "text":COMPASS_QUESTION}]))
