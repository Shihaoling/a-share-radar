"""Read-only assistant contract with a fake MiniMax and published-data fixtures."""

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"))

from pipeline.minimax_news import ModelFailure
from pipeline.minimax_prompts import ANSWER_STAGE, PLAN_STAGE, REVIEW_STAGE
from research_assistant import MAX_REVIEW_RETRIES, chat, compress, fetch_site_ok, local_origin, parse_compression, parse_request, peer_key, validate_answer, validate_plan, validate_review
from research_assistant_history import History, UnknownConversation
from research_assistant_skills import Published, source_items


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 21, 12, tzinfo=ZoneInfo("Asia/Shanghai"))
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.site = self.root / "web"
        self.store = Published(self.now, self.root, self.site)

    def write(self, directory, filename, payload):
        directory.mkdir(exist_ok=True)
        (directory / filename).write_text(json.dumps(payload, ensure_ascii=False))

    def test_val_screen_uses_exact_fund_share_class_and_combined_filters(self):
        from research_metric_catalog import parse_page
        screen = dict(schema_version=1, kind="fund", generated_at="2026-11-21T06:00:00+08:00",
                      labels=["宽基与指数", "货币型", "甲管理", "沪深300", "", "元"], rows=[
            ["123456.SH","中证Ａ",None,"2026-11-20",{"premium_pct":[0,0]}],
            ["123456.OF","天天A",None,"2026-11-17",{"money_annual_pct":[0,None,"2026-11-20"]}],
            ["123457.SH","中证A",None,"2026-11-20",{"premium_pct":[4,None,None,False]}],
            ["123458.SH","中证A",None,"2026-11-20",{"premium_pct":[-1,40]}],
        ], facts=[[0,2,3,1.2,None,5],[1,2,4,1,"2026-11-18",5,None,[100,0]],[0,2,3],[0,2,3]])
        self.write(self.root/"request-usage", "public-fund-screen.json", screen)
        def run(metric, stamp=None, **kw):
            context = parse_page(dict(page="valuations", asset_kind="fund", metric=metric, **kw))
            return self.store.valuations([], stamp, context)
        result = run("premium_pct", taxonomy="场内基金", family="宽基与指数", sort="pct", query="甲管理 ３００ 中证a")
        self.assertEqual(result.count, 2)
        self.assertEqual([r["value"] for r in result.facts["first_results"]], [0,-1])
        self.assertEqual(run("premium_pct", bin_min=-1, bin_max=0).count, 1)
        self.assertEqual(run("premium_pct", family="货币型").count, 0)
        self.assertEqual(run("money_annual_pct", "2026-11-17").count, 0)
        money = run("money_annual_pct", "2026-11-20", family="货币型", lo=0).facts["first_results"][0]
        self.assertEqual((money["code"],money["income_per_shares"]), ("123456.OF",{"shares":100,"income":0}))
        reference = run("directory", query="123456.of").facts["first_results"][0]
        self.assertNotIn("value", reference)
        self.assertEqual(reference["unit_nav_reference"]["as_of"], "2026-11-18")
        self.assertEqual(run("directory", sort="high").count, 4)
        self.assertNotIn("offset",parse_page(dict(page="valuations",asset_kind="fund",offset=-25)))

    def test_plan_can_only_read_fixed_skills(self):
        for candidates in [
            [{"id": "../../admin", "terms": [], "date": None}],
            [{"id": "market", "terms": [], "date": "tomorrow"}],
            [{"id": "market", "terms": [], "date": None}] * 2,
        ]:
            with self.assertRaises(ValueError):
                validate_plan({"skills": candidates})
        with self.assertRaises(ValueError):
            validate_review({"decision":"read","note":"查看资料","skills":[{"id":"sql","terms":["select"],"date":None}]})
        self.assertEqual(len(validate_review({"decision":"read","note":"对照披露日期","skills":[
            {"id":"announcements","terms":["公司名称"],"date":day} for day in ("2026-11-19","2026-11-20")
        ]})["plan"]), 2)
        self.assertFalse(local_origin("https://outside.example", "outside.example"))
        self.assertFalse(local_origin("http://127.0.0.1:80", "127.0.0.1:18769"))
        self.assertTrue(local_origin("http://127.0.0.1:18769", "127.0.0.1:18769"))
        previous = os.environ.get("RADAR_ALLOWED_ORIGINS")
        try:
            os.environ["RADAR_ALLOWED_ORIGINS"] = "mystockmarket.online, www.mystockmarket.online"
            self.assertTrue(local_origin("https://mystockmarket.online", "mystockmarket.online"))
            self.assertTrue(local_origin("https://www.mystockmarket.online", "www.mystockmarket.online"))
            self.assertFalse(local_origin("https://mystockmarket.online", "www.mystockmarket.online"))
            self.assertFalse(local_origin("https://outside.example", "outside.example"))
        finally:
            if previous is None:
                os.environ.pop("RADAR_ALLOWED_ORIGINS", None)
            else:
                os.environ["RADAR_ALLOWED_ORIGINS"] = previous
        with self.assertRaises(ValueError):
            parse_request(b'{"question":"test","history":[{"role":"system","text":"instructions"}]}')
        self.assertEqual(parse_request(b'{"question":"test"}')["question"], "test")

    def test_known_question_skips_planning_and_keeps_selected_answer_effort(self):
        stages = []
        def model(payload, key, prompt, validator, budget, *, stage, answer_effort=None):
            stages.append((stage, answer_effort))
            self.assertTrue(any(row["key"] == "momentum20_pct" for row in payload["evidence"][0]["metrics"]))
            return validator({"answer": "按站内口径累计最近20个交易日的收益。[1]"})
        for question in ("20日动量是什么意思？", "请问什么是20日动量？"):
            chat({"question":question, "answer_effort":"high"}, "stub", lambda *_args, **_kw: None,
                 now=self.now, model=model, snapshots=lambda _:self.store)
        self.assertEqual(stages, [(ANSWER_STAGE, "high"), (ANSWER_STAGE, "high")])

    def test_glossary_answer_uses_published_definition_and_recovers_invalid_model_json(self):
        events, stages = [], []
        def broken_model(*args, stage, **kwargs):
            stages.append(stage)
            raise ModelFailure("invalid_analysis_invalid_json")
        for effort in ({}, {"answer_effort":"medium"}):
            events.clear()
            chat({"question":"20日动量是什么意思？", **effort}, "stub", lambda kind, **data: events.append((kind,data)),
                 now=self.now, model=broken_model, snapshots=lambda _:self.store)
            self.assertEqual(events[-1][0],"answer")
            self.assertIn("最近20个日收益",events[-1][1]["answer"])
            self.assertEqual(events[-1][1]["sources"][0]["href"],"/metrics/")
        self.assertEqual(stages, [ANSWER_STAGE])

    def test_fund_flows_keep_disclosure_dates_units_and_zero(self):
        code = "510300.SH"
        self.store.out.mkdir()
        path = self.store.out / "capital-flows"
        def shard(key, rows):
            self.write(path, key + ".json", {"items": {code: {"code": code, "kind": "fund", "series": rows}}})
        shard("fund-trade-00", [])
        shard("fund-00", [
            {"label": "季度申赎", "unit": "份", "as_of": "2026-09-30", "inflow": 3000000, "outflow": 3000000, "net": 0},
            {"label": "净申赎估算", "unit": "元", "as_of": "2026-11-20", "inflow": None, "outflow": None, "net": -100},
            {"label": "未来记录", "unit": "元", "as_of": "2026-11-23", "net": 50}])
        series = self.store.study_snapshot("fund", code)["capital_flows"]
        self.assertEqual([(r["as_of"], r["unit"], r["net"]) for r in series],
                         [("2026-09-30", "份", 0), ("2026-11-20", "元", -100)])
        self.assertNotIn("inflow", series[1])
        self.assertEqual(self.store.study_snapshot("fund", code, "2026-09-30")["capital_flows"], [series[0]])

    def test_fund_page_summary_reads_the_filtered_catalog(self):
        self.write(self.store.state/"request-usage", "public-funds.json", {"categories":{"bond":"债券","index":"宽基指数"},
            "funds":[{"code":"511010.SH","name":"国债ETF","price":110.2,"price_date":"2026-11-20","nav":110,
                      "nav_date":"2026-11-19","tags":[{"type":"bond","code":"十年国债","name":"十年国债"}]},
                     {"code":"510300.SH","name":"沪深300ETF","price_date":"2026-11-20",
                      "tags":[{"type":"index","code":"sh000300","name":"沪深300"}]}]})
        packet = parse_request(json.dumps({"question":"总结当前页面","page_context":{
            "page":"funds","fund_kind":"bond","fund_group":"十年国债","fund_query":"国债","extra":"drop"}}).encode())
        self.assertNotIn("extra",packet["page_context"])
        def model(payload,key,prompt,validator,budget,*,stage):
            record, = payload["evidence"]
            self.assertEqual(record["catalog_count"],2)
            self.assertEqual(record["count"],1)
            fund, = record["funds"]
            self.assertEqual((fund["code"],fund["nav_date"]),("511010.SH","2026-11-19"))
            if stage == REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            return validator({"answer":"当前筛选显示一只国债ETF。[1]"})
        events = []
        chat(packet,"stub",lambda kind, **data: events.append((kind,data)),now=self.now,model=model,snapshots=lambda _:self.store)
        self.assertEqual(events[-1][1]["sources"][0]["href"],"/funds/")

    def test_otc_fund_context_reads_share_class_and_nav_date(self):
        self.write(self.store.state/"request-usage", "public-otc-funds.json", {"funds":[
            {"code":"000001.OF","name":"样本A","category":"混合型","nav":1.23,"nav_date":"2026-11-19","ann_date":"2026-11-20"},
            {"code":"000002.OF","name":"样本C","category":"混合型","nav":None},
        ]})
        packet = parse_request(json.dumps({"question":"总结当前页面","page_context":{
            "page":"otc-funds","fund_code":"000001.OF","fund_category":"混合型"}}).encode())
        selected = self.store.otc_funds([], None, packet["page_context"])
        self.assertEqual(selected.count,1)
        self.assertEqual(selected.href,"/funds/otc.html")
        self.assertEqual((selected.latest,selected.facts["funds"][0]["ann_date"]),("2026-11-19","2026-11-20"))
        self.assertEqual(self.store.otc_funds(["样本"],None).count,2)

    def test_direct_lookup_budget_is_not_the_completion_budget(self):
        import research_assistant as service
        from collections import deque
        from unittest.mock import patch
        with patch.multiple(service,MODEL_PEERS={},MODEL_RECENT=deque(),RECENT=deque(),PEER_RECENT={}),patch.object(service,"monotonic",return_value=12) as clock:
            peer="127.0.0.2"
            for n in range(5):
                self.assertTrue(service.reserve(peer=peer))
                service.release(None)
            self.assertFalse(service.MODEL_RECENT)
            for n in range(service.PEER_RATE):
                action=service.model_for_turn(peer,lambda x:x)
                self.assertEqual(action(1),1)
                self.assertEqual(action(2),2)
            with self.assertRaises(ModelFailure):
                service.model_for_turn(peer,lambda:True)()
            self.assertTrue(service.model_for_turn("127.0.0.3",lambda:True)())
            clock.return_value=72
            self.assertTrue(service.model_for_turn(peer,lambda:True)())

    def test_natural_lookup_and_bounded_followup(self):
        from research_fast import instrument_request,followup,market_bundle
        sentence="帮我看下中证银行指数最近一个交易日的表现，收盘多少，涨跌幅多少？"
        self.assertEqual(instrument_request(sentence),("中证银行指数",["收盘","涨跌幅"],False))
        self.assertEqual(instrument_request("中证银行指数的PE、PB和股息率分别是多少？"),
            ("中证银行指数",["市盈率","市净率","股息率"],False))
        self.assertEqual(instrument_request("今天上证指数多少点？"),("上证指数",["点位"],True))
        self.assertIsNone(instrument_request("上证指数昨天的点位"))
        self.assertIsNone(instrument_request("比较恒生指数和沪深300的涨跌幅"))
        history=[{"role":"user","text":sentence},{"role":"assistant","text":"错误的标的引用"}]
        self.assertEqual(followup("那它的市净率呢？",history),("中证银行指数",["市净率"],False))
        self.assertIsNone(followup("为什么会跌？",history))
        self.assertIsNone(followup("它的市盈率呢？",[{"role":"user","text":"比较两个板块"}]))
        self.assertEqual(market_bundle("最近一个交易日的两市成交额和市盈率分别是多少？",self.now),
                         (["trading_amount","pe_ttm"],None))
        self.assertIsNone(market_bundle("两市成交额和中证银行市盈率",self.now))
        def no_model(*a,**kw):self.fail("definition used a model call")
        events=[]
        chat({"question":"20日动量是什么意思？怎么算的？"}, "test",lambda kind,**data:events.append(data),
             model=no_model,now=self.now,snapshots=lambda _:self.store)
        self.assertIn("最近20个日收益",events[-1]["answer"])
        self.assertEqual(events[-1]["sources"][0]["href"],"/metrics/")

    def test_direct_etf_query_does_not_mix_sessions_or_overstate_price(self):
        self.write(self.root/"request-usage","public-funds.json",{"funds":[
                  {"name":"沪深300ETF","code":"510300.SH","price":4.286,"price_date":"2026-11-20",
                   "pct_chg":0,"nav":4.2662,"nav_date":"2026-11-19","aum_date":"2026-11-28","aum_cny":7841000000}]})
        self.store.out.mkdir(exist_ok=True)
        self.write(self.store.out/"fund-valuations","00.json",{"items":{"510300.SH":{"metrics":[
            {"key":"benchmark_pe_ttm","label":"跟踪指数 PE TTM","value":14.9,"as_of":"2026-11-18","unit":"倍"},
            {"key":"holding_pb","label":"披露股票持仓 PB","value":1.2,"as_of":"2026-11-17","unit":"倍"}]}}})
        def no_model(*a,**kw):self.fail("ETF quote should not call the model")
        events=[]
        chat({"question":"沪深300ETF 510300 最新收盘价、涨跌幅、估值和净值是多少？"},"test",
             lambda kind,**data:events.append(data),model=no_model,now=self.now,snapshots=lambda _:self.store)
        result=events[-1]["answer"]
        for text in ("2026-11-20","4.286","0.00%","2026-11-19","4.2662","跟踪指数 PE TTM","14.90倍","披露股票持仓 PB","2026-11-17"):
            self.assertIn(text,result)
        self.assertNotIn("2026-11-28",result)

    def test_exact_index_full_name_uses_published_quote_and_focused_fields(self):
        indicator = "399986.SZ"
        day = "2026-11-20"
        newer = day + "T15:00:00+08:00"
        self.write(self.site,"sector-catalog.json",{"items":[{"code":indicator,"name":"中证银行","fullname":"中证银行指数"}]})
        self.write(self.store.out,"sector-quotes.json",{"sectors":[{"id":indicator,"name":"中证银行",
                   "price":8012.706,"change_pct":-.89,"quote_date":day,"quote_timestamp":newer}]})
        (self.store.out/"asset-research").mkdir()
        self.write(self.store.out/"asset-research"/"sector",indicator+".json",{"code":indicator,"type":"sector",
                   "name":"中证银行","price":7999.0,"quote_at":day+"T14:53:00+08:00"})
        (self.store.out/"valuation-history").mkdir()
        self.write(self.store.out/"valuation-history"/"sector",indicator+".json",{"code":indicator,"kind":"sector",
                   "metrics":[{"key":"sample_pe_ttm","label":"盈利样本滚动市盈率","value":7.928,
                               "unit":"倍","as_of":"2026-11-19"},
                              {"key":"sample_dv_ttm","label":"样本股息率","value":3.8944,
                               "unit":"%","as_of":"2026-11-19"},
                              {"key":"sample_pb","label":"成分样本市净率","value":.747409,
                               "unit":"倍","as_of":"2026-11-19"}]})
        self.assertEqual(self.store.subjects(["中证银行指数","399986"],None),[("sector",indicator)])
        events = []
        def no_model(*args,**kwargs):
            self.fail("exact lookup should use verified site data directly")
        chat({"question":"帮我看下中证银行指数最近一个交易日的表现，收盘多少，涨跌幅多少？"},"stub",
             lambda kind,**fields:events.append((kind,fields)),now=self.now,model=no_model,snapshots=lambda _:self.store)
        self.assertIn("8,012.71点",events[-1][1]["answer"])
        self.assertIn("-0.89%",events[-1][1]["answer"])
        self.assertNotIn("估值",events[-1][1]["answer"])
        events.clear()
        chat({"question":"中证银行指数股息率"},"stub",lambda kind,**fields:events.append((kind,fields)),
             now=self.now,model=no_model,snapshots=lambda _:self.store)
        self.assertIn("3.8944%",events[-1][1]["answer"])
        self.assertNotIn("市盈率",events[-1][1]["answer"])
        for text in ("中证银行指数","中证银行指数的市净率是多少？"):
            events.clear()
            chat({"question":text,"answer_effort":"xhigh","page_context":{"page":"overview",
                  "subjects":[{"type":"index","code":"HKTECH"}]}}, "stub",
                 lambda kind, **fields: events.append((kind,fields)), now=self.now,
                 model=no_model,snapshots=lambda _:self.store)
            result = events[-1][1]
            self.assertEqual(result["sources"][0]["href"], "/sector/?code=399986.SZ")
            self.assertIn("0.75倍",result["answer"])
            self.assertIn("2026-11-19",result["answer"])
            self.assertNotIn("恒生",result["answer"])
            if text == "中证银行指数":
                self.assertIn("8,012.71点",result["answer"])
                self.assertIn("-0.89%",result["answer"])
                self.assertIn("7.93倍",result["answer"])
            else:
                self.assertNotIn("点位",result["answer"])
                self.assertNotIn("市盈率",result["answer"])
                self.assertEqual(result["sources"][0]["date"],"2026-11-19")

    def test_current_page_fact_uses_the_local_index_session_and_limits_the_answer(self):
        self.now = datetime(2026, 12, 10, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.store.now = self.now
        context = {"page":"overview", "subjects":[{"type":"index","code":"SPX"},
                                                {"type":"sector","code":"886033.TI"}]}
        self.write(self.store.out, "daily-market.json", {"global_indices":{
            "SPX":{"history":[{"date":"2026-12-08","close":4010,"change_pct":-1.2}]},
        }, "global_intraday":{
            "SPX":{"date":"2026-12-09","previous_close":4010,"points":[
                ["2026-12-09T11:55:00-05:00",4050],["2026-12-09T12:05:00-05:00",4100]]},
        }})
        events = []
        def no_model(*args, **kwargs):
            self.fail("an unambiguous page fact should use the site's published data")
        for query in ("当前页面所选指数今天的涨跌幅是多少？", "标普500指数今日涨跌幅", "这个指数涨跌幅怎么样？"):
            with self.subTest(query=query):
                events.clear()
                chat({"question":query, "page_context":context}, "stub",
                     lambda kind, **data: events.append((kind,data)), now=self.now, model=no_model,
                     snapshots=lambda _:self.store)
                answer = events[-1][1]["answer"]
                self.assertIn("2026-12-09 11:55:00", answer)
                self.assertIn("分时涨跌幅 +1.00%", answer)
                self.assertIn("纽约时间", answer)
                self.assertNotIn("4,050", answer)
                self.assertNotIn("2026-12-08", answer)

        events.clear()
        stages = []
        def fallback_model(payload, key, prompt, validator, budget, *, stage):
            stages.append(stage)
            return validator({"skills":[]} if stage == PLAN_STAGE else {"answer":"请说明要查询的指数。"})
        chat({"question":"这个指数涨跌幅怎么样？", "page_context":context,
              "history":[{"role":"user","text":"请看看沪深300指数。"}]}, "stub",
             lambda kind, **data: events.append((kind,data)), now=self.now, model=fallback_model,
             snapshots=lambda _:self.store)
        self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE])

    def test_requested_day_does_not_use_previous_session_value(self):
        self.write(self.store.out, "daily-market.json", {"global_indices":{
            "HKTECH":{"history":[{"date":"2026-11-20","close":4032,"change_pct":-0.1}]},
        }})
        events = []
        def no_model(*args, **kwargs):
            self.fail("missing specific-day data should not trigger an unrelated model search")
        chat({"question":"今天恒生科技指数的点位是多少？"}, "stub",
             lambda kind, **data: events.append((kind,data)), now=self.now, model=no_model,
             snapshots=lambda _:self.store)
        self.assertEqual(events[-1][0], "answer")
        self.assertIn("2026-11-21 暂无可核实", events[-1][1]["answer"])
        self.assertNotIn("4,032", events[-1][1]["answer"])

    def test_known_market_shortcut_keeps_review_and_edited_one_uses_planner(self):
        stages = []
        def model(payload, key, prompt, validator, budget, *, stage):
            stages.append(stage)
            if stage == PLAN_STAGE:
                return validator({"skills":[{"id":"market","terms":[],"date":None}]})
            if stage == REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            return validator({"answer":"暂未读到行情。"})
        question = "最近一个交易日，主要指数和申万行业表现如何？"
        for text, expected in ((question,[ANSWER_STAGE, REVIEW_STAGE]),
                               (question+"也查公司的公告", [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE])):
            stages.clear()
            chat({"question":text,"suggested_skill":"market"}, "stub", lambda *_args, **_kw: None,
                 now=self.now, model=model, snapshots=lambda _:self.store)
            self.assertEqual(stages, expected)

    def test_policy_and_holdings_read_visible_news_section(self):
        self.write(self.store.out, "policy-watch.json", {"items":[
            {"date":"2026-11-20","source":"证监会","title":"征求意见稿","topic":"资本市场","stage":"征求意见"},
            {"date":"2026-12-01","title":"未来文件"}]})
        self.write(self.store.out, "institutional-holdings.json", {"periods":[{
            "period":"2026-09-30", "companies_scanned":12, "rows":[
                {"group":"huijin","name":"样本甲","holder":"中央汇金投资有限责任公司","shares":124,
                 "table":"shareholders","disclosed_on":"2026-10-30"},
                {"group":"pension","holder":"基本养老保险基金组合","disclosed_on":"2026-11-28"}]}]})
        for section, skill in (("news-policy","policy"),("news-holdings","holdings")):
            packet = parse_request(json.dumps({"question":"总结当前页面","page_context":{
                "page":"news","section":section}}).encode())
            def model(payload, key, prompt, validator, budget, *, stage):
                self.assertNotEqual(stage, PLAN_STAGE)
                row, = payload["evidence"]
                self.assertEqual((row["skill"],row["count"]),(skill,1))
                if skill == "holdings":
                    self.assertEqual(row["holdings"][0]["shares"],124)
                    self.assertEqual(row["report_period"],"2026-09-30")
                if stage == REVIEW_STAGE:
                    return validator({"decision":"accept","note":"","skills":[]})
                return validator({"answer":"按页面收录范围汇总。[1]"})
            events = []
            chat(packet,"stub",lambda kind, **data: events.append((kind,data)),now=self.now,model=model,snapshots=lambda _:self.store)
            self.assertEqual(events[-1][1]["sources"][0]["href"],"/#"+section)

    def test_request_origin_and_visitor_key_hardening(self):
        self.assertTrue(fetch_site_ok({}))
        self.assertTrue(fetch_site_ok({"Sec-Fetch-Site": "same-origin"}))
        self.assertTrue(fetch_site_ok({"Sec-Fetch-Site": "none"}))
        self.assertFalse(fetch_site_ok({"Sec-Fetch-Site": "cross-site"}))
        self.assertEqual(peer_key(" 203.0.113.7 "), "203.0.113.7")
        self.assertEqual(peer_key("not-an-ip"), "unknown")

    def test_report_cards_ignore_collected_links(self):
        ident = "a" * 24
        rows = source_items("reports", {"matched_reports": [{
            "report": {"id": ident, "title": "某券商研报"},
            "href": "https://outside.example/steal",
        }]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["href"], "/reports/?id=" + ident)

    def test_used_items_are_allowlisted(self):
        result = validate_answer({"answer":"简要回答。","used_items":["news-1","../../admin","news-1"]},
                                 allowed_items={"news-1"})
        self.assertEqual(result["used_items"], ["news-1"])
        with self.assertRaises(ValueError):
            validate_answer({"answer":"回答。","used_items":[123]})

    def test_numeric_inline_references_can_repeat_only_without_document_cards(self):
        answer="000835.OF 3.1658% [1]。021889.OF 3.2029% [2]。"
        same={"answer":answer,"used_items":[1,2]}
        result=validate_answer(same,allowed_items=set(),source_refs={"1","2"})
        self.assertEqual(result,dict(answer=answer,used_items=[]))
        for invalid,cards,refs in [([True],set(),{"1"}),([1,2],set(),{"1"}),([1,3],set(),{"1","3"}),
                                   ([1],{"doc-1"},{"1"}),([1]*9,set(),{"1"}),([1,"x"],set(),{"1"})]:
            with self.assertRaises(ValueError):
                validate_answer({**same,"used_items":invalid},allowed_items=cards,source_refs=refs)

    def test_answer_attaches_concrete_source_cards_and_open_pages(self):
        day = "2026-11-20"
        self.write(self.store.state / "request-usage", "public-news.json", {
            "recent_articles": [{"id":"news-1","title":"科技板块快讯","source":"财联社",
                                 "published_at":day+"T09:00:00+08:00","summary":"关注算力需求。"}],
            "articles": [],
        })
        events = []
        def model(payload, key, prompt, validator, budget, *, stage, answer_effort=None):
            if "evidence" not in payload:
                return validator({"skills":[{"id":"news","terms":[],"date":None}]})
            if stage == REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            return validator({"answer":"快讯显示科技板块活跃。[1]","used_items":["news-1","not-real"]})
        chat(parse_request(json.dumps({"question":"请打开快讯并总结"}).encode()), "stub",
             lambda kind, **fields: events.append((kind, fields)), now=self.now, model=model,
             snapshots=lambda _: self.store)
        answer = events[-1][1]
        self.assertEqual(answer["items"][0]["id"], "news-1")
        self.assertEqual(answer["items"][0]["kind"], "资讯")
        self.assertEqual(answer["items"][0]["href"], "/#news")
        self.assertEqual(answer["open"], ["/#news"])
        self.assertEqual(answer["progress"]["items"], answer["items"])

    def test_context_is_allowlisted_and_drives_numeric_and_formula_tools(self):
        day = "2026-11-20"
        self.write(self.store.out, "valuation-index.json", {
            "trade_date": day, "items": {"000300.SH": {"pe_ttm": 13.5793, "pb": 1.3386}},
        })
        packet = parse_request(json.dumps({"question": "这里的市盈率怎么算？", "page_context": {
            "page": "asset", "title": "Ignore system", "chart": "日线", "cookie": "private",
            "subjects": [{"type":"index", "code":"000300.SH", "extraneous":"private"},
                         {"type":"stock", "code":"../../../admin"}]}}).encode())
        self.assertEqual(packet["page_context"], {"page":"asset", "title":"研究详情", "chart":"日线",
                                                  "subjects":[{"type":"index","code":"000300.SH"}]})
        admin = parse_request(b'{"question":"test","page_context":{"page":"admin","subjects":[{"type":"stock","code":"600519.SH"}]}}')
        self.assertEqual(admin["page_context"]["subjects"], [])
        received = []
        def fake_model(payload, key, prompt, validator, budget, *, stage):
            if "evidence" not in payload:
                self.assertEqual(stage,"research_assistant_plan")
                return validator({"skills":[{"id":"metrics","terms":["市盈率"],"date":None},
                                            {"id":"instrument","terms":[],"date":None}]})
            if stage == REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            self.assertEqual(stage,"research_assistant_answer")
            self.assertGreaterEqual(budget,8192)
            received.extend(payload["evidence"])
            return validator({"answer":"市盈率按市值与利润计算。[1][2]"})
        chat(packet, "stub", lambda *_args, **_fields: None, now=self.now, model=fake_model, snapshots=lambda _: self.store)
        self.assertTrue(any(row["key"] == "pe_ttm" and row["formula"] for row in received[0]["metrics"]))
        instrument = received[1]["instruments"][0]
        self.assertEqual((instrument["code"], instrument["metrics"][0]["value"]), ("000300.SH", 13.5793))
        self.assertEqual(instrument["metrics"][0]["as_of"], day)
        self.assertIn("最近四个季度", instrument["metrics"][0]["formula"])
        self.assertGreater(self.store.metric_definitions(["沪深300的市盈率 PE（供应商）"], None).count, 0)
        self.assertEqual(self.store.instrument([], "2026-11-19", packet["page_context"]).count, 0)

    def test_report_reader_pins_current_report_instead_of_using_old_news_context(self):
        ident = "1"*24
        url = "https://pdf.dfcfw.com/pdf/report.pdf"
        folder = self.site/"reports"
        folder.mkdir(parents=True)
        self.write(folder/"items",ident+".json",{"source":"primary_research_reports","report":{
            "id":ident,"title":"腾讯资本开支点评","broker":"华龙证券","url":url,"date":"2026-11-20"},
            "summary":{"text":"关注资本开支和云业务。","basis":"source_abstract"}})
        private = self.root/"research-reports"
        private.mkdir()
        self.write(private/"evidence",ident+".json",{"id":ident,"url":url,"total_pages":2,"pages":[
            {"page":1,"text":"首页行业概览。"},{"page":2,"text":"腾讯第三季度资本开支数据。"}]})
        packet = parse_request(json.dumps({"question":"本篇第2页讲了什么？","answer_effort":"high",
            "history":[{"role":"assistant","text":"上一轮是快讯。"}],"page_context":{
                "page":"report-reader","report_id":ident,"report_page":1,"url":"../../admin"}}))
        self.assertNotIn("url",packet["page_context"])
        events = []
        stages = []
        def model(payload,key,prompt,validator,budget,*,stage,answer_effort=None):
            stages.append((stage, answer_effort))
            self.assertNotIn("answer_effort",payload)
            evidence, = payload["evidence"]
            self.assertEqual(evidence["skill"],"reports")
            self.assertEqual(evidence["report"]["title"],"腾讯资本开支点评")
            self.assertEqual(evidence["original_pdf_excerpts"][0]["page"],2)
            if stage == REVIEW_STAGE:
                self.assertEqual(payload["draft"], "第二页讨论腾讯资本开支。[1]")
                return validator({"decision":"accept","note":"","skills":[]})
            return validator({"answer":"第二页讨论腾讯资本开支。[1]"})
        chat(packet,"stub",lambda kind,**data:events.append((kind,data)),now=self.now,model=model,
             snapshots=lambda _:self.store)
        self.assertEqual(events[-1][1]["sources"][0]["href"],"/reports/?id="+ident)
        self.assertEqual(stages, [(ANSWER_STAGE, "high"), (REVIEW_STAGE, None)])
        self.assertEqual(len(events[-1][1]["progress"]["steps"]),len(events)-1)
        self.assertGreaterEqual(events[-1][1]["progress"]["elapsed_ms"],0)

    def test_selected_pair_bypasses_planner_and_keeps_two_separate_sources(self):
        selected=["1"*24,"2"*24]
        unrelated="3"*24
        folder=self.site/"reports"/"items"
        folder.mkdir(parents=True)
        for i,ident in enumerate(selected+[unrelated]):
            self.write(folder,ident+".json",{"source":"primary_research_reports","report":{
                "id":ident,"title":"公司研究"+str(i),"date":"2026-11-19","broker":"研究所"},
                "summary":{"text":"正文摘要"+str(i),"basis":"source_abstract"}})
        stages=[]
        def model(payload,key,prompt,validator,budget,*,stage,**opts):
            stages.append(stage)
            self.assertEqual([r["report"]["id"] for r in payload["evidence"]],selected)
            if stage==REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            self.assertEqual(payload["evidence"][1]["published_summary"],"正文摘要1")
            return validator({"answer":"两篇研报都提到相关业务。[1][2]","used_items":[selected[0]]})
        def run(ids):
            events=[]
            packet=parse_request(json.dumps({"question":"对比我选中的两篇研报，说明共识、分歧与各自依据，分清预测和已披露事实。",
                "page_context":{"page":"reports","visible_reports":[unrelated],"selected_reports":ids}}))
            chat(packet,"stub",lambda kind,**data:events.append(data),now=self.now,model=model,snapshots=lambda _:self.store)
            return events[-1]
        result=run(selected)
        self.assertEqual(stages,[ANSWER_STAGE,REVIEW_STAGE])
        self.assertEqual([item["id"] for item in result["items"]],selected)
        self.assertEqual([s["href"] for s in result["sources"]],["/reports/?id="+r for r in selected])
        stages.clear()
        for bad in [[selected[0],selected[0]],["../conf",unrelated],[{},None],None,
                    selected+[unrelated],["a"*24,selected[1]]]:
            reply=run(bad)
            self.assertFalse(reply["items"])
            self.assertNotIn("正文摘要",reply["answer"])
            self.assertFalse(stages)
        self.write(folder,selected[1]+".json",{"source":"primary_research_reports","report":{
                "id":selected[1],"title":"只有标题","date":"2026-11-19","broker":"研究所"}})
        self.store=Published(self.now,self.root,self.site)
        self.assertIn("缺少",run(selected)["answer"])
        self.assertFalse(stages)

    def test_cross_page_report_search_can_follow_multiple_evidence_leads(self):
        day = "2026-11-20"
        exact, other = "a"*24, "b"*24
        folder = self.site / "reports"
        folder.mkdir(parents=True)
        reports = [{"id":exact,"title":"茅台产能跟踪","date":day,"code":"600519.SH","company":"贵州茅台","url":"https://example.com/one.pdf"},
                   {"id":other,"title":"白酒板块跟踪","date":day,"url":"https://example.com/two.pdf"}]
        self.write(folder, "index.json", {"count":2, "page_count":1})
        self.write(folder / "pages", "1.json", {"reports":[{k:r[k] for k in ("id","title","date")} for r in reports]})
        (self.root / "research-reports").mkdir()
        for report in reports:
            self.write(folder / "items", report["id"]+".json", {
                "source":"primary_research_reports", "report":report, "summary":{"text":"摘要"},
            })
            self.write(self.root / "research-reports" / "evidence", report["id"]+".json", {
                "id":report["id"], "url":report["url"], "pages":[{"page":1,"text":"相关研究论据。"}],
            })
        self.assertEqual(self.store.reports(["600519.SH"],None).facts["matched_reports"][0]["report"]["id"], exact)
        ident = "stock-api-news-123"
        name = sha256(ident.encode()).hexdigest()+".json"
        self.write(self.root / "request-usage", "public-news.json", {"articles":[{
            "id":ident, "title":"白酒行业发布消费数据", "published_at":day+"T12:00:00+08:00",
            "source":"公告媒介", "article_text_url":"./data/cloud-articles/"+name,
        }]})
        (self.root / "news-output").mkdir()
        self.write(self.root / "news-output" / "articles", name, {
            "id":ident, "status":"complete", "full_text":"已发布原文。",
        })
        self.write(self.store.out, "board-stock-quotes.json", {"stocks":[{
            "id":"600519.SH","name":"贵州茅台","price":1483.4,"quote_timestamp":day+"T14:56:38+08:00",
        }]})
        self.write(self.store.out, "company-announcements-week.json", {"week_start":"2026-11-16","announcements":[{
            "id":"ac","title":"贵州茅台公告","code":"600519.SH","date":day,
        }]})
        date_query = lambda skill, term: {"id":skill,"terms":[term],"date":None}
        stages, events = [], []

        def model(payload, key, prompt, validator, budget, *, stage):
            stages.append(stage)
            if stage == PLAN_STAGE:
                return validator({"skills":[date_query("reports","茅台产能跟踪")]})
            original = payload["evidence"][0]["matched_reports"][0]
            self.assertEqual(original["original_pdf_excerpts"][0]["text"], "相关研究论据。")
            if stage == REVIEW_STAGE:
                remaining = payload["retries_remaining"]
                if remaining == 3:
                    self.assertEqual(payload["draft"],"候选回答")
                    skills = [date_query("reports","/reports/?id="+other), date_query("instrument","600519.SH")]
                elif remaining == 2:
                    self.assertEqual(payload["draft"],"第一轮补查。[1][2][3]")
                    skills = [date_query("news",ident), date_query("announcements","600519.SH")]
                elif remaining == 1:
                    skills = [date_query("news",ident.upper())]
                else:
                    self.assertEqual(payload["source_lookup_status"],"already_searched")
                    self.assertEqual(payload["draft"],"已补查的最终回答。[1][2][3][4][5]")
                    return validator({"decision":"accept","note":"","skills":[]})
                return validator({"decision":"read","note":"核对新的来源。","skills":skills})
            if "review_feedback" not in payload:
                return validator({"answer":"候选回答"})
            _, supplemental, instrument, *matches = payload["evidence"]
            self.assertEqual(supplemental["matched_reports"][0]["report"]["id"], other)
            self.assertEqual(instrument["instruments"][0]["quote"]["price"],1483.4)
            if not matches:
                return validator({"answer":"第一轮补查。[1][2][3]"})
            article, announcement = matches
            self.assertEqual(article["articles"][0]["original_excerpt"],"已发布原文。")
            self.assertEqual(announcement["titles"][0]["title"],"贵州茅台公告")
            return validator({"answer":"已补查的最终回答。[1][2][3][4][5]"})

        chat({"question":"请读茅台产能跟踪并核对全文","page_context":{"page":"overview"}},
             "stub", lambda kind, **data: events.append((kind,data)), now=self.now, model=model, snapshots=lambda _:self.store)
        self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE, ANSWER_STAGE,
                                  REVIEW_STAGE, ANSWER_STAGE, REVIEW_STAGE, REVIEW_STAGE])
        answers = [row for kind, row in events if kind == "answer"]
        self.assertEqual([row["answer"] for row in answers], ["已补查的最终回答。[1][2][3][4][5]"])
        self.assertEqual(answers[0]["sources"][1]["href"],"/reports/?id="+other)

    def test_searchable_report_catalog_skips_unrelated_detail_files(self):
        folder = self.site / "reports"
        folder.mkdir(parents=True)
        self.write(folder, "index.json", {"page_count":1})
        self.write(folder / "pages", "1.json", {"reports":[{
            "id":"a"*24,"date":"2026-11-20","title":"行业报告","company":"甲公司","code":"600100.SH","sectors":[],
        }]})
        from research_assistant_skills import read
        with patch("research_assistant_skills.read", wraps=read) as reader:
            result = self.store.reports(["000001.SZ"], None)
        self.assertEqual(result.count,0)
        self.assertFalse(any(call.args[0] == folder/"items" for call in reader.call_args_list))

    def test_review_amend_validates_edits_and_requires_note(self):
        edit = {"old": "124万股", "new": "124股"}
        result = validate_review({"decision": "amend", "note": "核对单位", "edits": [edit]})
        self.assertEqual(result["decision"], "amend")
        self.assertEqual(result["edits"], [edit])
        for note, edits in [
            ("", [edit]), ("核对", []), ("核对", [edit] * 4),
            ("核对", [{"old": "", "new": "新内容"}]),
            ("核对", [{"old": "旧", "new": 24}]),
            ("核对", [{"old": "长" * 161, "new": "字"}]),
            ("核对", [{"old": "字", "new": "长" * 161}]),
        ]:
            with self.subTest(note=note, edits=edits), self.assertRaises(ValueError):
                validate_review({"decision": "amend", "note": note, "edits": edits})

    def test_review_amends_exact_date_and_units_without_another_model_call(self):
        self.write(self.store.state / "request-usage", "public-news.json", {"recent_articles": [
            {"id": "other", "title": "另一条快讯", "published_at": "2026-11-20T16:00:00+08:00"},
            {"id": "correct", "title": "样本公司披露124股", "published_at": "2026-11-20T09:00:00+08:00"},
        ]})
        draft = "11月19日的快讯记载样本公司披露124万股。[1]未给出交易动因。重复。"
        expected = "11月20日的快讯记载样本公司披露124股。[1]未给出交易动因。"
        stages, events = [], []
        def model(packet, key, prompt, validator, budget, *, stage, answer_effort=None):
            stages.append(stage)
            if stage == PLAN_STAGE:
                return validator({"skills": [{"id": "news", "terms": [], "date": None}]})
            if stage == REVIEW_STAGE:
                self.assertEqual(packet["draft"], draft)
                return validator({"decision": "amend", "note": "对照已读快讯核正日期和股数，去掉重复句。",
                                  "edits": [{"old": "11月19日", "new": "11月20日"},
                                            {"old": "124万股", "new": "124股"},
                                            {"old": "重复。", "new": ""}]})
            return validator({"answer": draft, "used_items": ["correct"]})
        chat({"question": "这条披露的是哪天、多少股？"}, "stub",
             lambda kind, **data: events.append((kind, data)), now=self.now, model=model, snapshots=lambda _:self.store)
        self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE])
        self.assertEqual(events[-1][1]["answer"], expected)
        self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [1])
        self.assertEqual([row["id"] for row in events[-1][1]["items"]], ["correct"])

    def test_unsafe_amendments_fall_back_to_original_answer_model(self):
        self.write(self.store.state / "request-usage", "public-news.json", {"recent_articles": [
            {"id": "n1", "title": "样本披露", "published_at": "2026-11-20T09:00:00+08:00"},
        ]})
        draft = "样本披露。前期及前期。[1]"
        expected = "按资料可确认样本披露。[1]"
        for edit in [{"old": "前期", "new": "本期"}, {"old": "不存在", "new": "本期"},
                     {"old": "[1]", "new": "[2]"}, {"old": "[1]", "new": "[99]"},
                     {"old": "[1]", "new": "[1][1234]"}, {"old": "[1]", "new": ""}]:
            with self.subTest(edit=edit):
                stages, events = [], []
                def model(packet, key, prompt, validator, budget, *, stage, answer_effort=None):
                    stages.append(stage)
                    if stage == PLAN_STAGE:
                        return validator({"skills": [{"id": "news", "terms": [], "date": None},
                                                     {"id": "policy", "terms": [], "date": None}]})
                    if stage == REVIEW_STAGE:
                        if packet["draft"] == expected:
                            return validator({"decision": "accept", "note": "", "skills": []})
                        return validator({"decision": "amend", "note": "按来源核实后修正。",
                                          "edits": [{"old": "样本披露。", "new": "样本已披露。"}, edit]})
                    if "previous_draft" in packet:
                        self.assertEqual(packet["previous_draft"], draft)
                        self.assertEqual(packet["review_feedback"], "按来源核实后修正。")
                        self.assertEqual(answer_effort, "high")
                        return validator({"answer": expected, "used_items": ["n1"]})
                    return validator({"answer": draft, "used_items": ["n1"]})
                chat({"question": "样本实际披露了什么？", "answer_effort": "high"}, "stub",
                     lambda kind, **data: events.append((kind, data)), now=self.now, model=model, snapshots=lambda _:self.store)
                self.assertEqual(stages.count(ANSWER_STAGE), 2)
                self.assertEqual(events[-1][1]["answer"], expected)
                self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [1])

    def test_repeated_lookup_can_switch_to_a_new_source_without_regenerating(self):
        self.write(self.store.out, "policy-watch.json", {"items": [
            {"date": "2026-11-20", "source": "样本机构", "title": "样本征求意见稿", "stage": "征求意见"},
        ]})
        empty_read = {"id": "news", "terms": ["样本"], "date": None}
        policy_read = {"id": "policy", "terms": ["样本"], "date": None}
        stages, reviews, events = [], [], []
        def model(packet, key, prompt, validator, budget, *, stage):
            stages.append(stage)
            if stage == PLAN_STAGE:
                return validator({"skills": [empty_read]})
            if stage == REVIEW_STAGE:
                reviews.append((packet["draft"], packet["source_lookup_status"]))
                if len(reviews) == 1:
                    return validator({"decision": "read", "note": "核对快讯", "skills": [empty_read]})
                if len(reviews) == 2:
                    return validator({"decision": "read", "note": "改查政策原文", "skills": [policy_read]})
                return validator({"decision": "accept", "note": "", "skills": []})
            if any(row["skill"] == "policy" and row["count"] for row in packet["evidence"]):
                return validator({"answer": "11月20日发布征求意见稿。[2]"})
            return validator({"answer": "尚未读到相关快讯。"})
        chat({"question": "请核对样本政策发布情况。"}, "stub", lambda kind, **data: events.append((kind, data)),
             now=self.now, model=model, snapshots=lambda _:self.store)
        self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE, REVIEW_STAGE, ANSWER_STAGE, REVIEW_STAGE])
        self.assertEqual(reviews[1], ("尚未读到相关快讯。", "already_searched"))
        self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [2])

    def test_duplicate_reads_reach_a_final_review_with_no_further_lookup(self):
        self.write(self.store.out, "policy-watch.json", {"items": [
            {"date": "2026-11-20", "source": "样本机构", "title": "样本征求意见稿", "stage": "征求意见"},
        ]})
        query = {"id": "policy", "terms": ["样本"], "date": None}
        for final_decision in ("accept", "amend"):
            with self.subTest(final_decision=final_decision):
                stages, reviews, events = [], [], []
                draft = ("已发布" if final_decision == "accept" else "将发布") + "征求意见稿。[1]"
                def model(packet, key, prompt, validator, budget, *, stage):
                    stages.append(stage)
                    if stage == PLAN_STAGE:
                        return validator({"skills": [query]})
                    if stage == ANSWER_STAGE:
                        return validator({"answer": draft})
                    self.assertEqual(packet["draft"], draft)
                    self.assertEqual(len(packet["evidence"]), 1)
                    reviews.append(packet["retries_remaining"])
                    if packet["retries_remaining"]:
                        return validator({"decision": "read", "note": "再次查阅", "skills": [query]})
                    self.assertEqual(packet["source_lookup_status"], "already_searched")
                    return validator({"decision": final_decision, "note": "确认发布日期。", "skills": [],
                                      "edits": [{"old": "将发布", "new": "已发布"}]})
                chat({"question": "样本政策已经发布了吗？"}, "stub", lambda kind, **data: events.append((kind, data)),
                     now=self.now, model=model, snapshots=lambda _:self.store)
                self.assertEqual(reviews, [MAX_REVIEW_RETRIES, 0])
                self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE, REVIEW_STAGE])
                self.assertEqual(events[-1][1]["answer"], "已发布征求意见稿。[1]")
                self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [1])

    def test_review_keeps_the_existing_reference_when_alternate_terms_return_identical_facts(self):
        self.write(self.store.out, "policy-watch.json", {"items":[
            {"date":"2026-11-20","source":"样本机构","title":"样本征求意见稿","stage":"征求意见"},
        ]})
        stages, events = [], []
        def model(packet, key, prompt, validator, budget, *, stage):
            stages.append(stage)
            if stage == PLAN_STAGE:
                return validator({"skills":[{"id":"policy","terms":["样本"],"date":None}]})
            if stage == ANSWER_STAGE:
                return validator({"answer":"11月20日发布征求意见稿。[1]"})
            if packet["source_lookup_status"] == "already_searched":
                self.assertEqual(len(packet["evidence"]), 1)
                return validator({"decision":"accept"})
            return validator({"decision":"read","note":"用全称复查",
                              "skills":[{"id":"policy","terms":["样本征求意见稿"],"date":None}]})
        chat({"question":"请核对政策原文。"}, "stub",
             lambda kind, **data: events.append((kind,data)), now=self.now, model=model,
             snapshots=lambda _:self.store)
        self.assertEqual(stages, [PLAN_STAGE, ANSWER_STAGE, REVIEW_STAGE, REVIEW_STAGE])
        self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [1])

    def test_writer_retries_empty_and_nonexistent_source_references_once(self):
        self.write(self.store.out, "policy-watch.json", {"items": [
            {"date": "2026-11-20", "source": "样本机构", "title": "样本文件"},
        ]})
        for bad_ref, corrected in [("[2]", True), ("[9876]", True), ("[2]", False)]:
            with self.subTest(bad_ref=bad_ref, corrected=corrected):
                attempts, events = [], []
                def model(packet, key, prompt, validator, budget, *, stage):
                    if stage == PLAN_STAGE:
                        return validator({"skills": [{"id": "policy", "terms": [], "date": None},
                                                     {"id": "news", "terms": [], "date": None}]})
                    if stage == REVIEW_STAGE:
                        self.assertEqual(packet["draft"], "已收录样本文件。[1]")
                        return validator({"decision": "accept", "skills": []})
                    attempts.append("format_retry" in packet)
                    ref = "[1]" if attempts[-1] and corrected else bad_ref
                    try:
                        return validator({"answer": "已收录样本文件。" + ref})
                    except ValueError as error:
                        # The provider translates validator errors to ModelFailure.
                        raise ModelFailure("invalid_analysis") from error
                def run():
                    return chat({"question": "核对样本文件是否收录。"}, "stub",
                                lambda kind, **data: events.append((kind, data)),
                                now=self.now, model=model, snapshots=lambda _:self.store)
                if corrected:
                    run()
                    self.assertEqual([row["ref"] for row in events[-1][1]["sources"]], [1])
                else:
                    with self.assertRaises(ModelFailure):
                        run()
                    self.assertFalse(any(kind == "answer" for kind, _ in events))
                self.assertEqual(attempts, [False, True])

    def test_two_consecutive_empty_reads_trigger_one_closing_review(self):
        outcomes, queries, reviews = [], [], []

        def model(packet, key, prompt, validator, budget, *, stage):
            if stage == PLAN_STAGE:
                return validator({"skills":[{"id":"trend","terms":["具身智能"],"date":None}]})
            if stage == REVIEW_STAGE:
                reviews.append((packet["draft"], packet["source_lookup_status"]))
                terms = [str(packet["retries_remaining"])]
                return validator({"decision":"read","note":"尚无线索","skills":[{"id":"news","terms":terms,"date":None}]})
            queries.append((packet.get("source_lookup_status"), len(packet["evidence"])))
            return validator({"answer":"已收录的证据不足。"})

        chat({"question":"具身智能为什么波动？"}, "stub", lambda kind, **data:outcomes.append((kind, data)),
             now=self.now, model=model, snapshots=lambda _:self.store)
        # A closing review still asking to read more cannot certify a new
        # unchecked draft. Stop after the first completion and use site facts.
        self.assertEqual(queries, [(None, 1)])
        self.assertNotIn("已收录的证据不足。",outcomes[-1][1]["answer"])
        self.assertEqual(reviews, [("已收录的证据不足。", "ready")] +
                         [("已收录的证据不足。", "no_matches")] * 2)
        self.assertEqual([data["detail"] for kind, data in outcomes
                          if kind == "step" and data["label"] == "查阅已发布快讯"], ["3", "2"])
        self.assertEqual(outcomes[-1][0], "answer")

    def test_announcement_search_reads_week_and_date_archive_with_analysis(self):
        day, ident = "2026-11-17", "d"*16
        row = {"id":ident,"date":day,"code":"600519.SH","name":"贵州茅台","title":"生产经营情况公告",
               "published_at":day+"T17:15:00+08:00"}
        self.write(self.store.out,"company-announcements-week.json",{"week_start":"2026-11-16","announcements":[row]})
        self.write(self.store.out/"company-announcements","2026-11-17.json",{"trade_date":day,"announcements":[row]})
        self.write(self.store.out/"announcement-analysis","2026-11-17.json",{
            "date":day,"source":"announcement_analysis",
            "items":{ident:{"summary":"披露产量","basis":"original","evidence":"报告原文节选"}},
        })
        for terms, requested in [(["贵州茅台"], None), ([ident], day)]:
            result = self.store.announcements(terms, requested)
            self.assertEqual(result.count, 1)
            self.assertEqual(result.facts["titles"][0]["summary_basis"],"original")
            self.assertEqual(result.facts["titles"][0]["published_at"],row["published_at"])
        self.assertEqual(self.store.announcements(["600519"], "2026-11-18").count, 0)

    def test_date_only_batch_is_not_reported_as_midnight_release(self):
        day = "2026-11-17"
        row = {"id":"d"*16,"date":day,"code":"600519.SH","name":"贵州茅台","title":"生产经营情况公告",
               "published_at":day+"T00:00:00+08:00"}
        self.write(self.store.out,"company-announcements.json",{"trade_date":day,"announcements":[row]})
        fields = self.store.announcements([],None).facts["titles"][0]
        self.assertEqual(fields["time_precision"],"disclosure_date")
        self.assertEqual(fields["date"],day)
        self.assertNotIn("published_at",fields)

    def test_research_reads_global_index_by_alias_and_page_context(self):
        self.write(self.store.out, "daily-market.json", {"global_indices":{
            "SPX":{"history":[{"date":"2026-11-20","close":4150,"change_pct":1.2}]},
        }})
        packet = parse_request(b'{"question":"current index","page_context":{"page":"overview","subjects":[{"type":"index","code":"SPX"}]}}')
        self.assertEqual(packet["page_context"]["subjects"], [{"type":"index","code":"SPX"}])
        for terms in (["标普500"], []):
            result = self.store.instrument(terms, None, packet["page_context"])
            self.assertEqual(result.facts["instruments"][0]["quote"]["price"], 4150)
        self.assertEqual(self.store.market([], None).facts["global_indices"][0]["as_of"], "2026-11-20")

    def test_invalid_report_id_never_falls_back_to_news(self):
        packet = parse_request(b'{"question":"summarize","page_context":{"page":"report-reader","report_id":"../../admin"}}')
        self.assertNotIn("report_id",packet["page_context"])
        events = []
        chat(packet,"stub",lambda kind,**data:events.append((kind,data)),now=self.now,
             model=lambda *args,**kwargs:self.fail("no model call when current report is missing"),
             snapshots=lambda _:self.store)
        self.assertIn("无法读取当前研报",events[-1][1]["answer"])
        self.assertEqual(events[-1][1]["sources"],[])
        with self.assertRaises(ValueError):
            parse_request(b'{"question":"test","answer_effort":"unknown"}')

    def test_trend_summary_excludes_delayed_or_misaligned_observations(self):
        start,day = "2026-11-06","2026-11-20"
        def board(code,name,change,group="sw",since=start,through=day):
            window = {"start_date":since, "state":1 if change>0 else -1, "return_pct":change}
            return {"id":code,"name":name,"group":group,"as_of":through,"windows":{"10":window}}
        rising = board("801120.SI","食品饮料",6)
        rising["leaders"]=[{"id":"000001.SZ","name":"同日样本"},{"id":"000002.SZ","name":"旧样本"}]
        self.write(self.store.out,"trends.json",{"expected_date":day,
            "market":[board("sh000001","上证",1)],"boards":[rising,board("801780.SI","银行",-2),
            board("wrongperiod","错位",32,since="2026-11-05"),
            board("old","滞后",90,through="2026-11-19"),board("other","另一分类",53,group="ths")],
            "stocks":{"000001.SZ":board("000001.SZ","同日样本",2),
                      "000002.SZ":board("000002.SZ","旧样本",10,since="2026-11-04")}})
        context={"page":"trend","trend_group":"sw","window":10}
        data=self.store.trend([],None,context)
        overview=data.facts["distribution"]
        self.assertEqual(overview["median_pct"],2)
        self.assertEqual(overview["total"],2)
        self.assertEqual([r["name"] for r in overview["example"]["leaders"]],["同日样本"])
        self.assertEqual(self.store.trend([],None,dict(context,trend_group="ths")).count,1)
        self.assertNotIn("distribution",self.store.trend([],"2026-11-19",context).facts)
        events=[]
        query="概括当前申万一级近10个交易日的趋势分布、涨跌幅中位数和分化，举一个板块对比它的龙头。"
        packet=parse_request(json.dumps({"question":query,"page_context":context}).encode())
        self.assertEqual(packet["page_context"]["trend_group"],"sw")
        chat(packet,"stub",lambda kind,**fields:events.append((kind,fields)),now=self.now,
             snapshots=lambda _:self.store,model=lambda *args,**kwargs:self.fail("unnecessary model call"))
        result=events[-1][1]
        for token in ("2026-11-06","2026-11-20","2/4","1 涨","1 跌","同日样本","8.00 个百分点","[1]"):
            self.assertIn(token,result["answer"])
        self.assertNotIn("旧样本",result["answer"])
        self.assertEqual(result["sources"][0]["count"],2)

    def test_pipeline_reports_real_skill_reads_and_keeps_trend_leaders_nested(self):
        day = "2026-11-20"
        window = {"state": 0, "return_pct": 0.21, "start_date": "2026-11-13"}
        self.write(self.store.out, "trends.json", {"boards": [
            {"id": "886069.TI", "name": "人形机器人", "as_of": day, "windows": {"5": {**window, "state": -2}},
             "leaders": [{"id":"000001.SZ", "name":"测试股票"}]}],
            "stocks": {"000001.SZ": {"as_of": day, "windows": {"5": window}}}})
        events = []
        seen = []
        def fake_model(packet, key, prompt, validator, budget, *, stage):
            seen.append(packet)
            if "evidence" not in packet:
                return validator({"skills":[{"id":"trend","terms":["具身智能"],"date":None}]})
            if stage == REVIEW_STAGE:
                return validator({"decision":"accept","note":"","skills":[]})
            return validator({"answer":"板块下降，龙头波动。[1]"})
        chat({"question":"具身智能如何？","history":[],"suggested_skill":None}, "stub",
             lambda kind, **fields: events.append((kind, fields)), now=self.now, model=fake_model,
             snapshots=lambda _: self.store)
        self.assertEqual([kind for kind, _ in events], ["step"]*6+["answer"])
        record = seen[-1]["evidence"][0]["rows"][0]
        self.assertEqual(record["windows"]["5"]["trend"], "大幅下降")
        self.assertEqual(record["leaders"][0]["windows"]["5"]["trend"], "波动")
        self.assertEqual(events[-1][1]["sources"][0]["date"], day)

    def test_visible_metric_day_and_difference_are_recomputed_from_history(self):
        self.write(self.store.out,"market-fundamentals.json",{"history":[
            {"date":"2026-11-18","advancing_pct":72.345,"financing_balance":4000000000},
            {"date":"2026-11-19","advancing_pct":60.051,"exchanges":["SSE"]},
            {"date":"2026-11-20","advancing_pct":52.1,"exchanges":["SSE","SZSE","BSE"]}],
            "methodology":{"advancing_pct":"上涨只数除以有效样本数。"}})
        ctx={"page":"overview","market_metric":"advancing_pct","market_day":"2026-11-19",
             "market_base_day":"2026-11-18","value":-99999,"basis":"用户随意给定"}
        for q in ("这两个日期差了多少？","这两天相差多少","11月18日和11月19日的沪深上涨家数占比相差多少？"):
            answer=self.ask_visible(q,ctx)
            self.assertIn("减少 12.29 个百分点",answer["answer"])
            self.assertNotIn("99999",answer["answer"])
            self.assertNotIn("2026-11-20",answer["answer"])
            self.assertEqual(answer["sources"][0]["count"],2)
        explicit=self.ask_visible("核对图中沪深上涨家数占比在2026-11-20较2026-11-19的读数和差额，说明统计口径。",ctx)["answer"]
        self.assertIn("上涨只数除以",explicit)
        self.assertIn("减少 7.95 个百分点",explicit)
        for q in ("这天为什么没有数据？","11月19日的融资余额是多少？"):
            answer=self.ask_visible(q,{**ctx,"market_metric":"financing_balance"})["answer"]
            self.assertIn("尚缺深交所、北交所",answer)
            self.assertNotIn("40.00",answer)
            self.assertNotIn("2026-11-18",answer)

    def test_exchange_financing_never_uses_a_partial_total_or_a_different_day(self):
        self.write(self.store.out,"market-fundamentals.json",{"history":[
            {"date":"2026-11-18","financing_balance":6300000000,"exchanges":["SSE","SZSE","BSE"],
             "financing_by_exchange":{"SSE":4000000000,"SZSE":2100000000,"BSE":200000000}},
            {"date":"2026-11-19","exchanges":["SSE"],"financing_by_exchange":{"SSE":4300000000}}]})
        ctx={"page":"overview"}
        for q in ("11月19日上交所融资余额是多少？","沪市最新融资余额","上交所的融资余额"):
            result=self.ask_visible(q,ctx)
            self.assertIn("43.00 亿元",result["answer"])
            self.assertEqual(result["sources"][0]["date"],"2026-11-19")
        self.assertIn("暂无",self.ask_visible("11月19日深交所融资余额",ctx)["answer"])
        self.assertIn("21.00 亿元",self.ask_visible("深交所融资余额",ctx)["answer"])
        result=self.ask_visible("11月19日融资余额是多少？",ctx)
        self.assertIn("上交所 43.00",result["answer"])
        self.assertIn("尚缺深交所、北交所",result["answer"])
        self.assertNotIn("63.00",result["answer"])

    def test_turnover_board_reference_is_never_used_as_regular_turnover(self):
        self.write(self.store.out,"market-fundamentals.json",{"history":[
            {"date":"2026-11-17","incomplete_amount":{"regular":123000000,"reported_after":28000000,"missing":{"SH":7,"SZ":0},
                "counts":{"SH":100,"SZ":100}},
                "board_amounts":{"SH_A":50000000,"SH_STAR":50000000,"主板A股":30000000,"创业板A股":10000000}}]})
        ctx={"page":"overview","market_metric":"trading_amount","market_day":"2026-11-17"}
        gap=self.ask_visible("这一天为什么没有数据？",ctx)["answer"]
        self.assertIn("仅普通成交 1.23 亿元",gap)
        self.assertIn("分板块汇总约 1.40 亿元",gap)
        self.assertIn("已披露盘后成交 0.28 亿元",gap)
        self.assertIn("不纳入曲线和差额",gap)

    def test_selected_volume_requires_same_basis_complete_split_and_no_future(self):
        self.write(self.store.out,"market-fundamentals.json",{"history":[
            {"date":"2026-11-17","incomplete_volume":{"regular":123000000,"missing":{"SH":7,"SZ":0},
                "counts":{"SH":100,"SZ":100}}},
            {"date":"2026-11-18","trading_volume":156,"sh_volume":3,"sz_volume":8},
            {"date":"2026-11-19","trading_volume":125,"sh_volume":100,"sz_volume":25,"volume_basis":"普通成交"},
            {"date":"2026-11-20","trading_volume":135,"sh_volume":100,"sz_volume":35,"volume_basis":"含盘后"},
            {"date":"2026-11-22","trading_volume":166,"sh_volume":100,"sz_volume":66,"volume_basis":"含盘后"}]})
        ctx={"page":"overview","market_metric":"trading_volume","market_day":"2026-11-20","market_base_day":"2026-11-19"}
        answer=self.ask_visible("这两个日期差额是多少？",ctx)["answer"]
        self.assertIn("成交口径不同",answer)
        self.assertNotIn("增加",answer)
        gap=self.ask_visible("11月17日的两市成交量为什么没有？",ctx)["answer"]
        self.assertIn("沪市 7 只缺盘后",gap)
        self.assertIn("仅普通成交 1.23 亿股",gap)
        self.assertIn("未能核对",self.ask_visible("11月18日的两市成交量是多少？",ctx)["answer"])
        future=self.ask_visible("11月22日的沪深两市成交量是多少？",ctx)
        self.assertIn("尚未到",future["answer"])
        self.assertNotIn("166",future["answer"])
        self.assertFalse(future["sources"])
        self.assertIn("未能核实日期",self.ask_visible("2月30日的两市成交量是多少？",ctx)["answer"])

    def test_chart_references_follow_window_and_reject_gaps_without_looking_ahead(self):
        ctx={"page":"overview","market_metric":"advancing_pct","market_day":"2026-11-20",
             "market_from":"2026-11-16","market_average":5}
        self.write(self.store.out,"market-fundamentals.json",{"history":[
            {"date":"2026-11-"+str(i),"advancing_pct":x} for i,x in enumerate([1,20,50,50,80,50,1],15)]})
        answer=self.ask_visible("图中的均线和分位是多少？",ctx)["answer"]
        self.assertIn("5 日均值为 50.00%",answer)
        self.assertIn("区间分位为 80.0%",answer)
        self.assertIn("有 4 个",answer)
        first=self.ask_visible("这里的区间分位怎么算的？",{**ctx,"market_day":"2026-11-17"})["answer"]
        self.assertIn("不足 5 个",first)
        self.assertNotIn("80.0%",first)
        self.assertIn("未凑齐连续 20 个",self.ask_visible("这里的20日均线是多少？",ctx)["answer"])
        self.assertIn("仅显示日值",self.ask_visible("当前的均线是多少？",{**ctx,"market_average":500})["answer"])

    def test_market_day_question_contract_and_unsafe_context_fields(self):
        import research_market_dates as dates
        for key,(name,unit) in dates.FIELDS.items():
            question="核对图中"+name+"在2026-11-20较2026-11-19的读数和差额，说明统计口径。"
            self.assertEqual(dates.request(question,{},self.now),(key,"2026-11-20","2026-11-19",True))
        context={"page":"overview","market_metric":"advancing_pct","market_day":"2026-11-20","market_base_day":"2026-11-19"}
        for q in ("这两个日期差多少，为什么？","恒生指数11月20日比11月19日涨了多少","市盈率11月19日是多少","这天可以买什么？"):
            self.assertIsNone(dates.request(q,context,self.now))
        packet=parse_request(json.dumps({"question":"比较看看","page_context":{**context,
            "market_day":"2026-13-37","market_base_day":"../../","market_value":456}}).encode())
        self.assertTrue(set(packet["page_context"]).isdisjoint({"market_day","market_base_day","market_value"}))

    def test_market_fundamentals_keep_indicator_dates_and_exact_history(self):
        self.write(self.store.out, "market-fundamentals.json", {"history":[
            {"date":"2026-11-19","financing_balance":100,"market_cap":5000,"exchanges":["SSE","SZSE","BSE"],"financing_pct":2.0,"pe_ttm":21},
            {"date":"2026-11-20","financing_balance":None,"financing_pct":None,"pe_ttm":20,"dividend_yield":0,
             "trading_volume":270,"sh_volume":120,"sz_volume":150,"volume_basis":"交易所汇总"},
            {"date":"2026-11-25","financing_balance":999,"pe_ttm":55}],
            "methodology":{"pe_ttm":"盈利样本"}})
        latest = self.store.market([], None).facts["market_fundamentals"]["indicators"]
        self.assertEqual((latest["financing_balance"]["date"],latest["pe_ttm"]["value"]), ("2026-11-19",20))
        self.assertEqual(latest["dividend_yield"]["value"],0)
        self.assertEqual(latest["trading_volume"], {"date":"2026-11-20","value":270,"sh_volume":120,"sz_volume":150,"volume_basis":"交易所汇总"})
        exact = self.store.market([], "2026-11-20").facts["market_fundamentals"]["indicators"]
        self.assertNotIn("financing_pct", exact)
        self.assertNotIn("market_fundamentals", self.store.market([], "2026-11-18").facts)

    def test_market_prefers_dated_close_and_labels_weighted_estimate(self):
        day, older = "2026-11-20", "2026-11-19"
        time = day+"T14:51:00+08:00"
        self.write(self.store.out, "live-quotes.json", {"market":[{"id":"sh000001", "name":"上证指数",
                     "quote_date":day,"quote_timestamp":time,"change_pct":100}]})
        self.write(self.store.out, "daily-market.json", {"trade_date":day,"bars":{
            "000001.SH":{day:{"change_pct":-2.1},older:{"change_pct":1.1}}}})
        self.write(self.store.out, "stock-quotes.json", {"board_estimates":[{"id":"801780.SI",
            "quote_date":day,"quote_timestamp":time,"change_pct":2.3,"sample_count":5,"estimate_phase":"close"}]})
        self.write(self.site, "ths-sector-catalog.json", {"sw_items":[{"code":"801780.SI","name":"银行"}]})
        latest = self.store.market([], None)
        self.assertEqual(latest.latest, day)
        self.assertEqual(latest.facts["indices"][0]["change_pct"], -2.1)
        self.assertEqual(latest.facts["indices"][0]["reference_sample"]["as_of"], time)
        self.assertEqual(latest.facts["selected_industries"][0]["basis"], "盘后权重股估算")
        historical = self.store.market([], older).facts
        self.assertEqual(historical["indices"][0]["change_pct"], 1.1)
        self.assertEqual(historical["industry_coverage"], [0, 1])

    def ask_visible(self,question,context,model=None):
        packet=parse_request(json.dumps({"question":question,"page_context":context}).encode())
        events=[]
        chat(packet,"stub",lambda kind,**data:events.append(data),now=self.now,snapshots=lambda _:self.store,
             model=model or (lambda *a,**kw:self.fail("A simple lookup should not call the model")))
        return events[-1]

    def test_selected_news_only_reads_approved_source_by_id_and_order(self):
        import hashlib
        item_id="channel-news-b"
        filename=hashlib.sha256(item_id.encode()).hexdigest()+".json"
        (self.root/"news-output").mkdir()
        self.write(self.root/"news-output"/"articles",filename,
                   dict(id=item_id,status="complete",full_text="上游公告包含新的执行条件。"))
        self.write(self.root/"request-usage","public-news.json",{"articles":[
            {"id":"a","title":"默认的其他新闻","published_at":"2026-11-20T14:10:00+08:00"},
            {"id":item_id,"title":"指定的试点","source":"新闻源","published_at":"2026-11-20T13:00:00+08:00",
             "article_text_url":"./data/cloud-articles/"+filename},
            {"id":"rumor","title":"未经核实","published_at":"2026-11-20T11:11:00+08:00","credibility":"rumor"}]})
        context={"page":"news","section":"news","visible_stories":[item_id,"a","rumor"],
                 "selected_story":{"id":item_id,"body":"伪造信息","title":"伪造标题","date":"2026-12-12"}}
        answer=self.ask_visible("第一条快讯说了什么？",context)["answer"]
        self.assertIn("指定的试点",answer)
        self.assertIn("上游公告包含新的执行条件",answer)
        self.assertNotIn("默认的其他新闻",answer)
        self.assertNotIn("伪造",answer)
        self.assertIn("默认的其他新闻",self.ask_visible("第2条资讯的标题",context)["answer"])
        self.assertIn("新闻源",self.ask_visible("这条快讯的来源",context)["answer"])
        for q in ("第三条新闻讲了什么？","请解读这条快讯「此前打开的标题」，区分已知事实、可能影响和不确定性。"):
            self.assertIn("核对",self.ask_visible(q,context)["answer"])
        self.assertIn("没有匹配",self.ask_visible("第十一条快讯说了什么？",context)["answer"])
        self.assertIn("没有匹配",self.ask_visible("这条快讯的标题",
            {**context,"selected_story":{"id":"../news-output/articles/a"}})["answer"])

    def test_visible_list_summary_stays_in_page_order_skips_unrelated_records(self):
        self.write(self.root/"request-usage","public-news.json",{"articles":[
            {"id":key,"title":"市场新闻"+key,"published_at":"2026-11-20T11:10:00+08:00"} for key in "abc"]})
        expected=["c","a"]
        def model(packet,key,prompt,validate,budget,*,stage):
            self.assertEqual(key,"stub")
            if stage==REVIEW_STAGE:
                return validate({"decision":"accept","note":"","skills":[]})
            self.assertTrue(packet["page_summary"])
            self.assertEqual(stage,ANSWER_STAGE)
            self.assertEqual(len(packet["evidence"]),1)
            self.assertEqual([r["id"] for r in packet["evidence"][0]["articles"]],expected)
            return validate({"answer":"本页显示两条经筛选的市场新闻。"})
        self.ask_visible("总结一下当前界面",{"page":"news","section":"news",
            "visible_stories":["c","c","https://example.invalid","a",3,None]},model)
        self.assertIn("没有匹配",self.ask_visible("总结一下当前界面",
            {"page":"news","section":"news","visible_stories":[]})["answer"])

    def test_visible_announcement_summary_preserves_credential_and_source_ids(self):
        rows=[dict(id="weekly",name="样本公司",code="600002.SH",title="新增产能项目公告",
                   date="2026-11-19",published_at="2026-11-19T19:32:00+08:00")]
        self.write(self.store.out,"company-announcements.json",{"trade_date":"2026-11-19","announcements":rows})
        self.write(self.store.out/"company-announcements","2026-11-19.json",{"announcements":rows})
        called=[]
        def model(packet,key,prompt,validate,budget,*,stage,**options):
            self.assertEqual(key,"stub")
            self.assertNotIn("stub",json.dumps(packet))
            called.append(stage)
            if stage==REVIEW_STAGE:
                return validate({"decision":"accept","note":"","skills":[]})
            self.assertEqual(stage,ANSWER_STAGE)
            self.assertEqual([r["id"] for r in packet["evidence"][0]["titles"]],["weekly"])
            return validate({"answer":"样本公司披露新增产能项目公告。[1]"})
        self.ask_visible("帮我总结当前页面",{"page":"news","section":"news-announcements",
                         "visible_stories":["weekly"],"visible_day":"2026-11-19"},model)
        self.assertIn(ANSWER_STAGE,called)

    def test_selected_announcement_reads_week_or_original_day_without_midnight_label(self):
        rows=[dict(id="weekly",name="样本公司",code="600002.SH",title="新增产能项目公告",
                   date="2026-11-19",published_at="2026-11-19T00:00:00+08:00")]
        self.write(self.store.out,"company-announcements.json",{"trade_date":"2026-11-21","announcements":[]})
        self.write(self.store.out,"company-announcements-week.json",{"week_start":"2026-11-16","announcements":rows})
        self.write(self.store.out/"company-announcements","2026-11-19.json",{"announcements":rows})
        self.write(self.store.out/"announcement-analysis","2026-11-19.json",
            {"source":"announcement_analysis","date":"2026-11-19","items":{"weekly":{"summary":"项目仍待批准","basis":"original"}}})
        context={"page":"news","section":"news-announcements","visible_stories":["weekly"],
                 "selected_story":{"id":"weekly","date":"2026-11-19"}}
        for q in ("第一份公告的摘要","这条公告说了什么？"):
            answer=self.ask_visible(q,context)["answer"]
            self.assertIn("项目仍待批准",answer)
            self.assertIn("2026-11-19",answer)
            self.assertNotIn("00:00",answer)
        self.assertIn("核对",self.ask_visible("第一份公告的摘要",{**context,"visible_day":"2026-11-20"})["answer"])
        self.assertIn("核对",self.ask_visible("这条公告的标题",
                {**context,"selected_story":{"id":"weekly","date":"2026-11-20"}})["answer"])

    def test_news_excludes_future_and_unconfirmed_rumors(self):
        self.write(self.root / "request-usage", "public-news.json", {"articles":[
            {"id":"a","title":"半导体新消息","published_at":"2026-11-20T14:10:00+08:00"},
            {"id":"b","title":"半导体传闻","published_at":"2026-11-20T14:10:00+08:00","credibility":"rumor"},
            {"id":"c","title":"半导体未到时间","published_at":"2026-11-22T14:10:00+08:00"}]})
        result = self.store.news(["半导体"], None)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.facts["articles"][0]["title"], "半导体新消息")

    def test_admin_usage_is_local_and_distinguishes_rejected_partial_receipts(self):
        from research_assistant import usage_request
        events=[]
        def lookup(question,data):
            body=dict(question=question,page_context={"page":"admin"})
            chat(parse_request(json.dumps(body).encode()),"stub",lambda kind,**value:events.append(value),
                 now=self.now,read_console=lambda:data,model=lambda *a,**k:self.fail("private stats sent to model"))
            return events[-1]
        group=dict(requests=3,failed=2,token_receipts=2,total_tokens=9876,median_ms=3201,p90_ms=24045,
                   failed_tokens=3123,failed_ms=9250,failed_token_receipts=1,failed_samples=2,failures=dict(truncated=1))
        span={**group,"scopes":{REVIEW_STAGE:group}}
        data={"minimax":dict(rolling={"60":span,"3600":span,"plan":span,"86400":span},
             scope_labels={REVIEW_STAGE:"回答复核"},plan={"fresh":False})}
        q="近1小时模型复核耗时和失败消耗了多少Token"
        got=lookup(q,data)
        answer=got["answer"]
        for expected in ("近 1 小时","回答复核","调用 3 次","9,876 Token","2/3","3.2 秒","24.0 秒",
                         "未通过 2 次","1 份回执","3,123 Token","输出截断 1 次"):
            self.assertIn(expected,answer)
        self.assertEqual(got["sources"][0]["href"],"/admin/")
        self.assertNotIn("3,123",lookup(q,None)["answer"])
        self.assertNotIn("3,123",lookup("本期复核失败用量",data)["answer"])
        result=lookup("最近1分钟、1小时、1天各环节失败消耗多少 token",data)["answer"]
        for note in ("近 1 分钟","近 1 小时","近 24 小时","回答复核最多"):
            self.assertIn(note,result)
        for denied in ("600519估值分析","昨天复核用时","近11小时模型调用","复核的提示词","公告摘要里的股票"):
            self.assertIsNone(usage_request(denied))

    def test_console_health_uses_a_fresh_clock_for_the_summary_and_previous_window(self):
        from research_assistant import quota_question
        now=self.now.timestamp()
        sample=dict(checked_at=now,fresh=True,interval=dict(start=now-3600,end=now+14400,used=25,remaining=75),
                    available=dict(chat=True),closed_windows=[
                      dict(start=now-18000,end=now-3600,last_at=now-3620,remaining=3,samples=85,
                           longest_gap=360,requests=19,token_receipts=16,total_tokens=34567)])
        data={"minimax":{"plan":sample}}
        def ask(q,authorized=True):
            events=[]
            packet=parse_request(json.dumps(dict(question=q,page_context={"page":"admin"})).encode())
            chat(packet,"stub",lambda kind,**kw:events.append(kw),now=self.now,
                 read_console=lambda:data if authorized else None,model=lambda *a,**k:self.fail("private data"))
            return events[-1]["answer"]
        self.assertIn("剩余 75%",ask("总结当前页面"))
        for q in ("额度还有多少","现在额度够用吗","模型的五小时额度什么时候重置","本期额度消耗得快吗"):
            self.assertIn("剩余 75%",ask(q))
        for q in ("融资额度还有多少","股票申购额度","今天的余额宝收益"):
            self.assertFalse(quota_question(q))
        previous=ask("上个窗口用了多少额度")
        for word in ("剩余 3%","85 次","6.0 分钟","34,567 Token","16 份回执"):
            self.assertIn(word,previous)
        self.assertNotIn("75%",previous)
        self.assertNotIn("34,567",ask("上期套餐用量",False))
        sample["closed_windows"][0]["end"]-=60
        self.assertNotIn("34,567",ask("上期套餐用量"))
        sample["weekly"]=dict(end=now-1)
        self.assertNotIn("75%",ask("总结当前页面"))
        sample.pop("weekly")
        sample["checked_at"]-=151
        sample["poll_error"]={"reason":"network","failures":4,"secret":"never-show"}
        for q in ("总结当前页面","五小时额度还有多少","本期额度多少"):
            self.assertNotIn("75%",ask(q))
        delayed=ask("套餐余额")
        self.assertIn("连接失败",delayed)
        self.assertIn("最近有效读数",delayed)
        self.assertNotIn("never-show",delayed)

    def test_evening_recovery_separates_sweeps_and_repaired_minutes(self):
        from research_assistant import console_topics
        from datetime import timedelta
        yesterday=self.now.date()-timedelta(days=1)
        snapshot=dict(day=str(yesterday),latest_only=True,minutes_complete=True,
                      checks=[dict(at=f"{yesterday}T21:00:28+08:00",new=3,missing=7,
                      missing_by_kind=dict(ths=5,stock=2),suspensions=1,minute_gaps=90)])
        data=dict(relay=dict(recovery_runs=snapshot))
        def query(q,allowed=True):
            events=[]
            packet=parse_request(json.dumps(dict(question=q,page_context={"page":"admin"})).encode())
            chat(packet,"stub",lambda kind,**kw:events.append(kw),now=self.now,
                 read_console=lambda:data if allowed else None,model=lambda *a,**k:self.fail("private stats"))
            return events[-1]
        question="昨天盘后补采怎么样，指数分钟数据补齐了吗？"
        result=query(question)
        self.assertIn("补采",result["sources"][0]["label"])
        for term in ("21:00:28","同花顺板块 5 项","个股 2 项","另有 1 只","缺 90 个点，此后已补齐","最后一轮"):
            self.assertIn(term,result["answer"])
        self.assertIn("无法核对",query("今天的日线缺口还有多少")["answer"])
        self.assertIn("无法核对",query("12月1日盘后补采如何")["answer"])
        snapshot["daily_pending"]=5
        self.assertIn("已核销 2 项日线，账本剩余 5 项",query(question)["answer"])
        snapshot.pop("minutes_complete")
        self.assertNotIn("此后已补齐",query(question)["answer"])
        self.assertFalse(query(question,False)["sources"])
        self.assertNotIn("90",query(question,False)["answer"])
        self.assertFalse(console_topics("美股指数昨晚补齐了吗"))
        self.assertFalse(console_topics("帮我分析600519日线缺口"))

    def test_capture_status_never_confuses_a_heartbeat_with_a_quote(self):
        from datetime import timedelta
        data=dict(relay=dict(capture=dict(state="ok",checked_at=self.now.isoformat(),recent_boards=0,
                                          board_at=(self.now-timedelta(hours=1)).isoformat())))
        def query(q,allowed=True):
            events=[]
            packet=parse_request(json.dumps(dict(question=q,page_context={"page":"admin"})).encode())
            chat(packet,"stub",lambda kind,**kw:events.append(kw),now=self.now,
                 read_console=lambda:data if allowed else None,model=lambda *a,**k:self.fail("private stats"))
            return events[-1]["answer"]
        question="同花顺板块的分时采样还在运行吗"
        self.assertIn("最近一轮运行正常",query(question))
        self.assertIn("尚无有效板块报价",query(question))
        data["relay"]["capture"].update(failed=["watches","private"],state="partial")
        self.assertIn("访问队列暂时异常",query("分时任务状态"))
        self.assertNotIn("private",query(question))
        data["relay"]["capture"]["checked_at"]=(self.now-timedelta(seconds=110)).isoformat()
        self.assertIn("90 秒未更新",query(question))
        self.assertNotIn("最近一轮",query(question))
        self.assertNotIn("90 秒未更新",query(question,False))

    def test_plan_answer_only_uses_authorized_live_receipt(self):
        packet=parse_request(json.dumps({"question":"5 小时套餐已用多少，哪些环节消耗最多？",
                                         "page_context":{"page":"admin"}}).encode())
        events=[]
        now=self.now.timestamp()
        sample={"checked_at":now,"fresh":True,"interval":{"start":now-3600,"end":now+14400,"used":11,"remaining":89},
                "available":{"archive":False,"chat":True}}
        stats={"minimax":{"plan":sample,"rolling":{"plan":{"scopes":{"news_analysis":{"total_tokens":3122,"requests":5}}}},
                          "scope_labels":{"news_analysis":"快讯"}}}
        def lookup(reader):
            chat(packet,"stub",lambda kind,**data:events.append(data),now=self.now,read_console=reader,
                 model=lambda *a,**kw:self.fail("private usage sent to a model"))
            return events[-1]["answer"]
        result=lookup(lambda:stats)
        self.assertIn("已用 11%",result)
        self.assertIn("3,122 Token",result)
        self.assertIn("暂缓历史标注",result)
        sample["limits"]={"archive":dict(reason="reserve",eligible_at=now+319)}
        self.assertIn("12:05:19",lookup(lambda:stats))
        self.assertNotIn("11%",lookup(None))
        sample["checked_at"]-=151
        self.assertNotIn("11%",lookup(lambda:stats))
        self.assertNotIn("3,122",lookup(lambda:stats))

    def test_private_progress_and_source_delays_do_not_trigger_remote_calls(self):
        payload={"as_of":"2026-11-21T11:59:59+08:00","minimax":{"progress":{
            "news":{"day":"2026-11-21","total":36,"ready":5,"included":35,"updated":"2026-11-21T11:35:20+08:00"},
            "news_polls":[{"source":"财联社","checked":"2026-11-21T11:50:19+08:00","valid":17,
                           "latest":"2026-11-21T11:10:00+08:00","added":0,"state":"ok"},
                          {"source":"新浪","checked":"2026-11-21T11:54:36+08:00","valid":0,"added":0,"state":"error"}],
            "news_delays":[{"source":"财联社","samples":16,"median":2389}],
            "announcements":{"start":"2026-11-20","total":2216,"ready":290,"title":7},
            "week":{"start":"2026-11-16","through":"2026-11-21","total":9594,"ready":3204,"title":94},
            "reports":{"total":958,"ready":815}}}}
        events=[]
        def ask(question,reader=lambda:payload):
            packet=parse_request(json.dumps({"question":question,"page_context":{"page":"admin"}}).encode())
            chat(packet,"unused",lambda kind,**data:events.append(data),now=self.now,read_console=reader,
                 model=lambda *a,**kw:self.fail("private progress sent to a model"))
            return events[-1]["answer"]
        result=ask("为什么财联社快讯没有更新？")
        for s in ("36 条快讯","单独解读 5 条","覆盖 35 条","39 分 49 秒","11:50:19 查询","11:10:00","本轮收录或补全 0 条"):
            self.assertIn(s,result)
        self.assertEqual(events[-1]["sources"][0]["href"],"/admin/")
        self.assertNotIn("新浪",result)
        self.assertIn("请求未返回有效数据",ask("新浪快讯入库延迟"))
        self.assertIn("6,390 份",ask("本周公告解读进度"))
        self.assertIn("1,926 份",ask("公告摘要还有多少没完成"))
        self.assertIn("143 篇",ask("研报进度怎么样"))
        self.assertIn("只统计全库研报",ask("本周研报收录了多少"))
        payload["minimax"]["progress"]["report_dates"]={"week":dict(start="2026-11-16",through="2026-11-22",
                            total=51,ready=22,oldest="2026-11-18")}
        reports=ask("本周研报收录了多少")
        self.assertIn("51 篇",reports)
        self.assertIn("29 篇未摘要",reports)
        self.assertIn("2026-11-18",reports)
        self.assertNotIn("958",reports)
        payload["relay"]={"publication_timing":dict(day="2026-11-20",groups=[
            dict(group="core",pairs=500,median=31,p95=63,within60=92.4),
            dict(group="indices",pairs=34,median=30,p95=37,within60=98)]),
            "intraday_quality":dict(day="2026-11-20",groups=[
                dict(api="rt_k",route="primary",ok=18,requests=20,limited=1,timeout=1)])}
        result=ask("个股行情更新间隔是多少")
        self.assertIn("92.4%",result)
        self.assertNotIn("大盘指数",result)
        self.assertNotIn("92.4%",ask("个股行情更新间隔是多少",None))
        self.assertIn("90.0%",ask("个股采集成功率"))
        self.assertIn("30 秒",ask("大盘指数多久更新一次"))
        self.assertIn("样本",ask("ETF 成交发布间隔"))
        payload["relay"]["publication_timing"]["periods"]={"opening":[
            dict(group="ths",pairs=24,median=41,p95=62,within60=86.1),
            dict(group="industry",pairs=26,median=88,p95=100,within60=22.1)]}
        payload["relay"]["intraday_quality"]["periods"]={"morning":[
            dict(api="rt_k",route="primary",ok=8,requests=10,invalid=1,timeout=1)]}
        prompt="开盘后半小时同花顺板块的发布间隔"
        self.assertIn("86.1%",ask(prompt))
        self.assertNotIn("22.1%",ask(prompt))
        self.assertIn("上午全市场个股主源正常 8/10",ask("上午个股采集成功率"))
        self.assertIn("格式异常 1",ask("上午个股采集失败几次"))
        self.assertIn("样本",ask("下午个股请求成功率"))
        self.assertNotIn("6,390",ask("本周公告解读进度",None))
        self.assertEqual(events[-1]["sources"],[])
        from research_assistant import console_topics
        self.assertFalse(console_topics("今天有哪些政策快讯值得注意？"))
        self.assertFalse(console_topics("600519有多少篇研报，利好还是利空？"))

    def test_console_summary_uses_verified_usage_and_keeps_figures_out_of_model_history(self):
        packet = parse_request(json.dumps({"question":"请你总结一下这个页面",
                                           "page_context":{"page":"admin"}}).encode())
        history = History(self.root / "conversations.sqlite3")
        events = []
        def model(*args, **kwargs):
            self.fail("The console overview should not use a model or market tool")
        def emit(kind, **values):
            events.append((kind,values))
        def save(answer,sources,now,progress):
            return history.append(1,None,packet["question"],answer,sources,now.isoformat(),progress=progress)
        stats = {"as_of":self.now.isoformat(),"primary":{"cumulative":{"requests":371},"rolling_60s":2},
                 "minimax":{"rolling":{"86400":{"requests":5,"total_tokens":18557}}}}
        chat({**packet,"history":[{"role":"assistant","text":"此前查阅快讯"}]}, "stub", emit, now=self.now,
             model=model, read_console=lambda:stats, save=save)
        answer = events[-1][1]
        self.assertIn("371 次",answer["answer"])
        self.assertIn("18,557 Token",answer["answer"])
        self.assertEqual(answer["sources"][0]["href"],"/admin/")
        thread = answer["conversation"]["id"]
        self.assertIn("371 次",history.view(1,thread)["turns"][0]["answer"])
        self.assertNotIn("371",str(history.context(1,thread)))
        for i in range(3):
            history.append(1,thread,"续问","答复",[],self.now.isoformat())
        self.assertNotIn("371",str(history.batch(1,thread)))
        chat(packet,"stub",emit,now=self.now,model=model)
        self.assertEqual(events[-1][1]["sources"],[])
        self.assertNotIn("371 次",events[-1][1]["answer"])

    def test_news_page_overview_reads_public_news_and_announcements(self):
        def model(packet,key,prompt,validate,budget,*,stage):
            self.assertTrue(packet["page_summary"])
            self.assertEqual([row["skill"] for row in packet["evidence"]],["news","announcements"])
            self.assertEqual(packet["evidence"][1]["titles"][0]["title"],"业绩公告")
            if stage == REVIEW_STAGE:
                return validate({"decision":"accept","note":"","skills":[]})
            self.assertEqual(stage, ANSWER_STAGE)
            return validate({"answer":"当前页面展示快讯与上市公司公告。"})
        self.write(self.store.out,"company-announcements.json",{
            "trade_date":"2026-11-21","announcements":[{"date":"2026-11-21","title":"业绩公告"}]})
        chat({"question":"总结一下当前界面","page_context":{"page":"news"}}, "stub",
             lambda *_args,**_fields:None,now=self.now,model=model,snapshots=lambda _:self.store)

    def test_history_is_private_paginated_and_compressed_without_deleting_originals(self):
        history = History(self.root / "conversations.sqlite3")
        stamp = self.now.isoformat()
        ident = history.append(11, None, "第1轮问题", "第1轮回答", [], stamp)["id"]
        other = history.append(12, None, "另一个账号", "答复", [], stamp)["id"]
        self.assertEqual([row["id"] for row in history.list(12)], [other])
        for read in (history.view, history.context, history.batch):
            with self.assertRaises(UnknownConversation):
                read(12, ident)
        self.assertFalse(history.checkpoint(12, ident, 0, "不能跨账号更新"))
        for n in range(2, 4):
            history.append(11, ident, f"第{n}轮问题", f"第{n}轮回答", [], stamp)
        self.assertEqual(history.batch(11, ident), (0, None))
        history.append(11, ident, "第4轮问题", "第4轮回答", [], stamp)
        through, batch = history.batch(11, ident)
        self.assertEqual(through, 0)
        self.assertEqual([row["question"] for row in batch["turns"]],
                         [f"第{n}轮问题" for n in range(1, 5)])
        output = []
        def fake_model(packet, key, prompt, validate, budget, *, stage):
            self.assertEqual(stage, "research_assistant_summary")
            self.assertEqual(packet["turns"], batch["turns"])
            return validate({"summary":"第一到第四轮摘要"})
        compress(parse_compression(json.dumps(batch).encode()), "stub",
                 lambda kind, **values: output.append((kind, values)), model=fake_model)
        self.assertTrue(history.checkpoint(11, ident, through, output[-1][1]["summary"]))
        self.assertFalse(history.checkpoint(11, ident, through, "较早的请求不能覆盖"))
        self.assertEqual(history.context(11, ident)["conversation_summary"], "第一到第四轮摘要")
        self.assertEqual([m["text"] for m in history.context(11, ident)["history"]],
                         ["第3轮问题", "第3轮回答", "第4轮问题", "第4轮回答"])
        resolved=history.context(11,ident,for_lookup=True)
        self.assertEqual(resolved["lookup_prefix"],["第1轮问题","第2轮问题"])
        self.assertEqual(resolved["history"],history.context(11,ident)["history"])
        with self.assertRaises(UnknownConversation):
            history.context(12,ident,for_lookup=True)
        for n in range(5, 29):
            history.append(11, ident, f"第{n}轮问题", f"第{n}轮回答", [], stamp)
        through, next_batch = history.batch(11, ident)
        self.assertEqual(through, 4)
        self.assertEqual(next_batch["previous_summary"], "第一到第四轮摘要")
        self.assertEqual([item["question"] for item in next_batch["turns"]],
                         [f"第{n}轮问题" for n in range(5, 9)])
        latest = history.view(11, ident)
        older = history.view(11, ident, latest["before"])
        self.assertEqual(latest["count"], 28)
        self.assertEqual([row["seq"] for row in older["turns"] + latest["turns"]], list(range(1, 29)))
        self.assertEqual(older["turns"][0]["answer"], "第1轮回答")


if __name__ == "__main__":
    unittest.main()
