"""Check public tab first reads with a delayed main bundle and blocked revalidation.

Run against a staged snapshot with policy documents, announcements and news.
Pass --at in Shanghai time within 15 minutes of the staged opening publication.
"""
import argparse
import asyncio
from datetime import datetime
import os
from pathlib import Path
from playwright.async_api import async_playwright, expect

PAGES = (
    ("news-policy","policy-watch",".policy-panel:not(.policy-preview) .policy-title","#policy-search"),
    ("news","cloud-news","#quick-news-results .news-item","#news-search"),
    ("news-announcements","company-announcements","article[id^=announcement-]","#announcement-search"),
)


async def exercise(browser,base,target,width,at,shots):
    tab,file,item,box = target
    page=await browser.new_page(viewport={"width":width,"height":885},locale="zh-CN",timezone_id="Asia/Shanghai")
    page.set_default_timeout(10500)
    await page.clock.install(time=at)
    main,first,revalidate=asyncio.Event(),asyncio.Event(),asyncio.Event()
    failures,requests=[],[]
    page.on("pageerror",lambda e:failures.append(str(e)))

    async def gate(route):
        url=route.request.url.split("?")[0]
        if "/assets/workbench-main." in url:
            await main.wait()
        elif url.endswith("/data/"+file+".json"):
            requests.append(url)
            await (first if len(requests)==1 else revalidate).wait()
        elif "/api/research-assistant/" in url:
            assert route.request.method=="GET"
            return await route.fulfill(json={"mode":"guest","items":[]})
        return await route.continue_()
    await page.route("**/*",gate)
    try:
        await page.goto(base.rstrip("/")+"/#"+tab,wait_until="commit")
        if tab=="news-policy":
            links=page.locator(".opening-library a")
            await links.first.wait_for()
            assert await links.count() in (1,2,3)
            chosen=await links.first.get_attribute("href")
            assert ".gov.cn/" in chosen and await links.first.get_attribute("target")=="_blank"
            assert await links.first.get_attribute("rel")=="noopener noreferrer"
            if shots:
                shots.mkdir(parents=True,exist_ok=True)
                await page.screenshot(path=shots/f"policy-opening-{width}.png")
        await page.locator("#opening-readings").wait_for(state="attached")
        await page.wait_for_timeout(150)
        await page.clock.fast_forward(11200)
        main.set()
        if tab=="news-policy":
            await page.locator(".policy-preview .policy-title").first.wait_for()
        else:
            await page.locator(box).wait_for()
        first.set()
        await page.locator(item).first.wait_for()
        await page.wait_for_timeout(300)
        assert len(requests)==1,(tab,requests)
        label=await page.locator(item).first.inner_text()
        await page.locator(box).fill("不保存查询文本")
        await page.reload(wait_until="commit")
        await page.locator(item).first.wait_for()
        await expect(page.locator(box)).to_have_value("")
        assert (await page.locator(item).first.inner_text())[:10]==label[:10]
        assert len(requests)==2,(tab,requests)
        revalidate.set()
        await page.wait_for_load_state("domcontentloaded")
        assert not failures,failures
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print(width,tab,"one 11s request, cached while revalidating, no saved search",flush=True)
    finally:
        main.set()
        first.set()
        revalidate.set()
        await page.close()


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--at",type=datetime.fromisoformat,required=True)
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for w in (1440,390):
                for target in PAGES:
                    await exercise(browser,args.url,target,w,args.at,args.screens)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
