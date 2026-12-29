"""Offline regression checks. Run python3 -B tests/browser_festival_theme.py chromium or webkit."""
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parents[1] / "web"
FILES = {"styles.css", "market-theme.css", "workbench.css", "glass-controls.css", "festivals.css",
         "market-theme.js", "festivals.js", "festival-scenes.js", "festival-days.js", "festival-calendar.js"}
CHART = """<section class="panel current-trend"><svg class="chart session-chart">
<line stroke-dasharray="3 5"/><path class="session-line"/></svg>
<div class="segmented"><button class="active">今日走势</button></div></section>"""
PAGE = """<!doctype html><html lang="zh-CN">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/market-theme.css">
<link rel="stylesheet" href="/workbench.css"><link rel="stylesheet" href="/glass-controls.css">
<script defer src="/market-theme.js"></script><script type="module" src="/festivals.js"></script>
<body><div id="app"><div class="shell"><div class="sidebar"><div class="brand"></div></div>
<main class="main"><header class="topbar"><div class="market-search">
<input id="market-search" type="search" placeholder="搜索"></div></header>
<section class="panel" id="sample-card">板块行情</section><div id="overview-trend">{chart}</div><div id="overview-sector-trend">{chart}</div>
<section id="quote-samples">
<div id="index-rail"><span class="stat-quote"><span class="change up">+0.15%</span></span></div>
<button class="sw-tile down"><span>银行</span><b><span class="quote-number">-1.32%</span></b></button>
<table><tr><td class="field-price up"><span class="quote-number">38.10</span></td>
<td class="neutral"><span class="quote-number">0.00%</span></td></tr></table>
<div class="fund-down">-0.001234%</div><span class="chart-change"></span>
</section></main></div></div></body></html>""".format(chart=CHART)


def serve(route):
    key = urlsplit(route.request.url).path.lstrip("/")
    if not key:
        route.fulfill(body=PAGE, content_type="text/html; charset=utf-8")
    elif key in FILES:
        route.fulfill(path=WEB / key)
    else:
        route.abort()


def check_quotes(page):
    # Direction can flip in place as the chart cursor moves. Missing and flat values
    # must clear the chip, while the sector label and table cells keep their own paint.
    result = page.locator("#quote-samples").evaluate("""root => {
      const paint = node => {
        const style = getComputedStyle(node);
        if (!style.getPropertyValue('--quote-tint')) return null;
        if (!style.backgroundImage.includes('gradient') ||
            (style.backdropFilter && style.backdropFilter !== 'none')) return 'invalid';
        return [style.color, style.backgroundColor];
      };
      const read = sel => paint(root.querySelector(sel));
      const cursor = root.querySelector('.chart-change');
      const steps = ['up','down','neutral','up'].map((direction,i) => {
        cursor.dataset.direction = direction;
        cursor.textContent = ['+1%', '-1%', '0%', ''][i];
        return paint(cursor);
      });
      return [read('.change'), read('.sw-tile .quote-number'), read('td.up span'),
              read('.fund-down'), read('.neutral span'), read('td.up'), read('.sw-tile>span'), steps];
    }""")
    up, down, price, fund, flat, cell, name, steps = result
    assert isinstance(up, list) and isinstance(down, list) and all(a != b for a, b in zip(up, down)), result
    assert price == up and fund == down and (flat, cell, name) == (None, None, None), result
    assert steps == [up, down, None, None], steps


def check(browser, width, hour, quiet):
    touch = width < 760
    context = browser.new_context(
        viewport={"width": width, "height": 860}, is_mobile=touch, has_touch=touch, timezone_id="Asia/Shanghai",
        offline=True, reduced_motion="reduce" if quiet else "no-preference")
    page = context.new_page()
    page.set_default_timeout(5000)
    page.route("**/*", serve)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    try:
        palette = {}
        for date, theme, snow in [("2026-12-28", "ruby", True), ("2026-06-19", "jade", False),
                                  ("2027-01-14", "winter", True)]:
            page.clock.set_fixed_time(f"{date}T{hour:02}:00:00+08:00")
            page.goto("https://theme.invalid/")
            page.wait_for_selector(f"html[data-almanac={theme}]")
            # Compare resolved paints at rest, after the palette transition.
            page.evaluate("""() => { for(const el of document.querySelectorAll('.current-trend button'))
                for (const t of el.getAnimations()) if (t instanceof CSSTransition) t.finish(); }""")
            plots = page.evaluate("""() => ['#overview-trend','#overview-sector-trend'].map(id => {
              const read = key => getComputedStyle(document.querySelector(id+' '+key));
              const panel = read('.panel');
              return [panel.backgroundColor, panel.backgroundImage, panel.borderColor, read('.session-line').stroke,
                      read('.chart line').stroke, read('button').backgroundColor];
            })""")
            assert plots[0] == plots[1] and plots[0][1] != "none", plots
            # Some engines reject a mixed-unit radial radius, dropping the whole background.
            panel = page.locator("#sample-card").evaluate("""el => {
                const style = getComputedStyle(el)
                return [style.backgroundColor, style.backgroundImage]
            }""")
            assert panel[0] == plots[0][0] and panel[1].startswith("radial-gradient("), panel
            check_quotes(page)
            palette[theme] = plots[0]
            decoration = page.locator(".market-search .search-snow")
            assert decoration.count() == int(snow)
            if not snow:
                continue
            assert decoration.get_attribute("aria-hidden") == "true"
            assert decoration.evaluate("el => getComputedStyle(el).pointerEvents") == "none"
            search = page.locator("#market-search")
            before = search.bounding_box()
            search.tap() if touch else search.focus()
            search.fill("中证A50")
            assert search.bounding_box() == before
            assert search.evaluate("e => document.activeElement === e")
            animations = decoration.locator("i").evaluate_all(
                "items => items.map(i=>getComputedStyle(i).animationName)")
            assert set(animations) == ({"none"} if quiet else {"snow-lift"}), animations
            # Use real cross-tab preferences, even on a non-holiday.
            other = page.context.new_page()
            other.route("**/*", lambda route: route.fulfill(body="<title>Settings</title>", content_type="text/html"))
            other.goto("https://theme.invalid/settings")
            for off in (True, False):
                other.evaluate("""off => {
                    const key='guanlan.seasons.off';
                    if (off) localStorage.setItem(key,'1'); else localStorage.removeItem(key);
                }""", off)
                decoration.wait_for(state="detached" if off else "attached")
                assert search.input_value() == "中证A50"
                assert decoration.count() == int(not off)
            other.close()
        for n in (0, 2, 3, 4, 5):
            assert len({style[n] for style in palette.values()}) == len(palette), palette
        assert not errors, errors
    finally:
        context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for name in sys.argv[1:] or ["chromium"]:
            engine = getattr(pw, name).launch()
            for case in [(1440, 19, False), (390, 12, False), (320, 18, True)]:
                check(engine, *case)
                print("PASS", name, *case, flush=True)
            engine.close()
