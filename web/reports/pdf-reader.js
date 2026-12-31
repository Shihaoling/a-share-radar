const retry=new URL(import.meta.url).searchParams.get('retry');
const library='./pdfjs-6.5.438/pdf.min.js'+(retry&&/^\d+$/.test(retry)?'?retry='+retry:'');
const {AnnotationMode,GlobalWorkerOptions,PDFWorker,getDocument}=await import(library);

const assets=new URL('./pdfjs-6.5.438/',import.meta.url);
GlobalWorkerOptions.workerSrc=new URL('pdf.worker.min.js',assets).href;
const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));

function protectWheel(container){
 let timer;
 function release(){
  clearTimeout(timer);
  container.classList.remove('is-wheel-guarded');
 }
 function hold(){
  clearTimeout(timer);
  container.classList.add('is-wheel-guarded');
  timer=setTimeout(release,1000);
 }
 container.addEventListener('pointerenter',event=>{if(event.pointerType==='mouse')hold();});
 container.addEventListener('pointerleave',event=>{if(event.pointerType==='mouse')release();});
 container.addEventListener('pointerdown',event=>{if(event.pointerType==='touch')release();});
 if(matchMedia('(any-hover:hover) and (any-pointer:fine)').matches&&container.matches(':hover'))hold();
}

function bindPinch(container,currentScale,changeZoom){
 let nativeStart,frame,pending;
 function queue(scale,event){
  const point={x:event.clientX,y:event.clientY};
  pending={scale:clamp(scale,50,200),point};
  if(frame)return;
  frame=requestAnimationFrame(()=>{
   const {scale,point}=pending;
   pending=undefined;
   frame=undefined;
   changeZoom(scale,point);
  });
 }
 container.addEventListener('wheel',event=>{
  if(!event.ctrlKey||!event.cancelable)return;
  event.preventDefault();
  if(nativeStart!==undefined||!event.deltaY)return;
  const unit=event.deltaMode===1?16:event.deltaMode===2?container.clientHeight:1;
  const factor=Math.exp(clamp(-event.deltaY*unit/100,-.35,.35));
  queue((pending?.scale??currentScale())*factor,event);
 },{passive:false});
 // WebKit exposes an absolute scale relative to the start of its pinch.
 container.addEventListener('gesturestart',event=>{
  event.preventDefault();
  nativeStart=pending?.scale??currentScale();
 },{passive:false});
 container.addEventListener('gesturechange',event=>{
  if(nativeStart===undefined)return;
  event.preventDefault();
  if(Number.isFinite(event.scale)&&event.scale>0)queue(nativeStart*event.scale,event);
 },{passive:false});
 container.addEventListener('gestureend',event=>{
  if(nativeStart===undefined)return;
  event.preventDefault();
  nativeStart=undefined;
 },{passive:false});
}

export async function mountPdf(url,{onProgress,initialPage=()=>1,port,signal}={}){
 const container=document.getElementById('report-pages');
 const controls=document.getElementById('report-pager');
 const status=document.getElementById('pdf-status');
 const input=document.getElementById('pdf-page');
 const previous=document.getElementById('pdf-previous');
 const next=document.getElementById('pdf-next');
 const zoom=document.getElementById('pdf-zoom');
 const zoomOut=document.getElementById('pdf-zoom-out');
 const zoomReset=document.getElementById('pdf-zoom-reset');
 const zoomIn=document.getElementById('pdf-zoom-in');
 const worker=port?new PDFWorker({port}):undefined;
 const job=getDocument({
  worker,url,withCredentials:false,isEvalSupported:false,enableXfa:false,
  cMapUrl:new URL('cmaps/',assets).href,cMapPacked:true,
  standardFontDataUrl:new URL('standard_fonts/',assets).href,
  wasmUrl:new URL('wasm/',assets).href,iccUrl:new URL('iccs/',assets).href,
 });
 if(onProgress)job.onProgress=onProgress;
 const cancel=()=>{
  job.onProgress=null;
  job.destroy().catch(()=>{});
  worker?.destroy();
 };
 signal?.addEventListener('abort',cancel,{once:true});
 let pdf,first;
 try{
  pdf=await job.promise;
  first=await pdf.getPage(1);
  if(signal?.aborted)throw signal.reason;
 }catch(error){
  if(!signal?.aborted)cancel();
  throw error;
 }finally{
  signal?.removeEventListener('abort',cancel);
 }
 const preview=first.getViewport({scale:1});
 const pages=Array.from({length:pdf.numPages},(_,index)=>{
  const element=document.createElement('div');
  element.className='reader-pdf-page';
  element.style.position='relative';
  element.style.aspectRatio=`${preview.width} / ${preview.height}`;
  element.dataset.page=String(index+1);
  return {element,number:index+1,revision:0,width:0,pending:0,near:false};
 });
 container.replaceChildren(...pages.map(page=>page.element));
 container.hidden=false;
 protectWheel(container);
 let activePage=1,scrollFrame,scale=100,zoomRenderTimer;
 input.max=pdf.numPages;
 document.getElementById('pdf-total').textContent=`/ 共 ${pdf.numPages} 页`;
 controls.hidden=false;
 zoom.hidden=false;
 status.hidden=true;
 document.getElementById("pdf-progress").hidden=true;

 function pageAt(anchor){
  let low=0,high=pages.length;
  while(low+1<high){
   const middle=(low+high)>>1;
   if(pages[middle].element.offsetTop<=anchor)low=middle;
   else high=middle;
  }
  return low;
 }
 let reading,selection;
 // Explicit page choices win until the reader scrolls away. A narrow
 // viewport may contain three slides, or clamp several pages to the same
 // bottom offset. Those still need distinct numbers for the assistant.
 function chosenPage(){
  if(!selection)return 0;
  const page=pages[selection.number-1].element;
  if(Math.abs(selection.top-container.scrollTop)>1){
   const at=Math.min(page.offsetTop,container.scrollHeight-container.clientHeight);
   if(Math.abs(at-container.scrollTop)>1)return 0;
   selection.top=container.scrollTop;
  }
  return page.offsetTop+page.offsetHeight>container.scrollTop&&
   page.offsetTop<container.scrollTop+container.clientHeight?selection.number:0;
 }
 function updatePage(explicit=false){
  const width=container.clientWidth,height=container.clientHeight;
  if(!width||!height)return;
  // The browser can deliver a clamped scroll event before ResizeObserver.
  // Keep the last good page anchor until the new layout has been restored.
  if(!explicit&&reading&&(reading.width!==width||reading.height!==height))return;
  const anchor=container.scrollTop+container.clientHeight*.38;
  const atBottom=container.scrollTop>0&&container.scrollTop+container.clientHeight>=container.scrollHeight-1;
  const picked=chosenPage();
  if(!picked)selection=null;
  const line=Math.min(anchor,container.scrollTop+pages[0].element.offsetHeight*.45);
  activePage=picked||(container.scrollTop<=0?1:atBottom?pages.length:pageAt(line)+1);
  const element=pages[activePage-1].element;
  if(element.offsetHeight&&element.offsetWidth){
   reading={width,height,element,picked,atBottom,atTop:container.scrollTop===0,
    y:(anchor-element.offsetTop)/element.offsetHeight,
    x:(container.scrollLeft+width/2-element.offsetLeft)/element.offsetWidth};
  }
  if(container.dataset.currentPage!==String(activePage)){
   container.dataset.currentPage=String(activePage);
   window.dispatchEvent(new Event('guanlan:context-change'));
  }
  if(document.activeElement!==input)input.value=String(activePage);
  previous.disabled=activePage===1;
  next.disabled=activePage===pdf.numPages;
 }
 function schedulePage(){
  if(scrollFrame||document.hidden)return;
  scrollFrame=requestAnimationFrame(()=>{scrollFrame=undefined;updatePage();});
 }
 function jump(number){
  const requested=Math.round(Math.max(1,Math.min(Number(number)||activePage,pdf.numPages)));
  container.scrollTop=requested===1?0:pages[requested-1].element.offsetTop;
  selection={number:requested,top:container.scrollTop};
  updatePage(true);
  input.value=String(activePage);
 }
 function renderNearby(){
  for(const view of pages)if(view.near)render(view);
 }
 function changeZoom(requested,point){
  const nextScale=clamp(requested,50,200);
  if(nextScale===scale)return;
  let x=container.clientWidth/2,y=container.clientHeight*.38;
  if(point){
   const bounds=container.getBoundingClientRect();
   if(point.x>=bounds.left&&point.x<bounds.right)x=point.x-bounds.left;
   if(point.y>=bounds.top&&point.y<bounds.bottom)y=point.y-bounds.top;
  }
  const top=container.scrollTop;
  const selected=!point&&chosenPage();
  if(point)selection=null;
  const page=pages[pageAt(top+y)].element;
  const vertical=(top+y-page.offsetTop)/page.offsetHeight;
  const horizontal=(container.scrollLeft+x-page.offsetLeft)/page.offsetWidth;
  scale=nextScale;
  container.style.setProperty('--pdf-scale',String(scale/100));
  if(selected)jump(selected);
  else container.scrollTop=!point&&top===0?0:page.offsetTop+vertical*page.offsetHeight-y;
  container.scrollLeft=page.offsetLeft+horizontal*page.offsetWidth-x;
  zoomReset.textContent=`${Math.round(scale)}%`;
  zoomOut.disabled=scale===50;
  zoomIn.disabled=scale===200;
  clearTimeout(zoomRenderTimer);
  if(point){
   // The current canvases stretch immediately. Refresh their resolution once the pinch settles.
   zoomRenderTimer=setTimeout(()=>{zoomRenderTimer=undefined;renderNearby();},120);
  }else{
   zoomRenderTimer=undefined;
   renderNearby();
  }
  schedulePage();
 }
 function cancelPending(view){
  view.revision++;
  view.task?.cancel();
  view.task=undefined;
  view.pending=0;
 }
 async function render(view){
  if(document.hidden)return;
  const width=view.element.clientWidth;
  if(!width||view.pending===width)return;
  if(view.width===width){
   if(view.pending)cancelPending(view);
   return;
  }
  view.pending=width;
  view.task?.cancel();
  const revision=++view.revision;
  try{
   const page=view.number===1?first:await pdf.getPage(view.number);
   if(revision!==view.revision)return;
   const base=page.getViewport({scale:1});
   view.element.style.aspectRatio=`${base.width} / ${base.height}`;
   const viewport=page.getViewport({scale:width/base.width});
   const density=Math.min(window.devicePixelRatio||1,2,Math.sqrt(6_000_000/(viewport.width*viewport.height)));
   const canvas=document.createElement('canvas');
   // Keep the canvas out of the page's intrinsic sizing. Rounding a raster
   // up by half a pixel across several slides can displace a later jump.
   canvas.style.cssText='position:absolute;inset:0;width:100%;height:100%';
   canvas.width=Math.ceil(viewport.width*density);
   canvas.height=Math.ceil(viewport.height*density);
   canvas.setAttribute('aria-label',`研报原文第 ${view.number} 页`);
   view.task=page.render({canvas,viewport,transform:[density,0,0,density,0,0],
    annotationMode:AnnotationMode.DISABLE});
   await view.task.promise;
   if(revision!==view.revision)return;
   view.element.replaceChildren(canvas);
   view.width=width;
  }catch{
   if(revision!==view.revision)return;
   const message=document.createElement('p');
   message.textContent=`第 ${view.number} 页暂时无法加载，可通过上方链接打开 PDF。`;
   view.element.replaceChildren(message);
  }finally{
   if(revision===view.revision){view.task=undefined;view.pending=0;}
  }
 }
 const observer=new IntersectionObserver(entries=>{
  for(const entry of entries){
   const view=pages[Number(entry.target.dataset.page)-1];
   view.near=entry.isIntersecting;
   if(view.near){
    if(!zoomRenderTimer||!view.element.firstChild)render(view);
   }else if(view.width||view.pending||view.element.firstChild){
    cancelPending(view);
    view.width=0;
    view.element.replaceChildren();
   }
  }
  schedulePage();
 },{root:container,rootMargin:container.clientWidth<=540?'200px 0px':'320px 0px'});
 pages.forEach(view=>observer.observe(view.element));
 document.addEventListener('visibilitychange',()=>{
  if(document.hidden){
   if(scrollFrame)cancelAnimationFrame(scrollFrame);
   scrollFrame=undefined;
   for(const view of pages)if(view.pending)cancelPending(view);
  }else{
   renderNearby();
   schedulePage();
  }
 });
 container.addEventListener('scroll',schedulePage,{passive:true});
 previous.addEventListener('click',()=>jump(activePage-1));
 next.addEventListener('click',()=>jump(activePage+1));
 bindPinch(container,()=>scale,changeZoom);
 zoomOut.addEventListener('click',()=>changeZoom(scale-25));
 zoomIn.addEventListener('click',()=>changeZoom(scale+25));
 zoomReset.addEventListener('click',()=>changeZoom(100));
 input.addEventListener('change',()=>jump(input.value));
 input.addEventListener('keydown',event=>{
  if(event.key!=='Enter')return;
  event.preventDefault();
  jump(input.value);
 });
 new ResizeObserver(()=>{
  const width=container.clientWidth,height=container.clientHeight;
  if(!width||!height||!reading||width===reading.width&&height===reading.height)return;
  const {element,x,y,picked,atTop,atBottom}=reading;
  if(picked)jump(picked);
  else container.scrollTop=atTop?0:atBottom?container.scrollHeight:element.offsetTop+y*element.offsetHeight-height*.38;
  container.scrollLeft=element.offsetLeft+x*element.offsetWidth-width/2;
  updatePage(true);
  if(!zoomRenderTimer)renderNearby();
 }).observe(container);
 jump(initialPage(pdf.numPages));
 return {jump,total:pdf.numPages};
}

// Extra destinations are optional page numbers, never text or commands
// supplied by a document. Keep the first match at the top of the reader.
export function relatedPages(guide,related,labels,jump,mark){
 const total=Number(guide.dataset.total);
 if(guide.hidden||!Number.isInteger(total)||total<1||total>10000||
    !related||typeof related!=='object'||Array.isArray(related)||guide.querySelector('details'))return;
 const allowed={...labels,rnd:'研发与临床',overseas:'海外业务',capacity:'产能与订单',
  cash:'现金流',returns:'分红与股息',rules:'政策与监管'};
 const targets=[];
 for(const [key,title] of Object.entries(allowed)){
  const pages=related[key];
  if(!Array.isArray(pages)||pages.length>3)continue;
  for(const page of new Set(pages)){
   if(Number.isInteger(page)&&page>0&&page<=total)targets.push({page,title});
  }
 }
 if(!targets.length)return;
 const box=document.createElement('details'),toggle=document.createElement('summary');
 box.style.cssText='flex-basis:100%;grid-column:1/-1';
 toggle.style.cssText='cursor:pointer;font-size:13px;padding:8px 0;color:var(--market-link,var(--blue))';
 toggle.textContent='更多原文定位 '+targets.length+' 处';
 box.append(toggle);
 guide.append(box);
 box.addEventListener('toggle',()=>{
  if(!box.open||box.children.length>1)return;
  const group=document.createElement('div');
  group.className='reader-guide';
  for(const {page,title} of targets){
   const button=document.createElement('button'),where=document.createElement('span');
   button.type='button';
   button.textContent=title;
   button.dataset.page=String(page);
   where.textContent='第 '+page+' 页';
   button.append(where);
   button.addEventListener('click',()=>{
    jump(page);
    const doc=document.getElementById('report-document');
    if(doc.getBoundingClientRect().top>innerHeight*.32)
     doc.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
   });
   group.append(button);
  }
  box.append(group);
  mark();
 });
}
