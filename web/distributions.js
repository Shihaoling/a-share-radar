// One small shard per open detail. Never fetch a third party from a reader's browser.
const style=document.createElement('link');
style.rel='stylesheet';style.href='/distributions.css?v=e0a6df5e2d01f9d7';document.head.append(style);

const unit={CNY:'元',HKD:'港元',USD:'美元',JPY:'日元',SGD:'新加坡元',CAD:'加元',EUR:'欧元',AUD:'澳元',GBP:'英镑'};
const sources={primary:'分红实施公告',cn:'东方财富 · 分红送配',hk:'东方财富 · 港股分红',fund:'天天基金 · 基金分红'};
const missing={price:'参考价格待更新',partial:'历史记录待补齐',currency:'币种未对齐',units:'期间发生送转',empty:'期内未见现金分红'};
const value=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:8});
const pct=n=>Number.isFinite(n)?(n>0&&n<.005?'<0.01%':n.toFixed(2)+'%'):'—';
const day=d=>typeof d==='string'&&/^\d{4}-\d\d-\d\d$/.test(d);
const positive=n=>Number.isFinite(n)&&n>0;
const validPair=pair=>Array.isArray(pair)&&day(pair[0])&&positive(pair[1]);
function el(tag,cls,text){
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  if(text!=null)n.textContent=text;
  return n;
}
function button(text,fn){
  const b=el('button','',text);b.type='button';b.onclick=fn;return b;
}
function interest(label,number,foot){
  const item=el('div','cash-tile');
  item.append(el('span','',label),el('b','',number),el('small','',foot));
  return item;
}
function dateItem(label,stamp){
  const n=el('div','cash-date');
  n.append(el('span','',label),el('b','',stamp||'数据暂缺'));
  return n;
}
function validate(packet,kind,code){
  const data=packet?.items?.[code];
  if(packet?.schema_version!==1||packet.kind!==kind||!day(packet.as_of)||!data||!Array.isArray(data.events))throw Error('distributions');
  const check=data.events.every(r=>day(r?.ex)&&positive(r.cash)&&Object.hasOwn(sources,r.source)&&
    (!r.record||day(r.record))&&(!r.pay||day(r.pay))&&(!r.ann||day(r.ann))&&
    (r.rate==null||validPair(r.prior)&&r.prior[0]<r.ex&&Number.isFinite(r.rate)));
  if(!check||data.trailing&&(!validPair(data.anchor)||!positive(data.trailing.cash)||!Number.isFinite(data.trailing.rate)))throw Error('cash rows');
  return data;
}
function draw(host,kind,code,packet){
  const data=validate(packet,kind,code);
  const fund=kind==='fund',nav=code.endsWith('.OF'),hk=code.endsWith('.HK'),per=fund?'每份':'每股';
  const market=fund?'fund':hk?'hk':'cn',windowInfo=packet.windows?.[market];
  const asOf=packet.as_of,years=(windowInfo?.years||[]).filter(y=>y<=Number(asOf.slice(0,4)));
  const srcDay=windowInfo?.updated||asOf;
  const coverage=(years.length?years[0]+' 年起 · ':'')+'更新于 '+srcDay;
  const events=data.events,done=events.filter(e=>e.ex<=asOf),plans=events.filter(e=>e.ex>asOf).reverse();
  const current=done[0],next=plans[0],rolling=data.trailing;
  const ccy=fund&&data.currency!=='CNY'?'':data.currency;
  const money=(n,c=ccy)=>value.format(n)+(unit[c]||c||'');
  const price=nav?'单位净值':'价格',priorName=nav?'净值':'收盘价',ex=hk?'除净日':'除息日',pay=fund?'发放日':'派息日';
  const head=el('div','cash-heading'),title=el('h3','','现金分红');
  head.append(title);
  host.className='cash-info';host.dataset.code=code;host.setAttribute('aria-label',code+' 现金分红');
  host.replaceChildren(head);
  if(!events.length){
    host.classList.add('cash-empty');
    head.append(el('span','',data.reason==='uncertain'?'暂无可核对的现金分红记录':'收录期间未见现金分红记录'),
                el('small','',coverage));
    return;
  }
  if(!fund){
    const name=document.querySelector('#asset-title')?.textContent?.trim();
    head.append(el('span','cash-owner',name&&name!=='研究详情'?name+' · '+code:code));
  }
  const detail=el('div','cash-history');detail.hidden=true;
  let opened=false;
  const more=button('分红明细 '+events.length+' 笔',()=>{
    if(!opened){buildHistory();opened=true;}
    detail.hidden=!detail.hidden;
    more.setAttribute('aria-expanded',String(!detail.hidden));
    more.textContent=detail.hidden?'分红明细 '+events.length+' 笔':'收起明细';
  });
  more.setAttribute('aria-expanded','false');
  head.append(more);
  if(next){
    const note=el('div','cash-upcoming');
    note.append(el('b','',hk?'即将除净':'即将除息'),el('span','',next.ex+' · '+per+' '+money(next.cash,next.ccy)+
      (next.record?' · 登记 '+next.record:'')+(next.pay?' · '+pay+' '+next.pay:'')));
    host.append(note);
  }
  if(current){
    const stats=el('div','cash-stats');
    const anchor=data.anchor;
    const ref=validPair(anchor)?anchor[0]+' '+price+' '+money(anchor[1]):'';
    stats.append(interest('近 12 个月分红率'+(rolling?.special?' · 含特别股息':''),pct(rolling?.rate),
      rolling?rolling.count+' 笔 · '+per+(rolling.adjustments?'折算合计 ':'合计 ')+money(rolling.cash):missing[data.reason]||'暂不可用'));
    const concurrent=done.filter(r=>r.ex===current.ex);
    const label=concurrent.length>1?'同日 '+concurrent.length+' 笔，详见明细':current.pay>asOf?'待发放':current.period==='特别分配'?'特别股息':fund?'基金实际派息':'现金股息';
    stats.append(interest('最近一笔 · '+per,money(current.cash,current.ccy),label));
    const single=interest('单次分红率',pct(current.rate),current.prior?
      current.prior[0]+' '+priorName+' '+money(current.prior[1]):
      (!ccy||current.ccy&&current.ccy!==ccy?'币种未对齐':'缺少除息前'+price));
    stats.append(single);
    const dates=el('div','cash-dates');
    if(!hk||current.record)dates.append(dateItem('权益登记日',current.record));
    dates.append(dateItem(ex,current.ex),dateItem(pay,current.pay));
    host.append(stats,dates);
    if(rolling)host.append(el('p','cash-asof','按'+ex+'统计至 '+anchor[0]+' · '+(nav?'净值':price)+' '+money(anchor[1])));
    else if(ref&&data.reason==='empty')host.append(el('p','cash-asof','参考日 '+anchor[0]));
    if(rolling?.special||rolling?.rate>=30)host.append(el('p','cash-asof','按历史派现金额与参考价折算，不含价格涨跌，不能代表投资回报。'));
  }
  host.append(detail);
  function buildHistory(){
    const meta=el('div','cash-breakdown');
    const singleSource=events.every(e=>e.source===events[0].source);
    const origin=singleSource?sources[events[0].source]:'';
    meta.append(el('small','',coverage));
    let selected='',limit=8;
    const table=el('div','cash-ledger');
    const pick=el('select','');pick.setAttribute('aria-label','按除息年份查看现金分红');
    const option=(id,label)=>{const o=el('option','',label);o.value=id;pick.append(o);};
    option('','全部年份');
    for(const y of new Set(events.map(e=>e.ex.slice(0,4))))option(y,y+' 年');
    pick.onchange=()=>{selected=pick.value;limit=8;renderRows();};
    if(pick.options.length>2)meta.append(pick);
    detail.append(meta);
    const annual=new Map();
    const safe=ccy&&!rolling?.adjustments&&done.every(e=>!e.shift&&(!e.ccy||e.ccy===ccy));
    if(safe)for(const item of done){
      const yr=item.ex.slice(0,4);annual.set(yr,(annual.get(yr)||0)+item.cash);
    }
    if(annual.size>1){
      const chart=el('div','cash-chart'),legend=el('p','cash-asof');
      const points=[...annual].reverse(),peak=Math.max(...annual.values());
      legend.textContent='按除息年份合计 · '+per+'现金分红';
      const cells=[];
      points.forEach(([year,total])=>{
        const b=button('',()=>{pick.value=selected===year?'':year;pick.onchange();});
        const text=year+' 年 · '+per+money(total);
        b.setAttribute('aria-label',text);b.title=text;
        const line=el('span',''),bar=el('i','');
        bar.style.height=Math.max(3,total/peak*100)+'%';
        line.append(bar);b.append(line,el('small','',year.slice(2)));
        b.onpointerenter=b.onfocus=()=>{legend.textContent=text;};
        b.onpointerleave=b.onblur=()=>{legend.textContent=annual.has(selected)?selected+' 年 · '+per+money(annual.get(selected)):'按除息年份合计 · '+per+'现金分红';};
        cells.push([year,b]);chart.append(b);
      });
      detail.append(legend,chart);
      pick.onchange=()=>{
        selected=pick.value;limit=8;renderRows();
        cells.forEach(([key,b])=>b.setAttribute('aria-pressed',String(selected===key)));
        legend.textContent=annual.has(selected)?selected+' 年 · '+per+money(annual.get(selected)):'按除息年份合计 · '+per+'现金分红';
      };
    }
    function renderRows(){
      const rows=events.filter(e=>!selected||e.ex.startsWith(selected));
      table.replaceChildren();
      for(const r of rows.slice(0,limit)){
        const entry=el('div','cash-entry');
        const body=el('div','cash-main');
        const amount=el('strong','',per+' '+money(r.cash,r.ccy));
        const when=el('span','',ex+' '+r.ex);
        if(r.ex>asOf)when.append(el('small','',' · 待除息'));
        body.append(when,amount,el('b','',r.rate!=null?'分红率 '+pct(r.rate):r.ex>asOf?'待除息':'分红率暂缺'));
        const fields=[r.record?'登记 '+r.record:null,pay+' '+(r.pay||'数据暂缺'),
          r.prior?r.prior[0]+' '+priorName+' '+money(r.prior[1]):null,
          r.original?'原币 '+money(r.original[1],r.original[0]):null,
          r.period?(day(r.period)?'报告期 '+r.period:(r.fiscal_year?r.fiscal_year+' 财年 · ':'')+r.period):null,
          r.ann?'公告 '+r.ann:null,singleSource?null:sources[r.source].split(' · ')[0]];
        const dates=el('small','cash-notes');
        for(const text of fields)if(text)dates.append(el('span','',text));
        entry.append(body,dates);table.append(entry);
      }
      if(limit<rows.length){
        const nextRows=button('再看 '+Math.min(8,rows.length-limit)+' 笔',()=>{limit+=8;renderRows();});
        table.append(nextRows);
      }
    }
    renderRows();
    const formula='单次分红率 = '+per+'现金 ÷ 除息前最近'+(nav?'单位净值':'未复权收盘价')+
      '。近 12 个月按'+ex+'统计，用期间'+per+'现金合计除以标注日的'+price+'。';
    const note=fund?'仅含该份额的分红，持仓及跟踪指数的股息率另列。':hk?'按公告币种展示，币种不一致时不折算。':'A 股按税前现金计算。';
    const adjusted=rolling?.adjustments?.length?'送转已按当前股数折算（'+rolling.adjustments.map(([d,r])=>d+' 每 10 股增加 '+value.format(r*10)+' 股').join('，')+'）。':'';
    detail.append(table,el('p','cash-asof',formula+adjusted+note));
    if(origin)detail.append(el('p','cash-asof','来源 · '+origin));
    if(!ccy)detail.append(el('p','cash-asof','该份额未核实派息币种，仅展示披露金额。'));
  }
}

function shortcut(host,kind) {
  const fund=kind==='fund',dialog=host.closest('dialog');
  const place=fund?dialog?.querySelector('.fund-detail-head'):document.querySelector('#asset-detail .identity');
  if(!place)return;
  let jump=place.querySelector('.cash-jump');
  if(!jump){
    jump=el('button','cash-jump'+(fund?'':' member-jump'),fund?'分红':'现金分红 ↓');
    jump.type='button';jump.setAttribute('aria-label','查看现金分红');
    const anchor=place.querySelector(fund?'[data-ask-fund]':'#ownership-link');
    place.insertBefore(jump,anchor);
  }
  jump.onclick=()=>{
    if(!host.isConnected)return;
    if(dialog){
      const inner=host.closest('.fund-detail-body');
      const view=inner?.scrollHeight>inner?.clientHeight+1?inner:dialog;
      const top=Math.max(place.getBoundingClientRect().bottom,view.getBoundingClientRect().top);
      view.scrollTop+=host.getBoundingClientRect().top-top-12;
    }else host.scrollIntoView({block:'start',behavior:'instant'});
    host.tabIndex=-1;host.focus({preventScroll:true});
  };
}

export function mount(host,kind,code,read) {
  if(!/^(?:\d{5}\.HK|\d{6}\.(?:SH|SZ|BJ|OF))$/.test(code)||!['stock','fund'].includes(kind)){host.hidden=true;return;}
  if(!host.isConnected)return;
  shortcut(host,kind);
  const url='/data/cash-dividends/'+kind+'/'+code.split('.')[0].slice(-3)+'.json';
  function load(force=false){
    host.textContent='正在读取现金分红…';
    read(url,force).then(data=>{if(host.isConnected)draw(host,kind,code,data);}).catch(()=>{
      if(!host.isConnected)return;
      const retry=button('重试',()=>load(true));
      host.className='cash-info cash-empty';
      host.replaceChildren(el('strong','','现金分红'),el('span','','分红记录暂不可用'),retry);
    });
  }
  load();
}
