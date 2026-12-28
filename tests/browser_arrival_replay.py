"""Optional full-browser test on loopback only. Use python3 -B tests/browser_arrival_replay.py."""
from contextlib import contextmanager
from datetime import datetime,timezone,timedelta
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.build_workbench import build
from scripts.measure_arrival import browser, isolated_context, open_probe, results, summary

ZONE=timezone(timedelta(hours=8))


class Fixture:
    def __init__(self,clock,output,integrity):
        self.epoch=datetime.fromisoformat(clock+"+08:00").timestamp()
        self.shift=self.epoch-time.time()
        self.day=clock[:10]
        self.files={"/assets/"+p.name:p.read_bytes() for p in (output/"assets").iterdir()}
        for name in ('overview-panels.js','section-pages.css','delivery-time.js'):
            self.files['/'+name]=(ROOT/'web'/name).read_bytes()
        self.files["/"]=(output/"index.html").read_bytes().replace(
            b"<head>",b'<head><meta name="radar-live-quotes" content="sxdata">',1)
        self.policy="default-src 'self'; script-src 'self' '"+integrity+"'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        self.step=0
        self.mode="initial"

    def stamp(self,delta):
        return datetime.fromtimestamp(self.epoch+delta,ZONE).isoformat()

    def document(self,path):
        common={"schema_version":1,"trade_date":self.day}
        if path=="/data/live-quotes.json":
            price=3210.12+self.step-int(self.mode=="no-price-change")
            stamp=self.stamp(-80 if self.mode=="same-time" else -80+5*self.step)
            item={"id":"sh000001","name":"合成指数","market":"CN","price":price,"provider":"stock_api",
                  "quote_timestamp":stamp,"quote_date":self.day,"timestamp_quality":"source_reported","change_pct":.4}
            return dict(common,source="sxdata_relay",market=[item],sectors=[],generated_at=self.stamp(-30+self.step),
                        collector={"checked_at":self.stamp(-30+self.step),"session":"trading"})
        if path=="/data/cloud-news.json":
            rows=[]
            for n in range(-self.step if self.mode!="analysis" else 0,12):
                stamp=self.day if self.mode=="date-only" and n<0 else self.stamp(-2100-60*n)
                if self.mode=="minute-only" and n<0:
                    stamp=stamp[:16]
                rows.append({"title":"合成消息 "+str(n),"id":"synthetic-"+str(n),"source":"测试来源",
                             "published_at":stamp,"credibility":"official","summary":"合成数据"})
            return dict(common,source="tencent_news",articles=rows,news_digest={"date":self.day,"summary":"合成摘要"})
        if path in ("/data/workspace-view.json","/data/overview-view.json","/data/dashboard.json"):
            return dict(common,generated_at=self.stamp(-15),market=[],sectors=[],news=[])
        if path=="/data/analytics.json":
            return {}


@contextmanager
def loopback(fixture):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_GET(self):
            path=urlsplit(self.path).path
            packet=fixture.document(path)
            body=fixture.files.get(path)
            mime="text/html" if path=="/" else "text/css" if path.endswith(".css") else "application/javascript"
            active=path in ("/data/live-quotes.json","/data/cloud-news.json")
            if active:
                time.sleep(.045)
            if packet is not None:
                body=json.dumps(packet).encode()
                mime="application/json"
            instant=time.time()+fixture.shift
            mode=fixture.mode
            self.send_response_only(200 if body is not None else 404)
            self.send_header("Date",formatdate(instant+(600 if active and mode=="bad-clock" else 0),usegmt=True))
            self.send_header("Cache-Control","no-cache")
            if body is not None:
                self.send_header("Content-Type",mime+"; charset=utf-8")
            if path=="/":
                self.send_header("Content-Security-Policy",fixture.policy)
            if active:
                self.send_header("ETag",f'"synthetic-{fixture.step}"')
                if mode!="missing":
                    self.send_header("Last-Modified",formatdate(instant-(750 if mode=="stale" else 5),usegmt=True))
                if mode=="cached":
                    self.send_header("Age","40")
            self.end_headers()
            if body is not None:
                self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        runner=Thread(target=server.serve_forever,daemon=True)
        runner.start()
        try:
            yield "http://127.0.0.1:"+str(server.server_port)
        finally:
            server.shutdown()
            runner.join()


def check(chrome,output,integrity,clock,kind,group):
    fixture=Fixture(clock,output,integrity)
    with loopback(fixture) as origin:
        context=isolated_context(chrome,origin)
        # Only the wall date moves. Both animation frames and the network use
        # Chromium's real monotonic clock and the real compiled UI.
        context.add_init_script("""(()=>{
          const Base=Date,shift="""+str(round(fixture.shift*1000))+""";
          window.Date=class extends Base{
            constructor(...a){super(...(a.length?a:[Base.now()+shift]));}
            static now(){return Base.now()+shift;}
          };
        })()""")
        page=open_probe(context,origin,kind)
        page.wait_for_timeout(350)
        reports=[]
        if kind=='quote':
            page.locator('#overview-industries').wait_for(state='attached',timeout=4000)
            page.evaluate("() => {window.stableParts=['index-rail','market-search','overview-industries'].map(id=>document.getElementById(id))}")
        def exercise(mode,expected):
            fixture.mode=mode
            if mode!="etag":
                fixture.step+=1
            page.evaluate("""async ([news,mode])=>{
               const feed=feeds.find(f=>f.key===(news?'cloudNews':'liveQuotes'));
               if(mode==='manual')await refreshFeed(feed);
               else await scheduledFeed(feed);
             }""",[kind=="news",mode])
            page.wait_for_timeout(220)
            rows=results(page)
            if kind=='quote':
                # Live ticks can update industry prices, but the index scroller and
                # the global search must not be replaced during that operation.
                assert page.evaluate('() => stableParts.slice(0,2).every(node=>node?.isConnected)&&!!stableParts[2]'),mode
            assert len(rows)==int(expected),(group,mode,"unexpected count",len(rows))
            if rows:
                values=rows[0].split(".")
                assert values[0]==group and 4<=int(values[2])<=6 and int(values[3])>=3,values
                assert (values[1]=="x")== (mode=="minute-only"),values
                reports.extend(rows)
        exercise("etag",False)
        exercise("same-time" if kind=="quote" else "analysis",False)
        if kind=="quote":
            exercise("no-price-change",False)
        exercise("new",True)
        for mode in ("manual","stale","missing","bad-clock","cached"):
            exercise(mode,False)
        if kind=="news":
            page.locator(".news-list .news-title").first.evaluate(
                "node=>node.scrollIntoView({block:'center',behavior:'instant'})")
            # A date-only item sorts off page one. A visible title without
            # second precision can still measure delivery but not source delay.
            exercise("date-only",False)
            page.locator(".news-list .news-title").first.evaluate(
                "node=>node.scrollIntoView({block:'center',behavior:'instant'})")
            exercise("minute-only",True)
        context.close()
        return reports


def main():
    with TemporaryDirectory() as folder, sync_playwright() as engine:
        out=Path(folder)
        manifest=build(out)
        chrome=browser(engine,local=True)
        try:
            rows=[]
            for kind,day,group in [("quote","2026-12-18T10:00:00","qi"),
                                   ("news","2026-12-18T14:00:00","ni"),
                                   ("quote","2026-12-18T15:01:00","qo"),
                                   ("news","2026-12-19T10:00:00","no")]:
                rows.extend(check(chrome,out,manifest["assets"]["early"]["integrity"],day,kind,group))
            print(json.dumps({"visible_updates":len(rows),"buckets_ms":summary(rows)}))
        finally:
            chrome.close()


if __name__=="__main__":
    main()
