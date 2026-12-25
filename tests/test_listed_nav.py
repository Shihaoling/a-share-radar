"""Local synthetic checks for listed unit NAVs, dated close prices and issuer disclosure dates."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"deploy/tencent-preview")]

import cloud_research as research
import fund_valuation as valuation
from fund_history import publish, read
from pipeline.funds import build_funds_snapshot, listed_nav_view

NOW = datetime.fromisoformat("2026-12-18T21:22:00+08:00")
DAY = "2026-12-18"
OLD = "2026-12-17"
CODE = "159136.SZ"
FUND = dict(code=CODE, name="A50 ETF", manager="甲基金", price=.907, price_date=DAY, price_kind="daily_close",
            nav=.9048, nav_date=OLD, aum_cny=96283454, aum_date=OLD, total_share=10641.4074,
            premium_pct=None, index_code="930050.CSI", list_date="2025-12-25", tags=[])


class ListedNavTests(unittest.TestCase):
    def test_same_share_and_valid_calendar_only(self):
        base = dict(FUND, premium_pct=12.5)
        for invalid in ([DAY,0], [DAY,-2], [DAY,float("nan")], [DAY,True], [DAY,"1.1"],
                        ["2026-12-19",2], ["2026-11-31",3], ["2020-01-01",4], ["2026-12-16",5],
                        [OLD,6], [DAY], None, {}, [DAY,7,"accum_nav"]):
            units={CODE:invalid,"159136.SH":[DAY,9],"159136.OF":[DAY,10],"159136":[DAY,11]}
            self.assertEqual(listed_nav_view(base,units,DAY),FUND)
        self.assertEqual(base["premium_pct"],12.5)
        otc = dict(FUND,code="159136.OF")
        self.assertEqual(listed_nav_view(otc,{"159136.OF":[DAY,77]},DAY),otc)
        invalid = dict(FUND,nav_date="2026-12-19")
        self.assertIsNone(listed_nav_view(invalid,{},DAY)["nav"])

    def test_new_nav_supersedes_old_matched_premium_but_preserves_aum_date(self):
        old = dict(FUND, code="510010.SH", nav=1.758, price=1.765, price_date=OLD, premium_pct=.39818)
        projected=listed_nav_view(old,{old["code"]:[DAY,1.768]},DAY)
        self.assertEqual(projected,dict(old,nav=1.768,nav_date=DAY,premium_pct=None))
        for kind in ("intraday","estimated",None):
            result=listed_nav_view(dict(FUND, price_kind=kind),{CODE:[DAY,.9078]},DAY)
            self.assertIsNone(result["premium_pct"])
        result=listed_nav_view(dict(FUND,nav=None,nav_date=None),{CODE:[DAY,.9078]},DAY)
        self.assertEqual(result["premium_pct"],round((.907/.9078-1)*100,6))
        self.assertEqual(result["aum_date"],OLD)
        self.assertEqual(result["total_share"],FUND["total_share"])

    def test_typed_projection_preview_and_nested_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/"liquidity.json"
            self.assertFalse(research.listed_navs(DAY,path))
            path.write_bytes(b"{")
            self.assertFalse(research.listed_navs(DAY,path))
            for data in ({"items":{}},{"schema_version":2,"as_of":DAY,"listed_unit_nav":{CODE:[DAY,7]}},
                         {"schema_version":1,"as_of":OLD,"listed_unit_nav":{CODE:[DAY,8]}},
                         {"schema_version":1,"as_of":"2026-12-19","listed_unit_nav":{CODE:[DAY,9]}}):
                publish(path,data)
                self.assertFalse(research.listed_navs(DAY,path))
            publish(path,{"schema_version":1,"as_of":DAY,"items":{},"listed_unit_nav":{CODE:[DAY,.9078]}})
            dashboard={"market":[{"id":"sh000001","name":"示例指数"}],
                       "index_funds":{"sh000001":[dict(FUND)]},
                       "sectors":[{"id":"example","name":"示例行业","funds":[dict(FUND)]}]}
            before=deepcopy(dashboard)
            result=build_funds_snapshot(dashboard,NOW,listed_unit_nav=research.listed_navs(DAY,path))
            preview=research.publish_funds_preview(root/"public-funds.json",result)
            for packet in (result,preview,read(root/"public-funds-preview.json")):
                for row in (packet["funds"][0],packet["indices"][0]["funds"][0],packet["sectors"][0]["funds"][0]):
                    self.assertEqual((row["nav"],row["nav_date"],row["price_date"],row["aum_date"]),(.9078,DAY,DAY,OLD))
                    self.assertEqual(row["premium_pct"],round((.907/.9078-1)*100,6))
            self.assertEqual(before,dashboard)

    def test_published_nav_survives_independent_rebuild_or_missing_projection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"liquidity.json"
            prior=Path(tmp)/"public-funds.json"
            current=dict(FUND,nav_date=DAY,nav=.9078)
            packet=dict(schema_version=1,source="sxdata_fund_api",generated_at=NOW.isoformat(),
                        funds=[current,dict(current,code="159136.OF",nav=77)])
            publish(prior,packet)
            for data in (None, {"items":{}}, {"schema_version":1,"as_of":OLD,"listed_unit_nav":{CODE:[OLD,.9048]}}):
                if data:
                    publish(path,data)
                self.assertEqual(research.listed_navs(DAY,path,previous=prior),{CODE:[DAY,.9078]})
            publish(prior,dict(packet,generated_at="2026-12-19T00:00:00+08:00"))
            self.assertEqual(research.listed_navs(DAY,path,previous=prior),{CODE:[OLD,.9048]})
            publish(prior,dict(packet,generated_at="2026-12-17T23:00:00+08:00"))
            self.assertEqual(research.listed_navs(DAY,path,previous=prior),{CODE:[OLD,.9048]})
            publish(prior,dict(packet,funds=[FUND]))
            publish(path,{"schema_version":1,"as_of":DAY,"listed_unit_nav":{CODE:[DAY,.9078]}})
            self.assertEqual(research.listed_navs(DAY,path,previous=prior),{CODE:[DAY,.9078]})

    def test_archive_disclosure_clock_and_cold_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            assets=root/"assets"
            (assets/"stock").mkdir(parents=True)
            publish(assets/"catalog.json",{"items":[]})
            listed=root/"funds.json"
            otc=root/"otc.json"
            foreign=dict(FUND,code="513050.SH",price=.854,nav=.8797,nav_date="2026-12-10")
            stale=dict(FUND,code="510010.SH",price=1.765,price_date=OLD,nav=1.758,premium_pct=.39818)
            publish(listed,{"generated_at":NOW.isoformat(),"funds":[FUND,foreign,stale]})
            publish(otc,{"funds":[{"code":"159136.OF","name":"场外份额","nav":5.0,"nav_date":OLD}]})
            publish(root/("fund_nav-"+DAY)/"0000000.json",{"rows":[
                dict(ts_code=CODE,nav_date="20261218",ann_date="20261218",unit_nav=.9078,accum_nav=8.1),
                dict(ts_code=CODE,nav_date="20261218",ann_date="20261219",unit_nav=8.2),
                dict(ts_code=CODE,nav_date="20261218",ann_date="20261301",unit_nav=8.3),
                dict(ts_code="159136.SH",nav_date="20261218",ann_date="20261218",unit_nav=8.4),
                dict(ts_code="510010.SH",nav_date="20261218",ann_date="20261218",unit_nav=1.768),
            ]})
            publish(root/("etf_share_size-"+DAY)/"0000000.json",{"rows":[
                dict(ts_code="513050.SH",trade_date="20261218",nav_trade_date="20261217",nav=.862,close=.854),
            ]})
            out=root/"out"
            valuation.build(root,assets,out,listed,otc,today=DAY)
            units=read(out/"liquidity.json")["listed_unit_nav"]
            self.assertEqual(units,{CODE:[DAY,.9078],"513050.SH":[OLD,.862],"510010.SH":[DAY,1.768]})
            for fund in (FUND,foreign,stale):
                code=fund["code"]
                result=read(out/(code[3:6]+".json"))["items"][code]
                card=result["directory"]
                self.assertEqual(card["price_kind"],"daily_close")
                self.assertEqual([card["nav_date"],card["nav"]],units[code])
                self.assertEqual(card["aum_date"],OLD)
                if code!=CODE:
                    self.assertIsNone(card["premium_pct"])
                else:
                    self.assertEqual(card["premium_pct"],round((.907/.9078-1)*100,6))
            self.assertEqual(read(out/"136.json")["items"]["159136.OF"]["directory"]["nav"],5)
            self.assertEqual(read(listed)["funds"][0],FUND)


if __name__ == "__main__":
    unittest.main()
