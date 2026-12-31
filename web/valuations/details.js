'use strict';
window.GuanlanValuations = (() => {
  const store = new Map(), mounted = new WeakMap();
  // On a document change WebKit cancels the small fund shard. Starting a
  // second, much larger fetch in the departing document then fails. Allow
  // the normal compatibility retry again after a back/forward restore.
  let leaving=false;
  window.addEventListener?.('pagehide',()=>{leaving=true;});
  window.addEventListener?.('pageshow',()=>{leaving=false;});
  const formats = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2});
  const navFormat = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:4,maximumFractionDigits:6});
  const labels = {pe:'市盈率 PE', pe_ttm:'滚动市盈率 PE TTM', pb:'市净率 PB', ps_ttm:'滚动市销率 PS',
    dv_ttm:'股息率 TTM', sample_dv_ttm:'成分样本股息率 TTM', partial_dv_ttm:'已披露成分股样本股息率（低覆盖）',
    weighted_dv_ttm:'指数权重样本股息率 TTM', disclosed_yield:'指数股息率（发布口径）',
    sample_pe_ttm:'盈利成分样本 PE TTM', sample_pb:'成分样本 PB',
    premium_pct:'场内折溢价率', benchmark_pe_ttm:'跟踪指数 PE TTM', benchmark_pb:'跟踪指数 PB',
    holding_pe_ttm:'已披露持仓 PE TTM', holding_pb:'已披露持仓 PB', holding_dv_ttm:'披露股票持仓股息率 TTM',
    benchmark_pe:'跟踪指数 PE（发布口径）', benchmark_sample_pe_ttm:'跟踪指数盈利成分样本 PE TTM',
    benchmark_disclosed_yield:'跟踪指数股息率（发布口径）', benchmark_dv_ttm:'跟踪指数成分样本股息率 TTM', unit_nav:'单位净值（参考）',
    market_cap:'总市值', member_market_cap:'成分股总市值', turnover_rate:'换手率'};
  function el(tag, text, cls) {
    const n=document.createElement(tag);
    if(text!=null)n.textContent=text;
    if(cls)n.className=cls;
    return n;
  }
  function codeOf(raw) {
    const value=String(raw||'').toUpperCase(), m=/^(SH|SZ)(\d{6})$/.exec(value);
    return m?m[2]+'.'+m[1]:value;
  }
  function read(url,force=false) {
    let entry=store.get(url);
    if (!entry || !entry.busy&&(force===true||Date.now()>entry.expires)) {
      // Reuse the actual pending fetch. WebKit does not always coalesce a
      // fetch preload with the identical request made by both index panels.
      const early=!entry&&window.GuanlanAssetRead?.url===url&&window.GuanlanAssetRead;
      if (early)delete window.GuanlanAssetRead;
      const opening=early?.promise||!entry&&url==='/data/index-liquidity.json'&&window.GuanlanFirstRead?.take?.('index-liquidity');
      const request=()=>fetch(url,{credentials:'same-origin',signal:AbortSignal.timeout(18000)});
      const promise=(opening?opening.then(r=>r||(!leaving&&request())):request())
        .then(r=>{if(!r?.ok)throw Error('读取失败');return r.json();});
      entry={promise,busy:true,value:entry?.value,expires:Date.now()+(url.endsWith('etf-liquidity.json')||url.endsWith('.HK.json')?27500:180000)};store.set(url,entry);
      // Render resolved liquidity immediately when a live list replaces its rows.
      promise.then(value=>{entry.busy=false;if(url.endsWith('liquidity.json'))entry.value=value;},
        ()=>{entry.busy=false;if(store.get(url)===entry)entry.expires=Date.now()+5000;});
    }
    return entry.promise;
  }
  function detail(kind,code,force=false) {
    if(!['fund','index','stock','sector'].includes(kind)||!/^(?:[0-9]{5,6}R?\.[A-Z]{2}|HSI|HKTECH|HKAH|SPX|DJI|IXIC)$/.test(code)) return Promise.resolve(null);
    if(kind==='fund') {
      if(!/^[0-9]{6}\.(OF|SZ|SH)$/.test(code))return Promise.resolve(null);
      const shard=from=>read('/data/fund-valuations/'+code.slice(from,6)+'.json',force).then(p=>p.items?.[code]);
      // Older publishers and a rolling upgrade may only have the larger partition.
      const cache=window.GuanlanFundCache;
      const request=shard(3).catch(()=>null).then(item=>{
        if(item?.kind==='fund'&&item.code===code)return item;
        return leaving || cache?.leaving?.() ? null : shard(4);
      });
      return cache?.inFlight ? cache.inFlight(request) : request;
    }
    return read('/data/valuation-history/'+kind+'/'+code+'.json',force);
  }
  async function daily(kind,code,force=false){
    if(!window.GuanlanCycles?.valuationReader||
       !(kind==='fund'&&/^\d{6}\.(?:SH|SZ|OF)$/.test(code)||
         ['sector','index'].includes(kind)&&/^(?:000\d{3}\.SH|399\d{3}\.SZ)$/.test(code)))return null;
    try{
      const [row]=await Promise.all([read('/data/cycles/'+kind+'/'+code+'.json?view=valuation',force),window.GuanlanCycles.valuationReader()]);
      return row?.kind===kind&&row.code===code&&row.daily_valuations?row:null;
    }catch{return null;}
  }
  function fundCard(code,otc) {
    if(!code||code.endsWith('.OF')!==otc)return Promise.resolve(null);
    return detail('fund',code).then(item=>
      item?.code===code&&item.kind==='fund'&&item.directory?.code===code&&
        typeof item.directory.name==='string'&&item.directory.name?item:null).catch(()=>null);
  }
  const isDividend=key=>/(?:dv_ttm|disclosed_yield|issuer_yield)$/.test(key);
  function fmt(value,unit='',key='') {
    if(!Number.isFinite(value))return '—';
    if(unit==='%' && isDividend(key))return value.toFixed(4)+' %';
    if(typeof unit==='string'&&unit.endsWith('/份'))return navFormat.format(value)+' '+unit;
    if(['股','份','元','人民币元','港元','美元','披露币种','元（交易币种）'].includes(unit)&&Math.abs(value)>=1e4) {
      if(Math.abs(value)>=1e12)return formats.format(value/1e12)+' 万亿'+unit;
      const yi=Math.abs(value)>=1e8;
      return formats.format(value/(yi?1e8:1e4))+(yi?' 亿':' 万')+unit;
    }
    const text=value!==0&&Math.abs(value)<.01?value.toLocaleString('zh-CN',{maximumSignificantDigits:3}):formats.format(value);
    return text+(unit?' '+unit:'');
  }
  function flowLine(kind,raw,quote,visibleDay,bar,compact=false,projected){
    const code=codeOf(raw), node=el('small',null,'val-inline-flow');
    const cash=kind==='fund'&&code.endsWith('.OF');
    const datedIndex=kind==='index'&&Boolean(visibleDay);
    const reported=datedIndex&&['HKTECH','HSI','HKAH'].includes(code)&&bar?.complete===true&&
       bar.date===visibleDay&&Number.isFinite(bar.index_amount)&&bar.index_amount>0;
    const full='/data/'+(kind==='fund'?'fund-valuations':'valuation-history')+'/liquidity.json';
    const url=kind==='index'?'/data/index-liquidity.json':kind==='sector'?'/data/workspace-liquidity.json':full;
    const cached=store.get(url)?.value?.items?.[kind+':'+code]||{};
    // A cancelled read on navigation is not an absent index/sector file.
    const close=projected?Promise.resolve(projected):read(url).catch(()=>url!==full&&!leaving&&!window.GuanlanLeaving?.()?read(full):null)
      .then(p=>p?.items?.[kind+':'+code]||cached).catch(()=>cached);
    function paint(row,live){
      const expected=kind==='fund'&&!cash&&window.GuanlanMainlandDay?.();
      const choices=cash?[['float_shares','披露份额'],['net_assets','净资产']]:[['volume','成交'],['amount','成交额'],['float_shares','流通']];
      const facts=choices.flatMap(([key,label])=>{
        const daily=row[key], tick=live?.[key];
        const now=tick&&Number.isFinite(tick.value)&&tick.as_of&&(!daily||tick.as_of.slice(0,10)>daily.as_of.slice(0,10));
        const regional=datedIndex&&['HKTECH','HKAH','HSI','SPX','IXIC','DJI'].includes(code);
        const m=now?tick:regional&&daily?.as_of?.slice(0,10)!==visibleDay?null:daily;
        if(expected&&key!=='float_shares'&&m?.as_of?.slice(0,10)<expected)return [];
        return m&&Number.isFinite(m.value)&&m.as_of?[{m,label,now}]:[];
      });
      const fact=(datedIndex&&facts.find(f=>f.m.as_of===visibleDay))||facts.find(f=>f.now)||facts[0];
      if(!fact){node.textContent=datedIndex?'成交暂不可用':'';node.title='';return;}
      const {m,label,now}=fact;
      const sample=Number.isInteger(m.sample_count)&&m.sample_count<m.total_count?' '+m.sample_count+'/'+m.total_count+' 只':'';
      const text=m.turnover_basis?label+'（'+m.turnover_basis+'）':sample?'样本'+label:label;
      const stamp=now?m.as_of.slice(5,16).replace('T',' '):m.as_of.slice(5,10);
      const sameClose=kind==='index'&&visibleDay&&visibleDay===m.as_of&&(!now||reported);
      // Keep both the estimate coverage and its timestamp on the small card.
      // The day can be elided only when it matches the dated quote beside it.
      const brief=compact&&m.turnover_basis?.match(/^成分估算(?:\s*·\s*|\s+)(\d+\/\d+)\s*只$/);
      const time=compact&&now&&m.as_of.slice(0,10)===(visibleDay||quote?.quote_date)?stamp.slice(-5):stamp;
      const prefix=brief?'估算 '+brief[1]:text;
      const amount=fmt(m.value,m.unit,m.key)+sample;
      const when=sameClose?'':' '+time;
      if(compact)node.replaceChildren(el('span',prefix),' ',el('span',amount),when?el('span',when):'');
      else node.textContent=prefix+' '+amount+when;
      node.title=(m.label||text)+' '+fmt(m.value,m.unit,m.key)+sample+' '+m.as_of;
    }
    if(kind==='fund'&&!cash){
      node.dataset.etfFlow=code;
      watchFunds();
      const liveUrl='/data/etf-liquidity.json';
      const lastLive=()=>store.get(liveUrl)?.value?.items?.[code];
      paint(cached,lastLive());
      node.refreshEtfFlow=async()=>{const [daily,live]=await Promise.all([close,read(liveUrl).catch(()=>store.get(liveUrl)?.value||{})]);paint(daily,live.items?.[code]);};
      close.then(daily=>paint(daily,lastLive()));void node.refreshEtfFlow();
    }else{
      const live={}, at=quote?.turnover_at||quote?.quote_timestamp,turnover_basis=quote?.turnover_basis?.replace(/[ \t　]+·[ \t　]+/g,' ');
      if(quote?.provider==='stock_api'&&typeof at==='string'&&(!datedIndex||at.slice(0,10)===visibleDay)
         &&(kind!=='index'||!/^39900[16]\.SZ$/.test(code)||turnover_basis)){
        if(Number.isFinite(quote.amount)&&quote.amount>=0)live.amount={value:quote.amount,unit:'元',as_of:at,turnover_basis};
        if(quote.volume_unit==='share'&&Number.isFinite(quote.volume)&&quote.volume>=0)live.volume={value:quote.volume,unit:'股',as_of:at,turnover_basis};
      }
      if(code==='HKTECH'&&kind==='index'&&quote?.provider==='tencent'&&at?.slice(0,10)===visibleDay&&
         Number.isFinite(quote.amount)&&quote.amount>0){
        live.amount={value:quote.amount,unit:'港元',as_of:at,label:'指数成分累计成交额'};
      }
      if(reported){
        // A daily disclosure has a date, never a made-up intraday time.
        // Keep Tencent's more precise amount when the rounded report agrees.
        const precise=live.amount?.value;
        const value=Math.abs(precise-bar.index_amount)<=500000?precise:bar.index_amount;
        live.amount={value,unit:'港元',as_of:visibleDay,label:'指数成分成交额'};
      }
      // A close is already selected. Do not flash an intraday amount before
      // the matching close arrives, or use a tick from another session.
      if(datedIndex&&!reported&&!cached.volume&&!cached.amount&&!cached.float_shares){
        node.textContent='成交更新中';
        node.classList?.add('val-index-pending');
      }else paint(cached,live);
      close.then(daily=>{
        node.classList?.remove('val-index-pending');
        paint(daily,live);
      });
    }
    return node;
  }
  const cnClock=new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Shanghai',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  function inCnMarketHours(){
    const parts=Object.fromEntries(cnClock.formatToParts(new Date()).map(p=>[p.type,p.value]));
    const time=parts.hour+parts.minute;
    return !['Sat','Sun'].includes(parts.weekday)&&((time>='0930'&&time<='1136')||(time>='1300'&&time<='1511'));
  }
  function refreshListedEtfs(){
    if(!document.hidden&&inCnMarketHours())document.querySelectorAll('[data-etf-flow]').forEach(n=>n.refreshEtfFlow?.());
  }
  function watch(selector,fn,ms){
    let id;
    const stop=()=>{if(id)clearInterval(id);id=0;};
    const tick=()=>{
      if(document.hidden||!document.querySelector(selector))stop();
      else fn();
    };
    function start(){if(!id&&!document.hidden)id=setInterval(tick,ms);}
    document.addEventListener('visibilitychange',()=>{
      if(document.hidden)stop();
      else if(document.querySelector(selector)){start();fn();}
    });
    start.resume=()=>{if(!id&&!document.hidden&&document.querySelector(selector)){start();fn();}};
    return start;
  }
  const watchFunds=watch('[data-etf-flow]',refreshListedEtfs,30000);
  let chartReader;
  function loadHistory(){
    if(!chartReader)chartReader=new Promise((resolve,reject)=>{
      const ready=()=>{
        if(!window.GuanlanValuationHistory){reject(Error('history renderer'));return;}
        resolve(window.GuanlanValuationHistory({el,fmt,navFormat,isDividend,labels}));
      };
      if(window.GuanlanValuationHistory){ready();return;}
      const tag=document.createElement('script');
      tag.src='/valuations/history.js?v=54c4485d78c03c9b';
      tag.onload=ready;
      tag.onerror=()=>{tag.remove();reject(Error('history renderer'));};
      document.head.append(tag);
    }).catch(error=>{chartReader=null;throw error;});
    return chartReader;
  }
  function renderLiquidity(box,packet,live,kind,code) {
    const rows={...(packet?.liquidity||{})};
    for(const [k,v] of Object.entries(live||{})){
      const daily=rows[k];
      if(Number.isFinite(v.value)&&v.as_of&&(!daily?.as_of||v.as_of.slice(0,10)>daily.as_of.slice(0,10)||
        daily.as_of.includes('T')&&Date.parse(v.as_of)>Date.parse(daily.as_of)))rows[k]=v;
    }
    const shares=rows.float_shares, vol=rows.volume;
    if((kind==='stock'||kind==='fund') && live?.volume===vol && vol && shares?.value>0 && vol.as_of.slice(0,10)>(rows.turnover_rate?.as_of||'').slice(0,10)){
      const elapsed=Date.parse(vol.as_of.slice(0,10))-Date.parse(shares.as_of.slice(0,10));
      if(elapsed>=0&&elapsed<=7*86400000){
        rows.turnover_rate={label:'盘中换手率（估算）',value:100*vol.value/shares.value,unit:'%',as_of:vol.as_of,basis:'成交量 ÷ '+shares.as_of+' 披露份额或流通股本'};
      }
    }
    box.replaceChildren(el('h3','成交与流通'));
    if(kind==='fund'&&code.endsWith('.OF')) {
      box.append(el('p','场外份额按净值申购、赎回，没有交易所成交量和换手率。','val-muted'));
    }
    const grid=el('dl',null,'val-flow-grid');
    for(const [field,info] of Object.entries(rows)){
      if(!info||!Number.isFinite(info.value)||!info.as_of)continue;
      const item=el('div');
      item.append(el('dt',info.label),el('dd',fmt(info.value,info.unit)),el('small',info.as_of.replace('T',' ').replace(/(?:[+-]\d\d:\d\d|Z)$/,'')));
      const daily=packet?.liquidity?.[field];
      if(live?.[field]===info&&daily&&daily.as_of.slice(0,10)<info.as_of.slice(0,10)){
        item.append(el('small',daily.as_of.slice(5,10)+' 收盘 '+fmt(daily.value,daily.unit),'val-prior'));
      }
      if(info.basis||info.source)item.title=[info.source,info.basis].filter(Boolean).join(' ');
      grid.append(item);
    }
    if(grid.childElementCount)box.append(grid);
    else if(!(kind==='fund'&&code.endsWith('.OF')))box.append(el('p',packet?.liquidity_missing_reason||'尚无已核实交易日和单位的成交数据。','val-muted'));
  }
  function capitalPaths(kind,code) {
    if(!['fund','index','stock','sector'].includes(kind))return [];
    const digits=/^(\d{5,6})R?\.[A-Z]{2}$/.exec(code);
    if(!digits&&!(kind==='index'&&['HSI','HKTECH','HKAH','SPX','DJI','IXIC'].includes(code)))return [];
    const suffix=digits?digits[1].slice(-2):'intl';
    const paths=[kind+'-trade-'+suffix];
    if(kind==='fund'&&digits)paths.push('fund-'+suffix);
    return paths.map(file=>'/data/capital-flows/'+file+'.json');
  }
  function renderCapital(box,rows,failed,kind,code) {
    box.replaceChildren(el('h3','资金流向'));
    for(const row of rows) {
      const group=el('article',null,'val-capital-row'), head=el('header'), values=el('dl',null,'val-flow-grid');
      const start=row.period_start||row.previous_date;
      const period=start&&start!==row.as_of?start+' → '+row.as_of:row.as_of;
      head.append(el('strong',row.label),el('small',period,'val-muted'));
      const shares=row.unit==='份';
      const sides=shares?['申购份额','赎回份额']:row.key==='trade'?['买入金额','卖出金额']:
        row.key==='large_trade'?['大单买入','大单卖出']:['流入','流出'];
      const columns=[['inflow',sides[0]],['outflow',sides[1]],['net',shares?'净份额变化':'净额']];
      for(const [key,label] of columns){
        const value=row[key];
        if(!Number.isFinite(value))continue;
        const cell=el('div'),prefix=row.precision_shares&&value===0?'约 ':key==='net'&&value>0?'+':'';
        cell.append(el('dt',label),el('dd',prefix+fmt(value,row.unit),key==='net'?(value>0?'capital-in':value<0?'capital-out':''):''));
        values.append(cell);
      }
      const notes=el('details',null,'val-capital-basis');
      notes.append(el('summary','统计口径与来源'));
      if(row.basis)notes.append(el('p',row.basis));
      if(row.source_url?.startsWith('https://')){
        const a=el('a',(row.source||'数据来源')+' ↗');a.href=row.source_url;a.target='_blank';a.rel='noopener noreferrer';notes.append(a);
      }else if(row.source)notes.append(el('p',row.source));
      const cov=row.coverage;
      if(Number.isInteger(cov?.matched)&&Number.isInteger(cov.total)&&cov.total>0){
        head.append(el('small','成分覆盖 '+cov.matched+'/'+cov.total,'val-muted'));
        if(cov.roster_as_of)notes.append(el('p','成分'+(cov.roster_date_type||'名单日期')+' '+cov.roster_as_of));
      }
      group.append(head,values,notes);box.append(group);
    }
    if(failed)box.append(el('p','部分资金流数据暂未读取成功。','val-muted'));
    if(!rows.length&&!failed){
      const msg=kind==='fund'&&code.endsWith('.OF')?'暂无该份额类别已披露的申购、赎回数据。':
        '暂无可核实的分项资金流数据。';
      box.append(el('p',msg,'val-muted'));
    }
  }
  async function refreshCapital(host,state,kind,code) {
    if(state.capitalPending||Date.now()<state.capitalNext)return;
    state.capitalPending=true;
    const paths=capitalPaths(kind,code);
    const results=await Promise.allSettled(paths.map(read));
    if(mounted.get(host)!==state)return;
    let failed=false;
    for(const [i,result] of results.entries()){
      if(result.status==='rejected'||typeof result.value?.items!=='object'||!result.value.items){failed=true;continue;}
      const item=result.value.items[code];
      state.capitalData[i]=(item?.code===code&&item.kind===kind&&Array.isArray(item.series)?item.series:[])
        .filter(r=>r&&r.label&&r.unit&&r.as_of&&[r.inflow,r.outflow,r.net].some(Number.isFinite));
    }
    const rows=state.capitalData.flat(), sig=JSON.stringify([rows,failed]);
    if(sig!==state.capitalSig){renderCapital(state.capital,rows,failed,kind,code);state.capitalSig=sig;}
    state.capitalNext=Date.now()+(failed?20000:180000);
    state.capitalPending=false;
  }
  function refreshVisibleCapital(){
    if(document.hidden)return;
    document.querySelectorAll('[data-capital-host]').forEach(host=>{
      if(host.closest('dialog:not([open])'))return;
      const s=mounted.get(host);
      if(s&&!s.waiting)void refreshCapital(host,s,s.kind,s.code);
    });
  }
  const watchCapital=watch('[data-capital-host]',refreshVisibleCapital,60000);
  // An offscreen index card has three independent data sources. Avoid
  // competing for bandwidth with the visible quote and minute cash flow.
  function arrive(entries){
    for(const {target,isIntersecting} of entries)if(isIntersecting){
      inView.unobserve(target);
      nearView.unobserve(target);
      const item=mounted.get(target);
      if(item?.waiting){
        item.waiting=false;
        mount(target,item.kind,item.code,item.lastName,item.live);
      }
    }
  }
  const inView=typeof IntersectionObserver==='function'&&new IntersectionObserver(arrive);
  const nearView=inView&&new IntersectionObserver(arrive,{rootMargin:'720px 0px'});
  function mount(host,kind,raw,name,live) {
    if(window.GuanlanGesture?.hold(host,()=>mount(host,kind,raw,name,live)))return;
    if(!host)return;
    const code=codeOf(raw), id=kind+':'+code;
    let s=mounted.get(host);
    if(s?.id!==id) {
      const head=el('header',null,'val-heading'), chart=el('section',null,'val-valuation'), flow=el('section'), body=el('div',null,'val-body');
      const link=el('a','估值筛选 ↗');link.href='/#valuations';
      head.append(el('h2',host.hasAttribute?.('data-lazy-study')&&name?name+'研究':'标的研究'),link);
      const star=window.GuanlanFavorites?.button(kind,code,name||code);if(star)head.append(star);
      const capital=el('section',null,'val-capital');
      capital.append(el('h3','资金流向'),el('p','正在读取资金流…','val-muted'));
      body.append(chart,flow,capital);host.replaceChildren(head,body);host.classList.add('val-detail');host.dataset.capitalHost='';
      if((kind==='stock'||kind==='fund')&&host.ownerDocument) {
        const box=el('section','正在读取现金分红…','val-muted');
        body.prepend(box);
        const open=()=>import('/distributions.js?v=05de80e312f23008').then(m=>m.mount(box,kind,code,read)).catch(()=>{
          const retry=el('button','重试');retry.type='button';retry.onclick=open;
          box.replaceChildren('现金分红暂不可用 ',retry);
        });
        open();
      }
      chart.append(el('p','正在读取估值…','val-muted'));
      s={id,kind,code,chart,flow,head,capital,capitalNext:0,capitalData:[],lastName:name,live,loaded:0,historyView:{range:'12'}};mounted.set(host,s);
    } else if(name&&name!==s.lastName) {
      const star=window.GuanlanFavorites?.button(kind,code,name), old=s.head.querySelector('[data-favorite-key]');
      if(star&&old)old.replaceWith(star);s.lastName=name;
    }
    if(live)s.live=live;
    if(nearView&&host.hasAttribute('data-lazy-study')&&s.waiting!==false){
      if(!s.waiting){
        s.waiting=true;
        // A new overview can briefly place the study where the quote rail
        // will be. Avoid starting two history downloads during that layout.
        const wait=!window.scrollY?2000:0;
        const start=()=>{
          if(!s.waiting||mounted.get(host)!==s)return;
          inView.observe(host);
          nearView.observe(host);
        };
        if(wait){
          const begin=()=>{
            clearTimeout(timer);
            window.removeEventListener('scroll',begin);
            start();
          };
          const timer=setTimeout(begin,wait);
          window.addEventListener('scroll',begin,{once:true,passive:true});
        }else start();
      }
      return;
    }
    watchCapital();
    void refreshCapital(host,s,kind,code);
    const sig=JSON.stringify(s.live||{});
    if(sig!==s.liveSig){s.liveSig=sig;renderLiquidity(s.flow,s.packet,s.live,kind,code);}
    if(s.loading||Date.now()<s.loaded)return;
    s.loading=true;
    const force=s.force===true;s.force=false;
    const extension=daily(kind,code,force);
    const linked=host.id==='val-profile'&&['sector','index'].includes(kind)&&window.location?.hash?.startsWith('#issuer_');
    let base=detail(kind,code,force);
    if(linked)base=Promise.all([base.catch(()=>null),extension]).then(([row,extra])=>{
      if(!extra)throw Error('issuer data');
      return window.GuanlanCycles.withDaily(row?.kind===kind&&row.code===code?row:{kind,code,name,metrics:[]},extra);
    });
    Promise.all([base,loadHistory()]).then(([packet,renderHistory])=>{
      if(mounted.get(host)!==s)return;
      if(packet?.code!==code||packet.kind!==kind)packet=null;
      if(packet?.name&&(!s.lastName||s.lastName===code)){
        const old=s.head.querySelector('[data-favorite-key]'),named=window.GuanlanFavorites?.button(kind,code,packet.name);
        if(old&&named)old.replaceWith(named);s.lastName=packet.name;
      }
      s.packet=packet;renderLiquidity(s.flow,packet,s.live,kind,code);
      const historySig=JSON.stringify([packet?.metrics,packet?.sampling,packet?.missing_reason]);
      if(s.historySig!==historySig){
        renderHistory(s.chart,packet,s.historyView);s.historySig=historySig;
      }
      s.loaded=Date.now()+(packet?180000:20000);
      if(linked)return;
      extension.then(extra=>{
        if(!extra||mounted.get(host)!==s||s.packet!==packet)return;
        const base=packet||{kind,code,name,metrics:[]};
        const expanded=window.GuanlanCycles.withDaily(base,extra);
        if(expanded===base)return;
        function attach(){
          if(mounted.get(host)!==s||s.packet!==packet)return;
          if(s.chart.contains(document.activeElement)){
            s.chart.addEventListener('focusout',()=>setTimeout(attach,0),{once:true});
            return;
          }
          renderHistory(s.chart,expanded,s.historyView);
        }
        attach();
      }).catch(()=>{});

    }).catch(()=>{
      if(mounted.get(host)!==s)return;
      const msg=el('p','估值资料暂未取得。','val-muted'), retry=el('button','重新读取');retry.type='button';
      retry.onclick=()=>{s.force=true;s.loaded=0;mount(host,kind,code,name);};
      if(!s.packet)s.chart.replaceChildren(el('h3','估值与历史比较'),msg,retry);
      s.loaded=Date.now()+12000;
    }).finally(()=>{s.loading=false;});
  }
  function resumeFlows(){watchFunds.resume();watchCapital.resume();}
  return {resumeFlows,mount,detail,daily,fundCard,fmt,flowLine,inCnMarketHours,labels,read,codeOf,loadHistory};
})();
