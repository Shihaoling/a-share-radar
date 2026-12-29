'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const events = new Map(), windowEvents = new Map(), timers = new Map();
const classList = () => {
  const keys = new Set();
  return {add:key=>keys.add(key), remove:key=>keys.delete(key), contains:key=>keys.has(key)};
};
const root = {classList:classList()};
const makeList = key => ({dataset:{listScroll:key}, classList:classList(), isConnected:true, closest(){return this;}});
const window = {addEventListener:(type,fn)=>windowEvents.set(type,fn), matchMedia:()=>({matches:true})};
let time = 0, id = 0, hit = null;
const document = {documentElement:root, elementFromPoint:()=>hit, addEventListener:(type,fn)=>events.set(type,fn)};
vm.runInNewContext(fs.readFileSync('web/list-scroll.js','utf8'), {window, document, getComputedStyle:node=>node.style, performance:{now:()=>time},
  setTimeout(fn,delay){ timers.set(++id,{at:time+delay,fn});return id; }, clearTimeout:i=>timers.delete(i)});
function advance(to){
  time=to;
  for(const [key,t] of timers) if(t.at<=to){timers.delete(key);t.fn();}
}
function mouse(list){
  hit=list;
  events.get('pointerover')({target:list,clientX:12,clientY:18,pointerType:'mouse'});
}
const ready = list => list.classList.contains('list-scroll-ready');
const original = makeList('radar-quotes-sw');
mouse(original);
advance(800);
const replacement = makeList('radar-quotes-sw');
original.isConnected=false;
hit=replacement;
window.GuanlanListScroll.reconcile();
advance(1499);assert.equal(ready(replacement),false);
advance(1500);assert.equal(ready(replacement),true);
events.get('pointerout')({relatedTarget:null,pointerType:'mouse'});
assert.equal(ready(replacement),false);
mouse(replacement);
advance(2700);assert.equal(ready(replacement),false);
const next=makeList('sector-news');
mouse(next);
advance(3000);assert.equal(ready(next),false);
advance(4200);assert.equal(ready(next),true);
events.get('keydown')({key:'ArrowDown'});
assert.equal(root.classList.contains('list-scroll-mouse'),false);
events.get('wheel')({target:next,clientX:12,clientY:18});
assert.equal(root.classList.contains('list-scroll-mouse'),true);
events.get('pointerdown')({target:next,pointerType:'touch'});
assert.equal(ready(next),false);
assert.equal(root.classList.contains('list-scroll-mouse'),false);
mouse(next);
windowEvents.get('blur')();
advance(7000);assert.equal(ready(next),false);

// Responsive wrappers and new semantic lists get the same dwell without adding
// a second scroll area to lists that already travel with the page.
const wrapper = {id:'results', dataset:{}, classList:classList(), isConnected:true, childElementCount:1,
  scrollWidth:500, clientWidth:320, scrollHeight:200, clientHeight:200,
  style:{overflowX:'auto',overflowY:'auto'}, matches:()=>false};
const table = {dataset:{}, classList:classList(), isConnected:true, parentElement:wrapper,
  scrollWidth:500,clientWidth:500,scrollHeight:200,clientHeight:200,matches:()=>false};
table.closest = selector => selector==='[data-list-scroll]'?(Object.hasOwn(wrapper.dataset,'listScroll')?wrapper:null):table;
mouse(table);assert.equal(wrapper.dataset.listScroll,'results');
advance(8499);assert.equal(ready(wrapper),false);
advance(8500);assert.equal(ready(wrapper),true);
events.get('pointerout')({relatedTarget:null,pointerType:'mouse'});
const flowList = {...table,parentElement:document.body};
flowList.closest = selector => selector==='[data-list-scroll]'?null:flowList;
mouse(flowList);advance(11000);
assert.equal(flowList.dataset.listScroll,undefined);
// A stationary trackpad pointer must not measure a non-scrolling table
// once per wheel delta. The list enrollment and the dwell are independent.
let reads=0;
const stationary={...flowList,get scrollWidth(){reads++;return 410;}};
stationary.closest=s=>s==='[data-list-scroll]'?null:stationary;
mouse(stationary);
for(let i=0;i<150;i++)events.get('wheel')({target:stationary,clientX:12,clientY:18});
assert.equal(reads,1);

// Wheel events over a short assistant conversation must not leak to the page.
// Preserve native nested scrolling and trackpad zoom even inside the panel.
let containWheel;
const panel={hidden:false};
const outer={addEventListener(type,fn,options){
  assert.equal(type,'wheel');assert.equal(options.passive,false);containWheel=fn;
}};
window.GuanlanListScroll.contain(outer,panel);
const thread={parentElement:outer,style:{overflowY:'auto'},scrollHeight:100,clientHeight:100,scrollTop:0};
const input={...thread,parentElement:thread,style:{overflowY:'scroll'},scrollHeight:130};
function prevented(target=thread,extra={}){
  let blocked=false;
  containWheel({target,deltaY:12,deltaX:0,cancelable:true,preventDefault(){blocked=true;},...extra});
  return blocked;
}
assert.equal(prevented(),true);
assert.equal(prevented(input),false);
input.scrollTop=30;assert.equal(prevented(input),true);
thread.scrollHeight=250;assert.equal(prevented(input),false);
thread.scrollTop=150;assert.equal(prevented(),true);
assert.equal(prevented(thread,{deltaY:-1}),false);
assert.equal(prevented(thread,{ctrlKey:true}),false);
assert.equal(prevented(thread,{cancelable:false}),false);
panel.hidden=true;assert.equal(prevented(),false);

// The sky and glass use inherited custom properties. Keep the old colour
// through a gesture even if the local clock crosses dusk mid-scroll.
let now=0,clock=13,tick,scroll,count=0;
const html={style:{setProperty(){count++;}},dataset:{}};
let visibility;
const sky={documentElement:html,addEventListener(type,listener){
  if(type==='visibilitychange')visibility=listener;
},querySelector(){}};
vm.runInNewContext(fs.readFileSync('web/market-theme.js','utf8'),{
  document:sky,
  performance:{now:()=>now},Date:class{constructor(){return new Date(2026,11,24,clock,0,0,now);}},
  addEventListener(type,fn,options){if(type==='scroll'){assert.ok(options.passive);scroll=fn;}},
  setInterval(fn,ms){assert.ok(ms>=60000);tick=fn;return 1;},
  clearInterval(){tick=null;}
});
assert.equal(html.dataset.marketTheme,'day');
now=10;tick();assert.equal(count,3);
clock=18;scroll();now=100;tick();assert.equal(count,3);
now=420;tick();assert.equal(html.dataset.marketTheme,'dusk');
clock=20;tick();assert.equal(html.dataset.marketTheme,'night');
sky.hidden=true;visibility();assert.equal(tick,null);
sky.hidden=false;clock=10;visibility();
assert.equal(html.dataset.marketTheme,'day');assert.equal(typeof tick,'function');
const theme=fs.readFileSync('web/market-theme.css','utf8');
assert.doesNotMatch(theme,/background[^;{}]*:\s*[^;{}]*\bfixed\b/);
assert.match(theme,/body::before\s*{[^}]*pointer-events:none[^}]*var\(--market-backdrop\)/);
