/* The reader sees a dated observation before the interpretation. All values come from published receipts. */
(() => {
  'use strict';
  const view = {group:'market', selected:{}, horizon:20};
  const groups = [
    ['market','市场读数','成交、融资、估值和重要股东动向分别说明什么？'],
    ['history','历史对照','历史上和当前行情最像的几天，后来20个交易日分别涨跌多少？'],
    ['holdings','四个风向标','根据已披露的公告和两期持仓比较四个风向标，说明哪些变化可以核实。'],
    ['context','政策与海外','结合最近公布的中美经济指标、政策原文和港美收盘情况，哪些因素值得跟踪？']
  ];
  const fmt = (n, digits=2) => Number.isFinite(n) ? n.toLocaleString('zh-CN',
    {minimumFractionDigits:digits, maximumFractionDigits:digits}) : '—';
  const signed = (n,d=2) => (n>0?'+':'')+fmt(n,d);
  const short = date => date?.slice(5) || '待披露';
  const nShares = n => Math.abs(n)>=1e8 ? fmt(n/1e8)+' 亿股' : fmt(n/1e4,1)+' 万股';

  function leverageDetail(row,h) {
    const windows=row.windows||{};
    const choices=[1,5,10,20].filter(n=>{
      const w=windows[n];
      return w?.sessions===n&&w.through===row.date&&row.float_date===row.date&&
        /^\d{4}-\d{2}-\d{2}$/.test(w.start)&&w.start<w.through&&typeof w.explanation==='string'&&
        ['balance_pct','cap_pct','start_ratio','end_ratio','change_pp','start_balance','end_balance',
        'start_cap','end_cap','start_count','end_count'].every(k=>Number.isFinite(w[k]))&&
        w.start_cap>0&&w.end_cap>0&&w.start_balance>0&&w.end_balance>0&&
        Math.abs(100*w.end_balance/w.end_cap-w.end_ratio)<1e-5&&
        Math.abs(100*w.start_balance/w.start_cap-w.start_ratio)<1e-5&&
        Math.abs(w.end_ratio-w.start_ratio-w.change_pp)<1e-5;
    });
    if(!choices.length){view.financing=null;return null;}
    const body=h('div',{class:'balance-comparison',id:'financing-comparison','aria-live':'polite'});
    const controls=choices.map(n=>h('button',{type:'button',id:'financing-window-'+n,'aria-controls':body.id,
      'data-overview-focus':true,onClick:()=>show(n)},n+'日'));
    const percent=value=>Math.abs(value)<.005?'0.00%':signed(value,2)+'%';
    const money=value=>fmt(value/1e12,3)+' 万亿元';
    function show(n) {
      view.financing=n;
      controls.forEach((node,i)=>node.setAttribute('aria-pressed',String(choices[i]===n)));
      const w=windows[n],max=Math.max(.01,Math.abs(w.cap_pct),Math.abs(w.balance_pct));
      function measure(label,from,to,pct){
        const bar=h('i',{class:pct<0?'decrease':'increase'});
        bar.style.width=(Math.abs(pct)/max*49)+'%';
        return h('div',{class:'balance-line'},
          h('span',{},label),h('span',{class:'balance-values'},money(from)+' → '+money(to)),
          h('span',{class:'balance-axis','aria-hidden':'true'},bar),
          h('b',{},percent(pct)));
      }
      const delta=Math.abs(w.change_pp)<.0005?'基本持平':signed(w.change_pp,3)+' 个百分点';
      body.replaceChildren(
        h('div',{class:'balance-explained'},h('strong',{},w.explanation),
          h('span',{},w.start+' 至 '+w.through+' · '+n+' 个交易日'),
          h('span',{},'融资占比 '+fmt(w.start_ratio,3)+'% → '+fmt(w.end_ratio,3)+'%（'+delta+'）')),
        h('div',{class:'balance-measures'},measure('融资余额',w.start_balance,w.end_balance,w.balance_pct),
          measure('流通市值',w.start_cap,w.end_cap,w.cap_pct)),
        h('small',{},'沪深北融资余额 ÷ 同日 A 股样本流通市值。余额含符合条件的基金，市值样本从 '+
          fmt(w.start_count,0)+' 只到 '+fmt(w.end_count,0)+' 只。'));
    }
    show(choices.includes(view.financing)?view.financing:choices.includes(5)?5:choices[0]);
    return h('section',{class:'balance-evidence','aria-label':'融资占比变化'},
      h('div',{class:'balance-head'},h('b',{},'融资占比变化'),
        h('div',{class:'compass-switch',role:'group','aria-label':'融资比较区间'},controls)),body);
  }

  function originalsFor(packet,policy){
      return Array.isArray(policy?.documents)?policy.documents.filter(doc=>{
        if(!doc||typeof doc.title!=='string'||typeof doc.source!=='string'||typeof doc.stage!=='string'||
           !/^\d{4}-\d{2}-\d{2}$/.test(doc.date)||doc.date>packet.trade_date||doc.date<policy.window_start)return false;
        try{
          const url=new URL(doc.href);
          return ['https:','http:'].includes(url.protocol)&&!url.username&&!url.password&&!url.port&&
            url.hostname.endsWith('.gov.cn');
        }catch{return false;}
      }).slice(0,3):[];
  }

  function render(packet,h,link,details) {
    const rows=Object.fromEntries(packet.signals.map(r=>[r.id,r]));
    const close=packet.close_facts;
    const phase=close?.date&&packet.regime?.date===close.date&&Number.isFinite(packet.regime.breadth)?packet.regime:null;
    const tabs=groups.filter(([key])=>key!=='history'||phase?.comparison);
    if(!tabs.some(([key])=>key===view.group))view.group='market';
    const body=h('div',{id:'compass-body'});
    const ask=h('button',{type:'button',class:'compass-ask',id:'compass-ask','data-overview-focus':true,
      onClick:()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{
        question:view.group==='history'?groups.find(([key])=>key==='history')[2].replace('20个',view.horizon+'个'):
          view.group==='market'&&view.selected.market==='financing'&&view.financing&&rows.financing?.windows?.[view.financing]
          ?'近'+view.financing+'个交易日，融资余额和流通市值分别变化了多少？':groups.find(([k])=>k===view.group)[2]}}))},'问研究助手 ↗');
    const controls=tabs.map(([key,name])=>h('button',{type:'button',id:'compass-'+key,
      'aria-controls':'compass-body','data-overview-focus':true,
      onClick:()=>{if(view.group!==key){view.group=key;draw();}}},name));
    const head=h('div',{class:'compass-head'},h('h3',{id:'compass-title',class:'panel-title'},'市场风向标'),
      h('div',{class:'compass-switch',role:'group','aria-label':'观察角度'},controls),ask);
    function origin(row) {
      if(!row?.href||row.href==='/#overview')return null;
      return row.href.startsWith('/#') ? h('a',{href:row.href},row.source+' ↗') : link(row.source+' ↗',row.href);
    }
    function grid(items) {
      const available=items.filter(Boolean);
      if(!available.length)return h('p',{class:'panel-subtitle'},'暂无可核验的读数。');
      const evidence=h('div',{class:'compass-explainer',id:'compass-detail','aria-live':'polite'});
      const buttons=available.map(item=>h('button',{type:'button',class:'compass-metric',id:'gauge-'+item.id,
        'aria-controls':'compass-detail','data-overview-focus':true,onClick:()=>select(item)},
        h('span',{class:'compass-label'},item.label,h('time',{datetime:item.date},short(item.date))),
        h('strong',{},item.value,h('small',{},item.unit)),item.graph,h('span',{class:'compass-caption'},item.caption)));
      function select(item) {
        view.selected[view.group]=item.id;
        buttons.forEach((node,i)=>node.setAttribute('aria-pressed',String(item===available[i])));
        const extra=item.id==='financing'?leverageDetail(rows.financing,h):null;
        if(extra){
          evidence.replaceChildren(extra);
          return;
        }
        evidence.replaceChildren(h('div',{},h('span',{class:'compass-date'},item.date||'待披露'),
          h('span',{},item.text)),h('div',{class:'compass-reason'},item.note,origin(item.row)));
      }
      select(available.find(item=>item.id===view.selected[view.group])||available[0]);
      return h('div',{},h('div',{class:'compass-grid',role:'group','aria-label':'选择读数查看含义'},buttons),evidence);
    }
    const tone=n=>n>0?'up':n<0?'down':'neutral';
    function participation(){
      const total=phase.up+phase.down+phase.flat;
      const path=phase.breadth_path;
      const chart=h('div',{class:'compass-part-chart'});
      const label=h('span',{class:'compass-part-readout'});
      function read(day,v){
        label.textContent=short(day)+' 上涨占比 '+fmt(v,1)+'%';
      }
      read(phase.date,phase.breadth);
      if(Array.isArray(path)&&path.length){
        const columns=path.map(([day,v])=>{
          const bar=h('i',{'aria-hidden':'true'});
          bar.style.height=Math.min(Math.max(v,0),100)+'%';
          return h('button',{type:'button',class:'compass-part-day','data-overview-focus':true,
            id:'compass-part-'+day,'aria-label':day+' 上涨占比 '+fmt(v,1)+'%',
            onPointerenter:()=>read(day,v),onFocus:()=>read(day,v),onClick:()=>read(day,v)},
            h('span',{},bar),h('small',{},short(day)));
        });
        chart.append(label,h('div',{class:'compass-part-days',onPointerleave:()=>read(phase.date,phase.breadth)},columns));
      }
      const series=[[phase.up,'上涨','up'],[phase.flat,'平盘','neutral'],[phase.down,'下跌','down']];
      return h('section',{class:'compass-participation','aria-label':'最近收盘与市场广度'},
        h('div',{class:'compass-part-text'},
          h('div',{class:'compass-part-title'},h('span',{},phase.date+' 收盘'),h('b',{},phase.headline)),
          h('div',{class:'compass-counts'},series.map(([num,title,cls])=>h('span',{},title+' ',h('b',{class:cls},fmt(num,0))))),
          h('div',{class:'compass-breadth-track','aria-hidden':'true'},series.map(([value,,cls])=>{
            const block=h('i',{class:cls});
            block.style.width=value/total*100+'%';
            return block;
          }))),
        path?.length?chart:null,
        h('div',{class:'compass-part-note'},h('strong',{},'上证指数 ',h('span',{class:tone(phase.change)},signed(phase.change)+'%')),
          h('p',{},phase.explanation||close.text)));
    }
    function history(){
      const data=phase.comparison;
      const samples=Array.isArray(data.samples)?data.samples:[];
      const content=h('div',{class:'compass-outcomes','aria-live':'polite'});
      const options=[1,5,20];
      const period=options.map(n=>h('button',{type:'button',id:'compass-horizon-'+n,'data-overview-focus':true,
          onClick:()=>update(n)},'后 '+n+' 日'));
      const measures=[['change_5d','上证近 5 日',v=>signed(v)+'%'],['breadth_5d','5 日平均上涨面',v=>fmt(v,1)+'%'],
        ['amount_vs20','成交额相对中位数',v=>signed(v,1)+'%'],['pe','盈利样本市盈率',v=>fmt(v)+' 倍']];
      const baseline=h('div',{class:'compass-match-base'},
        h('div',{},h('b',{},'对照基准'),h('time',{datetime:phase.date},phase.date)),
        measures.map(([field,title,render])=>h('div',{},h('small',{},title),h('b',{},render(phase[field])))));
      function update(n){
        view.horizon=n;
        period.forEach((el,i)=>el.setAttribute('aria-pressed',String(n===options[i])));
        const stats=data.distribution?.[n];
        const head=h('div',{class:'compass-match-stat'},h('span',{},'上证指数后 '+n+' 个交易日'),
          stats?[h('span',{},'中位数 ',h('b',{class:tone(stats.median)},signed(stats.median)+'%')),
            h('span',{},'范围 '+signed(stats.low)+'% ～ '+signed(stats.high)+'%')]:h('span',{},'完整样本不足 3 个，暂不汇总'));
        const bound=Math.max(.01,...samples.map(r=>Math.abs(r.later?.[n]?.change||0)));
        const outcomes=samples.map((r,i)=>{
          const later=r.later?.[n],v=later?.change;
          const bar=h('i',{class:tone(v)});
          bar.style.width=(Number.isFinite(v)?Math.abs(v)*50/bound:0)+'%';
          const metadata=measures.map(([field,title,render])=>title+' '+render(r[field])).join('　');
          return h('details',{class:'compass-outcome','data-reader-key':'compass-sample-'+r.date},
            h('summary',{},h('time',{datetime:r.date},r.date),h('span',{class:'compass-through'},later?'至 '+later.through:''),
              h('span',{class:'compass-rail','aria-hidden':'true'},bar),
              h('b',{class:tone(v)},Number.isFinite(v)?signed(v)+'%':'暂无数据')),
            h('div',{},metadata,later?h('span',{},' · 截至 '+later.through):null));
        });
        content.replaceChildren(head,...outcomes);
      }
      update(view.horizon);
      const note=h('details',{class:'compass-rule','data-reader-key':'compass-rule'},h('summary',{},'如何选择对照日'),
        h('p',{},'从 '+data.from+' 起，使用当时及以前的收盘数据计算。上证 5 日涨跌幅、沪深个股 5 日平均上涨占比、当日成交额较此前 20 日同口径中位数的变化、盈利样本滚动市盈率，分别用 2、10、20 个百分点和 2 倍作为比较单位。'),
        h('p',{},'四项差异按各自单位换算，均方根不超过 1 且每项不超过 2。按距离由近到远取至多 5 个日期，彼此相隔超过 20 个交易日，剔除最近 25 个交易日。选好日期后才计算后续实际涨跌。样本会随历史补采而变动，不能据此估算未来涨跌概率。'));
      return [baseline,h('div',{class:'compass-match-head'},h('span',{},fmt(data.eligible,0)+' 个可比交易日中选出 '+samples.length+' 个相近日'),
        h('div',{class:'compass-switch',role:'group','aria-label':'选择后续观察期'},period)),content,note];
    }
    function market() {
      const {turnover:t,financing:f,valuation:v,yield_spread:y,book_value:b,styles:s}=rows;
      const hasFloat=Number.isFinite(f?.float_pct)&&(!f.ratio_date||f.float_date>=f.ratio_date);
      const baseline=t?.amount_comparison||t?.volume_comparison;
      const items=[
        t&&{id:t.id,date:t.date,label:baseline?(t.amount_comparison?'成交额较20日中位数':'成交量较20日中位数'):'沪深两市成交量',
          value:baseline?signed(baseline.vs_median_pct,1):fmt(t.volume/1e8),unit:baseline?'%':'亿股',
          caption:baseline?'近 5 日有 '+baseline.above_last_five+' 日高于中位数':'较上次 '+signed(t.change_pct)+'%',
          text:t.text,note:baseline?'以前 20 个同口径交易日的中位数为基准。持续放量和单日放量的含义不同。':'成交股数衡量交易活跃度，成交额以元计。'},
        f&&{id:f.id,date:hasFloat?f.float_date:f.ratio_date||f.date,label:hasFloat?'融资占流通市值':'融资占总市值',
          value:fmt(hasFloat?f.float_pct:f.ratio_pct),unit:'%',caption:hasFloat?(Number.isFinite(f.ratio_pct)?'总市值口径 '+fmt(f.ratio_pct)+'%'+
          (f.ratio_date!==f.float_date?' · '+short(f.ratio_date):''):'同日总市值待核对'):'同日流通市值待核对',
          text:f.text,note:'融资余额反映未偿还的融资借款。市值下降也会推高占比，需同时核对余额变化。'},
        v&&{id:v.id,date:v.date,label:v.history?'市盈率 · 三年分位':'市盈率（TTM）',value:v.history?fmt(v.history.percentile,1):fmt(v.pe_ttm),
          unit:v.history?'%':'倍',caption:v.history?'盈利样本 '+fmt(v.pe_ttm)+' 倍':'同口径历史样本不足',
          text:v.text,note:(b&&b.date===v.date?b.text:'')+'分位衡量历史相对位置，盈利预期变化也会影响估值。'},
        y&&{id:y.id,date:y.date,label:'股息率与国债利差',value:signed(y.spread_pp),unit:'个百分点',
          caption:Number.isFinite(y.spread_pp)?fmt(y.dividend_yield)+'% 股息率 · '+fmt(y.bond_yield_10y)+'% 国债':'同日样本不足',
          text:y.text,note:'用同日样本股息率减去 10 年期国债收益率。分红和股价都会变动，利差没有锁定未来回报。'}
      ];
      const check=close?.checks?.[0]||close?.text;
      return [phase?participation():check?h('p',{class:'compass-finding'},h('time',{datetime:close.date},short(close.date)+' 收盘'),check):null,
        grid(items),s?h('div',{class:'compass-footline'},h('b',{},'风格分化'),s.text):null];
    }
    function holdings() {
      const items=['companies','petrochina','huijin','social'].map(key=>{
        const row=rows[key];
        if(!row)return null;
        const base={row,id:key,date:row.date,label:key==='companies'?'上市公司公告':row.title,text:row.text};
        if(row.counts) {
          const counts=row.counts;
          return {...base,value:fmt(row.company_count,0),unit:'家公司',
            caption:'回购 '+counts['回购']+' · 增持 '+counts['增持']+' · 减持 '+counts['减持'],
            note:'统计进展和结果公告条数，同一公司可多次披露。不能据此推算净买入金额。'};
        }
        if(row.comparable) {
          const values=[row.increased,row.unchanged,row.decreased];
          const graph=h('span',{class:'compass-stack','aria-hidden':'true'},
            values.map(n=>h('i',{style:'flex-grow:'+Number(n)})));
          return {...base,value:fmt(row.comparable,0),unit:'组可比',graph,
            caption:'增 '+values[0]+' · 持平 '+values[1]+' · 减 '+values[2],
            note:'股数增加合计 '+nShares(row.added_shares)+'，减少合计 '+nShares(row.reduced_shares)+'。期末股数受送转等因素影响。'};
        }
        return {...base,value:row.company_count?fmt(row.company_count,0):row.date?'有披露':'—',unit:row.company_count?'家公司':'',
          caption:row.source,note:'只比较两期都披露的同一股票、同一持有人和同类股东表。'};
      });
      return [grid(items),h('p',{class:'compass-footline'},'按季末持仓比较，同一持有人与一只股票为一组。进出前十名不等于买入或清仓。')];
    }
    function context() {
      const facts=Array.isArray(packet.released_indicators)?packet.released_indicators:[];
      const policy=rows.policy,global=rows.external;
      const docs=originalsFor(packet,policy);
      const originals=docs.length?h('ul',{class:'compass-documents'},docs.map(doc=>
        h('li',{},h('small',{},h('time',{datetime:doc.date},short(doc.date)),[doc.topic,
          doc.draft&&doc.stage==='政策解读'?'草案解读':doc.stage,doc.regional?'区域事项':null].filter(Boolean).join(' · ')),
          link(doc.title,doc.href),h('span',{},doc.source)))):
        policy?h('div',{},h('p',{},policy.text),h('small',{},policy.date,' ',origin(policy))):'暂无近期文件';
      return h('div',{class:'compass-context'},
        h('div',{},h('div',{class:'compass-policy'},h('h4',{},'政策原文'),
          h('a',{href:'#news-policy'},'全部政策 ↗')),originals,
          global?h('div',{},h('h4',{},'港美市场'),h('p',{},global.text)):null),
        h('div',{},h('div',{class:'compass-policy'},h('h4',{},'中美经济数据'),
          h('small',{},'北京时间公布')),facts.length?facts.slice(0,6).map(item=>
          h('div',{class:'compass-macro'},
            h('div',{},h('b',{},item.name),h('time',{datetime:item.at},
              [short(item.at?.slice(0,10)),item.at?.slice(11,16)].filter(Boolean).join(' '))),
            h('div',{},h('small',{},item.period),h('span',{},item.text),
              item.basis?h('small',{class:'compass-basis'},item.basis):null))):
          h('p',{},'暂无已公布的指标。')));
    }
    function draw() {
      controls.forEach((node,i)=>node.setAttribute('aria-pressed',String(view.group===tabs[i][0])));
      const next=view.group==='market'?market():view.group==='history'?history():view.group==='holdings'?holdings():[context()];
      body.replaceChildren(...next.filter(Boolean));
    }
    draw();
    return h('section',{id:'market-compass',class:'panel','aria-labelledby':'compass-title'},head,body,details);
  }
  function broadEtf(packet,h,sign) {
    const windows=packet.broad_market;
    const valid=(k,n)=>{
      const v=windows?.[k];
      return v?.sessions===n&&v.as_of===packet.as_of&&v.previous_date<v.as_of&&
        v.compared>0&&v.compared<=v.eligible&&v.compared/v.eligible>=.8&&Number.isFinite(v.estimated_net_amount)&&
        Array.isArray(v.indices)&&v.indices.length>0&&v.indices.length<=8&&v.indices.every(g=>g?.name&&
          (g.compared===0||Number.isFinite(g.estimated_net_amount)));
    };
    if(!valid('daily',1))return null;
    const hasWeek=valid('five_day',5);
    const money=x=>Number.isFinite(x)?signed(x/1e8,x!==0&&Math.abs(x)<1e6?4:2):'—';
    const answer=h('button',{type:'button',class:'compass-ask',id:'etf-question','data-overview-focus':true,
      onClick:()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{
        question:'宽基 ETF 最近一日和近五日的净申赎估算分别是多少？'}}))},'问研究助手 ↗');
    const content=h('div',{class:'broad-content',id:'etf-interval','aria-live':'polite'});
    const options=[['daily','单日'],['five_day','近五日']];
    const buttons=options.map(([key,label])=>h('button',{type:'button',id:'etf-'+key,
      'data-overview-focus':true,'aria-controls':'etf-interval',disabled:key==='five_day'&&!hasWeek,
      onClick:()=>draw(key)},label));
    function draw(key) {
      const v=windows[key];
      buttons.forEach((b,i)=>b.setAttribute('aria-pressed',String(options[i][0]===key)));
      const ranked=v.indices.slice().sort((a,b)=>(b.estimated_net_amount??-Infinity)-(a.estimated_net_amount??-Infinity));
      const max=Math.max(1,...ranked.map(r=>Math.abs(r.estimated_net_amount||0)));
      const groups=h('ol',{class:'broad-chart','aria-label':'分指数的净申赎估算，单位为亿元'},ranked.map(g=>{
        const a=g.estimated_net_amount;
        const bar=h('i',{'aria-hidden':true});
        bar.style.width=(Math.abs(a||0)/max*50)+'%';
        return h('li',{class:sign(a)},h('span',{},g.name),h('small',{},g.compared+'/'+g.eligible),
          h('span',{class:'broad-axis'},bar),h('b',{},money(a)));
      }));
      const summary=h('div',{class:'broad-headline'},
        h('small',{},v.previous_date+' → '+v.as_of),
        h('strong',{class:sign(v.estimated_net_amount)},money(v.estimated_net_amount),h('small',{},' 亿元')),
        h('span',{},'可比 '+v.compared+' / '+v.eligible+' 只'),
        key==='five_day'?h('span',{},v.positive_days+' 天净申购 · '+v.negative_days+' 天净赎回'):null);
      const ref=Array.isArray(v.reference_products)&&v.reference_products.length===4&&Number.isFinite(v.reference_net_amount)
        &&v.reference_products.every(r=>/^\d{6}\.(?:SH|SZ)$/.test(r?.code)&&Number.isFinite(r.estimated_net_amount));
      content.replaceChildren(summary,groups);
      if(ref)content.append(h('details',{class:'broad-ref','data-reader-key':'broad-ref-'+key},
        h('summary',{},'其中，李大霄书中 4 只 ETF ',h('b',{class:sign(v.reference_net_amount)},money(v.reference_net_amount)+' 亿元')),
        h('div',{},v.reference_products.map(r=>h('a',{href:'/?code='+encodeURIComponent(r.code)+'#funds'},
          h('span',{},r.name),h('b',{class:sign(r.estimated_net_amount)},money(r.estimated_net_amount)+' 亿元')))),
        h('small',{},'《李大霄投资战略》第三版第 230 页所举的四只产品。表中金额按当前区间重新计算。')));
    }
    draw('daily');
    return h('section',{class:'broad-etf','aria-label':'宽基 ETF 净申赎估算'},
      h('div',{class:'broad-top'},h('h4',{},'宽基净申赎估算',h('small',{},' 亿元')),
        h('div',{class:'compass-switch',role:'group','aria-label':'净申赎统计区间'},buttons),answer),content,
      h('p',{},'按每日份额增减乘当日单位净值汇总，含实物申赎。'+(hasWeek?'近五日仅比较连续披露的同一组基金。':'近五日连续样本不足。')));
  }
  const glanceFields=[
    ['trading_amount','沪深成交额','两市成交金额相加，成交活跃和股价上涨是两个不同的观察角度。'],
    ['advancing_pct','沪深上涨占比','上涨家数除以涨、平、跌总家数。少数权重股就能带动指数，家数占比给每只股票相同权重。'],
    ['margin_change','融资余额增减','沪深北三所融资余额合计减去前一交易日合计。余额还受还款影响，无法直接推算股票买入金额。'],
    ['pe_ttm','全 A 市盈率','盈利样本总市值除以其近四季净利润合计。亏损公司未计入，盈利下滑也可能推高市盈率。'],
    ['spread','股息率与国债','同日全 A 近一年市值加权股息率减去中债 10 年期国债收益率。股息可能调整，差值未扣除权益风险。'],
    ['etf','ETF 份额异动','相邻交易日已发行份额之差，含实物申赎。不能据此推定买卖方身份。']
  ];
  let expanded='',glanceCache;
  function glance({packet,pulse,bonds,etf,reading,prior},h,s,link){
    const inputs=[packet,pulse?.row,pulse?.status,bonds,etf,reading,prior];
    if(glanceCache&&inputs.every((v,i)=>glanceCache.inputs[i]===v))return glanceCache.node;
    const series=window.GuanlanFundamentals?.glanceSeries?.(packet,pulse,bonds,prior,reading)||{};
    const doc=originalsFor(reading,reading?.signals?.find(r=>r.id==='policy'))[0];
    const breadth=series.advancing_pct?.last,phase=reading?.regime;
    const headline=breadth&&!breadth.snapshot&&phase?.date===breadth.date&&
      phase.up===breadth.up_count&&phase.down===breadth.down_count&&phase.flat===breadth.flat_count&&
      typeof phase.headline==='string'?short(phase.date)+' · '+phase.headline:'';
    const tail=h('div',{id:'glance-evidence',class:'glance-evidence'});
    const options=glanceFields.filter(([k])=>k==='etf'?etf!==false:k!=='spread'||bonds!==false);
    const controls=[];
    const day=(at,text)=>h('time',{datetime:at,title:at},short(at),text?' · '+text:'');
    const b=(text,unit='',tone='')=>h('strong',{class:tone},text,unit?h('small',{},unit):null);
    function value(key){
      if(key==='etf'&&etf)return [
        h('div',{class:'glance-pair'},b(etf.increases.length,'增','up'),b(etf.decreases.length,'减','down')),
        day(etf.as_of,'较前日')];
      const x=series[key];
      if(!x)return [b('—'),h('span',{},key==='spread'&&bonds?'待同日数据':'等待读数')];
      const {value:v,metric:m,last,rank}=x;
      const stamp=last.snapshot?.replace(/ · (\d\d:\d\d):\d\d/,' $1');
      if(key==='spread')return [h('div',{class:'glance-pair'},b(fmt(last.div),'%'),h('span',{},'/'),b(fmt(last.bond),'%')),day(last.date,'10 年期')];
      if(key==='margin_change')return [b(signed(v/1e8),'亿元',v>0?'up':v<0?'down':''),day(last.date,'披露值')];
      const rankNote=key==='pe_ttm'&&rank!=null?fmt(rank,1)+'% 分位':'';
      return [b(fmt(v/(m.scale||1),m.digits),m.unit),day(last.date,stamp||rankNote||'收盘')];
    }
    function draw(){
      const item=options.find(([k])=>k===expanded);
      const x=series[expanded],funds=expanded==='etf'&&etf;
      const open=Boolean(item&&(x||funds));
      controls.forEach(([key,button])=>button.setAttribute('aria-expanded',String(open&&expanded===key)));
      tail.hidden=!open;
      if(!open){tail.replaceChildren();return;}
      const [key,title,note]=item;
      const asOf=funds?etf.as_of:x.last.date;
      const extra=funds?etf.threshold?.description:x.last.snapshot?pulse.method():
        x.rank!=null?x.from+' 至 '+asOf+' 的 '+fmt(x.n,0)+' 个可比读数中，'+fmt(x.rank,1)+'% 不高于当前值。':'';
      const chart=funds?h('div',{class:'glance-funds'},
        ['increases','decreases'].map(group=>{
          const entry=etf[group][0];
          return entry?h('a',{href:'/?code='+encodeURIComponent(entry.code)+'#funds'},
            h('span',{},entry.name),b(signed(entry.delta_shares/1e8),'亿份',entry.delta_shares>0?'up':'down')):null;
        }),h('button',{type:'button',class:'text-button',onClick:()=>{
          document.querySelector('.etf-moves')?.scrollIntoView({block:'start'});
        }},'查看全部异动 ↓')):x.plot(h,s);
      tail.replaceChildren(h('div',{class:'glance-note'},h('h4',{},funds?etf.previous_date+' → '+asOf+' · '+title:asOf+' · '+x.metric.label),
        h('p',{},note),extra?h('p',{},extra):null),chart);
    }
    const choices=options.map(([key,label])=>{
      const button=h('button',{type:'button',class:'glance-reading',id:'glance-'+key,
        'aria-controls':tail.id,'data-overview-focus':true,disabled:!(key==='etf'?etf:series[key]),
        onClick:()=>{expanded=key===expanded?'':key;draw();}},
        h('span',{},label),value(key));
      controls.push([key,button]);
      return button;
    });
    draw();
    const node=h('section',{id:'market-glance',class:'panel fundamentals-panel','aria-label':'A 股速览'},
      h('header',{},h('h3',{},'A 股速览'),headline?h('span',{},headline):null,
        doc?h('div',{class:'glance-policy'},h('span',{},(doc.stage==='文件发布'?'政策原文':doc.stage)+' '+short(doc.date)),link(doc.title+' ↗',doc.href)):null),
      h('div',{class:'glance-choices'},choices),tail);
    glanceCache={inputs,node};
    return node;
  }
  window.GuanlanCompass={render,broadEtf,glance};
})();
