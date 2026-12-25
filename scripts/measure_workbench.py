"""Measure a public overview in a fresh Chromium profile, then revisit it.

Records lab timings only. Does not log session data, raw HTML or URLs. Set
CHROME_BIN to an installed browser, or use the Playwright Chromium runtime.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from statistics import median
from datetime import datetime
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, TimeoutError

INSTRUMENT = """
(() => {
  const marks={}, tasks=[];
  let worst=0,start=0,last=0,score=0,lcp=0;
  const watch=(type,fn)=>{
    if(PerformanceObserver.supportedEntryTypes.includes(type))
      new PerformanceObserver(list=>list.getEntries().forEach(fn)).observe({type,buffered:true});
  };
  watch('largest-contentful-paint',e=>{lcp=Math.round(e.startTime)});
  watch('longtask',e=>tasks.push(Math.round(e.duration)));
  watch('layout-shift',e=>{
    if(e.hadRecentInput)return;
    if(e.startTime-last>1000||e.startTime-start>5000){score=0;start=e.startTime;}
    last=e.startTime;score+=e.value;worst=Math.max(score,worst);
  });
  const selectors={
    preview:'#opening-readings strong',keyData:'#opening-key-data dd',snapshotChart:'#opening-session svg path',shell:'.market-overview',
    quote:'#market-select-sh000001 .stat-value',chart:'#overview-trend .session-line',
    summary:'.market-commentary,.market-summary,.market-reading,.weekly-brief',
    calendar:'.economic-event',assistant:'#assistant-toggle'
  };
  const observer=new MutationObserver(()=>{
    for(const [key,selector] of Object.entries(selectors)){
      if(!(key in marks)&&document.querySelector(selector))marks[key]=Math.round(performance.now());
    }
    if(Object.keys(marks).length===Object.keys(selectors).length)observer.disconnect();
  });
  observer.observe(document,{childList:true,subtree:true});
  window.workbenchLab=()=>{
    const nav=performance.getEntriesByType('navigation')[0];
    const resources=performance.getEntriesByType('resource').filter(e=>e.name.startsWith(location.origin+'/'));
    const fcp=performance.getEntriesByName('first-contentful-paint')[0]?.startTime;
    const total=list=>list.reduce((s,r)=>s+r.transferSize,0);
    // An allowlist, not URLs or query parameters. Compare when each public
    // resource started, when its first bytes arrived and when it completed.
    const stages={};
    for (const e of resources) {
      const path=new URL(e.name).pathname;
      const asset=/^\\/assets\\/workbench-(style|tools|main|early)\\./.exec(path);
      const feed=/^\\/data\\/(live-quotes|market-reading|minute-recovery|overview-index-intraday|weekend-brief|economic-calendar-current|economic-calendar)\\.json$/.exec(path);
      const name=asset?.[1]||feed?.[1];
      if(!name)continue;
      stages[name]={start:Math.round(e.startTime),headers:Math.round(e.responseStart),
        end:Math.round(e.responseEnd),bytes:e.transferSize,protocol:e.nextHopProtocol};
    }
    return {...marks,ttfb:Math.round(nav.responseStart),connect:Math.round(nav.connectEnd),
      html:Math.round(nav.responseEnd),htmlBytes:nav.transferSize,stages,
      fcp:fcp?Math.round(fcp):null,lcp:lcp||null,cls:+worst.toFixed(4),longestTask:Math.max(0,...tasks),
      blocked:tasks.reduce((s,d)=>s+Math.max(0,d-50),0),requests:resources.length+1,
      bytes:total([nav,...resources]),staticBytes:total([nav,...resources.filter(r=>/\\.(js|css)$/.test(new URL(r.name).pathname))]),
      scroll:Math.round(window.scrollY),overflow:(document.documentElement?.scrollWidth??0)>innerWidth,
      elapsed:Math.round(performance.now())};
  };
})();
"""


async def run_pair(browser, args, width, run):
    page=await browser.new_page(viewport={"width":width,"height":960},locale="zh-CN",timezone_id="Asia/Shanghai")
    if args.at:
        # Playwright's virtual clock also replaces PerformanceNavigationTiming.
        # Offset only the dated fixture's wall clock. Keep network/paint timing real.
        await page.add_init_script(script="""((epoch)=>{
          const Native=window.Date,delta=epoch-Native.now();
          window.Date=class extends Native {
            constructor(...args){super(...(args.length?args:[Native.now()+delta]));}
            static now(){return Native.now()+delta;}
          };
        })("""+str(round(args.at.timestamp()*1000))+");")
    errors=[]
    page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
    await page.add_init_script(script=INSTRUMENT)
    if args.latency or args.mbps:
        protocol=await page.context.new_cdp_session(page)
        await protocol.send("Network.enable")
        bps=int(args.mbps*125000) if args.mbps else -1
        await protocol.send("Network.emulateNetworkConditions",{
            "offline":False,"latency":args.latency,"downloadThroughput":bps,"uploadThroughput":bps})
    samples=[]
    try:
        for name in ["cold","revisit"]:
            errors.clear()
            await page.goto(args.url,wait_until="commit",timeout=60000)
            try:
                await page.wait_for_function("""() => {
                    if(!document.documentElement||!window.workbenchLab)return false;
                    const m = window.workbenchLab();
                    return m.shell && m.quote && m.chart && m.calendar && m.assistant;
                }""",timeout=args.timeout*1000,polling=180)
            except TimeoutError:
                pass
            await page.wait_for_timeout(args.settle)
            snapshot=await page.evaluate("workbenchLab()")
            snapshot.update(profile=name,width=width,run=run,errors=len(errors))
            print(json.dumps(snapshot,ensure_ascii=False),flush=True)
            samples.append(snapshot)
            await page.goto("about:blank")
    finally:
        await page.context.close()
    return samples


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--runs",type=int,default=3)
    parser.add_argument("--timeout",type=int,default=35,help="maximum seconds to wait for key modules")
    parser.add_argument("--settle",type=int,default=1400,help="extra milliseconds after chart and calendar")
    parser.add_argument("--width",type=int,nargs="+",default=[1440,390])
    parser.add_argument("--latency",type=int,default=0,help="optional emulated latency in milliseconds")
    parser.add_argument("--mbps",type=float,default=0,help="optional emulated bandwidth")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--at",type=datetime.fromisoformat,help="fixed Shanghai fixture time, loopback only")
    args=parser.parse_args()
    if args.at and (not args.at.tzinfo or urlsplit(args.url).hostname not in {"localhost", "127.0.0.1", "::1"}):
        parser.error("--at requires a loopback fixture URL and an explicit timezone")
    if not (1<=args.runs<=10 and all(300<=width<=4000 for width in args.width)):
        parser.error("Use 1 to 10 runs and viewport widths between 300 and 4000.")
    rows=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for width in args.width:
                for run in range(1,args.runs+1):
                    rows.extend(await run_pair(browser,args,width,run))
                    if args.out:
                        args.out.write_text(json.dumps(rows,indent=2)+"\n",encoding="utf-8")
                for name in ["cold","revisit"]:
                    subset=[row for row in rows if row["width"]==width and row["profile"]==name]
                    vals={}
                    for key in ["ttfb","preview","snapshotChart","fcp","lcp","chart","calendar","assistant","cls","staticBytes"]:
                        sample=[row.get(key) for row in subset if row.get(key) is not None]
                        vals[key]=median(sample) if len(sample)==len(subset) else None
                    print(width,name,"median",vals,flush=True)
        finally:
            await browser.close()
    if any(row["errors"] or row["overflow"] or row["scroll"] or not row.get("shell") for row in rows):
        raise SystemExit("Browser errors, overflow, automatic scrolling or missing shell detected.")


if __name__=="__main__":
    asyncio.run(main())
