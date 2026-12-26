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
  function read(url) {
    let entry=store.get(url);
    if (!entry || Date.now()>entry.expires) {
      const promise=fetch(url,{credentials:'same-origin',signal:AbortSignal.timeout(18000)})
        .then(r=>{if(!r.ok)throw Error('读取失败');return r.json();});
      entry={promise,value:entry?.value,expires:Date.now()+(url.endsWith('etf-liquidity.json')||url.endsWith('.HK.json')?27500:180000)};store.set(url,entry);
      // Render resolved liquidity immediately when a live list replaces its rows.
      promise.then(value=>{if(url.endsWith('liquidity.json'))entry.value=value;},
        ()=>{if(store.get(url)===entry)entry.expires=Date.now()+5000;});
    }
    return entry.promise;
  }
  function detail(kind,code) {
    if(!['fund','index','stock','sector'].includes(kind)||!/^(?:[0-9]{5,6}R?\.[A-Z]{2}|HSI|HKTECH|HKAH|SPX|DJI|IXIC)$/.test(code)) return Promise.resolve(null);
    if(kind==='fund') {
      if(!/^[0-9]{6}\.(OF|SZ|SH)$/.test(code))return Promise.resolve(null);
      const shard=from=>read('/data/fund-valuations/'+code.slice(from,6)+'.json').then(p=>p.items?.[code]);
      // Older publishers and a rolling upgrade may only have the larger partition.
      const cache=window.GuanlanFundCache;
      const request=shard(3).catch(()=>null).then(item=>{
        if(item?.kind==='fund'&&item.code===code)return item;
        return leaving || cache?.leaving?.() ? null : shard(4);
      });
      return cache?.inFlight ? cache.inFlight(request) : request;
    }
    return read('/data/valuation-history/'+kind+'/'+code+'.json');
  }
  async function daily(kind,code){
    if(!window.GuanlanCycles?.valuationReader||
       !(kind==='fund'&&/^\d{6}\.(?:SH|SZ|OF)$/.test(code)||
         ['sector','index'].includes(kind)&&/^(?:000\d{3}\.SH|399\d{3}\.SZ)$/.test(code)))return null;
    try{
      const [row]=await Promise.all([read('/data/cycles/'+kind+'/'+code+'.json?view=valuation'),window.GuanlanCycles.valuationReader()]);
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
  function flowLine(kind,raw,quote,visibleDay,bar,compact=false){
    const code=codeOf(raw), node=el('small',null,'val-inline-flow');
    const cash=kind==='fund'&&code.endsWith('.OF');
    const datedIndex=kind==='index'&&Boolean(visibleDay);
    const reported=datedIndex&&['HKTECH','HSI','HKAH'].includes(code)&&bar?.complete===true&&
       bar.date===visibleDay&&Number.isFinite(bar.index_amount)&&bar.index_amount>0;
    const full='/data/'+(kind==='fund'?'fund-valuations':'valuation-history')+'/liquidity.json';
    const url=kind==='index'?'/data/index-liquidity.json':kind==='sector'?'/data/workspace-liquidity.json':full;
    const cached=store.get(url)?.value?.items?.[kind+':'+code]||{};
    // A cancelled read on navigation is not an absent index/sector file.
    const close=read(url).catch(()=>url!==full&&!leaving&&!window.GuanlanLeaving?.()?read(full):null)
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
      const sample=Number.isInteger(m.sample_count)&&m.sample_count<m.total_count?' · '+m.sample_count+'/'+m.total_count+' 只':'';
      const text=m.turnover_basis?label+'（'+m.turnover_basis+'）':sample?'样本'+label:label;
      const stamp=now?m.as_of.slice(5,16).replace('T',' '):m.as_of.slice(5,10);
      const sameClose=kind==='index'&&visibleDay&&visibleDay===m.as_of&&(!now||reported);
      // Keep both the estimate coverage and its timestamp on the small card.
      // The day can be elided only when it matches the dated quote beside it.
      const brief=compact&&m.turnover_basis?.match(/^成分估算\s*·\s*(\d+\/\d+)\s*只$/);
      const time=compact&&now&&m.as_of.slice(0,10)===(visibleDay||quote?.quote_date)?stamp.slice(-5):stamp;
      const prefix=brief?'估算 '+brief[1]:text;
      const amount=fmt(m.value,m.unit,m.key)+sample;
      const when=sameClose?'':' · '+time;
      if(compact)node.replaceChildren(el('span',prefix),' ',el('span',amount),when?el('span',when):'');
      else node.textContent=prefix+' '+amount+when;
      node.title=(m.label||text)+' '+fmt(m.value,m.unit,m.key)+sample+' · '+m.as_of;
    }
    if(kind==='fund'&&!cash){
      node.dataset.etfFlow=code;
      const liveUrl='/data/etf-liquidity.json';
      const lastLive=()=>store.get(liveUrl)?.value?.items?.[code];
      paint(cached,lastLive());
      node.refreshEtfFlow=async()=>{const [daily,live]=await Promise.all([close,read(liveUrl).catch(()=>store.get(liveUrl)?.value||{})]);paint(daily,live.items?.[code]);};
      close.then(daily=>paint(daily,lastLive()));void node.refreshEtfFlow();
    }else{
      const live={}, at=quote?.turnover_at||quote?.quote_timestamp,turnover_basis=quote?.turnover_basis;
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
  setInterval(refreshListedEtfs,30000);
  document.addEventListener('visibilitychange',refreshListedEtfs);
  const ranges=[['1','近1月'],['3','近3月'],['6','近半年'],['12','近1年'],['36','近3年'],['60','近5年'],['120','近10年'],['all','全部']];
  const isoDay=date=>date.toISOString().slice(0,10);
  function monthsBefore(day,months) {
    const date=new Date(day+'T00:00:00Z'), dayOfMonth=date.getUTCDate();
    date.setUTCDate(1);
    date.setUTCMonth(date.getUTCMonth()-months);
    const lastDay=new Date(Date.UTC(date.getUTCFullYear(),date.getUTCMonth()+1,0)).getUTCDate();
    date.setUTCDate(Math.min(dayOfMonth,lastDay));
    return isoDay(date);
  }
  function chartValue(value,unit,key) {
    if(isDividend(key))return fmt(value,unit,key);
    if(!['倍','%'].includes(unit))return fmt(value,unit);
    return value.toLocaleString('zh-CN',{maximumFractionDigits:4})+' '+unit;
  }
  const plotPoints=m=>window.GuanlanCycles?.plotPoints?.(m)||m.points||[];
  function historyChart(metric, points) {
    const box=el('figure',null,'val-chart');
    if(!points.length){
      box.append(el('figcaption','所选区间暂无有效观测','val-muted'));
      return box;
    }
    const stamp=points.map(p=>Date.parse(p.date));
    const first=stamp[0], last=stamp.at(-1);
    const values=points.map(p=>p.value), min=Math.min(...values),max=Math.max(...values);
    const pad=(max-min)*.12||Math.abs(max)*.03||.01, lo=min-pad,hi=max+pad;
    const width=800,height=190,inset=7;
    const x=i=>first===last?width/2:inset+(stamp[i]-first)/(last-first)*(width-2*inset);
    const y=v=>inset+(hi-v)/(hi-lo)*(height-2*inset);
    const ns='http://www.w3.org/2000/svg';
    function draw(tag,attrs) {
      const node=document.createElementNS(ns,tag);
      for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);
      return node;
    }
    const svg=draw('svg',{viewBox:'0 0 '+width+' '+height,preserveAspectRatio:'none','aria-hidden':'true'});
    const yTicks=[hi,(hi+lo)/2,lo];
    for(const value of yTicks)svg.append(draw('line',{x1:0,x2:width,y1:y(value),y2:y(value),class:'val-chart-grid'}));
    const line='M'+points.map((p,i)=>x(i).toFixed(2)+' '+y(p.value).toFixed(2)).join(' L');
    if(points.length>1){
      svg.append(draw('path',{d:line+' L'+x(points.length-1)+' '+height+' L'+x(0)+' '+height+' Z',class:'val-chart-area'}));
      svg.append(draw('path',{d:line,class:'val-chart-line'}));
    }
    const guide=draw('line',{y1:0,y2:height,class:'val-chart-guide'});
    const marker=draw('circle',{r:4.2,class:'val-chart-marker'});
    svg.append(guide,marker);
    const plot=el('div',null,'val-chart-plot');
    plot.tabIndex=0;
    plot.setAttribute('role','slider');
    plot.setAttribute('aria-label',(metric.label||metric.key)+'历史读数，方向键切换观测日期');
    plot.setAttribute('aria-valuemin',1);
    plot.setAttribute('aria-valuemax',points.length);
    plot.append(svg);
    const day=el('time'), value=el('strong'), detail=el('span',null,'val-muted');
    const readout=el('div',null,'val-chart-readout');
    readout.append(day,value,detail,el('span',points.length.toLocaleString('zh-CN')+' 个有效观测','val-chart-count'));
    const grid=el('div',null,'val-chart-frame'), axis=el('div',null,'val-chart-y'),dates=el('div',null,'val-chart-dates');
    axis.setAttribute('aria-hidden','true');
    yTicks.forEach(v=>axis.append(el('span',chartValue(v,metric.unit))));
    dates.setAttribute('aria-hidden','true');
    dates.append(el('span',points[0].date));
    if(points.length>25)dates.append(el('span',isoDay(new Date(first+(last-first)/2))));
    if(points.length>1)dates.append(el('span',points.at(-1).date));
    grid.append(plot,axis,dates);box.append(readout,grid);
    let selected=points.length-1, pinned=false;
    function select(i,active) {
      selected=i;
      const p=points[i], label=chartValue(p.value,metric.unit,metric.key);
      day.dateTime=day.textContent=p.date;
      value.textContent=label;
      detail.textContent=p.sourceNote?p.sourceNote:p.origin?p.origin:Number.isFinite(p.weight_coverage_pct)?'权重覆盖 '+fmt(p.weight_coverage_pct,'%'):
        Number.isInteger(p.sample_count)?'成分样本 '+p.sample_count+' 只':'';
      guide.setAttribute('x1',x(i));guide.setAttribute('x2',x(i));
      guide.setAttribute('visibility',active?'visible':'hidden');
      marker.setAttribute('cx',x(i));marker.setAttribute('cy',y(p.value));
      plot.setAttribute('aria-valuenow',i+1);
      plot.setAttribute('aria-valuetext',[p.date,label,detail.textContent].filter(Boolean).join('，'));
    }
    function seek(event) {
      if(event.pointerType==='touch'&&event.isPrimary===false)return;
      const rect=svg.getBoundingClientRect();
      if(!rect.width)return;
      const at=first+(last-first)*Math.max(0,Math.min(1,((event.clientX-rect.left)*width/rect.width-inset)/(width-2*inset)));
      let lo=0,hi=stamp.length-1;
      while(lo<hi){const mid=(lo+hi)>>1;if(stamp[mid]<at)lo=mid+1;else hi=mid;}
      if(lo>0&&at-stamp[lo-1]<=stamp[lo]-at)lo--;
      select(lo,true);
    }
    plot.addEventListener('pointermove',seek);
    plot.addEventListener('pointerdown',event=>{pinned=event.pointerType==='touch';seek(event);});
    plot.addEventListener('pointerleave',()=>{if(!pinned&&document.activeElement!==plot)select(points.length-1,false);});
    plot.addEventListener('focus',()=>select(selected,true));
    plot.addEventListener('blur',()=>{if(!pinned)select(points.length-1,false);});
    plot.addEventListener('keydown',event=>{
      const destinations={ArrowLeft:selected-1,ArrowDown:selected-1,ArrowRight:selected+1,ArrowUp:selected+1,Home:0,End:points.length-1};
      if(!Object.hasOwn(destinations,event.key))return;
      event.preventDefault();
      select(Math.min(points.length-1,Math.max(0,destinations[event.key])),true);
    });
    select(selected,false);
    return box;
  }
  function historyControls(metric, container, view, bounds) {
    const points=plotPoints(metric).filter(p=>Number.isFinite(p.value)&&/^\d{4}-\d{2}-\d{2}$/.test(p.date)
      && Number.isFinite(Date.parse(p.date))).sort((a,b)=>a.date.localeCompare(b.date));
    if(!points.length)return;
    const [first,last]=bounds;
    const group=el('div',null,'val-chart-periods'), dates=el('div',null,'val-chart-inputs');
    group.setAttribute('role','group');group.setAttribute('aria-label','估值历史区间');
    const graphic=el('div',null,'val-chart-content'), controls=el('div',null,'val-chart-controls');
    const start=el('input'),end=el('input');
    const inputs=[[start,'起始日期'],[end,'结束日期']];
    for(const [field,label] of inputs){
      field.type='date';field.min=first;field.max=last;
      const tag=el('label',label);tag.append(field);dates.append(tag);
    }
    const sample=el('details',null,'val-chart-samples'), summary=el('summary'),list=el('ul');
    list.dataset.listScroll='';
    sample.append(summary,list);
    let visible=[];
    function listPoints(){
      if(!sample.open)return;
      const recent=visible.slice(-60).reverse();
      list.replaceChildren(...recent.map(p=>el('li',p.date+'　'+chartValue(p.value,metric.unit,metric.key)+(p.origin?' · '+p.origin:''))));
      if(visible.length>recent.length)list.append(el('li','图上可查看更早日期，或缩短所选区间。','val-muted'));
    }
    const buttons=ranges.map(([key,label])=>{
      const button=el('button',label);
      button.type='button';
      button.addEventListener('click',()=>{view.range=key;paint();});
      group.append(button);
      return [key,button];
    });
    for(const [field] of inputs)field.addEventListener('change',()=>{
      view.range='custom';view.start=start.value||first;view.end=end.value||last;
      if(view.start>view.end){
        if(field===start)view.end=view.start;else view.start=view.end;
      }
      paint();
    });
    sample.addEventListener('toggle',listPoints);
    function paint(){
      const requestedStart=view.range==='custom'?view.start:view.range==='all'?first:monthsBefore(last,Number(view.range));
      const requestedEnd=view.range==='custom'?view.end:last;
      start.value=requestedStart<first?first:requestedStart>last?last:requestedStart;
      end.value=requestedEnd<first?first:requestedEnd>last?last:requestedEnd;
      for(const [key,button] of buttons)button.setAttribute('aria-pressed',String(key===view.range));
      visible=points.filter(p=>p.date>=start.value&&p.date<=end.value);
      graphic.replaceChildren(historyChart(metric,visible));
      const n=visible.filter(p=>p.estimated||p.anchor).length;
      summary.textContent=n?'估算 '+n+' 期'+(n<visible.length?' · '+(visible.find(p=>!p.estimated&&!p.anchor)?.origin||'原始')+' '+(visible.length-n)+' 期':''):'区间样本 · '+visible.length.toLocaleString('zh-CN')+' 期';
      listPoints();
    }
    controls.append(group,dates);container.append(controls,graphic,sample);
    paint();
  }
  function renderHistory(box,packet,view) {
    const all=packet?.metrics||[], rows=all.filter(x=>Number.isFinite(x.value)||x.points?.some(p=>Number.isFinite(p.value)));
    box.replaceChildren(el('h3','估值与历史比较'));
    if(packet && ['index','sector','fund'].includes(packet.kind)){
      const pair=el('dl',null,'val-flow-grid val-basics');
      const groups=[
        ['市盈率',['benchmark_issuer_pe_ttm','issuer_pe_ttm','pe_ttm','pe','sample_pe_ttm','holding_pe_ttm','benchmark_pe_ttm','benchmark_pe','benchmark_sample_pe_ttm']],
        ['股息率',['benchmark_issuer_yield','issuer_yield','disclosed_yield','weighted_dv_ttm','sample_dv_ttm','dv_ttm','holding_dv_ttm','benchmark_disclosed_yield','benchmark_dv_ttm','partial_dv_ttm']]
      ];
      for(const [title,keys] of groups){
        const matching=keys.map(k=>all.find(m=>m.key===k)).filter(Boolean);
        const m=matching.filter(x=>Number.isFinite(x.value)).sort((a,b)=>
          (b.as_of||'').localeCompare(a.as_of||'')||Number(!!a.estimated)-Number(!!b.estimated))[0]||matching[0];
        const tile=el('div');tile.append(el('dt',m?.label||title),el('dd',Number.isFinite(m?.value)?fmt(m.value,m.unit,m.key):'—'));
        const missing=packet.kind==='fund'?'暂无适用的股票持仓或跟踪指数估值':'暂无可核实数据';
        tile.append(el('small',Number.isFinite(m?.value)?m.as_of+(m.estimated?' · 估算':''):(m?.missing_reason||missing)));
        if(m?.key==='partial_dv_ttm'&&Number.isFinite(m.value)){
          tile.append(el('small',m.sample_count+'/'+m.total_count+' 只 · 占已知市值 '+fmt(m.known_cap_coverage_pct,'%')));
        }
        if(m?.basis)tile.title=m.basis;
        pair.append(tile);
      }
      box.append(pair);
    }
    if(!rows.length) {
      box.append(el('p',packet?.missing_reason||'尚无可核实的估值记录。','val-muted'));return;
    }
    const select=el('select');select.setAttribute('aria-label','历史比较指标');
    for(const row of rows){const opt=el('option',row.label||labels[row.key]||row.key);opt.value=row.key;select.append(opt);}
    select.value=rows.some(r=>r.key===view.metric)?view.metric:(rows.find(r=>Number.isFinite(r.value))||rows[0]).key;
    const historyDates=rows.flatMap(m=>plotPoints(m).map(p=>p.date)).filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
    const bounds=[historyDates[0],historyDates.at(-1)];
    const values=el('div',null,'val-series'); box.append(select,values);
    if(window.GuanlanCycles&&packet.kind&&packet.code) {
      const trigger=window.GuanlanCycles.button(()=>({
        kind:packet.kind,code:packet.code,name:packet.name||packet.directory?.name,metric:select.value,
        requestedLabel:select.selectedOptions[0]?.textContent,metrics:rows,
        navUnit:rows.find(m=>m.key==='unit_nav')?.unit||'披露币种/份'
      }),'历史区间');
      select.after(trigger);
    }
    function paint(){
      const m=rows.find(x=>x.key===select.value)||rows[0];
      view.metric=m.key;
      values.replaceChildren(el('strong',Number.isFinite(m.value)?fmt(m.value,m.unit,m.key):'当期暂无值','val-value'),el('span',m.quote_at?m.quote_at.slice(0,19).replace('T',' '):(m.as_of||'')+(m.estimated?' · 估算':''),'val-muted'));
      if(!Number.isFinite(m.value)&&m.missing_reason)values.append(el('small',m.missing_reason,'val-muted'));
      if(Number.isFinite(m.percentile)){
        const rank=el('span','历史分位 '+fmt(m.percentile,'%'),'val-percent');
        if(packet.sampling)rank.title=packet.sampling;
        values.append(rank);
      }
      const prior=(m.points||[]).filter(p=>p.date<m.as_of&&Number.isFinite(p.value)&&
        (m.key!=='pb'||p.value>0)).map(p=>p.value).sort((a,b)=>a-b);
      if(prior.length&&Number.isFinite(m.percentile)){
        const i=Math.floor(prior.length/2), median=m.median??(prior.length%2?prior[i]:(prior[i-1]+prior[i])/2);
        const lower=m.minimum??prior[0], minimum=typeof m.unit==='string'&&m.unit.endsWith('/份')?navFormat.format(lower):isDividend(m.key)?lower.toFixed(4):fmt(lower);
        values.append(el('small','历史中位数 '+fmt(median,m.unit,m.key)+' · 区间 '+minimum+'–'+fmt(m.maximum??prior.at(-1),m.unit,m.key),'val-range'));
      }
      historyControls(m,values,view,bounds);
      const notes=el('p',[m.basis,m.chartOnly?'':packet.sampling].filter(Boolean).join('。').replace(/。。+/g,'。'),'val-muted');
      values.append(notes);
      const sourceUrl=m.source_url||packet.source_url;
      if(typeof sourceUrl==='string'&&sourceUrl.startsWith('https://')){
        const source=el('a','数据来源 ↗');source.href=sourceUrl;source.target='_blank';source.rel='noopener noreferrer';values.append(source);
      }
    }
    select.addEventListener('change',paint);paint();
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
      if(info.basis||info.source)item.title=[info.source,info.basis].filter(Boolean).join(' · ');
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
      if(s)void refreshCapital(host,s,s.kind,s.code);
    });
  }
  setInterval(refreshVisibleCapital,60000);
  document.addEventListener('visibilitychange',refreshVisibleCapital);
  function mount(host,kind,raw,name,live) {
    if(window.GuanlanGesture?.hold(host,()=>mount(host,kind,raw,name,live)))return;
    if(!host)return;
    const code=codeOf(raw), id=kind+':'+code;
    let s=mounted.get(host);
    if(s?.id!==id) {
      const head=el('header',null,'val-heading'), chart=el('section',null,'val-valuation'), flow=el('section'), body=el('div',null,'val-body');
      const link=el('a','估值筛选 ↗');link.href='/valuations/';
      head.append(el('h2','标的研究'),link);
      const star=window.GuanlanFavorites?.button(kind,code,name||code);if(star)head.append(star);
      const capital=el('section',null,'val-capital');
      capital.append(el('h3','资金流向'),el('p','正在读取资金流…','val-muted'));
      body.append(chart,flow,capital);host.replaceChildren(head,body);host.classList.add('val-detail');host.dataset.capitalHost='';
      chart.append(el('p','正在读取估值…','val-muted'));
      s={id,kind,code,chart,flow,head,capital,capitalNext:0,capitalData:[],lastName:name,live,loaded:0,historyView:{range:'12'}};mounted.set(host,s);
    } else if(name&&name!==s.lastName) {
      const star=window.GuanlanFavorites?.button(kind,code,name), old=s.head.querySelector('[data-favorite-key]');
      if(star&&old)old.replaceWith(star);s.lastName=name;
    }
    void refreshCapital(host,s,kind,code);
    if(live)s.live=live;
    const sig=JSON.stringify(s.live||{});
    if(sig!==s.liveSig){s.liveSig=sig;renderLiquidity(s.flow,s.packet,s.live,kind,code);}
    if(s.loading||Date.now()<s.loaded)return;
    s.loading=true;
    const extension=daily(kind,code);
    detail(kind,code).then(packet=>{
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
      const selected=s.historyView.metric;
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
          if(!s.enriched&&selected===s.historyView.metric&&expanded.metrics[0]?.key.startsWith('benchmark_issuer_'))
            s.historyView.metric=expanded.metrics[0].key;
          s.enriched=true;
          renderHistory(s.chart,expanded,s.historyView);
        }
        attach();
      }).catch(()=>{});

    }).catch(()=>{
      if(mounted.get(host)!==s)return;
      const msg=el('p','估值资料暂未取得。','val-muted'), retry=el('button','重新读取');retry.type='button';
      retry.onclick=()=>{s.loaded=0;mount(host,kind,code,name);};
      if(!s.packet)s.chart.replaceChildren(el('h3','估值与历史比较'),msg,retry);
      s.loaded=Date.now()+12000;
    }).finally(()=>{s.loading=false;});
  }
  return {mount,detail,daily,fundCard,fmt,flowLine,inCnMarketHours,labels,read,codeOf};
})();
