// Shared controls are progressive enhancements. All state stays in the original
// buttons, date fields and selects so existing chart handlers remain authoritative.
(() => {
  'use strict';
  const root=document.documentElement;
  if(root.hasAttribute('data-glass-controls'))return;
  const quiet=matchMedia('(prefers-reduced-motion: reduce)');
  const system=matchMedia('(forced-colors: active)');
  const fieldSelector=['input[type=date]','#flow-date','#announcement-date','#economic-pick','#bond-yield-year','.month-nav select#month',
    'select[aria-label="选择持仓报告期"]','select[aria-label="按股东交易日筛选"]',
    'select[data-glass-list]'].join(',');
  const groups=['.segmented','.order-tabs','.cy-periods','.fundamental-periods','.bench-period',
    '.val-chart-periods','.compass-switch','.flow-periods','.report-windows','.ix-switch',
    '.ac-controls','.phase-switch','.gl-periods','.switcher','.favorite-filters','.policy-topics','[id=vd-tabs]'];
  const tabs=groups.join(',');
  const current=':is(.active,.selected,[aria-pressed=true],[aria-selected=true],[aria-current=true])';
  const closest=(node,query)=>node?.closest?.(query);
  function listen(target,type,fn,opts={}) {
    target.addEventListener(type,fn,opts);
    return ()=>target.removeEventListener(type,fn,opts);
  }

  // Animate a single, empty lens behind the real labels. A click may rebuild
  // the chart synchronously. In that case resolve only the same local group.
  const journals=new WeakMap();
  let pending=0,sequence=0;
  function travel(event) {
    if(quiet.matches||system.matches||event.button>0)return;
    const button=closest(event.target,'button');
    if(!button||button.disabled||button.getAttribute('aria-disabled')==='true')return;
    const group=button.parentElement;
    if(!group?.matches(tabs))return;
    const kind=groups.find(name=>group.matches(name));
    if(button.matches(current))return;
    const old=group.querySelectorAll(':scope > button'+current);
    if(old.length!==1||old[0].hidden)return;
    const start=old[0].getBoundingClientRect(),host=group.getBoundingClientRect();
    if(!start.width||!host.width)return;
    const anchor=group.closest('[id]'),tag=group.getAttribute('aria-label'),id=button.id;
    const index=Array.prototype.indexOf.call(group.children,button);
    const text=button.textContent.trim();
    cancelAnimationFrame(pending);
    const request=++sequence;
    let since;
    function slide(){
      if(request!==sequence||quiet.matches||system.matches)return;
      const now=performance.now(),elapsed=since==null?0:now-since;
      if(elapsed>=306)return;
      let active=button;
      if(!active.isConnected&&id)active=document.getElementById(id);
      if(!active?.isConnected){
        const box=anchor?.id&&document.getElementById(anchor.id);
        if(!box)return;
        const matches=(box.matches(kind)?[box]:[...box.querySelectorAll(kind)]).filter(el=>
          el.getAttribute('aria-label')===tag&&el.children[index]?.textContent.trim()===text);
        if(matches.length!==1)return;
        active=matches[0].children[index];
      }
      const dest=active.parentElement;
      if(!dest?.matches(kind)||!active.matches(current)||quiet.matches||
          dest.querySelectorAll(':scope > button'+current).length!==1)return;
      journals.get(dest)?.();
      const r=active.getBoundingClientRect(),b=dest.getBoundingClientRect();
      if(!r.width||!r.height||Math.abs(host.width-b.width)>12)return;
      const x=r.left-b.left, y=r.top-b.top;
      const dx=start.left-host.left-x+(start.width-r.width)/2,dy=start.top-host.top-y;
      if(Math.abs(dy)>r.height*2.4||Math.hypot(dx,dy)<1)return;
      since??=now;
      const props={x:x+dest.scrollLeft-dest.clientLeft,y:y+dest.scrollTop-dest.clientTop,w:r.width,h:r.height,dx,dy,
        r0:start.width/r.width,stretch:Math.min(1.24,(start.width/r.width+1)*.5+.16)};
      for(const [k,v]of Object.entries(props))
        dest.style.setProperty('--gl-'+k,v.toFixed(3)+(k==='r0'||k==='stretch'?'':'px'));
      dest.style.setProperty('--gl-delay',-Math.round(elapsed)+'ms');
      const done=e=>{
        if(e&&(e.target!==dest||e.animationName!=='gl-travel'))return;
        clearTimeout(limit);off();watch.disconnect();
        dest.removeAttribute('data-gl-moving');dest.style.removeProperty('--gl-delay');
        for(const key of Object.keys(props))dest.style.removeProperty('--gl-'+key);
        journals.delete(dest);
      };
      // A freshly delivered article or quote can replace this group mid-slide.
      // Resume at the same elapsed time. Never hold up data to finish an effect.
      const watch=new MutationObserver(()=>{
        if(dest.isConnected)return;
        done();
        if(request===sequence)pending=requestAnimationFrame(slide);
      });
      for(let n=dest.parentElement;n;n=n.parentElement)watch.observe(n,{childList:true});
      const off=listen(dest,'animationend',done);
      const limit=setTimeout(done,400-elapsed);
      journals.set(dest,done);
      dest.setAttribute('data-gl-moving','');
    }
    pending=requestAnimationFrame(slide);
  }
  listen(document,'click',travel,true);

  // The click is already committed. Never change hit testing while a finger
  // is down or touch the geometry measured by the sliding selection lens.
  const pressable=[
    '.outline-button','.text-button','.filter','.cycle-launch','.benchmark-toggle',
    '.index-ask','.compass-ask','.agency-label','.news-read-with','.library-filter-link',
    '.assistant-control','.assistant-copy','.assistant-ref','#assistant-send',
    '.guanlan-favorite','.pair-pick','.fund-reset','#overview-jump','#nav-picker-trigger',
    '#fund-previous','#fund-next','.festival-seal','.festival-small',
    ':is(.agency-controls,.index-pages,.economic-nav,.stock-pages,.ip-pages,.vd-pager,.vd-actions)>button'
  ].join(',');
  const softKeys='.assistant-suggestion,.glance-reading,.digest-column>summary,.stat-card,.ip-toggle,.library-buttons>button';
  const touches=new Map();
  function clearTouches(){
    for(const animation of touches.values())animation.cancel();
    touches.clear();
  }
  function press(event){
    if(!event.isTrusted||event.button>0||quiet.matches||system.matches||document.hidden)return;
    const b=closest(event.target,'button,summary,a.outline-button,a.assistant-ref');
    if(!b||b.disabled||b.getAttribute('aria-disabled')==='true'||b.closest('[inert]'))return;
    let part=b,amount='.956';
    if(b.matches('.nav>button')){
      part=b.querySelector('svg');
      amount='.84';
    }else if(b.matches(softKeys))amount='.988';
    else if(!b.matches(pressable)||b.parentElement?.matches(tabs))return;
    // News categories and market cards can be rebuilt by their own click.
    // Match only the same stable key, once. Leave the selected item alone
    // if another input or a navigation has already replaced this view.
    if(b.matches('.filter-group>.filter,.stat-card')){
      const id=b.id,label=b.textContent.trim();
      requestAnimationFrame(()=>{
        if(quiet.matches||system.matches||document.hidden)return;
        const next=b.isConnected?b:id?document.getElementById(id):
          [...document.querySelectorAll('.filter-group>.filter')].find(el=>el.textContent.trim()===label);
        if(next?.matches('.filter-group>.filter,.stat-card'))settle(next,amount);
      });
    }else settle(part,amount);
  }
  function settle(part,amount){
    if(!part?.animate||touches.has(part))return;
    const motion=part.animate([
      {scale:'1',easing:'cubic-bezier(.2,.65,.38,1)'},
      {scale:amount,offset:.31,easing:'cubic-bezier(.18,.72,.27,1)'},
      {scale:'1'}
    ],{duration:210});
    touches.set(part,motion);
    motion.onfinish=motion.oncancel=()=>{
      if(touches.get(part)===motion)touches.delete(part);
    };
  }
  if(window.CSS?.supports('scale','1')){
    listen(document,'click',press,{capture:true,passive:true});
    listen(window,'pagehide',clearTouches);
    listen(document,'visibilitychange',()=>{if(document.hidden)clearTouches();});
    if(quiet.addEventListener)listen(quiet,'change',clearTouches);
    if(system.addEventListener)listen(system,'change',clearTouches);
  }


  if(!Object.hasOwn(HTMLElement.prototype,'popover')||typeof HTMLElement.prototype.showPopover!=='function')return;
  const pad=n=>String(n).padStart(2,'0');
  const utc=s=>new Date(s+'T00:00:00Z');
  const iso=t=>t.toISOString().slice(0,10);
  const dateId=/^\d{4}-\d{2}-\d{2}$/;
  function today(){
    const now=new Date();
    return now.getFullYear()+'-'+pad(now.getMonth()+1)+'-'+pad(now.getDate());
  }
  function addDay(s,n){const t=utc(s);t.setUTCDate(t.getUTCDate()+n);return iso(t)}
  function addMonth(s,n){
    const t=utc(s),d=t.getUTCDate();
    t.setUTCDate(1);t.setUTCMonth(t.getUTCMonth()+n+1,0);t.setUTCDate(Math.min(d,t.getUTCDate()));
    return iso(t);
  }
  function make(tag,cls,text){
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!=null)n.textContent=text;
    return n;
  }
  function btn(cls,text,label,run){
    const n=make('button',cls,text);
    n.type='button';n.setAttribute('aria-label',label);
    n.addEventListener('click',run);
    return n;
  }
  function symbol(id,label,fn){
    const n=btn('gl-icon gl-'+id,null,label,fn);
    n.append(make('span'));return n;
  }
  function getField(node){
    const x=closest(node,fieldSelector);
    if(!x||system.matches||x.matches(':disabled,[readonly],[multiple],[data-native-picker]'))return null;
    if(x.tagName==='INPUT'){
      if(x.type!=='date'||!dateId.test(x.min)||!dateId.test(x.max)||x.max<x.min||Number(x.step)>1)return null;
    }else if(x.tagName!=='SELECT'||!x.options.length||x.size>1)return null;
    return x;
  }
  const labels={'flow-date':'资金统计截止日','bond-yield-year':'国债收益率年份','announcement-date':'公告披露日期'};
  let opened=null;
  function dismiss(focus=false){opened?.close(focus)}
  // Don't replace a date selector while the user is paging through its calendar.
  // Unrelated feeds and the data fetches keep running. Share one deferred redraw.
  if(window.GuanlanGlass)window.GuanlanGlass.hold=(scope,redraw)=>{
    if(!opened||!scope?.contains(opened.field)||!opened.field.isConnected)return false;
    opened.redraw=redraw;
    return true;
  };
  function toggle(field){
    if(opened?.field===field){dismiss(true);return}
    dismiss();
    const select=field.tagName==='SELECT';
    const optionList=select?Array.from(field.options):[];
    const pickable=optionList.filter(o=>!o.disabled&&!o.parentElement.disabled);
    if(select&&!pickable.length)return;
    // Market data can rerender a select after it opens. Validate against
    // its current options before publishing a change to the original control.
    const months=select&&optionList.every(o=>/^\d{4}-(0[1-9]|1[0-2])$/.test(o.value));
    const forDates=select&&optionList.length>14&&optionList.every(o=>dateId.test(o.value)&&o.text.trim()===o.value);
    const title=labels[field.id]||field.getAttribute('aria-label')||field.labels?.[0]?.firstChild?.textContent.trim()||'选择日期';
    const layer=make('div','gl-picker');
    layer.id='gl-date-panel';layer.setAttribute('popover','manual');layer.setAttribute('role','dialog');
    layer.setAttribute('aria-label',title);
    const inside=field.closest('dialog[open],[popover]:popover-open')||document.body;
    const cleanup=[];
    const prior=['aria-expanded','aria-haspopup','aria-controls'].map(k=>[k,field.getAttribute(k)]);
    let raf=0,closed=false,focusTarget;
    function close(focus){
      if(closed)return;
      const redraw=opened?.redraw;
      closed=true;opened=null;
      cancelAnimationFrame(raf);
      for(const dispose of cleanup)dispose();
      for(const [key,val] of prior)if(val==null)field.removeAttribute(key);else field.setAttribute(key,val);
      field.removeAttribute('data-gl-open');
      if(layer.matches(':popover-open'))layer.hidePopover();
      layer.remove();
      if(focus&&field.isConnected)field.focus({preventScroll:true});
      if(redraw)requestAnimationFrame(()=>{if(field.isConnected)redraw()});
    }
    function choose(value){
      if(closed||!field.isConnected||field.matches(':disabled,[readonly]')||
        (select?!pickable.some(o=>o.value===value&&o.isConnected&&!o.disabled&&!o.parentElement.disabled):
          value<field.min||value>field.max||field.glassDates&&!field.glassDates.includes(value))){
        close(false);return;
      }
      const changed=field.value!==value;
      close(true);
      if(!changed)return;
      field.value=value;
      field.dispatchEvent(new Event('input',{bubbles:true}));
      field.dispatchEvent(new Event('change',{bubbles:true}));
    }
    function place(){
      raf=0;
      if(!field.isConnected||!field.getClientRects().length){close(false);return}
      const v=window.visualViewport;
      const width=v?.width||innerWidth,height=v?.height||innerHeight,margin=10;
      const left=v?.offsetLeft||0,top=v?.offsetTop||0;
      layer.style.setProperty('--gl-space',Math.max(80,height-2*margin)+'px');
      const r=field.getBoundingClientRect(),w=layer.offsetWidth,h=layer.offsetHeight;
      const clamp=(n,l,m)=>Math.max(l,Math.min(m,n));
      const x=width<520?(width-w)/2+left:clamp(r.left,left+margin,left+width-w-margin);
      const roomBelow=height+top-r.bottom,roomAbove=r.top-top;
      const over=roomBelow<h+18&&roomAbove>roomBelow;
      const y=clamp(over?r.top-h-7:r.bottom+7,top+margin,top+height-h-margin);
      layer.style.left=Math.round(x)+'px';layer.style.top=Math.round(y)+'px';
      layer.style.transformOrigin=Math.round(clamp(r.left+r.width/2-x,10,w-10))+'px '+(over?'100%':'0%');
    }
    function position(){if(!raf&&!closed)raf=requestAnimationFrame(place)}
    function focusInside(n){
      if(!n||!n.isConnected||closed)return;
      n.focus({preventScroll:true});
      const list=n.closest('.gl-options')||(layer.scrollHeight>layer.clientHeight?layer:null);
      if(list){
        const b=n.getBoundingClientRect(),r=list.getBoundingClientRect();
        if(b.top<r.top)list.scrollTop-=r.top-b.top;
        if(b.bottom>r.bottom)list.scrollTop+=b.bottom-r.bottom;
      }
    }
    const caption=make('div','gl-kicker');
    caption.append(make('span','gl-name',title),symbol('close','关闭日期选择',()=>close(true)));
    layer.append(caption);
    let onKey;
    if(select&&!forDates&&!months){
      layer.classList.add('gl-menu');
      const years=field.id==='bond-yield-year'||field.dataset.glassList==='years';
      const list=make('div','gl-options'+(years?' gl-years':''));
      list.setAttribute('role','listbox');list.setAttribute('aria-label',title);
      let active=Math.max(0,pickable.findIndex(o=>o.selected));
      const actions=pickable.map((o,i)=>{
        const n=btn('gl-option',o.text,o.text,()=>choose(o.value));
        n.setAttribute('role','option');n.setAttribute('aria-selected',String(o.selected));
        n.tabIndex=i===active?0:-1;
        n.onfocus=()=>{actions[active].tabIndex=-1;active=i;n.tabIndex=0};
        list.append(n);return n;
      });
      layer.append(list);focusTarget=actions[active];
      onKey=e=>{
        const stride=years?3:1;
        const move={ArrowUp:-stride,ArrowDown:stride,ArrowLeft:-1,ArrowRight:1,Home:-active,End:actions.length-1-active,PageUp:-6,PageDown:6};
        if(!Object.hasOwn(move,e.key))return;
        e.preventDefault();focusInside(actions[Math.max(0,Math.min(active+move[e.key],actions.length-1))]);
      };
    }else{
      const pool=months?pickable.map(o=>o.value+'-01').sort():forDates?pickable.map(o=>o.value).sort():field.glassDates;
      const available=pool?new Set(pool):null;
      const min=select?pool[0]:field.min,max=select?pool.at(-1):field.max;
      const valid=d=>d>=min&&d<=max&&(!available||available.has(d));
      const floor=min.slice(0,7),ceil=max.slice(0,7),now=today();
      const pair=field.closest('.cy-dates,.bench-dates,.val-chart-inputs,.fundamental-date-tools');
      const fields=pair?[...pair.querySelectorAll('input[type=date]')].filter(x=>x.getClientRects().length&&x.value):[];
      const range=fields.length===2?fields.map(n=>n.value).sort():[];
      const peer=fields.find(x=>x!==field),other=peer?.value;
      const peerLabel=peer?.getAttribute('aria-label')||(peer===fields[0]?'起始日期':'结束日期');
      const recent=pool?.length?pool.filter(valid).at(-1)||max:max;
      if(months)layer.classList.add('gl-month-picker');
      const initial=months?field.value+'-01':field.value,home=months?'months':'days';
      let cursor=valid(initial)?initial:recent,mode=home,yearPage;
      const bar=make('div','gl-turn'),shell=make('div','gl-sheet');
      const foot=make('div','gl-foot');
      const companion=make('span','',months?field.value.replace('-',' 年 ')+' 月':
        other?peerLabel+' '+other:available?'仅可选有记录的日期':min+' 起');
      const backTo=months?field.dataset.thisMonth||now.slice(0,7):now;
      const latest=months?recent.slice(0,7):recent;
      const target=months&&valid(backTo+'-01')?backTo:latest;
      const jump=btn('gl-jump',months?(target===backTo?'本月':'最新月份'):target===now?'今天':'最新日期',
        '选择 '+target,()=>choose(target));
      jump.title=target;foot.append(companion,jump);
      layer.append(bar,shell,foot);
      const yearOf=()=>Number(cursor.slice(0,4));
      const limit=d=>d<min?min:d>max?max:d;
      const nominal=x=>Math.floor((x-Number(min.slice(0,4)))/12)*12+Number(min.slice(0,4));
      function draw(focus=''){
        const y=yearOf(),m=cursor.slice(0,7);
        if(mode!=='years')yearPage=nominal(y);
        const first=mode==='years'?yearPage:mode==='months'?y:m;
        const before=mode==='days'?floor:Number(floor.slice(0,4));
        const after=mode==='days'?ceil:Number(ceil.slice(0,4));
        function shift(n){
          if(mode==='years')yearPage+=n*12;
          else cursor=limit(addMonth(cursor,(mode==='days'?1:12)*n));
          draw(n===1?'next':'prev');
        }
        const unit={years:'一组年份',months:'一年',days:'一月'}[mode];
        const back=symbol('prev','上'+unit,()=>shift(-1)),next=symbol('next','下'+unit,()=>shift(1));
        back.disabled=first<=before;next.disabled=mode==='years'?first+11>=after:first>=after;
        const title=make('div','gl-turn-title');title.setAttribute('aria-live','polite');
        title.append(btn('gl-year',mode==='years'?yearPage+' – '+Math.min(yearPage+11,after):y+' 年','选择年份',()=>{
          mode=mode==='years'?home:'years';draw('cell');
        }));
        if(!months&&mode!=='years')title.append(btn('gl-month',mode==='months'?'选择月份':Number(m.slice(5))+' 月','选择月份',()=>{
          mode=mode==='months'?'days':'months';draw('cell');
        }));
        bar.replaceChildren(back,title,next);
        const pane=make('div','gl-page gl-'+mode);
        pane.setAttribute('role','group');pane.setAttribute('aria-label',mode==='days'?m:'可选'+(mode==='years'?'年份':'月份'));
        const cells=[];
        if(mode==='days'){
          for(const name of '一二三四五六日')pane.append(make('span','gl-weekday',name));
          const start=m+'-01',step=(utc(start).getUTCDay()+6)%7;
          for(let i=0;i<42;i++){
            const d=addDay(start,i-step);
            if(!d.startsWith(m)){
              const blank=make('span','gl-blank',Number(d.slice(8)));
              blank.setAttribute('aria-hidden','true');pane.append(blank);continue;
            }
            const b=btn('gl-cell',Number(d.slice(8)),d,()=>choose(d));
            b.dataset.date=d;b.disabled=!valid(d);
            if(range.length&&d>=range[0]&&d<=range[1]&&!b.disabled)b.classList.add('gl-between');
            if(d===other)b.classList.add('gl-other');
            if(d===now)b.setAttribute('aria-current','date');
            b.setAttribute('aria-pressed',String(d===field.value));
            cells.push({b,value:d});pane.append(b);
          }
        }else{
          for(let i=0;i<12;i++){
            const year=mode==='years',value=year?String(yearPage+i):y+'-'+pad(i+1);
            if(year&&yearPage+i>after)break;
            const label=year?value:i+1+' 月';
            const b=btn('gl-cell',label,year?value+' 年':y+' 年 '+label,()=>{
              if(months&&!year){choose(value);return}
              cursor=limit(value+(year?cursor.slice(4,7):'')+'-01');
              mode=year?'months':'days';draw('cell');
            });
            b.disabled=value<min.slice(0,value.length)||value>max.slice(0,value.length)
              ||Boolean(pool&&!pool.some(d=>d.startsWith(value)&&valid(d)));
            b.setAttribute('aria-pressed',String(field.value.startsWith(value)));
            cells.push({b,value});pane.append(b);
          }
        }
        shell.replaceChildren(pane);
        const enabled=cells.filter(x=>!x.b.disabled);
        const item=enabled.find(x=>cursor.startsWith(x.value))||enabled[0];
        for(const {b,value}of enabled){
          b.tabIndex=item?.b===b?0:-1;
          b.onfocus=()=>{
            for(const x of enabled)x.b.tabIndex=x.b===b?0:-1;
            if(mode==='days')cursor=value;
            else if(months&&mode==='months')cursor=value+'-01';
          };
        }
        focusTarget=item?.b||title.firstChild;
        if(focus){
          place();
          focusInside(focus==='prev'&&!back.disabled?back:focus==='next'&&!next.disabled?next:focusTarget);
        }
        onKey=e=>{
          if(!closest(e.target,'.gl-cell'))return;
          const k=e.key;
          if(!['ArrowRight','ArrowLeft','ArrowUp','ArrowDown','PageUp','PageDown','Home','End'].includes(k))return;
          e.preventDefault();
          const at=enabled.findIndex(x=>x.b===e.target);
          if(at<0)return;
          if(mode!=='days'){
            if(k==='PageUp'||k==='PageDown'){
              if(k==='PageUp'&&!back.disabled)shift(-1);
              if(k==='PageDown'&&!next.disabled)shift(1);
              return;
            }
            const dx={ArrowRight:1,ArrowLeft:-1,ArrowUp:-3,ArrowDown:3,Home:-at,End:12};
            focusInside(enabled[Math.max(0,Math.min(at+dx[k],enabled.length-1))]?.b);return;
          }
          let proposed=cursor;
          const dx={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7};
          if(k==='Home'||k==='End')proposed=(k==='Home'?enabled[0]:enabled.at(-1)).value;
          else if(Object.hasOwn(dx,k))proposed=limit(addDay(cursor,dx[k]));
          else proposed=limit(addMonth(cursor,(e.shiftKey?12:1)*(k==='PageUp'?-1:1)));
          const sign=proposed<cursor?-1:1;
          if(!valid(proposed)&&pool){
            proposed=sign>0?pool.find(x=>x>=proposed&&valid(x)):pool.findLast(x=>x<=proposed&&valid(x));
          }
          if(!proposed||!valid(proposed))return;
          cursor=proposed;
          const found=enabled.find(x=>x.value===cursor);
          if(found)focusInside(found.b);else draw('cell');
        };
      }
      draw();
    }
    function keys(e){
      if(e.key==='Escape'){
        e.preventDefault();e.stopPropagation();close(true);return;
      }
      if(layer.contains(e.target)){
        // Don't let hotkeys in a chart or its enclosing dialog consume picker keys.
        if(e.key!=='Tab'){onKey?.(e);e.stopPropagation()}
      }
    }
    opened={field,close};
    inside.append(layer);
    try{layer.showPopover()}catch{
      close(true);
      try{field.showPicker?.()}catch{}
      return;
    }
    field.setAttribute('aria-haspopup','dialog');field.setAttribute('aria-expanded','true');
    field.setAttribute('aria-controls',layer.id);field.dataset.glOpen='';
    place();focusInside(focusTarget);
    // A late overview card can resize independently of the normal feed redraw.
    // Keep the active input under its picker, but never counter a user's scroll.
    const overview=field.closest('.market-overview');
    const pin=overview&&inside===document.body&&window.ResizeObserver;
    let alignedY=window.scrollY;
    function aligned(){
      if(Math.abs(window.scrollY-alignedY)<=1)return true;
      if(!pin||window.scrollY>=alignedY)return false;
      // If the page shrinks under the viewport, the browser can clamp scrollY
      // to the new bottom even before ResizeObserver delivers the size change.
      const scroller=document.scrollingElement;
      const limit=scroller.scrollHeight-scroller.clientHeight;
      return alignedY>limit&&Math.abs(window.scrollY-limit)<=1;
    }
    if(pin){
      let top=field.getBoundingClientRect().top,width=innerWidth;
      const shifts=new ResizeObserver(()=>{
        if(closed||!field.isConnected||!aligned())return;
        const current=field.getBoundingClientRect().top;
        if(width===innerWidth&&Math.abs(current-top)>1){
          window.scrollBy({top:current-top,behavior:'instant'});
        }
        alignedY=window.scrollY;
        top=field.getBoundingClientRect().top;width=innerWidth;
        place();
      });
      shifts.observe(overview);
      cleanup.push(()=>shifts.disconnect());
    }
    cleanup.push(listen(document,'keydown',keys,true),
      listen(document,'pointerdown',e=>{if(!layer.contains(e.target)&&field!==e.target)close(false)},true),
      // WebKit gives the parent dialog focus between pointerdown and click
      // on a button. The field and the top layer still belong to that dialog.
      listen(document,'focusin',e=>{
        if(e.target!==inside&&!layer.contains(e.target)&&field!==e.target)close(false);
      },true),
      listen(window,'resize',position,{passive:true}),
      listen(document,'scroll',e=>{
        if(e.target===document&&aligned())return;
        if(!layer.contains(e.target))close(false);
      },{passive:true,capture:true}),
      listen(window,'pagehide',()=>close(false)),
      listen(document,'visibilitychange',()=>{if(document.hidden)close(false)}),
      listen(layer,'toggle',e=>{if(e.newState==='closed')close(false)}));
    if(window.visualViewport)cleanup.push(listen(window.visualViewport,'resize',position,{passive:true}));
    // Polling can replace the whole section. Observe only the field's ancestry
    // and only for the lifetime of this picker.
    const observer=new MutationObserver(()=>{
      if(!field.isConnected||field.matches(':disabled,[readonly]')||!field.getClientRects().length)close(false);
    });
    for(let node=field;node;node=node.parentElement)observer.observe(node,{childList:true,attributes:true,
      attributeFilter:['hidden','disabled','readonly','min','max','open']});
    cleanup.push(()=>observer.disconnect());
  }
  root.setAttribute('data-glass-controls','');
  listen(document,'mousedown',event=>{
    if(event.button===0&&getField(event.target))event.preventDefault();
  },true);
  listen(document,'click',event=>{
    const field=getField(event.target);
    if(!field||event.defaultPrevented||event.button>0)return;
    event.preventDefault();toggle(field);
  },true);
  listen(document,'keydown',event=>{
    const field=getField(event.target);
    if(!field||event.defaultPrevented||event.ctrlKey||event.metaKey)return;
    if(event.key==='Enter'||event.key===' '||(event.altKey&&event.key==='ArrowDown')||event.key==='F4'){
      event.preventDefault();toggle(field);
    }
  },true);
})();
