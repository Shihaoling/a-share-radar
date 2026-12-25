import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))

import market_reading as reading
from market_insights import ask
from market_signal_disclosures import disclosure_signals


class MarketReadingSignalsTests(unittest.TestCase):
    def test_closing_reading_waits_for_one_last_pair_without_permanent_block(self):
        for clock in ("11:30","15:00"):
            at=datetime.fromisoformat("2026-12-15T"+clock+":20+08:00")
            self.assertTrue(reading.awaiting_close(at,clock))
            self.assertFalse(reading.awaiting_close(at.replace(second=54),clock))
            self.assertFalse(reading.awaiting_close(at.replace(minute=at.minute+1),clock))
            self.assertFalse(reading.awaiting_close(at,"09:31"))
        self.assertFalse(reading.awaiting_close(datetime.fromisoformat("2026-12-15T09:31:00+08:00"),"09:31"))

    def test_formal_close_does_not_reuse_estimates_or_undated_volume(self):
        day="2026-12-15"
        stock=dict(basis="正式收盘",change_pct=-.14,id="sh000001")
        market=dict(date=day,indices=[stock],industries=[
            dict(basis="正式收盘",change_pct=.6),dict(basis="正式收盘",change_pct=-.01),
            dict(basis="申万估算",change_pct=2)])
        for change,expected in [(-14.04,"减少14.04%"),(2.01,"增加2.01%"),(0,"基本持平")]:
            v=dict(id="turnover",date=day,comparison_date="2026-12-14",change_pct=change)
            row=reading.close_facts(market,[v])
            self.assertEqual(row["sector_count"],2)
            self.assertEqual(row["rising_sectors"],1)
            self.assertIn("沪深成交量较2026-12-14"+expected,row["text"])
            self.assertNotIn("沪深成交量",reading.close_facts(market,[dict(v,date="2026-12-14")])["text"])

    def test_market_reading_gets_larger_completion_budget_only_for_its_stage(self):
        with patch("market_insights.infer_article") as infer:
            ask("简评", [], "test", "prompt", None, stage="market_reading")
            self.assertGreater(infer.call_args.args[1]["max_completion_tokens"], 12000)
            ask("板块影响", [], "test", "prompt", None, stage="market_themes")
            self.assertEqual(infer.call_args.args[1]["max_completion_tokens"], 12000)

    def test_company_plans_and_incomparable_holdings_do_not_become_actions(self):
        through = date(2026, 12, 9)
        day = through.isoformat()
        titles = ["关于首次回购股份的公告", "关于股份回购方案的公告", "关于股东减持计划预披露",
                  "关于股东减持计划实施结果的公告", "关于股东尚未减持的公告", "关于回购专项贷款的进展"]
        sessions = {day: {"complete": True, "rows": [
            {"title": title, "date": day, "code": "600000.SH"} for title in titles]}}
        sessions[day]["rows"].append({"title": "关于股份回购进展的公告", "date": day, "code": "600000.SH",
                                      "published_at": day + "T20:00:00+08:00"})
        holding = {"group": "huijin", "shares": 2, "disclosed_on": "2026-10-30",
                   "code": "600000.SH", "holder": "中央汇金投资有限责任公司", "table": "shareholders"}
        periods = {"periods": [
            {"period": "2026-09-30", "rows": [holding]},
            {"period": "2026-06-30", "rows": [{**holding, "shares": 1, "table": "tradable"}]},
        ]}
        policies = {"items": [
            {"date": day, "title": " 资本市场制度修订征求意见", "topic": "资本市场制度",
             "source": "证监会", "stage": "征求意见", "url": "https://www.csrc.gov.cn/item"}
        ]}
        by_id = {item["id"]: item for item in disclosure_signals(sessions, periods, policies, through, through,
                                                                         cutoff=datetime.fromisoformat(day+"T15:00:00+08:00"))}
        self.assertIn("回购1条、减持1条进展或结果公告", by_id["companies"]["text"])
        self.assertIn("报告期末样本披露1家公司", by_id["huijin"]["text"])
        self.assertNotIn("股数增加", by_id["huijin"]["text"])
        self.assertIn("暂无具名持仓", by_id["petrochina"]["text"])
        self.assertIn("征求意见", by_id["policy"]["text"])

    def test_preopen_keeps_close_date_and_recovers_a_summary_without_consuming_slot(self):
        now = datetime.fromisoformat("2026-12-10T08:30:00+08:00")
        day = "2026-12-09"
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            out = folder / "quote-output"
            out.mkdir()
            source = folder / "catalog.json"
            source.write_text(json.dumps({"market": [{"id": "sh000001", "name": "上证指数"}]}))
            (folder / "minimax-key").write_text("test")
            (out / "daily-market.json").write_text(json.dumps({"bars": {"sh000001": {
                day: {"close": 3500, "change_pct": -0.1},
            }}}))
            (out / "market-fundamentals.json").write_text(json.dumps({"history": [
                {"date": day, "trading_volume": 30.0, "sh_volume": 20.0, "sz_volume": 10.0},
            ]}))
            calls = []
            def ask(title, evidence, key, prompt, check, *, stage):
                calls.append(evidence[0])
                if len(calls) == 1:
                    raise reading.ModelFailure("shared_model_cooldown", 60)
                return check({"summary": "主要指数回落，成交以同日口径观察。"})
            path = out / "market-reading.json"
            with patch.multiple(reading, STATE=folder, SOURCE=source), patch.object(reading, "shanghai_now", return_value=now), \
                 patch.object(reading, "eligible_news", return_value=[]), patch.object(reading, "ask", side_effect=ask), \
                 patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(folder)}):
                reading.main()
                unavailable = json.loads(path.read_text())
                self.assertEqual(unavailable["status"], "pending")
                self.assertEqual(unavailable["close_facts"]["date"], day)
                self.assertIn("上证指数-0.10%", unavailable["close_facts"]["text"])
                self.assertNotIn("recent_close", unavailable)
                self.assertNotIn("recent_evidence", unavailable)
                with patch.object(reading, "shanghai_now", return_value=now.replace(minute=32)):
                    reading.main()
                    reading.main()
                ready = json.loads(path.read_text())
            self.assertEqual(len(calls), 2)
            self.assertEqual(ready["trade_date"], "2026-12-10")
            self.assertEqual(ready["recent_close"]["trade_date"], day)
            self.assertEqual(ready["last_slot"], "")
            self.assertIn("turnover", [row["id"] for row in calls[-1]["market_signals"]])
            self.assertEqual(calls[-1]["session"], "post_close")
            proof = ready["recent_evidence"]
            self.assertEqual((proof["trade_date"], proof["as_of"]), (day, ready["recent_close"]["as_of"]))
            self.assertEqual(proof["summary"], ready["recent_close"]["summary"])
            self.assertEqual(proof["indices"][0]["price"], 3500)
            self.assertNotIn("minutes", proof["indices"][0])
            self.assertEqual(ready["close_evidence"]["summary"], ready["close_facts"]["text"])
            self.assertNotIn("summary_evidence", ready)

    def test_late_revision_and_weekend_do_not_rewrite_model_readings(self):
        day = "2026-12-18"
        at = datetime.fromisoformat(day+"T15:05:00+08:00")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "quote-output"
            out.mkdir()
            (root / "minimax-key").write_text("test")
            source = root / "catalog.json"
            source.write_text(json.dumps({"market":[{"id":"sh000001","name":"上证指数"}]}))
            output = out / "market-reading.json"

            def write_quotes(price):
                bars = {"sh000001":{day:{"close":price,"change_pct":(price-3500)/35}}}
                (out/"daily-market.json").write_text(json.dumps({"bars":bars}))
                (out/"market-fundamentals.json").write_text(json.dumps({"history":[
                    {"date":day,"pe_ttm":price/100,"trading_volume":price,"sh_volume":1000,"sz_volume":price-1000}]}))

            def model(title, evidence, key, prompt, check, *, stage):
                return check({"summary":"指数小幅回落，估值读数仅作同期观察。"})

            def run(stamp):
                with patch.object(reading, "shanghai_now", return_value=stamp):
                    reading.main()
                return json.loads(output.read_bytes())

            with patch.multiple(reading, STATE=root, SOURCE=source), patch.object(reading,"eligible_news",return_value=[]), \
                 patch.object(reading, "ask", side_effect=model) as ask_mock, patch.dict(os.environ,{"CREDENTIALS_DIRECTORY":str(root)}):
                write_quotes(3499)
                first = run(at)
                proof = first["summary_evidence"]
                self.assertEqual(proof["indices"][0]["price"], 3499)
                self.assertEqual(next(r for r in proof["signals"] if r["id"]=="valuation")["pe_ttm"], 34.99)
                write_quotes(3502)
                revised = run(at.replace(minute=6))
                self.assertEqual(revised["summary_evidence"], proof)
                self.assertEqual(revised["generated_at"], first["generated_at"])
                self.assertEqual(revised["close_evidence"]["indices"][0]["price"], 3502)
                self.assertEqual(next(r for r in revised["signals"] if r["id"]=="valuation")["pe_ttm"], 35.02)
                for weekend in (19,20):
                    closed = run(at.replace(day=weekend))
                    self.assertEqual(closed["status"], "closed")
                    self.assertEqual(closed["recent_evidence"], proof)
                    self.assertNotIn("summary_evidence", closed)
                    self.assertEqual(closed["recent_close"]["trade_date"], day)
                    self.assertNotIn("summary_evidence", closed["recent_close"])
                self.assertEqual(ask_mock.call_count, 1)
                self.assertIsNone(reading.saved_reading(closed, {**closed["recent_close"],"summary":"修订简评"}))
                self.assertIsNone(reading.saved_reading(closed, {**closed["recent_close"],"as_of":None}))

    def test_only_model_selected_etfs_get_matching_nav_amounts(self):
        day = date(2026,12,18)
        previous = date(2026,12,17)
        def move(code, delta):
            return {"code":code,"name":"示例ETF"+code,"delta_shares":delta,"nav":1.25,
                    "estimated_net_amount":round(delta*1.25,2),"private_field":"hidden"}
        raw = {"as_of":str(day),"previous_date":str(previous),"coverage":{"compared":3},
               "counts":{"increases":2,"decreases":1},
               "increases":[move("510300.SH",40_000_000),move("510500.SH",30_000_000)],
               "decreases":[move("159915.SZ",-16_000_000)]}
        evidence, _ = reading.etf_evidence(raw, previous, day)
        answer = reading.validate({"summary":"指数分化，涨跌家数接近。","etf_focus":["510500.SH","unknown"]}, {}, etf=evidence)
        self.assertEqual(answer["etf_codes"], ["510500.SH","159915.SZ"])
        proof = reading.etf_receipt(evidence, raw, answer["etf_codes"])
        self.assertEqual([r["estimated_net_amount"] for r in proof["funds"]], [37_500_000,-20_000_000])
        self.assertNotIn("hidden", json.dumps(proof))
        self.assertNotIn("cash", json.dumps(proof))
        raw["increases"][1]["estimated_net_amount"] = -1
        raw["decreases"].append(move("159915.SZ",-12_000_000))
        bad = reading.etf_receipt(evidence, raw, answer["etf_codes"])
        self.assertTrue(all("estimated_net_amount" not in row for row in bad["funds"]))
        self.assertTrue(all("nav" not in row for row in bad["funds"]))

    def test_policy_dates_and_indicator_links_are_bound_to_input(self):
        day = "2026-12-18"
        doc = dict(date=day,title="征求意见",stage="征求意见",source="证监会",href="https://www.csrc.gov.cn/a")
        policy = dict(id="policy",title="政策动向",source="证监会",date=day,text="草案",
                      documents=[doc,dict(doc,title="外站",href="https://www.gov.cn.invalid/a")])
        signals = [policy, dict(policy,id="future",date="2026-12-19")]
        event = dict(indicator="cn_cpi",at=day+"T01:30:00+00:00",period="2026年11月",
                     release_data={"source_url":"https://www.stats.gov.cn/b"})
        indicator = dict(id="cn_cpi",name="中国 CPI",at=day+"T09:30:00+08:00",period="2026年11月",text="101")
        calendar = {"events":[event,dict(event,period="2026年10月",release_data={"source_url":"https://www.stats.gov.cn/a"})]}
        model_input = {"market_signals":reading.brief_signals(signals,day),"quote_as_of":None,
                       "released_indicators":[indicator],"news":[{"body":"do-not-publish"}]}
        market = {"date":day,"indices":[],"industries":[]}
        proof = reading.reading_receipt(market,signals,"仅作观察",model_input=model_input,calendar=calendar)
        self.assertEqual(len(proof["signals"]),1)
        self.assertEqual(proof["signals"][0]["documents"],[doc])
        self.assertEqual(proof["released_indicators"][0]["href"],"https://www.stats.gov.cn/b")
        self.assertNotIn("do-not-publish",json.dumps(proof))
        self.assertNotIn("href",model_input["market_signals"][0]["documents"][0])
        self.assertNotIn("href",reading.indicator_receipt(indicator,{"events":[event,event]}))
        self.assertNotIn("href",reading.indicator_receipt(indicator,{"events":[dict(event,at=day+"T01:40:00+00:00")]}))
