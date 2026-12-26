"""Publish small read-only per-symbol ownership or index-fund cards, independent of prices."""
import argparse
from collections import Counter
from datetime import timedelta
import fcntl
from pathlib import Path

from ownership_collect import archive, registers, trades, weights, INDEX_ID
from ownership_feeds import read, refresh_public
from ownership_indices import packets
from ownership_stocks import activities, explain, filings, fill_exceptions, registries, stock_packet
from pipeline.calendar import shanghai_now
from relay_common import STATE
from relay_quotes import publish


def attempt(name, action):
    try:
        action()
        return True
    except Exception as exc:
        # Transport exceptions may contain credentials. Do not log their arguments.
        print("retaining available data", name, type(exc).__name__, flush=True)
        return False


def update(cache, state, now):
    today = now.date()
    night = now.hour >= 22 or now.hour < 8
    healthy = attempt("A-share recent disclosures", lambda:trades(cache,today,full=night and today.weekday()==6))
    for key in ("em","di","sz","sh"):
        healthy &= attempt(key, lambda:refresh_public(cache/(key+".json"),key,now,backfill=night and today.weekday()==6))
    if night or not (cache/"hk.json").exists():
        healthy &= attempt("HK register", lambda:refresh_public(cache/"hk.json","hk",now))
        from ownership_hk import supplement
        from ownership_hkex import collect as hkex_notices
        healthy &= attempt("HK supplemental registers", lambda:supplement(cache,state,today))
        healthy &= attempt("HKEX forms",lambda:hkex_notices(cache,state,today,max_days=10))
    if night or not any(cache.glob("cn-*.json")):
        healthy &= attempt("A-share register", lambda:registers(cache,today))
        healthy &= attempt("exceptional registers", lambda:fill_exceptions(cache,state,today))
        for p in read(state/"quote-output/institutional-holdings.json").get("periods",()):
            if p.get("companies_scanned",0) >= 4000:
                period = p["period"].replace("-","")
                healthy &= attempt("constituents", lambda:weights(cache,state,today,period))
                break
        healthy &= attempt("filing links", lambda:archive(cache,state,today,limit=3))
    return healthy


def daily_trades(packet, today):
    """Only trading dates, never the filing date of an interval. One row per trade."""
    first = (today-timedelta(days=119)).isoformat()
    for event in packet["events"]:
        if not (event["daily"] and event["kind"]=="trade" and first<=event["end"]<=today.isoformat()):
            continue
        yield {"code":packet["code"],"company":packet["name"],"period":packet["period"],
               "date":event["end"],"filed":event.get("filed") or event.get("notice"),
               "rank":event["rank"],"holder":event["name"],"change":event["change"],
               "estimated":event.get("estimated"),"currency":event.get("currency","CNY") if event.get("estimated") else None}


def stocks(cache, state, output, today):
    catalog = read(state/"quote-output/equities/catalog.json")
    names = {x[0]:x[1] for region in ("CN","HK") for x in catalog.get(region,())}
    if len(names) < 5000:
        raise ValueError("equity directory unavailable")
    registers = registries(cache,names,today)
    events, last = activities(cache,names,today)
    reports, notices = filings(cache,state,today)
    counts = Counter()
    trades_by_day = []
    for code, name in names.items():
        if "/" in code or ".." in code or "\\" in code:
            continue
        packet = stock_packet(code,name,registers.get(code,{}),events,last,reports,notices[code])
        region = packet["market"]
        path = output/"stock"/(code+".json")
        old = read(path)
        if old.get("holders") and old.get("period","") > packet.get("period",""):
            counts["retained"] += 1
            # A missing register must not freeze newer event disclosures. Reuse only the
            # dated, validated top three, never infer an updated rank from transaction data.
            snapshot = {k:old.get(k) for k in ("notice","ipo","alternative","ths","holders")}
            snapshot["class"] = old.get("share_class")
            packet = stock_packet(code,name,{old["period"]:snapshot},events,last,reports,notices[code])
            for key in ("previous","tie","report"):
                if old.get(key) and not packet.get(key):
                    packet[key] = old[key]
            packet["analysis"] = explain(packet)
        if packet["holders"]:
            counts[region] += 1
        if packet["events"]:
            counts["with_events"] += 1
        daily = list(daily_trades(packet,today))
        if daily:
            counts["daily_trade"] += 1
            trades_by_day.extend(daily)
        if packet.get("report"):
            counts["linked"] += 1
        publish(path, packet)
    print("ownership",dict(counts),flush=True)
    if counts["CN"] < 4000 or counts["HK"]<1000:
        raise ValueError("register cache incomplete")
    trades_by_day.sort(key=lambda r:(r["code"],r["rank"],r["holder"]))
    trades_by_day.sort(key=lambda r:r["date"],reverse=True)
    if not trades_by_day and read(output/"activity.json").get("items"):
        raise ValueError("unexpected empty daily activity")
    publish(output/"activity.json",{"schema":1,"through":today.isoformat(),"checked":last,"items":trades_by_day})


def indices(cache, state, output, today):
    rows = []
    for packet in packets(state,cache,today):
        path = output/"index"/(packet["code"]+".json")
        old = read(path)
        if old.get("institutions") and not packet.get("institutions"):
            packet["institutions"] = old["institutions"]
        if old.get("daily") and (not packet["daily"] or old["daily"][0]["date"]>packet["daily"][0]["date"]):
            for key in ("daily","products","tracked"):
                packet[key] = old[key]
        if old.get("quarter") and not packet.get("quarter"):
            packet["quarter"] = old["quarter"]
        publish(path,packet)
        rows.append([packet["code"],packet["name"],packet["tracked"]])
    if len(rows) < 25:
        raise ValueError("missing benchmark data")
    publish(output/"catalog.json",{"schema":1,"indices":rows,"aliases":INDEX_ID})
    print("index funds",len(rows), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cached",action="store_true")
    parser.add_argument("--private",type=Path,default=STATE/"asset-research/ownership")
    parser.add_argument("--output",type=Path,default=STATE/"quote-output/ownership")
    args = parser.parse_args()
    now = shanghai_now()
    cache = args.private
    cache.mkdir(exist_ok=True,parents=True)
    with (cache/"publish.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        ok = args.cached or update(cache,STATE,now)
        ok &= attempt("stocks",lambda:stocks(cache,STATE,args.output,now.date()))
        ok &= attempt("funds",lambda:indices(cache,STATE,args.output,now.date()))
        if not ok:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
