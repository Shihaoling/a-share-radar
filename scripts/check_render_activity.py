"""Chromium regression probe for the workbench at rest.

Use a built anonymous staging page with public data. Chromium frames are a
measure of rendering activity, not a conversion to device power or battery life.
"""
import argparse
import asyncio
from collections import Counter
from datetime import datetime
from urllib.parse import urlsplit

from playwright.async_api import async_playwright


async def inspect(browser, url, width, at):
    page = await browser.new_page(viewport={"width": width, "height": 850},
                                  timezone_id="Asia/Shanghai", reduced_motion="no-preference")
    if at:
        await page.clock.set_fixed_time(at)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    # An explicit synthetic visibility change also works on a headless browser
    # which leaves all tabs foregrounded. Catch timers even if their handlers
    # would bail out before calling fetch.
    await page.add_init_script("""{
      const every=window.setInterval, cancel=window.clearInterval, timers=new Map();
      window.setInterval=(cb,delay,...args)=>{
        const id=every(cb,delay,...args);
        timers.set(id,delay);
        return id;
      };
      window.clearInterval=id=>{timers.delete(id);cancel(id)};
      window.checkVisibility=hidden=>{
        Object.defineProperty(document,'hidden',{value:hidden,configurable:true});
        Object.defineProperty(document,'visibilityState',{value:hidden?'hidden':'visible',configurable:true});
        document.dispatchEvent(new Event('visibilitychange'));
        return [...timers.values()];
      };
    }""")
    session = await page.context.new_cdp_session(page)
    counts = Counter()
    done = asyncio.Event()
    session.on("Tracing.dataCollected", lambda packet: counts.update(e["name"] for e in packet["value"]))
    session.on("Tracing.tracingComplete", lambda event: done.set())
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.locator(".market-overview").wait_for()
        await page.locator("#assistant-toggle").wait_for()
        await page.wait_for_timeout(5500)
        endless = await page.evaluate("""() => document.getAnimations()
            .filter(a=>a.playState==='running'&&!Number.isFinite(a.effect.getTiming().iterations))
            .map(a=>a.animationName||'script')""")
        assert not endless, endless
        await session.send("Tracing.start", {
            "categories": "devtools.timeline,disabled-by-default-devtools.timeline.frame",
            "transferMode": "ReportEvents",
        })
        await page.wait_for_timeout(6000)
        await session.send("Tracing.end")
        await asyncio.wait_for(done.wait(), timeout=15)
        frames, paints = counts["DrawFrame"], counts["Paint"]
        print(f"{width}px · 6s · {frames} frames · {paints} paint events")
        # Allow a scheduled quote refresh. Reject sustained rendering.
        assert frames < 150, frames
        for _ in range(2):
            hidden = await page.evaluate("checkVisibility(true)")
            assert not hidden, hidden
            visible = await page.evaluate("checkVisibility(false)")
            assert 10000 in visible and 60000 in visible, visible
        await page.locator(".market-overview").wait_for()
        assert not errors, errors
    finally:
        await page.close()


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("url", help="Overview URL")
    cli.add_argument("--at", type=datetime.fromisoformat, help="Dated loopback fixture")
    args = cli.parse_args()
    if args.at and (not args.at.tzinfo or urlsplit(args.url).hostname not in {"localhost", "127.0.0.1", "::1"}):
        cli.error("--at requires a loopback fixture and an explicit timezone")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--enable-gpu"])
        try:
            for width in (1440, 390):
                await inspect(browser, args.url, width, args.at)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
