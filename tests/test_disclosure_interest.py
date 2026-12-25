from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from disclosure_interest import project, publish
from document_queue import interests
from request_usage import write_snapshot


class PublicCodesOnly(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.when=1797690660

    def put(self,path,sql,data):
        file=self.root/path
        file.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(file)) as db,db:
            db.execute(sql)
            table=sql.split("(",1)[0].split()[-1]
            db.executemany(f"INSERT INTO {table} VALUES("+",".join("?" for _ in data[0])+")",data)

    def test_only_shared_public_codes_and_canonical_names_reach_the_worker(self):
        self.put("account/accounts.sqlite3",
            "CREATE TABLE favorites(kind TEXT,code TEXT,name TEXT,uid TEXT,saved_at INTEGER)",[
                ("sector","881123.TI","冒充标签","example-user",4),
                ("stock","123456.SZ","自定义","user-two",2),
                ("stock","123456.SZ","自定义","user-three",1),
                ("stock","600003.SH","新选择","user-four",5),
                ("stock","123456.SZ?x","URL","user-five",9)])
        self.put("asset-research/research.sqlite3",
                 "CREATE TABLE assets(kind TEXT,code TEXT,name TEXT)",[
                     ("sector","881123.TI","半导体"),("stock","881123.TI","伪造")])
        at=self.when
        self.put("visitors/visits.sqlite3","CREATE TABLE visits(epoch INTEGER,status INTEGER,path TEXT,ip TEXT)",[
              (at-4000,200,"/data/reports/items/"+"a"*24+".json","x"),
              (at-123,304,"/data/reports/guides/"+"b"*24+".json","y"),
              (at-100,200,"/data/reports/items/"+"b"*24+".json","z"),
              (at-49,404,"/data/reports/items/"+"c"*24+".json","w"),
              (at+19,200,"/data/reports/items/"+"d"*24+".json","u"),
              (at-5,200,"/data/reports/items/../../tmp.json","v")])
        self.assertTrue(publish(self.root,at,write_snapshot))
        path=self.root/"request-usage/disclosure-interest.json"
        self.assertEqual(json.loads(path.read_text()),dict(updated_at=at,stocks=["123456.SZ","600003.SH"],
                         sectors=["881123.TI"],sector_names=["半导体"],reports=["b"*24]))
        self.assertEqual(path.stat().st_mode & 0o077,0)
        self.assertEqual(interests(self.root,at).rank(dict(sectors=["半导体"])),2)
        self.assertEqual(interests(self.root,at).rank(dict(id="b"*24)),0)
        self.assertFalse(interests(self.root,at+86401))

    def test_unavailable_inputs_neither_block_nor_create_private_databases(self):
        self.assertEqual(project(self.root,99),dict(updated_at=99,stocks=[],sectors=[],sector_names=[],reports=[]))
        self.assertEqual(list(self.root.iterdir()),[])
        def blocked(*args):
            raise OSError
        self.assertFalse(publish(self.root,99,blocked))
