"""Trading-calendar windows for the read-only local research tools."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
import re

from pipeline.calendar import KNOWN_YEARS, is_trading_day, previous_trading_day, shanghai_now
from global_indices import CALENDAR_YEARS, last_completed, session
from benchmark_sessions import UNIONS

YEARS={"CN":KNOWN_YEARS,**CALENDAR_YEARS}
YEARS.update({key:frozenset.intersection(*(YEARS[v] for v in venues)) for key,venues in UNIONS.items()})

NUM=r"(?:[1-9]\d{0,3}|[一二两三四五六七八九十]{1,3})"
DURATION=re.compile(r"(?:最近|过去|近|这|连续)("+NUM+r")(?:个)?(交易日|工作日|自然日|个月|月|周|年|季度|天|日)")
NAMED=re.compile(r"今年以来|年初至今|年内至今|月初至今|上个月|这个月|这个星期|上个星期|上星期|本星期|本季度|上季度|今年|去年|本年|这周|本周|上周|本月|上月|本季|上季|近半年|近一季度|近半个月|最近一个交易日")
DATED=re.compile(r"((?:20\d\d[年./-])?\d{1,2}[月/-]\d{1,2}(?:日|号)?)(?:至|到|~|—|–|-)((?:20\d\d[年./-])?\d{1,2}[月/-]\d{1,2}(?:日|号)?)")
ONE=timedelta(days=1)
MAX_DAYS=3800


def digits(s):
    if s.isdecimal():
        return int(s)
    n=dict(zip("一二三四五六七八九两",(1,2,3,4,5,6,7,8,9,2)))
    if s in n:
        return n[s]
    if s.count("十")==1:
        l,r=s.split("十")
        if (not l or l in n) and (not r or r in n):
            return n.get(l,1)*10+n.get(r,0)
    return 0


def shift(day,months):
    y,m=divmod(day.year*12+day.month-1+months,12)
    return day.replace(year=y,month=m+1,day=min(day.day,monthrange(y,m+1)[1]))


def parse_stamp(text,year):
    parts=[int(n) for n in re.findall(r"\d+",text)]
    return date(*(parts if len(parts)==3 else [year,*parts]))


def opened(d,venue="CN"):
    if d.year not in YEARS.get(venue,()):
        return False
    if venue=="CN":
        return is_trading_day(d) is True
    if venue in UNIONS:
        return any(opened(d,v) for v in UNIONS[venue])
    return bool(session(venue,d)) if venue in ("HK","US") else False


def latest(now,venue="CN",*,live=False):
    now=shanghai_now(now)
    if venue in UNIONS:
        # A date is complete only after every market open that day closed.
        # In particular an HK-only day needn't wait for a US session.
        closed={v:latest(now,v) for v in UNIONS[venue]}
        day=max(d for d in closed.values() if d is not None)
        while day.year in YEARS[venue]:
            active=[v for v in closed if opened(day,v)]
            if active and all(closed[v] and day<=closed[v] for v in active):
                return day
            day-=ONE
        return None
    if venue in ("HK","US"):
        return last_completed(venue,now).date()
    threshold="09:30" if live else "15:00"
    return previous_trading_day(now.date(),include_today=now.strftime("%H:%M")>=threshold)


@dataclass(frozen=True)
class Range:
    start: str
    end: str
    dates: tuple
    label: str


def between(start,end,venue="CN",label="指定区间"):
    if (end<start or (end-start).days>4750
            or any(year not in YEARS.get(venue,()) for year in range(start.year,end.year+1))):
        raise ValueError("日期超出可核对的交易日历")
    dates=tuple(d.isoformat() for i in range((end-start).days+1)
                if opened((d:=start+timedelta(days=i)),venue))
    return Range(start.isoformat(),end.isoformat(),dates,label)


def trailing(end,count,venue="CN"):
    if type(count) is not int or not 1<=count<=MAX_DAYS:
        raise ValueError("交易日数量超限")
    d=end
    days=[]
    while len(days)<count and d.year in YEARS.get(venue,()):
        if opened(d,venue):
            days.append(d.isoformat())
        d-=ONE
    if len(days)!=count:
        raise ValueError("起点早于可核对的交易日历")
    return Range(days[-1],end.isoformat(),tuple(reversed(days)),f"近{count}个交易日")


def window(term,now,venue="CN",*,live=False,anchor=None):
    """One month means (same date last month, as-of], not 20 observations."""
    end=anchor or latest(now,venue,live=live)
    if end is None:
        raise ValueError("暂无已核对交易日")
    today=shanghai_now(now).date() if venue=="CN" and not anchor else end
    if term in ("最近一个交易日", "最新"):
        return trailing(end,1,venue)
    if match:=DATED.fullmatch(term):
        last=parse_stamp(match[2],today.year)
        first=parse_stamp(match[1],last.year)
        if first>last and not re.match(r"20\d\d",match[1]):
            first=first.replace(year=last.year-1)
        if last>today:
            raise ValueError("结束日期尚未到来")
        return between(first,last,venue)
    duration={"近半年":"近6个月","近半个月":"近15自然日"}.get(term,term)
    if match:=DURATION.fullmatch(duration):
        n=digits(match[1])
        if not n or n>MAX_DAYS:
            raise ValueError("时间跨度无效")
        unit=match[2]
        if unit in ("交易日","天","日","工作日"):
            return trailing(end,n,venue)
        if unit in ("自然日","周"):
            start=end-timedelta(days=n*(7 if unit=="周" else 1)-1)
        else:
            months=n*{"年":12,"季度":3}.get(unit,1)
            if months>150:
                raise ValueError("时间跨度过大")
            start=shift(end,-months)+ONE
    elif term in ("上周","这周","本周","这个星期","上个星期","上星期","本星期"):
        start=today-timedelta(days=today.weekday())
        if term.startswith("上"):
            start,end=start-timedelta(days=7),start-ONE
    elif term in ("本月","上月","上个月","这个月","月初至今"):
        start=today.replace(day=1)
        if term.startswith("上"):
            start,end=shift(start,-1),start-ONE
    elif term in ("本季度","本季","上季度","上季"):
        start=today.replace(month=1+3*((today.month-1)//3),day=1)
        if term.startswith("上"):
            start,end=shift(start,-3),start-ONE
    elif term in ("今年","本年","年初至今","年内至今","今年以来","去年"):
        start=today.replace(month=1,day=1)
        if term=="去年":
            start,end=shift(start,-12),start-ONE
    else:
        raise ValueError("未识别的查询期间")
    if start>end:
        return Range(start.isoformat(),today.isoformat(),(),term)
    return between(start,end,venue,term)


def find_window(text):
    explicit=DATED.search(text)
    if explicit:
        return explicit
    return DURATION.search(text) or NAMED.search(text)
