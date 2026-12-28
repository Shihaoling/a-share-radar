"""Attribution, delivery and digest integrity for long-form news on the primary feed."""
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

if sys.platform == "win32":
    raise unittest.SkipTest("Tencent workers require POSIX file locking")

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"), *sys.path]):
    import cloud_news as news
    import news_context as ctx
    import major_news as major
    from model_progress import model_progress
    from pipeline.stock_api import _Failure

NOW = datetime.fromisoformat("2026-12-28T10:59:22+08:00")
DAY = NOW.date().isoformat()


def feature(title="人民银行发布货币政策执行报告", when=NOW, text="央行公布货币政策报告，宣布进一步支持企业融资。", source="中证网"):
    return {"pub_time": when.strftime("%F %T"), "src": source, "title": title, "content": text}


class MajorNews(unittest.TestCase):
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        root = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        scope.enter_context(patch.multiple(news, STATE=root, OUTPUT=root/"out"))
        scope.enter_context(patch.object(news, "shanghai_now", return_value=NOW))
        scope.enter_context(patch.object(ctx, "shanghai_now", return_value=NOW))
        scope.enter_context(patch.object(ctx, "intake_limit", return_value=4))
        self.db = news.db_open()
        self.addCleanup(self.db.close)
        self.flag = root/"news"/"analyze.trigger"

    def collect(self, rows, now=NOW):
        provider = Mock(return_value=rows)
        result = ctx.collect(self.db, now, provider, "fixtureKey", features=True)
        provider.assert_called_once()
        api, params = provider.call_args.args
        self.assertEqual(api, "major_news")
        self.assertNotIn("src", params)
        self.assertEqual(params["end_date"], now.strftime("%F %T"))
        return result

    def projected(self):
        news.project(self.db, NOW)
        return json.loads((news.OUTPUT/"news.json").read_text())

    def test_clean_body_replay_and_provenance(self):
        html = ('<div>央行公布<strong>货币政策</strong>报告。<script>不可见</script>'
                '<style>不可见</style><iframe>不可见</iframe><p>支持制造业&amp;科技创新。'
                '<a href="https://example.invalid">阅读</a><img src="https://example.invalid"></p></div>')
        entry = feature(title="<b>人民银行</b>发布新规", text=html, source="财联社")
        with self.db:
            news.set_checkpoint(self.db, "coverage_end", "unchanged")
        original = ctx.next_channel(self.db, NOW)
        result = self.collect([entry, {**entry, "src": "新浪财经"}])
        self.assertEqual(result["added"], 1)
        self.assertTrue(self.flag.exists())
        self.assertEqual(ctx.next_channel(self.db, NOW), original)
        self.assertEqual(news.checkpoint(self.db, "coverage_end"), "unchanged")
        self.assertFalse(news.checkpoint(self.db, "poll_receipt:cls"))
        self.assertIn('"added":1', news.checkpoint(self.db, "poll_receipt:major_news"))
        poll, = model_progress(news.STATE, DAY)["news_polls"]
        self.assertEqual((poll["source"],poll["valid"],poll["added"]), ("要闻",2,1))
        row, = self.projected()["articles"]
        self.assertEqual(row["source_id"], major.SOURCE)
        self.assertEqual(row["source"], "财联社")
        self.assertEqual(row["credibility"], "media")
        self.assertEqual(row["published_at"], NOW.isoformat())
        self.assertRegex(row["id"], r"^channel-news-[0-9a-f]{24}$")
        self.assertEqual(row["title"], "人民银行发布新规")
        self.assertNotIn("full_text", row)
        body = json.loads((news.OUTPUT/"articles"/Path(row["article_text_url"]).name).read_text())
        self.assertEqual(body["full_text"], "央行公布货币政策报告。 支持制造业&科技创新。阅读")
        self.flag.unlink()
        self.assertEqual(self.collect([entry])["added"], 0)
        self.assertFalse(self.flag.exists())
        self.assertEqual(self.db.execute("select count(*) from news_delivery where admitted is not null").fetchone()[0], 1)

    def test_wire_burst_cannot_starve_features_or_let_replays_exceed_the_limit(self):
        bucket=NOW.replace(minute=50,second=0).isoformat()
        with self.db:
            news.set_checkpoint(self.db, "context_spent", bucket+"|4")
        rows = [feature(title=f"央行第{i}期报告发布", text=f"央行公布第{i}期货币政策报告，宣布支持科技企业融资。")
                for i in range(1,6)]
        result=self.collect(rows)
        self.assertEqual((result["added"],result["intake_limit"]), (2,2))
        self.assertEqual(self.collect(rows)["added"], 0)
        self.assertEqual(news.checkpoint(self.db,"context_spent"),bucket+"|4")
        self.assertEqual(news.checkpoint(self.db,"major_spent"),bucket+"|2")

    def test_research_notes_cannot_outweigh_current_policy_or_release_by_quoting_prior_data(self):
        commentary = feature("甲乙期货：钢材周报", text="美国GDP录得3%，美联储利率决议已有定论。欧洲央行也已宣布利率不变。")
        sector = feature("本周黑色系日报", text="美联储再次更新通胀预测，原油价格冲高。结合市场情况我们对钢铁市场有新的判断。")
        current = feature("国家统计局发布PMI", when=NOW-timedelta(minutes=22),
                          text="国家统计局公布当月制造业PMI，前值为50%。")
        a = self.collect([commentary, sector, current, feature(when=NOW-timedelta(minutes=32))])
        self.assertEqual(a["added"], 2)
        self.assertEqual({r["title"] for r in self.projected()["articles"]}, {current["title"], feature()["title"]})
        pairs,_=ctx.candidates(major.CHANNEL, [commentary, sector], NOW-timedelta(hours=1), NOW, "")
        self.assertEqual(len(pairs),2)
        for score,item in pairs:
            self.assertEqual((score,item["category"]),(3,"机构观点"))
            self.assertFalse(news.urgent(item))
        self.assertFalse(ctx.market_note("上期所发布原油期货合约交易规则"))
        self.assertFalse(ctx.market_note("甲乙期货：更正此前关于降息的表述"))

    def test_unsuitable_rows_never_trigger_a_summary(self):
        result = self.collect([feature(when=NOW+timedelta(seconds=1)), feature(when=NOW-timedelta(days=1)),
                               feature(source=""), feature(source="fixtureKey"), feature(source="<b>央行</b>"),
                               feature(text="<script>内容</script>"), feature(text="&lt;img onload=1&gt;"+"文字"*16),
                               feature(title="荐股扫码", text="扫码点击领取股市投资信息。"*3), {},
                               feature("演出消息", text="这是一条完全不同主题的活动时间安排。")])
        self.assertEqual(result["added"], 0)
        self.assertFalse(self.flag.exists())
        self.assertFalse(news.pending_digest_day(self.db, DAY, NOW.isoformat()))

    def test_short_text_and_labelled_excerpt_enter_same_digest_once(self):
        first = feature()
        other = feature("美国联邦储备公布利率决议", text="美联储宣布联邦基金利率暂时不变。"*120+"没有放进节选")
        self.assertEqual(self.collect([first, other])["added"], 2)
        self.assertEqual(news.pending_digest_day(self.db, DAY, NOW.isoformat()), DAY)

        def infer(request, *_, validator, **kw):
            header, *items = request["digest_articles"]
            self.assertEqual(len(header["new_ids"]), 2)
            self.assertEqual({r["basis"] for r in items}, {"要闻正文节选", "来源全文"})
            self.assertTrue(all(r["kind"] == "要闻" and r["source"] == "中证网" for r in items))
            self.assertNotIn("没有放进节选", request["full_text"])
            return validator({"summary":"央行发布报告，美联储公布利率决议。","positives":[],"risks":[],
                              "watch":[{"text":"利率维持不变","article_ids":header["new_ids"]}]})

        with patch.object(news, "infer_article", side_effect=infer) as model:
            news.update_digest(self.db, "", DAY)
            news.update_digest(self.db, "", DAY)
            model.assert_called_once()
        data = self.projected()
        current = data["news_digest"]
        self.assertEqual((current["article_count"], current["major_news_count"]), (2,2))
        self.assertEqual((current["fulltext_analysis_count"], current["fulltext_source_count"]), (0,1))
        self.assertTrue(all(r["in_digest"] for r in data["articles"]))
        self.assertTrue(all(r["cited_in_digest"] for r in data["articles"]))
        self.db.execute("UPDATE digests SET payload=json_set(payload,'$.watch',json('[]')) WHERE day=?", (DAY,))
        reread = self.projected()["articles"]
        self.assertTrue(all(r["in_digest"] and "cited_in_digest" not in r for r in reread))
        self.assertEqual(set(current["watch"][0]["article_ids"]), {r["id"] for r in data["articles"]})
        self.assertFalse(news.pending_digest_day(self.db, DAY, NOW.isoformat()))

    def test_no_new_material_keeps_the_previous_verified_digest_and_time(self):
        release = NOW.replace(hour=0, minute=9)
        before = release - timedelta(minutes=16)
        self.collect([feature(when=before)], release)
        fresh, = news.digest_context(self.db, DAY)
        old = {"date":"2026-12-27", "summary":"人民银行发布货币政策执行报告。",
               "generated_at":"2026-12-27T23:58:46+08:00", "article_ids":[fresh["id"]]}
        with self.db:
            self.db.execute("UPDATE articles SET analyzed=1")
            self.db.execute("INSERT INTO digest_members VALUES (?,?)", (old["date"],fresh["id"]))
            self.db.execute("INSERT INTO digests VALUES (?,?)", (old["date"],json.dumps(old)))
            self.db.execute("INSERT INTO digests VALUES (?,?)", (DAY,json.dumps({"date":DAY,
                "summary":"本期new_ids为空，本次没有可供核实的信息。","window_start":news.digest_window(DAY)[0]})))
        self.assertFalse(news.pending_digest_day(self.db, DAY, NOW.isoformat()))
        with patch.object(news, "infer_article") as model:
            news.update_digest(self.db, "", DAY)
            model.assert_not_called()
        feed = self.projected()
        self.assertNotIn("summary", feed["news_digest"])
        self.assertEqual(feed["previous_digest"]["generated_at"], old["generated_at"])
        self.assertNotIn("new_ids", json.dumps(feed))
        self.collect([feature(text="央行本次决定下调利率，明日起执行新的标准。")])
        self.assertEqual(news.pending_digest_day(self.db, DAY, NOW.isoformat()), DAY)

    def test_diagnostic_keys_touching_chinese_text_cannot_be_published(self):
        for keyword in ("new_ids", "allow_news", "allow_policies", "background", "article_ids", "policy_refs"):
            self.assertFalse(news.readable_digest({"summary":"本期"+keyword+"为空，仅提供背景。"}))
            self.assertFalse(news.readable_digest({"summary":"政策动态","watch":[{"text":"查询"+keyword+"数据"}]}))
        self.assertTrue(news.readable_digest({"summary":"本期有新的就业数据发布。"}))

    def test_only_primary_batch_is_bounded_and_the_transfer_outlives_its_slot(self):
        self.assertLessEqual(major.LIMIT, 100)
        with patch.object(major, "_IdleClient") as client:
            major.primary("major_news", {"limit":major.LIMIT})
        options=client.call_args.args[1]
        self.assertEqual(options["max_requests"],1)
        self.assertGreaterEqual(options["budget_seconds"], options["timeout_seconds"]+2)
        self.assertGreater(options["timeout_seconds"], 9)

    def test_idle_client_cannot_wait_into_the_next_quote_slot(self):
        reserve = lambda: major._IdleClient.start(major.CHANNEL, {"primary":True})
        with patch.object(major, "gate_delay", return_value=(0,0)) as gate, \
             patch.object(major, "reserve_request", return_value=(0,0,None,42)) as start, \
             patch.object(major.time, "time", return_value=NOW.timestamp()+.52) as clock:
            self.assertEqual(reserve(), 42)
            start.assert_called_once()
            for gap, cooldown, offset in [(5,0,.49), (0,120,.49), (0,0,1.99), (0,0,2), (0,0,60)]:
                gate.return_value = (cooldown,gap)
                clock.return_value = NOW.timestamp()+offset
                with self.assertRaises(_Failure):
                    reserve()
            self.assertEqual(start.call_count, 1)
        with patch.object(ctx, "shanghai_now", return_value=NOW):
            result=ctx.collect(self.db, NOW, Mock(side_effect=_Failure("relay_busy", deferred=True)), "", features=True)
        self.assertTrue(result["deferred"])
        self.assertFalse(news.checkpoint(self.db, "poll_receipt:major_news"))
