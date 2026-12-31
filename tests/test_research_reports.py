from contextlib import closing
from datetime import date,datetime
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pipeline.minimax_prompts import DEFAULT_EFFORT

if sys.platform == "win32":
    raise unittest.SkipTest("The report worker uses the cloud relay")

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"),*sys.path]):
    import research_report_library as library


class ReportLibraryTests(unittest.TestCase):
    def test_waiting_for_request_slot_is_distinct_from_an_upstream_failure(self):
        from unittest.mock import MagicMock
        import time
        client=MagicMock()
        with patch.object(library,"relay_client",return_value=client),patch.object(library.time,"sleep") as wait:
            method=client.__enter__.return_value.request_primary
            method.side_effect=[library._Failure("budget_exhausted",0,deferred=True),[{"title":"ok"}]]
            self.assertEqual(library.request_reports("",{},time.monotonic()+85),[{"title":"ok"}])
            wait.assert_called_once_with(1)
            method.side_effect=library._Failure("api_denied",3600)
            with self.assertRaises(library._Failure):
                library.request_reports("",{},time.monotonic()+85)
            self.assertEqual(method.call_count,3)

    def test_scheduled_sweep_after_close_and_no_holiday_minute_loop(self):
        def slot(stamp,**kwargs):
            return library.report_window(datetime.fromisoformat(stamp+"+08:00"),**kwargs)
        self.assertEqual(slot("2026-12-11T10:22:49"),(date(2026,12,11),)*2)
        self.assertIsNone(slot("2026-12-12T10:22:49"))
        self.assertIsNone(slot("2026-12-11T18:27:49",today_only=True))
        self.assertEqual(slot("2026-12-12T18:27:49"),(date(2026,12,6),date(2026,12,12)))

    def test_late_reports_cross_midnight_and_do_not_erase_the_revision_sweep(self):
        for hhmm, days in [("00:36",1), ("08:21",1), ("08:42",6), ("11:44",0),
                           ("12:22",6), ("15:06",0), ("21:27",6), ("23:36",0)]:
            when = datetime.fromisoformat("2026-12-11T"+hhmm+":55+08:00")
            start,end = library.report_window(when)
            self.assertEqual((end, (end-start).days), (when.date(),days))

    def test_report_detail_write_failure_is_retried_on_unchanged_short_poll(self):
        with TemporaryDirectory() as folder,closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            root=Path(folder)
            args=(date(2026,12,11),date(2026,12,11),root,root/"public")
            items=[{"trade_date":"20261211","title":"晚间研报一"}]
            def once(_):
                return items
            self.assertTrue(library.refresh_reports(db,once,*args))
            items.append({"trade_date":"20261211","title":"晚间研报二"})
            with patch.object(library,"publish_detail",side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    library.refresh_reports(db,once,*args)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM report_publish").fetchone()[0],1)
            with patch.object(library,"publish_detail",wraps=library.publish_detail) as publish:
                self.assertTrue(library.refresh_reports(db,once,*args))
                self.assertEqual(publish.call_count,1)
            self.assertEqual(len(list((root/"public/items").glob("*.json"))),2)
            self.assertEqual(json.loads((root/"public/index.json").read_bytes())["count"],2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM report_publish").fetchone()[0],0)

    def test_reports_keep_last_good_index_and_resume_rejected_window(self):
        with TemporaryDirectory() as folder,closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            root=Path(folder)
            start,end=date(2026,12,6),date(2026,12,12)
            args=(start,end,root,root/"public")
            good=lambda _: [{"trade_date":"20261211","title":"周五收盘行业回顾"}]
            self.assertTrue(library.refresh_reports(db,good,*args))
            original=(root/"public/index.json").read_bytes()
            def rejected(_):
                raise library._Failure("http_error",60)
            self.assertFalse(library.refresh_reports(db,rejected,*args))
            receipt=json.loads((root/"collection.json").read_bytes())
            self.assertEqual(receipt["state"],"waiting")
            self.assertTrue(receipt["last_success"])
            self.assertEqual((root/"public/index.json").read_bytes(),original)
            self.assertTrue(library.refresh_reports(db,good,*args))
            receipt=json.loads((root/"collection.json").read_bytes())
            self.assertEqual((receipt["state"],receipt["changed"]),("ready",0))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reports").fetchone()[0],1)

    def test_catalog_deduplicates_originals_and_publishes_newest_first(self):
        rows = [
            {"trade_date":"20261116","title":"较早研报","ind_name":"通信",
             "url":"https://pdf.dfcfw.com/pdf/first.pdf"},
            {"trade_date":"20261120","title":"光模块订单","ind_name":"通信","abstr":"券商提供的原始材料",
             "url":"https://pdf.dfcfw.com/pdf/second.pdf"},
            {"trade_date":"20261120","title":"光模块订单","url":"http://pdf.dfcfw.com/pdf/second.pdf?cache=1"},
        ]
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            library.collect(db,lambda _:rows,date(2026,11,16),date(2026,11,22))
            path=Path(folder)
            library.publish_index(db,path,include_pages=True)
            index=json.loads((path/"index.json").read_bytes())
            page=json.loads((path/"pages/1.json").read_bytes())
            item=json.loads((path/"items"/(page["reports"][0]["id"]+".json")).read_bytes())
        self.assertEqual(index["count"],2)
        self.assertEqual(index["groups"][0]["name"],"CPO")
        self.assertEqual([row["date"] for row in page["reports"]],["2026-11-20","2026-11-16"])
        self.assertNotIn("source_abstract",item["report"])
        self.assertEqual(item["report"]["url"],"https://pdf.dfcfw.com/pdf/second.pdf")

    def test_search_manifest_and_topics_match_public_titles_and_dates(self):
        title="样本证券_算力企业看点_20261120.pdf"
        raw={"title":title,"trade_date":"20261120","name":"样本甲","inst_csname":"样本证券",
             "ts_code":"600001.SH","abstr":"原始摘要","ind_name":"半导体"}
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            path = Path(folder)
            db.executescript(library.SCHEMA)
            library.collect(db,lambda _:[raw],date(2026,11,16),date(2026,11,22))
            library.publish_index(db,path,include_pages=True)
            index=json.loads((path/"index.json").read_bytes())
            search=json.loads((path/"search.json").read_bytes())
            card = search["reports"][0]
            original=json.loads((path/"items"/(card["id"]+".json")).read_bytes())
            self.assertEqual(card["title"],"算力企业看点")
            self.assertEqual(card["company"], "样本甲")
            self.assertEqual(index["first_page"],search["reports"])
            self.assertEqual(search["revision"],index["revision"])
            self.assertEqual(original["report"]["original_title"],title)
            self.assertNotIn("source_abstract",card)
            self.assertNotIn("url",card)
            self.assertEqual(index["recent_days"],[{"date":"2026-11-20","count":1}])
            self.assertEqual(library.metadata({**card,"title":"人均收入_结构_20260121.pdf"})["title"],"人均收入_结构_20260121.pdf")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reports").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM report_publish").fetchone()[0],0)
            # The first insert and its durable publication marker are complete.
            # An identical poll must be a no-op in both tables.
            prior=db.total_changes
            with patch.object(library,"publish") as pub:
                library.collect(db,lambda _:[raw],date(2026,11,16),date(2026,11,22))
                self.assertFalse(pub.called)
            self.assertEqual(db.total_changes,prior)

    def test_spooled_pdf_validates_declared_and_actual_bytes(self):
        from io import BytesIO
        for raw,declared,limit,good in [(b"%PDF-abc",None,8,True),(b"%PDF-abc","8",8,True),
                                         (b"%PDF-abc",None,7,False),(b"%PDF-abc","6",8,False),
                                         (b"%PDF-a","20",30,False),(b"no pdf",None,10,False),
                                         (b"%PDF-"+b"A"*750000,None,750005,True)]:
            stream=BytesIO(raw)
            stream.headers={} if declared is None else {"Content-Length":declared}
            out=BytesIO()
            self.assertEqual(library.copy_pdf(stream,out,limit),good)
            self.assertLessEqual(len(out.getvalue()),limit)
            if good:
                self.assertEqual(out.read(),raw)

    def test_short_abstract_reuses_only_the_indexed_opening_of_the_same_document(self):
        ident="a"*24
        report={"id":ident,"url":"https://pdf.dfcfw.com/pdf/source.pdf","date":"2026-12-10",
                "source_abstract":"","title":"研究报告","broker":"机构"}
        text="报告可核实的经营数据。"*15
        with TemporaryDirectory() as folder:
            root=Path(folder)
            path=root/"research-reports/evidence"/(ident+".json")
            library.publish(path,dict(id=ident,url=report["url"],pages=[
                {"page":1,"text":text},{"page":18,"text":"不属于开头的页码"}]))
            with patch.object(library,"STATE",root), patch.object(library,"pdf_excerpt",side_effect=AssertionError), \
                 patch.object(library,"infer_article",return_value={"summaries":{ident:"按原文总结可核实的经营数据。"}}) as model:
                self.assertEqual(library.cached_excerpt(report),text)
                self.assertFalse(library.cached_excerpt({**report,"url":"https://pdf.dfcfw.com/pdf/different.pdf"}))
                result,_=library.summarize_batch([report],"local-test")
                self.assertEqual(result[ident]["basis"],"pdf_excerpt")
                self.assertEqual(model.call_args.args[0]["digest_articles"][0]["text"],text)

    def test_extended_index_reuses_opening_without_redownload_or_late_page_leak(self):
        ident="a"*24
        report={"id":ident,"url":"https://pdf.dfcfw.com/pdf/source.pdf","date":"2026-12-10",
                "source_abstract":"","title":"研究报告","broker":"机构"}
        text="报告可核实的经营数据。"*15
        pages=[{"page":i,"text":text if i==1 else "风险提示 尾页" if i>12 else "短标题"}
               for i in range(1,261)]
        data=dict(id=ident,url=report["url"],pages=pages[::-1],total_pages=310)
        with TemporaryDirectory() as folder,closing(sqlite3.connect(":memory:")) as db:
            root=Path(folder)
            private=root/"research-reports"
            path=private/"evidence"/(ident+".json")
            library.publish(path,data)
            saved=path.read_bytes()
            db.executescript(library.SCHEMA)
            db.execute("INSERT INTO reports(id,day,payload) VALUES(?,?,?)",(ident,report["date"],json.dumps(report)))
            with patch.object(library,"STATE",root),patch.object(library,"pdf_text",side_effect=AssertionError), \
                 patch.object(library,"infer_article",return_value={"summaries":{ident:"按原文总结可核实的经营数据。"}}) as model:
                self.assertEqual(library.cached_pages(report),pages[:60])
                library.prepare_evidence(db,private,ident)
                self.assertEqual(path.read_bytes(),saved)
                result,_=library.summarize_batch([report],"local-test")
                self.assertEqual(result[ident]["basis"],"pdf_excerpt")
                self.assertEqual(model.call_args.args[0]["digest_articles"][0]["text"],text)
                self.assertFalse(library.cached_pages({**report,"_revised":True}))
                library.publish(path,{**data,"version":library.evidence_version(report)})
                self.assertEqual(library.cached_pages({**report,"_revised":True}),pages[:60])
                self.assertFalse(library.cached_pages({**report,"title":"修订标题"}))

    def test_extended_index_validates_the_whole_document_before_slicing(self):
        ident="b"*24
        report={"id":ident,"url":"https://pdf.dfcfw.com/pdf/source.pdf"}
        front={"page":1,"text":"有效首页"}
        tail={"page":68,"text":"有效尾页"}
        with TemporaryDirectory() as folder:
            root=Path(folder)
            path=root/"evidence"/(ident+".json")
            def read(pages,total=301):
                library.publish(path,dict(**report,pages=pages,total_pages=total))
                return library.cached_pages(report,root)
            self.assertEqual(read([tail,front]),[front])
            self.assertFalse(read([tail]))
            self.assertFalse(read([front,tail],67))
            self.assertFalse(read([front,tail,tail]))
            self.assertFalse(read([front,{**tail,"page":261}]))
            self.assertFalse(read([front,{**tail,"text":None}]))
            self.assertFalse(read([front,{**tail,"page":True}]))
            self.assertFalse(read([front,{**tail,"text":"x"*2000000}]))

    def test_completed_batch_is_visible_before_slow_sibling_without_republishing_all_pages(self):
        from threading import Event
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            out = Path(folder)
            library.collect(db,lambda _:[{"trade_date":"20261211","title":f"机构研究{i}"} for i in range(2)],
                            date(2026,12,10),date(2026,12,11))
            library.publish_index(db,out,include_pages=True)
            first, second = [ident for ident, in db.execute("SELECT id FROM reports ORDER BY id")]
            released=Event()
            calls=[]
            original_publish=library.publish
            def infer(batch,key,pause):
                ident=batch[0]["id"]
                if ident==first:
                    self.assertTrue(released.wait(timeout=3), "fast batch was held behind the slow job")
                return {ident:{"text":ident,"basis":"pdf_excerpt"}},900
            def record(path,payload):
                original_publish(path,payload)
                calls.append(path.name)
                if path.name=="index.json" and payload["summarized_count"]==1:
                    self.assertTrue(json.loads((out/"items"/(second+".json")).read_bytes())["summary"])
                    released.set()
            with patch.object(library,"BATCH_SIZE",1), patch.object(library,"summarize_batch",side_effect=infer), \
                    patch.object(library,"publish",side_effect=record):
                library.drain(db,out,"test")
            self.assertEqual(calls,[second+".json","index.json",first+".json","index.json"])
            self.assertEqual(json.loads((out/"index.json").read_bytes())["summarized_count"],2)

    def test_due_older_report_gets_one_place_preserving_new_priority_and_splits(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            db.executemany("insert into reports values(?,?,?,?,?)",[
                ("backoff","2026-10-31","{}",None,150),("complete","2026-11-01","{}","done",0),
                ("older","2026-11-03","{}",None,0),("late","2026-11-04","{}",None,0),
                *((str(i),"2026-12-11","{}",None,0) for i in range(6))])
            self.assertEqual([r[0] for r in library.waiting_reports(db,100,4)],["0","1","2","older"])
            self.assertEqual([r[0] for r in library.waiting_reports(db,100,2)],["0","1"])
            self.assertEqual(library.waiting_reports(db,150,4)[-1][0],"backoff")
            db.execute("insert into report_splits values('4','group',20)")
            self.assertEqual([r[0] for r in library.waiting_reports(db,100,4)],["4"])

    def test_one_slot_preserves_remaining_catalog(self):
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            rows = [{"trade_date":"20261211","title":"研报"+str(i),"abstr":"公开材料"*55} for i in range(16)]
            library.collect(db,lambda _:rows,date(2026,12,10),date(2026,12,11))
            with patch.object(library,"summarize_batch",return_value=({},900)) as model:
                library.drain(db,Path(folder),"stub",max_batches=1)
            self.assertEqual(model.call_count,1)
            self.assertEqual(db.execute("select count(*) from reports where retry_at=0").fetchone()[0],12)

    def test_quota_does_not_reschedule_the_entire_catalog(self):
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            rows = [{"trade_date":"20261211","title":"报告"+str(i),"abstr":"公开材料"*55} for i in range(16)]
            library.collect(db,lambda _:rows,date(2026,12,10),date(2026,12,11))
            with patch.object(library,"BATCH_SIZE",2), patch.object(library,"infer_article",
                    side_effect=library.ModelFailure("shared_model_cooldown",300)) as model:
                library.drain(db,Path(folder),"stub")
            self.assertLessEqual(model.call_count,3)
            self.assertEqual(db.execute("select count(*) from reports where retry_at=0").fetchone()[0],10)
            self.assertEqual(db.execute("select count(summary) from reports").fetchone()[0],0)

    def test_catalog_correction_during_inference_rejects_stale_result_and_stale_failure(self):
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            exists={"id":"a","title":"原报告"}
            updated={**exists,"title":"报告更正"}
            with db:
                db.execute("INSERT INTO reports(id,day,payload) VALUES (?,?,?)",("a","2026-12-11",library.encode(updated)))
            for result in [{"a":{"text":"旧报告摘要"}},{}]:
                self.assertEqual(library.store_completed(db,Path(folder),[exists],{"a":library.encode(exists)},result,42),[])
                self.assertEqual(db.execute("SELECT summary,retry_at FROM reports").fetchone(),(None,0))

    def test_scheduled_split_survives_restarts_and_uses_one_completion_per_run(self):
        calls=[]
        def infer(article, config, key, *, prompt, stage, validator):
            ids=[r["id"] for r in article["digest_articles"]]
            calls.append(ids)
            if len(ids)>2:
                raise library.ModelFailure("incomplete_response",60)
            return validator({"items":[{"id":ident,"summary":"根据原文提炼研报摘要。"} for ident in ids]})
        with TemporaryDirectory() as folder,patch.object(library,"infer_article",side_effect=infer):
            path=Path(folder)
            rows=[{"trade_date":"20261211","title":"分批报告"+str(i),"abstr":"可靠摘要"*50} for i in range(8)]
            for turn in range(3):
                with closing(sqlite3.connect(path/"test.db")) as db:
                    db.executescript(library.SCHEMA)
                    library.collect(db,lambda _:rows,date(2026,12,11),date(2026,12,11))
                    library.drain(db,path,"test",max_batches=1)
                    self.assertEqual(len(calls),turn+1)
                    self.assertEqual(db.execute("SELECT count(summary) FROM reports").fetchone()[0],turn*2)
                    self.assertEqual(db.execute("SELECT count(*) FROM report_splits").fetchone()[0],4-turn*2)
            self.assertEqual(list(map(len,calls)),[4,2,2])
            self.assertCountEqual(calls[1]+calls[2],calls[0])

    def test_report_revision_retains_valid_metadata_but_never_attributes_old_summary_to_new_text(self):
        source={"trade_date":"20261211","title":"行业周报","abstr":"本期公开资料","url":"https://pdf.dfcfw.com/pdf/one.pdf"}
        with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
            db.executescript(library.SCHEMA)
            def collect(row):
                return library.collect(db,lambda _:[row],date(2026,12,11),date(2026,12,11))["changed"]
            self.assertEqual(collect(source),1)
            ident=db.execute("SELECT id FROM reports").fetchone()[0]
            with db:
                db.execute("UPDATE reports SET summary=?,retry_at=500",(library.encode({"text":"此前的研报摘要。"}),))
                db.execute("INSERT INTO report_splits VALUES(?,?,?)",(ident,"a",0))
            self.assertEqual(collect({**source,"abstr":""}),0)
            self.assertEqual(collect({**source,"author":"补齐作者"}),1)
            self.assertIn("此前",db.execute("SELECT summary FROM reports").fetchone()[0])
            self.assertEqual(collect({**source,"abstr":"更正后的资料"}),1)
            self.assertEqual(db.execute("SELECT summary,retry_at FROM reports").fetchone(),(None,0))
            self.assertFalse(db.execute("SELECT 1 FROM report_splits").fetchone())
            self.assertIn("此前",db.execute("SELECT summary FROM report_revisions").fetchone()[0])
            library.publish_index(db,Path(folder),include_pages=True)
            item=json.loads((Path(folder)/"items"/(ident+".json")).read_bytes())
            self.assertIsNone(item["summary"])
            self.assertNotIn("此前",str(item))

    def test_truncated_model_output_retries_as_smaller_medium_batches(self):
        batch = [
            {"id":"a","title":"研报甲","broker":"机构甲","date":"2026-11-20",
             "source_abstract":"可靠券商原摘要"*40,"url":"https://pdf.dfcfw.com/pdf/one.pdf"},
            {"id":"b","title":"研报乙","broker":"机构乙","date":"2026-11-21",
             "source_abstract":"","url":"https://pdf.dfcfw.com/pdf/two.pdf"},
        ]
        def infer(article, config, key, *, prompt, stage, validator):
            self.assertEqual(DEFAULT_EFFORT[stage],"medium")
            self.assertEqual(config["reasoning_effort"],"medium")
            inputs=article["digest_articles"]
            if len(inputs)==2:
                raise library.ModelFailure("incomplete_response",1800)
            return validator({"items":[{"id":inputs[0]["id"],"summary":"根据实质材料整理完整摘要。"}]})
        with patch.object(library,"infer_article",side_effect=infer) as model, \
             patch.object(library,"pdf_excerpt",return_value="已从研报正文读取材料。") as fetch:
            results,_=library.summarize_batch(batch,"test-key")
        self.assertEqual(model.call_count,3)
        fetch.assert_called_once()
        self.assertEqual(results["a"]["basis"],"source_abstract")
        self.assertEqual(results["b"]["basis"],"pdf_excerpt")


if __name__ == "__main__":
    unittest.main()
