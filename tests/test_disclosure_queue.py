"""Check the one-request production configuration across process restarts."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sqlite3
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import announcement_analysis as analysis
import disclosure_queue as queue
from research_assistant_skills import Published
from pipeline.model_plan import DEFERRED

NOW=datetime.fromisoformat("2026-12-13T16:00:00+08:00")
DAY="2026-12-12"


def notice(i,title="会议决议公告"):
    return {"id":str(i),"title":title,"code":f"{600000+i}.SH","name":"样本公司"+str(i),"date":DAY,
            "url":f"https://static.cninfo.com.cn/docs/{i}.pdf"}


class QueueTests(unittest.TestCase):
    def setUp(self):
        work=TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.state=Path(work.name)
        (self.state/"news").mkdir()
        self.path=self.state/"news"/"announcement-analysis.sqlite3"
        self.rows=[notice(i) for i in range(8)]
        self.calls=[]
        self.fetches=[]

    def reader(self,url):
        self.fetches.append(url)
        return "公司披露了会议材料，仅供了解本次程序。"

    def send(self,article,config,key,**kw):
        rows=article["digest_articles"][0]["announcements"]
        self.calls.append([r["id"] for r in rows])
        if len(rows)>4:
            raise analysis.ModelFailure("incomplete_response")
        return {"analysis":{r["id"]:{"summary":"该公司披露会议程序。","basis":"original"} for r in rows}}

    def tick(self,delta=0,model=None,preload=0):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(analysis.SCHEMA)
            return analysis.run(db,{DAY:{"rows":self.rows}},self.state/"out","no-key",
                                NOW+timedelta(minutes=delta),excerpt=self.reader,model=model or self.send,
                                limit=1,preload=preload)

    def test_limited_timer_splits_on_disk_and_reuses_originals(self):
        self.assertEqual([self.tick(t) for t in (0,3,6,9)],[0,4,4,0])
        self.assertEqual(list(map(len,self.calls)),[8,4,4])
        self.assertCountEqual(self.calls[1]+self.calls[2],self.calls[0])
        self.assertEqual(len(self.fetches),8)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select count(*) from disclosure_split").fetchone()[0],0)
            self.assertEqual(db.execute("select count(*) from analysis where basis='original'").fetchone()[0],8)
        self.assertIn("会议材料",queue.published_excerpt(self.state,self.rows[0]))
        self.assertEqual("",queue.published_excerpt(self.state,{**self.rows[0],"title":"更正后的公告"}))
        self.assertNotIn("会议材料",(self.state/"out"/(DAY+".json")).read_text())

    def test_budget_error_never_advances_or_splits_the_batch(self):
        def unavailable(*args,**kw):
            raise analysis.ModelFailure(DEFERRED,60)
        self.assertEqual(self.tick(model=unavailable),0)
        with closing(sqlite3.connect(self.path)) as db:
            for table in ("disclosure_split","analysis","disclosure_turn"):
                self.assertFalse(db.execute("select 1 from "+table).fetchone())
        self.tick(2)
        self.assertEqual(len(self.fetches),8)
        self.assertEqual([len(x) for x in self.calls],[8])

    def test_background_warmup_has_no_model_and_assistant_reads_only_selected_source(self):
        with patch.object(analysis,"infer_article") as no_model,patch.object(analysis,"plan_delay",return_value=55), \
                patch.object(analysis,"batch_work"):
            for t in (1,3,5):
                self.tick(t,model=no_model,preload=4)
            no_model.assert_not_called()
        self.assertEqual(len(self.fetches),8)
        store=Published(NOW,self.state)
        packet={"trade_date":DAY,"announcements":self.rows}
        with patch.object(store,"load",return_value=packet):
            single=store.announcements([],DAY,visible=["0"])
            self.assertIn("会议材料",single.facts["titles"][0]["original_excerpt"])
            multi=store.announcements([],DAY,visible=["0","1"])
            self.assertNotIn("original_excerpt",multi.facts["titles"][0])
            self.rows[0]["code"]="600123.SH"
            changed=store.announcements([],DAY,visible=["0"])
            self.assertNotIn("original_excerpt",changed.facts["titles"][0])
        with closing(sqlite3.connect(self.path)) as db:
            queue.setup(db,"2026-12-13")
        self.assertEqual(queue.published_excerpt(self.state,self.rows[1]),"")

    def test_progress_for_new_regular_material_and_retry_queues(self):
        rows=[notice(i) for i in range(50)]+[notice(50,"关于大股东增持进展的公告"),
             notice(51,"关于增持的法律意见书"),notice(52,"关于重大资产重组最新进展")]
        stamp=NOW.timestamp()
        ledger={"32":(None,1,stamp-1),"21":("original",1,stamp-1),"30":("title",2,stamp+60)}
        with closing(sqlite3.connect(":memory:")) as db:
            queue.setup(db,DAY)
            batches=queue.batches(db,rows,ledger,stamp,4,8)
            self.assertIn("50",[r["id"] for r in batches[0]])
            self.assertIn("52",[r["id"] for r in batches[0]])
            self.assertNotIn("51",[r["id"] for r in batches[0]])
            self.assertEqual(batches[1][0]["id"],"6")
            self.assertEqual([r["id"] for r in batches[3]],["32"])
            ids=[r["id"] for batch in batches for r in batch]
            self.assertEqual(len(set(ids)),len(ids))
            self.assertFalse(set(ids)&{"21","30"})

    def test_duplicate_results_and_strong_title_only_evidence_do_not_publish(self):
        example={"id":"a","text":"例行审议，尚未形成决议。","title":"公司披露回购事项的相关公告"}
        item={"id":"a","summary":"回购事项尚未形成决议","evidence":example["title"],
              "stock":{"direction":"positive","reason":"未经证实"},"sector":None}
        with self.assertRaises(ValueError):
            analysis.validate({"items":[item]},[example])
        item["stock"]["direction"]="uncertain"
        with self.assertRaises(ValueError):
            analysis.validate({"items":[item,item]},[example])
