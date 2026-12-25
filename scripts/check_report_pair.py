"""Check selection across filters and two independent source links with no model call."""
from pathlib import Path
import os
import argparse
from playwright.sync_api import sync_playwright,expect


def check(browser,url,width,screens,simulate):
    p=browser.new_page(viewport={"width":width,"height":910},locale="zh-CN",timezone_id="Asia/Shanghai")
    p.set_default_timeout(12000)
    requests,errors,posts=[],[],[]
    p.on("pageerror",lambda e:errors.append(str(e)))
    def route(r):
        req=r.request
        if req.method!="GET":
            if "/api/research-assistant/" in req.url:
                posts.append(req.post_data_json)
            return r.abort()
        if "/data/reports/items/" in req.url:
            requests.append(req.url)
            if simulate and len(requests)==1:
                return r.fulfill(json={"source":"primary_research_reports","schema_version":1,
                    "report":{"id":"e"*24,"date":"2026-11-19"},"summary":{"text":"错误的材料"}})
        return r.continue_()
    p.route("**/*",route)
    try:
        p.goto(url.rstrip("/")+"/#reports",wait_until="commit")
        pick=p.locator("#report-results .pair-pick")
        pick.first.wait_for()
        assert not requests
        assert p.locator("#report-broker option").count()>1
        p.locator("#report-days-7").click()
        pick.first.wait_for()
        broker=p.locator("#report-broker option").nth(1).get_attribute("value")
        p.locator("#report-days-0").click()
        p.locator("#report-broker").select_option(value=broker)
        p.locator(".report-day .report-kicker").first.wait_for()
        assert all(broker in r for r in p.locator(".report-day .report-kicker").all_inner_texts())
        p.locator("#report-broker").select_option(value="")
        pick.first.wait_for()
        a=pick.first.get_attribute("id").removeprefix("pair-t-")
        pick.first.click()
        expect(p.locator(".pair-launch")).to_be_disabled()
        p.locator("#report-days-14").click()
        target=p.locator('#report-results .pair-pick[aria-pressed=false]').first
        target.wait_for()
        b=target.get_attribute("id").removeprefix("pair-t-")
        target.click()
        assert not requests
        assert p.evaluate("window.GuanlanAssistantPage().selected_reports")==[a,b]
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        bar=p.locator(".pair-selection")
        assert bar.evaluate("e=>e.getBoundingClientRect().right<innerWidth&&e.scrollWidth<=e.clientWidth+1")
        if screens:
            screens.mkdir(exist_ok=True,parents=True)
            p.screenshot(path=screens/f"pair-list-{width}.png")
        p.locator(".pair-launch").click()
        view=p.locator("#report-dialog")
        view.wait_for()
        if simulate:
            view.get_by_role("button",name="重试").click()
        expect(view.locator(".read-abstract")).to_have_count(2)
        expect(view).not_to_contain_text("读取摘要")
        expect(view).not_to_contain_text("错误的材料")
        links=view.locator("article>a")
        assert [links.nth(i).get_attribute("href") for i in (0,1)]==["./reports/?id="+ident for ident in (a,b)]
        assert view.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert len(requests)==(3 if simulate else 2)
        assert not posts
        if screens:
            p.screenshot(path=screens/f"pair-open-{width}.png")
        p.keyboard.press("Escape")
        expect(view).to_have_count(0)
        p.locator(".pair-launch").click()
        view.locator(".pair-ask").click()
        expect(p.locator("#assistant-input")).to_have_value("对比我选中的两篇研报，说明共识、分歧与各自依据，分清预测和已披露事实。")
        assert p.evaluate("window.GuanlanAssistantPage().selected_reports")==[a,b]
        assert not errors and not posts,(errors,posts)
        print(width,"two exact reports, filters, assistant draft, no POST",flush=True)
    finally:
        p.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--faults",action="store_true")
    parser.add_argument("--width",type=int,nargs="+",default=[1440,390,320,768])
    args=parser.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.getenv("CHROME_BIN"))
        for w in args.width:
            check(browser,args.url,w,args.screens,args.faults)
        browser.close()
