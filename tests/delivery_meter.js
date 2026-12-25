// Isolated synthetic contexts only. No network, browser state, fixtures or DOM data.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'..','web','delivery-time.js'),'utf8');

function run(v={}){
  const epoch=Date.parse((v.day||'2026-12-18')+'T'+(v.time||'10:00:00')+'+08:00');
  const file=epoch-(v.wait??13)*1000;
  const seen=[],frames=[],events={},delayed=[];
  let clock=0,drift=0,draws=0;
  const node={isConnected:true,getBoundingClientRect:()=>({top:30,left:20,width:40,height:10,right:60,bottom:40}),
    contains:value=>value===node};
  const state={page:v.news?'news':'overview',demo:v.demo||false};
  const key=v.news?'cloudNews':'liveQuotes';
  state[key]={version:'old',id:'do-not-send'};
  if(v.first)delete state[key];
  const packet={version:'fresh',id:'never-send'};
  const listener=(name,cb)=>{events[name]=cb;};
  const document={hidden:!!v.hidden,addEventListener:listener,elementFromPoint:()=>v.covered?null:node};
  const navigator={...v.navigator};
  const sandbox={
    navigator,document,innerWidth:800,innerHeight:600,state,indexView:{region:v.region||'china'},
    newsPageView:{section:v.section||'news',quickPage:v.page||1},
    location:{origin:v.origin||'https://mystockmarket.online',search:'?do-not-send'},
    performance:{now:()=>clock},Date:class extends Date{static now(){return epoch+clock+drift;}},
    requestAnimationFrame:cb=>frames.push(cb),setTimeout:cb=>delayed.push(cb),
    addEventListener:listener,
    expectedIndexSession:(_,at)=>new Date(at+28800000).getUTCDay()%6&&sandbox.chinaClock.format(at)>='09:30',
    chinaClock:{format:at=>new Date(at+28800000).toISOString().slice(11,19)},
    fetch:(url,options)=>{seen.push(JSON.parse(JSON.stringify({url,...options})));return Promise.resolve();},
    Math:Object.assign(Object.create(Math),{random(){draws++;return v.random??0;}})
  };
  sandbox.window=sandbox;
  sandbox.top=v.framed?{}:sandbox;
  vm.runInNewContext(source,sandbox);
  const meter=sandbox.GuanlanArrival,finish=meter?.start(key);
  if(finish){
    const headers={'Date':new Date(epoch).toUTCString(),'Last-Modified':new Date(file).toUTCString(),...v.headers};
    if(v.switch)events['radar:navigate']();
    if(v.hiddenDuringRead){
      document.hidden=true;events.visibilitychange();document.hidden=false;events.visibilitychange();
    }
    clock+=v.read??130;
    if(v.same)packet.version='old';
    finish({status:v.status||200,headers:{get:k=>headers[k]??null},redirected:v.redirect},packet);
    state[key]=packet;
    const slot=meter[v.news?'n':'q'];
    if(!v.noCard&&slot){
      slot(node,v.unknown?null:file-(v.age??9)*1000);
      if(v.duplicate)slot(node,file-1234);
    }
    assert.equal(seen.length,0);
    assert.equal(draws,0);
    clock+=16;
    frames.shift()?.();
    assert.equal(seen.length,0);
    assert.equal(draws,0);
    if(v.disconnected)node.isConnected=false;
    if(v.hiddenFrame)document.hidden=true;
    if(v.gpcFrame)navigator.globalPrivacyControl=true;
    if(v.replaced)state[key]={};
    if(v.clockJump)drift+=5000;
    if(v.pagehide)events.pagehide();
    clock+=v.delay??16;
    frames.shift()?.();
    delayed.forEach(fn=>fn());
    assert.equal(frames.length,0);
  }
  return {seen,draws,installed:!!meter,armed:!!sandbox.GuanlanArrival};
}

for(const options of [{navigator:{webdriver:true}},{navigator:{doNotTrack:'1'}},{navigator:{globalPrivacyControl:true}},
  {origin:'http://mystockmarket.online'},{origin:'https://mystockmarket.online.test'},{framed:true},{hidden:true}]){
  assert.equal(run(options).installed,false);
}
const sample=run({duplicate:true});
assert.deepEqual(sample.seen,[{url:'/api/arrival-time',method:'POST',headers:{'X-Arrival-Time':'qi.9.13.13.3'},
  credentials:'omit',referrerPolicy:'no-referrer',mode:'same-origin',redirect:'error',cache:'no-store',priority:'low'}]);
assert.equal(sample.draws,1);
assert.equal(sample.armed,false);
const declined=run({random:.125});
assert.equal(declined.seen.length,0);
assert.equal(declined.draws,1);
assert.equal(declined.armed,false);
for(const v of [{first:true},{demo:true},{region:'foreign'},{news:true,page:2},{news:true,section:'news-policy'},
  {switch:true},{pagehide:true},{hiddenDuringRead:true},{noCard:true},{covered:true},{hiddenFrame:true},
  {gpcFrame:true},{disconnected:true},{replaced:true},{clockJump:true},{read:6000},{delay:3000},
  {headers:{Age:'1'}},{headers:{Age:'invalid'}},{headers:{Date:'bad'}},{headers:{'Last-Modified':'bad'}},
  {headers:{Date:'Fri, 18 Dec 2026 02:00:03 GMT'}},{headers:{Date:'Fri, 18 Dec 2026 01:59:57 GMT'}},
  {redirect:true},{same:true},{status:304},{wait:-1},{wait:60},{news:true,wait:90},{time:'16:00:00',wait:360},
  {age:-1},{age:600},{unknown:true},{news:true,age:86400}]){
  const value=run(v);
  assert.equal(value.seen.length,0,JSON.stringify(v));
  assert.equal(value.draws,0);
}
const code=v=>run(v).seen[0].headers['X-Arrival-Time'];
for(const time of ['09:30:00','11:30:59','13:00:00','15:00:59'])assert.ok(code({time}).startsWith('qi.'));
for(const time of ['09:29:59','11:31:00','12:59:59','15:01:00'])assert.ok(code({time}).startsWith('qo.'));
assert.equal(code({news:true,age:2049}),'ni.204.13.13.3');
assert.equal(code({news:true,day:'2026-12-19',unknown:true}),'no.x.13.13.3');
assert.equal(code({origin:'https://www.mystockmarket.online',time:'17:01:12',wait:359}),'qo.9.359.13.3');
// The administration view also works during rolling upgrades and keeps
// underpopulated buckets distinct from a measured zero.
const admin=fs.readFileSync(path.join(__dirname,'..','web','admin','admin.js'),'utf8');
const cells={};
const env={
  $:id=>cells[id]??={replaceChildren(...rows){this.rows=rows;}},
  count:n=>String(n??'—'),known:Number.isFinite,row:(head,fields)=>[head,...fields],
  hint(){},stamp(){return '';}
};
vm.runInNewContext(admin.slice(admin.indexOf('  function displayVisitors('),admin.indexOf('  function clearPrivate(')),env);
env.displayVisitors({});
assert.equal(cells['visitor-arrivals'].rows[0][0],'暂无可见更新样本');
env.displayVisitors({arrivals_7d:[{
  kind:'news',day:'2026-12-18',session:'open',source:{n:2},request:{n:5,p50_ms:0,p95_ms:50},
  delivery:{n:5,p50_ms:2000,p90_ms:5000,p95_ms:6000}
}]});
assert.deepEqual(cells['visitor-arrivals'].rows[0],['2026-12-18 · 快讯 · 盘中','5','2','样本不足','—','＜0.01 秒 / 0.05 秒','—','2 秒 / 5 秒 / 6 秒']);
console.log('Anonymous foreground delivery checks passed.');
