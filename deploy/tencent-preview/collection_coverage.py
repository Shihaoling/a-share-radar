"""Small, allowlisted collection receipts for the public reader and assistant.

No credentials, retry timestamps, individual job details, paths, holdings,
provider messages or private dashboard dictionaries are projected.
"""
from datetime import date,datetime
import json
from pathlib import Path
import re

from pipeline.calendar import is_trading_day, previous_trading_day, shanghai_now

NAME="public-market-coverage.json"
STOCK=re.compile(r"\d{6}\.(?:SH|SZ|BJ)")
SPAN=60


def load(path):
    try:
        with path.open("rb") as fp:
            raw=fp.read(500001)
        value=json.loads(raw) if len(raw)<=500000 else {}
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def natural(n,limit=100000):
    return type(n) is int and 0<=n<=limit


def session(day,now):
    try:
        return (isinstance(day,str) and day==date.fromisoformat(day).isoformat()
                and day<=now.date().isoformat() and is_trading_day(day) is True)
    except ValueError:
        return False


def timestamp(value,now):
    try:
        t=datetime.fromisoformat(value)
        if t.utcoffset() is not None and t<=now:
            return shanghai_now(t).isoformat(timespec="seconds")
    except (ValueError,TypeError,OverflowError):
        pass


def minutes(report,review,now):
    day=report.get("trade_date")
    attempted=report.get("stock_codes_attempted")
    complete=report.get("complete_stock_minutes")
    checked=timestamp(report.get("checked_at"),now)
    if (not session(day,now) or not checked or checked[:10]<day
            or not natural(attempted) or not natural(complete,attempted) or not attempted):
        return
    result=dict(day=day,checked_at=checked,attempted=attempted,complete=complete,per_day=240)
    if (review.get("trade_date")!=day or review.get("undated_stock_universe") is not False
            or not timestamp(review.get("checked_at"),now)):
        return result
    daily=review.get("daily")
    if not isinstance(daily,dict) or not isinstance(daily.get("stock"),dict):
        return result
    stock=daily["stock"]
    total=stock.get("expected")
    halted=review.get("stock_full_session_suspensions")
    if (natural(total) and isinstance(halted,list)
            and all(isinstance(c,str) and STOCK.fullmatch(c) for c in halted)
            and len(halted)==len(set(halted)) and total-len(halted)>=attempted
            and stock.get("missing")==[]):
        result.update(eligible=total-len(halted),suspended=len(halted))
    return result


def code_day(item,day,currency):
    if not isinstance(item,dict) or item.get("date")!=day:
        return False
    if currency=="HKD" and item.get("closed") is True:
        return True
    legs=item if currency=="HKD" else item.get("main")
    if currency=="CNY" and not (natural(item.get("matched")) and item["matched"]>0
                                and item.get("reported")==item["matched"]):
        return False
    return (item.get("currency")==currency and isinstance(legs,dict)
            and all(type(legs.get(k)) is int for k in ("buy","sell","net"))
            and min(legs["buy"],legs["sell"])>=0 and legs["buy"]-legs["sell"]==legs["net"])


def history(book,progress,public,header,now):
    last=book.get("target_session")
    if not session(last,now):
        return
    day=date.fromisoformat(last)
    days=[]
    while day and len(days)<SPAN:
        days.append(day.isoformat())
        day=previous_trading_day(day)
    if len(days)!=SPAN:
        return
    days.reverse()
    records=book.get("history",[])
    if not isinstance(records,list):
        return
    indexed={}
    for row in records:
        if not isinstance(row,dict) or row.get("date") not in days:
            continue
        if row["date"] in indexed:
            return
        indexed[row["date"]]=row
    local=[d for d in days if code_day(indexed.get(d,{}).get("a"),d,"CNY")]
    south=[d for d in days if code_day(indexed.get(d,{}).get("south"),d,"HKD")]
    closed=sum(indexed[d]["south"].get("closed") is True for d in south)
    result=dict(start=days[0],target=last,goal=SPAN,domestic=len(local),south=len(south),closed=closed)
    if (progress.get("target_session")!=last or progress.get("goal")!=SPAN
            or not timestamp(progress.get("updated_at"),now)):
        return result
    verified=progress.get("verified")
    deferred=progress.get("retry")
    if not isinstance(verified,dict) or not isinstance(deferred,dict):
        return result
    codes={d:v["total"] for d,v in verified.items() if d in local and isinstance(v,dict)
           and natural(v.get("total")) and v["total"]>=indexed[d]["a"]["matched"]}
    published=set()
    bits=header.get("verified")
    done=public.get("published_sessions")
    if (public.get("target")==last and isinstance(done,list)
            and natural(public.get("count"),SPAN) and len(done)==public["count"]
            and all(d in days for d in done) and len(set(done))==len(done)):
        published=set(done).intersection(codes)
    elif (public.get("target")==last and header.get("target_session")==last
            and header.get("schema_version")==1 and header.get("source")=="moneyflow"
            and header.get("sessions")==days and isinstance(bits,list) and len(bits)==SPAN
            and all(type(b) is bool for b in bits) and natural(public.get("count"),SPAN)
            and sum(bits)==public["count"]):
        published={d for d,b in zip(days,bits) if b and d in codes}
    elif codes and public.get("target")==last and public.get("count"):
        # An atomic shard replacement may be in progress. Keep the last
        # consistent receipt and check again on the next projection.
        raise ValueError("publishing")
    def stage(d):
        if d in published:
            return "published"
        if d in codes:
            return "verified"
        if d in deferred:
            return "retry"
        return "pending"
    result["stocks"]=dict(checked_at=timestamp(progress["updated_at"],now),records=sum(codes.values()),
                          verified=len(codes),published=len(published),
                          sessions=[[d,stage(d)] for d in days],
                          daily=[[codes.get(d),indexed[d]["a"]["matched"] if d in local else None,
                                  indexed[d]["south"].get("closed") is True if d in south else None]
                                 for d in days])
    return result


def sealed_dates(all_dates,now):
    """Return aggregate public books keyed by session, excluding unfinished jobs."""
    rows=[]
    for d,book in sorted(all_dates.items()):
        count,total=book.get("stocks"),book.get("eligible")
        pair=book.get("venues")==["SH","SZ"]
        if (not session(d,now) or not natural(total) or not natural(count,total) or not count
                or book.get("minutes")!=count*240
                or not (pair and count<total or "venues" not in book and total==count)):
            continue
        rows.append([d,count,total])
    return rows if 0<len(rows)<=SPAN else []


def date_receipt(archive,d,now):
    """Published books always take precedence over a worker's older progress snapshot."""
    rows=archive.get("sessions")
    if isinstance(rows,list) and len(rows)<=SPAN:
        for row in rows:
            if isinstance(row,list) and len(row)==3 and row[0]==d:
                count,total=row[1:]
                if natural(total) and natural(count,total) and count:
                    if count==total:
                        return f"全市场 {count:,} 只已归档，每只 240 个交易分钟，共 {count*240:,} 条，可回看。"
                    return f"沪深 {count:,} 只已归档，共 {count*240:,} 条。北交所仍在复核，尚未完整开放。"
    for trade_day,when,description in public_pending(archive,now):
        if trade_day==d:
            return f"截至 {when[5:10]} {when[11:16]}，{description}整日尚未开放。"
    return "暂未找到这一天的完整归档回执。"


_DAY=re.compile(r"(?<!\d)(?:(20\d{2})[-年/])?(\d{1,2})[-月/](\d{1,2})(?:日|号)?(?!\d)")


def day_answer(store,text,m,h,want_minutes,want_flows):
    matches=[m for m in _DAY.finditer(text) if m[1] or "月" in m[0] or m[0].endswith(("日","号"))]
    if not matches:
        return
    if len(matches)!=1:
        return "请指定一个交易日，以便同时核对资金和历史分时。",[],None
    year,month,num=matches[0].groups()
    suffix=f"{int(month):02d}-{int(num):02d}"
    stocks=h.get("stocks") or {}
    days,daily=stocks.get("sessions"),stocks.get("daily")
    if not isinstance(days,list) or len(days)!=SPAN or not isinstance(daily,list) or len(daily)!=SPAN:
        return "逐日采集回执暂不可用，请稍后再查。",[],None
    found=[(i,r[0],r[1]) for i,r in enumerate(days) if isinstance(r,list) and len(r)==2
           and session(r[0],store.now) and r[0][5:]==suffix and (not year or r[0][:4]==year)]
    if len(found)!=1:
        return "这一天不在当前 60 个交易日的逐日核验范围内，请核对日期。",[],None
    i,d,status=found[0]
    lines=[f"**{d} 采集记录**"]
    if want_minutes or not want_flows:
        archive=m.get("archive") or {}
        if isinstance(archive,dict):
            lines.append("**历史分时** "+date_receipt(archive,d,store.now))
    if want_flows or not want_minutes:
        row=daily[i]
        labels={"published":"已发布","verified":"已核验，待发布","retry":"待重试","pending":"待补采"}
        if isinstance(row,list) and len(row)==3 and isinstance(status,str) and status in labels:
            n,matched,closed=row
            trusted=status in ("published","verified") and natural(n) and n
            if trusted or status in ("pending","retry"):
                line="**个股资金** "+(f"{n:,} 条记录" if trusted else "")+labels[status]+"。"
                if natural(matched) and matched and (not trusted or matched<=n):
                    line+=f"沪深核对 {matched:,} 只。"
                line+="南向资金"+("休市" if closed is True else "已核验" if closed is False else "待核验")+"。"
                lines.append(line)
    if len(lines)==1:
        return "暂时没有可核对的逐日记录。",[],None
    lines.append("时间均为北京时间。查看逐日核验记录 [1]")
    return "\n\n".join(lines),[dict(ref=1,label="数据采集进度",href="/training-progress/",date=d,count=1)],None


def pending_days(info,idx,now,*,published=()):
    """Expose only aggregate counters. Rechecks may overlap newer writes."""
    if not isinstance(info,dict) or info.get("version")!=1 or not idx:
        return []
    rows=info.get("in_progress")
    checked=timestamp(info.get("checked_at"),now)
    if not checked or not isinstance(rows,list) or not 1<=len(rows)<=3:
        return []
    result=[]
    seen=set(idx).union(published)
    for row in rows:
        if not isinstance(row,dict):
            continue
        d,n,total=row.get("day"),row.get("verified"),row.get("eligible")
        if not (session(d,now) and d<max(idx) and d not in seen and natural(total) and total
                and natural(n,total) and n<total and checked[:10]>=d):
            continue
        seen.add(d)
        out=dict(day=d,verified=n,eligible=total,checked_at=checked)
        closes=row.get("unmatched_closes")
        if natural(closes,total-n) and closes:
            out["unmatched_closes"]=closes
        # Retain a single primary row for older readers, favouring days with
        # more than just pending closing comparisons. Never infer a write.
        later=out.get("unmatched_closes")==total-n
        result.append((later,row.get("reason")!="reading",out))
    return [out for _,_,out in sorted(result,key=lambda item:item[:2])]


def catchup(info,idx,now):
    return next(iter(pending_days(info,idx,now)),None)


def public_pending(archive,now):
    """A single validated stream for both overview and date-specific answers."""
    extra=archive.get("other_days",[])
    if not isinstance(extra,list) or len(extra)>2:
        extra=[]
    seen=set()
    for row in [archive.get("progress"),*extra]:
        if not isinstance(row,dict):
            continue
        d,n,total=row.get("day"),row.get("verified"),row.get("eligible")
        if not session(d,now) or d in seen or not natural(total) or not natural(n,total) or n>=total:
            continue
        checked=timestamp(row.get("checked_at"),now)
        if not checked or checked[:10]<d:
            continue
        seen.add(d)
        rest=total-n
        held=row.get("unmatched_closes")
        note=""
        if natural(held,rest) and held:
            note=(f"北交所 {held:,} 只的收盘价待复核。" if held==rest
                  else f"其中北交所 {held:,} 只的收盘价待复核。")
        yield d,checked,f"已核验 {n:,} / {total:,} 只，还差 {rest:,} 只。"+note


def archive_activity(info,now):
    """Public, minute-rounded event time and five-minute counts. Never infer a write from a heartbeat."""
    if not isinstance(info,dict) or info.get("version")!=1:
        return
    checked=timestamp(info.get("checked_at"),now)
    points=info.get("batches")
    if not checked or not isinstance(points,list) or not 1<=len(points)<=800:
        return
    ceiling=int(datetime.fromisoformat(checked).timestamp())
    last=0
    for point in points:
        if (not isinstance(point,list) or len(point)!=2 or not natural(point[0],ceiling)
                or point[0]<=last or not natural(point[1],144) or not point[1]):
            return
        last=point[0]
    if last<ceiling-90*86400:
        return
    def local(t):
        return datetime.fromtimestamp(t-t%60,shanghai_now(now).tzinfo).isoformat(timespec="seconds")
    report=dict(last_at=local(last))
    end=int(now.timestamp())
    # Up to twelve clock-aligned bins, including this partial five-minute interval.
    start=max(end//300*300-3300,points[0][0])
    if start<=last:
        buckets=[0]*(end//300-start//300+1)
        for t,n in points:
            if t>=start:
                buckets[t//300-start//300]+=n*240
        report.update(from_at=local(start),through=local(end),minutes=buckets)
    return report


def activity_text(item,now,*,charts=None):
    """Use successful transactions only. A fresh publication by itself proves nothing."""
    if not isinstance(item,dict) or not (last:=timestamp(item.get("last_at"),now)):
        return ""
    line=f"分时最近一次核验入库在 {last[5:10]} {last[11:16]}。"
    if (now-datetime.fromisoformat(last)).total_seconds()>900:
        return line+"近 15 分钟还没有读到新的入库记录。"
    start=timestamp(item.get("from_at"),now)
    end=timestamp(item.get("through"),now)
    counts=item.get("minutes")
    if not (start and end and start<=last<=end and isinstance(counts,list)
            and 0<len(counts)<=12 and all(natural(n,240000) and n%240==0 for n in counts) and sum(counts)):
        return line
    first=datetime.fromisoformat(start)
    begin=int(first.timestamp())//300
    stop=int(datetime.fromisoformat(end).timestamp())//300
    stamp=int(datetime.fromisoformat(last).timestamp())//300
    if (stop-begin+1!=len(counts) or not counts[stamp-begin] or any(counts[stamp-begin+1:])):
        return line
    prefix=start[11:16] if start[:10]==end[:10] else start[5:10]+" "+start[11:16]
    period=f"{prefix} 至 {end[11:16]}" if start!=end else prefix
    # A series is informative once several periods exist. Keep both edges
    # and merge adjacent bins in long windows so every bar stays readable.
    if charts is not None and len(counts)>=3 and sum(bool(v) for v in counts)>=2:
        step=1 if len(counts)<=6 else 2
        groups=[]
        for i in range(0,len(counts),step):
            left=datetime.fromtimestamp((begin+i)*300,first.tzinfo) if i else first
            groups.append([left.strftime("%H:%M"),sum(counts[i:i+step])])
        charts.append(dict(ref=1,name="分时补采",metric=f"每 {step*5} 分钟",unit="条",
                           amounts=groups,day=period,live="",basis="按起始时刻分组，首尾时段可能不满。仅计核验通过的新记录。"))
    return f"盘后补采有新增。{period} 核验了 {sum(counts):,} 条分钟记录。"+line


def project(state,now):
    state=Path(state)
    private=state/"asset-research"
    cache=state/"relay/capital-flows/stock-history"
    site=state/"quote-output/capital-flows"
    data={"schema_version":1}
    m=minutes(load(private/"stock-minute-recovery-report.json"),load(private/"evening-gap-report.json"),now)
    if m:
        import stock_minute_books as archive
        all_dates=archive.books(state,now)
        paired=[d for d,v in all_dates.items() if v.get("venues")==["SH","SZ"]]
        idx={d:v for d,v in all_dates.items() if "venues" not in v and v.get("stocks")==v.get("eligible")}
        if idx:
            m["archive"]=dict(days=len(idx),first=min(idx),last=max(idx),capacity=archive.N)
            if rows:=sealed_dates(all_dates,now):
                m["archive"]["sessions"]=rows
            if paired and len(idx)+len(paired)<=archive.N:
                m["archive"]["sh_sz_only"]=len(paired)
            pending=load(private/archive.FOLDER/"catchup.json")
            work=pending_days(pending,idx,now,published=(row[0] for row in (rows or [])))
            if work:
                m["archive"]["progress"]=work[0]
            if len(work)>1:
                m["archive"]["other_days"]=work[1:]
            if activity:=archive_activity(pending,now):
                m["archive"]["activity"]=activity
        data["minutes"]=m
    public=load(cache/"public.json")
    # Older publishers recorded only the count. All shards carry the same
    # session flags. During rollout any one complete header confirms the set.
    header={}
    if "published_sessions" not in public:
        first=next(site.glob("stock-history-[0-9][0-9][0-9].json"),None)
        if first:
            header=load(first)
    h=history(load(site/"overview.json"),load(cache/"progress.json"),public,header,now)
    if h:
        data["history"]=h
    return data


def publish(state,write,now):
    dest=Path(state)/"request-usage"/NAME
    new=project(state,now)
    if len(new)>1 and new!=load(dest):
        write(dest,new)


def interested(text):
    if len(text)>128 or re.search(r"\d{6}|股票代码|这一只|这只股|该股|额度|限流|日志|令牌|后台|接口|服务器|密码|指数|板块|行业|模型|研报|公告|资讯|训练|日线|排名|相比|往日此刻|具体.*股票|哪些股",text):
        return False
    return (bool(re.search(r"补采|采集进度|数据采集|补齐|补全|缺多少|还缺|覆盖率|数据进度|漏采",text))
            and bool(re.search(r"资金|股票|个股|分时|分钟|南向|两市|行情|数据采集进度|(?:收盘后|盘后|夜间|晚上).{0,10}补采|^采集进度",text)))


def answer(store,text):
    if not hasattr(store,"state") or not hasattr(store,"load"):
        return
    info=store.load(store.state/"request-usage",NAME)
    if not isinstance(info,dict) or info.get("schema_version")!=1:
        return
    m=info.get("minutes") or {}
    h=info.get("history") or {}
    lines=[]
    charts=[]
    asof=[]
    want_minutes=bool(re.search("分时|分钟",text))
    want_flows=bool(re.search("资金|南向",text))
    if result:=day_answer(store,text,m,h,want_minutes,want_flows):
        return result
    if (want_minutes or not want_flows) and session(m.get("day"),store.now):
        day=m["day"]
        n=m.get("complete")
        attempted=m.get("attempted")
        goal=m.get("eligible")
        if (natural(attempted) and attempted>0 and natural(n,attempted) and m.get("per_day")==240
                and (checked:=timestamp(m.get("checked_at"),store.now))):
            if natural(goal) and goal>=attempted and natural(m.get("suspended")):
                line=f"**股票分钟** {day} 已补齐 {n:,} / {goal:,} 只，每只 240 个交易分钟。"
                if n<goal:
                    line+=f"还有 {goal-n:,} 只待核对。"
                if m["suspended"]:
                    line+=f"全天停牌的 {m['suspended']} 只单列。"
            else:
                line=f"**股票分钟** {day} 已检查 {attempted:,} 只股票，其中 {n:,} 只具备 240 个交易分钟。全部应采股票数还在核对。"
            line+=f"核对时间为 {checked[5:10]} {checked[11:16]}。"
            a=m.get("archive")
            if (isinstance(a,dict) and type(a.get("days")) is int and 1<=a["days"]<=60
                    and session(a.get("first"),store.now) and session(a.get("last"),store.now)):
                line+=f"\n\n**回看范围** 个股历史分时可回看 {a['days']} 个交易日，从 {a['first']} 至 {a['last']}。"
                if a.get("capacity")==60 and a["days"]<60:
                    line+=f"近 60 个交易日仍有 {60-a['days']} 天未完整开放。"
                extra=a.get("sh_sz_only")
                if extra and natural(extra,60-a["days"]):
                    line+=f"其中 {extra} 天沪深已可回看，北交所的收盘价仍在复核。"
            if isinstance(a,dict):
                for trading,last,description in public_pending(a,store.now):
                    line+=f"\n\n截至 {last[5:10]} {last[11:16]}，{trading} {description}"
            if isinstance(a,dict) and (recent:=activity_text(a.get("activity"),store.now,charts=charts)):
                lines.append(recent)
            lines.append(line)
            asof.append(day)
    if ((want_flows or not want_minutes) and session(h.get("target"),store.now)
            and session(h.get("start"),store.now) and h.get("goal")==SPAN):
        s=h.get("stocks") or {}
        latest=h["target"]
        start=h["start"]
        if (natural(s.get("verified"),SPAN) and natural(s.get("published"),s["verified"])
                and natural(s.get("records"),SPAN*100000) and timestamp(s.get("checked_at"),store.now)):
            verified=s["verified"]
            published=s["published"]
            line=(f"**个股资金** 从 {start} 至 {latest}，已核验 {verified}/{SPAN} 个交易日，共 {s['records']:,} 条记录。"
                  f"网页已发布 {published} 天。")
            if verified<SPAN:
                line+=f"还需核验 {SPAN-verified} 天，盘后空闲时按缺口续采。"
            if published<verified:
                line+=f"另有 {verified-published} 天已核验，等待分批发布。"
            lines.append(line)
            asof.append(latest)
        if (natural(h.get("domestic"),SPAN) and natural(h.get("south"),SPAN)
                and natural(h.get("closed"),h["south"])):
            lines.append(f"**资金汇总** 截至 {latest}，沪深已核对 {h['domestic']}/{SPAN} 天，南向资金已核对 {h['south']}/{SPAN} 天，其中 {h['closed']} 天为休市。")
            asof.append(latest)
    if not lines:
        return
    lines.append("时间均为北京时间。查看逐日核验记录 [1]")
    sources=[dict(ref=1,label="数据采集进度",href="/training-progress/",date=max(asof),count=1)]
    return "\n\n".join(lines),sources,dict(charts=charts) if charts else None
