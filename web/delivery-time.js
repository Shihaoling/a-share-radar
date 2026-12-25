// A scheduled, changed response is only a candidate. The actual visible view
// must accept it and survive a frame. The sink sees bins, never a row or time.
function createDeliveryMeter(report) {
  let epoch=0;
  const meter={start};
  const invalidate=()=>{epoch++;};
  document.addEventListener('visibilitychange',invalidate);
  window.addEventListener('pagehide',invalidate);
  window.addEventListener('radar:navigate',invalidate);
  function start(key){
    const kind=key==='liveQuotes'?'q':key==='cloudNews'?'n':null;
    if(!kind||!state[key]?.version)return;
    const prior=state[key],token=epoch;
    const active=()=>token===epoch&&!document.hidden&&!state.demo&&
      (kind==='q'?state.page==='overview'&&indexView.region==='china':
        state.page==='news'&&newsPageView.section==='news'&&newsPageView.quickPage===1);
    if(!active())return;
    const now=Date.now(),start=performance.now();
    return (response,packet)=>{
      const end=performance.now(),read=end-start;
      const header=k=>response.headers.get(k);
      const at=Date.parse(header('Date')),file=Date.parse(header('Last-Modified'));
      const wait=Math.floor((now-file)/1000);
      if(!active()||state[key]!==prior||!packet.version||packet.version===prior.version||response.status!==200||response.redirected||
         Number(header('Age'))!==0||!(at>=file&&at>=now-2000&&at<=now+read+1000&&
         wait>=0&&wait<360&&read>=0&&read<6000))return;
      const time=chinaClock.format(at);
      const open=expectedIndexSession('CN',at)&&(time<='11:30:59'||time>='13:00'&&time<='15:00:59');
      if(wait>=(kind==='n'?90:open?60:360))return;
      const candidates=[];
      const live=()=>active()&&state[key]===packet;
      meter[kind]=add;
      function clear(){if(meter[kind]===add)delete meter[kind];}
      setTimeout(clear,3000);
      function add(node,source){
        if(!live()||!node)return;
        const stamp=source?file/1000-Math.floor(source/1000):null;
        if(stamp===null?kind==='q':!(stamp>=0&&stamp<(kind==='q'?600:86400)))return;
        candidates.push({node,stamp});
        if(candidates.length===1)requestAnimationFrame(()=>{
          clear();
          const entry=live()&&candidates.find(visible);
          if(entry)requestAnimationFrame(()=>{
            const paint=performance.now()-end;
            if(!(live()&&visible(entry)&&paint>=0&&paint<3000&&
                 Math.abs(Date.now()-now-read-paint)<500))return;
            const source=entry.stamp===null?'x':Math.floor(entry.stamp/(kind==='n'?10:1));
            report([kind+(open?'i':'o'),source,wait,Math.floor(read/10),Math.floor(paint/10)].join('.'));
          });
        });
      }
    };
  }
  function visible({node}){
    if(!node.isConnected||node.checkVisibility?.({opacityProperty:true,visibilityProperty:true})===false)return false;
    const r=node.getBoundingClientRect();
    const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2;
    const y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
    return r.width>0&&r.height>0&&node.contains(document.elementFromPoint(x,y));
  }
  return meter;
}

// A maximum of one anonymous, credentialless POST per document. No retry,
// pixel fallback, identifiers or client storage. Never change a data request.
(() => {
  const allowed=()=>!navigator.webdriver&&navigator.doNotTrack!=='1'&&!navigator.globalPrivacyControl&&!document.hidden;
  if(!['https://mystockmarket.online','https://www.mystockmarket.online'].includes(location.origin)||
     !allowed()||window!==window.top||!window.requestAnimationFrame)return;
  let done=false;
  window.GuanlanArrival=createDeliveryMeter(sample=>{
    if(done||!allowed())return;
    done=true;
    delete window.GuanlanArrival;
    if(Math.random()<1/8)fetch('/api/arrival-time',{method:'POST',headers:{'X-Arrival-Time':sample},
      credentials:'omit',referrerPolicy:'no-referrer',mode:'same-origin',redirect:'error',
      cache:'no-store',priority:'low'}).catch(()=>{});
  });
})();
