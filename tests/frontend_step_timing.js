'use strict';
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync('web/research-assistant.js','utf8').replace(/\r\n/g,'\n');
function between(a,b){
 const i=source.indexOf(a),j=source.indexOf(b,i+1);
 assert(i>=0&&j>i);return source.slice(i,j);
}
const simple=(name,cls='',txt='')=>({name,cls,txt,children:[],classList:{remove(){}},dataset:{},
 append(...items){this.children.push(...items);this.lastElementChild=this.children.at(-1);}});
const pending=new Map();
let next=0,now=2200;
const doc=new EventTarget();
const c={
 document:doc,expanded:true,started:1200,performance:{now:()=>now},node:simple,
 turn:{elapsed:{},steps:simple('ol'),stage:{}},
 setTimeout(cb,ms){pending.set(++next,ms);return next;},
 clearTimeout(id){pending.delete(id);}
};
vm.createContext(c);
vm.runInContext('let pendingElapsed;'+between('    let timer;\n    function elapsed(){','    scroll(true);'),c);
assert.equal(c.turn.elapsed.textContent,'1 秒');
assert.equal(pending.size,1);
assert(source.includes('toggle.hidden = dock.hidden = false;\n    pendingElapsed?.();'));
c.expanded=false;
vm.runInContext('pendingElapsed()',c);
assert.equal(pending.size,0);
now=13400;
c.expanded=true;
vm.runInContext('pendingElapsed()',c);
assert.deepEqual([...pending.values()],[5000]);
assert.equal(c.turn.elapsed.textContent,'12 秒');
doc.hidden=true;doc.dispatchEvent(new Event('visibilitychange'));
assert.equal(pending.size,0);
doc.hidden=false;doc.dispatchEvent(new Event('visibilitychange'));
assert.equal(pending.size,1);
vm.runInContext(between('      pendingElapsed=undefined;','      request = undefined;'),c);
doc.dispatchEvent(new Event('visibilitychange'));
assert.equal(pending.size,0);
assert.equal(vm.runInContext('pendingElapsed',c),undefined);
vm.runInContext(between('  function addStep(','  function setComplete('),c);
const row={steps:simple('ol'),started:now-2800};
const event={label:'读取公开资料',detail:'同一时点的沪深成交额'};
for(const live of [false,true]){
 c.addStep(row,event,live);
 assert.equal(row.steps.lastElementChild.children.some(n=>n.cls==='assistant-at'),false);
}
row.firstEvent=0;
c.addStep(row,event);
assert.equal(row.steps.lastElementChild.children.find(n=>n.cls==='assistant-at').txt,'2.8 秒');
c.addStep(row,event,false);
assert.equal(row.steps.lastElementChild.children.some(n=>n.cls==='assistant-at'),false);
