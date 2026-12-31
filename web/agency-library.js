// Build the list only on reader intent. Filters work on one validated snapshot.
export function createLibrary({h,glyph,box,offices,href,names,close,economical=()=>false}){
 let all=[],selected='',current='',motion;
 const filters=[],total=h('span',{role:'status','aria-atomic':'true'});
 const list=h('ul',{class:'ag-scroll','aria-label':'按发布日期排序的部门动态'});
 const ask=h('button',{type:'button',class:'ag-ask',onClick:()=>{
  const question='最近'+(selected||'四部门')+'有哪些重要动态？';
  window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question}}));
 }},'问研究助手 ↗');
 function item(row){
  const direct=row.kind==='original',url=href(row);
  return h('li',{},h('a',{class:'ag-link',href:url,target:direct?'_blank':'_self',
    rel:'noopener noreferrer',referrerpolicy:'no-referrer'},
   h('span',{class:'ag-credit'},h('b',{},names(row)),h('time',{datetime:row.date,title:row.date},row.date.slice(5)),
    h('span',{},direct?'原文 ↗':row.source+'转述')),h('span',{class:'ag-title'},row.title)));
 }
 function rest(){motion?.cancel();motion=null;}
 // Move only the list. The market page and an explicit office filter stay put.
 function mark(url,locate=false,slide=false){
  current=url;
  const before=list.querySelector('[aria-current]');
  const active=[...list.querySelectorAll('a')].find(a=>a.getAttribute('href')===current);
  if(active!==before){
   before?.removeAttribute('aria-current');active?.setAttribute('aria-current','true');
  }
  if(!active||!locate||box.hidden)return;
  const view=list.getBoundingClientRect(),r=active.getBoundingClientRect();
  if(r.top>=view.top-1&&r.bottom<=view.bottom+1)return;
  const top=list.scrollTop+r.top-view.top-Math.max(0,(view.height-r.height)/2);
  list.scrollTo({top,behavior:slide&&!economical()?'smooth':'instant'});
 }
 function paint(keep=false){
  const height=!keep&&!box.hidden?list.getBoundingClientRect().height:0;
  const opacity=motion&&height?parseFloat(getComputedStyle(list).opacity):.67;
  rest();
  const focus=list.contains(document.activeElement)?document.activeElement.getAttribute('href'):null;
  const top=keep?list.scrollTop:0;
  const group=selected?all.filter(r=>r.agencies.includes(selected)):all;
  for(const [key,btn] of filters)btn.setAttribute('aria-pressed',String(selected===key));
  ask.title='问研究助手关于'+(selected||'四部门')+'的最新动态';
  total.textContent='近 7 天收录 '+group.length+' 条';
  list.replaceChildren(...(group.length?group.map(item):[h('li',{class:'ag-empty'},'近 7 天暂未收录相关发布')]));
  list.scrollTo({top,behavior:'instant'});mark(current);
  if(height&&!economical()&&!document.hidden&&list.animate){
   const end=list.getBoundingClientRect().height;
   motion=list.animate([{height:height+'px',opacity},{height:end+'px',opacity:1}],
    {duration:210,easing:'cubic-bezier(.23,.7,.25,1)'});
   motion.onfinish=e=>{if(motion===e.target)motion=null;};
  }
  if(focus){
   const target=[...list.querySelectorAll('a')].find(a=>a.getAttribute('href')===focus);
   (target||filters.find(([key])=>key===selected)[1]).focus({preventScroll:true});
  }
 }
 for(const [key,short] of [['','全部'],...offices]){
  const btn=h('button',{type:'button',title:key||'全部部门',onClick:()=>{
   if(selected===key)return;
   selected=key;paint();
  }},key==='国务院国资委'?'国资委':short);
  filters.push([key,btn]);
 }
 box.replaceChildren(h('div',{class:'ag-head'},h('div',{class:'ag-keys',role:'group','aria-label':'按部门查看'},
  filters.map(([,btn])=>btn)),ask),list,
  h('div',{class:'ag-actions'},total,h('button',{type:'button',onClick:close},'收起',glyph('next'))));
 let snapshot='';
 return {rest,mark,update(rows){
   const key=JSON.stringify(rows.map(r=>[href(r),r.title,r.date,r.source,r.agencies]));
   if(key!==snapshot){snapshot=key;all=rows;paint(true);}
  },focus(){filters.find(([key])=>key===selected)[1].focus({preventScroll:true});}};
}
