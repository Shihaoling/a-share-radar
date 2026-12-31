// Loaded only when the reader opens the assistant. All text passes through
// textContent or the host's safe numbered-reference renderer.
const NS='http://www.w3.org/2000/svg';
const numeric=Number.isFinite;
const stamp=d=>typeof d==='string' && /^20\d\d-\d\d-\d\d$/.test(d);
let serial=0;

function svg(tag,props={}){
  const item=document.createElementNS(NS,tag);
  for(const [key,value] of Object.entries(props))item.setAttribute(key,String(value));
  return item;
}

function valid(c,limit=420){
  if(typeof c?.name!=='string'||typeof c.metric!=='string')return false;
  if(c.problem)return typeof c.problem==='string';
  if(!Number.isInteger(c.ref)||typeof c.unit!=='string')return false;
  if(c.amounts)return Array.isArray(c.amounts)&&c.amounts.length>0&&c.amounts.length<=12&&
    c.amounts.every(r=>Array.isArray(r)&&typeof r[0]==='string'&&numeric(r[1]));
  const p=c.points;
  return Array.isArray(p)&&p.length>0&&p.length<=limit&&numeric(c.mean)&&
    p.every((r,i)=>Array.isArray(r)&&stamp(r[0])&&(!i||r[0]>p[i-1][0])&&
      (numeric(r[1])||r[1]===null)&&(!r[2]||r[2]===1))&&numeric(p[0][1])&&numeric(p.at(-1)[1]);
}

function dailyLine(c){
  // Releases before full daily series understand only the compact preview.
  // Keep that preview usable even if the extra rows cannot be verified.
  const extra=c.other_days;
  if(!c.sampled||c.bars||!c.points||!Array.isArray(extra)||!extra.length||
      c.points.length+extra.length>1500||extra.some(p=>!Array.isArray(p)||!stamp(p[0])))return c;
  const points=c.points.concat(extra).sort((a,b)=>a[0]<b[0]?-1:a[0]>b[0]?1:0);
  const full={...c,points,sampled:false};
  if(points[0]!==c.points[0]||points.at(-1)!==c.points.at(-1)||!valid(full,1500)||
     points.filter(p=>numeric(p[1])).length!==c.observed)return c;
  return full;
}

function format(c,n,signed=false){
  const places=c.metric.includes('净值')?4:Math.abs(n)>0&&Math.abs(n)<0.01?4:2;
  return (signed&&n>0?'+':'')+n.toLocaleString('zh-CN',{minimumFractionDigits:places,maximumFractionDigits:places});
}

function chart(node,c,readout,axis){
  const points=c.points, last=points.length-1;
  const shell=node('div','av-plot');
  const long=last>=420&&!c.bars;
  const width=320, height=long?128:82;
  const drawing=svg('svg',{viewBox:'0 0 320 '+height,preserveAspectRatio:'none','aria-hidden':true});
  const values=points.map(p=>p[1]).filter(numeric);
  if(c.bars)values.push(0);
  const floor=Math.min(...values), ceiling=Math.max(...values);
  const x=i=>4+312*i/last;
  const y=v=>ceiling===floor?height/2:height-7-(v-floor)*(height-14)/(ceiling-floor);
  const xy=(i,v)=>x(i).toFixed(2)+' '+y(v).toFixed(2);
  const baseline=y(c.bars?0:c.prior_mean??c.mean);
  if(long){
    shell.classList.add('av-long');
    const scale=node('div','av-scale');
    scale.setAttribute('aria-hidden','true');
    const tick=v=>{
      const exact=format(c,v);
      const short=exact.length<=6?exact:v.toLocaleString('zh-CN',{notation:'compact',maximumSignificantDigits:3});
      const label=node('span','',short.length<=6?short:v.toExponential(1));
      label.style.top=100*y(v)/height+'%';
      scale.append(label);
    };
    if(ceiling!==floor){
      tick(ceiling);tick(floor);
      if(baseline>30&&baseline<height-30)tick(c.mean);
    }else tick(c.mean);
    shell.append(scale);
    axis.classList.add('av-years');
    let previous=0;
    for(let j=1;j<=last;j++){
      const year=points[j][0].slice(0,4);
      if(points[j-1][0].startsWith(year))continue;
      const left=x(j)/width;
      drawing.append(svg('line',{x1:x(j),x2:x(j),y1:5,y2:height-2,class:'av-year'}));
      if(left<.32||left>.68||left-previous<.2)continue;
      const label=node('span','av-year-label',year);
      label.style.left=100*left+'%';
      axis.append(label);
      previous=left;
    }
  }
  drawing.append(svg('line',{x1:4,x2:width-4,y1:baseline,y2:baseline,class:'av-axis'}));
  if(c.bars){
    const band=Math.max(.7,Math.min(20,235/last));
    points.forEach(([,v],i)=>{
      if(numeric(v))drawing.append(svg('rect',{x:x(i)-band/2,y:Math.min(baseline,y(v)),
        width:band,height:Math.max(Math.abs(baseline-y(v)),.8),rx:Math.min(1.4,band/4),class:v>0?'av-plus':v<0?'av-minus':'av-flat'}));
    });
  }else{
    const id='av-fill-'+(++serial);
    const gradient=svg('linearGradient',{id,x1:'0%',x2:'0%',y1:'0%',y2:'100%'});
    for(const [offset,opacity] of [['0%',.23],['100%',.018]])
      gradient.append(svg('stop',{offset,'stop-color':'currentColor','stop-opacity':opacity}));
    const defs=svg('defs');
    defs.append(gradient);
    const path=points.map(([,v],i)=>numeric(v)?xy(i,v):'').filter(Boolean).join(' L');
    // Missing dates are never drawn as zero. The cursor reports the gap.
    drawing.prepend(defs,svg('path',{d:'M'+path+' L316 '+height+' L4 '+height+' Z',fill:'url(#'+id+')'}));
    drawing.append(svg('path',{d:'M'+path,fill:'none',class:'av-line','vector-effect':'non-scaling-stroke'}));
  }
  const rule=svg('line',{y1:0,y2:height,class:'av-rule',opacity:0});
  const dot=svg('circle',{r:3.4,class:'av-dot'});
  drawing.append(rule,dot);
  shell.append(drawing);
  shell.tabIndex=0;
  shell.setAttribute('role','slider');
  shell.setAttribute('aria-label',c.name+' '+c.metric+'，用左右键查看各日期');
  shell.setAttribute('aria-valuemin','0');
  shell.setAttribute('aria-valuemax',String(last));
  const selected=c.pin?points.findIndex(p=>p[0]===c.pin&&numeric(p[1])):-1;
  const rest=()=>move(selected<0?last:selected,selected>=0);
  let index=last;
  function move(i,focus=true){
    index=i;
    const [day,v,est]=points[i];
    const value=numeric(v)?format(c,v,c.bars)+c.unit:'未采集到数据';
    const label=day+(est?' 估算':'');
    rule.setAttribute('opacity',focus?1:0);
    rule.setAttribute('x1',x(i));rule.setAttribute('x2',x(i));
    dot.setAttribute('cx',x(i));dot.setAttribute('cy',numeric(v)?y(v):0);
    dot.setAttribute('opacity',numeric(v)?1:0);
    readout(label,value,v,focus,i);
    shell.setAttribute('aria-valuenow',String(i));
    shell.setAttribute('aria-valuetext',label+' '+value);
  }
  function point(e){
    const rect=shell.getBoundingClientRect();
    const i=Math.round(((e.clientX-rect.left)*width/rect.width-4)*last/312);
    if(numeric(i))move(Math.max(0,Math.min(last,i)));
  }
  shell.addEventListener('pointerdown',e=>{
    if(e.isPrimary===false)return;
    if(e.pointerType==='touch')shell.setPointerCapture(e.pointerId);
    point(e);
  });
  shell.addEventListener('pointermove',e=>{if(e.isPrimary!==false)point(e);});
  shell.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')rest();});
  shell.addEventListener('pointercancel',()=>rest());
  shell.addEventListener('blur',()=>rest());
  shell.addEventListener('keydown',e=>{
    const next={ArrowRight:index+1,ArrowLeft:index-1,Home:0,End:last,PageUp:index+10,PageDown:index-10}[e.key];
    if(numeric(next)){e.preventDefault();move(Math.min(last,Math.max(0,next)));}
  });
  rest();
  return shell;
}

function barList(node,c){
  const distribution=c.metric==='单次分红率'&&c.unit==='%'&&c.amounts.every(([d,v])=>stamp(d)&&v>=0);
  const counts=['条','家','次','篇','只','份'].includes(c.unit)&&c.amounts.every(([,v])=>Number.isSafeInteger(v)&&v>=0);
  const positiveScale=distribution||counts;
  const group=node('div',positiveScale?'av-bars av-distributions':'av-bars');
  const max=Math.max(1e-10,...c.amounts.map(([,v])=>Math.abs(v)));
  for(const [label,v] of c.amounts){
    const row=node('div','av-bar-row');
    const track=node('span','av-track');
    const fill=node('span',positiveScale?'av-rate':v>0?'av-plus':v<0?'av-minus':'av-flat');
    fill.style.width=((positiveScale?100:50)*Math.abs(v)/max)+'%';
    fill.style[v<0?'right':'left']=positiveScale?'0%':'50%';
    track.append(fill);
    const value=counts?v.toLocaleString('zh-CN'):distribution?(v>0&&v<.005?'<0.01%':format(c,v)+'%'):format(c,v,true);
    row.append(node('span','',label),track,node('b','',value));
    group.append(row);
  }
  return group;
}

function compare(node,charts,cards){
  const start=charts[0];
  if(charts.length<2||!start?.points||start.bars)return;
  if(!charts.every(c=>c.compare)&&(charts.length<3||!numeric(start.percentile)))return;
  const day=start.points.at(-1)[0];
  // Compare only the same measure on the very same date and source basis.
  // Keep the order of the question. Do not rank unrelated or stale readings.
  if(!charts.every(c=>c.points&&c.metric===start.metric&&c.unit===start.unit&&
       c.basis===start.basis&&c.points.at(-1)[0]===day&&!c.points.at(-1)[2]&&c.points.at(-1)[1]>=0))return;
  const max=Math.max(...charts.map(c=>c.points.at(-1)[1]));
  if(!max)return;
  const group=node('div','av-compare');
  group.append(node('div','av-time',day+' 同日对比'));
  charts.forEach((c,i)=>{
    const value=c.points.at(-1)[1];
    const button=node('button','av-compare-row av-tone-'+(i%4));
    button.type='button';
    button.setAttribute('aria-label',c.name+' '+format(c,value)+c.unit+'，定位到曲线');
    const line=node('span','av-band'),bar=node('span');
    bar.style.width=(value*100/max)+'%';
    line.append(bar);
    button.append(node('span','av-short',c.name.split(/(?:\s+·\s+| )/)[0]),line,node('b','',format(c,value)+c.unit));
    button.addEventListener('click',()=>{
      const card=cards[i], thread=card.closest('.assistant-thread');
      if(!thread)return;
      const delta=card.getBoundingClientRect().top-thread.getBoundingClientRect().top-8;
      thread.scrollBy({top:delta,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
      card.querySelector('.av-plot')?.focus({preventScroll:true});
    });
    group.append(button);
  });
  return group;
}

function metricCard({node,inline},c,i){
  const card=node('section','av-card av-tone-'+(i%4));
  const head=node('div','av-head');
  const title=node('strong','av-title',c.name);
  card.setAttribute('aria-label',c.name+' '+c.metric);
  head.append(title,node('span','av-metric',c.metric));
  if(c.ref)inline(head,'['+c.ref+']');
  card.append(head);
  if(c.problem){
    card.classList.add('av-empty');
    card.append(node('p','av-reason',c.problem));
    return card;
  }
  if(c.pin_missing)card.append(node('p','av-reason',c.pin_missing+' 未标注 下方为区间数据'));
  if(c.amounts){
    card.append(node('div','av-time',[c.day,c.live,c.metric==='单次分红率'&&c.unit==='%'?null:'单位 '+c.unit].filter(Boolean).join(' ')),
      barList(node,c),node('div','av-caption',c.basis));
    return card;
  }
  const first=c.points[0],end=c.points.at(-1);
  const strip=node('div','av-stats');
  const at=node('span','av-at');
  const reading=node('strong','av-number');
  const focus=node('div','av-active');
  focus.append(at,reading);
  strip.append(focus);
  const metric=(key,value)=>{
    const column=node('div','av-stat');
    const amount=node('b','',value);
    column.append(node('span','',key),amount);
    strip.append(column);
    return amount;
  };
  let rank;
  const readout=(day,value,v,active,i)=>{
    at.textContent=day;
    reading.textContent=value;
    if(rank){
      const pct=!numeric(v)?null:c.sampled?c.ranks?.[i]:
        100*c.points.filter(p=>numeric(p[1])&&p[1]<=v).length/c.observed;
      rank.textContent=numeric(pct)?pct.toFixed(2)+'%':'—';
    }
    reading.classList.toggle('av-warning',!numeric(v));
    focus.classList.toggle('av-reading',active);
    strip.classList.toggle('av-gap',!numeric(v));
  };
  card.append(strip);
  if(c.points.length>1){
    const prior=numeric(c.prior_mean);
    metric(prior?'此前均值':'均值',format(c,prior?c.prior_mean:c.mean)+c.unit);
    if(numeric(c.percentile))rank=metric('区间分位',format(c,c.percentile)+'%');
    const axis=node('div','av-dates');
    axis.append(node('span','',first[0]),node('span','',end[0]));
    card.append(chart(node,c,readout,axis),axis);
  }else{
    readout(first[0]+(first[2]?' 估算':''),format(c,first[1],c.bars)+c.unit,first[1],false);
  }
  const meta=node('details','av-about');
  const count=c.expected==null?c.observed+' 期披露':
    c.observed===c.expected?c.observed+' 个交易日':c.observed+'/'+c.expected+' 个交易日';
  const flags=[count,c.estimated?'含 '+c.estimated+' 个估算值':'',
    c.venue==='CROSS'?'港美交易日':'',c.sampled?'图示抽样':'',c.live].filter(Boolean);
  const summary=node('summary','',flags.join(' '));
  summary.title='查看来源、口径与区间极值';
  meta.append(summary);
  const rows=[[c.code,c.basis].filter(Boolean).join(' ')];
  if(c.requested?.every(stamp))rows.push('查询区间 '+c.requested.join(' 至 '));
  if(c.points.length>1&&c.high&&c.low){
    rows.push('最高 '+format(c,c.high[1])+c.unit+' '+c.high[0],
      '最低 '+format(c,c.low[1])+c.unit+' '+c.low[0]);
    if(numeric(c.percentile))rows.push('区间分位为不高于所选日读数的样本占比。');
    if(c.sampled)rows.push('图中保留区间极值，统计使用全部有效样本。');
    if(c.expected>c.observed)rows.push('缺失日期未参与统计，连线仅辅助阅读。');
  }
  for(const line of rows)if(line)meta.append(node('p','',line));
  card.append(meta);
  return card;
}

function choices({view,choose,node},fragment){
  const group=node('div','av-choices');
  const actions=view?.choices;
  if(!Array.isArray(actions)||!actions.length)return;
  group.setAttribute('role','group');
  group.setAttribute('aria-label','选择后直接查询');
  for(const item of actions.slice(0,6)){
    if(!item||typeof item.label!=='string'||typeof item.question!=='string'||
       item.question.length>1000||!item.question.trim()||!/^[A-Z0-9]{2,12}(?:R?\.[A-Z]{2,4})?$/.test(item.code))continue;
    const button=node('button','av-choice');
    button.type='button';
    const label=item.label===item.code?'确认':(item.primary?'确认 ':'')+item.label;
    button.setAttribute('aria-label','确认'+item.label+' '+item.code+' 并查询');
    button.title=item.question;
    button.append(node('span','',label),node('small','',item.code),node('b','','→'));
    button.addEventListener('click',()=>choose(item.question));
    group.append(button);
  }
  if(group.childElementCount)fragment.append(group);
}

function table({node,inline},rows){
  const split=row=>row.trim().replace(/^\||\|$/g,'').split('|').map(s=>s.trim());
  const titles=split(rows[0]), body=rows.slice(2).map(split);
  if(!body.length||titles.length<2||titles.length>10||body.some(row=>row.length!==titles.length))return;
  const group=node('div','av-data-table');
  for(const row of body){
    const entry=node('dl','av-data-row');
    for(let i=0;i<titles.length;i++){
      const key=node('dt'),value=node('dd');
      inline(key,titles[i]);inline(value,row[i]);
      entry.append(key,value);
    }
    group.append(entry);
  }
  return group;
}

function prose(ctx,text){
  const {node,inline}=ctx;
  const group=node('div','av-prose');
  const lines=text.split(/\n/).map(s=>s.trim());
  let order=0, outline=false;
  for(let i=0;i<lines.length;i++){
    const line=lines[i];
    if(!line)continue;
    if(line.includes('|')&&/^[|: -]+$/.test(lines[i+1]||'')&&lines[i+1].includes('---')){
      let j=i+2;
      while(j<lines.length&&lines[j].includes('|'))j++;
      const rows=table(ctx,lines.slice(i,j));
      if(rows){group.append(rows);i=j-1;continue;}
    }
    const list=/^(?:[•·●▪*-] |\d{1,2}[.)、]\s*|#{1,4} )/.exec(line);
    const clean=list?line.slice(list[0].length):line;
    const label=/^\*\*([^*\n]{1,32})\*\*\s*[:：]?\s*/.exec(clean);
    // Only lift actual datelines. Keep date ranges and sentence fragments together.
    const date=/^((?:20\d\d-)?\d\d-\d\d(?: 至 (?:20\d\d-)?\d\d-\d\d)?(?: \d\d:\d\d(?::\d\d)?)?)(?:\s+·\s*|\s+)(?![\s的到至与和及是为比]|较|以来|期间|之前|之后)/.exec(clean);
    const isEntry=!!(label||list||date);
    const entry=node('div',isEntry?'av-point':'av-paragraph');
    if(isEntry){
      outline=true;
      order++;
      const marker=node('span','av-marker',date?date[1]:String(order).padStart(2,'0'));
      if(date)entry.classList.add('av-date');
      else marker.setAttribute('aria-hidden','true');
      entry.append(marker);
    }
    const body=node('div','av-body');
    if(label)body.append(node('strong','av-label',label[1]));
    const rest=clean.slice((label||date)?.[0].length||0);
    // Keep footnotes with the sentence they support. Do not split decimals,
    // page links or a quoted Markdown expression into unrelated fragments.
    const parts=rest.length>108&&!rest.includes('**')?
      rest.split(/(?<=[。！？])(?!(?:\s*\[\d{1,2}\])|[”’」])|(?<=\])(?=[一-鿿]{2,})/u):[rest];
    let piece='';
    for(let j=0;j<parts.length;j++){
      piece+=parts[j];
      if(piece&&(piece.length>=64||j===parts.length-1)){
        const p=node('p');
        inline(p,piece);body.append(p);piece='';
      }
    }
    entry.append(body);
    group.append(entry);
  }
  if(outline)group.classList.add('av-outline');
  if(!outline&&group.children.length>=3)group.classList.add('av-list');
  return group;
}


// Values have already been aligned to trading sessions on the server. Preserve
// nulls both in the daily distribution and the two intraday paths.
function clockReady(view){
  const ok=v=>numeric(v)&&v>=0;
  const optional=v=>v===null||ok(v);
  const list=(rows,min,max,fn)=>Array.isArray(rows)&&rows.length>=min&&rows.length<=max&&
    rows.every((r,i)=>!!r&&fn(r,i)&&(!i||!Array.isArray(r)||r[0]>rows[i-1][0]));
  const hm=t=>typeof t==='string'&&/^\d\d:\d\d$/.test(t);
  return view?.layout==='clock'&&list(view.comparisons,1,3,c=>
    Number.isInteger(c.ref)&&c.ref>0&&typeof c.name==='string'&&c.name.length<=22&&
    stamp(c.date)&&hm(c.minute)&&ok(c.current)&&['亿元','亿股','%','家'].includes(c.unit)&&
    list(c.history,1,60,r=>Array.isArray(r)&&stamp(r[0])&&r[0]<c.date&&optional(r[1]))&&
    list(c.baselines,1,3,r=>typeof r.label==='string'&&ok(r.value)&&
      Number.isInteger(r.days)&&Number.isInteger(r.observed)&&r.observed>0&&r.observed<=r.days&&r.days<=60&&
      (r.upper===undefined||ok(r.upper)&&r.upper>=r.value))&&
    list(c.trace,0,241,r=>Array.isArray(r)&&hm(r[0])&&r[0]<=c.minute&&optional(r[1])&&optional(r[2])));
}

function clockCard({node,inline},c){
  const card=node('section','av-card av-clock');
  const unit=c.unit;
  function fmt(n,sign=false){
    if(n===null)return '缺数';
    const places=unit==='家'&&Number.isInteger(n)?0:Math.abs(n)>0&&Math.abs(n)<.01?4:2;
    return (sign&&n>0?'+':'')+n.toLocaleString('zh-CN',{minimumFractionDigits:places,maximumFractionDigits:places});
  }
  function difference(n,b){
    if(!numeric(n)||!numeric(b))return '缺少对照';
    if(n===b)return '持平';
    if(unit==='%')return fmt(n-b,true)+' 个百分点';
    return b?fmt((n-b)*100/b,true)+'%':fmt(n-b,true)+unit;
  }
  const header=node('div','av-head');
  const range=b=>numeric(b.upper)&&b.upper>b.value;
  const within=b=>range(b)&&c.current>=b.value&&c.current<=b.upper;
  const bounds=b=>fmt(b.value)+' – '+fmt(b.upper)+' '+unit;
  const hasRange=c.baselines.some(range);
  const badge=node('span','av-time',hasRange&&/^\d\d:\d\d:\d\d$/.test(c.at)?c.at+' 快照':c.minute+' 同刻对比');
  header.append(node('strong','av-title',c.name),badge);
  inline(header,'['+c.ref+']');
  const trend=node('div','av-clock-current');
  trend.append(node('strong','av-number',fmt(c.current)),node('span','av-metric',unit));
  const body=node('div','av-clock-figure'),tabs=node('div','av-clock-modes');
  const legend=node('div','av-clock-legend'),output=node('div','av-clock-values');
  const plot=node('div','av-plot av-clock-plot'),axis=node('div','av-dates');
  const footer=node('div','av-clock-detail');
  body.append(legend,output,plot,axis,footer);
  const rows=node('div','av-clock-rows');
  const daily=c.history.concat([[c.date,c.current]]);
  const other=c.history.at(-1)[0];
  const last=c.trace.length>=3;
  let intraday=false,selected=0,move,point,index;
  const shortName=b=>b.days===1?(b.label==='前一交易日'?'上日':other.slice(5)):
    b.days+' 日均值'+(b.observed<b.days?' ('+b.observed+'/'+b.days+')':'');
  function takeaway(b,full){
    const d=c.current-b.value;
    const title=b.days>b.observed?'前 '+b.days+' 日中可比的 '+b.observed+' 日均值':(b.days>1?' ':'')+shortName(b);
    if(within(b))return '处在'+title+'的分钟区间内';
    if(!d)return '与'+title+'持平';
    const delta=unit==='%'?fmt(Math.abs(d))+' 个百分点':
      full||!b.value?fmt(Math.abs(d))+' '+unit:fmt(Math.abs(d)*100/b.value)+'%';
    return '比'+title+(range(b)?'在 '+c.minute+' 整的读数':'')+(d>0?'多 ':'少 ')+delta;
  }
  const long=c.baselines.at(-1);
  const short=c.baselines[0];
  const summary=node('div','av-clock-caption');
  summary.append(node('span','',takeaway(short,true)+(short!==long?'，':'。')));
  if(short!==long)summary.append(node('span','',takeaway(long,false)+'。'));
  if(unit==='%')rows.classList.add('av-clock-pct');
  function draw(){
    const ticks=intraday?c.trace:daily;
    const end=ticks.length-1;
    const width=320,height=98;
    const step=width/ticks.length;
    const x=i=>intraday?4+i*312/end:(i+.5)*step;
    const values=ticks.flatMap(row=>row.slice(1)).filter(numeric);
    const base=c.baselines[selected];
    if(!intraday&&range(base))values.push(base.upper);
    const ceiling=Math.max(.000001,...values),floor=intraday?Math.min(...values):0;
    const y=v=>ceiling===floor?height/2:height-5-(v-floor)*(height-12)/(ceiling-floor);
    const svgPlot=svg('svg',{viewBox:'0 0 320 '+height,preserveAspectRatio:'none','aria-hidden':true});
    function rule(yValue,cls){
      return svg('line',{x1:0,x2:width,y1:yValue,y2:yValue,class:cls,'vector-effect':'non-scaling-stroke'});
    }
    const lineKey=node('span','av-clock-key',intraday?c.date.slice(5):unit==='家'||unit==='%'?'同刻读数':'同刻累计');
    const refKey=node('span','av-clock-key av-prior',intraday?other.slice(5):shortName(base));
    legend.replaceChildren(lineKey,refKey,node('span','',unit));
    axis.replaceChildren(node('span','',ticks[0][0].slice(-5)),node('span','',ticks[end][0].slice(-5)));
    svgPlot.append(rule(y(floor),'av-clock-bound'));
    if(intraday){
      for(const j of [2,1]){
        let d='',on=false;
        for(let i=0;i<=end;i++){
          const v=ticks[i][j];
          if(!numeric(v)){on=false;continue;}
          if(ticks[i][0]==='13:01')on=false;
          const vertex=x(i).toFixed(2)+' '+y(v).toFixed(2);
          if(!on&&(!numeric(ticks[i+1]?.[j])||ticks[i+1]?.[0]==='13:01')){
            svgPlot.append(svg('circle',{cx:x(i),cy:y(v),r:1.8,fill:j===1?'currentColor':'var(--quiet)'}));
          }
          d+=(on?' L':' M')+vertex;
          on=true;
        }
        svgPlot.append(svg('path',{d,fill:'none',class:j===1?'av-line':'av-clock-dash','vector-effect':'non-scaling-stroke'}));
      }
    }else{
      const span=Math.min(42,step*.65);
      for(let i=0;i<=end;i++){
        const v=ticks[i][1],left=x(i)-span/2;
        if(numeric(v)){
          svgPlot.append(svg('rect',{x:left,y:y(v),width:span,height:Math.max(.8,y(0)-y(v)),rx:Math.min(3,span/4),
            fill:'currentColor',opacity:i===end?1:.36}));
        }else{
          svgPlot.append(svg('path',{d:'M'+(x(i)-2)+' 90l4-5m-1 5l4-5',stroke:'var(--quiet)',fill:'none'}));
        }
      }
      if(range(base)){
        svgPlot.append(svg('rect',{x:0,width,y:y(base.upper),height:Math.max(1,y(base.value)-y(base.upper)),
          fill:'currentColor',opacity:.11}));
        svgPlot.append(rule(y(base.upper),'av-clock-bound'));
      }
      svgPlot.append(rule(y(base.value),'av-clock-dash'));
    }
    const cursor=svg('line',{y1:1,y2:height-3,class:'av-rule'});
    const dot=svg('circle',{r:3.3,class:'av-dot'});
    svgPlot.append(cursor,dot);
    plot.replaceChildren(svgPlot);
    plot.setAttribute('aria-valuemax',String(end));
    plot.setAttribute('aria-label',c.name+(intraday?' 盘中累计':' 同刻历史')+'，用左右键查看读数');
    const when=node('span'),value=node('b'),reference=node('span');
    output.replaceChildren(when,value,reference);
    index=-1;
    move=i=>{
      i=Math.max(0,Math.min(end,i));
      if(i===index||!Number.isInteger(i))return;
      index=i;
      const [date,v,p]=ticks[i];
      const b=intraday?p:base.value;
      const t=date.slice(-5);
      when.textContent=t;
      value.textContent=fmt(v);
      reference.textContent=fmt(b);
      plot.setAttribute('aria-valuenow',String(i));
      const compare=intraday?c.baselines.find(b=>b.days===1):base;
      const interval=i===end&&compare&&range(compare);
      const label=interval?shortName(compare)+'分钟区间 '+bounds(compare):
        numeric(v)&&numeric(b)?(intraday?'较'+other.slice(5):'较'+shortName(base))+' '+difference(v,b):'该时点缺少可比数据';
      footer.textContent=label;
      plot.setAttribute('aria-valuetext',t+' '+fmt(v)+unit+' 对照 '+fmt(b)+unit+' '+label);
      cursor.setAttribute('opacity',i!==end||intraday?1:0);
      cursor.setAttribute('x1',x(i));cursor.setAttribute('x2',x(i));
      dot.setAttribute('cx',x(i));dot.setAttribute('cy',numeric(v)?y(v):0);
      dot.setAttribute('opacity',numeric(v)&&(i!==end||intraday)?1:0);
    };
    point=e=>{
      const bounds=plot.getBoundingClientRect(),u=(e.clientX-bounds.left)*width/bounds.width;
      move(intraday?Math.round((u-4)*end/312):Math.floor(u/step));
    };
    move(end);
    for(const [i,b] of [...rows.children].entries())b.setAttribute('aria-pressed',String(!intraday&&i===selected));
    for(const [i,b] of [...tabs.children].entries())b.setAttribute('aria-pressed',String(i===Number(intraday)));
  }
  plot.tabIndex=0;
  plot.setAttribute('role','slider');
  plot.setAttribute('aria-valuemin','0');
  for(const event of ['pointerdown','pointermove'])plot.addEventListener(event,e=>point(e));
  plot.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')move(Infinity);});
  plot.addEventListener('blur',()=>move(Infinity));
  plot.addEventListener('keydown',e=>{
    const next={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:Infinity}[e.key];
    if(next===undefined)return;
    e.preventDefault();
    move(next);
  });
  if(last){
    for(const [i,title] of ['历史','分时'].entries()){
      const b=node('button','',title);
      b.type='button';
      b.addEventListener('click',()=>{
        if(intraday===!!i)return;
        intraday=!!i;draw();
      });
      tabs.append(b);
    }
    trend.append(tabs);
  }
  for(const [i,b] of c.baselines.entries()){
    const row=node('button','av-clock-row');
    row.type='button';
    const delta=c.current-b.value;
    const label=shortName(b);
    const uncertain=within(b);
    const amount=fmt(delta,true);
    const change=uncertain?'区间内':difference(c.current,b.value);
    row.setAttribute('aria-label','以'+b.label+'为基准，'+(range(b)?bounds(b):fmt(b.value)+unit)+'，'+change);
    row.append(node('span','',label),node('span','',fmt(b.value)),
               node('span','av-gap',unit==='%'||uncertain?'':amount),
               node('strong',uncertain?'':delta>0?'positive':delta<0?'negative':'',change));
    row.addEventListener('click',()=>{if(intraday||i!==selected){selected=i;intraday=false;draw();}});
    rows.append(row);
  }
  draw();
  card.append(header,trend,summary,body,rows);
  return card;
}


export function enhance(ctx){
  const {node,view,message,plain,inline}=ctx;
  const container=document.createDocumentFragment();
  let charts=view?.charts;
  const plots=Array.isArray(charts)&&charts.length>0&&charts.length<=12&&charts.every(c=>valid(c));
  if(plots&&charts.length===1)charts=[dailyLine(charts[0])];
  const metrics=plots&&view.layout==='metrics';
  const flow=plots&&view.layout==='flow';
  const aligned=clockReady(view)&&view.comparisons.length===(plain.match(/\[\d{1,2}\]/g)||[]).length;
  if(aligned){
    const firstLine=plain.split('\n')[0];
    const intro=node('div','av-time',firstLine);
    container.append(intro);
    for(const card of view.comparisons)container.append(clockCard(ctx,card));
    const detail=node('details','av-detail');
    detail.append(node('summary','','查看完整比较与数据口径'),prose(ctx,plain));
    container.append(detail);
  }else if(metrics){
    const label=node('div','av-intro');
    const known=charts.filter(c=>!c.problem);
    const shared=known.length&&known.every(c=>c.metric===known[0].metric)?known[0].metric:'';
    label.append(node('strong','',[view.heading,shared].filter(Boolean).join(' ')),
                 node('span','',known.length===charts.length?charts.length+' 项':known.length+'/'+charts.length+' 项有数据'));
    container.append(label);
  }else if(flow){
    const lead=node('div','av-lead');
    const lines=plain.split(/\n/);
    inline(lead,lines[0]);
    if(/^(?:较上一交易日|净流入 \d+ 天)/.test(lines[1]||''))lead.append(node('div','av-caption',lines[1]));
    container.append(lead);
  }else{
    const text=view?.choices?.length&&view.prompt?view.prompt:plain;
    container.append(prose(ctx,text));
  }
  choices(ctx,container);
  if(plots){
    const group=node('div','av-charts');
    const cards=charts.map((c,i)=>metricCard(ctx,c,i));
    const overview=compare(node,charts,cards);
    if(overview)group.append(overview);
    const anchors=view.inline?[...container.querySelectorAll('.av-prose>div')]:[];
    for(let i=0;i<cards.length;i++){
      const anchor=anchors.find(block=>block.textContent.includes('['+charts[i].ref+']'));
      if(anchor)anchor.after(cards[i]);
      else group.append(cards[i]);
    }
    if(group.childElementCount)container.append(group);
  }
  if(flow){
    const detail=node('details','av-detail');
    detail.append(node('summary','','完整分项与统计说明'),prose(ctx,plain));
    container.append(detail);
  }
  if(container.childElementCount){
    message.replaceChildren(container);
    message.classList.add('av-answer');
  }
}
