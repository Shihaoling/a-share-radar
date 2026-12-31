'use strict';
// Exercise the workbench with real mounting logic, without polling a server.
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

function fixture(){
  const app=fs.readFileSync('web/app.js','utf8');
  const code=app.slice(app.indexOf('const agencyRibbon=(()=>{'),app.indexOf('function overview(d,partial=false)'))
    .replace(/import\('\/agency-news[.]js[^']*'\)/,'read()');
  let anchor,reads=0,accept,fail;
  const state={page:'overview'},task={failures:0};
  const publications=new Map([['agencyNews',task]]);
  const context={state,publications,relayOnly:true,
    document:{getElementById:id=>anchor?.id===id?anchor:null},
    h:(tag,attrs={},...children)=>({tag,...attrs,children,
      setAttribute(key){if(key==='hidden')this.hidden=true;},
      replaceWith(node){anchor=node;}}),
    read:()=>{reads++;return new Promise((resolve,reject)=>{accept=resolve;fail=reject;});},
    s:null,displayLabel:null,chinaDay:null,dateKey:null,fundAsset:null
  };
  vm.runInNewContext(code+'\nthis.unit=agencyRibbon;',context);
  return {state,task,context,
    mount(){anchor=context.unit.mount();return anchor;},
    update:context.unit.update,get anchor(){return anchor;},get reads(){return reads;},
    done(){accept({createRibbon:()=>({mount:()=>({id:'agency-news'})})});},
    fail(){fail(new Error('optional asset unavailable'));}
  };
}
async function run(){
  const ok=fixture();
  assert.equal(ok.mount()['aria-busy'],'true');
  assert.ok(!ok.anchor.hidden);
  assert.equal(ok.reads,0);
  ok.state.agencyNews={items:[{}]};
  ok.update();ok.update();
  assert.equal(ok.reads,1);
  assert.ok(!ok.anchor.hidden);
  ok.done();await new Promise(setImmediate);
  assert.equal(ok.anchor.id,'agency-news');

  for(const why of ['empty','feed','module','navigate']){
    const t=fixture();
    t.mount();
    if(why==='feed')t.task.failures=1;
    else t.state.agencyNews={items:why==='empty'?[]:[{}]};
    t.update();
    if(why==='module')t.fail();
    if(why==='navigate'){t.state.page='stocks';t.done();}
    await new Promise(setImmediate);
    assert.equal(t.anchor.id,'agency-anchor');
    if(why!=='navigate')assert.ok(t.anchor.hidden);
  }
  const local=fixture();
  local.context.relayOnly=false;
  assert.equal(local.mount(),null);
  assert.equal(local.reads,0);
  const demo=fixture();
  demo.state.demo=true;
  assert.equal(demo.mount(),null);
}
run().catch(error=>{console.error(error);process.exitCode=1;});
