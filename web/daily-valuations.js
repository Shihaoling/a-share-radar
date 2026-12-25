/* Optional historical valuation decoder for fund and index charts. */
(() => {
  'use strict';
  // Supplemental curves are for display only. They never enter the rank
  // universe, official monthly series or cash distributions from the fund.
  function dailyMetrics(packet,older=[]){
    const daily=packet?.daily_valuations;
    if(!daily||!['fund','index','sector'].includes(packet.kind))return [];
    const fund=packet.kind==='fund',rows=[],end=new Date(Date.now()+28800000).toISOString().slice(0,10);
    const iso=s=>typeof s==='string'&&/^\d{4}-\d\d-\d\d$/.test(s)&&s>='2014-09-30'&&s<=end&&
      Number.isFinite(Date.parse(s))&&new Date(s).toISOString().slice(0,10)===s;
    const dateOK=s=>iso(s)&&s>='2015-01-01';
    const number=(v,y)=>Number.isFinite(v)&&(y?v>=0&&v<=100:v>0);
    function series(key,label,unit,points,basis,reference,source_url){
      if(!points.length)return;
      const last=points.at(-1);
      rows.push({key,label,unit,points,basis,reference,source_url,value:last.value,as_of:last.date,
        chartOnly:true,estimated:Boolean(last.estimated)});
    }
    if(fund&&Array.isArray(daily.hsi))for(const m of daily.hsi){
      if(!['pe','disclosed_yield'].includes(m?.key)||!Array.isArray(m.points))continue;
      const points=window.GuanlanCycles.plotPoints(m).filter(p=>dateOK(p.date)&&number(p.value,m.key==='disclosed_yield'));
      series('benchmark_'+m.key,'跟踪指数 · 恒生指数 · '+(m.key==='pe'?'PE':'股息率'),m.unit,points,
        m.basis+'跟踪指数历史可早于基金成立。','HSI.HI','https://www.hsi.com.hk/en-hk/index-resources/index-reports/');
    }
    const b=daily.benchmark;
    const cni=b?.source==='CNI'&&['399001','399006','399330','399005','399007','399009','399612',
      '399019','399264','399295','399303','399324','399326','399362','399365','399378','399389','399393','399396','399412','399417','399437','399438','399439','399441','399550','399667','399673','399699','399850','970081','970083','980081'].includes(b.code);
    const spx=fund&&b?.source==='SSGA'&&b.code==='SPX'&&b.name==='标普500'&&b.relation==='link'&&
      /^\d{6}\.(?:SH|SZ)$/.test(packet.code);
    if((spx||(b?.source==='CSI'||cni)&&/^(?:[A-Z]\d{5}|\d{6})$/.test(b.code))&&typeof b.name==='string'&&b.name.length<=90&&
       Array.isArray(b.rows)&&b.rows.length<=5500&&
       (fund?['link','product','class'].includes(b.relation):b.relation==='issuer'&&
          (packet.code?.slice(0,6)===b.code||({'399300.SZ':'000300','399905.SZ':'000905'})[packet.code]===b.code))){
      const base=(fund?'跟踪指数 · '+b.name:cni?'国证指数':'中证发布')+' · ';
      const title=(cni?'国证指数 · ':'中证指数公司 · ')+b.name+'（'+b.code+'）。';
      const context=fund?'跟踪指数历史可早于基金成立。':'';
      const url=spx?'https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy':cni?'https://www.cnindex.com.cn/module/index-detail.html?act_menu=1&indexCode='+b.code:'https://www.csindex.com.cn/zh-CN/indices/index-detail/'+b.code;
      for(const y of [false,true]){
        if(cni&&!y&&!fund)continue;
        const pts=[];
        let fromPrice=false,fromTR=false;
        for(const r of b.rows){
          if(!Array.isArray(r)||r.length!==5)continue;
          const d=r[0],v=r[y?2:1],method=r[y?4:3];
          if(!dateOK(d)||!number(v,y)||pts.length&&pts.at(-1).date>=d)continue;
          const p={date:d,value:v,origin:spx?'披露':cni?'原始':'官方'};
          if(method==='TR'&&!spx&&y&&b.pair&&b.check?.accepted===true){
            Object.assign(p,{origin:'估算',estimated:true,sourceNote:'估算 · 近一年全收益与价格指数推算'});fromTR=true;
          }else if(dateOK(method)&&method<d&&Date.parse(d)-Date.parse(method)<=12*86400000){
            Object.assign(p,{origin:'估算',estimated:true,sourceNote:'估算 · 基准 '+method});fromPrice=true;
          }else if(method!==null)continue;
          pts.push(p);
        }
        const key=spx?(y?'benchmark_disclosed_yield':'benchmark_pe'):
          (fund?'benchmark_':'')+(y?'issuer_yield':cni?'pe_ttm':'issuer_pe_ttm');
        let basis=cni?title+(y?'按价格与全收益指数推算。':'滚动市盈率取自站内指数每日指标。'):title+(y?'官方值为计算用股本口径股息率（D/P2）。':'官方值为滚动市盈率。');
        if(spx)basis='按美国交易日。道富公布的标普500指数'+
          (y?'预示股息率，按成分股预示年股息与价格之比加权。':'市盈率（Price/Earnings），与下一财年预测市盈率分开。');
        if(cni&&fromTR)basis=title+'按近一年全收益与价格指数的变动估算，调样和权重变化会带来偏差。';
        else if(fromTR)basis+='缺报日用价格与全收益指数推算近一年现金股息。调样和权重变化会带来偏差。';
        if(fromPrice)basis+=y?'短缺口按上次股息率与点位反向变动估算。':'短缺口按上次 PE 与当日点位同比例估算。';
        if(b.launch&&pts[0]?.date<b.launch)basis+=b.launch+' 发布，此前为回溯数据。';
        const desc=spx?(y?'预示股息率':'PE（道富披露口径）'):(y?cni?'股息率估算':'股息率':'PE TTM');
        series(key,base+desc,y?'%':'倍',pts,basis+context+(fund&&y?'股息率不代表基金实际分红。':''),spx?'SPX.OTH':b.code,url);
      }
    }
    if(fund&&Array.isArray(daily.holdings)&&daily.holdings.length<=5500){
      for(const y of [false,true]){
        const key=y?'holding_dv_ttm':'holding_pe_ttm';
        const old=older.find(m=>m.key===key),points=new Map();
        for(const r of daily.holdings){
          if(!Array.isArray(r)||r.length!==7)continue;
          const d=r[0],v=r[y?2:1],ann=r[3],coverage=r[y?5:4],period=r[6];
          if(!dateOK(d)||!iso(ann)||ann>d||!iso(period)||period>ann||Date.parse(d)-Date.parse(period)>140*86400000||
             !number(v,y)||!Number.isFinite(coverage)||coverage<70||coverage>100)continue;
          points.set(d,{date:d,value:v,origin:'估算',estimated:true,report_date:period,ann_date:ann,weight_coverage_pct:coverage,
            sourceNote:'估算 · '+ann+' 披露 · 覆盖 '+coverage+'%'});
        }
        if(!points.size)continue;
        for(const p of old?.points||[]){
          if(!dateOK(p.date)||!number(p.value,y))continue;
          points.set(p.date,{...points.get(p.date),...p,estimated:true,origin:'估算'});
        }
        const sorted=[...points.values()].sort((a,b)=>a.date.localeCompare(b.date));
        const note='仅使用当日已披露的股票持仓，按报告期末市值加权，已知指标覆盖不足 70% 时留空。'+
          (y?'按个股近 12 个月股息率加权平均，与基金实际分红分开统计。':'取正市盈率的加权调和平均。');
        series(key,y?'持仓估算 · 股息率 TTM':'持仓估算 · PE TTM',y?'%':'倍',sorted,note,packet.code,old?.source_url);
        if(old?.as_of>=sorted.at(-1).date&&!Number.isFinite(old.value)){
          Object.assign(rows.at(-1),{value:null,as_of:old.as_of,missing_reason:old.missing_reason});
        }
      }
    }
    return rows;
  }
  function withDaily(packet,supplement){
    const existing=Array.isArray(packet?.metrics)?packet.metrics:[];
    if(packet?.code!==supplement?.code||packet?.kind!==supplement?.kind)return packet;
    const rows=dailyMetrics(supplement,existing);
    if(!rows.length)return packet;
    const rest=existing.filter(m=>!rows.some(r=>r.key===m.key));
    return {...packet,metrics:[...rows,...rest]};
  }
  Object.assign(window.GuanlanCycles,{dailyMetrics,withDaily});
})();
