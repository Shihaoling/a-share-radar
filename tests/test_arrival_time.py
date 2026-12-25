"""Anonymous delivery tests use newly generated records in private temp directories."""
from contextlib import closing
from datetime import datetime,timedelta
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import visitor_stats as stats

ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,12,18,14,5,tzinfo=stats.SHANGHAI)


class ArrivalTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.logs=self.root/"arrivals"
        self.db=self.root/"bins.sqlite3"
        stats.collect_arrivals(self.logs,self.db,NOW)
        self.today=self.logs/"arrival-2026-12-18.bins"

    def rows(self,now=NOW):
        stats.collect_arrivals(self.logs,self.db,now)
        return stats.build_snapshot(self.db,now=now)["arrivals_7d"]

    def test_white_list(self):
        config=(ROOT/"deploy/tencent-preview/nginx.conf").read_text()
        body=config.split("# Begin arrival maps.",1)[1].split("# End arrival maps.",1)[0]
        patterns=re.findall(r'"~\^POST:([^"]+)\$" 1;',body)
        self.assertEqual(len(patterns),3)
        self.assertIn("log_format arrival '$http_x_arrival_time';",body)
        self.assertIn("limit_req_zone $server_name zone=arrival:1m rate=1r/s;",body)
        self.assertNotIn("remote_addr",body)
        rule=re.compile("(?:"+"|".join(patterns)+")")
        for group in ("qi","qo","ni","no","qt","news"):
            for slot in range(1,5):
                for value in ("0","00","1","-1","x","X","1.3","10a","",*map(str,
                        (8,9,10,58,59,60,89,90,99,100,299,300,359,360,599,600,999,1000,7999,8000,8599,8600,8639,8640,9999,10000))):
                    parts=[group,"5","2","12","3"]
                    parts[slot]=value
                    sample=".".join(parts)
                    self.assertEqual(bool(rule.fullmatch(sample)),bool(stats.arrival_bins((sample+"\n").encode())),sample)
        for sample in (b"qi.0.0.0.0",b"qi.1.2.3.4\r\n",b"ni.123.4.5.6.more\n",b"\xff\n",b"2026-12-18\n",
                       b"qo.111.2.1.1\nqi.1.1.1.1\n",b"qi.1.2.3.4?key\n"):
            self.assertIsNone(stats.arrival_bins(sample))
        self.assertIn("visitor if=$record_visit;",config)
        locations=config.split("# Begin arrival locations.",1)[1].split("# End arrival locations.",1)[0]
        self.assertIn("limit_req zone=arrival",locations)
        self.assertLess(locations.index("try_files"),locations.index("return 204;"))
        self.assertNotIn("proxy_pass",locations)
        self.assertNotIn("visitor-access",locations)

    def test_histograms_and_privacy(self):
        self.assertEqual(self.logs.stat().st_mode&0o777,0o700)
        self.today.write_bytes(b"qi.10.3.10.2\n"*4+b"bad\n"+b"ni.x.4.25.2\n"*5+b"ni.204.2.5.2\n")
        groups={group["kind"]:group for group in self.rows()}
        self.assertEqual(self.today.stat().st_mode&0o777,0o600)
        self.assertEqual(groups["quote"]["delivery"],{"n":4})
        self.assertEqual(groups["news"]["source"],{"n":1})
        self.assertEqual(groups["news"]["delivery"],{"n":6,"p50_ms":4000,"p90_ms":4000,"p95_ms":4000})
        self.assertEqual(self.rows(),list(groups.values()))
        with self.today.open("ab") as file:
            file.write(b"qi.55.4.145.4\nni.123.4.12")
        quote=next(row for row in self.rows() if row["kind"]=="quote")
        self.assertEqual((quote["delivery"]["n"],quote["delivery"]["p95_ms"]),(5,5000))
        self.assertEqual(quote["source"]["p50_ms"],10000)
        self.assertEqual(quote["request"]["p95_ms"],1450)
        with self.today.open("ab") as file:
            file.write(b".1\n")
        news=next(row for row in self.rows() if row["kind"]=="news")
        self.assertEqual(news["delivery"]["n"],7)
        self.assertEqual(news["source"],{"n":2})
        with closing(stats.connect(self.db)) as db:
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(arrival_bins)")],
                             ["day","segment","metric","ms","hits"])
            self.assertEqual(db.execute("SELECT count(*) FROM visits").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM overview_times").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_offsets").fetchone()[0],1)
        self.assertNotIn("ni.",json.dumps(news))

    def test_atomic_rollback(self):
        self.today.write_bytes(b"ni.20.3.1.2\n")
        self.rows()
        with closing(stats.connect(self.db)) as db, db:
            db.execute("""CREATE TRIGGER refuse BEFORE INSERT ON arrival_bins WHEN NEW.metric='paint'
                          BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
        with self.today.open("ab") as file:
            file.write(b"ni.21.5.3.4\n")
        with self.assertRaises(sqlite3.IntegrityError):
            self.rows()
        with closing(stats.connect(self.db)) as db, db:
            db.execute("DROP TRIGGER refuse")
        row=self.rows()[0]
        self.assertEqual([row[k]["n"] for k in ("source","request","paint","poll","delivery")],[2]*5)
        self.assertEqual(self.rows()[0],row)
        self.today.write_bytes(b"no.0.0.0.0\n")
        self.assertEqual(self.rows()[0]["delivery"],{"n":1})
        replaced=self.logs/"replacement"
        replaced.write_bytes(b"qo.11.2.3.4\n"*3)
        replaced.replace(self.today)
        self.assertEqual(self.rows()[0]["delivery"],{"n":3})

    def test_rotation_retention_and_date_bounds(self):
        self.today.write_bytes(b"ni.204.2.1.1\n"*5)
        yesterday=self.logs/"arrival-2026-12-17.bins"
        yesterday.write_bytes(b"no.x.1.2.3\n")
        old=self.logs/"arrival-2026-12-16.bins"
        old.touch()
        unrelated=self.logs/"arrival-2026-02-30.bins"
        unrelated.touch()
        tomorrow=self.logs/"arrival-2026-12-19.bins"
        tomorrow.write_bytes(b"qo.1.359.4.2\n")
        self.assertEqual([r["day"] for r in self.rows()],["2026-12-18","2026-12-17"])
        self.assertFalse(old.exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.rows()[0]["source"]["p50_ms"],2040000)
        later=NOW+timedelta(days=1)
        self.assertEqual([r["session"] for r in self.rows(later)],["closed","open","closed"])
        self.assertFalse(yesterday.exists())
        self.assertEqual(self.rows(NOW+timedelta(days=8)),[])
        stats.purge(self.db,now=NOW+timedelta(days=31))
        with closing(stats.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_bins").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_offsets").fetchone()[0],0)

    def test_existing_worker_cli(self):
        today=datetime.now(stats.SHANGHAI).date()
        (self.logs/f"arrival-{today}.bins").write_bytes(b"qi.18.3.12.1\n"*8)
        target=self.root/"snapshot.json"
        args=[sys.executable,"-B",str(stats.__file__),"run","--log",self.root/"no-visitor-log",
              "--arrivals",self.logs,"--offset",self.root/"offset","--snapshot",target,"--db",self.db]
        for _ in range(2):
            subprocess.run(args,capture_output=True,check=True,timeout=10)
            snapshot=json.loads(target.read_text())
            self.assertEqual(snapshot["totals"]["requests_all"],0)
            self.assertEqual(snapshot["arrivals_7d"][0]["delivery"]["n"],8)
            self.assertEqual(target.stat().st_mode&0o777,0o600)

    @unittest.skipUnless(shutil.which("node"),"Node is unavailable")
    def test_foreground_meter(self):
        subprocess.run(["node",str(ROOT/"tests/delivery_meter.js")],check=True,timeout=15,capture_output=True)


if __name__=="__main__":
    unittest.main()
