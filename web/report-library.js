// The first timeline page travels with the topic index. Only a deliberate
// filter downloads the searchable catalog. The reader keeps the original ID.
(() => {
  'use strict';
  window.createReportLibrary = ({h, icon, empty, searchEvents, listPager, fetchPublished, valid, repaint, active, indexOf}) => {
    const chosen=new Map();
    const state = {page:1, query:'', date:'', span:0, broker:'', topic:'', featured:'', revision:'', pages:new Map(), search:null};
    Object.assign(state,window.GuanlanNavigation?.reading()?.reports);
    const normalize = value => (value || '').normalize('NFKC').toLowerCase().replace(/\s+/gu,'');
    const textOf = row => normalize([row.broker,row.title,row.date.replaceAll('-','')+'.pdf',
      row.company,row.code,...row.sectors].filter(Boolean).join('_'));
    const filtered = () => Boolean(state.query.trim() || state.date || state.span || state.broker || state.topic);
    const dateText = day => day?.slice(5).replace('-', '/') || '';
    const goToList = () => {
      const results=document.getElementById('report-results');
      results?.focus({preventScroll:true});
      results?.scrollIntoView({block:'start',behavior:reportMotion()?'smooth':'instant'});
    };
    const selectedGroup = index => index?.groups.find(g=>g.name===state.featured) || index?.groups[0];
    function sync(index) {
      if (!index) return;
      const version=index.revision || [index.count,index.latest].join('.');
      if (version!==state.revision) {
        state.revision=version;
        state.pages=new Map();
        state.search=null;
        state.page=Math.min(state.page,index.page_count);
      }
      if(index.first_page?.length && index.first_page.every(valid)) state.pages.set(1,index.first_page);
    }

    async function load(){
      const index=indexOf();
      if (!index || !index.count) return;
      sync(index);
      const page=state.page, pages=state.pages, searching=filtered();
      if (searching ? state.search!==null : pages.has(page)) return;
      if (searching) state.search='pending';
      else pages.set(page,null);
      try {
        const file=searching?'search':'pages/'+page;
        const response=await fetchPublished('./data/reports/'+file+'.json',{cache:'no-cache',priority:'high'},45000);
        if (!response.ok) throw Error('report directory unavailable');
        const data=await response.json();
        if (data?.schema_version!==1 || data.source!=='primary_research_reports' ||
            !Array.isArray(data.reports) || !data.reports.every(valid)) throw Error('invalid report directory');
        if (pages!==state.pages) return;
        if (searching) {
          if (data.revision!==index.revision || data.reports.length!==index.count) throw Error('new catalog revision');
          state.search=data.reports.map(row=>({row,key:textOf(row)}));
        } else {
          if(data.page!==page)throw Error('unexpected page');
          pages.set(page,data.reports);
        }
      } catch {
        if(pages!==state.pages)return;
        if(searching)state.search=false;
        else pages.set(page,false);
      }
      if(active() && pages===state.pages && (filtered()===searching) && (searching || page===state.page)) repaint();
    }
    function criteria(next, jump=false) {
      if(next.date)state.span=0;
      if(next.span)state.date='';
      Object.assign(state,next,{page:1});
      load(); repaint();
      if(jump)goToList();
    }
    const clearFilters=()=>criteria({date:'',span:0,broker:'',topic:'',query:''});
    // The highlighted row belongs to the full timeline, not a featured
    // sector. A subsequent manual filter must end the guide, not reset it.
    window.GuanlanLatestReports=change=>{
      if(!active())return;
      if(filtered()||state.page!==1){
        if(!change)return;
        clearFilters();
      }
      const row=state.pages.get(1)?.[0], link=document.querySelector('.report-timeline .report-link');
      if(row&&row.date===indexOf()?.latest&&link?.getAttribute('href')==='./reports/?id='+row.id)return link;
    };
    function retry(){
      if(filtered())state.search=null;
      else state.pages.delete(state.page);
      load();repaint();
    }
    function results(index){
      if(!index)return {};
      if(!filtered())return {items:state.pages.get(state.page),count:index.count,pages:index.page_count};
      if(!Array.isArray(state.search))return {items:state.search===false?false:null};
      const terms=state.query.trim().split(/\s+/u).map(normalize).filter(Boolean);
      const all=state.search.filter(({row,key})=>(!state.date||row.date===state.date)&&
        (!state.span||(Date.parse(index.latest)-Date.parse(row.date))/86400000<state.span)&&
        (!state.broker||row.broker===state.broker)&&(!state.topic||row.sectors.includes(state.topic))&&terms.every(word=>key.includes(word)));
      const size=index.page_size || 24, pages=Math.ceil(all.length/size);
      state.page=Math.max(1,Math.min(state.page,pages));
      return {items:all.slice((state.page-1)*size,state.page*size).map(r=>r.row),count:all.length,pages};
    }
    // Only IDs chosen here can reach the side-by-side view. The list and the
    // assistant never need to send PDF URLs, broker text or summaries back.
    const pairQuestion='对比我选中的两篇研报，说明共识、分歧与各自依据，分清预测和已披露事实。';
    const reportMotion=()=>!document.hidden&&!navigator.connection?.saveData&&!matchMedia('(prefers-reduced-motion: reduce)').matches;
  let trayOpen=false,featureMove,lastPick;
  function syncPair(id){
    const page=document.querySelector('.reports-page');
    if(!page)return;
    const old=page.querySelector('.pair-selection');
    const restore=old?.contains(document.activeElement);
    if(!chosen.size)trayOpen=false;
    if(id&&chosen.has(id))lastPick=id;
    for(const b of page.querySelectorAll('.pair-pick')){
      const on=chosen.has(b.dataset.report);
      if(b.getAttribute('aria-pressed')!==String(on)){
        b.setAttribute('aria-pressed',String(on));
        b.textContent=on?'已选':'对读';
      }
      const off=!on&&chosen.size>=2;
      if(b.disabled!==off)b.disabled=off;
    }
    if(!chosen.size){
      old?.remove();
      if(restore){
        const key=id||lastPick,one=['f','t'].map(k=>document.getElementById('pair-'+k+'-'+key)).find(b=>b&&b.getBoundingClientRect().bottom>0&&b.getBoundingClientRect().top<innerHeight);
        one?.focus({preventScroll:true});
      }
    }else if(!old)page.append(selection());
    else{
      old.replaceChildren(...selection().childNodes);
      if(restore){
        const btn=old.querySelector('.pair-summary');
        (btn.clientWidth?btn:old.querySelector('.pair-remove')).focus({preventScroll:true});
      }
    }
  }
  function toggle(row){
      if(chosen.has(row.id))chosen.delete(row.id);
      else if(chosen.size<2)chosen.set(row.id,row);
    syncPair(row.id);
    }
    function compare(){
      if(chosen.size!==2||document.getElementById('report-dialog'))return;
      const rows=[...chosen.values()];
      const close=()=>dialog.close();
    let reveal;
    const dismiss=()=>{
      if(!reveal||!reportMotion())return close();
      if(reveal.playbackRate<0)return;
      reveal.onfinish=close;reveal.reverse();
    };
      const ask=()=>{
        close();
        window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:pairQuestion}}));
      };
      const shared=rows[0].sectors.filter(name=>rows[1].sectors.includes(name));
      const elapsed=Math.round(Math.abs(Date.parse(rows[0].date)-Date.parse(rows[1].date))/86400000);
      const blocks=rows.map(row=>h('div',{class:'read-abstract','aria-live':'polite'}));
      const dialog=h('dialog',{id:'report-dialog',class:'read-pair','aria-labelledby':'pair-title'},
        h('header',{},h('div',{},h('h3',{id:'pair-title'},'研报对读'),
          h('p',{},[elapsed?'发布相隔 '+elapsed+' 天':'同日发布',shared.length?'共同板块　'+shared.join('、'):''].filter(Boolean).join(' '))),
          h('button',{type:'button','aria-label':'关闭研报对读',onClick:dismiss},'×')),
        h('div',{class:'pair-columns'},rows.map((row,i)=>h('article',{},
          h('p',{},row.date,row.broker?'　'+row.broker:''),
          h('a',{href:'./reports/?id='+row.id},row.title,' ↗'),
          h('small',{},[row.company,row.code,...row.sectors].filter(Boolean).join(' ')),
          blocks[i]))),
        h('footer',{},h('button',{type:'button',class:'pair-ask',onClick:ask},'请研究助手对比 ↗')));
      const read=async(row,i)=>{
        const box=blocks[i];
        box.replaceChildren(h('span',{},'读取摘要…'));
        try{
          const resp=await fetchPublished('./data/reports/items/'+row.id+'.json',{cache:'no-cache',priority:'high'},10000);
          if(!resp.ok)throw Error('offline');
          const data=await resp.json();
          if(data?.schema_version!==1||data.source!=='primary_research_reports'||data.report?.id!==row.id||
             data.report.date!==row.date||data.report.title!==row.title)throw Error('changed');
          const summary=data.summary;
          if(typeof summary?.text==='string'&&summary.text.trim()){
            box.replaceChildren(h('strong',{},summary.basis==='pdf_excerpt'?'据 PDF 节选整理':summary.basis==='source_abstract'?'据券商摘要整理':'研报摘要'),
              h('p',{},summary.text));
          }else{
            box.replaceChildren(h('span',{},'摘要待更新，可打开标题阅读原文。'));
          }
        }catch{
          box.replaceChildren(h('span',{},'暂时无法核对这篇研报。'),h('button',{type:'button',onClick:()=>read(row,i)},'重试'));
        }
      };
      dialog.addEventListener('close',()=>dialog.remove(),{once:true});
      document.body.append(dialog);dialog.addEventListener('cancel',e=>{e.preventDefault();dismiss();});
    dialog.showModal();
    if(reportMotion())reveal=dialog.animate([{opacity:.46,transform:'translateY(12px) scale(.983)'},{opacity:1,transform:'none'}],
      {duration:199,easing:'cubic-bezier(.17,.78,.29,1)'});
      rows.forEach(read);
    }
    function selection(){
    const caption=chosen.size===2?'已选 2 篇':'再选 1 篇';
      if(!chosen.size)return null;
      return h('div',{class:'pair-selection',role:'region',onKeydown:e=>{
      if(e.key==='Escape'&&e.currentTarget.querySelector('.pair-summary[aria-expanded=true]')){
        e.stopPropagation();trayOpen=false;
        const btn=e.currentTarget.querySelector('.pair-summary');
        btn.setAttribute('aria-expanded','false');btn.focus({preventScroll:true});
      }
    },'aria-label':'已选研报'},
        h('span',{'aria-live':'polite'},caption),
      h('button',{type:'button',class:'pair-summary','aria-controls':'pair-choices','aria-expanded':String(trayOpen),
        onClick:e=>{trayOpen=!trayOpen;e.currentTarget.setAttribute('aria-expanded',String(trayOpen));}},caption),
        h('div',{class:'pair-choices',id:'pair-choices'},[...chosen.values()].map((r,i)=>h('button',{type:'button',class:'pair-remove','data-index':i+1,title:r.title,'aria-label':'移除 '+r.title,onClick:()=>toggle(r)},h('span',{},r.title),' ×'))),
        h('button',{type:'button',class:'pair-launch',disabled:chosen.size!==2,onClick:compare},'对读'),
        h('button',{type:'button',class:'pair-clear',onClick:()=>{chosen.clear();syncPair();}},'清空'));
    }
    function entry(row, featured=false){
      const description=[row.broker, row.company&&[row.company,row.code?.split('.')[0]].filter(Boolean).join(' ')].filter(Boolean).join('　');
      return h('li',{class:'report-entry'},h('a',{class:'report-link',href:'./reports/?id='+row.id},
        h('span',{class:'report-kicker'},featured?h('time',{datetime:row.date},row.date.slice(5)):null,
          description?h('span',{},description):null),
        h('strong',{},reportListHeading(row.title)),
        h('div',{class:'report-tags'},row.sectors.map(tag=>h('span',{},tag))),
        h('span',{class:'report-arrow','aria-hidden':'true'},'↗')),
        h('button',{type:'button',id:'pair-'+(featured?'f-':'t-')+row.id,'data-overview-focus':true,class:'pair-pick','data-report':row.id,
          'aria-pressed':String(chosen.has(row.id)),'aria-label':'加入对读 '+row.title,
          disabled:!chosen.has(row.id)&&chosen.size>=2,onClick:()=>toggle(row)},chosen.has(row.id)?'已选':'对读'));
    }
    function identity(index){
      const days=(index?.recent_days || []).slice().reverse(), max=Math.max(1,...days.map(d=>d.count));
      return h('div',{class:'library-identity'},
        h('div',{},h('h2',{},'研报库',index?h('span',{},index.count.toLocaleString('zh-CN')+' 份'):null),
          index?.latest?h('p',{},index.earliest+' 至 '+index.latest,
            Number.isInteger(index.summarized_count)?'　'+index.summarized_count+' 份已有摘要'+
              (index.summarized_count<index.count?'，'+(index.count-index.summarized_count)+' 份待整理':''):''):null),
        days.length?h('div',{class:'library-history',role:'group','aria-label':'按发布日期筛选'},
          h('span',{},'近 '+days.length+' 个发布日'),
          h('div',{class:'library-days'},days.map(day=>h('button',{type:'button',id:'pub-'+day.date,
            'data-overview-focus':true, 'aria-pressed':String(state.date===day.date),
            title:day.date+' 收录 '+day.count+' 份','aria-label':day.date+' 发布 '+day.count+' 份，筛选当日研报',
            onClick:()=>criteria({date:state.date===day.date?'':day.date})},
            h('b',{},day.count),h('i',{style:'--ratio:'+Math.round(100*day.count/max)+'%'}),
            h('time',{datetime:day.date},dateText(day.date)))))):null);
    }
    function topics(index){
      const group=selectedGroup(index);
      if(!group)return null;
      const largest=Math.max(1,...index.groups.map(g=>g.count || g.reports.length));
      const switchTo=name=>{
      if(name===selectedGroup(index)?.name)return;
      state.featured=name;
      const node=document.getElementById('library-selected');
      const list=node?.querySelector('.library-features');
      const group=selectedGroup(index);
      if(!list||!group)return repaint();
      const previous=list.childElementCount,animate=previous!==group.reports.length&&reportMotion(),before=animate?list.getBoundingClientRect().height:0;
      featureMove?.cancel();
      node.querySelector('h3').firstChild.textContent=group.name;
      index.groups.forEach((item,i)=>{
        const button=document.getElementById('topic-'+i),pressed=String(item.name===group.name);
        if(button&&button.getAttribute('aria-pressed')!==pressed)button.setAttribute('aria-pressed',pressed);
      });
      list.replaceChildren(...group.reports.map(row=>entry(row,true)));
      if(animate){
        const after=list.getBoundingClientRect().height;
        if(Math.abs(after-before)>1){
          featureMove=list.animate([{height:before+'px',overflow:'clip'},{height:after+'px',overflow:'clip'}],
            {duration:184,easing:'cubic-bezier(.2,.72,.24,1)'});
          featureMove.onfinish=()=>{featureMove=null;};
        }
      }
    };
      return h('section',{class:'panel library-topics','aria-labelledby':'library-topic-title'},
        h('div',{class:'library-choices'},h('div',{class:'library-heading'},
          h('h3',{id:'library-topic-title'},'热门主题'),h('small',{},index.window_start?dateText(index.window_start)+' – '+dateText(index.latest):'近期')),
          h('div',{class:'library-buttons',role:'group','aria-label':'选择热门主题'},index.groups.map((g,i)=>{
            const count=g.count||g.reports.length;
            return h('button',{type:'button',id:'topic-'+i,'data-overview-focus':true,
              'aria-pressed':String(group.name===g.name),'aria-controls':'library-selected',
              onClick:()=>switchTo(g.name)},g.name,
              h('i',{style:'--ratio:'+Math.round(100*count/largest)+'%'}),h('span',{},count));
          }))),
        h('section',{id:'library-selected','aria-live':'polite','aria-atomic':'true'},
          h('div',{class:'library-heading'},h('h3',{},group.name,h('small',{},'最新研报')),
            h('button',{type:'button',class:'library-filter-link',onClick:()=>criteria({topic:selectedGroup(index).name,query:'',date:'',span:0,broker:''},true)},'查看全部日期 ↘')),
          h('ul',{class:'library-features'},group.reports.map(row=>entry(row,true)))));
    }
    function timeline(index,failed,retryIndex){
      const {items,count,pages}=results(index);
      const byDay=new Map();
      for(const row of items || []){
        if(!byDay.has(row.date))byDay.set(row.date,[]);
        byDay.get(row.date).push(row);
      }
      const input=h('input',{type:'search',id:'report-search',value:state.query,maxlength:90,autocomplete:'off',
        'aria-label':'搜索全部研报',placeholder:'标题、机构、公司或代码',
        ...searchEvents('report-search',()=>state.query,field=>criteria({query:field.value}))});
      const clearField=(key,value)=>value?h('button',{class:'library-filter',type:'button',
        'aria-label':'移除筛选 '+value,onClick:()=>criteria({[key]:''})},value,' ×'):null;
      const phrase=state.query.trim().normalize('NFKC');
      const canRead=!state.date&&!state.topic&&!state.span&&!state.broker&&/^[a-zA-Z0-9\u3400-\u9fff][a-zA-Z0-9\u3400-\u9fff.+-]{1,39}$/.test(phrase)&&
        /[a-zA-Z\u3400-\u9fff]/.test(phrase)&&!/^\d{5,8}(?:\.[a-z]{2,4})?$/i.test(phrase);
      const change=page=>{state.page=page;load();repaint();goToList();};
      return h('section',{class:'panel library-timeline'+(filtered()?' is-filtered':''),id:'report-results',tabindex:-1,'aria-labelledby':'report-results-label'},
        h('div',{class:'library-toolbar'},
          h('div',{class:'library-heading'},h('h3',{id:'report-results-label'},filtered()?'筛选结果':'全部研报'),
            h('small',{'aria-live':'polite'},count!=null?count+' 份 最新在前':'')),
          h('label',{class:'library-search'},icon('search',16),input)),
        h('div',{class:'library-filters'},
          h('div',{class:'report-windows',role:'group','aria-label':'研报时间范围'},[0,7,14,30].map(n=>
            h('button',{type:'button','data-overview-focus':true,id:'report-days-'+n,'aria-pressed':String(!state.date&&state.span===n),
              title:n&&index?.latest?'截至 '+index.latest+' 的 '+n+' 个自然日':'全部日期',
              onClick:()=>criteria({span:n,date:''})},n?'近 '+n+' 天':'全部日期'))),
          h('small',{},state.span&&index?.latest?'截至 '+index.latest:''),
          (index?.brokers?.length||Array.isArray(state.search)||state.broker)?h('select',{'aria-label':'按机构筛选',id:'report-broker',onChange:e=>criteria({broker:e.target.value})},
            h('option',{value:'',selected:!state.broker},'全部机构'),
            [...new Set([state.broker,...(Array.isArray(index?.brokers)?index.brokers:Array.isArray(state.search)?state.search.map(x=>x.row.broker):[])]
              .filter(b=>typeof b==='string'&&b.length>0))].sort((a,b)=>a.localeCompare(b,'zh-CN')).map(b=>h('option',{value:b,selected:state.broker===b},b))):null),
        filtered()?h('div',{class:'library-filter-strip'},clearField('topic',state.topic),clearField('date',state.date),
          clearField('broker',state.broker),
          canRead?h('button',{type:'button',class:'library-filter-link',id:'report-ask-body',
            onClick:()=>window.dispatchEvent(new CustomEvent('guanlan:ask',{detail:{question:'哪些研报正文提到“'+phrase+'”？'}}))},'让助手查正文 ↗'):null,
          h('button',{type:'button',class:'library-filter-link',onClick:clearFilters},'清除筛选')):null,
        failed||items===false?h('div',{class:'report-retry'},h('span',{},'研报暂未加载'),
          h('button',{type:'button',class:'outline-button',onClick:failed?retryIndex:retry},'重试')):
        count===0?empty(index?.count?'没有匹配的研报':'暂无研报',index?.count?'试试公司简称、股票代码或减少筛选条件。':''):
        items?h('div',{class:'report-timeline'},[...byDay].map(([date,rows])=>
          h('section',{class:'report-day'},h('h4',{},h('time',{datetime:date},date)),
            h('ul',{class:'report-list'},rows.map(row=>entry(row))))),listPager(state.page,pages,'研报页码',change)):
        h('div',{class:'library-loading',role:'status'},filtered()?'正在检索全部研报':'正在读取研报'));
    }
    return {
      load,
      reading(){
        const {page,query,date,span,broker,topic,featured}=state;
        return {page,query,date,span,broker,topic,featured};
      },
      context(){
        const index=indexOf();
        const rows=results(index).items;
        const current=Array.isArray(rows)?rows.slice(0,4).map(row=>row.id):[];
        return chosen.size===2?{visible_reports:current,selected_reports:[...chosen.keys()]}:{visible_reports:current};
      },
      render(index,failed,retryIndex){
        sync(index);
        return h('div',{class:'reports-page'},identity(index),topics(index),timeline(index,failed,retryIndex),selection());
      }
    };
  };
})();

function reportListHeading(text){
  if(typeof text!=='string'||!/[·•∙⋅‧・]/u.test(text))return text;
  // Leave the report, its search key and personal names intact in the source.
  return text.replace(/([\u3400-\u9fffA-Za-z0-9])\s*[·•∙⋅‧・]\s*(?=[\u3400-\u9fffA-Za-z0-9])/gu,'$1\u2002');
}
