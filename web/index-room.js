/* Index board. Only loaded on #indices. Quotes come through the same calendar,
 * validation and polling as the overview. No fund proxy is used for an index. */
(() => {
  'use strict';
  const V=window.GuanlanValuations;
  const names={CN:'沪深',HK:'港股',US:'美股'};
  const region=code=>code.includes('.')?'CN':['HSI','HKAH','HKTECH'].includes(code)?'HK':'US';
  const groups={CN:mainlandIndexOrder,HK:globalIndexOrder.slice(0,3),US:globalIndexOrder.slice(3)};
  const columns={
    activity:[['amount','成交额'],['volume','成交量'],['float_shares','流通股本']],
    valuation:[['pe_ttm','滚动市盈率'],['pe','市盈率'],['pb','市净率'],['yield','股息率']]
  };
  const room={ready:false,start,paint,refresh,context,follow};
  function follow(a){
    if(!root?.isConnected||state.page!=='indices'||state.away||state.demo||
       a.target&&a.target!=='_self'||a.pathname!=='/'||a.hash!=='#overview')return false;
    const id=new URLSearchParams(a.search).get('index');
    if(!tiles.has(id)||a.search!=='?index='+id)return false;
    go('overview',id);
    document.getElementById('main')?.focus({preventScroll:true});
    return true;
  }
  let explorer;
  const controls=new Map(), tiles=new Map(), sections=new Map(), payload=new Map();
  const crumb=()=>window.dispatchEvent(new CustomEvent('guanlan:context-change'));
  const favorites=window.GuanlanFavorites;
  let search,grid,status,heading,help,board,root,filter='',tab='activity',sort='',direction=1,lookup;
  let visible=[],composition=false,job,expires=0,failed=false;
  const match=row=>!filter||region(row.code)===filter;
  const clock=(q,item,ref)=>ref?ref.atClose?'收盘':globalClock(item).format(quoteTime(ref.timestamp)).slice(0,5):
    q.daily?'收盘':q.time?chinaClock.format(q.time).slice(0,5):'';
  // Draw only the observed path; use trading time to omit the noon break.
  function trace(item,day,cls) {
    const global=isGlobalIndex(item),entry=indexMarket()?.global_intraday?.[item.id];
    const axis=global&&entry?.date===day?globalTicks(entry):null;
    const points=global?axis?.ticks:storedSession(item,day);
    if(!points||points.length<3)return null;
    const windows=axis?.windows||[[0,120],[210,330]];
    const elapsed=t=>windows.reduce((n,[a,b])=>n+Math.max(0,Math.min(t,b)-a),0);
    const valid=points.filter(r=>Number.isFinite(r.price)&&Number.isFinite(r.minute));
    if(valid.length<3)return null;
    const prices=valid.map(x=>x.price),low=Math.min(...prices),span=Math.max(...prices)-low;
    const path=valid.map(r=>[Math.round(elapsed(r.minute)*1000)/10,
      span?29-Math.round((r.price-low)*260/span)/10:16]);
    const first=path[0][0],end=path.at(-1)[0],width=end-first;
    if(width<=0)return null;
    const d=path.map(([x,y],i)=>(i?'L':'M')+((x-first)*100/width).toFixed(1)+' '+y).join('');
    const svg=s('svg',{viewBox:'-2 0 105 34',class:'ix-path '+cls,'aria-hidden':'true',preserveAspectRatio:'none'});
    svg.append(s('path',{d:d+'V34H0Z',fill:'currentColor',opacity:'.075'}),
      s('path',{d,fill:'none',stroke:'currentColor','stroke-width':1.35,'stroke-linejoin':'round','vector-effect':'non-scaling-stroke'}),
      s('circle',{cx:100,cy:path.at(-1)[1],r:1.8,fill:'currentColor'}));
    return svg;
  }
  // Quote, directory and recovery updates arrive independently. Cache just
  // the current inputs per tile. A replaced minute series (even a correction
  // with an unchanged closing price) must redraw the sparkline.
  const drawn=new Map();
  function paint(d) {
    if(room.ready&&root.isConnected&&state.preferences.autoRefresh){
      const rec=payload.get(tab);
      if(rec?.until<Date.now())read(tab);
      if((lookup||failed)&&expires<Date.now())directory(false);
    }
    const byId=new Map(d.market.map(x=>[x.id,x]));
    for(const [id,tile] of tiles){
      const item=byId.get(id)||indexMarket()?.global_indices?.[id];
      const ref=item&&isGlobalIndex(item)&&globalReference(item);
      const q=ref||(item&&displayQuote(item));
      const stale=!q||indexQuotePending(item,q)||!Number.isFinite(q.price);
      const day=q?.date||q?.day;
      const title=item?.name||lookup?.(V.codeOf(id)).find(x=>x.code===V.codeOf(id))?.name||V.codeOf(id);
      if(!stale){
        const global=isGlobalIndex(item);
        const feed=global?indexMarket()?.global_intraday?.[id]:indexIntradayFeed(item);
        const recovery=global?null:recoveredIndexMinutes();
        const inputs=[title,day,q.price,q.change_pct,q.time,q.daily,ref?.timestamp,ref?.atClose,
          item.live_quote?.quote_timestamp,item.live_quote?.price,item.live_quote?.timestamp_quality,
          feed,recovery];
        const old=drawn.get(id);
        if(old&&inputs.every((x,i)=>Object.is(x,old[i])))continue;
        drawn.set(id,inputs);
      }else drawn.delete(id);
      tile.setAttribute('aria-label',title+' · '+(stale?'行情待更新':num(q.price)+'，'+pct(q.change_pct))+'，查看走势');
      const kind=sign(q?.change_pct);
      const meta=h('div',{class:'ix-quote-name'},h('strong',{},title),
        stale?null:h('time',{dateTime:day,title:day},day.slice(5)+' '+clock(q,item,ref)));
      tile.replaceChildren(meta,stale?quoteLoading(true,byId.has(id)||id.startsWith('s')?['liveQuotes','indexDaily']:['indexDaily']):
        h('div',{class:'ix-quote'},h('b',{},num(q.price)),h('span',{class:'ix-change '+kind},pct(q.change_pct)),trace(item,day,kind)));
    }
  }
  function createGroup([area,ids]){
    const list=h('div',{class:'ix-tiles'});
    for(const id of ids){
      const tile=h('a',{class:'ix-tile',href:'/?index='+encodeURIComponent(id)+'#overview'});
      tiles.set(id,tile);list.append(tile);
    }
    const section=h('section',{class:'panel ix-group','data-exchange':area},
      h('h3',{},names[area]+'指数',h('small',{},area==='US'?'美东时间':'北京时间')),list);
    sections.set(area,section);
    return section;
  }
  function read(key,force=false){
    const last=payload.get(key);
    if(last&&(last.job||!force&&last.until>Date.now()))return;
    const url=key==='activity'?'/data/index-liquidity.json':'/data/index-valuations.json';
    const rec={data:last?.data};
    payload.set(key,rec);
    const metrics=V.read(url,force).then(packet=>{
      if(key==='valuation'&&(packet?.schema_version!==1||!Array.isArray(packet.items)||!packet.items.length||
        !packet.items.every(row=>row?.kind==='index'&&typeof row.code==='string'&&row.metrics)))throw Error('index values');
      return packet;
    }).catch(error=>{
      if(key!=='valuation'||window.GuanlanLeaving?.())throw error;
      return V.read('/data/valuation-history/catalog.json',force);
    });
    rec.job=metrics.then(p=>{
      if(!p.items||p.schema_version!==1)throw Error('index metrics');
      let rows;
      if(key==='activity'){
        if(Array.isArray(p.items))throw Error('liquidity');
        rows=new Map(Object.entries(p.items).filter(([k])=>k.startsWith('index:')).map(([k,v])=>[k.slice(6),v]));
      }else{
        rows=new Map(p.items.filter(r=>r.kind==='index').map(r=>[r.code,r.metrics]));
      }
      rec.data=rows;
      rec.until=Date.now()+180000;
    }).catch(()=>{rec.error=true;rec.until=Date.now()+60000;}).finally(()=>{rec.job=null;if(key===tab)draw();});
  }
  function metric(metrics,key){
    if(key==='yield')key=metrics?.disclosed_yield?'disclosed_yield':'weighted_dv_ttm';
    const m=metrics?.[key];
    if(!Number.isFinite(m?.value)||!/^\d{4}-\d{2}-\d{2}$/.test(m.as_of))return null;
    const basis=key==='disclosed_yield'?'披露':key==='weighted_dv_ttm'?'加权 TTM':'';
    const text=basis?num(m.value)+'%':tab==='valuation'?num(m.value):V.fmt(m.value,m.unit,key);
    return {text,basis,day:m.as_of,value:m.value};
  }
  let refIndex,refJob,refTime=0,refFailed=false,refBox,refRows=[];
  function moreIndices(query){
    refRows=[];refBox.hidden=true;
    if(!query||filter||!window.GuanlanDirectory?.references)return;
    if(!refJob&&Date.now()>=refTime){
      refFailed=false;
      refJob=window.GuanlanDirectory.references().then(find=>{
        refIndex=find;refTime=Date.now()+1800000;
      }).catch(()=>{refFailed=true;refTime=Date.now()+30000;}).finally(()=>{
        refJob=null;
        if(root?.isConnected&&!composition)draw();
      });
    }
    const result=refIndex?.(query);
    if(!result?.total)return;
    refRows=result.rows;
    refBox.hidden=false;
    const title='指数估值 · '+result.total+' 个'+(result.total>refRows.length?'，显示前 '+refRows.length+' 个':'');
    refBox.replaceChildren(h('h3',{},title),h('div',{},refRows.map(({code,name})=>
      h('a',{href:'/asset/?type=index&code='+encodeURIComponent(code)},name,h('small',{},code)))));
  }
  function draw(){
    const query=search.value.trim();
    moreIndices(query);
    const records=lookup?.(query).filter(match)||[];
    const shown=new Set(records.map(r=>r.code));
    for(const [area,section] of sections){
      const ids=groups[area];
      for(const id of ids)tiles.get(id).hidden=Boolean(query)&&!shown.has(V.codeOf(id));
      const count=ids.filter(id=>!tiles.get(id).hidden).length;
      section.hidden=Boolean(filter&&filter!==area)||!count;
      section.classList.toggle('ix-single',count===1);
    }
    board.hidden=Array.from(sections.values()).every(n=>n.hidden);
    board.classList.toggle('ix-expanded',!!filter||!!query);
    for(const [key,node] of controls)node.setAttribute('aria-pressed',String(key===tab||key===filter));
    heading.textContent=lookup?'指数目录 · '+records.length+' 个代码':'指数目录';
    const data=payload.get(tab),cols=columns[tab];
    const rows=records.map(row=>{
      const metrics=data?.data?.get(row.code);
      const values=Object.fromEntries(cols.map(([k])=>[k,metric(metrics,k)]));
      const dates=Array.from(new Set(Object.values(values).filter(Boolean).map(v=>v.day)));
      return {...row,values,day:dates.length===1?dates[0]:null};
    });
    if(sort)rows.sort((a,b)=>{
      if(sort==='name')return direction*a.name.localeCompare(b.name,'zh-CN');
      const x=a.values[sort]?.value,y=b.values[sort]?.value;
      if(x==null||y==null)return (x==null)-(y==null);
      return direction*(x-y);
    });
    visible=rows.map(x=>x.code).concat(refRows.map(x=>x.code));
    const issues=[];
    if(failed)issues.push('指数目录更新失败');
    if(data?.error)issues.push(tab==='activity'?'成交数据更新失败':'估值更新失败');
    status.replaceChildren(...(issues.length?[issues.join(' · '),button('重试',refresh)]:!lookup?['正在读取指数目录…']:
      !rows.length&&refRows.length?[]:!rows.length&&query&&!filter&&refJob?['正在匹配指数估值…']:
      !rows.length&&query&&!filter&&refFailed?['估值目录暂不可用',button('重新读取',()=>{refTime=0;draw();})]:
      !rows.length?['没有匹配的指数',button('清空筛选',()=>{filter='';search.value='';draw();})]:
      data?.job&&!data.data?['正在读取'+(tab==='activity'?'成交':'估值')+'数据…']:[]));
    status.hidden=!status.childNodes.length;
    help.textContent=tab==='activity'?'日线数据 · 日期以各指标为准':'市盈率与滚动市盈率分列，股息率标注披露或加权口径。';
    const table=h('table',{class:'ix-table','aria-label':'指数目录'});
    const header=([key,label])=>h('th',{scope:'col','aria-sort':sort===key?direction>0?'ascending':'descending':'none'},
      h('button',{type:'button','data-sort':key,onClick:()=>{
        direction=sort===key?-direction:key==='name'?1:-1;sort=key;draw();
        grid.querySelector('[data-sort="'+key+'"]')?.focus({preventScroll:true});
      }},label,h('span',{'aria-hidden':true},sort===key?direction>0?'↑':'↓':'↕')));
    table.append(h('thead',{},h('tr',{},[['name','名称 / 代码'],...cols].map(header),h('th',{scope:'col'},'数据日期'),h('th',{scope:'col'},'研究'))));
    const body=h('tbody');
    for(const {code,name,day,values} of rows){
      const link=code.includes('.')?'/asset/?type=index&code='+code:'/?index='+code+'#overview';
      const cells=cols.map(([key,label])=>{
        const v=values[key];
        return h('td',{'data-label':label,title:v?[v.basis,v.day].filter(Boolean).join(' · '):'暂不可用'},
          v?.text||'—',v?.basis?h('small',{},v.basis):null,v&&!day?h('time',{dateTime:v.day},v.day):null);
      });
      const compare=window.GuanlanCycles?.button(()=>({kind:'index',code,name,metric:'close',compare:true}),'双图比较',true);
      if(compare)compare.setAttribute('aria-label',name+'双图比较');
      body.append(h('tr',{'data-code':code},
        h('th',{scope:'row'},h('a',{href:link},name,h('small',{},code))),
        cells,h('td',{class:'ix-asof'},day?h('time',{dateTime:day},day):null),
        h('td',{class:'ix-tools'},explorer?h('button',{type:'button',class:'ow-action','aria-label':name+'基金与机构动向',
          onClick:()=>explorer.focus(code)},'资金'):null,compare,favorites?.button('index',code,name,{compact:true}))));
    }
    table.append(body);
    grid.replaceChildren(...(rows.length?[table]:[]));
    const onlyRefs=!rows.length&&refRows.length>0&&!issues.length;
    grid.closest('.ix-library').hidden=onlyRefs;
    if(explorer)root.querySelector('.ix-ownership').hidden=onlyRefs;
    if(root.isConnected&&!composition)crumb();
  }
  function context(){
    // The shell can ask about this route before the parallel assets have arrived.
    if(!room.ready||!root?.isConnected)return null;
    const codes=Array.from(grid.querySelectorAll('tr[data-code]')).filter(node=>{
      const box=node.getBoundingClientRect();
      return box.bottom>65&&box.top<innerHeight;
    }).map(node=>node.dataset.code);
    const tracked=Array.from(tiles).filter(([_,n])=>!n.hidden&&!n.closest('[hidden]')).map(([id])=>V.codeOf(id));
    const selection=search.value||tab==='valuation'||!tracked.length?visible:tracked;
    const ordered=Array.from(new Set([...(codes.length&&!search.value&&window.scrollY>280?codes:[]),...selection]));
    return {page:'overview',section:'indices',chart:tab==='activity'?'指数行情与成交':'指数估值',
      subjects:ordered.slice(0,8).map(code=>({type:'index',code}))};
  }
  function directory(force){
    if(job||!force&&lookup&&expires>Date.now())return;
    failed=false;
    job=window.GuanlanDirectory.indices(force).then(rows=>{
      lookup=rows;expires=Date.now()+1800000;
      if(root.isConnected)paint(data());
    }).catch(()=>{failed=true;expires=Date.now()+60000;}).finally(()=>{job=null;draw();});
  }
  function refresh(){
    if(!room.ready||!root?.isConnected)return;
    directory(true);read(tab,true);draw();
  }
  window.addEventListener('guanlan:save-view',e=>{
    if(root?.isConnected&&e.detail)e.detail.indices={query:search.value.slice(0,56),filter,tab,sort,direction};
  });
  function start(host,d) {
    root=host;
    const previous=window.GuanlanNavigation?.reading?.();
    const saved=previous?.route===location.pathname+location.search+location.hash&&previous.indices;
    if(saved){
      if(Object.hasOwn(names,saved.filter))filter=saved.filter;
      if(Object.hasOwn(columns,saved.tab))tab=saved.tab;
      if(saved.sort==='name'||columns[tab].some(([key])=>key===saved.sort))sort=saved.sort;
      if(saved.direction===-1)direction=-1;
    }
    search=h('input',{type:'search',id:'ix-search',autocomplete:'off',maxLength:56,'aria-label':'搜索指数名称或代码',
      placeholder:'指数名称 / 代码',onCompositionstart:()=>{composition=true;},
      onCompositionend:()=>{composition=false;draw();},onInput:e=>{if(!composition&&!e.isComposing)draw();}});
    if(typeof saved?.query==='string')search.value=saved.query.slice(0,56);
    const list=entries=>h('div',{class:'ix-switch'},entries.map(([key,label])=>{
      const node=h('button',{type:'button',onClick:()=>{
        if(Object.hasOwn(columns,key)){if(tab===key)return;tab=key;sort='';read(tab);}
        else filter=key;
        draw();
      }},label);
      controls.set(key,node);return node;
    }));
    board=h('div',{class:'ix-groups'},Object.entries(groups).map(createGroup));
    grid=h('div',{class:'ix-grid'});
    refBox=h('section',{class:'panel ix-references',hidden:true,'aria-label':'指数估值'});
    heading=h('h3');status=h('div',{class:'ix-status',role:'status'});help=h('small');
    const funds=h('div',{class:'ix-ownership',hidden:true});
    host.replaceChildren(h('div',{class:'ix-head'},h('h2',{},'指数行情'),
      list([['','全部'],...Object.entries(names)]),h('label',{},icon('search',16),search)),board,
      refBox,funds,h('section',{class:'panel ix-library'},h('div',{class:'ix-controls'},heading,list([['activity','成交'],['valuation','估值']]),help),
        status,grid));
    room.ready=true;
    read(tab);directory(false);draw();paint(d);
    // A slow disclosure request must never delay the quotes or index table.
    if(typeof fundAsset==='function')Promise.all([fundAsset('/asset/ownership.js?v=3b2f2d0e3b9d365c'),
      fundAsset('/asset/ownership.css?v=dbaa10ff6f958dd6',true)]).then(()=>{
        explorer=window.GuanlanOwnership.explorer(funds);
        funds.hidden=false;
        draw();
      }).catch(()=>{funds.hidden=true;});
  }
  window.GuanlanIndices=room;
})();
