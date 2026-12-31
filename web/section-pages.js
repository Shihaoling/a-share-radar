'use strict';

function briefReferences(ids,packet,scope){
 const items=ids.map(id=>packet.references[id]).filter(Boolean);
 if(!items.length)return null;
 const key='brief-ref-'+packet.trade_date+'-'+scope;
 const sources=h('ul',{class:'brief-references'},items.map(row=>{
  const archived=row.kind==='reported'&&/^(?:channel|stock-api)-news-[a-f0-9]{24}$/.test(row.id||'')&&
   /^\.\/data\/cloud-articles\/[a-f0-9]{64}\.json$/.test(row.article_text_url||'');
  return h('li',{},h('small',{},row.source+' '+dateText(row.published_at)),
   archived?newsTextCard(row,h('span',{},row.title),key+'-'+row.id):link(row.title,row.url));
 }));
 return h('details',{class:'brief-sources','data-reader-key':key},
  h('summary',{},icon('file',13),'资料来源',h('span',{},String(items.length)),icon('arrow',13)),sources);
}
function trendSubject(row){
 const code=row.id||'';
 if((row.group==='theme'&&thsCode.test(code))||(row.group==='industry'&&/^\d{6}\.SI$/.test(code)))
  return h('a',{href:'./sector/?code='+encodeURIComponent(code),class:'directory-details',
   'aria-label':'查看'+row.name+'的板块详情'},row.name);
 return ['stock','index'].includes(row.group)?assetResearchLink(row.group,row,row.name)||row.name:row.name;
}
function openingTrend(){
 const small=state.overviewMarketTrends;
 const packet=state.demo?null:state.trends||(small?.subset==='sw'&&overviewTrendsFeed.valid(small)?small:null);
 const partial=packet?.subset==='sw';
 const groups=[['sw','申万一级'],['exchange','交易所指数'],['ths','同花顺']].filter(([id])=>
  partial?packet.groups.includes(id):packet?.boards.some(row=>row.group===id));
 const waiting=partial&&groups.some(([id])=>id===trendView.group)&&trendView.group!=='sw';
 return {packet,groups,waiting};
}
function trendWait(){
 const task=publications.get('trends');
 if(state.demo)return empty('演示模式','切回真实数据查看已收盘走势。','activity');
 if(task?.failures)return h('section',{class:'panel section-loading'},'完整趋势暂时无法读取',
  button('重新加载',()=>{if(!task.pending){task.retryAt=0;refreshFeed(trendFeed);}}));
 return h('section',{class:'panel section-loading',role:'status'},'正在读取板块与龙头趋势',
  h('div',{class:'opening-track','aria-hidden':true}));
}

function reportsPage(){
 if(!window.createReportLibrary)return empty('暂时无法打开研报库','请刷新后重试。');
 reportLibrary??=window.createReportLibrary({h,icon,empty,searchEvents,listPager,fetchPublished,
  valid:validReportCard,repaint:renderAfterRefresh,active:()=>state.page==='reports',indexOf:()=>state.reportIndex});
 return reportLibrary.render(state.demo?null:state.reportIndex,publications.get('reportIndex')?.failures&&!state.reportIndex,
  ()=>{publications.get('reportIndex').retryAt=0;refreshFeed(reportIndexFeed);});
}

// The compiled homepage requests this file only when a reader visits a
// secondary section. Keep feed validation and shared state in app.js.

function renderKeepFocus(id,pos){
 const point={left:window.scrollX,top:window.scrollY,behavior:'instant'};
 renderAfterRefresh();
 restoreSearch(id,pos);
 if(id!=='trend-search'&&Number.isFinite(point.top))window.scrollTo(point);
}

// Keep the direction on the cell for sorting and paint only the number inside it.
function quotePercent(value){
 return h('span',{class:'quote-number'},pct(value));
}

function trendDate(row,expected){
 return h('span',{class:'trend-date'},row.as_of||'—',row.as_of&&expected&&row.as_of<expected?
  h('small',{class:'trend-lag'},'待更新'):null);
}

function trendCells(row){
 return trendWindows.map(n=>{
  const result=row.windows[String(n)];
  return h('td',{class:n===trendView.window?'trend-active':null},trendBadge(result),
   h('span',{class:`trend-return numeric ${sign(result.return_pct)}`},pct(result.return_pct)));
 });
}

function trendHeaders(first,scope){
 return h('thead',{},h('tr',{},h('th',{scope:'col'},first),...trendWindows.map(n=>{
  const sort=trendView.sorts[scope];
  const direction=sort?.window===n?sort.direction:0;
  return h('th',{scope:'col',class:n===trendView.window?'trend-active':null,
   'aria-sort':direction?(direction===1?'ascending':'descending'):null},
   h('button',{type:'button',class:'trend-sort','aria-label':`按 ${n} 日涨跌幅${direction===-1?'升序':'降序'}排序`,
    onClick:()=>{trendView.sorts[scope]={window:n,direction:direction===-1?1:-1};if(scope==='boards')trendView.page=0;render();}},
    `${n} 日`,h('span',{'aria-hidden':'true'},direction===1?'↑':direction===-1?'↓':'↕')));
 }),h('th',{scope:'col'},'日线截至')));
}

function sortedTrends(rows,sort,expected,observation=row=>row){
 if(!sort)return rows;
 const value=item=>{
  const row=observation(item),change=row.windows[sort.window].return_pct;
  return row.as_of===expected&&Number.isFinite(change)?change:null;
 };
 return [...rows].sort((a,b)=>{
  const left=value(a),right=value(b);
  if(left===null||right===null)return Number(right!==null)-Number(left!==null);
  return sort.direction*(left-right);
 });
}

function trendEvidence(row){
 const result=row?.windows[String(trendView.window)];
 if(!result||!Object.hasOwn(trendStates,result.state))return trendReasons[result?.reason]||'等待日线';
 return `${result.start_date} 收盘起 幅度 ${num(result.score,2)} 一致性 ${accuracy(result.efficiency)} 同向日占比 ${accuracy(result.direction_share)}`;
}

function trendLeaders(board,packet){
 const {leaders,rank_basis,rank_date,rank_coverage}=board;
 const rank=rank_basis==='index_weight'?'官方指数权重前 3':'已覆盖 A 股总市值前 3';
 return h('div',{class:'trend-leaders'},
  h('p',{class:'trend-evidence'},`板块 ${trendView.window} 日 ${trendEvidence(board)}`),
  longChart(board,'sector'),h('h4',{},'代表龙头'),leaders.length?h('p',{class:'trend-evidence'},`${rank} 排序日期 ${rank_date} 成分覆盖 ${accuracy(rank_coverage)}`,
   board.membership_date&&board.membership_date!==rank_date?` 成分参考 ${board.membership_date}`:null):
   h('p',{class:'trend-evidence'},rank_basis==='membership_pending'?'等待完整成分名单。':`等待同日市值或指数权重覆盖 当前 ${accuracy(rank_coverage)}`),
  leaders.length?h('table',{class:'trend-table trend-leader-table'},trendHeaders('股票','leaders'),h('tbody',{},
   sortedTrends(leaders,trendView.sorts.leaders,packet.expected_date,row=>packet.stocks[row.id]).map(stock=>{
   const row=packet.stocks[stock.id];
   return h('tr',{},h('th',{scope:'row'},relayOnly?assetResearchLink('stock',stock,stock.name):stock.name,longChart(stock,'stock'),
    h('div',{class:'trend-evidence'},stock.id,rank_basis==='index_weight'?` 权重 ${num(stock.rank_value)}%`:` ${amount(stock.rank_value)}`),
    h('div',{class:'trend-evidence'},trendEvidence(row))),...trendCells(row),h('td',{},trendDate(row,packet.expected_date)));
  }))):null);
}

function leaderOverview(board,packet,key){
 if(!board.leaders.length)return '龙头待数据';
 const counts=new Map();
 for(const stock of board.leaders){
  const row=packet.stocks[stock.id];
  const label=row.as_of===packet.expected_date&&trendStates[row.windows[key].state]||'待数据';
  counts.set(label,(counts.get(label)||0)+1);
 }
 return `龙头 ${board.leaders.length} 只 ${[...counts].map(([label,count])=>`${label} ${count}`).join(' ')}`;
}

function trendBrief(expected){
 if(!relayOnly||state.demo)return null;
 const packet=state.trendBrief;
 if(packet?.status!=='ready')return null;
 const range=`${packet.period_start} 至 ${packet.trade_date} ${packet.window} 个交易日`;
 if(expected&&packet.trade_date>expected)return null;
 const historical=packet.trade_date!==expected||packet.window!==trendView.window;
 const date=h('span',{class:'brief-dates'},h('span',{},range),h('span',{},'更新于 '+dateText(packet.generated_at)));
 const intro=h('div',{class:'brief-topics'},briefTopics.map(([key,label])=>{
  const row=packet.sections[key];
  return h('article',{},h('h4',{},label),h('p',{},row?.text||'本期可复核资料不足。'),
   row?briefReferences(row.refs,packet,key):null);
 }));
 const cases=packet.cases.length?h('div',{class:'brief-cases'},h('h4',{},'极端走势与事件'),
  packet.cases.map(row=>h('article',{class:'brief-case'},h('div',{class:'brief-case-title'},h('strong',{},trendSubject(row)),
   trendBadge(row),h('span',{class:`numeric ${sign(row.return_pct)}`},pct(row.return_pct)),
   h('span',{class:'trend-evidence'},`${row.start_date||packet.period_start} 至 ${row.as_of||packet.trade_date}`)),
   h('p',{},row.text),briefReferences(row.refs,packet,row.id)))):null;
 const body=h('div',{class:'brief-body'},intro,cases);
 return historical?h('details',{class:'panel historic-trend','data-reader-key':'brief-history-'+packet.trade_date},
  h('summary',{},packet.trade_date!==expected?'往期市场简报':'其他周期简报',h('span',{},range)),body):panel('近期市场简报',date,body);
}

// Compare observations only when they share both ends of the same window.
function comparableTrends(packet,boards,key){
 const end=packet.expected_date;
 const primary=packet.market.find(r=>r.as_of===end&&r.windows[key]?.start_date);
 const start=primary?.windows[key].start_date||boards.find(r=>r.as_of===end&&r.windows[key]?.start_date)?.windows[key].start_date;
 const eligible=r=>Boolean(start&&end&&r?.as_of===end&&r.windows[key]?.start_date===start&&
  Object.hasOwn(trendStates,r.windows[key].state)&&Number.isFinite(r.windows[key].return_pct));
 const current=boards.filter(eligible).sort((a,b)=>b.windows[key].return_pct-a.windows[key].return_pct||a.id.localeCompare(b.id));
 const total=current.length,mid=Math.floor(total/2);
 const median=total?(current[mid].windows[key].return_pct+current[total-1-mid].windows[key].return_pct)/2:null;
 const counts=[-2,-1,0,1,2].map(level=>({level,count:0}));
 let rising=0,falling=0;
 for(const row of current){
  const win=row.windows[key];
  counts[win.state+2].count++;
  if(win.return_pct>0)rising++;else if(win.return_pct<0)falling++;
 }
 return {start,end,total,current,median,rising,falling,counts,eligible};
}

function trendOverview(packet,boards,groupName,snapshot,change,reveal){
 const key=String(trendView.window);
 const {start,end,total,current,median,rising,falling,counts}=snapshot;
 if(!total)return null;
 const segment=(level,count)=>h('span',{class:'distribution-cell state-'+level,style:'flex:'+count+' 0 0%'});
 const cut=Math.min(3,Math.floor(total/2)),leaders=current.slice(0,cut),laggards=current.slice(total-cut).reverse();
 const maximum=Math.max(...current.map(r=>Math.abs(r.windows[key].return_pct)),.01);
 const ranked=(title,items)=>h('div',{class:'trend-rank'},h('h4',{},title),items.map(row=>{
  const v=row.windows[key].return_pct;
  return h('button',{type:'button',class:'trend-rank-row','aria-label':'展开'+row.name+'的板块与龙头 '+pct(v),onClick:()=>reveal(row)},
   h('span',{title:row.name},row.name),h('span',{class:'rank-track','aria-hidden':'true'},
    h('i',{class:sign(v),style:'width:'+(100*Math.abs(v)/maximum)+'%'})),
   h('b',{class:sign(v)},pct(v)));
 }));
 return h('section',{class:'panel trend-breadth','aria-labelledby':'trend-breadth-title'},
  h('header',{},h('div',{},h('h3',{id:'trend-breadth-title'}, groupName+' '+key+' 日趋势'),
   h('p',{},start+' 至 '+end+' '+total+' / '+boards.length+' 个板块可比')),
   h('button',{class:'text-button',type:'button',id:'trend-ask',onClick:()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{
    detail:{question:'概括当前'+groupName+'近'+key+'个交易日的趋势分布、涨跌幅中位数和分化，举一个板块对比它的龙头。'}}))},'问研究助手 ↗')),
  h('div',{class:'trend-mosaic'},h('div',{class:'trend-buckets'},
   h('p',{class:'trend-breadth-stats'},h('strong',{class:sign(median)},pct(median)),h('span',{},'区间中位数'),
    h('b',{class:'up'},rising+' 涨'),h('b',{class:'down'},falling+' 跌'),
    total-rising-falling?h('b',{},total-rising-falling+' 平'):null),
   h('div',{class:'distribution','aria-hidden':'true'},counts.filter(r=>r.count).map(r=>segment(r.level,r.count))),
   h('div',{class:'distribution-controls',role:'group','aria-label':'按趋势筛选板块'},counts.map(({level,count})=>{
    const selected=trendView.filter===String(level);
    return h('button',{type:'button',class:'state-'+level,id:'bucket-'+level,'aria-pressed':String(selected),disabled:count===0,
     'aria-controls':'trend-board-table',onClick:()=>change('filter',selected?'all':String(level))},
     h('strong',{},String(count)),h('span',{},trendStates[level]));
   }))),
   cut?h('div',{class:'trend-rankings'},ranked('区间前列',leaders),ranked('区间后列',laggards)):null));
}

function trendRoom(){
 const {packet,groups,waiting}=openingTrend();
 const title=h('h2',{class:'sr-only'},'趋势观察室');
 if(!packet)return h('div',{},title,trendWait());
 const totals=Object.keys(trendStates).map(Number).sort((a,b)=>a-b);
 const key=String(trendView.window), dates=packet.expected_date;
 const group=groups.some(([id])=>id===trendView.group)?trendView.group:groups[0]?.[0];
 const boards=packet.boards.filter(row=>row.group===group);
 const snapshot=comparableTrends(packet,boards,key),current=snapshot.eligible;
 const query=searchKey(trendView.query), chosen=trendView.filter;
 const filtered=boards.filter(row=>searchKey(`${row.name} ${row.id}`).includes(query)&&
  (chosen==='all'||(chosen==='pending'?!current(row):current(row)&&row.windows[key].state===Number(chosen))));
 filtered.sort((a,b)=>Number(current(b))-Number(current(a))||a.name.localeCompare(b.name,'zh-CN'));
 const matched=sortedTrends(filtered,trendView.sorts.boards,dates);
 const pageCount=Math.max(1,Math.ceil(matched.length/20));
 const page=Math.min(trendView.page,pageCount-1);
 const change=(field,value,scroll=true)=>{
  trendView[field]=value;
  if(field!=='page')trendView.page=0;
  if(field==='window'||field==='group'){trendView.expanded=null;trendView.filter='all';}
  if(field==='group')trendView.query='';
  renderAfterRefresh();
  if(!trendView.query)setSearchFloor();
  if(scroll&&(field==='filter'||field==='page'))document.getElementById('trend-board-table')?.scrollIntoView({block:'start'});
 };
 const reveal=row=>{
  trendView.query=row.name;trendView.filter='all';trendView.expanded=row.id;trendView.page=0;
  renderAfterRefresh();
  const chosen=document.getElementById('board-'+row.id);
  chosen?.focus({preventScroll:true});
  chosen?.scrollIntoView({block:'center'});
 };
 const indices=h('div',{id:'trend-index-table',class:'table-wrap','data-list-scroll':'trend-indices'},h('table',{class:'trend-table'},trendHeaders('指数','market'),
  h('tbody',{},sortedTrends(packet.market,trendView.sorts.market,dates).map(row=>h('tr',{},h('th',{scope:'row'},relayOnly?assetResearchLink('index',row,row.name)||row.name:row.name,longChart(row)),
   ...trendCells(row),h('td',{},trendDate(row,dates)))))));
 const table=h('div',{class:'table-wrap','data-list-scroll':'trend-boards'},h('table',{class:'trend-table'},trendHeaders('板块整体','boards'),h('tbody',{},
  matched.slice(page*20,page*20+20).map(row=>{
   const open=trendView.expanded===row.id;
   return [h('tr',{},h('th',{scope:'row'},h('button',{type:'button',class:'sector-name trend-expand',id:'board-'+row.id,'aria-expanded':String(open),
    onClick:()=>{trendView.expanded=open?null:row.id;render();}},row.name,h('span',{'aria-hidden':'true'},open?'▾':'▸')),
    h('small',{class:'ticker'},row.id),h('small',{class:'trend-leader-preview'},leaderOverview(row,packet,key))),
    ...trendCells(row),h('td',{},trendDate(row,dates))),
    open?h('tr',{},h('td',{colspan:5,class:'trend-detail'},trendLeaders(row,packet))):null];
  }))));
 const boardPane=h('div',{id:'trend-board-table'},h('div',{class:'toolbar trend-toolbar'},
  h('strong',{},groups.find(row=>row[0]===group)?.[1]||'板块'),
  trendView.query||chosen!=='all'?button('清除筛选',()=>{trendView.query='';trendView.expanded=null;change('filter','all',false);},'text-button'):null,
  h('label',{class:'search'},icon('search',14),h('input',{id:'trend-search',type:'search',value:trendView.query,
   placeholder:'搜索板块名称或代码','aria-label':'搜索板块',...searchEvents('trend-search',()=>trendView.query,input=>{
    trendView.query=input.value;trendView.page=0;renderKeepFocus('trend-search',input.selectionStart);})})),
  h('label',{class:'trend-filter'},`${key} 日状态`,h('select',{'aria-label':'筛选趋势状态',onChange:e=>change('filter',e.target.value)},
   [['all','全部'],...totals.map(level=>[String(level),trendStates[level]]),['pending','待数据或待更新']].map(([value,label])=>
    h('option',{value,selected:chosen===value},label))))),
  matched.length?table:empty('没有匹配板块','可切换板块分类或清除筛选。','search'),
  h('div',{class:'equity-pagination'},h('span',{},`${matched.length} 个板块 第 ${page+1} / ${pageCount} 页`),
   h('div',{},h('button',{type:'button',class:'outline-button',disabled:page===0,onClick:()=>change('page',page-1)},'上一页'),
    h('button',{type:'button',class:'outline-button',disabled:page+1>=pageCount,onClick:()=>change('page',page+1)},'下一页'))));
 return h('div',{class:'trend-room'},title,h('div',{class:'toolbar trend-controls'},
  groups.length?segmented(groups,group,id=>change('group',id)):h('span',{},dates?'截至 '+dates:'交易日历待确认'),h('div',{class:'segmented','aria-label':'观察主周期'},
   trendWindows.map(n=>h('button',{type:'button',class:n===trendView.window?'active':'','aria-pressed':String(n===trendView.window),
    onClick:()=>change('window',n)},`${n} 日`)))),
  waiting?trendWait():trendOverview(packet,boards,groups.find(row=>row[0]===group)?.[1],snapshot,change,reveal),
  trendBrief(dates),panel('主要指数',dates?'日线截至 '+dates:null,indices),
  !waiting&&panel('板块整体与龙头',`${boards.filter(current).length} / ${boards.length} 个板块已有最新 ${key} 日判断`,boardPane),
  h('details',{class:'panel secondary-details trend-method','data-reader-key':'trend-method'},h('summary',{},'周期与分档规则'),
   h('div',{class:'mini-info'},h('p',{},'默认看 10 个交易日。5 日用于观察近期变化，20 日用于看更长一段走势。三列都以各标的最后一根可用日线为终点。'),
    h('p',{},'幅度分数是带方向的区间对数涨跌，除以此前 40 个交易日的典型日波动，再除以窗口天数的平方根。典型日波动取日对数涨跌绝对值的中位数除以 0.67449，至少需要 35 个有效日。'),
    h('p',{},'一致性为净变动绝对值占每日绝对变动总和的比例。幅度绝对值达到 0.75 且一致性达到 20% 时，按方向判为抖动下降或波动上升。幅度达到 1.75、一致性达到 40%，且至少 60% 的交易日同向时，判为大幅下降或快速上升。其他可计算情形归为波动。'),
    h('p',{},'板块整体使用对应的正式指数收盘。龙头在已核实完整成分名单中按官方指数权重排序，或在同日总市值覆盖至少 90% 时按已覆盖 A 股总市值排序。个股收益逐日使用除权昨收衔接。缺失日线和停牌保留为空。'),
    link('Kaufman 效率比的定义 ↗','https://ta-lib.org/functions/er.html'))));
}
function newsTone(n){const raw=n.sentiment,st=raw&&typeof raw==='object'?raw:{label:raw},method=String(n.sentiment_method||st.method||'');const model=/model|minimax|finbert|transformer|neural/i.test(method),rules=/rule|lexicon|keyword/i.test(method),methodLabel=model&&rules?'模型与规则综合':model?'金融文本模型':rules?'规则分析':'分析方式待确认';return h('div',{class:'news-tone-row'},h('span',{class:'tone-prefix'},'文本语气'),pill(sentimentLabel({...st,article_count:1}),sentimentClass(st)),h('span',{},methodLabel));}
function newsEntryTitle(kind,title){
 return h('div',{class:'news-entry-title'},h('span',{class:'news-kind','data-kind':kind},kind),title);
}
function newsEntryHeader(kind,title,url,...meta){
 return h('header',{class:'news-item-header'},newsEntryTitle(kind,h('h4',{class:'news-title'},link(title,url))),
  h('div',{class:'news-meta'},...meta));
}
function entrySummary(header,label,summary,...details){
 return h('div',{class:'news-ai-summary'},header,
  h('p',{class:'news-ai-lead'},h('span',{class:'news-ai-label'},label),summary),...details);
}
function newsSummaryCard(n,header,compact=false){
 const a=n.llm_analysis;if(a?.status!=='ready'||!a.summary)return null;
 const label=x=>({positive:'利好',negative:'利空',mixed:'影响分化',neutral:'中性',unknown:'待判断'})[x]||'待判断';
 const impacts=[...(Array.isArray(a.sector_impacts)?a.sector_impacts:[]),...(themeNewsLabel(n)?.impacts||[])],priority=x=>x.direction==='positive'||x.direction==='negative'?0:1;
 const highlights=impacts.filter(x=>['positive','negative','mixed'].includes(x.direction)).sort((x,y)=>priority(x)-priority(y)||(Number(y.confidence)||0)-(Number(x.confidence)||0)).slice(0,compact?3:5);
 return entrySummary(header,'全文摘要',a.summary,
  highlights.length?h('div',{class:'news-ai-impacts'},highlights.map(x=>pill(`${x.sector_name} ${label(x.direction)}`,x.direction==='positive'?'up':x.direction==='negative'?'down':''))):null,
  !compact&&(impacts.length||a.uncertainties?.length)?h('details',{class:'news-impact-details','data-reader-key':'analysis-'+n.id},h('summary',{},impacts.length>highlights.length?`全部 ${impacts.length} 个板块与影响依据`:'影响依据'),impacts.map(x=>h('div',{class:'news-impact-row'},h('strong',{},`${x.sector_name} ${label(x.direction)}`),h('p',{},x.reason),(x.evidence||[]).map(q=>h('blockquote',{},q)))),a.uncertainties?.length?h('p',{class:'inline-note'},a.uncertainties.join('；')):null):null);
}
function announcementPublished(row){
 return h('time',{datetime:row.published_at||row.date},announcementDateText(row.date,row.published_at));
}
// A regular refresh can reach readers in between publication of new rows and
// the corresponding digest. Revalidate briefly without scheduling a new analysis.
function digestFollowup(feed,next,prior){
 if(!prior||state.page!=='news'||next.trade_date!==chinaDay(new Date()))return;
 const same=next.trade_date===prior.trade_date;
 const d=next.news_digest,n=d?.current_article_count;
 if(feed===newsFeed&&newsPageView.section==='news'&&d?.status!=='temporarily_unavailable'&&
    n>(d?.article_count||0)&&n>(same?prior.news_digest?.current_article_count||0:0))return 12000;
 if(feed.key==='companyAnnouncements'&&announcementTabVisible()&&
    next.announcement_count>(same?prior.announcement_count||0:0)&&next.digest?.generated_at===prior.digest?.generated_at)return 25000;
}
function digestHeading(digest){
 const at=digest?.generated_at;
 const updated=chinaDay(at);
 const label=updated?`更新于 ${updated}${/^\d{4}-\d{2}-\d{2}$/.test(at)?'':' '+dateText(at,true)}`:
  digest?.date?`摘要日期 ${digest.date}`:null;
 return h('div',{class:'digest-heading'},h('h3',{},'摘要'),
  label?h('time',{class:'panel-subtitle',datetime:updated?at:digest.date},label):null);
}
function announcementDigest(latest){
 const today=latest?.today||chinaDay(new Date());
 const digest=latest?.digest;
 const byId=new Map([...(latest?.announcements||[]),...(latest?.digest_announcements||[])].map(row=>[row.id,row]));
 const checkedToday=latest?.days?.find(row=>row.date===today);
 return h('section',{class:'panel news-digest announcement-overview'},digestHeading(digest),
  digest?.summary?h('div',{class:'announcement-digest'},h('p',{class:'digest-lead'},digest.summary),
   h('details',{class:'secondary-details','data-reader-key':'announcement-digest-'+digest.date},h('summary',{},'摘要要点与公告原文'),
    h('p',{class:'inline-note'},'本次读取 '+digest.input_count+' 条公告标题'+
     (Number.isInteger(digest.covered_count)?'，当日累计确认送入摘要 '+digest.covered_count+' 条':'')+'。'),
    h('ul',{class:'announcement-list'},digest.items.map(point=>h('li',{},h('span',{},point.text),
     point.ids.map(id=>{const row=byId.get(id);return row?h('div',{},newsEntryTitle('公告',link(row.title,row.url)),
      h('div',{class:'announcement-meta panel-subtitle'},announcementPublished(row))):null;})))))):
   h('p',{class:'digest-lead'},latest?.announcements.length?'正在生成摘要':checkedToday?.complete?'暂无可汇总的公告':'正在读取公告'));
}

const announcementTopics=[
 ['监管与风险',/诉讼|仲裁|监管函|问询函|行政处罚|立案|退市|风险警示|重大风险|债务逾期|被执行|破产|违规担保/],
 ['业绩与分红',/业绩(?:快报|预告|说明会)|利润分配|权益分派|现金分红|派发股息|年度报告|季度报告|半年度报告|年报|季报/],
 ['股东与回购',/股份回购|回购股份|股票回购|增持|减持|权益变动|股份转让|股权转让|控制权|质押|解除限售|限售股/],
 ['并购与融资',/并购|收购|重组|合并|发行股份|发行股票|募集资金|募投|债券|可转债|融资券|定向增发|银行授信|对外担保/],
 ['经营进展',/中标|预中标|合同|订单|签订|投资设立|对外投资|项目进展|投产|获批|注册证|临床试验|取得专利|生产经营|产销|销售简报/],
 ['公司治理',/股东会|股东大会|董事|监事|高管|高级管理人员|总经理|离任|辞职|章程|议事规则|独立意见|会议决议|管理制度|聘任|法律意见书|股权激励/]
];
const announcementIndex=new WeakMap();
function announcementInfo(row){
 if(announcementIndex.has(row))return announcementIndex.get(row);
 const code=normalizeAnnouncementSearch(row.code);
 const stock=code.match(/^(\d{6})(?:\.(sh|sz|bj))?$/);
 const exchange=stock?.[2]||(stock?/^(60|68)/.test(stock[1])?'sh':/^(00|30)/.test(stock[1])?'sz':'bj':'');
 const ticker=stock?stock[1]+'.'+exchange+' '+exchange+stock[1]:'';
 const topic=announcementTopics.find(([,re])=>re.test(row.title))?.[0]||'其他';
 const info={index:normalizeAnnouncementSearch([row.name,code,ticker,row.title].join(' ')),topic};
 announcementIndex.set(row,info);
 return info;
}
function announcementMatches(row,terms){
 const {index}=announcementInfo(row);
 return terms.every(term=>index.includes(term));
}

function announcementFilter(matched,counts){
 const selected=newsPageView.announcementTopic||'';
 const list=[...announcementTopics.map(([name])=>name),'其他'];
 const filter=h('select',{id:'announcement-topic','aria-label':'按公告标题分类',onChange:e=>{
  newsPageView.announcementTopic=e.currentTarget.value;
  newsPageView.announcementPage=1;
  renderKeepFocus('announcement-topic');
 }},h('option',{value:''},'全部主题 '+matched.length),
   list.filter(value=>counts.has(value)||value===selected).map(value=>
     h('option',{value},value+' '+(counts.get(value)||0))));
 filter.value=selected;
 return h('label',{class:'trend-filter',title:'按公告标题归类，每条计入一个主题'},'主题',filter);
}

function askMedia(row,announcement=false){
 if(!relayOnly||state.demo||!row?.id||!row.title||row.credibility==='rumor'||row.llm_analysis?.fact_status==='rumor')return null;
 const kind=announcement?'公告':newsKind(row);
 const lead=Array.from(row.title.trim()).slice(0,36).join('');
 const prompt='请解读这条'+kind+'「'+lead+'」，区分已知事实、可能影响和不确定性。';
 return h('button',{type:'button',class:'news-read-with','aria-label':'请助手解读'+kind+' '+lead,onClick:()=>{
  const choice={id:row.id,kind:announcement?'announcements':'news',date:row.date||null};
  const detail={question:prompt,select:()=>{newsPageView.selectedStory=choice;}};
  window.dispatchEvent(new CustomEvent('guanlan:ask',{detail}));
 }},'问助手 ↗');
}

function channelFilter(rows){
 const counts=new Map();
 for(const row of rows)if(typeof row.source==='string'&&row.source)counts.set(row.source,(counts.get(row.source)||0)+1);
 if(newsPageView.channel&&!counts.has(newsPageView.channel))counts.set(newsPageView.channel,0);
 if(counts.size<2&&!newsPageView.channel)return null;
 const selector=h('select',{id:'news-source-filter','aria-label':'按资讯来源筛选',onChange:event=>{
   newsPageView.channel=event.currentTarget.value;newsPageView.quickPage=1;
   renderKeepFocus('news-source-filter');
  }},h('option',{value:''},'全部来源'),
   [...counts].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0],'zh-CN')).map(([name,count])=>
    h('option',{value:name},name+' '+count)));
 selector.value=newsPageView.channel||'';
 return selector;
}

const storyRows=new WeakMap();
function storyCard(record,attrs,...children){
 const next=h('article',attrs,...children);
 const old=typeof document!=='undefined'&&document.getElementById?.(attrs.id);
 // Preserve the scroll target when a disclosure analysis arrives after the
 // headline. Refresh listeners too when the underlying record has changed.
 if(old?.matches?.('article.news-item')&&old.getAttribute('data-disclosure')===(attrs['data-disclosure']??null)){
  if(storyRows.get(old)!==record||!old.isEqualNode(next))old.replaceChildren(...Array.from(next.childNodes));
  storyRows.set(old,record);
  return old;
 }
 storyRows.set(next,record);
 return next;
}
function readingRange(analysis){
 if(analysis.basis!=='original')return analysis.source_chars>0?'引文来自公告标题':'仅据公告标题';
 const pages=Array.isArray(analysis.pages)?[...new Set(analysis.pages.filter(v=>Number.isInteger(v)&&v>0&&v<=10000))]:[];
 const chars=Number.isInteger(analysis.source_chars)&&analysis.source_chars>0?analysis.source_chars.toLocaleString('zh-CN')+' 字符':'';
 return ['公告原文节选',
  pages.length?'第 '+pages.slice(0,8).join('、')+' 页'+(pages.length>8?'等':''):'',
  chars].filter(Boolean).join(' ');
}
function announcementAnalysisCard(row){
 const analysis=newsPageView.analyses.get(row.date)?.data?.items[row.id];
 const topic=announcementInfo(row).topic;
 const header=newsEntryHeader('公告',row.title,row.url,topic!=='其他'?pill(topic):null,
  h('span',{},[row.name,row.code].filter(Boolean).join(' ')),announcementPublished(row),
  row.in_digest===true?pill('摘要已读标题'):null,analysis?null:pill('待解读'),askMedia(row,true));
 if(!analysis)return storyCard(row,{class:'news-item',id:'announcement-'+row.id,'data-disclosure':row.date},header);
 const impacts=[[row.name||row.code,analysis.stock]];
 if(analysis.sector)impacts.push([analysis.sector.name,analysis.sector]);
 const label=(name,effect)=>`${name} ${announcementDirections[effect.direction][0]}`;
 return storyCard(row,{class:'news-item',id:'announcement-'+row.id,'data-disclosure':row.date},entrySummary(header,'公告摘要',analysis.summary,
   h('div',{class:'news-ai-impacts'},impacts.map(([name,effect])=>pill(label(name,effect),announcementDirections[effect.direction][1]))),
   h('details',{class:'news-impact-details','data-reader-key':'announcement-analysis-'+row.id},
    h('summary',{},'影响依据 '+readingRange(analysis)),
    impacts.map(([name,effect])=>h('div',{class:'news-impact-row'},h('strong',{},label(name,effect)),h('p',{},effect.reason))),
    h('div',{class:'news-impact-row'},h('blockquote',{},analysis.evidence)))));
}
// Keep the same native search field through background data and layout
// refreshes. Its listeners read current state, never the first response.
function currentSearch(id,value){
 const input=typeof document!=='undefined'&&document.getElementById?.(id);
 return input&&input.value===(value||'')&&input.closest?.('label.search')||null;
}
function noticeReader(latest,target){
 const {day,id}=target;
 const feed=day?(day===latest?.trade_date?latest:newsPageView.documents.get(day)):state.announcementWeek;
 const failed=day?newsPageView.error===day:publications.get('announcementWeek')?.failures;
 if(day&&!feed&&!failed&&newsPageView.loading!==day)loadAnnouncementDocument(day);
 // A shared link must resolve to exactly one public disclosure. Never fall
 // through to another company, a similarly titled notice or an old summary.
 const rows=feed?.announcements?.filter(row=>row.id===id&&(!day||row.date===day))||[];
 const row=rows.length===1?rows[0]:null;
 newsPageView.analysisDays=row?[row.date]:[];
 const back=button('全部公告',()=>{
  history.replaceState(null,'',directoryRoute('news-announcements'));
  newsPageView.selectedStory=null;
  renderAfterRefresh();loadVisibleDirectoryFeeds();
  document.getElementById('announcement-search')?.focus({preventScroll:true});
 },'outline-button');
 const retry=()=>{if(day){newsPageView.error=null;renderAfterRefresh();}
  else{const job=publications.get('announcementWeek');if(job)job.retryAt=0;refreshFeed(announcementWeekFeed);}};
 return panel('公告详情',row?[row.name,row.code,row.date].filter(Boolean).join(' '):day,
  row?h('div',{class:'news-list'},announcementAnalysisCard(row)):
   failed?h('div',{},empty('公告暂未载入'),button('重新读取',retry,'text-button')):
   feed?empty('该日期或本周目录中未找到这份公告','可在全部公告中按公司或标题检索。'):
   h('p',{class:'inline-note',role:'status'},'正在读取这份公告…'),back);
}
function announcementPanel(latest){
 const direct=noticeLink();
 if(direct)return noticeReader(latest,direct);
 const selected=newsPageView.announcementDate||latest?.trade_date;
 const archived=Boolean(latest&&selected!==latest.trade_date);
 const feed=archived?newsPageView.documents.get(selected):latest;
 const query=normalizeAnnouncementSearch(newsPageView.announcementQuery);
 const week=state.announcementWeek?.week_start===latest?.week_start?state.announcementWeek:null;
 const weekly=Boolean(query)||newsPageView.announcementWholeWeek;
 const terms=query.split(/\s+/);
 const matched=weekly?(week?.announcements||[]).filter(row=>!query||announcementMatches(row,terms)):feed?.announcements||[];
 const topic=newsPageView.announcementTopic,counts=new Map();
 const rows=matched.filter(row=>{
  const name=announcementInfo(row).topic;
  counts.set(name,(counts.get(name)||0)+1);
  return !topic||name===topic;
 });
 const total=Math.max(1,Math.ceil(rows.length/newsPageSize));
 const current=Math.min(newsPageView.announcementPage,total);
 const page=rows.slice((current-1)*newsPageSize,current*newsPageSize);
 newsPageView.analysisDays=[...new Set(page.map(row=>row.date))];
 const onSearch=input=>{
  const value=input.value;
  if(value===newsPageView.announcementQuery)return;
  newsPageView.announcementQuery=value;
  newsPageView.announcementPage=1;
  const width=input.selectionStart;
  renderKeepFocus('announcement-search',width);
  if(normalizeAnnouncementSearch(value)&&(!state.announcementWeek||state.announcementWeek.week_start!==state.companyAnnouncements?.week_start))
   refreshFeed(announcementWeekFeed);
 };
 const lookup=currentSearch('announcement-search',newsPageView.announcementQuery)||h('label',{class:'search announcement-search'},icon('search',14),h('input',{
  id:'announcement-search',type:'search',placeholder:'搜索本周公司名、股票代码或公告标题','aria-label':'搜索本周公告',
  value:newsPageView.announcementQuery,
  ...searchEvents('announcement-search',()=>newsPageView.announcementQuery,onSearch),
 }));
 const weekIssue=publications.get('announcementWeek')?.failures;
 const status=weekly?(week?(week.complete?`本周匹配 ${rows.length} 条`:`本周已收录公告中匹配 ${rows.length} 条`):
  weekIssue?'本周公告暂未载入':'正在读取本周公告'):
  feed?`${feed.trade_date} ${rows.length} 条`:newsPageView.error===selected?'公告列表暂未加载':'正在读取公告';
 return h('div',{},announcementDigest(latest),
  h('div',{class:'toolbar announcement-toolbar'},lookup,announcementFilter(matched,counts),!query&&latest?.days?.length?h('label',{class:'trend-filter'},'披露日期',
    h('select',{id:'announcement-date','aria-label':'公告披露日期',onChange:e=>selectAnnouncementDate(e.target.value)},
     h('option',{value:'week',selected:Boolean(weekly)},'本周全部'),
     latest.days.map(row=>h('option',{value:row.date,selected:!weekly&&row.date===selected},`${row.date} ${row.count} 条`)))):null),
  h('div',{id:'announcement-results',tabindex:-1},panel('上市公司公告',h('span',{'aria-live':'polite'},status),
   page.length?h('div',{class:'news-list'},page.map(announcementAnalysisCard),
    listPager(current,total,'公告页码',n=>changeListPage('announcementPage',n,'announcement-results'))):
    topic&&(weekly?week:feed)?empty('所选主题没有匹配公告','试试其他主题或选择全部主题。'):
    weekly&&week?empty('没有匹配公告'):weekly&&weekIssue?
     button('重试',()=>{const job=publications.get('announcementWeek');if(job)job.retryAt=0;refreshFeed(announcementWeekFeed);},'text-button'):
     !weekly&&newsPageView.error===selected?button('重试',()=>selectAnnouncementDate(selected),'text-button'):null)));
}

async function selectAnnouncementDate(day){
 if(day==='week'){
  newsPageView.announcementWholeWeek=true;
  newsPageView.announcementPage=1;
  renderKeepFocus('announcement-date');
  refreshFeed(announcementWeekFeed);
  return;
 }
 newsPageView.announcementWholeWeek=false;
 if(!dateKey(day)||!state.companyAnnouncements?.days?.some(row=>row.date===day))return;
 newsPageView.announcementDate=day;
 newsPageView.announcementPage=1;
 newsPageView.error=null;
 if(day===state.companyAnnouncements.trade_date||newsPageView.documents.has(day)||newsPageView.loading===day){
  renderAfterRefresh();
  return;
 }
 const job=loadAnnouncementDocument(day);
 renderAfterRefresh();
 return job;
}
async function loadAnnouncementDocument(day){
 if(!dateKey(day)||newsPageView.loading===day)return;
 newsPageView.loading=day;
 try{
  const response=await fetchPublished(`./data/company-announcements/${day}.json`,{cache:'no-cache'});
  if(!response.ok)throw responseError(response);
  const data=await response.json();
  if(data.trade_date!==day||data.source!=='tencent_announcements'||!validAnnouncements(data))throw Error('invalid announcements');
  newsPageView.documents.set(day,data);
 }catch{
  if(newsPageView.announcementDate===day||noticeLink()?.day===day)newsPageView.error=day;
 }finally{
  if(newsPageView.loading===day)newsPageView.loading=null;
  if(announcementTabVisible()&&(newsPageView.announcementDate===day||noticeLink()?.day===day))renderAfterRefresh();
 }
}
// Keep native disclosure and keyboard behavior. Lay out the expanded card
// once and move only the following rows that actually changed position.
// Animating height on a long news page invalidates the timeline every frame.
const digestMotion=new WeakMap();
function toggleDigest(event){
 const summary=event.currentTarget,box=summary.parentElement;
 const card=box.closest('.news-digest'),desk=card?.parentElement;
 if(event.defaultPrevented||!desk?.parentElement||!box.animate)return;
 const running=digestMotion.get(card),motion=matchMedia('(prefers-reduced-motion: reduce)');
 if(motion.matches||document.hidden||!CSS.supports('clip-path','inset(0 round 15px)')){
  running?.finish();
  return;
 }
 event.preventDefault();
 if(running?.box===box){
  running.open=!running.open;
  box.toggleAttribute('data-closing',!running.open);
  for(const effect of running.effects)effect.reverse();
  return;
 }
 running?.finish();

 const body=summary.nextElementSibling,opening=!box.open;
 // On a phone, the second control and the policy card stack vertically.
 // On a wide layout a taller adjacent card may absorb some or all growth.
 const neighbors=[box,box.parentElement,card,desk].flatMap(node=>
  [...node.parentElement.children].filter(sibling=>sibling!==node));
 function geometry(){
  return {box:box.getBoundingClientRect().height,card:card.getBoundingClientRect().height,
   tops:neighbors.map(node=>node.getBoundingClientRect().top+window.scrollY)};
 }
 if(!opening)box.open=false;
 const small=geometry();
 box.open=true;
 const large=geometry();
 if(large.box<=small.box){box.open=opening;return;}

 // Ease out toward either rest position. A quick second tap still
 // reverses the original timeline at the exact current frame.
 const duration=240,easing='cubic-bezier(.24,.46,.26,1)';
 const effects=[],edges=[];
 function play(node,frames){
  const [start,end]=opening?frames:frames.reverse();
  // WebKit can release a composited translation one frame before the clip
  // finishes. Hold the final transform until the clip commits native layout.
  const length=effects.length?duration+64:duration;
  const keyframes=[{...start,easing},{...end,offset:duration/length}];
  if(length>duration)keyframes.push(end);
  effects.push(node.animate(keyframes,{duration:length,fill:'both'}));
 }
 const state={box,open:opening,effects,finish};
 function finish(){
  if(digestMotion.get(card)!==state)return;
  digestMotion.delete(card);
  motion.removeEventListener?.('change',finish);
  document.removeEventListener('visibilitychange',finish);
  window.removeEventListener('resize',finish);
  box.open=state.open;
  box.removeAttribute('data-moving');box.removeAttribute('data-closing');
  for(const edge of edges)edge.remove();
  for(const effect of effects)effect.cancel();
 }
 digestMotion.set(card,state);
 box.toggleAttribute('data-closing',!opening);
 box.setAttribute('data-moving','');
 // The bottom rim follows the reveal without resizing or scaling text.
 function reveal(node,delta,radius){
  if(delta<=0)return;
  const inset=bottom=>'inset(0 0 '+bottom+'px 0 round '+radius+'px)';
  play(node,[{clipPath:inset(delta)},{clipPath:inset(0)}]);
  const edge=h('span',{class:'digest-rim','aria-hidden':true});
  node.append(edge);edges.push(edge);
  play(edge,[{transform:'translateY('+(-delta)+'px)'},{transform:'none'}]);
 }
 reveal(box,large.box-small.box,15);
 reveal(card,large.card-small.card,16);
 neighbors.forEach((node,i)=>{
  const shift=small.tops[i]-large.tops[i];
  if(shift)play(node,[{transform:'translateY('+shift+'px)'},{transform:'none'}]);
 });
 play(body,[{opacity:0,transform:'translateY(-7px)'},{opacity:1,transform:'none'}]);
 // Commit before the next paint. A queued finish event may arrive one
 // frame after WebKit has stopped applying a composited translation.
 effects[0].finished.then(finish,finish);
 motion.addEventListener?.('change',finish);
 document.addEventListener('visibilitychange',finish);
 window.addEventListener('resize',finish);
}


function newsDigestCard(d){
 const a=[d.news_digest,d.previous_news_digest,d.news_backfill_digest].filter(item=>item?.summary)
  .sort((a,b)=>(b.date||'').localeCompare(a.date||'')||(quoteTime(b.generated_at)||0)-(quoteTime(a.generated_at)||0))[0]||d.news_digest||{};
 const ready=Boolean(a.summary);
 const articles=new Map(d.news.map(article=>[article.id,article]));
 const cited=row=>(row.article_ids||[]).map(id=>articles.get(id)).filter(Boolean);
 const proof=(row,kind,index)=>{
  const evidence=cited(row);
  if(!evidence.length)return null;
  const key=['digest',a.date,kind,index,...(row.article_ids||[])].join('-');
  return h('details',{class:'digest-evidence','data-reader-key':key},
    h('summary',{},evidence.length+' 条资讯依据'),evidence.map(n=>h('div',{class:'digest-source',
     style:Number.isFinite(n.article_text_characters)&&n.article_text_characters>0?'--story-chars:'+Math.min(800,n.article_text_characters):null},
     h('small',{},[newsKind(n),n.source,n.published_at?dateText(n.published_at):''].filter(Boolean).join(' ')),
     n.article_text_url?newsTextCard(n,n.title,key+'-'+n.id):link(n.title,n.url))));
 };
 const section=(title,key,cls)=>!a[key]?.length?null:h('details',{class:'digest-column','data-tone':cls,'data-reader-key':'digest-'+a.date+'-'+key},
  h('summary',{class:cls,onClick:toggleDigest},h('span',{},title),h('small',{},a[key].length+' 项')),
  h('div',{class:'digest-pane'},a[key].map((row,i)=>{
   const direction=key==='positives'?'positive':'negative';
   const inferred=cited(row).flatMap(n=>(n.llm_analysis?.sector_impacts||[]).filter(x=>x.direction===direction).map(x=>x.sector_name));
   const sectors=[...new Set(row.sectors?.length?row.sectors:inferred)].filter(Boolean);
   return h('div',{class:'digest-point'},h('p',{},row.text),sectors.length?h('div',{class:'digest-sectors'},
    h('span',{},'影响板块'),sectors.map(name=>pill(name,cls))):null,proof(row,key,i));
  })));
 const count=a.article_count||0,received=a.current_article_count;
 const newCount=ready&&a.date===chinaDay(new Date())&&received>count?received-count:0;
 const prior=Number.isSafeInteger(a.prior_reference_count)?a.prior_reference_count:0;
 const scope=[count?'当日已读 '+count+' 条':'',a.major_news_count?'含要闻 '+a.major_news_count+' 条':'',prior?'参考此前资讯 '+prior+' 条':'',
  newCount?newCount+' 条未纳入':''].filter(Boolean).join(' ');
 const coverage=ready?scope||'摘要范围':'已收录 '+(received||0)+' 条';
 return h('section',{class:'panel news-digest'},digestHeading(ready?a:null),
 ready?h('p',{class:'digest-lead'},a.summary):h('p',{class:'digest-lead'},a.status==='temporarily_unavailable'?'摘要暂缓更新，可先浏览下方资讯。':received?'正在汇总最新资讯':'等候当日资讯'),
 ready&&a.global_events?.length?h('details',{class:'digest-global','data-reader-key':'digest-global-'+a.date},
  h('summary',{},h('strong',{},'全球要闻 '+a.global_events.length+' 件'),
   a.window_start?h('span',{},'自 '+dateText(a.window_start)+' 起'):null),
  h('ul',{},a.global_events.map((row,i)=>h('li',{},h('p',{},row.text),proof(row,'global',i))))):null,
 ready&&Array.isArray(a.policy_sources)&&a.policy_sources.length?h('details',{class:'digest-evidence','data-reader-key':'digest-official-'+a.date},
  h('summary',{},'摘要引用的政策原文'),a.policy_sources.map(row=>h('p',{},link(row.title,row.url),' '+row.source+' '+row.date))):null,
 h('details',{class:'digest-coverage','data-reader-key':'digest-count-'+a.date},
  h('summary',{},coverage),
  ready&&count?h('p',{},'当日材料中，'+(a.fulltext_analysis_count||0)+' 条有单篇全文分析，'+(a.fulltext_source_count||0)+' 条使用来源全文，其余依据标题或摘要。'):null,
  ready&&prior&&a.window_start?h('p',{},'本次还参考了 '+dateText(a.window_start)+' 至当日零时前的资讯。'):null,
  a.status==='temporarily_unavailable'?h('p',{},'分析服务暂缓，恢复后将更新。'):
   a.status==='updating'?h('p',{},'新资讯正在汇总。'):null,
  a.retry_after&&new Date(a.retry_after)>new Date()?h('p',{},'下次可重试时间 '+dateText(a.retry_after)):null),
 ready&&(a.positives?.length||a.risks?.length)?h('div',{class:'digest-columns'},section('重点利好','positives','up'),section('主要风险','risks','down')):null,
 ready&&(a.watch||[]).length?h('details',{class:'digest-watch','data-reader-key':'watch-'+a.date},h('summary',{},'后续观察'),a.watch.map((row,i)=>h('div',{},h('p',{},row.text),proof(row,'watch',i)))):null);
}

function newsQueueNote(n){
 if(n.analysis_queue!=='tencent_news')return null;
 const labels={pending:'单篇待分析',waiting_body:'正文待补',retry:'分析待重试',provider_cooldown:'分析暂缓'};
 const label=labels[n.llm_status];
 if(!label)return null;
 const retry=newsPublishedTime(n.analysis_retry_at);
 return retry!==null&&retry>Date.now()&&['retry','provider_cooldown'].includes(n.llm_status)?label+' '+dateText(retry)+' 后可重试':label;
}
function newsItem(n,d,compact=false){
 const published=newsPublishedTime(n.published_at);
 const ready=n.llm_analysis?.status==='ready'&&Boolean(n.llm_analysis.summary);
 const queueNote=ready?null:newsQueueNote(n);
 const credibility={official:['官方发布','official'],reliable:['可靠媒体','reliable'],trusted:['可靠媒体','reliable'],media:['媒体报道','reliable'],unverified:['待核实来源','rumor'],rumor:['传言 未核实','rumor']}[n.credibility]||['待核实','rumor'];
 const impact={positive:['潜在利好','up'],negative:['潜在利空','down'],neutral:['中性',''],uncertain:['影响待判断','']}[n.impact]||['影响待判断',''];
 const transmission=Array.isArray(n.transmission)?n.transmission:[];
 const method=!ready&&n.analysis_method==='keyword_rules'?'关键词线索':null;
 const header=newsEntryHeader(newsKind(n),n.title||'无标题',n.url,pill(...credibility),h('span',{},n.source||'未知来源'),
  h('time',{datetime:published===null?'':n.published_at},published===null?'发布时间未确认':dateText(/^\d{4}-\d{2}-\d{2}$/.test(n.published_at)?n.published_at:published)),
  !compact&&n.cited_in_digest===true?pill('摘要引用'):!compact&&n.in_digest===true?pill('摘要已读'):null,queueNote?pill(queueNote):null,!compact?askMedia(n):null);
 const intro=(n.title||'').replace(/…$/,'').trim();
 let lead=n.summary||'';
 if(intro.length>10&&lead.startsWith(intro)){
  const rest=lead.slice(intro.length);
  if(/^[。！？!?]/.test(rest))lead=rest.slice(1).trim();
  else if(n.title.endsWith('…')&&n.article_text_url)lead='';
 }
 const preview=lead.length>145?lead.slice(0,145).replace(/[,，、：。\s]+$/,'')+'…':lead;
 const card=storyCard(n,{class:'news-item',id:'news-'+n.id,tabindex:-1},ready?newsSummaryCard(n,header,compact):header,
  !compact&&preview&&!ready&&preview!==n.title?h('p',{class:'news-summary'},preview):null,ready||!n.sentiment?null:newsTone(n),
  h('div',{class:'tags'},ready||!n.impact?null:pill(...impact),ready?null:(n.sector_ids||[]).filter(id=>d.sectors.some(x=>x.id===id)||(state.data?.sectors||[]).some(x=>x.id===id)).slice(0,3).map(id=>pill(sectorName(id,d))),n.category&&n.category!=='财经快讯'?pill(n.category):null),
  ready||!transmission.length&&!n.relevance_note?null:transmission.length?h('div',{class:'chain'},transmission.map((x,i)=>[i?h('b',{},'→'):null,h('span',{},x)])):h('div',{class:'chain'},n.relevance_note),
  !ready&&n.relevance_note&&transmission.length?h('p',{class:'relevance-note'},n.relevance_note):null,!compact?newsTextCard(n):null,
  !compact&&method?h('p',{class:'inline-note'},method):null);
 const poll=window.GuanlanArrival?.n;
 const prior=poll&&publications.get('cloudNews')?.previous;
 if(prior&&n.id&&!compact&&!card.isConnected&&
    state.cloudNews?.articles.some(item=>item.id===n.id&&item.published_at===n.published_at)&&
    !prior.articles.some(item=>item.id===n.id)&&!prior.recent_articles?.some(item=>item.id===n.id)){
  // A date alone is insufficient. first_seen_at can be a poll-start timestamp.
  poll(card.querySelector('.news-title'),/[T ]\d\d:\d\d:\d\d/.test(n.published_at||'')?published:null);
 }
 return card;
}

const newsTones=[['positive','偏正面'],['negative','偏负面'],['neutral','中性'],['mixed','分化'],['uncertain','不确定']];

function todayInsights(day){
 const data=state.marketInsights;
 return !state.demo&&data?.trade_date===day?data:null;
}
function themeNewsLabel(article){
 const labels=todayInsights(chinaDay(article.published_at))?.article_labels;
 return labels&&Object.hasOwn(labels,article.id)?labels[article.id]:null;
}

function relatedNewsSectors(article){
 const analysis=article.llm_analysis;
 const impacts=analysis?.status==='ready'&&Array.isArray(analysis.sector_impacts)?analysis.sector_impacts:[];
 return new Set([...(article.sector_ids||[]),...impacts.map(row=>row?.sector_code),...(themeNewsLabel(article)?.impacts||[]).map(row=>row.sector_code)]);
}

function datedNews(article,day,now){
 const published=newsPublishedTime(article.published_at);
 return published!==null&&published<=now.getTime()&&chinaDay(published)===day;
}

function sectorNewsSummary(d,day,now){
 const counts=()=>Object.fromEntries(newsTones.map(([key])=>[key,0]));
 const packet=todayInsights(day);
 const themes=(packet?.themes.boards||[]).map(row=>({id:row.code,name:row.name,taxonomy:'THS',
  ranking:state.sectorHot?.trade_date===day?state.sectorHot.items.find(item=>item.code===row.code):undefined,
  reference:state.sectorReference?.quotes[row.code]}));
 const rows=new Map([...d.sectors.filter(isCanonicalSector),...themes].map(sector=>[sector.id,
  {sector,count:0,tones:counts(),impact:counts()}]));
 const dated=d.news.filter(article=>datedNews(article,day,now)&&article.credibility!=='rumor'&&article.llm_analysis?.fact_status!=='rumor');
 let related=0,labeled=0;
 for(const article of dated){
  const ids=[...relatedNewsSectors(article)].filter(id=>rows.has(id));
  if(!ids.length)continue;
  related++;
  const analysis=article.llm_analysis;
  const label=themeNewsLabel(article);
  const sensed=analysis?.status==='ready'?analysis.tone:label?.tone;
  const tone=sensed==='unknown'?'uncertain':sensed;
  if(newsTones.some(([key])=>key===tone))labeled++;
  for(const id of ids){
   const row=rows.get(id);
   row.count++;
   if(Object.hasOwn(row.tones,tone))row.tones[tone]++;
  }
  const effects=[...(analysis?.status==='ready'&&Array.isArray(analysis.sector_impacts)?analysis.sector_impacts:[]),...(label?.impacts||[])];
  const bySector=new Map();
  for(const effect of effects){
   if(!effect||!rows.has(effect.sector_code))continue;
   if(!bySector.has(effect.sector_code))bySector.set(effect.sector_code,new Set());
   const directions=bySector.get(effect.sector_code);
   const direction=effect.direction==='unknown'?'uncertain':effect.direction;
   if(Object.hasOwn(rows.get(effect.sector_code).impact,direction))directions.add(direction);
  }
  for(const [id,directions] of bySector){
   const row=rows.get(id);
   if(directions.size)row.impact[directions.size===1?[...directions][0]:'uncertain']++;
  }
 }
 return {rows:[...rows.values()],total:dated.length,related,labeled,themeCount:themes.length,themeCoverage:packet?.theme_coverage};
}

function newsBoardChange(sector,day,now){
 if(sector.taxonomy==='THS'){
  const ref=sector.reference;
  if(ref?.quote_date===day&&finite(ref.change_pct))return {value:ref.change_pct,label:'同花顺收盘'};
  if(sector.ranking&&finite(sector.ranking.change_pct))return {value:sector.ranking.change_pct,label:'同花顺热榜 '+snapshotTime(state.sectorHot)};
  return {value:null,label:'暂无当日行情'};
 }
 const shown=sectorQuote(sector,now),own=shown.quote,signal=sectorSignal(sector,shown);
 const estimate=sector.intraday_estimate;
 if(shown.estimate&&shown.day===day)return {value:shown.value,signal,label:`${estimateLabel(estimate)} ${dateText(estimate.quote_timestamp,true)}`};
 if(!shown.proxy&&own.trusted&&own.day===day&&finite(own.change_pct))return {value:own.change_pct,signal,label:own.daily?'正式收盘':own.label};
 return {value:null,label:own.day&&own.day!==day?'当日行情待更新':'暂无当日行情'};
}

function newsToneBar(row){
 if(!row.count)return h('span',{class:'panel-subtitle'},'今日暂无关联资讯');
 const missing=row.count-Object.values(row.tones).reduce((a,b)=>a+b,0);
 const tones=[...newsTones,['pending','待分析']];
 const values={...row.tones,pending:missing};
 const description=tones.filter(([key])=>values[key]).map(([key,label])=>`${label} ${values[key]}`).join(' ');
 return h('div',{},h('div',{class:'news-tone-bar','aria-hidden':'true'},
  tones.filter(([key])=>values[key]).map(([key])=>h('span',{class:`news-tone-${key}`,
   style:`width:${100*values[key]/row.count}%`,'aria-hidden':'true'}))),h('span',{class:'news-tone-counts'},description));
}

function newsSectorPanel(d,day,now){
 const summary=sectorNewsSummary(d,day,now);
 if(!summary.rows.length)return null;
 const selected=newsOverview.sort,scope=newsOverview.scope;
 const rows=summary.rows.filter(row=>scope==='all'||(row.sector.taxonomy==='THS')===(scope==='ths'))
  .map(row=>({...row,change:newsBoardChange(row.sector,day,now)}));
 rows.sort((a,b)=>{
  if(selected==='gain'||selected==='loss'){
   if(a.change.value===null||b.change.value===null)return Number(b.change.value!==null)-Number(a.change.value!==null);
   if(a.change.value!==b.change.value)return (selected==='gain'?-1:1)*(a.change.value-b.change.value);
  }
  return b.count-a.count||a.sector.name.localeCompare(b.sector.name,'zh-CN');
 });
 const legends=[...newsTones,['pending','待分析']];
 const coverage=summary.themeCoverage;
 return panel('板块资讯可视化',`${day} 申万一级 ${summary.rows.length-summary.themeCount} 同花顺热门 ${summary.themeCount} ${summary.total} 条已知发布时间的资讯`,
  h('div',{},h('div',{class:'news-sector-tools'},h('div',{class:'news-sector-counts'},
    h('span',{},h('strong',{},summary.related),' 条关联板块'),h('span',{},h('strong',{},summary.labeled),' 条已判情绪'),
    h('span',{},h('strong',{},rows.filter(row=>row.count).length),' 个板块有消息'),
    coverage&&summary.themeCount?h('span',{},`同花顺已判断 ${coverage.reviewed}/${coverage.eligible} 条`):null),
   summary.themeCount?h('label',{class:'trend-filter'},'范围',h('select',{'aria-label':'板块资讯范围',onChange:e=>{newsOverview.scope=e.target.value;render();}},
    [['all','全部板块'],['sw','申万一级'],['ths','同花顺热门']].map(([key,label])=>h('option',{value:key,selected:key===scope},label)))):null,
   h('label',{class:'trend-filter'},'排列',h('select',{'aria-label':'板块资讯排列',onChange:e=>{newsOverview.sort=e.target.value;render();}},
    [['volume','按消息量'],['gain','今日涨幅优先'],['loss','今日跌幅优先']].map(([key,label])=>h('option',{value:key,selected:key===selected},label))))),
   h('div',{class:'news-tone-legend'},legends.map(([key,label])=>h('span',{},h('i',{class:`news-tone-${key}`,'aria-hidden':'true'}),label))),
   h('div',{id:'news-sector-scroll',class:'table-wrap news-sector-scroll',tabindex:0,
    'data-list-scroll':'sector-news','aria-label':'板块资讯情绪与当日涨跌幅'},h('table',{class:'news-sector-table'},
    h('thead',{},h('tr',{},['板块 / 资讯数','关联资讯情绪','板块影响','今日涨跌幅'].map(label=>h('th',{scope:'col'},label)))),
    h('tbody',{},rows.map(row=>{
     const {sector,change,impact}=row;
     const effects=newsTones.filter(([key])=>impact[key]).map(([key,label])=>`${label} ${impact[key]}`).join(' ');
     return h('tr',{},h('th',{scope:'row'},row.count?h('button',{class:'sector-name',type:'button',onClick:()=>{
      newsOverview.sector=sector.id;newsPageView.quickPage=1;newsPageView.channel='';state.newsFilter='全部';state.newsSearch='';
      if(newsPageView.section==='news-sectors')selectNewsSection('news');else render();
      document.getElementById('news-sector-filter')?.scrollIntoView({block:'start'});
     }},sector.name):sector.name,signalBadge(change.signal),h('small',{class:'panel-subtitle'},(sector.taxonomy==='THS'?'同花顺热门 ':'')+`${row.count} 条`)),
      h('td',{},newsToneBar(row)),h('td',{},effects||(sector.taxonomy==='THS'?(coverage?.reviewed<coverage?.eligible?'分析更新中':'未发现明确关联'):'—')),h('td',{},h('strong',{class:`numeric ${sign(change.value)}`},pct(change.value)),
       h('small',{class:'panel-subtitle'},change.label)));
    })))),h('p',{class:'news-sector-note'},'情绪概括关联资讯的语气，板块影响按每条消息对该行业的判断计数。同一条资讯可能关联多个板块。')),
  null,'news-sector-panel');
}

function industryRelations(sec){const hasLinks=[sec.upstream,sec.drivers,sec.downstream].some(rows=>Array.isArray(rows)&&rows.length);return panel('产业关联','仅展示已核实关系',hasLinks?h('div',{class:'mini-info'},h('div',{},'上游　',...(sec.upstream||[]).map(x=>pill(x))),h('div',{class:'divider'}),h('div',{},'核心驱动　',...(sec.drivers||[]).map(x=>pill(x))),h('div',{class:'divider'}),h('div',{},'下游　',...(sec.downstream||[]).map(x=>pill(x)))):h('div',{class:'mini-info'},'尚无已核实的产业链关系；可先查看上方关联消息与证据。'));}
function sectors(d){
 const ths=usingThsRadar(),taxonomy=ths?'ths':state.taxonomy,today=chinaDay(new Date());
 const exchange=taxonomy==='sse'&&relayOnly&&!state.demo;
 const directory=ths?thsDirectory(today):exchange?exchangeRows(d):d.sectors;
 if(exchange&&!exchangeFilters.some(([id])=>id===radarView.kind))radarView.kind='exchange';
 const tech=ths&&radarView.kind==='tech',hot=ths&&radarView.kind==='hot';
 const mode=tech||hot?radarView.kind:taxonomy;
 const listed=tech?thsTechnology(directory):hot?directory.filter(s=>s.ranking).sort((a,b)=>a.ranking.rank-b.ranking.rank).slice(0,10):directory;
 const query=searchKey(state.search),favorites=window.GuanlanFavorites;
 const matches=listed.filter(sector=>(state.group!=='我的收藏'||favorites?.has('sector',sector.id))&&
  (!(ths||exchange)||tech||hot||radarView.kind==='all'||boardKind(sector)===radarView.kind)&&
  (!query||(sector.searchText||searchKey([sector.name,sector.code,sector.id,...(sector.keywords||[])].join(' '))).includes(query)));
 const comparison=sectorComparison(matches,s=>ths?thsRadarQuote(s,today):sectorQuote(s));
 const rows=tech||hot?matches.map(sector=>({sector,q:thsRadarQuote(sector,today)})):comparison.rows;
 if(!tech&&!hot&&state.sort==='name')rows.sort((a,b)=>a.sector.name.localeCompare(b.sector.name,'zh-CN'));
 else if(!ths&&state.sort==='cap')rows.sort((a,b)=>(Number(b.sector.market_cap)||0)-(Number(a.sector.market_cap)||0));
 const pageSize=20,pages=Math.max(1,Math.ceil(rows.length/pageSize));
 const requested=radarView.jump&&rows.findIndex(({sector})=>sector.id===radarView.jump);
 if(requested>=0&&radarView.jump){radarView.page=Math.floor(requested/pageSize);state.selected=radarView.jump;radarView.jump=null;}
 const page=Math.min(radarView.page,pages-1);
 const shown=ths||exchange?rows.slice(page*pageSize,(page+1)*pageSize):rows;
 const sec=(shown.find(({sector})=>sector.id===state.selected)||shown[0])?.sector;
 state.selected=sec?.id||null;
 const switchTaxonomy=value=>{
  if(mode===value)return;
  radarView.ths=['ths','tech','hot'].includes(value);
  state.taxonomy=radarView.ths?'sse':value;
  radarView.kind=value==='sse'?'exchange':value==='ths'?'industry':value;
  radarView.jump=null;radarView.page=0;state.selected=null;state.group='全部';state.search='';
  state.metric=value==='sw'&&!relayOnly?'index':'intraday';
  render();loadVisibleDirectoryFeeds();
 };
 const search=input=>{
  state.search=input.value;radarView.page=0;radarView.jump=null;
  if((ths||exchange)&&searchKey(input.value)&&!tech)radarView.kind='all';
  renderKeepFocus('sector-search',input.selectionStart);
 };
 const controls=h('div',{class:'toolbar board-tools'},segmented(industryOptions(),mode,switchTaxonomy),
  h('label',{class:'search'},icon('search',14),h('input',{id:'sector-search',type:'search',value:state.search,
   placeholder:'搜索名称或代码','aria-label':'搜索板块',
   ...searchEvents('sector-search',()=>state.search,search)})),
  segmented([['全部','全部'],['我的收藏','我的收藏']],state.group,value=>{state.group=value;radarView.page=0;render();}));
 const group=window.GuanlanIndustries.labels[radarView.kind]||window.GuanlanIndustries.types[taxonomy];
 const headingText=ths||exchange?(tech?'热门科技':hot?'同花顺热门':group)+' '+rows.length+' 个板块':taxonomyLabel(d);
 const subtitle=tech?thsTechnologyNote(matches):hot?(state.sectorHot?'同花顺概念热榜 '+snapshotTime(state.sectorHot):'热榜待更新'):
  comparison.label+' '+(state.sort==='name'?'按名称排序':state.sort==='cap'?'按市值排序':'同日涨跌幅排序');
 const filters=(ths||exchange)&&!tech&&!hot?h('div',{class:'directory-toolbar board-types'},segmented(ths?thsFilters:exchangeFilters,
  radarView.kind,kind=>{radarView.kind=kind;radarView.page=0;radarView.jump=null;render();})):null;
 const detailsFor=sector=>{
  if(!sector)return [];
  if(ths)return [thsSectorPanel(sector),thsLeaderPanel(sector)];
  const primary=sector.taxonomy==='SSE'?exchangeSectorPanel(sector,d):sectorDetail(sector,d);
  if(taxonomy!=='sw')return [primary];
  return [primary,h('details',{class:'panel secondary-details'},
   h('summary',{},'成分研究、基金与关联资讯'),fundsPanel(sector),sentimentPanel(sector,d),industryRelations(sector))];
 };
 const detailPane=h('div',{class:'stack',id:'sector-radar-detail'},detailsFor(sec));
 const quoteRows=new Map();
 const select=sector=>{
  if(sector.id===state.selected)return;
  detailPane.replaceChildren(...detailsFor(sector));
  const previous=quoteRows.get(state.selected),next=quoteRows.get(sector.id);
  previous.row.className='';
  previous.nameButton.setAttribute('aria-pressed','false');
  next.row.className='selected';
  next.nameButton.setAttribute('aria-pressed','true');
  state.selected=sector.id;
 };
 const table=shown.length?h('div',{class:'table-wrap',id:'sector-quote-scroll','data-list-scroll':'radar-quotes-'+taxonomy,tabindex:0,'aria-label':'板块行情列表'},h('table',{class:'sector-quote-table'},
  h('thead',{},h('tr',{},['收藏','板块','指数点位','涨跌幅','行情时间'].map(label=>h('th',{scope:'col'},label)))),
  h('tbody',{},shown.map(({sector,q})=>{
   const stamp=ths?q.label:q.estimate?estimateLabel(sector.intraday_estimate)+' '+dateText(sector.intraday_estimate.quote_timestamp,false):
    q.quote.as_of?dateText(q.quote.as_of,false):'待更新';
   const active=sec.id===sector.id;
   const nameButton=h('button',{class:'sector-name',type:'button','aria-pressed':String(active),
    'aria-controls':'sector-radar-detail',onClick:e=>{e.stopPropagation();select(sector);}},
    (tech||hot)&&sector.ranking?h('small',{class:'directory-rank'},'#'+sector.ranking.rank):null,sector.name,signalBadge(sectorSignal(sector,q)));
   const row=h('tr',{class:active?'selected':'',onClick:()=>select(sector)},
    h('td',{},favorites?.button('sector',sector.id,sector.name,{compact:true})),
    h('th',{scope:'row'},nameButton,window.GuanlanValuations?.flowLine('sector',sector.id,sector.live_quote),
     ths||exchange?h('div',{class:'panel-subtitle'},[radarView.kind==='all'?window.GuanlanIndustries.label(sector.id,sector.kind):'',sector.id].filter(Boolean).join(' ')):null),
    h('td',{class:'numeric'},num(q.price)),h('td',{class:'numeric sector-change '+sign(q.value)},quotePercent(q.value)),
    h('td',{class:'quote-time'},stamp));
   quoteRows.set(sector.id,{row,nameButton});
   return row;
  })))):state.group==='我的收藏'&&!favorites?.username()?empty('登录后查看收藏板块',
   h('a',{href:'/account/#favorites'},'登录或注册')):empty(ths&&!directory.length?'等待同花顺板块目录':'尚无匹配板块',
   ths&&!directory.length?'目录加载后即可按名称、代码或类型查找。':taxonomy==='eastmoney'?'网页采样尚未完成，或当前来源正在冷却。':'调整关键词或筛选后重试。');
 const move=step=>{radarView.page=page+step;state.selected=null;render();};
 const pager=(ths||exchange)&&pages>1?h('div',{class:'directory-pager'},
  h('button',{type:'button',disabled:page===0,onClick:()=>move(-1)},'上一页'),
  h('span',{},(page+1)+' / '+pages),h('button',{type:'button',disabled:page+1>=pages,onClick:()=>move(1)},'下一页')):null;
 return h('div',{},heading('板块雷达',headingText,d),controls,
  taxonomy==='eastmoney'?h('p',{class:'inline-note'},'独立行业分类。每轮最多两页，各行保留实际采样时间。'):null,
  h('div',{class:'sector-layout'},panel('板块行情',subtitle,h('div',{},filters,table,pager)),detailPane),
  bookExcerpt('激烈的板块分化值得市场参与者好好研究深入思考。',159,'作者回顾 2024 年行业走势'));
}

function stockRankLabel(sector){const basis=sector.rank_basis||sector.stocks?.[0]?.rank_basis;if(['market_cap','total_market_cap'].includes(basis))return'按已获取总市值排序';if(basis==='membership_order')return'成分示例 市值排序待数据';if(['turnover_amount','amount','turnover'].includes(basis))return'按已获取成交额排序';return'成分示例 排序依据待确认';}
function stockCapital(st){
 const quote=st.live_quote,base=st.market_cap;
 const basisMatched=quote&&st.market_cap_date===st.quote_date&&finite(st.price)&&Number(st.price)>0&&
  finite(quote.previous_close)&&Math.abs(Number(st.price)/Number(quote.previous_close)-1)<.002;
 return basisMatched&&finite(base)&&quote.quote_date>st.market_cap_date
  ?{value:Number(base)*Number(quote.price)/Number(st.price),label:'估算'}
  :{value:base,label:st.market_cap_date||''};
}
function stockFlow(stock){
 const flow=stock.moneyflow;
 if(!finite(flow?.net_mf_amount))return null;
 return h('div',{class:'panel-subtitle'},`${flow.date} 盘后净流入 ${num(flow.net_mf_amount)} 万元`);
}
function sectorDetail(sec,d){const stocks=sec.stocks||[],mainQuote=displayQuote(sec),shown=sectorQuote(sec),proxy=sec.proxy,proxyQuote=displayQuote(proxy||{}),hasProxy=!finite(mainQuote.price)&&finite(proxyQuote.price),useProxy=state.metric!=='cap'&&hasProxy;const quote=useProxy?proxy:sec;const today=relayOnly&&!state.demo,ticks=today?todayRelayTicks(quote,chinaDay(new Date())):intradayFor(d,quote,useProxy?sec:null),isIntraday=state.metric==='intraday';const hist=isIntraday?ticks:state.metric==='cap'?sec.market_cap_history:quote.history;return panel(`${sec.name}`,`${providerName(mainQuote.provider)} ${sec.code||sec.id||'代码待确认'} ${isCanonicalSector(sec)?'申万 2021 一级行业':sec.taxonomy==='EASTMONEY'?'东方财富行业':'行业口径待确认'}`,h('div',{},relayOnly&&!state.demo&&isCanonicalSector(sec)?sectorDetailsLink(sec):null,h('div',{class:'detail-top'},h('div',{},h('div',{class:'panel-subtitle'},shown.estimate?'板块点位 权重股估算':'板块指数点位'),h('strong',{class:'detail-price'},num(shown.estimate?shown.price:mainQuote.price))),h('span',{class:`change ${sign(shown.value)}`},pct(shown.value))),shown.estimate?h('p',{class:'chart-data-note'},`权重基准 ${sec.intraday_estimate.basis_date} 样本股 ${sec.intraday_estimate.sample_count}/${sec.intraday_estimate.sample_size} 报价时间 ${dateText(sec.intraday_estimate.quote_timestamp,false)}`):quoteCaption(mainQuote),todayEstimateNote(sec,shown)?h('p',{class:'chart-data-note'},todayEstimateNote(sec,shown)):null,validationStatus(sec)==='conflict'?validationDetail(sec):null,hasProxy?h('div',{class:'proxy-box'},h('div',{class:'proxy-title'},'参考ETF ',proxy.name,` (${proxy.code})`),h('div',{class:'proxy-quote'},h('strong',{},num(proxyQuote.price,3)),h('span',{},`元 / ${proxyQuote.label}`),h('span',{class:`change ${sign(proxyQuote.change_pct)}`},pct(proxyQuote.change_pct))),h('p',{},`${providerName(proxyQuote.provider)} ${proxyQuote.as_of?dateText(proxyQuote.as_of):'日期待确认'} ETF仅为相关资产代理，不等同板块指数。`),validationDetail(proxy),liveQuoteBlock(proxy)):null,isCanonicalSector(sec)?h('details',{class:'secondary-details'},h('summary',{},'估值与风险指标'),quantPanel(sec),proxy?.quant_metrics?quantPanel(proxy,true):null):null,h('div',{class:'chart-body'},chart(hist,{height:165,metric:state.metric,range:isIntraday?null:state.range,unit:useProxy?'元':'点',today:today&&isIntraday,previousClose:isIntraday?chartPreviousClose(quote,chinaDay(ticks.at(-1)?.timestamp),mainlandSessions(d,quote)):null,sessions:!isIntraday?mainlandSessions(d,quote):[],caption:h('div',{class:'panel-subtitle'},isIntraday?(today?(sec.intraday_estimate?'今日分时 权重股估算':'今日分时'):useProxy?'参考ETF分时快照 单位：元':'板块分时快照 单位：点'):state.metric==='cap'?(sec.market_cap_date?`历史总市值 最新 ${sec.market_cap_date}`:'历史总市值'):useProxy?`参考ETF趋势 ${proxy.name} (${proxy.code}) 单位：元`:'板块指数趋势 单位：点')})),isIntraday&&!today?tickNote(ticks):null,h('div',{class:'chart-footer'},segmented([['intraday','分时'],['index',hasProxy?'ETF日线':'指数日线'],['cap','板块市值']],state.metric,v=>{state.metric=v;render();}),longChart(sec,'sector',state.metric==='cap'?'market_cap':'close')),h('div',{class:'panel-head'},h('h3',{class:'panel-title'},'主要成分股'),h('span',{class:'panel-subtitle'},stockRankLabel(sec))),stocks.length?h('div',{class:'table-wrap','data-list-scroll':'sector-members-'+sec.id},h('table',{},h('thead',{},h('tr',{},(today?['股票','价格','涨跌幅','总市值']:['股票','价格','涨跌幅']).map(t=>h('th',{},t)))),h('tbody',{},stocks.slice(0,8).map(x=>{const q=displayQuote(x),cap=stockCapital(x);return h('tr',{},h('td',{},assetResearchLink('stock',x,x.name||x.code),h('div',{class:'panel-subtitle'},x.code)),h('td',{class:'numeric'},num(q.price),h('div',{class:'panel-subtitle'},today?(q.daily?q.day:q.is_today&&q.time!==null?chinaClock.format(q.time):q.day||'待更新'):q.label)),h('td',{class:`numeric ${sign(q.change_pct)}`},quotePercent(q.change_pct)),today?h('td',{class:'numeric'},amount(cap.value),cap.label?h('div',{class:'panel-subtitle'},cap.label):null,stockFlow(x)):null);})))):empty('成分股尚未接入','板块成分与ETF持仓不同，不以ETF持仓填充板块成分。')));}

const policyView = {topic:'全部',stage:'全部类型',query:'',page:1};

function bookExcerpt(words, page, context=''){
 return h('aside',{class:'book-excerpt'},h('q',{},words),
  h('cite',{},'李大霄《李大霄投资战略》第三版，第 '+page+' 页'+(context?' '+context:'')));
}
function selectNewsSection(key){
 newsPageView.section=key;
 movePage(directoryRoute(key));
 render(); loadVisibleDirectoryFeeds();
 window.dispatchEvent(new CustomEvent('radar:navigate',{detail:{page:'news',section:key,title:newsSections.find(row=>row[0]===key)?.[1]}}));
 document.getElementById('section-'+key)?.focus({preventScroll:true});
}
function policyTimeline(row){
 const parallels=Array.isArray(row.same_title)?row.same_title.filter(d=>{
  if(!d||!dateKey(d.date)||!safeURL(d.url)||typeof d.title!=='string'||d.url===row.url)return false;
  return /^https?:\/\/(?:[\w-]+\.)+gov\.cn\//i.test(d.url);
 }).slice(0,6):[];
 const mark=Array.isArray(row.milestones)?row.milestones[0]:null;
 const valid=mark&&dateKey(mark.date)&&typeof mark.wording==='string'&&mark.wording.length<70&&
  (row.stage==='征求意见'?mark.kind==='反馈截止':row.stage==='文件发布'&&!row.draft&&mark.kind==='施行日期');
 if(!valid&&!parallels.length)return null;
 return h('div',{class:'policy-dates'},
  valid?h('span',{title:mark.wording},mark.kind+' '+mark.date):null,
  parallels.map(d=>link('同名文件 '+d.source+' '+d.date+' ↗',d.url)));
}
function policyMarkets(row){
 const period=state.policyWatch?.after_publication?.[row.date];
 if(row.stage==='机构动态'||!period||!dateKey(period.as_of))return null;
 const base=period.base, latest=period.as_of;
 if(base!==null&&(!dateKey(base)||base<row.date||base>latest))return null;
 const indices=[['000001.SH','上证指数'],['000300.SH','沪深 300'],['000905.SH','中证 500']];
 const windows=[1,5,20].map(n=>{
  const w=period.windows?.[n];
  return [n,base&&dateKey(w?.through)&&base<w.through&&w.through<=latest?w:null];
 });
 const ready=windows.some(([,w])=>w);
 return h('details',{class:'policy-markets','data-reader-key':'policy-markets-'+row.url},
  h('summary',{},'公布后走势'),
  h('div',{class:'policy-period'},
   h('p',{},base?'起点为 '+base+' 收盘，取公布当日或之后的首个交易日。':'指数更新至 '+latest+'，等待公布后的首个收盘。'),
   ready?h('table',{'aria-label':'文件公布后主要指数累计涨跌幅'},
    h('thead',{},h('tr',{},h('th',{scope:'col'},'价格指数'),windows.map(([n,w])=>
     h('th',{scope:'col'},n+' 日',h('small',{},w?'至 '+w.through.slice(5):'未满'))))),
    h('tbody',{},indices.map(([code,name])=>h('tr',{},h('th',{scope:'row'},name),windows.map(([,w])=>{
     const value=w?.changes?.[code], valid=Number.isFinite(value);
     return h('td',{class:'numeric '+(valid?sign(value):'neutral'),title:valid?w.through:(w?'缺少收盘点位':'未满观察期')},valid?quotePercent(value):'—');
    }))))):base?h('p',{},'等待下一个交易日收盘。'):null,
   ready?h('p',{},'按交易日计算。期间涨跌受多种因素影响，无法单独归因于这份文件。'):null));
}
function policyRow(row, compact){
 const draft=row.draft||/征求意见|草案/.test(row.title);
 const stage=draft&&row.stage==='政策解读'?'草案解读':row.stage;
 const message='核对政策「'+row.title+'」的出处、阶段与原文要点。';
 const ask=()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:message}}));
 return h('li',{class:'policy-row','data-stage':row.stage},
  h('time',{datetime:row.date,title:row.date},compact?row.date.slice(5):row.date),
  h('div',{},h('div',{class:'policy-meta'},h('span',{},row.topic),
    h('span',{class:'policy-stage'},stage),row.regional?h('span',{},'区域事项'):null,h('span',{},row.source)),
   link(row.title,row.url,'policy-title'),
   !compact&&row.excerpt?h('p',{class:'policy-excerpt'},row.excerpt):null,
   compact?null:policyTimeline(row),
   compact?null:h('div',{class:'policy-check'},
    policyMarkets(row),
    h('details',{'data-reader-key':'policy-'+row.url},h('summary',{},'后续观察'+(row.related?.length?'与官方解读':'')),
     draft?h('p',{},'涉及草案，先核对后续正式文件。'):null,
     row.regional?h('p',{},'先核对文件列明的区域、企业和适用条件。'):null,
     h('p',{},policyQuestions[row.topic]),(row.related||[]).map(doc=>h('p',{},link(doc.title,doc.url)))),
    row.title.length<=240?h('button',{type:'button',class:'policy-ask',onClick:ask},'问研究助手 ↗'):null)));
}
function setPolicyView(patch,id){
 Object.assign(policyView,{page:1},patch);
 const position={top:window.scrollY,left:window.scrollX,behavior:'instant'};
 renderAfterRefresh();
 if(id)document.getElementById(id)?.focus({preventScroll:true});
 if(Number.isFinite(position.top))window.scrollTo(position);
}
function policyPanel(compact=false){
 const packet=state.policyWatch, rows=packet?.items||[];
 if(!packet&&state.marketReading?.trade_date===chinaDay(new Date())){
  const focus=state.marketReading.signals?.find(r=>r.id==='policy');
  const docs=Array.isArray(focus?.documents)?focus.documents.filter(r=>r?.title&&r?.source&&dateKey(r.date)&&
   r.date<=state.marketReading.trade_date&&safeURL(r.href)&&new URL(r.href).hostname.endsWith('.gov.cn')).slice(0,3):[];
  if(docs.length)return h('section',{class:'panel policy-panel policy-preview'},
   h('div',{class:'panel-head'},h('h3',{class:'panel-title'},'政策选读'),
    h('small',{class:'panel-subtitle'},publications.get('policyWatch')?.failures?'完整目录待更新':'完整目录加载中…')),
   h('ul',{class:'policy-list'},docs.map(r=>policyRow({...r,url:r.href},true))));
 }
 const topics=['全部',...Object.keys(policyQuestions)];
 const types=['全部类型','文件发布','征求意见','政策解读','机构动态'];
 const words=searchKey(policyView.query);
 const matches=rows.filter(row=>(policyView.topic==='全部'||row.topic===policyView.topic)&&
  (!words||searchKey([row.title,row.source,row.topic,row.excerpt].filter(Boolean).join(' ')).includes(words)));
 const byStage=(key,row)=>key==='全部类型'||key===row.stage;
 const filtered=matches.filter(row=>byStage(policyView.stage,row));
 const pages=Math.max(1,Math.ceil(filtered.length/8)),current=Math.min(policyView.page,pages);
 const preview=[];
 for(const row of rows){
  if(row.stage!=='机构动态'&&!preview.some(old=>old.topic===row.topic))preview.push(row);
  if(preview.length===3)break;
 }
 const shown=compact?preview:filtered.slice((current-1)*8,current*8);
 const search=compact?null:h('label',{class:'search policy-search'},icon('search',14),
  h('input',{type:'search',id:'policy-search',value:policyView.query,placeholder:'搜索文件、发布机关或摘录',
   'aria-label':'搜索政策',...searchEvents('policy-search',()=>policyView.query,input=>{
    policyView.query=input.value;policyView.page=1;renderKeepFocus('policy-search',input.selectionStart);
   })}));
 return h('section',{class:'panel policy-panel'+(compact?' policy-preview':'')},
  h('div',{class:'panel-head'},h('div',{},h('h3',{class:'panel-title'},compact?'政策焦点':'政策观察'),
   compact?null:h('div',{class:'panel-subtitle'},'近 90 天 按公布日排列')),
   compact?button('全部政策',()=>{
    Object.assign(policyView,{topic:'全部',stage:'全部类型',query:'',page:1});selectNewsSection('news-policy');
   },'text-button','arrow'):search),
  compact?null:h('div',{class:'policy-topics',role:'group','aria-label':'政策主题'},topics.map((topic,i)=>
   h('button',{type:'button',id:'policy-topic-'+i,'aria-pressed':String(topic===policyView.topic),
    class:'filter '+(topic===policyView.topic?'active':''),
    onClick:()=>setPolicyView({topic},'policy-topic-'+i)},topic))),
  compact?null:h('div',{class:'policy-stages',role:'group','aria-label':'文件类型'},types.map((stage,i)=>{
   const count=matches.filter(row=>byStage(stage,row)).length;
   return h('button',{type:'button',id:'policy-stage-'+i,'aria-pressed':String(stage===policyView.stage),
    onClick:()=>setPolicyView({stage},'policy-stage-'+i)},stage,h('span',{},count));
  })),
  shown.length?h('ul',{class:'policy-list'},shown.map(row=>policyRow(row,compact))):
   h('p',{class:'inline-note',role:'status'},packet?(compact?'暂无近期文件。':'没有符合条件的文件。'):
    publications.get('policyWatch')?.failures?'政策目录暂时无法读取。':'正在加载政策目录…',
    packet&&!compact?button('清除筛选',()=>setPolicyView({topic:'全部',stage:'全部类型',query:''},'policy-search'),'text-button'):null),
  !compact&&pages>1?listPager(current,pages,'政策页码',page=>setPolicyView({page})):null,
  !compact&&packet?h('details',{class:'policy-sources','data-reader-key':'policy-sources'},h('summary',{},'来源与收录时间'),
   Object.entries(packet.sources||{}).map(([name,s])=>h('div',{},name+' '+(s.status==='ok'?'已读取':'本轮暂未取得')+
    (s.last_success?' 最近成功 '+dateText(s.last_success):'')))):null);
}

function holdingsPanel(){
 const host=h('div',{'data-institutional-holdings':true},'正在读取股东披露…');
 const open=()=>fundAsset('/holdings.js?v=50d102665feb6fdb')
  .then(()=>window.GuanlanHoldings(host))
  .catch(()=>host.replaceChildren('股东披露暂未载入 ',button('重试',open)));
 open();
 return host;
}

// Several head files arrive together. Keep the existing disclosure and the
// reader's focus intact through that burst, and let an in-flight fold finish.
let newsPaint;
function scheduleNewsPaint(){
 if(newsPaint)return;
 const started=performance.now();
 function draw(){
  newsPaint=0;
  if(state.page!=='news')return;
  if(document.hidden){needsPaint=true;return;}
  if(document.querySelector('.digest-column[data-moving]')&&performance.now()-started<420){
   newsPaint=setTimeout(draw,95);return;
  }
  renderAfterRefresh();
 }
 newsPaint=setTimeout(draw,65);
}
function refreshNewsSources(sources){
 const box=document.getElementById('news-source-status');
 if(!box)return;
 const fresh=sourceList(sources.filter(s=>s.type!=='market'));
 if(!box.lastElementChild.isEqualNode(fresh))box.lastElementChild.replaceWith(fresh);
}

function newsPage(d){
 stopNewsJump?.();
 const tabs=relayOnly&&!state.demo;
 const tabset=tabs?h('nav',{class:'segmented news-sections','aria-label':'关联资讯类别'},newsSections.map(([key,label])=>{
  const active=newsPageView.section===key;
  return h('button',{id:'section-'+key,type:'button',class:active?'active':'','aria-pressed':String(active),onClick:()=>{
   if(active)return;
   selectNewsSection(key);
  }},label);
 })):null;
 let body;
 if(tabs&&newsPageView.section==='news-holdings')body=h('div',{},holdingsPanel(),
  bookExcerpt('大力引入长期资金是市场稳定的前提',177,'作者对 2024 年市场的观察'));
 else if(tabs&&newsPageView.section==='news-policy')body=h('div',{},policyPanel(),
  bookExcerpt('稳定市场的关键是保持一二级市场的平衡。',177,'作者对 2024 年政策的解读'));
 else if(tabs&&newsPageView.section==='news-sectors')body=newsSectorPanel(d,chinaDay(new Date()),new Date());
 else if(tabs&&newsPageView.section==='news-announcements')body=announcementPanel(state.companyAnnouncements);
 else if(tabs&&newsPageView.section==='news-summary')body=state.weekendBrief?weekendCommentary(state.weekendBrief,true):
  panel('市场信息摘要',null,empty('等候周度更新'));
 else body=quickNewsPage(d);
 return h('div',{class:'news-workspace'},h('h2',{class:'sr-only'},'A股关联资讯'),tabset,body);
}
let storyLookup=null;
async function readStoredStory(target){
 const query=storyLookup={...target,pending:true};
 try{
  const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(query.id));
  const key=Array.from(new Uint8Array(hash),v=>v.toString(16).padStart(2,'0')).join('');
  const file='./data/cloud-articles/'+key+'.json';
  const response=await fetchPublished(file,{cache:'no-cache'},16000);
  if(response.status===404)return;
  if(!response.ok)throw responseError(response);
  const body=await response.json(),entry=body.entry;
  if(body.id!==query.id||body.status!=='complete'||entry?.id!==query.id||typeof entry.title!=='string'||
    typeof body.full_text!=='string'||!body.full_text.trim()||!validArticles([entry]))return;
  query.row={id:entry.id,title:entry.title,source:entry.source,category:entry.category,credibility:entry.credibility,
   published_at:entry.published_at,url:entry.url,article_text_url:file,article_text_characters:body.full_text.length};
  if(storyLookup===query)storeArticleText(articleKey(query.row),body.full_text);
 }catch{query.failed=true;}
 finally{
  query.pending=false;
  if(storyLookup===query&&storyLink()?.id===query.id)renderAfterRefresh();
 }
}
function storyReader(d,target){
 const {id,day}=target;
 const current=d.news.find(n=>n.id===id);
 const loaded=state.cloudNews||publications.get('cloudNews')?.failures;
 if(!current&&loaded&&(storyLookup?.id!==id||storyLookup.day!==day))readStoredStory(target);
 const stored=storyLookup?.id===id&&storyLookup.day===day?storyLookup:null;
 const n=current||stored?.row,stamp=newsPublishedTime(n?.published_at);
 const valid=n&&stamp!==null&&stamp<=Date.now()&&chinaDay(stamp)===day&&
   n.credibility!=='rumor'&&n.llm_analysis?.fact_status!=='rumor';
 const back=button('全部资讯',()=>{
  history.replaceState(null,'',directoryRoute('news'));
  newsPageView.selectedStory=null;storyLookup=null;
  renderAfterRefresh();
  document.getElementById('news-search')?.focus({preventScroll:true});
 },'outline-button');
 let content;
 if(valid){
  const first=!document.getElementById('news-'+id);
  const row=newsItem(n,d);
  if(first&&n.article_text_url){
   const box=row.querySelector('details.news-text-card');
   if(box)box.open=true;
  }
  content=h('div',{class:'news-list'},row);
 }else if(!current&&(!loaded||stored?.pending)){
  content=h('p',{class:'inline-note',role:'status'},'正在读取这条资讯…');
 }else if(!current&&stored?.failed){
  content=h('div',{},empty('快讯暂未载入'),button('重新读取',()=>{storyLookup=null;renderAfterRefresh();},'text-button'));
 }else content=empty('未找到对应日期的资讯','可返回资讯列表按标题或来源检索。');
 return panel(valid?newsKind(n)+'详情':'资讯详情',day,content,back);
}
// The refresh path pins the item being read. Offer a way back to new stories
// above that anchor without moving the reader or resetting a page or filter.
let stopNewsJump;
// Source timestamps can tie or arrive out of order. Compare identities across
// the whole result set, including prior pages, without counting a reshuffle.
function timelineUpdates(ids,prior,limit){
 const old=new Set(prior.ids),waiting=new Set(prior.pending);
 return ids.slice(0,limit).filter(id=>!old.has(id)||waiting.has(id));
}
function liveTimeline(items,current,timeline){
 const prior=document.getElementById('quick-news-results')?.dispatches;
 const scope=JSON.stringify([state.newsSearch,state.newsFilter,newsPageView.channel,newsOverview.sector,state.preferences.showRumors]);
 const jump=h('div',{class:'dispatch-jump','aria-live':'polite'});
 const root=h('div',{id:'quick-news-results',tabindex:-1},jump,panel('事件时间线',`${items.length} 条 ${publishedNewsClock(items,true)||'最新在前'}`,
  items.length?timeline:empty('暂无匹配资讯','试试更换来源或缩短关键词。','globe')));
 if(!items.length||!relayOnly||state.demo)return root;
 const info=root.dispatches={ids:items.map(row=>row.id),scope,pending:[]};
 if(!prior||prior.scope!==scope)return root;
 info.pending=timelineUpdates(info.ids,prior,current*newsPageSize);
 if(!info.pending.length)return root;
 const index=info.ids.indexOf(info.pending[0]),page=1+Math.floor(index/newsPageSize);
 const target='news-'+info.pending[0];
 const clear=()=>{info.pending=[];jump.replaceChildren();stop();};
 const go=()=>{clear();changeListPage('quickPage',page,index?target:'quick-news-results');};
 const link=button('↑ '+info.pending.length+' 条新资讯',go,'dispatch-link');
 function stop(){
  window.removeEventListener('scroll',check);
  if(stopNewsJump===stop)stopNewsJump=null;
 }
 function check(){
  if(!root.isConnected){stop();return;}
  const box=root.getBoundingClientRect();
  const top=Math.max(0,document.querySelector('.topbar')?.getBoundingClientRect().bottom||0);
  const article=document.getElementById(target);
  const first=article?.querySelector('header')||article;
  if(current===page&&first&&first.getBoundingClientRect().top>=top){clear();return;}
  const visible=box.top<top+10&&box.bottom>top+90;
  if(visible&&!link.isConnected)jump.append(link);
  if(!visible&&link.isConnected)link.remove();
 }
 stopNewsJump=stop;
 window.addEventListener('scroll',check,{passive:true});
 requestAnimationFrame(check);
 return root;
}
function quickNewsPage(d){
 const direct=relayOnly&&!state.demo&&storyLink();
 if(direct)return storyReader(d,direct);
 // A slow first publication is not an empty search. Keep the search form usable.
 const waiting=relayOnly&&!state.demo&&!state.cloudNews&&!d.news.length;
 const failed=waiting&&publications.get('cloudNews')?.failures;
 const now=new Date(),day=chinaDay(now);
 const groups=['全部','快讯','要闻','官方信息','可靠媒体','未核实传言'];
 const search=state.newsSearch.toLowerCase();
 const candidates=d.news.filter(n=>{
  if(newsOverview.sector&&(!datedNews(n,day,now)||!relatedNewsSectors(n).has(newsOverview.sector)))return false;
  if(!newsInGroup(n))return false;
  if(!search)return true;
  return [n.title,n.source,n.category,n.llm_analysis?.summary,n.summary,
    ...(n.sector_ids||[]).map(id=>sectorName(id,d))].filter(Boolean).join(' ').toLowerCase().includes(search);
 });
 const items=newsPageView.channel?candidates.filter(item=>item.source===newsPageView.channel):candidates;
 const sources=d.sources.filter(s=>s.type!=='market');
 const numPages=Math.max(1,Math.ceil(items.length/newsPageSize));
 const current=Math.min(newsPageView.quickPage,numPages);
 const timeline=h('div',{class:'news-list'},items.slice((current-1)*newsPageSize,current*newsPageSize).map(n=>newsItem(n,d)),
  listPager(current,numPages,'快讯页码',n=>changeListPage('quickPage',n,'quick-news-results')));
 const progress=relayOnly&&!state.demo?null:d.news_backfill_summary;
 const compact=window.matchMedia?.('(max-width: 820px)')?.matches;
 const preview=compact?h('details',{class:'panel policy-disclosure','data-reader-key':'policy-preview'},
  h('summary',{},'政策焦点',h('span',{},state.policyWatch?.items?.[0]?.date?'最近发布 '+state.policyWatch.items[0].date:'')),policyPanel(true)):policyPanel(true);
 return h('div',{},relayOnly&&!state.demo?h('div',{class:'news-editor-desk'},
  waiting?h('section',{class:'panel news-digest'},digestHeading(null),
   h('p',{class:'digest-lead',role:'status'},failed?'快讯暂未载入，稍后可刷新重试。':'正在读取快讯与摘要…')):newsDigestCard(d),preview):
  h('div',{},newsDigestCard(d),newsSectorPanel(d,day,now)),
  progress?h('p',{class:'inline-note news-backfill-progress'},`全文补全 ${progress.body_complete||0}/${progress.total||103} 发布时间已核实 ${progress.publication_verified||0} 已分析 ${progress.model_complete||0}`):null,
  newsOverview.sector?h('div',{id:'news-sector-filter',class:'info-strip news-sector-filter'},'今日资讯 '+sectorName(newsOverview.sector,d),
   button('显示全部板块',()=>{newsOverview.sector=null;newsPageView.quickPage=1;render();},'text-button')):null,
  h('div',{class:'toolbar quick-news-toolbar'},
   h('div',{class:'filter-group'},groups.map(g=>button(g==='可靠媒体'?'媒体报道':g,()=>{state.newsFilter=g;newsPageView.channel='';newsPageView.quickPage=1;render();},
    `filter ${state.newsFilter===g?'active':''}`))),
   channelFilter(d.news),
   currentSearch('news-search',state.newsSearch)||h('label',{class:'search'},icon('search',14),h('input',{id:'news-search',type:'search',placeholder:'搜索事件、来源或板块',
    value:state.newsSearch,'aria-label':'搜索资讯',...searchEvents('news-search',()=>state.newsSearch,input=>{
     state.newsSearch=input.value;newsPageView.quickPage=1;renderKeepFocus('news-search',input.selectionStart);})}))),
  h('div',{class:'news-timeline-layout'},
   waiting?h('div',{id:'quick-news-results',class:'panel dispatch-wait','aria-hidden':true,'aria-busy':String(!failed)}):liveTimeline(items,current,timeline),
   h('div',{class:'stack'},h('details',{class:'panel secondary-details',id:'news-source-status','data-reader-key':'news-sources'},h('summary',{},'查看信息源状态'),sourceList(sources)))));
}

function sourcePermissions(d){const states=d.stock_api_state?.endpoints||d.sources.find(s=>s.id==='stock_api')?.endpoint_status||{};const names={trade_cal:'交易日历',index_classify:'申万行业分类',classify:'申万行业分类',index_member_all:'行业成分',index_member:'行业成分',sw_daily:'申万行业日线',index_daily:'市场指数日线',daily_basic:'个股估值',rt_idx_k:'市场指数快照',rt_sw_k:'行业指数快照',news:'财经资讯'};const entries=Object.entries(states).filter(([,status])=>record(status));return panel('Tushare 服务状态','日线与估值为主；快照和资讯按实际权限分别启用',entries.length?h('div',{class:'sources-list'},entries.map(([key,status])=>{const denied=status.error_code==='api_denied',available=['success','ok','available'].includes(status.status)&&!denied;const label=denied?'当前权限不可用':available?'已取得数据':status.status==='cooldown'?'稍后重试':status.status==='error'?'暂不可用':'待检查';return h('div',{class:'source-row'},h('div',{},h('strong',{},names[key]||'行情服务'),h('p',{},key),h('p',{},status.last_success?`最近成功 ${dateText(status.last_success,false)}`:status.cooldown_until?`下次检查 ${dateText(status.cooldown_until,false)}`:'尚无成功记录')),h('span',{class:`source-state ${available?'ok':''}`},label));})):empty('服务状态待更新','以各项服务的实际成功记录为准，不默认所有接口均已开通。'));}
function sourceList(sources){return sources.length?h('div',{class:'sources-list'},sources.map(src=>h('div',{class:'source-row'},h('div',{},h('strong',{},link(src.name,src.url)),h('p',{},src.last_success?dateText(src.last_success):src.message||'待采集')),h('span',{class:`source-state ${['ok','success','healthy'].includes(src.status)?'ok':''}`},({ok:'已连接',success:'已连接',healthy:'已连接',error:'采集失败',failed:'采集失败',pending:'待连接',disabled:'未启用',cooldown:'暂缓访问',blocked:'访问受限',robots_disallowed:'站点规则禁止',stale:'缓存过期',partial:'部分可用'})[src.status]||src.status||'待连接')))):empty('尚无来源状态','数据源状态将在首次执行后更新。');}
function researchHelp(title,meaning,formula,note) {
  const dialog=h('dialog',{class:'metric-dialog','aria-labelledby':'research-help-title'},
    h('div',{class:'metric-dialog-head'},button('返回',()=>dialog.close(),'outline-button'),h('h3',{id:'research-help-title'},title)),
    h('p',{class:'metric-meaning'},meaning),h('pre',{class:'metric-formula'},formula),h('p',{class:'metric-meaning'},note));
  dialog.addEventListener('close',()=>dialog.remove());dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});
  document.body.append(dialog);dialog.showModal();
}
function fundPremium(f) {
  if(!finite(f.price)||!finite(f.nav)||Number(f.nav)<=0||!f.price_date||chinaDay(f.price_date)!==chinaDay(f.nav_date))return null;
  if(f.price_kind && f.price_kind!=='daily_close')return null;
  const ratio=Number(f.price)/Number(f.nav);
  return ratio>.1 && ratio<10?(ratio-1)*100:null;
}
function fundHelp(f) {
  return h('button',{class:'metric-help',type:'button','aria-label':`查看${f.name||'基金'}净值、规模与溢折价说明`,onClick:()=>researchHelp('基金价值怎么读',
    '市场价是基金在交易所的成交价格；单位净值是每份基金对应的净资产。基金规模反映资产总额，不是上市公司的市值。每项数值保留自己的数据日期。',
    '单位净值 = 基金净资产 / 基金份额\n规模（亿元）= Tushare total_size（万元）/ 10,000\n同日溢折价 = (市场价格 / 单位净值 − 1) × 100%',
    '只有行情与净值日期一致时才计算收盘溢折价；正值为溢价，负值为折价。关联券商按股权关系列示。')},'?');
}
function fundsPanel(sec) {
  const funds=Array.isArray(sec.funds)?sec.funds.slice(0,3):[];
  return panel('券商关联基金','大型券商关联管理人 行业 / 主题匹配',funds.length?h('div',{class:'fund-grid'},funds.map(f=>{
    const premium=fundPremium(f),match=f.match_status==='holdings_verified'?'持仓关联已核验':'主题关联 持仓待核验';
    return h('article',{class:'fund-card'},h('div',{class:'fund-title'},h('div',{},h('h4',{},link(f.name||f.code,f.source_url)),h('span',{class:'ticker'},f.code)),fundHelp(f)),
      h('p',{class:'fund-manager'},f.manager||'管理人待确认',h('br'),f.broker_relation||'券商股权关系待确认'),
      h('div',{class:'fund-values'},h('div',{},h('span',{},'市场价'),h('strong',{},finite(f.price)?`${num(f.price,3)} 元`:'—'),h('small',{},f.price_date||'行情待更新')),
        h('div',{},h('span',{},'单位净值'),h('strong',{},finite(f.nav)?`${num(f.nav,4)} 元`:'—'),h('small',{},f.nav_date||'净值待更新')),
        h('div',{},h('span',{},'基金规模'),h('strong',{},amount(f.aum_cny)),h('small',{},f.aum_date||'规模待更新'))),
      h('div',{class:'fund-premium'},h('span',{},'同日收盘溢折价'),h('strong',{},premium===null?'日期不齐 / 待数据':pct(premium))),
      h('div',{class:'tags'},pill(match,f.match_status==='holdings_verified'?'reliable':'')),
      h('p',{class:'inline-note'},f.match_basis||'基金与本行业的关联依据仍待补齐。'));
  })):empty('暂无足够匹配的基金',sec.funds_note||'等待券商关联行业基金数据；不以宽基或海外产品凑足数量。'),null,'funds-panel');
}
function metric(label,value,sub){return h('div',{class:'metric'},h('p',{},label),h('strong',{},value),h('small',{},sub));}
function settings(d){return h('div',{},heading('数据与研究设置'),h('div',{class:'settings-grid'},h('div',{class:'stack'},panel('浏览器偏好','以下设置仅保存在当前浏览器',h('div',{class:'form-body'},h('label',{class:'form-row'},h('div',{},h('strong',{},'自动刷新研究概览'),h('p',{},relayOnly?'按各数据源的发布周期读取行情、资讯与研究概览。':'每 60 秒重新读取已发布的数据；不会触发后台采集。')),h('input',{type:'checkbox',class:'switch',checked:state.preferences.autoRefresh,onChange:e=>setPreference('autoRefresh',e.target.checked)})),h('label',{class:'form-row'},h('div',{},h('strong',{},'在全部资讯中包含传言'),h('p',{},'仍保留未核实标记；不改变主模型的输入规则。')),h('input',{type:'checkbox',class:'switch',checked:state.preferences.showRumors,onChange:e=>setPreference('showRumors',e.target.checked)})),h('div',{class:'form-row'},h('div',{},h('strong',{},'我的收藏'),h('p',{},'查看收藏的指数、板块、股票和基金。')),h('a',{class:'outline-button',href:'/account/#favorites'},'前往账户收藏')))),relayOnly&&!state.demo?null:panel('后端配置','GitHub Actions 或本机执行，配置需提交仓库生效',h('div',{class:'form-body'},h('div',{class:'status-box'},'此页展示已发布的研究结果。训练任务和密钥由服务器管理。下载配置后，请合并至项目配置并重新运行数据任务。'),h('label',{class:'form-row'},h('div',{},h('strong',{},'训练模式'),h('p',{},'训练与调优在本机完成；GitHub只负责推断、核验和发布。')),h('select',{class:'select',id:'model-select','aria-label':'训练模式'},h('option',{value:'ridge'},'Ridge 基线'),h('option',{value:'ridge_mlp'},'Ridge + 小型 MLP'))),h('div',{class:'form-actions'},button('下载配置建议',()=>{const model=$('#model-select').value;download('research-settings.suggestion.json',JSON.stringify({note:'配置建议，需按项目实际字段合并；不会自动更新服务器。',model:model,exclude_unverified_rumors:true,require_point_in_time_news:true,timezone:'Asia/Shanghai',request_interval_seconds:2,max_retries:2},null,2));toast('配置建议已下载；后台设置尚未改变');},'outline-button','download')),h('p',{class:'source-detail'},'API 密钥只放在 GitHub Secrets 或本机环境变量。不要写入公开 JSON、网页或仓库历史。')))),h('div',{class:'stack'},relayOnly&&!state.demo?null:sourcePermissions(d),panel('已连接的数据源','按最近一次成功记录更新',sourceList(d.sources)),checkSummary(d),panel('当前数据快照','透明呈现覆盖范围与数据时效',h('div',{class:'form-body'},h('div',{class:'kv'},h('span',{},'最后生成'),h('span',{},dateText(d.generated_at))),h('div',{class:'kv'},h('span',{},'数据模式'),h('span',{},state.demo?'合成演示':'真实数据')),h('div',{class:'kv'},h('span',{},'板块报价 / 配置数量'),h('span',{},`${sourceCoverage(d).quoted} / ${d.sectors.length}`)),h('div',{class:'kv'},h('span',{},'参考ETF覆盖 / 配置数量'),h('span',{},`${sourceCoverage(d).proxy} / ${d.sectors.length}`)),h('div',{class:'kv'},h('span',{},'资讯条数'),h('span',{},d.news.length)),h('div',{class:'kv'},h('span',{},'新闻特征状态'),h('span',{},d.models?.news_features||'尚未接入')),h('div',{class:'divider'}),h('ul',{class:'notice-list'},(d.notices?.length?d.notices:['定时任务可能延迟，以数据时间为准。','免费来源可能限流、变更或无法返回数据。','市值快照需要逐日积累，不以指数代替。']).map(n=>h('li',{},n))),h('div',{class:'form-actions'},button('下载当前快照',()=>download(`dashboard${state.demo?'-DEMO':''}.json`,JSON.stringify(d,null,2)),'outline-button','download')))))) );}
function analytics(){const cfg=state.analytics||{};const dashboard=safeURL(cfg.dashboard_url);const connected=cfg.enabled&&dashboard;return h('div',{},heading('访问统计','通过独立统计服务观察网站访问，不在浏览器中累加虚构访客数。','SITE ANALYTICS'),h('div',{class:'metrics-grid'},metric('页面浏览量','—','在私人统计后台查看'),metric('独立会话估计','—','不等于准确的独立人数'),metric('流量来源','—','在私人统计后台查看'),metric('热门页面','—','按导航页面分别记录')),panel('统计服务',connected?'GoatCounter 已配置':'GoatCounter 待连接',h('div',{class:'form-body'},h('div',{class:'status-box'},connected?'统计脚本已配置；实际记录仍取决于访问者网络、拦截设置及统计服务可用性。这个页面不读取你的私人统计数据。':'尚未连接统计账户，因此当前没有真实访问统计。注册并配置统计端点后，可在私人后台查看浏览量、来源、设备和热门页面。'),connected?link('打开私人统计后台 ↗',dashboard,'outline-button primary'):null,h('div',{class:'divider'}),h('ul',{class:'notice-list'},h('li',{},'页面浏览量记录访问事件，独立会话是服务估计值。'),h('li',{},'过滤机器人、广告拦截与网络失败均可能影响统计。'),h('li',{},'API 密钥不应写入前端；本网页只保存公开统计端点。')))) );}

function sentimentPanel(entity,d){const st=entity.sentiment||{},evidence=Array.isArray(st.evidence)?st.evidence:[],method=String(st.method||''),methodLabel=/model|minimax|finbert|transformer|neural/i.test(method)?/rule|lexicon|keyword/i.test(method)?'金融文本模型与规则综合':'金融文本模型':/rule|lexicon|keyword/i.test(method)?'规则分析':'分析方式待确认';return panel(`${entity.name||'市场'} 新闻情绪`,`${st.window_hours?`近 ${st.window_hours} 小时 `:''}消息语气，不代表股价涨跌概率`,h('div',{class:'sentiment-body'},h('div',{class:'sentiment-overview'},h('div',{},pill(sentimentLabel(st),sentimentClass(st)),h('strong',{class:'sentiment-score'},st.article_count>0&&finite(st.score)?`${Number(st.score)>0?'+':''}${num(st.score,2)}`:'—'),h('span',{class:'panel-subtitle'},'语气分值 −1 至 +1')),h('div',{class:'sentiment-counts'},h('strong',{},st.article_count||0),h('span',{},'关联消息'),h('strong',{},st.source_count||0),h('span',{},'信息来源'))),h('div',{class:'sentiment-method'},methodLabel,' ',st.as_of?dateText(st.as_of,false):'尚未形成判断'),st.article_count>0&&finite(st.confidence)?h('p',{class:'inline-note'},st.confidence_kind==='model_softmax_uncalibrated'?`模型分类分数 ${accuracy(st.confidence)}，尚未校准，不代表判断准确率。`:`综合证据分数 ${accuracy(st.confidence)}，未经准确率校准，不代表预测胜率。`):null,evidence.length?h('div',{class:'sentiment-evidence'},evidence.slice(0,5).map(e=>h('article',{},h('div',{class:'news-meta'},e.label?pill(sentimentLabel({...e,article_count:1}),sentimentClass(e)):null,e.source||'来源待确认',e.published_at?dateText(e.published_at,false):'发布时间未确认'),link(e.title||'查看消息原文',e.url),e.relevance_note?h('p',{class:'inline-note'},e.relevance_note):Array.isArray(e.associations)&&e.associations.some(a=>(a.terms||[]).length)?h('p',{class:'inline-note'},'关联线索：',Array.from(new Set(e.associations.flatMap(a=>a.terms||[]))).slice(0,6).join('、')):null))):h('div',{class:'info-strip'},'暂无关联资讯。'),st.note?h('p',{class:'inline-note'},st.note):null));}

function todayEstimateNote(sec,shown){if(shown?.estimate)return '';const e=sec?.intraday_estimate;if(!e||e.quote_date!==chinaDay(new Date())||!finite(e.change_pct))return '';return `${estimateLabel(e)} ${pct(e.change_pct)} 权重基准 ${e.basis_date} 样本 ${e.sample_count}/${e.sample_size} ${dateText(e.quote_timestamp,false)}`;}

function validationDetail(entity){const v=entity?.validation;if(!v)return null;return h('div',{class:`validation-note ${validationStatus(entity)==='conflict'?'conflict':''}`},validationBadge(entity),h('span',{},typeof v==='object'?v.message||v.reason||v.note||'以同一标的、交易日期与价格口径核对。':'以同一标的、交易日期与价格口径核对。'));}
function checkSummary(d){const checks=d.data_checks||[];const counts={verified:0,single_source:0,conflict:0,not_comparable:0};checks.forEach(x=>{if(x.status in counts)counts[x.status]++;});return panel('行情交叉验证','同一标的、同一交易时点、同一价格口径才可比较',h('div',{class:'form-body'},h('div',{class:'tags'},pill(`已核对 ${counts.verified}`,'reliable'),pill(`单源 ${counts.single_source}`,'rumor'),pill(`冲突 ${counts.conflict}`,counts.conflict?'up':''),pill(`不可比 ${counts.not_comparable}`)),checks.length?h('details',{'data-reader-key':'checks'},
 h('summary',{},'核对明细 '+checks.length+' 项'),
 h('div',{class:'sources-list'},checks.map(check=>h('div',{class:'source-row'},h('div',{},h('strong',{},check.name||sectorName(check.entity_id,d)),h('p',{},check.message||check.reason||check.note||'需核对相同交易日期与口径')),validationBadge({validation:check}))))):h('p',{class:'inline-note'},'等待多源行情。'),counts.conflict?h('div',{class:'validation-note conflict'},'存在行情冲突，请核对来源、交易日期与价格口径。'):null));}

function liveQuoteBlock(entity){const q=entity?.live_quote;if(!q||!finite(q.price))return null;const stamp=q.quote_timestamp||q.timestamp||q.fetched_at;return h('div',{class:'live-quote-block'},h('span',{},'行情快照'),h('strong',{},num(q.price,entity.basis==='etf'?3:2)),h('span',{},`${q.timestamp_quality==='retrieved_only'?'仅采集时间（源时点未确认）':'来源时间'} ${stamp?dateText(stamp,false):'未提供'}`),h('span',{},q.provider||''));}

const metricInfo={pe_ttm:{label:'PE (TTM)',formula:'PE_TTM = Σ 成分股总市值 ÷ Σ 成分股归母净利润_TTM',meaning:'用整体市值与整体过去十二个月净利润衡量估值。净利润应纳入亏损公司；不能把各股票 PE 简单求平均。整体利润不为正时PE不适用；覆盖不足时只能显示样本组合估值，不能视为整个板块。',caution:'市值、归母利润和成分必须有一致口径及可追溯日期。ETF价格不能作为板块市值，也不能用ETF价格推算板块PE。'},pb:{label:'PB',formula:'PB = Σ 成分股总市值 ÷ Σ 成分股归母净资产',meaning:'衡量市场定价相对于归母净资产的倍数。使用整体法，不把各股票 PB 简单平均。整体净资产不为正时PB不适用；覆盖不足时只能解释为样本组合。',caution:'财务报告发布时间必须早于指标生成时点。参考ETF价格与持仓并不自动代表完整板块，不能替代板块PB。'},sharpe:{label:'夏普比率',formula:'r_t = P_t / P_(t−1) − 1\nr_f,d = (1 + r_f,annual)^(1/252) − 1\nSharpe = √252 × mean(r_t − r_f,d) / sampleSTD(r_t − r_f,d)',meaning:'每单位收益波动对应的平均超额收益。标准差采用样本标准差（n−1），零波动或样本不足时不输出数值。',caution:'默认年无风险利率2%是可配置的研究假设，不是当前市场利率。未复权收盘价算的是价格收益，不是包含分红的总回报；ETF代理夏普仅描述该ETF，不等同于板块。'}};
function openMetricHelp(entity,key){const m=quantItem(entity,key),info=m.vendor?{label:m.label,formula:key==='pb'?'一般定义：PB = 股价 ÷ 每股净资产 = 总市值 ÷ 同口径净资产':m.vendor_key==='vendor_pe_ttm'?'一般定义：PE (TTM) = 股价 ÷ 每股收益 (TTM) = 总市值 ÷ 对应 TTM 利润':'一般定义：PE = 股价 ÷ 每股收益 = 总市值 ÷ 对应利润',meaning:(m.definition?m.definition+'。':'')+(key==='pb'?'一般公式适用于同口径股数与净资产。此处为供应商发布值，其指数聚合、负净资产处理及财务归属口径尚未核实。':m.vendor_key==='vendor_pe_ttm'?'TTM声明来自供应商原数据；亏损处理与指数聚合细则尚未核实。':'一般公式适用于同口径股数与利润。此供应商PE未说明利润周期、亏损处理与指数聚合细则，不能视为TTM。'),caution:'此处是供应商发布值，未在本网站用归母利润或归母净资产重算。一般定义不代表已经确认供应商的具体计算办法；行情时间和估值日期相互独立。'}:metricInfo[key],rf=m.risk_free_annual??m.rf_annual??m.risk_free_rate_annual??.02;const coverage=m.coverage??m.coverage_ratio;const coverageText=coverage&&typeof coverage==='object'?`${coverage.used_count??'—'} / ${coverage.total_count??'—'} 只；数量覆盖 ${accuracy(coverage.count_ratio)}；市值覆盖 ${accuracy(coverage.market_cap_ratio)}`:finite(coverage)?accuracy(coverage):coverage||'未提供';const dialog=h('dialog',{class:'metric-dialog','aria-labelledby':'metric-dialog-title'},h('div',{class:'metric-dialog-head'},h('h3',{id:'metric-dialog-title'},`${entity.name||'标的'} ${info.label}`),button('关闭',()=>dialog.close(),'outline-button')),h('p',{class:'metric-meaning'},info.meaning),h('pre',{class:'metric-formula'},info.formula),h('div',{class:'kv'},h('span',{},'当前数值'),h('span',{},`${num(m.value)}${m.units?' '+m.units:''}`)),h('div',{class:'kv'},h('span',{},'计算口径'),h('span',{},m.label||'未提供')),key==='sharpe'?h('div',{class:'kv'},h('span',{},'样本要求'),h('span',{},`至少 ${m.min_sample_count??60} 个，最多 ${m.max_sample_count??252} 个日收益；跨缺失日不视作单日收益`)):null,h('div',{class:'kv'},h('span',{},'样本 / 成分数量'),h('span',{},m.sample_count??m.observations??m.sample_size??m.n??m.constituent_count??'未提供')),h('div',{class:'kv'},h('span',{},'覆盖率'),h('span',{},coverageText)),h('div',{class:'kv'},h('span',{},'数据时点'),h('span',{},m.as_of?dateText(m.as_of):entity.quant_metrics?.as_of?dateText(entity.quant_metrics.as_of):entity.as_of?dateText(entity.as_of):'待确认')),key==='sharpe'?h('div',{class:'kv'},h('span',{},'年无风险利率假设'),h('span',{},`${num(Number(rf)*100,2)}% 可配置`)):null,h('div',{class:'status-box'},m.reason||m.note||m.status||'请结合覆盖率、时间口径与数据来源解读。'),h('p',{class:'metric-meaning'},info.caution),!m.vendor&&entity.quant_metrics?.help?.[key]?.caveats?h('p',{class:'inline-note'},entity.quant_metrics.help[key].caveats):null,m.methodology?h('p',{class:'inline-note'},typeof m.methodology==='string'?m.methodology:JSON.stringify(m.methodology)):null);dialog.addEventListener('close',()=>dialog.remove());dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});document.body.append(dialog);dialog.showModal();}
function quantItem(entity,key){const vendorKey=key==='pe_ttm'?finite(entity?.vendor_pe)?'vendor_pe':finite(entity?.vendor_pe_ttm)?'vendor_pe_ttm':null:key==='pb'&&finite(entity?.vendor_pb)?'vendor_pb':null;if(vendorKey){const isTTM=vendorKey==='vendor_pe_ttm';return{value:Number(entity[vendorKey]),label:key==='pb'?(entity.basis==='index'||entity.level==='L1'?'供应商指数 PB':'供应商 PB'):isTTM?'供应商 PE (TTM)':'供应商 PE（未声明 TTM）',units:'倍',as_of:entity.vendor_valuation_date||null,status:'vendor',vendor:true,vendor_key:vendorKey,definition:entity[vendorKey+'_definition']||null,reason:'直接展示供应商发布值，估值日期独立于盘中行情；不是本网站按归母财务计算的整体估值。'};}const x=entity?.quant_metrics?.[key];return x&&typeof x==='object'?x:{value:finite(x)?Number(x):null,reason:'尚无可用指标；需要同一日期、同一口径的完整输入。'};}
function metricHelp(entity,key){const m=quantItem(entity,key);return h('button',{type:'button',class:'metric-help','aria-label':`查看${entity.name||'标的'}${m.label||metricInfo[key].label}公式与说明`,onClick:()=>openMetricHelp(entity,key)},'?');}
function quantPanel(entity,proxy=false){return h('section',{class:'quant-panel'},h('div',{class:'theme-heading'},proxy?'参考ETF量化指标 不等同板块':'估值与风险指标 详见覆盖口径'),h('div',{class:'quant-grid'},Object.keys(metricInfo).map(key=>{const m=quantItem(entity,key);return h('div',{class:'quant-card'},h('div',{},h('span',{},m.vendor?(key==='pb'?'供应商 PB':'供应商 PE'):metricInfo[key].label),metricHelp(entity,key)),h('strong',{},num(m.value)),m.label?h('p',{class:'quant-label'},m.label):null,m.as_of?h('p',{class:'quant-date'},`指标日期 ${dateText(m.as_of,false)}`):null,h('p',{},m.reason||(!finite(m.value)?'数据不足，点击 ? 查看口径':key==='sharpe'?'历史价格收益指标':'整体法口径')));})) );}

function exchangeSectorPanel(sec,d){
 const weights=sec.stocks||[];
 return h('div',{},trendPanel(d,sec),panel('主要权重股',sec.reference?.date?`指数权重日期 ${sec.reference.date}`:'等待中转返回成分权重',weights.length?
  h('div',{class:'table-wrap','data-list-scroll':'sector-members-'+sec.id},h('table',{},h('thead',{},h('tr',{},['股票','权重','涨跌幅','总市值'].map(label=>h('th',{},label)))),
   h('tbody',{},weights.map(st=>{
    const quote=displayQuote(st),cap=stockCapital(st);
    return h('tr',{},h('td',{},assetResearchLink('stock',st,st.name||st.ts_code),h('div',{class:'panel-subtitle'},st.ts_code)),h('td',{},pct(st.weight_pct).replace(/^\+/,'')),
     h('td',{class:sign(quote.change_pct)},quotePercent(quote.change_pct)),h('td',{},amount(cap.value),cap.label?h('div',{class:'panel-subtitle'},cap.label):null,stockFlow(st)));
   })))):h('p',{class:'inline-note'},'当前指数没有已核验的权重清单。')));
}

function thsLeaderPanel(item){
 const snapshot=state.trends;
 const board=snapshot?.boards.find(row=>row.id===item.id&&row.group==='ths');
 const leaders=board?.rank_basis==='total_market_cap'?board.leaders:[];
 if(!leaders.length){
  const message=!snapshot?'正在读取主要成分股。':board?.rank_basis==='membership_pending'?'等待完整成分名单。':
   board?.rank_basis==='ranking_pending'?'等待同日总市值覆盖至少 90% 的成分股。':'等待该板块的总市值排名。';
  return panel('主要成分股','按板块成分股总市值排序',h('p',{class:'inline-note',role:'status'},message));
 }
 return panel('主要成分股',`总市值前 ${leaders.length} ${board.rank_date} 市值数据覆盖 ${accuracy(board.rank_coverage)} 的成分股`,
  h('div',{class:'table-wrap','data-list-scroll':'sector-members-'+item.id},h('table',{},
   h('thead',{},h('tr',{},h('th',{scope:'col'},'股票'),h('th',{scope:'col'},'总市值'))),
   h('tbody',{},leaders.map(stock=>h('tr',{},
    h('td',{},assetResearchLink('stock',stock,stock.name),h('div',{class:'panel-subtitle'},stock.id)),
    h('td',{class:'numeric'},amount(stock.rank_value))))))));
}
