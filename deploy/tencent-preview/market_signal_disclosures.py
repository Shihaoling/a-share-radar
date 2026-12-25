"""Dated, attributable disclosures for the four stock-market gauges."""
from datetime import date, datetime
from math import isfinite
import re
from policy_documents import public_documents

from institutional_holdings import comparable

HOLDING_GROUPS = {
    "petrochina": ("中石油", re.compile(r"中国石油天然气集团|中石油集团|中国石油天然气股份")),
    "huijin": ("中央汇金", re.compile(r"中央汇金")),
    "social": ("全国社保基金", re.compile(r"全国社保基金|全国社会保障基金")),
}
USES = re.compile(r"股权激励|限制性股票|回购注销|股份注销|可转债|专项贷款|回购贷款|增持贷款")
REPORTED = re.compile(r"首次|进展|结果|实施|完成|届满|完毕|达到|超过|已(?!披露)")
PROPOSED = re.compile(r"拟|预披露|计划(?!实施|进展)|提议|方案|预案")


def dated(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def row(ident, title, as_of, text, source, href):
    return {"id": ident, "title": title, "date": as_of, "text": text, "source": source, "href": href}


def disclosed_by(item, cutoff):
    if not cutoff or not item.get("published_at"):
        return True
    try:
        stamp = datetime.fromisoformat(item["published_at"])
        return stamp.utcoffset() is not None and stamp <= cutoff
    except (TypeError, ValueError):
        return False


def company_actions(sessions, start, through, cutoff):
    results = []
    for when, saved in sessions.items():
        if not (day := dated(when)) or not start <= day <= through:
            continue
        for item in saved.get("rows", []):
            if item.get("date") != when or not disclosed_by(item, cutoff):
                continue
            title = " ".join(str(item.get("title") or "").split())
            if USES.search(title) or not REPORTED.search(title) or (PROPOSED.search(title) and
                    not re.search(r"实施|进展|结果|完成|届满|完毕", title)):
                continue
            if re.search(r"终止|取消|未实施|未减持|未增持|尚未", title):
                continue
            for term in ("回购", "增持", "减持"):
                if term in title:
                    results.append((when, term, item.get("code"), title, item.get("url")))
    # Repeated delivery of one disclosure with two URLs is still one disclosure.
    unique = {}
    for item in results:
        identity = item[:4]
        if identity not in unique or (not unique[identity][4] and item[4]):
            unique[identity] = item
    return sorted(unique.values(), key=lambda item: (item[0], item[3]), reverse=True)


def company_signal(actions, sessions, start, through):
    scope = f"{start:%m月%d日}至{through:%m月%d日}"
    if actions:
        counts = {term: sum(item[1] == term for item in actions) for term in ("回购", "增持", "减持")}
        seen = "、".join(f"{term}{count}条" for term, count in counts.items() if count)
        doc = f"{scope}收录{seen}进展或结果公告，按公告条数统计。"
        result = row("companies", "上市公司买卖", actions[0][0], doc, "公司公告", "/#news-announcements")
        result.update(window_start=start.isoformat(), window_end=through.isoformat(), counts=counts,
                      company_count=len({item[2] for item in actions if item[2]}))
        return result
    available = any((day := dated(key)) and start <= day <= through and value.get("complete")
                    for key, value in sessions.items())
    text = f"{scope}已收录公告暂未匹配买卖进展。" if available else f"{scope}公告覆盖不足，暂待披露。"
    return row("companies", "上市公司买卖", None, text, "公司公告", "/#news-announcements")


def holdings_index(period, category, through):
    indexed = {}
    conflicts = set()
    for item in period.get("rows", []):
        disclosed = dated(item.get("disclosed_on"))
        shares = item.get("shares")
        if (item.get("group") != category or not disclosed or disclosed > through or
                type(shares) not in (int, float) or not isfinite(shares) or shares < 0 or
                not item.get("code") or not item.get("holder") or not item.get("table")):
            continue
        ident = item["code"], comparable(item["holder"]), item["table"]
        if ident in indexed and indexed[ident] != shares:
            conflicts.add(ident)
        indexed[ident] = shares
    # Prefer the full shareholder table over its freely tradable subset within a period.
    return {key: value for key, value in indexed.items() if key not in conflicts
            and not (key[2] == "tradable" and (*key[:2], "shareholders") in indexed)}


def institution_signal(category, actions, periods, through):
    label, pattern = HOLDING_GROUPS[category]
    for day, kind, _, title, url in actions:
        # Match the named holder before the action in a disclosed progress/result title.
        if kind != "回购" and (holder := pattern.search(title)) and re.search(
                rf"^[^。；：]{{0,28}}{kind}", title[holder.end():]):
            link = url if isinstance(url, str) and url.startswith("https://") else "/#news-announcements"
            return row(category, label, day, f"{kind}相关披露｜{title[:94]}", "公司公告", link)
    if not periods:
        return row(category, label, None, "暂无可核实的具名持仓披露。", "定期报告", "/#news-holdings")
    latest, *earlier = periods
    latest_index = holdings_index(latest, category, through)
    count = len({code for code, _, _ in latest_index})
    if not count:
        return row(category, label, latest["period"], "该报告期的样本暂无具名持仓可核实。", "定期报告", "/#news-holdings")
    text = f"报告期末样本披露{count}家公司。"
    details = {"company_count": count, "period": latest["period"],
               "last_disclosed": max((r.get("disclosed_on") for r in latest.get("rows", [])
                                      if r.get("group") == category and dated(r.get("disclosed_on"))
                                      and dated(r["disclosed_on"]) <= through), default=None)}
    if earlier:
        past = holdings_index(earlier[0], category, through)
        changes = [latest_index[key] - past[key] for key in latest_index.keys() & past.keys()]
        if changes:
            ups = sum(value > 0 for value in changes)
            downs = sum(value < 0 for value in changes)
            unchanged = len(changes) - ups - downs
            details.update(previous_period=earlier[0]["period"], comparable=len(changes), increased=ups,
                           decreased=downs, unchanged=unchanged, added_shares=sum(x for x in changes if x > 0),
                           reduced_shares=-sum(x for x in changes if x < 0))
            text += (f"与{earlier[0]['period']}同口径可比{len(changes)}组，期末股数增加{ups}组、"
                     f"减少{downs}组、持平{unchanged}组。")
        else:
            text += "尚无两期同口径记录。"
    return {**row(category, label, latest["period"], text, "定期报告期末持仓", "/#news-holdings"), **details}


def policy_signal(policy, start, through):
    docs = public_documents(policy.get("items") or [], start, through)
    if not docs:
        return row("policy", "政策动向", None, "观察期内暂无收录的相关政策原文。", "政策原文", "/#news-policy")
    focus = docs[0]
    label = "草案解读" if focus.get("draft") and focus["stage"]=="政策解读" else focus["stage"]
    if focus.get("regional"):
        label += " · 区域事项"
    signal = row("policy", "政策动向", focus["date"], f"{label}｜{focus['title'][:98]}",
                 focus["source"], focus["href"])
    return {**signal, "window_start": start.isoformat(), "window_end": through.isoformat(), "documents": docs}


def disclosure_signals(announcements, holdings, policy, start, through, *, cutoff=None):
    actions = company_actions(announcements, start, through, cutoff)
    periods = sorted((item for item in holdings.get("periods", [])
                      if (day := dated(item.get("period"))) and day <= through),
                     key=lambda item: item["period"], reverse=True)[:2]
    return [company_signal(actions, announcements, start, through),
            *(institution_signal(group, actions, periods, through) for group in HOLDING_GROUPS),
            policy_signal(policy, start, through)]
