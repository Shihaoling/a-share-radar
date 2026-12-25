import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import market_fundamentals as market
from pipeline.stock_api import _Failure

DAY = "2026-12-01"
NOW = datetime(2026, 12, 2, 9, 13, tzinfo=ZoneInfo("Asia/Shanghai"))


class MarketFundamentalsTests(unittest.TestCase):
    def test_valuation_units_positive_earnings_and_observed_dividends(self):
        items = {"600010.SH": {"market_cap": 100, "pe_ttm": 10, "dv_ttm": 2},
                 "300010.SZ": {"market_cap": 200, "pe_ttm": 20, "dv_ttm": 0},
                 "920000.BJ": {"market_cap": 150, "pe_ttm": -3},
                 "900001.SH": {"market_cap": 1000, "pe_ttm": 10},  # B share
                 "689009.SH": {"market_cap": 500, "dv_ttm": 4}}  # depositary receipt
        totals = market.stock_totals(items)
        self.assertEqual(totals["stock_count"], 3)
        self.assertEqual(totals["pe_count"], 2)
        self.assertEqual(totals["pe_ttm"], 15)
        self.assertAlmostEqual(totals["dividend_yield"], 2 / 3, places=6)
        self.assertEqual(totals["dividend_count"], 2)
        self.assertEqual(totals["bj_market_cap"], 15_000_000_000)

    def test_stock_pb_and_float_require_specific_units_and_same_day(self):
        rows = [{"trade_date": "20261201", "ts_code": code, "total_mv": 10000, "pb": pb, "circ_mv": 8000}
                for code, pb in [("600001.SH", 0.5), ("000001.SZ", 2), ("920000.BJ", 1)]]
        totals = market.daily_totals(rows, DAY)
        self.assertEqual(totals["float_market_cap"], 240000000)
        self.assertAlmostEqual(totals["pb"], 3 / 3.5, places=6)
        self.assertAlmostEqual(totals["below_book_pct"], 100/3, places=6)
        self.assertEqual(totals["below_book_count"], 1)
        rows[-1]["circ_mv"] = 12000
        rows[-1]["pb"] = -1
        self.assertNotIn("float_market_cap", market.daily_totals(rows, DAY))
        self.assertNotIn("pb", market.daily_totals(rows, DAY))
        floats = {"date":"2026-12-02", "items":{"600001.SH":{"float_mv": 1000}}}
        self.assertNotIn("float_market_cap", market.snapshot_totals(
            {"items":{"600001.SH":{"market_cap": 15}}}, floats, DAY))

    def test_both_leverage_denominators_and_same_session_market_breadth(self):
        margin = self.receipt("margin", [("SSE", 10), ("BSE", 2), ("SZSE", 8)])
        daily = {"SH":{"count":4,"amount":100,"regular":40,"after":0,"up":2,"down":1},
                 "SZ":{"count":6,"amount":90,"regular":30,"after":1,"up":3,"down":3}}
        receipts = {"margin":margin,"daily_info":{},"sz_daily_info":{},"daily-volume":{DAY:daily}}
        stocks = {DAY:{"stock_counts":{"SH":4,"SZ":6}, "float_market_cap":500}}
        self.assertIsNone(market.assemble([DAY], receipts, stocks, NOW)["history"][0]["trading_amount"])
        for part in daily.values():
            part["amount_source"] = market.AMOUNT_SOURCE
        row = market.assemble([DAY], receipts, stocks, NOW, [{"date":DAY,"market_cap":1000}])["history"][0]
        self.assertEqual((row["financing_pct"],row["financing_float_pct"]), (2,4))
        self.assertEqual((row["trading_amount"], row["advancing_pct"],row["flat_count"]), (190,50,1))
        del margin[DAY]["SSE"]
        daily["SH"]["count"] = 3
        row = market.assemble([DAY], receipts, stocks, NOW)["history"][0]
        for key in ("financing_float_pct","advancing_pct","trading_amount"):
            self.assertIsNone(row[key])

    def test_daily_amount_in_thousands_separate_after_hours(self):
        rows = [{"trade_date":"20261201", "ts_code":f"{i:06}.SZ","vol":1,"ah_vol":0,
                 "amount":1,"ah_amount":0.1,"pct_chg": -2 if i else 0} for i in range(2300)]
        result = market.stock_volume(rows, DAY)["SZ"]
        self.assertEqual(result["amount"], 2530000)
        self.assertEqual((result["up"], result["down"]), (0,2299))
        del rows[0]["ah_amount"]
        self.assertNotIn("amount", market.stock_volume(rows, DAY)["SZ"])

    def receipt(self, api, entries):
        if api == "margin":
            rows = [{"trade_date": "20261201", "exchange_id": ex, "rzye": v} for ex, v in entries]
        else:
            rows = [{"trade_date": "20261201", "ts_code": key, "total_mv": v} for key, v in entries]
        return market.exchange_values(api, rows, {DAY})

    def test_combines_same_date_and_all_exchanges_without_double_counting(self):
        receipts = {"margin": self.receipt("margin", [("SSE", 10), ("BSE", 2), ("SZSE", 8)]),
                    "daily_info": self.receipt("daily_info", [("SH_A", 1), ("SH_STAR", 2), ("SH_MARKET", 50)]),
                    "sz_daily_info": self.receipt("sz_daily_info", [("主板A股", 3), ("创业板A股", 4), ("股票", 50)])}
        stocks = {DAY: {"bj_market_cap": 5, "stock_count": 1, "pe_ttm": 5}}
        packet = market.assemble([DAY, "2026-12-02"], receipts, stocks, NOW)
        self.assertEqual(packet["history"][0]["market_cap"], 300000012)
        self.assertEqual(packet["history"][0]["financing_pct"], round(20 / 300000012 * 100, 8))
        self.assertEqual(packet["latest"]["financing_balance"], {"date": DAY, "value": 20})
        self.assertEqual(sum(packet["history"][0]["financing_by_exchange"].values()),20)
        self.assertIsNone(packet["history"][1]["financing_pct"])
        del receipts["margin"][DAY]["BSE"]
        part = market.assemble([DAY], receipts, stocks, NOW)
        self.assertIsNone(part["latest"]["financing_balance"])
        self.assertEqual(part["history"][0]["financing_by_exchange"],receipts["margin"][DAY])
        self.assertIsNone(part["latest"]["financing_pct"])
        row = {"date":DAY}
        market.retain_disclosures(row,part["history"][0])
        self.assertEqual(row["financing_by_exchange"],receipts["margin"][DAY])
        self.assertFalse(market.financing_parts({**row, "financing_balance":20}))
        self.assertFalse(market.financing_parts({**row, "exchanges":["SSE","BSE"]}))
        self.assertFalse(market.financing_parts({**packet["history"][0],"financing_balance":21}))
        self.assertFalse(market.financing_parts({**row,"financing_by_exchange":{"SSE":True,"SZSE":8}}))
        kept = market.assemble([DAY],receipts,stocks,NOW,packet["history"])["history"][0]
        self.assertEqual(kept["financing_balance"],20)
        self.assertEqual(kept["financing_by_exchange"],packet["history"][0]["financing_by_exchange"])
        del receipts["daily_info"][DAY]["SH_STAR"]
        self.assertIsNone(market.assemble([DAY], receipts, stocks, NOW)["latest"]["market_cap"])

    def test_volume_migration_units_zero_revisions_and_same_day(self):
        old = "2026-11-25"
        latest = "2026-12-01"
        with TemporaryDirectory() as work:
            cache = Path(work)
            # Legacy receipts only contained market cap; every date missing volume must be requested.
            for api, segments in market.SECTIONS.items():
                (cache / (api + ".json")).write_text(json.dumps(
                    {d: dict.fromkeys(segments, 50) for d in market.sessions(NOW.date(), 7)}))
            seen_dates = {}
            def fetch(api, params):
                if api == "margin":
                    return []
                seen_dates[api] = params["start_date"]
                keys = market.SECTIONS[api]
                amounts = [2, 3] if api == "daily_info" else [12, 0]
                rows = [{"trade_date": d.replace("-", ""), "ts_code": key, "total_mv": 5, "vol": value}
                        for d in (old, latest) for key, value in zip(keys, amounts)]
                if api == "daily_info":
                    rows += [{"trade_date": "20261130", "ts_code": k, "total_mv": 10, "vol": 0} for k in keys]
                return rows
            packet = market.refresh(cache, cache/"out.json", cache, NOW, window=5, stock_limit=0, volume_limit=0, fetch=fetch)
            self.assertEqual(set(seen_dates.values()), {"20261125"})
            rows = {p["date"]: p for p in packet["history"]}
            self.assertEqual((rows[latest]["sh_volume"], rows[latest]["sz_volume"], rows[latest]["trading_volume"]),
                             (500000000, 12, 500000012))
            self.assertEqual(rows["2026-11-30"]["sh_volume"], 0)
            self.assertIsNone(rows["2026-11-30"]["trading_volume"])
            self.assertEqual(packet["latest"]["trading_volume"], {"date": latest, "value": 500000012})
            def correction(api, params):
                rows = fetch(api, params)
                for row in rows:
                    if api == "sz_daily_info" and row["trade_date"] == "20261201":
                        row["vol"] = 0
                return rows
            revised = market.refresh(cache, cache/"out.json", cache, NOW, window=5, stock_limit=0, volume_limit=0, fetch=correction)
            self.assertEqual(revised["latest"]["trading_volume"]["value"], 500000000)

    def test_shenzhen_official_cap_fallback_requires_both_segments_and_yields_to_primary(self):
        receipts = {api: {} for api in ("margin", *market.SECTIONS)}
        receipts["daily_info"] = {DAY: {"SH_A": 40, "SH_STAR": 10}}
        receipts["margin"] = {DAY: {"SSE": 1, "SZSE": 2, "BSE": 3}}
        backup = receipts["szse-market-cap"] = {DAY: {"主板A股": 35}}
        stocks = {DAY: {"bj_market_cap": 5}}
        self.assertIsNone(market.assemble([DAY], receipts, stocks, NOW)["history"][0]["market_cap"])
        backup[DAY]["创业板A股"] = 10
        row = market.assemble([DAY], receipts, stocks, NOW)["history"][0]
        self.assertEqual((row["market_cap"], row["financing_pct"], row["trading_volume"]), (100, 6, None))
        self.assertIn("深交所", row["market_cap_basis"])
        receipts["sz_daily_info"] = {DAY: {"主板A股": 36, "创业板A股": 10}}
        exact = market.assemble([DAY], receipts, stocks, NOW)["history"][0]
        self.assertEqual(exact["market_cap"], 101)
        self.assertNotIn("market_cap_basis", exact)

    def test_stock_volume_requires_after_hours_field_and_keeps_zero(self):
        rows = [{"trade_date": "20261201", "ts_code": f"{i:06}.SZ", "vol": 0.1, "ah_vol": 0}
                for i in range(2300)]
        measured = market.stock_volume(rows, DAY)["SZ"]
        self.assertEqual(measured, {"count": 2300, "regular": 23000, "after": 0})
        rows[0]["ah_vol"] = None
        self.assertNotIn("SZ", market.stock_volume(rows, DAY))
        rows[0]["ah_vol"] = 1
        self.assertNotIn("SZ", market.stock_volume([*rows, rows[0]], DAY))
        self.assertEqual(market.stock_volume(rows, DAY)["SZ"]["after"], 100)

    def test_empty_shenzhen_volume_uses_comparable_stock_coverage_for_both_markets(self):
        sample = {"count": 2, "regular": 100, "after": 10}
        receipts = {api: {} for api in ["margin", *market.SECTIONS]}
        receipts["daily_info-vol"] = {DAY: {"SH_A": 80, "SH_STAR": 40}}
        receipts["daily-volume"] = {DAY: {"SZ": sample, "SH": sample}}
        stock = {DAY: {"stock_counts": {"SH": 2, "SZ": 2}}}
        row = market.assemble([DAY], receipts, stock, NOW)["history"][0]
        self.assertEqual((row["sh_volume"], row["sz_volume"], row["trading_volume"]), (110, 110, 220))
        self.assertIn("不含大宗", row["volume_basis"])
        stock[DAY]["stock_counts"]["SZ"] = 3
        self.assertIsNone(market.assemble([DAY], receipts, stock, NOW)["latest"]["trading_volume"])

    def test_archive_survives_a_rolling_window_or_unavailable_local_cache(self):
        old = {"date": "2026-09-01", "financing_balance": 100, "market_cap": 10000,
               "pe_ttm": 12, "dividend_yield": 2, "exchanges": list(market.EXCHANGES)}
        missing = {"date": "2026-11-30"}
        receipts = {api: {} for api in ["margin", *market.SECTIONS]}
        packet = market.assemble([DAY], receipts, {}, NOW, [old, missing, {**old, "date": "2026-12-03"}])
        self.assertEqual([r["date"] for r in packet["history"]], ["2026-09-01", "2026-11-30", DAY])
        self.assertEqual(packet["latest"]["financing_pct"], {"date": "2026-09-01", "value": 1})
        self.assertIsNone(packet["history"][1]["pe_ttm"])

    def test_conflicting_or_out_of_range_disclosures(self):
        with self.assertRaises(_Failure):
            self.receipt("margin", [("SSE", 10), ("SSE", 11)])
        self.assertEqual(self.receipt("margin", [("SSE", 10), ("SSE", 10)])[DAY]["SSE"], 10)
        self.assertEqual({}, market.exchange_values("margin", [
            {"trade_date": "20261202", "exchange_id": "SSE", "rzye": 10},
            {"trade_date": "20261201", "exchange_id": "SZSE", "rzye": None}], {DAY}))

    def test_archive_and_daily_updates_merge_without_replacing_verified_values(self):
        with TemporaryDirectory() as work:
            cache = Path(work)
            output = cache / "public.json"
            (cache / "history").mkdir()
            archive = cache / "history/rows.json"
            old = {"date":"2023-12-04", "financing_balance":8, "pe_ttm":14}
            archive.write_text(json.dumps({"history":[old, {"date":DAY, "pe_ttm":12, "financing_balance":20}]}))
            current = {"history":[{"date":DAY, "pe_ttm":16, "market_cap":100, "financing_balance":0,
                                   "trading_volume":5, "sh_volume":3, "sz_volume":2, "volume_basis":"交易所汇总"}]}
            packet = market.publish_history(cache, output, NOW, recent=current)
            self.assertEqual(packet["history"][0]["date"], "2023-12-01")
            self.assertIsNone(packet["history"][0]["pe_ttm"])
            self.assertEqual(packet["history"][-1]["financing_pct"], 0)
            archive.write_text(json.dumps({"history":[{**old, "market_cap":200}, {"date":DAY, "pe_ttm":9}]}))
            refreshed = market.publish_history(cache, output, NOW)
            rows = {row["date"]:row for row in refreshed["history"]}
            self.assertEqual(rows["2023-12-04"]["financing_pct"], 4)
            self.assertEqual(rows[DAY]["pe_ttm"],16)
            self.assertEqual(refreshed["latest"]["trading_volume"]["value"],5)
            self.assertEqual(market.publish_history(cache, output, NOW.replace(minute=30)),refreshed)

    def test_historical_volumes_retain_distinct_basis_and_missing_after_hours(self):
        day = "2026-07-03"
        rows = [{"trade_date":"20260703", "ts_code":f"{i:06}.SZ", "vol":1} for i in range(2300)]
        daily = market.stock_volume(rows, day)["SZ"]
        self.assertIsNone(daily["after"])
        receipts = {api:{} for api in ("margin", *market.SECTIONS)}
        receipts["daily-volume"] = {day:{"SH":daily, "SZ":daily}}
        stocks = {day:{"stock_counts":{"SH":2300, "SZ":2300}}}
        row = market.assemble([day], receipts, stocks, NOW)["history"][0]
        self.assertEqual(row["trading_volume"], 460000)
        self.assertIn("盘后未单列",row["volume_basis"])

    def test_late_exchange_pair_outranks_an_older_stock_sum_and_remains_revisable(self):
        with TemporaryDirectory() as work:
            cache=Path(work)
            (cache/"history").mkdir()
            output=cache/"public.json"
            archive=cache/"history/rows.json"
            def row(sh,sz,basis):
                return dict(date=DAY,sh_volume=sh,sz_volume=sz,trading_volume=sh+sz,volume_basis=basis)
            fallback=row(1410,2220,"逐股汇总，含盘后固定成交，不含大宗")
            old={"history":[dict(fallback,pe_ttm=12.5)]}
            market.publish_history(cache,output,NOW,recent=old)
            official=row(1450,2380,"交易所汇总")
            market.publish(archive,{"history":[official]})
            ready=market.publish_history(cache,output,NOW.replace(minute=15))
            self.assertEqual(ready["latest"]["trading_volume"],{"date":DAY,"value":3830})
            self.assertEqual(ready["history"][-1]["pe_ttm"],12.5)
            newer=market.publish_history(cache,output,NOW.replace(minute=16),recent=old)
            self.assertEqual(newer,ready)
            corrected=row(1450,2381,"交易所汇总")
            packet=market.publish_history(cache,output,NOW.replace(minute=17),recent={"history":[corrected]})
            self.assertEqual(packet["history"][-1]["volume_basis"],"交易所汇总")
            self.assertEqual(packet["latest"]["trading_volume"]["value"],3831)

    def test_late_worker_from_before_dated_cutover_keeps_newer_public_and_private_receipts(self):
        with TemporaryDirectory() as work:
            cache=Path(work)
            output=cache/"public.json"
            current=NOW.replace(hour=17,minute=43)
            slow=current.replace(minute=9)
            older={"date":DAY,"pe_ttm":12.5}
            now={"date":current.date().isoformat(),"pe_ttm":13.1}
            market.publish_history(cache,output,current,recent={"history":[older,now]})
            files=(output,cache/"recent.json")
            before=[p.read_bytes() for p in files]
            result=market.publish_history(cache,output,slow,recent={"history":[older]})
            self.assertEqual(result["latest"]["pe_ttm"],{"date":now["date"],"value":13.1})
            self.assertEqual(before,[p.read_bytes() for p in files])
            # An impossible publication date is not evidence of a newer successful job.
            market.publish(output,dict(result,as_of="2999-12-30"))
            repaired=market.publish_history(cache,output,current,recent={"history":[older,now]})
            self.assertEqual(repaired["as_of"],now["date"])

    def test_previous_run_same_session_cannot_regress_a_later_receipt_or_drop_archive(self):
        with TemporaryDirectory() as work:
            cache=Path(work)
            output=cache/"public.json"
            later=NOW.replace(minute=31)
            def packet(at,pe):
                return {"as_of":DAY,"generated_at":at.isoformat(),
                        "history":[{"date":DAY,"pe_ttm":pe}]}
            published=market.publish_history(cache,output,later,recent=packet(later,13.5))
            market.publish(cache/"history/rows.json",{"history":[{"date":"2026-11-30","pe_ttm":12.6}]})
            slow=market.publish_history(cache,output,NOW,recent=packet(NOW,10))
            self.assertEqual(slow["latest"]["pe_ttm"],{"date":DAY,"value":13.5})
            self.assertEqual(slow["generated_at"],published["generated_at"])
            self.assertEqual(slow["history"][-2]["pe_ttm"],12.6)
            self.assertEqual(market.read_packet(cache/"recent.json"),packet(later,13.5))
            self.assertIsNone(market.receipt_time({"generated_at":str(NOW.date()),"as_of":DAY}))
            self.assertIsNone(market.receipt_time({"generated_at":NOW.isoformat(),"as_of":"2999-12-01"}))

    def test_retries_partial_disclosures_and_retains_published_receipts_on_outage(self):
        with TemporaryDirectory() as work:
            cache = Path(work)
            out = cache / "public.json"
            def first(api, params):
                if api == "margin":
                    return [{"trade_date": "20261201", "exchange_id": e, "rzye": 20} for e in market.EXCHANGES]
                return []
            first_packet = market.refresh(cache, out, cache, NOW, window=2, stock_limit=0, volume_limit=0, fetch=first)
            self.assertEqual(first_packet["latest"]["financing_balance"]["value"], 60)
            def outage(api, params):
                raise _Failure("rate_limited")
            result = market.refresh(cache, out, cache, NOW, window=2, stock_limit=0, volume_limit=0, fetch=outage)
            self.assertEqual(result["latest"], first_packet["latest"])
            self.assertEqual(json.loads(out.read_text())["history"], first_packet["history"])


if __name__ == "__main__":
    unittest.main()
