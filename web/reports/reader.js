(() => {
 'use strict';
 const el=id=>document.getElementById(id);
 const query=new URLSearchParams(location.search);
 const id=query.get('id'),fromPage=query.get('page');
 const linkedPage=query.getAll('page').length===1&&/^(?:[1-9]\d{0,3}|10000)$/.test(fromPage||'')?Number(fromPage):0;
 const title=el('report-title'),summary=el('report-summary'),basis=el('report-summary-source');
 const retry=el('report-retry'),original=el('report-original'),guide=el('report-guide');
 const progress=el('pdf-loading'),status=el('pdf-status'),pdfRetry=el('pdf-retry');
 const labels={overview:'核心观点',accounts:'财务数据',industry:'行业与市场',
  outlook:'盈利预测',valuation:'估值比较',risks:'风险提示'};
 let pending=false,finished=false,guidePending=false,guideUpdated=0,guideReady=false;
 let pdf=null,requested=linkedPage||1,opening=false,reportSource='',modulePromise;
 const reportId=/^[a-f0-9]{24}$/.test(id||'');
 const encoded=reportId?encodeURIComponent(id):'';

 // No document can supply a host, credentials, query parameters or executable markup.
 function originalURL(value){
  if(typeof value!=='string')return null;
  try{
   const url=new URL(value);
   return url.origin==='https://pdf.dfcfw.com'&&!url.username&&!url.password&&!url.search&&!url.hash&&
    /^\/pdf\/[A-Za-z0-9_.-]+\.pdf$/i.test(url.pathname)?url:null;
  }catch{return null;}
 }
 const viewerURL='./pdf-reader.js?v=3a5cd0df1cec9d48';
 let attempt=0,stopLoading,restart=false;
 function requestReader(){
  if(!modulePromise){
   const suffix=attempt?'&retry='+attempt:'';
   modulePromise=import(viewerURL+suffix).catch(()=>null);
  }
  return modulePromise;
 }
 function describeProgress({loaded,total,message}={}){
  if(!opening)return;
  const known=Number.isFinite(total)&&total>0&&Number.isFinite(loaded)&&loaded>=0&&loaded<=total;
  if(known){progress.max=total;progress.value=loaded;}
  else progress.removeAttribute('value');
  const statusText=message||(known&&loaded===total?'正在排版原文':
   known?'正在加载原文 '+Math.floor(100*loaded/total)+'%':'正在加载原文');
  const next=requested>1?' 将打开第 '+requested+' 页':'';
  if(status.textContent!==statusText+next)status.textContent=statusText+next;
 }
 async function loadDocument(){
  const control=new AbortController();
  let port,slow,timeout,ready=false,previous=-1,assetFailed=false;
  const interrupted=new Promise((_,reject)=>{
   control.signal.addEventListener('abort',()=>reject(control.signal.reason),{once:true});
  });
  const stop=()=>control.abort();
  stopLoading=stop;
  function arm(){
   clearTimeout(slow);clearTimeout(timeout);
   pdfRetry.hidden=true;
   slow=setTimeout(()=>{
    pdfRetry.hidden=false;
    describeProgress({message:'连接较慢，可继续等待'});
   },15000);
   timeout=setTimeout(stop,90000);
  }
  const failed=event=>{
   event.preventDefault();
   assetFailed=true;
   stop();
  };
  try{
   arm();
   describeProgress({message:'正在准备阅读器'});
   // Fetch the version-pinned worker in parallel with the PDF.js module.
   // Only a verified report can start a worker. A failed port is never reused.
   if(window.Worker&&!navigator.connection?.saveData){
    try{
     const url=new URL('./pdfjs-6.5.438/pdf.worker.min.js',location.href);
     if(attempt)url.searchParams.set('retry',String(attempt));
     port=new Worker(url,{type:'module'});
     port.addEventListener('error',failed,{once:true});
    }catch{/* The built-in PDF.js loader can use its compatibility path. */}
   }
   const reader=await Promise.race([requestReader(),interrupted]);
   if(!reader){assetFailed=true;throw Error('reader unavailable');}
   describeProgress();
   const loading=reader.mountPdf(reportSource,{
    port,signal:control.signal,initialPage:total=>requested<=total?requested:1,
    onProgress:data=>{
     if(control.signal.aborted||ready)return;
     if(data.loaded>previous){previous=data.loaded;arm();}
     describeProgress(data);
    },
   });
   const mounted=await Promise.race([loading,interrupted]);
   ready=true;
   return mounted;
  }catch(error){
   if(assetFailed)throw Object.assign(Error('reader component unavailable'),{retryAsset:true});
   throw error;
  }finally{
   clearTimeout(slow);clearTimeout(timeout);
   if(stopLoading===stop)stopLoading=null;
   port?.removeEventListener('error',failed);
   if(!ready){stop();port?.terminate();}
  }
 }
 async function openDocument(){
  if(opening||pdf||!reportSource)return;
  opening=true;
  pdfRetry.hidden=true;
  status.hidden=false;
  progress.hidden=false;
  try{
   try{pdf=await loadDocument();}
   catch(error){
    if(!error?.retryAsset||restart)throw error;
    attempt++;modulePromise=null;
    pdf=await loadDocument();
   }
   pdfRetry.hidden=true;
   const outOfRange=requested>pdf.total;
   el('report-host').textContent='PDF '+pdf.total+' 页'+(outOfRange?' 所引页码超出范围':'');
   delete el('report-pages').dataset.pendingPage;
   if(outOfRange)requested=1;
   if(guide.dataset.total&&Number(guide.dataset.total)!==pdf.total)hideGuide();
   markPage();
  }catch{
   modulePromise=null;attempt++;
   el('pdf-progress').hidden=false;
   status.hidden=false;
   status.textContent='原文加载失败，可重试或在新窗口打开 PDF。';
   progress.hidden=true;
   pdfRetry.hidden=false;
  }finally{
   opening=false;
   if(restart&&!pdf){restart=false;openDocument();}
  }
 }
 function markPage(){
  const page=Number(el('report-pages').dataset.currentPage)||requested;
  for(const btn of guide.querySelectorAll('button')){
   if(Number(btn.dataset.page)===page)btn.setAttribute('aria-current','page');
   else btn.removeAttribute('aria-current');
  }
 }
 function showPage(page){
  requested=page;
  if(!pdf){
   el('report-pages').dataset.pendingPage=String(page);
   window.dispatchEvent(new Event('guanlan:context-change'));
  }
  if(pdf)pdf.jump(page);
  else if(opening)describeProgress({loaded:progress.hasAttribute('value')?progress.value:null,total:progress.max});
  else openDocument();
  markPage();
 }
 function hideGuide(){
  guide.hidden=true;
  guide.replaceChildren();
  el('report-indexed').hidden=true;
  delete guide.dataset.total;
 }
 function displayGuide(data){
  const {total_pages:total,indexed_pages:covered,topics}=data||{};
  if(data?.source!=='report_page_index'||data.schema_version!==1||data.id!==id||
     !Number.isInteger(total)||total<1||total>10000||!Number.isInteger(covered)||covered<1||covered>total||
     !Array.isArray(topics)||topics.length>6||(pdf&&total!==pdf.total))return;
  guideReady=true;
  if(linkedPage&&requested===linkedPage&&linkedPage<=total&&!pdf){
   el('report-pages').dataset.pendingPage=String(linkedPage);
   window.dispatchEvent(new Event('guanlan:context-change'));
  }
  const note=el('report-indexed');
  note.hidden=false;
  note.textContent=covered===total?'全文可检索 '+total+' 页':'可检索 '+covered+' / '+total+' 页';
  const seen=new Set(),buttons=[];
  for(const item of topics){
   if(!item||typeof item.key!=='string'||!Object.hasOwn(labels,item.key)||seen.has(item.key)||
      !Number.isInteger(item.page)||item.page<1||item.page>total)continue;
   seen.add(item.key);
   const btn=document.createElement('button'),page=document.createElement('span');
   btn.type='button';
   btn.dataset.page=String(item.page);
   btn.textContent=labels[item.key];
   page.textContent='第 '+item.page+' 页';
   btn.append(page);
   btn.addEventListener('click',()=>showPage(item.page));
   buttons.push(btn);
  }
  if(!buttons.length)return;
  const hint=document.createElement('span');
  hint.textContent='原文定位';
  guide.replaceChildren(hint,...buttons);
  guide.dataset.total=String(total);
  guide.hidden=false;
  markPage();
 }
 async function loadGuide(){
  if(!reportId||guideReady||guidePending||Date.now()-guideUpdated<150000)return;
  guidePending=true;guideUpdated=Date.now();
  try{
   const response=await fetch('../data/reports/guides/'+encoded+'.json',{cache:'no-cache',signal:AbortSignal.timeout(18000)});
   if(response.ok)displayGuide(await response.json());
  }catch{/* The document and its published abstract remain independent. */}
  finally{guidePending=false;}
 }
 function display(packet){
  const report=packet.report;
  const displayTitle=report.title.replace(/[ \t　]+·[ \t　]+/g,' ');
  if(!title.dataset.loaded||title.textContent!==displayTitle){
   title.dataset.loaded="1";
   title.textContent=displayTitle;
   document.title=displayTitle+' 观澜';
   el('report-meta').textContent=[report.date,report.broker,report.author,[report.company,report.code].filter(Boolean).join(' ')].filter(Boolean).join(' ');
   el('report-sectors').replaceChildren(...report.sectors.filter(name=>typeof name==='string').map(name=>{
    const tag=document.createElement('span');
    tag.className='tag';tag.textContent=name;
    return tag;
   }));
  }
  const source=originalURL(report.url);
  if(source&&!reportSource){
   reportSource=source.href;
   original.href=source.href;
   original.title='从 '+source.hostname+' 打开 PDF 原文';
   el('report-host').textContent='PDF';
   el('report-document').hidden=false;
   if(!navigator.connection?.saveData){
    const preload=document.createElement('link');
    preload.rel='preload';preload.as='fetch';preload.crossOrigin='anonymous';
    preload.href=reportSource;preload.referrerPolicy='no-referrer';
    document.head.append(preload);
   }
   openDocument();
  }
  if(typeof packet.summary?.text==='string'&&packet.summary.text.trim()){
   summary.textContent=packet.summary.text;
   summary.classList.remove('reader-awaiting');
   const info=packet.summary,original=info.basis==='pdf_excerpt';
   const pages=original&&Array.isArray(info.pages)?[...new Set(info.pages.filter(n=>Number.isInteger(n)&&n>0&&n<=10000))]:[];
   basis.textContent=[original?'根据研报原文节选整理':info.basis==='source_abstract'?'根据券商原摘要整理':'摘要依据暂未记录',
    pages.length?'第 '+pages.slice(0,8).join('、')+' 页'+(pages.length>8?'等':''):'',
    Number.isInteger(info.source_chars)&&info.source_chars>0?'读取 '+info.source_chars.toLocaleString('zh-CN')+' 字符':'',
    typeof info.generated_at==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(info.generated_at)?info.generated_at.slice(0,16).replace('T',' ')+' 更新':''
   ].filter(Boolean).join(' ');
   basis.hidden=false;
   finished=true;
  }else{
   const text=source?'摘要待更新，可先阅读原文。':'摘要待更新，暂无原文链接。';
   if(summary.textContent!==text)summary.textContent=text;
   summary.classList.add('reader-awaiting');
  }
 }
 // The two public JSON packets arrive as entity-escaped, inert template text.
 // Static mirrors, missing indexes and older builds keep their separate fetch paths.
 function embedded(key){
  const slot=el(key);
  try{
   const text=slot?.content?.textContent;
   if(text&&text.length<=65536)return JSON.parse(text);
  }catch{/* The public endpoint can recover incomplete inline data. */}
  finally{slot?.remove();}
 }
 function accept(packet){
  if(packet?.schema_version!==1||packet.source!=='primary_research_reports'||packet.report?.id!==id||
     typeof packet.report.title!=='string'||!packet.report.title.trim()||!Array.isArray(packet.report.sectors))return false;
  display(packet);retry.hidden=true;
  return true;
 }
 async function load(){
  if(pending||finished)return;
  pending=true;
  try{
   const response=await fetch('../data/reports/items/'+encoded+'.json',{cache:'no-cache',priority:'high',signal:AbortSignal.timeout(30000)});
   if(!response.ok)throw Error('unavailable report');
   if(!accept(await response.json()))throw Error('invalid report');
  }catch{
   if(title.textContent==='研报阅读')summary.textContent='研报暂时无法读取';
   retry.hidden=false;
  }finally{pending=false;}
 }
 if(!reportId){
  summary.textContent='请从研报列表选择一份研报';
  return;
 }
 retry.addEventListener('click',load);
 pdfRetry.addEventListener('click',()=>{
  if(opening){restart=true;stopLoading?.();}
  else openDocument();
 });
 window.addEventListener('guanlan:context-change',markPage);
 window.addEventListener('guanlan:report-page',event=>{
  const {id:source,page}=event.detail||{};
  const total=pdf?.total||Number(guide.dataset.total);
  if(source!==id||!Number.isInteger(page)||!(page>0&&page<=total))return;
  showPage(page);
  const reader=el('report-document');
  if(reader.getBoundingClientRect().top>innerHeight*.32||reader.getBoundingClientRect().top<0)
    reader.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
 });
 let timer;
 function refresh(){
  clearTimeout(timer);
  if(document.hidden||finished&&guideReady)return;
  load();
  loadGuide();
  timer=setTimeout(refresh,30000);
 }
 document.addEventListener('visibilitychange',refresh);
 if(!document.hidden)timer=setTimeout(refresh,30000);
 if(!accept(embedded('reader-item')))load();
 else if(!finished)setTimeout(()=>{if(!document.hidden)load();},1600);
 requestReader();
 displayGuide(embedded('reader-guide-data'));
 if(!guideReady)loadGuide();
})();
