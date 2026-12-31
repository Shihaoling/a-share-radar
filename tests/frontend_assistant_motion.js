'use strict';
// Drive the public panel's state changes without issuing account or quote requests.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('web/research-assistant.js','utf8');
const from=source.indexOf('let parkedSelection'), to=source.indexOf('function addTurn(',from);
assert(from>0 && to>from);
function harness(width, top) {
  const motions=[], media=new EventTarget(), doc=new EventTarget();
  media.matches=doc.hidden=false;
  const classes=()=>({set:new Set(),add(k){this.set.add(k)},remove(k){this.set.delete(k)},
    toggle(k,on){if(on)this.add(k);else this.remove(k)}});
  doc.documentElement={classList:classes()};
  const item=(y,w,h)=>({
    classList:classes(), hidden:false, inert:false, top:y, attributes:{},
    getBoundingClientRect(){return {x:width-w-8,y:this.top,width:w,height:h}},
    setAttribute(k,v){this.attributes[k]=v},
    contains(el){return el===ctx.input || el===ctx.close},
    focus(opt){assert(opt.preventScroll); if(!this.inert)doc.activeElement=this},
    animate(frames,timing){
      const a={frames,timing,reversals:0,cancel(){this.cancelled=true},reverse(){this.reversals++}};
      motions.push(a);return a;
    }
  });
  const ctx={
    document:doc,window:{GuanlanQuickReads:{}},innerWidth:width,
    page:'overview',request:null,focusedFund:'',expanded:false,reveal:null,loading:false,
    toggle:item(top,44,44),dock:item(8,Math.min(360,width-16),812),
    close:item(),shade:item(),input:item(),thread:{scrollTop:84},turns:{lastElementChild:null},
    prepareViews(){},paintEffort(){},syncPage(){},cancelFollow(){},updateJump(){},
    setHistoryMenu(){},scroll(){thisBottom()},matchMedia:q=>q.includes('reduced')?media:{matches:false},
    refreshAccount:async()=>{}
  };
  function thisBottom(){ctx.thread.scrollTop=999}
  ctx.dock.hidden=ctx.shade.hidden=true;
  vm.createContext(ctx);
  vm.runInContext(source.slice(from,to),ctx);
  return {ctx,motions,media,doc};
}
for (const [width,y] of [[1420,766],[390,12]]){
  const {ctx:c,motions,doc,media}=harness(width,y);
  const end=()=>c.reveal[0].onfinish();
  c.display(true);
  assert.equal(c.thread.scrollTop,0);
  assert.equal(c.toggle.attributes['aria-expanded'],'true');
  assert.equal(c.dock.inert,false);
  assert.equal(c.toggle.inert,true);
  assert.equal(motions.length,width>620?2:3);
  const first=motions[0];
  assert.equal(first.frames[0].opacity,0);
  assert(!('clipPath' in first.frames[0]));
  assert(!('height' in first.frames[0]));
  assert(first.timing.duration>100 && first.timing.duration<=320);
  c.display(false);
  assert(c.dock.inert && !c.toggle.inert);
  c.display(true);
  assert(motions.every(a=>a.reversals===2));
  end();
  assert(c.toggle.hidden && !c.dock.hidden && !c.shade.hidden);
  assert(!c.reveal && motions.every(a=>a.cancelled));
  c.turns.lastElementChild={};
  c.thread.scrollTop=142;
  c.display(false);
  first.onfinish();
  assert(c.reveal);
  end();
  assert.equal(doc.activeElement,c.toggle);
  assert(!c.toggle.hidden && c.dock.hidden && c.shade.hidden);
  c.thread.scrollTop=0;
  c.display(true);
  assert.equal(c.thread.scrollTop,142);
  media.matches=true;
  media.dispatchEvent(new Event('change'));
  assert(!c.reveal && c.toggle.hidden && !c.dock.hidden);
  const n=motions.length;
  c.display(false);
  assert(!c.toggle.hidden && c.dock.hidden && motions.length===n);
  c.turns.lastElementChild={};
  c.display(true,true);
  assert.equal(c.thread.scrollTop,999);
  assert(motions.length===n);
  media.matches=false;
  c.display(false);
  doc.hidden=true;
  doc.dispatchEvent(new Event('visibilitychange'));
  assert(!c.reveal && c.dock.hidden && !c.toggle.hidden);
  assert(!doc.documentElement.classList.set.has('has-research-dock'));
  assert(!c.toggle.classList.set.has('assistant-revealing'));
  c.display(true);
  assert(!c.reveal && c.toggle.hidden);
  c.display(false);
  doc.hidden=false;
  c.dock.animate=undefined;
  c.display(true);
  assert(!c.reveal && c.toggle.hidden && !c.dock.hidden);
}
