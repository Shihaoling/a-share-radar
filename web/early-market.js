// Begin the selected public read before the UI downloads.
(() => {
  'use strict';
  // Download scripts as inert preloads. A stalled first transfer can finish
  // after its replacement without executing either classic bundle twice.
  const entry=document.currentScript;
  const live=!window.GuanlanAppStarted&&document.querySelector('meta[name="radar-live-quotes"]')?.content==='sxdata'&&
    window.AbortController&&!document.hidden;
  const page=location.hash.slice(1)||'overview';
  const openListed=live&&page==='funds'&&!location.search&&!navigator.connection?.saveData&&
    performance.getEntriesByType?.('navigation')[0]?.transferSize;
  const fast=live&&entry?.hasAttribute('data-stream')&&(page==='funds-otc'||openListed)&&!location.search&&
    document.documentElement.moveBefore;
  if(entry?.hasAttribute('data-stream')){
    const jobs=new Map(),started=performance.now();
    const connection=navigator.connection;
    const constrained=connection?.saveData||['2g','slow-2g','3g'].includes(connection?.effectiveType);
    // Only coarse timings. No URL, account, fingerprint, cookies or page data.
    if (['mystockmarket.online','www.mystockmarket.online'].includes(location.hostname)
        && (!location.hash||location.hash==='#overview') && !document.hidden
        && !navigator.webdriver && navigator.doNotTrack!=='1' && !navigator.globalPrivacyControl
        && window.MutationObserver && window.performance?.getEntriesByType) {
      const nav=performance.getEntriesByType('navigation')[0];
      const bin=n=>Math.min(6000,Math.max(1,Math.round(n/10)))||0;
      const size=innerWidth<760?'s':'l';
      let preview=0,done=false;
      function finish(result){
        if(done||!nav)return;
        done=true;changes.disconnect();clearTimeout(deadline);
        document.removeEventListener('visibilitychange',leave);
        const hit=!nav.transferSize&&nav.decodedBodySize>0?'h':'n';
        const retry=+[...jobs.values()].some(row=>row.raced);
        const sample=[size+hit+result+retry,bin(nav.responseStart),preview,bin(performance.now())].join('.');
        fetch('/api/overview-time',{method:'POST',headers:{'X-Overview-Time':sample},credentials:'omit',
          referrerPolicy:'no-referrer',keepalive:true,priority:'low',cache:'no-store'}).catch(()=>{});
      }
      function leave(){if(document.hidden)finish('e');}
      const changes=new MutationObserver(()=>{
        if(!preview&&document.querySelector('#opening-readings strong'))preview=bin(performance.now());
        if(document.querySelector('.market-overview'))finish('r');
      });
      const deadline=setTimeout(()=>finish('w'),15000);
      changes.observe(document,{subtree:true,childList:true});
      document.addEventListener('visibilitychange',leave);
    }
    const ready=new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));
    function showRetry(){
      if(document.getElementById('asset-retry'))return;
      const link=document.createElement('a');
      link.id='asset-retry';link.href='';link.textContent='连接较慢，点击重新加载';
      link.onclick=e=>{e.preventDefault();location.reload();};
      document.body.prepend(link);
    }
    function accept(kind,el,failed){
      const job=jobs.get(kind);
      if(!job||job.done||!el.isConnected)return;
      if(failed){
        if(!job.raced)race(kind,el);
        if(++job.errors>=2)ready.then(showRetry);
        return;
      }
      job.done=true;
      clearTimeout(job.timer);
      if(kind==='style'){
        for(const other of document.querySelectorAll('link[data-bundle="style"]'))if(other!==el)other.remove();
      }
      job.resolve(el);
      const pending=[...jobs.keys()].filter(k=>!jobs.get(k).done);
      if(!pending.length){
        clearTimeout(hint);
        document.getElementById('asset-retry')?.remove();
      }else if(pending.length===1&&!constrained&&!document.hidden){
        // Two quick transfers distinguish one hung connection from a slow line.
        // Give the larger main file at least twice their elapsed time.
        const ms=performance.now()-started,k=pending[0];
        if(ms<1200)setTimeout(()=>race(k,document.querySelector('link[data-bundle="'+k+'"]')),
          Math.max(2100-ms,2*ms+200));
      }
    }
    function race(kind,el){
      const job=jobs.get(kind);
      if(!el||job.raced||job.done)return;
      const url=new URL(el.href);
      if(url.origin!==location.origin||!/^\/assets\/workbench-(main|tools|style)\.[a-f0-9]{16}\.(css|js)$/.test(url.pathname))return;
      job.raced=true;
      url.searchParams.set('retry','1');
      const other=el.cloneNode(false);
      other.href=url.href;
      other.fetchPriority='high';
      el.after(other);
    }
    for(const kind of ['style','main','tools']){
      const job={errors:0};
      job.wait=new Promise(resolve=>{job.resolve=resolve;});
      jobs.set(kind,job);
      job.timer=setTimeout(()=>race(kind,document.querySelector('link[data-bundle="'+kind+'"]')),5500);
    }
    const hint=setTimeout(()=>ready.then(()=>{
      if([...jobs.values()].some(job=>!job.done))showRetry();
    }),14000);
    const onAsset=e=>{
      const el=e.target;
      if(el?.tagName==='LINK'&&el.dataset.bundle)accept(el.dataset.bundle,el,e.type==='error');
    };
    for(const type of ['load','error'])document.addEventListener(type,onAsset,true);
    ready.then(()=>{
      const css=document.querySelector('link[data-bundle="style"]');
      if(css?.sheet)accept('style',css,false);
      const style=jobs.get('style');
      if(css&&!style.done&&!style.raced){
        // The CSS element itself can arrive after a slow HTML stream.
        clearTimeout(style.timer);
        style.timer=setTimeout(()=>race('style',css),5500);
      }else if(!css&&!style.done)showRetry();
    });
    async function launch(){
      await ready;
      await jobs.get('style').wait;
      for(const kind of ['main','tools']){
        const link=await jobs.get(kind).wait;
        const script=document.createElement('script');
        script.async=false;
        if(link.dataset.sections)script.dataset.sections=link.dataset.sections;
        script.src=link.href;
        script.addEventListener('error',showRetry,{once:true});
        document.head.append(script);
      }
      for(const type of ['load','error'])document.removeEventListener(type,onAsset,true);
    }
    launch();
    const links=document.getElementById('primary-preloads')?.content;
    if(links){
      const start=()=>document.head.append(links);
      // The quote chart does not need the assistant or the macro readers.
      // Once styles arrive, overlap their transfer with the rest of main.
      if(page==='overview'||page==='indices'){
        const tools=links.querySelector('link[data-bundle=tools]');
        if(tools){
          tools.remove();
          tools.fetchPriority='low';
          const resume=()=>{if(!tools.isConnected)document.head.append(tools);};
          jobs.get('style').wait.then(resume);
          setTimeout(resume,800);
        }
      }
      if(fast&&openListed){
        // Give the listed directory the connection first, releasing the full UI on data,
        // navigation or a stalled transfer. Never block on a failed pane or slow directory.
        const events=new AbortController();
        const resume=()=>{clearTimeout(deadline);events.abort();start();};
        const deadline=setTimeout(resume,390);
        for(const event of ['hashchange','guanlan:listed-ready'])
          window.addEventListener(event,resume,{signal:events.signal});
        document.addEventListener('error',e=>{
          if(e.target?.hasAttribute?.('data-fund-start'))resume();
        },{capture:true,signal:events.signal});
      }else if(fast)setTimeout(start,96);
      else start();
    }
  }
  if (!live) return;
  if((page==='funds-otc'||page==='funds')&&entry?.dataset.fundFiles){
    const [shared,otc,listed,style]=entry.dataset.fundFiles.split(' ');
    for(const href of [shared,page==='funds-otc'?otc:listed,style]){
      if(fast){
        const el=document.createElement(href===style?'link':'script');
        el.fetchPriority='high';
        el.dataset.fundStart=page;
        if(href===listed||href===otc)el.dataset.fundPane='';
        if(href===style){
          el.rel='stylesheet';el.href=href;
          el.onload=()=>el.dataset.fundReady=1;
          el.onerror=()=>el.remove();
        }
        else el.src=href;
        document.head.append(el);
        continue;
      }
      const link=document.createElement('link');
      link.rel='preload';
      link.as=href===style?'style':'script';
      link.fetchPriority='high';
      link.href=href;
      document.head.append(link);
    }
  }
  if(page==='funds-otc'){
    const catalog=document.createElement('link');
    catalog.rel='preload';
    catalog.as='fetch';
    catalog.crossOrigin='anonymous';
    catalog.fetchPriority='high';
    catalog.href='/data/otc-funds-search-stream.json';
    document.head.append(catalog);
  }
  const sections=document.currentScript?.dataset?.sections;
  if(sections&&/^(news(?:-.+)?|review|sectors|reports|trend|forecast|settings)$/.test(page)){
    const preload=document.createElement('link');
    preload.rel='preload';
    preload.as='script';
    preload.href=sections;
    document.head.append(preload);
  }
  if(page==='indices'){
    // Same URLs and fetch modes as the router. The browser shares them with
    // the client as soon as it can mount, without executing scripts twice.
    for(const href of ['/index-room.js?v=0a8d134a16220607','/index-room.css?v=b212a22271012723',
                       '/market-directory.js?v=9bb10d06ee6ecf3b']){
      const link=document.createElement('link');
      link.rel='preload';
      link.as=href.includes('.css?')?'style':'script';
      link.href=href;document.head.append(link);
    }
  }
  const foreign = ['HSI','HKTECH','HKAH','SPX','IXIC','DJI'].includes(new URLSearchParams(location.search).get('index'));
  // Missing minutes have no price, even when a line spans the gap.
  function drawSession(data,day){
    const host=document.getElementById('opening-session');
    if(!host||host.childElementCount)return;
    const key='sh000001',q=data.market.find(v=>v?.id===key);
    const samples=new Map(),start=Date.parse(day+'T09:30:00+08:00');
    function put(stamp,value,origin){
      const time=Date.parse(stamp),minute=Math.floor((time-start)/60000),prior=samples.get(minute);
      if(typeof stamp!=='string'||stamp.slice(0,10)!==day||!Number.isFinite(minute)||
         time>Date.now()+60000||!Number.isFinite(value)||value<=0||minute<0||minute>330||
         minute>120&&minute<210||prior&&(prior.origin>origin||prior.origin===origin&&prior.time>time))return;
      samples.set(minute,{minute,value,time,origin,stamp:stamp.slice(11,19)});
    }
    function add(rows,origin){
      if(Array.isArray(rows))for(const row of rows.slice(0,480))if(Array.isArray(row))put(row[0],row[1],origin);
    }
    const archive=data.recovery?.previous_session;
    if(archive?.trade_date===day){add(archive.recovered?.[key],0);add(archive.series?.[key],1);}
    if(data.recovery?.trade_date===day)add(data.recovery.series?.[key],0);
    if(data.intraday?.trade_date===day)add(data.intraday.series?.[key],1);
    if(q?.quote_date===day)put(q.quote_timestamp,q.price,1);
    const bars=data.bars?.[key]||{},current=bars[day];
    const settled=current?.complete===true&&current.provider==='stock_api'&&current.date===day;
    if(settled&&current.as_of?.slice(11,16)==='15:00')put(current.as_of,current.close,2);
    const ref=(q?.quote_date===day&&(q.previous_close||q.pre_close))||(settled&&current.pre_close);
    const all=[...samples.values()].sort((a,b)=>a.minute-b.minute);
    if(all.length<3)return;
    const first=all[0],last=all.at(-1);
    const low=Math.min(...all.map(r=>r.value)),high=Math.max(...all.map(r=>r.value));
    const x=m=>(m>=210?m-90:m)/240*540,y=p=>high>low?78-(p-low)/(high-low)*70:43;
    const meta=document.createElement('div'),label=document.createElement('b'),readout=document.createElement('span');
    label.textContent='上证分时';
    meta.append(label,readout);
    function svg(tag,attrs){
      const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for(const [key,val] of Object.entries(attrs))node.setAttribute(key,val);
      return node;
    }
    const graph=svg('svg',{viewBox:'0 0 540 90',preserveAspectRatio:'none','aria-hidden':'true'});
    const d=all.map((r,i)=>{
      const previous=all[i-1];
      const split=!i||previous.minute<=120&&r.minute>=210&&(previous.minute!==120||r.minute>211);
      return (split?'M':'L')+x(r.minute).toFixed(1)+' '+y(r.value).toFixed(1);
    }).join('');
    graph.append(svg('path',{d,fill:'none',stroke:'currentColor','stroke-width':'1.6',
      'vector-effect':'non-scaling-stroke','stroke-linejoin':'round','stroke-linecap':'round'}));
    const cursor=svg('line',{y1:'0',y2:'90',stroke:'currentColor','stroke-dasharray':'3 3'});
    graph.append(cursor);
    function inspect(m){
      const row=samples.get(m),rowTime=m+570;
      const stamp=String(Math.floor(rowTime/60)).padStart(2,'0')+':'+String(rowTime%60).padStart(2,'0');
      cursor.setAttribute('x1',x(m));cursor.setAttribute('x2',x(m));
      cursor.style.display='';readout.className='';
      if(!row){readout.textContent=stamp+' · 未采集到数据';readout.className='opening-rise';return;}
      const delta=Number.isFinite(ref)&&ref>0?(row.value/ref-1)*100:null;
      const change=document.createElement('strong');
      if(delta!==null){
        change.textContent=' '+(delta>0?'+':'')+delta.toFixed(2)+'%';
        change.className=delta>0?'opening-rise':delta<0?'opening-fall':'';
      }
      readout.replaceChildren(row.stamp+'  '+row.value.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}),change);
    }
    const reset=()=>{cursor.style.display='none';readout.className='';readout.textContent=day+' · '+first.stamp.slice(0,5)+'–'+last.stamp.slice(0,5);};
    graph.addEventListener('pointermove',e=>{
      const box=graph.getBoundingClientRect(),at=(e.clientX-box.left)/box.width*240;
      const minute=at>239.5?330:at>120?Math.floor(at)+90:at>119.5?120:Math.floor(at);
      if(minute<first.minute||minute>last.minute)reset();else inspect(minute);
    });
    graph.addEventListener('pointerleave',reset);
    const axis=document.createElement('footer');
    axis.setAttribute('aria-hidden','true');
    for(const tick of ['09:30','11:30 / 13:00','15:00']){
      const el=document.createElement('span');
      el.textContent=tick;axis.append(el);
    }
    host.append(meta,graph,axis);
    reset();
  }

  function keyData(quick,day){
    const list=document.getElementById('opening-key-data');
    if(!list||!quick?.metrics)return;
    for(const [key,label,scale,suffix] of [['trading_amount','沪深成交额',1e12,' 万亿元'],
      ['pe_ttm','盈利样本滚动 PE',1,' 倍'],['financing_balance','融资余额',1e12,' 万亿元']]){
      const row=quick.metrics[key];
      if(!Array.isArray(row))continue;
      const [date,value]=row;
      // The financing release normally lags the close. Keep its own date visible.
      const lag=(Date.parse(day)-Date.parse(date))/86400000;
      if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!(lag>=0&&lag<=(key==='financing_balance'?10:0))||
         !Number.isFinite(value)||value<=0)continue;
      const group=document.createElement('div'),term=document.createElement('dt');
      const number=document.createElement('dd'),asOf=document.createElement('time');
      term.textContent=label;
      number.textContent=(value/scale).toFixed(2)+suffix;
      asOf.dateTime=date;
      asOf.textContent=date.slice(5);
      number.append(asOf);group.append(term,number);list.append(group);
    }
  }

  function preview() {
    const box=document.getElementById('opening-readings');
    if (!box || window.GuanlanAppStarted) return;
    const night=new Date().getHours();
    box.parentElement.toggleAttribute(night<6||night>=18?'data-night':'data-light',true);
    const reload=document.getElementById('opening-reload');
    if(reload)reload.onclick=event=>{event.preventDefault();location.reload();};
    if(fast&&page==='funds-otc'&&!box.childElementCount){
      const input=document.getElementById('opening-query').content.firstElementChild;
      input.addEventListener('compositionstart',()=>input.dataset.ime=1);
      input.addEventListener('compositionend',()=>delete input.dataset.ime);
      box.append(input);
    }
    if(page!=='overview'&&page!=='indices'&&page!=='news-policy'||foreign||box.childElementCount)return;
    let data;
    try { data=JSON.parse(document.getElementById('market-opening')?.content?.textContent); }
    catch { return; }
    const local=new Date(Date.now()+8*3600000).toISOString();
    const today=local.slice(0,10),time=local.slice(11,16);
    const age=Date.now()-Date.parse(data?.issued_at);
    if(data?.source!=='market_opening'||data.schema_version!==1||data.day!==today||!Array.isArray(data.market)
       ||!(age>=-60000&&age<=24*3600000))return;
    if(page==='news-policy'){
      let card=data.cards?.marketReading;
      if(data.revision)try{
        const extra=JSON.parse(document.getElementById('market-extra')?.content?.textContent);
        if(extra?.source==='market_extra'&&extra.schema_version===1&&extra.day===today&&
           extra.issued_at===data.issued_at&&extra.revision===data.revision)card=extra.cards?.marketReading;
      }catch{/* The policy feed is also being fetched. */}
      if(age<=900000&&card?.schema_version===1&&Array.isArray(card.signals)&&card.source==='minimax_market_reading'&&card.trade_date===today)
        previewLinks(card.signals?.find(r=>r.id==='policy')?.documents,true);
      return;
    }
    const active=data.session!=='closed'&&time>='09:25';
    if(data.session==='midday_break'){
      if(time<'11:30'||time>='13:00'||!data.market.every(r=>r?.quote_date===today&&typeof r.quote_timestamp==='string'&&
         r.quote_timestamp.startsWith(today+'T')&&/^11:(29|30):/.test(r.quote_timestamp.slice(11))))return;
    }else if(active&&time<'15:00'&&age>90000)return;
    // A cached mid-session quote must not look like a final close.
    if(active&&time>='15:00'&&age>90000&&data.session!=='post_close')return;
    const children=[];
    const dates=new Set();
    for(const q of data.market.slice(0,3)){
      if(!q||q.provider!=='stock_api'||!['sh000001','sz399001','sz399006'].includes(q.id))continue;
      const last=Object.values(data.bars?.[q.id]||{}).filter(b=>b?.complete===true&&b.provider==='stock_api'&&b.date<=today).sort((a,b)=>a.date.localeCompare(b.date)).at(-1);
      const final=last&&last.date>=(q.quote_date||'')&&(last.date<today||time>='15:00');
      const date=final?last.date:q.quote_date,price=final?last.close:q.price,change=final?last.change_pct:q.change_pct;
      if(!date||date>today||(date!==today&&active)||!Number.isFinite(price)||price<=0||!Number.isFinite(change))continue;
      if(!final&&!(Date.parse(q.quote_timestamp)<=Date.now()+60000))continue;
      const card=document.createElement('div');
      const put=(tag,text,cls='')=>{
        const el=document.createElement(tag);el.textContent=text;el.className=cls;card.append(el);
      };
      put('span',q.name);
      put('strong',price.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}));
      put('b',(change>0?'+':'')+change.toFixed(2)+'%',change>0?'opening-rise':change<0?'opening-fall':'');
      put('small',date.slice(5)+' '+(final?'收盘':q.quote_timestamp.slice(11,16)));
      children.push(card);
      dates.add(date);
    }
    if(children.length)box.replaceChildren(...children);
    const details=document.getElementById('opening-facts');
    if(!details||dates.size!==1||children.length!==3)return;
    if(!new URLSearchParams(location.search).get('index')||new URLSearchParams(location.search).get('index')==='sh000001'){
      try{drawSession(data,[...dates][0]);}catch{/* the quotes remain usable */}
    }
    keyData(data.quick,[...dates][0]);
    const volume=data.volume;
    if(!volume||!dates.has(volume.date)||!Number.isFinite(volume.trading_volume)||volume.trading_volume<=0||
       volume.sh_volume+volume.sz_volume!==volume.trading_volume)return;
    let facts='沪深成交量 '+(volume.trading_volume/1e8).toLocaleString('zh-CN',{maximumFractionDigits:2})+' 亿股';
    const breadth=data.quick?.metrics?.advancing_pct;
    if(breadth?.[0]===volume.date&&Number.isFinite(breadth[1])&&breadth[1]>=0&&breadth[1]<=100)
      facts+=' · 上涨占比 '+breadth[1].toFixed(1)+'%';
    details.textContent=facts;
  }
  preview();
  if(document.readyState==='loading'){
    document.addEventListener('readystatechange',preview,{once:true});
    // A slow stylesheet at the end of the document can postpone readyState.
    // Chromium may expose the opening template before its streamed JSON has
    // arrived. Its next sibling proves the closing tag has been parsed.
    const ready=()=>document.getElementById(fast?'opening-readings':page==='indices'||page==='overview'?'market-extra':'fund-pane-listed');
    if(!ready()){
      const waiting=new MutationObserver(()=>{
        if(ready()||window.GuanlanAppStarted){
          waiting.disconnect();preview();
        }
      });
      waiting.observe(document.documentElement,{subtree:true,childList:true});
      document.addEventListener('DOMContentLoaded',()=>waiting.disconnect(),{once:true});
    }
  }
  function previewLinks(rows,policy=false){
    const box=document.getElementById('opening-readings');
    if(location.hash!==(policy?'#news-policy':'#reports')||window.GuanlanAppStarted||
       !box||box.childElementCount||!Array.isArray(rows))return;
    const today=new Date(Date.now()+28800000).toISOString().slice(0,10);
    for(const row of rows.slice(0,3)){
      if(typeof row?.title!=='string'||!row.title.trim()||
         !/^\d{4}-\d\d-\d\d$/.test(row.date)||row.date>today)continue;
      const item=document.createElement('a'),date=document.createElement('small'),title=document.createElement('span');
      if(policy){
        let url;
        try{url=new URL(row.href||row.url);}catch{continue;}
        if(!/^https?:$/.test(url.protocol)||!url.hostname.endsWith('.gov.cn')||url.username||url.password||url.port)continue;
        item.href=url.href;item.target='_blank';item.rel='noopener noreferrer';
      }else{
        if(!/^[a-f0-9]{24}$/.test(row.id))continue;
        item.href='./reports/?id='+row.id;
      }
      date.textContent=row.date+' · '+(policy?[row.stage,row.topic].filter(Boolean).join(' · '):row.broker||'研报');
      title.textContent=row.title;
      item.append(date,title);
      box.append(item);
    }
    if(box.childElementCount){
      box.classList.add('opening-library');
      document.getElementById('opening-facts').textContent=policy?'政策选读 · 点击标题查看原文':'最新研报 · 点击标题阅读';
    }
  }
  const initial = {
    overview: foreign ? ['index-market','live-quotes'] : ['live-quotes'],
    indices: ['live-quotes','index-liquidity','overview-index-intraday','index-market','index-recovery'],
    news: ['cloud-news','policy-watch'],
    'news-announcements': ['company-announcements'],
    'news-policy': ['policy-watch'],
    sectors: ['live-quotes','workspace-view','minute-recovery'],
    reports: ['reports/index'],
    trend: ['trends','trend-brief'],
  };
  if(openListed)initial.funds=['funds-preview','funds'];
  const utc=new Date(Date.now()+28800000);
  const quiet=page==='overview'&&!foreign&&
    (utc.getUTCDay()%6===0||utc.getUTCHours()<9||utc.getUTCHours()>=16);
  const queue = new Map();
  for (const file of Object.hasOwn(initial,page)?initial[page]:[]) {
    const ctrl = new AbortController();
    const timer = setTimeout(()=>{ctrl.abort();queue.delete(file);},file==='funds'?10000:file.startsWith('index-')?6200:45000);
    const priority=quiet||file==='funds'?'low':'high';
    const start=()=>fetch('./data/'+(file==='funds'?'funds-list':file)+'.json',{cache:'no-cache',priority,signal:ctrl.signal});
    const promise=start()
      .catch(()=>{clearTimeout(timer);return null;});
    if(page==='reports'||page==='news-policy')promise.then(res=>{
      if(res?.ok&&!window.GuanlanAppStarted)return res.clone().json().then(data=>{
        if(data?.schema_version!==1)return;
        if(page==='reports'&&data.source==='primary_research_reports')previewLinks(data.first_page);
        if(page==='news-policy'&&data.source==='policy_watch')previewLinks(data.items,true);
      });
    }).catch(()=>{});
    queue.set(file,{promise,ctrl,started:Date.now()});
  }
  window.GuanlanFirstRead = {
    take(file,controller) {
      const entry=queue.get(file);
      if(!entry)return null;
      queue.delete(file);
      const ttl=quiet||page==='funds'||page==='reports'||page.startsWith('news')?45000:10000;
      if(Date.now()-entry.started>ttl){entry.ctrl.abort();return null;}
      controller?.signal.addEventListener('abort',()=>entry.ctrl.abort(),{once:true});
      return entry.promise;
    },
    discard(){
      for(const {ctrl} of queue.values())ctrl.abort();
      queue.clear();
    },
  };
})();
