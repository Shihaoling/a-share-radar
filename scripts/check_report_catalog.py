"""Simulate a slow public report catalog and optional tools without a model call."""
import argparse
import asyncio
from datetime import datetime
import os
from pathlib import Path
from playwright.async_api import async_playwright, expect


async def check(browser, url, width, shots):
    page = await browser.new_page(viewport={"width":width, "height":900},
                                  locale="zh-CN", timezone_id="Asia/Shanghai")
    page.set_default_timeout(9500)
    await page.clock.install(time=datetime.fromisoformat("2026-12-12T22:08:00+08:00"))
    requests, errors = [], []
    main, tools, catalog = asyncio.Event(), asyncio.Event(), asyncio.Event()
    page.on("pageerror",lambda e: errors.append(str(e)))

    async def gate(route):
        name = route.request.url.split("?")[0]
        if "/assets/workbench-main." in name:
            await main.wait()
        elif "/assets/workbench-tools." in name:
            await tools.wait()
        elif name.endswith("/reports/index.json"):
            requests.append(name)
            if len(requests)>1:
                await catalog.wait()
        elif "/api/research-assistant/" in name:
            assert route.request.method=="GET"
            return await route.fulfill(json={"mode":"guest","items":[]})
        await route.continue_()

    await page.route("**/*",gate)
    try:
        await page.goto(url.rstrip("/")+"/#reports",wait_until="commit")
        await page.locator(".opening-library a").first.wait_for()
        assert await page.locator(".opening-library a").count()==3
        initial = await page.locator(".opening-library a").first.get_attribute("href")
        assert initial.startswith("./reports/?id=")
        if shots:
            shots.mkdir(parents=True,exist_ok=True)
            await page.screenshot(path=shots/f"opening-reports-{width}.png")
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        await page.clock.fast_forward(11200)
        main.set()
        await page.locator("#report-results .report-link").first.wait_for()
        assert len(requests)==1, requests
        assert initial == await page.locator("#report-results .report-link").first.get_attribute("href")
        await page.locator("#report-search").fill("硅光互连")
        await page.locator("#report-ask-body").click()
        assert not await page.locator("#assistant-input").count()
        tools.set()
        await expect(page.locator("#assistant-input")).to_have_value("哪些研报正文提到“硅光互连”？")
        await page.reload(wait_until="commit")
        await page.locator("#report-results .report-link").first.wait_for()
        assert len(requests)==2, requests
        assert initial == await page.locator("#report-results .report-link").first.get_attribute("href")
        await expect(page.locator("#report-search")).to_have_value("")
        await expect(page.locator("#assistant-input")).to_have_value("")
        catalog.set()
        await page.wait_for_load_state("domcontentloaded")
        assert not errors, errors
        print(f"{width}px · public preview, one request after 11s, queued draft and warm directory passed",flush=True)
    finally:
        main.set()
        tools.set()
        catalog.set()
        await page.unroute_all(behavior="wait")
        await page.close()


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Staged workbench URL with a populated public report catalog")
    parser.add_argument("--chrome", default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--screens",type=Path)
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True, executable_path=args.chrome)
        try:
            for width in (1440,390,320):
                await check(browser,args.url,width,args.screens)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
