(() => {
  'use strict';
  const root=document.documentElement;
  const sunrise=6*60, sunset=18*60;
  const dawn=sunrise-30, dusk=sunset-30;
  let lastLight, idleAt=0, timer;

  const clamp=n=>Math.min(1,Math.max(0,n));
  function ease(value) {
    const t=clamp(value);
    return t*t*(3-2*t);
  }

  function localScene(clock) {
    const minute=clock.getHours()*60+clock.getMinutes()+clock.getSeconds()/60+
      clock.getMilliseconds()/60000;
    const light=ease((minute-dawn)/60)*(1-ease((minute-dusk)/60));
    const twilight=4*light*(1-light);
    const dayProgress=clamp((minute-sunrise)/720);
    const nightMinute=minute<sunrise+30?minute+1440:minute;
    const nightX=clamp((nightMinute-sunset)/720);
    const reflection=8+84*(dayProgress*light+nightX*(1-light));
    const mode=light>=.58?(minute<sunrise+30?'dawn':'day'):light>0&&minute>dusk?'dusk':'night';
    return {mode,light,twilight,reflection};
  }

  function repaint() {
    const scene=localScene(new Date());
    // The reflection crosses the screen over twelve hours. Sample once per minute.
    // Leave the inherited styles alone while WebKit is scrolling the page.
    const x=Math.round(scene.reflection*10)/10+'%';
    if(lastLight===x+scene.light)return;
    lastLight=x+scene.light;
    root.style.setProperty('--market-daylight',scene.light.toFixed(5));
    root.style.setProperty('--market-twilight',scene.twilight.toFixed(5));
    root.style.setProperty('--glass-light-x',x);
    if(root.dataset.marketTheme===scene.mode)return;
    root.dataset.marketTheme=scene.mode;
    const chromeColors={day:'#edf6fc',dawn:'#ffeddf',dusk:'#2d2947',night:'#111c30'};
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content',chromeColors[scene.mode]);
  }

  function sync(){
    if(timer)clearInterval(timer);
    if(document.hidden)return;
    repaint();
    timer=setInterval(()=>{if(performance.now()>idleAt)repaint();},60000);
  }
  sync();
  document.addEventListener('visibilitychange',sync);
  addEventListener('scroll',()=>{idleAt=performance.now()+180;},{passive:true,capture:true});
})();
