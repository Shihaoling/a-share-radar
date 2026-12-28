'use strict';
// Browser-free coverage of the assistant's read-only visual projection.
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const hash=p=>require('node:crypto').createHash('sha256').update(fs.readFileSync(p)).digest('hex').slice(0,16);
const entry=fs.readFileSync('web/research-assistant.js','utf8');
for(const path of ['assistant-views.js','assistant-views.css']){
  assert(entry.includes('/'+path+'?v='+hash('web/'+path)),path+' revision');
}
const src=fs.readFileSync('web/assistant-views.js','utf8');
assert(!/innerHTML|insertAdjacentHTML|eval\(/.test(src));
class Element {
  constructor(tag='',style='',text=''){
    this.tag=tag;this.className=style;this.textContent=text;this.style={};
    this.attrs={};this.handlers={};this.children=[];
    this.classList={add:v=>{this.className+=' '+v;},toggle:()=>{}};
  }
  append(...parts){this.children.push(...parts);}
  prepend(...parts){this.children.unshift(...parts);}
  setAttribute(key,val){this.attrs[key]=String(val);}
  addEventListener(event,fn){this.handlers[event]=fn;}
  get childElementCount(){return this.children.length;}
  replaceChildren(fragment){this.children=fragment.children;}
  querySelectorAll(){return [];}
  descendants(key){return this.children.flatMap(c=>[...(c.className.split(' ').includes(key)?[c]:[]),...c.descendants(key)]);}
}
const node=(...a)=>new Element(...a);
const context={document:{createDocumentFragment:node,createElementNS:(_,tag)=>node(tag)}};
vm.runInNewContext(src.replace('export function enhance','function enhance'),context);
const render=(view,plain='原文')=>{
  const message=node(),sent=[];
  context.enhance({message,view,plain,node,inline:(e,s)=>e.append(node('text','',s)),choose:q=>sent.push(q)});
  return {message,sent};
};
const prompt=render({choices:[{label:'银行',code:'399986.SZ',question:'2024年中证银行、沪深300的PE'},
 {label:'损坏的操作',code:'https://bad.invalid/',question:'test'}]});
const buttons=prompt.message.descendants('av-choice');
assert.equal(buttons.length,1);buttons[0].handlers.click();
assert.deepEqual(prompt.sent,['2024年中证银行、沪深300的PE']);
const points=[['2024-01-02',9],['2024-01-03',null],['2024-01-04',11,1],['2024-01-05',15]];
const series={points,unit:'倍',name:'沪深300',ref:1,metric:'PE',mean:12,observed:3,expected:4,percentile:100};
const show=charts=>render({charts,layout:'metrics',heading:'2024年'}).message;
const mixed=show([series,{name:'无此标的',metric:'PE',problem:'未匹配'}]);
assert.equal(mixed.descendants('av-empty').length,1);
const plot=mixed.descendants('av-plot')[0];
const move=key=>{plot.handlers.keydown({key,preventDefault(){}});return plot.attrs['aria-valuetext'];};
assert.match(move('Home'),/2024-01-02 9.00倍/);
assert.equal(mixed.descendants('av-stat')[1].children[1].textContent,'33.33%');
assert.match(move('ArrowRight'),/未采集到数据/);
assert.equal(mixed.descendants('av-stat')[1].children[1].textContent,'—');
assert.match(move('ArrowRight'),/估算/);
assert.match(move('End'),/15.00倍/);
assert.equal(mixed.descendants('av-stat')[1].children[1].textContent,'100.00%');
assert.equal(show([series,series,series]).descendants('av-compare-row').length,3);
for(const c of [{unit:'%'},{basis:'其他'},{points:[['2024-01-04',9]]},{points:[['2024-01-05',9,1]]}]){
  assert.equal(show([series,series,{...series,...c}]).descendants('av-compare-row').length,0);
}
assert.equal(show([{...series,points:[['2024-01-04',8]]}]).descendants('av-plot').length,0);
assert.equal(show([{...series,points:[['2024-01-04','9']]}]).descendants('av-card').length,0);
// Five years of daily observations must not be rejected by the 420-point
// preview limit. The full graph uses every day and recomputes the cursor rank.
const daily=Array.from({length:1212},(_,i)=>[
  new Date(Date.UTC(2021,11,27+i)).toISOString().slice(0,10),i+1
]);
const longSeries={...series,name:'创业板指',points:[daily[0],daily.at(-1)],sampled:true,
  ranks:[.08,100],mean:606.5,observed:1212,expected:1212,other_days:daily.slice(1,-1)};
const longCard=show([longSeries]),dailyPlot=longCard.descendants('av-plot')[0];
assert.equal(dailyPlot.attrs['aria-valuemax'],'1211');
assert.equal(longCard.descendants('av-long').length,1);
assert.equal(longCard.descendants('av-scale').length,1);
assert.ok(!longCard.descendants('av-about')[0].children[0].textContent.includes('抽样'));
for(const key of ['Home','ArrowRight'])dailyPlot.handlers.keydown({key,preventDefault(){}});
assert.equal(dailyPlot.attrs['aria-valuetext'],daily[1][0]+' 2.00倍');
assert.equal(longCard.descendants('av-stat')[1].children[1].textContent,'0.17%');
assert.equal(longSeries.points.length,2);
for(const bad of [undefined,daily.slice(1,-2),[daily[0]],Array(1600).fill(daily[1]),[null]]){
  const fallback=show([{...longSeries,other_days:bad}]);
  assert.equal(fallback.descendants('av-plot')[0].attrs['aria-valuemax'],'1');
  assert.ok(fallback.descendants('av-about')[0].children[0].textContent.includes('抽样'));
}
assert.equal(render(undefined,'**成交**看活跃度。\n\n**估值**看相对价格。').message.descendants('av-point').length,2);
assert.equal(render(undefined,'|对象|说明|\n|---|---|\n|银行|读数 [1]|').message.descendants('av-data-row').length,1);
const flow=render({layout:'flow',charts:[{name:'分档',metric:'净额',unit:'亿元',ref:1,amounts:[['主力',1],['中单',-1]]}]},
  '**主力净流入 1 亿元**\n较上一交易日增加 0.5 亿元。\n中单净流出 1 亿元。').message;
assert.equal(flow.descendants('av-bar-row').length,2);
assert.equal(flow.descendants('av-detail').length,1);
assert.equal(flow.descendants('av-plus')[0].style.left,'50%');
assert.equal(flow.descendants('av-minus')[0].style.right,'50%');
const distributions=show([{name:'红利ETF',metric:'单次分红率',ref:1,unit:'%',day:'2026-12-25',
  amounts:[['2026-03-27',4.5],['2025-03-27',2.25],['2024-03-27',.001]]}]);
const bars=distributions.descendants('av-rate');
assert.equal(bars.length,3);
assert.equal(bars[0].style.left,'0%');
assert.equal(bars[0].style.width,'100%');
assert.equal(bars[1].style.width,'50%');
assert.equal(distributions.descendants('av-bar-row')[0].children[2].textContent,'4.50%');
assert.equal(distributions.descendants('av-bar-row')[2].children[2].textContent,'<0.01%');
