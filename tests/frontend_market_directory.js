'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const js=fs.readFileSync('web/market-directory.js','utf8');
const ctx={window:{}};
vm.runInNewContext(fs.readFileSync('web/funds/names.js','utf8'),ctx);
vm.runInNewContext(js.replace('window.GuanlanDirectory={bind,','window.GuanlanDirectory={labelParts,prepare,item,results,href,previewFor,knownIndex,bind,'),ctx);
const {item,results,href,previewFor,knownIndex}=ctx.window.GuanlanDirectory;
const published=item('reference',['930050.CSI','中证A50']);
assert.equal(knownIndex(published,'930050.CSI','全部'),true);
assert.equal(knownIndex(published,'中证A50','指数'),true);
assert.equal(knownIndex(published,'中证A50','全部'),false);
assert.equal(knownIndex(item('index',['000001.SH','上证指数']),'000001','全部'),false);
const list=[
 item('listed',['510500.SH','中证500ETF','中证500']),
 item('otc',['006327.OF','易方达中证海外中国互联网50ETF联接(QDII)-A-CNY']),
 item('listed',['513050.SH','中概互联ETF','中国互联网50']),
 item('listed',['159593.SZ','平安中证A50ETF','中证A50']),
 item('index',['HKTECH','恒生科技指数']),
 item('HK',['00700.HK','腾讯控股','HKD','1999-12-01','',100,'TXKG']),
 item('CN',['600519.SH','XD贵州茅台','CNY','','白酒',null,'GZMT']),
 item('sector',['700051R.TI','同花顺金仓30全收益','同花顺板块'])
];
const find=(t,f='全部')=>results(list,t,f).rows;
assert.equal(find('中证 ５０')[0].code,'159593.SZ');
assert.equal(find('中证500')[0].code,'510500.SH');
assert.equal(find('中概互联网').length,2);
assert.equal(find('中概互联网','指数').length,0);
assert.equal(href(find('中概互联网联接')[0]),'/?code=006327.OF#funds-otc');
assert.equal(href(find('中概互联','基金').find(r=>r.kind==='listed')),'/?code=513050.SH#funds');
assert.equal(href(find('恒科')[0]),'/?index=HKTECH#overview');
assert.equal(href(find('700051R')[0]),'/sector/?code=700051R.TI');
for(const q of ['700','HK700','hk00700','700.hk','00700HK','txkg','腾讯','tencent']){
 assert.equal(href(find(q)[0]),'/asset/?type=stock&code=00700.HK',q);
}
for(const q of ['贵州茅台','gzmt','SH600519','600519.SH'])assert.equal(find(q)[0].code,'600519.SH');

// A tiny preview can only answer an unsorted, unfiltered first-page request.
// Numeric boundaries also apply to tracker aliases. Never silently send
// somebody to A500 when no A50 issuer view is available.
const fiveHundred=item('index',['000510.SH','中证A500']);
const a500fund=item('listed',['999999.SH','某基金','中证A500']);
for(const query of ['中证A50','中证50','中证 A５０','A50','中证a50指数']){
 assert.equal(results([fiveHundred,a500fund],query,'全部').total,0,query);
}
const extra=[...list,fiveHundred,item('reference',['930050.CSI','中证A50']),
 item('reference',['H30533.CSI','中国互联网50'])];
for(const q of ['中证A50','中证 50','中证Ａ５０指数','930050','CSI930050','930050.csi']){
 const r=results(extra,q,'全部');
 assert.equal(href(r.rows[0]),'/asset/?type=index&code=930050.CSI',q);
 assert.equal(r.unique,true);
 assert.equal(results(extra,q,'指数').total,1);
}
assert.equal(results(extra,'中证A500','指数').rows[0].code,'000510.SH');
assert.equal(results(extra,'中概互联网','指数').rows[0].code,'H30533.CSI');
assert.equal(results(extra,'中证A50','基金').rows[0].code,'159593.SZ');
assert.equal(results(extra,'930','指数').unique,false);
assert.equal(results([fiveHundred,item('index',['000511.SH','中证A500'])],'中证A500','指数').unique,false);

const initial={sort:'amount',direction:-1,query:'',page:0};
const pack={day:'2026-12-21',market:'HK',as_of:'2026-12-21T10:19:00+08:00',
  views:{HK:{rows:[['00700.HK','腾讯控股']],total:1,counts:[1,0,0,0]}}};
assert.equal(previewFor(pack,'HK','HK',pack.day,initial).total,1);
assert.equal(previewFor(pack,'HK','HK','2026-12-22',initial),null);
assert.equal(previewFor(pack,'CN','CN',pack.day,initial),null);
for(const input of [{page:1},{query:'阿里'},{sort:'change_pct'},{direction:1}]){
  assert.equal(previewFor(pack,'HK','HK',pack.day,{...initial,...input}),null);
}
pack.views.HK.counts[1]=1;
assert.equal(previewFor(pack,'HK','HK',pack.day,initial),null);

list.push(item('index',['HSI','恒生指数']),item('listed',['513180.SH','华夏恒生科技ETF(QDII)','恒生科技']),
 item('otc',['006328.OF','易方达中证海外中国互联网50ETF联接(QDII)-C-CNY']),
 item('otc',['006329.OF','易方达中证海外中国互联网50ETF联接(QDII)-A-USD']),
 item('listed',['159792.SZ','富国中证港股通互联网ETF','中证港股通互联网']));
assert.equal(find('恒生')[0].code,'HSI');
assert.equal(find('港股互联网ETF')[0].code,'159792.SZ');
assert.equal(find('恒科ETF')[0].code,'513180.SH');
assert.equal(find('中概互联网美元A')[0].code,'006329.OF');
assert.equal(find('中概互联网人民币A')[0].code,'006327.OF');
assert.equal(find('中概互联网联接C').length,1);
assert.equal(find('中概互联网联接C')[0].code,'006328.OF');

const temporary=item('HK',['01150.HK','米兰站','HKD','2011-05-23','',2000,'MLZ','02988.HK']);
for(const q of ['米兰站','2988','HK2988','02988.HK','1150','01150.HK']){
  assert.equal(href(results([temporary],q,'全部').rows[0]),'/asset/?type=stock&code=01150.HK',q);
}

// The short global palette may mix partial matches. Keep all other consumers,
// exact-name ordering, counts, stock filters and enter-key ambiguity stable.
{
 const {labelParts,prepare}=ctx.window.GuanlanDirectory;
 const partial=[
   ...Array.from({length:13},(_,i)=>item('HK',[String(700+i).padStart(5,'0')+'.HK','华商'+i,'HKD'])),
   item('CN',['600036.SH','华商银行','CNY']),
   item('listed',['510500.SH','华商ETF','自定义']),
   item('otc',['520001.OF','华商精选'])
 ];
 const raw=results(partial,'华','全部'), mixed=results(partial,'华','全部',10,true);
 assert.equal(raw.total,mixed.total);
 assert.equal(mixed.rows.length,10);
 assert.equal(mixed.unique,false);
 assert.equal(new Set(raw.rows.map(x=>x.kind)).size,1);
 assert.equal(new Set(mixed.rows.slice(0,4).map(x=>x.kind)).size,4);
 assert.equal(results(partial,'华','股票',10,true).rows[1],raw.rows[1]);
 const exact=[item('CN',['000001.SZ','平安银行','CNY']),item('index',['000001.SH','上证指数']),item('otc',['000001.OF','华夏成长'])];
 for(const q of ['000001','平安银行','000001.SH','上证指数','华商银行','600036']){
   const all=[...partial,...exact], a=results(all,q,'全部'), b=results(all,q,'全部',10,true);
   assert.equal(b.unique,a.unique,q);assert.equal(b.total,a.total,q);assert.equal(b.rows[0],a.rows[0],q);
 }
 assert.equal(results(exact,'000001','全部',10,true).unique,false);
 const match=(text,q,code=false)=>labelParts(text,prepare(q),code);
 assert.equal(match('中证A500','A50').length,1);
 assert.equal(match('中证Ａ５０指数','中证 50')[1],'中证Ａ５０');
 assert.equal(match('A500及A50','A50')[1],'A50');
 assert.equal(match('华泰沪深300ETF','沪深三百')[1],'沪深300');
 assert.equal(match('00700.HK','HK700',true)[1],'00700.HK');
 assert.equal(match('000001.SH','0000',true)[1],'0000');
 assert.equal(match('中国平安','zgpa').length,1);
 assert.equal(match('华泰<银行>','银行').join(''),'华泰<银行>');
}

// Reading the index route must not expand thousands of fund aliases, nor
// mistake funds tracking the same benchmark for an index.
async function verifyIndexRoute(){
  const stocks={schema:1,HK:[],CN:[]};
  const directory={schema:1,index:[['399986.SZ','中证银行'],['HKTECH','恒生科技指数'],['000300.SH','沪深300']],
    listed:[['513180.SH','华夏恒生科技ETF','恒生科技']],otc:[['006327.OF','中概互联网联接']],sector:[]};
  const requested=[];
  let fundTerms=0;
  ctx.AbortSignal={timeout:()=>null};
  const terms=ctx.window.GuanlanFundNames;
  ctx.window.GuanlanFundNames=(...values)=>{fundTerms++;return terms(...values);};
  ctx.fetch=async url=>{
    requested.push(url);
    return {ok:true,json:async()=>url.endsWith('/search.json')?directory:stocks};
  };
  const {indices,lookup}=ctx.window.GuanlanDirectory;
  const match=await indices();
  assert.equal(match('').length,3);
  assert.equal(match('中证银行指数')[0].code,'399986.SZ');
  assert.equal(match('恒科指数')[0].code,'HKTECH');
  assert.equal(match('沪深三百指数')[0].code,'000300.SH');
  assert.equal(match('恒生科技').length,1);
  assert.equal(match('ETF').length,0);
  assert.equal(match('006327.OF').length,0);
  assert.equal((await indices())('399986')[0].name,'中证银行');
  assert.equal(fundTerms,0);
  assert.deepEqual(requested,['/data/equities/search.json']);
  const both=await lookup('恒生科技');
  assert.ok(both.rows.some(row=>row.kind==='index'));
  assert.ok(both.rows.some(row=>row.kind==='listed'));
  assert.equal(fundTerms,2);
  await lookup('恒科');
  assert.equal(fundTerms,2);
  await indices(true);
  assert.equal(requested.filter(name=>name.endsWith('search.json')).length,2);
  assert.equal(fundTerms,2);
}
verifyIndexRoute().catch(error=>{console.error(error);process.exitCode=1;});

// The small public index projection is independent of the full search directory.
async function checkCompactIndices(){
  const index=[['000300.SH','沪深300'],['399986.SZ','中证银行'],['HKTECH','恒生科技指数'],
    ['IXIC','纳斯达克综合指数'],['HSI','恒生指数'],['000001.SH','上证指数']];
  for(const fixture of ['valid','absent','invalid','offline']){
    const calls=[];
    const box={window:{GuanlanValuations:{read:async url=>{
      assert.equal(url,'/data/index-liquidity.json');
      if(fixture==='offline')throw Error('simulated');
      const rows=fixture==='valid'?index:fixture==='invalid'?[...index,index[0]]:undefined;
      return {schema_version:1,index:rows};
    }}},AbortSignal:{timeout:()=>null},fetch:async url=>{
      calls.push(url);
      return {ok:true,json:async()=>({schema:1,index,listed:[],otc:[],sector:[]})};
    }};
    vm.runInNewContext(js,box);
    const find=await box.window.GuanlanDirectory.indices();
    assert.equal(find('').length,index.length);
    assert.equal(find('恒科指数')[0].code,'HKTECH');
    assert.equal(find('399986')[0].name,'中证银行');
    assert.equal(find('ETF').length,0);
    assert.deepEqual(calls,fixture==='valid'?[]:['/data/equities/search.json']);
  }
}
checkCompactIndices().catch(error=>{console.error(error);process.exitCode=1;});

// The assistant and a manual refresh can run between evaluation of the index
// script and arrival of its stylesheet/directory. The shell owns the fallback.
{
  const win={addEventListener(){}};
  vm.runInNewContext(fs.readFileSync('web/index-room.js','utf8'), {
    window:win,mainlandIndexOrder:['sh000001'],globalIndexOrder:['HSI','HKTECH','HKAH','DJI','SPX','IXIC']
  });
  assert.equal(win.GuanlanIndices.ready,false);
  assert.equal(win.GuanlanIndices.context(),null);
  assert.doesNotThrow(()=>win.GuanlanIndices.refresh());
}
