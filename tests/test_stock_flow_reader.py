from pathlib import Path
import hashlib
import shutil
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]


class StockFlowReader(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "requires Node")
    def test_rows_separate_nets_and_keep_gaps(self):
        test = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
const src=fs.readFileSync('web/asset/stock-flows.js');
const {checkedRows,summarize}=await import('data:text/javascript;base64,'+src.toString('base64'));
const code='600519.SH';
const series=[[10,5,-3],null,[],[3,8,null],[4,4,0]];
const packet={schema_version:1,source:'moneyflow',target_session:'2026-11-06',currency:'CNY',
 columns:['large_buy','large_sell','active_net'],verified:[true,false,true,true,true],
 sessions:['2026-11-02','2026-11-03','2026-11-04','2026-11-05','2026-11-06'],items:{[code]:series}};
const rows=checkedRows(packet,code);
assert.deepEqual(rows.map(r=>r.large),[5,undefined,undefined,-5,0]);
assert.equal(rows[1].status,'当日数据待补');
assert.equal(rows[2].status,'无成交');
const active=summarize(rows,'active',5),large=summarize(rows,'large',5);
assert.equal(active.total,-3);assert.equal(active.missing,2);assert.equal(active.observed,2);
assert.equal(large.total,0);assert.equal(large.observed,3);assert.equal(large.buys,1);
assert.equal(large.quiet,1);assert.equal(large.missing,1);
assert.equal(summarize(rows.slice(1,3),'active',2).total,null);
assert.equal(checkedRows(packet,'600001.SH').length,0);
for(const change of [{currency:'HKD'}, {target_session:'2026-11-05'}, {columns:['foo']},
 {sessions:['2026-02-30',...packet.sessions.slice(1)]}, {verified:[true]}, {source:'other'},
 {items:{[code]:[[1,-1,null],...series.slice(1)]}}, {items:{[code]:[[1,2,false],...series.slice(1)]}},
 {items:{[code]:[[1,2,2**53],...series.slice(1)]}},{items:{[code]:[[1,2,0]]}}])
 assert.throws(()=>checkedRows({...packet,...change},code));
assert.throws(()=>checkedRows(packet,'../600519.SH'));
"""
        subprocess.run(["node","--input-type=module","-e",test],cwd=ROOT,check=True,timeout=12)

    def test_assets_are_versioned_and_lazy(self):
        web=ROOT/"web/asset"
        for name,parent in (("stock-flows.css","stock-flows.js"),("stock-flows.js","research.js")):
            stamp=hashlib.sha256((web/name).read_bytes()).hexdigest()[:16]
            self.assertIn("/asset/"+name+"?v="+stamp,(web/parent).read_text())
            self.assertNotIn(name,(web/"index.html").read_text())
        body=(web/"stock-flows.js").read_text()
        self.assertNotIn("setInterval(",body)
        self.assertNotIn("requestAnimationFrame(",body)
