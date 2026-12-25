/* Loaded on explicit expansion. A changing market feed cannot stand in for an archived reading. */
(() => {
  'use strict';
  const pending = new WeakMap();
  const opened = new Map();
  const number = Number.isFinite;
  const dated = d => typeof d==='string' && /^\d{4}-\d{2}-\d{2}$/.test(d);
  const items = rows => Array.isArray(rows) ? rows.filter(r=>r&&typeof r==='object') : [];
  const fmt = (v,n=2) => v.toLocaleString('zh-CN',{maximumFractionDigits:n});
  const signed = (v,n=2) => (v>0?'+':'')+fmt(v,n);
  const money = (v,showSign=true) => {
    const render=showSign?signed:fmt;
    return Math.abs(v)>=1e12?render(v/1e12,3)+' 万亿元':Math.abs(v)>=1e8?render(v/1e8,3)+' 亿元':render(v)+' 元';
  };
  const indexCode = /^(?:sh000(?:001|300|688|905)|sz39900[16]|HSI|HKTECH|HKAH|DJI|IXIC|SPX)$/;
  const indexURL = id => indexCode.test(id)?'/?index='+id+'#overview':null;
  const matches = (r,item) => r && r.trade_date===(item.date||item.trade_date) &&
    r.summary===(item.date?item.text:item.summary) && (item.date||r.as_of===item.as_of) &&
    Array.isArray(r.signals) && Array.isArray(r.indices) && Array.isArray(r.industries);

  // The small inline opening cards deliberately exclude receipts. Fetch only on demand.
  function publication(packet,file,read) {
    if(!pending.has(packet)){
      const load=read('./data/'+file+'.json',{cache:'no-cache'},8000).then(response=>{
        if(!response.ok)throw Error('unavailable');
        return response.json();
      }).catch(error=>{pending.delete(packet);throw error;});
      pending.set(packet,load);
    }
    return pending.get(packet);
  }

  async function resolve(item,packet,read) {
    const field=item.date?'close_evidence':item.trade_date===packet.trade_date?'summary_evidence':'recent_evidence';
    if(matches(packet[field],item))return packet[field];
    if(packet.model||packet.version||packet[field])return null;
    const raw=await publication(packet,'market-reading',read);
    if(raw?.schema_version!==1||raw.source!=='minimax_market_reading'||raw.trade_date!==packet.trade_date)return null;
    // A corrected release can produce exactly the same sentence and quote timestamp.
    if(field==='summary_evidence'&&raw.generated_at!==packet.generated_at)return null;
    if(field==='recent_evidence'&&raw.recent_close?.summary_version!==item.summary_version)return null;
    return matches(raw[field],item)?raw[field]:null;
  }

  async function weeklyIssue(packet,read){
    const raw=packet.week_evidence?packet:await publication(packet,'weekend-brief',read);
    const {week_start:start,market_through:end}=packet;
    if(raw?.schema_version!==1||raw.source!=='weekend_market_brief'||raw.week_start!==start||
       raw.market_through!==end||!dated(start)||!dated(end))return {};
    // Weekend news can advance while the original market section is retained.
    const section=key=>{
      const row=raw.week_evidence?.[key];
      return row&&row.text&&Number.isFinite(Date.parse(row.written))&&[packet,raw].every(issue=>row.text===issue.sections?.[key]?.text&&
        row.written===(issue.section_times?.[key]||issue.generated_at))?row:null;
    };
    const market=section('market'),outlook=section('outlook'),days=market?.sessions;
    const valid=market?.week_start===start&&market.market_through===end&&dated(market.previous_date)&&
      market.previous_date<start&&Array.isArray(days)&&days.length<=5&&days.at(-1)===end&&
      days.every((d,i)=>dated(d)&&d>=start&&(!i||d>days[i-1]))&&['captured','matched','current'].includes(market.origin);
    return {market:valid?market:null,outlook:outlook&&dated(outlook.next_trade_day)&&
      outlook.next_trade_day>end&&outlook.next_trade_day===packet.next_trade_day&&outlook.next_trade_day===raw.next_trade_day&&
      Date.parse(outlook.cutoff)<=Date.parse(outlook.written)?outlook:null};
  }

  function weekQuotes(market,key){
    return items(market?.[key]).filter(r=>number(r.weekly_return_pct)&&(r.basis==='trend'?
      r.start_date===market.previous_date&&r.as_of===market.market_through:
      number(r.previous_close)&&r.previous_close>0&&number(r.close)&&r.close>0&&
      Math.abs((r.close/r.previous_close-1)*100-r.weekly_return_pct)<=.000501))
      .map(r=>({...r,change_pct:r.weekly_return_pct}));
  }

  const checks = {
    turnover:[['trading_amount','amount'],['trading_volume','volume'],['advancing_pct','advancing_pct']],
    financing:[['financing_balance','balance'],['financing_pct','ratio_pct','ratio_date'],
               ['financing_float_pct','float_pct','float_date']],
    valuation:[['pe_ttm','pe_ttm']],book_value:[['pb','pb'],['below_book_pct','below_book_pct']],
    yield_spread:[['spread','spread_pp'],['dividend_yield','dividend_yield']]
  };
  const spread={key:'spread',label:'股息率与十年国债之差',unit:'个百分点',digits:2};

  function matchingRows(packet,bonds,signal,key,expected,day) {
    const {periodRows}=window.GuanlanFundamentals;
    const {validReading}=window.GuanlanMarketPulse;
    const basis=key==='trading_amount'?'amount_basis':key==='trading_volume'?'volume_basis':null;
    const side=basis==='volume_basis'?signal.basis:signal.amount_basis;
    if(basis&&!side)return null;
    const history=periodRows(packet.history.filter(row=>row.date<=day),'3y');
    const yields=new Map();
    if(key==='spread'){
      for(const row of Object.values(bonds?.years||{}).flat()){
        if(row)yields.set(row.date,yields.has(row.date)?null:row.rates?.[4]);
      }
    }
    const rows=history.map(row=>{
      const date=row.date,field=key==='spread'?'dividend_yield':key;
      if(row.snapshot||row._snapshots?.[field]||!validReading(row,field)||
         basis&&row[basis]!==side)return {date};
      if(key!=='spread')return row;
      const rate=yields.get(date),div=row.dividend_yield;
      if(!number(rate)||date===day&&(rate!==signal.bond_yield_10y||div!==signal.dividend_yield))return {date};
      return {date,spread:div-rate,comparison:'全 A 股息率 '+fmt(div,4)+'% · 10 年国债 '+fmt(rate,4)+'%'};
    });
    const last=rows.at(-1);
    if(!last||last.date!==day||!number(last[key]))return null;
    if((key==='pb'||key==='below_book_pct')&&
        (last.pb_count!==signal.pb_count||last.below_book_count!==signal.below_book_count))return null;
    if(signal.sample?.length===2&&['pe_ttm','dividend_yield','spread'].includes(key)){
      const row=history.at(-1),count=key==='pe_ttm'?'pe_count':'dividend_count';
      if(row[count]!==signal.sample[0]||row.stock_count!==signal.sample[1])return null;
    }
    // The signal rounds percentages. Yuan, shares, PE and paired rates must match exactly.
    const tolerance=key==='advancing_pct'?.005001:key==='below_book_pct'?.000051:
      key.endsWith('_pct')||key==='spread'?.000001:0;
    if(Math.abs(last[key]-expected)>tolerance)return null;
    // A change in collection basis can leave years of ineligible leading dates.
    // Preserve every session after the first comparable reading, including gaps.
    return rows.slice(rows.findIndex(row=>number(row[key])));
  }

  function curves(signal,packet,bonds,prefix,h,s) {
    const api=window.GuanlanFundamentals;
    const options=checks[signal.id]?.filter(([,field,date='date'])=>number(signal[field])&&
      dated(signal[date])&&signal[date]<=signal.date);
    if(!options?.length)return null;
    if(!packet?.history||!api?.chart)return h('small',{},'日线待载入，稍后重新展开可核对曲线。');
    const frame=h('div',{class:'fundamentals-panel'});
    const heading=h('div',{class:'fundamental-periods',role:'group','aria-label':'核对指标'});
    const output=h('div',{});
    const buttons=options.map(([key,field,date='date'],i)=>{
      const metric=key==='spread'?spread:api.metrics.find(m=>m.key===key);
      const day=signal[date];
      const label=metric.label+(day!==signal.date?' · '+day:'');
      return h('button',{type:'button',onClick:()=>{
        buttons.forEach((button,j)=>button.setAttribute('aria-pressed',String(i===j)));
        const rows=matchingRows(packet,bonds,signal,key,signal[field],day);
        const method=key==='spread'?'同日全 A 股息率减十年国债收益率。':packet.methodology?.[key];
        output.replaceChildren(rows?api.chart(rows,metric,h,s,{index:true,cursorId:prefix+'-'+key}):
          h('p',{class:'panel-subtitle'},day+' 暂无与读数相符的日线。'),
          h('small',{},'当前公布口径 · '+(method||metric.label)));
      }},label);
    });
    heading.append(...buttons);
    frame.append(heading,output);
    buttons[0].click();
    return frame;
  }

  window.GuanlanEvidence=async function(body,item,packet,h,s,link,history,bonds,read,economicSource) {
    const week=item.week_start?await weeklyIssue(packet,read):null;
    const saved=week?week.market:await resolve(item,packet,read);
    const through=week?item.market_through:saved?.trade_date||packet.trade_date;
    const kind=week?'week':item.date?'close':'reading',prefix='proof-'+kind+'-'+through;
    // A quote refresh can rebuild the parent before the lazy sections exist.
    // Restore only the same reading. Keep at most one set per kind.
    const revision=[through,saved?.written||item.as_of,item.text||item.summary||saved?.text,
      saved?.origin||!!saved,week?.outlook?.written].join('|');
    if(opened.get(kind)?.revision!==revision)opened.set(kind,{revision,keys:new Set()});
    const expanded=opened.get(kind).keys;
    const content=h('div',{class:'market-proof'});
    const note=text=>h('p',{class:'panel-subtitle'},text);
    const local=(label,href)=>href?h('a',{href},label+' ↗'):label;
    const list=rows=>h('ul',{class:'market-signal-list'},rows);
    function fold(key,title,draw){
      const inner=h('div',{});
      const box=h('details',{'data-reader-key':prefix+'-'+key,onToggle:()=>{
        if(!box.open){expanded.delete(key);return;}
        expanded.add(key);
        inner.replaceChildren(...draw().filter(Boolean));
      }},h('summary',{},title),inner);
      if(expanded.has(key))box.open=true;
      content.append(box);
    }
    if(week){
      const origin={captured:'成文时行情',matched:'行情与原稿输入一致，补充数值取自核对时记录',current:'原稿未核实，仅列当前同区间读数'};
      content.append(note(saved?origin[saved.origin]+' · '+saved.sessions.length+' 个交易日。以 '+saved.previous_date+
        ' 收盘为基准，统计至 '+through+' 收盘。':'本期暂无可核对的周涨跌数据。'));
    }else content.append(note(saved?(item.date?'A 股收盘记录':'A 股 · 成文时资料')+' · '+through:
      '未核对到成文时记录。以下仅列当前公开读数，各自标注日期。'));

    function shareMoves(etf){
      if(item.date||!dated(etf?.as_of)||!dated(etf.previous_date)||etf.previous_date>=etf.as_of||
        etf.as_of>through||week&&!saved.sessions.includes(etf.as_of))return;
      fold('etf',(week?'ETF 单日份额':'ETF 份额')+' · '+etf.previous_date+' → '+etf.as_of,()=>{
        const funds=items(etf.funds).filter(r=>number(r.delta_shares)&&/^\d{6}\.(SH|SZ)$/.test(r.code)).map(r=>{
          const href='/?code='+r.code+'#funds';
          const amount=number(r.nav)&&r.nav>0&&number(r.estimated_net_amount)&&
            Math.abs(r.delta_shares*r.nav-r.estimated_net_amount)<.01;
          const shares=signed(r.delta_shares,0)+' 份';
          const scaled=Math.abs(r.delta_shares)>=1e8?signed(r.delta_shares/1e8)+' 亿份':signed(r.delta_shares/1e4)+' 万份';
          return h('li',{},h('strong',{},local(r.name+' '+r.code,href)),h('span',{title:shares},
            week&&Math.abs(r.delta_shares)>=1e4?scaled:shares),
            h('small',{title:amount?fmt(r.estimated_net_amount)+' 元':null},
              amount?'单位净值 '+fmt(r.nav,6)+' 元 · 折算 '+money(r.estimated_net_amount):'净值折算暂不可用'));
        });
        for(const [key,label] of [['daily','单日'],['five_day','五日']]){
          const b=etf.broad_market?.[key];
          if(b?.as_of===etf.as_of&&number(b.estimated_net_amount)&&dated(b.previous_date)&&b.previous_date<b.as_of){
            funds.push(h('li',{},h('strong',{title:fmt(b.estimated_net_amount)+' 元'},'宽基 ETF · '+label+'折算 '+money(b.estimated_net_amount)),
              h('small',{},b.previous_date+' → '+b.as_of+' · '+b.compared+' / '+b.eligible+' 只')));
          }
        }
        return [note('两日可比 '+etf.compared+' 只。份额变化 × 当日单位净值，含实物申赎。现金净流入暂无披露。'),
          funds.length?list(funds):null];
      });
    }
    if(!week)shareMoves(saved?.etf);

    if(item.date&&saved&&Array.isArray(item.checks)){
      const lines=item.checks.filter(text=>typeof text==='string'&&text).slice(0,3);
      if(lines.length)fold('checks','同日对照 · '+through,()=>lines.map(note));
    }
    function quotes(key,rows){
      const bound=Math.max(...rows.map(r=>Math.abs(r.change_pct)))||1;
      const cards=rows.map(r=>{
        const href=key==='indices'?indexURL(r.id):/^\d{6}\.SI$/.test(r.id)?'/sector/?code='+r.id:null;
        const value=r.change_pct,tone=value>0?'up':value<0?'down':'neutral';
        const small=Math.abs(value)<.01;
        const change=small?value.toLocaleString('zh-CN',{signDisplay:'exceptZero',maximumSignificantDigits:3}):signed(value,week?4:2);
        const bar=value?h('i',{class:value>0?'increase':'decrease'}):null;
        if(bar)bar.style.width='max(2px,'+Math.abs(value)/bound*49+'%)';
        return h('li',{},h('strong',{},local(r.name,href)),
          h('span',{},!week&&number(r.price)?fmt(r.price,4)+' 点 · ':'',h('b',{class:tone},change+'%')),
          h('span',{class:'balance-axis','aria-hidden':'true'},bar),
          h('small',{},week?(r.basis==='trend'?'同起止日的趋势窗口':fmt(r.previous_close,4)+' → '+fmt(r.close,4)+' 点'):
            r.as_of.slice(11,19)+' · '+r.basis));
      });
      if(key==='indices'){
        for(const move of items(saved.moves)){
          if(move.start?.slice(0,10)!==through||move.end?.slice(0,10)!==through||!number(move.change_pct))continue;
          cards.push(h('li',{},h('strong',{},move.index+' · 区间变化 '+signed(move.change_pct,3)+'%'),
            h('small',{},move.start.slice(11,19)+' → '+move.end.slice(11,19))));
        }
      }
      const intro=week?'周涨跌幅 =（期末收盘点位 ÷ 周前收盘点位 − 1）× 100%。':'中线为 0，左跌右涨。';
      return [note(intro+'点名称查看当前行情。'),list(cards)];
    }
    for(const [key,label] of [['indices','指数'],['industries','申万行业']]){
      const rows=week?weekQuotes(saved,key):items(saved?.[key]).filter(r=>number(r.change_pct)&&r.as_of?.slice(0,10)===through&&
        (!item.date||r.basis==='正式收盘'));
      const count=week&&key==='industries'&&saved?.industry_coverage>rows.length?
        saved.industry_coverage+' 个行业中的前后各 3 项':rows.length+' 项';
      if(rows.length)fold(key,label+(week?'周涨跌':'')+' · '+count+(week?'':' · '+through),()=>quotes(key,rows));
    }

    const releases=rows=>list(rows.map(row=>h('li',{},h('strong',{},row.name+' · '+row.period),
      h('span',{},row.text),h('small',{},row.at.slice(0,16).replace('T',' ')+' 北京时间',
      row.href?economicSource('官方数据',row.href,'text-button',row.period):null))));
    if(week){
      const source=items(saved?.signals).find(r=>r.id==='turnover'&&r.date===through);
      if(source||number(saved?.amount_vs20))fold('turnover','单日成交额与成交量 · '+through,()=>{
        const cards=[];
        for(const [key,label,render] of [['amount','成交额',v=>money(v,false)],['volume','成交量',v=>fmt(v/1e8)+' 亿股']]){
          const value=source?.[key],base=source?.[key+'_comparison'];
          const hasValue=number(value)&&value>=0;
          const usable=hasValue&&number(base?.median)&&base.median>0&&base.sessions===20&&dated(base.start)&&
            dated(base.through)&&base.start<base.through&&base.through<through&&number(base.vs_median_pct)&&
            Math.abs((value/base.median-1)*100-base.vs_median_pct)<=.001;
          const recorded=key==='amount'?saved.amount_vs20:null;
          const differs=usable&&number(recorded)&&Math.abs(base.vs_median_pct-recorded)>.001;
          const pct=usable?base.vs_median_pct:recorded;
          if(!hasValue&&!number(pct))continue;
          const exact=v=>fmt(v)+(key==='amount'?' 元':' 股');
          cards.push(h('li',{},h('strong',{title:hasValue?exact(value):null},label+(hasValue?' '+render(value):'')),
            number(pct)?h('span',{title:signed(pct,4)+'%'},'较前 20 日中位数 '+pct.toLocaleString('zh-CN',
              {signDisplay:'exceptZero',minimumFractionDigits:1,maximumFractionDigits:1})+'%'):null,
            usable?h('small',{title:exact(base.median)},base.start+' 至 '+base.through+' · 中位数 '+render(base.median)):null,
            differs?h('small',{},'收盘记录为 '+signed(recorded,3)+'%，两项读数不一致。'):null));
        }
        return [note('沪深 A 股 ·（当日读数 ÷ 前 20 个交易日中位数 − 1）× 100%。'),list(cards),
          source?curves(source,history(),bonds(),prefix,h,s):null];
      });
      shareMoves(saved?.etf);
      const outlook=week.outlook;
      if(outlook)fold('outlook','展望资料 · 下个交易日 '+outlook.next_trade_day,()=>{
        const indicators=items(outlook.indicators).filter(row=>Date.parse(row.at)<=Date.parse(outlook.cutoff));
        const basis=outlook.market_summary?'本周行情沿用摘要。':'本周行情依据指数和行业数据。';
        const workweek=outlook.news_summary?'工作日资讯和公告沿用摘要。周末样本含快讯 ':
          '参考样本含工作日快讯 '+outlook.week_news_count+' 条、公告 '+outlook.week_announcement_count+' 份，周末快讯 ';
        return [note('资料截至 '+outlook.cutoff.slice(0,16).replace('T',' ')+' 北京时间。'),
          note(basis+workweek+outlook.news_count+' 条、公告 '+outlook.announcement_count+' 份。'),
          indicators.length?note('当时已公布的经济指标'):null,indicators.length?releases(indicators):null];
      });
      else content.append(note('本期展望未核对到成文资料。'));
      body.replaceChildren(content);
      return;
    }

    const phase=saved?.participation;
    if(phase?.date===through&&phase.explanation)content.append(note(phase.explanation));
    for(const row of items(saved?.signals||packet.signals)){
      if(!dated(row.date)||row.date>through)continue;
      fold(row.id,row.title+' · '+row.date,()=>{
        const source=row.href==='/#overview'||!row.href?row.source:
          ['/#news-announcements','/#news-holdings'].includes(row.href)?local(row.source,row.href):link(row.source+' ↗',row.href);
        const parts=[h('p',{},row.text)];
        const base=row.amount_comparison;
        if(number(base?.median)&&base.median>0&&base.sessions===20&&dated(base.start)&&dated(base.through)&&
           base.start<=base.through&&base.through<row.date){
          parts.push(note(base.start+' 至 '+base.through+' · 前 20 个同口径交易日成交额中位数 '+money(base.median,false)+'。'));
        }
        const sample=row.history;
        if(dated(sample?.from)&&sample.from<=row.date&&(!sample.through||sample.through===row.date)&&
           Number.isInteger(sample.valid_days)&&sample.valid_days>0&&sample.valid_days<=sample.total_days){
          parts.push(note(sample.from+' 至 '+row.date+' · 同口径 '+sample.valid_days+'/'+sample.total_days+
            ' 个交易日。分位为不高于当日读数的样本占比。'));
        }
        if(row.id==='policy'){
          for(const doc of items(row.documents)){
            if(!dated(doc.date)||doc.date>through||!/^https?:\/\/(?:[\w-]+\.)+gov\.cn\//i.test(doc.href))continue;
            parts.push(h('p',{},link(doc.title+' ↗',doc.href),' · '+doc.date+' · '+doc.source+' · '+doc.stage));
          }
          if(!row.documents?.length&&/^https?:\/\/(?:[\w-]+\.)+gov\.cn\//i.test(row.href))parts.push(h('small',{},source));
        }else{
          parts.push(h('small',{},source));
        }
        if(row.id==='external'||row.id==='styles'){
          const pairs=row.id==='external'?[['HSI','恒生指数'],['SPX','标普500']]:[['sh000300','沪深300'],['sh000905','中证500']];
          for(const [id,label] of pairs)if(row.text.includes(label))parts.push(h('p',{},local(label+'当前行情',indexURL(id))));
        }
        parts.push(curves(row,history(),bonds(),prefix,h,s));
        return parts;
      });
    }

    const indicators=items(saved?saved.released_indicators:packet.released_indicators).filter(row=>dated(row.at?.slice(0,10))&&row.at.slice(0,10)<=through);
    if(indicators.length)fold('release','已公布经济指标 · '+indicators.length+' 项',()=>[releases(indicators)]);
    if(!content.querySelector('details'))content.append(note('本期暂无可核对的行情读数。'));
    body.replaceChildren(content);
  };
})();
