/* A shared close-date axis for the overview and dated policy documents.
 * The public archive is fetched only after the reader requests a comparison. */
(() => {
  'use strict';
  const names={'000001.SH':'上证指数','000300.SH':'沪深300','000905.SH':'中证500',
    '399001.SZ':'深证成指','399006.SZ':'创业板指','000688.SH':'科创50'};
  const codes=Object.keys(names);
  const presets=[['d5','5日'],['d10','10日'],['d20','20日'],[1,'1月'],[3,'3月'],[12,'1年'],[36,'3年'],[60,'5年'],[120,'10年'],['all','2015以来']];
  const iso=d=>d.toISOString().slice(0,10);
  const isDate=d=>typeof d==='string'&&/^20\d\d-\d\d-\d\d$/.test(d)&&Number.isFinite(Date.parse(d))&&iso(new Date(d))===d;
  const signed=x=>(x>0?'+':'')+x.toFixed(2)+'%';
  const integer=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2,minimumFractionDigits:2});
  let archive, reading, until=0, card, requested;
  const view={active:false, selected:[],period:12,from:'',to:'',hover:'',rank:'change',asc:false};
  function monthsBefore(day,n){
    const d=new Date(day), y=d.getUTCFullYear(), m=d.getUTCMonth()-n;
    return iso(new Date(Date.UTC(y,m,Math.min(d.getUTCDate(),new Date(Date.UTC(y,m+1,0)).getUTCDate()))));
  }
  function parse(body){
    if(body?.schema_version!==1||body.source!=='index_daily')throw Error();
    const series={},calendar=new Set();
    for(const code of codes){
      const rows=body.series?.[code];
      if(!Array.isArray(rows)||rows.length<2||rows.length>8000)continue;
      const map=new Map();
      let prev='';
      for(const [date,close] of rows){
        if(!isDate(date)||date<=prev||!Number.isFinite(close)||close<=0)throw Error();
        map.set(date,close);calendar.add(date);prev=date;
      }
      series[code]=map;
    }
    for(const day of body.missing_sessions||[]){
      if(!isDate(day)||calendar.has(day))throw Error();
      calendar.add(day);
    }
    const dates=[...calendar].sort();
    if(dates.length<2)throw Error();
    return {series,dates};
  }
  function load(){
    if(reading)return reading;
    if(archive&&until>Date.now())return Promise.resolve(archive);
    const abort=new AbortController();
    const timer=setTimeout(()=>abort.abort(),9000);
    reading=fetch('/data/benchmark-history.json',{credentials:'omit',signal:abort.signal})
      .then(r=>{if(!r.ok)throw Error();return r.json();})
      .then(p=>{archive=parse(p);until=Date.now()+300000;return archive;})
      .finally(()=>{clearTimeout(timer);reading=null;});
    return reading;
  }
  function interval({series,dates},list,from,to){
    const valid=date=>list.every(code=>series[code]?.has(date));
    const start=dates.findIndex(date=>date>=from&&valid(date));
    let end=dates.length-1;
    while(end>start&&(dates[end]>to||!valid(dates[end])))end--;
    if(start<0||end<=start)return null;
    const axis=dates.slice(start,end+1);
    const rows=list.map(code=>{
      const map=series[code],base=map.get(axis[0]),values=axis.map(day=>map.get(day));
      const pct=values.map(x=>x===undefined?null:(x/base-1)*100);
      return {code,values,pct};
    });
    return {axis,rows};
  }
  const tone=v=>v===null?'missing':v===0?'neutral':v>0?'up':'down';
  const style=(el,code)=>{el.classList.add('bench-line-'+codes.indexOf(code));return el;};
  function ranking(h,axis,rows){
    const stats=rows.map(({code,values,pct})=>{
      let peak=0,loss=0,date='';
      for(let i=1;i<values.length;i++){
        if(values[i]===undefined){loss=null;date='缺日线';break;}
        if(values[i]>=values[peak])peak=i;
        const drop=(values[i]/values[peak]-1)*100;
        if(drop<loss){loss=drop;date=axis[peak]+' → '+axis[i];}
      }
      return {code,loss,date,change:pct.at(-1)};
    });
    const list=h('div',{class:'bench-results'});
    function order(key,label){
      return h('button',{type:'button',onClick:()=>{
        view.asc=view.rank===key&&!view.asc;
        view.rank=key;draw();
      }},label);
    }
    const change=order('change','区间涨跌幅'),loss=order('loss','最大回撤');
    function draw(){
      change.setAttribute('aria-pressed',String(view.rank==='change'));
      loss.setAttribute('aria-pressed',String(view.rank==='loss'));
      list.parentElement?.classList.toggle('asc',view.asc);
      const read=r=>r[view.rank]??(view.asc?Infinity:-Infinity);
      list.replaceChildren(...stats.slice().sort((a,b)=>(view.asc?-1:1)*(read(b)-read(a))).map(r=>
        h('div',{},style(h('span',{},names[r.code]),r.code),
          h('b',{class:tone(r.change)},signed(r.change)),
          h('span',{class:r.loss===null?'missing':''},r.loss===null?'—':signed(r.loss)),
          h('small',{},r.date))));
    }
    draw();
    return h('section',{class:'bench-rank'+(view.asc?' asc':''),'aria-label':'区间涨跌与最大回撤'},
      h('div',{},h('button',{type:'button',id:'bench-ask',onClick:()=>window.dispatchEvent(
        new CustomEvent('guanlan:ask',{detail:{question:'对比当前所选指数区间涨跌幅和最大回撤。'}}))},'问助手 ↗'),
        change,loss,h('span',{},'峰值日 → 低点日')),list);
  }
  function graph(h,s,{axis,rows},target){
    const end=axis.length-1;
    const x=i=>1000*i/end;
    let min=0,max=0;
    for(const row of rows)for(const v of row.pct)if(v!==null){min=Math.min(v,min);max=Math.max(v,max);}
    const scope=Math.max(max-min,.2), step=Math.pow(10,Math.floor(Math.log10(scope/4)));
    const tick=[1,2,2.5,5,10].map(t=>t*step).find(t=>t>=scope/5);
    const bottom=Math.floor(min/tick)*tick,top=Math.max(bottom+tick,Math.ceil(max/tick)*tick);
    const y=v=>8+224*(top-v)/(top-bottom);
    const stamp=h('time',{class:'bench-date'});
    const captions=h('div',{class:'bench-legends'});
    const labels=h('div',{class:'bench-scale','aria-hidden':'true'});
    const svg=s('svg',{viewBox:'0 0 1000 240',preserveAspectRatio:'none','aria-hidden':'true'});
    for(let i=0;i<=Math.round((top-bottom)/tick);i++){
      const v=bottom+i*tick,py=y(v);
      const span=h('span',{},Number(v.toFixed(3))+'%');
      span.style.top=py/2.4+'%';labels.append(span);
      svg.append(s('line',{class:Math.abs(v)<1e-6?'bench-zero':'bench-grid',x1:0,x2:1000,y1:py,y2:py}));
    }
    const cursor=h('span',{class:'bench-cursor'});
    const dots=[];
    const fields=rows.map(({code,pct})=>{
      let path='';
      pct.forEach((v,i)=>{if(v!==null)path+=(path?'L':'M')+x(i).toFixed(2)+' '+y(v).toFixed(2);});
      svg.append(style(s('path',{d:path,fill:'none','stroke-width':rows.length>3?1.6:2.1,
        'vector-effect':'non-scaling-stroke','stroke-linejoin':'round','stroke-linecap':'round'}),code));
      const dot=style(h('i',{class:'bench-dot'}),code);dots.push(dot);
      const value=h('span',{}),pctNode=h('b',{});
      captions.append(style(h('div',{},h('span',{},names[code]),value,pctNode),code));
      return {value,pctNode,dot};
    });
    const plot=h('div',{id:'bench-plot',class:'bench-plot',tabindex:0,role:'slider','aria-label':'逐日比较指数收盘与区间涨跌幅',
      'aria-valuemin':0,'aria-valuemax':end,'data-overview-focus':true},svg,cursor,dots);
    let index=-1;
    function move(at,keep=false){
      const next=Math.min(end,Math.max(0,at));
      view.hover=keep?axis[next]:'';
      if(next===index)return;
      index=next;stamp.textContent=axis[index];stamp.dateTime=axis[index];
      cursor.style.left=x(index)/10+'%';
      const text=[axis[index]];
      rows.forEach(({code,values,pct},j)=>{
        const {value,pctNode,dot}=fields[j],v=pct[index];
        dot.hidden=v===null;dot.style.left=cursor.style.left;
        if(v!==null)dot.style.top=y(v)/2.4+'%';
        value.textContent=v===null?'':integer.format(values[index]);
        pctNode.textContent=v===null?'未采集到数据':signed(v);
        pctNode.className=tone(v);
        text.push(names[code]+value.textContent+' '+pctNode.textContent);
      });
      plot.setAttribute('aria-valuenow',index);plot.setAttribute('aria-valuetext',text.join('，'));
    }
    const pick=e=>{
      const box=plot.getBoundingClientRect();
      if(box.width)move(Math.round(end*(e.clientX-box.left)/box.width),true);
    };
    plot.addEventListener('pointermove',pick);
    plot.addEventListener('pointerdown',pick);
    plot.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')move(end);});
    plot.addEventListener('keydown',e=>{
      const val={ArrowLeft:index-1,ArrowRight:index+1,ArrowUp:index+1,ArrowDown:index-1,
        Home:0,End:end,PageUp:index+20,PageDown:index-20}[e.key];
      if(val!==undefined){e.preventDefault();move(val,true);}
    });
    const initial=axis.indexOf(view.hover);
    move(initial<0?end:initial,initial>=0);
    const mid=axis[Math.floor(end/2)];
    target.replaceChildren(h('div',{class:'bench-stat'},h('span',{},stamp,' 收盘'),h('span',{},'较 '+axis[0]+' 收盘')),
      captions,h('div',{class:'bench-frame'},labels,plot),
      h('div',{class:'bench-axis'},h('span',{},axis[0]),h('span',{},mid),h('span',{},axis[end])),
      h('div',{class:'bench-note'},h('span',{},'共同区间 '+axis[0]+' 至 '+axis[end]+
        ' · 各指数以区间首个共同收盘日为 0%，按价格指数计算。'),
        h('span',{},'按收盘价计算最大回撤')),ranking(h,axis,rows));
  }
  function build(h,s,data,code){
    const {series,dates}=data, begin=dates[0],end=dates[dates.length-1];
    view.selected=view.selected.filter(k=>series[k]);
    if(!view.selected.length){
      const first=series[code]?code:codes.find(k=>series[k]);
      const other=first==='000300.SH'?'000001.SH':'000300.SH';
      view.selected=[first,other].filter(k=>series[k]);
    }
    const target=h('div',{class:'bench-body'});
    const btn=(id,label,fn)=>h('button',{type:'button',id:'bench-'+id,'data-overview-focus':true,onClick:fn},label);
    const choose=codes.map((k,i)=>{
      const b=style(btn('pick-'+i,names[k],()=>{
        if(view.selected.includes(k)){
          if(view.selected.length===1)return;
          view.selected=view.selected.filter(v=>v!==k);
        }else view.selected.push(k);
        refresh();
      }),k);
      b.disabled=!series[k];
      if(!series[k])b.title='暂无日线数据';
      return b;
    });
    const setPeriod=presets.map(([months,label])=>btn('period-'+months,label,()=>{
      view.period=months;refresh();
    }));
    const custom=btn('custom','自选',()=>{view.period=0;refresh();});
    const field=(id,label)=>h('input',{type:'date',id:'bench-'+id,'aria-label':label,
      'data-overview-focus':true,min:begin,max:end,onChange:e=>{
        view.period=0;view[id]=e.target.value;refresh();
      }});
    const from=field('from','起始日期'),to=field('to','结束日期');
    const datesBox=h('div',{class:'bench-dates'},h('label',{},'从',from),h('label',{},'至',to));
    function refresh(){
      view.hover='';
      choose.forEach((b,i)=>{
        const checked=view.selected.includes(codes[i]);
        b.setAttribute('aria-pressed',String(checked));
        b.setAttribute('aria-disabled',String(b.disabled||checked&&view.selected.length===1));
      });
      setPeriod.forEach((b,i)=>b.setAttribute('aria-pressed',String(view.period===presets[i][0])));
      custom.setAttribute('aria-pressed',String(!view.period));
      datesBox.hidden=!!view.period;
      if(view.period){
        view.from=view.period==='all'?begin:typeof view.period==='string'?dates.at(-1-Number(view.period.slice(1))):
          [begin,monthsBefore(end,view.period)].sort()[1];
        view.to=end;
      }
      from.value=view.from;to.value=view.to;
      if(!isDate(view.from)||!isDate(view.to)||view.from>=view.to||view.from<begin||view.to>end){
        target.replaceChildren(h('p',{role:'status'},'请选择 '+begin+' 至 '+end+' 之间的日期，结束日期应晚于起始日期。'));return;
      }
      const result=interval(data,view.selected,view.from,view.to);
      if(result&&typeof view.period==='string'&&view.period.startsWith('d')&&result.axis.length!==1+Number(view.period.slice(1)))
        target.replaceChildren(h('p',{role:'status'},'所选交易日缺少起止收盘点位，请调整指数。'));
      else if(result)graph(h,s,result,target);
      else target.replaceChildren(h('p',{role:'status'},'所选日期内共同收盘日不足两天，请扩大区间或调整指数。'));
      window.dispatchEvent(new Event('guanlan:context-change'));
    }
    card.replaceChildren(h('div',{class:'bench-toolbar'},h('h3',{class:'panel-title'},'A 股指数对比'),
      h('div',{class:'bench-period',role:'group','aria-label':'对比时段'},setPeriod,custom)),datesBox,
      h('div',{class:'bench-picks',role:'group','aria-label':'选择对比指数'},choose),target);
    refresh();
  }
  function open(h,s,code){
    if(card&&requested===archive&&archive&&until>Date.now())return card;
    if(!card)card=h('section',{class:'panel benchmark-panel',id:'bench-card','aria-label':'A 股指数对比'});
    if(reading&&card.dataset.loading)return card;
    card.dataset.loading='1';
    const box=card;
    if(!card.childElementCount)card.append(h('p',{role:'status'},'正在读取历史收盘数据…'));
    load().then(data=>{if(card===box){build(h,s,data,code);requested=data;}}).catch(()=>{
      if(card!==box)return;
      card.replaceChildren(h('p',{role:'alert'},'暂时无法读取指数日线。',
        h('button',{class:'text-button',type:'button',onClick:()=>{card.replaceChildren();until=0;open(h,s,code);}},'重试')));
    }).finally(()=>{delete box.dataset.loading;});
    return box;
  }
  function toggle(h,render){
    return h('button',{type:'button',class:'benchmark-toggle',id:'benchmark-toggle',
      'data-overview-focus':true,'aria-expanded':String(view.active),'aria-controls':'overview-indices',
      onClick:()=>{view.active=!view.active;render();}},view.active?'返回行情':'指数对比');
  }
  function context(){
    return view.active&&requested&&card?.querySelector("#bench-plot")?
      {codes:[...view.selected],from:view.from,to:view.to}:null;
  }
  window.GuanlanBenchmarks={load,open,toggle,context,get active(){return view.active;},close(){view.active=false;}};
})();
