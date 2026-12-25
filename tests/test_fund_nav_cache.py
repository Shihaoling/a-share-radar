"""Late fund disclosures, duplicate protection and shared complete partitions."""
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import fcntl
import json
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import fund_nav_cache as source
import fund_valuation as valuations
import fund_valuation_sources as collector
import otc_funds
from fund_history import publish
from pipeline.funds import _Failure

NOW=datetime.fromisoformat("2026-12-18T21:17:00+08:00")
DAY="2026-12-16"
STAMP="20261216"
FOF="000123.OF"
ISSUE="501213.SH"


def row(code=FOF,day=STAMP,value=1.25,ann="20261218"):
    return dict(ts_code=code,nav_date=day,ann_date=ann,unit_nav=value,accum_nav=1.31,net_asset=8000)


class CacheChecks(TestCase):
    def test_recent_sessions_skip_weekends_and_follow_evening_release(self):
        self.assertEqual(source.recent_disclosures(NOW)[:4],["2026-12-18","2026-12-17",DAY,"2026-12-15"])
        self.assertEqual(source.recent_disclosures(NOW-timedelta(minutes=48))[0],"2026-12-17")
        self.assertEqual(source.recent_disclosures(NOW+timedelta(days=2)),source.recent_disclosures(NOW))
        first=source.recent_disclosures(NOW+timedelta(days=3))
        self.assertEqual(first[0],"2026-12-21")
        self.assertTrue(len(set(first))==len(first)<=5)
        self.assertEqual(first[-1],"2026-12-11")

    def test_combination_separates_concurrent_fund_classes_and_disclosure_day(self):
        valid=row()
        records=[valid,valid,row("000123.SH",value=1.40),row("000123.SZ",value=1.45),
                 row("000123",value=2),row("000111.OF",ann="20261219"),
                 row("000222.OF",ann="20261210"),row("000333.OF",ann="xyz"),
                 row("000444.OF",value=None)]
        value=source.combine([],records,DAY,NOW)
        data={item["ts_code"]:item for item in value["rows"]}
        self.assertEqual(set(data),{FOF,"000123.SH","000123.SZ","000444.OF"})
        self.assertEqual(data["000123.SZ"]["unit_nav"],1.45)
        self.assertIsNone(data["000444.OF"]["unit_nav"])
        with self.assertRaises(_Failure):
            source.combine([],[valid,row(day="20261218")],DAY,NOW)
        with self.assertRaises(_Failure):
            source.combine([valid],[row(value=1.91)],DAY,NOW)
        retained=source.combine([valid],[row(ann="20261217",value=1.91)],DAY,NOW)
        self.assertEqual(retained["rows"],[valid])
        amended=source.combine([row(ann="20261217")],[row(value=1.91)],DAY,NOW)
        self.assertEqual(amended["rows"][0]["unit_nav"],1.91)

    def test_terminal_page_and_failure_do_not_replace_a_valid_partition(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/("fund_nav-"+DAY)
            def fetch(api,p):
                return [row()] if p["offset"]==0 else [row(ISSUE)] if p["offset"]==1 else []
            got=source.refresh(fetch,DAY,NOW,2,tmp)
            self.assertEqual(len(got),2)
            file=path/source.PART
            saved=file.read_bytes()
            def error(api,params):
                if params["offset"]==0:
                    return [row("000111.OF")]
                raise _Failure("rate_limited",120)
            for fail in (error,lambda a,p:[row()],lambda a,p:[],lambda a,p:[row(day="20261210")]):
                with self.assertRaises(_Failure):
                    source.refresh(fail,DAY,NOW+timedelta(days=1),2,tmp)
                self.assertEqual(file.read_bytes(),saved)
            self.assertEqual(list(valuations.rows(path)),got)
            prior=[row(f"{n:06d}.OF") for n in range(221)]
            with self.assertRaises(_Failure):
                source.combine(prior,prior[:150],DAY,NOW)

    def test_conflicting_share_is_quarantined_without_losing_the_rest_of_the_day(self):
        for answer in ([], [row()], [row(ISSUE,value=1.32)], [row(ann="20261217",value=1.32)],
                       [row(day="20261217",value=1.32)], _Failure("rate_limited",120),
                       [row(value=1.32),row(value=1.32)], [row(value=1.32)]):
            with self.subTest(answer=str(answer)), TemporaryDirectory() as tmp:
                path=Path(tmp)/("fund_nav-"+DAY)
                publish(path/source.PART,source.combine([],[row()],DAY,NOW-timedelta(hours=2)))
                queries=[]
                def fetch(api,p):
                    self.assertEqual(api,"fund_nav")
                    if "offset" in p:
                        return [] if p["offset"] else [row(value=1.32),row(ISSUE)]
                    queries.append(p)
                    if isinstance(answer,_Failure):
                        raise answer
                    return answer
                got={r["ts_code"]:r for r in source.refresh(fetch,DAY,NOW,2,tmp)}
                self.assertEqual(queries,[{"ts_code":FOF,"start_date":STAMP,"end_date":STAMP,"limit":16}])
                value=json.loads((path/source.PART).read_text())
                revised=answer==[row(value=1.32)]
                self.assertEqual(got[ISSUE],row(ISSUE))
                self.assertEqual(got[FOF],row(value=1.32) if revised else row())
                self.assertEqual(value["unresolved"],[] if revised else [FOF])
                self.assertEqual(value["reconfirmed"],[FOF] if revised else [])

    def test_contradictory_same_page_rows_are_not_selected_in_source_order(self):
        def unused(*_):
            self.fail("ambiguous responses must not choose an arbitrary winner")
        for batch in ([row(),row(value=1.39)],[row(value=1.39),row(),row(value=1.39)]):
            got=source.combine([],batch+[row(ISSUE)],DAY,NOW,confirm=unused)
            self.assertEqual(got["unresolved"],[FOF])
            self.assertEqual(got["rows"],[row(ISSUE)])

    def test_legacy_end_boundary_and_busy_reader(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)/("fund_nav-"+DAY)
            publish(folder/"0000000.json",{"rows":[row(),row("555555.OF")]})
            publish(folder/"complete.json",{"rows":1})
            self.assertEqual(source.legacy(folder),[row()])
            with (folder/".fetch.lock").open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                with self.assertRaises(_Failure):
                    source.refresh(None,DAY,NOW,0,tmp)
                packet=source.combine([],[row()],DAY,NOW)
                publish(folder/source.PART,packet)
                self.assertEqual(source.refresh(None,DAY,NOW+timedelta(days=1),2,tmp),[row()])

    def test_missing_nav_recovered_and_shared_with_later_valuation_job(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            first={"code":FOF,"name":"示例 FOF","category":"FOF","fund_type":"混合型",
                   "manager":"管理人","found_date":"2020-06-01","nav":1.11,"nav_date":"2026-11-26"}
            out=root/"otc.json"
            publish(out,{"catalog_as_of":NOW.isoformat(),"funds":[first]})
            calls=[]
            def fetch(api,p):
                self.assertEqual(api,"fund_nav")
                calls.append((p["nav_date"],p["offset"]))
                if p["offset"]:
                    return []
                if p["nav_date"]==STAMP:
                    return [row(),row(ISSUE,value=1.33)]
                return [row("111111.OF",p["nav_date"],1,ann=p["nav_date"])]
            with patch.object(otc_funds,"load_token"):
                live=otc_funds.collect(out,NOW,fetch,cache=root)
            got=live["funds"][0]
            self.assertEqual((got["nav"],got["nav_date"],got["ann_date"]),(1.25,DAY,"2026-12-18"))
            old=len(calls)
            for i,day in enumerate(source.recent_disclosures(NOW)):
                source.refresh(fetch,day,NOW+timedelta(minutes=4),i,root)
            self.assertEqual(len(calls),old)
            with patch.object(collector,"load_token"), patch.object(collector,"fetch",side_effect=fetch), \
                 patch.object(collector,"target_days",return_value=sorted(source.recent_disclosures(NOW))), \
                 patch.object(collector,"shanghai_now",return_value=NOW+timedelta(hours=1,minutes=30)):
                collector.collect("nav",cache=root)
            self.assertEqual(calls[old:],[("20261218",0),("20261218",1)])
            values,*_=valuations.collect_market({FOF:first,ISSUE:{}},root,"2026-12-18")
            self.assertEqual(values[FOF][DAY],1.25)
            self.assertEqual(values[ISSUE][DAY],1.33)

    def test_late_receipt_changes_search_and_details_once_with_no_network(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            out=root/"public-otc-funds.json"
            base=dict(schema_version=1,market="O",catalog_as_of=NOW.isoformat(),
                      generated_at=NOW.isoformat(),categories={"股票型":2},
                      funds=[dict(code=FOF,name="甲",category="股票型",manager="管理人",
                                  nav=1.22,accum_nav=1.3,nav_date=DAY,found_date="2024-01-01"),
                             dict(code="000999.OF",name="乙",category="股票型",manager="管理人",
                                  found_date="2026-12-18")])
            otc_funds.publish_bundle(out,base)
            late=NOW+timedelta(hours=2)
            def put(day,records,stamp=late):
                publish(root/("fund_nav-"+day)/source.PART,
                        dict(schema_version=1,nav_date=day,checked_at=stamp.isoformat(),
                             rows=records,count=len(records)))
            put("2026-12-18",[row(FOF,"20261218",1.35),row("000999.SH","20261218",9),
                              row("000999.OF","20261218",8,ann="20261219")])
            put(DAY,[row(FOF,STAMP,1.1),row("000999.OF",STAMP,2)])
            directory=root/"public-otc-funds-preview.json"
            old=otc_funds.read(directory)["revision"]
            self.assertEqual(otc_funds.publish_disclosures(out,root,late),1)
            latest=otc_funds.read(directory)
            self.assertEqual(latest["funds"][0]["nav"],1.35)
            self.assertEqual(latest["funds"][0]["nav_date"],"2026-12-18")
            self.assertNotIn("nav",latest["funds"][1])
            self.assertNotEqual(latest["revision"],old)
            self.assertEqual(otc_funds.read(out)["generated_at"],late.isoformat())
            for part in ("search","values"):
                data=otc_funds.read(root/("public-otc-funds-"+part+".json"))
                self.assertEqual(data["revision"],latest["revision"])
            with patch.object(otc_funds,"publish_bundle") as publish_spy:
                self.assertEqual(otc_funds.publish_disclosures(out,root,late+timedelta(seconds=31)),0)
                put("2026-12-18",[row(FOF,"20261218",4)],NOW)
                self.assertEqual(otc_funds.publish_disclosures(out,root,late+timedelta(minutes=5)),0)
                publish_spy.assert_not_called()

    def test_public_nav_publish_survives_a_later_snapshot_failure(self):
        with patch.object(collector,"shanghai_now",return_value=NOW), \
                patch.object(collector,"target_days",return_value=[DAY]), \
                patch.object(source,"refresh",side_effect=[[],_Failure("transport_error")]) as request, \
                patch.object(collector,"publish_disclosures",return_value=0) as commit:
            collector.collect("nav")
            self.assertEqual(request.call_count,2)
            commit.assert_called_once_with(otc_funds.OUTPUT,collector.CACHE,NOW)

    def test_lagged_shares_keep_precise_weekdays_between_weekly_samples(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for stamp in ["20261210","20261211","20261214","20261215","20261216","20261217","20261218"]:
                day=otc_funds.dated(stamp)
                publish(root/("fund_nav-"+day)/source.PART,
                        source.combine([],[row(c,stamp,1.2,stamp)for c in (FOF,"123123.OF")],day,NOW))
            navs,*_=valuations.collect_market({FOF:{"category":"FOF"},"123123.OF":{"category":"QDII"}},root,"2026-12-18")
            self.assertEqual(len(navs[FOF]),7)
            self.assertEqual(len(navs["123123.OF"]),7)
