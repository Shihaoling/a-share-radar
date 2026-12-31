/* Daily cash amounts are integral CNY or HKD. Never add the two currencies. */
(() => {
  'use strict';
  const choices = [
    ['main','主力资金','亿元'], ['medium','中单','亿元'],
    ['small','小单','亿元'], ['south','南向资金','亿港元']
  ];
  let selected='main', span=1, pinned='', last;
  const money=n=>num(n/1e8,2);
  const delta=n=>(n>0?'+':'')+(n!==0&&Math.abs(n)<500000?num(n/1e8,4):money(n));
  const valid=r=>r && [r.buy,r.sell,r.net].every(Number.isSafeInteger) &&
    r.buy>=0 && r.sell>=0 && r.buy-r.sell===r.net;
  function entry(row,key){
    if(key==='south'){
      const r=row.south;
      if(r?.date!==row.date || r.currency!=='HKD' || !valid(r) || !valid(r.sh) || !valid(r.sz) ||
        r.buy!==r.sh.buy+r.sz.buy || r.sell!==r.sh.sell+r.sz.sell)return null;
      return r;
    }
    const a=row.a;
    return a?.date===row.date && a.currency==='CNY' && valid(a[key]) ? a[key] : null;
  }
  function total(days,key){
    const rows=days.filter(day=>key!=='south'||!(day.south?.closed===true&&day.south.date===day.date))
      .map(day=>entry(day,key));
    if(!rows.length)return {message:'休市'};
    if(rows.some(row=>!row))return {message:days.length>1?'数据未齐':'待披露'};
    const sum=field=>rows.reduce((acc,row)=>acc+row[field],0);
    return {net:sum('net'),buy:sum('buy'),sell:sum('sell'),count:rows.length};
  }
  const signed=n=>h('b',{class:'numeric '+sign(n)},delta(n));
  const combined=(a,b)=>Number.isFinite(a.net)&&Number.isFinite(b.net)?[signed(a.net+b.net),' 亿元']:'—';
  function render(root,packet){
    if(!packet){
      root.replaceChildren(h('p',{class:'inline-note'},publications.get('dailyFlows')?.failures?'暂时无法获取日表':'正在读取盘后数据…'));
      return;
    }
    if(last===packet)return;
    const all=packet.history;
    if(!Array.isArray(all)||!all.length||!all.every((row,i)=>row&&dateKey(row.date)&&(!i||row.date>all[i-1].date)))return;
    function paint(focus){
      const until=pinned?all.findIndex(row=>row.date===pinned):-1;
      const end=until<0?all.length-1:until;
      if(span>end+1)span=1;
      const days=all.slice(end+1-span,end+1), day=days.at(-1);
      const totals=Object.fromEntries(choices.map(([key])=>[key,total(days,key)]));
      const date=h('select',{'aria-label':'资金统计截止日期',id:'flow-date',onChange:e=>{
        pinned=e.target.value===all.at(-1).date?'':e.target.value;paint('flow-date');
      }},[...all].reverse().map(row=>h('option',{value:row.date},row.date)));
      date.value=day.date;
      const periods=h('div',{class:'flow-periods',role:'group','aria-label':'累计交易日'},
        [1,5,10,20,60].map(n=>h('button',{type:'button',id:'flow-n'+n,'aria-pressed':String(span===n),
          disabled:n>end+1,onClick:()=>{if(span!==n){span=n;paint('flow-n'+n);}}},n===1?'单日':n+' 日')));
      const cards=h('div',{class:'flow-cards',role:'group','aria-label':'选择下方图表'},
        choices.map(([key,title,unit])=>{
          const value=totals[key];
          return h('button',{type:'button',class:'flow-stat',id:'flow-'+key,'aria-pressed':String(selected===key),
              'aria-controls':'flow-chart',onClick:()=>{if(selected!==key){selected=key;paint('flow-'+key);}}},
            h('span',{class:'flow-name'},h('strong',{},title),h('small',{},key==='south'?'港股通':'沪深')),
            value.message?h('span',{class:'flow-nodata'},value.message):[
              h('span',{class:'flow-money'},signed(value.net),h('small',{},unit)),
              h('span',{class:'flow-legs'},h('span',{},'买入 ',money(value.buy)),h('span',{},'卖出 ',money(value.sell)))]);
        }));
      // Bars always show individual sessions. Moving the cursor does not change the selected window.
      const [,label,unit]=choices.find(c=>c[0]===selected);
      const visible=all.slice(Math.max(0,end+1-Math.max(20,span)),end+1);
      const points=visible.map(d=>({day:d,amount:entry(d,selected)}));
      const scale=Math.max(1,...points.map(p=>Math.abs(p.amount?.net||0)));
      const readout=h('span',{class:'flow-readout'});
      const bars=h('div',{class:'flow-bars',role:'group','aria-label':label+'每日净买入'});
      const message=p=>p.day.south?.closed&&selected==='south'?'休市':
        p.day.date===packet.target_session?'待披露':'未采集到数据';
      let active=-1;
      const show=i=>{
        if(i===active||!points[i])return;
        if(active>=0){
          bars.children[active].classList.remove('is-read');
          bars.children[active].tabIndex=-1;
        }
        const p=points[i];
        readout.replaceChildren(p.day.date+'　',...(p.amount?[signed(p.amount.net),' '+unit]:[h('span',{class:message(p)==='休市'?'':'up'},message(p))]));
        bars.children[i].classList.add('is-read');
        bars.children[i].tabIndex=0;
        active=i;
      };
      points.forEach((p,i)=>{
        const n=p.amount?.net;
        const bar=h('button',{type:'button',class:'flow-bar '+(p.amount?sign(n):'gap'),
          'aria-label':p.day.date+' '+(p.amount?delta(n)+unit:message(p)),
          onPointerEnter:()=>show(i),onClick:()=>show(i),onFocus:()=>show(i),
          onKeydown:e=>{
            if(!['ArrowRight','ArrowLeft','Home','End'].includes(e.key))return;
            e.preventDefault();
            const next=e.key==='Home'?0:e.key==='End'?points.length-1:i+(e.key==='ArrowLeft'?-1:1);
            bars.children[next]?.focus({preventScroll:true});
          }},p.amount?h('i',{style:'height:'+(n?Math.max(1.8,46*Math.abs(n)/scale):0)+'%'}):h('span',{},'–'));
        bar.tabIndex=-1;
        bars.append(bar);
      });
      show(points.length-1);
      bars.addEventListener('pointerleave',e=>{
        if(e.pointerType!=='mouse')return;
        const focused=Array.prototype.indexOf.call(bars.children,document.activeElement);
        show(focused<0?points.length-1:focused);
      });
      bars.addEventListener('pointermove',e=>{
        if(e.pointerType==='mouse')return;
        const bounds=bars.getBoundingClientRect();
        show(Math.max(0,Math.min(points.length-1,Math.floor(points.length*(e.clientX-bounds.left)/bounds.width))));
      });
      const axis=h('div',{class:'flow-axis'});
      for(const i of (span===60?[0,20,39,59]:[0,visible.length-1]))
        axis.append(h('span',{},visible[i].date.slice(5)));
      const chart=h('div',{id:'flow-chart',class:span===60?'flow-wide':''},
        h('div',{class:'flow-chart-head'},h('strong',{},label+' 每日净买入'),readout),bars,axis);
      const received=points.filter(p=>p.amount).length;
      const closed=selected==='south'?points.filter(p=>p.day.south?.closed===true).length:0;
      const pending=visible.length-received-closed;
      if(span===60||pending||closed){
        const status=[received+' 日有数据',closed?closed+' 日休市':'',pending?pending+' 日待补齐':''];
        chart.append(h('div',{class:'flow-completeness'},status.filter(Boolean).join('　')));
      }
      const counts=days.map(d=>d.a?.matched).filter(Number.isInteger);
      const coverage=counts.length===span?[...new Set([Math.min(...counts),Math.max(...counts)])].join('–')+' 只':'样本待齐';
      const parts=totals.south.message?totals.south.message:['沪 ',signed(days.reduce((n,d)=>n+(d.south.sh?.net||0),0)),
        '　深 ',signed(days.reduce((n,d)=>n+(d.south.sz?.net||0),0)),' 亿港元'];
      const info=h('details',{class:'flow-info','data-reader-key':'daily-flow-method'},
        h('summary',{},'统计口径与明细'),
        h('p',{},'沪深每日覆盖 ',coverage,'。净买入为买入额减卖出额。主力按大单与特大单合计估算，订单大小无法识别投资者身份。'),
        h('p',{},'按单笔金额分档，小单低于 5 万元，中单为 5 万至不足 20 万元，20 万元及以上计入主力估算。仅计沪深 A 股及境内存托凭证，北交所分档口径有差异。'),
        h('p',{},'港股通净买入　',parts,'。南向合并沪深两路，按港元独立统计。按沪深交易日累计，南向休市日跳过，数据缺失时不计算累计值。'),
        h('a',{href:'https://tushare.pro/document/2?doc_id=170',target:'_blank',rel:'noopener noreferrer'},'个股分档说明 ↗'),
        h('a',{href:'https://www.hkex.com.hk/Mutual-Market/Stock-Connect/Statistics/Historical-Daily?sc_lang=zh-HK',target:'_blank',rel:'noopener noreferrer'},'港交所每日数据 ↗'));
      info.open=Boolean(root.querySelector('details[open]'));
      const range=span===1?'单日净买入':days[0].date+' 至 '+day.date+' 累计净买入';
      const head=h('header',{class:'flow-head'},h('strong',{class:'order-post-title'},'沪深与南向'),periods,date);
      root.replaceChildren(head,h('div',{class:'flow-caption'},h('span',{},range),h('span',{},'中小单合计 ',combined(totals.medium,totals.small))),cards,chart,info);
      if(focus)root.querySelector('#'+focus)?.focus({preventScroll:true});
    }
    paint();
    last=packet;
  }
  // Snapshot, minute series and post-close book are published independently.
  const tiers=[['main','主力'],['extra','超大单'],['large','大单'],['medium','中单'],['small','小单']];
  const modeButton=(title,onClick)=>h('button',{type:'button',onClick},title);
  const modes=(label,items)=>h('div',{class:'order-tabs',role:'group','aria-label':label},items);
  const setActive=(group,i)=>Array.from(group.children).forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
  const symbol='https://data.eastmoney.com/zjlx/dpzjlx.html';
  let panel,daily,intraday,book,live,busy=false,failed=false,next=0,version='',pick=0,period=0,view=0;
  let inspecting=false;
  function clock(){
    const date=new Date(Date.now()+28800000).toISOString();
    const day=date.slice(0,10),hm=date.slice(11,16);
    const trading=expectedIndexSession('CN');
    const open=trading&&(hm>='09:30'&&hm<='11:30'||hm>='13:00'&&hm<'15:00');
    return {day,hm,trading,open};
  }
  function check(p){
    const series=(rows,limit,pattern)=>Array.isArray(rows)&&rows.length<=limit&&rows.every((row,i)=>
      Array.isArray(row)&&row.length===6&&pattern.test(row[0])&&(!i||rows[i-1][0]<row[0])&&row.slice(1).every(Number.isSafeInteger));
    if(p?.schema_version!==1||!dateKey(p.date)||p.currency!=='CNY'||p.source!==symbol||
        p.columns?.join()!=='main,extra,large,medium,small'||!series(p.points,240,/^\d\d:\d\d$/)||
        !series(p.samples||[],245,/^\d\d:\d\d:\d\d$/)||!series(p.history,20,/^\d{4}-\d\d-\d\d$/))return false;
    const snap=p.snapshot,o=snap?.orders;
    return !snap||(/^\d\d:\d\d:\d\d$/.test(snap.as_of)&&tiers.every(([k])=>valid(o?.[k]))&&
      ['buy','sell','net'].every(k=>o.main[k]===o.large[k]+o.extra[k]));
  }
  function sessionOffset(stamp){
    const [h,m,sec=0]=stamp.split(':').map(Number);
    return h*60+m+sec/60-(h>=13?660:570);
  }
  // Only the visible overview may contact these two public paths. Nothing
  // is uploaded to the site, put into local storage or sent with credentials.
  const feed='https://emdatah5.eastmoney.com/dc/ZJLX/';
  const directURLs={
    snapshot:feed+'getZDYLBData?fields=f12,f13,f14,f62,f66,f72,f78,f84,f64,f65,f70,f71,f76,f77,f82,f83,f124&pn=1&pz=60&fid=f3&po=1&fs=b:MK0010',
    points:feed+'getZJLKXData?secid=1.000001&secid2=0.399001&lmt=0&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56'
  };
  let cloud,visible=false,nearby=true,directDay='',blockedUntil=0,pendingDirect;
  const retry={snapshot:0,points:0};
  function ensure(ok){if(!ok)throw Error('行情校验失败');}
  function yuan(n){
    ensure(typeof n==='number'&&Number.isFinite(n)&&Math.abs(n)<=1e14);
    return Math.round(n);
  }
  function consistent(a,b){
    ensure(Math.abs(a-b)<=Math.max(65536,1e-6*Math.max(Math.abs(a),Math.abs(b))));
  }
  function exchangeRows(data){
    const rows=data?.diff;
    ensure(Array.isArray(rows)&&rows.length===data.total&&rows.length>=2&&rows.length<=60);
    const diff=rows.filter(r=>r.f13===1&&r.f12==='000001'||r.f13===0&&r.f12==='399001');
    ensure(diff.length===2&&diff.every(r=>r.f14===(r.f13===1?'上证指数':'深证成指')));
    return {diff};
  }
  function directSnapshot(data,day,now){
    const rows=data?.diff;
    ensure(rows?.length===2&&rows.some(r=>r.f13===1&&r.f12==='000001')&&rows.some(r=>r.f13===0&&r.f12==='399001'));
    const stamps=rows.map(r=>r.f124);
    ensure(stamps.every(t=>Number.isSafeInteger(t)&&now-t*1000>=-6000&&now-t*1000<=60000)&&Math.abs(stamps[0]-stamps[1])<=12);
    const clocks=stamps.map(t=>new Date(t*1000+28800000).toISOString().slice(0,19));
    ensure(clocks.every(t=>t.slice(0,10)===day&&/^(09:(?:3\d|4\d|5\d)|10:[0-5]\d|11:(?:[0-2]\d|30)|1[34]:[0-5]\d|15:00)/.test(t.slice(11))));
    return {as_of:clocks.sort()[0].slice(11),orders:cashOrders(rows)};
  }
  function cashOrders(rows){
    const orders={};
    for(const [i,offset] of [64,70,76,82].entries()){
      let buy=0,sell=0;
      for(const r of rows){
        const [b,s,n]=[0,1,2].map(j=>yuan(r['f'+(offset+j)]));
        ensure(b>=0&&s>=0);
        consistent(b-s,n);
        buy+=b;sell+=s;
      }
      orders[tiers[i+1][0]]={buy,sell,net:buy-sell};
    }
    for(const r of rows){
      ensure(r.f64+r.f70+r.f76+r.f82>0);
      consistent(yuan(r.f62),yuan(r.f66)+yuan(r.f72));
    }
    const buy=orders.extra.buy+orders.large.buy,sell=orders.extra.sell+orders.large.sell;
    orders.main={buy,sell,net:buy-sell};
    return orders;
  }
  function directPoints(data,day,hm){
    const lines=data?.klines;
    ensure(data?.code==='000001'&&data.market===1&&Array.isArray(lines)&&lines.length>0&&lines.length<=240);
    const rows=[];
    for(const line of lines){
      const [d,...raw]=line.split(','),slot=d.slice(11);
      ensure(d.slice(0,11)===day+' '&&d.length===16&&/^\d\d:[0-5]\d$/.test(slot)&&
        ((slot>='09:31'&&slot<='11:30')||(slot>='13:01'&&slot<='15:00')));
      if(slot>hm){ensure(sessionOffset(slot)<=sessionOffset(hm)+1);continue;}
      ensure(!rows.length||slot>rows.at(-1)[0]);
      ensure(raw.length>=5&&raw.slice(0,5).every(s=>/^-?\d+(?:\.\d+)?$/.test(s)));
      const [main,small,medium,large,extra]=raw.slice(0,5).map(v=>yuan(Number(v)));
      consistent(main,extra+large);
      rows.push([slot,main,extra,large,medium,small]);
    }
    ensure(rows.length);
    return rows;
  }
  function combine(a,b,limit){
    const rows=new Map([...a,...b].map(r=>[r[0].slice(0,5),r]));
    return [...rows.values()].sort((x,y)=>x[0].localeCompare(y[0])).slice(-limit);
  }
  function mergeCash(saved,incoming,direct=false){
    if(!saved||saved.date!==incoming.date)return incoming;
    const out={...incoming};
    // Older HTTP responses must not replace a more recent observation.
    if((saved.snapshot?.as_of||'')>(incoming.snapshot?.as_of||''))out.snapshot=saved.snapshot;
    out.samples=combine(incoming.samples||[],saved.samples||[],245);
    if(out.snapshot){
      const row=[out.snapshot.as_of,...tiers.map(([k])=>out.snapshot.orders[k].net)];
      out.samples=combine(out.samples,[row],245);
    }
    out.points=direct?combine(incoming.points,saved.points,240):combine(saved.points,incoming.points,240);
    return out;
  }
  function behind(p,day,key,now){
    const stamp=p?.date===day&&(key==='snapshot'?p.snapshot?.as_of:p.points?.at(-1)?.[0]);
    return now-Date.parse(day+'T'+(stamp||'09:30:00')+'+08:00')>60000;
  }
  function canRead(){
    if(!visible||document.hidden||view||!panel?.isConnected||!clock().open)return false;
    const box=panel.getBoundingClientRect();
    return box.width>0&&box.height>0&&box.bottom>0&&box.top<window.innerHeight;
  }
  function contactNeeded(p,day,now){
    // Normal minute bars trail the live cash quote until the first poll.
    // Their expected delay must never expose a visitor's network address.
    return behind(p,day,'snapshot',now)&&behind(p,day,'points',now);
  }
  function indexNeedsQuote(){
    const {day,open,hm}=clock();
    return open&&hm!=='11:30'&&window.GuanlanIndexOrders?.needs(day,Date.now());
  }
  async function refreshDirect(){
    const {day,hm}=clock(),now=Date.now();
    if(pendingDirect||now<blockedUntil||hm==='11:30')return;
    const aggregate=canRead()&&contactNeeded(cloud,day,now);
    if(!aggregate&&!indexNeedsQuote())return;
    if(day!==directDay){directDay=day;retry.snapshot=retry.points=0;}
    const missing=(aggregate?Object.keys(directURLs):['snapshot']).filter(k=>now>=retry[k]);
    if(!missing.length)return;
    const data={};
    for(const key of missing){
      if(Date.now()<blockedUntil||!(aggregate&&canRead()||key==='snapshot'&&indexNeedsQuote()))break;
      retry[key]=Date.now()+(key==='snapshot'?29000:59000);
      const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),5500);
      pendingDirect=controller;
      try{
        const response=await fetch(directURLs[key],{credentials:'omit',referrerPolicy:'no-referrer',redirect:'error',
          cache:'no-store',mode:'cors',signal:controller.signal});
        if([401,403,429].includes(response.status)){
          blockedUntil=response.status===429?Date.now()+300000:Date.parse(day+'T16:00:00+08:00');
          break;
        }
        ensure(response.ok);
        const text=await response.text();
        ensure(text.length<=90000);
        const q=JSON.parse(text);
        ensure(q.rc===0);
        if(key==='snapshot'&&indexNeedsQuote()){
          try{window.GuanlanIndexOrders.receive(q.data,day,Date.now(),cashOrders);}catch{/* Ignore a broken index only. */}
        }
        if(aggregate)data[key]=key==='snapshot'?directSnapshot(exchangeRows(q.data),day,Date.now()):directPoints(q.data,day,hm);
      }catch{retry[key]=canRead()||key==='snapshot'&&indexNeedsQuote()?Date.now()+58000:0;}
      finally{clearTimeout(timer);pendingDirect=null;}
    }
    if((!data.snapshot&&!data.points)||!canRead()||clock().day!==day)return;
    const old=live?.date===day?live:{schema_version:1,currency:'CNY',date:day,source:symbol,columns:tiers.map(t=>t[0]),history:live?.history||[],points:[]};
    const p=mergeCash(old,{...old,...data,collected_at:new Date().toISOString()},true);
    if(check(p))live=p;
  }
  function intradayRows(p){
    const rows=new Map((p.samples||[]).map(r=>[r[0].slice(0,5),r]));
    for(const row of p.points)rows.set(row[0],row);
    const result=[...rows.values()].sort((a,b)=>a[0].localeCompare(b[0]));
    // The newest timestamped quote can be ahead of the last completed bar.
    const last=result.at(-1),sample=p.samples?.at(-1);
    if(last?.[0].length===5&&sample&&sample[0]>last[0]+':00')result.push(sample);
    return result;
  }
  function displayQuote(p,now=0){
    const snap=p?.snapshot;
    const daily=p?.history.at(-1),bar=p?.points.at(-1);
    const closed=daily&&daily[0]===p.date;
    const stamp=closed?'15:00:00':bar&&bar[0]+':00';
    // Do not combine net-only observations with gross legs from an older quote.
    if(stamp&&(!snap||closed&&p.closing==='net'||sessionOffset(stamp)-sessionOffset(snap.as_of)>1||
        now&&stamp>snap.as_of&&behind(p,p.date,'snapshot',now)||
        stamp>='13:00'&&snap.as_of<'13:00'||stamp==='15:00:00'&&snap.as_of<stamp)){
      return {stamp,netOnly:closed?daily:bar};
    }
    return {stamp:snap?.as_of,snap};
  }
  function plotRows(p,period,quote){
    const rows=period?p.history:intradayRows(p);
    if(quote.stamp!=='15:00:00')return rows;
    // During the auction, one of the three official feeds can still carry
    // the pre-auction balance. Render the same observation as the table;
    // do not change the provider's raw series or add a missing daily row.
    const nets=quote.snap?tiers.map(([k])=>quote.snap.orders[k].net):quote.netOnly?.slice(1);
    if(!nets)return rows;
    const last=rows.at(-1)?.[0];
    if(period&&last!==p.date)return rows;
    const replace=period||last?.slice(0,5)==='15:00';
    return [...(replace?rows.slice(0,-1):rows),[period?p.date:'15:00',...nets]];
  }
  function minuteCursor(points,width){
    // Keep the path continuous. Only the cursor visits missing minute slots.
    const cursor=[];
    let prev=0;
    for(const row of points){
      const next=Math.floor(sessionOffset(row.label));
      for(let slot=prev+1;slot<next;slot++){
        const mins=slot+(slot<=120?570:660);
        const label=[Math.floor(mins/60),mins%60].map(n=>String(n).padStart(2,'0')).join(':');
        cursor.push({label,x:slot*width/240,n:null});
      }
      cursor.push(row);
      prev=next;
    }
    return cursor;
  }
  function graph(rows,isLive,tabs){
    const label=tiers[pick][1]+'净流入';
    const readout=h('span',{class:'flow-readout'});
    const head=h('div',{class:'flow-chart-head'},h('strong',{},label),tabs,readout);
    const wrap=h('div',{class:'order-graph'},head);
    if(!rows.length){
      wrap.append(h('p',{class:'inline-note'},period?'日度数据待更新':'等待首笔分时数据'));
      return wrap;
    }
    const w=520,ht=156,shown=rows.map((r,i)=>({label:r[0],n:r[pick+1],x:period?
      (i+.5)*w/rows.length:Math.min(w-3,Math.max(3,sessionOffset(r[0])*w/240))}));
    const high=Math.max(0,...shown.map(r=>r.n)),low=Math.min(0,...shown.map(r=>r.n)),span=Math.max(1,high-low);
    const y=n=>8+(high-n)/span*(ht-16),zero=y(0);
    const graphic=s('svg',{viewBox:'0 0 '+w+' '+ht,preserveAspectRatio:'none','aria-hidden':'true'});
    for(const yy of [8,ht/2,ht-8,zero])graphic.append(s('line',{x1:0,x2:w,y1:yy,y2:yy,class:yy===zero?'ord-zero':'ord-grid'}));
    if(period){
      for(const r of shown)graphic.append(s('rect',{x:r.x-7,width:14,y:Math.min(zero,y(r.n)),rx:2,
        height:Math.max(.6,Math.abs(zero-y(r.n))),fill:'currentColor',class:sign(r.n)}));
    }else{
      const path='M'+shown.map(r=>r.x.toFixed(1)+' '+y(r.n).toFixed(1)).join(' L');
      graphic.append(s('path',{d:path+' L'+shown.at(-1).x+' '+zero+' L'+shown[0].x+' '+zero+' Z',class:'ord-area'}),
        s('path',{d:path,class:'ord-line','vector-effect':'non-scaling-stroke'}));
      const last=shown.at(-1);
      graphic.append(s('circle',{cx:last.x,cy:y(last.n),r:3.4,class:isLive?'ord-pulse':'ord-tip'}));
    }
    const guide=s('line',{class:'ord-guide',y1:0,y2:ht});
    const dot=s('circle',{class:'ord-tip',r:3.6});
    graphic.append(guide,dot);
    const cursor=period?shown:minuteCursor(shown,w);
    const plot=h('div',{class:'ord-plot',tabindex:0,role:'slider','aria-label':label+'，亿元',
      'aria-valuemin':1,'aria-valuemax':cursor.length},graphic);
    let i=cursor.length-1;
    function show(at,active){
      i=Math.max(0,Math.min(at,cursor.length-1));
      const row=cursor[i],stamp=row.label,missing=row.n===null;
      if(missing)readout.replaceChildren(stamp+'  ',h('b',{class:sign(1)},'未采集到数据'));
      else readout.replaceChildren(stamp+'  ',signed(row.n),' 亿元');
      plot.setAttribute('aria-valuenow',i+1);
      plot.setAttribute('aria-valuetext',stamp+' '+(missing?'未采集到数据':delta(row.n)+' 亿元'));
      guide.setAttribute('x1',row.x);guide.setAttribute('x2',row.x);
      if(!missing){dot.setAttribute('cx',row.x);dot.setAttribute('cy',y(row.n));}
      guide.setAttribute('visibility',active?'visible':'hidden');
      dot.setAttribute('visibility',active&&!missing?'visible':'hidden');
    }
    function move(e){
      const box=plot.getBoundingClientRect(),x=(e.clientX-box.left)/box.width*w;
      const at=cursor.reduce((j,r,k)=>Math.abs(r.x-x)<Math.abs(cursor[j].x-x)?k:j,0);
      show(at,true);
    }
    function reset(){inspecting=false;show(cursor.length-1,false);if(!version)paintLive();}
    plot.addEventListener('pointerdown',e=>{inspecting=true;plot.setPointerCapture?.(e.pointerId);move(e);});
    plot.addEventListener('pointermove',move);
    plot.addEventListener('pointerup',()=>{inspecting=false;});
    plot.addEventListener('pointercancel',reset);
    plot.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')reset();});
    plot.addEventListener('blur',reset);
    plot.addEventListener('keydown',e=>{
      const to={ArrowRight:i+1,ArrowLeft:i-1,Home:0,End:cursor.length-1}[e.key];
      if(Number.isInteger(to)){e.preventDefault();inspecting=true;show(to,true);}
    });
    show(i,false);
    const axis=period?[rows[0][0].slice(5),rows.at(-1)[0].slice(5)]:['09:30','10:30','11:30 / 13:00','14:00','15:00'];
    wrap.append(plot,h('div',{class:'flow-axis'},axis.map(t=>h('span',{},t))));
    return wrap;
  }
  function paintLive(force=false){
    if(!intraday||view)return;
    const {day,hm,trading,open}=clock();
    if(inspecting&&!force&&(!trading||live?.date===day)){version='';return;}
    const p=live&&live.date<=day&&(!trading||live.date===day)?live:null;
    const now=Date.now();
    const quote=displayQuote(p,now);
    const {stamp,snap,netOnly}=quote;
    const viaBrowser=Boolean(p&&stamp&&(p.date!==cloud?.date||stamp>(displayQuote(cloud,now).stamp||'')));
    const stale=Boolean(stamp&&open&&Date.now()-Date.parse(day+'T'+stamp+'+08:00')>60000);
    const fresh=Boolean(open&&stamp&&!stale&&(!failed||viaBrowser));
    const lastDay=p?.date!==day;
    const checking=stamp==='15:00:00'&&!lastDay&&(p?.closing==='pending'||!p?.closing&&hm<'15:02');
    const status=failed&&!viaBrowser?'更新暂缓':!p||!stamp?'等待更新':lastDay?'最近交易日':stale?'数据延迟':fresh&&viaBrowser?'盘中 直连':
      hm>='15:00'?(checking?'收盘核对中':stamp==='15:00:00'?'已收盘':'等待收盘数据'):open?(stamp?'盘中':'等待更新'):'午间休市';
    const signature=[p?.collected_at,p?.points?.length,Boolean(live),status,pick,period,day,stamp].join('|');
    if(!force&&version===signature)return;
    version=signature;
    const previous=intraday.contains(document.activeElement)?document.activeElement.id:null;
    const tabs=modes('资金流向图周期',[modeButton('分时',()=>choose(pick,0)),modeButton('近20日',()=>choose(pick,1))]);
    tabs.children[0].id='order-minutes';tabs.children[1].id='order-days';
    setActive(tabs,period);
    const caption=h('div',{class:'flow-caption'},h('span',{class:fresh?'ord-status on':'ord-status'},
      status+' '+(p?.date||day)+(stamp?' '+stamp:'')+' 沪深两市'));
    if(!p){
      const wait=failed?'分时资金暂时无法读取':live?'等待当日首笔沪深资金数据':'正在读取沪深资金流向…';
      intraday.replaceChildren(caption,h('p',{class:'inline-note'},wait));
      return;
    }
    const rows=plotRows(p,period,quote);
    const last=rows.at(-1)?.[0];
    const delayed=!period&&last&&open&&sessionOffset(hm)-sessionOffset(last)>3;
    const table=h('div',{class:'order-table',role:'group','aria-label':'当日累计资金流向，亿元'},
      h('div',{class:'ord-row ord-label'},['亿元','流入','流出','净流入'].map(t=>h('span',{},t))));
    for(const [i,[key,title]] of tiers.entries()){
      const r=snap?.orders[key];
      const net=r?.net??netOnly?.[i+1];
      table.append(h('button',{type:'button',class:'ord-row',id:'order-'+key,onClick:()=>choose(i,period),
        'aria-pressed':String(i===pick),'aria-controls':'order-figure'},
        h('span',{},title),h('span',{},r?money(r.buy):'—'),h('span',{},r?money(r.sell):'—'),
        Number.isSafeInteger(net)?signed(net):h('span',{},'—')));
    }
    function choose(i,n){inspecting=false;pick=i;period=n;paintLive(true);}
    const info=h('details',{class:'flow-info','data-reader-key':'order-flow-method'},
      h('summary',{},'东方财富 统计口径'),
      h('p',{},'沪深两市，单位为人民币亿元。主力为超大单与大单之和，不重复计入。表格是当日累计额，净流入为流入减流出。'),
      h('p',{},'分时曲线显示当日累计净流入，缺报时用实际采到的同源快照补充。收盘核对期间，图表末点与表格同步，金额可能随集合竞价结算更新。近 20 日显示每天收盘净额。盘后统计另按个股分档汇总，口径可能有差异。'),
      h('p',{},'盘中云端数据落后超过 1 分钟，查看本卡片时会尝试直连东方财富。直连结果只保留在本页。'),
      h('a',{href:symbol,target:'_blank',rel:'noopener noreferrer'},'查看大盘资金流向 ↗'));
    info.open=Boolean(intraday.querySelector('details[open]'));
    const note=netOnly?'仅有净额，流入和流出待更新':!snap?(failed?'暂时无法读取分档资金':'正在等待当日资金快照'):
      delayed?'分时数据截至 '+last:period?'表格为当日累计，图表为每日净流入':'';
    intraday.replaceChildren(caption,h('div',{class:'ord-body'},table,
        h('div',{id:'order-figure'},graph(rows,fresh&&!delayed,tabs))),
      note?h('p',{class:'inline-note'},note):'',info);
    if(previous)intraday.querySelector('#'+previous)?.focus({preventScroll:true});
  }
  async function refresh(force=false){
    if(!panel?.isConnected||document.hidden||!nearby||view||busy)return;
    const {trading,hm}=clock();
    paintLive();
    const frequent=trading&&(hm<='11:33'||hm>='13:00'&&hm<='15:06');
    if(!force&&Date.now()<next&&(!frequent||next-Date.now()<15000))return;
    busy=true;
    try{
      const response=await fetchPublished('/data/capital-flows/intraday.json',{credentials:'omit',cache:'no-cache'},6500);
      if(!response.ok)throw Error();
      const p=await response.json();
      if(!check(p)||p.date>clock().day)throw Error();
      if(!cloud||p.date>cloud.date||p.date===cloud.date&&p.collected_at>=cloud.collected_at){
        cloud=p;live=mergeCash(live,p);
      }
      failed=false;
    }catch{failed=true;}
    paintLive();
    try{await refreshDirect();}catch{/* Retain the last validated observation. */}
    finally{
      busy=false;
      next=Date.now()+(frequent?14000:failed?58000:240000);
      paintLive();
    }
  }
  function install(root){
    panel=root;
    intraday=h('div',{id:'order-intraday'});
    book=h('div',{id:'order-book',hidden:true});
    const switches=modes('资金统计来源',[modeButton('分时资金',()=>switchTo(0)),modeButton('盘后统计',()=>switchTo(1))]);
    switches.children[0].id='order-live';switches.children[1].id='order-close';
    function switchTo(i){
      view=i;inspecting=false;setActive(switches,i);intraday.hidden=!!i;book.hidden=!i;
      if(view){if(!indexNeedsQuote())pendingDirect?.abort();render(book,daily);}
      else paintLive();
      watch();
    }
    setActive(switches,0);
    root.replaceChildren(h('header',{class:'flow-head'},h('h3',{class:'panel-title'},'每日资金动向'),switches),intraday,book);
    let timer;
    function watch(){
      clearTimeout(timer);
      if(document.hidden||!nearby||view){
        if(document.hidden||!indexNeedsQuote())pendingDirect?.abort();
        return;
      }
      timer=setTimeout(watch,orderCheckDelay(next));
      refresh();
    }
    if(typeof IntersectionObserver!=='undefined'){
      nearby=false;
      new IntersectionObserver(([entry])=>{
        nearby=entry.isIntersecting;
        watch();
      },{rootMargin:'480px 0px'}).observe(root);
      // Direct fallbacks still require a genuinely visible panel.
      new IntersectionObserver(([entry])=>{
        visible=entry.isIntersecting;
        if(visible&&!busy&&cloud)refreshDirect().catch(()=>{});
        else if(!indexNeedsQuote())pendingDirect?.abort();
      }).observe(root);
    }else watch();
    document.addEventListener('visibilitychange',watch);
    window.addEventListener('pageshow',watch);
    window.addEventListener('pagehide',()=>clearTimeout(timer));
  }
  window.GuanlanFlowPlot=(root,packet)=>{
    if(!panel)install(root);
    daily=packet;
    if(view)render(book,packet);
    else{paintLive();requestAnimationFrame(()=>refresh());}
  };
  window.GuanlanFlowPlot.requestQuote=()=>refreshDirect().catch(()=>{});
})();
