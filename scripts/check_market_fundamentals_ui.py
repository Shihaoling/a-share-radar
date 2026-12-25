"""Check the interactive A-share market card against its own dated public observations."""
import argparse
import os
from pathlib import Path
from playwright.sync_api import sync_playwright


def check(browser, root, width, folder):
    page=browser.new_page(viewport={"width":width,"height":950},locale="zh-CN",timezone_id="Asia/Shanghai",
                          reduced_motion="reduce",has_touch=width<480)
    page.set_default_timeout(16000)
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.route("**/api/**",lambda r:r.continue_() if r.request.method=="GET" else r.abort())
    page.goto(root,wait_until="domcontentloaded",timeout=38000)
    card=page.locator("#market-fundamentals")
    card.evaluate("node=>node.scrollIntoView({block:'center',behavior:'instant'})")
    page.locator("#fundamental-day").wait_for()
    data=page.request.get(root.rstrip("/")+"/data/market-fundamentals.json").json()["history"]
    assert len(data)>90
    def snapshot(name):
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"),(width,name)
        assert not errors,errors
        if folder:
            folder.mkdir(exist_ok=True,parents=True)
            card.screenshot(path=folder/f"{name}-{width}.png")
    def pick(key):
        button=page.locator("#fundamental-"+key)
        button.click()
        assert button.get_attribute("aria-pressed")=="true"
    def date(day,key="day"):
        target=page.locator("#fundamental-"+key)
        target.fill(day)
        target.dispatch_event('change')
        assert target.input_value()==day
    def status():
        return page.locator("#fundamental-cursor").get_attribute('aria-valuetext')
    page.locator('#fundamental-range-0').click()
    if data[-1].get("financing_balance") is None and data[-1].get("exchanges"):
        date(data[-1]["date"])
        assert "未采集到数据" in status() and "尚缺" in status(),status()
        snapshot("pending")
    page.get_by_role("button",name="成交与广度",exact=True).click()
    pick('trading_volume')
    partial=next((r for r in data if r.get("incomplete_volume")),None)
    if partial:
        assert partial.get('trading_volume') is None
        date(partial["date"])
        assert "缺盘后" in status() and "仅普通成交" in status(),status()
        if partial["incomplete_volume"].get("reported_after") is not None:
            assert "已披露盘后成交" in status(),status()
        assert "20日均 —" in status() and "区间分位 —" in status(),status()
        next_day=next((r for r in data if r["date"]>partial["date"] and r.get("trading_volume") is not None),None)
        if next_day:
            date(next_day["date"])
            assert "20日均 —" in status(),status()
            date(partial["date"])
        assert page.locator("#fundamental-gaps").is_visible()
        snapshot("volume")
        pick('trading_amount')
        assert partial["date"] in status()
        if partial.get('incomplete_amount'):
            assert "缺盘后" in status()
            if partial['incomplete_amount'].get('reported_after') is not None:
                assert "已披露盘后成交" in status(), status()
        pick('advancing_pct')
        if partial.get('advancing_pct') is not None:
            assert str(partial['up_count'])+' 涨' in status(),status()
    pick('advancing_pct')
    valid=[r for r in data if r.get('advancing_pct') is not None]
    newer,older=valid[-1],valid[-11]
    date(newer['date'])
    page.locator("#fundamental-compare").click()
    date(older['date'],'base')
    text=page.locator('.fundamental-delta').inner_text()
    diff=round(newer["advancing_pct"]-older["advancing_pct"],6)
    assert newer['date'] in text and older['date'] in text and ("持平" if diff==0 else "个百分点") in text,text
    if diff:
        value=float(text.split(' · ')[-1].split()[1])
        assert abs(value-abs(diff))<=.005001,text
        assert '增加' in text if diff>0 else '减少' in text
    ctx=page.evaluate("window.GuanlanAssistantPage()")
    assert ctx["market_from"]==data[0]["date"] and ctx["market_average"]==20,ctx
    qualifying=[r for r in valid if r["date"]<=newer["date"]]
    same_or_lower=sum(r["advancing_pct"]<=newer["advancing_pct"] for r in qualifying)
    rank=page.locator("#fundamental-graphic .fundamental-rank")
    assert f"{100*same_or_lower/len(qualifying):.1f}%" in rank.inner_text(),rank.inner_text()
    mean=page.locator("#fundamental-graphic .fundamental-reference-value")
    for size in (20,5,0,20):
        page.locator("#fundamental-mean-"+str(size)).click()
        if size:
            tail=[r.get("advancing_pct") for r in data if r["date"]<=newer["date"]][-size:]
            if not None in tail:
                value=float(mean.inner_text().split()[1])
                assert abs(value-sum(tail)/size)<.00501,mean.inner_text()
        else:
            assert not mean.inner_text()
        latest_ctx=page.evaluate("window.GuanlanAssistantPage()")
        assert latest_ctx["market_average"]==size and latest_ctx["market_day"]==newer["date"]
        assert latest_ctx["market_base_day"]==older["date"] and text==page.locator(".fundamental-delta").inner_text()
    assert ctx["market_metric"]=="advancing_pct" and ctx["market_day"]==newer["date"] and ctx["market_base_day"]==older["date"],ctx
    page.locator("#fundamental-ask").click()
    box=page.locator("#assistant-input")
    box.wait_for()
    prompt=box.input_value()
    assert prompt=="核对图中沪深上涨家数占比在"+newer["date"]+"较"+older["date"]+"的读数和差额，说明统计口径。",prompt
    page.locator("#assistant-close").click()
    plot=page.locator("#fundamental-cursor")
    plot.hover(position={"x":8,"y":30})
    page.mouse.move(0,0)
    assert newer['date'] in status(),status()
    plot.press("ArrowLeft")
    assert data[data.index(newer)-1]['date'] in status()
    plot.press('End')
    snapshot('comparison')
    page.locator('#fundamental-latest').click()
    assert not page.locator('#fundamental-base').is_visible()
    pick('trading_volume')
    missing=[r["date"] for r in data if r.get('trading_volume') is None]
    if missing and data[-1].get('trading_volume') is not None:
        page.locator('#fundamental-gaps').click()
        assert missing[-1] in status(),status()
    page.get_by_role("button",name="估值与分红",exact=True).click()
    pick("pe_ttm")
    page.locator('#fundamental-range-20').click()
    plot.press('Home')
    assert data[-20]["date"] in status()
    if width<480:
        plot.tap(position={"x":15,"y":38})
        assert page.locator('#fundamental-day').input_value() in status()
    snapshot('valuation')
    print(width,len(data),"observations",len(missing),"volume gaps",text,flush=True)
    page.close()


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root')
    cli.add_argument('--width',nargs='+',type=int,default=[1440,768,390,320])
    cli.add_argument('--screens',type=Path)
    args=cli.parse_args()
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN'),headless=True)
        for w in args.width:
            check(b,args.root,w,args.screens)
        b.close()
