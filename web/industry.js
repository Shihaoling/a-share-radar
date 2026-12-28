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
 window.GuanlanIndustries={labels,types,kind,label,load,decode};
})();
