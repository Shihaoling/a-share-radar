from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))

from trend_brief import ModelFailure, market_inputs, retry_delay, validate


class TrendBriefEvidenceTests(unittest.TestCase):
    def test_no_second_half_hour_pause_after_short_shared_limit(self):
        self.assertEqual(retry_delay(ModelFailure("shared_model_cooldown", 18)), 60)
        self.assertEqual(retry_delay(ModelFailure("http_429_plan_or_quota", 300)), 300)
        self.assertEqual(retry_delay(ModelFailure("http_429", 5400, origin="provider")), 5400)
        self.assertEqual(retry_delay(ModelFailure("invalid_json", 86400)), 3600)

    def test_post_close_publication_remains_background(self):
        board = {"id": "s", "name": "板块名称", "group": "sw", "leaders": [], "as_of": "2026-11-19",
                 "windows": {"10": {"state": 2, "score": 2.0, "start_date": "2026-11-05", "return_pct": 5.0}}}
        evidence = {"early": {"available_at": "2026-11-19T14:59:00+08:00"},
                    "late": {"available_at": "2026-11-19T15:01:00+08:00"},
                    "before": {"available_at": "2026-11-05T12:00:00+08:00"}}
        _, candidates = market_inputs({"expected_date": "2026-11-19", "market": [], "boards": [board], "stocks": {}}, evidence)
        self.assertEqual(candidates["s"]["eligible_refs"], ["early"])

    def test_unsupported_figures_and_case_citations_do_not_publish_as_facts(self):
        receipts = {"S1": {"topic": "economy", "kind": "official", "title": "经济统计",
                           "available_at": "2026-11-16T10:00:00+08:00", "evidence": "工业增加值同比增长4.8%。"},
                    "S2": {"topic": "global", "kind": "official", "lead": True, "title": "官方通报",
                           "available_at": "2026-11-19T18:00:00+08:00", "evidence": "会晤通报在收盘后发布。"}}
        candidate = {"id": "s", "name": "银行", "state": 2, "eligible_refs": ["S1"]}
        response = {"sections": {"market": {"text": "市场状态来自实际行情。", "refs": ["M"]},
                                 "economy": {"text": "工业增加值同比增长7.8%。", "refs": ["S1"]}},
                    "cases": [{"id": "s", "relation": "possible", "text": "用收盘后事件解释当日走势。", "refs": ["S2"]}]}
        actual = validate(response, receipts, {"s": candidate})
        self.assertEqual(actual["sections"]["economy"]["text"], "工业增加值同比增长4.8%。")
        self.assertEqual(actual["sections"]["global"]["refs"], ["S2"])
        self.assertEqual(actual["cases"][0]["relation"], "insufficient")
        self.assertEqual(actual["cases"][0]["refs"], [])
        response["cases"][0].update(text="单一事件直接引发大涨。", refs=[])
        case = validate(response, receipts, {"s": candidate})["cases"][0]
        self.assertNotIn("直接引发", case["text"])
        self.assertEqual(case["relation"], "insufficient")

class TrendPublicationTests(unittest.TestCase):
    def test_weekend_schedule_shows_the_publication_not_just_the_process(self):
        import json
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from schedule_status import trend_delivery, BEIJING
        now=datetime(2026,12,27,14,10,tzinfo=BEIJING)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            q=root/"quote-output"
            q.mkdir()
            n=root/"news"
            n.mkdir()
            def status():
                return trend_delivery(root,now)
            self.assertEqual(status(),{"expected":"2026-12-25","published":None,"reason":"waiting"})
            previous=q/"trend-brief.json"
            previous.write_text(json.dumps(dict(trade_date="2026-12-15",status="ready")))
            def record(day,reason):
                (n/"trend-brief-attempt.json").write_text(json.dumps(dict(trade_date=day,reason=reason)))
            record("2026-12-15","quota")
            self.assertEqual(status()["reason"],"waiting")
            record("2026-12-25","private diagnostic")
            self.assertEqual(status()["reason"],"waiting")
            record("2026-12-25","quota")
            self.assertEqual(status(),{"expected":"2026-12-25","published":"2026-12-15","reason":"quota"})
            previous.write_text(json.dumps(dict(trade_date="2026-12-25",status="pending")))
            self.assertIsNone(status()["published"])
            previous.write_text(json.dumps(dict(trade_date="2026-12-25",status="ready")))
            self.assertEqual(status()["reason"],"ready")
            previous.write_text('invalid json')
            self.assertIsNone(status()["published"])

    def test_no_reanalysis_when_the_closed_session_is_already_published(self):
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import trend_brief as worker
        now=datetime(2026,12,27,10,12,tzinfo=worker.SHANGHAI)
        with TemporaryDirectory() as tmp, patch.object(worker,"STATE",Path(tmp)), \
             patch.object(worker,"shanghai_now",return_value=now), patch.object(worker,"infer_article") as model:
            path=Path(tmp)/"quote-output/trend-brief.json"
            worker.publish(path,{"trade_date":"2026-12-25","status":"ready","method":worker.VERSION})
            before=path.read_bytes()
            with patch.object(worker,"official_receipts",side_effect=AssertionError):
                worker.main()
            self.assertEqual(path.read_bytes(),before)
            model.assert_not_called()

    def test_confirmed_channel_still_excludes_rumour_unconfirmed_and_late_items(self):
        import json, sqlite3
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from contextlib import closing
        from trend_brief import archive_receipts, SHANGHAI
        cutoff=datetime(2026,12,25,15,tzinfo=SHANGHAI)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"news").mkdir()
            with closing(sqlite3.connect(root/"news/news.sqlite3")) as db:
                db.execute("CREATE TABLE articles (id TEXT, payload TEXT, day TEXT, published TEXT)")
                for i,change in enumerate(({},{"credibility":"rumor"},{"verification":"unverified_rumor"},
                    {"source_id":"stock_api:other"},{"provider":"other"},{"llm_analysis":{"fact_status":"uncertain"}},
                    {"published_at":"2026-12-25T15:00:01+08:00"},{"title":"网传央行将调整政策"},
                    {"llm_analysis":{"fact_status":"opinion"}},{"verification":"refuted"})):
                    row=dict(provider="stock_api",source_id="stock_api:cls",title="国家统计局公布统计数据"+str(i),
                          credibility="unverified",source="财联社",published_at="2026-12-25T13:14:00+08:00")
                    row.update(change)
                    db.execute("INSERT INTO articles VALUES (?,?,?,?)",
                               (str(i),json.dumps(row),"2026-12-25",row["published_at"]))
                db.commit()
            rows=archive_receipts(root,cutoff,"2026-12-24")
            self.assertEqual([r["title"] for r in rows],["国家统计局公布统计数据0"])

    def test_release_value_is_not_forecast_and_date_only_notice_is_conservative(self):
        from datetime import datetime
        from tempfile import TemporaryDirectory
        from trend_brief import publication_receipts, publish, SHANGHAI
        cutoff=datetime(2026,12,25,15,tzinfo=SHANGHAI)
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            event=dict(indicator="cn_cpi",period="11 月",at="2026-12-24T09:30:00+08:00",
                       release_data=dict(source_url="https://www.stats.gov.cn/x",
                         metrics=[dict(label="同比",unit="%",value=1.2),dict(label="预期",unit="%",value=8.9)]))
            publish(out/"economic-calendar.json",dict(source="official_economic_calendar",
                    indicators=dict(cn_cpi=dict(name="居民消费价格")),
                    events=[event,dict(event,at="2026-12-25T15:01:00+08:00"),dict(event,release_data=None),
                            dict(event,release_data={**event["release_data"],"source_url":"https://www.stats.gov.cn.invalid/x"})]))
            notice=dict(code="600000.SH",name="某某公司",date="2026-12-25",published_at="2026-12-25T00:00:00+08:00",
                        title="董事会决议",url="https://static.cninfo.com.cn/test.pdf")
            publish(out/"company-announcements-week.json",dict(source="tencent_announcements_week",announcements=[
                notice,dict(notice,published_at="2026-12-24T00:00:00+08:00",date="2026-12-24")]))
            refs=publication_receipts(out,cutoff,"2026-12-20",[dict(id="600000.SH",name="某某公司",group="stock")])
            self.assertEqual([r["kind"] for r in refs],["official","notice"])
            self.assertIn("1.2%",refs[0]["evidence"])
            self.assertNotIn("8.9",refs[0]["evidence"])
            self.assertEqual(refs[1]["available_at"],"2026-12-25T00:00:00+08:00")
            self.assertEqual(refs[1]["published_at"],"2026-12-24")


class TrendPreviewTests(unittest.TestCase):
    def test_first_tab_and_only_linked_stocks_share_the_full_snapshot(self):
        import json
        import tempfile
        from trend_observations import publish_overview_trends
        small = {"group": "sw", "leaders": [{"id": "A", "rank_value": 45}], "as_of": "2026-12-25"}
        packet = {"schema_version": 1, "source": "trend_observations", "method": "closing_trend_v1",
                  "generated_at": "2026-12-25T18:00:00+08:00", "expected_date": "2026-12-25",
                  "market": [{"name": "上证指数"}], "boards": [{"group": "ths"}, small, {"group": "exchange"}],
                  "stocks": {"A": {"windows": {}}, "B": {}}}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            publish_overview_trends(out, packet)
            path = out / "overview-trends.json"
            result = json.loads(path.read_bytes())
            self.assertEqual(result["groups"], ["sw", "exchange", "ths"])
            self.assertEqual(result["boards"], [small])
            self.assertEqual(result["stocks"], {"A": packet["stocks"]["A"]})
            self.assertEqual(result["expected_date"], packet["expected_date"])
            stamp = path.stat().st_mtime_ns
            publish_overview_trends(out, packet)
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            # A leader mismatch must not yield an inconsistent preview.
            packet["stocks"].pop("A")
            publish_overview_trends(out, packet)
            result = json.loads(path.read_bytes())
            self.assertNotIn("subset", result)
            self.assertEqual(result["market"], packet["market"])

class TrendSourceReaderTests(unittest.TestCase):
    def test_adds_only_verified_public_bodies_without_regenerating_the_brief(self):
        import hashlib
        import json
        import sqlite3
        import tempfile
        from contextlib import closing
        from datetime import datetime
        from unittest.mock import patch
        import trend_brief as worker

        now = datetime(2026, 12, 27, 10, 12, tzinfo=worker.SHANGHAI)
        with tempfile.TemporaryDirectory() as tmp, patch.object(worker, "STATE", Path(tmp)), \
                patch.object(worker, "shanghai_now", return_value=now), patch.object(worker, "infer_article") as model:
            root = Path(tmp)
            (root / "news").mkdir()
            path = root / "quote-output/trend-brief.json"
            refs = {}
            published = "2026-12-25T12:05:00+08:00"
            with closing(sqlite3.connect(root / "news/news.sqlite3")) as db:
                db.execute("CREATE TABLE articles (id TEXT PRIMARY KEY, payload TEXT, day TEXT, published TEXT)")
                for idx, label in enumerate(("valid", "missing", "wrong_id", "revised", "ambiguous", "ambiguous", "source", "rumor")):
                    title = "公开快讯 " + label
                    refs[label] = dict(title=title, source="财联社", published_at=published, kind="reported")
                    ident = f"stock-api-news-{idx:024x}"
                    row = dict(id=ident, title=title, source="财联社" if label != "source" else "其他",
                               published_at=published, full_text="原文内容", credibility="rumor" if label == "rumor" else "reliable")
                    db.execute("INSERT INTO articles VALUES (?,?,?,?)",
                               (ident, json.dumps(row), "2026-12-25", published))
                    if label != "missing":
                        filename = hashlib.sha256(ident.encode()).hexdigest() + ".json"
                        worker.publish(root / "news-output/articles" / filename, {
                            "id": "other" if label == "wrong_id" else ident, "status": "complete",
                            "full_text": "另一条正文" if label == "revised" else "原文内容"})
                db.commit()
            worker.publish(path, {"trade_date": "2026-12-25", "status": "ready", "method": worker.VERSION,
                                  "generated_at": published, "references": refs})
            worker.main()
            ready = worker.read(path)
            self.assertEqual(ready["generated_at"], published)
            self.assertEqual([key for key, r in ready["references"].items() if r.get("article_text_url")], ["valid"])
            verified = ready["references"]["valid"]
            self.assertEqual(verified["article_text_characters"], 4)
            self.assertRegex(verified["article_text_url"], r"^\./data/cloud-articles/[a-f0-9]{64}\.json$")
            self.assertNotIn("原文内容", path.read_text())
            stamp = path.stat().st_mtime_ns
            worker.main()
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            model.assert_not_called()
