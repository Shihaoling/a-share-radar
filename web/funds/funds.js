(() => {
  'use strict';
  if (window.GuanlanFunds?.listed) return;
  let board, active = false, presented, snapshotTimer, requestedAt = null, request, routeKey, pendingCode;
  let loadDirectory, historyEntry, localSnapshot = false, partial = false;
  let visibleCodes = [];
  let ticks, pendingTicks, paintQuote, panelQuote, quoteTimer;
  const quoteCells = new Map();
  let checkedSession = '';
  // Use the same holiday calendar as the overview. A failed fetch may not
  // turn yesterday's number into today's price, even after the close.
  function expectedDay() {
    if (window.GuanlanMainlandDay) return window.GuanlanMainlandDay();
    if (!window.GuanlanValuations?.inCnMarketHours && !document.getElementById('fund-opening')) return null;
    const now = new Date(Date.now() + 28800000);
    return now.getUTCDay() % 6 && now.toISOString().slice(11,16) >= '09:30' ? today() : null;
  }
  const eligible = fund => /ETF/i.test(fund.name || '') && !/联接|连接|LOF|FOF|REITS/i.test(fund.name);
  // Confirmed exchange notices, scoped to the original security and its listing.
  // A missing transaction on its own is not evidence of a suspension.
  const exchangeNotices = {
    '159895.SZ':{listed:'2021-10-21',from:'2026-12-15',until:'2026-12-22',
      published:'2026-12-17',url:'https://www.szse.cn/www/fund/dynamic/t20261217_624452.html'}
  };
  function exchangeNotice(fund){
    const n=exchangeNotices[fund.code],date=today();
    return n && fund.list_date===n.listed && date>=n.published && (fund.price_date||'')<n.from ? n : null;
  }
  function awaitingTrade(fund, day = expectedDay()) {
    return !!exchangeNotice(fund) || day && eligible(fund) && (fund.price_date || '') < day;
  }
  function quoteState(fund) {
    const n=exchangeNotice(fund);
    if(n)return today()>=n.until?'已终止上市':'停牌中';
    if (!fund.list_date && !fund.price_date) return '上市日期待披露';
    if (ticks?.trade_date === today() || checkedSession === today()) return '今日暂无报价';
    return '更新中';
  }
  const ticker = (fund, day = expectedDay()) => {
    if (!ticks || day && ticks.trade_date < day) return null;
    return window.GuanlanFundCache?.listedQuote?.(ticks, fund);
  };
  const signClass = value => value > 0 ? 'fund-up' : value < 0 ? 'fund-down' : 'fund-flat';
  const quoteTime = q => q.day === today() ? q.as_of.slice(11,19) : q.day;
  const tradeLabel = q => q.time_basis === 'observation' ?
    (q.as_of.slice(11,16) >= '15:00' ? '腾讯盘后采样' : '腾讯行情采样') : q.day !== today() ? '最近成交' :
    q.as_of.slice(11,16) >= '15:00' ? '收盘时点' :
    Date.now() - Date.parse(q.as_of) > 180000 ? '最近成交' : '盘中';
  function showQuotes(received = true) {
    if (!active) return;
    // Opening a direct link can mount the card before either directory.
    // The quote and chart have no dependency on the table being ready.
    if (state.current && get('fund-detail').open) {
      paintQuote?.(state.current);
      if (received) { fundPlot?.draw(); panelQuote?.(state.current); }
    }
    if (!state.data) return;
    if (['pct','turnover','price'].includes(state.sort) && !get('fund-detail').open) {
      const scroll = get('fund-rows').closest?.('.fund-table-wrap,.scroll,[data-list-scroll]');
      const top = scroll?.scrollTop, left = scroll?.scrollLeft;
      render();
      if (scroll) { scroll.scrollTop = top; scroll.scrollLeft = left; }
    } else {
      for (const draw of quoteCells.values()) draw();
    }
    if (ticks?.generated_at && ticks.trade_date >= (state.data.latest_price_date || '')) {
      get('funds-time').textContent = ticks.trade_date === today() ? stamp(ticks.generated_at) : ticks.trade_date;
    }
  }
  function refreshQuotes() {
    if (active && !document.hidden) void fundPlot?.refresh();
    if (!active || document.hidden || !window.GuanlanValuations?.read) return;
    if (pendingTicks) return pendingTicks;
    const session = today();
    pendingTicks = window.GuanlanValuations.read('/data/etf-liquidity.json').then(next => {
      if (next?.source !== 'rt_etf_k' || !next.items || !next.generated_at ||
          (ticks && next.generated_at < ticks.generated_at)) throw new Error('invalid ETF snapshot');
      const changed = ticks?.generated_at !== next.generated_at || checkedSession !== session;
      checkedSession = session;
      ticks = next;
      if (changed) showQuotes();
      else if (state.current) paintQuote?.(state.current);
    }).catch(() => {
      if (checkedSession !== session) { checkedSession = session; showQuotes(false); }
    }).finally(() => { pendingTicks = null; });
    return pendingTicks;
  }
  const initialized = new WeakSet();
  const get = id => board?.querySelector('#' + id);
  const source = '/data/funds.json';
  const historySource = '/data/fund-history.json';
  const state = { data: null, history: null, current: null, query: '', kind: 'all', group: 'all', sort: 'aum', page: 1, historyRequest: null };
  const pageSize = 30;
  const legacyKinds = { index: '宽基指数', sector: '行业主题' };
  const snapshotInterval = 300000;
  // Older snapshots can lack totals or NAVs. Each share must still have a unique listed code.
  function validPacket(data) {
    const rows = data?.funds;
    if (data?.schema_version !== 1 || !Array.isArray(rows) || !rows.length) return false;
    const codes = new Set();
    for (const row of rows) {
      const code = row?.code;
      if (typeof code !== 'string' || !listed(code) || codes.has(code)) return false;
      codes.add(code);
    }
    return true;
  }
  const validDirectory = data => validPacket(data) && (data.fund_count == null || data.fund_count === data.funds.length);
  const validPreview = data => validPacket(data) && data.funds.length <= pageSize &&
    Number.isInteger(data.fund_count) && data.fund_count >= data.funds.length &&
    Number.isInteger(data.index_count) && Number.isInteger(data.category_count);
  const validHistory = data => data?.schema_version === 1 && Array.isArray(data.days);

  // The directory, detail card and valuation archive are published independently.
  // Keep the newest disclosure for this share without changing the cached packet.
  const units = new Map(), navCells = new Map(), processed = new WeakSet();
  const today = () => new Date(Date.now() + 28800000).toISOString().slice(0, 10);
  const listed = code => /^[0-9]{6}\.(?:SH|SZ)$/.test(code);
  const positive = n => Number.isFinite(n) && n > 0 && n < 1e16;
  const validDay = (d, cap) => typeof d === 'string' && /^\d{4}-\d\d-\d\d$/.test(d) && d <= cap &&
    Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;
  function remember(code, d, nav, cap, filing=false) {
    if (!listed(code) || !positive(nav) || !validDay(d, cap)) return false;
    const last = units.get(code);
    if (last && last.day > d) return false;
    // At the same date only resolve a known provisional source, or mark an
    // identical directory value. A late, conflicting card cannot replace it.
    if (last?.day === d && !(last.filing && !filing) &&
        (last.verified || !filing || last.nav !== nav)) return false;
    units.set(code, {day:d, nav, filing, verified:true});
    return true;
  }
  function aligned(fund, cap) {
    if (!listed(fund.code)) return fund;
    const start = fund.found_date || fund.list_date || '';
    const valid = positive(fund.nav) && validDay(fund.nav_date, cap) && fund.nav_date >= start;
    const last = units.get(fund.code);
    let date = valid ? fund.nav_date : null, nav = valid ? fund.nav : null;
    let filing = valid && fund.nav_source === 'csrc_eid';
    if (last && last.day <= cap && last.day >= start && (last.day > (date || '') ||
        (last.day === date && last.verified && (filing || last.nav === nav)))) {
      date = last.day; nav = last.nav; filing = last.filing;
    } else if (date && (!last || date >= last.day)) units.set(fund.code, {day:date, nav, filing});
    const pct = date && date === fund.price_date && date >= (fund.list_date || '') && fund.price_kind === 'daily_close' && positive(fund.price)
      ? (fund.price / nav - 1) * 100 : null;
    const premium = Number.isFinite(pct) && pct > -90 && pct < 900 ? Number(pct.toFixed(6)) : null;
    if (date === fund.nav_date && nav === fund.nav && premium === fund.premium_pct &&
        Boolean(filing) === (fund.nav_source === 'csrc_eid')) return fund;
    const updated = {...fund, nav, nav_date:date, premium_pct:premium};
    if (filing) updated.nav_source = 'csrc_eid';
    else if (updated.nav_source === 'csrc_eid') delete updated.nav_source;
    return updated;
  }
  let paintNav;
  function updateNav() {
    const cap = today();
    if (state.data) {
      const prior = state.data.funds;
      const next = prior.map(f => aligned(f, cap));
      if (next.some((f, i) => f !== prior[i])) {
        state.data = {...state.data, funds:next};
        if (active) {
          presented = state.data;
          // Only the premium sort can change order. Preserve the active row,
          // focus and scroll offset for every other sort.
          if (state.sort === 'premium') render();
          else next.forEach((f, i) => { if (f !== prior[i]) navCells.get(f.code)?.(f); });
        }
      }
    }
    if (active && state.current && get('fund-detail').open) {
      state.current = aligned(state.current, cap);
      paintNav?.(state.current);
    }
  }
  function acceptCard(item, fund) {
    if (!item || item.kind !== 'fund' || item.code !== fund.code || item.directory?.code !== fund.code ||
        item.directory.name !== fund.name || (item.name && item.name !== fund.name) ||
        (item.directory.list_date && fund.list_date && item.directory.list_date !== fund.list_date) ||
        (item.directory.found_date && fund.found_date && item.directory.found_date !== fund.found_date) ||
        (item.directory.index_code && fund.index_code && item.directory.index_code !== fund.index_code) ||
        !Array.isArray(item.metrics)) return;
    const [nav, duplicate] = item.metrics.filter(m => m?.key === 'unit_nav');
    const cap = today(), point = nav?.points?.at?.(-1);
    if (!nav || duplicate || nav.unit !== '元/份' || (nav.ann_date && !validDay(nav.ann_date, cap)) ||
        (nav.end_date && nav.end_date !== nav.as_of) ||
        (nav.points && (point?.date !== nav.as_of || point?.value !== nav.value))) return;
    if (remember(item.code, nav.as_of, nav.value, cap, nav.nav_source === 'csrc_eid')) updateNav();
  }
  async function readUnits() {
    if (!active || partial || !visibleCodes.length || !window.GuanlanValuations?.read) return;
    // Share the request and TTL used by the existing liquidity cells, even
    // when the larger fund directory itself has returned HTTP 304.
    let packet;
    try { packet = await window.GuanlanValuations.read('/data/fund-valuations/liquidity.json'); }
    catch { return; }
    if (packet?.schema_version !== 1 || !packet.listed_unit_nav || typeof packet.listed_unit_nav !== 'object' ||
        Array.isArray(packet.listed_unit_nav) || processed.has(packet) || !validDay(packet.as_of, today())) return;
    processed.add(packet);
    let changed = false;
    const filings = new Set(Array.isArray(packet.listed_filing_codes) ? packet.listed_filing_codes : []);
    for (const [code, point] of Object.entries(packet.listed_unit_nav)) {
      if (Array.isArray(point) && point.length === 2 && remember(code, point[0], point[1], packet.as_of, filings.has(code))) changed = true;
    }
    if (changed) updateNav();
  }

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const formats = new Map();
  const fmt = (value, digits = 2) => {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
    if (!formats.has(digits)) formats.set(digits, new Intl.NumberFormat('zh-CN', {
      minimumFractionDigits: digits, maximumFractionDigits: digits === 4 ? 6 : digits,
    }));
    return formats.get(digits).format(value);
  };
  const amount = value => {
    if (!Number.isFinite(value)) return '—';
    if (Math.abs(value) >= 1e8) return fmt(value / 1e8, 2) + ' 亿';
    if (Math.abs(value) >= 1e4) return fmt(value / 1e4, 2) + ' 万';
    return fmt(value, value && Math.abs(value) < 1 ? 2 : 0) + ' 元';
  };
  const signed = (value, digits = 2) => typeof value === 'number' && Number.isFinite(value)
    ? (value > 0 ? '+' : '') + fmt(value, value && Math.abs(value)<.005 ? 4 : digits) + '%' : '—';
  const stamp = value => {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value).slice(0, 16);
    return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
  };
  const safeLink = value => {
    try {
      const url = new URL(value, location.href);
      return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
    } catch { return null; }
  };

  function summary() {
    const data = state.data;
    const funds = data.funds || [];
    const priceDates = funds.map(fund => fund.price_date).filter(Boolean).sort();
    const latest = (partial ? data.latest_price_date : priceDates.at(-1)) || '';
    get('funds-time').textContent = ticks?.trade_date >= latest && ticks?.generated_at
      ? (ticks.trade_date === today() ? stamp(ticks.generated_at) : ticks.trade_date) : latest || '—';
    get('funds-count').textContent = partial ? data.fund_count : funds.length;
    get('funds-index-count').textContent = partial ? data.index_count :
      new Set(funds.map(fund => fund.index_code || fund.index_name).filter(Boolean)).size;
    const kinds = new Map(Object.entries(partial ? data.category_counts || {} : {}));
    if (!partial) for (const fund of funds) {
      for (const kind of new Set((fund.tags || []).map(tag => tag.type))) kinds.set(kind, (kinds.get(kind) || 0) + 1);
    }
    get('funds-sector-count').textContent = partial ? data.category_count : kinds.size;
    const select = get('fund-kind');
    const all = el('option', '', '全部类别');
    all.value = 'all';
    select.replaceChildren(all);
    for (const [kind, label] of Object.entries(data.categories || legacyKinds)) {
      if (!kinds.has(kind)) continue;
      const option = el('option', '', `${label} · ${kinds.get(kind)}`);
      option.value = kind;
      select.append(option);
    }
    if (!partial && !kinds.has(state.kind)) state.kind = 'all';
    select.value = state.kind;
  }

  const indexAlias = value => {
    const code = String(value || '').trim().toUpperCase();
    return /^(?:SH|SZ|BJ)?(\d{6})(?:\.[A-Z]+)?$/.exec(code)?.[1] || code;
  };

  function indexMatches(fund, group) {
    const code = indexAlias(group);
    return indexAlias(fund.index_code) === code || (fund.tags || []).some(tag =>
      tag.type === 'index' && indexAlias(tag.code) === code);
  }

  function groupOptions() {
    const select = get('fund-group');
    select.replaceChildren(el('option', '', '全部'));
    select.firstChild.value = 'all';
    if (!state.data) return;
    const seen = new Map();
    for (const fund of state.data.funds || []) {
      for (const tag of fund.tags || []) {
        if (state.kind !== 'all' && tag.type !== state.kind) continue;
        if (!seen.has(tag.code)) seen.set(tag.code, tag.name || tag.code);
      }
    }
    let group = state.group;
    if (state.kind === 'index' && group !== 'all' && !seen.has(group)) {
      const alias = [...seen.keys()].find(code => indexAlias(code) === indexAlias(group));
      if (alias) group = alias;
      else {
        const match = state.data.funds.find(fund => indexMatches(fund, group));
        if (match) seen.set(group, match.index_name || group);
      }
    }
    for (const [code, name] of [...seen].sort((a, b) => a[1].localeCompare(b[1], 'zh-CN'))) {
      const option = el('option', '', /\d/.test(code) ? `${name} · ${code}` : name);
      option.value = code;
      select.append(option);
    }
    select.value = seen.has(group) ? group : 'all';
    state.group = select.value;
  }

  function tagsOf(fund) {
    const wrap = el('span', 'fund-tags');
    for (const tag of fund.tags || []) {
      const label = (state.data.categories || legacyKinds)[tag.type] || tag.type;
      const description = tag.type === 'sector' && String(tag.code).endsWith('.SI') ? `${label} · ${tag.name}` : label;
      wrap.append(el('span', `fund-tag ${tag.type === 'sector' ? 'sector' : ''}`, description));
    }
    if (!(fund.tags || []).length) wrap.append(el('span', 'fund-sub', '未分类'));
    return wrap;
  }

  function filtered() {
    const data = state.data?.funds || [];
    const rows = data.filter(fund => {
      if (state.kind === 'index' && state.group !== 'all') {
        if (!indexMatches(fund, state.group)) return false;
      } else {
        if (state.kind !== 'all' && !(fund.tags || []).some(tag => tag.type === state.kind)) return false;
        if (state.group !== 'all' && !(fund.tags || []).some(tag => tag.code === state.group)) return false;
      }
      return true;
    });
    const tradingDay = expectedDay();
    const metric = row => {
      if (!['price','turnover','pct'].includes(state.sort)) return (state.sort==='premium'?row.premium_pct:row.aum_cny) ?? -Infinity;
      const q = ticker(row, tradingDay);
      if (!q && (awaitingTrade(row,tradingDay) || (ticks?.trade_date === today() && row.price_date !== today()))) return -Infinity;
      return ({
      pct: (q ? q.pct : row.pct_chg) ?? -Infinity,
      turnover: (q ? q.turnover : row.turnover_cny) || 0,
      price: q?.price || row.price || 0,
      }[state.sort] || 0);
    };
    return window.GuanlanFundCache.search(rows, state.query,
      (a, b) => metric(b) - metric(a) || String(a.code).localeCompare(String(b.code)), partial);
  }

  function rowFor(fund) {
    const tr = el('tr');
    tr.tabIndex = 0;
    tr.setAttribute('aria-label', `查看 ${fund.name || fund.code} 详情`);
    const nameCell = el('td');
    nameCell.append(el('div', 'fund-name', fund.name || '—'), el('div', 'fund-code', fund.code || '—'));
    if (!fund.list_date && !fund.price_date) nameCell.append(el('div', 'fund-sub', '上市日期待披露'));
    if (Number.isFinite(fund.aum_cny)) nameCell.append(el('div','fund-sub fund-mobile','规模 '+amount(fund.aum_cny)));
    const tools = () => {
      if (!partial && window.GuanlanValuations) nameCell.append(window.GuanlanValuations.flowLine('fund',fund.code));
      const mark = window.GuanlanFavorites?.button('fund',fund.code,fund.name,{compact:true});
      if (mark) nameCell.prepend(mark);
    };
    if (document.getElementById('fund-opening')) {
      // Reserve the same space before the favorite and volume libraries arrive.
      const star=el('span','guanlan-favorite');
      star.dataset.compact='';
      star.setAttribute('aria-hidden','true');
      star.style.visibility='hidden';
      nameCell.prepend(star);
      const flow=el('small','val-inline-flow','正在读取成交…');
      if (!partial) nameCell.append(flow);
      tr.hydrate=()=>{delete tr.hydrate;star.remove();flow.remove();tools();};
    } else tools();
    tr.append(nameCell);
    tr.append(el('td', '', ''));
    tr.lastChild.append(tagsOf(fund));
    const quoteCell = el('td', 'fund-value');
    const dateCell = el('td', 'fund-value');
    const drawQuote = () => {
      const q = ticker(fund), pct = q ? q.pct : fund.pct_chg;
      if (!q && awaitingTrade(fund)) {
        const pending = quoteState(fund);
        quoteCell.replaceChildren(el('span',pending==='更新中'?'fund-awaiting':'fund-sub',pending));
        quoteCell.title = pending;
        dateCell.replaceChildren(el('span','fund-sub','—'));
        return;
      }
      const day = q?.day || fund.price_date || '—';
      const label = q ? tradeLabel(q) : fund.price ? '收盘' : '待更新';
      quoteCell.replaceChildren(el('div', '', fmt(q?.price ?? fund.price, 3)),
        el('div', signClass(pct), signed(pct)),
        el('div','fund-sub fund-mobile',q ? quoteTime(q) : day));
      dateCell.replaceChildren(el('div', '', q ? quoteTime(q) : day),
        el('div','fund-sub', label));
      quoteCell.title = q ? q.as_of.slice(0,19).replace('T',' ') + ' · ' + label + ' · 成交额 ' + amount(q.turnover) : day;
    };
    quoteCells.set(fund.code, drawQuote);
    drawQuote();
    tr.append(quoteCell);
    const navCell = el('td', 'fund-value'), premiumCell = el('td', 'fund-value');
    const draw = row => {
      const cash=!row.nav_date && !Number.isFinite(row.nav) && window.GuanlanFundCache.moneyValue?.(fund);
      if (cash) {
        navCell.replaceChildren(el('div','',cash.annual || '—'),el('div','fund-sub','七日年化'),
          el('div','fund-sub',cash.day));
        premiumCell.replaceChildren(el('div','',cash.income || '—'),el('div','fund-sub',(cash.basis || '')+'收益'));
        return;
      }
      const cls = row.premium_pct > 0 ? 'fund-up' : row.premium_pct < 0 ? 'fund-down' : 'fund-flat';
      const note = Number.isFinite(row.premium_pct) ? '同日收盘' :
        row.price_date && row.nav_date && row.price_date !== row.nav_date ? '日期不同' : '待披露';
      const spread = Number.isFinite(row.premium_pct)
        ? (row.premium_pct < 0 ? '折价 ' : row.premium_pct > 0 ? '溢价 ' : '平价 ') + fmt(Math.abs(row.premium_pct), 2) + '%' : note;
      navCell.replaceChildren(el('div', '', fmt(row.nav, 4)), el('div', 'fund-sub fund-mobile', spread),
        el('div', 'fund-sub', row.nav_date || '净值日期未披露'));
      premiumCell.replaceChildren(el('div', cls, signed(row.premium_pct)), el('div', 'fund-sub', note));
    };
    navCells.set(fund.code, draw);
    draw(fund);
    tr.append(navCell, el('td', 'fund-value', amount(fund.aum_cny)), premiumCell);
    const indexCell = el('td');
    indexCell.append(el('div', '', fund.index_name || '—'));
    indexCell.append(el('div', 'fund-sub', fund.index_code || ''));
    tr.append(indexCell);
    tr.append(el('td', '', fund.manager || '—'));
    tr.append(dateCell);
    const open = () => {
      if (!active || !tr.isConnected) return;
      if (window.GuanlanFundCache.detailAddress?.(fund.code)) syncAddress(true);
      openDetail(fund);
    };
    tr.addEventListener('click', open);
    tr.addEventListener('keydown', event => {
      if (event.target === tr && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); open(); }
    });
    return tr;
  }

  function render() {
    if (!state.data) return;
    const rows = filtered();
    const body = get('fund-rows');
    const pages = Math.max(1, Math.ceil(rows.length / pageSize));
    state.page = Math.max(1, Math.min(pages, state.page));
    const first = (state.page - 1) * pageSize;
    const visible = rows.slice(first, first + pageSize);
    visibleCodes = visible.slice(0, 10).map(fund => fund.code);
    navCells.clear();
    quoteCells.clear();
    body.replaceChildren(...visible.map(rowFor));
    const cash=visible.filter(f=>!f.nav_date && !Number.isFinite(f.nav) && window.GuanlanFundCache.moneyClass?.(f));
    const unitName=get('listed-unit'), premiumName=get('listed-premium');
    if (unitName) unitName.textContent=cash.length?'净值 / 年化':'单位净值';
    if (premiumName) premiumName.textContent=cash.length?'溢折率 / 收益':'溢折率';
    if (cash.length) void window.GuanlanFundCache.moneyReturns().then(values=>{
      if (active && values && body.isConnected) {
        for (const row of cash) navCells.get(row.code)?.(aligned(row,today()));
      }
    });
    void readUnits();
    get('fund-visible-count').textContent = partial ? (rows.length ? `当前可预览 ${rows.length} 只 · 正在加载完整目录` : '正在匹配全部基金…') :
      rows.length ? `第 ${first + 1}–${Math.min(first + pageSize, rows.length)} 只，共 ${rows.length} 只` : '没有符合条件的基金';
    get('fund-page').textContent = partial ? '—' : `${state.page} / ${pages}`;
    get('fund-previous').disabled = partial || state.page <= 1;
    get('fund-next').disabled = partial || state.page >= pages;
    get('fund-list').hidden = false;
    const notes = get('fund-notes');
    notes.replaceChildren(...(state.data.notes || []).filter(note => !note.includes('不构成投资建议')).map(note => el('li', '', note)));
  }

  let fundPlot;

  function validMinutes(data, code) {
    if (data?.kind!=='etf-intraday' || data.code!==code ||
        !/^\d{4}-\d{2}-\d{2}$/.test(data.date) || data.date>today() ||
        data.date<(expectedDay()||'') || !Array.isArray(data.points) || data.points.length>242) return false;
    return data.points.every((p,i)=>Array.isArray(p) && typeof p[0]==='string' &&
      /^(?:09:[3-5]\d|10:[0-5]\d|11:(?:[0-2]\d|30)|1[34]:[0-5]\d|15:00):[0-5]\d$/.test(p[0]) &&
      Number.isFinite(p[1]) && p[1]>0 && (i===0||p[0].slice(0,5)>data.points[i-1][0].slice(0,5)));
  }

  function makePlot(fund, restored) {
    const root = el('div','fund-chart');
    const head = el('div','fund-chart-head');
    const tabs = el('div','fund-chart-tabs');
    const info = el('span','fund-chart-info');
    const canvas = el('div','fund-chart-canvas');
    tabs.setAttribute('role','group');
    tabs.setAttribute('aria-label','行情周期');
    head.append(tabs,info);
    root.append(head,canvas);
    const buttons = new Map();
    const hasMinutes = typeof AbortController==='function' && !exchangeNotice(fund) && eligible(fund) && /^(5\d{5}\.SH|1\d{5}\.SZ)$/.test(fund.code);
    let mode = hasMinutes?(restored?.mode||'minute'):'day', chosen = !!restored?.chosen, minute=restored?.minute, pending, failed = false, lastCheck = 0;
    let lastDraw;
    function draw() {
      const bound=expectedDay()||'';
      if (minute && minute.date<bound) { minute=null; lastCheck=0; lastDraw=null; }
      const daily=mode==='day';
      const days=state.history?.days||[];
      const rows=daily?window.GuanlanFundCache.listedBars(days,fund,ticker(fund)):minute?.points||[];
      const provisional=daily&&rows.at(-1)?.provisional;
      const stamp=daily?rows.at(-1)?.date:minute?.date;
      const shown=daily?rows.length>=2:rows.length>0;
      const signature=daily?state.history:minute;
      const latest=daily&&rows.at(-1)?.close;
      if(lastDraw && lastDraw.mode===mode && lastDraw.data===signature &&
        lastDraw.latest===latest && lastDraw.provisional===provisional && shown)return;
      if(window.GuanlanGesture?.hold(canvas,draw))return;
      lastDraw=window.GuanlanFundPlot?{mode,data:signature,latest,provisional}:null;
      for(const [key,b] of buttons)b.setAttribute('aria-pressed',String(key===mode));
      info.textContent=provisional?stamp+' · 15:00 报价，待确认':stamp?(daily?'截至 ':'')+stamp:'';
      const resumedAt=!daily && shown && /^(09:[3-5]\d|10:[0-5]\d|11:00)$/.test(minute?.resumed_at) &&
        rows[0][0].slice(0,5)>=minute.resumed_at ? minute.resumed_at : null;
      if(resumedAt){
        const url=safeLink(minute.notice_url);
        const notice=el('a','fund-chart-notice',resumedAt+' 复牌');
        if(url?.startsWith('https://www.gffunds.com.cn/jjgg/')){
          notice.href=url;
          notice.target='_blank';
          notice.rel='noopener noreferrer';
          notice.title='开市起停牌，查看基金公司公告';
          notice.textContent+=' ↗';
        }
        info.append(notice);
      }
      info.title=provisional?'收盘时点的实际报价，等待日线发布':daily?'实际收盘价':rows.some(r=>r[2]==='tencent')?'含腾讯行情采样，时间按观测时刻显示':
        rows.some(r=>r[2]==='etf_mins')?'主源分钟收盘价':'交易时段实际报价采样';
      if (!shown || !window.GuanlanFundPlot) {
        const loading=!window.GuanlanFundPlot || (daily?!state.history:!minute&&!failed);
        const hint=daily?'可用日线不足两个交易日':failed?'分时读取失败':'暂无该交易日分时';
        const box=el('div','fund-chart-empty',loading?'正在读取行情…':hint);
        if(loading)box.setAttribute('aria-busy','true');
        if(!daily&&!loading){
          const retry=el('button','',failed?'重试':'刷新');
          retry.type='button';
          retry.addEventListener('click',()=>refresh(true));
          box.append(retry);
        }
        canvas.replaceChildren(box);
        return;
      }
      const old=canvas.querySelector('svg.chart');
      const focused=!!old&&old===document.activeElement;
      const next=window.GuanlanFundPlot({rows,date:daily?null:stamp,previousClose:minute?.previous_close,
        resumedAt,sessions:daily?days.filter(d=>d.date>=(fund.list_date||'')).map(d=>d.date):[]});
      canvas.replaceChildren(next);
      if(old?.reading)next.querySelector('svg.chart')?.resume?.(old.reading,focused);
    }
    function tab(key,label){
      const btn=el('button','',label);
      btn.type='button';
      btn.addEventListener('click',()=>{
        mode=key;chosen=true;draw();
        if(mode==='minute')void refresh();
      });
      tabs.append(btn);
      buttons.set(key,btn);
    }
    if(hasMinutes)tab('minute','分时');
    tab('day','日线');
    async function refresh(force=false) {
      if (!hasMinutes || pending || !active || !root.isConnected || !window.GuanlanFundPlot || document.hidden) return;
      if (!force && Date.now()-lastCheck<12000 && (!minute||minute.date>=(expectedDay()||''))) return;
      lastCheck=Date.now();
      const controller=new AbortController();
      pending=controller;
      const timer=setTimeout(()=>controller.abort(),7500);
      failed=false;
      if(mode==='minute')draw();
      try{
        const r=await fetch('/data/cycles/fund/'+fund.code+'.json?view=intraday',
          {signal:controller.signal,cache:'no-store',credentials:'omit'});
        if(!r.ok)throw Error('ETF session unavailable');
        const data=await r.json();
        if(!validMinutes(data,fund.code))throw Error('Unexpected session');
        if(!root.isConnected||controller.signal.aborted)return;
        if(!minute || minute.date!==data.date || JSON.stringify(minute)!==JSON.stringify(data)) minute=data;
        // Do not show the previous close in place of a missing trading session.
        if(!chosen)mode=minute.points.length || (expectedDay() && window.GuanlanValuations?.inCnMarketHours?.())
          || awaitingTrade(fund)?'minute':'day';
      }catch{
        failed=true;
      }finally{
        clearTimeout(timer);
        pending=null;
        if(root.isConnected && active)draw();
      }
    }
    draw();
    return {root,tabs,draw,refresh,capture:()=>({mode,chosen,minute}),stop(){pending?.abort();}};
  }

  function kv(label, value, cls) {
    const box = el('div', 'fund-kv');
    box.append(el('span', '', label), el('strong', cls || '', value ?? '—'));
    return box;
  }

  function clearDetail() {
    if (active && board.isConnected && window.GuanlanFundCache.detailAddress?.(state.current?.code, true)) syncAddress(true);
    state.current = null;
    paintNav = null;
    paintQuote = panelQuote = null;
    fundPlot?.stop();fundPlot=null;
  }
  function closeDetail() {
    clearDetail();
    const dialog = get('fund-detail');
    if (dialog?.open) {
      if (typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
    }
  }
  function openDetail(fund, cardReady = false) {
    panelQuote = null;
    pendingCode = '';
    const same=get('fund-detail').open && state.current?.code===fund.code;
    const restored=same?fundPlot?.capture():null;
    fund = aligned(fund, today());
    state.current = fund;
    const dialog = get('fund-detail');
    const body = get('fund-detail-body');
    get('fund-detail-title').textContent = `${fund.name || '基金'} · ${fund.code || ''}`;
    const grid = el('div', 'fund-detail-grid');
    const unit = kv('单位净值'), date = kv('净值日期'), premium = kv('收盘溢折率');
    const price = kv('最新价'), pct = kv('当日涨跌幅'), volume = kv('成交量（份）'), cash = kv('成交额');
    const last = kv('行情时点'), status = kv('行情状态'), opening = kv('今开'), previous = kv('昨收');
    const high = kv('最高'), low = kv('最低');
    paintQuote = row => {
      const q = ticker(row), change = q ? q.pct : row.pct_chg;
      if (!q && awaitingTrade(row)) {
        price.firstChild.textContent = '场内价格';
        for (const n of [price,pct,cash,last]) n.lastChild.textContent = '—';
        for (const n of [volume,previous,opening,high,low]) n.hidden = true;
        pct.lastChild.className = 'fund-flat';
        status.lastChild.textContent = quoteState(row);
        return;
      }
      price.firstChild.textContent = q ? '最新成交价' : '场内收盘价';
      price.lastChild.textContent = fmt(q?.price ?? row.price, 3);
      pct.lastChild.textContent = signed(change);
      pct.lastChild.className = signClass(change);
      cash.lastChild.textContent = amount(q ? q.turnover : row.turnover_cny);
      // The official close owns the price and change. Same-day trade fields
      // remain available if they belong to the independently timed snapshot.
      const intraday=q||(row.price_kind==='daily_close'&&row.price_date===ticks?.trade_date?
        ticker({...row,price_kind:'trade'}):null);
      volume.lastChild.textContent = fmt(intraday?.volume,0);
      previous.lastChild.textContent = fmt(intraday?.pre_close,3);
      opening.lastChild.textContent = fmt(intraday?.open,3);
      high.lastChild.textContent = fmt(intraday?.high,3);
      low.lastChild.textContent = fmt(intraday?.low,3);
      for (const n of [volume,previous,opening,high,low]) n.hidden = !intraday;
      last.lastChild.textContent = q ? q.as_of.slice(0,19).replace('T',' ') : row.price_date || '—';
      status.lastChild.textContent = q ? tradeLabel(q) : !row.price_date ? '暂无收盘价' : row.stale ? '非最新交易日' : '收盘';
    };
    paintQuote(fund);
    paintNav = row => {
      if (row.nav_date && Number.isFinite(row.nav)) unit.hidden = date.hidden = premium.hidden = false;
      unit.lastChild.textContent = fmt(row.nav, 4);
      date.firstChild.textContent = '净值日期';
      if (row.nav_source === 'csrc_eid') {
        const source=el('a','fund-chart-notice',' · 证监会披露 ↗');
        source.href='https://eid.csrc.gov.cn/fund/disclose/index.html';
        source.target='_blank'; source.rel='noopener noreferrer';
        date.firstChild.append(source);
      }
      date.lastChild.textContent = row.nav_date || '—';
      premium.firstChild.textContent = '收盘溢折率' + (row.premium_pct != null && row.price_date ? ' · ' + row.price_date.slice(5) : '');
      premium.lastChild.textContent = signed(row.premium_pct);
      premium.lastChild.className = row.premium_pct > 0 ? 'fund-up' : row.premium_pct < 0 ? 'fund-down' : '';
    };
    paintNav(fund);
    grid.append(
      price, pct, unit, date,
      kv('基金规模', amount(fund.aum_cny)), kv('规模日期', fund.aum_date || '—'),
      kv('基金份额（万份）', fmt(fund.total_share, 0)), cash, premium,
      last, status, volume, previous, opening, high, low,
      ...(fund.fund_type ? [kv('基金类型', fund.fund_type)] : [kv('跟踪指数', fund.index_name || '—'), kv('指数代码', fund.index_code || '—')]),
      kv('基金管理人', fund.manager || '—'), kv('券商关系', fund.broker_relation || '—'),
      ...(fund.found_date ? [kv('成立日期', fund.found_date)] : []),
      kv('上市日期', fund.list_date || '待披露'));
    fundPlot?.stop();
    fundPlot = makePlot(fund,restored);
    body.replaceChildren(fundPlot.root,grid);
    const event=exchangeNotice(fund);
    if(event){
      const message=el('p','fund-notice');
      const link=el('a','fund-chart-notice','深交所公告 ↗');
      link.href=event.url;link.target='_blank';link.rel='noopener noreferrer';
      message.append(document.createTextNode('自 '+event.from+' 起停牌，'+event.until+' 终止上市。'),link);
      body.insertBefore(message,grid);
    }
    body.append(el('h3', '', '关联与口径'));
    body.append(el('p', '', fund.match_basis || '—'));
    const links = el('p');
    links.append(document.createTextNode('数据来源：'));
    const refs = [['上市名录', fund.source_url], ['收盘行情', fund.data_sources?.price],
      ['规模与份额', fund.data_sources?.nav_and_aum]];
    for (const [label, href] of refs) {
      if (!href) continue;
      const safe = safeLink(href);
      if (!safe) continue;
      if (links.querySelector('a')) links.append(document.createTextNode(' · '));
      const link = el('a', '', label);
      link.href = safe; link.target = '_blank'; link.rel = 'noopener noreferrer';
      links.append(link);
    }
    body.append(links);
    if (window.GuanlanFundCache.moneyClass?.(fund) && window.GuanlanFundCache.moneyReturns) {
      void window.GuanlanFundCache.moneyReturns().then(items=>{
        const v=window.GuanlanFundCache.moneyValue(fund,items);
        if (!v || !grid.isConnected || state.current?.code!==fund.code) return;
        const source=el('a','','证监会基金披露 ↗');
        source.href='https://eid.csrc.gov.cn/fund/disclose/index.html';
        source.target='_blank';source.rel='noopener noreferrer';
        links.append(document.createTextNode(links.querySelector('a')?' · ':''),source);
        if (!fund.nav_date && !Number.isFinite(fund.nav)) {
          unit.hidden = date.hidden = premium.hidden = true;
        }
        const marker=grid.children[4];
        const fields=[v.annual&&kv('七日年化收益率',v.annual),
            v.income&&kv(v.basis+'已实现收益',v.income),kv('收益日期',v.day)];
        for (const box of fields) if(box) grid.insertBefore(box,marker);
      });
    }
    const study=el('section');body.append(study);
    const attach = () => {
      // The streamed listing may be usable before the chart bundle has loaded.
      // Hydrate the already open dialog in place, keeping its scroll and focus.
      if (!study.isConnected || state.current?.code!==fund.code) return;
      delete study.hydrate;
      fundPlot.draw();
      if (window.GuanlanCycles) {
        const localCloses = () => [{key:'close',label:'场内收盘价',unit:'元',points:window.GuanlanFundCache.listedBars(state.history?.days,fund)
          .map(row=>({date:row.date,value:row.close,pct:row.change_pct}))}];
        const access = window.GuanlanCycles.button(()=>({
          kind:'fund',code:fund.code,name:fund.name,metric:'close',
          metrics:localCloses(),pendingClose:async()=>{
            if(!state.history)await Promise.race([loadHistory(),new Promise(done=>setTimeout(done,3500))]);
            return localCloses();
          }
        }),'长周期');
        fundPlot.tabs.append(access);
      }
      panelQuote = row => {
        if (study.isConnected && row.code === fund.code)
          window.GuanlanValuations?.mount(study,'fund',row.code,row.name,
            ticks?.trade_date >= (expectedDay() || '') ? ticks?.items?.[row.code] : null);
      };
      panelQuote(fund);
      if (!cardReady && window.GuanlanValuations?.fundCard) {
        window.GuanlanValuations.fundCard(fund.code, false).then(item => acceptCard(item, fund)).catch(() => {});
      }
    };
    if (document.getElementById('fund-opening')) study.hydrate = attach;
    else attach();
    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    }
    void fundPlot.refresh();
    void refreshQuotes();
    if (!state.history) void loadHistory();
  }

  function showHistory(data) {
    state.history = data;
    const dialog = get('fund-detail');
    if (active && state.current && dialog?.open) {
      fundPlot?.draw();
    }
  }

  function loadHistory() {
    if (state.historyRequest) return state.historyRequest;
    const cache = window.GuanlanFundCache;
    state.historyRequest = (async () => {
      try {
        if (!historyEntry) {
          historyEntry = await cache.read('listed-history', validHistory);
          if (historyEntry) showHistory(historyEntry.packet);
        }
        const next = await cache.request('listed-history', historySource, historyEntry, validHistory);
        if (next !== historyEntry) showHistory(next.packet);
        historyEntry = next;
      } catch {
        if (!state.history) showHistory({ days: [] });
      }
    })().finally(() => { state.historyRequest = null; });
    return state.historyRequest;
  }

  function openRequested(complete = false) {
    if (!active || !pendingCode || !state.data) return;
    const target = state.data.funds.find(row => row.code === pendingCode);
    if (target || complete) pendingCode = '';
    if (target && window.GuanlanFundCache.allowAutoDetail?.(target.code) !== false) openDetail(target);
  }

  function showSnapshot() {
    if (!partial && document.getElementById('fund-opening')) window.dispatchEvent(new Event('guanlan:listed-ready'));
    presented = state.data;
    const prefix = localSnapshot ? '本地快照 · ' : '';
    const detail = partial ? '完整目录加载中' : '来源为场内基金名录、交易日行情与净值披露';
    get('fund-status').textContent = `${prefix}目录更新于 ${stamp(state.data.generated_at)} · ${detail}`;
    for (const id of ['fund-kind','fund-group','fund-sort','fund-reset']) get(id).disabled = partial;
    summary();
    if (!partial) groupOptions();
    render();
  }

  async function openCard(code, root) {
    if (!code || !window.GuanlanValuations?.fundCard) return;
    const item = await window.GuanlanValuations.fundCard(code, false);
    if (item?.directory?.code !== code || !active || board !== root || !root.isConnected || pendingCode !== code || get('fund-detail').open) return;
    acceptCard(item, item.directory);
    pendingCode = '';
    if (window.GuanlanFundCache.allowAutoDetail?.(item.directory.code) !== false) openDetail(item.directory, true);
  }

  function adopt(data, preview, cached) {
    const cap = today();
    state.data = {...data, funds:data.funds.map(f => aligned(f, cap))};
    partial = preview;
    localSnapshot = cached;
    if (!active) return;
    showSnapshot();
    const selected = state.current && state.data.funds.find(row => row.code === state.current.code);
    if (selected && get('fund-detail').open) {
      const day = selected.price_date || '', current = state.current.price_date || '';
      if (day < current || (cached && day === current)) {
        // An older detail can win the race against IndexedDB, followed by a
        // directory 304. Only certify an untyped close when both quotes agree.
        if (!state.current.price_kind && selected.price_kind === 'daily_close' &&
            day && day === current && selected.price === state.current.price) {
          state.current = {...state.current, price_kind:'daily_close'};
        }
        state.current = aligned(state.current, cap);
        paintNav?.(state.current);
      } else if (['name','manager','price','price_date','pct_chg','aum_cny','aum_date','total_share',
           'turnover_cny','index_name','index_code','broker_relation','list_date','stale','fund_type','found_date',
           'match_basis','source_url'].some(k => selected[k] !== state.current[k]) ||
           ['price','nav_and_aum'].some(k => selected.data_sources?.[k] !== state.current.data_sources?.[k])) openDetail(selected);
      else { state.current = selected; paintNav?.(selected); }
      // Confirming a daily close may change price_kind with unchanged prices.
      paintQuote?.(state.current);
      if (!cached) void loadHistory();
    }
    openRequested(!partial && !cached);
  }

  function load() {
    if (!active || request) return request;
    requestedAt = Date.now();
    loadDirectory ||= window.GuanlanFundCache.createDirectory({
      key:'listed', url:source, valid:validDirectory, previewUrl:'/data/funds-preview.json',
      validPreview, show:adopt, active:() => active,
    });
    const prior = state.data;
    request = loadDirectory().then(() => {
      if (!partial) {
        openRequested(true);
        if (localSnapshot || prior === state.data) void readUnits();
      }
    }).catch(() => {
      if (!active) return;
      if (partial) {
        get('fund-status').textContent = `预览更新于 ${stamp(state.data.generated_at)} · 完整目录暂时无法读取，可刷新重试`;
        get('fund-visible-count').textContent = '当前仅展示已读取的预览';
      } else if (!state.data) get('fund-status').textContent = '基金快照暂时无法读取，请稍后刷新。';
    }).finally(() => { request = null; });
    return request;
  }

  function bind() {
    const dialog = get('fund-detail');
    dialog.addEventListener('close', () => {
      if (dialog === get('fund-detail') && !dialog.open) clearDetail();
    });
    get('fund-previous').addEventListener('click', () => { state.page--; render(); });
    get('fund-next').addEventListener('click', () => { state.page++; render(); });
    const input = get('fund-search');
    const search = value => {
      if (value === state.query) return;
      state.query = value;
      state.page = 1;
      render();
    };
    if (window.GuanlanFundCache.bindSearch) window.GuanlanFundCache.bindSearch(input, search);
    else input.addEventListener('input', () => search(input.value)); // earlier bundle in an open tab
    get('fund-kind').addEventListener('change', event => { state.kind = event.target.value; state.group = 'all'; state.page = 1; groupOptions(); render(); });
    get('fund-group').addEventListener('change', event => { state.group = event.target.value; state.page = 1; render(); });
    get('fund-sort').addEventListener('change', event => { state.sort = event.target.value; state.page = 1; render(); });
    get('fund-reset').addEventListener('click', () => {
      state.query = ''; state.kind = 'all'; state.group = 'all'; state.sort = 'aum'; state.page = 1; groupOptions();
      get('fund-search').value = ''; get('fund-kind').value = 'all'; get('fund-sort').value = 'aum';
      render();
    });
    get('fund-detail-close').addEventListener('click', closeDetail);
  }

  function syncAddress(local = false) {
    const params = new URLSearchParams(location.search);
    const index = params.get('index'), sector = params.get('sector');
    const code = (params.get('code') || '').trim().toUpperCase();
    const key = JSON.stringify([index, sector, code]);
    if (routeKey === key) return;
    routeKey = key;
    if (local) return;
    pendingCode = code;
    if (state.current && state.current.code !== code) closeDetail();
    if (index || sector) {
      state.kind = index ? 'index' : 'sector';
      state.group = index || sector;
      state.page = 1;
      if (state.data) showSnapshot();
    }
  }

  function mount(root) {
    if (!root?.querySelector('#fund-status')) return;
    const entering = !active || board !== root;
    if (board !== root) {
      deactivate();
      board = root;
      presented = null;
      // An IME candidate may already be active before the fund script arrives.
      const input = get('fund-search');
      if (!input.dataset.ime) {
        if (input.value) state.query = input.value;
        else input.value = state.query;
      }
      get('fund-sort').value = state.sort;
      if (!initialized.has(root)) { bind(); initialized.add(root); }
    }
    active = true;
    syncAddress();
    if (state.data && presented !== state.data) showSnapshot();
    openRequested();
    if (pendingCode) void openCard(pendingCode, root);
    const age = requestedAt === null ? Infinity : Date.now() - requestedAt;
    if (age < 0 || age >= snapshotInterval ||
        (entering && (partial || localSnapshot || !state.data || age >= 30000))) void load();
    if (entering) void refreshQuotes();
    watch();
  }

  function watch() {
    if (!active || document.hidden) {
      clearInterval(quoteTimer);
      clearInterval(snapshotTimer);
      quoteTimer = snapshotTimer = undefined;
      return;
    }
    if (quoteTimer === undefined) quoteTimer = setInterval(() => {
      if (!document.hidden && window.GuanlanValuations?.inCnMarketHours()) void refreshQuotes();
    }, 30000);
    if (snapshotTimer === undefined) snapshotTimer = setInterval(() => { if (!document.hidden) void load(); }, snapshotInterval);
  }

  function deactivate() {
    active = false;
    routeKey = pendingCode = undefined;
    closeDetail();
    watch();
  }

  function getContext() {
    return { page: 'funds', fund_code: get('fund-detail')?.open ? state.current?.code : undefined,
      visible_fund_codes: active ? visibleCodes.slice() : undefined,
      fund_kind: state.kind !== 'all' ? state.kind : undefined,
      fund_group: state.group !== 'all' ? state.group : undefined,
      fund_query: state.query.trim().slice(0, 80) || undefined };
  }

  window.addEventListener?.('popstate', () => {
    if (active && board.isConnected && location.hash === '#funds') mount(board);
  });
  document.addEventListener?.('visibilitychange', () => {
    watch();
    if (!active || document.hidden) return;
    void refreshQuotes();
    if (requestedAt === null || Date.now() - requestedAt >= snapshotInterval) void load();
  });
  function hydrate() {
    void refreshQuotes();
    for (const row of get('fund-rows').children) row.hydrate?.();
    if (get('fund-detail').open) get('fund-detail-body').lastChild?.hydrate?.();
    void readUnits();
  }

  (window.GuanlanFunds ||= {}).listed = { mount, deactivate, getContext, refresh: load, hydrate };
  if (!document.getElementById('app') && document.getElementById('fund-status')) mount(document);
})();
