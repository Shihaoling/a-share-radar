"""Browser + real, isolated account handler. No live accounts or external writes."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from socketserver import UnixStreamServer
from threading import Thread
from urllib.parse import urlsplit
import argparse
import json
import os
import secrets
import sys

from playwright.sync_api import sync_playwright,expect
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"tests"),str(root/"deploy/tencent-preview"),str(root)]
from test_cloud_account_service import UnixConnection,Accounts,Handler


def check(browser,url,width,screens):
    with TemporaryDirectory(dir="/tmp") as temp:
        state=Path(temp)
        snapshot=state/"quote-output"
        snapshot.mkdir()
        (snapshot/"daily-market.json").write_text(json.dumps({"schema_version":1,"source":"sxdata_daily","bars":{
            "sh000001":{"2026-12-11":{"date":"2026-12-11","change_pct":-0.646,"complete":True}}}}))
        socket=state/"site.sock"
        server=UnixStreamServer(str(socket),Handler)
        server.accounts=Accounts(state/"account"/"accounts.sqlite3")
        thread=Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True)
        thread.start()
        cookie=""
        def account(path,method="GET",body=None,csrf=None):
            nonlocal cookie
            headers={"Host":urlsplit(url).netloc,"Cookie":cookie,"Origin":url.rstrip("/")}
            if method=="POST":
                headers.update({"Content-Type":"application/json","X-CSRF-Token":csrf})
            with closing(UnixConnection(socket)) as conn:
                conn.request(method,path,body,headers)
                response=conn.getresponse()
                if receipt:=response.getheader("Set-Cookie"):
                    cookie=receipt.split(";")[0]
                return response.status,json.loads(response.read())
        errors=[]
        calls=[]
        def route(r):
            req=r.request
            dest=urlsplit(req.url)
            if dest.path.startswith("/api/account/"):
                calls.append(dest.path)
                status,result=account(dest.path+("?"+dest.query if dest.query else ""),req.method,req.post_data_buffer,
                                      req.headers.get("x-csrf-token"))
                if dest.path.endswith("session") or dest.path.endswith("watch"):
                    assert "PRIVATE-MEMO" not in str(result)
                return r.fulfill(status=status,json=result,headers={"Cache-Control":"private, no-store"})
            if req.method!="GET":
                return r.abort()
            return r.continue_()
        ctx=browser.new_context(viewport={"width":width,"height":880},locale="zh-CN",timezone_id="Asia/Shanghai")
        ctx.route("**/*",route)
        p=ctx.new_page()
        p.set_default_timeout(7000)
        p.on("pageerror",lambda e:errors.append(str(e)))
        def signed():
            return account("/api/account/session")[1]
        def save_star(kind,code,name):
            data=json.dumps(dict(kind=kind,code=code,name=name,saved=True))
            assert account("/api/account/favorites","POST",data,signed()["csrf_token"])[0]==200
        def shot(label,page=p):
            if screens:
                screens.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=screens/f"{label}-{width}.png")
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        try:
            p.goto(url+"account/",wait_until="commit")
            p.locator("#register-tab").click()
            p.locator("#username").fill("account-qa")
            p.locator("#password").fill(secrets.token_urlsafe(19))
            p.locator("#submit").click()
            p.locator("#open-layout").wait_for()
            save_star("index","000001.SH","上证指数")
            save_star("sector","881121R.TI","半导体设备")
            save_star("stock","600000.SH","浦发银行")
            save_star("fund","000001.OF","华夏成长")
            p.reload(wait_until="commit")
            p.locator('[aria-label="整理 华夏成长"]').click()
            expect(p.locator("#threshold-fields")).not_to_be_visible()
            p.keyboard.press("Escape")
            p.locator('[aria-label="整理 上证指数"]').click()
            p.locator("#favorite-folder").fill("市场观察")
            p.locator("#favorite-note").fill("PRIVATE-MEMO <a> \n第二行")
            p.locator("#favorite-pinned").check()
            p.locator("#alert-threshold").fill("0.3")
            shot("editor")
            p.locator("#favorite-settings button[type=submit]").click()
            expect(p.locator("#favorite-list li").first).to_contain_text("PRIVATE-MEMO")
            assert not p.locator(".favorite-copy p a").count()
            p.reload(wait_until="commit")
            expect(p.locator("#favorite-list li").first).to_contain_text("市场观察")
            shot("list")
            p.locator("#collection-query").fill("memo")
            expect(p.locator("#favorite-list li")).to_have_count(1)
            p.locator("#collection-query").fill("")
            p.locator("#collection-folder").select_option(label="市场观察")
            expect(p.locator("#favorite-list li")).to_have_count(1)
            p.locator("#open-layout").click()
            p.locator('[aria-label="上移市场风向标"]').click()
            p.locator('input[data-section="calendar"]').uncheck()
            shot("layout")
            p.locator("#layout-settings button[type=submit]").click()
            expect(p.locator("#layout-editor")).not_to_be_visible()
            main=ctx.new_page()
            main.set_default_timeout(8000)
            main.on("pageerror",lambda e:errors.append(str(e)))
            main.goto(url,wait_until="commit")
            main.locator(".watch-cell").wait_for()
            expect(main.locator(".watch-cell")).to_contain_text("上证指数")
            expect(main.locator(".watch-cell")).to_contain_text("2026-12-11")
            assert not main.locator(".watch-cell.is-triggered").count()
            assert not main.locator('[data-overview-section="calendar"]').count()
            main.locator('[data-overview-section="compass"]').first.wait_for()
            assert main.locator('[data-overview-section]').first.get_attribute("data-overview-section")=="compass"
            assert "PRIVATE-MEMO" not in main.evaluate("JSON.stringify(window.GuanlanAssistantPage())")
            main.locator(".watch-cell").evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            shot("home",main)
            p.bring_to_front()
            p.locator("#open-layout").click()
            p.locator("#layout-reset").click()
            p.locator("#layout-settings button[type=submit]").click()
            expect(p.locator("#layout-editor")).not_to_be_visible()
            main.bring_to_front()
            main.locator('[data-overview-section="calendar"]').first.wait_for()
            p.bring_to_front()
            p.locator("#logout").click()
            p.locator("#login-tab").wait_for()
            expect(p.locator(".favorite-copy")).to_have_count(0)
            assert not p.locator("#favorite-note").input_value()
            main.bring_to_front()
            expect(main.locator(".watch-cell")).to_have_count(0)
            assert not errors,errors
            print(width,"session, notes, pins, alerts, layout, logout cleared",calls.count("/api/account/watch"),"watch GETs")
        except Exception:
            print("page errors",errors,"recent paths",calls[-8:])
            if len(ctx.pages)>1:
                print(ctx.pages[1].evaluate("({prefs:window.GuanlanFavorites.workspace(),blocks:Array.from(document.querySelectorAll('[data-overview-section]'),x=>x.dataset.overviewSection)})"))
            if screens:
                screens.mkdir(parents=True,exist_ok=True)
                p.screenshot(path=screens/f"failure-{width}.png")
            raise
        finally:
            ctx.close()
            server.shutdown()
            server.server_close()
            thread.join(2)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--width",type=int,nargs="+",default=[1440,390,320,768])
    ap.add_argument("--screens",type=Path)
    args=ap.parse_args()
    if urlsplit(args.url).hostname not in ("localhost","127.0.0.1"):
        ap.error("Use a local staging site")
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.environ.get("CHROME_BIN"))
        for width in args.width:
            check(browser,args.url,width,args.screens)
        browser.close()
