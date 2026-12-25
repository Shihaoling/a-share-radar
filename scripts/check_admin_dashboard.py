"""No live logins or model calls. Serve synthetic private responses to the local admin HTML."""
import os,sys,time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright


def check(browser,root,w,folder):
    page=browser.new_page(viewport=dict(width=w,height=960),timezone_id='Asia/Shanghai',locale='zh-CN',reduced_motion='reduce')
    page.set_default_timeout(6500)
    now=time.time()
    def stamp(delta=0):
        return datetime.fromtimestamp(now+delta,tz=timezone.utc).isoformat()
    stage={"id":"news_analysis","label":"即时资讯单篇分析","inputs":"快讯标题、来源及对应原文","system_prompt":"示例文字",
           "note":"","revision":0,"reasoning_effort":"low","automatic_reasoning_effort":"low","default_reasoning_effort":"low"}
    sample=dict(requests=7,accepted=6,pending=0,failed=1,samples=7,efforts={"low":7},input_tokens=4444,output_tokens=1567,
                token_receipts=7,failed_tokens=1234,failed_token_receipts=1,failed_ms=9123,failed_samples=1,median_ms=4981,p90_ms=9123,total_tokens=6011,failures={"validation":1})
    span=dict(sample,observed_seconds=3600,scopes={"news_analysis":sample})
    model=dict(scope_labels={"news_analysis":"即时资讯单篇分析"},rolling={k:span for k in ("60","3600","86400","plan")},
               plan=dict(checked_at=now,interval=dict(used=24,remaining=76,start=now-4800,end=now+13200),
                         fresh=True,recent=dict(seconds=484,drop=11),available=dict(chat=True,digest=True,briefs=True,stream=False,batch=False,archive=False),
                         curve=[[now-4800+60*j,round(min(j,44)*13/44 if j<=72 else 13+(j-72)*11/8,1)]
                                for j in range(81) if j<36 or j>42],
                         limits={"chat":{"reason":"ok","floor":0},"digest":{"reason":"ok","floor":32},
                                 "briefs":{"reason":"ok","floor":46,"burst_limit":6},"stream":{"reason":"reserve","floor":58},"batch":{"reason":"burst","floor":68,"burst_limit":9},
                                 "archive":{"reason":"reserve","floor":76,"eligible_at":now+125}}))
    model["plan"].update(
        sampling=dict(start=now-4800,end=now+13200,first_at=now-4800,last_at=now,samples=74,gaps=1,longest_gap=480,increases=0),
        closed_windows=[dict(start=now-19200,end=now-4800,initial=93,remaining=7,minimum=4,
                             increases=1,samples=149,gaps=2,longest_gap=210,requests=32,token_receipts=31,total_tokens=102345)])
    model.update(progress={
        'delivery':[dict(source='财联社',lane='live',samples=14,arrival=dict(n=14,median=3150.1),
                         admission=dict(n=14,median=.18),file=dict(n=14,median=.06),digest=dict(n=4,median=267.1))],
        'news_polls':[dict(source='财联社',state='ok',checked='2026-12-13T18:10:19+08:00',
                           latest='2026-12-13T17:20:00+08:00',valid=15,added=0),
                      dict(source='同花顺',state='error',checked='2026-12-13T18:14:36+08:00',valid=0,added=0)],
        'news_delays':[dict(source='财联社',samples=4,published='2026-12-13T09:20:00+00:00',
                            received='2026-12-13T18:00:19+08:00',latest=2419,median=39,p90=2438)],
        'news':dict(day='2026-12-13',total=24,ready=2,included=24,originals=22,singles=7,updated=stamp()),
        'announcements':dict(start='2026-12-12',through='2026-12-12',total=2216,ready=290,originals=283,title=7,sample=45),
        'week':dict(start='2026-12-07',through='2026-12-13',total=9594,ready=3204,originals=3110,title=94),
        'reports':dict(start='2026-11-16',through='2026-12-13',total=958,ready=815)})
    policy=dict(limit_60s=100,maximum=100)
    packet=dict(schema_version=1,as_of=stamp(),coverage={},primary=dict(periods={},cumulative={},rolling_60s=4),minimax=model)
    primary_quote = dict(api="rt_k",route="primary",ok=39,requests=42,timeout=1,limited=1,empty=1,invalid=0,other=0,median_ms=2300,p90_ms=6000)
    packet["relay"] = dict(intraday_quality=dict(through=stamp(-200),groups=[
        primary_quote,dict(primary_quote,route="backup",ok=4,requests=4,timeout=0,limited=0,empty=0,median_ms=800,p90_ms=920)]))
    packet["relay"]["recovery_runs"]=dict(day="2026-12-13",minutes_complete=True,daily_pending=13,checks=[
        dict(at="2026-12-13T19:00:28+08:00",new=77,missing=18,suspensions=4,exact=12,minute_gaps=80),
        dict(at="2026-12-13T20:00:25+08:00",new=4,missing=14,suspensions=4,exact=9,minute_gaps=12,older=5,recent=1,no_history=8,missing_by_kind=dict(stock=11,ths=3))])
    packet["relay"]["publication_timing"]=dict(day="2026-12-13",groups=[
        dict(group="indices",from_at=now-600,last_at=now,monitored=6,fresh60=5,updates=101,pairs=95,median=30,p95=42,within60=97.89,lag90=7),
        dict(group="core",from_at=now-591,last_at=now-2,updates=4289,pairs=3930,median=31,p95=64,within60=91.35,lag90=12),
        dict(group="ths",from_at=now-555,last_at=now-18,updates=8154,pairs=7271,median=30,p95=62,within60=94,lag90=17),
        dict(group="etf",from_at=now-580,last_at=now-15,updates=9876,pairs=8230,median=120,p95=133,within60=0,lag90=15)])
    timing=packet["relay"]["publication_timing"]
    timing["periods"]=dict(opening=[dict(timing["groups"][1],median=48,p95=97,within60=74.2)])
    packet["relay"]["capture"]=dict(checked_at=stamp(),state="ok",board_at=stamp(-12),recent_boards=1402)
    packet["relay"]["intraday_quality"]["periods"]=dict(opening=[dict(primary_quote,ok=20,requests=23)])
    schedule=dict(schema_version=1,generated_at=stamp(),control={"revision":1,"pauses":{}},traffic={
        "starts_last_60s":8,"limit_60s":100,"peak_60s":46,"deferred_total":42,"rt_429_last_10m":0},
        tasks=[{"id":"sample","status":"success","label":"研报摘要","controllable":True,
                "last_start_at":stamp(-240),"last_end_at":stamp(-128),"duration_seconds":112,"timer_state":"active","timer":True}])
    docs={"session":{"user":{"role":"admin","username":"local"},"csrf_token":"synthetic"},
        "usage":packet,"visitors":{},"policy":policy,"minimax-prompts":{"stages":[stage],"reasoning_efforts":["low","medium","high"]},
        "scheduler":schedule,"conversations":{"mode":"guest","items":[]}}
    errors=[]
    def respond(route):
        call=route.request
        key=urlsplit(call.url).path.split("/")[-1]
        if call.method!="GET":
            errors.append((key,call.method))
            return route.abort()
        route.fulfill(json=docs.get(key,{}))
    page.on("pageerror",lambda e:errors.append(str(e)))
    if w==1440:
        page.clock.install()
    page.route('**/api/**',respond)
    page.goto(root.rstrip('/')+'/admin/',wait_until='domcontentloaded')
    page.locator("#quota-detail summary").click()
    curve=page.locator('#quota-curve')
    curve.scroll_into_view_if_needed()
    assert "已用 24%" in page.locator('#quota-point').inner_text()
    assert "余量不变" in page.locator('#quota-limits').inner_text()
    assert "减少至少 9 个百分点" in page.locator('#quota-limits').inner_text()
    assert page.locator('#quota-limits li').count()==6
    assert curve.locator("path").last.get_attribute("d").count("M")==2
    curve.press('Home')
    assert "已用 0%" in curve.get_attribute("aria-valuetext")
    curve.press('ArrowRight')
    assert curve.get_attribute("aria-valuenow")=="1"
    curve.press('End')
    assert "已用 24%" in page.locator('#quota-point').inner_text()
    curve.hover(position={"x":1,"y":12})
    assert int(curve.get_attribute('aria-valuenow'))<=3,curve.get_attribute('aria-valuetext')
    page.mouse.move(0,0)
    assert "已用 24%" in page.locator('#quota-point').inner_text()
    if folder:
        folder.mkdir(exist_ok=True,parents=True)
        page.locator("#quota-detail").screenshot(path=folder/f"quota-{w}.png")
    page.locator("#quota-detail summary").click()
    assert "1,402 个板块" in page.locator("#capture-state").inner_text()
    for selector, section, expected in (("quota-windows","quota-windows-rows",("93% → 7%", "31 / 32","102,345")),
                                          ("recovery-runs","recovery-runs-rows",("19:00:28","20:00:25","77","18")),
                                          ("quote-cadence","quote-cadence-rows",("核心股","31 秒 / 64 秒","同花顺成分等权","ETF 成交")),
                                          ("quote-quality","quote-quality-rows",("39 / 42","2.3 秒","个股 · 备用"))):
        page.locator("#"+selector+" summary").click()
        rows=page.locator("#"+section)
        if selector=="recovery-runs":
            note=page.locator('#recovery-runs-note').inner_text()
            assert all(term in note for term in ("站内无历史 8 项","同花顺板块 3 项","个股 11 项","12 个指数分钟点此后已补齐","日线账本剩余 13 项")),note
        if selector=="quote-cadence":
            assert "大盘指数 5 / 6" in page.locator("#quote-freshness").inner_text()
            choice=page.locator("#quote-cadence-period")
            choice.select_option("opening")
            assert "48 秒 / 97 秒" in rows.inner_text()
            assert "20 / 23" in page.locator("#quote-quality-rows").text_content()
            assert page.locator("#quote-quality-period").input_value()=="opening"
            page.locator("#refresh").click()
            page.wait_for_function("!document.getElementById('refresh').disabled")
            assert choice.input_value()=="opening" and "74.2%" in rows.inner_text()
            choice.select_option("afternoon")
            assert "本时段暂无" in rows.inner_text()
            assert "本时段暂无" in page.locator("#quote-quality-rows").text_content()
            choice.select_option("day")
        assert rows.is_visible() and all(word in rows.inner_text() for word in expected), rows.inner_text()
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        if folder:
            page.locator("#"+selector).screenshot(path=folder/f"{selector}-{w}.png")
        page.locator("#"+selector+" summary").click()
    page.locator("#model-progress summary").click()
    progress=page.locator("#model-coverage")
    assert progress.locator("li").count()==5
    assert "24 / 24" in progress.inner_text() and "2 / 24" in progress.inner_text()
    assert "仅据标题 94" in progress.inner_text() and "未摘要 143" in progress.inner_text()
    assert progress.inner_text().count("额度暂缓")==3
    assert "可合并处理" in progress.inner_text()
    assert progress.evaluate("e=> e.scrollWidth <= e.clientWidth + 1")
    if folder:
        page.locator("#model-progress").screenshot(path=folder/f"progress-{w}.png")
    page.locator("#model-progress summary").click()
    page.locator("#coverage-delays summary").click()
    polls=page.locator('#news-polls')
    assert polls.locator('li').count()==2
    assert all(t in polls.inner_text() for t in ('查询于 18:10:19','接口最新 17:20:00','本次收录或补全 0','未取得有效数据'))
    stages=page.locator('#news-stages-rows')
    assert stages.is_visible() and all(t in stages.inner_text() for t in ('财联社 · 常规','52 分 30 秒','<1 秒','4 分 27 秒','4 条')),stages.inner_text()
    delays=page.locator('#news-delay-rows')
    assert delays.locator("tr").count()==1
    assert delays.evaluate("e=>e.closest('.scroll').scrollWidth<=e.closest('.scroll').clientWidth+1")
    assert all(t in delays.inner_text() for t in ('17:20:00','18:00:19','40 分 19 秒','39 秒','40 分 38 秒'))
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if folder:
        page.locator("#coverage-delays").screenshot(path=folder/f"delays-{w}.png")
    page.locator("#coverage-delays summary").click()
    page.locator("#quota-stages summary").click()
    assert "6,011" in page.locator('#quota-usage').inner_text()
    assert "1,234" in page.locator('#quota-usage').inner_text()
    assert "9.1 秒" in page.locator('#quota-stats').inner_text()
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if folder:
        page.locator("#quota-stages").screenshot(path=folder/f"rejected-{w}.png")
    for tab in ('usage','scheduler','prompt-section','visitor-section','usage'):
        page.locator("a[href='#"+tab+"']").first.click()
        page.wait_for_timeout(165)
        if tab=="scheduler":
            page.locator('#schedule-rows tr').first.wait_for()
            assert page.locator("#schedule-pause").is_enabled()
            assert not page.locator("#schedule-resume").is_enabled()
            assert "研报摘要" in page.locator('#schedule-rows').inner_text()
            assert "8 / 100" in page.locator("#schedule-rolling").inner_text()
        if tab=='prompt-section':
            assert "自动 · 低" in page.locator('#prompt-effort').inner_text()
        if folder:
            folder.mkdir(exist_ok=True,parents=True)
            page.screenshot(path=folder/f"{tab}-{w}.png")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"),(tab,w)
        assert not errors,errors
    if w==1440:
        # Expire while usage refresh fails, then reconnect without a page reload.
        page.route("**/api/admin/usage",lambda route:route.fulfill(status=503,json={}))
        page.clock.fast_forward(151000)
        page.wait_for_function("document.getElementById('quota-meter').hidden")
        assert "过期" in page.locator("#quota-tasks").text_content()
        assert "超过 90 秒未更新" in page.locator("#capture-state").text_content()
        assert page.locator("#quota-detail").is_hidden()
        assert "本期" not in page.locator("#rolling-usage").text_content()
        assert "近 1 小时" in page.locator("#rolling-usage").text_content()
        page.unroute("**/api/admin/usage")
        page.wait_for_function("!document.getElementById('refresh').disabled")
        # A healthy HTTP handler may repeatedly serve a stopped worker's file.
        page.locator("#refresh").click()
        page.wait_for_function("document.getElementById('status').textContent.includes('统计快照未更新')")
        assert page.locator("#quota-meter").is_hidden()
        assert page.locator("#quota-stages").is_hidden()
        assert "本期" not in page.locator("#rolling-usage").text_content()
        packet["as_of"]=stamp(151)
        packet["relay"]["capture"]["checked_at"]=stamp(151)
        model["plan"]["checked_at"]=now+151
        page.locator("#refresh").click()
        page.wait_for_function("!document.getElementById('quota-meter').hidden")
        assert not page.locator("#status").text_content()
        assert "分时任务正常" in page.locator("#capture-state").text_content()
        assert "已用 24%" in page.locator("#quota-title").text_content()
        assert not errors,errors
        print("quota expiry, offline polling, frozen HTTP 200 and new reading passed")
    page.close()
    print(w,"private stages, read-only timeline, settings, visitor section and return passed")


if __name__=="__main__":
    root=sys.argv[1]
    assert urlsplit(root).hostname in {"127.0.0.1","localhost","::1"}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get('CHROME_BIN'))
        for width in [1440,390,320]:
            check(browser,root,width,Path(sys.argv[2]) if len(sys.argv)>2 else None)
        browser.close()
