// 岁时 is an optional layer. No market feed, account, navigation or trading
// calendar is read or written. A blocked storage API only affects persistence.
import {calendar} from './festival-calendar.js?v=5541748916eb6a83';
import {DAY,beijingDate,almanac,themeForDay,categories,festivals,byId} from './festival-days.js?v=21ac7e380ec9c02e';

const root=document.documentElement, app=document.getElementById('app');
const optOut='guanlan.seasons.off', preview='guanlan.seasons.preview';
const reduce=matchMedia('(prefers-reduced-motion: reduce)');
const icon=document.querySelector('link[rel~="icon"]');
const originalIcon=icon?.getAttribute('href'), originalTitle=document.title;
const tabIcon=icon||document.createElement('link');
const isWorkbench=!!app && /^\/(?:index\.html)?$/.test(location.pathname);
const daylight=()=>['day','dawn'].includes(root.dataset.marketTheme);
let today,year,book,todays,active,day,showingSample,shell,rollover,album;
let disabled=read('localStorage',optOut)==='1', sample=read('sessionStorage',preview);
let artRequest,styleRequest,revision=0,palette,badge,illustration,animation;

// Skip the illustrations on ordinary days and after opting out. A detail
// page without an active festival doesn't need the stylesheet either.
function graphics(){
  return artRequest??=import('./festival-scenes.js?v=6d06353daf902f3f').then(module=>{
    ({palette,badge,illustration,animation}=module);
  });
}
function styles(){
  return styleRequest??=new Promise((resolve,reject)=>{
    const css=document.createElement('link');
    css.rel='stylesheet';css.fetchPriority='low';
    css.href='/festivals.css?v=95603beefe9d017c';
    css.onload=resolve;css.onerror=reject;
    document.head.append(css);
  });
}

function read(area,key){
  try{return window[area].getItem(key);}catch{return null;}
}
function write(area,key,value){
  try{if(value)window[area].setItem(key,value);else window[area].removeItem(key);}catch{}
}
function el(tag,cls,text){
  const node=document.createElement(tag);
  node.className=cls;
  if(text)node.textContent=text;
  return node;
}
function button(cls,label,fn){
  const b=el('button',cls,label);
  b.type='button';
  b.addEventListener('click',fn);
  return b;
}
function color(node,fest){
  for(const [key,value] of Object.entries(palette(fest.art)))node.style.setProperty('--fest-'+key,value);
}
function picture(frame){
  const wrap=el('span','festival-view festival-'+frame), img=el('img','');
  wrap.setAttribute('aria-hidden','true');
  img.alt='';img.draggable=false;img.decoding='async';
  wrap.dataset.frame=frame;
  wrap.append(img);
  return wrap;
}
function paint(wrap,painted,frame=wrap.dataset.frame){
  wrap.querySelector('.festival-effect')?.remove();
  wrap.firstChild.src=painted(frame);
}
function play(wrap,fest){
  if(!fest||!wrap.clientWidth||reduce.matches)return;
  wrap.querySelector('.festival-effect')?.remove();
  const fx=animation(fest,wrap.dataset.frame);
  wrap.append(fx);
  setTimeout(()=>fx.remove(),3900);
}
function mark(cls){
  const b=button(cls,'',openAlbum);
  b.setAttribute('aria-haspopup','dialog');
  return b;
}
const seal=mark('festival-seal'), small=mark('festival-small'), charm=mark('festival-charm');
const harbour=picture('shore'), panorama=picture('wide'), mini=picture('compact');
const logo=el('img','festival-logo');
logo.alt='';
const standalone=document.querySelector('.masthead a[href$="#overview"]:not([data-go-back]),.mast .brand,.reader-brand');

function mount(){
  if(!isWorkbench||active===undefined)return;
  const current=app.querySelector(':scope > .shell');
  if(!current||current===shell)return;
  shell=current;
  const brand=shell.querySelector('.brand'),bar=shell.querySelector('.topbar');
  brand?.append(seal);
  small.classList.toggle('fest-long',bar?.querySelector('.mast-session')?.textContent.trim().length>3);
  bar?.querySelector('.mast-wordmark')?.after(small);
  if(!active)return;
  brand?.querySelector('.brand-symbol')?.append(logo);
  shell.querySelector('.shore')?.append(harbour);
  bar?.querySelector('.top-actions')?.before(panorama);
  bar?.querySelector('.market-search')?.append(mini);
}
function show(fest){
  const was=active;
  active=fest;day=daylight();showingSample=!!sample;
  if(fest){
    color(root,fest);
    root.dataset.festival=fest.id;
    const src=badge(fest.art);
    tabIcon.rel='icon';tabIcon.href=src;
    if(!icon)document.head.append(tabIcon);
    logo.src=src;
    if(isWorkbench){
      const artwork=illustration(fest,day);
      for(const panel of [harbour,panorama,mini])paint(panel,artwork);
    }else if(standalone){
      standalone.classList.add('festival-wordmark');
      charm.title=fest.name+' · 查看岁时画册';
      charm.setAttribute('aria-label',charm.title);
      charm.append(panorama);
      paint(panorama,illustration(fest,day));
      standalone.parentElement.append(charm);
    }
  }else{
    delete root.dataset.festival;
    if(was)for(const k of Object.keys(palette(was.art)))root.style.removeProperty('--fest-'+k);
    if(icon)icon.setAttribute('href',originalIcon);else tabIcon.remove();
    standalone?.classList.remove('festival-wordmark');
    for(const node of [logo,harbour,panorama,mini,charm])node.remove();
  }
  if(isWorkbench){
    // Do not replace a report, security or other page's live title.
    if(originalTitle.includes('A股研究工作台'))
      document.title=fest?originalTitle.replace('观澜','观澜 · '+fest.name):originalTitle;
    const label=fest?.seal||'岁时';
    const action=fest?(sample?'预览 · ':'')+fest.name+' · 查看岁时画册':'查看岁时画册';
    for(const b of [seal,small]){
      b.title=action;b.setAttribute('aria-label',action);
      b.textContent=label;
    }
    shell=null;mount();
  }
}

function choose(option){
  if(option==='off'||option==='auto'){
    disabled=option==='off';
    write('localStorage',optOut,disabled?'1':null);
    sample=null;
  }else sample=today+'/'+option;
  write('sessionStorage',preview,sample);
  refresh();
}
async function refresh(){
  const ticket=++revision;
  const now=Date.now(), date=beijingDate(now);
  if(date!==today){
    today=date;
    year=new Date(date).getUTCFullYear();
    book=almanac(year,calendar);
    todays=book.events.get(date)||[];
    album?.close();
  }
  const selected=sample?.startsWith(date+'/')?byId.get(sample.split('/')[1]):null;
  if(!selected&&sample){
    sample=null;write('sessionStorage',preview,null);
  }
  const fest=selected||(!disabled&&byId.get(themeForDay(book,date)))||null;
  clearTimeout(rollover);
  rollover=setTimeout(refresh,Math.max(50,date+DAY-(now+DAY/3)+40));
  if(!fest&&!isWorkbench&&!active)return;
  if(active===fest&&daylight()===day&&showingSample===!!selected)return;
  try{
    await Promise.all([styles(),fest&&graphics()]);
  }catch{
    // An unavailable decorative resource must not block the workbench.
    return;
  }
  if(ticket===revision)show(fest);
}

const pad=n=>String(n).padStart(2,'0');
function stamp(time){
  const d=new Date(time);
  return pad(d.getUTCMonth()+1)+'.'+pad(d.getUTCDate());
}
function period(id){
  const dates=book.dates.get(id)||[];
  if(!dates.length)return id==='laba'?'腊月初八':'';
  if(dates.length===1)return stamp(dates[0]);
  return stamp(dates[0])+(dates[1]-dates[0]===DAY?' – ':'、')+stamp(dates.at(-1));
}
function playText(art){
  if(['fireworks','crimson','city'].includes(art))return '放烟花';
  if(['snow','tree','pine','plum'].includes(art))return '落一场雪';
  if(['lantern','lights'].includes(art))return '放飞花灯';
  if(['mist','river'].includes(art))return '泛起涟漪';
  if(['bridge','rabbit','pumpkin','sunrise','harbour','dragon','kite','balloon'].includes(art))return '点亮星光';
  return '吹一阵风';
}
async function openAlbum(ev){
  if(album?.open)return;
  const opener=ev.currentTarget;
  if(!illustration){
    opener.setAttribute('aria-busy','true');
    try{await graphics();}catch{return;}
    finally{opener.removeAttribute('aria-busy');}
    if(album?.open||!opener.isConnected)return;
  }
  const dialog=album=el('dialog','festival-album');
  dialog.id='festival-album';
  dialog.setAttribute('aria-labelledby','fest-title');
  const inner=el('div','fest-inner'),hero=el('div','fest-hero');
  const view=picture('card'),meta=el('div','fest-meta'),copy=el('div','fest-copy');
  const title=el('h2','fest-title'),poem=el('p','fest-poem'),date=el('span','fest-date');
  title.id='fest-title';
  copy.setAttribute('aria-live','polite');
  const playBtn=button('fest-play','',()=>play(view,selected));
  const close=button('fest-close','×',()=>dialog.close());
  close.setAttribute('aria-label','关闭岁时画册');close.autofocus=true;
  meta.append(el('span','','观澜 · 岁时'),date);
  copy.append(meta,title,poem);
  hero.append(view,copy,playBtn,close);

  const tabs=el('div','fest-categories'),grid=el('div','fest-grid');
  const controls=el('div','fest-controls');
  tabs.setAttribute('role','group');tabs.setAttribute('aria-label','画册分类');
  const auto=button('fest-auto','随日期',()=>{choose('auto');dialog.close();});
  const off=button('fest-off','关闭装饰',()=>{choose('off');dialog.close();});
  const apply=button('fest-apply','',()=>{choose(selected.id);dialog.close();});
  auto.setAttribute('aria-pressed',String(!sample&&!disabled));
  off.setAttribute('aria-pressed',String(!sample&&disabled));
  controls.append(auto,off,apply);
  inner.append(hero,tabs,grid,controls);
  dialog.append(inner);

  const upcoming=[...book.events].filter(([d])=>d>=today).sort(([a],[b])=>a-b)[0]?.[1][0];
  let selected=active||byId.get(upcoming)||byId.get('newyear');
  function select(f){
    selected=f;color(dialog,f);
    paint(view,illustration(f,day));
    title.textContent=f.name;
    poem.replaceChildren(...f.caption.split('，').map(s=>el('span','',s)));
    date.textContent=year+' · '+period(f.id);
    playBtn.textContent=playText(f.art);
    apply.textContent=active===f?'正在使用':'本次预览';
    apply.disabled=active===f;
    apply.title='仅本标签页，至北京时间午夜';
    for(const child of grid.children)child.setAttribute('aria-pressed',String(child.dataset.id===f.id));
  }
  function group(idx,initial){
    for(const [i,tab] of Array.from(tabs.children).entries())tab.setAttribute('aria-pressed',String(idx===i));
    grid.replaceChildren();
    const options=festivals.filter(f=>f.group===idx);
    if(idx===0)options.splice(7,0,byId.get('term6'));
    for(const f of options){
      const item=button('fest-option','',()=>select(f));
      item.dataset.id=f.id;
      item.classList.toggle('fest-today',todays.includes(f.id));
      const dates=book.dates.get(f.id);
      item.append(el('span','',f.name),el('small','',dates?.length?stamp(dates[0]):period(f.id)));
      item.title=f.name+' · '+period(f.id);
      grid.append(item);
    }
    select(initial||options.find(f=>f===active)||options.find(f=>todays.includes(f.id))||
      options.find(f=>book.dates.get(f.id)?.some(d=>d>=today))||options[0]);
  }
  categories.forEach((name,i)=>tabs.append(button('fest-group',name,()=>group(i))));
  group(selected.group,selected);
  const leave=()=>dialog.close();
  dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close();});
  dialog.addEventListener('close',()=>{
    window.removeEventListener('hashchange',leave);
    dialog.remove();
    if(album===dialog){
      album=null;
      (opener.isConnected?opener:standalone)?.focus({preventScroll:true});
    }
  },{once:true});
  window.addEventListener('hashchange',leave);
  document.body.append(dialog);dialog.showModal();
}

function install(){
  refresh();
  if(isWorkbench){
    // App replaces its shell on publication; move the same decoded images.
    // Do not watch charts, search results or scroll positions.
    new MutationObserver(mount).observe(app,{childList:true});
    app.addEventListener('click',e=>{
      if(e.target.closest?.('.brand-symbol,.mast-wordmark')){
        for(const scene of [harbour,panorama,mini])play(scene,active);
      }
    });
  }
  new MutationObserver(()=>{if(day!==daylight())refresh();}).observe(root,{attributes:true,attributeFilter:['data-market-theme']});
  window.addEventListener('storage',e=>{
    if(e.key===optOut||e.key===null){
      disabled=read('localStorage',optOut)==='1';
      sample=null;write('sessionStorage',preview,null);album?.close();refresh();
    }
  });
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
  window.addEventListener('pageshow',e=>{
    if(!e.persisted)return;
    disabled=read('localStorage',optOut)==='1';sample=read('sessionStorage',preview);refresh();
  });
}

install();
