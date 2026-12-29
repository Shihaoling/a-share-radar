"""Exercise the real digest card offline using Chromium or WebKit."""
from pathlib import Path
import sys
from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1] / 'web'


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 900}, offline=True,
                            reduced_motion="no-preference")
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_content("""<!doctype html><html lang="zh-CN"><style>
      *{box-sizing:border-box}body{font:15px/1.6 sans-serif}
      </style><div id="app"><div class="news-workspace"><div class="news-editor-desk"></div><div id="next-row">事件时间线</div>
      </div></div></html>""")
    page.add_style_tag(path=WEB/"section-pages.css")
    # Reuse the workbench's native HTML helper. Keep all external feeds offline.
    app = (WEB/"app.js").read_text()
    page.add_script_tag(content=app[app.index("function h("):app.index("function s(")])
    page.add_script_tag(path=WEB/"section-pages.js")
    page.evaluate("""()=>{
      window.chinaDay=()=>null;
      window.link=(label,url)=>h('a',{href:url},label);
      window.newsKind=()=> '快讯';
      const row={text:'公告文本。'.repeat(8),article_ids:['a']};
      const card=newsDigestCard({
        news:[{id:'a',source:'公开来源',title:'标题',url:'#source'}],
        news_digest:{date:'2026-12-29',summary:'摘要',positives:[row,row,row],risks:[row]}
      });
      document.querySelector('.news-editor-desk').append(card)
    }""")
    panels = page.locator(".digest-column")
    expect(panels).to_have_count(2)
    expect(page.locator(".digest-column>summary")).to_contain_text(["重点利好","主要风险"])
    # Sample the middle of an interrupted transition without relying on timer resolution.
    mid = panels.first.evaluate("""async el=>{
      const s=el.querySelector('summary'),initial=el.offsetHeight;
      s.click();
      const a=el.getAnimations().find(a=>a.effect.getKeyframes().some(k=>'clipPath'in k));
      const duration=a.effect.getComputedTiming().duration;
      const visible=()=>{
        const inset=getComputedStyle(el).clipPath.match(/inset\\(([^)]*)/)[1].split(' round')[0].split(' ');
        return el.offsetHeight-parseFloat(inset[2]||inset[0]);
      };
      a.pause();a.currentTime=duration*.32;
      const midway=visible();
      a.currentTime=duration*.94;
      const end=visible();
      a.currentTime=duration*.32;
      s.click();
      await a.finished.catch(()=>{});
      return [initial,midway,end]
    }""")
    assert mid[0] < mid[1] < mid[2], mid
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0)
    expect(page.locator(".digest-column[open]")).to_have_count(0)
    panels.first.evaluate("""el=>{
      const s=el.querySelector('summary');
      s.click();s.click();s.click();s.click();
    }""")
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0)
    expect(page.locator(".digest-column[open]")).to_have_count(0)
    button = panels.first.locator(":scope > summary")
    button.press("Enter")
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0)
    expect(page.locator(".digest-column[open]")).to_have_count(1)
    panels.first.locator(".digest-evidence > summary").first.click()
    expect(panels.first.locator(".digest-evidence[open]")).to_have_count(1)
    button.press("Space")
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0)
    expect(page.locator(".digest-column[open]")).to_have_count(0)
    # When the OS requests less motion during a reveal, the new click must win.
    panels.last.evaluate("""el=>{
      el.querySelector('summary').click();
      for(const a of el.getAnimations())a.pause();
    }""")
    page.emulate_media(reduced_motion="reduce")
    panels.last.locator(":scope > summary").evaluate("s=>s.click()")
    expect(page.locator(".digest-column[open]")).to_have_count(0, timeout=900)
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0, timeout=900)
    button.press("Enter")
    expect(page.locator(".digest-column[open]")).to_have_count(1)
    expect(panels.first.locator(".digest-evidence[open]")).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.wait_for_function("!document.getAnimations().some(a=>['running','paused'].includes(a.playState))",
                           timeout=850)
    expect(page.locator(".digest-rim,[data-moving],[data-closing]")).to_have_count(0)
    # Backgrounding and opening the other card must finish and release the first reveal.
    page.emulate_media(reduced_motion="no-preference")
    panels.first.evaluate("""el=>{
      el.querySelector("summary").click();
      document.dispatchEvent(new Event("visibilitychange"))
    }""")
    expect(page.locator(".digest-column[open],.digest-rim,[data-moving]")).to_have_count(0)
    panels.first.evaluate("""el=>{
      el.querySelector("summary").click();
      el.nextElementSibling.querySelector("summary").click();
    }""")
    expect(page.locator(".digest-column[data-moving]")).to_have_count(0)
    expect(page.locator(".digest-rim,[data-closing]")).to_have_count(0)
    expect(page.locator(".digest-column[open]")).to_have_count(2)
    # A closing transform must not snap back to its starting point for
    # a single frame before the native open attribute changes in WebKit.
    track = panels.first.evaluate("""async el=>{
      const row=document.getElementById('next-row');
      function top(){return row.getBoundingClientRect().top+scrollY}
      const points=[top()];
      el.querySelector('summary').click();
      const start=performance.now();
      do {
        await new Promise(requestAnimationFrame);
        points.push(top());
      } while(el.hasAttribute('data-moving')&&performance.now()-start<1000);
      return points
    }""")
    assert track[0] > track[-1]
    assert all(y <= x+2 for x,y in zip(track,track[1:])), track
    expect(page.locator(".digest-rim,[data-moving]")).to_have_count(0)
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        for engine in sys.argv[1:] or ["webkit", "chromium"]:
            browser = getattr(pw, engine).launch()
            for width in (1440, 390):
                check(browser, width)
                print("PASS", engine, width, flush=True)
            browser.close()
