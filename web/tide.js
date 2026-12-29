/* Page shortcuts and the little harbour. Never move the document on a
 * publication tick, or take keyboard input away from a reader or the IME. */
(() => {
  'use strict';
  const columns={
    indices:['大盘指数','chart'],glance:['A 股速览','grid'],reading:['市场简评','file'],flows:['每日资金动向','activity'],
    compass:['市场风向标','activity'],fundamentals:['成交、融资与估值','indices'],
    bonds:['国债收益率','layers'],study:['指数研究','search'],etf:['ETF 异动','fund'],
    sectors:['板块行情','layers'],calendar:['经济日历','clock'],trend:['指数趋势','activity']
  };
  const available=()=>Object.fromEntries(Array.from(document.querySelectorAll(
    '#overview-indices,#market-glance,.market-overview > [data-overview-section]'
  )).filter(node=>node.getClientRects().length).map(node=>[
    node.dataset.overviewSection||(node.id==='market-glance'?'glance':'indices'),node
  ]));
  function jump(){
    if(document.getElementById('overview-map'))return;
    const blocks=available();
    const dialog=h('dialog',{id:'overview-map',class:'nav-picker','aria-labelledby':'jump-heading'});
    const close=()=>dialog.close();
    const nav=h('nav',{'aria-label':'总览栏目'});
    for(const key of Object.keys(blocks)){
      if(!columns[key])continue;
      const [label,ico]=columns[key];
      nav.append(h('button',{type:'button','data-jump':key,onClick:()=>dialog.close(key)},icon(ico,18),label));
    }
    navigateGrid(nav,blocks);
    dialog.append(h('header',{},h('h2',{id:'jump-heading'},'跳至总览栏目'),
      h('button',{type:'button','aria-label':'关闭',onClick:close},icon('dismiss',18))),nav);
    dialog.addEventListener('click',e=>{if(e.target===dialog)close();});
    const leave=()=>dialog.close('');
    window.addEventListener('hashchange',leave,{once:true});
    dialog.addEventListener('close',()=>{
      window.removeEventListener('hashchange',leave);
      dialog.remove();
      // Use the current node if a publication replaced the previous one.
      const target=available()[dialog.returnValue];
      if(!target){document.getElementById('overview-jump')?.focus({preventScroll:true});return;}
      if(target.matches('details'))target.open=true;
      target.tabIndex=-1;
      target.focus({preventScroll:true});
      target.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'start'});
    },{once:true});
    document.body.append(dialog);dialog.showModal();
  }
  let timer,beacon=false;
  function voyage(){
    const sheet=document.body;
    clearTimeout(timer);
    sheet.dataset.voyage=beacon?'beacon':'sail';
    beacon=!beacon;
    timer=setTimeout(()=>{delete sheet.dataset.voyage;},5700);
  }
  document.addEventListener('click',e=>{
    if(e.target.closest?.('#overview-jump'))jump();
    if(e.target.closest?.('#app .brand-symbol,#app .mast-wordmark'))voyage();
  });
  document.addEventListener('keydown',e=>{
    if(e.key!=='/'||e.isComposing||e.repeat||e.defaultPrevented||e.metaKey||e.altKey||e.ctrlKey||e.shiftKey||
       e.target.isContentEditable||e.target.closest?.('textarea, input, select, [role=textbox], #research-assistant')||
       document.querySelector('dialog[open], #assistant-toggle[aria-expanded=true]'))return;
    const field=document.querySelector('#market-search, #ix-search');
    if(!field?.getClientRects().length)return;
    e.preventDefault();
    field.focus({preventScroll:true});
    if(field.getBoundingClientRect().top<65)field.scrollIntoView({block:'center'});
    field.select();
  });
  document.documentElement.setAttribute('data-tide','');
})();

// The illustrated almanac is independent of chart and feed availability.
import('/festivals.js?v=e46089072cc6bdcc').catch(()=>{});

// Upgrade both an already-rendered overview and subsequent chart swaps.
// The cash reader and its styles are only needed on the six mainland plots.
if(window.customElements&&!customElements.get('index-orders')){
  customElements.define('index-orders',class extends HTMLElement{
    connectedCallback(){
      const chart=this.closest('#overview-trend');
      if(!chart)return;
      const show=()=>{if(this.isConnected)window.GuanlanIndexOrders.mount(this);};
      if(window.GuanlanIndexOrders){show();return;}
      if(!navigator.connection?.saveData)readIndexOrders(chart.dataset.asset,true);
      Promise.all([fundAsset('/index-orders.css?v=fff5abadd2063636',true),fundAsset('/index-orders.js?v=47fb05e188524855')])
        .then(show).catch(()=>{this.textContent='资金数据暂不可用';});
    }
    disconnectedCallback(){window.GuanlanIndexOrders?.detach(this);}
  });
}

// Keep the interactive plot off the critical path. Preserve its selection
// and reuse the node when a separate quote publication repaints the overview.
(() => {
  let root, loading, packet;
  window.GuanlanFlows = next => {
    root ??= h('section',{id:'daily-flows',class:'panel', 'aria-label':'每日资金动向'},
      h('p',{class:'inline-note'},'正在读取每日资金动向…'));
    packet=next;
    if(window.GuanlanFlowPlot)window.GuanlanFlowPlot(root,next);
    else if(!loading){
      loading=fundAsset('/daily-flows.js?v=840892c99a6d26b0').then(()=>window.GuanlanFlowPlot(root,packet)).catch(()=>{
        loading=null;
        root.replaceChildren(h('p',{class:'inline-note'},'每日资金动向暂不可用'));
      });
    }
    return root;
  };
})();
