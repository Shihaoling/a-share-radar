/* Loaded together with the first visible valuation history, never for
   quote-only cards. The data, display formatters and selection belong to
   the parent reader so changing instruments cannot mix their views. */
'use strict';
window.GuanlanValuationHistory=({el,fmt,navFormat,isDividend,labels})=>{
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
  function historyChart(metric, points, interval) {
    const box=el('figure',null,'val-chart');
    interval.replaceChildren();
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
    let selected=points.length-1, pinned=false, anchor=null;
    const extrema=new Map();
    if(points.length>1){
      const sorted=[...values].sort((a,b)=>a-b),i=Math.floor(sorted.length/2);
      const median=sorted.length%2?sorted[i]:(sorted[i-1]+sorted[i])/2;
      for(const [label,v,idx] of [['区间最低',min,values.lastIndexOf(min)],['中位数',median,-1],['区间最高',max,values.lastIndexOf(max)]]){
        const cell=el('div'),heading=el('dt',label),num=el('dd',fmt(v,metric.unit,metric.key));
        cell.append(heading,num);
        if(idx>=0){
          const mark=el('button',label);
          mark.type='button';
          mark.setAttribute('aria-pressed','false');
          const at=points[idx].date;
          mark.setAttribute('aria-label','在图中定位'+label+'，'+at+'，'+num.textContent);
          mark.title='在图中定位 '+at;
          mark.addEventListener('click',()=>{
            anchor=anchor===mark?null:mark;
            pinned=false;
            for(const button of extrema.keys())button.setAttribute('aria-pressed',String(anchor===button));
            select(anchor?idx:points.length-1,!!anchor);
          });
          extrema.set(mark,idx);
          heading.replaceChildren(mark);
          num.append(el('small',at));
        }else num.append(el('small',points.length.toLocaleString('zh-CN')+' 期'));
        interval.append(cell);
      }
    }
    function restore(){
      if(!pinned)select(anchor?extrema.get(anchor):points.length-1,!!anchor);
    }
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
    plot.addEventListener('pointerleave',()=>{if(document.activeElement!==plot)restore();});
    plot.addEventListener('pointercancel',()=>{pinned=false;restore();});
    plot.addEventListener('focus',()=>select(selected,true));
    plot.addEventListener('blur',restore);
    plot.addEventListener('keydown',event=>{
      if(event.key==='Escape'&&anchor){anchor.click();return;}
      const destinations={ArrowLeft:selected-1,ArrowDown:selected-1,ArrowRight:selected+1,ArrowUp:selected+1,Home:0,End:points.length-1};
      if(!Object.hasOwn(destinations,event.key))return;
      event.preventDefault();
      select(Math.min(points.length-1,Math.max(0,destinations[event.key])),true);
    });
    select(selected,false);
    return box;
  }
  function historyControls(metric, container, view, bounds, reference) {
    const points=plotPoints(metric).filter(p=>Number.isFinite(p.value)&&/^\d{4}-\d{2}-\d{2}$/.test(p.date)
      && Number.isFinite(Date.parse(p.date))).sort((a,b)=>a.date.localeCompare(b.date));
    if(!points.length)return;
    const [first,last]=bounds;
    const group=el('div',null,'val-chart-periods'), dates=el('div',null,'val-chart-inputs');
    group.setAttribute('role','group');group.setAttribute('aria-label','估值历史区间');
    const graphic=el('div',null,'val-chart-content'), controls=el('div',null,'val-chart-controls');
    const interval=el('dl',null,'val-chart-stats');
    interval.setAttribute('aria-label','所选区间的有效观测');
    interval.setAttribute('aria-live','polite');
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
      if(reference)reference.hidden=view.citation!=='#'+metric.key+'/'+start.value+'/'+end.value;
      visible=points.filter(p=>p.date>=start.value&&p.date<=end.value);
      graphic.replaceChildren(historyChart(metric,visible,interval));
      const n=visible.filter(p=>p.estimated||p.anchor).length;
      summary.textContent=n?'估算 '+n+' 期'+(n<visible.length?' · '+(visible.find(p=>!p.estimated&&!p.anchor)?.origin||'原始')+' '+(visible.length-n)+' 期':''):'区间样本 · '+visible.length.toLocaleString('zh-CN')+' 期';
      listPoints();
    }
    controls.append(group,dates);container.append(controls,graphic,interval,sample);
    paint();
  }
  function citedReading(box,packet,rows,view){
    const hash=window.location?.hash||'';
    const link=/^#(issuer_pe_ttm|issuer_yield)\/(\d{4}-\d\d-\d\d)\/(\d{4}-\d\d-\d\d)$/.exec(hash);
    if(!link||!packet||!['index','sector'].includes(packet.kind))return;
    const [,key,from,to]=link;
    if(from>to||![from,to].every(d=>Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d))return;
    const series=rows.find(m=>m.key===key);
    const points=series&&plotPoints(series);
    const end=points?.find(p=>p.date===to);
    if(!end||!points.some(p=>p.date===from)){
      box.append(el('p','引用日期或发布口径暂不可用，下方为可查的估值。','val-muted'));
      return;
    }
    const show=view.citation!==hash;
    if(show)Object.assign(view,{citation:hash,chosen:key,range:'custom',start:from,end:to});
    else if(view.chosen!==key||view.range!=='custom'||view.start!==from||view.end!==to)return;
    const note=el('aside',null,'val-reference');
    const reading=fmt(end.value,series.unit,key);
    note.append(el('span','引用区间 · '+from+' 至 '+to),el('strong',series.label+'　'+reading+(end.estimated?' · 估算':'')));
    box.append(note);
    if(show&&window.scrollY<4)requestAnimationFrame(()=>{
      if(note.isConnected&&window.scrollY<4&&window.location.hash===hash)
        note.scrollIntoView({block:'start',behavior:'instant'});
    });
    return note;
  }
  function renderHistory(box,packet,view) {
    const all=packet?.metrics||[], rows=all.filter(x=>Number.isFinite(x.value)||x.points?.some(p=>Number.isFinite(p.value)));
    box.replaceChildren(el('h3','估值与历史比较'));
    const reference=citedReading(box,packet,rows,view);
    const tiles=new Map();
    let headline;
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
        const tile=el('div'),label=m?.label||title,dt=el('dt',label);
        if(m&&rows.includes(m)){
          if(title==='市盈率')headline=m;
          const button=el('button',label,'val-show-series');
          button.type='button';
          button.setAttribute('aria-label','查看'+label+'历史');
          button.addEventListener('click',()=>choose(m.key));
          dt.replaceChildren(button);
          tiles.set(m.key,button);
        }
        tile.append(dt,el('dd',Number.isFinite(m?.value)?fmt(m.value,m.unit,m.key):'—'));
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
    for(const row of rows){
      const other=rows.some(m=>m.key==='issuer_pe_ttm')&&row.key==='pe_ttm';
      const opt=el('option',other?'行情日线 · PE TTM':row.label||labels[row.key]||row.key);
      opt.value=row.key;select.append(opt);
    }
    // A late issuer series may be the same day's headline with a different
    // basis. Synchronize the default, but preserve an explicit selection.
    const selected=rows.find(r=>r.key===view.chosen);
    const issuer=headline&&['issuer_pe_ttm','benchmark_issuer_pe_ttm'].includes(headline.key)&&Number.isFinite(headline.value);
    const fallback=rows.find(r=>r.key===view.metric)||rows.find(r=>Number.isFinite(r.value))||rows[0];
    select.value=(selected||(issuer?headline:fallback)).key;
    const historyDates=rows.flatMap(m=>plotPoints(m).map(p=>p.date)).filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(d)).sort();
    const bounds=[historyDates[0],historyDates.at(-1)];
    const values=el('div',null,'val-series'); box.append(select,values);
    if(window.GuanlanCycles&&packet.kind&&packet.code) {
      const trigger=window.GuanlanCycles.button(()=>({
        kind:packet.kind,code:packet.code,name:packet.name||packet.directory?.name,metric:select.value,
        requestedLabel:select.selectedOptions[0]?.textContent,metrics:rows,local:packet.local===true,
        navUnit:rows.find(m=>m.key==='unit_nav')?.unit||'披露币种/份'
      }),'历史区间');
      select.after(trigger);
    }
    function paint(){
      const m=rows.find(x=>x.key===select.value)||rows[0];
      view.metric=m.key;
      for(const [key,button] of tiles)button.setAttribute('aria-pressed',String(key===m.key));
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
      if(reference)reference.hidden=true;
      historyControls(m,values,view,bounds,reference);
      const notes=el('p',[m.basis,m.chartOnly?'':packet.sampling].filter(Boolean).join('。').replace(/。。+/g,'。'),'val-muted');
      values.append(notes);
      const sourceUrl=m.source_url||packet.source_url;
      if(typeof sourceUrl==='string'&&sourceUrl.startsWith('https://')){
        const source=el('a','数据来源 ↗');source.href=sourceUrl;source.target='_blank';source.rel='noopener noreferrer';values.append(source);
      }
    }
    function choose(key){
      view.chosen=key;
      select.value=key;
      if(view.metric!==key)paint();
    }
    select.addEventListener('change',()=>choose(select.value));paint();
  }
  return renderHistory;
};
