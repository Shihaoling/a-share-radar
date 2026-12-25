"""Pass only dated, arithmetically consistent ETF samples to the research tools."""
from datetime import date
from math import isfinite
from pipeline.calendar import previous_trading_day

# Benchmark codes come from the exchange ETF directory. Do not classify by a
# substring in the fund name, which also matches sector and strategy products.
BROAD_BENCHMARKS = {
    "000016.SH":"上证50", "000300.SH":"沪深300", "000510.SH":"中证A500", "000905.SH":"中证500",
    "000852.SH":"中证1000", "932000.CSI":"中证2000", "399006.SZ":"创业板指", "000688.SH":"科创50",
}
# Products discussed together in 《李大霄投资战略》第三版，第230页.
REFERENCE_PRODUCTS = ("510300.SH","510310.SH","510330.SH","510500.SH")


def _amount(n):
    return type(n) in (int,float) and isfinite(n)


def broad_evidence(packet):
    result = {}
    raw = packet.get("broad_market")
    if not isinstance(raw,dict):
        return result
    for key,n in (("daily",1),("five_day",5)):
        item = raw.get(key)
        if not isinstance(item,dict) or item.get("as_of") != packet.get("as_of") or item.get("sessions")!=n:
            continue
        try:
            dates = [date.fromisoformat(item["as_of"])]
            for _ in range(n):
                dates.append(previous_trading_day(dates[-1]))
            dates = [d.isoformat() for d in reversed(dates)]
            if dates[0]!=item["previous_date"] or dates[-2]!=packet["previous_date"]:
                continue
            count,eligible = item["compared"],item["eligible"]
            if type(count)!=int or type(eligible)!=int or not 0<count<=eligible or count/eligible<.8:
                continue
            total = item["estimated_net_amount"]
            series = item["series"]
            if not _amount(total) or [d["date"] for d in series]!=dates[1:]:
                continue
            daily = [d["estimated_net_amount"] for d in series]
            if not all(map(_amount,daily)) or abs(sum(daily)-total)>.01:
                continue
            groups = {row["index_code"]:row["estimated_net_amount"] for row in item["indices"] if row["compared"]}
            if (not groups or not all(k in BROAD_BENCHMARKS and _amount(v) for k,v in groups.items())
                    or abs(sum(groups.values())-total)>.01):
                continue
            summary = {"previous_date":dates[0],"as_of":dates[-1],"compared":count,"eligible":eligible,
                       "estimated_net_amount":total,"positive_days":sum(v>0 for v in daily),
                       "negative_days":sum(v<0 for v in daily),
                       "indices":{BROAD_BENCHMARKS[k]:v for k,v in groups.items()}}
            if "reference_products" in item:
                focus = {r["code"]:r["estimated_net_amount"] for r in item["reference_products"]}
                if (set(focus)==set(REFERENCE_PRODUCTS) and all(map(_amount,focus.values()))
                        and _amount(item.get("reference_net_amount"))
                        and abs(sum(focus.values())-item["reference_net_amount"])<=.01):
                    summary["reference_net_amount"] = item["reference_net_amount"]
                    summary["reference_products"] = focus
            result[key] = summary
        except (KeyError,TypeError,ValueError,AttributeError,OverflowError):
            continue
    return result if "daily" in result else {}
