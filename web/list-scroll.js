'use strict';
(() => {
  const dwell = 1500;
  const root = document.documentElement;
  const selector = '[data-list-scroll]';
  const semanticList = 'table,ul,ol,nav,[role="list"],[role="listbox"],[role="menu"],[role="tree"],[role="grid"]';
  let host = null, entered = 0, timer = 0, point = null;
  let pointerTarget = null;

  function listAt(element) {
    const marked = element?.closest?.(selector);
    if (marked) return marked;
    const list = element?.closest?.(semanticList);
    if (!list) return null;
    // A narrow layout can turn a plain list or its wrapper into a scroll area.
    // Page-flow lists and the page's own scrolling element need no guard.
    const parent = list.parentElement;
    const candidates = parent?.childElementCount === 1 ? [list, parent] : [list];
    for (const box of candidates) {
      if (box === document.body || box === root || box.matches('main,dialog,[role="dialog"]')) continue;
      const x = box.scrollWidth > box.clientWidth + 1, y = box.scrollHeight > box.clientHeight + 1;
      if (!x && !y) continue;
      const css = getComputedStyle(box);
      if (x && ['auto','scroll','overlay'].includes(css.overflowX) || y && ['auto','scroll','overlay'].includes(css.overflowY)) {
        box.dataset.listScroll = box.id || '';
        return box;
      }
    }
    return null;
  }
  function hit() {
    return point && listAt(document.elementFromPoint(point.x, point.y));
  }
  function select(next) {
    if (host === next) return;
    // The dashboard can replace the same list while the pointer stays over it.
    const sameList = host && !host.isConnected && next?.dataset.listScroll &&
      host.dataset.listScroll === next.dataset.listScroll;
    clearTimeout(timer);
    host?.classList.remove('list-scroll-ready');
    host = next;
    if (!host) return;
    if (!sameList) entered = performance.now();
    const remaining = Math.max(0, dwell - (performance.now() - entered));
    if (remaining === 0) host.classList.add('list-scroll-ready');
    else timer = setTimeout(() => {
      const actual = hit();
      if (actual === host) host?.classList.add('list-scroll-ready');
      else select(actual);
    }, Math.ceil(remaining));
  }
  function leave() {
    point = null;
    pointerTarget = null;
    select(null);
  }
  function useMouse(event) {
    if (!root.classList.contains('list-scroll-mouse')) root.classList.add('list-scroll-mouse');
    point = {x:event.clientX, y:event.clientY};
    // Trackpads dispatch many deltas per frame. Avoid measuring the same
    // list on every delta. Replacements are checked separately by reconcile.
    if (pointerTarget !== event.target) select(listAt(event.target));
    pointerTarget = event.target;
  }
  function pointer(event) {
    if (event.pointerType === 'mouse') useMouse(event);
    else {
      leave();
      root.classList.remove('list-scroll-mouse');
    }
  }
  for (const type of ['pointerover','pointermove','pointerdown']) {
    document.addEventListener(type, pointer, {capture:true, passive:true});
  }
  document.addEventListener('pointerout', event => {
    if (event.pointerType !== 'mouse') return;
    if (!event.relatedTarget) leave();
    else select(listAt(event.relatedTarget));
  }, {capture:true, passive:true});
  // A trackpad can start a new gesture with a stationary pointer.
  document.addEventListener('wheel', event => { if (!event.ctrlKey) useMouse(event); }, {capture:true, passive:true});
  document.addEventListener('keydown', event => {
    if (['Tab','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','PageUp','PageDown','Home','End',' '].includes(event.key))
      root.classList.remove('list-scroll-mouse');
  }, true);
  window.addEventListener('blur', leave);
  document.addEventListener('visibilitychange', () => { if (document.hidden) leave(); });
  if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) root.classList.add('list-scroll-mouse');

  // A short WebKit scroller has no native overscroll boundary. Only the
  // floating widget listens non-passively, leaving page scrolling untouched.
  function contain(box,panel){
    box.addEventListener('wheel',e=>{
      if(panel.hidden||e.ctrlKey||e.metaKey||!e.cancelable||!e.deltaY)return;
      const horizontal=Math.abs(e.deltaX)>Math.abs(e.deltaY);
      for(let n=e.target;n&&n!==box;n=n.parentElement){
        if(horizontal&&n.scrollWidth>n.clientWidth&&/auto|scroll/.test(getComputedStyle(n).overflowX))return;
        const end=n.scrollHeight-n.clientHeight;
        if(end>0&&(e.deltaY>0?n.scrollTop<end-.5:n.scrollTop>.5)&&/auto|scroll/.test(getComputedStyle(n).overflowY))return;
      }
      e.preventDefault();
    },{passive:false});
  }
  window.GuanlanListScroll = {contain,reconcile() { if (point) select(hit()); }};
})();
