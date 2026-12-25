"""Single, bounded HTTP/1.1 session for the exchange-wide order-flow reader.

No cookies, redirects or user input. Reuse an accepted TLS socket for both
public JSON resources. systemd still owns the schedule and recovers a failed
worker at the following slot. A new process is started for each half-day.
"""
from datetime import time, timedelta
from http.client import HTTPSConnection, HTTPException
from urllib.parse import urlsplit
import zlib
import order_h5 as h5
import index_orders
import index_order_minutes as repairs
import select
import time as timer

import order_flows as flow
from order_push import LIVE


class Client:
    def __init__(self, factory=HTTPSConnection):
        self.factory=factory
        self.connection=None
        self.cooldown=0
        self.success=0
        self.index_inputs={}
        self.exchanges=None
        self.minute_inputs={}
        self.next_batch=0
        self.batch_failures=0

    def close(self):
        if self.connection is not None:
            self.connection.close()
        self.connection=None

    joint_quotes=True

    def start_slot(self):
        # Take the shared gross snapshot first. A slow minute/day endpoint
        # must not move the six-index sample away from the minute boundary.
        self.exchanges=None
        self.index_inputs.clear()
        self.minute_inputs.clear()
        try:
            self.read(h5.QUOTES)
        except (HTTPException,OSError,EOFError,zlib.error,KeyError,TypeError,ValueError,
                AttributeError,OverflowError,RuntimeError) as exc:
            self.index_inputs[h5.QUOTES]=None
            print("index snapshot deferred",type(exc).__name__,flush=True)

    def from_slot(self,url):
        if url==h5.QUOTES and url in self.index_inputs:
            if self.index_inputs[url] is None:
                raise OSError("joint quote unavailable")
            return self.index_inputs[url]
        return self.read(url)

    def __call__(self,url):
        if url not in (flow.SNAPSHOT,flow.MINUTES,flow.DAILY):
            raise ValueError("unexpected resource")
        try:
            return h5.verified(self.from_slot,url)
        except (HTTPException,OSError,EOFError,zlib.error,KeyError,TypeError,ValueError,AttributeError,OverflowError) as exc:
            # The standard data center is a fallback only. No retries or
            # alternative route after an explicit denial or a throttle.
            if timer.monotonic()<self.cooldown:
                raise
            print("mobile cash deferred",type(exc).__name__,flush=True)
            data=flow.request(url)
            if url==flow.SNAPSHOT:
                self.exchanges=data
            return data

    def read(self,url):
        if url not in index_orders.RESOURCES and url not in repairs.URLS.values():
            raise ValueError("unexpected resource")
        if url in index_orders.RESOURCES:
            self.index_inputs[url]=None
        if url in repairs.URLS.values():
            self.minute_inputs[url]=None
        if timer.monotonic()<self.cooldown:
            raise RuntimeError("quote provider is cooling down")
        parts=urlsplit(url)
        if self.connection is not None:
            sock=self.connection.sock
            if sock is None or select.select([sock],[],[],0)[0]:
                self.close()
        reused=self.connection is not None
        if not reused:
            self.connection=self.factory(parts.hostname,timeout=5)
        try:
            self.connection.request("GET",parts.path+"?"+parts.query,headers={
                "User-Agent":"Mozilla/5.0 (MarketResearch)","Accept":"application/json",
                "Referer":h5.PAGE,"Connection":"keep-alive","Accept-Encoding":"gzip"})
            with self.connection.getresponse() as resp:
                if resp.status!=200:
                    if resp.status in (401,403,429):
                        delay=resp.getheader('Retry-After','')
                        wait=int(delay) if delay.isdecimal() and len(delay)<8 else 0
                        self.cooldown=timer.monotonic()+max(wait,300 if resp.status==429 else 4*3600)
                    print("flow http deferred",resp.status,flush=True)
                    raise OSError("unexpected quote status")
                raw=resp.read(90001)
                closing=resp.will_close
            data=h5.decode(raw)
            if url in index_orders.RESOURCES:
                self.index_inputs[url]=data
            if url in repairs.URLS.values():
                self.minute_inputs[url]=data
            if closing:
                self.close()
            self.success+=1
            if self.success<=6 or self.success%30==0 or not reused:
                print("flow http",self.success,"reused" if reused else "opened",
                      "closed" if closing else "persistent",flush=True)
            return data
        except Exception:
            self.close()
            raise

    def read_minutes(self,url):
        if url not in repairs.URLS.values():
            raise ValueError("unexpected minute resource")
        if url not in self.minute_inputs:
            return self.read(url)
        if self.minute_inputs[url] is None:
            raise OSError("minute source unavailable")
        return self.minute_inputs[url]

    def freshen(self,now):
        if self.exchanges is not None or timer.monotonic()<max(self.cooldown,self.next_batch):
            return
        try:
            if index_orders.freshen(self.index_inputs,now,flow.request):
                self.batch_failures=0
                self.next_batch=timer.monotonic()+45
        except repairs.ERRORS as exc:
            self.batch_failures+=1
            self.next_batch=timer.monotonic()+min(600,60*2**min(self.batch_failures-1,4))
            if getattr(exc,"code",None) in (401,403,429):
                self.cooldown=timer.monotonic()+4*3600
            print("order snapshot batch deferred",type(exc).__name__,flush=True)


def close_pending(now,output=flow.OUT):
    day=now.date().isoformat()
    aggregate=flow.read_packet(output/"intraday.json")
    if (aggregate.get("date")!=day or len(aggregate.get("points",[]))!=240
            or aggregate.get("closing") not in ("net","confirmed")):
        return True
    for code in index_orders.INDICES:
        p=flow.read_packet(output/f"index-orders-{code}.json")
        last=(p.get("history") or [[]])[-1]
        if p.get("date")!=day or len(last)!=14 or last[0]!=day:
            return True
    return False


def following(now):
    if not flow.is_trading_day(now.date()):
        return
    # Quote clocks lag collection by a few seconds. Sample close to the
    # minute boundary and halfway through, without any extra HTTP slots.
    for start,end in ((time(9,30),time(11,32,36)),(time(13),time(15,4,36))):
        if start<=now.time()<end:
            slot=now.replace(second=6,microsecond=0)
            while (slot-now).total_seconds()<10:
                slot+=timedelta(seconds=30)
            return slot if slot.time()<=end else None


def run():
    client=Client()
    block=repairs.ARCHIVE/"resume.json"
    try:
        now=flow.shanghai_now()
        if not flow.is_trading_day(now.date()) or now.time()<time(9,30):
            return
        resume=flow.read_packet(block).get("after",0)
        if isinstance(resume,(int,float)) and timer.time()<resume:
            client.cooldown=timer.monotonic()+resume-timer.time()
        if now.hour>=19 and not close_pending(now):
            repairs.repair(now,client.read_minutes,blocked=lambda:timer.monotonic()<client.cooldown)
            return
        for _ in range(252):
            client.start_slot()
            flow.collect(now,fetch=client,live_root=LIVE)
            try:
                client.freshen(now)
                index_orders.collect(now,client.read,client.index_inputs,
                                     live_root=LIVE,exchanges=client.exchanges)
            except Exception as exc:
                # A bad directory or disk error must not stop aggregate quotes.
                print("index orders deferred",type(exc).__name__,flush=True)
            if now.time()>=time(15,5):
                repairs.repair(now,client.read_minutes,blocked=lambda:timer.monotonic()<client.cooldown)
            slot=following(now)
            if not slot:
                break
            wait=(slot-flow.shanghai_now()).total_seconds()
            if not 2<=wait<=48:
                break
            timer.sleep(wait)
            now=flow.shanghai_now()
            if abs((now-slot).total_seconds())>10:
                break
    finally:
        client.close()
        remaining=client.cooldown-timer.monotonic()
        if remaining>0:
            flow.publish(block,{"after":round(timer.time()+remaining)})


if __name__=="__main__":
    run()
