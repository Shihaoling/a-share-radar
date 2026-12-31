// Public aggregate receipts only. No polling of the one-file-per-stock data.
(()=>{
  'use strict';
  const get=id=>document.getElementById('mk-'+id);
  const text=(id,s)=>{if(get(id).textContent!==s)get(id).textContent=s;};
  const day=d=>typeof d==='string'&&/^20\d\d-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d;
  const stamp=d=>typeof d==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00$/.test(d)&&Number.isFinite(Date.parse(d));
  const nat=(n,max=100000)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
  const count=new Intl.NumberFormat('zh-CN');
  const fmt=n=>count.format(n);
  const when=s=>s.slice(5,10)+' '+s.slice(11,16);
  const labels={published:'已发布',verified:'待发布',retry:'待重试',pending:'待补采'};
  const track=get('dates');
  let pointer=-1, days=[],proof=[],timer=0,previous='',delay=90000,loading=false,failed=false,retryAt=0;
  function valid(r){
    if(r?.schema_version!==1||!r.minutes&&!r.history)return false;
    const m=r.minutes,h=r.history,s=h?.stocks;
    if(m&&(!day(m.day)||!stamp(m.checked_at)||m.per_day!==240||!nat(m.attempted)||m.attempted===0||
      !nat(m.complete,m.attempted)||m.eligible!=null&&(!nat(m.eligible)||m.eligible<m.attempted||!nat(m.suspended))))return false;
    if(h&&(!day(h.target)||!day(h.start)||h.start>h.target||h.goal!==60||
       !nat(h.domestic,h.goal)||!nat(h.south,h.goal)||!nat(h.closed,h.south)))return false;
    if(!s)return true;
    return stamp(s.checked_at)&&nat(s.verified,h.goal)&&nat(s.published,s.verified)&&nat(s.records,6000000)
      &&Array.isArray(s.sessions)&&s.sessions.length===h.goal
      &&s.sessions.every((z,i)=>Array.isArray(z)&&z.length===2&&day(z[0])&&typeof z[1]==='string'&&
        Object.hasOwn(labels,z[1])&&(!i||s.sessions[i-1][0]<z[0]))
      &&s.sessions[0][0]===h.start&&s.sessions.at(-1)[0]===h.target
      &&s.sessions.filter(z=>z[1]==='published').length===s.published
      &&s.sessions.filter(z=>['published','verified'].includes(z[1])).length===s.verified;
  }
  function readDays(s){
    const r=s.daily;
    if(!Array.isArray(r)||r.length!==s.sessions.length)return [];
    let total=0;
    for(const [i,row] of r.entries()){
      if(!Array.isArray(row)||row.length!==3)return [];
      const [rows,matched,closed]=row,verified=['verified','published'].includes(s.sessions[i][1]);
      if(verified?(!nat(rows)||!rows):rows!==null)return [];
      if(matched!==null&&(!nat(matched)||!matched||rows!==null&&rows<matched))return [];
      if(closed!==null&&typeof closed!=='boolean')return [];
      total+=rows??0;
    }
    return total===s.records?r:[];
  }
  let books=new Map();
  function readBooks(a){
    const result=new Map();
    if(!a||!nat(a.days,60)||!a.days||a.capacity!==60||!day(a.first)||!day(a.last)||
       !Array.isArray(a.sessions)||a.sessions.length>60)return result;
    const full=[];
    for(const entry of a.sessions){
      if(!Array.isArray(entry)||entry.length!==3)return new Map();
      const [d,n,total]=entry;
      if(!day(d)||!nat(total)||!nat(n,total)||!n||result.has(d))return new Map();
      if(n===total)full.push(d);
      result.set(d,{status:n===total?'complete':'venues',n,total});
    }
    if(full.length!==a.days||full.sort()[0]!==a.first||full.at(-1)!==a.last||
       result.size-full.length!==(a.sh_sz_only??0))return new Map();
    for(const {d,n,total,held} of pendingDays(a))result.set(d,{status:"partial",n,total,held});
    return result;
  }
  function minuteText(d){
    const row=books.get(d);
    if(!row)return '历史分时 暂无完整归档回执';
    if(row.status==='partial')return '历史分时 已核验 '+fmt(row.n)+' / '+fmt(row.total)+' 只，还差 '+fmt(row.total-row.n)+' 只'+holdText(row);
    if(row.status==='venues')return '历史分时 沪深 '+fmt(row.n)+' 只可回看，北交所待复核';
    return '历史分时 '+fmt(row.n)+' 只可回看，共 '+fmt(row.n*240)+' 条';
  }
  // Already published dates are authoritative, including SH/SZ-only books.
  function pendingDays(a){
    if(!a)return [];
    const other=Array.isArray(a.other_days)&&a.other_days.length<=2?a.other_days:[];
    const seen=new Set(Array.isArray(a.sessions)?a.sessions.slice(0,60).map(r=>r?.[0]):[]);
    const items=[];
    for(const row of [a.progress,...other]){
      if(!row||!day(row.day)||seen.has(row.day)||!stamp(row.checked_at)||
        row.checked_at.slice(0,10)<row.day||!nat(row.eligible)||!nat(row.verified,row.eligible)||row.verified===row.eligible)continue;
      const {verified:n,eligible:total,day:d}=row,rest=total-n;
      const held=nat(row.unmatched_closes,rest)?row.unmatched_closes:0;
      items.push({d,n,total,rest,held});
      seen.add(d);
    }
    return items;
  }
  function holdText(row){
    return row.held?' 北交所 '+fmt(row.held)+' 只待复核收盘价':'';
  }
  function focusReceipt(d,event){
    const i=days.findIndex(row=>row[0]===d);
    if(i<0||get('stock-view').hidden)return;
    receiptPointer={x:event.clientX,y:event.clientY};
    select(i);
    track.focus({preventScroll:true});
    const box=get('day-proof').getBoundingClientRect();
    if(box.bottom>innerHeight-32||box.top<10){
      get('day-proof').scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
    }
  }
  function queueRows(rows,active){
    const host=get('queue');
    if(!host)return;
    const old=new Map(Array.from(host.children,b=>[b.dataset.day,b]));
    rows.forEach(({d,n,total,rest,held},idx)=>{
      let b=old.get(d);
      if(!b){
        b=document.createElement('button');
        b.type='button';
        b.dataset.day=d;
        const date=document.createElement('time');
        date.dateTime=d;
        date.textContent=d.slice(5);
        const rail=document.createElement('span');
        rail.className='mk-fill';rail.setAttribute('aria-hidden','true');
        rail.append(document.createElement('i'));
        b.append(date,document.createElement('span'),document.createElement('span'),rail);
        b.addEventListener('click',e=>focusReceipt(d,e));
      }
      old.delete(d);
      const label=fmt(n)+' / '+fmt(total)+' 只',info=held===rest?'收盘复核 '+fmt(rest):'待核 '+fmt(rest);
      b.disabled=!active?.some(s=>s[0]===d);
      b.toggleAttribute('data-held',held===rest);
      b.setAttribute('aria-label',d+' 已核验 '+label+'，还差 '+fmt(rest)+' 只'+holdText({held})+(b.disabled?'':'。查看这一天'));
      b.title=b.getAttribute('aria-label');
      if(b.children[1].textContent!==label)b.children[1].textContent=label;
      if(b.children[2].textContent!==info)b.children[2].textContent=info;
      b.lastElementChild.firstElementChild.style.transform='scaleX('+(n/total)+')';
      if(host.children[idx]!==b)host.insertBefore(b,host.children[idx]||null);
    });
    for(const b of old.values())b.remove();
    host.hidden=!rows.length;
  }
  function markBooks(){
    const visible=books.size>0;
    track.toggleAttribute('data-books',visible);
    get('track-key').hidden=!visible;
    let n=0;
    for(let i=0;i<days.length;i++){
      const node=track.children[i],status=books.get(days[i][0])?.status;
      if(status==='complete')n++;
      if(status&&node.dataset.minute!==status)node.dataset.minute=status;
      if(!status&&node.dataset.minute)delete node.dataset.minute;
    }
    if(visible)text('book-key','下排分时已完整归档 '+n+' 天');
  }
  function dayProof(i){
    const row=proof[i];
    get('day-proof').hidden=!row;
    if(!row)return;
    const [rows,matched,closed]=row;
    text('focus-day',days[i][0]);
    get('minute-day').hidden=!books.size;
    if(books.size)text('day-detail',minuteText(days[i][0]));
    text('day-rows',rows==null?'待核验':fmt(rows)+' 条');
    text('day-verified',matched==null?'待核验':fmt(matched)+' 只');
    text('day-south',closed==null?'待核验':closed?'休市':'已核验');
  }
  function activity(receipt){
    const last=receipt?.last_at;
    get('activity').hidden=!stamp(last);
    if(!stamp(last))return;
    text('last-write','最近写入 '+when(last));
    const {from_at:start,through:end,minutes:bins}=receipt;
    get('window').hidden=true;
    text('added','');
    if(!stamp(start)||!stamp(end)||start>last||last>end||
       !Array.isArray(bins)||!bins.length||bins.length>12||
       !bins.every(n=>nat(n,240000)&&n%240===0))return;
    const first=Math.floor(Date.parse(start)/300000);
    const final=Math.floor(Date.parse(end)/300000);
    if(final-first+1!==bins.length||!bins.some(Boolean))return;
    const total=bins.reduce((a,b)=>a+b,0),peak=Math.max(...bins);
    const label=s=>s.slice(11,16),begin=start.slice(0,10)===end.slice(0,10)?label(start):when(start);
    text('added','新增 '+fmt(total)+' 条');
    text('from',begin);
    text('through',label(end));
    get('window').hidden=false;
    const bar=get('bins');
    bar.hidden=bins.length<2;
    bar.setAttribute('aria-label',begin+' 至 '+label(end)+' 核验的历史分钟记录，按 5 分钟分组为 '+bins.map(fmt).join('、')+' 条');
    bar.replaceChildren(...bins.map((n,i)=>{
      const el=document.createElement('i');
      el.style.height=(100*n/peak)+'%';
      el.toggleAttribute('data-empty',!n);
      const t=(first+i)*5+480;
      const hm=[Math.floor(t/60)%24,t%60].map(x=>String(x).padStart(2,'0')).join(':');
      el.title=(i===0?begin:hm)+' 起核验 '+fmt(n)+' 条';
      return el;
    }));
  }
  function select(i){
    if(!days.length||!Number.isInteger(i))return;
    i=Math.max(0,Math.min(days.length-1,i));
    if(i===pointer)return;
    if(pointer!==-1)track.children[pointer]?.removeAttribute('data-current');
    pointer=i;
    track.children[i].setAttribute('data-current','');
    const [d,status]=days[i],s=d+' '+labels[status];
    track.setAttribute('aria-valuenow',String(i+1));
    track.setAttribute('aria-valuetext',s);
    text('sample',s);
    dayProof(i);
  }
  function showTimeline(history,archive){
    books=readBooks(archive);
    const s=history.stocks;
    text('fund-verified',fmt(s.verified));
    text('fund-goal','/ '+history.goal+' 个交易日已核验');
    text('fund-info','已发布 '+s.published+' 天 已核验 '+fmt(s.records)+' 条个股记录');
    text('fund-check',when(s.checked_at)+' 核验');
    text('start',history.start.slice(5));
    text('end',history.target.slice(5));
    proof=readDays(s);
    if(days.length===s.sessions.length&&days.every(([d,k],i)=>d===s.sessions[i][0]&&k===s.sessions[i][1])){
      markBooks();
      dayProof(pointer);
      return;
    }
    const date=days[pointer]?.[0];
    days=s.sessions;
    track.replaceChildren(...days.map(([,status])=>{
      const node=document.createElement('i');
      node.dataset.mkState=status;
      node.setAttribute('aria-hidden','true');
      return node;
    }));
    markBooks();
    const counters=[];
    for(const [status,label] of Object.entries(labels)){
      const n=days.filter(d=>d[1]===status).length;
      if(!n)continue;
      const item=document.createElement('li');
      item.dataset.mkState=status;
      item.textContent=label+' '+n;
      counters.push(item);
    }
    get('legend').replaceChildren(...counters);
    const i=days.findIndex(d=>d[0]===date);
    pointer=-1;
    select(i>=0?i:days.length-1);
  }
  function show(data){
    const {minutes:m,history:h}=data;
    get('grid').hidden=false;
    get('minutes').hidden=!m;
    get('funds').hidden=!h?.stocks;
    get('books').hidden=!h;
    if(m){
      const total=m.eligible??m.attempted;
      text('min-day',m.day);
      text('min-count',fmt(m.complete));
      text('min-total','/ '+fmt(total)+' 只'+(m.eligible==null?'已检查':''));
      text('min-info','每只 240 个交易分钟 共 '+fmt(m.complete*240)+' 条');
      get('min-fill').style.width=Math.min(100,100*m.complete/total)+'%';
      text('min-detail',m.eligible==null?'应采股票总数待复核，当前仅统计已检查的股票。':
        (m.eligible===m.complete?'已覆盖全部应采股票。':'还有 '+fmt(m.eligible-m.complete)+' 只待补齐。')+
        (m.suspended?'全天停牌 '+fmt(m.suspended)+' 只单列。':''));
      const a=m.archive;
      const ok=!!(a&&nat(a.days,60)&&a.days&&a.capacity===60&&day(a.first)&&day(a.last)&&a.first<=a.last);
      get('archive').hidden=!ok;
      if(ok){
        const extra=nat(a.sh_sz_only,60-a.days)?a.sh_sz_only:0;
        text('archive-dates','全市场可回看 '+a.days+' / '+a.capacity+' 个交易日');
        activity(a.activity);
        const rows=pendingDays(a);
        queueRows(rows,h?.stocks?.sessions);
        const messages=[];
        if(!rows.length)messages.push(a.first+' 至 '+a.last+(a.days<60?' 盘后继续核对早期记录':''));
        if(extra)messages.push('另有 '+extra+' 天沪深已可回看，北交所收盘价待复核');
        if(rows.length&&!get('queue'))messages.push(rows.map(x=>x.d+' 已核验 '+fmt(x.n)+' / '+fmt(x.total)+' 只').join(' '));
        text('archive-progress',messages.join('。'));
        get('archive-progress').hidden=!messages.length;
      }
      text('min-check',when(m.checked_at)+' 核验');
    }
    if(h){
      const span=h.start+' 至 '+h.target;
      text('fund-range',span);
      get('stock-view').hidden=!h.stocks;
      if(h.stocks)showTimeline(h,m?.archive);
      text('a',h.domestic+' / '+h.goal+' 天');
      text('a-text',span+' 按沪深交易日核对');
      text('south',h.south+' / '+h.goal+' 天');
      text('south-text','截至 '+h.target+' 有交易 '+(h.south-h.closed)+' 天，休市 '+h.closed+' 天');
    }
    const done=h?.stocks?.published===60&&m?.complete===m?.eligible&&m?.eligible&&h.domestic===60&&h.south===60;
    const checkedAt=m?.archive?.activity?.last_at??m?.archive?.progress?.checked_at;
    const advancing=stamp(checkedAt)&&Math.abs(Date.now()-Date.parse(checkedAt))<900000;
    delay=done&&!advancing?600000:90000;
    const remaining=m?.archive?.capacity===60&&nat(m.archive.days,60)?60-m.archive.days:null;
    text('note',done&&remaining?'最新交易日与 60 日资金已核验，历史分时还有 '+remaining+' 天待完整归档。时间均为北京时间。':
      done?'最近一期已核验。盘后继续复查，按北京时间显示。':'盘后按缺口补采，分批发布。按北京时间显示。');
  }
  function pick(event){
    if(!days.length)return;
    const rect=track.getBoundingClientRect();
    select(Math.floor((event.clientX-rect.left)/rect.width*days.length));
  }
  let receiptPointer=null;
  track.addEventListener('pointerdown',e=>{receiptPointer=null;pick(e);});
  track.addEventListener('pointermove',e=>{
    // WebKit may retarget a stationary mouse as the slider scrolls under it.
    // Returning to a date must not turn a layout change into a selection.
    if(e.pointerType!=='mouse'&&!e.buttons)return;
    if(receiptPointer&&!e.buttons&&Math.abs(receiptPointer.x-e.clientX)<1&&Math.abs(receiptPointer.y-e.clientY)<1)return;
    receiptPointer=null;
    pick(e);
  },{passive:true});
  track.addEventListener('keydown',e=>{
    const next={ArrowLeft:pointer-1,ArrowDown:pointer-1,ArrowRight:pointer+1,ArrowUp:pointer+1,
      Home:0,End:days.length-1,PageDown:pointer-5,PageUp:pointer+5};
    if(!Object.hasOwn(next,e.key))return;
    e.preventDefault();select(next[e.key]);
  });
  get('day-ask').addEventListener('click',()=>{
    const d=days[pointer]?.[0];
    if(day(d))window.dispatchEvent(new CustomEvent('guanlan:ask',
      {detail:{question:d+' 的股票分钟和个股资金数据补齐了吗？'}}));
  });
  get('ask').addEventListener('click',()=>window.dispatchEvent(new CustomEvent('guanlan:ask',
    {detail:{question:'股票分钟行情和个股资金历史补齐了吗？还有多少天待发布？'}})));
  async function load(){
    clearTimeout(timer);
    if(loading||document.hidden)return;
    if(Date.now()<retryAt){
      timer=setTimeout(load,Math.min(2147483647,retryAt-Date.now()));
      return;
    }
    loading=true;
    let wait=0;
    try{
      const r=await fetch('/data/market-coverage.json',{cache:'no-cache',signal:AbortSignal.timeout(6500)});
      if(!r.ok){
        const header=r.headers.get('Retry-After');
        if(header)wait=/^\d+$/.test(header)?Number(header)*1000:Date.parse(header)-Date.now();
        throw Error('unavailable');
      }
      const body=await r.text();
      if(body!==previous||failed){
        const data=JSON.parse(body);
        if(!valid(data))throw Error('unconfirmed');
        show(data);
        previous=body;
      }
      failed=false;
      retryAt=Date.now()+5000;
    }catch{
      failed=true;
      retryAt=Date.now()+Math.max(120000,wait||0);
      text('note',previous?'暂时无法更新，保留上一次核验结果。':'行情进度暂时无法读取，将自动重试。历史快讯可单独查看。');
    }finally{
      loading=false;
      if(!document.hidden)timer=setTimeout(load,Math.min(2147483647,Math.max(failed?120000:delay,wait||0)));
    }
  }
  document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden)void load();});
  void load();
})();
