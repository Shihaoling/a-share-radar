"""Admin coverage is based on actual articles, not API requests or clipped lists."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[1]/"deploy/tencent-preview"
with patch.object(sys,"path",[str(DEPLOY),*sys.path]):
    from model_progress import model_progress
    from request_usage import publish_sources


class ProgressTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        self.pub = self.state/"quote-output"
        self.day = "2026-12-13"

    def database(self, name, sql):
        path = self.state/name
        path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript(sql)
            db.commit()
        return path

    def put(self, name, **data):
        path = self.pub/(name+".json")
        path.parent.mkdir(parents=True,exist_ok=True)
        temp = path.with_suffix(".pending")
        temp.write_text(json.dumps(data),encoding="utf8")
        temp.replace(path)
        return path

    def read(self):
        return model_progress(self.state,self.day)

    def test_counts_and_privacy(self):
        self.database("news/news.sqlite3", """
            CREATE TABLE articles(id TEXT PRIMARY KEY,day TEXT,analyzed INTEGER);
            CREATE TABLE news_singles(id TEXT PRIMARY KEY);
            CREATE TABLE digests(day TEXT PRIMARY KEY,payload TEXT);
            INSERT INTO articles VALUES('secret1','2026-12-13',1),('secret2','2026-12-13',0),('secret3','2026-12-12',0);
            INSERT INTO news_singles VALUES('secret1'),('secret2'),('secret3');
            INSERT INTO digests VALUES('2026-12-13','{"article_count":2,"fulltext_source_count":1,"summary":"secret"}');
        """)
        self.database("research-reports/reports.sqlite3","""
            CREATE TABLE reports(day TEXT,summary TEXT);
            INSERT INTO reports VALUES('2026-12-12','secret'),('2026-12-13',null),('2026-12-09','');
        """)
        data=self.read()
        self.assertEqual(data["news"],dict(day=self.day,ready=1,total=2,included=2,originals=1,singles=1))
        self.assertEqual(data["reports"],dict(total=3,ready=1,start="2026-12-09",through=self.day))
        spans=data["report_dates"]
        self.assertEqual(spans["all"]["oldest"],"2026-12-09")
        self.assertEqual((spans["today"]["total"],spans["today"]["ready"]),(1,0))
        self.assertEqual((spans["week"]["total"],spans["week"]["ready"]),(3,1))
        self.assertEqual(spans["latest"]["through"],self.day)
        self.assertIsNone(spans["yesterday"]["oldest"])
        self.assertNotIn("secret",json.dumps(data))
        publish_sources(self.state,dict(as_of=self.day,sources=[],minimax=dict(progress=data)))
        output=json.loads((self.state/"request-usage/connected-sources.json").read_text())
        self.assertEqual(set(output),{"as_of","sources","schema_version"})

    def test_delays_are_matched_by_article_and_reject_missing_and_wrong_offsets(self):
        path=self.database("news/news.sqlite3", """
            CREATE TABLE articles(id INTEGER PRIMARY KEY,day TEXT,payload TEXT);
            INSERT INTO articles(day,payload) VALUES('2026-12-13','{');
        """)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            def add(published,received,source="stock_api:cls",day=self.day):
                item=dict(source_id=source,published_at=published,first_seen_at=received,
                          fetched_at="2026-12-13T21:00:00+08:00",title="secret")
                db.execute("INSERT INTO articles(day,payload) VALUES(?,?)",(day,json.dumps(item)))
            add("2026-12-13T09:20:00+00:00","2026-12-13T18:00:19+08:00")
            add("2026-12-13T08:00:00+08:00","2026-12-13T19:02:04+08:00")
            add("2026-12-13T18:31:00+08:00","2026-12-13T18:01:00+08:00")
            add("2026-12-12T23:59:00+08:00","2026-12-13T19:02:00+08:00")
            add("2026-12-13T20:00:00+08:00","2026-12-13T20:02:00+08:00","secret")
            add("2026-12-13T09:00:00",None)
            add("2026-12-13T09:00:00","2026-12-13T09:01:00")
            db.commit()
            first=self.read()
            delay,=first["news_delays"]
            self.assertEqual(delay["published"],"2026-12-13T17:20:00+08:00")
            self.assertEqual(delay["received"],"2026-12-13T18:00:19+08:00")
            self.assertEqual((delay["samples"],delay["latest"],delay["p90"]),(2,2419,39724))
            self.assertNotIn("secret",json.dumps(first))
            add("2026-12-13T19:31:00+08:00","2026-12-13T19:31:00+08:00")
            db.commit()
            updated,=self.read()["news_delays"]
            self.assertEqual((updated["samples"],updated["latest"],updated["median"]),(3,0,2419))
            self.assertEqual(delay["samples"],2)

    def test_invalid_and_error_poll_receipts(self):
        self.database("news/news.sqlite3", """
            CREATE TABLE checkpoints(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO checkpoints VALUES('poll_receipt:cls','{"checked":"2026-12-13T09:25:01+08:00","valid":0,"state":"error","added":0,"body":"secret"}'),
             ('poll_receipt:10jqka','{"checked":"2026-12-13T08:00:00+08:00","valid":-1,"state":"ok","added":2}'),
             ('poll_receipt:sina','{"checked":"2026-12-13T08:00:00+08:00","valid":3,"state":"ok","added":2,"latest":"2026-12-13T08:30:00+08:00"}'),
             ('poll_receipt:wallstreetcn','invalid');
        """)
        data=self.read()
        self.assertNotIn("secret",json.dumps(data))
        receipt,=data["news_polls"]
        self.assertEqual((receipt["state"],receipt["source"],receipt["latest"]),("error","财联社",None))

    def test_publication_versions_ids_and_basis(self):
        day="2026-12-12"
        current=[dict(date=day,id=i) for i in ("secret","2","3","3")]
        self.put("company-announcements",source="tencent_announcements",trade_date=day,announcements=current,
                 collection_complete=True,digest=dict(date=day,input_count=2))
        self.put("company-announcements-week",source="tencent_announcements_week",week_start="2026-12-07",
                 through=self.day,announcements=current+[dict(date="2026-12-11",id="4")])
        def put(items,d=day):
            return self.put("announcement-analysis/"+day,source="announcement_analysis",date=d,items=items)
        self.assertEqual(self.read()["week"]["ready"],0)
        items={i:dict(basis=b,summary="secret") for i,b in (("secret","title"),("2","original"),("extra","title"))}
        put(items)
        data=self.read()
        self.assertEqual(data["announcements"],dict(start=day,through=day,total=3,ready=2,originals=1,
                                                    title=1,sample=2,complete=True))
        self.assertEqual(data["week"]["total"],4)
        self.assertEqual(data["week"]["oldest"],"2026-12-11")
        self.assertEqual(data["week"]["ready"],2)
        self.assertNotIn("secret",json.dumps(data))
        put(dict(items,secret=dict(basis="original",summary="new")))
        self.assertEqual(self.read()["week"]["originals"],2)
        self.assertNotIn("week",model_progress(self.state,"2026-12-14"))
        put(items,"2026-12-11")
        self.assertNotIn("week",self.read())
        put(items).write_text("{")
        self.assertNotIn("announcements",self.read())

    def test_missing_or_invalid_sources_and_zero(self):
        self.assertEqual(self.read(),{})
        self.assertFalse(list(self.state.iterdir()))
        self.put("company-announcements",source="tencent_announcements",trade_date=self.day,
                 announcements=[dict(id="123",date="../../no")])
        self.database("news/news.sqlite3","""
            CREATE TABLE articles(id TEXT PRIMARY KEY,day TEXT,analyzed INTEGER);
            CREATE TABLE news_singles(id TEXT PRIMARY KEY);
            CREATE TABLE digests(day TEXT PRIMARY KEY,payload TEXT);
            INSERT INTO digests VALUES('2026-12-13','{"article_count":13}');
        """)
        result=self.read()
        self.assertEqual(set(result),{"news"})
        self.assertEqual(result["news"]["total"],0)
        self.assertNotIn("included",result["news"])


if __name__=="__main__":
    unittest.main()
