'use strict';
const assert = require('node:assert/strict');
const {decode,attachCloses,studies,definitions,interval,subtract,scale,nearest} = require('../web/cycle-charts.js');
const cn={kind:'stock',code:'600000.SH'},index={kind:'index',code:'000300.SH'};
const days = Array.from({length:70},(_,i)=>new Date(Date.UTC(2015,0,5+i)).toISOString().slice(0,10));
const packet={schema:1,...cn,fields:['date','close','change_pct','previous_close'],
  rows:[['2015-01-09',12,20,10],['2015-01-13',10,-1,10.1]],missing:['2015-01-12']};
assert.throws(()=>decode(packet,index));
assert.throws(()=>decode({...packet,rows:[...packet.rows,packet.rows[0]]},cn));
assert.throws(()=>decode({...packet,rows:[['2015-02-29',5,4,3]]},cn));
const series=decode(packet,cn);
assert.equal(series[1].date,'2015-01-12');
assert.equal(series[1].close,undefined);
assert.equal(definitions(cn,series)[0].points[1].value,undefined);
const recent={...cn,metrics:[{key:'close',unit:'元',points:[{date:'2015-01-13',value:10},{date:'2015-01-14',value:11,pct:10}]}]};
assert.equal(attachCloses(series,recent).at(-1).date,'2015-01-14');
recent.metrics[0].points[0].value=9.1;
assert.equal(attachCloses(series,recent).at(-1).date,'2015-01-13');
recent.metrics[0].points.shift();
assert.equal(attachCloses(series,recent).at(-1).date,'2015-01-13');
assert.equal(attachCloses([{date:'2015-01-14',close:11}],recent)[0].change_pct,10);
assert.equal(attachCloses([{date:'2015-01-14',close:11,change_pct:7}],recent)[0].change_pct,7);
const monthly=interval(definitions(cn,series)[0].points,'2015-01-01','2015-01-12','month');
assert.deepEqual(monthly,[{date:'2015-01-09',value:12,pct:20}]);
assert.equal(subtract('2024-02-29',12),'2023-02-28');
assert.equal(subtract('2026-03-31',1),'2026-02-28');
assert.equal(subtract('2016-05-07',120),'2015-01-01');
assert.deepEqual(scale('元',1200000000000),[1e12,'万亿元']);
assert.equal(nearest([{t:2},{t:6},{t:10}],5),1);
const sample=[{date:'2015-12-30',value:1},{date:'2016-01-01',value:2},{date:'2016-01-08',value:3}];
assert.deepEqual(interval(sample,'2015','2026','week').map(x=>x.value),[2,3]);
assert.deepEqual(interval(sample,'2015','2026','year').map(x=>x.value),[1,3]);
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-7,String(a)+' ≠ '+b);
const stock=days.map(date=>({date,close:10.1,previous_close:10}));
studies(stock,cn);
assert.equal(stock[19].momentum20_pct,undefined);
near(stock[5].momentum5_pct,100*(1.01**5-1));
near(stock[10].momentum10_pct,100*(1.01**10-1));
near(stock.at(-1).momentum20_pct,100*(1.01**20-1));
near(stock.at(-1).volatility20_pct,0);
near(stock.at(-1).drawdown60_pct,0);
assert.equal(stock.at(-1).beta60,undefined);
// A real gap interrupts the return chain. No interpolation for factors.
const gapped=days.map(date=>({date,close:9,previous_close:10}));
gapped[54].close=null;
studies(gapped,cn);
near(gapped[49].momentum20_pct,100*(.9**20-1));
assert.equal(gapped.at(-1).momentum20_pct,undefined);
assert.equal(gapped.at(-1).drawdown60_pct,undefined);
const pair=days.map((date,i)=>({date,close:100+(i%2?1:0)}));
studies(pair,index,pair);
near(pair.at(-1).beta60,1);
near(pair.at(-1).drawdown60_pct,100/101);
const foreign=days.map(date=>({date,close:10}));
studies(foreign,{kind:'stock',code:'00700.HK'});
assert.equal(foreign.at(-1).momentum20_pct,undefined);
near(foreign.at(-1).raw_momentum20_pct,0);
const hk={kind:'stock',code:'00700.HK'};
const split=days.map((date,i)=>({date,close:i>=21?25:50,previous_close:25,change_pct:0}));
split[49].close=null;
studies(split,hk);
near(split[21].raw_change_pct,-50);
near(split[21].raw_momentum20_pct,-50);
assert.equal(split[21].change_pct,0);
assert.equal(split[21].momentum20_pct,undefined);
assert.equal(split[50].raw_change_pct,undefined);
assert.equal(split.at(-1).raw_momentum20_pct,undefined);
assert.match(definitions(hk,split).find(d=>d.key==='raw_volatility20_pct').label,/未复权/);
const docs=[{key:'pe',label:'市盈率',unit:'倍',points:[{date:'2024-12-31',value:-8},
  {date:'2025-01-28',value:null,missing:true},{date:'2025-02-28',value:10}]}];
const tech=definitions({kind:'index',code:'HKTECH',metrics:[{...docs[0],points:docs[0].points.slice(-1)}]},[],docs);
assert.equal(tech.length,1);
assert.deepEqual(tech[0].points.map(p=>p.value),[-8,null,10]);
const extra=definitions({...cn,metrics:[{key:'dv_ttm',label:'股息率',unit:'%',points:[{date:'2015-01-01',value:0}]}]},series);
assert.equal(extra.find(x=>x.key==='dv_ttm').points[0].value,0);
{
  const etf={kind:'fund',code:'510300.SH'};
  const dates=['2024-06-26','2024-06-27','2024-06-28','2024-06-30','2024-07-01','2024-07-02','2024-07-03'];
  const input={...etf,schema:1,fields:['date','close','previous_close','unit_nav'],
    nav_non_sessions:[dates[3],dates[5]],rows:dates.map((day,i)=>[day,i===3?null:101,100,100+i])};
  const sample=decode(input,etf);
  studies(sample,etf);
  const metrics=definitions(etf,sample);
  const data=k=>metrics.find(r=>r.key===k).points;
  assert.equal(data('close').length,6);
  assert.equal(data('unit_nav').length,7);
  assert.equal(data('unit_nav')[3].value,103);
  assert.equal(data('close')[3].date,'2024-07-01');
  assert.ok(Math.abs(data('momentum5_pct')[0].value-100*(1.01**5-1))<1e-8);
  const interrupted=decode({...input,nav_non_sessions:[]},etf);
  studies(interrupted,etf);
  assert.equal(interrupted.at(-1).momentum5_pct,undefined);
  assert.equal(definitions(etf,interrupted)[0].points[3].value,undefined);
}
{
  const fund={kind:'fund',code:'510300.SH'};
  const p={...fund,schema:1,fields:['date','unit_nav','net_asset'],
    rows:[['2015-01-05',1,81],['2015-03-31',1.1,90],['2015-04-01',null,null],['2015-04-02',1.2,null],['2015-06-30',1.3,120]]};
  const fields=definitions(fund,decode(p,fund));
  assert.deepEqual(fields.find(f=>f.key==='net_asset').points.map(r=>r.date),
    ['2015-01-05','2015-03-31','2015-06-30']);
  const daily=fields.find(f=>f.key==='unit_nav').points;
  assert.equal(daily.length,5);
  assert.equal(daily[2].value,undefined);
}
{
  const {benchmarkMetrics}=require('../web/cycle-charts.js');
  const fund={kind:'fund',code:'510300.SH'};
  const p={...fund,schema:1,fields:['date','close','unit_nav','premium_pct'],
    rows:[['2022-07-01',2.35,2.35,0],['2022-07-04',2.384,.5992,null],['2022-07-05',.61,.61,0]],
    benchmark:{...index,reference:index.code,schema:1,name:'沪深300',
      fields:['date','pe_ttm','pe','pb'],missing:['2015-01-06'],
      rows:[['2015-01-05',12,14,2],['2015-01-07',15,null,1.5]]}};
  const data=definitions(fund,decode(p,fund),benchmarkMetrics(p));
  const get=key=>data.find(m=>m.key===key);
  assert.deepEqual(get('premium_pct').points.map(p=>p.value),[0,undefined,0]);
  assert.deepEqual(get('benchmark_pe_ttm').points.map(p=>p.value),[12,undefined,15]);
  assert.match(get('benchmark_pb').note,/沪深300/);
  assert.equal(get('pe_ttm'),undefined);
  assert.deepEqual(benchmarkMetrics({...p,code:'510300.OF'}),[]);
  assert.deepEqual(benchmarkMetrics({...p,benchmark:{...p.benchmark,reference:'000905.SH'}}),[]);
  const hk={kind:'index',schema:1,code:'HKTECH',reference:'HSTECH.HI',fields:['date'],rows:[],
    metrics:[{key:'disclosed_yield',unit:'%',label:'股息率',basis:'按月披露',
      points:[{date:'2025-01-31',value:1},{date:'2025-02-28',missing:true},{date:'2025-03-31',value:1.2}]}]};
  const [m]=benchmarkMetrics({...p,code:'513180.SH',benchmark:hk});
  assert.equal(m.key,'benchmark_disclosed_yield');
  assert.equal(m.points[1].missing,true);
  assert.match(m.basis,/按月披露/);
}
console.log('Cycle reader date selection, units, missing sessions and paired factors passed');

// Two tracks keep a shared time coordinate; a missing observation, zero
// and a date outside the reporting cadence are different states.
{
  const {compareSeries,counterpart}=require('../web/cycle-charts.js');
  const a=[
    {date:'2024-01-02',value:2},{date:'2024-01-03',value:0},
    {date:'2024-01-30',value:4},{date:'2024-02-01',value:8},
    {date:'2024-02-05',value:12}
  ];
  const b=[
    {date:'2024-01-03',value:5},{date:'2024-01-30',missing:true},
    {date:'2024-01-31',value:6},{date:'2024-02-01',value:-10}
  ];
  const twins=(f='day',overlap=false)=>compareSeries([a,b],'2024-01-01','2024-03-01',f,overlap);
  const all=twins();
  assert.equal(all.common,2);assert.equal(all.latest,4);
  assert.deepEqual(all.axis.map(v=>v.date),
    ['2024-01-02','2024-01-03','2024-01-30','2024-01-31','2024-02-01','2024-02-05']);
  assert.deepEqual(all.axis[0].pair,[a[0],undefined]);
  assert.equal(all.axis[2].pair[1].missing,true);
  assert.deepEqual(all.axis[3].pair,[undefined,b[2]]);
  assert.deepEqual(twins('day',true).axis.map(v=>v.pair.map(p=>p.value)),[[0,5],[8,-10]]);
  // Different month ends don't count as the same observation. In
  // common-only mode take the last shared disclosure within that period.
  assert.equal(twins('month').common,0);
  assert.deepEqual(twins('month',true).axis.map(v=>v.date),['2024-01-03','2024-02-01']);
  assert.deepEqual(twins('year',true).axis.map(v=>v.date),['2024-02-01']);
  assert.equal(compareSeries([a,b],'2024-01-30','2024-01-31','day',true).axis.length,0);
  assert.equal(compareSeries([[],b],'2024-01-01','2024-03-01').latest,-1);
  assert.equal(compareSeries([a,[]],'2024-01-01','2024-03-01').axis.length,a.length);
  assert.equal(compareSeries([a,b],'2024-02-01','2024-02-01').common,1);
  for(const freq of ['day','week','month','quarter','year']){
    const rev=compareSeries([b,a],'2024-01-01','2024-03-01',freq,false);
    assert.deepEqual(twins(freq).axis.map(x=>x.t),rev.axis.map(x=>x.t));
    assert.ok(twins(freq,true).axis.every(x=>x.pair[0].date===x.pair[1].date));
  }
  const second=(metric,...choices)=>counterpart([metric,...choices].map(key=>({key,points:a})),metric).key;
  assert.equal(second('close','volume','pe','pe_ttm'),'pe_ttm');
  assert.equal(second('pe_ttm','amount','close'),'close');
  assert.equal(second('close','volume','benchmark_pe'),'benchmark_pe');
  assert.equal(second('close','amount','sample_pe_ttm'),'sample_pe_ttm');
  assert.equal(counterpart([{key:'close',points:a},{key:'pe',points:a.slice(0,1)},
      {key:'amount',points:a}],'close').key,'amount');
  assert.equal(second('cash_yield_7d','unit_nav','cash_income_10000'),'cash_income_10000');
  assert.equal(second('unit_nav','accum_nav','net_asset'),'accum_nav');
  assert.equal(second('trading_amount','financing_balance','pe_ttm'),'pe_ttm');
  assert.equal(second('yield0','yield1'),'yield1');
  assert.equal(second('close','change_pct','volume'),'volume');
  assert.equal(second('close','amount','volume'),'amount');
  console.log('Stacked comparisons use exact dates, independent frequencies and verified fields');
}

async function checkLazyBenchmark(){
  const {loadData,ensureBeta}=require('../web/cycle-charts.js');
  const base={kind:'index',code:'000001.SH'};
  const fixture=spec=>({schema:1,...spec,fields:['date','close','pe_ttm'],
    rows:pair.map(r=>[r.date,r.close,14])});
  const seen=[],saved=global.fetch;
  let refuse=true;
  global.fetch=async url=>{
    seen.push(url);
    if(refuse)throw Error('benchmark unavailable');
    return {ok:true,json:async()=>fixture(index)};
  };
  try{
    const initial=Promise.resolve({ok:true,json:async()=>fixture(base)});
    const d=await loadData(base,false,()=>true,initial);
    assert.deepEqual(seen,[]);
    assert.equal(d.defs[0].key,'close');
    assert.ok(d.defs.some(f=>f.key==='pe_ttm'));
    const length=d.defs.length;
    assert.equal(await ensureBeta(d),false);
    assert.equal(d.defs.length,length);
    refuse=false;
    assert.deepEqual(await Promise.all([ensureBeta(d),ensureBeta(d)]),[true,true]);
    assert.equal(d.defs.length,length+1);
    near(d.defs.at(-1).points.at(-1).value,1);
    assert.equal(await ensureBeta(d),true);
    assert.equal(await loadData(base,false,()=>true).then(x=>x.failed),false);
    assert.deepEqual(seen,Array(2).fill('/data/cycles/index/000300.SH.json'));
  }finally{global.fetch=saved;}
}
checkLazyBenchmark().catch(e=>{console.error(e);process.exitCode=1;});

// A later issuer correction supersedes an estimate without changing the source
// metric. Ordinary monthly TECH observations must stay sparse in both charts.
{
  const old=global.window;
  global.window=globalThis;
  require('../web/cycle-entry.js');
  const pe={key:'pe',unit:'倍',label:'市盈率',points:[
    {date:'2026-11-30',value:12.82},{date:'2026-12-01',value:null,missing:true},{date:'2026-12-02',value:12.5}],
    estimates:[['2026-12-01',12.6,'2026-11-30'],['2026-12-02',12.4,'2026-11-30'],['2026-12-03',12.4,'2026-12-04']]};
  const shown=definitions({kind:'index',code:'HSI'},[],[pe]).find(s=>s.key==='pe');
  assert.deepStrictEqual(shown.points.map(p=>[p.value,p.origin]),[[12.82,'官方'],[12.6,'估算'],[12.5,'官方']]);
  assert.equal(shown.points[1].anchor,'2026-11-30');
  assert.equal(pe.points[1].value,null);
  assert.equal(pe.points[0].origin,undefined);
  const tech={...pe,points:[pe.points[0]],estimates:undefined};
  assert.equal(global.GuanlanCycles.plotPoints(tech),tech.points);
  require('../web/daily-valuations.js');
  const yieldSeries={...pe,key:'disclosed_yield',unit:'%',label:'股息率'};
  assert.deepEqual(global.GuanlanCycles.plotPoints(yieldSeries).map(p=>p.origin),['官方','估算','官方']);
  const packet={kind:'fund',code:'026785.OF',daily_valuations:{
    benchmark:{code:'930050',name:'中证A50',source:'CSI',relation:'product',pair:'930050CNY010',check:{accepted:true},
      rows:[['2026-10-19',16,2.1,null,'TR'],['2026-10-20',15.51,2.71,null,null],['2026-10-21',null,2.69,null,'2026-10-20'],
            ['2026-10-23',15,9,'2026-10-24','2026-10-24'],['2026-11-31',20,4,null,null]]},
    holdings:[['2026-10-19',13,3,'2026-10-20',98,98,'2026-09-30'],
              ['2026-10-20',13,0,'2026-10-20',69,92,'2026-09-30'],
              ['2026-10-21',13,2.3,'2026-10-20',75,61,'2026-09-30']]
  }};
  const book={kind:'fund',code:packet.code,metrics:[{key:'unit_nav',value:1}]};
  const combined=global.GuanlanCycles.withDaily(book,packet);
  assert.equal(book.metrics.length,1);
  assert.equal(global.GuanlanCycles.withDaily({...book,code:'000835.OF'},packet).metrics.length,1);
  for(const code of ['399673','399303','970081','970083','980081','999999']){
    const testPacket={...packet,daily_valuations:{benchmark:{...packet.daily_valuations.benchmark,
      name:'测试指数',source:'CNI',relation:'link',code,rows:[['2026-10-19',null,2.1,null,'TR']]}}};
    const added=global.GuanlanCycles.withDaily(book,testPacket).metrics.find(m=>m.key==='benchmark_issuer_yield');
    if(code==='999999')assert.equal(added,undefined);
    else assert.equal(added.points[0].origin,'估算');
  }
  const spx={kind:'fund',code:'513500.SH',daily_valuations:{benchmark:{
    name:'标普500',code:'SPX',source:'SSGA',relation:'link',rows:[
      ['2026-10-19',21,null,null,null],['2026-10-20',22,1.16,'2026-10-19',null],
      ['2026-10-21',23,1.15,'2026-10-19','2026-10-20']]}}};
  const spxSeries=global.GuanlanCycles.dailyMetrics(spx);
  assert.equal(spxSeries[0].key,'benchmark_pe');
  assert.doesNotMatch(spxSeries[0].label,/TTM/);
  assert.match(spxSeries[1].label,/预示股息率/);
  assert.deepEqual(spxSeries[1].points.map(x=>x.origin),['披露','估算']);
  assert.equal(global.GuanlanCycles.dailyMetrics({...spx,code:'000835.OF'}).length,0);
  assert.equal(global.GuanlanCycles.dailyMetrics({...spx,kind:'index'}).length,0);
  const byKey=k=>combined.metrics.find(m=>m.key===k);
  assert.deepEqual(byKey('benchmark_issuer_yield').points.map(p=>[p.origin,p.value]),[['估算',2.1],['官方',2.71],['估算',2.69]]);
  assert.equal(byKey('benchmark_issuer_pe_ttm').estimated,false);
  assert.equal(byKey('holding_pe_ttm').points.length,1);
  assert.equal(byKey('holding_dv_ttm').points[0].value,0);
  assert.equal(byKey('holding_dv_ttm').points[0].weight_coverage_pct,92);
  assert.equal(byKey('holding_dv_ttm').points[0].estimated,true);
  const spec={kind:'fund',code:packet.code,metrics:combined.metrics};
  const fields=definitions(spec,[],combined.metrics.filter(m=>m.points));
  assert.equal(fields.find(m=>m.key==='benchmark_issuer_yield').points.length,3);
  delete global.GuanlanCycles;
  if(old===undefined)delete global.window;else global.window=old;
}
