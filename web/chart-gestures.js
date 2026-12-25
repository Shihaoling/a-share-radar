/* A one-finger chart reading belongs to its plot, even if a new
   publication arrives or the finger leaves the chart while scrubbing. */
(() => {
  'use strict';
  const selector='svg.chart[tabindex],.ac-plot,.val-chart-plot,.fundamental-plot,.bench-plot,.cycle-plot,[data-price-plot]';
  const waiting=new Map();
  let touch=null;
  function release(){
    if(!touch)return;
    touch.plot.removeAttribute('data-inspecting');
    touch=null;
    if(!waiting.size)return;
    requestAnimationFrame(()=>{
      if(touch)return;
      const jobs=Array.from(waiting);waiting.clear();
      for(const [node,fn] of jobs)if(node.isConnected)fn();
    });
  }
  function end(event){if(touch&&touch.id===event.pointerId)release();}
  document.addEventListener('pointerdown',e=>{
    if(e.pointerType!=='touch')return;
    if(touch)release();
    if(e.isPrimary===false)return;
    const plot=e.target.closest?.(selector);
    if(!plot)return;
    touch={plot,id:e.pointerId};
    plot.setAttribute('data-inspecting','');
    try{plot.setPointerCapture?.(e.pointerId);}catch{}
  },true);
  for(const type of ['pointerup','pointercancel','lostpointercapture'])document.addEventListener(type,end,true);
  window.addEventListener('blur',release);
  window.addEventListener('pagehide',release);
  window.GuanlanGesture={
    hold(node,callback){
      if(!touch||!node?.contains?.(touch.plot))return false;
      waiting.set(node,callback);
      return true;
    }
  };
})();
