"""Dated, resumable fund valuation inputs. Only validated rows enter public screens."""
from collections import Counter
from datetime import datetime, timedelta
import argparse
import fcntl
import os
import re
import sqlite3
import time
from pathlib import Path

from fund_history import STATE, load_token, publish, read, target_days
from otc_funds import Client as BaseClient, dated, publish_disclosures
from pipeline.calendar import shanghai_now
from pipeline.funds import _rows, _Failure
from relay_common import relay_guard
from history_cadence import share_night_slot
import fund_nav_cache as nav_cache

CACHE = STATE / "fund-valuations/cache"
FIELDS = {
    "etf_share_size": "ts_code,trade_date,close,nav,total_share",
    "fund_daily": "ts_code,trade_date,close,vol,amount",
    "fund_portfolio": "ts_code,end_date,ann_date,symbol,mkv",
    "fund_nav": nav_cache.NAV_FIELDS,
    "fund_share": "ts_code,trade_date,fd_share",
}


class Client(BaseClient):
    request_fields = FIELDS

    def reserve(self, api, options):
        # Queue with the other collectors only until the slot is reserved.
        # A slow holdings response must not hold the network lock for 85s.
        if not os.getenv("RADAR_SERVICE_GATE_FILE"):
            return super().reserve(api,options)
        with relay_guard():
            return super().reserve(api,options)

    @staticmethod
    def decode_rows(payload, api, *, primary=False):
        # An empty field list can indicate a successful terminal page.
        return _rows(payload, api, primary=True, fields_by_api=FIELDS)


def fetch(api, params):
    transient = {"budget_exhausted","transport_error","shared_spacing","adaptive_spacing","local_rate_limit",
                 "rate_limited","upstream_cooldown","invalid_payload","gate_unavailable"}
    for attempt in range(6):
        # Wait between pages, never while holding the relay lock or spending
        # the transfer timeout. Existing priorities, offsets and limits apply.
        if api=="fund_portfolio" and (gate:=os.getenv("RADAR_SERVICE_GATE_FILE")):
            share_night_slot(Path(gate),shanghai_now,time.sleep,archive=True)
        client = Client(load_token(),
                        {"max_requests":1, "timeout_seconds":30, "budget_seconds":120}, shanghai_now())
        if api == "fund_portfolio":
            # Large offset queries can take longer than the interactive quote deadline.
            # The site's request gate and 120-second total budget still apply.
            client.timeout = 85
        try:
            return client.request(api, params)
        except _Failure as exc:
            if exc.code not in transient or attempt == 5:
                raise
            # Every retry goes through the site's shared gate, including its outstanding cooldown.
            delay = min(90, max(8*(attempt+1), exc.retry_seconds or 0))
            print("等待重试", api, exc.code, delay, flush=True)
            time.sleep(delay)


def quarter(today):
    # Use the last quarter whose reporting deadline has passed.
    first = today.replace(month=(today.month - 1) // 3 * 3 + 1, day=1)
    if today.month == first.month:
        first = (first - timedelta(days=1)).replace(day=1)
        first = first.replace(month=(first.month - 1) // 3 * 3 + 1)
    return (first - timedelta(days=1)).strftime("%Y%m%d")


def pages(api, params, path, max_pages, size=3000, refresh=False):
    path.mkdir(parents=True, exist_ok=True)
    with (path/".fetch.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if api in ("fund_daily","etf_share_size") and set(params)=={"trade_date"}:
            return listed_day(api,params["trade_date"],path,max_pages,size,refresh)
        _pages(api,params,path,max_pages,size,refresh)


def listed_day(api, date_key, path, max_pages, size, refresh):
    """Publish a complete trading day or leave the last confirmed day intact.

    The existing lock covers one partition. A single reply normally suffices,
    but a second venue or a provider cap can force pagination. Keep readers
    on the previous manifest until a terminal reply confirms the new set.
    """
    from fund_valuation import number, rows
    if not isinstance(date_key,str) or not re.fullmatch(r"[0-9]{8}",date_key) or not dated(date_key):
        raise ValueError("无效基金交易日")
    path = Path(path)
    manifest = path/"complete.json"
    before = read(manifest)
    count = before.get("rows")
    if not refresh and type(count) is int and count > 0:
        return True

    def deferred(reason):
        print("listed day deferred",api,date_key,reason,flush=True)
        return False

    collected = {}
    for _ in range(max_pages):
        packet = fetch(api,dict(trade_date=date_key,limit=size,offset=len(collected)))
        if not isinstance(packet,list) or len(packet)>size:
            return deferred("invalid_page")
        if not packet:
            if not collected:
                return deferred("empty")
            previous = set()
            if isinstance(count,int) and count>0:
                if len(collected)<count:
                    return deferred("shorter")
                try:
                    previous = {r["ts_code"] for r in rows(path)}
                except (KeyError,TypeError,ValueError):
                    # No page reads beyond the validated count are required
                    # to repair a corrupted legacy cache.
                    pass
            if previous-collected.keys():
                return deferred("missing_codes")
            publish(manifest,dict(trade_date=date_key,rows=len(collected),quotes=list(collected.values())))
            return True
        for row in packet:
            code = row.get("ts_code") if isinstance(row,dict) else None
            if (not isinstance(code,str) or not re.fullmatch(r"[0-9]{6}\.(SH|SZ)",code)
                    or row.get("trade_date")!=date_key):
                return deferred("invalid_row")
            if code in collected:
                return deferred("repeated_code")
            required = "total_share" if api=="etf_share_size" else "close"
            if number(row.get(required), allow_zero=required=="total_share") is None:
                return deferred("invalid_value")
            collected[code]=row
    return deferred("page_limit")


def _pages(api,params,path,max_pages,size,refresh):
    if (path / "complete.json").exists() and not refresh:
        return
    offset = 0
    fetched = 0
    while fetched < max_pages:
        part = path / f"{offset:07d}.json"
        cached = read(part).get("rows") if part.exists() and not refresh else None
        if isinstance(cached,list) and cached:
            records = cached
        else:
            # Empty or damaged checkpoints cannot advance an offset. Recover
            # that exact page through the same gate and request budget.
            records = fetch(api, {**params, "limit": size, "offset": offset})
            fetched += 1
            if not records:
                # A corrupt checkpoint is not evidence of an empty partition.
                if not refresh and part.exists():
                    raise ValueError("缺损分页尚未恢复")
                # A temporarily empty refresh must not erase a dated prior receipt.
                if offset or not (path / "0000000.json").exists():
                    publish(path / "complete.json", {"rows": offset})
                return
            if api=="fund_portfolio":
                expected={"end_date":params["period"]}
                expected.update({k:params[k] for k in ("ann_date",) if k in params})
                wanted=set(params["ts_code"].split(",")) if "ts_code" in params else set()
                if any(any(row.get(key)!=value for key,value in expected.items()) or
                       (wanted and row.get("ts_code") not in wanted) for row in records):
                    raise ValueError("上游持仓分区与请求范围不一致")
            if len(records) > size or (offset and read(path / "0000000.json").get("rows",[])[:1] == records[:1]):
                raise ValueError("重复或越界分页")
            publish(part, {"rows": records})
            print(api, {k:v for k,v in params.items() if k!="ts_code"}, offset, len(records), flush=True)
        offset += len(records)
        if len(records) < size:
            # Some endpoints enforce a smaller cap. Confirm the terminal page.
            continue


def portfolio_plan(period, cache, state, *, historical=False):
    """Keep every previous offset bound to its original membership, even as the catalog changes."""
    root = cache/("batches-"+period)
    root.mkdir(parents=True,exist_ok=True)
    catalog = set()
    for name in ("public-funds","public-otc-funds"):
        funds = read(state/"request-usage"/(name+".json")).get("funds",[])
        if not funds:
            raise ValueError("基金目录未准备好")
        for r in funds:
            if not re.fullmatch(r"[0-9]{6}\.(?:SH|SZ|OF)",r.get("code","")):
                continue
            if historical:
                first=dated(str(r.get("found_date") or "").replace("-",""))
                if r.get("category")=="货币型" or first and first>dated(period):
                    continue
            catalog.add(r["code"])
    if not catalog:
        raise ValueError("没有可用基金代码")
    with (root/".plan.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        path = root/"groups.json"
        plan = read(path).get("groups",[])
        if not plan and (path.exists() or any(root.glob("[0-9]*"))):
            raise ValueError("持仓分组目录缺失，保留已有分区")
        known = {c for group in plan for c in group}
        if len(known)!=sum(map(len,plan)) or any(not row or len(row)>96 for row in plan):
            raise ValueError("持仓分组重叠或超出范围")
        added = sorted(catalog-known,key=lambda c:(c.endswith(".OF"),c))
        if added:
            plan.extend(added[n:n+96] for n in range(0,len(added),96))
            publish(path,{"groups":plan})
        return plan


def collect_portfolio(period, cache, state, *, batch_limit=24):
    """Resume small partitions before any further bulk lookup.

    A full input page is only complete after the upstream terminal page.
    A completed query may legitimately have no equity holdings for some funds.
    """
    bulk = cache/("portfolio-"+period)
    status = cache/("coverage-"+period+".json")
    if (bulk/"complete.json").is_file():
        publish(status,{"period":period,"state":"ready","method":"bulk",
                        "checked_at":shanghai_now().isoformat(timespec="seconds")})
        return True
    plan = portfolio_plan(period,cache,state)
    root = cache/("batches-"+period)
    def missing():
        return [n for n in range(len(plan)) if not (root/f"{n:05d}"/"complete.json").is_file()]
    def record(error=None):
        pending = missing()
        now = shanghai_now()
        detail = {"period":period,"groups":len(plan),"complete":len(plan)-len(pending),
                  "remaining":len(pending),"method":"batches","checked_at":now.isoformat(timespec="seconds"),
                  "state":"waiting" if error else "partial" if pending else "ready"}
        if error:
            detail.update(error=error.code,reason=error.provider_reason,
                          retry_at=(now+timedelta(seconds=max(1,error.retry_seconds))).isoformat(timespec="seconds"))
        publish(status,detail)
        return not pending
    pending = missing()
    if pending:
        record()
    for n in pending[:batch_limit]:
        if (bulk/"complete.json").is_file():
            return True
        try:
            pages("fund_portfolio",{"period":period,"ts_code":",".join(plan[n])},root/f"{n:05d}",60,1800)
        except _Failure as error:
            record(error)
            raise
        record()
    return record()


def collect(mode, cache=CACHE):
    days = target_days(count=41)
    latest = days[-1]
    if mode == "size":
        q = quarter(shanghai_now().date())
        for api, prefix, params, size in [
            ("fund_share","otc_share",{"trade_date":q,"market":"O"},1900),
            ("fund_nav","quarter_nav",{"nav_date":q,"market":"O"},3000),
        ]:
            # Fund codes and receipt dates are checked again by the publisher.
            p = cache / (prefix+"-"+datetime.strptime(q,"%Y%m%d").date().isoformat())
            pages(api,params,p,80,size)
        return
    if mode == "seed":
        q = quarter(shanghai_now().date())
        if (cache / ("portfolio-"+q) / "complete.json").exists():
            return
        for code in ("000001.OF","510300.SH","510500.SH","159919.SZ","000011.OF","110022.OF","159915.SZ"):
            if (cache / ("portfolio-"+q) / "complete.json").exists():
                break
            path = cache / ("seed-"+q) / code
            pages("fund_portfolio", {"period":q, "ts_code":code}, path, 4, 2000)
        return
    if mode == "batches":
        return collect_portfolio(quarter(shanghai_now().date()),cache,STATE)
    if mode == "disclosures":
        q = quarter(shanghai_now().date())
        if (cache / ("portfolio-"+q) / "complete.json").exists():
            return
        dates = Counter()
        for part in sorted((cache/("portfolio-"+q)).glob("[0-9]*.json")):
            dates.update(r["ann_date"] for r in read(part)["rows"] if r.get("end_date")==q and dated(r.get("ann_date")))
        # Completed announcement dates are independently verifiable full disclosures.
        # A small date partition can publish while the broad quarter is still loading.
        for announced in sorted(dates,key=dates.get):
            if (cache/("portfolio-"+q)/"complete.json").exists():
                break
            pages("fund_portfolio",{"period":q, "ann_date":announced},
                  cache/("disclosures-"+q)/announced,60,2500)
        return
    if mode == "portfolio":
        q = quarter(shanghai_now().date())
        # Broad queries can run into an upstream offset cap. Do not let a
        # rejected bulk offset block every small group under the same gate.
        if not collect_portfolio(q,cache,STATE):
            return
        previous = quarter(datetime.strptime(q,"%Y%m%d").date())
        collect_portfolio(previous,cache,STATE)
        return
    if mode == "nav":
        now = shanghai_now()
        late = nav_cache.recent_disclosures(now)
        try:
            for age,day in enumerate(late):
                try:
                    nav_cache.refresh(fetch,day,now,age,cache)
                except _Failure as exc:
                    print("fund_nav", day, exc.code, flush=True)
                    if exc.code not in {"incomplete_snapshot","conflicting_snapshot","empty_response"}:
                        return
        finally:
            # Share the newer 22:37 release with the public directory even
            # when a subsequent older snapshot or weekly archive must wait.
            if cache == CACHE:
                changed = publish_disclosures(STATE/"request-usage/public-otc-funds.json",
                                              cache, shanghai_now())
                if changed:
                    print("fund_nav directory updated", changed, flush=True)
        # Historical weekly backfill never issues a second request for a validated day.
        for day in reversed(days[::5]):
            path=cache/("fund_nav-"+day)
            if not late or day>=late[0] or day in late or (path/nav_cache.PART).is_file():
                continue
            if (path/"complete.json").is_file():
                continue
            try:
                nav_cache.refresh(fetch,day,now,4,cache)
            except _Failure as exc:
                print("fund_nav",day,exc.code,flush=True)
                if exc.code!="empty_response":
                    return
        return
    picks = sorted(set(days[::5] + days[-3:]), reverse=True)
    paused = set()
    for day in picks:
        params = {"trade_date":day.replace("-","")}
        # These endpoints have independent permissions and publication clocks.
        # A missing share packet should not skip a confirmed market close.
        jobs = [("etf_share_size", 15, day in days[-2:])]
        if mode=="etf" and day in days[-3:]:
            jobs.append(("fund_daily", 5, day==latest))
        for api, limit, refresh in jobs:
            if api in paused:
                continue
            try:
                pages(api, params, cache / f"{api}-{day}", limit, refresh=refresh)
            except _Failure as exc:
                print(api, day, exc.code, flush=True)
                if exc.code in {"rate_limited","upstream_cooldown","gate_unavailable","budget_exhausted"}:
                    return
                # fetch() already retried transient failures through the shared gate.
                paused.add(api)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode", choices=["etf","nav","portfolio","seed","size","disclosures","batches"])
    parser.add_argument("--cache", type=Path, default=CACHE)
    args=parser.parse_args()
    try:
        collect(args.mode,args.cache)
    except _Failure as error:
        # A systemd restart cannot shorten a shared denial. Keep the last
        # completed partitions and retry on the ordinary timer after expiry.
        if args.mode not in {"portfolio","batches"} or error.code not in {"api_denied","rate_limited","upstream_cooldown","http_error"}:
            raise
        print("持仓采集延后",error.code,error.provider_reason or "",error.retry_seconds,flush=True)
    if args.mode == "nav" and args.cache == CACHE:
        # The primary NAV feed has already finished and been published. Failure
        # of the separate return feed must not restart the NAV collector.
        from money_market_disclosures import collect as collect_returns
        try:
            collect_returns(STATE)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
            print("money_fund deferred", type(error).__name__, flush=True)
        else:
            # If the regulator signalled an outage during the return
            # pass, leave it alone until the next scheduled collection.
            from filing_nav import collect as collect_filings, collect_listed
            try:
                if collect_filings(STATE) is not False:
                    collect_listed(STATE)
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
                print("fund_filings deferred",type(error).__name__,flush=True)
