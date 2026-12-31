// Load a verified stock date only after the reader enters historical intraday mode.
const price=n=>Number.isFinite(n)&&n>0&&n<1e12;
const validDay=d=>typeof d==='string'&&/^20\d\d-\d\d-\d\d$/.test(d)
  &&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d;
const safeCode=c=>typeof c==='string'&&/^[0-9]{6}\.(SH|SZ|BJ)$/.test(c);
function check(d,code){
  if(!safeCode(code)||d?.code!==code||d.source!=='stock_minute_close'||d.schema_version!==1)
    throw Error('unexpected asset');
}
export function dates(d,code){
  check(d,code);
  const a=d.sessions;
  if(!Array.isArray(a)||a.length>60||!a.every((x,i)=>validDay(x)&&(!i||a[i-1]>x)))throw Error('unexpected dates');
  return a;
}
export function minuteChart(d,code,day){
  check(d,code);
  if(!validDay(day)||day!==d.day)throw Error('unexpected date');
  if(d.status==='no_verified_series')return null;
  if(d.status!=='verified'||d.opening!==null&&!price(d.opening)
    ||d.previous_close!==null&&!price(d.previous_close)||!price(d.close)
    ||!Array.isArray(d.prices)||d.prices.length!==240||!d.prices.every(price)
    ||Math.abs(d.prices.at(-1)-d.close)>=.0001)throw Error('incomplete minute data');
  const observed=d.close_source==='session_observation';
  if((d.close_source!==undefined||d.close_at!==undefined)&&
    (!observed||!code.endsWith('.BJ')||d.close_at!==day+'T15:00:00+08:00'))
    throw Error('unexpected close source');
  const pair=(m,p)=>[day+'T'+String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0')+':00+08:00',p];
  const points=d.prices.map((v,i)=>pair(i<120?571+i:781+(i-120),v));
  if(d.opening!==null)points.unshift(pair(570,d.opening));
  return {intraday:{measure:'price',day,points,previous_close:d.previous_close,
    basis_label:'盘后核验 240 个交易分钟'+(d.opening!==null?'，另含 09:30 记录':'')+' 原始价格未复权'+
      (observed?' 15:00 取自当日留存的收盘报价':'')}};
}
function button(label,cls,action,description){
  const n=document.createElement('button');
  n.type='button';n.textContent=label;n.className=cls;n.onclick=action;
  if(description)n.setAttribute('aria-label',description);
  return n;
}
export function controls(host,code,setView,selected){
  if(!safeCode(code))throw Error('not a mainland stock');
  const url='/data/cycles/stock/'+code+'.json?view=minutes';
  let controller=null,list=[],choice='',lastTime='',seq=0,fetched=0,active=null;
  const bank=new Map();
  const select=document.createElement('select');
  select.setAttribute('aria-label','回看交易日');
  select.className='ac-select';
  select.onchange=()=>choose(select.value);
  const older=button('‹','ac-arrow',()=>choose(list[list.indexOf(choice)+1]),'上一个归档交易日');
  const newer=button('›','ac-arrow',()=>choose(list[list.indexOf(choice)-1]),'下一个归档交易日');
  const retry=button('重新读取','ac-retry',()=>open(choice,lastTime));
  const label=document.createElement('span');label.className='ac-replay-note';
  label.setAttribute('role','status');
  const ask=button('问研究助手 ↗','ac-replay-ask',()=>{
    const minute=selected()?.slice(0,5);
    if(!minute||!active)return;
    const question=code+' 在 '+active+' 的 '+minute+'，股价和前5个交易日的相同时刻相比如何？';
    window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question}}));
  });
  host.replaceChildren(older,select,newer,label,retry,ask);
  function reset(message,mayRetry=false){
    active=null;
    label.textContent=message;retry.hidden=!mayRetry;ask.hidden=true;
    older.disabled=!choice||list.indexOf(choice)>=list.length-1;
    newer.disabled=!choice||list.indexOf(choice)<1;
    select.disabled=!list.length;
    setView(null,message);
  }
  function token(){
    controller?.abort();
    controller=new AbortController();
    return ++seq;
  }
  async function get(address){
    const aborter=controller;
    const timeout=setTimeout(()=>aborter.abort(),8000);
    try{
      const reply=await fetch(address,{signal:aborter.signal,credentials:'same-origin'});
      if(!reply.ok)throw Error('unavailable');
      return await reply.json();
    }finally{clearTimeout(timeout);}
  }
  async function choose(day,time){
    if(!day||!list.includes(day))return;
    lastTime=time||selected()?.slice(0,5)||lastTime;
    const id=token();
    choice=select.value=day;
    reset('读取分钟价格…');
    try{
      let chart=bank.get(day);
      if(!chart){
        const raw=await get(url+'&day='+day);
        if(id!==seq)return;
        chart=minuteChart(raw,code,day);
        if(!chart){reset('该日无完整记录');return;}
        if(bank.size>=6)bank.delete(bank.keys().next().value);
        bank.set(day,chart);
      }
      if(id!==seq)return;
      active=day;
      label.textContent='已归档 '+list.length+' 天';
      ask.hidden=false;
      setView(chart,'',lastTime);
    }catch{if(id===seq)reset('读取失败',true);}
  }
  async function open(day,time){
    const id=token();
    if(!list.length||Date.now()-fetched>180000||day&&!list.includes(day)){
      reset('读取交易日…');
      try{
        const raw=await get(url);
        if(id!==seq)return;
        list=dates(raw,code);fetched=Date.now();
        bank.clear();
        select.replaceChildren(...list.map(d=>new Option(d,d)));
      }catch{if(id===seq)reset('暂时无法读取',true);return;}
    }
    if(!list.length){reset('暂无已核验交易日',true);return;}
    if(day&&!list.includes(day)){
      choice='';select.selectedIndex=-1;
      reset('该日不在归档期内');return;
    }
    return choose(day||(list.includes(choice)?choice:list[0]),time);
  }
  function stop(){
    if(active)lastTime=selected()?.slice(0,5)||lastTime;
    seq++;controller?.abort();
  }
  return {open,stop};
}
