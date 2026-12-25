"""One metered request, one decision per source item, and no cross-article evidence."""
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cloud_news as news
import news_batch as batch

NOW = datetime.fromisoformat("2026-12-13T16:00:00+08:00")


def source(i,day=NOW):
    return {"id":f"a{i}","title":f"第{i}家公司的新闻","provider":"stock_api","source_id":"stock_api:cls",
            "source":"财联社快讯","published_at":(day-timedelta(minutes=i)).isoformat(),
            "full_text":f"原文{1000+i}万元。已发布的材料没有披露对行业的具体影响，不作推断。"}


def result(i):
    return {"id":f"N{i}","summary":f"材料披露{1000+i}万元。","tone":"neutral",
            "fact_status":"reported_fact","market":None,"sectors":[],"evidence":[f"N{i}E0001"]}


class TestBatch(unittest.TestCase):
    def setUp(self):
        tools=ExitStack()
        self.addCleanup(tools.close)
        root=Path(tools.enter_context(tempfile.TemporaryDirectory()))
        tools.enter_context(patch.multiple(news, STATE=root, OUTPUT=root/"output"))
        tools.enter_context(patch.object(news,"secret",return_value="unused"))
        tools.enter_context(patch.object(news,"shanghai_now",return_value=NOW))
        self.db=news.db_open()
        self.addCleanup(self.db.close)
        for i in range(1,6):
            news.save_article(self.db,source(i))
        news.save_article(self.db,source(7,NOW-timedelta(days=1)))
        self.db.commit()
        self.start = self.db.execute("SELECT id,day,payload FROM articles WHERE id='a1'").fetchone()
        self.items = batch.choose(self.db, self.start, NOW.isoformat(), 8)

    def test_bounded_full_text_isolation_and_correct_identity(self):
        self.assertEqual([r[0] for r in self.items],["a1","a2","a3","a4"])
        self.assertFalse(batch.eligible({**source(5),"full_text":"正"*1001}))
        self.assertFalse(batch.choose(self.db,self.start,NOW.isoformat(),1))
        payload, check=batch.request(self.items)
        self.assertEqual("".join(s["text"] for s in payload["digest_articles"][1]["segments"]),
                         source(2)["full_text"])
        a=result(1)
        a["sectors"]=[dict(code="801780.SI",direction="mixed",confidence=.5,reason="有待核实",
                           horizon="uncertain",evidence=["N1E0001"])]
        b={**result(2),"evidence":["N1E0001"]}
        c={**result(3),"summary":"原文1001万元。"}
        d={**result(4),"market":dict(direction="positive",evidence=["N3E0001"],confidence=.5,reason="错配")}
        accepted=check({"items":[d,b,c,a]})["accepted"]
        self.assertEqual(list(accepted),["a1"])
        self.assertEqual(check({"articles":[a]})["accepted"],accepted)
        with self.assertRaises(ValueError):
            check({"articles":[a],"items":[a]})
        self.assertEqual(accepted["a1"]["sector_impacts"][0]["evidence"],[source(1)["full_text"]])
        self.assertEqual(accepted["a1"]["sector_impacts"][0]["sector_name"],"银行")
        with self.assertRaises(ValueError):
            check({"items":[a,a]})
        with self.assertRaises(ValueError):
            check({"items":[a,result(8)]})

    def test_grouped_figures_do_not_merge_numerical_clauses_or_foreign_citations(self):
        self.assertEqual(batch.numerals("规模１，１２３和 5,432.10% 与1,235,100。"),
                         {1,123,batch.Decimal("5432.10"),1235100})
        self.assertEqual(batch.numerals("21,43"),{21,43})
        _,check=batch.request(self.items)
        a={**result(1),"summary":"材料披露1,001万元。【N1E0001】"}
        b={**result(2),"summary":"披露1002万元。[N3E0001]"}
        c={**result(3),"summary":"披露1003万元。N3E0001"}
        d={**result(4),"summary":"披露99999万元。"}
        accepted=check({"articles":[a,b,c,d]})["accepted"]
        self.assertEqual(list(accepted),["a1"])
        self.assertEqual(accepted["a1"]["summary"],"材料披露1,001万元。")

    def test_half_valid_batch_one_usage_and_separate_recovery(self):
        def reply(article,config,key,*,validator,stage,**kw):
            self.assertEqual(stage,"news_batch")
            self.assertFalse(config["backfill"])
            return {**validator({"items":[result(3),result(1)]}),"usage":{"total_tokens":1600}}
        with patch.object(news,"infer_article",side_effect=reply) as call, patch.object(news,"update_digest"):
            news.analyze(self.db,NOW,4)
            self.assertEqual(call.call_count,1)
        self.assertEqual(self.db.execute("select kind,total_tokens from model_usage").fetchall(),
                         [("article_batch",1600)])
        self.assertEqual(set(r[0] for r in self.db.execute("select id from articles where analyzed=1")),{"a1","a3"})
        self.assertEqual(set(r[0] for r in self.db.execute("select id from news_singles")),{"a2","a4"})
        row=self.db.execute("select id,day,payload from articles where id='a2'").fetchone()
        self.assertFalse(batch.choose(self.db,row,(NOW+timedelta(minutes=5)).isoformat(),4))
        packet=json.loads((news.OUTPUT/"news.json").read_bytes())
        self.assertNotIn("total_tokens",str(packet))
        self.assertNotIn("summary_evidence",str(packet))
        self.assertEqual(sum(r["llm_status"]=="ready" for r in packet['articles']),2)

    def test_quoted_short_body_has_exact_evidence_and_no_numeric_rewrite(self):
        payload,check=batch.request(self.items)
        rows=[dict(result(i),summary="@原文") for i in (1,2)]
        rows[1]["evidence"]=["N1E0001"]
        accepted=check({"articles":rows})["accepted"]
        self.assertEqual(set(accepted),{"a1"})
        self.assertEqual(accepted["a1"]["summary"],source(1)["full_text"])
        with self.assertRaises(ValueError):
            batch.validate_one(rows[0],{"full_text":"一"*101},{"N1E0001":"一"*101})

    def test_batch_pause_survives_runs_without_punishing_good_results(self):
        record=lambda t,ok: news.batch_outcome(self.db,"live_batch",NOW+timedelta(minutes=t),ok)
        record(-100,False)
        record(-30,False)
        record(-26,True)
        record(-8,False)
        self.assertFalse(news.checkpoint(self.db,"live_batch_resume"))
        record(-1,False)
        self.assertEqual(news.checkpoint(self.db,"live_batch_resume"),(NOW+timedelta(minutes=59)).isoformat())
        self.assertFalse(news.checkpoint(self.db,"archive_batch_resume"))
        with patch.object(news,"infer_article",side_effect=news.ModelFailure(news.DEFERRED,20)) as model, \
             patch.object(news,"update_digest"):
            news.analyze(self.db,NOW,4)
        self.assertNotIn("digest_articles",model.call_args.args[0])

    def test_failed_budget_has_no_article_side_effect(self):
        with patch.object(news,"infer_article",side_effect=news.ModelFailure(news.DEFERRED,80)):
            news.analyze(self.db,NOW,4)
        self.assertGreater(news.checkpoint(self.db,"story_budget_pause"),NOW.isoformat())
        self.assertFalse(self.db.execute("SELECT 1 FROM news_singles").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM articles WHERE retry_after!='' OR analyzed!=0").fetchone())
        self.assertFalse(self.db.execute("SELECT 1 FROM model_usage").fetchone())

    def test_non_json_batch_is_never_retried_as_a_group(self):
        with patch.object(news,"infer_article",side_effect=news.ModelFailure("invalid_analysis",86400)), \
             patch.object(news,"update_digest"):
            news.analyze(self.db,NOW,4)
        self.assertEqual(self.db.execute("select count(*) from news_singles").fetchone()[0],4)
        self.assertFalse(self.db.execute("select 1 from model_usage").fetchone())
        self.assertFalse(news.checkpoint(self.db,"model_pause"))

    def test_group_cannot_invent_a_scale_or_rewrite_an_excerpt(self):
        _,validate=batch.request(self.items)
        result_rows=[dict(result(1),summary="公司披露规模为1001亿元。"),result(2)]
        self.assertEqual(list(validate({"articles":result_rows})["accepted"]),["a2"])
        news_body="交易所今日披露该公司拟发行人民币3.6亿元债券，仍须股东大会审议。"+"附录和初步计划等信息尚未核实。"*12
        item={**source(3),"full_text":news_body}
        spans={"N3E0001":news_body}
        record=dict(result(3),summary="@首句")
        saved=batch.validate_one(record,item,spans)
        self.assertEqual(saved["summary"],news_body.split("。")[0]+"。")
        for text in ("@标题","@首句有改动","@原文","公司拟发行3.6万美元债券。","公司拟发行-3.6亿元债券。"):
            with self.assertRaises(ValueError):
                batch.validate_one(dict(record,summary=text),item,spans)
        self.assertIsNone(batch.excerpt("文字"*120+"。")[0])

    def test_live_group_is_only_for_three_or_more_and_keeps_single_retries(self):
        state=dict(fresh=True,interval=dict(start=NOW.timestamp()-9600,end=NOW.timestamp()+8400,remaining=36))
        news.retry_singles(self.db,[self.start],NOW.isoformat())
        self.db.commit()
        def reply(article,config,key,*,validator,stage,**kw):
            self.assertEqual(stage,"news_batch")
            self.assertEqual(config["max_completion_tokens"],6144)
            self.assertEqual(len(article["digest_articles"]),4)
            self.assertNotIn(source(1)["title"],str(article))
            return validator({"articles":[dict(result(i),summary="@原文") for i in range(1,5)]})
        with patch.object(news,"read_plan",return_value=state), patch.object(news,"pending_digest_day",return_value=None),              patch.object(news,"infer_article",side_effect=reply) as model:
            news.analyze(self.db,NOW,8)
            self.assertEqual(model.call_count,1)
            self.assertFalse(batch.waiting_group(self.db,NOW.date().isoformat(),NOW.isoformat(),8))
            self.assertEqual(self.db.execute("select count(*) from articles where analyzed=1").fetchone()[0],4)
            self.assertFalse(news.analysis_work_due(self.db,NOW))
            self.assertEqual(self.db.execute("select id from news_singles").fetchone()[0],"a1")
        self.assertFalse(batch.waiting_group(self.db,NOW.date().isoformat(),NOW.isoformat(),2))

    def test_priority_digest_and_small_queue_without_hot_loop(self):
        state=dict(fresh=True,interval=dict(start=NOW.timestamp()-9600,end=NOW.timestamp()+8400,remaining=36))
        with patch.object(news,"read_plan",return_value=state),patch.object(news,"infer_article") as model,              patch.object(news,"update_digest") as digest,patch.object(news,"pending_digest_day",return_value=NOW.date().isoformat()):
            news.analyze(self.db,NOW,8)
            model.assert_not_called()
            digest.assert_called_once()
        with patch.object(news,"read_plan",return_value=state),patch.object(news,"infer_article") as model,              patch.object(news,"pending_digest_day",return_value=None):
            news.analyze(self.db,NOW,2)
            model.assert_not_called()
            self.assertFalse(news.analysis_work_due(self.db,NOW))

    def test_source_changed_during_inference(self):
        self.db.execute("update articles set payload=? where id='a1'",(json.dumps(source(51)),))
        self.assertEqual(news.save_analysis(self.db,self.start,{"sector_impacts":[]},NOW.isoformat()),0)
        self.assertEqual(self.db.execute("SELECT analyzed FROM articles WHERE id='a1'").fetchone()[0],0)
