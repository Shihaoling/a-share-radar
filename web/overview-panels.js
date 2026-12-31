function heatmap(d,limit=12,comparison=sectorComparison(d.sectors),selectedId=state.overviewSelected){
 const today=chinaDay(new Date());
 return h('div',{class:'heatmap'},comparison.rows.slice(0,limit).map(({sector:sec,q,signal})=>{
  const ths=sec.taxonomy==='THS',rank=sec.ranking,reference=sec.reference;
  const comparable=Boolean(comparison.day&&q.day===comparison.day&&finite(q.value));
  const closed=ths&&reference?.quote_date===today&&finite(reference.change_pct);
  const hot=!closed&&rank;
  const sampled=ths&&!closed?boardSample(sec.id,today):null;
  const value=ths?q.value:comparable?q.value:null;
  const price=q.price;
  const stamp=q.estimate?sec.intraday_estimate?.quote_timestamp:q.quote?.as_of;
  const time=quoteTime(stamp,q.quote?.daily&&!q.estimate);
  const when=ths&&q.label?q.label:sampled?'成分等权 '+chinaClock.format(quoteTime(sampled.quote_at)):ths?(hot?'热榜 '+snapshotTime(state.sectorHot):reference?reference.quote_date+' 收盘':'待更新'):
   !q.day?'待更新':q.quote?.daily&&!q.estimate?q.day.slice(5)+' 收盘':q.day!==today?`${q.day} 参考`:time===null?'时点待确认':q.day.slice(5)+' '+chinaClock.format(time);
  const basis=sampled?'':q.estimate?estimateLabel(sec.intraday_estimate):q.proxy?'ETF代理':'';
  const selected=selectedId===sec.id;
  const category=window.GuanlanIndustries.label(sec.id,sec.kind,ths?'同花顺':sec.directoryEntry?'交易所指数':'申万一级');
  const link=relayOnly&&!state.demo&&sec.directoryEntry;
  const reading=sampled?'覆盖 '+sampled.quoted_count+'/'+sampled.total_count+' 只':finite(price)&&price>0?num(price)+' 点':'点位待更新';
  const meta=[category,sec.id,reading,basis,when,rank&&finite(rank.hot)?'热度 '+num(rank.hot,0):''].filter(Boolean).join(' ');
  const note=[sec.fullname||sec.name,pct(value),meta,signal?.detail].filter(Boolean).join(' ');
  const mark=q.day&&q.day!==today?(q.day===comparison.day&&!ths?'':q.day.slice(5)+' '+(q.label?.includes('收盘')?'收盘':'参考')):
   sampled?'等权':hot?'热榜':q.proxy?'代理':q.estimate&&!comparison.estimated?'估算':'';
  const tile=h('button',{class:'sw-tile '+sign(value)+(selected?' selected-sector':''),id:'overview-industry-'+sec.id,
   type:'button','data-overview-focus':true,'aria-pressed':String(selected),'aria-controls':'overview-sector-trend',title:note,
   'data-strength':Math.min(3,Math.floor(Math.abs(value||0)*1.3)),onClick:()=>chooseOverviewIndustry(sec.id)},
   h('span',{class:'board-name'},rank?h('small',{class:'directory-rank'},'#'+rank.rank):null,
    h('span',{class:'board-label'},sec.name),signalBadge(signal)),
   h('span',{class:'board-quote'},h('b',{},h('span',{class:'quote-number'},pct(value))),
    mark?h('small',{class:'board-basis','aria-hidden':'true'},mark):null),
   h('span',{class:'board-reading'},meta));
  return link?h('div',{class:'board-cell'},tile,sectorDetailsLink(sec,'card')):tile;
 }));
}
function marketBreadth(d,comparison=sectorComparison(d.sectors),scope=taxonomyLabel(d)){
 const {ranked,label}=comparison,up=ranked.filter(({q})=>q.value>0).length,down=ranked.filter(({q})=>q.value<0).length;
 if(!ranked.length)return h('div',{class:'breadth'},h('span',{},scope,' ',label),h('span',{},'暂无可统计涨跌幅'));
 return h('div',{class:'breadth'},h('span',{},scope,' ',label),h('strong',{class:'up'},`${up} 涨`),
  h('strong',{class:'down'},`${down} 跌`),h('span',{},`${ranked.length-up-down} 平`));
}
function leadersPanel(d,comparison=sectorComparison(d.sectors),selectedId=state.overviewSelected,browse=()=>go('sectors'),select=chooseOverviewIndustry,title=''){
 const row=({sector:x,q,signal},i)=>h('button',{class:'leader-row overview-leader',type:'button',
  id:`overview-leader-${x.id}`,'aria-controls':'overview-sector-trend','aria-pressed':String(x.id===selectedId),
  onClick:()=>select(x.id)},h('span',{class:'leader-rank'},i+1),h('strong',{},x.name,signalBadge(signal)),
  h('span',{class:`change ${sign(q.value)}`},h('span',{class:'quote-number'},pct(q.value)),q.estimate?h('small',{class:'panel-subtitle',title:estimateLabel(x.intraday_estimate)},'（估算）'):null));
 const rising=comparison.ranked.filter(({q})=>q.value>0).slice(0,3);
 const falling=comparison.ranked.filter(({q})=>q.value<0).reverse().slice(0,3);
 return panel(title?title+' 涨跌排行':'行业焦点',null,h('div',{class:'leaders-grid'},
  h('div',{},h('h4',{class:'up'},'涨幅居前'),rising.length?rising.map(row):comparison.ranked.length?'已覆盖行业中暂无上涨':'等待同日涨跌幅'),
  h('div',{},h('h4',{class:'down'},'跌幅居前'),falling.length?falling.map(row):comparison.ranked.length?'已覆盖行业中暂无下跌':'等待同日涨跌幅')),
  button('板块雷达 ↗',browse,'text-button'));
}
/* Overview-only panels. Loaded as a classic script, like section-pages.js.
   No request or timer is started in this file. All data comes from the
   validated, date-checked publication readers in app.js. */
(() => {
'use strict';
if(window.GuanlanPanels)return;

let lastDirectory;
function exchangeDirectory(d){
 const today=chinaDay(new Date()),catalog=state.sectorCatalog,feed=state.sectorQuotes,core=state.liveQuotes;
 const ths=state.thsCatalog,reference=state.sectorReference,rankings=state.sectorHot;
 const inputs=[today,catalog,feed,core,ths,reference,rankings,state.boardLiveSummary];
 if(lastDirectory&&inputs.every((input,i)=>input===lastDirectory.inputs[i]))
  return lastDirectory;
 const sectors=exchangeRows(d);
 const comparison=sectorComparison(sectors);
 // The full catalogue stays in code order when quotes move.
 const thsSectors=thsDirectory(today);
 const item=sector=>({sector,q:thsRadarQuote(sector,today)});
 const thsRows=thsSectors.map(item);
 const tech=thsTechnology(thsSectors).map(item);
 const ordered=[...comparison.rows,...thsRows].sort((a,b)=>a.sector.id.localeCompare(b.sector.id));
 const ranked=thsRows.filter(({sector})=>sector.ranking).sort((a,b)=>a.sector.ranking.rank-b.sector.ranking.rank).slice(0,10);
 const active=comparison.rows.filter(({sector,q})=>q.day===today&&q.quote.trusted&&finite(q.price)&&
  finite(sector.live_quote?.amount)&&Number(sector.live_quote.amount)>0)
  .sort((a,b)=>Number(b.sector.live_quote.amount)-Number(a.sector.live_quote.amount)||a.sector.id.localeCompare(b.sector.id));
 const hot=ranked.length?ranked:active.slice(0,10);
 const note=ranked.length?`同花顺概念热榜 ${rankings.trade_date===today?'今日':'历史榜'} ${snapshotTime(rankings)} 按热度排名`:
  active.length?`热榜待更新 交易所成交活跃榜 ${today} ${chinaClock.format(Math.max(...active.map(({q})=>q.quote.time)))} 按当日累计成交额排序`:'同花顺概念热榜待更新';
 lastDirectory={inputs,sectors:ordered.map(row=>row.sector),exchange:sectors,comparison,ordered,hot,tech,note};return lastDirectory;
}
function renderOverviewIndustries(){
 const section=document.getElementById('overview-industries');
 if(!section){render();return;}
 const focus=document.activeElement;
 const focusId=section.contains(focus)?focus.id:null;
 const selection=focusId==='directory-search'?[focus.selectionStart,focus.selectionEnd]:null;
 const position={left:window.scrollX,top:window.scrollY,behavior:'instant'};
 const fresh=pageWithAvailableData(overviewIndustryBoard).body;
 fresh.dataset.overviewSection='sectors';
 section.replaceWith(fresh);
 if(selection)restoreSearch(focusId,...selection);
 else if(focusId)document.getElementById(focusId)?.focus({preventScroll:true});
 window.GuanlanListScroll?.reconcile();
 if(window.scrollY!==position.top||window.scrollX!==position.left)window.scrollTo(position);
}
function activeMode(){
 if(!visibleDirectory())return state.taxonomy;
 return ['hot','tech'].includes(directoryView.scope)?directoryView.scope:directoryView.source;
}
function changeDirectoryScope(scope){
 if(scope===directoryView.scope)return;
 directoryView.scope=scope;directoryView.page=0;state.overviewSelected=null;
 renderOverviewIndustries();
}
function directoryToolbar(){
 const {source,scope}=directoryView;
 const commit=input=>{
  directoryView.query=input.value;directoryView.page=0;
  if(scope!=='tech'&&searchKey(input.value))directoryView.scope='all';
  renderOverviewIndustries();
 };
 const filters=source==='ths'?thsFilters:exchangeFilters;
 return h('div',{class:'directory-toolbar'},
  h('label',{class:'search directory-search'},icon('search',15),h('input',{id:'directory-search',type:'search',
   placeholder:source==='sse'?'搜索交易所指数或代码':'搜索板块名称或代码',value:directoryView.query,'aria-label':'搜索板块名称或代码',
   ...searchEvents('directory-search',()=>directoryView.query,commit)})),
  scope==='hot'||scope==='tech'?null:
  h('div',{class:'directory-filters'},filters.map(([value,label])=>h('button',{
    type:'button',id:'directory-filter-'+value,'data-overview-focus':true,'aria-pressed':String(scope===value),
    onClick:()=>changeDirectoryScope(value)},label))));
}
function directoryPage(board){
 const {scope,source,query}=directoryView;
 const search=searchKey(query);
 const hot=scope==='hot',tech=scope==='tech';
 const matches=({sector})=>!search||sector.searchText.includes(search);
 const alternate=search&&!tech?board.ordered.filter(row=>
  (source==='ths')!==(row.sector.taxonomy==='THS')&&matches(row)):null;
 const others=alternate?.length?h('button',{class:'text-button directory-other',id:'directory-other',type:'button','data-overview-focus':true,
  onClick:()=>{
   Object.assign(directoryView,{source:source==='ths'?'sse':'ths',scope:'all',page:0});
   state.overviewSelected=null;renderOverviewIndustries();
  }},(source==='ths'?'交易所指数':'同花顺')+' 还有 '+alternate.length+' 项匹配 ↗'):null;
 const results=hot?board.hot:tech?board.tech.filter(matches):board.ordered.filter(row=>
  (source==='ths')===(row.sector.taxonomy==='THS')&&(scope==='all'||boardKind(row.sector)===scope)&&matches(row));
 const pages=Math.max(1,Math.ceil(results.length/directoryPageSize));
 const page=Math.min(directoryView.page,pages-1);
 const rows=results.slice(page*directoryPageSize,(page+1)*directoryPageSize);
 const move=step=>{directoryView.page=page+step;state.overviewSelected=null;renderOverviewIndustries();};
 const pager=pages>1?h('div',{class:'directory-pager'},
  h('button',{type:'button',id:'directory-prev','data-overview-focus':true,disabled:page===0,onClick:()=>move(-1)},'上一页'),
  h('span',{},(page+1)+' / '+pages),h('button',{type:'button',id:'directory-next','data-overview-focus':true,disabled:page+1>=pages,onClick:()=>move(1)},'下一页')):null;
 const fallback=hot&&results[0]?.sector.taxonomy==='SSE';
 const title=hot?fallback?'交易所成交活跃榜':'同花顺热门':tech?'热门科技':window.GuanlanIndustries.labels[scope]||window.GuanlanIndustries.types[source];
 const note=hot?board.note:tech?thsTechnologyNote(results.map(({sector})=>sector)):null;
 return {rows,results,note,pager,title,others};
}
function overviewIndustryBoard(d){
 const mode=activeMode(),view=directoryView,board=visibleDirectory()?exchangeDirectory(d):null;
 const page=board?directoryPage(board):null;
 const sw=mode==='sw'&&relayOnly&&!state.demo;
 const swMeta=new Map((state.thsCatalog?.sw_items||[]).map(r=>[r.code,r]));
 const sectors=page?page.results.map(r=>r.sector):d.sectors.map(r=>swMeta.has(r.id)?{...r,intro:swMeta.get(r.id).intro}:r);
 const today=chinaDay(new Date());
 const comparison=sectorComparison(sectors,s=>s.taxonomy==='THS'?thsRadarQuote(s,today):sectorQuote(s));
 if(sw)for(const row of comparison.rows)row.signal=sectorSignal(row.sector,row.q);
 const quotes=page&&new Map(comparison.rows.map(r=>[r.sector.id,r]));
 const rows=page?page.rows.map(r=>quotes.get(r.sector.id)):comparison.rows;
 const selected=(rows.find(({sector})=>sector.id===state.overviewSelected)||rows[0])?.sector;
 const chartCode=board&&selected&&sectorCode.test(selected.id)&&(state.overviewSelected===selected.id||selected.live_quote)&&!d.sectors.some(item=>item.id===selected.id)?selected.id:null;
 if(chartCode!==view.chartCode){
  view.chartCode=chartCode;
  if(chartCode)setTimeout(()=>{if(view.chartCode===chartCode&&visibleDirectory())requestSectorSeries(chartCode);},300);
 }
 const switchMode=value=>{
  if(value===mode)return;
  view.selection[mode]=selected?.id;
  view.views[mode]=state.overviewIndustryView;
  if(board)(view.saved||={})[mode]={source:view.source,scope:view.scope,page:view.page,query:view.query};
  const multi=['sse','ths','hot','tech'].includes(value);
  state.taxonomy=multi?'sse':value;
  if(multi)Object.assign(view,view.saved?.[value]||{
    source:value==='sse'?'sse':'ths',scope:({sse:'exchange',ths:'industry'})[value]||value,page:0,query:''});
  state.overviewSelected=view.selection[value]||null;
  state.overviewIndustryView=view.views[value]||{metric:'intraday',range:21};
  renderOverviewIndustries();loadVisibleDirectoryFeeds();
 };
 const select=id=>{
  if(page){
   const i=page.results.findIndex(r=>r.sector.id===id);
   if(i>=0)view.page=Math.floor(i/directoryPageSize);
  }
  chooseOverviewIndustry(id);
 };
 const browse=()=>{
  const ths=selected?.taxonomy==='THS';
  radarView.ths=ths;radarView.kind=ths?view.scope:board&&view.source==='sse'?view.scope:'all';radarView.page=0;
  radarView.jump=selected?.id||null;state.selected=radarView.jump;state.search=page?view.query:'';state.group='全部';
  go('sectors');
 };
 const title=page?.title||taxonomyLabel(d);
 const estimates=comparison.ranked.filter(r=>r.q.estimate);
 const tag=estimates.length?(estimates.length===comparison.ranked.length?'权重股估算':estimates.length+' 项权重股估算'):'';
 if(sw&&comparison.day){
  const clocks=new Set(comparison.ranked.map(r=>r.q.estimate?quoteTime(r.sector.intraday_estimate?.quote_timestamp):r.q.quote?.time));
  const asof=clocks.size===1&&[...clocks][0];
  comparison.label=[comparison.day+(asof?' '+chinaClock.format(asof).slice(0,5):''),comparison.ranked.length+'/'+sectors.length+' 个行业'].join(' ');
 }
 const focus=rows.find(r=>r.sector===selected)?.signal;
 const basics=selected&&relayOnly&&!state.demo?h('div',{class:'board-context'},
  h('div',{},h('strong',{},selected.name,signalBadge(focus)),h('span',{},window.GuanlanIndustries.label(selected.id,selected.kind)+' '+selected.id)),
  focus?h('p',{class:'board-move'},focus.detail):null,
  selected.intro?h('p',{},selected.intro):null):null;
 return h('section',{id:'overview-industries',class:'overview-section board-hub','aria-labelledby':'overview-industry-title'},
  h('header',{class:'overview-section-head'},h('h3',{id:'overview-industry-title'},'行业与板块'),
   h('div',{class:'segmented board-tabs',role:'group','aria-label':'板块分类'},industryOptions().map(([id,label])=>h('button',{
    id:(id==='hot'||id==='tech'?'directory-filter-':'overview-taxonomy-')+id,type:'button',class:id===mode?'active':'','data-overview-focus':true,
    'aria-pressed':String(id===mode),onClick:()=>switchMode(id)},label)))),
  marketBreadth(d,comparison,[sw&&comparison.day?'申万一级':title,tag].filter(Boolean).join(' ')),
  h('div',{class:'industry-board-grid'},
   h('div',{class:'panel industry-quotes sw-map'+(page?' directory-map':'')},
    page?directoryToolbar():null,page?.others,page?.note?h('div',{class:'directory-note','aria-live':'polite'},page.note):null,
    rows.length?heatmap(d,rows.length,{...comparison,rows,estimated:estimates.length===comparison.ranked.length},selected?.id):
     page?empty(view.scope==='hot'?'等待板块热榜':'暂无匹配板块',
      view.scope==='hot'?'可切换到申万一级或同花顺查看已有行情。':'试试其他名称、代码或分类。'):
      empty('等待行业行情','取得报价后自动更新。'),page?.pager,
    sw&&comparison.rows.some(r=>r.signal)?h('div',{class:'board-rule'},'异动 ',window.GuanlanIndustries.moveRule):null),
   h('div',{class:'industry-detail-stack'},h('div',{id:'overview-sector-trend','data-asset':selected?.id},selected?
    (selected.taxonomy==='THS'?thsSectorPanel(selected):trendPanel(d,selected,state.overviewIndustryView)):panel('板块走势',null,empty('暂无对应走势','请选择有行情的板块。'))),
    basics,selected?leadersPanel(d,comparison,selected.id,browse,select,page?.title):null)));
}

// Every publication has a fixed set of consumers. Unknown events (including
// login, layout changes, session boundaries and recovery) use the full render.
// Keep the active chart, open readers, rail and unrelated controls in place.
const affected={
 metrics:['glance','fundamentals','bonds','etf','volume'],
 insights:['compare','glance','compass','etf'],
 connectedSources:['sources'],
 overviewData:['rail','chart','study','fundamentals','sectors','clock','sources'],
 sectorHistory:['rail','chart','study','fundamentals','sectors','clock','sources'],
 panels:['sectors'],sectorCatalog:['sectors'],sectorQuotes:['sectors'],sectorHot:['sectors'],
 thsCatalog:['sectors'],sectorReference:['sectors'],boardLiveSummary:['sectors'],
 overviewMarketTrends:['trend'],economicCalendar:['calendar'],dailyFlows:['flows'],
 weekendBrief:['reading'],marketReading:['reading','glance','compass'],
 etfShareMoves:['etf','glance'],chinaBondYields:['bonds','glance'],
 marketFundamentals:['fundamentals','volume','glance'],
 relayStocks:['sectors','fundamentals','volume','glance'],
 liveQuotes:['rail','chart','clock','sources','study','fundamentals','sectors','volume','glance'],
 cloudDaily:['rail','chart','clock','study','fundamentals','sectors'],
 indexDaily:['rail','global','domestic','clock'],
 minuteUpdate:['rail','global','clock'],
 overviewIndexIntraday:['rail','domestic'],
 minuteRecovery:['rail','domestic','sectors'],relayIntraday:['rail','domestic','sectors'],
};
function setClock(d){
 const clock=document.querySelector('.top-actions .clock');
 const session=document.querySelector('.mast-session');
 if(!clock||!session)return;
 const time=overviewQuoteClock(d),text=selectedMarketState(d);
 if(clock.textContent!==time)clock.textContent=time;
 if(session.textContent!==text)session.replaceChildren(h('i',{class:'status-dot '+(/交易中|竞价/.test(text)?'live':'')}),text);
}
function updateRail(node,items,selected,minutes){
 if(!items.length)return false;
 // Keep the scroll container even when the second exchange has just arrived.
 for(const [i,item] of items.entries()){
  const current=node.children[i],active=item===selected;
  const same=current?.id==='market-select-'+item.id&&current.getAttribute('aria-pressed')===String(active);
  if(minutes&&same&&!isGlobalIndex(item))continue;
  const card=statCard(item,active);
  if(!current)node.append(card);
  else if(!current.isEqualNode(card)){
   if(!same||card.children.length!==current.children.length)current.replaceWith(card);
   else{
    // Retain keyboard focus, scroll position and the selected glass surface.
    // The handler for this button only needs the stable item ID and selection.
    if(current.className!==card.className)current.className=card.className;
    if(current.title!==card.title)current.title=card.title;
    const parts=Array.from(card.children);
    for(const [n,part] of parts.entries()){
     if(!current.children[n].isEqualNode(part))current.children[n].replaceWith(part);
    }
   }
  }
 }
 while(node.children.length>items.length)node.lastElementChild.remove();
 syncIndexRail(node);
 return true;
}
function resumeChart(old,next){
 const svg=old?.querySelector('svg[tabindex="0"]');
 const focus=svg&&document.activeElement===svg;
 const reading=svg?.reading;
 const code=old?.dataset.asset;
 return ()=>{
  if(reading&&next?.dataset.asset===code)next.querySelector('svg[tabindex="0"]')?.resume?.(reading,focus);
 };
}
function updateBlocks(root,dirty,view){
 const {order,shown,blocks}=view;
 const current=new Map(Array.from(root.children).filter(el=>el.dataset.overviewSection)
    .map(el=>[el.dataset.overviewSection,el]));
 // Insert a section that became available later at *its* workspace position,
 // including when a user has moved cards or hidden one of the defaults.
 let before=null;
 for(let i=order.length-1;i>=0;i--){
  const key=order[i];
  if(!shown(key))continue;
  let block=current.get(key);
  if(dirty.has(key)){
   const fresh=blocks[key]();
   if(fresh!==block){
    const resume=key==='sectors'?resumeChart(block?.querySelector('#overview-sector-trend'),fresh?.querySelector?.('#overview-sector-trend')):null;
    if(fresh){
     fresh.dataset.overviewSection=key;
     if(block)block.replaceWith(fresh);
     else root.insertBefore(fresh,before);
    }else block?.remove();
    block=fresh;
    resume?.();
   }
  }
  if(block)before=block;
 }
}
function partial(changes){
 if(state.page!=='overview'||!relayOnly||state.demo||document.hidden||!changes.size)return false;
 const dirty=new Set();
 for(const name of changes){
  if(!Object.hasOwn(affected,name))return false;
  for(const area of affected[name]){
   if(name==='liveQuotes'){
    // The market aggregate comes from stocks. Extra benchmark-only
    // packets have no Shenwan estimates and carry no market breadth.
    if(area==='sectors'&&state.taxonomy==='sw')continue;
    if(area==='fundamentals'&&indexView.fundamentals!=='index')continue;
    if(area==='volume'||area==='glance')continue;
   }
   dirty.add(area);
  }
 }
 const root=document.querySelector('#main .market-overview');
 const rail=document.getElementById('index-rail');
 const chart=document.getElementById('overview-trend');
 const selected=chart?.dataset.asset;
 if(!root||!rail||!selected||rail.querySelector('.index-skeleton'))return false;
 const sessions=overviewSessionKey();
 if(overviewIndexSessions!==sessions){
  if(sessions.split('#')[0]!==overviewIndexSessions?.split('#')[0])return false;
  // Stale-to-live turnover changes the pulse, not the exchange session.
  for(const part of ['fundamentals','volume','glance','clock'])dirty.add(part);
 }
 // No sector block is built on this pass, so there is no need to re-read
 // each constituent's history and quote for a calendar, news or index update.
 const d=data(!dirty.has('sectors')),view=overview(d,true);
 if(Boolean(document.querySelector('#main>.banner.conflict'))!==(d.data_checks||[]).some(row=>row.status==='conflict'))return false;
 if(view.comparison?.active||!view.selected||view.selected.id!==selected)return false;
 const minutes=changes.size===1&&changes.has('minuteUpdate');
 const pricesOnly=[...changes].every(k=>['liveQuotes','overviewIndexIntraday'].includes(k));
 const global=isGlobalIndex(view.selected);
 if(global&&dirty.has('global')){
  dirty.add('chart');dirty.add('study');dirty.add('fundamentals');
 }
 if(!global&&dirty.has('domestic'))dirty.add('chart');
 const focus=document.activeElement;
 const focusID=focus?.id;
 if(dirty.has('compare')&&view.comparison&&!root.querySelector('#benchmark-toggle')){
  const controls=root.querySelector('.index-compare-actions');
  if(!controls)return false;
  controls.prepend(view.comparison.toggle(h,render));
 }
 if(dirty.has('clock'))setClock(d);
 if(dirty.has('sources')&&!updateSourceBadges(d))return false;
 if(dirty.has('volume')&&!global){
  const original=root.querySelector('.overview-index-heading .overview-turnover');
  if(!original||!view.volumeButton)return false;
  if(!original.isEqualNode(view.volumeButton))original.replaceWith(view.volumeButton);
 }
 if(dirty.has('rail')&&!updateRail(rail,view.items,view.selected,minutes))return false;
 if(dirty.has('chart')){
  const fresh=view.drawTrend();
  const body=(minutes||pricesOnly)&&chart.querySelector('.chart-body');
  const next=body&&fresh.querySelector('.chart-body');
  const header=next&&chart.querySelector('.panel-head');
  // Session facts sit outside the plot. Preserve the independent orders
  // reader, but never keep an old amount or high/low next to a fresh tick.
  const facts=next&&chart.querySelector('.index-facts');
  const incoming=next&&fresh.querySelector('.index-facts');
  const same=header&&header.isEqualNode(fresh.querySelector('.panel-head'))&&Boolean(facts)===Boolean(incoming);
  const resume=resumeChart(chart,same?chart:fresh);
  if(same){
   // Replace the plot and its event handlers together, keeping the selected
   // interval and the research button in place for the same index and day.
   body.replaceWith(next);
   if(facts&&!facts.isEqualNode(incoming))facts.replaceWith(incoming);
  }else chart.replaceWith(fresh);
  resume();
 }
 if(dirty.has('glance')){
  const existing=root.querySelector('#market-glance');
  const fresh=view.glance();
  if(fresh&&existing!==fresh){
   if(existing)existing.replaceWith(fresh);
   else document.getElementById('overview-index-panel').append(fresh);
  }else if(!fresh)existing?.remove();
 }
 updateBlocks(root,dirty,view);
 overviewIndexSessions=sessions;
 if(dirty.has('calendar'))trackCalendar(root.closest('.shell'));
 window.GuanlanListScroll?.reconcile();
 if(focusID&&!focus.isConnected&&focus.type!=='search')document.getElementById(focusID)?.focus({preventScroll:true});
 if(document.documentElement.classList.contains('has-research-dock'))window.dispatchEvent(new Event('guanlan:context-change'));
 return true;
}
function refresh(changes){
 try{return partial(changes);}
 catch{
  // The full render checks feeds independently and retains their last
  // validated versions if a nested field cannot be displayed.
  return false;
 }
}
// Only a minute-only packet with verified archive identity can skip a paint.
// Compare the whole series, including corrections with the same last stamp.
function minutePaint(next,previous){
 const market=indexView.region==='foreign'?'US':'HK';
 if(!next.global_intraday||!previous?.global_intraday)return 'indexDaily';
 for(const id of globalIndexOrder){
  const region=next.global_indices?.[id]?.market;
  if(region&&region!==market)continue;
  const a=next.global_intraday[id],b=previous.global_intraday[id];
  if(a!==b&&JSON.stringify(a)!==JSON.stringify(b))return 'minuteUpdate';
 }
 return '';
}
// During a live overseas session the full archive is usually unchanged.
// A revision spans all domestic history, stock values and foreign closes.
// Only the six intraday series can cross that boundary.
async function marketMinutes(spec,task,get,measure){
 const full=state.cloudDaily, prior=full?.global_intraday, at=task.lastStartedAt;
 if(!prior||!task.archiveAt||at<task.archiveAt||at-task.archiveAt>=600000||
    !/^[0-9a-f]{64}$/.test(full.daily_revision||''))return;
 const live=e=>e.windows.some(([a,b])=>quoteTime(a)<=at&&at<=quoteTime(b)+1200000);
 if(!Object.values(prior).some(live))return;
 let response;
 try{
  response=await get('index-market',6200);
  if(task.cancelled||document.hidden)return null;
  if(!response.ok){
   if(response.status===429||response.headers.get('Retry-After'))throw responseError(response);
   return;
  }
  // The projector runs independently. If the minute has not landed yet,
  // read the full file immediately instead of falling a refresh behind.
  const now=Date.parse(response.headers.get('Date')), modified=Date.parse(response.headers.get('Last-Modified'));
  if(!Number.isFinite(now-modified)||now-modified>=55000||modified>now+1000)return;
  const tag=response.headers.get('ETag');
  if(tag&&tag===task.minuteTag)return null;
  const packet=await response.json();
  const next=packet?.global_intraday;
  if(packet?.source!==spec.source||packet.schema_version!==1||packet.daily_revision!==full.daily_revision||
     packet.trade_date!==full.trade_date||!next||!spec.valid(packet))return;
  for(const [code,e] of Object.entries(prior)){
   if(!next[code]||next[code].date<e.date)return;
   const stamp=quoteTime(latestObserved(next[code],at)?.[0]);
   if(!stamp||stamp>at||live(e)&&stamp<(quoteTime(latestObserved(e,at)?.[0])||0))return;
  }
  task.minuteTag=tag;
  if(measure)measure(response,packet);
  return newerSessions({...full,global_intraday:next,arrived:at},full);
 }catch(error){
  if(task.cancelled||document.hidden)return null;
  if(error.retryAt||response?.status===429)throw error;
  if(task.controller?.signal.aborted)task.controller=new AbortController();
 }
}
// A current SW workspace already has the exact 31 introductions and
// closing facts used in the board. Directory search and longer charts
// retain the regular archives, including when either revision is missing.
let checkedBoards,boardsReady=false;
function coversBoard(key){
 if(!['cloudDaily','thsCatalog'].includes(key)||state.taxonomy!=='sw'||state.sectorHistory||
    state.overviewIndustryView.metric!=='intraday')return false;
 const w=state.overviewData;
 if(!w?.sw_revision||w.sw_date!==state.indexDaily?.trade_date||
    w.sw_revision!==state.indexDaily?.daily_revision)return false;
 if(checkedBoards!==w){
  checkedBoards=w;
  const rows=w.sectors?.filter(isCanonicalSector)||[];
  boardsReady=/^[a-f0-9]{64}$/.test(w.sw_revision)&&dateKey(w.sw_date)&&rows.length===31&&
    new Set(rows.map(r=>r.id)).size===31&&rows.every(r=>/^\d{6}\.SI$/.test(r.id)&&typeof r.intro==='string'&&r.intro.trim()&&
    r.daily_quote?.quote_date===w.sw_date&&r.daily_quote.provider==='stock_api'&&
    r.daily_quote.price>0&&finite(r.daily_quote.change_pct)&&Array.isArray(r.history)&&r.history.at(-1)?.close===r.daily_quote.price);
 }
 return boardsReady;
}
window.GuanlanPanels={coversBoard,industries:overviewIndustryBoard,renderIndustries:renderOverviewIndustries,refresh,marketMinutes,minutePaint};
})();
