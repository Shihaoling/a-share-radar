'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function verify() {
  const day = '2026-12-01', code = '886033.TI';
  let source = '/data/workspace-liquidity.json', offline=false;
  const urls=[];
  const daily = {volume:{value:120,unit:'股',as_of:day}};
  let data = {items:{['sector:'+code]:daily}}, now = 1, calls = 0;
  const window = {};
  vm.runInNewContext(fs.readFileSync('web/valuations/details.js','utf8'), {
    window, document:{createElement:()=>({textContent:'',replaceChildren(...parts){
      this.textContent=parts.map(n=>n.textContent??n).join('');
    }}),addEventListener(){}}, setInterval(){},
    Date:class extends Date {static now(){return now;}}, AbortSignal:{timeout:()=>null},
    fetch:async url=>{
      urls.push(url);
      if(offline)return {ok:false};
      assert.equal(url,source);calls++;return {ok:true,json:async()=>data};
    }
  });
  const {flowLine,read} = window.GuanlanValuations;
  await read(source);
  const rebuilt=flowLine('sector',code);
  assert.match(rebuilt.textContent,/120 股/);
  assert.equal(calls,1);

  // At expiry the old, dated label occupies its line until the new response arrives.
  now+=190000;
  data={items:{['sector:'+code]:{volume:{...daily.volume,value:260}}}};
  const refreshing=flowLine('sector',code);
  assert.match(refreshing.textContent,/120 股/);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(refreshing.textContent,/260 股/);
  assert.match(flowLine('sector',code).textContent,/260 股/);
  assert.equal(calls,2);
  source='/data/index-liquidity.json';
  data={items:{'index:000001.SH':daily,'index:399001.SZ':{amount:{value:913,unit:'元',as_of:day}}}};
  const tick={provider:'stock_api',quote_timestamp:day+'T14:57:00+08:00',amount:850};
  const waiting=flowLine('index','000001.SH',tick,day);
  const missed=flowLine('index','000688.SH',tick,'2026-12-02');
  const partial=flowLine('index','000300.SH',tick,day);
  assert.equal(waiting.textContent,'成交更新中');
  assert.doesNotMatch(missed.textContent,/850/);
  assert.match(flowLine('index','000001.SH',tick).textContent,/850/);
  await read(source);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(waiting.textContent,'成交 120 股');
  assert.equal(missed.textContent,'成交暂不可用');
  assert.match(partial.textContent,/850.*12-01 14:57/);
  assert.equal(flowLine('index','399001.SZ',tick,day).textContent,'成交额 913 元');
  const same=flowLine('index','000001.SH',null,day);
  assert.equal(same.textContent,'成交 120 股');
  assert.match(same.title,/2026-12-01/);
  const older=flowLine('index','000001.SH',null,'2026-12-02');
  assert.match(older.textContent,/12-01/);
  const tech=flowLine('index','HKTECH',{provider:'tencent',quote_timestamp:day+'T15:40:04+08:00',amount:517},day);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(tech.textContent,/517 港元/);
  const report={complete:true,index_amount:28820000000,date:day};
  const ah=flowLine('index','HKAH',null,day,report);
  const hsi=flowLine('index','HSI',{provider:'tencent',exchange_amount:70000000000},day,report);
  const late=flowLine('index','HKAH',null,'2026-12-02',report);
  assert.equal(ah.textContent,'成交额 288.2 亿港元');
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(hsi.textContent,ah.textContent);
  assert.doesNotMatch(late.textContent,/288/);
  assert.match(ah.title,/指数成分成交额/);

  // The compact rail still identifies estimates and preserves the full time
  // and sample size in the expanded label. A prior day must remain explicit.
  const quoted={...tick,turnover_basis:'成分估算 · 499/500 只'};
  const brief=flowLine('index','399006.SZ',quoted,day,null,true);
  const old=flowLine('index','000001.SH',null,'2026-12-02',null,true);
  const full=flowLine('index','399006.SZ',quoted,day);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(brief.textContent,'估算 499/500 850 元 · 14:57');
  assert.match(brief.title,/成分估算 · 499.500 只.*2026-12-01T14:57/);
  assert.match(old.textContent,/12-01/);
  assert.match(full.textContent,/成分估算.*499.500.*12-01 14:57/);
  offline=true;
  for(const leaving of [true,false]){
    urls.length=0;
    now+=190000;
    window.GuanlanLeaving=()=>leaving;
    flowLine('index','000001.SH',null,day);
    await new Promise(resolve=>setImmediate(resolve));
    const list=['/data/index-liquidity.json'];
    if(!leaving)list.push('/data/valuation-history/liquidity.json');
    assert.deepEqual(urls,list);
  }
}
verify().catch(e=>{console.error(e);process.exitCode=1;});
