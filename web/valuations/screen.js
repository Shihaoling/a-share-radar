'use strict';
window.GuanlanMountScreen = host => {
  const V=window.GuanlanValuations, $=id=>host.querySelector('#vd-'+id);
  const kinds={sector:'板块',index:'指数',stock:'股票',fund:'基金'};
  const keys={sector:['pe','pb','sample_pe_ttm','sample_pb','sample_dv_ttm','member_market_cap','market_cap'],
    index:['pe_ttm','pe','weighted_dv_ttm','disclosed_yield','sample_dv_ttm','pb','market_cap'],stock:['pe_ttm','pb','ps_ttm','dv_ttm','market_cap'],
    fund:['premium_pct','money_annual_pct','holding_pe_ttm','holding_dv_ttm','benchmark_pe_ttm','benchmark_disclosed_yield','benchmark_dv_ttm','benchmark_pe','benchmark_sample_pe_ttm','holding_pb','benchmark_pb']};
  const isYield=k=>k.endsWith('dv_ttm')||k.endsWith('yield');
  const unit=k=>isYield(k)||['premium_pct','turnover_rate','money_annual_pct'].includes(k)?'%':k==='unit_nav'?'元':k.endsWith('market_cap')?'亿元':'倍';
  const names={...V.labels,money_annual_pct:'七日年化收益率',directory:'全部份额 · 披露资料'};
  const packets={},requests={};
  const basis=shares=>'每'+({100:'百',10000:'万',1000000:'百万'})[shares]+'份';
  const numberText=(v,k)=>k==='money_annual_pct'&&Number.isFinite(v)?v.toFixed(4)+' %':V.fmt(v,unit(k),k);
  const norms=s=>String(s||'').normalize('NFKC').toLowerCase().trim();
  const knownText=s=>s.search??=norms([s.name,s.code,s.manager,s.benchmark,s.family].filter(Boolean).join(' '));
  const categoryMenu=(items,tax,prior)=>{
    const current=packets[kind],categories=current.categories;
    const families=new Set();
    if(categories){
      for(const [market,names] of Object.entries(categories)){
        if((!tax||market===tax)&&Array.isArray(names))for(const n of names)if(n)families.add(n);
      }
    }else for(const s of items)if(s.family&&matchesGroup(s,tax))families.add(s.family);
    const menu=$('family');
    menu.replaceChildren(option('全部类别',''),...[...families].sort((a,b)=>a.localeCompare(b,'zh-CN')).map(n=>option(n,n)));
    menu.parentElement.hidden=!families.size;
    if(families.has(prior))menu.value=prior;
  };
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
    const funds=k==='fund'&&Array.isArray(p.labels)&&Array.isArray(p.facts)&&p.facts.length===p.rows.length;
    const text=i=>Number.isInteger(i)&&typeof p.labels[i]==='string'?p.labels[i]:'';
    return {categories:funds?p.categories:null,items:p.rows.map(([code,name,taxonomy,as_of,cells],i)=>{
      if(typeof code!=='string'||!code||!cells||typeof cells!=='object'||Array.isArray(cells))throw Error('screen row');
      const metrics=Object.create(null);
      for(const key of keys[k]){
        const c=cells[key];
        if(c===undefined)continue;
        if(!Array.isArray(c)||c.length<2||!Number.isFinite(c[0])||c[1]!==null&&!Number.isFinite(c[1]))throw Error('screen cell');
        metrics[key]={value:c[0],percentile:c[1],as_of:c[2]||as_of,cross_section_comparable:c[3]!==false};
      }
      const row={kind:k,code,name,taxonomy,as_of,metrics};
      if(funds&&Array.isArray(p.facts[i])){
        const [category,manager,benchmark,value,date,currency,flow,income]=p.facts[i];
        if(p.projected_flows===true){
          row.flow={};
          const field=Array.isArray(flow)&&text(flow[0]);
          if(['volume','amount','float_shares','net_assets'].includes(field)&&Number.isFinite(flow[1])&&text(flow[3])){
            row.flow[field]={value:flow[1],unit:text(flow[2]),as_of:text(flow[3])};
          }
        }
        if(Array.isArray(income)&&[100,10000,1000000].includes(income[0])&&Number.isFinite(income[1]))row.income=income;
        row.family=text(category);row.manager=text(manager);row.benchmark=text(benchmark);
        if(Number.isFinite(value)&&value>0)row.nav={value,as_of:date||as_of,unit:text(currency)};
      }
      return row;
    })};
  }
  function load(k,force){
    if(requests[k])return requests[k];
    if(!force&&packets[k]&&!packets[k].primary&&Date.now()<packets[k].until)return Promise.resolve(packets[k]);
    const url='/data/'+(k==='fund'?'fund-screen':k+'-valuations')+'.json';
    const full='/data/'+(k==='fund'?'fund-valuations':'valuation-history')+'/catalog.json';
    requests[k]=V.read(url,force).then(p=>unpack(k,p)).catch(async error=>{
      if(window.GuanlanLeaving?.()||!host.isConnected||kind!==k)throw error;
      const p=await V.read(full,force);
      if(p?.schema_version!==1||!Array.isArray(p.items))throw Error('screen catalog');
      const items=p.items.filter(s=>s?.kind===k&&s.code&&s.metrics);
      if(!items.length)throw Error('empty screen');
      return {items};
    }).then(result=>{result.until=Date.now()+180000;return result;}).finally(()=>{delete requests[k];});
    return requests[k];
  }
  const quickMetric=key=>key==='money_annual_pct'||key?.startsWith('benchmark_');
  function projection(k,key,saved){
    if(saved?.search||/\.SI$/.test(saved?.tax||''))return null;
    if(k==='fund'&&quickMetric(key))return 'presets';
    const primary=k==='fund'?'premium_pct':k==='stock'?'pe_ttm':null;
    return (!key||primary===key)&&!saved?.family?primary:null;
  }
  async function firstRead(k,initial,saved,force){
    const primary=projection(k,initial,saved);
    if(primary&&(!packets[k]||packets[k].primary)){
      try{
        const multi=primary==='presets', p=await V.read('/data/'+k+(multi?'-presets':'-primary')+'.json',force);
        if(p.primary!==primary||!Array.isArray(p.groups)||!p.groups.length||p.groups.some(([name,total,options,family])=>
          typeof name!=='string'||!name||!Number.isSafeInteger(total)||total<1||multi&&typeof family!=='string'||
          !Array.isArray(options)||options.some(key=>typeof key!=='string')))throw Error('coverage');
        if(multi&&(!Array.isArray(p.facts)||p.facts.length!==p.rows.length||!Array.isArray(p.labels)||!p.categories))throw Error('facts');
        const group=(name,family)=>multi?name+'|'+family:name;
        const preview=unpack(k,p), counts=new Map(p.groups.map(([name,n,,family])=>[group(name,family),n]));
        if(counts.size!==p.groups.length||!p.groups.some(g=>g[2].includes(multi?initial:primary)))throw Error('metric');
        const codes=new Set();
        for(const s of preview.items){
          const name=group(grouped(s),s.family),left=counts.get(name);
          if(!left||codes.has(s.code)||(multi?!Object.keys(s.metrics).some(quickMetric):!s.metrics[primary]))throw Error('inconsistent screen');
          codes.add(s.code);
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
  const numeric=['lo','hi','plo','phi'];
  function resetRange(){for(const id of numeric)$(id).value='';selectedBin=null;page=0;}
  function clear(){
    clearTimeout(delay);searchTerm='';document.body.style.minHeight='';
    for(const id of ['search','tax','family'])$(id).value='';
    resetRange();
  }
  function setOptions(initial){
    const packet=packets[kind];
    const all=packet.items.filter(s=>s.kind===kind);
    const choices=packet.groups?[...new Set(packet.groups.map(group=>group[0]))]:Array.from(new Set(all.map(grouped)));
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
    if(kind==='fund')categoryMenu(all,'');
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
  // Index the available metrics once per full fund packet. Rebuilding the
  // category picker must not scan every metric on every share class again.
  function fundMetrics(packet,tax,family,known){
    const groups=packet.metricGroups??=new Map();
    if(!groups.size)for(const row of packet.items){
      const market=grouped(row), name=row.family||'';
      if(!groups.has(market))groups.set(market,new Map());
      const families=groups.get(market);
      if(!families.has(name))families.set(name,new Set());
      const keys=families.get(name);
      for(const key in row.metrics){
        const m=row.metrics[key];
        if(Number.isFinite(m?.value)&&m.cross_section_comparable!==false)keys.add(key);
      }
    }
    for(const [market,families] of groups){
      if(tax&&tax!==market)continue;
      for(const [name,keys] of families)if(!family||name===family)for(const key of keys)known.add(key);
    }
  }
  function metricOptions(all,prior){
    const tax=$('tax').value,family=kind==='fund'&&$('family').value,known=new Set();
    const groups=packets[kind].groups;
    if(groups){
      for(const [name,,options,type]of groups){
        if((!family||type===undefined||family===type)&&(!tax||tax===name||swFilter(tax)&&name==='A股'))for(const key of options)known.add(key);
      }
    }else if(kind==='fund')fundMetrics(packets[kind],tax,family,known);
    else for(const s of all){
      if(s.kind!==kind||!matchesGroup(s,tax))continue;
      for(const [key,m] of Object.entries(s.metrics||{}))if(Number.isFinite(m.value)&&m.cross_section_comparable!==false)known.add(key);
    }
    const options=keys[kind].filter(k=>known.has(k));
    if(kind==='fund')options.push('directory');
    $('metric').replaceChildren(...options.map(k=>option(names[k]||k,k)));
    if(options.includes(prior))$('metric').value=prior;
    else if(prior)resetRange();
  }
  function chart(rows,key){
    // Reuse the table's metric order. A percentile sort uses a different key.
    const values=rows.map(r=>r.m.value), n=values.length, order=$('sort').value;
    if(order==='high')values.reverse();
    else if(order==='pct')values.sort((a,b)=>a-b);
    const tax=titleFor($('tax').value);$('chart-title').textContent=tax+' · '+(names[key]||'估值')+'分布';
    $('scope').textContent=n?n.toLocaleString()+' 个有效值':'';
    $('chart').replaceChildren();bins=[];
    let note=n?'点击柱形可查看该区间的标的。':'当前条件下没有可绘制的样本。';
    if(key==='money_annual_pct')note+=' 七日年化按最近披露值统计，不代表未来收益。';
    $('history-label').textContent=kind==='index'?'月末分位':'历史分位';
    if(kind==='index')note+=' 筛选表按此前最多 13 个月的月末样本计算分位。';
    $('chart-note').textContent=note;
    if(!n)return;
    const thresholds=key.includes('pe')&&key!=='premium_pct'?[10,15,20,30,50,80]:
      key.includes('pb')?[.5,1,2,3,5,10]:key==='premium_pct'?[-3,-1,-.2,.2,1,3]:
      isYield(key)?[.5,1,2,3,5,8]:key==='money_annual_pct'?[.5,1,1.2,1.4,1.6,2]:
      key.includes('market_cap')?[100,500,1000,5000,10000,50000]:[.5,1,2,4,8,16];
    const cuts=thresholds.filter(x=>x>=values[0]&&x<values[n-1]);
    const mid=Math.floor(n/2),median=n%2?values[mid]:(values[mid-1]+values[mid])/2;
    $('scope').textContent=n.toLocaleString()+' 个有效值 · 中位数 '+numberText(median,key);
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
      btn.onclick=()=>{
        selectedBin=selectedBin===i?null:i;page=0;
        // A pending search can still be on screen during the short debounce.
        if(table?.rows!==rows||table.term!==norms(searchTerm)){render();return;}
        for(const [j,button] of [...$('chart').children].entries()){
          const pressed=String(j===selectedBin);
          if(button.getAttribute('aria-pressed')!==pressed)button.setAttribute('aria-pressed',pressed);
        }
        selectRows();
      };
      $('chart').append(btn);
    }
  }
  function controls(key){
    const fund=kind==='fund',directory=key==='directory',income=key==='money_annual_pct';
    const history=!directory&&!income;
    const family=fund?$('family').value:'';
    host.classList.toggle('vd-directory',directory);
    $('metric-label').textContent=fund?'指标与资料':'估值指标';
    $('tax-label').textContent=fund?'交易场所':'分类';
    $('query-label').textContent=fund?'搜索基金':'名称或代码';
    $('search').placeholder=fund?'名称、代码、管理人或跟踪指数':'输入名称或代码';
    $('presets').hidden=!fund;
    if(fund){
      const active=key.startsWith('holding_')?'holding_pe_ttm':key.startsWith('benchmark_')?'benchmark_pe_ttm':key;
      for(const button of $('presets').children)button.setAttribute('aria-pressed',String(button.dataset.metric===active));
    }
    for(const id of numeric){
      const hide=directory||!history&&id.startsWith('p');
      $(id).parentElement.hidden=hide;
      if(hide)$(id).value='';
    }
    $('sort').parentElement.hidden=directory;
    $('sort').querySelector('option[value="pct"]').disabled=!history;
    if(!history&&$('sort').value==='pct')$('sort').value='low';
    $('all').hidden=true;
    $('chart').hidden=directory;
    $('date-label').textContent=directory?'披露日期':income?'收益日期':'数据日期';
    return family;
  }
  let table;
  function render(){
    const packet=packets[kind];if(!packet||selecting)return;
    const key=$('metric').value, term=norms(searchTerm), tax=$('tax').value;
    const family=controls(key),directory=key==='directory';
    if(kind==='sector')for(const b of $('sectors').children)b.setAttribute('aria-pressed',String(b.dataset.tax===tax&&b.dataset.key===key));
    if(packet.primary&&projection(kind,key,{search:term,tax,family})!==packet.primary){expand();return;}
    expanding=null;
    const lo=range('lo'),hi=range('hi'),plo=range('plo'),phi=range('phi');
    const invalid=(lo!==null&&hi!==null&&lo>hi)||(plo!==null&&phi!==null&&plo>phi)||[plo,phi].some(x=>x!==null&&(x<0||x>100));
    const words=term.split(/\s+/);
    const rows=[];
    const premium=kind==='fund'&&key==='premium_pct';
    let total=0,available=0,offExchange=0;
    for(const s of packet.items){
      if(s.kind!==kind||!matchesGroup(s,tax)||family&&s.family!==family)continue;
      if(term&&!words.every(word=>knownText(s).includes(word)))continue;
      total++;
      if(premium&&grouped(s)==='场外公募'){offExchange++;continue;}
      if(directory){
        if(s.nav)available++;
        rows.push({s,m:s.nav||{}});
      }else{
        const m=s.metrics?.[key];
        if(!Number.isFinite(m?.value))continue;
        available++;
        if(m.cross_section_comparable===false)continue;
        if(!invalid&&inRange(m.value,lo,hi)&&inRange(m.percentile,plo,phi))rows.push({s,m});
      }
    }
    if(packet.groups){
      total=offExchange=0;
      for(const [label,count,,type] of packet.groups){
        if(tax&&tax!==label||family&&family!==type)continue;
        total+=count;
        if(premium&&label==='场外公募')offExchange+=count;
      }
    }
    const sort=$('sort').value;
    if(directory)rows.sort((a,b)=>a.s.code<b.s.code?-1:a.s.code>b.s.code?1:0);
    else rows.sort((a,b)=>sort==='pct'?((a.m.percentile??Infinity)-(b.m.percentile??Infinity)||a.m.value-b.m.value):sort==='high'?b.m.value-a.m.value:a.m.value-b.m.value);
    if(directory){
      bins=[];$('chart').replaceChildren();
      $('chart-title').textContent=(family||tax||'全部基金')+' · 披露资料';
      $('scope').textContent=total.toLocaleString()+' 份 · '+available.toLocaleString()+' 份有单位净值';
      $('chart-note').textContent='含暂无估值的份额，按基金代码排列。单位净值只作参考，币种和日期以各份额披露为准。';
    }else{
      chart(rows,key);
      if(family)$('chart-title').textContent=family+' · '+(names[key]||'估值')+'分布';
      const coverage=available.toLocaleString()+' / '+(total-offExchange).toLocaleString();
      if(premium){
        $('chart-note').textContent+=(total>offExchange?' 场内 '+coverage+' 份有折溢价数据。':' ')+
          (offExchange?'场外 '+offExchange.toLocaleString()+' 份不参与比较。':'');
      }else $('chart-note').textContent+=' 当前分类有 '+coverage+' 个标的披露此指标。';
      if(kind==='fund'&&total>available){
        $('all').hidden=false;
        $('all').textContent='查看'+(term?'匹配的':'全部')+' '+total.toLocaleString()+' 份'+(offExchange?'':'（含未披露）');
      }
    }
    if(!bins[selectedBin])selectedBin=null;
    table={rows,key,directory,term,invalid};
    selectRows();
  }
  function selectRows(){
    const {rows,key,directory,invalid}=table;
    const bin=bins[selectedBin], matched=bin?rows.filter(r=>r.m.value>bin.low&&r.m.value<=bin.high):rows;
    $('count').textContent=invalid?'请检查上下限，历史分位范围为 0–100%':'筛选结果 · '+matched.length.toLocaleString()+' 个';
    $('value-title').textContent=directory?'单位净值（参考）':names[key]||'当前值';
    if(directory||key==='money_annual_pct')$('history-label').textContent=directory?'七日年化':'已实现收益';
    table.matched=matched;
    drawPage();
  }
  function drawPage(){
    if(!table)return;
    const {matched,key,directory}=table;
    const pages=Math.max(1,Math.ceil(matched.length/size));page=Math.max(0,Math.min(page,pages-1));
    const body=document.createDocumentFragment();
    for(const {s,m} of matched.slice(page*size,(page+1)*size)){
      const tr=node('tr'), identity=node('td'),link=node('a',s.name||s.code), fav=node('td');
      link.href=window.GuanlanFavorites.destination(s);identity.append(link,node('small',s.code));
      const star=window.GuanlanFavorites?.button(kind,s.code,s.name,{compact:true});if(star)fav.append(star);
      const group=members&&kind==='stock'?members.assets.get(s.code):null;
      const category=node('td',s.family||grouped(s));
      if(group)category.append(node('small',group.name));
      if(s.family)category.append(node('small',grouped(s)));
      if(s.manager)identity.append(node('small',s.manager));
      if(s.benchmark)identity.append(node('small','跟踪 '+s.benchmark));
      if(!directory)identity.append(V.flowLine(kind,s.code,null,null,null,false,s.flow));
      const nav=s.nav,annual=s.metrics.money_annual_pct;
      const navText=nav?V.fmt(nav.value,nav.unit||'披露币种/份'):'—';
      const cell=node('td',directory?navText:numberText(m.value,key));
      const rank=node('td');
      if(directory){
        rank.textContent=numberText(annual?.value,'money_annual_pct');
        if(s.income)rank.append(node('small',basis(s.income[0])+' '+s.income[1].toFixed(4)+' 元'));
        const stamp=annual?.as_of||s.income?.[2];
        if(stamp)rank.append(node('small',stamp));
      }else if(key==='money_annual_pct'){
        if(s.income){
          const [shares,amount]=s.income;
          rank.textContent=amount.toFixed(4)+' 元';
          rank.append(node('small',basis(shares)));
        }else rank.textContent='—';
        if(nav)cell.append(node('small','净值 '+navText),node('small',nav.as_of));
      }else{
        rank.textContent=V.fmt(m.percentile,'%');
        if(Number.isFinite(m.percentile)){
          const meter=node('meter');meter.min=0;meter.max=100;meter.value=m.percentile;meter.setAttribute('aria-label','历史分位');rank.append(meter);
        }
        if(nav)cell.append(node('small','净值 '+navText),node('small',nav.as_of));
      }
      const date=directory?nav?.as_of:m.as_of||s.as_of;
      cell.dataset.caption=$('value-title').textContent;
      rank.dataset.caption=$('history-label').textContent;
      tr.append(identity,category,cell,rank,node('td',date||'—'),fav);
      body.append(tr);
    }
    $('rows').replaceChildren(body);
    $('page').textContent=(page+1)+' / '+pages;$('prev').disabled=page<=0;$('next').disabled=page>=pages-1;
  }
  let selection=0,expanding=null,selecting=false;
  function filters(){
    const values={kind,metric:$('metric').value,bin:selectedBin,page};
    for(const id of fields)values[id]=id==='search'?searchTerm:$(id).value;
    return values;
  }
  function pending(){
    table=null;$('all').hidden=true;$('rows').replaceChildren();$('chart').replaceChildren();
    $('chart-title').textContent=kinds[kind]+'估值分布';$('scope').textContent='';
    $('chart-note').textContent='';$('count').textContent='正在读取'+kinds[kind]+'目录…';
    $('page').textContent='';$('prev').disabled=$('next').disabled=true;
  }
  function unavailable(action){
    const b=node('button','重试');b.type='button';b.onclick=action;
    $('count').replaceChildren(document.createTextNode('暂时无法读取目录　'),b);
  }
  // A projection contains every value of its supported metrics. Search,
  // holdings and the directory also need names without a disclosed value.
  async function expand(force=false){
    const token=selection,k=kind,query=filters(),mode=projection(k,query.metric,query);
    if(host.isConnected&&window.scrollY&&!document.body.style.minHeight)document.body.style.minHeight='calc(100dvh + '+Math.ceil(window.scrollY)+'px)';
    pending();
    if(k==='fund')$('count').textContent='正在读取'+(mode==='presets'?(query.metric==='money_annual_pct'?'货币基金':'跟踪指数'):mode?'场内折溢价':'全部基金份额')+'…';
    if(expanding?.token===token&&expanding.mode===mode)return;
    const job=expanding={token,mode};
    try{
      const next=await firstRead(k,query.metric,query,force);
      if(selection!==token||expanding!==job)return;
      const latest=filters();
      packets[k]=next;
      expanding=null;
      setOptions();restore(latest);render();
    }catch{
      if(selection===token&&expanding===job)unavailable(()=>expand(true));
    }finally{
      if(expanding===job)expanding=null;
      if(selection===token&&!searchTerm&&!expanding)document.body.style.minHeight='';
    }
  }
  const fields=['tax','family','lo','hi','plo','phi','search','sort'];
  function restore(s){
    if(!s)return;
    for(const id of fields){
      if(id==='search'&&composing)continue;
      if(id==='family'&&kind==='fund')categoryMenu(packets[kind].items,$('tax').value,s.family);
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
    host.dataset.kind=k;
    window.GuanlanIndexRanks?.show?.(k==='index'||k==='sector',force);
    $('family').parentElement.hidden=true;
    $('presets').hidden=k!=='fund';
    for(const b of $('presets').children)b.disabled=true;
    $('reset').disabled=true;
    controls(initialMetric||'');
    for(const b of $('tabs').children)b.setAttribute('aria-pressed',String(b.dataset.kind===k));
    pending();
    $('metric').replaceChildren();$('tax').replaceChildren();
    try{
      const [packet]=await Promise.all([firstRead(k,initialMetric,saved,force),prepare(k,force)]);
      if(token!==selection)return;
      if(k==='index'&&indexNames.size)packet.items=packet.items.map(s=>({...s,name:indexNames.get(s.code)||s.name}));
      selecting=false;packets[k]=packet;setOptions(initialMetric);
      $('reset').disabled=false;
      for(const b of $('presets').children)b.disabled=false;
      if(!saved&&k==='fund'&&initialMetric==='money_annual_pct'){
        $('family').value='货币型';metricOptions(packet.items,initialMetric);
      }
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
  for(const id of ['metric','tax','family',...numeric,'sort'])$(id).addEventListener('input',e=>{
    if(e.isComposing||selecting)return;
    clearTimeout(delay);
    if(id==='tax'||id==='family'){
      const packet=packets[kind],tax=$('tax').value,key=$('metric').value;
      if(!packet)return;
      if(id==='tax'&&kind==='fund')categoryMenu(packet.items,tax,$('family').value);
      const chooseSample=kind==='sector'&&tax&&tax!=='申万一级';
      let prefer=chooseSample?({pe:'sample_pe_ttm',pb:'sample_pb',market_cap:'member_market_cap'})[key]:
        tax==='申万一级'?({sample_pe_ttm:'pe',sample_pb:'pb',member_market_cap:'market_cap'})[key]:null;
      if(kind==='fund'&&id==='family'&&key!=='directory'){
        const family=$('family').value;
        if(family==='货币型')prefer='money_annual_pct';
        else if(['QDII','REITs'].includes(family))prefer='directory';
        else if(key==='money_annual_pct')prefer='premium_pct';
      }
      metricOptions(packet.items,prefer||key);
      if($('metric').value!==key)resetRange();
    }else if(id==='metric')resetRange();
    page=0;selectedBin=null;render();
  });
  function preset(key,keep=false){
    if(!packets.fund||kind!=='fund'||selecting)return;
    clearTimeout(delay);
    resetRange();
    if(!keep){
      $('tax').value=key==='premium_pct'?'场内基金':'';
      categoryMenu(packets.fund.items,$('tax').value,key==='money_annual_pct'?'货币型':'');
    }
    metricOptions(packets.fund.items,key);
    render();
  }
  for(const b of $('presets').children)b.onclick=()=>preset(b.dataset.metric);
  $('all').onclick=()=>preset('directory',true);
  const search=$('search');
  let searchTerm='',composing=false,delay;
  function filterSearch(){
    if(searchTerm===search.value)return;
    searchTerm=search.value;
    if(searchTerm)document.body.style.minHeight='calc(100dvh + '+Math.ceil(window.scrollY)+'px)';
    page=0;selectedBin=null;
    clearTimeout(delay);
    if(kind==='fund'&&searchTerm)delay=setTimeout(render,125);
    else render();
    if(!searchTerm)document.body.style.minHeight='';
  }
  search.addEventListener('compositionstart',()=>{composing=true;clearTimeout(delay);});
  search.addEventListener('compositionend',()=>{composing=false;filterSearch();});
  search.addEventListener('input',e=>{if(!composing&&!e.isComposing)filterSearch();});
  function turn(step){
    page+=step;drawPage();
    const top=$('count');
    if(top.getBoundingClientRect().top<0)top.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
  }
  $('prev').onclick=()=>turn(-1);$('next').onclick=()=>turn(1);
  $('reset').onclick=()=>{clear();if(packets[kind])setOptions();$('sort').selectedIndex=0;render();};
  window.GuanlanScreenContext=()=>{
    const indices=window.GuanlanIndexRanks?.context();
    if(indices)return indices;
    const chosen=bins[selectedBin];
    return {page:'valuations',asset_kind:kind,metric:$('metric').value,taxonomy:swFilter($('tax').value)?.name||$('tax').value,
      family:kind==='fund'?$('family').value:'',query:searchTerm.trim(),offset:page*size,
      lo:range('lo'),hi:range('hi'),plo:range('plo'),phi:range('phi'),bin_min:chosen?.low,bin_max:chosen?.high,sort:$('sort').value};
  };
  let lastRoute;
  // Keep filters on the existing history entry. No saved search in the URL,
  // persistent storage or a new tab.
  window.addEventListener('guanlan:save-view',event=>{
    if(!host.isConnected||!event.detail||!packets[kind])return;
    event.detail.valuation=filters();
  });
  window.GuanlanUpdateScreen=(force=false)=>{
    const route=location.pathname+location.search+location.hash;
    if(!force&&route===lastRoute){V.resumeFlows?.();return;}
    const stay=route===lastRoute;
    lastRoute=route;
    const reading=window.GuanlanNavigation?.reading?.();
    const saved=stay?filters():reading?.route===route&&reading.valuation;
    if(saved&&Object.hasOwn(kinds,saved.kind))return choose(saved.kind,saved.metric,saved,force);
    const query=new URLSearchParams(location.search),initial=query.get('kind');
    return choose(Object.hasOwn(kinds,initial)?initial:'sector',query.get('metric'),null,force);
  };
  window.GuanlanUpdateScreen();
};
if(document.querySelector('main.vd-root'))window.GuanlanMountScreen(document.querySelector('main.vd-root'));
