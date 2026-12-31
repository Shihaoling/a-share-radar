// Build the list only on reader intent. Filters work on one validated snapshot.
export function createLibrary({h,glyph,box,offices,href,names,close}){
 let all=[],selected='';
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
 function paint(keep=false){
  const focus=list.contains(document.activeElement)?document.activeElement.getAttribute('href'):null;
  const top=keep?list.scrollTop:0;
  const group=selected?all.filter(r=>r.agencies.includes(selected)):all;
  for(const [key,btn] of filters)btn.setAttribute('aria-pressed',String(selected===key));
  ask.title='问研究助手关于'+(selected||'四部门')+'的最新动态';
  total.textContent='近 7 天收录 '+group.length+' 条';
  list.replaceChildren(...(group.length?group.map(item):[h('li',{class:'ag-empty'},'近 7 天暂未收录相关发布')]));
  list.scrollTop=top;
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
 return {update(rows){
   const key=JSON.stringify(rows.map(r=>[href(r),r.title,r.date,r.source,r.agencies]));
   if(key!==snapshot){snapshot=key;all=rows;paint(true);}
  },focus(){filters.find(([key])=>key===selected)[1].focus({preventScroll:true});}};
}
