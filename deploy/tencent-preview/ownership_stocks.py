"""Match events to *the same named holder* in a dated register, never to a broker/seat."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import math
import re
import unicodedata

from institutional_holdings import full_report, recent_periods, trusted_report, valid_day
from ownership_collect import EVENT, eligible
from ownership_feeds import EM, fetch, read
from relay_quotes import publish

NOMINEE = "香港中央结算(代理人)有限公司"
CUSTODY = re.compile(r"香港中央结算|中央证券存管|HKSCC|NOMINEE|汇丰代理人|客户信用交易担保证券账户|中央結算", re.I)
NON_TRADE = (
    ("rename", r"股东.*(?:名称变更|更名|变更名称|名称发生变更)"),
    ("transfer", r"无偿划转|国有.*划转|司法.*过户|协议转让|股份划转|非交易过户|股份.*过户登记|分割.*股份|继承"),
    ("capital", r"转增股本|配股.*结果|发行股份购买|被动(?:稀释|减少|增加)|回购注销|可转债转股|股份拆细"),
)
METHODS = ("竞价交易", "集中竞价", "竞价买入", "大宗交易", "盘后定价", "二级市场", "二级市场以及大宗交易", "二级市场买卖")


def stamp(value):
    if isinstance(value, str):
        return valid_day(value[:10].replace("-", ""))
    return ""


def identity(name):
    """Spacing and typography only. Never collapse a group and its subsidiaries."""
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or ""))).upper()
    key = key.translate(str.maketrans("—–", "--"))
    if key in ("HKSCCNOMINEESLIMITED", "香港中央结算代理人有限公司",
               NOMINEE + "(HKSCCNOMINEESLIMITED)", "HKSCCNOMINEESLIMITED("+NOMINEE+")"):
        return NOMINEE
    return key


def numeric(raw, *, allow_zero=False):
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isfinite(value) and (value > 0 or (value == 0 and allow_zero)):
        return value
    return None


def quantity(value, scale=1):
    try:
        n = Decimal(str(value)) * scale
        if n.is_finite() and n and abs(n) < 10**15 and n == int(n):
            return int(n)
    except (ValueError, InvalidOperation, OverflowError):
        pass
    return None


def register(rows, hk=False):
    """Rows for a single issuer and report date. Keep all ranks for the prior-period lookup."""
    by_name = {}
    for x in rows:
        key = identity(x["name"])
        if not key or not x["shares"] or x["shares"] < 0:
            return []
        if key in by_name and (by_name[key]["shares"], by_name[key]["pct"]) != (x["shares"], x["pct"]):
            # A repeated company name with two different counts may be a class split
            # or a misread footnote. Choosing either figure would move other ranks.
            return []
        by_name[key] = x
    ordered = sorted(by_name.values(), key=lambda x:-x["shares"])
    if not hk and (len(ordered) < 3 or sum(x.get("pct") or 0 for x in ordered[:3]) > 100.01):
        return []
    for i, x in enumerate(ordered):
        x["rank"] = ordered[i-1]["rank"] if i and x["shares"] == ordered[i-1]["shares"] else i+1
        if CUSTODY.search(x["name"]):
            x["nominee"] = True
    return ordered


def hong_kong(rows):
    """Rank the named interests, pooling distinct ordinary classes of one holder only."""
    groups = defaultdict(dict)
    common = {"普通股","A股","H股","B股","A类股份","B类股份","Z类股份","Y类股份"}
    classes = sorted({x.get("SHARES_TYPE") for x in rows} & common)
    for r in rows:
        share_class = r.get("SHARES_TYPE")
        if share_class not in common:
            continue
        key = identity(r["HOLDER_NAME"])
        prior = groups[key].get(share_class)
        if prior and prior.get("TOTAL_SHARES") != r.get("TOTAL_SHARES"):
            return [], ""
        groups[key][share_class] = r
    items = []
    for distinct in groups.values():
        lines = list(distinct.values())
        parts = [{"class":c, "shares":quantity(r.get("TOTAL_SHARES"))} for c,r in distinct.items()]
        if any(not p["shares"] or p["shares"] < 0 for p in parts):
            return [], ""
        amount = sum(p["shares"] for p in parts)
        ratios = [numeric(x.get("TOTAL_SHARES_RATIO"),allow_zero=True) for x in lines]
        pct = None
        if None not in ratios and 0 <= sum(ratios) <= 100:
            # Some reports use a different percentage denominator for each class.
            # Only add ratios consistent with the same total capital, allowing rounding.
            if all(abs(x - sum(ratios)*part["shares"]/amount) < 0.011 for x,part in zip(ratios, parts)):
                pct = round(sum(ratios), 5)
        direct = [quantity(x.get("DIRECT_SHARES")) for x in lines]
        items.append({"name":lines[0]["HOLDER_NAME"], "shares":amount, "pct":pct,
                      "parts":parts if len(classes) > 1 else [],
                      "direct":sum(direct) if all(n and n > 0 for n in direct) and sum(direct)<=amount else None,
                      "basis":"、".join(dict.fromkeys(x["HOLD_IDENTITY"] for x in lines if x.get("HOLD_IDENTITY")))})
    return register(items, hk=True), "、".join(classes)


def registries(cache, catalog, today, *, supplement=True):
    results = defaultdict(dict)
    cut = today.isoformat()
    for period in recent_periods(today):
        batches = defaultdict(list)
        for row in read(cache/f"cn-{period}.json").get("rows", ()):
            code = row.get("ts_code")
            notice = valid_day(row.get("ann_date"))
            if (code not in catalog or row.get("end_date") != period or
                    not valid_day(period) <= notice <= cut or not row.get("holder_name")):
                continue
            batches[code, notice].append(row)
        for (code, ann), rows in sorted(batches.items()):
            items = []
            for r in rows:
                pct = numeric(r.get("hold_ratio"), allow_zero=True)
                items.append({"name": r["holder_name"], "shares": quantity(r.get("hold_amount")),
                              "pct": pct if pct is not None and pct <= 100 else None})
            ordered = register(items)
            if ordered:
                results[code][valid_day(period)] = {"notice": ann, "holders": ordered}
    if supplement:
        for code, item in read(cache/"exceptions.json").get("records",{}).items():
            if code in catalog and item.get("period") and item["period"] <= cut:
                results[code].setdefault(item["period"],item)
    batches = defaultdict(list)
    for row in read(cache/"hk.json").get("rows", ()):
        code = row.get("SECUCODE")
        reported, notice = stamp(row.get("REPORT_DATE")), stamp(row.get("NOTICE_DATE"))
        if (code not in catalog or not reported or not reported <= notice <= cut or
                "股东" not in (row.get("EQUITY_TYPE") or "") or not row.get("HOLDER_NAME")):
            continue
        batches[code, reported, notice].append(row)
    for (code, period, ann), rows in sorted(batches.items()):
        ordered, classes = hong_kong(rows)
        if ordered:
            results[code][period] = {"notice": ann, "holders": ordered, "class": classes}
    if supplement:
        for code, history in read(cache/"hk-alternative.json").get("items",{}).items():
            if code in catalog and code not in results:
                results[code] = {d:x for d,x in history.items() if d<=cut and x.get("holders")
                                 and (today-date.fromisoformat(d)).days<=750}
    return results


def verify_register(code, period, listed, today, get=fetch):
    """Independent ranked table for a missing/contradictory register or a recent IPO."""
    criterion = "" if listed and listed > period else f"(END_DATE='{period}')"
    raw = get(EM, {"reportName":"RPT_DMSK_HOLDERS", "columns":"ALL", "pageSize":20, "pageNumber":1,
                   "sortColumns":"END_DATE,HOLD_NUM","sortTypes":"-1,-1","source":"WEB","client":"WEB",
                   "filter":f'(SECURITY_CODE="{code[:6]}")'+criterion},
              "https://data.eastmoney.com/gdfx/stock/"+code[:6]+".html")
    rows = (raw.get("result") or {}).get("data") or []
    if not criterion:
        rows = [r for r in rows if stamp(r.get("END_DATE"))==listed and r.get("REPORT_TYPE") in ("首发上市","增发上市")]
    if len(rows)<3:
        return None
    first = rows[0]
    at, ann = stamp(first.get("END_DATE")), stamp(first.get("NOTICE_DATE"))
    ipo = first.get("REPORT_TYPE") in ("首发上市","增发上市")
    if not (ann and at and max(at,ann) <= today.isoformat() and (
            (ipo and listed==at and ann <= at) or
            (not ipo and at==period and ann>=period and first.get("REPORT_TYPE")=="定期报告"))):
        return None
    items = []
    for r in rows:
        if (r.get("SECUCODE")!=code or not r.get("HOLDER_NAME") or stamp(r.get("END_DATE"))!=at
                or stamp(r.get("NOTICE_DATE"))!=ann or r.get("REPORT_TYPE")!=first["REPORT_TYPE"]):
            return None
        items.append({"name":r["HOLDER_NAME"],"shares":quantity(r.get("HOLD_NUM")),
                      "pct":numeric(r.get("HOLD_RATIO"),allow_zero=True)})
    ranked = register(items)
    if len(ranked)<3 or any(rows[i].get("RANK")!=ranked[i]["rank"] for i in range(3)):
        return None
    return {"period":at,"notice":ann,"holders":ranked,"alternative":True,"ipo":ipo}


def fill_exceptions(cache, state, today, *, cap=30):
    import time
    listed = {r[0]:r[3] for r in read(state/"quote-output/equities/catalog.json").get("CN",())}
    if len(listed)<4000:
        return
    primary = registries(cache,listed,today,supplement=False)
    period = next((valid_day(q) for q in recent_periods(today)
                   if sum(valid_day(q) in v for v in primary.values())>=len(listed)*.94),None)
    if not period:
        return
    path = cache/"exceptions.json"
    old = read(path)
    records, checks = old.get("records",{}),old.get("checked",{})
    used = 0
    for code, debut in listed.items():
        if period in primary[code] or records.get(code,{}).get("period","")>=period:
            continue
        if checks.get(code)==today.isoformat():
            continue
        if used:
            time.sleep(1.6)
        result = verify_register(code,period,debut,today)
        if result:
            records[code] = result
        checks[code] = today.isoformat()
        publish(path,{"records":records,"checked":checks})
        used += 1
        if used>=cap:
            break


def snapshots(history, hk=False):
    dates = sorted(history, reverse=True)
    if not dates:
        return {}
    end = dates[0]
    current = history[end]
    prior = dates[1] if len(dates) > 1 else None
    if hk and prior and history[prior].get("class") != current.get("class"):
        prior = None
    old = {identity(x["name"]):x for x in history[prior]["holders"]} if prior else {}
    items = []
    for item in current["holders"][:3]:
        holder = dict(item)
        prev = old.get(identity(holder["name"]))
        if prev and {r["class"] for r in holder.get("parts", ())} == {r["class"] for r in prev.get("parts", ())}:
            holder.update(previous_shares=prev["shares"], previous_rank=prev["rank"],
                          delta=holder["shares"]-prev["shares"])
        items.append(holder)
    total = None
    if not hk and len(items) == 3 and all(x["pct"] is not None for x in items):
        total = round(sum(x["pct"] for x in items), 5)
    return {"period": end, "notice": current["notice"], "previous": prior,
            "ipo":bool(current.get("ipo")), "alternative":bool(current.get("alternative")), "ths":bool(current.get("ths")),
            "share_class": current.get("class"), "holders": items, "concentration": total,
            "tie": len(current["holders"]) > 3 and current["holders"][3]["rank"] == items[-1]["rank"]}


def filings(cache, state, today):
    periods = recent_periods(today)
    registers, notices = {}, defaultdict(list)
    paths = {p.name:p for p in (cache/"archive").glob("????-??-??.json")}
    paths.update({p.name:p for p in (state/"quote-output/company-announcements").glob("????-??-??.json")})
    oldest = (today-timedelta(days=125)).isoformat()
    for key, path in sorted(paths.items(), reverse=True):
        day = stamp(key)
        if not valid_day(periods[-1]) <= day <= today.isoformat():
            continue
        when = date.fromisoformat(day)
        for x in read(path).get("announcements", ()):
            title, code = x.get("title"), x.get("code")
            if not code or day != x.get("date") or not eligible(title) or not trusted_report(x.get("url")):
                continue
            if day >= oldest and EVENT.search(title):
                notices[code].append({"date":day, "title":title, "url":x["url"]})
            elif "报告" in title:
                for q in periods:
                    if valid_day(q) <= day and full_report(title, q, when):
                        registers[code, valid_day(q), day] = x["url"]
                        break
    # Where possible reuse links already checked by the quarterly service.
    for p in read(state/"quote-output/institutional-holdings.json").get("periods", ()):
        for row in p.get("rows", ()):
            if trusted_report(row.get("report_url")):
                registers.setdefault((row["code"],p["period"],row["disclosed_on"]), row["report_url"])
    return registers, notices


def activities(cache, catalog, today):
    """Private normalized events, never treated as cash flow without an identified transaction."""
    events = defaultdict(list)
    codes = {c.split(".")[0]:c for c in catalog if not c.endswith(".HK")}
    cutoff = (today-timedelta(days=120)).isoformat()
    checkpoints = {}

    forms = {(x["code"],identity(x["name"]),x["event"],x["change"],x["after"]):(serial,x)
             for serial,x in read(cache/"hkex.json").get("forms",{}).items()}

    def push(code, holder, begin, end, notice, signed, price, source, method="", *, rights=False, official=None):
        key = identity(holder)
        if (code not in catalog or key in {"", "机构专用", "投资者", "其他"} or not signed or
                not end or not cutoff <= (notice or end) <= today.isoformat() or begin > end
                or end > (notice or today.isoformat())):
            return
        x = {"start":begin or None, "end":end, "notice":notice or None, "change":signed,
             "price":numeric(price), "sources":[source], "method":method or "",
             "kind":"rights" if rights else "trade" if method in METHODS or method=="实益拥有人买卖" else "reported"}
        if official:
            serial, form = official
            x["sources"].insert(0,"hkex")
            x.update(filed=form["filed"], currency="HKD", price=form["price"],
                     url=f"https://di.hkex.com.hk/di/{form['table']}.aspx?fn={serial}&lang=ZH")
        events[code, key].append(x)

    for feed in ("trades", "em", "sz", "sh", "di"):
        raw = read(cache/(feed+".json"))
        if raw.get("checked"):
            checkpoints[feed] = raw["checked"]
        for r in raw.get("rows", ()):
            if feed == "trades":
                n = quantity(r.get("change_vol"))
                if n and n > 0 and r.get("in_de") in ("IN","DE"):
                    push(r.get("ts_code"),r.get("holder_name"),valid_day(r.get("begin_date")),
                         valid_day(r.get("close_date")),valid_day(r.get("ann_date")),
                         n if r["in_de"] == "IN" else -n, r.get("avg_price"), "primary")
            elif feed == "em":
                n = quantity(r.get("CHANGE_NUM_SYMBOL"), 10_000)
                if n and ("增持" if n > 0 else "减持") == r.get("DIRECTION"):
                    push(codes.get(r.get("SECURITY_CODE")),r.get("HOLDER_NAME"),stamp(r.get("START_DATE")),
                         stamp(r.get("END_DATE")),stamp(r.get("NOTICE_DATE")),n,r.get("TRADE_AVERAGE_PRICE"),
                         "em",r.get("MARKET"))
            elif feed == "sh" and r.get("STOCK_TYPE")=="A股" and r.get("CURRENCY_TYPE")=="人民币":
                d = stamp(r.get("CHANGE_DATE"))
                if r.get("CHANGE_REASON") in METHODS:
                    push(str(r.get("COMPANY_CODE"))+".SH",r.get("NAME"),d,d,stamp(r.get("FORM_DATE")),
                         quantity(r.get("CHANGE_NUM")),r.get("CURRENT_AVG_PRICE"),"sh",r["CHANGE_REASON"])
            elif feed == "sz":
                # The exchange labels the person and related-party name separately. Require self.
                if (r.get("gxlb") == "本人" and identity(r.get("ggxm")) == identity(r.get("gdxm"))
                        and r.get("bdyy") in METHODS):
                    d = stamp(r.get("jyrq"))
                    push(str(r.get("zqdm"))+".SZ", r.get("gdxm"), d, d, "",
                         quantity(r.get("bdgs"),10_000),r.get("bdjj"),"sz",r["bdyy"])
            elif feed == "di" and r.get("POSITION_TYPE") == "L":
                d, act = stamp(r.get("EVENT_DATE")), r.get("ACT") or ""
                change = quantity(r.get("CHANGE_SHARES"))
                if change and (("买入" in act and change < 0) or ("完成出售" in act and change > 0)):
                    continue
                # The HK issuer may be denominated in HKD, CNY or USD, and indirect
                # interest notifications can repeat up the control chain. Do not infer cash.
                is_trade = r.get("HOLDER_TYPE") == "实益拥有人" and act in ("你买入了股份","你完成出售股份")
                official = forms.get((r.get("SECUCODE"),identity(r.get("HOLDER_NAME")),d,change,quantity(r.get("AFTER_HOLD_SHARES"))))
                if official and (not is_trade or official[1]["price"]!=numeric(r.get("EXCHANGE_AVERAGE_PRICE"))):
                    official = None
                push(r.get("SECUCODE"), r.get("HOLDER_NAME"), d, d, "", change, None, "di",
                     "实益拥有人买卖" if is_trade else "好仓权益变动", rights=not is_trade, official=official)
    return events, checkpoints


def combine(rows, filings):
    # Prefer venue data. Merge only an identical, dated volume, never sum overlapping
    # progress reports or split interval disclosures across the trading calendar.
    grouped = {}
    priority = {"sh":0, "sz":0, "hkex":0, "em":1, "primary":2, "di":3}
    for raw in sorted(rows, key=lambda x:(priority[x["sources"][0]], x["kind"] != "trade")):
        key = raw["start"], raw["end"], raw["change"]
        if key not in grouped:
            grouped[key] = {**raw, "sources":list(raw["sources"])}
            continue
        record = grouped[key]
        record["notice"] = max(record.get("notice") or "", raw.get("notice") or "") or None
        record["sources"].extend(k for k in raw["sources"] if k not in record["sources"])
        if record["price"] and raw["price"] and abs(record["price"]-raw["price"]) > 0.011:
            record["price_conflict"] = True
        elif not record["price"]:
            record["price"] = raw["price"]
    result = []
    for x in grouped.values():
        x["daily"] = bool(x["start"] and x["start"] == x["end"])
        links = [f for f in filings if f["date"] == x["notice"]]
        if links:
            related = [a for a in links if ("增持" if x["change"] > 0 else "减持") in a["title"]]
            x["links"] = (related or links)[:3]
            if not related and not set(x["sources"]).intersection({"sz","sh"}):
                for kind, pattern in NON_TRADE:
                    marks = [a for a in links if re.search(pattern, a["title"])]
                    if marks:
                        x["kind"], x["links"] = kind, marks[:2]
                        x["method"] = ""
                        break
        if x["kind"] in ("rename", "capital"):
            x["change"] = None
        if x.get("price_conflict") or x["kind"] not in ("reported", "trade"):
            x["price"] = None
        if x["kind"] == "trade" and x["price"] and x["change"]:
            x["estimated"] = round(abs(x["change"])*x["price"], 2)
        result.append(x)
    return sorted(result, key=lambda x:(x["notice"] or x["end"], x["end"]), reverse=True)


def shares(n):
    if abs(n) >= 100_000_000:
        return f"{abs(n)/100_000_000:,.2f} 亿股"
    if abs(n) >= 10_000:
        return f"{abs(n)/10_000:,.2f} 万股"
    return f"{abs(n):,} 股"


def explain(packet):
    """One issuer-specific observation with an explicit date and comparison basis."""
    holders = packet["holders"]
    comparable = [r for r in holders if r.get("delta") is not None and not r.get("nominee")]
    changes = [r for r in comparable if r["delta"]]
    sentences = []
    if packet["market"] == "CN" and packet["concentration"] is not None:
        qualifier = "（含名义持股）" if any(r.get("nominee") for r in holders) else ""
        sentences.append(f"前三大股东合计持有 {packet['concentration']:.2f}%{qualifier}。")
    elif packet.get("ths"):
        sentences.append(f"按可核实名册列出 {len(holders)} 名主要股东，股数由万股换算，可能有舍入。")
    elif packet["market"] == "HK":
        sentences.append(f"按港股披露权益列出 {len(holders)} 名主要股东，控制链可能重叠，比例不相加。")
    else:
        sentences.append(f"期末名册列首的是{holders[0]['name']}。")
    if changes:
        lead = max(changes,key=lambda x:abs(x["delta"]))
        direction = "增加" if lead["delta"] > 0 else "减少"
        sentences.append(f"较 {packet['previous']}，第 {lead['rank']} 名持股{direction} {shares(lead['delta'])}。")
    elif comparable:
        sentences.append(f"较 {packet['previous']}，{len(comparable)} 名可比股东的期末股数持平。")
    recent = next((e for e in packet["events"] if e["end"] > packet["period"]), None)
    if recent:
        tag = f"第 {recent['rank']} 名"
        if recent["kind"] == "trade":
            action = "买入" if recent["change"] > 0 else "卖出"
            when = recent["end"] if recent["daily"] else "截至 "+recent["end"]+" 的披露区间内"
            sentences.append(f"{when}，{tag}{action} {shares(recent['change'])}。")
        elif recent["kind"] == "transfer":
            sentences.append("期后有股份转让或划转披露，当前排名可能已有变化。")
        elif recent["kind"] == "rename":
            sentences.append(f"期后{tag}披露更名，已排除更名造成的表面减持。")
        elif recent["kind"] == "rights":
            sentences.append(f"{recent['end']} 有好仓权益变动，无法据此认定实际买卖金额。")
    if any(h.get("nominee") for h in holders) and not recent:
        sentences.append("名义持股汇集多个账户，不能归于单一投资者。")
    return "".join(sentences)


def stock_packet(code, name, history, events, checkpoints, reports, notices):
    hk = code.endswith(".HK")
    packet = {"schema":1, "kind":"stock", "code":code, "name":name, "market":"HK" if hk else "CN",
              "checked":{k:v for k,v in checkpoints.items() if (k == "di") == hk
                         and (k not in ("sz","sh") or code.endswith("."+k.upper()))},
              "holders":[], "events":[], "notices":[]}
    data = snapshots(history, hk=hk)
    if not data:
        return packet
    packet.update(data)
    packet["older_register"] = bool(checkpoints and
        (date.fromisoformat(max(checkpoints.values()))-date.fromisoformat(data["period"])).days > 365)
    packet["report"] = reports.get((code, data["period"], data["notice"]))
    for holder in data["holders"]:
        if holder.get("nominee"):
            continue
        rows = events.get((code,identity(holder["name"])), ())
        for event in combine(rows, notices):
            packet["events"].append(dict(event, rank=holder["rank"], name=holder["name"]))
    packet["events"].sort(key=lambda x:(x["notice"] or x["end"],x["end"]),reverse=True)
    known = {link["url"] for x in packet["events"] for link in x.get("links", ())}
    for x in notices:
        if (x["date"] >= data["period"] and x["url"] not in known and
                ("第一大股东" in x["title"] or any(identity(h["name"]) in identity(x["title"])
                    for h in data["holders"] if not h.get("nominee")))):
            packet["notices"].append(x)
    packet["notices"] = packet["notices"][:6]
    packet["analysis"] = explain(packet)
    return packet
