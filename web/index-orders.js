/* One selected mainland index. Snapshot amounts are cumulative CNY since
   open, never deltas. The older daily files contain signed net values only. */
(() => {
  'use strict';
  const names={sh000001:'上证指数',sz399001:'深证成指',sz399006:'创业板指',
    sh000300:'沪深300',sh000688:'科创50',sh000905:'中证500'};
  const venue={sh000001:'沪市',sz399001:'深市'};
  const sizes=['主力','超大单','大单','中单','小单'];
  const source='https://emdatah5.eastmoney.com/dc/zjlx/index';
  const cache=new Map();
  let active,choice=0,mode=0,watch;
  const validAmount=n=>Number.isSafeInteger(n)&&Math.abs(n)<=1e14;
  const paired=legs=>legs.length===8&&legs.every(v=>validAmount(v)&&v>=0)&&legs.some(Boolean);
  const near=(a,b)=>Math.abs(a-b)<=Math.max(65536,Math.max(Math.abs(a),Math.abs(b))*1e-6);
  const sorted=(rows,n,test)=>Array.isArray(rows)&&rows.length<=n&&rows.every((r,i)=>
    Array.isArray(r)&&(!i||r[0]>rows[i-1][0])&&test(r));
  const validTime=t=>typeof t==='string'&&/^(?:(?:09:[3-5]\d|10:[0-5]\d|11:[0-2]\d|1[34]:[0-5]\d):[0-5]\d|(?:11:30|15:00):00)$/.test(t);
  function pair(row,i,start=1){
    const k=start+2*(i-1);
    const buy=i?row[k]:row[start]+row[start+2];
    const sell=i?row[k+1]:row[start+1]+row[start+3];
    return {buy,sell,net:buy-sell};
  }
  function valid(p,code,today){
    return Object.hasOwn(names,code)&&p?.code===code&&p.schema_version===1&&p.currency==='CNY'&&p.source===source&&
      p.columns?.join() === 'main,extra,large,medium,small'&&dateKey(p.date)&&p.date<=today&&
      sorted(p.samples,484,r=>validTime(r[0])&&paired(r.slice(1)))&&
      sorted(p.history,252,r=>dateKey(r[0])&&r[0]<=p.date&&r.slice(1,6).length===5&&
        r.slice(1,6).every(validAmount)&&near(r[1],r[2]+r[3])&&
        (r.length===6||paired(r.slice(6))&&sizes.every((_,i)=>near(r[i+1],pair(r,i,6).net))));
  }
  const clock=()=>new Date(Date.now()+28800000).toISOString();
  const minute=t=>+t.slice(0,2)*60+Number(t.slice(3,5));
  const seconds=t=>minute(t)*60+Number(t.slice(6));
  const elapsed=t=>(seconds(t)-(t>='13:00'?660:570)*60)/14400;
  function lag(now,stamp){
    const pause=t=>Math.min(5400,Math.max(0,seconds(t)-41400));
    return seconds(now)-seconds(stamp)-pause(now)+pause(stamp);
  }
  function series(p,day,days,i){
    if(!p)return [];
    if(day){
      if(p.date!==day)return [];
      const rows=p.samples.map(row=>({stamp:row[0],x:elapsed(row[0]),...pair(row,i)}));
      const close=p.history.at(-1);
      if(close?.[0]===day){
        const end={stamp:'15:00:00',x:1,net:close[1+i]};
        if(close.length===14)Object.assign(end,pair(close,i,6));
        if(rows.at(-1)?.stamp===end.stamp)rows.pop();
        rows.push(end);
      }
      return rows;
    }
    const map=new Map(p.history.map(r=>[r[0],r]));
    return days.flatMap((d,j)=>{
      const row=map.get(d);
      if(!row)return [];
      return [{stamp:d,x:j/Math.max(1,days.length-1),net:row[1+i],
        ...(row.length===14?pair(row,i,6):{})}];
    });
  }
  // A minute bar represents the difference between two real cumulative
  // quotes. Keep the actual observation times instead of prorating cash.
  const sessions=[34200,46800];
  function minuteBars(packet,day,tier,now){
    if(!packet||packet.date!==day)return [];
    const close=packet.history.at(-1);
    const samples=packet.samples.filter(r=>r[0]!=='15:00:00'||close?.[0]!==day||close.length===14);
    const liveTime=now.slice(0,10)===day?seconds(now.slice(11,19)):null;
    const bars=[];
    const noon=samples.find(r=>r[0]==='11:30:00');
    for(const [part,open] of sessions.entries()){
      const anchors=[];
      let tail;
      for(const row of samples){
        const at=seconds(row[0]);
        if(at<open||at>open+7200)continue;
        const n=Math.round((at-open)/60),offset=Math.abs(at-open-60*n);
        tail={at,row,offset};
        // A missing minute boundary cannot be replaced by a mid-minute quote.
        if(offset<=15&&(!anchors[n]||offset<=anchors[n].offset))anchors[n]=tail;
      }
      for(let n=0;n<120;n++){
        const a=anchors[n],end=open+(n+1)*60;
        if(!a)continue;
        let b=anchors[n+1],partial=false;
        if(!b&&tail&&tail.at>a.at&&tail.at<end&&liveTime!==null&&
            liveTime>=tail.at&&liveTime<end+15&&liveTime-tail.at<=45){
          b=tail;partial=true;
        }
        if(!b)continue;
        const interval=b.at-a.at;
        if(interval<=0||interval>75||!partial&&interval<45)continue;
        // A provider correction to either leg is not a negative trade.
        // Verify both large-order groups before combining them as "main".
        const first=tier?2*tier-1:1,last=tier?2*tier:4;
        // The first quote is already cumulative. Include it exactly once.
        // For the afternoon use the verified morning close only with an
        // actual 13:00 anchor. Never manufacture a bar across a missing break.
        const opening=n===0&&!part;
        const restart=n===0&&part&&noon&&noon.slice(1).every((v,i)=>v<=a.row[i+1]);
        let buy=0,sell=0;
        for(let k=first;k<=last;k+=2){
          const x=b.row[k]-a.row[k],y=b.row[k+1]-a.row[k+1];
          if(x<0||y<0){buy=-1;break;}
          buy+=opening?b.row[k]:restart?b.row[k]-noon[k]:x;
          sell+=opening?b.row[k+1]:restart?b.row[k+1]-noon[k+1]:y;
        }
        if(buy<0)continue;
        const slot=part*120+n;
        const start=opening?'09:30:00':restart?'13:00:00':a.row[0];
        bars.push({slot,x:(slot+.5)/240,start,stamp:b.row[0],span:b.at-seconds(start),partial,
          opening,anchor:a.row[0],buy,sell,net:buy-sell});
      }
    }
    return bars;
  }

  function minuteSlot(reading,axis){
    const sample=reading.sample;
    if(sample&&Number.isFinite(sample.seconds)){
      // 11:30 and 13:00 share the same x but close different sessions.
      const minute=Math.floor(sample.seconds/60);
      return minute<210?Math.min(119,minute):Math.min(239,minute-90);
    }
    const t=(reading.x-axis.left)/(axis.w-axis.left-axis.right);
    return Math.min(239,Math.max(0,Math.floor(240*t+1e-8)));
  }
  function slotLabel(slot){
    const at=sessions[slot<120?0:1]/60+slot%120;
    const hm=m=>String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
    return hm(at)+'–'+hm(at+1);
  }

  // Match on the exchange clock, not array offsets. A current 10:05:45
  // snapshot must never be shown while examining a 10:05:05 price tick.
  function lookup(rows,day,reading,axis){
    if(!reading)return day||rows.at(-1)?.stamp===axis.dailyDays.at(-1)?rows.at(-1):null;
    if(!day){
      const stamp=reading.sample?.date||axis.dailyDays[Math.round((reading.x-axis.left)/
        (axis.w-axis.left-axis.right)*(axis.dailyDays.length-1))];
      return rows.find(r=>r.stamp===stamp);
    }
    const f=(reading.x-axis.left)/(axis.w-axis.left-axis.right);
    const t=reading.sample?34200+Math.floor(reading.sample.seconds):
      Math.round(f*14400)+(f>.5?39600:34200);
    const p=rows.findLast(r=>seconds(r.stamp)<=t);
    return p&&t-seconds(p.stamp)<=60?p:null;
  }
  function fmt(v){
    if(!Number.isFinite(v))return '—';
    if(v&&Math.abs(v)<500000)return num(v/1e4,1)+' 万';
    return num(v/1e8,2)+' 亿';
  }
  const stamp=t=>t.length===8&&t.endsWith(':00')?t.slice(0,5):t;

  // Recover a signed change only from a complete, independently checked
  // cumulative net series. A net figure cannot be split into two gross legs.
  function netMinutes(packet,day,tier){
    const data=packet?.minute_net,points=data?.points,close=packet?.history?.at(-1);
    if(!day||packet?.date!==day||data?.date!==day||data.method!=='pair_checked_cumulative'||
        !Object.hasOwn(names,data.verified_with)||data.verified_with===packet.code||
        !Array.isArray(points)||points.length!==240||close?.[0]!==day)return [];
    const rows=[];
    for(const [slot,row] of points.entries()){
      const label=slotLabel(slot),end=label.slice(-5);
      if(!Array.isArray(row)||row.length!==6||row[0]!==end||
          !row.slice(1).every(validAmount)||row[1]!==row[2]+row[3])return [];
      const net=row[tier+1]-(slot?points[slot-1][tier+1]:0);
      if(!validAmount(net))return [];
      rows.push({slot,x:(slot+.5)/240,start:label.slice(0,5),stamp:end,net});
    }
    return points.at(-1).slice(1).every((v,i)=>near(v,close[i+1]))?rows:[];
  }

  function minuteView(gross,nets,onlyNet=false){
    if(!nets.length)return gross;
    if(onlyNet||!gross.length)return nets;
    // Never add this mixed display together. The full exchange-clock net
    // series has its own mode, independent of the gross observation times.
    const measured=new Map(gross.map(r=>[r.slot,r]));
    return nets.map(r=>measured.get(r.slot)||r);
  }

  function drawMinutes(view,rows,emptyText,netOnly,mixed){
    const {axis,plot}=view,{left,right,w}=axis;
    const width=w-left-right,step=width/240,base=49;
    plot.hidden=false;
    plot.replaceChildren();
    const description=netOnly?'每分钟净额，红柱净流入、绿柱净流出':mixed?
      '每分钟买入和卖出，浅色单柱仅有净额':'每分钟买入和卖出';
    plot.setAttribute('aria-label',sizes[choice]+description+'，已记录 '+rows.length+' 个时段。可在上图用方向键选择。');
    const svg=s('svg',{class:'io-minute-chart',viewBox:'0 0 '+w+' 98',preserveAspectRatio:'none',
      'data-bars':rows.length,'aria-hidden':'true'});
    const max=Math.max(1,...rows.flatMap(r=>Number.isFinite(r.buy)?[r.buy,r.sell]:[Math.abs(r.net)]));
    const x=r=>left+r.x*width;
    const y=v=>base-43*v/max;
    for(const height of [6,base,92])svg.append(s('line',{x1:left,y1:height,x2:w-right,y2:height,
      class:height===base?'io-baseline':'io-rule','vector-effect':'non-scaling-stroke'}));
    const label=(text,y,tone)=>{
      const el=s('text',{x:w-right+6,y,class:tone||''});
      el.textContent=text;svg.append(el);
    };
    label('0',base+3);
    plot.append(svg);
    if(!rows.length){
      plot.append(h('span',{class:'io-empty'},emptyText));
      return;
    }
    const limit=max>=1e8?num(max/1e8,max>=1e10?0:1)+'亿':max>=10000?num(max/1e4,0)+'万':num(max,0);
    label(limit,11,'io-positive');label((netOnly?'−':'')+limit,94,'io-negative');
    // Each path is a set of independent strokes. A missing minute stays empty.
    function strokes(points,key,value,extra=''){
      const d=points.map(r=>'M'+x(r).toFixed(2)+' '+base+'V'+y(value(r)).toFixed(2)).join('');
      if(d)svg.append(s('path',{class:'io-bar-'+key+extra,d,'stroke-width':step*.82,fill:'none'}));
    }
    if(netOnly||mixed){
      const signed=rows.filter(r=>!Number.isFinite(r.buy));
      strokes(signed.filter(r=>r.net>0),'in',r=>r.net,mixed?' io-net-fill':'');
      strokes(signed.filter(r=>r.net<0),'out',r=>r.net,mixed?' io-net-fill':'');
    }
    if(!netOnly){
      for(const [key,sign] of [['buy',1],['sell',-1]]){
        const withValue=rows.filter(r=>r[key]>0);
        strokes(withValue.filter(r=>!r.partial),key,r=>sign*r[key]);
        strokes(withValue.filter(r=>r.partial),key,r=>sign*r[key],' io-building');
      }
    }
    const highlight=s('g',{visibility:'hidden'});
    const vertical=s('path',{class:'io-guide',d:'M0 0V98','vector-effect':'non-scaling-stroke'});
    const dots=['buy','sell','net'].map(k=>s('circle',{class:'io-dot-'+k,r:2.8}));
    highlight.append(vertical,...dots);svg.append(highlight);
    view.mark=(r,reading)=>{
      highlight.setAttribute('visibility',reading?'visible':'hidden');
      if(!reading)return;
      highlight.setAttribute('transform','translate('+reading.x+' 0)');
      for(const dot of dots){
        const signed=dot===dots[2],visible=r&&signed===!Number.isFinite(r.buy);
        dot.setAttribute('visibility',visible?'visible':'hidden');
        if(visible){
          dot.setAttribute('cx',x(r)-reading.x);
          dot.setAttribute('cy',y(signed?r.net:dot===dots[0]?r.buy:-r.sell));
          if(signed)dot.setAttribute('class',r.net>0?'io-positive':r.net<0?'io-negative':'io-dot-net');
        }
      }
    };
  }

  function draw(view,rows){
    const {plot,axis,day}=view;
    plot.replaceChildren();
    const gross=rows.filter(r=>r.buy!==undefined);
    const points=day?gross:rows;
    // A single verified close is a balance bar, never a fabricated day curve.
    plot.hidden=points.length<2;
    if(plot.hidden)return;
    const {w,left,right}=axis;
    const rightX=w-right, width=rightX-left, x=r=>left+r.x*width;
    const base=30;
    const svg=s('svg',{viewBox:'0 0 '+w+' 60',preserveAspectRatio:'none','aria-hidden':'true'});
    const max=Math.max(1,...points.map(r=>day?Math.max(r.buy,r.sell):Math.abs(r.net)));
    const y=v=>base-v/max*25;
    const line=(name,d)=>s('path',{class:'io-'+name,d,fill:'none','vector-effect':'non-scaling-stroke'});
    const label=(v,yy,tone)=>{
      const a=s('text',{x:rightX+6,y:yy,class:tone||''});
      a.textContent=(v===0?'0':num(v/1e8,Math.abs(v)<100000000?2:0)+'亿');svg.append(a);
    };
    svg.append(line('baseline','M'+left+' '+base+'H'+rightX));
    if(day){
      // Comparable positive magnitudes on opposite sides of the same baseline.
      // This keeps close-to-balanced cumulative buys and sells distinguishable.
      label(max,11,'io-positive');label(0,33);label(max,56,'io-negative');
      for(const key of ['buy','sell']){
        const direction=key==='buy'?1:-1;
        const d=points.map((p,i)=>(i?'L':'M')+x(p).toFixed(2)+' '+y(direction*p[key]).toFixed(2)).join(' ');
        svg.append(s('path',{class:key==='buy'?'io-positive':'io-negative',opacity:.13,
          d:d+'L'+x(points.at(-1))+' '+base+'H'+x(points[0])+'Z'}),line(key,d));
      }
    }else{
      label(max,11);label(-max,56);
      const bw=Math.min(9,width/axis.dailyDays.length*.68);
      for(const r of rows){
        const top=y(r.net);
        svg.append(s('rect',{class:r.net>=0?'io-positive':'io-negative',x:x(r)-bw/2,
          y:Math.min(base,top),width:bw,height:Math.abs(top-base),rx:Math.min(1.4,bw/3)}));
      }
    }
    const guide=s('g',{visibility:'hidden'});
    const hair=line('guide','M0 0V59');
    const dots=(day?['buy','sell']:['net']).map(k=>s('circle',{class:'io-dot-'+k,r:2.8}));
    guide.append(hair,...dots);
    svg.append(guide);plot.append(svg);
    view.mark=(r,reading)=>{
      guide.setAttribute('visibility',reading?'visible':'hidden');
      if(!reading)return;
      guide.setAttribute('transform','translate('+reading.x+' 0)');
      dots.forEach((dot,i)=>{
        const v=day?(i?r?.sell:r?.buy):r?.net;
        dot.setAttribute('visibility',Number.isFinite(v)?'visible':'hidden');
        if(Number.isFinite(v)){dot.setAttribute('cy',y(day&&i?-v:v));dot.setAttribute('cx',x(r)-reading.x);}
      });
    };
  }

  function explanation(code,day,perMinute,netOnly,mixed){
    const intro='东方财富 '+(venue[code]?venue[code]+'整体口径。':names[code]+'口径。')+
      '主力为超大单与大单之和。';
    if(netOnly)return intro+'红柱向上表示本分钟净流入，绿柱向下表示净流出。'+
      '用相邻分钟末的累计净额相减，第一根柱包含开盘成交。分时与收盘数据分别取整，合计可能略有差异。';
    if(!day)return intro+'柱形为每日净额。仅有净额的日期不推算买卖额。';
    if(!perMinute)return intro+'买入和卖出自开盘累计，净额为买入减卖出。金额分别四舍五入。';
    return intro+'红柱向上为买入，绿柱向下为卖出。相邻实采累计额相减，首分钟包含开盘累计额。'+
      (mixed?'浅色单柱仅表示该分钟的净流入或净流出。采样时间与整分钟可能相差数秒，逐分核对请切换到「分钟净额」。':
        '正在形成的柱只计至最新采样，缺采或金额回退时留空。');
  }

  function paint(view){
    if(active!==view||!view.host.isConnected)return;
    if(window.GuanlanGesture?.hold(view.host,()=>paint(view)))return;
    const {code,day,axis,price,plot,stampText,hint,buttons,metrics,ratio}=view;
    const book=cache.get(code),now=clock(),perMinute=!!day&&mode!==1;
    const all=series(book?.packet,day,axis.dailyDays,choice);
    const gross=perMinute?minuteBars(book?.packet,day,choice,now):all;
    const nets=day?netMinutes(book?.packet,day,choice):[];
    const showNet=!!nets.length&&!!book?.packet?.samples?.length&&
      (perMinute?gross:minuteBars(book?.packet,day,choice,now)).length>0;
    const selected=mode===2&&!showNet?0:mode;
    const rows=perMinute?minuteView(gross,nets,selected===2):all;
    const netOnly=perMinute&&rows===nets&&!!rows.length;
    const mixed=perMinute&&!netOnly&&rows.length>gross.length;
    const latest=rows.at(-1),lastQuote=all.at(-1);
    const closeOnly=perMinute&&!latest&&all.length===1&&lastQuote?.stamp==='15:00:00';
    const bySlot=perMinute&&new Map(rows.map(r=>[r.slot,r]));
    buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===choice)));
    view.modes.forEach((b,i)=>{
      b.hidden=i===2&&!showNet;
      b.setAttribute('aria-pressed',String(i===selected));
    });
    view.host.toggleAttribute('data-minute',perMinute);
    view.host.toggleAttribute('data-net-only',netOnly);
    view.info.textContent=explanation(code,day,perMinute,netOnly,mixed);
    view.legend.hidden=!perMinute||!latest;
    view.legend.textContent=view.legend.hidden?'':mixed?
      '买卖双向 '+gross.length+' 分钟   浅色单柱仅有净额 '+(rows.length-gross.length)+' 分钟':
      (netOnly?'分钟净额':'买卖双向')+' 已记录 '+rows.length+' 个时段';
    view.readings.hidden=perMinute&&!latest;
    // The first paint runs before the observer starts the read.
    const loading=perMinute&&!latest&&!book?.packet&&!book?.failed;
    view.host.setAttribute('aria-busy',String(loading));
    view.mark=null;
    if(perMinute){
      const empty=loading?'正在读取分钟数据…':book?.failed&&!lastQuote?'分钟资金暂不可用':
        closeOnly?'当日暂无分钟记录，可切换到「累计」查看收盘数据':
        day<now.slice(0,10)||now.slice(11,16)>='15:00'?'当日缺少连续的分钟采样':
        '等待相邻两次资金采样';
      drawMinutes(view,rows,empty,netOnly,mixed);
    }else{
      plot.setAttribute('aria-label',day?'累计买入与卖出分时，跟随上方行情图':'逐日资金净额，跟随上方行情图');
      draw(view,rows);
    }
    const displayTime=latest?.stamp||lastQuote?.stamp;
    const delayed=day&&!netOnly&&displayTime&&day===now.slice(0,10)&&!displayTime.startsWith('15:00')&&
      lag(now.slice(11,19),displayTime)>90;
    const show=reading=>{
      const slot=perMinute&&reading?minuteSlot(reading,axis):null;
      const r=perMinute?(reading?bySlot.get(slot):latest):lookup(rows,day,reading,axis);
      view.mark?.(r,reading);
      const missing=!!reading&&!r;
      const both=Number.isFinite(r?.buy);
      const net=r?.net;
      stampText.textContent=perMinute?
        r?r.start+'–'+r.stamp:missing?slotLabel(slot):'':
        r?(day?'累计至 ':'')+stamp(r.stamp):'';
      let message='';
      if(missing)message=perMinute?'该分钟未采集':day?'该时点未采集':'该日未采集';
      else if(!latest)message=book?.loading?'读取中…':book?.failed?'暂不可用':day?'等待当日资金':'暂无同期数据';
      else if(!r)message='等待当日资金';
      else if(!both)message=selected===2?'分钟净额':'仅有净额';
      else if(!reading&&delayed)message='更新延迟';
      else if(r.partial)message=r.opening?'含开盘 形成中':'形成中';
      else if(perMinute&&r.opening)message='含开盘累计';
      else if(!reading&&day&&latest.stamp==='15:00:00'&&book.packet.history.at(-1)?.[0]!==day)message='待核对';
      else if(perMinute&&r.span!==60)message=r.span+' 秒';
      hint.textContent=message;
      hint.classList.toggle('io-warn',missing||!!delayed&&!reading||!!book?.failed&&!latest);
      const values=[r?.buy,r?.sell,net];
      metrics.forEach(({value,label},i)=>{
        const n=i===2&&Number.isFinite(net)?Math.abs(net):values[i];
        value.textContent=fmt(n);
        value.title=Number.isSafeInteger(n)?num(n,0)+' 元':'';
        if(i===2){
          label.textContent=net<0?'净流出':net>0?'净流入':'净额';
          value.className=net<0?'io-down':net>0?'io-up':'';
        }
      });
      const total=both&&r.buy+r.sell;
      ratio.hidden=perMinute||!total;
      if(!perMinute&&total){
        const pct=r.buy/total*100;
        ratio.firstChild.style.width=pct+'%';
        ratio.title='买入占比 '+num(pct,1)+'% 卖出占比 '+num(100-pct,1)+'%';
      }
    };
    if(price)price.sync=show;
    show(price?.reading);
  }

  function alignChart(view){
    const {price,plot}=view;
    function measure(){
      view.alignFrame=0;
      if(!view.host.isConnected)return;
      const vb=price.viewBox.baseVal;
      const w=vb.height&&Math.min(price.clientWidth,price.clientHeight*vb.width/vb.height);
      if(w>0&&plot.style.width!==w+'px')plot.style.width=w+'px';
    }
    if(typeof ResizeObserver!=='function'){measure();return;}
    // Updating the money-flow chart changes the neighboring index rail's
    // height. Do not force layout or change styles in a delivery callback.
    view.observer=new ResizeObserver(()=>{
      if(!view.alignFrame)view.alignFrame=requestAnimationFrame(measure);
    });
    view.observer.observe(price);
  }

  function mount(host){
    const root=host.closest('#overview-trend'),code=root?.dataset.asset;
    if(!Object.hasOwn(names,code)){host.hidden=true;return;}
    if(active)detach(active.host);
    const day=host.dataset.day;
    const price=root.querySelector('.chart-body svg.chart');
    const axis=price?.axis||{dailyDays:[],w:620,left:8,right:56};
    const stampText=h('span'),hint=h('span');
    const heading=h('strong',{},(venue[code]||names[code])+'资金');
    const info=h('div',{class:'io-info',hidden:true});
    const detail=h('button',{type:'button',class:'io-detail','aria-expanded':'false',
      'aria-label':'资金统计口径',title:'资金统计口径',onClick:()=>{
        info.hidden=!info.hidden;detail.setAttribute('aria-expanded',String(!info.hidden));
      }},'i');
    const buttons=sizes.map((name,i)=>h('button',{type:'button','data-overview-focus':true,
      id:'index-size-'+i,onClick:()=>{if(choice!==i){choice=i;paint(view);}}},name));
    const modes=day?['1 分钟','累计','分钟净额'].map((name,i)=>h('button',{type:'button',
      id:'index-cash-mode-'+i,'data-overview-focus':true,
      onClick:()=>{if(mode!==i){mode=i;paint(view);}}},name)):[];
    const toggle=day?h('div',{class:'order-tabs io-modes',role:'group','aria-label':'资金统计周期'},modes):null;
    const controls=h('div',{class:'order-tabs io-sizes',role:'group','aria-label':'资金订单档位'},buttons);
    const metrics=['买入','卖出','净额'].map(name=>({label:h('span',{},name),value:h('strong',{},'—')}));
    const ratio=h('div',{class:'io-ratio','aria-hidden':'true',hidden:true},h('i'));
    const plot=h('div',{class:'io-plot','data-price-plot':true,hidden:true,role:'img',
      'aria-label':day?'累计买入与卖出分时，跟随上方行情图':'逐日资金净额，跟随上方行情图'});
    const readings=h('div',{class:'io-readings'},day?h('div',{class:'io-clock'},stampText,hint):null,
      h('div',{class:'io-amounts'},metrics.map(({label,value})=>h('div',{},label,value))));
    const legend=h('div',{class:'io-legend',hidden:true});
    const view=active={host,code,day,price,axis,stampText,hint,buttons,modes,metrics,ratio,plot,readings,info,legend};
    host.setAttribute('role','group');host.setAttribute('aria-label',names[code]+'资金流向');
    host.replaceChildren(
      h('div',{class:'io-header'},h('div',{class:'io-title'},heading,detail,day?null:[stampText,hint]),toggle,controls),
      info,readings,ratio,plot,legend);
    if(price&&axis.inspect){
      alignChart(view);
      const move=e=>{
        if(e.isPrimary===false||plot.querySelector('.io-empty'))return;
        const rect=plot.getBoundingClientRect();
        if(!rect.width)return;
        const x=(e.clientX-rect.left)/rect.width*axis.w;
        if(e.pointerType!=='touch'&&(x<axis.left||x>axis.w-axis.right))axis.hide();
        else axis.inspect(Math.max(axis.left,Math.min(axis.w-axis.right,x)));
      };
      plot.addEventListener('pointermove',move);
      plot.addEventListener('pointerdown',move);
      plot.addEventListener('pointerleave',e=>{if(e.pointerType!=='touch')axis.hide();});
      plot.addEventListener('pointercancel',axis.hide);
    }
    document.addEventListener('visibilitychange',schedule);
    window.addEventListener('pageshow',schedule);
    window.addEventListener('pagehide',cancel);
    if(window.IntersectionObserver){
      view.viewport=new IntersectionObserver(([entry])=>{
        if(active!==view)return;
        view.nearby=entry.isIntersecting;
        schedule();
      },{rootMargin:'480px 0px'});
      view.viewport.observe(host);
    }else schedule();
    paint(view);
  }
  function cancel(){clearTimeout(watch);watch=null;}
  function schedule(){
    cancel();
    if(document.hidden||!active||active.nearby===false||!active.host.isConnected)return;
    watch=setTimeout(schedule,orderCheckDelay(cache.get(active.code)?.next));
    refresh();
  }
  function detach(host){
    if(active?.host!==host)return;
    active.observer?.disconnect();
    active.viewport?.disconnect();
    if(active.alignFrame)cancelAnimationFrame(active.alignFrame);
    if(active.price)active.price.sync=null;
    cancel();
    document.removeEventListener('visibilitychange',schedule);
    window.removeEventListener('pageshow',schedule);
    window.removeEventListener('pagehide',cancel);
    active=null;
  }

  function current(packet,p){
    if(!packet||p.date!==packet.date)return !packet||p.date>packet.date;
    return (p.source_time||'')>=(packet.source_time||'');
  }
  // Temporary browser observations fill a missing half-minute only. The
  // server wins on recovery, including corrected amounts and closing data.
  const halfSlot=r=>Math.floor((seconds(r[0])+15)/30);
  function mergeLocal(packet,local){
    if(!local||local.date!==packet.date||local.code!==packet.code)return packet;
    const slots=new Map(local.samples.map(r=>[halfSlot(r),r]));
    for(const row of packet.samples)slots.set(halfSlot(row),row);
    if(slots.size===packet.samples.length)return packet;
    const samples=[...slots.values()].sort((a,b)=>seconds(a[0])-seconds(b[0]));
    const source_time=samples.at(-1)[0]>(packet.samples.at(-1)?.[0]||'')?local.source_time:packet.source_time;
    return {...packet,samples,source_time};
  }
  async function refresh(){
    if(document.hidden||!active?.host.isConnected||active.nearby===false)return;
    const {code}=active,at=clock(),today=at.slice(0,10);
    const book=cache.get(code)||{};
    const busy=expectedIndexSession('CN')===today&&
      (at.slice(11,16)<='11:33'||at.slice(11,16)>='13:00'&&at.slice(11,16)<='15:06');
    if(book.loading||book.next>Date.now()&&book.day===today&&(!busy||book.next-Date.now()<15000))return;
    book.loading=true;book.day=today;cache.set(code,book);
    try{
      const response=await (typeof readIndexOrders==='function'?readIndexOrders(code):
        fetchPublished('/data/capital-flows/index-orders-'+code+'.json',{credentials:'omit',cache:'no-cache'},6500));
      if(!response?.ok)throw Error();
      const p=await response.json();
      if(!valid(p,code,today))throw Error();
      if(current(book.cloud,p))book.cloud=p;
      if(book.local?.date<today)book.local=null;
      if(current(book.packet,p))book.packet=mergeLocal(p,book.local);
      book.failed=false;
    }catch{book.failed=true;}
    finally{
      book.loading=false;
      book.next=Date.now()+(busy?14000:book.failed?58000:240000);
    }
    if(active?.code===code&&!document.hidden){
      paint(active);
      if(busy&&needs(today,Date.now()))window.GuanlanFlowPlot?.requestQuote?.();
    }
  }
  // Only a visible, stale intraday pane is eligible. Share the existing
  // read-only, credential-free fallback with the two-exchange reader.
  function needs(day,now){
    if(!active?.host.isConnected||document.hidden||active.day!==day)return false;
    const book=cache.get(active.code);
    if(!book||book.loading||!book.next)return false;
    // The recovery condition is measured against the publisher, not our
    // temporary fallback. The shared quote reader rate-limits each request.
    const p=book.cloud,stamp=p?.date===day&&p.samples.at(-1)?.[0];
    const t=new Date(now+28800000).toISOString().slice(11,19);
    if(lag(t,stamp||'09:30:00')<=60)return false;
    const box=active.host.getBoundingClientRect();
    return box.width>0&&box.height>0&&box.top<innerHeight&&box.bottom>0;
  }
  function receive(data,day,now,legs){
    if(!needs(day,now)||!Array.isArray(data?.diff)||data.diff.length!==data.total||data.total>60)return;
    const {code}=active;
    const hit=data.diff.filter(r=>r.f12===code.slice(2)&&r.f13===Number(code.startsWith('sh')));
    if(hit.length!==1||hit[0].f14!==names[code])return;
    const r=hit[0],at=r.f124*1000;
    if(!Number.isSafeInteger(r.f124)||at-now>6000||now-at>60000)return;
    const iso=new Date(at+28800000).toISOString(),t=iso.slice(11,19);
    if(iso.slice(0,10)!==day||!validTime(t))return;
    const orders=legs(hit);
    const sample=[t,...['extra','large','medium','small'].flatMap(k=>[orders[k].buy,orders[k].sell])];
    const book=cache.get(code);
    const p=book.packet?.date===day?book.packet:{date:day,code,schema_version:1,currency:'CNY',
      source,columns:['main','extra','large','medium','small'],samples:[],history:book.packet?.history||[]};
    if(t<=(p.samples.at(-1)?.[0]||''))return;
    const prior=book.local?.date===day?book.local.samples:[];
    const local={code,date:day,source_time:iso.slice(0,19)+'+08:00',
      samples:[...prior.filter(r=>halfSlot(r)!==halfSlot(sample)),sample]};
    const base=book.cloud?.date===day?book.cloud:{...p,samples:[]};
    const incoming=mergeLocal(base,local);
    if(valid(incoming,code,day)){book.local=local;book.packet=incoming;paint(active);}
  }
  window.GuanlanIndexOrders={mount,detach,needs,receive};
})();
