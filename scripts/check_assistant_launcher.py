"""Verify that moving the right-side research launcher never submits a query."""
import argparse
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


def check(browser,url,width,shots=None):
    mobile=width<640
    page=browser.new_page(viewport={"width":width,"height":900},is_mobile=mobile,
                          has_touch=mobile,reduced_motion="reduce" if width==320 else "no-preference",
                          locale="zh-CN", timezone_id="Asia/Shanghai")
    errors=[]
    page.set_default_timeout(14000)
    page.on("pageerror",lambda e:errors.append(str(e)))
    def route(r):
        if r.request.method=="GET":
            r.continue_()
            return
        if "research-assistant" in r.request.url:
            errors.append("unexpected assistant request")
        r.abort()
    page.route("**/*",route)
    page.goto(url,wait_until="domcontentloaded",timeout=35000)
    toggle=page.locator("#assistant-toggle")
    dock=page.locator("#assistant-dock")
    close=page.locator("#assistant-close")
    toggle.wait_for()
    page.wait_for_timeout(420)
    y0=page.evaluate("scrollY")
    start=toggle.bounding_box()
    # The narrow workbench now reserves a place in its top navigation.
    # Drag away from the nearest screen edge, then check the exact displacement.
    direction=1 if start["y"]>450 else -1
    x,y=start["x"]+18,start["y"]+17
    if mobile:
        session=page.context.new_cdp_session(page)
        for offset in [0,12,40,89,148,199,257]:
            session.send("Input.dispatchTouchEvent",{"type":"touchMove" if offset else "touchStart",
                "touchPoints":[{"x":x,"y":y-direction*offset,"radiusX":2,"radiusY":2}]})
        session.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
        session.detach()
    else:
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x-15,y-direction*257,steps=10)
        page.mouse.up()
    page.wait_for_timeout(250)
    assert toggle.is_visible() and dock.is_hidden()
    now=toggle.bounding_box()
    assert abs(start["y"]-now["y"]-direction*257)<2 and abs(start["x"]-now["x"])<1,(start,now)
    assert abs(page.evaluate("scrollY")-y0)<1
    if shots:
        shots.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=shots/f"moved-{width}.png")
    (toggle.tap if mobile else toggle.click)()
    dock.wait_for()
    toggle.wait_for(state="hidden")
    assert close.is_visible()
    page.mouse.move(**{k:v+25 for k,v in dock.bounding_box().items() if k in ("x","y")})
    page.mouse.wheel(0,700)
    page.wait_for_timeout(160)
    assert abs(page.evaluate("scrollY")-y0)<1
    close.click()
    dock.wait_for(state="hidden")
    assert abs(toggle.bounding_box()["y"]-now["y"])<1
    toggle.press("ArrowUp")
    assert abs(now["y"]-toggle.bounding_box()["y"]-60)<2
    toggle.press("Home")
    page.set_viewport_size({"width":max(480,width),"height":325})
    page.wait_for_timeout(200)
    compact=toggle.bounding_box()
    if mobile and page.locator("#app .sidebar").count():
        assert 0<=compact["y"]<=20
    else:
        assert compact["y"]>=100
    assert compact["y"]+compact["height"]<325
    toggle.press("End")
    assert toggle.bounding_box()["y"]>compact["y"]
    toggle.press("Enter")
    toggle.wait_for(state="hidden")
    page.keyboard.press("Escape")
    dock.wait_for(state="hidden")
    assert not errors,errors
    print(width,"touch" if mobile else "mouse","drag, keyboard, panel, wheel isolation and resize passed",flush=True)
    page.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--width",nargs="+",type=int,default=[1440,390,320])
    parser.add_argument("--screens",type=Path)
    args=parser.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get("CHROME_BIN"))
        for width in args.width:
            check(browser,args.url,width,args.screens)
        browser.close()
