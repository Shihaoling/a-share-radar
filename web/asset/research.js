'use strict';

const RadarResearch = (() => {
  const labels = {stock:'股票', index:'大盘指数', sector:'板块'};
  const groups = {intraday:'盘中指标', daily:'日线指标', valuation:'收盘估值与交易指标'};
  const patterns = {stock:/^(?:\d{6}\.(?:SH|SZ|BJ|NQ)|\d{5,6}\.HK)$/, index:/^\d{6}\.(SH|SZ)$/,
    sector:/^\d{6}(?:\.(SH|SZ|SI)|R?\.TI)$/};
  const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:4});
  const price = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2,maximumFractionDigits:3});
  const localTime = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit',
    day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'});
  function valid(type, code) {
    return Object.hasOwn(patterns,type) && typeof code==='string' && patterns[type].test(code);
  }
  function stamp(value) {
    if (typeof value!=='string') return '';
    if (/^\d{4}-\d\d-\d\d$/.test(value)) return value;
    if (!/^\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:\d\d)$/.test(value)) return '';
    const dt = new Date(value);
    return Number.isFinite(dt.valueOf()) ? localTime.format(dt).replaceAll('/','-') : '';
  }
  function payload(data,type,code) {
    if (data?.schema_version!==1 || !['sxdata_asset_research','market_asset_research'].includes(data.source) || data.type!==type ||
        data.code!==code || !Array.isArray(data.metrics)) return false;
    const keys=new Set();
    return data.metrics.every(row=>{
      if (!row || typeof row.key!=='string' || !row.key || keys.has(row.key) || typeof row.label!=='string' ||
          !row.label || !Object.hasOwn(groups,row.group) || (row.value!==null && !Number.isFinite(row.value))) return false;
      keys.add(row.key);
      return true;
    });
  }
  function node(tag,cls,value) {
    const el=document.createElement(tag);
    if (cls) el.className=cls;
    if (value!==undefined && value!==null) el.textContent=typeof value==='string'&&value.includes('·')?value.replace(/[ \t　]+·[ \t　]+/g,' '):value;
    return el;
  }
  const summaryValue=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const preciseValue=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:8});
  const directional=new Set(['opening_gap_pct','relative_hs300_pp','ma20_bias_pct','momentum20_pct']);
  function displayTime(value,today) {
    const full=stamp(value);
    return full.startsWith(today+' ')?full.slice(11):full;
  }
  function detailsLine(list,label,value) {
    if (value===null || value===undefined || value==='') return;
    list.append(node('dt','',label),node('dd','',value));
  }
  function shortReason(reason) {
    if (!reason) return '等待所需数据';
    if (/亏损/.test(reason)) return '数据源未发布该估值';
    if (reason.length<=20) return reason;
    if (/不同步|时点|时间差/.test(reason)) return '行情与基准时点未对齐';
    if (/不足|不够/.test(reason)) return /覆盖/.test(reason)?'成分覆盖不足':'有效样本不足';
    if (/昨收/.test(reason)) return '行情或昨收不全';
    return '计算所需数据不全';
  }
  function metricCard(row,expanded,today) {
    const card=node('article','research-metric');
    const hasValue=Number.isFinite(row.value), sign=directional.has(row.key) && hasValue?Math.sign(row.value):0;
    const value=node('div','metric-value'+(sign>0?' up':sign<0?' down':''),
      hasValue?(sign>0?'+':'')+summaryValue.format(row.value):'—');
    if (hasValue && row.unit) value.append(node('small','',row.unit));
    card.append(node('h4','',row.label),value);
    const intra=row.group==='intraday',at=stamp(intra && row.quote_timestamp || row.as_of);
    const day=at.slice(0,10);
    const shortDay=day.slice(0,4)===today.slice(0,4)?day.slice(5):day;
    const period=/^(\d+)(?:个收盘|个日收益|对日收益|个交易日)$/.exec(row.window||'');
    const window=period?period[1]+'个交易日':row.window;
    const context=intra?'盘中 '+(displayTime(row.quote_timestamp||row.as_of,today)||'时点待核验'):
      [shortDay?'截至 '+shortDay:'日期待核验',window].filter(Boolean).join(' ');
    card.append(node('p','metric-context',context));
    const notes=[];
    if (/估算/.test(row.basis||'')) notes.push('成分股估算');
    else if (/热榜/.test(row.basis||'')) notes.push('热榜行情');
    if (Number.isFinite(row.coverage_pct) && row.coverage_pct<100) notes.push('成分覆盖 '+number.format(row.coverage_pct)+'%');
    if (intra && row.benchmark_timestamp && row.quote_timestamp) {
      const delta=Math.abs(Date.parse(row.benchmark_timestamp)-Date.parse(row.quote_timestamp))/1000;
      if (Number.isFinite(delta) && delta>0) notes.push(delta<60?'基准相差 '+Math.round(delta)+' 秒':'基准时点不同');
    }
    if (!hasValue) notes.push(shortReason(row.missing_reason));
    if (notes.length) card.append(node('p','metric-note',notes.join(' ')));
    const help=node('details');help.dataset.key=row.key;help.open=expanded;
    help.append(node('summary','','计算说明'));
    const list=node('dl','metric-info');
    if (hasValue) detailsLine(list,'原值',preciseValue.format(row.value)+(row.unit?' '+row.unit:''));
    detailsLine(list,'计算公式',row.formula);detailsLine(list,'释义',row.description);
    detailsLine(list,'数据口径',row.basis);detailsLine(list,'样本窗口',row.window);
    if (Number.isInteger(row.sample_count)) {
      const required=Number.isInteger(row.required_samples)?'，至少需要 '+row.required_samples:'';
      detailsLine(list,'有效样本',String(row.sample_count)+required);
    }
    if (Number.isInteger(row.total_count)) detailsLine(list,'成分总数',String(row.total_count));
    if (Number.isFinite(row.coverage_pct)) detailsLine(list,'成分覆盖率',preciseValue.format(row.coverage_pct)+'%');
    detailsLine(list,'数据时点',at);detailsLine(list,'基准时点',stamp(row.benchmark_timestamp));
    detailsLine(list,'成分日期',stamp(row.membership_as_of));detailsLine(list,'成分核验',stamp(row.checked_at));
    if (!hasValue) detailsLine(list,'缺数原因',row.missing_reason);
    help.append(list);card.append(help);
    return card;
  }
  function render(data) {
    const panel=document.getElementById('research-groups');
    const open=new Set(Array.from(panel.querySelectorAll('details[open]'),el=>el.dataset.key));
    const fragment=document.createDocumentFragment();
    for (const [key,label] of Object.entries(groups)) {
      const rows=data.metrics.filter(row=>row.group===key);
      if (!rows.length) continue;
      const section=node('section'), grid=node('div','research-grid');
      section.append(node('h3','',label),grid);
      const today=localTime.format(new Date()).replaceAll('/','-').slice(0,10);
      rows.forEach(row=>grid.append(metricCard(row,open.has(row.key),today)));
      fragment.append(section);
    }
    panel.replaceChildren(fragment);
  }
  function researchSummary(data) {
    const generated=stamp(data.generated_at);
    const today=localTime.format(new Date()).replaceAll('/','-').slice(0,10);
    const line=generated?'更新于 '+displayTime(data.generated_at,today):'';
    const dateNode=document.getElementById('research-date');
    if (dateNode.textContent!==line) dateNode.textContent=line;
    const available=data.metrics.filter(row=>row.value!==null).length;
    const message=data.metrics.length?available+' / '+data.metrics.length+' 项可用':'当前标的暂无已发布的研究指标。';
    const status=document.getElementById('research-status');
    if (status.textContent!==message) status.textContent=message;
  }
  function assetHeader(data) {
    const get=id=>document.getElementById(id);
    if (typeof data.name==='string' && data.name.trim()) {
      get('asset-title').textContent=data.name;
      document.title=data.name+' '+labels[data.type]+'研究 观澜';
    }
    if (data.market==='HK') {
      const counter=/^[0-9]{5}\.HK$/.test(data.temporary_counter)?' 临时柜台 '+data.temporary_counter:'';
      get('asset-meta').textContent=labels[data.type]+' '+data.code+counter;
    }
    const wait=data.trade_status==='no_trades'?'当日暂无成交':'等待当日行情';
    const closed=data.market==='HK'?(data.quote_source==='hkex'?'港交所收盘':'腾讯日线收盘'):'收盘';
    const captions={live:data.market==='HK'?'腾讯行情':'盘中',close:closed,estimate:'估算',hot:'概念热榜'};
    const today=localTime.format(new Date()).replaceAll('/','-').slice(0,10);
    function caption(at,basis) {
      return [captions[basis],displayTime(at,today)].filter(Boolean).join(' ')||'行情时间待核验';
    }
    get('asset-quote').hidden=false;
    get('asset-price-label').textContent=data.type==='index'?'指数点位':data.code.endsWith('.HK')?'价格（'+({CNY:'人民币元',USD:'美元'}[data.currency]||'港元')+'）':'价格（元）';
    const hasPrice=Number.isFinite(data.price) && data.price>0, hasChange=Number.isFinite(data.change_pct);
    get('asset-price').textContent=hasPrice?price.format(data.price):'—';
    get('asset-change').textContent=hasChange?(data.change_pct>0?'+':'')+summaryValue.format(data.change_pct)+'%':'—';
    get('asset-change').className=hasChange?(data.change_pct>0?'up':data.change_pct<0?'down':''):'';
    get('asset-price-time').textContent=hasPrice?caption(data.quote_at,data.quote_basis):data.market==='HK'?wait:'点位或价格待更新';
    const changeAt=Object.hasOwn(data,'change_at')?data.change_at:data.quote_at;
    const changeBasis=data.change_basis || (changeAt===data.quote_at?data.quote_basis:
      /^\d{4}-\d\d-\d\d$/.test(changeAt)?'close':'live');
    get('asset-change-time').textContent=hasChange?caption(changeAt,changeBasis):data.market==='HK'? (data.quote_day||''):'涨跌幅待更新';
    const shared=get('asset-common-time');
    const same=hasPrice && hasChange && data.quote_at && changeAt===data.quote_at && data.quote_basis===changeBasis;
    shared.hidden=!same;shared.textContent=same?caption(data.quote_at,data.quote_basis):'';
    get('asset-price-time').hidden=Boolean(same);get('asset-change-time').hidden=Boolean(same);
  }
  // One abortable read is shared by the early entry and the mounted view.
  // Validate the identity before requesting a file and again before display.
  function begin(type,code) {
    if (!valid(type,code)) return null;
    const url='../data/asset-research/'+type+'/'+encodeURIComponent(code)+'.json';
    // The tiny page entry starts the same public request before styles and
    // optional panels. Use it once and validate it exactly as a normal read.
    const first=typeof window!=='undefined'&&window.GuanlanQuoteRead?.url===url&&window.GuanlanQuoteRead;
    if(first)delete window.GuanlanQuoteRead;
    const early=first&&!first.controller.signal.aborted&&first;
    const controller=early?.controller||new AbortController();
    const timeout=early?.timer||setTimeout(()=>controller.abort(),10000);
    const result=(async()=>{
      try {
        const response=await (early?.response||fetch(url,{cache:'no-cache',signal:controller.signal,priority:'high'}));
        if(early&&response.error)throw response.error;
        if (!response.ok) {
          const error=new Error(String(response.status));
          const retry=response.headers?.get?.('Retry-After');
          if (retry) error.retryAt=/^\d+$/.test(retry)?Date.now()+Number(retry)*1000:Date.parse(retry);
          throw error;
        }
        const data=await response.json();
        if (!payload(data,type,code)) throw new Error('schema');
        return {data};
      } catch (error) {
        return {error};
      } finally { clearTimeout(timeout); }
    })();
    return {controller,result};
  }
  function mount(type,code,standalone=false,onData,opening=null) {
    const status=document.getElementById('research-status');
    if (!valid(type,code)) {status.textContent='代码或市场类型无效，请从行情目录选择标的。';return;}
    if (standalone) {
      if(typeof window!=='undefined')window.GuanlanValuations?.mount(document.getElementById('val-profile'),type,code,code);
      document.getElementById('asset-meta').textContent=labels[type]+' '+code;
      document.getElementById('asset-title').textContent=code;
      if (type==='stock' && !code.endsWith('.HK') && typeof window!=='undefined' && document.createElement) {
        const meta=document.getElementById('asset-meta');
        import('/industry.js?v=18f2cd85561eee8d').then(()=>window.GuanlanIndustries.load()).then(data=>{
          if (!meta?.isConnected || !meta.textContent.includes(code))return;
          const group=data.assets.get(code);
          if(!group){meta.append(' 行业待归类');return;}
          const link=document.createElement('a');
          link.textContent='申万一级 '+group.name;
          link.href='/sector/?code='+encodeURIComponent(group.id);
          link.title='行业成分核对于 '+group.checked;
          meta.append(' ',link);
        }).catch(()=>{});
      }
      const fundLink=document.getElementById('asset-funds');
      if (fundLink) {
        fundLink.hidden = type !== 'index';
        if (type === 'index') fundLink.href = '../funds/?index=' + encodeURIComponent(code);
      }
    }
    let last=null, lastMetrics='', lastQuote='', timer=null, active=null, restart=false, failures=0, retryAt=0;
    const retry=document.getElementById('research-retry');
    if (retry) {
      retry.hidden=true;
      retry.onclick=()=>{
        if (document.hidden || active || Date.now()<retryAt) return;
        clearTimeout(timer);
        void refresh();
      };
    }
    const host=document.getElementById('asset-chart');
    let chartKey;
    function renderChart(data) {
      if (!host || typeof window==='undefined' || typeof window.AssetChart?.mount!=='function') return;
      const members=data?.constituent_live;
      const signature=JSON.stringify([data?.name,data?.currency,data?.chart,members?.trade_date,members?.points]);
      if (signature===chartKey) return;
      try {
        host.hidden=false;
        window.AssetChart.mount(host,data?.chart,{key:type+'/'+code,name:data?.name||code,currency:data?.currency,members});
        chartKey=signature;
      } catch {host.textContent='行情图暂时无法绘制。';}
    }
    renderChart(null);
    function schedule(wait) {
      clearTimeout(timer);
      if (!document.hidden) timer=setTimeout(refresh,Math.min(2147483647,wait));
    }
    async function refresh() {
      if (document.hidden || active) return;
      if (retryAt>Date.now()) {schedule(retryAt-Date.now());return;}
      const request=opening||begin(type,code);
      opening=null;
      active=request.controller;
      if (retry) retry.disabled=true;
      let transient=false;
      try {
        const {data,error}=await request.result;
        if (error) throw error;
        if (active.signal.aborted||restart||document.hidden) return;
        if (!document.hidden && (!last || !(stamp(last.generated_at)>stamp(data.generated_at)))) {
          const today=localTime.format(new Date()).replaceAll('/','-').slice(0,10);
          const values=JSON.stringify([today,data.metrics]);
          if (values!==lastMetrics) {render(data);lastMetrics=values;}
          researchSummary(data);
          if(typeof window!=='undefined')window.GuanlanValuations?.mount(document.getElementById('val-profile'),type,code,data.name,data.liquidity);
          renderChart(data);
          if (onData) onData(data,false);
          if (standalone) {
            const quote=JSON.stringify([today,data.name,data.temporary_counter,data.trade_status,data.price,data.change_pct,data.quote_source,data.quote_basis,data.change_basis,data.quote_at,data.change_at]);
            if (quote!==lastQuote) {assetHeader(data);lastQuote=quote;}
          }
          last=data;
        } else if (!document.hidden && last) researchSummary(last);
        failures=0;
        retryAt=0;
        if (retry) retry.hidden=true;
      } catch (error) {
        if (!document.hidden && !restart) {
          failures=Math.min(failures+1,5);
          transient=!last&&failures<=3&&!['403','404','429','schema'].includes(error.message);
          if (Number.isFinite(error.retryAt)) retryAt=error.retryAt;
          if (retry) retry.hidden=false;
          const message=last?'研究数据暂时无法更新，当前显示最近成功读取的数据。':
            error.message==='404'?'当前标的暂无已发布的研究数据，稍后自动再查。':'研究数据暂时无法读取，稍后自动重试。';
          if (status.textContent!==message) status.textContent=message;
          if (onData) onData(last,true);
        }
      } finally {
        active=null;
        if (retry) retry.disabled=retryAt>Date.now();
        const normal=refreshInterval(new Date(),last,failures);
        const wait=transient?Math.min(normal,2500*2**(failures-1)+new Date().getMilliseconds()):normal;
        const remaining=retryAt-Date.now();
        schedule(remaining>0?Math.max(1000,remaining):restart?0:wait);
        restart=false;
      }
    }
    document.addEventListener('visibilitychange',()=>{
      clearTimeout(timer);
      if (document.hidden) {if (active) active.abort();return;}
      if (active) restart=true;
      else void refresh();
    });
    if (typeof window!=='undefined') window.addEventListener?.('online',()=>{
      if (!failures||active||document.hidden||Date.now()<retryAt) return;
      clearTimeout(timer);
      void refresh();
    });
    if (document.hidden&&opening) {opening.controller.abort();opening=null;}
    void refresh();
  }
  function refreshInterval(now,data,failures=0,activeDelay=5000) {
    // A rejected request just before the bell must not postpone the first
    // observation until two minutes into the next half. Each clock is Beijing.
    const local=new Date(now.getTime()+8*3600000), day=local.toISOString().slice(0,10);
    const weekday=local.getUTCDay(), ms=local.getTime()%86400000;
    const trading=data?.market_session_day===day && typeof data.is_trading_day==='boolean'?
      data.is_trading_day:weekday>0 && weekday<6;
    const minute=ms/60000;
    // Keep the last settlement pair visible after the half-hour mark.
    const hk=data?.market==='HK' || data?.code?.endsWith('.HK');
    const active=trading && ((minute>=570 && minute<(hk?730:692)) || (minute>=780 && minute<(hk?978:902)));
    const base=Math.min(120000,(active?activeDelay:60000)*2**failures);
    const opening=minute<570?570:minute<780?780:0;
    if(!trading || !opening || active)return base;
    // Stagger across visitors without allowing a long idle backoff to cross the bell.
    const until=opening*60000-ms;
    return until<base ? Math.min(base,until+500+now.getMilliseconds()) : base;
  }
  return {valid,stamp,payload,metricCard,mount,refreshInterval,begin,researchSummary};
})();

function stockOrderTape(code) {
  const host=document.getElementById('stock-flow-tape'),link=document.getElementById('stock-flow-jump');
  if(!host||!link?.addEventListener||!/^[0-9]{6}\.(SH|SZ|BJ)$/.test(code))return;
  link.hidden=host.hidden=false;
  let near=null, started=false;
  function load(){
    if(started||document.hidden)return;
    started=true;
    near?.disconnect();
    document.removeEventListener('visibilitychange',resume);
    import('/asset/stock-flows.js?v=c04b689e6ea07022').then(m=>m.mount(host,code)).catch(()=>{
      const retry=document.createElement('button');
      retry.type='button';retry.textContent='重新读取';
      retry.onclick=()=>{started=false;load();};
      host.replaceChildren('暂时无法读取个股资金走势 ',retry);
    });
  }
  function resume(){
    if(document.hidden||started)return;
    if(!near||location.hash==='#stock-flow-tape')load();
    else{near.unobserve(host);near.observe(host);}
  }
  link.addEventListener('click',event=>{
    load();
    if(!host.scrollIntoView)return;
    event.preventDefault();
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
    host.scrollIntoView({block:'start',behavior:reduced?'auto':'smooth'});
    if(event.detail===0)host.focus({preventScroll:true});
  });
  document.addEventListener('visibilitychange',resume);
  if('IntersectionObserver' in window && location.hash!=='#stock-flow-tape'){
    near=new IntersectionObserver(entries=>{
      if(entries.some(entry=>entry.isIntersecting))load();
    },{rootMargin:'200px 0px'});
    near.observe(host);
  }else load();
}

if (typeof document!=='undefined' && (document.getElementById('asset-detail')||document.currentScript?.hasAttribute?.('data-asset-entry'))) {
  const query=new URLSearchParams(location.search);
  const type=query.get('type')||'',code=(query.get('code')||'').toUpperCase();
  const standalone=type==='stock'||type==='index';
  // Some issuers publish historical valuations without a standalone quote in
  // the market directory. Open these series directly, never a tracker price.
  const reference=type==='index'&&/^(?:[A-Z]\d{5}|\d{6})\.(?:CSI|CNI)$/.test(code);
  async function mountIssuer(force=false) {
    const get=id=>document.getElementById(id);
    const retry=get('research-retry'),host=get('val-profile'),source=code.endsWith('.CSI')?'中证指数公司':'国证指数';
    get('research').hidden=true;
    get('asset-meta').textContent='指数估值 '+code;
    get('asset-title').textContent=code;
    retry.hidden=true;retry.textContent='重新读取估值';
    retry.setAttribute('aria-describedby','val-profile');
    host.textContent='正在读取指数估值…';host.classList.add('val-detail');
    host.setAttribute('aria-label','指数历史估值');
    try{
      const V=window.GuanlanValuations,cycles=window.GuanlanCycles;
      const [row,render]=await Promise.all([V.read('/data/cycles/index/'+code+'.json?view=valuation',force),
        V.loadHistory(),cycles.valuationReader()]);
      const b=row?.daily_valuations?.benchmark;
      if(row?.kind!=='index'||row?.code!==code||b?.relation!=='issuer'||b.code+'.'+b.source!==code)throw Error('index identity');
      const metrics=cycles.dailyMetrics(row);
      if(!metrics.length)throw Error('empty index');
      get('asset-meta').textContent=source+' '+code+' 历史估值';
      get('asset-title').textContent=b.name;
      document.title=b.name+' 历史估值 | 观澜';
      const body=document.createElement('div'),chart=document.createElement('section');
      body.className='val-body';chart.className='val-valuation';body.append(chart);
      host.replaceChildren(body);
      render(chart,{kind:type,code,name:b.name,metrics,local:true},{range:'12'});
    }catch{
      host.textContent='暂时没有可读取的指数估值。';
      retry.hidden=false;retry.onclick=()=>mountIssuer(true);
    }
  }
  const mount=opening=>{
    if(reference)return mountIssuer();
    if (standalone) {
      RadarResearch.mount(type,code,true,null,opening);
      if(type==='stock')stockOrderTape(code);
    }
    else document.getElementById('research-status').textContent='标的类型无效，请从行情目录选择股票或指数。';
  };
  // On direct entry the async script may beat the header and the deferred chart.
  // Overlap the request with their download and keep only one render path.
  if (document.readyState==='loading'||document.readyState==='interactive'&&!window.AssetChart) {
    const opening=standalone&&!document.hidden?RadarResearch.begin(type,code):null;
    let started=false,summary;
    function preview(){
      if (started||!summary||document.hidden||document.readyState==='loading') return;
      RadarResearch.researchSummary(summary);
    }
    if (opening) {
      // Reuse the same valuation request when the chart scripts become ready.
      const url='/data/valuation-history/'+type+'/'+code+'.json';
      if (!window.GuanlanAssetRead && !window.GuanlanValuations && typeof AbortSignal!=='undefined' && AbortSignal.timeout) {
        window.GuanlanAssetRead={url,promise:fetch(url,{signal:AbortSignal.timeout(18000),priority:'high'})
          .catch(()=>null)};
      }
      opening.result.then(({data})=>{summary=data;preview();});
      document.addEventListener('readystatechange',preview);
    }
    function plotted(event){
      // All chart prerequisites precede the deferred plot. Other panels and
      // the assistant are independent and may arrive substantially later.
      if(event.target?.hasAttribute?.('data-asset-plot'))ready();
    }
    function ready(){
      if (started)return;
      started=true;
      document.removeEventListener('readystatechange',preview);
      document.removeEventListener('DOMContentLoaded',ready);
      document.removeEventListener('load',plotted,true);
      window.removeEventListener('load',ready);
      mount(opening);
    }
    document.addEventListener('load',plotted,true);
    document.addEventListener('DOMContentLoaded',ready);
    window.addEventListener('load',ready);
  } else mount(null);
}
