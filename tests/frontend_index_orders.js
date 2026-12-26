'use strict';
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const ctx={window:{},dateKey:v=>typeof v==='string'&&/^\d{4}-\d\d-\d\d$/.test(v)};
vm.runInNewContext(fs.readFileSync('web/index-orders.js','utf8').replace(
  'window.GuanlanIndexOrders={','window.test={alignChart,valid,series,lookup,elapsed,lag,current,minuteBars,minuteSlot,slotLabel,mergeLocal,netMinutes,minuteView};window.GuanlanIndexOrders={'),ctx);
const {valid,series,lookup,elapsed,lag,current,minuteBars,minuteSlot,slotLabel,mergeLocal,netMinutes}=ctx.window.test;
const day='2026-12-24',prev='2026-12-23',code='sh000300';
const legs=[10,45,15,30,37,25,48,10].map(v=>v*1e6);
const nets=[-50,-35,-15,12,38].map(v=>v*1e6);
const p={schema_version:1,date:day,code,currency:'CNY',columns:['main','extra','large','medium','small'],
  source:'https://emdatah5.eastmoney.com/dc/zjlx/index',source_time:day+'T15:03:00+08:00',
  history:[[prev,...nets],[day,...nets,...legs]],samples:['09:30:18','10:00:45','11:30:00','13:00:15','15:00:00'].map(t=>[t,...legs])};
assert.ok(valid(p,code,day));
for(const test of [{code:'sh000001'},{source:'other'},{currency:'HKD'},{columns:p.columns.slice(1)},
  {date:'2026-12-25'},{samples:[['12:12:13',...legs]]},{samples:[...p.samples,p.samples[0]]},
  {samples:[['10:00:00',-1,...legs.slice(1)]]},{history:[[day,...nets,...legs.slice(1)]]},
  {history:[[day,...nets,9999,...legs.slice(1)]]},{history:[[day,...nets.map(x=>x*2),...legs]]}]){
  assert.equal(valid({...p,...test},code,day),false,JSON.stringify(test));
}
assert.equal(valid({...p,code:'HSI'},'HSI',day),false);
assert.equal(elapsed('09:30:00'),0);
assert.equal(elapsed('11:30:00'),.5);
assert.equal(elapsed('13:00:00'),.5);
assert.equal(elapsed('15:00:00'),1);
assert.equal(lag('13:00:47','11:30:00'),47);
assert.equal(lag('12:59:00','11:29:35'),25);
const days=['2026-12-22',prev,day];
const axis={dailyDays:days,w:620,left:8,right:56};
assert.equal(series(p,prev,days,0).length,0);
for(let i=0;i<5;i++){
  const rows=series(p,day,[],i);
  assert.equal(rows.length,5);
  assert.equal(rows.at(-1).net,nets[i]);
  assert.equal(rows.at(-1).buy,(i?legs[2*i-2]:legs[0]+legs[2]));
  assert.equal(rows[0].buy-rows[0].sell,nets[i]);
  const daily=series(p,'',days,i);
  assert.equal(daily.length,2);
  assert.equal(daily[0].x,.5);
  assert.equal(daily[0].buy,undefined);
  assert.equal(daily[0].net,nets[i]);
  assert.equal(daily[1].sell,rows[0].sell);
  assert.equal(lookup(daily,'',{sample:{date:prev}},axis),daily[0]);
  assert.equal(lookup(daily,'',{x:8},axis),undefined);
  assert.equal(lookup(daily.slice(0,1),'',null,axis),null);
}
const rows=series(p,day,[],0);
const tick=seconds=>lookup(rows,day,{sample:{seconds}},axis);
assert.equal(tick(17),null);
assert.equal(tick(18),rows[0]);
assert.equal(tick(79),null);
assert.equal(tick(1800+44),null);
assert.equal(tick(1800+45),rows[1]);
assert.equal(tick(210*60+2),null);
assert.equal(tick(210*60+19),rows[3]);
assert.equal(lookup(rows,day,{x:286},axis),rows[2]);
assert.equal(lookup(rows,day,null,axis).stamp,'15:00:00');
const missing=series({...p,history:[[day,...nets]]},day,[],0).at(-1);
assert.equal(missing.buy,undefined);
assert.equal(missing.net,nets[0]);
assert.equal(current(p,{date:prev}),false);
assert.equal(current(p,{...p,source_time:day+'T10:00:45+08:00'}),false);
assert.equal(current(p,{...p,date:'2026-12-25',source_time:undefined}),true);

// A 30-second observation is a provisional bar only while that minute
// is forming. A later complete boundary replaces it rather than adding it.
const at=t=>day+'T'+t+'.000Z'; // China wall clock as passed by clock()
const sample=(t,n)=>[t,...legs.map(v=>v*n)];
const inspect=(samples,t='17:00:00',tier=0,history=[])=>minuteBars({date:day,samples,history},day,tier,at(t));
const start=sample('09:30:03',1),half=sample('09:30:33',2),end=sample('09:31:03',4);
const forming=inspect([start,half],'09:30:43');
assert.equal(forming.length,1);
assert.equal(forming[0].span,33);
assert.equal(forming[0].partial,true);
assert.equal(forming[0].buy,50e6);
assert.equal(inspect([start,half],'09:31:25').length,0);
assert.equal(inspect([start,half],'09:30:11').length,0);
assert.equal(inspect([half,end]).length,0);
for(let i=0;i<5;i++){
  const rows=inspect([start,half,end],'09:31:11',i);
  assert.equal(rows.length,1);
  const r=rows[0];
  assert.equal(r.buy,4*(i?legs[2*i-2]:legs[0]+legs[2]));
  assert.equal(r.sell,4*(i?legs[2*i-1]:legs[1]+legs[3]));
  assert.equal(r.net,r.buy-r.sell);
  assert.equal(r.partial,false);
  assert.equal(r.span,63);
  assert.equal(r.slot,0);
  assert.equal(r.start,'09:30:00');
  assert.equal(r.anchor,start[0]);
  assert.equal(r.opening,true);
  assert.equal(r.stamp,end[0]);
}
const broken=sample('09:31:03',4);
broken[1]=start[1]-1;
assert.equal(inspect([start,broken]).length,0); // one leg corrected even if main grew
assert.equal(inspect([start,broken],'09:33:43',2).length,1);
assert.equal(inspect([start,sample('09:31:23',4)]).length,0);
const gap=inspect([start,half,sample('09:32:00',10),sample('09:33:02',12)]);
assert.equal(gap.length,1);
assert.equal(gap[0].slot,2);
assert.equal(gap[0].buy,50e6);
assert.equal(inspect([sample('11:30:00',1),sample('13:00:03',10)]).length,0);
assert.equal(inspect([sample('15:00:00',1)]).length,0);
assert.equal(inspect([sample('14:59:03',1),sample('15:00:00',2)],'16:00:00',0,[[day,...nets]]).length,0);
assert.equal(minuteBars(p,prev,0,at('15:20:01')).length,0);
const tape=[];
let tickNo=0;
for(const open of [570,780]){
  for(let j=0;j<=240;j++){
    const s=open*60+j*30+(j===240?0:3);
    const t=[Math.floor(s/3600),Math.floor(s%3600/60),s%60].map(x=>String(x).padStart(2,'0')).join(':');
    tape.push(sample(t,++tickNo));
  }
}
assert.ok(valid({...p,samples:tape,history:[]},code,day));
const full=inspect(tape);
assert.equal(full.length,240);
for(let i=0;i<240;i++){
  const r=full[i];
  assert.equal(r.slot,i);
  assert.equal(r.buy,i%120?50e6:75e6);
  assert.equal(r.sell,i%120?150e6:225e6);
  assert.equal(minuteSlot({x:axis.left+(axis.w-axis.left-axis.right)*r.x},axis),i);
}
for(const [sec,n,label] of [[0,0,'09:30–09:31'],[7200,119,'11:29–11:30'],[12600,120,'13:00–13:01'],[19800,239,'14:59–15:00']]){
  assert.equal(minuteSlot({sample:{seconds:sec}},axis),n);
  assert.equal(slotLabel(n),label);
}
for(let tier=0;tier<5;tier++){
  const bars=inspect(tape,'17:00:00',tier);
  assert.equal(bars.filter(r=>r.opening).length,1);
  assert.equal(bars.reduce((sum,r)=>sum+r.net,0),nets[tier]*tickNo);
}
// Local fallback is temporary, isolated by ticker and date. On recovery
// prefer a corrected publisher sample to a browser tick in the same slot.
const local={...p,samples:[start,half,end],source_time:day+'T09:31:03+08:00'};
const cloud={...p,samples:[sample('09:30:02',2),sample('09:32:02',7)],history:[]};
const merged=mergeLocal(cloud,local);
assert.equal(merged.samples.map(r=>r[0]).join(','),'09:30:02,09:30:33,09:31:03,09:32:02');
assert.equal(merged.samples[0][1],2*legs[0]);
assert.equal(inspect(merged.samples).length,2);
assert.equal(mergeLocal(cloud,{...local,date:prev}),cloud);
assert.equal(mergeLocal(cloud,{...local,code:'sz399001'}),cloud);
assert.equal(mergeLocal(cloud,null),cloud);
assert.equal(cloud.samples.length,2);

// Recovered minutes never produce synthetic buys or sells. The first bar
// includes the open and 13:01 compares with the morning's closing balance.
const points=full.map(({slot})=>[slotLabel(slot).slice(-5),...nets.map(v=>v*(slot+1))]);
const recovered={...p,history:[[day,...nets.map(x=>x*240)]],
  minute_net:{date:day,method:'pair_checked_cumulative',verified_with:'sz399006',points}};
for(let tier=0;tier<5;tier++){
  const minute=netMinutes(recovered,day,tier);
  assert.equal(minute.length,240);
  for(let j=0;j<240;j++){
    assert.equal(minute[j].net,nets[tier]);
    assert.equal(minute[j].buy,undefined);
    assert.equal(minute[j].sell,undefined);
    assert.equal(minute[j].start+'–'+minute[j].stamp,slotLabel(j));
  }
  assert.equal(minute.reduce((total,r)=>total+r.net,0),points.at(-1)[tier+1]);
  const {minuteView}=ctx.window.test;
  const gross=inspect(tape,'17:00:00',tier).filter(r=>r.slot%2===0);
  const mixed=minuteView(gross,minute);
  assert.equal(mixed.length,240);
  assert.equal(new Set(mixed.map(r=>r.slot)).size,240);
  assert.equal(mixed[0],gross[0]);
  assert.equal(mixed[1].buy,undefined);
  assert.equal(mixed[1].sell,undefined);
  assert.equal(mixed[1].net,nets[tier]);
  assert.equal(minuteView(gross,minute,true),minute);
  assert.equal(minuteView(gross,[]),gross);
  assert.equal(minuteView([],minute),minute);
}
assert.equal(netMinutes(p,day,0).length,0);
assert.equal(netMinutes(recovered,prev,0).length,0);
assert.equal(netMinutes({...recovered,history:p.history},day,0).length,0);
for(const bad of [{date:prev},{method:'unknown'},{verified_with:code},{verified_with:'other'},
  {points:points.slice(1)},{points:[points[1],...points.slice(1)]},
  {points:[['09:31',1,2,3,4,5],...points.slice(1)]}]){
  const broken={...recovered,minute_net:{...recovered.minute_net,...bad}};
  assert.equal(netMinutes(broken,day,0).length,0);
}

// A ResizeObserver delivery must not synchronously change the price chart
// or the layout of the surrounding dashboard. Coalesce repeated notifications.
{
  let notify, reads=0, width=0;
  const frames=[];
  ctx.ResizeObserver=class {constructor(fn){notify=fn;}observe(n){assert.equal(n,price);}};
  ctx.requestAnimationFrame=fn=>frames.push(fn);
  const price={viewBox:{baseVal:{height:50,width:200}},get clientWidth(){reads++;return 650;},clientHeight:115};
  const style={set width(w){width=w;},get width(){return width;}};
  const host={isConnected:true};
  ctx.window.test.alignChart({price,plot:{style},host});
  notify();notify();
  assert.deepEqual([width,reads,frames.length],[0,0,1]);
  frames.shift()();
  assert.equal(width,'460px');
  notify();
  host.isConnected=false;
  frames.shift()();
  assert.equal(reads,1);
}
