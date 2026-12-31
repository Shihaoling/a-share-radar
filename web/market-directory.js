/* On-demand search and stock board. Only the selected exchange's quotes are polled. */
(() => {
  'use strict';
  if(window.GuanlanDirectory?.lookup)return;
  const internet = new Set('00700 09988 03690 09618 09888 01024 09999 09626 09961 00780 06618 00241 00772 03888 03896 00268 06060 01810 09901'.split(' ').map(n=>n+'.HK'));
  const aliases = {
    'H30533.CSI':'中概互联网 中概互联 中概互联网50 中概互联50 中证海外中国互联网50',
    '000688.SH':'上证科创板50成份 科创板50','000016.SH':'上证五十',
    HKTECH:'恒科 恒生科技 港股科技 HSTECH', HSI:'恒指 恒生 香港恒生', IXIC:'纳指 纳斯达克 NASDAQ',SPX:'标普 S&P500',DJI:'道指',
    '000001.SH':'上证综指 沪指 上证大盘', '399001.SZ':'深成指 深证成份', '399006.SZ':'创业板指数',
    '00700.HK':'腾讯 TENCENT', '09988.HK':'阿里 BABA ALIBABA 淘宝', '03690.HK':'美团 MEITUAN',
    '09618.HK':'京东 JD', '09888.HK':'百度 BAIDU', '09626.HK':'B站 BILI','09999.HK':'网易 NETEASE',
    '01024.HK':'快手 KUAISHOU', '01810.HK':'小米 XIAOMI','09961.HK':'携程 CTRIP TRIP'
  };
  const types={index:'指数',reference:'指数估值',HK:'港股',CN:'A股',listed:'场内基金',otc:'场外基金',sector:'板块'};
  const scopeOf=kind=>kind==='reference'?'指数':['CN','HK'].includes(kind)?'股票':['listed','otc'].includes(kind)?'基金':types[kind];
  const norm=q=>String(q||'').normalize('NFKC').toUpperCase().replace(/[\s·\-_()]/g,'');
  const cache=new Map(), digits=/\d/;
  const el=(tag,cls,text)=>{
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!=null)n.textContent=text;
    return n;
  };
  const button=(text,fn,cls)=>{
    const b=el('button',cls,text);b.type='button';b.addEventListener('click',fn);return b;
  };
  function load(file,ttl=1800000){
    const saved=cache.get(file);
    if(ttl&&saved&&Date.now()<saved.expires)return saved.job;
    const indexOnly=file==='index-directory';
    const job=fetch((indexOnly?'/data/':'/data/equities/')+file+'.json',{cache:'no-cache',signal:AbortSignal.timeout(15000),priority:indexOnly||file==='catalog'||file==='search'?'high':'auto'})
      .then(r=>{if(!r.ok)throw Error('directory');return r.json();})
      .then(d=>{
        if(d?.schema!==1)throw Error('directory');
        if(indexOnly){
          if(!Array.isArray(d.index)||!d.index.length||d.index.length>2048||!Array.isArray(d.reference)||
            d.reference.length>4096||[...d.reference,...d.index].some(r=>!Array.isArray(r)||typeof r[1]!=='string'||!r[1])||
            d.reference.some(([c])=>!/^(?:[A-Z]\d{5}|\d{6})\.(?:CSI|CNI)$/.test(c))||
            d.index.some(([c])=>!/^(?:\d{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|SPX|DJI|IXIC)$/.test(c)))throw Error('index directory');
        }
        if(file==='catalog'||file==='search'||indexOnly){
          const kinds=indexOnly?['index','reference']:file==='catalog'?['HK','CN']:['index','sector','listed','otc'];
          // The index board needs only a few dozen names. Build the much larger
          // stock and fund search records only when those slices are read.
          const master={},prepare={};
          for(const kind of kinds){
            if(!Array.isArray(d[kind]))throw Error('directory');
            let ready,task;
            Object.defineProperty(master,kind,{enumerable:true,get:()=>ready??=d[kind].map(row=>item(kind,row))});
            prepare[kind]=()=>task??=(async()=>{
              if(ready||d[kind].length<1200)return master[kind];
              const rows=[];
              let start=performance.now();
              for(const row of d[kind]){
                rows.push(item(kind,row));
                if(rows.length%128===0&&performance.now()-start>=4){
                  await (window.scheduler?.yield?.()||new Promise(resolve=>setTimeout(resolve,0)));
                  if(ready)return ready;
                  start=performance.now();
                }
              }
              return ready=rows;
            })();
          }
          Object.defineProperty(master,'prepare',{value:prepare});
          return master;
        }
        if(!Array.isArray(d.fields)||!d.items||!/^\d{4}-\d{2}-\d{2}$/.test(d.day))throw Error('quote');
        return d;
      });
    cache.set(file,{job,expires:Date.now()+ttl});
    job.catch(()=>{if(cache.get(file)?.job===job)cache.delete(file);});
    return job;
  }
  function item(kind,row){
    const [code,name,tag]=row, stock=kind==='HK'||kind==='CN';
    const label=norm(name),short=norm(code.split('.')[0]);
    const alias=[];
    const counter=kind==='HK'&&/^\d{5}\.HK$/.test(row[7])?row[7]:'';
    if(counter)alias.push(norm(counter),counter.slice(0,5));
    if(stock&&row[6])alias.push(norm(row[6]));
    if(aliases[code])alias.push(...aliases[code].split(' ').map(norm));
    if(kind==='index'||kind==='reference'){
      // Some official abbreviations omit the suffix. Keep these matches in the index group.
      for(const term of [label,...alias])if(!term.endsWith('指数'))alias.push(term+'指数');
    }
    if(kind==='listed'||kind==='otc'){
      const bench=kind==='listed'?norm(tag):'';
      if(bench)alias.push(bench);
      for(const term of window.GuanlanFundNames?.(name,bench)||[])alias.push(norm(term));
    }
    const group=scopeOf(kind);
    const codeKey=norm(code);
    const noFlag=kind==='CN'?label.replace(/^(XD|DR|XR)/,''):label;
    return {code,kind,label,group,codeKey,short,noFlag,name,alias,counter,currency:kind==='HK'?tag:'CNY',industry:stock?row[4]:'',
      type:kind==='sector'&&tag?(window.GuanlanIndustries?.label(code,null,tag==='交易所指数板块'?'交易所指数':tag)||tag):types[kind]};
  }
  function prepare(value){
    const q=norm(value).replace(/^(CSI|CNI)\.?([A-Z0-9]\d{5})$/,'$2.$1').replace(/^([A-Z]{2})\.?(\d{1,6})$/, (all,p,n)=>
      /^(?:HK|SZ|SH|BJ|OF|TI|SI)$/.test(p)?n.padStart(p==='HK'?5:6,'0')+'.'+p:all)
      .replace(/^(\d{1,5})(?:\.)?HK$/,(_,n)=>n.padStart(5,'0')+'.HK');
    const alias=q.replace(/中证50(?!\d)/g,'中证A50').replace(/沪深三百/g,'沪深300')
      .replace(/(?:FTSE(?:CHINA)?|富时)(?=A50(?!\d))/g,'富时中国')
      .replace(/MSCI(?=A50(?!\d))/g,'MSCI中国');
    const number=/^\d+$/.test(q);
    return {q,number,hk:number&&q.length<=5?q.padStart(5,'0')+'.HK':'',terms:q===alias?[q]:[q,alias]};
  }
  // Keep a numeric name token intact. A50 must not match A500, even in
  // benchmark aliases. Code prefixes are still useful while typing a ticker.
  function position(label,term){
    if(!term)return -1;
    for(let i=label.indexOf(term);i>=0;i=label.indexOf(term,i+1)){
      if(digits.test(term[0])&&digits.test(label[i-1]))continue;
      if(digits.test(term.at(-1))&&digits.test(label[i+term.length]))continue;
      return i;
    }
    return -1;
  }
  function score(r,probe){
    if(r.codeKey===probe.q||r.short===probe.q||r.code===probe.hk||(r.counter&&r.counter===probe.hk))return 0;
    let best=Infinity;
    for(const t of probe.terms){
      if(r.label===t||r.noFlag===t)return 1;
      if(r.alias.includes(t))best=Math.min(best,2);
      if(probe.number&&r.short.startsWith(t))best=Math.min(best,6);
      if(r.codeKey.startsWith(t))best=Math.min(best,6);
      const pos=position(r.label,t);
      if(pos!==-1)best=Math.min(best,pos===0?3:4);
      if(best>5&&!probe.number&&r.alias.some(a=>position(a,t)>=0))best=5;
    }
    return best;
  }
  function results(groups,query,filter,limit=10,mix=false){
    const buckets=Array.from({length:10},()=>[]);
    const p=prepare(query);
    // Share a short suggestion list across symbol types on equally ranked
    // partial matches. Keep full names, codes and exact aliases in source order.
    const pools=new Map();
    function offer(row,rank){
      if(!mix||filter!=='全部'||rank<3){if(buckets[rank].length<limit)buckets[rank].push(row);return;}
      let types=pools.get(rank);
      if(!types){types=new Map();pools.set(rank,types);}
      let queue=types.get(row.kind);
      if(!queue){queue=[];types.set(row.kind,queue);}
      if(queue.length<limit)queue.push(row);
    }
    let total=0;
    for(const row of groups){
      if(filter!=='全部'&&filter!==row.group)continue;
      const value=score(row,p);
      if(!Number.isFinite(value))continue;
      total++;
      offer(row,value);
    }
    for(const [rank,groups] of pools){
      const picks=buckets[rank];
      for(let i=0;i<limit&&picks.length<limit;i++){
        const n=picks.length;
        for(const queue of groups.values()){
          if(queue[i])picks.push(queue[i]);
          if(picks.length===limit)break;
        }
        if(picks.length===n)break;
      }
    }
    const lead=buckets.find(b=>b.length);
    return {total,rows:buckets.flat().slice(0,limit),unique:lead?.length===1&&buckets.indexOf(lead)<6};
  }
  // A fully qualified index or an explicit index search is unambiguous
  // before the much larger fund and equity catalogues have arrived.
  function knownIndex(row,query,filter){
    return row?.group==='指数'&&(filter==='指数'||
        (row.code.includes('.')&&row.codeKey===prepare(query).q));
  }
  function href({kind,code}){
    const c=encodeURIComponent(code);
    if(kind==='sector')return '/sector/?code='+c;
    if(kind==='listed'||kind==='otc')return '/?code='+c+'#funds'+(kind==='otc'?'-otc':'');
    if(kind==='index'&&!code.includes('.'))return '/?index='+c+'#overview';
    return '/asset/?type='+(kind==='index'||kind==='reference'?'index':'stock')+'&code='+c;
  }
  // Highlight only visible text. Aliases and ticker prefixes must not
  // create spurious numeric name matches, e.g. A50 inside A500.
  function labelParts(text,probe,code=false){
    const value=String(text);
    if(!probe)return [value];
    const plain=norm(value);
    for(const term of probe.terms){
      const at=code?(term&&plain.startsWith(term)?0:-1):position(plain,term);
      if(at<0)continue;
      let units=0,from=-1,end=0;
      for(const ch of value){
        const len=norm(ch).length;
        if(units===at&&len)from=end;
        units+=len;end+=ch.length;
        if(units>=at+term.length)break;
      }
      if(from>=0&&units===at+term.length&&norm(value.slice(from,end))===term)
        return [value.slice(0,from),value.slice(from,end),value.slice(end)];
    }
    return [value];
  }
  function highlighted(tag,text,probe){
    const node=el(tag,''),[before,match,after]=labelParts(text,probe,tag==='small');
    if(match)node.append(before,el('mark','',match),after);
    else node.textContent=before;
    return node;
  }
  function bind(root){
    if(root.bound)return root.openList();
    const input=root.querySelector('input');
    const frame=el('div','omni-pop'),tabs=el('div','omni-tabs'),list=el('div','omni-items'),msg=el('p','omni-message');
    let filter='全部',cursor=-1,opened=false,composing=false,timer=0,loadId=0,ready=false,pending=false;
    let records=[],unavailable=0,options=[],direct=false,confirmed=false,hasIndices=false,lastTerm='';
    frame.hidden=true;root.bound=true;
    // Only the small, reusable index slice is warmed. Equity and fund
    // catalogues still wait for an actual search interaction.
    if(!root.contains(document.activeElement))load('index-directory').catch(()=>{});
    list.setAttribute('role','listbox');list.id='market-matches';list.setAttribute('aria-label','匹配标的');
    msg.setAttribute('role','status');
    input.setAttribute('aria-controls',list.id);
    frame.append(tabs,list,msg);root.append(frame);
    let queued=0;
    function fit(){
      queued=0;
      if(!opened||!root.isConnected)return;
      const viewport=window.visualViewport;
      const end=viewport?viewport.offsetTop+viewport.height:window.innerHeight;
      const room=Math.max(80,Math.floor(end-root.getBoundingClientRect().bottom-18));
      if(frame.style.getPropertyValue('--omni-room')===room+'px')return;
      frame.style.setProperty('--omni-room',room+'px');
      frame.classList.toggle('compact',room<222);
      frame.classList.toggle('tight',room<139);
      if(cursor>=0)reveal(cursor,false);
    }
    function resize(){if(!queued)queued=requestAnimationFrame(fit);}
    function track(active){
      const op=active?'addEventListener':'removeEventListener';
      window[op]('resize',resize);
      window.visualViewport?.[op]('resize',resize);
      window.visualViewport?.[op]('scroll',resize);
      if(active)fit();
      else if(queued){cancelAnimationFrame(queued);queued=0;}
    }
    function reveal(i,slide){
      const item=options[i];
      if(!item)return;
      const y=item.offsetTop,end=y+item.offsetHeight,h=list.clientHeight;
      const top=y<list.scrollTop?y:end>list.scrollTop+h?Math.min(y,end-h):list.scrollTop;
      list.scrollTo({top,behavior:slide?'auto':'instant'});
    }
    function choose(i,slide=false){
      cursor=i;
      for(const [index,a] of options.entries())a.setAttribute('aria-selected',String(index===i));
      input.removeAttribute('aria-activedescendant');
      if(i>=0){
        input.setAttribute('aria-activedescendant',options[i].id);
        reveal(i,slide);
      }
    }
    for(const text of ['全部','指数','股票','基金','板块']){
      tabs.append(button(text,()=>{
        filter=text;input.focus({preventScroll:true});paint();
      }));
    }
    function paint(){
      clearTimeout(timer);timer=0;
      if(!opened||composing)return;
      const q=input.value.trim(),has=!!norm(q);
      const probe=has?prepare(q):null;
      for(const [i,b] of Array.from(tabs.children).entries()){
        const current=filter===b.textContent;
        if(current)tabs.style.setProperty('--tab-index',i);
        b.setAttribute('aria-pressed',String(current));
      }
      const starter=['000001.SH','HKTECH','00700.HK','09988.HK','513050.SH','006327.OF','HSI','000300.SH'];
      const {rows,total,unique}=has?results(records,q,filter,10,true):{rows:filter==='全部'?
        starter.map(c=>records.find(x=>x.code===c)).filter(Boolean):
        records.filter(x=>x.group===filter).slice(0,8),total:0};
      const selected=lastTerm===q&&cursor>=0?options[cursor]?.href:null;
      lastTerm=q;
      direct=!!unique;
      confirmed=direct&&hasIndices&&knownIndex(rows[0],q,filter);
      list.replaceChildren();
      options=rows.map((r,i)=>{
        const a=el('a','omni-result');
        a.id='market-match-'+i;a.setAttribute('role','option');a.href=href(r);
        const kind=el('span','omni-kind',r.type);
        if(r.type.startsWith('同花顺')&&r.type.length>5)
          kind.replaceChildren('同花顺',el('wbr'),el('span','',r.type.slice(3)));
        a.append(kind,highlighted('strong',r.name,probe),highlighted('small',r.counter?'临时 '+r.counter:r.code,probe));
        a.title=r.name+' '+r.code;
        a.addEventListener('click',e=>{
          if(e.metaKey||e.ctrlKey||e.shiftKey)return;
          if(a.href===location.href){e.preventDefault();document.getElementById('overview-indices')?.scrollIntoView({block:'start'});}
          close();
        });
        list.append(a);
        return a;
      });
      list.scrollTo({top:0,behavior:'instant'});choose(selected?options.findIndex(a=>a.href===selected):-1);
      msg.textContent=pending?'正在读取目录…':unavailable===3?'暂时无法读取目录，点此重试':unavailable?'部分目录未载入，点此重试':
        !has?'常用标的':!total?'没有匹配的标的，试试简称或代码':total>rows.length?'匹配 '+total.toLocaleString('zh-CN')+' 项，输入更多关键词可缩小范围':'共 '+total+' 项';
      msg.classList.toggle('retry',Boolean(unavailable));
    }
    let resume;
    async function read(){
      if(pending)return;
      const serial=++loadId;
      // Let a new search get in front of offscreen archives. Never delay a
      // price refresh or hold an overview reader on a stalled directory.
      root.reading=new Promise(resolve=>{
        resume=()=>{clearTimeout(deadline);root.reading=null;resolve();};
        const deadline=setTimeout(resume,1500);
      });
      pending=true;unavailable=0;hasIndices=false;
      paint();
      const parts={};
      await Promise.all(['index-directory','catalog','search'].map(async name=>{
        try{
          const section=await load(name);
          for(const kind of Object.keys(section)){
            if(serial!==loadId)return;
            const part=await section.prepare[kind]();
            if(!parts[kind]||name==='index-directory')parts[kind]=part;
          }
          if(name==='index-directory')hasIndices=true;
        }catch{unavailable++;}
        if(serial!==loadId)return;
        records=['index','reference','HK','CN','listed','otc','sector'].flatMap(k=>parts[k]||[]);
        paint();
      }));
      resume();pending=false;ready=!unavailable;paint();
    }
    const outside=e=>{if(!root.contains(e.target))close();};
    function close(){
      resume?.();opened=false;frame.inert=true;frame.hidden=true;clearTimeout(timer);track(false);
      input.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant');
      document.removeEventListener('pointerdown',outside,true);
      document.removeEventListener('focusin',outside);
      root.classList.remove('active');
    }
    function open(){
      if(!root.isConnected||opened||!root.contains(document.activeElement))return;
      opened=true;frame.inert=false;frame.hidden=false;root.classList.add('active');track(true);
      document.addEventListener('pointerdown',outside,true);
      document.addEventListener('focusin',outside);
      input.setAttribute('aria-expanded','true');
      if(!ready||['search','catalog','index-directory'].some(k=>!(cache.get(k)?.expires>Date.now())))read();else paint();
    }
    root.openList=open;root.dismiss=close;
    msg.addEventListener('click',()=>{if(unavailable)read();});
    frame.addEventListener('mousedown',e=>{if(e.button===0)e.preventDefault();});
    input.addEventListener('focus',open);
    input.addEventListener('click',open);
    input.addEventListener('compositionstart',()=>{composing=true;clearTimeout(timer);});
    input.addEventListener('compositionend',()=>{composing=false;paint();});
    input.addEventListener('input',e=>{
      if(composing||e.isComposing)return;
      open();clearTimeout(timer);timer=setTimeout(paint,50);
    });
    input.addEventListener('keydown',e=>{
      if(composing||e.isComposing||e.keyCode===229)return;
      if(e.key==='Escape'){if(opened){e.preventDefault();close();}return;}
      if(!['ArrowDown','ArrowUp','Enter'].includes(e.key))return;
      e.preventDefault();open();
      if(timer){clearTimeout(timer);timer=0;paint();}
      if(!options.length)return;
      if(e.key==='Enter'){
        if(cursor<0&&!confirmed&&(!direct||pending||unavailable)){
          msg.textContent=pending?'正在匹配标的…':'请选择要查看的标的，或使用方向键选择';
          return;
        }
        options[Math.max(cursor,0)]?.click();return;
      }
      choose((cursor+(e.key==='ArrowDown'?1:cursor<0?0:-1)+options.length)%options.length,true);
    });
    open();
  }

  const size=30, decimals=new Map();
  function format(x,n=2){
    if(!Number.isFinite(x))return '—';
    if(!decimals.has(n))decimals.set(n,new Intl.NumberFormat('zh-CN',{minimumFractionDigits:n,maximumFractionDigits:n}));
    return decimals.get(n).format(x);
  }
  function compact(x){
    if(!Number.isFinite(x))return '—';
    return x>=1e12?format(x/1e12)+'万亿':x>=1e8?format(x/1e8)+'亿':x>=1e4?format(x/1e4)+'万':format(x,0);
  }
  function value(v,key,market){
    if(!Number.isFinite(v))return '—';
    if(['amount','volume','market_cap'].includes(key))return compact(v);
    if(key==='change_pct')return (v>0?'+':'')+format(v)+'%';
    if(key==='turnover_rate')return format(v)+'%';
    return format(v,market==='HK'&&Math.round(v*1000)%10?3:2);
  }
  // The preview is a single, ranked page. It carries whole-market breadth
  // and is never filtered as though it were the entire exchange.
  function previewFor(packet,mk,scope,day,{sort,direction,query,page}){
    const view=packet?.views?.[scope];
    if(!view||packet.market!==mk||day&&packet.day!==day||page||norm(query)||sort!=='amount'||direction!==-1)return null;
    const {rows,total,counts}=view;
    if(!Number.isSafeInteger(total)||total<1||!Array.isArray(rows)||rows.length!==Math.min(size,total)
        ||!Array.isArray(counts)||counts.length!==4||counts.some(n=>!Number.isSafeInteger(n)||n<0)
        ||counts.reduce((a,b)=>a+b,0)>total||!(packet.as_of?.startsWith(packet.day+'T')||
          mk==='HK'&&packet.as_of===packet.day&&packet.hkex_total>0))return null;
    const seen=new Set();
    for(const row of rows){
      const code=row?.[0];
      if(!(mk==='HK'?/^[0-9]{5}\.HK$/:/^[0-9]{6}\.(SH|SZ|BJ)$/).test(code)
          ||!row[1]||seen.has(code)||scope==='internet'&&!internet.has(code))return null;
      seen.add(code);
    }
    return view;
  }
  let board=null;
  function create(host,environment){
    const {expected,icon}=environment;
    const previous=history.state?.equities||{};
    let scope=['internet','HK','CN'].includes(previous.scope)?previous.scope:'HK';
    let sort=previous.sort||'amount',direction=previous.direction===1?1:-1,page=previous.page||0;
    let job=0,timer,query=previous.query||'',directory,reading=false,failed=false,visible=[],visibleDay,focusKey,explicitSort=!!previous.explicitSort;
    const quotes={},previews={},panel=el('section','panel stock-panel'),bar=el('header','stock-top'),
      name=el('div','stock-heading'),title=el('h2','', '股票行情'),status=el('p','stock-date'),
      controls=el('div','stock-options'),tabs=el('div','segmented stock-tabs'),label=el('label','stock-query'),
      search=el('input'),breadth=el('div','stock-breadth'),summary=el('p','stock-results'),
      frame=el('div','stock-frame'),table=el('table','stock-table'),head=el('thead'),body=el('tbody'),
      pages=el('nav','stock-pages'),notice=el('div','stock-notice'),source=el('small','stock-source');
    tabs.setAttribute('role','group');tabs.setAttribute('aria-label','股票市场');
    for(const [key,text] of [['HK','全部港股'],['internet','互联网科技'],['CN','A 股']]){
      const b=button(text,()=>{
        if(scope===key)return;
        scope=key;page=0;explicitSort=false;sort='amount';direction=-1;paint();reload();
      });
      b.dataset.scope=key;
      tabs.append(b);
    }
    status.setAttribute('role','status');
    pages.setAttribute('aria-label','股票页码');
    search.type='search';search.placeholder='名称、拼音首字母或代码';search.autocomplete='off';
    search.value=query;search.id='stock-search';search.maxLength=60;search.setAttribute('aria-label','搜索股票');
    let sw=null,loading=false,industry=typeof previous.industry==='string'?previous.industry:'';
    const choice=el('select','stock-industry');
    choice.setAttribute('aria-label','按申万一级行业筛选股票');
    choice.hidden=true;
    choice.onchange=()=>{industry=choice.value;page=0;paint();};
    function syncIndustry(mk){
      choice.hidden=mk!=='CN'||!sw;
      if(mk!=='CN'||sw||loading||!window.GuanlanIndustries)return;
      loading=true;
      window.GuanlanIndustries.load().then(packet=>{
        if(!host.isConnected)return;
        sw=packet;
        choice.append(new Option('全部行业 申万一级',''));
        for(const {name,id,count} of [...sw.groups.values()].sort((a,b)=>a.name.localeCompare(b.name,'zh-CN')))
          choice.append(new Option(name+' '+count,id));
        choice.append(new Option('待归类','other'));
        if(industry!=='other'&&!sw.groups.has(industry))industry='';
        choice.value=industry;choice.hidden=market()!=='CN';
        if(!reading&&market()==='CN')paint();
      }).catch(()=>{industry='';if(!reading&&market()==='CN')paint();}).finally(()=>{loading=false;});
    }
    label.append(icon('search',17),search);controls.append(tabs,choice,label);name.append(title,status);
    bar.append(name,controls);
    table.append(head,body);frame.append(table);
    const owners=el('details','stock-owners'),ownerTarget=el('div','ow');
    const headline=el('summary','','前三大股东动向');
    headline.append(el('small','','按交易日查看买入和卖出'));
    owners.append(headline,ownerTarget);
    panel.append(bar,breadth,owners,summary,frame,notice,pages,source);host.replaceChildren(panel);
    const market=()=>scope==='CN'?'CN':'HK';
    let ownerReading=false,renderOwners,ownerKey='',validUntil=0;
    const selection={day:'',side:0};
    async function displayOwners(){
      if(!owners.open||!host.isConnected||ownerReading)return;
      if(!renderOwners||Date.now()>=validUntil){
        ownerReading=true;
        if(!renderOwners)ownerTarget.textContent='正在读取股东披露…';
        try{
          await Promise.all([fundAsset('/asset/ownership.js?v=87a05279262fe346'),
            fundAsset('/asset/ownership.css?v=12889bad643c43cb',true)]);
          renderOwners=await window.GuanlanOwnership.directory(ownerTarget,selection);
          validUntil=Date.now()+600000;ownerKey='';
        }catch{
          if(!renderOwners)ownerTarget.replaceChildren(button('暂时无法读取，点击重试',displayOwners));
          validUntil=Date.now()+60000;
        }finally{ownerReading=false;}
      }
      const id=scope+'|'+industry+'|'+!!sw+'|'+norm(query)+'|'+Boolean(norm(query)&&directory);
      if(renderOwners&&id!==ownerKey&&host.isConnected&&owners.open){
        ownerKey=id;
        renderOwners(market(),norm(query)||market()==='CN'&&industry?new Set(filter().map(r=>r.code)):scope==='internet'?internet:null);
      }
    }
    owners.addEventListener('toggle',displayOwners);
    function save(){
      history.replaceState({...history.state,equities:{scope,sort,direction,page,query,explicitSort,industry}},'');
    }
    function filter(){
      const mk=market(),pool=directory?.[mk]||[];
      let rows=scope==='internet'?pool.filter(r=>internet.has(r.code)):pool;
      if(mk==='CN'&&industry)rows=sw?rows.filter(r=>(sw.assets.get(r.code)?.id||'other')===industry):[];
      return norm(query)?results(rows,query,'股票',rows.length).rows:rows;
    }
    const columns=()=>[
      ['name','股票'], ['price','最新价'], ['change_pct','涨跌幅'], ['amount','成交额'],
      ['volume','成交量（股）'],['open','今开'],['high','最高'],['low','最低'],['previous_close','前收'],
      ...(market()==='HK'?[['pe','市盈率'],['pb','市净率']]:[]),['quote_timestamp','行情时间']
    ];
    function headings(){
      const tr=el('tr');
      for(const [key,text] of columns()){
        const th=el('th','field-'+key);th.scope='col';
        if(key==='name'){th.textContent=text;tr.append(th);continue;}
        const b=button(text,()=>{
          direction=sort===key?-direction:-1;
          sort=key;page=0;explicitSort=true;focusKey=key;paint();focusKey=null;
        });
        b.dataset.key=key;
        b.append(el('span','stock-order',key===sort?(direction===1?'↑':'↓'):'↕'));
        th.setAttribute('aria-sort',key===sort?direction===1?'ascending':'descending':'none');
        th.append(b);tr.append(th);
      }
      head.replaceChildren(tr);
    }
    function pager(total){
      const count=Math.ceil(total/size);
      pages.hidden=count<=1;pages.replaceChildren();
      if(count<=1)return;
      function move(to){
        const top=panel.getBoundingClientRect().top;
        page=Math.min(count-1,Math.max(0,to));paint();
        if(top<0)panel.scrollIntoView({block:'start',behavior:'instant'});
        head.querySelector('button')?.focus({preventScroll:true});
      }
      const prev=button('上一页',()=>move(page-1));prev.disabled=!page;
      const next=button('下一页',()=>move(page+1));next.disabled=page>=count-1;
      pages.append(prev);let last=-1;
      for(const index of [...new Set([0,page-1,page,page+1,count-1])].filter(i=>i>=0&&i<count)){
        if(index>last+1)pages.append(el('span','','…'));
        const n=button(String(index+1),()=>move(index));if(index===page)n.setAttribute('aria-current','page');
        pages.append(n);last=index;
      }
      pages.append(next);
    }
    function stockRow(r,q,idle,day){
      const row=el('tr'),cell=el('th','field-name'),wrap=el('div','stock-name'),
        a=el('a'),small=el('small','',r.counter?'临时 '+r.counter:r.code);
      const other=r.kind==='HK'&&({CNY:'人民币',USD:'美元'})[r.currency];
      if(other)small.textContent+=' '+other;
      if(r.kind==='CN'&&sw){
        const group=sw.assets.get(r.code);
        const subtitle=el('span','stock-sw',group?.name||'待归类');
        subtitle.title=[group?'申万一级 '+group.name+' 核对于 '+group.checked:'待归类',r.industry?'原细分 '+r.industry:''].filter(Boolean).join(' / ');
        small.append(subtitle);
      }
      a.href=href(r);a.title=r.name+' '+(r.counter?r.code+' ':'')+small.textContent;
      const txt=el('strong','',r.name);
      a.append(txt,small);
      const star=window.GuanlanFavorites?.button('stock',r.code,r.name,{compact:true});
      if(star)wrap.append(star);
      wrap.append(a);cell.scope='row';cell.append(wrap);row.append(cell);
      for(const [key] of columns().slice(1)){
        const v=q?.[key]??(key==='previous_close'?idle?.[1]:null);
        const td=el('td','field-'+key);
        if(key==='quote_timestamp'){
          const ts=q?.quote_timestamp||idle?.[0];
          const close=r.kind==='HK'&&q&&ts===day;
          td.textContent=close?'收盘':ts?ts.slice(11,19):'—';
          td.title=close?day+' 港交所收盘':ts?day+' '+ts.slice(11,19):'';
        }else if(key==='price'&&!q){
          td.textContent=idle?'未成交':'待更新';td.classList.add('stock-missing');
        }else{
          const label=value(v,key,market());
          const change=key==='price'||key==='change_pct'?q?.change_pct:null;
          if(Number.isFinite(v)&&(change>0||change<0)){
            td.classList.add(change>0?'up':'down');
            td.append(el('span','quote-number',label));
          }else td.textContent=label;
          if(Number.isFinite(v)){
            const money=['price','amount','open','high','low','previous_close'].includes(key);
            td.title=v.toLocaleString('zh-CN',{maximumFractionDigits:4})+(money?' '+(other||(r.kind==='HK'?'港元':'元')):'');
          }
        }
        row.append(td);
      }
      return row;
    }
    function paint(){
      if(!host.isConnected)return;
      const mk=market(),day=expected(mk),latest=quotes[mk];
      syncIndustry(mk);
      if(owners.open)displayOwners();
      const preview=!(mk==='CN'&&industry)&&(!directory||!latest||day&&day!==latest.day)
        ?previewFor(previews[mk],mk,scope,day,{sort,direction,page,query}):null;
      const feed=preview?previews[mk]:latest,usable=!!feed&&(!day||day===feed.day);
      const unit=mk==='HK'?'港元，其他币种另标':'元',period=usable?feed.day:day;
      title.textContent=scope==='internet'?'港股互联网科技':mk==='HK'?'港股行情':industry&&sw?'A 股 '+(sw.groups.get(industry)?.name||'待归类'):'A 股行情';
      for(const b of tabs.children){
        const active=b.dataset.scope===scope;
        b.classList.toggle('active',active);b.setAttribute('aria-pressed',String(active));
      }
      // Official closes and actual intraday ticks have distinct time bases.
      // A closing auction is never treated as a sampled minute.
      const sheet=usable&&mk==='HK'&&feed.hkex_close;
      const closes=sheet?.source==='hkex'&&sheet.day===period&&sheet.session_end?.startsWith(period+'T')&&
        Date.parse(sheet.session_end)<=Date.now()?sheet.items:null;
      const closed=usable&&mk==='HK'?(preview?feed.hkex_total:closes&&Object.keys(closes).length):0;
      status.textContent=[period,closed?'收盘行情':usable&&feed.as_of?'最新报价 '+feed.as_of.slice(11,19):failed?'行情读取失败':'行情更新中…',
        '价格和成交额单位为'+unit].filter(Boolean).join(' ');
      notice.hidden=true;notice.replaceChildren();
      if(failed||!directory&&!preview){
        notice.hidden=false;
        notice.textContent=failed?(usable?'本轮未能刷新，保留上次同日读数。':'目录或行情尚未载入。'):'正在载入股票目录…';
        if(failed)notice.append(button('重新读取',()=>reload(true),'outline-button'));
      }
      const sourceTag=closed?'港交所收盘数据 全市场 '+closed.toLocaleString('zh-CN')+' 只。其余标的保留实际报价时间。':
        mk==='HK'?(feed?.confirmed?.length?
        '腾讯行情 港交所已核对 '+feed.confirmed.length.toLocaleString('zh-CN')+' 只收盘价和成交量。':
        '腾讯行情 各股报价时间见表内。'):'沪深北交易行情 按各股实际报价时间展示。';
      source.textContent=scope==='internet'?'选取网站关注的港股互联网与科技公司。'+sourceTag:sourceTag;
      const focus=focusKey||head.querySelector(':focus')?.dataset.key;
      if(!head.childNodes.length||head.dataset.mode!==mk+sort+direction){
        headings();head.dataset.mode=mk+sort+direction;
        if(focus)head.querySelector('[data-key="'+focus+'"]')?.focus({preventScroll:true});
      }
      if(!preview&&(!directory||mk==='CN'&&industry&&!sw)){
        body.replaceChildren();pager(0);summary.textContent='';breadth.hidden=true;
        visible=[];visibleDay=period;
        return; // Keep the user's page number until we know how many pages there are.
      }
      const selected=preview?preview.rows.map(row=>item(mk,row)):filter().slice();
      const total=preview?preview.total:selected.length;
      const positions=usable?Object.fromEntries(feed.fields.map((v,i)=>[v,i])):{};
      const get=r=>{
        const row=closes?.[r.code];
        return Array.isArray(row)&&row[2]===period&&row.length===feed.fields.length&&Number.isFinite(row[0])&&row[0]>0?
          row:usable&&feed.items[r.code];
      };
      const idle=r=>usable&&!get(r)&&feed.no_trades?.[r.code];
      const raw=(r,key)=>get(r)?.[positions[key]];
      let [up,flat,down,untraded]=preview?.counts||[0,0,0,0];
      if(!preview)for(const r of selected){
        const pct=raw(r,'change_pct');
        if(Number.isFinite(pct)){if(pct>0)up++;else if(pct<0)down++;else flat++;}
        if(idle(r))untraded++;
      }
      breadth.replaceChildren();
      for(const [caption,count,cls] of [['上涨',up,'up'],['平盘',flat,'flat'],['下跌',down,'down']]){
        const box=el('div','stock-stat '+cls);box.append(caption,el('b','',count.toLocaleString('zh-CN')));breadth.append(box);
      }
      const scanned=up+down+flat,missing=total-scanned-untraded;
      breadth.hidden=!scanned;
      if(scanned){
        const gauge=document.createElementNS('http://www.w3.org/2000/svg','svg');
        gauge.setAttribute('viewBox','0 0 '+scanned+' 5');gauge.setAttribute('preserveAspectRatio','none');
        gauge.setAttribute('aria-hidden','true');let x=0;
        for(const [n,c] of [[up,'up'],[flat,'flat'],[down,'down']]){
          const rect=document.createElementNS(gauge.namespaceURI,'rect');
          rect.setAttribute('x',x);rect.setAttribute('width',n);rect.setAttribute('height',5);
          rect.setAttribute('class',c);gauge.append(rect);x+=n;
        }
        breadth.append(gauge);
      }
      summary.textContent=['共 '+total.toLocaleString('zh-CN')+' 只',untraded?'未成交 '+untraded+' 只':'',
        missing?'涨跌待更新 '+missing+' 只':''].filter(Boolean).join(' ');
      if(!selected.length&&directory){
        notice.hidden=false;
        notice.textContent='当前范围没有匹配的股票。';
        if(norm(query))for(const next of ['HK','CN'].filter(x=>x!==scope)){
          const count=results(directory[next],query,'股票',1).total;
          if(count)notice.append(button('查看'+types[next]+' '+count+' 项',()=>tabs.querySelector('[data-scope="'+next+'"]').click(),'outline-button'));
        }
      }
      const compare=(a,b)=>{
        const x=raw(a,sort),y=raw(b,sort);
        if(x==null||y==null)return (x==null)-(y==null);
        if(mk==='HK'&&a.currency!==b.currency&&['price','amount','open','high','low','previous_close'].includes(sort)){
          const rank={HKD:0,CNY:1,USD:2};
          return (rank[a.currency]||0)-(rank[b.currency]||0);
        }
        return x===y?0:(x>y?1:-1)*direction;
      };
      // Preserve the exact name, code or initials above weaker search matches.
      if(!norm(query)||explicitSort)selected.sort(compare);
      else {
        const probe=prepare(query);
        const ranked=new Map(selected.map(r=>[r,score(r,probe)]));
        selected.sort((a,b)=>ranked.get(a)-ranked.get(b)||compare(a,b));
      }
      page=Math.min(Math.max(0,page),Math.max(0,Math.ceil(total/size)-1));
      visible=selected.slice(page*size,(page+1)*size);visibleDay=period;
      const focusPath=body.querySelector('a:focus')?.getAttribute('href');
      const fragment=document.createDocumentFragment();
      for(const r of visible){
        const row=get(r);
        const q=row?Object.fromEntries(feed.fields.map((k,i)=>[k,row[i]])):null;
        fragment.append(stockRow(r,q,idle(r),period));
      }
      body.replaceChildren(fragment);
      if(focusPath)Array.from(body.querySelectorAll('a')).find(a=>a.getAttribute('href')===focusPath)?.focus({preventScroll:true});
      pager(total);save();
    }
    async function reload(force=false){
      clearTimeout(timer);
      if(document.hidden||!host.isConnected)return;
      const n=++job,mk=market();
      failed=false;
      if(!quotes[mk]&&page===0&&!norm(query)&&sort==='amount'&&direction===-1){
        load(mk.toLowerCase()+'-first',18000).then(packet=>{
          if(n!==job||market()!==mk||!host.isConnected||directory&&quotes[mk])return;
          previews[mk]=packet;
          if(!reading)paint();
        }).catch(()=>{}); // The full directory remains available without a preview.
      }
      const getRows=load('catalog').then(d=>{
        if(n!==job)return;
        directory=d;
        if(!reading&&(norm(query)||page>0||sort!=='amount'||direction!==-1))paint();
      });
      const getFeed=load(mk.toLowerCase(),force?0:24000).then(d=>{
        const prior=quotes[mk];
        if(!prior||d.day>prior.day)quotes[mk]=d;
        else if(d.day===prior.day){
          const recent=(d.as_of||'')>=(prior.as_of||'')?d:prior;
          // A slower raw response cannot replace an already received close.
          const closed=mk==='HK'&&(d.hkex_close||prior.hkex_close);
          quotes[mk]=closed?{...recent,hkex_close:closed}:recent;
        }
      });
      const results=await Promise.allSettled([getRows,getFeed]);
      if(job!==n||!host.isConnected)return;
      failed=results.some(r=>r.status==='rejected');
      if(!reading)paint();
      timer=setTimeout(()=>reload(),30000);
    }
    function update(){
      if(reading)return;
      query=search.value;page=0;explicitSort=false;paint();
    }
    search.addEventListener('compositionstart',()=>reading=true);
    search.addEventListener('compositionend',()=>{reading=false;update();});
    search.addEventListener('input',e=>{if(!e.isComposing)update();});
    const visibility=()=>{if(!document.hidden)reload();else clearTimeout(timer);};
    const stars=()=>{if(!reading)paint();};
    document.addEventListener('visibilitychange',visibility);
    window.addEventListener('guanlan:workspace',stars);
    window.addEventListener('guanlan:favorites',stars);
    function stop(){
      job++;clearTimeout(timer);document.removeEventListener('visibilitychange',visibility);
      window.removeEventListener('guanlan:workspace',stars);window.removeEventListener('guanlan:favorites',stars);
    }
    paint();reload();
    return {host,stop,reload,context:()=>({page:'stocks',section:scope,day:visibleDay,subjects:visible.map(r=>({type:'stock',code:r.code}))})};
  }
  function mount(host,environment){
    if(board?.host===host)return;
    board?.stop();board=host?create(host,environment):null;
  }
  // Reuse the site's instrument matching without starting a quote board
  // or opening a search result in a new page.
  async function lookup(query,limit=12) {
    const parts=await Promise.allSettled(['catalog','search'].map(name=>load(name)));
    const available=Object.assign({},...parts.map(p=>p.value));
    if(!available.index&&!available.HK)throw Error('directory');
    const rows=['index','HK','CN','listed','otc','sector'].flatMap(k=>available[k]||[]);
    const found=results(rows,query,'全部',limit);
    return {...found,partial:parts.some(p=>p.status==='rejected')};
  }
  // The dedicated index route reads only the index slice, and reuses the same
  // aliases, number boundaries and ranking as the global search.
  async function indices(force=false) {
    // The index-only snapshot is usually already present alongside the quotes.
    // Fall back to the complete directory on legacy or incomplete snapshots.
    let rows;
    const cached=cache.get('search');
    if((force||!(cached?.expires>Date.now()))&&window.GuanlanValuations?.read){
      try{
        const p=await window.GuanlanValuations.read('/data/index-liquidity.json',force);
        if(p?.schema_version===1&&Array.isArray(p.index)&&p.index.length>=6&&p.index.length<=2048&&
          p.index.every(r=>Array.isArray(r)&&typeof r[0]==='string'&&/^(?:\d{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|DJI|SPX|IXIC)$/.test(r[0])&&
            typeof r[1]==='string'&&r[1].trim())&&new Set(p.index.map(r=>r[0])).size===p.index.length){
          rows=p.index.map(r=>item('index',r));
        }
      }catch{/* The directory can still be read without liquidity data. */}
    }
    rows??=(await load('search',force?0:1800000)).index;
    return query=>query?results(rows,query,'指数',rows.length).rows:rows;
  }
  async function references(force=false){
    const directory=await load('index-directory',force?0:1800000);
    return query=>results(directory.reference,query,'指数',24);
  }
  window.GuanlanDirectory={bind,mount,lookup,indices,references,refresh:()=>board?.reload(true),context:()=>board?.context()};
})();
