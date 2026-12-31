/* Daily A-share financing and valuation series. Amounts arrive in yuan; ratios in percent. */
(() => {
  'use strict';

  const groups = [
    ['融资与市值', ['financing_balance','financing_pct','financing_float_pct','market_cap']],
    ['成交与广度', ['trading_volume','trading_amount','advancing_pct','float_market_cap']],
    ['估值与分红', ['pe_ttm','pb','below_book_pct','dividend_yield']]
  ];
  const metrics = [
    {key:'financing_balance',label:'融资余额',unit:'万亿元',scale:1e12,digits:3},
    {key:'financing_pct',label:'融资余额占总市值',unit:'%',digits:2},
    {key:'financing_float_pct',label:'融资余额占流通市值',unit:'%',digits:2},
    {key:'market_cap',label:'A 股总市值',unit:'万亿元',scale:1e12,digits:2},
    {key:'trading_volume',label:'沪深两市成交量',unit:'亿股',scale:1e8,digits:2},
    {key:'trading_amount',label:'沪深两市成交额',unit:'万亿元',scale:1e12,digits:3},
    {key:'advancing_pct',label:'沪深上涨家数占比',unit:'%',digits:2},
    {key:'float_market_cap',label:'A 股样本流通市值',unit:'万亿元',scale:1e12,digits:2},
    {key:'pe_ttm',label:'全 A 市盈率（TTM）',unit:'倍',digits:2},
    {key:'pb',label:'全 A 市净率',unit:'倍',digits:2},
    {key:'below_book_pct',label:'破净股占比',unit:'%',digits:2},
    {key:'dividend_yield',label:'全 A 股息率（TTM）',unit:'%',digits:2}
  ];
  const periods = [[5,'5日'],[20,'20日'], [60,'60日'],[120,'120日'], ['1y','1年'], ['2y','2年'], ['3y','3年'], [0,'全部']];
  const view = {key:metrics[0].key, period:'3y', averages:{}};
  const bondTenors = ['1年','3年','5年','7年','10年','30年'];
  const bondView = {tenor:4, year:null};
  let cache;
  let bondCache;

  function valid(packet) {
    if (!Array.isArray(packet.history) || !packet.latest || !packet.methodology) return false;
    const dated = date => typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date);
    return packet.history.every((r, i) => r && dated(r.date) && (!i || r.date > packet.history[i-1].date)
      && metrics.every(({key}) => r[key] == null || Number.isFinite(r[key]))) &&
      metrics.every(({key}) => {
        const current = packet.latest[key];
        return current == null || (dated(current.date) && Number.isFinite(current.value));
      });
  }

  const {number,exchangeVolumes,latestVolume,validTotal,validReading,venues,disclosedBalances}=window.GuanlanMarketPulse;

  function valueOf(row, metric) {
    return validReading(row,metric.key)?row[metric.key]:null;
  }

  function volumeBasisSummary(series, h) {
    const labels = new Map([
      ['逐股普通成交，盘后未单列，不含大宗','仅普通成交（盘后未单列）'],
      ['逐股汇总，含盘后固定成交，不含大宗','逐股汇总（含盘后固定成交）']
    ]);
    const counts = new Map();
    for (const {row} of series) {
      const basis = row.volume_basis || '口径未标注';
      const name = labels.get(basis) || basis;
      counts.set(name,(counts.get(name)||0)+1);
    }
    if (counts.size < 2) return null;
    return h('p',{class:'fundamental-volume-bases',id:'fundamental-volume-bases'},
      '区间成交口径 '+Array.from(counts,([name,count])=>name+' '+count+' 天').join(' '));
  }

  function periodRows(rows, period) {
    if (!rows.length || !period) return rows;
    if (typeof period === 'number') return rows.slice(-period);
    const [year,month,day] = rows.at(-1).date.split('-').map(Number);
    const startYear = year - (period === '3y' ? 3 : period === '2y' ? 2 : 1);
    const lastDay = new Date(Date.UTC(startYear,month,0)).getUTCDate();
    const start = new Date(Date.UTC(startYear,month-1,Math.min(day,lastDay))).toISOString().slice(0,10);
    return rows.filter(row => row.date >= start);
  }

  function missingReason(row, key) {
    if (key.startsWith('financing_') && row.financing_balance == null && Array.isArray(row.exchanges)) {
      const absent=Object.keys(venues).filter(k=>!row.exchanges.includes(k));
      if (absent.length && absent.length<3) {
        const parts=key==='financing_balance'&&disclosedBalances(row);
        return (parts?parts+' ':'')+'尚缺'+absent.map(k=>venues[k]).join('、')+'融资余额';
      }
    }
    if (key!=='trading_volume' && key!=='trading_amount') return '';
    const part=key==='trading_amount'?row.incomplete_amount:row.incomplete_volume;
    if (!part || !Number.isFinite(part.regular) || part.regular<0) return '';
    const ex=['SH','SZ'];
    if (!ex.every(k=>Number.isInteger(part.missing?.[k]) && part.missing[k]>=0 && part.missing[k]<=part.counts?.[k])) return '';
    const labels=ex.filter(k=>part.missing[k]).map(k=>(k==='SH'?'沪市':'深市')+part.missing[k]+' 只');
    if (!labels.length) return '';
    const unit=key==='trading_amount'?'亿元':'亿股';
    const disclosed=Number.isFinite(part.reported_after)&&part.reported_after>=0&&ex.some(k=>part.missing[k]<part.counts[k])
      ?' 已披露盘后成交 '+(part.reported_after>=1e6?number(part.reported_after,{scale:1e8},2)+' '+unit
        :number(part.reported_after,{scale:1},0)+' '+unit.slice(1)):'';
    const values=['SH_A','SH_STAR','主板A股','创业板A股'].map(code=>row.board_amounts?.[code]);
    const extra=key==='trading_amount'&&values.every(v=>Number.isFinite(v)&&v>0)
      ?' 另据交易所分板块汇总约 '+number(values.reduce((a,b)=>a+b,0),{scale:1e8},2)+' 亿元（不同口径，不计入曲线）':'';
    return labels.join('、')+'缺盘后数据 仅普通成交 '+number(part.regular,{scale:1e8},2)+' '+unit+disclosed+extra;
  }

  function compareReadings(previous, current, metric) {
    const before=valueOf(previous,metric),after=valueOf(current,metric);
    const prefix=current.date+' 较 '+previous.date+' ';
    if (before===null || after===null) return prefix+'数据未齐';
    const basis=metric.key==='trading_volume'?'volume_basis':metric.key==='trading_amount'?'amount_basis':null;
    if (basis && (!previous[basis] || previous[basis]!==current[basis]))
      return prefix+'成交口径不同，无法直接比较';
    const delta=after-before;
    if (!delta) return prefix+'持平';
    const direction=delta>0?'增加':'减少';
    if (metric.unit==='%') return prefix+direction+' '+
      Math.abs(delta).toLocaleString('zh-CN',{maximumFractionDigits:Math.abs(delta)<.01?8:2})+' 个百分点';
    if (metric.unit==='万亿元') return prefix+direction+(Math.abs(delta)<5e5?number(Math.abs(delta),{},0)+' 元':number(Math.abs(delta),{scale:1e8},2)+' 亿元');
    if (metric.unit==='亿股' && Math.abs(delta)<50000) return prefix+direction+number(Math.abs(delta),{},0)+' 股';
    return prefix+direction+(Math.abs(delta)/(metric.scale||1)).toLocaleString('zh-CN',{maximumFractionDigits:6})+' '+metric.unit;
  }

  // Keep pinned dates across hovers and refreshes.
  function dateTools(rows,metric,h,select,latest) {
    const start=rows[0].date,end=rows.at(-1).date;
    const chosen=rows.findIndex(r=>r.date===view.day);
    let at=chosen<0?latest:chosen;
    let base=rows.findIndex(r=>r.date===view.baseDay);
    const missing=rows.map((r,i)=>valueOf(r,metric)===null?i:-1).filter(i=>i>=0);
    const dateInput=(id,title,read)=>h('input',{type:'date',min:start,max:end,id:'fundamental-'+id,
      'aria-label':title,'data-overview-focus':true,onChange:e=>{
        const input=e.currentTarget,i=rows.findIndex(r=>r.date===input.value);
        if (i<0) {
          input.value=rows[id==='day'?at:base]?.date||'';
          note.textContent='请选择当前区间内的交易日';
          return;
        }
        read(i);
      }});
    const date=dateInput('day','定位交易日',i=>pin(i));
    const other=dateInput('base','对比基准日',i=>{
      base=i;view.baseDay=rows[i].date;pin(at);
    });
    // A lookup jumps to a real sample, unlike a free start/end interval.
    date.glassDates=other.glassDates=rows.map(row=>row.date);
    const baseLabel=h('label',{},'较',other);
    const note=h('span',{class:'fundamental-delta',role:'status'});
    const toggle=h('button',{type:'button',id:'fundamental-compare','data-overview-focus':true,onClick:()=>{
      if (base>=0) base=-1;
      else {
        const eligible=rows.map((r,i)=>i!==at && valueOf(r,metric)!==null?i:-1).filter(i=>i>=0);
        if (!eligible.length) return;
        const before=eligible.filter(i=>i<at);
        base=before.length?before[Math.max(0,before.length-20)]:eligible[0];
      }
      view.baseDay=rows[base]?.date||'';
      pin(at);
    }});
    const nextMissing=missing.length?h('button',{type:'button',class:'fundamental-gaps',id:'fundamental-gaps',
      'data-overview-focus':true,title:'定位到上一个缺报的交易日',onClick:()=>{
        pin(missing.findLast(i=>i<at)??missing.at(-1));
      }},'缺报 '+missing.length+' 日'):null;
    const reset=h('button',{type:'button',id:'fundamental-latest','data-overview-focus':true,
      onClick:()=>{view.day=view.baseDay='';base=-1;at=latest;sync();select(latest,false);}},'最新');
    const ask=h('button',{type:'button',id:'fundamental-ask','data-overview-focus':true,onClick:()=>{
      const compare=base>=0;
      const question='核对图中'+metric.label+'在'+rows[at].date+(compare?'较'+rows[base].date:'')+
        '的读数'+(compare?'和差额':'')+'，说明统计口径。';
      window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question}}));
    }},'问助手 ↗');
    const node=h('div',{class:'fundamental-date-tools'},h('label',{},'定位',date),baseLabel,
      toggle,reset,nextMissing,ask,note);
    function sync(){
      date.value=rows[at].date;
      baseLabel.hidden=base<0;
      other.value=rows[base]?.date||'';
      toggle.textContent=base<0?'两日对比':'取消对比';
      toggle.setAttribute('aria-pressed',String(base>=0));
      note.textContent=base<0?'':compareReadings(rows[base],rows[at],metric);
    }
    function pin(i){
      at=i;view.day=rows[i].date;
      sync();
      select(i,true);
    }
    sync();
    return {node,pin,reset:()=>select(at,false),start:()=>select(at,chosen>=0)};
  }

  // Break moving averages at gaps and basis changes.
  function referenceLines(rows,metric,h,s,svg,x,y,raw) {
    const basis=metric.key==='trading_volume'?'volume_basis':metric.key==='trading_amount'?'amount_basis':'';
    const comparable=(a,b)=>!basis||Boolean(a[basis]&&a[basis]===b[basis]);
    // Keep an unfinished close on the curve, outside ranks and daily averages.
    const values=rows.map(row=>row.snapshot||row._snapshots?.[metric.key]?null:valueOf(row,metric));
    const smooth=s('path',{class:'fundamental-mean','vector-effect':'non-scaling-stroke'});
    svg.append(smooth);
    const series=new Map();
    function rolling(n){
      if(series.has(n))return series.get(n);
      const result=[];
      let total=0,count=0,trace='';
      rows.forEach((r,i)=>{
        if(values[i]===null || i>0&&!comparable(r,rows[i-1]))total=count=0;
        if(values[i]!==null){
          total+=values[i];count++;
          if(count>n)total-=values[i-n];
        }
        result.push(count>=n?total/n:null);
        if(count>=n)trace+=(count===n?'M':'L')+x(i).toFixed(2)+' '+y(total/n).toFixed(2);
      });
      series.set(n,{result,trace});
      return series.get(n);
    }
    let size=0,at=-1;
    const selector=h('div',{class:'fundamental-periods',role:'group','aria-label':'叠加移动平均线'});
    const stats=h('span',{class:'fundamental-reference-value'});
    const rank=h('span',{class:'fundamental-rank',title:'从图中起始日到当前日期，不高于所选读数的可比交易日占比，含当日。少于 5 日时不计算。'});
    const buttons=[0,5,20].map(n=>{
      const b=h('button',{id:'fundamental-mean-'+n,type:'button','data-overview-focus':true,
        title:n?'最近 '+n+' 个同口径交易日的平均值，含当日，缺报时留空':'仅显示每日原始值',
        onClick:()=>{view.averages[metric.key]=n;choose(n);}},n?n+'日均线':'日值');
      b.disabled=!!n&&(rows.length<=n||!rolling(n).trace.includes('L'));
      selector.append(b);
      return b;
    });
    const node=h('div',{class:'fundamental-reference'},selector,stats,rank);
    function update(i){
      if(i<0)return '';
      at=i;
      const value=values[i], m=size?rolling(size).result[i]:null;
      stats.textContent=size?size+'日均 '+(m===null?'—':number(m,metric)+' '+metric.unit):'';
      let n=0,below=0;
      if(value!==null)for(let j=0;j<=i;j++){
        if(values[j]===null||!comparable(rows[i],rows[j]))continue;
        n++;
        if(values[j]<=value)below++;
      }
      rank.textContent=n>=5?'区间分位 '+(100*below/n).toFixed(1)+'% '+n+' 日':'区间分位 —';
      return [stats.textContent,rank.textContent].filter(Boolean).join('，');
    }
    function choose(n){
      const index=[0,5,20].indexOf(n);
      size=index<0||buttons[index].disabled?0:n;
      buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String([0,5,20][i]===size)));
      smooth.setAttribute('d',size?rolling(size).trace:'');
      svg.setAttribute('data-overlay',String(size));
      svg.setAttribute('data-first',rows[0].date);
      if(at>=0)raw(at);
    }
    const dense=rows.length>=60&&['trading_volume','trading_amount','advancing_pct'].includes(metric.key);
    choose(view.averages[metric.key]??(dense?20:0));
    return {node,update};
  }

  function chart(rows, metric, h, s, {cursorId='fundamental-cursor', bond=false, index=false} = {}) {
    const name = metric.label;
    const series = rows.map((row,i) => ({row,i})).filter(p => valueOf(p.row,metric)!==null);
    const estimated=series.filter(p=>p.row.origin==='估算').length;
    const observations = h('span',{class:'fundamental-coverage',
      title:series.length ? '首末观测日期：'+series[0].row.date+' 至 '+series.at(-1).row.date : undefined},
      estimated ? '官方 '+(series.length-estimated)+' 日 估算 '+estimated+' 日' : index ? series.length+' 期有效观测' : bond ? '有数据 '+series.length+' 天' :
        '区间共 '+rows.length+' 个交易日 有数据 '+series.length+' 天');
    if (!series.length) return h('div',{},observations,h('p',{class:'fundamental-empty'},'所选区间暂无' + name + '数据。'));
    const values = series.map(p => p.row[metric.key]);
    const min = Math.min(...values), max = Math.max(...values);
    const pad = (max-min)*.12 || Math.abs(max)*.01 || (metric.scale||1)*.01;
    const bounded=['advancing_pct','below_book_pct'].includes(metric.key);
    const lo = bond || index && min<0 ? min-pad : Math.max(0,min-pad), hi = bounded?Math.min(100,max+pad):max+pad;
    const width = 800, height = 145, inset = 4;
    const x = i => rows.length === 1 ? width/2 : inset + i/(rows.length-1)*(width-2*inset);
    const y = v => inset + (hi-v)/(hi-lo)*(height-2*inset);
    const points = series.map(({row,i}) => x(i).toFixed(2)+' '+y(row[metric.key]).toFixed(2));
    const path = 'M' + points.join(' L');
    const svg = s('svg',{class:'fundamental-svg',viewBox:'0 0 '+width+' '+height,
      preserveAspectRatio:'none','aria-hidden':'true'});
    [inset,height/2,height-inset].forEach(yy => svg.append(s('line',{
      class:'fundamental-gridline', x1:0,x2:width,y1:yy,y2:yy,'vector-effect':'non-scaling-stroke'
    })));
    if (series.length > 1) {
      svg.append(s('path',{class:'fundamental-area',d:path+' L'+x(series.at(-1).i)+' '+height+' L'+x(series[0].i)+' '+height+' Z'}));
      svg.append(s('path',{class:'fundamental-curve',d:path,'vector-effect':'non-scaling-stroke'}));
    } else {
      svg.append(s('circle',{class:'fundamental-single',cx:x(series[0].i),cy:y(values[0]),r:3}));
    }
    const ref=bond||index?null:referenceLines(rows,metric,h,s,svg,x,y,i=>{
      const active=guide.getAttribute('visibility')==='visible';
      cursor=-1;select(i,active);
    });
    const guide = s('line',{class:'fundamental-guide',y1:inset,y2:height-inset,'vector-effect':'non-scaling-stroke',visibility:'hidden'});
    svg.append(guide);
    const date = h('time',{}), readout = h('strong',{}), coverage = h('span',{class:'fundamental-sample'});
    const bases = metric.key==='trading_volume' ? volumeBasisSummary(series,h) : null;
    const plot = h('div',{class:'fundamental-plot',id:cursorId,role:'slider',tabindex:0,
      'data-overview-focus':true,'aria-label':name+'逐日数据，左右方向键切换日期',
      'aria-describedby':bases?.id,'aria-valuemin':1,'aria-valuemax':rows.length},svg);
    const axisDigits = Math.max(metric.digits, Math.min(6,Math.ceil(-Math.log10((hi-lo)/(metric.scale||1)/2))));
    const axis = h('div',{class:'fundamental-y','aria-hidden':'true'},[hi,(hi+lo)/2,lo].map(v=>h('span',{},number(v,metric,axisDigits))));
    let cursor = -1;
    function select(i, active) {
      const row = rows[i];
      if (i !== cursor) {
        const value = valueOf(row,metric);
        const text = Number.isFinite(value) ? number(value,metric)+' '+metric.unit :
          metric.key==='financing_balance'&&disclosedBalances(row)?'三所合计暂缺':'未采集到数据';
        date.textContent = row.date;
        date.setAttribute('datetime',row.date);
        readout.textContent = text;
        readout.className = Number.isFinite(value) ? '' : 'fundamental-missing';
        let sample = Number.isFinite(value)||bond||index?'':missingReason(row,metric.key);
        if (Number.isFinite(value) && metric.key==='trading_volume') {
          sample = exchangeVolumes(row,metric)+' '+(row.volume_basis||'口径未标注');
        }
        if (Number.isFinite(value) && metric.key==='trading_amount')
          sample = '沪市 '+number(row.sh_amount,{scale:1e8},2)+' 亿元 深市 '+number(row.sz_amount,{scale:1e8},2)+' 亿元 '+row.amount_basis;
        if (Number.isFinite(value) && metric.key==='advancing_pct' && Number.isInteger(row.up_count))
          sample = row.up_count+' 涨 '+row.down_count+' 跌 '+row.flat_count+' 平';
        if (Number.isFinite(value) && ['below_book_pct','pb'].includes(metric.key) && Number.isInteger(row.pb_count))
          sample = '破净 '+row.below_book_count+' / '+row.pb_count.toLocaleString('zh-CN')+' 只正净资产样本';
        if (Number.isFinite(value) && metric.key==='financing_balance')sample=disclosedBalances(row);
        if (Number.isFinite(value) && metric.key==='financing_float_pct' && Number.isFinite(row.float_market_cap))
          sample = '同日样本流通市值 '+number(row.float_market_cap,metrics[0],2)+' 万亿元';
        if (Number.isFinite(value) && metric.key==='financing_pct' && Number.isFinite(row.market_cap))
          sample = '同日 A 股总市值 '+number(row.market_cap,metrics[0],2)+' 万亿元';
        if (Number.isFinite(value) && ['market_cap','financing_pct'].includes(metric.key) && row.market_cap_basis)
          sample = [sample,row.market_cap_basis].filter(Boolean).join(' ');
        if (Number.isFinite(value) && (metric.key==='pe_ttm'||metric.key==='dividend_yield')) {
          const count = row[metric.key==='pe_ttm'?'pe_count':'dividend_count'];
          if (Number.isInteger(count) && Number.isInteger(row.stock_count))
            sample = (metric.key==='pe_ttm'?'盈利样本 ':'披露样本 ')+count.toLocaleString('zh-CN')+' / '+row.stock_count.toLocaleString('zh-CN')+' 只';
        }
        if(row.snapshot)sample=[row.snapshot,sample].filter(Boolean).join(' ');
        if(row.comparison)sample=row.comparison;
        coverage.textContent = sample;
        plot.setAttribute('aria-valuenow',i+1);
        plot.setAttribute('aria-valuetext',[row.date,text,sample,ref?.update(i)].filter(Boolean).join('，'));
        guide.setAttribute('x1',x(i));
        guide.setAttribute('x2',x(i));
        cursor = i;
      }
      guide.setAttribute('visibility',active?'visible':'hidden');
    }
    const latest = series.at(-1).i;
    let pinned=latest;
    const controls=bond||index?null:dateTools(rows,metric,h,select,latest);
    if (controls) controls.start(); else select(latest,false);
    function point(event,pin=false) {
      const bounds = svg.getBoundingClientRect();
      if (!bounds.width) return;
      const px = (event.clientX-bounds.left)/bounds.width*width;
      const i=Math.max(0,Math.min(rows.length-1,Math.round((px-inset)/(width-2*inset)*(rows.length-1))));
      if (controls&&pin) controls.pin(i); else {if(pin)pinned=i;select(i,true);}
    }
    plot.addEventListener('pointermove',point);
    plot.addEventListener('pointerdown',point);
    plot.addEventListener('click',e=>{if(e.detail)point(e,true);});
    plot.addEventListener('pointerup',e=>{if(e.pointerType==='touch'&&e.isPrimary!==false)point(e,true);});
    plot.addEventListener('pointerleave',e=>{if(e?.pointerType==='touch')return;if (controls) controls.reset(); else select(pinned,document.activeElement===plot);});
    plot.addEventListener('focus',()=>select(cursor,true));
    plot.addEventListener('blur',()=>select(cursor,false));
    plot.addEventListener('keydown',event=>{
      const target = {ArrowLeft:cursor-1,ArrowDown:cursor-1,ArrowRight:cursor+1,ArrowUp:cursor+1,Home:0,End:rows.length-1}[event.key];
      if (Number.isInteger(target)) {
        event.preventDefault();
        const next=Math.max(0,Math.min(rows.length-1,target));
        if (controls) controls.pin(next); else {pinned=next;select(next,true);}
      }
    });
    const tickIndices = [0];
    if (rows.length > 120) tickIndices.push(Math.floor((rows.length-1)/2));
    if (rows.length > 1) tickIndices.push(rows.length-1);
    const dates = h('div',{class:'fundamental-dates','aria-hidden':'true'},tickIndices.map(i=>h('span',{},rows[i].date)));
    return h('div',{class:'fundamental-history'},
      h('div',{class:'fundamental-readout'},date,readout,coverage,observations),
      ref?.node,h('div',{class:'fundamental-frame'},plot,axis,dates),controls?.node,bases);
  }

  let explorer;
  function assetExplorer(h) {
    if (explorer) return explorer;
    const api = window.GuanlanValuations;
    const kinds = {index:'指数',sector:'板块',fund:'基金'};
    const columns = [
      {label:'市盈率',unit:'倍',keys:['issuer_pe_ttm','benchmark_issuer_pe_ttm','pe_ttm','pe','sample_pe_ttm','holding_pe_ttm','benchmark_pe_ttm','benchmark_pe','benchmark_sample_pe_ttm']},
      {label:'股息率',unit:'%',keys:['issuer_yield','benchmark_issuer_yield','disclosed_yield','weighted_dv_ttm','sample_dv_ttm','dv_ttm','holding_dv_ttm','benchmark_disclosed_yield','benchmark_dv_ttm','partial_dv_ttm']}
    ];
    const pageSize = 24;
    let kind = 'index', query = '', page = 0, assets = [], matches = [], ticket = 0, lookupTimer;
    const selected = {}, catalog = new Map();
    const host = h('details',{class:'fundamental-explorer','data-reader-key':'fundamental-explorer'});
    explorer = host;
    const legend = h('summary',{},'逐项查看指数、板块和基金估值');
    const note = h('p',{class:'fundamental-match-count',role:'status'});
    const result = h('div',{class:'fundamental-asset-result'});
    const filters = h('div',{class:'fundamental-periods',role:'group','aria-label':'标的类型'});
    const qid = 'fundamental-asset-search';
    const commit = input => {query=input.value;page=0;filter();};
    const search = h('input',{id:qid,type:'search',placeholder:'名称或代码','aria-label':'搜索标的名称或代码',
      ...(typeof window.searchEvents==='function'?window.searchEvents(qid,()=>query,commit):
        {onInput:e=>{if(!e.isComposing)commit(e.target);},onCompositionEnd:e=>commit(e.target)})});
    const choice = h('select',{id:'fundamental-asset-select','data-overview-focus':true,'aria-label':'选择具体标的',
      onChange:()=>showAsset(matches[page*pageSize+choice.selectedIndex])});
    const prev = h('button',{type:'button',id:'fundamental-assets-prev','aria-label':'上一页标的','data-overview-focus':true,
      onClick:()=>{page--;options();}},'‹');
    const next = h('button',{type:'button',id:'fundamental-assets-next','aria-label':'下一页标的','data-overview-focus':true,
      onClick:()=>{page++;options();}},'›');
    const pager = h('div',{class:'fundamental-asset-pages'},prev,next);
    Object.entries(kinds).forEach(([key,label])=>filters.append(h('button',{type:'button',id:'fundamental-kind-'+key,'data-overview-focus':true,
      onClick:()=>{if(kind!==key){kind=key;query='';search.value='';page=0;load();}}},label)));
    const field = (row, column, fields, detail, loading) => {
      const metrics = column.keys.map(key=>fields.get(key)).filter(Boolean).filter(m=>{
        const primary=fields.get(({pe_ttm:'issuer_pe_ttm',benchmark_pe_ttm:'benchmark_issuer_pe_ttm'})[m.key]);
        return !primary||primary.as_of!==m.as_of||primary.value!==m.value;
      });
      const representative = metrics.filter(m=>m.key!=='partial_dv_ttm' && Number.isFinite(m.value));
      const supplied = representative.length?representative:metrics.filter(m=>m.key==='partial_dv_ttm' && Number.isFinite(m.value)
        && Number.isInteger(m.sample_count)&&Number.isInteger(m.total_count)&&Number.isFinite(m.known_cap_coverage_pct));
      const box = h('section',{class:'fundamental-asset-metric'},h('h5',{},column.label));
      if (!supplied.length) {
        const missing = metrics.find(m=>m.missing_reason)?.missing_reason || detail?.missing_reason;
        const fallback = row.kind==='fund'?'未取得适用的股票持仓或跟踪指数数据。':'暂无可核实的披露值或有效成分样本。';
        box.append(h('strong',{},'—'),h('small',{},loading?'正在核对明细…':missing||fallback));
      }
      for (const m of supplied) {
        const published = ['pe','pe_ttm','dv_ttm'].includes(m.key) ? '发布值 ' : '';
        const label = published+(m.label || api.labels[m.key] || column.label);
        const n = m.sample_count ?? m.stock_count, total = m.total_count ?? m.disclosed_stock_count;
        const count = Number.isInteger(n) && Number.isInteger(total)?' 样本 '+n+'/'+total:'';
        const holdings = m.key.startsWith('holding_') && m.report_date?' 持仓期 '+m.report_date:'';
        const cap = m.key==='partial_dv_ttm'?' 已知成分市值覆盖 '+api.fmt(m.known_cap_coverage_pct,'%'):'';
        box.append(h('div',{title:m.basis||null},h('span',{},label),
          h('strong',{},api.fmt(m.value,m.unit||column.unit,m.key)),
          h('small',{},(m.as_of || '日期未披露')+(m.estimated?' 估算':'')+holdings+count+cap)));
      }
      return box;
    };
    function draw(row, detail, loading, error) {
      const fields = new Map(Object.entries(row.metrics||{}).map(([key,m])=>[key,{...m,key}]));
      for (const m of detail?.metrics||[]) fields.set(m.key,m);
      const group = row.taxonomy || (row.kind==='fund'?(row.code.endsWith('.OF')?'场外公募':'场内基金'):kinds[row.kind]);
      const meta = h('div',{class:'fundamental-asset-identity'},
        h('strong',{},row.name||row.code),h('span',{},group+' '+row.code));
      const link = window.GuanlanFavorites?.destination(row);
      if (link) meta.append(h('a',{href:link},'研究详情 ↗'));
      result.replaceChildren(meta,h('div',{class:'fundamental-pair'},columns.map(c=>field(row,c,fields,detail,loading))));
      if(error) result.append(h('p',{class:'fundamental-match-count'},'明细暂未取到。 ',
        h('button',{type:'button',onClick:()=>showAsset(row)},'重试')));
    }
    function showAsset(row) {
      clearTimeout(lookupTimer);
      const id = ++ticket;
      if (!row) {result.replaceChildren();return;}
      selected[kind]=row.code;
      draw(row,null,true,false);
      lookupTimer=setTimeout(async()=>{
        try {
          const extra=api.daily?.(row.kind,row.code);
          const detail=await api.detail(row.kind,row.code);
          if(id!==ticket)return;
          const base=detail?.code===row.code&&detail.kind===row.kind?detail:null;
          draw(row,base,false,false);
          const daily=await extra;
          if(id===ticket&&daily&&window.GuanlanCycles?.withDaily){
            const packet=base||{kind:row.kind,code:row.code,metrics:[]};
            const enriched=window.GuanlanCycles.withDaily(packet,daily);
            if(enriched!==packet)draw(row,enriched,false,false);
          }
        } catch {
          if(id===ticket) draw(row,null,false,true);
        }
      },160);
    }
    function options() {
      const pageCount = Math.max(1,Math.ceil(matches.length/pageSize));
      page=Math.max(0,Math.min(pageCount-1,page));
      const slice = matches.slice(page*pageSize,(page+1)*pageSize);
      choice.replaceChildren(...slice.map(row=>h('option',{value:row.code},(row.name||row.code)+' '+row.code)));
      choice.disabled=!slice.length;
      pager.hidden=pageCount===1;
      prev.disabled=page===0;next.disabled=page+1===pageCount;
      note.textContent=matches.length?'匹配 '+matches.length.toLocaleString('zh-CN')+' 个'+(pageCount>1?' '+(page+1)+' / '+pageCount+' 页':''):'没有匹配的标的。';
      const row=slice.find(r=>r.code===selected[kind])||slice[0];
      if(row)choice.value=row.code;
      showAsset(row);
    }
    function filter() {
      const term=query.trim().toLowerCase();
      matches=term?assets.filter(r=>r.code.toLowerCase().includes(term)||(r.name||'').toLowerCase().includes(term)):assets;
      const preferred=selected[kind]||({index:'000300.SH',fund:'510300.SH',sector:'801080.SI'})[kind];
      const at=matches.findIndex(r=>r.code===preferred);
      if(at>=0){page=Math.floor(at/pageSize);selected[kind]=preferred;}
      options();
    }
    async function load() {
      for(const b of filters.children)b.setAttribute('aria-pressed',String(b.id==='fundamental-kind-'+kind));
      const which=kind, url=kind==='fund'?'/data/fund-valuations/catalog.json':'/data/valuation-history/catalog.json';
      clearTimeout(lookupTimer);++ticket;assets=[];matches=[];choice.replaceChildren();choice.disabled=true;pager.hidden=true;
      result.replaceChildren();note.textContent='正在读取'+kinds[kind]+'目录…';
      try {
        const packet=await api.read(url);
        if(kind!==which||!host.open)return;
        if(!Array.isArray(packet.items))throw Error();
        if(catalog.get(which)?.packet!==packet)
          catalog.set(which,{packet,rows:packet.items.filter(r=>r.kind===which&&typeof r.code==='string')});
        assets=catalog.get(which).rows;filter();
      } catch {
        if(kind===which&&host.open) note.replaceChildren('目录暂未取到。 ',h('button',{type:'button',onClick:load},'重试'));
      }
    }
    host.append(legend,h('div',{class:'fundamental-explorer-controls'},filters,search,choice,pager),note,result);
    host.addEventListener('toggle',()=>{if(host.open)load();else{clearTimeout(lookupTimer);++ticket;}});
    return host;
  }

  function scopeHeader(title, scope, onScope, h) {
    return h('header',{class:'fundamental-scope-head'},h('h3',{id:'fundamentals-title',class:'panel-title'},title),
      h('div',{class:'fundamental-periods',role:'group','aria-label':'成交与估值范围'},
        [['index','所选指数'],['market','A 股全市场']].map(([value,label])=>h('button',{
          id:'fundamental-scope-'+value,type:'button','data-overview-focus':true,
          'aria-pressed':String(value===scope),onClick:()=>onScope(value)},label))));
  }

  function render(packet, failed, h, s, onScope, pulse=null) {
    if (cache && cache.packet===packet && cache.failed===failed && cache.end===pulse?.end) {
      cache.paint(pulse);
      return cache.node;
    }
    const section = h('section',{id:'market-fundamentals',class:'panel fundamentals-panel','aria-labelledby':'fundamentals-title'},
      scopeHeader('A 股成交、融资与估值','market',onScope,h));
    const ticker=window.GuanlanMarketPulse.bind(section,h,()=>groups[1][1].includes(view.key));
    cache = {packet,failed,node:section,paint:ticker.paint,end:pulse?.end};
    if (!packet) {
      cache.paint(pulse);
      section.append(h('p',{class:'fundamental-empty',role:'status'},failed?'市场指标暂未取到，稍后自动重试。':'正在读取市场指标…'));
      section.append(assetExplorer(h));
      return section;
    }
    const heading = h('h4',{}), graphic = h('div',{id:'fundamental-graphic'});
    const method = h('p',{class:'fundamental-method-text'});
    function choose(key) {
      if(!view.explicitPeriod){
        const covered=packet.history.filter(row=>Number.isFinite(row[key])).length;
        view.period=covered>160?'3y':covered>=40?60:20;
      }
      view.key=key;
      update();
    }
    const groupButtons=groups.map(([label,keys],i)=>h('button',{
      id:'fundamental-group-'+i,type:'button','data-overview-focus':true,'aria-controls':'fundamental-measures',
      onClick:()=>{if(!keys.includes(view.key))choose(keys[0]);}},label));
    const metricButtons = metrics.map(m=>{
      const volume = m.key==='trading_volume';
      const volumeRow = volume ? latestVolume(packet) : null;
      const row = volume ? volumeRow : packet.history.findLast(r=>valueOf(r,m)!==null);
      const latest = row && {date:row.date,value:row[m.key]};
      const tail=packet.history.at(-1);
      const pending=m.key==='financing_balance'&&tail?.date>(latest?.date||'')&&missingReason(tail,m.key);
      const select = h('button',{id:'fundamental-'+m.key,class:'fundamental-metric',type:'button',title:volumeRow?.volume_basis,
        'aria-controls':'fundamental-graphic','data-overview-focus':true,onClick:()=>choose(m.key)},
        h('span',{class:'fundamental-label'},m.label),h('strong',{},latest?number(latest.value,m):'—',
          latest?h('small',{},m.unit):null),
        latest?h('time',{datetime:latest.date},volume||m.key.startsWith('financing_')?h('span',{class:'fundamental-close-label'},volume?'最近收盘 ':'披露值 '):null,latest.date):h('span',{},volume?'暂无沪深同日收盘量':'暂无数据'),
        volumeRow?h('span',{class:'fundamental-volume-split'},exchangeVolumes(volumeRow,m)):
        pending?h('span',{class:'fundamental-pending',title:pending,'aria-label':tail.date+' '+pending},
          tail.date.slice(5)+' '+(disclosedBalances(tail)?'已披露 '+tail.exchanges.length+'/3':pending)):null);
      ticker.track(select,m,latest?.date);
      return select;
    });
    ticker.paint(pulse);
    const rangeButtons = periods.map(([n,label])=>h('button',{id:'fundamental-range-'+n,type:'button','data-overview-focus':true,
      'aria-controls':'fundamental-graphic',onClick:()=>{view.explicitPeriod=true;view.period=n;update();}},label));
    function update() {
      const m = metrics.find(entry=>entry.key===view.key);
      const group=groups.find(([,keys])=>keys.includes(m.key));
      groupButtons.forEach((button,i)=>button.setAttribute('aria-pressed',String(groups[i]===group)));
      metrics.forEach((entry,i)=>{
        metricButtons[i].hidden=!group[1].includes(entry.key);
        metricButtons[i].setAttribute('aria-pressed',String(entry===m));
      });
      periods.forEach(([n],i)=>rangeButtons[i].setAttribute('aria-pressed',String(view.period===n)));
      ticker.paint();
      heading.textContent = m.label+'历史走势';
      method.textContent = (packet.methodology[m.key]||'')+' 均线取图中连续同口径交易日的算术平均，遇缺报重新累计。区间分位为从图中起点至光标日、不高于该读数的同口径样本占比，含当日，至少 5 个样本。';
      graphic.replaceChildren(chart(periodRows(ticker.history(packet.history,m.key),view.period),m,h,s));
    }
    const fullRange=window.GuanlanCycles?.button(()=>({
      kind:'market',code:'CN',name:'A 股成交、融资与估值',metric:view.key.replace('trading_','individual_'),
      alternate:view.key,
      requestedLabel:metrics.find(m=>m.key===view.key)?.label,
      metrics:metrics.map(m=>({key:m.key.replace('trading_','individual_'),label:m.label+(m.key.startsWith('trading_')?' 逐股合计':''),basis:packet.methodology[m.key],
        unit:m.key==='trading_volume'?'股':m.scale?'元':m.unit,
        points:packet.history.filter(r=>m.key!=='trading_volume'||String(r.volume_basis||'').startsWith('逐股')).map(r=>({date:r.date,value:r[m.key]}))}))
    }),'2015 至今');
    section.append(h('div',{class:'fundamental-groups',role:'group','aria-label':'指标分类'},groupButtons),
      h('div',{class:'fundamental-strip',id:'fundamental-measures',role:'group','aria-label':'选择市场指标'},metricButtons),
      h('div',{class:'fundamental-chart-head'},heading,fullRange,h('div',{class:'fundamental-periods',role:'group','aria-label':'历史区间'},rangeButtons)),
      graphic,assetExplorer(h),h('footer',{class:'fundamental-footer'},
        h('details',{'data-reader-key':'fundamental-method'},h('summary',{},'统计口径'),ticker.method,method),
        h('nav',{'aria-label':'逐标的估值'},h('span',{},'查看估值'),
          h('a',{href:'/?kind=index&metric=pe_ttm#valuations'},'指数'),
          h('a',{href:'/?kind=sector&metric=sample_pe_ttm#valuations'},'板块'),
          h('a',{href:'/?kind=fund&metric=holding_pe_ttm#valuations'},'基金'))));
    update();
    return section;
  }

  const indexFields = [
    {key:'volume',label:'成交量',liquidity:true}, {key:'amount',label:'成交额',liquidity:true},
    {key:'financing_balance',label:'融资余额'}, {key:'financing_pct',label:'融资余额占总市值'},
    {key:'pe',label:'市盈率',keys:['issuer_pe_ttm','pe_ttm','pe']},
    {key:'dividend',label:'股息率',keys:['issuer_yield','disclosed_yield','weighted_dv_ttm','dv_ttm','sample_dv_ttm','partial_dv_ttm']},
    {key:'market_cap',label:'总市值'}
  ];
  const indexCache = new Map();
  const dateKey = value=>typeof value==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(value.slice(0,10));
  const indexValue = row=>Number.isFinite(row?.value)&&dateKey(row.as_of);

  function renderIndex(item, code, live, h, s, onScope) {
    const api=window.GuanlanValuations;
    if(!item || !api || !code){
      return h('section',{id:'market-fundamentals',class:'panel fundamentals-panel','aria-labelledby':'fundamentals-title'},
        scopeHeader('指数成交、融资与估值','index',onScope,h),h('p',{class:'fundamental-empty',role:'status'},'等待指数数据…'));
    }
    let entry=indexCache.get(code);
    if(!entry){
      const node=h('section',{id:'market-fundamentals',class:'panel fundamentals-panel','aria-labelledby':'fundamentals-title',
        'data-index-code':code});
      const header=scopeHeader(item.name+' 成交、融资与估值','index',onScope,h);
      const strip=h('div',{class:'fundamental-strip fundamental-index-strip',role:'group','aria-label':'选择指数指标'});
      const heading=h('h4',{}), graphic=h('div',{id:'fundamental-index-graphic'});
      const ranges=h('div',{class:'fundamental-periods',role:'group','aria-label':'指数指标历史区间'});
      const method=h('p',{class:'fundamental-method-text'});
      entry={node,detail:null,status:'loading',next:0,key:null,period:0,live:{},liveSignature:'',paint};
      const buttons=indexFields.map(field=>h('button',{id:'fundamental-index-'+field.key,type:'button',class:'fundamental-metric',
        'data-overview-focus':true,'aria-controls':graphic.id,onClick:()=>{entry.key=field.key;paint();}}));
      const periodsForIndex=periods;
      const rangeButtons=periodsForIndex.map(([value,label])=>h('button',{id:'fundamental-index-range-'+value,type:'button',
        'data-overview-focus':true,onClick:()=>{entry.period=value;paint();}},label));
      strip.append(...buttons);
      ranges.append(...rangeButtons);
      const historyTools=window.GuanlanCycles?.button(()=>{
        const field=indexFields.find(x=>x.key===entry.active)||indexFields[0],selected=readings(field);
        return {kind:'index',code,name:item.name,requestedLabel:field.label,
          metric:selected?.key||field.keys?.[0]||field.key,equivalents:field.keys,
          metrics:[...entry.detail?.metrics||[],...Object.entries(entry.detail?.liquidity||{}).map(([key,m])=>({...m,key}))]};
      },'2015 至今');
      node.append(header,strip,h('div',{class:'fundamental-chart-head'},heading,historyTools,ranges),graphic,method);
      indexCache.set(code,entry);

      function readings(field){
        if(field.liquidity){
          const closed=entry.detail?.liquidity?.[field.key], observed=entry.live[field.key];
          if(!indexValue(observed)||(indexValue(closed)&&observed.as_of.slice(0,10)<=closed.as_of.slice(0,10)))return closed;
          return closed?.unit===observed.unit?{...observed,points:closed.points}:observed;
        }
        const candidates=(field.keys||[field.key]).map(key=>entry.detail?.metrics.find(row=>row.key===key)).filter(Boolean);
        const latest=candidates.filter(indexValue).sort((a,b)=>b.as_of.localeCompare(a.as_of)||
          Number(!!a.estimated)-Number(!!b.estimated));
        return latest[0]||candidates.find(row=>row.points?.length)||null;
      }

      function paint(){
        const rows=indexFields.map(readings);
        const pe=rows[indexFields.findIndex(field=>field.key==='pe')];
        const activeKey=entry.key||(pe?'pe':indexFields[rows.findIndex(indexValue)]?.key)||'pe';
        entry.active=activeKey;
        for(const [index,field] of indexFields.entries()){
          const row=rows[index], button=buttons[index];
          button.setAttribute('aria-pressed',String(field.key===activeKey));
          button.title=row?.basis||'';
          const [digits,unit]=(indexValue(row)?api.fmt(row.value,row.unit,row.key):'—').split(/ (.+)/);
          button.replaceChildren(h('span',{class:'fundamental-label'},field.liquidity?field.label:row?.label||field.label),
            h('strong',{class:digits.length>8?'long-number':''},digits,unit?h('small',{},' '+unit):''),
            indexValue(row)?h('time',{datetime:row.as_of},row.as_of.length>10?(row.basis||'快照')+' '+row.as_of.slice(0,16).replace('T',' '):row.as_of+(row.estimated?' 估算':'')):
              h('span',{},entry.status==='loading'?'读取中':'暂不可用'));
        }
        const at=indexFields.findIndex(field=>field.key===activeKey), row=rows[at], field=indexFields[at];
        const plotted=window.GuanlanCycles?.plotPoints?.(row)||row?.points||[];
        const points=new Map(plotted.filter(p=>dateKey(p?.date)&&Number.isFinite(p.value))
          .map(p=>[p.date.slice(0,10),p]));
        if(indexValue(row))points.set(row.as_of.slice(0,10),{...points.get(row.as_of.slice(0,10)),value:row.value});
        const history=Array.from(points,([date,p])=>({date,value:p.value,origin:p.origin,
          snapshot:p.sourceNote||p.origin})).sort((a,b)=>a.date.localeCompare(b.date));
        if(history.length&&row?.as_of?.length>10)history.at(-1).snapshot=row.basis||'快照';
        heading.textContent=(field.liquidity?field.label:row?.label||field.label)+'走势';
        ranges.hidden=history.length<2;
        if(history.length){
          const scale=['股','元','港元','美元'].includes(row.unit)&&Math.abs(history.at(-1).value)>=1e8?1e8:1;
          const metric={key:'value',label:heading.textContent.slice(0,-2),digits:field.key==='dividend'?4:2,scale,unit:(scale===1?'':'亿')+(row.unit||'')};
          periodsForIndex.forEach(([value],i)=>rangeButtons[i].setAttribute('aria-pressed',String(value===entry.period)));
          graphic.replaceChildren(chart(periodRows(history,entry.period),metric,h,s,{cursorId:'fundamental-index-cursor',index:true}));
        }else{
          graphic.replaceChildren(h('p',{class:'fundamental-empty',role:'status'},entry.status==='loading'?'正在读取指数数据…':'暂不可用'));
        }
        method.textContent=row?.basis||'';
        method.hidden=!method.textContent;
      }
    }
    const signature=JSON.stringify(live);
    if(signature!==entry.liveSignature){entry.live=live;entry.liveSignature=signature;entry.paint();}
    if(Date.now()>=entry.next){
      entry.next=Infinity;
      const extra=api.daily?.('index',code);
      api.detail('index',code).then(packet=>{
        if(packet?.kind!=='index'||packet.code!==code||!Array.isArray(packet.metrics))throw Error();
        const first=!entry.detail;
        entry.status='ready';entry.next=Date.now()+180000;
        if(first){entry.detail=packet;entry.paint();}
        const load=entry.request=packet;
        Promise.resolve(extra).then(daily=>{
          if(entry.request!==load)return;
          entry.detail=daily&&window.GuanlanCycles?.withDaily?window.GuanlanCycles.withDaily(packet,daily):packet;
          if(!first||entry.detail!==packet)entry.paint();
        }).catch(()=>{if(entry.request===load){entry.detail=packet;entry.paint();}});
      }).catch(()=>{
        entry.status='unavailable';entry.next=Date.now()+20000;entry.paint();
      });
    }
    return entry.node;
  }

  function validBonds(packet) {
    return packet.source==='chinabond' && typeof packet.as_of==='string'
      && Array.isArray(packet.tenors) && packet.tenors.length===bondTenors.length
      && bondTenors.every((tenor,i)=>packet.tenors[i]===tenor) && packet.years && Object.keys(packet.years).length>0
      && Object.entries(packet.years).every(([year,rows])=>/^\d{4}$/.test(year) && Array.isArray(rows) && rows.length>0
        && rows.every((row,i)=>row && /^\d{4}-\d{2}-\d{2}$/.test(row.date) && row.date.slice(0,4)===year
          && row.date<=packet.as_of && (!i||row.date>rows[i-1].date) && Array.isArray(row.rates)
          && row.rates.length===bondTenors.length && row.rates.some(Number.isFinite)
          && row.rates.every(rate=>rate===null||Number.isFinite(rate))))
      && packet.years[packet.as_of?.slice(0,4)]?.at(-1)?.date===packet.as_of;
  }

  function renderBonds(packet, failed, h, s) {
    if (bondCache && bondCache.packet===packet && bondCache.failed===failed) return bondCache.node;
    const title=h('h3',{id:'bond-yields-title',class:'panel-title'},'中债国债收益率');
    const section=h('section',{id:'china-bond-yields',class:'panel fundamentals-panel bond-yields-panel',
      'aria-labelledby':'bond-yields-title'},title);
    bondCache={packet,failed,node:section};
    if (!packet) {
      section.append(h('p',{class:'fundamental-empty',role:'status'},failed?'中债数据暂未取到，稍后自动重试。':'正在读取中债数据…'));
      return section;
    }
    const years=Object.keys(packet.years).sort().reverse();
    const strip=h('div',{class:'fundamental-strip bond-yield-strip',role:'group','aria-label':'选择国债期限'});
    const heading=h('h4',{}), graphic=h('div',{id:'bond-yield-graphic'});
    const yearSelect=h('select',{id:'bond-yield-year','data-overview-focus':true,
      'aria-controls':'bond-yield-graphic',onChange:event=>{bondView.year=event.target.value;update();}},
      years.map(year=>h('option',{value:year},year+' 年')));
    function update() {
      const year=years.includes(bondView.year)?bondView.year:years[0];
      yearSelect.value=year;
      const rows=packet.years[year];
      const selection=strip.childElementCount ? strip.children : bondTenors.map((tenor,i)=>h('button',{
        id:'bond-tenor-'+i,type:'button',class:'fundamental-metric','data-overview-focus':true,
        'aria-controls':'bond-yield-graphic',onClick:()=>{bondView.tenor=i;update();}}));
      bondTenors.forEach((tenor,i)=>{
        const recent=rows.findLast(row=>Number.isFinite(row.rates[i]));
        const button=selection[i];
        button.setAttribute('aria-pressed',String(i===bondView.tenor));
        button.replaceChildren(h('span',{class:'fundamental-label'},tenor+'期'),
          h('strong',{},recent?number(recent.rates[i],{digits:4}):'—',recent?h('small',{},'%'):null),
          recent?h('time',{datetime:recent.date},recent.date):h('span',{},'暂无数据'));
        if (!button.parentNode) strip.append(button);
      });
      const tenor=bondTenors[bondView.tenor];
      heading.textContent=year+' 年 '+tenor+'期收益率';
      graphic.replaceChildren(chart(rows.map(row=>({date:row.date,yield:row.rates[bondView.tenor]})),
        {key:'yield',label:tenor+'期国债收益率',unit:'%',digits:4},h,s,{cursorId:'bond-yield-cursor',bond:true}));
    }
    section.append(strip,h('div',{class:'fundamental-chart-head'},heading,
      h('div',{class:'cy-actions'},h('label',{class:'bond-year-select',for:'bond-yield-year'},'自然年',yearSelect),
        window.GuanlanCycles?.button(()=>({
          kind:'market',code:'CN',local:true,name:'中债国债收益率',metric:'yield'+bondView.tenor,
          metrics:bondTenors.map((tenor,i)=>({key:'yield'+i,label:tenor+'期国债收益率',unit:'%',basis:'人民币国债到期收益率，采用中债日终数据。',
            points:Object.values(packet.years).flat().map(row=>({date:row.date,value:row.rates[i]}))}))
        }),'2015 至今'))),graphic,
      h('footer',{class:'fundamental-footer'},h('span',{},'人民币国债到期收益率 官方日终数据'),
        h('a',{href:'https://yield.chinabond.com.cn/cbweb-cbrc-web/cbrc/showCbrc',target:'_blank',rel:'noopener noreferrer'},'中债官方数据 ↗')));
    update();
    return section;
  }

  // One market snapshot per feed revision. No component can lend a date or
  // a denominator to another. Estimates are excluded from historical ranks.
  let glanceCache;
  function glanceSeries(packet,pulse,bonds,prior,reading){
    const inputs=[packet,pulse?.row,pulse?.status,bonds,prior,reading];
    if(glanceCache&&inputs.every((v,i)=>v===glanceCache.inputs[i]))return glanceCache.result;
    const rows=packet?.history||[];
    const result={};
    function series(metric,history){
      const key=metric.key;
      const end=history.findLastIndex(row=>validReading(row,key));
      if(end<0)return;
      const last=history[end],value=last[key];
      const period=periodRows(history.slice(0,end+1),'3y');
      const same=period.filter(r=>!r.snapshot&&!r._snapshots?.[key]&&validReading(r,key)&&
        (key!=='trading_amount'||Boolean(last.amount_basis&&r.amount_basis===last.amount_basis)));
      const settled=!last.snapshot&&!last._snapshots?.[key];
      let rank=same.length>=5&&settled?100*same.filter(r=>r[key]<=value).length/same.length:null;
      let n=same.length,from=same[0]?.date;
      if(key==='pe_ttm'){
        // The market signal checks the trading calendar, methodology and
        // exchange coverage. Never substitute a short chart-window rank.
        const signal=reading?.signals?.find(r=>r.id==='valuation'&&r.date===last.date&&r.pe_ttm===value);
        const sample=signal?.history;
        rank=null;
        if(settled&&sample?.through===last.date&&sample.from>=from&&sample.from<=last.date&&
           Number.isInteger(sample.total_days)&&sample.total_days>=700&&Number.isInteger(sample.valid_days)&&
           sample.valid_days>=.8*sample.total_days&&sample.valid_days<=Math.min(n,sample.total_days)&&
           Number.isFinite(sample.percentile)&&sample.percentile>=0&&sample.percentile<=100){
          rank=sample.percentile;n=sample.valid_days;from=sample.from;
        }
      }
      result[key]={metric,last,value,rank,n,from,
        plot:(h,s)=>chart(period,metric,h,s,{index:true,cursorId:'glance-curve'})};
    }
    for(const key of ['trading_amount','advancing_pct','pe_ttm']){
      series(metrics.find(m=>m.key===key),window.GuanlanMarketPulse.timeline(rows,key,pulse));
    }
    const money=v=>number(v,{scale:1e12,digits:3})+' 万亿元';
    const margin=rows.map((row,i)=>{
      const prev=rows[i-1],date=row.date;
      if(!prev||!validReading(row,'financing_balance')||!validReading(prev,'financing_balance')||
         (prior&&date>='2026-01-01'&&prior(date)!==prev.date))return {date};
      return {date,margin_change:row.financing_balance-prev.financing_balance,
        comparison:prev.date+' '+money(prev.financing_balance)+' → '+money(row.financing_balance)};
    });
    series({key:'margin_change',label:'融资余额日增减',unit:'亿元',scale:1e8,digits:2},margin.slice(1));
    const yields=new Map(Object.values(bonds?.years||{}).flat().map(r=>[r.date,r.rates[4]]));
    const paired=rows.map(r=>{
      const date=r.date,bond=yields.get(date),div=r.dividend_yield;
      if(!Number.isFinite(bond)||!validReading(r,'dividend_yield')||r._snapshots?.dividend_yield)return {date};
      return {date,spread:div-bond,div,bond,comparison:'全 A 股息率 '+div.toFixed(2)+'% 10 年国债 '+bond.toFixed(2)+'%'};
    });
    series({key:'spread',label:'股息率与十年国债之差',unit:'个百分点',digits:2},paired);
    glanceCache={inputs,result};
    return result;
  }
  let etfMovesCache;
  function renderEtf(packet){
   if(!packet)return panel('ETF 份额异动',null,h('p',{class:'inline-note'},'等待读取 ETF 份额披露。'));
   if(etfMovesCache?.packet===packet)return etfMovesCache.node;
   const signedShares=value=>{
    const magnitude=Math.abs(value),scale=magnitude>=1e8?1e8:1e4;
    return (value>0?'+':value<0?'−':'')+num(magnitude/scale,2)+(scale===1e8?' 亿份':' 万份');
   };
   function list(rows){
    return h('ul',{class:'etf-move-list'},rows.map(row=>h('li',{},
     h('a',{href:'/?code='+encodeURIComponent(row.code)+'#funds',title:row.name},h('strong',{},row.name),h('small',{},row.code)),
     h('div',{class:'etf-move-values'},h('b',{class:sign(row.delta_shares)},signedShares(row.delta_shares)),
      h('small',{},pct(row.delta_pct))),
     h('div',{class:'etf-move-values'},finite(row.estimated_net_amount)&&finite(row.nav)&&row.nav>0&&
      Math.abs(row.estimated_net_amount-row.nav*row.delta_shares)<.02
      ?[(row.estimated_net_amount>0?'+':'')+num(row.estimated_net_amount/1e8)+' 亿元',h('small',{},'净值 '+num(row.nav,4))]:'暂无净值'))));
   }
   function side(key,title){
    const rows=packet[key],size=5;
    return h('section',{class:'etf-move-side','aria-label':title},
     h('h4',{},title,h('small',{},rows.length+' 只')),
     rows.length?h('div',{class:'etf-columns-head'},h('span',{},'基金'),h('span',{},'份额增减'),h('span',{},'按净值折算')):null,
     rows.length?list(rows.slice(0,size)):h('p',{class:'inline-note'},'本期无达标 ETF。'),
     rows.length>size?h('details',{'data-reader-key':'etf-'+key+'-'+packet.as_of,onToggle:e=>{
      const d=e.currentTarget;if(d.open&&d.childElementCount===1)d.append(list(rows.slice(size)));
     }},h('summary',{},'其余 '+(rows.length-size)+' 只')):null);
   }
   const {compared,eligible}=packet.coverage;
   const rules=h('details',{'data-reader-key':'etf-move-method',class:'etf-move-method'},
    h('summary',{},'筛选口径'),h('p',{},(typeof packet.threshold==='string'?packet.threshold:packet.threshold?.description)||'按相邻交易日已披露份额的增减幅度筛选。',
     ' 同方向按份额变化绝对值排序。宽基统计另按跟踪指数筛选，排除增强型、缺失净值和涉及折算的产品，包含未达异动门槛的基金。无法从份额识别投资者身份。'));
   const body=h('div',{class:'etf-moves-body'},window.GuanlanCompass?.broadEtf?.(packet,h,sign),
    h('div',{class:'etf-cash-note'},h('span',{},'折算金额 = 份额变化 × 当日单位净值，含实物申赎'),h('span',{},'现金净流入 ',h('b',{},'暂无披露'))),
    h('div',{class:'etf-moves-columns'},side('increases','份额增加'),side('decreases','份额减少')),rules);
   const node=panel('ETF 份额异动',packet.previous_date+' → '+packet.as_of+' 两日可比 '+compared+' / '+eligible+' 只',body,null,'etf-moves');
   etfMovesCache={packet,node};
   return node;
  }
  window.GuanlanFundamentals = {valid,render,renderEtf,renderIndex,latestVolume,validBonds,renderBonds,glanceSeries,metrics,periodRows,chart};
  window.dispatchEvent(new Event('guanlan:fundamentals-ready'));
})();
