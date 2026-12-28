"""Read-only browser probe for visible price/flash arrivals. Requires local Playwright.

The explicit origin must be loopback or the production public site. No login,
existing browser profile, API, POST, external asset, screenshot or trace. Output
is a coarse histogram only. Public monitoring is never started automatically.
"""
from collections import Counter, defaultdict
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"deploy/tencent-preview"))
from visitor_stats import arrival_bins


def browser(engine, local):
    executable=os.environ.get("CHROME_BIN")
    if not executable and sys.platform=="darwin":
        executable="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    args=["--disable-background-networking","--disable-extensions","--disable-sync"]
    if local:
        args.append("--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1")
    return engine.chromium.launch(headless=True,executable_path=executable,args=args)


def isolated_context(chrome, origin):
    context=chrome.new_context(viewport={"width":1440,"height":1080},locale="zh-CN",
                               timezone_id="Asia/Shanghai",service_workers="block")
    def restrict(route):
        request=route.request
        parsed=urlsplit(request.url)
        if request.method!="GET" or f"{parsed.scheme}://{parsed.netloc}"!=origin or not (
                parsed.path in ('/', '/overview-panels.js', '/section-pages.css', '/delivery-time.js') or parsed.path.startswith(("/assets/","/data/"))):
            route.abort()
        else:
            route.continue_()
    context.route("**/*",restrict)
    return context


def open_probe(context, origin, kind):
    page=context.new_page()
    page.goto(origin+("/#news" if kind=="news" else "/#overview"),wait_until="domcontentloaded")
    selector=".news-list .news-title" if kind=="news" else ".stat-card .stat-value"
    first=page.locator(selector).first
    first.wait_for(state="visible",timeout=20000)
    first.evaluate("node=>node.scrollIntoView({block:'center',behavior:'instant'})")
    # Webdriver deliberately skips the automatic import. Load the same first-party
    # file as a classic script to expose its factory without enabling transport.
    page.add_script_tag(url=origin+"/delivery-time.js")
    deadline=time.monotonic()+12
    while not page.evaluate("key => typeof createDeliveryMeter==='function' && !!state[key]?.version",
                            "cloudNews" if kind=="news" else "liveQuotes"):
        if time.monotonic()>deadline:
            raise RuntimeError("No versioned publication in the probe window")
        page.wait_for_timeout(50)
    # The public transport must remain off for automation. Only the local,
    # in-memory diagnostic sink receives the meter's already reduced numbers.
    page.evaluate("""() => {
      if(!navigator.webdriver||window.GuanlanArrival)throw Error('Unexpected transport');
      window.probeBins=[];
      window.GuanlanArrival=createDeliveryMeter(value=>probeBins.push(value));
    }""")
    return page


def results(page):
    return page.evaluate("() => window.probeBins.splice(0)")


def summary(rows):
    hist=defaultdict(Counter)
    for row in rows:
        result=arrival_bins((row+"\n").encode("ascii"))
        if result:
            group,bins=result
            for name,ms in bins.items():
                hist[group+"."+name][ms]+=1
    return {key:dict(sorted(value.items())) for key,value in sorted(hist.items())}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin",required=True)
    parser.add_argument("--kind",required=True,choices=("quote","news"))
    parser.add_argument("--seconds",type=int,default=125)
    args=parser.parse_args()
    local=bool(re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}",args.origin))
    if not local and args.origin!="https://mystockmarket.online":
        parser.error("Use an explicit public origin or a loopback fixture")
    if not 10<=args.seconds<=1800:
        parser.error("--seconds must be between 10 and 1800")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as engine:
        chrome=browser(engine,local)
        try:
            context=isolated_context(chrome,args.origin)
            page=open_probe(context,args.origin,args.kind)
            page.wait_for_timeout(args.seconds*1000)
            data=results(page)
            print(json.dumps({"visible_updates":len(data),"buckets_ms":summary(data)}))
        finally:
            chrome.close()


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit("Probe could not finish: "+type(error).__name__) from None
