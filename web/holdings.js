/* Quarterly A-share shareholder disclosures. */
(() => {
  'use strict';
  const groups = [
    ['all', '全部机构', '汇总四类具名股东，同一公司的不同股东分别列示。'],
    ['social', '社保基金', '全国社会保障基金理事会及披露名称中可辨识的社保基金编号组合。'],
    ['pension', '基本养老保险基金', '上市公司具名披露的基本养老保险基金组合。'],
    ['petrochina', '中石油', '中国石油天然气集团及上市股份公司以自身名义持有的股份，含产业控股。'],
    ['huijin', '中央汇金', '中央汇金投资、中央汇金资管及披露中明确具名的汇金资管单一资产管理计划。']
  ];
  const size = 12;
  const integer = new Intl.NumberFormat('zh-CN');
  const percent = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 4});
  const filters = {group:'all', period:'', query:'', page:1, metric:'value', direction:'netUp', sector:'', evidencePage:1};
  let mounted, snapshot, request, validator, checked = 0;
  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }
  function action(label, click) {
    const el = node('button', label);
    el.type = 'button';
    el.addEventListener('click', click);
    return el;
  }
  function link(label, href) {
    const el = node('a', label);
    el.href = href;
    return el;
  }
  function disclosure(row, period) {
    const report = {'03':'第一季度报告','06':'半年度报告','09':'第三季度报告','12':'年度报告'}[period.slice(5, 7)];
    const keywords = row.code.split('.')[0] + ' ' + period.slice(0, 4) + '年' + report;
    let source;
    try { source = new URL(row.report_url); } catch { /* Older snapshots use the disclosure search. */ }
    const direct = source && source.protocol === 'https:' &&
      /^(?:static\.cninfo\.com\.cn|www\.cninfo\.com\.cn|disc\.static\.szse\.cn|www\.szse\.cn|(?:www\.|star\.)?sse\.com\.cn|(?:www\.)?bse\.cn)$/.test(source.host);
    const el = direct ? link('原报告 ↗', source.href) :
      link('查公告 ↗', 'https://www.cninfo.com.cn/new/fulltextSearch?keyWord=' + encodeURIComponent(keywords));
    el.target = '_blank';
    el.rel = 'noopener noreferrer';
    el.setAttribute('aria-label', (direct ? '打开' : '在巨潮资讯查询') + (row.name || row.code) + '的' + report);
    return el;
  }
  const matchLabels = {
    up:'增持', down:'减持', flat:'持平', only_current:'仅本期披露', only_prior:'仅上期披露',
    different_table:'股东表口径改变', unknown_capital:'股本数据缺失', changed_capital:'总股本有变'
  };
  const selected = row => filters.group === 'all' || filters.group === row.group;
  const priced = value => Number.isFinite(value) && value > 0;
  const yuan = value => Math.abs(value) >= 1e8
    ? (value / 1e8).toLocaleString('zh-CN', {maximumFractionDigits:2}) + ' 亿'
    : (value / 1e4).toLocaleString('zh-CN', {maximumFractionDigits:2}) + ' 万';
  function industries(packet, prior) {
    const sectors = new Map(), evidence = [];
    const bucket = name => {
      if (!sectors.has(name)) sectors.set(name, {
        name, companies:new Set(), value:0, coverage:0, count:0,
        up:0, down:0, flat:0, increases:0, decreases:0, comparable:0, evidence:[]
      });
      return sectors.get(name);
    };
    for (const row of packet.rows.filter(selected)) {
      const fact = packet.securities[row.code] || {};
      const item = bucket(fact.sector || '行业待确认');
      item.companies.add(row.code);
      item.count++;
      if (priced(fact.close)) { item.value += row.shares * fact.close; item.coverage++; }
    }
    if (prior) {
      for (const match of packet.comparison.matches) {
        const current = packet.rows[match.current_index], previous = prior.rows[match.prior_index];
        const row = current || previous;
        if (!row || !selected(row)) continue;
        const fact = current ? packet.securities[row.code] || {} : prior.securities?.[row.code] || {};
        const item = bucket(fact.sector || '行业待确认');
        const entry = {row, current, previous, status:match.status, sector:item.name};
        item.evidence.push(entry); evidence.push(entry);
        if (!['up','down','flat'].includes(match.status)) continue;
        item.comparable++;
        if (match.status === 'flat') { item.flat++; continue; }
        if (match.status === 'up') item.increases++;
        else item.decreases++;
        if (priced(fact.close)) item[match.status] += Math.abs(current.shares - previous.shares) * fact.close;
      }
    } else {
      for (const row of packet.rows.filter(selected)) {
        bucket(packet.securities[row.code]?.sector || '行业待确认').evidence.push({row, current:row});
      }
    }
    return {list:[...sectors.values()], evidence};
  }
  function picker(label, options, active, onChange) {
    const el = node('select');
    el.setAttribute('aria-label', label);
    for (const [value, text] of options) { const opt = node('option', text); opt.value = value; el.append(opt); }
    el.value = active;
    el.addEventListener('change', () => onChange(el.value));
    return el;
  }
  function ranking(title, choice, sectors, score, format, context, select, theme) {
    const block = node('section', undefined, 'holdviz-chart');
    const header = node('header'), list = node('div', undefined, 'holdviz-bars');
    header.append(node('h3', title), choice);
    block.append(header);
    const sorted = sectors.filter(item => score(item) > 0).sort((a,b) => score(b)-score(a) || a.name.localeCompare(b.name, 'zh'));
    if (!sorted.length) {
      block.append(node('p', '此口径暂无可列示的行业。', 'holdings-note'));
      return block;
    }
    const maximum = score(sorted[0]);
    const addRow = (host, item) => {
      const btn = action('', () => select(item.name));
      btn.className = 'holdviz-rank';
      btn.dataset.theme = theme;
      btn.setAttribute('aria-pressed', String(item.name === filters.sector));
      const scale = node('span', undefined, 'holdviz-track');
      const bar = node('span'); bar.style.width = (score(item) / maximum * 100) + '%'; scale.append(bar);
      const number = node('strong', format(score(item)));
      btn.append(node('span', item.name), scale, number);
      const text = context(item);
      if (text) btn.title = text;
      host.append(btn);
    };
    sorted.slice(0,6).forEach(item => addRow(list,item));
    block.append(list);
    if (sorted.length > 6) {
      const more = node('details', undefined, 'holdviz-more');
      more.append(node('summary', '其余 ' + (sorted.length-6) + ' 个行业'));
      sorted.slice(6).forEach(item => addRow(more,item));
      block.append(more);
    }
    return block;
  }
  function evidenceView(output, catalog, packet, prior) {
    const item = catalog.find(s => s.name === filters.sector);
    if (!item) { output.replaceChildren(); return; }
    const entries = item.evidence;
    const heading = node('div', undefined, 'holdviz-evidence-head');
    const close = action('收起', () => { filters.sector=''; industryView(output.parentElement, packet); });
    heading.append(node('h4', item.name + ' · 持仓依据'), close);
    const cap = node('p', item.companies.size + ' 家本期披露公司 · ' +
      (prior ? item.comparable + ' 条可比，其中增持 ' + item.increases + ' 条、减持 ' + item.decreases + ' 条、持平 ' + item.flat + ' 条' : '本期具名记录 ' + item.count + ' 条'), 'holdings-caption');
    const wrap = node('div', undefined, 'holdings-overflow');
    wrap.setAttribute('data-list-scroll','holding-evidence-'+item.name);
    const grid = node('table', undefined, 'holdings-table holdviz-evidence-table');
    const head = grid.createTHead().insertRow();
    ['股票 / 股东', ...(prior ? [prior.period + '（股）'] : []), packet.period + '（股）', ...(prior ? ['披露变化（股）'] : [])].forEach(label => {
      const cell = node('th',label); cell.scope='col'; head.append(cell);
    });
    const body = grid.createTBody(), pageSize = 8;
    const pageCount = Math.max(1, Math.ceil(entries.length / pageSize));
    filters.evidencePage = Math.min(filters.evidencePage, pageCount);
    const disclosureCell = (cell, row, end) => {
      if (!row) { cell.textContent = '未见披露'; return; }
      cell.append(node('span', integer.format(row.shares)), disclosure(row, end));
    };
    for (const entry of entries.slice((filters.evidencePage-1)*pageSize,filters.evidencePage*pageSize)) {
      const tr = body.insertRow(), r = entry.row;
      tr.insertCell().append(link(r.name || r.code, '/asset/?type=stock&code=' + encodeURIComponent(r.code)), node('small',r.code + ' · ' + r.holder));
      if (prior) disclosureCell(tr.insertCell(), entry.previous, prior.period);
      disclosureCell(tr.insertCell(), entry.current, packet.period);
      if (prior) {
        const change = tr.insertCell();
        change.append(node('span', matchLabels[entry.status]));
        if (['up','down','flat'].includes(entry.status)) {
          const delta = entry.current.shares - entry.previous.shares;
          change.append(node('small', (delta > 0 ? '+' : '') + integer.format(delta)));
        }
      }
    }
    wrap.append(grid);
    const pages = node('div', undefined, 'holdings-pages');
    const turn = n => { filters.evidencePage+=n; evidenceView(output,catalog,packet,prior); };
    const back = action('上一页', () => turn(-1)), next = action('下一页', () => turn(1));
    back.disabled = filters.evidencePage <= 1; next.disabled = filters.evidencePage >= pageCount;
    pages.append(node('span', entries.length + ' 条披露对照'), back, node('span', filters.evidencePage + ' / ' + pageCount), next);
    output.replaceChildren(heading,cap,wrap,pages);
  }
  function industryView(charts, packet) {
    if (!packet.securities) {
      charts.replaceChildren(node('p','该期行业与收盘价数据待采集。', 'holdings-note')); return;
    }
    const prior = snapshot.periods.find(p => p.period === packet.comparison?.prior_period);
    const {list, evidence} = industries(packet,prior);
    const evidenceOutput = node('div', undefined, 'holdviz-evidence');
    const select = name => {
      filters.sector = name; filters.evidencePage = 1;
      charts.querySelectorAll('.holdviz-rank').forEach(btn => btn.setAttribute('aria-pressed', String(btn.firstChild.textContent === name)));
      evidenceView(evidenceOutput, list, packet, prior);
    };
    const redraw = (key, value) => {
      filters[key] = value; industryView(charts, packet);
      charts.querySelector('[aria-label="' + (key === 'metric' ? '持仓分布排序' : '持仓变化排序') + '"]')?.focus({preventScroll:true});
    };
    const metric = filters.metric;
    const dist = ranking('行业持仓分布',
      picker('持仓分布排序',[['value','期末折算额'], ['companies','公司数']],metric,v => redraw('metric',v)),
      list, item => metric === 'value' ? item.value : item.companies.size, metric === 'value' ? yuan : n => n + ' 家',
      item => item.companies.size + ' 家，' + item.coverage + '/' + item.count + ' 条有期末价格',select,'stock');
    const total = list.reduce((s,r) => s+r.count,0), covered = list.reduce((s,r) => s+r.coverage,0);
    dist.append(node('p', '期末 ' + packet.period + ' · 披露 ' + total + ' 条，' + covered + ' 条可按 A 股收盘价折算。', 'holdviz-foot'));
    const grids = node('div', undefined, 'holdviz-grid'); grids.append(dist);
    if (prior) {
      const dir = filters.direction;
      const net = dir === 'netUp' || dir === 'netDown';
      const score = item => dir === 'netUp' ? item.up-item.down : dir === 'netDown' ? item.down-item.up : item[dir];
      const change = ranking('季度持仓变化',
        picker('持仓变化排序',[['netUp','净增持额'],['netDown','净减持额'],['up','增持合计'],['down','减持合计'],['flat','持平记录']],dir,v => redraw('direction',v)),
        list, score, dir === 'flat' ? n => n + ' 条' : yuan, item =>
          '增持 ' + item.increases + ' 条 · 减持 ' + item.decreases + ' 条 · 持平 ' + item.flat + ' 条',select,dir === 'netUp' ? 'up' : dir === 'netDown' ? 'down' : dir);
      const comparable = list.reduce((s,r) => s+r.comparable,0);
      const pricedChanges = evidence.filter(e => ['up','down'].includes(e.status) && priced(packet.securities[e.row.code]?.close)).length;
      const allChanges = evidence.filter(e => ['up','down'].includes(e.status)).length;
      change.append(node('p', prior.period + ' → ' + packet.period + ' · 可比 ' + comparable + ' / ' + evidence.length +
        ' 条。' + (net ? '行业内的增持额与减持额相抵。' : '') + '增减 ' + allChanges + ' 条，其中 ' + pricedChanges + ' 条可按本期收盘价折算。', 'holdviz-foot'));
      grids.append(change);
    } else {
      const status = node('section', undefined, 'holdviz-chart');
      status.append(node('h3','季度持仓变化'), node('p','当前目录尚无相邻上季的披露记录。', 'holdings-note')); grids.append(status);
    }
    const chooser = picker('查看行业披露对照', [['','选择行业查看披露依据'], ...list.slice().sort((a,b)=>a.name.localeCompare(b.name,'zh')).map(i=>[i.name,i.name])], filters.sector,select);
    charts.replaceChildren(grids, chooser, evidenceOutput);
    charts.querySelectorAll('.holdviz-rank').forEach(btn => btn.addEventListener('click',()=> {chooser.value=filters.sector;}));
    evidenceView(evidenceOutput, list, packet, prior);
  }
  function table(host, packet, output) {
    const query = filters.query.trim().toLowerCase();
    const rows = packet.rows.filter(row => selected(row) &&
      (!query || [row.code, row.name, row.holder].some(value => (value || '').toLowerCase().includes(query))));
    const pages = Math.max(1, Math.ceil(rows.length / size));
    filters.page = Math.min(filters.page, pages);
    const note = node('p', groups.find(([key]) => key === filters.group)[2], 'holdings-note');
    if (!rows.length) {
      output.replaceChildren(note, node('p', query ? '没有匹配的披露记录。' : '这一报告期尚未看到该类股东的具名披露。'));
      return;
    }
    const wrap = node('div', undefined, 'holdings-overflow');
    wrap.setAttribute('data-list-scroll','holding-records');
    const grid = node('table', undefined, 'holdings-table');
    const head = grid.createTHead().insertRow();
    ['被持股公司','披露股东','持有股数','占总股本','披露日期'].forEach(label => {
      const el = node('th', label);
      el.scope = 'col';
      head.append(el);
    });
    const body = grid.createTBody();
    for (const row of rows.slice((filters.page-1)*size, filters.page*size)) {
      const tr = body.insertRow();
      const company = tr.insertCell();
      company.append(link(row.name || row.code, '/asset/?type=stock&code=' + encodeURIComponent(row.code)), node('small', row.code));
      const holder = tr.insertCell();
      holder.append(node('span', row.holder), node('small', row.table === 'tradable' ? '前十大流通股东 · 流通股份' : '前十大股东 · 总持股'));
      tr.insertCell().textContent = integer.format(row.shares);
      tr.insertCell().textContent = row.total_percent == null ? '—' : percent.format(row.total_percent) + '%';
      tr.insertCell().append(node('span', row.disclosed_on), disclosure(row, packet.period));
    }
    wrap.append(grid);
    const nav = node('nav', undefined, 'holdings-pages');
    nav.setAttribute('aria-label', '持仓分页');
    const move = (n) => {
      filters.page += n;
      table(host, packet, output);
      const next = output.querySelector(n > 0 ? '[data-next]' : '[data-prev]');
      if (next && !next.disabled) next.focus({preventScroll:true});
    };
    const prev = action('上一页', () => move(-1)), next = action('下一页', () => move(1));
    prev.dataset.prev = '';
    next.dataset.next = '';
    prev.disabled = filters.page === 1;
    next.disabled = filters.page === pages;
    nav.append(node('span', rows.length.toLocaleString('zh-CN') + ' 条持仓'), prev,
      node('span', filters.page + ' / ' + pages), next);
    output.replaceChildren(note, wrap, nav);
  }
  function render(host) {
    const periods = snapshot.periods;
    const packet = periods.find(p => p.period === filters.period) || periods[0];
    filters.period = packet.period;
    const title = node('h2', '国家队持仓');
    const meta = node('p', '期末 ' + packet.period + ' · 已查 ' + integer.format(packet.companies_scanned) + ' 家 A 股公司的股东披露', 'holdings-caption');
    const period = node('select');
    period.setAttribute('aria-label', '选择持仓报告期');
    for (const p of periods) {
      const op = node('option', p.period);
      op.value = p.period;
      period.append(op);
    }
    period.value = filters.period;
    period.addEventListener('change', () => { filters.period = period.value; filters.page = 1; filters.sector = ''; render(host); });
    const heading = node('div', undefined, 'holdings-heading'), text = node('div');
    text.append(title, meta);
    heading.append(text, period);
    const buttons = node('div', undefined, 'holdings-groups');
    buttons.setAttribute('role', 'group');
    buttons.setAttribute('aria-label', '选择披露股东类型');
    for (const [key, label] of groups) {
      const count = new Set(packet.rows.filter(row => key === 'all' || row.group === key).map(row => row.code)).size;
      const btn = action('', () => {
        filters.group = key; filters.page = 1; filters.sector = ''; render(host);
        host.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
      });
      btn.setAttribute('aria-pressed', String(key === filters.group));
      btn.append(node('strong', label), node('small', count + ' 家公司'));
      buttons.append(btn);
    }
    const input = node('input');
    input.type = 'search';
    input.placeholder = '搜索股票代码、公司或股东';
    input.setAttribute('aria-label', input.placeholder);
    input.value = filters.query;
    const output = node('div');
    const search = () => { filters.query = input.value; filters.page = 1; table(host, packet, output); };
    input.addEventListener('input', event => { if (!event.isComposing) search(); });
    input.addEventListener('compositionend', search);
    const source = node('details', undefined, 'holdings-source');
    source.append(node('summary', '数据口径和来源'), node('p',
      '来自上市公司定期报告中的前十大股东、前十大流通股东表。相同公司和具名股东优先列总持股，仅见于流通表时列流通股份。持股比例以总股本为分母。报告期内未进入这两张表的持仓无法观察。两期具名股东、披露表口径一致，且两期公司总股本相同时，才统计增减和持平。'));
    const sources = node('p');
    for (const [label, id] of [['前十大股东字段说明', 61], ['前十大流通股东字段说明', 62], ['申万行业归属', 335], ['期末价格及股本', 32]]) {
      const el = link(label, 'https://tushare.pro/document/2?doc_id=' + id);
      el.target = '_blank'; el.rel = 'noopener noreferrer'; sources.append(el);
    }
    source.append(node('p', '行业采用报告期末申万一级分类。折算额按披露股数乘期末交易日 A 股收盘价计算。部分股东所持股份可能包含不同类别，折算额仅供同口径比较。仅见于流通股东表的变化也可能来自股份解禁。持股增减反映两期披露数量差，无法直接推算资金流入或流出。'), sources);
    host.classList.add('holdings-panel');
    const charts = node('div', undefined, 'holdviz');
    host.replaceChildren(heading, buttons, charts, node('h3', '具名持仓明细'), input, output, source);
    industryView(charts, packet);
    table(host, packet, output);
  }
  async function load(host, background=false) {
    if (!background) {
      if (snapshot) render(host);
      else host.replaceChildren(node('p', '正在读取股东披露…'));
    }
    const previous = snapshot;
    if (snapshot && Date.now() - checked < 15 * 60000) return;
    try {
      if (!request) {
        request = fetch('/data/institutional-holdings.json', {cache:'no-cache'})
          .then(response => {
            if (!response.ok) throw new Error('holdings unavailable');
            const tag = response.headers?.get?.('ETag');
            if (tag && validator === tag && snapshot) {
              checked = Date.now();
              response.body?.cancel?.().catch(()=>{});
              return null;
            }
            return response.json().then(data=>({tag,data}));
          }).then(packet => {
            if (!packet) return;
            const {tag, data} = packet;
            if (!Array.isArray(data.periods) || !data.periods.length) throw new Error('no periods');
            snapshot = data; validator = tag; checked = Date.now();
          }).finally(() => { request = null; });
      }
      await request;
      if (host === mounted && host.isConnected && snapshot !== previous) render(host);
    } catch {
      if (host !== mounted || !host.isConnected || snapshot) return;
      host.replaceChildren(node('p', '暂时无法读取股东披露。'), action('重新加载', () => load(host)));
    }
  }
  window.GuanlanRefreshHoldings = () => {
    if (mounted?.isConnected && !document.hidden && !mounted.contains(document.activeElement)) load(mounted, true);
  };
  window.GuanlanHoldings = host => {
    if (host.isConnected && host !== mounted) { mounted = host; load(host); }
  };
})();
