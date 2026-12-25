"""Read-only phone and tablet navigation checks with the genuine public quotes."""
import argparse
from datetime import datetime
import os
from pathlib import Path
from playwright.sync_api import sync_playwright


def verify(browser, url, widths, path, night=False):
    p=browser.new_page(viewport={"width":widths[0],"height":907}, locale="zh-CN",
                       timezone_id="Asia/Shanghai", reduced_motion="reduce", has_touch=True)
    errors=[]
    p.set_default_timeout(10000)
    p.on("pageerror",lambda e:errors.append(str(e)))
    p.route("**/*",lambda r:r.continue_() if r.request.method=="GET" else r.abort())
    if night:
        local=datetime.now().astimezone()
        p.clock.set_fixed_time(local.replace(hour=22,minute=0))
    p.goto(url,wait_until="domcontentloaded",timeout=40000)
    p.locator("#index-rail .index-select").nth(2).wait_for()
    if night:
        assert p.locator("html").get_attribute("data-market-theme")=="night"
    p.wait_for_timeout(520)
    def capture(prefix):
        if path:
            path.mkdir(parents=True,exist_ok=True)
            p.screenshot(path=path/f"{prefix}-{w}.png")

    def draft():
        button=p.locator("#overview-trend .index-ask")
        button.wait_for()
        assert button.evaluate("""b=>{
          const a=b.getBoundingClientRect(),c=b.nextElementSibling.getBoundingClientRect();
          return a.right<=innerWidth&&a.left>=0&&(a.top>=c.bottom||a.bottom<=c.top||a.right<=c.left||a.left>=c.right);
        }""")
        meta=p.locator("#overview-trend .chart-meta")
        assert meta.evaluate("m=>m.scrollWidth<=m.clientWidth+1")
        heading=p.locator("#overview-trend").inner_text()
        button.tap()
        inp=p.locator("#assistant-input")
        inp.wait_for()
        p.wait_for_timeout(130)
        value=inp.input_value().strip()
        name,day,action=value.rsplit(" ",2)
        assert action=="分时概况" and name in heading and day in heading,(value,heading[:160])
        ctx=p.evaluate("window.GuanlanAssistantPage()")
        assert ctx["chart"]=="指数分时" and ctx["subjects"][0]["type"]=="index"
        inp.fill("")
        p.locator("#assistant-close").tap()
        p.wait_for_timeout(170)
        p.evaluate("window.scrollTo(0,0)")

    def visible(selector):
        return p.locator(selector).evaluate("""rail=>{
          const r=rail.getBoundingClientRect(), shown=[];
          for(const x of rail.children){
            if(!x.matches('button,.nav-external'))continue;
            const b=x.getBoundingClientRect(),inView=Math.min(r.right,b.right)-Math.max(r.left,b.left);
            if(inView<1)continue;
            if(inView+1<b.width)throw Error('Cut off '+x.innerText+' '+JSON.stringify([inView,b.width]));
            if(x.scrollWidth>x.clientWidth+1)throw Error('Overflow '+x.innerText+' '+JSON.stringify([x.scrollWidth,x.clientWidth]));
            shown.push(x.id||x.getAttribute('aria-label'));
          }
          return shown;
        }""")

    forward=p.get_by_role("button",name="下一组指数")
    back=p.get_by_role("button",name="上一组指数")
    foreign=p.locator('#overview-indices').get_by_role("button",name="国外",exact=True)
    china=p.locator('#overview-indices').get_by_role("button",name="中国",exact=True)
    for w in widths:
        p.set_viewport_size({"width":w,"height":907})
        p.wait_for_timeout(210)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if w<=760:
            assert len(visible(".sidebar .nav"))>=4
        shown=visible("#index-rail")
        assert len(shown)>=2,(w,shown)
        capture("cn")
        if w in (widths[0],widths[-1]):
            draft()
        if w<=900:
            assert forward.is_enabled() and not back.is_enabled(),w
            seen=set(shown)
            for i in range(9):
                if not forward.is_enabled():
                    break
                forward.tap()
                p.wait_for_timeout(115)
                seen.update(visible("#index-rail"))
            assert len(seen)==p.locator("#index-rail .index-select").count(),(w,seen)
            capture("hk")
            p.locator("#index-rail .index-select").last.tap()
            p.wait_for_timeout(180)
            assert p.locator("#index-rail .selected-index").get_attribute("id") in visible("#index-rail")
            for i in range(9):
                if not back.is_enabled():
                    break
                back.tap()
                p.wait_for_timeout(115)
            assert visible("#index-rail")==shown
            p.locator("#index-rail .index-select").first.tap()
            assert abs(p.evaluate("scrollY"))<2
        else:
            assert not forward.is_visible()
        foreign.tap()
        p.wait_for_timeout(210)
        assert p.locator("#index-rail .index-select").count()==3
        visible("#index-rail")
        assert p.locator(".region-hours").is_visible()
        assert "分时高点" in p.locator("#overview-trend").inner_text()
        assert "沪深两市成交量" not in p.locator("#overview-indices").inner_text()
        capture("us")
        if w in (widths[0],widths[-1]):
            draft()
        china.tap()
        p.wait_for_timeout(155)
        assert not errors,errors
        print(w, "passed", len(shown), "unclipped tiles, regional tabs and swipe controls",flush=True)
    for code,expected in [("sh000300","000300.SH"),("HSI","HSI"),("IXIC","IXIC"),("invalid","000001.SH")]:
        p.goto(url.rstrip("/")+"/?index="+code+"#overview",wait_until="domcontentloaded",timeout=30000)
        p.wait_for_function("""wanted=>window.GuanlanAssistantPage?.().subjects?.[0]?.code===wanted""",arg=expected,timeout=12000)
        p.locator("#overview-trend .index-ask").wait_for()
        assert not errors,errors
    print("Mainland, HK, US and invalid links verified",flush=True)
    p.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--width",nargs="+",type=int,default=[320,390,526,768,901,1440])
    parser.add_argument("--screens",type=Path)
    parser.add_argument("--night",action="store_true")
    args=parser.parse_args()
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.environ.get("CHROME_BIN"))
        verify(b,args.url,args.width,args.screens,args.night)
        b.close()
