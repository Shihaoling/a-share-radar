'use strict';
(() => {
  const $=id=>document.getElementById(id);
  let session=null, mode='login', busy=false;
  const params=new URLSearchParams(location.search), wantsAdmin=params.get('next')==='/admin/';
  const favorites=globalThis.GuanlanFavorites;
  const intent=favorites?.item(params.get('favorite'),params.get('code'),params.get('label'));
  let filter='', visibleLimit=40, importing=false;
  const labels={index:'指数',sector:'板块',stock:'股票',fund:'基金'};
  const status=text=>{$('favorite-status').textContent=text;};
  const make=(tag,text)=>{const el=document.createElement(tag);el.textContent=text;return el;};
  function legacyTargets(){
    try {
      const raw=JSON.parse(localStorage.getItem('guanlan.favorites')||'[]');
      return Array.isArray(raw)?[...new Set(raw.map(code=>favorites.item('sector',code)?.code)
        .filter(code=>code&&!favorites.has('sector',code)))]:[];
    }catch{return [];}
  }
  const sections={
    reading:'市场简评与周报',flows:'每日资金动向',compass:'市场风向标',fundamentals:'成交、融资与估值',
    bonds:'中债收益率',study:'指数研究',etf:'ETF 份额异动',sectors:'板块行情',
    calendar:'重要经济指标日历',trend:'指数趋势'
  };
  const savedKey=e=>e.kind+':'+e.code;
  let annotations=new Map(),workspace=null,owner=null,epoch=0,editing=null,order=[],hidden=new Set();
  const groups=()=>[...new Set([...annotations.values()].map(r=>r.folder).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
  const searchText=v=>v.normalize('NFKC').toLocaleLowerCase('zh-CN').trim();
  function option(label,value){
    const el=make('option',label);el.value=value;return el;
  }
  function discardPrivate(){
    ++epoch;owner=null;annotations.clear();workspace=null;editing=null;order=[];hidden.clear();
    filter='';visibleLimit=40;
    for(const dialog of [$('favorite-editor'),$('layout-editor')]){
      if(dialog.open)dialog.close();
      dialog.querySelector('form').reset();
      dialog.querySelector('.editor-message').textContent='';
    }
    $('favorite-folder').value=$('favorite-note').value=$('collection-query').value='';
    $('editing-title').textContent='整理收藏';
    $('saved-folders').replaceChildren();$('collection-folder').replaceChildren();
    $('layout-items').replaceChildren();$('open-layout').hidden=$('reload-private').hidden=true;
    $('collection-filters').hidden=true;
  }
  function accept(data){
    if(!session?.user||data.user?.username!==session.user.username||favorites.username()!==data.user.username||
       data.csrf_token!==session.csrf_token||!Array.isArray(data.annotations)||!data.workspace?.layout)return false;
    annotations=new Map(data.annotations.map(r=>[savedKey(r),r]));
    workspace=data.workspace;owner=data.user.username;
    $('reload-private').hidden=true;
    $('open-layout').hidden=false;
    paintFavorites();
    return true;
  }
  async function readPrivate(){
    if(!session?.user||session.user.username!==favorites.username())return;
    const seq=++epoch;
    try{
      const data=await call('collection');
      if(seq===epoch&&!accept(data))throw Error('账户已变更');
    }catch(error){
      if(seq!==epoch)return;
      if([401,403].includes(error.status)){
        discardPrivate();
        $('favorites').hidden=true;$('favorite-list').replaceChildren();
        favorites.refresh().catch(()=>{});
      }else{
        $('reload-private').hidden=false;status('分组与备注尚未读取。');
      }
    }
  }
  function editFavorite(entry){
    if(!workspace||owner!==session?.user?.username)return;
    const row=annotations.get(savedKey(entry));
    editing={kind:entry.kind,code:entry.code,revision:row?.revision||''};
    $('editing-title').textContent=entry.name;
    $('saved-folders').replaceChildren(...groups().map(g=>option(g,g)));
    $('favorite-folder').value=row?.folder||'';$('favorite-note').value=row?.note||'';
    $('favorite-pinned').checked=!!row?.pinned;
    $('threshold-fields').hidden=entry.code.endsWith('.OF');
    $('alert-threshold').value=row?.threshold??'';
    $('favorite-editor').showModal();
    $('favorite-folder').focus({preventScroll:true});
  }
  function paintOrder(){
    const list=$('layout-items');list.replaceChildren();
    order.forEach((key,i)=>{
      const row=document.createElement('li'),label=document.createElement('label'),box=document.createElement('input');
      box.type='checkbox';box.checked=!hidden.has(key);box.dataset.section=key;
      box.addEventListener('change',()=>{if(box.checked)hidden.delete(key);else hidden.add(key);});
      label.append(box,sections[key]);row.append(label);
      for(const [direction,sign,name] of [[-1,'↑','上移'],[1,'↓','下移']]){
        const button=make('button',sign),next=i+direction;
        button.id='move-'+key+'-'+direction;button.type='button';
        button.setAttribute('aria-label',name+sections[key]);button.disabled=next<0||next>=order.length;
        button.addEventListener('click',()=>{
          [order[i],order[next]]=[order[next],order[i]];paintOrder();
          const target=$(button.id);(target.disabled?$('move-'+key+'-'+(-direction)):target).focus({preventScroll:true});
        });
        row.append(button);
      }
      list.append(row);
    });
  }
  let layoutRevision='';
  async function save(dialog,edit){
    if(!workspace||owner!==favorites.username()||owner!==session.user?.username)return;
    const button=dialog.querySelector('[type=submit]'),note=dialog.querySelector('.editor-message');
    const principal=owner,token=session.csrf_token;
    ++epoch;button.disabled=true;note.textContent='保存中…';
    try{
      const result=await favorites.saveCollection(edit);
      if(principal!==owner||token!==session?.csrf_token||!accept(result))return;
      ++epoch;dialog.close();
      status(edit.layout?'市场总览布局已更新。':'收藏设置已保存。');
    }catch(error){
      if(principal===owner&&token===session?.csrf_token){
        note.textContent=error.status===409?'此项已在别处修改。请复制未保存的内容，关闭后重新编辑。':error.message;
        if(error.status===409)readPrivate();
      }
    }finally{button.disabled=false;}
  }
  function bindSettings(){
    for(const dialog of [$('favorite-editor'),$('layout-editor')]){
      dialog.querySelector('.dismiss').addEventListener('click',()=>dialog.close());
      dialog.addEventListener('close',()=>{
        dialog.querySelector('.editor-message').textContent='';
        if(dialog.id==='favorite-editor'){
          editing=null;$('favorite-settings').reset();$('editing-title').textContent='整理收藏';
        }
      });
    }
    $('collection-query').addEventListener('input',e=>{
      if(e.isComposing)return;visibleLimit=40;paintFavorites();
    });
    $('collection-query').addEventListener('compositionend',()=>{visibleLimit=40;paintFavorites();});
    $('collection-folder').addEventListener('change',()=>{visibleLimit=40;paintFavorites();});
    $('reload-private').addEventListener('click',readPrivate);
    $('open-layout').addEventListener('click',()=>{
      if(!workspace)return;
      layoutRevision=workspace.revision;
      order=workspace.layout.order.slice();hidden=new Set(workspace.layout.hidden);
      paintOrder();$('layout-editor').showModal();
    });
    $('layout-reset').addEventListener('click',()=>{order=Object.keys(sections);hidden.clear();paintOrder();});
    $('layout-settings').addEventListener('submit',e=>{
      e.preventDefault();
      save($('layout-editor'),{layout:{order,hidden:[...hidden]},revision:layoutRevision});
    });
    $('favorite-settings').addEventListener('submit',e=>{
      e.preventDefault();
      if(!editing)return;
      const pct=$('alert-threshold').value;
      save($('favorite-editor'),{...editing,folder:$('favorite-folder').value.trim(),note:$('favorite-note').value.trim(),
        pinned:$('favorite-pinned').checked,threshold:pct===''?null:Number(pct)});
    });
    document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')readPrivate();});
    window.addEventListener('pagehide',()=>{discardPrivate();$('favorite-list').replaceChildren();});
    window.addEventListener('pageshow',e=>{if(e.persisted)refresh();});
  }
  function paintFavorites(){
    const wrapper=$('favorites');
    wrapper.hidden=!session?.user || !favorites;
    if (wrapper.hidden || favorites.username()!==session.user.username){
      if(favorites)discardPrivate();
      $('favorite-list').replaceChildren();$('favorite-filters').replaceChildren();
      $('legacy-favorites').hidden=true;return;
    }
    const all=favorites.items(), keys=new Set(all.map(savedKey));
    for(const key of annotations.keys())if(!keys.has(key))annotations.delete(key);
    const selector=$('collection-folder'),before=selector.value;
    const folders=groups();
    selector.replaceChildren(option('全部分组',''),option('未分组','-'),...folders.map(g=>option(g,'f'+g)));
    if(before==='-'||folders.some(g=>'f'+g===before))selector.value=before;
    const folder=selector.value,query=searchText($('collection-query').value);
    $('collection-filters').hidden=!all.length;
    const filtered=all.filter(row=>{
      const data=annotations.get(savedKey(row));
      if(filter&&row.kind!==filter)return false;
      if(folder&&(folder==='-'?data?.folder:folder!=='f'+data?.folder))return false;
      return !query||searchText([row.name,row.code,data?.note,data?.folder].filter(Boolean).join(' ')).includes(query);
    }).sort((a,b)=>Number(Boolean(annotations.get(savedKey(b))?.pinned))-Number(Boolean(annotations.get(savedKey(a))?.pinned)));
    const filters=$('favorite-filters');filters.replaceChildren();
    if(all.length||filter) for(const kind of ['',...Object.keys(labels)]){
      const count=kind?all.filter(row=>row.kind===kind).length:all.length;
      const b=make('button',(labels[kind]||'全部')+' '+count);
      b.type='button';b.setAttribute('aria-pressed',String(kind===filter));
      b.addEventListener('click',()=>{filter=kind;visibleLimit=40;status('');paintFavorites();});filters.append(b);
    }
    const list=$('favorite-list');list.replaceChildren();
    if(!filtered.length)list.append(make('li',all.length?'没有符合筛选条件的收藏。':'还没有收藏。可在标的详情点击 ☆ 收藏。'));
    for(const entry of filtered.slice(0,visibleLimit)){
      const row=document.createElement('li'),link=make('a',entry.name);
      link.href=favorites.destination(entry);
      const detail=annotations.get(savedKey(entry));
      const meta=make('small',[labels[entry.kind],entry.code,detail?.folder,detail?.pinned?'已固定':'',
        detail?.threshold?'提醒 ±'+detail.threshold+'%':''].filter(Boolean).join(' · '));link.append(meta);
      const copy=make('div','');copy.className='favorite-copy';copy.append(link);
      if(detail?.note)copy.append(make('p',detail.note));
      row.append(copy);
      if(workspace){
        const edit=make('button','整理');edit.type='button';edit.className='edit-star';
        edit.setAttribute('aria-label','整理 '+entry.name);
        edit.addEventListener('click',()=>editFavorite(entry));row.append(edit);
      }
      const remove=make('button','移除');remove.className='remove-favorite';remove.type='button';
      remove.setAttribute('aria-label','移除收藏 '+entry.name);
      remove.addEventListener('click',async()=>{
        if((detail?.note||detail?.pinned||detail?.threshold||detail?.folder)&&
          !window.confirm('移除 '+entry.name+' 的收藏与对应设置、备注？'))return;
        remove.disabled=true;status('');
        try{await favorites.set(entry,false);status('已移除 '+entry.name);}
        catch(error){status(error.message);remove.disabled=false;}
      });
      row.append(remove);list.append(row);
    }
    $('more-favorites').hidden=filtered.length<=visibleLimit;
    const old=legacyTargets();$('legacy-favorites').hidden=!old.length;
    $('legacy-note').textContent=old.length?'将 '+old.length+' 个板块导入账户 '+session.user.username+'。旧版记录保留在此浏览器。':'';
    $('import-favorites').disabled=importing;
  }
  async function importLegacy(){
    if(importing||!session?.user)return;
    const owner=session.user.username,codes=legacyTargets();
    importing=true;paintFavorites();status('正在读取板块名称…');
    try{
      const names=new Map();
      await Promise.all(['sector-catalog','ths-sector-catalog'].map(async file=>{
        try{
          const response=await fetch('/data/'+file+'.json',{signal:AbortSignal.timeout(6000)});
          if(response.ok){const d=await response.json();for(const row of [...(d.items||[]),...(d.sw_items||[])])names.set(row.code,row.name);}
        }catch{}
      }));
      // Each batch fits the service's existing 4 KiB request limit.
      for(let n=0;n<codes.length;n+=16){
        if(favorites.username()!==owner)throw Error('账户已切换，请重新选择导入。');
        const pairs=codes.slice(n,n+16).map(code=>[code,String(names.get(code)||code).slice(0,30)]);
        await favorites.importSectors(pairs);
      }
      status('已将 '+codes.length+' 个旧版自选板块导入 '+owner+'。');
    }catch(error){status(error.message);}
    finally{importing=false;paintFavorites();}
  }
  async function completeIntent(){
    if(!intent || !session?.user)return;
    $('finish-favorite').disabled=true;
    try{
      await favorites.set(intent,true);location.replace(favorites.destination(intent));
    }catch(error){failed(error);}
    finally{$('finish-favorite').disabled=false;}
  }
  function message(note='',error=false){$('status').textContent=note;$('status').dataset.error=String(error);}
  function setBusy(value){
    busy=value;
    for(const id of ['submit','logout','login-tab','register-tab','retry'])$(id).disabled=value;
  }
  function changeMode(next){
    mode=next;
    const register=mode==='register';
    $('login-tab').setAttribute('aria-pressed',String(!register));
    $('register-tab').setAttribute('aria-pressed',String(register));
    $('credentials').setAttribute('action','/api/account/'+mode);
    $('password').setAttribute('autocomplete',register?'new-password':'current-password');
    $('password').value='';
    $('submit').textContent=intent?(register?'注册并收藏':'登录并收藏'):(register?'注册账户':'登录');
    $('register-hint').hidden=!register;
    message();
  }
  function paint(next){
    if(!next || typeof next.csrf_token!=='string' || !next.csrf_token)throw Error('账户服务响应异常，请重新连接。');
    if(favorites&&next.user?.username!==session?.user?.username)discardPrivate();
    session=next;
    const user=next.user,admin=user?.role==='admin';
    $('guest').hidden=Boolean(user);$('member').hidden=!user;$('retry').hidden=true;
    $('name').textContent=user?.username||'';
    $('role').textContent=user?(admin?'管理员':'普通账户'):'';
    $('admin-link').hidden=!admin;
    $('intro').textContent=intent?(user?'收藏到 '+user.username+' 并返回 '+intent.name:'登录或注册后，收藏并返回 '+intent.name+'。'):
      user?'已登录观澜。':'登录后，可跨设备查看你的收藏。';
    $('finish-favorite').hidden=!intent||!user;
    paintFavorites();
    if(favorites&&user&&!(admin&&wantsAdmin)&&favorites.username()===user.username)readPrivate();
    if(admin && wantsAdmin)location.replace('/admin/');
  }
  async function call(endpoint,body){
    const options={credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(12000)};
    if(body!==undefined){
      options.method='POST';
      options.headers={'Content-Type':'application/json','X-CSRF-Token':session.csrf_token};
      options.body=JSON.stringify(body);
    }
    const response=await fetch('/api/account/'+endpoint,options);
    let data;
    try{data=await response.json();}catch{throw Error('账户服务暂时无响应，请重试。');}
    if(!response.ok){
      const error=Error(typeof data.message==='string'?data.message:'账户操作未完成，请重试。');
      error.status=response.status;throw error;
    }
    return data;
  }
  function failed(error){
    message(error.name==='TimeoutError'||error instanceof TypeError?'暂时无法连接账户服务，请重试。':error.message,true);
  }
  async function refresh(){
    if(busy)return;
    setBusy(true);
    try{paint(favorites?await favorites.refresh():await call('session'));message();}
    catch(error){session=null;$('guest').hidden=true;$('member').hidden=true;paintFavorites();$('retry').hidden=false;failed(error);}
    finally{setBusy(false);}
  }
  async function submit(endpoint,body){
    if(busy||!session)return;
    setBusy(true);message();
    try{
      const next=await call(endpoint,body);$('password').value='';
      favorites?.sessionChanged(next);paint(next);status('');message(endpoint==='logout'?'已退出登录。':'');
      if(next.user&&intent)await completeIntent();
      else if(next.user&&favorites){paint(await favorites.refresh());}
    }
    catch(error){
      if([401,403].includes(error.status)){
        try{paint(await call('session'));}catch{$('retry').hidden=false;}
      }
      failed(error);
    }finally{setBusy(false);}
  }
  $('login-tab').addEventListener('click',()=>changeMode('login'));
  $('register-tab').addEventListener('click',()=>changeMode('register'));
  $('credentials').addEventListener('submit',e=>{
    e.preventDefault();submit(mode,{username:$('username').value.trim(),password:$('password').value});
  });
  $('logout').addEventListener('click',()=>submit('logout',{}));
  $('retry').addEventListener('click',refresh);
  $('register-hint').textContent='用户名为 3–32 位，可用英文字母、数字、下划线、点和短横线，首位为字母或数字。密码为 12–128 个字符。';
  if(favorites){
    bindSettings();
    $('more-favorites').addEventListener('click',()=>{visibleLimit+=40;paintFavorites();});
    $('import-favorites').addEventListener('click',importLegacy);
    $('finish-favorite').addEventListener('click',completeIntent);
    window.addEventListener('guanlan:favorites',()=>{
      if(session?.user && session.user.username!==favorites.username()){
        discardPrivate();$('favorites').hidden=true;$('favorite-list').replaceChildren();status('');
      }
      if(!busy&&(session?.user?.username||null)!==favorites.username())refresh();
      else paintFavorites();
    });
    if(intent)changeMode('login');
  }
  refresh();
})();
