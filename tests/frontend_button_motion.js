// Drive the delegated listener in a browser without the optional date picker.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

function target(){
  const groups=new Map();
  return {
    addEventListener(type,fn){groups.set(type,[...(groups.get(type)||[]),fn]);},
    fire(type,e={}){for(const fn of groups.get(type)||[])fn(e);}
  };
}
const document=Object.assign(target(),{documentElement:{hasAttribute:()=>false}});
const window=Object.assign(target(),{CSS:{supports:()=>true}});
const reduce=target(), forced=target(), frames=[];
const context={document,window,HTMLElement:class{},requestAnimationFrame:fn=>frames.push(fn),
  matchMedia:q=>q.includes('forced')?forced:reduce};
vm.runInNewContext(fs.readFileSync('web/glass-controls.js','utf8'),context);

const motions=[];
function control(kind='compact'){
  return {
    isConnected:true,textContent:'类别',
    parentElement:{matches:()=>false},
    closest(q){return q==='[inert]'?null:this;},
    matches(q){
      return kind==='nav'?q==='.nav>button':kind==='card'?q.includes('.stat-card'):
        kind==='compact'?q.includes('.outline-button'):false;
    },
    querySelector(){return this.icon;},
    getAttribute(){return null;},
    animate(keys,options){
      const action={el:this,keys,options,cancel(){this.cancelled=true;this.oncancel?.();}};
      motions.push(action);
      return action;
    }
  };
}
const click=(el,changes)=>document.fire('click',{isTrusted:true,target:el,button:0,...changes});
const b=control();
click(b);
click(b);
assert.equal(motions.length,1);
assert.equal(motions[0].options.duration,210);
assert.equal(motions[0].keys.at(-1).scale,'1');
motions[0].onfinish();
click(b);
assert.equal(motions.length,2);
reduce.matches=true;reduce.fire('change');
assert.ok(motions[1].cancelled);
click(b);
reduce.matches=false;
forced.matches=true;click(b);forced.matches=false;
click(b,{isTrusted:false});
click(b,{button:2});
b.disabled=true;click(b);b.disabled=false;
click(control('other'));
assert.equal(motions.length,2);

const nav=control('nav');nav.icon=control('icon');
click(nav);
assert.equal(motions.at(-1).el,nav.icon);
document.hidden=true;document.fire('visibilitychange');
assert.ok(motions.at(-1).cancelled);
click(b);
assert.equal(motions.length,3);
document.hidden=false;

const old=control('card'), next=control('card');
old.id='quote-1';
document.getElementById=id=>id===old.id?next:null;
click(old);
old.isConnected=false;
frames.shift()();
assert.equal(motions.length,4);
assert.equal(motions.at(-1).el,next);
window.fire('pagehide');
assert.ok(motions.at(-1).cancelled);
click(old);
reduce.matches=true;
frames.shift()();
assert.equal(motions.length,4);
