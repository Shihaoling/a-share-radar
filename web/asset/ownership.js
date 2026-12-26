/* Separate, date-stamped disclosures. Deliberately outside the quote repaint loop. */
(() => {
  'use strict';
  const base = '/data/ownership/';
  const safe = code => /^[A-Za-z0-9][A-Za-z0-9._-]{1,23}$/.test(code) && !code.includes('..');
  const native = new Set(['www.cninfo.com.cn','static.cninfo.com.cn','disc.static.szse.cn','www.szse.cn',
    'www.sse.com.cn','sse.com.cn','star.sse.com.cn','www.bse.cn','bse.cn']);
  const aliases = {'399300.SZ':'000300.SH','399905.SZ':'000905.SH'};
  const amounts = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2});
  const signed = n => n > 0 ? '+' : n < 0 ? '−' : '';
  const tone = n => n>0?'ow-up':n<0?'ow-down':'';
  const fmt = n => Number.isFinite(n) ? amounts.format(n) : '—';
  function unit(n, label='股', direction=false) {
    if (!Number.isFinite(n)) return '暂无';
    const a=Math.abs(n), divisor=a>=1e8?1e8:a>=1e4?1e4:1;
    return (direction?signed(n):n<0?'−':'')+fmt(a/divisor)+(divisor===1e8?' 亿':divisor===1e4?' 万':' ')+label;
  }
  function el(tag,cls,...items) {
    const n=document.createElement(tag);
    if (cls) n.className=cls;
    for (const x of items.flat()) if (x!==null && x!==undefined && x!==false) n.append(x);
    return n;
  }
  const div = (...a) => el('div',...a);
  const small = (...a) => el('small','',...a);
  function btn(cls, text, act) {
    const n=el('button',cls,text);
    n.type='button';
    n.addEventListener('click',act);
    return n;
  }
  function external(text, url, filing=false) {
    try {
      const target = new URL(url);
      if (target.protocol!=='https:' || target.username || target.password ||
          (filing && (!native.has(target.hostname) || !target.pathname.toLowerCase().endsWith('.pdf')))) return null;
      const n=el('a','ow-link',text,' ↗');
      n.target='_blank'; n.rel='noopener noreferrer'; n.href=target.href;
      return n;
    } catch { return null; }
  }
  function fold(summary,...body) {
    return el('details','ow-details',el('summary','',summary),...body);
  }
  function title(text,meta,extra) {
    return div('ow-head',div('',el('h2','',text),small(meta)),extra);
  }
  const text = s => el('p','ow-note',s);
  function number(n, label, info, cls='') {
    return div('ow-stat',small(label),el('strong',cls,n),small(info));
  }
  function factRow(label, value) {
    return div('ow-pair',small(label),el('span','',value));
  }
  function fileLinks(p) {
    const id = p.code.split('.')[0];
    if (p.market==='HK') return [
      p.ths?external('主要股东名册 · 同花顺','https://basic.10jqka.com.cn/HK'+String(Number(id)).padStart(4,'0')+'/holder.html'):null,
      external('香港交易所权益披露','https://di.hkex.com.hk/di/NSSelectCorp.aspx?src=MAIN&lang=ZH'),
      external('主要股东及权益变动','https://emweb.securities.eastmoney.com/PC_HKF10/pages/home/index.html?code='+id+'&color=w&type=web#/MajorShareholder')
    ];
    return [
      p.report ? external('定期报告原文',p.report,true) : external('巨潮资讯检索','https://www.cninfo.com.cn/new/fulltextSearch?keyWord='+id),
      p.alternative ? external('股东排名明细','https://data.eastmoney.com/gdfx/stock/'+id+'.html'):null,
      external('股东增减持','https://data.eastmoney.com/executive/gdzjc/'+id+'.html'),
      p.code.endsWith('.SZ')?external('深交所人员变动','https://www.szse.cn/disclosure/supervision/change/index.html'):null,
      p.code.endsWith('.SH')?external('上交所人员变动','https://www.sse.com.cn/regulation/supervision/change/'):null
    ];
  }
  const sourceName={primary:'股东变动库',em:'东方财富',sz:'深交所',sh:'上交所',di:'港股权益披露汇总',hkex:'香港交易所'};
  function ask(p) {
    const q=p.kind==='stock'?'请分析 '+p.code+' 的前三大股东动向，区分持股变化和实际买卖。':
      '请分析 '+p.code+' 的 ETF 申赎及公募、社保和养老持仓。';
    return btn('ow-more ow-ask','问研究助手 ↗',()=>{
      window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:q}}));
    });
  }
  function activity(e) {
    const currency=e.currency==='HKD'?'港元':'元';
    const trade=e.kind==='trade', daily=trade&&e.daily;
    const period=e.daily?e.end:e.start?e.start+' 至 '+e.end:'截至 '+e.end;
    const label={rename:'更名披露',capital:'股本事项',transfer:'股份划转或转让',reported:'股数变动',rights:'好仓权益变动',
      trade:(daily?'单日':'区间')+(e.change>0?'买入':'卖出')}[e.kind];
    const quantity=Number.isFinite(e.change)?unit(trade?Math.abs(e.change):e.change,'股',!trade):null;
    const row=el('article','ow-event',
      div('ow-eventhead',small(period),el('b',trade?tone(e.change):'',label,quantity?' · '+quantity:'')),
      div('ow-who',el('span','ow-rank',e.rank),el('span','',e.name)),
      Number.isFinite(e.estimated)?div('ow-est',el('strong',tone(e.change),'约 '+unit(e.estimated,currency)),
        small(fmt(Math.abs(e.change))+' 股 × 均价 '+e.price+' '+currency)):null,
      small([e.filed?'申报 '+e.filed:e.notice?'披露 '+e.notice:null, e.method && e.kind!=='rights'?e.method:null,
        e.sources.map(k=>sourceName[k]).filter(Boolean).join('、')].filter(Boolean).join(' · ')));
    if (e.kind==='reported') row.append(small('交易方式待核实，未计作买卖。'));
    if (e.kind==='rename') row.append(small('仅为名称变更，未计入股数变化。'));
    if (e.kind==='transfer') row.append(small('涉及股权转移，未计入二级市场资金。'));
    if (e.links?.length) row.append(div('ow-proof',small('同日相关公告'),e.links.map(x=>external(x.title,x.url,true))));
    if (/^https:\/\/di\.hkex\.com\.hk\/di\/NSForm(?:1|2|3A)\.aspx\?fn=[A-Z]{2}\d{8}[A-Z]\d{5}&lang=ZH$/.test(e.url)) {
      row.append(external('查阅港交所申报表',e.url));
    }
    return row;
  }
  function stockView(p) {
    const hk=p.market==='HK', files=div('ow-links',fileLinks(p));
    const main=div('ow-body');
    if (!p.holders.length) {
      main.append(title('大股东动向',p.name+' · '+p.code),text('尚无可核实的主要股东名册，暂时无法判断持股变化。'),files);
      return main;
    }
    const meta=(p.ths?'主要股东列示持股':hk?'主要股东披露权益':p.ipo?'上市披露 · 总股本口径':'期末总股本口径')+' · '+p.period+(p.notice?'　披露 '+p.notice:'');
    main.append(title('大股东动向',(p.older_register?'较早名册 · ':'')+meta,div('ow-links',p.report?external('查看定期报告',p.report,true):null,ask(p))),
      el('p','ow-story',p.analysis));
    const nav=div('ow-holders'),buttons=[], section=div('ow-events'), feed=div('ow-list');
    let holder='', view='all', size=3, day='';
    const request=new URLSearchParams(location.search);
    const picked=p.events.find(x=>x.kind==='trade'&&x.daily&&x.end===request.get('trade')&&String(x.rank)===request.get('rank'));
    if(picked){day=picked.end;holder=picked.name;view='day';}
    const selected=small('');
    const all=btn('ow-filter','全部',()=>{holder='';day='';view='all';show();});
    const singles=btn('ow-filter','单日买卖',()=>{day='';view='day';show();});
    const spans=btn('ow-filter','区间买卖',()=>{day='';view='range';show();});
    function show(reset=true) {
      if(reset)size=3;
      const rows=p.events.filter(x=>(!holder||x.name===holder)&&(!day||x.end===day)&&
        (view==='all'||(x.kind==='trade'&&x.daily===(view==='day'))));
      selected.textContent=(day?day+' · ':'')+(holder?holder+' · ':'')+rows.length+' 条';
      buttons.forEach((button,i)=>button.setAttribute('aria-pressed',String(holder===p.holders[i].name)));
      [all,singles,spans].forEach((b,i)=>b.setAttribute('aria-pressed',String(view===['all','day','range'][i])));
      feed.replaceChildren(...rows.slice(0,size).map(activity));
      if (!rows.length) feed.append(text(holder && p.holders.find(h=>h.name===holder)?.nominee?
        '名义持股账户不对应单一投资者，无法识别其背后的交易。':
        (view==='all'?'近 120 天未匹配到具名变动披露。':'近 120 天未找到符合该条件的买卖记录。')+'未披露不代表没有交易。'));
      if (rows.length>size) feed.append(btn('ow-more','再看 '+Math.min(rows.length-size,5)+' 条',()=>{size+=5; show(false);}));
    }
    for(const h of p.holders){
      const delta=Number.isFinite(h.delta)?h.delta===0?'持平':unit(h.delta,'股',true):p.previous?'上期未列示或不可比':'暂无可比期';
      const n=btn('ow-person',div('ow-who',el('span','ow-rank',h.rank),el('strong','',h.name)),
        ()=>{holder=holder===h.name?'':h.name;day='';view='all';show();});
      n.setAttribute('aria-label',h.name+'，筛选该股东动向');
      const bar=el('progress','ow-bar');
      bar.max=100;bar.value=Math.min(100,h.pct||0);bar.setAttribute('aria-label','持股占比');
      bar.hidden=!Number.isFinite(h.pct);
      n.append(div('ow-value',el('b','',Number.isFinite(h.pct)?(h.pct<.01?'<0.01':h.pct.toFixed(2))+'%':'—'),
        small(unit(h.shares))),bar,div('ow-delta',small(h.nominee?'名义持股':h.previous_rank?'上期第 '+h.previous_rank+' 名':'较上期'),
        el('span',h.nominee?'':tone(h.delta),delta)));
      buttons.push(n);nav.append(n);
    }
    main.append(nav,div('ow-hint',small(p.previous?'股数对比 '+p.previous:'按期末披露排序'),small('点选股东筛选动向')));
    const details=p.holders.map(h=>div('ow-detail-row',el('strong','',h.rank+'　'+h.name),
      factRow(hk&&!p.ths?'披露权益':p.ipo?'上市持股':'期末持股',(p.ths?'约 ':'')+fmt(h.shares)+' 股'),
      h.previous_shares?factRow('上期股数',fmt(h.previous_shares)+' 股'):null,
      h.direct?factRow('直接持股',fmt(h.direct)+' 股'):null,h.basis?factRow('身份',h.basis):null,
      (h.parts||[]).map(r=>factRow(r.class,fmt(r.shares)+' 股'))));
    main.append(fold('展开持股明细',div('ow-detail',details)));
    const filters=div('ow-filters',all,singles,hk?null:spans);
    section.append(div('ow-head ow-sub',div('',el('h3','','近期披露'),selected),filters),feed);
    show();
    main.append(section);
    if(p.notices.length) main.append(fold('相关公告 · '+p.notices.length,div('ow-proof',p.notices.map(x=>external(x.date+'　'+x.title,x.url,true)))));
    const checked=Object.entries(p.checked||{}).map(([k,d])=>(k==='trades'?'股东变动库':sourceName[k]||k)+' '+d).join(' · ');
    main.append(fold('范围与来源',text(hk?
      '列示最近可核实的主要股东，最多三名。按同名股东汇集不同普通股类别，控制、信托等权益可能重叠。好仓变动按事件日列示，仅明确为实益拥有人买卖时列入单日买卖。':
      '取最近可核实的股东名册前三名。股数变化会受股本、划转等因素影响。仅匹配这些股东的同名记录，名义持股账户不追溯到个人。'),
      p.tie?text('第三位有同股数记录，按原表顺序截取前三名。'):null,
      text('近 120 天按披露日或可得的事件日筛选。仅列公开记录，区间进展可能重叠，不累加。金额按披露均价与变动股数估算。'),
      checked?small('采集核对　'+checked):null,files));
    return main;
  }

  function dailyBars(daily) {
    const rows=daily.slice().reverse();
    const chart=div('ow-chart'), readout=div('ow-readout');
    const tabs=div('ow-filters'), canvas=div('ow-bars');
    const first=rows[0].date,last=rows.at(-1).date;
    const metric=btn('ow-filter','估算净额',()=>draw('estimated'));
    const quantity=btn('ow-filter','份额变化',()=>draw('shares'));
    tabs.append(metric,quantity);
    chart.append(div('ow-head',el('h3','','ETF 每日变化'),tabs),readout,canvas,
      div('ow-hint',small(first),small(last)),small('选中柱形查看当日 · 红色增加，绿色减少'));
    function draw(key){
      const cash=key==='estimated', label=cash?'元':'份';
      metric.setAttribute('aria-pressed',String(cash));
      quantity.setAttribute('aria-pressed',String(!cash));
      const scale=Math.max(1,...rows.map(x=>Math.abs(x[key]||0)));
      function show(row, target) {
        readout.replaceChildren(el('time','',row.date),el('b',tone(row[key]),unit(row[key],label,true)),
          small((cash?'有净值 '+row.priced:'可比 '+row.compared)+' / '+row.eligible+' 只'));
        for(const b of canvas.children) b.setAttribute('aria-pressed',String(b===target));
      }
      const bars=rows.map((row,i)=>{
        const b=btn('ow-column '+(row[key]==null?'ow-missing':tone(row[key])),el('i',''),()=>show(row,b));
        b.firstChild.style.height=(row[key]===0||row[key]==null?0:Math.max(2,Math.abs(row[key])*47/scale))+'%';
        b.setAttribute('aria-label',row.date+' '+unit(row[key],label,true));
        b.addEventListener('pointerenter',e=>{if(e.pointerType!=='touch')show(row,b);});
        b.addEventListener('focus',()=>show(row,b));
        b.addEventListener('keydown',e=>{
          if(!['ArrowRight','ArrowLeft'].includes(e.key))return;
          e.preventDefault();
          bars[i+(e.key==='ArrowRight'?1:-1)]?.focus({preventScroll:true});
        });
        return b;
      });
      canvas.replaceChildren(...bars);
      show(rows.at(-1),bars.at(-1));
    }
    draw(daily.some(x=>x.estimated!=null)?'estimated':'shares');
    return chart;
  }
  function etfs(p) {
    const rows=div('ow-products'), list=div('ow-product-list');
    rows.append(el('h3','','关联 ETF · '+p.daily[0].date),small('按估算净额绝对值排列'),list);
    function show(max) {
      list.replaceChildren();
      for(const item of p.products.slice(0,max)) {
        const a=el('a','ow-product',div('',el('b','',item.name),small(item.code)),
          div('',el('b',tone(item.estimated_net_amount),unit(item.estimated_net_amount,'元',true)),
            small(unit(item.delta_shares,'份',true))));
        a.href='/?code='+encodeURIComponent(item.code)+'#funds';
        list.append(a);
      }
      if(p.products.length>3) list.append(btn('ow-more',max===3?'查看全部 '+p.products.length+' 只':'收起',()=>show(max===3?p.products.length:3)));
    }
    show(3);
    return rows;
  }
  function institutions(data) {
    const foot=div('ow-period');
    if(!data) return null;
    const card=(name,sample)=>{
      if(!sample)return null;
      const n=sample.up+sample.down+sample.flat;
      const grid=number(sample.stocks+' / '+data.size+' 家',name,
        sample.fund_codes!=null?fmt(sample.fund_codes)+' 个基金代码':'披露持仓 '+sample.pairs+' 组');
      if(n) grid.append(div('ow-delta',small('可比 '+n+' 组'),
        el('span','ow-up','增加 '+sample.up),el('span','ow-down','减少 '+sample.down),small('持平 '+sample.flat)));
      return grid;
    };
    foot.append(div('ow-head',el('h3','','成分股持仓覆盖'),small('报告期 '+data.period)),
      div('ow-stats',card('公募基金',data.fund),card('社保基金',data.social),card('基本养老保险基金',data.pension)),
      small('按 '+data.basket_date+' 成分股统计有持仓披露的公司数。'+
        (data.social?.prior?'与 '+data.social.prior+' 比较同一组合、同一股票的期末股数。':'')+'这部分不计为指数申赎。'));
    function company(r){
      const link=el('a','ow-link',r.name+' ↗');
      link.href='/asset/?type=stock&code='+encodeURIComponent(r.code)+'#ownership';
      return link;
    }
    if(data.positions?.length){
      const list=div('ow-position-list'), tabs=div('ow-filters');
      const options=[];
      function show(key='',count=5) {
        const rows=data.positions.filter(x=>!key||x.group===key);
        for(const [button,group] of options)button.setAttribute('aria-pressed',String(key===group));
        list.replaceChildren();
        for(const item of rows.slice(0,count)){
          const n=item.delta;
          const ch=Number.isFinite(n)?n===0?'持平':unit(n,'股',true):'暂无同口径对比';
          list.append(div('ow-position',
            div('',company(item),small(item.holder)),
            div('',el('b','',unit(item.shares)),small(item.table==='shareholders'?'股东名册':'流通股东名册')),
            div('',el('b',tone(n),ch),item.report?external(item.disclosed_on+' 披露',item.report,true):small(item.disclosed_on+' 披露'))));
        }
        if(rows.length>count) list.append(btn('ow-more','再看 '+Math.min(rows.length-count,10)+' 组',()=>show(key,count+10)));
      }
      for(const [key,label] of [['','全部'],['social','社保'],['pension','养老']]){
        if(key&&!data[key]?.pairs)continue;
        const b=btn('ow-filter',label,()=>show(key));
        tabs.append(b);options.push([b,key]);
      }
      show();
      foot.append(fold('社保与养老持仓明细 · '+data.positions.length+' 组',
        div('ow-head ow-sub',small('期末股数与较上期变化 · 按可比股数变化绝对值排列'),tabs),list));
    }
    const funds=data.fund?.leaders;
    if(funds?.length)foot.append(fold('公募持仓覆盖较多的成分股 · '+funds.length+' 家',
      text('按季报披露持仓的公募基金代码数排列，份额类别可能分列。'),
      funds.map(r=>div('ow-pair ow-coverage',company(r),small(fmt(r.count)+' 个基金代码')))));
    return foot;
  }
  function indexView(p, embedded) {
    const root=div('ow-body'),latest=p.daily?.[0];
    if(!embedded) root.append(title('基金与机构动向',p.name+' · '+p.code,ask(p)));
    if(latest) {
      const n=latest.eligible, part=latest.priced<n;
      root.append(div('ow-head ow-date',el('h3','',(embedded?p.name+' · ':'')+'ETF 申赎观察'),small(latest.previous+' → '+latest.date+'　境内上市'),embedded?ask(p):null),
        div('ow-stats',number(unit(latest.estimated,'元',true),part?'估算净额 · 部分样本':'估算申赎净额',
          '净值可用 '+latest.priced+' / '+n+' 只',tone(latest.estimated)),
          number(unit(latest.shares,'份',true),'基金份额变化','份额可比 '+latest.compared+' / '+n+' 只',tone(latest.shares)),
          number(latest.up+' 只增 · '+latest.down+' 只减','产品分布','持平 '+(latest.compared-latest.up-latest.down)+' 只')),
        div('ow-split',dailyBars(p.daily),etfs(p)));
    } else root.append(text(p.tracked?'关联 ETF 暂无相邻交易日可比份额。':'暂无已核实跟踪该指数的境内 ETF。'));
    const q=p.quarter;
    if(q)root.append(div('ow-quarter',el('strong','','季报申赎 · '+q.end),small(q.count+' 只 ETF'),
      el('span','','申购 '+unit(q.subscriptions,'份')),el('span','','赎回 '+unit(q.redemptions,'份'))));
    const inst=institutions(p.institutions);
    if(inst)root.append(inst);
    if(!latest&&!inst&&!q)root.append(text('成分股机构样本暂不可用。'));
    root.append(fold('计算方法与来源',
      text('逐只计算相邻交易日份额差 × 当日单位净值，再加总可用样本，剔除已知及疑似折算。估算净额反映 ETF 份额申赎，不代表指数成分股实际成交或特定机构资金。'),
      text('仅统计跟踪基准代码匹配的境内 ETF，含增强策略。季报申赎为报告期累计值。公募按基金代码计数，不同份额类别可能分列。社保及养老限前十大股东或流通股东的披露样本，可比组要求表格口径及总股本一致。'),
      div('ow-links',external('ETF 份额口径','https://tushare.pro/document/2?doc_id=408'),
        external('拆分与折算','https://fund.eastmoney.com/data/fundchaifen.html'),
        external('成分股权重','https://tushare.pro/document/2?doc_id=96'))));
    return root;
  }

  async function load(name) {
    const res=await fetch(base+name+'.json',{credentials:'omit',cache:'no-cache'});
    if(!res.ok)throw Error('data unavailable');
    const p=await res.json();
    if(p?.schema!==1)throw Error('schema');
    return p;
  }
  const cache=new WeakMap();
  // Only a link explicitly targeting this card may follow layout changes above it.
  // Yield immediately on input, and respect back/forward navigation restoration.
  function anchor(host) {
    if(window.history.state?.reading?.y||!window.ResizeObserver)return;
    const cancel=new AbortController(), options={passive:true,signal:cancel.signal};
    const align=()=>{
      if(host.isConnected&&!host.hidden&&!cancel.signal.aborted)host.scrollIntoView({block:'start',behavior:'instant'});
    };
    const observer=new ResizeObserver(align);
    function stop(){cancel.abort();observer.disconnect();clearTimeout(limit);}
    const limit=setTimeout(stop,4200);
    for(const key of ['pointerdown','touchstart','wheel','keydown','pagehide','hashchange'])window.addEventListener(key,stop,options);
    for(let prev=host.previousElementSibling;prev;prev=prev.previousElementSibling)observer.observe(prev);
    observer.observe(host);
    requestAnimationFrame(align);
  }
  async function mount(host,kind,id,embedded=false) {
    const code=aliases[id]||id;
    if(!safe(code)||!['stock','index'].includes(kind))return;
    const key={kind,code};
    cache.set(host,key);
    host.classList.add('ow');
    host.hidden=false;
    host.setAttribute('aria-busy','true');
    host.replaceChildren(text('正在读取披露资料…'));
    try {
      const p=await load(kind+'/'+code);
      if(cache.get(host)!==key)return;
      if(p.code!==code||p.kind!==kind)throw Error('symbol mismatch');
      host.dataset.code=code;
      host.replaceChildren(kind==='stock'?stockView(p):indexView(p,embedded));
      window.dispatchEvent(new CustomEvent('guanlan:context-change'));
    } catch {
      if(cache.get(host)===key)host.replaceChildren(div('ow-head',text(kind==='stock'?'股东披露暂不可用':'基金与机构数据暂不可用'),
        btn('ow-more','重新读取',()=>mount(host,kind,id,embedded))));
    } finally {
      if(cache.get(host)===key)host.removeAttribute('aria-busy');
    }
  }
  function explorer(host) {
    const picker=el('select','ow-pick');
    picker.setAttribute('aria-label','选择观察指数');
    const search=el('input','ow-search');
    search.type='search';search.maxLength=36;search.autocomplete='off';
    search.placeholder='筛选指数名称或代码';search.setAttribute('aria-label',search.placeholder);
    const hits=small('');
    hits.setAttribute('aria-live','polite');
    const target=div('ow-embed');
    const head=el('summary','ow-head',el('h2','','基金与机构动向'),small('查看关联 ETF 与成分股持仓'));
    const sheet=el('details','ow panel ow-explorer',head,div('ow-controls',el('label','','观察指数',picker),search,hits),target);
    host.replaceChildren(sheet);
    let ready=false, selection=null, catalog, job, composing=false;
    const query=new URLSearchParams(location.search).get('benchmark');
    const show=()=>{
      if(!picker.value)return;
      selection=picker.value;
      return mount(target,'index',selection,true);
    };
    const normal=s=>s.normalize('NFKC').toUpperCase().replace(/\s+/g,'');
    function filter(){
      if(!ready||composing)return;
      const key=normal(search.value);
      const rows=catalog.indices.filter(([k,n])=>normal(k).includes(key)||normal(n).includes(key));
      if(key) {
        const score=([k,n])=>[normal(n),normal(k),k.split('.')[0]].includes(key)?0:normal(n).startsWith(key)?1:2;
        rows.sort((a,b)=>score(a)-score(b));
      }
      const options=rows.map(([k,name,n])=>{
        const o=el('option','',name+' · '+k+(n?'　'+n+' 只 ETF':''));
        o.value=k;return o;
      });
      if(!rows.some(([code])=>code===selection)){
        const h=el('option','',rows.length?'请选择匹配的指数':'无匹配指数');
        h.value='';h.disabled=true;options.unshift(h);
      }
      picker.replaceChildren(...options);
      picker.value=rows.some(([code])=>code===selection)?selection:'';
      hits.textContent=key?rows.length+' 项'+(rows.length?' · 回车查看首项':''):'';
    }
    search.addEventListener('compositionstart',()=>{composing=true;});
    search.addEventListener('compositionend',()=>{composing=false;filter();});
    search.addEventListener('input',filter);
    search.addEventListener('keydown',e=>{
      if(composing||e.isComposing||e.keyCode===229||e.key!=='Enter')return;
      e.preventDefault();
      const first=picker.querySelector('option:not(:disabled)');
      if(first&&normal(search.value)){picker.value=first.value;show();}
    });
    picker.addEventListener('change',show);
    async function open(code) {
      selection=code||selection||'930050.CSI';
      sheet.open=true;
      if(!ready){
        try{
          job=job||load('catalog');
          catalog=await job;
          ready=true;
        }catch{
          job=null;target.replaceChildren(text('指数目录暂不可用'),btn('ow-more','重试',()=>open()));return;
        }
      }
      selection=catalog.aliases?.[selection]||selection;
      search.value='';filter();
      if(!picker.value){target.replaceChildren(text('此指数暂无已核实样本。'));return;}
      if(cache.get(target)?.code!==picker.value)await show();
    }
    sheet.addEventListener('toggle',()=>{if(sheet.open&&!ready&&!job)open();});
    if(query&&safe(query))open(query).then(()=>anchor(sheet));
    return {focus(code){open(code);sheet.scrollIntoView({block:'start'});},
      selected(){return sheet.open?target.dataset.code:null;}};
  }
  async function directory(target,selection) {
    const data=await load('activity');
    if(!Array.isArray(data.items))throw Error('missing trade list');
    const date=el('select','ow-pick');
    date.setAttribute('aria-label','按股东交易日筛选');
    const list=div('ow-directory-feed'),filters=div('ow-filters'),count=small('');
    count.setAttribute('aria-live','polite');
    const buttons=[];
    let records=[], limit=5;
    const days=[...new Set(data.items.map(x=>x.date))];
    date.replaceChildren(...['',...days].map(day=>{
      const option=el('option','',day||'全部交易日');option.value=day;return option;
    }));
    if(days.includes(selection.day))date.value=selection.day;
    function show(reset=true){
      const side=selection.side;
      if(reset)limit=5;
      const rows=records.filter(x=>(!date.value||x.date===date.value)&&(!side||Math.sign(x.change)===side));
      buttons.forEach(([sign,b])=>b.setAttribute('aria-pressed',String(sign===side)));
      count.textContent=new Set(rows.map(row=>row.code)).size+' 只股票 · '+rows.length+' 条';
      list.replaceChildren();
      for(const row of rows.slice(0,limit)){
        const detail=row.filed?'披露 '+row.filed:'按事件日';
        const action=row.change>0?'买入':'卖出';
        const cash=row.estimated?'约 '+unit(row.estimated,row.currency==='HKD'?'港元':'元'):'金额未核实';
        const link=el('a','ow-activity',
          div('',el('b','',row.company+' ↗'),small(row.date)),
          div('',el('span','',row.holder),small(row.period+' 名册 · 第 '+row.rank+' 名')),
          div('',el('b',tone(row.change),action+' '+unit(Math.abs(row.change))),small(cash)));
        link.href='/asset/?type=stock&code='+encodeURIComponent(row.code)+'&trade='+encodeURIComponent(row.date)+
          '&rank='+encodeURIComponent(row.rank)+'#ownership';
        link.title=row.company+' · '+detail+' · 查看该笔披露及股东名册';
        list.append(link);
      }
      if(!rows.length)list.append(text('筛选范围内没有可核实的单日买卖，未披露不代表没有交易。'));
      if(rows.length>limit)list.append(btn('ow-more','再看 '+Math.min(rows.length-limit,10)+' 条',()=>{limit+=10;show(false);}));
    }
    for(const [sign,label] of [[0,'全部'],[1,'买入'],[-1,'卖出']]){
      const b=btn('ow-filter',label,()=>{selection.side=sign;show();});filters.append(b);buttons.push([sign,b]);
    }
    date.addEventListener('change',()=>{selection.day=date.value;show();});
    target.replaceChildren(div('ow-head ow-sub',date,filters,count),list,
      small('截至 '+data.through+' 近 120 天 · 按交易日排列。仅列最近名册前三名的已披露单日买卖，金额按披露均价估算。'));
    return (market,allowed)=>{
      records=data.items.filter(x=>safe(x.code)&&x.code.endsWith('.HK')===(market==='HK')&&(!allowed||allowed.has(x.code)));
      show();
    };
  }
  window.GuanlanOwnership={mount,explorer,directory};
  const host=document.getElementById('ownership');
  if(host){
    const params=new URLSearchParams(location.search);
    const kind=params.get('type'),code=params.get('code')?.toUpperCase()||'';
    if((kind==='index'&&/^\d{6}\.(SH|SZ)$/.test(code))||
        (kind==='stock'&&/^(?:\d{6}\.(?:SH|SZ|BJ)|\d{5}\.HK)$/.test(code))){
      const jump=document.getElementById('ownership-link');
      if(jump){jump.textContent=kind==='stock'?'大股东动向 ↓':'基金与机构动向 ↓';jump.hidden=false;}
      mount(host,kind,code);
      if(location.hash==='#ownership')anchor(host);
    }
  }
})();
