'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const moduleText=fs.readFileSync('web/training-progress/market-coverage.js','utf8');
const cut=(a,b)=>moduleText.slice(moduleText.indexOf(a),moduleText.indexOf(b,moduleText.indexOf(a)));
const listeners={},seen=[];
const env={track:{addEventListener:(k,fn)=>{listeners[k]=fn;},focus:()=>{}},
  pick:e=>seen.push([e.clientX,e.clientY]),select:i=>seen.push(i),
  days:[['2026-12-18'],['2026-12-21']],get:()=>({hidden:false,getBoundingClientRect:()=>({top:270,bottom:330})}),
  innerHeight:700
};
vm.runInNewContext([
  cut('  const day=d=>','  const labels='),
  cut('  function pendingDays(','  function queueRows('),
  cut('let receiptPointer=null;', "track.addEventListener('keydown'")
].join('\n'),env);
const base={day:'2026-12-18',eligible:5578,verified:816,checked_at:'2027-01-01T03:50:00+08:00'};
const other={...base,day:'2026-12-21',eligible:5575,verified:5338,unmatched_closes:237};
const read=a=>env.pendingDays(a);
assert.equal(read({progress:base}).length,1);
assert.equal(read({progress:base,other_days:[other]}).length,2);
assert.equal(read({progress:base,other_days:[other,other]})[1].held,237);
assert.equal(read({progress:base,other_days:[other],sessions:[[other.day,5215,5575]]}).length,1);
assert.equal(read({progress:other,other_days:[null,other,other]}).length,1);
for(const invalid of [{verified:true},{verified:5578},{eligible:0},{day:'2026-12-32'},{checked_at:'2026-11-01T03:50:00+08:00'}]){
  assert.equal(read({progress:{...base,...invalid}}).length,0);
}
for(const unmatched_closes of [true,-1,238,'237']){
  assert.equal(read({progress:{...other,unmatched_closes}})[0].held,0);
}
const click={clientX:195,clientY:212,pointerType:'mouse',buttons:0};
env.focusReceipt(base.day,click);
assert.deepEqual(seen,[0]);
listeners.pointermove(click);
assert.deepEqual(seen,[0]);
listeners.pointermove({...click,clientX:205});
assert.deepEqual(seen,[0,[205,212]]);
env.focusReceipt(other.day,click);
listeners.pointerdown(click);
assert.deepEqual(seen,[0,[205,212],1,[195,212]]);
