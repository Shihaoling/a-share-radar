/* The historical reader is optional. Keep its code and all cross-sections
   out of the initial quote, sector, and fund requests. */
(() => {
  'use strict';
  if (window.GuanlanCycles) return;
  let ready, opening;
  function asset(src, css=false, available=()=>window.GuanlanSeries) {
    return new Promise((resolve,reject)=>{
      if (css ? document.querySelector('link[data-cycles]')?.sheet : available()) return resolve();
      const node=document.createElement(css?'link':'script');
      if(css){ node.rel='stylesheet'; node.href=src; node.dataset.cycles=''; }
      else node.src=src;
      node.onload=resolve;
      node.onerror=()=>{node.remove();reject(new Error('history resources'));};
      document.head.append(node);
    });
  }
  function load() {
    return ready ||= Promise.all([asset('/cycle-charts.css?v=618be02a16effe2f',true),
      asset('/cycle-charts.js?v=0933d4a791a1416d')]).catch(e=>{ready=null;throw e;});
  }
  async function open(config,entry) {
    if(opening || !config?.kind || !config?.code)return;
    const label=entry?.textContent;
    const origin={url:location.href,x:scrollX,y:scrollY};
    opening=true;
    if(entry){entry.setAttribute('aria-busy','true');entry.textContent='载入中';}
    let failed=false;
    try {
      // On a cold comparison click the index and renderer can travel in
      // parallel. Later opens use the reader's own validated series cache.
      const warm=!window.GuanlanSeries&&config.compare&&config.kind==='index'&&
        /^(?:HSI|HKTECH|HKAH|SPX|IXIC|DJI|\d{6}\.(?:SH|SZ|BJ))$/.test(config.code);
      const initial=warm&&typeof AbortSignal.timeout==='function'?
        fetch('/data/cycles/index/'+config.code+'.json',{credentials:'omit',priority:'high',
          signal:AbortSignal.timeout(15000)}).catch(()=>null):null;
      await load();
      if(origin.url===location.href)window.GuanlanSeries.open({...config,origin},initial);
    } catch {
      failed=true;
    } finally {
      opening=false;
      if(entry){entry.removeAttribute('aria-busy');entry.textContent=failed?'重试历史':label;}
    }
  }
  let directory;
  async function find(query){
    directory ||= Promise.all([
      asset('/funds/names.js?v=0ceff2ae11765592',false,()=>window.GuanlanFundNames).catch(()=>{}),
      asset('/market-directory.js?v=9bc65fa1db63cecb',false,()=>window.GuanlanDirectory?.lookup)
    ]).catch(e=>{directory=null;throw e;});
    await directory;
    return window.GuanlanDirectory.lookup(query);
  }
  function button(spec,label='长周期',direct=false) {
    const b=document.createElement('button');
    b.type='button';b.className=direct?'benchmark-toggle cy-compare-direct':'cycle-launch';b.textContent=label;
    b.title='2015 年以来 · 自选日期和指标 · 支持双图比较';
    b.setAttribute('aria-haspopup','dialog');
    b.setAttribute('aria-label',direct?label:label+'，查看 2015 年以来的历史数据或双图比较');
    b.addEventListener('click',()=>open(typeof spec==='function'?spec():spec,b));
    return b;
  }
  // Merge exclusively in plots. Keep published values intact for rankings and analysis.
  function plotPoints(metric) {
    const points=metric?.points||[];
    if(!['pe','disclosed_yield'].includes(metric?.key)||!Array.isArray(metric.estimates))return points;
    const days=new Map();
    for(const row of metric.estimates){
      if(!Array.isArray(row)||row.length!==3)continue;
      const [date,value,anchor]=row;
      if(/^\d{4}-\d\d-\d\d$/.test(date)&&Number.isFinite(value)&&value>0&&anchor<date)
        days.set(date,{date,value,anchor,origin:'估算',estimated:true,sourceNote:'估算 · 基准 '+anchor});
    }
    for(const point of points){
      if(Number.isFinite(point.value))days.set(point.date,{...point,origin:'官方'});
      else if(!days.has(point.date))days.set(point.date,point);
    }
    return [...days.values()].sort((a,b)=>a.date.localeCompare(b.date));
  }
  let curves;
  function valuationReader(){
    return curves ||= asset('/daily-valuations.js?v=c85521e39c6e818b',false,()=>window.GuanlanCycles?.withDaily)
      .catch(e=>{curves=null;throw e;});
  }
  window.GuanlanCycles={button,open,find,plotPoints,valuationReader};
})();
