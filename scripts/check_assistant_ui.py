"""Check the real chat UI with deterministic, intercepted responses. Requires local Playwright."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.async_api import async_playwright


async def check(browser, url, width, directory, at=None):
    page = await browser.new_page(viewport={"width":width,"height":900},locale="zh-CN", timezone_id="Asia/Shanghai")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(9000)
    errors, messages = [], []
    started, finish = asyncio.Event(), asyncio.Event()
    page.on("pageerror",lambda e: errors.append(str(e)))

    async def reply(route):
        endpoint = route.request.url.split("/")[-1].split("?")[0]
        if endpoint == "conversations":
            return await route.fulfill(json={"mode":"guest","items":[]})
        if endpoint not in ("chat","compress"):
            return await route.fulfill(json={})
        fields = route.request.post_data_json
        if endpoint == "compress":
            assert len(fields["turns"])==4
            started.set()
            await finish.wait()
            data = [{"type":"summary","summary":"前四轮核对过的数据和期限。"}]
        else:
            messages.append(fields)
            n = len(messages)
            data = [{"type":"step","label":"核对数据日期"},{"type":"step","label":"查阅市场风向标"},
                    {"type":"answer","answer":f"第 {n} 次核对 · **成交量与估值**\n已按日期核对资料。[1]",
                     "sources":[{"label":"市场风向标","href":"/#overview","ref":1,"count":1}],
                     "progress":{"elapsed_ms":236},"items":[]}]
            if fields.get("web_mode")=="on":
                source={"kind":"web","basis":"页面正文","publisher":"中国证监会","category":"政务",
                        "ref":1,"href":"https://www.csrc.gov.cn/test/article.html","date":"2026-12-24",
                        "title":"证券市场公开材料示例","label":"中国证监会 · 证券市场公开材料示例","count":1}
                bad={**source,"ref":2,"href":"https://www.csrc.gov.cn.invalid/fake"}
                data.insert(1,{"type":"evidence","items":[source,bad]})
                data[-1].update(answer=f"第 {n} 次核对 · 公开材料。[1][2]",sources=[source,bad])
        await route.fulfill(content_type="application/x-ndjson", body="".join(json.dumps(d)+"\n" for d in data))

    await page.route("**/api/research-assistant/**",reply)
    await page.goto(url,wait_until="domcontentloaded",timeout=60000)
    await page.locator("#compass-holdings").click()
    await page.locator("#compass-ask").click()
    box = page.locator("#assistant-input")
    assert "四个风向标" in await box.input_value()

    async def send(turn):
        if turn!=1:
            await box.fill(f"第{turn}次查询")
        await page.locator("#assistant-send").click()
        await page.get_by_text(f"第 {turn} 次核对",exact=False).first.wait_for()

    for n in range(1,5):
        await send(n)
    await asyncio.wait_for(started.wait(),3)
    assert messages[0]["page_context"]["compass"]=="holdings"
    await send(5)
    assert len(messages[4]["history"])==8
    assert await page.locator("details.assistant-progress[open]").count()==0
    assert "用时" in await page.locator("details.assistant-progress summary").last.inner_text()
    assert await page.locator("#assistant-turns a[href='/#overview']").count()>=5
    finish.set()
    await page.wait_for_timeout(180)
    await send(6)
    assert messages[5]["conversation_summary"]=="前四轮核对过的数据和期限。"
    assert messages[5]["history"][-2]["text"]=="第5次查询"
    assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors,errors
    if directory:
        directory.mkdir(parents=True,exist_ok=True)
        await page.screenshot(path=directory/f"assistant-{width}.png")
    thread=page.locator("#assistant-thread")
    await thread.evaluate("n=>{ n.scrollTop=0; }")
    await page.locator("#assistant-latest").click()
    await page.locator("#assistant-latest").wait_for(state="hidden")
    assert await thread.evaluate("n=>n.scrollHeight-n.scrollTop-n.clientHeight<3")
    assert await page.locator(".assistant-sources summary").last.inner_text()=="1 个来源"
    await page.locator("#assistant-new").click()
    assert await page.locator("details.assistant-progress").count()==0
    await send(7)
    assert not messages[-1]["history"] and not messages[-1]["conversation_summary"]
    mode=page.locator("#assistant-web-mode")
    assert await mode.input_value()=="auto"
    await mode.select_option("off")
    await send(8)
    assert messages[-1]["web_mode"]=="off"
    await mode.select_option("on")
    await send(9)
    assert messages[-1]["web_mode"]=="on" and await mode.input_value()=="off"
    assert await page.locator(".assistant-web-ref").count()==1
    assert not await page.locator("#assistant-dock a[href*='invalid']").count()
    assert not await page.locator("#assistant-dock .assistant-evidence").count()
    await page.locator(".assistant-sources summary").last.click()
    details=page.locator("li.assistant-web-detail")
    assert await details.count()==1 and "页面正文" in await details.inner_text()
    assert await details.locator("a").get_attribute("rel")=="noopener noreferrer"
    assert await page.locator(".assistant-form-bar").evaluate("(el)=>el.scrollWidth<=el.clientWidth+1")
    assert not errors,errors
    print(f"{width}px · passed · compression, references, history, new chat and public search")
    await page.close()



# Verify identity-sensitive fast answers with a synthetic publication, never
# with a user's login, personal data, or real model calls.
async def quick_reads(browser, url, signed_in, at=None):
    page = await browser.new_page(viewport={"width": 1280, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(8000)
    errors, posts, lists = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    allow = asyncio.Event()

    async def account(route):
        await route.fulfill(json={"user":{"username":"example"} if signed_in else None, "authenticated":signed_in,
                                  "favorites":[], "csrf_token":"test-only"})

    async def respond(route):
        endpoint = route.request.url.split("/")[-1].split("?")[0]
        if endpoint=="conversations":
            lists.append(1)
            return await route.fulfill(json={"mode":"account" if signed_in else "guest","items":[],"viewer":"synthetic"})
        if endpoint!="chat":
            return await route.fulfill(json={})
        posts.append(route.request.post_data_json)
        if signed_in:
            await allow.wait()
        answer={"type":"answer","answer":"服务端核对完成。","sources":[], "items":[],
                "progress":{"elapsed_ms":45},"conversation":{"id":"local-test","count":1}}
        line=json.dumps(answer, ensure_ascii=False)+"\n"
        # Further frames arriving with the terminal event must never replace the answer.
        await route.fulfill(content_type="application/x-ndjson", body=line+'{"type":"error","message":"ignored"}\n')

    await page.route("**/api/account/session*",account)
    await page.route("**/api/research-assistant/**", respond)
    await page.goto(url,wait_until="domcontentloaded",timeout=60000)
    await page.wait_for_function("() => window.GuanlanFavorites?.confirmedGuest() || window.GuanlanFavorites?.username()==='example'")
    await page.locator("#assistant-toggle").click()
    await page.wait_for_function("() => !!window.GuanlanQuickReads")
    checks=await page.evaluate("""() => {
      const day=new Date(Date.now()+28800000).toISOString().slice(0,10);
      const packet={schema_version:1,source:'market_opening',session:'closed',issued_at:new Date().toISOString(),
        day,market:[],quick:{date:day,closes:[['399986.SZ','中证银行',8015.5814,-.167]],
        metrics:{pe_ttm:[day,15.123],trading_volume:[day,900000000]},details:{trading_volume:[500000000,400000000]}}};
      window.GuanlanSnapshot=()=>({opening:packet});
      const read=(s,p='overview')=>window.GuanlanQuickReads.read(s,{page:p})?.answer;
      const checks=[
        !!read('中证银行指数行情')?.includes('8,015.58'), !!read('中证银行的涨跌幅')?.includes('-0.17%'),
        !!read('沪深成交量是多少？')?.includes('沪市 5.000 亿股'),
        !!read('帮我看下中证银行指数最近一个交易日的表现，收盘多少，涨跌幅多少？')?.includes('8,015.58 点，收盘涨跌幅 -0.17%'),
        !read('中证银行指数最近一个交易日的表现，收盘多少，涨跌幅多少，为什么？'),
        !!read('全A市盈率')?.includes('15.12'), !read('市盈率是多少？'),
        !read('中证银行指数行情','report-reader'), !read('中证银行指数为什么下跌'),
        !read('中证银行指数与上证指数比较'),!read('399986行情'),!read('沪深成交量','sectors')];
      packet.quick.closes.push(['123456.SZ','中证银行',8,.5]);
      checks.push(!read('中证银行行情'),!!read('399986.SZ行情'));
      packet.quick.closes.pop();
      packet.quick.valid_before=new Date(Date.now()-200).toISOString();
      checks.push(!read('中证银行行情'));
      delete packet.quick.valid_before;
      const stamp=packet.issued_at;
      packet.issued_at=new Date(Date.now()-90000000).toISOString();
      checks.push(!read('中证银行行情'));
      packet.issued_at=stamp;
      return checks;
    }""")
    assert all(checks), checks
    await page.locator("#assistant-history-note").filter(has_text="当前账号" if signed_in else "未登录").wait_for()
    box=page.locator("#assistant-input")
    await box.fill("中证银行指数行情")
    await page.locator("#assistant-send").click()
    if signed_in:
        await page.locator(".assistant-local-preview").filter(has_text="8,015.58").wait_for()
        await page.wait_for_timeout(220)
        allow.set()
    else:
        await page.locator(".assistant-response").filter(has_text="8,015.58").wait_for()
        assert not posts and not lists
        assert await page.locator(".assistant-response a[href='/sector/?code=399986.SZ']").count()>=1
        await box.fill("为什么下跌？")
        await page.locator("#assistant-send").click()
    await page.locator(".assistant-response").filter(has_text="服务端核对完成").wait_for()
    assert not errors, errors
    assert not await page.locator(".assistant-local-preview,.assistant-error").count()
    progress=page.locator(".assistant-progress").last
    assert await progress.get_attribute("data-service-ms")=="45"
    assert len(posts)==1
    if signed_in:
        assert int(await progress.get_attribute("data-display-ms"))>=200
        assert lists and posts[0].get("save_history") is True and posts[0].get("viewer")=="synthetic"
        assert "history" not in posts[0]
    else:
        assert "8,015.58" in posts[0]["history"][1]["text"] and not posts[0].get("save_history")
        await page.evaluate("GuanlanFavorites.sessionChanged(null)")
        assert not await page.evaluate("GuanlanFavorites.confirmedGuest()")
    print(("account" if signed_in else "anonymous")+" · passed · dates, ambiguity, references, timing and isolation")
    await page.close()


async def report_lookup(browser, url, width, directory, at=None):
    page = await browser.new_page(viewport={"width": width, "height": 850}, locale="zh-CN", timezone_id="Asia/Shanghai")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(9500)
    failures, posts = [], []
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    href = "/reports/?id="+"d"*24+"&page=6"
    question = "哪些研报正文提到“硅光互连”？"

    async def reply(route):
        if route.request.method != "POST":
            return await route.fulfill(json={"mode":"guest", "items":[]})
        posts.append(route.request.post_data_json)
        answer = {"type":"answer", "answer":"以下研报正文提到“硅光互连”。\n\n年度技术展望\n2026-12-10 · 第 6 页 [1]",
                  "sources":[{"ref":1,"label":"年度技术展望 · 第 6 页","date":"2026-12-10","count":1,"href":href},
                             {"ref":2,"label":"无效链接","href":href+"&external=1"}],
                  "items":[{"id":"d"*24,"title":"年度技术展望","kind":"研报","meta":"原文第 6 页","href":href}]}
        await route.fulfill(body=json.dumps(answer, ensure_ascii=False)+"\n", content_type="application/x-ndjson")

    await page.route("**/api/research-assistant/**", reply)
    await page.goto(urlsplit(url)._replace(fragment="reports").geturl(), wait_until="domcontentloaded", timeout=60000)
    box = page.locator("#report-search")
    await box.fill("600519.SH")
    await page.locator(".library-timeline.is-filtered").wait_for()
    assert not await page.locator("#report-ask-body").count()
    await box.fill("硅光互连")
    await page.locator("#report-ask-body").click()
    field = page.locator("#assistant-input")
    await field.wait_for()
    assert await field.input_value()==question and not posts
    await page.locator("#assistant-send").click()
    ref = page.locator(".assistant-answer .assistant-ref").last
    await ref.wait_for()
    assert len(posts)==1 and posts[0]["question"]==question and posts[0]["page_context"]["page"]=="reports"
    assert await ref.get_attribute("href")==href and await ref.get_attribute("target")=="_blank"
    if directory:
        await page.screenshot(path=directory/f"report-lookup-{width}.png")
    await page.locator(".assistant-sources summary").last.click()
    card = page.locator(".assistant-card-link").last
    assert await card.get_attribute("href")==href and "第 6 页" in await card.inner_text()
    assert not await page.locator('.assistant-sources a[href*="external"]').count()
    assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not failures, failures
    print(f"{width}px · passed · search, draft, report citations and link restrictions")
    await page.close()


async def identity_recovery(browser, url, at=None):
    """A slow identity fetch never blocks typing, leaks another account or sends a draft."""
    for case in ("guest", "signed-in", "reconnect"):
        page=await browser.new_page(viewport={"width":390,"height":850},locale="zh-CN",timezone_id="Asia/Shanghai")
        if at:
            await page.clock.install(time=at)
        page.set_default_timeout(7000)
        favorites,history,pending=asyncio.Event(),asyncio.Event(),asyncio.Event()
        errors,requests=[],[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))
        signed=case=="signed-in"
        async def account(route):
            await favorites.wait()
            await route.fulfill(json={"user":{"username":"fixture"} if signed else None,
                "authenticated":signed,"favorites":[],"csrf_token":"fixture-only"})
        async def reply(route):
            endpoint=route.request.url.split("/")[-1].split("?")[0]
            requests.append(endpoint)
            if endpoint!="conversations":
                return await route.fulfill(json={})
            pending.set()
            if case=="reconnect" and requests.count(endpoint)==1:
                return await route.fulfill(status=503,json={})
            await history.wait()
            if case!="guest":
                await route.fulfill(json={"mode":"account" if signed else "guest","items":[],"viewer":"mock"})
            else:
                await route.abort()
        await page.route("**/api/account/session*",account)
        await page.route("**/api/research-assistant/**",reply)
        try:
            await page.goto(url,wait_until="domcontentloaded")
            await page.locator("#assistant-toggle").click()
            await asyncio.wait_for(pending.wait(),4)
            field=page.locator("#assistant-input")
            await field.fill("保留这段草稿")
            assert await page.locator("#assistant-send").is_disabled()
            if case=="reconnect":
                await page.locator("#assistant-reconnect").click()
                history.set()
            else:
                favorites.set()
                if signed:
                    await page.wait_for_function("window.GuanlanFavorites?.username()==='fixture'")
                    assert await page.locator("#assistant-send").is_disabled()
                    assert "未登录" not in await page.locator("#assistant-history-note").inner_text()
                    history.set()
            state="当前账号" if signed else "未登录"
            await page.locator("#assistant-history-note").filter(has_text=state).wait_for()
            assert await field.input_value()=="保留这段草稿"
            assert await page.locator("#assistant-send").is_enabled()
            assert await page.locator("#assistant-reconnect").is_hidden()
            assert "chat" not in requests and not errors
            assert requests.count("conversations")== (2 if case=="reconnect" else 1)
            print(case,"· identity wait, draft and recovery passed")
        finally:
            favorites.set()
            history.set()
            await page.wait_for_timeout(100)
            await page.close()


async def resume_identity(browser, url, at=None):
    """Return during composition, including a slow guest response and a changed viewer."""
    for signed in (False,True):
        page=await browser.new_page(viewport={"width":1040,"height":820},locale="zh-CN",timezone_id="Asia/Shanghai")
        if at:
            await page.clock.install(time=at)
        page.set_default_timeout(7000)
        resumed=False
        session,history=asyncio.Event(),asyncio.Event()
        pending=asyncio.Event()
        errors,actions=[],[]
        page.on("pageerror",lambda exc:errors.append(str(exc)))

        async def account(route):
            if resumed:
                await session.wait()
            member=signed and resumed
            await route.fulfill(json={"user":{"username":"new-viewer"} if member else None,
                    "authenticated":member,"favorites":[],"csrf_token":"fixture-only"})

        async def reply(route):
            key=urlsplit(route.request.url).path.split("/")[-1]
            actions.append(key)
            if key!="conversations":
                return await route.fulfill(status=400,json={})
            if resumed:
                pending.set()
                await history.wait()
            await route.fulfill(json={"mode":"account" if resumed and signed else "guest","items":[],"viewer":"changed"})

        await page.route("**/api/account/session*",account)
        await page.route("**/api/research-assistant/**",reply)
        try:
            await page.goto(url,wait_until="domcontentloaded")
            await page.wait_for_function("window.GuanlanFavorites?.confirmedGuest()")
            await page.locator("#assistant-toggle").click()
            await page.locator("#assistant-history-note").filter(has_text="未登录").wait_for()
            field=page.locator("#assistant-input")
            await field.fill("沪深两市的成交额")
            resumed=True
            await page.evaluate("""() => {
              const el=document.querySelector('#assistant-input');
              document.getElementById('assistant-turns').append(document.createTextNode('访客测试记录'));
              el.focus({preventScroll:true});
              el.setSelectionRange(1,3);
              el.dispatchEvent(new CompositionEvent('compositionstart'));
              for (const flag of [true,false]) {
                Object.defineProperty(document,'hidden',{configurable:true,value:flag});
                Object.defineProperty(document,'visibilityState',{configurable:true,value:flag?'hidden':'visible'});
                document.dispatchEvent(new Event('visibilitychange'));
              }
              el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true}));
            }""")
            await asyncio.wait_for(pending.wait(),4)
            assert await field.is_editable() and await field.evaluate('e=>document.activeElement===e')
            assert await field.input_value()=="沪深两市的成交额"
            assert await page.locator('#assistant-send').is_disabled()
            assert "正在确认会话" in await page.locator('#assistant-history-note').inner_text()
            await field.evaluate("e=>e.dispatchEvent(new CompositionEvent('compositionend'))")
            await field.fill("沪深两市的成交额和昨天相比")
            session.set()
            if signed:
                await page.wait_for_function("window.GuanlanFavorites.username()==='new-viewer'")
                assert await page.locator('#assistant-send').is_disabled()
                history.set()
            await page.locator('#assistant-send:enabled').wait_for()
            assert await field.input_value()=="沪深两市的成交额和昨天相比"
            assert ("访客测试记录" in await page.locator('#assistant-turns').text_content())!=signed
            assert ("当前账号" in await page.locator('#assistant-history-note').inner_text())==signed
            assert not errors and set(actions)=={"conversations"},(errors,actions)
            print("resume", "changed viewer" if signed else "guest", "composition and revalidation passed")
        finally:
            history.set()
            session.set()
            await page.wait_for_timeout(100)
            await page.close()


async def visible_guide(page,target):
    """Both the reading and the original chat must be reachable, including in the top layer."""
    await page.wait_for_function("""selector=>{
      const dock=document.querySelector('#assistant-dock'), field=document.querySelector('#assistant-input');
      const hit=node=>{
        const r=node?.getBoundingClientRect();
        return r?.height>0 && r.width>0 && r.top>=-1 && r.bottom<=innerHeight+1 &&
          r.left>=-1 && r.right<=innerWidth+1 &&
          node.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
      };
      if(!dock||dock.inert||!field||field.disabled||!hit(field)||!hit(document.querySelector('#assistant-send')))return false;
      const lens=dock.querySelector('#assistant-effort .glass-nav-lens');
      if(lens?.offsetWidth){
        const a=lens.getBoundingClientRect();
        const b=dock.querySelector('#assistant-effort [aria-pressed="true"]').getBoundingClientRect();
        if(a.bottom>field.getBoundingClientRect().top||['x','y','width','height'].some(k=>Math.abs(a[k]-b[k])>1.5))return false;
      }
      const thread=document.querySelector('#assistant-thread');
      if(!hit(thread)||thread.clientHeight<20)return false;
      const mark=document.querySelector(selector);
      if(!hit(mark))return false;
      const a=mark.getBoundingClientRect(), b=dock.getBoundingClientRect();
      return a.right<=b.left+1||a.left>=b.right-1||a.bottom<=b.top+1||a.top>=b.bottom-1;
    }""",arg=target)
    assert await page.locator("#assistant-input").is_editable()
    assert await page.locator("#assistant-toggle").get_attribute("aria-expanded")=="true"


async def guided_reads(browser,url,width,at=None):
    """Reopening a saved automatic tour must not replay it. No calls reach a live chat API."""
    page=await browser.new_page(viewport={"width":width,"height":850},locale="zh-CN",timezone_id="Asia/Shanghai")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(9500)
    errors,popups,asks=[],[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("popup",lambda p:popups.append(p))
    href="/asset/?type=index&code=399006.SZ"
    card=dict(name="创业板指",code="399006.SZ",ref=1,metric="PE TTM",unit="倍",observed=3,mean=20,
              pin="2024-01-03",basis="浏览器测试序列",points=[["2024-01-02",19],["2024-01-03",23],["2024-01-05",18]],
              low=["2024-01-05",18],high=["2024-01-03",23],requested=["2024-01-02","2024-01-05"])
    target=dict(href=href,label="创业板指 · PE TTM",spot="chart",ref=1,day=card["pin"],reason="区间最高")
    answer=dict(type="answer",answer="示例数据\n\n创业板指 23 倍 [1]",
                sources=[dict(label="创业板指",ref=1,href=href,count=3)],items=[],
                progress=dict(guide={"auto":True,"targets":[target]},steps=[],elapsed_ms=25,
                              visuals=dict(layout="metrics",heading="测试区间",charts=[card])))
    ident="a"*32
    async def reply(route):
        path=urlsplit(route.request.url).path
        if path.endswith("/session"):
            return await route.fulfill(json=dict(user={"username":"fixture"},authenticated=True,favorites=[],csrf_token="mock"))
        if path.endswith("/conversations"):
            return await route.fulfill(json=dict(mode="account",viewer="mock",items=[dict(id=ident,title="定位测试",turn_count=1+len(asks))]))
        if path.endswith("/"+ident):
            return await route.fulfill(json=dict(id=ident,count=1,summarized=0,turns=[dict(question="标出最高点",**answer)]))
        if not path.endswith("/chat"):
            return await route.fulfill(json={})
        q=route.request.post_data_json["question"]
        asks.append(q)
        event={**answer,"conversation":{"id":ident,"count":1+len(asks)}}
        if "测试地址" in q:
            targets=[dict(spot="page",label="无效",href=h) for h in ("/account/","/admin/","https://www.gov.cn","//example.com","/../admin/")]
            event.update(progress=dict(guide=dict(auto=True,targets=targets)),open=["/admin/","https://www.gov.cn"])
        await route.fulfill(content_type="application/x-ndjson",body=json.dumps(event,ensure_ascii=False)+"\n")
    try:
        await page.route("**/api/account/session*",reply)
        await page.route("**/api/research-assistant/**",reply)
        await page.add_init_script("sessionStorage.setItem('guanlan.assistant.conversation','"+ident+"')")
        await page.goto(url,wait_until="domcontentloaded",timeout=47000)
        await page.locator("#assistant-toggle").click()
        turn=page.locator(".assistant-turn").first
        await turn.locator(".ag-open").wait_for()
        await page.wait_for_timeout(160)
        assert not await page.locator("dialog.cycle-dialog[open],.ag-mark").count() and not asks
        await turn.locator(".ag-open").click()
        dialog=page.locator("dialog.ag-reader[open]")
        async def verify():
            await dialog.locator(".ag-jump").wait_for()
            await visible_guide(page,"dialog.ag-reader[open] .ag-jump")
            field=page.locator("#assistant-input")
            await field.click()
            await field.fill("返回后继续编辑")
            day=dialog.locator(".cy-readout time")
            assert await day.inner_text()==card["pin"]
            assert await dialog.locator("input[type=date]").first.input_value()=="2024-01-02"
            assert await dialog.locator(".ag-anchor").count()==1
            assert await dialog.evaluate("n=>n.scrollWidth<=n.clientWidth+1")
            await dialog.locator(".cy-extremes button").last.click()
            assert await day.inner_text()=="2024-01-05"
            await dialog.locator(".ag-jump").click()
            assert await day.inner_text()==card["pin"]
            await dialog.locator(".cy-back").click()
            await dialog.wait_for(state="hidden")
            assert await field.is_editable() and await field.input_value()=="返回后继续编辑"
        await verify()
        async def ask(q):
            await page.fill("#assistant-input",q)
            await page.locator("#assistant-send").click()
        await ask("打开创业板指近五年市盈率并标出最高点")
        await verify()
        await ask("打开测试地址")
        await page.locator(".assistant-turn").nth(2).locator(".assistant-answer").wait_for()
        await page.wait_for_timeout(190)
        assert not await page.locator(".assistant-turn").nth(2).locator(".ag-open").count()
        assert not popups and not errors and len(asks)==2 and page.url==url,(errors,page.url)
        print(f"{width}px · passed · one-shot guide, precise pin, range, return and destination filter")
    finally:
        await page.close()


async def streamed_progress(browser,url,width,at=None):
    """Deliver one NDJSON event at a time so the intermediate UI is observable."""
    page=await browser.new_page(viewport={"width":width,"height":800},locale="zh-CN",
                                timezone_id="Asia/Shanghai",reduced_motion="no-preference",service_workers="block")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(9000)
    errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    async def send():
        await page.fill("#assistant-input","核对测试序列的日期与口径")
        await page.locator("#assistant-send").click()
        await page.locator(".assistant-progress.is-working").wait_for()
        await page.wait_for_function("() => !!window.pushStep")
    async def emit(**event):
        await page.evaluate("event=>window.pushStep(event)",event)
    try:
        await page.route("**/api/research-assistant/**",lambda route:route.fulfill(json={"mode":"guest","items":[]}))
        await page.goto(url,wait_until="domcontentloaded",timeout=47000)
        await page.evaluate("""() => {
          const original=window.fetch;
          window.fetch=(url,init)=>{
            if(url!=='/api/research-assistant/chat')return original(url,init);
            return Promise.resolve(new Response(new ReadableStream({start(controller){
              window.pushStep=event=>{
                controller.enqueue(new TextEncoder().encode(JSON.stringify(event)+'\\n'));
                if(event.type==='answer'){controller.close();window.pushStep=null;}
              };
              init.signal.addEventListener('abort',()=>controller.error(init.signal.reason),{once:true});
            }}),{headers:{'Content-Type':'application/x-ndjson'}}));
          };
        }""")
        await page.locator("#assistant-toggle").click()
        await send()
        wave="() => getComputedStyle(document.querySelector('.assistant-progress.is-working summary'),'::before').animationName"
        await page.wait_for_function(f"() => ({wave})()==='assistant-wave'")
        assert await page.locator(".assistant-progress.is-working").evaluate(
            "n=>n.getAnimations({subtree:true}).every(a=>Number.isFinite(a.effect.getTiming().iterations))")
        await emit(type="step",label="选择研究工具")
        await page.locator(".assistant-stage").filter(has_text="选择研究工具").wait_for()
        for name in ("半导体设备","CPO"):
            await emit(type="step",label="已读取",detail=name)
        await emit(type="step",label="核对日期",detail="核对公开资料的日期和口径"*8)
        await page.locator(".assistant-stage small").filter(has_text="公开资料").wait_for()
        assert await page.locator(".assistant-progress-note>span").all_text_contents()==["已读取 半导体设备","已读取 CPO"]
        assert await page.locator("#assistant-thread").evaluate("n=>n.scrollWidth<=n.clientWidth+1")
        await page.locator(".assistant-progress summary").click()
        assert await page.locator(".assistant-steps li:visible").count()==4
        await emit(type="answer",answer="核对完成。",sources=[],progress={"elapsed_ms":500})
        await page.locator(".assistant-answer").wait_for()
        pending=".assistant-progress:is(.is-working,[open]),.assistant-stage,.assistant-progress-note,.assistant-steps .working"
        assert not await page.locator(pending).count()
        assert "分析过程 4 步" in await page.locator(".assistant-progress summary").inner_text()
        await page.emulate_media(reduced_motion="reduce")
        await send()
        await emit(type="step",label="整理回答")
        await page.locator(".assistant-stage").filter(has_text="整理回答").wait_for()
        assert await page.evaluate(wave)=="none"
        await page.locator("#assistant-stop").click()
        await page.locator(".assistant-error").filter(has_text="已停止等待").wait_for()
        assert not await page.locator(pending).count() and not errors,errors
        print(f"{width}px · passed · streamed steps, disclosure, answer, reduced motion and cancellation")
    finally:
        await page.close()


async def guided_motion(browser,url,width,at=None):
    """Exercise the published market card. Only the assistant's reply is synthetic."""
    page=await browser.new_page(viewport={"width":width,"height":850},locale="zh-CN",
                                timezone_id="Asia/Shanghai",reduced_motion="no-preference",service_workers="block")
    await page.clock.install(time=at)
    page.set_default_timeout(15000)
    errors,asks=[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    target=dict(href="/#overview",label="全市场市净率",spot="pb")
    question="请帮我定位全市场市净率"

    async def reply(route):
        if not urlsplit(route.request.url).path.endswith("/chat"):
            return await route.fulfill(json={"mode":"guest","items":[]})
        asks.append(route.request.post_data_json["question"])
        event=dict(type="answer",answer="已找到全市场市净率。",items=[],sources=[],
                   progress=dict(guide=dict(auto=True,targets=[target]),steps=[],elapsed_ms=20))
        await route.fulfill(content_type="application/x-ndjson",body=json.dumps(event)+"\n")

    async def start(interrupt=False):
        # Reset the initial category even if the previous run left PB selected.
        await page.locator("#fundamental-group-0").click()
        if not interrupt:
            await page.locator("#fundamental-scope-index").click()
            await page.locator('#fundamental-scope-market[aria-pressed=false]').wait_for()
        await page.evaluate("scrollTo({top:0,behavior:'instant'})")
        await page.locator("#assistant-toggle").click()
        await page.fill("#assistant-input",question)
        await page.evaluate("interrupt=>window.guideProbe={interrupt,events:[],positions:[],dock:[]}",interrupt)
        await page.locator("#assistant-send").click()

    async def finish():
        await visible_guide(page,'#fundamental-pb.ag-mark[aria-pressed=true]')
        result=await page.evaluate("() => {const trace=window.guideProbe; window.guideProbe=null; return trace;}")
        assert not result.get("lostDock") and not await page.locator(".ag-preview").count(),result
        if width>=1180:
            # Check the actual guided layout, both animated and reduced.
            assert await page.evaluate('''() => {
                const box=selector=>document.querySelector(selector).getBoundingClientRect();
                const bar=box('.topbar'),pane=box('#overview-indices');
                const stacked=pane.width<800;
                return Math.abs(bar.left-box('.sidebar').right)<1.1 && Math.abs(bar.top)<1 &&
                  bar.right<=box('#assistant-dock').left+1 && box('.market-search').width>=130 &&
                  Math.abs(bar.right-box('.main-wrap').right)<1 &&
                  (!stacked||box('#overview-trend').width>=pane.width-2) &&
                  document.documentElement.scrollWidth<=innerWidth;
            }'''),(width,"assistant rail alignment")
        await page.locator(".ag-return").click()
        await page.wait_for_function("""() => scrollY<3 && !document.querySelector('.ag-strip,.ag-mark')
          && document.querySelector('#assistant-toggle').getAttribute('aria-expanded')==='true'""")
        return result

    try:
        await page.route("**/api/research-assistant/**",reply)
        await page.goto(urlsplit(url)._replace(query="",fragment="overview").geturl(),
                        wait_until="domcontentloaded",timeout=47000)
        await page.locator("#fundamental-scope-market").click()
        # Sample rendered frames, not just class mutations. Use delegation because a
        # scope change or a quote refresh can replace the button before its click.
        await page.evaluate("""() => {
          document.addEventListener('click',e=>{
            const b=e.target.closest('#market-fundamentals button');
            if(b)window.guideProbe?.events.push('click '+b.id+' '+b.getAttribute('aria-pressed'));
          },true);
          function frame(){
            requestAnimationFrame(frame);
            const run=window.guideProbe;
            if(!run)return;
            const dock=document.querySelector('#assistant-dock');
            if(!dock||dock.inert||!dock.getClientRects().length)run.lostDock=true;
            else if(run.dock.length<110){
              const {left,top,width,height}=dock.getBoundingClientRect();
              run.dock.push([left,top,width,height].map(Math.round));
            }
            // Count only the initial trip. Later one-off layout corrections
            // between scope, category and metric must not pass as a glide.
            if(run.events.length<2 && run.positions.at(-1)!==scrollY)run.positions.push(scrollY);
            const b=document.querySelector('.ag-open.ag-preview,#market-fundamentals button.ag-preview');
            if(!b)return;
            const r=b.getBoundingClientRect();
            if(!r.height||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth)return;
            if(b.id&&!b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)))return;
            const name='preview '+(b.id||'open');
            if(!run.events.includes(name))run.events.push(name);
            if(run.interrupt && b.id==='fundamental-group-2' && document.querySelector('.ag-strip')){
              run.interrupted=true;
              b.dispatchEvent(new WheelEvent('wheel',{bubbles:true,deltaY:60}));
            }
          }
          requestAnimationFrame(frame);
        }""")
        controls=["fundamental-scope-market","fundamental-group-2","fundamental-pb"]
        clicks=["click "+key+" false" for key in controls]
        await start()
        trace=await finish()
        assert trace["events"]==["preview open"]+[event for key,click in zip(controls,clicks)
                                                   for event in ("preview "+key,click)],trace
        # At compact widths the same chat surface travels to the bottom.
        # Confirm intermediate rectangles are actually painted, not just the
        # expected final CSS class or an animation object.
        if width < 1180:
            assert len(set(map(tuple,trace["dock"])))>=4,trace
        positions=trace["positions"]
        assert len({y for y in positions if 0<y<positions[-1]})>=3,trace

        await page.locator("#assistant-close").click()
        await start(interrupt=True)
        await page.wait_for_function("() => window.guideProbe.interrupted")
        await page.locator(".ag-strip").wait_for(state="detached")
        # Advance past the pending highlight so a stale delayed click cannot go unnoticed.
        await page.clock.fast_forward(1500)
        assert await page.evaluate("window.guideProbe.events")==["preview open","preview fundamental-group-2"]
        assert not await page.locator(".ag-mark,.ag-preview,.ag-strip").count()
        assert await page.locator("#fundamental-group-2").get_attribute("aria-pressed")=="false"
        assert await page.locator("#assistant-input").is_editable()
        await page.locator("#assistant-close").click()

        await page.emulate_media(reduced_motion="reduce")
        await start()
        quiet=await finish()
        assert quiet["events"]==clicks,quiet
        assert await page.evaluate("""() => {
          const el=document.querySelector('#assistant-input');
          const hidden=flag=>{
            if(flag)Object.defineProperty(document,'hidden',{value:true,configurable:true});
            else delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));
          };
          el.focus({preventScroll:true});
          el.value='保留这段草稿';
          el.setSelectionRange(1,4,'backward');
          hidden(true);
          const stopped=el!==document.activeElement||matchMedia('(pointer:coarse)').matches;
          hidden(false);
          const kept=el===document.activeElement&&el.selectionStart===1&&el.selectionEnd===4&&el.value==='保留这段草稿';
          el.dispatchEvent(new CompositionEvent('compositionstart'));
          hidden(true);
          const composing=el===document.activeElement;
          hidden(false);
          el.dispatchEvent(new CompositionEvent('compositionend'));
          return kept&&stopped&&composing;
        }""")
        assert asks==[question]*3 and not errors,(asks,errors)
        print(f"{width}px · passed · assistant preview, scroll frames, selection, return, interruption and reduced motion")
    finally:
        await page.close()


async def guided_reports(browser,url,width,at=None):
    """Send real browser payloads to the local guide parser. No account or model calls."""
    root=Path(__file__).resolve().parents[1]
    for path in (root,root/"deploy"/"tencent-preview"):
        if str(path) not in sys.path:
            sys.path.insert(0,str(path))
    from pipeline.calendar import shanghai_now
    from research_assistant import chat,parse_request
    from research_assistant_skills import Published

    now=shanghai_now(at)
    # The first report under a popular topic is deliberately older than the
    # newest item across the library. A search also starts us on a later page.
    rows=[dict(id=f"{i+1:024x}",date=(now.date()-timedelta(days=i)).isoformat(),
               title=f"旧版样本 {i}" if i else "全站首篇 · 行业月报 · 标题较长时导航、输入框和关闭键仍应完整可见",sectors=["历史"] if i else ["综合"])
          for i in range(6)]
    base=dict(schema_version=1,source="primary_research_reports")
    first=rows[0]
    index=dict(**base,count=len(rows),page_size=2,page_count=3,revision="test",summarized_count=1,
               latest=first["date"],earliest=rows[-1]["date"],first_page=rows[:2],
               groups=[dict(name="历史",reports=rows[1:4])])
    files={"index.json":index,"search.json":dict(**base,revision="test",reports=rows),
           f"items/{first['id']}.json":dict(**base,report=first,summary={"text":"浏览器验收样本。"})}
    page=await browser.new_page(viewport={"width":width,"height":850},locale="zh-CN",timezone_id="Asia/Shanghai",
                                is_mobile=width<600,has_touch=width<600,service_workers="block")
    if at:
        await page.clock.install(time=at)
    page.set_default_timeout(15000)
    errors,posts=[],[]
    page.on("pageerror",lambda e:errors.append(str(e)))

    def no_model(*args,**kwargs):
        raise AssertionError("A guide must not call the model")

    async def reports(route):
        path=urlsplit(route.request.url).path.removeprefix("/data/reports/")
        await route.fulfill(json=files.get(path,{}))

    verified=asyncio.Event()
    async def reply(route):
        if not urlsplit(route.request.url).path.endswith("/chat"):
            if urlsplit(page.url).path=="/reports/":
                await verified.wait()
            if urlsplit(route.request.url).path.endswith("/session"):
                return await route.fulfill(json=dict(authenticated=False,favorites=[]))
            return await route.fulfill(json={"mode":"guest","items":[]})
        packet=parse_request(route.request.post_data)
        posts.append(packet)
        events=[]
        chat(packet,None,lambda kind,**data:events.append(dict(type=kind,**data)),
             now=now,model=no_model,snapshots=lambda t:Published(t,state,state/"site"))
        await route.fulfill(content_type="application/x-ndjson",body="".join(json.dumps(e)+"\n" for e in events))

    async def ask(question,selector):
        # No launcher clicks, closing the old guide or setting the route between turns.
        field=page.locator("#assistant-input")
        await field.click()
        await field.fill(question)
        await page.locator("#assistant-send").click()
        if selector.startswith("#report-title"):
            await page.wait_for_url("**/reports/?id=*",wait_until="domcontentloaded")
            await page.wait_for_function("""()=>{
              const el=document.querySelector('#assistant-thread[data-resuming]');
              return el&&getComputedStyle(el,'::before').content.includes('恢复对话');
            }""")
            assert await page.locator("#assistant-dock").is_visible()
            assert not await page.locator("#assistant-welcome").is_visible()
            assert not await page.locator(".assistant-question").count()
            verified.set()
            await page.locator("#assistant-thread[data-resuming]").wait_for(state="detached")
        await visible_guide(page,selector)
        assert await page.locator(".ag-mark").count()==1
        assert await page.locator(".assistant-question").last.inner_text()==question

    async def latest():
        await ask("带我看看最新研报","#report-results .report-timeline .report-link.ag-mark")
        link=page.locator("#report-results .report-timeline .report-link").first
        assert urlsplit(page.url).fragment=="reports"
        assert await link.evaluate("n=>n.classList.contains('ag-mark')")
        assert await page.evaluate("document.activeElement!==document.querySelector('#assistant-input')")
        assert await page.locator("#assistant-input").is_editable()
        assert await link.locator("strong").inner_text()==first["title"].replace(" · "," ")
        assert not await page.locator("#report-search").input_value()
        assert await page.locator('#report-results [aria-current="page"]').inner_text()=="1"

    with TemporaryDirectory() as folder:
        state=Path(folder)
        for name,payload in files.items():
            path=state/"site"/"reports"/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(payload),encoding="utf-8")
        try:
            await page.route("**/data/reports/**",reports)
            await page.route("**/api/research-assistant/**",reply)
            await page.route("**/api/account/session*",reply)
            await page.goto(urlsplit(url)._replace(query="",fragment="reports").geturl(),
                            wait_until="domcontentloaded",timeout=47000)
            await page.locator("#report-search").fill("旧版样本")
            await page.locator('#report-results.is-filtered button[aria-label="第 2 页"]').click()
            await page.locator('#report-results .report-list strong').filter(has_text="旧版样本 3").wait_for()
            await page.locator("#assistant-toggle").click()
            await latest()
            await ask("请帮我定位全市场市净率",'#fundamental-pb.ag-mark[aria-pressed=true]')
            await latest()
            if at:
                await page.clock.fast_forward(4000)
                dock=page.locator("#assistant-dock")
                box=await dock.bounding_box()
                await page.clock.fast_forward(123000)
                await page.locator(".ag-mark").wait_for(state="detached")
                assert await dock.bounding_box()==box and await page.locator(".ag-return").is_visible()
            assert await page.locator(".assistant-turn").count()==3
            await ask("带我看看最新一篇研报","#report-title.ag-mark[data-loaded]")
            assert urlsplit(page.url).query=="id="+first["id"]
            assert await page.locator("#report-title").inner_text()==first["title"].replace(" · "," ")
            assert await page.locator(".assistant-turn").count()==4
            assert await page.locator("#assistant-dock").evaluate("""dock=>{
              const r=dock.getBoundingClientRect();
              return dock.scrollWidth<=dock.clientWidth+1&&['#assistant-close','.ag-exit','#assistant-send'].every(sel=>{
                const node=dock.querySelector(sel),b=node.getBoundingClientRect();
                return b.left>=r.left&&b.right<=r.right&&node.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
              });
            }""")
            if at:
                # Past the two-minute mark the reading pane must not jump back
                # over the article, including across a hidden tab interval.
                await page.clock.fast_forward(4000)
                dock=page.locator("#assistant-dock")
                box=await dock.bounding_box()
                await page.evaluate("""()=>{
                  Object.defineProperty(document,'hidden',{value:true,configurable:true});
                  document.dispatchEvent(new Event('visibilitychange'));
                }""")
                await page.clock.fast_forward(123000)
                assert await page.locator("#report-title.ag-mark").count()==1
                assert await dock.bounding_box()==box
                await page.evaluate("""()=>{
                  delete document.hidden;
                  document.dispatchEvent(new Event('visibilitychange'));
                }""")
                await page.locator(".ag-mark").wait_for(state="detached")
                assert await dock.bounding_box()==box and await page.locator(".ag-return").is_visible()
                assert await page.locator(".assistant-turn").count()==4
            await page.locator("#assistant-input").click()
            await page.fill("#assistant-input","继续核对摘要")
            assert await page.locator("#assistant-send").is_enabled()
            assert [p["page_context"]["page"] for p in posts]==["reports","reports","overview","reports"]
            assert posts[-1]["history"][-2]["text"]=="带我看看最新研报"
            assert not errors,errors
            print(f"{width}px · passed · latest report, filter and page reset, consecutive guides and reader handoff")
        finally:
            verified.set()
            await page.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Overview URL of a workbench with published data")
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--chrome",default=os.environ.get("CHROME_BIN"))
    parser.add_argument("--at",type=datetime.fromisoformat,help="fixed start for a dated loopback fixture")
    args = parser.parse_args()
    if args.at and (not args.at.tzinfo or urlsplit(args.url).hostname not in {"localhost","127.0.0.1","::1"}):
        parser.error("--at requires a loopback fixture and an explicit timezone")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True,executable_path=args.chrome)
        try:
            for width in (1440,390):
                await check(browser,args.url,width,args.screens,args.at)
                await report_lookup(browser,args.url,width,args.screens,args.at)
                await guided_reads(browser,args.url,width,args.at)
                await streamed_progress(browser,args.url,width,args.at)
                await guided_motion(browser,args.url,width,args.at)
                await guided_reports(browser,args.url,width,args.at)
            for signed_in in (False, True):
                await quick_reads(browser,args.url,signed_in,args.at)
            await identity_recovery(browser,args.url,args.at)
            await resume_identity(browser,args.url,args.at)
        finally:
            await browser.close()


if __name__=="__main__":
    asyncio.run(main())
