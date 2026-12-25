'use strict';
const fs = require('fs');
const vm = require('vm');
const assert = require('node:assert/strict');
(async () => {
  const events={}, requests=[];
  const window={setTimeout,addEventListener(name,fn){(events[name]??=new Set()).add(fn);},
    removeEventListener(name,fn){events[name]?.delete(fn);}};
  function fire(name){for (const f of events[name]||[]) f();}
  const fetch = async url => {
    requests.push(url);
    if (url.endsWith('/300.json')) return {ok:false};
    const code=url.endsWith('/835.json')?'000835.OF':'510300.SH';
    const directory={name:'测试',code:url.endsWith('/836.json')?'000835.OF':code};
    return {ok:true,json:async()=>({items:{[code]:{code,kind:'fund',directory}}})};
  };
  vm.runInNewContext(fs.readFileSync('web/valuations/details.js','utf8'),{window,fetch,Intl,AbortSignal,setInterval(){},document:{addEventListener(){}}});
  const {fundCard,detail,fmt}=window.GuanlanValuations;
  for (const key of ['weighted_dv_ttm','holding_dv_ttm','disclosed_yield','benchmark_disclosed_yield']) {
    assert.equal(fmt(3.89441,'%',key),'3.8944 %');
    assert.equal(fmt(3.2,'%',key),'3.2000 %');
    assert.equal(fmt(null,'%',key),'—');
  }
  assert.equal(fmt(3.89441,'%','premium_pct'),'3.89 %');
  assert.equal(fmt(3.89441,'倍','pe_ttm'),'3.89 倍');
  assert.equal(await fundCard('000835.OF',false),null);
  assert.equal(await fundCard('12345.OF',true),null);
  assert.equal(await fundCard('000835.SH/../invalid',false),null);
  assert.equal(requests.length,0);
  const [first,same]=await Promise.all([fundCard('000835.OF',true),detail('fund','000835.OF')]);
  assert.equal(first,same);
  assert.equal(first.directory.code,'000835.OF');
  assert.equal((await fundCard('510300.SH',false)).directory.code,'510300.SH');
  assert.deepEqual(requests,['/data/fund-valuations/835.json','/data/fund-valuations/300.json','/data/fund-valuations/00.json']);
  assert.equal(await fundCard('000836.OF',true),null);
  const pending=fundCard('000837.OF',true);
  fire('pagehide');
  assert.equal(await pending,null);
  assert.equal(requests.at(-1),'/data/fund-valuations/837.json');
  fire('pageshow');
  assert.equal(await fundCard('000837.OF',true),null);
  assert.equal(requests.at(-1),'/data/fund-valuations/37.json');
  assert.equal(fmt(120000000,'人民币元'),'1.2 亿人民币元');
  vm.runInNewContext(fs.readFileSync('web/funds/fund-cache.js','utf8'),{window});
  const loading=[fundCard('000838.OF',true),fundCard('000839.OF',true)];
  assert.equal(events.beforeunload.size,1);
  fire('beforeunload');
  assert.deepEqual(await Promise.all(loading),[null,null]);
  assert.equal(requests.some(url=>/\/(?:38|39)\.json$/.test(url)),false);
  assert.equal(events.beforeunload.size,0);
  fire('pageshow');
  assert.equal(await fundCard('000839.OF',true),null);
  assert.equal(requests.at(-1),'/data/fund-valuations/39.json');
  assert.equal(events.beforeunload.size,0);
  console.log('fund detail routing, cache and legacy fallback OK');
})().catch(err=>{console.error(err);process.exitCode=1;});
