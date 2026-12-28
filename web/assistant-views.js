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
  const baseline=y(c.bars?0:c.mean);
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
    const label=day+(est?' · 估算':'');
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
  const group=node('div',distribution?'av-bars av-distributions':'av-bars');
  const max=Math.max(1e-10,...c.amounts.map(([,v])=>Math.abs(v)));
  for(const [label,v] of c.amounts){
    const row=node('div','av-bar-row');
    const track=node('span','av-track');
    const fill=node('span',distribution?'av-rate':v>0?'av-plus':v<0?'av-minus':'av-flat');
    fill.style.width=((distribution?100:50)*Math.abs(v)/max)+'%';
    fill.style[v<0?'right':'left']=distribution?'0%':'50%';
    track.append(fill);
    const value=distribution?(v>0&&v<.005?'<0.01%':format(c,v)+'%'):format(c,v,true);
    row.append(node('span','',label),track,node('b','',value));
    group.append(row);
  }
  return group;
}

function compare(node,charts,cards){
  const start=charts[0];
  if(charts.length<3||!start?.points||start.bars||!start.percentile)return;
  const day=start.points.at(-1)[0];
  // Compare only the same measure on the very same date and source basis.
  // Keep the order of the question. Do not rank unrelated or stale readings.
  if(!charts.every(c=>c.points&&c.metric===start.metric&&c.unit===start.unit&&
       c.basis===start.basis&&c.points.at(-1)[0]===day&&!c.points.at(-1)[2]&&c.points.at(-1)[1]>=0))return;
  const max=Math.max(...charts.map(c=>c.points.at(-1)[1]));
  if(!max)return;
  const group=node('div','av-compare');
  group.append(node('div','av-time',day+' · 同日对比'));
  charts.forEach((c,i)=>{
    const value=c.points.at(-1)[1];
    const button=node('button','av-compare-row av-tone-'+(i%4));
    button.type='button';
    button.setAttribute('aria-label',c.name+' '+format(c,value)+c.unit+'，定位到曲线');
    const line=node('span','av-band'),bar=node('span');
    bar.style.width=(value*100/max)+'%';
    line.append(bar);
    button.append(node('span','av-short',c.name.split(' · ')[0]),line,node('b','',format(c,value)+c.unit));
    button.addEventListener('click',()=>{
      const card=cards[i], thread=card.closest('.assistant-thread');
      if(!thread)return;
      thread.scrollTop+=card.getBoundingClientRect().top-thread.getBoundingClientRect().top-8;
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
  if(c.pin_missing)card.append(node('p','av-reason',c.pin_missing+' 未标注 · 下方为区间数据'));
  if(c.amounts){
    card.append(node('div','av-time',[c.day,c.live,c.metric==='单次分红率'&&c.unit==='%'?null:'单位 '+c.unit].filter(Boolean).join(' · ')),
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
    metric('均值',format(c,c.mean)+c.unit);
    if(numeric(c.percentile))rank=metric('区间分位',format(c,c.percentile)+'%');
    const axis=node('div','av-dates');
    axis.append(node('span','',first[0]),node('span','',end[0]));
    card.append(chart(node,c,readout,axis),axis);
  }else{
    readout(first[0]+(first[2]?' · 估算':''),format(c,first[1],c.bars)+c.unit,first[1],false);
  }
  const meta=node('details','av-about');
  const count=c.expected==null?c.observed+' 期披露':
    c.observed===c.expected?c.observed+' 个交易日':c.observed+'/'+c.expected+' 个交易日';
  const flags=[count,c.estimated?'含 '+c.estimated+' 个估算值':'',
    c.venue==='CROSS'?'港美交易日':'',c.sampled?'图示抽样':'',c.live].filter(Boolean);
  const summary=node('summary','',flags.join(' · '));
  summary.title='查看来源、口径与区间极值';
  meta.append(summary);
  const rows=[[c.code,c.basis].filter(Boolean).join(' · ')];
  if(c.requested?.every(stamp))rows.push('查询区间 '+c.requested.join(' 至 '));
  if(c.points.length>1&&c.high&&c.low){
    rows.push('最高 '+format(c,c.high[1])+c.unit+' · '+c.high[0],
      '最低 '+format(c,c.low[1])+c.unit+' · '+c.low[0]);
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
    const label=item.label===item.code?'确认':(item.primary?'确认 · ':'')+item.label;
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
    const date=/^((?:20\d\d-)?\d\d-\d\d(?: 至 20\d\d-\d\d)?(?: \d\d:\d\d(?::\d\d)?)?)(?:\s+·\s*|\s+)/.exec(clean);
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

export function enhance(ctx){
  const {node,view,message,plain,inline}=ctx;
  const container=document.createDocumentFragment();
  let charts=view?.charts;
  const plots=Array.isArray(charts)&&charts.length>0&&charts.length<=12&&charts.every(c=>valid(c));
  if(plots&&charts.length===1)charts=[dailyLine(charts[0])];
  const metrics=plots&&view.layout==='metrics';
  const flow=plots&&view.layout==='flow';
  if(metrics){
    const label=node('div','av-intro');
    const known=charts.filter(c=>!c.problem);
    const shared=known.length&&known.every(c=>c.metric===known[0].metric)?known[0].metric:'';
    label.append(node('strong','',[view.heading,shared].filter(Boolean).join(' · ')),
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
    const overview=metrics&&compare(node,charts,cards);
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
