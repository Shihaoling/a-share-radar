"""Closing turnover and float from dated, market-wide primary receipts."""
import math

from pipeline.calendar import previous_trading_day
from pipeline.stock_api import FIELDS, _Failure, _index_code
from relay_quotes import publish
from research_valuation import read_packet

LABELS = {"volume":("成交量","股"), "amount":("成交额","元"), "turnover_rate":("换手率","%"),
          "float_shares":("流通股本","股"), "float_mv":("流通市值","元")}
# Tushare endpoint units are different even for fields with identical upstream names.
SOURCES = {
    "daily_basic": ("stock", 4000, {"turnover_rate":("turnover_rate",1), "float_shares":("float_share",10000),
                                   "float_mv":("circ_mv",10000)}),
    "daily": ("stock", 4000, {"volume":("vol",100), "amount":("amount",1000)}),
    "index_dailybasic": ("index", 4, {"turnover_rate":("turnover_rate",1), "float_shares":("float_share",1),
                                    "float_mv":("float_mv",1)}),
    "sw_daily": ("sector", 25, {"volume":("vol",10000), "amount":("amount",10000), "float_mv":("float_mv",10000)}),
    "ths_daily": ("sector", 100, {"volume":("vol",100), "turnover_rate":("turnover_rate",1), "float_mv":("float_mv",1)}),
    "index_daily": ("index", 4, {"volume":("vol",100), "amount":("amount",1000)}),
    "hk_daily": ("stock", 500, {"volume":("vol",1),"amount":("amount",1)}),
}


def normalize(api, rows, day):
    fields = SOURCES[api][2]
    items, conflicting = {}, set()
    for row in rows:
        code = row.get("ts_code")
        if not isinstance(code, str) or row.get("trade_date") != day.replace("-", ""):
            continue
        values = {}
        for key, (field, multiplier) in fields.items():
            raw = row.get(field)
            if type(raw) not in (int, float) or not math.isfinite(raw) or raw < 0:
                continue
            if key in {"float_shares","float_mv"} and raw == 0:
                continue
            values[key] = round(raw * multiplier, 4)
        if code in items and items[code] != values:
            conflicting.add(code)
        if values:
            items[code] = values
    return {code:row for code,row in items.items() if code not in conflicting}


def collect_hk_currencies(cache, day, request):
    path = cache / "hk-currencies.json"
    old = read_packet(path)
    if old.get("checked_on","")[:7] == day[:7]:
        return
    FIELDS["hk_basic"] = "ts_code,curr_type"
    try:
        rows = request("hk_basic", {"list_status":"L"})
    except _Failure as error:
        print("liquidity hk_basic",error.code,flush=True)
        return
    currencies = {row["ts_code"]:row["curr_type"] for row in rows if row.get("curr_type") in {"HKD","CNY","RMB","USD"}}
    if len(currencies) >= 500:
        publish(path, {"checked_on":day,"currencies":currencies})


def collect(cache, day, request):
    cache.mkdir(parents=True, exist_ok=True)
    for api, (_, minimum, fields) in SOURCES.items():
        path = cache / f"liquidity-{api}.json"
        old = read_packet(path)
        if old.get("date","") >= day:
            continue
        FIELDS[api] = ",".join(["ts_code","trade_date",*(up for up,_ in fields.values())])
        dates = [day]
        previous = previous_trading_day(day)
        if not old and previous:
            dates.append(previous.isoformat())
        for target in dates:
            try:
                rows = request(api, {"trade_date":target.replace("-","")})
            except _Failure as error:
                print("liquidity",api,error.code,flush=True)
                if error.code in {"upstream_cooldown","rate_limited"}:
                    return
                break
            items = normalize(api, rows, target)
            print("liquidity",api,target,len(items),flush=True)
            if len(items) >= minimum:
                publish(path, {"date":target,"items":items})
                break



def field_value(key, value, day, source):
    label, unit = LABELS[key]
    return {"value":value,"unit":unit,"label":label,"as_of":day,"source":source}


def read_latest(cache, quotes):
    result = {"index":{}, "stock":{}, "sector":{}}
    currencies = read_packet(cache / "hk-currencies.json").get("currencies",{})
    for api, (kind,_,_) in SOURCES.items():
        packet = read_packet(cache / f"liquidity-{api}.json")
        for code,row in packet.get("items",{}).items():
            item = result[kind].setdefault(code,{})
            for key,value in row.items():
                item[key] = field_value(key, value, packet["date"], api)
                if api == "hk_daily" and key == "amount":
                    item[key]["unit"] = {"HKD":"港元","CNY":"元","RMB":"元","USD":"美元"}.get(currencies.get(code),"元（交易币种）")
    # Site's verified, timestamped daily bars supply native index volume/amount if
    # the provider accepts only per-code requests for index_daily.
    daily = read_packet(quotes / "daily-market.json")
    for symbol, bars in daily.get("bars",{}).items():
        if not bars:
            continue
        row = bars[max(bars)]
        index_code = _index_code({"id":symbol})
        code = row.get("ts_code") or index_code
        api = row.get("api") or ("index_daily" if index_code and row.get("source") == "stock_api" else None)
        if not code or not row.get("complete") or api not in {"sw_daily","index_daily"}:
            continue
        kind = "sector" if api == "sw_daily" else "index"
        item = result[kind].setdefault(code,{})
        vol_factor = {"万股":10000,"lot":100,"手":100,"share":1,"股":1}.get(row.get("volume_unit"))
        value = row.get("volume")
        amount = row.get("amount_cny")
        if amount is None and row.get("amount_unit") == "CNY_thousand" and type(row.get("amount")) in (int,float):
            amount = row["amount"] * 1000
        updates = {"amount":amount, "volume":value * vol_factor if type(value) in (int,float) and vol_factor else None}
        for key,value in updates.items():
            if type(value) in (int,float) and math.isfinite(value) and value >= 0 and row["date"] >= item.get(key,{}).get("as_of",""):
                # Match normalize() and index_activity.pair() after lot and
                # thousand-yuan conversions, including single-symbol replies.
                item[key] = field_value(key,round(value, 4),row["date"],api)
    hk = read_packet(cache / "hk-disclosures.json")
    for code,value in hk.get("index",{}).items():
        field = field_value("amount",value,hk["date"],"恒生指数公司 · Index Turnover (Mn)")
        field.update(unit="港元",source_url=hk.get("index_source"))
        result["index"].setdefault(code,{})["amount"] = field
    for code,row in hk.get("stock",{}).items():
        item = result["stock"].setdefault(code,{})
        for key in ("volume","amount"):
            if item.get(key,{}).get("as_of","") >= hk["stock_date"]:
                continue
            field = field_value(key,row[key],hk["stock_date"],"港交所收市日报")
            field.update(unit=row["currency"] if key == "amount" else "股",source_url=hk.get("stock_source"))
            item[key] = field
    # Trade-date files do not identify the conversion basis of cash fields for B shares.
    # Exclude them ahead of any cross-company sum and keep depositary receipts in units.
    for code,item in result["stock"].items():
        if (code.startswith("900") and code.endswith(".SH")) or (code.startswith(("200","201")) and code.endswith(".SZ")):
            item.pop("amount",None)
            item.pop("float_mv",None)
        if code.startswith("689") and code.endswith(".SH"):
            for key in ("volume","float_shares"):
                if key in item:
                    item[key]["unit"] = "份"
    return result


def board_fields(base, stock, roster):
    fields = dict(base)
    if roster.get("status") != "ready":
        return fields
    codes = {r["code"] for r in roster.get("members",[]) if r.get("code")}
    if not codes:
        return fields
    for key in ("volume","amount","float_shares","float_mv"):
        by_date = {}
        for code in codes:
            row = stock.get(code,{}).get(key)
            if row and row["unit"] == LABELS[key][1]:
                by_date.setdefault(row["as_of"],[]).append(row["value"])
        if not by_date:
            continue
        day = max(by_date)
        values = by_date[day]
        if fields.get(key,{}).get("as_of","") >= day:
            continue
        complete = len(values) == len(codes)
        if not complete and key not in {"volume","amount"}:
            continue
        source = "全体已核验成分股合计" if complete else "同日有成交数据的成分样本合计"
        item = field_value(key,math.fsum(values),day,source)
        if not complete:
            item.update(label=f"样本{LABELS[key][0]}（{len(values)}/{len(codes)}只）",
                        sample_count=len(values), total_count=len(codes))
        fields[key] = item
    vol, shares = fields.get("volume"), fields.get("float_shares")
    # A provider's turnover denominator can differ from the constituents' combined float.
    # Only derive a rate using an entirely matched numerator and denominator.
    if vol and shares and vol["source"] == shares["source"] == "全体已核验成分股合计" and vol["as_of"] == shares["as_of"] and shares["value"] > 0:
        if fields.get("turnover_rate",{}).get("as_of","") < vol["as_of"]:
            fields["turnover_rate"] = field_value("turnover_rate",vol["value"] / shares["value"] * 100,
                                                  vol["as_of"],"成分成交股数合计 ÷ 成分流通股本合计")
    return fields
