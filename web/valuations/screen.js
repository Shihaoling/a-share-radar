'use strict';
(() => {
  const V=window.GuanlanValuations, $=id=>document.getElementById('vd-'+id);
  const kinds={sector:'板块',index:'指数',stock:'股票',fund:'基金'};
  const keys={sector:['pe','pb','sample_pe_ttm','sample_pb','sample_dv_ttm','member_market_cap','market_cap'],
    index:['pe_ttm','pe','weighted_dv_ttm','disclosed_yield','sample_dv_ttm','pb','market_cap'],stock:['pe_ttm','pb','ps_ttm','dv_ttm','market_cap'],
    fund:['premium_pct','holding_pe_ttm','holding_dv_ttm','benchmark_pe_ttm','benchmark_disclosed_yield','benchmark_dv_ttm','benchmark_pe','benchmark_sample_pe_ttm','holding_pb','benchmark_pb']};
  const isYield=k=>k.endsWith('dv_ttm')||k.endsWith('yield');
  const unit=k=>isYield(k)||['premium_pct','turnover_rate'].includes(k)?'%':k==='unit_nav'?'元':k.endsWith('market_cap')?'亿元':'倍';
  const names=V.labels, packets={},requests={};
  let kind='sector', page=0, bins=[], selectedBin=null;
  const size=25;
  const node=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  const industry=window.GuanlanIndustries;
  const boardGroups=new Map(),indexNames=new Map();
  let members;
  async function prepare(k,force){
    if(!industry)return;
    try{
      if(k==='sector'&&(!boardGroups.size||force)){
        const meta=await V.read('/data/sector-catalog.json',force);
        for(const x of meta.items)if(['industry','theme'].includes(x.kind))boardGroups.set(x.code,x.kind);
      }
      if(k==='stock'&&!members)members=await industry.load();
      if(k==='index'&&(!indexNames.size||force)){
        const d=await V.read('/data/index-directory.json',force);
        for(const [code,name] of d.index)if(name)indexNames.set(code,name);
      }
    }catch{/* A missing classification never hides the underlying list. */}
  }
  function grouped(s){
    if(s.kind==='sector'&&industry)return industry.label(s.code,boardGroups.get(s.code),s.taxonomy==='交易所指数板块'?'交易所指数':s.taxonomy||'其他板块');
    return s.taxonomy || (s.kind==='fund'?(s.code.endsWith('.OF')?'场外公募':'场内基金'):kinds[s.kind]);
  }
  const swFilter=tax=>kind==='stock'&&members?.groups.get(tax);
  const matchesGroup=(s,tax)=>!tax||(swFilter(tax)?members.assets.get(s.code)?.id===tax:grouped(s)===tax);
  const titleFor=tax=>swFilter(tax)?.name||tax||kinds[kind];
  const sampleKey=tax=>tax==='申万一级'?'pe':'sample_pe_ttm';
  function option(text,value){const n=node('option',text);n.value=value;return n;}
  function unpack(k,p){
    if(p?.schema_version!==1)throw Error('screen schema');
    if(k==='index'){
      if(!Array.isArray(p.items)||!p.items.length||p.items.some(r=>r?.kind!==k||!r.code||!r.name||!r.metrics))throw Error('index screen');
      return p;
    }
    if(p.kind!==k||!Array.isArray(p.rows)||!p.rows.length)throw Error('screen rows');
    return {items:p.rows.map(([code,name,taxonomy,as_of,cells])=>{
      if(typeof code!=='string'||!code||!cells||typeof cells!=='object'||Array.isArray(cells))throw Error('screen row');
      const metrics=Object.create(null);
      for(const key of keys[k]){
        const c=cells[key];
        if(c===undefined)continue;
        if(!Array.isArray(c)||c.length<2||!Number.isFinite(c[0])||c[1]!==null&&!Number.isFinite(c[1]))throw Error('screen cell');
        metrics[key]={value:c[0],percentile:c[1],as_of:c[2]||as_of,cross_section_comparable:c[3]!==false};
      }
      return {kind:k,code,name,taxonomy,as_of,metrics};
    })};
  }
  function load(k,force){
    if(requests[k])return requests[k];
    const url='/data/'+(k==='fund'?'fund-screen':k+'-valuations')+'.json';
    const full='/data/'+(k==='fund'?'fund-valuations':'valuation-history')+'/catalog.json';
    requests[k]=V.read(url,force).then(p=>unpack(k,p)).catch(async error=>{
      if(window.GuanlanLeaving?.()||kind!==k)throw error;
      const p=await V.read(full,force);
      if(p?.schema_version!==1||!Array.isArray(p.items))throw Error('screen catalog');
      const items=p.items.filter(s=>s?.kind===k&&s.code&&s.metrics);
      if(!items.length)throw Error('empty screen');
      return {items};
    }).finally(()=>{delete requests[k];});
    return requests[k];
  }
  async function firstRead(k,initial,saved,force){
    const primary=k==='fund'?'premium_pct':k==='stock'?'pe_ttm':null;
    if(primary&&(!initial||initial===primary)&&!saved?.search&&!/\.SI$/.test(saved?.tax||'')&&(!packets[k]||packets[k].primary)){
      try{
        const p=await V.read('/data/'+k+'-primary.json',force);
        if(p.primary!==primary||!Array.isArray(p.groups)||!p.groups.length||p.groups.some(([name,total,options])=>
          typeof name!=='string'||!name||!Number.isSafeInteger(total)||total<1||
          !Array.isArray(options)||options.some(key=>typeof key!=='string')))throw Error('coverage');
        const preview=unpack(k,p), counts=new Map(p.groups.map(([name,n])=>[name,n]));
        if(counts.size!==p.groups.length||!p.groups.some(group=>group[2].includes(primary)))throw Error('metric');
        for(const s of preview.items){
          const name=grouped(s),left=counts.get(name);
          if(!s.metrics[primary]||!left)throw Error('inconsistent screen');
          counts.set(name,left-1);
        }
        return {...preview,groups:p.groups,primary};
      }catch(error){
        if(window.GuanlanLeaving?.()||k!==kind)throw error;
      }
    }
    return load(k,force);
  }
  function range(id){return $(id).value===''?null:$(id).valueAsNumber;}
  function inRange(value,low,high){return (low===null||Number.isFinite(value)&&value>=low)&&(high===null||Number.isFinite(value)&&value<=high);}
  function clear(){searchTerm='';document.body.style.minHeight='';for(const id of ['lo','hi','plo','phi','search'])$(id).value='';$('tax').value='';selectedBin=null;page=0;}
  function setOptions(initial){
    const packet=packets[kind];
    const all=packet.items.filter(s=>s.kind===kind);
    const choices=packet.groups?packet.groups.map(group=>group[0]):Array.from(new Set(all.map(grouped)));
    const order=Object.values(industry?.labels||{});
    if(kind==='sector')choices.sort((a,b)=>(order.indexOf(a)+1||99)-(order.indexOf(b)+1||99));
    else choices.sort();
    $('tax').replaceChildren(option(kind==='sector'?'全部分类':'全部',''),...choices.map(s=>option(s,s)));
    if(kind==='sector'&&choices.includes('申万一级')&&(!initial||all.some(s=>grouped(s)==='申万一级'&&Number.isFinite(s.metrics?.[initial]?.value))))$('tax').value='申万一级';
    if(kind==='stock'&&members){
      const block=node('optgroup');block.label='A 股 · 申万一级';
      for(const {id,name} of [...members.groups.values()].sort((a,b)=>a.name.localeCompare(b.name,'zh-CN')))block.append(option(name,id));
      $('tax').append(block);
    }
    metricOptions(all);
    const summary=$('sectors');summary.replaceChildren();summary.hidden=kind!=='sector';
    if(kind!=='sector')return;
    for(const tax of ['申万一级','同花顺行业','交易所行业指数']){
      const group=all.filter(s=>grouped(s)===tax);
      if(!group.length)continue;
      const key=sampleKey(tax);
      const vs=group.filter(s=>s.metrics?.[key]?.cross_section_comparable!==false).map(s=>s.metrics?.[key]?.value).filter(Number.isFinite).sort((a,b)=>a-b);
      if(!vs.length)continue;
      const i=Math.floor(vs.length/2),median=vs.length%2?vs[i]:(vs[i]+vs[i-1])/2;
      const b=node('button');b.type='button';
      b.append(node('strong',tax),node('b',V.fmt(median,'倍')),node('small',(names[key]||key)+'中位数 · '+vs.length+'/'+group.length+' 个'));
      b.dataset.tax=tax;b.dataset.key=key;
      b.onclick=()=>{clear();$('tax').value=tax;metricOptions(all,key);render();};
      summary.append(b);
    }
  }
  function metricOptions(all,prior){
    const tax=$('tax').value, known=new Set();
    const groups=packets[kind].groups;
    if(groups){
      for(const [name,,options]of groups)if(!tax||tax===name||swFilter(tax)&&name==='A股')for(const option of options)known.add(option);
    }else for(const s of all){
      if(s.kind!==kind||!matchesGroup(s,tax))continue;
      for(const [key,m] of Object.entries(s.metrics||{}))if(Number.isFinite(m.value)&&m.cross_section_comparable!==false)known.add(key);
    }
    const options=keys[kind].filter(k=>known.has(k));
    $('metric').replaceChildren(...options.map(k=>option(names[k]||k,k)));
    if(options.includes(prior))$('metric').value=prior;
    else if(prior){for(const id of ['lo','hi'])$(id).value='';}
  }
  function chart(rows,key){
    const values=rows.map(r=>r.m.value).sort((a,b)=>a-b), n=values.length;
    const tax=titleFor($('tax').value);$('chart-title').textContent=tax+' · '+(names[key]||'估值')+'分布';
    $('scope').textContent=n?n.toLocaleString()+' 个有效值':'';
    $('chart').replaceChildren();bins=[];
    let note=n?'点击柱形可查看该区间的标的。':'当前条件下没有可绘制的样本。';
    if(key==='unit_nav')note+=' 单位净值用于观察份额价值，历史分位只反映净值水平。';
    $('history-label').textContent=kind==='index'?'月末分位':'历史分位';
    if(kind==='index')note+=' 筛选表按此前最多 13 个月的月末样本计算分位。';
    $('chart-note').textContent=note;
    if(!n)return;
    const thresholds=key.includes('pe')&&key!=='premium_pct'?[10,15,20,30,50,80]:
      key.includes('pb')?[.5,1,2,3,5,10]:key==='premium_pct'?[-3,-1,-.2,.2,1,3]:
      isYield(key)?[.5,1,2,3,5,8]:key==='unit_nav'?[.5,1,1.5,2,3,5]:
      key.includes('market_cap')?[100,500,1000,5000,10000,50000]:[.5,1,2,4,8,16];
    const cuts=thresholds.filter(x=>x>=values[0]&&x<values[n-1]);
    const mid=Math.floor(n/2),median=n%2?values[mid]:(values[mid-1]+values[mid])/2;
    $('scope').textContent=n.toLocaleString()+' 个有效值 · 中位数 '+V.fmt(median,unit(key),key);
    let low=-Infinity;
    for(const high of [...cuts,Infinity]){bins.push({low,high,count:0});low=high;}
    for(const v of values)bins.find(b=>v<=b.high).count++;
    const max=Math.max(...bins.map(b=>b.count));
    for(const [i,b] of bins.entries()){
      const end=x=>V.fmt(x);
      const label=bins.length===1?'全部':!Number.isFinite(b.low)?'≤ '+end(b.high):!Number.isFinite(b.high)?'> '+end(b.low):end(b.low)+'–'+end(b.high);
      const btn=node('button');btn.className='vd-bin';btn.type='button';btn.title=label+'，共 '+b.count+' 个';
      btn.setAttribute('aria-label',btn.title);btn.setAttribute('aria-pressed',String(i===selectedBin));
      const bar=node('i');bar.style.height=Math.round(70*b.count/max)+'px';
      btn.append(node('span',b.count),bar,node('small',label));
      btn.onclick=()=>{selectedBin=selectedBin===i?null:i;page=0;render();};$('chart').append(btn);
    }
  }
  function render(){
    const packet=packets[kind];if(!packet||selecting)return;
    const key=$('metric').value, term=searchTerm.trim().toLowerCase(), tax=$('tax').value;
    if(kind==='sector')for(const b of $('sectors').children)b.setAttribute('aria-pressed',String(b.dataset.tax===tax&&b.dataset.key===key));
    if(packet.primary&&(term||swFilter(tax)||key&&key!==packet.primary)){expand();return;}
    const lo=range('lo'),hi=range('hi'),plo=range('plo'),phi=range('phi');
    const invalid=(lo!==null&&hi!==null&&lo>hi)||(plo!==null&&phi!==null&&plo>phi)||[plo,phi].some(x=>x!==null&&(x<0||x>100));
    const list=packet.items.filter(s=>s.kind===kind&&matchesGroup(s,tax)&&(!term||(s.name+' '+s.code).toLowerCase().includes(term)));
    const rows=[];
    for(const s of list){const m=s.metrics?.[key];if(!invalid&&m?.cross_section_comparable!==false&&Number.isFinite(m?.value)&&inRange(m.value,lo,hi)&&inRange(m.percentile,plo,phi))rows.push({s,m});}
    chart(rows,key);
    if(!bins[selectedBin])selectedBin=null;
    const available=list.filter(s=>Number.isFinite(s.metrics?.[key]?.value)).length;
    const total=packet.groups?packet.groups.reduce((n,[label,count])=>n+(!tax||tax===label?count:0),0):list.length;
    $('chart-note').textContent+=' 当前分类有 '+available.toLocaleString()+' / '+total.toLocaleString()+' 个标的披露此指标。';
    const bin=bins[selectedBin], matched=bin?rows.filter(r=>r.m.value>bin.low&&r.m.value<=bin.high):rows;
    const sort=$('sort').value;
    matched.sort((a,b)=>sort==='pct'?((a.m.percentile??Infinity)-(b.m.percentile??Infinity)||a.m.value-b.m.value):sort==='high'?b.m.value-a.m.value:a.m.value-b.m.value);
    const pages=Math.max(1,Math.ceil(matched.length/size));page=Math.max(0,Math.min(page,pages-1));
    $('count').textContent=invalid?'请检查上下限，历史分位范围为 0–100%':'筛选结果 · '+matched.length.toLocaleString()+' 个';
    $('value-title').textContent=names[key]||'当前值';$('rows').replaceChildren();
    for(const {s,m} of matched.slice(page*size,(page+1)*size)){
      const tr=node('tr'), identity=node('td'),link=node('a',s.name||s.code), fav=node('td');
      link.href=window.GuanlanFavorites.destination(s);identity.append(link,node('small',s.code),V.flowLine(kind,s.code));
      const star=window.GuanlanFavorites?.button(kind,s.code,s.name,{compact:true});if(star)fav.append(star);
      const rank=node('td',V.fmt(m.percentile,'%'));
      if(Number.isFinite(m.percentile)){const meter=node('meter');meter.min=0;meter.max=100;meter.value=m.percentile;meter.setAttribute('aria-label','历史分位');rank.append(meter);}
      const group=members&&kind==='stock'?members.assets.get(s.code):null;
      const category=node('td',grouped(s));
      if(group)category.append(node('small',group.name));
      tr.append(identity,category,node('td',V.fmt(m.value,unit(key),key)),rank,node('td',m.as_of||s.as_of||'—'),fav);$('rows').append(tr);
    }
    $('page').textContent=(page+1)+' / '+pages;$('prev').disabled=page<=0;$('next').disabled=page>=pages-1;
  }
  let selection=0,expanding=0,selecting=false;
  function filters(){
    const values={kind,metric:$('metric').value,bin:selectedBin,page};
    for(const id of fields)values[id]=id==='search'?searchTerm:$(id).value;
    return values;
  }
  function pending(){
    $('rows').replaceChildren();$('chart').replaceChildren();
    $('chart-title').textContent=kinds[kind]+'估值分布';$('scope').textContent='';
    $('chart-note').textContent='';$('count').textContent='正在读取'+kinds[kind]+'目录…';
    $('page').textContent='';$('prev').disabled=$('next').disabled=true;
  }
  function unavailable(action){
    const b=node('button','重试');b.type='button';b.onclick=action;
    $('count').replaceChildren(document.createTextNode('暂时无法读取目录　'),b);
  }
  // A primary screen has every value of its metric, including the tails.
  // Search or a different metric needs all names, even those without a value.
  async function expand(force=false){
    const token=selection,k=kind;
    if(window.scrollY&&!document.body.style.minHeight)document.body.style.minHeight='calc(100dvh + '+Math.ceil(window.scrollY)+'px)';
    pending();
    if(expanding===token)return;
    expanding=token;
    try{
      const full=await load(k,force);
      if(selection!==token)return;
      // The reader can change the query while the full list is on the wire.
      const latest=filters();
      packets[k]=full;
      setOptions();restore(latest);render();
    }catch{
      if(selection===token&&(searchTerm||swFilter($('tax').value)||$('metric').value!==packets[k]?.primary))unavailable(()=>expand(true));
    }finally{
      if(expanding===token)expanding=0;
      if(selection===token&&!searchTerm)document.body.style.minHeight='';
    }
  }
  const fields=['tax','lo','hi','plo','phi','search','sort'];
  function restore(s){
    if(!s)return;
    for(const id of fields){
      if(id==='search'&&composing)continue;
      const el=$(id),value=s[id];
      if(typeof value==='string'&&(!el.options||[...el.options].some(o=>o.value===value)))el.value=value;
    }
    metricOptions(packets[kind].items,s.metric);
    if(!composing)searchTerm=search.value;
    if(Number.isSafeInteger(s.page))page=s.page;
    if(Number.isSafeInteger(s.bin)&&s.metric===$('metric').value)selectedBin=s.bin;
  }
  async function choose(k,initialMetric,saved,force=false){
    const token=++selection;
    selecting=true;kind=k;clear();$('sectors').hidden=true;
    for(const b of $('tabs').children)b.setAttribute('aria-pressed',String(b.dataset.kind===k));
    pending();
    $('metric').replaceChildren();$('tax').replaceChildren();
    try{
      const [packet]=await Promise.all([firstRead(k,initialMetric,saved,force),prepare(k,force)]);
      if(token!==selection)return;
      if(k==='index'&&indexNames.size)packet.items=packet.items.map(s=>({...s,name:indexNames.get(s.code)||s.name}));
      selecting=false;packets[k]=packet;setOptions(initialMetric);
      if(initialMetric&&[...$('metric').options].some(o=>o.value===initialMetric))$('metric').value=initialMetric;
      if(!searchTerm)restore(saved);
      render();}
    catch{
      if(token!==selection)return;
      selecting=false;delete packets[k];
      unavailable(()=>choose(k,initialMetric,saved,true));
    }
  }
  for(const [k,title] of Object.entries(kinds)){
    const b=node('button',title);b.type='button';b.dataset.kind=k;
    b.onclick=()=>{if(k!==kind||!selecting&&!packets[k]&&!requests[k])choose(k);};$('tabs').append(b);
  }
  for(const id of ['metric','tax','lo','hi','plo','phi','sort'])$(id).addEventListener('input',e=>{if(e.isComposing)return;
    if(id==='tax'){
      const packet=packets[kind],tax=$('tax').value,key=$('metric').value;
      const chooseSample=kind==='sector'&&tax&&tax!=='申万一级';
      const prefer=chooseSample?({pe:'sample_pe_ttm',pb:'sample_pb',market_cap:'member_market_cap'})[key]:
       tax==='申万一级'?({sample_pe_ttm:'pe',sample_pb:'pb',member_market_cap:'market_cap'})[key]:null;
      if(packet)metricOptions(packet.items,prefer||key);
      if($('metric').value!==key)for(const f of ['lo','hi','plo','phi'])$(f).value='';
    }
    page=0;selectedBin=null;render();});
  const search=$('search');
  let searchTerm='',composing=false;
  function filterSearch(){
    if(searchTerm===search.value)return;
    searchTerm=search.value;
    if(searchTerm)document.body.style.minHeight='calc(100dvh + '+Math.ceil(window.scrollY)+'px)';
    page=0;selectedBin=null;render();
    if(!searchTerm)document.body.style.minHeight='';
  }
  search.addEventListener('compositionstart',()=>{composing=true;});
  search.addEventListener('compositionend',()=>{composing=false;filterSearch();});
  search.addEventListener('input',e=>{if(!composing&&!e.isComposing)filterSearch();});
  $('prev').onclick=()=>{page--;render();};$('next').onclick=()=>{page++;render();};
  $('reset').onclick=()=>{clear();if(packets[kind])setOptions();$('sort').selectedIndex=0;render();};
  window.GuanlanScreenContext=()=>{
    const indices=window.GuanlanIndexRanks?.context();
    if(indices)return indices;
    const chosen=bins[selectedBin];
    return {page:'valuations',asset_kind:kind,metric:$('metric').value,taxonomy:$('tax').value?titleFor($('tax').value):'',query:$('search').value.trim(),
      lo:range('lo'),hi:range('hi'),plo:range('plo'),phi:range('phi'),bin_min:chosen?.low,bin_max:chosen?.high,sort:$('sort').value};
  };
  const query=new URLSearchParams(location.search),initial=query.get('kind');
  // Keep filters on the existing history entry. No saved search in the URL,
  // persistent storage or a new tab.
  window.addEventListener('guanlan:save-view',event=>{
    if(!event.detail||!packets[kind])return;
    event.detail.valuation=filters();
  });
  const reading=window.GuanlanNavigation?.reading?.();
  const saved=reading?.route===location.pathname+location.search+location.hash&&reading.valuation;
  if(saved&&Object.hasOwn(kinds,saved.kind))choose(saved.kind,saved.metric,saved);
  else choose(Object.hasOwn(kinds,initial)?initial:'sector',query.get('metric'));
})();
