"""Exercise the production parser and queue with local, deterministic provider responses."""
from contextlib import ExitStack, closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import announcement_analysis as notices
import disclosure_queue as queue
from pipeline import minimax_news as provider

NOW = datetime.fromisoformat("2026-12-19T04:00:00+08:00")
DAY = NOW.date().isoformat()


def notice(i):
    return dict(id=sha256(f"item{i}".encode()).hexdigest()[:16], date=DAY, code=f"{600000+i}.SH",
                name=f"样本公司{i}", title=f"第{i}次会议的事前通知公告", url=str(i))


def answer(row, evidence=None, direction="neutral"):
    return dict(id=row["id"], evidence=evidence or row["text"].split("。")[0],
                summary="会议审议了相关议案。", stock=dict(direction=direction, reason="仅涉及例行事项"), sector=None)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.path = self.root/"announcements.sqlite3"
        self.out = self.root/"out"
        self.rows = [notice(i) for i in range(6)]
        self.bodies = {str(i):f"公司第{i}次会议 已审议有关议案。测试用材料。" for i in range(24)}
        self.sent = []
        self.prompts = []
        self.respond = lambda rows: [answer(row) for row in rows]
        stack.enter_context(patch.dict(os.environ, {"RADAR_MINIMAX_COOLDOWN_DB":""}))
        stack.enter_context(patch.multiple(notices, STATE=self.root, batch_work=lambda *a:True,
                                           plan_delay=lambda *a:0, paced_batch=lambda **kw:True))
        stack.enter_context(patch.multiple(provider, plan_delay=lambda *a,**kw:0, _fetch_reply=self.reply,
            request_settings=lambda stage,base,*a,**kw:(base,"low"),
            model_start=lambda *a:None, model_finish=lambda *a:None))

    def reply(self, request, stage, config):
        self.assertEqual(stage, notices.STAGE)
        body = json.loads(request.data)
        self.prompts.append(body["messages"][0]["content"])
        payload = json.loads(body["messages"][1]["content"])
        batch = payload["articles"][0]["announcements"]
        self.sent.append(batch)
        result = self.respond(batch)
        content = result if isinstance(result,str) else json.dumps({"items":result}, ensure_ascii=False)
        return json.dumps({"choices":[{"message":{"content":content},"finish_reason":"stop"}],
                           "usage":{"total_tokens":310}}).encode(), {}

    def read(self, url):
        text = self.bodies[url]
        return queue.Excerpt(text,[(1,0)]) if text else ""

    def tick(self, seconds, *, rows=None, reload=None):
        rows = self.rows if rows is None else rows
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(notices.SCHEMA)
            return notices.run(db,{DAY:{"rows":rows}},self.out,"",NOW+timedelta(seconds=seconds),
                               excerpt=self.read,limit=1,reload_sessions=reload)

    def sql(self, query):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(query).fetchall()

    def counts(self):
        return dict(self.sql("SELECT reason,items FROM disclosure_validation_daily"))

    def test_each_input_gets_one_verdict_and_only_exact_evidence_is_published(self):
        def partial(rows):
            self.assertEqual([r["id"] for r in rows],[f"D{i}" for i in range(1,7)])
            text = rows[0]["text"].split("。")[0]
            first = answer(rows[0],"“"+text.replace(" ","")+"”")
            first["id"] = self.rows[0]["id"]
            second = answer(rows[1])
            del second["id"]
            dup = answer(rows[2])
            return [first,second,dup,{**dup,"id":self.rows[2]["id"]},answer(rows[3],text),
                    answer(rows[4],rows[4]["title"],"positive"),answer(rows[5],rows[5]["title"])]
        self.respond = partial
        self.assertEqual(self.tick(0),2)
        self.assertEqual(self.counts(),dict(original=1,missing_id=1,duplicate_id=1,
                                           quote_mismatch=1,title_direction=1,title_citation=1))
        output = json.loads((self.out/(DAY+".json")).read_text())["items"]
        self.assertEqual(set(output),{self.rows[i]["id"] for i in (0,5)})
        original,title = (output[self.rows[i]["id"]] for i in (0,5))
        self.assertEqual((original["evidence"],original["pages"]),(self.bodies["0"].split("。")[0],[1]))
        self.assertEqual(title["basis"],"title")
        self.assertGreater(title["source_chars"],0)
        self.assertNotIn("pages",title)
        self.assertEqual(self.sql("SELECT count(*) FROM document_tasks WHERE pending=1"),[(4,)])
        self.assertEqual(self.sql("SELECT completed,failed,failed_batches,failed_tokens FROM document_daily"),
                         [(2,4,1,310)])

    def test_only_missing_items_retry_individually_without_charging_valid_siblings(self):
        self.respond = lambda rows:[answer(r) for i,r in enumerate(rows) if i not in (1,4)]
        self.assertEqual(self.tick(0),4)
        self.respond = lambda rows:[answer(r) for r in rows]
        self.assertEqual([self.tick(s) for s in (30,1210,1250,1300)],[0,1,1,0])
        self.assertEqual(list(map(len,self.sent)),[6,1,1])
        self.assertCountEqual([r[0]["code"] for r in self.sent[1:]],[self.rows[i]["code"] for i in (1,4)])
        self.assertTrue(all(notices.CORRECTIONS["missing_id"] in prompt for prompt in self.prompts[1:]))
        self.assertEqual(self.sql("SELECT completed,failed,retries,retry_tokens FROM document_daily"),[(6,2,2,620)])
        self.assertEqual(self.sql("SELECT count(*) FROM disclosure_validation"),[(0,)])
        self.assertEqual(self.counts(),dict(original=6,missing_id=2))

    def test_separate_json_rows_keep_only_independently_valid_disclosures(self):
        def partial(rows):
            lines = [json.dumps(answer(row),ensure_ascii=False) for row in rows]
            lines[1]=lines[1].replace('"summary":', '"summary": "未转义的"文字",')
            lines[3]=json.dumps(answer(rows[3],"改写了的引文不能通过"))
            return '{"items":[\n' + ',\n'.join(lines) + '\n]}'
        self.respond=partial
        self.assertEqual(self.tick(0),4)
        self.assertEqual(self.counts(),dict(original=4,invalid_format=1,quote_mismatch=1))
        output=json.loads((self.out/(DAY+".json")).read_bytes())["items"]
        self.assertEqual(set(output),{self.rows[i]["id"] for i in (0,2,4,5)})
        self.assertEqual(self.sql("SELECT count(*) FROM disclosure_split"),[(0,)])
        self.assertEqual(self.sql("SELECT completed,failed,failed_batches,failed_tokens FROM document_daily"),[(4,2,1,310)])
        self.respond=lambda rows:[answer(r) for r in rows]
        self.assertEqual(self.tick(3700),1)
        self.assertEqual(self.tick(7400),1)
        self.assertEqual(list(map(len,self.sent)),[6,1,1])
        self.assertCountEqual([r[0]["code"] for r in self.sent[1:]],[self.rows[i]["code"] for i in (1,3)])

    def test_malformed_rows_never_reassign_or_guess_an_issuer(self):
        labels={"D1":"one","D2":"two"}
        decoder=notices.DisclosureResponse([{},{}],labels,{})
        case='{"items":[\n{"id":"D1","evidence":"same"},\n{"id":"D2","evidence":??}\n]}'
        self.assertEqual(decoder.decode_response(case)["items"],[{"id":"D1","evidence":"same"}])
        for value in (case.replace("D2","D1"),case.replace("D1","D3"),case.replace("D2","two"),
                      case.replace("D1","D2").replace('"D2","evidence":??','"D1","evidence":??'),
                      case[:-2], "文字"+case, case+"{}", case.replace("\n",""),case.replace("??",'1,"id":"D1",?'),
                      case.replace("??","123").replace('"same"','"same","id":"D2"')):
            with self.assertRaises(ValueError):
                decoder.decode_response(value)

    def test_unchanged_failures_wait_for_evidence_and_handoff_to_fresh_work(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[answer(rows[0],"未在本篇公告出现的文字")]
        self.assertEqual([self.tick(s) for s in (0,1210)],[0,0])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE disclosure_turn SET n=3")
        self.rows.append(notice(1))
        self.respond = lambda rows:[answer(r) for r in rows]
        self.assertEqual(self.tick(23000),1)
        self.assertEqual([r[0]["code"] for r in self.sent],["600000.SH","600000.SH","600001.SH"])
        self.assertEqual(self.sql("SELECT pending,blocked,attempts FROM document_tasks WHERE pending=1"),[(1,0,2)])
        self.assertEqual(self.sql("SELECT tries FROM disclosure_validation"),[(2,)])
        self.assertEqual(self.sql("SELECT failed,retries,failed_tokens FROM document_daily"),[(2,1,620)])
        self.bodies["0"] = "原文更新后已经补充了会议表决情况。"
        self.assertEqual(self.tick(45000),1)
        self.assertEqual(self.sql("SELECT count(*) FROM document_tasks WHERE pending=1"),[(0,)])
        self.assertEqual(self.sql("SELECT count(*) FROM disclosure_validation"),[(0,)])

    def test_corrected_legacy_title_gets_one_upgrade_and_keeps_prior_timestamp(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[answer(rows[0],rows[0]["title"])]
        self.assertEqual(self.tick(0),1)
        prior = (self.out/(DAY+".json")).read_bytes()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM disclosure_validation")
            db.execute("UPDATE analysis SET attempts=3,retry_at=0")
        self.assertEqual([self.tick(s) for s in (5,22000)],[0,0])
        self.assertEqual(len(self.sent),2)
        self.assertIn(notices.CORRECTIONS["title_citation"],self.prompts[1])
        self.assertEqual((self.out/(DAY+".json")).read_bytes(),prior)
        self.assertEqual(self.counts(),dict(title_citation=1,title_not_upgraded=1))
        self.bodies["0"] = "更新的公开材料补充了具体表决情况。"
        self.respond = lambda rows:[answer(rows[0])]
        self.assertEqual(self.tick(44000),1)
        self.assertEqual(self.sql("SELECT basis FROM analysis"),[("original",)])
        self.assertEqual(self.sql("SELECT completed,upgraded FROM document_daily"),[(1,1)])

    def test_missing_item_does_not_turn_into_a_guess_and_revision_restarts(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[]
        self.assertEqual([self.tick(s) for s in (0,1210,23000)],[0,0,0])
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.counts(),dict(missing_id=2))
        self.rows[0]["title"] = "修改后的会议公告"
        self.respond = lambda rows:[answer(rows[0])]
        self.assertEqual(self.tick(23100),1)
        self.assertEqual(self.prompts[-1],notices.PROMPT)

    def test_only_text_actually_sent_can_supply_a_body_quote(self):
        self.rows = [notice(0)]
        tail = "仅出现在截断位置之后的正文"
        self.bodies["0"] = "前"*1140+tail
        self.respond = lambda rows:[answer(rows[0],tail)]
        self.assertEqual(self.tick(0),0)
        self.assertEqual(len(self.sent[0][0]["text"]),1100)
        self.assertEqual(self.counts(),dict(quote_mismatch=1))
        with patch.object(notices,"paced_batch",return_value=False):
            self.assertEqual(self.tick(1210),1)
        self.assertEqual(self.prompts[1],notices.PROMPT)

    def test_correction_never_replaces_a_new_disclosure_turn(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[]
        self.assertEqual(self.tick(0),0)
        self.rows += [notice(i) for i in range(1,21)]
        self.respond = lambda rows:[answer(r) for r in rows]
        self.assertEqual([self.tick(s) for s in (1210,1300,1400,1500)],[6,6,1,6])
        self.assertEqual([i for i,prompt in enumerate(self.prompts) if prompt!=notices.PROMPT],[3])

    def test_malformed_single_output_and_source_changes_do_not_lose_pending_work(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:"{"
        self.assertEqual([self.tick(s) for s in (0,1210,23000)],[0,0,0])
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.counts(),dict(invalid_format=2))
        self.rows = [notice(1)]
        self.respond = lambda rows:[answer(rows[0])]
        revised = {**self.rows[0],"title":"原文改版公告"}
        self.assertEqual(self.tick(23500,reload=lambda:{DAY:{"rows":[revised]}}),0)
        self.assertEqual(self.counts()["source_changed"],1)
        self.assertEqual(self.tick(23520,rows=[revised]),1)

    def test_punctuation_numbers_directions_and_original_limits_remain_strict(self):
        row = {**notice(0),"text":"本次拟支付的金额为100,000元。"}
        bad = [answer(row,"本次拟支付的金额为100000元"),answer(row,"本次拟支付的金额为10,000元"),
               answer(row,"本次…金额为100,000元"),answer(row,row["title"],"negative"),
               {**answer(row),"summary":"摘"*106},
               {**answer(row),"stock":{"direction":"neutral","reason":"因"*73}},
               {**answer(row,row["title"]),"sector":{"direction":"neutral","code":"801080.SI","reason":"行业"}}]
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                notices.validate({"items":[item]},[row])

    def test_quota_wait_does_not_consume_the_single_correction(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[]
        self.assertEqual(self.tick(0),0)
        with patch.object(provider,"plan_delay",return_value=60):
            self.assertEqual(self.tick(1210),0)
        self.assertEqual(self.sql("SELECT tries FROM disclosure_validation"),[(1,)])
        self.assertEqual(self.sql("SELECT attempts FROM analysis"),[(1,)])
        self.respond = lambda rows:[answer(rows[0])]
        self.assertEqual(self.tick(1310),1)
        self.assertEqual(len(self.sent),2)
        self.assertIn(notices.CORRECTIONS["missing_id"],self.prompts[1])

    def test_pacing_whitespace_or_failed_source_reads_are_not_new_material(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[]
        original = self.bodies["0"] = "报告全文的本地样本。"*140
        with patch.object(notices,"paced_batch",return_value=False):
            self.assertEqual([self.tick(s) for s in (0,1210)],[0,0])
        self.bodies["0"] = ""
        self.assertEqual(self.tick(23000),0)
        self.assertEqual(self.sql("SELECT body FROM disclosure_excerpts"),[(original,)])
        self.assertEqual(self.sql("SELECT page FROM disclosure_pages"),[(1,)])
        self.bodies["0"] = original+"  "
        with patch.object(notices,"paced_batch",return_value=False):
            self.assertEqual(self.tick(45000),0)
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.sql("SELECT attempts,pending FROM document_tasks"),[(2,1)])

    def test_quota_wait_preloads_new_filings_but_skips_a_parked_empty_pdf(self):
        self.rows = [notice(0)]
        for i in (0,1):
            self.bodies[f"https://static.cninfo.com.cn/docs/{i}.pdf"] = "" if i==0 else self.bodies["1"]
        self.rows[0]["url"] = "https://static.cninfo.com.cn/docs/0.pdf"
        self.respond = lambda rows:[]
        self.assertEqual([self.tick(s) for s in (0,1210)],[0,0])
        hits = []
        def probe(url):
            hits.append(url)
            return self.read(url)
        with patch.object(notices,"plan_delay",return_value=60):
            for seconds in (23000,25100,27100):
                with closing(sqlite3.connect(self.path)) as db, db:
                    if seconds==27100:
                        db.execute("UPDATE disclosure_turn SET n=3")
                        self.rows.append({**notice(1),"url":"https://static.cninfo.com.cn/docs/1.pdf"})
                    self.assertEqual(notices.run(db,{DAY:{"rows":self.rows}},self.out,"",NOW+timedelta(seconds=seconds),
                                                 excerpt=probe,limit=1,preload=4),0)
        self.assertEqual(hits,[self.rows[1]["url"]])
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.sql("SELECT tries FROM disclosure_validation"),[(2,)])

    def test_partial_upgrade_failure_cannot_replace_the_published_title(self):
        self.rows = [notice(0)]
        self.respond = lambda rows:[answer(rows[0],rows[0]["title"])]
        self.assertEqual(self.tick(0),1)
        prior = (self.out/(DAY+".json")).read_bytes()
        self.respond = lambda rows:[answer(rows[0],rows[0]["title"],"positive")]
        self.assertEqual([self.tick(s) for s in (21700,43500)],[0,0])
        self.assertEqual(len(self.sent),2)
        self.assertEqual((self.out/(DAY+".json")).read_bytes(),prior)
        self.assertEqual(self.counts(),dict(title_citation=1,title_direction=1))
