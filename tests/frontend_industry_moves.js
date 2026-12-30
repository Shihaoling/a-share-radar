'use strict';
const assert = require('node:assert/strict');
global.window = {};
require('../web/industry.js');
const {movement,moveRule} = window.GuanlanIndustries;
const id='801010.SI',day='2026-12-30';
const time=t=>day+'T'+t+'+08:00';
const now=Date.parse(time('13:15:00'));
const q={day,estimate:true,value:2};
const estimate={id,basis:'constituent_estimate',weight_coverage:.89,sample_size:10,sample_count:9,price:101,
  quote_date:day,quote_timestamp:time('13:14:40'),estimate_phase:'intraday'};
const series={source:'sxdata_relay',trade_date:day,series:{[id]:[[time('13:09:40'),100],[time('13:14:35'),102]]}};
const m=(quote,stock,feed,at=now)=>movement(id,{...q,...quote},{...estimate,...stock},feed,at);
assert.match(moveRule,/2%.*5 分钟.*1%/);
assert.equal(m().period,'当日');
assert.equal(m({value:-2}).up,false);
assert.equal(m({value:-1.9999}),null);
assert.equal(m({value:.4},null,series).period,'约 5 分钟');
assert.equal(m({value:.4},{price:99},series).up,false);
assert.equal(m({value:.4},{price:100.999},series),null);
assert.equal(m({value:0},{price:101}, {...series,source:'untrusted'}),null);
assert.equal(m({value:0},null,{...series,trade_date:'2026-12-29'}),null);
assert.equal(m({value:0},null,{...series,series:{[id]:[[time('13:10:11'),34]]}}),null);
assert.equal(m({value:0},null,{...series,series:{[id]:[[time('13:09:10'),34]]}}).up,true);
assert.equal(m({value:0},null,{...series,series:{[id]:[[time('13:09:09'),34]]}}),null);
for (const props of [{weight_coverage:.79},{weight_coverage:2},{sample_count:0},{sample_count:11},
  {basis:'proxy'},{id:'801020.SI'},{quote_date:'2026-12-29'},{quote_timestamp:time('13:11:58')},
  {quote_timestamp:time('13:15:01')},{quote_timestamp:time('12:58:00')}]){
  assert.equal(m({},props,series),null);
}
for(const patch of [{value:NaN},{value:Infinity},{value:null},{day:'2026-12-29'},{proxy:true},{estimate:false}]){
  assert.equal(m(patch,null,series),null);
}
for (const code of ['000999.SH','899001.TI','888888.SI'])assert.equal(movement(code,q,{...estimate,id:code},series,now),null);
const noon=Date.parse(time('12:45:00')),lunchEnd=Date.parse(time('13:01:00'));
assert.equal(m({},{quote_timestamp:time('11:30:00')},series,noon).period,'当日');
assert.equal(m({},{quote_timestamp:time('11:30:00')},series,lunchEnd),null);
assert.equal(m({value:.5},{quote_timestamp:time('13:00:20')},{...series,series:{[id]:[[time('11:29:00'),34]]}},lunchEnd),null);
const close={estimate:false,value:-3.14,quote:{daily:true,trusted:true}};
assert.equal(m(close,null,series),null);
const after=Date.parse(time('15:20:00'));
assert.equal(m(close,null,series,after).detail,'当日 -3.14%（申万收盘）');
assert.equal(m({estimate:false,quote:{daily:true,trusted:false}},null,series,after),null);
assert.equal(m({},{quote_timestamp:time('15:00:00'),estimate_phase:'close'},series,after).basis,'权重股估算');
assert.equal(m(close,null,series,after+86400000),null);
console.log('Industry badges: thresholds, clocks, coverage, close precedence and invalid inputs passed');
