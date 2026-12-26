/* Exact, read-only facts already delivered to the browser. Analytical questions,
   ambiguous names and stale market dates always continue to the server. */
(() => {
  'use strict';
  const number=(v,n=2)=>v.toLocaleString('zh-CN',{minimumFractionDigits:n,maximumFractionDigits:n});
  const signed=(value,digits=2)=>(value>0?'+':'')+number(value,digits);
  const clean=t=>t.normalize('NFKC').replace(/\s+/g,'').toUpperCase();
  const indicators={
    financing_balance:['融资余额','元','融资余额'],
    financing_float_pct:['融资余额占流通市值','%','融资余额占流通市值','融资占流通市值','融资余额占A股流通市值'],
    financing_pct:['融资余额占总市值','%','融资余额占总市值','融资占总市值','融资余额占A股总市值'],
    trading_amount:['沪深A股成交额','元','两市成交额','沪深成交额'],
    trading_volume:['沪深A股成交量','股','两市成交量','沪深成交量'],
    advancing_pct:['沪深上涨家数占比','%','上涨家数占比'],
    below_book_pct:['破净占比','%','破净率','破净占比'],
    pe_ttm:['盈利样本滚动市盈率','倍','滚动市盈率','市盈率','PE'],
    pb:['正净资产样本市净率','倍','市净率','PB'],
    dividend_yield:['全A股息率（TTM）','%','股息率'],
    market_cap:['A股总市值','元','总市值'],
    float_market_cap:['A股流通市值','元','流通市值'],
  };
  function localResult(answer,label,date,href='/#overview',spot='quote',name=label) {
    const source={ref:1,label,date,href,count:1};
    return {type:'answer',answer:answer+' [1]',sources:[source],items:[],progress:{local:true,guide:{auto:false,targets:[{spot,label:name,href}]},steps:[
      {label:'核对数据日期',detail:date},{label:'读取站内已发布数据',detail:label}]}};
  }
  function metric(q,quick,today) {
    const term=q.replace(/^(?:当前|最新|最近公布的)/,'').replace(/(?:最新值|是多少倍|是?多少(?:亿(?:股|元)?)?|为多少)$/,'');
    const raw=term.replace(/^(?:全A股?|A股|全市场|沪深两市)的?/,'');
    for(const [key,[title,unit,...aliases]] of Object.entries(indicators)) {
      if(!aliases.includes(raw))continue;
      if(raw===term&&['pe_ttm','pb','dividend_yield','market_cap','float_market_cap'].includes(key))return;
      const entry=quick.metrics?.[key];
      if(!Array.isArray(entry))return;
      const [date,value]=entry;
      if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||date>today||!Number.isFinite(value))return;
      const scale=unit==='元'||unit==='股'?value>=1e12&&!q.includes('亿')?1e12:value>=1e8?1e8:1:1;
      const counts=quick.details?.[key];
      let note=key.startsWith('financing_')?'。融资余额为沪深北三所合计，含符合条件的基金。':'';
      if(Array.isArray(counts)&&counts.every(n=>Number.isSafeInteger(n)&&n>=0)){
        if(key==='trading_volume'&&counts.length===2&&counts[0]+counts[1]===value)
          note='（沪市 '+number(counts[0]/1e8,3)+' 亿股，深市 '+number(counts[1]/1e8,3)+' 亿股）';
        if(key==='advancing_pct'&&counts.length===3)
          note='（'+counts[0]+' 涨、'+counts[1]+' 跌、'+counts[2]+' 平）';
        if(['pb','pe_ttm','below_book_pct'].includes(key)&&counts.length===1&&counts[0])
          note='（样本 '+number(counts[0],0)+' 只）';
      }
      return localResult(date+' · '+title+' '+number(value/scale,scale>1?3:2)+(scale===1e12?' 万亿':scale===1e8?' 亿':'')+unit+note,
        'A股成交、融资与估值',date,'/#overview',key,title);
    }
  }
  function etf(broad,today) {
    const day=broad?.daily,week=broad?.five_day;
    const valid=r=>r&&/^\d{4}-\d{2}-\d{2}$/.test(r.as_of)&&/^\d{4}-\d{2}-\d{2}$/.test(r.previous_date)
      &&r.previous_date<r.as_of&&r.as_of<=today&&Number.isFinite(r.estimated_net_amount)&&
      Number.isInteger(r.compared)&&Number.isInteger(r.eligible)&&r.compared>0&&r.compared<=r.eligible&&r.compared/r.eligible>=.8;
    if(!valid(day)||!valid(week)||day.as_of!==week.as_of||week.previous_date>=day.previous_date||
       !(week.positive_days>=0&&week.negative_days>=0&&week.positive_days+week.negative_days<=5))return;
    const line=(r,name)=>name+'（'+r.previous_date+' 至 '+r.as_of+'）净申赎估算 '+signed(r.estimated_net_amount/1e8)+' 亿元';
    const count=r=>'可比 '+r.compared+'/'+r.eligible+' 只。';
    const lines=[line(day,'单日')+'，'+count(day),
      line(week,'近五日')+'，其中 '+week.positive_days+' 天净申购、'+week.negative_days+' 天净赎回，'+count(week)];
    if(Number.isFinite(week.reference_net_amount))lines.push('其中，《李大霄投资战略》第 230 页列举的四只 ETF 合计 '+signed(week.reference_net_amount/1e8)+' 亿元。');
    lines.push('按每日份额变化乘当日净值汇总。含实物申赎，无法识别资金身份。');
    return localResult(lines.join('\n'),'ETF 份额异动',day.as_of,'/#overview','etf');
  }
  function close(q,packet,now) {
    const {quick,day,session}=packet;
    if(quick.valid_before&&!(Date.now()<Date.parse(quick.valid_before)))return;
    const date=quick.date,time=now.slice(11,16);
    if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||date>day||!Array.isArray(quick.closes))return;
    if(session!=='closed' && time>='09:15' && (time<'16:00'||date!==day))return;
    // Only match a complete request for a single instrument's latest close.
    // Comparisons, causes, and dated requests still use the research service.
    const both=/^([\w.·()一-龥-]{2,32}?)(?:的)?(?:最近(?:一|1)个交易日|上一交易日|最新交易日)(?:的)?(?:表现[,?。]?)?收盘(?:点位|价)?(?:是多少|多少)?[,?。和及、]+涨跌幅(?:分别)?(?:是多少|多少)?$/.exec(q);
    const query=both?both[1]+'行情':q.replace(/(?:是多少|多少|是多少点|多少点)$/,'');
    const match=/^([\w.·()一-龥-]{2,32}?)(?:的)?(行情|点位|收盘点位|收盘价|收盘|涨跌幅|涨幅|最新价)$/.exec(query);
    if(!match)return;
    const rows=[];
    const term=match[1];
    const test=(code,name,price,pct,type)=>{
      if(!/^\d{6}\.(SH|SZ)$/.test(code)||typeof name!=='string'||!Number.isFinite(price)||price<=0||!Number.isFinite(pct))return;
      const title=clean(name);
      // A bare six-digit number can also be a stock or a fund.
      if([code,title,title.replace(/指数$/,''),title+'指数',code.slice(0,6)+'指数'].includes(term))
        rows.push({code,name,price,pct,type});
    };
    for(const row of quick.closes)if(Array.isArray(row))test(row[0],row[1],row[2],row[3],'sector');
    for(const entry of packet.market) {
      const bar=packet.bars?.[entry.id]?.[date];
      if(bar?.complete!==true||bar.date!==date||bar.provider!=='stock_api')continue;
      test(entry.id.slice(2)+'.'+entry.id.slice(0,2).toUpperCase(),entry.name,bar.close,bar.change_pct,'index');
    }
    if(rows.length!==1)return;
    const {code,name,price,pct,type}=rows[0];
    const title=term.endsWith('指数')&&!name.endsWith('指数')?name+'指数':name;
    const point='收盘点位 '+number(price)+' 点',change='收盘涨跌幅 '+signed(pct)+'%';
    const value=match[2]==='行情'?point+'，'+change:/涨/.test(match[2])?change:point;
    return localResult(title+'（'+code+'）\n'+date+' · '+value,title+' · 收盘日线',date,
      type==='sector'?'/sector/?code='+code:'/asset/?type=index&code='+code);
  }
  function read(question,context) {
    if(context?.page==='report-reader'||context?.page==='admin')return;
    const data=window.GuanlanSnapshot?.();
    const packet=data?.opening;
    if(!packet?.quick||packet.source!=='market_opening'||packet.schema_version!==1)return;
    const now=new Date(Date.now()+8*3600000).toISOString();
    const age=Date.now()-Date.parse(packet.issued_at);
    if(now.slice(0,10)!==packet.day||!(age>=-60000&&age<=24*3600000))return;
    const q=clean(question).replace(/[?。]+$/,'').replace(/^(?:请问|请查|查一下|帮我(?:查|看)一?下|看一下)/,'');
    if(q==='宽基ETF最近一日和近五日的净申赎估算分别是多少'){
      if(data.etf && data.etf.as_of!==packet.quick.broad?.daily?.as_of)return;
      return etf(data.etf?.broad_market||packet.quick.broad,packet.day);
    }
    const primary=close(q,packet,now);
    if(primary)return primary;
    if(context?.page&&context.page!=='overview')return;
    if(data.fundamentals&&Date.parse(data.fundamentals.generated_at)>Date.parse(packet.issued_at))return;
    if(context?.reading&&!/^(?:全A|A股|全市场|沪深)/.test(q))return;
    return metric(q,packet.quick,packet.day);
  }
  window.GuanlanQuickReads={read};
})();
