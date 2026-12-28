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
 const inputs=[today,catalog,feed,core,ths,reference,rankings];
 if(lastDirectory&&inputs.every((input,i)=>input===lastDirectory.inputs[i]))
  return lastDirectory;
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
  return {id:base.id,name,fullname:meta?.fullname,intro:meta?.intro,kind:meta?.kind,taxonomy:'SSE',directoryEntry:true,live_quote:quote,daily_quote:closes.get(base.id)||base.daily_quote,
   searchText:[base.id,meta?.name,meta?.fullname,meta?.quote_name,base.name,quote?.name,...(meta?.keywords||[])].map(searchKey).join('|')};
 });
 const comparison=sectorComparison(sectors);
 // The full catalogue stays in code order when quotes move.
 const thsSectors=thsDirectory(today);
 const thsRows=thsSectors.map(sector=>({sector,q:{}}));
 const tech=thsTechnology(thsSectors).map(sector=>({sector,q:{}}));
 const ordered=[...comparison.rows,...thsRows].sort((a,b)=>a.sector.id.localeCompare(b.sector.id));
 const ranked=thsRows.filter(({sector})=>sector.ranking).sort((a,b)=>a.sector.ranking.rank-b.sector.ranking.rank).slice(0,10);
 const active=comparison.rows.filter(({sector,q})=>q.day===today&&q.quote.trusted&&finite(q.price)&&
  finite(sector.live_quote?.amount)&&Number(sector.live_quote.amount)>0)
  .sort((a,b)=>Number(b.sector.live_quote.amount)-Number(a.sector.live_quote.amount)||a.sector.id.localeCompare(b.sector.id));
 const hot=ranked.length?ranked:active.slice(0,10);
 const note=ranked.length?`同花顺 A股概念热榜 · ${rankings.trade_date===today?'今日':'历史榜'} ${snapshotTime(rankings)} · 按中转站热度排名`:
  active.length?`热榜待更新 · 交易所成交活跃榜 · ${today} ${chinaClock.format(Math.max(...active.map(({q})=>q.quote.time)))} · 按当日累计成交额排序`:'同花顺概念热榜待更新';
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
function changeDirectoryScope(scope){
 directoryView.scope=scope;directoryView.page=0;
 if(scope==='hot'||scope==='tech')directoryView.query='';
 renderOverviewIndustries();
}
function directoryToolbar(total){
 const commit=(input)=>{
  directoryView.query=input.value;directoryView.page=0;
  if(searchKey(input.value)&&directoryView.scope==='hot')directoryView.scope='all';
  renderOverviewIndustries();
 };
 return h('div',{class:'directory-toolbar'},
  h('label',{class:'search directory-search'},icon('search',15),h('input',{id:'directory-search',type:'search',
   placeholder:'搜索半导体、人工智能或代码',value:directoryView.query,'aria-label':'搜索板块名称或代码',
   ...searchEvents('directory-search',()=>directoryView.query,commit)})),
  h('div',{class:'directory-filters'},[['hot','热门'],['tech','热门科技'],['all',`全部 ${total}`],['industry','行业'],['concept','概念'],['theme','主题']]
   .map(([value,label])=>h('button',{type:'button',id:'directory-filter-'+value,'data-overview-focus':true,'aria-pressed':String(directoryView.scope===value),
    onClick:()=>changeDirectoryScope(value)},label))));
}
function directoryPage(board){
 const {scope,query}=directoryView;
 const search=searchKey(query);
 const hot=scope==='hot',tech=scope==='tech';
 const matchesSearch=({sector})=>!search||sector.searchText.includes(search);
 const results=hot?board.hot.slice(0,10):tech?board.tech.filter(matchesSearch):board.ordered.filter(row=>
  (scope==='all'||row.sector.kind===scope)&&matchesSearch(row));
 const pages=Math.max(1,Math.ceil(results.length/directoryPageSize));
 const page=Math.min(directoryView.page,pages-1);
 const rows=results.slice(page*directoryPageSize,(page+1)*directoryPageSize);
 const move=step=>{directoryView.page=page+step;renderOverviewIndustries();};
 const pager=!hot&&pages>1?h('div',{class:'directory-pager'},
  h('button',{type:'button',id:'directory-prev','data-overview-focus':true,disabled:page===0,onClick:()=>move(-1)},'上一页'),
  h('span',{},`${page+1} / ${pages}`),h('button',{type:'button',id:'directory-next','data-overview-focus':true,disabled:page+1>=pages,onClick:()=>move(1)},'下一页')):null;
 const note=hot?board.note:tech?thsTechnologyNote(results.map(({sector})=>sector)):
  `共 ${results.length} 个匹配板块${rows.length?` · 显示 ${page*directoryPageSize+1}–${page*directoryPageSize+rows.length}`:''}`;
 return {rows,results,note,pager};
}
function overviewIndustryBoard(d){
 const useDirectory=visibleDirectory();
 const board=useDirectory?exchangeDirectory(d):null;
 const swMeta=new Map((state.thsCatalog?.sw_items||[]).map(item=>[item.code,item]));
 const sectors=board?.sectors||d.sectors.map(item=>swMeta.has(item.id)?{...item,intro:swMeta.get(item.id).intro}:item);
 const comparison=board?.comparison||sectorComparison(sectors);
 const page=board?directoryPage(board):null;
 const quoted=new Set(comparison.rows.filter(({q})=>q.day===comparison.day&&finite(q.price)).map(({sector})=>sector.id));
 const selected=board&&directoryView.scope==='tech'?
  (page.rows.find(({sector})=>sector.id===state.overviewSelected)||page.rows[0])?.sector:
  sectors.find(item=>item.id===state.overviewSelected)||board?.hot[0]?.sector||sectors.find(item=>quoted.has(item.id))||sectors[0];
 const chartCode=useDirectory&&selected&&sectorCode.test(selected.id)&&(state.overviewSelected===selected.id||selected.live_quote)&&!d.sectors.some(item=>item.id===selected.id)?selected.id:null;
 if(chartCode!==directoryView.chartCode){
  directoryView.chartCode=chartCode;
  if(chartCode)setTimeout(()=>{if(directoryView.chartCode===chartCode&&visibleDirectory())requestSectorSeries(chartCode);},300);
 }
 const switchTaxonomy=value=>{
  if(value===state.taxonomy)return;
  directoryView.selection[state.taxonomy]=selected?.id;
  directoryView.views[state.taxonomy]=state.overviewIndustryView;
  state.taxonomy=value;
  state.overviewSelected=directoryView.selection[value]||null;
  state.overviewIndustryView=directoryView.views[value]||{metric:'intraday',range:21};
  renderOverviewIndustries();loadVisibleDirectoryFeeds();
 };
 return h('section',{id:'overview-industries',class:'overview-section','aria-labelledby':'overview-industry-title'},
  h('header',{class:'overview-section-head'},h('h3',{id:'overview-industry-title'},'行业涨跌'),
   h('div',{class:'segmented',role:'group','aria-label':'板块分类'},industryOptions().filter(([id])=>!relayOnly||id!=='eastmoney').map(([id,label])=>h('button',{
    id:'overview-taxonomy-'+id,type:'button',class:id===state.taxonomy?'active':'','data-overview-focus':true,
    'aria-pressed':String(id===state.taxonomy),onClick:()=>switchTaxonomy(id)},label)))),
  marketBreadth(board?{...d,sectors:board.exchange}:d,comparison),
  h('div',{class:'industry-board-grid'},
   h('div',{class:'panel industry-quotes'},
    board?directoryToolbar(sectors.length):null,page?h('div',{class:'directory-note','aria-live':'polite'},page.note):null,
    (page?page.rows.length:sectors.length)?heatmap(d,page?directoryPageSize:sectors.length,page?{...comparison,rows:page.rows}:comparison,selected?.id):
     page&&sectors.length?empty(directoryView.scope==='hot'?'等待板块热榜':'暂无匹配板块',
      directoryView.scope==='hot'?'可切换到全部板块查看已有行情。':'试试其他名称、代码或分类。'):
      empty('等待行业行情','取得报价后自动更新。'),page?.pager),
   h('div',{class:'industry-detail-stack'},h('div',{id:'overview-sector-trend','data-asset':selected?.id},selected?
    (selected.taxonomy==='THS'?thsSectorPanel(selected):trendPanel(d,selected,state.overviewIndustryView)):panel('行业走势',null,empty('等待行业分时','取得行业数据后显示走势。'))),
    leadersPanel(d,comparison,selected?.id,board?()=>changeDirectoryScope('all'):undefined))));
}

// Every publication has a fixed set of consumers. Unknown events (including
// login, layout changes, session boundaries and recovery) use the full render.
// Keep the active chart, open readers, rail and unrelated controls in place.
const affected={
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
 indexDaily:['rail','global','clock'],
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
function updateRail(node,items,selected){
 const cards=items.map(item=>statCard(item,item===selected));
 if(!cards.length)return false;
 // Keep the scroll container even when the second exchange has just arrived.
 for(const [i,card] of cards.entries()){
  const existing=node.children[i];
  if(!existing)node.append(card);
  else if(!existing.isEqualNode(card))existing.replaceWith(card);
 }
 while(node.children.length>cards.length)node.lastElementChild.remove();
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
  for(const area of affected[name])dirty.add(area);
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
 const d=data(),view=overview(d,true);
 if(Boolean(document.querySelector('#main>.banner.conflict'))!==(d.data_checks||[]).some(row=>row.status==='conflict'))return false;
 if(view.comparison?.active||!view.selected||view.selected.id!==selected)return false;
 const global=isGlobalIndex(view.selected);
 if(global&&dirty.has('global')){
  dirty.add('chart');dirty.add('study');dirty.add('fundamentals');
 }
 if(!global&&dirty.has('domestic'))dirty.add('chart');
 const focus=document.activeElement;
 const focusID=focus?.id;
 if(dirty.has('clock'))setClock(d);
 if(dirty.has('sources')&&!updateSourceBadges(d))return false;
 if(dirty.has('volume')&&!global){
  const original=root.querySelector('.overview-index-heading .overview-turnover');
  if(!original||!view.volumeButton)return false;
  if(!original.isEqualNode(view.volumeButton))original.replaceWith(view.volumeButton);
 }
 if(dirty.has('rail')&&!updateRail(rail,view.items,view.selected))return false;
 if(dirty.has('chart')){
  const fresh=view.drawTrend();
  const resume=resumeChart(chart,fresh);
  chart.replaceWith(fresh);resume();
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
window.GuanlanPanels={industries:overviewIndustryBoard,renderIndustries:renderOverviewIndustries,refresh};
})();
