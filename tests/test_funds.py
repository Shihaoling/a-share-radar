"""Synthetic fund transport, unit, date, selection and throttling contracts."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
import json
import os
import unittest
import urllib.error
from unittest.mock import Mock, patch

from pipeline.funds import ENDPOINT, FIELDS, _Client, _Failure, _index_match, _match, build_funds_snapshot, enrich_funds

NOW = datetime.fromisoformat("2026-11-16T19:00:00+08:00")
SECRET = "ac" * 28


def seed():
    return {"sectors": [{"id": "801780.SI", "taxonomy": "SW2021", "name": "银行"},
                        {"id": "801790.SI", "taxonomy": "SW2021", "name": "非银金融"},
                        {"id": "801230.SI", "taxonomy": "SW2021", "name": "综合"},
                        {"id": "legacy", "name": "银行"}], "sources": []}


def catalog(code="512800.SH", manager="华夏基金", index="中证银行指数", name="银行ETF"):
    return {"ts_code": code, "csname": name, "cname": f"{manager}{index}交易型开放式指数证券投资基金",
            "index_code": "399986.SZ", "index_name": index, "list_date": "20200101",
            "list_status": "L", "mgr_name": manager, "etf_type": "境内"}


def quote(code="512800.SH", day="20261116", close=1.2):
    return {"ts_code": code, "trade_date": day, "close": close, "pct_chg": 1.0, "amount": 100}


def size(code="512800.SH", day="20261113", nav=1.1, close=1.11, total_size=250000):
    return {"ts_code": code, "trade_date": day, "total_share": 200000,
            "total_size": total_size, "nav": nav, "close": close}


class Response:
    status = 200
    headers = {}

    def __init__(self, value, url=ENDPOINT):
        self.body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, count):
        return self.body[:count]

    def geturl(self):
        return self.url


@contextmanager
def provider(overrides=None):
    calls = []
    defaults = {"etf_basic": [catalog()], "fund_basic": [], "fund_daily": [quote()], "etf_share_size": [size()]}

    def request(req, **kwargs):
        body = json.loads(req.data)
        calls.append(body)
        value = (overrides or {}).get(body["api_name"], defaults[body["api_name"]])
        if isinstance(value, Exception):
            raise value
        if isinstance(value, Response):
            return value
        if isinstance(value, dict):
            return Response(value)
        fields = body["fields"].split(",")
        return Response({"code": 0, "data": {"fields": fields,
            "items": [[row.get(key) for key in fields] for row in value]}})

    opener = Mock()
    opener.open.side_effect = request
    with patch.dict(os.environ, {"PRIMARY_DATA_TOKEN": SECRET}), \
         patch("pipeline.stock_api.urllib.request.build_opener", return_value=opener), \
         patch("pipeline.funds.time.sleep") as sleep:
        yield calls, opener, sleep


class FundTests(unittest.TestCase):
    def test_shared_guard_is_acquired_once_for_each_fund_request(self):
        with provider() as (calls, _, _):
            spans = []
            @contextmanager
            def guard():
                start = len(calls)
                try:
                    yield
                finally:
                    spans.append((start, len(calls)))

            enrich_funds(seed(), now=NOW, request_guard=guard)
        self.assertEqual(spans, [(0, 1), (1, 2), (2, 3)])

    def test_abbreviated_domestic_food_and_transport_indices(self):
        self.assertEqual(_match(catalog(index='中证细分食品'))[0], '801120.SI')
        self.assertEqual(_match(catalog(index='中证运输指数'))[0], '801170.SI')
        self.assertIsNone(_match(catalog(index='全球食品指数')))

    def assert_safe(self, result):
        self.assertNotIn(SECRET, json.dumps(result, ensure_ascii=False, allow_nan=False))

    def test_dated_values_and_units_do_not_mix_latest_price_with_old_nav(self):
        original = seed()
        with provider() as (calls, _, sleep):
            result = enrich_funds(original, now=NOW)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result["fund_state"]["requests_this_run"], 3)
        self.assertEqual(len(sleep.call_args_list), 2)
        self.assertTrue(all(5.9 < args.args[0] <= 6 for args in sleep.call_args_list))
        fund = result["sectors"][0]["funds"][0]
        self.assertEqual(fund["price"], 1.2)
        self.assertEqual(fund["price_date"], "2026-11-16")
        self.assertEqual(fund["nav_date"], "2026-11-13")
        self.assertEqual(fund["aum_cny"], 2_500_000_000)
        self.assertEqual(fund["turnover_cny"], 100000)
        self.assertIsNone(fund["premium_pct"])
        self.assertEqual(fund["match_status"], "index_name_candidate")
        self.assertIn("未核验", fund["match_basis"])
        self.assertIn("控股", fund["broker_relation"])
        self.assertNotIn("funds", original["sectors"][0])
        self.assert_safe(result)

    def test_same_day_premium_and_price_fallback(self):
        with provider({"fund_daily": []}):
            result = enrich_funds(seed(), now=NOW)
        fund = result["sectors"][0]["funds"][0]
        self.assertEqual(fund["price"], 1.11)
        self.assertEqual(fund["price_date"], fund["nav_date"])
        self.assertAlmostEqual(fund["premium_pct"], .909091)
        self.assertTrue(fund["stale"])

    def test_offline_and_missing_credentials_never_send_request(self):
        original = seed()
        with patch.dict(os.environ, {}, clear=True), patch("pipeline.stock_api.urllib.request.build_opener") as build:
            result = enrich_funds(original, {"funds": {"token": SECRET}}, NOW)
        build.assert_not_called()
        self.assertEqual(result["sources"][-1]["error_code"], "not_configured")
        with provider() as (calls, _, _):
            offline = enrich_funds(seed(), {"network_enabled": False}, NOW)
        self.assertEqual(calls, [])
        self.assertEqual(offline["sources"][-1]["error_code"], "offline")
        self.assert_safe(result)

    def test_catalog_weekly_and_values_daily_cache(self):
        with provider() as (calls, _, _):
            first = enrich_funds(seed(), now=NOW)
            second = enrich_funds(first, now=NOW + timedelta(minutes=5))
        self.assertEqual(len(calls), 3)
        self.assertEqual(second["fund_state"]["requests_this_run"], 0)
        tomorrow = NOW + timedelta(days=1)
        with provider({"fund_daily": [quote(day="20261117")],
                       "etf_share_size": [size(day="20261116")]}) as (calls, _, _):
            third = enrich_funds(second, now=tomorrow)
        self.assertEqual([x["api_name"] for x in calls], ["fund_daily", "etf_share_size"])
        self.assertEqual(third["sectors"][0]["funds"][0]["price_date"], "2026-11-17")

    def test_no_broad_cross_border_or_nonbroker_substitution(self):
        catalogs = [catalog(), catalog("510300.SH", index="沪深300指数"),
                    catalog("159888.SZ", index="恒生银行指数"),
                    catalog("159889.SZ", manager="无股权关联基金"),
                    catalog("159890.SZ", index="中证银行证券行业指数"),
                    catalog("159891.SZ", index="中证非银行金融指数")]
        with provider({"etf_basic": catalogs}):
            result = enrich_funds(seed(), now=NOW)
        self.assertEqual([x["code"] for x in result["sectors"][0]["funds"]], ["512800.SH"])
        self.assertEqual([x["code"] for x in result["sectors"][1]["funds"]], ["159891.SZ"])
        self.assertEqual(result["sectors"][2]["funds"], [])
        self.assertEqual(result["sectors"][3]["funds"], [])

    def test_verified_provider_domestic_enum_and_cross_border_exclusion(self):
        domestic = dict(catalog(), etf_type="纯境内")
        overseas = dict(catalog("159888.SZ", index="恒生银行指数"), etf_type="纯境内")
        with provider({"etf_basic": [domestic, overseas]}):
            result = enrich_funds(seed(), now=NOW)
        self.assertEqual([x["code"] for x in result["sectors"][0]["funds"]], ["512800.SH"])

    def test_max_three_prefer_different_managers_and_larger_funds(self):
        codes = ["510001.SH", "510002.SH", "510003.SH", "510004.SH", "510005.SH"]
        managers = ["华夏基金", "华夏基金", "广发基金", "易方达基金", "南方基金"]
        catalogs = [catalog(code, manager) for code, manager in zip(codes, managers)]
        values = [size(code, total_size=1000 - i * 100) for i, code in enumerate(codes)]
        with provider({"etf_basic": catalogs, "etf_share_size": values}):
            result = enrich_funds(seed(), now=NOW)
        funds = result["sectors"][0]["funds"]
        self.assertEqual(len(funds), 3)
        self.assertEqual([x["manager"] for x in funds], ["华夏基金", "广发基金", "易方达基金"])
        self.assertIn("参股", funds[2]["broker_relation"])

    def test_rate_limit_stops_and_persists_global_cooldown(self):
        error = urllib.error.HTTPError(ENDPOINT, 429, SECRET, {"Retry-After": "7200"}, None)
        with provider({"fund_daily": error}) as (calls, _, _):
            first = enrich_funds(seed(), now=NOW)
            second = enrich_funds(first, now=NOW + timedelta(minutes=5))
        self.assertEqual(len(calls), 2)
        self.assertEqual(second["fund_state"]["requests_this_run"], 0)
        self.assertEqual(second["fund_state"]["status"], "cooldown")
        self.assert_safe(first)

    def test_api_permission_failure_cools_one_endpoint_without_echoing_message(self):
        denied = {"code": -2001, "msg": "没有访问该接口的权限 " + SECRET}
        with provider({"etf_share_size": denied}) as (calls, _, _):
            first = enrich_funds(seed(), now=NOW)
            second = enrich_funds(first, now=NOW + timedelta(minutes=30))
        self.assertEqual(len(calls), 3)
        fund = second["sectors"][0]["funds"][0]
        self.assertEqual(fund["price"], 1.2)
        self.assertIsNone(fund["nav"])
        self.assertIsNone(fund["aum_cny"])
        self.assert_safe(second)

    def test_invalid_endpoint_and_redirect_cannot_receive_token(self):
        with provider() as (calls, _, _):
            result = enrich_funds(seed(), {"funds": {"endpoint": "https://example.invalid/"}}, NOW)
        self.assertEqual(calls, [])
        self.assertEqual(result["sources"][-1]["error_code"], "invalid_endpoint")
        redirected = Response({}, url="https://example.invalid/?token=" + SECRET)
        with provider({"etf_basic": redirected}) as (calls, _, _):
            result = enrich_funds(seed(), now=NOW)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["sources"][-1]["error_code"], "redirect_blocked")
        self.assert_safe(result)

    def test_client_hard_request_limit_and_minimum_interval(self):
        with provider() as (calls, _, _):
            client = _Client(SECRET, {"max_requests": 999, "min_interval_seconds": 0}, NOW)
            self.assertEqual(client.max_requests, 4)
            self.assertEqual(client.interval, 3)
            for _ in range(4):
                client.request("etf_basic", {"list_status": "L"})
            with self.assertRaisesRegex(_Failure, "budget_exhausted"):
                client.request("etf_basic", {"list_status": "L"})
        self.assertEqual(len(calls), 4)

    def test_invalid_numeric_future_and_wrong_snapshot_rows_do_not_become_prices(self):
        quotes = [quote(close=float("nan")), quote("510001.SH", day="20261117"),
                  quote("510002.SH", day="20261113")]
        with provider({"fund_daily": quotes}):
            result = enrich_funds(seed(), now=NOW)
        self.assertEqual(result["sectors"][0]["funds"][0]["price"], 1.11)
        self.assertEqual(result["sources"][-1]["error_code"], "invalid_number")
        self.assert_safe(result)

    def test_partial_daily_batch_retains_prior_fund_quote(self):
        with provider():
            first = enrich_funds(seed(), now=NOW)
        tomorrow = NOW + timedelta(days=1)
        with provider({"fund_daily": [quote("510999.SH", "20261117")],
                       "etf_share_size": []}):
            result = enrich_funds(first, now=tomorrow)
        fund = result["sectors"][0]["funds"][0]
        self.assertEqual(fund["price"], 1.2)
        self.assertEqual(fund["price_date"], "2026-11-16")
        self.assertTrue(fund["stale"])

    def test_unknown_calendar_makes_no_requests(self):
        with provider() as (calls, _, _):
            result = enrich_funds(seed(), now=NOW.replace(year=2028))
        self.assertEqual(calls, [])
        self.assertEqual(result["sources"][-1]["error_code"], "unknown_calendar")

    def test_honors_shared_primary_service_cooldown(self):
        data = seed()
        data["stock_api_state"] = {"cooldown_until": (NOW + timedelta(hours=2)).isoformat()}
        with provider() as (calls, _, _):
            result = enrich_funds(data, now=NOW)
        self.assertEqual(calls, [])
        self.assertEqual(result["fund_state"]["status"], "cooldown")

    def test_full_directory_retains_overseas_cash_new_managers_and_unpriced_listings(self):
        unsupported = dict(catalog("159201.SZ", manager="新管理人", index="恒生科技", name="恒生科技ETF"), etf_type="QDII")
        cash = dict(catalog("511880.SH", index=None, name="银华货币ETF"), index_code=None)
        new = dict(catalog("159202.SZ", manager="新管理人", index="中证A500", name="中证A500ETF"), index_code="000510.CSI")
        sub_index = dict(catalog("159203.SZ", manager="新管理人", index="300医药", name="沪深300医药ETF"), index_code="000913.CSI")
        with provider({"etf_basic": [catalog(), unsupported, cash, new, sub_index]}):
            out = enrich_funds(seed(), now=NOW)
        self.assertEqual(len(out["sectors"][0]["funds"]), 1)
        snapshot = build_funds_snapshot(out, now=NOW)
        funds = {item["code"]: item for item in snapshot["funds"]}
        self.assertEqual(len(funds), 5)
        self.assertEqual(funds["159201.SZ"]["tags"][0]["type"], "overseas")
        self.assertEqual(funds["511880.SH"]["tags"][0]["type"], "cash")
        self.assertEqual(funds["159202.SZ"]["tags"][0]["type"], "index")
        self.assertEqual(funds["159203.SZ"]["tags"][0]["type"], "sector")
        self.assertIsNone(funds["159202.SZ"]["price"])
        self.assertIsNone(funds["159202.SZ"]["broker_relation"])
        self.assertEqual(funds["159201.SZ"]["manager"], "新管理人")

    def test_general_registry_requires_exact_exchange_active_dates_and_unique_identity(self):
        code = "508123.SH"
        reit = dict(ts_code=code, name="基础设施REIT", management="测试基金公司", market="E",
                    status="L", list_date="20261116", delist_date="20261217", fund_type="REITs")
        bond = dict(reit, ts_code="161210.SZ", name="债券基金", fund_type="债券型")
        mixed = dict(reit, ts_code="161220.SZ", name="混合基金", fund_type="混合型")
        invalid = [dict(reit, ts_code=f"50900{n}.SH", **bad) for n,bad in enumerate((
            {"name":""}, {"market":"O"}, {"status":"D"}, {"list_date":None},
            {"list_date":"20261117"}, {"delist_date":"20261116"}, {"delist_date":"?"},
            {"delist_date":"20251117"}, {"name":SECRET}))]
        duplicate = dict(reit, ts_code="505001.SH")
        registry = [reit, reit, bond, mixed, *invalid, duplicate, dict(duplicate,name="另一只"),
                    dict(reit,ts_code="512800.SH",name="同码ETF")]
        day = [quote(r["ts_code"]) for r in registry] + [quote("511111.SH")]
        cfg = {"funds":{"include_exchange_funds":True}}
        with provider({"fund_basic":registry, "fund_daily":day}) as (calls, _, _):
            result = enrich_funds(seed(), cfg, now=NOW)
        self.assertEqual([c["api_name"] for c in calls], ["etf_basic","fund_daily","etf_share_size","fund_basic"])
        self.assertEqual(calls[-1]["params"], {"market":"E","status":"L"})
        self.assert_safe(result)
        view = build_funds_snapshot(result, now=NOW, listed_unit_nav={code:["2026-11-16",1.0]})
        items = {row["code"]:row for row in view["funds"]}
        self.assertEqual(set(items), {code,"512800.SH","161210.SZ","161220.SZ"})
        self.assertEqual(items["512800.SH"]["index_name"], "中证银行指数")
        self.assertNotIn("fund_type", items["512800.SH"])
        self.assertEqual([items[c]["tags"][0]["type"] for c in (code,"161210.SZ","161220.SZ")], ["reit","bond","mixed"])
        self.assertEqual((items[code]["price"],items[code]["premium_pct"]), (1.2,20.0))
        self.assertIsNone(items[code]["index_name"])
        self.assertNotIn("nav_and_aum",items[code]["data_sources"])
        self.assertTrue(items[code]["source_url"].endswith("doc_id=19"))
        self.assertEqual([r["code"] for r in result["sectors"][0]["funds"]], ["512800.SH"])

    def test_founding_date_must_match_the_listing_and_does_not_authorize_prices(self):
        cfg={"funds":{"include_exchange_funds":True}}
        before=dict(ts_code="512800.SH", name="银行ETF", market="E", status="L",
                    list_date="20261116", found_date="20261111", fund_type="股票型")
        for listing, founded in (("20261116","20261111"),("20261113",None),("20261109",None)):
            with provider({"etf_basic":[dict(catalog(),list_date="20261116")],
                           "fund_basic":[dict(before,list_date=listing)]}):
                result=enrich_funds(seed(), cfg, now=NOW)
            packet=build_funds_snapshot(result, now=NOW, listed_unit_nav={"512800.SH":["2026-11-13",1.06]})
            self.assertEqual(len(packet["funds"]),1)
            r=packet["funds"][0]
            self.assertEqual(r.get("found_date"),"2026-11-11" if founded else None)
            self.assertEqual(r["nav"],1.06 if founded else None)
            self.assertIsNone(r["premium_pct"])
            self.assertEqual(r["price_date"],"2026-11-16")

    def test_daily_general_catalog_refresh_is_bounded_reuses_same_day_and_retains_partial(self):
        cfg = {"funds":{"include_exchange_funds":True}}
        rows = [dict(ts_code=f"508{i:03}.SH", name=f"基础设施{i}REIT", market="E", status="L",
                     list_date="20200101", fund_type="REITs") for i in range(104)]
        with provider({"fund_basic":rows}) as (calls,_,_):
            first = enrich_funds(seed(), cfg, now=NOW)
            again = enrich_funds(first, cfg, now=NOW + timedelta(minutes=20))
        self.assertEqual(len(calls),4)
        tomorrow = NOW + timedelta(days=1)
        new = dict(catalog("159777.SZ", manager="新基金公司", index="中证A50", name="中证A50ETF"),
                   list_date="20261117")
        with provider({"etf_basic":[catalog(), new],"fund_basic":rows[:90],
                       "fund_daily":[quote("159777.SZ","20261117")],
                       "etf_share_size":[size(day="20261116")]}) as (calls,_,_):
            out = enrich_funds(again,cfg,now=tomorrow)
        self.assertEqual(len(calls),4)
        self.assertEqual(out["fund_state"]["status"],"partial")
        cache = out["fund_state"]["cache"]
        self.assertEqual(cache["fund_basic"]["target_date"],"2026-11-16")
        self.assertEqual(len(cache["fund_basic"]["rows"]),104)
        self.assertEqual(out["fund_state"]["endpoints"]["fund_basic"]["error_code"],"incomplete_catalog")
        items={r["code"]:r for r in build_funds_snapshot(out,now=tomorrow)["funds"]}
        self.assertEqual(items["159777.SZ"]["price_date"],"2026-11-17")

    def test_reassigned_codes_never_reuse_prelisting_daily_prices_or_sizes(self):
        cfg = {"funds":{"include_exchange_funds":True}}
        code = "508123.SH"
        before = dict(ts_code=code, name="基础设施REIT", market="E", status="L",
                      list_date="20241101", fund_type="REITs")
        with provider({"fund_basic":[before], "fund_daily":[quote(code),quote()]}):
            result = enrich_funds(seed(), cfg, now=NOW)
        tomorrow = NOW+timedelta(days=1)
        with provider({"etf_basic":[dict(catalog(),list_date="20261117")],
                       "fund_basic":[dict(before,list_date="20261117")],
                       "fund_daily":[], "etf_share_size":[] }):
            next_day = enrich_funds(result, cfg, now=tomorrow)
        for r in build_funds_snapshot(next_day, now=tomorrow, listed_unit_nav={code:["2026-11-16",1]})["funds"]:
            self.assertTrue(all(r[key] is None for key in ("price","price_date","nav","aum_cny","pct_chg","premium_pct")))

    def test_delayed_nav_keeps_its_own_date_while_size_moves_forward(self):
        with provider():
            old = enrich_funds(seed(), now=NOW)
        with provider({"etf_share_size": [size(day="20261116", nav=None, total_size=300000)],
                       "fund_daily": [quote(day="20261117")]}):
            next_day = enrich_funds(old, now=NOW + timedelta(days=1))
        fund = build_funds_snapshot(next_day, now=NOW + timedelta(days=1))["funds"][0]
        self.assertEqual(fund["nav"], 1.1)
        self.assertEqual(fund["nav_date"], "2026-11-13")
        self.assertEqual(fund["aum_date"], "2026-11-16")
        self.assertIsNone(fund["premium_pct"])

    def test_old_filtered_catalog_survives_denial_and_retries_after_cooldown(self):
        with provider():
            old = enrich_funds(seed(), now=NOW)
        old["fund_state"]["version"] = 3
        denied = {"code": -2001, "msg": "没有访问该接口的权限"}
        with provider({"etf_basic": denied}):
            retained = enrich_funds(old, now=NOW + timedelta(minutes=1))
        self.assertEqual(build_funds_snapshot(retained, now=NOW)["funds"][0]["price"], 1.2)
        self.assertTrue(retained["fund_state"]["cache"]["etf_basic"]["refresh_required"])
        with provider({"etf_basic": [catalog(), catalog("159201.SZ", manager="新管理人")]}):
            refreshed = enrich_funds(retained, now=NOW + timedelta(days=1, minutes=2))
        self.assertEqual(len(build_funds_snapshot(refreshed, now=NOW)["funds"]), 2)

    def test_index_funds_and_public_snapshot(self):
        self.assertEqual(_index_match({"index_code": "000300.SH", "index_name": "沪深300"}), "sh000300")
        self.assertIsNone(_index_match({"index_code": "000813.CSI", "index_name": "中证细分化工"}))
        broad = {"ts_code": "510300.SH", "csname": "沪深300ETF", "cname": "华夏沪深300ETF",
                 "index_code": "000300.SH", "index_name": "沪深300", "list_date": "20120504",
                 "list_status": "L", "mgr_name": "华夏基金", "etf_type": "境内"}
        rows = {"etf_basic": [catalog(), broad],
                "fund_daily": [quote(), quote("510300.SH", "20261116", 4.0)],
                "etf_share_size": [size(), size("510300.SH", "20261113", 3.9, 3.98, 180000)]}
        with provider(rows):
            result = enrich_funds(seed(), now=NOW)
        group = result["index_funds"].get("sh000300", [])
        self.assertEqual([row["code"] for row in group], ["510300.SH"])
        self.assertEqual(group[0]["pct_chg"], 1.0)
        self.assertEqual(group[0]["total_share"], 200000)
        self.assertIn("index_fund_count", result["fund_summary"])
        result["market"] = [{"id": "sh000300", "name": "沪深300"}]
        snapshot = build_funds_snapshot(result, now=NOW)
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["source"], "sxdata_fund_api")
        item = next(row for row in snapshot["funds"] if row["code"] == "510300.SH")
        self.assertIn({"type": "index", "code": "sh000300", "name": "沪深300"}, item["tags"])
        self.assertTrue(any("不构成投资建议" in note for note in snapshot["notes"]))
        self.assert_safe(result)


if __name__ == "__main__":
    unittest.main()
