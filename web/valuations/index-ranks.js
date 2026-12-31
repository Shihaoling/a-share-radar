/* One compact server-side publication for every horizon. Filters and details
   use the same immutable rows, independent of the screener below. */
window.GuanlanMountRanks = host => {
  'use strict';
  const root=host.querySelector('#index-ranks');
  if(!root)return;
  const $=id=>root.querySelector('#ip-'+id);
  const V=window.GuanlanValuations;
  const periods=['1','3','5','10','0'],groups=['all','cn','hk','us','reference'];
  const priority=['000001.SH','399001.SZ','399006.SZ','000300.SH','000688.SH','000905.SH',
    '000016.SH','930050.CSI','HSI','HKTECH','000510.SH','000852.SH','399673.SZ','399986.SZ',
    'HKAH','SPX','IXIC','DJI'];
  const order=['name','pe','peRank','pb','pbRank','date'],size=10;
  const keyOf=s=>s.normalize('NFKC').toUpperCase().replace(/[\s._-]/g,'');
  const aliases={'HSI':'恒指','HKTECH':'恒生科技 恒科 HSTECH','000001.SH':'上证综指',
    '399006.SZ':'创业板','000688.SH':'科创板50','IXIC':'纳指','DJI':'道指','SPX':'标普500',
    '930050.CSI':'A50 中证50'};
  const ratio=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const iso=s=>typeof s==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(s);
  const finite=Number.isFinite;
  let items,ready=false,composing=false,restored=false,controlsActive=false,shown=[];
  const state={years:'5',group:'all',search:'',sort:'',desc:false,page:0,expanded:null};
  function node(tag,cls,text){
    const el=document.createElement(tag);
    if(cls)el.className=cls;
    if(text!=null)el.textContent=text;
    return el;
  }
  function cell(cls){
    const el=node('div',cls);
    el.setAttribute('role','cell');return el;
  }
  function metricOK(m,key){
    if(m===null)return true;
    if(!m||!finite(m.value)||!iso(m.date)||!(key==='pe'?['pe_ttm','pe'].includes(m.field):m.field==='pb'))return false;
    return periods.every(k=>{
      const x=m.periods?.[k];
      return x&&Number.isSafeInteger(x.count)&&x.count>=0&&
       (x.count===0||iso(x.first)&&iso(x.last)&&x.first<=x.last&&x.last<m.date&&
        [x.low,x.median,x.high].every(v=>finite(v)&&v>0)&&x.low<=x.median&&x.median<=x.high)&&
       ((x.count<3||m.value<=0)?x.rank===null:finite(x.rank)&&x.rank>=0&&x.rank<=100);
    });
  }
  function unpack(d){
    if(d?.schema!==1||!Array.isArray(d.items)||!d.items.length||d.items.length>6144)
      throw Error('index history schema');
    const ids=new Set();
    return d.items.map((s,i)=>{
      if(!s||typeof s.name!=='string'||!s.name||s.name.length>120||!groups.slice(1).includes(s.group)||
         !['day','month'].includes(s.frequency)||!Array.isArray(s.aliases)||!metricOK(s.pe,'pe')||!metricOK(s.pb,'pb'))
        throw Error('index history row');
      for(const id of [s.code,...s.aliases]){
        if(typeof id!=='string'||!/^(?:[0-9]{6}\.(?:SH|SZ)|(?:[A-Z]\d{5}|\d{6})\.(?:CSI|CNI)|HSI|HKTECH|HKAH|SPX|IXIC|DJI)$/.test(id)||ids.has(id))throw Error('index code');
        ids.add(id);
      }
      const pos=priority.indexOf(s.code);
      return {...s,base:pos<0?priority.length+i:pos,date:s.pe?.date||s.pb?.date||null,
        terms:[s.name,s.code,...s.aliases,...(aliases[s.code]||'').split(' ')].filter(Boolean).map(keyOf)};
    });
  }
  function match(s,q){
    if(!q)return 0;
    if(s.terms.includes(q))return 0;
    const number=/^\d+$/.test(q);
    let score=99;
    for(const t of s.terms){
      if(number&&/^\d{6}[A-Z]/.test(t)&&t.startsWith(q))score=Math.min(score,1);
      // Preserve A50 vs A500 and 50 vs 500 when matching names.
      for(let i=t.indexOf(q);i>=0;i=t.indexOf(q,i+1)){
        if(/^\d/.test(q)&&/\d/.test(t[i-1])||/\d$/.test(q)&&/\d/.test(t[i+q.length]))continue;
        score=Math.min(score,i?3:2);
      }
    }
    return score;
  }
  function stat(m){return m?.periods[state.years];}
  function field(s){
    if(state.sort==='name'||state.sort==='date')return s[state.sort];
    return state.sort.endsWith('Rank')?stat(s[state.sort.slice(0,2)])?.rank:s[state.sort]?.value;
  }
  function compare(a,b){
    const standard=a.base-b.base;
    if(!state.sort)return a.relevance-b.relevance||standard;
    const x=field(a),y=field(b);
    if(x==null||y==null)return Number(x==null)-Number(y==null)||standard;
    return (state.desc?-1:1)*(typeof x==='string'?x.localeCompare(y,'zh-CN'):x-y)||standard;
  }
  function filter(){
    const q=keyOf(state.search);
    const matched=[];
    for(const s of items){
      if(state.group!=='all'&&state.group!==s.group)continue;
      s.relevance=match(s,q);
      if(s.relevance<99)matched.push(s);
    }
    return matched.sort(compare);
  }
  const unit=s=>s.frequency==='month'?'个月':'日';
  const count=(s,x)=>x.count.toLocaleString('zh-CN')+unit(s);
  function short(s,x){
    if(!x?.first)return false;
    if(s.frequency==='day'&&x.count<60||s.frequency==='month'&&x.count<6)return true;
    if(state.years==='0')return false;
    const end=Date.parse(s.date),start=Date.parse(x.first);
    return (end-start)/86400000 < Number(state.years)*365-(s.frequency==='month'?42:12);
  }
  function measure(m){return m.field==='pe_ttm'?'滚动 PE':m.field==='pe'?'披露 PE':'PB';}
  function multiple(m){
    const value=cell('ip-raw ip-number');
    if(!m){value.append(node('span','ip-muted','—'));return value;}
    if(m.field==='pe_ttm')value.append(node('small','ip-ttm','TTM'));
    value.append(node('span','',ratio.format(m.value)));
    value.title=measure(m)+' '+m.value+' 倍';return value;
  }
  function rankCell(s,m,key){
    const host=cell('ip-position');
    const x=stat(m);
    if(m)host.append(node('span','ip-phone-value',(m.field==='pe_ttm'?'TTM ':'')+ratio.format(m.value)+' 倍'));
    if(!finite(x?.rank)){
      const note=!m?'暂缺':m.value<=0?'非正值':'样本不足';
      host.append(node('span','ip-muted',note));host.setAttribute('aria-label',key+' '+note);
      return host;
    }
    const line=node('div','ip-barline'),track=node('span','ip-track');
    line.dataset.zone=x.rank<=20?'low':x.rank>=80?'high':'mid';
    track.style.setProperty('--at',x.rank+'%');
    const pct=ratio.format(x.rank)+'%';
    line.append(track,node('b','',pct));
    const desc=key+' 分位 '+pct+' '+x.first+' 至 '+x.last+' '+count(s,x);
    line.title=desc;host.append(line);
    if(short(s,x))host.append(node('small','ip-sample',count(s,x)+'样本'));
    return host;
  }
  function source(s){
    if(s.group==='cn')return '指数每日估值表';
    if(s.group==='hk')return '恒生指数公司';
    if(s.group==='us')return s.code==='IXIC'?'富达基准披露':'道富指数特征';
    return s.code.endsWith('.CSI')?'中证指数公司':'国证指数';
  }
  function detailBox(s,m,key){
    const box=node('div','ip-fact'),x=stat(m);
    if(!m){
      box.append(node('strong','',key+' 暂缺'),node('span','','当前档案未提供可核对的 '+key+' 数值。'));
      return box;
    }
    const label=measure(m);
    box.append(node('strong','',label+'  '+m.value+' 倍 '+m.date));
    if(x.count){
      box.append(node('span','',x.first+' 至 '+x.last+' '+count(s,x)));
      box.append(node('span','','最低 '+ratio.format(x.low)+'　中位 '+ratio.format(x.median)+'　最高 '+ratio.format(x.high)));
    }else box.append(node('span','','所选区间没有可比较的历史样本。'));
    if(!finite(x.rank))box.append(node('span','',m.value<=0?'本次为非正值，不计算分位。':'历史样本少于 3 个，不计算分位。'));
    return box;
  }
  function panel(s,id){
    const detail=node('div','ip-detail');
    detail.id=id;detail.setAttribute('role','row');
    const body=cell('ip-facts');
    body.setAttribute('aria-colspan','6');
    const more=node('div','ip-more');
    const origin=[s.code,source(s),s.frequency==='month'?'月度样本':'日度样本',s.aliases.length?'另用代码 '+s.aliases.join('、'):''].filter(Boolean).join(' ');
    const href=node('a','',s.group==='hk'||s.group==='us'?'查看市场行情 ↗':'查看指数详情 ↗');
    href.href=s.group==='hk'||s.group==='us'?'/?index='+s.code+'#overview':'/asset/?type=index&code='+encodeURIComponent(s.code);
    more.append(node('span','',origin),href);
    body.append(detailBox(s,s.pe,'PE'),detailBox(s,s.pb,'PB'),more);
    detail.append(body);return detail;
  }
  function row(s){
    const r=node('div','ip-layout ip-row'),identity=cell('ip-identity');
    const id='ip-details-'+s.code.replace('.','-');
    const toggle=node('button','ip-toggle');
    toggle.type='button';toggle.title='查看 '+s.name+' 的样本和来源';
    toggle.setAttribute('aria-expanded',String(state.expanded===s.code));toggle.setAttribute('aria-controls',id);
    const label=node('span','ip-name',s.name);
    toggle.append(label,node('small','ip-code',s.code),node('small','ip-phone-day',s.date||'暂无估值'));
    identity.append(toggle);
    r.setAttribute('role','row');r.dataset.code=s.code;
    const asOf=cell('ip-day');asOf.textContent=s.date||'—';
    r.append(identity,multiple(s.pe),rankCell(s,s.pe,'PE'),multiple(s.pb),rankCell(s,s.pb,'PB'),asOf);
    const detail=panel(s,id);detail.hidden=state.expanded!==s.code;
    r.onclick=()=>{
      if(window.getSelection()?.type==='Range')return;
      const open=detail.hidden;
      for(const el of $('rows').querySelectorAll('.ip-detail:not([hidden])')){
        el.hidden=true;el.previousElementSibling.querySelector('button').setAttribute('aria-expanded','false');
      }
      state.expanded=open?s.code:null;
      toggle.setAttribute('aria-expanded',String(open));detail.hidden=!open;
    };
    return [r,detail];
  }
  function controls(){
    for(const btn of root.querySelectorAll('[data-years]'))btn.setAttribute('aria-pressed',String(btn.dataset.years===state.years));
    for(const btn of root.querySelectorAll('[data-list]'))btn.setAttribute('aria-pressed',String(btn.dataset.list===state.group));
    for(const btn of root.querySelectorAll('[data-order]')){
      const active=btn.dataset.order===state.sort;
      btn.parentNode.setAttribute('aria-sort',active?state.desc?'descending':'ascending':'none');
      btn.title=active&&state.desc?'恢复默认顺序':active?'从高到低':'从低到高';
    }
  }
  function draw(){
    controls();
    if(!ready)return;
    const list=filter(),pages=Math.max(1,Math.ceil(list.length/size));
    const start=Math.max(0,Math.min(state.page,pages-1))*size;
    state.page=start/size;
    shown=list.slice(start,start+size);
    const rows=shown.flatMap(row);
    if(!rows.length){
      const empty=node('div','ip-empty','未找到匹配指数');
      const reset=node('button','','显示全部');
      reset.type='button';reset.onclick=()=>{state.group='all';$('search').value=state.search='';resetPage();};
      empty.append(reset);rows.push(empty);
    }
    $('rows').replaceChildren(...rows);
    const caption=list.length?'共 '+list.length.toLocaleString('zh-CN')+' 个指数':'0 个指数';
    const coverage=k=>list.filter(s=>finite(stat(s[k])?.rank)).length;
    $('count').textContent=caption+(list.length?' PE 分位 '+coverage('pe')+' 个 PB 分位 '+coverage('pb')+' 个':'');
    const page=$('page');
    if(page.options.length!==pages){
      page.replaceChildren(...Array.from({length:pages},(_,i)=>new Option((i+1)+' / '+pages,String(i))));
    }
    page.value=String(state.page);
    root.querySelector('.ip-pages').hidden=pages<=1;
    $('prev').disabled=!state.page;$('next').disabled=state.page>=pages-1;
  }
  function resetPage(){state.page=0;state.expanded=null;draw();}
  function changePage(i){
    const top=root.getBoundingClientRect().top;
    state.page=i;state.expanded=null;draw();
    if(top<0)root.scrollIntoView({behavior:'instant',block:'start'});
  }
  for(const b of root.querySelectorAll('[data-years]'))b.onclick=()=>{state.years=b.dataset.years;draw();};
  for(const b of root.querySelectorAll('[data-list]'))b.onclick=()=>{state.group=b.dataset.list;resetPage();};
  for(const b of root.querySelectorAll('[data-order]'))b.onclick=()=>{
    const same=b.dataset.order===state.sort;
    state.sort=same&&state.desc?'':b.dataset.order;state.desc=Boolean(state.sort&&same);
    resetPage();
  };
  $('prev').onclick=()=>changePage(state.page-1);
  $('next').onclick=()=>changePage(state.page+1);
  $('page').onchange=()=>changePage(Number($('page').value));
  function fold(closed){
    $('content').hidden=closed;
    const control=$('fold'),action=(closed?'展开':'收起')+'指数分位';
    control.title=action;control.setAttribute('aria-label',action);control.setAttribute('aria-expanded',String(!closed));
    if(closed){$('rules').hidden=true;$('help').setAttribute('aria-expanded','false');}
  }
  $('fold').onclick=()=>fold(!$('content').hidden);
  $('help').onclick=()=>{
    const panel=$('rules');panel.hidden=!panel.hidden;
    $('help').setAttribute('aria-expanded',String(!panel.hidden));
  };
  function search(){
    if(composing||state.search===$('search').value)return;
    state.search=$('search').value;resetPage();
  }
  $('search').addEventListener('compositionstart',()=>{composing=true;});
  $('search').addEventListener('compositionend',()=>{composing=false;search();});
  $('search').addEventListener('input',e=>{if(!e.isComposing)search();});
  window.addEventListener('guanlan:save-view',e=>{
    if(!host.isConnected)return;
    if(e.detail&&ready)e.detail.indexRanks={...state,closed:$('content').hidden};
  });
  function restore(){
    if(restored)return;
    restored=true;
    const reading=window.GuanlanNavigation?.reading?.();
    const v=reading?.route===location.pathname+location.search+location.hash&&reading.indexRanks;
    if(!v||!groups.includes(v.group)||!periods.includes(v.years))return;
    state.group=v.group;state.years=v.years;
    if(typeof v.search==='string')$('search').value=state.search=v.search.slice(0,70);
    if(order.includes(v.sort)){state.sort=v.sort;state.desc=!!v.desc;}
    if(Number.isSafeInteger(v.page)&&v.page>=0)state.page=v.page;
    state.expanded=v.expanded;fold(v.closed===true);
  }
  function load(force){
    root.setAttribute('aria-busy','true');
    if(force)$('rows').replaceChildren(node('div','ip-loading','正在重新读取…'));
    V.read('/data/index-percentiles.json',force).then(unpack).then(data=>{
      items=data;ready=true;draw();
    }).catch(()=>{
      ready=false;
      const retry=node('button','','重试');retry.type='button';retry.onclick=()=>load(true);
      const empty=node('div','ip-empty','指数分位暂时不可用');empty.append(retry);
      $('rows').replaceChildren(empty);
    }).finally(()=>{root.setAttribute('aria-busy','false');});
  }
  for(const name of ['pointerdown','focusin'])host.addEventListener(name,e=>{controlsActive=!root.contains(e.target);});
  let requested=false;
  window.GuanlanIndexRanks={show(visible,force=false){
    function setupValuationLinks(root){
        if(!root||root.querySelector('.vd-jump'))return;
        const head=root.querySelector('.vd-title'),tail=root.querySelector('.vd-favorites');
        const fold=root.querySelector('#ip-fold'),board=root.querySelector('#index-ranks'),content=root.querySelector('#ip-content');
        if(fold&&board&&content){
          let slide,frame=0;
          const reduced=matchMedia('(prefers-reduced-motion: reduce)');
          const clear=()=>{
            cancelAnimationFrame(frame);frame=0;
            slide?.cancel();slide=null;
            if(content.hasAttribute('data-vd-out')){
              content.removeAttribute('data-vd-out');content.inert=false;
            }
            reduced.removeEventListener('change',clear);
          };
          fold.addEventListener('click',()=>{
            const before=board.getBoundingClientRect().height;
            clear();
            if(!before||document.hidden||navigator.connection?.saveData||reduced.matches)return;
            frame=requestAnimationFrame(()=>{
              frame=0;
              const after=board.getBoundingClientRect().height;
              if(!after||Math.abs(before-after)<2||document.hidden||reduced.matches)return;
              if(content.hidden){content.setAttribute('data-vd-out','');content.inert=true;}
              slide=board.animate([{height:before+'px',overflow:'clip'},{height:after+'px',overflow:'clip'}],
                {duration:210,easing:'cubic-bezier(.16,.71,.25,1)'});
              slide.onfinish=clear;
              reduced.addEventListener('change',clear);
            });
          },true);
        }
        const count=root.querySelector('#vd-count'),tabs=root.querySelector('#vd-tabs');
        if(!head||!tail||!tabs||!count)return;
        const make=(cls,label,control)=>{
          const b=document.createElement('button');
          b.className=cls;b.type='button';b.textContent=label;b.setAttribute('aria-controls',control);
          return b;
        };
        const jump=make('vd-jump','看结果','vd-count'),back=make('vd-back','改筛选','vd-tabs');
        tail.before(jump);count.after(back);
        const sync=()=>{
          const n=count.textContent.match(/筛选结果\s*([\d,]+)/)?.[1];
          const now=n?'结果 '+n:'看结果';
          if(jump.textContent!==now)jump.textContent=now;
          jump.disabled=!n;
          jump.setAttribute('aria-label',n?'前往 '+n+' 个筛选结果':'正在读取筛选结果');
        };
        sync();
        new MutationObserver(sync).observe(count,{childList:true,characterData:true,subtree:true});
        const go=(target,focus)=>{
          const smooth=!document.hidden&&!navigator.connection?.saveData&&!matchMedia('(prefers-reduced-motion: reduce)').matches;
          focus?.focus({preventScroll:true});
          target.scrollIntoView({block:'start',behavior:smooth?'smooth':'instant'});
        };
        count.tabIndex=-1;
        jump.addEventListener('click',()=>go(count.closest('.vd-card')||count,count));
        back.addEventListener('click',()=>go(head,tabs.querySelector('button[aria-pressed=true]')));
      }
    const applyIndexVisibility=visible=>{
      root.hidden=!visible;
      if(visible&&(!requested||force)){requested=true;load(force);}
    };
    const shell=root.closest('.vd-root');
    const switches=shell?.querySelector('#vd-tabs');
    if(!switches)return applyIndexVisibility(visible);
    if(!switches.hasAttribute('data-vd-ranks')){
      switches.setAttribute('data-vd-ranks','');
      setupValuationLinks(shell);
      let showing;
      const syncSection=()=>{
        const active=!!switches.querySelector('[data-kind="index"][aria-pressed="true"]');
        if(showing===active)return;
        showing=active;
        applyIndexVisibility(active);
      };
      new MutationObserver(syncSection).observe(switches,{attributes:true,attributeFilter:['aria-pressed'],subtree:true});
      syncSection();
    }
  },context(){
    if(!root.isConnected||root.hidden)return null;
    const box=root.getBoundingClientRect();
    if(!ready||$('content').hidden||controlsActive||box.top>=innerHeight||box.bottom<Math.min(innerHeight*.4,265))return null;
    const codes=shown.map(s=>s.code);
    return {page:'valuations',asset_kind:'index',metric:'index_ranks',index_years:state.years,visible_indices:codes,
      selected_index:codes.includes(state.expanded)?state.expanded:undefined,
      taxonomy:root.querySelector('[data-list][aria-pressed=true]')?.textContent,
      sort:state.sort+(state.desc?'_desc':''),query:state.search.trim()};
  }};
  restore();controls();
  // A direct link to funds or stocks should not fetch an unrelated ranking.
  if(!host.querySelector('#vd-tabs')||['index','sector'].includes(host.dataset.kind))window.GuanlanIndexRanks.show(true);
};
if(document.querySelector('main.vd-root'))window.GuanlanMountRanks(document.querySelector('main.vd-root'));
