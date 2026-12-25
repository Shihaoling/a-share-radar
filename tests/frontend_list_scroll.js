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

// The sky and glass use inherited custom properties. Keep the old colour
// through a gesture even if the local clock crosses dusk mid-scroll.
let now=0,clock=13,tick,scroll,count=0;
const html={style:{setProperty(){count++;}},dataset:{}};
vm.runInNewContext(fs.readFileSync('web/market-theme.js','utf8'),{
  document:{documentElement:html,addEventListener(){},querySelector(){}},
  performance:{now:()=>now},Date:class{constructor(){return new Date(2026,11,24,clock,0,0,now);}},
  addEventListener(type,fn,options){if(type==='scroll'){assert.ok(options.passive);scroll=fn;}},
  setInterval(fn){tick=fn;}
});
assert.equal(html.dataset.marketTheme,'day');
now=10;tick();assert.equal(count,3);
clock=18;scroll();now=100;tick();assert.equal(count,3);
now=420;tick();assert.equal(html.dataset.marketTheme,'dusk');
clock=20;tick();assert.equal(html.dataset.marketTheme,'night');
const theme=fs.readFileSync('web/market-theme.css','utf8');
assert.doesNotMatch(theme,/background[^;{}]*:\s*[^;{}]*\bfixed\b/);
assert.match(theme,/body::before\s*{[^}]*pointer-events:none[^}]*var\(--market-backdrop\)/);
