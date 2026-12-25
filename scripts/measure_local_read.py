"""Verify an exact browser-only fact lookup on a weekday close or weekend.
All chat POSTs are blocked so this test cannot consume a model allowance.
"""
import sys,os,json
from pathlib import Path

from playwright.sync_api import sync_playwright
from measure_assistant import TRACE

question="帮我看下中证银行指数最近一个交易日的表现，收盘多少，涨跌幅多少？"
with sync_playwright() as pw:
    engine=pw.chromium.launch(headless=True,executable_path=os.environ.get("CHROME_BIN"))
    results=[]
    for width in (1440,390):
        page=engine.new_page(locale="zh-CN",timezone_id="Asia/Shanghai",viewport={"width":width,"height":900},
                             service_workers="block")
        forbidden=[]
        def prevent(route):
            if route.request.method!="GET":
                forbidden.append(route.request.method)
                return route.abort()
            return route.continue_()
        page.route("**/api/research-assistant/**",prevent)
        page.add_init_script(script=TRACE)
        page.set_default_timeout(12000)
        page.goto(sys.argv[1],wait_until="domcontentloaded",timeout=45000)
        page.locator("#assistant-toggle").click()
        page.locator("#assistant-history-note").filter(has_text="未登录").wait_for()
        data=page.evaluate("""question=>{
            const r=window.GuanlanQuickReads.read(question,{page:'overview'});
            const quote=window.GuanlanSnapshot().opening.quick?.closes?.find(row=>row[0]==='399986.SZ');
            return {available:r?.progress?.local,quote};
        }""",question)
        assert data.get("available") and data.get("quote"),"No recent completed market snapshot. Did not send a chat."
        page.locator("#assistant-input").fill(question)
        page.locator("#assistant-send").click()
        page.wait_for_function("() => window.assistantLab().ready !== undefined")
        timing=page.evaluate("window.assistantLab()")
        text=page.locator(".assistant-answer").inner_text()
        assert not forbidden and not timing["error"] and "sent" not in timing
        close,pct=data["quote"][2:4]
        assert f"{close:,.2f}" in text and f"{pct:.2f}%" in text
        results.append(dict(width=width,**timing))
        print(width,timing,text[:108].replace("\n"," "))
        page.close()
    engine.close()
    if len(sys.argv)>2:
        Path(sys.argv[2]).write_text(json.dumps(results,indent=2))
