'use strict';

// All remote text enters the document through textContent. No data is evaluated.
const $ = (q, root = document) => root.querySelector(q);
const NS = 'http://www.w3.org/2000/svg';
const local = { get(k, fallback) { try { return JSON.parse(localStorage.getItem(k)) ?? fallback; } catch { return fallback; } }, set(k,v) { try { localStorage.setItem(k,JSON.stringify(v)); } catch {} } };
const state = { page: 'overview', demo: false, data: null, loading: true, group: '全部', search: '', sort: 'change', taxonomy:'sw', pageQuotes:null, selected: null, marketSelected:null, overviewSelected:null, range: 21, metric: 'intraday', newsFilter: '全部', newsSearch:'', preferences: local.get('guanlan.preferences',{showRumors:false,autoRefresh:true}), toast: null };
const pages = [['overview','市场总览','grid'],['indices','指数','indices'],['stocks','股票','stock'],['funds','基金','fund'],['sectors','板块雷达','layers'],['news','A股关联资讯','globe'],['reports','研报','file'],['trend','趋势观察室','activity'],['valuations','估值筛选','chart'],['settings','数据设置','settings']];
let mainNavigation;
const newsOverview={sector:null,sort:'volume',scope:'all'};
const newsSections=[['news','快讯与要闻'],['news-policy','政策观察'],['news-announcements','公司公告'],['news-holdings','国家队持仓'],['news-sectors','板块情绪'],['news-summary','市场信息摘要']];
const newsPageSize=12;
const newsPageView={section:'news',quickPage:1,announcementDate:null,announcementQuery:'',announcementPage:1,announcementTopic:'',announcementWholeWeek:false,
 documents:new Map(),loading:null,error:null,analysisDays:[],analyses:new Map()};
let composingSearch=null;
const trendView={window:10,group:'sw',filter:'all',query:'',page:0,expanded:null,sorts:{}};
let pendingTrendReaders;
const economicView={month:null,selected:null};
let reportLibrary;
const fundSections={
 listed:{hash:'funds',label:'场内基金',page:'funds',script:'/funds/funds.js?v=76d2b0640b194b71'},
 otc:{hash:'funds-otc',label:'场外公募',page:'otc-funds',script:'/funds/otc.js?v=8534b51c8270314b'},
};
const fundView={kind:'listed',active:null,panes:new Map(),assets:new Map()};
const indexView={region:'china',selected:{},modes:{},range:63,fundamentals:'market'};
// Keep the first chart stable even when the small live feed arrives before the directory.
const mainlandIndexOrder=['sh000001','sz399001','sz399006','sh000300','sh000688','sh000905'];
const globalIndexOrder=['HSI','HKTECH','HKAH','DJI','SPX','IXIC'];
const indexMarketClocks=Object.fromEntries(Object.entries({
 CN:'Asia/Shanghai',HK:'Asia/Hong_Kong',US:'America/New_York',
}).map(([market,timeZone])=>[market,new Intl.DateTimeFormat('sv-SE',{
 timeZone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23',
})]));
// Exchange closures follow pipeline/calendar.py and the international collector calendar.
const mainlandClosures=[
 ['2026-01-01','2026-01-03'],['2026-02-15','2026-02-23'],['2026-04-04','2026-04-06'],
 ['2026-05-01','2026-05-05'],['2026-06-19','2026-06-21'],['2026-09-25','2026-09-27'],['2026-10-01','2026-10-07'],
 ['2027-01-01','2027-01-03'],['2027-02-05','2027-02-13'],['2027-04-03','2027-04-05'],
 ['2027-05-01','2027-05-05'],['2027-06-09','2027-06-09'],['2027-09-15','2027-09-15'],['2027-10-01','2027-10-07'],
];
const internationalClosures={
 HK:new Set(('2026-01-01 2026-02-17 2026-02-18 2026-02-19 2026-04-03 2026-04-06 2026-04-07 2026-05-01 '+
  '2026-05-25 2026-06-19 2026-07-01 2026-10-01 2026-10-19 2026-12-25 '+
  '2027-01-01 2027-02-08 2027-02-09 2027-03-26 2027-03-29 2027-04-05 2027-05-13 2027-06-09 '+
  '2027-07-01 2027-09-16 2027-10-01 2027-10-08 2027-12-27').split(' ')),
 US:new Set(('2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 '+
  '2026-11-26 2026-12-25 2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 '+
  '2027-09-06 2027-11-25 2027-12-24').split(' ')),
};
// Use only years with published closures. Keep the last recorded session
// visible if a new year has not been verified yet.
const calendarEnd=mainlandClosures.at(-1)[1].slice(0,4)+'-12-31';
let overviewIndexSessions;
window.GuanlanMainlandDay=()=>expectedIndexSession('CN');
// Listed products use the same exchange-time scale, crosshair and touch
// capture as the overview, but prices and axis ticks need three decimals.
window.GuanlanFundPlot=({rows,date,previousClose,sessions,resumedAt})=>{
 const minute=!!date;
 const start=minute&&resumedAt||'09:30';
 const open=minute?quoteTime(date+'T'+start+':00+08:00'):null;
 const delay=minute?Math.max(0,(open-quoteTime(date+'T09:30:00+08:00'))/60000):0;
 const windows=[[0,120-delay],[210-delay,330-delay]];
 const marks=delay?[[0,start],[120-delay,'11:30'],[270-delay,'14:00'],[330-delay,'15:00']]:null;
 const samples=minute?rows.map(([clock,price,source])=>{
  const timestamp=date+'T'+clock+'+08:00';
  const seconds=(quoteTime(timestamp)-open)/1000;
  return {timestamp,price,minute:Math.floor(seconds/60),seconds,timestamp_quality:source==='tencent'?'etf_observation':undefined};
 }):rows;
 const live=minute&&liveChartSample(samples.at(-1),open,windows);
 return chart(samples,{height:194,metric:minute?'intraday':'index',range:null,unit:'元',today:minute,
  sessions,live,previousClose,fundPrice:true,intradayAxis:minute?{open,windows,marks}:null});
};
function selectLinkedIndex(id){
 if(!globalIndexOrder.includes(id)&&!mainlandIndexOrder.includes(id))return;
 indexView.region=['DJI','IXIC','SPX'].includes(id)?'foreign':'china';
 indexView.selected[indexView.region]=id;
 indexView.fundamentals='index';
 if(mainlandIndexOrder.includes(id)){state.marketSelected=id;state.metric='intraday';}
 else indexView.modes[id]='intraday';
}
selectLinkedIndex(new URLSearchParams(typeof location==='undefined'?'':location.search||'').get('index'));
let overviewStudy,overviewStudyFold;
function overviewIndexCode(item) {
 return item&&window.GuanlanValuations?.codeOf(item.ts_code||item.index_code||item.code||item.id);
}
function indexLiquidity(item){
 const q=item?.live_quote||{},at=q.turnover_at||q.quote_timestamp,live={},basis=q.turnover_basis;
 if(item?.market==='HK'||item?.market==='US'){
  const entry=indexMarket()?.global_intraday?.[item.id],tick=sessionQuote(entry);
  const day=expectedIndexSession(item.market);
  if((item.id==='HKTECH'||tick?.provider==='hsi_report')&&tick?.amount>0&&(!day||entry.date===day))
   live.amount={value:tick.amount,unit:'港元',as_of:tick.quote_timestamp,basis:tick.provider==='hsi_report'?'恒生指数公司日报':'成分累计',label:'指数成分成交额'};
  const close=item.history?.at(-1);
  if(!live.amount&&item.market==='HK'&&close?.index_amount>0&&close.complete&&(!day||day===close.date))
   live.amount={value:close.index_amount,unit:'港元',as_of:close.date,basis:'恒生指数公司日报',label:'指数成分成交额'};
  return live;
 }
 if(at&&q.provider==='stock_api'&&Number.isFinite(q.amount)&&q.amount>=0)
  live.amount={value:q.amount,unit:'元',as_of:at,basis,label:basis?'成交额 '+basis:'盘中累计成交额'};
 if(at&&q.volume_unit==='share'&&Number.isFinite(q.volume)&&q.volume>=0)
  live.volume={value:q.volume,unit:'股',as_of:at,basis,label:basis?'成交量 '+basis:'盘中累计成交量'};
 return live;
}
function indexStudy(item){
 const V=window.GuanlanValuations, code=overviewIndexCode(item);
 if(!V||!code||state.demo)return null;
 if(!overviewStudy)overviewStudy=h('section',{'aria-label':'指数估值与成交','data-lazy-study':true});
 V.mount(overviewStudy,'index',code,item.name,indexLiquidity(item));
 if(indexView.fundamentals==='market')return overviewStudy;
 delete overviewStudy.dataset.overviewSection;
 if(!overviewStudyFold)overviewStudyFold=h('details',{class:'overview-index-study-fold','data-reader-key':'overview-index-research'},
  h('summary',{},'更多指数研究指标'));
 if(overviewStudy.parentNode!==overviewStudyFold)overviewStudyFold.append(overviewStudy);
 return overviewStudyFold;
}
function showFundamentalsScope(scope){
 if(indexView.fundamentals===scope)return;
 indexView.fundamentals=scope;
 renderAfterRefresh();
}
const trendWindows=[5,10,20];
const trendStates={'-2':'大幅下降','-1':'抖动下降',0:'波动',1:'波动上升',2:'快速上升'};
const trendReasons={missing_window:'窗口内连续收盘日线不足',missing_baseline:'历史波动基准不足',zero_baseline:'历史波动基准为零',calendar:'等待确认交易日历'};
const svgPaths = {
  grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  indices:'M3 18h18 M4 13l5-6 5 4 6-8M16 3h4v4',
  fund:'M10 3a9 9 0 1 0 11 11H10z M14 2v8h8a9 9 0 0 0-8-8Z',
  stock:'M6 3v5m0 8v5M3 8h6v8H3z M17 3v3m0 8v5m-3-13h6v8h-6z',
  layers:'m12 3 10 6-10 6L2 9z M2 13l10 6 10-6 M2 17l10 6 10-6',
  globe:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3a18 18 0 0 1 0 18 18 18 0 0 1 0-18',
  activity:'M2 12h4l3-8 6 16 3-8h4',chart:'M4 3v17h17 M8 15l4-5 4 2 5-7',
  settings:'M9 3h6l1 4 4 1v8l-4 1-1 4H9l-1-4-4-1V8l4-1z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  menu:'M4 6h16 M4 12h16 M4 18h16',dismiss:'M6 6l12 12M18 6L6 18',
  search:'m20 20-5-5 M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0',refresh:'M20 8a8 8 0 0 0-14-3L3 8 M3 3v5h5 M4 16a8 8 0 0 0 14 3l3-3 M21 21v-5h-5',
  arrow:'M4 12h16 M14 6l6 6-6 6',download:'M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5',info:'M12 11v6 M12 7v1 M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0',
  shield:'M12 3 3 7v5c0 5 9 9 9 9s9-4 9-9V7z M8 12l3 3 5-6',database:'M21 6c0 2-4 3-9 3S3 8 3 6s4-3 9-3 9 1 9 3 M3 6v12c0 2 4 3 9 3s9-1 9-3V6 M3 12c0 2 4 3 9 3s9-1 9-3',
  clock:'M12 7v5l4 2 M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0',external:'M14 3h7v7 M21 3 10 14 M10 3H3v18h18v-7',check:'m4 12 5 5L20 6',file:'M14 2H4v20h16V8z M14 2v6h6 M8 13h8 M8 17h6',logo:'M2 10c4 0 4-5 9-5s5 5 11 5M2 15c4 0 5-6 10-5s5 5 10 5M2 20c4 0 5-6 10-5s5 5 10 5'
};
// Older publications can carry separators in presentation labels. Preserve
// decimal points, names, search values and URLs, and never mutate the feed.
function displayLabel(v){
  return typeof v==='string'&&v.includes('·')?v.replace(/[ \t　]+·[ \t　]+/g,' '):v;
}
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  Object.entries(props).forEach(([key,value]) => {
    if(value == null || value === false) return;
    if(key==='class') el.className=value;
    else if(key==='text') el.textContent=displayLabel(value);
    else if(key==='title'||key==='aria-label') el.setAttribute(key,displayLabel(value));
    else if(key==='checked') el.checked=Boolean(value);
    else if(key==='value') el.value=value;
    else if(key.startsWith('on')) el.addEventListener(key.slice(2).toLowerCase(),value);
    else el.setAttribute(key,value===true?'':String(value));
  });
  children.flat(Infinity).forEach(child => { if(child!==null && child!==undefined && child!==false) el.append(child instanceof Node ? child : document.createTextNode(String(displayLabel(child)))); });
  return el;
}
function s(tag, attrs={}) { const el=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,String(v)));return el; }
function icon(name,size=17) { const el=s('svg',{viewBox:'0 0 24 24',width:size,height:size,fill:'none',stroke:'currentColor','stroke-width':1.55,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'});el.append(s('path',{d:svgPaths[name]||svgPaths.grid}));return el; }
const finite = v => v!==null && v!==undefined && v!=='' && Number.isFinite(Number(v));
// A quote refresh formats hundreds of readings at a small set of precisions.
const quoteFormats=[];
const num=(v,d=2)=>finite(v)?(quoteFormats[d]??=new Intl.NumberFormat('en-US',{minimumFractionDigits:d,maximumFractionDigits:d})).format(Number(v)):'—';
const pct = (v,d=2) => finite(v)?`${Number(v)>0?'+':''}${num(v,d)}%`:'—';
const accuracy = v => finite(v)?`${num(Number(v)*100,1)}%`:'—';
const sign = v => !finite(v)?'neutral':Number(v)>0?'up':Number(v)<0?'down':'neutral';
function amount(v) { if(!finite(v))return'—'; const n=Number(v);return Math.abs(n)>=1e12?`${num(n/1e12,2)} 万亿`:`${num(n/1e8,2)} 亿`; }
const dateFormats=[];
function dateText(value,short=false) {if(!value)return'尚未更新';if(/^\d{4}-\d{2}-\d{2}$/.test(String(value)))return String(value);const d=new Date(value);if(Number.isNaN(d.getTime()))return String(value);return (dateFormats[short?1:0]??=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',...(short?{}:{month:'2-digit',day:'2-digit'}),hour:'2-digit',minute:'2-digit',hour12:false})).format(d);}
function safeURL(url){try{const u=new URL(url);return ['http:','https:'].includes(u.protocol)?u.href:null;}catch{return null;}}
function link(text,url,className=''){const safe=safeURL(url);return safe?h('a',{href:safe,target:'_blank',rel:'noopener noreferrer',class:className},text):h('span',{class:className},text);}
function movePage(url){
 if(window.GuanlanNavigation)window.GuanlanNavigation.push(url);
 else history.replaceState(null,'',url);
}
function go(page,indexId) {
 if(page==='news'){if(state.page!==page)newsPageView.quickPage=1;newsPageView.section='news';}
 const hash=page==='funds'?fundSections[fundView.kind].hash:page;
 const changed=state.page!==page,leavingFunds=changed&&state.page==='funds';
 if(page==='overview'&&state.page==='indices'&&[...mainlandIndexOrder,...globalIndexOrder].includes(indexId)){
  movePage('/?index='+encodeURIComponent(indexId)+'#overview');
  window.GuanlanBenchmarks?.close();
  selectLinkedIndex(indexId);
 }else movePage(leavingFunds||changed&&['overview','valuations'].includes(state.page)?fundRoute(hash):directoryRoute(hash));
 state.page=page;
 cancelHiddenOverviewReads();
 render();loadVisibleDirectoryFeeds();
 if(changed)document.getElementById('main')?.classList?.add('page-enter');
 window.dispatchEvent(new CustomEvent('radar:navigate',{detail:{page,title:pages.find(x=>x[0]===page)?.[1]||page}}));
 window.scrollTo({top:0,behavior:'instant'});
}
function button(text,fn,className='outline-button',ico){return h('button',{class:className,type:'button',onClick:fn},ico?icon(ico,13):null,text);}
function pill(text,cls=''){return h('span',{class:`tag ${cls}`},text);}
function empty(title,body,ico='database'){return h('div',{class:'empty'},icon(ico,26),h('strong',{},title),h('p',{},body));}
function panel(title,subtitle,body,tools=null,cls=''){return h('section',{class:`panel ${cls}`},h('div',{class:'panel-head'},h('div',{},h('h3',{class:'panel-title'},title),subtitle?h('div',{class:'panel-subtitle'},subtitle):null),tools),body);}
function segmented(options,value,fn){return h('div',{class:'segmented'},options.filter(([v])=>!relayOnly||v!=='eastmoney').map(([v,label])=>button(label,()=>fn(v),value===v?'active':'')));}
function toast(message){state.toast=message;render();setTimeout(()=>{state.toast=null;render();},3000);}
function download(name,content,type='application/json'){const a=h('a',{href:URL.createObjectURL(new Blob([content],{type})),download:name});document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
function baseData(){return{schema_version:1,generated_at:null,data_mode:'live',status:'pending',market_session:{label:'待更新交易状态'},market:[],sectors:[],news:[],predictions:[],ledger:[],metrics:{},models:{},sources:[],notices:[],intraday:{}};}
function data(indexOnly=false){
 const workspace=relayOnly&&!state.demo&&['overview','indices','sectors','news'].includes(state.page);
 const fullSeries=workspace&&state.page!=='news'&&state.taxonomy==='sw'&&!usingThsRadar()&&
  (state.page!=='overview'||state.cloudDaily||!state.overviewData?.sw_revision);
 const baseline=workspace?(fullSeries&&state.sectorHistory||state.overviewData||state.data):state.data;
 // Tiles never read sector components. Avoid replaying the whole market
 // normalization on every tick when arriving from a populated overview.
 return normalizeDashboard({...baseData(),...baseline,...(workspace&&(indexOnly||state.page==='indices')?{sectors:[]}:null)},indexOnly);
}

function isCanonicalSector(s){return s.taxonomy==='SW2021'&&(!s.level||s.level==='L1');}
window.GuanlanAppStarted=true;
// A user can click a page question before the independently loaded assistant is ready.
// Keep one draft in memory and discard it on navigation. Never submit it automatically.
let pendingQuestion;
window.addEventListener('guanlan:ask',event=>{
 if(document.getElementById('assistant-input'))return;
 const text=event.detail?.question;
 if(typeof text!=='string'||!text||text.length>1000)return;
 pendingQuestion={text,select:event.detail?.select,hash:location.hash,at:Date.now()};
});
window.addEventListener('hashchange',()=>{pendingQuestion=null;});
window.addEventListener('guanlan:assistant-ready',()=>{
 const draft=pendingQuestion;
 pendingQuestion=null;
 if(draft&&draft.hash===location.hash&&Date.now()-draft.at<45000)
  window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:draft.text,select:draft.select}}));
},{once:true});
const relayOnly=document.querySelector('meta[name="radar-live-quotes"]')?.content==='sxdata';
state.overviewIndustryView={metric:'intraday',range:21};
const directoryView={source:'ths',scope:'hot',query:'',page:0,selection:{},views:{}};
const directoryPageSize=12;
const radarView={ths:false,kind:'industry',page:0};
const sectorCode=/^\d{6}\.(?:SH|SZ)$/;
const thsCode=/^\d{6}R?\.TI$/;

function quoteSnapshotStamp(snapshot){return String(snapshot?.collector?.checked_at||snapshot?.generated_at||'');}
function currentPageQuotes(){
 const full=state.pageQuotes;
 const latest=state.liveQuotes;
 if(!latest||quoteSnapshotStamp(latest)<quoteSnapshotStamp(full))return full;
 if(full?.trade_date!==latest.trade_date)return latest;
 return {...full,...latest};
}
function isMorningClose(packet,today,now){
 if(packet.session!=='midday_break'||!packet.market?.length)return false;
 const noon=quoteTime(today+'T11:30:00+08:00');
 return now>=noon&&now<noon+5400000&&packet.market.every(row=>{
  const t=quoteTime(row.quote_timestamp);
  return row.quote_date===today&&t>=noon-60000&&t<noon+60000&&t<=now+60000;
 });
}
function readOpeningSnapshot(){
 if(!relayOnly||state.demo||!['overview','indices','news'].includes(state.page))return null;
 try{
  const packet=JSON.parse(document.getElementById('market-opening')?.content?.textContent);
  const today=chinaDay(new Date()),age=Date.now()-quoteTime(packet.issued_at);
  if(packet.source!=='market_opening'||packet.schema_version!==1||packet.day!==today||
     !Array.isArray(packet.market)||!packet.market.length||packet.market.length>6||
     !packet.market.every(row=>row.provider==='stock_api'&&mainlandIndexOrder.includes(row.id))||
     !(age>=-60000&&age<=86400000))return null;
  const now=Date.now();
  if(packet.session==='midday_break'){
   if(!isMorningClose(packet,today,now))return null;
  }else if(packet.session!=='closed'&&now>=quoteTime(today+'T09:25:00+08:00')&&age>90000&&
     !(now>=quoteTime(today,true)&&packet.session==='post_close'))return null;
  if(packet.revision){
   try{
    const extra=JSON.parse(document.getElementById('market-extra')?.content?.textContent);
    if(extra?.source==='market_extra'&&extra.schema_version===1&&extra.day===today&&
       extra.issued_at===packet.issued_at&&extra.revision===packet.revision){
     if(extra.cards)packet.cards=extra.cards;
     if(extra.quick&&packet.quick)packet.quick={...extra.quick,...packet.quick};
    }
   }catch{
    // Missing optional publications use the normal dated feeds.
   }
  }
  return {...packet,trade_date:today,sectors:[],collector:{session:packet.session}};
 }catch{return null;}
}
// Server-rendered publications are held to exactly the same schema as network reads.
// Suppress only the initial duplicate fetch. Timers and explicit user refreshes run as usual.
function hydrateOpeningCards(){
 const opening=state.opening,seeded=new Set();
 if(!opening?.cards)return seeded;
 const age=Date.now()-quoteTime(opening.issued_at);
 for(const key of ['economicCalendar','marketReading','weekendBrief']){
  const packet=opening.cards[key],spec=feeds.find(f=>f.key===key);
  if(!spec||packet?.source!==spec.source||packet.schema_version!==1)continue;
  try{
   if(!spec.valid(packet))continue;
   if(key==='economicCalendar'&&(packet.month!==opening.day.slice(0,7)||packet.schedule_day>opening.day))continue;
   if(key==='marketReading'&&packet.trade_date!==opening.day)continue;
   if(key==='weekendBrief'&&(packet.market_through>opening.day||packet.next_trade_day<opening.day||
       quoteTime(packet.generated_at)>Date.now()+60000))continue;
   state[key]=packet;
   const lifetime=key==='marketReading'&&opening.session!=='closed'?30000:900000;
   if(age>=-60000&&age<=lifetime)seeded.add(key);
  }catch{
   // The primary JSON feed can still load this individual card.
  }
 }
 delete opening.cards;
 return seeded;
}
let initialCards;
function currentOpening(){
 return ['overview','indices'].includes(state.page)&&!state.demo&&state.opening?.day===chinaDay(new Date())?state.opening:null;
}
function normalizeDashboard(raw,indexOnly=false){
 const d={...baseData(),...raw};const canonical=d.sectors.filter(isCanonicalSector);
 if(canonical.length)d.sectors=canonical;d.sectors=Array.from(new Map(d.sectors.map(s=>[s.id,s])).values());
 mergeCloudNews(d,relayOnly&&!state.demo&&state.page!=='overview'?state.cloudNews:null);
 if(relayOnly&&!state.demo){
  const research=state.page==='settings'?state.cloudResearch:null;
  if(research){
   const withResearch=item=>({...item,...research.entities?.[item.id]});
   d.market=d.market.map(withResearch);
   d.sectors=d.sectors.map(withResearch);
   for(const key of ['data_checks','validation_summary','fund_summary','fund_state','equity_collection']){
    if(research[key]!=null)d[key]=research[key];
   }
   d.research_as_of=research.generated_at;
  }
  const opening=currentOpening();
  const daily=state.page==='indices'?indexMarket():state.cloudDaily||(state.page==='overview'?state.indexDaily:null);
  const feed=state.liveQuotes?.source==='sxdata_relay'?state.liveQuotes:opening;
  const trustedQuote=quote=>quote?.provider==='stock_api'?quote:undefined;
  const trustedDaily=item=>{
   const additions=Object.values({...opening?.bars?.[item.id],...daily?.bars?.[item.id]}).sort((a,b)=>a.date.localeCompare(b.date));
   const latest=additions.at(-1),capHistory=daily?.market_caps?.[item.id]||{};
   const capDate=Object.keys(capHistory).sort().at(-1)||latest?.date,cap=capHistory[capDate]??latest?.market_cap_cny;
   const hist=new Map((item.history||[]).filter(bar=>(bar.provider||bar.source||item.provider)==='stock_api').map(bar=>[bar.date,bar]));
   for(const bar of additions)hist.set(bar.date,bar);
   const caps=new Map((item.market_cap_history||[]).map(row=>[row.date,row]));
   for(const row of additions)if(finite(row.market_cap_cny))caps.set(row.date,{date:row.date,value:row.market_cap_cny});
   for(const [date,value] of Object.entries(capHistory))caps.set(date,{date,value});
   const official=latest&&latest.date>=(item.daily_quote?.quote_date||'')?{
    quote_date:latest.date,quote_timestamp:latest.as_of,price:latest.close,change_pct:latest.change_pct,
    timestamp_quality:'daily_close',provider:'stock_api',
   }:trustedQuote(item.daily_quote);
   return {
   ...item,
   price:trustedQuote(item)?.price,
   daily_quote:official,
   live_quote:trustedQuote(item.live_quote),
   page_quote:undefined,
   history:[...hist.values()].sort((a,b)=>a.date.localeCompare(b.date)),
   market_cap:finite(cap)?cap:item.market_cap,market_cap_date:finite(cap)?capDate:item.market_cap_date,
   market_cap_history:[...caps.values()].sort((a,b)=>a.date.localeCompare(b.date)),
   };
  };
  const update=(entity,quotes)=>{
   const item=trustedDaily(entity);
   const cached=item.live_quote;
   const incoming=quotes?.find(quote=>quote.id===entity.id);
   const newest=incoming&&incoming.quote_timestamp>=(cached?.quote_timestamp||'')?incoming:cached;
   // Older cached index ticks include exchange totals in the component fields.
   if(newest&&/^sz39900[16]$/.test(entity.id)&&!newest.turnover_basis)
    return {...item,live_quote:{...newest,amount:null,volume:null}};
   return {...item,live_quote:newest};
  };
  const marketById=new Map(d.market.map(item=>[item.id,item]));
  for(const item of feed?.market||[])if(!marketById.has(item.id))marketById.set(item.id,item);
  const order=[...new Set([...mainlandIndexOrder,...marketById.keys()])];
  d.market=order.filter(id=>marketById.has(id)).map(id=>update(marketById.get(id),feed?.market));
  const exchange=state.taxonomy==='sse'&&['sectors','overview'].includes(state.page);
  if(!indexOnly&&(exchange||d.sectors.length)){
   const stockFeed=state.relayStocks?.trade_date===chinaDay(new Date())?state.relayStocks.stocks:[];
   const stocks=new Map(stockFeed.map(q=>[q.id,q]));
   const withStockReference=st=>{
    const record=state.cloudDaily?.stocks?.[st.ts_code];
    const stock=record&&record.quote_date>=(st.quote_date||'')?{...st,...record}:st;
    const flow=research?.moneyflow?.stocks?.[st.ts_code];
    return flow?{...stock,moneyflow:{...flow,date:research.moneyflow.trade_date}}:stock;
   };
   if(exchange){
    const referenceStocks=new Map(d.sectors.flatMap(entity=>(entity.stocks||[]).map(st=>[st.ts_code,withStockReference(st)])));
    d.sectors=(feed?.sectors||[]).map(item=>({
     ...item,stocks:(item.reference?.stocks||[]).map(row=>{
      const quote=stocks.get(row.ts_code),ref=referenceStocks.get(row.ts_code);
      return {...ref,...row,name:quote?.name||ref?.name||row.ts_code,live_quote:quote};
     }),
    }));
   }else{
    const estimates=new Map((state.relayStocks?.board_estimates||[]).map(q=>[q.id,q]));
    d.sectors=d.sectors.map(entity=>({
     ...trustedDaily(entity),
     proxy:undefined,
     intraday_estimate:estimates.get(entity.id),
     stocks:entity.stocks?.filter(st=>st.provider==='stock_api')
      .map(st=>({...trustedDaily(withStockReference(st)),live_quote:stocks.get(st.ts_code)||trustedQuote(st.live_quote)})),
    }));
   }
  }
  const sessions={morning:'上午交易中',afternoon:'下午交易中',midday_break:'午间休市',closing_auction:'收盘集合竞价',post_close:'已收盘',closed:'休市'};
  if(feed?.trade_date===chinaDay(new Date())&&sessions[feed.collector?.session]){
   d.market_session={...d.market_session,label:sessions[feed.collector.session]};
  }
  d.eastmoney_sectors=[];
  d.sources=connectedSources(state.connectedSources, feed);
  return d;
 }
 const page=state.demo?null:currentPageQuotes();
 if(page?.schema_version===1){
  d.page_collector=page.collector;d.eastmoney_sectors=page.sectors||[];
  d.sources=[...d.sources.filter(x=>x.id!=='eastmoney_page'),{id:'eastmoney_page',name:'东方财富网页采样',type:'page_crawler',provider:'eastmoney_page',url:'https://quote.eastmoney.com/center/hszs.html',status:page.collector?.status||'pending',last_success:page.collector?.last_success,message:'五分钟采样；每轮最多两页行业、一次翻页；失败冷却30分钟'}];
  d.market=d.market.map(e=>({...e,page_quote:(page.market||[]).find(q=>q.id===e.id)}));
  d.intraday={...d.intraday};for(const [id,bucket] of Object.entries(page.intraday||{})){
   const prior=Array.isArray(d.intraday[id])?d.intraday[id]:d.intraday[id]?.points||[];
   d.intraday[id]={points:[...prior,...(bucket.points||[])]};
  }
 }
 if(['sectors','overview'].includes(state.page)&&state.taxonomy==='eastmoney')d.sectors=(d.eastmoney_sectors||[]).map(e=>({...e,page_quote:e}));
 return d;
}
function newsKind(row){
 if(row?.source_id==='stock_api:major_news')return '要闻';
 return String(row?.source_id||'').startsWith('stock_api:')||row?.category==='财经快讯'?'快讯':'资讯';
}
function newsInGroup(n){
 if(state.newsFilter==='官方信息')return n.credibility==='official';
 if(state.newsFilter==='可靠媒体')return ['reliable','trusted','media'].includes(n.credibility);
 if(state.newsFilter==='未核实传言')return n.credibility==='rumor';
 return (state.newsFilter==='全部'||newsKind(n)===state.newsFilter)&&
  (state.preferences.showRumors||n.credibility!=='rumor');
}
function publishedNewsClock(rows,short=false){
 const now=Date.now();
 for(const n of rows||[]){
  const t=newsPublishedTime(n.published_at);
  if(t!==null&&t<=now&&newsInGroup(n)&&(!newsPageView.channel||newsPageView.channel===n.source))
   return '最新发布 '+dateText(t)+(short?'':' 北京时间');
 }
 return '';
}
function retainDayDigest(incoming,previous,day){
 const date=incoming.date||day;
 if(incoming.summary||!previous?.summary||previous.date!==date)return {...incoming,date};
 return {...previous,date,status:incoming.status==='temporarily_unavailable'?incoming.status:'updating',
  retry_after:incoming.retry_after,current_article_count:incoming.current_article_count};
}
// Older China-market feeds can omit the UTC offset on their local wall clock.
function newsPublishedTime(value){
 if(typeof value!=='string'||!value.trim())return null;
 const stamp=value.trim();
 return quoteTime(/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/.test(stamp)?stamp.replace(' ','T')+'+08:00':stamp);
}
function mergeCloudNews(d,news){
 let rows=d.news;
 if(news){
  const articles=new Map(rows.map(article=>[article.id,article]));
  for(const article of [...(news.recent_articles||[]),...news.articles]){
   articles.set(article.id,{...article,analysis_queue:'tencent_news'});
  }
  rows=[...articles.values()];
 }
 d.news=rows.map(article=>({article,published:newsPublishedTime(article.published_at)??-Infinity}))
  .sort((a,b)=>b.published-a.published||String(a.article.id||'').localeCompare(String(b.article.id||'')))
  .map(row=>row.article);
 if(!news)return;
 const digest=news.news_digest;
 if(digest&&(digest.date||news.trade_date)>=(d.news_digest?.date||'')){
  const day=digest.date||news.trade_date;
  const effective=retainDayDigest(digest,d.news_digest,day);
  if(!effective.summary){
   d.previous_news_digest=[d.news_digest,news.previous_digest]
    .filter(item=>item?.summary&&item.date<day).sort((a,b)=>b.date.localeCompare(a.date))[0];
  }
  d.news_digest=effective;
 }
}
function taxonomyLabel(d){
 if(relayOnly&&!state.demo&&state.taxonomy==='sse')return usingThsRadar()?'同花顺':'交易所指数';
 if(!relayOnly&&state.taxonomy==='eastmoney')return '东方财富行业 网页采样';
 return d.sectors.length&&d.sectors.every(isCanonicalSector)?'申万一级 '+d.sectors.length+' 个行业':'行业分类等待更新';
}
function usingThsRadar(){return relayOnly&&!state.demo&&state.page==='sectors'&&radarView.ths;}
function industryOptions(){
 return relayOnly&&!state.demo?[['sw','申万一级'],['hot','热门'],['tech','热门科技'],['ths','同花顺'],['sse','交易所指数']]:[['sw','申万行业'],['eastmoney','东方财富 网页采样']];
}
const boardKind=sector=>window.GuanlanIndustries.kind(sector.id,sector.kind);
const thsFilters=[['industry','行业'],['fine','细分行业'],['concept','概念'],['theme','主题'],['other','其他行业'],['all','全部']];
const exchangeFilters=[['exchange','行业指数'],['basket','主题指数'],['all','全部']];
function providerName(value){return({hsi_report:'恒生指数公司',stock_api:relayOnly?'行情接口':'Tushare',tushare:'Tushare',tencent:'腾讯行情',sina:'新浪行情',eastmoney:'东方财富',baostock:'BaoStock',eastmoney_page:'东方财富网页'})[value]||value||'来源待确认';}
const chinaDate=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai'});
function chinaDay(value){if(!value)return null;const text=String(value);if(/^\d{8}$/.test(text))return`${text.slice(0,4)}-${text.slice(4,6)}-${text.slice(6,8)}`;if(/^\d{4}-\d{2}-\d{2}$/.test(text))return text;const d=new Date(value);return Number.isFinite(d.getTime())?chinaDate.format(d):null;}
function quoteTime(value,daily=false){if(!value)return null;let text=String(value);if(/^\d{8}$/.test(text))text=chinaDay(text);if(/^\d{4}-\d{2}-\d{2}$/.test(text))text+=daily?'T15:00:00+08:00':'T00:00:00+08:00';const t=new Date(text).getTime();return Number.isFinite(t)?t:null;}
const chinaClock=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
function indexUpdate(q){
 const stamp=q.time!==null&&q.time!==undefined?chinaClock.format(q.time):'';
 return q.day&&stamp?`指数更新时间 ${q.is_today?'':q.day+' '}${stamp}`:'指数更新时间待确认';
}
function displayQuote(entity,now=new Date()){
  const today=chinaDay(now),nowMs=new Date(now).getTime(),candidates=[];
  const add=(value,origin)=>{if(!value||!finite(value.price))return;const quality=value.timestamp_quality||'',daily=quality==='daily_close',stamp=value.quote_timestamp||value.as_of||value.quote_date||value.date;const day=chinaDay(value.quote_date||stamp),time=quoteTime(stamp,daily);const trusted=daily||['source_reported','exchange_timestamp'].includes(quality);if(day&&day>today||time&&time>nowMs+60000)return;let change=finite(value.change_pct)?Number(value.change_pct):finite(value.previous_close)&&Number(value.previous_close)>0?(Number(value.price)/Number(value.previous_close)-1)*100:null;candidates.push({price:Number(value.price),change_pct:change,as_of:stamp,day,time,quality,daily,trusted,origin,provider:value.provider||entity.provider});};
  add(entity,'primary');add(entity.daily_quote,'daily');add(entity.live_quote,'live');
  if(!candidates.some(q=>q.daily)){const bars=(entity.history||[]).filter(b=>finite(b.close)&&b.complete!==false&&b.is_complete!==false&&chinaDay(b.date)<=today&&(chinaDay(b.date)<today||b.complete===true||nowMs>=quoteTime(b.date,true)+15*60000)).slice().sort((a,b)=>String(a.date).localeCompare(String(b.date)));const last=bars.at(-1);if(last)add({...last,price:last.close,as_of:last.as_of||last.date,timestamp_quality:'daily_close',provider:last.provider||last.source||entity.provider},'history');}
  const confirmed=candidates.filter(q=>q.trusted&&q.day&&q.time!==null),pool=confirmed.length?confirmed:candidates;
  pool.sort((a,b)=>String(b.day||'').localeCompare(String(a.day||''))||(b.time||0)-(a.time||0)||(b.daily?1:0)-(a.daily?1:0)||(b.origin==='live'?1:0)-(a.origin==='live'?1:0));
  const newestDay=pool[0]?.day;
  const finalDaily=confirmed.find(x=>x.daily&&x.day===newestDay&&nowMs>=quoteTime(x.day,true));
  let q=(finalDaily||pool[0])||{price:null,change_pct:null,as_of:null,day:null,origin:'none',provider:entity.provider};
  const page=entity.page_quote,observed=quoteTime(page?.observed_at),pageDay=chinaDay(page?.observed_at);
  if(page&&finite(page.price)&&page.timestamp_quality==='page_observed'&&pageDay<=today&&observed<=nowMs+60000&&(q.quality==='page_observed'||!finite(q.price)||pageDay===today&&(!q.is_today&&q.day!==today||!q.daily&&(!q.time||observed-q.time>300000)))){
   q={price:Number(page.price),change_pct:page.change_pct,as_of:page.observed_at,day:pageDay,time:observed,quality:'page_observed',daily:false,trusted:false,origin:'page',provider:'eastmoney_page'};
  }
  const finalToday=candidates.some(x=>x.daily&&x.day===today&&x.trusted),isToday=q.day===today;
  let label='等待行情';if(finite(q.price)){if(q.origin==='page')label=q.day===today?'网页观测 非交易所时点':`${q.day} 网页观测`;else if(!q.trusted)label='时点未确认';else if(q.daily)label=isToday?'今日收盘':`${q.day} 收盘`;else if(isToday)label=nowMs>=quoteTime(today,true)?finalToday?'今日行情 日线已更新':'今日行情 待最终日线':'当日行情快照';else label=`${q.day||'日期未确认'} 历史快照`;}
  return{...q,label,is_today:isToday,has_today_daily:finalToday,stale:!isToday};
}
function selectedMarket(d){return d.market.find(x=>x.id===state.marketSelected)||d.market[0]||{};}
function isGlobalIndex(item){return globalIndexOrder.includes(item?.id)&&['HK','US'].includes(item.market);}
function sessionQuote(entry,now=Date.now()){
 const official=entry?.official_quote,stamp=official?.quote_timestamp,at=typeof stamp==='string'&&quoteTime(stamp);
 const end=at&&quoteTime(entry.windows?.at(-1)?.[1]);
 if(official?.provider==='hsi_report'&&official.timestamp_quality==='source_reported'&&
    official.quote_date===entry.date&&at&&stamp.slice(0,10)===entry.date&&stamp.endsWith('+08:00')&&
    at<=now&&end<=now&&at>=end-600000&&at<=end&&at>=quoteTime(entry.points?.at(-1)?.[0])&&
    Number.isFinite(official.price)&&official.price>0&&official.previous_close>0&&
    (!entry.previous_close||Math.abs(official.previous_close-entry.previous_close)<=.011))return official;
 const q=entry?.quote,ts=q?.quote_timestamp,t=typeof ts==='string'&&quoteTime(ts);
 if(!q||entry.provider!=='tencent'||q.provider!==entry.provider||q.quote_date!==entry.date||
    !t||ts.slice(0,10)!==entry.date||t>now||!Number.isFinite(q.price)||q.price<=0||
    !entry.windows?.some(([a,b])=>quoteTime(a)<=t&&t<=quoteTime(b)))return null;
 return q;
}
function latestObserved(entry,now=Date.now()){
 const point=entry?.points?.at(-1),quote=sessionQuote(entry,now);
 return quote&&(!point||quoteTime(quote.quote_timestamp)>=quoteTime(point[0]))?[quote.quote_timestamp,quote.price]:point;
}
// The small index feed can paint the global curves while the full daily
// archive is in flight. It never replaces the domestic or sector archive.
// The archive and its compact view are published a few seconds apart. A
// response that started later can still contain an older overseas tick.
// Compare whole exchange series, never splice points from different sessions.
function newerSessions(packet,alternative){
 let entries=packet.global_intraday;
 if(!entries||!alternative?.global_intraday)return packet;
 const now=Date.now();
 for(const id of globalIndexOrder){
  const a=entries[id],b=alternative.global_intraday[id];
  if(!a||!b||a===b||a.date>b.date)continue;
  const stamp=entry=>quoteTime(latestObserved(entry,now)?.[0])||0;
  const other=stamp(b),current=stamp(a);
  if(other<=current||other>now)continue;
  if(entries===packet.global_intraday)entries={...entries};
  entries[id]=b;
 }
 return entries===packet.global_intraday?packet:{...packet,global_intraday:entries};
}
let selectedMarketInputs;
function indexMarket(){
 const small=state.indexDaily,full=state.cloudDaily;
 if(!full||!small)return small||full;
 const cached=selectedMarketInputs,tiles=state.page==='indices';
 if(cached?.small===small&&cached.full===full&&cached.tiles===tiles)return cached.value;
 // Returning from the board must restore full daily history, even if its
 // minute quotes are older. newerSessions still picks the freshest ticks.
 const preferSmall=(tiles||!small.tile_history)&&(small.trade_date!==full.trade_date?small.trade_date>full.trade_date:
   (small.arrived||0)>(full.arrived||0));
 const value=preferSmall?newerSessions(small,full):newerSessions(full,small);
 selectedMarketInputs={small,full,tiles,value};
 return value;
}
function globalReference(item,now=Date.now()){
 const entry=indexMarket()?.global_intraday?.[item.id];
 const latest=latestObserved(entry,now),daily=item.history?.at(-1);
 if(!latest||entry.date<=(daily?.date||'')||quoteTime(latest[0])>now)return null;
 const [timestamp,price]=latest;
 return {date:entry.date,timestamp,price,provider:entry.provider,
  change_pct:changeFromClose(price,entry.previous_close??sessionQuote(entry,now)?.previous_close),
  atClose:quoteTime(timestamp)===quoteTime(entry.windows.at(-1)[1])};
}
function globalClock(item){
 return new Intl.DateTimeFormat('zh-CN',{timeZone:item.market==='HK'?'Asia/Hong_Kong':'America/New_York',
  hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
}
function overviewIndices(d){
 const global=state.demo?{}:indexMarket()?.global_indices||{};
 const hongKong=globalIndexOrder.map(code=>global[code]).filter(row=>row?.market==='HK');
 const overseas=globalIndexOrder.map(code=>global[code]).filter(row=>row?.market==='US');
 const items=indexView.region==='china'?[...d.market,...hongKong]:overseas;
 const requested=indexView.selected[indexView.region];
 const match=items.find(row=>row.id===requested);
 return {items,selected:match||(globalIndexOrder.includes(requested)||mainlandIndexOrder.includes(requested)?null:items[0])};
}
function mainlandClosed(day){
 const snapshot=state.liveQuotes||currentOpening();
 return (snapshot?.trade_date===day&&snapshot.collector?.session==='closed')||
  mainlandClosures.some(([start,end])=>start<=day&&day<=end);
}
function expectedIndexSession(market,now=Date.now()){
 const [day,time]=indexMarketClocks[market].format(now).split(' ');
 if(day>calendarEnd)return null;
 const weekday=new Date(day+'T00:00:00Z').getUTCDay();
 if(weekday===0||weekday===6||time<'09:30')return null;
 if(market==='CN'?mainlandClosed(day):internationalClosures[market].has(day))return null;
 return day;
}
function priorMainlandSession(day){
 const when=Date.parse(day+'T00:00:00Z');
 for(let i=1;i<=30&&Number.isFinite(when);i++){
  const d=new Date(when-i*86400000),date=d.toISOString().slice(0,10);
  if(date<=calendarEnd&&d.getUTCDay()%6&&!mainlandClosed(date))return date;
 }
 return null;
}
function overviewPulse(now=Date.now()){
 if(!relayOnly||state.demo)return null;
 return window.GuanlanMarketPulse?.read(state.relayStocks,state.marketFundamentals,now,priorMainlandSession);
}
function selectedMarketState(d){
 const own=d.market_session?.label||'待更新';
 if(state.page!=='overview'||state.demo)return own;
 const item=overviewIndices(d).selected;
 if(!isGlobalIndex(item))return mainlandClosed(chinaDay(new Date()))?'休市':own;
 const entry=indexMarket()?.global_intraday?.[item.id],now=Date.now();
 const label=item.market==='HK'?'港股':'美股';
 const expected=expectedIndexSession(item.market,now);
 if(!expected)return label+'休市';
 if(entry?.date!==expected||!entry.windows?.length)return label+'待更新';
 const ranges=entry.windows.map(pair=>pair.map(t=>quoteTime(t)));
 const end=ranges.at(-1)[1];
 if(now>=end)return label+'已收盘';
 if(ranges.some(([a,b])=>a<=now&&now<=b))
  return item.market==='HK'&&end-now<600000?label+'收盘竞价':label+'交易中';
 return label+'午休';
}
function overviewSessionKey(){
 const now=Date.now(), pulse=overviewPulse(now);
 const dates=[chinaDay(new Date(now)),...Object.keys(indexMarketClocks).map(market=>expectedIndexSession(market,now))];
 return dates.join('|')+'#'+[pulse?.status,!!pulse?.end].join('|');
}
function indexQuotePending(item,quote){
 if(!relayOnly||state.demo||!['overview','indices'].includes(state.page))return false;
 const expected=expectedIndexSession(isGlobalIndex(item)?item.market:'CN');
 return !finite(quote.price)||Boolean(expected&&(quote.date||quote.day)!==expected);
}
function quoteLoading(compact=false,keys=[],detail='等候首批行情数据'){
 const failed=keys.length>0&&keys.every(key=>publications.get(key)?.failures);
 const active=state.preferences.autoRefresh&&!failed;
 const title=failed?'行情暂未读到':active?'行情更新中':'行情待更新';
 return h('span',{class:`quote-loading ${compact?'compact':''} ${active?'':'is-idle'}`,role:compact?null:'status'},
  h('span',{class:'quote-loading-mark','aria-hidden':true}),
  h('span',{class:'quote-loading-copy'},h('strong',{class:'quote-loading-title'},title),
   compact?null:h('span',{class:'quote-loading-note'},failed?'稍后重试，也可手动刷新':detail)));
}
function overviewQuoteClock(d){
 if(state.demo||state.page!=='overview'){
  if(relayOnly&&!state.demo&&state.page==='news'&&newsPageView.section==='news')return publishedNewsClock(d.news);
  const stamp=state.page==='reports'?state.reportIndex?.generated_at:state.page==='trend'?state.trends?.generated_at:
   relayOnly&&state.page==='news'?(newsPageView.section==='news-announcements'?state.companyAnnouncements?.collection_checked_at:
    newsPageView.section==='news-policy'?state.policyWatch?.generated_at:null):
   relayOnly&&state.page==='sectors'?d.sectors.map(row=>row.live_quote?.quote_timestamp||row.quote_timestamp||row.daily_quote?.quote_timestamp).filter(Boolean).sort().at(-1):
   relayOnly&&state.page==='settings'?state.connectedSources?.as_of:relayOnly&&!state.demo?null:d.generated_at;
  return stamp?`${dateText(stamp)} 北京时间`:'';
 }
 const {selected}=overviewIndices(d);
 if(!selected)return '指数行情待更新';
 const q=displayQuote(selected),global=isGlobalIndex(selected);
 const reference=global?globalReference(selected):null;
 if(indexQuotePending(selected,reference||q))return '指数行情待更新';
 if(!global)return q.as_of?`行情 ${dateText(q.as_of)} 北京时间`:'指数行情待更新';
 const zone=selected.market==='HK'?'香港时间':'纽约时间';
 if(reference)return `行情 ${reference.date} ${globalClock(selected).format(quoteTime(reference.timestamp))} ${zone}`;
 return q.day?`收盘 ${q.day} ${zone}`:'指数行情待更新';
}
function quoteCaption(q){return h('div',{class:`quote-caption ${q.is_today?'current':''}`},h('span',{},q.label),h('span',{},q.as_of?dateText(q.as_of,false):'暂无确认时点'),h('span',{},providerName(q.provider)));}
function sentimentLabel(s){if(!(Number(s?.article_count)>0))return'暂无覆盖';return({positive:'偏正面',negative:'偏负面',mixed:'观点分歧',neutral:'中性',unknown:'暂无覆盖'})[s?.label]||'暂无覆盖';}
function sentimentClass(s){return s?.label==='positive'?'up':s?.label==='negative'?'down':s?.label==='mixed'?'rumor':'';}
function sectorName(id,d=data()){return d.sectors.find(x=>x.id===id)?.name||(state.data?.sectors||[]).find(x=>x.id===id)?.name||
 state.marketInsights?.themes?.boards.find(row=>row.code===id)?.name||id||'整体市场';}
function setPreference(name,value){state.preferences[name]=value;local.set('guanlan.preferences',state.preferences);render();}
function sourceCoverage(d){
 const current=chinaDay(new Date());
 const quotes=d.sectors.map(sector=>sectorQuote(sector)).filter(quote=>finite(quote.price)||finite(quote.value));
 return {quoted:quotes.length,today:quotes.filter(quote=>quote.day===current).length,total:d.sectors.length,
  proxy:d.sectors.filter(s=>finite(displayQuote(s.proxy||{}).price)).length,healthy:d.sources.filter(s=>['ok','success','healthy'].includes(s.status)).length};
}

function estimateLabel(estimate){return estimate?.estimate_phase==='close'?'盘后权重股估算':'盘中权重股估算';}
function sectorQuote(sec,now=new Date()){
 const own=displayQuote(sec,now),estimate=sec.intraday_estimate;
 const stamp=quoteTime(estimate?.quote_timestamp);
 if(estimate&&finite(estimate.change_pct)&&stamp!==null&&stamp<=now.getTime()&&chinaDay(estimate.quote_timestamp)===estimate.quote_date&&
    (estimate.quote_date>(own.day||'')||estimate.quote_date===own.day&&!(own.trusted&&finite(own.change_pct))))
  return {value:estimate.change_pct,price:estimate.price,day:estimate.quote_date,quote:own,estimate:true};
 const proxy=displayQuote(sec.proxy||{}),useProxy=!finite(own.price)&&finite(proxy.price);
 return {value:useProxy?proxy.change_pct:own.change_pct,day:useProxy?proxy.day:own.day,price:useProxy?proxy.price:own.price,quote:useProxy?proxy:own,proxy:useProxy};
}
function validationStatus(entity){const v=entity?.validation;return typeof v==='string'?v:v?.status||null;}
function validationBadge(entity){const status=validationStatus(entity);const map={verified:['多源已核对','reliable'],single_source:['单源 未交叉核验','rumor'],conflict:['行情数据冲突','up'],not_comparable:['暂无同日核验','rumor']};return status?pill(...(map[status]||['待交叉核验',''])):null;}
function intradayFor(d,entity,sector){const keys=[sector&&entity?.code?`${sector.id}:proxy:${entity.code}`:null,entity?.id,entity?.code,sector?`${sector.id}:proxy`:null].filter(Boolean);let rows=[];for(const k of keys){const bucket=d.intraday?.[k],points=Array.isArray(bucket)?bucket:bucket?.points;if(Array.isArray(points)&&points.length){rows=points;break;}}rows=rows.map(x=>({...x,timestamp:x.quote_timestamp||x.timestamp||(x.timestamp_quality==='page_observed'?x.observed_at:null)})).filter(x=>finite(x.price)&&x.timestamp&&Number.isFinite(new Date(x.timestamp).getTime())).sort((a,b)=>new Date(a.timestamp)-new Date(b.timestamp));if(!rows.length)return[];const day=t=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai'}).format(new Date(t));const latest=day(rows.at(-1).timestamp);const todayRows=rows.filter(x=>day(x.timestamp)===latest),primary=todayRows.filter(x=>x.provider==='stock_api'&&x.kind==='historical_minute'&&x.source_code===(entity.index_code||entity.code||(entity.id?.startsWith('sh')?entity.id.slice(2)+'.SH':entity.id?.startsWith('sz')?entity.id.slice(2)+'.SZ':entity.id)));return primary.length>=2?primary:todayRows;}
function relayIntraday(snapshot, latest, item, day, recovery){
 const minutes=new Map();
 const start=quoteTime(day+'T09:30:00+08:00');
 function add(row,quality,origins){
  if(!Array.isArray(row))return;
  const [timestamp,price]=row;
  const time=quoteTime(timestamp),seconds=(time-start)/1000,minute=Math.floor(seconds/60);
  if(typeof price!=='number'||!Number.isFinite(price)||price<=0||time===null||minute<0||minute>330||minute>120&&minute<210)return;
  const prior=minutes.get(minute);
  if(!prior||(prior.timestamp_quality===quality?time>=prior.time:
    quality==='source_reported'||prior.timestamp_quality==='constituent_estimate'))
   minutes.set(minute,{timestamp,price,time,minute,seconds,timestamp_quality:quality,
    ...(quality==='minute_backfill'&&origins?.[String(timestamp).slice(0,16)]==='tencent'?{provider:'tencent'}:{})});
 }
 // The relay stores SW minute samples from board_estimates. Recovered and direct prints keep their own provenance.
 const basis=isCanonicalSector(item)&&snapshot?.source==='sxdata_relay'?'constituent_estimate':'source_reported';
 for(const [feed,quality,field='series'] of [[snapshot,'minute_backfill','recovered'],[recovery,'minute_backfill'],[snapshot,basis]]){
  const rows=feed?.trade_date===day?feed[field]?.[item.id]:null;
  if(Array.isArray(rows))for(const row of rows)add(row,quality,feed.supplement_sources?.[item.id]);
 }
 if(latest?.quote_date===day&&latest.timestamp_quality==='source_reported')add([latest.quote_timestamp,latest.price],'source_reported');
 return [...minutes.values()].sort((a,b)=>a.minute-b.minute);
}
function storedSession(item,date){
 if(item.directoryEntry){
  const prior=todayRelayTicks(item,date);
  if(prior.length)return prior;
 }
 const recovery=recoveredIndexMinutes(),archive=recovery?.previous_session;
 const saved=archive?.trade_date===date?relayIntraday(archive,null,item,date,{trade_date:date,series:archive.recovered}):[];
 return saved.length?saved:relayIntraday(indexIntradayFeed(item),item.live_quote,item,date,recovery);
}
function recoveredIndexMinutes(){
 const full=state.minuteRecovery,small=(state.page==='indices'||(state.page==='overview'&&!full))&&state.indexRecovery;
 return small&&(!full||small.generated_at>=full.generated_at)?small:full||currentOpening()?.recovery;
}
function indexIntradayFeed(item){
 const small=state.overviewIndexIntraday||currentOpening()?.intraday,full=state.relayIntraday;
 const light=small?.series?.[item.id],all=full?.series?.[item.id];
 if(!light?.length)return small?.recovered?.[item.id]?.length&&!all?.length?small:full;
 if(!all?.length)return small;
 if(full.trade_date!==small.trade_date)return full.trade_date>small.trade_date?full:small;
 return quoteTime(all.at(-1)[0])>quoteTime(light.at(-1)[0])?full:small;
}
function todayRelayTicks(item,day){
 if(item.directoryEntry){
  const packet=state.sectorSeries,series=packet?.trade_date===day?packet:packet?.previous_session;
  const rows=series?.id===item.id&&series.trade_date===day&&Array.isArray(series.points)?series.points:[];
  const fixes=new Set(Array.isArray(series?.recovered_minutes)?series.recovered_minutes:[]);
  const core=state.relayIntraday,observed=[...(core?.trade_date===day?core.series?.[item.id]||[]:[])],recovered=[];
  for(const row of rows)(fixes.has(String(row?.[0]).slice(0,16))?recovered:observed).push(row);
  return relayIntraday({trade_date:day,series:{[item.id]:observed},recovered:{[item.id]:recovered}},item.live_quote,item,day,state.minuteRecovery);
 }
 const feed=state.liveQuotes||currentOpening();
 const quote=feed?.trade_date===day?[...feed.market,...feed.sectors].find(q=>q.id===item.id):null;
 return relayIntraday(state.page==='overview'?indexIntradayFeed(item):state.relayIntraday,quote,item,day,recoveredIndexMinutes());
}
function tickNote(rows){if(!rows.length)return h('div',{class:'tick-note'},'今日尚无分时采样。交易时段约每五分钟采集，取得两个真实样本后绘图。');const observed=rows.at(-1).timestamp_quality==='page_observed',historical=rows.every(p=>p.provider==='stock_api'&&p.kind==='historical_minute'&&p.frequency==='1min');return h('div',{class:'tick-note'},`${observed?'网页观测时间':'报价时间'} ${dateText(rows.at(-1).timestamp,false)} ${rows.length} 个真实样本 ${historical?'收盘后 真实一分钟数据':'盘中约五分钟更新，调度可能延迟'}`);}
function points(history,metric='index'){return(history||[]).map(x=>({date:metric==='intraday'?x.timestamp:x.date,value:metric==='intraday'?x.price:metric==='cap'?x.value:x.close??x.value,provider:x.provider,timestamp_quality:x.timestamp_quality,minute:x.minute,seconds:x.seconds,kind:x.kind,frequency:x.frequency})).filter(x=>finite(x.value));}
function intradaySegments(values,sameSession){
  const groups=[];
  for(const value of values){
   const last=groups.at(-1);
   if(!last||!sameSession(last.at(-1),value))groups.push([value]);
   else last.push(value);
  }
  return groups;
}
function mainlandSessions(d,item){
  const mainland=/^(?:(?:sh|sz)\d{6}|\d{6}\.(?:SH|SZ|SI))$/i;
  if(!mainland.test(item.code) && !mainland.test(item.id))return [];
  return (d.market||[]).filter(m=>/^(?:sh000001|sz399001)$/.test(m.id))
   .flatMap(m=>(m.history||[]).filter(r=>finite(r.close)&&Number(r.close)>0).map(r=>r.date));
}
function liveChartSample(sample,open,windows,now=Date.now()){
 if(!state.preferences.autoRefresh||state.demo||!sample||!Number.isFinite(open))return false;
 const time=quoteTime(sample.timestamp),minute=(now-open)/60000;
 return time!==null&&time<=now&&now-time<=180000&&windows.some(([start,end])=>
  minute>=start&&minute<end&&time>=open+start*60000);
}
function changeFromClose(price,previous){
 return finite(price)&&finite(previous)&&Number(previous)>0?(Number(price)/Number(previous)-1)*100:null;
}
function chartPreviousClose(item,day,sessions){
 if(!day)return null;
 const quote=item.live_quote||item;
 const rows=new Map((item.history||[]).map(row=>[row.date,row]));
 const bar=rows.get(day);
 const reference=quote.quote_date===day?quote.previous_close??quote.pre_close:null;
 const prior=[...sessions,...rows.keys()].filter(date=>date<day).sort().at(-1);
 return reference??bar?.previous_close??bar?.pre_close??rows.get(prior)?.close;
}
let chartCount=0;
function chart(history,{height=205,compact=false,color='var(--market-price,#4c85d5)',metric='index',range=state.range,unit='点',today=false,sessions=[],caption=null,emptyLabel=null,intradayAxis=null,live=false,previousClose=null,fundPrice=false}={}) {
  let values=points(history,metric);if(range)values=values.slice(-range);
  // Keep the exchange clock for labels, sample identity and data quality.
  // The two sides of a recess share a single position on the trading-time axis.
  const windows=intradayAxis?.windows||[[0,120],[210,330]];
  const windowAt=minute=>windows.find(([start,end])=>minute>=start&&minute<=end);
  const stop=windows[0][1],resume=windows[1]?.[0]??stop,pause=resume-stop;
  const elapsed=minute=>minute>=resume?minute-pause:minute;
  const wall=offset=>offset>stop?offset+pause:offset;
  const legacy=!today&&metric==='intraday';
  const startOfSession=today||legacy?intradayAxis?.open??(values.length?quoteTime(chinaDay(values[0].date)+'T09:30:00+08:00'):null):null;
  if(legacy)for(const v of values){
   v.seconds=(quoteTime(v.date)-startOfSession)/1000;
   v.minute=Math.floor(v.seconds/60);
  }
  if(today||legacy)values=values.filter(v=>windowAt(v.minute));
  const bars=metric==='index'?new Map((history||[]).map(row=>[row.date,row])):new Map();
  const tradeDays=[...new Set([...sessions,...bars.keys()])].sort();
  const priorDay=new Map(tradeDays.slice(1).map((day,i)=>[day,tradeDays[i]]));
  function sampleChange(sample){
   if(metric==='intraday')return changeFromClose(sample.value,previousClose);
   const bar=bars.get(sample.date);
   if(!bar)return null;
   const reported=bar.change_pct??bar.pct_chg;
   return finite(reported)?Number(reported):
    changeFromClose(sample.value,bar.previous_close??bar.pre_close??bars.get(priorDay.get(sample.date))?.close);
  }
  if(today?!values.length:values.length<2||(metric==='intraday'&&new Set(values.map(v=>v.date)).size<2)){
   if(compact)return null;
   const emptyPlot=h('div',{class:'empty-chart'},h('span',{},emptyLabel||(today?'今日暂无分时数据':metric==='intraday'?'分时不足两个时点，等待更新':metric==='cap'?'历史市值样本不足':'等待历史行情')));
   return caption?h('div',{},caption,emptyPlot):emptyPlot;
  }
  const narrow=!compact&&window.matchMedia?.('(max-width: 560px)')?.matches;
  const w=compact?80:narrow?350:620, hh=narrow?Math.min(height,195):height, left=compact?0:8,right=compact?0:56,top=compact?3:14,bottom=compact?3:30;
  let lo=Math.min(...values.map(v=>Number(v.value))),hi=Math.max(...values.map(v=>Number(v.value)));let pad=(hi-lo)*.18||Math.max(Math.abs(hi)*.005,fundPrice?.002:1);lo-=pad;hi+=pad;
  const sessionLength=windows.at(-1)[1];
  const timeLabel=intradayAxis?.clock||chinaClock;
  const offset=v=>elapsed(Math.min(windowAt(v.minute)[1],v.seconds/60));
  const first=legacy?offset(values[0]):0,last=legacy?offset(values.at(-1)):elapsed(sessionLength);
  const sessionX=minute=>left+elapsed(minute)/last*(w-left-right);
  const sampleX=v=>left+(offset(v)-first)/(last-first||1)*(w-left-right);
  const dailyDays=metric!=='intraday' ? [...new Set([...sessions,...history.map(r=>r.date)])]
    .filter(day=>typeof day==='string' && day>=values[0].date && day<=values.at(-1).date).sort() : [];
  const daySlot=new Map(dailyDays.map((date,i)=>[date,i]));
  const sampledDays=new Set(values.map(v=>v.date));
  const sampledMinutes=new Map(values.map((v,i)=>[v.minute,i]));
  const cadence=legacy&&values.every(v=>v.kind==='historical_minute'&&v.frequency===values[0].frequency&&v.provider===values[0].provider)
   ?Number(/^(\d+)min$/.exec(values[0].frequency)?.[1])*60000:null;
  const sampledTimes=cadence?new Set(values.map(v=>new Date(v.date).getTime())):null;
  const X=i=>{
   if(today||legacy)return sampleX(values[i]);
   const fraction=dailyDays.length>1?daySlot.get(values[i].date)/(dailyDays.length-1):i/(values.length-1);
   return left+fraction*(w-left-right);
  };
  const Y=v=>top+(hi-Number(v))/(hi-lo)*(hh-top-bottom);
  const chartLabel=`${metric==='intraday'?'分时':metric==='cap'?'市值':fundPrice?'基金收盘价':'指数'}趋势，${values[0].date}至${values.at(-1).date}`;
  const el=s('svg',{viewBox:`0 0 ${w} ${hh}`,class:compact?'spark':today?'chart session-chart':'chart',role:'img','aria-label':chartLabel});
  if(compact)el.setAttribute('aria-hidden','true');
  if(today&&!compact){
   const defs=s('defs'),gradient=s('linearGradient',{id:'market-fill-'+(++chartCount),x1:0,x2:0,y1:0,y2:1});
   gradient.append(s('stop',{offset:'0%', 'stop-color':color,'stop-opacity':.20}),s('stop',{offset:'100%','stop-color':color,'stop-opacity':.01}));
   defs.append(gradient);el.append(defs);
  }
  if(!compact){for(let i=0;i<5;i++){let y=top+i*(hh-top-bottom)/4;el.append(s('line',{x1:left,y1:y,x2:w-right,y2:y,stroke:'#e9eef4','stroke-dasharray':'3 5'}));const text=s('text',{x:w-right+10,y:y+3});text.textContent=metric==='cap'?amount(hi-(hi-lo)*i/4):num(hi-(hi-lo)*i/4,fundPrice?3:0);el.append(text);}}
  if(today&&!compact){
   const marks=intradayAxis?.marks||[[0,'09:30'],[60,'10:30'],[120,'11:30'],[210,'13:00'],[270,'14:00'],[330,'15:00']];
   for(const [minute,label] of marks){
    if(pause&&minute===resume)continue;
    if(narrow&&pause&&minute!==0&&minute!==stop&&minute!==sessionLength)continue;
    const t=s('text',{x:sessionX(minute),y:hh-7,'text-anchor':minute===0?'start':minute===sessionLength?'end':'middle'});
    t.textContent=pause&&minute===stop?label+' / '+timeLabel.format(startOfSession+resume*60000).slice(0,5):label;el.append(t);
   }
  }else if(legacy){
   for(const i of [0,values.length-1]){
    const label=s('text',{x:X(i),y:hh-7,'text-anchor':i?'end':'start'});
    label.textContent=timeLabel.format(quoteTime(values[i].date)).slice(0,5);el.append(label);
   }
  }
  if(today||legacy){
   // Join two real boundary prints only when their trading minutes are adjacent.
   const segments=intradaySegments(values,(a,b)=>(windowAt(a.minute)===windowAt(b.minute)||
    a.minute===stop&&b.minute<=resume+1)&&(!legacy||a.provider===b.provider));
   for(const group of segments){
    if(group.length===1){
     const [v]=group;el.append(s('circle',{class:'isolated-sample',cx:sampleX(v),cy:Y(v.value),r:2,fill:color}));
    }else{
     const path=group.map((v,i)=>`${i?'L':'M'}${sampleX(v).toFixed(2)} ${Y(v.value).toFixed(2)}`).join(' ');
     if(!compact&&today)el.append(s('path',{d:path+' L'+sampleX(group.at(-1))+' '+(hh-bottom)+' L'+sampleX(group[0])+' '+(hh-bottom)+' Z',
      fill:'url(#market-fill-'+chartCount+')','pointer-events':'none'}));
     el.append(s('path',{class:'session-line',d:path,stroke:color,'stroke-width':1.8,fill:'none','stroke-linecap':'round','stroke-linejoin':'round'}));
    }
   }
   if(live&&!compact){
    const last=values.at(-1),cx=sampleX(last),cy=Y(last.value);
    const marker=s('g',{class:'chart-live-point','pointer-events':'none'});
    marker.append(s('title'));
    marker.firstChild.textContent='分时行情持续更新';
    marker.append(s('circle',{class:'chart-live-halo',cx,cy,r:5,fill:color}),
     s('circle',{cx,cy,r:2.7,fill:color}));
    el.append(marker);
   }
  }else{
   for(let i=0;i<4;i++){
    const j=Math.round(i*(values.length-1)/3);
    const t=s('text',{x:X(j),y:hh-7,'text-anchor':i===0?'start':i===3?'end':'middle'});
    t.textContent=String(values[j].date).slice(5);el.append(t);
   }
   const line=values.map((v,i)=>`${i?'L':'M'}${X(i).toFixed(2)} ${Y(v.value).toFixed(2)}`).join(' ');
   if(dailyDays.length===sampledDays.size)el.append(s('path',{d:`${line} L${X(values.length-1)} ${hh-bottom} L${left} ${hh-bottom} Z`,fill:color,opacity:.065}));
   el.append(s('path',{d:line,stroke:color,'stroke-width':2,fill:'none','stroke-linecap':'round','stroke-linejoin':'round'}));
  }
  if(!today&&!legacy&&!compact){let last=values.at(-1);el.append(s('circle',{cx:X(values.length-1),cy:Y(last.value),r:3.5,fill:color,stroke:'var(--market-surface,#fff)','stroke-width':2}));const title=s('title');title.textContent=`${last.date}: ${num(last.value)}`;el.append(title);}if(!compact){
   el.setAttribute('tabindex','0');el.setAttribute('role','group');
   const overlay=s('g',{class:'chart-crosshair',visibility:'hidden','pointer-events':'none'});
   const vertical=s('line',{y1:top,y2:hh-bottom,stroke:'#334155','stroke-width':1,'stroke-dasharray':'4 3'});
   const intersection=s('circle',{r:5,fill:color,stroke:'var(--market-surface,#fff)','stroke-width':2});
   const stamp=h('span'),value=h('strong'),change=h('span',{class:'chart-change'}),source=h('span');
   const readout=h('div',{class:'chart-readout','aria-hidden':'true'},stamp,value,change,source);
   overlay.append(vertical,intersection);el.append(overlay);let active=values.length-1;
   function showReadout(x,missing){
    el.reading={metric,startOfSession,sample:missing?null:values[active],x};
    el.sync?.(el.reading);
    overlay.setAttribute('visibility','visible');vertical.setAttribute('x1',x);vertical.setAttribute('x2',x);
    intersection.setAttribute('visibility',missing?'hidden':'visible');
    readout.setAttribute('data-active','true');readout.setAttribute('data-missing',String(missing));
    el.setAttribute('aria-label',`${stamp.textContent} ${value.textContent}${change.textContent?' 涨跌幅 '+change.textContent:''}${source.textContent?' '+source.textContent:''}，左右方向键查看相邻样本`);
   }
   function showMissing(label,x){
    stamp.textContent=label;value.textContent='未采集到数据';change.textContent='';source.textContent='';
    showReadout(x,true);
   }
   function show(i){active=Math.max(0,Math.min(values.length-1,i));const v=values[active],x=X(active);
    intersection.setAttribute('cx',x);intersection.setAttribute('cy',Y(v.value));
    stamp.textContent=(today?timeLabel.format(quoteTime(v.date)):metric==='intraday'?dateText(v.date,false):v.date)+(v.timestamp_quality==='page_observed'?' 网页观测':v.timestamp_quality==='minute_backfill'?' 补采分钟收盘价':v.timestamp_quality==='retrieved_only'?' 仅采集时点':'');
    value.textContent=metric==='cap'?amount(v.value):num(v.value,metric==='intraday'||fundPrice?3:2)+' '+unit;
    const delta=sampleChange(v),rounded=finite(delta)?Number(delta.toFixed(2)):null;
    change.textContent=metric==='cap'?'':pct(rounded);
    change.setAttribute('data-direction',sign(rounded));
    change.title='涨跌幅 相对上一交易日收盘';
    source.textContent=v.timestamp_quality==='constituent_estimate'?'权重股估算':v.timestamp_quality==='etf_observation'?'采样':v.provider?providerName(v.provider):'';
    showReadout(x,false);
   }
   function hide(){el.reading=null;el.sync?.(null);overlay.setAttribute('visibility','hidden');readout.setAttribute('data-active','false');el.setAttribute('aria-label',chartLabel);}
   const probe=e=>{
    const ctm=el.getScreenCTM();if(!ctm)return;
    const point=el.createSVGPoint();point.x=e.clientX;point.y=e.clientY;
    const x=point.matrixTransform(ctm.inverse()).x;
    if(e.pointerType==='touch'){if(e.isPrimary!==false)inspect(Math.min(w-right,Math.max(left,x)));return;}
    if(x<left||x>w-right){hide();return;}
    inspect(x);
   };
   const inspect=x=>{
    const fraction=(x-left)/(w-left-right);
    if(today){
     const at=fraction*last;
     const minute=at>last-.5&&sampledMinutes.has(sessionLength)?sessionLength:
      pause&&at>stop-.5&&at<=stop&&sampledMinutes.has(stop)?stop:Math.floor(wall(at)+1e-8);
     if(sampledMinutes.has(minute)){show(sampledMinutes.get(minute));return;}
     const slot=startOfSession+minute*60000;
     if(minute<windowAt(minute)?.[1]&&slot+60000<=(intradayAxis?.availableThrough??Date.now())){
      showMissing(timeLabel.format(slot).slice(0,5),x);return;
     }
     hide();return;
    }
    if(dailyDays.length>1){
     const day=dailyDays[Math.round(fraction*(dailyDays.length-1))];
     if(!sampledDays.has(day)){showMissing(day,x);return;}
    }
    if(cadence){
     const at=first+Math.round(fraction*(last-first)*60000/cadence)*cadence/60000;
     const timestamp=startOfSession+Math.round(wall(at)*60000);
     const clock=chinaClock.format(timestamp);
     if(at>first&&at<last&&!sampledTimes.has(timestamp)){
      showMissing(clock.slice(0,5),x);return;
     }
    }
    let i=0;
    for(let j=1;j<values.length;j++)if(Math.abs(X(j)-x)<Math.abs(X(i)-x))i=j;
    show(i);
   };
   el.axis={dailyDays,inspect,hide,w,left,right};
   // Re-resolve the selection on the replacement chart. Background publications
   // may fill a gap or replace the tick for the selected minute.
   el.resume=(reading,focused)=>{
    if(metric!==reading.metric||startOfSession!==reading.startOfSession)return;
    if(focused)el.focus?.({preventScroll:true});
    const v=reading.sample;
    if(!v)return inspect(reading.x);
    const i=today?sampledMinutes.get(v.minute):values.findIndex(row=>row.date===v.date);
    if(i>=0)show(i);
    else hide();
   };
   el.addEventListener('pointermove',probe);
   el.addEventListener('pointerdown',probe);
   el.addEventListener('pointerleave',e=>{if(e?.pointerType!=='touch')hide();});
   el.addEventListener('focus',()=>show(active));el.addEventListener('blur',hide);
   el.addEventListener('keydown',e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();show(e.key==='Home'?0:e.key==='End'?values.length-1:active+(e.key==='ArrowRight'?1:-1));}});
   return h('div',{},h('div',{class:'chart-header'},caption,readout),el);
  }
  return el;
}
function heading(title,description,d=data()){return h('div',{class:'page-heading'},h('div',{},h('h2',{},title),description?h('p',{},description):null),h('div',{class:'market-state'},h('i',{class:`status-dot ${['ok','ready'].includes(d.status)?'live':''}`}),d.market_session?.label||'等待数据'));}
function buildPage(view){
 const d=data();
 return {d,cov:sourceCoverage(d),conflict:(d.data_checks||[]).some(row=>row.status==='conflict'),body:view(d)};
}
function pageWithAvailableData(view){
 try{return buildPage(view);}catch(error){
  if(state.demo)throw error;
 }
 // A nested field may only be consumed after navigation. Rebuild this page with
 // each published feed independently and discard just the one it cannot render.
 const specs=[dashboardFeed,...(relayOnly?feeds:[pageQuoteFeed])];
 const inputs=specs.filter(spec=>state[spec.key]).map(spec=>[spec,state[spec.key]]);
 for(const [spec] of inputs)state[spec.key]=null;
 let page=buildPage(view);
 for(const [spec,value] of inputs){
  state[spec.key]=value;
  try{page=buildPage(view);continue;}catch{}
  const task=publications.get(spec.key);
  state[spec.key]=null;
  if(task?.previous){
   state[spec.key]=task.previous;
   try{page=buildPage(view);}catch{state[spec.key]=null;}
   task.previous=null;
  }
  if(task){task.failures=Math.max(1,task.failures);task.retryAt=Math.max(task.retryAt,Date.now()+15000);}
 }
 return page;
}
// Identify a visible, selected chart. Never send a chart value for the server to trust.
let focusedReading='';
function selectedReading(){
 const options=[];
 for(const [view,scope,selector,prefix,cursor] of [
  ['glance','market-glance','.glance-reading[aria-expanded=true]','glance-','glance-curve'],
  ['index','market-fundamentals','.fundamental-index-strip [aria-pressed=true]','fundamental-index-','fundamental-index-cursor'],
  ['bond','bond-yield-graphic','.bond-yield-strip [aria-pressed=true]','bond-tenor-','bond-yield-cursor'],
  ['market','fundamental-measures','.fundamental-metric[aria-pressed=true]','fundamental-','fundamental-cursor']
 ]){
  const root=document.getElementById(scope)?.closest?.('section');
  const button=root?.querySelector(selector);
  if(!button?.id?.startsWith(prefix))continue;
  const plot=document.getElementById(cursor);
  const rect=(plot||button).getBoundingClientRect();
  const shown=box=>box.height>0&&box.bottom>40&&box.top<innerHeight;
  if(!shown(rect)&&!shown(button.getBoundingClientRect()))continue;
  const distance=Math.abs((rect.top+rect.bottom-innerHeight)/2);
  const day=plot?.getAttribute('aria-valuetext')?.slice(0,10)||button.querySelector('time')?.dateTime?.slice(0,10);
  options.push({view,key:button.id.slice(prefix.length),day,score:focusedReading===view?-1:distance});
 }
 const current=options.sort((a,b)=>a.score-b.score)[0];
 if(current){delete current.score;return current;}
}
document.addEventListener?.('focusin',event=>{
 if(state.page!=='overview')return;
 const id=event.target?.id||'';
 const view=id.startsWith('glance-')?'glance':id.startsWith('fundamental-index-')?'index':
  id.startsWith('bond-')?'bond':id.startsWith('fundamental-')?'market':'';
 if(view){
  focusedReading=view;
  window.dispatchEvent(new CustomEvent('guanlan:context-change'));
 }
});
window.GuanlanAssistantPage = function(){
 if(state.page==='valuations')return window.GuanlanScreenContext?.()||{page:'valuations'};
 if(state.page==='indices')return window.GuanlanIndices?.context()||{page:'overview',section:'indices'};
 if(state.page==='stocks')return window.GuanlanDirectory?.context()||{page:'stocks'};
 if(state.page==='funds')return window.GuanlanFunds?.[fundView.kind]?.getContext()||{page:fundSections[fundView.kind].page};
 const context={page:state.page};
 if(state.demo)return context;
 const subjects=[];
 const add=(type,value)=>{
  if(typeof value!=='string')return;
  const match=/^(sh|sz)([0-9]{6})$/i.exec(value);
  const code=match?match[2]+'.'+match[1].toUpperCase():value.toUpperCase();
  if(/^\d{6}R?\.(SH|SZ|SI|TI)$/.test(code))subjects.push({type,code});
 };
 if(state.page==='news'){
  context.section=newsPageView.section;
  const notices=context.section==='news-announcements';
  if((notices||context.section==='news')&&document.querySelector?.('.news-workspace')){
   const prefix=notices?'announcement-':'news-';
   const entries=Array.from(document.querySelectorAll?.('.news-workspace article.news-item[id^="'+prefix+'"]')||[]);
   context.visible_stories=entries.slice(0,12).map(row=>row.id.slice(prefix.length));
   if(notices&&entries.length&&entries.every(row=>row.dataset?.disclosure===entries[0].dataset?.disclosure))
     context.visible_day=entries[0].dataset?.disclosure;
   const selection=newsPageView.selectedStory;
   if(selection?.kind===(notices?'announcements':'news')&&context.visible_stories.includes(selection.id))
    context.selected_story={id:selection.id,date:selection.date};
   if(entries.length===1){
    const direct=notices?noticeLink():storyLink();
    if(direct?.id===context.visible_stories[0])context.selected_story={id:direct.id,date:notices?context.visible_day:direct.day};
   }
  }
 }
 if(state.page==='reports')Object.assign(context,reportLibrary?.context());
 if(state.page==='overview'){
  const selected=overviewIndices(data()).selected;
  const reading=selectedReading();
  const comparison=(!reading||reading.view!==focusedReading)&&window.GuanlanBenchmarks?.context();
  if(comparison)return {page:state.page,comparison,chart:'指数对比',subjects:comparison.codes.map(code=>({type:'index',code}))};
  const group=document.querySelector?.('.compass-switch [aria-pressed="true"]')?.id;
  const metric=document.querySelector?.('#fundamental-measures .fundamental-metric[aria-pressed="true"]')?.id;
  if(group)context.compass=group.replace(/^compass-/,'');
  if(reading&&reading.view!=='market')context.reading=reading;
  if(metric&&reading?.view==='market'){
   context.market_metric=metric.replace(/^fundamental-/,'');
   const at=document.getElementById('fundamental-day')?.value;
   const base=document.getElementById('fundamental-base')?.value;
   if(at){
    context.market_day=at;
    const curve=document.querySelector?.('#fundamental-cursor .fundamental-svg')?.dataset;
    if(curve?.first)context.market_from=curve.first;
    if(curve?.overlay)context.market_average=Number(curve.overlay);
   }
   if(at&&base)context.market_base_day=base;
  }
  if(isGlobalIndex(selected))subjects.push({type:'index',code:selected.id});
  else add('index',selected?.id);
  add('sector',state.overviewSelected||directoryView.chartCode);
  context.chart=isGlobalIndex(selected)?(globalIndexMode(selected)==='intraday'?'指数分时':'日线'):
   {intraday:'指数分时',index:'日线',cap:'市值'}[state.metric];
  if(economicView.selected&&!reading){
   const [indicator,at]=JSON.parse(economicView.selected);
   context.indicator=indicator;
   context.indicator_date=chinaDay(at);
  }
 }
 if(state.page==='sectors')add('sector',state.selected);
 if(state.page==='trend'){
  add('sector',trendView.expanded);
  context.window=trendView.window;
  context.trend_group=trendView.group;
  if(trendView.filter!=='all')context.trend_filter=trendView.filter;
 }
 return {...context,subjects};
};
function navigateGrid(nav,blocks){
 const targets=Array.from(nav.querySelectorAll('button,a'));
 if(blocks){
  const here=targets.filter(b=>blocks[b.dataset.jump]?.getBoundingClientRect().top<=Math.max(110,innerHeight*.2));
  const current=scrollY+innerHeight>=document.documentElement.scrollHeight-3?targets.at(-1):here.at(-1)||targets[0];
  current?.setAttribute('aria-current','location');
 }
 nav.addEventListener('keydown',e=>{
  if(e.altKey||e.ctrlKey||e.metaKey||e.isComposing)return;
  const i=targets.indexOf(e.target);
  if(i<0||!['Home','End','ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key))return;
  const columns=Math.max(1,getComputedStyle(nav).gridTemplateColumns.split(' ').length);
  const next={Home:0,End:targets.length-1,ArrowLeft:i-1,ArrowRight:i+1,ArrowUp:i-columns,ArrowDown:i+columns};
  e.preventDefault();
  targets[next[e.key]]?.focus();
 });
}
function showAllPages(){
 if(document.getElementById('nav-picker')?.open)return;
 let selected=null;
 const close=()=>dialog.close();
 const dialog=h('dialog',{id:'nav-picker',class:'nav-picker','aria-labelledby':'nav-picker-title'},
  h('header',{},h('h2',{id:'nav-picker-title'},'全部栏目'),
   h('button',{type:'button','aria-label':'关闭栏目',onClick:close},icon('dismiss',18))),
  h('nav',{'aria-label':'全部研究栏目'},
   pages.map(([id,title,ico])=>h('button',{type:'button','data-pick-page':id,'aria-current':id===state.page?'page':null,
    onPointerdown:e=>primeSection(id,e),onClick:()=>{selected=id;close();}},icon(ico,19),title))),
  relayOnly?h('footer',{},h('a',{href:'./training-progress/'},icon('activity',16),'采集进度'),
   h('a',{href:'./account/'},icon('shield',16),'账户')):null);
 dialog.addEventListener('click',event=>{
  if(event.target!==dialog)return;
  const rect=dialog.getBoundingClientRect();
  if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)close();
 });
 navigateGrid(dialog.querySelector('nav'));
 const followLocation=()=>{selected=null;close();};
 window.addEventListener('hashchange',followLocation,{once:true});
 dialog.addEventListener('close',()=>{
  window.removeEventListener('hashchange',followLocation);
  dialog.remove();
  if(selected&&selected!==state.page){
   go(selected);
   document.getElementById('main')?.focus({preventScroll:true});
  }else document.getElementById('nav-picker-trigger')?.focus({preventScroll:true});
 },{once:true});
 document.body.append(dialog);
 dialog.showModal();
}
function pageMenuButton(){
 return h('button',{type:'button',id:'nav-picker-trigger','aria-label':'全部栏目','aria-haspopup':'dialog',
  onClick:showAllPages},icon('menu',18),h('span',{},'全部'));
}
function mainNav(page){
 if(!mainNavigation){
  const short={overview:'总览',sectors:'板块',news:'资讯',trend:'趋势',valuations:'估值',settings:'设置'};
  const buttons=new Map(pages.map(([id,label,ico])=>[id,h('button',{
   type:'button',title:label,'aria-label':label,'data-main-page':id,onClick:()=>go(id),
   onPointerenter:e=>primeSection(id,e),onFocus:e=>primeSection(id,e),onPointerdown:e=>primeSection(id,e),
  },icon(ico,18),h('span',{class:short[id]?'nav-full-name':null},label),
   short[id]?h('span',{class:'nav-short-name','aria-hidden':'true'},short[id]):null)]));
  mainNavigation={buttons,element:h('nav',{class:'nav','aria-label':'主导航'},[...buttons.values()])};
 }
 for(const [id,button] of mainNavigation.buttons){
  button.className=id===page?'active':'';
  if(id===page)button.setAttribute('aria-current','page');
  else button.removeAttribute?.('aria-current');
 }
 return mainNavigation.element;
}
// A source checkout includes both scripts. Production loads the secondary
// views together exactly once, independently of the live-data requests.
const sectionURL=document.currentScript?.dataset?.sections;
let sectionStatus=document.currentScript?.src?'idle':'ready';
let sectionIntent;
function primeSection(id,event){
 if(document.hidden||navigator.connection?.saveData||navigator.connection?.effectiveType?.includes('2g'))return;
 const indexes=id==='indices',stocks=id==='stocks';
 if(!indexes&&!stocks&&(sectionStatus!=='idle'||!sectionURL||!['sectors','trend','news','reports','settings'].includes(id)))return;
 const prime=()=>indexes?indexAssets().catch(()=>{}):stocks?directoryAssets().catch(()=>{}):ensureSectionViews(true);
 if(event.type==='pointerdown'){
  if(event.pointerType==='touch'&&event.isPrimary)prime();
  return;
 }
 const target=event.currentTarget;
 if(event.type==='focus'?!target.matches(':focus-visible'):event.pointerType!=='mouse')return;
 clearTimeout(sectionIntent);
 sectionIntent=setTimeout(()=>{
  if(!document.hidden&&target.isConnected&&target.matches(':hover,:focus-visible'))prime();
 },140);
}
function ensureSectionViews(warm=false){
 if(sectionStatus!=='idle')return;
 sectionStatus='loading';
 const finish=available=>{
  const requested=!['overview','indices','funds','stocks','valuations'].includes(state.page);
  sectionStatus=available?'ready':warm&&!requested?'idle':'failed';
  if(requested)renderAfterRefresh();
 };
 // Fetch both in parallel and keep an unstyled secondary view off screen.
 Promise.all([fundAsset('/section-pages.css?v=f876c7826bcff2ba',true),sectionURL?fundAsset(sectionURL):null])
  .then(()=>finish(typeof newsPage==='function'&&typeof trendRoom==='function'&&typeof sectors==='function'),()=>finish(false));
}
let insightLoading=false;
function extraReadings(){
 const url=document.documentElement?.dataset?.insights;
 if(!url||insightLoading||window.GuanlanCompass&&window.GuanlanBenchmarks)return;
 insightLoading=true;
 fundAsset(url).then(()=>{
  if(state.page==='overview')renderPublicationChange('insights');
 }).catch(()=>{setTimeout(()=>{insightLoading=false;},30000);});
}
let marketSearch,stockPanel;
function directoryAssets(){
 return Promise.all([fundAsset('/market-directory.js?v=bfbe037b3ce10096'),fundAsset('/market-directory.css?v=42a651b5bebdbb54',true)]);
}
function overviewSearch(){
 if(!marketSearch){
  const activate=()=>{
   directoryAssets().then(()=>window.GuanlanDirectory.bind(marketSearch)).catch(()=>{
    if(document.activeElement===input)input.placeholder='目录暂未载入，点击重试';
   });
  };
  const input=h('input',{type:'search',id:'market-search',role:'combobox','aria-label':'搜索指数、股票、基金或板块',
   'aria-autocomplete':'list','aria-expanded':'false',autocomplete:'off',maxLength:64,enterkeyhint:'search',
   placeholder:'搜索指数、股票、基金、板块',onFocus:activate,onClick:activate});
  marketSearch=h('div',{class:'market-search',role:'search'},icon('search',17),input);
  // The stock and index navigation already prewarms on intent. Do the
  // same for search without opening its catalogue for every reader.
  marketSearch.addEventListener('pointerenter',event=>{
   if(!marketSearch.bound&&event.pointerType==='mouse'&&!document.hidden&&
      !navigator.connection?.saveData&&!/2g/.test(navigator.connection?.effectiveType))
    directoryAssets().catch(()=>{});
  },{passive:true,once:true});
 }
 return marketSearch;
}
function stockPage(){
 if(!stockPanel)stockPanel=h('div',{class:'stock-directory'},h('div',{class:'panel section-loading',role:'status'},
  h('strong',{},'正在打开股票行情'),h('div',{class:'opening-track','aria-hidden':'true'})));
 return stockPanel;
}
function mountDirectory(){
 if(state.page!=='overview')marketSearch?.dismiss?.();
 if(state.page!=='stocks'){window.GuanlanDirectory?.mount(null);return;}
 directoryAssets().then(()=>{
  if(state.page==='stocks'&&stockPanel?.isConnected)window.GuanlanDirectory.mount(stockPanel,{expected:expectedIndexSession,icon});
 }).catch(()=>{
  stockPanel?.replaceChildren(h('section',{class:'panel section-loading'},'股票目录暂时无法打开',button('重新加载',mountDirectory)));
 });
}
// Price ticks only repaint the index tiles. Preserve the search input, IME and
// the directory sort even while the reader is on the other end of the page.
let indexPanel;
function indexAssets(){
 return Promise.all([fundAsset('/index-room.js?v=c935109e0f1176b8'),fundAsset('/index-room.css?v=b212a22271012723',true),fundAsset('/market-directory.js?v=bfbe037b3ce10096')]);
}
function indicesPage(d){
 if(!indexPanel)indexPanel=h('div',{class:'index-room'});
 if(window.GuanlanIndices?.ready)window.GuanlanIndices.paint(d);
 else if(!indexPanel.firstChild){
  indexPanel.append(h('div',{class:'panel section-loading',role:'status'},'正在打开指数行情',h('div',{class:'opening-track'})));
  indexAssets()
   .then(()=>window.GuanlanIndices.start(indexPanel,data()))
   .catch(()=>indexPanel.replaceChildren(h('section',{class:'panel section-loading'},'指数目录暂时无法打开',
    button('重新加载',()=>{indexPanel.replaceChildren();indicesPage(data());}))));
 }
 return indexPanel;
}
let valuationPanel,valuationTask;
function valuationPage(){
 if(!valuationPanel){
  valuationPanel=h('section',{class:'vd-root','aria-label':'估值筛选'});
  loadScreen();
 }
 return valuationPanel;
}
function loadScreen(){
 if(valuationTask)return;
 const host=valuationPanel;
 host.setAttribute('aria-busy','true');
 host.replaceChildren(h('div',{class:'panel section-loading',role:'status'},'正在读取估值筛选…'));
 // Reuse a single static template and one live form across workbench visits.
 // Parse only the fixed, same-origin markup. Data never enters this fragment.
 valuationTask=Promise.all([
  fetch('/valuations/?pane=1',{credentials:'omit',cache:'no-cache',signal:AbortSignal.timeout(15000)})
   .then(r=>{if(!r.ok)throw Error('screen template');return r.text();}),
  fundAsset('/valuations/index-ranks.css?v=1e1d12f8347c1d38',true),
  fundAsset('/valuations/index-ranks.js?v=eac06287c4dd6cfa'),
  fundAsset('/valuations/screen.js?v=754731fed745163b')
 ]).then(([markup])=>{
  const doc=new DOMParser().parseFromString(markup,'text/html');
  const section=doc.querySelector('main.vd-root');
  if(!section?.querySelector('#vd-rows')||!section.querySelector('#vd-tabs')||
     !section.querySelector('#index-ranks')||section.querySelector('script,iframe,object,embed'))throw Error('screen content');
  host.replaceChildren(...section.childNodes);
  window.GuanlanMountRanks(host);
  window.GuanlanMountScreen(host);
 }).catch(()=>{
  host.replaceChildren(h('div',{class:'panel section-loading',role:'status'},'估值筛选暂未载入',button('重新加载',loadScreen)));
 }).finally(()=>{host.removeAttribute('aria-busy');valuationTask=null;});
}
function currentPageView(){
 if(state.page==='valuations')return valuationPage;
 if(state.page==='indices')return indicesPage;
 if(state.page==='stocks')return stockPage;
 if(state.page==='overview'){loadPanels();extraReadings();return overview;}
 if(state.page==='funds')return fundsPage;
 if(sectionStatus!=='ready'){
  ensureSectionViews();
  return ()=>h('section',{class:'panel section-loading',role:'status'},
   sectionStatus==='failed'?[
    h('strong',{},'页面暂时没有加载成功'),
    button('重新加载',()=>{sectionStatus='idle';renderAfterRefresh();})]:
    [h('strong',{},'正在打开'+(pages.find(p=>p[0]===state.page)?.[1]||'工作台')),
     h('div',{class:'opening-track','aria-hidden':'true'})]);
 }
 return {sectors,news:newsPage,reports:reportsPage,trend:trendRoom,settings,analytics}[state.page]||overview;
}
// Some cards (e.g. minute flows) finish independently of renderAfterRefresh.
// Watch only the current layout. A scroll by itself never triggers a resize.
let calendarLayout;
function trackCalendar(shell){
 calendarLayout?.disconnect();
 calendarLayout=null;
 if(state.page!=='overview'||!economicView.selected||!window.ResizeObserver)return;
 const calendar=shell.querySelector('.economic-calendar');
 if(!calendar)return;
 let top,width;
 calendarLayout=new ResizeObserver(()=>{
  if(!calendar.isConnected)return;
  const box=calendar.getBoundingClientRect(),next=box.top+window.scrollY;
  const shift=next-top,was=top-window.scrollY;
  if(width===window.innerWidth&&Math.abs(shift)>1&&window.scrollY>0&&
     was<window.innerHeight*.55&&was+box.height>0&&!shell.querySelector('[data-gl-open]')){
   window.scrollBy({top:shift,behavior:'instant'});
  }
  top=next;width=window.innerWidth;
 });
 calendarLayout.observe(calendar.closest('.market-overview'));
}
function render(){
  const focus=document.activeElement;
  const keepSearch=state.page==='overview'&&!state.demo&&marketSearch?.isConnected&&marketSearch.contains(focus);
  if(keepSearch&&!marketSearch.moveBefore){
   if(!marketSearch.waiting){
    marketSearch.waiting=true;
    focus.addEventListener('blur',()=>{
     marketSearch.waiting=false;
     setTimeout(()=>{if(state.page==='overview')renderAfterRefresh();},100);
    },{once:true});
   }
   return;
  }
  if(state.page==='stocks'&&stockPanel?.isConnected&&stockPanel.contains(focus))return;
  const navX=mainNavigation?.element.scrollLeft||0;
  const prevRail=document.getElementById('index-rail');
  const plots=[];
  if(state.page==='overview')for(const id of ['overview-trend','overview-sector-trend']){
   const root=document.getElementById(id),prior=root?.querySelector?.('svg[tabindex="0"]');
   if(prior?.reading)plots.push({id,reading:prior.reading,asset:root.dataset.asset,focused:focus===prior});
  }
  // A staged refresh can replace the rail before its smooth paging animation finishes.
  const prevX=prevRail?.requestedLeft??prevRail?.scrollLeft??0;
  const navFocus=focus?.matches?.('[data-main-page]')?focus:null;
  const oldNewsTable=document.getElementById('news-sector-scroll');
  const newsScroll=oldNewsTable?.scrollTop;
  const quoteFocus=focus?.matches?.('.index-select, .sw-tile, .overview-leader, [data-overview-focus]')?focus.id:null;
  const view=currentPageView();
  if(relayOnly&&!state.demo&&state.page==='overview')overviewIndexSessions=overviewSessionKey();
  if(state.page!=='overview')agencyRibbon.reset();
  const {d,cov,body,conflict}=pageWithAvailableData(view),current=pages.find(x=>x[0]===state.page)||pages[0];
  const nav=mainNav(state.page);
  const sidebar=h('aside',{class:'sidebar'},h('div',{class:'brand'},h('button',{type:'button',class:'brand-symbol',title:'一叶小舟','aria-label':'观澜 一叶小舟'},icon('logo',23)),h('div',{class:'brand-text'},h('h1',{},'观澜'),h('small',{},'市场研究'))),nav,pageMenuButton(),document.getElementById('shore-art')?.content?.cloneNode(true),h('div',{class:'side-bottom'},h('div',{class:'small-divider'}),relayOnly&&!state.demo?[
    h('div',{class:'side-label'},'最近成功连接'),
    ...sourceBadges(d)
   ]:[h('div',{class:'side-label'},'数据状态'),h('div',{class:'side-status'},h('i',{class:cov.healthy?'status-dot live':'status-dot'}),String(cov.healthy)+' / '+d.sources.length+' 数据源可用')],
   relayOnly?h('a',{href:'./training-progress/',class:'training-progress-link'},'采集进度'):null));
  const clock=overviewQuoteClock(d),sessionText=selectedMarketState(d);
  const previous=state.page!=='overview'||new URLSearchParams(location.search||'').has('index');
  const topbar=h('header',{class:'topbar'},h('div',{class:'breadcrumb'},
   previous?h('a',{href:'/#overview','data-go-back':true,'aria-label':'返回上一页'},'返回'):null,
   h('button',{type:'button',class:'mast-wordmark',title:'一叶小舟'},'观澜'),state.page==='overview'?h('button',{type:'button',id:'overview-jump','aria-haspopup':'dialog',title:'跳至总览栏目'},current[1]):h('strong',{},current[1]),
   state.page==='overview'?h('span',{class:'mast-session'},h('i',{class:'status-dot '+((relayOnly?/交易中|竞价/.test(sessionText):['ok','ready'].includes(d.status))?'live':'')}),sessionText):null),state.page==='overview'&&!state.demo&&!keepSearch?overviewSearch():null,h('div',{class:'top-actions'},clock?h('span',{class:'clock'},clock):null,button('刷新',()=>refresh(),'outline-button','refresh'),relayOnly?h('a',{class:'outline-button',href:'./account/'},'账户'):null));
  const main=h('main',{id:'main',class:'content',tabindex:-1},
    !state.demo&&visiblePublication(dashboardFeed)&&!d.generated_at&&!publications.get('data')?.failures?h('div',{class:'banner'},icon('info',15),h('span',{},state.loading?'正在加载研究数据…':'等待数据更新'),h('span',{class:'spacer'}),button('查看数据状态',()=>go('settings'),'')):null,
    !state.demo&&state.page==='settings'?publicationNotice():null,
    conflict?h('div',{class:'banner conflict'},icon('info',15),'行情来源之间存在差异。'):null,
    body,h('footer',{class:'footnote'},state.page==='overview'?h('span',{},'观澜是公益数据平台，不作任何投资建议。'):null,h('a',{href:'https://beian.miit.gov.cn/',target:'_blank',rel:'noopener noreferrer'},'苏ICP备2026093550号')));
  const shell=h('div',{class:'shell'},sidebar,h('div',{class:'main-wrap'},topbar,main));
  // A delayed fund asset must not discard input typed in the opening view.
  const earlySearch=document.getElementById('opening-readings')?.querySelector('#otc-search');
  const target=earlySearch&&shell.querySelector('#otc-search');
  if(keepSearch){
   const old=marketSearch.closest('.shell');
   $('#app').append(shell);
   topbar.moveBefore(marketSearch,topbar.querySelector('.top-actions'));
   old?.remove();
  }else if(target){
   const opening=earlySearch.closest('.opening-view');
   $('#app').append(shell);
   target.parentElement.moveBefore(earlySearch,target);
   target.remove();
   opening?.remove();
  }else $('#app').replaceChildren(shell);
  trackCalendar(shell);
  if(state.page==='trend'&&pendingTrendReaders&&shell.querySelector('.trend-room .brief-body')){
   for(const el of shell.querySelectorAll('.trend-room details[data-reader-key]')){
    if(pendingTrendReaders.has(el.dataset.readerKey))el.open=true;
   }
   pendingTrendReaders=null;
  }
  if(state.toast)$('#app').append(h('div',{class:'toast',role:'status'},state.toast));
  const landing=document.getElementById('fund-opening');
  if(landing){
   const kind=landing.dataset.kind,host=shell.querySelector('.fund-workbench'),pane=fundView.panes.get(kind);
   landing.finish();
   if(host&&fundView.kind===kind&&pane&&landing.contains(pane)){
    host.moveBefore(pane,null);
    window.GuanlanFunds[kind].hydrate();
   }else window.GuanlanFunds?.[kind]?.deactivate();
   landing.remove();
  }
  const rail=document.getElementById('index-rail');
  if(rail&&rail.scrollWidth>rail.clientWidth){
   rail.scrollLeft=prevX;
   const chosen=rail.querySelector('.selected-index');
   if(chosen&&(!prevRail||chosen.id!==prevRail.querySelector('.selected-index')?.id)){
    const tile=chosen.getBoundingClientRect(),frame=rail.getBoundingClientRect();
    if(tile.left<frame.left||tile.right>frame.right)rail.scrollLeft+=tile.left-frame.left-(frame.width-tile.width)/2;
   }
  }
  observeIndexRail(rail);
  for(const p of plots){
   const root=document.getElementById(p.id);
   if(root&&root.dataset.asset===p.asset)root.querySelector('svg[tabindex="0"]')?.resume?.(p.reading,p.focused);
  }
  if(navX&&nav.scrollWidth>nav.clientWidth)nav.scrollLeft=navX;
  const activeTab=mainNavigation.buttons.get(state.page);
  if(activeTab&&nav.scrollWidth>nav.clientWidth&&
      (mainNavigation.last!==state.page||mainNavigation.width!==nav.clientWidth)){
   const bar=nav.getBoundingClientRect(),chosen=activeTab.getBoundingClientRect();
   if(chosen.left<bar.left||chosen.right>bar.right)
    nav.scrollLeft+=chosen.left-bar.left-(bar.width-chosen.width)/2;
  }
  mainNavigation.last=state.page;
  mainNavigation.width=nav.clientWidth;
  window.GuanlanGlass?.select(nav,state.page);
  observeIndustryPanel();
  syncClocks();
  if(document.documentElement?.classList?.contains('has-research-dock'))window.dispatchEvent(new Event('guanlan:context-change'));
  mountFundsPage();mountDirectory();
  if(state.page==='valuations')window.GuanlanUpdateScreen?.();
  else if(valuationPanel)document.body.style.minHeight='';
  navFocus?.focus({preventScroll:true});
  if(announcementTabVisible())loadVisibleAnnouncementAnalyses();
  const newsTable=document.getElementById('news-sector-scroll');
  if(newsTable&&newsScroll!==undefined)newsTable.scrollTop=newsScroll;
  window.GuanlanListScroll?.reconcile();
  if(quoteFocus)document.getElementById(quoteFocus)?.focus({preventScroll:true});
}
let railObserver;
function syncIndexRail(rail){
 const pager=document.getElementById('index-pages');
 if(!pager)return;
 const [back,range,next]=pager.children;
 const step=rail.children[1]?.offsetLeft-rail.children[0].offsetLeft;
 const count=rail.children.length;
 if(!(step>0)||rail.scrollWidth<=rail.clientWidth+1){
  pager.hidden=true;
  return;
 }
 const visible=Math.max(1,Math.round(rail.clientWidth/step));
 const start=Math.max(0,Math.min(count-visible,Math.round(rail.scrollLeft/step)));
 pager.hidden=false;
 const label=(start+1)+'–'+Math.min(start+visible,count)+' / '+count;
 if(range.textContent!==label)range.textContent=label;
 back.disabled=start===0;
 next.disabled=start+visible>=count;
}
function observeIndexRail(rail){
 railObserver?.disconnect();
 if(!rail?.querySelector?.('.index-select'))return;
 rail.addEventListener('scroll',()=>syncIndexRail(rail),{passive:true});
 for(const event of ['pointerdown','wheel','keydown','focusin','scrollend'])
  rail.addEventListener(event,()=>{
   if(event==='pointerdown'&&rail.requestedLeft!=null)rail.scrollTo({left:rail.scrollLeft,behavior:'instant'});
   rail.requestedLeft=null;
  },{passive:true});
 // Replacing a carousel mid-swipe discards the browser's current touch target.
 for(const event of ['touchstart','touchend','touchcancel'])
  rail.addEventListener(event,e=>{rail.deferUntil=Date.now()+(e.touches.length?4000:160);},{passive:true});
 if(window.ResizeObserver){
  railObserver??=new ResizeObserver(entries=>{
   for(const {target} of entries)if(target.isConnected&&!target.syncFrame)target.syncFrame=requestAnimationFrame(()=>{
    target.syncFrame=0;
    if(target.isConnected)syncIndexRail(target);
   });
  });
  railObserver.observe(rail);
 }
 syncIndexRail(rail);
}
function indexPages(){
 function control(forward){
  return h('button',{type:'button','aria-label':forward?'下一组指数':'上一组指数','aria-controls':'index-rail',onClick:()=>{
   const rail=document.getElementById('index-rail');
   const step=rail.children[1].offsetLeft-rail.children[0].offsetLeft;
   const visible=Math.max(1,Math.round(rail.clientWidth/step));
   const at=Math.round((rail.requestedLeft??rail.scrollLeft)/step)/visible;
   const start=forward?Math.floor(at)+1:Math.ceil(at)-1;
   rail.requestedLeft=Math.max(0,Math.min(start*visible*step,rail.scrollWidth-rail.clientWidth));
   rail.scrollTo({left:rail.requestedLeft,behavior:window.matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
  }},icon('arrow',16));
 }
 return h('div',{id:'index-pages',hidden:true},control(false),h('span',{'aria-live':'polite','aria-atomic':'true'}),control(true));
}
function globalTicks(entry){
 const open=quoteTime(entry.windows[0][0]);
 const duration=t=>(quoteTime(t)-open)/60000;
 const windows=entry.windows.map(pair=>pair.map(duration));
 const samples=entry.points.slice(),last=latestObserved(entry),quote=sessionQuote(entry);
 if(last&&last!==samples.at(-1)){
  if(last[0].slice(0,16)===samples.at(-1)?.[0]?.slice(0,16))samples.pop();
  samples.push(last);
 }
 const ticks=samples.map(([timestamp,price])=>{
  const minute=duration(timestamp);
  return {timestamp,price,provider:quote?.quote_timestamp===timestamp?quote.provider:entry.provider,minute:Math.floor(minute),seconds:minute*60};
 }).filter(t=>windows.some(([a,b])=>t.minute>=a&&t.minute<=b));
 return {open,windows,ticks};
}
function railTrace(item,day){
 if(!day||!window.matchMedia?.('(min-width: 1260px)')?.matches)return null;
 const entry=indexMarket()?.global_intraday?.[item.id];
 const axis=entry?.date===day?globalTicks(entry):null;
 const ticks=isGlobalIndex(item)?axis?.ticks:storedSession(item,day);
 return ticks?.length>2?chart(ticks,{compact:true,today:true,height:30,metric:'intraday',range:null,intradayAxis:axis}):null;
}
function statCard(item,active){
 const global=isGlobalIndex(item),reference=global?globalReference(item):null;
 const q=reference||displayQuote(item),pending=indexQuotePending(item,q);
 const source=reference?`${item.market==='HK'?'港股':'美股'} ${reference.date} ${globalClock(item).format(quoteTime(reference.timestamp))} ${reference.atClose?'收盘参考':'分时'}`:
  global?`${item.market==='HK'?'港股':'美股'} ${q.day||'等待'}收盘`:indexUpdate(q);
 const card=h('button',{class:`stat-card index-select ${pending?'neutral':sign(q.change_pct)} ${active?'selected-index':''}`,
  id:`market-select-${item.id}`,type:'button',title:`查看${item.name}走势 ${source}`,'aria-pressed':String(active),'aria-controls':'overview-trend',
  onClick:()=>{
   indexView.selected[indexView.region]=item.id;
   indexView.fundamentals='index';
   if(!isGlobalIndex(item)){state.marketSelected=item.id;state.metric='intraday';}
   render();
   if(!active)document.getElementById('overview-trend')?.firstChild?.classList?.add('trace-enter');
  }},
  h('span',{class:'stat-top'},item.name),
  pending||state.demo?null:railTrace(item,reference?.date||q.day),
  pending?quoteLoading(true,global?['cloudDaily']:['liveQuotes']):
   h('span',{class:'stat-quote'},h('strong',{class:'stat-value'},num(q.price)),h('span',{class:`change ${sign(q.change_pct)}`},pct(q.change_pct))),
  pending?null:h('span',{class:'stat-source'},h('span',{class:'sr-only'},source),
   h('span',{'aria-hidden':true},global?(reference?.date||q.day||'').slice(5)+' '+(reference&&!reference.atClose?globalClock(item).format(quoteTime(reference.timestamp)).slice(0,5):'收盘'):
    q.is_today&&!q.daily?chinaClock.format(q.time):(q.day||'').slice(5)+(q.daily?' 收盘':q.time?' '+chinaClock.format(q.time).slice(0,5):''))),
  pending||state.demo?null:window.GuanlanValuations?.flowLine('index',item.ts_code||item.index_code||item.code||item.id,global?
    sessionQuote(indexMarket()?.global_intraday?.[item.id]):item.live_quote,
   global?(reference?.date||q.day):q.daily?q.day:null,global&&!reference?item.history?.at(-1):null,true));
 const poll=window.GuanlanArrival?.q;
 if(poll&&!pending&&!global&&q.origin==='live'&&q.is_today&&q.trusted&&state.liveQuotes?.market.includes(item.live_quote)){
  const old=publications.get('liveQuotes')?.previous?.market.find(row=>row.id===item.id);
  const time=quoteTime(old?.quote_timestamp);
  if(time&&q.time>time&&num(old.price)!==num(q.price)&&
     document.getElementById(card.id)?.querySelector('.stat-value')?.textContent===num(old.price)){
   poll(card.querySelector('.stat-value'),q.time);
  }
 }
 return card;
}
// The price chart and its figures share a trading day. A completed daily bar
// supersedes an earlier intraday sample only for the same day and known units.
function indexSessionFacts(item,date,previous,latest){
 if(!latest||!date)return null;
 const daily=(item.history||[]).findLast(row=>row.date===date&&row.complete!==false&&row.is_complete!==false&&finite(row.close));
 const tick=item.live_quote||item;
 const snapshot=tick?.quote_date===date?tick:null;
 const final=daily&&quoteTime(latest.timestamp)>=quoteTime(date,true);
 const row=final?daily:snapshot;
 if(!row)return null;
 const turnoverFactor=final?({CNY_thousand:1000,CNY:1,yuan:1})[row.amount_unit]:1;
 const volumeFactor=({lot:100,share:1})[row.volume_unit];
 const facts=[['昨收',previous],['开盘',row.open],['最高',row.high],['最低',row.low]]
  .filter(([,value])=>finite(value)&&Number(value)>0).map(([label,value])=>[label,num(value)]);
 if(turnoverFactor&&finite(row.amount))facts.push(['成交额',amount(Number(row.amount)*turnoverFactor)+'元']);
 if(volumeFactor&&finite(row.volume))facts.push(['成交量',amount(Number(row.volume)*volumeFactor)+'股']);
 const time=final?'收盘':row.quote_timestamp?chinaClock.format(quoteTime(row.quote_timestamp)):null;
 if(!time||!facts.length)return null;
 return h('div',{class:'index-facts'},h('div',{class:'index-facts-row'},facts.map(([label,value])=>
  h('div',{},h('span',{},label),h('strong',{},value)))),
  !final&&tick.turnover_basis?h('small',{},tick.turnover_basis+' '+tick.turnover_at.replace('T',' ').slice(0,19)):
  !final&&tick.quote_timestamp!==latest.timestamp?h('small',{},'指标采样于 '+time):null);
}
function quoteActivity(item){
 const q=item.live_quote||item;
 if(!q.quote_timestamp||!finite(q.amount)&&!finite(q.volume))return null;
 return h('div',{class:'quote-activity'},finite(q.amount)?h('span',{},'累计成交额 ',amount(q.amount)):null,
  finite(q.volume)?h('span',{},'累计成交量 ',num(q.volume,0),q.volume_unit==='share'?' 股':'（源单位待核实）'):null);
}
function exchangeRows(d){
 const catalog=state.sectorCatalog,feed=state.sectorQuotes;
 const list=catalog?.items||[];
 const entries=new Map(list.map(item=>[item.code,item]));
 const quotes=new Map();
 function remember(quote){
  if(!quote||!sectorCode.test(quote.id)||!finite(quote.price)||Number(quote.price)<=0||quote.timestamp_quality!=='source_reported')return;
  const time=quoteTime(quote.quote_timestamp);
  if(time===null||time>Date.now()+60000||quote.quote_date!==chinaDay(quote.quote_timestamp))return;
  const prior=quotes.get(quote.id);
  if(!prior||time>=quoteTime(prior.quote_timestamp))quotes.set(quote.id,quote);
 }
 const closes=new Map();
 for(const row of feed?.sectors||[]){
  remember(row);
  if(row.daily_quote?.timestamp_quality==='daily_close'&&row.daily_quote.quote_date===row.quote_date)
   closes.set(row.id,row.daily_quote);
 }
 for(const row of d.sectors)remember(row);
 const byId=new Map(d.sectors.map(item=>[item.id,item]));
 // Quotes can arrive before the independently published catalogue. Their verified IDs
 // remain usable while names, aliases and classifications load.
 for(const row of feed?.sectors||[])if(!byId.has(row.id))byId.set(row.id,{id:row.id,name:row.name||row.id});
 for(const item of list)if(!byId.has(item.code))byId.set(item.code,{id:item.code});
 const sectors=[...byId.values()].map(base=>{
  const meta=entries.get(base.id),quote=quotes.get(base.id);
  const label=meta?.name||base.name||quote?.name||base.id;
  const name=meta?.fullname&&!/[\u3400-\u9fff]/u.test(label)?meta.fullname.replace(/指数$/u,''):label;
  return {...base,id:base.id,name,fullname:meta?.fullname,intro:meta?.intro,kind:meta?.kind,taxonomy:'SSE',directoryEntry:true,live_quote:quote||base.live_quote,daily_quote:closes.get(base.id)||base.daily_quote,
   searchText:[base.id,meta?.name,meta?.fullname,meta?.quote_name,base.name,quote?.name,...(meta?.keywords||[])].map(searchKey).join('|')};
 });
 return sectors;
}
function thsRadarQuote(sector,today){
 const {reference,ranking}=sector;
 const sampled=boardSample(sector.id,today);
 const hotPrice=finite(ranking?.price)&&Number(ranking.price)>0?ranking.price:null;
 const hotDay=ranking&&(hotPrice!==null||finite(ranking.change_pct))?state.sectorHot.trade_date:null;
 if(reference&&reference.quote_date>=(sampled?today:hotDay||''))
  return {day:reference.quote_date,price:reference.price,value:reference.change_pct,label:reference.quote_date+' 收盘'};
 if(sampled)return {day:today,price:null,value:sampled.change_pct,label:'成分股等权 '+chinaClock.format(quoteTime(sampled.quote_at))};
 if(hotDay)return {day:hotDay,price:hotPrice,value:ranking.change_pct,label:'热榜 '+snapshotTime(state.sectorHot)};
 return {day:null,price:null,value:null,label:'待更新'};
}

function sectorSignal(sector,q){
 if(!isCanonicalSector(sector)||state.demo)return null;
 return window.GuanlanIndustries?.movement?.(sector.id,q,sector.intraday_estimate,state.relayIntraday);
}
function signalBadge(signal){
 if(!signal)return null;
 const title=signal.detail+'。'+window.GuanlanIndustries.moveRule;
 return h('span',{class:'sector-signal '+(signal.up?'rise':'fall'),title,'aria-label':'异动 '+title},'异动');
}
function sectorComparison(sectors,read=sectorQuote){
 const rows=sectors.map(sector=>({sector,q:read(sector)}));
 rows.sort((a,b)=>String(b.q.day||'').localeCompare(String(a.q.day||''))||
  Number(finite(b.q.value))-Number(finite(a.q.value))||Number(b.q.value||0)-Number(a.q.value||0));
 const day=rows.find(({q})=>q.day&&(finite(q.price)||finite(q.value)))?.q.day;
 const ranked=rows.filter(({q})=>day&&q.day===day&&finite(q.value));
 return {day,rows,ranked,label:day?`${day} 涨跌幅覆盖 ${ranked.length} / ${rows.length}`:'等待带日期的行业行情'};
}
function chooseOverviewIndustry(id){
 state.selected=id;
 if(state.page!=='overview'){go('sectors');return;}
 state.overviewSelected=id;
 renderOverviewIndustries();
 if(visibleDirectory()&&sectorCode.test(id))requestSectorSeries(id);
}
function assetResearchLink(type, item, label) {
  let code = item.ts_code || item.index_code || item.code || item.id || '';
  const oldIndex = type === 'index' && /^(sh|sz)(\d{6})$/i.exec(code);
  if (oldIndex) code = oldIndex[2] + '.' + oldIndex[1].toUpperCase();
  const supported = type === 'index' ? /^\d{6}\.(SH|SZ)$/ : /^(?:\d{6}\.(?:SH|SZ|BJ|NQ)|\d{5,6}\.HK)$/;
  if (state.demo || !supported.test(code)) return type === 'stock' ? label : null;
  const link=h('a', {class:'directory-details', href:'./asset/?type='+type+'&code='+encodeURIComponent(code),
    'aria-label':'查看'+(item.name || code)+'的研究指标'}, label);
  const star=type==='stock'&&window.GuanlanFavorites?.button('stock',code,item.name,{compact:true});
  return star?h('span',{class:'asset-link-star'},link,star):link;
}
function sectorDetailsLink(item,context='preview'){
 return h('a',{class:'directory-details',id:'sector-link-'+context+'-'+item.id,'data-overview-focus':true,href:'./sector/?code='+encodeURIComponent(item.id),
  'aria-label':item.name+'成分与研究详情',title:'成分与研究'},context==='card'?'↗':'成分与研究 ↗');
}
function boardSample(code,today) {
 const packet=state.boardLiveSummary;
 if(!packet || packet.trade_date!==today)return null;
 const row=packet.items?.[code], at=quoteTime(row?.quote_at);
 if(!row||at===null||at>Date.now()||chinaDay(at)!==today||!finite(row.change_pct)||
    !Number.isInteger(row.total_count)||!Number.isInteger(row.quoted_count)||row.total_count<=0||
    row.quoted_count<Math.ceil(row.total_count*.8)||row.quoted_count>row.total_count)return null;
 return row;
}
function thsSnapshotRows(item){
 const ranking=item.ranking,reference=item.reference;
 const entries=[];
 const sampled=boardSample(item.id,chinaDay(new Date()));
 if(sampled)entries.push(['成分股等权涨跌',pct(sampled.change_pct)],['采样覆盖',sampled.quoted_count+'/'+sampled.total_count+' 只'],
  ['报价时点',chinaClock.format(quoteTime(sampled.quote_at))]);
 if(ranking){
  entries.push(['热榜涨跌',pct(ranking.change_pct)],['热榜点位',finite(ranking.price)&&ranking.price>0?num(ranking.price)+' 点':'待更新']);
  if(finite(ranking.hot))entries.push(['热度',num(ranking.hot,0)]);
 }
 if(reference)entries.push([reference.quote_date+' 收盘',num(reference.price)+' 点'],['收盘涨跌',pct(reference.change_pct)]);
 return entries;
}
function snapshotTime(hot){
 if(!hot)return '';
 const stamp=String(hot.rank_time||'');
 const clock=/^\d{2}:\d{2}(?::\d{2})?$/.test(stamp)?stamp:quoteTime(stamp)!==null?chinaClock.format(quoteTime(stamp)):'';
 return [hot.trade_date,clock].filter(Boolean).join(' ');
}
function longChart(item,kind='index',metric='close',compare=false){
 if(!relayOnly||state.demo||!window.GuanlanCycles||!item)return null;
 const code=kind==='sector'?item.id:overviewIndexCode(item);
 const period=state.page==='trend'?trendView.window:0;
 if(!code)return null;
 return window.GuanlanCycles.button(()=>({
  kind,code,name:item.name,compare,metric:period?'momentum'+period+'_pct':metric,
  requestedLabel:period?period+' 日动量':metric==='market_cap'?'总市值':'收盘走势',
  metrics:[{key:'close',label:'收盘点位',unit:'点',points:(kind==='stock'?[]:item.history||[])
   .filter(r=>r.complete!==false&&r.close>0).map(r=>({date:r.date,value:r.close,pct:r.pct_chg}))}]
 }),compare?'双图比较':'长周期',compare);
}
function thsSectorPanel(item){
 const entries=thsSnapshotRows(item);
 return panel(item.name+' 行情快照',boardSample(item.id,chinaDay(new Date()))?'当日成分股采样':item.ranking?'同花顺概念热榜 '+snapshotTime(state.sectorHot):'同花顺 收盘参考',
  h('div',{class:'directory-snapshot'},entries.length?h('dl',{},entries.map(([label,value])=>[h('dt',{},label),h('dd',{},value)])):
   h('p',{},'该板块的最新行情尚未发布。')),h('div',{class:'panel-tools'},longChart(item,'sector'),sectorDetailsLink(item)));
}
function trendPanel(d,item=selectedMarket(d),view=state){
 const mainQuote=displayQuote(item),today=relayOnly&&!state.demo;
 const shown=isCanonicalSector(item)?sectorQuote(item):null;
 const day=chinaDay(new Date());
 const weekday=new Date(day+'T00:00:00Z').getUTCDay();
 const closed=state.liveQuotes?.trade_date===day&&state.liveQuotes.collector?.session==='closed';
 const liveSession=today&&state.liveQuotes?.trade_date===day&&!closed;
 const marketIndex=today&&view===state&&d.market.some(row=>row.id===item.id);
 const chartable=marketIndex||(today&&(item.taxonomy==='SSE'||isCanonicalSector(item)||item.directoryEntry));
 const expected=chartable&&expectedIndexSession('CN');
 const closedIndex=chartable&&(weekday===0||weekday===6||mainlandClosed(day));
 let ticks=closedIndex?[]:today?todayRelayTicks(item,day):intradayFor(d,item);
 let plotDay=day;
 if(chartable&&!expected&&!ticks.length){
  const recovery=recoveredIndexMinutes(),archive=recovery?.previous_session,minutes=indexIntradayFeed(item);
  const sector=item.directoryEntry&&state.sectorSeries?.id===item.id?state.sectorSeries:null;
  const earlierDays=[...new Set([minutes?.trade_date,recovery?.trade_date,archive?.trade_date,sector?.trade_date,sector?.previous_session?.trade_date])]
   .filter(date=>dateKey(date)&&date<day).sort().reverse();
  for(const date of earlierDays){
   ticks=storedSession(item,date);
   if(ticks.length){plotDay=date;break;}
  }
 }
 const historical=plotDay!==day||closedIndex;
 const requested=view.metric==='intraday'||item.taxonomy==='SSE',fallback=requested&&!ticks.length&&!today;
 const metric=requested&&!fallback?'intraday':fallback?'index':view.metric;
 const intraday=metric==='intraday',hist=intraday?ticks:metric==='cap'?item.market_cap_history:item.history;
 const loadingHistory=(marketIndex||shown&&view===state.overviewIndustryView&&state.overviewData?.sw_revision)
  &&!intraday&&!state.cloudDaily&&observeBoards();
 const waiting=chartable&&intraday&&!ticks.length&&(marketIndex&&expected||(!indexIntradayFeed(item)&&!recoveredIndexMinutes()));
 const referencePrice=intraday?chartPreviousClose(item,today?plotDay:chinaDay(ticks.at(-1)?.timestamp),mainlandSessions(d,item)):null;
 // Match the industry's headline to its tile without splicing a closing print into a weighted curve.
 const estimate=intraday&&shown?.estimate&&shown.day===plotDay?item.intraday_estimate:null;
 const swClose=today&&intraday&&shown&&!estimate&&mainQuote.daily&&mainQuote.day===plotDay;
 const weighted=intraday&&ticks.some(t=>t.timestamp_quality==='constituent_estimate');
 const sample=estimate&&finite(estimate.price)?{...estimate,time:quoteTime(estimate.quote_timestamp)}:ticks.at(-1);
 const headline=intraday&&!swClose?sample:mainQuote;
 const plotChange=headline?.change_pct??(intraday&&!swClose?changeFromClose(sample?.price,referencePrice):null);
 return panel(`${item.name||'市场'} 走势`,intraday?(historical?(ticks.length?`最近交易日分时 ${plotDay}`:'最近交易日分时'):
  today?`今日分时 ${day}${estimate?' 权重股估算':''}`:'今日走势 实际采样点'):metric==='cap'?`总市值 ${item.market_cap_date||'待更新'}`:`日线截至 ${item.history?.at(-1)?.date||'待更新'}`,
  h('div',{},fallback?h('p',{class:'chart-data-note'},isCanonicalSector(item)?minuteFallbackNote(d):'暂无分时采样，先显示已有日线。'):null,
   h('div',{class:'chart-body'},loadingHistory?quoteLoading(false,['cloudDaily'],'正在读取历史数据'):waiting?quoteLoading(false,['relayIntraday','minuteRecovery'],
    expected?'等候今日分时数据':'等候分时数据'):chart(hist,{height:marketIndex?226:today?170:205,metric,range:intraday?null:view.range,today:today&&intraday,
    previousClose:referencePrice,
    live:intraday&&liveSession&&!historical&&liveChartSample(ticks.at(-1),quoteTime(day+'T09:30:00+08:00'),[[0,120],[210,330]]),
    emptyLabel:historical&&intraday?'最近交易日暂无分时数据':null,sessions:!intraday?mainlandSessions(d,item):[],caption:h('div',{class:'chart-meta'},h('strong',{},metric==='cap'?amount(item.market_cap):num(headline?.price)),
     metric!=='cap'&&finite(plotChange)?h('span',{class:'chart-change '+sign(plotChange)},pct(plotChange)):null,
     h('span',{},swClose?'申万收盘':today&&intraday&&sample?chinaClock.format(sample.time):item.name||'上证指数'))})),
   marketIndex&&metric!=='cap'?h('index-orders',{'data-day':intraday?plotDay:''}):null,
   marketIndex&&intraday?indexSessionFacts(item,plotDay,referencePrice,ticks.at(-1)):
    today&&intraday&&!waiting&&(!historical||item.live_quote?.quote_date===plotDay)?quoteActivity(item):null,
   estimate?h('p',{class:'chart-data-note'},`${estimate.basis_date} 市值加权 样本 ${estimate.sample_count}/${estimate.sample_size} 只 权重覆盖 ${accuracy(estimate.weight_coverage)}`):null,
   metric==='cap'&&today&&!loadingHistory&&!hist?.length?h('p',{class:'chart-data-note'},'该指数暂无可核验的总市值历史。'):null,
   !today&&!intraday&&metric!=='cap'?quoteCaption(mainQuote):null,intraday&&!today?tickNote(ticks):null,
   !today||!intraday||ticks.length?h('div',{class:'chart-footer'},h('span',{class:'legend'},h('i',{}),weighted?'分时 权重股估算':item.name||'上证指数'),h('span',{},intraday?'悬停查看分时数据状态':'悬停查看当日数据状态')):null),
  item.taxonomy==='SSE'?(relayOnly&&!state.demo?h('div',{class:'panel-tools'},longChart(item,'sector'),sectorDetailsLink(item)):null):h('div',{class:'panel-tools'},isCanonicalSector(item)&&relayOnly&&!state.demo?sectorDetailsLink(item):assetResearchLink('index',item,'指数研究 ↗'),marketIndex&&intraday&&ticks.length&&!state.demo?askIndexMinute(item,plotDay):null,segmented([['intraday',historical?'分时走势':'今日走势'],['index','日线'],['cap','市值']],view.metric,v=>{view.metric=v;
   if(view===state.overviewIndustryView){renderOverviewIndustries();loadVisibleDirectoryFeeds();}else render();}),longChart(item,marketIndex?'index':'sector',metric==='cap'?'market_cap':'close'),!intraday?segmented([[21,'1M'],[63,'3M'],[252,'1Y']],view.range,v=>{view.range=v;view===state.overviewIndustryView?renderOverviewIndustries():render();}):null),today?'chart-panel current-trend':'chart-panel');
}
function askIndexMinute(item,day){
 return h('button',{type:'button',class:'index-ask',title:'向研究助手询问分时行情',
  onClick:()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:item.name+' '+day+' 分时概况'}}))},'问分时 ↗');
}
function globalSessionHours(item){
 const entry=indexMarket()?.global_intraday?.[item.id];
 const expected=relayOnly&&expectedIndexSession(item.market);
 if(!entry?.windows?.length||(expected&&entry.date!==expected))return null;
 const clock=globalClock(item);
 return h('div',{class:'region-hours'},item.market==='HK'?'香港时间':'纽约时间',
  entry.windows.map(pair=>h('span',{},pair.map(v=>clock.format(quoteTime(v)).slice(0,5)).join('–'))));
}
function globalSessionFacts(entry,ticks,close){
 const points=ticks.filter(t=>finite(t.price)&&Number(t.price)>0).map(t=>Number(t.price));
 if(!points.length)return null;
 const q=sessionQuote(entry),prev=Number(entry.previous_close??q?.previous_close);
 const change=prev>0?points.at(-1)-prev:null;
 const whole=q?.high>=q?.price&&q?.low<=q.price&&q.low>0;
 const high=whole?q.high:Math.max(...points),low=whole?q.low:Math.min(...points);
 const rows=[['前收',prev>0?num(prev):'—'],['涨跌点数',change>0?'+'+num(change):num(change),sign(change)]];
 if(q?.open>0)rows.push(['开盘',num(q.open)]);
 rows.push([whole?'最高':'分时高点',num(high)],[whole?'最低':'分时低点',num(low)],
  [whole?'振幅':'分时振幅',prev>0&&(whole||points.length>1)?num(100*(high-low)/prev)+'%':'—']);
 const total=q?.amount||(close?.date===entry.date&&close.complete&&close.index_amount);
 if(total>0)rows.push(['成分成交额',amount(total)+'港元']);
 if(q?.exchange_amount>0)rows.push(['港股市场成交额',amount(q.exchange_amount)+'港元']);
 if(!whole)rows.push(['有效采样',num(points.length,0)+' 次']);
 return h('div',{class:'index-facts','aria-label':whole?'当日指数行情':'按已采集的分时点统计'},h('div',{class:'index-facts-row'},
  rows.map(([label,value,tone])=>h('div',{},h('span',{},label),h('strong',{class:tone},value)))),
  q&&q.quote_timestamp!==ticks.at(-1).timestamp?h('small',{},'行情时点 '+q.quote_timestamp.slice(11,19)):null);
}
function globalIndexTrend(item,items){
 const q=displayQuote(item);
 const zone=item.market==='HK'?'香港时间':'纽约时间';
 const mode=globalIndexMode(item),entry=indexMarket()?.global_intraday?.[item.id];
 // Both segmented controls need to be siblings for the small-screen grid.
 const tools=(ask,range)=>h('div',{class:'panel-tools'},ask,segmented([['intraday','分时走势'],['daily','日线']],mode,value=>{indexView.modes[item.id]=value;render();}),longChart(item),range);
 if(mode==='intraday'){
  const expected=relayOnly&&expectedIndexSession(item.market);
  if((expected&&entry?.date!==expected)||!indexMarket())return panel(item.name+' 走势',
   expected?`当日分时 ${expected} ${zone}`:zone,
   h('div',{class:'chart-body'},quoteLoading(false,['cloudDaily'],expected?'等候今日分时数据':'等候分时数据')),
   tools(),'chart-panel current-trend');
  if(!entry)return panel(item.name+' 走势',zone,h('div',{class:'chart-body'},empty('暂无分时数据','可切换到日线查看收盘走势。')),tools());
  const {open,windows,ticks}=globalTicks(entry),now=Date.now();
  const close=windows.at(-1)[1];
  const active=open<=now&&now<=open+close*60000;
  const clock=globalClock(item);
  if(!ticks.length)return panel(item.name+' 走势',zone,empty('暂无分时数据','可切换到日线查看收盘走势。'),tools());
  const latest=ticks.at(-1);
  const marks=[...new Set(windows.flatMap(([start,end])=>[start,...(end-start>=120?[start+Math.floor((end-start)/120)*60]:[]),end]))]
   .map(minute=>[minute,clock.format(open+minute*60000).slice(0,5)]);
  const axis={open,windows,marks,clock,availableThrough:active?Math.min(now,quoteTime(latest.timestamp)+60000):now};
  const label=active?'当日分时':q.day>entry.date?'最近可用分时':'最近交易日分时';
  return panel(item.name+' 走势',`${label} ${entry.date} ${zone}`,
   h('div',{class:'chart-body'},chart(ticks,{height:226,metric:'intraday',range:null,today:true,intradayAxis:axis,previousClose:entry.previous_close??sessionQuote(entry)?.previous_close,
    live:liveChartSample(latest,open,windows,now),
    caption:h('div',{class:'chart-meta'},h('strong',{},num(latest.price)),
     h('span',{class:sign(changeFromClose(latest.price,entry.previous_close??sessionQuote(entry)?.previous_close))},pct(changeFromClose(latest.price,entry.previous_close??sessionQuote(entry)?.previous_close))),
     h('span',{},clock.format(quoteTime(latest.timestamp))+' '+providerName(latest.provider)))}),globalSessionFacts(entry,ticks,item.history?.at(-1))),
   tools(askIndexMinute(item,entry.date)),'chart-panel current-trend');
 }
 if(indexMarket()?.tile_history)return panel(item.name+' 走势',zone,
   h('div',{class:'chart-body'},quoteLoading(false,['cloudDaily'],'正在读取日线')),tools(),'chart-panel current-trend');
 const sessions=items.filter(row=>row.market===item.market).flatMap(row=>row.history.map(bar=>bar.date));
 const reference=globalReference(item);
 const close=reference?.atClose?reference:null;
 const pendingDaily=reference&&Date.now()>quoteTime(entry.windows.at(-1)[1]);
 const history=close?[...item.history,{date:close.date,close:close.price,change_pct:close.change_pct,provider:close.provider}]:item.history;
 const caption=close?`${close.date} 分时收盘参考 ${providerName(close.provider)}`:
  q.day?[`${q.day} 收盘`,zone,pendingDaily?`${reference.date} 日线待更新`:null].filter(Boolean).join(' '):`日线 ${zone}`;
 const current=close||q;
 return panel(item.name+' 走势',caption,
  h('div',{class:'chart-body'},chart(history,{height:170,range:indexView.range,sessions,
   caption:h('div',{class:'chart-meta'},h('strong',{},num(current.price)),
    h('span',{class:sign(current.change_pct)},pct(current.change_pct)))})),
  tools(null,segmented([[21,'1M'],[63,'3M'],[252,'1Y']],indexView.range,range=>{indexView.range=range;render();})),
  'chart-panel current-trend');
}
function globalIndexMode(item){return indexView.modes[item.id]||'intraday';}
function visibleDirectory(){return relayOnly&&!state.demo&&state.page==='overview'&&state.taxonomy==='sse';}
function searchKey(value){return String(value||'').normalize('NFKC').toLowerCase().replace(/\s+/gu,'');}
const thsTechFocus=[
 '886069.TI','886033.TI','881121.TI','884229.TI','885728.TI','886108.TI',
 '886050.TI','885957.TI','885362.TI','885887.TI','886044.TI','886042.TI','886009.TI'
];
const thsTechEligible=new Set([...thsTechFocus,
 '885959.TI','885517.TI','885864.TI','886054.TI','886058.TI','885980.TI','886099.TI'
]);
const thsTechAliases={'886069.TI':['具身智能','聚生智能'],'885728.TI':['AI']};
function thsTechnology(sectors){
 const byId=new Map(sectors.filter(sector=>sector.taxonomy==='THS').map(sector=>[sector.id,sector]));
 const ranked=[...byId.values()].filter(sector=>thsTechEligible.has(sector.id)&&sector.ranking)
  .sort((a,b)=>a.ranking.rank-b.ranking.rank);
 const rankedIds=new Set(ranked.map(sector=>sector.id));
 return [...ranked,...thsTechFocus.filter(code=>byId.has(code)&&!rankedIds.has(code)).map(code=>byId.get(code))];
}
function thsTechnologyNote(sectors){
 const count=sectors.filter(sector=>sector.ranking).length;
 const hot=state.sectorHot;
 const stamp=count?snapshotTime(hot):'';
 const label=hot?.trade_date===chinaDay(new Date())?'今日热榜':'最近热榜';
 return `同花顺 ${sectors.length} 个科技板块`+(count?` ${label} ${stamp} ${count} 个入榜板块优先`:' 重点关注');
}
function thsDirectory(today){
 const rankings=state.sectorHot,reference=state.sectorReference;
 const metadata=new Map((state.thsCatalog?.items||[]).map(item=>[item.code,item]));
 const ranked=new Map((rankings?.trade_date<=today?rankings.items:[]).map(row=>[row.code,row]));
 return [...new Set([...metadata.keys(),...ranked.keys(),...Object.keys(reference?.quotes||{}).filter(code=>thsCode.test(code))])].map(code=>{
  const meta=metadata.get(code),ranking=ranked.get(code),daily=reference?.quotes?.[code];
  const name=meta?.name||ranking?.name||daily?.name||code;
  return {id:code,name,kind:({I:'industry',N:'concept',TH:'theme'})[meta?.kind]||(ranking?'concept':undefined),
   intro:meta?.intro,taxonomy:'THS',directoryEntry:true,ranking,
   reference:daily&&dateKey(daily.quote_date)&&daily.quote_date<=today&&finite(daily.price)&&Number(daily.price)>0?daily:null,
   searchText:[code,name,ranking?.name,...(meta?.keywords||[]),...(thsTechAliases[code]||[])].map(searchKey).join('|')};
 });
}
let panelLoading=false,panelFailed=false;
function loadPanels(){
 if(panelLoading||panelFailed||window.GuanlanPanels||!window.navigator)return;
 panelLoading=true;panelFailed=false;
 fundAsset('/industry.css?v=34cae352d70ef96f',true).catch(()=>{});
 fundAsset('/overview-panels.js?v=afd6a126b3ed2cb6').catch(()=>{panelFailed=true;}).finally(()=>{
  panelLoading=false;
  if(state.page==='overview')renderPublicationChange('panels');
 });
}
function renderOverviewIndustries(){window.GuanlanPanels?.renderIndustries();}
function overviewIndustryBoard(d){
 if(window.GuanlanPanels)return window.GuanlanPanels.industries(d);
 return h('section',{class:'panel section-loading',role:'status'},panelFailed?['行业涨跌暂时无法打开',
  button('重新加载',()=>{panelFailed=false;loadPanels();renderPublicationChange('panels');})]:['正在读取行业涨跌',h('div',{class:'opening-track'})]);
}
const weekendTopics=[['market','本周行情'],['week_news','本周资讯和公告'],['weekend_news','周末资讯和公告'],['outlook','下周展望']];
function marketBriefReferences(items,label,key,announcement=false){
 if(!items?.length)return null;
 return h('details',{'data-reader-key':key},h('summary',{},label),h('ul',{class:'brief-references'},items.map(item=>
  h('li',{},item.url?link(item.title,item.url):item.title,
   h('small',{},[item.source,announcement?announcementDateText(item.disclosed_on,item.published_at):dateText(item.published_at)].filter(Boolean).join(' '))))));
}
// Overview and news panels can render again while the same article is open.
// Reuse the in-flight transfer, then keep only the last few texts in memory.
const articleTextCache=new Map(),articleTextPending=new Map();
let articleCharacters=0;
function articleKey(n){return [n.id,n.article_text_url,n.full_text_fetched_at,n.article_text_characters].join('\n');}
function storeArticleText(key,body){
 if(body.length>500000)return;
 articleCharacters+=body.length-(articleTextCache.get(key)?.length||0);
 articleTextCache.set(key,body);
 while(articleTextCache.size>24||articleCharacters>500000){
  const first=articleTextCache.keys().next().value;
  articleCharacters-=articleTextCache.get(first).length;
  articleTextCache.delete(first);
 }
}
function articleBody(n){
 const key=articleKey(n);
 if(articleTextCache.has(key))return Promise.resolve(articleTextCache.get(key));
 if(articleTextPending.has(key))return articleTextPending.get(key);
 const pending=(async()=>{
  if(!/^\.\/data\/(?:cloud-)?articles\/[a-f0-9]{64}\.json$/.test(n.article_text_url))throw Error('invalid');
  const response=await fetchPublished(n.article_text_url,{priority:'high'},45000);
  if(!response.ok)throw responseError(response);
  const body=await response.json();
  if(body.status!=='complete'||body.id!==n.id||typeof body.full_text!=='string'||!body.full_text.trim())throw Error('invalid');
  storeArticleText(key,body.full_text);
  return body.full_text;
 })().finally(()=>articleTextPending.delete(key));
 articleTextPending.set(key,pending);
 return pending;
}
function newsTextCard(n,headline=null,readerKey='text-'+n.id){
 if(!n.article_text_url)return h('details',{class:'news-text-card','data-reader-key':readerKey},h('summary',{},'查看资讯文本',h('span',{},'来源摘要 全文待采集')),h('div',{class:'news-article-body','data-list-scroll':'news-'+readerKey},n.summary||'尚未取得可展示的正文；可通过原文链接阅读。'),h('p',{class:'inline-note'},n.full_text_status==='unavailable'?'来源访问受限或正文提取失败，已暂缓重试。':'正在限速补充全文。'));
 const content=h('div',{class:'news-article-body','data-list-scroll':'news-'+readerKey},articleTextCache.get(articleKey(n))||'展开后加载完整正文。');
 let loading=false;
 const box=h('details',{class:headline?'weekly-headline':'news-text-card','data-reader-key':readerKey,onToggle:async()=>{
  if(!box.open||loading)return;
  loading=true;
  if(!articleTextCache.has(articleKey(n)))content.textContent='正在加载正文…';
  try{
   content.textContent=await articleBody(n);
  }catch{content.textContent=(n.summary?n.summary+'\n\n':'')+'正文加载未完成，收起后可重新打开。';}finally{loading=false;}
 }},headline?h('summary',{},headline,icon('arrow',12)):h('summary',{},'查看完整正文',h('span',{},`${n.article_text_characters||0} 字符`)),content,headline?(n.url?link('查看来源',n.url):null):h('p',{class:'inline-note'},n.full_text_method==='provider_news_text'?'接口提供的原始资讯文本 ':'公开原文提取 ',dateText(n.full_text_fetched_at),safeURL(n.url)?[' ',link('查看来源',n.url)]:null));
 return box;
}

function weekendActivity(packet){
 const r=packet.activity;
 if(!record(r)||quoteTime(r.after)==null||quoteTime(r.updated_at)==null||
    quoteTime(r.after)>quoteTime(r.updated_at)||quoteTime(r.updated_at)>Date.now()+60000||
    chinaDay(r.after)<packet.week_start||chinaDay(r.updated_at)>packet.next_trade_day)return null;
 const news=Array.isArray(r.news)&&Number.isSafeInteger(r.news_count)&&r.news_count>=r.news.length&&r.news.length<=3&&
   quoteTime(r.latest_at)>quoteTime(r.after)&&quoteTime(r.latest_at)<=quoteTime(r.updated_at)&&
   r.news.every(n=>record(n)&&typeof n.title==='string'&&typeof n.id==='string'&&typeof n.source==='string'&&
    quoteTime(n.published_at)>quoteTime(r.after)&&quoteTime(n.published_at)<=quoteTime(r.latest_at))?r.news:[];
 const count=Number.isSafeInteger(r.announcement_count)&&r.announcement_count>=0&&dateKey(r.disclosed_through)&&
   r.disclosed_through>packet.week_end&&r.disclosed_through<=chinaDay(r.updated_at)?r.announcement_count:null;
 return news.length||count!==null?{...r,news,announcement_count:count}:null;
}
function weekendHeadlines(activity){
 if(!activity?.news.length)return null;
 return h('section',{class:'weekly-latest','aria-label':'简报后的快讯'},
  h('div',{class:'weekly-latest-head'},h('strong',{},'新增快讯 '+activity.news_count+' 条'+(activity.news_count>activity.news.length?' 选读 '+activity.news.length+' 条':'')),
   h('a',{href:'#news'},'查看快讯 ↗')),
  h('ul',{},activity.news.map(n=>{
   const title=h('span',{},n.title);
   const hasText=/^\.\/data\/cloud-articles\/[a-f0-9]{64}\.json$/.test(n.article_text_url||'');
   const item=hasText?newsTextCard(n,title):n.url?link(n.title,n.url):title;
   return h('li',{},h('small',{},h('time',{datetime:n.published_at},dateText(n.published_at)),n.source),item);
  })));
}
function weekendCommentary(packet,infoOnly=false){
 const topics=infoOnly?weekendTopics.slice(1,3):weekendTopics;
 const activity=weekendActivity(packet);
 const stamp=packet.week_start.slice(5)+' 起 摘要 '+dateText(packet.generated_at)+
  (activity?.news.length?' 快讯至 '+dateText(activity.latest_at):'');
 const body=h('div',{class:`brief-body brief-topics weekend-topics${infoOnly?' market-info-topics':''}`},weekendHeadlines(activity),topics.map(([key,label])=>{
  const row=packet.sections[key];
  const announcements=row.announcements,update=key==='weekend_news'?activity:null;
  const newsMissing=update?.news.length&&row.text==='暂无周末资讯。';
  const count=update?.announcement_count;
  const noticesMissing=count>0&&['暂无公告。','公告仍在补采。'].includes(announcements?.text);
  const written=packet.section_times?.[key];
  return h('article',{},h('h4',{},label,written&&written!==packet.generated_at&&quoteTime(written)!==null?
   h('small',{class:'brief-source-kind'},' '+dateText(written)):null),announcements&&!newsMissing?h('span',{class:'brief-source-kind'},'资讯'):null,
   newsMissing?null:h('p',{},row.text),marketBriefReferences(row.news,'快讯原文','weekend-sources-'+key),
   announcements?h('div',{class:newsMissing?'':'brief-disclosures'},h('span',{class:'brief-source-kind'},'公告'),
    noticesMissing?null:h('p',{},announcements.text),
    count!=null?h('a',{class:'weekly-notice',href:'#news-announcements'},
      '截至 '+update.disclosed_through.slice(5)+'，周末披露 '+num(count,0)+' 份公告 ↗'):null,
    count==null&&announcements.missing_dates.length&&announcements.count?h('small',{class:'panel-subtitle'},'部分披露日期仍在补采'):null,
    marketBriefReferences(announcements.items,'公告原文','weekend-announcements-'+key,true)):null,
   key==='outlook'?h('small',{class:'panel-subtitle'},'仅作信息参考。'):null);
 }));
 if(infoOnly)return panel('市场信息摘要',stamp,body);
 const close=state.marketReading?.close_facts;
 return h('details',{class:'panel weekly-brief','data-reader-key':'weekly-market-brief'},
  h('summary',{class:'panel-head'},
   h('span',{},h('strong',{class:'panel-title'},'周度简报'),h('span',{class:'panel-subtitle'},stamp)),
   activity?.news.length?h('span',{class:'weekly-counter'},'新增 '+activity.news_count+' 条快讯'):null,
   icon('arrow',15)),body,packet.market_through?marketEvidence(packet):null,
   close?.date&&close.date===packet.market_through&&close.text?marketEvidence(close):null);
}
function marketSignalDetails(rows){
 if(!rows?.length)return null;
 return h('details',{class:'market-signal-details','data-reader-key':'market-signals'},
  h('summary',{},'查看全部读数与出处'),
  h('ul',{class:'market-signal-list'},rows.map(row=>{
   const source=row.href==='/#overview'?row.source:row.href.startsWith('/#')?h('a',{href:row.href},row.source):link(row.source,row.href);
   return h('li',{},h('strong',{},row.title),h('span',{},row.text),
    h('small',{},row.date?h('time',{datetime:row.date},row.date):null,source));
  })),
  h('p',{class:'panel-subtitle'},'观察框架参考李大霄《李大霄投资战略》第三版，第35–44、122、125、149、159、181–182页。'));
}
const evidenceViews=new WeakMap();
function marketEvidence(item){
 const week=item.week_start,packet=week?item:state.marketReading,cached=evidenceViews.get(item);
 if(cached&&cached.packet===packet)return cached.box;
 const body=h('div',{});
 const box=h('details',{class:'market-signal-details','data-reader-key':'market-proof-'+(week?'week-'+week:item.date||'brief-'+(item.as_of||item.trade_date)),
  onToggle:async()=>{
   if(!box.open||body.childElementCount)return;
   body.textContent='正在核对日期…';
   try{
    await fundAsset('/market-evidence.js?v=428e1def0b6311f9');
    if(box.isConnected)await window.GuanlanEvidence(body,item,packet,h,s,link,()=>state.marketFundamentals,()=>state.chinaBondYields,fetchPublished,economicSourceButton);
   }catch{body.textContent='暂时无法读取，重新展开可重试。';}
  }},h('summary',{},week?'查看周度依据':item.date?'查看收盘依据 '+item.date:'查看简评依据'),body);
 evidenceViews.set(item,{packet,box});
 return box;
}
function marketCommentary(){
 if(!relayOnly||state.demo)return null;
 const day=chinaDay(new Date()),market=state.marketReading?.trade_date===day?state.marketReading:null;
 const weekly=state.weekendBrief,lastTrade=state.marketReading?.last_trade_reading;
 const freshTrade=market?.status==='ready'&&(market.last_slot||market.last_trade_reading===day);
 if(weekly&&(!lastTrade||lastTrade<=weekly.market_through)&&!freshTrade)return weekendCommentary(weekly);
 const reading=market?.status==='ready'?market:market?.recent_close;
 const close=market?.close_facts;
 if(!reading&&!close)return null;
 const observed=quoteTime(reading?.as_of),settled=quoteTime(close?.date,true);
 const official=close?.text&&settled&&settled<=Date.now()&&reading?.trade_date===close.date&&
  ((observed&&observed<settled)||(close.sector_count&&/申万.{0,5}估算/.test(reading.summary)));
 const stamp=official||!reading?`${close.date} 收盘`:observed?`行情截至 ${dateText(reading.as_of)}`:null;
 const primary=official?close.text:reading?.summary||close?.text;
 return panel(official||!reading?'最新收盘观察':'市场简评',stamp,h('div',{},
  h('div',{class:`brief-body market-commentary${reading?.news?.length?' has-news':''}`},
  h('div',{},h('p',{class:'market-summary'},primary),official?h('details',{class:'market-signal-details','data-reader-key':'pre-close-reading-'+close.date},
   h('summary',{},(observed?dateText(reading.as_of,true)+' ':'')+'早前简评'),h('p',{},reading.summary),marketEvidence(reading)):null),
  reading?.news?.length?h('div',{class:'market-news-links','aria-label':'简评关联快讯'},reading.news.map(row=>
   h('details',{'data-reader-key':'market-brief-news-'+row.id},h('summary',{},row.title),
    h('div',{},h('small',{},`${row.source} ${dateText(row.published_at,true)}`),
     row.evidence?h('p',{},row.evidence):null,row.url?link('查看原文 ↗',row.url,'text-button'):null)))):null,
  reading?.announcements?h('div',{class:'brief-disclosures'},h('span',{class:'brief-source-kind'},'公告'),
   h('p',{},reading.announcements.text),marketBriefReferences(reading.announcements.items,'公告原文','market-announcements',true)):null),
  marketEvidence(official||!reading?close:reading)));
}
function marketCompass(){
 if(!relayOnly||state.demo)return null;
 const packet=state.marketReading;
 if(!packet?.signals?.length||packet.trade_date!==chinaDay(new Date()))return null;
 const details=marketSignalDetails(packet.signals);
 return window.GuanlanCompass?.render(packet,h,link,details)||details;
}
function economicDate(month, offset=0, day=1){
 const [year,number]=month.split('-').map(Number);
 return new Date(Date.UTC(year,number-1+offset,day));
}

function economicSourceButton(label,url,className,context){
 const safe=safeURL(url);
 if(!safe)return null;
 return h('button',{type:'button',class:className,'aria-haspopup':'dialog',onClick:()=>{
  const source=new URL(safe);
  const address=h('textarea',{class:'economic-source-address',readonly:true,rows:3,value:safe,'aria-label':'来源地址'});
  const status=h('span',{class:'economic-source-status',role:'status'});
  const dialog=h('dialog',{class:'metric-dialog economic-source-dialog','aria-labelledby':'economic-source-title'},
   h('div',{class:'metric-dialog-head'},
    h('h3',{id:'economic-source-title'},label),button('关闭',()=>dialog.close(),'outline-button')),
   h('p',{class:'economic-source-context'},context),
   h('p',{class:'economic-source-origin'},source.hostname,source.pathname.endsWith('.csv')?' CSV 数据文件':null),
   address,h('div',{class:'economic-source-actions'},button('复制链接',async()=>{
    try{
     await navigator.clipboard.writeText(safe);
     status.textContent='链接已复制';
    }catch{
     address.focus({preventScroll:true});address.select();
     status.textContent='链接已选中，可手动复制';
    }
   },'outline-button'),status));
  dialog.addEventListener('close',()=>dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
 }},label);
}

function economicMetrics(metrics,levels=false){
 return h('dl',{class:`economic-metrics${levels?' economic-level-metrics':''}`},metrics.map(metric=>h('div',{},
  h('dt',{},metric.label),
  h('dd',{},metric.value.toLocaleString('zh-CN',{maximumFractionDigits:3}),h('span',{},metric.unit),
   metric.basis?h('small',{},metric.basis):null,
   metric.source_url?economicSourceButton('数值来源',metric.source_url,'economic-level-source',
    [metric.label,metric.basis].filter(Boolean).join(' ')):null))));
}

function economicReleaseReading(row){
 const data=row.release_data,reading=row.release_analysis;
 if(!data)return h('p',{class:'economic-release-note'},'官方数值待核验。');
 const levels=row.release_levels||[],labels=new Set(levels.map(metric=>metric.label));
 const changes=data.metrics.filter(metric=>!labels.has(metric.label));
 return h('section',{class:'economic-release'},
  h('h5',{},'本次公布'),
  levels.length?economicMetrics(levels,true):h('p',{class:'economic-release-note'},'当期水平值待核验。'),
  changes.length?economicMetrics(changes):null,
  h('div',{class:'economic-release-source'},economicSourceButton(data.source_label||'官方发布数据',data.source_url,'text-button',row.period),
   data.note?h('span',{},data.note):null),
  reading?h('div',{class:'economic-release-analysis'},
   h('h5',{},'本次解读'),h('p',{},reading.summary),
   h('p',{},h('strong',{},'可能影响 '),reading.impact),
   reading.references.length?h('details',{'data-reader-key':'economic-context-'+row.indicator+'-'+row.at},
    h('summary',{},`关联资讯（${reading.references.length}）`),
    h('ul',{},reading.references.map(item=>h('li',{},item.url?link(item.title+' ↗',item.url):h('strong',{},item.title),
     h('small',{},`${item.source} ${dateText(item.published_at)}`),h('p',{},item.evidence))))):
    null):null);
}

function economicDetail(packet,row){
 if(!row)return null;
 const info=packet.indicators[row.indicator],reading=packet.analysis[row.indicator];
 const released=Boolean(row.release_url||row.release_data),past=quoteTime(row.at)<Date.now();
 const status=released?'已发布':past?'计划时间已过':'计划发布';
 return h('article',{class:'economic-detail'},
  h('header',{},
   h('div',{class:'economic-detail-meta'},h('span',{class:'economic-status'},status),info.country,' ',row.period),
   h('h4',{},info.name),
   h('time',{datetime:row.at},`${chinaDay(row.at)} ${dateText(row.at,true)} 北京时间`)),
  released||past?economicReleaseReading(row):null,
  h('div',{class:'economic-detail-grid'},
   h('div',{},h('h5',{},'指标定义'),h('p',{},info.definition)),
   h('div',{class:'economic-formula'},h('h5',{},'计算公式'),h('p',{},info.formula))),
  released||past?null:reading?h('dl',{class:'economic-reading','aria-label':'指标解读'},
   h('div',{},h('dt',{},'关注重点'),h('dd',{},reading.focus)),
   h('div',{},h('dt',{},'可能影响'),h('dd',{},reading.impact))):
   null,
  h('footer',{class:'economic-sources'},
   row.release_url&&row.release_url!==row.release_data?.source_url?
    economicSourceButton('官方发布',row.release_url,'text-button',`${info.name} ${row.period}`):null,
   link('官方日程 ↗',row.source_url,'text-button'),link('统计口径 ↗',info.method_url,'text-button')));
}

function economicCalendar(today=chinaDay(new Date())){
 const currentMonth=today.slice(0,7);
 const packet=state.demo?null:state.economicCalendar;
 function requestCalendar(){
  if(!relayOnly||state.demo)return;
  const spec=feeds.find(feed=>feed.key==='economicCalendar');
  const task=publications.get(spec.key);
  if(task?.pending)return;
  refreshFeed(spec);
 }
 const monthPick=h('select',{id:'economic-pick','aria-label':'选择日历月份','data-this-month':currentMonth,
  onChange:e=>changeMonth(0,e.currentTarget.value)});
 const monthTitle=h('h4',{class:'economic-month',id:'economic-month','aria-live':'polite'},monthPick);
 const grid=h('div',{class:'economic-grid'});
 const detail=h('div',{class:'economic-selection',id:'economic-selection','aria-live':'polite'});
 const key=row=>JSON.stringify([row.indicator,row.at,row.period]);
 const byDay=new Map();
 for(const row of packet?.events||[]){
  const date=chinaDay(row.at);
  if(!byDay.has(date))byDay.set(date,[]);
  byDay.get(date).push(row);
 }
 function drawMonth(){
  const month=economicView.month||currentMonth,first=economicDate(month);
  const start=(first.getUTCDay()+6)%7,count=economicDate(month,1,0).getUTCDate();
  const weeks=[],buttons=[],agenda=[];
  const compact={us_fed_rate:'议息',cn_pmi:'中PMI',us_cpi:'美CPI',cn_cpi:'中CPI',cn_ppi:'中PPI',
   cn_retail:'社零',us_gdp:'美GDP',us_jobs:'非农',us_pce:'美PCE'};
  let selected=null;
  monthTitle.setAttribute('aria-label',first.getUTCFullYear()+' 年 '+(first.getUTCMonth()+1)+' 月');
  // Keep the previous and next calendar years reachable, including without the glass popup.
  const startYear=first.getUTCFullYear()-1;
  monthPick.replaceChildren(...Array.from({length:36},(_,i)=>{
   const y=startYear+Math.floor(i/12),m=i%12+1;
   return h('option',{value:y+'-'+String(m).padStart(2,'0')},y+' 年 '+m+' 月');
  }));
  monthPick.value=month;
  for(let i=0;i<start+count;i+=7){
   const cells=Array.from({length:7},(_,offset)=>{
    const number=i+offset-start+1;
    if(number<1||number>count)return h('td',{class:'economic-outside','aria-hidden':'true'});
    const date=economicDate(month,0,number).toISOString().slice(0,10);
    const isToday=date===today;
    const entries=(byDay.get(date)||[]).map(row=>{
     const info=packet.indicators[row.indicator],chosen=key(row)===economicView.selected;
     if(chosen)selected=row;
     const time=dateText(row.at,true);
     const trigger=h('button',{type:'button',class:'economic-event','aria-controls':'economic-selection',
      'aria-pressed':String(chosen),'aria-label':`${date} ${time}，${info.country}${info.name}`,
      title:`${time} ${info.country} ${info.name}`,onClick:()=>{
       economicView.selected=key(row);
       for(const item of buttons)item.setAttribute('aria-pressed',String(item===trigger));
       detail.replaceChildren(economicDetail(packet,row));
       trackCalendar(document.getElementById('app'));
      }},
      h('span',{class:'economic-country','aria-hidden':'true'},info.country.slice(0,1)),
      h('strong',{class:'economic-name'},info.short_name||info.name),
      h('strong',{class:'economic-compact','aria-hidden':'true'},compact[row.indicator]||info.short_name||info.name),
      h('time',{datetime:row.at},time));
     buttons.push(trigger);agenda.push({row,info,trigger});
     return trigger;
    });
    return h('td',{class:isToday?'is-today':date<today?'is-past':null},
     h('div',{class:'economic-day'},h('time',{datetime:date,'aria-current':isToday?'date':null,
      'aria-label':isToday?`今天 ${date}`:date},number),isToday?h('span',{'aria-hidden':'true'},'今天'):null),
     entries.length?h('div',{class:'economic-events'},entries):null);
   });
   weeks.push(h('tr',{},cells));
  }
  grid.replaceChildren(h('table',{'aria-labelledby':'economic-month'},
   h('thead',{},h('tr',{},['一','二','三','四','五','六','日'].map(day=>h('th',{scope:'col'},'周'+day)))),
   h('tbody',{},weeks)));
  const ready=packet&&(!packet.month||packet.month===month);
  const failed=!ready&&publications.get('economicCalendar')?.failures;
  const emptyMessage=ready?'本月暂无收录的指标日程。':state.demo?'演示模式下没有官方日程。':
   failed?'日程暂时不可用，稍后会自动重试。':'正在读取这个月的日程。';
  grid.setAttribute('aria-busy',String(!ready&&!failed&&!state.demo));
  function summary(){
   const announced=agenda.filter(item=>item.row.release_url||item.row.release_data).length;
   const next=agenda.find(item=>!item.row.release_url&&!item.row.release_data&&quoteTime(item.row.at)>=Date.now());
   return h('div',{class:'economic-month-stats'},
    h('strong',{},'本月 '+agenda.length+' 项'),
    h('span',{},'已公布 '+announced+' 项'),
    next?h('button',{type:'button',onClick:()=>next.trigger.click()},
      '下一项 '+dateText(next.row.at)+' '+next.info.name):null);
  }
  const content=buttons.length?(selected?economicDetail(packet,selected):summary()):h('p',{class:'economic-prompt'},emptyMessage);
  detail.replaceChildren(...(content?[content]:[]));
 }
 function changeMonth(offset,target=null){
  economicView.month=offset?economicDate(economicView.month||currentMonth,offset).toISOString().slice(0,7):target;
  economicView.selected=null;
  drawMonth();
  if(!packet||packet.month&&packet.month!==(economicView.month||currentMonth))requestCalendar();
 }
 drawMonth();
 return panel('重要经济指标日历','北京时间 以官方日程为准',h('div',{class:'economic-calendar'},
  h('div',{class:'economic-toolbar'},monthTitle,h('div',{class:'economic-nav'},
   h('button',{type:'button','aria-label':'上一月',onClick:()=>changeMonth(-1)},'‹'),
   h('button',{type:'button',onClick:()=>changeMonth(0)},'回到今天'),
   h('button',{type:'button','aria-label':'下一月',onClick:()=>changeMonth(1)},'›'))),
  grid,detail),null,'economic-panel');
}
// This panel is account-only. Keep it outside the published data feeds,
// IndexedDB snapshots, page descriptions and assistant context.
let watchReceipt=null,watchRequest=null,watchNext=0,watchFailed=false,watchPage=0,watchDOM=null;
function clearWatch(){
 watchRequest?.abort();watchRequest=null;watchReceipt=null;watchNext=0;watchFailed=false;watchPage=0;watchDOM=null;
}
async function refreshWatch(){
 const profile=window.GuanlanFavorites, owner=profile?.username?.();
 if(!owner||!profile.workspace?.()?.watch_count||!relayOnly||state.demo||state.page!=='overview'||
    document.visibilityState==='hidden'||watchRequest||Date.now()<watchNext)return;
 const controller=watchRequest=new AbortController();
 const timeout=setTimeout(()=>controller.abort(),8500);
 try{
  const response=await fetch('/api/account/watch',{credentials:'same-origin',cache:'no-store',signal:controller.signal});
  if(controller!==watchRequest||profile.username()!==owner)return;
  if(response.status===401){
   clearWatch();renderAfterRefresh();profile.refresh().catch(()=>{});return;
  }
  if(!response.ok)throw Error('unavailable');
  const data=await response.json();
  if(controller!==watchRequest||profile.username()!==owner)return;
  if(data.owner!==owner||!Array.isArray(data.entries)||!data.entries.every(r=>r&&profile.item(r.kind,r.code)&&
     typeof r.name==='string'&&typeof r.triggered==='boolean'&&(r.quote===null||
     (Number.isFinite(r.quote?.change_pct)&&typeof r.quote?.at==='string'&&Number.isFinite(Date.parse(r.quote.at))))))throw Error('invalid');
  watchReceipt=data;watchFailed=false;
 }catch{
  if(controller!==watchRequest)return;
  watchReceipt=null;watchFailed=true;
 }finally{
  clearTimeout(timeout);
  if(controller===watchRequest){
   watchRequest=null;watchNext=Date.now()+(watchFailed?30000:60000);
   if(state.page==='overview'&&profile.username()===owner)renderAfterRefresh();
  }
 }
}
function personalWatch(){
 const profile=window.GuanlanFavorites,prefs=profile?.workspace?.();
 if(!relayOnly||state.demo||!prefs?.watch_count)return null;
 if(Date.now()>=watchNext&&!watchRequest)queueMicrotask(refreshWatch);
 const data=watchReceipt?.owner===profile.username()?watchReceipt:null;
 const rows=data?.entries||[],count=rows.filter(r=>r.triggered).length;
 const size=6,pages=Math.ceil(rows.length/size);
 watchPage=Math.max(0,Math.min(watchPage,pages-1));
 if(watchDOM&&watchDOM.data===data&&watchDOM.page===watchPage&&watchDOM.failed===watchFailed)return watchDOM.node;
 const node=h('section',{class:'panel personal-watch','aria-label':'自选观察'},
  h('div',{class:'panel-head'},h('h3',{class:'panel-title'},'自选观察',
   count?h('small',{},count+' 项达到提醒幅度'):null),h('a',{href:'/account/#favorites',class:'text-button'},'管理收藏 ↗')),
  rows.length?h('div',{class:'watch-cells'},rows.slice(watchPage*size,(watchPage+1)*size).map(entry=>{
   const q=entry.quote, value=q?.change_pct;
   const when=q?(q.local?'当地 ':'')+q.at.slice(0,10)+(q.basis==='收盘'?'':' '+q.at.slice(11,16))+' '+q.basis:'';
   return h('a',{href:profile.destination(entry),class:'watch-cell'+(entry.triggered?' is-triggered':'')},
    h('strong',{},entry.name),
    h('b',{class:'numeric '+sign(value)},q?pct(value):'—'),
    h('small',{},when||'暂无同口径涨跌幅'),
    entry.threshold?h('span',{},(entry.triggered?'已达到 ':'提醒 ')+'±'+entry.threshold+'%'):null);
  })):h('p',{class:'inline-note'},watchFailed?'暂时无法读取自选行情。':data?'暂无自选提醒。':'正在读取自选行情…'),
  pages>1?listPager(watchPage+1,pages,'自选行情页码',n=>{watchPage=n-1;renderAfterRefresh();}):null);
 watchDOM={node,data,page:watchPage,failed:watchFailed};
 return node;
}
// Load the optional reader only for an occupied overview. Its URL checks precede rendering.
const agencyRibbon=(()=>{
 const waiting=()=>!state.agencyNews&&!publications.get('agencyNews')?.failures;
 const clear=()=>document.getElementById('agency-anchor')?.setAttribute('hidden','');
 let widget,busy;
 function update(){
  if(widget){widget.update();return;}
  if(busy||!relayOnly||state.demo||state.page!=='overview')return;
  if(!(state.agencyNews?.items?.length||state.agencyNews?.more?.length)){
   if(!waiting())clear();
   return;
  }
  busy=import('/agency-news.js?v=7fd2beac8ee3ce83').then(({createRibbon})=>{
   widget=createRibbon({h,s,displayLabel,chinaDay,dateKey,relayOnly,state,fundAsset});
   const anchor=document.getElementById('agency-anchor');
   if(anchor&&state.page==='overview'&&!state.demo)anchor.replaceWith(widget.mount());
  }).catch(clear).finally(()=>{busy=null;});
 }
 function mount(){
  if(!relayOnly||state.demo)return null;
  if(widget)return widget.mount();
  update();
  return h('div',{id:'agency-anchor',class:'agency-ribbon',hidden:!busy&&!waiting(),'aria-busy':'true'},
   h('strong',{class:'agency-label'},'四部门动态'),h('span',{},'正在读取部门发布…'));
 }
 return {update,mount,reset:()=>widget?.reset()};
})();
function overview(d,partial=false){
 const {items,selected}=overviewIndices(d);
 const pulse=overviewPulse();
 const prefs=relayOnly&&!state.demo?window.GuanlanFavorites?.workspace?.()?.layout:null;
 const blocks={
  reading:marketCommentary,flows:()=>relayOnly&&!state.demo&&window.GuanlanFlows?.(state.dailyFlows),compass:marketCompass,
  fundamentals:()=>relayOnly&&!state.demo?(indexView.fundamentals==='index'
   ?window.GuanlanFundamentals?.renderIndex(selected,overviewIndexCode(selected),indexLiquidity(selected),h,s,showFundamentalsScope)
   :window.GuanlanFundamentals?.render(state.marketFundamentals,Boolean(publications.get('marketFundamentals')?.failures),h,s,showFundamentalsScope,pulse)):null,
  bonds:()=>relayOnly&&!state.demo?window.GuanlanFundamentals?.renderBonds(state.chinaBondYields,Boolean(publications.get('chinaBondYields')?.failures),h,s):null,
  study:()=>indexStudy(selected),etf:()=>relayOnly&&!state.demo&&window.GuanlanFundamentals?.renderEtf(state.etfShareMoves),sectors:()=>overviewIndustryBoard(d),calendar:economicCalendar,
  trend:()=>indexView.region==='china'?trendDigest():null
 };
 const order=[...new Set([...(Array.isArray(prefs?.order)?prefs.order:[]),...Object.keys(blocks)])];
 const shown=key=>Object.hasOwn(blocks,key)&&!prefs?.hidden?.includes(key);
 const comparison=relayOnly&&!state.demo&&indexView.region==='china'?window.GuanlanBenchmarks:null;
 const loadedVolume=relayOnly&&!state.demo?window.GuanlanFundamentals?.latestVolume?.(state.marketFundamentals):null;
 const intradayVolume=pulse&&(!loadedVolume||loadedVolume.date<pulse.row.date);
 // While today's reading loads, never put a previous close beside a live quote.
 const reading=intradayVolume?pulse.row:loadedVolume||(!state.marketFundamentals&&currentOpening()?.volume);
 const pendingDay=reading&&reading.date<(expectedIndexSession('CN')||'');
 const volume=pendingDay?null:reading;
 const volumeLink=loadedVolume&&shown('fundamentals');
 const volumeButton=volume?h(volumeLink?'button':'span',{class:'overview-turnover',...(volumeLink?{type:'button',id:'overview-turnover','data-overview-focus':true,
  title:[volume.volume_basis,'查看成交量走势'].filter(Boolean).join(' '),
  onClick:()=>{
   showFundamentalsScope('market');
   const card=document.getElementById('fundamental-trading_volume');
   if(!card)return;
   card.click();
   const selectedCard=document.getElementById('fundamental-trading_volume');
   selectedCard?.focus({preventScroll:true});
   selectedCard?.scrollIntoView({block:'center'});
  }}:{})},h('span',{},'沪深两市成交量'),h('strong',{},(volume.trading_volume/1e8).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})+' 亿股'),
  h('small',{},intradayVolume?pulse.status+' '+(pulse.end?volume.date:pulse.stamp):volume.date+' 收盘')):relayOnly&&!state.demo?h('span',{class:'overview-turnover overview-volume-pending'},
  h('span',{},'沪深两市成交量'),pendingDay?quoteLoading(true,['relayStocks','marketFundamentals']):h('small',{},state.marketFundamentals?'暂无同日收盘量':publications.get('marketFundamentals')?.failures?'等待读取':'正在读取…')):null;
 const drawTrend=()=>h('div',{id:'overview-trend','data-asset':selected?.id},selected?(isGlobalIndex(selected)?globalIndexTrend(selected,items):trendPanel(d,selected)):
     panel('指数走势',null,h('div',{class:'chart-body'},quoteLoading(false,['liveQuotes','cloudDaily'])),null,'chart-panel current-trend'));
 const glance=()=>relayOnly&&!state.demo&&indexView.region==='china'&&!isGlobalIndex(selected)&&shown('fundamentals')&&shown('compass')
     ?window.GuanlanCompass?.glance?.({packet:state.marketFundamentals,pulse,
      bonds:shown('bonds')&&state.chinaBondYields,etf:shown('etf')&&state.etfShareMoves,
      reading:state.marketReading,prior:priorMainlandSession},h,s,link):null;
 if(partial)return {items,selected,blocks,order,shown,volumeButton,drawTrend,glance,comparison};
 return h('div',{class:'market-overview'},h('h2',{class:'sr-only'},'市场总览'),agencyRibbon.mount(),
  h('section',{id:'overview-indices',class:'overview-section','aria-labelledby':'overview-indices-title'},
   h('header',{class:'overview-section-head'},h('div',{class:'overview-index-heading'},h('h3',{id:'overview-indices-title'},'大盘指数'),isGlobalIndex(selected)?globalSessionHours(selected):volumeButton),
    h('div',{class:'index-actions'},
     h('div',{class:'index-compare-actions'},comparison?.toggle(h,render),longChart(selected,'index','close',true)),
     h('div',{class:'segmented',role:'group','aria-label':'指数地区'},
     [['china','中国'],['foreign','国外']].map(([region,label])=>h('button',{
      id:'index-region-'+region,type:'button','data-overview-focus':true,class:indexView.region===region?'active':'',
      'aria-pressed':String(indexView.region===region),'aria-controls':'overview-index-panel',
      onClick:()=>{
       if(indexView.region===region)return;
       window.GuanlanBenchmarks?.close();
       indexView.region=region;
       indexView.fundamentals='index';
       render();
       if(relayOnly&&!state.demo)for(const feed of feeds){
        if(overviewCoreFeed(feed)&&(!state[feed.key]||Date.now()-(publications.get(feed.key)?.lastStartedAt||0)>=feed.interval))pollFeed(feed);
       }
      }
     },label))))),
   comparison?.active?comparison.open(h,s,overviewIndexCode(selected)):h('div',{id:'overview-index-panel'},
    h('div',{class:'stat-grid compact-indices panel',id:'index-rail','data-list-scroll':'overview-indices','aria-label':'选择指数'},
     items.map(item=>statCard(item,item===selected)),
     !items.length?h('div',{class:'index-skeleton','aria-hidden':true},Array.from({length:9},()=>h('span'))):null),
    indexPages(),
    drawTrend(),glance())),
  personalWatch(),order.filter(shown).map(key=>{
   const block=blocks[key]();
   if(block?.dataset)block.dataset.overviewSection=key;
   return block;
  }));
}
function trendDigest(){
 const packet=state.demo?null:state.overviewMarketTrends||state.trends;
 return panel('指数趋势','近 10 个交易日',packet?.market.length?h('div',{class:'forecast-digest'},packet.market.slice(0,3).map(row=>
  h('div',{class:'leader-row'},h('strong',{},row.name),h('span',{},row.as_of||'—'),trendBadge(row.windows['10']),
   h('span',{class:`numeric ${sign(row.windows['10'].return_pct)}`},pct(row.windows['10'].return_pct))))):
  h('p',{class:'inline-note'},'等待收盘日线。'),button('打开趋势观察室 ↗',()=>go('trend'),'text-button'));
}

function trendBadge(result){
 const label=trendStates[result?.state];
 return h('span',{class:`trend-tag ${label?`trend-level-${result.state}`:'trend-pending'}`,
  title:label?null:trendReasons[result?.reason]||'等待日线'},label||'待数据');
}

const briefTopics=[['market','近期市场'],['economy','中国经济'],['global','国际与中美']];

function minuteFallbackNote(d){const e=d.primary_minutes_state?.endpoints?.sw_mins||{},reason=e.provider_reason||e.error_code;const note=reason==='authorization_denied'?'当前服务的申万历史分钟请求认证失败':reason==='permission_denied'?'当前服务拒绝申万历史分钟权限':reason==='points_insufficient'?'当前服务返回申万历史分钟积分不足':reason==='unsupported_api'?'当前服务未支持申万历史分钟接口':reason==='invalid_parameters'?'申万历史分钟参数被当前服务拒绝':e.error_code?'申万历史分钟请求失败，原因待核验':'尚未取得申万历史分钟数据';return `${note}${Number.isInteger(e.provider_code)?`（业务码 ${e.provider_code}）`:''}，暂显示日线${relayOnly?'。':'，可切换东财盘中参考查看独立网页采样。'}`;}
function announcementDateText(day,at){
 // Midnight is also the upstream placeholder for a disclosure date without a clock.
 if(quoteTime(at)!==null&&quoteTime(at)!==quoteTime(day)){
  const published=chinaDay(at);
  return `发布 ${published} ${dateText(at,true)}`+(day&&day!==published?` 披露日期 ${day}`:'');
 }
 return day?`披露日期 ${day}`:'';
}
function pageNumbers(current,total){
 const numbers=[...new Set([1,total,...[current-2,current-1,current,current+1,current+2].filter(n=>n>=1&&n<=total)])].sort((a,b)=>a-b);
 return numbers.flatMap((n,i)=>i>0&&n-numbers[i-1]>1?['…',n]:[n]);
}
function validReportCard(row){
 return typeof row.id==='string'&&/^[a-f0-9]{24}$/.test(row.id)&&dateKey(row.date)&&typeof row.title==='string'&&
  Array.isArray(row.sectors)&&row.sectors.every(name=>typeof name==='string');
}
function loadReportPage(){return reportLibrary?.load();}
function listPager(current,total,label,select){
 if(total<=1)return null;
 return h('nav',{class:'list-pager','aria-label':label},
  h('button',{type:'button',class:'outline-button',disabled:current===1,onClick:()=>select(current-1)},'上一页'),
  pageNumbers(current,total).map(n=>n==='…'?h('span',{'aria-hidden':'true'},n):
   h('button',{type:'button',class:`outline-button${n===current?' active':''}`,'aria-label':`第 ${n} 页`,
    'aria-current':n===current?'page':null,onClick:()=>{if(n!==current)select(n);}},String(n))),
  h('button',{type:'button',class:'outline-button',disabled:current===total,onClick:()=>select(current+1)},'下一页'));
}
function noticeLink(){
 return newsReference('#news-announcements','announcement',/^[a-f0-9]{16}$/);
}
function storyLink(){
 return newsReference('#news','story',/^(?:channel|stock-api)-news-[a-f0-9]{24}$/);
}
function newsReference(hash,key,pattern){
 if(typeof location==='undefined'||location.hash!==hash||!location.search)return null;
 const q=new URLSearchParams(location.search),id=q.get(key),day=q.get('day');
 if(!pattern.test(id||'')||q.getAll(key).length!==1||q.getAll('day').length>1||
    key==='story'&&day==null||q.has('story')&&q.has('announcement'))return null;
 if(day!=null&&(!dateKey(day)||!Number.isFinite(Date.parse(day))||new Date(day).toISOString().slice(0,10)!==day||day>chinaDay(new Date())))return null;
 return {id,day};
}
function directoryRoute(hash){
 if(typeof location==='undefined'||!location.search)return '#'+hash;
 const q=new URLSearchParams(location.search);
 if(!q.has('announcement')&&!q.has('story'))return '#'+hash;
 q.delete('announcement');q.delete('story');q.delete('day');
 return '/'+(q.size?'?'+q.toString():'')+'#'+hash;
}
function changeListPage(field,page,anchor){
 newsPageView[field]=page;
 renderAfterRefresh();
 const results=document.getElementById(anchor);
 results?.focus({preventScroll:true});
 results?.scrollIntoView({block:'start',behavior:'instant'});
}
function announcementTabVisible(){
 return relayOnly&&!state.demo&&state.page==='news'&&newsPageView.section==='news-announcements';
}
const normalizeAnnouncementSearch=value=>String(value||'').normalize('NFKC').toLowerCase().trim();
const announcementDirections={positive:['偏利好','up'],negative:['偏利空','down'],neutral:['中性',''],uncertain:['影响不明确','']};
async function loadVisibleAnnouncementAnalyses(){
 const jobs=newsPageView.analysisDays.map(async day=>{
  let cache=newsPageView.analyses.get(day);
  if(cache?.pending||(cache?.at||0)+45000>Date.now())return false;
  if(!cache){cache={};newsPageView.analyses.set(day,cache);}
  cache.pending=true;cache.at=Date.now();
  try{
   const response=await fetchPublished(`./data/announcement-analysis/${day}.json`,{cache:'no-cache'});
   if(!response.ok)return false;
   const version=response.headers.get('ETag');
   if(version&&version===cache.version)return false;
   const data=await response.json();
   if(!validAnnouncementAnalyses(data,day))return false;
   cache.data=data;cache.version=version;
   return true;
  }catch{return false;}
  finally{cache.pending=false;}
 });
 if((await Promise.all(jobs)).some(Boolean)&&announcementTabVisible())renderAfterRefresh();
}
// A shorter result (or a loading state) can clamp scrollY before focus is
// restored. Reserve only the visible bottom and let the reader scroll away.
let searchFloor=0,searchChange=0;
let overviewScrollUntil=0;
// A feed can land after pointerdown but before the browser synthesizes a
// click. Keep that control mounted until the gesture resolves. Quotes are
// committed immediately, and only the latest pending render is replayed.
let heldControl=null;
function releaseControl(){
 const held=heldControl;
 if(!held)return;
 heldControl=null;
 clearTimeout(held.timer);
 if(held.pending)requestAnimationFrame(()=>{
  if(!state.away&&state.page===held.page&&held.target.isConnected)renderPublicationChange();
 });
}
document.addEventListener('pointerdown',event=>{
 if(event.isPrimary===false||event.button!==0)return;
 releaseControl();
 const target=event.target.closest?.('#app :is(button,a,summary,select,label,input)');
 if(target)heldControl={target,page:state.page,id:event.pointerId,timer:setTimeout(releaseControl,2500)};
},true);
document.addEventListener('pointerup',event=>{
 if(!heldControl||heldControl.id!==event.pointerId)return;
 clearTimeout(heldControl.timer);
 heldControl.timer=setTimeout(releaseControl,event.pointerType==='touch'?360:40);
},true);
for(const event of ['click','pointercancel'])document.addEventListener(event,releaseControl,true);
for(const event of ['blur','pagehide'])window.addEventListener(event,releaseControl);
function setSearchFloor(y=0){
 const next=Math.max(0,Math.ceil(y));
 if(next===searchFloor)return;
 searchFloor=next;
 document.body.style.minHeight=next?'calc(100dvh + '+next+'px)':'';
}
function trackSearch(e){
 const field=e.target;
 if(field.id==='fund-search')field.dataset.ime=e.isComposing?1:'';
 if(e.isComposing||field.type!=='search'||!field.closest?.('main'))return;
 const serial=++searchChange;
 if(field.value)setSearchFloor(window.scrollY);
 else requestAnimationFrame(()=>{if(serial===searchChange)setSearchFloor();});
}
for(const event of ['compositionend','input'])document.addEventListener(event,trackSearch,true);
window.addEventListener('scroll',()=>{
 if(state.page==='overview')overviewScrollUntil=performance.now()+160;
 if(boardWatchTimer&&window.scrollY>16)startBoardWatch();
 if(searchFloor&&window.scrollY<searchFloor)setSearchFloor(window.scrollY);
},{passive:true});
for(const event of ['hashchange','radar:navigate','pagehide'])window.addEventListener(event,()=>{
 composingSearch=null;
 overviewScrollUntil=0;
 setSearchFloor();
});
// A blur while picking an IME candidate can rebuild the navigation between
// mousedown and click. Keep focus until the requested tab handles the click.
document.addEventListener('mousedown',e=>{
 if(composingSearch&&e.target.closest?.('nav'))e.preventDefault();
},true);
function searchEvents(id,current,commit){
 const apply=input=>{if(input.value!==current())commit(input);};
 return {onCompositionStart:()=>{composingSearch=id;},
  onCompositionEnd:e=>{composingSearch=null;apply(e.target);},
  onInput:e=>{if(composingSearch!==id&&!e.isComposing)apply(e.target);}};
}
function restoreSearch(id,start,end=start){
 const input=document.getElementById(id);
 input?.focus({preventScroll:true});
 if(Number.isInteger(start)&&Number.isInteger(end))input?.setSelectionRange(start,end);
}
const policyQuestions = {
 '长期资金':'留意资金适用范围、入市安排，以及随后披露的实际持仓。',
 '货币与信贷':'核对适用银行和期限，再看融资成本与实际信贷投放。',
 '资本市场制度':'先核对规则适用对象，再追踪交易所细则与公司公告。',
 '财政与需求':'关注资金规模、拨付进度，以及受影响行业的订单与销售。',
 '产业与贸易':'核对覆盖的产品、地区和执行时间，再跟踪产量、价格或订单。'
};
function fundRoute(hash){
 const params=new URLSearchParams(location.search);
 for(const name of ['code','sector','index','announcement','day','kind','metric','story'])params.delete(name);
 const query=params.toString();
 return '/'+(query?'?'+query:'')+'#'+hash;
}
function selectFundSection(kind){
 if(fundView.kind===kind)return;
 fundView.kind=kind;
 const section=fundSections[kind];
 movePage(fundRoute(section.hash));
 render();
 window.dispatchEvent(new CustomEvent('radar:navigate',{detail:{page:section.page,title:section.label}}));
 document.getElementById('section-'+section.hash)?.focus({preventScroll:true});
}
function fundsPage(){
 const {kind}=fundView;
 const tabs=h('nav',{class:'segmented news-sections','aria-label':'基金类别'},Object.entries(fundSections).map(([key,tab])=>
  h('button',{id:'section-'+tab.hash,type:'button',class:key===kind?'active':'','aria-pressed':String(key===kind),
   onClick:()=>selectFundSection(key)},tab.label)));
 const landing=document.getElementById('fund-opening'),opening=landing?.dataset.kind===kind&&landing.querySelector('.fund-pane');
 let pane=fundView.panes.get(kind);
 if(!pane){
  const template=document.getElementById('fund-pane-'+kind);
  pane=opening||template?.content?.firstElementChild?.cloneNode(true);
  if(pane){
   if(!opening&&kind==='listed')pane.hidden=true;
   fundView.panes.set(kind,pane);
  }
 }
 return h('div',{class:'fund-workbench'},h('div',{class:'page-heading'},h('h2',{},'基金')),tabs,
  opening?null:pane||h('p',{class:'inline-note'},'暂时无法打开基金目录。'));
}
function fundAsset(url,stylesheet=false){
 if(stylesheet&&url.startsWith('/funds/')&&document.querySelector('link[data-fund-ready]')?.sheet)return Promise.resolve();
 const cached=fundView.assets.get(url);
 if(cached)return cached;
 const node=stylesheet?h('link',{rel:'stylesheet',href:url,fetchpriority:'high'}):h('script',{src:url,fetchpriority:'high'});
 const pending=new Promise((resolve,reject)=>{
  node.onload=resolve;
  node.onerror=()=>{
   fundView.assets.delete(url);
   node.remove();
   reject(Error('fund asset unavailable'));
  };
  document.head.append(node);
 });
 fundView.assets.set(url,pending);
 return pending;
}
function mountFundsPage(refresh=false){
 const kind=state.page==='funds'?fundView.kind:null;
 if(fundView.active!==kind){
  if(fundView.active)window.GuanlanFunds?.[fundView.active]?.deactivate();
  fundView.active=kind;
 }
 const pane=fundView.panes.get(kind);
 if(!pane)return;
 const requested=(new URLSearchParams(location.search).get('code')||'').trim().toUpperCase();
 if(requested)void window.GuanlanValuations?.fundCard?.(requested,kind==='otc');
 const section=fundSections[kind],script=window.GuanlanFunds?.[kind]?null:fundAsset(section.script);
 const cache=window.GuanlanFundCache?null:fundAsset('/funds/fund-cache.js?v=031623b62a9e07c2');
 const style=fundAsset('/funds/funds.css?v=9bcc1bdc18d73cef',true);
 if(pane.hidden)style.then(()=>pane.hidden=false,()=>pane.hidden=false);
 return Promise.all([script,cache,style]).then(()=>{
  if(state.page!=='funds'||fundView.kind!==kind||!pane.isConnected)return;
  window.GuanlanFunds[kind].mount(pane);
  if(refresh)return window.GuanlanFunds[kind].refresh();
 }).catch(()=>{
  const status=pane.querySelector('.fund-status');
  if(status)status.textContent='暂时无法打开基金目录，可点右上角刷新。';
 });
}
function sourceBadges(d){
 return ['sxdata','minimax'].map(id=>{
     const source=d.sources.find(x=>x.id===id),ok=source?.status==='ok';
     return h('div',{class:'side-source',title:source?.last_success?dateText(source.last_success):null},
      h('i',{class:'status-dot '+(ok?'live':'')}),id==='sxdata'?'行情资讯':'专属模型',
      h('span',{},source?.status==='cooldown'?'暂缓':source?.last_success?dateText(source.last_success,chinaDay(new Date(source.last_success))===chinaDay(new Date())):'待更新'));
    });
}
function updateSourceBadges(d){
 const previous=document.querySelectorAll('.side-bottom .side-source'),next=sourceBadges(d);
 if(previous.length!==next.length)return false;
 next.forEach((el,i)=>{if(!previous[i].isEqualNode(el))previous[i].replaceWith(el);});
 return true;
}
function connectedSources(directory, feed){
 const names={sxdata:'行情与资讯接口',minimax:'专属模型'};
 if(directory){
  return directory.sources.filter(row=>Object.hasOwn(names,row.id)).map(row=>({
   id:row.id,name:names[row.id],type:row.id==='sxdata'?'market':'analysis',
   status:row.cooling_down?'cooldown':'ok',last_success:row.last_success_at,message:'已核实成功记录'
  }));
 }
 const observed=(feed?.market||[]).filter(row=>row.provider==='stock_api'&&quoteTime(row.quote_timestamp)!==null)
  .map(row=>row.quote_timestamp).sort().at(-1);
 return observed?[{id:'sxdata',name:names.sxdata,type:'market',status:'ok',last_success:observed}]:[];
}
const sectionLabels={market:'指数',sectors:'行业',news:'资讯',news_digest:'资讯总览',predictions:'预测',ledger:'台账',
 sources:'数据来源',data_checks:'数据核验',market_session:'交易状态',models:'模型',intraday:'分时',notices:'通知',
 daily_review:'复盘',equity_forecast:'个股预测',daily_forecast:'收盘预测',direction_probability:'方向预测'};
function validateSnapshot(result,previous){
 if(!record(result)||result.schema_version!==1||!('market' in result||'sectors' in result))throw new Error('数据格式不符合约定');
 let clean=result;
 const missing=new Set();
 function reject(key,field=key){
  if(previous===undefined)throw new Error(`数据字段 ${field} 格式不符合约定`);
  if(clean===result)clean={...result};
  missing.add(key);
  if(previous&&key in previous)clean[key]=previous[key];
  else delete clean[key];
 }
 for(const key of ['market','sectors','predictions','ledger','sources','data_checks']){
  if((key==='market'||key==='sectors'||key in result)&&!records(result[key]))reject(key);
 }
 for(const key of ['market_session','models','intraday','equity_forecast','daily_forecast','direction_probability']){
  if(key in result&&!record(result[key]))reject(key);
 }
 if('daily_review' in result&&!validReviewRows(result.daily_review))reject('daily_review');
 if('notices' in result&&!Array.isArray(result.notices))reject('notices');
 if('news' in result&&!validArticles(result.news))reject('news');
 if(result.news_digest&&!validDigest(result.news_digest))reject('news_digest');
 if(record(result.equity_forecast)&&'stocks' in result.equity_forecast&&!records(result.equity_forecast.stocks))reject('equity_forecast','equity_forecast.stocks');
 for(const model of ['direction_probability','daily_forecast'])for(const key of ['market','sectors','ledger','stale_entities']){
  if(record(result[model])&&key in result[model]&&!records(result[model][key]))reject(model,`${model}.${key}`);
 }
 if(previous!==undefined&&missing.size)clean.unavailable_sections=[...missing].map(key=>sectionLabels[key]);
 return clean;
}
function records(value){return Array.isArray(value)&&value.every(record);}
function record(value){return value!==null&&typeof value==='object'&&!Array.isArray(value);}
function optionalArray(value){return value==null||Array.isArray(value);}
function validArticles(items){
 return records(items)&&items.every(n=>typeof n.id==='string'&&optionalArray(n.sector_ids)&&
  (!n.llm_analysis||(optionalArray(n.llm_analysis.uncertainties)&&
   (n.llm_analysis.sector_impacts==null||records(n.llm_analysis.sector_impacts)&&n.llm_analysis.sector_impacts.every(row=>optionalArray(row.evidence))))));
}
function validReviewRows(review){
 return record(review)&&['by_sector','by_task'].every(key=>review[key]==null||records(review[key]));
}
function validDigest(digest){
 return record(digest)&&['positives','risks','watch','global_events'].every(key=>digest[key]==null||
  records(digest[key])&&digest[key].every(row=>optionalArray(row.article_ids)&&optionalArray(row.sectors)));
}
function responseError(response){
 const error=new Error(`HTTP ${response.status}`),header=response.headers?.get('Retry-After');
 if(header){
  const until=/^\d+$/.test(header)?Date.now()+1000*Number(header):Date.parse(header);
  if(Number.isFinite(until))error.retryAt=until;
 }
 return error;
}
function fetchPublished(url,options={},timeoutMs,controller=null){
 // The full historical fallback is much larger than the separately published feeds.
 const timeout=timeoutMs??(url.includes('/dashboard.json')?180000:url.includes('/view.json')?45000:12000);
 if(typeof AbortSignal.timeout==='function'&&(!controller||typeof AbortSignal.any==='function')){
  const signal=AbortSignal.timeout(timeout);
  return fetch(url,{...options,signal:controller?AbortSignal.any([controller.signal,signal]):signal});
 }
 const request=controller||new AbortController();
 const timer=setTimeout(()=>request.abort(),timeout);
 request.signal.addEventListener('abort',()=>clearTimeout(timer),{once:true});
 return fetch(url,{...options,signal:request.signal});
}
// Begin the selected mainland snapshot alongside the optional plot reader.
const openingOrders=new Map();
function readIndexOrders(code,warm=false){
 if(!mainlandIndexOrder.includes(code)||document.hidden)return;
 let first=openingOrders.get(code);
 if(first&&Date.now()-first.at<10000){
  if(!warm)openingOrders.delete(code);
  return first.response;
 }
 openingOrders.delete(code);
 const response=fetchPublished('/data/capital-flows/index-orders-'+code+'.json',
  {credentials:'omit',cache:'no-cache'},6500).catch(()=>null);
 if(warm){
  first={at:Date.now(),response};
  openingOrders.set(code,first);
  setTimeout(()=>{if(openingOrders.get(code)===first)openingOrders.delete(code);},10000);
 }
 return response;
}
function requestSnapshot(fetcher=fetchPublished,cacheBust=null,previous){
 const options={cache:cacheBust===null?'no-cache':'no-store'},suffix=cacheBust===null?'':`?t=${cacheBust}`;
 const parse=response=>{if(!response.ok)throw responseError(response);return response.json();};
 return fetcher(`./data/view.json${suffix}`,options).then(response=>response.status===404&&!relayOnly?
  fetcher(`./data/dashboard.json${suffix}`,options).then(parse):parse(response)).then(result=>validateSnapshot(result,previous));
}
const publications=new Map();
const marketPages=['overview','sectors','settings'];
const dateKey=value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(value);
function validGlobalIntraday(value){
 return record(value)&&Object.entries(value).every(([code,entry])=>{
  const pair=row=>Array.isArray(row)&&row.length===2;
  return globalIndexOrder.includes(code)&&record(entry)&&dateKey(entry.date)&&['tencent','sina'].includes(entry.provider)&&
   Array.isArray(entry.windows)&&entry.windows.length>=1&&entry.windows.length<=2&&entry.windows.every(row=>
    pair(row)&&row.every(stamp=>typeof stamp==='string'&&quoteTime(stamp)!==null)&&quoteTime(row[0])<quoteTime(row[1]))&&
   (entry.previous_close==null||Number.isFinite(entry.previous_close)&&entry.previous_close>0)&&
   Array.isArray(entry.points)&&entry.points.length>=1&&entry.points.length<=420&&entry.points.every(row=>
    pair(row)&&typeof row[0]==='string'&&quoteTime(row[0])!==null&&finite(row[1])&&row[1]>0);
 });
}
const reportIndexFeed={file:'reports/index',key:'reportIndex',label:'研报目录',interval:30000,pages:['reports'],
 source:'primary_research_reports',directory:'reports',timeoutMs:45000,
 valid:p=>Number.isInteger(p.count)&&p.count>=0&&Number.isInteger(p.page_count)&&p.page_count>=1&&
  Number.isInteger(p.summarized_count)&&p.summarized_count>=0&&p.summarized_count<=p.count&&records(p.groups)&&
  (!p.count||dateKey(p.latest)&&p.latest<=chinaDay(new Date()))&&
  (!p.first_page||records(p.first_page)&&p.first_page.length<=p.count&&p.first_page.every(row=>validReportCard(row)&&row.date<=p.latest))&&
  p.groups.every(row=>typeof row.name==='string'&&records(row.reports)&&row.reports.every(r=>validReportCard(r)&&r.date<=p.latest))};
function validAnnouncements(p){
 const digest=p.digest;
 return dateKey(p.trade_date)&&records(p.announcements)&&p.announcements.every(row=>validAnnouncementRow(row)&&row.date===p.trade_date)&&
  (p.today==null||dateKey(p.today))&&(p.week_start==null||dateKey(p.week_start))&&
  (p.days==null||records(p.days)&&p.days.every(row=>dateKey(row.date)&&Number.isInteger(row.count)&&row.count>=0))&&
  (digest==null||record(digest)&&dateKey(digest.date)&&
   (digest.date===p.trade_date||Boolean(p.today)&&digest.date<p.trade_date&&records(p.digest_announcements)&&
    p.digest_announcements.every(row=>validAnnouncementRow(row)&&row.date===digest.date))&&typeof digest.summary==='string'&&
   Number.isInteger(digest.input_count)&&records(digest.items)&&digest.items.every(row=>typeof row.text==='string'&&
    Array.isArray(row.ids)&&row.ids.every(id=>typeof id==='string')));
}
function validAnnouncementRow(row){
 return typeof row.id==='string'&&typeof row.code==='string'&&typeof row.title==='string'&&dateKey(row.date)&&
  (row.published_at==null||quoteTime(row.published_at)!==null)&&Boolean(safeURL(row.url));
}
function validAnnouncementAnalyses(p,day){
 const effect=row=>record(row)&&Object.hasOwn(announcementDirections,row.direction)&&typeof row.reason==='string';
 return p?.schema_version===1&&p.source==='announcement_analysis'&&p.date===day&&record(p.items)&&
  Object.entries(p.items).every(([id,row])=>/^[a-f0-9]{16}$/.test(id)&&record(row)&&
   typeof row.summary==='string'&&typeof row.evidence==='string'&&['original','title'].includes(row.basis)&&effect(row.stock)&&
   (row.sector==null||effect(row.sector)&&typeof row.sector.name==='string'));
}
const validBriefDisclosures=x=>record(x)&&typeof x.text==='string'&&x.text.length<=100&&records(x.items)&&x.items.length<=2&&
 x.items.every(n=>typeof n.title==='string'&&typeof n.source==='string'&&dateKey(n.disclosed_on)&&
  (n.published_at==null||quoteTime(n.published_at)!==null));
const validTrendRow=row=>record(row)&&(row.as_of===null||dateKey(row.as_of))&&record(row.windows)&&trendWindows.every(n=>{
 const r=row.windows[n];
 return record(r)&&(r.state===undefined?Object.hasOwn(trendReasons,r.reason):
  Number.isInteger(r.state)&&Object.hasOwn(trendStates,r.state)&&dateKey(r.start_date)&&
  [r.return_pct,r.score,r.efficiency,r.direction_share].every(Number.isFinite));
});
const trendFeed={file:'trends',key:'trends',label:'趋势观察',interval:300000,pages:['overview','trend','sectors'],source:'trend_observations',
 valid:p=>(p.expected_date===null||dateKey(p.expected_date))&&p.method==='closing_trend_v1'&&
  records(p.market)&&records(p.boards)&&record(p.stocks)&&[...p.market,...p.boards].every(row=>
   typeof row.id==='string'&&typeof row.name==='string'&&validTrendRow(row))&&
  p.boards.every(row=>records(row.leaders)&&row.leaders.every(leader=>typeof leader.id==='string'&&
   typeof leader.name==='string'&&Number.isFinite(leader.rank_value)&&validTrendRow(p.stocks[leader.id])))};
const briefFeed={file:'trend-brief',key:'trendBrief',label:'近期市场简报',interval:300000,pages:['trend'],source:'minimax_trend_brief',
 valid:p=>{
  if(!dateKey(p.trade_date))return false;
  if(p.status==='pending')return true;
  const block=r=>record(r)&&typeof r.text==='string'&&Array.isArray(r.refs)&&
   r.refs.every(id=>id==='M'||Object.hasOwn(p.references,id));
  return p.status==='ready'&&dateKey(p.period_start)&&p.window===10&&record(p.sections)&&record(p.references)&&
   Object.values(p.references).every(r=>record(r)&&['source','title','published_at'].every(k=>typeof r[k]==='string'))&&
   briefTopics.every(([key])=>p.sections[key]===null||block(p.sections[key]))&&records(p.cases)&&p.cases.every(r=>
    block(r)&&typeof r.name==='string'&&[-2,2].includes(r.state)&&Number.isFinite(r.return_pct)&&
     (r.start_date==null||dateKey(r.start_date))&&(r.as_of==null||dateKey(r.as_of))&&
     p.period_start<=(r.start_date||p.period_start)&&(r.start_date||p.period_start)<=(r.as_of||p.trade_date)&&
     (r.as_of||p.trade_date)<=p.trade_date);
 }};
const validThsItem=x=>thsCode.test(x.code)&&typeof x.name==='string'&&['I','N','TH'].includes(x.kind)&&
 (x.keywords==null||Array.isArray(x.keywords)&&x.keywords.every(k=>typeof k==='string'));
function validMarketInsights(p){
 if(!dateKey(p.trade_date)||!record(p.themes)||!records(p.themes.boards)||!record(p.theme_coverage)||!record(p.article_labels))return false;
 const codes=new Set(p.themes.boards.map(row=>row.code));
 const tones=['positive','negative','neutral','mixed','unknown'];
 return codes.size===p.themes.boards.length&&codes.size<=10&&p.themes.boards.every(row=>thsCode.test(row.code)&&typeof row.name==='string')&&
    Object.values(p.article_labels).every(row=>record(row)&&tones.includes(row.tone)&&records(row.impacts)&&
     row.impacts.every(r=>codes.has(r.sector_code)&&tones.includes(r.direction)&&typeof r.sector_name==='string'&&
      typeof r.reason==='string'&&Array.isArray(r.evidence)&&r.evidence.every(e=>typeof e==='string')));
}
const announcementWeekFeed={file:'company-announcements-week',key:'announcementWeek',label:'本周公告',interval:60000,pages:['news'],
 source:'tencent_announcements_week',directory:'announcements',
 valid:p=>dateKey(p.week_start)&&dateKey(p.through)&&p.week_start<=p.through&&typeof p.complete==='boolean'&&records(p.announcements)&&
  p.announcements.every(row=>validAnnouncementRow(row)&&row.date>=p.week_start&&row.date<=p.through)};
function validMarketReading(packet){
 const reading=entry=>record(entry)&&typeof entry.summary==='string'&&entry.summary.length<=100&&records(entry.news)&&
  entry.news.length<=3&&entry.news.every(row=>['id','title','evidence'].every(key=>typeof row[key]==='string'))&&
  (entry.announcements==null||validBriefDisclosures(entry.announcements));
 return dateKey(packet.trade_date)&&(['closed','pending'].includes(packet.status)||packet.status==='ready'&&
  reading(packet)&&Array.isArray(packet.triggers)&&packet.triggers.every(x=>typeof x==='string'))&&
  (packet.recent_close==null||reading(packet.recent_close)&&dateKey(packet.recent_close.trade_date)&&
   packet.recent_close.trade_date<packet.trade_date)&&
  (packet.close_facts==null||record(packet.close_facts)&&dateKey(packet.close_facts.date)&&
   packet.close_facts.date<=packet.trade_date&&typeof packet.close_facts.text==='string')&&
  (packet.signals==null||records(packet.signals)&&packet.signals.length<=12&&packet.signals.every(row=>
   (row.date===null||dateKey(row.date)&&row.date<=packet.trade_date)&&
   ['id','title','text','source','href'].every(key=>typeof row[key]==='string')&&
   (row.href.startsWith('/#')||Boolean(safeURL(row.href)))));
}
const overviewDashboardFeed={file:'workspace-view',fallback:'overview-view',key:'overviewData',label:'行情目录',
 pages:['overview','sectors','news'],
 interval:300000,timeoutMs:60000,valid:p=>Boolean(p.generated_at&&records(p.market)&&records(p.sectors)&&validateSnapshot(p))};
const overviewTrendsFeed={file:'overview-trends',key:'overviewMarketTrends',label:'指数趋势',pages:['overview','trend'],
 interval:300000,source:'trend_observations',valid:p=>records(p.market)&&p.market.every(row=>typeof row.name==='string'&&validTrendRow(row))&&
  (p.subset===undefined||p.subset==='sw'&&Array.isArray(p.groups)&&p.groups.includes('sw')&&trendFeed.valid(p)&&
    p.boards.length>0&&p.boards.every(row=>row.group==='sw'))};
const feeds=[
 overviewDashboardFeed,overviewTrendsFeed,
 {...overviewDashboardFeed,file:'overview-view',fallback:null,key:'sectorHistory',label:'行业日线',pages:['overview','sectors']},
 {file:'market-fundamentals',key:'marketFundamentals',label:'A 股成交、融资与估值',interval:30000,maxAge:300000,timeoutMs:60000,pages:['overview'],directory:'fundamentals',
  valid:p=>window.GuanlanFundamentals?.valid(p)===true},
 {file:'capital-flows/overview',key:'dailyFlows',label:'每日资金动向',interval:300000,pages:['overview'],
  valid:p=>dateKey(p.target_session)&&records(p.history)&&p.history.length>0&&p.history.length<=60&&p.history.at(-1).date===p.target_session&&
   p.history.every((r,i)=>dateKey(r.date)&&(!i||p.history[i-1].date<r.date))},
 {file:'china-bond-yields',key:'chinaBondYields',label:'中债国债收益率',interval:300000,pages:['overview'],
  valid:p=>dateKey(p.as_of)&&window.GuanlanFundamentals?.validBonds(p)===true},
 {file:'etf-share-moves',key:'etfShareMoves',label:'ETF 份额异动',interval:300000,pages:['overview'],directory:'etf',
  valid:p=>dateKey(p.as_of)&&dateKey(p.previous_date)&&p.previous_date<p.as_of&&record(p.coverage)&&
   Number.isInteger(p.coverage.compared)&&Number.isInteger(p.coverage.eligible)&&p.coverage.compared>0&&p.coverage.compared<=p.coverage.eligible&&
   ['increases','decreases'].every(key=>records(p[key])&&p[key].every(r=>/^\d{6}\.(?:SH|SZ)$/.test(r.code)&&typeof r.name==='string'&&
    Number.isFinite(r.delta_pct)&&Number.isFinite(r.delta_shares)&&(key==='increases'?r.delta_shares>0:r.delta_shares<0)))},
 {file:'policy-watch',key:'policyWatch',label:'政策原文',interval:300000,pages:['news'],directory:'policy',source:'policy_watch',
  valid:p=>records(p.items)&&p.items.every(row=>dateKey(row.date)&&typeof row.title==='string'&&typeof row.source==='string'&&
   Object.hasOwn(policyQuestions,row.topic)&&Boolean(safeURL(row.url)))&&record(p.sources)},
 reportIndexFeed,
 announcementWeekFeed,
 {file:'agency-news',key:'agencyNews',label:'部门动态',interval:300000,pages:['overview'],source:'agency_news',
  valid:p=>quoteTime(p.generated_at)!==null&&records(p.items)&&p.items.length<=12},
 {file:'market-reading',key:'marketReading',label:'市场简评',interval:30000,pages:['overview'],source:'minimax_market_reading',
  valid:validMarketReading},
 {file:'weekend-brief',key:'weekendBrief',label:'周度简报',interval:300000,pages:['overview','news'],source:'weekend_market_brief',
  valid:p=>dateKey(p.week_start)&&dateKey(p.week_end)&&dateKey(p.market_through)&&dateKey(p.next_trade_day)&&
   quoteTime(p.generated_at)!==null&&record(p.sections)&&weekendTopics.every(([key])=>{
    const row=p.sections[key];
    return record(row)&&typeof row.text==='string'&&row.text.length<=120&&records(row.news)&&row.news.length<=2&&
     row.news.every(n=>typeof n.title==='string'&&typeof n.source==='string'&&quoteTime(n.published_at)!==null)&&
     (row.announcements==null||validBriefDisclosures(row.announcements)&&
      Array.isArray(row.announcements.missing_dates)&&row.announcements.missing_dates.every(dateKey));
   })},
 {file:'economic-calendar',key:'economicCalendar',label:'重要经济指标日程',interval:300000,pages:['overview'],source:'official_economic_calendar',
  valid:p=>records(p.events)&&record(p.indicators)&&record(p.analysis)&&
   (p.month==null||dateKey(p.schedule_day)&&quoteTime(p.updated_at)!=null&&
    (p.schedule_day.slice(0,7)===p.month||chinaDay(quoteTime(p.schedule_day))===p.schedule_day&&
     chinaDay(quoteTime(p.schedule_day)+86400000)?.slice(0,7)===p.month)&&
    p.events.every(r=>chinaDay(r.at)?.slice(0,7)===p.month))&&
   Object.values(p.indicators).every(r=>record(r)&&['name','country','definition','formula','method_url'].every(k=>typeof r[k]==='string')&&
    (r.short_name==null||typeof r.short_name==='string'))&&
   p.events.every(r=>Object.hasOwn(p.indicators,r.indicator)&&quoteTime(r.at)!==null&&typeof r.period==='string'&&
    typeof r.source_url==='string'&&(r.release_url==null||typeof r.release_url==='string')&&
    (r.release_data==null||record(r.release_data)&&typeof r.release_data.source_url==='string'&&
     records(r.release_data.metrics)&&r.release_data.metrics.length>0&&r.release_data.metrics.every(m=>
      typeof m.label==='string'&&Number.isFinite(m.value)&&typeof m.unit==='string'))&&
    (r.release_levels==null||records(r.release_levels)&&r.release_levels.every(m=>
     ['label','unit','basis','source_url'].every(k=>typeof m[k]==='string')&&Number.isFinite(m.value)))&&
    (r.release_analysis==null||record(r.release_analysis)&&typeof r.release_analysis.summary==='string'&&
     typeof r.release_analysis.impact==='string'&&records(r.release_analysis.references)&&r.release_analysis.references.every(n=>
      ['url','title','source','published_at','evidence'].every(k=>typeof n[k]==='string'))))&&
   Object.values(p.analysis).every(r=>record(r)&&typeof r.focus==='string'&&typeof r.impact==='string')},
 {file:'market-insights',key:'marketInsights',label:'热门板块影响',interval:30000,pages:['news'],
  source:'minimax_market_insights',valid:validMarketInsights},
 {file:'connected-sources',key:'connectedSources',label:'已连接的数据源',interval:60000,pages:['settings','overview','news','reports','trend'],
  valid:p=>records(p.sources)&&p.sources.every(s=>['sxdata','minimax'].includes(s.id)&&(s.last_success_at==null||quoteTime(s.last_success_at)!==null)&&(s.cooling_down==null||typeof s.cooling_down==='boolean'))},

 {file:'ths-sector-catalog',key:'thsCatalog',label:'同花顺及申万目录',interval:30000,maxAge:3600000,pages:['overview','sectors'],directory:'taxonomy',
  valid:p=>records(p.items)&&p.items.length>0&&p.items.every(validThsItem)&&
   (p.sw_items==null||records(p.sw_items)&&p.sw_items.every(x=>/^\d{6}\.SI$/.test(x.code)&&x.kind==='L1'&&typeof x.name==='string'))},
 {file:'board-live-summary',key:'boardLiveSummary',label:'板块分时采样',interval:10000,pages:['overview','sectors'],directory:'ths',source:'sxdata_board_summary',
  valid:p=>dateKey(p.trade_date)&&record(p.items)},
 {file:'sector-reference',key:'sectorReference',label:'同花顺收盘行情',interval:60000,maxAge:300000,pages:['overview','sectors','news'],directory:'ths',source:'sxdata_sector_reference',
  valid:p=>dateKey(p.trade_date)&&record(p.quotes)&&Object.values(p.quotes).every(q=>q==null||record(q))},
 {file:'sector-hot',key:'sectorHot',label:'同花顺热榜',interval:60000,pages:['overview','sectors','news'],directory:'ths',source:'sxdata_ths_hot',
  valid:p=>dateKey(p.trade_date)&&p.trade_date<=chinaDay(new Date())&&records(p.items)&&p.items.length>0&&
   p.items.every(x=>thsCode.test(x.code)&&typeof x.name==='string'&&Number.isInteger(x.rank)&&x.rank>0)&&
   new Set(p.items.map(x=>x.code)).size===p.items.length&&new Set(p.items.map(x=>x.rank)).size===p.items.length},
 {file:'sector-catalog',key:'sectorCatalog',label:'交易所指数目录',interval:30000,maxAge:3600000,pages:['overview','sectors'],directory:true,
  valid:p=>/^\d{4}-\d{2}-\d{2}$/.test(p.as_of)&&records(p.items)&&p.items.length>0&&
   p.items.every(x=>sectorCode.test(x.code)&&typeof x.name==='string'&&typeof x.fullname==='string'&&
    ['industry','theme'].includes(x.kind)&&(x.keywords==null||Array.isArray(x.keywords)&&x.keywords.every(k=>typeof k==='string')))&&
   new Set(p.items.map(x=>x.code)).size===p.items.length},
 {file:'sector-quotes',key:'sectorQuotes',label:'板块行情',interval:10000,pages:['overview','sectors'],directory:true,source:'sxdata_relay',
  valid:p=>/^\d{4}-\d{2}-\d{2}$/.test(p.trade_date)&&quoteTime(p.generated_at)!==null&&records(p.sectors)&&p.sectors.every(x=>sectorCode.test(x.id))},
 // Revalidate after the :28/:58 directory reads have had time to land.
 // A single window covers each six-index update, including the short
 // :10/:40 reads. The chart also merges the newest reported price below.
 {file:'live-quotes',key:'liveQuotes',label:'行情',interval:15000,offset:4050,pages:[...marketPages,'news'],source:'sxdata_relay',
  valid:p=>records(p.market)&&records(p.sectors)&&Boolean(quoteSnapshotStamp(p))},
 {file:'overview-index-intraday',key:'overviewIndexIntraday',label:'总览指数分时',interval:30000,offset:4050,pages:['overview'],source:'sxdata_relay',
  valid:p=>dateKey(p.trade_date)&&record(p.series)&&Object.values(p.series).every(Array.isArray)},
 {file:'today-intraday',key:'relayIntraday',label:'分时',interval:10000,pages:marketPages,source:'sxdata_relay',
  valid:p=>record(p.series)&&Object.values(p.series).every(Array.isArray)},
 {file:'minute-recovery',key:'minuteRecovery',label:'分钟补采',interval:60000,pages:marketPages,source:'sxdata_minute_recovery',
  valid:p=>dateKey(p.trade_date)&&quoteTime(p.generated_at)!==null&&record(p.series)&&Object.values(p.series).every(Array.isArray)&&
   (p.previous_session==null||record(p.previous_session)&&dateKey(p.previous_session.trade_date)&&p.previous_session.trade_date<p.trade_date&&
    [p.previous_session.series,p.previous_session.recovered].every(rows=>record(rows)&&Object.values(rows).every(Array.isArray)))},
 {file:'stock-quotes',key:'relayStocks',label:'个股',interval:10000,pages:[...marketPages,'news'],source:'sxdata_relay',
  valid:p=>records(p.stocks)&&(p.board_estimates==null||records(p.board_estimates))},
 {file:'cloud-news',key:'cloudNews',label:'资讯',interval:30000,pages:['news','sectors','settings'],source:'tencent_news',
  valid:p=>/^\d{4}-\d{2}-\d{2}$/.test(p.trade_date)&&validArticles(p.articles)&&
    (p.recent_articles==null||validArticles(p.recent_articles))&&validDigest(p.news_digest)&&
    (p.previous_digest==null||validDigest(p.previous_digest))},
 {file:'company-announcements',key:'companyAnnouncements',label:'上市公司公告',interval:60000,pages:['news'],source:'tencent_announcements',
  valid:validAnnouncements},
 {file:'daily-market',key:'cloudDaily',label:'行情历史',interval:60000,offset:40000,pages:[...marketPages,'news'],source:'sxdata_daily',
  valid:p=>record(p.bars)&&record(p.stocks)&&Object.values(p.bars).every(bucket=>record(bucket)&&Object.values(bucket).every(bar=>record(bar)&&typeof bar.date==='string'))&&
   (p.global_indices==null||record(p.global_indices)&&Object.entries(p.global_indices).every(([id,row])=>
    globalIndexOrder.includes(id)&&record(row)&&row.id===id&&typeof row.name==='string'&&['HK','US'].includes(row.market)&&
    records(row.history)&&row.history.every(bar=>dateKey(bar.date)&&finite(bar.close)&&bar.close>0)))&&
   (p.global_intraday==null||validGlobalIntraday(p.global_intraday))},
 {file:'cloud-research',key:'cloudResearch',label:'盘后研究',interval:300000,pages:['settings'],source:'tencent_research',
  valid:p=>record(p.entities)&&Object.values(p.entities).every(record)&&validReviewRows(p.daily_review)&&
    ['data_checks','ledger'].every(key=>p[key]==null||records(p[key]))},
];
// Separate keys keep shortened data out of full-history snapshots and ETags.
for(const [from,key,file] of [['cloudDaily','indexDaily','index-market'],['minuteRecovery','indexRecovery','index-recovery']]){
 const source=feeds.find(f=>f.key===from);
 // Global collection starts at :30. Allow the compact projection to publish
 // before revalidation, so a single old response does not cost a full minute.
 feeds.push({...source,key,file,archive:source.file,offset:key==='indexDaily'?45000:source.offset,timeoutMs:6200,pages:['indices']});
}
const newsFeed=feeds.find(feed=>feed.key==='cloudNews');
const dashboardFeed={key:'data',label:'研究概览'};
const pageQuoteFeed={key:'pageQuotes',file:'page-quotes',label:'网页行情',pages:marketPages,
 valid:p=>records(p.market)&&records(p.sectors)&&record(p.intraday)};
// Keep the six-index stream independent of the full industry tape. The
// wide book stays available for a failed or incomplete benchmark response.
const offscreenBoardKeys=new Set(['relayIntraday','thsCatalog','sectorHistory','sectorHot','sectorCatalog',
 'sectorQuotes','boardLiveSummary','sectorReference','cloudDaily']);
let boardNear=false,boardTarget=null,boardObserver,boardHydrated=false,boardWatchTimer=0,boardReady=false;
const observeBoards=()=>typeof window.IntersectionObserver==='function'&&!!window.navigator;
function wideFallback(){
 const task=publications.get('overviewIndexIntraday');
 if(task?.failures)return true;
 const packet=state.overviewIndexIntraday;
 if(!packet)return false;
 const day=state.liveQuotes?.trade_date;
 if(day&&packet.trade_date<day&&!(state.liveQuotes.collector?.session==='closed'&&
      packet.trade_date===priorMainlandSession(day)))return true;
 return mainlandIndexOrder.some(key=>!packet.series?.[key]?.length&&!packet.recovered?.[key]?.length);
}
const chartHistory=()=>state.metric!=='intraday'||Object.values(indexView.modes).includes('daily');
function belowFoldFeed(key){
 // The compact index file supplies the latest two closes and global ticks.
 // A return visit with an open history keeps its regular archive refresh.
 if(key==='cloudDaily'&&(state.cloudDaily||chartHistory()||!overviewCoreFeed({key:'indexDaily'})))return false;
 return state.page==='overview'&&relayOnly&&!state.demo&&offscreenBoardKeys.has(key)&&
  !visibleDirectory()&&observeBoards()&&(!boardNear||window.GuanlanPanels?.coversBoard?.(key))&&
  !(key==='relayIntraday'&&wideFallback());
}
function warmBoards(){
 if(!boardNear||state.page!=='overview'||document.hidden||state.away||state.demo)return;
 if(!boardHydrated){boardHydrated=true;restoreOverviewCache(true);}
 const now=Date.now();
 for(const f of feeds){
  if(!offscreenBoardKeys.has(f.key)||!visiblePublication(f))continue;
  const task=publications.get(f.key);
  if(!state[f.key]||now-(task?.lastStartedAt||0)>=(f.maxAge||f.interval))pollFeed(f,now);
 }
}
function observeIndustryPanel(){
 if(!observeBoards())return;
 if(state.page==='overview'&&relayOnly&&!state.demo&&!state.cloudDaily&&!document.hidden&&
    chartHistory())pollFeed(feeds.find(f=>f.key==='cloudDaily'));
 const target=state.page==='overview'&&relayOnly&&!state.demo&&!state.away&&
   document.querySelector('.market-overview > [data-overview-section="sectors"]')||null;
 if(target===boardTarget)return;
 if(boardTarget)boardObserver?.unobserve(boardTarget);
 boardTarget=target;
 if(!target){boardNear=false;return;}
 if(!boardObserver)boardObserver=new window.IntersectionObserver(entries=>{
  for(const entry of entries){
   if(entry.target!==boardTarget||!entry.target.isConnected||boardNear===entry.isIntersecting)continue;
   boardNear=entry.isIntersecting;
   if(boardNear)warmBoards();
   syncClocks();
  }
 },{rootMargin:'900px 0px'});
 // Startup panels can be momentarily empty. At the top of the page wait for
 // the skeletons to settle, but respect restored scroll and direct navigation.
 if(!boardReady&&!window.scrollY){
  if(!boardWatchTimer)boardWatchTimer=setTimeout(startBoardWatch,2000);
 }else boardObserver.observe(target);
}
function startBoardWatch(){
 if(boardWatchTimer)clearTimeout(boardWatchTimer);
 boardWatchTimer=0;boardReady=true;
 if(boardTarget?.isConnected)boardObserver?.observe(boardTarget);
}

function visiblePublication(spec){
 if(belowFoldFeed(spec.key))return false;
 if(state.page==='indices')return ['liveQuotes','indexDaily','overviewIndexIntraday','indexRecovery','connectedSources'].includes(spec.key)||
  spec.key==='overviewData'&&!currentOpening()&&!state.liveQuotes;
 if(spec.key==='indexDaily')return state.page==='overview'&&!state.cloudDaily&&overviewCoreFeed(spec);
 if(state.page==='valuations')return spec.key==='connectedSources';
 if(state.page==='stocks')return false;
 if(spec===dashboardFeed)return !relayOnly||state.page==='settings'||state.demo;
 if(spec.key==='sectorHistory')return relayOnly&&!state.demo&&state.taxonomy==='sw'&&!usingThsRadar()&&
  (state.page==='sectors'||state.page==='overview'&&state.overviewIndustryView.metric!=='intraday');
 if(spec===trendFeed&&state.page==='overview')return !relayOnly&&!state.demo;
 if(spec===overviewTrendsFeed&&state.page==='trend')return !state.trends;
 if(spec.pages&&!spec.pages.includes(state.page))return false;
 if(spec.key==='marketFundamentals'||spec.key==='chinaBondYields')return relayOnly&&!state.demo&&Boolean(window.GuanlanFundamentals);
 if(spec.key==='etfShareMoves'||spec.key==='dailyFlows')return relayOnly&&!state.demo;
 if(spec.key==='agencyNews')return relayOnly&&!state.demo;
 if(spec.key==='policyWatch')return relayOnly&&!state.demo&&['news','news-policy'].includes(newsPageView.section);
 if(spec===reportIndexFeed)return relayOnly&&!state.demo;
 if(spec===announcementWeekFeed){
  if(!announcementTabVisible())return false;
  const direct=noticeLink();
  return direct?!direct.day:newsPageView.announcementWholeWeek||Boolean(normalizeAnnouncementSearch(newsPageView.announcementQuery));
 }
 if(spec===trendFeed&&state.page==='sectors')return usingThsRadar();
 if(state.page==='news'&&relayOnly&&!state.demo){
  const section=newsPageView.section;
  if(['sectorHot','sectorReference','relayStocks','cloudDaily','liveQuotes'].includes(spec.key))return section==='news-sectors';
  if(spec.key==='companyAnnouncements')return section==='news-announcements';
  if(spec.key==='weekendBrief')return section==='news-summary';
  if(['cloudNews','marketInsights','overviewData'].includes(spec.key))return ['news','news-sectors'].includes(section);
 }
 if(state.page==='sectors'&&spec.key==='cloudNews')return !relayOnly||state.demo;
 return !spec.directory||visibleDirectory()||
  (spec.directory===true&&relayOnly&&!state.demo&&state.page==='sectors'&&!usingThsRadar()&&state.taxonomy==='sse')||
  (spec.directory==='taxonomy'&&relayOnly&&!state.demo&&state.page==='overview')||
  (['ths','taxonomy'].includes(spec.directory)&&usingThsRadar());
}
function cancelHiddenOverviewReads(){
 window.GuanlanFirstRead?.discard();
 if(state.page==='overview'&&!state.away)return;
 for(const task of publications.values())if(task.controller&&(state.away||!visiblePublication(task.spec))){
  task.cancelled=true;
  task.lastStartedAt=0;
  task.controller.abort();
 }
}
function loadVisibleDirectoryFeeds(){
 if(relayOnly&&!state.demo){
  const now=Date.now();
  if(state.page==='overview')restoreOverviewCache();
  if(state.page==='news')restoreNewsDesk();
  if(state.page==='sectors')window.GuanlanValuations?.read?.('/data/workspace-liquidity.json').catch(()=>{});
  if(state.page==='reports')restoreReportCatalog();
  else if(visiblePublication(dashboardFeed)&&(!state.data||now-(publications.get('data')?.lastStartedAt||0)>=300000))refreshDashboard();
  const due=feeds.filter(spec=>{
   const started=publications.get(spec.key)?.lastStartedAt||0;
   return visiblePublication(spec)&&(!state[spec.key]||now-started>=(spec.maxAge||spec.interval));
  });
  if(state.page==='overview')loadOverviewFeeds(due,pollFeed);
  else for(const spec of due)pollFeed(spec,now);
 }
 if(visiblePublication(reportIndexFeed))loadReportPage();
 if(!state.demo&&visiblePublication(trendFeed)&&!state.trends)refreshFeed(trendFeed);
 if(relayOnly&&!state.demo&&visiblePublication(briefFeed)&&!state.trendBrief)refreshFeed(briefFeed);
}
function publicationNotice(){
 const issues=[...publications.values()].filter(item=>item.failures&&visiblePublication(item.spec));
 const sections=state.data?.unavailable_sections;
 if(!issues.length&&!Array.isArray(sections))return null;
 return h('div',{class:'banner',role:'status'},icon('info',15),h('span',{},Array.isArray(sections)?`待更新字段：${sections.join('、')}。`:'',issues.map(({spec})=>
  `${spec.label}暂时读取失败，${state[spec.key]?'保留上次数据':'等待首次成功读取'}`).join('。')));
}
function renderAfterRefresh(changes){
 if(heldControl?.target.isConnected&&heldControl.page===state.page){heldControl.pending=true;return;}
 if(window.GuanlanGlass?.hold?.(document.getElementById('app'),renderAfterRefresh))return;
 if(window.GuanlanGesture?.hold(document.getElementById('app'),renderAfterRefresh))return;
 const focus=document.activeElement;
 if(composingSearch&&focus?.id===composingSearch)return;
 const search=focus?.id&&focus.type==='search'?{id:focus.id,start:focus.selectionStart,end:focus.selectionEnd}:null;
 const industry=state.page==='overview'?document.getElementById('overview-industries'):null;
 const bounds=window.scrollY>0&&industry?.getBoundingClientRect();
 const calendar=state.page==='overview'?document.getElementById('economic-month'):null;
 const calendarBox=window.scrollY>0&&calendar?.closest?.('.economic-calendar')?.getBoundingClientRect();
 const calendarTop=window.scrollY>0&&calendarBox&&calendarBox.top<window.innerHeight*.55&&calendarBox.bottom>0?calendarBox.top:null;
 const calendarFocus=focus?.closest?.('.economic-calendar')?focus.getAttribute('aria-label')||focus.textContent:null;
 // On first paint the short loading view can already show the directory. Only
 // pin it when the reader has actually scrolled into that part of the page.
 const industryTop=window.scrollY>0&&bounds&&bounds.top<window.innerHeight*.55&&bounds.bottom>0?bounds.top:null;
 // A new dispatch may be prepended while a reader is midway through the list.
 // Pin the same visible item instead of keeping the old pixel offset.
 let anchored=null;
 // While the first packets arrive, keep a visible date control under the
 // pointer. Prefer the one closest to the middle of the viewport.
 if(state.page==='overview'&&window.scrollY>0&&!search){
  const center=window.innerHeight/2;
  let distance=center*.8;
  for(const id of ['fundamental-day','bond-yield-year','flow-date','economic-pick']){
   const box=document.getElementById(id)?.getBoundingClientRect?.();
   if(box?.height&&Math.abs(box.top-center)<distance){
    distance=Math.abs(box.top-center);
    anchored={id,top:box.top};
   }
  }
 }
 // A late brief can insert several screens above a reader already in a table.
 // Preserve its visual position, including a search completed through an IME.
 if(state.page==='trend'&&window.scrollY>0){
  for(const id of ['trend-board-table','trend-index-table']){
   const box=document.getElementById(id)?.getBoundingClientRect?.();
   if(box&&box.bottom>30&&box.top<window.innerHeight*.6){
    anchored={id,top:box.top};
    break;
   }
  }
 }
 if(state.page==='news'&&!search&&window.scrollY>0){
  const bar=document.querySelector?.('.topbar')?.getBoundingClientRect?.();
  const top=bar&&bar.top<=0?Math.max(0,bar.bottom):0;
  for(const item of document.querySelectorAll?.('.news-workspace .news-item[id]')||[]){
   const box=item.getBoundingClientRect();
   if(box.top>window.innerHeight*.55)break;
   if(box.bottom>top+20){anchored={id:item.id,top:item.querySelector('header')?.getBoundingClientRect().top??box.top};break;}
  }
 }
 const scroll=search||industry||anchored||calendarTop!==null||state.page==='sectors'||state.page==='trend'?{top:window.scrollY,left:window.scrollX,behavior:'instant'}:null;
 const sectorQuotes=document.getElementById('sector-quote-scroll');
 const quoteScroll=sectorQuotes&&{top:sectorQuotes.scrollTop,left:sectorQuotes.scrollLeft};
 const opened=new Set(Array.from(document.querySelectorAll?.('details[data-reader-key][open]')||[],el=>el.dataset.readerKey));
 if(!(changes instanceof Set&&window.GuanlanPanels?.refresh(changes)))render();
 else observeIndustryPanel();
 const newSectorQuotes=quoteScroll&&document.getElementById('sector-quote-scroll');
 if(newSectorQuotes){
  newSectorQuotes.scrollTop=quoteScroll.top;
  newSectorQuotes.scrollLeft=quoteScroll.left;
 }
 if(opened.size)for(const el of document.querySelectorAll('details[data-reader-key]')){
  if(opened.has(el.dataset.readerKey))el.open=true;
 }
 if(search&&!(search.id==='market-search'&&focus===document.activeElement))restoreSearch(search.id,search.start,search.end);
 if(calendarFocus){
  const match=Array.from(document.querySelectorAll('.economic-event,.economic-nav button,#economic-pick')).find(el=>
   (el.getAttribute('aria-label')||el.textContent)===calendarFocus);
  match?.focus({preventScroll:true});
 }
 if(scroll&&Number.isFinite(scroll.top)){
  // Cached cards above the directory move into the new DOM during a full data refresh.
  if(calendarTop!==null){
   const next=document.getElementById('economic-month')?.closest('.economic-calendar');
   if(next)scroll.top=window.scrollY+next.getBoundingClientRect().top-calendarTop;
  }else if(industryTop!==null){
   const next=document.getElementById('overview-industries');
   if(next)scroll.top=window.scrollY+next.getBoundingClientRect().top-industryTop;
  }
  if(anchored){
   const same=document.getElementById(anchored.id);
   if(same)scroll.top=window.scrollY+(same.querySelector('header')||same).getBoundingClientRect().top-anchored.top;
   if(search?.id==='trend-search'&&focus.value&&scroll.top>window.scrollY)setSearchFloor(scroll.top);
  }
  if(window.scrollY!==scroll.top||window.scrollX!==scroll.left)window.scrollTo(scroll);
 }
}
let activeSeriesRequest;
async function requestSectorSeries(id){
 if(!visibleDirectory()||id!==directoryView.chartCode||!sectorCode.test(id))return;
 const day=chinaDay(new Date());
 let request=activeSeriesRequest;
 if(!request||request.id!==id||request.day!==day)request=activeSeriesRequest={id,day};
 if(request.pending||Date.now()<(request.next||0))return;
 request.pending=true;
 try{
  const response=await fetchPublished(`./data/sector-intraday/${id}.json`,{cache:'no-cache'});
  if(!response.ok)throw responseError(response);
  const payload=await response.json();
  if(payload.schema_version!==1||payload.source!=='sxdata_relay'||payload.id!==id||!Array.isArray(payload.points)||
     (payload.trade_date!==day&&(expectedIndexSession('CN')||payload.trade_date!==priorMainlandSession(day))))
   throw Error('invalid intraday series');
  if(activeSeriesRequest!==request||directoryView.chartCode!==id||!visibleDirectory())return;
  state.sectorSeries=payload;
  request.next=Date.now()+55000;
  if(composingSearch!=='directory-search')renderOverviewIndustries();
 }catch(error){request.next=Math.max(Date.now()+30000,error.retryAt||0);}
 finally{request.pending=false;}
}
// Cache validated public snapshots only. Never store search terms, assistant drafts or private selections.
const deskCacheKeys=new Set(['cloudNews','companyAnnouncements','policyWatch']);
const overviewCacheKeys = new Set([
 'overviewData','overviewMarketTrends','liveQuotes','overviewIndexIntraday','relayIntraday','minuteRecovery','cloudDaily',
 'sectorCatalog','sectorQuotes','thsCatalog','sectorReference','sectorHot','boardLiveSummary','relayStocks',
 'marketReading','weekendBrief','marketFundamentals','chinaBondYields','etfShareMoves','dailyFlows','economicCalendar',
]);
let overviewDatabase, overviewCacheRead=false;
function openOverviewDatabase(){
 if(!overviewDatabase)overviewDatabase=new Promise(resolve=>{
  try{
   const request=window.indexedDB.open('guanlan-public-overview',1);
   request.onupgradeneeded=()=>request.result.createObjectStore('snapshots',{keyPath:'key'});
   request.onsuccess=()=>resolve(request.result);
   request.onerror=request.onblocked=()=>resolve(null);
  }catch{resolve(null);}
 });
 return overviewDatabase;
}
function olderOverviewSnapshot(next,previous){
 if(!previous)return false;
 if(window.GuanlanMarketPulse?.olderFeed?.(next,previous))return true;
 const nextDay=next.trade_date||next.as_of||next.target_session,previousDay=previous.trade_date||previous.as_of||previous.target_session;
 if(dateKey(nextDay)&&dateKey(previousDay)&&nextDay!==previousDay)return nextDay<previousDay;
 const time=p=>Date.parse(p.generated_at||p.collector?.checked_at||p.last_sample||p.updated_at||'');
 if(next.source==='weekend_market_brief'&&time(next)===time(previous))
  return (quoteTime(next.activity?.updated_at)||0)<(quoteTime(previous.activity?.updated_at)||0);
 return time(next)<time(previous);
}
async function saveOverviewSnapshot(spec,packet,startedAt){
 const directory=spec===reportIndexFeed&&state.page==='reports'||deskCacheKeys.has(spec.key)&&state.page==='news';
 if(!relayOnly||state.demo||(!directory&&(state.page!=='overview'||!overviewCacheKeys.has(spec.key))))return;
 try{
  const db=await openOverviewDatabase();
  if(!db)return;
  const store=db.transaction('snapshots','readwrite').objectStore('snapshots');
  const read=store.get(spec.key);
  read.onsuccess=()=>{
   const previous=read.result;
   if(previous&&(previous.startedAt>startedAt||olderOverviewSnapshot(packet,previous.packet)))return;
   store.put({key:spec.key,startedAt,packet});
  };
 }catch{
  // Private browsing and storage limits leave the network path available.
 }
}
// Only the same public packets as the visible tab. Read in parallel with
// revalidation, never store search terms or use an old edition as today's.
const restoringDesk=new Set();
async function restoreNewsDesk(){
 if(state.page!=='news'||state.demo||!relayOnly)return;
 const selected=feeds.filter(spec=>deskCacheKeys.has(spec.key)&&!state[spec.key]&&
   !restoringDesk.has(spec.key)&&visiblePublication(spec));
 if(!selected.length)return;
 selected.forEach(spec=>restoringDesk.add(spec.key));
 try{
  const db=await openOverviewDatabase();
  if(!db)return;
  const snapshots=await new Promise((resolve,reject)=>{
   const tx=db.transaction('snapshots'),store=tx.objectStore('snapshots');
   const reads=selected.map(spec=>store.get(spec.key));
   tx.oncomplete=()=>resolve(reads.map(r=>r.result));
   tx.onerror=tx.onabort=()=>reject(tx.error);
  });
  if(state.demo||state.page!=='news')return;
  const today=chinaDay(new Date());
  let loaded=false;
  selected.forEach((spec,i)=>{
   const {packet,startedAt}=snapshots[i]||{},age=Date.now()-startedAt;
   if(state[spec.key]||!visiblePublication(spec)||packet?.schema_version!==1||
      packet.source!==spec.source||!(age>=0&&age<=(spec.key==='policyWatch'?86400000:900000)))return;
   if(spec.key!=='policyWatch'&&(packet.today||packet.trade_date)!==today)return;
   if(spec.key==='policyWatch'&&(!packet.items?.length||packet.items.some(r=>r.date>today)))return;
   try{if(!spec.valid(packet))return;}catch{return;}
   state[spec.key]=packet;loaded=true;
  });
  if(loaded)renderPublicationChange();
 }catch{
  // Revalidation is already running.
 }
 finally{selected.forEach(spec=>restoringDesk.delete(spec.key));}
}
let restoringReports=false;
async function restoreReportCatalog(){
 if(restoringReports||!relayOnly||state.demo||state.page!=='reports'||state.reportIndex)return;
 restoringReports=true;
 try{
  const db=await openOverviewDatabase();
  if(!db)return;
  const cached=await new Promise((resolve,reject)=>{
   const read=db.transaction('snapshots').objectStore('snapshots').get('reportIndex');
   read.onsuccess=()=>resolve(read.result);
   read.onerror=()=>reject(read.error);
  });
  if(state.demo||state.page!=='reports'||state.reportIndex||!cached)return;
  const {startedAt,packet}=cached,age=Date.now()-startedAt;
  if(!(age>=0&&age<=86400000)||packet?.schema_version!==1||packet.source!==reportIndexFeed.source||
     !reportIndexFeed.valid(packet)||packet.latest>chinaDay(new Date())||!packet.first_page?.length)return;
  state.reportIndex=packet;
  renderPublicationChange();
  loadReportPage();
 }catch{
  // A cache failure never delays the public directory.
 }
 finally{restoringReports=false;}
}
async function restoreOverviewCache(boardOnly=false){
 if(!boardOnly&&overviewCacheRead||!relayOnly||state.demo||state.page!=='overview')return;
 if(!boardOnly)overviewCacheRead=true;
 try{
  const db=await openOverviewDatabase();
  if(!db)return;
  async function hydrate(specs){
   const packets=await new Promise((resolve,reject)=>{
    const transaction=db.transaction('snapshots'),store=transaction.objectStore('snapshots');
    const reads=specs.map(spec=>store.get(spec.key));
    transaction.oncomplete=()=>resolve(reads.map(read=>read.result?.packet));
    transaction.onerror=transaction.onabort=()=>reject(transaction.error);
   });
   if(state.demo||state.page!=='overview'){if(boardOnly)boardHydrated=false;else overviewCacheRead=false;return false;}
   specs.forEach((spec,index)=>{
    const packet=packets[index];
    if(state[spec.key]||packet?.schema_version!==1)return;
    if(spec.key==='economicCalendar'&&packet.month&&packet.month!==(economicView.month||chinaDay(new Date()).slice(0,7)))return;
    try{if(spec.source&&packet.source!==spec.source||!spec.valid(packet))return;}catch{return;}
    state[spec.key]=packet;
    renderPublicationChange(spec.key);
   });
   return true;
  }
  const available=feeds.filter(spec=>overviewCacheKeys.has(spec.key)&&
    (!boardOnly||offscreenBoardKeys.has(spec.key))&&!belowFoldFeed(spec.key));
  if(await hydrate(available.filter(overviewCoreFeed)))await hydrate(available.filter(spec=>!overviewCoreFeed(spec)));
 }catch{
  // An empty, blocked or unavailable cache never delays initial fetches.
 }
}
let overviewRefreshTimer=null,needsPaint=false;
const changedPanels=new Set();
function renderPublicationChange(key){
 if(document.hidden){needsPaint=true;return;}
 if(key==='connectedSources'&&!state.demo&&state.page!=='settings'){
  const sources=connectedSources(state.connectedSources,state.liveQuotes);
  if(updateSourceBadges({sources})){
   if(state.page==='news'&&typeof refreshNewsSources==='function')refreshNewsSources(sources);
   return;
  }
 }
 if(state.page==='indices'&&indexPanel?.isConnected){
  const d=data();
  if(key!=='connectedSources'||indexPanel.contains(document.activeElement)){indicesPage(d);return;}
 }
 if(state.page==='news'&&typeof scheduleNewsPaint==='function'&&document.querySelector?.('#main .news-workspace')){
  scheduleNewsPaint();return;
 }
 if(state.page!=='overview'){renderAfterRefresh();return;}
 changedPanels.add(key);
 if(overviewRefreshTimer!==null)return;
 // Packets are already in state. Let momentum scrolling finish before
 // replacing the page, without rearming a timer on each wheel event or
 // allowing a continuous scroll to postpone quotes indefinitely.
 const deadline=performance.now()+3000;
 // Give the incremental renderer one trip to the server when there is
 // already a dated opening chart on screen. Never wait on an optional
 // download for a first quote, a retry or a hidden document.
 const burst=panelLoading&&currentOpening()&&document.querySelector?.('#overview-trend svg')?performance.now()+128:0;
 overviewRefreshTimer=setTimeout(function paint(){
  overviewRefreshTimer=null;
  if(document.hidden){needsPaint=true;changedPanels.clear();return;}
  if(state.page!=='overview'){changedPanels.clear();return;}
  if(document.getElementById('index-rail')?.deferUntil>Date.now()){
   overviewRefreshTimer=setTimeout(paint,80);
   return;
  }
  const delay=Math.min(Math.max(overviewScrollUntil,panelLoading?burst:0),deadline)-performance.now();
  if(delay>0){
   overviewRefreshTimer=setTimeout(paint,Math.ceil(delay));
   return;
  }
  const changed=new Set(changedPanels);
  changedPanels.clear();
  renderAfterRefresh(changed);
 },!key||/^(?:liveQuotes|indexDaily|overviewIndexIntraday|panels)$/.test(key)?16:72);
}
// A month packet is complete for Beijing time only. A user paging away
// while it is in flight must receive the full archive in that same refresh.
async function readEconomicCalendar(spec,task,get){
 const month=chinaDay(new Date()).slice(0,7);
 const needsArchive=()=>Boolean(economicView.month&&economicView.month!==month||
     state.economicCalendar&&!state.economicCalendar.month);
 async function read(file,compact){
  const response=await get(file,45000);
  if(!response.ok)throw responseError(response);
  const tag=response.headers.get('ETag'),version=tag?file+'@'+tag:null;
  if(version&&state.economicCalendar?.version===version&&(!compact||state.economicCalendar.month===month))return null;
  const packet=await response.json();
  if(packet?.schema_version!==1||packet.source!==spec.source||!spec.valid(packet)||
     (compact?packet.month!==month:packet.month!=null))throw Error('invalid calendar');
  const prior=state.economicCalendar;
  if(quoteTime(packet.updated_at)!=null&&quoteTime(prior?.updated_at)>quoteTime(packet.updated_at)){
   if(!compact&&prior.month)throw Error('calendar archive not current');
   return null;
  }
  return {...packet,version};
 }
 if(!needsArchive()){
  try{
   const short=await read('economic-calendar-current',true);
   if(task.cancelled||!needsArchive())return short;
  }catch(error){
   if(task.cancelled||error.retryAt||task.controller?.signal.aborted||error.name==='TimeoutError')throw error;
  }
 }
 return read(spec.file,false);
}
async function updatePublication(spec,read){
 if(state.away)return;
 let task=publications.get(spec.key);
 if(!task){task={spec,pending:false,failures:0,retryAt:0};publications.set(spec.key,task);}
 if(task.pending||Date.now()<task.retryAt)return;
 task.pending=true;
 task.lastStartedAt=Date.now();
 const failures=task.failures;
 let value,previous;
 try{
  value=await read(task);
  if(task.cancelled)return;
  if(value){
   previous=state[spec.key];task.previous=previous;state[spec.key]=value;
  }
  task.failures=0;task.retryAt=0;
  if(spec===dashboardFeed||spec===overviewDashboardFeed)state.loading=false;
  if(spec.key==='agencyNews'){
   if(!document.hidden&&visiblePublication(spec))agencyRibbon.update();
   return;
  }
  const minutes=spec.key==='cloudDaily'&&value&&value.bars===previous?.bars;
  // A board read started near the viewport stays valid even if a fast
  // scroll hides the panel before it lands. Paint it once and stop polling.
  if(!state.demo&&(value||failures)&&(visiblePublication(spec)||state.page==='overview'&&offscreenBoardKeys.has(spec.key))){
   const key=minutes&&!failures&&state.page==='overview'
    ?window.GuanlanPanels?.minutePaint?.(value,previous)??'indexDaily':spec.key;
   if(key)renderPublicationChange(key);
  }
  if(value&&!minutes&&state[spec.key]===value)saveOverviewSnapshot(spec,value,task.lastStartedAt);
  if(value&&spec.key==='companyAnnouncements'&&visiblePublication(announcementWeekFeed)&&
     state.announcementWeek?.week_start!==value.week_start)refreshFeed(announcementWeekFeed);
  if(value&&spec===reportIndexFeed&&visiblePublication(spec))loadReportPage();
 }catch(error){
  if(task.cancelled)return;
  if(value&&state[spec.key]===value)state[spec.key]=previous;
  task.failures=failures+1;
  const delay=Math.min(300000,15000*2**Math.min(5,failures));
  task.retryAt=Math.max(Date.now()+delay,error.retryAt||0);
  if(spec===dashboardFeed||spec===overviewDashboardFeed)state.loading=false;
  // Even the very last response can fail. Do not wait for another paint.
  if(spec.key==='indexDaily'&&state.page==='overview'&&observeBoards()&&!state.cloudDaily&&!document.hidden&&!error.retryAt)
   pollFeed(feeds.find(f=>f.key==='cloudDaily'));
  if(!failures&&!state.demo&&visiblePublication(spec)){
   if(spec.key==='agencyNews')agencyRibbon.update();else renderPublicationChange();
  }
 }finally{
  task.pending=false;
  task.controller=null;
  const failedLight=!task.cancelled&&spec.key==='overviewIndexIntraday'&&state.page==='overview'&&!document.hidden&&!state.away&&wideFallback();
  task.cancelled=false;
  if(failedLight)pollFeed(feeds.find(f=>f.key==='relayIntraday'));
 }
}
function refreshFeed(spec,regular){
 return updatePublication(spec,async task=>{
  const overview=relayOnly&&state.page==='overview';
  const options={cache:'no-cache'};
  if(state.page==='news'&&deskCacheKeys.has(spec.key))options.priority='high';
  if(overview)options.priority=overviewCoreFeed(spec)?'high':['marketReading','weekendBrief'].includes(spec.key)?'auto':'low';
  if(overview||state.page==='indices')task.controller=new AbortController();
  const get=(file,timeout=spec.timeoutMs??(overview||deskCacheKeys.has(spec.key)?45000:undefined))=>fetchPublished('./data/'+file+'.json',options,timeout,task.controller);
  if(spec.key==='economicCalendar')return readEconomicCalendar(spec,task,get);
  const opening=window.GuanlanFirstRead?.take(spec.file,task.controller);
  const measure=regular===true&&!opening&&!task.failures&&window.GuanlanArrival?.start(spec.key);
  if(spec.key==='cloudDaily'){
   if(overview&&regular===true&&!opening&&!task.failures){
    const update=await window.GuanlanPanels?.marketMinutes?.(spec,task,get,measure);
    if(update!==undefined)return update;
   }
   task.minuteTag=null;
   task.archiveAt=task.lastStartedAt;
  }
  let response,version,next;
  async function decode(request){
   response=await request;
   if(!response&&!task.cancelled&&!spec.archive)response=await get(spec.file);
   if(spec.fallback&&response?.status===404)response=await get(spec.fallback);
   if(!response?.ok)throw response?responseError(response):Error('interrupted');
   version=response.headers.get('ETag');
   if(version&&version===state[spec.key]?.version)return false;
   next=await response.json();
   if(next?.schema_version!==1||(spec.source&&next.source!==spec.source)||!spec.valid(next))throw Error('invalid publication');
   if(overview&&spec.key==='indexDaily'&&mainlandIndexOrder.some(id=>!next.bars[id]?.[next.trade_date]))throw Error('missing close');
   return true;
  }
  try{
   if(!await decode(opening||get(spec.file)))return null;
  }catch(error){
   // On overview the normal full-history queue already owns this request.
   if(!spec.archive||overview||task.cancelled||state.page!=='indices'||error.retryAt)throw error;
   if(!await decode(get(spec.archive,18000)))return null;
  }
  const previous=state[spec.key];
  if((overviewCacheKeys.has(spec.key)||deskCacheKeys.has(spec.key))&&olderOverviewSnapshot(next,previous))return null;
  if(next.trade_date&&previous?.trade_date&&next.trade_date<previous.trade_date)return null;
  if(['etfShareMoves','chinaBondYields'].includes(spec.key)&&previous?.as_of>next.as_of)return null;
  if((spec===trendFeed||spec.key==='agencyNews')&&previous?.generated_at>next.generated_at)return null;
  if(['minuteRecovery','indexRecovery','sectorQuotes','sectorReference'].includes(spec.key)&&previous?.trade_date===next.trade_date&&quoteTime(next.generated_at)<quoteTime(previous.generated_at))return null;
  if(['sectorCatalog','thsCatalog'].includes(spec.key)&&previous?.as_of>next.as_of)return null;
  if(spec.key==='sectorHot'&&previous?.trade_date===next.trade_date&&snapshotTime(next)<snapshotTime(previous))return null;
  if(spec.key==='cloudNews')next.news_digest=retainDayDigest(next.news_digest,previous?.news_digest,next.trade_date);
  if(spec.key==='liveQuotes'&&quoteSnapshotStamp(next)<=quoteSnapshotStamp(previous))return null;
  let packet={...next,version};
  if(spec.key==='indexDaily'||spec.key==='cloudDaily'){
   packet.arrived=task.lastStartedAt;
   packet=newerSessions(packet,previous);
  }
  if(measure&&!task.cancelled)measure(response,packet);
  if(regular===true&&typeof digestFollowup==='function'&&(spec===newsFeed||spec.key==='companyAnnouncements')){
   const ms=digestFollowup(spec,packet,previous),section=newsPageView.section;
   if(ms){
    // Only revalidate the same static file. A slow summary can miss the first check.
    let remaining=spec===newsFeed?3:2;
    const deadline=Date.now()+95000;
    const active=()=>state[spec.key]===packet&&state.page==='news'&&newsPageView.section===section&&
     Date.now()<deadline&&packet.trade_date===chinaDay(new Date())&&!task.failures;
    const check=()=>poll(async()=>{
     if(!active()||task.pending||task.retryAt>Date.now())return;
     await pollFeed(spec);
     if(--remaining&&active())setTimeout(check,spec.interval);
    });
    setTimeout(check,ms);
   }
  }
  return packet;
 });
}
function refreshDashboard(){
 return updatePublication(dashboardFeed,async()=>{
  const result=await requestSnapshot(fetchPublished,null,state.data);
  if(state.data?.generated_at&&result.generated_at&&result.generated_at<state.data.generated_at)return null;
  return {...baseData(),...result};
 });
}
function overviewCoreFeed(spec){
 if(spec.key==='liveQuotes')return true;
 const overseas=indexView.region==='foreign'||globalIndexOrder.includes(indexView.selected[indexView.region]);
 const first=!state.cloudDaily&&!publications.get('indexDaily')?.failures;
 if(overseas)return spec.key===(first?'indexDaily':'cloudDaily');
 // The opening rail also contains HK indices. Start their small view before
 // large offscreen archives, and leave constrained connections on one read.
 if(spec.key==='indexDaily')return first&&!window.navigator?.connection?.saveData&&
   !/2g/.test(window.navigator?.connection?.effectiveType);
 return spec.key==='overviewIndexIntraday'||spec.key==='minuteRecovery';
}
const overviewNextKeys=['marketReading','agencyNews','weekendBrief','economicCalendar','cloudDaily','marketFundamentals','relayStocks','overviewData',
 'dailyFlows','chinaBondYields','etfShareMoves','relayIntraday','minuteRecovery','sectorHot','thsCatalog'];
let overviewCoreReady=Promise.resolve();
async function loadOverviewFeeds(specs,read=refreshFeed){
 if(initialCards?.size){
  specs=specs.filter(spec=>!initialCards.has(spec.key));
  initialCards.clear();
 }
 const startedAt=Date.now();
 const first=Promise.all(specs.filter(overviewCoreFeed).map(spec=>read(spec)));
 const deferred=specs.filter(spec=>!overviewCoreFeed(spec));
 const later=[
  ...overviewNextKeys.flatMap(key=>deferred.filter(spec=>spec.key===key)),
  ...deferred.filter(spec=>!overviewNextKeys.includes(spec.key)),
 ];
 // Limit head-of-line blocking when a quote feed is slow or unavailable.
 let timeout;
 overviewCoreReady=Promise.race([first,new Promise(resolve=>{timeout=setTimeout(resolve,4200);})]);
 async function readNext(){
  while(later.length&&state.page==='overview'&&!state.demo&&!state.away){
   if(document.hidden){
    await new Promise(resolve=>document.addEventListener('visibilitychange',resolve,{once:true}));
    continue;
   }
   if(marketSearch?.reading){await marketSearch.reading;continue;}
   const spec=later.shift();
   if(visiblePublication(spec)&&!(publications.get(spec.key)?.lastStartedAt>startedAt))await read(spec);
  }
 }
 // A validated opening chart lets one summary reader run even if a minute file stalls.
 const opening=currentOpening();
 const withPreview=opening&&indexView.region==='china'&&
  (opening.intraday?.series?.sh000001?.length||opening.recovery?.previous_session?.series?.sh000001?.length);
 const previewRead=withPreview?readNext():null;
 await overviewCoreReady;
 clearTimeout(timeout);
 await Promise.all([first,previewRead||readNext(),readNext(),readNext()]);
}
function refresh(includeFeeds=true){
 if(state.page==='valuations'){
  if(!valuationPanel?.isConnected)render();
  else if(includeFeeds)window.GuanlanUpdateScreen?.(true);
  if(relayOnly&&includeFeeds)return refreshFeed(feeds.find(f=>f.key==='connectedSources'));
  return;
 }
 if(state.page==='indices'&&includeFeeds)window.GuanlanIndices?.refresh();
 if(state.page==='stocks'){
  if(!stockPanel?.isConnected){render();return;}
  return includeFeeds?window.GuanlanDirectory?.refresh():undefined;
 }
 if(state.page==='funds'){
  if(!document.getElementById('main')){render();return;}
  return includeFeeds?mountFundsPage(true):undefined;
 }
 const overviewOnly=relayOnly&&!state.demo&&state.page==='overview';
 if(state.loading&&!publications.has(overviewOnly?'overviewData':'data'))render();
 const jobs=visiblePublication(dashboardFeed)?[refreshDashboard()]:[];
 if(relayOnly&&includeFeeds){
  const visible=feeds.filter(visiblePublication);
  if(overviewOnly)jobs.push(loadOverviewFeeds(visible));
  else jobs.push(...visible.map(refreshFeed));
 }
 if(!relayOnly)jobs.push(refreshFeed(pageQuoteFeed));
 if(includeFeeds&&!state.demo&&visiblePublication(trendFeed))jobs.push(refreshFeed(trendFeed));
 if(includeFeeds&&relayOnly&&!state.demo&&visiblePublication(briefFeed))jobs.push(refreshFeed(briefFeed));
 return Promise.all(jobs);
}
function pageFromHash(){
 const hash=location.hash.slice(1)||'overview';
 const fundKind=Object.keys(fundSections).find(kind=>fundSections[kind].hash===hash);
 if(fundKind){fundView.kind=fundKind;return 'funds';}
 if(hash==='review'||newsSections.some(([key])=>key===hash)){
  newsPageView.section=hash==='review'?'news':hash;
  return 'news';
 }
 return hash==='forecast'?'trend':hash;
}
window.addEventListener('guanlan:save-view',e=>{
 if(!e.detail)return;
 if(state.page==='overview')e.detail.index={region:indexView.region,selected:{...indexView.selected},modes:{...indexView.modes},range:indexView.range,fundamentals:indexView.fundamentals};
 if(state.page==='sectors')e.detail.board={radar:{...radarView},taxonomy:state.taxonomy,selected:state.selected,search:state.search,group:state.group,sort:state.sort};
 if(state.page==='trend'){
  e.detail.trend={...trendView,query:trendView.query.slice(0,80),
   readers:Array.from(document.querySelectorAll('.trend-room details[data-reader-key][open]'),el=>el.dataset.readerKey)};
 }
 if(state.page==='reports')e.detail.reports=reportLibrary?.reading?.();
 if(state.page==='news')e.detail.quickPage=newsPageView.quickPage;
});
function restoredTrend(saved){
 const sorts={};
 for(const scope of ['market','boards','leaders']){
  const v=saved.sorts?.[scope];
  if(trendWindows.includes(v?.window)&&[1,-1].includes(v.direction))sorts[scope]={window:v.window,direction:v.direction};
 }
 return {sorts,window:trendWindows.includes(saved.window)?saved.window:10,
  group:['sw','exchange','ths'].includes(saved.group)?saved.group:'sw',
  filter:['all','pending',...Object.keys(trendStates)].includes(saved.filter)?saved.filter:'all',
  query:typeof saved.query==='string'?saved.query.slice(0,80):'',
  page:Number.isSafeInteger(saved.page)&&saved.page>=0?saved.page:0,
  expanded:typeof saved.expanded==='string'&&/^\d{6}(?:\.(?:SH|SZ|SI)|R?\.TI)$/.test(saved.expanded)?saved.expanded:null};
}
function restoreWorkbench(next){
 pendingTrendReaders=null;
 const saved=window.GuanlanNavigation?.reading?.();
 if(!saved||saved.route!==location.pathname+location.search+location.hash)return;
 if(next==='overview'&&saved.index)Object.assign(indexView,saved.index);
 if(next==='sectors'&&saved.board){const {radar,...prior}=saved.board;Object.assign(state,prior);if(radar)Object.assign(radarView,radar);}
 if(next==='trend'&&record(saved.trend)){
  Object.assign(trendView,restoredTrend(saved.trend));
  const readers=saved.trend.readers;
  if(Array.isArray(readers)&&readers.length)pendingTrendReaders=new Set(readers.slice(0,48));
 }
 if(next==='news'&&saved.quickPage)newsPageView.quickPage=saved.quickPage;
}
const hash=pageFromHash();restoreWorkbench(hash);if(pages.some(x=>x[0]===hash))state.page=hash;
window.matchMedia?.('(max-width: 820px)')?.addEventListener?.('change',()=>{
 if(state.page==='news')renderAfterRefresh();
});
window.matchMedia?.('(max-width: 560px)')?.addEventListener?.('change',()=>{
 if(['overview','sectors'].includes(state.page))renderPublicationChange();
});
window.addEventListener('guanlan:fundamentals-ready',()=>{
 if(!relayOnly||state.demo||state.page!=='overview')return;
 renderPublicationChange('metrics');
 overviewCoreReady.then(()=>{
  for(const feed of feeds)if(feed.key==='marketFundamentals'||feed.key==='chinaBondYields')pollFeed(feed);
 });
});
window.addEventListener('guanlan:workspace',()=>{
 clearWatch();
 document.querySelector('.personal-watch')?.remove();
 if(state.page==='overview'&&document.querySelector('.market-overview'))renderAfterRefresh();
});
// An aborted overview request must not release another batch into a departing document.
window.GuanlanLeaving=()=>state.away;
window.GuanlanPauseOverview=()=>{
 state.away=true;cancelHiddenOverviewReads();
 return ()=>{state.away=false;};
};
// WebKit cancels pending fetches before pagehide. Stop the overview queue
// at link activation so a cancelled transfer cannot start the next batch.
let resuming;
window.addEventListener('click',e=>{
 if(e.defaultPrevented||e.button||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||state.away)return;
 const a=e.target.closest?.('a[href]');
 if(!a||a.target&&a.target!=='_self'||a.hasAttribute('download')||a.origin!==location.origin||
    a.pathname===location.pathname&&a.search===location.search)return;
 const resume=window.GuanlanPauseOverview();
 resuming=setTimeout(()=>{if(state.away){resume();refresh();}},4000);
});
window.addEventListener('pagehide',()=>{
 clearTimeout(resuming);
 window.GuanlanPauseOverview();syncClocks();clearWatch();document.querySelector('.personal-watch')?.remove();
});
window.addEventListener('pageshow',e=>{
 state.away=false;
 if(e.persisted){observeIndustryPanel();syncClocks();if(state.page==='overview')refresh();}
});
// Share each publication cadence. Leaving the tab cancels the timers,
// not just their requests. Resume through the existing freshness checks.
const clocks=new Map(),offsetClocks=[];
function every(ms,run,active=()=>true){
 if(!clocks.has(ms))clocks.set(ms,[]);
 clocks.get(ms).push({run,active});
}
function syncClocks(){
 const visible=!document.hidden&&!state.away;
 for(const [ms,tasks] of clocks){
  const live=visible&&tasks.some(t=>t.active());
  if(ms===10000&&tasks.timer&&tasks.page!==state.page){
   clearInterval(tasks.timer);tasks.timer=0;
  }
  if(live&&!tasks.timer){
   const arm=()=>{
    const now=Date.now(),slow=ms===10000&&quietSpan(now,61000);
    tasks.page=state.page;
    tasks.timer=setInterval(()=>{
     if(ms===10000){
      clearInterval(tasks.timer);tasks.timer=0;
      if(document.hidden||state.away)return;
      if(tasks.some(t=>t.active()))arm();
     }
     for(const t of tasks)if(t.active())t.run();
    },slow?60100-now%60000:ms);
   };
   arm();
  }
  if(!live&&tasks.timer){clearInterval(tasks.timer);tasks.timer=0;}
 }
 for(const job of offsetClocks){
  if(visible&&state.preferences.autoRefresh&&!state.demo&&visiblePublication(job.feed))job.start();
  else {clearTimeout(job.timer);job.timer=0;}
 }
}
function publicationDelay(feed,jitter,now,recheck){
 const delay=feed.interval-(now-feed.offset-jitter)%feed.interval;
 if(!recheck)return delay;
 const previous=publications.get(feed.key)?.lastStartedAt||0;
 if(feed.source==='sxdata_relay'&&previous<=now&&previous+300000>now+delay&&quietSpan(now,300000)){
  return delay+Math.ceil((previous+300000-now-delay)/feed.interval)*feed.interval;
 }
 const start=now-(now-feed.offset)%feed.interval;
 // A manual read just before publication can suppress the scheduled check.
 // Retry once at the end of its 5-second cooldown, not a minute later.
 return previous<start&&now-previous<5000?Math.min(delay,previous+5000-now):delay;
}
const indexJitter=Date.now()%800;
function offsetClock(feed){
 const jitter=feed.source==='sxdata_relay'?indexJitter:Date.now()%4000;
 const job={feed,start(recheck=false){
  if(job.timer)return;
  const delay=publicationDelay(feed,jitter,Date.now(),recheck);
  job.timer=setTimeout(()=>{
   job.timer=0;
   if(document.hidden||state.away||!visiblePublication(feed))return;
   poll(()=>scheduledFeed(feed));
   job.start(true);
  },delay);
 }};
 offsetClocks.push(job);
}
every(900000,()=>poll(()=>window.GuanlanRefreshHoldings?.()),()=>state.preferences.autoRefresh&&state.page==='news'&&newsPageView.section==='news-holdings');
every(30000,refreshWatch,()=>state.page==='overview'&&!!window.GuanlanFavorites?.workspace?.()?.watch_count);
window.addEventListener('guanlan:favorites',()=>{
 if(state.page==='sectors'&&state.group==='我的收藏')render();
});
function renderLocationPage(){
 const next=pageFromHash();
 if(!pages.some(x=>x[0]===next))return;
 if(next==='overview')selectLinkedIndex(new URLSearchParams(location.search).get('index'));
 restoreWorkbench(next);state.page=next;cancelHiddenOverviewReads();render();loadVisibleDirectoryFeeds();
 if(relayOnly&&next==='news')poll(()=>refreshFeed(newsFeed));
}
window.addEventListener('hashchange',renderLocationPage);
window.addEventListener('popstate',()=>{
 // A history entry changing both the query and hash may omit hashchange.
 const before=fundView.active, hash=location.hash.slice(1);
 if(hash==='valuations'&&state.page===hash){window.GuanlanUpdateScreen?.();return;}
 if(!before&&state.page!==hash&&(state.page==='valuations'||['indices','overview','valuations'].includes(hash))){
  setTimeout(()=>{if(state.page!==hash&&location.hash.slice(1)===hash)renderLocationPage();},0);
  return;
 }
 if(hash===fundSections[before]?.hash||(!before&&!Object.values(fundSections).some(s=>s.hash===hash)))return;
 setTimeout(()=>{if(fundView.active===before&&location.hash.slice(1)===hash)renderLocationPage();},0);
});
// A quiet snapshot must cover the entire proposed delay. Session changes
// (including a return from a holiday) take precedence over timer coalescing.
function quietSpan(now,span){
 if(state.page!=='overview'||!quietQuoteSession(state.liveQuotes,now)||
    !quietQuoteSession(state.liveQuotes,now+span))return false;
 const t=new Date(now+28800000),hour=t.getUTCHours();
 return hour<8||hour>=16||t.getUTCDay()%6===0||mainlandClosed(t.toISOString().slice(0,10));
}
function orderCheckDelay(next,now=Date.now()){
 // The last read may still be pending, or the open-market 14s cooldown
 // may already apply. Never put either case on the long schedule.
 if(!Number.isFinite(next)||next<=now+15000)return 15000;
 const wall=(now+28800000)%86400000;
 if(((wall>=34200000&&wall<41640000)||(wall>=46800000&&wall<54420000))&&expectedIndexSession('CN',now))return 15000;
 const boundary=wall<34200000?34200000:wall<46800000?46800000:86400000;
 return Math.max(250,Math.min(240000,next-now+25,boundary-wall+25));
}
function quietQuoteSession(quote,now){
 if(!quote?.trade_date)return false;
 const beijing=new Date(now+8*3600000),day=beijing.toISOString().slice(0,10);
 const minute=beijing.getUTCHours()*60+beijing.getUTCMinutes(),phase=quote.collector?.session;
 // Last close may remain the latest valid packet over a holiday. Stop
 // throttling before auction day without waiting for that file to change.
 if(quote.trade_date!==day)return quote.trade_date<day&&
   (minute<535||beijing.getUTCDay()%6===0||mainlandClosed(day));
 if(phase==='closed')return true;
 if(['pre_open','opening_auction','auction_complete'].includes(phase))return minute<570;
 if(phase==='midday_break')return minute>=692&&minute<780;
 return phase==='post_close'&&minute>=902;
}
function pollFeed(feed,now=Date.now(),regular){
 if(!visiblePublication(feed))return;
 const task=publications.get(feed.key);
 if(feed.maxAge&&state[feed.key]&&!task?.failures&&now-(task?.lastStartedAt??-Infinity)<feed.maxAge)return;
 if((feed.key==='marketReading'&&state.marketReading?.status==='closed'||
     feed.key==='minuteRecovery'&&state.minuteRecovery?.coverage?.missing_symbol_minutes===0)&&
    !task?.failures&&now>=task?.lastStartedAt&&now-task.lastStartedAt<300000&&
    state[feed.key].trade_date===chinaDay(new Date(now))&&quietSpan(now,300000))return;
 // Completed samples may still be repaired during a break. Read once per
 // minute then, retaining the regular cadence on failure or session change.
 if(feed.key==='boardLiveSummary'&&state.boardLiveSummary&&!task?.failures&&
    now-(task?.lastStartedAt??-Infinity)<60000&&quietQuoteSession(state.liveQuotes,now))return;
 if(feed.source==='sxdata_relay'&&quietQuoteSession(state.liveQuotes,now)){
  const pending=feed.key==='relayStocks'&&state.liveQuotes.collector?.session==='post_close'&&
    !state.relayStocks?.market_pulse?.settled&&new Date(now+8*3600000).getUTCHours()===15;
  if(now-(task?.lastStartedAt??-Infinity)<(pending?30000:300000))return;
 }
 return refreshFeed(feed,regular);
}
function poll(action){if(state.preferences.autoRefresh&&!state.demo&&!document.hidden)action();}
every(relayOnly?300000:60000,()=>poll(()=>refresh(false)),()=>!relayOnly||state.page==='settings');
function checkOverviewSession(){
 if(state.page==='overview'&&!state.demo&&!document.hidden&&overviewSessionKey()!==overviewIndexSessions)renderPublicationChange();
}
if(relayOnly)every(10000,checkOverviewSession,()=>state.page==='overview');
function schedulePublication(feed){
 if(feed.offset)offsetClock(feed);
 else every(feed.interval,()=>poll(()=>scheduledFeed(feed)),()=>state.preferences.autoRefresh&&!state.demo&&visiblePublication(feed));
}
for(const feed of relayOnly?[trendFeed,briefFeed]:[trendFeed])schedulePublication(feed);
// Check once per publication window. Keep quote and chart clocks aligned
// within each tab, with a small spread across visitors.
function scheduledFeed(feed,now=Date.now()){
 if(feed.offset){
  const prev=publications.get(feed.key)?.lastStartedAt||0;
  const start=now-(now-feed.offset)%feed.interval;
  if(prev<=now&&(prev>=start||now-prev<5000))return;
 }
 return pollFeed(feed,now,true);
}
if(relayOnly)for(const feed of feeds)schedulePublication(feed);
if(relayOnly)document.addEventListener?.('visibilitychange',()=>{
 checkOverviewSession();
 poll(()=>{
  if(state.page==='news'&&newsPageView.section==='news-holdings')window.GuanlanRefreshHoldings?.();
  if(visiblePublication(newsFeed))pollFeed(newsFeed);
  if(visiblePublication(reportIndexFeed)&&Date.now()-(publications.get('reportIndex')?.lastStartedAt||0)>=reportIndexFeed.interval)pollFeed(reportIndexFeed);
  for(const feed of feeds)if(['liveQuotes','relayStocks','overviewIndexIntraday','relayIntraday','cloudDaily','indexDaily','indexRecovery','marketFundamentals'].includes(feed.key)&&visiblePublication(feed))pollFeed(feed);
 });
});
if(relayOnly)every(45000,()=>poll(loadVisibleAnnouncementAnalyses),announcementTabVisible);
if(relayOnly)every(60000,()=>poll(()=>requestSectorSeries(directoryView.chartCode)),visibleDirectory);
syncClocks();
document.addEventListener('visibilitychange',()=>{
 syncClocks();
 if(document.hidden)return;
 if(needsPaint){needsPaint=false;renderPublicationChange();}
 if(boardNear&&state.preferences.autoRefresh)warmBoards();
 refreshWatch();
});
// Delivery samples start with scheduled refreshes, never with first paint.
if(window.top===window&&window.navigator&&!navigator.webdriver&&navigator.doNotTrack!=='1'&&
 !navigator.globalPrivacyControl&&!document.hidden&&['https://mystockmarket.online','https://www.mystockmarket.online'].includes(location.origin)){
 setTimeout(()=>import('/delivery-time.js?v=e998f8e297abb629').catch(()=>{}),1800);
}
state.opening=readOpeningSnapshot();
initialCards=hydrateOpeningCards();
if(state.page!=='overview')initialCards.clear();
// Only the three public, dated snapshots are available to the local lookup.
window.GuanlanSnapshot=()=>relayOnly&&!state.demo?{opening:state.opening,etf:state.etfShareMoves,
  fundamentals:state.marketFundamentals}:null;
restoreOverviewCache();
restoreNewsDesk();
restoreReportCatalog();
refresh();

window.GuanlanAnalyticsConfig=fetch('./data/analytics.json',{cache:'no-store',priority:'low'}).then(r=>r.ok?r.json():{}).catch(()=>({}));
window.GuanlanAnalyticsConfig.then(cfg=>{state.analytics=cfg; if(state.page==='analytics')render();}).catch(()=>{});
