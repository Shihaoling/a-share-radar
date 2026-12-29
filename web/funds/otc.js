(() => {
  'use strict';
  if (window.GuanlanFunds?.otc) return;
  let board, active = false, snapshot, presented, loadDirectory, request, requestedAt = null, routeCode, pendingCode, current;
  let partial = false, localSnapshot = false, valuesUnavailable = false;
  const initialized = new WeakSet();
  const get = id => board?.querySelector('#' + id);
  const el = (name, text, className) => {
    const node = document.createElement(name);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const fmt = value => Number.isFinite(value) ? value.toFixed(4) : '—';
  let records = [], filtered = [], page = 1, snapshotDate = 0;
  const oldDisclosure = date => date && snapshotDate - Date.parse(date) > 30 * 86400000;
  const pageSize = 30;
  const validPacket = data => data?.market === 'O' && Array.isArray(data.funds) && data.funds.length > 0 &&
    data.funds.length <= 80000 && typeof data.generated_at === 'string' && typeof data.catalog_as_of === 'string';
  const validDirectory = data => validPacket(data) && !data.searchOnly && !data.indexTerms &&
    (data.fund_count == null || data.fund_count === data.funds.length);
  const validPreview = data => validPacket(data) && data.schema_version === 1 && data.funds.length <= pageSize &&
    Number.isInteger(data.fund_count) && data.fund_count >= data.funds.length &&
    Number.isInteger(data.nav_count) && Number.isInteger(data.manager_count);
  const refreshInterval = 300000;
  const filters = { query: '', category: '', sort: 'nav_date' };
  const pendingSearch = () => !snapshot || partial || Boolean(snapshot.indexTerms &&
    !window.GuanlanFundCache.covered(filters.query, snapshot.indexTerms));

  function check(ok) {
    if (!ok) throw new Error('inconsistent OTC directory');
  }
  const dated = value => value == null || /^\d{4}-\d{2}-\d{2}$/.test(value);
  const nav = value => value === null || Number.isFinite(value) && value > 0;

  // Name and disclosure files order their codes independently.
  function unpack(data, columns) {
    const size = data.fund_count;
    const complete = values => Array.isArray(values) && values.length === size;
    check(data.schema_version === 1 && data.market === 'O' && typeof data.catalog_as_of === 'string' &&
      /^[0-9a-f]{20}$/.test(data.revision) && Number.isInteger(size) && size > 0 && size <= 80000 &&
      complete(data.steps));
    let code = 0;
    const result = data.steps.map(step => {
      check(Number.isInteger(step));
      code += step;
      check(code >= 0 && code <= 999999);
      return { code:String(code).padStart(6, '0') + '.OF' };
    });
    for (const key of columns) {
      const [labels, refs] = data[key];
      check(Array.isArray(labels) && labels.every(v => typeof v === 'string' || v === null) && complete(refs));
      if (key.endsWith('_date')) check(labels.every(dated));
      for (let i = 0; i < size; i++) {
        const ref = refs[i];
        check(Number.isInteger(ref) && ref >= 0 && ref < labels.length);
        result[i][key] = labels[ref];
      }
    }
    return result;
  }

  function checkPart(data, label) {
    check(data?.source_part === label && data.schema_version === 1 && data.market === 'O' &&
      Number.isFinite(Date.parse(data.generated_at)) && Number.isFinite(Date.parse(data.catalog_as_of)) &&
      Number.isInteger(data.fund_count) && data.fund_count > 0 && Number.isInteger(data.total_count) &&
      data.total_count > data.fund_count && data.total_count <= 80000 &&
      data.nav_count <= data.total_count && data.manager_count <= data.total_count &&
      Object.values(data.categories).reduce((sum, n) => sum + n, 0) === data.total_count);
    if (label === 'index-v1') {
      check(data.fund_count >= pageSize && Array.isArray(data.index_terms) && data.index_terms.length > 0 &&
        data.index_terms.length <= 128 && data.index_terms.every(term => typeof term === 'string' && term.length > 0));
    }
  }

  function header(data) {
    if (!Array.isArray(data)) {
      check(data && !data.source_part && data.total_count == null);
      return data;
    }
    const [head, tail] = data;
    check(data.length === 2);
    checkPart(head, 'index-v1');
    checkPart(tail, 'other-v1');
    check(['revision','generated_at','catalog_as_of','total_count','nav_count','manager_count','latest_nav_date']
      .every(key => head[key] === tail[key]) && head.fund_count + tail.fund_count === head.total_count &&
      Object.keys(head.categories).every(key => head.categories[key] === tail.categories[key]));
    return head;
  }

  function decode(data, preview) {
    const funds = unpack(data, ['manager','category','nav_date']);
    const filings = new Set(data.filing_codes || []);
    check(data.filing_codes == null || (Array.isArray(data.filing_codes) && filings.size === data.filing_codes.length));
    const {schema_version, market, generated_at, catalog_as_of, categories, revision, fund_count,
      nav_count, manager_count, latest_nav_date} = data;
    check(Array.isArray(data.prefix) && data.prefix.length === funds.length &&
      Array.isArray(data.names) && data.names.length === funds.length &&
      Number.isInteger(nav_count) && Number.isInteger(manager_count) && dated(latest_nav_date || null));
    const visible = preview?.revision === revision && preview.generated_at === generated_at &&
      preview.catalog_as_of === catalog_as_of
      ? new Map(preview.funds.map(row => [row.code, row])) : null;
    const codes = new Set();
    let name = '';
    for (const [i, fund] of funds.entries()) {
      const length = data.prefix[i], tail = data.names[i];
      check(Number.isInteger(length) && length >= 0 && length <= name.length && typeof tail === 'string');
      name = name.slice(0, length) + tail;
      check(name && name.length <= 360 && Object.hasOwn(categories, fund.category) && !codes.has(fund.code));
      codes.add(fund.code);
      if (filings.delete(fund.code)) {
        check(Boolean(fund.nav_date));
        fund.nav_source='csrc_eid';
      }
      fund.name = name;
      const seen = visible?.get(fund.code);
      if (seen?.name === name && (seen.nav_date ?? null) === fund.nav_date) {
        fund.nav = seen.nav;
        fund.accum_nav = seen.accum_nav;
      }
    }
    check(filings.size === 0);
    return {schema_version, market, generated_at, catalog_as_of, categories, revision, fund_count,
      nav_count, manager_count, latest_nav_date, funds, searchOnly:true};
  }

  function first(data, preview) {
    checkPart(data, 'index-v1');
    return { ...decode(data, preview), indexTerms:data.index_terms, fund_count:data.total_count };
  }

  function expand(data, preview, seed) {
    if (!Array.isArray(data)) return decode(data, preview);
    const [head, tail] = data;
    const front = seed || first(head, preview);
    const rest = decode(tail, preview);
    const funds = front.funds.concat(rest.funds);
    check(front.revision === head.revision && funds.length === head.total_count &&
      new Set(funds.map(fund => fund.code)).size === funds.length);
    // Preserve the verified index range without marking the directory incomplete.
    const { indexTerms: terms, ...directory } = front;
    return { ...directory, funds, terms, indexSize:front.funds.length };
  }

  function combine(directory, data) {
    check(['revision','generated_at','catalog_as_of','fund_count'].every(k => data[k] === directory[k]));
    const values = unpack(data, ['nav_date','ann_date','found_date','fund_type']);
    const byCode = new Map(directory.funds.map(row => [row.code, row]));
    check([data.nav,data.accum_nav].every(v => Array.isArray(v) && v.length === byCode.size));
    let disclosed = 0;
    for (const [i, row] of values.entries()) {
      check((!i || row.code > values[i-1].code) && byCode.get(row.code)?.nav_date === row.nav_date);
      check(nav(data.nav[i]) && nav(data.accum_nav[i]) && Boolean(row.nav_date) === (data.nav[i] !== null));
      row.nav = data.nav[i];
      row.accum_nav = data.accum_nav[i];
      if (row.nav !== null) disclosed++;
    }
    check(disclosed === directory.nav_count);
    // Reuse filtered objects and search keys only after all checks pass.
    for (const row of values) Object.assign(byCode.get(row.code), row);
    return { ...directory, searchOnly:false };
  }

  function clearDetail() {
    if (active && board.isConnected && window.GuanlanFundCache.detailAddress?.(current?.code, true)) routeCode = '';
    current = null;
  }
  function closeDetail() {
    clearDetail();
    const dialog = get('otc-detail');
    if (dialog?.open) {
      if (typeof dialog.close === 'function') dialog.close();
      else dialog.removeAttribute('open');
    }
  }

  const isReturns = f => f.category === '货币型' && !f.nav_date && !Number.isFinite(f.nav);
  const disclosed = f => isReturns(f) ? window.GuanlanFundCache.moneyValue?.(f) : undefined;
  const moneySource = 'https://eid.csrc.gov.cn/fund/disclose/index.html';
  let returnsPending = null, lastReturns;
  function loadReturns() {
    if (returnsPending || !window.GuanlanFundCache.moneyReturns) return;
    returnsPending = window.GuanlanFundCache.moneyReturns().then(items => {
      if (!active || !items || items === lastReturns) return;
      lastReturns = items;
      const rows = get('otc-rows').children;
      const start = (page - 1) * pageSize;
      for (let i=0; i<rows.length; i++) {
        const f=filtered[start+i];
        if (f && isReturns(f)) paintReturns(rows[i],f);
      }
      if (current && isReturns(current) && get('otc-detail').open) openDetail(current);
    }).finally(() => { returnsPending=null; });
  }

  function paintReturns(row, fund) {
    const v=disclosed(fund);
    const [,,rate,gain,date]=row.cells;
    rate.textContent=v?.annual || '—';
    gain.textContent=v?.income || '—';
    if (v?.income) {
      gain.append(el('div',v.basis,'fund-sub'));
      rate.append(el('div',v.basis+' '+v.income,'fund-sub fund-mobile'));
    }
    date.textContent=v?.day || '待披露';
    if (oldDisclosure(v?.day)) date.append(el('div','历史披露','fund-sub'));
  }

  function columnNames(rows) {
    const any=rows.some(isReturns), all=any && rows.every(isReturns);
    const titles=all ? ['七日年化','已实现收益','收益日期'] :
      any ? ['单位净值 / 七日年化','累计净值 / 收益','披露日期'] : ['单位净值','累计净值','净值日期'];
    ['otc-unit','otc-accum','otc-day'].forEach((id,i) => {
      const node=get(id);
      if (node) node.textContent=titles[i];
    });
    if (any) loadReturns();
  }

  function addHistory(host,fund) {
    if (!window.GuanlanCycles || host.hasHistory) return;
    // A fund investing in dollar bonds may still be an RMB share class.
    const unit=window.GuanlanFundNames?.currency?.(fund.name)||'披露币种';
    host.before(window.GuanlanCycles.button({
      kind:'fund',code:fund.code,name:fund.name,metric:isReturns(fund)?'cash_yield_7d':'unit_nav',navUnit:unit+'/份',assetUnit:'披露币种'
    },isReturns(fund)?'收益历史':'净值长周期'));
    host.hasHistory=true;
  }

  function openDetail(fund, waiting = false) {
    pendingCode = '';
    const dialog = get('otc-detail');
    const updating = dialog.open && current?.code === fund.code;
    const anchor = current = { ...fund };
    get('otc-detail-title').textContent = fund.name + ' · ' + fund.code;
    const pending = waiting && !valuesUnavailable && fund.nav_date && !Number.isFinite(fund.nav);
    const cash = isReturns(fund), v = disclosed(fund);
    const fields = [
      ['份额代码', fund.code], ['基金管理人', fund.manager], ['基金类别', fund.category],
      ['投资类型', fund.fund_type], ['成立日期', fund.found_date],
      ...(cash ? [
        ['七日年化收益率', v?.annual], [(v?.basis || '')+'已实现收益', v?.income],
        ['收益日期', oldDisclosure(v?.day) ? v.day+' · 历史披露' : v?.day], ['数据来源','证监会基金披露 ↗'],
      ] : [
        ['单位净值', pending ? '读取中' : fmt(fund.nav)],
        ['累计净值', pending ? '读取中' : fmt(fund.accum_nav)],
        ['净值所属日期', oldDisclosure(fund.nav_date) ? fund.nav_date + ' · 历史披露' : fund.nav_date],
        fund.nav_source==='csrc_eid' ? ['数据来源','证监会基金披露 ↗'] : ['净值公告日期', fund.ann_date],
      ]),
    ];
    const body = get('otc-detail-body');
    if (updating) {
      fields.forEach(([label, value], i) => {
        const cell=body.children[i];
        cell.firstChild.textContent=label;
        cell.lastChild.textContent=value || '—';
      });
    } else {
      const host = el('section');
      body.replaceChildren(...fields.map(([label, value]) => {
        const item = el('div', null, 'fund-kv');
        item.append(el('span', label), el('strong', value || '—'));
        return item;
      }), host);
      addHistory(host,fund);
      window.GuanlanValuations?.mount(host,'fund',fund.code,fund.name);
    }
    if (cash || fund.nav_source==='csrc_eid') {
      const source=el('a','证监会基金披露 ↗');
      source.href=moneySource;source.target='_blank';source.rel='noopener noreferrer';
      body.children[8].lastChild.replaceChildren(source);
      if (cash) loadReturns();
    }
    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    }
    if (waiting && window.GuanlanValuations?.fundCard) {
      void window.GuanlanValuations.fundCard(fund.code, true).then(item => {
        const next = item?.directory;
        if (current !== anchor || !active || !dialog.open || next?.code !== fund.code ||
            next.name !== fund.name || (next.nav_date ?? null) !== fund.nav_date) return;
        openDetail({...next, nav_source:fund.nav_source});
      });
    }
  }

  function fillValues(row, fund) {
    if (!partial && !snapshot.searchOnly && window.GuanlanValuations) {
      row.cells[0].append(window.GuanlanValuations.flowLine('fund',fund.code));
    }
    const pending = snapshot.searchOnly && !valuesUnavailable && fund.nav_date && !Number.isFinite(fund.nav);
    if (isReturns(fund)) return paintReturns(row,fund);
    const unit = fmt(fund.nav);
    row.cells[2].textContent = pending ? '…' : unit;
    row.cells[3].textContent = pending ? '…' : fmt(fund.accum_nav);
  }

  function renderPage(previous) {
    const incomplete = pendingSearch();
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    page = Math.max(1, Math.min(page, pages));
    const first = (page - 1) * pageSize;
    const visible = filtered.slice(first, first + pageSize);
    columnNames(visible);
    const keep = previous?.length === visible.length && visible.every((fund, i) => fund === previous[i]);
    if (!keep) get('otc-rows').replaceChildren(...visible.map(fund => {
      const row = el('tr'), firstCell = el('td');
      firstCell.append(el('div', fund.name, 'fund-name'), el('div', fund.code, 'fund-code'));
      const mark=window.GuanlanFavorites?.button('fund',fund.code,fund.name,{compact:true});if(mark)firstCell.prepend(mark);
      row.append(firstCell, ...[fund.category, '', '', fund.nav_date, fund.manager]
        .map(value => el('td', value || '—')));
      fillValues(row, fund);
      if (oldDisclosure(fund.nav_date)) row.cells[4].append(el('div', '历史披露', 'fund-sub'));
      row.tabIndex = 0;
      const open = () => {
        if (!active || !row.isConnected) return;
        if (window.GuanlanFundCache.detailAddress?.(fund.code)) routeCode = fund.code;
        openDetail(fund, snapshot.searchOnly);
      };
      row.addEventListener('click', open);
      row.addEventListener('keydown', event => {
        if (event.target === row && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); open(); }
      });
      return row;
    }));
    const waiting = valuesUnavailable ? '完整目录暂时无法读取' : '正在匹配全部份额…';
    get('otc-visible').textContent = incomplete ? (filtered.length ? `当前可预览 ${filtered.length} 个份额` : waiting) :
      filtered.length ? `第 ${first + 1}–${Math.min(first + pageSize, filtered.length)} 条，共 ${filtered.length} 个份额` : '没有符合条件的份额';
    get('otc-page').textContent = incomplete ? '—' : `${page} / ${pages}`;
    get('otc-prev').disabled = incomplete || page === 1;
    get('otc-next').disabled = incomplete || page === pages;
  }

  function filter(reset = true, extending = false) {
    const { query, category, sort:key } = filters, cache = window.GuanlanFundCache;
    const previous = extending ? filtered.slice((page - 1) * pageSize, page * pageSize) : null;
    const incomplete = pendingSearch();
    const list = get('otc-list');
    list.dataset.searchReady = String(!incomplete);
    list.setAttribute('aria-busy', String(incomplete && !valuesUnavailable));
    for (const id of ['otc-category','otc-sort']) get(id).disabled = incomplete;
    // A preview guarantees only the default first page.
    const waiting = incomplete && (query.trim() || category || key !== 'nav_date');
    const end = snapshot?.terms && cache.covered(query, snapshot.terms) ? snapshot.indexSize : undefined;
    const rows = waiting ? [] : records.slice(0, end);
    filtered = cache.search(category ? rows.filter(f => f.category === category) : rows, query, (a, b) => {
      const left = a[key] || '', right = b[key] || '';
      return left === right ? (a.code > b.code) - (a.code < b.code)
        : (key === 'code' ? 1 : -1) * (left < right ? -1 : 1);
    }, incomplete);
    if (incomplete) filtered = filtered.slice(0, pageSize);
    if (reset) page = 1;
    renderPage(previous);
  }

  function updateValues() {
    const start = (page - 1) * pageSize;
    const rows = get('otc-rows').children;
    for (let i = 0; i < rows.length; i++) fillValues(rows[i], filtered[start + i]);
  }

  function showStatus() {
    const prefix = localSnapshot ? '本地快照 · ' : '';
    const progress = valuesUnavailable ? (partial || snapshot.indexTerms ? ' · 完整目录暂时无法读取，可刷新重试' : ' · 净值暂时无法读取，可刷新重试')
      : partial ? ' · 完整目录加载中' : snapshot.indexTerms ? ' · 指数相关份额已就绪，其余份额加载中'
      : snapshot.searchOnly ? ' · 正在读取净值' : '';
    get('otc-status').textContent = `${prefix}名录核对日期 ${snapshot.catalog_as_of.slice(0, 10)} · 更新于 ${snapshot.generated_at.slice(0, 16).replace('T', ' ')}${progress}`;
  }

  function confirm(packet) {
    if (snapshot !== packet || !localSnapshot) return;
    localSnapshot = false;
    if (active) showStatus();
    else presented = null;
  }

  function showStage() {
    presented = snapshot;
    const list = get('otc-list');
    list.dataset.source = partial ? 'preview' : snapshot.searchOnly ? 'search' : 'full';
    list.dataset.stage = partial ? 'preview' : snapshot.indexTerms ? 'index' : 'all';
    const at = String(Math.round(globalThis.performance?.now?.() ?? 0));
    if (snapshot.indexTerms) list.dataset.indexReadyAt ??= at;
    else if (!partial) {
      list.dataset.directoryReadyAt ??= at;
      if (!snapshot.searchOnly) list.dataset.valuesReadyAt ??= at;
    }
    showStatus();
    get('otc-sort').querySelector('[value="found_date"]').disabled = Boolean(snapshot.searchOnly);
  }

  function showSnapshot(valuesOnly = false) {
    showStage();
    if (valuesOnly) {
      updateValues();
      return;
    }
    let last = '', count = 0;
    const managers = new Set();
    const counted = Number.isInteger(snapshot.nav_count);
    if (!counted) for (const fund of records) {
      if (fund.manager) managers.add(fund.manager);
      if (Number.isFinite(fund.nav)) { count++; if (fund.nav_date > last) last = fund.nav_date; }
    }
    get('otc-count').textContent = snapshot.fund_count ?? records.length;
    get('otc-nav-count').textContent = counted ? snapshot.nav_count : count;
    get('otc-asof').textContent = (counted ? snapshot.latest_nav_date : last) || '—';
    get('otc-managers').textContent = counted ? snapshot.manager_count : managers.size;
    const options = Object.entries(snapshot.categories || {}).sort((a, b) => b[1] - a[1]).map(([name, total]) => {
      const option = el('option', `${name} · ${total}`); option.value = name;
      return option;
    });
    const all = el('option', '全部类别');
    all.value = '';
    const category = get('otc-category');
    category.replaceChildren(all, ...options);
    category.value = Object.hasOwn(snapshot.categories || {}, filters.category) ? filters.category : '';
    filters.category = category.value;
    get('otc-list').hidden = false;
    filter(false);
  }

  function openRequested(complete = false) {
    if (!active || !snapshot || !pendingCode) return;
    const target = records.find(fund => fund.code === pendingCode);
    if (target || complete) pendingCode = '';
    if (target && window.GuanlanFundCache.allowAutoDetail?.(target.code) !== false) openDetail(target, snapshot.searchOnly);
  }

  async function openCard(code, root) {
    if (!code || !window.GuanlanValuations?.fundCard) return;
    const item = await window.GuanlanValuations.fundCard(code, true);
    if (!item || !active || board !== root || !root.isConnected || pendingCode !== code || get('otc-detail').open) return;
    pendingCode = '';
    if (window.GuanlanFundCache.allowAutoDetail?.(item.directory.code) === false) return;
    if (!snapshot) snapshotDate = Date.parse(item.directory_at?.slice(0, 10)) || Date.now();
    openDetail(item.directory);
  }

  function adopt(data, preview, cached) {
    const extending = presented?.indexTerms && !data.indexTerms && data.searchOnly &&
      data.funds[0] === presented.funds[0];
    const completeMatch = extending && !pendingSearch();
    const valuesOnly = presented?.searchOnly && data.funds === presented.funds &&
      !data.searchOnly && filters.sort !== 'found_date';
    snapshot = data;
    partial = preview;
    valuesUnavailable = false;
    localSnapshot = cached;
    records = data.funds;
    snapshotDate = Date.parse(data.generated_at.slice(0, 10));
    if (!active) return;
    if (extending) {
      showStage();
      if (!completeMatch) filter(false, true);
    } else showSnapshot(valuesOnly);
    const selected = current && records.find(row => row.code === current.code);
    const day = selected?.nav_date || '', prior = current?.nav_date || '';
    if (selected && !data.searchOnly && !preview && get('otc-detail').open &&
        (day > prior || !cached && day === prior) &&
        ['name','manager','category','fund_type','found_date','nav','accum_nav','nav_date','ann_date','nav_source']
          .some(k => selected[k] !== current[k])) openDetail(selected);
    openRequested(!partial && !cached && !snapshot.indexTerms);
  }

  function load() {
    if (!active || request) return request;
    requestedAt = Date.now();
    get('otc-list').dataset.updating = 'true';
    if (valuesUnavailable && snapshot) {
      valuesUnavailable = false;
      showStatus();
      filter(false);
    }
    loadDirectory ||= window.GuanlanFundCache.createDirectory({
      key:'otc', url:'/data/otc-funds.json', valid:validDirectory, previewUrl,
      compact:{ url:'/data/otc-funds-search.json', streamUrl:'/data/otc-funds-search-stream.json',
        valuesUrl:'/data/otc-funds-values.json', header, first, expand, combine, confirm },
      validPreview, show:adopt, active:() => active,
    });
    request = loadDirectory().then(() => {
      if (!partial && !snapshot?.indexTerms) openRequested(true);
    }).catch(() => {
      if (!active) return;
      if (partial || snapshot?.searchOnly) {
        valuesUnavailable = true;
        updateValues();
        showStatus();
        if (pendingSearch() && !filtered.length) get('otc-visible').textContent = '完整目录暂时无法读取';
        if (current && get('otc-detail').open) openDetail(current);
      } else if (!snapshot) get('otc-status').textContent = '暂时无法读取场外基金名录，请稍后刷新。';
    }).finally(() => {
      request = null;
      if (active) {
        get('otc-list').dataset.updating = 'false';
        get('otc-list').setAttribute('aria-busy', 'false');
      }
    });
    return request;
  }

  function paintFilters() {
    if (!get('otc-search').dataset.ime && get('otc-search').value !== filters.query) get('otc-search').value = filters.query;
    get('otc-category').value = filters.category;
    get('otc-sort').value = filters.sort;
  }

  function bind() {
    const dialog = get('otc-detail');
    dialog.addEventListener('close', () => { if (dialog === get('otc-detail') && !dialog.open) clearDetail(); });
    const input = get('otc-search');
    const search = value => {
      if (filters.query === value) return;
      filters.query = value;
      filter();
    };
    if (window.GuanlanFundCache.bindSearch) window.GuanlanFundCache.bindSearch(input, search);
    else input.addEventListener('input', () => search(input.value)); // earlier bundle in an open tab
    get('otc-category').addEventListener('change', event => { filters.category = event.target.value; filter(); });
    get('otc-sort').addEventListener('change', event => { filters.sort = event.target.value; filter(); });
    get('otc-prev').addEventListener('click', () => { page--; renderPage(); });
    get('otc-next').addEventListener('click', () => { page++; renderPage(); });
    get('otc-close').addEventListener('click', closeDetail);
    get('otc-reset').addEventListener('click', () => {
      Object.assign(filters, {query:'',category:'',sort:'nav_date'});
      paintFilters();
      filter();
    });
  }

  // One small first-page receipt is sufficient to check the catalog revision.
  // Keep the current list, filters and dialog in place unless publication changed.
  const previewUrl='/data/otc-funds-preview.json';
  let timer, checking;
  async function reviewLatest() {
    if (!active || document.hidden || !board?.isConnected || checking || request ||
        requestedAt !== null && Date.now() - requestedAt < refreshInterval) return;
    if (current && isReturns(current) ||
        filtered.slice((page-1)*pageSize, page*pageSize).some(isReturns)) loadReturns();
    if (!snapshot?.revision || partial || snapshot.searchOnly || valuesUnavailable) return load();
    requestedAt=Date.now();
    const currentBoard=board;
    const seen=snapshot;
    const stop=checking=new AbortController();
    const timeout=setTimeout(()=>stop.abort(),8000);
    try {
      const response=await fetch(previewUrl, {cache:'no-cache', priority:'low', signal:stop.signal});
      if (!response.ok) return;
      const info=await response.json();
      if (!active || document.hidden || stop.signal.aborted || board!==currentBoard || snapshot!==seen ||
          request || !validPreview(info) || !/^[0-9a-f]{20}$/.test(info.revision)) return;
      if (seen.revision===info.revision && seen.generated_at===info.generated_at) confirm(seen);
      else if (Date.parse(info.generated_at)>=Date.parse(seen.generated_at)) return load();
    } catch { /* Keep the dated disclosure until the next foreground check. */ }
    finally {
      clearTimeout(timeout);
      if (checking===stop) checking=null;
    }
  }
  function watch() {
    if (!active || document.hidden) {
      clearInterval(timer);
      timer=undefined;
    } else if (timer === undefined) timer=setInterval(reviewLatest,60000);
  }
  document.addEventListener?.('visibilitychange',()=>{
    watch();
    if(active && !document.hidden)void reviewLatest();
  });

  function mount(root) {
    if (!root?.querySelector('#otc-status')) return;
    const entering = !active || board !== root;
    if (board !== root) {
      deactivate();
      board = root;
      presented = null;
      if (get('otc-search').value && !get('otc-search').dataset.ime) filters.query = get('otc-search').value;
      if (!snapshot) get('otc-sort').disabled = true;
      paintFilters();
      if (!initialized.has(root)) { bind(); initialized.add(root); }
    }
    active = true;
    const raw = (new URLSearchParams(location.search).get('code') || '').normalize('NFKC').trim().toUpperCase();
    const code = /^[0-9]{6}$/.test(raw) ? raw + '.OF' : raw;
    if (code !== routeCode) {
      routeCode = pendingCode = code;
      if (current && current.code !== code) closeDetail();
    }
    if (snapshot && presented !== snapshot) showSnapshot();
    openRequested();
    if (pendingCode) void openCard(pendingCode, root);
    watch();
    if (entering || requestedAt === null) void load();
    else void reviewLatest();
  }

  function deactivate() {
    active = false;
    watch();
    checking?.abort();
    checking=null;
    routeCode = pendingCode = undefined;
    closeDetail();
  }

  function getContext() {
    const first = (page - 1) * pageSize;
    return { page: 'otc-funds', fund_code: get('otc-detail')?.open ? current?.code : undefined,
      visible_fund_codes: active ? filtered.slice(first, first + 10).map(fund => fund.code) : undefined,
      fund_category: filters.category || undefined, fund_query: filters.query.trim().slice(0,80) || undefined };
  }

  function hydrate() {
    const start = (page - 1) * pageSize;
    const rows = get('otc-rows').children;
    for (let i=0; i<rows.length; i++) {
      const fund = filtered[start + i], row = rows[i];
      if (!row.querySelector('[data-favorite-key]')) {
        const mark = window.GuanlanFavorites?.button('fund',fund.code,fund.name,{compact:true});
        if (mark) row.cells[0].prepend(mark);
      }
      if (!partial && !snapshot.searchOnly && !row.querySelector('.val-inline-flow')) fillValues(row, fund);
    }
    if (current && get('otc-detail').open) {
      const host=get('otc-detail-body').lastChild;
      addHistory(host,current);
      window.GuanlanValuations?.mount(host, 'fund', current.code, current.name);
    }
  }

  window.addEventListener?.('popstate', () => {
    if (active && board.isConnected && location.hash === '#funds-otc') mount(board);
  });
  (window.GuanlanFunds ||= {}).otc = { mount, deactivate, getContext, refresh: load, hydrate };
  if (!document.getElementById('app') && document.getElementById('otc-status')) mount(document);
})();
