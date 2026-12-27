"""Offline interaction checks. Run python3 -B tests/browser_glass_controls.py chromium (or webkit)."""
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / "web"
HTML = """<!doctype html><html lang="zh-CN" data-market-theme="night">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/market-theme.css"><script defer src="/liquid-glass.js"></script>
<body style="margin:0;min-height:2000px"><main id="app" style="padding:760px 0 680px">
<div class="market-overview"><div id="late-feed"></div>
<div class="segmented" id="period">
<button aria-pressed="true">1个月</button><button aria-pressed="false">2015 至今</button></div>
<input id="pin" aria-label="定位交易日" type="date" value="2024-03-04" min="2024-02-28" max="2024-03-04">
<select id="announcement-date"><option value="week">本周全部</option><option value="2024-03-04">2024-03-04 · 12 条</option></select>
<select id="economic-pick" data-this-month="2024-03"><option value="2024-02">2024 年 2 月</option>
<option selected value="2024-03">2024 年 3 月</option><option value="2025-01">2025 年 1 月</option></select>
<dialog class="cycle-dialog"><div class="cy-dates">
<input aria-label="起始日期" type="date" min="2015-01-01" max="2026-12-25" value="2024-01-01">
<input aria-label="结束日期" type="date" min="2015-01-01" max="2026-12-25" value="2026-12-25">
</div></dialog></div></main></body></html>"""


def respond(route):
    name = urlsplit(route.request.url).path[1:]
    if not name:
        route.fulfill(body=HTML, content_type="text/html; charset=utf-8")
    elif name in ("market-theme.css", "liquid-glass.js", "glass-controls.js", "glass-controls.css"):
        route.fulfill(path=WEB / name)
    else:
        route.abort()


def check(browser, width, height, quiet):
    touch = width < 600
    page = browser.new_page(viewport={"width": width, "height": height}, is_mobile=touch, has_touch=touch,
                            reduced_motion="reduce" if quiet else "no-preference", offline=True)
    page.set_default_timeout(3500)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.route("**/*", respond)
    page.goto("https://glass.invalid/")
    page.wait_for_selector("html[data-glass-controls]")
    page.evaluate("""() => {
      const pin=document.querySelector('#pin');
      pin.glassDates=['2024-02-28','2024-02-29','2024-03-01','2024-03-04'];
      pin.scrollIntoView({block:'center'});
      window.events=[];window.redraws=0;
      for(const t of ['input','change'])pin.addEventListener(t,()=>events.push(t));
      document.getElementById('period').onclick=e=>{
        for(const b of e.currentTarget.children)b.setAttribute('aria-pressed',String(b===e.target));
      };
      window.moves=0;
      document.addEventListener('animationstart',e=>{if(e.animationName==='gl-travel')window.moves++});
    }""")
    page.wait_for_timeout(75)
    y = page.evaluate("scrollY")
    panel = page.locator("#gl-date-panel")

    def click(css):
        node = page.locator(css)
        node.tap() if touch else node.click()

    def open_picker(css):
        click(css)
        panel.wait_for()
        page.wait_for_timeout(245)
        box = panel.bounding_box()
        for key, size, limit in (("x", "width", width), ("y", "height", height)):
            assert box[key] >= 0 and box[key] + box[size] <= limit, box
        if quiet:
            assert panel.evaluate("e=>e.getAnimations().length") == 0

    open_picker("#pin")
    assert page.evaluate("scrollY") == y
    # A slow card can finish loading after the picker has opened. The field
    # and its calendar should stay together, even when the card shrinks again.
    def positions():
        return page.evaluate("""() => ['#pin','#gl-date-panel'].map(q=>
          document.querySelector(q).getBoundingClientRect().top)""")
    fixed = positions()
    for delta in (439, 2400, 0):
        page.evaluate("h=>document.querySelector('#late-feed').style.height=h+'px'", delta)
        page.wait_for_timeout(95)
        now = positions()
        assert all(abs(x-z) < 1.1 for x, z in zip(fixed, now)), (fixed, now)
    assert panel.locator('[data-date="2024-03-02"]').is_disabled()
    assert page.evaluate("""() => [0,1,2].every(()=>GuanlanGlass.hold(
      document.querySelector('#app'),()=>window.redraws++)) && !redraws""")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Enter")
    page.wait_for_function("redraws===1")
    assert page.input_value("#pin") == "2024-03-01"
    assert page.evaluate("events") == ["input", "change"]
    page.focus("#pin")
    page.keyboard.press("Alt+ArrowDown")
    panel.wait_for()
    page.keyboard.press("Escape")
    assert not panel.count() and page.evaluate("scrollY") == y
    assert page.evaluate("events") == ["input", "change"]
    assert not page.locator("[data-gl-open]").count()
    open_picker("#pin")
    page.evaluate("window.scrollBy({top:75,behavior:'instant'})")
    panel.wait_for(state="detached")
    assert abs(page.evaluate("scrollY") - y - 75) < 2
    page.evaluate("y=>window.scrollTo({top:y,behavior:'instant'})", y)
    page.wait_for_timeout(80)
    open_picker("#announcement-date")
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    assert page.input_value("#announcement-date") == "2024-03-04"
    open_picker("#economic-pick")
    assert panel.locator('.gl-months button:enabled').count() == 2
    click("#gl-date-panel .gl-next")
    click('#gl-date-panel [aria-label="2025 年 1 月"]')
    assert page.input_value("#economic-pick") == "2025-01"
    open_picker("#economic-pick")
    click("#gl-date-panel .gl-jump")
    assert page.input_value("#economic-pick") == "2024-03"
    click("#period button:last-child")
    page.wait_for_timeout(520)
    assert page.evaluate("moves") == (0 if quiet else 1)
    assert not page.locator("[data-gl-moving]").count()
    if not quiet:
        # A feed can rebuild a toolbar before its first transition finishes.
        click("#period button:first-child")
        page.wait_for_selector("#period[data-gl-moving]")
        page.wait_for_timeout(55)
        page.evaluate("""() => {
          const old=document.querySelector('#period'),fresh=old.cloneNode(true);
          fresh.removeAttribute('data-gl-moving'); fresh.removeAttribute('style');
          old.replaceWith(fresh);
        }""")
        page.wait_for_function("""() => parseFloat(
          document.getElementById('period').style.getPropertyValue('--gl-delay'))<0""")
        page.wait_for_selector("#period[data-gl-moving]", state="detached")
    page.evaluate("document.querySelector('dialog').showModal()")
    open_picker(".cy-dates input:last-child")
    page.keyboard.press("Escape")
    assert page.locator("dialog[open]").count() == 1 and not panel.count()
    open_picker(".cy-dates input:last-child")
    click("#gl-date-panel .gl-year")
    click('#gl-date-panel [aria-label="2024 年"]')
    click('#gl-date-panel [aria-label="2024 年 2 月"]')
    click('#gl-date-panel [data-date="2024-02-29"]')
    assert page.input_value(".cy-dates input:last-child") == "2024-02-29"
    assert page.input_value(".cy-dates input:first-child") == "2024-01-01"
    open_picker(".cy-dates input:last-child")
    page.evaluate("document.querySelector('dialog').close()")
    panel.wait_for(state="detached")
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for engine in sys.argv[1:] or ["chromium"]:
            browser = getattr(pw, engine).launch()
            for dims in [(1440, 900, False), (320, 568, True), (844, 390, False)]:
                check(browser, *dims)
                print("PASS", engine, *dims, flush=True)
            browser.close()
