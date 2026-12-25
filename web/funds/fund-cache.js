(() => {
  'use strict';

  // WebKit can cancel requests before pagehide, while the old document
  // still appears visible. Listen only for the life of a retriable transfer.
  // Never cancel navigation, prompt, or set a beforeunload return value.
  let leaving=false, transfers=0;
  const leave=()=>{leaving=true;};
  window.addEventListener?.('pagehide',leave);
  window.addEventListener?.('pageshow',()=>{leaving=false;});
  function inFlight(promise) {
    if (++transfers===1) window.addEventListener?.('beforeunload',leave);
    return promise.finally(()=>{
      if (--transfers===0) window.removeEventListener?.('beforeunload',leave);
    });
  }

  const storeName = 'snapshots';
  let database;
  const publishedAt = packet => Date.parse(packet?.generated_at);
  function open() {
    if (!database) database = new Promise(resolve => {
      try {
        const opening = indexedDB.open('guanlan-fund-data', 1);
        opening.onupgradeneeded = () => opening.result.createObjectStore(storeName);
        opening.onsuccess = () => resolve(opening.result);
        opening.onerror = opening.onblocked = () => resolve(null);
      } catch { resolve(null); }
    });
    return database;
  }

  async function read(key, valid) {
    const db = await open();
    if (!db) return null;
    return new Promise(resolve => {
      try {
        const request = db.transaction(storeName).objectStore(storeName).get(key);
        request.onsuccess = () => {
          const entry = request.result;
          resolve(Number.isFinite(publishedAt(entry?.packet)) && valid(entry.packet) ? entry : null);
        };
        request.onerror = () => resolve(null);
      } catch { resolve(null); }
    });
  }

  async function remember(key, entry) {
    const db = await open();
    if (!db) return;
    try {
      const store = db.transaction(storeName, 'readwrite').objectStore(storeName);
      const request = store.get(key);
      request.onsuccess = () => {
        if (publishedAt(request.result?.packet) > publishedAt(entry.packet)) return;
        try { store.put(entry, key); } catch {}
      };
    } catch {}
  }

  // Only the opening exchange catalogue uses columns. Restore the original
  // fields before the usual timestamp, search, detail and cache checks.
  function listedPacket({ count, width, columns, meta }) {
    const fail = () => { throw new Error('invalid listed directory'); };
    if (!Number.isInteger(count) || count < 1 || count > 50000 ||
        width !== Object.keys(columns).length || width > 96 ||
        meta?.schema_version !== 1 || Object.hasOwn(meta, 'funds')) fail();
    const funds = Array.from({length:count}, () => ({}));
    for (const [key, column] of Object.entries(columns)) {
      if (!/^[a-z][a-z0-9_]{0,47}$/.test(key) || key === 'constructor' || key === 'prototype') fail();
      if (Array.isArray(column)) {
        if (column.length !== count) fail();
        for (let i = 0; i < count; i++) funds[i][key] = column[i];
      } else {
        const {ids, values} = column;
        if (!Array.isArray(ids) || ids.length !== count || !Array.isArray(values) ||
            !values.length || values.length > count) fail();
        for (let i = 0; i < count; i++) {
          const id = ids[i];
          if (id === -1) continue;
          if (!Number.isInteger(id) || id < 0 || id >= values.length) fail();
          const value = values[id];
          // Tags and provenance objects must stay independent across funds.
          funds[i][key] = value && typeof value === 'object' ? JSON.parse(JSON.stringify(value)) : value;
        }
      }
    }
    if (funds.some(row => typeof row.name !== 'string' || !row.name.trim() || !row.code)) fail();
    return { ...meta, funds };
  }

  async function request(key, url, previous, valid, { timeout = 60000, priority = 'auto' } = {}) {
    // Reuse each launch transfer once and apply exactly the validators used by refresh.
    const file = key === 'listed' ? 'funds' : key === 'listed-preview' ? 'funds-preview' : '';
    const first = file && window.GuanlanFirstRead?.take(file);
    if (first) {
      try {
        const response = await first;
        if (response) return await receive(key, response, previous, valid);
      }
      catch { /* Retry an invalid or interrupted preload with the usual validators. */ }
    }
    const columns = key === 'listed' && previous?.columns === true;
    async function transfer(path, conditional, limit = timeout) {
      if (leaving) throw Error("leaving page");
      const headers = {};
      if (conditional && previous?.etag) headers['If-None-Match'] = previous.etag;
      else if (conditional && previous?.modified) headers['If-Modified-Since'] = previous.modified;
      const response = await fetch(path, {
        headers, cache: 'no-store', credentials: 'same-origin', priority, signal: AbortSignal.timeout(limit),
      });
      return receive(key, response, previous, valid);
    }
    // The two paths have distinct validators. A failed opening read retries
    // the full file directly, even if the last cached copy used columns.
    if (!first && columns) {
      try { return await transfer('/data/funds-list.json', true, Math.min(timeout, 10000)); } catch {}
    }
    return transfer(url, !columns);
  }

  async function receive(key, response, previous, valid) {
    if (response.status === 304 && previous) return previous;
    if (!response.ok) throw new Error('fund data ' + response.status);
    const data = await response.json();
    const columns = key === 'listed' && data?.kind === 'listed_columns_v1';
    const packet = columns ? listedPacket(data) : data;
    if (!Number.isFinite(publishedAt(packet)) || !valid(packet)) throw new Error('invalid fund data');
    const entry = { packet, etag: response.headers.get('ETag'), modified: response.headers.get('Last-Modified') };
    if (columns) entry.columns = true;
    if (previous) {
      const time = publishedAt(packet), before = publishedAt(previous.packet);
      if (time < before || (time === before && (!entry.etag || entry.etag === previous.etag))) return previous;
    }
    void remember(key, entry);
    return entry;
  }

  function createDirectory({ key, url, valid, previewUrl, validPreview, show, active:visible, compact }) {
    const active=()=>!leaving && visible();
    const previewKey = key + '-preview';
    let full, preview, previewRequest, pending, searchable;

    async function loadPreview() {
      if (!preview) {
        preview = await read(previewKey, validPreview);
        if (preview && !full && !searchable) show(preview.packet, true, true);
      }
      if (!active() || full || searchable) return;
      previewRequest ||= request(previewKey, previewUrl, preview, validPreview, { priority: 'high' }).then(entry => {
        if (entry !== preview && !full && !searchable) show(entry.packet, true, false);
        preview = entry;
      }).catch(() => {}).finally(() => { previewRequest = null; });
      let timer;
      try {
        await Promise.race([previewRequest, new Promise(resolve => { timer = setTimeout(resolve, 1000); })]);
      } finally { clearTimeout(timer); }
    }

    // Literal comma + LF cannot occur in a JSON string. Wait for EOF on part two.
    async function readStream(response, receive) {
      if (!response.body?.getReader) return response.json();
      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8', { fatal:true });
      let buffer = '', first, bytes = 0;
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          bytes += value.byteLength;
          if (bytes > 12 * 1024 * 1024) throw new Error('oversized fund catalogue');
          const start = Math.max(0, buffer.length - 1);
          buffer += decoder.decode(value, { stream:true });
          if (!first && buffer.startsWith('[')) {
            const cut = buffer.indexOf(',\n', start);
            if (cut < 0) continue;
            first = JSON.parse(buffer.slice(1, cut));
            buffer = buffer.slice(cut + 2);
            receive(first);
          }
        }
        buffer += decoder.decode();
        if (!first) return JSON.parse(buffer);
        const end = buffer.trimEnd();
        if (!end.endsWith(']')) throw new Error('incomplete fund catalogue');
        return [first, JSON.parse(end.slice(0, -1))];
      } catch (error) {
        void reader.cancel().catch(() => {});
        throw error;
      } finally {
        reader.releaseLock();
      }
    }

    async function part(path, priority, timeout, refresh=false, receive) {
      // Match the preload credentials and cache mode.
      const response = await fetch(path, { credentials:'same-origin', cache:refresh?'no-cache':'default', priority,
        signal:AbortSignal.timeout(timeout) });
      if (!response.ok) throw new Error('fund data ' + response.status);
      const packet = receive ? await readStream(response, receive) : await response.json();
      const header = receive && Array.isArray(packet) ? packet[0] : packet;
      if (!Number.isFinite(publishedAt(header))) throw new Error('undated fund data');
      return packet;
    }

    function current(data) {
      return [full?.packet, searchable, preview?.packet].every(row => !row || publishedAt(data) >= publishedAt(row));
    }

    async function loadCompact() {
      // Start the index before disk and preview.
      const refresh = !!(full || searchable);
      const streaming = compact.streamUrl && typeof ReadableStream === 'function' && typeof TextDecoder === 'function';
      let seed, disk;
      function receive(index) {
        if (full || searchable || !active() || !current(index)) return;
        seed = searchable = compact.first(index, preview?.packet);
        show(seed, false, false);
      }
      const online = streaming ? part(compact.streamUrl, 'high', 5000, refresh, receive)
        : part(compact.url, 'high', 5000, refresh);
      if (!full && !searchable) {
        disk = read(key, valid);
        void disk.then(entry => {
          if (!entry || !current(entry.packet)) return;
          // Keep focus and paging unless the saved copy is newer.
          if (publishedAt(entry.packet) <= publishedAt(full?.packet || searchable)) return;
          full = entry;
          searchable = null;
          show(entry.packet, false, true);
        });
        void loadPreview();
      }
      function same(saved, index) {
        return saved && index.revision && saved.revision === index.revision &&
          saved.generated_at === index.generated_at && saved.catalog_as_of === index.catalog_as_of &&
          saved.funds.length === (index.total_count ?? index.fund_count);
      }
      function expand(data, initial) {
        const index = compact.header ? compact.header(data) : data;
        if (!current(index)) throw new Error('stale search catalogue');
        if (same(full?.packet, index)) {
          compact.confirm?.(full.packet);
          return null;
        }
        return compact.expand(data, preview?.packet, initial);
      }
      let directory;
      try {
        directory = expand(await online, seed);
      } catch (error) {
        // Retry the single index on truncation or mismatch.
        if (!streaming || !active()) throw error;
        directory = expand(await part(compact.url, 'high', 5000, true));
      }
      if (!directory) return;
      if (!full) {
        searchable = directory;
        show(directory, false, false);
      }
      if (!active()) return;
      const values = await part(compact.valuesUrl, 'low', 15000, refresh);
      if (!current(values)) throw new Error('stale fund values');
      const packet = compact.combine(directory, values);
      if (!valid(packet)) throw new Error('invalid fund directory');
      const next = full = { packet };
      searchable = null;
      show(packet, false, false);
      // Skip repeat disk writes for an unchanged version.
      void Promise.resolve(disk).then(entry => {
        if (next === full && !same(entry?.packet, packet)) return remember(key, next);
      });
    }

    return function load() {
      if (!active() || pending) return pending;
      pending = inFlight((async () => {
        if (compact) {
          try { return await loadCompact(); }
          catch { /* Fall back to the complete directory. */ }
        } else if (!full) {
          full = await read(key, valid);
          if (full) show(full.packet, false, true);
          else await loadPreview();
        }
        if (!active()) return;
        const entry = await request(key, url, full, data => valid(data) && current(data));
        if (entry !== full && current(entry.packet)) {
          full = entry;
          searchable = null;
          show(entry.packet, false, false);
        }
      })()).finally(() => { pending = null; });
      return pending;
    };
  }

  function bindSearch(input, commit) {
    let composing = !!input.dataset?.ime;
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => {
      composing = false;
      commit(input.value);
    });
    input.addEventListener('input', event => {
      if (!composing && !event.isComposing) commit(input.value);
    });
  }

  const searchKeys = new WeakMap();
  const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s+/g, '');

  function searchKey(f) {
    let key = searchKeys.get(f);
    if (key == null) {
      const fields = [f.name, f.code, f.manager, f.index_name, f.index_code, ...(f.tags || []).map(t => t.name)];
      fields.push(...(window.GuanlanFundNames?.(f.name, f.index_name) || []));
      key = normalize(fields.filter(Boolean).join('\0'));
      searchKeys.set(f, key);
    }
    return key;
  }

  // Complete numbers rank before longer numbers.
  function match(text, term) {
    let i = text.indexOf(term);
    if (i < 0) return -1;
    for (; i >= 0; i = text.indexOf(term, i + 1)) {
      if (/^\d/.test(term) && /\d/.test(text[i - 1])) continue;
      if (/\d$/.test(term) && /\d/.test(text[i + term.length])) continue;
      return 0;
    }
    return 2;
  }

  function searchTerms(query) {
    const term = normalize(query);
    // Expand 中证50 only at a numeric boundary.
    const alias = term.replace(/中证50(?!\d)/g, '中证a50')
      .replace(/(?:ftse(?:china)?|富时)(?=a50(?!\d))/g, '富时中国')
      .replace(/msci(?=a50(?!\d))/g, 'msci中国').replace(/沪深三百/g, '沪深300');
    return [term, alias];
  }

  function words(query) {
    const parts = query.trim().split(/\s+/, 5);
    return parts.length < 5 && parts.every(p => p.length > 1) ? parts : [query];
  }

  // A keyword must be covered even if other terms change order.
  function covered(query, terms) {
    const complete = text => searchTerms(text).every(q => terms.some(t => q.includes(t)));
    return complete(query) && words(query).some(complete);
  }

  function search(rows, query, compare, preview = false) {
    const [term, alias] = searchTerms(query);
    if (!term) return rows.sort(compare);
    const code = /^\d{6}(?:\.(?:of|sh|sz))?$/.test(term);
    const groups = [[], [], [], []];
    for (const fund of rows) {
      const text = searchKey(fund);
      const rank = match(text, term);
      if (rank === 0) {
        const exact = code && fund.code?.slice(0,term.length).toLowerCase() === term || text.startsWith(term+'\0');
        groups[exact ? 0 : 1].push(fund);
      } else if (alias !== term && match(text, alias) === 0) groups[2].push(fund);
      else if (!preview && rank > 0) groups[3].push(fund);
    }
    const result = groups.flatMap(group => group.sort(compare));
    if (preview || result.length) return result;
    const keys = words(query);
    if (keys.length < 2) return result;
    const tokens = keys.map(searchTerms);
    return rows.filter(f => tokens.every(pair => pair.some(t => match(searchKey(f), t) === 0))).sort(compare);
  }

  // A delayed deep link should not steal focus from the assistant.
  function allowAutoDetail(code) {
    return !document.documentElement?.classList.contains('has-research-dock') ||
      window.dispatchEvent(new CustomEvent('guanlan:fund-arrived', { detail:{code}, cancelable:true }));
  }

  // A delayed close must not remove a different fund or another page's code.
  function detailAddress(code, close = false) {
    if (!/^\d{6}\.(?:OF|SH|SZ)$/.test(code)) return false;
    const otc = code.endsWith('.OF');
    if (location.hash !== (otc ? '#funds-otc' : '#funds')) return false;
    const url = new URL(location.href), params = url.searchParams;
    if (close) {
      const prior = params.get('code')?.normalize('NFKC').trim().toUpperCase();
      if (prior !== code && !(otc && prior === code.slice(0, 6))) return false;
      params.delete('code');
    } else params.set('code', code);
    try { history.replaceState(history.state, '', url.href); return true; }
    catch { return false; }
  }

  const el = (name, text, className) => {
    const node = document.createElement(name);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };

  // Keep one listing with one set of input listeners until the main shell is ready.
  function earlyMount(kind, api, template) {
    const route = kind === 'otc' ? '#funds-otc' : '#funds';
    if (location.hash !== route || location.search || document.getElementById('fund-opening')) return;
    const app = document.getElementById('app');
    if (!template || !app) return;
    const pane = template.content.firstElementChild.cloneNode(true);
    const shell = el('div', null, 'shell');
    shell.id = 'fund-opening';
    shell.dataset.kind = kind;
    shell.toggleAttribute('data-night', !!app.querySelector('.opening-view[data-night]'));
    const aside = el('aside', null, 'sidebar'), wrap = el('div', null, 'main-wrap');
    const header = el('header', null, 'topbar'), main = el('main', null, 'content');
    const heading = el('div', null, 'page-heading'), workbench = el('div', null, 'fund-workbench');
    const tabs = el('nav', null, 'segmented news-sections');
    const listed = el('button', '场内基金'), otc = el('button', '场外公募');
    const loading = el('p', '正在打开工作台…', 'fund-status');
    const sync = () => {
      pane.hidden = location.hash !== route;
      loading.hidden = !pane.hidden;
      if (pane.hidden) pane.querySelector('dialog[open]')?.close();
      for (const [button, selected] of [[listed, location.hash === '#funds'], [otc, location.hash === '#funds-otc']]) {
        button.classList.toggle('active', selected);
        button.setAttribute('aria-pressed', String(selected));
      }
    };
    tabs.setAttribute('aria-label', '基金类别');
    listed.addEventListener('click', () => { location.hash = 'funds'; });
    otc.addEventListener('click', () => { location.hash = 'funds-otc'; });
    tabs.append(listed, otc);
    heading.append(el('h2', '基金'));
    header.append(el('strong', '观澜 · 基金'));
    const brand = app.querySelector('.opening-brand');
    if (brand) {
      const home = el('a');
      home.href = '#overview';
      home.setAttribute('aria-label', '返回市场总览');
      home.append(brand);
      aside.append(home);
    }
    aside.append(el('div', null, 'opening-track'));
    const ask = pane.querySelector('[data-ask-fund]');
    if (ask && !document.getElementById('assistant-input')) {
      ask.disabled = true;
      window.addEventListener('guanlan:assistant-ready', () => { ask.disabled = false; }, { once:true });
    }
    workbench.append(heading, tabs, loading, pane);
    main.append(workbench);
    wrap.append(header, main);
    shell.append(aside, wrap);
    app.before(shell);
    const input = kind === 'otc' && app.querySelector('#otc-search');
    if (input) {
      const slot = pane.querySelector('#otc-search');
      input.placeholder = slot.placeholder;
      slot.parentElement.moveBefore(input,slot);
      slot.remove();
    }
    app.replaceChildren();
    api.mount(pane);
    window.addEventListener('hashchange', sync);
    shell.finish = () => {
      window.removeEventListener('hashchange', sync);
      pane.hidden = false;
    };
    sync();
  }

  // The stylesheet, cache and one page script load independently.
  function openLanding(page) {
    const kind = page === 'funds' ? 'listed' : 'otc';
    const available = () => {
      if (window.GuanlanAppStarted) return;
      const style = document.querySelector('link[data-fund-start]');
      if (!style) return;
      const api = window.GuanlanFunds?.[kind];
      const pending = !api ? document.querySelector('script[data-fund-pane]')
        : style.dataset.fundReady ? null : style;
      if (pending) pending.addEventListener('load', available, {once:true});
      else if (api) earlyMount(kind, api, document.getElementById('fund-pane-' + kind));
    };
    if (document.readyState === 'loading' && !document.getElementById('fund-pane-' + kind)?.content.querySelector('dialog'))
      document.addEventListener('DOMContentLoaded', available, {once:true});
    else available();
  }

  // The valuation card uses a dated close and NAV. This overlay is only for
  // trading information, never an input to the historical premium calculation.
  function listedQuote(packet, fund, now = Date.now()) {
    if (packet?.source !== 'rt_etf_k' || !fund?.code) return null;
    const item = packet.items?.[fund.code], q = item?.quote;
    const day = packet.trade_date;
    if (!q || !/^\d{4}-\d\d-\d\d$/.test(day) || typeof q.as_of !== 'string' ||
        q.as_of.slice(0,10) !== day || !q.as_of.endsWith('+08:00') ||
        !Number.isFinite(Date.parse(q.as_of)) || Date.parse(q.as_of) > now ||
        !Number.isFinite(q.price) || q.price <= 0 || day < (fund.price_date || '') ||
        day < (fund.list_date || '') || (day === fund.price_date && fund.price_kind === 'daily_close' && fund.price > 0)) return null;
    const pct = Number.isFinite(q.pre_close) && q.pre_close > 0 ? (q.price / q.pre_close - 1) * 100 : null;
    const value = field => field?.as_of === q.as_of && Number.isFinite(field.value) && field.value >= 0 ? field.value : null;
    return {...q, day, pct, volume:value(item.volume), turnover:value(item.amount)};
  }

  // Only a formal daily close enters the long archive. A real 15:00
  // exchange tick can be read (and explicitly labelled) on the short
  // chart while that close is pending. A delayed snapshot has no such role.
  function listedBars(days, fund, quote=null, now=Date.now()) {
    const cn=new Date(now+8*3600000).toISOString();
    const day=cn.slice(0,10),time=cn.slice(11,16);
    const valid=(date,price)=>typeof date==='string' && /^\d{4}-\d\d-\d\d$/.test(date) &&
      date>=(fund.list_date||'') && date<=day && (date<day||time>='15:00') &&
      Number.isFinite(price) && price>0;
    const result=new Map();
    for(const row of days||[]){
      const close=row?.close?.[fund.code];
      if(valid(row?.date,close))result.set(row.date,{date:row.date,close});
    }
    const latest=[...result.keys()].sort().at(-1)||'';
    if(fund.price_kind==='daily_close' && fund.price_date>=latest && valid(fund.price_date,fund.price) &&
       (fund.price_date>latest || result.get(latest)?.close===fund.price)){
      result.set(fund.price_date,{date:fund.price_date,close:fund.price,change_pct:fund.pct_chg});
    }
    if(quote?.day===day && quote.as_of?.startsWith(day+'T15:00:') &&
       Date.parse(quote.as_of)<=now && quote.time_basis!=='observation' && quote.volume>0 &&
       quote.turnover>0 && valid(day,quote.price) && !result.has(day)){
      result.set(day,{date:day,close:quote.price,change_pct:quote.pct,provisional:true});
    }
    return [...result.values()].sort((a,b)=>a.date.localeCompare(b.date));
  }

  // Keep returns outside the large NAV archive. Fetch only for money funds.
  let incomeFeed, incomeRequest, incomeUntil=0;
  function moneyReturns() {
    if (incomeRequest) return incomeRequest;
    if (Date.now() < incomeUntil) return Promise.resolve(incomeFeed);
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 10000);
    incomeRequest = fetch('/data/money-fund-yields.json', {signal:stop.signal, priority:'low'})
      .then(r => { if (!r.ok) throw Error('money disclosure'); return r.json(); })
      .then(data => {
        if (data?.schema !== 1 || data.source !== 'csrc_eid' || !data.items ||
            Array.isArray(data.items) || typeof data.items !== 'object') throw Error('money format');
        incomeFeed=data.items;
        incomeUntil=Date.now()+300000;
        return incomeFeed;
      }).catch(() => { incomeUntil=Date.now()+30000; return incomeFeed; })
      .finally(() => { clearTimeout(timer); incomeRequest=null; });
    return incomeRequest;
  }

  // The lightweight detail card omits category tags. The name can trigger a
  // read, but only a validated full code in the returns file supplies numbers.
  function moneyClass(fund) {
    return fund.category === '货币型' || fund.tags?.some(t => t.type==='cash') ||
      /\.(?:SH|SZ)$/.test(fund.code) && /货币/.test(fund.name);
  }
  function moneyValue(fund, items=incomeFeed) {
    if (!moneyClass(fund)) return;
    const v=items?.[fund.code];
    if (!v || !/^\d{4}-\d{2}-\d{2}$/.test(v.day) || v.day < (fund.found_date || '')) return;
    const stamp=Date.parse(v.day);
    if (!Number.isFinite(stamp) || new Date(stamp).toISOString().slice(0,10)!==v.day ||
        stamp>Date.now()+8*3600000) return;
    const basis=({100:'每百份',10000:'每万份',1000000:'每百万份'})[v.shares];
    const income=basis && Number.isFinite(v.income) ? v.income.toFixed(4)+' 元' : '';
    const annual=Number.isFinite(v.annual_pct) ? v.annual_pct.toFixed(4)+'%' : '';
    if (!income && !annual) return;
    return {day:v.day,basis,income,annual};
  }

  window.GuanlanFundCache = { inFlight, leaving:()=>leaving, moneyClass, moneyReturns, moneyValue, listedBars, listedQuote, read, request, createDirectory, search, covered, bindSearch, allowAutoDetail, detailAddress };
  const entry = window.document?.currentScript?.dataset.fundStart;
  if (entry) openLanding(entry);
})();
