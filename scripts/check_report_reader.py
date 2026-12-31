"""Exercise the PDF reader without fetching any publisher's document or calling a model."""
import argparse
import asyncio
import html
import json
import os
import re
from pathlib import Path
from playwright.async_api import async_playwright

IDENT = "a"*24


async def fixture(browser, *, landscape=False):
    page=await browser.new_page()
    await page.set_content("""<style>@page {size:A4;margin:20mm} article{break-after:page}
        body{font:20px sans-serif}</style>"""+"".join(
        f"<article>Test report &nbsp; | &nbsp; {i}<p>Quantities and dates</p></article>" for i in range(1,9)))
    if landscape:
        await page.add_style_tag(content="@page {size: 320mm 180mm; margin:20mm}")
    pdf=await page.pdf(prefer_css_page_size=True)
    await page.close()
    return pdf


async def check(browser,base,document,width,variant,shots):
    page=await browser.new_page(viewport={"width":width,"height":850},timezone_id="Asia/Shanghai",locale="zh-CN")
    page.set_default_timeout(11500)
    errors,downloads,posts=[],[],[]
    release=asyncio.Event()
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    details={"schema_version":1,"source":"primary_research_reports",
             "report":{"id":IDENT,"date":"2026-12-11","title":"样本行业研究与年度展望","broker":"示例研究部",
                       "sectors":["半导体","半导体设备"],"url":"https://pdf.dfcfw.com/pdf/qa.pdf"}}
    guide={"schema_version":1,"source":"report_page_index","id":IDENT,"indexed_pages":6,"total_pages":8,
           "topics":[{"key":"overview","page":1},{"key":"accounts","page":2},{"key":"valuation","page":4},
                     {"key":"risks","page":7},{"key":"untrusted","page":3},{"key":"industry","page":17}]}
    if variant=="foreign":
        guide["id"]="b"*24
    if variant=="related":
        guide["related"]={"rnd":[3,3,5],"forged":[2],"industry":[42,False],"__proto__":[6],"rules":[1,2,3,4]}
    if variant=="ready":
        details["summary"]={"text":"样本企业披露了季度数据，报告对比了过去三个季度。","basis":"pdf_excerpt"}

    boot_variants={"inline":[], "no-guide":["guides"], "wrong-id":["guides","items"],"empty-item":["items"]}
    meta_requests=[]
    if variant in boot_variants:
        details["report"]["title"]+=" · A&B </template><sample> &amp;"
        details["summary"]={"text":"内嵌季度数据 <sample> & 2026","basis":"pdf_excerpt"}
        async def render(route):
            response=await route.fetch()
            content=await response.text()
            item=details
            topics=guide
            if variant=="wrong-id":
                item={**details,"report":{**details["report"],"id":"b"*24,"title":"他篇研报"}}
                topics={**guide,"id":"b"*24}
            for key,data in [("item",item), ("guide-data",topics)]:
                payload=html.escape(json.dumps(data,ensure_ascii=False))
                if variant=="no-guide" and key=="guide-data":
                    payload=""
                elif variant=="empty-item" and key=="item":
                    payload='{"schema_version"'
                content,n=re.subn(r'<template id="reader-'+key+'">.*?</template>',
                    lambda _:f'<template id="reader-{key}">{payload}</template>',content,flags=re.S)
                assert n==1
            await route.fulfill(response=response,body=content)
        await page.route(re.compile(r"/reports/\?id="),render)
        def remember(req):
            if "/data/reports/" in req.url:
                meta_requests.append(req.url.split("/")[-2])
        page.on("request",remember)

    async def pdf(route):
        downloads.append(route.request.url)
        await release.wait()
        if variant=="failed":
            return await route.abort()
        await route.fulfill(body=document,content_type="application/pdf",
                            headers={"Access-Control-Allow-Origin":"*","Cache-Control":"max-age=120"})
    async def assistant(route):
        if route.request.method=="POST":
            posts.append(route.request.post_data_json)
            answer={"type":"answer","answer":"可看原文第 4 页，另有第 999 页。 [1]","sources":[
                    {"ref":1,"label":"当前研报","href":"/reports/?id="+IDENT}],"items":[]}
            return await route.fulfill(body=json.dumps(answer,ensure_ascii=False)+"\n",content_type="application/x-ndjson")
        await route.fulfill(json={"mode":"guest","items":[]})
    await page.route("**/api/research-assistant/**",assistant)
    await page.route("**/data/reports/items/*.json",lambda route:route.fulfill(json=details))
    await page.route("**/data/reports/guides/*.json",lambda route:route.fulfill(json=guide))
    await page.route("https://pdf.dfcfw.com/**",pdf)
    try:
        landing = {"linked":"&page=6", "range":"&page=998", "duplicate":"&page=5&page=1"}.get(variant)
        await page.goto(base.rstrip("/")+"/reports/?id="+IDENT+(landing or ""),wait_until="commit")
        await page.locator("#report-title").filter(has_text="年度展望").wait_for()
        if variant!="foreign":
            await page.locator("#report-guide button").first.wait_for()
            assert await page.locator("#report-guide button").count()==4
            assert "6 / 8" in await page.locator("#report-indexed").inner_text()
            if landing:
                if variant=="linked":
                    assert await page.locator("#report-pages").get_attribute("data-pending-page")=="6"
                    assert "第 6 页" in await page.locator("#pdf-status").inner_text()
                else:
                    assert await page.locator("#report-pages").get_attribute("data-pending-page") is None
            else:
                await page.locator("#report-guide [data-page='7']").click()
                assert "第 7 页" in await page.locator("#pdf-status").inner_text()
        if shots:
            shots.mkdir(exist_ok=True,parents=True)
            await page.screenshot(path=shots/f"report-{variant}-{width}-loading.png")
        release.set()
        if variant=="failed":
            await page.locator("#pdf-retry").wait_for()
            assert await page.locator("#report-original").get_attribute("href")==details["report"]["url"]
        else:
            expected="6" if variant=="linked" else "1" if landing or variant=="foreign" else "7"
            await page.locator("#report-pages[data-current-page='"+expected+"'] canvas").first.wait_for()
            if landing:
                assert ("超出范围" in await page.locator("#report-host").inner_text())==(variant=="range")
                assert await page.locator("#report-pages").get_attribute("data-pending-page") is None
                if variant=="linked":
                    # Width changes used to keep an obsolete pixel offset. Test
                    # the actual canvas in view, not just the page input value.
                    for size in (860,390,1440,width):
                        await page.set_viewport_size({"width":size,"height":850})
                        await page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
                        await page.wait_for_function("""() => {
                            const reader=document.getElementById('report-pages');
                            const c=reader.querySelector('[data-page="6"] canvas');
                            if(reader.dataset.currentPage!=='6'||!c?.width)return false;
                            const box=reader.getBoundingClientRect(),rect=c.getBoundingClientRect();
                            return rect.top<box.bottom&&rect.bottom>box.top;
                        }""")
                        assert await page.input_value("#pdf-page")=="6"
            elif variant=="foreign":
                assert await page.locator("#report-guide").is_hidden()
            else:
                if variant=="landscape":
                    # A tall phone can show several slides simultaneously.
                    for control,number in [("pdf-next",8),("pdf-previous",7),("pdf-previous",6),
                                           ("pdf-zoom-in",6),("pdf-zoom-reset",6)]:
                        await page.locator("#"+control).click()
                        await page.wait_for_timeout(100)
                        assert await page.input_value("#pdf-page")==str(number)
                        assert await page.locator("#report-pages").get_attribute("data-current-page")==str(number)
                    await page.set_viewport_size({"width":320,"height":920})
                    await page.wait_for_timeout(200)
                    assert await page.input_value("#pdf-page")=="6"
                if variant=="related":
                    await page.locator("#report-guide summary").click()
                    links=page.locator("#report-guide details button")
                    await links.first.wait_for()
                    assert await links.count()==2 and "研发" in await links.first.text_content()
                    await links.first.click()
                    await page.locator("#report-pages[data-current-page='3'] [data-page='3'] canvas").wait_for()
                    assert await links.first.get_attribute("aria-current")=="page"
                await page.locator("#report-guide [data-page='4']").click()
                await page.locator("#report-pages[data-current-page='4'] [data-page='4'] canvas").wait_for()
                assert await page.locator("#report-guide [aria-current]").count()==1
                await page.locator("#pdf-zoom-in").click()
                assert await page.locator("#pdf-zoom-reset").inner_text()=="125%"
                await page.locator("#pdf-next").click()
                await page.locator("#report-pages[data-current-page='5']").wait_for()
                await page.locator("#pdf-zoom-reset").click()
                await page.locator("#report-guide [data-page='2']").click()
                await page.locator("#report-pages[data-current-page='2'] [data-page='2'] canvas").wait_for()
            if variant=="ready" or variant in boot_variants:
                assert "季度数据" in await page.locator("#report-summary").inner_text()
            else:
                assert "待更新" in await page.locator("#report-summary").inner_text()
            if shots:
                await page.screenshot(path=shots/f"report-{variant}-{width}.png")
            if variant=="ready":
                await page.locator("#assistant-toggle").click()
                await page.fill("#assistant-input","这页讲了什么？")
                await page.locator("#assistant-send").click()
                await page.locator(".assistant-response").filter(has_text="可看原文").wait_for()
                context=posts[0]["page_context"]
                assert context["report_id"]==IDENT and context["report_page"]==2
                assert await page.locator(".assistant-report-page").count()==1
                await page.locator(".assistant-report-page").click()
                await page.locator("#report-pages[data-current-page='4']").wait_for()
                await page.evaluate("window.dispatchEvent(new CustomEvent('guanlan:report-page',{detail:{id:'wrong',page:2}}))")
                assert await page.locator("#report-pages").get_attribute("data-current-page")=="4"
        if variant in boot_variants:
            assert sorted(meta_requests)==boot_variants[variant],meta_requests
            assert await page.locator("#report-title").text_content()==details["report"]["title"]
            assert await page.locator("#report-summary").text_content()==details["summary"]["text"]
            assert not await page.locator("sample, template[id^=reader-]").count()
        assert len(downloads)==1,downloads
        assert not errors,errors
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print(variant,width,"PDF requests",len(downloads),"ok",flush=True)
    finally:
        release.set()
        await page.close()


async def interrupted(browser,base,document,issue):
    """Fail one dependency or advance a stalled request beyond the user/timeout thresholds."""
    page=await browser.new_page(viewport={"width":1080,"height":850},timezone_id="Asia/Shanghai",locale="zh-CN")
    page.set_default_timeout(9500)
    await page.clock.install()
    failed,release=asyncio.Event(),asyncio.Event()
    hits,errors=[],[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    source="https://pdf.dfcfw.com/pdf/test.pdf"
    details={"schema_version":1,"source":"primary_research_reports",
             "report":{"id":IDENT,"title":"故障恢复样本","sectors":[],"url":source},"summary":{"text":"标题与摘要可独立查看。"}}
    async def intercept(route):
        url=route.request.url
        if "/data/reports/items/" in url:
            return await route.fulfill(json=details)
        if "/data/reports/guides/" in url:
            return await route.fulfill(json={})
        if "/api/research-assistant/" in url:
            return await route.fulfill(json={"mode":"guest","items":[]})
        target="pdf.worker.min.js" if issue=="worker" else "pdf-reader.js"
        if target in url:
            hits.append(url)
            if len(hits)==1:
                failed.set()
                if issue in {"stall","timeout"}:
                    await release.wait()
                else:
                    return await route.abort()
        if url==source:
            return await route.fulfill(body=document,content_type="application/pdf",
                                       headers={"Access-Control-Allow-Origin":"*","Cache-Control":"max-age=60"})
        return await route.continue_()
    await page.context.route("**/*",intercept)
    try:
        await page.goto(base.rstrip("/")+"/reports/?id="+IDENT+"&page=6",wait_until="commit")
        await asyncio.wait_for(failed.wait(),7)
        await page.locator("#report-title").filter(has_text="故障恢复样本").wait_for()
        if issue in {"timeout","stall"}:
            await page.clock.fast_forward(16000)
            await page.locator("#pdf-retry").wait_for()
            assert "连接较慢" in await page.locator("#pdf-status").inner_text()
            if issue=="timeout":
                await page.clock.fast_forward(80000)
                await page.locator("#pdf-status").filter(has_text="加载失败").wait_for()
            await page.locator("#pdf-retry").click()
        await page.locator('#report-pages[data-current-page="6"] [data-page="6"] canvas').wait_for()
        release.set()
        assert "标题与摘要" in await page.locator("#report-summary").inner_text()
        assert await page.locator("#pdf-retry").is_hidden()
        assert len(hits)==2 and "retry=1" in hits[1],hits
        assert await page.locator("#report-pages [data-page='6']").count()==1
        assert not errors,errors
        print(issue,"recovery to page 6 passed",flush=True)
    finally:
        release.set()
        await page.context.unroute_all(behavior="wait")
        await page.close()


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--screens",type=Path)
    args=parser.parse_args()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            pdf=await fixture(browser)
            for width,variant in [(1440,"pending"),(390,"ready"),(390,"related"),(320,"pending"),(900,"foreign"),(414,"failed"),
                                  (1366,"linked"),(390,"linked"),(390,"range"),(390,"duplicate"),
                                  (1366,"inline"),(390,"no-guide"),(414,"empty-item"),(390,"wrong-id")]:
                await check(browser,args.url,pdf,width,variant,args.screens)
            await check(browser,args.url,await fixture(browser,landscape=True),390,"landscape",args.screens)
            for issue in ("module","worker","stall","timeout"):
                await interrupted(browser,args.url,pdf,issue)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
