'use strict';
// Replay split NDJSON in memory. No browser, current account or API required.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
{
  const sections=fs.readFileSync('web/section-pages.js','utf8');
  const start=sections.indexOf('function readingRange(');
  const range=vm.runInNewContext(sections.slice(start,sections.indexOf('function announcementAnalysisCard',start))+';readingRange');
  assert.equal(range({basis:'title',source_chars:0}),'仅据公告标题');
  assert.equal(range({basis:'title',source_chars:1100,pages:[1,3]}),'引文来自公告标题');
  assert.equal(range({basis:'original',source_chars:1100,pages:[1,1,3]}),'公告原文节选 第 1、3 页 1,100 字符');
}
const source=fs.readFileSync('web/research-assistant.js','utf8');
function fragment(start,end){
  const from=source.indexOf(start), through=source.indexOf(end,from);
  assert.ok(from>=0 && through>from,start);
  return source.slice(from,through);
}
class Element {
  constructor(tag){
    this.tag=tag;this.children=[];this.dataset={};this.classes=new Set();
    this.classList={remove:name=>this.classes.delete(name)};
  }
  get lastElementChild(){return this.children.at(-1);}
  get childElementCount(){return this.children.length;}
  append(...nodes){this.children.push(...nodes);}
  after(node){this.next=node;}
  remove(){this.removed=true;}
  setAttribute(name,value){this[name]=value;}
  addEventListener(){}
  set innerHTML(_){throw new Error('Untrusted material must never be HTML');}
}
const element=()=>new Element('div');
function fresh(){
  return {progress:element(),steps:element(),summary:element(),stage:element(),response:element(),started:10};
}
const rendered=[];
let scrolls=0;
const context={
  document:{createElement:tag=>new Element(tag)},performance:{now:()=>310},
  input:{},thread:{scrollTop:100,scrollHeight:600,clientHeight:500},
  requestAnimationFrame:fn=>fn(),updateJump(){},scroll(){scrolls++},
  renderAnswer:(_,text)=>rendered.push(text),openRequestedPages(){},showSources(){},TextDecoder,URL,
};
vm.runInNewContext([
  fragment('const sourceLinks =','const titles ='),
  fragment('const webOrigins=','let request,'),
  fragment('function displayLabel(','async function loadCatalog('),
  fragment('function addStep(','function setHistoryMenu('),
].join('\n'),context);
const date='2026-12-18', report={kind:'研报',date,title:'行业研究',quote:'订单增长但交付仍有不确定性。',
  href:'/reports/?id='+'a'.repeat(24)+'&page=8',page:8};
const filing={kind:'公告',date,title:'公司进展更正公告',href:'/#news-announcements'};
const proof={type:'evidence',items:[report,filing]};
assert.equal(context.node('div','assistant-note','引用 · 股票').textContent,'引用 股票');
assert.equal(context.node('div','assistant-note','阿尔弗雷德·诺贝尔').textContent,'阿尔弗雷德·诺贝尔');
assert.equal(context.node('div','assistant-message assistant-question','指数 · 基金').textContent,'指数 · 基金');
const turn=fresh();
context.update(turn,{type:'step',label:'已读取',detail:'已核对两份材料'});
const note=turn.readout;
scrolls=0;
context.update(turn,proof);
const preview=turn.preview;
assert.ok(note.removed);
assert.equal(preview.children.length,2);
assert.equal(turn.progress.dataset.evidenceMs,'300');
assert.equal(turn.steps.children.length,1);
assert.deepEqual(rendered,[]);
const link=preview.children[0].children[0];
assert.equal(link.href,report.href);
assert.equal(link.target,'_blank');
assert.equal(link.rel,'noopener noreferrer');
assert.match(link.textContent,/第 8 页/);
assert.match(preview.children[0].children[1].textContent,/交付仍有不确定性/);
assert.match(preview.children[1].children[0].textContent,/公告标题/);
const notice='/?announcement=8abc12fa9130fe0e&day='+date+'#news-announcements';
const direct=fresh();
context.update(direct,{type:'evidence',items:[{...filing,href:notice}]});
assert.equal(direct.preview.children[0].children[0].href,notice);
assert.match(direct.preview.children[0].children[0]['aria-label'],/定位公告/);
const story='/?story=stock-api-news-'+'12'.repeat(12)+'&day='+date+'#news';
const related=fresh();
context.update(related,{type:'evidence',items:[{kind:'快讯',date,title:'收盘后的政策进展',href:story}]});
assert.equal(related.preview.children[0].children[0].href,story);
assert.match(related.preview.children[0].children[0]['aria-label'],/定位快讯/);
for(const url of [story.replace(date,'2026-02-30'),story.replace('stock-api','elsewhere'),
  story.replace('&day','&extra=1&day'),story.replace('#news','#news-policy')])assert.equal(context.sourceHref(url),null);
assert.equal(context.sourceHref(notice.replace(date,'2026-02-30')),'/#news-announcements');
assert.equal(context.sourceHref(notice.replace('&day','&next=/admin/&day')),null);
assert.equal(context.sourceHref(notice.replace('8abc12fa9130fe0e','../../other')),null);
const mismatch=fresh();
context.update(mismatch,{type:'evidence',items:[{...filing,href:notice,date:'2026-12-15'}]});
assert.equal(mismatch.preview,undefined);
context.update(turn,proof);
context.update(turn,{type:'step',label:'复核研究回答'});
assert.equal(turn.preview,preview);
assert.equal(scrolls,0);

for(const change of [{href:'/admin/'},{href:'https://example.invalid'},{href:'javascript:void(0)'},
                     {page:7},{title:'<img onerror=bad>'},{date:'2099-01-01\n'},{title:'长'.repeat(141)}]){
  const unsafe=fresh();
  context.update(unsafe,{type:'evidence',items:[{...report,...change}]});
  assert.equal(unsafe.preview,undefined);
}
const official={kind:'web',title:'政策说明',publisher:'中国证监会',basis:'页面正文',
  href:'https://www.csrc.gov.cn/some/article.htm'};
assert.equal(context.referenceHref(official),official.href);
assert.ok(!context.sourceHref(official.href)); // Auto-open remains restricted to local pages.
for(const href of ['https://www.csrc.gov.cn.fake.org/test','http://www.csrc.gov.cn/test',
  'https://www.csrc.gov.cn/redirect','https://www.csrc.gov.cn/@example.com',
  'https://www.csrc.gov.cn/../test','https://www.csrc.gov.cn/test?url=https://example.com',
  'https://www.csrc.gov.cn/anything.js','https://user@www.csrc.gov.cn/test','javascript:test']){
  assert.equal(context.referenceHref({...official,href}),null,href);
}
const network=fresh();
context.update(network,{type:'evidence',items:[official,{...official,href:'https://fake.example/test'}]});
assert.equal(network.preview.children.length,1);
assert.equal(network.online,true);
assert.equal(network.preview.children[0].children[0].rel,'noopener noreferrer');
context.update(network,{type:'error',message:'中断'});
assert.ok(network.preview.removed);
const failed=fresh();
context.update(failed,proof);
context.update(failed,{type:'error',message:'服务中断'});
assert.ok(failed.preview.removed);
assert.equal(failed.steps.children.length,0);

async function checkFinal(){
  const answer={type:'answer',answer:'复核完成。[1]',progress:{elapsed_ms:270},sources:[]};
  const bytes=new TextEncoder().encode([proof,answer,answer].map(r=>JSON.stringify(r)).join('\n')+'\n');
  let offset=0;
  const response={ok:true,body:{getReader:()=>({
    read:async()=>({done:offset>=bytes.length,value:bytes.slice(offset,offset+=7)}),
    releaseLock(){},
  })}};
  await context.receive(response,event=>context.update(turn,event));
  assert.deepEqual(rendered,[answer.answer]);
  assert.ok(preview.removed);
  assert.equal(turn.progress.open,false);
  assert.match(turn.summary.textContent,/分析过程 2 步/);
  assert.equal(scrolls,0);
}
checkFinal().catch(error=>{console.error(error);process.exitCode=1;});
