'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag) {
    this.tag=tag; this.isConnected=true; this.children=[]; this.attrs={}; this.events={}; this.textContent='';
    this.className=''; this.clientWidth=360;
  }
  append(...children) {this.children.push(...children);}
  replaceChildren(...children) {this.children=[...children];}
  setAttribute(name,value) {this.attrs[name]=String(value);}
  getBoundingClientRect() {return {width:this.clientWidth,left:0};}
  addEventListener(name,callback) {(this.events[name]??=[]).push(callback);}
  fire(name,props={}) {
    const event={target:this,preventDefault(){this.defaultPrevented=true;},...props};
    (this.events[name]||[]).forEach(fn=>fn(event));return event;
  }
}
const doc={createElement:name=>new Element(name), createElementNS:(_,name)=>new Element(name)};
let resize;
class Observer {
  constructor(callback){this.callback=callback;resize=this;}
  observe(host){this.host=host;}
  measure(width,height=260){this.callback([{target:this.host,contentRect:{width,height}}]);}
  disconnect(){this.disconnected=true;}
}
let chartNow=Date.parse('2026-11-20T16:00:00+08:00');
class ChartDate extends Date { static now(){return chartNow;} }
const frames=[];
const scope=vm.createContext({requestAnimationFrame:fn=>frames.push(fn),document:doc,window:{},ResizeObserver:Observer,Date:ChartDate,
  fetch:()=>{throw Error('A chart must not contact another data source');}});
vm.runInContext(fs.readFileSync('web/asset/chart.js','utf8'),scope);
const {mount}=scope.window.AssetChart;
const tree=node=>[node,...node.children.flatMap(tree)];
const classes=node=>(node.className||node.attrs.class||'').split(' ');
const nodes=(host,name)=>tree(host).filter(el=>classes(el).includes(name));
const one=(host,name)=>{const matching=nodes(host,name);assert.equal(matching.length,1,name);return matching[0];};
const words=host=>tree(host).map(n=>n.textContent).join(' ');
const key={key:'stock/600001.SH',name:'研究样本'};
const at=t=>'2026-11-19T'+t+':00+08:00';
const iData={day:'2026-11-19',basis_label:'实际报价采样',measure:'price',previous_close:100,open:101,high:106,low:99,
  max_gap_minutes:3,points:[[at('09:30'),101],[at('09:31'),102],[at('09:40'),103],[at('11:30'),100],[at('13:00'),104],
    [at('13:01'),105],[at('13:02'),106],[at('12:00'),777],['2026-11-18T14:00:00+08:00',999]],
  relative:[[at('09:30'),-1],[at('09:31'),0],[at('13:00'),2.4]]};
const dData={basis:'reference_linked',basis_label:'按参考昨收收益链折算',
  rows:[{day:'2026-11-09',close:90,raw_close:87,ma20:80,momentum20:0,volatility20:14,beta60:0.8,drawdown60:4},
    {day:'2026-11-10',close:100,raw_close:98,ma20:85,momentum20:1,volatility20:15,beta60:0.9,drawdown60:3},
    {day:'2026-11-11',close:null,gap:true},
    {day:'2026-11-12',close:95,raw_close:94,ma20:87,momentum20:2,volatility20:16,beta60:1.3,drawdown60:5,gap:true},
    {day:'2026-11-13',close:80,raw_close:80,ma20:85,momentum20:-3,volatility20:10,beta60:1.1,drawdown60:16}],
  drawdown:{peak_day:'2026-11-12',trough_day:'2026-11-13',pct:15.79}};
const host=new Element('div');
const packet={daily:dData,intraday:iData};
mount(host,undefined,key);
assert.match(words(host),/等待交易时段/);
assert.equal(one(host,'ac-main-plot').attrs['aria-disabled'],'true');
const main=one(host,'ac-main-plot');
const choices=nodes(host,'ac-choice'), slider=main;
mount(host,packet,key);
assert.equal(one(host,'ac-main-plot'),slider);
assert.equal(main.attrs['aria-valuemax'],'7');
assert.match(words(host),/开 101（\+1%）/);assert.match(words(host),/高 106/);assert.match(words(host),/低 99/);
assert.equal(nodes(main,'ac-area').length,1);
assert.equal(nodes(main,'ac-range-mark').length,1);
assert.equal(nodes(main,'ac-open-mark').length,1);
let lines=nodes(main,'ac-line').filter(n=>classes(n).includes('ac-price'));
assert.equal(lines.length,1);assert.equal((lines[0].attrs.d.match(/M/g)||[]).length,1);
assert.equal(nodes(main,'ac-dot').length,0);
assert.match(main.attrs['aria-valuetext'],/13:02:00，106 元，涨跌幅 \+6\.00%/);
assert.equal(one(host,'ac-change').attrs['data-direction'],'up');
main.fire('keydown',{key:'ArrowLeft'});
assert.match(main.attrs['aria-valuetext'],/13:01:00.*相对沪深300 未采集到数据/);
assert.ok(classes(one(host,'ac-study-value')).includes('ac-missing'));
main.fire('keydown',{key:'ArrowLeft'});
assert.match(main.attrs['aria-valuetext'],/13:00:00.*相对沪深300 2.4 个百分点/);
assert.ok(!classes(one(host,'ac-study-value')).includes('ac-missing'));
assert.equal(main.fire('keydown',{key:'Home'}).defaultPrevented,true);
assert.match(main.attrs['aria-valuetext'],/09:30:00，101 元.*相对沪深300 -1 个百分点/);
main.fire('keydown',{key:'ArrowRight'});
assert.match(main.attrs['aria-valuetext'],/09:31:00.*0 个百分点/);
mount(host,{...packet,intraday:{...iData,points:[...iData.points,[at('13:03'),107]]}},key);
assert.equal(one(host,'ac-main-plot'),slider);
assert.equal(nodes(host,'ac-choice')[0],choices[0]);
assert.match(main.attrs['aria-valuetext'],/09:31:00/);
main.fire('pointerdown',{pointerType:'touch',clientX:355});
assert.match(main.attrs['aria-valuetext'],/13:03:00/);
assert.equal(nodes(host,'ac-arrow')[1].disabled,true);
choices[1].fire('click');
assert.equal(choices[1].attrs['aria-pressed'],'true');
assert.equal(main.attrs['aria-valuemax'],'4');
assert.equal(nodes(main,'ac-area').length,0);
assert.equal(nodes(main,'ac-drawdown').length,1);assert.equal(nodes(main,'ac-peak').length,2);
assert.match(words(host),/最大回撤 15.79% · 11-12 至 11-13/);
lines=nodes(main,'ac-line').filter(n=>classes(n).includes('ac-average'));
assert.equal(lines.length,1);assert.equal((lines[0].attrs.d.match(/M/g)||[]).length,2);
assert.match(main.attrs['aria-valuetext'],/2026-11-13.*涨跌幅 -15\.79%.*MA20 85/);
assert.equal(one(host,'ac-change').attrs['data-direction'],'down');
main.fire('keydown',{key:'ArrowLeft'});
assert.equal(one(host,'ac-change').textContent,'—');
main.fire('keydown',{key:'Home'});assert.match(main.attrs['aria-valuetext'],/原始收盘 87/);
const select=one(host,'ac-select');select.value='beta60';select.fire('change');
assert.match(main.attrs['aria-valuetext'],/60日沪深300贝塔 0.8倍/);
const sub=one(host,'ac-study-plot');
assert.ok(nodes(sub,'ac-line').some(n=>classes(n).includes('ac-factor')));
assert.ok(!nodes(main,'ac-line').some(n=>classes(n).includes('ac-factor')));
mount(host,packet,key);assert.equal(one(host,'ac-select'),select);assert.equal(select.value,'beta60');
assert.equal(choices[1].attrs['aria-pressed'],'true');assert.match(main.attrs['aria-valuetext'],/2026-11-09/);
const oldSvg=one(main,'ac-svg');
resize.measure(0);assert.equal(frames.length,0);
main.clientWidth=510; resize.measure(main.clientWidth);
main.clientWidth=680; resize.measure(main.clientWidth);
assert.equal(one(main,'ac-svg'),oldSvg);
assert.equal(frames.length,1);
frames.shift()();
resize.measure(main.clientWidth,390);assert.equal(frames.length,0);
assert.match(one(main,'ac-svg').attrs.viewBox,/0 0 680 /);assert.equal(one(host,'ac-select').value,'beta60');
choices[0].fire('click');assert.match(main.attrs['aria-valuetext'],/13:02:00/);

const heatHost=new Element('div');
const ranks={intraday:{day:'2026-11-19',measure:'change_pct',max_gap_minutes:35,previous_close:NaN,
  points:[['2026-11-19T08:45:57+08:00',-1.3],[at('09:30'),-2],[at('10:00'),0],[at('11:00'),1],[at('11:30'),-0.2],[at('12:00'),0.7],[at('13:00'),1.2],[at('16:00'),-0.5]],
  high:100,low:99,open:101}};
mount(heatHost,ranks,{key:'sector/885001.TI'});
const hotPlot=one(heatHost,'ac-main-plot');
assert.match(words(heatHost),/热榜涨跌幅/);assert.match(words(heatHost),/零线/);
assert.equal(nodes(hotPlot,'ac-range-mark').length,0);
assert.equal(nodes(hotPlot,'ac-baseline').length,1);
assert.equal(nodes(hotPlot,'ac-dot').length,0);
assert.equal(nodes(hotPlot,'ac-gap-line').length,0); // Ranked observations retain their own cadence.
assert.equal(hotPlot.attrs['aria-valuemax'],'5');
assert.match(words(hotPlot),/09:30.*11:30 \/ 13:00.*15:00/);
assert.doesNotMatch(words(hotPlot),/08:45|12:00|16:00|午休/);
assert.equal(nodes(hotPlot,'ac-recess').length,0);
assert.equal((nodes(hotPlot,'ac-line')[0].attrs.d.match(/M/g)||[]).length,1);
hotPlot.fire('pointermove',{pointerType:'mouse',clientX:8+60/240*300});
assert.equal(hotPlot.attrs['aria-valuetext'],'10:30，未采集到数据');
hotPlot.fire('keydown',{key:'Home'});assert.match(hotPlot.attrs['aria-valuetext'],/09:30:00.*-2%/);
hotPlot.fire('keydown',{key:'ArrowRight'});assert.match(hotPlot.attrs['aria-valuetext'],/10:00:00，0%/);

const members={trade_date:'2026-11-19',points:[[at('09:30'),-2],[at('09:31'),-1],[at('09:41'),-1.5],
  [at('11:29'),0],[at('11:30'),-0.1],[at('12:15'),10],[at('13:00'),0],[at('13:01'),0.25]]};
const sector={key:'sector/885001.TI',members};
const previousDay={trade_date:'2026-11-18',points:[['2026-11-18T14:59:58+08:00',1.5]]};
mount(heatHost,ranks,{...sector,members:previousDay});
assert.equal(nodes(heatHost,'ac-choice')[1].attrs['aria-pressed'],'true');
mount(heatHost,ranks,sector);
const modes=nodes(heatHost,'ac-choice');
assert.deepEqual(modes.map(el=>el.textContent),['成分股分时','热榜分时','日线']);
assert.equal(modes[0].attrs['aria-pressed'],'true');
assert.equal(hotPlot.attrs['aria-valuemax'],'7');
assert.match(hotPlot.attrs['aria-valuetext'],/13:01:00，0.25%/);
assert.match(words(hotPlot),/09:30.*11:30 \/ 13:00.*15:00/);
assert.equal((nodes(hotPlot,'ac-line')[0].attrs.d.match(/M/g)||[]).length,1);
assert.equal(nodes(hotPlot,'ac-dot').length,0);
assert.equal(nodes(hotPlot,'ac-gap-line').length,0);
assert.match(words(one(heatHost,'ac-legend')),/成分股等权涨跌幅.*零线/);
modes[1].fire('click');
assert.match(hotPlot.attrs['aria-valuetext'],/10:00:00，0%/);
mount(heatHost,ranks,sector);
assert.equal(modes[1].attrs['aria-pressed'],'true');
assert.equal(hotPlot.attrs['aria-valuemax'],'5');

const singleton={daily:{rows:[{day:'2026-11-19',close:7.5,raw_close:7.5}]}};
const lastObserver=resize;
hotPlot.clientWidth=900;
resize.measure(hotPlot.clientWidth);assert.equal(frames.length,1);
const lateSvg=one(hotPlot,'ac-svg');
mount(heatHost,singleton,{key:'index/000300.SH'});
assert.equal(lastObserver.disconnected,true);
frames.shift()();assert.equal(one(hotPlot,'ac-svg'),lateSvg);
const singlePlot=one(heatHost,'ac-main-plot');
assert.match(words(heatHost),/仅有一个有效采样点/);
assert.equal(nodes(singlePlot,'ac-dot').length,1);assert.equal(nodes(singlePlot,'ac-line').length,0);
assert.match(singlePlot.attrs['aria-valuetext'],/7.5 点/);
assert.match(words(one(heatHost,'ac-study-plot')),/样本不足/);
assert.equal(nodes(singlePlot,'ac-drawdown').length,0);
const swHost=new Element('div');
mount(swHost,{daily:dData},{key:'sector/801750.SI',members});
assert.deepEqual(nodes(swHost,'ac-choice').map(el=>el.textContent),['成分股分时','权重估算分时','日线']);
assert.equal(nodes(swHost,'ac-choice')[0].attrs['aria-pressed'],'true');
assert.equal(one(swHost,'ac-main-plot').attrs['aria-valuemax'],'7');
const tradedHost=new Element('div');
mount(tradedHost,{daily:dData,intraday:{...iData,points:[iData.points[0]]}},{key:'sector/000010.SH'});
assert.equal(nodes(tradedHost,'ac-choice')[0].attrs['aria-pressed'],'true');
const sparseHost=new Element('div');
const sparseMember={...previousDay,sample_trade_date:'2026-11-19',sample_points:[[at('13:00'),-1.2,2,5],[at('13:01'),-0.8,3,5]]};
mount(sparseHost,{daily:dData},{key:'sector/801230.SI',members:sparseMember});
assert.equal(nodes(sparseHost,'ac-choice')[0].textContent,'部分成分分时');
assert.match(one(sparseHost,'ac-main-plot').attrs['aria-valuetext'],/样本 3\/5 只/);
assert.match(words(sparseHost),/部分成分平均涨跌幅/);
mount(sparseHost,{daily:dData},{key:'sector/801230.SI',members:{...sparseMember,...members}});
assert.equal(nodes(sparseHost,'ac-choice')[0].textContent,'成分股分时');
assert.ok(!words(sparseHost).includes('部分成分平均涨跌幅'));
const weightedHost=new Element('div');
mount(weightedHost,{intraday:{day:'2026-11-19',measure:'weighted_change_pct',points:[[at('13:00'),-1.1],[at('13:01'),0.2]]}},
  {key:'sector/801230.SI'});
assert.match(words(weightedHost),/权重股估算涨跌幅/);
assert.match(one(weightedHost,'ac-main-plot').attrs['aria-valuetext'],/0.2%/);
assert.equal(nodes(main,'ac-gap-line').length,0);
const boundaryHost=new Element('div'), mark=t=>'2026-11-19T'+t+'+08:00';
const edgePoints=[['09:30:59',100],['09:32:01',102],['11:30:03',105],['11:31:00',900],['12:15:00',900],
  ['13:00:02',106],['13:01:59',107],['15:00:03',108],['15:01:00',900]].map(([t,p])=>[mark(t),p]);
edgePoints.push(['2026-11-18T10:35:00+08:00',900]);
mount(boundaryHost,{intraday:{day:'2026-11-19',measure:'price',points:edgePoints}}, {key:'index/000001.SH'});
const boundaryPlot=one(boundaryHost,'ac-main-plot');
assert.equal(boundaryPlot.attrs['aria-valuemax'],'6');
assert.equal(nodes(boundaryPlot,'ac-gap-line').length,0);
assert.equal((one(boundaryPlot,'ac-line').attrs.d.match(/M/g)||[]).length,1); // Adjacent quotes meet at one x position.
assert.match(words(boundaryHost),/实线跨越数据缺口/);
assert.match(boundaryPlot.attrs['aria-valuetext'],/15:00:03，108 点/);
const hoverAt=(offset)=>boundaryPlot.fire('pointermove',{pointerType:'mouse',clientX:8+offset/240*(360-52-8)});
hoverAt(1.5);
assert.equal(one(boundaryHost,'ac-missing').textContent,'未采集到数据');
assert.equal(boundaryPlot.attrs['aria-valuetext'],'09:31，未采集到数据');
assert.equal(one(boundaryPlot,'ac-focus').attrs.visibility,'hidden');
boundaryPlot.fire('pointerleave');
assert.equal(nodes(boundaryHost,'ac-missing').length,0);
assert.match(boundaryPlot.attrs['aria-valuetext'],/15:00:03，108 点/);
hoverAt(2.5);
assert.match(boundaryPlot.attrs['aria-valuetext'],/09:32:01，102 点/);
assert.equal(one(boundaryPlot,'ac-focus').attrs.visibility,'visible');
hoverAt(119.9);
assert.match(boundaryPlot.attrs['aria-valuetext'],/11:30:03，105 点/);
hoverAt(120.1);
assert.match(boundaryPlot.attrs['aria-valuetext'],/13:00:02，106 点/);
assert.equal(nodes(boundaryPlot,'ac-recess').length,0);
chartNow=Date.parse('2026-11-19T13:02:22+08:00');
hoverAt(123.5);
assert.equal(nodes(boundaryHost,'ac-missing').length,0); // Future minute.
hoverAt(122.5);
assert.equal(nodes(boundaryHost,'ac-missing').length,0); // Incomplete current minute.
chartNow=Date.parse('2026-11-20T16:00:00+08:00');
hoverAt(239.9);
assert.match(boundaryPlot.attrs['aria-valuetext'],/15:00:03，108 点/);
hoverAt(238.5);
assert.equal(boundaryPlot.attrs['aria-valuetext'],'14:58，未采集到数据');
boundaryPlot.fire('keydown',{key:'Home'});
assert.match(boundaryPlot.attrs['aria-valuetext'],/09:30:59/);
for(const actual of ['09:32:01','11:30:03','13:00:02','13:01:59','15:00:03']){
  boundaryPlot.fire('keydown',{key:'ArrowRight'});
  assert.ok(boundaryPlot.attrs['aria-valuetext'].includes(actual));
}
const hkHost=new Element('div');
const hk=[['09:30:00',98],['11:59:05',99],['12:00:02',100],['12:30:01',700],
  ['13:00:02',101],['13:01:00',102],['16:00:00',103]].map(([t,p])=>[mark(t),p]);
mount(hkHost,{intraday:{day:'2026-11-19',measure:'price',points:hk}}, {key:'stock/00700.HK'});
const hkPlot=one(hkHost,'ac-main-plot');
assert.equal(hkPlot.attrs['aria-valuemax'],'6');
assert.match(words(hkPlot),/12:00 \/ 13:00.*16:00/);
for (const [offset,stamp] of [[149.9,'12:00:02'],[150.1,'13:00:02'],[329.9,'16:00:00']]){
  hkPlot.fire('pointermove',{pointerType:'mouse',clientX:8+offset/330*300});
  assert.ok(hkPlot.attrs['aria-valuetext'].startsWith(stamp));
}
// Preserve real HK closing-auction prints on regular and half days.
// No empty auction waiting interval and no synthetic 16:10 bar.
for(const [windows,pre,print,extra,expected] of [
  [[['09:30','12:00'],['13:00','16:10']],'16:00:00','16:08:10','16:12:00','16:08'],
  [[['09:30','12:10']],'12:00:00','12:09:24','14:30:00','12:09']]){
  const host=new Element('div'), points=[[mark('09:30:00'),344],[mark(pre),349.8],[mark(print),349.4],[mark(extra),490]];
  mount(host,{intraday:{day:'2026-11-19',measure:'price',windows,points}}, {key:'stock/00700.HK'});
  const plot=one(host,'ac-main-plot');
  assert.equal(plot.attrs['aria-valuemax'],'3');
  assert.ok(words(plot).includes(expected));
  if(windows.length===1)assert.doesNotMatch(words(plot),/13:00|16:00/);
  plot.fire('pointermove',{pointerType:'mouse',clientX:307.98});
  assert.ok(plot.attrs['aria-valuetext'].startsWith(print),plot.attrs['aria-valuetext']);
  assert.match(one(host,'ac-current').textContent,/349.4/);
}
const dailyHost=new Element('div');
const dailyRows=[{day:'2026-11-12',close:null},{day:'2026-11-13',close:100},{day:'2026-11-16',close:101},
  {day:'2026-11-17',close:null},{day:'2026-11-18',close:103,gap:true},{day:'2026-11-19',close:null}];
mount(dailyHost,{daily:{basis:'index_close',rows:dailyRows}},{key:'sector/000010.SH'});
const dailyPlot=one(dailyHost,'ac-main-plot');
assert.equal(dailyPlot.attrs['aria-valuemax'],'3');
assert.equal((one(dailyPlot,'ac-line').attrs.d.match(/M/g)||[]).length,1);
assert.equal(nodes(dailyPlot,'ac-gap-line').length,0);
dailyPlot.fire('pointermove',{pointerType:'mouse',clientX:8+300*3/5});
assert.equal(dailyPlot.attrs['aria-valuetext'],'2026-11-17，未采集到数据');
assert.equal(one(dailyPlot,'ac-focus').attrs.visibility,'hidden');
assert.equal(nodes(one(dailyHost,'ac-study-plot'),'ac-gap-line').length,0);
dailyPlot.fire('keydown',{key:'ArrowLeft'});assert.match(dailyPlot.attrs['aria-valuetext'],/2026-11-16/);
mount(dailyHost,{daily:{basis:'reference_linked',rows:dailyRows}},{key:'stock/600001.SH'});
assert.equal(nodes(dailyHost,'ac-gap-line').length,0);
assert.equal(nodes(heatHost,'ac-gap-line').length,0); // Reused here for the real-price singleton.
console.log('Asset chart DOM checks passed');

{
  const early=new Element('div');
  const sample={intraday:{...iData,relative:[[at('09:31'),1]]}};
  mount(early,sample,key);
  const plot=one(early,'ac-main-plot');
  plot.fire('keydown',{key:'Home'});
  assert.match(plot.attrs['aria-valuetext'],/09:30:00.*相对沪深300 未采集到数据/);
  plot.fire('keydown',{key:'ArrowRight'});
  assert.match(plot.attrs['aria-valuetext'],/09:31:00.*相对沪深300 1 个百分点/);
  mount(early,sample,{key:'index/000300.SH'});
  assert.doesNotMatch(one(early,'ac-main-plot').attrs['aria-valuetext'],/沪深300/);
}
