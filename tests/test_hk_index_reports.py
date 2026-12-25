from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy" / "tencent-preview"))

import global_indices as g
import hk_index_reports as h

DAY = "2026-12-21"
NOW = datetime.fromisoformat(DAY+"T20:15:00+08:00")
KEY = "Hang Seng Stock Connect China AH (H) Index"
ROW = ["20261221",KEY,"HKD",2363.67,2378.89,15.22,.64,2383.32,2362.64,"28820"]


def sheet(*rows):
    data = [[],list(h.COLUMNS)+["Market Turnover (Mn)"],*rows]
    return SimpleNamespace(nrows=len(data),row_values=data.__getitem__)


def bars():
    return {DAY:{**h.parse_sheet(sheet(ROW),DAY) }}


class PublisherCloses(unittest.TestCase):
    def test_validate_report_fields_and_reject_another_currency_or_date(self):
        tab = sheet([*ROW,105000])
        self.assertEqual(h.parse_sheet(tab,DAY)["HKAH"]["amount"],28820000000)
        for pos,value in enumerate(["20261220","Hang Seng China AH Premium","USD",1,2400,99,-1,2370,2388,float("nan")]):
            row = ROW.copy()
            row[pos] = value
            self.assertFalse(h.parse_sheet(sheet(row),DAY))
        self.assertFalse(h.parse_sheet(sheet(ROW,ROW[:-1]+[31700]),DAY))

    def test_report_link_must_be_the_issuer_file_for_the_actual_trade_day(self):
        f = "/public-website/webapp/contents/en/indexes/Index_Performance_Summary_21Dec26.xls"
        data = [{"seriesCode":"hsi","reportList":[{"reportType":"ips","reportDate":[
            {"date":DAY,"url":f},{"date":"2026-12-18","url":f},{"date":"2026-12-17","url":"https://example.com"}]}]}]
        self.assertEqual(h.listing(data,DAY),{DAY:h.report_url(DAY)})
        self.assertFalse(h.listing(data,"2026-12-18"))

    def test_timestamp_is_the_price_index_and_final_session_only(self):
        q = dict(indexCode="01043.00",indexName=KEY,indexType="PI",valueSource="DDOC",
                 indexValue="2378.89",previousClose="2363.67",indexTime=DAY+" 16:08:26")
        bar = bars()[DAY]["HKAH"]
        lookup = lambda **over: h.quote_time({"code":"0","data":[{"subIndexes":[{**q,**over}]}]},DAY,bar)
        self.assertEqual(lookup(),DAY+"T16:08:26+08:00")
        for key,value in [("indexValue","2379"),("indexCode","0"),("indexType","TRI"),("previousClose",2345),
                          ("indexTime",DAY+" 15:59:59"),("indexTime","2026-12-18 16:08:26")]:
            self.assertIsNone(lookup(**{key:value}))

    def test_no_stamp_no_synthetic_tick_and_day_changes_never_carry_over(self):
        cache = bars()
        ticks = {"HKAH":dict(date=DAY,provider="sina",points=[[DAY+"T16:00:00+08:00",2375.38]])}
        prior = {"HKAH":{"history":[dict(date="2026-12-18",close=2363.67,complete=True)]}}
        main,tape = h.with_report(prior,ticks,cache,NOW)
        self.assertEqual(tape,ticks)
        self.assertEqual(main["HKAH"]["history"][-1]["close"],2378.89)
        self.assertTrue(g.needs_refresh("HKAH",NOW,main["HKAH"]))
        cache[DAY]["HKAH"]["stamp"] = DAY+"T16:08:26+08:00"
        main,tape = h.with_report(main,ticks,cache,NOW)
        self.assertEqual(tape["HKAH"]["official_quote"]["price"],2378.89)
        self.assertNotIn("official_quote",ticks["HKAH"])
        self.assertEqual((main,tape),h.with_report(main,tape,cache,NOW))
        self.assertEqual((prior,ticks),h.with_report(prior,ticks,cache,NOW.replace(hour=15)))
        prior["HKAH"]["history"][0]["close"] = 2300
        self.assertEqual((prior,ticks),h.with_report(prior,ticks,cache,NOW))

    def test_primary_late_receipt_supersedes_fallback_and_disagreement_removes_official_tick(self):
        cache = bars()
        cache[DAY]["HKAH"]["stamp"] = DAY+"T16:08:26+08:00"
        ticks = {"HKAH":dict(date=DAY,points=[[DAY+"T16:00:00+08:00",2375.38]])}
        fallback,tape = h.with_report({},ticks,cache,NOW)
        primary = dict(date=DAY,close=2378.89,complete=True,change_pct=.64391)
        fresh = g.merge(fallback,{"HKAH":{DAY:primary}})
        main,tape = h.with_report(fresh,tape,cache,NOW)
        self.assertEqual(main["HKAH"]["history"][-1]["change_pct"],.64391)
        self.assertEqual(main["HKAH"]["provider"],"stock_api")
        self.assertFalse(g.needs_refresh("HKAH",NOW,main["HKAH"]))
        corrected = g.merge(main,{"HKAH":{DAY:{**primary,"close":2401}}})
        main,after = h.with_report(corrected,tape,cache,NOW)
        self.assertEqual(main,corrected)
        self.assertEqual(after,ticks)

    def test_archived_supplement_only_fills_gaps(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            h.publish(root/h.CACHE,bars())
            days,sources = {DAY:dict(close=2378.89,amount=28820123000)},{}
            h.append_history(root,"HKAH",days,sources)
            self.assertEqual(days[DAY]["amount"],28820123000)
            self.assertEqual(days[DAY]["high"],2383.32)
            self.assertNotIn("open",days[DAY])
            self.assertEqual(sources,{"hsi_report":DAY})
            rejected = {DAY:dict(close=2377)}
            h.append_history(root,"HKAH",rejected,{})
            self.assertEqual(rejected,{DAY:dict(close=2377)})
