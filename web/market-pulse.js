(() => {
  'use strict';
  function number(value, metric, digits = metric.digits) {
    return (value / (metric.scale || 1)).toLocaleString('zh-CN', {
      minimumFractionDigits:digits, maximumFractionDigits:digits
    });
  }

  const venues={SSE:'上交所',SZSE:'深交所',BSE:'北交所'};
  function disclosedBalances(row) {
    const data=row.financing_by_exchange, entries=Object.entries(data||{});
    if(!entries.length||!Array.isArray(row.exchanges)||entries.length!==row.exchanges.length||
        !entries.every(([k,v])=>Object.hasOwn(venues,k)&&row.exchanges.includes(k)&&Number.isSafeInteger(v)&&v>=0))return '';
    if(entries.length===3?entries.reduce((n,[,v])=>n+v,0)!==row.financing_balance:row.financing_balance!=null)return '';
    return entries.map(([k,v])=>venues[k]+' '+number(v,{scale:1e8},2)+' 亿元').join(' · ');
  }

  function latestVolume(packet) {
    return packet?.history?.findLast(row=>row && validTotal(row,'trading_volume')) || null;
  }

  function exchangeVolumes(row, metric) {
    return '沪市 '+number(row.sh_volume,metric)+' 亿股 · 深市 '+number(row.sz_volume,metric)+' 亿股';
  }

  function validTotal(row,key) {
    const field=key.slice('trading_'.length);
    const values=[row['sh_'+field],row['sz_'+field],row[key]];
    return values.every(v=>Number.isFinite(v)&&v>=0)&&Math.abs(values[0]+values[1]-values[2])<=.5;
  }

  function validReading(row,key) {
    const v=row?.[key];
    if(!Number.isFinite(v))return false;
    if(key.startsWith('trading_'))return validTotal(row,key);
    if(key==='advancing_pct'||key==='below_book_pct')return v>=0&&v<=100;
    if(!key.startsWith('financing_'))return true;
    if(v<0||!Array.isArray(row.exchanges)||!['SSE','SZSE','BSE'].every(k=>row.exchanges.includes(k)))return false;
    const base=key==='financing_pct'?'market_cap':key==='financing_float_pct'?'float_market_cap':null;
    return !base||(!row._snapshots?.[base]&&!row._snapshots?.financing_balance&&
      Number.isFinite(row[base])&&row[base]>0&&Number.isFinite(row.financing_balance)
      &&row.financing_balance>=0&&Math.abs(100*row.financing_balance/row[base]-v)<=1e-6);
  }

  const estimateKeys=['market_cap','float_market_cap','pe_ttm','pb','below_book_pct','dividend_yield'];
  function valuation(row,at,prior) {
    const source=row.estimates;
    if(!/^\d{4}-\d\d-\d\d$/.test(source?.base_date)||source.base_date>=row.date||(prior&&source.base_date!==prior(row.date))||
        !Number.isSafeInteger(source.stock_count)||source.stock_count<=0)return null;
    const values={base_date:source.base_date,stock_count:source.stock_count,observations:{}};
    for(const key of estimateKeys){
      const item=source.observations?.[key]??{as_of:row.as_of,stock_count:source.stock_count};
      const when=item.as_of,time=typeof when==='string'&&when.slice(11,19);
      if(!validReading(source,key)||source[key]<0||(!source[key]&&!['dividend_yield','below_book_pct'].includes(key))||
         !Number.isSafeInteger(item.stock_count)||item.stock_count<=0||!time||!when.startsWith(row.date+'T')||
         !when.endsWith('+08:00')||!(Date.parse(when)<=at)||time<'09:30'||time>'15:05:59'||
         (time>'11:31:59'&&time<'13:00'))continue;
      values[key]=source[key];
      values.observations[key]=item;
    }
    return Object.keys(values.observations).length?values:null;
  }

  function olderFeed(next,prior) {
    if(next?.trade_date&&next.trade_date===prior?.trade_date&&prior.market_pulse){
      const old=prior.market_pulse, recent=next.market_pulse;
      if(old.date===next.trade_date&&(!recent||recent.date!==old.date||recent.as_of<old.as_of||old.settled&&!recent.settled))
        return true;
    }
    if(next?.methodology&&prior?.methodology&&next.latest&&prior.latest){
      return Object.keys(prior.latest).some(key=>prior.latest[key]?.date>(next.latest[key]?.date||''));
    }
    return false;
  }

  // Use source time, not fetch time.
  function intraday(feed, packet, now=Date.now(),prior=null) {
    const clock=new Date(now+8*3600000).toISOString(), day=clock.slice(0,10), time=clock.slice(11,16);
    if(feed?.source!=='sxdata_relay'||feed.trade_date!==day)return null;
    const previous=feed.nontrading===true||time<'09:30';
    const row=previous?feed.last_close_pulse:feed.market_pulse;
    if(!row||!(previous?row.date<day:row.date===day)||previous&&prior&&row.date!==prior(day))return null;
    const at=Date.parse(row.as_of);
    if(typeof row.as_of!=='string' || !row.as_of.startsWith(row.date+'T')
        || !row.as_of.endsWith('+08:00') || !Number.isFinite(at) || at>now+5000) return null;
    const stamp=row.as_of.slice(11,19);
    if(stamp<'09:30' || stamp>'15:05:59' || (stamp>'11:31:59' && stamp<'13:00'))return null;
    if(previous&&stamp<'14:57'||row.settled&&stamp<'15:00')return null;
    if(!validTotal(row,'trading_volume')||!validTotal(row,'trading_amount')||!Number.isFinite(row.advancing_pct)
        || ![row.advancing,row.flat,row.declining].every(v=>Number.isSafeInteger(v)&&v>=0))return null;
    const count=row.advancing+row.flat+row.declining;
    if(!count || Math.abs(100*row.advancing/count-row.advancing_pct)>.00001)return null;
    const closing=previous||time>='15:00', lunch=!previous&&time>='11:30' && time<'13:00';
    const same=packet?.history?.findLast(r=>r?.date===row.date);
    const done=key=>same?validReading(same,key):packet?.latest?.[key]?.date>=row.date;
    const trades=['trading_volume','trading_amount','advancing_pct'];
    const stalled=lunch?stamp<'11:27':closing?stamp<'14:57':now-at>180000;
    const settled=closing&&row.settled&&stamp>='15:00';
    const status=settled?'收盘快照':stalled?'更新延迟':closing?'尾盘快照':lunch?'午间休市':'盘中';
    const estimates=valuation(row,at,prior);
    if(trades.every(done)&&!Object.keys(estimates?.observations||{}).some(k=>!done(k)))return null;
    const pulse={row,status,stamp,estimates,count,official:trades.some(done),end:closing?row:null};
    pulse.method=()=>'沪深成交和涨平跌取当日有报价的 '+pulse.count.toLocaleString('zh-CN')+
        ' 只 A 股，按各股最新累计值汇总。沪、深各至少 80% 的样本在标示时间或之后有报价。'+
        (pulse.estimates?'沪深北股票按 '+pulse.estimates.base_date+
        ' 的股本和财务数据、各指标标示时点的价格及昨收估算。总市值以该日市场总市值乘以样本市值加权的价格变动系数。':'')+
        '收盘后先展示当日快照，正式数据逐项替换。融资按披露数据更新。';
    return pulse;
  }

  function pulseContent(pulse,split,h) {
    const {row,status,stamp}=pulse;
    const item=(label,value,unit)=>h('div',{class:'pulse-total'},h('span',{},label),
      h('strong',{},number(value,{scale:1e8,digits:2}),h('small',{},unit)));
    const breadth=[['advancing','涨'],['flat','平'],['declining','跌']];
    return [
      h('div',{class:'pulse-clock','data-status':status,title:'沪深两市各有至少八成样本在此时或之后获得报价'},
        h('b',{},'沪深 · '+status),h('time',{datetime:row.as_of},row.date.slice(5)+' '+stamp)),
      split?item('沪市成交额',row.sh_amount,'亿元'):item('两市成交额',row.trading_amount,'亿元'),
      split?item('深市成交额',row.sz_amount,'亿元'):item('两市成交量',row.trading_volume,'亿股'),
      h('div',{class:'pulse-breadth'},h('div',{},breadth.map(([key,label])=>
        h('span',{class:'pulse-'+key},label+' ',h('b',{},row[key].toLocaleString('zh-CN'))))),
        h('div',{class:'pulse-bar','aria-hidden':'true'},breadth.map(([key])=>
          h('i',{class:'pulse-'+key,style:'flex:'+row[key]}))))];
  }

  function bind(section,h,split) {
    const strip=h('div',{class:'market-pulse',role:'group','aria-label':'沪深 A 股行情'});
    const method=h('p',{class:'fundamental-method-text'});
    section.append(strip);
    let last,priorSplit;
    const cards=[];
    function track(button,metric,date) {
      if(metric.key.startsWith('financing_'))return;
      const daily=[...button.childNodes],title=button.title;
      const {key,label,unit}=metric;
      cards.push(next=>{
        const trading=['trading_volume','trading_amount','advancing_pct'].includes(key);
        const value=(trading?next?.row:next?.estimates)?.[key];
        if(!Number.isFinite(value)||date>=next.row.date){
          button.replaceChildren(...daily);
          button.title=title;
          return;
        }
        const point=trading?next.row:next.estimates.observations[key];
        const sourceTime=point.as_of.slice(11,19);
        button.title=key==='trading_volume'?'沪深 A 股当日逐股累计成交量':trading?'':point.stock_count.toLocaleString('zh-CN')+' 只股票 · '+sourceTime+' 估算';
        button.replaceChildren(h('span',{class:'fundamental-label'},label),h('strong',{},number(value,metric),h('small',{},unit)),
          h('time',{datetime:point.as_of,class:'pulse-caption'},trading?next.status:'估算',
            ' · ',next.end?h('span',{},next.row.date,trading?'':' '+sourceTime):sourceTime));
        if(key==='trading_volume')button.append(h('span',{class:'fundamental-volume-split'},
          exchangeVolumes(next.row,metric)));
      });
    }
    function paint(next=last) {
      const separated=split();
      const changed=last?.row!==next?.row||last?.status!==next?.status;
      if(!changed && priorSplit===separated)return;
      last=next;
      priorSplit=separated;
      strip.hidden=!next||next.official;
      strip.replaceChildren(...(next?pulseContent(next,separated,h):[]));
      method.hidden=!next;
      if(!changed)return;
      method.textContent=next?next.method():'';
      cards.forEach(update=>update(next));
    }
    function history(rows,key) {
      return timeline(rows,key,last?.end?last:null);
    }
    return {paint,track,method,history};
  }

  // The summary may show an unfinished session. Longer daily charts only
  // append a closing snapshot. Neither path overwrites an official reading.
  function timeline(rows,key,last) {
      const row=last?.row, tail=rows.at(-1);
      if(!row||tail?.date>row.date)return rows;
      const same=tail?.date===row.date;
      if(same&&validReading(tail,key))return rows;
      const estimate=last.estimates?.[key];
      if(!Number.isFinite(estimate)&&!Number.isFinite(row[key]))return rows;
      const stamp=estimate!=null?last.estimates.observations[key].as_of.slice(11,19):last.stamp;
      const point={...row,[key]:estimate??row[key],up_count:row.advancing,down_count:row.declining,flat_count:row.flat,
        amount_basis:'逐股汇总',volume_basis:'逐股汇总',snapshot:(estimate!=null?'估算':last.status)+' · '+stamp};
      return (same?rows.slice(0,-1):rows).concat(point);
  }

  window.GuanlanMarketPulse={read:intraday,bind,timeline,validTotal,validReading,olderFeed,number,latestVolume,exchangeVolumes,venues,disclosedBalances};
})();
