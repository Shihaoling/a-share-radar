"""Exercise the public calendar in an isolated browser without changing content."""
import argparse
import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright


async def check(browser,url,width,scenario,screens):
    page=await browser.new_page(viewport={"width":width,"height":910},timezone_id="Asia/Shanghai",locale="zh-CN",
                                reduced_motion="reduce")
    page.set_default_timeout(24000)
    errors,reads=[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    resume=asyncio.Event()
    if scenario=="fallback":
        resume.set()
    async def intercept(route):
        if "calendar-current.json" in route.request.url:
            reads.append("month")
            if scenario=="fallback":
                return await route.fulfill(status=404,body="{}")
        else:
            reads.append("all")
            await resume.wait()
        await route.continue_()
    try:
        if scenario=="fallback":
            async def no_inline(route):
                response=await route.fetch()
                body=(await response.text()).replace('"economicCalendar":','"suppressedCalendar":')
                await route.fulfill(response=response,body=body)
            await page.route(url,no_inline)
        await page.route("**/data/economic-calendar*.json",intercept)
        await page.goto(url,wait_until="domcontentloaded",timeout=70000)
        event=page.locator(".economic-event")
        await event.first.wait_for()
        await page.wait_for_timeout(700)
        assert reads in ([["month","all"]] if scenario=="fallback" else [[],["month"]]),reads
        calendar=page.locator(".economic-calendar")
        await calendar.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
        await page.wait_for_timeout(110)
        day=page.locator('.economic-day [aria-current="date"]')
        assert await day.count()==1
        assert await page.locator(".economic-month-stats").count()==1
        assert await event.evaluate_all("""items=>items.every(button=>{
          const box=button.closest('td').getBoundingClientRect()
          return [...button.children].every(el=>{
            const r=el.getBoundingClientRect()
            return !r.width||r.left>=box.left-1&&r.right<=box.right+1
          })
        })"""),"A calendar label extends into an adjacent date"
        before=await page.evaluate("scrollY")
        initial=await event.count()
        await event.first.click()
        await page.locator(".economic-formula").wait_for()
        await page.wait_for_timeout(100)
        assert abs(await page.evaluate("scrollY")-before)<3,(width,before,await page.evaluate("scrollY"))
        assert await page.locator('.economic-event[aria-pressed="true"]').count()==1
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if screens:
            screens.mkdir(exist_ok=True,parents=True)
            await calendar.screenshot(path=screens/f"calendar-{width}.png")
        next_month=page.get_by_role("button",name="下一月",exact=True)
        current=await page.locator("#economic-month").inner_text()
        await next_month.click()
        assert await page.locator("#economic-month").inner_text()!=current
        assert await day.count()==0
        if scenario=="normal":
            await page.locator('.economic-grid[aria-busy="true"]').wait_for()
            assert "暂无" not in await page.locator("#economic-selection").inner_text()
            await next_month.click()
            await page.get_by_role("button",name="上一月",exact=True).click()
            await page.wait_for_timeout(120)
            anchor=await page.locator("#economic-month").bounding_box()
            resume.set()
            await page.locator('.economic-grid[aria-busy="false"]').wait_for()
            await page.wait_for_timeout(150)
            after=await page.locator("#economic-month").bounding_box()
            assert abs(anchor["y"]-after["y"])<3,(anchor,after)
            assert await page.evaluate("document.activeElement?.getAttribute('aria-label')")== "上一月"
        await page.get_by_role("button",name="回到今天",exact=True).click()
        assert await event.count()==initial
        assert await day.count()==1
        assert not errors,errors
        assert reads in (["month","all"],["all"]),reads
        print(width,scenario,"passed",initial,"events, one archive request")
    finally:
        resume.set()
        await page.unroute_all(behavior="wait")
        await page.close()


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.getenv("CHROME_BIN"))
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--width",type=int,nargs="+",default=[1440,390,320,768])
    args=parser.parse_args()
    async with async_playwright() as engine:
        browser=await engine.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for width in args.width:
                await check(browser,args.url,width,"normal",args.screens)
            await check(browser,args.url,args.width[0],"fallback",None)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
