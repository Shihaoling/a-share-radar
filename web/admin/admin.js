'use strict';
(() => {
  const $=id=>document.getElementById(id);
  const numbers=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:0});
  const averages=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:3});
  const when=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  const known=value=>typeof value==='number' && Number.isFinite(value) && value>=0;
  const count=value=>known(value)?numbers.format(value):'—';
  const rate=value=>known(value)?averages.format(value):'—';
  const stamp=value=>typeof value==='string' && Number.isFinite(Date.parse(value))?when.format(new Date(value)):'—';
  const sum=(rows,key)=>{
    const values=rows.map(row=>row[key]).filter(known);
    return values.length?values.reduce((a,b)=>a+b,0):null;
  };
  function cell(tag,value){const node=document.createElement(tag);node.textContent=value;return node;}
  function hint(id,text,error=false){$(id).textContent=text;$(id).dataset.error=String(error);}
  function row(head,values){
    const tr=document.createElement('tr'),th=cell('th',head);th.scope='row';tr.append(th);
    for(const value of values)tr.append(cell('td',value));
    return tr;
  }
  let session=null, loading=false, saving=false, policy=null, dirty=false, policyRevision=0;
  let rolling=null,planHours=0,promptItems=new Map(),drafts=new Map(),promptSaving=false,promptRevision=0,efforts=[];
  const effortLabels={low:'低',medium:'中',high:'高',xhigh:'超高',max:'最高'};
  function effortLabel(value){return effortLabels[value]+'（'+value+'）';}
  function options(id,items,value){
    const select=$(id);
    select.replaceChildren(...items.map(([key,label])=>{const option=cell('option',label);option.value=key;return option;}));
    select.value=items.some(([key])=>key===value)?value:items[0]?.[0]||'';
  }
  function displayVisitors(data){
    const totals=data?.totals||{};
    for(const [id,key] of [['v-req-24h','requests_24h'],['v-ip-24h','unique_ips_24h'],
      ['v-req-7d','requests_7d'],['v-ip-7d','unique_ips_7d']])$(id).textContent=count(totals[key]);
    $('visitor-as-of').textContent=data?.generated_at?'统计截至 '+stamp(data.generated_at):'暂无数据';
    const seconds=n=>known(n)?(n/1000).toFixed(2)+' 秒':'—';
    const samples=(data?.overview_24h||[]).filter(item=>item.count>0);
    if($('visitor-timings'))$('visitor-timings').replaceChildren(...(samples.length?samples.map(v=>row(
      (v.width==='narrow'?'窄屏':'宽屏')+(v.cached?' · 缓存':' · 网络'),
      [count(v.count),seconds(v.ttfb_ms),seconds(v.preview_ms),seconds(v.median_ms),seconds(v.p90_ms),count(v.retried),count(v.waiting),count(v.left)]
    )):[row('暂无样本',Array(8).fill('—'))]));
    const arrivals=data?.arrivals_7d||[];
    const ranges=(metric,step=1000,all=false)=>{
      if(!metric?.n)return '—';
      if(!known(metric.p50_ms))return '样本不足';
      const duration=ms=>!known(ms)?'—':ms<step?'＜'+step/1000+' 秒':
        ms>=60000?(ms/60000).toFixed(1)+' 分':step===10?seconds(ms):ms/1000+' 秒';
      return (all?[50,90,95]:[50,95]).map(p=>duration(metric['p'+p+'_ms'])).join(' / ');
    };
    $('visitor-arrivals')?.replaceChildren(...(arrivals.length?arrivals.map(v=>row(
      v.day+' · '+(v.kind==='quote'?'指数':'快讯')+' · '+(v.session==='open'?'盘中':'盘外'),
      [count(v.delivery?.n),count(v.source?.n||0),ranges(v.source,v.kind==='news'?10000:1000),
       ranges(v.poll),ranges(v.request,10),ranges(v.paint,10),ranges(v.delivery,1000,true)]
    )):[row('暂无可见更新样本',Array(7).fill('—'))]));
    const uaShort=value=>{const text=String(value||'');return text.length>34?text.slice(0,34)+'…':text;};
    $('visitor-ips').replaceChildren(...(data?.top_ips||[]).map(item=>row(item.ip,[
      count(item.requests),count(item.page_views),stamp(item.first_seen),stamp(item.last_seen),uaShort(item.ua_sample)])));
    if(!(data?.top_ips||[]).length)$('visitor-ips').replaceChildren(row('—',['—','—','—','—','暂无访客记录']));
    $('visitor-paths').replaceChildren(...(data?.top_paths||[]).map(item=>row(item.path,[count(item.requests),count(item.unique_ips)])));
    if(!(data?.top_paths||[]).length)$('visitor-paths').replaceChildren(row('—',['—','—']));
    $('visitor-hours').replaceChildren(...(data?.hourly_24h||[]).map(item=>row(item.hour,[count(item.requests),count(item.unique_ips)])));
    $('visitor-recent').replaceChildren(...(data?.recent||[]).map(item=>row(item.at,[item.ip,item.path,String(item.status??'—')])));
    if(!(data?.recent||[]).length)$('visitor-recent').replaceChildren(row('—',['—','—','—']));
    hint('visitor-note',data?.retention_days?'保留窗口 '+count(data.retention_days)+' 天；访问统计不含本地隧道与内部接口。':'');
  }
  function clearPrivate(){
    scheduler?.clear();
    $('visitor-section').hidden=true;
    $('visitor-timings')?.replaceChildren();
    $('visitor-arrivals')?.replaceChildren();
    for(const id of ['visitor-ips','visitor-paths','visitor-hours','visitor-recent'])$(id).replaceChildren();
    for(const id of ['v-req-24h','v-ip-24h','v-req-7d','v-ip-7d'])$(id).textContent='—';
    for(const id of ['visitor-as-of','visitor-note'])$(id).textContent='';
    $('results').hidden=true;$('policy-section').hidden=true;
    $('prompt-section').hidden=true;
    showQuotePanels(null);
    clearQuotaExpiry();
    usageClock=null;
    showPlan(null);
    showPlanStages({});
    showProgress({});
    rolling=null;promptItems.clear();drafts.clear();efforts=[];promptRevision++;
    for(const id of ['periods','sources','relay-apis','model-scopes','rolling-usage','rolling-stage','prompt-stage','prompt-effort'])$(id).replaceChildren();
    for(const id of ['rolling-note','model-failures','relay-latency','prompt-template','prompt-inputs','prompt-state'])$(id).textContent='';
    $('prompt-note').value='';$('prompt-note').disabled=true;$('prompt-effort').disabled=true;$('prompt-save').disabled=true;
    for(const id of ['relay-total','relay-now','model-count','model-tokens'])$(id).textContent='—';
    for(const id of ['relay-limit','token-split','coverage','window-note','historical-note','model-since','model-availability'])$(id).textContent='';
    session=null;policy=null;dirty=false;policyRevision++;
    $('policy-limit').value='';$('policy-save').disabled=true;$('policy-limit').disabled=true;
    $('as-of').textContent='管理后台仅面向管理员。';
  }
  async function api(path,body){
    const opts={credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(12000)};
    if(body!==undefined){opts.method='POST';opts.headers={'Content-Type':'application/json','X-CSRF-Token':session.csrf_token};opts.body=JSON.stringify(body);}
    const response=await fetch(path,opts);
    let data=null;try{data=await response.json();}catch{}
    if(!response.ok){
      const e=Error(typeof data?.message==='string'?data.message:'服务器暂时无法提供数据。');
      e.status=response.status;throw e;
    }
    if(!data || typeof data!=='object')throw Error('服务返回了无法识别的数据。');
    if(path==='/api/admin/usage')return {data,served:Date.parse(response.headers?.get('Date'))};
    return data;
  }
  function authError(error){
    if(error.status!==401 && error.status!==403)return false;
    clearPrivate();
    if(error.status===401)location.replace('/account/?next=/admin/');
    else hint('status','当前账户没有管理权限。',true);
    return true;
  }
  const timeCost=ms=>known(ms)?(ms<1000?count(ms)+' 毫秒':(ms/1000).toFixed(1)+' 秒'):'—';
  const issueNames={quota:'套餐额度',rate:'请求限速',busy:'服务繁忙',auth:'认证',balance:'余额',redirect:'重定向',
    truncated:'输出截断',format:'格式',validation:'内容校验',transport:'连接',policy:'内容限制',provider:'接口拒绝',
    timeout:'助手超时',size:'超出长度',other:'其他',legacy:'旧记录未分类'};
  function rejectedUsage(stats){
    if(!known(stats?.failed))return '—';
    if(!stats.failed)return '0';
    if(!known(stats.failed_tokens)||!known(stats.failed_token_receipts))return '—';
    return count(stats.failed_tokens)+(stats.failed_token_receipts<stats.failed?
      '（'+count(stats.failed_token_receipts)+'/'+count(stats.failed)+'）':'');
  }
  function renderRolling(){
    const stage=$('rolling-stage').value;
    const windows=[['60','近 1 分钟'],['3600','近 1 小时'],['86400','近 1 天（24 小时）']];
    if(rolling?.plan&&planHours)windows.splice(2,0,['plan','本期 '+planHours+' 小时']);
    $('rolling-usage').replaceChildren(...windows.map(([seconds,label])=>{
      const window=rolling?.[seconds];
      const group=stage==='all'?window:window?.scopes?.[stage];
      const receipt=group&&known(group.token_receipts)&&known(group.requests)?count(group.token_receipts)+' / '+count(group.requests):'—';
      return row(label,['requests','input_tokens','output_tokens','total_tokens'].map(key=>count(group?.[key])).concat(receipt,
        ['accepted','failed','pending'].map(k=>count(group?.[k])).join(' / '),
        rejectedUsage(group),group?.samples?timeCost(group.median_ms)+' / '+timeCost(group.p90_ms):'—'));
    }));
    const day=rolling?.['86400'];
    const selected=stage==='all'?day:day?.scopes?.[stage];
    const levels=Object.entries(selected?.efforts||{}).map(([k,n])=>effortLabels[k]+'档 '+count(n)).join('，');
    const issues=Object.entries(selected?.failures||{}).sort((a,b)=>b[1]-a[1]).map(([k,n])=>(issueNames[k]||'其他')+' '+count(n));
    $('model-failures').textContent=selected&&known(selected.samples)?'近 24 小时 · '+count(selected.samples)+' 次有耗时记录'+(levels?' · 思考强度　'+levels:'')+(issues.length?' · 失败原因　'+issues.join('，'):''):'';
    const observed=day?.observed_seconds;
    const age=observed<60?count(observed)+' 秒':count(Math.floor(observed/60))+' 分钟';
    const coverage=known(observed)&&observed<86400?'秒级计量已覆盖 '+age+'，较长窗口仍在累积。':'';
    $('rolling-note').textContent=known(observed)?coverage+'按发送时刻统计。未通过 Token 已计入总量，括号内为已收到回执数和未通过次数。通过表示返回内容符合该环节要求。P90 表示九成已计时请求在此时间内完成，含失败请求。':'等待近期用量统计。';
  }
  function showPrompt(){
    const item=promptItems.get($('prompt-stage').value);
    let body=item?.focused_prompt?
      '简短基金估值\n'+item.focused_prompt+'\n\n通用研究\n'+item.system_prompt:item?.system_prompt||'';
    if(item?.tool_prompt)body+='\n\n多轮工具调用\n'+item.tool_prompt;
    if(item?.public_prompt)body+='\n\n联网检索（自动档短答和独立核验用低档）\n'+item.public_prompt;
    if(item?.computed_prompt)body+='\n\n已有完整计算结果\n'+item.computed_prompt;
    if(item?.retry_prompt)body+='\n\n周报精简重试\n'+item.retry_prompt;
    if(item?.corrections?.length)body+='\n\n单条复核时按失败原因追加一条\n'+item.corrections.map(s=>'· '+s).join('\n');
    $('prompt-template').textContent=body;
    $('prompt-inputs').textContent=item?'发送材料 · '+item.inputs:'';
    const draft=item && drafts.get(item.id);
    $('prompt-note').value=item?(draft?.note??item.note):'';
    options('prompt-effort',item?.reasoning_effort_fixed?[
      ['', '固定 · '+effortLabel(item.reasoning_effort)],
    ]:item?[
      ['', (item.reasoning_effort?'自动':'默认')+' · '+effortLabel(item.automatic_reasoning_effort||
        (!item.reasoning_effort_override&&item.reasoning_effort)||item.default_reasoning_effort)],
      ...efforts.map(effort=>[effort,effortLabel(effort)]),
    ]:[],draft?.effort??item?.reasoning_effort_override??'');
    $('prompt-note').disabled=promptSaving||!item;
    $('prompt-effort').disabled=promptSaving||!item||item.reasoning_effort_fixed;
    $('prompt-save').disabled=promptSaving||!item;
    $('prompt-stage').disabled=promptSaving;
    hint('prompt-state',item?.saved_at?'最近保存 '+stamp(item.saved_at)+' · 北京时间':'');
  }
  function displayPrompts(data){
    if(!Array.isArray(data.stages)||!data.stages.length||!Array.isArray(data.reasoning_efforts))throw Error('模型设置暂不可用。');
    efforts=data.reasoning_efforts.filter(value=>Object.hasOwn(effortLabels,value));
    promptItems=new Map(data.stages.map(entry=>[entry.id,entry]));
    options('prompt-stage',[...promptItems.values()].map(entry=>[entry.id,entry.label]),$('prompt-stage').value);
    $('prompt-note').maxLength=data.max_note;
    $('prompt-section').hidden=false;
    showPrompt();
  }
  const quotaGroups=[['chat','研究助手'],['digest','当日摘要与简报'],['briefs','分组快讯'],['stream','单篇资讯与主题'],['batch','研报和逐条公告'],['archive','历史标注']];
  const quotaTime=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  let quotaSelection=null;
  function showCurve(plan){
    const box=$('quota-detail'),plot=$('quota-curve'),label=$('quota-point'),list=$('quota-limits');
    const interval=plan?.interval,limits=plan?.limits;
    const samples=Array.isArray(plan?.curve)?plan.curve.filter(point=>Array.isArray(point)&&known(point[0])&&
      point[0]>=interval.start&&point[0]<=interval.end&&known(point[1])&&point[1]<=100):[];
    box.hidden=!samples.length||!document.createElementNS||!known(interval?.start)||!(interval.end>interval.start);
    if(box.hidden){
      label.textContent=$('quota-axis-start').textContent=$('quota-axis-mid').textContent=$('quota-axis-end').textContent='';
      plot.replaceChildren();
      plot.onpointermove=plot.onpointerdown=plot.onpointerleave=plot.onkeydown=plot.onblur=null;
      list.replaceChildren();
      quotaSelection=null;
      if(plot.removeAttribute)for(const name of ['aria-valuenow','aria-valuetext','aria-valuemax'])plot.removeAttribute(name);
      return;
    }
    const clock=sec=>quotaTime.format(new Date(sec*1000));
    const pretty=sec=>clock(sec).slice(0,5);
    $('quota-axis-start').textContent=pretty(interval.start);
    $('quota-axis-mid').textContent=pretty((interval.start+interval.end)/2);
    $('quota-axis-end').textContent=pretty(interval.end);
    const svg=(tag,props)=>{
      const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for(const [key,value] of Object.entries(props))node.setAttribute(key,String(value));
      return node;
    };
    const graph=svg('svg',{viewBox:'0 0 1000 130',preserveAspectRatio:'none','aria-hidden':'true'});
    const x=stamp=>Math.round((stamp-interval.start)/(interval.end-interval.start)*10000)/10;
    const y=used=>Math.round((125-1.2*used)*10)/10;
    let path='';
    // Use a step between consecutive observations. Never bridge a stale interval.
    for(let i=0;i<samples.length;i++){
      const [stamp,value]=samples[i];
      path+=i&&stamp-samples[i-1][0]<=150?'H'+x(stamp)+'V'+y(value):'M'+x(stamp)+' '+y(value)+'h.1';
    }
    graph.append(svg('path',{d:'M0 5H1000M0 65H1000M0 125H1000M500 5V125',stroke:'currentColor','stroke-dasharray':'5 5',opacity:.23,fill:'none'}),
      svg('path',{d:path,stroke:'currentColor','vector-effect':'non-scaling-stroke','stroke-width':2.4,'stroke-linejoin':'round','stroke-linecap':'round',fill:'none'}));
    const marker=cell('span','');
    marker.className='quota-marker';
    plot.replaceChildren(graph,marker);
    const last=samples.length-1;
    let at=last;
    function focusSample(i,pin){
      at=Math.max(0,Math.min(i,last));
      const [sec,value]=samples[at];
      quotaSelection=pin?sec:null;
      const message=clock(sec)+' · 已用 '+rate(value)+'% · 剩余 '+rate(100-value)+'%';
      label.textContent=message;
      marker.style.left=(x(sec)/10)+'%';
      marker.style.top=(y(value)/1.3)+'%';
      plot.setAttribute('aria-valuenow',at);
      plot.setAttribute('aria-valuetext',message);
    }
    plot.setAttribute('aria-valuemax',last);
    function nearest(t){
      let lo=0,hi=last;
      while(lo<hi){const mid=(lo+hi)>>1;if(samples[mid][0]<t)lo=mid+1;else hi=mid;}
      return lo>0&&t-samples[lo-1][0]<=samples[lo][0]-t?lo-1:lo;
    }
    const pinned=quotaSelection!==null&&quotaSelection>=samples[0][0]&&quotaSelection<=samples[last][0];
    focusSample(pinned?nearest(quotaSelection):last,pinned);
    plot.onpointerdown=plot.onpointermove=e=>{
      const rect=plot.getBoundingClientRect();
      if(rect.width)focusSample(nearest(interval.start+(e.clientX-rect.left)/rect.width*(interval.end-interval.start)),true);
    };
    plot.onpointerleave=e=>{if(e.pointerType!=='touch')focusSample(last,false);};
    plot.onblur=()=>focusSample(last,false);
    plot.onkeydown=e=>{
      const keys={ArrowLeft:at-1,ArrowDown:at-1,ArrowRight:at+1,ArrowUp:at+1,Home:0,End:last};
      if(Object.prototype.hasOwnProperty.call(keys,e.key)){
        e.preventDefault();
        focusSample(keys[e.key],e.key!=='End');
      }
    };
    const reasons={ok:'可用',reserve:'保留额度',depleted:'额度用尽',pending:'等待请求结算',burst:'近期用量偏快',spacing:'等待下一组'};
    const rows=[];
    for(const [id,name] of quotaGroups){
      const limit=limits?.[id];
      if(!limit||!known(limit.floor)||!Object.prototype.hasOwnProperty.call(reasons,limit.reason))continue;
      const item=cell('li',''),state=cell('span',reasons[limit.reason]);
      state.dataset.open=String(limit.reason==='ok');
      let note='剩余需高于 '+rate(limit.floor)+'%';
      if(limit.reason==='reserve'&&known(limit.eligible_at)&&limit.eligible_at<interval.end)
        note+=' · 余量不变时，约 '+clock(limit.eligible_at)+' 达标';
      if(limit.reason==='spacing'&&known(limit.eligible_at))
        note+=' · 节流中，最早 '+clock(limit.eligible_at);
      if(limit.reason==='burst'&&known(limit.burst_limit))
        note+=' · 近 10 分钟已减少至少 '+rate(limit.burst_limit)+' 个百分点';
      item.append(cell('strong',name),state,cell('small',note));
      rows.push(item);
    }
    list.replaceChildren(...rows);
  }
  function showBenchmarkChecks(checks,asOf){
    const panel=$('benchmark-checks');
    if(!panel)return;
    const names={SPX:'标普 500 · 道富',DJI:'道琼斯工业 · 道富',IXIC:'纳斯达克综合 · 富达'};
    const status={pending_close:'待披露收盘日数据',reported:'已核实',partial:'仅部分指标可核实',
      not_disclosed:'来源未披露',unrecognized:'来源格式或基准待核对',fetch_failed:'采集失败',write_failed:'写入失败'};
    const items=Array.isArray(checks)?checks.filter(v=>names[v?.code] && status[v.status]):[];
    panel.hidden=!items.length;
    const stale=entry=>Date.parse(asOf)-Date.parse(entry.checked_at)>30*3600e3;
    const count=items.filter(v=>v.status!=='reported'||stale(v)).length;
    $('benchmark-checks-title').textContent='美股指数估值披露'+(count?' · '+count+' 项待跟进':'');
    $('benchmark-checks-rows').replaceChildren(...items.map(v=>row(names[v.code],[
      (stale(v)?'检查已过期 · ':'')+status[v.status],v.pe_date||'—',v.yield_date||'—',
      v.close_date||'月度披露',stamp(v.checked_at)])));
  }
  const quotePeriodIds=['quote-cadence-period','quote-quality-period'];
  let quoteView=null,quotePeriod='day';
  const quoteRows=stats=>quotePeriod==='day'?(stats?.windows?.day||stats?.groups):
    stats?.windows?.[quotePeriod]||stats?.periods?.[quotePeriod];
  function showCadence(stats,asOf){
    const names={indices:'大盘指数',industry:'交易所行业',sector:'板块目录',core:'核心股',universe:'全市场个股',
      estimated:'申万估算',ths:'同花顺成分等权',etf:'ETF 成交与报价 · 全量',etf_active:'ETF · 当日成交额达 1 亿',
      etf_other:'ETF · 有成交未达 1 亿',etf_zero:'ETF · 零成交',etf_unknown:'ETF · 成交口径待核实'};
    const all=Array.isArray(stats?.groups)?stats.groups.filter(g=>g&&Object.hasOwn(names,g.group)):[];
    const rows=quoteRows(stats);
    const series=Array.isArray(rows)?rows.filter(g=>g&&Object.hasOwn(names,g.group)):[];
    $('quote-cadence').hidden=!all.length;
    $('quote-cadence-title').textContent='行情实际发布间隔'+(all.length?' · '+stats.day:'');
    const clock=t=>known(t)&&t<4102444800?stamp(new Date(t*1000).toISOString()).slice(-8):'—';
    const seconds=t=>known(t)?count(t)+' 秒':'—';
    const live=all.filter(g=>known(g.monitored)&&g.monitored>0&&known(g.fresh60)&&g.fresh60<=g.monitored);
    const freshness=$('quote-freshness');
    freshness.hidden=!live.length;
    freshness.textContent=live.length?'截至 '+stamp(asOf).slice(-8)+'，近 60 秒有新报价　'+live.map(g=>names[g.group]+' '+count(g.fresh60)+' / '+count(g.monitored)).join('　·　'):'';
    $('quote-cadence-rows').replaceChildren(...series.map(g=>row(names[g.group],[
      g.pairs?seconds(g.median)+' / '+seconds(g.p95):'—',known(g.within60)?rate(g.within60)+'%':'—',seconds(g.lag90),
      clock(g.from_at)+' – '+clock(g.last_at),count(g.updates),count(g.pairs),
      [g.repeated,g.regressed,g.carried].map(count).join(' / ')
    ])));
    if(all.length&&!series.length)$('quote-cadence-rows').replaceChildren(row(
      stats?.window_partial?'旧记录未分段':'本时段暂无发布记录',Array(7).fill('—')));
  }
  function captureNote(){
    const box=$('capture-state'),info=quoteView?.capture;
    box.hidden=!info;
    if(!info){box.textContent='';return;}
    const now=usageClock?usageClock.now+Math.max(0,Date.now()-usageClock.received):Date.now();
    const at=Date.parse(info.checked_at);
    const stale=info.state==='stale'||Number.isFinite(at)&&now-at>=90000;
    const labels={boards:'板块采样',intraday:'个股分时',watches:'访问队列',cleanup:'旧数据清理'};
    const failed=(Array.isArray(info.failed)?info.failed:[]).filter(k=>Object.hasOwn(labels,k)).map(k=>labels[k]);
    const head=stale?'分时任务状态超过 90 秒未更新':failed.length?failed.join('、')+'暂时异常':
      info.state==='ok'&&Number.isFinite(at)?'分时任务正常':'等待分时任务状态';
    const parts=[head];
    if(Number.isFinite(at))parts.push('最近检查 '+stamp(info.checked_at).slice(5));
    if(info.board_at)parts.push('同花顺最近报价 '+stamp(info.board_at).slice(5));
    if(!stale&&known(info.recent_boards)){
      parts.push(info.recent_boards?'近 3 分钟有报价 '+count(info.recent_boards)+' 个板块':'近 3 分钟尚无有效板块报价');
    }
    hint('capture-state',parts.join(' · '),stale||!!failed.length||info.recent_boards===0);
  }
  function showQuotePanels(data){
    quoteView=data;
    captureNote();
    if(!data)quotePeriod='day';
    for(const id of quotePeriodIds)$(id).value=quotePeriod;
    showCadence(data?.publication,data?.at);
    const quotes=data?.quality;
    const feeds={rt_idx_k:'指数',rt_k:'个股',rt_etf_k:'ETF'};
    const records=quoteRows(quotes);
    const feedGroups=Array.isArray(records)?records.filter(g=>g&&Object.hasOwn(feeds,g.api)):[];
    $('quote-quality').hidden=!quotes?.groups?.length;
    $('quote-quality-title').textContent='盘中行情请求 · '+stamp(quotes?.through).slice(0,16);
    $('quote-quality-rows').replaceChildren(...feedGroups.map(g=>row(feeds[g.api]+(g.route==='primary'?' · 主源':' · 历史备用'),[
      count(g.ok)+' / '+count(g.requests),count(g.timeout),count(g.limited),count(g.empty),count(g.invalid),
      count(g.other),timeCost(g.median_ms)+' / '+timeCost(g.p90_ms)
    ])));
    if(quotes?.groups?.length&&!feedGroups.length)$('quote-quality-rows').replaceChildren(row('本时段暂无已结束的请求',Array(7).fill('—')));
  }
  for(const id of quotePeriodIds)$(id).addEventListener('change',()=>{
    quotePeriod=$(id).value;
    showQuotePanels(quoteView);
  });
  const boardHistory={older:'超过 30 天',recent:'近 30 天有记录',no_history:'站内无历史'};
  let recoveryBoardRows=[],boardSignature='',weekSignature='';
  function filterRecoveryBoards(){
    const mode=$('recovery-choose').value||'all';
    const term=$('recovery-search').value.normalize('NFKC').trim().toLowerCase();
    const selected=recoveryBoardRows.filter(v=>
      (mode==='all'||v.history===mode||(mode==='none'&&v.points===0))&&
      (!term||[v.name||'',v.code].some(t=>t.normalize('NFKC').toLowerCase().includes(term))));
    $('recovery-shown').textContent=count(selected.length)+' / '+count(recoveryBoardRows.length)+' 个';
    const nodes=selected.map(v=>row(v.name||v.code,[v.code,boardHistory[v.history]||'—',
      count(v.open_days),v.last_daily||'—',v.points===0?'无':count(v.points),v.last_exact?stamp(v.last_exact):'未单查']));
    $('recovery-boards-rows').replaceChildren(...(nodes.length?nodes:[row('无匹配板块',Array(6).fill('—'))]));
  }
  $('recovery-choose').addEventListener('change',filterRecoveryBoards);
  $('recovery-search').addEventListener('input',event=>{if(!event.isComposing)filterRecoveryBoards();});
  $('recovery-search').addEventListener('compositionend',filterRecoveryBoards);
  function showRecoveryDetails(recovery){
    const windows=recovery?.windows||[], earlier=JSON.stringify(windows);
    const rows=recovery?.boards||[], signature=JSON.stringify(rows);
    $('recovery-week').hidden=!windows.length;
    if(weekSignature!==earlier){
      weekSignature=earlier;
      const labels={running:'核对中',partial:'部分完成',failed:'失败',ready:'已核对',exited:'进程完成',interrupted:'中断'};
      const render=({day,slots})=>{
        const tr=row(day.slice(5),[]);
        tr.children[0].title=day;
        for(const hour of [19,20,21]){
          const v=slots[hour],busy=Object.values(v?.issues||{}).includes('database_busy');
          const td=cell('td',busy&&v?.status==='failed'?'写锁失败':labels[v?.status]||'—');
          if(v){
            td.dataset.error=String(['failed','partial','interrupted'].includes(v.status));
            const seconds=known(v.seconds)?Math.floor(v.seconds/60)+'分'+String(v.seconds%60).padStart(2,'0')+'秒':'';
            const extra=known(v.missing)?'余 '+count(v.missing)+' 项':'';
            if(seconds||extra)td.append(cell('small',[seconds,extra].filter(Boolean).join(' · ')));
            td.title=[stamp(v.at),v.finished_at&&stamp(v.finished_at),v.origin==='journal'?'系统日志':'核对回执'].filter(Boolean).join(' / ');
          }
          tr.append(td);
        }
        return tr;
      };
      $('recovery-week-rows').replaceChildren(...windows.map(render));
    }
    $('recovery-boards').hidden=!rows.length||!!(recovery?.attempts?.day&&recovery.attempts.day!==recovery.day);
    if(rows.length){
      const total=rows.length===recovery.boards_pending&&rows.every(v=>known(v.open_days))?sum(rows,'open_days'):null;
      $('recovery-boards-title').textContent='同花顺 · '+count(recovery.boards_pending??rows.length)+' 个板块缺日线'+
        (total?' · 历史合计 '+count(total)+' 条待核':'');
      const next=Date.parse(recovery.next_check)>Date.now()?'下次全量核对预计从 '+stamp(recovery.next_check)+' 开始。':'';
      $('recovery-boards-note').textContent=(recovery.boards_pending>rows.length?'优先列出 '+rows.length+' 个。':'')+next+
        '长期缺失的板块分批单查。仅统计成分股覆盖达 80% 的估算点，正式日线仍待核实。';
    }
    if(signature!==boardSignature){
      recoveryBoardRows=rows;
      boardSignature=signature;
      filterRecoveryBoards();
    }
  }
  function showRecoveries(recovery){
    const checks=Array.isArray(recovery?.checks)?recovery.checks:[];
    const attempts=recovery?.attempts, runs=attempts?.runs||[], latest=runs.at(-1);
    showRecoveryDetails(recovery);
    $('recovery-runs').hidden=!checks.length&&!runs.length&&!recovery?.windows?.length;
    if($('recovery-runs').hidden)return;
    const labels={running:'核对中',partial:'部分完成',ready:'已核对',failed:'失败',interrupted:'未完成'};
    const reasons={queue_busy:'写入排队',not_ready:'尚未就绪',database_busy:'数据库繁忙',database_error:'数据库异常',unavailable:'暂时不可用',deferred:'已延后'};
    const steps={minutes:'分时',ledger:'日线核销',sweep:'本轮任务',daily:'日线补采',valuation:'估值补采'};
    const status=e=>[(e.local?'本地复查 · ':'')+(labels[e.status]||'已核对'),...Object.entries(e.issues||{}).map(([k,v])=>steps[k]+reasons[v])].join(' · ');
    const current=attempts?.day||recovery.day, words=[];
    const title=$('recovery-runs-title');
    const online=runs.findLast(e=>e.local===false), lastIssue=e=>['partial','failed','interrupted'].includes(e?.status);
    const both=online?.status==='ready'&&latest?.local&&latest.status==='ready';
    title.textContent=['盘后补采',current,both?'在线核对与本地复查完成':online?'在线'+status(online):null,
      !both&&latest&&latest!==online?status(latest):null].filter(Boolean).join(' · ');
    title.classList.toggle('negative',lastIssue(online)||lastIssue(latest));
    const sameDay=current===recovery.day, all=new Map((sameDay?checks:[]).map(e=>[e.at,e]));
    for(const entry of runs)all.set(entry.at,{...all.get(entry.at),...entry});
    $('recovery-runs-rows').replaceChildren(...Array.from(all.values()).sort((a,b)=>Date.parse(a.at)-Date.parse(b.at)).map(e=>row(stamp(e.at),[
      status(e),count(e.new),count(e.missing),count(e.suspensions),count(e.exact),known(e.minute_gaps)?count(e.minute_gaps):'—'
    ])));
    if(attempts?.last_success)words.push('最近成功的在线核对始于 '+stamp(attempts.last_success)+'。');
    if(attempts?.last_local_success)words.push('最近成功的本地复查始于 '+stamp(attempts.last_local_success)+'。');
    const last=sameDay&&checks.at(-1);
    $('recovery-method').hidden=!last;
    if(!last){
      $('recovery-runs-note').textContent=words.join('')+'本交易日还没有完整的日线统计。';
      return;
    }
    const detail=words.splice(0);
    if(latest&&latest.at!==last.at)words.push('以下数据截至 '+stamp(last.at)+'。');
    if(recovery.latest_only)words.push('旧版仅保留最后一轮核对结果。');
    const missing=[['ths','同花顺板块'],['exchange_sector','交易所行业'],['sw','申万行业'],['stock','个股'],['index','大盘指数']]
      .map(([key,name])=>[name,last.missing_by_kind?.[key]]).filter(([,n])=>known(n)&&n>0);
    if(missing.length&&missing.reduce((sum,[,n])=>sum+n,0)===last.missing)
      words.push('末轮待核日线有'+missing.map(([name,n])=>name+' '+count(n)+' 项').join('、')+'。');
    const est=last.ths_estimates;
    if(est&&last.missing_by_kind?.ths>0)
      words.push(count(est.full)+' 个同花顺板块有至少 240 个分时估算点，'+
        (est.partial?count(est.partial)+' 个有部分分时点，':'')+count(est.unavailable)+' 个暂无有效估算。');
    if(known(recovery.daily_pending)&&recovery.daily_pending<last.missing)
      words.push('此后已核销 '+count(last.missing-recovery.daily_pending)+' 项，日线账本剩余 '+count(recovery.daily_pending)+' 项。');
    if(known(last.recent)&&last.missing>0)detail.push('缺正式日线的标的中，近 30 天有记录 '+count(last.recent)+' 个，超过 30 天无更新 '+count(last.older)+' 个，站内无历史 '+count(last.no_history)+' 个。');
    if(last.delisted>0)detail.push('另有 '+count(last.delisted)+' 只股票在该交易日前已退市。');
    detail.push('全天停牌的股票单列。分时估算要求成分股覆盖率至少 80%，不能代替正式日线。');
    detail.push('分钟点只统计大盘和交易所行业指数，按各轮核对时的缺失数记录。');
    if(recovery.minutes_complete)words.push(last.minute_gaps>0?'末轮所缺的 '+count(last.minute_gaps)+' 个指数分钟点此后已补齐。':'受检指数分时已齐。');
    if(Date.parse(recovery.next_check)>Date.now())detail.push('下次全量核对预计从 '+stamp(recovery.next_check)+' 开始。');
    $('recovery-explanation').replaceChildren(...detail.map(s=>cell('li',s)));
    $('recovery-runs-note').textContent=words.join('');
  }
  function showWindows(plan){
    const panel=$('quota-windows');
    if(!panel)return;
    const current=plan?.sampling,rows=(plan?.closed_windows||[]).filter(w=>known(w.start)&&known(w.end)).slice(-8).reverse();
    const local=s=>stamp(new Date(s*1000).toISOString());
    const short=s=>local(s).slice(11,16);
    const longest=w=>w.gaps>0?(w.longest_gap>=60?rate(Math.round(w.longest_gap/6)/10)+' 分钟':count(w.longest_gap)+' 秒'):'无';
    const interval=w=>known(w.max_interval)?'最长间隔 '+rate(w.max_interval)+' 秒 · 超过 45 秒 '+count(w.late_intervals)+' 次':'';
    panel.hidden=!current&&!rows.length;
    $('quota-health').textContent=current?'最近一期有效采样 '+count(current.samples)+' 次 · '+short(current.first_at)+' 至 '+short(current.last_at)+
      (interval(current)?' · '+interval(current):'')+' · 最长空档 '+longest(current)+(current.increases?' · 剩余比例回升 '+count(current.increases)+' 次':''):'';
    $('quota-windows-rows').replaceChildren(...rows.map(w=>row(local(w.start).slice(5,16)+' – '+short(w.end),[
      rate(w.initial)+'% → '+rate(w.remaining)+'%'+(w.increases?' · 有回升':''),rate(w.minimum)+'%',count(w.samples),interval(w)||'—',longest(w),
      count(w.requests),known(w.requests)?count(w.token_receipts)+' / '+count(w.requests):'—',count(w.total_tokens)
    ])));
    panel.querySelector?.('table')?.toggleAttribute?.('hidden',!rows.length);
  }
  // A failed refresh or a suspended tab must not keep an old balance in
  // the current window. Measure age from the server, not the device's clock.
  let quotaExpiry=null,usageClock=null;
  // The API can keep serving the same atomic snapshot after its writer stops.
  // A 200 response must not reset the age of an unchanged or older reading.
  function usageTime(stamp,served,started){
    const received=Date.now();
    const elapsed=Math.max(0,received-started);
    const previous=usageClock?usageClock.now+Math.max(0,received-usageClock.received):0;
    // HTTP Date has second precision. Bound the age conservatively and keep
    // tracking elapsed time if a proxy omits Date or repeats the last response.
    const now=Math.max(previous,Number.isFinite(served)?served+999+elapsed:0,
      Number.isFinite(stamp)?stamp+elapsed:0);
    usageClock={now,received};
    return now;
  }
  function clearQuotaExpiry(){
    if(quotaExpiry)clearTimeout(quotaExpiry.timer);
    quotaExpiry=null;
  }
  function expireQuota(force=false){
    const state=quotaExpiry;
    if(!state||(!force&&Date.now()<state.deadline))return;
    clearQuotaExpiry();
    showPlan({...state.plan,fresh:false},true);
    showPlanStages({});
    showProgress({progress:state.progress});
    renderRolling();
  }
  function displayQuota(minimax,now){
    clearQuotaExpiry();
    const {plan,progress}=minimax,interval=plan?.interval;
    const end=Math.min(interval?.end*1000,plan?.checked_at*1000+150000,
      known(plan?.weekly?.end)?plan.weekly.end*1000:Infinity);
    const fresh=!!(plan?.fresh&&interval?.start*1000<=now&&plan.checked_at*1000<=now+3000&&now<end);
    const shown=plan&&{...plan,fresh};
    showPlan(shown,!!plan?.fresh&&!fresh);
    showPlanStages(minimax);
    showProgress({progress,plan:shown});
    if(fresh){
      const delay=Math.ceil(end-now);
      const state={plan,progress,deadline:Date.now()+delay};
      quotaExpiry=state;
      state.timer=setTimeout(()=>{if(quotaExpiry===state)expireQuota(true);},delay);
    }
  }
  function showPlan(plan,expiredHere=false){
    showWindows(plan);
    const box=$('model-plan'),bar=$('quota-meter');
    if(!box)return;
    const interval=plan?.interval,slots=plan?.available;
    const valid=known(interval?.remaining)&&interval.remaining<=100&&known(interval.end)&&known(plan?.checked_at);
    const issue=plan?.poll_error;
    const reason={network:'连接失败',response:'响应格式异常',provider:'服务端未返回用量',window:'时间窗或百分比异常',auth:'认证失败',storage:'本机存储异常'};
    const failure=issue&&known(issue.at)&&known(issue.failures)&&Object.hasOwn(reason,issue.reason)?
      '最近采样 '+stamp(new Date(issue.at*1000).toISOString())+' · '+reason[issue.reason]+' · 连续 '+count(issue.failures)+' 次':'';
    box.hidden=!valid&&!failure;
    planHours=0;
    $('quota-rate').textContent='';
    if(!valid){
      showCurve(null);
      $('quota-title').textContent=failure?'等待首次有效读数':'';
      $('quota-window').textContent=failure;
      $('quota-tasks').textContent=failure?'后台生成已暂缓，行情采集仍独立运行。':'';
      bar.hidden=true;
      bar.value=0;
      return;
    }
    const at=sec=>stamp(new Date(sec*1000).toISOString());
    const fresh=plan.fresh;
    if(fresh)planHours=Math.round((interval.end-interval.start)/3600);
    showCurve(fresh?plan:null);
    bar.hidden=!fresh;
    bar.value=fresh?interval.remaining:0;
    $('quota-title').textContent=fresh?'剩余 '+rate(interval.remaining)+'% · 已用 '+rate(interval.used)+'%':'等待新读数';
    const active=fresh&&plan.in_flight?' · '+count(plan.in_flight)+' 次请求处理中':'';
    const weekly=fresh&&plan.weekly?' · 本周剩余 '+rate(plan.weekly.remaining)+'%':'';
    $('quota-window').textContent='官方用量更新于 '+at(plan.checked_at)+(fresh?' · 本期 '+planHours+' 小时 · 窗口结束 '+at(interval.end)+weekly+active:'')+(failure?' · '+failure:'');
    const paused=quotaGroups.filter(([id])=>slots?.[id]===false).map(([,label])=>label);
    const pace=plan.recent;
    const protection=plan.pace==='reserve'?'已为对话保留额度，自动回答调至中档，行情与周报调至低档':
      plan.pace==='fast'?'用量偏快，资讯、公告、研报摘要、周报及选工具的自动档降至低档':'';
    if(fresh&&pace?.seconds>=30&&known(pace.drop)){
      const elapsed=pace.seconds<60?count(pace.seconds)+' 秒':rate(Math.round(pace.seconds/6)/10)+' 分钟';
      $('quota-rate').textContent='最近 '+elapsed+' · 账户额度减少 '+rate(pace.drop)+' 个百分点';
    }
    if(fresh&&protection&&slots?.chat)$('quota-rate').textContent+=($('quota-rate').textContent?' · ':'')+protection+'，手选档位保留';
    $('quota-tasks').textContent=expiredHere?'当前读数已过期，等待新读数核对余量和调度状态。':
      !fresh?'额度暂未确认，后台生成暂缓，行情采集仍独立运行。':
      !slots?.chat?'当前套餐额度已用尽，助手仍可直接查阅站内数据。':
      paused.length?'额度调度 · 暂缓'+paused.join('、'):'额度充足 · 所有环节按优先级错峰运行';
  }
  function showPlanStages(data){
    const stats=planHours&&data.rolling?.plan;
    const items=Object.entries(stats?.scopes||{}).filter(([,s])=>s.requests>0)
      .sort((a,b)=>(b[1].total_tokens||0)-(a[1].total_tokens||0)||b[1].requests-a[1].requests);
    $('quota-stages').hidden=!items.length;
    $('quota-usage').replaceChildren(...items.map(([scope,r])=>row(data.scope_labels?.[scope]||scope,[
      Object.entries(r.efforts||{}).map(([k,n])=>(effortLabels[k]||k)+' '+count(n)).join(' / ')||'—',
      count(r.accepted)+' / '+count(r.requests),count(r.input_tokens),count(r.output_tokens),count(r.total_tokens),rejectedUsage(r),timeCost(r.median_ms)+' / '+timeCost(r.p90_ms)
    ])));
    const costly=items.filter(([,s])=>s.failed_tokens>0).sort((a,b)=>b[1].failed_tokens-a[1].failed_tokens)[0];
    const focus=costly&&items.length>1?'未通过请求中，'+(data.scope_labels?.[costly[0]]||costly[0])+'用量最高，计 '+count(costly[1].failed_tokens)+' Token。':'';
    const rejected=stats?.failed?'未通过 '+count(stats.failed)+' 次，'+
      (stats.failed_token_receipts?'已收到 '+rejectedUsage(stats)+' Token。':'暂无 Token 回执。')+
      (stats.failed_samples?count(stats.failed_samples)+' 次计时累计 '+timeCost(stats.failed_ms)+'。':'')+focus:'';
    $('quota-stats').textContent=!items.length?'':'已收到 '+count(stats.token_receipts)+' / '+count(stats.requests)+
      ' 次 Token 回执。'+rejected+'本站 Token 合计包含未通过请求，无法换算套餐百分比。';
  }
  function showDelays(progress){
    const table=$('news-delay-rows');
    if(!table)return;
    const items=(progress?.news_delays||[]).filter(v=>known(v.samples)&&v.samples>0);
    const day=progress?.news?.day;
    const duration=value=>{
      if(!known(value))return '—';
      const minutes=Math.floor(value/60),seconds=value%60;
      return minutes?(count(minutes)+' 分'+(seconds?' '+count(seconds)+' 秒':'')):count(seconds)+' 秒';
    };
    const short=value=>{
      const label=stamp(value);
      return day&&label.slice(0,10).replaceAll('/','-')===day?label.slice(-8):label;
    };
    const polls=progress?.news_polls||[];
    const stages=progress?.delivery||[];
    $('coverage-delays').hidden=!items.length&&!polls.length&&!stages.length;
    $('news-stages').hidden=!stages.length;
    const timing=(v,total)=>{
      if(!v?.n||!known(v.median))return '—';
      const value=v.median<1?'<1 秒':duration(Math.round(v.median));
      return value+(v.n<total?'（'+count(v.n)+' 条）':'');
    };
    $('news-stages-rows').replaceChildren(...stages.map(v=>row(v.source+(v.lane==='repair'?' · 补采':' · 常规'),
      [count(v.samples),...['arrival','admission','file','digest'].map(k=>timing(v[k],v.samples))])));
    $('news-delay-table').hidden=!items.length;
    $('news-polls').replaceChildren(...polls.map(v=>{
      const item=cell('li','');
      const title=cell('strong',v.source);
      const tail=v.state==='error'?'本次请求未取得有效数据':
        '接口最新 '+short(v.latest)+' · 有效 '+count(v.valid)+' · 本次收录或补全 '+count(v.added)+(v.state==='partial'?' · 部分返回':'');
      item.append(title,cell('span','查询于 '+short(v.checked)),cell('small',tail));
      return item;
    }));
    $('news-delay-day').textContent=items.length?[day,'各来源已收录的最新快讯及当日耗时'].filter(Boolean).join(' · '):'';
    const titles=items.length?Array.from($('news-delay-table').querySelectorAll('thead th'),th=>th.textContent):[];
    table.replaceChildren(...items.map(v=>{
      const item=row(v.source,[count(v.samples),short(v.published),short(v.received),
        duration(v.latest),duration(v.median),duration(v.p90)]);
      Array.from(item.cells).forEach((cell,i)=>{if(i)cell.dataset.label=titles[i]});
      return item;
    }));
  }
  let queueView=null,deliveryView=null;
  const queueNames={announcements:'公告',reports:'研报'};
  const sessionNames={trading:'盘中',off_hours:'工作日盘外',weekend:'周末'};
  const laneReasons={ok:'可按排期执行',reserve:'优先保障提问和快讯',depleted:'本期可用额度不足',
    pending:'等待在途任务结算',burst:'近期消耗较快',spacing:'两批需错开',peer:'另一队列优先',
    idle:'未收到新的待办',unknown:'等待有效额度读数'};
  const stampShort=value=>stamp(value).slice(5,16);
  const receipt=(a,b)=>count(a)+' / '+count(b);
  const epochClock=seconds=>known(seconds)&&seconds<4102444800?stampShort(new Date(seconds*1000).toISOString()):'';
  function renderQueueDays(){
    const current=queueView?.[$('queue-select').value];
    const days=Array.isArray(current?.days)?current.days.slice(0,7):[];
    $('queue-range').textContent=current?'自 '+stampShort(current.first_at)+' 记录 · 更新于 '+stampShort(current.as_of):
      queueView?'该队列还没有可核对的记录':'';
    const delta=n=>Number.isFinite(n)?(n>0?'+':'')+numbers.format(n):'—';
    $('queue-days').replaceChildren(...days.map(d=>{
      const work=Number.isFinite(d.work_net)?d.work_net:
        [d.added,d.reopened,d.completed].every(known)?d.added+d.reopened-d.completed:null;
      const line=row(d.day,[count(d.added),count(d.completed),count(d.failed),count(d.reopened),count(d.expired),
        delta(work),delta(d.net),d.important_received_today>0?receipt(d.important_same_day,d.important_received_today):'—']);
      line.dataset.net=work>0?'up':work<0?'down':'';
      return line;
    }));
    $('queue-retries').replaceChildren(...days.map(d=>row(d.day,[receipt(d.failed_receipts,d.failed_batches),
      count(d.failed_tokens),count(d.retries),receipt(d.retry_receipts,d.retry_batches),count(d.retry_tokens),count(d.upgraded)])));
  }
  function showQueues(queues,plan){
    queueView=queues||null;
    const keys=Object.keys(queueNames).filter(k=>known(queues?.[k]?.pending));
    const lanes=keys.map(k=>{
      const stats=queues[k],lane=plan?.fresh?plan.lanes?.[k]:null;
      const li=cell('li','');
      const head=cell('div','');
      head.append(cell('strong',queueNames[k]),cell('b',count(stats.pending)+' 篇待处理'));
      const state=stats.pending===0?'当前无待办':lane?.in_flight?'正在处理本批':
        lane?.reason==='idle'?'待采集任务确认排期':laneReasons[lane?.reason]||laneReasons.unknown;
      const gate=[state,known(lane?.floor)?'额度预留 '+rate(lane.floor)+'%':null,
        known(lane?.eligible_at)?'下次检查 '+epochClock(lane.eligible_at):null].filter(Boolean);
      const ready=cell('span',gate.join(' · '));
      ready.dataset.ready=String(lane?.reason==='ok');
      const oldest=stats.oldest_at?stampShort(stats.oldest_at)+' 入队':stats.oldest?'披露于 '+stats.oldest:'';
      const today=stats.days?.[0];
      const summary=today?.day&&today.day===stats.as_of?.slice(0,10)?
        '当日新增 '+count(today.added)+' · 已完成 '+count(today.completed)+' · 到期移出 '+count(today.expired):null;
      const info=['已到排期 '+count(stats.due),'重要待办 '+count(stats.important_pending),'暂缓 '+count(stats.blocked),
        oldest?'最早待办 '+oldest:null].filter(Boolean);
      li.append(head);
      if(summary)li.append(cell('small',summary));
      if(known(stats.untried)&&known(stats.attempted_pending)&&known(stats.retry_due)){
        li.append(cell('small','尚未处理 '+count(stats.untried)+' 篇 · 已尝试仍待完成 '+count(stats.attempted_pending)
          +' 篇，其中 '+count(stats.retry_due)+' 篇已到重试时间'));
      }
      li.append(cell('small',info.join(' · ')),ready);
      return li;
    });
    $('queue-lanes').replaceChildren(...lanes);
    $('queue-health').hidden=!lanes.length;
    const picker=$('queue-select');
    if(!keys.includes(picker.value))picker.value=keys[0]||'announcements';
    renderQueueDays();
  }
  function renderSessions(){
    const selection=$('delivery-select').value;
    const rows=(deliveryView?.by_session||[]).filter(v=>v&&Object.hasOwn(sessionNames,v.session)&&
      (!selection||selection==='all'||selection===v.session));
    const lag=seconds=>!known(seconds)?'—':seconds<1?'<1秒':
      seconds<60?count(seconds)+'秒':seconds<3600?(seconds/60).toFixed(1)+'分':(seconds/3600).toFixed(1)+'时';
    const time=v=>v?.n?[lag(v.median),lag(v.p90)].join(' / '):'—';
    const items=rows.map(v=>row(v.source+' · '+sessionNames[v.session],[count(v.polls),
      receipt(v.candidates,v.admitted),receipt(v.projected,v.included),time(v.arrival),time(v.admission),
      time(v.file),time(v.digest)]));
    if(!rows.length&&deliveryView)items.push(row('暂无该时段的样本',Array(7).fill('—')));
    $('delivery-days').replaceChildren(...items);
  }
  function showDelivery(data){
    deliveryView=data||null;
    const alerts=(data?.alerts||[]).filter(v=>v?.rounds>=2&&v?.pending>0&&['queue','file'].includes(v.kind));
    const text=alerts.map(v=>v.source+' '+count(v.pending)+' 条'+(v.kind==='queue'?'已返回待入库':'已入库待发布')+
      '，最长 '+count(v.rounds)+' 轮，最早 '+stampShort(v.oldest)).join('。');
    hint('news-stall',text,!!text);
    $('news-stall').hidden=!text;
    $('delivery-health').hidden=!data;
    $('delivery-window').textContent=data?'截至 '+data.through+' 的 '+count(data.days)+' 个自然日':'';
    const brief=data?.brief;
    const figures=brief&&known(brief.before_chars)&&known(brief.sent_chars)?
      '，同批材料由 '+count(brief.before_chars)+' 字符变为 '+count(brief.sent_chars)+' 字符':'';
    $('delivery-savings').textContent=brief?'当日摘要更新 '+count(brief.updates)+' 次，新增 '+count(brief.fresh)+
      ' 条，快讯和政策引用分别为 '+count(brief.news_refs)+'、'+count(brief.policy_refs)+' 次'+figures+
      '。实际 Token 消耗见用量回执。':'';
    renderSessions();
  }
  $('queue-select').addEventListener('change',renderQueueDays);
  $('delivery-select').addEventListener('change',renderSessions);
  function showProgress({progress,plan}){
    showQueues(progress?.queues,plan);
    showDelivery(progress?.news_health);
    showDelays(progress);
    const list=$('model-coverage'),rows=[];
    if(!list)return;
    const fresh=plan?.fresh;
    const span=r=>r?.day||(r?.start===r?.through?r?.start:[r?.start,r?.through].filter(Boolean).join(' 至 '));
    function add(label,r,ready,group,notes,missing='未解读'){
      if(!known(r?.total)||!known(ready)||ready>r.total)return;
      const left=r.total-ready;
      const item=cell('li',''),detail=cell('div',''),figures=cell('div','');
      detail.append(cell('strong',label),cell('small',span(r)||''));
      figures.append(cell('b',count(ready)+' / '+count(r.total)));
      if(r.total){
        const meter=cell('progress','');
        meter.max=r.total;meter.value=ready;meter.setAttribute('aria-label',label);
        figures.append(meter,cell('span',rate(left?Math.min(99.9,Math.round(ready/r.total*1000)/10):100)+'%'));
      }
      if(left)notes.push(missing+' '+count(left));
      const separate=group==='batch'&&plan?.lanes?.[label.includes('研报')?'reports':'announcements'];
      if(left&&fresh&&!separate&&plan.available?.[group]===false){
        const grouped=group==='stream'&&plan.available.briefs&&plan.available.digest&&left-(r.singles||0)>=3;
        notes.push(grouped?'单条暂缓，可合并处理至少 3 条符合条件的快讯':'因额度暂缓');
      }
      if(r.complete===false)notes.push('仍在收录');
      item.append(detail,figures,cell('small',notes.filter(Boolean).join(' · ')));
      rows.push(item);
    }
    const n=progress?.news;
    add('今日快讯汇总',n,n?.included,'digest',[
      known(n?.originals)?'直接取原文 '+count(n.originals):null,n?.updated?'更新于 '+stamp(n.updated):null
    ],'未汇总');
    add('今日逐条快讯',n,n?.ready,'stream',[n?.singles?'转为单条处理 '+count(n.singles):null]);
    for(const [key,label] of [['announcements','最近发布日公告'],['week','本周公告']]){
      const r=progress?.[key];
      const partial=known(r?.covered_days)&&r.covered_days<r.coverage_days;
      add(label,r,r?.ready,'batch',[known(r?.originals)?'基于原文 '+count(r.originals):null,
        known(r?.title)?'仅据标题 '+count(r.title):null,known(r?.sample)?'最近一批取样 '+count(r.sample):null,
        known(r?.covered)?'已确认送入总括 '+count(r.covered)+(partial?'（有记录 '+receipt(r.covered_days,r.coverage_days)+' 日）':''):null,
        r?.oldest?'最早未解读 '+r.oldest:null]);
    }
    const all=progress?.report_dates?.all,latest=progress?.report_dates?.latest;
    add('全库研报摘要',progress?.reports,progress?.reports?.ready,'batch',[
      latest?.through?'最近发布日 '+latest.through+' 已摘要 '+count(latest.ready)+' / '+count(latest.total):null,
      all?.oldest?'最早未摘要 '+all.oldest:null,
      known(all?.pdf)?'据 PDF 节选 '+count(all.pdf):null,known(all?.abstract)?'据机构摘要 '+count(all.abstract):null
    ],'未摘要');
    list.replaceChildren(...rows);
    $('model-progress').hidden=!rows.length;
  }
  function displayUsage({data,served},started){
    if(data.schema_version!==1 || !data.primary || !data.minimax || !data.coverage)throw Error('用量统计暂不可用。');
    const {primary,minimax,coverage}=data,history=minimax.historical||{};
    const snapshot=Date.parse(data.as_of),now=usageTime(snapshot,served,started);
    const stalled=!Number.isFinite(snapshot)||now-snapshot>=150000;
    displayQuota(minimax,now);
    hint('status',stalled?'统计快照未更新，仍显示上次成功统计。':'',stalled);
    const status=minimax.recovery;
    const description={waiting:'预计可重试时间 '+stamp(status?.retry_at),checking:'一个任务正在验证恢复情况',
      eligible:'等待下一次实际请求验证恢复情况'};
    $('model-availability').textContent=!status||status.state==='open'?'':
      [status.reason,status.origin,status.attempts>1?'连续 '+status.attempts+' 次':null,description[status.state]]
        .filter(Boolean).join(' · ');
    rolling=minimax.rolling||{};
    options('rolling-stage',[['all','全部环节'],...Object.entries(minimax.scope_labels||{})],$('rolling-stage').value);
    renderRolling();
    const saved=[history.news_analysis,history.training_labels].filter(r=>r && typeof r==='object');
    const tokens=saved.filter(r=>known(r.usage_responses) && r.usage_responses>0);
    $('as-of').textContent='最近更新 '+stamp(data.as_of)+' · 北京时间';
    $('relay-total').textContent=count(primary.cumulative?.requests);
    const costs=primary.latency;
    $('relay-latency').textContent=costs?.samples?'行情与资讯主接口 · 最近 '+count(costs.samples)+' 次已计时调用，中位 '+timeCost(costs.median_ms)+'，P90 '+timeCost(costs.p90_ms)+'，最慢 '+timeCost(costs.high_ms):'';
    showQuotePanels({publication:data.relay?.publication_timing,quality:data.relay?.intraday_quality,capture:data.relay?.capture,at:data.as_of});
    const checks=Array.isArray(data.relay?.freshness)?data.relay.freshness:[];
    if($('feed-checks')){
      $('feed-checks').hidden=!checks.length;
      const names={ready:'正常',warming:'等待首批',late:'延迟',missing:'缺少观测'};
      const delayed=checks.filter(item=>['late','missing'].includes(item.status));
      $('feed-title').textContent='采集时效 · '+checks.length+' 项'+(delayed.length?' · 待检查 '+delayed.map(i=>i.name).join('、'):'');
      $('feed-rows').replaceChildren(...checks.map(item=>{
        const date=item.latest?(item.expected?item.latest:stamp(item.latest)):'—';
        return row(item.name,[names[item.status]||'待核对',date,item.expected||item.limit+' 秒',
          item.total?item.fresh+' / '+item.total:'—']);
      }));
    }
    showRecoveries(data.relay?.recovery_runs);
    showBenchmarkChecks(data.relay?.benchmark_checks,data.as_of);
    $('relay-now').textContent=count(primary.rolling_60s);
    $('relay-limit').textContent=known(primary.limit_per_minute)?'共享上限 '+count(primary.limit_per_minute)+' 次 / 60 秒':'';
    $('model-count').textContent=count(sum(saved,'requests'));
    $('model-tokens').textContent=count(sum(tokens,'total_tokens'));
    $('token-split').textContent=tokens.length?'输入 '+count(sum(tokens,'input_tokens'))+' · 输出 '+count(sum(tokens,'output_tokens')):'暂无用量回执';
    $('historical-note').textContent='行情与资讯请求按实际发往主接口的次数累计。模型 Token 按回执统计。';
    const end=Date.parse(data.as_of),start=Date.parse(primary.since);
    const lower=Number.isFinite(end) && Number.isFinite(start) && known(coverage.window_hours)
      ?new Date(Math.max(start,Math.floor(end/60000)*60000-coverage.window_hours*3600000)).toISOString():primary.since;
    $('coverage').textContent=stamp(lower)==='—'?'主接口明细观测窗口建立中。':'主接口明细 '+stamp(lower)+' 至 '+stamp(primary.through)+' · 北京时间';
    const periodRows=[];
    for(const [service,label] of [[primary,'主接口'],[minimax,'专属模型']]){
      for(const [key,name] of [['trading','盘中'],['other','盘外']]){
        const p=service.periods?.[key]||{},hasUsage=service===minimax && known(p.usage_responses) && p.usage_responses>0;
        const cells=[count(p.minutes),count(p.requests),known(p.minutes)&&p.minutes>0?rate(p.avg_requests_per_minute):'—',
          count(p.success),count(p.failed),...['input_tokens','output_tokens','total_tokens'].map(k=>hasUsage?count(p[k]):'—')];
        periodRows.push(row(label+' / '+name,cells));
      }
    }
    $('periods').replaceChildren(...periodRows);
    $('window-note').textContent=coverage.note||'每分钟平均按已覆盖的完整分钟计算。没有观测记录的时段显示为 —。';
    function emptyRow(columns,note){
      const tr=document.createElement('tr'),td=cell('td',note);td.colSpan=columns;tr.append(td);return tr;
    }
    if($('collection-panel')){
      const entries=Array.isArray(data.collections)?data.collections:[];
      const statusNames={waiting:'待重试',ready:'已完成',partial:'补采中',invalid:'需检查'};
      $('collection-panel').hidden=entries.length===0;
      $('collection-rows').replaceChildren(...entries.map(item=>{
        const span=known(item.indexed)?'可检索 '+count(item.pages)+' 页':
          item.from&&item.through?(item.from===item.through?item.from:item.from+' 至 '+item.through):'季度持仓';
        const progress=known(item.indexed)?count(item.indexed)+' / '+count(item.eligible)+' 篇'+
          (item.incomplete?' · 部分页 '+count(item.incomplete)+' 篇':'')+(item.deferred?' · 待重试 '+count(item.deferred)+' 篇':''):
          known(item.groups)?count(item.complete)+' / '+count(item.groups)+' 组':
          known(item.reports)?count(item.reports)+' 篇 · 变动 '+count(item.changed)+' 篇':'—';
        const tr=row(item.name,['',span,progress,stamp(item.checked_at),stamp(item.retry_at)]);
        const label=cell('span',[statusNames[item.state],item.reason].filter(Boolean).join(' · '));
        label.className='source-state';
        label.dataset.state=item.state==='ready'?'ok':item.state==='partial'?'unknown':'error';
        tr.children[1].append(label);
        return tr;
      }));
    }
    const apis=Object.entries(primary.apis||{}).sort(([a],[b])=>a.localeCompare(b));
    $('relay-apis').replaceChildren(...(apis.length?apis.map(([id,v])=>{
      const trading=v.periods?.trading||{},other=v.periods?.other||{};
      const outcomes=v.outcomes;
      const result=key=>outcomes && typeof outcomes==='object'?(outcomes[key]??0):null;
      const providerLimits=outcomes?(result('provider_429')+result('provider_rate_limited')):null;
      return row(id,[count(v.starts),count(result('http_429')),count(providerLimits),count(result('transport_error')),
        count(trading.requests),rate(trading.avg_requests_per_minute),count(other.requests),rate(other.avg_requests_per_minute)]);
    }):[emptyRow(9,'尚未记录接口请求。')]));
    const observed=minimax.observed, names={news_analysis:'即时资讯分析',news_digest:'资讯摘要',training_labels:'训练数据打标'};
    $('model-since').textContent=observed?.since?'持续计量始于 '+stamp(observed.since)+'，与历史记录的重叠时段单独统计。':'等待持续计量的首笔调用。';
    const groups=Object.entries(minimax.scopes||{}).map(([id,r])=>[minimax.scope_labels?.[id]||names[id]||id,r]);
    if(observed)groups.unshift(['持续计量合计',{...observed,periods:minimax.periods}]);
    for(const [id,label] of [['news_analysis','历史资讯分析'],['training_labels','历史训练打标']]){
      if(history[id] && known(history[id].requests))groups.push([label,history[id]]);
    }
    $('model-scopes').replaceChildren(...(groups.length?groups.map(([name,r])=>row(name,[
      ...['requests','success','failed','usage_responses'].map(k=>count(r[k])),
      ...['input_tokens','output_tokens','total_tokens'].map(k=>r.usage_responses>0?count(r[k]):'—'),
      rate(r.periods?.trading?.avg_requests_per_minute),rate(r.periods?.other?.avg_requests_per_minute)
    ])):[emptyRow(10,'尚未记录任务调用。')]));
    const sources=Array.isArray(data.sources)?data.sources.filter(source=>source.id!=='sxdata'||source.route==='primary'):[],sourceRows=[];
    for(const source of sources){
      const tr=row(source.label||source.id||'数据源',['',stamp(source.last_success_at)]);
      const status=source.status==='cooling_down'?'冷却中':source.status==='connected'||source.connected===true?'已接通':'待核实';
      const statusNode=cell('span',status);
      statusNode.className='source-state';statusNode.dataset.state=status==='已接通'?'ok':status==='冷却中'?'error':'unknown';
      tr.children[1].append(statusNode);sourceRows.push(tr);
    }
    if(!sourceRows.length){
      sourceRows.push(emptyRow(3,'暂无已核实接通的数据源。'));
    }
    $('sources').replaceChildren(...sourceRows);
    $('results').hidden=false;
  }
  function displayPolicy(next){
    if(!Number.isInteger(next.limit_60s)||next.limit_60s<1||next.limit_60s>100)throw Error('调度上限响应异常。');
    policy=next;
    $('policy-limit').max=String(Math.min(100,Number.isInteger(next.maximum)?next.maximum:100));
    if(!dirty)$('policy-limit').value=String(next.limit_60s);
    $('policy-limit').disabled=saving;$('policy-save').disabled=saving;
    const updated=next.updated_at?' · 最近修改 '+stamp(next.updated_at):'';
    hint('policy-state','当前上限 '+count(next.limit_60s)+' 次'+updated);
  }
  async function refresh(settings=true){
    captureNote();
    if(loading||saving)return;
    loading=true;$('refresh').disabled=true;
    try{
      const next=await api('/api/account/session');
      if(!next.user){clearPrivate();location.replace('/account/?next=/admin/');return;}
      if(next.user.role!=='admin'){clearPrivate();hint('status','当前账户没有管理权限。',true);return;}
      if(!next.csrf_token)throw Error('账户会话未完成验证。');
      session=next;$('policy-section').hidden=false;$('visitor-section').hidden=false;scheduler?.authorize();
      const revision=policyRevision;
      const promptVersion=promptRevision;
      const started=Date.now();
      const [usage,visitorResult,policyResult,promptResult]=await Promise.allSettled([api('/api/admin/usage'),
        api('/api/admin/visitors'),
        ...(settings?[api('/api/admin/policy'),api('/api/admin/minimax-prompts')]:[])]);
      for(const reply of [usage,visitorResult,policyResult,promptResult])if(reply?.status==='rejected' && authError(reply.reason))return;
      if(visitorResult.status==='fulfilled')displayVisitors(visitorResult.value);
      else hint('visitor-as-of','访客统计暂不可用，请稍后刷新。',true);
      try{
        if(usage.status!=='fulfilled')throw usage.reason;
        displayUsage(usage.value,started);
      }catch{hint('status',$('results').hidden?'用量统计暂不可用，请稍后刷新。':'本次刷新失败，仍显示上次成功统计。',true);}
      if(policyResult && revision===policyRevision && !saving){
        if(policyResult.status==='fulfilled')displayPolicy(policyResult.value);
        else{policy=null;$('policy-limit').disabled=true;$('policy-save').disabled=true;hint('policy-state','调度设置暂不可用，请刷新后重试。',true);}
      }
      if(promptResult && promptVersion===promptRevision && !promptSaving){
        try{
          if(promptResult.status!=='fulfilled')throw promptResult.reason;
          displayPrompts(promptResult.value);
        }catch{
          $('prompt-section').hidden=false;
          hint('prompt-state','模型设置暂不可用，请刷新后重试。',true);
          $('prompt-save').disabled=true;
        }
      }
    }catch(error){if(!authError(error))hint('status',$('results').hidden?'管理服务暂不可用，请稍后刷新。':'连接暂时中断，仍显示上次成功统计。',true);}
    finally{loading=false;$('refresh').disabled=saving;}
  }
  const scheduler=globalThis.GuanlanScheduler?.({api, authError});
  $('policy-limit').addEventListener('input',()=>{dirty=true;});
  $('rolling-stage').addEventListener('change',renderRolling);
  $('prompt-stage').addEventListener('change',showPrompt);
  function savePromptDraft(){
    drafts.set($('prompt-stage').value,{note:$('prompt-note').value,effort:$('prompt-effort').value});
  }
  $('prompt-note').addEventListener('input',savePromptDraft);
  $('prompt-effort').addEventListener('change',savePromptDraft);
  $('prompt-form').addEventListener('submit',async event=>{
    event.preventDefault();
    const item=promptItems.get($('prompt-stage').value);
    if(!session||!item||promptSaving)return;
    const note=$('prompt-note').value,reasoning_effort=$('prompt-effort').value||null;
    if(note===item.note&&reasoning_effort===item.reasoning_effort_override){hint('prompt-state','当前设置已保存。');return;}
    savePromptDraft();promptSaving=true;promptRevision++;showPrompt();
    let message='',failed=false;
    try{
      const saved=await api('/api/admin/minimax-prompts',{stage:item.id,note,revision:item.revision,reasoning_effort});
      if(saved.id!==item.id)throw Error('保存响应异常，请刷新核对。');
      promptItems.set(item.id,saved);drafts.delete(item.id);
      message='已保存，随该环节下一次调用生效。';
    }catch(error){
      if(authError(error))return;
      message=error.message||'保存失败，请重试。';failed=true;
    }finally{
      promptSaving=false;showPrompt();
      if(message)hint('prompt-state',message,failed);
    }
  });
  $('policy-form').addEventListener('submit',async event=>{
    event.preventDefault();
    if(saving||!session||!policy)return;
    const limit=Number($('policy-limit').value),maximum=Number($('policy-limit').max);
    if(!Number.isInteger(limit)||limit<1||limit>maximum){hint('policy-state','请输入 1 至 '+maximum+' 之间的整数。',true);return;}
    saving=true;policyRevision++;$('policy-save').disabled=true;$('policy-limit').disabled=true;$('refresh').disabled=true;
    try{const next=await api('/api/admin/policy',{limit_60s:limit});dirty=false;displayPolicy(next);}
    catch(error){if(authError(error))return;hint('policy-state','未能确认保存结果，请刷新核对当前上限。',true);}
    finally{saving=false;$('policy-limit').disabled=!policy;$('policy-save').disabled=!policy;$('refresh').disabled=loading;}
  });
  $('refresh').addEventListener('click',refresh);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){expireQuota();refresh();}});
  setInterval(()=>{if(!document.hidden){expireQuota();refresh(false);}},15000);
  refresh();
})();
