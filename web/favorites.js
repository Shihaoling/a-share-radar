'use strict';
(() => {
  const patterns = {
    sector: /^\d{6}(?:\.(?:SH|SZ|SI)|R?\.TI)$/,
    index: /^(?:\d{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|DJI|SPX|IXIC)$/,
    stock: /^(?:\d{6}\.(?:SH|SZ|BJ|NQ)|\d{5,6}\.HK)$/,
    fund: /^\d{6}\.(?:SH|SZ|OF)$/,
  };
  const titles = {sector:'板块',index:'指数',stock:'股票',fund:'基金'};
  const buttonsBusy = new Set(), errors = new Map();
  let account = null, saved = new Map(), initialized = false, read = null, confirmedAt = -Infinity;
  let version = 0, queue = Promise.resolve();
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('guanlan-account-favorites') : null;
  function item(kind, code, name) {
    code = String(code || '').trim().toUpperCase();
    const legacy = kind === 'index' && /^(SH|SZ)(\d{6})$/.exec(code);
    if (legacy) code = legacy[2]+'.'+legacy[1];
    if (!Object.hasOwn(patterns,kind) || !patterns[kind].test(code)) return null;
    return {kind, code, name:String(name || code).trim().slice(0,200) || code};
  }
  const key = entry => entry.kind + ':' + entry.code;
  function destination(entry) {
    const target = item(entry?.kind,entry?.code,entry?.name);
    if (!target) return '/';
    const code = encodeURIComponent(target.code);
    if (target.kind === 'sector') return '/sector/?code='+code;
    if (target.kind === 'fund') return '/?code='+encodeURIComponent(code)+(code.endsWith('.OF')?'#funds-otc':'#funds');
    if (target.kind === 'index' && !code.includes('.')) return '/?index='+code+'#overview';
    return '/asset/?type='+target.kind+'&code='+code;
  }
  function loginFor(entry) {
    location.assign('/account/?'+new URLSearchParams({favorite:entry.kind,code:entry.code,label:entry.name}));
  }
  function paintButton(node) {
    const id=node.dataset.favoriteKey, on=saved.has(id), busy=buttonsBusy.has(id);
    const text=on?'已收藏':'收藏', label=(on?'取消收藏':'收藏')+node.dataset.favoriteName;
    const error=errors.get(id);
    node.textContent = error ? (node.dataset.compact?'!':'重试') : (on?'★':'☆')+(node.dataset.compact?'':' '+text);
    node.title = error || label;
    node.setAttribute('aria-label',error?error+'，重试'+label:label);
    node.setAttribute('aria-pressed',String(on));
    node.setAttribute('aria-busy',String(busy));
    node.disabled=busy;
  }
  function paintAll() {
    document.querySelectorAll('button[data-favorite-key]').forEach(paintButton);
  }
  function assign(data) {
    const next = data?.user || null;
    const rows = new Map((next && Array.isArray(data.favorites) ? data.favorites : [])
      .map(r=>item(r.kind,r.code,r.name)).filter(Boolean).map(r=>[key(r),r]));
    const changed = next?.username !== account?.user?.username || rows.size !== saved.size ||
      Array.from(rows).some(([id,r])=>saved.get(id)?.name!==r.name);
    const prefsChanged=account?.workspace?.revision!==data?.workspace?.revision||
      account?.workspace?.watch_count!==data?.workspace?.watch_count;
    account = data; saved = rows; initialized = true;
    paintAll();
    if (changed) window.dispatchEvent(new Event('guanlan:favorites'));
    if (changed||prefsChanged) window.dispatchEvent(new Event('guanlan:workspace'));
  }
  async function request(path, body, token) {
    const options={credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(12000)};
    if (body !== undefined) Object.assign(options,{method:'POST',headers:{
      'Content-Type':'application/json','X-CSRF-Token':token},body:JSON.stringify(body)});
    const response=await fetch('/api/account/'+path,options);
    const data=await response.json();
    if (!response.ok) {
      const error=new Error(data.message || '收藏操作未完成，请重试');
      error.status=response.status;throw error;
    }
    if (typeof data.csrf_token !== 'string' || !Array.isArray(data.favorites)) throw Error('收藏服务暂时无响应');
    return data;
  }
  function refresh() {
    if (read) return read;
    const revision=version;
    const endpoint = location.pathname.startsWith('/account/') ? 'session?favorites=1' : 'session?favorites=1&guest_cookie=0';
    const pending=request(endpoint).then(data=>{
      if (revision===version) { assign(data); confirmedAt=performance.now(); }
      return account;
    }).finally(()=>{if (read===pending) read=null;});
    read=pending;return pending;
  }
  function broadcast(type) {
    if (channel) channel.postMessage(type);
    else {
      try {localStorage.setItem('guanlan.account.changed',type+'-'+Date.now());} catch {}
    }
  }
  function sessionChanged(data) {
    ++version;read=null;confirmedAt=-Infinity;errors.clear();
    assign(data ? {...data,favorites:[]} : null);
    initialized=Boolean(data && !data.user);
    broadcast('session');
  }
  function externalChange(type) {
    if (type==='session') {
      ++version;read=null;confirmedAt=-Infinity;errors.clear();
      assign(null);initialized=false;
    }
    if (document.visibilityState!=='hidden') refresh().catch(()=>{});
  }
  if (channel) channel.addEventListener('message',event=>externalChange(event.data));
  else window.addEventListener('storage',event=>{
    if (event.key==='guanlan.account.changed') externalChange((event.newValue||'').split('-')[0]);
  });
  window.addEventListener('pageshow',event=>{if(event.persisted) externalChange('session');});
  document.addEventListener('visibilitychange',()=>{
    if (document.visibilityState==='visible') refresh().catch(()=>{});
  });
  function change(path, body) {
    const token=account?.csrf_token;
    if (!account?.user || !token) return Promise.reject(Error('请先登录账户'));
    const work=queue.then(async()=>{
      if (account?.csrf_token!==token) throw Error('账户已变更，请重新操作');
      const revision=++version;read=null;
      try {
        const data=await request(path,body,token);
        // Free text remains inside the account editor. Other pages get only
        // the ordering and the total number of pinned/observed instruments.
        if (revision===version) {
          ++version;read=null;
          const {annotations,...session}=data;
          assign(session);
        }
        broadcast('favorites');
        return data;
      } catch (error) {
        if ((error.status===401||error.status===403) && revision===version) {
          assign(null);initialized=false;await refresh().catch(()=>{});
        }
        throw error;
      }
    });
    queue=work.catch(()=>{});return work;
  }
  function set(entry, value) {
    const target=item(entry?.kind,entry?.code,entry?.name);
    if (!target) return Promise.reject(Error('标的代码无效'));
    return change('favorites',{...target,saved:value});
  }
  function button(kind, code, name, options={}) {
    const entry=item(kind,code,name);
    if (!entry) return null;
    const node=document.createElement('button'), id=key(entry);
    node.type='button';node.className='guanlan-favorite';
    node.dataset.favoriteKey=id;node.dataset.favoriteName=entry.name;
    if(options.compact) node.dataset.compact='1';
    paintButton(node);
    if (!initialized) refresh().catch(()=>{});
    node.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' ') event.stopPropagation();});
    node.addEventListener('click',async event=>{
      event.preventDefault();event.stopPropagation();
      if (buttonsBusy.has(id)) return;
      buttonsBusy.add(id);errors.delete(id);paintAll();
      try {
        if (!initialized) await refresh();
        if (!account?.user) {loginFor(entry);return;}
        await set(entry,!saved.has(id));
      } catch (error) {
        errors.set(id,error.message || '暂时无法保存收藏');
      } finally {
        buttonsBusy.delete(id);paintAll();
      }
    });
    return node;
  }
  const confirmedGuest=()=>initialized&&account?.authenticated===false&&account.user===null&&performance.now()-confirmedAt<30000;
  window.GuanlanFavorites={button,item,destination,refresh,sessionChanged,set,titles,
    importSectors: entries=>change('favorites/import',{sectors:entries}),
    saveCollection: fields=>change('collection',fields),
    workspace:()=>account?.user&&account.workspace?{
      layout:account.workspace.layout,watch_count:account.workspace.watch_count
    }:null,
    has:(kind,code)=>{const target=item(kind,code);return Boolean(target && saved.has(key(target)));},
    items:()=>Array.from(saved.values(),row=>({...row})),
    username:()=>account?.user?.username||null,
    // A recent anonymous receipt is useful to the assistant. Never share a
    // username, CSRF credential, session identifier or account history here.
    confirmedGuest,
    pendingGuest:()=>{
      const revision=version;
      return read?.then(()=>revision===version&&confirmedGuest(),()=>false);
    },
  };
  if (!location.pathname.startsWith('/account/')) refresh().catch(()=>{});
})();
