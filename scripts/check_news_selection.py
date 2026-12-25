"""Verify rendered-list order, source selection and private drafts, without sending a chat."""
import argparse
import os
from pathlib import Path
from playwright.sync_api import sync_playwright


def check(browser,url,width,path,*,delay_tools=False):
    page=browser.new_page(viewport={"width":width,"height":900},locale="zh-CN",
                          timezone_id="Asia/Shanghai",reduced_motion="reduce")
    page.set_default_timeout(15000)
    errors,posts,tools=[],[],[]
    page.on("pageerror",lambda error:errors.append(str(error)))
    def stop_posts(route):
        if route.request.method!="GET":
            posts.append(route.request.method)
            route.abort()
        else:
            route.continue_()
    page.route("**/api/research-assistant/**",stop_posts)
    if delay_tools:
        page.route("**/assets/workbench-tools.*.js*",lambda route:tools.append(route))
    page.goto(url.rstrip("/")+"/#news",wait_until="commit",timeout=45000)
    channel=page.locator("#news-source-filter")
    channel.wait_for()
    options=channel.locator("option").evaluate_all("o=>o.filter(i=>i.value).map(i=>i.value)")
    assert len(options)>1,options
    selected=next((x for x in options if "同花顺" in x),options[0])
    channel.select_option(value=selected)
    assert channel.input_value()==selected
    field=page.locator("#news-search")
    old=field.element_handle()
    field.fill(selected[:2])
    assert old.evaluate("e=>e.isConnected && e===document.activeElement && e.selectionStart===e.value.length")
    page.wait_for_timeout(360)
    assert channel.input_value()==selected
    refs=page.locator(".news-digest .digest-source .weekly-headline")
    if refs.count():
        keys=refs.evaluate_all("r=>r.map(v=>v.dataset.readerKey)")
        assert len(keys)==len(set(keys))
        if width in (1440,390):
            for i in range(refs.count()):
                entry=refs.nth(i)
                entry.evaluate("""el=>{for(let parent=el.parentElement;parent;parent=parent.parentElement)
                    if(parent.tagName==='DETAILS')parent.open=true}""")
                entry.locator("summary").click()
                detail=entry.locator(".news-article-body")
                page.wait_for_function("""k=>{let el=Array.from(document.querySelectorAll('.digest-source details'))
                    .find(e=>e.dataset.readerKey===k);let text=el?.querySelector('.news-article-body')?.textContent||'';
                    return text.length>5&&!/(展开后加载|正在加载)/.test(text)}""",arg=keys[i])
                assert "正文加载未完成" not in detail.inner_text()
                assert "来自本地阅读检查" not in detail.inner_text()
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
                if path and i==0:
                    path.mkdir(parents=True,exist_ok=True)
                    entry.scroll_into_view_if_needed()
                    page.screenshot(path=path/f"evidence-{width}.png",animations="disabled")
                entry.locator("summary").click()
            print(width,len(keys),"source texts loaded")
            page.locator(".news-digest details[open]").evaluate_all("d=>d.forEach(n=>n.open=false)")
    box=page.locator("#assistant-input")
    for kind,part,tag,section in (("快讯","news-","news","news"),("公告","announcement-","announcements","news-announcements")):
        if kind=="公告":
            page.goto(url.rstrip("/")+"/#news-announcements",wait_until="commit")
        rows=page.locator('.news-workspace article.news-item[id^="'+part+'"]')
        rows.first.locator(".news-read-with").wait_for(state="attached")
        rows.first.scroll_into_view_if_needed()
        ctx=page.evaluate("window.GuanlanAssistantPage()")
        visible=rows.evaluate_all("a=>a.map(v=>v.id)")
        assert ctx["section"]==section and len(visible)<=12 and visible
        assert [part+x for x in ctx["visible_stories"]]==visible,ctx
        if kind=="快讯":
            assert all(selected in t for t in rows.all_inner_texts())
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
        if path:
            path.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=path/f"{tag}-{width}.png",animations="disabled")
        first=rows.first.locator(".news-read-with")
        first.click()
        if delay_tools and kind=="快讯":
            assert tools
            for t in tools:
                t.continue_()
            page.unroute("**/assets/workbench-tools.*.js*")
        box.wait_for()
        prompt=box.input_value()
        assert prompt.startswith("请解读这条"+kind+"「"),(prompt,kind)
        ref=page.evaluate("window.GuanlanAssistantPage().selected_story")
        assert part+ref["id"]==visible[0],(ref,visible)
        if kind=="公告":
            assert ref["date"] and len(ref["date"])==10
        if path:
            page.screenshot(path=path/f"{tag}-ask-{width}.png",animations="disabled")
        if len(visible)>1:
            page.locator("#assistant-close").click()
            rows.nth(1).locator(".news-read-with").click()
            box.wait_for()
            assert page.evaluate("window.GuanlanAssistantPage().selected_story.id")==visible[1][len(part):]
            box.fill("我尚未发出的内容")
            page.locator("#assistant-close").click()
            first.click()
            box.wait_for()
            assert box.input_value()=="我尚未发出的内容"
            assert page.evaluate("window.GuanlanAssistantPage().selected_story.id")==visible[1][len(part):]
        box.fill("")
        page.locator("#assistant-close").click()
        print(width,tag,len(visible),"order, selection, draft ok",flush=True)
    dates=page.locator("#announcement-date")
    topic=page.locator("#announcement-topic")
    page.locator("#announcement-search").scroll_into_view_if_needed()
    original=dates.input_value()
    first_total=int(topic.locator("option").first.inner_text().split(" · ")[1])
    if first_total:
        assert page.evaluate("window.GuanlanAssistantPage().visible_day")==original
    options=dates.locator("option").evaluate_all("a=>a.map(x=>[x.value,x.innerText])")
    dates.select_option("week")
    page.wait_for_function("""()=>document.querySelector('#announcement-date')?.value==='week'&&
      document.querySelector('#announcement-results')?.innerText.includes('本周')&&
      document.querySelector('#announcement-topic')?.options.length>=2""")
    def counts():
        return topic.locator("option").evaluate_all("a=>a.map(x=>[x.value,Number(x.innerText.split(' · ')[1])])")
    totals=counts()
    assert totals[0][1]>=first_total and totals[0][1]==sum(n for _,n in totals[1:]),totals
    preferred=next((r for r in totals if r[0]=="股东与回购"),totals[1])
    topic.select_option(value=preferred[0])
    assert preferred[0] in rows.first.inner_text()
    assert preferred[1]>=rows.count()
    assert dates.input_value()=="week"
    if path:
        page.locator("#announcement-search").evaluate("el=>el.scrollIntoView({block:'center'})")
        page.screenshot(path=path/f"topics-{width}.png",animations="disabled")
    topic.select_option(value="")
    search=page.locator("#announcement-search")
    old=search.element_handle()
    search.focus()
    # A viewport change caused by the assistant panel used to recreate
    # the field during scroll. Also exercise an in-progress IME composition.
    search.evaluate("""el=>{
      el.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));
      el.value='回';el.dispatchEvent(new InputEvent('input',{isComposing:true,bubbles:true}));
    }""")
    page.set_viewport_size(dict(width=820 if width>820 else 900,height=900))
    page.wait_for_timeout(130)
    assert old.evaluate("el=>el.isConnected && el.value==='回' && el===document.activeElement")
    assert dates.count()==1
    search.evaluate("""el=>{
      el.value='回购';el.setSelectionRange(1,1);
      el.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true,data:'回购'}));
    }""")
    page.set_viewport_size(dict(width=width,height=900))
    page.wait_for_timeout(130)
    assert old.evaluate("e=>e.isConnected && e.value==='回购' && e===document.activeElement && e.selectionStart===1"),"search focus changed"
    page.wait_for_function("""()=>!document.querySelector('#announcement-date')&&
        document.querySelector('#announcement-results .news-item .news-title')?.innerText.includes("回购")""")
    assert all("回购" in t for t in page.locator("#announcement-results .news-title").all_inner_texts())
    search.fill("")
    dates.wait_for()
    assert dates.input_value()=="week"
    dates.select_option(value=original)
    page.wait_for_function("d=>window.GuanlanAssistantPage().visible_day===d",arg=original)
    assert counts()[0][1]==first_total
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),width
    print(width,"calendar",original,first_total,"weekly",totals[0][1],"topic",*preferred)
    assert not posts,posts
    assert not errors,errors
    page.close()


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--width",type=int,nargs="+",default=[1440,390,320,768])
    ap.add_argument("--screens",type=Path)
    ap.add_argument("--delay-tools",action="store_true")
    args=ap.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get("CHROME_BIN"))
        for width in args.width:
            check(browser,args.url,width,args.screens,delay_tools=args.delay_tools)
        browser.close()
