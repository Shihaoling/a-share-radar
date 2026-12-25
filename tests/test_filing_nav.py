"""The regulator's exact-class, late NAV fallback must fail closed."""
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cycle_history
import filing_nav as filing
import money_market_disclosures as cash
import otc_funds as otc

NOW = datetime.fromisoformat("2026-12-21T22:51:00+08:00")
KNOWN = dict(code="110022.OF", name="示例消费股票", category="股票型", found_date="2011-08-01",
             nav_date="2026-12-18", nav=3.073, accum_nav=3.073, ann_date="2026-12-18")
BASE = dict(code="110022", shortName="示例消费股票A", valuationDate="2026-12-18",
            shareNetValue="3.0730", totalNetValue="3.073")
NEW = dict(BASE, valuationDate="2026-12-21", shareNetValue="3.069", totalNetValue="3.069")


def response(*rows):
    return dict(aaData=list(rows),iTotalDisplayRecords=len(rows))


class TestLateNAV(unittest.TestCase):
    def test_exact_reproduction_required_and_umbrella_ignored(self):
        result = filing.certified(KNOWN, response(dict(NEW,shareNetValue="",shortName="示例消费股票"),NEW,BASE),NOW.date())
        self.assertEqual(result,dict(nav_date="2026-12-21",nav=3.069,accum_nav=3.069,ann_date=None,nav_source="csrc_eid"))
        for pair in [
            dict(shareNetValue=""),dict(shareNetValue="NaN"),dict(totalNetValue="-"),
            dict(code="110023"),dict(valuationDate="2026-12-22"),dict(shortName="示例消费股票C"),
            dict(shareNetValue="3.069%"),dict(gainPer="1.2041"),dict(valuationDate="2026-12-18"),
        ]:
            self.assertIsNone(filing.certified(KNOWN,response(BASE,dict(NEW,**pair)),NOW.date()),pair)
        for errors in [dict(success=False),dict(iTotalDisplayRecords=22),dict(aaData=[])]:
            self.assertIsNone(filing.certified(KNOWN,dict(response(BASE,NEW),**errors),NOW.date()))
        self.assertIsNone(filing.certified(KNOWN,response(BASE,NEW,dict(NEW,shareNetValue="3.06")),NOW.date()))
        for invalid in [dict(name="",code="110022.SH"),dict(ann_date=None,nav_source="csrc_eid"),
                       dict(category="货币型"),dict(nav_date="2026-12-11"),
                       dict(nav=0.3073),dict(accum_nav=3.0731),dict(found_date="2026-12-19")]:
            self.assertIsNone(filing.certified(dict(KNOWN,**invalid),response(BASE,NEW),NOW.date()),invalid)

    def listed_setup(self,root):
        import fund_nav_cache as cache
        usage=root/"request-usage"
        code="510300.SH"
        fund=dict(code=code,name="华泰柏瑞沪深300ETF",found_date="2012-05-04",
                  list_date="2012-05-28",price_kind="daily_close",price_date="2026-12-21",
                  price=4.065,nav_date="2026-12-18",nav=4.0694)
        otc.publish(usage/"public-funds.json",dict(schema_version=1,generated_at=NOW.isoformat(),funds=[fund]))
        otc.publish(usage/"public-otc-funds.json",dict(funds=[KNOWN]))
        previous=dict(ts_code=code,nav_date="20261218",ann_date="20261218",unit_nav=4.0694,accum_nav=1.836)
        current=dict(ts_code="110022.OF",nav_date="20261221",ann_date="20261221",unit_nav=3.069,accum_nav=3.069)
        for day,row in (("2026-12-18",previous),("2026-12-21",current)):
            otc.publish(root/"fund-valuations/cache"/("fund_nav-"+day)/cache.PART,
                        dict(schema_version=1,nav_date=day,checked_at=NOW.isoformat(),
                             count=1,rows=[row],unresolved=[]))
        old=dict(code="510300",shortName=fund["name"],valuationDate="2026-12-18",
                 shareNetValue="4.0694",totalNetValue="1.8360")
        new=dict(old,valuationDate="2026-12-21",shareNetValue="4.0663",totalNetValue="1.8348")
        return fund,old,new

    def test_listed_filing_matches_both_previous_values_and_primary_takes_precedence(self):
        with TemporaryDirectory() as tmp, patch.object(filing,"shanghai_now",return_value=NOW):
            root=Path(tmp)
            fund,old,new=self.listed_setup(root)
            code=fund["code"]
            with patch.object(filing,"fetch",return_value=response(old,new)) as request:
                filing.collect_listed(root)
                filing.collect_listed(root)
                request.assert_called_once_with("2026-12-18",0,"510300",through="2026-12-21")
            p=cycle_history.packet("fund",code,state=root)
            self.assertEqual(p["sources"]["eid_nav"],"2026-12-21")
            self.assertEqual(p["rows"][0][p["fields"].index("unit_nav")],4.0663)
            catalog={code:fund}
            navs={code:{"2026-12-18":4.0694}}
            self.assertEqual(filing.apply_listed(root,catalog,navs,"2026-12-21"),{code})
            self.assertEqual(navs[code]["2026-12-21"],4.0663)
            navs[code]["2026-12-21"]=4.0664
            self.assertEqual(filing.apply_listed(root,catalog,navs,"2026-12-21"),set())
            self.assertEqual(navs[code]["2026-12-21"],4.0664)
            self.assertNotIn("nav_source",fund)
            self.assertFalse(filing.apply_listed(root,catalog,{},"2026-12-20"))

    def test_listed_exact_class_and_constant_currency_are_required(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            _,old,new=self.listed_setup(root)
            f,=filing.listed_selection(root,NOW)
            self.assertFalse(filing.before(f,NOW.date()))
            for bad in (dict(price_kind="intraday"),dict(price_date="2026-12-18"),
                        dict(tags=[{"type":"cash"}]),dict(list_date="2026-12-21"),dict(code="510300.OF")):
                self.assertFalse(filing.before(dict(f,**bad),NOW.date(),listed=True))
            for pair in ((dict(old,totalNetValue="1.837"),new),(old,dict(new,totalNetValue="")),
                         (old,dict(new,valuationDate="2026-12-19")),(old,dict(new,shortName="不同份额"))):
                self.assertIsNone(filing.certified(f,response(*pair),NOW.date(),listed=True))
            otc.publish(root/"request-usage/public-otc-funds.json",dict(funds=[dict(KNOWN,code="510300.OF")]))
            self.assertFalse(filing.listed_selection(root,NOW))

    def test_no_listed_probes_during_regular_session(self):
        with TemporaryDirectory() as tmp,patch.object(filing,"fetch") as request:
            root=Path(tmp)
            self.listed_setup(root)
            for hour in (9,11,15,17,21):
                with patch.object(filing,"shanghai_now",return_value=NOW.replace(hour=hour)):
                    filing.collect_listed(root)
            request.assert_not_called()

    def test_public_query_requires_one_code_and_a_short_date_range(self):
        for args in [("2026-12-18",0,""),("2026-12-09",0,"110022"),("2026-12-18",20,"110022"),
                     ("2026-12-18",0,"110022.OF"),("2026-12-18",0,"110022,110023")]:
            with self.assertRaises(ValueError):
                cash.fetch(*args,through="2026-12-21")

    def test_controlled_merge_series_and_primary_precedence(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            output=root/"request-usage/public-otc-funds.json"
            packet=dict(schema_version=1, market="O", generated_at="2026-12-21T21:17:00+08:00",
                        catalog_as_of=NOW.isoformat(), categories={"股票型":1},funds=[dict(KNOWN,manager="示例")])
            otc.publish_bundle(output,packet)
            with patch.object(filing,"selection",return_value=[KNOWN]),\
                    patch.object(filing,"shanghai_now",return_value=NOW),\
                    patch.object(filing,"fetch",return_value=response(NEW,BASE)) as fetch:
                filing.collect(root)
                filing.collect(root)
                fetch.assert_called_once_with("2026-12-18",0,"110022",through="2026-12-21")
            record=otc.read(output)
            row=record["funds"][0]
            self.assertEqual(row["nav_source"],"csrc_eid")
            self.assertIsNone(row["ann_date"])
            search=otc.read(output.with_name("public-otc-funds-search.json"))
            self.assertEqual(search["filing_codes"],["110022.OF"])
            self.assertEqual(otc.read(output.with_name("public-otc-funds-values.json"))["revision"],search["revision"])
            with patch.object(filing,"shanghai_now",return_value=NOW):
                data=cycle_history.packet("fund","110022.OF",state=root)
                self.assertEqual(data["sources"]["eid_nav"],"2026-12-21")
                self.assertEqual(data["rows"][0][data["fields"].index("unit_nav")],3.069)
                days={"2026-12-21":{"unit_nav":3.0699}}
                sources={}
                filing.append_verified(root,"110022.OF",days,sources)
                self.assertEqual(days,{"2026-12-21":{"unit_nav":3.0699}})
                self.assertFalse(sources)
            otc.apply_nav({row["code"]:row},[dict(ts_code="110022.OF",nav_date="20261221",
                          unit_nav=3.0691,accum_nav=3.0691,ann_date="20261221")],"2026-12-21","2026-12-21")
            self.assertNotIn("nav_source",row)
            self.assertEqual(row["nav"],3.0691)
            self.assertEqual(row["ann_date"],"2026-12-21")

    def test_no_blocking_network_when_primary_has_published_or_during_live_sessions(self):
        with TemporaryDirectory() as temp, patch.object(filing,"fetch") as fetch:
            with patch.object(filing,"shanghai_now",return_value=NOW.replace(hour=14)):
                filing.collect(Path(temp))
            with patch.object(filing,"shanghai_now",return_value=NOW):
                filing.collect(Path(temp))
            fetch.assert_not_called()
            self.assertFalse(filing.before(dict(KNOWN,nav_date="2026-12-21"),NOW.date()))
