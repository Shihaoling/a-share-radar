"""Time anonymous, published-data lookups in a new isolated browser profile.

Use on your own deployment. The fixed questions hit the read-only routes
tested by test_research_local_answers. No cookies, user text or answer bodies
are written to disk. One run submits two questions and never forces a retry.
"""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

QUERIES = (
    ("etf", "宽基 ETF 最近一日和近五日的净申赎估算分别是多少？"),
    ("bank", "中证银行指数行情"),
)
# The browser measures each stage on the same performance clock. Do not consume
# or clone network bodies. Record only when content became visible.
TRACE = """
(() => {
 const timings=[];
 document.addEventListener('submit', event => {
   if (!event.target.closest('#research-assistant')) return;
   timings.push({send:performance.now()});
 }, true);
 const observed=new MutationObserver(()=>{
   const m=timings.at(-1);
   if(!m||m.ready)return;
   const container=document.querySelector('.assistant-turn:last-child');
   if(!container||document.querySelectorAll('.assistant-turn').length!==timings.length)return;
   const delta=()=>Math.round(performance.now()-m.send);
   if(container.querySelector('.assistant-steps li')) m.step??=delta();
   if(container.querySelector('.assistant-local-preview'))m.preview??=delta();
   const answer=container.querySelector('.assistant-response');
   if(!answer?.textContent?.trim()||m.text!==undefined)return;
   m.text=delta();
   m.error=Boolean(answer.querySelector('.assistant-error'));
   requestAnimationFrame(()=>requestAnimationFrame(()=>{m.ready=delta()}));
 });
 observed.observe(document,{subtree:true,childList:true});
 window.assistantLab=()=>{
   const m=timings.at(-1);
   if(!m)return {};
   const resource=performance.getEntriesByType('resource')
     .filter(e=>e.name.endsWith('/api/research-assistant/chat')&&e.startTime>=m.send).at(-1);
   const stage=document.querySelector('.assistant-turn:last-child .assistant-progress');
   const data={...m};
   delete data.send;
   if(stage?.dataset.serviceMs)data.service=Number(stage.dataset.serviceMs);
   if(resource){
      for(const [key,prop] of Object.entries({queued:"fetchStart",sent:"requestStart",headers:"responseStart",body:"responseEnd"}))
        if(resource[prop])data[key]=Math.round(resource[prop]-m.send);
      data.transfer=resource.transferSize;
      data.protocol=resource.nextHopProtocol;
   }
   return data;
 };
})();
"""
def measure(url, chrome, timeout, count, output):
    if urlsplit(url).scheme not in {'https','http'} or urlsplit(url).username:
        raise ValueError("A public workbench URL is required")
    results=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=chrome)
        try:
            page=browser.new_page(viewport={"width":1440,"height":980},locale="zh-CN",timezone_id="Asia/Shanghai")
            page.set_default_timeout(timeout*1000)
            errors=[]
            page.on("pageerror",lambda exc:errors.append(type(exc).__name__))
            page.add_init_script(script=TRACE)
            page.goto(url,wait_until="commit")
            page.locator("#assistant-toggle").click()
            page.locator("#assistant-history-note").filter(has_text="未登录").wait_for()
            opened=page.evaluate("Math.round(performance.now())")
            for n,(kind,query) in enumerate(QUERIES[:count],1):
                page.fill("#assistant-input",query)
                page.locator("#assistant-send").click()
                page.wait_for_function("() => window.assistantLab().ready !== undefined")
                page.locator("#assistant-stop").wait_for(state="hidden")
                page.wait_for_timeout(180)
                result=page.evaluate("window.assistantLab()")
                result.update(kind=kind,opened=opened,errors=len(errors))
                results.append(result)
                print(json.dumps(result),flush=True)
                if output:
                    output.write_text(json.dumps(results,indent=2)+"\n")
                if result.get("error") or errors:
                    raise RuntimeError("Assistant returned an error; stopping")
                if n<count:
                    page.wait_for_timeout(950)
        finally:
            browser.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--timeout",type=int,default=75)
    parser.add_argument("--count",type=int,choices=(1,2),default=2)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    measure(args.url,args.chrome,args.timeout,args.count,args.out)
