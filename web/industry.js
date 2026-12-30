/* Canonical labels, shared by the market board, scanner and research views. */
(() => {
 'use strict';
 const labels={sw:'申万一级',industry:'同花顺行业',fine:'同花顺细分行业',other:'同花顺其他行业',
   concept:'同花顺概念',theme:'同花顺主题',exchange:'交易所行业指数',basket:'交易所主题指数'};
 const types={sw:'申万一级',ths:'同花顺',sse:'交易所指数'};
 function kind(code,type) {
  if(/\.SI$/.test(code))return 'sw';
  if(/\.TI$/.test(code)){
   if(type==='concept'||type==='N'||(!type&&/^88[356]/.test(code)))return 'concept';
   if(type==='theme'||type==='TH'||(!type&&/^(703|7000)/.test(code)))return 'theme';
   if(/^881/.test(code))return 'industry';
   if(/^884/.test(code))return 'fine';
   return type==='industry'||type==='I'||/^700/.test(code)?'other':null;
  }
  if(type==='theme')return 'basket';
  if(type==='industry')return 'exchange';
  return null;
 }
 function label(code,type,fallback='') {
  return labels[kind(code,type)]||fallback;
 }
 let stocks;
 function decode(packet){
  if(packet?.schema!==1||packet.source!=='SW2021'||packet.level!==1||
     !Array.isArray(packet.groups)||packet.groups.length!==31)throw Error('industry');
  const groups=new Map(),assets=new Map();
  for(const [id,name,checked,list] of packet.groups){
   if(!/^80\d{4}\.SI$/.test(id)||groups.has(id)||typeof name!=='string'||!name||
      !/^\d{4}-\d\d-\d\d$/.test(checked)||!Array.isArray(list)||!list.length)throw Error('industry list');
   const group={id,name,checked,count:list.length};
   groups.set(id,group);
   for(const code of list){
    if(!/^\d{6}\.(?:SH|SZ|BJ)$/.test(code)||assets.has(code))throw Error('industry membership');
    assets.set(code,group);
   }
  }
  if(assets.size!==packet.covered||packet.total<packet.covered)throw Error('industry count');
  return {groups,assets};
 }
 function load(){
  if(!stocks)stocks=fetch('/data/equities/industries.json',{credentials:'omit',priority:'low'})
   .then(r=>{if(!r.ok)throw Error('industry feed');return r.json();})
   .then(decode).catch(err=>{stocks=null;throw err;});
  return stocks;
 }
 // Movement is a reader cue on the current session, never a price source.
 // Only compare a relay estimate with another estimate from the same session.
 const moveRule='当日涨跌幅绝对值 ≥ 2%，或约 5 分钟涨跌幅绝对值 ≥ 1%';
 function movement(id,q,estimate,feed,now=Date.now()){
  if(!/^80\d{4}\.SI$/.test(id)||q?.proxy||!Number.isFinite(q?.value))return null;
  const day=q.day;
  if(day!==new Date(now+28800000).toISOString().slice(0,10))return null;
  const open=Date.parse(day+'T09:30:00+08:00');
  const close=open+330*60000;
  const daily=!q.estimate&&q.quote?.trusted&&q.quote.daily;
  const change=q.value;
  if(daily&&now<close)return null;
  if(!daily){
   if(!q.estimate||estimate?.id!==id||estimate.quote_date!==day||
      estimate.basis!=='constituent_estimate'||!Number.isFinite(estimate.weight_coverage)||
      estimate.weight_coverage<.8||estimate.weight_coverage>1||
      !(estimate.sample_count>0&&estimate.sample_count<=estimate.sample_size))return null;
   const at=Date.parse(estimate.quote_timestamp);
   const noon=open+120*60000,pm=open+210*60000;
   if(!Number.isFinite(at)||at<open||at>now||at>close+60000||
      (at>noon+60000&&at<pm))return null;
   // Freeze the age clock during lunch and after the closing auction.
   const end=now<pm?Math.min(now,noon):Math.min(now,close);
   if(end-at>180000||(now>=pm&&at<pm))return null;
   const items=feed?.source==='sxdata_relay'&&feed.trade_date===day&&feed.series?.[id];
   const price=estimate.price;
   if(estimate.estimate_phase==='intraday'&&now-at<=180000&&Number.isFinite(price)&&price>0&&
      Array.isArray(items)&&now<close&&(now<noon||now>=pm)){
    let nearest=30001,prior;
    // The relay publishes one sample per minute. Stop at the edge of the
    // comparison window without allocating or sorting the day's curve.
    for(let i=items.length-1;i>=Math.max(0,items.length-9);i--){
     const row=items[i];
     if(!Array.isArray(row)||!Number.isFinite(row[1])||row[1]<=0)continue;
     const then=Date.parse(row[0]);
     if(then<(at>=pm?pm:open)||then<at-330000)break;
     const distance=Math.abs(at-then-300000);
     if(distance<nearest){nearest=distance;prior=row[1];}
    }
    if(prior&&Math.abs(price/prior-1)+Number.EPSILON>=.01)return move((price/prior-1)*100,'约 5 分钟','权重股估算');
   }
  }
  if(Math.abs(change)<2)return null;
  return move(change,'当日',daily?'申万收盘':'权重股估算');
 }
 function move(value,period,basis){
  return {up:value>0,period,basis,detail:period+' '+(value>0?'+':'')+value.toFixed(2)+'%（'+basis+'）'};
 }
 window.GuanlanIndustries={labels,types,kind,label,load,decode,movement,moveRule};
})();
