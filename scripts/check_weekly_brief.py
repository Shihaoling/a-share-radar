"""Exercise weekly updates with a slow, synthetic article on a local build."""
import argparse
import asyncio
import os
import re
from playwright.async_api import async_playwright, expect

STAMP = "2026-12-12T01:01:00+08:00"
NOW = "2026-12-12T21:35:00+08:00"
DOC = "./data/cloud-articles/"+"b"*64+".json"


def brief():
    sections={k:{"text":"周度样例","news":[]} for k in ("market","week_news","weekend_news","outlook")}
    sections["weekend_news"]["text"]="暂无周末资讯。"
    return {"schema_version":1,"source":"weekend_market_brief","generated_at":STAMP,
        "week_start":"2026-12-07","week_end":"2026-12-11","market_through":"2026-12-11",
        "next_trade_day":"2026-12-14","sections":sections,"activity":{
            "after":STAMP,"latest_at":NOW,"updated_at":NOW,"news_count":5,"news":[
                {"id":"sample","title":"政策发布情况","published_at":NOW,"source":"样本来源",
                 "article_text_url":DOC}] }}


async def check(browser,url,width,wrong):
    page=await browser.new_page(viewport={"width":width,"height":900},locale="zh-CN",timezone_id="Asia/Shanghai")
    page.set_default_timeout(12000)
    await page.clock.set_fixed_time("2026-12-12T22:31:00+08:00")
    errors,requests=[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    hold=asyncio.Event()
    async def intercept(route):
        req=route.request
        if req.is_navigation_request() and req.resource_type=="document":
            response=await route.fetch()
            content=await response.text()
            content=re.sub(r'(<template id="market-opening">).*?(</template>)',r'\1\2',content,flags=re.S)
            return await route.fulfill(response=response,body=content)
        if req.url.endswith('/weekend-brief.json'):
            return await route.fulfill(json=brief())
        if req.url.endswith(DOC[1:]):
            requests.append(req.url)
            await hold.wait()
            false_id=wrong and len(requests)==1
            return await route.fulfill(json={"status":"complete","id":"other" if false_id else "sample",
                "full_text":"其他正文" if false_id else "已核验的正文"})
        if "/api/research-assistant/" in req.url:
            assert req.method=="GET"
            return await route.fulfill(json={"mode":"guest","items":[]})
        await route.continue_()
    await page.route("**/*",intercept)
    try:
        await page.goto(url.rstrip("/")+"/#news-summary",wait_until="commit")
        panel=page.locator(".market-info-topics")
        headline=panel.locator(".weekly-headline>summary").first
        await headline.wait_for()
        assert "暂无周末资讯" not in await panel.inner_text() and not requests
        await headline.click()
        body=panel.locator(".weekly-headline[open] .news-article-body").first
        await expect(body).to_have_text("正在加载正文…")
        for _ in range(3):
            await page.evaluate("() => renderAfterRefresh()")
            await page.wait_for_timeout(90)
            await expect(body).to_have_text("正在加载正文…")
        assert len(requests)==1,requests
        hold.set()
        if wrong:
            await expect(body).to_contain_text("正文加载未完成")
            assert "其他正文" not in await panel.inner_text()
            await headline.click()
            await headline.click()
        await expect(body).to_have_text("已核验的正文")
        await headline.click()
        await headline.click()
        await expect(body).to_have_text("已核验的正文")
        assert len(requests)==1+int(wrong) and not errors,(requests,errors)
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print("weekly",width,"wrong-id retry" if wrong else "slow response","requests",len(requests),"ok",flush=True)
    finally:
        hold.set()
        await page.close()


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for width,wrong in [(1440,False),(390,True),(320,False)]:
                await check(browser,args.url,width,wrong)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
