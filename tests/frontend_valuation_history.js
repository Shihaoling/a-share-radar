'use strict';
const assert=require('node:assert/strict');
class Item {
  constructor(tag,text,cls){
    this.tag=tag;this.textContent=text||'';this.className=cls||'';
    this.children=[];this.listeners={};this.attrs={};this.dataset={};
  }
  append(...kids){this.children.push(...kids);}
  setAttribute(k,v){this.attrs[k]=String(v);}
  replaceChildren(...kids){this.children=kids;this.textContent='';}
  addEventListener(name,fn){this.listeners[name]=fn;}
  click(){this.listeners.click();}
  list(){return [this,...this.children.flatMap(row=>row.list())];}
}
const el=(...args)=>new Item(...args);
global.window={};
global.document={createElementNS:(_,tag)=>el(tag)};
require('../web/valuations/history.js');
const show=window.GuanlanValuationHistory({el,labels:{},isDividend:()=>false,fmt:(v,u)=>v+u});
const series=(key,value,unit='倍',as_of='2026-12-25')=>({
  key,label:key,as_of,value,unit,points:[{date:'2020-01-01',value:99},
   {date:'2026-01-01',value:10},{date:'2026-03-01',value:16},{date:'2026-05-01',value:10},
   {date:'2026-11-25',value:null},{date:as_of,value}]
});
const block=el('section'),view={range:'12'};
const packet={kind:'index',metrics:[series('pe_ttm',15),series('issuer_pe_ttm',14),series('issuer_yield',2,'%')]};
const tag=(name,parent=block)=>parent.list().filter(n=>n.tag===name);
const group=(key,parent=block)=>parent.list().filter(n=>n.className===key);
const stats=()=>group('val-chart-stats')[0];
const selector=()=>tag('select')[0];
show(block,packet,view);
assert.equal(selector().value,'issuer_pe_ttm');
assert.deepEqual(tag('dd',stats()).map(x=>x.textContent),['10倍','12倍','16倍']);
const marks=tag('button',stats());
marks[0].click();
assert.equal(tag('time')[0].dateTime,'2026-05-01'); // most recent of tied lows
marks[1].click();
assert.equal(tag('time')[0].dateTime,'2026-03-01');
assert.equal(marks[0].attrs['aria-pressed'],'false');
marks[1].click();
assert.equal(tag('time')[0].dateTime,'2026-12-25');
group('val-show-series')[1].click();
assert.equal(selector().value,'issuer_yield');
assert.equal(group('val-value')[0].textContent,'2%');
tag('button').find(n=>n.textContent==='全部').click();
assert.deepEqual(tag('dd',stats()).map(x=>x.textContent),['2%','10%','99%']);
selector().value='pe_ttm';
selector().listeners.change();
show(block,packet,view);
assert.equal(selector().value,'pe_ttm'); // late data cannot reset a manual choice
assert.ok(group('val-show-series').every(n=>n.attrs['aria-pressed']==='false'));
show(block,{kind:'index',metrics:[series('pe_ttm',15),series('issuer_pe_ttm',14,'倍','2026-12-01')]},{range:'12'});
assert.equal(selector().value,'pe_ttm'); // stale issuer value must not displace the newer reading
const single={kind:'index',metrics:[{...series('pe_ttm',1),points:[{date:'2026-05-01',value:1}]}]};
show(block,single,{range:'12'});
assert.equal(stats().children.length,0);
show(block,packet,{range:'custom',start:'2020-02-01',end:'2020-02-03'});
assert.equal(stats().children.length,0);
assert.equal(tag('figcaption')[0].textContent,'所选区间暂无有效观测');
console.log('Valuation sources, date bounds, interval statistics, extrema and manual selection passed');
