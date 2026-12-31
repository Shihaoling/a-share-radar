"""No model, credential or external download is necessary for the page index tests."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import report_page_index as index
from research_report_library import SCHEMA


class ReportPageIndexTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.private=root/"private"
        self.out=root/"public"
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.now=datetime.fromisoformat("2026-12-12T20:00:00+08:00")
        self.fetched=[]

    def insert(self,n,day="2026-12-10",summary=None,url=None):
        ident=f"{n:024x}"
        report={"id":ident,"date":day,"url":url or f"https://pdf.dfcfw.com/pdf/source{n}.pdf",
                "source_abstract":"private text from the upstream feed"}
        self.db.execute("INSERT INTO reports(id,day,payload,summary) VALUES(?,?,?,?)",
                        (ident, day, json.dumps(report),summary))
        return report

    def fake(self,url,**kwargs):
        self.fetched.append(url)
        self.assertEqual(kwargs["page_limit"],60)
        return [{"page":1,"text":"目录 风险提示......7"},
                {"page":3,"text":"核心观点 公司营业收入提高。内部材料。"},
                {"page":7,"text":"风险 提 示 及盈利预测。"}],18

    def refresh(self,now=None,limit=6,seconds=8,**kwargs):
        kwargs.setdefault("fetch",self.fake)
        return index.refresh(self.db,self.private,self.out,now or self.now,limit=limit,seconds=seconds,**kwargs)

    def test_private_pages_and_public_topics_are_separate_and_reused(self):
        report=self.insert(1)
        summary=self.refresh()
        self.assertEqual((summary["state"],summary["indexed"],summary["incomplete"],summary["pages"]),("ready",1,1,3))
        guide=self.out/"guides"/(report["id"]+".json")
        data=index.read_object(guide)
        self.assertEqual({r["key"]:r["page"] for r in data["topics"]},
                         {"overview":3,"accounts":3,"outlook":7,"risks":7})
        self.assertNotRegex(guide.read_text(),"source_abstract|private|内部|http|text")
        self.assertIn("内部", (self.private/"evidence"/guide.name).read_text())
        before=index.version(guide)
        self.assertEqual(self.refresh()["attempted"],0)
        self.assertEqual(before,index.version(guide))
        self.assertEqual(self.fetched,[report["url"]])
        guide.unlink()
        self.assertEqual(self.refresh(limit=0)["indexed"],1)
        self.assertEqual(data,index.read_object(guide))

    def test_related_pages_are_number_only_bounded_and_exclude_contents(self):
        report=self.insert(9)
        original=dict(id=report["id"],url=report["url"],total_pages=9,pages=[
            {"page":1,"text":"目录 研发投入......2 海外市场......4"},
            {"page":2,"text":"营业收入和研发投入。内部表格。"},
            {"page":3,"text":"研发费用和临床试验"},
            {"page":4,"text":"营业收入和海外市场"},
            {"page":5,"text":"研发管线"},
            {"page":6,"text":"研发费用"},
            {"page":9,"text":"监管政策与自由现金流"}])
        result=index.page_directory(report,original)
        self.assertEqual(result["topics"],[dict(key="accounts",page=2)])
        self.assertEqual(result["related"],dict(accounts=[4],rnd=[2,3,5],overseas=[4],rules=[9],cash=[9]))
        self.assertNotRegex(json.dumps(result,ensure_ascii=False),"内部|报告|现金流|http|text|研发")
        self.assertIsNone(index.page_directory(report,dict(original,pages=[{"page":2,"text":""},*original["pages"]])))

    def test_upgrade_is_local_idempotent_and_preserves_missing_document_backoff(self):
        report=self.insert(8)
        def evidence(url,**kwargs):
            return [{"page":1,"text":"行业现状"},{"page":2,"text":"在手订单和产能利用率"}],2
        self.refresh(fetch=evidence)
        dest=self.out/"guides"/(report["id"]+".json")
        ledger=self.private/"index-ledger.json"
        state=index.read_object(ledger)
        saved=state["entries"][report["id"]]
        saved.pop("guide_revision")
        old=index.read_object(dest)
        old.pop("related")
        dest.write_text(json.dumps(old))
        saved["guide"]=index.version(dest)
        ledger.write_text(json.dumps(state))
        self.assertEqual(self.refresh(limit=0)["attempted"],0)
        self.assertEqual(index.read_object(dest)["related"],{"capacity":[2]})
        stamp=index.version(dest)
        self.assertEqual(self.refresh()["indexed"],1)
        self.assertEqual(index.version(dest),stamp)
        self.assertFalse(self.fetched)

    def test_failures_back_off_but_can_be_recovered_by_other_writers(self):
        report=self.insert(3)
        self.insert(4)
        def flaky(url,**kwargs):
            if url==report["url"]:
                return [],0
            return self.fake(url,**kwargs)
        result=self.refresh(fetch=flaky)
        self.assertEqual((result["attempted"],result["indexed"],result["deferred"]),(2,1,1))
        self.assertEqual(result["state"],"waiting")
        from request_usage import collection_health
        with TemporaryDirectory() as folder:
            receipt=Path(folder)/"research-reports/index-status.json"
            index.publish(receipt,{**result,"source_abstract":"private","url":"internal","password":"secret"})
            data=collection_health(folder)
            self.assertEqual(data[0]["indexed"],1)
            self.assertEqual(data[0]["pages"],3)
            self.assertEqual(data[0]["name"],"研报正文")
            self.assertNotRegex(str(data),"private|internal|secret")
        self.assertEqual(result["retry_at"],"2026-12-12T20:15:00+08:00")
        self.assertEqual(self.refresh(self.now+timedelta(minutes=1))["attempted"],0)
        guide=self.out/"guides"/(report["id"]+".json")
        self.assertEqual(index.read_object(guide)["indexed_pages"],0)
        index.publish(self.private/"evidence"/guide.name,{"id":report["id"],"url":report["url"],
                     "total_pages":1,"pages":[{"page":1,"text":"市场规模及业绩预测"}]})
        result=self.refresh(self.now+timedelta(minutes=2))
        self.assertEqual((result["state"],result["indexed"],result["attempted"]),("ready",2,0))
        self.assertEqual(len(index.read_object(guide)["topics"]),2)

    def test_extend_long_documents_in_idle_budget_only_and_keep_matching_opening(self):
        report=self.insert(1)
        path=self.private/"evidence"/(report["id"]+".json")
        initial=[{"page":p,"text":"第%d页正文"%p} for p in range(1,61)]
        index.publish(path,{"id":report["id"],"url":report["url"],"pages":initial,"total_pages":62})
        self.assertEqual(self.refresh()["pages"],60)
        self.assertEqual(self.refresh(extend=True,limit=0)["attempted"],0)
        def tail(url,**opts):
            self.assertEqual(url,report["url"])
            self.assertEqual(opts["first_page"],60)
            self.assertEqual(opts["page_limit"],62)
            return [initial[-1],{"page":61,"text":"行业现状"},{"page":62,"text":"风险提示"}],62
        result=self.refresh(fetch=tail,extend=True)
        self.assertEqual((result["pages"],result["extended"],result["incomplete"]),(62,1,0))
        self.assertEqual(self.refresh(extend=True)["attempted"],0)
        data=index.read_object(self.out/"guides"/path.name)
        self.assertIn({"key":"risks","page":62},data["topics"])
        self.assertEqual(index.read_object(path)["pages"][:60],initial)

    def test_extension_cannot_splice_another_edition_or_hide_old_pages(self):
        report=self.insert(1)
        path=self.private/"evidence"/(report["id"]+".json")
        initial=[{"page":60,"text":"原始页面"}]
        index.publish(path,{"id":report["id"],"url":report["url"],"pages":initial,"total_pages":65})
        def other_edition(url,**opts):
            return [{"page":60,"text":"不同版本"},{"page":61,"text":"不可拼接"}],65
        result=self.refresh(fetch=other_edition,extend=True)
        self.assertEqual((result["extended"],result["attempted"],result["indexed"]),(0,1,1))
        self.assertEqual(index.read_object(path)["pages"],initial)
        self.assertEqual(self.refresh(extend=True)["attempted"],0)
        self.assertEqual(self.refresh(now=self.now+timedelta(hours=7),fetch=other_edition,extend=True)["attempted"],1)

    def test_invalid_ids_urls_and_pages_cannot_cross_document_boundaries(self):
        report=self.insert(1)
        self.insert(2,url="https://example.invalid/untrusted.pdf")
        self.db.execute("INSERT INTO reports(id,day,payload) VALUES(?,?,?)",("../",report["date"],json.dumps(report)))
        result=self.refresh(limit=0)
        self.assertEqual((result["invalid"],result["remaining"],result["attempted"]),(2,1,0))
        original={**report,"pages":[{"page":1,"text":"风险因素"}],"total_pages":1}
        for override in (dict(url="other"),dict(id="foreign"),dict(total_pages=0),
                         dict(pages=[{"page":2,"text":"a"}]),dict(pages=[{"page":True,"text":"a"}]),
                         dict(pages=original["pages"]*2)):
            self.assertIsNone(index.page_directory(report,{**original,**override}))

    def test_newest_without_summary_first_and_bounded_work(self):
        self.insert(1,"2026-12-12",summary="{}")
        b=self.insert(2,"2026-12-10")
        c=self.insert(3,"2026-12-11")
        result=self.refresh(limit=1)
        self.assertEqual((result["remaining"],result["state"]),(2,"partial"))
        self.assertEqual(self.fetched,[c["url"]])
        clock=iter([0,1,9])
        self.assertEqual(self.refresh(monotonic=lambda:next(clock))["attempted"],1)
        self.assertEqual(self.fetched,[c["url"],b["url"]])
        self.assertEqual(self.refresh()["remaining"],0)
