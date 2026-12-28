/* Use the browser's own history so a return restores the actual parent
   (including its hash, search terms, selected item and scroll position). */
(() => {
  'use strict';
  const start=new URL(location.href), entryCode=start.searchParams.get('code');
  const root=start.pathname==='/'||start.pathname==='/index.html';
  let viaLink=!!entryCode&&root&&/^#funds(?:-otc)?$/.test(start.hash);
  const sameSite=url=>{try{return !!url&&new URL(url).origin===location.origin;}catch{return false;}};
  // Production suppresses referrers, including entry URLs. Remember only
  // opaque history keys in this tab. No referrer or return URL is transmitted.
  const keys='guanlan.navigation.keys',arrivalKey='guanlan.navigation.pending';
  const nav=window.navigation;
  function known(){
    try{
      const raw=JSON.parse(sessionStorage.getItem(keys)||'[]');
      return Array.isArray(raw)?raw:[];
    }catch{return [];}
  }
  function remember(){
    const key=nav?.currentEntry?.key;
    if(!key)return;
    try{sessionStorage.setItem(keys,JSON.stringify([...known().filter(k=>k!==key).slice(-79),key]));}catch{}
  }
  remember();
  nav?.addEventListener?.('currententrychange',remember);
  function arrivalId(url){
    const u=new URL(url,location.href);
    return u.pathname.replace(/index\.html$/,'')+'|'+(u.pathname==='/'?u.hash:'');
  }
  try{
    const pending=JSON.parse(sessionStorage.getItem(arrivalKey)||'null');
    sessionStorage.removeItem(arrivalKey);
    if(pending&&pending.id===arrivalId(location.href)&&Math.abs(Date.now()-pending.time)<45000&&
       performance.getEntriesByType('navigation')[0]?.type==='navigate'&&history.length>1){
      history.replaceState({...history.state,fromWorkbench:true},'');
    }
  }catch{}
  function canReturn(){
    if(history.length<2)return false;
    if(nav?.currentEntry&&nav.entries){
      const before=nav.entries()[nav.currentEntry.index-1];
      if(before)return sameSite(before.url)||known().includes(before.key)||!!history.state?.fromWorkbench;
      if(!nav.canGoBack)return false;
    }
    return !!history.state?.fromWorkbench||sameSite(document.referrer);
  }

  function snapshot(){
    if(!root&&!/^\/(?:sector|asset|valuations|reports)\//.test(location.pathname))return;
    const pane=document.querySelector('#sector-quote-scroll');
    const reading={y:Math.round(window.scrollY),route:location.pathname+location.search+location.hash,
      list:pane?.scrollTop,table:document.querySelector('.stock-frame')?.scrollLeft,
      search:document.getElementById('market-search')?.value?.slice(0,64)};
    window.dispatchEvent(new CustomEvent('guanlan:save-view',{detail:reading}));
    try{history.replaceState({...history.state,reading},'');}catch{}
  }
  function restore(){
    const s=history.state?.reading;
    if(!s||s.route!==location.pathname+location.search+location.hash)return;
    const input=document.getElementById('market-search');
    if(input&&!input.value&&s.search)input.value=s.search;
    if(!(s.y||s.list||s.table||s.search&&!input))return;
    const cancel=new AbortController(),options={passive:true,signal:cancel.signal};
    const end=()=>{cancel.abort();observer.disconnect();clearTimeout(stop);};
    let last=0;
    const apply=()=>{
      if(cancel.signal.aborted)return;
      if(s.route!==location.pathname+location.search+location.hash){end();return;}
      const input=document.getElementById('market-search');
      if(s.search&&input&&!input.value)input.value=s.search;
      const pane=document.querySelector('#sector-quote-scroll'),table=document.querySelector('.stock-frame');
      if(s.list&&pane)pane.scrollTop=s.list;
      if(s.table&&table)table.scrollLeft=s.table;
      if(s.y>0&&Math.abs(window.scrollY-s.y)>2)window.scrollTo({top:s.y,behavior:'instant'});
      if((!s.search||input)&&window.scrollY>=s.y-2&&(!s.list||pane?.scrollTop>=s.list-2)&&(!s.table||table?.scrollLeft>=s.table-2)){
        if(last++>1)end();
      }
    };
    const observer=new MutationObserver(()=>{if(!cancel.signal.aborted)requestAnimationFrame(apply);});
    const stop=setTimeout(end,5500);
    for(const type of ['pointerdown','wheel','keydown','touchstart','hashchange','radar:navigate','pagehide'])window.addEventListener(type,end,options);
    observer.observe(document.getElementById('app')||document.body,{childList:true,subtree:true});
    requestAnimationFrame(apply);
  }

  document.addEventListener('click',event=>{
    if(event.defaultPrevented||event.button!==0||event.ctrlKey||event.shiftKey||event.altKey||event.metaKey)return;
    const dialogBack=event.target.closest?.('[data-dialog-back]');
    if(dialogBack){
      const dialog=dialogBack.closest('dialog');
      const direct=viaLink&&dialog?.classList.contains('fund-detail')&&new URL(location.href).searchParams.get('code')===entryCode;
      if(direct&&canReturn()){event.preventDefault();history.back();return;}
      const close=dialog?.querySelector('.fund-detail-close');
      if(close)close.click();else dialog?.close();
      return;
    }
    const a=event.target.closest?.('a[href]');
    if(!a||a.target==='_blank'||!sameSite(a.href)||a.hasAttribute('download'))return;
    if(a.hasAttribute('data-go-back')){
      if(canReturn()){event.preventDefault();history.back();}
      return;
    }
    // Opening an index from its quote card is an in-document navigation.
    // Preserve normal new-tab, modified click and direct URL behavior.
    if(root&&a.closest('.index-room')&&window.GuanlanIndices?.follow?.(a)){
      event.preventDefault();
      return;
    }
    if(!a.getAttribute('href')?.startsWith('#')){
      snapshot();remember();
      if(a.pathname!==location.pathname||a.search!==location.search){
        try{sessionStorage.setItem(arrivalKey,JSON.stringify({id:arrivalId(a.href),time:Date.now()}));}catch{}
      }
    }
  },true);
  document.addEventListener('close',e=>{if(e.target?.classList?.contains('fund-detail'))viaLink=false;},true);
  // The streaming shell can install its main bundle after pageshow.
  function arrival(e){
    remember();
    if(!e?.persisted&&performance.getEntriesByType('navigation')[0]?.type==='back_forward')requestAnimationFrame(restore);
  }
  if(document.readyState==='complete')arrival();
  else window.addEventListener('pageshow',arrival,{once:true});
  window.addEventListener('popstate',()=>setTimeout(restore,0));
  window.GuanlanNavigation={
    push(url){
      if(new URL(url,location.href).href===location.href)return;
      viaLink=false;snapshot();history.pushState({fromWorkbench:true},'',url);
    },
    reading:()=>history.state?.reading
  };
})();
