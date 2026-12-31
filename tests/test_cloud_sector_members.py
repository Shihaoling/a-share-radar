"""Offline checks for exact-code lists, dated publications and the shared SXData gate."""
from contextlib import closing, nullcontext
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

if sys.platform == "win32":
    raise unittest.SkipTest("The directory worker uses POSIX file locks")

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "deploy/tencent-preview"), *sys.path]):
    import sector_directory as directory
from pipeline import stock_api

DAY = "2026-11-19"
PRIOR = "2026-11-18"
NOW = datetime.fromisoformat(DAY + "T14:30:00+08:00")
INDEX = "980017.SZ"
SW = "801010.SI"
TOTAL = "700051R.TI"
PRICE = "700051.TI"
CONCEPTS = [str(885100 + i) + ".TI" for i in range(10)]


class ConstituentsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.public = self.root / "public"
        self.public.mkdir()
        directory.publish(self.public / "sector-catalog.json", {"items": [{"code": INDEX, "name": "国证芯片"}]})
        catalog = json.loads((ROOT / "web/data/ths-sector-catalog.json").read_text())
        actual = {item["code"]: item for item in catalog["items"]}
        ths = [dict(actual[code], member_count=2) for code in (TOTAL, PRICE)]
        ths.extend({"code": code, "name": "概念" + str(i), "kind": "N"} for i, code in enumerate(CONCEPTS))
        directory.publish(self.public / "ths-sector-catalog.json", {"items": ths,
                          "sw_items": [{"code": SW, "kind": "L1", "name": "农林牧渔"}]})
        self.store = directory.Directory(self.public, self.root)

    def test_seeds_load_generated_snapshots_one_sector_at_a_time(self):
        stock = dict(ts_code="600001.SH", name='中证 "示例"', weight_pct=0, prices=[{"v": 123}]*32)
        thin = {k: stock[k] for k in ("ts_code","name","weight_pct")}
        for field, indent in (("constituents", 2), ("stocks", None)):
            rows = [dict(id=key, membership_as_of=DAY, membership_count=1, membership_complete=True,
                         history=[{"event": "a"}, {"event": "b"}], **{field: [stock]}) for key in (SW,INDEX)]
            source = dict(market=[{"code": "上证", "text": '],"news":'}], sectors=rows,
                          news=[{"sectors": [{"id": PRICE}]}], archived_sectors=[{"id": TOTAL}])
            path = self.public / ("dashboard.json" if indent else "view.json")
            path.write_text(json.dumps(source, ensure_ascii=False, indent=indent,
                                       separators=None if indent else (",", ":")))
            with patch.object(directory, "mapping", side_effect=AssertionError("loaded whole snapshot")):
                parts = directory.snapshot_members(path, field)
            self.assertEqual(parts, [(key, [thin], DAY, 1, field=="constituents") for key in (SW,INDEX)])

    def test_seeds_handle_nested_names_alternative_layouts_and_partial_views(self):
        path = self.public / "view.json"
        real = {"id": SW, "membership_as_of": DAY, "membership_count": 1, "membership_complete": True,
                "stocks": [{"ts_code": "600001.SH", "weight_pct": 3.25}]}
        obj = {"market": [{"sectors": [{"id": PRICE}]}], "sectors": [real], "news": []}
        for text in (json.dumps(obj, separators=(",", ":")), json.dumps(obj, indent=4),
                     json.dumps({"sectors": [real]})):
            path.write_text(text)
            self.assertEqual(directory.snapshot_members(path,"stocks"),
                             [(SW, [dict(ts_code="600001.SH", name=None, weight_pct=3.25)], DAY, 1, False)])
        self.store.seed_partial(self.public, self.root)
        result = directory.mapping(self.store.members / (SW + ".json"))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["members"][0]["weight_pct"], 3.25)

    def test_corrupt_fallback_does_not_partially_publish_or_disable_live_directory(self):
        item = {"id": INDEX, "membership_as_of": DAY, "membership_count": 1, "membership_complete": True,
                "constituents": [{"ts_code": "600001.SH"}]}
        path = self.public / "dashboard.json"
        fixture = json.dumps(dict(market=[], sectors=[item,item], news=[]), indent=2)
        for bad in (fixture[:-5], fixture.replace('"id": "' + INDEX + '"', '"id": INVALID', 1), ""):
            path.write_text(bad)
            with patch.object(sys, "stdout", new_callable=io.StringIO) as capture:
                self.store.seed_partial(self.public, self.root)
            self.assertIn("sector_seed_skipped", capture.getvalue())
            self.assertFalse((self.store.members / (INDEX+".json")).exists())
        path.write_text(fixture)
        self.store.seed_partial(self.public, self.root)
        self.assertEqual(directory.mapping(self.store.members / (INDEX+".json"))["status"], "ready")

    def test_ths_timeout_does_not_block_other_feeds_or_a_fresh_reader(self):
        stamp=NOW.timestamp()
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE jobs SET due=?",(stamp+600,))
            db.execute("UPDATE jobs SET due=?,requested=? WHERE code=?",(stamp,stamp-180,PRICE))
            db.execute("UPDATE jobs SET due=? WHERE code=?",(stamp,INDEX))
            self.assertEqual(self.store.scheduling(db,stamp)["code"],PRICE)
            self.assertEqual(self.store.scheduling(db,stamp,{"ths_member"})["code"],INDEX)
            self.assertIsNone(self.store.scheduling(db,stamp,{"ths_member","index_weight"}))
            db.execute("UPDATE jobs SET requested=? WHERE code=?",(stamp-1,PRICE))
            self.assertEqual(self.store.scheduling(db,stamp,{"ths_member"})["code"],PRICE)
            db.execute("UPDATE jobs SET due=? WHERE code=?",(stamp+60,PRICE))
            self.assertEqual(self.store.scheduling(db,stamp,{"ths_member"})["code"],INDEX)

    def test_first_batch_can_resume_without_a_recent_success(self):
        now=datetime.fromisoformat("2027-01-01T00:02:06+08:00")
        delay=self.store.history_delay
        job={"code":TOTAL,"requested":0}
        hint=self.root/"relay/night-history-turn.json"
        directory.publish(hint,{"at":now.timestamp()})
        with patch.object(directory,"read_gate",return_value={}):
            self.assertEqual(delay(job,now),3)
            self.assertFalse(delay(job,now+timedelta(seconds=34)))
            self.assertFalse(delay(dict(job,requested=1),now))
            self.assertFalse(delay(dict(job,code="@daily"),now))
            hint.unlink()
            self.assertFalse(delay(job,now))

    def test_reserved_minute_only_for_recent_batch_and_never_for_requested_jobs(self):
        now=datetime.fromisoformat("2026-12-21T20:26:53+08:00")
        job={"code":"885959.TI","requested":0}
        marker=self.store.minute_window
        directory.publish(marker,{"pending_at":(now-timedelta(seconds=58)).timestamp()})
        delay=self.store.history_delay
        self.assertEqual(delay(job,now),3)
        self.assertEqual(delay(job,now.replace(second=56)),1)
        self.assertEqual(delay(job,now.replace(second=57)),0)
        self.assertEqual(delay(job,now+timedelta(minutes=2)),0)
        self.assertEqual(delay({**job,"requested":now.timestamp()},now),0)
        self.assertEqual(delay({**job,"code":"@hot"},now),0)
        directory.publish(marker,{"pending_at":(now+timedelta(minutes=2)).timestamp()})
        self.assertEqual(delay(job,now),0)

    def test_yield_extra_seconds_only_during_an_active_successful_archive(self):
        now = NOW.replace(hour=23,minute=2,second=36)
        job = {"code": TOTAL, "requested":0}
        delay = self.store.history_delay
        event = {"worker":"cycle_collect","outcome":"ok","started_at":now.timestamp()-6}
        recent = [event]
        with patch.object(directory, "read_gate", return_value={"usage":{"recent":recent}}):
            self.assertEqual(delay(job, now),3)
            self.assertEqual(delay(dict(job, requested=1), now),0)
            self.assertEqual(delay(job, now.replace(second=41)),0)
            recent.append(dict(event, outcome="transport_error"))
            self.assertEqual(delay(job, now),0)
            recent.append(dict(event, outcome="in_flight", started_at=now.timestamp()+5))
            self.assertEqual(delay(job, now),0)
            self.assertEqual(delay(job, now.replace(second=46)),1)
            self.assertEqual(delay(job, now.replace(second=47)),0)

    def test_only_unattended_members_yield_in_verified_overnight_slots(self):
        now = NOW.replace(hour=23,minute=2,second=7)
        task = {"code": TOTAL, "requested":0}
        delay = self.store.history_delay
        with patch.object(directory, "read_gate") as gate:
            gate.return_value={}
            self.assertEqual(delay(task,now),0)
            row={"started_at":now.timestamp()-60,"outcome":"ok","worker":"cycle_collect"}
            gate.return_value={"usage":{"recent":[row,{"worker":"asset_research"}]}}
            self.assertEqual(delay(task,now),3)
            self.assertEqual(delay(task,now.replace(second=27)),1)
            self.assertEqual(delay(task,now.replace(second=28)),0)
            self.assertEqual(delay(task,now+timedelta(minutes=1)),0)
            self.assertEqual(delay({**task,"requested":1},now),0)
            self.assertEqual(delay({**task,"code":"@hot"},now),0)
            row["outcome"]="in_flight"
            self.assertEqual(delay(task,now),3)
            row["outcome"]="transport_error"
            self.assertEqual(delay(task,now),0)
            row.update(outcome="ok",started_at=now.timestamp()+7)
            self.assertEqual(delay(task,now),0)
            t=now.replace(hour=20,minute=10)
            row.update(started_at=t.timestamp())
            self.assertEqual(delay(task,t),0)
            gate.side_effect=ValueError()
            self.assertEqual(delay(task,now),0)
        slot=now.replace(hour=19,minute=22)
        self.assertEqual(delay(task,slot),4)
        self.assertEqual(delay({**task,"requested":1},slot),0)
        self.assertEqual(delay({**task,"code":"@daily"},slot),0)

    def test_only_background_work_yields_to_fresh_history_queue(self):
        now = NOW.replace(hour=17, second=32)
        task = {"code": TOTAL, "requested":0}
        self.assertEqual(self.store.history_delay(task, now), 0)
        directory.publish(self.store.history_status, {"updated_at":now.isoformat(), "target":{"api":"daily"}})
        self.assertEqual(self.store.history_delay(task, now), 15)
        self.assertEqual(self.store.history_delay({**task,"requested":now.timestamp()}, now), 0)
        self.assertEqual(self.store.history_delay({**task,"code":"@hot"}, now), 0)
        self.assertEqual(self.store.history_delay(task, now.replace(second=47)), 0)
        self.assertEqual(self.store.history_delay(task, now + timedelta(minutes=3)), 0)
        now = now.replace(year=2026,month=12,day=13,hour=12,minute=25,second=18)
        directory.publish(self.store.history_status, {"updated_at":now.isoformat(), "target":{"api":"daily"},
             "coverage":{"trading_amount":430,"float_market_cap":431},"expected_sessions":728,"outcome":"received"})
        self.assertEqual(self.store.history_delay(task,now),4)
        self.assertEqual(self.store.history_delay(task,now.replace(second=58)),0)
        self.assertEqual(self.store.history_delay({**task,"requested":now.timestamp()},now),0)
        self.assertEqual(self.store.history_delay({**task,"code":"@daily"},now),0)

    def test_yield_only_for_deferred_weekend_index_in_the_same_minute(self):
        now = datetime.fromisoformat("2026-12-20T15:57:34+08:00")
        marker=self.store.history_status.with_name("index-yield.json")
        job={"code":"885959.TI","requested":0}
        self.assertEqual(self.store.history_delay(job,now),0)
        directory.publish(marker,{"minute":now.isoformat(timespec="minutes")})
        self.assertEqual(self.store.history_delay(job,now),4)
        self.assertEqual(self.store.history_delay(job,now.replace(second=43)),1)
        self.assertEqual(self.store.history_delay(job,now.replace(second=44)),0)
        self.assertEqual(self.store.history_delay(job,now+timedelta(minutes=5)),0)
        self.assertEqual(self.store.history_delay({**job,"requested":now.timestamp()},now),0)
        self.assertEqual(self.store.history_delay({**job,"code":"@hot"},now),0)
        weekday=now+timedelta(days=1)
        directory.publish(marker,{"minute":weekday.isoformat(timespec="minutes")})
        self.assertEqual(self.store.history_delay(job,weekday),0)

    def job(self, code):
        with closing(self.store.connect()) as db:
            return dict(db.execute("SELECT * FROM jobs WHERE code=?", (code,)).fetchone())

    def apply(self, code, rows, day=DAY, now=NOW):
        job = self.job(code)
        with closing(self.store.connect()) as db, db:
            self.store.apply(db, job, rows, day, now)

    def publication(self, name):
        return json.loads((self.store.out / (name + ".json")).read_bytes())

    def constituents(self, code):
        return self.publication("sector-members/" + code)

    def heat(self, stamp=NOW, codes=CONCEPTS):
        return [dict(ts_code=c, rank=i, trade_date=stamp.strftime("%Y%m%d"), rank_time=stamp.isoformat(),
                     data_type="概念板块", hot=1000 - i, pct_change=-0.5, current_price=0 if i==1 else 1300 + i)
                for i, c in enumerate(codes, 1)]

    def test_true_total_return_identifier_in_queue_and_pending_http_response(self):
        self.assertIn(TOTAL, self.store.known)
        self.assertEqual(directory.api_for(TOTAL), "ths_member")
        self.assertTrue(self.store.demand(TOTAL, NOW))
        self.assertFalse(self.store.demand("700051R.SZ", NOW))
        self.assertEqual(self.store.params(TOTAL, 0, DAY, NOW)["ts_code"], TOTAL)
        # Capture the request handler without creating a server socket or worker thread.
        handlers = []
        def server(_path, handler):
            handlers.append(handler)
            return nullcontext(Mock())
        with patch.dict(os.environ, RUNTIME_DIRECTORY=str(self.root)), patch.object(directory, "UnixStreamServer", server), \
             patch.object(directory.os, "chmod"), patch.object(directory.threading, "Thread"), \
             patch.object(self.store, "work", side_effect=SystemExit), self.assertRaises(SystemExit):
            directory.serve(self.store, "fixture")
        request = Mock(path="/data/sector-members/" + TOTAL + ".json", wfile=io.BytesIO())
        handlers[0].do_GET(request)
        request.send_response.assert_called_once_with(202)
        self.assertEqual(json.loads(request.wfile.getvalue())["code"], TOTAL)

    def test_latest_complete_single_heat_snapshot_filters_future_other_universes_and_zero_prices(self):
        first = self.heat(NOW - timedelta(minutes=8))
        next_incomplete = self.heat(NOW - timedelta(minutes=1))[:9]
        mixed = [*first, *next_incomplete, dict(self.heat(NOW - timedelta(minutes=1))[-1], data_type="行业板块"),
                 *self.heat(NOW + timedelta(minutes=15))]
        self.assertTrue(self.store.finish_special("@hot", mixed, DAY, NOW))
        public = self.publication("sector-hot")
        self.assertEqual([row["code"] for row in public["items"]], CONCEPTS)
        self.assertEqual([row["rank"] for row in public["items"]], list(range(1, 11)))
        self.assertEqual(public["rank_time"], first[0]["rank_time"])
        self.assertNotIn("price", public["items"][0])
        self.assertEqual(public["items"][0]["change_pct"], -0.5)
        self.assertFalse(self.store.finish_special("@hot", self.heat(NOW - timedelta(hours=1)), DAY, NOW))
        self.assertEqual(self.publication("sector-hot"), public)

    def test_daily_reference_excludes_mismatched_dates_merges_late_coverage_and_moves_day_cleanly(self):
        def row(code, day, close):
            return {"ts_code": code, "trade_date": day.replace("-", ""), "close": close, "pct_change": 1}
        one, two = CONCEPTS[:2]
        self.assertTrue(self.store.finish_special("@daily",
            [row(one, PRIOR, 101), row(two, DAY, 202), row(PRICE, PRIOR, 0)], PRIOR, NOW))
        self.assertEqual(set(self.publication("sector-reference")["quotes"]), {one})
        self.assertTrue(self.store.finish_special("@daily", [row(two, PRIOR, 150)], PRIOR, NOW))
        self.assertEqual(set(self.publication("sector-reference")["quotes"]), {one, two})
        self.assertTrue(self.store.finish_special("@daily", [row(two, DAY, 200)], DAY, NOW))
        new = self.publication("sector-reference")
        self.assertEqual(new["quotes"], {two: {"quote_date": DAY, "price": 200, "change_pct": 1}})
        self.assertFalse(self.store.finish_special("@daily", [row(one, PRIOR, 102)], PRIOR, NOW))
        self.assertEqual(self.publication("sector-reference"), new)

    def test_worker_revisits_same_day_when_reference_arrivals_are_late(self):
        first, late = CONCEPTS[:2]

        def row(code, price):
            return {"ts_code": code, "trade_date": PRIOR, "close": price, "pct_change": 1}

        self.store.finish_special("@daily", [row(first, 110)], PRIOR, NOW)
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE jobs SET due=? WHERE code!='@daily'", (NOW.timestamp() + 7200,))
        with patch.object(directory, "local_request", return_value=[row(late, 210)]) as request, \
             patch.object(directory, "previous_trading_day", return_value=NOW.date() - timedelta(days=1)), \
             patch.object(directory, "shanghai_now", return_value=NOW), patch("builtins.print"):
            self.store.work("fixture", NOW)
        self.assertEqual(request.call_args.args[1:3], ("ths_daily", {"trade_date": "20261118"}))
        self.assertEqual(set(self.publication("sector-reference")["quotes"]), {first, late})

    def test_conflicting_daily_references_are_isolated_and_a_later_clean_receipt_can_repair(self):
        one,two,three=CONCEPTS[:3]
        def row(code,price,change=1,day=PRIOR):
            return dict(ts_code=code,trade_date=day,close=price,pct_change=change)
        self.assertTrue(self.store.finish_special("@daily",[row(one,100)],PRIOR,NOW))
        rows=[row(one,101),row(one,103),row(one,101),
              row(two,50,1),row(two,50,2),row(two,50,2),
              row(three,10,None),row(three,10.0,0),row(three,10,9,day=DAY)]
        for sample in (rows,reversed(rows)):
            self.assertTrue(self.store.finish_special("@daily",sample,PRIOR,NOW))
            quotes=self.publication("sector-reference")["quotes"]
            self.assertEqual(set(quotes),{one,three})
            self.assertEqual((quotes[one]["price"],quotes[three]["change_pct"]),(100,0))
        saved=self.publication("sector-reference")
        later=NOW+timedelta(hours=1)
        self.assertFalse(self.store.finish_special("@daily",rows[:6],PRIOR,later))
        self.assertTrue(self.store.finish_special("@daily",[row(three,10,None)],PRIOR,later))
        self.assertEqual(self.publication("sector-reference"),saved)
        self.assertTrue(self.store.finish_special("@daily",[row(one,102),row(two,50,2)],PRIOR,later))
        quotes=self.publication("sector-reference")["quotes"]
        self.assertEqual((quotes[one]["price"],quotes[two]["change_pct"],quotes[three]["change_pct"]),(102,2,0))

    def test_index_weight_pagination_survives_restart_selects_only_latest_exact_board(self):
        def weight(board, stock, day, pct):
            return dict(index_code=board, con_code=stock, trade_date=day.replace("-", ""), weight=pct)
        with patch.object(directory, "SIZE", 2):
            self.apply(INDEX, [weight(INDEX, "600001.SH", DAY, 45), weight(INDEX, "600008.SH", PRIOR, 100)])
            self.assertFalse((self.store.members / (INDEX + ".json")).exists())
            self.store = directory.Directory(self.public, self.root)
            cursor = self.job(INDEX)["cursor"]
            self.assertEqual(self.store.params(INDEX, cursor, DAY, NOW)["offset"], 2)
            self.apply(INDEX, [weight("000685.SH", "600005.SH", DAY, 100), weight(INDEX,"600002.SH", DAY, 55)])
            self.apply(INDEX, [])
        table = self.constituents(INDEX)
        self.assertEqual((table["code"], table["method"], table["as_of"], table["status"]),
                         (INDEX, "index_weight", DAY, "ready"))
        self.assertEqual({r["code"]: r["weight_pct"] for r in table["members"]},
                         {"600001.SH":45, "600002.SH":55})

    def test_ths_constituents_exclude_other_codes_and_preserve_name_without_inventing_weights(self):
        def member(board, stock, name):
            return {"ts_code":board, "con_code":stock, "con_name":name, "trade_date":DAY}
        with patch.object(directory, "SIZE", 2):
            self.apply(TOTAL, [member(TOTAL,"600001.SH","样本一"),member(PRICE,"600002.SH","价格指数公司")])
            self.apply(TOTAL, [member(TOTAL,"000001.SZ","样本二")])
        table=self.constituents(TOTAL)
        self.assertEqual((table["code"],table["method"],table["status"]), (TOTAL,"ths_member","ready"))
        self.assertEqual({row["name"] for row in table["members"]},{"样本一","样本二"})
        self.assertTrue(all(row["weight_pct"] is None for row in table["members"]))
        self.assertFalse((self.store.members / (PRICE + ".json")).exists())

    def test_sw_hierarchy_pagination_applies_board_effective_dates_and_current_membership(self):
        def member(code, stock, **attrs):
            return dict(l1_code=code,ts_code=stock,name=stock,is_new="Y",**attrs)
        with patch.object(directory, "SIZE", 3):
            self.apply(SW, [member(SW,"600001.SH",in_date="20200101"),member("801020.SI","600002.SH"),
                            member(SW,"600003.SH",out_date="20261119")])
            self.apply(SW, [member(SW,"600004.SH",in_date="20261125"),member(SW,"600005.SH",out_date=None)])
        items=self.constituents(SW)
        self.assertEqual(items["method"],"index_member_all")
        self.assertEqual({r["code"] for r in items["members"]},{"600001.SH","600005.SH"})

    def test_incomplete_equal_length_result_and_repeated_pages_preserve_ready_reference(self):
        def weight(stock, pct):
            return dict(index_code=INDEX, con_code=stock, trade_date=DAY, weight=pct)
        old=[weight("600001.SH",60),weight("000001.SZ",40)]
        self.apply(INDEX, old)
        ready=self.constituents(INDEX)
        self.assertEqual(ready["status"],"ready")
        self.apply(INDEX,[weight("600001.SH",25),weight("600003.SH",None)])
        self.assertEqual(self.constituents(INDEX), ready)
        with patch.object(directory, "SIZE", 2):
            self.apply(INDEX, old)
            self.apply(INDEX, list(reversed(old)))
        self.assertEqual(self.job(INDEX)["cursor"],0)
        self.assertEqual(self.constituents(INDEX), ready)

    def test_demand_preempts_background_without_bypassing_endpoint_cooldown(self):
        now=NOW.timestamp()
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE jobs SET due=? WHERE code LIKE '@%'", (now+7200,))
        self.store.demand(PRICE,NOW)
        with patch.object(directory,"local_request",side_effect=directory._Failure("rate_limited",97,deferred=True)) as call, \
             patch.object(directory,"gate_state",return_value=(97,0,"rate_limited")):
            self.store.work("fixture",NOW)
        self.assertEqual(call.call_args.args[1:3],("ths_member",{"ts_code":PRICE,"offset":0,"limit":directory.SIZE,"trade_date":"20261119"}))
        self.assertEqual(self.job(PRICE)["failures"],0)
        self.assertGreaterEqual(self.job(CONCEPTS[-1])["due"],now+97)
        self.store.demand(CONCEPTS[0],NOW)
        with closing(self.store.connect()) as db:
            self.assertIn(self.store.scheduling(db,now)["code"],[SW, INDEX])

    def make_due(self, codes, now=NOW):
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE jobs SET due=?", (now.timestamp()+8*86400,))
            db.executemany("UPDATE jobs SET due=0 WHERE code=?", ((code,) for code in codes))

    def fetch(self, rows, now=NOW):
        with patch.object(directory, "local_request", return_value=rows) as request, \
             patch.object(directory, "shanghai_now", return_value=now), patch("builtins.print"):
            self.store.work("fixture", now)
        return request.call_args.args if request.called else None

    def test_backoff_tracks_identical_singly_checked_rosters_and_prioritises_real_requests(self):
        self.make_due([PRICE])
        self.fetch([])
        hour = timedelta(hours=1)
        self.fetch([], NOW+hour)
        self.assertEqual(self.job(PRICE)["due"], (NOW+3*hour).timestamp())
        self.store.demand(PRICE,NOW+hour,interactive=False)
        self.assertEqual(self.job(PRICE)["due"], (NOW+3*hour).timestamp())
        self.store.demand(PRICE,NOW+hour)
        self.assertEqual(self.job(PRICE)["due"], (NOW+2*hour).timestamp())
        self.fetch([self.ths_row(PRICE,"600001.SH")],NOW+2*hour)
        self.assertEqual(self.job(PRICE)["due"], (NOW+3*hour).timestamp())
        self.assertEqual(self.constituents(PRICE)["status"],"partial")
        self.fetch([self.ths_row(PRICE,"600001.SH"),self.ths_row(PRICE,"600003.SH")],NOW+3*hour)
        self.assertEqual(self.constituents(PRICE)["status"],"ready")
        with closing(self.store.connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM partial_receipts").fetchone()[0],0)

    def test_no_progress_backoff_is_bounded_and_does_not_override_external_failure(self):
        self.make_due([PRICE])
        weekend=NOW.replace(year=2026,month=12,day=13)
        with closing(self.store.connect()) as db, db:
            for expected in [1,2,4,8,12,12]:
                delay=self.store.partial_delay(db,PRICE,"missing_members",2,[{"code":"600001.SH"}],weekend)
                self.assertEqual(delay,3600*expected)
            self.assertEqual(self.store.partial_delay(db,PRICE,"missing_members",3,[{"code":"600001.SH"}],weekend),3600)
            self.store.partial_delay(db,PRICE,"missing_members",3,[{"code":"600001.SH"}],weekend)
            db.execute("UPDATE jobs SET failures=1,attempted=?,due=?,reason='rate_limited' WHERE code=?",
                       (weekend.timestamp(),weekend.timestamp()+8000,PRICE))
        self.store.demand(PRICE,weekend)
        self.assertEqual(self.job(PRICE)["due"],weekend.timestamp()+8000)

    def test_columnless_empty_membership_only_defers_the_single_board(self):
        self.make_due([PRICE])
        gate = self.root / "gate.json"
        body = io.BytesIO(b'{"code":0,"data":{"fields":[],"items":[]}}')
        body.headers = {}
        body.geturl = lambda: stock_api.ENDPOINT
        opener = Mock()
        opener.open.return_value = body
        with patch.dict(os.environ, RADAR_SERVICE_GATE_FILE=str(gate), PRIMARY_DATA_TOKEN="ac"*28, clear=True), \
             patch.object(stock_api.urllib.request, "build_opener", return_value=opener), \
             patch.object(directory, "shanghai_now", return_value=NOW):
            self.store.work("fixture", NOW)
        self.assertEqual(opener.open.call_count, 1)
        membership = self.constituents(PRICE)
        self.assertEqual((membership["reason"], membership["members"]), ("no_rows", []))
        job = self.job(PRICE)
        self.assertEqual((job["failures"], job["due"]), (0, NOW.timestamp() + directory.PARTIAL_RETRY_SECONDS))
        usage = json.loads(gate.read_bytes())
        self.assertEqual(usage["usage"]["apis"]["ths_member"]["outcomes"], {"ok":1})
        self.assertNotIn("ths_member", usage.get("apis", {}))

    def test_columnless_or_malformed_nonempty_payloads_still_fail_validation(self):
        for api, data in [("rt_k", {"fields":[], "items":[]}), ("ths_member", {"fields":None, "items":[]}),
                          ("ths_member", {"fields":[], "items":[[]]}), ("ths_member", {"fields":[], "items":None}),
                          ("ths_member", {"fields":["ts_code"], "items":[]})]:
            with self.subTest(api=api, data=data), self.assertRaises(stock_api._Failure) as failure:
                stock_api._rows({"code":0, "data":data}, api)
            self.assertEqual(failure.exception.code, "invalid_payload")

    @staticmethod
    def ths_row(code, stock):
        return {"ts_code": code, "con_code": stock, "con_name": "测试样本", "trade_date": DAY}

    def test_dated_ths_receipt_does_not_splice_dates_or_accept_missing_stamps(self):
        self.assertIn("trade_date", directory.FIELDS["ths_member"].split(","))
        fresh = [self.ths_row(PRICE, key) for key in ("600001.SH", "600002.SH")]
        self.make_due([PRICE])
        params = self.fetch(fresh)[2]
        self.assertEqual(params["trade_date"], DAY.replace("-", ""))
        good = self.constituents(PRICE)
        self.assertEqual((good["as_of"], good["status"]), (DAY, "ready"))
        for stamp in (PRIOR, None, "20261120", "unknown"):
            with self.subTest(stamp=stamp):
                wrong = dict(self.ths_row(PRICE, "600005.SH"), trade_date=stamp)
                self.apply(PRICE, [fresh[0], fresh[1], wrong])
                self.assertEqual(self.job(PRICE)["reason"], "invalid_rows")
                self.assertEqual(self.constituents(PRICE), good)

    def test_weekend_uses_friday_and_new_session_drops_inflight_undated_or_older_pages(self):
        friday = NOW + timedelta(days=1)
        saturday = friday + timedelta(days=1)
        monday = saturday + timedelta(days=2)
        fresh = [self.ths_row(PRICE, key) for key in ("600001.SH", "600002.SH")]
        for stamp in ("", DAY):
            with self.subTest(stamp=stamp):
                self.make_due([PRICE], saturday)
                with closing(self.store.connect()) as db, db:
                    db.execute("INSERT OR REPLACE INTO parts VALUES(?,?,?,?,?)", (PRICE,stamp,"600003.SH","旧样本",None))
                    db.execute("UPDATE jobs SET cursor=2500,day=? WHERE code=?", (DAY,PRICE))
                args = self.fetch([dict(row, trade_date="20261120") for row in fresh], saturday)[2]
                self.assertEqual((args["offset"],args["trade_date"]), (0,"20261120"))
                self.assertEqual(len(self.constituents(PRICE)["members"]),2)
        self.make_due([PRICE], monday)
        self.assertEqual(self.fetch([], monday)[2]["trade_date"],"20261123")
        self.assertEqual(self.constituents(PRICE)["as_of"],"2026-11-20")

    def test_only_complete_single_session_accepted_in_dated_batch(self):
        self.make_due([PRICE, TOTAL])
        rows = [dict(self.ths_row(board, code), trade_date="20261119") for board in (PRICE, TOTAL)
                for code in ("600001.SH","600002.SH")]
        rows[0]["trade_date"] = PRIOR
        args = self.fetch(rows)[2]
        self.assertEqual(args["trade_date"],"20261119")
        self.assertEqual(self.job(PRICE)["single_only"],1)
        self.assertFalse((self.store.members/(PRICE+".json")).exists())
        self.assertEqual(self.constituents(TOTAL)["as_of"],DAY)

    def test_bulk_ths_exact_groups_omit_unrelated_and_retry_only_missing_or_dirty_codes_singly(self):
        missing, dirty, valid = TOTAL, CONCEPTS[0], PRICE
        self.make_due([missing, dirty, valid])
        args = self.fetch([self.ths_row(valid, "600001.SH"), self.ths_row(valid, "600002.SH"),
                           self.ths_row(dirty, "600003.SH"), self.ths_row(dirty, "invalid"),
                           self.ths_row(CONCEPTS[-1], "000001.SZ")])
        self.assertEqual(args[1], "ths_member")
        self.assertEqual(set(args[2]["ts_code"].split(",")), {missing, dirty, valid})
        self.assertEqual({x["code"] for x in self.constituents(valid)["members"]}, {"600001.SH","600002.SH"})
        self.assertFalse((self.store.members/(CONCEPTS[-1]+".json")).exists())
        for code in (missing, dirty):
            self.assertFalse((self.store.members/(code+".json")).exists())
            self.assertEqual(self.job(code)["single_only"], 1)
        self.store = directory.Directory(self.public, self.root)
        first = self.fetch([], NOW + timedelta(seconds=60))[2]["ts_code"]
        second = self.fetch([], NOW + timedelta(seconds=120))[2]["ts_code"]
        self.assertEqual({first, second}, {missing, dirty})
        for code in (first, second):
            payload = self.constituents(code)
            self.assertEqual((payload["status"],payload["reason"],payload["members"]), ("partial","no_rows",[]))
            self.assertTrue(payload["checked_at"])
            self.assertEqual(self.job(code)["single_only"], 0)
        due = NOW + timedelta(seconds=directory.PARTIAL_RETRY_SECONDS+120)
        self.assertIsNone(self.fetch([], NOW + timedelta(minutes=5)))
        self.assertEqual(set(self.fetch([], due)[2]["ts_code"].split(",")), {first,second})

    def test_bulk_weight_publishes_latest_per_code_and_recovers_short_weights_singly(self):
        second = "000685.SH"
        path = self.public / "sector-catalog.json"
        items=json.loads(path.read_bytes())["items"]
        directory.publish(path, {"items":[*items,{"code":second,"name":"指数二"}]})
        self.store = directory.Directory(self.public,self.root)
        self.make_due([INDEX, second])
        def row(board, stock, day, weight):
            return {"index_code":board,"con_code":stock,"trade_date":day,"weight":weight}
        raw = [row(INDEX,"600001.SH",PRIOR,100),row(INDEX,"600002.SH",DAY,100),
               row(second,"000001.SZ",DAY,9),row("399284.SZ","000009.SZ",DAY,100)]
        args = self.fetch(raw)
        self.assertEqual(args[1], "index_weight")
        self.assertEqual(set(args[2]["index_code"].split(",")),{INDEX,second})
        self.assertEqual([m["code"] for m in self.constituents(INDEX)["members"]],["600002.SH"])
        self.assertFalse((self.store.members/(second+".json")).exists())
        single = self.fetch([raw[2]], NOW+timedelta(seconds=60))
        self.assertEqual(single[2]["index_code"],second)
        self.assertEqual(self.constituents(second)["reason"],"partial_weights")
        self.assertEqual(self.constituents(second)["members"][0]["weight_pct"],9)

    def test_full_batch_restarts_at_single_offset_zero_then_resumes_per_board_cursor(self):
        self.make_due([PRICE,TOTAL])
        with patch.object(directory, "SIZE", 2):
            self.fetch([self.ths_row(PRICE,"600001.SH"),self.ths_row(TOTAL,"600002.SH")])
            self.assertEqual(self.job(PRICE)["cursor"],0)
            self.assertFalse((self.store.members/(PRICE+".json")).exists())
            self.store.demand(PRICE,NOW)
            first = self.fetch([self.ths_row(PRICE,"600001.SH"),self.ths_row(PRICE,"600003.SH")], NOW+timedelta(seconds=60))
            self.assertEqual((first[2]["ts_code"],first[2]["offset"]),(PRICE,0))
            self.store = directory.Directory(self.public,self.root)
            next_page = self.fetch([],NOW+timedelta(seconds=120))
            self.assertEqual((next_page[2]["ts_code"],next_page[2]["offset"]),(PRICE,2))
        self.assertEqual({x["code"] for x in self.constituents(PRICE)["members"]},{"600001.SH","600003.SH"})
        self.assertEqual(self.job(TOTAL)["single_only"],1)

    def test_unattributed_rows_or_batch_transport_failure_leave_all_jobs_for_independent_recheck(self):
        self.make_due([PRICE,TOTAL])
        self.fetch([self.ths_row(PRICE,"600001.SH"), {"con_code":"600002.SH"}])
        self.assertEqual([self.job(code)["single_only"] for code in (PRICE,TOTAL)],[1,1])
        with closing(self.store.connect()) as db, db:
            db.execute("UPDATE jobs SET single_only=0")
        with patch.object(directory, "local_request", side_effect=directory._Failure("invalid_payload")), \
             patch.object(directory, "gate_state",return_value=(0,0,"")):
            self.store.work("fixture",NOW)
        for code in (PRICE,TOTAL):
            job=self.job(code)
            self.assertEqual(job["single_only"],1)
            self.assertGreater(job["due"],NOW.timestamp())
            self.assertEqual(job["failures"],1)

    def test_small_dated_lists_share_one_read_but_never_exceed_the_row_budget(self):
        self.make_due(CONCEPTS)
        self.store.known[CONCEPTS[2]]["member_count"] = directory.BATCH_MEMBER_BUDGET + 1
        for code in CONCEPTS:
            self.store.known[code].setdefault("member_count", 40)
        rows = [self.ths_row(k, "600001.SH") for k in CONCEPTS]
        args = self.fetch(rows)[2]
        self.assertEqual(len(args["ts_code"].split(",")), 8)
        self.assertNotIn(CONCEPTS[2], args["ts_code"])
        self.assertEqual(args["trade_date"], "20261119")
        self.assertEqual(self.job(CONCEPTS[0])["single_only"], 1)
        self.assertEqual(self.job(CONCEPTS[2])["single_only"], 0)
        self.assertEqual(directory.BATCH_CODES, 4)

    def test_dated_success_reopens_before_next_market_not_on_the_weekend(self):
        friday = NOW + timedelta(days=1)
        monday = friday + timedelta(days=3)
        rows = [dict(self.ths_row(PRICE,key), trade_date="20261120") for key in ("600001.SH","600002.SH")]
        self.apply(PRICE,rows,"2026-11-20",friday)
        due = self.job(PRICE)["due"]
        self.assertEqual(due, directory.member_slot(PRICE,monday.date(),NOW.tzinfo))
        self.assertGreaterEqual(due,monday.replace(hour=3,minute=15).timestamp())
        self.assertLess(due,monday.replace(hour=6,minute=15).timestamp())
        self.assertNotEqual(due,directory.member_slot(TOTAL,monday.date(),NOW.tzinfo))

    def test_only_undated_successful_legacy_schedules_move_to_the_morning(self):
        now = NOW.replace(hour=3,minute=1)
        stamp = now.replace(hour=19).timestamp()
        pending, fresh, deferred, failed, wanted, page = CONCEPTS[:6]
        with closing(self.store.connect()) as db, db:
            for code in (pending, fresh, deferred, failed, wanted, page):
                directory.publish(self.store.members/(code+".json"),dict(code=code,status="ready",as_of=DAY if code==fresh else None))
                db.execute("UPDATE jobs SET due=?,attempted=?,reason='ready' WHERE code=?", (stamp,stamp-86400,code))
            db.execute("UPDATE jobs SET due=due+60 WHERE code=?",(deferred,))
            db.execute("UPDATE jobs SET failures=1,reason='timeout' WHERE code=?",(failed,))
            db.execute("UPDATE jobs SET requested=? WHERE code=?",(now.timestamp(),wanted))
            db.execute("UPDATE jobs SET cursor=2500 WHERE code=?",(page,))
        with closing(self.store.connect()) as db:
            self.store.queue_undated(db, NOW)
            self.assertEqual(self.job(pending)["due"],stamp)
            self.store.queue_undated(db,now)
            self.store.queue_undated(db,now)
        self.assertEqual(self.job(pending)["due"], directory.member_slot(pending,now.date(),now.tzinfo))
        self.assertEqual(self.job(deferred)["due"],stamp+60)
        for code in (fresh,failed,wanted,page):
            self.assertEqual(self.job(code)["due"],stamp)

    def test_background_batch_limits_demand_isolation_and_retry_with_shared_budget(self):
        from pipeline import data_service

        self.make_due(CONCEPTS)
        self.store.demand(CONCEPTS[-1],NOW)
        self.assertEqual(self.fetch([self.ths_row(CONCEPTS[-1],"600001.SH")])[2]["ts_code"], CONCEPTS[-1])
        now = NOW + timedelta(seconds=60)
        with closing(self.store.connect()) as db:
            job=self.store.scheduling(db,now.timestamp())
            batch=self.store.background_batch(db,job,now.timestamp())
        self.assertEqual(len(batch), directory.DATED_BATCH_CODES)
        gate=self.root/"rate-gate.json"
        directory.publish(gate, {"request_window":[now.timestamp()-20]*100})
        with patch.dict(os.environ, RADAR_SERVICE_GATE_FILE=str(gate), PRIMARY_DATA_TOKEN="ac"*28, clear=True), \
             patch.object(data_service.time,"time",return_value=now.timestamp()), patch.object(directory,"_Client") as client:
            self.store.work("fixture", now)
        client.assert_not_called()
        for item in batch:
            self.assertGreaterEqual(self.job(item["code"])["due"],now.timestamp()+40)
            self.assertEqual(self.job(item["code"])["failures"],0)
            self.assertFalse((self.store.members/(item["code"]+".json")).exists())

    def test_held_partial_or_complete_members_survive_empty_individual_checks(self):
        self.apply(PRICE,[self.ths_row(PRICE,"600001.SH")])
        partial=self.constituents(PRICE)
        self.assertEqual(partial["reason"],"missing_members")
        self.apply(PRICE,[])
        retained=self.constituents(PRICE)
        self.assertEqual(retained["members"],partial["members"])
        self.assertEqual(retained["reason"],"previous_members")
        self.apply(PRICE,[self.ths_row(PRICE,"600001.SH"),self.ths_row(PRICE,"600002.SH")])
        complete=self.constituents(PRICE)
        self.assertEqual(complete["status"],"ready")
        self.apply(PRICE,[])
        self.assertEqual(self.constituents(PRICE),complete)

    def test_real_shared_budget_exhaustion_rejects_the_101st_request(self):
        from pipeline import data_service

        gate = self.root / "shared-gate.json"
        stamp = NOW.timestamp()
        directory.publish(gate, {"request_window": [stamp - 50 + i / 4 for i in range(100)]})
        with patch.dict(os.environ, RADAR_SERVICE_GATE_FILE=str(gate), PRIMARY_DATA_TOKEN="ac"*28, clear=True), \
             patch.object(data_service.time, "time", return_value=stamp), patch.object(directory, "_Client") as client:
            with self.assertRaises(directory._Failure) as caught:
                directory.local_request("fixture", "ths_member", {"ts_code": PRICE}, True)
            self.assertEqual(caught.exception.code, "local_rate_limit")
            self.assertEqual(caught.exception.retry_seconds, 10)
            self.assertTrue(caught.exception.deferred)
            client.assert_not_called()
        self.assertEqual(len(json.loads(gate.read_text())["request_window"]), 100)

    def test_shared_gate_fails_closed_before_client_creation_on_cooldown_or_busy_slot(self):
        with patch.dict(os.environ, RADAR_SERVICE_GATE_FILE=str(self.root / "gate.json")), \
             patch.object(directory,"_Client") as client:
            for state, reason in [((91,0,"host_rate_limited"),"host_rate_limited"),((0,5,""),"relay_busy")]:
                with self.subTest(state=state), patch.object(directory,"gate_state",return_value=state):
                    with self.assertRaises(directory._Failure) as caught:
                        directory.local_request("fixture","index_weight",{},True)
                    self.assertEqual(caught.exception.code,reason)
                    self.assertTrue(caught.exception.deferred)
            client.assert_not_called()
