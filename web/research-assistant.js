(() => {
  'use strict';
  const entry = document.currentScript;
  const page = entry?.dataset.assistantPage;
  if (!page && document.querySelector('meta[name="radar-live-quotes"]')?.content !== 'sxdata') return;
  document.body.insertAdjacentHTML('beforeend', `<div id="research-assistant" hidden>
    <button id="assistant-toggle" class="assistant-toggle assistant-glass" type="button" title="研究助手 上下拖动或用方向键移位" aria-label="研究助手" aria-keyshortcuts="ArrowUp ArrowDown Home End" aria-expanded="false" aria-controls="assistant-dock">
      <span class="assistant-orb" aria-hidden="true"></span>
    </button>
    <div id="assistant-shade" class="assistant-shade" aria-hidden="true" hidden></div>
    <aside id="assistant-dock" class="assistant-dock assistant-glass" aria-labelledby="assistant-title" hidden>
      <header class="assistant-header">
        <span class="assistant-orb" aria-hidden="true"></span>
        <div><h2 id="assistant-title">研究助手</h2><p id="assistant-page-context" hidden></p></div>
        <button id="assistant-latest" type="button" class="assistant-control" title="回到最新消息" aria-label="回到最新消息" hidden>↓</button>
        <button id="assistant-history-toggle" class="assistant-control" type="button" title="历史对话" aria-label="历史对话" aria-expanded="false" aria-controls="assistant-history-menu" hidden>↺</button>
        <button id="assistant-new" class="assistant-control" type="button" title="新对话" aria-label="新对话">＋</button>
        <button id="assistant-close" class="assistant-control" type="button" title="收起助手" aria-label="收起助手">×</button>
        <div id="assistant-history-menu" class="assistant-history-menu" hidden>
          <label for="assistant-history">历史对话</label>
          <select id="assistant-history"><option value="">选择一段对话</option></select>
        </div>
      </header>
      <div id="assistant-thread" class="assistant-thread" data-list-scroll="assistant-messages" tabindex="0" role="region" aria-label="对话消息">
        <div id="assistant-welcome" class="assistant-welcome">
          <p class="assistant-eyebrow">从当前页面开始</p>
          <h3 id="assistant-focus-name">市场总览</h3>
          <div id="assistant-suggestions" class="assistant-skills" aria-label="建议问题"></div>
          <a class="assistant-dictionary" href="/metrics/">查阅指标定义与公式 ↗</a>
        </div>
        <button id="assistant-older" class="assistant-older" type="button" hidden>加载更早的对话</button>
        <div id="assistant-turns" role="log" aria-label="研究对话" aria-live="polite"></div>
      </div>
      <form id="assistant-form" class="assistant-form">
        <span class="assistant-snow" aria-hidden="true"></span>
        <div class="assistant-effort-row">
          <span id="assistant-effort-label">回答深度</span>
          <div id="assistant-effort" class="assistant-effort" role="group" aria-labelledby="assistant-effort-label">
            <button type="button" data-glass-value="auto">默认</button><button type="button" data-glass-value="low">低</button><button type="button" data-glass-value="medium">中</button>
            <button type="button" data-glass-value="high">高</button><button type="button" data-glass-value="xhigh">很高</button><button type="button" data-glass-value="max">最高</button>
          </div>
        </div>
        <label for="assistant-input" class="assistant-sr">向研究助手提问</label>
        <textarea id="assistant-input" rows="2" maxlength="1000" placeholder="提问，或选择上方问题…"></textarea>
        <div class="assistant-form-bar">
          <label class="assistant-search-mode" title="只提交公开主题词。自动搜索会在需要时联网，本轮联网只生效一次。">
            <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><circle cx="10" cy="10" r="8"/><ellipse cx="10" cy="10" rx="3.5" ry="8"/><path d="M2 10h16"/></svg>
            <select id="assistant-web-mode" aria-label="资料搜索范围"><option value="auto">自动搜索</option><option value="on">本轮联网</option><option value="off">仅站内</option></select>
          </label>
          <span id="assistant-history-note" role="status">正在确认会话</span><button id="assistant-reconnect" type="button" hidden>重新连接</button><button id="assistant-send" type="submit" disabled>发送 <span aria-hidden="true">↑</span></button><button id="assistant-stop" type="button" hidden>停止等待</button></div>
      </form>
    </aside>
  </div>`);

  const get = id => document.getElementById(id);
  const widget = get('research-assistant');
  const toggle = get('assistant-toggle'), dock = get('assistant-dock'), close = get('assistant-close');
  const thread = get('assistant-thread'), turns = get('assistant-turns'), welcome = get('assistant-welcome');
  const form = get('assistant-form'), input = get('assistant-input'), send = get('assistant-send');
  const stop = get('assistant-stop'), reconnect = get('assistant-reconnect');
  const historyToggle = get('assistant-history-toggle'), historyMenu = get('assistant-history-menu');
  const historySelect = get('assistant-history'), historyNote = get('assistant-history-note');
  const older = get('assistant-older'), newChat = get('assistant-new');
  const api = '/api/research-assistant/';
  const storageKey = 'guanlan.assistant.conversation';
  const batchSize = 4;
  const guestTurns = [];
  const sourceLinks = new Set(['/valuations/','/#valuations','/funds/', '/funds/otc.html', '/#funds', '/#funds-otc', './#overview', './#news', './#trend', '/#overview', '/#indices', '/#sectors', '/#stocks', '/#trend', '/#news', '/#reports',
    '/#news-announcements', '/#news-sectors', '/#news-summary', '/#news-policy', '/#news-holdings', '/metrics/', '/account/', '/admin/', '/training-progress/']);
  const titles = {stocks:'股票',overview:'市场总览', sectors:'板块雷达', news:'A股关联资讯', reports:'研报', 'report-reader':'研报阅读', trend:'趋势观察室',
    valuations:'估值筛选', funds:'场内基金', 'otc-funds':'场外公募', settings:'数据设置', asset:'研究详情', sector:'板块详情', account:'账户',
    admin:'控制台', 'training-progress':'采集进度', 'training-monitor':'训练进度', metrics:'指标口径'};
  const pageLabel = get('assistant-page-context');
  const suggestions = get('assistant-suggestions'), focusName=get('assistant-focus-name');
  const shade = get('assistant-shade');
  window.GuanlanListScroll?.contain?.(widget,dock);
  let suggestionKey='', contextFrame;
  const searchMode=get('assistant-web-mode'), searchKey='guanlan.assistant.localOnly';
  const privatePage=['admin','account','settings','training-progress','training-monitor'].includes(page);
  let localOnly=privatePage;
  try {localOnly ||= localStorage.getItem(searchKey)==='1';} catch {}
  function restoreSearch(){searchMode.value=localOnly?'off':'auto';}
  restoreSearch();
  if(privatePage) searchMode.closest('label').hidden=true;
  searchMode.addEventListener('change',()=>{
    if(searchMode.value==='on') return;
    localOnly=searchMode.value==='off';
    try {localStorage.setItem(searchKey, localOnly?'1':'0');} catch {}
  });
  const effortControl = get('assistant-effort');
  const effortButtons = [...effortControl.querySelectorAll('[data-glass-value]')];
  const effortKey = 'guanlan.assistant.answer-effort';
  let selectedEffort = 'auto';
  try {
    const saved=localStorage.getItem(effortKey);
    if (effortButtons.some(button=>button.dataset.glassValue===saved)) selectedEffort=saved;
  } catch {}
  function paintEffort() {
    for (const button of effortButtons) button.setAttribute('aria-pressed',String(button.dataset.glassValue===selectedEffort));
    if (!dock.hidden) window.GuanlanGlass?.select(effortControl,selectedEffort);
  }
  for (const button of effortButtons) button.addEventListener('click',()=>{
    selectedEffort=button.dataset.glassValue;
    try {localStorage.setItem(effortKey,selectedEffort);} catch {}
    paintEffort();
  });
  if (!window.GuanlanGlass) import('/liquid-glass.js?v=8e69e2b35f7ad03e').then(paintEffort).catch(()=>{});
  paintEffort();
  let focusedFund = '';
  function pageContext() {
    if(page==='valuations')return window.GuanlanScreenContext?.() || {page};
    if (page === 'otc-funds') {
      const selected = document.querySelector('dialog[open] #otc-detail-title')?.textContent;
      const category = get('otc-category')?.value;
      return {page, fund_code:selected?.match(/[0-9]{6}\.OF\b/)?.[0] || focusedFund || undefined,
        fund_category:category && category !== 'all' ? category : undefined,
        fund_query:get('otc-search')?.value.trim().slice(0,80) || undefined};
    }
    if (page === 'funds') {
      const selected = document.querySelector('#fund-detail[open] #fund-detail-title')?.textContent;
      const kind = get('fund-kind')?.value, group = get('fund-group')?.value;
      return {page, fund_code:selected?.match(/[0-9]{6}\.(?:SH|SZ)\b/)?.[0] || focusedFund || undefined,
        fund_kind:kind && kind !== 'all' ? kind : undefined, fund_group:group && group !== 'all' ? group : undefined,
        fund_query:get('fund-search')?.value.trim().slice(0,80) || undefined};
    }
    if (page === 'report-reader') {
      const ident=new URLSearchParams(location.search).get('id');
      const view=document.getElementById('report-pages');
      const selected=Number(view?.dataset.currentPage||view?.dataset.pendingPage);
      return {page,report_id:/^[a-f0-9]{24}$/.test(ident||'')?ident:undefined,
        report_page:Number.isInteger(selected)&&selected>0?selected:undefined};
    }
    if (page === 'asset' || page === 'sector') {
      const query = new URLSearchParams(location.search);
      const code = (query.get('code') || '').toUpperCase();
      const type = page === 'sector' ? 'sector' : query.get('type');
      const chart = document.querySelector('.ac-choice[aria-pressed="true"]')?.textContent;
      const study = chart === '日线' ? document.querySelector('.ac-select')?.value : undefined;
      return {page, subjects: /^[0-9]{5,6}R?\.[A-Z]{2}$/.test(code)||type==='index'&&/^[A-Z0-9]\d{5}\.(CSI|CNI)$/.test(code) ? [{type, code}] : [], chart, study};
    }
    const context = page ? {page} : window.GuanlanAssistantPage?.() || {page:location.hash.slice(1) || 'overview'};
    const section = location.hash.slice(1);
    if (!page && ['news-policy','news-holdings','news-announcements','news-sectors','news-summary'].includes(section)) return {...context, page:'news', section};
    if (['funds','otc-funds'].includes(context.page) && !context.fund_code) {
      const suffix=context.page==='funds'?/^[0-9]{6}\.(SH|SZ)$/:/^[0-9]{6}\.OF$/;
      if (suffix.test(focusedFund)) return {...context,fund_code:focusedFund};
    }
    return context;
  }
  function draft(question,skill) {
    input.value=question;
    if(skill)input.dataset.suggested=skill;
    else delete input.dataset.suggested;
    sync();
    input.focus({preventScroll:true});
    input.setSelectionRange(question.length,question.length);
  }
  function suggestionRows(context){
    const subject=context.subjects?.[0];
    const metric=['估值口径','市盈率、滚动市盈率和市净率分别怎么计算？','metrics'];
    const summary=['概括这一页','请概括当前页面。'];
    const economy=['重要经济数据','最近公布了哪些重要中美经济指标？请列出实际值和公布时间。','macro'];
    const comparison=['板块趋势','比较 CPO、半导体设备和算力租赁近 5、10、20 个交易日的趋势。','trend'];
    const current=['当前标的指标','请解释当前页面标的的主要研究指标，包括估值及数据口径。','instrument'];
    const quote=['最新行情','当前页面的'+({sector:'板块',index:'指数',stock:'股票'}[subject?.type]||'标的')+'最新行情是多少？','instrument'];
    const market=['市场与行业','最近一个交易日，主要指数和申万行业表现如何？','market'];
    const signals=['市场风向标','成交、融资、估值和重要股东动向分别说明什么？'];
    if(context.section==='indices')return context.subjects?.length===1?[quote,current,metric]:[
      ['指数表现','请对比本页可见指数的最新表现，并标注各自交易日期。'],
      ['估值对照','对比本页可见指数的市盈率和股息率，区分日期和统计口径。'],metric];
    const topics={
      'news-policy':['政策进展','最近有哪些已发布的政策？按时间列出发布机关和文件。','policy'],
      'news-announcements':['公司公告','最新公告中有哪些回购、增持或减持进展？','announcements'],
      'news-holdings':['持仓变动','国家队最近披露了哪些持仓变动？分清持仓期和披露日。','holdings'],
      'news-sectors':['行业情绪','哪些板块的快讯情绪和实际涨跌方向不一致？'],
    };
    switch(context.page){
      case 'admin':return [['本期额度','5 小时套餐已用多少，哪些环节消耗最多？'],summary];
      case 'report-reader':return [
        ['解读本篇研报','请总结这篇研报的核心观点、关键数据和主要风险。','reports'],
        context.report_page?['解读第 '+context.report_page+' 页','请解释这篇研报第 '+context.report_page+' 页的关键信息和数据，标明页码。','reports']:
          ['定位原文','这篇研报哪些原文数据支持主要判断？请标明页码。','reports'],
        ['交叉核实','用最新公告和快讯核对这篇研报的判断。']];
      case 'reports':return [summary,['查正文','哪些研报正文提到“CPO”？','reports'],
        ['查研报','最近有哪些半导体研报？按日期列出核心观点和原文。','reports']];
      case 'news':return [summary,topics[context.section]||['快讯与行情','最近有哪些与 A 股科技板块相关的快讯？结合已发布行情解释可能的联系。','news'],economy];
      case 'funds':case 'otc-funds':return [context.fund_code?
        ['当前基金','请概括 '+context.fund_code+' 的最新数据，并说明各项数据的日期。']:summary,
        ['ETF 份额','哪些 ETF 的份额变化最大，统计截至哪天？'],metric];
      case 'stocks':return [summary,['本页涨跌','当前页涨跌分布如何？'],['本页成交','本页成交额最高的是谁？']];
      case 'asset':case 'sector':case 'sectors':return subject?[quote,current,['标注估值高点','标出当前标的近五年市盈率最高点'],
        ['对照消息','哪些近期公告、研报或快讯与本页标的有关？标明日期。']]:[summary,comparison,metric];
      case 'trend':return [summary,comparison,['理解趋势','20日动量是什么意思？','metrics']];
      case 'overview':return context.reading?[['核对当前读数','图中这个指标的数值和口径是什么？','market'],summary,signals]:context.comparison?[
        ['计算区间涨跌','比较图中所选指数的区间涨跌幅。','market'],
        ['理解差异','结合图中指数的区间回报，解释指数构成和行业分布可能造成的差异，区分证据和推断。','market'],signals]:[summary,...(subject?[quote]:[]),signals,context.indicator?economy:market,['定位主力资金','带我看看主力资金']];
      case 'valuations':return [summary,metric,signals];
      default:return [summary,metric,market];
    }
  }
  function syncPage() {
    const context = pageContext();
    const code=context.subjects?.[0]?.code||context.fund_code;
    const section={'news-policy':'政策观察','news-holdings':'国家队持仓','news-announcements':'公司公告',
      'news-sectors':'板块情绪','news-summary':'市场信息摘要'}[context.section];
    const name=context.page==='stocks'?({internet:'港股互联网科技',HK:'全部港股',CN:'A 股'}[context.section]||'股票列表'):
      context.comparison?'指数对比':context.page==='overview'?document.querySelector('#index-rail .selected-index .stat-top')?.textContent:
      context.page==='sectors'?document.querySelector('#sector-quote-scroll tr.selected th button:not([data-favorite-key])')?.textContent:
      context.page==='report-reader'?document.querySelector('main h1')?.textContent:null;
    const r=context.reading,active=r&&document.getElementById(({index:'fundamental-index-',glance:'glance-',bond:'bond-tenor-'})[r.view]+r.key);
    const chosen=active&&[r.view==='index'?name:r.view==='bond'?'国债收益率':'A 股速览',active.querySelector('span')?.textContent,r.day].filter(Boolean).join(' ');
    const label=[context.section==='indices'?'指数':titles[context.page],context.report_page?'第 '+context.report_page+' 页':'',chosen||section||name||code].filter(Boolean).join(' ');
    pageLabel.textContent=label;
    pageLabel.title=label;
    pageLabel.hidden=!label;
    const key=JSON.stringify([context.page,context.section,context.indicator,context.report_page,code,name,r?.view]);
    if(suggestionKey!==key){
      suggestionKey=key;
      focusName.textContent=name||section||code||titles[context.page]||'研究工作台';
      welcome.classList.toggle('is-long-name',focusName.textContent.replace(/[A-Za-z0-9.]{3}/g,'aa').length>7);
      suggestions.replaceChildren(...suggestionRows(context).map(([topic,question,skill])=>{
        const button=node('button','assistant-suggestion');
        button.type='button';
        button.dataset.question=question;
        button.dataset.topic=topic;
        if(skill)button.dataset.skill=skill;
        button.append(node('span','assistant-skill-label',topic),node('span','assistant-skill-question',question));
        button.addEventListener('click',()=>draft(question,skill));
        return button;
      }));
    }
    return context;
  }
  function scheduleContext(){
    if(dock.hidden||contextFrame)return;
    contextFrame=requestAnimationFrame(()=>{contextFrame=0;syncPage();});
  }
  window.addEventListener('guanlan:context-change',scheduleContext);
  function policyHref(source) {
    if(source?.kind!=='政策'||!/^policy-[a-f0-9]{24}$/.test(source.id||''))return null;
    try{
      const u=new URL(source.ref_href);
      if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.port||
         !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+gov\.cn$/.test(u.hostname))return null;
      return u.href;
    }catch{return null;}
  }
  // Keep in sync with the server's exact publisher list. Never use these
  // links for automatic navigation, prefetching, or model-provided prose.
  const webOrigins=new Set('abc.xyz apnews.com bea.gov bis.org blog.google blogs.nvidia.com bls.gov commission.europa.eu cs.com.cn csindex.com.cn csrc.gov.cn data.stats.gov.cn data.worldbank.org developer.nvidia.com ec.europa.eu edu.sse.com.cn english.sse.com.cn english.www.gov.cn eur-lex.europa.eu federalreserve.gov finance.cctv.com finance.ce.cn finance.people.com.cn fiscaldata.treasury.gov fred.stlouisfed.org gks.mof.gov.cn home.treasury.gov hsi.com.hk imf.org indexes.nasdaqomx.com investor.amac.org.cn investor.apple.com investor.nvidia.com investor.szse.cn investor.tsmc.com investors.broadcom.com investors.micron.com ir.amd.com ir.tesla.com m.cnfin.com neris.csrc.gov.cn news.cctv.cn news.cctv.com news.cnstock.com news.microsoft.com news.samsung.com newsroom.intel.com nvidia.com nvidianews.nvidia.com openai.com openstd.samr.gov.cn paper.people.com.cn pbc.gov.cn pr.tsmc.com research.google reuters.com sec.gov semiconductor.samsung.com spectrum.ieee.org sse.com.cn standards.ieee.org star.sse.com.cn static.cninfo.com.cn stcn.com szs.mof.gov.cn szse.cn ustr.gov whitehouse.gov www.alibabagroup.com www.amac.org.cn www.amd.com www.apple.com www.asml.com www.bankofcanada.ca www.bankofengland.co.uk www.bea.gov www.bis.gov www.bis.org www.blackrock.com www.bls.gov www.boj.or.jp www.broadcom.com www.bse.cn www.caict.ac.cn www.cas.ac.cn www.cas.cn www.cboe.com www.ce.cn www.censtatd.gov.hk www.census.gov www.cfachina.org www.cffex.com.cn www.chinaamc.com www.chinabond.com.cn www.chinaclear.cn www.chinamoney.com.cn www.chinanews.com www.chinanews.com.cn www.chnfund.com www.cls.cn www.cmegroup.com www.cnfin.com www.cnindex.com.cn www.cninfo.com.cn www.cnstock.com www.commerce.gov www.cs.com.cn www.csindex.com.cn www.csrc.gov.cn www.customs.gov.cn www.ecb.europa.eu www.efunds.com.cn www.eia.gov www.federalreserve.gov www.fmprc.gov.cn www.fullgoal.com.cn www.gffunds.com.cn www.gold.org www.gov.cn www.hkex.com.hk www.hkexnews.hk www.hkma.gov.hk www.hsi.com.hk www.huatai-pb.com www.huawei.com www.iea.org www.imf.org www.info.gov.hk www.intel.com www.investor.gov www.ishares.com www.itu.int www.kepuchina.cn www.lseg.com www.mfa.gov.cn www.micron.com www.microsoft.com www.miit.gov.cn www.mof.gov.cn www.mofcom.gov.cn www.most.gov.cn www.msci.com www.nasdaq.com www.ndrc.gov.cn www.nea.gov.cn www.news.cn www.newyorkfed.org www.nffund.com www.nfra.gov.cn www.nhsa.gov.cn www.npc.gov.cn www.nvidia.cn www.nvidia.com www.oecd.org www.oiforum.com www.pbc.gov.cn www.pboc.gov.cn www.people.com.cn www.reuters.com www.sac.net.cn www.safe.gov.cn www.samr.gov.cn www.sasac.gov.cn www.sec.gov www.sfc.hk www.spglobal.com www.sse.com.cn www.stat.go.jp www.stats.gov.cn www.stcn.com www.stlouisfed.org www.szse.cn www.tencent.com www.tesla.com www.tsmc.com www.whitehouse.gov www.worldbank.org www.xinhuanet.com www.yicai.com www1.hkexnews.hk www2.hkexnews.hk yss.mof.gov.cn'.split(' '));
  function webHref(source){
    if(source?.kind!=='web'||!['页面正文','检索摘录'].includes(source.basis))return null;
    const s=source.href;
    if(typeof s!=='string'||s.length>530||!/^https:\/\/[a-z0-9.-]+\/[a-zA-Z0-9_/.,~+()-]{2,435}(?:\?[A-Za-z0-9=&_]+)?$/.test(s))return null;
    try {
      const u=new URL(s);
      if(!webOrigins.has(u.hostname)||s!==u.href||u.pathname.includes('//')||
         /(?:^|[\/_.-])(?:redirect|shareurl|url|jump|login|logout|link|proxy|go|download|callback|oauth|forward|out|user|account|search|redirector)(?:$|[\/_.-])/i.test(u.pathname)||
         /\.(?:js|m?si|exe|zip|docx?|xls[xm]?|pptx?|svg|rar|json|xml|gz|mp[34]|png|jpe?g|apk)$/i.test(u.pathname))return null;
      if(u.search&&!/^https:\/\/(?:neris\.csrc\.gov\.cn\/falvfagui\/rdqsHeader\/mainbody\?secFutrsLawId=[a-f0-9]{24,64}|www\.kepuchina\.cn\/article\/articleinfo\?ar_id=\d{1,12}&business_type=\d{1,4})$/.test(s))return null;
      return s;
    }catch{return null;}
  }
  function referenceHref(source){
    return source?.kind==='web'?webHref(source):sourceHref(source?.href);
  }
  function sourceHref(href) {
    if (/^\/(asset\/\?type=index&|sector\/\?)code=([A-Z0-9]\d{5}\.(CSI|CNI)|\d{6}\.(SH|SZ))(#issuer_(pe_ttm|yield)(\/\d{4}-\d\d-\d\d){2})?$/.test(href)) return href;
    if (sourceLinks.has(href)) return href.replace(/^\.\//, '/');
    if (/^\/asset\/\?type=stock&code=(?:\d{6}\.(?:SH|SZ|BJ)|\d{5}\.HK)#ownership$/.test(href)) return href;
    if (/^\/asset\/\?type=stock&code=\d{6}\.(?:SH|SZ|BJ)#stock-flow-tape$/.test(href)) return href;
    if (/^\/asset\/\?type=stock&code=\d{6}\.(?:SH|SZ|BJ)#minute-20\d\d-\d\d-\d\d-\d{4}$/.test(href)) return href;
    if (/^\/\?benchmark=[A-Za-z0-9][A-Za-z0-9_-]{0,15}(?:\.[A-Za-z0-9]{1,7}){0,2}#indices$/.test(href)) return href;
    const story=/^\/\?story=(?:channel|stock-api)-news-[a-f0-9]{24}&day=(\d{4}-\d{2}-\d{2})#news$/.exec(href);
    if(story){
      const day=Date.parse(story[1]);
      return Number.isFinite(day)&&new Date(day).toISOString().slice(0,10)===story[1]?href:null;
    }
    const notice=/^\/\?announcement=[a-f0-9]{16}&day=(\d{4}-\d{2}-\d{2})#news-announcements$/.exec(href);
    if(notice){
      const day=Date.parse(notice[1]);
      return Number.isFinite(day)&&new Date(day).toISOString().slice(0,10)===notice[1]?href:'/#news-announcements';
    }
    if (/^\/\?code=\d{6}\.(?:OF#funds-otc|(?:SH|SZ)#funds)$/.test(href)) return href;
    if (/^\/\?index=(?:HSI|HKTECH|HKAH|DJI|IXIC|SPX|sh000(?:001|300|688|905)|sz39900[16])#overview$/.test(href)) return href;
    if (/^\/reports\/\?id=[a-f0-9]{24}(?:&page=(?:[1-9]\d{0,3}|10000))?$/.test(href)) return href;
    return /^\/(?:asset\/\?type=(?:stock|index)&code=|sector\/\?code=)[0-9]{5,6}R?\.[A-Z]{2}$/.test(href) ? href : null;
  }
  let request, mode, viewer, current, before, loading = false, compression, retrySummaryAt = 0;
  let count = 0, summarized = 0, guestSummary = '', notice = '';

  function displayLabel(text) {
    return typeof text === 'string' && text.includes('·') ? text.replace(/[ \t　]+·[ \t　]+/g, ' ') : text;
  }
  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text) item.textContent = className==='assistant-message assistant-question' ? text : displayLabel(text);
    return item;
  }
  async function loadCatalog() {
    try {
      const {showMetrics}=await import('/metrics/catalog.js?v=45cc7d99253dea87');
      await showMetrics(get,node,getJSON);
    } catch {
      get('catalog-status').textContent='暂时无法读取指标口径';
    }
  }
  let checkingIdentity=false,guestUntil=0;
  function sync() {
    const busy = Boolean(request || loading);
    const disconnected=!mode&&!busy&&Boolean(notice);
    reconnect.hidden = !disconnected;
    send.hidden = Boolean(request)||disconnected;
    // Readers can compose a follow-up while the current reply is pending.
    input.disabled = false;
    stop.hidden = !request;
    send.disabled = busy || !mode || !input.value.trim();
    newChat.disabled = historySelect.disabled = older.disabled = busy;
    older.hidden = !before || turns.hidden;
    historyToggle.hidden = mode !== 'account';
    historyNote.title=mode==='guest'?'未登录时，对话仅保留在当前标签页。':'';
    historyNote.textContent = checkingIdentity ? '正在确认会话，可先输入' : notice || (mode === 'account' ? (summarized ? '已压缩前 ' + summarized + ' 轮 原文已保存' : '历史保存到当前账号') :
      mode === 'guest' ? '未登录 临时会话' : '正在确认会话');
  }
  const latest=get('assistant-latest');
  function updateJump(){
    const tail=turns.getBoundingClientRect().bottom-thread.getBoundingClientRect().bottom;
    if(!scroll.following)latest.hidden=tail<84||!turns.childElementCount;
  }
  thread.addEventListener('scroll',updateJump,{passive:true});
  thread.addEventListener('toggle',()=>requestAnimationFrame(updateJump),true);
  latest.addEventListener('click',()=>{scroll(true);input.focus({preventScroll:true});});
  function cancelFollow(){
    cancelAnimationFrame(scroll.following);
    scroll.following=0;
  }
  for(const name of ['wheel','pointerdown','touchstart','keydown']){
    thread.addEventListener(name,cancelFollow,{passive:true});
  }
  function scroll(smooth=false,answer){
    cancelFollow();
    const start=thread.scrollTop;
    let end=thread.scrollHeight-thread.clientHeight;
    if(answer)end=Math.min(end,start+answer.getBoundingClientRect().top-thread.getBoundingClientRect().top-12);
    if(!smooth||Math.abs(end-start)<3||matchMedia('(prefers-reduced-motion: reduce)').matches){
      thread.scrollTop=end;
      return updateJump();
    }
    const began=performance.now();
    let last=start;
    function move(now){
      // A scrollbar drag, keyboard scroll or another navigator takes priority.
      if(Math.abs(thread.scrollTop-last)>1){
        cancelFollow();
        return updateJump();
      }
      const t=Math.max(0,Math.min(1,(now-began)/215));
      thread.scrollTop=start+(end-start)*t*t*(3-2*t);
      last=thread.scrollTop;
      if(t<1)scroll.following=requestAnimationFrame(move);
      else{scroll.following=0;updateJump();}
    }
    scroll.following=requestAnimationFrame(move);
  }
  function answerText(text) {
    return displayLabel(text).replace(/\bminimax(?:-[a-z0-9][a-z0-9._-]*)?\b/gi, '专属模型')
      .replace(/(^|[。！？\n])\s*(?:以上(?:内容|分析|信息|研判|结论)?仅供参考|(?:以上(?:内容|分析|信息|研判|结论)?|本回答|本分析)不构成(?:任何)?投资建议|投资有风险[，、,]\s*入市需谨慎)[。！! ]*(?=\n|$)/g, '$1').trim();
  }
  let expanded = false, reveal = null;
  let views, viewLoad, attempt=0;
  async function loadViews(){
    const suffix=attempt?'&retry='+attempt:'';
    attempt++;
    if(attempt===1) {
      const progress=node('link');
      progress.rel='stylesheet';
      progress.href='/assistant-progress.css?v=b3a816583f72c455';
      document.head.append(progress);
    }
    const style=node('link');
    style.rel='stylesheet';
    style.href='/assistant-views.css?v=824fe7f32ca82c51'+suffix;
    const css=new Promise((resolve,reject)=>{
      style.onload=resolve;
      style.onerror=reject;
      document.head.append(style);
    });
    let timer;
    const timeout=new Promise((_,reject)=>{timer=setTimeout(reject,8000);});
    try {
      [views]=await Promise.race([timeout,Promise.all([import('/assistant-views.js?v=0dfed10351580322'+suffix),css])]);
    } catch(error){
      style.remove();
      throw error;
    } finally {clearTimeout(timer);}
  }
  function prepareViews(){
    // A failed module URL can stay failed for the whole lifetime of a tab.
    return viewLoad??=loadViews().catch(loadViews).catch(()=>{});
  }
  let parkedSelection, composingDraft=false, pendingElapsed;
    const stillMotion=matchMedia('(prefers-reduced-motion: reduce)');
  function finishDock(){
    shade.hidden=dock.hidden=!expanded;
    toggle.hidden=expanded;
    toggle.classList.remove('assistant-revealing');
    const parts=reveal;
    reveal=null;
    parts?.forEach(a=>a.cancel());
  }
  function stopReveal(){
    if(reveal&&(document.hidden||stillMotion.matches))finishDock();
  }
  stillMotion.addEventListener?.('change',stopReveal);
  document.addEventListener('visibilitychange',stopReveal);
  let reading;
  function keepReading(){
    if(!dock.hidden&&!turns.hidden&&turns.lastElementChild)
      reading={row:turns.lastElementChild,top:thread.scrollTop};
  }
  function restoreReading(){
    if(!turns.lastElementChild)thread.scrollTop=0;
    else if(reading?.row===turns.lastElementChild){
      thread.scrollTop=reading.top;
      updateJump();
    }else scroll();
  }
  function display(open,quiet=false) {
    if (expanded === open) return;
    expanded = open;
    if(!open)parkedSelection=null;
    toggle.setAttribute('aria-expanded', String(open));
    shade.hidden=false;
    document.documentElement.classList.toggle('has-research-dock',open);
    const animate=!quiet&&!document.hidden&&!stillMotion.matches&&typeof dock.animate==='function';
    toggle.inert=open;
    toggle.hidden = dock.hidden = false;
    pendingElapsed?.();
    if (open) {
      prepareViews();
      if(!page&&!window.GuanlanQuickReads) import('/quick-reads.js?v=85cbcdff15199c2a').catch(()=>{});
      paintEffort();
      syncPage();
      if (request) close.focus({preventScroll:true});
      else refreshAccount(true).then(() => {
        if (!quiet && expanded && !request && !document.hidden && !dock.contains(document.activeElement)) {
          const focus=matchMedia('(pointer:coarse)').matches?close:input;
          focus.focus({preventScroll:true});
        }
      });
      if(!loading)restoreReading();
    } else {
      keepReading();
      cancelFollow();
      focusedFund = '';
      setHistoryMenu(false);
      toggle.focus({preventScroll:true});
    }
    dock.inert = !open;
    if(!quiet&&open&&!request&&!document.hidden&&!matchMedia('(pointer:coarse)').matches)input.focus({preventScroll:true});
    if (!animate) return finishDock();
    if (reveal) {
      for (const part of reveal) part.reverse();
      return;
    }
    // A dragged launcher can sit above the centre of the conversation.
    // Read geometry once. Only opacity and transforms change while moving.
    const panel=dock.getBoundingClientRect(), key=toggle.getBoundingClientRect();
    const x=(key.x-panel.x+(key.width-panel.width)/2)*.095;
    const y=(key.y-panel.y+(key.height-panel.height)/2)*.072;
    const timing={duration:open?245:180,fill:'both',easing:open?'cubic-bezier(.17,.79,.24,1)':'cubic-bezier(.35,.02,.58,1)'};
    const run=(el,a,b)=>el.animate(open?[a,b]:[b,a],timing);
    const still={opacity:1,transform:'none'};
    toggle.classList.add('assistant-revealing');
    const panelMotion=run(dock,{opacity:0,transform:'translate('+x+'px,'+y+'px)'},still);
    reveal=[panelMotion,run(toggle,still,{opacity:0,transform:'scale(.85)'})];
    if(innerWidth<=620)reveal.push(run(shade,{opacity:0},{opacity:1}));
    panelMotion.onfinish=panelMotion.oncancel=()=>{
      if(reveal?.[0]===panelMotion)finishDock();
    };
  }
  function addTurn(question, insert = article => turns.append(article)) {
    welcome.hidden = true;
    const turn = node('article', 'assistant-turn');
    const message = node('p', 'assistant-message assistant-question', question);
    message.setAttribute('aria-label', '你的问题');
    const progress = node('details', 'assistant-progress');
    const summary = node('summary');
    const stage = node('span', 'assistant-stage', '正在准备');
    stage.setAttribute('role','status');
    const elapsed = node('span', 'assistant-elapsed');
    elapsed.setAttribute('aria-hidden','true');
    summary.append(stage, elapsed);
    const steps = node('ol', 'assistant-steps');
    progress.append(summary, steps);
    const response = node('div', 'assistant-response');
    turn.append(message, progress, response);
    insert(turn);
    return {question, progress, summary, stage, elapsed, steps, response, started:performance.now(),url:location.href};
  }
  function paintSaved(rows, destination = turns) {
    for (const item of rows) {
      const turn = addTurn(item.question, article => destination.append(article));
      if (Array.isArray(item.progress?.steps)) {
        for (const step of item.progress.steps) addStep(turn,step,false);
        setComplete(turn,'分析过程 '+turn.steps.children.length+' 步',
          item.progress.display_ms??item.progress.elapsed_ms,item.progress.local?'local':item.progress.display_ms==null?'saved':'screen');
      } else turn.progress.hidden = true;
      renderAnswer(turn.response,item.answer,item.sources,item.progress?.visuals);
      showSources(turn.response, item.sources, item.progress?.items);
      openRequestedPages(turn,item);
    }
  }
  // Only plain text, emphasis and numbered references. Never interpret HTML
  // or destinations supplied in the prose as markup.
  function renderAnswer(container,answer,sources,view){
    const plain=answerText(answer);
    const message=node('div','assistant-message assistant-answer');
    const report=pageContext()?.report_id;
    const documents=sources?.filter(r=>/^\/reports\/\?id=[a-f0-9]{24}$/.test(r.href))||[];
    const pinned=report&&documents.length===1&&documents[0].href==='/reports/?id='+report;
    function inline(p,paragraph){
      for(const token of paragraph.split(/(\*\*[^*\n]{1,120}\*\*|\[\d{1,2}\]|第\s*\d{1,5}\s*页)/g)){
        const match=pinned&&/^第\s*(\d{1,4})\s*页$/.exec(token);
        const page=match&&Number(match[1]);
        const total=Number(get('pdf-page')?.max||get('report-guide')?.dataset.total);
        if(page>0&&page<=total){
          const jump=node('button','assistant-report-page',token);
          jump.type='button';
          jump.setAttribute('aria-label','在当前研报打开第 '+page+' 页');
          jump.addEventListener('click',()=>{
            if(pageContext()?.report_id!==report)return;
            if(innerWidth<=820)guides().then(g=>g.readPage()).catch(()=>{});
            window.dispatchEvent(new CustomEvent('guanlan:report-page',{detail:{id:report,page}}));
          });
          p.append(jump);
          continue;
        }
        if(token.startsWith('**')&&token.endsWith('**')&&token.length>4){
          p.append(node('strong','',token.slice(2,-2)));
          continue;
        }
        const ref=/^\[(\d{1,2})\]$/.exec(token);
        const cited=ref&&sources?.find(row=>String(row.ref)===ref[1]);
        const href=cited&&referenceHref(cited);
        if(cited?.kind==='web'&&!href)continue;
        if(href){
          const hit=/&page=(\d+)$/.exec(href);
          const link=node('a','assistant-ref',hit?'原文 ↗':token);
          link.href=href;
          if(cited.kind==='web')link.classList.add('assistant-web-ref');
          link.title=displayLabel([cited.label,cited.basis,cited.date].filter(Boolean).join(' '));
          link.setAttribute('aria-label','资料 '+ref[1]+' '+link.title);
          link.target='_blank';link.rel='noopener noreferrer';p.append(link);
        }else p.append(document.createTextNode(token));
      }
    }
    for(const paragraph of plain.split(/\n\s*\n/)){
      const p=node('p');
      inline(p,paragraph);
      message.append(p);
    }
    container.append(message);
    function enhance(){
      if(!views||!container.contains(message))return;
      try {
        views.enhance({message,plain,view,inline,node,choose:q=>{
          if(!request&&!loading&&mode&&turns.lastElementChild?.contains(message))submit(q,undefined,true);
        }});
      // Keep the original text and links when a visual is unavailable.
      } catch {}
    }
    const actions=node('div','assistant-reply-actions');
    if(views)enhance();
    else {
      const retry=node('button','assistant-copy','重新加载图表');
      retry.type='button';
      async function paint(){
        retry.hidden=true;
        await prepareViews();
        if(views){
          retry.remove();
          enhance();
          requestAnimationFrame(updateJump);
        }else retry.hidden=false;
      }
      retry.onclick=()=>{if(!views)viewLoad=null;paint();};
      if(view)actions.append(retry);
      paint();
    }
    if(navigator.clipboard?.writeText){
      const copy=node('button','assistant-copy','复制回答');
      copy.type='button';
      copy.addEventListener('click',async()=>{
        try{await navigator.clipboard.writeText(plain);copy.textContent='已复制';}
        catch{copy.textContent='请选中文字复制';}
        setTimeout(()=>{copy.textContent='复制回答';},1800);
      });
      actions.append(copy);
    }
    if(actions.childElementCount)container.append(actions);
  }
  function showSources(response, sources, items) {
    sources=sources?.filter(s=>s?.kind!=='web'||webHref(s));
    if (!sources?.length && !items?.length) return;
    const section = node('details', 'assistant-sources');
    const unique=new Set((sources||[]).map(r=>r.ref)).size;
    const docs=items?.length||0;
    const online=sources?.filter(s=>webHref(s))||[];
    const caption=online.length?'联网 '+online[0].publisher+(unique>1?'等 '+unique+' 个来源':' '+online[0].basis):
      unique?unique+' 个来源'+(docs?' '+docs+' 份材料':''):'查看引用资料';
    const title=node('summary','',caption);
    title.setAttribute('aria-label','查看所用资料与原文，'+caption);
    section.append(title);
    if (sources?.length) {
      const list = node('ul');
      for (const source of sources) {
        const item = node('li');
        const web=webHref(source);
        const label = '[' + source.ref + '] ' + source.label + (web?'\u00a0↗':source.date?' '+source.date:'');
        const href = referenceHref(source);
        const link = node(href ? 'a' : 'span', '', label);
        if (href) { link.href=href;link.target='_blank';link.rel='noopener noreferrer'; }
        item.append(link);
        if(web){
          item.className='assistant-web-detail';
          item.append(node('small','',[source.category,source.basis,source.date?'条目标注 '+source.date:'日期未标注'].filter(Boolean).join(' ')));
        }
        list.append(item);
      }
      section.append(list);
    }
    if (items?.length) {
      section.append(node('p', 'assistant-source-note', '引用材料'));
      const grid = node('div', 'assistant-source-grid');
      items.forEach((source, index) => {
        const holder = node('div', 'assistant-source-item');
        const card = node('button', 'assistant-source-card');
        card.type = 'button';
        card.setAttribute('aria-label', '放大查看：' + (source.title || '资料'));
        const shot = node('span', 'assistant-shot');
        shot.append(node('span', 'assistant-shot-bar'));
        const body = node('span', 'assistant-shot-body');
        body.append(node('span', 'assistant-shot-kind', (source.kind || '资料') + (source.date ? ' ' + source.date : '')));
        body.append(node('span', 'assistant-shot-title', source.title || ''));
        body.append(node('span', 'assistant-shot-excerpt', (source.excerpt || source.meta || '').slice(0, 86)));
        shot.append(body);
        card.append(shot);
        card.addEventListener('click', () => openSourcePreview(items, index));
        const foot = node('span', 'assistant-card-foot');
        const original = policyHref(source);
        const href = original || sourceHref(source.href);
        const hit=href&&/&page=(\d+)$/.exec(href);
        const link = node(href ? 'a' : 'span', 'assistant-card-link', original?'政策原文 ↗':hit?'打开第 '+hit[1]+' 页':'打开详情');
        if (href) {
          link.href = href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
        }
        foot.append(link, node('span', 'assistant-card-meta', source.meta || ''));
        holder.append(card, foot);
        grid.append(holder);
      });
      section.append(grid);
    }
    response.append(section);
  }
  function openSourcePreview(items, index) {
    const source = items[index];
    if (!source) return;
    let dialog = document.getElementById('assistant-source-preview');
    if (!dialog) {
      dialog = node('dialog', 'assistant-preview');
      dialog.id = 'assistant-source-preview';
      document.body.append(dialog);
    }
    dialog.replaceChildren();
    const head = node('div', 'assistant-preview-head');
    head.append(node('strong', '', (source.kind || '资料') + (source.date ? ' ' + source.date : '')));
    const close = node('button', 'assistant-control', '×');
    close.type = 'button';
    close.setAttribute('aria-label', '关闭预览');
    close.addEventListener('click', () => { if (typeof dialog.close === 'function') dialog.close(); else dialog.hidden = true; });
    head.append(close);
    const body = node('div', 'assistant-preview-body');
    body.append(node('h3', '', source.title || ''));
    if (source.meta) body.append(node('p', 'assistant-preview-meta', source.meta));
    body.append(node('p', '', source.excerpt || (source.kind==='政策'?'具体条款请查原文。':'本条材料暂无摘要，请打开网页详情查看。')));
    const actions = node('div', 'assistant-preview-actions');
    const original = policyHref(source);
    const href = original || sourceHref(source.href);
    if (href) {
      const link = node('a', 'assistant-preview-link', original?'政策原文 ↗':'进入网页详情');
      link.href = href;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      actions.append(link);
    }
    if (/^\/data\/cloud-articles\/[a-f0-9]{64}\.json$/.test(source.ref_href || '')) {
      const raw = node('a', 'assistant-preview-link', '查看原文数据');
      raw.href = source.ref_href;
      raw.target = '_blank';
      raw.rel = 'noopener noreferrer';
      actions.append(raw);
    }
    dialog.append(head, body, actions);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }
  // Hint only when the user actually needs a guide. The guide owns loading and errors.
  let guideHint;
  const guides=()=>{
    if(!guideHint){
      guideHint=document.createElement('link');
      guideHint.rel='preload';
      guideHint.as='style';
      guideHint.href='/assistant-guide.css?v=c0f18d43b05f1d5a';
      document.head.append(guideHint);
    }
    return import('/assistant-guide.js?v=5654a83d2b952e8d');
  };
  let incoming;
  const guideSession={
    read:()=>mode==='guest'&&!privatePage?guestTurns:null,
    open(rows){
      thread.dataset.resuming='';
      incoming=rows;
      if(expanded)refreshAccount();
      else display(true,true);
    }
  };
  function openRequestedPages(turn,event,fresh=false){
    if(event.progress?.guide)guides().then(g=>g.attach(turn,event,sourceHref,guideSession,()=>fresh&&expanded&&
      turns.lastElementChild?.contains(turn.response)&&location.href===turn.url&&!composingDraft&&!input.value,cancelFollow)).catch(()=>{});
  }
  function resumeGuide(){
    try{
      const raw=sessionStorage.getItem('guanlan.guide');
      if(raw){
        sessionStorage.removeItem('guanlan.guide');
        // The previous page already had an open conversation. Do not flash
        // the launcher or replay its clip-path while the reader is mounting.
        const revealToggle=()=>{if(!expanded)toggle.hidden=false;};
        if(!expanded)toggle.hidden=true;
        const fallback=setTimeout(revealToggle,1200);
        guides().then(g=>g.resume(sourceHref,guideSession,raw)).catch(()=>{}).finally(()=>{
          clearTimeout(fallback);revealToggle();
        });
      }
    }catch{}
  }
  resumeGuide();
  window.addEventListener('pageshow',event=>{if(event.persisted)resumeGuide();});
  function addStep(turn,event,working=true) {
    turn.steps.lastElementChild?.classList.remove('working');
    const row = node('li',working?'working':'',event.label);
    if(working&&turn.firstEvent!=null){
      const t=node('span','assistant-at',elapsedLabel(performance.now()-turn.started));
      t.title='提问至收到这一步';
      row.append(t);
    }
    if (event.detail) row.append(node('small','',event.detail));
    turn.steps.append(row);
  }
  function elapsedLabel(amount) {
    const seconds=Math.max(0,amount)/1000;
    return seconds<60?seconds.toFixed(1)+' 秒':Math.floor(seconds/60)+' 分 '+Math.floor(seconds%60)+' 秒';
  }
  function setComplete(turn, label, elapsed, clock='screen') {
    turn.steps.lastElementChild?.classList.remove('working');
    turn.progress.classList.remove('is-working');
    const duration=Math.max(0,Number.isFinite(elapsed)?elapsed:performance.now()-turn.started);
    const measured=duration<100?'不到 0.1 秒':elapsedLabel(duration);
    turn.summary.textContent=label+' '+(clock==='saved'?'处理用时 ':clock==='local'?'本页查得 用时 ':'用时 ')+measured;
    turn.progress.open=false;
    turn.readout?.remove();
  }
  // Transient public materials from the server, never a partial answer or a
  // history entry. Ignore unsupported destinations and repeated events.
  function showEvidence(turn,items){
    if(turn.preview||!Array.isArray(items))return;
    const panel=node('aside','assistant-local-preview assistant-evidence');
    panel.setAttribute('aria-label','已查到的站内资料');
    const catalogs={'公告':'/#news-announcements','快讯':'/#news','政策':'/#news-policy'};
    const text=(s,n)=>typeof s==='string'&&s.trim()&&s.length<=n&&!/[<>\x00-\x1f\u202a-\u202e]/.test(s);
    for(const row of items.slice(0,3)){
      if(row?.kind==='web'){
        const href=webHref(row);
        if(!href||!text(row.publisher,40)||!text(row.title,140))continue;
        turn.online=true;
        panel.setAttribute('aria-label','已查到的公开资料');
        const line=node('div'),link=node('a','',row.publisher+' '+row.basis+' ↗');
        link.href=href;link.target='_blank';link.rel='noopener noreferrer';
        const quote=text(row.quote,110)&&row.basis==='页面正文'&&['政务','市场机构'].includes(row.category);
        link.title=row.title;
        line.append(link,node('p','',quote?'“'+row.quote+'”':row.title));panel.append(line);
        continue;
      }
      if(!text(row?.title,140)||!text(row.href,96)||!text(row.date,10)||!/^\d{4}-\d{2}-\d{2}$/.test(row.date))continue;
      const {kind,title,date}=row,href=sourceHref(row.href);
      if(!href)continue;
      const page=href.match(/&page=(\d+)$/)?.[1];
      const notice=kind==='公告'&&href.startsWith('/?announcement=')&&href.endsWith('&day='+date+'#news-announcements');
      const story=kind==='快讯'&&href.startsWith('/?story=')&&href.endsWith('&day='+date+'#news');
      if(kind==='研报'){
        if(!href.startsWith('/reports/?id=')||Number(page||0)!==(row.page??0))continue;
      }else if(kind==='行情'){
        if(!/^\/(?:sector|asset)\/\?/.test(href))continue;
      }else if(!notice&&!story&&catalogs[kind]!==href)continue;
      const quote=page&&text(row.quote,100)?row.quote:'';
      const label=kind+(catalogs[kind]?'标题':'')+' '+date+(page?' 第 '+page+' 页':'');
      const line=node('div'),link=node('a','',label+' ↗');
      link.href=href;link.target='_blank';link.rel='noopener noreferrer';
      link.title=title;
      link.setAttribute('aria-label',label+' '+title+(notice?'，定位公告':story?'，定位快讯':catalogs[kind]?'，打开目录':''));
      line.append(link,node('p','',quote?'“'+quote+'”':title));
      panel.append(line);
    }
    if(!panel.childElementCount)return;
    turn.readout?.remove();
    turn.readout=undefined;
    turn.preview=panel;
    turn.progress.after(panel);
    turn.evidenceMs=Math.round(performance.now()-turn.started);
    turn.progress.dataset.evidenceMs=String(turn.evidenceMs);
    requestAnimationFrame(updateJump);
  }
  function finishAnswer(turn,event) {
    const total=Math.round(performance.now()-turn.started);
    const local=event.progress?.local===true;
    const service=event.progress?.elapsed_ms;
    if(event.progress)event.progress.display_ms=total;
    turn.progress.dataset.displayMs=String(total);
    if(Number.isFinite(service)&&!local){
      turn.progress.dataset.serviceMs=String(service);
      const explanation=['服务端处理 '+elapsedLabel(service)];
      if(Number.isFinite(turn.evidenceMs))explanation.unshift((turn.online?'公开资料 ':'站内资料 ')+elapsedLabel(turn.evidenceMs));
      if(Number.isFinite(turn.firstEvent))explanation.unshift('首条响应 '+elapsedLabel(turn.firstEvent));
      turn.progress.append(node('p','assistant-duration',explanation.join(' ')));
    }
    setComplete(turn,'分析过程 '+turn.steps.children.length+' 步',total,local?'local':'screen');
  }
  function update(turn, event) {
    if(event.type==='evidence')return showEvidence(turn,event.items);
    const follow = turn.evidenceMs==null && (scroll.following || thread.scrollHeight - thread.scrollTop - thread.clientHeight < 52);
    if (event.type === 'step') {
      addStep(turn,event);
      let label=event.label;
      const detail=typeof event.detail==='string'?event.detail.trim():'';
      if(label==='已读取'&&detail){
        turn.checked??=new Set();
        turn.checked.add(detail);
        if(turn.checked.size>1)label+=' '+turn.checked.size+' 组资料';
      }
      turn.stage.textContent='';
      turn.stage.append(node('span','',label));
      if(detail)turn.stage.append(node('small','',detail));
      // Only the latest public steps appear in the compact view. The full
      // list stays available in the disclosure, including repeated calls.
      turn.readout?.remove();
      turn.readout=node('span','assistant-progress-note assistant-sr');
      turn.readout.setAttribute('aria-hidden','true');
      const recent=turn.recent??=[];
      let i=turn.steps.children.length-recent.length;
      for(const text of recent){
        const step=node('span','',text);
        step.dataset.seq=i++;
        turn.readout.append(step);
      }
      turn.summary.append(turn.readout);
      recent.push(detail?event.label+' '+detail:event.label);
      if(recent.length>2)recent.shift();
    } else if (event.type === 'answer') {
      turn.readout?.remove();
      turn.preview?.remove();
      renderAnswer(turn.response,event.answer,event.sources,event.progress?.visuals);
      showSources(turn.response, event.sources, event.items);
      finishAnswer(turn,event);
      openRequestedPages(turn,event,true);
    } else if (event.type === 'error') {
      turn.preview?.remove();
      setComplete(turn, '分析未完成');
      turn.response.append(node('p', 'assistant-message assistant-error', event.message));
      const reload=node('button','assistant-copy','重新编辑问题');
      reload.type='button';reload.addEventListener('click',()=>draft(turn.question));turn.response.append(reload);
    }
    // Land on the first line of a long answer in a single motion.
    if(follow)scroll(true,event.type==='answer'?turn.response:null);
    if(event.type==='answer'||event.type==='error')requestAnimationFrame(updateJump);
  }
  async function receive(response, handle) {
    if (!response.ok || !response.body) {
      if (response.status === 429) throw new Error('助手正忙，请稍后再发。');
      throw new Error('研究助手暂时无法连接，请稍后再试。');
    }
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let buffer = '', finished = false;
    const line = text => {
      if (finished||!text.trim()) return;
      const event = JSON.parse(text);
      handle(event);
      if (['answer', 'summary', 'error'].includes(event.type)) finished = true;
    };
    try {
      for (;;) {
        const {value, done} = await reader.read();
        buffer += decoder.decode(value, {stream: !done});
        const lines = buffer.split('\n');
        buffer = lines.pop();
        lines.forEach(line);
        // A terminal NDJSON event is authoritative. Do not hold the next
        // question hostage to a delayed HTTP/2 stream close.
        if(finished)break;
        if (done) { line(buffer); break; }
      }
    } finally {
      reader.releaseLock();
    }
    if (!finished) throw new Error('连接提前结束，请重试这次提问。');
  }

  function setHistoryMenu(open) {
    historyMenu.hidden = !open;
    historyToggle.setAttribute('aria-expanded', String(open));
    if (open) historySelect.focus();
  }
  function storedId(id) {
    try {
      if (id === undefined) return sessionStorage.getItem(storageKey);
      if (id) sessionStorage.setItem(storageKey, id);
      else sessionStorage.removeItem(storageKey);
    } catch {}
    return null;
  }
  async function getJSON(path, signal=AbortSignal.timeout(20000)) {
    const response = await fetch(api + path, {cache:'no-store', credentials:'same-origin',priority:'high',signal});
    if (!response.ok) throw new Error('读取历史失败');
    return response.json();
  }
  async function sessionIndex(allowGuest,resumeGuest) {
    const site=(allowGuest||resumeGuest)&&window.GuanlanFavorites;
    const anonymous={mode:'guest',items:[]};
    if(allowGuest&&site?.confirmedGuest?.())return anonymous;
    const pending=site?.pendingGuest?.();
    if(!pending)return getJSON('conversations');
    // A tab coming back already issued a fresh session check. Give it a
    // short head start. A previous tab's cached identity cannot unlock Send.
    if(resumeGuest){
      let delay;
      try {
        const verified=await Promise.race([pending,new Promise(resolve=>{delay=setTimeout(resolve,180,false);})]);
        if(verified&&site.confirmedGuest())return anonymous;
      } finally { clearTimeout(delay); }
    }
    // Both requests can be in flight on first open. A verified anonymous
    // receipt can finish the guest path. Only the history API may open an account.
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),20000);
    const history=getJSON('conversations',controller.signal);
    try {
      const result=await Promise.race([history,pending.then(ok=>ok&&site.confirmedGuest()?anonymous:history)]);
      if(result===anonymous)controller.abort();
      return result;
    } finally { clearTimeout(timer); }
  }
  function listHistory(items) {
    historySelect.replaceChildren(new Option('选择一段对话', ''));
    for (const item of items) historySelect.add(new Option(item.title, item.id));
    historySelect.value = current || '';
  }
  function clearView() {
    cancelFollow();
    latest.hidden=true;
    compression?.abort();
    compression=undefined;
    retrySummaryAt=0;
    count = summarized = 0;
    before = current = null;
    turns.replaceChildren();
    reading=null;
    thread.scrollTop=0;
    welcome.hidden = false;
    historySelect.value = '';
  }
  async function showConversation(id) {
    const stored = await getJSON('conversations/' + id);
    clearView();
    current = stored.id;
    count = stored.count;
    summarized = stored.summarized;
    before = stored.before;
    paintSaved(stored.turns);
    storedId(current);
    historySelect.value = current;
    scroll();
  }
  async function refreshAccount(onOpen=false) {
    if (loading || request) return;
    // Skip only an immediate repeat of an empty guest panel in this tab.
    if(onOpen&&mode==='guest'&&!incoming&&!turns.lastElementChild&&performance.now()<guestUntil)return;
    const oldMode = mode;
    const oldViewer = viewer;
    checkingIdentity = true;
    loading = true;
    if(!onOpen)keepReading();
    turns.hidden = true;
    older.hidden = true;
    notice = '';
    sync();
    try {
      const result=await sessionIndex(onOpen&&oldMode!=='account',!onOpen&&oldMode==='guest');
      if(!['guest','account'].includes(result?.mode)||!Array.isArray(result.items))throw Error('会话状态不可用');
      mode = result.mode;
      guestUntil=mode==='guest'&&!document.hidden?performance.now()+8000:0;
      viewer = result.viewer;
      if (mode === 'guest') {
        if (oldMode !== 'guest'||incoming) {
          if(incoming){
            guestTurns.splice(0,guestTurns.length,...incoming);
            guestThrough=0;guestSummary='';
          }
          clearView();
          count = guestTurns.length;
          summarized = guestThrough;
          paintSaved(guestTurns);
          scroll();
        }
      } else {
        const id = current || storedId();
        const item = result.items.find(row => row.id === id);
        if (oldMode !== 'account' || oldViewer !== viewer || (id && !item)) clearView();
        if (item && (current !== id || count !== item.turn_count)) await showConversation(id);
        listHistory(result.items);
      }
    } catch {
      if (mode === 'account') clearView();
      mode = null;
      viewer = null;
      notice = '未能确认会话，已保留输入。';
    } finally {
      checkingIdentity = false;
      loading = false;
      turns.hidden = false;
      delete thread.dataset.resuming;
      if(incoming!==undefined)scroll();
      else if(expanded)restoreReading();
      sync();
    }
    const resumed=incoming;
    if(mode)incoming=undefined;
    if(!resumed)compressHistory();
  }
  function post(path, body, signal) {
    return fetch(api + path, {
      method:'POST', headers:{'Content-Type':'application/json','X-Guanlan-Views':views?'1':'pending'}, body:JSON.stringify(body),
      signal, credentials:'same-origin',priority:path==='chat'?'high':'low',
    });
  }
  let guestThrough = 0;
  function guestContext() {
    const start = Math.max(0, guestTurns.length - 6, Math.min(guestThrough, guestTurns.length - 2));
    return {lookup_prefix:guestTurns.slice(Math.max(0,start-4),start).map(r=>r.question.length<=160?r.question:''),
      conversation_summary:guestSummary, history:guestTurns.slice(start).flatMap(row => [
      {role:'user', text:row.question}, {role:'assistant', text:row.answer},
    ])};
  }
  async function compressHistory() {
    if (loading || request || compression || !mode || count - summarized < batchSize || Date.now()<retrySummaryAt) return;
    // Compression is a checkpoint on an existing prefix. Answers and navigation
    // remain available. A stale response must never modify another conversation.
    const controller = new AbortController();
    const owner=viewer, id=current, session=mode;
    compression = controller;
    const active=()=>compression===controller && mode===session && owner===viewer && id===current;
    try {
      while (active() && !request && !loading && count - summarized >= batchSize) {
        const from = summarized;
        const body = mode === 'account' ? {save_history:true, viewer, conversation_id:current} :
          {previous_summary:guestSummary,turns:guestTurns.slice(from,from+batchSize).map(({question,answer})=>({question,answer}))};
        const response = await post('compress', body,controller.signal);
        await receive(response, event => {
          if (!active()) return;
          if (event.type === 'error') throw new Error(event.message);
          if (event.type !== 'summary') return;
          if (mode === 'account') summarized = Math.max(summarized,event.summarized);
          else {
            guestSummary = event.summary;
            summarized = guestThrough = from + batchSize;
          }
        });
        if (active() && summarized <= from) throw new Error('摘要未更新');
      }
    } catch {
      if (active()) retrySummaryAt=Date.now()+60000;
    } finally {
      if (compression===controller) {
        compression=undefined;
        sync();
      }
    }
  }

  async function submit(question, skill, keepDraft=false) {
    question = question.trim();
    if (!question || !mode || request || loading) return;
    const started=performance.now();
    const controller = new AbortController();
    request = controller;
    notice = '';
    const turn = addTurn(question);
    turn.started=started;
    turn.stage.textContent='正在连接研究助手';
    turn.progress.classList.add('is-working');
    let timer;
    function elapsed(){
      clearTimeout(timer);
      if(document.hidden||!expanded)return;
      const seconds=Math.floor((performance.now()-started)/1000);
      turn.elapsed.textContent=seconds+' 秒';
      if(seconds>=3&&!turn.steps.children.length){
        const stage=turn.preview?'等待服务器核对并保存':'等待服务器响应';
        if(turn.stage.textContent!==stage)turn.stage.textContent=stage;
      }
      timer=setTimeout(elapsed,seconds<10?1000:5000);
    }
    pendingElapsed=elapsed;
    document.addEventListener('visibilitychange',elapsed);
    elapsed();
    scroll(true);
    if(!keepDraft)input.value = '';
    sync();
    try {
      const context = mode === 'account' ? {save_history:true, viewer, conversation_id:current || null} : guestContext();
      const answer_effort=selectedEffort==='auto'?undefined:selectedEffort;
      const page_context=syncPage();
      const web_mode=privatePage?'off':searchMode.value;
      if(web_mode==='on')restoreSearch();
      let shortcut;
      // use the regular query
      try { if(!skill&&web_mode!=='on')shortcut=window.GuanlanQuickReads?.read(question,page_context); }catch{}
      if(shortcut&&mode==='guest'){
        for(const step of shortcut.progress.steps)update(turn,{type:'step',...step});
        update(turn,shortcut);
        guestTurns.push({question,answer:shortcut.answer,sources:shortcut.sources,progress:shortcut.progress});
        count=guestTurns.length;
        return;
      }
      if(shortcut&&mode==='account'){
        // The displayed readout is temporary. Only the authenticated server
        // may confirm the answer, update the history, and return references.
        turn.preview=node('aside','assistant-local-preview');
        turn.preview.append(node('span','','本页已公布数据 正在核对'),
          node('p','',shortcut.answer.replace(/\s*\[1\]$/,'')));
        turn.progress.after(turn.preview);
        scroll(true);
      }
      const response = await post('chat', {question,skill,page_context,answer_effort,web_mode,...context},controller.signal);
      if (response.status === 401) throw new Error('登录已过期，请重新登录后继续这段对话。');
      if (response.status === 409) throw new Error('当前登录账号已切换，请收起后重新打开助手。');
      await receive(response, event => {
        turn.firstEvent??=performance.now()-started;
        update(turn, event);
        if (event.type === 'answer') {
          if (mode === 'account' && event.conversation) {
            ({id:current, count} = event.conversation);
            summarized=Math.max(summarized,event.conversation.summarized||0);
            storedId(current);
          } else if (mode === 'guest') {
            guestTurns.push({question,answer:event.answer,sources:event.sources,progress:event.progress});
            count = guestTurns.length;
          }
        }
        if (event.type === 'error' && !input.value.trim()) input.value = question;
      });
    } catch (error) {
      const message = controller.signal.aborted ? '已停止等待。' :
        error instanceof SyntaxError || error instanceof TypeError ? '连接中断，请重试这次提问。' : error.message;
      update(turn, {type: 'error', message});
      if(!input.value.trim())input.value=question;
    } finally {
      pendingElapsed=undefined;
      document.removeEventListener('visibilitychange',elapsed);
      clearTimeout(timer);
      request = undefined;
      sync();
      if (!document.hidden && !dock.hidden && (document.activeElement === stop || document.activeElement === document.body)) (input.value ? input : thread).focus({preventScroll:true});
      compressHistory();
    }
  }

  let drag,moved;
  const lift=y=>toggle.style.setProperty('--lift',Math.max(0,Math.min(100,y/innerHeight*100))+'%');
  const bottom=()=>innerHeight-toggle.getBoundingClientRect().bottom;
  toggle.onpointerdown=e=>{
    if(e.button||!e.isPrimary)return;
    toggle.setPointerCapture(e.pointerId);
    moved=false;
    drag={id:e.pointerId,y:e.clientY,start:bottom()};
  };
  toggle.onpointermove=e=>{
    if(drag?.id!==e.pointerId)return;
    const delta=drag.y-e.clientY;
    if(moved||Math.abs(delta)>6){moved=true;lift(drag.start+delta);}
  };
  toggle.onlostpointercapture=()=>{drag=null;};
  toggle.onkeydown=e=>{
    const n={ArrowUp:60,ArrowDown:-60,Home:innerHeight,End:-innerHeight}[e.key];
    if(n){e.preventDefault();lift(bottom()+n);}
  };
  toggle.addEventListener('click',e=>{if(!e.detail||!moved)display(true);});
  close.addEventListener('click', () => display(false));
  dock.addEventListener('keydown', event => { if (event.key === 'Escape') display(false); });
  newChat.addEventListener('click', () => {
    if (request || loading) return;
    const guest = mode === 'guest';
    if (guest) {
      guestTurns.length = 0;
      guestSummary = '';
      guestThrough = 0;
    }
    clearView();
    if (!guest) storedId(null);
    setHistoryMenu(false);
    restoreSearch();
    notice = '';
    input.value = '';
    delete input.dataset.suggested;
    sync();
    input.focus();
  });
  reconnect.addEventListener('click', () => {
    if(!mode&&!loading&&!request){
      input.focus({preventScroll:true});
      refreshAccount(true);
    }
  });
  historyToggle.addEventListener('click', async () => {
    if (!historyMenu.hidden) return setHistoryMenu(false);
    await refreshAccount();
    if (mode === 'account' && !dock.hidden) setHistoryMenu(true);
  });
  historySelect.addEventListener('change', async () => {
    const id = historySelect.value;
    if (!id || request || loading) return;
    loading = true;
    notice = '';
    sync();
    setHistoryMenu(false);
    try { await showConversation(id); }
    catch { notice = '无法打开这段对话，请重新选择。'; }
    finally { loading = false; sync(); }
    compressHistory();
  });
  older.addEventListener('click', async () => {
    if (!before || !current || loading || request) return;
    const height = thread.scrollHeight, fromTop = thread.scrollTop;
    loading = true;
    sync();
    try {
      const previous = await getJSON('conversations/' + current + '?before=' + before);
      const fragment = document.createDocumentFragment();
      paintSaved(previous.turns, fragment);
      before = previous.before;
      turns.prepend(fragment);
      thread.scrollTop = fromTop + thread.scrollHeight - height;
    } catch { notice = '暂时无法加载更早的对话。'; }
    finally { loading = false; sync(); }
  });
  // WebKit can continue painting a blinking caret without any page timer.
  // Never commit an IME composition or reopen a touch keyboard on resume.
  input.addEventListener('compositionstart',()=>{composingDraft=true;});
  input.addEventListener('compositionend',()=>{composingDraft=false;});
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      guestUntil=0;
      if (expanded && document.activeElement===input && !composingDraft && !matchMedia('(pointer:coarse)').matches) {
        parkedSelection=[input.selectionStart,input.selectionEnd,input.selectionDirection,input.scrollTop];
        input.blur();
      }
      return;
    }
    const selection=parkedSelection;
    parkedSelection=null;
    if(!expanded||dock.hidden||dock.inert)return;
    if(selection&&!input.disabled&&document.activeElement===document.body){
      input.focus({preventScroll:true});
      input.setSelectionRange(selection[0],selection[1],selection[2]);
      input.scrollTop=selection[3];
    }
    refreshAccount();
  });
  stop.addEventListener('click', () => request?.abort());
  input.addEventListener('input', () => {delete input.dataset.suggested;sync();});
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    if(send.disabled)return;
    const skill = input.dataset.suggested;
    delete input.dataset.suggested;
    submit(input.value, skill);
  });
  shade.addEventListener('click',()=>display(false));
  window.addEventListener('guanlan:ask', event=>{
    const question=event.detail?.question;
    if(typeof question!=='string'||question.length>1000)return;
    if(!expanded)display(true);
    if(!input.value.trim()||(typeof event.detail.select==='function'&&/^请解读这条(?:快讯|公告)「.*」，区分已知事实、可能影响和不确定性。$/.test(input.value))){
      if(typeof event.detail.select==='function')event.detail.select();
      draft(question);
    }
    else input.focus({preventScroll:true});
  });
  window.dispatchEvent(new Event('guanlan:assistant-ready'));
  if (page === 'funds' || page === 'otc-funds') {
    const title = get(page === 'funds' ? 'fund-detail-title' : 'otc-detail-title');
    if (title?.closest('dialog')) {
      const ask = node('button', 'assistant-fund-action', '问研究助手');
      ask.type = 'button';
      ask.setAttribute('data-ask-fund', '');
      title.after(ask);
    }
  }
  document.addEventListener('click', event => {
    const dialog=event.target.closest?.('[data-ask-fund]')?.closest('dialog');
    const title=dialog?.querySelector('#fund-detail-title, #otc-detail-title');
    const code=title?.textContent.match(/[0-9]{6}\.(?:SH|SZ|OF)\b/)?.[0];
    if (!code) return;
    focusedFund = code;
    if (dialog.close) dialog.close();
    else dialog.removeAttribute('open');
    if (!request && !input.value.trim()) input.value = '请概括 ' + code + ' 的最新数据，并说明各项数据的日期。';
    display(true);
    syncPage();
    sync();
  });
  // A URL-selected fund may finish loading after the visitor has begun
  // typing. Keep focus and the draft here instead of opening an inert overlay.
  window.addEventListener('guanlan:fund-arrived', event => {
    const code=event.detail?.code;
    const view=pageContext().page;
    if (!expanded || document.documentElement.hasAttribute('data-ag-fund') || !['funds','otc-funds'].includes(view) ||
        !/^[0-9]{6}\.(SH|SZ|OF)$/.test(code) || code.endsWith('.OF')!==(view==='otc-funds')) return;
    event.preventDefault();
    focusedFund=code;
    syncPage();
  });
  document.addEventListener('input',event=>{
    if(focusedFund && ['otc-search','fund-search'].includes(event.target.id)){
      focusedFund='';
      scheduleContext();
    }
  });
  window.addEventListener('radar:navigate', () => {
    focusedFund='';
    syncPage();
  });
  syncPage();
  widget.hidden = false;
  if (page === 'metrics') loadCatalog();
})();
