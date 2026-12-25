const assert = require('node:assert/strict');
global.window = {};
require('../web/funds/names.js');
const currency = window.GuanlanFundNames.currency;
assert.equal(currency('中概互联网联接人民币A'), '人民币');
assert.equal(currency('海外精选（美元现汇）C'), '美元');
assert.equal(currency('全球成长-A（HKD）'), '港元');
assert.equal(currency('美元债券人民币C'), '人民币');
assert.equal(currency('美元债券A'), '披露币种');
require('../web/funds/fund-cache.js');
const {search} = window.GuanlanFundCache;
const rows = [
  {name:'南方中证500ETF',code:'510500.SH',aum:1000},
  {name:'中证A500ETF',code:'999999.SH',aum:900},
  {name:'中证A50ETF联接-C',code:'021178.OF',aum:30},
  {name:'平安中证A50ETF',code:'159593.SZ',aum:40, manager:'平安基金'},
  {name:'中证50ETF',code:'000001.SH',aum:1},
  {name:'其他基金',code:'000002.SH',aum:2,index_name:'中证A50'},
  {name:'其他基金',code:'000003.SH',aum:3,tags:[{name:'中证50指数'}]},
];
const bySize = (a,b) => b.aum-a.aum;
const ids = (term, compare=bySize) => search(rows.slice(),term,compare).map(f=>rows.indexOf(f));
assert.deepEqual(ids('中证50'), [6,4,3,2,5,0]);
assert.deepEqual(search([rows[0]],'中证50',bySize,true),[]);
assert.deepEqual(search([rows[1]],'中证A50',bySize,true),[]);
assert.deepEqual(ids('中证 ５０'), ids('中证50'));
assert.deepEqual(ids('中证50',(a,b)=>a.aum-b.aum), [4,6,5,2,3,0]);
assert.deepEqual(ids('中证500'), [0]);
assert.deepEqual(ids('中证a50'), [3,2,5,1]);
assert.deepEqual(ids('中证A500'), [1]);
assert.deepEqual(ids('中证50ETF'), [4,3,2]);
assert.deepEqual(ids('平安基金'), [3]);
assert.deepEqual(ids('159593.sz'), [3]);
assert.deepEqual(ids(''), [0,1,3,2,6,5,4]);
assert.deepEqual(ids('中证'), [0,1,3,2,6,5,4]);
assert.deepEqual(ids('中证50+'), []);
assert.deepEqual(ids('中证50'), [6,4,3,2,5,0]);
const international = ['富时中国A50指数', 'MSCI中国A50互联互通', '沪深300ETF', '中证A500ETF']
  .map((name,i) => ({name, code:String(i).padStart(6,'0')+'.OF'}));
for (const [term, expected] of [['富时A50',0],['FTSE China A50',0],['MSCI A50',1],['沪深三百',2],['０００００３．ｏｆ',3]]) {
  assert.deepEqual(search(international.slice(),term,()=>0),[international[expected]]);
}
assert.deepEqual(search(international.slice(),'中证50',()=>0),[]);
const overlap = [
  {name:'甲基准ETF',code:'510001.SH',index_code:'510300.SH',aum:1200},
  {name:'大额甲沪深300ETF',code:'510002.SH',aum:1100},
  {name:'甲沪深300ETF',code:'510300.SH',aum:200},
];
for (const q of ['510300','５１０３００．ＳＨ','甲沪深300ETF']) {
  assert.equal(search(overlap,q,bySize)[0].code,'510300.SH');
}
console.log('Fund search numeric boundaries, aliases and sorting passed');

{
  const samples = ['易方达中证海外中国互联网50ETF联接(QDII)-A-CNY','其他互联网基金','中国互联网50ETF','恒生科技指数联接'].map((name,i)=>({name,code:'00000'+i+'.OF'}));
  for (const term of ['中概互联','中概互联网','中概互联ETF','中概互联50'])
    assert.deepEqual(search(samples.slice(),term,()=>0), [samples[0],samples[2]]);
  assert.deepEqual(search(samples.slice(),'中概互联网联接',()=>0), [samples[0]]);
  assert.deepEqual(search(samples.slice(),'恒科',()=>0), [samples[3]]);
  const {listedQuote} = window.GuanlanFundCache, fund={code:'513050.SH',price_date:'2026-12-18',price:1};
  const as_of='2026-12-21T14:50:00+08:00',now=Date.parse(as_of);
  const quote={price:1.03,pre_close:1,as_of};
  const packet={source:'rt_etf_k',trade_date:'2026-12-21',items:{[fund.code]:{quote,amount:{as_of,value:5050}}}};
  const live=listedQuote(packet,fund,now);
  assert.equal(live.turnover,5050);assert.equal(live.pct.toFixed(2),'3.00');
  assert.equal(listedQuote(packet,fund,now-100),null);
  assert.equal(listedQuote(packet,{...fund,price_date:'2026-12-21',price_kind:'daily_close'},now),null);
  assert.equal(listedQuote({...packet,trade_date:'2026-12-22'},fund,now),null);
  assert.equal(fund.price,1);
}

{
  const bars=window.GuanlanFundCache.listedBars;
  const code='513050.SH',old='2026-12-18',day='2026-12-21',fund={code,list_date:'2017-01-18'};
  const q={day,price:.881,as_of:day+'T15:00:02+08:00',pct:3.16,volume:2400,turnover:2434};
  const days=[{date:'2017-01-16',close:{[code]:9}},{date:old,close:{[code]:.854}}];
  const now=Date.parse(day+'T15:05:02+08:00');
  assert.equal(bars(days,fund,q,now).at(-1).provisional,true);
  assert.equal(bars(days,fund,q,now-400000).length,1);
  for(const change of [{volume:0},{time_basis:'observation'},{as_of:day+'T14:56:03+08:00'},{price:0}]){
    assert.equal(bars(days,fund,{...q,...change},now).length,1);
  }
  const closed={...fund,price_date:day,price_kind:'daily_close',price:.884};
  assert.equal(bars(days,closed,q,now).at(-1).close,.884);
  assert.equal(bars(days,closed,null,now).length,2);
  assert.equal(bars(days,{...closed,price_kind:'trade'},null,now).length,1);
  assert.equal(bars([...days,{date:day,close:{[code]:.883}}],closed,q,now).at(-1).close,.883);
  assert.equal(bars([...days,{date:day,close:{[code]:.884}}],{...closed,pct_chg:1.25},null,now).at(-1).change_pct,1.25);
  assert.equal(days.length,2);
}

// Opening a compact ETF card before the complete directory must not lose
// the issuer's share basis, and an unreported class must never inherit it.
{
  const {moneyValue}=window.GuanlanFundCache;
  const row={code:'511990.SH',name:'某某货币ETF-A',found_date:'2016-10-02'};
  const item={day:'2020-06-01',shares:100,income:0,annual_pct:1.001};
  const data={ [row.code]:item };
  assert.deepEqual(moneyValue(row,data),{day:'2020-06-01',income:'0.0000 元',basis:'每百份',annual:'1.0010%'});
  assert.equal(moneyValue({...row,code:'511990.OF',category:'货币型'},data),undefined);
  assert.equal(moneyValue({...row,name:'某某股票ETF'},data),undefined);
  for (const day of ['2099-05-01','2016-09-30','2020-02-31']) {
    assert.equal(moneyValue(row,{[row.code]:{...item,day}}),undefined);
  }
  assert.equal(moneyValue(row,{[row.code]:{...item,shares:1000000}}).basis,'每百万份');
  assert.equal(moneyValue(row,{[row.code]:{...item,annual_pct:null}}).annual,'');
}

{
  const grouped = ['中证海外中国互联网50ETF联接(QDII)-A-CNY','中证海外中国互联网50ETF联接(QDII)-C-CNY',
    '中证海外中国互联网50ETF联接(QDII)-A-USD','华夏恒生科技ETF(QDII)','恒生ETF','中证港股通互联网ETF','中证港股互联网产业混合-A'];
  const sample = grouped.map((name,i)=>({name,code:String(i).padStart(6,'0')+'.OF'}));
  function hits(q){return search(sample.slice(),q,()=>0).map(f=>sample.indexOf(f));}
  assert.deepEqual(hits('中概互联网联接Ａ'),[0,2]);
  assert.deepEqual(hits('中概互联C'),[1]);
  assert.deepEqual(hits('中概联网C'),[]);
  assert.deepEqual(hits('中概互联网 人民币 A'),[0]);
  assert.deepEqual(hits('中概互联ETF联接美元A'),[2]);
  assert.deepEqual(hits('恒科ETF'),[3]);
  assert.deepEqual(hits('恒指ETF'),[4]);
  assert.deepEqual(hits('港股互联网ETF'),[5]);
}
