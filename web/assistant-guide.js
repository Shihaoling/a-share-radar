// The only operations are opening a validated same-origin reader or section,
// selecting a known read-only display control, and marking published data.
// Neither a selector nor a URL is ever extracted from prose or a web result.
const key='guanlan.guide';
const byId=id=>document.getElementById(id);
const here=()=>location.pathname+location.search+location.hash;
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const style=document.createElement('link');
style.rel='stylesheet';
style.href='/assistant-guide.css?v=c0f18d43b05f1d5a';
const styled=new Promise(resolve=>{style.onload=style.onerror=resolve;});
document.head.append(style);
const reduced=matchMedia('(prefers-reduced-motion: reduce)');
const groups=[
  ['financing_balance','financing_pct','financing_float_pct','market_cap'],
  ['trading_volume','trading_amount','advancing_pct','float_market_cap'],
  ['pe_ttm','pb','below_book_pct','dividend_yield']
];
const years=['1','3','5','7','10','30'];
const details=['instrument','price','change','quote','ownership','valuation','research','members','capital'];
const overview=['calendar','market','bond','flow','etf','south',...groups.flat(),
  ...years.map(n=>'bond_'+n),...['main','extra','large','medium','small'].map(n=>'order_'+n)];
function permitted(href,spot,sourceHref){
  if(typeof href!=='string'||href.length>125||!href.startsWith('/')||sourceHref(href)!==href||
      /^\/(?:account|admin|training|settings)/.test(href))return false;
  if(spot==='page'||spot==='chart')return true;
  if(spot==='latestReports')return href==='/#reports';
  if(overview.includes(spot))return href==='/#overview';
  return details.includes(spot)&&/^\/(?:asset\/\?|sector\/\?|\?(?:index|code)=)/.test(href);
}
function el(tag,cls,text){
  const node=document.createElement(tag);
  node.className=cls;
  if(text)node.textContent=text;
  return node;
}
function button(label,action,cls=''){
  const node=el('button',cls,label);
  node.type='button';
  node.addEventListener('click',action);
  return node;
}

function chartOf(target,event,sourceHref){
  const ref=target.ref;
  if(!Number.isSafeInteger(ref)||!event.sources?.some(s=>s.ref===ref&&s.kind!=='web'&&sourceHref(s.href)===target.href))return;
  const row=event.progress.visuals?.charts?.find(c=>c.ref===ref&&!c.problem);
  if(!row||!Array.isArray(row.points)||!row.points.length||row.points.length>420||
      !['指定日期','区间最高','区间最低','区间高低点','期末'].includes(target.reason))return;
  const extra=row.other_days||[];
  if(!Array.isArray(extra)||extra.length>1500)return;
  const values=[...row.points,...extra];
  if(!values.every(p=>Array.isArray(p)&&/^20\d\d-\d\d-\d\d$/.test(p[0])&&
      (p[1]===null||Number.isFinite(p[1]))&&(!p[2]||p[2]===1)))return;
  values.sort((a,b)=>a[0].localeCompare(b[0]));
  if(values.some((p,i)=>i&&p[0]===values[i-1][0]))return;
  const pin=values.find(p=>p[0]===target.day);
  if(!Number.isFinite(pin?.[1]))return;
  const both=target.reason==='区间高低点';
  const high=target.reason==='区间最高'||both,low=target.reason==='区间最低';
  if((high||low)&&values.some(p=>p[1]!==null&&(high?p[1]>pin[1]:p[1]<pin[1])))return;
  const sampled=values.filter(p=>p[1]!==null).length!==row.observed;
  const second=both&&values.find(p=>p[0]===row.low?.[0]&&p[1]===row.low?.[1]);
  if(both&&(!Number.isFinite(second?.[1])||values.some(p=>p[1]!==null&&p[1]<second[1])))return;
  return {row,pin,second,sampled,values,target};
}

// Reuse the site's history reader with the actual validated answer series.
// A second fetch could silently change the dates, basis or peak of a chart.
async function viewChart(charts,trip,valid,compare=false){
  if(!window.GuanlanCycles)await import('/cycle-entry.js?v=b8142943fb3c48ce');
  if(!valid()||document.querySelector('.cycle-dialog[open]'))return;
  const start=charts.map(c=>c.values[0][0]).sort()[0];
  const end=charts.map(c=>c.values.at(-1)[0]).sort().at(-1);
  const metrics=charts.map(({row,sampled,values,target},i)=>({
    key:'assistant_series_'+i,label:charts.length===1?row.metric:target.label,
    unit:String(row.unit||'').slice(0,16),
    basis:(sampled?'抽样预览，完整区间统计见原回答。':'')+String(row.basis||'').slice(0,280),
    points:values.map(([date,value,flag])=>({date,value,estimated:!!flag,missing:value===null}))
  }));
  function onPlot(reader){
    const {title,box,points}=reader;
    const {target,pin,sampled,second}=charts[metrics.findIndex(m=>m.key===reader.field.key)];
    const mark=target.reason+(pin[2]?' 估算':'');
    box.classList.add('ag-reader');
    reader.refresh.hidden=true;
    reader.toggle.hidden=charts.length<2;
    const picker=reader.main.querySelector('.cy-controls select');
    if(charts.length===1&&!picker.hidden){
      picker.hidden=true;
      const link=el('a','ag-detail','查看标的详情 ↗');
      link.href=target.href;
      link.addEventListener('click',e=>{
        if(!e.defaultPrevented&&!e.button&&!e.altKey&&!e.ctrlKey&&!e.shiftKey&&!e.metaKey)beforeNavigation();
      });
      picker.before(link);
    }
    const i=points.findIndex(r=>r.date===pin[0]&&r.value===pin[1]);
    const j=second?points.findIndex(r=>r.date===second[0]&&r.value===second[1]):-1;
    const both=second&&j>=0&&i>=0;
    title.lastChild.textContent=(sampled?'抽样 ':'')+(second?'区间高低点':
      i>=0?mark+' '+pin[0]:'当前区间或频率不含标注日');
    const jump=button(both?'切换高低点':'回到标注',()=>{
      if(both)return reader.seek(reader.index===i?j:i);
      if(i>=0&&!second)return reader.seek(i);
      reader.sample='day';
      reader.main.querySelector('.cy-controls select:last-child').value='day';
      reader.period=0;reader.setDates(true);
    },'ag-jump');
    jump.setAttribute('aria-label',both?'切换高低点':'回到'+mark+' '+pin[0]);
    reader.status.append(jump);
    if(i<0)return;
    reader.restIndex=reader.index=i;
    if(both)reader.secondIndex=j;
    for(const card of reader.extremes.children){
      const day=card.querySelector('time')?.textContent;
      if(second){
        if(day===pin[0]&&card.textContent.includes('最高')||day===second[0]&&card.textContent.includes('最低'))
          card.classList.add('ag-selected');
        continue;
      }
      const matches=day===pin[0];
      if(matches&&(!target.reason.startsWith('区间')||card.textContent.includes(target.reason.slice(2))))
        card.classList.add('ag-selected');
    }
  }
  await window.GuanlanCycles.open({
    kind:'market',code:'CN',name:charts.length===1?charts[0].target.label:'本次查询',local:true,
    metric:metrics[0].key,metrics,evidenceRange:[start,end],onPlot,compare
  });
  const modal=document.querySelector('.cycle-dialog[open]');
  if(!modal)throw Error('reader');
  if(trip.signal.aborted)return modal.close();
  trip.arrived=true;
  mountDialog(modal,trip);
}

// Re-evaluate from the first switch after every render. Selecting a group
// can already select the requested metric, or replace the whole panel.
function switches(spot){
  const group=groups.findIndex(row=>row.includes(spot));
  if(group>=0)return ['fundamental-scope-market','fundamental-group-'+group,'fundamental-'+spot];
  if(spot==='market')return ['fundamental-scope-market'];
  if(spot.startsWith('order_'))return ['order-live','order-'+spot.slice(6)];
  if(spot==='south')return ['order-close','flow-south'];
  if(spot.startsWith('bond_'))return ['bond-tenor-'+years.indexOf(spot.slice(5))];
  return [];
}
function focusNode(t,change=false){
  const {spot,href}=t;
  if(spot==='latestReports')return window.GuanlanLatestReports?.(change);
  if(spot==='page'){
    if(href==='/#overview')return byId('overview-indices-title');
    if(href==='/#trend')return document.querySelector('.trend-controls');
    if(href==='/#valuations')return byId('vd-tabs');
    if(href.startsWith('/reports/')){
      const title=byId('report-title');
      return title?.textContent.trim()!=='研报阅读'?title:null;
    }
    if(href.startsWith('/#news')||href.startsWith('/#funds'))return byId('section-'+href.slice(2));
    if(href.startsWith('/?story=')||href.startsWith('/?announcement=')){
      const query=new URL(href,location.origin).searchParams;
      return byId(query.has('story')?'news-'+query.get('story'):'announcement-'+query.get('announcement'));
    }
    if(href.startsWith('/?'))return document.querySelector('dialog[open] h2,dialog[open] h3,.reader-title,.article-title');
    return [...document.querySelectorAll('main .page-heading h2,main h1,main h2,main h3,#app .page-heading h2,#app main header')]
      .find(visible);
  }
  const path=switches(spot);
  if(path.length){
    if(path.some(id=>byId(id)?.getAttribute('aria-pressed')!=='true'))return;
    return byId(spot==='market'?'fundamentals-title':path.at(-1));
  }
  if(spot==='calendar')return byId('economic-month');
  if(spot==='etf')return document.querySelector('.etf-moves-body')?.closest('section')?.querySelector('h3');
  if(spot==='flow')return byId('daily-flows')?.querySelector('h3,header');
  if(spot==='bond')return byId('bond-yields-title');
  if(href.startsWith('/?index=')){
    const trend=byId('overview-trend');
    if(trend?.dataset.asset!==new URL(href,location.origin).searchParams.get('index'))return;
    if(spot==='price'||spot==='change'){
      const n=trend.querySelector(spot==='price'?'.chart-meta strong':'.chart-meta strong + span');
      return (spot==='change'?/\d\s*%/:/\d/).test(n?.textContent||'')?n:null;
    }
    return trend;
  }
  if(href.startsWith('/?code=')){
    const title=byId(href.endsWith('-otc')?'otc-detail-title':'fund-detail-title');
    if(!title?.closest('dialog[open]')||!title.textContent.includes(new URL(href,location.origin).searchParams.get('code')))return;
    const dialog=title.closest('dialog');
    if(spot==='price'||spot==='change'){
      const field=spot==='price'?/^(?:最新成交价|场内收盘价|最新价)$/:/^当日涨跌幅$/;
      const hit=Array.from(dialog.querySelectorAll('.fund-detail-grid .fund-kv'))
        .find(cell=>field.test(cell.firstElementChild?.textContent));
      return /\d/.test(hit?.querySelector('strong')?.textContent||'')?hit:null;
    }
    if(spot==='quote')return dialog.querySelector('.fund-chart');
    if(spot==='capital')return dialog.querySelector('.val-capital h3');
    return spot==='valuation'?title.closest('dialog').querySelector('.val-valuation h3'):title;
  }
  if(spot==='ownership')return byId('ownership')?.querySelector('h2,h3')||byId('ownership');
  if(spot==='members')return byId('members-title');
  if(spot==='research')return byId('research-title');
  if(spot==='valuation')return byId('val-profile')?.querySelector('.val-valuation h3');
  if(spot==='capital'){
    const tape=byId('stock-flow-tape');
    if(tape&&!tape.hidden)return tape.querySelector('h2')||tape;
    const profile=byId('val-profile');
    const money=profile?.querySelector('.val-capital');
    if(!profile?.querySelector('.val-valuation h3')||money?.textContent.includes('正在读取'))return;
    return money?.querySelector('h3');
  }
  if(spot==='quote')return byId('asset-chart');
  if(spot==='price'||spot==='change'){
    const node=byId('asset-'+spot)||byId('quote-'+spot);
    return /\d/.test(node?.textContent||'')?node:null;
  }
  return byId('asset-title')||byId('sector-title');
}

const root=document.documentElement;
const widget=byId('research-assistant'),dock=byId('assistant-dock');
let current, dockMotion;

// Reflow the page once, then animate the floating panel from its last visible
// rectangle. No animation-frame layout polling or cloned conversation.
function shiftDock(edit){
  const move=!dock.hidden&&!dock.inert&&!document.hidden&&!reduced.matches&&typeof dock.animate==='function';
  const guideControlsBefore=guideControlGeometry();
  const first=move&&dock.getBoundingClientRect();
  dockMotion?.cancel();
  dockMotion=null;
  edit();
  if(!first?.width||!first.height||!dock.isConnected)return;
  const last=dock.getBoundingClientRect();
  if(!last.width||!last.height)return;
  const x=first.left-last.left,y=first.top-last.top;
  const sx=first.width/last.width,sy=first.height/last.height;
  if(Math.abs(x)+Math.abs(y)+Math.abs(first.width-last.width)+Math.abs(first.height-last.height)<2)return;
  const wide=Math.abs(sx-1)+Math.abs(sy-1)>.22;
  const duration=wide?340:225;
  const motion=dockMotion=moveGuidePanel(guideControlsBefore,dock,[
    {transformOrigin:'0 0',transform:'translate('+x+'px,'+y+'px) scale('+sx+','+sy+')'},
    {transformOrigin:'0 0',transform:'none'}
  ],{duration,easing:wide?'cubic-bezier(.30,.08,.25,1)':'cubic-bezier(.22,.78,.22,1)'});
  // Avoid stretching the text through a transition to the compact layout.
  if(wide)for(const child of dock.children){
    if(!child.hidden)moveGuidePart(child,[{opacity:.18},{opacity:1}],{duration:duration-45,easing:'ease-in'});
  }
  motion.onfinish=motion.oncancel=()=>{if(dockMotion===motion)dockMotion=null;};
}
function guiding(on){
  if(root.classList.contains('ag-guiding')===on)return;
  shiftDock(()=>root.classList.toggle('ag-guiding',on));
}

// A modal makes siblings inert, including fixed elements above its backdrop.
// Keep a single live conversation and return it before its reader disappears.
function place(parent){
  if(widget.parentNode===parent)return;
  if(parent.moveBefore&&widget.isConnected)parent.moveBefore(widget,null);
  else parent.append(widget);
}
function mountDialog(modal,trip){
  if(trip.modal===modal)return;
  trip.modal=modal;
  // Cancelling the highlight must not move the input behind a still-open
  // modal. Release it on the reader's own close, even after the trip expires.
  if(widget.parentNode!==modal){
    const parent=widget.parentNode;
    modal.classList.add('ag-host');
    place(modal);
    modal.addEventListener('close',()=>{
      modal.classList.remove('ag-host');
      if(widget.parentNode!==modal)return;
      if(parent.isConnected&&parent.matches('dialog[open]'))place(parent);
      else{
        place(document.body);
        guiding(false);
      }
    },{once:true,capture:true});
  }
  trip.on(modal,'close',trip.stop);
}
function dockAlongside(trip){
  if(trip.guiding)return;
  trip.guiding=true;
  // Release the software keyboard before measuring the available page.
  if(matchMedia('(pointer:coarse)').matches&&document.activeElement===byId('assistant-input'))
    document.activeElement.blur();
  guiding(true);
  if(window.visualViewport&&matchMedia('(pointer:coarse)').matches){
    const fit=()=>{
      const offset=Math.max(0,innerHeight-visualViewport.height-visualViewport.offsetTop);
      root.style.setProperty('--ag-keyboard',offset+'px');
    };
    trip.on(visualViewport,'resize',fit);
    trip.on(visualViewport,'scroll',fit);
    fit();
  }
  const thread=byId('assistant-thread');
  if(!trip.go?.isConnected)thread.scrollTop=thread.scrollHeight;
}
export function readPage(){
  if(dock.hidden)return;
  const trip=begin();
  trip.arrived=true;
  dockAlongside(trip);
  trip.on(window,'popstate',trip.stop);
}
function begin(){
  current?.abort();
  const controller=new AbortController();
  current=controller;
  const {signal}=controller;
  const stop=()=>controller.abort();
  const on=(object,name,fn)=>object.addEventListener(name,fn,{signal,passive:true});
  const trip={signal,on,stop};
  const interrupt=e=>{
    if(trip.bar?.contains(e.target))return;
    if(trip.arrived&&widget.contains(e.target))return;
    trip.interacted=true;
    if(!trip.arrived)stop();
  };
  for(const name of ['pointerdown','touchstart','wheel','input','compositionstart'])on(document,name,interrupt);
  on(window,'keydown',e=>e.key==='Escape'?stop():interrupt(e));
  on(byId('assistant-close'),'click',stop);
  on(byId('assistant-new'),'click',stop);
  on(byId('assistant-history'),'change',stop);
  on(byId('assistant-form'),'submit',()=>{if(!trip.arrived)stop();});
  on(window,'pagehide',stop);
  on(document,'visibilitychange',()=>{if(document.hidden&&!trip.arrived)stop();});
  signal.addEventListener('abort',()=>{
    if(current===controller)current=null;
    trip.bar?.remove();
    trip.mark?.classList.remove('ag-mark');
    trip.preview?.classList.remove('ag-preview');
    if(trip.guiding){
      if(!widget.closest('dialog[open]')||!root.classList.contains('has-research-dock'))
        guiding(false);
      root.style.removeProperty('--ag-keyboard');
      root.removeAttribute('data-ag-fund');
    }
    if(!widget.isConnected)place(document.body);
  },{once:true});
  return trip;
}
function visible(node){
  return node?.isConnected&&node.getBoundingClientRect().height>2;
}

function pageBottom(){
  if(!root.classList.contains('ag-guiding'))return innerHeight;
  const dockTop=dock.getBoundingClientRect().top;
  return dockTop>60?dockTop-10:innerHeight;
}

// Compute all offsets once. The inner list and page travel together, with
// a time cap even for long pages. No scroll runs after a reader gesture.
async function glide(moves,trip){
  const distance=Math.max(0,...moves.map(m=>Math.hypot(m.x,m.y)));
  if(distance<1)return;
  const duration=Math.min(415,155+Math.sqrt(distance)*5);
  const start=performance.now();
  for(const m of moves)m.box.classList.add('ag-sliding');
  try{
    for(;;){
      const now=reduced.matches?start+duration:await new Promise(requestAnimationFrame);
      if(trip.signal.aborted||trip.interacted)return;
      const t=Math.max(0,Math.min(1,(now-start)/duration));
      const progress=t*t*(3-2*t);
      for(const m of moves){
        if(m.x)m.box.scrollLeft=m.left+m.x*progress;
        if(m.y)m.box.scrollTop=m.top+m.y*progress;
      }
      if(t>=1||reduced.matches)return;
    }
  }finally{
    for(const m of moves)m.box.classList.remove('ag-sliding');
  }
}
function reveal(node,trip){
  const r=node.getBoundingClientRect(),moves=[];
  let top=r.top,left=r.left;
  const limit=node.closest('dialog[open],.sidebar,#assistant-thread')||document.scrollingElement;
  const clamp=(offset,max)=>Math.max(0,Math.min(max,offset));
  for(let box=node.parentElement;box;box=box.parentElement){
    const root=box===document.scrollingElement;
    const dx=box.scrollWidth-box.clientWidth,dy=box.scrollHeight-box.clientHeight;
    if((dx>1||dy>1)&&box!==document.body){
      const b=box.getBoundingClientRect(),css=getComputedStyle(box);
      const a=root?0:b.top+box.clientTop,l=root?0:b.left+box.clientLeft;
      const h=root?Math.min(box.clientHeight,pageBottom()):box.clientHeight,w=box.clientWidth;
      const margin=Math.min(h*.24,root?115:box.matches('dialog')?78:12);
      const offsetX=left-l,offsetY=top-a;
      let x=0,y=0;
      if(dx>1&&/auto|scroll/.test(css.overflowX)&&(offsetX<0||offsetX+r.width>w)){
        const desired=offsetX-(css.scrollSnapType==='none'?(w-r.width)/2:0);
        x=clamp(box.scrollLeft+desired,dx)-box.scrollLeft;
      }
      if(dy>1&&(root||/auto|scroll/.test(css.overflowY))&&
          (offsetY<margin||offsetY+Math.min(r.height,h-2*margin)>h-margin)){
        const desired=offsetY-Math.max(margin,(h-r.height)*.42);
        y=clamp(box.scrollTop+desired,dy)-box.scrollTop;
      }
      if(x||y)moves.push({box,x,y,top:box.scrollTop,left:box.scrollLeft});
      top-=y;left-=x;
    }
    if(box===limit)break;
  }
  return glide(moves,trip);
}
async function preview(node,trip){
  await reveal(node,trip);
  if(trip.signal.aborted||!visible(node))return false;
  if(!reduced.matches){
    trip.preview=node;
    node.classList.add('ag-preview');
    await wait(220);
    node.classList.remove('ag-preview');
    trip.preview=null;
  }
  return !trip.signal.aborted&&visible(node);
}

function track(t,trip){
  // The highlight is temporary. Keep the reading layout and the return
  // action until the user actually leaves, starts a new guide or dismisses it.
  const deadline=Date.now()+120000;
  let expiry,retired=false;
  const observer=new MutationObserver(refresh);
  function pause(){
    clearTimeout(expiry);
    observer.disconnect();
  }
  function retire(){
    pause();
    retired=true;
    trip.mark?.classList.remove('ag-mark');
    trip.mark=null;
    trip.bar?.querySelector('.ag-exit')?.setAttribute('aria-label','结束定位');
    document.removeEventListener('visibilitychange',watch);
  }
  function refresh(){
    if(retired||trip.signal.aborted||document.hidden)return;
    const mark=trip.mark;
    if(mark.isConnected){
      if(mark.getAttribute('aria-pressed')==='false'||mark.closest('[hidden]'))retire();
      return;
    }
    const next=focusNode(t);
    if(!next)return retire();
    trip.mark=next;
    next.classList.add('ag-mark');
  }
  function watch(){
    pause();
    if(retired||trip.signal.aborted||document.hidden)return;
    const remaining=deadline-Date.now();
    if(remaining<=0)return retire();
    refresh();
    if(retired)return;
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['aria-pressed','hidden']});
    expiry=setTimeout(retire,Math.min(120000,remaining));
  }
  trip.on(document,'visibilitychange',watch);
  trip.signal.addEventListener('abort',pause,{once:true});
  watch();
  async function settle(){
    for(const ms of [220,480,850,1300]){
      await wait(ms);
      if(trip.signal.aborted||document.hidden||trip.interacted||!trip.mark?.isConnected)return;
      const r=trip.mark.getBoundingClientRect();
      if(r.top<88||r.bottom>pageBottom()-16)await reveal(trip.mark,trip);
    }
  }
  settle().catch(trip.stop);
}

async function locate(t,back,trip){
  const {on,stop,signal}=trip;
  if(dockMotion)await dockMotion.finished.catch(()=>{});
  if(signal.aborted)return;
  const bar=el('aside','ag-strip');
  trip.bar=bar;
  bar.setAttribute('aria-label','研究助手定位');
  const label=el('span','ag-current','正在定位'+(t.label?' '+t.label:'…'));
  label.setAttribute('role','status');
  const exit=button('×',stop,'ag-exit');
  exit.setAttribute('aria-label','取消标注');
  bar.append(label,button('返回',()=>{stop();back();},'ag-return'),exit);
  for(const event of ['hashchange','popstate','radar:navigate'])on(window,event,stop);
  dock.querySelector('.assistant-header').after(bar);
  if(trip.go?.isConnected)await reveal(trip.go,trip);
  const path=switches(t.spot);
  const pending=()=>path.find(id=>byId(id)?.getAttribute('aria-pressed')!=='true');
  const until=performance.now()+10500;
  const clicked=new Set();
  let waitingFor;
  while(!signal.aborted&&performance.now()<until){
    const id=pending();
    if(t.href.startsWith('/?code=')){
      const dialog=byId(t.href.endsWith('-otc')?'otc-detail':'fund-detail');
      if(dialog?.open)mountDialog(dialog,trip);
    }
    const target=id?byId(id):focusNode(t,true);
    if(id&&!target&&path[0]!==id&&waitingFor!==id){
      // Some live panels start their first read only after entering the viewport.
      const parent=byId(path[path.indexOf(id)-1]);
      if(visible(parent)){
        waitingFor=id;
        await reveal(parent,trip);
        continue;
      }
    }
    const fold=target?.closest('details:not([open])');
    const node=fold?fold.querySelector('summary'):target;
    if(!visible(node)||(!fold&&id&&(clicked.has(id)||!node.matches('button[aria-pressed="false"]:enabled')))){
      await wait(100);
      continue;
    }
    const modal=node.closest('dialog[open]');
    if(modal)mountDialog(modal,trip);
    if(fold||id){
      if(!await preview(node,trip))continue;
      if(fold){fold.open=true;continue;}
      if(pending()!==id||node!==byId(id)||!node.matches('button[aria-pressed="false"]:enabled'))continue;
      const panel=node.getAttribute('aria-controls');
      clicked.add(id);
      node.click();
      if(panel&&!reduced.matches)byId(panel)?.animate?.({opacity:[.65,1]},{duration:175,easing:'ease-out'});
      continue;
    }
    await reveal(node,trip);
    if(signal.aborted)return;
    if(!visible(node)||focusNode(t)!==node)continue;
    const heading=node.textContent.trim().split('\n')[0].slice(0,24);
    const field={change:'涨跌幅',price:'最新报价',quote:'走势',valuation:'估值',ownership:'股东动向',
      members:'成分股',capital:'资金流向',research:'研究指标'}[t.spot];
    trip.mark=node;
    trip.arrived=true;
    node.classList.add('ag-mark');
    bar.classList.add('ag-arrived');
    label.textContent='已定位 '+(t.label||field||heading||'站内资料');
    // The reader can now scroll the result. Leaving a live insertion
    // point in an empty composer keeps WebKit repainting on every blink.
    // A draft, composition or user action during the guide takes priority.
    const fieldInput=byId('assistant-input');
    if(!trip.interacted&&document.activeElement===fieldInput&&!fieldInput.value&&!document.hidden){
      const destination=node.matches('a[href],button:enabled,[tabindex="0"]')?node:label;
      if(destination===label)label.tabIndex=-1;
      destination.focus({preventScroll:true});
    }
    track(t,trip);
    return;
  }
  if(signal.aborted)return;
  bar.classList.add('ag-arrived');
  label.textContent='未能定位，已保留当前页面';
  setTimeout(stop,6000);
}

function beforeNavigation(){
  const resume=window.GuanlanPauseOverview?.();
  if(resume){
    const retry=setTimeout(resume,4000);
    window.addEventListener('pagehide',()=>clearTimeout(retry),{once:true});
  }
}

function entrance(url){
  if(url.pathname==='/'&&url.hash){
    const section=url.hash.slice(1);
    const index=url.searchParams.get('index');
    const card=index&&byId('market-select-'+index);
    if(visible(card))return card;
    const tab=byId('section-'+section);
    if(visible(tab))return tab;
    const page=section.split('-')[0];
    const button=Array.from(document.querySelectorAll('.nav [data-main-page]'))
      .find(n=>n.dataset.mainPage===page&&!n.hasAttribute('aria-current'));
    if(button)return button;
  }
  return Array.from(document.querySelectorAll('main a[href],.nav a[href]'))
    .find(a=>a.href===url.href&&visible(a));
}

// Only a confirmed guest may hand off a bounded text transcript. An account
// reopens the stored conversation through its authenticated history endpoint.
function handoff(data,session){
  const time=Date.now();
  try{
    const rows=session.read()?.slice(-6).map(({question,answer})=>({question,answer}));
    const guest=rows&&JSON.stringify(rows).length<=64000?rows:undefined;
    const raw=JSON.stringify({...data,time,guest});
    sessionStorage.setItem(key,raw);
    // A navigation cancelled by the browser must not retain a transcript.
    setTimeout(()=>{
      try{if(sessionStorage.getItem(key)===raw)sessionStorage.removeItem(key);}catch{}
    },30000);
  }catch{}
}
async function visit(t,session,trip){
  // A fragment would give both the browser and the ownership reader control
  // of scroll position. The guide itself will locate the same published card.
  if(t.spot==='ownership')t={...t,href:t.href.replace(/#ownership$/,'')};
  if(t.href==='/valuations/'&&t.spot==='page')t={...t,href:'/#valuations'};
  const url=new URL(t.href,location.origin);
  const initial=here(),x=scrollX,y=scrollY;
  const main=location.pathname==='/'&&url.pathname==='/'&&!url.search&&!location.search;
  const onOverview=initial==='/'||initial.startsWith('/?index=')&&location.hash==='#overview';
  const same=initial===t.href||onOverview&&t.href==='/#overview'||
    t.spot==='ownership'&&initial===t.href+'#ownership'||
    t.spot==='capital'&&initial===t.href+'#stock-flow-tape';
  const entry=!same&&entrance(url);
  if(main||same||visible(entry)){
    dockAlongside(trip);
    if(!reduced.matches)await wait(110);
    if(trip.signal.aborted||here()!==initial)return trip.stop();
    if(visible(entry))await preview(entry,trip);
  }
  if(trip.signal.aborted||here()!==initial)return trip.stop();
  if(!main&&!same){
    const a=document.createElement('a');
    a.href=t.href;a.hidden=true;
    beforeNavigation();
    await wait(0);
    if(trip.signal.aborted||here()!==initial)return trip.stop();
    handoff({href:t.href,spot:t.spot,from:initial.length<=300?initial:undefined},session);
    document.body.append(a);a.click();a.remove();
    return;
  }
  if(!same){
    const changed=new Promise(resolve=>window.addEventListener('hashchange',resolve,{once:true,signal:trip.signal}));
    location.hash=url.hash;
    await Promise.race([changed,wait(300)]);
    if(trip.signal.aborted||here()!==t.href)return trip.stop();
    byId('main')?.classList.add('page-enter');
  }
  await locate(t,async()=>{
    const returning=begin();
    if(!same&&here()===t.href){
      history.back();
      await wait(180);
    }
    if(!returning.signal.aborted&&here()===initial){
      const box=document.scrollingElement;
      await glide([{box,left:scrollX,top:scrollY,x:x-scrollX,y:y-scrollY}],returning);
    }
    returning.stop();
  },trip);
}

export async function resume(sourceHref,session,raw){
  if(!raw||raw.length>65000)return;
  const t=JSON.parse(raw);
  if(!t||!Number.isSafeInteger(t.time)||Math.abs(Date.now()-t.time)>30000||t.spot==='chart'||
     t.href!==here()||!(t.back===true&&t.href==='/'||permitted(t.href,t.back===true?'page':t.spot,sourceHref)))return;
  const rows=t.guest;
  const guest=Array.isArray(rows)&&rows.length<=6&&rows.every(r=>typeof r?.question==='string'&&
    r.question.length<=1000&&typeof r.answer==='string')?rows.map(({question,answer})=>({question,answer})):null;
  if(t.back===true)return session.open(guest);
  const trip=begin();
  await awaitGuideLayout(styled);
  if(trip.signal.aborted||t.href!==here())return trip.stop();
  if(t.href.startsWith('/?code='))root.setAttribute('data-ag-fund','');
  // Set the compact footprint before revealing the transferred conversation.
  // Later in-page changes still animate from the visible rectangle.
  dockAlongside(trip);
  session.open(guest);
  locate({href:t.href,spot:t.spot},()=>{
    const prev=document.querySelector('dialog[open] [data-dialog-back]')||document.querySelector('[data-go-back]');
    if(typeof t.from==='string'&&t.from.length<=300&&/^\/(?!\/)/.test(t.from))
      handoff({href:t.from,back:true},session);
    if(prev){
      beforeNavigation();
      prev.click();
    }else if(history.length>1&&document.referrer&&new URL(document.referrer).origin===location.origin){
      beforeNavigation();
      history.back();
    }
  },trip).catch(trip.stop);
}

export function attach(turn,event,sourceHref,session,fresh,cancelFollow){
  const guide=event.progress?.guide;
  if(!Array.isArray(guide?.targets)||guide.targets.length>6||turn.response.querySelector('.ag-actions'))return;
  const actions=el('div','ag-actions');
  const launches=[],charts=[];
  async function start(go,auto,chartList,target){
    if(go.disabled||auto&&!fresh()||document.hidden)return;
    const previous=widget.closest('dialog[open]');
    const compact=root.classList.contains('ag-guiding');
    const trip=begin();
    trip.go=go;
    if(compact)dockAlongside(trip);
    if(previous?.classList.contains('cycle-dialog')){
      place(document.body);
      previous.close();
    }else if(previous)mountDialog(previous,trip);
    const valid=()=>!trip.signal.aborted&&turn.response.isConnected&&!document.hidden&&
      (!auto||fresh())&&!document.querySelector('.cycle-dialog[open]');
    go.disabled=true;
    try{
      await awaitGuideLayout(styled);
      if(!valid())return trip.stop();
      cancelFollow?.();
      if(!await preview(go,trip)||!valid())return trip.stop();
      if(chartList){
        dockAlongside(trip);
        await viewChart(chartList,trip,valid,chartList.length>1);
      }else await visit(target,session,trip);
    }catch{
      if(!trip.signal.aborted)go.textContent=target?'重试 '+target.label:'重试双图';
      trip.stop();
    }finally{go.disabled=false;}
  }
  for(const raw of guide.targets){
    if(!raw||!permitted(raw.href,raw.spot,sourceHref)||typeof raw.label!=='string'||!raw.label||raw.label.length>50)continue;
    const t={...raw,label:raw.label.replace(/[ \t　]+[·•][ \t　]+/g,' ')};
    const isChart=t.spot==='chart';
    const chart=isChart&&chartOf(t,event,sourceHref);
    if(isChart&&!chart)continue;
    const label=isChart?'看图 '+t.label:'定位 '+t.label;
    const card=isChart&&Array.from(turn.response.querySelectorAll('.av-card')).find(
      e=>e.getAttribute('aria-label')===chart.row.name+' '+chart.row.metric&&!e.querySelector('.ag-open'));
    const launch=auto=>start(go,auto,chart?[chart]:null,t);
    const go=button(card?'放大看图':label,()=>launch(false),'ag-open');
    if(chart)charts.push(chart);
    go.title=(isChart?'打开交互图并定位 '+t.day+' ':'打开站内页面 ')+t.label;
    if(card){
      go.setAttribute('aria-label',label);
      const about=card.querySelector('.av-about');
      if(about){
        const footer=el('div','ag-footer');
        about.before(footer);
        footer.append(about,go);
      }
    }
    if(!go.parentNode)actions.append(go);
    launches.push(launch);
  }
  if(!launches.length)return;
  const message=turn.response.querySelector('.assistant-message');
  if(charts.length===2&&charts.every(c=>!c.sampled&&c.values.length>1)){
    const both=button('双图比较',()=>start(both,false,charts),'ag-open ag-both');
    const host=message?.querySelector('.av-intro');
    if(host)host.append(both);
    else actions.prepend(both);
  }
  if(actions.childNodes.length)message?.after(actions);
  if(guide.auto===true&&guide.targets.length===1&&launches.length===1&&fresh()){
    requestAnimationFrame(()=>launches[0](true));
  }
}


function guideControlGeometry(){
  const center=e=>{
    const box=e?.getBoundingClientRect();
    return box?.height?box.top+box.height/2:null;
  };
  return {field:center(document.getElementById('assistant-input')),bar:center(document.getElementById('assistant-send'))};
}

const guideParts=new WeakMap();
function moveGuidePart(item,frames,options){
  const running=guideParts.get(item);
  guideParts.delete(item);
  return running||item.animate(frames,options);
}

function moveGuidePanel(start,element,frames,options){
  if(!frames[0]?.transform||typeof DOMMatrixReadOnly==='undefined')return element.animate(frames,options);
  const m=new DOMMatrixReadOnly(frames[0].transform);
  if(Math.abs(m.d-1)<.06||m.d<.2||m.d>4||m.a<.2||m.a>4)return element.animate(frames,options);
  const height=element.offsetHeight,parts=[];
  const end=guideControlGeometry();
  const distance=key=>start[key]!=null&&end[key]!=null?Math.max(-60,Math.min(60,start[key]-end[key])):0;
  // Leave a visible inset below Send when the compact composer grows.
  const delta=Math.min(distance('field'),Math.max(0,distance('bar'))+7);
  const timing={...options,duration:246,easing:'cubic-bezier(.28,.1,.25,1)'};
  // Counter the panel's vertical scaling. Keep the header at the top and the input at the bottom.
  for(const item of element.children){
    const top=item.classList.contains('assistant-header'),thread=item.classList.contains('assistant-thread');
    if(!top&&!thread&&!item.classList.contains('assistant-form'))continue;
    const topAligned=top||(thread&&m.d<1&&item.scrollTop<1);
    const edge=topAligned?-item.offsetTop:height-item.offsetTop-item.offsetHeight;
    const steps=Array.from({length:13},(_,i)=>{
      const t=i/12,sx=m.a+(1-m.a)*t,sy=m.d+(1-m.d)*t;
      const shift=delta*(1-t);
      const frame={transformOrigin:topAligned?'50% 0':'50% 100%',opacity:1-(thread ? .8 : top ? .4 : .82)*(1-t),
        transform:'translateY('+((1-1/sy)*edge+(topAligned?0:shift/sy))+'px) scale('+(1/sx)+','+(1/sy)+')'};
      if(thread&&m.d<1){
        const hidden=Math.max(0,height*(1-sy)-shift)+'px';
        frame.clipPath=topAligned?'inset(0 0 '+hidden+' 0)':'inset('+hidden+' 0 0 0)';
      }
      return frame;
    });
    const part=item.animate(steps,timing);
    guideParts.set(item,part);parts.push([item,part]);
  }
  const slide=element.animate(frames,timing);
  const cleanup=()=>{
    for(const [item,part]of parts){
      if(guideParts.get(item)===part)guideParts.delete(item);
      if(part.playState==='running')part.cancel();
    }
  };
  slide.finished.then(cleanup,cleanup);
  return slide;
}

let guideStylesReady;
function awaitGuideLayout(ready){
  // Resolve on stylesheet load or error. Release the timer when the sheet wins.
  return guideStylesReady ||= new Promise(resolve=>{
    const limit=setTimeout(resolve,4000);
    const done=()=>{clearTimeout(limit);resolve();};
    ready.then(done,done);
  });
}
