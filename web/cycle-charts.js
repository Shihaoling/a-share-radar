/* Long-horizon reader. Only locally published observations enter the plot.
   The main page and a nested fund dialog keep their own position and state. */
(() => {
  'use strict';
  const FLOOR='2015-01-01', DAY=86400000, N=Number.isFinite;
  const stamp=d=>Date.parse(d+'T00:00:00Z');
  const iso=ms=>new Date(ms).toISOString().slice(0,10);
  const valid=d=>typeof d==='string'&&d>=FLOOR&&/^\d{4}-\d\d-\d\d$/.test(d)&&N(stamp(d))&&iso(stamp(d))===d;
  const today=()=>iso(Date.now()+8*3600000);
  const periods=[[3,'3个月'],[6,'半年'],[12,'1年'],[36,'3年'],[60,'5年'],[120,'10年'],[0,'2015 至今']];
  const samples=[['day','原始频率'],['week','按周'],['month','按月'],['quarter','按季'],['year','按年']];
  const cache=new Map();
  const hkIndex=code=>['HKTECH','HSI','HKAH'].includes(code);
  const money=(key,kind,code,currency)=>{
    if(kind==='market'||key==='net_asset')return '元';
    if(code.endsWith('.HK'))return {CNY:'人民币元',USD:'美元'}[currency]||'港元';
    if(hkIndex(code))return '港元';
    return '元';
  };
  const priceUnit=({kind,code,currency})=>kind==='stock'?money('close',kind,code,currency):kind==='fund'?'元':'点';
  function dictionary(spec) {
    const {kind,code}=spec, unit=priceUnit(spec);
    const board=kind==='market', fund=kind==='fund', raw=fund||kind==='stock';
    const otc=code.endsWith('.OF');
    return {
      close:[fund?'场内收盘价':raw?'收盘价':'收盘点位',unit,raw?'采用未复权收盘价。分红、除权或份额折算可能引起跳变，区间价差不代表持有收益。':'采用已收盘的指数点位。'],
      unit_nav:['单位净值',spec.navUnit||(otc?'披露币种/份':'元/份'),'按净值所属日期展示，境外市场基金的净值通常延后披露。'],
      premium_pct:['场内收盘折溢价率','%','按同日收盘价 ÷ 单位净值 − 1 计算。正值为溢价，负值为折价。跨境基金两地收市时间可能不同。'],
      accum_nav:['累计净值',spec.navUnit||(otc?'披露币种/份':'元/份'),'采用基金披露的累计净值。'],
      net_asset:['资产净值',spec.assetUnit||(otc?'披露币种':'元'),'按披露的净值所属日展示，通常为季末。'],
      change_pct:['单日涨跌幅','%','相对该交易日参考前收的变动。'],
      amount:[hkIndex(code)?'成分成交额':'成交额',money('amount',kind,code,spec.currency)],
      volume:['成交量',fund?'份':'股'],
      open:['开盘',unit],high:['当日最高',unit],low:['当日最低',unit],
      pe_ttm:[board?'全 A 市盈率 TTM':'市盈率 TTM','倍',board?'采用有正盈利的 A 股样本按市值汇总。':'按近四个季度盈利计算。'],
      pe:['市盈率（发布口径）','倍','沿用发布方的估值口径。'],
      pb:[board?'全 A 市净率':'市净率','倍'],ps_ttm:['市销率 TTM','倍'],
      dv_ttm:['股息率 TTM','%'],turnover_rate:['换手率','%'],
      market_cap:[board?'A 股总市值':'总市值',board?'元':'亿元',board?'沪深两所汇总。北交所开市后另加当日北交所股票样本市值。':'按历史发布口径展示。'],
      float_mv:['流通市值','亿元'],
      trading_volume:['沪深成交量 · 交易所汇总','股','仅计两所均披露 A 股成交股数的日期。查看其他日期可选择逐股合计。'],
      trading_amount:['沪深成交额 · 交易所汇总','元','沪深两所 A 股板块成交额汇总，包含大宗交易。'],
      individual_amount:['沪深成交额 · 逐股合计','元','逐股日线合计，不含大宗交易。自 2026 年 7 月 6 日起计入单列的盘后固定价格交易。'],
      individual_volume:['沪深成交量 · 逐股合计','股','逐股日线合计，不含大宗交易。自 2026 年 7 月 6 日起计入单列的盘后固定价格交易。'],
      financing_balance:['融资余额','元','按交易日合计各交易所融资余额，自 2023 年 2 月 13 日起包含北交所。'],
      financing_pct:['融资余额占总市值','%','同日融资余额 ÷ A 股总市值 × 100%。'],
      financing_float_pct:['融资余额占流通市值','%','同日融资余额 ÷ A 股样本流通市值 × 100%。'],
      float_market_cap:['A 股样本流通市值','元'],
      dividend_yield:['全 A 股息率 TTM','%'],
      below_book_pct:['破净股占比','%'],advancing_pct:['沪深上涨家数占比','%'],
      ma20_bias_pct:['20 日均线偏离','%','以日涨跌幅串联收盘水平，计算当前水平相对 20 日均值的偏离。'],
      momentum5_pct:['5 日动量','%','连续 5 个交易日涨跌幅复合后的总变动。'],
      momentum10_pct:['10 日动量','%','连续 10 个交易日涨跌幅复合后的总变动。'],
      momentum20_pct:['20 日动量','%','连续 20 个交易日涨跌幅复合后的总变动。'],
      volatility20_pct:['20 日年化波动率','%','连续 20 个交易日日收益的样本标准差 × √252。'],
      drawdown60_pct:['60 日最大回撤','%','连续 60 个交易日内，收盘水平从此前最高值回落的最大幅度。'],
      beta60:['60 日贝塔','倍', '与沪深 300 同期日收益的样本协方差 ÷ 沪深 300 日收益方差，使用连续 60 对观测。']
    };
  }
  function subtract(day,n) {
    if(!n)return FLOOR;
    const d=new Date(stamp(day));
    const y=d.getUTCFullYear(), m=d.getUTCMonth()-n;
    const end=new Date(Date.UTC(y,m+1,0)).getUTCDate();
    return [FLOOR,iso(Date.UTC(y,m,Math.min(d.getUTCDate(),end)))].sort()[1];
  }
  function packKey(d,freq){
    if(freq==='year')return d.slice(0,4);
    if(freq==='quarter')return d.slice(0,4)+'Q'+Math.ceil(Number(d.slice(5,7))/3);
    if(freq==='month')return d.slice(0,7);
    if(freq==='week')return Math.floor((stamp(d)/DAY+3)/7);
    return d;
  }
  // A period reports its last *observed* value. Do not add cash flows or
  // treat an unpublished month-end as a zero.
  function interval(rows,from,to,freq){
    const result=[];
    let prior=null;
    for(const row of rows) {
      if(row.date<from || row.date>to)continue;
      const k=packKey(row.date,freq);
      if(k!==prior)result.push(row);
      else if(N(row.value)||!N(result.at(-1).value))result[result.length-1]=row;
      prior=k;
    }
    return result;
  }
  function decode(packet,spec) {
    const end=today();
    if(!packet||packet.schema!==1||packet.kind!==spec.kind||packet.code!==spec.code||
       !Array.isArray(packet.fields)||packet.fields[0]!=='date'||packet.fields.length>48||
       !Array.isArray(packet.rows)||packet.rows.length>10000||
       new Set(packet.fields).size!==packet.fields.length)throw Error('history format');
    const output=new Map();
    for(const cells of packet.rows){
      if(!Array.isArray(cells)||cells.length!==packet.fields.length||!valid(cells[0])||
          cells[0]>end||output.has(cells[0]))throw Error('history dates');
      const row=Object.create(null);
      row.date=cells[0];
      for(let i=1;i<cells.length;i++)if(N(cells[i]))row[packet.fields[i]]=cells[i];
      output.set(row.date,row);
    }
    if(spec.kind==='fund' && /\.(SH|SZ)$/.test(spec.code) && Array.isArray(packet.nav_non_sessions)){
      for(const d of packet.nav_non_sessions.slice(0,10000)){
        const row=output.get(d);
        if(row?.unit_nav>0 && !N(row.close))row.navNonSession=true;
      }
    }
    if(Array.isArray(packet.missing))for(const d of packet.missing.slice(0,10000))
      if(valid(d)&&d<=end&&!output.has(d))output.set(d,{date:d});
    return Array.from(output.values()).sort((a,b)=>a.date.localeCompare(b.date));
  }
  // Short, verified closes may be published ahead of the deep archive.
  // Require the same series, a common day and matching prices at the join.
  // Never splice NAVs, provisional prices or adjusted stock levels.
  function attachCloses(rows,spec){
    if(!['index','stock','fund','sector'].includes(spec.kind))return rows;
    const local=spec.metrics?.find(m=>m.key==='close'&&m.unit===priceUnit(spec));
    if(!local?.points?.length)return rows;
    const end=today(),saved=new Map(rows.filter(r=>r.close>0).map(r=>[r.date,r.close]));
    const dates=new Map(rows.map(r=>[r.date,r]));
    const cells=local.points.filter(p=>valid(p.date)&&p.date<=end&&N(p.value)&&p.value>0);
    const intersect=cells.filter(p=>saved.has(p.date));
    if(saved.size&&(!intersect.length||intersect.some(p=>Math.abs(saved.get(p.date)/p.value-1)>.00005)))return rows;
    for(const p of cells){
      const row=dates.get(p.date)||{date:p.date};
      if(saved.has(p.date)){
        if(saved.get(p.date)===p.value&&!N(row.change_pct)&&N(p.pct))
          dates.set(p.date,{...row,change_pct:p.pct});
        continue;
      }
      dates.set(p.date,{...row,close:p.value,change_pct:N(p.pct)?p.pct:row.change_pct});
    }
    return Array.from(dates.values()).sort((a,b)=>a.date.localeCompare(b.date));
  }
  function returns(rows,spec){
    const map=new Map();
    const raw=spec.kind==='stock'||spec.kind==='fund';
    for(let i=1;i<rows.length;i++){
      const a=rows[i-1],b=rows[i];
      const ref=raw?b.previous_close:a.close;
      if(a.close>0&&b.close>0&&ref>0&&stamp(b.date)-stamp(a.date)<=15*DAY)
        map.set(b.date,b.close/ref-1);
    }
    return map;
  }
  const trendNames=['大幅下降','抖动下降','波动','波动上升','快速上升'];
  // Same rolling classification as pipeline/trend.py. A weekly/monthly
  // view samples the daily result; it never changes a trading-day window.
  function historicalTrends(rows,spec,n) {
    const data=new Map();
    if(![5,10,20].includes(n))return data;
    const adjusted=spec.kind==='stock'||spec.kind==='fund';
    const moves=rows.map((b,i)=>{
      const a=rows[i-1],reference=adjusted?b.previous_close:a?.close;
      return a?.close>0&&b.close>0&&reference>0&&stamp(b.date)-stamp(a.date)<=15*DAY?
        Math.log(b.close)-Math.log(reference):null;
    });
    for(let i=n+35;i<moves.length;i++){
      const window=moves.slice(i-n+1,i+1);
      if(!window.every(N))continue;
      const prior=moves.slice(Math.max(0,i-n-39),i-n+1).filter(N).map(Math.abs).sort((a,b)=>a-b);
      if(prior.length<35)continue;
      const scale=(prior[(prior.length-1)>>1]+prior[prior.length>>1])/(2*.6744897501960817);
      const travel=window.reduce((s,v)=>s+Math.abs(v),0);
      if(!scale&&travel)continue;
      const total=window.reduce((s,v)=>s+v,0),direction=Math.sign(total);
      const score=scale?total/(scale*Math.sqrt(n)):0;
      const share=window.filter(v=>v*direction>0).length/n;
      const efficiency=travel?Math.abs(total)/travel:0;
      const level=Math.abs(score)>=1.75&&efficiency>=.4&&share>=.6?2*direction:
        Math.abs(score)>=.75&&efficiency>=.2?direction:0;
      data.set(rows[i].date,{level,score,share,efficiency,start:rows[i-n].date});
    }
    return data;
  }
  function prepareTrend(field) {
    if(!field.states)return;
    const {rows,spec,n}=field.states;
    const states=historicalTrends(rows,spec,n);
    for(const p of field.points)p.trend=states.get(p.date);
    field.states=null;
    field.hasTrend=states.size>0;
  }
  function tone(level){return level>0?'cy-up':level<0?'cy-down':'cy-flat';}
  function phaseStrip(plot,points,x,y,begin,end){
    // One path per colour. No calendar-day values are inserted into the data.
    const paths=['','','','',''];
    for(let i=0;i<points.length;){
      const state=points[i].trend?.level;
      let j=i+1;
      while(j<points.length && points[j].trend?.level===state)j++;
      if(N(state)){
        const a=i===0?begin:(x(points[i-1].t)+x(points[i].t))/2;
        const b=j===points.length?end:(x(points[j-1].t)+x(points[j].t))/2;
        paths[2+state]+='M'+a.toFixed(2)+' '+y+'H'+b.toFixed(2);
      }
      i=j;
    }
    for(const [i,d] of paths.entries())if(d)plot.append(svg('path',{d,class:'cy-band '+tone(i-2),
      opacity:(i===0||i===4) ? .98 : i===2 ? .3 : .56,fill:'none','stroke-width':6}));
  }
  const rawStats=['ma20_bias_pct','momentum5_pct','momentum10_pct','momentum20_pct','volatility20_pct','drawdown60_pct'];
  // Keep holiday disclosures in the NAV view only. A missing close on
  // an actual exchange date must still interrupt the rolling window.
  function sessions(rows,spec){
    return spec.kind==='fund' ? rows.filter(r=>!r.navNonSession || N(r.close)) : rows;
  }
  function studies(rows,spec,bench) {
    rows=sessions(rows,spec);
    if(rows.length<2 || spec.kind==='market' || spec.code.endsWith('.OF'))return;
    if(spec.kind==='stock'&&spec.code.endsWith('.HK')){
      // Some HK archives have only unadjusted closes. Do not turn a split
      // into a reported daily move or mix ex-date references across years.
      const levels=rows.map(({date,close})=>({date,close}));
      const series={kind:'level',code:spec.code};
      const moves=returns(levels,series);
      studies(levels,series);
      for(let i=0;i<levels.length;i++){
        const r=levels[i],move=moves.get(r.date);
        if(N(move))rows[i].raw_change_pct=100*move;
        for(const key of rawStats)if(N(r[key]))rows[i]['raw_'+key]=r[key];
      }
      return;
    }
    const moves=returns(rows,spec);
    const paired=bench?returns(bench,{kind:'index'}):null;
    let seq=[],base=[];
    for(const row of rows) {
      const r=moves.get(row.date);
      if(!N(r)){seq=[];base=[];continue;}
      seq.push(r);if(seq.length>60)seq.shift();
      const n=seq.length;
      for(const k of [5,10])if(n>=k){
        let factor=1;
        for(let j=n-k;j<n;j++)factor*=1+seq[j];
        row['momentum'+k+'_pct']=100*(factor-1);
      }
      if(n>=19){
        let level=1,total=1;
        for(let j=n-19;j<n;j++){level*=1+seq[j];total+=level;}
        row.ma20_bias_pct=100*(level*20/total-1);
        if(n>=20){
          row.momentum20_pct=100*(level*(1+seq[n-20])-1);
          const last=seq.slice(-20),mean=last.reduce((s,x)=>s+x,0)/20;
          row.volatility20_pct=Math.sqrt(last.reduce((s,x)=>s+(x-mean)**2,0)/19*252)*100;
        }
      }
      if(n>=59){
        let level=1,peak=1,max=0;
        for(let j=n-59;j<n;j++){level*=1+seq[j];peak=Math.max(peak,level);max=Math.max(max,1-level/peak);}
        row.drawdown60_pct=max*100;
      }
      if(!paired)continue;
      const other=paired.get(row.date);
      if(!N(other)){base=[];continue;}
      base.push(other);if(base.length>60)base.shift();
      if(base.length===60){
        const mean=base.reduce((a,b)=>a+b,0)/60;
        const variance=base.reduce((s,x)=>s+(x-mean)**2,0);
        if(variance>1e-18)row.beta60=base.reduce((s,x,j)=>s+seq[j]*(x-mean),0)/variance;
      }
    }
  }
  function benchmarkMetrics(packet) {
    const b=packet?.benchmark;
    if(packet?.kind!=='fund'||!/\.(?:SH|SZ)$/.test(packet.code)||b?.kind!=='index')return [];
    if(!(/^\d{6}\.(?:SH|SZ)$/.test(b.code)&&b.reference===b.code||
         b.code==='HKTECH'&&b.reference==='HSTECH.HI'||b.code==='HSI'&&b.reference==='HSI.HI'))return [];
    const spec={kind:'index',code:b.code};
    const labels={pe_ttm:'市盈率 TTM',pe:'市盈率（发布口径）',pb:'市净率',disclosed_yield:'股息率（发布口径）'};
    try{
      const metrics=definitions(spec,decode(b,spec),b.metrics);
      const name=typeof b.name==='string'&&b.name!==b.reference?b.name+'（'+b.reference+'）':b.reference;
      return metrics.filter(m=>Object.hasOwn(labels,m.key)).map(m=>{
        const note=['当前跟踪指数 '+name+' 的历史数据。基金持仓和派息可能不同。'];
        if(valid(b.launch)&&m.points[0].date<b.launch)note.push(b.launch+' 正式发布，此前为回溯数据。');
        if(m.note&&m.local)note.push(m.note);
        if(['000300.SH','000905.SH'].includes(b.dual?.code)&&b.dual.dates?.[m.key]?.length)
          note.push('缺报日取自同一指数的沪市代码 '+b.dual.code+'。');
        return {key:'benchmark_'+m.key,label:'跟踪指数 · '+labels[m.key],unit:m.unit,
          basis:note.join(''),reference:b.reference,points:m.points.map(p=>N(p.value)?p:{...p,missing:true})};
      });
    }catch{return [];}
  }

  function definitions(spec,rows,reports=[]) {
    const dict=dictionary(spec),all=[];
    if(spec.kind==='stock'&&spec.code.endsWith('.HK')){
      const basis='按相邻交易日未复权收盘价计算，分红、拆股和配股会影响数值。';
      dict.raw_change_pct=['收盘价变动 · 未复权','%',basis];
      for(const key of rawStats){
        const [label,unit,note]=dict[key];
        dict['raw_'+key]=[label+' · 未复权',unit,basis+note];
      }
    }
    const trades=sessions(rows,spec);
    for(const [key,[label,unit,note='']] of Object.entries(dict)) {
      // Total net assets are disclosed periodically. Trading sessions between
      // reports are not missed daily requests. Keep real gaps for daily series.
      const source=key==='net_asset'?rows.filter(r=>N(r.net_asset)):
        ['unit_nav','accum_nav'].includes(key)?rows:trades;
      let first=source.findIndex(r=>N(r[key]));
      if(first<0)continue;
      let last=source.length-1;
      while(last>first&&!N(source[last][key]))last--;
      // Preserve missing observations inside a known time span without
      // manufacturing history before launch or after a security stopped.
      const points=source.slice(first,last+1).map(r=>({date:r.date,value:r[key],pct:key==='close'?r.change_pct:undefined}));
      const n=Number(/^momentum(5|10|20)_pct$/.exec(key)?.[1]);
      const states=n?{rows:trades,spec,n}:null;
      all.push({key,label,unit,note,points,states});
    }
    const existing=Array.isArray(reports)?reports.slice(0,24):[],upper=today();
    for(const m of spec.metrics||[]){
      const saved=existing.findIndex(item=>item?.key===m.key&&item?.unit===m.unit);
      if(saved<0)existing.push(m);
      else if(!existing[saved].reference&&m.points?.at(-1)?.date>existing[saved].points?.at(-1)?.date)existing[saved]=m;
    }
    for(const m of existing){
      if(typeof m?.key!=='string'||typeof m.label!=='string'||!Array.isArray(m.points))continue;
      const samples=new Map();
      for(const r of globalThis.GuanlanCycles?.plotPoints?.(m)||m.points)if(valid(r?.date)&&r.date<=upper&&(N(r.value)||r.missing===true))samples.set(r.date,r);
      if(![...samples.values()].some(r=>N(r.value)))continue;
      const points=Array.from(samples.values()).sort((a,b)=>a.date.localeCompare(b.date));
      const collision=all.find(d=>d.key===m.key);
      if(collision && collision.points[0].date<=points[0].date &&
         collision.points.at(-1).date>=points.at(-1).date && collision.unit===m.unit)continue;
      all.push({key:collision?'recent.'+m.key:m.key,label:m.label+(collision?' · 已披露':''),
        unit:m.unit||'',note:m.basis||'',points,local:true});
    }
    return all;
  }
  const codeRe=/^(?:CN|HSI|HKTECH|HKAH|SPX|IXIC|DJI|\d{5,6}R?\.(?:SH|SZ|BJ|HK|OF|SI|TI|NQ))$/;
  async function fetchSeries(kind,code,force=false,initial=null) {
    if(!codeRe.test(code)||!['stock','sector','index','fund','market'].includes(kind))throw Error('invalid code');
    const key=kind+'/'+code,old=cache.get(key);
    if(!force && old?.expires>Date.now())return old.task;
    const row={expires:Date.now()+180000};
    row.task=(async()=>{
      const ctl=new AbortController(),timer=setTimeout(()=>ctl.abort(),15000);
      try{
        const view=kind==='fund'?'?view=series':'';
        const r=initial?await initial:await fetch('/data/cycles/'+key+'.json'+view,
          {signal:ctl.signal,credentials:'omit',priority:'high',cache:force?'reload':'default'});
        if(!r?.ok)throw Error('history fetch');
        const p=await r.json();
        if(!p.rows?.length)row.expires=Date.now()+25000;
        return p;
      }finally{clearTimeout(timer);}
    })();
    cache.set(key,row);
    if(cache.size>10)cache.delete(cache.keys().next().value);
    try{return await row.task;}catch(e){if(cache.get(key)===row)cache.delete(key);throw e;}
  }
  const NS='http://www.w3.org/2000/svg';
  function el(tag,cls,text){
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!=null)node.textContent=text;
    return node;
  }
  function svg(tag,attr,text){
    const n=document.createElementNS(NS,tag);
    for(const [k,val] of Object.entries(attr))n.setAttribute(k,String(val));
    if(text!=null)n.textContent=text;
    return n;
  }
  function button(label,fn,cls=''){
    const b=el('button',cls,label);
    b.type='button';b.addEventListener('click',fn);return b;
  }
  function select(pairs,label,change){
    const s=el('select','cy-select');s.setAttribute('aria-label',label);
    for(const [key,text] of pairs){const o=el('option','',text);o.value=key;s.append(o);}
    s.addEventListener('change',()=>change(s.value));
    return s;
  }
  const nf=[0,1,2,3,4,5,6].map(maximumFractionDigits=>new Intl.NumberFormat('zh-CN',{maximumFractionDigits}));
  const fmt=(v,n=2)=>N(v)?nf[n].format(v):'—';
  const percentage=v=>(v>0?'+':'')+fmt(v)+'%';
  function scale(unit,max){
    if(unit==='亿元'&&max>=10000)return [1e4,'万亿元'];
    if(['元','港元','美元','人民币元','股','份'].includes(unit)){
      if(max>=1e12)return [1e12,'万亿'+unit];
      if(max>=1e8)return [1e8,'亿'+unit];
      if(max>=1e4)return [1e4,'万'+unit];
    }
    return [1,unit];
  }
  function nearest(rows,ms) {
    let lo=0,hi=rows.length-1;
    while(lo<hi){const m=(lo+hi)>>1;if(rows[m].t<ms)lo=m+1;else hi=m;}
    if(lo>0&&ms-rows[lo-1].t<=rows[lo].t-ms)lo--;
    return lo;
  }
  function stats(values) {
    let low=values[0],high=low;
    for(const r of values){if(r.value<low.value)low=r;if(r.value>high.value)high=r;}
    return {low,high};
  }
  function setRange(node,min,max) {
    node.min=min;node.max=max;
  }
  // Pair on the publication date. A monthly value must not bleed into
  // other sessions, and selecting a period must not carry a value forward.
  function compareSeries(sets,from,to,freq='day',commonOnly=false) {
    const series=sets.map(rows=>interval(rows,from,to,commonOnly?'day':freq));
    if(commonOnly){
      const other=new Set(series[1].filter(p=>N(p.value)).map(p=>p.date));
      series[0]=interval(series[0].filter(p=>N(p.value)&&other.has(p.date)),from,to,freq);
      const shared=new Set(series[0].map(p=>p.date));
      series[1]=series[1].filter(p=>shared.has(p.date));
    }
    const lookup=series.map(points=>new Map(points.map(p=>[p.date,p])));
    const dates=Array.from(new Set(series.flatMap(rows=>rows.map(p=>p.date)))).sort();
    let common=0,latest=-1;
    const axis=dates.map((date,i)=>{
      const pair=lookup.map(all=>all.get(date));
      if(pair.every(p=>N(p?.value))){common++;latest=i;}
      return {date,t:stamp(date),pair};
    });
    return {axis,series,common,latest};
  }
  function counterpart(defs,metric) {
    const keys=metric==='cash_yield_7d'?['cash_income_10000','cash_income_100','net_asset']:
      ['close','unit_nav'].includes(metric)?
      ['pe_ttm','pe','sample_pe_ttm','benchmark_pe_ttm','benchmark_pe','close','pb','amount','volume','accum_nav','cash_income_10000','cash_income_100','net_asset']:
      ['close','unit_nav','cash_yield_7d','pe_ttm','pe','trading_amount','financing_balance'];
    const pool=defs.filter(f=>f.key!==metric&&f.points.some(p=>N(p.value)));
    const preferred=keys.map(k=>pool.find(f=>f.key===k&&f.points.filter(p=>N(p.value)).length>1)).find(Boolean);
    return preferred||pool[0]||defs[0];
  }
  function instrumentKey(s){return s.local?'local/'+s.name:s.kind+'/'+s.code;}
  function graphNode() {
    const node=el('div','cycle-plot');
    node.tabIndex=0;
    node.setAttribute('role','slider');
    node.setAttribute('aria-orientation','horizontal');
    return node;
  }
  function keys(event,index,count,seek) {
    const move={ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1,PageUp:10,PageDown:-10,End:count,Home:-count};
    if(!Object.hasOwn(move,event.key))return;
    event.preventDefault();seek(index+move[event.key]);
  }
  function controls(view) {
    const filters=el('div','cy-filters');
    const periodsBar=el('div','cy-periods');
    periodsBar.setAttribute('role','group');periodsBar.setAttribute('aria-label','历史区间');
    const span=view.spec?.evidenceRange||view.reader?.spec?.evidenceRange;
    view.buttons=periods.map(([n,name])=>{
      const b=button(span&&!n?'全区间':name,()=>{view.period=n;view.setDates(true);});
      if(span&&n&&subtract(span[1],n)<=span[0])b.hidden=true;
      periodsBar.append(b);
      return b;
    });
    const dates=el('div','cy-dates');
    view.from=el('input');view.to=el('input');
    for(const [i,field] of [view.from,view.to].entries()){
      field.type='date';setRange(field,span?.[0]||FLOOR,span?.[1]||today());
      field.setAttribute('aria-label',i?'结束日期':'起始日期');
      field.addEventListener('change',()=>{view.period=null;view.paint();});
    }
    dates.append(view.from,el('span','','至'),view.to);filters.append(periodsBar,dates);
    return filters;
  }
  function dateError(view) {
    const start=view.from.value,end=view.to.value;
    if((view.spec?.evidenceRange||view.reader?.spec?.evidenceRange)&&(start<view.from.min||end>view.to.max))
      return '日期超出本次查询区间，请点全区间恢复。';
    view.buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(view.period===periods[i][0])));
    return !valid(start)||!valid(end)?'请选择 2015 年起的日期':end>today()?'结束日期不得晚于今天':start>end?'起始日期不能晚于结束日期':'';
  }
  function ranges(view,metric,values){
    const {low,high}=view.bounds=stats(values);
    const [divisor,unit]=scale(metric.unit,Math.max(Math.abs(high.value),Math.abs(low.value)));
    view.divisor=divisor;view.unit=unit;
    const precision=metric.key==='unit_nav'||metric.key==='accum_nav'||metric.unit.endsWith('/份')?4:
      view.spec.kind==='fund'&&['close','open','high','low'].includes(metric.key)?3:
      /yield|dv_ttm|^cash_income_/.test(metric.key)?4:Math.max(Math.abs(low.value),Math.abs(high.value))/divisor<2?4:3;
    view.format=(v,digits=precision)=>fmt(v/divisor,digits)+(unit==='%'?'%':unit?' '+unit:'');
    return view.bounds;
  }
  // A theme may have member estimates only. Retain the published label
  // and basis, and never present that series as the index provider's P/E.
  async function additionalMetrics(c) {
    if(!(c.kind==='sector'||c.kind==='stock'&&c.code.endsWith('.HK'))||
       c.metrics?.some(m=>['sample_pe_ttm','pe'].includes(m.key)))return [];
    let timer;
    try{
      const p=await Promise.race([window.GuanlanValuations?.detail?.(c.kind,c.code),
        new Promise(resolve=>{timer=setTimeout(resolve,3200);})]);
      if(p?.code!==c.code||p.kind!==c.kind||!Array.isArray(p.metrics))return [];
      return p.metrics.filter(m=>m?.points?.length).slice(0,8);
    }catch{return [];}
    finally{clearTimeout(timer);}
  }
  async function bondMetrics(force){
    const r=await fetch('/data/china-bond-yields.json',{cache:force?'reload':'default',
      credentials:'omit',signal:AbortSignal.timeout(10000)});
    if(!r.ok)throw Error('bond history');
    const packet=await r.json();
    const tenors=['1年','3年','5年','7年','10年','30年'];
    if(packet?.source!=='chinabond'||!valid(packet.as_of)||packet.as_of>today()||
       !Array.isArray(packet.tenors)||tenors.length!==packet.tenors.length||
       !tenors.every((t,i)=>packet.tenors[i]===t)||!packet.years)throw Error('bond tenor');
    const rows=Object.values(packet.years).flat();
    if(rows.at(-1)?.date!==packet.as_of||rows.some((r,i)=>!valid(r?.date)||i&&r.date<=rows[i-1].date||
      !Array.isArray(r.rates)||r.rates.length!==tenors.length||r.rates.some(v=>v!==null&&!N(v))))throw Error('bond dates');
    return tenors.map((k,i)=>({key:'yield'+i,label:k+'期国债收益率',unit:'%',basis:'人民币国债到期收益率，采用中债日终数据。',
      points:rows.map(r=>({date:r.date,value:r.rates[i],missing:r.rates[i]===null}))}));
  }
  // Only beta needs a second long index history. The two charts share the
  // same dataset when they start with one instrument. Keep the benchmark
  // off the initial path and compute it once when one of the menus asks.
  const betaSources=new WeakMap(),benchmark={kind:'index',code:'000300.SH'};
  function betaOption(menu,data){
    if(!betaSources.has(data))return;
    const option=el('option','',dictionary(data.spec).beta60[0]);
    option.value='beta60';menu.append(option);
  }
  async function ensureBeta(data){
    const source=betaSources.get(data);
    if(!source)return data?.defs.some(f=>f.key==='beta60');
    if(source.pending)return source.pending;
    source.pending=(async()=>{
      try{
        const packet=await fetchSeries(benchmark.kind,benchmark.code);
        const base=decode(packet,benchmark);
        studies(source.rows,data.spec,base);
        const field=definitions(data.spec,source.rows).find(f=>f.key==='beta60');
        if(!field)return false;
        data.defs.push(field);betaSources.delete(data);
        return true;
      }catch{return false;}
      finally{source.pending=null;}
    })();
    return source.pending;
  }
  async function loadData(spec,force,active,initial=null) {
    const c={...spec},result={spec:c};
    let rows=[],other=null,failed=false,reports=[],needBench=false;
    result.omitted=new Set();
    result.dual=result.launch=result.sources=result.issuerCoverage=null;
    try {
      if(c.bonds){
        c.metrics=await bondMetrics(force);
      }else if(!c.local){
        needBench=['stock','sector','index'].includes(c.kind)&&/\.(SH|SZ|BJ|TI|SI)$/.test(c.code);
        const [p,extra]=await Promise.all([fetchSeries(c.kind,c.code,force,initial),additionalMetrics(c)]);
        if(!active())return null;
        rows=decode(p,c);
        if(c.code.endsWith('.HK')&&['CNY','USD','HKD'].includes(p.currency))result.spec={...c,currency:p.currency};
        reports=Array.isArray(p.metrics)?p.metrics.slice(0,8):[];
        if(p.daily_valuations){
          try{await globalThis.GuanlanCycles?.valuationReader?.();}catch{}
          if(!active())return null;
        }
        const supplemental=globalThis.GuanlanCycles?.dailyMetrics?.(p,c.metrics)||[];
        reports.push(...supplemental.filter(m=>!reports.some(r=>r.key===m.key)));
        for(const m of extra)if(!reports.some(r=>r.key===m.key))reports.push(m);
        if(c.kind==='fund'){
          reports.push(...benchmarkMetrics(p).filter(m=>!reports.some(r=>r.key===m.key)));
          if(Array.isArray(p.premium_omissions))result.omitted=new Set(p.premium_omissions.filter(valid));
        }
        result.launch=valid(p.launch)?p.launch:null;
        result.sources=p.sources||{};
        result.dual=p.dual;
        result.issuerCoverage=p.issuer_coverage;
        if(c.code===benchmark.code)other=rows;
      }
    }catch{failed=true;}
    if(!active())return null;
    if(c.pendingClose&&!rows.some(r=>r.close>0)){
      try{c.metrics=await c.pendingClose();}catch{}
      if(!active())return null;
    }
    rows=attachCloses(rows,c);
    studies(rows,c,other);
    const defs=result.defs=definitions(result.spec,rows,reports);
    if(needBench&&!other&&!defs.some(f=>f.key==='beta60')&&rows.some((r,i)=>N(r.drawdown60_pct)&&N(rows[i-1]?.drawdown60_pct))){
      betaSources.set(result,{rows});
    }
    result.failed=failed;
    return result;
  }
  function metricNotes(view,metric,values) {
    const first=values[0],last=values.at(-1),delta=last.value-first.value;
    const notes=[];
    if(view.launch&&first.date<view.launch)notes.push(view.launch+' 正式发布，此前为回溯数据。');
    if(metric.note)notes.push(metric.note);
    const estimated=values.filter(p=>p.anchor||p.estimated).length;
    if(estimated){
      const firstRaw=values.find(p=>!p.anchor&&!p.estimated);
      const origin=['官方','披露','原始'].includes(firstRaw?.origin)?firstRaw.origin:'原始';
      notes.push(!firstRaw?'区间内 '+estimated+' 期均为估算。':'区间内'+origin+' '+(values.length-estimated)+' 期，估算 '+estimated+' 期。');
    }
    if(metric.key==='premium_pct'){
      const excluded=Array.from(view.omitted).filter(d=>d>=first.date&&d<=last.date);
      if(excluded.length)notes.push(excluded.length+' 个日期的份额口径可能不同，折溢价留空。');
    }
    const filingDay=view.sources?.eid_nav;
    if(filingDay>=first.date && filingDay<=last.date && ['unit_nav','accum_nav','premium_pct'].includes(metric.key))
      notes.push(filingDay+' 的净值取自证监会基金电子披露网站。');
    if(metric.hasTrend)notes.push('色带标示所选周期的趋势，基准不足时留空。');
    if(['pe','pe_ttm'].includes(metric.key)&&values.some(p=>p.value<0))
      notes.push('负市盈率表示该口径下盈利为负，不能据此判断估值便宜。');
    if(['000300.SH','000905.SH'].includes(view.dual?.code)){
      const days=view.dual.dates?.[metric.key];
      if(Array.isArray(days)&&days.some(d=>d>=first.date&&d<=last.date))
        notes.push('缺报日取自同一指数的沪市代码 '+view.dual.code+'，已核对前后各 30 个观测日。');
    }
    if(view.sources?.hsi_report&&metric.key==='amount')
      notes.push('成分股合计，部分日期采用恒生指数公司日报，原表按百万港元取整。');
    for(const [key,issuer] of [['index_csi_gap','中证指数公司'],['index_cni_gap','国证指数']]){
      const d=view.sources?.[key];
      if(d>=first.date&&d<=last.date&&['close','change_pct','amount','volume','open','high','low'].includes(metric.key))
        notes.push(d+' 取自'+issuer+(metric.key==='amount'?'，原表精确至 0.01 亿元。':
          metric.key==='volume'&&key==='index_cni_gap'?'，原表精确至 1 万股。':'。'));
    }
    const range=view.issuerCoverage?.[metric.key];
    if(Array.isArray(range)&&valid(range[0])&&valid(range[1])&&range[0]<=last.date&&range[1]>=first.date){
      const cni=!!view.sources?.index_cni_history;
      notes.push('部分历史取自'+(cni?'国证指数':'中证指数公司')+
        (metric.key==='amount'?'，原表精确至 0.01 亿元。':metric.key==='volume'&&cni?'，原表精确至 1 万股。':
        '，正式发布前为回溯数据。'));
    }
    if(view.sources?.szse_overview&&['trading_amount','market_cap','financing_pct'].includes(metric.key))
      notes.push('部分缺报日用深交所市场总貌补充，原表保留至 0.01 亿元。');
    if(view.sample!=='day')notes.push('各期取区间内最后一个有效观测。');
    const gaps=view.points.length-values.length;
    if(gaps>0)notes.push('区间内有 '+gaps+' 处缺值，连线仅为便于阅读。');
    if(values.length>1) {
      const amount=metric.unit==='%'?fmt(delta,3)+' 个百分点':view.format(delta);
      notes.unshift('区间变化 '+(delta>0?'+':'')+amount+'。');
    }
    view.note.textContent=notes.join(' ');
    view.report=null;
    if(values.some(p=>p.source_url)){
      const a=view.report=el('a','cy-report','月报原文 ↗');
      a.target='_blank';a.rel='noopener noreferrer';
      view.note.append(a);
    }
  }
  function overview(view,src) {
    const target=view.ribbon;
    target.replaceChildren();
    target.hidden=src.length<2;
    if(target.hidden)return;
    const start=stamp(src[0].date),end=stamp(src.at(-1).date);
    const width=920;
    const x=ms=>Math.max(0,Math.min(1,(ms-start)/Math.max(1,end-start)));
    const observations=src.filter(r=>N(r.value)),{low,high}=stats(observations);
    const y=value=>high.value===low.value?19:34-30*(value-low.value)/(high.value-low.value);
    const chart=svg('svg',{viewBox:'0 0 920 38',preserveAspectRatio:'none','aria-hidden':'true'});
    let path='';
    const points=src.map(v=>({t:stamp(v.date),date:v.date}));
    for(const r of observations)path+=(path?' L':'M')+(x(stamp(r.date))*width).toFixed(1)+' '+y(r.value).toFixed(1);
    chart.append(svg('path',{d:path,fill:'none',stroke:'currentColor','stroke-width':1.1,'vector-effect':'non-scaling-stroke'}));
    target.append(chart);
    const region=el('div','cy-window'),left=el('span','cy-handle cy-left'),right=el('span','cy-handle cy-right');
    region.append(left,right);target.append(region);
    const from=view.from,to=view.to;
    const mark=()=>{
      region.style.left=x(stamp(from.value))*100+'%';
      region.style.right=(1-x(stamp(to.value)))*100+'%';
    };
    mark();
    let active=null,original;
    const locate=e=>{
      const rect=target.getBoundingClientRect();
      const ms=start+(end-start)*(e.clientX-rect.left)/Math.max(1,rect.width);
      return nearest(points,ms);
    };
    const move=e=>{
      if(!active||active.id!==e.pointerId)return;
      const i=locate(e);
      if(active.mode==='from')from.value=points[Math.min(i,original.b)].date;
      else if(active.mode==='to')to.value=points[Math.max(original.a,i)].date;
      else {
        const delta=Math.min(points.length-1-original.b,Math.max(-original.a,i-active.i));
        from.value=points[original.a+delta].date;to.value=points[original.b+delta].date;
      }
      mark();
    };
    target.onpointerdown=e=>{
      if(!e.isPrimary||e.button!==0)return;
      const i=locate(e);
      const a=nearest(points,stamp(from.value)),b=nearest(points,stamp(to.value));
      original={a,b,start:from.value,end:to.value};
      const mode=e.target===left?'from':e.target===right?'to':i<=a?'from':i>=b?'to':'pan';
      active={id:e.pointerId,i,mode};
      target.setPointerCapture?.(e.pointerId);move(e);
    };
    target.onpointermove=move;
    target.onpointerup=e=>{
      if(active?.id!==e.pointerId)return;
      move(e);active=null;
      if(original.start!==from.value||original.end!==to.value){view.period=null;view.paint();}
    };
    target.onpointercancel=target.onlostpointercapture=e=>{
      if(active?.id!==e.pointerId)return;
      active=null;from.value=original.start;to.value=original.end;mark();
    };
    target.title='拖动两端缩放区间，拖动中间平移';
  }
  function renderPlot(view,axis,height=0,showLabels=true) {
    const w=view.width=Math.max(215,view.graph.clientWidth);
    const h=height||(w>=620?287:228);
    const dense=Boolean(height);
    const first=axis[0].t,last=axis.at(-1).t;
    const band=view.field.hasTrend&&view.points.length>1;
    const start=6,right=w<380?55:69,bottom=h-(showLabels?30:9)-(band?12:0),top=dense?10:15;
    const innerWidth=w-start-right;
    const {low,high}=view.bounds;
    const span=high.value-low.value;
    const pad=span*.06||Math.abs(high.value)*.04||1;
    const a=low.value-pad,b=high.value+pad;
    const x=view.x=t=>first===last?start+innerWidth/2:start+(t-first)/(last-first)*innerWidth;
    view.xt=px=>first+(px-start)/innerWidth*(last-first);
    const y=view.y=v=>bottom-(v-a)/(b-a)*(bottom-top);
    const plot=svg('svg',{viewBox:'0 0 '+w+' '+h,'aria-hidden':'true',focusable:'false'});
    const uid='cy-fill-'+(++plotCounter);
    const fill=svg('linearGradient',{id:uid,x1:'0',y1:'0',x2:'0',y2:'1'});
    fill.append(svg('stop',{offset:'0%','stop-color':'currentColor','stop-opacity':.22}),
      svg('stop',{offset:'100%','stop-color':'currentColor','stop-opacity':.01}));
    const defs=svg('defs',{});defs.append(fill);plot.append(defs);
    const grid=dense?(h<140?2:3):4;
    const digits=Math.min(6,Math.max(0,Math.ceil(-Math.log10((b-a)/view.divisor/grid))+1));
    for(let j=0;j<=grid;j++){
      const v=a+(b-a)*j/grid;
      const label=fmt(v/view.divisor,digits);
      plot.append(svg('line',{class:'cy-grid',x1:start,y1:y(v),x2:start+innerWidth,y2:y(v)}),
        svg('text',{x:w-1,y:y(v)+4,'text-anchor':'end',...(label.length>9?{textLength:right-6,lengthAdjust:'spacingAndGlyphs'}:{})},label));
    }
    const n=showLabels?Math.min(axis.length,w<500?3:w<820?5:7):0;
    let prior=0;
    for(let j=0;j<n;j++){
      const t=first+(last-first)*j/Math.max(1,n-1);
      const date=axis[nearest(axis,t)];
      const spot=x(date.t);
      if(j>0&&j<n-1&&(spot-prior<62||x(last)-spot<65))continue;
      const text=last-first>395*DAY?date.date.slice(0,7):last-first>130*DAY&&w>=500?date.date:date.date.slice(5);
      plot.append(svg('text',{x:spot,y:h-6,'text-anchor':n===1?'middle':j===0?'start':j===n-1?'end':'middle'},text));
      prior=spot;
    }
    let line='',startPoint,endPoint;
    for(const p of view.points)if(N(p.value)){
      line+=(line?' L':'M')+x(p.t).toFixed(2)+' '+y(p.value).toFixed(2);
      startPoint??=p;endPoint=p;
    }
    if(startPoint!==endPoint) {
      plot.append(svg('path',{d:line+' L'+x(endPoint.t)+' '+bottom+' L'+x(startPoint.t)+' '+bottom+' Z',fill:'url(#'+uid+')'}),
        svg('path',{d:line,fill:'none',stroke:'currentColor','stroke-linecap':'round','stroke-linejoin':'round',
          'stroke-width':view.points.length>900?1.42:2.05}));
    }else if(startPoint&&dense){
      plot.append(svg('circle',{cx:x(startPoint.t),cy:y(startPoint.value),fill:'currentColor',r:3}));
    }
    if(band)phaseStrip(plot,view.points,x,bottom+11,x(startPoint.t),x(endPoint.t));
    for(const i of [view.restIndex,view.secondIndex]){
      const ref=view.points[i];
      if(!ref||!N(ref.value))continue;
      const cx=x(ref.t),cy=y(ref.value);
      plot.append(svg('circle',{class:'ag-anchor',r:7.5,cx,cy}),svg('circle',{r:3,cx,cy,fill:'currentColor'}));
    }
    view.guide=svg('line',{class:'cy-hair',y1:top,y2:band?bottom+14:bottom});
    view.dot=svg('circle',{r:4.5,class:'cy-dot'});
    plot.append(view.guide,view.dot);view.graph.replaceChildren(plot);
  }
  function position(view,point,index){
    const px=view.x(stamp(point.date));
    const missing=!N(point.value);
    if(view.report){
      const url=point.source_url;
      const annual=view.spec.code==='HSI' && typeof url==='string' &&
        /^https:\/\/www\.hkex\.com\.hk\/-\/media\/HKEX-Market\/Market-Data\/Statistics\/Consolidated-Reports\/HKEX-Fact-Book\/HKEX-Fact-Book-(201[5-9])\/(?:FB|fb)_\1\.pdf#page=3[5-9]$/.test(url);
      const daily=view.spec.code==='HSI' && typeof url==='string' &&
        /^https:\/\/www\.hsi\.com\.hk\/api\/wsit-hsi-ddoc-ea-public-website-proxy\/v1\/content\/gcs\/download\?resource=%2Fpublic-website%2Fwebapp%2Fcontents%2Fen%2Findexes%2Freport%2Fhsi%2Fidx_\d{1,2}[A-Z][a-z]{2}\d{2}\.csv$/.test(url);
      if(!missing && typeof url==='string' && (daily || annual || /^https:\/\/www\.hsi\.com\.hk\/content\/dam\/wpb\/hsil\/en_hk\/monthly_roundup\/content\/\d{8}T\d{6}\.pdf#page=[1-9]\d?$/.test(url))){
        view.report.href=url;
        view.report.title=point.date+(daily?' 恒生指数公司日报':annual?' 港交所统计年鉴':' 恒生指数公司月报');
        view.report.textContent=daily?'日报 CSV ↗':annual?point.date.slice(0,4)+' 年鉴 ↗':point.date.slice(0,7)+' 月报 ↗';
        view.report.hidden=false;
      }else{
        view.report.hidden=true;view.report.removeAttribute('href');
      }
    }
    const excluded=missing&&view.field.key==='premium_pct'&&view.omitted.has(point.date);
    const absent=point.absent===true;
    view.value.textContent=absent?'当日无观测':excluded?'份额口径待核对':missing?'未采集到数据':view.format(point.value);
    view.value.className=absent?'cy-absent':missing?'cy-gap':'';
    view.value.title=missing?'':point.value.toLocaleString('zh-CN',{maximumFractionDigits:7})+' '+view.field.unit;
    const pct=point.pct,show=!missing&&N(pct);
    const trend=point.trend;
    view.change.textContent=point.sourceNote|| (point.anchor?'估算 · 基准 '+point.anchor:point.origin||(show?percentage(pct):trend?trendNames[2+trend.level]:''));
    view.change.className=point.anchor||point.estimated?'cy-estimated':show?tone(pct):trend?'cy-phase '+tone(trend.level):'';
    view.change.title=point.anchor?'依据 '+point.anchor+' 官方'+(view.field.key.endsWith('yield')?'股息率':' PE ')+'和两日收盘点位估算':trend?trend.start+' 至 '+point.date+' · 幅度 '+fmt(trend.score,2)+' · 一致性 '+
      fmt(trend.efficiency*100,1)+'% · 同向日占比 '+fmt(trend.share*100,1)+'%':'';
    view.guide.setAttribute('x1',px);view.guide.setAttribute('x2',px);
    view.dot.setAttribute('visibility',missing?'hidden':'visible');
    if(!missing){view.dot.setAttribute('cx',px);view.dot.setAttribute('cy',view.y(point.value));}
    view.graph.setAttribute('aria-valuenow',String(index+1));
    view.graph.setAttribute('aria-valuetext',[point.date,view.value.textContent,view.change.textContent].join(' '));
  }
  let plotCounter=0;
  // Keep the valuation basis visible in the narrow two-chart selectors.
  // Full labels and units are also available under the interval statistics.
  const pairLabels={
    sample_pe_ttm:'盈利样本滚动PE',sample_pb:'样本市净率',sample_dv_ttm:'样本滚动股息率',
    benchmark_pe:'跟踪指数市盈率',benchmark_pe_ttm:'跟踪指数滚动PE',
    benchmark_pb:'跟踪指数市净率',benchmark_disclosed_yield:'跟踪指数股息率'
  };
  class PairView {
    constructor(reader){
      this.reader=reader;
      this.box=reader.box;
      this.frame=0;this.version=0;this.query=0;
      this.period=reader.period;this.sample=reader.sample;
      const root=this.root=el('div','cy-main cy-comparison');
      const bar=el('div','cy-pair-bar'),dateRow=el('div','cy-pair-date');
      this.date=el('time');
      this.prev=button('‹',()=>this.seek(this.index-1));
      this.next=button('›',()=>this.seek(this.index+1));
      this.prev.setAttribute('aria-label','上一个比较日');this.next.setAttribute('aria-label','下一个比较日');
      dateRow.append(this.prev,this.date,this.next);
      this.status=el('span','cy-pair-count');
      this.common=button('仅同日',()=>{
        this.commonOnly=!this.commonOnly;
        this.paint();
      },'cy-common');
      this.common.title='仅保留两项都有数值的同一天，再按取样频率筛选';
      this.swap=button('交换',()=>this.swapTracks(),'cy-swap');
      this.swap.setAttribute('aria-label','交换上下图');
      const sampling=select(samples,'取样频率',value=>{this.sample=value;this.paint();});
      sampling.value=this.sample;
      const filters=controls(this);
      this.from.value=reader.from.value;this.to.value=reader.to.value;
      filters.append(sampling);
      const actions=el('div','cy-pair-actions');
      actions.append(this.common,this.swap);
      bar.append(dateRow,this.status,actions);
      this.warning=el('div','cy-warning');this.warning.setAttribute('role','status');
      this.notice=el('div','cy-notice');this.notice.setAttribute('role','status');
      this.ribbon=el('div','cy-ribbon');
      this.details=el('details','cy-pair-details');
      this.details.append(el('summary','','区间统计与数据口径'));
      this.tracks=['上图','下图'].map((label,i)=>this.buildTrack(label,i));
      this.setTrack(0,reader.dataset,reader.field);
      this.setTrack(1,reader.dataset,counterpart(reader.defs,reader.metric));
      root.append(filters,bar,this.notice,this.warning,...this.tracks.map(t=>t.card),this.ribbon,this.details);
      this.box.append(root);
      this.setDates(this.period!==null);
      this.resize=()=>{
        if(!this.frame)this.frame=requestAnimationFrame(()=>{
          this.frame=0;if(this.root.isConnected)this.draw();
        });
      };
      this.observer=new ResizeObserver(([entry])=>{
        const width=Math.round(entry.contentRect.width);
        if(width&&this.tracks.some(t=>!t.graph.hidden&&t.width!==Math.max(215,width)))this.resize();
      });
      this.observer.observe(this.tracks[0].card);
      window.addEventListener('resize',this.resize);
    }
    buildTrack(label,i){
      const card=el('section','cy-pane');
      card.setAttribute('aria-label',label);
      const head=el('div','cy-pane-head'),source=button('',()=>this.pick(i),'cy-instrument');
      const marker=el('span','cy-mark',label);
      const readout=el('div','cy-readout');
      const value=el('strong'),change=el('span'),ticker=el('small','cy-ticker');
      readout.append(value,change,ticker);
      const menu=select([],label+'指标',async key=>{
        const t=this.tracks[i];
        if(key==='beta60'&&betaSources.has(t.data)){
          const serial=++this.version;
          menu.value=t.field.key;
          this.busy(true);this.notice.textContent='正在计算 60 日贝塔…';
          const ready=await ensureBeta(t.data);
          if(!this.root.isConnected||this.version!==serial)return;
          this.busy(false);
          if(!ready){this.notice.textContent='暂时无法计算 60 日贝塔，已保留原图。';return;}
          menu.value=key;
        }
        t.field=t.defs.find(f=>f.key===key);
        this.notice.textContent='';
        this.setDates(this.period!==null);
      });
      head.append(marker,source,menu,readout);
      const graph=graphNode();
      const empty=el('div','cy-no-dates','所选区间暂无观测');
      card.append(head,graph,empty);
      const info=el('section'),summary=el('strong'),note=el('p','cy-note');
      info.append(summary,note);this.details.append(info);
      const track={label,card,source,menu,value,change,ticker,graph,empty,summary,note};
      const probe=e=>{
        if(e.isPrimary===false||!this.axis.length||!track.xt||graph.hidden)return;
        const rect=graph.getBoundingClientRect();
        if(!rect.width)return;
        const px=(e.clientX-rect.left)*track.width/rect.width;
        const ms=track.xt(px),points=track.points;
        // Hovering a sparse report series should land on its own release
        // dates. The other chart still reports only exact matches.
        const target=points.length&&ms>=points[0].t&&ms<=points.at(-1).t?
          points[nearest(points,ms)].t:ms;
        this.seek(nearest(this.axis,target));
      };
      graph.addEventListener('pointerdown',probe);
      graph.addEventListener('pointermove',probe);
      graph.addEventListener('keydown',e=>keys(e,this.index,this.axis.length,n=>this.seek(n)));
      return track;
    }
    setTrack(i,data,field){
      const t=this.tracks[i];
      Object.assign(t,data,{data,field});
      const {spec,source,menu}=t;
      source.textContent=spec.name||spec.code;
      t.ticker.textContent=spec.code==='CN'?'':spec.code||'';
      const detail=source.textContent+(t.ticker.textContent?' · '+t.ticker.textContent:'');
      source.setAttribute('aria-label','切换'+t.label+'标的，'+detail);
      source.title=detail+'，可切换标的';
      menu.replaceChildren(...data.defs.map(m=>{
        const label=Object.hasOwn(pairLabels,m.key)?pairLabels[m.key]:m.label;
        const o=el('option','',label+(m.points.length===1?' · 1 期':''));
        o.value=m.key;o.title=m.label;return o;
      }));
      betaOption(menu,data);menu.value=field.key;
    }
    swapTracks(){
      const [{data:a,field:fa},{data:b,field:fb}]=this.tracks;
      this.setTrack(0,b,fb);this.setTrack(1,a,fa);
      this.paint(true);
    }
    setDates(reset){
      if(reset){
        const end=this.tracks.map(t=>t.field.points.at(-1).date).sort().at(-1);
        const start=subtract(end,this.period);
        this.from.value=this.reader.spec.evidenceRange&&start<this.from.min?this.from.min:start;
        this.to.value=end;
      }
      this.paint();
    }
    paint(keep=false){
      const {tracks}=this;
      const start=this.from.value,end=this.to.value,err=dateError(this);
      const dates=tracks.map(t=>t.field.points);
      const frame=err?{axis:[],common:0,latest:-1,series:[[],[]]}:
        compareSeries(dates,start,end,this.sample,this.commonOnly);
      this.axis=frame.axis;
      this.common.setAttribute('aria-pressed',String(!!this.commonOnly));
      this.warning.textContent=err||(!this.axis.length?(this.commonOnly?'区间内没有同日观测，可关闭「仅同日」。':'区间内没有数据，请调整日期。'):'');
      this.status.textContent=frame.common?'同日 '+frame.common.toLocaleString('zh-CN')+' 天':'无同日数据';
      this.status.title='上下两图同一天都有数值的观测数';
      this.date.removeAttribute('datetime');this.date.textContent='—';this.prev.disabled=this.next.disabled=true;
      for(const [i,t] of tracks.entries()){
        const metric=t.field;prepareTrend(metric);
        t.menu.title=metric.label;
        t.sample=this.sample;
        const points=t.points=frame.series[i].map(p=>({...p,t:stamp(p.date)}));
        const actual=points.filter(p=>N(p.value));
        t.report=null;
        t.cardInfo?.remove();
        t.graph.hidden=!actual.length;t.empty.hidden=!!actual.length;
        t.card.classList.toggle('cy-no-data',!actual.length);
        t.graph.setAttribute('aria-label',t.label+'，'+(t.spec.name||t.spec.code)+'，'+metric.label+'，左右方向键联动两图');
        t.graph.setAttribute('aria-valuemin','1');
        t.graph.setAttribute('aria-valuemax',String(Math.max(1,this.axis.length)));
        const name=t.label+' · '+(t.spec.name||t.spec.code)+' · '+metric.label;
        t.value.textContent='—';t.value.title='';t.value.className='cy-absent';t.change.textContent='';
        if(!actual.length){
          t.graph.replaceChildren();t.summary.textContent=name;
          t.note.textContent='可查日期 '+metric.points[0].date+' 至 '+metric.points.at(-1).date;
          continue;
        }
        const {low,high}=ranges(t,metric,actual);
        t.summary.textContent=name+' · '+actual.length.toLocaleString('zh-CN')+' 个观测值';
        metricNotes(t,metric,actual);
        const stats=t.cardInfo=el('div','cy-range-info');
        for(const [label,p] of [['最低',low],['最高',high]]){
          stats.append(button(label+' '+t.format(p.value)+(p.origin?' '+p.origin:'')+' · '+p.date,()=>this.seek(nearest(this.axis,stamp(p.date)))));
        }
        t.note.before(stats);

      }
      this.ribbon.hidden=true;
      if(!err){
        // A shared brush spans the union. The faint path represents only
        // the upper series and is never extrapolated to the lower's dates.
        const full=new Map(dates[1].map(p=>[p.date,{date:p.date}]));
        for(const p of dates[0])full.set(p.date,p);
        overview(this,Array.from(full.values()).sort((a,b)=>a.date.localeCompare(b.date)));
      }
      const last=frame.latest>=0?frame.latest:this.axis.length-1;
      this.index=keep&&this.axis.length&&this.focusDay?nearest(this.axis,stamp(this.focusDay)):last;
      this.draw();
    }
    draw(){
      if(!this.axis.length)return;
      const vh=window.innerHeight;
      const narrow=window.innerWidth<=760;
      const controlsHeight=narrow?498:window.innerWidth<=900?463:424;
      const height=Math.round(Math.min(244,Math.max(narrow?100:113,
        (Math.min(vh*(narrow?1:.92),940)-controlsHeight)/2)));
      for(const [i,t] of this.tracks.entries()){
        if(t.graph.hidden)continue;
        renderPlot(t,this.axis,height+(i?22:0),i===1||this.tracks[1].graph.hidden);
      }
      this.seek(this.index,true);
    }
    seek(index,force=false){
      if(!this.axis.length)return;
      const i=Math.max(0,Math.min(this.axis.length-1,index));
      if(!force&&i===this.index)return;
      this.index=i;
      const {date,pair}=this.axis[i];
      this.focusDay=date;this.date.dateTime=date;this.date.textContent=date;
      this.prev.disabled=!i;this.next.disabled=i===this.axis.length-1;
      for(const [j,t] of this.tracks.entries()){
        if(t.graph.hidden)continue;
        position(t,pair[j]||{date,absent:true},i);
      }
    }
    busy(value){
      this.reader.refresh.disabled=this.swap.disabled=value;
      for(const t of this.tracks)t.source.disabled=t.menu.disabled=value;
      this.root.setAttribute('aria-busy',String(value));
    }
    async reload(){
      const serial=++this.version, active=()=>this.root.isConnected&&this.version===serial;
      this.busy(true);this.notice.textContent='正在刷新历史数据…';
      const requests=new Map();
      try{
        for(const t of this.tracks){
          const key=instrumentKey(t.spec);
          if(!requests.has(key))requests.set(key,loadData(t.spec,true,active));
        }
        const data=await Promise.all(this.tracks.map(t=>requests.get(instrumentKey(t.spec))));
        if(!active())return;
        await Promise.all(data.map((d,i)=>this.tracks[i].field.key==='beta60'&&ensureBeta(d)));
        if(!active())return;
        const fields=data.map((d,i)=>d?.defs.find(f=>f.key===this.tracks[i].field.key));
        if(data.some(d=>!d||d.failed)||fields.some(f=>!f))throw Error('refresh');
        data.forEach((d,i)=>this.setTrack(i,d,fields[i]));
        this.notice.textContent='';this.setDates(this.period!==null);
      }catch{
        if(active())this.notice.textContent='刷新未完成，已保留原图。';
      }finally{if(active())this.busy(false);}
    }
    async choose(i,spec){
      const serial=++this.version,active=()=>this.root.isConnected&&this.version===serial;
      const current=this.tracks[i],other=this.tracks[1-i];
      const key=instrumentKey(spec);
      if(key===instrumentKey(current.spec))return;
      const label=spec.name||spec.code;
      this.notice.textContent='正在读取'+label+'…';this.busy(true);
      try{
        const data=key===instrumentKey(other.spec)?other.data:
          key===instrumentKey(this.reader.spec)?this.reader.dataset:await loadData(spec,false,active);
        if(!active())return;
        if(!data?.defs.length||data.failed){
          this.notice.textContent=label+(data?.failed?'读取失败':'暂无历史数据')+'，已保留原图。';return;
        }
        if(current.field.key==='beta60'&&betaSources.has(data)){
          const ready=await ensureBeta(data);
          if(!active())return;
          if(!ready){this.notice.textContent='暂时无法计算该标的的贝塔，已保留原图。';return;}
        }
        const preferred=data.defs.find(f=>f.key===current.field.key);
        const first=spec.bonds?data.defs.find(f=>f.key==='yield4'):null;
        const field=preferred||(key===instrumentKey(other.spec)?counterpart(data.defs,other.field.key):first||data.defs[0]);
        this.setTrack(i,data,field);
        this.notice.textContent='';
        this.setDates(this.period!==null);
      }catch{
        if(active())this.notice.textContent=label+'读取失败，已保留原图。';
      }finally{if(active())this.busy(false);}
    }
    dispose(){
      this.version++;this.query++;
      this.picker?.close();
      window.removeEventListener('resize',this.resize);
      this.observer.disconnect();cancelAnimationFrame(this.frame);
      this.root.remove();
    }

    pick(i){
      if(this.picker?.open)return;
      const popup=this.picker=el('dialog','cy-picker');
      const title=el('strong','','选择'+this.tracks[i].label+'标的');
      popup.setAttribute('aria-label',title.textContent);
      const bar=el('header');
      const close=button('取消',()=>popup.close());
      bar.append(title,close);
      const input=el('input');input.type='search';
      input.placeholder='搜索指数、板块、股票或基金';input.autocomplete='off';
      input.maxLength=64;input.setAttribute('aria-label','标的名称或代码');
      const note=el('span','cy-choice-hint');
      note.setAttribute('role','status');
      const options=el('div','cy-choices');
      popup.append(bar,input,note,options);
      this.root.append(popup);
      let timer,composing=false;
      const market={kind:'market',code:'CN',name:'A 股成交、融资与估值'};
      const bonds={kind:'market',code:'CN',local:true,bonds:true,name:'中债国债收益率'};
      const quick=[this.reader.spec,this.tracks[1-i].spec,market,bonds,
        {kind:'index',code:'000001.SH',name:'上证指数'},
        {kind:'index',code:'000300.SH',name:'沪深300'},
        {kind:'index',code:'HKTECH',name:'恒生科技指数'},
        {kind:'index',code:'HSI',name:'恒生指数'}];
      const show=(rows,tip)=>{
        options.replaceChildren();
        const seen=new Set();
        for(const spec of rows){
          const key=instrumentKey(spec);
          if(seen.has(key))continue;
          seen.add(key);
          const b=button('',()=>{popup.close();this.choose(i,spec);});
          const category={index:'指数',sector:'板块',market:'市场',stock:'股票',fund:'基金'}[spec.kind];
          b.append(el('span','',spec.name||spec.code),el('small','',[spec.type||category,
            spec.code==='CN'?'':spec.code].filter(Boolean).join(' · ')));
          b.setAttribute('aria-pressed',String(instrumentKey(this.tracks[i].spec)===key));
          options.append(b);
        }
        note.textContent=tip||(seen.size?'搜索结果':'没有匹配的标的');
        options.scrollTop=0;
      };
      const search=()=>{
        const query=input.value.trim(),serial=++this.query;
        clearTimeout(timer);
        if(!query){show(quick,'当前与常用标的');return;}
        options.replaceChildren();note.textContent='正在匹配…';
        timer=setTimeout(async()=>{
          try{
            const {rows,partial}=await window.GuanlanCycles.find(query);
            if(!popup.open||serial!==this.query)return;
            const specs=rows.map(r=>({kind:({CN:'stock',HK:'stock',otc:'fund',listed:'fund'})[r.kind]||r.kind,
              code:r.code,name:r.name,type:r.type,currency:r.currency,
              navUnit:r.kind==='otc'?(window.GuanlanFundNames?.currency?.(r.name)||'披露币种')+'/份':undefined}));
            if(/国债|中债|利率|收益率/.test(query))specs.unshift(bonds);
            if(/^(?:全?A股?|市场|融资|两市|宏观|全市场|全A股?)$/i.test(query)||market.name.includes(query))specs.unshift(market);
            show(specs,partial?'部分目录暂不可用':null);
          }catch{
            if(popup.open&&serial===this.query)show(quick,'目录暂不可用，可从常用标的中选择');
          }
        },110);
      };
      input.addEventListener('compositionstart',()=>{composing=true;this.query++;clearTimeout(timer);});
      input.addEventListener('compositionend',()=>{composing=false;search();});
      input.addEventListener('input',e=>{if(!composing&&!e.isComposing)search();});
      popup.addEventListener('keydown',e=>{
        e.stopPropagation();
        if(composing||e.isComposing||e.keyCode===229)return;
        const current=e.target;
        if(current===input&&e.key==='Enter'){
          e.preventDefault();options.firstElementChild?.click();
        }else if(e.key==='ArrowDown'||e.key==='ArrowUp'){
          e.preventDefault();
          const direction=e.key==='ArrowDown';
          const target=current===input?(direction?options.firstElementChild:options.lastElementChild):
            direction?current.nextElementSibling:current.previousElementSibling;
          (target||input).focus();
        }
      });
      popup.addEventListener('close',()=>{
        clearTimeout(timer);this.query++;popup.remove();
        if(this.picker===popup)this.picker=null;
      },{once:true});
      popup.addEventListener('click',e=>{
        if(e.target!==popup)return;
        const rect=popup.getBoundingClientRect();
        if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom)popup.close();
      });
      search();popup.showModal();input.focus({preventScroll:true});
    }
  }


  class Reader {
    constructor(spec,initial) {
      this.spec=spec;
      const box=this.box=el('dialog','cycle-dialog');
      box.setAttribute('aria-labelledby','cy-title');
      const head=el('header','cy-head');
      const back=button('返回',()=>box.close(),'cy-back');
      back.setAttribute('data-dialog-back','');
      const title=el('div','cy-title'),label=el('strong','',spec.name||spec.code);
      label.id='cy-title';label.title=label.textContent;
      title.append(label,el('span','',spec.code==='CN'||!spec.name||spec.name===spec.code?'历史指标':spec.code+' · 历史指标'));
      const refresh=button('刷新',()=>this.pair?this.pair.reload():this.fetch(true),'cy-refresh');
      const toggle=this.toggle=button('双图比较',()=>this.changeMode(),'cy-switch');
      toggle.setAttribute('aria-pressed','false');toggle.title='上下两图共用日期，分别选择指标或标的';
      this.title=title;
      refresh.title='重新读取站内已更新的历史数据';
      head.append(back,title,toggle,refresh);this.refresh=refresh;
      const main=this.main=el('div','cy-main');
      box.append(head,main);
      document.body.append(box);
      box.addEventListener('close',()=>{
        this.n++;this.observer?.disconnect();this.pair?.dispose();
        box.remove();
        const origin=this.spec.origin;
        if(origin&&origin.url===location.href&&(Math.abs(scrollY-origin.y)>2||Math.abs(scrollX-origin.x)>2))
          window.scrollTo({top:origin.y,left:origin.x,behavior:'instant'});
      },{once:true});
      box.addEventListener('click',e=>{
        if(e.target!==box)return;
        const r=box.getBoundingClientRect();
        if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)box.close();
      });
      this.n=0;this.period=0;this.sample='day';this.metric=spec.metric;
      box.showModal();
      if(spec.onDismiss)box.addEventListener('close',spec.onDismiss,{once:true});
      this.fetch(false,initial);
    }
    async fetch(force,initial=null){
      const serial=++this.n, c=this.spec;
      this.refresh.disabled=true;this.toggle.disabled=true;
      this.observer?.disconnect();
      const msg=el('div','cy-loading','正在读取历史数据');
      msg.setAttribute('role','status');this.main.replaceChildren(msg);
      const data=await loadData(c,force,()=>this.box.open&&serial===this.n,initial);
      if(data&&this.metric==='beta60'&&this.box.open&&this.n===serial)await ensureBeta(data);
      if(!data||!this.box.open||this.n!==serial)return;
      this.refresh.disabled=false;
      this.dataset=data;Object.assign(this,data);
      const {defs,failed}=data;
      if(!defs.length){
        const empty=el('section','cy-empty');
        empty.append(el('h3','',failed?'历史数据读取失败':'暂无已发布的历史序列'),
          el('p','',failed?'可以重试读取。':'当前标的还没有可核验的历史观测。'),
          button('重新读取',()=>this.fetch(true),'cy-retry'));
        this.main.replaceChildren(empty);return;
      }
      this.toggle.disabled=false;
      // When opened from the overview before its small valuation card loads,
      // the international/issuer series may use different keys for the field.
      const alternatives=Array.isArray(c.equivalents)&&c.equivalents.includes(this.metric)?c.equivalents:[];
      const requested=[this.metric,...alternatives,c.alternate].find(key=>key&&defs.some(d=>d.key===key));
      const target=defs.find(d=>d.key===requested)||defs[0];
      this.unavailable=this.metric&&!requested&&c.requestedLabel;
      this.metric=target.key;
      this.build();this.setDates(true);
      if(this.spec.compare){this.spec.compare=false;this.changeMode();}
    }
    changeMode(){
      if(this.toggle.disabled)return;
      if(this.pair){
        this.pair.dispose();this.pair=null;this.box.append(this.main);
        this.title.firstChild.textContent=this.spec.name||this.spec.code;
        this.title.lastChild.hidden=false;this.title.firstChild.title=this.title.firstChild.textContent;
        this.refresh.disabled=false;
        this.box.classList.remove('cy-two');
        this.toggle.textContent='双图比较';
        this.toggle.title='上下两图共用日期，分别选择指标或标的';
        this.toggle.setAttribute('aria-pressed','false');
        if(this.points?.length)this.draw();
      }else{
        this.box.classList.add('cy-two');
        this.main.remove();
        this.title.firstChild.textContent='双图比较';this.title.lastChild.hidden=true;
        this.title.firstChild.title='双图比较';
        this.pair=new PairView(this);
        this.toggle.textContent='单图';
        this.toggle.title='回到原来的单图';
        this.toggle.setAttribute('aria-pressed','true');
      }
      this.box.scrollTop=0;
    }
    build(){
      const graph=this.graph=graphNode();
      const bar=el('div','cy-controls');
      const main=select(this.defs.map(d=>[d.key,d.label]),'历史指标',async key=>{
        if(key==='beta60'&&betaSources.has(this.dataset)){
          main.value=this.metric;
          main.disabled=this.toggle.disabled=this.refresh.disabled=true;
          this.warning.textContent='正在计算 60 日贝塔…';
          const ready=await ensureBeta(this.dataset);
          if(!this.box.open||!main.isConnected)return;
          main.disabled=this.toggle.disabled=this.refresh.disabled=false;
          if(!ready){this.warning.textContent='暂时无法计算 60 日贝塔，已保留原图。';return;}
          main.value=key;
        }
        this.metric=key;this.unavailable=null;this.setDates(this.period!==null);
      });
      betaOption(main,this.dataset);main.value=this.metric;
      const sampling=select(samples,'取样频率',value=>{this.sample=value;this.paint();});
      sampling.value=this.sample;
      bar.append(main,sampling);
      const filters=controls(this);
      this.warning=el('div','cy-warning');this.warning.setAttribute('role','status');
      const readout=this.readout=el('div','cy-readout');
      this.value=el('strong');this.date=el('time');this.change=el('span');
      const arrows=el('div','cy-arrows');
      this.prev=button('‹',()=>this.seek(this.index-1));
      this.next=button('›',()=>this.seek(this.index+1));
      this.prev.setAttribute('aria-label','上一个观测日');this.next.setAttribute('aria-label','下一个观测日');
      arrows.append(this.prev,this.next);
      readout.append(this.date,this.value,this.change,arrows);
      this.status=el('div','cy-status');
      this.extremes=el('div','cy-extremes');
      this.note=el('p','cy-note');
      this.ribbon=el('div','cy-ribbon');
      this.main.replaceChildren(bar,filters,this.warning,this.status,readout,graph,this.ribbon,this.extremes,this.note);
      let pinned=false;
      const probe=e=>{
        if(e.isPrimary===false||!this.points?.length||!this.xt)return;
        const rect=graph.getBoundingClientRect();
        if(!rect.width)return;
        const pos=(e.clientX-rect.left)/rect.width*this.width;
        this.seek(nearest(this.points,this.xt(pos)));
      };
      graph.addEventListener('pointerdown',e=>{pinned=e.pointerType!=='mouse'||!!this.report;probe(e);});
      graph.addEventListener('pointerenter',e=>{if(e.pointerType==='mouse')pinned=false;});
      graph.addEventListener('pointermove',e=>{
        if(pinned&&this.report&&e.pointerType==='mouse'&&!e.buttons)return;
        probe(e);
      });
      graph.addEventListener('pointerleave',()=>{if(!pinned&&document.activeElement!==graph)this.seek(this.restIndex??this.points.length-1);});
      graph.addEventListener('keydown',e=>keys(e,this.index,this.points.length,i=>this.seek(i)));
      let pending=false;
      // Ignore height changes from rendering the SVG. Reading layout
      // during notification can force another delivery in WebKit.
      this.observer=new ResizeObserver(([entry])=>{
        const w=Math.round(entry.contentRect.width);
        if(pending||!w||this.width===Math.max(215,w))return;
        pending=true;
        requestAnimationFrame(()=>{
          pending=false;
          if(this.box.open&&graph.isConnected&&this.points?.length&&
             this.width!==Math.max(215,graph.clientWidth))this.draw();
        });
      });
      this.observer.observe(graph);
    }
    get field(){return this.defs.find(d=>d.key===this.metric);}
    setDates(reset){
      const d=this.field.points;
      if(reset){
        const end=this.spec.evidenceRange?.[1]||d.at(-1).date;
        const start=subtract(end,this.period);
        this.from.value=this.spec.evidenceRange&&start<this.from.min?this.from.min:start;
        this.to.value=end;
      }
      this.paint();
    }
    paint() {
      this.restIndex=this.secondIndex=null;
      const metric=this.field,start=this.from.value,end=this.to.value;
      prepareTrend(metric);
      const error=dateError(this);
      const available=error?[]:interval(metric.points,start,end,this.sample);
      const values=available.filter(r=>N(r.value));
      const message=error||(!values.length?'所选日期没有可用观测，请调整区间。':
        this.failed?'暂时只能读取当前页面的已发布数据。':this.unavailable?
        this.unavailable+'暂无历史数据，当前显示'+metric.label+'。':'');
      this.warning.textContent=message;
      for(const e of [this.status,this.readout,this.graph,this.extremes,this.ribbon,this.note])e.hidden=!values.length;
      this.points=[];
      if(!values.length)return;
      const first=values[0],last=values.at(-1);
      const {low,high}=ranges(this,metric,values);
      this.points=available.filter(r=>r.date>=first.date&&r.date<=last.date).map(r=>({...r,t:stamp(r.date)}));
      this.index=this.points.length-1;
      this.status.replaceChildren(el('span','',first.date+' 至 '+last.date),el('span','',values.length.toLocaleString('zh-CN')+' 个观测值'));
      this.extremes.replaceChildren();
      for(const [title,r] of [['期初',first],['最低',low],['最高',high],['期末',last]]) {
        const b=button('',()=>this.seek(nearest(this.points,stamp(r.date))));
        b.append(el('span','',title+(r.anchor||r.estimated?' · 估算':'')),el('strong','',this.format(r.value)),el('time','',r.date));
        this.extremes.append(b);
      }
      this.extremes.setAttribute('aria-label','区间首尾及高低值，可点按定位');
      metricNotes(this,metric,values);
      this.graph.setAttribute('aria-label',metric.label+'，用左右方向键切换日期');
      this.graph.setAttribute('aria-valuemin','1');this.graph.setAttribute('aria-valuemax',String(this.points.length));
      overview(this,this.field.points);
      this.spec.onPlot?.(this);
      this.draw();
    }
    draw() {
      renderPlot(this,this.points);
      this.seek(this.index);
    }
    seek(index) {
      if(!this.points?.length)return;
      this.index=Math.max(0,Math.min(this.points.length-1,index));
      const point=this.points[this.index];
      this.date.textContent=point.date;this.date.dateTime=point.date;
      this.prev.disabled=this.index===0;this.next.disabled=this.index===this.points.length-1;
      position(this,point,this.index);
    }
  }
  const api={open:(config,initial)=>new Reader(config,initial)};
  if(typeof window!=='undefined')window.GuanlanSeries=api;
  if(typeof module!=='undefined'&&module.exports)module.exports={compareSeries,counterpart,loadData,ensureBeta,decode,attachCloses,returns,studies,historicalTrends,prepareTrend,benchmarkMetrics,definitions,interval,subtract,nearest,scale};
})();
