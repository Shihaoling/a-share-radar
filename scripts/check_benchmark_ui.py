"""Exercise the published index comparison. Only the local fault test changes a response."""
from pathlib import Path
import argparse
import os

from playwright.sync_api import sync_playwright


def check(browser,url,width,path,*,faults=False):
    p=browser.new_page(viewport={"width":width,"height":930},locale='zh-CN',timezone_id='Asia/Shanghai',reduced_motion='reduce')
    p.set_default_timeout(10000)
    errors,loads=[],[]
    p.on("pageerror",lambda e:errors.append(str(e)))
    def route(r):
        loads.append(r.request.url)
        if faults and len(loads)==1:
            r.abort()
        elif faults:
            reply=r.fetch()
            data=reply.json()
            data["series"]["000300.SH"].pop(-2)
            r.fulfill(json=data)
        else:
            r.continue_()
    p.route("**/data/benchmark-history.json",route)
    p.goto(url,wait_until="commit",timeout=35000)
    p.locator("#benchmark-toggle").wait_for()
    p.wait_for_timeout(350)
    assert not loads
    def shot(prefix):
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth"),(prefix,width)
        if path:
            path.mkdir(parents=True,exist_ok=True)
            p.screenshot(path=path/f"{prefix}-{width}.png")
    shot("overview")
    p.locator("#benchmark-toggle").click()
    if faults:
        p.locator("#bench-card [role=alert] button").click()
    plot=p.locator("#bench-plot")
    plot.wait_for()
    plot.press("Home")
    assert '0.00%' in plot.get_attribute("aria-valuetext")
    plot.press("End")
    plot.press("ArrowLeft")
    if faults:
        assert "未采集到数据" in plot.get_attribute("aria-valuetext")
    plot.hover(position={"x":50,"y":70})
    assert 0<int(plot.get_attribute("aria-valuenow"))<int(plot.get_attribute("aria-valuemax"))
    shot("two")
    for period in [5,10,20]:
        p.locator("#bench-period-d"+str(period)).click()
        assert int(plot.get_attribute("aria-valuemax"))==period
        assert p.locator(".bench-results>div").count()==2
    if faults:
        assert "缺日线" in p.locator(".bench-results").inner_text()
    shot("short")
    p.locator(".bench-rank button").last.click()
    assert p.locator(".bench-rank button").last.get_attribute("aria-pressed")=="true"
    def ranks():
        return [r.inner_text() for r in p.locator(".bench-results>div>span:first-child").all()]
    p.locator(".bench-rank button").last.click()
    assert p.locator(".bench-rank.asc").count()
    if faults:
        assert ranks()[-1]=="沪深300"
    p.locator(".bench-rank button").last.click()
    p.locator("#bench-period-120").click()
    assert int(plot.get_attribute("aria-valuemax"))>2000
    for i in range(2,6):
        p.locator("#bench-pick-"+str(i)).click()
    assert p.locator("#bench-plot path").count()==6
    assert int(plot.get_attribute("aria-valuemax"))<2000
    assert "2019-12-31" in p.locator(".bench-note").inner_text()
    p.evaluate("document.documentElement.dataset.marketTheme='night'")
    p.wait_for_timeout(220)
    shot("six")
    rank=p.locator(".bench-rank")
    assert rank.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    assert rank.locator(".bench-results>div").count()==6
    if path:
        rank.screenshot(path=path/f"rank-{width}.png")
    p.locator("#bench-custom").click()
    p.locator("#bench-from").fill("2026-10-16")
    p.locator("#bench-to").fill("2026-10-12")
    p.locator(".bench-body [role=status]").wait_for()
    p.locator("#bench-to").fill("2026-11-02")
    plot.wait_for()
    print(width,p.locator(".bench-note").inner_text(),len(loads),"request(s)",flush=True)
    shot("custom")
    p.locator("#index-region-foreign").click()
    p.locator("#overview-trend").wait_for()
    assert not p.locator("#benchmark-toggle").count()
    p.locator("#index-region-china").click()
    p.locator("#benchmark-toggle").click()
    plot.wait_for()
    assert len(loads)==1+int(faults)
    p.locator("#benchmark-toggle").click()
    p.locator("#overview-trend").wait_for()
    assert not errors,errors
    p.close()


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--width",type=int,nargs='+',default=[1440,390,320,768])
    ap.add_argument("--screens",type=Path)
    ap.add_argument("--faults",action="store_true")
    args=ap.parse_args()
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROME_BIN'))
        for width in args.width:
            check(browser,args.url,width,args.screens,faults=args.faults)
        browser.close()
