"""The homepage can only embed dated and validated public snapshots."""
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import sqlite3
from market_opening import market_opening, official_closes, published_facts, settled_session
from request_usage import publish_opening, opening_parts


def close(day, value):
    return dict(date=day, provider="stock_api", close=value, complete=True, extra="</template> &")


class OpeningTests(TestCase):
    now = datetime.fromisoformat("2026-12-11T14:25:00+08:00")

    def test_embedded_chart_retains_only_allowed_sources_of_real_display_minutes(self):
        day = "2026-12-11"
        first,second,missing = [day+"T10:"+m for m in ("43","44","57")]
        self.feeds["minute-recovery"] = {
            "trade_date":day,"source":"sxdata_minute_recovery",
            "series":{"sh000001":[[first+":00+08:00",3500],[second+":00+08:00",3501]]},
            "supplement_sources":{"sh000001":{first:"tencent",second:"private",missing:"tencent"},
                                  "sz399001":{first:"tencent"}}}
        packet=market_opening(self.feeds,self.now)
        self.assertEqual(packet["recovery"]["supplement_sources"],{"sh000001":{first:"tencent"}})
        self.feeds["minute-recovery"]["supplement_sources"]={"sh000001":[]}
        self.assertNotIn("supplement_sources",market_opening(self.feeds,self.now)["recovery"])

    def setUp(self):
        self.live = dict(id="sh000001", name="</template>", quote_date="2026-12-11",
                         quote_timestamp="2026-12-11T14:24:55+08:00", price=9,
                         provider="stock_api", timestamp_quality="source_reported",
                         high=float("nan"), debug="private")
        self.bars = {f"2026-12-{n:02d}": close(f"2026-12-{n:02d}", n) for n in range(7,13)}
        self.feeds = {
            "live-quotes":{"trade_date":"2026-12-11","collector":{"session":"afternoon"},
                           "market":[self.live,dict(self.live,id="external")]},
            "daily-market":{"bars":{"sh000001":self.bars}},
        }

    def test_only_permitted_values_and_no_future_or_partial_close(self):
        self.bars["2026-12-09"]["complete"] = False
        self.bars["2026-12-08"]["provider"] = "external"
        result = market_opening(self.feeds,self.now)
        self.assertEqual(list(result["bars"]["sh000001"]), ["2026-12-07","2026-12-10"])
        self.assertEqual([r["name"] for r in result["market"]], ["上证指数"])
        self.assertEqual(result["market"][0]["price"],9)
        self.assertEqual(result["session"],"afternoon")
        self.assertNotRegex(json.dumps(result, allow_nan=False), r"[<>&]|private|external")
        after = market_opening(self.feeds,self.now.replace(hour=16))
        self.assertEqual(list(after["bars"]["sh000001"]), ["2026-12-10","2026-12-11"])

    def test_reject_untrusted_quote_and_mismatched_times(self):
        for bad in [dict(provider="another"),dict(quote_timestamp="2026-12-11T14:50:00+08:00"),
                    dict(quote_date="2026-12-10"),dict(timestamp_quality="page_observed"),
                    dict(price=True),dict(price=-1),dict(quote_timestamp="2026-12-11T14:24:55")]:
            with self.subTest(bad=bad):
                feeds = {"live-quotes":{"market":[dict(self.live, **bad)]}}
                with self.assertRaises(ValueError):
                    market_opening(feeds,self.now)

    def test_one_series_with_recorded_and_recovered_slots_kept_separate(self):
        day = "2026-12-10"
        value = [day+"T14:45:00+08:00",10]
        late = ["2026-12-11T14:35:00+08:00",9]
        self.feeds["minute-recovery"] = {
            "source":"sxdata_minute_recovery","trade_date":"2026-12-11",
            "series":{"sh000001":[value,late]},
            "previous_session":{"trade_date":day, "series":{"sh000001":[value+["private"]],"other":[value]},
                                "recovered":{"sh000001":[[day+"T14:46:00+08:00",11]]}},
        }
        self.feeds["market-fundamentals"] = {"history":[
            dict(date="2026-12-09", sh_volume=3,sz_volume=4,trading_volume=7),
            dict(date=day,sh_volume=2,sz_volume=3,trading_volume=9),
            dict(date="2026-12-11",sh_volume=2,sz_volume=2,trading_volume=4),
        ]}
        result = market_opening(self.feeds,self.now)
        self.assertEqual(result["recovery"]["series"],{})
        prev = result["recovery"]["previous_session"]
        self.assertEqual(prev["series"], {"sh000001":[value]})
        self.assertEqual(prev["recovered"]["sh000001"][0][1],11)
        self.assertEqual(result["volume"]["date"],"2026-12-09")

    def test_streaming_frames_preserve_each_value_once_and_change_revision_with_cards(self):
        raw = market_opening(self.feeds, self.now)
        raw["quick"] = {"date":"2026-12-11","metrics":{"pe_ttm":["2026-12-11",14.7]},
                        "closes":[["399986.SZ","中证银行",8000,1.2]],"details":{"pe_ttm":[3500]}}
        raw["cards"] = {"marketReading":{"trade_date":"2026-12-11","status":"closed"}}
        core,extra = opening_parts(raw)
        self.assertNotIn("cards",core)
        self.assertNotIn("closes",core["quick"])
        self.assertNotIn("metrics",extra["quick"])
        self.assertNotIn("market",extra)
        self.assertEqual(core["revision"],extra["revision"])
        self.assertEqual(core["quick"]|extra["quick"],raw["quick"])
        self.assertEqual(extra["cards"],raw["cards"])
        self.assertNotEqual(opening_parts(dict(raw,cards={}))[0]["revision"],core["revision"])
        self.assertEqual(opening_parts(raw)[0],core)

    def test_snapshot_rebuilt_on_date_rollover_or_file_change(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "quote-output"
            source.mkdir()
            for key,value in self.feeds.items():
                (source/(key+".json")).write_text(json.dumps(value))
            with patch("request_usage.shanghai_now",return_value=self.now):
                version=publish_opening(root)
                dest = root/"request-usage/public-market-opening.json"
                previous=dest.stat().st_ino
                self.assertEqual(publish_opening(root,version),version)
                self.assertEqual(previous,dest.stat().st_ino)
                self.assertNotRegex(dest.read_text(),r"[<>&]|private")
                self.live["price"]=19
                (source/"live-quotes.json").write_text(json.dumps(self.feeds["live-quotes"]))
                updated=publish_opening(root,version)
                self.assertNotEqual(updated,version)
                self.assertEqual(json.loads(dest.read_bytes())["market"][0]["price"],19)
            with patch("request_usage.shanghai_now",return_value=self.now.replace(day=12)):
                self.assertNotEqual(publish_opening(root,updated),updated)
                data = json.loads(dest.read_bytes())
                self.assertEqual(data["day"],"2026-12-12")
                self.assertNotIn("session",data)
                self.assertEqual(data["market"][0]["quote_date"],"2026-12-11")

    def test_optional_cards_are_public_dated_and_escaped_for_ssi(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            source=root/"quote-output"
            source.mkdir()
            when=self.now
            label="</template> & <script> <!--# include virtual='/' -->"
            reading=dict(source="minimax_market_reading",schema_version=1,trade_date="2026-12-11",
                         model="private",status="closed",seen_news="private",close_facts=dict(date="2026-12-11",
                         text=label,usage={"tokens":300}))
            calendar=dict(source="official_economic_calendar",schema_version=1,schedule_day="2026-12-11",
                          updated_at=when.isoformat(),model="private",events=[],indicators={},analysis={})
            weekend=dict(source="weekend_market_brief",schema_version=1,week_start="2026-11-30",week_end="2026-12-04",
                         market_through="2026-12-04",next_trade_day="2026-12-07",
                         generated_at="2026-12-05T08:00:00+08:00",sections={})
            for key,data in {**self.feeds,"market-reading":reading,"economic-calendar":calendar,"weekend-brief":weekend}.items():
                (source/(key+".json")).write_text(json.dumps(data))
            dest=root/"request-usage/public-market-opening.json"
            with patch("request_usage.shanghai_now",return_value=when):
                previous=publish_opening(root)
                self.assertLessEqual(len(dest.read_bytes()),96000)
                self.assertNotRegex(dest.read_text(),r"[<>&]|private|tokens")
                packet=json.loads(dest.read_bytes())
                self.assertEqual(set(packet["cards"]),{"marketReading","economicCalendar"})
                primary=dest.with_name("public-market-core.json")
                extra=dest.with_name("public-market-extra.json")
                self.assertNotRegex(extra.read_text(),r"[<>&]|private|tokens")
                self.assertEqual(json.loads(extra.read_text())["cards"],packet["cards"])
                self.assertEqual(json.loads(primary.read_text())["revision"],json.loads(extra.read_text())["revision"])
                # A missing optional file is recreated even without another feed update.
                extra.unlink()
                publish_opening(root,previous)
                self.assertTrue(extra.is_file())
                self.assertEqual(packet["cards"]["marketReading"]["close_facts"]["text"],label)
                self.assertEqual(packet["cards"]["economicCalendar"]["month"],"2026-12")
                self.assertEqual(packet["issued_at"],self.live["quote_timestamp"])
                (source/"economic-calendar.json").write_text('{"not-a-publication":')
                reading["close_facts"]["text"]="0"*15000
                (source/"market-reading.json").write_text(json.dumps(reading))
                self.assertNotEqual(publish_opening(root,previous),previous)
                refreshed=json.loads(dest.read_bytes())
                self.assertNotIn("cards",refreshed)
                self.assertEqual(refreshed["market"],packet["market"])

    def test_intraday_issues_do_not_refresh_an_old_quote(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            source=root/"quote-output"
            source.mkdir()
            for key,value in self.feeds.items():
                (source/(key+".json")).write_text(json.dumps(value))
            with patch("request_usage.shanghai_now",return_value=self.now):
                version=publish_opening(root)
            with patch("request_usage.shanghai_now",return_value=self.now.replace(minute=40)):
                self.assertEqual(publish_opening(root,version),version)
                (source/"market-fundamentals.json").write_text("{}")
                self.assertNotEqual(publish_opening(root,version),version)
                data=json.loads((root/"request-usage/public-market-opening.json").read_bytes())
                self.assertEqual(data["issued_at"],self.live["quote_timestamp"])
                self.assertNotIn("closes",data.get("quick",{}))

    def test_exchange_closes_only_outside_session_and_read_only(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"quotes.sqlite3"
            self.assertEqual(official_closes(path,"2026-12-11"),[])
            self.assertFalse(path.exists())
            with sqlite3.connect(path) as db:
                db.executescript("""CREATE TABLE assets(kind,code,name);
                  CREATE TABLE bars(kind,code,day,source,close,pct_chg,pre_close);""")
                for n,(name,kind,source,day,pct) in enumerate([
                    ("中证银行","sector","index_daily","2026-12-11",2),
                    ("混入分时","sector","index_minute","2026-12-11",2),
                    ("错期","sector","index_daily","2026-12-10",2),
                    ("</template>","sector","index_daily","2026-12-11",2),
                    ("股票","stock","index_daily","2026-12-11",2),
                    ("涨幅不符","sector","index_daily","2026-12-11",8),
                ]):
                    code=f"{n+1:06d}.SZ"
                    db.execute("INSERT INTO assets VALUES(?,?,?)",(kind,code,name))
                    db.execute("INSERT INTO bars VALUES(?,?,?,?,?,?,?)",(kind,code,day,source,102,pct,100))
            db.close()
            before=path.stat().st_mtime_ns
            self.assertIsNone(settled_session(self.now))
            self.assertIsNone(settled_session(self.now.replace(hour=15,minute=59)))
            weekend=published_facts({},self.now.replace(day=12),path)
            self.assertEqual(weekend,{"date":"2026-12-11","closes":[["000001.SZ","中证银行",102,2]]})
            pre=published_facts({},self.now.replace(day=14,hour=9,minute=14),path)
            self.assertEqual(pre["valid_before"],"2026-12-14T09:15:00+08:00")
            self.assertEqual(pre["closes"],weekend["closes"])
            self.assertNotIn("closes",published_facts({},self.now.replace(day=14,hour=9,minute=15),path))
            self.assertEqual(before,path.stat().st_mtime_ns)
            from public_snapshot_db import readonly
            failure=sqlite3.OperationalError("read-only service mount")
            failure.sqlite_errorcode=sqlite3.SQLITE_READONLY
            def restricted(path,immutable=False):
                if not immutable:
                    raise failure
                return readonly(path,immutable=True)
            with patch("public_snapshot_db.readonly",side_effect=restricted):
                self.assertEqual(official_closes(path,"2026-12-11"),weekend["closes"])
                with patch("public_snapshot_db.stable_main_file",side_effect=[1,2,3,4]):
                    self.assertEqual(official_closes(path,"2026-12-11"),[])
                Path(str(path)+"-wal").write_bytes(b"do not ignore")
                self.assertEqual(official_closes(path,"2026-12-11"),[])

    def test_metrics_have_their_own_dates_and_units(self):
        with TemporaryDirectory() as folder:
            feeds={"market-fundamentals":{"history":[
                dict(date="2026-12-10",pe_ttm=15,below_book_pct=0,trading_volume=9,sh_volume=4,sz_volume=6),
                dict(date="2026-12-09",pe_ttm=14,financing_balance=23,trading_volume=9,sh_volume=4,sz_volume=5),
                dict(date="2026-12-11",pe_ttm=16),dict(date="2026-12-12",pe_ttm=18),
                dict(date="2026-12-10",pb=True,advancing_pct=123,market_cap=-42)]}}
            self.assertEqual(published_facts(feeds,self.now,Path(folder)/"db")["metrics"],
                {"below_book_pct":["2026-12-10",0],"pe_ttm":["2026-12-10",15],
                 "financing_balance":["2026-12-09",23],"trading_volume":["2026-12-09",9]})
