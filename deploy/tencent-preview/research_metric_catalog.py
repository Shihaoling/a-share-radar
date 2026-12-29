"""Shared research metric definitions and allowlisted browser context."""

from datetime import date
import re

from benchmark_comparison import controls as comparison_controls
from pipeline.metrics import HELP
from global_indices import INDICES as GLOBAL_INDICES
from research_factors import METRICS as PRICE_METRICS
from research_valuation import METRICS as VALUATION_METRICS

PAGES = {
    "overview": "市场总览", "stocks": "股票", "sectors": "板块雷达", "news": "A股关联资讯",
    "trend": "趋势观察室", "settings": "数据设置", "asset": "研究详情",
    "sector": "板块详情", "account": "账户", "admin": "控制台",
    "training-progress": "采集进度", "training-monitor": "训练进度", "metrics": "指标口径",
    "valuations": "估值筛选", "reports": "研报", "report-reader": "研报阅读", "funds": "基金专区", "otc-funds": "场外公募",
}
REPORT_ID = re.compile(r"[a-f0-9]{24}")
REFERENCE_CODE = re.compile(r"(?:[A-Z][0-9]{5}|[0-9]{6})\.(?:CSI|CNI)")
CODES = {
    "index": re.compile(r"[0-9]{6}\.(?:SH|SZ)"),
    "stock": re.compile(r"(?:[0-9]{6}\.(?:SH|SZ|BJ|NQ)|[0-9]{5,6}\.HK)"),
    "sector": re.compile(r"[0-9]{6}(?:\.(?:SH|SZ|SI)|R?\.TI)"),
}
MODES = {
    "今日走势", "分时", "指数分时", "板块分时", "热度分时", "成分股分时", "部分成分分时", "热榜分时", "权重估算分时", "日线", "市值",
    "近 5 日", "近 10 日", "近 20 日", "20日动量", "20日年化波动率", "60日最大回撤", "相对沪深300",
}
SUBJECT_PAGES = {
    "overview": {"index", "sector"}, "sectors": {"sector"}, "trend": {"sector"}, "asset": {"stock", "index"}, "sector": {"sector"},
}
QUOTES = {
    "financing_balance": ("A股融资余额", "元", "沪、深、北交易所同日融资余额相加",
                          "反映尚未偿还的融资借款，交易所统计含符合两融条件的基金。余额变动并非全部资金净流入。"),
    "financing_pct": ("融资余额占总市值", "%", "三所融资余额 ÷ 同日A股总市值 × 100%",
                      "用全部A股市值衡量杠杆规模。融资余额或股价变化都能改变占比。"),
    "financing_float_pct": ("融资余额占流通市值", "%", "三所融资余额 ÷ 同日沪深北A股样本流通市值 × 100%",
                            "按可流通市值观察杠杆。分母仅含当日有完整记录的A股，未采齐时不跨日代替。"),
    "below_book_pct": ("破净股占比", "%", "0 < 市净率 < 1 的股票数 ÷ 市净率为正的股票数 × 100%",
                       "说明有多少正净资产样本的市场价格低于每股账面净资产。资产质量和盈利能力也会影响定价。"),
    "advancing_pct": ("上涨家数占比", "%", "上涨股票数 ÷ 同日沪深涨跌幅完整的A股样本数 × 100%",
                      "平盘股票计入分母。指数由权重决定，与多数股票的涨跌方向有时会不同。"),
    "yield_spread": ("股息率与国债利差", "个百分点", "A股样本近12个月股息率 − 同日中债10年期国债收益率",
                     "比较历史分红与长期国债的收益水平，股息可能变化。本站未将市盈率倒数代入这个公式。"),
    "style_spread": ("大小盘涨幅差", "个百分点", "沪深300近10个交易日涨幅 − 中证500同一时段涨幅",
                     "在起止交易日一致时观察两个指数的强弱差。差值为正表示沪深300相对表现更强，两个指数可能都下跌。"),
    "valuation_rank": ("全A市盈率历史分位", "%", "三年内不高于本次市盈率的可比交易日数 ÷ 有效交易日数 × 100%",
                       "以盈利样本总市值除以盈利合计。近三年有效覆盖须达八成并覆盖起始月份。分位反映历史位置。"),
    "volume_comparison": ("成交量相对20日中位数", "%", "（本交易日成交量 ÷ 此前20个同口径交易日成交量的中位数 − 1）× 100%",
                          "基准不含当天。成交量按股数计算，成交额按金额计算，比较时口径须一致。"),
    "change_pct": ("涨跌幅", "%", "（当前价格 ÷ 参考昨收 − 1）× 100", "衡量相对参考昨收的变化。收盘时用收盘价。"),
    "relative_daily": ("日线相对沪深300", "个百分点", "标的当日日收益率 − 沪深300当日日收益率", "比较同日的标的和大盘表现。"),
    "period_return": ("5／10／20日累计涨跌幅", "%", "（区间末收盘 ÷ 区间起点收盘 − 1）× 100，或按同口径日收益连乘",
                      "观察最近相应交易日的总体涨跌。判断档位时还结合走势稳定性与相对波动。"),
    "market_amount": ("成交额", "元", "Σ（每笔成交价格 × 每笔成交数量）", "衡量成交金额规模，展示时可能折合为亿元。"),
    "volume": ("成交量", "股或手", "Σ 每笔成交数量", "衡量交易数量。应核对数据源用股还是手。"),
    "breadth_weighted": ("成分股估算涨跌幅", "%", "Σ 已获成分股涨跌幅 × 权重 ÷ Σ 已获成分权重；等权时取算术平均",
                        "估算受覆盖和权重影响。按页面的数据口径区分权重股估算、等权样本与发布方行情。"),
}
CATALOG = {
    **PRICE_METRICS, **VALUATION_METRICS,
    **{k: dict(key=k, label=v[0], unit=v[1], formula=v[2], description=v[3], group="quote")
       for k, v in QUOTES.items()},
    "constituent_pe_ttm": dict(key="constituent_pe_ttm", label=HELP["pe_ttm"]["title"]+"（完整财务口径）",
                              formula=HELP["pe_ttm"]["formula"], description=HELP["pe_ttm"]["meaning"]+HELP["pe_ttm"]["caveats"], group="quote"),
    "sharpe": dict(key="sharpe", label=HELP["sharpe"]["title"], formula=HELP["sharpe"]["formula"],
                   description=HELP["sharpe"]["meaning"]+HELP["sharpe"]["caveats"], group="quote"),
}
ALIASES = {
    "financing_balance": ("融资余额",), "financing_pct": ("融资占总市值",),
    "financing_float_pct": ("融资占流通市值", "融资余额占A股流通市值", "融资杠杆率"),
    "yield_spread": ("股债差", "股债利差", "股息率与国债收益率之差"),
    "advancing_pct": ("上涨占比", "市场广度"), "below_book_pct": ("破净率", "破净比例"),
    "valuation_rank": ("估值分位", "市盈率分位"), "style_spread": ("大小盘分化",),
    "pe": ("市盈率", "pe"), "pe_ttm": ("市盈率", "ttm", "pe", "滚动市盈率", "pettm"),
    "pb": ("市净率", "pb"), "ps_ttm": ("市销率", "ps", "psttm"),
    "sample_pe_ttm": ("市盈率", "pe", "pe ttm"), "sample_pb": ("市净率", "pb"),
    "constituent_pe_ttm": ("市盈率", "pe", "pe ttm"), "dv_ttm": ("股息率", "分红"),
    "volatility20_pct": ("波动率", "volatility"), "beta60": ("贝塔", "beta", "β"),
    "momentum20_pct": ("动量", "momentum"), "drawdown60_pct": ("回撤", "drawdown"),
    "market_cap": ("市值", "总市值"), "member_market_cap": ("市值", "总市值"),
}


def valid_subject(kind, code):
    return (isinstance(kind, str) and kind in CODES and isinstance(code, str)
            and (CODES[kind].fullmatch(code) or (kind == "index" and code in GLOBAL_INDICES)))


PANEL_FIELDS = {
    "glance": ("trading_amount","advancing_pct","pe_ttm","margin_change","spread","etf"),
    "index": ("volume","amount","financing_balance","financing_pct","pe","dividend","market_cap"),
    "bond": ("0","1","2","3","4","5"),
}


def panel_selection(raw, subjects):
    if not isinstance(raw,dict) or not isinstance(raw.get("view"),str):
        return None
    view, key = raw.get("view"), raw.get("key")
    if not isinstance(key,str) or key not in PANEL_FIELDS.get(view,()):
        return None
    if view=="index" and len([s for s in subjects if s["type"]=="index"])!=1:
        return None
    result={"view":view,"key":key}
    if raw.get("day") is None and view=="index":
        return result  # Missing fields have no chart or date.
    try:
        if date.fromisoformat(raw.get("day")).isoformat()==raw["day"]:
            return {**result,"day":raw["day"]}
    except (TypeError,ValueError):
        pass
    return None


def parse_page(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("page"), str) or raw["page"] not in PAGES:
        return None
    page = raw["page"]
    output = {"page": page, "title": PAGES[page]}
    if page == "news" and raw.get("section") in ("news-policy", "news-holdings", "news-announcements", "news-sectors", "news-summary"):
        output["section"] = raw["section"]
    if page == "news" and output.get("section") in (None, "news-announcements"):
        def public_id(value):
            return isinstance(value,str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,127}",value))
        if isinstance(raw.get("visible_stories"), list):
            output["visible_stories"]=list(dict.fromkeys(v for v in raw["visible_stories"][:12] if public_id(v)))
        if output.get("section")=="news-announcements" and output.get("visible_stories"):
            try:
                if date.fromisoformat(raw.get("visible_day")).isoformat()==raw["visible_day"]:
                    output["visible_day"]=raw["visible_day"]
            except (TypeError,ValueError):
                pass
        item=raw.get("selected_story")
        if isinstance(item,dict) and public_id(item.get("id")):
            output["selected_story"]={"id":item["id"]}
            if output.get("section")=="news-announcements":
                try:
                    output["selected_story"]["date"]=date.fromisoformat(item.get("date")).isoformat()
                except (TypeError,ValueError):
                    pass
    if page in ("funds", "otc-funds"):
        code_pattern = r"[0-9]{6}\.OF" if page == "otc-funds" else r"[0-9]{6}\.(?:SH|SZ)"
        visible = raw.get("visible_fund_codes")
        # Preserve display positions. Dropping a bad first row would silently
        # select the following share class for a request such as “第一只”.
        if (isinstance(visible, list) and 0 < len(visible) <= 10
                and all(isinstance(v, str) and re.fullmatch(code_pattern, v) for v in visible)
                and len(set(visible)) == len(visible)):
            output["visible_fund_codes"] = visible[:]
        for key, pattern in (("fund_code", code_pattern), ("fund_category", r"[\w -]{1,40}"), ("fund_kind", r"[a-z_]{1,20}"),
                             ("fund_group", r"[\w. -]{1,64}"), ("fund_query", r"[^\x00-\x1f]{1,80}")):
            value = raw.get(key)
            if isinstance(value, str) and re.fullmatch(pattern, value):
                output[key] = value
    if page == "valuations":
        for key in ("asset_kind","metric","taxonomy","query","sort"):
            value = raw.get(key)
            if isinstance(value,str) and len(value) <= (90 if key=="query" else 80):
                output[key] = value
        if output.get("asset_kind") == "fund":
            family, offset = raw.get("family"), raw.get("offset")
            if isinstance(family, str) and re.fullmatch(r"[\w -]{1,40}", family):
                output["family"] = family
            if type(offset) is int and 0 < offset < 100000 and offset % 25 == 0:
                output["offset"] = offset
        if (output.get("asset_kind")=="index" and output.get("metric")=="index_ranks"
                and raw.get("index_years") in ("0","1","3","5","10") and isinstance(raw.get("visible_indices"),list)):
            output["title"]="指数估值分位"
            output["index_years"]=raw["index_years"]
            output["visible_indices"]=list(dict.fromkeys(c for c in raw["visible_indices"][:10]
                if isinstance(c,str) and (valid_subject("index",c) or REFERENCE_CODE.fullmatch(c))))
            if raw.get("selected_index") in output["visible_indices"]:
                output["selected_index"]=raw["selected_index"]
        for key in ("lo","hi","plo","phi","bin_min","bin_max"):
            value = raw.get(key)
            if type(value) in (int,float) and abs(value) < 1e16:
                output[key] = value
    pair=raw.get("selected_reports")
    if (page=="reports" and isinstance(pair,list) and len(pair)==2 and pair[0]!=pair[1] and
            all(isinstance(item,str) and REPORT_ID.fullmatch(item) for item in pair)):
        output["selected_reports"]=pair[:]
    if page == "reports" and isinstance(raw.get("visible_reports"), list):
        output["visible_reports"] = list(dict.fromkeys(s for s in raw["visible_reports"][:4]
                                                     if isinstance(s, str) and REPORT_ID.fullmatch(s)))
    if page == "report-reader":
        report_id, report_page = raw.get("report_id"), raw.get("report_page")
        if isinstance(report_id,str) and REPORT_ID.fullmatch(report_id):
            output["report_id"] = report_id
        if type(report_page) is int and 1 <= report_page <= 1000:
            output["report_page"] = report_page
    subjects = raw.get("subjects")
    if isinstance(subjects, list):
        output["subjects"] = []
        for item in subjects[:3]:
            if not isinstance(item, dict):
                continue
            kind, code = item.get("type"), item.get("code")
            reference=(kind=="index" and isinstance(code,str) and REFERENCE_CODE.fullmatch(code)
                       and (page=="asset" or page=="overview" and raw.get("section")=="indices"))
            if (reference or valid_subject(kind, code)) and kind in SUBJECT_PAGES.get(page, set()):
                row = {"type": kind, "code": code}
                if row not in output["subjects"]:
                    output["subjects"].append(row)
    if page=="stocks":
        import research_stock_board
        output.update(research_stock_board.page(raw))
    mode = raw.get("chart")
    if page in SUBJECT_PAGES and isinstance(mode, str) and mode in MODES:
        output["chart"] = mode
    study = raw.get("study")
    studies = {"momentum20": "momentum20_pct", "volatility20": "volatility20_pct", "beta60": "beta60", "drawdown60": "drawdown60_pct"}
    if page in ("asset", "sector") and mode == "日线" and isinstance(study, str) and study in studies:
        output["study"] = PRICE_METRICS[studies[study]]["label"]
    window = raw.get("window")
    if page == "trend" and type(window) is int and window in (5, 10, 20):
        output["window"] = window
    if page == "trend":
        if raw.get("trend_group") in ("sw","exchange","ths"):
            output["trend_group"] = raw["trend_group"]
        if raw.get("trend_filter") in ("-2","-1","0","1","2","pending"):
            output["trend_filter"] = raw["trend_filter"]
    if page == "overview":
        if comparison:=comparison_controls(raw.get("comparison")):
            output["comparison"]=comparison
            output["chart"]="指数对比"
        if raw.get("compass") in ("market", "context", "holdings", "history"):
            output["compass"] = raw["compass"]
        choice=panel_selection(raw.get("reading"),output.get("subjects",()))
        if choice and not output.get("comparison"):
            output["reading"]=choice
        elif raw.get("market_metric") in ("financing_balance","financing_pct","financing_float_pct","market_cap",
                "float_market_cap","trading_volume","trading_amount","advancing_pct","pe_ttm","pb","below_book_pct","dividend_yield"):
            output["market_metric"] = raw["market_metric"]
            for k in ("market_day","market_base_day"):
                try:
                    if date.fromisoformat(raw.get(k)).isoformat()==raw[k]:
                        output[k]=raw[k]
                except (ValueError,TypeError):
                    break
            if "market_day" in output:
                start=raw.get("market_from")
                try:
                    if date.fromisoformat(start).isoformat()==start and start<=output["market_day"]:
                        output["market_from"]=start
                except (ValueError,TypeError):
                    pass
                window=raw.get("market_average")
                if type(window) is int and window in (0,5,20):
                    output["market_average"]=window
        indicator, when = raw.get("indicator"), raw.get("indicator_date")
        if isinstance(indicator, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,39}", indicator):
            output["indicator"] = indicator
            try:
                if date.fromisoformat(when).isoformat() == when:
                    output["indicator_date"] = when
            except (ValueError, TypeError):
                pass
    return output
