"""Exercise the desktop overview with wheel input and concurrent repaints.

Run against a data-backed site in a disposable Chromium context. The three
refresh notifications reuse in-memory public quotes. No packets are posted.
Keep the test window visible. Frame intervals are rAF samples, not GPU timings.
"""
import argparse
import json
import os
from statistics import median
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


PROBE = """() => {
  const now=()=>performance.now(), start=now(), app=document.getElementById('app');
  const gaps=[], sent=[], paints=[];
  const sky=document.querySelector('body > .fest-field');
  let last=start, first=0, end=0, count=0, frame, fire=false;
  let hidden=document.hidden;
  const visibility=()=>{hidden ||= document.hidden;};
  const wheel=()=>{
    const t=now();
    first ||= t;
    end=t;
    if([10,32,59].includes(++count)){
      sent.push(t);
      window.renderPublicationChange('liveQuotes');
    }
  };
  const tick=()=>{
    const t=now();
    if(first)gaps.push([last,t]);
    last=t;
    fire ||= !!sky?.querySelector('.fest-burst');
    frame=requestAnimationFrame(tick);
  };
  // Only count a new workbench shell, not an updated clock or quote label.
  const observer=new MutationObserver(rows=>{
    if(rows.some(r=>[...r.addedNodes].some(n=>n.classList?.contains('shell'))))paints.push(now());
  });
  observer.observe(app,{childList:true});
  document.addEventListener('visibilitychange',visibility);
  window.addEventListener('wheel',wheel,{passive:true});
  frame=requestAnimationFrame(tick);
  window.finishScrollProbe=()=>{
    cancelAnimationFrame(frame);
    window.removeEventListener('wheel',wheel);
    document.removeEventListener('visibilitychange',visibility);
    observer.disconnect();
    return {count,hidden,fire,y:scrollY,events:sent.length,span:Math.round(end-first),
      restored:!!document.querySelector('#overview-trend svg[tabindex="0"]'),
      skyStable:sky===document.querySelector('body > .fest-field'),
      paints:paints.map(t=>Math.round(t-end)),
      frames:gaps.filter(([a,b])=>a>=first && a<end).map(([a,b])=>b-a)};
  };
}"""


def scene(page, mode):
    page.evaluate("scrollTo({top:0,behavior:'instant'})")
    page.wait_for_timeout(330)
    page.locator(".festival-seal:visible").first.click()
    page.locator("#festival-album[open]").wait_for()
    toggle = page.locator(".fest-still")
    if (toggle.inner_text() == "开启动效") != (mode == "still"):
        toggle.click()
    fire = mode == "fire"
    theme = "spring" if fire else "christmas"
    page.get_by_role("button", name="传统佳节" if fire else "世界节日", exact=True).click()
    page.locator(f".fest-option[data-id={theme}]").click()
    apply = page.locator(".fest-apply")
    page.locator(".fest-apply" if apply.is_enabled() else ".fest-close").click()
    page.locator("#festival-album").wait_for(state="detached")
    page.locator(f"html[data-festival={theme}]").wait_for(state="attached")
    if mode == "still":
        page.locator(".fest-field").wait_for(state="detached")
    else:
        page.locator(f"body > .fest-field[data-motif={'fire' if fire else 'snow'}]").wait_for(state="attached")
        if fire:
            page.locator(".fest-field .fest-burst").wait_for(state="attached", timeout=6000)


def sample(page, mode):
    scene(page, mode)
    # Use the gutter so that no list's hover timer captures the wheel.
    x = page.locator(".sidebar").evaluate("e=>e.getBoundingClientRect().right+8")
    page.mouse.move(x, 340)
    page.evaluate(PROBE)
    start = monotonic()
    for step in range(104):
        page.mouse.wheel(0, 24)
        # Some headless drivers do not rate-limit wheel delivery.
        pause = (step + 1) / 75 - (monotonic() - start)
        if pause > 0:
            page.wait_for_timeout(pause * 1000)
    page.wait_for_timeout(800)
    row = page.evaluate("window.finishScrollProbe()")
    frames = sorted(row.pop("frames"))
    if not frames or row["hidden"] or row["events"] != 3 or row["y"] < 1600 or not row["restored"]:
        raise RuntimeError(f"Invalid or obscured desktop run {mode} {row}")
    return dict(mode=mode, **row, samples=len(frames),
                fps=round(1000 * len(frames) / sum(frames), 1), median_ms=round(median(frames), 1),
                p95_ms=round(frames[int((len(frames) - 1) * .95)], 1), max_ms=round(max(frames), 1),
                stalls_50ms=sum(t >= 50 for t in frames))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--chrome", default=os.getenv("CHROME_BIN"))
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    if urlsplit(args.url).scheme not in {"https", "http"} or args.rounds <= 0:
        parser.error("Expected an HTTP(S) site and a positive round count.")
    failures = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=args.headless, executable_path=args.chrome,
                                     args=["--window-size=1358,864"])
        try:
            page = browser.new_page(viewport={"width": 1350, "height": 780}, device_scale_factor=2,
                                    reduced_motion="no-preference")
            page.on("pageerror", lambda _: failures.append("page error"))
            page.goto(args.url.split("#")[0] + "#overview", wait_until="domcontentloaded", timeout=45000)
            page.locator('#overview-trend svg[tabindex="0"]').first.wait_for()
            page.wait_for_timeout(2500)
            modes = ("still", "snow", "fire")
            for i in range(args.rounds):
                for mode in modes if i % 2 == 0 else reversed(modes):
                    row = sample(page, mode)
                    print(json.dumps(dict(browser=browser.version, run=i+1, **row)), flush=True)
                    if not row["skyStable"] or (mode == "fire" and not row["fire"]):
                        failures.append(f"{mode} missing or replaced effect")
                    if row["span"] >= 2900:
                        failures.append(f"{mode} wheel input exceeded the batching window")
                    elif len(row["paints"]) != 1 or row["paints"][0] < 0:
                        failures.append(f"{mode} expected a single shell swap after scrolling")
        finally:
            browser.close()
    if failures:
        raise SystemExit(", ".join(failures))


if __name__ == "__main__":
    main()
