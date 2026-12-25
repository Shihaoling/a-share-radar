"""Queue observations, evidence boundaries and durable recovery, without a network."""
from datetime import datetime,timedelta
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from pipeline import minimax_news,model_plan

if sys.platform == "win32":
    raise unittest.SkipTest("The document workers run on the cloud relay")

DEPLOY=Path(__file__).resolve().parents[1]/"deploy/tencent-preview"
with patch.object(sys,"path",[str(DEPLOY),*sys.path]):
    import announcement_analysis as notices
    import disclosure_queue as queue
    import document_queue as docs
    from model_progress import model_progress
    import research_report_library as reports

NOW=datetime.fromisoformat("2026-12-19T08:00:00+08:00")
DAY=NOW.date().isoformat()
STAMP=NOW.timestamp()


def item(i,day=DAY,title="会议决议公告"):
    return dict(id=str(i),date=day,code=str(600000+i)+".SH",name="样本公司",title=title,url=str(i))


class DocumentTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state=Path(folder.name)
        self.out=self.state/"public"
        for module in (reports,notices):
            for name,value in (("STATE",self.state),("plan_delay",Mock(return_value=0)),
                               ("paced_batch",Mock(return_value=False)),("batch_work",Mock())):
                change=patch.object(module,name,value)
                change.start()
                self.addCleanup(change.stop)

    def db(self,kind="reports"):
        if kind=="reports":
            name,schema="research-reports/reports.sqlite3",reports.SCHEMA
        else:
            name,schema="news/announcement-analysis.sqlite3",notices.SCHEMA
        path=self.state/name
        path.parent.mkdir(parents=True,exist_ok=True)
        con=sqlite3.connect(path)
        con.executescript(schema)
        self.addCleanup(con.close)
        return con

    def status(self,kind="reports",day=DAY):
        return model_progress(self.state,day)["queues"][kind]

    def test_new_work_is_separate_from_legacy_inventory_revisions_failures_retries_and_expiry(self):
        db=self.db()
        legacy=("2026-12-06","legacy",0,1,0,False,0)
        recent=(DAY,"current",1,1,0,False,0)
        with db:
            docs.sync(db,{"private-document":legacy},STAMP)
        status=self.status()
        self.assertEqual((status["pending"],status["oldest"],status["oldest_at"]),(1,"2026-12-06",None))
        self.assertEqual(status["days"][0]["added"],0)
        self.assertNotIn("private-document",json.dumps(status))
        with db:
            docs.sync(db,{"private-document":legacy,"r":recent},STAMP+10)
            docs.finish(db,STAMP+11,{"r":(False,STAMP+180,False,False)})
        self.assertEqual((self.status()["pending"],self.status()["due"]),(2,1))
        queue=self.status()
        self.assertEqual((queue["untried"],queue["attempted_pending"],queue["retry_due"]),(1,1,0))
        with db:
            docs.finish(db,STAMP+190,{"r":(True,0,False,False)},usage=dict(total_tokens=1234))
            docs.sync(db,{"r":(DAY,"current",1,0,0,False,0)},STAMP+200,expire_before="2026-12-08")
        status=self.status()
        self.assertEqual(status["pending"],0)
        counts=status["days"][0]
        for name in ("added","failed","retries","completed","expired","important",
                     "important_completed","important_received_today","important_same_day","retry_batches","retry_receipts"):
            self.assertEqual(counts[name],1,name)
        self.assertEqual((counts["net"],counts["retry_tokens"]),(-1,1234))
        tomorrow="2026-12-20"
        with db:
            docs.sync(db,{"r":(DAY,"v2",1,1,0,False,0)},STAMP+86400)
            docs.finish(db,STAMP+86401,{"r":(False,0,True,False)})
        status=self.status(day=tomorrow)
        self.assertEqual((status["pending"],status["due"],status["blocked"]),(1,0,1))
        self.assertEqual(status["oldest_at"],"2026-12-20T08:00:00+08:00")
        today=status["days"][0]
        self.assertEqual((today["net"],today["reopened"],today["retries"]),(1,1,0))
        with db:
            docs.sync(db,{},STAMP+86410)
        self.assertEqual(self.status(day=tomorrow)["pending"],1)
        with db:
            docs.sync(db,{},STAMP+86420,complete_days={DAY})
        self.assertEqual(self.status(day=tomorrow)["pending"],0)
        self.assertEqual(self.status(day=tomorrow)["days"][0]["expired"],1)

    def test_midnight_queue_decline_distinguishes_window_expiry_from_actual_completion(self):
        db=self.db("announcements")
        prior=(NOW.date()-timedelta(days=10)).isoformat()
        tomorrow=(NOW.date()+timedelta(days=1)).isoformat()
        old=[item(i,day=prior) for i in range(840)]
        current=[item(1000+i) for i in range(4)]
        notices.observe(db,old+current,STAMP,prior)
        self.assertEqual(self.status("announcements")["pending"],844)
        new_start=(NOW.date()-timedelta(days=9)).isoformat()
        notices.observe(db,current,STAMP+86400,new_start)
        queue_state=self.status("announcements",tomorrow)
        day=queue_state["days"][0]
        self.assertEqual(queue_state["pending"],4)
        self.assertEqual((day["completed"],day["expired"],day["work_net"],day["net"]),(0,840,0,-840))
        with db:
            docs.finish(db,STAMP+86401,{row["id"]:(True,0,False,False) for row in current})
        day=self.status("announcements",tomorrow)["days"][0]
        self.assertEqual((day["completed"],day["expired"],day["work_net"],day["net"]),(4,840,-4,-844))

    def test_same_day_denominator_excludes_late_collection_and_cross_midnight_completion(self):
        db=self.db()
        today=(DAY,"v1",1,1,0,False,0)
        late=("2026-12-18","v1",1,1,0,False,0)
        with db:
            docs.sync(db,{},STAMP)
            docs.sync(db,{"a":today,"b":late},STAMP+1)
            docs.finish(db,STAMP+2,{i:(True,0,False,False) for i in ("a","b")})
            docs.sync(db,{"a":(DAY,"v2",1,1,0,False,0)},STAMP+3)
            docs.finish(db,STAMP+86400,{"a":(True,0,False,False)})
        next_day,first=self.status(day="2026-12-20")["days"]
        self.assertEqual((first["important"],first["important_received_today"],first["important_same_day"]),(3,2,1))
        self.assertEqual((next_day["important_completed"],next_day["important_same_day"]),(1,0))

    def test_queue_schema_upgrade_preserves_previous_counts_and_unknown_admission_time(self):
        db=self.db()
        with db:
            db.execute("CREATE TABLE document_daily(day TEXT PRIMARY KEY,added INTEGER NOT NULL)")
            db.execute("INSERT INTO document_daily VALUES(?,9)",(DAY,))
            db.execute("""CREATE TABLE document_tasks(id TEXT PRIMARY KEY,day TEXT,version TEXT,
                       important INTEGER,pending INTEGER,due REAL,blocked INTEGER,entered REAL,attempts INTEGER)""")
            db.execute("INSERT INTO document_tasks VALUES('old',?,'v',1,1,0,0,NULL,1)",(DAY,))
            for _ in range(2):
                docs.sync(db,{"old":(DAY,"v",1,1,0,False,1)},STAMP)
            docs.finish(db,STAMP+10,{"old":(True,0,False,False)},usage=dict(total_tokens=180))
        day=self.status()["days"][0]
        self.assertEqual((day["added"],day["completed"],day["retry_tokens"]),(9,1,180))
        self.assertEqual((day["important_same_day"],day["important_received_today"]),(0,0))

    def test_digest_inclusion_only_counts_audited_ids_and_consistent_days(self):
        out=self.state/"quote-output"
        prior="2026-12-18"
        rows=[dict(item(i),in_digest=i<2) for i in range(3)]
        packet=dict(source="tencent_announcements",trade_date=DAY,announcements=rows,
                    digest=dict(date=DAY,input_count=1,covered_count=2))
        daily=out/"company-announcements"
        reports.publish(out/"company-announcements.json",packet)
        reports.publish(daily/(DAY+".json"),packet)
        reports.publish(out/"company-announcements-week.json",dict(source="tencent_announcements_week",
                        week_start="2026-12-14",through=DAY,announcements=rows+[dict(item(4,prior),in_digest=True)]))
        current=model_progress(self.state,DAY)
        self.assertEqual((current["announcements"]["sample"],current["announcements"]["covered"]),(1,2))
        self.assertNotIn("covered",current["week"])
        self.assertEqual((current["week"]["covered_days"],current["week"]["coverage_days"]),(1,2))
        reports.publish(daily/(prior+".json"),dict(source="tencent_announcements",trade_date=prior,
                        announcements=[dict(item(4,prior),in_digest=True)],
                        digest=dict(date=prior,input_count=1,covered_count=1)))
        self.assertEqual(model_progress(self.state,DAY)["week"]["covered"],3)
        packet["digest"]["covered_count"]=3
        reports.publish(daily/(DAY+".json"),packet)
        self.assertNotIn("covered",model_progress(self.state,DAY)["week"])

    def test_failed_response_exports_only_valid_token_counters_once(self):
        payload={"usage":{"total_tokens":137,"prompt_tokens":True,"completion_tokens":10**13,
                          "message":"not-for-logs"},"choices":[{"finish_reason":"length"}]}
        with patch.object(minimax_news.urllib.request,"build_opener") as opener,\
             patch.object(minimax_news,"request_settings",return_value=("test","medium")),\
             patch.object(minimax_news,"model_start"),patch.object(minimax_news,"model_finish") as billed:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value=json.dumps(payload).encode()
            with self.assertRaises(minimax_news.ModelFailure) as caught:
                minimax_news._infer_article({"full_text":"","digest_articles":[]},{},"stub",
                                             prompt="test",validator=dict,stage=reports.STAGE)
        self.assertEqual(caught.exception.usage,{"total_tokens":137})
        billed.assert_called_once()
        db=self.db()
        with db:
            docs.sync(db,{i:(DAY,"v",0,1,0,False,1) for i in ("a","b")},STAMP)
            docs.finish(db,STAMP+5,{"a":(False,0,False,False),"b":(False,0,False,False)},
                        usage=caught.exception.usage)
        day=self.status()["days"][0]
        self.assertEqual((day["failed"],day["failed_batches"],day["failed_receipts"],day["failed_tokens"]),
                         (2,1,1,137))
        self.assertEqual((day["retries"],day["retry_batches"],day["retry_tokens"]),(2,1,137))

    def test_missing_receipts_remain_unknown_and_undelivered_source_is_not_a_model_batch(self):
        db=self.db()
        with db:
            docs.sync(db,{"r":(DAY,"v",0,1,0,False,0)},STAMP)
            docs.finish(db,STAMP+5,{"r":(False,0,False,False)},submitted=set())
        self.assertEqual(self.status()["days"][0]["failed_batches"],0)
        with db:
            docs.finish(db,STAMP+8,{"r":(False,0,False,False)},usage={"total_tokens":False})
        day=self.status()["days"][0]
        self.assertEqual((day["failed"],day["failed_batches"],day["failed_receipts"]),(2,1,0))
        self.assertIsNone(day["failed_tokens"])
        self.assertIsNone(day["retry_tokens"])

    def test_reader_priorities_validate_size_expiry_codes_and_anonymous_live_signals(self):
        path=self.state/"request-usage/disclosure-interest.json"
        reports.publish(path,dict(updated_at=STAMP,stocks=["600123.SH","foo","000001.SZ"],
                                  reports=["c"*24,"invalid"],sectors=["801080.SI"],sector_names=["半导体"]))
        reports.publish(self.state/"asset-research/live-watch.json",dict(stocks=[
            ["600085.SH",STAMP-30],["600086.SH",STAMP-151],["600087.SH",True],["junk",STAMP]]))
        active=docs.interests(self.state,STAMP)
        self.assertEqual(active.rank({"id":"c"*24}),0)
        self.assertEqual(active.rank({"code":"600123"}),1)
        self.assertEqual(active.rank({"code":"600085.SH"}),1)
        self.assertEqual(active.rank({"code":"600086.SH"}),3)
        self.assertEqual(active.rank({"sectors":["电子"]}),2)
        self.assertEqual(active.rank({"sectors":["半导体"]}),2)
        self.assertFalse(docs.interests(self.state,STAMP+86401))
        path.write_text("x"*131073)
        self.assertFalse(docs.interests(self.state,STAMP+240))

    def test_announcement_slots_include_new_material_interest_and_oldest_amid_splits(self):
        db=self.db("announcements")
        queue.setup(db,"2026-12-10")
        rows=[item(i) for i in range(18)]+[item(18,title="重大资产重组进展公告"),item(19,"2026-12-12")]
        interested=docs.Interests(stocks=frozenset(["600015","600016"]))
        with db:
            db.executemany("INSERT INTO disclosure_split VALUES(?,?,?,?)",
                           [(str(i),DAY,str(i),i) for i in range(5)])
        batches=queue.batches(db,rows,{"17":(None,1,STAMP),"0":(None,1,STAMP+100)},
                              STAMP,4,4,interest=interested)
        first=[row["id"] for row in batches[0]]
        self.assertCountEqual(first,["15","18","19","5"])
        self.assertEqual([[r["id"] for r in batch] for batch in batches[1:]],[["1"],["2"],["17"]])

    def test_actual_wait_outweighs_an_older_publication_that_just_arrived(self):
        notices_db=self.db("announcements")
        queue.setup(notices_db,"2026-12-09")
        rows=[item(i) for i in range(8)]+[item(8,"2026-12-11")]
        reports_db=self.db()
        for db in (notices_db,reports_db):
            with db:
                docs.sync(db,{},STAMP)
                docs.sync(db,{"7":(DAY,"v",0,1,0,False,0)},STAMP+60)
                docs.sync(db,{r["id"]:(r["date"],"v",0,1,0,False,0) for r in rows},STAMP+1700)
        first=queue.batches(notices_db,rows,{},STAMP+1800,1,4)[0]
        self.assertIn("7",[r["id"] for r in first])
        with reports_db:
            reports_db.executemany("INSERT INTO reports VALUES(?,?,?,NULL,0)",
                [(row["id"],row["date"],reports.encode(row)) for row in rows])
        selected=reports.waiting_reports(reports_db,STAMP+1800,4)
        self.assertIn("7",[r[0] for r in selected])

    def test_unused_material_slots_can_reach_an_earlier_reporting_day(self):
        db=self.db("announcements")
        queue.setup(db,"2026-12-09")
        rows=[item(1),*[item(i,"2026-12-18") for i in range(2,15)],
              item(15,"2026-12-18","重大资产重组进展公告"),item(16,"2026-12-15")]
        picked=queue.batches(db,rows,{},STAMP,1,4)[0]
        self.assertCountEqual([r["id"] for r in picked],["1","2","15","16"])

    def test_report_collector_registers_new_material_before_the_next_summary_tick(self):
        db=self.db()
        reports.observe_reports(db,STAMP)
        new=dict(trade_date="20261219",title="半导体行业研究",abstr="公开研究资料"*50)
        with patch.object(reports,"shanghai_now",return_value=NOW+timedelta(seconds=6)):
            for _ in range(2):
                reports.collect(db,lambda _:[new],NOW.date(),NOW.date())
        day=self.status()["days"][0]
        self.assertEqual((day["added"],day["important"],day["net"]),(1,1,1))

    def run_notices(self,db,rows,model,reader,*,offset=0,reload=None):
        return notices.run(db,{DAY:{"rows":rows}},self.out,"stub",NOW+timedelta(seconds=offset),
                           model=model,excerpt=reader,limit=1,reload_sessions=reload)

    def test_disclosure_signal_tracks_the_remaining_eligible_work_after_each_batch(self):
        db=self.db("announcements")
        rows=[item(i) for i in range(9)]
        def model(article,*args,**kwargs):
            batch=article["digest_articles"][0]["announcements"]
            return dict(analysis={r["id"]:dict(basis="original",summary="已读原公告摘要") for r in batch})
        with patch.object(notices,"infer_article",model):
            self.assertEqual(self.run_notices(db,rows,model,lambda url:"公开原文"),8)
            notices.batch_work.assert_called_with(notices.STAGE,True)
            # One due item is tracked, but it was absent from this partial page.
            self.assertFalse(queue.has_work(db,rows[:-1],STAMP+1))
            self.assertEqual(self.run_notices(db,rows,model,lambda url:"公开原文",offset=120),1)
            notices.batch_work.assert_called_with(notices.STAGE,False)
        self.assertEqual(self.status("announcements")["pending"],0)
        self.assertEqual(notices.batch_work.call_count,4)

    def test_report_signal_advertises_only_due_rows_and_a_failed_signal_cannot_start_work(self):
        db=self.db()
        with db:
            db.executemany("INSERT INTO reports(id,day,payload,retry_at) VALUES(?,?,?,?)",
                           [(str(i),DAY,"{}",due) for i,due in enumerate((0,STAMP+120))])
        with patch.object(reports,"shanghai_now",return_value=NOW):
            self.assertTrue(reports.signal_ready_reports(db))
            reports.batch_work.assert_called_with(reports.STAGE,True)
            with db:
                db.execute("UPDATE reports SET summary='{}' WHERE id='0'")
            self.assertFalse(reports.signal_ready_reports(db))
            reports.batch_work.assert_called_with(reports.STAGE,False)
        with patch.object(reports,"shanghai_now",return_value=NOW+timedelta(seconds=121)):
            reports.batch_work.return_value=False
            self.assertFalse(reports.signal_ready_reports(db))
            reports.batch_work.assert_called_with(reports.STAGE,True)
        reader,model=Mock(),Mock()
        notices.batch_work.return_value=False
        with patch.object(notices,"infer_article",model):
            self.assertEqual(self.run_notices(self.db("announcements"),[item(3)],model,reader),0)
        self.assertFalse(reader.called or model.called)

    def test_cached_title_is_never_billed_again_without_more_evidence(self):
        db=self.db("announcements")
        row=item(1)
        model=Mock(side_effect=[dict(analysis={"1":dict(basis="title",summary="标题提及会议决议")}),
                                dict(analysis={"1":dict(basis="original",summary="已读正文并提炼决议")},
                                     usage=dict(total_tokens=670))])
        reader=Mock(side_effect=["","","已核实的正式文件内容"])
        self.assertEqual(self.run_notices(db,[row],model,reader),1)
        initial=(self.out/(DAY+".json")).read_bytes()
        self.assertEqual(self.run_notices(db,[row],model,reader,offset=21700),0)
        self.assertEqual((self.out/(DAY+".json")).read_bytes(),initial)
        self.assertEqual(model.call_count,1)
        self.assertEqual(self.run_notices(db,[row],model,reader,offset=43400),1)
        self.assertEqual(model.call_count,2)
        day=self.status("announcements")["days"][0]
        self.assertEqual((day["completed"],day["upgraded"],day["retry_tokens"]),(1,1,670))

    def test_provider_defer_is_not_a_failed_attempt_and_transport_error_has_a_retry_time(self):
        db=self.db("announcements")
        model=Mock(side_effect=[notices.ModelFailure(notices.DEFERRED,60),
                                notices.ModelFailure("http_503",300),
                                dict(analysis={"1":dict(basis="original",summary="本条公告的摘要")},
                                     usage={"total_tokens":411})])
        reader=Mock(return_value="公开原文")
        for dt in (0,10,100):
            self.assertEqual(self.run_notices(db,[item(1)],model,reader,offset=dt),0)
        self.assertEqual((model.call_count,reader.call_count),(2,1))
        state=self.status("announcements")
        self.assertEqual((state["due"],state["days"][0]["failed"]),(0,1))
        self.assertEqual(self.run_notices(db,[item(1)],model,reader,offset=320),1)
        day=self.status("announcements")["days"][0]
        self.assertEqual((day["failed"],day["retries"],day["retry_tokens"]),(1,1,411))

    def test_partial_retry_batch_counts_one_receipt_under_each_applicable_group(self):
        db=self.db("announcements")
        rows=[item(i) for i in range(6)]
        model=Mock(side_effect=[notices.ModelFailure("http_503",180),
                                dict(analysis={r["id"]:dict(basis="original",summary="已核对的公告摘要")
                                               for r in rows[:-1]},usage={"total_tokens":708})])
        for offset,done in ((0,0),(200,5)):
            self.assertEqual(self.run_notices(db,rows,model,lambda _:"材料正文",offset=offset),done)
        status=self.status("announcements")
        day=status["days"][0]
        self.assertEqual((status["pending"],day["completed"],day["work_net"],day["net"]),(1,5,-5,-5))
        self.assertEqual((day["failed"],day["failed_batches"],day["failed_receipts"],day["failed_tokens"]),(7,2,1,708))
        self.assertEqual((day["retries"],day["retry_batches"],day["retry_receipts"],day["retry_tokens"]),(6,1,1,708))

    def test_unchanged_title_only_probe_can_yield_once_to_a_new_disclosure(self):
        db=self.db("announcements")
        old,fresh=item(1),item(2,title="重大重组情况公告")
        first=Mock(return_value={"analysis":{"1":dict(basis="title",summary="原披露标题")}})
        self.run_notices(db,[old],first,lambda _:"")
        with db:
            db.execute("UPDATE disclosure_turn SET n=3")
        reader=Mock(side_effect=lambda url:"公开正文" if url=="2" else "")
        model=Mock(return_value={"analysis":{"2":dict(basis="original",summary="已核实新披露")}})
        with patch.object(notices,"infer_article",model):
            self.assertEqual(self.run_notices(db,[fresh,old],model,reader,offset=21760),1)
        self.assertEqual(model.call_count,1)
        self.assertEqual([r["id"] for r in model.call_args.args[0]["digest_articles"][0]["announcements"]],["2"])
        self.assertEqual([call.args[0] for call in reader.call_args_list],["1","2"])
        notices.batch_work.assert_called_with(notices.STAGE,False)
        day=self.status("announcements")["days"][0]
        self.assertEqual((day["completed"],day["failed_batches"],day["retry_batches"]),(2,0,0))

    def test_an_empty_upgrade_turn_does_not_bypass_a_new_allowance_hold(self):
        db=self.db("announcements")
        old,fresh=item(1),item(2)
        first=Mock(return_value={"analysis":{"1":dict(basis="title",summary="首轮仅有标题")}})
        self.run_notices(db,[old],first,lambda _:"")
        with db:
            db.execute("UPDATE disclosure_turn SET n=3")
        reader,model=Mock(return_value=""),Mock()
        notices.plan_delay.side_effect=[0,60]
        with patch.object(notices,"infer_article",model):
            self.assertEqual(self.run_notices(db,[fresh,old],model,reader,offset=21760),0)
        model.assert_not_called()
        reader.assert_called_once_with("1")
        self.assertEqual(notices.plan_delay.call_count,2)
        notices.batch_work.assert_called_with(notices.STAGE,True)

    def test_shared_gate_refusal_gives_both_workers_their_unsent_slots_back(self):
        path=self.state/"budget.sqlite3"
        model_plan.save(self.state,dict(checked_at=STAMP,weekly=None,
                        interval=dict(start=STAMP-6000,end=STAMP+12000,remaining=90)))
        refusal=minimax_news.ModelFailure("shared_model_cooldown",300)
        with patch.dict(os.environ,dict(RADAR_REQUEST_USAGE_DB=str(path),
                        RADAR_MINIMAX_COOLDOWN_DB=str(self.state/"gate.sqlite3"))),\
             patch.object(model_plan.time,"time",return_value=STAMP),\
             patch.object(minimax_news,"_admit",side_effect=refusal) as gate,\
             patch.object(minimax_news,"_infer_article") as provider:
            for stage in (reports.STAGE,notices.STAGE):
                model_plan.batch_work(stage,True)
            example=dict(id="r",date=DAY,title="研究报告",broker="机构",url=None,source_abstract="正文"*200)
            reports.summarize_batch([example],"stub",reports.SingleSlot())
            self.run_notices(self.db("announcements"),[item(1)],minimax_news.infer_article,lambda _:"公告原文")
            self.assertEqual(gate.call_count,2)
            provider.assert_not_called()
        db=sqlite3.connect(path)
        self.addCleanup(db.close)
        lanes=model_plan.plan_status(self.state,STAMP,db)["lanes"]
        for lane in lanes.values():
            self.assertEqual((lane["last_at"],lane["queued"],lane["reason"]),(None,True,"ok"))

    def test_publication_failure_and_source_correction_do_not_reuse_an_old_title(self):
        db=self.db("announcements")
        row=item(1)
        changed=item(1,title="重大资产重组更正公告")
        reader=Mock(return_value="本公告已公开")
        model=Mock(return_value=dict(analysis={"1":dict(basis="original",summary="已核对原文摘要")}))
        with patch.object(notices,"publish",side_effect=OSError("storage unavailable")),self.assertRaises(OSError):
            self.run_notices(db,[row],model,reader)
        self.assertEqual(self.run_notices(db,[row],model,reader,offset=10),0)
        self.assertTrue(json.loads((self.out/(DAY+".json")).read_bytes())["items"]["1"])
        self.assertEqual(model.call_count,1)
        self.assertEqual(self.run_notices(db,[changed],model,reader,offset=20,
                         reload=lambda:{DAY:{"rows":[row]}}),0)
        self.assertEqual(json.loads((self.out/(DAY+".json")).read_bytes())["items"],{})
        self.assertEqual(db.execute("SELECT count(*) FROM disclosure_revisions").fetchone()[0],1)
        self.assertEqual(self.status("announcements")["days"][0]["reopened"],1)
        self.assertEqual(self.run_notices(db,[changed],model,reader,offset=30),1)
        self.assertEqual((model.call_count,reader.call_count),(3,2))

    def test_new_disclosure_lists_only_pages_sent_and_isolates_one_unreadable_pdf(self):
        db=self.db("announcements")
        def read(url):
            if url=="2":
                raise ValueError("unreadable PDF")
            return queue.Excerpt("原"*1700,[(1,0),(3,800),(5,1100)])
        model=Mock(return_value=dict(analysis={"1":dict(basis="original",summary="原文摘要"),
                                               "2":dict(basis="title",summary="标题摘要")}))
        with patch.object(notices,"infer_article",model),patch.object(notices,"paced_batch",return_value=True):
            self.assertEqual(self.run_notices(db,[item(1),item(2)],model,read),2)
        saved=json.loads((self.out/(DAY+".json")).read_bytes())["items"]
        self.assertEqual((saved["1"]["pages"],saved["1"]["source_chars"]),([1,3],1100))
        self.assertNotIn("pages",saved["2"])
        self.assertEqual(saved["2"]["source_chars"],0)
        self.assertEqual(len(queue.published_excerpt(self.state,item(1))),1700)

    def test_report_seats_and_retry_turns_survive_worker_restarts(self):
        db=self.db()
        records=[(str(i),DAY,dict(id=str(i))) for i in range(6)]
        records.extend([("6",DAY,dict(id="6",sectors=["CPO"])),
                        ("7","2026-12-15",dict(id="7",code="600007.SH")),
                        ("8","2026-12-06",dict(id="8"))])
        with db:
            db.executemany("INSERT INTO reports VALUES(?,?,?,NULL,0)",
                [(i,d,reports.encode(row)) for i,d,row in records])
        interested=docs.Interests(stocks=frozenset(["600007"]))
        def pick():
            return [r[0] for r in reports.waiting_reports(db,STAMP,4,interest=interested)]
        self.assertCountEqual(pick(),["0","6","7","8"])
        with db:
            db.execute("INSERT INTO report_splits VALUES('1','part',20)")
            db.execute("INSERT INTO report_split_turn VALUES(1,2)")
        self.assertCountEqual(pick(),["0","6","7","8"])
        with db:
            reports.note_split_turn(db,[{"id":"0"}])
        self.assertEqual(pick(),["1"])

    def test_readable_pdf_supersedes_abstract_but_stale_or_malformed_sources_cannot(self):
        report=dict(id="a"*24,date=DAY,title="行业周报",broker="机构",
                    url="https://pdf.dfcfw.com/pdf/test.pdf",source_abstract="券商披露的行业信息。"*350)
        path=self.state/"research-reports/evidence"/(report["id"]+".json")
        pages=[dict(page=1,text="免责声明"+"法律条款"*100),
               dict(page=2,text="核心观点。"+"营收同比增长的主要原因来自产品需求。"*150),
               dict(page=4,text="风险提示：原材料成本与需求变动可能影响后续经营业绩。"),
               dict(page=15,text="超出开头范围。"*30)]
        packet=dict(id=report["id"],url=report["url"],version=reports.evidence_version(report),pages=pages)
        reports.publish(path,packet)
        send=Mock(return_value={"summaries":{report["id"]:"按原文核验经营信息与风险。"}})
        with patch.object(reports,"infer_article",send),patch.object(reports,"pdf_excerpt") as fetch,\
             patch.object(reports,"paced_batch",return_value=True):
            result,_=reports.summarize_batch([report],"stub")
            summary=result[report["id"]]
            self.assertEqual((summary["basis"],summary["pages"]),("pdf_excerpt",[2,4]))
            sent=send.call_args.args[0]["digest_articles"][0]["text"]
            self.assertIn("风险提示",sent)
            self.assertNotIn("免责声明",sent)
            self.assertEqual(summary["source_chars"],len(sent))
            self.assertLessEqual(len(sent),1300)
            revised=dict(report,source_abstract="新的原始摘要。"*400)
            summary=reports.summarize_batch([revised],"stub")[0][report["id"]]
            self.assertEqual(summary["basis"],"source_abstract")
            self.assertNotIn("pages",summary)
            reports.publish(path,dict(packet,pages=[pages[1],pages[1]]))
            self.assertFalse(reports.cached_pages(report))
            reports.publish(path,dict(packet,total_pages=1))
            self.assertFalse(reports.cached_pages(report))
            fetch.assert_not_called()

    def test_abstract_clipping_does_not_invent_a_shorter_number_or_omit_an_explicit_risk(self):
        numeric="营业收入同比增长"+"12345678"
        self.assertEqual(reports.clip_passage(numeric,len(numeric)-2),"营业收入同比增长")
        disclosure="风险提示：主要产品价格和销量可能低于预期。"
        text=reports.abstract_excerpt("营业收入同比增长。"*300+disclosure,1300)
        self.assertTrue(text.endswith(disclosure))
        self.assertLessEqual(len(text),1300)

    def test_one_broken_report_download_does_not_cancel_the_valid_sibling(self):
        one=dict(id="1",date=DAY,title="行业周报",broker="机构",url="https://pdf.dfcfw.com/pdf/one.pdf",
                 source_abstract="")
        two=dict(one,id="2",source_abstract="已核实的经营信息。"*100)
        with patch.object(reports,"pdf_excerpt",side_effect=IndexError),\
             patch.object(reports,"infer_article",return_value={"summaries":{"2":"有可读原文的独立摘要"}}) as model:
            result,_=reports.summarize_batch([one,two],"stub")
        self.assertEqual(list(result),["2"])
        self.assertEqual([r["id"] for r in model.call_args.args[0]["digest_articles"]],["2"])

    def report_evidence_queue(self,db,*,available,missing,split=False):
        rows=[dict(trade_date="20261219",title="年报解读"+str(i),abstr="核实正文材料。"*65 if i<available else "")
              for i in range(available+missing)]
        reports.collect(db,lambda _:rows,NOW.date(),NOW.date())
        absent=[ident for ident,raw in db.execute("SELECT id,payload FROM reports ORDER BY id")
                if not json.loads(raw)["source_abstract"]]
        if split:
            with db:
                db.executemany("INSERT INTO report_splits VALUES(?,?,?)",
                               [(ident,"part"+str(i),STAMP-60+i) for i,ident in enumerate(absent)])
        return set(absent)

    def test_splitting_a_mixed_batch_never_requeues_unsent_reports_for_immediate_retry(self):
        db=self.db()
        missing=self.report_evidence_queue(db,available=2,missing=2)
        error=reports.ModelFailure("incomplete_response")
        error.usage={"total_tokens":614}
        with patch.object(reports,"shanghai_now",return_value=NOW),\
             patch.object(reports,"infer_article",side_effect=error) as model:
            reports.drain(db,self.out,"stub",max_batches=1)
        self.assertEqual(model.call_count,1)
        submitted={r["id"] for r in model.call_args.args[0]["digest_articles"]}
        self.assertEqual(len(submitted),2)
        self.assertEqual({row[0] for row in db.execute("SELECT id FROM report_splits")},submitted)
        self.assertEqual({row[0] for row in db.execute("SELECT id FROM reports WHERE retry_at>=?",(STAMP+3600,))},missing)
        status=self.status()
        day=status["days"][0]
        self.assertEqual((status["pending"],status["due"],day["failed"],day["failed_batches"],day["failed_tokens"]),
                         (4,2,4,1,614))

    def test_catalog_correction_wins_over_both_split_and_missing_evidence_retry(self):
        db=self.db()
        missing=self.report_evidence_queue(db,available=2,missing=2)
        reports.observe_reports(db,STAMP)
        original=dict(db.execute("SELECT id,payload FROM reports ORDER BY id"))
        submitted=set(original)-missing
        revised={min(submitted),min(missing)}
        with db:
            for ident in revised:
                payload=dict(json.loads(original[ident]),source_abstract="新版本原文")
                db.execute("UPDATE reports SET payload=? WHERE id=?",(reports.encode(payload),ident))
        with patch.object(reports,"shanghai_now",return_value=NOW):
            reports.split_reports(db,[json.loads(raw) for raw in original.values()],original,
                                  usage={"total_tokens":318},submitted=submitted)
        self.assertEqual({r[0] for r in db.execute("SELECT id FROM report_splits")},submitted-revised)
        self.assertEqual({r[0] for r in db.execute("SELECT id FROM reports WHERE retry_at>0")},missing-revised)
        day=self.status()["days"][0]
        self.assertEqual((day["failed"],day["failed_batches"],day["failed_tokens"]),(2,1,318))

    def test_a_real_transport_failure_cannot_yield_or_shorten_the_retry_wait(self):
        db=self.db()
        missing,=self.report_evidence_queue(db,available=6,missing=1)
        with db:
            db.execute("INSERT INTO report_splits SELECT id,'forced',? FROM reports WHERE id=? OR id="
                       "(SELECT min(id) FROM reports WHERE id!=?)",(STAMP-1,missing,missing))
        with patch.object(reports,"shanghai_now",return_value=NOW),\
             patch.object(reports,"infer_article",side_effect=reports.ModelFailure("http_503",7200)) as model:
            reports.drain(db,self.out,"stub",max_batches=1)
        self.assertEqual(model.call_count,1)
        self.assertEqual(len(model.call_args.args[0]["digest_articles"]),1)
        self.assertEqual(db.execute("SELECT count(*) FROM reports WHERE retry_at>=?",(STAMP+7200,)).fetchone()[0],2)
        status=self.status()
        day=status["days"][0]
        self.assertEqual((status["due"],day["failed"],day["failed_batches"],day["failed_tokens"]),(5,2,1,None))

    def test_a_missing_split_source_can_yield_once_without_counting_as_a_model_retry(self):
        db=self.db()
        missing=self.report_evidence_queue(db,available=2,missing=1,split=True)
        def reply(article,*args,**kw):
            rows=article["digest_articles"]
            return dict(summaries={r["id"]:"可读原文对应的研报摘要" for r in rows},usage={"total_tokens":416})
        with patch.object(reports,"shanghai_now",return_value=NOW),\
             patch.object(reports,"infer_article",side_effect=reply) as model:
            reports.drain(db,self.out,"stub",max_batches=1)
        self.assertEqual(model.call_count,1)
        self.assertTrue(missing.isdisjoint(r["id"] for r in model.call_args.args[0]["digest_articles"]))
        status=self.status()
        day=status["days"][0]
        self.assertEqual((status["pending"],status["due"],day["completed"]),(1,0,2))
        self.assertEqual((day["failed"],day["failed_batches"],day["retry_batches"]),(1,0,0))

    def check_source_probes(self,waits,failed):
        db=self.db()
        self.report_evidence_queue(db,available=2,missing=3,split=True)
        reports.plan_delay.side_effect=waits
        with patch.object(reports,"shanghai_now",return_value=NOW),\
             patch.object(reports,"infer_article") as model:
            reports.drain(db,self.out,"stub",max_batches=1)
        model.assert_not_called()
        day=self.status()["days"][0]
        self.assertEqual((day["failed"],day["failed_batches"],day["retries"]),(failed,0,0))

    def test_missing_sources_stop_after_one_alternate(self):
        self.check_source_probes([0,0],2)

    def test_missing_sources_do_not_bypass_a_new_allowance_hold(self):
        self.check_source_probes([0,60],1)

    def test_report_publication_failure_replays_file_only_and_retry_receipt_is_counted_once(self):
        db=self.db()
        reports.collect(db,lambda _:[dict(trade_date="20261219",title="报告",abstr="公开研究材料"*70)],
                        NOW.date(),NOW.date())
        reports.publish_index(db,self.out,include_pages=True)
        ident=db.execute("SELECT id FROM reports").fetchone()[0]
        model=Mock(side_effect=[reports.ModelFailure(reports.DEFERRED,90),
                                reports.ModelFailure("http_503",300),
                                {"summaries":{ident:"根据公开资料提炼摘要。"},"usage":{"total_tokens":850}}])
        def tick(dt):
            with patch.object(reports,"shanghai_now",return_value=NOW+timedelta(seconds=dt)),\
                    patch.object(reports,"infer_article",model):
                reports.drain(db,self.out,"stub",max_batches=1)
        tick(0)
        self.assertEqual(db.execute("SELECT retry_at FROM reports").fetchone()[0],0)
        tick(120)
        tick(200)
        self.assertEqual(model.call_count,2)
        with patch.object(reports,"publish",side_effect=OSError("full disk")),self.assertRaises(OSError):
            tick(460)
        self.assertEqual(db.execute("SELECT count(summary) FROM reports").fetchone()[0],1)
        tick(620)
        self.assertEqual(model.call_count,3)
        self.assertEqual(json.loads((self.out/"index.json").read_bytes())["summarized_count"],1)
        summary=json.loads((self.out/"items"/(ident+".json")).read_bytes())["summary"]
        self.assertEqual(summary["source_chars"],len("公开研究材料"*70))
        day=self.status()["days"][0]
        self.assertEqual((day["failed"],day["retries"],day["completed"],day["retry_tokens"]),(1,1,1,850))

    def test_corrected_report_never_inherits_legacy_pdf_or_reanalyzes_an_unchanged_record(self):
        db=self.db()
        source=dict(trade_date="20261219",title="电子行业周报",url="https://pdf.dfcfw.com/pdf/sample.pdf",
                    abstr="原版披露的行业概况。"*80)
        def collect(row):
            reports.collect(db,lambda _:[row],NOW.date(),NOW.date())
        with patch.object(reports,"shanghai_now",return_value=NOW):
            reports.observe_reports(db,STAMP)
            collect(source)
            ident=db.execute("SELECT id FROM reports").fetchone()[0]
            reports.publish(self.state/"research-reports/evidence"/(ident+".json"),
                            dict(id=ident,url=source["url"],pages=[dict(page=1,text="原版营业收入同比增长。"*100)]))
            model=Mock(return_value={"summaries":{ident:"这是经材料核对的摘要。"}})
            with patch.object(reports,"infer_article",model):
                reports.drain(db,self.out,"stub",max_batches=1)
                self.assertEqual(model.call_args.args[0]["digest_articles"][0]["basis"],"pdf_excerpt")
                previous=(self.out/"items"/(ident+".json")).read_bytes()
                collect(source)
                reports.drain(db,self.out,"stub",max_batches=1)
                self.assertEqual(model.call_count,1)
                self.assertEqual((self.out/"items"/(ident+".json")).read_bytes(),previous)
                collect(dict(source,abstr="新版修订后的行业概况。"*80))
                self.assertEqual(self.status()["days"][0]["reopened"],1)
                reports.drain(db,self.out,"stub",max_batches=1)
                sent=model.call_args.args[0]["digest_articles"][0]
                self.assertEqual(model.call_count,2)
                self.assertEqual(sent["basis"],"source_abstract")
                self.assertIn("新版修订",sent["text"])
                self.assertNotIn("原版",sent["text"])

    def test_ambiguous_report_ids_are_retried_without_losing_other_answers(self):
        one=dict(id="1",summary="重复标识无法确定对应的摘要")
        two=dict(id="2",summary="另一篇研报有独立且完整的摘要")
        self.assertEqual(reports.validate({"items":[one,one,two]},set("12"))["summaries"],{"2":two["summary"]})


if __name__=="__main__":
    unittest.main()
