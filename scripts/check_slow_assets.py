"""Reproduce the 70-second pending transfer and verify single execution after recovery."""
import os, asyncio, sys, time
from playwright.async_api import async_playwright
async def test(b,url,kind):
    page=await b.new_page(viewport={'width':1440,'height':940},timezone_id="Asia/Shanghai")
    # Observe even a very short preview. Keep the clock aligned with the
    # current public snapshot so that real trading-day guards are exercised.
    await page.add_init_script("""(() => {
      const observer=new MutationObserver(()=>{
        const chart=document.querySelector('#opening-session svg');
        if(chart && chart.getBoundingClientRect().height>0){
          window.previewSeen=performance.now();
          observer.disconnect();
        }
      });
      observer.observe(document,{childList:true,subtree:true});
    })()""")
    errors=[];calls=[];hold=asyncio.Event()
    page.on("pageerror",lambda e: errors.append(str(e)))
    async def wait(route):
        if "workbench-"+kind+"." in route.request.url:
            retry='retry=1' in route.request.url
            calls.append(retry)
            if not retry:await hold.wait()
        await route.continue_()
    await page.route("**/assets/workbench-*",wait)
    t=time.monotonic()
    try:
        await page.goto(url,wait_until='commit')
        await page.wait_for_function('()=>window.previewSeen>0',timeout=3000)
        await page.locator('#overview-trend .session-line').first.wait_for(timeout=14000)
        await page.locator('#assistant-toggle').wait_for(timeout=8000)
        print(kind,'preview ms',round(await page.evaluate("window.previewSeen")),
              'fully interactive',round(time.monotonic()-t,3),calls,errors,flush=True)
        assert calls==[False,True] and not errors
        await page.locator('#compass-context').click()
        await page.locator('.compass-macro').first.wait_for(timeout=3000)
        await page.wait_for_timeout(max(0,70000-int((time.monotonic()-t)*1000)))
        hold.set()
        await page.wait_for_timeout(1200)
        assert await page.locator('#assistant-toggle').count()==1 and await page.locator('.market-overview').count()==1
        assert await page.locator('.compass-macro').count()==6
        assert await page.locator('script[src*="workbench-main."]').count()==1
        assert await page.locator('script[src*="workbench-tools."]').count()==1
        assert not errors,errors
        print(kind,'late response did not reset app or tab',round(time.monotonic()-t,2),flush=True)
    finally:
        hold.set()
        await page.close()
async def main():
    async with async_playwright() as pw:
        b=await pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROME_BIN'))
        try:
            await asyncio.gather(*(test(b,sys.argv[1],k) for k in ('style','main','tools')))
        finally:
            await b.close()
if __name__=='__main__':
    asyncio.run(main())
