const assert = require('node:assert/strict');
global.window = {};
require('../web/market-pulse.js');
const {read,latestVolume} = window.GuanlanMarketPulse;
const {disclosedBalances}=window.GuanlanMarketPulse;
const receipt={exchanges:['SSE'],financing_by_exchange:{SSE:1152846000000}};
assert.equal(disclosedBalances(receipt),'上交所 11,528.46 亿元');
assert.equal(disclosedBalances({...receipt,exchanges:['BSE']}),'');
assert.equal(disclosedBalances({...receipt,financing_balance:1152846000000}),'');
assert.equal(disclosedBalances({...receipt,financing_by_exchange:{SSE:'1152846000000'}}),'');
const whole={exchanges:['SSE','SZSE','BSE'],financing_balance:2000000000,
  financing_by_exchange:{SSE:1150000000,SZSE:800000000,BSE:50000000}};
assert.equal(disclosedBalances(whole),'上交所 11.50 亿元 · 深交所 8.00 亿元 · 北交所 0.50 亿元');
assert.equal(disclosedBalances({...whole,financing_balance:2000000001}),'');
const day = '2026-12-18', stamp = t=>day+'T'+t+'+08:00';
const row = {date:day,as_of:stamp('10:00:00'),sh_amount:4,sz_amount:5,trading_amount:9,
  sh_volume:2,sz_volume:3,trading_volume:5,advancing:2,flat:1,declining:1,advancing_pct:50,
  estimates:{base_date:'2026-12-17',stock_count:200,pe_ttm:13}};
function sample(now, edits={}, packet={}) {
  return read({source:'sxdata_relay',trade_date:day,market_pulse:{...row,...edits}},packet,Date.parse(stamp(now)));
}
assert.equal(sample('09:59:00'),null);
assert.equal(sample('10:00:44').status,'盘中');
assert.equal(sample('10:03:01').status,'更新延迟');
assert.equal(sample('12:43:19',{as_of:stamp('11:29:55')}).status,'午间休市');
assert.equal(sample('13:01:12',{as_of:stamp('11:29:55')}).status,'更新延迟');
const late={as_of:stamp('14:59:57')};
assert.equal(sample('15:00:00',late).status,'尾盘快照');
const today={date:day};
const reported={advancing_pct:today,trading_volume:today,trading_amount:today};
assert.equal(sample('16:25:07',late,{latest:{...reported,pe_ttm:today}}),null);
const closed=sample('15:01:45',{as_of:stamp('15:00:00'),settled:true});
assert.equal(closed.status,'收盘快照');
assert.equal(sample('15:45:00',late,{latest:{trading_amount:today}}).official,true);
assert.equal(sample('15:10:00',late,{latest:reported}).estimates.pe_ttm,13);
const element=()=>({append(){},replaceChildren(){}});
const ticker=window.GuanlanMarketPulse.bind(element(),element,()=>false);
const before=Object.freeze([{date:'2026-12-17',trading_amount:4}]);
ticker.paint(sample('10:00:20'));
assert.equal(ticker.history(before,'trading_amount'),before);
ticker.paint(closed);
assert.equal(ticker.history(before,'trading_amount').at(-1).date,day);
assert.equal(ticker.history(before,'trading_amount').at(-1).trading_amount,9);
assert.equal(ticker.history(before,'advancing_pct').at(-1).up_count,2);
assert.equal(ticker.history(before,'financing_balance'),before);
const partial=before.concat({date:day,trading_amount:11,sh_amount:5,sz_amount:6,pe_ttm:null});
assert.equal(ticker.history(partial,'trading_amount'),partial);
const estimated=ticker.history(partial,'pe_ttm');
assert.equal(estimated.length,2);
assert.equal(estimated.at(-1).pe_ttm,13);
assert.match(estimated.at(-1).snapshot,/估算/);
assert.equal(partial[1].pe_ttm,null);
const bad=before.concat({date:day,trading_amount:11,sh_amount:5,sz_amount:2});
assert.equal(ticker.history(bad,'trading_amount').at(-1).trading_amount,9);
const {olderFeed,validReading}=window.GuanlanMarketPulse;
const weekend={source:'sxdata_relay',trade_date:'2026-12-19',last_close_pulse:closed.row,nontrading:true};
assert.equal(read(weekend,{},Date.parse('2026-12-18T20:10:00Z')).row.date,day);
const monday={...weekend,trade_date:'2026-12-21',nontrading:false};
const asOfBefore=Date.parse('2026-12-21T01:29:59Z');
assert.equal(read(monday,{},asOfBefore,()=> '2026-12-17'),null);
assert.equal(read(monday,{},asOfBefore,()=>day).estimates,null);
assert.equal(read(monday,{},asOfBefore,d=>d===day?'2026-12-17':day).estimates.pe_ttm,13);
assert.equal(read(monday,{},Date.parse('2026-12-21T01:29:59Z')).status,'收盘快照');
assert.equal(read(monday,{},Date.parse('2026-12-21T01:30:00Z')),null);
assert.equal(read(monday,{},Date.parse('2026-12-21T09:30:00Z')),null);
assert.equal(read({...weekend,last_close_pulse:row},{},Date.parse('2026-12-19T10:00:00Z')),null);
const newer={trade_date:day,market_pulse:closed.row};
assert.ok(olderFeed({trade_date:day,market_pulse:row},newer));
assert.ok(olderFeed({trade_date:day},newer));
assert.ok(!olderFeed(monday,newer));
assert.ok(olderFeed({methodology:{},latest:{a:{date:'2026-12-17'}}},{methodology:{},latest:{a:{date:day}}}));
const leverage={financing_pct:10,financing_balance:100,market_cap:1000,exchanges:['SSE','SZSE','BSE']};
assert.ok(validReading(leverage,'financing_pct'));
assert.ok(!validReading({...leverage,market_cap:800},'financing_pct'));
assert.ok(!validReading({...leverage,exchanges:['SSE']},'financing_balance'));
for(const invalid of [{exchanges:undefined},{market_cap:undefined},{financing_balance:null},{_snapshots:{market_cap:'估算'}}])
  assert.ok(!validReading({...leverage,...invalid},'financing_pct'));
const handover={...closed.row,estimates:{...row.estimates,observations:{pe_ttm:{as_of:stamp('14:59:55'),stock_count:178}}}};
ticker.paint(sample('15:00:22',handover));
assert.equal(ticker.history(partial,'pe_ttm').at(-1).snapshot,'估算 · 14:59:55');
assert.equal(ticker.history(before,'trading_amount').at(-1).snapshot,'收盘快照 · 15:00:00');
for(const as_of of [stamp('15:00:01'),'2026-12-17T15:00:00+08:00',stamp('12:00:00'),'wrong']){
  handover.estimates.observations.pe_ttm.as_of=as_of;
  assert.equal(sample('15:00:22',handover).estimates,null);
}
ticker.paint(null);
assert.equal(ticker.history(before,'trading_amount'),before);
assert.equal(sample('10:02:10',{as_of:'2026-12-17T10:02:10+08:00'}),null);
assert.equal(sample('10:02:10',{trading_volume:300}),null);
assert.equal(sample('10:02:10',{advancing_pct:100}),null);
assert.equal(sample('10:02:10',{estimates:{base_date:day}}).estimates,null);
assert.equal(latestVolume({history:[row,{...row,sz_volume:null}]}),row);
assert.equal(read({source:'sxdata_relay',trade_date:day,market_pulse:row},{},Date.parse('2026-12-19T10:00:00+08:00')),null);
console.log('market pulse: clock, freshness, coverage, handoff and totals passed');

// The same date guard covers both the small opening snapshot and a fully
// loaded prior close. A missing current-day volume is not a current zero.
{
  const source=require('node:fs').readFileSync('web/app.js','utf8');
  const from=source.indexOf('const intradayVolume='), to=source.indexOf('const volumeLink=',from);
  assert.ok(from>0&&to>from);
  const display=Function('pulse','loadedVolume','state','currentOpening','expectedIndexSession',
    source.slice(from,to)+'return volume;');
  const prior={...row,date:'2026-12-17'};
  const today=()=>day, closed=()=>null;
  const opening=()=>({volume:prior});
  assert.equal(display(null,null,{},opening,today),null);
  assert.equal(display(null,prior,{marketFundamentals:{}},opening,today),null);
  assert.equal(display({row},prior,{},opening,today),row);
  assert.equal(display(null,prior,{},opening,closed),prior);
  assert.equal(display(null,null,{},opening,closed),prior);
  const final={...row,settled:true};
  assert.equal(display({row},final,{},opening,today),final);
}
