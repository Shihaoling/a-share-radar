import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))

import market_reading
from market_compass import close_checks, global_closes, released_indicators, release_reading, style_comparison
from market_fundamentals import sessions
from market_signal_disclosures import disclosure_signals
from market_signal_metrics import metric_signals, trailing_change


class CompassTests(unittest.TestCase):
    at = datetime.fromisoformat("2026-12-12T11:00:00+08:00")

    def test_five_sessions_at_weekend_keep_monday_but_never_publish_fake_market_summary(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "quote-output"
            out.mkdir()
            (root / "news").mkdir()
            current = {"trade_date": "2026-12-12", "status":"ready", "summary":"空行情",
                       "seen_news":[], "active_moves":[], "last_slot":"",
                       "recent_close":{"trade_date":"2026-12-11","summary":"上次真实收盘"}}
            path = out / "market-reading.json"
            path.write_text(json.dumps(current))
            (root / "news/announcements.json").write_text(json.dumps({"2026-12-07":{"rows":[
                {"date":"2026-12-07","title":"首次回购股份","code":"600000.SH"}]}}))
            with patch.multiple(market_reading, STATE=root, SOURCE=root/"data.json"), \
                 patch.object(market_reading, "shanghai_now", return_value=self.at), \
                 patch.object(market_reading, "eligible_news") as news, patch.object(market_reading, "ask") as ask:
                market_reading.main()
                news.assert_not_called()
                ask.assert_not_called()
            row = json.loads(path.read_text())
            self.assertNotIn("summary", row)
            self.assertEqual(row["signals"][0]["counts"]["回购"], 1)
            self.assertEqual(row["status"], "closed")
            self.assertEqual(row["recent_close"]["summary"], "上次真实收盘")

    def test_same_day_facts_and_leverage_use_independent_observation_dates(self):
        history = [{"date":"2026-12-10","stock_count":100,"pb_count":90,"pb":1.9,"below_book_count":9,
                    "financing_balance":25,"market_cap":1000,"float_market_cap":800,"exchanges":["SSE","SZSE","BSE"]},
                   {"date":"2026-12-11","float_market_cap":900}]
        finance, book = metric_signals({"history":history}, {}, self.at.date())
        self.assertEqual((finance["float_date"],finance["float_pct"],finance["ratio_pct"]),("2026-12-10",3.125,2.5))
        self.assertEqual(book["below_book_pct"],10)
        checks = close_checks({"date":"2026-12-11","sse_change_pct":-0.4,"rising_sectors":20,"sector_count":31},
                              [{"id":"turnover", "date":"2026-12-10", "advancing_pct":23}])
        self.assertIn("行业走势分化", checks[0])

    def test_consecutive_median_excludes_today_and_mixed_basis(self):
        rows = [{"date":d,"amount":10, "basis":"交易所"} for d in sessions(date(2026,12,11), 21)]
        rows[-1]["amount"] = 15
        self.assertEqual(trailing_change(rows,"amount","basis")["vs_median_pct"],50)
        rows[0]["basis"] = "逐股"
        self.assertFalse(trailing_change(rows,"amount","basis"))
        rows[0] = {**rows[1], "date":"2026-08-11"}
        self.assertFalse(trailing_change(rows,"amount","basis"))

    def test_macro_levels_are_dated_once_and_local_estimates_need_a_basis(self):
        at=datetime.fromisoformat("2026-12-12T08:00:00+08:00")
        def event(stamp,value):
            return {"indicator":"cn_cpi","at":stamp,
                    "release_data":{"metrics":[{"label":"同比","unit":"%","value":value}]},
                    "release_levels":[{"label":"CPI 参考指数","unit":"点","value":105.8}]}
        rows = released_indicators({"events":[event("2026-12-10T20:00:00+08:00",0.4),
                                              event("2026-12-10T13:00:00Z",0.7),
                                              event("2026-12-12T01:00:00Z",99)]},at)
        self.assertEqual(rows[0]["text"],"同比 0.7%")
        self.assertEqual(rows[0]["basis"],"")
        self.assertEqual(rows[0]["at"],"2026-12-10T21:00:00+08:00")
        metric={"label":"制造业 PMI","value":49.4,"unit":"%"}
        self.assertEqual(release_reading("cn_pmi",[metric],[metric])[0].count("49.4"),1)
        self.assertEqual(release_reading("us_fed_rate",[{"label":"目标区间上限","value":4.5,"unit":"%"}],[]),("",""))
        self.assertEqual(release_reading("us_cpi",[None,{},dict(metric,value=float("inf"))],[]),("",""))

    def test_only_real_closes_and_known_releases(self):
        at = datetime.fromisoformat("2026-12-11T15:01:00+08:00")
        global_data = {"global_indices":{"SPX":{"history":[
            {"date":d,"change_pct":1,"complete":True} for d in ["2026-12-10","2026-12-11"]]}}}
        self.assertEqual(global_closes(global_data,at)["date"],"2026-12-10")
        event = {"indicator":"cn_cpi","release_data":{"metrics":[{"label":"同比","value":0.5,"unit":"%"}]}}
        data = {"events":[{**event,"at":d+"T17:00:00+08:00"} for d in ("2026-12-10","2026-12-11")]}
        self.assertIn("12-10",released_indicators(data, at)[0]["at"])
        data = {"bars":{k:{"2026-11-27":{"complete":True,"close":100},
                            "2026-12-11":{"complete":True,"close":v}}
                          for k, v in (("sh000300",101),("sh000905",97))}}
        self.assertEqual(style_comparison(data, at)["spread_pp"],4)
        data["bars"]["sh000905"]["2026-12-11"]["complete"] = False
        self.assertIsNone(style_comparison(data, at))

    def test_shareholder_groups_are_not_double_counted_and_unmatched_positions_are_not_sales(self):
        base = {"group":"social","code":"600000.SH","holder":"全国社保基金一零一组合",
                "table":"shareholders","disclosed_on":"2026-10-29","shares":100}
        latest = [base, {**base,"table":"tradable"}]
        past = [{**base,"shares":60},{**base,"shares":60,"table":"tradable"},{**base,"code":"600001.SH"}]
        packet = {"periods":[{"period":"2026-09-30","rows":latest},{"period":"2026-06-30","rows":past}]}
        r = disclosure_signals({},packet,{},date(2026,12,7),self.at.date())[3]
        self.assertEqual((r["increased"],r["decreased"],r["added_shares"]), (1,0,40))
        latest.append({**base,"shares":55})
        r = disclosure_signals({},packet,{},date(2026,12,7),self.at.date())[3]
        self.assertNotIn("increased",r)


if __name__ == "__main__":
    unittest.main()
