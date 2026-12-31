// Read one dated stock shard on approach. No quote timer, animation loop or third-party script.
const number = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
const caption = {large:'大单净额',active:'主动净额'};
const ticker = /^[0-9]{6}\.(SH|SZ|BJ)$/;
const safe = n => Number.isSafeInteger(n);
const date = d => typeof d==='string' && /^\d{4}-\d\d-\d\d$/.test(d) &&
  Number.isFinite(Date.parse(d)) && new Date(d+'T00:00:00Z').toISOString().slice(0,10)===d;

export function checkedRows(packet,code){
  const d=packet?.sessions, flags=packet?.verified;
  if(!ticker.test(code)||packet?.schema_version!==1||packet?.source!=='moneyflow'||packet?.currency!=='CNY'
    ||JSON.stringify(packet.columns)!=='["large_buy","large_sell","active_net"]'
    ||!Array.isArray(d)||!d.length||d.length>60||d.some((day,i)=>!date(day)||i&&day<=d[i-1])
    ||d[d.length-1]!==packet.target_session||!Array.isArray(flags)||flags.length!==d.length
    ||flags.some(f=>typeof f!=='boolean'))throw Error('invalid flow calendar');
  const entries=packet.items?.[code];
  if(entries===undefined)return [];
  if(!Array.isArray(entries)||entries.length!==d.length)throw Error('invalid stock history');
  return d.map((day,i)=>{
    const values=entries[i];
    if(!flags[i])return {day,status:'当日数据待补'};
    if(values===null)return {day,status:'该股无披露'};
    if(!Array.isArray(values))throw Error('invalid stock record');
    if(!values.length)return {day,status:'无成交'};
    const [buy,sell,active]=values;
    if(values.length!==3||!safe(buy)||!safe(sell)||buy<0||sell<0||
       active!==null&&!safe(active))throw Error('invalid stock amounts');
    return {day,buy,sell,large:buy-sell,active};
  });
}

export function summarize(rows,metric,windowSize){
  const view=rows.slice(-windowSize), valid=view.filter(r=>safe(r[metric]));
  const buys=valid.filter(r=>r[metric]>0).length;
  const quiet=view.filter(r=>r.status==='无成交').length;
  const total=valid.length?valid.reduce((sum,r)=>sum+r[metric],0):null;
  if(total!==null&&!safe(total))throw Error('range overflow');
  return {view,buys,quiet,total,observed:valid.length,
    missing:view.length-valid.length-quiet,max:Math.max(1,...valid.map(r=>Math.abs(r[metric])))};
}

function label(value,signed=true){
  if(!safe(value))return '—';
  const n=Math.abs(value);
  const sign=value<0?'−':signed&&value>0?'+':'';
  const [factor,unit]=n>=1e8?[1e8,' 亿元']:n>=1e4?[1e4,' 万元']:[1,' 元'];
  return sign+number.format(n/factor)+unit;
}
function node(tag,cls,text){
  const el=document.createElement(tag);
  if(cls)el.className=cls;
  if(text!=null)el.textContent=text;
  return el;
}
function tone(n){return !safe(n)||!n?'':n>0?' st-pos':' st-neg';}
function choices(name,values,onClick){
  const el=node('div','st-options');
  el.setAttribute('role','group');el.setAttribute('aria-label',name);
  for(const [key,title] of values){
    const btn=node('button','',title);btn.type='button';btn.value=String(key);
    btn.onclick=()=>onClick(key);el.append(btn);
  }
  return el;
}
function select(el,key){
  for(const b of el.children)b.setAttribute('aria-pressed',String(b.value===String(key)));
}
function render(host,code,rows,prefs){
  const available=rows.some(r=>safe(r.active));
  if(!available)prefs.metric='large';
  const head=node('header','st-head'),heading=node('div','st-title');
  const ask=node('button','st-ask','问研究助手 ↗');
  ask.type='button';
  ask.onclick=()=>{
    const question='帮我看一下 '+code+' 最近'+prefs.span+'个交易日的'+caption[prefs.metric]+
      (prefs.span<=30?'，和前一个等长区间比有什么变化？':'，区间合计和净流入天数分别是多少？');
    window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question}}));
  };
  const titleRow=node('div','st-caption');
  titleRow.append(node('h2','','资金走势'),node('span','st-kicker','截至 '+rows.at(-1).day));
  heading.append(titleRow,ask);
  const series=choices('资金口径',Object.entries(caption),value=>{prefs.metric=value;draw();});
  if(!available)series.lastChild.disabled=true;
  head.append(heading,series);
  const days=choices('资金走势区间',[5,20,60].map(n=>[n,n+' 日']),n=>{prefs.span=n;draw();});
  const controls=node('div','st-controls'),overall=node('div','st-overall');
  controls.append(overall,days);
  const canvas=node('div','st-canvas'),axis=node('div','st-axis');
  canvas.tabIndex=0;canvas.setAttribute('role','slider');
  canvas.setAttribute('aria-label','逐日资金，使用左右方向键切换交易日');
  canvas.setAttribute('aria-valuemin','1');
  const selected=node('div','st-selected'),readout=node('strong','st-current');
  const marker=node('time'),legs=node('span','st-legs');
  selected.append(marker,readout,legs);
  const foot=node('div','st-foot'),coverage=node('span'),info=node('details');
  info.append(node('summary','','统计口径与来源'));
  const details=node('p','',
    '大单净额按大单和特大单买入额减卖出额计算。主动净额取自逐笔主动买卖统计，两者可能方向相反。'+
    (code.endsWith('.BJ')?'北交所买卖分项独立统计。':'')+
    '仅汇总所选区间内有有效金额的交易日。空心标记表示缺少该项数据或无成交，短横线表示实测为零。');
  const source=node('a','','个股资金流向 ↗');
  source.href='https://tushare.pro/document/2?doc_id=170';source.target='_blank';source.rel='noopener noreferrer';
  info.append(details,source);foot.append(coverage,info);
  const helper=node('p','st-note');
  helper.hidden=available;
  if(!available)helper.textContent='此区间暂无可核验的主动净额。';
  const chart=node('div','st-chart');chart.append(canvas,axis);
  host.replaceChildren(head,controls,selected,chart,helper,foot);
  let tape=null, index=-1, pointer=0;
  function inspect(i){
    if(!tape||i===index||i<0||i>=tape.view.length)return;
    if(index>=0)canvas.children[index]?.classList.remove('picked');
    index=i;canvas.children[i].classList.add('picked');
    const row=tape.view[i],value=row[prefs.metric];
    marker.textContent=row.day;marker.dateTime=row.day;
    const amount=safe(value)?label(value):row.status||'未披露';
    readout.textContent=amount;readout.className='st-current'+tone(value);
    legs.textContent=prefs.metric==='large'&&safe(row.buy)?
      '买入 '+label(row.buy,false)+' 卖出 '+label(row.sell,false):'';
    canvas.setAttribute('aria-valuenow',String(i+1));
    canvas.setAttribute('aria-valuetext',row.day+' '+caption[prefs.metric]+' '+amount+' '+legs.textContent);
  }
  function draw(){
    const {metric,span}=prefs;
    const observe=tape?.view[index]?.day;
    tape=summarize(rows,metric,span);
    const {view,observed,quiet,total,buys,missing,max}=tape;
    select(series,metric);select(days,span);
    overall.replaceChildren(
      node('span','st-meta',caption[metric]+(observed<view.length?' 有效日合计':' 区间合计')),
      node('strong','st-sum'+tone(total),label(total)),
      node('span','st-meta',observed?'净流入 '+buys+' 天':'暂无有效日'));
    canvas.setAttribute('aria-valuemax',String(view.length));
    const columns=document.createDocumentFragment();
    for(const row of view){
      const n=row[metric],bar=node('span','st-column'+tone(n));
      bar.setAttribute('aria-hidden','true');
      const fill=node('i',!safe(n)?'st-gap':n===0?'st-zero':'');
      if(safe(n)&&n)fill.style.height=Math.max(.95,Math.abs(n)/max*45)+'%';
      bar.append(fill);columns.append(bar);
    }
    canvas.replaceChildren(columns);
    axis.className='st-axis'+(view.length===5?' st-short':'');
    const ticks=view.length===5?[0,1,2,3,4]:[0,Math.floor(view.length/2),view.length-1];
    axis.replaceChildren(...ticks.filter((i,k,a)=>a.indexOf(i)===k)
      .map(i=>node('span','',view[i].day.slice(5))));
    coverage.textContent=['有效 '+observed+' / '+view.length+' 日',
      quiet?'无成交 '+quiet+' 日':'',missing?'数据缺失 '+missing+' 日':''].filter(Boolean).join(' ');
    index=-1;
    const old=observe?view.findIndex(r=>r.day===observe):-1;
    inspect(old>=0?old:view.length-1);
  }
  function locate(e){
    const box=canvas.getBoundingClientRect();
    if(box.width>0)inspect(Math.min(tape.view.length-1,Math.max(0,Math.floor((e.clientX-box.left)*tape.view.length/box.width))));
  }
  canvas.onpointerdown=e=>{pointer=e.pointerId;locate(e);};
  canvas.onpointermove=e=>{if(e.pointerType==='mouse'||pointer===e.pointerId)locate(e);};
  canvas.onpointercancel=canvas.onpointerup=()=>{pointer=0;};
  canvas.onkeydown=e=>{
    const move={ArrowLeft:index-1,ArrowRight:index+1,ArrowDown:index-1,ArrowUp:index+1,Home:0,End:tape.view.length-1};
    if(Object.hasOwn(move,e.key)){e.preventDefault();inspect(move[e.key]);}
  };
  draw();
}

export function mount(host,code){
  if(!ticker.test(code))return;
  const css=node('link');css.rel='stylesheet';css.href='/asset/stock-flows.css?v=2721f1c771df2d6f';document.head.append(css);
  const path='/data/capital-flows/stock-history-'+code.slice(3,6)+'.json';
  let rendered='', last=0, busy=false;
  const prefs={metric:'large',span:20};
  async function read(){
    if(busy||document.hidden||!host.isConnected)return;
    busy=true;
    const abort=new AbortController(),timeout=setTimeout(()=>abort.abort(),10000);
    try{
      const response=await fetch(path,{credentials:'omit',cache:'no-cache',priority:'low',signal:abort.signal});
      if(!response.ok&&response.status!==404)throw Error('status');
      const rows=response.status===404?[]:checkedRows(await response.json(),code);
      last=Date.now();
      const signature=JSON.stringify(rows);
      if(signature===rendered||!host.isConnected)return;
      if(!rows.length){
        if(!rendered)host.replaceChildren(node('h2','','资金走势'),node('p','st-note','暂无该股可核验的历史资金披露。'));
        return;
      }
      if(!rendered&&rows.filter(r=>safe(r.large)).length<10)prefs.span=5;
      render(host,code,rows,prefs);
      rendered=signature;
    }catch{
      if(!rendered){
        const retry=node('button','st-retry','重试');retry.type='button';retry.onclick=read;
        host.replaceChildren(node('h2','','资金走势'),'历史数据暂时无法读取 ',retry);
      }
    }finally{clearTimeout(timeout);busy=false;}
  }
  void read();
  // Refresh after a long absence or on re-entry; never poll an idle tab.
  const resume=()=>{if(!document.hidden && Date.now()-last>300000){
    const b=host.getBoundingClientRect();
    if(b.bottom>=0&&b.top<innerHeight+180)void read();
  }};
  document.addEventListener('visibilitychange',resume);
  if('IntersectionObserver' in window){
    const io=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting))resume();});
    io.observe(host);
  }
}
