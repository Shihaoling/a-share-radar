"""Eastmoney order flow for the six mainland tiles on the overview.

Use each named instrument as returned. In particular the first two represent
the Shanghai and Shenzhen markets, not constituent-weighted index portfolios.
Snapshots have two cumulative legs per size, daily history has only nets.
"""
from datetime import datetime, time, timedelta

import order_flows as flow
import order_h5 as h5

INDICES = {
    "sh000001": (1, "000001", "上证指数"),
    "sz399001": (0, "399001", "深证成指"),
    "sz399006": (0, "399006", "创业板指"),
    "sh000300": (1, "000300", "沪深300"),
    "sh000688": (1, "000688", "科创50"),
    "sh000905": (1, "000905", "中证500"),
}
DAYS = {key: h5.daily_url(m,c) for key,(m,c,_) in INDICES.items()}
RESOURCES = frozenset((h5.QUOTES,*DAYS.values()))
SIX_QUOTES=flow.SNAPSHOT.replace("1.000001,0.399001",",".join(
    f"{m}.{c}" for m,c,_ in INDICES.values())).replace("f12,f13,","f12,f13,f14,")
LIMIT = 252


def observation(row, now):
    try:
        stamp = datetime.fromtimestamp(row["f124"],flow.SHANGHAI)
        if (stamp.date()!=now.date() or stamp.time()<time(9,30)
                or stamp>now+timedelta(seconds=20)):
            return
        legs = flow.order_legs(row)
        clock = stamp.strftime("%H:%M:%S")
        # Some quote clocks keep ticking over lunch and after the close.
        end = "11:30:00" if clock<"13:00:00" else "15:00:00"
        gross = [v for size in flow.COLUMNS[1:] for v in legs[size]]
        return stamp.isoformat(), [min(clock,end),*gross]
    except (KeyError,ValueError,TypeError,OverflowError,OSError):
        return


def observations(data, now):
    rows = data.get("diff") if isinstance(data,dict) else None
    if not isinstance(rows,list) or len(rows)!=data.get("total") or not 1<=len(rows)<=60:
        return {}
    result = {}
    for key,(m,c,name) in INDICES.items():
        matches = [r for r in rows if isinstance(r,dict) and (r.get("f13"),r.get("f12"))==(m,c)]
        if len(matches)!=1 or matches[0].get("f14")!=name:
            continue
        if point:=observation(matches[0],now):
            result[key] = point
    return result


def supplement(observed, now, live_root, exchanges):
    """Use only the existing Shanghai/Shenzhen legs if the table stalls.

    Never split a two-market total or substitute a market for another index.
    Only current, independently identified, validated order pairs qualify.
    """
    if not (time(9,30)<=now.time()<time(11,31) or time(13)<=now.time()<time(15,1)):
        return
    fallback = exchanges.get("diff") if isinstance(exchanges,dict) else None
    for key in ("sh000001","sz399001"):
        prior = observed.get(key)
        if prior and (now-datetime.fromisoformat(prior[0])).total_seconds()<=15:
            continue
        market,code,name = INDICES[key]
        options = []
        if isinstance(fallback,list) and len(fallback)==2:
            matching = [x for x in fallback if isinstance(x,dict) and x.get("f12")==code]
            if len(matching)==1:
                options.extend(matching)
        if live_root is not None:
            options.append(flow.read_packet(live_root/(code+".json")))
        for row in options:
            if (not isinstance(row,dict) or (row.get("f13"),row.get("f12"))!=(market,code)
                    or row.get("f14",name)!=name):
                continue
            point = observation(row,now)
            if (point and -6<=now.timestamp()-row["f124"]<=15
                    and (key not in observed or point[0]>observed[key][0])):
                observed[key] = point


def freshen(seen,now,read,*,observed=None,clock=None):
    """At a stale whole-minute boundary try ONE batch, never six polls."""
    if (now.second>=20 or not (time(9,30)<=now.time()<time(11,31)
                               or time(13)<=now.time()<time(15,1))):
        return
    old=seen.get(h5.QUOTES) or {}
    # The first publication also includes validated live exchange pushes.
    # Do not spend a recovery read replacing one of those observations.
    observed=observations(old,now) if observed is None else observed
    boundary=now.replace(second=0,microsecond=0).timestamp()
    stale={k for k in INDICES if k not in observed or
           abs(boundary-datetime.fromisoformat(observed[k][0]).timestamp())>15}
    if not stale:
        return
    incoming=read(SIX_QUOTES)
    if not incoming:
        return
    received=clock() if clock else now
    points=observations(incoming,received)
    rows={(r.get("f13"),r.get("f12")):r for r in incoming.get("diff",[]) if isinstance(r,dict)}
    backup={}
    for key in stale & points.keys():
        stamp=points[key][0]
        at=datetime.fromisoformat(stamp)
        if (-6<=(received-at).total_seconds()<=15 and abs(at.timestamp()-boundary)<=15
                and (key not in observed or (stamp>observed[key][0] and
                     all(v>=u for u,v in zip(observed[key][1][1:],points[key][1][1:]))))):
            backup[key]=rows[INDICES[key][:2]]
    if not backup:
        return
    # Keep every validated primary leg. Dropping unrelated rows here is
    # intentional: this cache is consumed only by the six-index writer.
    originals=old.get("diff",[])
    result=[r for r in originals if isinstance(r,dict) and
            any((r.get("f13"),r.get("f12"))==INDICES[k][:2] for k in observed.keys()-backup.keys())]
    result.extend(backup.values())
    seen[h5.QUOTES]=dict(diff=result,total=len(result))
    return len(backup)


def agrees(nets, gross):
    if len(nets)!=5 or len(gross)!=8:
        return False
    differences = [b-s for b,s in zip(gross[::2],gross[1::2])]
    try:
        for a,b in zip(nets,[sum(differences[:2]),*differences]):
            flow.check_total(a,b)
    except ValueError:
        return False
    return True


def day_rows(data, key, now):
    m,c,name = INDICES[key]
    if data.get("name")!=name:
        raise ValueError("wrong index name")
    today = now.date().isoformat()
    raw = h5.daily_book(data,m,c,today)
    return {day:[main,extra,large,medium,small]
            for day,(main,small,medium,large,extra) in raw.items()
            if day<today or now.time()>=time(15,1)}


def half_minute(stamp):
    # Keep a near-:00 reading even if the next snapshot is stamped :29.
    h,m,s = map(int,stamp.split(":"))
    return ((h*60+m)*60+s+15)//30


def update(key, now, old, observation=None, daily=None):
    day = now.date().isoformat()
    meta = dict(schema_version=1,code=key,currency="CNY",source=h5.PAGE,columns=flow.COLUMNS)
    if old and any(old.get(k)!=v for k,v in meta.items()):
        raise ValueError("unexpected index order file")
    if old.get("date","")>day:
        return old
    # Keep the last trading session for weekends. A new session must not
    # inherit samples, even if the upstream quote still reports yesterday.
    packet = dict(old) if old.get("date")==day else dict(meta,date=day,samples=[],history=old.get("history",[]))
    samples = list(packet["samples"])
    if observation and observation[0]>=packet.get("source_time",""):
        stamp,sample = observation
        if samples and half_minute(sample[0])==half_minute(samples[-1][0]):
            samples[-1] = sample
        else:
            samples.append(sample)
        packet.update(samples=samples,source_time=stamp)
    # [day, five net amounts, optional eight gross legs]. Preserve a day’s
    # measured legs only while they still reconcile to its published nets.
    history = {row[0]:row for row in packet["history"]}
    # The provider's rolling response can start with a partial 121st day,
    # or omit it on the next read. Do not let that single edge overrule
    # a stored day. Interior rows and the current close still take corrections.
    edge = min(daily) if daily and len(daily)>1 else None
    for date,nets in (daily or {}).items():
        if date==edge and date in history and history[date][1:6]!=nets:
            print("index orders retained boundary",key,date,flush=True)
            continue
        legs = history.get(date,[])[6:]
        history[date] = [date,*nets,*(legs if agrees(nets,legs) else [])]
    if day in history and samples and samples[-1][0]=="15:00:00":
        row = history[day]
        if agrees(row[1:6],samples[-1][1:]):
            history[day] = [*row[:6],*samples[-1][1:]]
        elif len(row)==14:
            # Never downgrade a reconciled close on a delayed quote alone.
            packet.update(samples=old["samples"],source_time=old["source_time"])
    packet["history"] = [history[d] for d in sorted(history)[-LIMIT:]]
    if "minute_net" in packet:
        # A later daily correction must not leave an invalid verified tape
        # attached until the next trading day.
        try:
            points=packet["minute_net"]["points"]
            if len(points)!=240 or len(points[-1])!=6 or packet["history"][-1][0]!=day:
                raise ValueError("incomplete close")
            for v,total in zip(points[-1][1:],packet["history"][-1][1:6]):
                flow.check_total(v,total)
        except (ValueError,TypeError,KeyError,IndexError):
            packet.pop("minute_net")
    return packet


def collect(now, read, seen, output=flow.OUT, *, live_root=None, exchanges=None):
    """Reuse responses from the aggregate run, never retry a failed URL.

    Recover at most one additional missing daily book per post-close slot.
    There are no extra per-symbol requests during trading.
    """
    now = flow.shanghai_now(now)
    if not flow.is_trading_day(now.date()) or now.time()<time(9,30):
        return
    day = now.date().isoformat()
    def get(url):
        if url not in seen:
            try:
                seen[url] = read(url)
            except Exception as exc:
                seen[url] = None
                print("index orders deferred",type(exc).__name__,flush=True)
        return seen[url] or {}

    observed = observations(get(h5.QUOTES),now)
    supplement(observed,now,live_root,exchanges)
    pending = []
    files = {key:output/("index-orders-"+key+".json") for key in INDICES}
    saved = {key:flow.read_packet(path) for key,path in files.items()}
    if now.time()>=time(15,1):
        for key,url in DAYS.items():
            history = saved[key].get("history")
            last = history[-1] if isinstance(history,list) and history else []
            if not isinstance(last,list) or not last or not isinstance(last[0],str):
                last = []
            if url not in seen and (not last or last[0]<day or len(last)<14):
                pending.append((not last or last[0]!=day,key))
    if pending:
        # Rotate on failures, giving priority to completely missing daily nets.
        missing = [k for needed,k in pending if needed] or [k for _,k in pending]
        get(DAYS[missing[(now.hour+now.minute*2+int(now.second>=30))%len(missing)]])

    advanced=0
    for key,url in DAYS.items():
        history = None
        if seen.get(url):
            try:
                history = day_rows(seen[url],key,now)
            except (TypeError,ValueError,KeyError,AttributeError,OverflowError):
                print("invalid index daily book",key,flush=True)
        path = files[key]
        try:
            old = saved[key]
            if path.exists() and not old:
                raise ValueError("unreadable order archive")
            packet = update(key,now,old,observed.get(key),history)
            if packet!=old:
                flow.publish(path,packet)
                path.chmod(0o644)
                advanced+=int(packet.get("samples")!=old.get("samples",[]) and bool(packet["samples"]))
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            print("index publication deferred",key,flush=True)
    print("index orders",day,len(observed),"of",len(INDICES),"new samples",advanced,flush=True)
    return observed
