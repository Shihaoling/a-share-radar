"""Check bounded policy search, IME composition and assistant source cards on a staged site."""
import argparse
import json
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

TITLE = "关于印发《样本管理办法》的通知"
PUBLISHER = "示例发布机关"
ORIGINAL = "https://www.gov.cn/zhengce/sample.html"


def test_policy(browser,base,width,directory):
    page=browser.new_page(viewport={"width":width,"height":870},locale="zh-CN",timezone_id="Asia/Shanghai")
    page.set_default_timeout(13000)
    errors,posts=[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    records=[]
    for i,(stage,title) in enumerate([("文件发布",TITLE), ("征求意见","关于样本管理办法征求意见"),
            ("政策解读","样本政策答记者问"), ("机构动态","行业例会")]):
        records.append({"title":title,"source":PUBLISHER,"date":"2026-12-11","topic":"货币与信贷",
            "stage":stage,"url":ORIGINAL if not i else ORIGINAL+"?id="+str(i),
            "excerpt":"样本发布内容与实施日期","regional":i==1})
    records[0].update(date="2026-11-06",milestones=[{"date":"2027-01-01","kind":"施行日期",
        "wording":"本办法自2027年1月1日起施行"}],same_title=[
            {"title":TITLE,"url":"https://www.gov.cn/other","date":"2026-11-01","source":"示例机关"},
            {"title":TITLE,"url":"https://www.gov.cn.example.org/invalid","date":"2026-11-01","source":"示例机关"}])
    markets={"2026-11-06":{"base":"2026-11-06","as_of":"2026-12-11","windows":{
        "1":{"through":"2026-11-09","changes":{"000001.SH":0,"000300.SH":-1.93,"000905.SH":3.11}},
        "5":{"through":"2026-11-13","changes":{"000001.SH":-2.2,"000300.SH":-4.1}},
        "20":{"through":"2026-12-04","changes":{"000001.SH":11.67,"000300.SH":-11.22,"000905.SH":-0.13}}}}}
    def route(r):
        req=r.request
        if "policy-watch.json" in req.url:
            return r.fulfill(json={"schema_version":1,"source":"policy_watch",
                "generated_at":"2026-12-11T11:00:00+08:00","items":records,"sources":{},"after_publication":markets})
        if "/api/research-assistant/" in req.url:
            if req.method!="POST":
                return r.fulfill(json={"mode":"guest","items":[]})
            posts.append(req.post_data_json)
            item={"kind":"政策","id":"policy-"+"a"*24,"title":TITLE,"meta":PUBLISHER,
                  "excerpt":"样本摘录","date":"2026-12-11","href":"/#news-policy","ref_href":ORIGINAL}
            answer={"type":"answer","answer":"已核对发布信息。 [1]","sources":[
                {"ref":1,"label":PUBLISHER,"href":"/#news-policy","count":1,"date":"2026-12-11"}],
                "items":[item,{**item,"ref_href":"https://www.gov.cn.example.org/invalid"}]}
            return r.fulfill(body=json.dumps(answer,ensure_ascii=False)+"\n",content_type="application/x-ndjson")
        return r.continue_()
    page.route("**/*",route)
    try:
        page.goto(base.rstrip("/")+"/#news-policy",wait_until="commit")
        rows=page.locator(".policy-row")
        search=page.locator("#policy-search")
        expect(rows).to_have_count(4)
        search.focus()
        search.dispatch_event("compositionstart")
        search.fill("fabu")
        expect(rows).to_have_count(4)
        search.fill("发布机关")
        search.dispatch_event("compositionend")
        expect(search).to_be_focused()
        expect(search).to_have_value("发布机关")
        expect(rows).to_have_count(4)
        search.fill("不存在的样例")
        expect(rows).to_have_count(0)
        page.get_by_role("button",name="清除筛选").click()
        expect(rows).to_have_count(4)
        page.locator("#policy-stage-2").click()
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text("区域事项")
        assert not page.locator(".policy-row[data-stage='文件发布']").count()
        page.locator("#policy-stage-1").click()
        page.locator("#policy-topic-2").click()
        search.fill("实施日期")
        expect(rows).to_have_count(1)
        expect(page.locator(".policy-title")).to_have_attribute("href",ORIGINAL)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        expect(page.locator(".policy-dates")).to_contain_text("施行日期 2027-01-01")
        expect(page.locator(".policy-dates a")).to_have_count(1)
        page.locator(".policy-markets summary").click()
        grid=page.locator(".policy-period table")
        expect(grid.locator("td")).to_have_count(9)
        expect(grid.locator("td.up").first).to_contain_text("+11.67%")
        expect(grid.locator("td.down").first).to_contain_text("-2.20%")
        expect(grid.locator("td.neutral").last).to_have_text("—")
        assert grid.evaluate("e=>[...e.querySelectorAll('th,td')].every(x=>x.scrollWidth<=x.clientWidth+1)")
        page.locator(".policy-period").scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if directory:
            directory.mkdir(exist_ok=True,parents=True)
            page.screenshot(path=directory/f"policy-filter-{width}.png")
        page.locator(".policy-ask").click()
        question="核对政策「"+TITLE+"」的出处、阶段与原文要点。"
        expect(page.locator("#assistant-input")).to_have_value(question)
        assert not posts
        page.locator("#assistant-send").click()
        page.locator(".assistant-sources summary").last.click()
        links=page.locator(".assistant-card-link")
        expect(links.first).to_have_attribute("href",ORIGINAL)
        expect(links.first).to_have_attribute("rel","noopener noreferrer")
        assert len(posts)==1 and posts[0]["question"]==question
        assert not page.locator('a[href*="example.org/invalid"]').count()
        page.locator(".assistant-source-card").first.click()
        expect(page.locator(".assistant-preview-link").first).to_have_attribute("href",ORIGINAL)
        assert not errors,errors
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print(width,"composition, filters, original, draft, official link ok",flush=True)
    finally:
        page.close()


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("url")
    cli.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    cli.add_argument("--screens",type=Path)
    args=cli.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for w in (1440,390,320,768):
                test_policy(browser,args.url,w,args.screens)
        finally:
            browser.close()


if __name__=="__main__":
    main()
