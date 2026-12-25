'use strict';
// Offline interaction check. Exercise the real app entry, lazy module and interactive chart.
const fs=require('node:fs'), assert=require('node:assert/strict'), crypto=require('node:crypto');
const vm=require('node:vm');
const file=name=>fs.readFileSync('web/'+name,'utf8');
const app=file('app.js'), moduleSource=file('market-evidence.js');
function part(start,end){
  const a=app.indexOf(start),b=app.indexOf(end,a+1);
  assert.ok(a>=0&&b>a,start);
  return app.slice(a,b);
}
class Element {
  constructor(tag){this.tag=tag;this.attrs={};this.events={};this.children=[];this.style={};this.isConnected=true;}
  append(...parts){this.children.push(...parts);}
  replaceChildren(...parts){this.children=parts;}
  setAttribute(k,v){this.attrs[k]=v;}
  addEventListener(k,fn){this.events[k]=fn;}
  click(){this.events.click?.({detail:0});}
  get textContent(){return this.children.map(n=>n instanceof Element?n.textContent:n).join('');}
  set textContent(value){this.children=[value];}
  get childElementCount(){return this.children.filter(n=>n instanceof Element&&n.tag!=='#text').length;}
  all(tag){return [this,...this.children.flatMap(n=>n instanceof Element?n.all(tag):[])].filter(n=>n.tag===tag);}
  querySelector(tag){return this.all(tag)[0];}
  getBoundingClientRect(){return {width:300,left:10};}
  set innerHTML(_){throw Error('HTML injection');}
}
const day='2026-12-18',prev='2026-12-17',older='2026-12-16',next='2026-12-19';
const stamp=day+'T14:33:43+08:00',summary='银行震荡，ETF 份额增加。';
let fetches=0,request,assets=0,expectedURL='./data/market-reading.json';
const state={};
const context={
  Node:Element,document:{createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),
    createTextNode:text=>{const n=new Element('#text');n.textContent=text;return n;}},
  NS:'svg',window:{dispatchEvent(){}},Event:class{},URL,console,state,relayOnly:true,chinaDay:()=>state.marketReading.trade_date,
  quoteTime:(v,daily)=>v?Date.parse(v+(daily?'T15:00:00+08:00':'')):null,dateText:v=>v.slice(11,16),
  Date:class extends Date{static now(){return Date.parse('2026-12-22T00:00:00+08:00');}},
  weekendCommentary:()=>new Element('weekly'),panel:(title,stamp,body)=>body,
  economicSourceButton:(label,url)=>{const b=new Element('button');b.setAttribute('source',url);b.textContent=label;return b;},
  fetchPublished:async url=>{fetches++;assert.equal(url,expectedURL);return request();},
  fundAsset:async url=>{
    assets++;
    assert.equal(url,'/market-evidence.js?v='+crypto.createHash('sha256').update(moduleSource).digest('hex').slice(0,16));
    if(!context.window.GuanlanEvidence)vm.runInContext(moduleSource,context);
  }
};
vm.createContext(context);
for(const name of ['market-pulse.js','market-fundamentals.js'])vm.runInContext(file(name),context);
vm.runInContext([
  part('function h(tag','function icon('),part('function safeURL(','function go('),
  part('function marketSignalDetails(','function marketCompass(')
].join('\n'),context);
const source=(id,title,text,props={})=>({id,title,text,date:day,source:'公开数据',...props});
const etf={as_of:day,previous_date:prev,compared:500,funds:[
  {name:'沪深300ETF',code:'510300.SH',delta_shares:5000,nav:1.2,estimated_net_amount:6000},
  {name:'创业板ETF',code:'159915.SZ',delta_shares:-100,nav:1.3,estimated_net_amount:130},
  {name:'错误代码',code:'javascript:bad',delta_shares:-100,nav:1.3,estimated_net_amount:130}
]};
const original={trade_date:day,summary,as_of:stamp,etf,signals:[
  source('turnover','两市成交','当时成交额 1.25 万亿元',{amount:1.25e12,amount_basis:'沪深',volume:30, basis:'股',
    amount_comparison:{start:'2026-11-20',through:prev,sessions:20,median:1.15e12}}),
  source('valuation','市盈率','当时估值 14 倍',{pe_ttm:14,sample:[4000,5000],history:{from:'2023-12-19',through:day,total_days:730,valid_days:723}}),
  source('yield_spread','股债差','同日股债比较',{spread_pp:.5,dividend_yield:2.5,bond_yield_10y:2}),
  source('financing','融资','同日分母',{balance:2.1e12,ratio_pct:2,ratio_date:prev}),
  source('external','海外','恒生指数、标普500，日期按当地交易日。'),
  source('companies','上市公司买卖','已披露回购',{href:'/#news-announcements'}),
  source('policy','政策','草案',{documents:[
    {date:prev,title:'公开征求意见',stage:'征求意见',source:'证监会',href:'https://www.csrc.gov.cn/notice'},
    {date:prev,title:'伪装来源',stage:'文件发布',source:'外站',href:'https://www.csrc.gov.cn.fake/other'},
    {date:next,title:'后发文件',stage:'文件发布',source:'证监会',href:'https://www.csrc.gov.cn/later'}]}),
  {...source('future','后发指标','不可显示'),date:next}
],indices:[{id:'sh000001',name:'上证指数',basis:'实时行情',price:3530,change_pct:1.2,as_of:stamp}],
industries:[{id:'801780.SI',name:'银行',basis:'盘中权重股估算',change_pct:.25,as_of:stamp}],
released_indicators:[{id:'cn_cpi',name:'中国 CPI',at:prev+'T09:30:00+08:00',period:'11 月',text:'101',href:'https://www.stats.gov.cn/x'}]};
const rows=[older,prev,day,next].map((date,i)=>({date,pe_ttm:12+i,pe_count:4000,stock_count:5000,dividend_yield:2.5,financing_balance:i===2?2.1e12:2e12,
  market_cap:1e14,financing_pct:i===2?2.1:2,exchanges:['SSE','SZSE','BSE'],trading_volume:30,volume_basis:'股',
  sh_volume:10,sz_volume:20,sh_amount:7e11,sz_amount:5.5e11,trading_amount:1.25e12,amount_basis:'沪深'}));
state.marketFundamentals={history:rows,methodology:{pe_ttm:'盈利样本法'}};
state.chinaBondYields={years:{2026:rows.map(row=>({date:row.date,rates:[0,0,0,0,2]}))}};
const current={schema_version:1,trade_date:day,summary,as_of:stamp,generated_at:day+'T14:33:46+08:00',status:'ready',model:'local',news:[],last_slot:'13:01',
  signals:[source('valuation','最新读数','当前估值 15 倍',{pe_ttm:15})],summary_evidence:original};
const written=next+'T09:00:12+08:00',issued=next+'T12:00:11+08:00';
const weeklyRows=rows.map(r=>({...r,trading_amount:860e9,sh_amount:430e9,sz_amount:430e9,
  trading_volume:110e9,sh_volume:55e9,sz_volume:55e9}));
const weekTurnover=source('turnover','两市成交','成交额较前 20 日中位数 -14.0%',{
  amount:860e9,volume:110e9,amount_basis:'沪深',basis:'股',
  amount_comparison:{start:'2026-11-20',through:prev,sessions:20,median:1e12,vs_median_pct:-14},
  volume_comparison:{start:'2026-11-20',through:prev,sessions:20,median:100e9,vs_median_pct:10}});
const weeklyMarket={week_start:'2026-12-14',market_through:day,previous_date:'2026-12-11',origin:'captured',
  written,text:'本周通信领涨、创业板指+0.925%；周五量能较20日中位-14.0%。12月18日，沪深300ETF（510300）增27.68亿份，通信设备ETF（515880）减17.26亿份。',
  sessions:['2026-12-14','2026-12-15',older,prev,day],amount_vs20:-14,signals:[weekTurnover],
  indices:[{id:'sz399006',name:'创业板指',previous_close:1000,close:1009.25,weekly_return_pct:.925,change_pct:20},
    {id:'sh000001',name:'上证指数',basis:'trend',start_date:'2026-12-11',as_of:day,weekly_return_pct:-.095},
    {id:'sh000300',name:'日期错位',basis:'trend',start_date:'2026-12-10',as_of:day,weekly_return_pct:7},
    {id:'sh000905',name:'日期错位',previous_close:1000,close:1010,weekly_return_pct:2}],
  industry_coverage:31,industries:[5,4,3,-2,-3,-4].map((pct,i)=>({
    id:(801770+i)+'.SI',name:i?'行业'+i:'通信',weekly_return_pct:pct,previous_close:100,close:100+pct})),
  etf:{...etf,funds:[{name:'沪深300ETF',code:'510300.SH',delta_shares:2768e6,nav:2,estimated_net_amount:5536e6},
    {name:'通信设备ETF',code:'515880.SH',delta_shares:-1726e6}]}};
const outlook={text:'下周关注政策落地。',written:issued,cutoff:next+'T12:00:00+08:00',next_trade_day:'2026-12-21',
  market_summary:true,news_summary:false,news_count:2,announcement_count:3,
  week_news_count:7,week_announcement_count:2,
  indicators:[...original.released_indicators,{name:'展望之后公布',at:next+'T12:00:01+08:00'}]};
const brief={schema_version:1,source:'weekend_market_brief',generated_at:issued,section_times:{market:written},
  next_trade_day:outlook.next_trade_day,week_start:weeklyMarket.week_start,week_end:day,market_through:day,
  sections:{market:{text:weeklyMarket.text,news:[]},week_news:{text:'本周央行发布通知。',news:[]},
    weekend_news:{text:'周末快讯。',news:[]},outlook:{text:outlook.text,news:[]}}};
const fullBrief={...brief,week_evidence:{market:weeklyMarket,outlook}};
const get=(root,key)=>root.all('details').find(n=>n.attrs['data-reader-key']?.endsWith('-'+key));
async function open(node){assert.ok(node);node.open=true;await node.events.toggle();return node;}
const top=root=>root.all('details').find(n=>n.attrs['data-reader-key']?.startsWith('market-proof-'));
const hrefs=root=>root.all('a').map(n=>n.attrs.href);
const root=packet=>{state.marketReading=packet;return context.marketCommentary();};
const draw=async packet=>open(top(root(packet)));
const plot=node=>node.all('div').find(n=>n.attrs.role==='slider');

(async()=>{
  let page=root(current);
  assert.equal(assets,0);
  const proof=await open(top(page));
  assert.equal(assets,1);
  assert.equal(fetches,0);
  assert.equal(top(root(current)),proof);
  assert.match(proof.textContent,/成文时资料/);
  assert.doesNotMatch(proof.textContent,/后发|当前估值/);
  for(const group of ['etf','indices','industries','companies','policy','release','external'])await open(get(proof,group));
  for(const href of ['/?code=510300.SH#funds','/?index=sh000001#overview','/sector/?code=801780.SI',
    '/?index=HSI#overview','/?index=SPX#overview','/#news-announcements','https://www.csrc.gov.cn/notice']){
    assert.ok(hrefs(proof).includes(href),href);
  }
  assert.match(proof.textContent,/折算 \+6,000 元/);
  assert.match(proof.textContent,/现金净流入暂无披露/);
  assert.match(proof.textContent,/净值折算暂不可用/);
  assert.match(proof.textContent,/盘中权重股估算/);
  assert.match(proof.textContent,/2026-12-17 09:30 北京时间/);
  assert.doesNotMatch(proof.textContent,/伪装来源|后发文件|错误代码/);
  assert.ok(proof.all('button').some(b=>b.attrs.source==='https://www.stats.gov.cn/x'));
  assert.equal(get(await draw({...current}),'etf').open,true);
  const pe=get(proof,'valuation');
  await open(pe);
  assert.match(pe.textContent,/723\/730/);
  assert.match(pe.textContent,/盈利样本法/);
  const chart=plot(pe);
  assert.match(chart.attrs['aria-valuetext'],/2026-12-18.*14\.00/);
  assert.equal(+chart.attrs['aria-valuemax'],3);
  chart.events.keydown({key:'ArrowLeft',preventDefault(){}});
  assert.match(chart.attrs['aria-valuetext'],/2026-12-17.*13\.00/);
  chart.events.pointermove({clientX:11});
  assert.match(chart.attrs['aria-valuetext'],/2026-12-16.*12\.00/);
  rows[2].pe_ttm=15;
  await open(pe);
  assert.equal(plot(pe),undefined);
  assert.match(pe.textContent,/当时估值 14 倍.*暂无与读数相符/);
  rows[2].pe_ttm=14;
  rows[2].pe_count++;
  await open(pe);
  assert.equal(plot(pe),undefined);
  const volume=await open(get(proof,'turnover'));
  assert.ok(plot(volume));
  // A pre-methodology prefix is outside the chart. A later missing session stays on it.
  const prefix=Array.from({length:120},(_,i)=>({...rows[0],date:new Date(Date.UTC(2026,0,i+1)).toISOString().slice(0,10),amount_basis:'旧口径'}));
  state.marketFundamentals.history=prefix.concat(rows);
  rows[1].trading_amount=null;
  await open(volume);
  const cropped=plot(volume);
  assert.equal(+cropped.attrs['aria-valuemax'],3);
  cropped.events.keydown({key:'Home',preventDefault(){}});
  assert.match(cropped.attrs['aria-valuetext'],/2026-12-16/);
  cropped.events.keydown({key:'ArrowRight',preventDefault(){}});
  assert.match(cropped.attrs['aria-valuetext'],/2026-12-17.*未采集到数据/);
  cropped.events.keydown({key:'End',preventDefault(){}});
  assert.match(cropped.attrs['aria-valuetext'],/2026-12-18.*1\.250/);
  rows[1].trading_amount=1.25e12;
  state.marketFundamentals.history=rows;
  assert.match(volume.textContent,/2026-11-20 至 2026-12-17.*中位数 1.15 万亿元/);
  rows[2].sz_amount++;
  await open(volume);
  assert.equal(plot(volume),undefined);
  rows[2].sz_amount--;
  rows[2].amount_basis='另一口径';
  await open(volume);
  assert.equal(plot(volume),undefined);
  volume.all('button')[1].click();
  assert.ok(plot(volume));
  delete rows[2].amount_basis;
  delete original.signals[0].amount_basis;
  await open(volume);
  assert.equal(plot(volume),undefined);
  assert.doesNotMatch(volume.textContent,/undefined/);
  const margin=await open(get(proof,'financing'));
  assert.match(plot(margin).attrs['aria-valuetext'],/2026-12-18.*2\.100/);
  margin.all('button')[1].click();
  assert.match(plot(margin).attrs['aria-valuetext'],/2026-12-17/);
  const spread=await open(get(proof,'yield_spread'));
  assert.ok(plot(spread));
  // Equal difference, revised operands. Never manufacture a matched series.
  rows[2].dividend_yield=3;
  state.chinaBondYields.years[2026][2].rates[4]=2.5;
  await open(spread);
  assert.equal(plot(spread),undefined);

  for(const change of [{summary:'重新生成的摘要'},{as_of:day+'T15:00:00+08:00'},{trade_date:prev}]){
    const stale=await draw({...current,summary_evidence:{...original,...change}});
    if(change.summary)assert.notEqual(get(stale,'valuation').open,true);
    await open(get(stale,'valuation'));
    assert.match(stale.textContent,/仅列当前公开读数.*当前估值 15 倍/);
    assert.doesNotMatch(stale.textContent,/当时估值|成文时资料/);
  }
  request=async()=>({ok:true,json:async()=>({...current,source:'minimax_market_reading'})});
  const opening={...current,model:null,summary_evidence:null};
  const inline=await draw(opening);
  assert.match(inline.textContent,/成文时资料/);
  assert.equal(fetches,1);
  // The initial card has no archive. A newer issuance must not lend its observations.
  request=async()=>({ok:true,json:async()=>({...current,source:'minimax_market_reading',generated_at:day+'T14:48:46+08:00'})});
  assert.match((await draw({...opening})).textContent,/仅列当前公开读数/);
  request=async()=>{throw Error('offline');};
  const retry=await draw({...opening});
  assert.match(retry.textContent,/重新展开可重试/);
  request=async()=>({ok:true,json:async()=>({...current,source:'minimax_market_reading',trade_date:next})});
  await open(retry);
  assert.match(retry.textContent,/仅列当前公开读数/);

  const fine=await draw({...current,summary_evidence:{...original,indices:[1.2,-.00012,0].map((change_pct,i)=>
    ({...original.indices[0],name:'样本'+i,change_pct})).concat({...original.indices[0],as_of:next+'T09:30:00+08:00'})}});
  const comparisons=get(fine,'indices');
  assert.equal(comparisons.all('i').length,0);
  await open(comparisons);
  assert.deepEqual(comparisons.all('b').map(n=>[n.className,n.textContent]),[['up','+1.2%'],['down','-0.00012%'],['neutral','0%']]);
  assert.deepEqual(comparisons.all('i').map(n=>n.className),['increase','decrease']);
  assert.equal(comparisons.all('i')[0].style.width,'max(2px,49%)');
  assert.match(comparisons.all('i')[1].style.width,/^max\(2px,0\./);

  const close={date:day,text:'正式收盘观察。',sector_count:31,checks:['指数方向与多数股票相反。']};
  const closed={...current,close_facts:close,close_evidence:{...original,summary:close.text,signals:[],
    indices:[{id:'sh000001',name:'上证指数',basis:'正式收盘',change_pct:-.2,as_of:day+'T15:00:00+08:00'}]}};
  page=root(closed);
  assert.match(page.textContent,/早前简评/);
  const last=await open(page.all('details').find(n=>n.attrs['data-reader-key']==='market-proof-'+day));
  await open(get(last,'checks'));
  assert.match(last.textContent,/同日对照 · 2026-12-18.*指数方向与多数股票相反/);
  await open(get(last,'indices'));
  assert.match(last.textContent,/正式收盘/);
  assert.doesNotMatch(last.textContent,/盘中权重股估算|申万行业/);
  const earlier=await open(top(get(page,'reading-'+day)));
  assert.match(earlier.textContent,/成文时资料/);
  const weekend={trade_date:next,status:'closed',model:'local',recent_close:{trade_date:day,summary,as_of:stamp,news:[]},
    recent_evidence:original,last_trade_reading:day};
  assert.match((await draw(weekend)).textContent,/成文时资料 · 2026-12-18/);
  request=async()=>({ok:true,json:async()=>({...weekend,schema_version:1,source:'minimax_market_reading',
    recent_close:{...weekend.recent_close,summary_version:6}})});
  assert.match((await draw({...weekend,model:null,recent_evidence:null})).textContent,/仅列当前公开读数/);
  state.weekendBrief={market_through:day};
  assert.equal(root(weekend).tag,'weekly');

  // An inline card can be older than the live weekend headlines. Bind each written section independently.
  const calls=fetches;
  state.marketFundamentals={history:weeklyRows};
  const box=context.marketEvidence(brief);
  assert.equal(fetches,calls);
  expectedURL='./data/weekend-brief.json';
  request=async()=>({ok:true,json:async()=>fullBrief});
  const weekly=await open(box);
  assert.equal(fetches,calls+1);
  assert.match(weekly.textContent,/成文时行情 · 5 个交易日.*2026-12-11.*2026-12-18/);
  assert.match(weekly.textContent,/指数周涨跌 · 2 项.*申万行业周涨跌 · 31.*ETF 单日份额 · 2026-12-17 → 2026-12-18/);
  assert.equal(weekly.all('li').length,0);
  for(const key of ['indices','industries','turnover','etf','outlook'])await open(get(weekly,key));
  assert.match(weekly.textContent,/创业板指.*\+0\.925%.*1,000 → 1,009\.25 点.*-0\.095%.*同起止日/);
  assert.match(weekly.textContent,/通信.*\+5%/);
  assert.match(weekly.textContent,/成交额 8,600 亿元.*-14\.0%.*成交量 1,100 亿股.*\+10\.0%/);
  assert.match(weekly.textContent,/\+27\.68 亿份.*折算 \+55\.36 亿元.*-17\.26 亿份/);
  assert.match(weekly.textContent,/2026-12-21.*2026-12-19 12:00 北京时间.*行情沿用摘要.*工作日快讯 7 条、公告 2 份.*周末快讯 2 条、公告 3 份.*中国 CPI/);
  assert.doesNotMatch(weekly.textContent,/日期错位|展望之后公布|\+20%|undefined/);
  assert.match(plot(get(weekly,'turnover')).attrs['aria-valuetext'],/2026-12-18/);
  assert.ok(hrefs(weekly).includes('/?index=sz399006#overview'));
  assert.ok(hrefs(weekly).includes('/sector/?code=801770.SI'));
  const mismatched=await open(context.marketEvidence({...brief,generated_at:written}));
  assert.ok(get(mismatched,'indices')); // Prior market is still signed, outlook belongs to another issuance.
  assert.equal(get(mismatched,'outlook'),undefined);
  for(const diff of [{section_times:{}},{market_through:prev},{week_start:'2026-12-07'},
    {sections:{...brief.sections,market:{text:'更正稿'}}}]){
    const stale=await open(context.marketEvidence({...brief,...diff}));
    assert.equal(get(stale,'indices'),undefined);
    assert.equal(get(stale,'etf'),undefined);
  }
  const fetched=fetches;
  const legacy=await open(context.marketEvidence({...brief,week_evidence:{market:{...weeklyMarket,origin:'current',
    etf:{...weeklyMarket.etf,as_of:next},signals:[{...weekTurnover,amount_comparison:{...weekTurnover.amount_comparison,median:1}}]}}}));
  assert.equal(get(legacy,'etf'),undefined);
  assert.match(legacy.textContent,/仅列当前同区间读数.*展望未核对到成文资料/);
  const detail=await open(get(legacy,'turnover'));
  assert.doesNotMatch(detail.textContent,/中位数 1 元/);
  const rounded={...weekTurnover,amount:859944e6,volume:88917e6,
    amount_comparison:{...weekTurnover.amount_comparison,vs_median_pct:-14.006},
    volume_comparison:{...weekTurnover.volume_comparison,vs_median_pct:-11.083}};
  const recovered=await open(context.marketEvidence({...brief,week_evidence:{market:{...weeklyMarket,origin:'matched',
    amount_vs20:-14.0056,signals:[rounded]}}}));
  const pair=await open(get(recovered,'turnover'));
  assert.match(pair.textContent,/成交额.*-14\.0%.*成交量.*-11\.1%/);
  assert.doesNotMatch(pair.textContent,/读数不一致/);
  assert.ok(pair.all('span').some(el=>el.attrs.title==='-14.006%'));
  assert.equal(plot(pair),undefined); // Today's revised amount cannot be drawn as a verified older value.
  assert.equal(fetches,fetched);
  console.log('Market evidence: verified daily readings, comparable dates, separate weekly endpoints, outlook and ETF shares.');
})().catch(error=>{console.error(error);process.exitCode=1;});
