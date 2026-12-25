'use strict';
// Exercise the real directory, cache, composition, and dialog code without a server.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const tick = () => new Promise(resolve => setImmediate(resolve));

class Node {
  children = [];
  dataset = {};
  value = '';
  isConnected = true;
  listeners = {};
  append(...items) { this.children.push(...items); }
  prepend(...items) { this.children.unshift(...items); }
  replaceChildren(...items) { this.children = items; }
  get cells() { return this.children; }
  get firstChild() { return this.children[0]; }
  get lastChild() { return this.children.at(-1); }
  setAttribute(key,val) { this[key] = val; }
  addEventListener(name, cb) { this.listeners[name] = cb; }
  fire(name, extra) { this.listeners[name]?.({target:this, ...extra}); }
  showModal() { this.open = true; }
  close() { this.open = false; this.fire('close'); }
  querySelector() { return this.option ||= new Node(); }
}

function fixture() {
  const rows = ['甲中证500', '甲中证A50', '甲中证A500', ...Array.from({length:31}, (_,i) => '乙指数'+i)]
    .map((name,i) => ({name,code:String(i+1).padStart(6,'0')+'.OF',manager:'甲基金',
      category:'指数',fund_type:'股票型',found_date:'2021-01-01',nav_date:'2026-12-18',
      ann_date:'2026-12-19',nav:i+1,accum_nav:i+3}));
  const n = rows.length;
  const meta = {market:'O', schema_version:1,generated_at:'2026-12-19T21:17:40+08:00',
    catalog_as_of:'2026-12-19T21:17:40+08:00', fund_count:n, nav_count:n, manager_count:1,
    latest_nav_date:'2026-12-18', categories:{'指数':n}, revision:'0123456789abcdef0123'};
  const column = key => [[rows[0][key]],rows.map(()=>0)];
  const index = {...meta, steps:[3,-1,-1,3,...rows.slice(4).map(()=>1)],
    names:['甲中证A500','','500',...rows.slice(3).map(r=>r.name)],
    prefix:[0,6,3,...rows.slice(3).map(()=>0)],
    manager:column('manager'),category:column('category'),nav_date:column('nav_date')};
  const values = {...meta, steps:rows.map(()=>1),found_date:column('found_date'),
    ann_date:column('ann_date'),fund_type:column('fund_type'),nav_date:column('nav_date'),
    nav:rows.map(r=>r.nav),accum_nav:rows.map(r=>r.accum_nav)};
  return {index,values,preview:{...meta,funds:rows.slice(0,1)},full:{...meta,funds:rows}};
}

function setup(query = '', route = '', prior = null,
    {listed = false, card = null, dock = false, observe, blocked, stream = false, slowDisk = false, address, composing = false} = {}) {
  const requests = new Map(), nodes = new Map(), details = [], arrivals = [], stored = [], history = [];
  let release;
  const prefix = listed ? 'funds' : 'otc-funds';
  const get = id => {
    if (!nodes.has(id)) nodes.set(id, new Node());
    return nodes.get(id);
  };
  get('search').value = query;
  if (composing) get('search').dataset.ime = '1';
  const document = {
    isConnected:true,
    documentElement:{classList:{contains:name=>dock && name==='has-research-dock'}},
    createTextNode:textContent=>({textContent}),
    createElement:()=>new Node(),
    getElementById:id=>id==='app' ? {} : null,
    querySelector:id=>get(id.replace(listed?'#fund-':'#otc-', '')),
  };
  const handlers={};
  const routing={state:{anchor:'test'}, replaceState(state,title,url) {
    assert.equal(state,this.state);
    address.href=url;
  }};
  const window = {
    addEventListener(name,fn){handlers[name]=fn;},
    dispatchEvent(event) {
      assert.equal(event.type,'guanlan:fund-arrived');
      assert.equal(event.cancelable,true);
      arrivals.push(event.detail.code);
      return dock==='pass';
    },
    GuanlanFavorites:{button:(kind,code)=>Object.assign(new Node(),{kind,code})},
    GuanlanValuations:{
      mount:(host,kind,code)=>details.push(code),flowLine:()=>new Node(),fundCard:()=>Promise.resolve(card),
    },
  };
  const fetch = (url,options) => new Promise(resolve => {
    const key = path.basename(url);
    history.push(key);
    requests.set(key,{options,send:packet=>resolve({ok:!!packet,status:packet?.unchanged?304:packet?200:503,
      headers:{get:()=>''},body:packet?.body,json:async()=>packet})});
  });
  const indexedDB = {
    open() {
      if (blocked) return {}; // simulate no browser storage callbacks
      function read(result) {
        const req = {result};
        queueMicrotask(() => req.onsuccess());
        return req;
      }
      const store = {get(key) {
          const result = key===(listed?'listed':'otc') && prior ? {packet:prior} : null;
          if (key==='otc' && slowDisk && !release) {
            const req = {result};
            release = () => req.onsuccess();
            return req;
          }
          return read(result);
        },
        put(entry,key) { if (key === (listed?'listed':'otc')) stored.push(entry.packet); }};
      return read({transaction:() => ({objectStore:() => store})});
    },
  };
  class CustomEvent { constructor(type,options){this.type=type;Object.assign(this,options);} }
  let offset=0, periodic;
  class TestDate extends Date { static now() { return Date.now()+offset; } }
  const ctx = vm.createContext({window,document,fetch,indexedDB,Date:TestDate,AbortController,location:address||{search:route},URL,history:routing,CustomEvent,performance,
    ...(stream ? {ReadableStream,TextDecoder} : {}),
    URLSearchParams,AbortSignal,setTimeout,clearTimeout,setInterval:fn=>{periodic=fn;return 1;},clearInterval(){}});
  for (const file of ['names.js','fund-cache.js',listed?'funds.js':'otc.js']) vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/funds',file),'utf8'),ctx);
  const api = listed ? window.GuanlanFunds.listed : window.GuanlanFunds.otc;
  if (observe) {
    const cache = window.GuanlanFundCache, create = cache.createDirectory;
    cache.createDirectory = options => create({...options,show(packet,...rest){
      observe(packet);
      options.show(packet,...rest);
    }});
  }
  api.mount(document);
  const done = api.refresh();
  const submit = async (key,packet) => {
    const req = requests.get(prefix+(key?'-'+key:'')+'.json');
    assert.ok(req,'expected '+key+' request');
    req.send(packet);
    await tick();
  };
  const search = value => {get('search').value = value; get('search').fire('input');};
  const first = () => get('rows').children[0];
  return {get,done,submit,api,requests,first,search,details,window,arrivals,stored,history,document,handlers,
    elapse:ms=>{offset+=ms;},check:()=>periodic(),
    cache:window.GuanlanFundCache,valuation:window.GuanlanValuations,readDisk:async()=>{release();await tick();}};
}

async function quietDisclosureRefresh() {
  const {index,values,full,preview}=fixture();
  const t=setup('中证A50','',full);
  await tick();
  await t.submit('search',index);
  await t.done;
  const before=t.history.length;
  const first=t.first();
  first.fire('click');
  const active=t.get('detail-body');
  assert.equal(active.children[5].lastChild.textContent,'2.0000');
  t.document.hidden=true;
  t.elapse(300001);
  t.check();
  assert.equal(t.history.length,before);
  t.document.hidden=false;
  t.check();
  t.check();
  await t.submit('preview',preview);
  assert.deepEqual(t.history.slice(before),['otc-funds-preview.json']);
  assert.equal(t.first(),first);
  assert.equal(t.get('detail-body'),active);
  t.elapse(300001);
  t.check();
  const release={revision:'1111456789abcdef0123',generated_at:'2026-12-19T22:45:00+08:00'};
  await t.submit('preview',{...preview,...release});
  assert.equal(t.history.at(-1),'otc-funds-search.json');
  await t.submit('search',{...index,...release});
  assert.equal(t.history.at(-1),'otc-funds-values.json');
  const nav=values.nav.slice();nav[1]=2.1111;
  await t.submit('values',{...values,...release,nav});
  assert.equal(t.get('search').value,'中证A50');
  assert.equal(t.get('detail').open,true);
  assert.equal(t.get('detail-body'),active);
  assert.equal(active.children[5].lastChild.textContent,'2.1111');
  assert.equal(t.first().cells[2].textContent,'2.1111');
  t.elapse(300001);
  t.check();
  const pending=t.history.length;
  t.api.deactivate();
  await t.submit('preview',{...preview,revision:'2222456789abcdef0123',generated_at:'2026-12-20T22:45:00+08:00'});
  assert.equal(t.history.length,pending);
}

async function earlyHistory(listed) {
  const {full,index}=fixture();
  if (listed) for(const row of full.funds)row.code=row.code.replace('.OF','.SH');
  const t=setup('','',full,{listed});
  await tick();
  await t.submit(listed?'':'search',listed?{unchanged:true}:index);
  await t.done;
  const previous=t.document.getElementById;
  t.document.getElementById=id=>id==='fund-opening'?{}:previous(id);
  const row=t.first(), spec=[];
  row.fire('click');
  const dialog=t.get('detail'), body=t.get('detail-body'), first=body.firstChild;
  assert.ok(dialog.open);
  t.document.getElementById=previous;
  t.window.GuanlanCycles={button:getter=>{
    spec.push(typeof getter==='function'?getter():getter);
    return new Node();
  }};
  body.lastChild.before=()=>{};
  t.api.hydrate();
  t.api.hydrate();
  assert.equal(body.firstChild,first);
  assert.equal(spec.length,1);
  assert.equal(spec[0].code,t.api.getContext().fund_code);
  assert.equal(spec[0].metric,listed?'close':'unit_nav');
  dialog.close();
}

async function fundAddress(listed) {
  const {full,index}=fixture();
  if(listed)for(const row of full.funds)row.code=row.code.replace('.OF','.SH');
  const first=full.funds[0].code, second=full.funds[1].code;
  const hash=listed?'#funds':'#funds-otc';
  const address=new URL('https://example.invalid/?tag=一&tag=二&from=market&code='+(listed?first:'000001')+hash);
  const t=setup('','',full,{listed,address});
  await tick();
  await t.submit(listed?'':'search',listed?{unchanged:true}:index);
  await t.done;
  assert.equal(t.api.getContext().fund_code,first);
  const dialog=t.get('detail');
  dialog.close(); // Escape
  assert.equal(address.searchParams.has('code'),false);
  t.search(second);
  t.first().fire('click');
  assert.equal(address.searchParams.get('code'),second);
  assert.equal(t.api.getContext().fund_code,second);
  assert.deepEqual(address.searchParams.getAll('tag'),['一','二']);
  assert.equal(address.searchParams.get('from'),'market');
  assert.equal(address.hash,hash);
  const mounts=t.details.length;
  t.api.mount(t.document);
  assert.equal(t.details.length,mounts);
  t.get(listed?'detail-close':'close').fire('click');
  assert.equal(address.searchParams.has('code'),false);
  t.first().fire('keydown',{key:'Enter',preventDefault(){}});
  assert.equal(address.searchParams.get('code'),second);
  address.searchParams.set('code',first);
  dialog.close(); // receipt from the old dialog must leave the newer address alone
  assert.equal(address.searchParams.get('code'),first);
  t.handlers.popstate();
  assert.equal(t.api.getContext().fund_code,first);
  address.searchParams.delete('code');
  t.handlers.popstate();
  assert.equal(dialog.open,false);
  t.first().fire('click');
  address.hash='#sectors';
  address.searchParams.set('code',second);
  t.api.deactivate();
  assert.equal(address.searchParams.get('code'),second);
  t.handlers.popstate();
  assert.equal(dialog.open,false);
  address.hash=hash;
  t.api.mount(t.document);
  assert.equal(t.api.getContext().fund_code,second);
  assert.deepEqual(address.searchParams.getAll('tag'),['一','二']);
}

async function listedEarlyComposition() {
  const {full} = fixture();
  for (const row of full.funds) row.code = row.code.replace('.OF','.SH');
  const t = setup('zhong','',full,{listed:true,composing:true});
  await tick();
  const input = t.get('search');
  assert.equal(input.value,'zhong');
  assert.equal(t.api.getContext().fund_query,undefined);
  assert.ok(t.first());
  input.value = '中证50';
  input.fire('compositionend');
  await t.submit('',{unchanged:true});
  await t.done;
  assert.equal(t.api.getContext().fund_query,'中证50');
  assert.equal(t.api.getContext().visible_fund_codes[0],'000002.SH');
}

async function listedDirectoryIntegrity() {
  const one = {code:'510300.SH',name:'甲指数'}, two = {code:'159593.SZ',name:'乙指数'};
  // No total, categories, prices or NAV in the saved revision.
  const prior = {schema_version:1,generated_at:'2020-12-17T21:00:00+08:00',funds:[one]};
  const fresh = {...prior,generated_at:'2020-12-18T21:00:00+08:00',funds:[one,two]};
  const preview = {...fresh,funds:[one],fund_count:2,index_count:1,category_count:0};
  for (const bad of [[],[null],[one,one],[one,{code:'510300.OF'}],[{code:[one.code]}]]) {
    const t = setup('','',prior,{listed:true});
    await tick();
    const row = t.first();
    assert.equal(t.api.getContext().visible_fund_codes[0],one.code);
    await t.submit('',{...fresh,funds:bad});
    await t.done;
    assert.equal(t.first(),row);
    assert.deepEqual(t.stored,[]);
    const retry = t.api.refresh();
    await tick();
    await t.submit('',fresh);
    await retry;
    assert.deepEqual(t.stored,[fresh]);
    assert.equal(t.api.getContext().visible_fund_codes.length,2);
  }
  // Ignore a damaged saved list. A preview is not the complete response.
  const t = setup('','',{...prior,funds:[one,null]},{listed:true});
  await tick();
  await t.submit('preview',preview);
  await t.submit('',preview);
  await t.done;
  assert.ok(t.first());
  assert.equal(t.get('kind').disabled,true);
  assert.deepEqual(t.stored,[]);
}

async function listedNav() {
  const fund = {code:'159136.SZ', name:'甲中证A50ETF', manager:'甲基金', price_kind:'daily_close',
    nav:.9048,nav_date:'2020-12-17',price:.907,price_date:'2020-12-18',premium_pct:9,
    aum_date:'2020-12-17',aum_cny:96000000,turnover_cny:446057.8,tags:[]};
  const before = {schema_version:1,generated_at:'2020-12-18T21:22:00+08:00',funds:[fund]};
  const preview = {...before,index_count:1,category_count:0,fund_count:1};
  const archive = {kind:'fund',code:fund.code,name:fund.name,directory:{...fund},metrics:[
    {key:'premium_pct',unit:'%',value:199,as_of:'2020-12-17'},
    {key:'unit_nav',unit:'元/份',value:.9078,as_of:'2020-12-18'}]};
  const point = (day,value) => ({schema_version:1,as_of:'2020-12-24',
    listed_unit_nav:{'159136.SH':['2020-12-24',99],'159136.OF':['2020-12-24',98],[fund.code]:[day,value]}});
  const details = t => t.get('detail-body').children[1].children.map(n => n.lastChild.textContent);
  const cells = t => [t.first().cells[3].firstChild.textContent,t.first().cells[3].lastChild.textContent,
    t.first().cells[5].firstChild.textContent];

  // A shared link can open an ETF card before the directory loads.
  // The real-time payload arrives second, with no table mounted yet.
  const ahead=setup('', '?code='+fund.code, null, {listed:true,card:archive});
  await tick();
  const time='2020-12-18T15:00:02+08:00';
  ahead.valuation.read=async url=>url.endsWith('/etf-liquidity.json') ? {
    source:'rt_etf_k',trade_date:'2020-12-18',generated_at:time,items:{
      [fund.code]:{quote:{as_of:time,price:.906,pre_close:.88,open:.89,high:.91,low:.879},
        volume:{as_of:time,value:125000},amount:{as_of:time,value:113000}}
    }
  }:{};
  ahead.api.hydrate();
  await tick();
  assert.equal(details(ahead)[0],'0.907');
  assert.deepEqual(details(ahead).slice(11,16),['125,000','0.880','0.890','0.910','0.879']);
  assert.equal(ahead.get('detail-body').children[1].children[11].hidden,false);
  await ahead.submit('preview',preview);
  await ahead.submit('',before);
  await ahead.done;
  assert.equal(details(ahead)[11],'125,000');
  assert.equal(details(ahead)[8],'-0.09%');

  // Legacy detail resolves first. Neither preview nor a later full catalogue
  // may undo a validated newer NAV or splice in an older premium.
  const direct = setup('', '?code='+fund.code, null, {listed:true,card:archive});
  await tick();
  assert.equal(details(direct)[2],'0.9078');
  assert.equal(details(direct)[7],'44.61 万');
  assert.equal(details(direct)[8],'-0.09%');
  await direct.submit('preview',preview);
  await direct.submit('',before);
  await direct.done;
  assert.deepEqual(cells(direct),['0.9078','2020-12-18','-0.09%']);
  assert.equal(details(direct)[5],'2020-12-17');
  assert.equal(direct.details.length,1);

  const projected = {...before,funds:[{...fund,nav_date:'2020-12-18',nav:.9078,premium_pct:-.088125}]};
  const oldCard = {...archive,directory:{...fund,price_kind:undefined},metrics:[]};
  const raced = setup('', '?code='+fund.code, projected, {listed:true,card:oldCard});
  await tick();
  await raced.submit('',{unchanged:true});
  await raced.done;
  assert.deepEqual(cells(raced),['0.9078','2020-12-18','-0.09%']);
  assert.equal(details(raced)[2],'0.9078');
  assert.equal(details(raced)[8],'-0.09%');
  for (const quote of [{price:.905},{price_date:'2020-12-21'},{price_kind:'intraday'}]) {
    const card={...oldCard,directory:{...oldCard.directory,...quote}};
    const keep=setup('', '?code='+fund.code, projected, {listed:true,card});
    await tick();
    await keep.submit('',{unchanged:true});
    await keep.done;
    assert.equal(details(keep)[2],'0.9078');
    assert.equal(details(keep)[8],'—');
    assert.equal(keep.details.length,1);
  }

  const nav = archive.metrics[1];
  for (const metrics of [[nav,nav],[{...nav,unit:'美元/份'}],[{...nav,key:'accum_nav'}],
    [{...nav,ann_date:'2099-01-01'}],[{...nav,points:[{date:nav.as_of,value:1}]}]]) {
    const invalid=setup('', '?code='+fund.code, null, {listed:true,card:{...archive,metrics}});
    await tick();
    assert.equal(details(invalid)[2],'0.9048');
    assert.equal(details(invalid)[8],'—');
    await invalid.submit('preview',preview);
    await invalid.submit('',before);
    await invalid.done;
    assert.deepEqual(cells(invalid),['0.9048','2020-12-17','—']);
  }

  // An IndexedDB hit is displayed immediately. A later NAV projection must
  // update both list and open card even when the main directory returns 304.
  const t=setup('中证50','',before,{listed:true});
  let data=point('2020-12-17',500);
  t.valuation.read=async url=>{assert.equal(url,'/data/fund-valuations/liquidity.json');return data;};
  await tick();
  assert.deepEqual(cells(t),['0.9048','2020-12-17','—']);
  const node = t.first();
  t.first().fire('click');
  assert.equal(details(t)[8],'—');
  data=point('2020-12-18',.9078);
  await t.submit('',{unchanged:true});
  await t.done;
  assert.deepEqual(cells(t),['0.9078','2020-12-18','-0.09%']);
  assert.equal(details(t)[8],'-0.09%');
  const refresh=async packet=>{
    data=packet;
    const done=t.api.refresh();
    await tick();
    await t.submit('',{unchanged:true});
    await done;
  };
  for(const invalid of [point('2020-02-31',12),point('2020-12-19',0),point('2020-12-19',NaN),
    point('2020-12-19','5'),point('2020-12-16',32),point('2099-12-19',4),{...point('2020-12-19',21),as_of:'2099-12-19'},
    {schema_version:1,items:{}},null]) {
    await refresh(invalid);
    assert.deepEqual(cells(t),['0.9078','2020-12-18','-0.09%']);
  }
  await refresh({...point('2020-12-21',.9101),listed_filing_codes:[fund.code]});
  assert.deepEqual(cells(t),['0.9101','2020-12-21','—']);
  assert.equal(details(t)[2],'0.9101');
  await refresh(point('2020-12-21',.91));
  assert.deepEqual(cells(t),['0.9100','2020-12-21','—']);
  await refresh(point('2020-12-22',.912345));
  assert.deepEqual(cells(t),['0.912345','2020-12-22','—']);
  assert.equal(details(t)[8],'—');
  assert.equal(t.details.length,1);
  assert.equal(t.get('search').value,'中证50');
  assert.equal(t.get('detail').open,true);
  assert.equal(t.first(),node);
  assert.equal(fund.nav,.9048);
  assert.equal(fund.premium_pct,9);
  assert.equal(t.history.some(url=>url.includes('unit-nav')),false);
}

async function coldStart() {
  const {index,values,preview} = fixture();
  const {get,done,submit,api,requests,first,search,details} = setup('中证50');
  await tick();
  assert.equal(requests.get('otc-funds-search.json').options.cache,'default');
  await submit('preview',preview);
  assert.equal(get('list').dataset.source, 'preview');
  assert.equal(first(),undefined); // the lone 中证500 preview is not a match for 中证50
  assert.equal(api.getContext().visible_fund_codes.length,0);
  assert.equal(get('search').value,'中证50');
  assert.ok(!get('search').disabled);
  await submit('search',index);
  assert.equal(get('list').dataset.searchReady,'true');
  assert.equal(get('list').dataset.source,'search');
  const input = get('search');
  assert.equal(first().cells[0].children[0].code,'000002.OF');
  assert.equal(api.getContext().visible_fund_codes[0],'000002.OF');
  input.fire('compositionstart');
  search('zhongzheng');
  assert.equal(api.getContext().fund_query,'中证50');
  input.value='中证500';
  input.fire('compositionend');
  assert.equal(first().cells[0].children[0].code,'000001.OF');
  search('中证A500');
  assert.equal(first().cells[0].children[0].code,'000003.OF');
  search('甲基金');
  assert.equal(api.getContext().visible_fund_codes.length,10);
  get('next').fire('click');
  assert.equal(get('page').textContent,'2 / 2');
  const selected = first();
  assert.equal(selected.cells[2].textContent,'…');
  selected.fire('click');
  assert.equal(api.getContext().fund_code, '000031.OF');
  assert.deepEqual([...api.getContext().visible_fund_codes],['000031.OF','000032.OF','000033.OF','000034.OF']);
  const valuation = get('detail-body').lastChild;
  await submit('values',values);
  await done;
  assert.equal(get('list').dataset.source,'full');
  assert.equal(input.value,'甲基金');
  assert.equal(get('page').textContent,'2 / 2');
  assert.equal(first(),selected);
  assert.equal(first().cells[2].textContent,'31.0000');
  assert.equal(api.getContext().fund_code,'000031.OF');
  assert.equal(api.getContext().visible_fund_codes[0],'000031.OF');
  assert.equal(get('detail-body').lastChild,valuation);
  assert.equal(get('detail-body').children[5].lastChild.textContent,'31.0000');
  assert.deepEqual(details,['000031.OF']);
  assert.equal(requests.has('otc-funds.json'),false);
}

async function incompatible(edit) {
  const {index,values,preview,full} = fixture();
  const {get,done,submit,first,api} = setup('中证50','?code=000002.of');
  await tick();
  await submit('search',index);
  assert.equal(api.getContext().fund_code,'000002.OF');
  await submit('preview',preview);
  assert.equal(get('list').dataset.source,'search');
  edit(values);
  await submit('values',values);
  assert.equal(first().cells[2].textContent,'…');
  await submit('',full);
  await done;
  assert.equal(first().cells[2].textContent,'2.0000');
  assert.equal(get('list').dataset.source,'full');
  assert.equal(api.getContext().fund_code,'000002.OF');
}

async function assistantRace(listed, earlyCard, dock = true) {
  const {index,preview,values,full} = fixture();
  if (listed) {
    for (const row of full.funds) row.code = row.code.replace('.OF','.SH');
    Object.assign(preview,{index_count:1,category_count:1});
  }
  const target = full.funds[1];
  const card = earlyCard ? {directory:target} : null;
  const {get,done,submit,api,first,search,arrivals} = setup('中证50','?code='+target.code,null,{listed,card,dock});
  await tick();
  if (earlyCard) assert.deepEqual(arrivals,[target.code]);
  await submit('preview',preview);
  if (listed) await submit('',full);
  else {
    await submit('search',index);
    await submit('values',values);
  }
  await done;
  assert.deepEqual(arrivals,[target.code]); // the other response cannot steal focus later
  assert.equal(api.getContext().visible_fund_codes[0],target.code);
  assert.equal(api.getContext().fund_code,dock==='pass'?target.code:undefined);
  if (dock==='pass') return;
  first().fire('click');
  assert.equal(api.getContext().fund_code,target.code);
  assert.deepEqual(arrivals,[target.code]); // manual click always opens the detail
  get('detail').close();
  search('甲基金');
  assert.equal(api.getContext().visible_fund_codes.length,10);
  get('next').fire('click');
  assert.equal(get('page').textContent,'2 / 2');
  assert.deepEqual([...api.getContext().visible_fund_codes],
    get('rows').children.map(row=>row.cells[0].children[0].code));
}

async function warmStart() {
  const {index,full} = fixture();
  const {get,done,submit,first,requests,api} = setup('中证50','?code=000002',full);
  await tick();
  assert.equal(get('list').dataset.source,'full');
  assert.match(get('status').textContent,/本地快照/);
  assert.equal(api.getContext().fund_code,'000002.OF');
  const result = first();
  assert.equal(requests.has('otc-funds-preview.json'),false);
  await submit('search',index);
  await done;
  assert.equal(first(),result);
  assert.doesNotMatch(get('status').textContent,/本地快照/);
  assert.equal(requests.has('otc-funds-values.json'),false);
  assert.equal(requests.has('otc-funds.json'),false);
}

async function keywordSearch() {
  const {index,values,preview}=fixture();
  const t=setup('中证50 甲基金');
  await tick();
  await t.submit('preview',preview);
  assert.equal(t.first(),undefined);
  await t.submit('search',index);
  const selected=()=>[...t.api.getContext().visible_fund_codes];
  assert.deepEqual(selected(),['000002.OF']);
  await t.submit('values',values);
  await t.done;
  for (const [q,n] of [['中证５０ 甲基金',2],['甲基金　中证50',2],['中证500 甲基金',1],['甲基金 中证Ａ５００',3]]) {
    t.search(q);
    assert.deepEqual(selected(),['00000'+n+'.OF']);
  }
  t.search('中证50 中证500');
  assert.deepEqual(selected(),[]);
  t.search('中证50');
  assert.deepEqual(selected(),['000002.OF','000001.OF']);
  assert.equal(t.cache.covered('中国 证券',['国证']),false);
  assert.equal(t.cache.covered('中 证50',['中证']),true);
}

async function blockedStorage() {
  const {index,values} = fixture();
  const {done,submit,api,first,requests} = setup('中证50','',null,{blocked:true});
  assert.ok(requests.has('otc-funds-search.json'));
  await submit('search',index);
  assert.equal(api.getContext().visible_fund_codes[0],'000002.OF');
  await submit('values',values);
  await done;
  assert.equal(first().cells[2].textContent,'2.0000');
  assert.equal(requests.has('otc-funds.json'),false);
}

async function correctedSnapshot() {
  const {index,values,full} = fixture();
  full.revision='aaaaaaaaaaaaaaaaaaaa';
  full.funds[1].nav=4.51;
  const {get,done,submit,api,first} = setup('中证50','',full);
  await tick();
  first().fire('click');
  assert.equal(first().cells[2].textContent,'4.5100');
  await submit('search',index);
  await submit('values',values);
  await done;
  assert.equal(first().cells[2].textContent,'2.0000');
  assert.equal(get('detail-body').children[5].lastChild.textContent,'2.0000');
  assert.equal(api.getContext().fund_code,'000002.OF');
  assert.doesNotMatch(get('status').textContent,/本地快照/);
}

async function stale() {
  const {index,values,full,preview} = fixture();
  const {get,done,submit,first} = setup('中证50');
  const old = '2026-12-17T21:17:40+08:00';
  await tick();
  await submit('preview',preview);
  await submit('search',index);
  await submit('values',{...values,generated_at:old});
  await submit('',{...full,generated_at:old});
  await done;
  assert.equal(get('list').dataset.source,'search');
  assert.equal(first().cells[2].textContent,'—');
  assert.match(get('status').textContent,/净值暂时无法读取/);
}

function streamingFixture() {
  const {index,full,preview,values} = fixture();
  const rows = full.funds;
  for (let i=0; i<32; i++) rows[i].name += 'ETF';
  rows[5].name = '甲,\n"🚀ETF"';
  rows[32].name = '普通混合';
  rows[33].name = '平安基金';
  const project = members => {
    const data = {...index,fund_count:members.length,names:members.map(row=>row.name),
      steps:members.map((row,i)=>i ? 1 : parseInt(row.code,10)),prefix:members.map(()=>0)};
    for (const key of ['manager','category','nav_date']) data[key] = [[rows[0][key]],members.map(()=>0)];
    return data;
  };
  const head = {...project(rows.slice(0,32)),source_part:'index-v1',index_terms:['中证','etf','指数'],total_count:rows.length};
  const tail = {...project(rows.slice(32)),source_part:'other-v1',total_count:rows.length};
  return {index:project(rows),full,preview,values,head,tail};
}

// Split an actual UTF-8 body on arbitrary byte boundaries, including the LF.
async function beginStream(test, raw, stride=11) {
  const cut = raw.indexOf(',\n') + 2;
  assert.ok(cut > 1);
  let reader;
  await test.submit('search-stream',{body:new ReadableStream({start(c){reader=c;}})});
  function emit(bytes) {
    for (let i=0; i<bytes.length; i+=stride) reader.enqueue(bytes.subarray(i,i+stride));
  }
  emit(raw.subarray(0,cut-1));
  await tick();
  assert.notEqual(test.get('list').dataset.stage,'index');
  emit(raw.subarray(cut-1,cut));
  await tick();
  return async (ending=raw.subarray(cut)) => {
    emit(ending);
    reader.close();
    await tick();
  };
}
const wire = (head,tail) => Buffer.from('['+JSON.stringify(head)+',\n'+JSON.stringify(tail)+']\n');

async function progressiveDirectory() {
  const {head,tail,preview,values} = streamingFixture();
  const test = setup('甲基金','',null,{stream:true});
  const {get,api,search,first,submit,requests,stored,history} = test;
  const data = get('list').dataset;
  await tick();
  assert.equal(requests.get('otc-funds-search-stream.json').options.cache,'default');
  await submit('preview',preview);
  assert.equal(data.stage,'preview');
  assert.equal(first(),undefined);
  const finish = await beginStream(test,wire(head,tail));
  assert.equal(data.stage,'index');
  assert.equal(data.updating,'true');
  assert.equal(get('count').textContent,34);
  assert.match(get('status').textContent,/其余份额加载中/);
  assert.equal(stored.length,0);
  for (const q of ['甲基金','平安基金','000002','000034.OF','中','5','其它']) {
    search(q);
    assert.equal(data.searchReady,'false',q);
    assert.equal(first(),undefined,q);
    assert.match(get('visible').textContent,/正在匹配/);
    assert.equal(api.getContext().visible_fund_codes.length,0);
  }
  for (const [q,code] of [['中证 ５０','000002.OF'],['中证500','000001.OF'],['中证A500','000003.OF']]) {
    search(q);
    assert.equal(data.searchReady,'true');
    assert.equal(api.getContext().visible_fund_codes[0],code);
  }
  search('ＥＴＦ');
  for (const [control,value] of [['category','指数'],['sort','code']]) {
    get(control).value = value;
    get(control).fire('change');
  }
  get('next').fire('click');
  const chosen = first();
  chosen.fire('click');
  assert.equal(api.getContext().fund_code,'000031.OF');
  assert.equal(chosen.cells[2].textContent,'…');
  const detail = get('detail-body').lastChild;
  get('search').fire('compositionstart');
  search('pinga');
  await finish();
  assert.equal(data.stage,'all');
  assert.equal(data.searchReady,'true');
  assert.equal(first(),chosen);
  assert.equal(get('page').textContent,'2 / 2');
  assert.equal(stored.length,0);
  await submit('values',values);
  await test.done;
  assert.equal(data.source,'full');
  assert.equal(data.updating,'false');
  assert.ok(+data.indexReadyAt <= +data.directoryReadyAt && +data.directoryReadyAt <= +data.valuesReadyAt);
  assert.equal(chosen.cells[2].textContent,'31.0000');
  assert.equal(first(),chosen);
  assert.equal(get('category').value,'指数');
  assert.equal(get('sort').value,'code');
  assert.equal(get('detail-body').lastChild,detail);
  assert.equal(api.getContext().fund_code,'000031.OF');
  assert.equal(api.getContext().fund_query,'ＥＴＦ');
  assert.deepEqual(history,['otc-funds-search-stream.json','otc-funds-preview.json','otc-funds-values.json']);
  assert.equal(stored.length,1);
  assert.equal(stored[0].funds.length,34);
  assert.ok(!stored[0].indexTerms && !stored[0].searchOnly);
  get('search').value = '平安基金';
  get('search').fire('compositionend');
  assert.equal(api.getContext().visible_fund_codes[0],'000034.OF');
}

async function waitForWholeDirectory(query, dock=false) {
  const {head,tail,values} = streamingFixture();
  const t = setup(query,'?code=000034',null,{stream:true,dock,blocked:true});
  const finish = await beginStream(t,wire(head,tail));
  const initial = t.first();
  if (query) assert.equal(initial,undefined);
  else assert.equal(t.get('rows').children.length,30);
  assert.equal(t.api.getContext().fund_code,undefined);
  assert.equal(t.arrivals.length,0);
  await finish();
  assert.equal(t.get('list').dataset.searchReady,'true');
  if (query) assert.equal(t.api.getContext().visible_fund_codes[0],'000034.OF');
  else assert.equal(t.first(),initial);
  assert.deepEqual(t.arrivals,dock ? ['000034.OF'] : []);
  assert.equal(t.api.getContext().fund_code,dock ? undefined : '000034.OF');
  await t.submit('values',values);
  await t.done;
}

async function streamFallback(mutate) {
  const {head,tail,index,values} = streamingFixture();
  const t = setup('平安基金','',null,{stream:true,blocked:true});
  if (mutate) {
    const finish = await beginStream(t,wire(head,tail));
    await finish(mutate(tail));
  } else await t.submit('search-stream',null);
  assert.equal(t.first(),undefined);
  assert.equal(t.requests.has('otc-funds-values.json'),false);
  assert.equal(t.requests.get('otc-funds-search.json').options.cache,'no-cache');
  await t.submit('search',index);
  assert.equal(t.api.getContext().visible_fund_codes[0],'000034.OF');
  await t.submit('values',values);
  await t.done;
  assert.equal(t.first().cells[2].textContent,'34.0000');
  assert.equal(t.requests.has('otc-funds.json'),false);
}

async function lateAndFailedStreams() {
  const {head,tail,preview,full,index,values} = streamingFixture();
  const stream = wire(head,tail);
  const t = setup('中证500','',null,{stream:true});
  await tick();
  await t.submit('preview',{...preview,revision:'00000000000000000000'});
  const finish = await beginStream(t,stream);
  assert.equal(t.first().cells[2].textContent,'…'); // no NAV from a different revision in the same second
  await finish(Buffer.from('{"steps":'));
  await t.submit('search',null);
  await t.submit('',null);
  await t.done;
  assert.equal(t.stored.length,0);
  assert.equal(t.first().cells[2].textContent,'—');
  t.search('普通');
  assert.equal(t.first(),undefined);
  assert.match(t.get('visible').textContent,/暂时无法读取/);
  const retry = t.api.refresh();
  assert.equal(t.requests.get('otc-funds-search-stream.json').options.cache,'no-cache');
  await t.submit('search-stream',[head,tail]); // whole JSON response without a readable body
  assert.equal(t.requests.get('otc-funds-values.json').options.cache,'no-cache');
  await t.submit('values',values);
  await retry;
  assert.equal(t.first().cells[2].textContent,'33.0000');
  assert.doesNotMatch(t.get('status').textContent,/暂时无法读取/);

  const warm = setup('平安基金','',full,{stream:true});
  await tick();
  const selected = warm.first();
  const release = await beginStream(warm,stream);
  assert.equal(warm.first(),selected);
  await release();
  await warm.done;
  assert.equal(warm.first(),selected);
  assert.equal(warm.requests.has('otc-funds-values.json'),false);
  assert.doesNotMatch(warm.get('status').textContent,/本地快照/);

  const slow = setup('ETF','',full,{stream:true,slowDisk:true});
  await tick();
  const complete = await beginStream(slow,stream);
  slow.get('next').fire('click');
  const focused = slow.first();
  await slow.readDisk();
  assert.equal(slow.first(),focused);
  await complete();
  await slow.submit('values',values);
  await slow.done;
  assert.equal(slow.stored.length,0);
  assert.equal(slow.first(),focused);
  assert.equal(slow.get('page').textContent,'2 / 2');

  const latest = {...full,generated_at:'2026-12-19T23:02:00+08:00',revision:'99999999999999999999'};
  const older = setup('平安基金','',latest,{stream:true,slowDisk:true});
  await tick();
  const finishOld = await beginStream(older,stream);
  await older.readDisk();
  assert.equal(older.first().cells[2].textContent,'34.0000');
  await finishOld();
  await older.submit('search',index);
  await older.submit('',full);
  await older.done;
  assert.match(older.get('status').textContent,/23:02/);
  assert.equal(older.requests.has('otc-funds-values.json'),false);

  // A cached HTTP response can finish before a newer IndexedDB read.
  const delayed=setup('平安基金','',latest,{stream:true,slowDisk:true});
  await tick();
  await delayed.submit('search-stream',[head,tail]);
  await delayed.submit('values',values);
  await delayed.done;
  await delayed.readDisk();
  assert.match(delayed.get('status').textContent,/23:02/);
  assert.equal(delayed.stored.length,0);

  const recent=full.funds[1];
  const card={directory:{...recent,nav_date:'2026-12-17',nav:1.2222}};
  const direct=setup('','?code='+recent.code,full,{card,stream:true});
  await tick();
  await direct.submit('search-stream',[head,tail]);
  await direct.done;
  assert.equal(direct.get('detail-body').children[5].lastChild.textContent,recent.nav.toFixed(4));
  assert.equal(direct.details.length,1);

  const partial = setup('平安基金','',{...full,searchOnly:true,funds:full.funds.slice(0,32)},{stream:true});
  await tick();
  assert.equal(partial.first(),undefined);
  await partial.submit('search-stream',index); // single-packet directory, e.g. a small dataset
  await partial.submit('values',values);
  await partial.done;
  assert.equal(partial.first().cells[2].textContent,'34.0000');
}

async function returnToDirectory() {
  const {head,tail,values} = streamingFixture();
  const t = setup('普通','',null,{stream:true,blocked:true});
  const finish = await beginStream(t,wire(head,tail));
  t.api.deactivate();
  await finish();
  await t.done;
  assert.equal(t.api.getContext().visible_fund_codes,undefined);
  assert.equal(t.requests.has('otc-funds-values.json'),false);
  t.api.mount(t.document);
  const again = t.api.refresh();
  assert.equal(t.get('search').value,'普通');
  assert.equal(t.api.getContext().visible_fund_codes[0],'000033.OF');
  await t.submit('search-stream',[head,tail]);
  await t.submit('values',values);
  await again;
  assert.equal(t.get('list').dataset.updating,'false');
  assert.equal(t.first().cells[2].textContent,'33.0000');
}

// Optional cross-language check of the Python publisher against every public
// field consumed by the browser. No fixtures or user records go into the repo.
async function verifyPublished(folder, stream = false) {
  const read = name => JSON.parse(fs.readFileSync(path.join(folder,'public-otc-funds'+name+'.json'),'utf8'));
  const source = read('');
  let rendered;
  const test = setup('中证50','',null,{stream,observe:packet=>{rendered=packet;}});
  const {get,done,submit,first,requests,api,search} = test;
  await tick();
  await submit('preview',read('-preview'));
  const raw = stream && fs.readFileSync(path.join(folder,'public-otc-funds-search-stream.json'));
  if (stream && raw.includes(',\n')) {
    const finish = await beginStream(test,raw,777);
    assert.equal(get('list').dataset.stage,'index');
    const seed = rendered.funds;
    const compare = (a,b) => String(b.nav_date||'').localeCompare(String(a.nav_date||'')) || a.code.localeCompare(b.code);
    const queries = ['中证50','中证Ａ５０','中证500','中证A500','中证50ETF','ETF','联接','指数','沪深三百',
      '国证','沪深300','上证50','富时 A50','富时中国A50','FTSE China A50','MSCI A50','纳斯达克','标普',
      '创业板','科创','恒生','LOF','A50','Ａ５０','A500','基金ETF','联接-C'];
    for (const q of queries) {
      const ids = rows => [...test.cache.search(rows.slice(),q,compare)].map(row=>row.code);
      const expected = ids(source.funds);
      assert.deepEqual(ids(seed),expected,q);
      search(q);
      assert.equal(get('list').dataset.searchReady,'true',q);
      assert.deepEqual([...api.getContext().visible_fund_codes],expected.slice(0,10),q);
    }
    await finish();
    assert.equal(get('list').dataset.stage,'all');
    assert.equal(requests.has('otc-funds-search.json'),false);
    console.log('Verified first part against all matches',seed.length,'shares',queries.length,'queries');
  } else if (stream) await submit('search-stream',JSON.parse(raw));
  else await submit('search',read('-search'));
  assert.equal(get('list').dataset.source,'search');
  assert.equal(rendered.funds.length,source.funds.length);
  const aliases = [['中证50',/中证A?50(?!\d)/i],['中证500',/中证500(?!\d)/],
    ['中证A500',/中证A500(?!\d)/i],['富时A50',/富时中国A50(?!\d)/i]];
  for (const [query,pattern] of aliases) {
    if (!source.funds.some(row=>pattern.test(row.name))) continue;
    search(query);
    assert.match(first().cells[0].children[1].textContent,pattern);
    assert.equal(api.getContext().visible_fund_codes[0],first().cells[0].children[0].code);
  }
  await submit('values',read('-values'));
  assert.equal(requests.has('otc-funds.json'),false);
  await done;
  assert.equal(get('list').dataset.source,'full');
  const map = new Map(rendered.funds.map(row=>[row.code,row]));
  assert.equal(map.size,source.funds.length);
  for (const row of source.funds) {
    const entry = map.get(row.code);
    assert.ok(entry,row.code);
    for (const key of ['name','manager','category','nav_date','nav','accum_nav','found_date','ann_date','fund_type']) {
      assert.equal(entry[key]??null,row[key]??null,row.code+' '+key);
    }
  }
  console.log('Verified published share classes',map.size,rendered.generated_at);
}

const deadline = setTimeout(() => {throw new Error('pending directory test');},30000);
(async () => {
  await quietDisclosureRefresh();
  await earlyHistory(true);
  await earlyHistory(false);
  await progressiveDirectory();
  await waitForWholeDirectory('');
  await waitForWholeDirectory('平安基金');
  await waitForWholeDirectory('000034.OF',true);
  await lateAndFailedStreams();
  await returnToDirectory();
  await streamFallback();
  for (const ending of [Buffer.from(''),Buffer.from('{"invalid":'),Buffer.from([0xf0,0x9f])]) {
    await streamFallback(()=>ending);
  }
  for (const change of [{source_part:'index-v1'},{revision:'00000000000000000000'},
    {generated_at:'2026-12-17T22:00:00+08:00'},{total_count:35},{steps:[32,1]},{names:[]}]) {
    await streamFallback(tail=>Buffer.from(JSON.stringify({...tail,...change})+']\n'));
  }
  await coldStart();
  await warmStart();
  await keywordSearch();
  await blockedStorage();
  await correctedSnapshot();
  await listedEarlyComposition();
  await listedDirectoryIntegrity();
  await listedNav();
  for (const listed of [false,true]) {
    await fundAddress(listed);
    await assistantRace(listed,true);
    await assistantRace(listed,false);
    await assistantRace(listed,false,'pass');
  }
  await stale();
  await incompatible(v=>{v.revision='00000000000000000000';});
  await incompatible(v=>{v.steps[2]=0;});
  await incompatible(v=>{v.nav_date[0][0]='2026-12-17';});
  await incompatible(v=>{v.nav[v.nav.length-1]=-1;});
  const {index,preview,full}=fixture();
  const {get,done,submit,first,requests}=setup('中证50');
  await tick();
  await submit('preview',preview);
  await submit('search',{...index,prefix:[1]});
  await submit('',full);
  await done;
  assert.equal(first().cells[2].textContent,'2.0000');
  assert.equal(get('list').dataset.source,'full');
  assert.equal(requests.has('otc-funds-values.json'),false);
  const arg = process.argv.indexOf('--snapshot-dir');
  if (arg !== -1) {
    const folder = process.argv[arg+1];
    await verifyPublished(folder);
    if (fs.existsSync(path.join(folder,'public-otc-funds-search-stream.json'))) await verifyPublished(folder,true);
  }
  console.log('Fund streams, IME, late NAV, paging, assistant focus, stale, truncated and fallback cases passed');
})().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>clearTimeout(deadline));
