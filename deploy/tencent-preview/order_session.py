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
        self.network_outage=False
        self.next_probe=0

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
            data=self.standard(url)
            if url==flow.SNAPSHOT:
                self.exchanges=data
            return data

    def standard(self,url):
        try:
            return flow.request(url)
        except OSError as exc:
            if getattr(exc,"code",None) in (401,403,429):
                delay=(getattr(exc,"headers",None) or {}).get("Retry-After","")
                wait=int(delay) if delay.isdecimal() and len(delay)<8 else 0
                self.cooldown=timer.monotonic()+max(4*3600,wait)
            raise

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

    def delayed_directory(self,now):
        """Reuse the live session only after a network disconnect on a prior slot."""
        original=self.index_inputs.get(h5.QUOTES)
        if not original:
            return
        # Give a delayed table one more quote tick, without delaying the
        # original publication or shifting a stamp to a different minute.
        target=now.replace(second=12,microsecond=0)
        delay=(target-flow.shanghai_now()).total_seconds()
        if delay>12 or delay<-2:
            return
        if delay>0:
            timer.sleep(delay)
        if not 0<=(flow.shanghai_now()-target).total_seconds()<3 or timer.monotonic()<self.cooldown:
            return
        try:
            return self.read(h5.QUOTES)
        finally:
            # read() updates the normal response cache even when it fails.
            # Only freshen() may merge individually verified, missing legs.
            self.index_inputs[h5.QUOTES]=original

    def freshen(self,now,observed=None):
        tick=timer.monotonic()
        if self.exchanges is not None or tick<max(self.cooldown,self.next_probe):
            return
        delayed=tick<self.next_batch
        if delayed and not self.network_outage:
            return

        def probe(url):
            # The intervening daily/minute requests may already have used
            # this slot. A new sample cannot repair a missed boundary then.
            elapsed=(flow.shanghai_now()-now.replace(second=0,microsecond=0)).total_seconds()
            if not 0<=elapsed<15:
                return
            self.next_probe=timer.monotonic()+45
            return self.delayed_directory(now) if delayed else self.standard(url)

        try:
            count=index_orders.freshen(self.index_inputs,now,probe,observed=observed,clock=flow.shanghai_now)
            if count and not delayed:
                self.batch_failures=0
                self.network_outage=False
            if count:
                print("order boundary recovered","directory" if delayed else "batch",count,flush=True)
            return count
        except repairs.ERRORS as exc:
            if delayed:
                self.next_probe=timer.monotonic()+120
            else:
                self.batch_failures+=1
                self.network_outage=(isinstance(exc,(OSError,HTTPException,EOFError))
                                     and not getattr(exc,"code",None))
                floor=180 if self.network_outage else 60
                self.next_batch=timer.monotonic()+min(600,max(floor,60*2**min(self.batch_failures-1,4)))
            print("order snapshot batch deferred",type(exc).__name__,flush=True)

    def publish_indices(self,now,*,output=flow.OUT,live_root=LIVE):
        first=index_orders.collect(now,self.read,self.index_inputs,output,
                                   live_root=live_root,exchanges=self.exchanges)
        if first is not None and self.freshen(now,first):
            index_orders.collect(now,self.read,self.index_inputs,output,
                                 live_root=live_root,exchanges=self.exchanges)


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
                client.publish_indices(now)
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
