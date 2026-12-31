// No browser or third-party dependency: exercise display invariants using a small DOM double.
function runFrontendChecks(source) {
  class TestNode {
    constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.events = {}; this.style = {}; }
    append(...children) { this.children.push(...children); }
    get firstChild() { return this.children[0] ?? null; }
    insertBefore(child, before) { this.children.splice(this.children.indexOf(before), 0, child); }
    setAttribute(key, value) { this.attrs[key] = value; }
    removeAttribute(key) { delete this.attrs[key]; }
    addEventListener(name, fn) { this.events[name] = fn; }
    replaceChildren(...children) { this.children = children; }
    remove() {}
    scrollIntoView() { this.scrollCalls = (this.scrollCalls || 0)+1; }
    showModal() { this.opened = true; }
    close() { this.events.close?.(); }
  }
  const root = new TestNode('root');
  const doc = {addEventListener(){}, body: new TestNode('body'), createElement: tag => new TestNode(tag),
    createElementNS: (_, tag) => new TestNode(tag),
    createTextNode: text => { const node = new TestNode('text'); node.textContent = String(text); return node; },
    querySelector: () => root, getElementById: () => null};
  const fakeFetch = () => ({then() { return this; }, catch() { return this; }});
  const bootstrapRemoved = source.replace(/^refresh\(\);$/m, '');
  const loadDisplay = new Function('Node', 'document', 'localStorage', 'window', 'location', 'history', 'setInterval', 'fetch', 'Date', 'setTimeout', bootstrapRemoved + '\nreturn {indexMarket,newerSessions,restoredTrend,publications,indexPages,observeIndexRail,sectorComparison,marketBreadth,leadersPanel,sourceCoverage,overview,economicCalendar,heatmap,newsPage,newsSummaryCard,newsItem,trendPanel,chart,relayIntraday,statCard,intradayFor,displayQuote,sectorQuote,stockRankLabel,normalizeDashboard,quantItem,metricHelp,industryRelations,sentimentLabel,newsTone,requestSnapshot,validateSnapshot,openMetricHelp,fundsPanel,fundPremium,researchHelp,sectorNewsSummary,newsBoardChange,weekendCommentary,newsSectorPanel,announcementMatches,announcementPanel,newsPageView,trendRoom,trendFeed,trendView,render,state,baseData,pages};');
  function startDisplay(document, getNow = Date.now) {
    class DisplayDate extends Date {
      constructor(...args) { super(...(args.length ? args : [getNow()])); }
      static now() { return getNow(); }
    }
    return loadDisplay(
      TestNode, document, {getItem() {return null;}, setItem() {}}, {addEventListener() {}, scrollTo() {}, dispatchEvent() {}, matchMedia(){return {matches:false};}},
      {hash: ''}, {replaceState() {}}, () => {}, fakeFetch, DisplayDate, () => 0);
  }
  const api = startDisplay(doc);
  let passed = 0;
  const failures = [];
  function check(name, fn) { try { fn(); passed++; } catch (err) { failures.push({name, message: err.message}); } }
  function eq(actual, expected) { if (actual !== expected) throw new Error(`expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`); }
  function ok(value, message) { if (!value) throw new Error(message || 'assertion failed'); }
  function hoverChart(plot, x) {
    plot.getScreenCTM=()=>({inverse:()=>null});
    plot.createSVGPoint=()=>({matrixTransform(){return this;}});
    plot.events.pointermove({clientX:x,clientY:40});
  }
  const text = node => (node.textContent || '') + (node.children || []).map(text).join(' ');
  const now = new Date('2026-11-16T16:00:00+08:00');
  const daily = (day, price) => ({price, as_of: day + 'T15:00:00+08:00', quote_date: day, timestamp_quality: 'daily_close', change_pct: 1, provider: 'stock_api'});
  const live = (time, price, quality = 'exchange_timestamp') => ({price, quote_timestamp: '2026-11-16T' + time + '+08:00', timestamp_quality: quality, provider: 'stock_api'});
  check('economic calendar marks today, keeps same-day historical releases, and switches details', () => {
    const makeEvent = (indicator, at) => ({indicator, at, period:'2026 年 10 月',
      source_url:'https://www.stats.gov.cn/schedule', release_url:'https://www.stats.gov.cn/release',
      release_data:{metrics:[{label:'同比',value:0.7,unit:'%'}],source_url:'https://www.stats.gov.cn/data'},
      release_levels:[{label:'CPI 参考指数',value:101.234,unit:'点',basis:'2025 年 11 月＝100',
        source_url:'https://www.stats.gov.cn/data'}],
      release_analysis:{summary:'本次价格温和上涨',impact:'需求仍有待观察',
        references:[{title:'背景资讯',source:'新闻源',published_at:'2026-11-09',
          url:'https://www.stats.gov.cn/news',evidence:'证据摘要'}]}});
    const info = (name, definition) => ({country:'中国', name, short_name:name, definition,
      formula:'同比涨幅公式', method_url:'https://www.stats.gov.cn/method'});
    api.state.economicCalendar = {
      events:[makeEvent('cn_cpi','2026-11-09T09:30:00+08:00'),makeEvent('cn_ppi','2026-11-09T09:30:00+08:00')],
      indicators:{cn_cpi:info('CPI','消费价格定义'),cn_ppi:info('PPI','出厂价格定义')},
      analysis:{cn_cpi:{focus:'消费价格重点',impact:'可能影响'}}};
    const calendar = api.economicCalendar('2026-11-20');
    const walk = node => [node, ...node.children.flatMap(walk)];
    const find = predicate => walk(calendar).find(predicate);
    const day = date => find(n => n.tag==='td'&&walk(n).some(c => c.attrs.datetime===date));
    const today = day('2026-11-20');
    eq(today.className,'is-today');
    eq(walk(today).find(n=>n.tag==='time').attrs['aria-current'],'date');
    const past = day('2026-11-09');
    eq(past.className,'is-past');
    const [cpi,ppi] = walk(past).filter(n=>n.tag==='button');
    ok(text(cpi).includes('CPI'));ok(text(ppi).includes('PPI'));
    ok(!text(calendar).includes('消费价格定义'));
    cpi.events.click();
    for(const label of ['消费价格定义','同比涨幅公式','0.7','101.234','2025 年 11 月＝100','本次价格温和上涨','背景资讯','官方发布'])ok(text(calendar).includes(label));
    eq(find(n=>n.attrs.id==='economic-selection').scrollCalls||0,0);
    const source=find(n=>n.tag==='button'&&text(n)==='数值来源');
    eq(source.attrs['aria-haspopup'],'dialog');
    source.events.click();
    const sourceDialog=doc.body.children.at(-1);
    ok(sourceDialog.opened);ok(text(sourceDialog).includes('CPI 参考指数'));
    eq(walk(sourceDialog).find(n=>n.tag==='textarea').value,'https://www.stats.gov.cn/data');
    ok(!walk(sourceDialog).some(n=>n.tag==='a'));
    ok(!text(calendar).includes('消费价格重点'));
    ppi.events.click();
    eq(cpi.attrs['aria-pressed'],'false');eq(ppi.attrs['aria-pressed'],'true');
    ok(text(calendar).includes('出厂价格定义'));ok(!text(calendar).includes('消费价格定义'));
    find(n=>n.attrs['aria-label']==='下一月').events.click();
    ok(text(calendar).includes('2026 年 12 月'));ok(!day('2026-11-20'));
    find(n=>n.tag==='button'&&text(n)==='回到今天').events.click();
    ok(day('2026-11-20'));ok(!text(calendar).includes('出厂价格定义'));
    api.state.economicCalendar = null;
  });
  check('new source-timestamp quote outranks an old daily close', () => {
    const q = api.displayQuote({...daily('2026-11-13', 3000), live_quote: live('15:05:00', 3100)}, now);
    eq(q.price, 3100); eq(q.label, '今日行情 待最终日线'); eq(q.origin, 'live');
  });
  check('confirmed same-day closing bar outranks an earlier intraday quote', () => {
    const q = api.displayQuote({...daily('2026-11-13', 3000), daily_quote: daily('2026-11-16', 3110), live_quote: live('14:59:00', 3100)}, now);
    eq(q.price, 3110); eq(q.label, '今日收盘'); ok(q.has_today_daily);
  });
  check('confirmed same-day close wins after close even over a later quote', () => {
    const q = api.displayQuote({...daily('2026-11-16', 3110), daily_quote: daily('2026-11-16', 3110), live_quote: live('15:05:00', 3112)}, now);
    eq(q.price, 3110); eq(q.label, '今日收盘');
  });
  check('retrieval time cannot displace a confirmed market time', () => {
    const q = api.displayQuote({...daily('2026-11-13', 3000), live_quote: live('15:50:00', 4000, 'retrieved_only')}, now);
    eq(q.price, 3000); ok(q.label.includes('2026-11-13'));
  });
  check('future quotes are rejected', () => {
    const entity = {...daily('2026-11-13', 3000), live_quote: {...live('16:30:00', 4100)}};
    eq(api.displayQuote(entity, now).price, 3000);
  });
  check('new live quote does not inherit old daily return', () => {
    const q = api.displayQuote({...daily('2026-11-13', 3000), change_pct: 9.8, live_quote: live('14:59:00', 3100)}, now);
    eq(q.change_pct, null);
  });
  check('current primary quote is not overwritten by an older attached quote', () => {
    const q = api.displayQuote({...live('15:05:00', 3112), daily_quote: daily('2026-11-13', 3000), live_quote: live('14:55:00', 3100)}, now);
    eq(q.price, 3112);
  });
  check('missing explicit source time is labeled unconfirmed', () => {
    const q = api.displayQuote({price: 10, as_of:'2026-11-16T16:00:00+08:00', timestamp_quality:'retrieved_only'}, now);
    eq(q.label, '时点未确认');
  });
  check('history fallback retains its historical date', () => {
    const q = api.displayQuote({history:[{date:'2026-11-13', close:3000}]}, now);
    eq(q.price,3000); eq(q.label,'2026-11-13 收盘');
  });
  check('canonical SW2021 sector list does not mix legacy categories', () => {
    const d=api.normalizeDashboard({...api.baseData(),sectors:[{id:'legacy',name:'概念'}, {id:'801010.SI',taxonomy:'SW2021',level:'L1'}, {id:'801010.SI',taxonomy:'SW2021',level:'L1'}]});
    eq(d.sectors.length,1);eq(d.sectors[0].id,'801010.SI');
  });
  check('published vendor PE is not renamed TTM and keeps its independent date', () => {
    const m=api.quantItem({vendor_pe:18.5,vendor_valuation_date:'2026-11-13',as_of:'2026-11-16T15:05:00+08:00'},'pe_ttm');
    eq(m.value,18.5);eq(m.as_of,'2026-11-13');ok(m.label.includes('未声明 TTM'));ok(m.vendor);
  });
  check('explicit vendor TTM keeps its declared distinction', () => {
    const m=api.quantItem({vendor_pe_ttm:12.5,vendor_valuation_date:'2026-11-13'},'pe_ttm');
    eq(m.label,'供应商 PE (TTM)');
  });
  check('zero news coverage cannot be displayed as neutral', () => {
    eq(api.sentimentLabel({label:'neutral',article_count:0}), '暂无覆盖');
    eq(api.sentimentLabel({label:'neutral',article_count:2}), '中性');
  });
  const d={...api.baseData(),generated_at:'2026-11-16T16:00:00+08:00',market:Array.from({length:6},(_,i)=>({...daily('2026-11-13',3000+i),id:'index'+i,name:'测试指数'+i})),sectors:[
    {id:'801010.SI',name:'农林牧渔',taxonomy:'SW2021',level:'L1',group:'消费',...daily('2026-11-13',2000),stocks:[],history:[]},
    {id:'801080.SI',name:'电子',keywords:['半导体'],taxonomy:'SW2021',level:'L1',group:'科技',...daily('2026-11-13',3000),stocks:[],history:[],sentiment:{label:'negative',score:-.3,article_count:2,source_count:2,confidence:.6,confidence_kind:'model_softmax_uncalibrated',method:'finbert',evidence:[{title:'<script>alert(1)</script>',url:'javascript:alert(1)',source:'测试来源'}]}}
  ]};
  d.stock_api_state={endpoints:{index_daily:{status:'success',last_success:'2026-11-16T16:00:00+08:00'},rt_idx_k:{status:'cooldown',error_code:'api_denied',cooldown_until:'2026-11-17T16:00:00+08:00'}}};
  api.state.data=d;
  check('all six market indices are rendered',()=>{api.state.page='overview';api.render();ok(text(root).includes('测试指数5'));});
  check('the overview carries the public platform note, every page retains the ICP filing',()=>{
    const note='观澜是公益数据平台，不作任何投资建议。';
    const icp='苏ICP备2026093550号';
    for(const page of ['overview','trend','sectors','news','settings']){
      api.state.page=page;api.render();
      eq(text(root).split(note).length-1,page==='overview'?1:0);
      eq(text(root).split(icp).length-1,1);
    }
    api.state.page='overview';
  });
  check('filtered list and active detail remain aligned',()=>{api.state.page='sectors';api.state.selected='801010.SI';api.state.search='半导体';api.render();eq(api.state.selected,'801080.SI');});
  check('no result clears selected sector',()=>{api.state.search='不存在的行业';api.render();eq(api.state.selected,null);});
  check('entity evidence uses safe text and never creates script nodes',()=>{api.state.search='';api.state.selected='801080.SI';api.render();const scripts=[];function walk(n){if(n.tag==='script')scripts.push(n);(n.children||[]).forEach(walk);}walk(root);eq(scripts.length,0);ok(text(root).includes('<script>alert(1)</script>'));});
  for(const metric of ['index','intraday','cap'])for(const [page] of api.pages)check(`render ${page} in ${metric} mode`,()=>{api.state.metric=metric;api.state.page=page;api.render();});
  check('endpoint permissions distinguish successful daily data from denied real-time access',()=>{api.state.page='settings';api.render();const content=text(root);ok(content.includes('已取得数据'));ok(content.includes('当前权限不可用'));ok(content.includes('市场指数快照'));});
  check('trend room publishes three windows, current coverage, and expandable leader evidence',()=>{
    const windowResult=state=>({state,start_date:'2026-11-04',return_pct:2.3,score:1.4,efficiency:.6,direction_share:.7});
    const windows={5:windowResult(2),10:windowResult(1),20:{reason:'missing_window'}};
    const stock={as_of:'2026-11-17',windows:{...windows,10:windowResult(-2)}};
    const market={id:'sh000001',name:'趋势指数',as_of:'2026-11-18',windows};
    const board={id:'801780.SI',name:'验证银行',group:'sw',as_of:'2026-11-18',windows,leaders:[{id:'600000.SH',name:'龙头样本',rank_value:2e11}],
      rank_basis:'total_market_cap',rank_date:'2026-11-18',rank_coverage:.97};
    const packet={method:'closing_trend_v1',expected_date:'2026-11-18',market:[market],boards:[board],stocks:{'600000.SH':stock}};
    ok(api.trendFeed.valid(packet));ok(!api.trendFeed.valid({...packet,stocks:{}}));
    api.state.page='trend';
    const first={...packet,subset:'sw',groups:['sw','ths']};
    api.state.overviewMarketTrends=first;
    api.state.trends=null;api.render();
    ok(text(root).includes('验证银行'));
    api.trendView.group='ths';api.render();
    ok(text(root).includes('正在读取板块'));ok(!text(root).includes('验证银行'));
    api.trendView.group='sw';
    api.state.overviewMarketTrends={...first,stocks:{}};api.render();
    ok(!text(root).includes('验证银行'));
    api.state.overviewMarketTrends=null;
    api.state.trends=packet;api.render();
    const listed=text(root);
    for(const label of ['趋势观察室','趋势指数','快速上升','波动上升','待数据','1 / 1','10 日','龙头 1 只'])ok(listed.includes(label));
    ok(!listed.includes('龙头样本'));ok(!listed.includes('上涨概率'));
    api.trendView.expanded=board.id;api.render();
    const expanded=text(root);
    for(const label of ['龙头样本','大幅下降','待更新','2026-11-17','成分覆盖 97.0%'])ok(expanded.includes(label));
    api.trendView.window=20;api.render();ok(text(root).includes('0 / 1'));
    api.trendView.window=10;api.trendView.expanded=null;api.state.trends=null;
  });
  check('back from a leader restores the actual trend group, period, search and valid sorts only',()=>{
    const prior={group:'ths',window:20,query:'PCB',filter:'-1',page:3,expanded:'885959.TI',
      sorts:{boards:{window:5,direction:-1},leaders:{window:10,direction:1},market:{window:60,direction:0}}};
    const read=api.restoredTrend(prior);
    for(const key of ['group','window','query','filter','page','expanded'])eq(read[key],prior[key]);
    eq(read.sorts.boards.window,5);eq(read.sorts.leaders.direction,1);eq(read.sorts.market,undefined);
    const bad=api.restoredTrend({window:500,group:'bad',query:{},filter:1,page:-1,expanded:'bad'});
    eq(bad.window,10);eq(bad.group,'sw');eq(bad.filter,'all');eq(bad.query,'');eq(bad.page,0);eq(bad.expanded,null);
  });
  check('window columns sort numeric returns and keep stale rows last',()=>{
    const dates='2026-11-18';
    const asset=(id,move,as_of=dates)=>({id,name:id,as_of,windows:{5:{},10:{return_pct:move},20:{}}});
    api.state.page='trend';
    api.state.trends={expected_date:dates,market:[asset('测试低',-4),asset('旧日线',30,'2026-11-17'),asset('测试高',2),asset('待接收',null)],boards:[],stocks:{}};
    api.render();
    const walk=node=>[node,...node.children.flatMap(walk)];
    const sortButton=()=>walk(root).find(n=>n.tag==='button'&&n.attrs['aria-label']?.startsWith('按 10 日涨跌幅'));
    sortButton().events.click();
    const descending=text(root);
    ok(descending.indexOf('测试高')<descending.indexOf('测试低'));ok(descending.indexOf('测试低')<descending.indexOf('旧日线'));
    sortButton().events.click();
    const ascending=text(root);
    ok(ascending.indexOf('测试低')<ascending.indexOf('测试高'));ok(ascending.indexOf('测试高')<ascending.indexOf('旧日线'));
    api.trendView.sorts={};api.state.trends=null;
  });
  check('ready dashboard status illuminates market status',()=>{api.state.data={...d,status:'ready'};api.state.page='overview';api.render();const nodes=[];function walk(n){if(String(n.className||'').includes('status-dot live'))nodes.push(n);(n.children||[]).forEach(walk);}walk(root);ok(nodes.length>0);api.state.data=d;});
  check('per-article model tone is distinguished from directional impact',()=>{const node=api.newsTone({sentiment:'negative',sentiment_method:'finbert_chinese_cpu',impact:'positive'});const output=text(node);ok(output.includes('文本语气'));ok(output.includes('偏负面'));ok(output.includes('金融文本模型'));ok(!output.includes('潜在利好'));});
  check('per-article fallback rules are explicitly identified',()=>{const output=text(api.newsTone({sentiment:'positive',sentiment_method:'financial-tone-rules-v2'}));ok(output.includes('偏正面'));ok(output.includes('规则分析'));});
  check('per-article missing sentiment remains unknown',()=>{ok(text(api.newsTone({})).includes('暂无覆盖'));});
  check('membership fallback is never claimed to be turnover ranked',()=>{eq(api.stockRankLabel({rank_basis:'membership_order'}),'成分示例 市值排序待数据');eq(api.stockRankLabel({stocks:[{rank_basis:'membership_order'}]}),'成分示例 市值排序待数据');});
  check('unknown member order remains explicitly unconfirmed',()=>{eq(api.stockRankLabel({stocks:[]}),'成分示例 排序依据待确认');});
  check('known turnover order remains available for retained datasets',()=>{eq(api.stockRankLabel({rank_basis:'turnover_amount'}),'按已获取成交额排序');});
  check('stock rank basis is used when the sector rank basis is absent',()=>{const copy=JSON.parse(JSON.stringify(d));copy.sectors[0].stocks=[{code:'600000',name:'测试股票',price:10,as_of:'2026-11-13',timestamp_quality:'daily_close',rank_basis:'total_market_cap'}];api.state.data=copy;api.state.page='sectors';api.state.search='';api.state.selected=copy.sectors[0].id;api.render();ok(text(root).includes('按已获取总市值排序'));api.state.data=d;});
  check('vendor help states published methodology and independent date',()=>{api.openMetricHelp({name:'测试行业',vendor_pe:18.5,vendor_valuation_date:'2026-11-13'},'pe_ttm');const content=text(doc.body.children.at(-1));ok(content.includes('未声明 TTM'));ok(content.includes('2026-11-13'));ok(content.includes('未在本网站用归母利润'));ok(content.includes('PE = 股价 ÷ 每股收益'));ok(content.includes('利润周期、亏损处理'));});
  check('vendor PE help button uses its actual supplied metric label',()=>{const node=api.metricHelp({name:'测试行业',vendor_pe:18.5},'pe_ttm');ok(node.attrs['aria-label'].includes('供应商 PE（未声明 TTM）'));ok(!node.attrs['aria-label'].includes('PE (TTM)'));});
  check('vendor PB help retains a general formula and unverified aggregation caveat',()=>{api.openMetricHelp({name:'测试行业',vendor_pb:1.5},'pb');const content=text(doc.body.children.at(-1));ok(content.includes('PB = 股价 ÷ 每股净资产'));ok(content.includes('指数聚合'));ok(content.includes('尚未核实'));});
  check('empty industry relations show an honest consolidated empty state',()=>{const output=text(api.industryRelations({drivers:[],upstream:[],downstream:[]}));ok(output.includes('尚无已核实的产业链关系'));ok(!output.includes('核心驱动'));});
  for(const key of ['pe_ttm','pb','sharpe'])check(`metric help ${key} handles missing data`,()=>api.openMetricHelp(d.sectors[0],key));
  check('fund premium requires same-date price and NAV',()=>{eq(api.fundPremium({price:2.2,nav:2,price_date:'2026-11-16',nav_date:'2026-11-13',premium_pct:10}),null);ok(Math.abs(api.fundPremium({price:2.2,nav:2,price_date:'2026-11-16',nav_date:'20261116'})-10)<1e-10);eq(api.fundPremium({price:2.2,nav:0,price_date:'2026-11-16',nav_date:'2026-11-16'}),null);});
  check('fund cards preserve independent dates and do not treat NAV as valuation',()=>{const node=api.fundsPanel({funds:[{code:'TEST.SH',name:'测试行业基金',manager:'测试管理人',broker_relation:'测试券商参股',price:2.2,price_date:'2026-11-16',nav:2,nav_date:'2026-11-13',aum_cny:12000000000,aum_date:'2026-11-12',match_status:'theme_candidate',source_url:'javascript:alert(1)'}]});const output=text(node);ok(output.includes('2026-11-16'));ok(output.includes('2026-11-13'));ok(output.includes('2026-11-12'));ok(output.includes('120.00 亿'));ok(output.includes('持仓待核验'));ok(output.includes('日期不齐 / 待数据'));const links=[];function walk(n){if(n.tag==='a')links.push(n);(n.children||[]).forEach(walk);}walk(node);eq(links.length,0);});
  check('fund panel displays at most three legitimate candidates',()=>{const node=api.fundsPanel({funds:Array.from({length:8},(_,i)=>({code:'fund'+i,name:'候选'+i}))});const output=text(node);ok(output.includes('候选2'));ok(!output.includes('候选3'));});
  class Immediate {constructor(value,error){this.value=value;this.error=error;}then(fn){if(this.error)return this;try{const value=fn(this.value);return value instanceof Immediate?value:new Immediate(value);}catch(error){return new Immediate(null,error);}}catch(fn){if(!this.error)return this;try{return new Immediate(fn(this.error));}catch(error){return new Immediate(null,error);}}}
  function requestFixture(responses){const calls=[];let value,error;const fetcher=(url,options)=>{calls.push({url,options});const next=responses.shift();if(next instanceof Error)return new Immediate(null,next);return new Immediate({status:next.status,ok:next.status>=200&&next.status<300,json:()=>new Immediate(next.body,next.jsonError)});};api.requestSnapshot(fetcher,12345).then(x=>value=x).catch(e=>error=e);return{calls,value,error};}
  check('lightweight view is the preferred request',()=>{const r=requestFixture([{status:200,body:d}]);eq(r.calls.length,1);eq(r.calls[0].url,'./data/view.json?t=12345');eq(r.calls[0].options.cache,'no-store');eq(r.value,d);});
  check('view 404 alone falls back to full dashboard with matching cache bust',()=>{const r=requestFixture([{status:404},{status:200,body:d}]);eq(r.calls.length,2);eq(r.calls[1].url,'./data/dashboard.json?t=12345');eq(r.value,d);});
  check('view server error does not trigger expensive dashboard fallback',()=>{const r=requestFixture([{status:500}]);eq(r.calls.length,1);ok(r.error.message.includes('500'));});
  check('view network failure preserves failure without fallback',()=>{const r=requestFixture([new Error('offline')]);eq(r.calls.length,1);eq(r.error.message,'offline');});
  check('invalid view schema does not silently switch datasets',()=>{const r=requestFixture([{status:200,body:{schema_version:2,market:[],sectors:[]}}]);eq(r.calls.length,1);ok(r.error.message.includes('数据格式'));});
  check('unsafe array shape is rejected before rendering',()=>{const r=requestFixture([{status:200,body:{...d,news:{}}}]);ok(r.error.message.includes('news'));});
  check('invalid stock prediction array is rejected before rendering',()=>{const r=requestFixture([{status:200,body:{...d,equity_forecast:{stocks:{}}}}]);ok(r.error.message.includes('equity_forecast.stocks'));});
  check('fallback dashboard is validated too',()=>{const r=requestFixture([{status:404},{status:200,body:{market:[],sectors:[]}}]);eq(r.calls.length,2);ok(r.error);});

  check('one damaged baseline section retains only its previous value',()=>{
    const next={...d,market:[{id:'fresh-index'}],news:{invalid:true}};
    const partial=api.validateSnapshot(next,d);
    eq(partial.news,d.news);eq(partial.market[0].id,'fresh-index');eq(partial.unavailable_sections[0],'资讯');
    const cold=api.validateSnapshot(next,null);eq(cold.news,undefined);eq(cold.market[0].id,'fresh-index');
    eq(api.validateSnapshot({...next,news:[]},partial).unavailable_sections,undefined);
  });

  check('exchange breadth and rankings compare one observed date while preserving older reference prices',()=>{
    const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai'}).format(new Date());
    const yesterday=new Date(Date.parse(today+'T00:00:00Z')-86400000).toISOString().slice(0,10);
    const sector=(id,day,change)=>({id,name:id,taxonomy:'SSE',provider:'stock_api',price:100,change_pct:change,
      timestamp_quality:'source_reported',quote_date:day,quote_timestamp:day+'T00:00:00+08:00'});
    const stale=sector('昨日领涨',yesterday,8),now=sector('今日小跌',today,-1);
    const pending={id:'pending',name:'尚无行情',taxonomy:'SSE'};
    const pre={...d,sectors:[stale,pending]};
    eq(api.sectorComparison(pre.sectors).day,yesterday);
    eq(api.sourceCoverage(pre).today,0);eq(api.sourceCoverage(pre).quoted,1);
    ok(text(api.leadersPanel(pre)).includes('昨日领涨'));
    const part={...d,sectors:[stale,now,pending]},comparison=api.sectorComparison(part.sectors);
    eq(comparison.day,today);eq(comparison.ranked.length,1);eq(comparison.rows[0].sector.id,now.id);
    eq(comparison.label,today+' 涨跌幅覆盖 1 / 3');eq(api.sourceCoverage(part).today,1);eq(api.sourceCoverage(part).quoted,2);
    ok(text(api.marketBreadth(part)).includes('0 涨'));ok(text(api.marketBreadth(part)).includes('1 跌'));
    ok(!text(api.leadersPanel(part)).includes(stale.name));ok(text(api.leadersPanel(part)).includes(now.name));
    ok(text(api.heatmap(part)).includes(yesterday+' 参考'));ok(!text(api.heatmap(part)).includes('+8.00%'));
    eq(api.relayIntraday({trade_date:yesterday,series:{[stale.id]:[[stale.quote_timestamp,100]]}},stale,stale,today).length,0);
  });

  check('daily forecast array shapes are validated before rendering',()=>{let error;try{api.validateSnapshot({...d,daily_forecast:{market:{}}});}catch(err){error=err;}ok(error?.message.includes('daily_forecast.market'));});
  check('page observation is a labeled fallback without replacing a current Tushare close',()=>{
    const page={price:3200,change_pct:2,observed_at:'2026-11-16T15:55:00+08:00',timestamp_quality:'page_observed'};
    let q=api.displayQuote({...daily('2026-11-13',3000),page_quote:page},now);
    eq(q.price,3200);ok(q.label.includes('网页观测'));ok(!q.trusted);
    q=api.displayQuote({...daily('2026-11-16',3110),page_quote:page},now);eq(q.price,3110);eq(q.provider,'stock_api');
  });
  check('a fresh primary Tushare timestamp stays ahead of a page observation',()=>{
    const q=api.displayQuote({...live('14:59:00',3110),page_quote:{price:3200,observed_at:'2026-11-16T15:01:00+08:00',timestamp_quality:'page_observed'}},now);
    eq(q.price,3110);eq(q.provider,'stock_api');
  });
  check('page sampling and SW taxonomy stay separate, including matching names',()=>{
    api.state.pageQuotes={schema_version:1,market:[],sectors:[{id:'em:BK0475',name:'银行',taxonomy:'EASTMONEY'}],intraday:{}};
    api.state.page='sectors';api.state.taxonomy='eastmoney';let result=api.normalizeDashboard(d);eq(result.sectors[0].id,'em:BK0475');
    api.state.taxonomy='sw';result=api.normalizeDashboard(d);eq(result.sectors[0].id,'801010.SI');api.state.pageQuotes=null;
  });
  check('observed-page ticks keep observed time and exclude missing observation clocks',()=>{
    const rows=api.intradayFor({intraday:{x:{points:[{price:1,observed_at:'2026-11-16T10:00:00+08:00',timestamp_quality:'page_observed'},{price:2,observed_at:'2026-11-16T10:05:00+08:00',timestamp_quality:'page_observed'},{price:3,observed_at:'2026-11-16T10:10:00+08:00',timestamp_quality:'retrieved_only'}]}}},{id:'x'});
    eq(rows.length,2);eq(rows[1].timestamp,'2026-11-16T10:05:00+08:00');
  });
  check('chart reads the selected value above the plot and preserves crosshair controls',()=>{
    const [header,plot]=api.chart([{date:'2026-11-12',close:100},{date:'2026-11-13',close:101}],{metric:'index'}).children;
    ok(plot.events.pointermove);ok(plot.events.pointerleave);ok(plot.events.keydown);eq(plot.attrs.tabindex,'0');
    const crosshair=plot.children.find(n=>n.attrs.class==='chart-crosshair');
    const readout=header.children.at(-1);
    eq(crosshair.children.map(n=>n.tag).join(','),'line,circle');
    plot.events.focus();ok(text(readout).includes('101.00'));ok(text(readout).includes('2026-11-13'));
    eq(readout.attrs['data-active'],'true');eq(crosshair.attrs.visibility,'visible');
    plot.events.pointerleave();eq(readout.attrs['data-active'],'false');eq(crosshair.attrs.visibility,'hidden');
  });
  check('malformed direction forecast cannot bypass snapshot array checks',()=>{let bad=false;try{api.validateSnapshot({...d,direction_probability:{market:{}}});}catch{bad=true;}ok(bad);});
  check('Shenwan weighted estimates cover pending close until an official return arrives',()=>{
    const day='2026-11-20',closed=new Date(day+'T17:00:00+08:00');
    const sector={id:'801780.SI',name:'银行',taxonomy:'SW2021',daily_quote:daily('2026-11-19',100),
      intraday_estimate:{quote_date:day,quote_timestamp:day+'T15:00:00+08:00',change_pct:-1.2,estimate_phase:'close'}};
    eq(api.sectorQuote(sector,closed).value,-1.2);
    eq(api.sectorQuote(sector,new Date('2026-11-21T09:00:00+08:00')).value,-1.2);
    ok(api.newsBoardChange(sector,day,closed).label.includes('盘后权重股估算'));
    const official={...sector,daily_quote:{...daily(day,101),change_pct:2}};
    eq(api.sectorQuote(official,closed).value,2);
    eq(api.newsBoardChange(official,day,closed).label,'正式收盘');
  });
  check('hot themes use supplemental MiniMax judgment and the matching dated quote',()=>{
    const day='2026-11-20',time=day+'T12:30:00+08:00',now=new Date(time),code='885573.TI';
    const news={id:'stock-api-news-a1',published_at:time,credibility:'trusted',sector_ids:[]};
    api.state.sectorHot={trade_date:day,rank_time:time,items:[{code,name:'猪肉',rank:1,change_pct:2.6}]};
    api.state.marketInsights={trade_date:day,themes:{boards:[{code,name:'猪肉',rank:1}]},
      theme_coverage:{reviewed:1,eligible:1},article_labels:{[news.id]:{tone:'mixed',
        impacts:[{sector_code:code,sector_name:'猪肉',direction:'negative',reason:'成本上升',evidence:[]}]}}};
    try {
      const summary=api.sectorNewsSummary({sectors:[],news:[news]},day,now);
      eq(summary.themeCount,1);eq(summary.rows[0].count,1);
      eq(summary.rows[0].tones.mixed,1);eq(summary.rows[0].impact.negative,1);
      eq(api.newsBoardChange(summary.rows[0].sector,day,now).value,2.6);
      eq(api.sectorNewsSummary({sectors:[],news:[news]},'2026-11-21',now).rows.length,0);
    }finally{api.state.marketInsights=null;api.state.sectorHot=null;}
  });
  check('today sector chart keeps tone, sector impact and quote date independent',()=>{
    const day='2026-11-19',now=new Date(day+'T19:00:00+08:00'),id='801780.SI';
    const sector={id,name:'银行',taxonomy:'SW2021',level:'L1',daily_quote:{
      price:300,change_pct:-1.5,quote_date:day,quote_timestamp:day+'T15:00:00+08:00',timestamp_quality:'daily_close'}};
    const a={id:'a',published_at:day+'T15:05:00+08:00',sector_ids:[id,id],llm_analysis:{
      status:'ready',tone:'positive',sector_impacts:[{sector_code:id,direction:'negative'},{sector_code:id,direction:'negative'}]}};
    const missing={id:'b',published_at:day+'T15:15:00+08:00',sector_ids:[id]};
    const rumor={...a,id:'c',credibility:'rumor'};
    const yesterday={...a,id:'d',published_at:'2026-11-18T15:05:00+08:00'};
    const r=api.sectorNewsSummary({sectors:[sector],news:[a,missing,rumor,yesterday]},day,now);
    eq(r.total,2);eq(r.related,2);eq(r.labeled,1);eq(r.rows[0].count,2);
    eq(r.rows[0].tones.positive,1);eq(r.rows[0].impact.negative,1);
    eq(api.newsBoardChange(sector,day,now).value,-1.5);
    eq(api.newsBoardChange(sector,'2026-11-20',new Date('2026-11-20T09:00:00+08:00')).value,null);
    ok(!api.pages.some(([id])=>id==='review'));
  });
  check('news type and title lead the summary box and evidence stays folded',()=>{
    const n={title:'原油上涨',llm_analysis:{status:'ready',summary:'原油涨价利好开采业务，并增加航空燃油成本。',sector_impacts:[{sector_name:'石油石化',direction:'positive',reason:'收入改善',evidence:['原文依据']}],uncertainties:[]}};
    const node=api.newsItem(n,d),box=node.children[0];
    eq(box.className,'news-ai-summary');
    ok(text(box.children[0]).includes('资讯 原油上涨'));
    const out=text(node);ok(out.indexOf('原油上涨')<out.indexOf('全文摘要'));
    ok(out.includes('石油石化 利好'));ok(out.includes('影响依据'));ok(!out.includes('[object Object]'));
    eq(api.newsSummaryCard({summary:'只有摘要'}),null);
  });
  check('weekly summary keeps news and dated disclosures in their own sections',()=>{
    const day='2026-11-21',published='2026-11-20T19:52:11+08:00';
    const entry={title:'公告原始标题',source:'发布公司',disclosed_on:day,published_at:published,url:'https://example.com/notice'};
    const news={title:'快讯原始标题',source:'来源',published_at:published,url:'https://example.com/news'};
    const packet={week_start:'2026-11-16',generated_at:published,sections:{
      market:{text:'市场行情',news:[]},week_news:{text:'工作日快讯',news:[news],
        announcements:{text:'工作日公告',items:[],missing_dates:[]}},weekend_news:{text:'周末快讯',news:[],
        announcements:{text:'周末公告摘要',items:[entry],missing_dates:[]}},outlook:{text:'关注变化',news:[]}}};
    const result=text(api.weekendCommentary(packet,true));
    ok(result.includes('本周资讯和公告'));ok(result.includes('周末资讯和公告'));
    ok(result.includes('快讯原始标题'));ok(result.includes('公告原始标题'));
    ok(result.includes('发布 2026-11-20 19:52 披露日期 2026-11-21'));
    ok(!result.includes('关注变化'));
  });
  check('weekend headlines retain the editorial date and hide obsolete empty states',()=>{
    const published='2026-11-21T01:00:00+08:00',later='2026-11-21T02:00:00+08:00';
    const packet={week_start:'2026-11-16',week_end:'2026-11-20',next_trade_day:'2026-11-23',generated_at:published,sections:{
      market:{text:'市场行情',news:[]},week_news:{text:'工作日快讯',news:[]},
      weekend_news:{text:'暂无周末资讯。',news:[],announcements:{text:'暂无公告。',items:[],missing_dates:[]}},
      outlook:{text:'关注变化',news:[]}},activity:{after:published,updated_at:later,news_count:2,latest_at:later,
        announcement_count:11,disclosed_through:'2026-11-21',news:[{id:'test',source:'示例来源',published_at:later,
          title:'最新快讯',article_text_url:'./data/cloud-articles/'+'a'.repeat(64)+'.json'}]}};
    const view=text(api.weekendCommentary(packet));
    ok(view.includes('新增 2 条快讯'));ok(view.includes('01:00'));ok(view.includes('02:00'));
    ok(view.includes('最新快讯'));ok(view.includes('11 份公告'));
    ok(!view.includes('暂无周末资讯'));ok(!view.includes('暂无公告'));
    const previous=api.state.marketReading;
    try{
      packet.market_through='2026-11-20';
      api.state.marketReading={close_facts:{date:'2026-11-20',text:'本日正式收盘'}};
      ok(text(api.weekendCommentary(packet)).includes('查看周度依据'));
      ok(!text(api.weekendCommentary(packet,true)).includes('周度依据'));
      ok(text(api.weekendCommentary(packet)).includes('查看收盘依据 2026-11-20'));
      ok(!text(api.weekendCommentary(packet,true)).includes('收盘依据'));
      packet.market_through='2026-11-19';
      ok(!text(api.weekendCommentary(packet)).includes('收盘依据'));
      ok(text(api.weekendCommentary(packet)).includes('查看周度依据'));
    }finally{api.state.marketReading=previous;}
    packet.activity.news[0].published_at=published;
    ok(!text(api.weekendCommentary(packet,true)).includes('最新快讯'));
  });
  check('sector news table uses the shared list scroll guard',()=>{
    const tree=api.newsSectorPanel({sectors:[{id:'801010.SI',name:'农林牧渔',taxonomy:'SW2021'}],news:[]},'2026-11-19',now);
    const find=(node,id)=>node.attrs.id===id?node:node.children.map(child=>find(child,id)).find(Boolean);
    eq(find(tree,'news-sector-scroll').attrs['data-list-scroll'],'sector-news');
  });
  check('news chronology uses release instants before pagination and filters',()=>{
    const rows=[
      {id:'unconfirmed',first_seen_at:'2026-11-20T09:00:00+08:00'},
      {id:'invalid',published_at:'unknown'},
      {id:'old',published_at:'2026-11-18T23:59:00+08:00',first_seen_at:'2026-11-20T12:00:00+08:00'},
      {id:'tie-b',published_at:'2026-11-19T15:07:21+08:00'},
      {id:'tie-a',published_at:'2026-11-19T07:07:21Z'},
      {id:'latest',published_at:'2026-11-19 15:08:01'},
      ...Array.from({length:12},(_,i)=>({id:'morning-'+i,published_at:'2026-11-19T10:'+String(i).padStart(2,'0')+':00+08:00'}))
    ].map(row=>({...row,title:row.id,credibility:row.id==='invalid'?'official':'reliable'}));
    const ordered=api.normalizeDashboard({...api.baseData(),news:rows});
    const reversed=api.normalizeDashboard({...api.baseData(),news:[...rows].reverse()});
    eq(ordered.news.map(n=>n.id).join(),reversed.news.map(n=>n.id).join());
    eq(ordered.news.slice(0,3).map(n=>n.id).join(),'latest,tie-a,tie-b');
    eq(ordered.news.slice(-3).map(n=>n.id).join(),'old,invalid,unconfirmed');
    eq(rows[0].id,'unconfirmed');
    const walk=node=>[node,...node.children.flatMap(walk)];
    const list=()=>walk(api.newsPage(ordered)).find(n=>n.className==='news-list');
    const ids=timeline=>timeline.children.filter(n=>n.className==='news-item').map(n=>n.attrs.id.slice(5));
    const timeline=list();
    eq(ids(timeline).join(),ordered.news.slice(0,12).map(n=>n.id).join());
    const pager=timeline.children.find(n=>n.className==='list-pager');
    ok(pager.children.some(n=>n.attrs['aria-current']==='page'));
    pager.children.find(n=>n.attrs['aria-label']==='第 2 页').events.click();
    eq(ids(list()).join(),ordered.news.slice(12).map(n=>n.id).join());
    api.state.newsSearch='tie-';eq(ids(list()).join(),'tie-a,tie-b');api.state.newsSearch='';
    api.state.newsFilter='官方信息';eq(ids(list()).join(),'invalid');api.state.newsFilter='全部';
    api.newsPageView.quickPage=1;
    ordered.news[0].source_id='stock_api:cls';
    Object.assign(ordered.news[1],{source_id:'stock_api:major_news',source:'中证网',credibility:'media'});
    api.state.newsFilter='要闻';
    eq(ids(list()).join(),'tie-a');ok(text(list()).includes('要闻')&&text(list()).includes('中证网'));
    api.state.newsFilter='快讯';ok(!ids(list()).includes('tie-a'));eq(ids(list())[0],'latest');
    api.state.newsFilter='全部';eq(ids(list()).slice(0,3).join(),'latest,tie-a,tie-b');
  });
  check('news loading and initial failure do not pretend a search was empty',()=>{
    const {cloud}=overviewFixture();
    cloud.state.page='news';
    const page=()=>text(cloud.newsPage(cloud.baseData()));
    ok(page().includes('正在读取快讯与摘要'));
    ok(!page().includes('暂无匹配资讯')&&!page().includes('已收录 0 条'));
    cloud.publications.set('cloudNews',{failures:1});
    ok(page().includes('快讯暂未载入')&&!page().includes('暂无匹配资讯'));
    cloud.state.cloudNews={articles:[]};
    ok(page().includes('暂无匹配资讯'));
    ok(!page().includes('快讯暂未载入'));
  });
  check('quick news shows a single latest available digest with its update time',()=>{
    const previous={date:'2026-11-21',generated_at:'2026-11-22T08:10:00+08:00',summary:'上一版可用摘要'};
    const older={date:'2026-11-20',summary:'旧版补全文摘要'};
    const pending={date:'2026-11-22',status:'updating'};
    const makePage=digest=>text(api.newsPage({...api.baseData(),news_digest:digest,previous_news_digest:previous,news_backfill_digest:older}));
    const fallback=makePage(pending);
    ok(fallback.includes('上一版可用摘要'));ok(fallback.includes('更新于 2026-11-22 08:10'));
    ok(!fallback.includes('旧版补全文摘要'));ok(!fallback.includes('今日快讯摘要'));ok(!fallback.includes('上一期快讯摘要'));
    const ready=makePage({...pending,summary:'新生成摘要',generated_at:'2026-11-22T09:10:00+08:00'});
    ok(ready.includes('新生成摘要'));ok(!ready.includes('上一版可用摘要'));
  });
  check('announcement search spans every disclosed day and keeps the latest digest independent',()=>{
    const now='2026-11-22',latestDay='2026-11-21',older='2026-11-19',weekStart='2026-11-16';
    const published=new Date(older+'T15:24:08+08:00').toISOString();
    const latest={date:latestDay,title:'今日选中披露',code:'002000.SZ',name:'示例科技',id:'latest',url:'https://example.com/current'};
    const earlier={date:older,title:'关于重大合同进展的公告',code:'603006',name:'联明股份',id:'earlier',published_at:published,url:'https://example.com/earlier'};
    const packet={trade_date:latestDay,today:now,week_start:weekStart,days:[{date:now,count:0,complete:true}],announcements:[latest],
                  digest:{date:latestDay,generated_at:now+'T09:13:00+08:00',summary:'最近披露日观点',items:[],input_count:1}};
    api.state.announcementWeek={week_start:weekStart,announcements:[latest,earlier],complete:true};
    for(const terms of [['联明'],['603006.sh'],['sh603006'],['603006'],['重大合同'],['联明','重大合同']])ok(api.announcementMatches(earlier,terms));
    ok(!api.announcementMatches(earlier,['603006.sz']));
    api.newsPageView.announcementQuery='６０３００６．ＳＨ';
    const view=text(api.announcementPanel(packet));
    ok(view.includes('本周匹配 1 条'));ok(view.includes(earlier.title));ok(view.includes(older));ok(!view.includes(latest.title));
    ok(view.includes('15:24'));
    const dateOnly={...earlier,published_at:older+'T00:00:00+08:00'};
    api.state.announcementWeek.announcements=[dateOnly];
    const dated=text(api.announcementPanel(packet));
    ok(dated.includes('披露日期 '+older));ok(!dated.includes('00:00'));
    ok(view.includes('最近披露日观点'));ok(view.includes('更新于 2026-11-22 09:13'));
    api.state.announcementWeek=null;api.newsPageView.announcementQuery='';
  });
  check('news cards distinguish the cloud analysis queue from older archived articles',()=>{
    const n={id:'etf',title:'ETF收盘',published_at:'2026-11-19T15:07:00+08:00',analysis_queue:'tencent_news'};
    for(const [state,label] of [['pending','待分析'],['waiting_body','正文待补'],
      ['retry','分析待重试'],['provider_cooldown','分析暂缓']]){
      const card=text(api.newsItem({...n,llm_status:state,analysis_retry_at:'2099-11-19T16:35:00+08:00'},d));
      ok(card.includes(label));eq(card.includes('16:35 后可重试'),['retry','provider_cooldown'].includes(state));
    }
    const past=text(api.newsItem({...n,llm_status:'provider_cooldown',analysis_retry_at:'2020-11-19T16:35:00+08:00'},d));
    ok(past.includes('分析暂缓'));ok(!past.includes('后可重试'));ok(!past.includes('影响待判断'));
    ok(!text(api.newsItem({...n,analysis_queue:undefined,llm_status:'pending'},d)).includes('待分析'));
    ok(!text(api.newsItem({...n,llm_status:'pending',llm_analysis:{status:'ready',summary:'已完成的分析'}},d)).includes('待分析'));
  });
  check('official minutes replace only the same identity and date',()=>{
    const entity={id:'801780.SI',index_code:'801780.SI'},minute=(price,code='801780.SI')=>({price,timestamp:'2026-11-17T14:00:00+08:00',provider:'stock_api',kind:'historical_minute',source_code:code});
    const x={intraday:{'801780.SI':{points:[{price:99,timestamp:'2026-11-17T13:00:00+08:00',provider:'eastmoney_page'},minute(100),{...minute(101),timestamp:'2026-11-17T15:00:00+08:00'}]}}};
    eq(api.intradayFor(x,entity).length,2);eq(api.intradayFor(x,entity)[0].price,100);
  });
  check('today chart draws solid lines and identifies missing minutes within trading sessions',()=>{
    const day='2026-11-18',item={id:'idx'};
    const stamp=t=>`${day}T${t}+08:00`;
    const state={trade_date:day,series:{idx:[
      ['2026-11-17T15:00:00+08:00',90],
      [stamp('11:29:06'),100],[stamp('11:30:03'),101],[stamp('12:03:00'),101],
      [stamp('13:00:01'),102],[stamp('13:01:59'),103],[stamp('13:03:01'),104],[stamp('13:42:00'),105],
    ]}};
    const latest={quote_date:day,quote_timestamp:stamp('13:42:50'),timestamp_quality:'source_reported',price:106};
    const ticks=api.relayIntraday(state,latest,item,day);
    eq(ticks.length,6);eq(ticks.at(-1).price,106);
    const early={...state,recovered:{idx:[[stamp('13:02:00'),99],[stamp('13:01:00'),999],['2026-11-17T13:04:00+08:00',111]]}};
    const bundled=api.relayIntraday(early,latest,item,day);
    eq(bundled.length,7);
    eq(bundled[3].price,103);eq(bundled[3].timestamp_quality,'source_reported');
    eq(bundled[4].price,99);eq(bundled[4].timestamp_quality,'minute_backfill');
    const extra=api.relayIntraday(state,latest,item,day,{trade_date:day,series:early.recovered,
      supplement_sources:{idx:{[day+'T13:02']:'tencent',[day+'T13:01']:'tencent'}}});
    eq(extra[4].provider,'tencent');eq(extra[4].price,99);
    eq(extra[3].provider,undefined);eq(extra[3].price,103);
    const revised=api.relayIntraday(early,latest,item,day,{trade_date:day,series:{idx:[[stamp('13:02:00'),102]]}});
    eq(revised[4].price,102);
    eq(api.relayIntraday(early,latest,item,'2026-11-19').length,0);
    eq(api.relayIntraday(state,latest,item,'2026-11-19').length,0);
    const [header,graph]=api.chart(ticks,{today:true,metric:'intraday',range:null,previousClose:104}).children;
    const readout=header.children.at(-1);
    eq(graph.children.filter(node=>node.attrs.class==='session-line').length,1);
    eq(graph.children.filter(node=>node.attrs.class==='session-interpolation').length,0);
    eq(graph.children.filter(node=>node.attrs.class==='isolated-sample').length,0);
    hoverChart(graph,8+122.5/240*556);
    eq(readout.attrs['data-missing'],'true');
    ok(text(readout).includes('13:02 未采集到数据'));
    eq(graph.children.find(n=>n.attrs.class==='chart-crosshair').children[1].attrs.visibility,'hidden');
    const update=prices=>api.chart(prices,{today:true,metric:'intraday',range:null,previousClose:104}).children;
    const fresh=update([...ticks.slice(0,4),{...ticks[4],timestamp:stamp('13:02:15'),minute:212,seconds:12735,price:108},...ticks.slice(4)]);
    fresh[1].resume(graph.reading,false);
    ok(text(fresh[0]).includes('13:02:15 108.000'));
    hoverChart(graph,8+123.5/240*556);
    eq(readout.attrs['data-missing'],'false');
    ok(text(readout).includes('13:03:01 104.000'));
    const refreshed=update(ticks.map(row=>row.minute===213?{...row,price:109,timestamp:stamp('13:03:33')}:row));
    let resumed=false;
    refreshed[1].focus=options=>{resumed=options.preventScroll;};
    refreshed[1].resume(graph.reading,true);
    ok(resumed);ok(text(refreshed[0]).includes('13:03:33 109.000'));
    const tomorrow=update(ticks.map(row=>({...row,timestamp:row.timestamp.replace(day,'2026-11-19')})));
    tomorrow[1].resume(graph.reading,true);
    ok(!tomorrow[1].reading);
    const change=readout.children.find(node=>node.className==='chart-change');
    eq(text(change),'0.00%');eq(change.attrs['data-direction'],'neutral');
    hoverChart(graph,8+120.5/240*556);
    eq(text(change),'-1.92%');eq(change.attrs['data-direction'],'down');
    hoverChart(graph,8+122.5/240*556);eq(text(change),'');
    hoverChart(graph,8+119.9/240*556);
    ok(text(readout).includes('11:30:03 101.000'));
    hoverChart(graph,8+120.1/240*556);
    ok(text(readout).includes('13:00:01 102.000'));
    eq(graph.children.filter(n=>n.attrs.class==='lunch-break').length,0);
    ok(text(graph).includes('11:30 / 13:00'));
    const lines=graph.children.filter(n=>n.attrs.class==='session-line');
    eq(lines[0].attrs.stroke,'var(--market-price,#4c85d5)');
    ok(lines[0].attrs.d.includes('L286.00 '));
    ok(lines[0].attrs.d.includes('L286.04 '));
    hoverChart(graph,7);
    eq(readout.attrs['data-active'],'false');
    eq(graph.reading,null);
  });
  check('daily curves bridge only verified missing sessions without creating observations',()=>{
    const rows=[{date:'2026-11-13',close:100},{date:'2026-11-16',close:101},{date:'2026-11-18',close:103}];
    const ordinary=api.chart(rows,{metric:'index',range:null}).children.at(-1);
    eq(ordinary.children.filter(n=>n.attrs.class==='session-interpolation').length,0);
    const trace=ordinary.children.find(n=>n.tag==='path'&&n.attrs.fill==='none');
    eq(trace.attrs.stroke,'var(--market-price,#4c85d5)');
    eq(ordinary.children.find(n=>n.tag==='circle').attrs.fill,trace.attrs.stroke);
    const [header,graph]=api.chart(rows,{metric:'index',range:null,sessions:['2026-11-12','2026-11-17','2026-11-19']}).children;
    const line=graph.children.find(n=>n.tag==='path'&&n.attrs.fill==='none');
    eq((line.attrs.d.match(/M/g)||[]).length,1);
    hoverChart(graph,8+556*2/3);
    ok(text(header).includes('2026-11-17 未采集到数据'));
    graph.events.focus();graph.events.keydown({key:'ArrowLeft',preventDefault(){}});
    ok(graph.attrs['aria-label'].includes('2026-11-16'));ok(!graph.attrs['aria-label'].includes('2026-11-17'));
  });
  check('market cap and explicitly timed historical quotes mark their own missing data',()=>{
    const [capHeader,cap]=api.chart([{date:'2026-11-12',value:1e8},{date:'2026-11-16',value:2e8}],
      {metric:'cap',sessions:['2026-11-13'],range:null}).children;
    hoverChart(cap,286);
    ok(text(capHeader).includes('2026-11-13 未采集到数据'));
    const rows=['09:30','09:32'].map((hm,i)=>({timestamp:'2026-11-18T'+hm+':00+08:00',
      price:100+i,provider:'stock_api',kind:'historical_minute',frequency:'1min'}));
    const [header,graph]=api.chart(rows,{metric:'intraday',range:null}).children;
    hoverChart(graph,286);
    ok(text(header).includes('09:31 未采集到数据'));
    const [snapshotHeader,snapshot]=api.chart(rows.map(r=>({...r,kind:null})),{metric:'intraday',range:null}).children;
    hoverChart(snapshot,286);
    ok(!text(snapshotHeader).includes('未采集到数据'));
  });
  check('recovered bars fill only their own missing minute, date and index',()=>{
    const day='2026-11-19', stamp=t=>day+'T'+t+'+08:00';
    const live={trade_date:day,series:{a:[[stamp('09:51:02'),101],[stamp('09:53:01'),103]]}};
    const recovery={trade_date:day,series:{a:[[stamp('09:51:59'),999],[stamp('09:52:00'),102],null,[stamp('12:00:00'),2]],b:[[stamp('09:54:00'),1]]}};
    const points=api.relayIntraday(live,null,{id:'a'},day,recovery);
    eq(points.map(p=>p.price).join(','),'101,102,103');eq(points[1].timestamp_quality,'minute_backfill');
    eq(api.relayIntraday(live,null,{id:'a'},day,{...recovery,trade_date:'2026-11-18'}).length,2);
  });
  function overviewFixture(getNow = Date.now) {
    const page = new TestNode('root'), events = {};
    const cloud = startDisplay({...doc, addEventListener(name,fn){events[name]=fn;}, querySelector: selector =>
      selector === 'meta[name="radar-live-quotes"]' ? {content:'sxdata'} : page},getNow);
    const day = new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai'}).format(getNow());
    const indices = ['上证指数','深证成指','创业板指','沪深300','科创50','中证500'];
    const ids = ['sh000001','sz399001','sz399006','sh000300','sh000688','sh000905'];
    const market = indices.map((name,i)=>({id:ids[i],name,provider:'stock_api'}));
    const sectors = Array.from({length:16},(_,i)=>({
      id:`0000${32+i}.SH`, name:'行业'+String(i+1).padStart(2,'0'),
      provider:'stock_api',taxonomy:'SSE',price:i===15?null:100+i,amount:1e8*(16-i),
      change_pct:i===15?null:i-7,quote_timestamp:day+'T00:00:00+08:00',
      quote_date:day,timestamp_quality:'source_reported',
    }));
    const sw = {id:'801780.SI',name:'申万银行',taxonomy:'SW2021',level:'L1',provider:'stock_api'};
    cloud.state.data = {...cloud.baseData(),market,sectors:[sw]};
    cloud.state.sectorCatalog = {items:sectors.map(({id,name})=>({code:id,name,kind:'industry'}))};
    const feed = {schema_version:1,source:'sxdata_relay',trade_date:day,market,sectors};
    const nodes = (node,match) => (match(node)?[node]:[]).concat(
      node.children.flatMap(child=>nodes(child,match)));
    function byId(id) {
      const matches = nodes(page,n=>n.attrs.id===id);
      eq(matches.length,1);
      return matches[0];
    }
    function buttons(id,predicate) {
      return nodes(byId(id),n=>n.tag==='button'&&predicate(n));
    }
    function select(id,predicate) {
      const matches = buttons(id,predicate);
      ok(matches.length>0,'missing control in '+id);
      matches[0].events.click();
    }
    const named = name => n => text(n).includes(name);
    const chartTitle = id => text(nodes(byId(id),n=>/^h[1-6]$/.test(n.tag))[0]);
    return {cloud,page,events,market,sectors,feed,sw,nodes,byId,buttons,select,named,chartTitle};
  }

  check('SW close matches the tile without turning a weighted minute into an official price',()=>{
    const day='2026-12-28',stamp=hour=>day+'T'+hour+'+08:00';
    const f=overviewFixture(()=>Date.parse(stamp('18:00:00'))),{cloud,sw,nodes}=f;
    const snapshot={source:'sxdata_relay',trade_date:day,series:{[sw.id]:[[stamp('14:59:00'),99],[stamp('15:00:01'),98]]}};
    cloud.state.relayIntraday=snapshot;
    const sector={...sw,history:[{date:'2026-12-25',close:100}],daily_quote:daily('2026-12-25',100),
      intraday_estimate:{quote_date:day,quote_timestamp:stamp('15:00:01'),change_pct:-2,estimate_phase:'close'}};
    const render=()=>cloud.trendPanel({market:[]},sector,{metric:'intraday'});
    const read=(panel,cls)=>text(nodes(panel,n=>n.className===cls)[0]);
    const pending=render();
    ok(read(pending,'chart-meta').includes('-2.00%'));ok(!text(pending).includes('申万收盘'));
    sector.intraday_estimate.price=98.5;sector.intraday_estimate.change_pct=-1.5;
    ok(read(render(),'chart-meta').includes('-1.50%'));
    ok(!text(cloud.trendPanel({market:[]},sector,{metric:'index'})).includes('市值加权'));
    sector.daily_quote={...daily(day,101.5),change_pct:1.5};
    const close=render(),meta=read(close,'chart-meta');
    ok(meta.includes('101.50')&&meta.includes('+1.50%')&&meta.includes('申万收盘'),meta);
    ok(read(close,'legend').includes('权重股估算'));
    const plot=nodes(close,n=>n.attrs.class==='chart session-chart')[0];
    plot.events.focus();
    const value=read(close,'chart-readout');
    ok(value.includes('98.000')&&value.includes('-2.00%')&&value.includes('权重股估算'),value);
    const fixed=cloud.relayIntraday(snapshot,null,sw,day,{trade_date:day,series:{[sw.id]:[[stamp('15:00:00'),101.5]]}});
    eq(fixed[0].timestamp_quality,'constituent_estimate');eq(fixed[1].timestamp_quality,'minute_backfill');
    eq(fixed[1].price,101.5);
    const direct=cloud.relayIntraday(snapshot,{quote_date:day,quote_timestamp:stamp('15:00:00'),price:101.5,timestamp_quality:'source_reported'},sw,day);
    eq(direct.at(-1).price,101.5);eq(direct.at(-1).timestamp_quality,'source_reported');
    const dailyPanel=cloud.trendPanel({market:[]},sector,{metric:'index'});
    ok(!text(dailyPanel).includes('权重股估算'));
  });

  check('news search commits Chinese only after composition ends',()=>{
    const f=overviewFixture();
    f.cloud.state.page='news';
    f.cloud.render();
    const input=f.byId('news-search');
    let prevented=0;
    const down=tag=>f.events.mousedown({target:{closest:q=>q===tag},preventDefault(){prevented++;}});
    down('nav');
    eq(prevented,0);
    input.events.compositionstart();
    down('main');
    eq(prevented,0);
    down('nav');
    eq(prevented,1);
    input.value='ying';
    input.events.input({target:input,isComposing:true});
    eq(f.cloud.state.newsSearch,'');
    eq(f.byId('news-search'),input);
    input.value='英伟达';
    input.events.compositionend({target:input});
    down('nav');
    eq(prevented,1);
    eq(f.cloud.state.newsSearch,'英伟达');
    eq(f.byId('news-search').value,'英伟达');
  });

  check('overview retains weekend coverage until the next dated trade reading arrives',()=>{
    const f=overviewFixture(),state=f.cloud.state,day=f.feed.trade_date;
    const older=new Date(Date.parse(day+'T00:00:00Z')-86400000).toISOString().slice(0,10);
    state.weekendBrief={week_start:older,week_end:older,market_through:older,next_trade_day:day,
      generated_at:older+'T15:00:00+08:00',sections:Object.fromEntries(
        ['market','week_news','weekend_news','outlook'].map(key=>[key,{text:'周度样例',news:[]}]))};
    state.marketReading={trade_date:day,status:'pending'};
    f.cloud.render();
    const weekly=f.nodes(f.page,n=>n.attrs['data-reader-key']==='weekly-market-brief')[0];
    eq(weekly.tag,'details');eq(weekly.attrs.open,undefined);
    ok(text(weekly.children[0]).includes('周度简报'));
    for(const label of ['周度简报','本周行情','本周资讯','周末资讯','下周展望','仅作信息参考'])ok(text(f.page).includes(label));
    state.marketReading={trade_date:day,status:'ready',summary:'下一交易日简评',last_slot:'09:31',last_trade_reading:day,news:[]};
    f.cloud.render();ok(text(f.page).includes('下一交易日简评'));ok(!text(f.page).includes('周度简报'));
    state.marketReading={trade_date:day,status:'pending',last_trade_reading:day};
    f.cloud.render();ok(!text(f.page).includes('周度简报'));
  });

  check('preopen shows dated market facts until the prior-close reading is available',()=>{
    const date='2026-12-10',prior='2026-12-09';
    const f=overviewFixture(()=>Date.parse(date+'T08:30:00+08:00'));
    const packet={trade_date:date,status:'pending',close_facts:{date:prior,text:'主要指数1涨、5跌。'},
      signals:[{id:'yield_spread',title:'股债比较',date:prior,text:'同日股债差1.00个百分点。',
        source:'中债与A股样本',href:'/#overview'}]};
    f.cloud.state.marketReading=packet;
    f.cloud.render();
    ok(text(f.page).includes('最新收盘观察'));
    ok(text(f.page).includes(prior+' 收盘'));
    const evidence=f.nodes(f.page,n=>n.attrs['data-reader-key']==='market-signals')[0];
    ok(text(evidence).includes('股债比较'));
    eq(evidence.attrs.open,undefined);
    packet.recent_close={trade_date:prior,summary:'成交量回落，行业分化。',news:[],as_of:prior+'T15:00:00+08:00'};
    f.cloud.render();
    ok(text(f.page).includes('市场简评'));
    ok(text(f.page).includes('成交量回落，行业分化。'));
    ok(!text(f.page).includes('最新收盘观察'));
    packet.recent_close.as_of=prior+'T14:57:03+08:00';
    packet.recent_close.summary='14:57 申万估算14涨17跌。';
    packet.close_facts={date:prior,sector_count:31,text:'正式收盘9涨、22跌。'};
    f.cloud.render();
    ok(text(f.page).includes('最新收盘观察'));
    ok(text(f.page).includes('正式收盘9涨、22跌'));
    const older=f.nodes(f.page,n=>n.attrs['data-reader-key']==='pre-close-reading-'+prior)[0];
    ok(text(older).includes('14:57 早前简评'));
    ok(text(older).includes('14涨17跌'));
    eq(older.attrs.open,undefined);
    packet.recent_close.as_of=prior+'T15:00:06+08:00';
    f.cloud.render();
    ok(text(f.page).includes('正式收盘9涨、22跌'));
    packet.status='ready';
    packet.summary='今日指数涨跌互现。';
    packet.as_of=date+'T09:32:04+08:00';
    packet.news=[];
    f.cloud.render();
    ok(text(f.page).includes('今日指数涨跌互现。'));
    ok(!text(f.page).includes('14涨17跌'));
  });

  check('carousel keeps its requested destination until a manual gesture or scroll end',()=>{
    const rail=new TestNode('div');
    rail.clientWidth=200;rail.scrollWidth=700;rail.scrollLeft=0;
    rail.children=Array.from({length:7},(_,i)=>({offsetLeft:i*100}));
    rail.querySelector=()=>true;
    const moves=[];
    rail.scrollTo=opts=>moves.push(opts.left);
    let pager;
    const cloud=startDisplay({...doc,getElementById:id=>id==='index-rail'?rail:id==='index-pages'?pager:null});
    pager=cloud.indexPages();cloud.observeIndexRail(rail);
    const [prev,,next]=pager.children;
    next.events.click();
    eq(rail.requestedLeft,200);
    next.events.click();
    eq(rail.requestedLeft,400);
    next.events.click();
    eq(rail.requestedLeft,500);
    prev.events.click();
    eq(rail.requestedLeft,400);
    rail.events.scrollend();
    eq(rail.requestedLeft,null);
    rail.scrollLeft=300;next.events.click();
    rail.events.wheel();
    eq(rail.requestedLeft,null);
    prev.events.click();
    eq(moves.join(','),'200,400,500,400,400,200');
    rail.events.pointerdown();
    eq(rail.requestedLeft,null);
    eq(moves[moves.length-1],300);
    rail.events.touchstart({touches:[{}]});
    const hold=rail.deferUntil;
    rail.events.touchend({touches:[]});
    ok(rail.deferUntil<hold);
    rail.events.touchstart({touches:[{}]});
    rail.events.touchcancel({touches:[]});
    ok(rail.deferUntil<hold);
  });
  check('closed overview uses the archived session for the selected index',()=>{
    const f=overviewFixture(),state=f.cloud.state,day=f.feed.trade_date;
    const friday=new Date(Date.parse(day+'T00:00:00Z')-86400000).toISOString().slice(0,10);
    const [index,other]=f.market;
    const points=(date,first)=>[[date+'T09:30:07+08:00',first],[date+'T09:31:01+08:00',first+1]];
    state.liveQuotes={...f.feed,collector:{session:'closed'}};
    state.relayIntraday={trade_date:day,series:{[index.id]:points(day,999)}};
    state.minuteRecovery={trade_date:day,series:{},previous_session:{trade_date:friday,
      series:{[index.id]:points(friday,301),[other.id]:points(friday,420)},recovered:{}}};
    f.cloud.render();
    eq(f.byId('index-rail').attrs['data-list-scroll'],'overview-indices');
    const chart=()=>text(f.byId('overview-trend'));
    ok(chart().includes('最近交易日分时 '+friday));ok(chart().includes('302.00'));ok(!chart().includes('1,000.00'));
    f.select('overview-indices',n=>n.attrs.id==='market-select-'+other.id);
    ok(chart().includes('421.00'));ok(chart().includes(friday));
  });

  check('overview swaps prior-day data for a loading state at opening',()=>{
    const day='2026-12-09',prior='2026-12-08';
    let now=Date.parse(day+'T09:29:00+08:00');
    const f=overviewFixture(()=>now),state=f.cloud.state,index=f.market[0];
    const point=(date,price)=>[[date+'T09:30:10+08:00',price],[date+'T09:31:10+08:00',price+1]];
    const quote=(date,price)=>({...index,provider:'stock_api',price,change_pct:1,quote_date:date,
      quote_timestamp:date+'T09:31:00+08:00',timestamp_quality:'source_reported'});
    state.liveQuotes={...f.feed,trade_date:prior,collector:{session:'post_close'},market:[quote(prior,501)]};
    state.relayIntraday={trade_date:prior,series:{[index.id]:point(prior,501)}};
    f.cloud.render();
    const graph=()=>text(f.byId('overview-trend')),card=()=>text(f.byId('market-select-'+index.id));
    ok(graph().includes('最近交易日分时 '+prior));ok(graph().includes('502.00'));
    ok(card().includes('501.00'));
    now=Date.parse(day+'T09:32:00+08:00');
    f.cloud.render();
    ok(graph().includes('等候今日分时数据'));ok(!graph().includes('502.00'));ok(!graph().includes(prior));
    ok(card().includes('行情更新中'));ok(!card().includes('501.00'));
    state.liveQuotes={...f.feed,collector:{session:'morning'},market:[quote(day,511)]};
    state.relayIntraday={trade_date:day,series:{[index.id]:point(day,511)}};
    f.cloud.render();
    ok(graph().includes('今日分时 '+day));ok(graph().includes('512.00'));
    ok(card().includes('511.00'));ok(!card().includes('行情更新中'));
  });

  check('sector radar opens the THS catalogue with paging, quote dates and real detail links',()=>{
    const f=overviewFixture(),state=f.cloud.state;
    state.page='sectors';state.liveQuotes=f.feed;
    const date=f.feed.trade_date;
    const codes=Array.from({length:22},(_,i)=>`${883000+i}.TI`);
    state.thsCatalog={items:[...codes.map((code,i)=>({code,name:'测试概念'+i,kind:'N'})),
      {code:'881001.TI',name:'同花顺测试行业',kind:'I'}]};
    state.sectorReference={quotes:{[codes[3]]:{quote_date:date,price:321.45,change_pct:2.5}}};
    state.boardLiveSummary={trade_date:date,items:{[codes[3]]:{quote_at:date+'T00:00:00+08:00',change_pct:9,quoted_count:9,total_count:10}}};
    state.trends={boards:[{id:codes[3],group:'ths',rank_basis:'total_market_cap',rank_date:date,rank_coverage:.96,
      leaders:[{id:'600000.SH',name:'排名样本',rank_value:5e10}]},
     {id:codes[4],group:'ths',rank_basis:'ranking_pending',leaders:[]}]};
    f.cloud.render();
    const click=label=>f.nodes(f.page,n=>n.tag==='button'&&text(n)===label)[0].events.click();
    click('同花顺');
    ok(text(f.byId('sector-quote-scroll')).includes('同花顺测试行业'));
    ok(!text(f.byId('sector-quote-scroll')).includes('测试概念'));
    f.nodes(f.page,n=>n.tag==='button'&&text(n)==='全部').at(-1).events.click();
    const quoted=f.nodes(f.page,n=>n.tag==='tr'&&text(n).includes('测试概念3'))[0];
    ok(text(f.page).includes('23 个板块'));ok(text(quoted).includes('+2.50%'));ok(!text(quoted).includes('+9.00%'));
    ok(f.nodes(f.page,n=>n.tag==='a'&&n.attrs.href==='./sector/?code='+codes[3]).length===1);
    ok(text(f.page).includes('主要成分股'));ok(text(f.page).includes('排名样本'));ok(text(f.page).includes('总市值前 1'));
    click('概念');eq(f.nodes(f.page,n=>n.tag==='button'&&n.className==='sector-name').length,20);
    click('下一页');eq(f.nodes(f.page,n=>n.tag==='button'&&n.className==='sector-name').length,2);
    const quotes=f.byId('sector-quote-scroll'),searchControl=f.byId('sector-search');
    const [first,second]=f.nodes(quotes,n=>n.tag==='tr'&&typeof n.events.click==='function');
    const [firstName,secondName]=f.nodes(quotes,n=>n.className==='sector-name');
    quotes.scrollTop=150;
    secondName.events.click({stopPropagation(){}});
    ok(f.byId('sector-quote-scroll')===quotes,'sector selection rebuilt the quote table');
    ok(f.byId('sector-search')===searchControl,'sector selection rebuilt the search controls');
    eq(quotes.scrollTop,150);ok(text(f.page).includes('2 / 2'));
    eq(first.className,'');eq(second.className,'selected');
    eq(firstName.attrs['aria-pressed'],'false');eq(secondName.attrs['aria-pressed'],'true');
    ok(text(f.byId('sector-radar-detail')).includes(text(secondName)+' 行情快照'));
    first.events.click();
    ok(f.byId('sector-quote-scroll')===quotes,'row selection rebuilt the quote table');
    ok(text(f.byId('sector-radar-detail')).includes(text(firstName)+' 行情快照'));
    const search=f.byId('sector-search');search.value='８８３００３．ｔｉ';
    search.events.input({target:search});eq(f.nodes(f.page,n=>n.tag==='button'&&n.className==='sector-name').length,1);
    ok(text(f.page).includes(date+' 收盘'));eq(state.taxonomy,'sse');
    const other=f.byId('sector-search');other.value=codes[4];other.events.input({target:other});
    ok(text(f.page).includes('等待同日总市值覆盖'));ok(!text(f.page).includes('排名样本'));
  });

  check('popular technology uses the same THS boards and hot-rank order in both views',()=>{
    const f=overviewFixture(),state=f.cloud.state,date=f.feed.trade_date;
    const [cpo,pcb,robot,semi,equipment,cloud,ai,aiApp,compute,laser,pork]=[
      ['886033.TI','共封装光学(CPO)'],['885959.TI','PCB概念'],['886069.TI','人形机器人'],
      ['881121.TI','半导体','I'],['884229.TI','半导体设备','I'],['885362.TI','云计算'],
      ['885728.TI','人工智能'],['886108.TI','AI应用'],['886050.TI','算力租赁'],
      ['886054.TI','光刻机'],['885573.TI','猪肉']
    ].map(([code,name,kind='N'])=>({code,name,kind}));
    state.liveQuotes=f.feed;
    state.thsCatalog={items:[cpo,pcb,robot,semi,equipment,cloud,ai,aiApp,compute,laser,pork]};
    state.sectorReference={quotes:{[equipment.code]:{quote_date:date,price:329.15,change_pct:2.5}}};
    state.sectorHot={trade_date:date,rank_time:'10:30:00',items:[{...cpo,rank:4},{...pork,rank:1},{...pcb,rank:2}]};
    f.cloud.render();
    f.select('overview-industries',n=>n.attrs.id==='directory-filter-tech');
    const tiles=()=>f.buttons('overview-industries',n=>(n.className||'').split(' ').includes('sw-tile'));
    const expected=[pcb,cpo,robot,semi,equipment,ai,aiApp,compute,cloud];
    eq(tiles().map(n=>n.attrs.id).join(','),expected.map(x=>'overview-industry-'+x.code).join(','));
    const input=f.byId('directory-search');
    input.value='具身智能';input.events.input({target:input});
    eq(tiles().length,1);ok(text(tiles()[0]).includes(robot.name));

    state.page='sectors';f.cloud.render();
    const click=label=>f.nodes(f.page,n=>n.tag==='button'&&text(n)===label)[0].events.click();
    click('同花顺');click('热门科技');
    const rows=f.nodes(f.byId('sector-quote-scroll'),n=>n.tag==='tr'&&typeof n.events.click==='function');
    eq(rows.length,expected.length);
    expected.forEach((item,i)=>ok(text(rows[i]).includes(item.code)));
    ok(text(rows[0]).includes('#2'));ok(text(rows[1]).includes('#4'));
    ok(text(rows[4]).includes('+2.50%'));
  });

  check('delayed industry feed populates only the board below the six market indices',()=>{
    const f=overviewFixture();
    f.cloud.render();
    const boards=f.nodes(f.page,n=>['overview-indices','overview-industries'].includes(n.attrs.id));
    eq(boards.map(n=>n.attrs.id).join(','),'overview-indices,overview-industries');
    eq(f.buttons('overview-indices',n=>n.attrs['aria-controls']==='overview-trend').length,6);
    ok(f.chartTitle('overview-trend').includes(f.market[0].name));
    ok(text(f.byId('overview-industries')).includes(f.sw.name));
    eq(f.cloud.state.taxonomy,'sw');eq(f.byId('overview-taxonomy-sw').attrs['aria-pressed'],'true');
    f.byId('directory-filter-hot').events.click();
    ok(!text(f.byId('overview-industries')).includes(f.sw.name));
    f.cloud.state.liveQuotes=f.feed;
    f.cloud.render();
    const industryNames=f.sectors.map(s=>s.name);
    const tileButtons=()=>f.buttons('overview-industries',n=>(n.className||'').split(' ').includes('sw-tile')
      && n.attrs['aria-controls']==='overview-sector-trend' && n.attrs['aria-pressed']!==undefined);
    eq(tileButtons().length,10);
    ok(text(f.byId('overview-industries')).includes('交易所成交活跃榜'));
    f.byId('overview-taxonomy-sse').events.click();
    const first=tileButtons();eq(first.length,12);
    f.select('overview-industries',n=>text(n)==='下一页');
    const tiles=[...first,...tileButtons()];eq(tiles.length,16);
    for(const name of industryNames) {
      ok(tiles.some(f.named(name)),name+' missing from industry board');
      ok(!text(f.byId('overview-indices')).includes(name));
    }
    for(const index of f.market)ok(!text(f.byId('overview-industries')).includes(index.name));
    const missing=text(tiles.find(f.named(f.sectors[15].name)));
    ok(missing.includes('—'));ok(!missing.includes('0.00%'));
    f.select('overview-industries',n=>text(n)==='上一页');
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[0].name));

    const day=f.feed.trade_date;
    const prior=new Date(Date.parse(day+'T00:00:00Z')-86400000).toISOString().slice(0,10);
    const older={...f.sectors[1],quote_date:prior,quote_timestamp:prior+'T14:59:00+08:00',change_pct:12};
    const index={...f.market[0],price:3333,quote_date:day,quote_timestamp:day+'T00:00:00+08:00',timestamp_quality:'source_reported'};
    f.cloud.state.liveQuotes={...f.feed,market:[index,...f.market.slice(1)],
      sectors:f.sectors.map(sector=>sector.id===older.id?older:sector)};
    f.cloud.render();
    ok(text(f.byId('overview-indices')).includes('3,333.00'));
    const tile=f.buttons('overview-industries',n=>(n.className||'').includes('sw-tile')&&f.named(older.name)(n))[0];
    ok(text(tile).includes(prior+' 参考'));ok(!text(tile).includes('+12.00%'));
  });

  check('each broad index opens research for its own published exchange code',()=>{
    const f=overviewFixture();
    f.cloud.state.liveQuotes=f.feed;f.cloud.render();
    const expected=['000001.SH','399001.SZ','399006.SZ','000300.SH','000688.SH','000905.SH'];
    f.market.forEach((market,i)=>{
      f.select('overview-indices',f.named(market.name));
      const links=f.nodes(f.byId('overview-trend'),n=>n.tag==='a' && n.attrs.href==='./asset/?type=index&code='+expected[i]);
      eq(links.length,1);
    });
  });

  check('industry tiles and rankings do not replace the index or change its chart controls',()=>{
    const f=overviewFixture();
    f.cloud.state.liveQuotes=f.feed;f.cloud.render();
    f.select('overview-indices',f.named(f.market[1].name));
    f.select('overview-trend',n=>text(n)==='日线');
    f.select('overview-trend',n=>text(n)==='3M');
    f.byId('overview-taxonomy-sse').events.click();
    f.select('overview-industries',n=>n.attrs['aria-pressed']!==undefined&&f.named(f.sectors[2].name)(n));
    eq(f.cloud.state.page,'overview');
    ok(f.chartTitle('overview-trend').includes(f.market[1].name));
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[2].name));
    const selectedMode=(label)=>f.buttons('overview-trend',n=>text(n)===label&&n.className==='active').length;
    eq(selectedMode('日线'),1);eq(selectedMode('3M'),1);
    f.select('overview-industries',n=>(n.className||'').split(' ').includes('leader-row')&&f.named(f.sectors[14].name)(n));
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[14].name));
    eq(selectedMode('日线'),1);
    f.select('overview-indices',f.named(f.market[2].name));
    ok(f.chartTitle('overview-trend').includes(f.market[2].name));
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[14].name));
    ok(text(f.byId('overview-industries')).includes('2 / 2'),'rank jump must also reveal its tile');
    const selectedTiles=f.buttons('overview-industries',n=>(n.className||'').split(' ').includes('sw-tile')
      && n.attrs['aria-pressed']==='true');
    eq(selectedTiles.length,1);ok(f.named(f.sectors[14].name)(selectedTiles[0]));
    f.cloud.state.liveQuotes={...f.feed,sectors:[...f.sectors].reverse()};
    f.cloud.render();
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[14].name));
  });

  check('an industry-only publication remains usable while market data is absent',()=>{
    const f=overviewFixture();
    f.cloud.state.data=f.cloud.baseData();
    f.cloud.state.liveQuotes={...f.feed,market:[]};
    f.cloud.render();
    f.byId('overview-taxonomy-sse').events.click();
    f.select('overview-industries',n=>n.attrs['aria-pressed']!==undefined&&f.named(f.sectors[3].name)(n));
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[3].name));
    ok(!text(f.byId('overview-indices')).includes(f.sectors[3].name));
    f.cloud.state.liveQuotes=f.feed;
    f.cloud.render();
    ok(f.chartTitle('overview-trend').includes(f.market[0].name));
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[3].name));
  });

  check('China and overseas index cards switch with their own selected charts',()=>{
    const f=overviewFixture();
    const history=[{date:'2026-10-12',close:4012,complete:true},{date:'2026-10-13',close:4044,change_pct:.8,complete:true}];
    f.cloud.state.cloudDaily={bars:{},stocks:{},global_indices:{
      HSI:{id:'HSI',name:'恒生指数',market:'HK',history},
      SPX:{id:'SPX',name:'标普500指数',market:'US',history},
      DJI:{id:'DJI',name:'道琼斯工业指数',market:'US',history},
    }};
    f.cloud.render();
    const cards=()=>text(f.byId('overview-indices'));
    ok(cards().includes(f.market[0].name)&&cards().includes('恒生指数'));
    ok(!cards().includes('标普500指数'));
    f.select('overview-indices',f.named('恒生指数'));
    ok(f.chartTitle('overview-trend').includes('恒生指数'));
    ok(text(f.byId('overview-trend')).includes('香港时间'));
    f.select('overview-trend',n=>text(n)==='日线');
    const toolbars=f.nodes(f.byId('overview-trend'),n=>n.className==='panel-tools');
    eq(toolbars.length,1);
    const [toolbar]=toolbars;
    eq(toolbar.children.filter(n=>n.className==='segmented').length,2);
    ok(!toolbar.children.some(n=>n.className==='panel-tools'));
    f.select('overview-trend',n=>text(n)==='3M');
    f.select('overview-indices',n=>n.attrs.id==='index-region-foreign');
    ok(cards().includes('标普500指数')&&!cards().includes('恒生指数')&&!cards().includes(f.market[0].name));
    f.select('overview-indices',f.named('标普500指数'));
    ok(f.chartTitle('overview-trend').includes('标普500指数'));
    ok(text(f.byId('overview-trend')).includes('纽约时间'));
    f.select('overview-indices',n=>n.attrs.id==='index-region-china');
    ok(f.chartTitle('overview-trend').includes('恒生指数'));
    f.select('overview-indices',n=>n.attrs.id==='index-region-foreign');
    ok(f.chartTitle('overview-trend').includes('标普500指数'));
  });
  check('overseas quote age is measured per exchange, never by download order',()=>{
    const {cloud}=overviewFixture(()=>Date.parse('2026-10-16T10:55:00+08:00'));
    const market=(a,b)=>({trade_date:'2026-10-15',global_intraday:{HSI:a,HKTECH:b}});
    const tick=(m,p)=>({date:'2026-10-16',points:[['2026-10-16T10:'+m+':00+08:00',p]]});
    const a=tick('48',22500),b=tick('49',22503),x=tick('51',3401),y=tick('52',3402);
    const full=cloud.state.cloudDaily={...market(b,x),arrived:1,stocks:{A:{}}};
    const small=cloud.state.indexDaily={...market(a,y),arrived:2};
    const result=cloud.indexMarket();
    eq(result.global_intraday.HSI,b);
    eq(result.global_intraday.HKTECH,y);
    eq(cloud.indexMarket(),result);
    eq(full.global_intraday.HKTECH,x);eq(small.global_intraday.HSI,a);
    eq(cloud.newerSessions(full,{...market(tick('57',123),x)}),full);
    eq(cloud.newerSessions(full,market(tick('49',22517),x)),full);
    cloud.state.cloudDaily={...market(b,x),arrived:3};
    eq(cloud.indexMarket().global_intraday.HKTECH,y);
    eq(cloud.indexMarket().stocks,undefined);
    const next=market({...b,date:'2026-10-17',points:[]},x);
    eq(cloud.newerSessions(next,full),next);
    const history=[1,2,3].map(close=>({close}));
    cloud.state.cloudDaily={...full,global_indices:{HSI:{history}}};
    cloud.state.indexDaily={...small,tile_history:true,global_indices:{HSI:{history:history.slice(1)}}};
    cloud.state.page='indices';
    eq(cloud.indexMarket().global_indices.HSI.history.length,2);
    cloud.state.page='overview';
    eq(cloud.indexMarket().global_indices.HSI.history,history);
    eq(cloud.indexMarket().global_intraday.HKTECH,y);
    cloud.state.page='indices';
    eq(cloud.indexMarket().global_indices.HSI.history.length,2);
  });
  check('global indices use their local minute sessions and can switch to daily bars',()=>{
    const f=overviewFixture(()=>Date.parse('2026-10-17T12:00:00+08:00'));
    const history=[{date:'2026-10-12',close:4012,complete:true},{date:'2026-10-13',close:4044,change_pct:.8,complete:true}];
    const day='2026-10-13';
    const points=(times,zone)=>times.map(([clock,value])=>[day+'T'+clock+':00'+zone,value]);
    f.cloud.state.cloudDaily={bars:{},stocks:{},global_indices:{
      HSI:{id:'HSI',name:'恒生指数',market:'HK',history},
      SPX:{id:'SPX',name:'标普500指数',market:'US',history},
    },global_intraday:{
      HSI:{date:day,provider:'tencent',windows:[[day+'T09:30:00+08:00',day+'T12:00:00+08:00'],
        [day+'T13:00:00+08:00',day+'T16:10:00+08:00']],points:points([['09:30',3990],['16:08',4045]],'+08:00')},
      SPX:{date:day,provider:'sina',windows:[[day+'T09:30:00-04:00',day+'T16:00:00-04:00']],
        points:points([['09:30',3980],['16:00',4022]],'-04:00')},
    }};
    f.cloud.render();
    f.select('overview-indices',f.named('恒生指数'));
    const hkEntry=f.cloud.state.cloudDaily.global_intraday.HSI;
    const hk=f.cloud.state.cloudDaily.global_indices.HSI;
    hk.history=history.slice(0,1);hkEntry.previous_close=4012;
    f.cloud.render();
    ok(text(f.byId('market-select-HSI')).includes('+0.82%'));
    const clock=()=>text(f.nodes(f.page,n=>n.className==='clock')[0]);
    ok(clock().includes(day+' 16:08:00 香港时间'));
    f.select('overview-trend',n=>text(n)==='日线');
    ok(text(f.byId('overview-trend')).includes(day+' 日线待更新'));
    f.select('overview-trend',n=>text(n)==='分时走势');
    hk.history=history;f.cloud.render();
    ok(clock().includes('收盘 '+day+' 香港时间'));
    const chart=()=>f.byId('overview-trend');
    ok(text(chart()).includes('最近交易日分时 '+day+' 香港时间'));
    ok(text(chart()).includes('分时高点 4,045.00'));
    ok(text(chart()).includes('分时低点 3,990.00'));
    ok(text(chart()).includes('分时振幅 1.37%'));
    ok(text(chart()).includes('涨跌点数 +33.00'));
    ok(!text(f.byId('overview-indices')).includes('沪深两市成交量'));
    eq(f.nodes(chart(),n=>n.attrs.class==='lunch-break').length,0);
    ok(text(chart()).includes('12:00 / 13:00'));
    hkEntry.official_quote={provider:'hsi_report',timestamp_quality:'source_reported',quote_date:day,
      quote_timestamp:day+'T16:08:26+08:00',price:4046,previous_close:4012,amount:15556000000,high:4050,low:3990};
    f.cloud.render();
    ok(text(chart()).includes('16:08:26 恒生指数公司'));
    ok(text(chart()).includes('成分成交额'));
    ok(text(chart()).includes('4,046.00'));
    hkEntry.official_quote.previous_close=4000;
    f.cloud.render();
    ok(!text(chart()).includes('16:08:26 恒生指数公司'));
    delete hkEntry.official_quote;
    f.select('overview-indices',n=>n.attrs.id==='index-region-foreign');
    ok(text(chart()).includes('最近交易日分时 '+day+' 纽约时间'));
    ok(text(chart()).includes('16:00'));ok(text(chart()).includes('4,022.00'));
    eq(f.nodes(chart(),n=>n.attrs.class==='lunch-break').length,0);
    f.select('overview-trend',n=>text(n)==='日线');
    ok(text(chart()).includes('4,044.00'));ok(!text(chart()).includes('4,022.00'));
    // A full closing-minute print can bridge a lagging day-level feed.
    f.cloud.state.cloudDaily.global_indices.SPX.history=history.slice(0,1);
    f.cloud.state.cloudDaily.global_intraday.SPX.previous_close=4012;
    f.cloud.render();
    ok(text(chart()).includes('分时收盘参考'));
    ok(text(chart()).includes('4,022.00'));
    ok(text(f.byId('market-select-SPX')).includes('4,022.00'));
    // A late official daily bar replaces the minute reference.
    f.cloud.state.cloudDaily.global_indices.SPX.history=history;
    f.cloud.render();
    ok(!text(chart()).includes('分时收盘参考'));
    ok(text(f.byId('market-select-SPX')).includes('4,044.00'));
  });

  check('foreign market waits for its local trading date rather than Beijing midnight',()=>{
    const day='2026-12-09',prior='2026-12-08',oldClose=4044;
    const f=overviewFixture(()=>Date.parse('2026-12-10T01:00:00+08:00')),state=f.cloud.state;
    const intraday=(date,price)=>({date,provider:'sina',
      windows:[[date+'T09:30:00-05:00',date+'T16:00:00-05:00']],previous_close:oldClose,
      points:[[date+'T09:30:00-05:00',price],[date+'T10:00:00-05:00',price+2]]});
    state.cloudDaily={bars:{},stocks:{},global_indices:{
      SPX:{id:'SPX',name:'标普500指数',market:'US',history:[
       {date:'2026-12-07',close:4012,complete:true},{date:prior,close:oldClose,complete:true},
      ]}},global_intraday:{SPX:intraday(prior,oldClose-2)}};
    f.cloud.render();
    f.select('overview-indices',n=>n.attrs.id==='index-region-foreign');
    const chart=()=>text(f.byId('overview-trend')),card=()=>text(f.byId('market-select-SPX'));
    ok(chart().includes('当日分时 '+day+' 纽约时间'));
    ok(chart().includes('行情更新中'));ok(!chart().includes('4,044.00'));ok(!card().includes('4,044.00'));
    f.select('overview-trend',n=>text(n)==='日线');
    ok(chart().includes(prior+' 收盘'));ok(chart().includes('4,044.00'));
    state.cloudDaily.global_intraday.SPX=intraday(day,4070);
    f.select('overview-trend',n=>text(n)==='分时走势');
    ok(chart().includes('4,072.00'));ok(card().includes('4,072.00'));ok(!chart().includes('行情更新中'));
  });

  check('changing industry taxonomy keeps the index and isolates the two charts’ periods',()=>{
    const f=overviewFixture();
    f.cloud.state.liveQuotes=f.feed;f.cloud.render();
    f.select('overview-indices',f.named(f.market[1].name));
    f.select('overview-trend',n=>text(n)==='日线');
    f.select('overview-trend',n=>text(n)==='3M');
    f.byId('overview-taxonomy-sw').events.click();
    ok(f.chartTitle('overview-sector-trend').includes(f.sw.name));
    ok(!text(f.byId('overview-industries')).includes(f.sectors[0].name));
    f.select('overview-sector-trend',n=>text(n)==='市值');
    f.select('overview-sector-trend',n=>text(n)==='1Y');
    eq(f.buttons('overview-trend',n=>n.className==='active'&&text(n)==='3M').length,1);
    eq(f.buttons('overview-trend',n=>n.className==='active'&&text(n)==='日线').length,1);
    ok(f.chartTitle('overview-trend').includes(f.market[1].name));
    f.byId('overview-taxonomy-sse').events.click();
    ok(f.chartTitle('overview-sector-trend').includes(f.sectors[0].name));
    ok(!text(f.byId('overview-industries')).includes(f.sw.name));
  });
  check('directory searches aliases and exact codes, isolates sources, and dates the official heat ranking',()=>{
    const f=overviewFixture();
    const day=f.feed.trade_date,older='2020-05-06';
    const exchange={code:'980017.SZ',name:'国证芯片',fullname:'国证半导体芯片指数',kind:'theme',
      intro:'跟踪半导体与集成电路相关公司表现',keywords:['集成电路']};
    const ths={code:'881121.TI',name:'半导体',kind:'I',intro:'关注半导体行业上市公司表现'};
    const concept={code:'885999.TI',name:'人工智能',kind:'N',intro:'关注人工智能相关概念公司表现'};
    const unusual={code:'700051R.TI',name:'金仓全收益',kind:'TH',intro:'跟踪对应全收益指数的表现'};
    const extras=Array.from({length:10},(_,i)=>({code:String(886000+i)+'.TI',name:'概念'+i,kind:'N',intro:'关注该概念相关公司的市场表现'}));
    const hot=[concept,...extras].map((item,i)=>({code:item.code,name:item.name,rank:i+1,hot:15894-i,change_pct:2.28}));
    const state=f.cloud.state;
    state.liveQuotes=f.feed;
    state.sectorCatalog={items:[exchange]};
    state.thsCatalog={items:[ths,concept,unusual,...extras],sw_items:[{code:f.sw.id,kind:'L1',intro:'关注商业银行及相关金融服务'}]};
    state.sectorReference={quotes:{[concept.code]:{price:404.42,change_pct:-0.5,quote_date:older}}};
    state.sectorHot={trade_date:older,rank_time:'10:30:05',items:[...hot].reverse()};
    f.cloud.render();
    const board=()=>f.byId('overview-industries');
    const tiles=()=>f.buttons('overview-industries',n=>(n.className||'').split(' ').includes('sw-tile'));
    const query=value=>{const input=f.byId('directory-search');input.value=value;input.events.input({target:input});};
    f.byId('directory-filter-hot').events.click();
    eq(tiles().length,10);ok(text(board()).includes('历史榜 '+older+' 10:30:05'));
    ok(text(tiles()[0]).includes(concept.name));ok(text(tiles()[0]).includes(older+' 收盘'));
    ok(text(tiles()[0]).includes('404.42'));ok(!text(tiles()[0]).includes('0.00 点'));
    state.sectorHot={trade_date:day,rank_time:'09:46:01',items:hot};
    f.cloud.render();
    ok(text(board()).includes('今日 '+day+' 09:46:01'));ok(!text(board()).includes('交易所成交活跃榜'));
    f.select('overview-industries',n=>n.attrs.id==='overview-industry-'+concept.code);
    const snapshot=text(f.byId('overview-sector-trend'));
    ok(snapshot.includes('行情快照'));ok(snapshot.includes('+2.28%'));ok(snapshot.includes(older+' 收盘'));ok(snapshot.includes('404.42'));
    const links=f.nodes(board(),n=>n.tag==='a'&&n.attrs.href==='./sector/?code='+concept.code);
    eq(links.length,2);
    const sampled={change_pct:1.07,quote_at:day+'T00:00:00+08:00',quoted_count:49,total_count:52};
    state.boardLiveSummary={trade_date:day,items:{[concept.code]:sampled}};
    f.cloud.render();
    ok(text(tiles()[0]).includes('+1.07%')&&text(tiles()[0]).includes('覆盖 49/52 只'));
    ok(text(f.byId('overview-sector-trend')).includes('成分股等权涨跌'));
    state.sectorReference.quotes[concept.code].quote_date=day;f.cloud.render();
    ok(text(tiles()[0]).includes('-0.50%')&&text(tiles()[0]).includes('404.42')&&text(tiles()[0]).includes(day+' 收盘'));
    ok(!text(tiles()[0]).includes('覆盖 49/52 只'));
    state.sectorReference.quotes[concept.code].quote_date=older;
    state.boardLiveSummary={trade_date:older,items:{[concept.code]:sampled}};f.cloud.render();
    ok(text(tiles()[0]).includes('+2.28%')&&!text(tiles()[0]).includes('+1.07%'));
    const composing=f.byId('directory-search');
    composing.events.compositionstart({target:composing});
    composing.value='bandaoti';composing.events.input({target:composing,isComposing:true});eq(tiles().length,10);
    composing.value='半导体';composing.events.compositionend({target:composing});
    eq(tiles().length,1);ok(tiles().some(f.named('同花顺行业')));
    ok(text(board()).includes(ths.intro));ok(!text(board()).includes(exchange.intro));
    ok(f.chartTitle('overview-sector-trend').includes(ths.name));
    ok(text(f.byId('directory-other')).includes('交易所指数 还有 1 项'));
    f.byId('directory-other').events.click();
    eq(tiles().length,1);ok(tiles().some(f.named('交易所主题指数')));ok(text(board()).includes(exchange.intro));
    ok(f.chartTitle('overview-sector-trend').includes(exchange.name));
    query('集成电路');eq(tiles().length,1);ok(text(tiles()[0]).includes(exchange.code));
    query('７０００５１ｒ.ti');eq(tiles().length,0);f.byId('directory-other').events.click();eq(tiles().length,1);ok(text(tiles()[0]).includes(unusual.name));
    query('人工智能');f.select('overview-industries',n=>text(n)==='行业');eq(tiles().length,0);
    f.select('overview-industries',n=>text(n)==='概念');eq(tiles().length,1);
    f.byId('overview-taxonomy-sw').events.click();
    ok(text(board()).includes('关注商业银行及相关金融服务'));
    ok(f.nodes(board(),n=>n.tag==='a'&&n.attrs.href==='./sector/?code='+f.sw.id).length>0);
    f.byId('overview-taxonomy-ths').events.click();
    eq(tiles().length,1);ok(f.chartTitle('overview-sector-trend').includes(concept.name));
  });
  return {passed, failures};
}

// Exercise actual poll and refresh entry points against delayed/failed local fixtures.
async function runRefreshChecks(source) {
  const assert = require('node:assert/strict');
  const visibilityListeners=[];
  const requests = [], intervals = [], replies = new Map(), doc = {
    hidden: false, visibilityState:'visible',
    addEventListener(event,fn){if(event==='visibilitychange')visibilityListeners.push(fn);},
    querySelector: () => ({content:'sxdata'}),
    querySelectorAll: () => [],
    getElementById: () => null,
  };
  const events=new Map();
  const viewport={addEventListener(type,fn){events.set(type,fn);}};
  let clock;
  let renders=0, simulateLayout=null;
  const json = (body, status = 200, headers = {}) => ({
    status, ok:status >= 200 && status < 300, headers:new Headers(headers), json:async () => body,
  });
  function fetcher(url, options) {
    const file = url.split('/').pop().split('?')[0];
    requests.push({file,options});
    return Promise.resolve(replies.get(file) || json(null, 503));
  }
  const program = source.replace(/^refresh\(\);$/m, '') + `
    render=()=>onRender();
    return {refresh,refreshFeed,pollFeed,scheduledFeed,publicationDelay,quietQuoteSession,quietSpan,orderCheckDelay,isMorningClose,feeds,publications,state,indexView,economicView,normalizeDashboard,baseData,responseError,renderPublicationChange,cancelHiddenOverviewReads,newsPageView,digestFollowup,chinaDay};
  `;
  const followups=[];
  const api = new Function('document','location','history','localStorage','window','setInterval','fetch','onRender','setTimeout','performance',program)(
    doc,{hash:'#news',origin:'https://example.org',pathname:'/',search:''},{},{getItem:k=>k==='guanlan.preferences'?'{"autoRefresh":false}':null},
    viewport,(fn,ms)=>intervals.push({fn,ms}),fetcher,()=>{renders++;simulateLayout?.();},
    (fn,ms)=>clock?clock.pending.push({fn,at:clock.now+ms}):
      [12000,25000,30000,60000].includes(ms)?followups.push({fn,ms}):setTimeout(fn,ms),
    {now:()=>clock?.now??performance.now()});
  const fs=require('node:fs');
  for(const file of ['sector-catalog','ths-sector-catalog']){
    const feed=api.feeds.find(f=>f.file===file);
    assert.ok(feed.valid(JSON.parse(fs.readFileSync('web/data/'+file+'.json','utf8'))),file+' must accept its published catalog');
  }
  // A restored scroll opens the wide packet. Changes arriving after a
  // fast return to the top must not leave a permanently empty sector chart.
  {
    const calls=[],seen=[],painted=[];
    let deliver,observing;
    const browser={addEventListener(){}};
    const testDoc={...doc,addEventListener(){}};
    const local=source.replace(/^refresh\(\);$/m,'')+`
     renderPublicationChange=k=>painted.push(k);
     restoreOverviewCache=()=>calls.push('cache');
     pollFeed=f=>calls.push(f.key);
     syncClocks=()=>{};
     saveOverviewSnapshot=()=>{};
     return {observeIndustryPanel,visiblePublication,updatePublication,state,feeds,mainlandIndexOrder,publications,data,indexView};
    `;
    const view=new Function('document','location','history','localStorage','window','setInterval','fetch','setTimeout','performance','calls','painted',local)(
     testDoc,{hash:'#overview',origin:'https://example.org',pathname:'/',search:''},{},{getItem:()=>null},
     browser,()=>1,path=>{assert.ok(path.endsWith('analytics.json'));return Promise.resolve(json({}));},
     ()=>1,performance,calls,painted);
    const wide=view.feeds.find(f=>f.key==='relayIntraday');
    const light=view.feeds.find(f=>f.key==='overviewIndexIntraday');
    const archive=view.feeds.find(f=>f.key==='cloudDaily');
    const closes=view.feeds.find(f=>f.key==='indexDaily');
    assert.equal(view.visiblePublication(archive),true,'full history remains available without observation');
    assert.equal(view.visiblePublication(wide),true,'browsers without IntersectionObserver');
    browser.navigator={};browser.scrollY=3200;
    browser.IntersectionObserver=class{
      constructor(fn){deliver=fn;}
      observe(element){seen.push(element);observing=element;}
      unobserve(element){assert.equal(observing,element);}
    };
    assert.equal(view.visiblePublication(wide),false);
    assert.equal(view.visiblePublication(light),true);
    assert.equal(view.visiblePublication(archive),false,'intraday landing does not need sector bars');
    assert.equal(view.visiblePublication(closes),true);
    view.state.metric='cap';
    assert.equal(view.visiblePublication(archive),true);
    view.state.metric='index';
    assert.equal(view.visiblePublication(archive),true);
    view.state.metric='intraday';
    view.indexView.modes.HSI='daily';
    assert.equal(view.visiblePublication(archive),true);
    delete view.indexView.modes.HSI;
    await view.updatePublication(closes,()=>Promise.reject(Error('unavailable')));
    assert.equal(view.visiblePublication(archive),true);
    assert.equal(calls.pop(),archive.key,'a last response failure cannot strand an intraday page');
    view.publications.delete('indexDaily');
    await view.updatePublication(closes,()=>Promise.reject(Object.assign(Error('later'),{retryAt:Date.now()+60000})));
    assert.ok(!calls.includes(archive.key),'no immediate fallback on a retry instruction');
    view.publications.delete('indexDaily');
    browser.navigator.connection={saveData:true};
    assert.equal(view.visiblePublication(archive),true,'one request for a constrained connection');
    assert.equal(view.visiblePublication(closes),false);
    browser.navigator.connection=null;
    assert.equal(view.visiblePublication(archive),false);
    view.state.overviewData={market:[{id:'sh000001',history:[]}],
      sectors:[{id:'801010.SI',taxonomy:'SW2021',level:'L1',get stocks(){throw Error('unneeded sector access');}}]};
    const fast=view.data(true);
    assert.equal(fast.sectors.length,0);
    assert.equal(fast.market[0].id,'sh000001');
    assert.throws(()=>view.data(),/unneeded sector access/);
    view.state.overviewData=null;
    const series=Object.fromEntries(view.mainlandIndexOrder.map(k=>[k,[[1,2]]]));
    view.state.overviewIndexIntraday={trade_date:'2026-12-29',series};
    assert.equal(view.visiblePublication(wide),false);
    const first=view.mainlandIndexOrder[0];
    series[first]=[];
    assert.equal(view.visiblePublication(wide),true,'one missing index needs the full tape');
    series[first]=[[1,2]];
    view.publications.set(light.key,{failures:1});
    assert.equal(view.visiblePublication(wide),true);
    view.publications.delete(light.key);
    view.state.liveQuotes={trade_date:'2027-01-01',collector:{session:'closed'}};
    view.state.overviewIndexIntraday.trade_date='2026-12-31';
    assert.equal(view.visiblePublication(wide),false,'validated prior session is correct on a holiday');
    view.state.overviewIndexIntraday.trade_date='2026-12-30';
    assert.equal(view.visiblePublication(wide),true,'stale close on a holiday must recover');
    view.state.liveQuotes=null;
    const a={isConnected:true},b={isConnected:true};
    testDoc.querySelector=()=>a;
    view.observeIndustryPanel();
    view.observeIndustryPanel();
    assert.equal(seen.length,1);
    deliver([{target:a,isIntersecting:true}]);
    assert.ok(calls.includes(archive.key),'sector proximity starts the daily archive');
    const catalog=view.feeds.find(f=>f.key==='thsCatalog');
    const boardDay='2026-12-31',rev='1'.repeat(64);
    const sectorRows=Array.from({length:31},(_,i)=>({id:(801001+i)+'.SI',taxonomy:'SW2021',level:'L1',
      daily_quote:{provider:'stock_api',quote_date:boardDay,price:3,change_pct:-1},
      history:[{date:boardDay,close:3}],intro:'行业介绍'}));
    view.state.taxonomy='sw';
    view.state.indexDaily={trade_date:boardDay,daily_revision:rev};
    const w={sw_date:boardDay,sw_revision:rev,sectors:sectorRows};
    view.state.overviewData=w;
    assert.equal(view.visiblePublication(archive),false);
    assert.equal(view.visiblePublication(catalog),false);
    assert.equal(view.visiblePublication(wide),true);
    for(const broken of [{sw_revision:'2'.repeat(64)},{sw_date:'2026-12-30'},{sectors:sectorRows.slice(1)},
       {sectors:sectorRows.map((r,i)=>i?r:{...r,intro:''})},{sectors:sectorRows.map((r,i)=>i?r:sectorRows[1])}]){
      view.state.overviewData={...w,...broken};
      assert.equal(view.visiblePublication(archive),true);
      assert.equal(view.visiblePublication(catalog),true);
    }
    view.state.overviewData=w;
    view.state.overviewIndustryView.metric='index';
    assert.equal(view.visiblePublication(archive),true);
    view.state.overviewIndustryView.metric='intraday';
    view.state.taxonomy='sse';
    assert.equal(view.visiblePublication(catalog),true);
    view.state.taxonomy='sw';
    view.state.overviewData=null;
    view.state.indexDaily=null;
    assert.ok(calls.includes(wide.key));
    assert.equal(view.visiblePublication(wide),true);
    testDoc.querySelector=()=>b;
    view.observeIndustryPanel();
    deliver([{target:a,isIntersecting:false}]);
    assert.equal(view.visiblePublication(wide),true);
    let releaseTape;
    const done=view.updatePublication(wide,()=>new Promise(resolve=>{releaseTape=resolve}));
    deliver([{target:b,isIntersecting:false}]);
    assert.equal(view.visiblePublication(wide),false);
    releaseTape({trade_date:'2026-12-29',series});
    await done;
    assert.deepEqual(painted,[wide.key]);
    assert.equal(view.state.relayIntraday.series,series);
    deliver([{target:b,isIntersecting:true}]);
    assert.equal(calls.filter(k=>k===wide.key).length,1,'reuse recent data');
    assert.equal(calls.filter(k=>k==='cache').length,1);
    view.state.page='sectors';
    view.observeIndustryPanel();
    assert.equal(view.visiblePublication(wide),true);
  }
  // Readers arrive in either order. Late comparison and valuation modules
  // must not replace a live rail, chart or an open reader in another section.
  {
    const shell={...doc,addEventListener(){},documentElement:{classList:{contains:()=>false}}};
    const win={addEventListener(){}};
    const code=source.replace(/^refresh\(\);$/m,'')+`
      overviewIndexSessions=overviewSessionKey();
      data=light=>{view.light=light;return {};};
      overview=()=>view;
      return keys=>window.GuanlanPanels.refresh(new Set(keys));
    `;
    let toggle,glance;
    const mounted=[],used=[],controls={prepend:n=>{assert.ok(!toggle);toggle=n;}};
    const volume={isEqualNode:n=>true};
    const root={children:mounted,querySelector:sel=>({'#benchmark-toggle':toggle,'.index-compare-actions':controls,
      '#market-glance':glance,'.overview-index-heading .overview-turnover':volume})[sel],
      insertBefore(el,before){mounted.splice(before?mounted.indexOf(before):mounted.length,0,el);}};
    const order=['reading','compass','bonds','fundamentals','etf','calendar'];
    const view={selected:{id:'sh000001'},glance:()=>glance||{},order,shown:key=>key!=='bonds',
      blocks:Object.fromEntries(order.map(key=>[key,()=>{used.push(key);return mounted.find(el=>el.dataset.overviewSection===key)||{dataset:{}};}])),
      volumeButton:volume,comparison:{active:false,toggle:()=>({id:'toggle'})}};
    const update=new Function('document','location','history','localStorage','window','setInterval','fetch','setTimeout','performance','view',code)(
     shell,{hash:'#overview',origin:'https://example.org',pathname:'/',search:''},{},{getItem:()=>null},
     win,()=>1,()=>Promise.resolve(json({})),()=>1,performance,view);
    shell.querySelector=sel=>sel==='#main .market-overview'?root:null;
    shell.getElementById=id=>({'overview-trend':{dataset:{asset:'sh000001'}},
      'overview-index-panel':{append:n=>{glance=n;}},'index-rail':{querySelector:()=>null}})[id];
    assert.equal(update(['metrics']),true);
    assert.equal(view.light,true);
    assert.equal(update(['panels']),true);
    assert.equal(view.light,false);
    assert.equal(toggle,undefined);
    assert.ok(glance);
    assert.equal(update(['insights']),true);
    assert.equal(toggle?.id,'toggle');
    assert.equal(update(['metrics','insights']),true,'a late tool must not duplicate compare');
    assert.deepEqual(mounted.map(n=>n.dataset.overviewSection),['compass','fundamentals','etf']);
    assert.ok(!used.some(key=>['reading','calendar','bonds'].includes(key)));
    assert.equal(update(['unregistered']),false);
    view.comparison.active=true;
    assert.equal(update(['insights']),false);
  }
  const yesterday = '2026-11-18', today = '2026-11-19';
  const old = {id:'last-night',title:'夜间更新',published_at:yesterday+'T23:58:00+08:00'};
  const previous_digest = {date:yesterday,summary:'上一期',generated_at:yesterday+'T23:59:00+08:00'};
  const news = {schema_version:1,source:'tencent_news',trade_date:today,articles:[],recent_articles:[old],
    news_digest:{date:today,status:'pending',current_article_count:0},previous_digest};
  const spec = api.feeds.find(feed=>feed.key==='cloudNews');
  let release;
  replies.set('workspace-view.json',new Promise(resolve=>{release=resolve;}));
  replies.set('cloud-news.json',json(news,200,{ETag:'one'}));
  const pollStart = api.refresh();
  const simultaneous = api.refresh();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(api.state.loading,true);
  assert.equal(api.state.cloudNews.articles.length,0);
  assert.ok(renders>1);
  assert.equal(requests.filter(r=>r.file==='workspace-view.json').length,1);
  assert.equal(requests.filter(r=>r.file==='live-quotes.json').length,0,'plain news should not subscribe to quote ticks');
  assert.ok(requests.filter(r=>r.file==='workspace-view.json'||r.file==='cloud-news.json').every(r=>r.options.signal instanceof AbortSignal));
  release(json({...api.baseData(),generated_at:yesterday+'T12:00:00+08:00',market:[{id:'index'}],
    news:[{id:old.id,title:'旧版标题',published_at:old.published_at}]}));
  await Promise.all([pollStart,simultaneous]);
  assert.ok(api.state.overviewData?.market.length);
  const page = api.normalizeDashboard(api.state.overviewData);
  assert.equal(page.news.filter(article=>article.id===old.id).length,1);
  assert.equal(page.news.find(article=>article.id===old.id).analysis_queue,'tencent_news');
  assert.equal(page.news_digest.date,today);
  assert.equal(page.news_digest.current_article_count,0);
  assert.equal(page.previous_news_digest.date,yesterday);
  const countBefore = requests.length;
  for(const timer of intervals)timer.fn();
  for(const listener of visibilityListeners)listener();
  assert.ok(!requests.some(r=>r.file==='watch'),'a visible guest tab must not poll private collection data');
  assert.equal(requests.length,countBefore);

  // A same-day server-confirmed break reduces only quote polling and automatically
  // releases the throttle on the first scheduled poll after the local session opens.
  const quoteSpec=api.feeds.find(feed=>feed.key==='liveQuotes');
  assert.equal(quoteSpec.interval,15000);
  assert.equal(quoteSpec.offset,4050);
  const snapshotSpec=api.feeds.find(feed=>feed.key==='overviewIndexIntraday');
  assert.equal(snapshotSpec.interval,30000);
  assert.equal(snapshotSpec.offset,quoteSpec.offset);
  const atBoundary=Date.parse(today+'T14:00:04.200+08:00');
  assert.equal(api.publicationDelay(quoteSpec,150,atBoundary,false),15000);
  assert.equal(api.publicationDelay(quoteSpec,150,atBoundary+14000,false),1000);
  assert.equal(api.publicationDelay(snapshotSpec,150,atBoundary+14000,false),16000);
  api.newsPageView.section='news-sectors';
  const stamp=time=>Date.parse(today+'T'+time+'+08:00');
  const quiet={source:'sxdata_relay',schema_version:1,trade_date:today,market:[],sectors:[],
      generated_at:today+'T11:30:00+08:00',collector:{session:'midday_break'}};
  replies.set('live-quotes.json',json(quiet,200,{ETag:'lunch'}));
  await api.pollFeed(quoteSpec);
  const liveTask=api.publications.get(quoteSpec.key);
  assert.ok(liveTask,'sector sentiment needs the live market feed');
  assert.equal(requests.filter(r=>r.file==='live-quotes.json').length,1);
  liveTask.lastStartedAt=stamp('12:58:00');
  const beforeLunchPoll=requests.length;
  await api.pollFeed(quoteSpec,stamp('12:59:54'));
  assert.equal(requests.length,beforeLunchPoll);
  await api.pollFeed(quoteSpec,stamp('13:00:00'));
  assert.equal(requests.length,beforeLunchPoll+1);
  await api.refreshFeed(quoteSpec);
  assert.equal(requests.length,beforeLunchPoll+2);
  api.newsPageView.section='news';
  const quoteAt=(phase,trade_date=today)=>({...quiet,trade_date,collector:{session:phase}});
  const morning={session:'midday_break',market:['11:29:27','11:30:00'].map(t=>({quote_timestamp:today+'T'+t+'+08:00',quote_date:today}))};
  for(const [at,expected] of [['11:29:59',false],['11:30:00',true],['12:59:59',true],['13:00:00',false],['15:10:00',false]]){
    assert.equal(api.isMorningClose(morning,today,stamp(at)),expected,at);
  }
  assert.equal(api.isMorningClose({...morning,session:'morning'},today,stamp('12:01:00')),false);
  for(const at of ['11:28:59','11:31:00','12:03:00','not a time']){
    const wrong={quote_date:today,quote_timestamp:today+'T'+at+'+08:00'};
    assert.equal(api.isMorningClose({...morning,market:[...morning.market,wrong]},today,stamp('12:01:00')),false);
  }
  assert.equal(api.isMorningClose(morning,yesterday,stamp('12:01:00')),false);
  assert.equal(api.quietQuoteSession(quoteAt('midday_break'),stamp('11:29:00')),false);
  assert.equal(api.quietQuoteSession(quoteAt('closed',yesterday),stamp('09:30:00')),false);
  const oldClose=quoteAt('post_close','2026-12-31');
  const holidayQuiet=t=>api.quietQuoteSession(oldClose,Date.parse(t+':00+08:00'));
  assert.ok(holidayQuiet('2027-01-01T13:30')&&holidayQuiet('2027-01-02T10:00'));
  assert.ok(holidayQuiet('2027-01-04T08:54'));
  assert.equal(holidayQuiet('2027-01-04T08:55'),false);
  assert.equal(holidayQuiet('2027-01-04T09:30'),false);
  assert.equal(holidayQuiet('2026-12-30T08:15'),false);
  assert.equal(holidayQuiet('2028-01-03T10:00'),false);
  assert.equal(api.quietQuoteSession(quoteAt('pre_open'),stamp('09:30:00')),false);
  assert.equal(api.quietQuoteSession(quoteAt('midday_break'),stamp('11:30:42')),false);
  assert.equal(api.quietQuoteSession(quoteAt('midday_break'),stamp('11:32:00')),true);
  assert.equal(api.quietQuoteSession(quoteAt('post_close'),stamp('15:00:00')),false);
  assert.equal(api.quietQuoteSession(quoteAt('post_close'),stamp('15:01:19')),false);
  assert.equal(api.quietQuoteSession(quoteAt('post_close'),stamp('15:02:00')),true);
  assert.equal(api.quietQuoteSession(quoteAt('closed'),stamp('14:00:00')),true);

  // Stop repeatedly waking a holiday overview just to reject a read.
  // Preserve normal slots on a trading day, at lunch and before reopening.
  {
    const session=api.state.liveQuotes,page=api.state.page,before=liveTask.lastStartedAt;
    const at=s=>Date.parse(s+'+08:00');
    api.state.page='overview';
    api.state.liveQuotes=oldClose;
    const holiday=at('2027-01-01T11:15:04.200');
    liveTask.lastStartedAt=holiday-15000;
    assert.equal(api.publicationDelay(quoteSpec,150,holiday,true),285000);
    const late=at('2027-01-04T08:54:49.200');
    liveTask.lastStartedAt=late-15000;
    assert.equal(api.publicationDelay(quoteSpec,150,late,true),15000);
    const idle=api.orderCheckDelay;
    const opened=stamp('09:30:00');
    const resume=stamp('13:00:00');
    assert.equal(idle(opened+220000,opened-1000),1025);
    assert.equal(idle(opened+220000,opened),15000);
    assert.equal(idle(resume+220000,resume-5000),5025);
    assert.equal(idle(resume+220000,resume+100),15000);
    assert.equal(idle(undefined,resume),15000);
    assert.equal(idle(holiday+120000,holiday),120025);
    assert.equal(idle(holiday+600000,holiday),240000);
    api.state.liveQuotes=quoteAt('midday_break');
    assert.equal(api.quietSpan(stamp('12:40:00'),61000),false);
    api.state.liveQuotes=quoteAt('post_close');
    assert.equal(api.quietSpan(stamp('15:06:00'),61000),false);
    assert.equal(api.quietSpan(stamp('18:10:00'),61000),true);
    const md=api.feeds.find(f=>f.key==='marketReading');
    const old=api.state.marketReading,task=api.publications.get(md.key);
    const reads=requests.length;
    api.state.marketReading={trade_date:today,status:'closed'};
    api.publications.set(md.key,{spec:md,lastStartedAt:stamp('18:10:00'),pending:false,failures:0,retryAt:0});
    await api.pollFeed(md,stamp('18:14:30'));
    assert.equal(requests.length,reads);
    await api.pollFeed(md,stamp('18:15:00'));
    assert.equal(requests.length,reads+1);
    if(task)api.publications.set(md.key,task);else api.publications.delete(md.key);
    api.state.marketReading=old;
    api.state.liveQuotes=session;
    liveTask.lastStartedAt=before;
    api.state.page=page;
    await new Promise(r=>setTimeout(r,95));
  }

  // A user arriving at :19 used to wait until the next :19, even when
  // the server published at :35. Only one network read per scheduled window.
  const daily=api.feeds.find(f=>f.key==='cloudDaily');
  const previousTask=api.publications.get(daily.key),previousPage=api.state.page;
  api.state.page="overview";
  const board={...api.feeds.find(f=>f.key==='boardLiveSummary'),directory:null};
  const boardTask=api.publications.get(board.key),priorBoard=api.state.boardLiveSummary;
  const beforeBoard=requests.length;
  api.state.boardLiveSummary={trade_date:today};
  const duringBreak={spec:board,lastStartedAt:stamp('12:58:00'),pending:false,failures:0,retryAt:0};
  api.publications.set(board.key,duringBreak);
  await api.pollFeed(board,stamp('12:58:30'));
  assert.equal(requests.length,beforeBoard);
  await api.pollFeed(board,stamp('12:59:00'));
  assert.equal(requests.length,beforeBoard+1);
  Object.assign(duringBreak,{lastStartedAt:stamp('12:59:54'),retryAt:0,failures:0});
  await api.pollFeed(board,stamp('13:00:00'));
  assert.equal(requests.length,beforeBoard+2);
  if(boardTask)api.publications.set(board.key,boardTask);else api.publications.delete(board.key);
  api.state.boardLiveSummary=priorBoard;
  const retryLater={spec:daily,lastStartedAt:stamp('13:00:19'),pending:false,failures:0,retryAt:0};
  api.publications.set(daily.key,retryLater);
  const expected=[];
  const initialCount=requests.length;
  for(let second=19;second<=154;second+=5){
    const time=stamp('13:00:00')+second*1000;
    retryLater.retryAt=0;
    const calls=requests.length;
    await api.scheduledFeed(daily,time);
    if(requests.length!==calls){retryLater.lastStartedAt=time;expected.push(second);}
  }
  assert.deepEqual(expected,[44,104]);
  retryLater.lastStartedAt=stamp('13:00:39');
  assert.equal(api.publicationDelay(daily,1000,stamp('13:00:41'),true),3000);
  retryLater.lastStartedAt=stamp('13:00:44');
  assert.equal(api.publicationDelay(daily,1000,stamp('13:00:44'),true),57000);
  assert.equal(requests.length-initialCount,2);
  if(previousTask)api.publications.set(daily.key,previousTask);else api.publications.delete(daily.key);
  api.state.page=previousPage;
  const before = api.state.cloudNews;
  replies.set('cloud-news.json',json(null,429,{'Retry-After':'600'}));
  const attemptTime = Date.now();
  await api.refreshFeed(spec);
  assert.equal(api.state.cloudNews,before);
  const task = api.publications.get(spec.key);
  assert.ok(task.retryAt>=attemptTime+600000);
  const countLimited = requests.length;
  await api.refreshFeed(spec);
  assert.equal(requests.length,countLimited);
  assert.equal(api.responseError(json(null,503,{'Retry-After':'Tue, 01 Jan 2030 00:00:00 GMT'})).retryAt,
    Date.parse('Tue, 01 Jan 2030 00:00:00 GMT'));
  task.retryAt=0;
  const malformed = {...news,articles:[{id:'bad',llm_analysis:{sector_impacts:[null]}}]};
  replies.set('cloud-news.json',json(malformed,200,{ETag:'invalid'}));
  await api.refreshFeed(spec);
  assert.equal(api.state.cloudNews,before);
  assert.equal(task.failures,2);
  task.retryAt=0;
  const current={...old,id:'today',published_at:today+'T00:15:00+08:00'};
  const recovered={...news,articles:[current],news_digest:{date:today,summary:'新一期',current_article_count:1}};
  replies.set('cloud-news.json',json(recovered,200,{ETag:'two'}));
  await api.refreshFeed(spec);
  assert.equal(task.failures,0);
  const updated=api.normalizeDashboard(api.state.overviewData);
  assert.equal(updated.news[0].id,current.id);
  assert.equal(updated.previous_news_digest,undefined);
  assert.ok(updated.news.some(article=>article.id===old.id));
  replies.set('cloud-news.json',json({...news,trade_date:yesterday},200,{ETag:'stale'}));
  await api.refreshFeed(spec);
  assert.equal(api.state.cloudNews.version,'two');
  // A temporarily empty same-day digest preserves the dated successful text and its evidence.
  replies.set('cloud-news.json',json({...news,news_digest:{date:today,status:'temporarily_unavailable',current_article_count:2}},200,{ETag:'three'}));
  await api.refreshFeed(spec);
  assert.equal(api.state.cloudNews.news_digest.summary,'新一期');
  assert.equal(api.state.cloudNews.news_digest.status,'temporarily_unavailable');
  assert.equal(api.state.cloudNews.news_digest.current_article_count,2);
  api.state.cloudNews=news;
  const sameDayBase=api.normalizeDashboard({...api.state.overviewData,news_digest:{date:today,summary:'当日基线总览',article_count:3}});
  assert.equal(sameDayBase.news_digest.summary,'当日基线总览');
  assert.equal(sameDayBase.news_digest.status,'updating');
  assert.equal(sameDayBase.news_digest.current_article_count,0);
  replies.set('workspace-view.json',json(null,500));
  const goodDashboard=api.state.overviewData;
  await api.refresh();
  assert.equal(api.state.overviewData,goodDashboard);
  assert.ok(api.publications.get('overviewData').failures>0);
  // The overview and news share a compact, sanitized directory, never the
  // full historical dashboard. Keep the settings baseline isolated.
  api.publications.get('overviewData').retryAt=0;
  api.state.page='overview';
  assert.ok(!api.publications.has('cloudDaily'),'news does not request daily series');
  const full=api.state.data;
  const overview={schema_version:1,generated_at:today+'T17:00:00+08:00',market:[{id:'index'}],sectors:[]};
  replies.set('workspace-view.json',json(overview,200,{ETag:'overview-v1'}));
  let requestStart=requests.length;
  await api.refresh();
  const overviewFiles=requests.slice(requestStart).map(row=>row.file);
  assert.ok(overviewFiles.includes('workspace-view.json'));
  assert.ok(overviewFiles.includes('overview-trends.json'));
  assert.equal(requests.slice(requestStart).find(row=>row.file==='daily-market.json')?.options.priority,'low');
  assert.ok(overviewFiles.indexOf('live-quotes.json')<overviewFiles.indexOf('workspace-view.json'));
  assert.ok(overviewFiles.indexOf('overview-index-intraday.json')<overviewFiles.indexOf('workspace-view.json'));
  assert.ok(overviewFiles.includes('economic-calendar-current.json'));
  assert.ok(overviewFiles.indexOf('economic-calendar-current.json')<overviewFiles.indexOf('daily-market.json'));
  assert.ok(overviewFiles.includes('economic-calendar.json'),'missing compact publication must request the full calendar');
  assert.equal(requests.slice(requestStart).find(row=>row.file==='index-market.json')?.options.priority,'high');
  assert.equal(overviewFiles.filter(f=>f==='daily-market.json').length,1);
  // A compact minute can advance the live US curve while every domestic
  // bar and the complete history remain the exact same objects.
  {
    const at=Date.now(), stamp=ms=>new Date(at+ms).toISOString();
    const snapshot={schema_version:1,source:'sxdata_daily',trade_date:today,bars:{sh000001:{[today]:{date:today,close:3000}}},
      stocks:{'600001.SH':{price:1}},daily_revision:'1'.repeat(64),
      global_intraday:{SPX:{date:today,provider:'sina',windows:[[stamp(-1800000),stamp(10800000)]],points:[[stamp(-67000),5000]]}}};
    const compact={...snapshot,bars:{},stocks:{},global_intraday:{SPX:{...snapshot.global_intraday.SPX,points:[[stamp(-5000),5100]]}}};
    const current={Date:stamp(0),'Last-Modified':stamp(-7000),ETag:'patch-1'};
    const revised={...compact,global_indices:{SPX:{market:'US'}}};
    const paint=viewport.GuanlanPanels.minutePaint;
    assert.equal(paint(revised,snapshot),'','a US-only update should not rebuild mainland and HK cards');
    api.indexView.region='foreign';
    assert.equal(paint(revised,snapshot),'minuteUpdate');
    assert.equal(paint(revised,JSON.parse(JSON.stringify(revised))),'');
    const corrected=JSON.parse(JSON.stringify(revised));
    corrected.global_intraday.SPX.points[0][1]=5050;
    assert.equal(paint(corrected,revised),'minuteUpdate','same-stamp source corrections must repaint');
    api.indexView.region='china';
    const task=api.publications.get('cloudDaily');
    Object.assign(task,{retryAt:0,failures:0,archiveAt:at});
    api.state.cloudDaily=snapshot;
    replies.set('index-market.json',json(compact,200,current));
    const n=requests.length;
    await api.refreshFeed(daily,true);
    assert.deepEqual(requests.slice(n).map(x=>x.file),['index-market.json']);
    assert.equal(api.state.cloudDaily.bars,snapshot.bars);
    assert.equal(api.state.cloudDaily.stocks,snapshot.stocks);
    assert.equal(api.state.cloudDaily.global_intraday.SPX.points[0][1],5100);
    const fallback=async packet=>{
      const i=requests.length;
      replies.set('index-market.json',packet);
      replies.set('daily-market.json',json(snapshot));
      await api.refreshFeed(daily,true);
      assert.deepEqual(requests.slice(i).map(x=>x.file),['index-market.json','daily-market.json']);
      assert.equal(api.state.cloudDaily.global_intraday.SPX.points[0][1],5100);
    };
    await fallback(json({...compact,daily_revision:'2'.repeat(64)},200,{...current,ETag:'patch-2'}));
    await fallback(json(compact,200,{...current,'Last-Modified':stamp(-80000)}));
    await fallback(json({...compact,global_intraday:{}},200,current));
    await fallback(json(null,503));
    const i=requests.length;
    task.archiveAt=at-610000;
    await api.refreshFeed(daily,true);
    assert.deepEqual(requests.slice(i).map(x=>x.file),['daily-market.json']);
    replies.delete('daily-market.json');replies.delete('index-market.json');
    api.state.cloudDaily=null;
  }
  // Simulate a separate cold foreign-index entry after the domestic rail.
  for(const key of ['indexDaily','cloudDaily','relayIntraday','minuteRecovery','liveQuotes']){
    const task=api.publications.get(key);
    if(task){task.retryAt=0;task.lastStartedAt=0;task.failures=0;}
  }
  api.indexView.selected.china='HKTECH';
  const hongKongStart=requests.length;
  await api.refresh();
  const hongKongCalls=requests.slice(hongKongStart);
  assert.equal(hongKongCalls.find(row=>row.file==='index-market.json')?.options.priority,'high');
  assert.equal(hongKongCalls.filter(row=>row.file==='daily-market.json').length,1,'failed compact read must share the ordinary full-market fallback');
  assert.equal(hongKongCalls.find(row=>row.file==='daily-market.json')?.options.priority,'high');
  assert.ok(hongKongCalls.findIndex(row=>row.file==='daily-market.json')<hongKongCalls.findIndex(row=>row.file==='today-intraday.json'));
  for(const file of ['view.json','trends.json','cloud-news.json','cloud-research.json','company-announcements.json']){
    assert.ok(!overviewFiles.includes(file),file+' is not an overview resource');
  }
  assert.equal(api.state.overviewData.generated_at,overview.generated_at);
  assert.equal(api.state.data,full);
  const calendarSpec=api.feeds.find(feed=>feed.key==='economicCalendar');
  api.publications.get(calendarSpec.key).retryAt=0;
  const scheduleDay=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai'}).format(new Date());
  const baseCalendar={schema_version:1,source:'official_economic_calendar',events:[],analysis:{},indicators:{},
    updated_at:scheduleDay+'T08:00:00+08:00',schedule_day:scheduleDay};
  const smallCalendar={...baseCalendar,month:scheduleDay.slice(0,7)};
  replies.set('economic-calendar-current.json',json(smallCalendar,200,{ETag:'test'}));
  const startCalendar=requests.length;
  await api.refreshFeed(calendarSpec);
  assert.deepEqual(requests.slice(startCalendar).map(r=>r.file),['economic-calendar-current.json']);
  assert.equal(api.state.economicCalendar.month,smallCalendar.month);
  assert.equal(calendarSpec.valid({...smallCalendar,month:'1900-01'}),false);
  for(const [schedule_day,month,expected] of [['2026-12-31','2027-01',true],['2026-12-30','2027-01',false],
   ['2028-02-28','2028-03',false],['2028-02-29','2028-03',true],['2026-01-01','2025-12',false]]){
   assert.equal(calendarSpec.valid({...smallCalendar,schedule_day,month}),expected);
  }
  let finishCompact;
  replies.set('economic-calendar-current.json',new Promise(resolve=>{finishCompact=resolve;}));
  const stillPending=api.refreshFeed(calendarSpec);
  api.economicView.month='2025-09';
  replies.set('economic-calendar.json',json(baseCalendar,200,{ETag:'test'}));
  finishCompact(json(smallCalendar,200,{ETag:'test'}));
  await stillPending;
  assert.equal(requests.at(-1).file,'economic-calendar.json');
  assert.equal(api.state.economicCalendar.month,undefined,'distinct caches even with the same ETag');
  api.economicView.month=null;
  let finishCalendar;
  replies.set('economic-calendar.json',new Promise(resolve=>{finishCalendar=resolve;}));
  const pendingCalendar=api.refreshFeed(calendarSpec);
  const calendarRequest=requests.at(-1);
  assert.equal(calendarRequest.file,'economic-calendar.json');
  api.state.page='funds';
  api.cancelHiddenOverviewReads();
  assert.equal(calendarRequest.options.signal.aborted,true);
  const priorFailures=api.publications.get(calendarSpec.key).failures;
  finishCalendar(json(null,503));
  await pendingCalendar;
  assert.equal(api.publications.get(calendarSpec.key).failures,priorFailures);
  // A quick trip to a different document must not start the deferred
  // overview batch when WebKit cancels outstanding requests.
  api.state.page='overview';
  let finishGuide;
  replies.set('economic-calendar.json',new Promise(resolve=>{finishGuide=resolve;}));
  const duringGuide=api.refreshFeed(calendarSpec);
  const inflight=requests.at(-1);
  const resumeGuide=viewport.GuanlanPauseOverview();
  assert.equal(inflight.options.signal.aborted,true);
  finishGuide(json(null,503));
  await duringGuide;
  const stopped=requests.length;
  await api.refreshFeed(calendarSpec);
  assert.equal(requests.length,stopped);
  assert.equal(api.publications.get(calendarSpec.key).failures,priorFailures);
  resumeGuide();
  assert.equal(api.state.away,false);
  const follow=(event={},link={})=>events.get('click')({
    target:{closest:()=>({origin:'https://example.org',pathname:'/asset/',search:'?code=930050.CSI',hasAttribute:()=>false,...link})},...event});
  for(const modifiers of [{ctrlKey:true},{shiftKey:true},{defaultPrevented:true},{button:1}])follow(modifiers);
  for(const link of [{target:'_blank'},{origin:'https://example.com'},{pathname:'/',search:''},{hasAttribute:()=>true}])follow({},link);
  assert.equal(api.state.away,false);
  clock={now:0,pending:[]};
  follow();
  assert.equal(api.state.away,true);
  assert.equal(clock.pending.filter(p=>p.at===4000).length,1);
  clock=null;
  events.get('pageshow')({persisted:false});
  assert.equal(api.state.away,false);
  viewport.GuanlanPauseOverview();
  events.get('pageshow')({persisted:false});
  assert.equal(api.state.away,false);
  api.state.page='news';
  api.publications.get('overviewData').retryAt=0;
  requestStart=requests.length;
  await api.refresh();
  assert.ok(requests.slice(requestStart).some(row=>row.file==='workspace-view.json'));
  for(const file of ['view.json','overview-view.json','cloud-research.json','daily-market.json','stock-quotes.json','company-announcements.json'])
    assert.ok(!requests.slice(requestStart).some(row=>row.file===file),file+' fetched on the quick news tab');
  api.state.page='sectors';
  api.state.taxonomy='sw';
  requestStart=requests.length;
  await api.refresh();
  assert.ok(requests.slice(requestStart).some(row=>row.file==='overview-view.json'));
  assert.ok(!requests.slice(requestStart).some(row=>['view.json','cloud-research.json'].includes(row.file)));
  for(const page of ['reports','trend','analytics']){
    api.state.page=page;
    api.publications.get('overviewData').retryAt=0;
    const firstRequest=requests.length;
    await api.refresh();
    assert.ok(!requests.slice(firstRequest).some(row=>row.file==='view.json'),page+' requests an unused full snapshot');
  }


  // The directory is on screen when two data packets arrive and a new card appears above it.
  api.state.page='overview';
  let directoryY=1600;
  await new Promise(resolve=>setTimeout(resolve,35));
  Object.assign(viewport,{scrollY:1500,scrollX:0,innerHeight:800,
    requestAnimationFrame:()=>1,scrollTo:({top})=>{viewport.scrollY=top;}});
  const directory={getBoundingClientRect:()=>({top:directoryY-viewport.scrollY,bottom:directoryY-viewport.scrollY+500})};
  doc.getElementById=id=>id==='overview-industries'?directory:null;
  simulateLayout=()=>{directoryY+=120;viewport.scrollY=650;};
  const rendersBeforeOverview=renders;
  api.renderPublicationChange();
  api.renderPublicationChange();
  assert.equal(renders,rendersBeforeOverview);
  await new Promise(resolve=>setTimeout(resolve,35));
  assert.equal(renders,rendersBeforeOverview+1);
  assert.equal(directory.getBoundingClientRect().top,100);
  // The initial empty loading view is smaller than a viewport. A late chart
  // must never cause a jump into the directory on an untouched page.
  viewport.scrollY=0;
  directoryY=295;
  simulateLayout=()=>{directoryY=2500;};
  api.renderPublicationChange();
  await new Promise(resolve=>setTimeout(resolve,35));
  assert.equal(viewport.scrollY,0);

  // Bursts delivered while a trackpad is coasting perform one DOM swap.
  // Advance only the publication timer, without sleeping for the watchdog.
  simulateLayout=null;
  const beforeScroll=renders;
  clock={now:100,pending:[]};
  const nextPaint=()=>{
    assert.equal(clock.pending.length,1);
    const {fn,at}=clock.pending.shift();
    assert.ok(at>clock.now);
    clock.now=at;
    fn();
  };
  events.get('scroll')();
  api.renderPublicationChange('liveQuotes');
  api.renderPublicationChange('sectorQuotes');
  nextPaint();
  assert.equal(renders,beforeScroll);
  clock.now=200;
  events.get('scroll')();
  api.renderPublicationChange('liveQuotes');
  nextPaint();
  assert.equal(renders,beforeScroll);
  nextPaint();
  assert.equal(clock.now,360);
  assert.equal(renders,beforeScroll+1);
  assert.equal(clock.pending.length,0);
  const start=clock.now;
  events.get('scroll')();
  api.renderPublicationChange('liveQuotes');
  for(let i=0;i<30&&clock.pending.length;i++){
    clock.now=clock.pending[0].at-1;
    events.get('scroll')();
    nextPaint();
  }
  assert.equal(clock.now-start,3000);
  assert.equal(renders,beforeScroll+2);
  assert.equal(clock.pending.length,0);
  api.renderPublicationChange('liveQuotes');
  nextPaint();
  api.state.page='sectors';
  nextPaint();
  assert.equal(renders,beforeScroll+2);
  assert.equal(clock.pending.length,0);
  clock=null;

  // A slower digest gets a bounded revalidation window. Follow-ups cannot
  // wake a hidden tab, bypass retries, switch pages or restart themselves.
  simulateLayout=null;
  doc.getElementById=()=>null;
  api.state.page='news';api.state.demo=false;api.newsPageView.section='news';
  api.state.preferences.autoRefresh=true;
  api.publications.delete('cloudNews');
  const day=api.chinaDay(new Date());
  const packet=(count,done,status='ready')=>({...news,trade_date:day,news_digest:{
    date:day,status,current_article_count:count,article_count:done,summary:'本日摘要'+done}});
  api.state.cloudNews=packet(4,4);
  followups.length=0;
  const push=async(count,done,version,status)=>{
    replies.set('cloud-news.json',json(packet(count,done,status),200,{ETag:version}));
    await api.refreshFeed(spec,true);
  };
  await push(5,4,'fresh');
  assert.deepEqual(followups.map(t=>t.ms),[12000]);
  replies.set('cloud-news.json',json(packet(5,5),200,{ETag:'complete'}));
  followups.shift().fn();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(api.state.cloudNews.news_digest.summary,'本日摘要5');
  assert.equal(followups.length,0);
  await push(6,5,'slow');
  for(const ms of [12000,30000,30000]){
    assert.deepEqual(followups.map(t=>t.ms),[ms]);
    followups.shift().fn();await new Promise(resolve=>setImmediate(resolve));
  }
  assert.equal(followups.length,0);
  await push(7,5,'second');
  followups.shift().fn();await new Promise(resolve=>setImmediate(resolve));
  replies.set('cloud-news.json',json(packet(7,7),200,{ETag:'second-ready'}));
  followups.shift().fn();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(api.state.cloudNews.news_digest.summary,'本日摘要7');
  assert.equal(followups.length,0);
  api.state.cloudNews=packet(5,5);
  await push(5,5,'unchanged');
  await push(6,5,'paused','temporarily_unavailable');
  assert.equal(followups.length,0);
  let serial=6;
  for(const condition of ['hidden','navigation','disabled','retry','newer']){
    await push(++serial,5,'test'+serial);
    assert.equal(followups.length,1);
    doc.hidden=condition==='hidden';
    api.newsPageView.section=condition==='navigation'?'news-sectors':'news';
    api.state.preferences.autoRefresh=condition!=='disabled';
    if(condition==='retry')api.publications.get(spec.key).retryAt=Date.now()+10000;
    if(condition==='newer')api.state.cloudNews=packet(serial,serial);
    const n=requests.length;
    followups.shift().fn();await new Promise(resolve=>setImmediate(resolve));
    assert.equal(requests.length,n,condition);
    api.publications.get(spec.key).retryAt=0;
    api.state.preferences.autoRefresh=true;
    doc.hidden=false;api.newsPageView.section='news';
  }
  api.newsPageView.section='news-announcements';
  const feed=api.feeds.find(f=>f.key==='companyAnnouncements');
  const a={trade_date:day,announcement_count:4,digest:{generated_at:day+'T15:05:00+08:00'}};
  const b={...a,announcement_count:6};
  assert.equal(api.digestFollowup(feed,b,a),25000);
  assert.equal(api.digestFollowup(feed,b,b),undefined);
  assert.equal(api.digestFollowup(feed,{...b,digest:{generated_at:day+'T15:10:00+08:00'}},a),undefined);
}
