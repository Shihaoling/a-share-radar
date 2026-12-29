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
    errors, reads, stocks, ranks = [], [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    date = "2026-12-25"
    rows = [[f"{i:06}.SZ", "测试科技" + str(i), "A股", date,
             {"pb": [1.2 + i / 1000, i, "2026-12-24"], "pe_ttm": [0, 0]}] for i in range(1, 58)]
    rows.extend([["002000.SZ", "其他科技", "A股", date, {"pb": [1, 1, None, False]}],
                 ["002001.SZ", "缺项科技", "A股", date, {}]])

    fund_reads = []
    fund = dict(schema_version=1,kind='fund',projected_flows=True,
        categories={'场内基金':['宽基与指数'],'场外公募':['货币型','QDII']},
        labels=['宽基与指数','甲管理','测试300 000300.SH','元/份','volume','份',date,'货币型','乙管理','', 'QDII'],
        rows=[['123456.SH','测试ETF',None,date,{'premium_pct':[0,0]}],
              ['123456.OF','测试货币',None,date,{'money_annual_pct':[0,None,date]}],
              ['001111.OF','海外份额',None,date,{}]],
        facts=[[0,1,2,1.02,None,3,[4,1000,5,6]],[7,8,9,None,None,None,None,[10000,0]],[10,1,9]])
    def respond(route):
        u = urlsplit(route.request.url)
        path = u.path
        if u.netloc != "fixture.invalid":
            return route.abort()
        if path == "/valuations/":
            return route.fulfill(path=WEB / "valuations/index.html", content_type="text/html")
        if path == "/asset/":
            return route.fulfill(body="<title>详情</title>", content_type="text/html")
        if path in ("/valuations/index-ranks.css", "/valuations/valuations.css"):
            return route.fulfill(path=WEB / path[1:], content_type="text/css")
        if path == "/data/index-percentiles.json":
            ranks.append(path)
            if len(ranks)==1:
                return route.fulfill(status=503)
            def metric(field, rank):
                return dict(field=field, date=date, value=10, periods={
                    str(n):dict(first="2026-01-02",last="2026-12-24",count=9,median=9,low=7,high=11,
                                rank=rank if n!=1 else 50) for n in (0,1,3,5,10)})
            return route.fulfill(json=dict(schema=1,items=[
                dict(name="中证A500",code="000510.SH",aliases=[],frequency="day",group="cn",
                     pe=metric("pe_ttm",75),pb=metric("pb",0)),
                dict(name="中证A50",code="930050.CSI",aliases=[],frequency="day",group="reference",
                     pe=metric("pe_ttm",25),pb=None)]))
        if path in ("/valuations/details.js", "/valuations/index-ranks.js", "/industry.js", "/valuations/screen.js", "/navigation.js", "/favorites.js"):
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
        if path == "/data/fund-primary.json":
            fund_reads.append("preview")
            return route.fulfill(json=dict(fund,primary="premium_pct",rows=fund["rows"][:1],
                facts=fund["facts"][:1],groups=[["场内基金",1,["premium_pct"]],["场外公募",2,["money_annual_pct"]]]))
        if path == "/data/fund-presets.json":
            fund_reads.append("presets")
            return route.fulfill(json=dict(fund,primary="presets",rows=fund["rows"][1:2],
                facts=fund["facts"][1:2],groups=[["场内基金",1,["premium_pct"],"宽基与指数"],
                ["场外公募",1,["money_annual_pct"],"货币型"],["场外公募",1,[],"QDII"]]))
        if path == "/data/fund-screen.json":
            fund_reads.append("full")
            return route.fulfill(json=fund)
        if path == "/data/fund-valuations/liquidity.json":
            fund_reads.append("liquidity")
            return route.fulfill(status=503)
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
    # Each table retries independently. Never turn a missing PB into a zero percentile.
    page.locator("#ip-rows .ip-empty button").click()
    expect(page.locator(".ip-row")).to_have_count(2)
    page.locator("[data-order=pbRank]").click()
    expect(page.locator(".ip-row").first).to_contain_text("0.00%")
    expect(page.locator(".ip-row").last).to_contain_text("暂缺")
    page.fill("#ip-search", "中证Ａ５０")
    expect(page.locator(".ip-row")).to_have_count(1)
    expect(page.locator(".ip-row")).to_contain_text("25.00%")
    page.locator("[data-years='1']").click()
    expect(page.locator(".ip-row")).to_contain_text("50.00%")
    page.locator(".ip-toggle").click()
    expect(page.locator(".ip-detail:visible")).to_contain_text("2026-01-02")
    assert page.evaluate("GuanlanScreenContext().selected_index") == "930050.CSI"
    page.locator("#ip-fold").click()
    expect(page.locator("#ip-content")).to_be_hidden()
    assert len(ranks)==2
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
    page.locator("#vd-tabs [data-kind=fund]").click()
    expect(page.locator("#index-ranks")).to_be_hidden()
    expect(page.locator("#vd-rows")).to_contain_text("测试ETF")
    expect(page.locator("#vd-rows")).to_contain_text("1.0200 元/份")
    expect(page.locator("#vd-rows")).to_contain_text("1,000 份")
    assert fund_reads == ["preview"]
    expect(page.locator("#vd-chart-note")).to_contain_text("1 / 1")
    expect(page.locator("#vd-chart-note")).to_contain_text("场外 2 份不参与比较")
    expect(page.locator("#vd-all")).to_contain_text("全部 3 份")
    column = page.locator("#vd-chart button").first
    column.evaluate("(button)=>window.currentFundBin=button")
    column.click()
    expect(column).to_have_attribute("aria-pressed","true")
    assert page.evaluate("window.currentFundBin===document.querySelector('#vd-chart button')")
    column.click()
    expect(column).to_have_attribute("aria-pressed","false")
    assert fund_reads == ["preview"]
    page.fill("#vd-lo", "8")
    page.locator("#vd-presets [data-metric=money_annual_pct]").click()
    expect(page.locator("#vd-rows")).to_contain_text("123456.OF")
    expect(page.locator("#vd-rows")).to_contain_text("0.0000 %")
    expect(page.locator("#vd-rows")).to_contain_text("每万份")
    screen = page.evaluate("GuanlanScreenContext()")
    assert screen["family"] == "货币型" and screen["taxonomy"] == "" and screen["metric"] == "money_annual_pct"
    expect(page.locator("#vd-plo")).to_be_hidden()
    expect(page.locator("#vd-lo")).to_have_value("")
    assert fund_reads == ["preview","presets"]
    expect(page.locator("#vd-chart-note")).to_contain_text("1 / 1")
    expect(page.locator("#vd-tax option")).to_have_count(3)
    page.locator("#vd-presets [data-metric=directory]").click()
    expect(page.locator("#vd-rows tr")).to_have_count(3)
    expect(page.locator("#vd-sort")).to_be_hidden()
    expect(page.locator("#vd-chart")).to_be_hidden()
    page.fill("#vd-search", "甲管理 ０００３００")
    expect(page.locator("#vd-rows tr")).to_have_count(1)
    expect(page.locator("#vd-rows")).to_contain_text("123456.SH")
    page.fill("#vd-search", "")
    page.select_option("#vd-family","QDII")
    expect(page.locator("#vd-rows tr")).to_have_count(1)
    expect(page.locator("#vd-rows")).to_contain_text("海外份额")
    page.locator("#vd-reset").click()
    expect(page.locator("#vd-metric")).to_have_value("premium_pct")
    assert fund_reads == ["preview","presets","full"]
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
