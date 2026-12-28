"""Offline navigation, subset, and retry tests. Run with chromium or webkit."""
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / "web"
HOST = "https://fixture.invalid"


def check(browser, width):
    context = browser.new_context(offline=True, viewport={"width": width, "height": 860},
                                  has_touch=width < 800, is_mobile=width < 800)
    page = context.new_page()
    errors, reads, stocks = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    date = "2026-12-25"
    rows = [[f"{i:06}.SZ", "测试科技" + str(i), "A股", date,
             {"pb": [1.2 + i / 1000, i, "2026-12-24"], "pe_ttm": [0, 0]}] for i in range(1, 58)]
    rows.extend([["002000.SZ", "其他科技", "A股", date, {"pb": [1, 1, None, False]}],
                 ["002001.SZ", "缺项科技", "A股", date, {}]])

    def respond(route):
        u = urlsplit(route.request.url)
        path = u.path
        if u.netloc != "fixture.invalid":
            return route.abort()
        if path == "/valuations/":
            return route.fulfill(path=WEB / "valuations/index.html", content_type="text/html")
        if path == "/asset/":
            return route.fulfill(body="<title>详情</title>", content_type="text/html")
        if path in ("/valuations/details.js", "/industry.js", "/valuations/screen.js", "/navigation.js", "/favorites.js"):
            return route.fulfill(path=WEB / path[1:], content_type="application/javascript")
        if path.endswith((".css", ".js")):
            return route.fulfill(body="", content_type="text/css" if path.endswith("css") else "application/javascript")
        if path in ("/data/index-valuations.json", "/data/valuation-history/catalog.json"):
            reads.append(path)
            if len(reads) < 3:
                return route.fulfill(status=503)
            return route.fulfill(json={"schema_version": 1, "items": [
                {"kind": "index", "name": "示例", "code": "000300.SH", "as_of": date,
                 "metrics": {"pe": {"value": 20}, "pb": {"value": 1.7}}}]})
        if path == "/data/stock-primary.json":
            stocks.append("preview")
            return route.fulfill(json={"schema_version": 1, "kind": "stock", "primary": "pe_ttm",
                                       "groups": [["A股", 59, ["pe_ttm", "pb"]]],
                                       "rows": [[*r[:4], {"pe_ttm": r[4]["pe_ttm"]}] for r in rows[:57]]})
        if path == "/data/stock-valuations.json":
            stocks.append("all")
            return route.fulfill(json={"schema_version": 1, "kind": "stock", "rows": rows})
        return route.fulfill(json={"items": {}, "authenticated": False, "favorites": []})

    context.route("**/*", respond)
    page.goto(HOST + "/valuations/?kind=index&metric=pb")
    page.locator("#vd-count button").click()
    expect(page.locator("#vd-rows tr")).to_have_count(1, timeout=2500)
    assert len(reads) == 3 and reads[0] == reads[2] != reads[1]
    expect(page.locator("#vd-metric")).to_have_value("pb")
    page.locator("#vd-tabs [data-kind=stock]").click()
    expect(page.locator("#vd-rows tr")).to_have_count(25)
    expect(page.locator("#vd-count")).to_contain_text("57 个")
    expect(page.locator("#vd-chart-note")).to_contain_text("57 / 59")
    page.locator("#vd-tabs [data-kind=index]").click()
    expect(page.locator("#vd-rows tr")).to_have_count(1)
    page.locator("#vd-tabs [data-kind=stock]").click()
    expect(page.locator("#vd-count")).to_contain_text("57 个")
    assert stocks == ["preview"]
    page.select_option("#vd-tax", "A股")
    page.select_option("#vd-metric", "pb")
    expect(page.locator("#vd-chart-note")).to_contain_text("58 / 59")
    assert stocks == ["preview", "all"]
    page.fill("#vd-search", "科技")
    page.fill("#vd-lo", "1")
    page.select_option("#vd-sort", "high")
    page.locator("#vd-chart button").filter(has_text="57").first.click()
    page.locator("#vd-next").click()
    expect(page.locator("#vd-page")).to_have_text("2 / 3")
    row = page.locator("#vd-rows tr").first
    expect(row).to_contain_text("2026-12-24")
    before = page.evaluate("GuanlanScreenContext()")
    name = row.locator("a").inner_text()
    row.locator("a").click()
    page.wait_for_url("**/asset/**")
    page.go_back()
    expect(page.locator("#vd-page")).to_have_text("2 / 3")
    expect(row.locator("a")).to_have_text(name)
    assert page.evaluate("GuanlanScreenContext()") == before
    assert page.url == HOST + "/valuations/?kind=index&metric=pb"
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for engine in sys.argv[1:] or ["chromium"]:
            browser = getattr(pw, engine).launch()
            for size in (1440, 390):
                check(browser, size)
                print("PASS", engine, size, flush=True)
            browser.close()
