'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
class Element {
  classList={toggle:(name,on)=>{this.attrs[name]=!!on;}};
  constructor(){this.children=[];this.attrs={};this.events={};this.dataset={};this.hidden=false;this.textContent='';this.value='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(k,fn){this.events[k]=fn;}
  setAttribute(k,v){this.attrs[k]=v;}
  fire(k){return this.events[k]({preventDefault(){}});}
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const words=n=>[n.textContent,...n.children.map(words)].join(' ');
function screen(dir,handler,search=''){
  const html=fs.readFileSync('web/'+dir+'/index.html','utf8'),nodes={};
  for(const m of html.matchAll(/<[^<>]*\bid="([^"]+)"[^<>]*>/g)){
    const n=new Element();n.hidden=/\shidden(?:\s|>)/.test(m[0]);nodes[m[1]]=n;
  }
  const urls=[],redirects=[];
  const doc={createElement:()=>new Element(),getElementById:id=>{assert.ok(nodes[id],id);return nodes[id];},addEventListener(){},hidden:false};
  const fetch=async(path,opts)=>{
    urls.push([path,opts]);const [status,payload,served]=await handler(path,opts);
    return {status, headers:{get:field=>field==='Date'?served:null},ok:status>=200 && status<300,json:async()=>payload};
  };
  const timers=new Map();let seq=0;
  const setTimeout=(cb,ms)=>{timers.set(++seq,{cb,ms});return seq;};
  vm.runInNewContext(fs.readFileSync('web/'+dir+'/'+dir+'.js','utf8'),{document:doc,fetch,
    location:{search,replace:url=>redirects.push(url)},setInterval(){},setTimeout,clearTimeout:id=>timers.delete(id),URLSearchParams,AbortSignal,Intl,Date});
  return {nodes,urls,redirects,timers};
}
const guest={user:null,csrf_token:'visitor-csrf'};
const admin={user:{username:'manager',role:'admin'},csrf_token:'admin-csrf'};
const member={user:{username:'member',role:'user'},csrf_token:'member-csrf'};
async function run(){
  let active=guest;
  const account=screen('account',(path,opts)=>{
    if(path.endsWith('/session'))return [200,active];
    const isRegister=path.endsWith('/register');
    assert.equal(opts.headers['X-CSRF-Token'],active.csrf_token);
    assert.equal(opts.method,'POST');
    if(isRegister)assert.deepEqual(JSON.parse(opts.body),{username:'member',password:' test 12 3456 '});
    active=isRegister?member:guest;return [200,active];
  },'?next=https://other.example/');
  await tick();
  const n=account.nodes;
  assert.equal(n.guest.hidden,false);assert.equal(n.member.hidden,true);
  n['register-tab'].fire('click');assert.equal(n.password.attrs.autocomplete,'new-password');
  n.username.value=' member ';n.password.value=' test 12 3456 ';
  n.credentials.fire('submit');await tick();
  assert.equal(n.member.hidden,false);assert.equal(n['admin-link'].hidden,true);assert.equal(n.password.value,'');
  assert.equal(n.name.textContent,'member');assert.deepEqual(account.redirects,[]);
  n.logout.fire('click');await tick();assert.equal(n.guest.hidden,false);
  const redirect=screen('account',()=>[200,admin],'?next=/admin/');await tick();
  assert.deepEqual(redirect.redirects,['/admin/']);
  for(const [user,expected] of [[guest,['/account/?next=/admin/']],[member,[]]]){
    const rejected=screen('admin',()=>[200,user]);await tick();
    assert.equal(rejected.urls.length,1);assert.equal(rejected.nodes.results.hidden,true);assert.deepEqual(rejected.redirects,expected);
  }
  const p={minutes:12,requests:6,success:5,failed:1,avg_requests_per_minute:.5,usage_responses:1,input_tokens:0,output_tokens:41,total_tokens:41};
  const empty={minutes:0,requests:null,avg_requests_per_minute:null,usage_responses:0};
  const history={requests:2,usage_responses:1,input_tokens:9,output_tokens:11,total_tokens:20};
  const snapshot={schema_version:1,as_of:'2026-11-19T15:00:00+08:00',coverage:{since:'2026-11-18T15:00:00+08:00',through:'2026-11-19T15:00:00+08:00',note:'只计完整分钟'},
    relay:{rolling_60s:13,cumulative:{requests:998}},
    primary:{periods:{trading:p,other:empty},rolling_60s:0,limit_per_minute:100,cumulative:{requests:123}},
    minimax:{periods:{trading:p,other:empty},historical:{news_analysis:history,training_labels:history}},
    sources:[{id:'sxdata',route:'primary',label:'行情与资讯主接口',status:'cooling_down'}]};
  snapshot.relay.publication_timing={day:'2026-11-19',groups:[
    {group:'core',updates:4248,pairs:3889,from_at:1795042200,last_at:1795045800,median:31,p95:68,within60:91.35,lag90:8},
    {group:'ths',updates:2225,pairs:444,from_at:1795042200,last_at:1795045800,median:32,p95:64,within60:94.3,lag90:17},
    {group:'etf',updates:500,pairs:0,from_at:1795042210,last_at:1795042210,lag90:55}]};
  snapshot.relay.intraday_quality={through:'2026-11-19T14:58:05+08:00',groups:[
    {api:'rt_k',route:'primary',requests:42,ok:39,timeout:2,empty:1,limited:0,invalid:0,other:0,median_ms:1360,p90_ms:2300},
    {api:'rt_k',route:'backup',requests:1,ok:1,timeout:0,empty:0,limited:0,invalid:0,other:0,median_ms:800,p90_ms:800}]};
  snapshot.primary.apis={index_daily:{starts:123,periods:{trading:p,other:empty}}};
  snapshot.minimax.scopes={training_labels:{...p,periods:{trading:p,other:empty}}};
  snapshot.minimax.observed={...p,since:'2026-11-19T10:00:00+08:00'};
  snapshot.minimax.scope_labels={market_reading:'市场简评'};
  const recent={requests:3,input_tokens:11,output_tokens:5,total_tokens:16,token_receipts:2};
  snapshot.minimax.rolling={60:{...recent,observed_seconds:60,scopes:{market_reading:recent}}};
  const now=Date.now()/1000;
  snapshot.as_of=new Date(now*1000).toISOString();
  snapshot.relay.expires_at=new Date((now+7200)*1000).toISOString();
  snapshot.relay.recovery_runs={day:'2026-11-19',checks:[],attempts:{day:'2026-11-19',runs:[
    {at:'2026-11-19T19:00:00+08:00',local:false,status:'partial',issues:{minutes:'database_busy'}},
    {at:'2026-11-19T19:04:00+08:00',local:true,status:'ready',issues:{}}
  ]}};
  snapshot.relay.capture={checked_at:snapshot.as_of,state:'ok',board_at:snapshot.as_of,recent_boards:1411};
  snapshot.minimax.plan={fresh:true,interval:{start:now-7000,end:now+11000,used:42,remaining:58},
    checked_at:now,available:{archive:false,chat:true,batch:false},recent:{seconds:420,drop:8}};
  const rejected={...recent,failed:1,failed_tokens:7,failed_token_receipts:1,failed_samples:1,failed_ms:3180};
  snapshot.minimax.rolling.plan={...rejected,scopes:{market_reading:{...rejected,accepted:2,efforts:{medium:3}}}};
  let usageOk=true,served,limit=100,session=admin,blocked=false;
  let prompt={id:'market_reading',label:'市场简评',inputs:'行情与资讯',system_prompt:'系统约束',note:'',revision:0,reasoning_effort_override:null,default_reasoning_effort:'medium'};
  const board=screen('admin',(path,opts)=>{
    if(path.endsWith('/session'))return [200,session];
    if(path.endsWith('/usage'))return usageOk?[200,snapshot,served]:[503,{message:'离线'}];
    if(path.endsWith('/minimax-prompts')){
      if(opts.method==='POST'){
        const body=JSON.parse(opts.body);
        assert.equal(opts.headers['X-CSRF-Token'],admin.csrf_token);
        assert.deepEqual(body,{stage:'market_reading',note:'保留主要数据',revision:0,reasoning_effort:'xhigh'});
        prompt={...prompt,note:body.note,revision:1,reasoning_effort_override:body.reasoning_effort,system_prompt:'系统约束\n保留主要数据'};
        return [200,prompt];
      }
      return [200,{max_note:800,stages:[prompt],reasoning_efforts:['low','medium','high','xhigh','max']}];
    }
    assert.equal(path,'/api/admin/policy');
    if(opts.method==='POST'){
      assert.equal(opts.headers['X-CSRF-Token'],admin.csrf_token);
      if(blocked)return [503,{}];limit=JSON.parse(opts.body).limit_60s;
    }
    return [200,{limit_60s:limit,maximum:100,expires_at:'2026-12-20T22:06:00+08:00'}];
  });
  await tick();
  const b=board.nodes;
  assert.equal(b.results.hidden,false);assert.equal(b['relay-now'].textContent,'0');
  assert.equal(b['relay-total'].textContent,'123');
  assert.match(b['capture-state'].textContent,/分时任务正常.*同花顺最近报价.*1,411 个板块/);
  snapshot.relay.capture={...snapshot.relay.capture,state:'partial',failed:['watches','private-value'],recent_boards:0};
  await b.refresh.fire('click');
  assert.match(b['capture-state'].textContent,/访问队列暂时异常.*近 3 分钟尚无有效板块报价/);
  assert.doesNotMatch(b['capture-state'].textContent,/private-value/);
  assert.equal(b['capture-state'].dataset.error,'true');
  assert.equal(b['quote-cadence'].hidden,false);
  assert.match(words(b['quote-cadence-rows']),/核心股.*31 秒.*68 秒.*91.3.*8 秒.*4,248.*3,889.*同花顺成分等权.*32 秒.*ETF 成交.*55 秒/);
  assert.equal(b['quote-quality'].hidden,false);
  assert.match(words(b['quote-quality-rows']),/个股 · 主源.*39 \/ 42.*2\.3 秒.*个股 · 历史备用.*800 毫秒/);
  assert.equal(b['model-tokens'].textContent,'40');assert.equal(b['model-count'].textContent,'4');
  assert.match(words(b.periods),/主接口.*0\.5/);assert.match(words(b.sources),/行情与资讯主接口.*冷却中/);
  assert.doesNotMatch(words(b.sources),/22:06:00/);
  assert.equal(b['backup-expiry'],undefined);
  assert.match(b['recovery-runs-title'].textContent,/在线部分完成.*分时数据库繁忙.*本地复查/);
  assert.equal(b['recovery-runs-title'].attrs.negative,true);
  assert.match(words(b['relay-apis']),/index_daily.*123/);assert.match(words(b['model-scopes']),/持续计量合计.*训练数据打标.*历史资讯分析.*历史训练打标/);
  const historyTraining=b['model-scopes'].children.find(n=>n.children[0].textContent==='历史训练打标');
  assert.deepEqual(historyTraining.children.slice(-5).map(cell=>cell.textContent),['9','11','20','—','—']);
  assert.match(words(b['rolling-usage']),/近 1 分钟 3 11 5 16 2 \/ 3/);
  assert.match(words(b['quota-usage']),/市场简评.*中 3.*2 \/ 3/);
  assert.match(b['quota-stats'].textContent,/未通过 1 次.*7 Token.*3.2 秒/);
  assert.match(b['quota-title'].textContent,/剩余 58% · 已用 42%/);
  assert.match(b['quota-rate'].textContent,/7 分钟.*8 个百分点/);
  assert.match(words(b['rolling-usage']),/本期 5 小时 3 11 5 16/);
  snapshot.minimax.progress={delivery:[{source:'财联社',lane:'live',samples:3,arrival:{n:3,median:1900},
    admission:{n:3,median:.3},file:{n:3,median:1.7},digest:{n:2,median:560}}]};
  snapshot.minimax.plan.sampling={first_at:now-6800,last_at:now,samples:48,gaps:1,longest_gap:213};
  snapshot.minimax.plan.closed_windows=[{start:now-25000,end:now-7000,initial:99,remaining:43,minimum:41,
    samples:310,gaps:0,increases:1,requests:40,token_receipts:39,total_tokens:38077}];
  snapshot.minimax.plan.interval.end=now+7400;
  snapshot.minimax.plan.lanes={announcements:{reason:'spacing',eligible_at:now+300,floor:9,mode:'reserved'}};
  snapshot.minimax.progress.queues={announcements:{pending:208,due:4,blocked:1,first_at:snapshot.as_of,as_of:snapshot.as_of,
    days:[{day:'2026-11-19',added:20,completed:13,reopened:1,failed:1,expired:2,net:6,important_same_day:2,
      important_received_today:3,failed_tokens:null,failed_batches:1,failed_receipts:0,retries:2,retry_tokens:1855,
      retry_batches:1,retry_receipts:1,upgraded:2}]}};
  snapshot.minimax.progress.news_health={days:4,through:'2026-11-19',alerts:[{source:'新浪',kind:'queue',pending:4,rounds:2,
    oldest:snapshot.as_of}],by_session:[{source:'同花顺',session:'trading',admitted:3,candidates:5,arrival:{n:3,median:12,p90:22}},
    {source:'财联社',session:'weekend',admitted:12,candidates:14,file:{n:5,median:.1,p90:3}}]};
  snapshot.relay.publication_timing.windows={closing:[{group:'etf_zero',updates:6,pairs:0,repeated:20,regressed:1,carried:3}]};
  await b.refresh.fire('click');
  assert.match(words(b['queue-lanes']),/公告.*208 篇待处理.*两批需错开/);
  assert.match(words(b['queue-days']),/20 13 1 1 2 \+8 \+6 2 \/ 3/);
  assert.match(words(b['queue-retries']),/0 \/ 1 — 2 1 \/ 1 1,855/);
  assert.match(b['news-stall'].textContent,/新浪 4 条已返回待入库.*2 轮/);
  b['delivery-select'].value='weekend';b['delivery-select'].fire('change');
  assert.doesNotMatch(words(b['delivery-days']),/同花顺/);
  assert.match(words(b['delivery-days']),/财联社.*周末.*14 \/ 12.*<1秒 \/ 3秒/);
  b['quote-cadence-period'].value='closing';b['quote-cadence-period'].fire('change');
  assert.match(words(b['quote-cadence-rows']),/零成交.*20 \/ 1 \/ 3/);
  assert.equal(b['quote-quality-period'].value,'closing');
  b['quote-quality-period'].value='day';b['quote-quality-period'].fire('change');
  assert.match(words(b['rolling-usage']),/本期 4 小时 3 11 5 16/);
  assert.match(words(b['news-stages-rows']),/财联社 · 常规.*31 分 40 秒.*<1 秒.*2 秒.*9 分 20 秒.*2 条/);
  assert.equal(b['quota-windows'].hidden,false);
  assert.match(words(b['quota-windows-rows']),/99% → 43%.*有回升.*41%.*39 \/ 40/);
  assert.match(b['quota-health'].textContent,/48 次.*3.6 分钟/);
  const savedPlan=snapshot.minimax.plan;
  snapshot.minimax.plan={fresh:false,poll_error:{at:now,failures:2,reason:'window'}};
  await b.refresh.fire('click');
  assert.match(b['quota-window'].textContent,/时间窗.*连续 2 次/);
  assert.doesNotMatch(words(b['rolling-usage']),/本期/);
  assert.equal(b['quota-meter'].hidden,true);
  snapshot.minimax.plan=savedPlan;
  await b.refresh.fire('click');
  assert.equal(b['prompt-section'].hidden,false);
  assert.equal(b['prompt-template'].textContent,'系统约束');
  assert.match(words(b['prompt-effort']),/默认 · 中（medium）/);
  b['prompt-note'].value='保留主要数据';b['prompt-note'].fire('input');
  b['prompt-effort'].value='xhigh';b['prompt-effort'].fire('change');
  await b.refresh.fire('click');assert.equal(b['prompt-note'].value,'保留主要数据');assert.equal(b['prompt-effort'].value,'xhigh');
  await b['prompt-form'].fire('submit');assert.match(b['prompt-template'].textContent,/保留主要数据/);
  const usageRequests=()=>board.urls.filter(([url,opts])=>url.endsWith('/policy') && opts.method==='POST').length;
  b['policy-limit'].value='101';await b['policy-form'].fire('submit');assert.equal(usageRequests(),0);
  b['policy-limit'].value='45';b['policy-limit'].fire('input');await b.refresh.fire('click');
  assert.equal(b['policy-limit'].value,'45');
  await b['policy-form'].fire('submit');assert.equal(limit,45);assert.match(b['policy-state'].textContent,/当前上限 45/);
  blocked=true;b['policy-limit'].value='23';await b['policy-form'].fire('submit');assert.equal(limit,45);assert.equal(b['policy-state'].dataset.error,'true');
  usageOk=false;await b.refresh.fire('click');assert.equal(b['relay-total'].textContent,'123');assert.match(b.status.textContent,/上次/);
  assert.equal(board.timers.size,1);
  const expiry=[...board.timers.values()][0];
  assert.ok(expiry.ms>145000&&expiry.ms<=150000);
  expiry.cb();
  assert.equal(b['quota-title'].textContent,'等待新读数');
  assert.equal(b['quota-stages'].hidden,true);
  assert.equal(b['quota-meter'].hidden,true);
  assert.match(b['quota-tasks'].textContent,/过期/);
  assert.doesNotMatch(words(b['rolling-usage']),/本期/);
  assert.match(words(b['rolling-usage']),/近 1 小时/);
  usageOk=true;snapshot.minimax.plan.interval.end=now+2;
  await b.refresh.fire('click');
  const end=[...board.timers.values()][0];
  assert.ok(end.ms>0&&end.ms<=2000);
  end.cb();
  assert.equal(b['quota-meter'].hidden,true);
  snapshot.minimax.plan.interval.end=now+7400;
  snapshot.as_of=new Date((now+151)*1000).toISOString();
  await b.refresh.fire('click');
  assert.equal(board.timers.size,0);
  assert.equal(b['quota-meter'].hidden,true);
  snapshot.as_of=new Date(now*1000).toISOString();
  snapshot.relay.capture={checked_at:snapshot.as_of,state:'ok',board_at:snapshot.as_of,recent_boards:1411};
  await b.refresh.fire('click');
  assert.equal(b['quota-meter'].hidden,true);
  assert.match(b.status.textContent,/统计快照未更新/);
  assert.match(b['capture-state'].textContent,/超过 90 秒未更新/);
  // The response is fresh, but the last successful dashboard snapshot is old.
  snapshot.minimax.plan.checked_at=now+151;
  snapshot.as_of=new Date((now+151)*1000).toISOString();
  served=new Date((now+305)*1000).toUTCString();
  await b.refresh.fire('click');
  assert.equal(b['quota-meter'].hidden,true);
  assert.equal(board.timers.size,0);
  assert.match(b.status.textContent,/统计快照未更新/);
  snapshot.minimax.plan.checked_at=now+305;
  snapshot.as_of=new Date((now+305)*1000).toISOString();
  await b.refresh.fire('click');
  assert.equal(b['quota-meter'].hidden,false);
  assert.equal(b.status.textContent,'');
  expiry.cb();
  assert.equal(b['quota-meter'].hidden,false);
  usageOk=true;snapshot.sources=[];snapshot.minimax.historical={};await b.refresh.fire('click');
  assert.equal(b['backup-expiry'],undefined);
  assert.match(words(b.sources),/暂无/);assert.equal(b['model-tokens'].textContent,'—');assert.equal(b['model-count'].textContent,'—');
  session=guest;await b.refresh.fire('click');assert.equal(b.results.hidden,true);assert.equal(b['policy-section'].hidden,true);assert.equal(b['relay-total'].textContent,'—');
  assert.equal(board.timers.size,0);
  assert.equal(b['capture-state'].textContent,'');
  assert.deepEqual(board.redirects,['/account/?next=/admin/']);
  console.log('Account and administration DOM checks passed');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
