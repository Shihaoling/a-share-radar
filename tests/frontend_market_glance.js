'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
global.window = {dispatchEvent(){}};
require('../web/market-pulse.js');
require('../web/market-fundamentals.js');
const {glanceSeries} = window.GuanlanFundamentals;
const date=i=>'2026-12-'+(10+i);
const history=Array.from({length:9},(_,i)=>({
  date:date(i),pe_ttm:10+i, dividend_yield:3+i/10,
  sh_amount:60,sz_amount:40+i,trading_amount:100+i,amount_basis:i<3?'early':'late',
  up_count:25,down_count:30,flat_count:45,advancing_pct:25,
  exchanges:['SSE','SZSE','BSE'],financing_balance:200+i**2,
}));
const packet={history};
const bonds={years:{2026:history.map((x,i)=>({date:x.date,rates:[0,0,0,0,2+i/20]}))}};
const initial=glanceSeries(packet,null,bonds);
assert.equal(initial.trading_amount.n,6);
assert.equal(initial.pe_ttm.n,9);
assert.equal(initial.pe_ttm.rank,null);
assert.equal(initial.margin_change.value,15);
assert.equal(initial.spread.value,history[8].dividend_yield-2.4);
assert.equal(glanceSeries(packet,null,bonds),initial);
const final={...history.at(-1),trading_amount:1200,pe_ttm:null,exchanges:['SSE'],dividend_yield:null,advancing_pct:null};
const partial={history:history.slice(0,-1).concat(final)};
const at=date(8)+'T14:59:54+08:00';
const live={row:{as_of:at,date:date(8),sh_amount:61,sz_amount:59,trading_amount:120,
  advancing:60,declining:35,flat:5,advancing_pct:60},status:'尾盘快照',stamp:'14:59:54',
  estimates:{pe_ttm:16.7,observations:{pe_ttm:{as_of:date(8)+'T14:59:51+08:00'}}}};
const held=glanceSeries(partial,live,bonds);
assert.equal(held.trading_amount.value,120);
assert.equal(held.advancing_pct.value,60);
assert.equal(held.pe_ttm.value,16.7);
assert.match(held.pe_ttm.last.snapshot,/14:59:51/);
assert.equal(held.pe_ttm.rank,null);
assert.equal(held.trading_amount.rank,null);
assert.equal(held.margin_change.last.date,date(7));
assert.equal(held.margin_change.value,13);
assert.equal(held.spread.last.date,date(7));
assert.equal(glanceSeries(packet,live,bonds).trading_amount.value,108);
assert.equal(glanceSeries(packet,live,bonds).pe_ttm.value,18);
assert.equal(glanceSeries(packet,live,null).spread,undefined);
assert.equal(glanceSeries({history:history.slice(0,1)},null,bonds).margin_change,undefined);
assert.equal(glanceSeries(null,null,null).pe_ttm,undefined);
assert.equal(glanceSeries(null,live,null).advancing_pct.value,60);
const latest=history.slice(6);
assert.equal(glanceSeries({history:latest},null,bonds,()=>date(6)).margin_change.last.date,date(7));
assert.equal(glanceSeries(packet,null,{years:{2026:bonds.years[2026].slice(0,5)}}).spread.last.date,date(4));
// Short or differently dated readings cannot stand in for the verified three-year rank.
const longHistory=[];
for(let t=Date.parse('2026-12-18');longHistory.length<728;t-=86400000){
  const d=new Date(t);
  if(d.getUTCDay()%6)longHistory.unshift({date:d.toISOString().slice(0,10),pe_ttm:20});
}
const last=longHistory.at(-1);
const sample={from:longHistory[0].date,through:last.date,valid_days:628,total_days:728,percentile:34.2};
const valuation={id:'valuation',date:last.date,pe_ttm:last.pe_ttm,history:sample};
const longPacket={history:longHistory};
const pe=(row)=>glanceSeries(longPacket,null,null,null,{signals:[row]}).pe_ttm;
assert.equal(pe(valuation).rank,34.2);
assert.equal(pe(valuation).n,628);
for(const row of [{...valuation,date:date(6)},{...valuation,pe_ttm:20.01},
    {...valuation,history:{...sample,through:date(6)}},{...valuation,history:{...sample,valid_days:20}},
    {...valuation,history:null}])assert.equal(pe(row).rank,null);
const fundamentals=fs.readFileSync(require.resolve('../web/market-fundamentals.js'),'utf8');
const helpers=new Function('window','const {number,validReading}=window.GuanlanMarketPulse;const view={averages:{}};'+
  fundamentals.slice(fundamentals.indexOf('function valueOf('),fundamentals.indexOf('function volumeBasisSummary('))+
  fundamentals.slice(fundamentals.indexOf('function referenceLines('),fundamentals.indexOf('function chart('))+
  'return referenceLines;')(window);
const nodes={};
const el=(_,attr={})=>nodes[attr.id||attr.class]={...attr,append(){},setAttribute(){}};
const overlay=helpers([...history,{date:date(9),pe_ttm:32,snapshot:'估算'}],
  {key:'pe_ttm',digits:2,unit:'倍'},el,el,el(),n=>n,n=>n,()=>{});
nodes['fundamental-mean-5'].onClick();
assert.match(overlay.update(history.length-1),/100.0%/);
assert.equal(overlay.update(history.length),'5日均 —，区间分位 —');
// Direct disclosures must not normalize malformed calendar days, allow
// ambiguous IDs or carry a previous company's ID into the ordinary list.
const code=fs.readFileSync('web/app.js','utf8');
{
  const text=fs.readFileSync('web/section-pages.js','utf8');
  const updates=Function(text.slice(text.indexOf('function timelineUpdates('),text.indexOf('function liveTimeline('))+'return timelineUpdates;')();
  const previous={ids:['a','b','c','d'],pending:[]};
  assert.deepEqual(updates(['a','late','b','c','d'],previous,3),['late']);
  assert.deepEqual(updates(['a','b','c','late','d'],previous,3),[]);
  assert.deepEqual(updates(['d','a','c','b'],previous,3),[]);
  assert.deepEqual(updates(['b','c','d'],previous,3),[]);
  const pending={ids:['a','late','b','c'],pending:['late']};
  assert.deepEqual(updates(pending.ids,pending,3),['late']);
  assert.deepEqual(updates(['new','a','late','b','c'],pending,3),['new','late']);
  assert.deepEqual(updates(['a','b','c'],pending,3),[]);
}
const fromUrl=new Function('location','URLSearchParams','dateKey','chinaDay',
  code.slice(code.indexOf('function noticeLink()'),code.indexOf('function changeListPage('))+
  'return [noticeLink(),directoryRoute("news")];');
const test=(query,hash='#news-announcements')=>fromUrl({hash,search:query},URLSearchParams,
  d=>/^\d{4}-\d\d-\d\d$/.test(d),()=>date(9));
const id='ffdaaabbccddee00',url='?announcement='+id;
assert.deepEqual(test(url+'&day='+date(8)),[{id,day:date(8)},'/#news']);
assert.deepEqual(test(url+'&view=current'),[{id,day:null},'/?view=current#news']);
for(const bad of [url+'&day=2026-02-30',url+'&day=2026-12-21',url+'&day=',url+'0',url+'&announcement='+id,
    url+'&day='+date(2)+'&day='+date(3),url+'&day=../../',url+'/etc']){
  assert.equal(test(bad)[0],null);
}
assert.equal(test(url,'#overview')[0],null);
const storyUrl=new Function('location','URLSearchParams','dateKey','chinaDay',
  code.slice(code.indexOf('function noticeLink()'),code.indexOf('function changeListPage('))+
  'return [storyLink(),directoryRoute("news-policy")];');
const item='channel-news-'+'f'.repeat(24),path='?story='+item+'&day='+date(6);
const directStory=(search,hash='#news')=>storyUrl({hash,search},URLSearchParams,
  d=>/^\d{4}-\d\d-\d\d$/.test(d),()=>date(9));
assert.deepEqual(directStory(path+'&a=1'),[{id:item,day:date(6)},'/?a=1#news-policy']);
for(const bad of [path+'&story='+item,path+'&day='+date(6),path+'&announcement='+id,path.replace(date(6),'2026-02-30'),
    '?story='+item,path.replace(item,'..%2Fother'),path.replace('channel','user')]){
  assert.equal(directStory(bad)[0],null);
}
assert.equal(directStory(path,'#news-announcements')[0],null);
console.log('Market overview, synchronized daily readings and disclosure routes passed');
