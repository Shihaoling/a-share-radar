"""Same-session Eastmoney index money repair, shared by the timer and offline replay.

A+A and B+B are independent cumulative net series only after exact halving
and a field-by-field A+B check. Never reconstruct unsigned amounts from net.
"""
from decimal import Decimal, InvalidOperation
from datetime import time
from http.client import HTTPException
import time as timer
import zlib

import index_orders as io
import order_flows as flow

PAIRS = (("sh000001","sz399001"), ("sh000300","sz399006"), ("sh000688","sh000905"))


def integer(value):
    try:
        v = Decimal(value)
    except (InvalidOperation,TypeError) as exc:
        raise ValueError("invalid market amount") from exc
    if not v.is_finite() or abs(v)>2*10**14 or v!=int(v):
        raise ValueError("expected whole RMB amounts")
    return int(v)


def parse(payload, key, day, divisor):
    """The two-symbol reader labels the result with the first instrument."""
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),dict):
        raise ValueError("invalid response")
    market, code, name = io.INDICES[key]
    data = payload.get("data") or {}
    lines = data.get("klines") or []
    if (payload.get("rc")!=0 or (data.get("market"),data.get("code"),data.get("name"))!=(market,code,name)
            or not isinstance(lines,list) or len(lines)!=len(flow.CLOCK) or divisor not in (1,2)):
        raise ValueError(f"{key} invalid index or incomplete minute series")
    result = []
    for hm, line in zip(flow.CLOCK,lines):
        if not isinstance(line,str):
            raise ValueError("invalid minute line")
        stamp, *raw = line.split(",")
        if stamp!=day+" "+hm or len(raw)!=5:
            raise ValueError(f"{key} unexpected session time or columns at {hm}")
        main,small,medium,large,extra = map(integer,raw)
        ordered = [main,extra,large,medium,small]
        if main!=extra+large or any(n%divisor for n in ordered):
            raise ValueError(f"{key} inconsistent amounts at {hm}")
        result.append([hm,*(n//divisor for n in ordered)])
    return result


def closing_book(packet, key, day):
    if (packet.get("code")!=key or packet.get("date")!=day or packet.get("source")!=io.h5.PAGE
            or packet.get("columns")!=flow.COLUMNS or packet.get("currency")!="CNY"
            or packet.get("schema_version")!=1 or not packet.get("history")):
        raise ValueError("wrong published packet")
    close = packet["history"][-1]
    if (not isinstance(close,list) or len(close) not in (6,14) or close[0]!=day
            or any(type(n) is not int or abs(n)>10**14 for n in close[1:])
            or any(n<0 for n in close[6:])
            or (len(close)==14 and not io.agrees(close[1:6],close[6:]))):
        raise ValueError("unreconciled close")
    return close


def attach(packet, key, peer, day, points):
    close=closing_book(packet,key,day)
    # The quote and day tables are rounded independently. Never force
    # the last minute to absorb the small difference between them.
    for value, daily in zip(points[-1][1:],close[1:6]):
        flow.check_total(value,daily)
    block = dict(date=day,method="pair_checked_cumulative",verified_with=peer,points=points)
    return dict(packet,minute_net=block)


def pair_points(day,left,right,fetch):
    a=parse(fetch(left,left),left,day,2)
    b=parse(fetch(right,right),right,day,2)
    together=parse(fetch(left,right),left,day,1)
    for x,y,total in zip(a,b,together):
        if any(i+j!=v for i,j,v in zip(x[1:],y[1:],total[1:])):
            raise ValueError(f"unverified {left} + {right} at {x[0]}")
    return a,b


def recover(day,fetch,published):
    """Offline replay requires all three pairs and all six closing receipts."""
    if not flow.is_trading_day(day):
        raise ValueError("not a trading day")
    packets={}
    for left,right in PAIRS:
        a,b=pair_points(day,left,right,fetch)
        packets[left]=attach(published(left),left,right,day,a)
        packets[right]=attach(published(right),right,left,day,b)
    return packets


def pair_url(left,right):
    def sid(key):
        market,code,_=io.INDICES[key]
        return f"{market}.{code}"
    return io.h5.BARS.replace("1.000001&secid2=0.399001",sid(left)+"&secid2="+sid(right))


URLS={(a,b):pair_url(a,b) for a,b in (*PAIRS,*((k,k) for k in io.INDICES))}
ARCHIVE=flow.STATE/"relay/order-minutes"
ERRORS=(OSError, HTTPException, EOFError, zlib.error, ValueError, TypeError, OverflowError,
        KeyError, IndexError, AttributeError, RuntimeError)


def gross_coverage(packet):
    """Count real adjacent anchors by tier using the same bounds as the chart."""
    anchors={}
    close=packet.get("history",[])[-1:]
    for row in packet.get("samples",[]):
        if row[0]=="15:00:00" and close and close[0][0]==packet["date"] and len(close[0])!=14:
            continue
        h,m,s=map(int,row[0].split(":"))
        sec=(h*60+m)*60+s
        key=(sec+30)//60
        delta=abs(sec-60*key)
        if delta<=15 and (key not in anchors or delta<=anchors[key][0]):
            anchors[key]=(delta,sec,row)
    counts=[0]*5
    for minute in (*range(570,690),*range(780,900)):
        if minute not in anchors or minute+1 not in anchors:
            continue
        _,start,a=anchors[minute]
        _,end,b=anchors[minute+1]
        if not 45<=end-start<=75:
            continue
        ok=[a[k]<=b[k] and a[k+1]<=b[k+1] for k in (1,3,5,7)]
        for i,present in enumerate([ok[0] and ok[1],*ok]):
            counts[i]+=int(present)
    return counts


def replay_push(packet,key,now,root):
    """Only insert an absent boundary bounded by real, monotone exchange legs."""
    if key not in ("sh000001","sz399001") or packet.get("date")!=now.date().isoformat():
        return packet
    market,code,_=io.INDICES[key]
    book=flow.read_packet(root/("push-"+code+".json"))
    if (book.get("date")!=packet.get("date") or book.get("code")!=code or
            not isinstance(book.get("rows"),dict) or len(book["rows"])>242):
        return packet
    samples=packet.get("samples",[])
    if not samples:
        return packet
    close=closing_book(packet,key,now.date().isoformat())
    if len(close)!=14:
        return packet
    previous=""
    for sample in samples:
        if (not isinstance(sample,list) or len(sample)!=9 or not isinstance(sample[0],str)
                or sample[0]<=previous or len(sample[0])!=8
                or time.fromisoformat(sample[0]).isoformat()!=sample[0]
                or not ("09:30:00"<=sample[0]<="11:30:00" or "13:00:00"<=sample[0]<="15:00:00")
                or any(type(n) is not int or not 0<=n<=10**14 for n in sample[1:])):
            raise ValueError("invalid exchange sample")
        previous=sample[0]
    if previous!="15:00:00" or samples[-1][1:]!=close[6:]:
        return packet
    tape={io.half_minute(s[0]):s for s in samples}
    if len(tape)!=len(samples):
        return packet
    added=[]
    for marker,row in sorted(book["rows"].items()):
        if not isinstance(row,dict) or (row.get("f13"),row.get("f12"))!=(market,code):
            continue
        stamp=row.get("f124")
        if type(stamp) is not int or str((stamp+30)//60)!=marker or abs(stamp-int(marker)*60)>14:
            continue
        observation=io.observation(row,now)
        if not observation:
            continue
        source,point=observation
        slot=io.half_minute(point[0])
        if slot in tape or point[0]!=source[11:19] or point[0]>=samples[-1][0]:
            continue
        before=max((k for k in tape if k<slot),default=None)
        after=min(k for k in tape if k>slot)
        if any((before is not None and tape[before][j]>v) or v>tape[after][j]
               for j,v in enumerate(point[1:],1)):
            continue
        tape[slot]=point
        added.append(point[0])
    if not added:
        return packet
    return dict(packet,samples=[tape[k] for k in sorted(tape)],
                recovered_push=sorted(set(packet.get("recovered_push",[]))|set(added)))


def repair(now,read,*,output=flow.OUT,archive=ARCHIVE,pause=timer.sleep,blocked=lambda:False):
    """One worker, one attempt per missing resource, with isolated pair failures.

    Keep receipts private. A failed pair cannot change public samples or the
    other four indices. Each public JSON file is replaced atomically, and a
    replay after interruption reuses the checked tape without a new request.
    """
    now=flow.shanghai_now(now)
    if flow.is_trading_day(now.date()) is not True or now.time()<time(15,5):
        return {}
    day=now.date().isoformat()
    root=archive/day
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    report={"date":day,"indices":{},"requests":0,"updated":[],"deferred":[]}
    for left,right in PAIRS:
        key=left+"-"+right
        inputs=((left,left),(right,right),(left,right))
        paths={k:output/f"index-orders-{k}.json" for k in (left,right)}
        old={k:flow.read_packet(p) for k,p in paths.items()}
        receipt=root/(key+".json")
        try:
            for k,p in old.items():
                closing_book(p,k,day)
                updated=replay_push(p,k,now,root)
                if updated!=p:
                    if flow.read_packet(paths[k])!=p:
                        raise RuntimeError("publication advanced")
                    flow.publish(paths[k],updated)
                    paths[k].chmod(0o644)
                    old[k]=updated
                flow.publish(root/("index-orders-"+k+".json"),updated)
                report["indices"][k]={"gross":gross_coverage(updated),"net":0,
                                      "push":len(updated.get("recovered_push",[]))}

            def checked(data):
                if data.get("date")!=day:
                    raise ValueError("receipt date changed")
                a,b=pair_points(day,left,right,lambda x,y:data[x+"-"+y])
                return {left:attach(old[left],left,right,day,a),
                        right:attach(old[right],right,left,day,b)}

            data=flow.read_packet(receipt)
            try:
                packets=checked(data)
            except ERRORS:
                data={"date":day}
                for x,y in inputs:
                    if blocked():
                        raise RuntimeError("provider cooldown")
                    if report["requests"]:
                        pause(1.0)
                    report["requests"]+=1
                    part={"rc":0,"data":read(URLS[x,y])}
                    # Reject a stale/partial response before requesting its peer.
                    parse(part,x,day,2 if x==y else 1)
                    data[x+"-"+y]=part
                packets=checked(data)
                flow.publish(receipt,data)
            if any(flow.read_packet(paths[k])!=old[k] for k in paths):
                raise RuntimeError("publication advanced")
            for k,p in packets.items():
                if p!=old[k]:
                    flow.publish(paths[k],p)
                    paths[k].chmod(0o644)
                    report["updated"].append(k)
                report["indices"][k]["net"]=len(p["minute_net"]["points"])
                flow.publish(root/("index-orders-"+k+".json"),p)
        except ERRORS as exc:
            report["deferred"].append(key)
            print("index minutes deferred",day,key,type(exc).__name__,flush=True)
    report["checked_at"]=now.isoformat(timespec="seconds")
    flow.publish(root/"coverage.json",report)
    print("index minute checks",day,"nets",sum(r["net"] for r in report["indices"].values()),
          "gross main",sum(r["gross"][0] for r in report["indices"].values()),
          "requests",report["requests"],"pending pairs",len(report["deferred"]),flush=True)
    return report
