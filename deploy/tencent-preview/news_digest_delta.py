"""Short-lived background memory for the per-day news digest.

Only checked replies advance this memory. Background evidence is distinct
from the set of dispatches read in full. Symbols, dates and identifiers in a
reply are still resolved against the exact material sent on that request.
"""
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import re

import major_news
from news_signals import CORRECTION, urgent


def wire(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def fingerprint(item):
    """Ignore analysis-only changes. A revised source, title, date or policy stage is new."""
    source=[item.get(key) for key in ("source","title","published_at","date","stage","url","excerpt")]
    source.append(item.get("full_text") or item.get("summary") or "")
    return sha256(wire(source).encode()).hexdigest()[:24]


def memory(db, day, window):
    record=db.execute("SELECT value FROM checkpoints WHERE key=?",("digest_context:"+day,)).fetchone()
    if record and len(record[0])<120000:
        try:
            value=json.loads(record[0])
            if (isinstance(value,dict) and value.get("start")==window
                    and isinstance(value.get("sources"),dict)
                    and isinstance(value.get("baseline_ids",[]),list)
                    and isinstance(value.get("policies"),list)
                    and type(value.get("before")) in (float,int) and 0<value["before"]<4102444800):
                return value
        except (TypeError,ValueError,RecursionError):
            pass
    return {}


def remember(db, day, state, completed):
    limit=(date.fromisoformat(completed[:10])-timedelta(days=8)).isoformat()
    db.execute("DELETE FROM checkpoints WHERE key>=? AND key<?",("digest_context:","digest_context:"+limit))
    if day>=limit:
        db.execute("INSERT OR REPLACE INTO checkpoints(key,value) VALUES(?,?)",("digest_context:"+day,wire(state)))


def late_overnight(db, day, start, previous, now, usable):
    """A new after-close release can arrive after the next day's first brief.

    Include it immediately instead of waiting for another current-day story.
    A repaired historical day does not create a live event.
    """
    if previous.get("window_start")!=start or day!=now[:10]:
        return [],None
    state=memory(db,day,start)
    try:
        last=state.get("before") or datetime.fromisoformat(previous["generated_at"]).timestamp()
        last,after=state.get("overnight_after",(last,""))
        if type(last) not in (float,int) or not isinstance(after,str):
            return [],None
    except (TypeError,ValueError,KeyError,OverflowError):
        return [],None
    seen=state.get("sources",{})
    rows=db.execute("""SELECT a.id,a.payload,n.admitted FROM news_delivery n JOIN articles a ON a.id=n.id
        WHERE (n.admitted,n.id)>(?,?) AND n.admitted<=? AND n.lane='live' AND n.day>=? AND n.day<?
          AND a.published>=? AND a.published<? ORDER BY n.admitted,n.id""",
        (last,after,datetime.fromisoformat(now).timestamp(),start[:10],day,start,day))
    result=[]
    cursor=None
    for ident,raw,admitted in rows:
        item=json.loads(raw)
        if admitted==last and not after and seen.get(ident)==fingerprint(item):
            continue
        if (urgent(item) or major_news.is_major(item)) and usable(item):
            if len(result)>=12:
                return result,cursor
            result.append(item)
            cursor=(admitted,ident)
    return result,None


def condensed(packet, reverse, policies, previous, agreed, state, candidates, protected, now):
    """Transmit all new stories, changes and live citations and one anchor per period.

    Old, non-cited headlines are not a permanent part of each new request.
    Keep original policy links in the local reference map only. Do not trim
    the incoming body or strip any conditions from a correction.
    """
    old=state.get("sources",{}) if agreed else {}
    legacy=set(previous.get("article_ids",[])) if agreed and not state else set()
    marks={key:fingerprint(row) for key,row in candidates.items()}
    guide=dict(packet[0])
    previous_policy={fingerprint(row) for row in previous.get("policy_sources",[]) if isinstance(row,dict)}
    policy_marks={k:fingerprint(v) for k,v in policies.items()}
    seen=state.get("policies",[]) if agreed else []
    selected={k:v for k,v in policies.items() if policy_marks[k] not in seen or policy_marks[k] in previous_policy}
    guide.update(official_policies=[{"id":k,**{field:v for field,v in row.items() if field!="url"}}
                                    for k,row in selected.items()],allow_policies=list(selected))
    # A withdrawn or revised official source invalidates the former lead.
    if previous_policy.difference(policy_marks.values()):
        guide["previous_summary"]=None
    fresh=set(guide["new_ids"])
    prior=set()
    retained=set(fresh)
    anchors=set()
    aliases={v:k for k,v in reverse.items()}
    for ident in protected:
        if ident in aliases:
            retained.add(aliases[ident])
    # A previous lead on a routine topic must not displace the highest
    # ranked global release in either the overnight or day session.
    for row in packet[1:]:
        alias=row["id"]
        ident=reverse[alias]
        if alias in fresh:
            continue
        if old.get(ident)!=marks[ident] and ident not in legacy:
            retained.add(alias)
            continue
        overnight=(row.get("published_at") or "")[:10]<now[:10]
        if alias in retained or overnight not in anchors:
            anchors.add(overnight)
            retained.add(alias)
            prior.add(alias)
    incoming=[]
    background=[]
    for row in packet[1:]:
        alias=row["id"]
        if alias not in retained:
            continue
        if alias not in prior:
            incoming.append(row)
            continue
        stamp=(row.get("published_at") or "").replace("T"," ")[:16]
        line=[alias,stamp,row.get("source"),row["title"]]
        extra=row.get("summary") or ""
        if extra and (len(row["title"])<12 or CORRECTION.search(extra) or
                      re.search(r"尚未|不得|条件|未获|并非|不再|并未|不予|暂无|未能|但",extra)):
            line.append(extra)
        background.append(line)
    if background:
        guide["background"]=background
    current={alias:ident for alias,ident in reverse.items() if alias in retained}
    guide["allow_news"]=list(current)
    # Store only source fingerprints and the start of the request. A concurrent
    # arrival after this timestamp must still wake the next event.
    updated={k:v for k,v in old.items() if k not in marks}
    updated.update(marks)
    cache=dict(start=guide["window_start"],before=datetime.fromisoformat(now).timestamp(),
               sources=dict(list(updated.items())[-128:]),policies=list(policy_marks.values()),
               baseline_ids=list(marks))
    return [guide,*incoming],current,selected,cache
