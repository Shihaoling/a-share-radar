"""Response-only liquidity fields used on a single sector page."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
from sector_directory import MemberLiquidity
from relay_quotes import publish


class MemberLiquidityChecks(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.file=self.folder/"valuation-history/liquidity.json"
        self.memo=MemberLiquidity(self.folder)
        self.packet={"status":"ready","members":[{"code":"600519.SH"},{"code":"000001.SZ"},{"code":"00700.HK"}]}
        self.body=json.dumps(self.packet).encode()

    def test_compact_fields_are_valid_and_scoped(self):
        first=dict(unit="股",value=12345,as_of="2026-12-30")
        total=dict(unit="元",value=1990,as_of="2026-12-31")
        sample={"volume":first,"amount":total}
        publish(self.file,{"schema_version":1,"items":{
            "stock:600519.SH":{**sample,"volume":dict(first,extra="local")},
            "stock:000001.SZ":{**sample,"volume":dict(first,value=True)},
            "stock:601999.SH":sample,"fund:00700.HK":sample,"stock:00700.HK":sample}})
        answer=json.loads(self.memo.encode(self.packet,self.body))
        self.assertEqual(answer.pop("member_liquidity"),{
            "600519.SH":{"volume":first},"000001.SZ":{"amount":total}})
        self.assertEqual(answer,self.packet)
        self.assertNotIn("member_liquidity",self.packet)

    def test_missing_or_bad_catalog_cannot_break_membership(self):
        self.assertEqual(self.memo.encode(self.packet,self.body),self.body)
        bad=dict(unit="股",value=12,as_of="2026-02-31")
        for packet in ({},None,{"schema_version":1,"items":{"stock:600519.SH":{"volume":bad}}}):
            publish(self.file,packet)
            self.assertEqual(self.memo.encode(self.packet,self.body),self.body)

    def test_cached_snapshot_refreshes_on_atomic_replacement(self):
        def store(n):
            row={"volume":dict(value=n,unit="股",as_of="2026-12-31")}
            publish(self.file,{"schema_version":1,"items":{"stock:600519.SH":row}})
        store(11)
        with patch("public_snapshot_db.reusable_version",side_effect=lambda v:v):
            first=self.memo.current()
            self.assertIs(first,self.memo.current())
            store(22)
            self.assertEqual(self.memo.current()["600519.SH"]["volume"]["value"],22)
