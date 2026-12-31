// Four offices share one small publication. No ticker frame loop or network on a slide.
export function createRibbon({h,s,displayLabel,chinaDay,dateKey,relayOnly,state,fundAsset}){
 const offices=new Map([['国务院国资委','国务院国资委'],['国家金融监督管理总局','金融监管总局'],['中国证监会','证监会'],['中国人民银行','央行']]);
 const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)');
 const economical=()=>Boolean(reduced?.matches||navigator.connection?.saveData);
 let root,line,count,toggle,controls,watch,animation,timer,rows=[],pos=0,onScreen=false,hover=false,focus=false,paused=economical();
 const stop=()=>{clearTimeout(timer);timer=0;};
 function href(r){
  if(r?.kind==='report')return /^(channel|stock-api)-news-[a-f0-9]{24}$/.test(r.id)?'/?story='+r.id+'&day='+r.date+'#news':'';
  if(r?.kind!=='original')return '';
  try{
   const u=new URL(r.url);
   if(u.username||u.password||u.port||!/^(?:(?:www|wap)\.)?(?:sasac|nfra|csrc|pbc|ndrc|mof)\.gov\.cn$|^(?:www\.)?gov\.cn$/.test(u.hostname))return '';
   if(u.protocol==='http:'&&u.hostname==='www.sasac.gov.cn'&&/^\/n\d+\/n\d+\/c\d+\/content\.html$/.test(u.pathname))return u.origin+u.pathname;
   return u.protocol==='https:'?u.href:'';
  }catch{return '';}
 }
 function valid(r){
  return Boolean(r&&typeof r.title==='string'&&r.title.length<=250&&r.title.trim()&&dateKey(r.date)&&typeof r.source==='string'&&
   Array.isArray(r.agencies)&&r.agencies.length&&r.agencies.every(a=>offices.has(a))&&href(r));
 }
 const dockViewport = window.matchMedia?.('(max-width:620px)');
 const covered = () => dockViewport?.matches && document.documentElement.classList.contains('has-research-dock');
 let carouselObscured = covered();
 function assistantCoverageChange() {
  const next = covered();
  if (next === carouselObscured) return;
  carouselObscured = next;
  arm();
 }
 new MutationObserver(assistantCoverageChange).observe(document.documentElement, {attributeFilter:['class']});
 dockViewport?.addEventListener?.('change', assistantCoverageChange);
 function eligible(){
  return !expanded&&!paused&&onScreen&&!hover&&!focus&&rows.length>1&&root?.isConnected&&!document.hidden && !carouselObscured&&state.page==='overview'&&!state.away;
 }
 function arm(){
  stop();
  if(eligible())timer=setTimeout(()=>{if(eligible())show(pos+1,1);},10000);
 }
 function glyph(name){
  const svg=s('svg',{viewBox:'0 0 20 20',width:16,height:16,stroke:'currentColor','stroke-linecap':'round','stroke-linejoin':'round',fill:'none','aria-hidden':true});
  svg.append(s('path',{d:({back:'M12.3 4.8 7 10l5.3 5.2',next:'M7.7 4.8 13 10l-5.3 5.2',pause:'M7 5v10M13 5v10',play:'M6 4.5 15 10 6 15.5Z',
   radio:'M4 8v5h3l7 3.5v-13L7 8H4Zm3 0v5m.5 0L9 17H6l-1-4M17 7.5q2 2.5 0 5'})[name],'stroke-width':name==='pause'?2.6:1.7}));
  return svg;
 }
 const namesOf=row=>row.agencies.map(a=>offices.get(a)).join('、');
 let label,box,library,folding,expanded=false,sequence=0,waiting=0;
 // A pointer click on a button can leave focus on the main pane in WebKit.
 // Leave other controls (search, assistant, dialogs) in charge of their own Esc.
 function escapePane(e){
  if(e.key==='Escape'&&expanded&&!e.defaultPrevented&&!e.isComposing&&e.target?.contains?.(root)){
   e.preventDefault();expand(false,true);
  }
 }
 function ready(){
  clearTimeout(waiting);waiting=0;
  if(label?.hasAttribute('aria-busy')){
   label.removeAttribute('aria-busy');label.lastChild.textContent='四部门动态';
  }
 }
 function rest(){
  animation?.cancel();library?.rest?.();
  if(folding){const old=folding;folding=null;old.cancel();box.hidden=!expanded;}
 }
 function week(){
  const today=chinaDay(new Date()),since=chinaDay(new Date(Date.now()-6*86400000)),data=state.agencyNews;
  const extra=Array.isArray(data?.more)?data.more.slice(0,20).filter(x=>x?.kind==='original'):[];
  const items=new Map();
  for(const r of [...(data?.items||[]),...extra]){
   if(valid(r)&&r.date>=since&&r.date<=today&&!items.has(href(r)))items.set(href(r),r);
  }
  return [...items.values()].sort((a,b)=>a.date<b.date?1:a.date>b.date?-1:0);
 }
 function unfold(open){
  const node=box,from=node.hidden?0:node.getBoundingClientRect().height;
  const opacity=node.hidden?0:parseFloat(getComputedStyle(node).opacity);
  folding?.cancel();folding=null;
  node.hidden=false;
  node.inert=!open;
  const end=open?node.offsetHeight:0;
  if(document.hidden||economical()||!node.animate||Math.abs(from-end)<2){node.hidden=!open;return;}
  const playing=folding=node.animate([{height:from+'px',opacity},{height:end+'px',opacity:open?1:0}],
   {duration:open?250:195,easing:'cubic-bezier(.27,.59,.28,1)'});
  playing.onfinish=()=>{if(playing===folding){node.hidden=!open;folding=null;}};
 }
 async function expand(open,keyboard=false){
  const seq=++sequence;
  expanded=open;label.setAttribute('aria-expanded',String(open));
  label.title=(open?'收起':'展开')+'四部门动态';
  if(!open){
   document.removeEventListener('keydown',escapePane);
   ready();library?.rest?.();
   if(box.contains(document.activeElement)||keyboard)label.focus({preventScroll:true});
   if(!box.hidden)unfold(false);
   arm();return;
  }
  stop();document.addEventListener('keydown',escapePane);
  if(!library){
   label.setAttribute('aria-busy','true');
   waiting=setTimeout(()=>{if(seq===sequence)label.lastChild.textContent='正在展开…';},135);
   try{
    const [{createLibrary}]=await Promise.all([import('/agency-library.js?v=3c1d6fde70cdb7bb'),
     fundAsset('/agency-library.css?v=373d454c61eae424',true)]);
    if(seq!==sequence)return;
    library=createLibrary({h,glyph,box,offices,href,names:namesOf,economical,close:()=>expand(false,true)});
   }catch{
    if(seq!==sequence)return;
    box.replaceChildren(h('a',{href:'#news-policy'},'暂时无法展开，查看政策观察 ↗'));
   }finally{if(seq===sequence)ready();}
  }
  if(seq!==sequence)return;
  library?.update(week());unfold(true);
  library?.mark?.(line.getAttribute('href'),true);
  if(keyboard)library?.focus();
 }
 function setPause(value){
  paused=value;
  if(toggle){
   toggle.title=paused?'继续轮播':'暂停轮播';
   toggle.setAttribute('aria-label',toggle.title);
   toggle.replaceChildren(glyph(paused?'play':'pause'));
  }
  arm();
 }
 function show(index,direction=0){
  if(!rows.length||!root)return;
  pos=(index+rows.length)%rows.length;
  const row=rows[pos],names=namesOf(row);
  const role=row.kind==='original'?'原文':row.source+'转述';
  const target=href(row);
  const title=displayLabel([row.date,row.source,role,row.title].join('　'));
  const position=(pos+1)+' / '+rows.length;
  if(!direction&&line.getAttribute('href')===target&&line.title===title&&
     count.textContent===position&&line.firstChild?.textContent===names){arm();return;}
  line.href=target;
  line.target=row.kind==='original'?'_blank':'_self';
  line.title=title;
  line.setAttribute('aria-label',line.title);
  line.replaceChildren(h('span',{class:'agency-office'},names),h('span',{class:'agency-headline'},row.title),
    h('span',{class:'agency-date'},h('time',{datetime:row.date},row.date.slice(5)),role));
  count.textContent=position;
  if(expanded)library?.mark?.(target,!!direction,!!direction);
  animation?.cancel();
  if(direction&&!economical()&&line.animate){
   animation=line.animate([{transform:'translateY('+(direction*6)+'px)',opacity:.28},{transform:'translateY(0)',opacity:1}],
     {duration:280,easing:'cubic-bezier(.18,.74,.22,1)'});
  }
  arm();
 }
 function update(){
  if(!root)return;
  const today=chinaDay(new Date()),old=rows[pos];
  const since=chinaDay(new Date(Date.now()-2*86400000));
  rows=(state.agencyNews?.items||[]).filter(r=>valid(r)&&r.date>=since&&r.date<=today);
  if(!rows.length)rows=week().slice(0,1);
  if(expanded){
   if(rows.length)library?.update(week());else expand(false);
  }
  root.hidden=!rows.length;
  controls.hidden=rows.length<2;
  if(!rows.length){stop();line.replaceChildren();line.removeAttribute('href');return;}
  const previous=rows.findIndex(r=>href(r)===href(old));
  show(previous>=0?previous:0);
 }
 function reset(){
  document.removeEventListener('keydown',escapePane);clearTimeout(waiting);
  sequence++;rest();folding=library=box=label=null;expanded=false;
  stop();watch?.disconnect();animation?.cancel();onScreen=hover=focus=false;
  root=line=count=controls=toggle=watch=animation=null;
 }
 function mount(){
  reset();
  if(!relayOnly||state.demo)return null;
  const button=(label,key,fn)=>h('button',{type:'button','aria-label':label,title:label,onClick:fn},glyph(key));
  line=h('a',{class:'agency-story',rel:'noopener noreferrer',referrerpolicy:'no-referrer'});
  count=h('span',{class:'agency-count','aria-hidden':true});
  toggle=button('暂停轮播','pause',()=>{focus=false;hover=false;setPause(!paused);});
  controls=h('div',{class:'agency-controls'},count,button('上一条部门动态','back',()=>show(pos-1,-1)),toggle,
   button('下一条部门动态','next',()=>show(pos+1,1)));
  label=h('button',{class:'agency-label',type:'button','aria-expanded':'false','aria-controls':'agency-library',
   title:'展开四部门动态',onClick:e=>expand(!expanded,e.detail===0)},glyph('radio'),'四部门动态');
  box=h('div',{class:'agency-fold',id:'agency-library',hidden:true,role:'region','aria-label':'近期部门动态'});
  root=h('section',{class:'agency-ribbon',id:'agency-news','aria-label':'四部门动态','aria-roledescription':'轮播',
   onKeyDown:e=>{if(e.key==='Escape'&&expanded&&!e.isComposing&&!e.defaultPrevented){e.preventDefault();e.stopPropagation();expand(false,true);}},
   onPointerEnter:e=>{if(e.pointerType==='mouse'){hover=true;stop();}},
   onPointerLeave:()=>{hover=false;arm();},onMouseLeave:()=>{if(hover){hover=false;arm();}},onFocusIn:()=>{focus=true;stop();},
   onFocusOut:e=>{if(!root?.contains(e.relatedTarget)){focus=false;arm();}}},
   label,line,controls,box);
  setPause(paused);update();
  if(typeof IntersectionObserver==='function'){
   watch=new IntersectionObserver(entries=>{
    const last=entries.at(-1);
    if(last?.target!==root)return;
    onScreen=last.isIntersecting&&last.intersectionRatio>=.48;
    arm();
   },{threshold:[0,.48]});
   watch.observe(root);
  }
  return root;
 }
 document.addEventListener('visibilitychange',()=>{if(document.hidden){stop();rest();}else update();});
 window.addEventListener('pagehide',stop);
 window.addEventListener('pageshow',arm);
 reduced?.addEventListener?.('change',()=>{if(economical()){rest();setPause(true);}});
 return {valid,update,mount,reset};
}
