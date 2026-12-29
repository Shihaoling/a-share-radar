"""Verify lazy section navigation, failure recovery and refresh stability in Chromium.

Use a built staging URL with public data. This probe uses a fresh, anonymous
browser context, never sends a model request and never modifies server data.
"""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright

SELECTORS = {
    "overview":".market-overview", "sectors":".sector-layout", "trend":".trend-room",
    "valuations":"#vd-tabs", "news":".news-workspace", "reports":".reports-page", "settings":".settings-grid",
    "funds":"#funds-summary", "indices":".ix-groups", "stocks":".stock-directory tbody tr",
}


async def check_dispatch(page):
    """Restore a withheld headline in this tab only, while the reader is halfway down."""
    root = page.locator("#quick-news-results")
    if not await root.evaluate("node=>node.dispatches?.ids.length && state.cloudNews?.articles"):
        return
    if await root.locator(".news-item").count() < 9:
        return
    chip = root.locator(".dispatch-jump")
    assert await chip.evaluate("node=>!node.childElementCount && getComputedStyle(node).position==='static'")
    newest = await root.evaluate("""node=>{
        const id=node.dispatches.ids[0];
        const full=state.cloudNews;
        const omit=rows=>(rows||[]).filter(row=>row.id!==id);
        window.savedFeed=full;
        state.cloudNews={...full,articles:omit(full.articles),recent_articles:omit(full.recent_articles)};
        renderAfterRefresh();
        return 'news-'+id;
    }""")
    assert not await page.evaluate("id=>!!document.getElementById(id)", newest)
    anchor = await root.locator(".news-item").nth(5).evaluate("""node=>{
        node.scrollIntoView({block:'center', behavior:'instant'});
        return [node.id,node.getBoundingClientRect().top];
    }""")
    await page.evaluate("""()=>{
        state.cloudNews=window.savedFeed;
        delete window.savedFeed;
        renderAfterRefresh(new Set(['cloudNews']));
    }""")
    link = chip.get_by_role("button")
    await link.wait_for(timeout=3500)
    shift = await page.evaluate("([id,y])=>document.getElementById(id).getBoundingClientRect().top-y",anchor)
    assert abs(shift)<2, shift
    assert "1 条新资讯" in await link.inner_text()
    y = (await link.bounding_box())["y"]
    await page.evaluate("scrollBy({top:180,behavior:'instant'})")
    await page.evaluate("()=>new Promise(resolve=>requestAnimationFrame(resolve))")
    assert abs((await link.bounding_box())["y"] - y)<2 and 0<=y<180
    await link.click()
    await link.wait_for(state="hidden")
    assert await chip.evaluate("node=>getComputedStyle(node).position==='static'")
    assert await root.locator(".news-item").first.evaluate("""(el,id)=>el.id===id &&
        el.getBoundingClientRect().top>=0 && el.getBoundingClientRect().top<innerHeight""", newest)


async def check_report_date(page, width):
    day = page.locator(".report-day").first
    await day.wait_for()
    if width <= 730:
        assert await day.evaluate("""d=>getComputedStyle(d.querySelector('h4')).position==='static' &&
            d.querySelector('time').getBoundingClientRect().bottom<=d.querySelector('ul').getBoundingClientRect().top+1""")
        return
    # Test the same reader position with and without scroll-linked motion.
    for motion in ("no-preference", "reduce"):
        await page.emulate_media(reduced_motion=motion)
        delta = await day.evaluate("""async d=>{
            const box=el=>el.getBoundingClientRect();
            const stamp=d.querySelector('time');
            const frame=()=>new Promise(requestAnimationFrame);
            scrollTo({top:0,behavior:'instant'});
            await frame();
            const offset=box(stamp).top-box(d).top;
            const start=box(d).top;
            if (box(d).height<360||document.documentElement.scrollHeight-innerHeight<start+90)return 0;
            scrollTo({top:start+85,behavior:'instant'});
            await frame();await frame();await frame();
            const diff=Math.abs(box(stamp).top-(66+offset-1));
            scrollTo({top:0,behavior:'instant'});
            return diff;
        }""")
        assert delta < 2, (width, motion, delta)


async def exercise(browser, url, width, directory):
    page = await browser.new_page(viewport={"width":width,"height":900}, locale="zh-CN",
                                  timezone_id="Asia/Shanghai", reduced_motion="reduce")
    page.set_default_timeout(18000)
    errors, section_reads = [], []
    page.on("pageerror",lambda exc: errors.append(str(exc)))
    slow = asyncio.Event()

    async def intercept(route):
        section_reads.append(route.request.url)
        if len(section_reads)==1:
            return await route.abort()
        await slow.wait()
        await route.continue_()

    await page.route("**/assets/workbench-sections.*", intercept)
    await page.goto(url,wait_until="domcontentloaded", timeout=60000)
    await page.locator("#overview-indices").wait_for()
    assert not section_reads, "Secondary views downloaded on the homepage"
    assert await page.evaluate("scrollY")==0
    def tab(name):
        return page.locator('[data-main-page="'+name+'"]')

    async def verify(name):
        await page.locator(SELECTORS[name]).first.wait_for()
        await page.wait_for_timeout(120)
        assert await page.locator("[data-main-page][aria-current=page]").get_attribute("data-main-page")==name
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (name,width,"horizontal overflow")
        if name == "trend":
            # The toolbar can fit the viewport by squeezing search down to an icon.
            search = page.locator("#trend-search")
            await search.wait_for()
            field, size = await search.evaluate(
                "el=>[el.getBoundingClientRect().width,parseFloat(getComputedStyle(el).fontSize)]")
            assert field >= 130 and size >= (16 if width <= 760 else 12), (width, field, size)
        if name == "reports":
            assert await page.locator(".report-windows > button").count() == 4
            assert not await page.locator(".report-windows select").count()
            assert await page.locator(".report-day .pair-pick").evaluate_all("""buttons=>buttons.every(button=>{
                const rect=button.getBoundingClientRect(),row=button.closest("li");
                const bounds=row.getBoundingClientRect();
                return rect.top>=bounds.top && rect.bottom<=bounds.bottom &&
                    Array.from(row.querySelectorAll("strong,.report-kicker,.report-tags")).every(node=>{
                        const text=node.getBoundingClientRect();
                        return !text.width||text.right<=rect.left||text.top>=rect.bottom||text.bottom<=rect.top;
                    });
            })"""), (width, "compare button overlaps a report")
            await check_report_date(page, width)
        if width<=760:
            assert await page.locator(".nav button.active").evaluate("""button => {
                const rect=button.getBoundingClientRect(), nav=button.parentElement.getBoundingClientRect();
                return rect.left>=nav.left-1&&rect.right<=nav.right+1;
            }"""), (name,width,"selected tab outside viewport")
        assert not errors, (name,errors)
        if directory:
            directory.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=directory/f"{name}-{width}.png")

    await verify("overview")
    rail=page.locator("#index-rail")
    pager=page.locator("#index-pages")
    if await rail.locator(".stat-card").count()>=5:
        # The rail depends on the actual width after the sidebar and any
        # docked conversation have taken their share of the viewport.
        stacked=await page.locator("#overview-indices").evaluate("el=>el.getBoundingClientRect().width<800")
        assert await pager.is_visible()==stacked,(width,"index pagination")
        if stacked:
            back=pager.get_by_role("button",name="上一组指数")
            assert await back.is_disabled()
            await pager.get_by_role("button",name="下一组指数").click()
            await page.wait_for_function("() => document.querySelector('#index-rail').scrollLeft>1")
            await back.click()
            await page.wait_for_function("() => document.querySelector('#index-rail').scrollLeft<1")
            assert await rail.evaluate('''el=>[...el.children].every(card=>
                [...card.querySelectorAll('.stat-value,.change')].every(value=>
                value.getBoundingClientRect().right<=card.getBoundingClientRect().right+1))''')
        elif width>760:
            assert await page.locator(".topbar").evaluate("el=>getComputedStyle(el).position==='fixed'")
    # A real revalidation between press and click used to replace the
    # breadcrumb in WebKit and Chromium, causing the click to disappear.
    await page.locator("html[data-tide]").wait_for(state="attached")
    target=await page.locator("#overview-jump").bounding_box()
    await page.mouse.move(target["x"]+target["width"]/2,target["y"]+target["height"]/2)
    await page.mouse.down()
    await page.evaluate("window.dispatchEvent(new Event('guanlan:fundamentals-ready'))")
    await page.wait_for_timeout(100)
    await page.mouse.up()
    outline=page.locator("#overview-map[open]")
    await outline.wait_for()
    assert await outline.locator('[aria-current="location"]').count()==1
    await outline.locator('[data-jump="indices"]').focus()
    await page.keyboard.press("ArrowRight")
    assert await page.evaluate("!!document.activeElement.dataset.jump && document.activeElement.dataset.jump!=='indices'")
    await page.keyboard.press("Escape")
    await outline.wait_for(state="detached")
    picker=page.locator("#nav-picker-trigger")
    if width<=760:
        await picker.wait_for()
        await page.evaluate("window.scrollTo({top:300,behavior:'instant'})")
        await page.wait_for_timeout(100)
        await picker.click()
        box=page.get_by_role("dialog",name="全部栏目")
        items=await box.locator("[data-pick-page]").evaluate_all("els=>els.map(e=>e.dataset.pickPage)")
        assert sorted(items)==sorted(SELECTORS), items
        assert await box.get_by_role("button",name="估值筛选").get_attribute("data-pick-page")=="valuations"
        assert await box.locator('[aria-current="page"]').get_attribute("data-pick-page")=="overview"
        if directory:
            await page.screenshot(path=directory/f"picker-{width}.png")
        start=await page.evaluate("scrollY")
        await page.mouse.move(3,3)
        await page.mouse.wheel(0,600)
        await page.wait_for_timeout(180)
        assert abs(await page.evaluate("scrollY")-start)<2
        await page.keyboard.press("Escape")
        await box.wait_for(state="detached")
        assert await picker.evaluate("el=>document.activeElement===el")
        assert abs(await page.evaluate("scrollY")-start)<2
    else:
        assert not await picker.is_visible()
    await tab("news").click()
    await page.locator(".section-loading button").click()
    await tab("trend").click()
    await tab("overview").click()
    slow.set()
    await verify("overview")
    await tab("news").click()
    await verify("news")
    await page.locator("#quick-news-results .news-item").first.wait_for()
    await check_dispatch(page)
    event = page.locator("details.digest-global")
    if await event.count():
        await event.locator("summary").first.click()
        await page.locator("#news-search").fill("科技")
        assert await event.evaluate("el=>el.open")
        assert await page.locator("#news-search").input_value()=="科技"
        await page.locator("#news-search").fill("")
        await event.locator("summary").first.click()
    pager = page.locator('#quick-news-results [aria-label="第 2 页"]')
    if await pager.count():
        await pager.click()
        await page.locator('#quick-news-results [aria-label="第 2 页"][aria-current="page"]').wait_for()
    await page.locator("#section-news-policy").click()
    await page.locator(".policy-panel").first.wait_for()
    await page.locator("#section-news-announcements").click()
    await page.locator("#announcement-search").wait_for()
    for name in ("sectors","trend","reports","stocks","indices","funds","settings","overview"):
        if width<=760 and name in ("trend","settings","overview"):
            await picker.click()
            await page.locator('[data-pick-page="'+name+'"]').click()
            await page.locator("#nav-picker").wait_for(state="detached")
        else:
            await tab(name).click()
        await verify(name)
    assert len(section_reads)==2 and section_reads[0]==section_reads[1], "Expected one retry and no further downloads"
    assert not errors,errors
    print(f"{width}px · navigation, one failure and one retry, search, tabs and overflow passed",flush=True)
    await page.close()


async def check_trend_delivery(browser, url, width):
    """Delay an isolated fixture until the reader is already searching the board list."""
    page = await browser.new_page(viewport={"width": width, "height": 840}, locale="zh-CN",
                                  timezone_id="Asia/Shanghai", reduced_motion="reduce")
    page.set_default_timeout(18000)
    release = asyncio.Event()
    errors, requests = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    document_id = "stock-api-news-" + "a" * 24
    path = "data/cloud-articles/" + "1" * 64 + ".json"
    body = "这段文字由浏览器测试提供，用于核对正文是否按需加载。"
    packet = {}

    async def delay(route):
        await release.wait()
        await route.fulfill(json=packet)

    async def story(route):
        requests.append(route.request.url)
        await route.fulfill(json={"status": "complete", "id": document_id, "full_text": body})

    await page.route("**/data/trend-brief.json*", delay)
    await page.route("**/" + path + "*", story)
    try:
        await page.goto(url.split("#")[0]+"#trend", wait_until="domcontentloaded", timeout=60000)
        search = page.locator("#trend-search")
        await search.wait_for()
        label = await page.locator(".panel:has(> #trend-index-table) .panel-subtitle").inner_text()
        day = re.search(r"\d{4}-\d{2}-\d{2}", label).group()
        stamp = day + "T15:00:00+08:00"
        packet.update(schema_version=1, source="minimax_trend_brief", generated_at=stamp, status="ready",
                      trade_date=day, period_start=day, window=10, cases=[],
                      sections={key: {"text": "检验简报晚到后阅读位置保持稳定。", "refs": ["S1"]}
                                for key in ("market", "economy", "global")},
                      references={"S1": {"title": "测试原文", "source": "测试快讯", "published_at": stamp,
                                         "id": document_id, "kind": "reported", "article_text_url": "./"+path}})
        await search.evaluate("e=>{e.scrollIntoView({block:'center',behavior:'instant'});e.focus({preventScroll:true})}")
        await search.fill("行")
        before = (await search.bounding_box())["y"]
        assert not await page.locator(".brief-topics").count()
        release.set()
        parents = page.locator(".brief-topics .brief-sources")
        await parents.first.wait_for()
        after = (await search.bounding_box())["y"]
        assert abs(after-before) < 2, (width, before, after)
        assert await search.evaluate("e=>e===document.activeElement&&e.value==='行'")
        assert not requests
        for i in range(2):
            panel = parents.nth(i)
            await panel.locator(":scope > summary").click()
            await panel.locator(".weekly-headline summary").click()
            await panel.get_by_text(body, exact=True).wait_for()
        assert len(requests) == 1 and not errors, (requests, errors)
        print(f"{width}px · delayed brief, search position and article reuse passed", flush=True)
    finally:
        release.set()
        await page.close()


async def check_asset_delivery(browser, url):
    """Withhold CSS, then fail each entry file once in a fresh context."""
    for target in ("slow-style","style","main","tools","permanent-style","permanent-main","permanent-tools"):
        retries=[]
        gate=asyncio.Event()
        errors=[]
        page=await browser.new_page(viewport={"width":1280,"height":860},
                                    locale="zh-CN",timezone_id="Asia/Shanghai")
        page.set_default_timeout(12000)
        page.on("pageerror",lambda exc: errors.append(str(exc)))

        async def intercept(route):
            file=route.request.url
            if "workbench-"+target.split("-")[-1]+"." not in file:
                return await route.continue_()
            retries.append("retry=1" in file)
            if target=="slow-style":
                await gate.wait()
                return await route.continue_()
            if len(retries)==1 or target.startswith("permanent-"):
                return await route.abort()
            return await route.continue_()

        await page.route("**/assets/workbench-*",intercept)
        try:
            await page.goto(url,wait_until="commit")
            if target=="slow-style":
                await page.wait_for_function("() => performance.getEntriesByName('first-contentful-paint').length>0")
                assert await page.locator(".opening-brand").is_visible()
                assert not await page.locator(".market-overview").count()
                gate.set()
            if target.startswith("permanent-"):
                if target=="permanent-tools":
                    await page.locator(".market-overview").wait_for()
                await page.locator("#asset-retry").wait_for()
                assert await page.locator("body > #asset-retry").count()==1
            else:
                await page.locator(".market-overview").wait_for()
                await page.locator("#assistant-toggle").wait_for()
                await page.wait_for_function("() => getComputedStyle(document.querySelector('.shell')).display==='grid'")
                assert not await page.locator("#asset-retry").count()
                assert await page.locator("#assistant-toggle").count()==1
            assert retries==([False] if target=="slow-style" else [False,True]), (target,retries)
            assert not errors, (target,errors)
            print(target+" · passed · first paint and bounded recovery")
        finally:
            gate.set()
            await page.close()



async def check_opening_session(browser,url):
    """Use a fixed, synthetic Friday with a stale 14:57 tick and a real 15:00 bar."""
    day="2026-12-11"
    def stamp(hm):
        return f"{day}T{hm}:00+08:00"
    ids={"sh000001":"上证指数","sz399001":"深证成指","sz399006":"创业板指"}
    market=[dict(id=k,name=name,provider="stock_api",quote_date=day,quote_timestamp=stamp("14:57"),
                 price=980,previous_close=1000,change_pct=-2) for k,name in ids.items()]
    bars={k:{day:dict(date=day,as_of=stamp("15:00"),complete=True,provider="stock_api",
                      close=990,change_pct=-1)} for k in ids}
    series=[[stamp(t),n] for t,n in [("09:30",999),("09:59",1005),("10:01",1008),("11:30",1001),
                                      ("13:00",1002),("13:15",994),("14:57",980)]]
    archive=dict(trade_date=day,series={"sh000001":series},recovered={"sh000001":[[stamp("09:59"),900]]})
    data=dict(source="market_opening",schema_version=1,session="closed",day="2026-12-12",
              issued_at="2026-12-12T21:00:00+08:00",market=market,bars=bars,recovery={"previous_session":archive})
    for mode,width in [("desktop",1440),("mobile",320),("daylight",390),("overseas",390),("expired",390),("monday",390)]:
        page=await browser.new_page(viewport={"width":width,"height":820},timezone_id="Asia/Shanghai")
        page.set_default_timeout(5000)
        errors=[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        payload=dict(data)
        payload["quick"]={"date":day,"metrics":{"trading_amount":[day,1.321e12],
            "financing_balance":["2026-12-10",2.21e12],
            "pe_ttm":["2026-12-12" if mode=="mobile" else day,14.65]}}
        now="2026-12-12T21:10:00+08:00"
        if mode=="daylight":
            now="2026-12-12T10:30:00+08:00"
            payload["issued_at"]=now
        if mode in ("expired","monday"):
            now="2026-12-14T10:30:00+08:00"
            payload.update(day="2026-12-14",session="morning",issued_at=(
                "2026-12-14T10:15:00+08:00" if mode=="expired" else now))
            if mode=="expired":
                payload["market"]=[dict(q,quote_date="2026-12-14",
                    quote_timestamp="2026-12-14T10:15:00+08:00") for q in market]
        await page.clock.set_fixed_time(now)
        gate=asyncio.Event()
        async def stage(route):
            if "workbench-main." in route.request.url:
                await gate.wait()
                await route.continue_()
            elif route.request.resource_type=="document":
                response=await route.fetch()
                doc,n=re.subn(r'(<template id="market-opening">).*?(</template>)',
                       lambda m:m[1]+json.dumps(payload)+m[2],await response.text(),flags=re.S)
                assert n==1
                await route.fulfill(response=response,body=doc)
            else:
                await route.continue_()
        try:
            await page.route("**/*",stage)
            await page.goto(url+("?index=HSI" if mode=="overseas" else ""),wait_until="commit")
            await page.locator("#opening-readings").wait_for(state="attached")
            await page.locator(".opening-view[data-night],.opening-view[data-light]").wait_for()
            graph=page.locator("#opening-session svg")
            intro=page.locator("#opening-readings")
            if mode in ("desktop","mobile","daylight"):
                await graph.wait_for()
                day_mode=mode=="daylight"
                accent="rgb(167, 29, 54)" if day_mode else "rgb(255, 218, 154)"
                base="rgb(255, 240, 227)" if day_mode else "rgb(35, 13, 25)"
                shell=page.locator(".opening-view")
                assert await shell.evaluate("e=>getComputedStyle(e).backgroundColor")==base
                assert await graph.evaluate("e=>getComputedStyle(e).color")==accent
                assert accent in await shell.locator(".opening-track").evaluate(
                    "e=>getComputedStyle(e,'::after').backgroundImage")
                assert "990.00" in await intro.inner_text() and "980.00" not in await intro.inner_text()
                # The lunch break is collapsed at the midpoint of a 240-minute trading axis.
                assert await graph.locator("path").count()==1
                assert "11:30 / 13:00" in await page.locator("#opening-session footer").inner_text()
                metrics=page.locator("#opening-key-data")
                assert "1.32 万亿元" in await metrics.inner_text()
                assert await metrics.locator("time").last.get_attribute("datetime")=="2026-12-10"
                assert ("14.65 倍" in await metrics.inner_text())==(mode!="mobile")
                rect=await graph.bounding_box()
                tip=page.locator("#opening-session>div span")
                for minute,expected in [(29.5,"1,005.00 +0.50%"),(30.5,"10:00 · 未采集到数据"),
                                        (119.9,"11:30:00"),(120.5,"13:00:00"),(239.85,"990.00 -1.00%")]:
                    # Fractional coordinates keep adjacent minutes distinct even on narrow screens.
                    await graph.dispatch_event("pointermove",{"clientX":rect["x"]+rect["width"]*minute/240,
                                                               "clientY":rect["y"]+10})
                    value=await tip.inner_text()
                    assert expected in value,(width,minute,expected,value)
                    if minute==30.5:
                        rise="rgb(185, 39, 65)" if day_mode else "rgb(255, 152, 162)"
                        assert await tip.evaluate("e=>getComputedStyle(e).color")==rise
                fall="rgb(0, 117, 86)" if day_mode else "rgb(89, 221, 190)"
                assert await tip.locator("strong").evaluate("e=>getComputedStyle(e).color")==fall
                await graph.dispatch_event("pointerleave")
                assert "09:30–15:00" in await tip.inner_text()
            else:
                assert not await graph.count() and not await intro.inner_text()
                assert not await page.locator("#opening-key-data dd").count()
            assert await page.evaluate("scrollY===0&&document.documentElement.scrollWidth<=innerWidth")
            assert not errors,errors
            print("snapshot",mode,"passed")
        finally:
            gate.set()
            await page.unroute_all(behavior="wait")
            await page.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--delivery",action="store_true",help="Simulate stalled or failed assets on a staged build")
    parser.add_argument("--width",nargs="+",type=int,default=[1440,390])
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            if args.delivery:
                await check_opening_session(browser,args.url)
                await check_asset_delivery(browser,args.url)
            for width in args.width:
                await exercise(browser,args.url,width,args.screens)
                if args.delivery:
                    await check_trend_delivery(browser,args.url,width)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
