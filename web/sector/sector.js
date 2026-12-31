'use strict';

const sectorPattern = /^\d{6}(?:\.(?:SH|SZ|SI)|R?\.TI)$/;
const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const sectorKinds = {industry:'行业指数', theme:'主题指数', I:'同花顺行业', N:'同花顺概念', TH:'同花顺主题', L1:'申万一级行业'};
const memberMethods = {ths_member:'同花顺板块成分', index_weight:'指数成分及权重', index_member_all:'申万一级成分'};
const pageSize = 30;
const cnTime = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit',
  day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'});
const hkPrice = new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:3});
const displayNumber = new Intl.NumberFormat('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});

function observationTime(stamp) {
  if (typeof stamp !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d\d:\d\d)$/.test(stamp)) return '';
  const moment = new Date(stamp);
  return Number.isFinite(moment.getTime()) ? cnTime.format(moment).replaceAll('/', '-') : '';
}

function findEntry(catalog, code) {
  if (catalog?.schema_version !== 1 || !sectorPattern.test(code)) return null;
  const rows = code.endsWith('.SI') ? catalog.sw_items : catalog.items;
  return Array.isArray(rows) ? rows.find(item => item?.code === code && typeof item.name === 'string' && Object.hasOwn(sectorKinds, item.kind)) : null;
}

function quoteOrder(a,b,preferClose) {
  return (preferClose ? b.day.localeCompare(a.day) || Number(b.close)-Number(a.close) : 0)
    || b.order-a.order || Number(b.close)-Number(a.close);
}
function sourceRows(code, feeds) {
  // A price and a percentage may have different source times (e.g. a hot-list row with no index level).
  const quotes = [];
  const add = (row, day, stamp, label, close = false) => {
    if (!row || !datePattern.test(day)) return;
    const time = close ? day + ' 收盘' : observationTime(stamp);
    if (!close && (!time || time.slice(0, 10) !== day)) return;
    const order = Date.parse(close ? day + 'T15:00:00+08:00' : stamp);
    quotes.push({price:row.price, change:row.change_pct, day, order, caption:label + ' ' + time, close});
  };
  if (code.endsWith('.TI')) {
    const ref = feeds.reference?.quotes?.[code];
    add(ref, ref?.quote_date, null, '同花顺', true);
    const hot = Array.isArray(feeds.hot?.items) && feeds.hot.items.find(row => row?.code === code);
    add(hot, feeds.hot?.trade_date, feeds.hot?.rank_time, '概念热榜');
  } else if (code.endsWith('.SI')) {
    const history = feeds.daily?.bars?.[code];
    const last = history && Object.keys(history).filter(day => datePattern.test(day)).sort().at(-1);
    const closing = history?.[last];
    if (closing) add({price:closing.close, change_pct:closing.change_pct}, last, null, '申万一级', true);
    const estimates = feeds.stocks?.board_estimates;
    const estimate = Array.isArray(estimates) && estimates.find(row => row?.id === code);
    add(estimate, estimate?.quote_date, estimate?.quote_timestamp, estimate?.estimate_phase==='close'?'盘后权重股估算':'盘中权重股估算');
  } else {
    const sectors = feeds.exchange?.sectors;
    const quote = Array.isArray(sectors) && sectors.find(row => row?.id === code);
    add(quote, quote?.quote_date, quote?.quote_timestamp, '交易所指数');
    const daily=quote?.daily_quote;
    if (daily?.timestamp_quality==='daily_close' && daily.quote_date===quote.quote_date)
      add(daily, daily.quote_date, null, '交易所指数', true);
  }
  return quotes.sort((a,b) => quoteOrder(a,b,true));
}

function rankMembers(rows, mode, moves) {
  const metric = row => mode==='weight'?row.weight_pct:moves.get(row.code);
  return [...rows].sort((a,b)=>{
    const x=metric(a),y=metric(b);
    if(!Number.isFinite(x)||!Number.isFinite(y))return Number.isFinite(y)-Number.isFinite(x);
    return mode==='fall'?x-y:y-x;
  });
}

function memberPage(rows, search, number) {
  const query = search.trim().toUpperCase();
  const filtered = rows.filter(row => !query || row.code.toUpperCase().includes(query) || String(row.name || '').toUpperCase().includes(query));
  const count = filtered.length, pages = Math.max(1, Math.ceil(count / pageSize));
  const current = Math.min(Math.max(1, number), pages);
  return {count, pages, current, rows:filtered.slice((current - 1) * pageSize, current * pageSize)};
}

function memberDates(data) {
  const parts = [memberMethods[data.method]].filter(Boolean);
  if (datePattern.test(data.as_of)) parts.push('名单日期 ' + data.as_of);
  else if (data.method === 'ths_member' && data.status !== 'pending') parts.push('来源未提供成分生效日');
  const checked = observationTime(data.checked_at);
  if (checked) parts.push('核验时间 ' + checked);
  if (data.method==='ths_member'&&data.status==='ready'&&!datePattern.test(data.as_of))
    parts.push('沿用上次完整名单');
  return parts.join(' ');
}

async function readFile(name) {
  const abort = new AbortController();
  const timeout = setTimeout(() => abort.abort(), 10000);
  try {
    const first=typeof window!=='undefined'&&window.GuanlanSectorRead;
    const early=first?.name===name&&first.promise;
    if(early)delete window.GuanlanSectorRead;
    const response = (early&&await early)||await fetch('../data/' + name + '.json', {cache:'no-cache', signal:abort.signal});
    if (!response.ok) throw new Error(String(response.status));
    return await response.json();
  } finally { clearTimeout(timeout); }
}

function renderConstituentLive(live, failed, expected) {
  const id = key => document.getElementById('constituent-' + key);
  const count = live?.quoted_count;
  const incomplete = live?.roster_complete === false && live.status !== 'stale';
  const total = incomplete && live.total_count > expected ? null :
    incomplete ? expected : (live?.total_count || expected);
  const knownTotal = Number.isInteger(total) && total > 0;
  const validCount = Number.isInteger(count) && count >= 0 && (!knownTotal || count <= total);
  const last = observationTime(live?.quote_at), first = observationTime(live?.oldest_at);
  const value = live?.change_pct;
  const hasValue = validCount && count > 0 && Number.isFinite(value) && Boolean(last) &&
    ['ready','stale','partial'].includes(live.status);
  const change = id('change');
  change.textContent = hasValue ? (value > 0 ? '+' : '') + displayNumber.format(value) + '%' : '—';
  change.className = hasValue && value !== 0 ? (value > 0 ? 'up' : 'down') : '';
  id('coverage').textContent = (validCount ? count : '—') + ' / ' + (knownTotal ? total : '—') + ' 只';
  const range = first && last && first < last;
  id('time').textContent = last ? '报价时点 ' + (range ? first + ' 至 ' : '') +
    (range && first.slice(0,10) === last.slice(0,10) ? last.slice(11) : last) : '';
  let message;
  if (failed) message = hasValue ? '更新暂缓，保留上次报价' : '报价暂时无法读取，稍后自动重试';
  else if (hasValue && last.slice(11,16)==='15:00') message = 'A 股收盘时点 成分股等权';
  else if (live?.status === 'stale') message = '最近一批达标报价' + (Number.isInteger(live.current_quoted_count) ?
    '，本轮已取 ' + live.current_quoted_count + ' 只' : '，等待新数据');
  else if (hasValue) message = knownTotal && count === total ? '全部成分已有报价' : '按已覆盖成分计算';
  else if (incomplete) message = '正在补齐成分名单' + (knownTotal ? '，按目录总数展示覆盖' : '');
  else if (validCount && count > 0) message = Number.isInteger(live.required_count) && live.required_count > count ?
    '近三分钟达到 ' + live.required_count + ' 只有效报价后展示板块涨跌幅' : '样本覆盖不足，等待更多报价';
  else message = '等待有效成分报价';
  id('status').textContent = message;
}

async function openDetail() {
  const id = key => document.getElementById(key);
  const code = (new URLSearchParams(location.search).get('code') || '').toUpperCase();
  if (!sectorPattern.test(code)) {
    id('catalog-status').textContent = '板块代码无效，请从市场总览选择板块。';
    return;
  }
  const ths = code.endsWith('.TI'), sw = code.endsWith('.SI');
  let entry;
  try { entry = findEntry(await readFile(ths || sw ? 'ths-sector-catalog' : 'sector-catalog'), code); }
  catch {
    id('catalog-status').textContent = '板块目录暂时无法读取，稍后自动重试。';
    setTimeout(openDetail, 10000);
    return;
  }
  if (!entry) {
    id('catalog-status').textContent = '未在行情目录中找到 ' + code + '。';
    return;
  }
  if(typeof window!=='undefined')window.GuanlanValuations?.mount(id('val-profile'),'sector',code,entry.name);
  document.title = entry.name + ' 板块详情 观澜';
  id('sector-title').textContent = entry.name;
  const movement = sw && window.GuanlanIndustries?.movement;
  const flag = movement && document.createElement('span');
  if (flag) {
    flag.textContent = '异动';
    flag.hidden = true;
    id('sector-title').appendChild(flag);
  }
  id('sector-meta').textContent = [window.GuanlanIndustries?.label(code,entry.kind,sectorKinds[entry.kind])||sectorKinds[entry.kind], code].join(' ');
  id('sector-intro').textContent = [entry.fullname !== entry.name && entry.fullname, entry.intro].filter(Boolean).join(' ');
  const fundLink = id('sector-funds');
  if (fundLink) { fundLink.href = '../funds/?sector=' + encodeURIComponent(code); fundLink.hidden = false; }
  id('catalog-status').textContent = '';
  id('quote-strip').hidden = false;
  id('members').hidden = false;
  id('research').hidden = false;
  let mixed=false;
  let quotesByMember = new Map();
  let closesByMember = new Map();
  let closeDate = '';
  const quoteCells = new Map(), hkTurnover = new Map();
  let data = null, page = 1, notice = '', retry = 15000;
  let order = 'default', ranked = null, rankDate = '', latestDay = '';
  let moves = new Map(), haveWeights = false, breadthKey = '';
  const criteria=['default','rise','fall','weight'];
  const stampMemo = new Map();
  function memberQuote(code) {
    const current = quotesByMember.get(code), closing = closesByMember.get(code);
    const stamp=current?.quote_at;
    let liveAt='';
    if(stamp){
      if(!stampMemo.has(stamp))stampMemo.set(stamp,observationTime(stamp));
      liveAt=stampMemo.get(stamp);
    }
    if (closing && closeDate >= liveAt.slice(0,10)) return [closing,closeDate+' 收盘'];
    return [current,liveAt];
  }
  function breadth() {
    if(!data?.members) return;
    let day='', current=new Map(), up=0, flat=0, down=0;
    // Never rank a previous close as today's move. Match the quote shown
    // in the table and only count members observed on the most recent day.
    for(const row of data.members){
      const [quote,at]=memberQuote(row.code);
      if(!at||!Number.isFinite(quote?.change_pct)) continue;
      const stamp=at.slice(0,10);
      if(stamp>day){day=stamp;current.clear();}
      if(stamp===day)current.set(row.code,quote.change_pct);
    }
    for(const value of current.values()) {
      if(value>0)up++;else if(value<0)down++;else flat++;
    }
    moves=current;latestDay=day;
    const n=current.size, total=data.members.length;
    haveWeights=data.members.some(row=>Number.isFinite(row.weight_pct));
    const key=[day,up,flat,down,total,haveWeights].join('/');
    if(key!==breadthKey){
      breadthKey=key;
      id('member-breadth').hidden=!n;
      id('member-order').hidden=!total||(!n&&!haveWeights);
      id('order-weight').hidden=!haveWeights;
      id('member-weight-column').hidden=!haveWeights;
      id('order-rise').disabled=id('order-fall').disabled=!n;
      if(n){
        for(const [bar,name,label,num] of [['rise','up','上涨',up],['even','flat','平盘',flat],['fall','down','下跌',down]]){
          id('breadth-'+name).textContent=label+' '+num;
          const mark=id('breadth-'+bar);mark.hidden=!num;
          if(mark.style)mark.style.flexGrow=String(num);
        }
        id('breadth-date').textContent=day+' 已统计 '+n+' 只'+(total>n?'，'+(total-n)+' 只待核实':'');
      }
    }
    if(order==='weight'&&!haveWeights){order='default';ranked=null;}
    if(ranked && rankDate!==day && order!=='weight'){
      ranked=null;order='default';page=1;
      renderMembers();
    }
  }
  function chooseOrder(value) {
    if(!data?.members?.length)return;
    order=value;page=1;rankDate=latestDay;
    ranked=value==='default'?null:rankMembers(data.members,value,moves);
    renderMembers();
  }
  function orderState(){
    for (const c of criteria)id('order-'+c).setAttribute('aria-pressed',String(c===order));
    const byMove=order==='rise'||order==='fall';
    id('member-order-note').textContent=byMove?'按点击时的涨跌幅排序，再点一次更新':'';
  }
  function updateQuoteCells() {
    for (const [code, [price, change, time, number]] of quoteCells) {
      const [quote,at] = memberQuote(code);
      const signature=[at,quote?.price,quote?.change_pct,quote?.volume,quote?.volume_unit].join('/');
      const cell=quoteCells.get(code);
      if(cell.last===signature)continue;
      cell.last=signature;
      const pct = quote?.change_pct;
      const hk=code.endsWith('.HK'), currency=hk?' 港元':mixed?' 元':'';
      const turnover=hkTurnover.get(code);
      if(turnover){
        const vol=quote?.volume;
        const valid=Boolean(at)&&quote?.volume_unit==='share'&&Number.isFinite(vol)&&vol>0;
        const formatted=valid&&globalThis.GuanlanValuations?.fmt?.(vol,'股');
        turnover.textContent=valid?'成交 '+(formatted||vol.toLocaleString('zh-CN')+' 股'):'';
        turnover.title=valid?at+' '+vol.toLocaleString('zh-CN')+' 股':'';
      }
      price.textContent = at && Number.isFinite(quote.price) && quote.price > 0 ? (hk?hkPrice:displayNumber).format(quote.price)+currency : '—';
      number.textContent = at && Number.isFinite(pct) ? (pct > 0 ? '+' : '') + displayNumber.format(pct) + '%' : '—';
      change.className = 'numeric quote-cell' + (at && Number.isFinite(pct) && pct !== 0 ? (pct > 0 ? ' up' : ' down') : '');
      time.textContent = at || '—';
    }
  }
  function showMemberCoverage() {
    id('constituent-live').hidden = false;
    for (const field of ['price','change','time']) id('member-' + field + '-column').hidden = false;
  }
  if(ths||sw)showMemberCoverage();
  let latestSession;
  const onData = (data, failed) => {
    if (data) latestSession=data;
    const live = data?.constituent_live;
    if (live||ths||sw) {
      showMemberCoverage();
      renderConstituentLive(live, failed, entry.member_count);
    }
    stampMemo.clear();
    quotesByMember = new Map((Array.isArray(live?.members) ? live.members : []).filter(row => row?.code).map(row => [row.code,row]));
    for(const row of Array.isArray(data?.constituent_market)?data.constituent_market:[]){
      if(/^\d{5}\.HK$/.test(row?.code)&&row.currency==='HKD'&&observationTime(row.quote_at))
        quotesByMember.set(row.code,row);
    }
    const close = data?.constituent_close;
    closeDate = datePattern.test(close?.trade_date) ? close.trade_date : '';
    closesByMember = new Map((closeDate && Array.isArray(close?.members) ? close.members : []).filter(row => row?.code).map(row => [row.code,row]));
    breadth();
    updateQuoteCells();
  };
  if (typeof RadarResearch !== 'undefined') RadarResearch.mount('sector', code, false, onData);
  else {
    id('research-status').textContent = '研究指标组件暂时无法读取。';
    if (onData) onData(null, true);
  }

  const feedFiles = ths ? [['hot','sector-hot','sxdata_ths_hot'], ['reference','sector-reference','sxdata_sector_reference']] :
    sw ? [['daily','daily-market','sxdata_daily'], ['stocks','stock-quotes','sxdata_relay']] :
      [['exchange','sector-quotes','sxdata_relay']];
  const fields = {};
  let quoteTimer, readingQuotes=false, resumeQuotes=false;
  let memberTimer, memberDue=0, readingMembers=false;
  function planMembers(wait) {
    clearTimeout(memberTimer);
    memberDue=Date.now()+wait;
    if(!document.hidden) memberTimer=setTimeout(refreshMembers,wait);
  }
  document.addEventListener?.('visibilitychange',()=>{
    clearTimeout(quoteTimer);
    clearTimeout(memberTimer);
    if (document.hidden) return;
    if (!readingMembers) {
      const remaining=memberDue-Date.now();
      if (remaining>0) memberTimer=setTimeout(refreshMembers,remaining);
      else void refreshMembers();
    }
    if (readingQuotes) resumeQuotes=true;
    else void refreshQuotes();
  });
  async function refreshQuotes() {
    if (document.hidden || readingQuotes) return;
    readingQuotes=true;
    try {
      const feeds = {};
      await Promise.all(feedFiles.map(async ([key, file, source]) => {
        try {
          const data = await readFile(file);
          if (data?.schema_version === 1 && data.source === source) feeds[key] = data;
        } catch { /* Each published source recovers independently. */ }
      }));
      const candidates = sourceRows(code, feeds);
      for (const key of ['price','change']) {
        const candidate = candidates.find(row => Number.isFinite(row[key]) && (key !== 'price' || row.price > 0));
        const prior = fields[key];
        if (candidate && (!prior || quoteOrder(candidate,prior,true)<=0)) fields[key] = candidate;
        const row = fields[key], node = id('quote-' + key);
        if (row) {
          if (!sw&&!ths) id('quote-' + key + '-label').textContent = row.close ?
            (key==='price'?'收盘点位':'收盘涨跌幅') : (key==='price'?'指数点位':'涨跌幅');
          if (ths) id('quote-' + key + '-label').textContent = (row.close ? '收盘' : '热榜') + (key === 'price' ? '点位' : '涨跌幅');
          node.textContent = (key === 'change' && row.change > 0 ? '+' : '') + displayNumber.format(row[key]) + (key === 'change' ? '%' : '');
          node.className = key === 'change' ? (row.change > 0 ? 'up' : row.change < 0 ? 'down' : '') : '';
        }
        if (flag && key === 'change') {
          const estimates = feeds.stocks?.board_estimates;
          const estimate = Array.isArray(estimates) && estimates.find(item => item?.id === code);
          const signal = row && (row.close || row.order === Date.parse(estimate?.quote_timestamp)) &&
            movement(code, {day:row.day,value:row.change,estimate:!row.close,quote:{trusted:row.close,daily:row.close}},estimate);
          flag.hidden = !signal;
          if (signal) {
            flag.className = 'sector-signal ' + (signal.up ? 'rise' : 'fall');
            flag.title = signal.detail + '。当日涨跌幅绝对值达到 2%';
            flag.setAttribute('aria-label', '异动 ' + flag.title);
          }
        }
        id('quote-' + key + '-time').textContent = row ? row.caption : '等待来源更新';
      }
    } finally {
      readingQuotes=false;
      const period=ths ? 60000 : 10000;
      const wait=typeof RadarResearch!=='undefined' && RadarResearch.refreshInterval ?
        RadarResearch.refreshInterval(new Date(),latestSession,0,period) : period;
      if (!document.hidden) quoteTimer=setTimeout(refreshQuotes,resumeQuotes?0:wait);
      resumeQuotes=false;
    }
  }

  const search = id('member-search');
  let memberQuery = search.value, composing = false;

  function renderMembers() {
    const all = data?.members || [];
    mixed=all.some(row=>row.code?.endsWith('.HK'));
    const displayQuotes=ths||sw||data?.status==='ready'||!!latestSession?.constituent_live;
    for(const field of ['price','change','time']) id('member-'+field+'-column').hidden=!displayQuotes;
    orderState();
    const result = memberPage(ranked||all, memberQuery, page);
    page = result.current;
    const expected = data?.expected_count ?? entry.member_count;
    id('coverage').textContent = data?.status === 'ready' ? '共 ' + all.length + ' 只成分股' :
      ['已收录 ' + all.length + ' 只', Number.isInteger(expected) && expected > 0 ? '目录记录 ' + expected + ' 只' : ''].filter(Boolean).join(' ');
    const source=id('member-source'), caption=data?memberDates(data):'';
    if(source.textContent!==caption){
      source.textContent='';
      for(const part of caption.split(/(\d\d\d\d-\d\d-\d\d(?: \d\d:\d\d:\d\d)?)/)) {
        if(!part)continue;
        const node=document.createElement(/^\d{4}-/.test(part)?'time':'span');
        node.textContent=part;source.append(node);
      }
    }
    const message = all.length && !result.count ? '没有匹配的成分股。' : '';
    id('member-status').textContent = [notice, message].filter(Boolean).join(' ');
    const contents = document.createDocumentFragment();
    quoteCells.clear();hkTurnover.clear();
    for (const row of result.rows) {
      const tr = document.createElement('tr');
      for (const [index, value] of [row.name || '—', row.code, Number.isFinite(row.weight_pct) ? String(row.weight_pct) + '%' : '—'].entries()) {
        const cell = document.createElement('td');
        if (index === 2) {cell.className = 'numeric';cell.hidden=!haveWeights;}
        if (index === 0 && /^(?:\d{6}\.(?:SH|SZ|BJ|NQ)|\d{5,6}\.HK)$/.test(row.code)) {
          const link = document.createElement('a');
          link.className = 'member-link';
          link.href = '../asset/?type=stock&code=' + encodeURIComponent(row.code);
          link.textContent = row.name || row.code;
          link.setAttribute('aria-label', '查看' + link.textContent + '的研究指标');
          cell.append(link);
          const mark=globalThis.GuanlanFavorites?.button('stock',row.code,row.name,{compact:true});if(mark)cell.append(mark);
          if(row.code.endsWith('.HK')){
            const volume=document.createElement('small');
            volume.className='val-inline-flow';hkTurnover.set(row.code,volume);cell.append(volume);
          }else if(typeof window!=='undefined' && window.GuanlanValuations){
            const projected=data?.member_liquidity;
            cell.append(window.GuanlanValuations.flowLine('stock',row.code,null,null,null,false,
              projected?(projected[row.code]||{}):undefined));
          }
        } else cell.textContent = value;
        tr.append(cell);
      }
      if (displayQuotes) {
        const cells = ['numeric quote-cell','numeric quote-cell','quote-cell'].map(className => {
          const cell = document.createElement('td');
          cell.className = className;
          tr.append(cell);
          return cell;
        });
        const number = document.createElement('span');
        number.className = 'quote-number';
        cells[1].append(number);
        quoteCells.set(row.code,[...cells, number]);
      }
      contents.append(tr);
    }
    updateQuoteCells();
    id('member-rows').replaceChildren(contents);
    id('table-wrap').hidden = !result.count;
    id('pager').hidden = result.pages <= 1;
    id('page-info').textContent = '第 ' + page + ' / ' + result.pages + ' 页 共 ' + result.count + ' 只';
    id('prev').disabled = page <= 1;
    id('next').disabled = page >= result.pages;
  }

  async function refreshMembers() {
    if (document.hidden || readingMembers) return;
    readingMembers=true;
    try {
      const received = await readFile('sector-members/' + code);
      if (received?.schema_version !== 1 || received.source !== 'sxdata_sector_members' || received.code !== code ||
          !['ready','partial','pending'].includes(received.status) || !Array.isArray(received.members)) throw new Error('schema');
      if (received.members.some(row => !row || typeof row.code !== 'string' || !row.code)) throw new Error('schema');
      if (!data || received.status === 'ready' || received.members.length >= data.members.length) data = received;
      notice = received.status === 'ready' ? (received.members.length ? '' : '来源返回的名单为空。') :
        received.reason === 'no_rows' ? '本次核验时来源未返回成分名单，系统会按计划再次查询。' :
        received.status === 'partial' ? '当前显示已取得的名单，余下成分正在补采。' : '成分名单正在补采，页面会自动更新。';
      breadth();
      if(order!=='default')ranked=rankMembers(data.members,order,moves);
      renderMembers();
      if (received.status === 'ready') {
        retry=15000;
        planMembers(30 * 60 * 1000);
        return;
      }
    } catch (error) {
      notice = error.message === '404' ? '成分名单正在补采，页面会自动更新。' :
        '成分名单暂时无法更新，稍后自动重试。';
      renderMembers();
    } finally {
      readingMembers=false;
    }
    planMembers(retry);
    retry = Math.min(60000, retry * 2);
  }
  function filterMembers() {
    if (memberQuery === search.value) return;
    memberQuery = search.value;
    if (memberQuery) document.body.style.minHeight = 'calc(100dvh + ' + Math.ceil(window.scrollY) + 'px)';
    page = 1;
    renderMembers();
    if (!memberQuery) document.body.style.minHeight = '';
  }
  for(const value of criteria)id('order-'+value).addEventListener('click',()=>chooseOrder(value));
  id('breadth-jump').addEventListener('click',event=>{
    chooseOrder('rise');
    if(id('members').scrollIntoView){
      event.preventDefault();
      const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
      id('members').scrollIntoView({block:'start',behavior:reduced?'auto':'smooth'});
      id('order-rise').focus({preventScroll:true});
    }
  });
  search.addEventListener('compositionstart', () => { composing = true; });
  search.addEventListener('compositionend', () => { composing = false; filterMembers(); });
  search.addEventListener('input', e => { if (!composing && !e.isComposing) filterMembers(); });
  id('prev').addEventListener('click', () => { page--; renderMembers(); });
  id('next').addEventListener('click', () => { page++; renderMembers(); });
  void refreshMembers();
  void refreshQuotes();
}

if (typeof document !== 'undefined') void openDetail();
