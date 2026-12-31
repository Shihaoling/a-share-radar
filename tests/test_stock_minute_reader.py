from pathlib import Path
import hashlib
import shutil
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]


class MinuteReader(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"),"requires node")
    def test_verified_times_and_cancelled_requests(self):
        test=r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
const src=fs.readFileSync('web/asset/minute-replay.js');
const {dates,minuteChart,controls}=await import('data:text/javascript;base64,'+src.toString('base64'));
const code='000001.SZ',day='2026-12-31',d2='2026-12-30';
const head={schema_version:1,source:'stock_minute_close',code,sessions:[day,d2]};
const data={...head,day,status:'verified',previous_close:7.93,opening:7.91,close:8,prices:Array(240).fill(8)};
assert.deepEqual(dates(head,code),[day,d2]);
const bj={...data,code:'920000.BJ',close_source:'session_observation',close_at:day+'T15:00:00+08:00'};
assert.match(minuteChart(bj,bj.code,day).intraday.basis_label,/15:00 取自当日/);
for(const bad of [{close_source:'previous'},{close_at:d2+'T15:00:00+08:00'},{close_at:day+'T14:59:00+08:00'},{code}])
  assert.throws(()=>minuteChart({...bj,...bad},bad.code||bj.code,day));
for(const sessions of [[day,day],[d2,day],['2026-02-29'],false])
  assert.throws(()=>dates({...head,sessions},code));
const points=minuteChart(data,code,day).intraday.points;
assert.equal(points.length,241);
assert.deepEqual([0,1,120,121,240].map(i=>points[i][0].slice(11,16)),['09:30','09:31','11:30','13:01','15:00']);
assert.equal(minuteChart({...data,opening:null},code,day).intraday.points.length,240);
assert.equal(minuteChart({...data,status:'no_verified_series'},code,day),null);
for(const bad of [{source:'other'},{code:'600519.SH'},{day:'2026-02-31'},{prices:Array(239).fill(8)},
                   {prices:[...Array(239).fill(8),null]},{close:9},{opening:false},{status:'partial'}])
  assert.throws(()=>minuteChart({...data,...bad},code,day));

const ui=()=>({setAttribute(){},replaceChildren(...nodes){this.children=nodes}});
globalThis.document={createElement:ui};
globalThis.Option=class {};
const host=ui(),writes=[],calls=[];
let resolveFirst;
globalThis.fetch=(url,{signal})=>{
  calls.push({url,signal});
  if(!url.includes('&day='))return {ok:true,json:()=>head};
  if(url.endsWith(day))return new Promise(resolve=>resolveFirst=resolve);
  return {ok:true,json:()=>({...data,day:d2})};
};
const instance=controls(host,code,(d,n,t)=>{if(d)writes.push([d.intraday.day,t])},()=>null);
const inflight=instance.open(day,'11:29');
await new Promise(resolve=>setTimeout(resolve,1));
await instance.open(d2,'10:31');
assert.equal(calls[1].signal.aborted,true);
resolveFirst({ok:true,json:()=>data});await inflight;
assert.deepEqual(writes,[[d2,'10:31']]);
await instance.open(d2,'11:21');
assert.equal(calls.length,3);
assert.deepEqual(writes.at(-1),[d2,'11:21']);
instance.stop();
"""
        subprocess.run(["node","--input-type=module","-e",test],cwd=ROOT,check=True,timeout=8)

    def test_lazy_module_and_versions(self):
        asset=ROOT/"web"/"asset"
        script=(asset/"chart.js").read_text()
        ver=hashlib.sha256((asset/"minute-replay.js").read_bytes()).hexdigest()[:16]
        self.assertIn("import('/asset/minute-replay.js?v="+ver+"')",script)
        self.assertNotIn("minute-replay.js",(asset/"index.html").read_text())
        self.assertNotIn("setInterval(",(asset/"minute-replay.js").read_text())
