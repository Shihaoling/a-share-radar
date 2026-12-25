'use strict';
// Verify the listed directory's one-use opening reads, cache ordering and conditional retry.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const code = fs.readFileSync(require.resolve('../web/funds/fund-cache.js'), 'utf8');
const packet = day => ({generated_at:'2026-12-'+day+'T08:00:00Z', funds:[{code:'510300.SH'}]});
const old = packet(17), fresh = packet(18);
function response(data) {
  return {ok:data !== 503, status:typeof data === 'number' ? data : 200,
    headers:{get:() => null}, json:async() => {
      if (data === 'truncated') throw new SyntaxError();
      return data;
    }};
}
function directory(entries, network = [], cached) {
  const calls = [], shown = [], opening = new Map(Object.entries(entries));
  const store = new Map(cached ? [['listed',{packet:cached,etag:'"local"'}]] : []);
  function read(result) {
    const req = {result};
    queueMicrotask(() => req.onsuccess());
    return req;
  }
  const snapshots = {get:key => read(store.get(key)),put:(value,key) => store.set(key,value)};
  const indexedDB = {open:() => read({transaction:() => ({objectStore:() => snapshots})})};
  const window = {GuanlanFirstRead:{take(file) {
    if (!opening.has(file)) return null;
    const data = opening.get(file);
    opening.delete(file);
    return Promise.resolve(data === null ? null : response(data));
  }}};
  const fetch = async(url, options) => {
    calls.push({url,headers:options.headers});
    return response(network.shift() ?? 503);
  };
  vm.runInNewContext(code,{window,fetch,indexedDB,AbortSignal,setTimeout,clearTimeout});
  const valid = data => Array.isArray(data.funds);
  const api = window.GuanlanFundCache;
  const load = api.createDirectory({key:'listed',url:'/data/funds.json',valid,active:() => true,
    previewUrl:'/data/funds-preview.json',validPreview:valid,
    show:(packet,preview,cached) => shown.push([packet,preview,cached])});
  return {api,load,calls,shown,store,opening};
}

(async() => {
  const seed = {'funds-preview':old,funds:fresh};
  const first = directory(seed,[304]);
  await Promise.all([first.load(),first.load()]);
  assert.deepEqual(first.shown, [[old,true,false],[fresh,false,false]]);
  assert.equal(first.calls.length,0);
  assert.equal(first.opening.size,0);
  await first.load();
  assert.equal(first.calls.length,1);
  assert.equal(first.shown.length,2);

  for (const fault of [null,503,'truncated',{funds:[]},{generated_at:fresh.generated_at}]) {
    const retry = directory({...seed,funds:fault},[fresh]);
    await retry.load();
    assert.deepEqual(retry.calls.map(r=>r.url),['/data/funds.json']);
    assert.equal(retry.shown.at(-1)[0],fresh);
  }
  const older = directory({funds:old},[304],fresh);
  await older.load();
  assert.deepEqual(older.shown,[[fresh,false,true]]);
  assert.equal(older.calls[0].headers['If-None-Match'],'"local"');
  assert.equal(older.store.get('listed').packet,fresh);

  const delayed = directory({'funds-preview':fresh,funds:old},[503,304,fresh]);
  await assert.rejects(delayed.load());
  assert.deepEqual(delayed.shown,[[fresh,true,false]]);
  await delayed.load();
  assert.deepEqual(delayed.shown.at(-1),[fresh,false,false]);

  const other = directory(seed,[fresh]);
  await other.api.request('otc','/data/otc-funds.json',null,()=>true);
  assert.equal(other.opening.size,2);

  const compact = {kind:'listed_columns_v1', count:2, width:4,
    meta:{schema_version:1, generated_at:fresh.generated_at},
    columns:{code:['510300.SH','159593.SZ'],name:['沪深300','中证A50'],
      tags:{values:[[{type:'index'}]],ids:[0,0]},optional:{values:[null],ids:[0,-1]}}};
  const packed = directory({...seed,funds:compact},[304,{status:'refreshing'},fresh]);
  await packed.load();
  const data = packed.shown.at(-1)[0];
  assert.equal(packed.calls.length,0);
  assert.equal(data.funds[0].optional,null);
  assert.equal(Object.hasOwn(data.funds[1],'optional'),false);
  assert.equal(data.funds[1].name,'中证A50');
  data.funds[0].tags[0].type='changed';
  assert.equal(data.funds[1].tags[0].type,'index');
  const previous = packed.store.get('listed');
  previous.etag = '"columns-v1"';
  await packed.load();
  await packed.load();
  assert.deepEqual(packed.calls.map(r=>r.url),['/data/funds-list.json','/data/funds-list.json','/data/funds.json']);
  assert.equal(packed.calls[0].headers['If-None-Match'],previous.etag);
  assert.equal(Object.keys(packed.calls.at(-1).headers).length,0);

  for (const problem of [{count:0},{count:60000},{count:1.5},{width:5},
    {meta:{...compact.meta, funds:[]}}, {meta:{...compact.meta, schema_version:2}},
    ...[{name:['A']},{code:[null,'159593.SZ']},{name:['A',' ']},
        {tags:{ids:[2,0],values:[1]}},{tags:{ids:[0,'0'],values:[1]}},
        {tags:{ids:[0],values:[]}},{tags:{ids:[0,0],values:{}}},
        {optional:null},{constructor:[1,2]},{['__proto__']:[1,2]}].map(x => {
      const columns = {...compact.columns,...x};
      return {columns, width:Object.keys(columns).length};
    })]) {
    const broken = directory({...seed,funds:{...compact,...problem}},[fresh]);
    await broken.load();
    assert.deepEqual(broken.calls.map(r=>r.url),['/data/funds.json']);
    assert.equal(broken.shown.at(-1)[0],fresh);
  }

  // Optionally compare every row and nested field in a real captured public pair.
  if (process.argv[2] && process.argv[3]) {
    const canonical = JSON.parse(fs.readFileSync(process.argv[2]));
    const packet = JSON.parse(fs.readFileSync(process.argv[3]));
    assert.equal(packet.kind,'listed_columns_v1');
    const check = directory({funds:packet});
    const result = await check.api.request('listed','/data/funds.json',null,()=>true);
    assert.deepEqual(JSON.parse(JSON.stringify(result.packet)),canonical);
    assert.equal(check.calls.length,0);
    console.log('Field parity for',canonical.funds.length,'exchange funds and complete metadata');
  }
  console.log('Listed warmup, single delivery, cache age, retry and OTC isolation passed');
})().catch(error => {console.error(error);process.exitCode=1;});
