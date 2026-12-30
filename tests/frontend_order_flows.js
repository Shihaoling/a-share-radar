'use strict';
const fs=require('node:fs'), assert=require('node:assert/strict'), vm=require('node:vm');
const src=fs.readFileSync('web/daily-flows.js','utf8');
const scope={window:{},dateKey:d=>/^\d{4}-\d{2}-\d{2}$/.test(d)};
vm.runInNewContext(src.replace('window.GuanlanFlowPlot=',
  'window.test={total,entry,check,intradayRows,displayQuote,plotRows,minuteCursor,exchangeRows,directSnapshot,directPoints,behind,contactNeeded,mergeCash}; window.GuanlanFlowPlot='),scope);
const {check,intradayRows,displayQuote,minuteCursor}=scope.window.test;
const day='2026-12-23';
const packet={schema_version:1,currency:'CNY',date:day,source:'https://data.eastmoney.com/zjlx/dpzjlx.html',
  columns:['main','extra','large','medium','small'],history:[['2026-12-22',15,10,5,-5,-10]],
  samples:[['09:30:11',1,1,0,0,-1],['09:31:56',5,2,3,-1,-4]],points:[['09:31',3,1,2,-1,-2]]};
assert.ok(check(packet));
assert.ok(!check({...packet,points:[packet.points[0],packet.points[0]]}));
assert.ok(!check({...packet,columns:['small','medium','large','extra','main']}));
assert.equal(intradayRows(packet).map(r=>r[0]).join(','),'09:30:11,09:31,09:31:56');
packet.points.push(['09:33',29,14,15,-10,-19]);
assert.equal(intradayRows(packet).map(r=>r[0]).join(','),'09:30:11,09:31,09:33');
const cursor=minuteCursor(intradayRows(packet).map(([label,n])=>({label,n})),520);
assert.equal(cursor[2].label,'09:32');
assert.equal(cursor[2].n,null);
const lunch=minuteCursor([{label:'11:29',n:3},{label:'13:02',n:-4}],520);
assert.equal(lunch.slice(-4).map(x=>x.label).join(','),'11:29,11:30,13:01,13:02');
assert.equal(lunch[119].x,260);
assert.equal(displayQuote(null).stamp,undefined);
assert.equal(displayQuote(packet).netOnly[1],29);
packet.snapshot={as_of:'09:32:40'};
assert.equal(displayQuote(packet).stamp,'09:32:40');
assert.equal(displayQuote(packet).netOnly,undefined);
assert.equal(displayQuote(packet,Date.parse(day+'T09:33:55+08:00')).netOnly[1],29);
assert.equal(scope.window.test.contactNeeded(packet,day,Date.parse(day+'T09:33:55+08:00')),false);
assert.equal(scope.window.test.contactNeeded(packet,day,Date.parse(day+'T09:34:01+08:00')),true);
assert.equal(scope.window.test.contactNeeded({...packet,points:[]},day,Date.parse(day+'T09:33:30+08:00')),false);
packet.snapshot.as_of='11:30:00';
packet.points.push(['13:01',20,10,10,1,-21]);
assert.equal(displayQuote(packet).netOnly[1],20);
packet.snapshot.as_of='14:59:56';
packet.history.push([day,22,10,12,2,-24]);
assert.equal(displayQuote(packet).netOnly[1],22);
packet.snapshot.as_of='15:00:00';
assert.equal(displayQuote(packet).snap,packet.snapshot);
const {directSnapshot,directPoints,behind,mergeCash}=scope.window.test;
const now=Date.parse(day+'T13:12:18+08:00');
function rawExchange(m,c){
  const r={f13:m,f12:c,f124:now/1000-m*3,f62:-50000000};
  [[10,45],[15,30],[37,25],[48,10]].forEach(([b,s],i)=>{
    for(const [k,v] of [b,s,b-s].entries())r['f'+(64+i*6+k)]=v*1000000;
  });
  return r;
}
const raw={diff:[rawExchange(1,'000001'),rawExchange(0,'399001')]};
const listed=raw.diff.map(r=>({...r,f14:r.f13===1?'上证指数':'深证成指'}));
const directory={total:3,diff:[{f12:'899050',f13:0},...listed]};
const {exchangeRows}=scope.window.test;
assert.equal(directSnapshot(exchangeRows(directory),day,now).as_of,'13:12:15');
assert.throws(()=>exchangeRows({...directory,total:4}));
assert.throws(()=>exchangeRows({total:2,diff:[listed[0],{...listed[1],f14:'错码'}]}));
const q=directSnapshot(raw,day,now);
assert.equal(q.as_of,'13:12:15');
assert.equal(q.orders.main.net,-100000000);
for(const changed of [{f13:0},{f12:'399001'},{f124:now/1000-15},{f124:now/1000+33},{f65:0},{f62:null},{f72:-30000000}]){
  assert.throws(()=>directSnapshot({diff:[{...raw.diff[0],...changed},raw.diff[1]]},day,now));
}
assert.throws(()=>directSnapshot(raw,day,now+61000));
const line=t=>day+' '+t+',-100000000,76000000,24000000,-30000000,-70000000';
const points=(...labels)=>directPoints({market:1,code:'000001',klines:labels.map(line)},day,'13:12');
assert.equal(points('11:30','13:01','13:12','13:13').length,3);
assert.equal(points('13:12')[0].join(','),'13:12,-100000000,-70000000,-30000000,24000000,76000000');
for(const labels of [['11:48'],['13:12','13:12'],['13:14'],['13:12','13:01']])assert.throws(()=>points(...labels));
const merged=mergeCash({...packet,snapshot:q},{...packet,snapshot:{...q,as_of:'11:30:00'},points:points('13:01')});
assert.equal(merged.snapshot.as_of,'13:12:15');
assert.equal(merged.samples.at(-1)[0],'13:12:15');
assert.equal(merged.points.at(-1)[0],'13:01');
assert.ok(!behind(merged,day,'snapshot',now+57000));
assert.ok(behind(merged,day,'snapshot',now+57001));
assert.ok(behind(merged,day,'points',now));
assert.ok(!behind(null,day,'snapshot',Date.parse(day+'T09:30:59+08:00')));
assert.equal(mergeCash(merged,{date:'2026-12-24',points:[]}).snapshot,undefined);
const {plotRows}=scope.window.test;
const lagging={...packet,snapshot:{...q,as_of:'14:58:42'},points:[['14:59',12,10,2,2,-14]],history:[]};
assert.equal(displayQuote(lagging,Date.parse(day+'T15:00:01+08:00')).stamp,'14:59:00');
const auction={...packet,snapshot:{...q,as_of:'15:00:00'},points:[['15:00',0,0,0,0,0]],closing:'pending'};
const original=JSON.stringify(auction);
for(const mode of [0,1]){
  assert.equal(plotRows(auction,mode,displayQuote(auction)).at(-1)[1],q.orders.main.net);
  const confirmed={...auction,closing:'net'};
  assert.equal(plotRows(confirmed,mode,displayQuote(confirmed)).at(-1)[1],22);
  assert.equal(displayQuote(confirmed).snap,undefined);
}
assert.equal(JSON.stringify(auction),original);
assert.equal(plotRows({...auction,history:[]},1,displayQuote(auction)).length,0);
assert.equal(plotRows({...auction,points:[],samples:[]},0,displayQuote(auction))[0][0],'15:00');

// A full 60-session view never replaces a delayed observation with zero.
{
  const {total}=scope.window.test;
  const legs={buy:13,sell:5,net:8}, both={buy:26,sell:10,net:16,sh:legs,sz:legs};
  const rows=Array.from({length:60},(_,i)=>{
    const date=new Date(Date.UTC(2026,9,i+1)).toISOString().slice(0,10);
    return {date,a:{currency:'CNY',date,main:legs},south:{currency:'HKD',date,...both}};
  });
  assert.equal(total(rows,'main').net,480);
  rows[1].south={date:rows[1].date,closed:true};
  assert.equal(total(rows,'south').net,944);
  assert.equal(total(rows,'south').count,59);
  delete rows[2].south;
  assert.equal(total(rows,'south').message,'数据未齐');
  assert.equal(total(rows,'main').net,480);
  rows[3].a.date=rows[4].date;
  assert.equal(total(rows,'main').message,'数据未齐');
}
