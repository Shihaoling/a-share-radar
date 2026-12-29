(() => {
  'use strict';

  if (window.GuanlanGlass) return;
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  const controls = new WeakMap();

  // The real controls remain above one travelling highlight. Using a transform
  // also keeps text at native resolution when a gesture reverses mid-flight.
  function createNav(nav) {
    const lens = document.createElement('div');
    lens.className='glass-nav-lens';
    lens.setAttribute('aria-hidden','true');
    nav.append(lens);
    let selected, motion;
    function layout(id, animate) {
      if (animate && id === selected) return;
      const button = [...nav.querySelectorAll('[data-main-page],[data-glass-value]')]
        .find(b => (b.dataset.mainPage || b.dataset.glassValue) === id);
      if (!button) {
        motion?.cancel();
        nav.classList.remove('glass-nav-ready');
        selected=undefined;
        return;
      }
      const to=button.getBoundingClientRect();
      if (!to.width || !to.height) return;
      const from=animate && selected && lens.animate && !document.hidden &&
        !reducedMotion.matches && lens.getBoundingClientRect();
      // ResizeObserver can run while the conversation is moving to its
      // compact position. Measure inside that layout, before ancestor scaling.
      const local=button.offsetParent===nav;
      const bounds=!local&&nav.getBoundingClientRect();
      const x=local?button.offsetLeft:to.left-bounds.left-nav.clientLeft+nav.scrollLeft;
      const y=local?button.offsetTop:to.top-bounds.top-nav.clientTop+nav.scrollTop;
      const width=local?button.offsetWidth:to.width, height=local?button.offsetHeight:to.height;
      selected=id;
      motion?.cancel();
      const end='translate('+x+'px,'+y+'px)';
      Object.assign(lens.style,{width:width+'px',height:height+'px',transform:end});
      nav.classList.add('glass-nav-ready');
      if (!from || !from.width || !from.height) return;
      const dx=from.left-to.left, dy=from.top-to.top;
      const sx=from.width/to.width, sy=from.height/to.height;
      const start='translate('+(x+dx)+'px,'+(y+dy)+'px) scale('+sx+','+sy+')';
      motion=lens.animate([{transform:start},{transform:end}],{
        duration:205+Math.min(105,Math.hypot(dx,dy)*.31),
        easing:'cubic-bezier(.22,.76,.2,1)'
      });
    }
    new ResizeObserver(()=>{
      if(selected && nav.isConnected)layout(selected,false);
    }).observe(nav);
    return {layout};
  }

  window.GuanlanGlass = {
    select(nav, id) {
      if (!controls.has(nav)) controls.set(nav,createNav(nav));
      controls.get(nav).layout(id,true);
    },
  };

  // Optional enhancement. Keep native dates/selects when the controls cannot load.
  const skin = document.createElement('link');
  skin.rel='stylesheet';
  skin.href='/glass-controls.css?v=cbf8d5858d039667';
  skin.fetchPriority='low';
  skin.onload=()=>import('/glass-controls.js?v=78c75b526d8afaa7').catch(()=>{});
  document.head.append(skin);
})();
