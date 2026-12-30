"""Test evidence binding, quote selection and supplemental news eligibility."""

from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if sys.platform == "win32":
    raise unittest.SkipTest("The cloud workers use POSIX file locking")

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"), *sys.path]):
    import market_insights as insights
    import market_reading as reading
    import economic_calendar as calendar
    import economic_releases as releases
    import weekend_brief as weekend
    from market_signal_metrics import turnover_signal
    import company_announcements as disclosures
    import announcement_analysis as disclosure_analysis
    from relay_common import collection_due

DAY = "2026-11-20"
NOW = datetime.fromisoformat(DAY + "T16:00:00+08:00")


class MarketInsightsTests(unittest.TestCase):
    def test_cutoff_disclosure_uses_smaller_batches_without_reloading_or_bypassing_a_quota(self):
        records=[{"id":ident,"title":"临时公告","code":"600001.SH","name":"例","date":DAY,"url":ident}
                 for ident in ("a","b")]
        for failure in ("incomplete_response","shared_model_cooldown"):
            attempted,fetches=[],[]
            def ask(article,*args,**kw):
                names = [r["id"] for r in article["digest_articles"][0]["announcements"]]
                attempted.append(names)
                if len(names)==2:
                    raise disclosure_analysis.ModelFailure(failure)
                return {"analysis":{names[0]:{"summary":"原文中的披露要点。","basis":"original"}}}
            with TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as db:
                db.execute(disclosure_analysis.SCHEMA)
                count = disclosure_analysis.run(db,{DAY:{"rows":records}},Path(folder),"stub",NOW,
                        excerpt=lambda url:fetches.append(url) or "公告原文",model=ask,limit=3)
                self.assertCountEqual(fetches,["a","b"])
                self.assertEqual(count,2 if failure=="incomplete_response" else 0)
                self.assertEqual(len(attempted),3 if failure=="incomplete_response" else 1)

    def test_weekly_only_sends_evidence_and_uses_separate_completion_limit(self):
        doc={"id":"E1","title":"示例新闻","url":"https://example.com/news","evidence":"示例新闻",
             "published_at":"2026-11-21T10:00:00+08:00"}
        rows=weekend.model_records({"E1":doc})
        self.assertNotIn("url",rows[0])
        self.assertNotIn("evidence",rows[0])
        self.assertIn("url",doc)
        self.assertEqual(rows[0]["published_at"],doc["published_at"])
        with patch.object(insights,"infer_article",return_value={}) as model:
            for stage,cap in [("market_weekend_brief",16384),("market_reading",24576),("other",12000)]:
                insights.ask("title",rows,"stub","prompt",lambda v:v,stage=stage)
                self.assertEqual(model.call_args.args[1]["max_completion_tokens"],cap)

    def test_weekend_retry_keeps_original_sources_and_removes_fixed_examples(self):
        packet={"market":{"indices":[{"name":"上证","weekly_return_pct":1.5}],
                          "ten_day_index_trends":[{"name":"上证","return_10d":3}]},
                "etf_share_moves":{"increases":[{"code":"510300.SH"}],"broad_market":{"daily":{}}},
                "market_signals":[{"id":k} for k in ("companies","petrochina","huijin","social","styles","turnover")],
                "weekend_news":[{"id":"E2","title":"一条新闻"},{"id":"E5","title":"另一条"}],
                "weekend_announcements":[{"id":"AE2","title":"一份公告"}],
                "released_indicators":[{"date":DAY,"value":17.1}],
                "fixed_context":{"week_news":{"text":"工作日内容"}}}
        original=json.dumps(packet)
        small,prompt=weekend.retry_request(packet,{"week_news":{}})
        self.assertEqual(json.dumps(packet),original)
        example=json.loads(prompt.splitlines()[-1])
        self.assertEqual(set(example),{"market","weekend_news","outlook"})
        self.assertEqual(example["weekend_news"]["refs"],["E2"])
        self.assertEqual(example["weekend_news"]["announcement_refs"],["AE2"])
        for name in ("weekend_news","weekend_announcements","released_indicators","fixed_context"):
            self.assertEqual(packet[name],small[name])
        self.assertNotIn("ten_day_index_trends",small["market"])
        self.assertNotIn("broad_market",small["etf_share_moves"])
        self.assertEqual([r["id"] for r in small["market_signals"]],
                         ["companies","petrochina","huijin","social","turnover"])
        with patch.object(insights,"infer_article",return_value={}) as model:
            insights.ask("brief",[small],"key",prompt,lambda r:r,stage="market_weekend_brief",weekly_retry=True)
            self.assertTrue(model.call_args.args[1]["weekly_retry"])
            insights.ask("other",[small],"key",prompt,lambda r:r,stage="news_digest",weekly_retry=True)
            self.assertNotIn("weekly_retry",model.call_args.args[1])

    def test_weekend_truncated_then_compact_does_not_touch_old_content_or_use_an_extra_call(self):
        at=datetime.fromisoformat("2026-11-21T03:00:15+08:00")
        def load_news(stamp):
            return [("test",{"published_at":stamp.replace(hour=0,minute=0,second=1).isoformat(),
                             "title":"央行公告 "+str(stamp.date()),"credibility":"reliable"})]
        with TemporaryDirectory() as folder:
            out=Path(folder)/"quote-output"
            path=out/"weekend-brief.json"
            def invoke(minutes,fail=""):
                cursor=at+timedelta(minutes=minutes)
                def model(title,packet,key,prompt,validator,*,stage,weekly_retry=False):
                    sent.append((weekly_retry,packet[0],prompt))
                    if fail:
                        raise weekend.ModelFailure(fail)
                    return validator({k:{"text":"摘要"+str(minutes),"refs":["E1","W1"]} for k in weekend.KEYS})
                with patch.object(weekend,"shanghai_now",return_value=cursor+timedelta(seconds=8)):
                    weekend.run(cursor,out,"test",model=model,load_news=load_news)
                return json.loads(path.read_bytes())
            sent=[]
            old=invoke(-180)
            failed=invoke(0,"incomplete_response")
            self.assertEqual(len(sent),2)
            self.assertEqual(old["generated_at"],failed["generated_at"])
            self.assertEqual(old["sections"],failed["sections"])
            self.assertEqual(invoke(15)["sections"],old["sections"])
            self.assertEqual(len(sent),2)
            revised=invoke(30)
            self.assertEqual(len(sent),3)
            self.assertTrue(sent[-1][0])
            self.assertIn(weekend.RETRY_PROMPT,sent[-1][2])
            self.assertEqual(sent[-1][1]["weekend_news"],sent[-2][1]["weekend_news"])
            self.assertEqual(revised["section_times"]["market"],old["section_times"]["market"])
            self.assertEqual(revised["section_times"]["week_news"],old["section_times"]["week_news"])
            self.assertNotEqual(revised["generated_at"],old["generated_at"])
            self.assertEqual(revised["sections"]["weekend_news"]["news"][0]["id"],"E1")
            self.assertEqual(revised["sections"]["outlook"]["text"],"摘要30")
            invoke(45)
            self.assertEqual(len(sent),3)

    def test_weekend_failed_retry_waits_for_new_material_or_next_slot(self):
        now=datetime.fromisoformat("2026-11-21T03:00:15+08:00")
        calls=[]
        def fail(*args,**kwargs):
            calls.append(kwargs.get("weekly_retry",False))
            raise weekend.ModelFailure("incomplete_response")
        def run(offset,news=False):
            src=[("n",dict(title="国务院发布重要政策",credibility="reliable",
                           published_at=now.isoformat()))] if news else []
            weekend.run(now+timedelta(minutes=offset),out,"key",model=fail,load_news=lambda _:src)
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/"quote-output"
            for offset in (0,15,30,45,60,75):
                run(offset)
            self.assertEqual(calls,[False,True])
            self.assertFalse((out/"weekend-brief.json").exists())
            run(90,True)
            run(120,True)
            self.assertEqual(calls,[False,True,True])
            run(180)
            self.assertEqual(calls,[False,True,True,False])

    def test_weekend_brief_short_wake_after_simultaneous_digest(self):
        now=datetime.fromisoformat("2026-12-20T15:02:45+08:00")
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/"quote-output"
            path=out.parent/"news/weekend-brief-retry.json"
            doc=dict(slot="2026-12-20T15:00:00+08:00",version=weekend.VERSION,failure="unavailable",
                     due="2026-12-20T15:01:16+08:00")
            self.assertFalse(weekend.short_retry_due(now,out))
            weekend.publish(path,doc)
            self.assertFalse(weekend.short_retry_due(now-timedelta(seconds=90),out))
            self.assertTrue(weekend.short_retry_due(now,out))
            self.assertFalse(weekend.short_retry_due(now+timedelta(hours=3),out))
            weekend.publish(path,{**doc,"failure":"incomplete"})
            self.assertFalse(weekend.short_retry_due(now,out))
            weekend.publish(path,doc)
            weekend.publish(out/"weekend-brief.json",{**doc,"generated_at":now.isoformat()})
            self.assertFalse(weekend.short_retry_due(now+timedelta(minutes=5),out))

    def test_weekend_deferred_task_honours_retry_without_changing_model_request(self):
        now=datetime.fromisoformat("2026-11-21T03:00:15+08:00")
        calls=[]
        def wait(*args,**kwargs):
            calls.append((kwargs.get("weekly_retry"),args[3]))
            raise weekend.ModelFailure("shared_model_cooldown",3600)
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/"quote-output"
            for offset in (0,15,30,45,60):
                weekend.run(now+timedelta(minutes=offset),out,"key",model=wait,load_news=lambda _:[])
            self.assertEqual(calls,[(None,weekend.PROMPT)]*2)

    def test_rejected_announcement_does_not_block_other_items_in_the_batch(self):
        ids = ('blocked', 'valid')
        records = [{"id":ident,"title":"会议决议公告","code":"600001.SH","name":"示例公司","date":DAY,"url":ident}
                   for ident in ids]
        attempted = []
        def request(article, config, key, **kwargs):
            names = [row["id"] for row in article["digest_articles"][0]["announcements"]]
            attempted.append(names)
            if 'blocked' in names:
                raise disclosure_analysis.ModelFailure(disclosure_analysis.CONTENT_REJECTED)
            return {"analysis":{"valid":{"summary":"示例公司发布会议决议。","basis":"original"}}}
        with TemporaryDirectory() as folder, closing(sqlite3.connect(':memory:')) as db:
            db.execute(disclosure_analysis.SCHEMA)
            result = disclosure_analysis.run(db,{DAY:{"rows":records}},Path(folder),'fake',NOW,
                                             excerpt=lambda url:url,model=request,limit=3)
            self.assertEqual(result,1)
            self.assertEqual(attempted,[['blocked','valid'],['blocked'],['valid']])
            self.assertEqual(db.execute("SELECT basis FROM analysis WHERE id='blocked'").fetchone()[0],'content_rejected')
            disclosure_analysis.run(db,{DAY:{"rows":records}},Path(folder),'fake',NOW+timedelta(days=1),
                                    excerpt=lambda url:url,model=request,limit=3)
            self.assertEqual(len(attempted),3)

    def test_collection_cadence_respects_market_breaks_and_holidays(self):
        for day, clock, news, announcements in (
            ("2026-11-23", "09:30", True, False),
            ("2026-11-23", "09:35", True, False),
            ("2026-11-23", "09:32", False, True),
            ("2026-11-23", "09:37", False, True),
            ("2026-11-23", "11:32", False, False),
            ("2026-11-23", "11:33", False, True),
            ("2026-11-23", "12:10", True, False),
            ("2026-11-23", "12:14", False, False),
            ("2026-11-23", "12:18", False, True),
            ("2026-11-22", "10:08", False, True),
            ("2026-11-22", "10:09", False, False),
            ("2026-11-23", "13:02", False, True),
            ("2026-11-23", "13:03", False, False),
            ("2026-11-23", "15:03", False, True),
            ("2026-11-22", "10:02", False, False),
            ("2026-10-05", "10:23", False, True),
            ("2026-10-05", "10:22", False, False),
        ):
            with self.subTest(day=day, clock=clock):
                at = datetime.fromisoformat(f"{day}T{clock}:00+08:00")
                self.assertEqual(collection_due(at), news)
                self.assertEqual(collection_due(at.replace(second=22), announcements=True), announcements)
        self.assertFalse(collection_due(datetime.fromisoformat("2026-11-23T13:03:28+08:00"), announcements=True))

    def test_announcement_digest_remains_available_until_newer_batch_is_summarized(self):
        prior_day, current_day = "2026-11-19", DAY
        reference = {"id":"prior", "date":prior_day, "title":"上次公告"}
        digest = {"date":prior_day, "items":[{"text":"参考公告", "ids":["prior"]}],
                  "summary":"最近摘要", "generated_at":NOW.isoformat(), "input_count":1}
        sessions = {prior_day:{"digest":digest,"rows":[reference],"checked_at":NOW.timestamp()},
                    current_day:{"rows":[{"id":"current", "date":current_day}],"checked_at":NOW.timestamp()}}
        with TemporaryDirectory() as folder:
            path = Path(folder)/"company-announcements.json"
            disclosures.publish_announcements(path,sessions,current_day,NOW)
            latest = json.loads(path.read_bytes())
            archived = json.loads((path.with_suffix("")/(current_day+".json")).read_bytes())
        self.assertEqual(latest["digest"], digest)
        self.assertEqual(latest["digest_announcements"], [reference])
        self.assertEqual(latest["announcements"], sessions[current_day]["rows"])
        self.assertIsNone(archived["digest"])

    def test_announcement_digest_tracks_new_ids_even_beyond_the_original_sample(self):
        def item(key, title):
            return {"id":key,"date":DAY,"title":title,"name":"示例公司","code":"600001.SH"}

        current = [item(str(i),"关于股份回购的公告") for i in range(50)]
        original = {"date":DAY,"summary":"已发布的摘要","items":[],"input_count":45,
                    "generated_at":(NOW-timedelta(hours=1)).isoformat(),"fingerprint":"legacy"}
        stamp = NOW
        model_calls = 0
        def model(article, config, key, *, prompt, stage, validator):
            nonlocal model_calls
            model_calls += 1
            supplied = article["digest_articles"]
            self.assertEqual(len(supplied),45)
            self.assertEqual(supplied[0]["id"],"new")
            if model_calls == 1:
                raise disclosures.ModelFailure("http_429",60)
            return validator({"summary":"采纳新增披露的摘要","items":[{"text":"披露董事会安排","ids":["new"]}]})

        with TemporaryDirectory() as folder:
            state = Path(folder)
            (state/"news").mkdir()
            credentials = state/"credentials"
            credentials.mkdir()
            for name in ("primary-data-token","minimax-key"):
                (credentials/name).write_text("test-key")
            private = state/"news/announcements.json"
            private.write_text(json.dumps({DAY:{"digest":original,"rows":current,"checked_at":NOW.timestamp()}}))
            with patch.multiple(disclosures,STATE=state), patch.dict(os.environ,
                  {"CREDENTIALS_DIRECTORY":str(credentials),"RADAR_SCHEDULED_COLLECTION":"0"}), \
                 patch.object(disclosures,"shanghai_now",side_effect=lambda:stamp), \
                 patch.object(disclosures,"shared_ledger",return_value=disclosures.shared_ledger(state)), \
                 patch.object(disclosures,"collection_days",side_effect=lambda now, sessions, book:[now.date()]), \
                 patch.object(disclosures,"fetch_day",return_value=(list(reversed(current)),True)) as fetch, \
                 patch.object(disclosures,"infer_article",side_effect=model) as infer:
                disclosures.main()
                infer.assert_not_called()
                self.assertEqual(json.loads(private.read_bytes())[DAY]["digest"],original)
                stamp += timedelta(minutes=10)
                fetch.return_value = (current+[item("new","关于董事会安排的公告")],True)
                disclosures.main()
                self.assertEqual(json.loads(private.read_bytes())[DAY]["digest"],original)
                stamp += timedelta(minutes=10)
                fetch.return_value = ([],True)
                disclosures.main()
                updated = json.loads(private.read_bytes())[DAY]["digest"]
                self.assertEqual(updated["generated_at"],stamp.isoformat())
                self.assertEqual(updated["items"][0]["ids"],["new"])
                stamp += timedelta(minutes=10)
                disclosures.main()
                self.assertEqual(infer.call_count,2)
                self.assertEqual(json.loads(private.read_bytes())[DAY]["digest"],updated)

    def test_disclosure_analysis_keeps_citations_and_directions_bound_to_each_original(self):
        original = {"id":"a","title":"公告甲","text":"公司完成了本次股份回购计划。"}
        title_only = {"id":"b","title":"关于聘请公司审计机构的事项","text":""}
        stock = {"direction":"neutral","reason":"按披露内容作判断"}
        normal = {"id":"a","summary":"回购计划已实施完成","stock":stock,"sector":None,
                  "evidence":"公司完成了本次股份回购计划"}
        second = {"id":"b","summary":"披露审计机构聘任事项","stock":{"direction":"uncertain","reason":"只有标题"},
                  "sector":None,"evidence":title_only["title"]}
        result = disclosure_analysis.validate({"items":[normal,second]},[original,title_only])["analysis"]
        self.assertEqual(result["a"]["basis"],"original")
        self.assertEqual(result["b"]["basis"],"title")
        invalid = {**second,"stock":{**stock,"direction":"positive"}}
        self.assertEqual(set(disclosure_analysis.validate({"items":[normal,invalid]},[original,title_only])["analysis"]),{"a"})
        misquoted = {**normal,"evidence":title_only["title"]}
        with self.assertRaises(ValueError):
            disclosure_analysis.validate({"items":[misquoted]},[original,title_only])

    def test_weekend_brief_uses_distinct_news_windows_and_runs_once_per_three_hour_slot(self):
        saturday = datetime.fromisoformat("2026-11-21T12:30:00+08:00")
        def load_news(at):
            stamp = at.replace(hour=10, minute=0, second=0, microsecond=0)
            return [("n", {"title":"央行报道 "+str(at.date()), "credibility":"reliable",
                           "published_at":stamp.isoformat()})]
        calls = []
        def model(title, packet, key, prompt, validator, *, stage):
            calls.append(packet[0])
            self.assertEqual(stage, "market_weekend_brief")
            return validator({key:{"text":"摘要","refs":["W1","E1"]} for key in weekend.KEYS})
        with TemporaryDirectory() as folder:
            out = Path(folder)/"quote-output"
            for at in (saturday, saturday+timedelta(minutes=25), saturday+timedelta(hours=3), NOW):
                weekend.run(at,out,"test",model=model,load_news=load_news)
            data = json.loads((out/"weekend-brief.json").read_bytes())
        self.assertEqual(len(calls),2)
        self.assertEqual(data["market_through"],"2026-11-20")
        self.assertEqual(data["next_trade_day"],"2026-11-23")
        self.assertEqual(data["sections"]["week_news"]["news"][0]["id"],"W1")
        self.assertEqual(data["sections"]["weekend_news"]["news"][0]["id"],"E1")
        self.assertTrue(all(r["published_at"][:10]<"2026-11-21" for r in calls[0]["week_news"]))
        self.assertTrue(all(r["published_at"][:10]=="2026-11-21" for r in calls[0]["weekend_news"]))

    def test_weekend_fixed_sections_rechecked_per_input_and_time(self):
        now=datetime.fromisoformat("2026-11-21T12:00:00+08:00")
        def news(at):
            when=at.replace(hour=9,minute=0,second=0,microsecond=0)
            return [("k",{"title":"央行报道 "+str(at.date()),"credibility":"reliable","published_at":when.isoformat()})]
        calls=[]
        def model(title,packet,key,prompt,validator,*,stage):
            calls.append(packet[0])
            # A response cannot override a fixed section.
            return validator({k:{"text":str(len(calls))+k,"refs":["W1","E1"]} for k in weekend.KEYS})
        with TemporaryDirectory() as folder,patch.object(weekend,"read_settings",return_value={}) as settings:
            out=Path(folder)/"quote-output"
            def run(n):
                previous=now+timedelta(hours=n*3)
                with patch.object(weekend,"shanghai_now",return_value=previous):
                    weekend.run(previous,out,"test",model=model,load_news=news)
                return json.loads((out/"weekend-brief.json").read_bytes())
            first=run(0)
            revised=run(1)
            self.assertEqual(calls[1]["write_sections"],["weekend_news","outlook"])
            self.assertNotIn("market",calls[1])
            self.assertNotIn("week_announcements",calls[1])
            self.assertTrue(calls[1]["weekend_news"])
            for k in ("week_news","market"):
                self.assertEqual(first["sections"][k],revised["sections"][k])
                self.assertEqual(first["section_times"][k],revised["section_times"][k])
            self.assertNotEqual(first["sections"]["outlook"],revised["sections"]["outlook"])
            self.assertEqual(revised["section_times"]["outlook"],revised["generated_at"])
            tampered=json.loads(json.dumps(revised))
            tampered["sections"]["market"]["text"]="曾经修改"
            (out/"weekend-brief.json").write_text(json.dumps(tampered))
            third=run(2)
            self.assertIn("market",calls[2])
            self.assertNotIn("week_news",calls[2])
            self.assertEqual(third["sections"]["market"]["text"],"3market")
            settings.return_value={"market_weekend_brief":{"revision":3,"note":"private-note"}}
            fourth=run(3)
            self.assertNotIn("fixed_context",calls[3])
            self.assertNotIn("private-note",str(fourth))
            self.assertNotIn("private-note",str(calls))

    def test_weekend_receipt_changes_for_one_correction_only(self):
        body={"week_start":"2026-11-16","market_through":"2026-11-20","market":{"value":101},
              "week_news":[],"week_announcements":[],"announcement_coverage":{"W":{},"E":{}}}
        old={"source":weekend.SOURCE,"version":weekend.VERSION,"week_start":body["week_start"],
             "market_through":body["market_through"],"sections":{"market":{"text":"市场"},"week_news":{"text":"消息"}}}
        with patch.object(weekend,"read_settings",return_value={}):
            prior=weekend.closed_inputs(body,{},{"AW1":{"code":"a"}})
            old["section_receipts"]=weekend.section_receipts(prior,old["sections"])
            changed=weekend.closed_inputs(body,{},{"AW1":{"code":"b"}})
            self.assertEqual(set(weekend.update_packet(body,old,changed)[1]),{"market"})
            body["market"]["value"]=102
            changed=weekend.closed_inputs(body,{},{"AW1":{"code":"a"}})
            self.assertEqual(set(weekend.update_packet(body,old,changed)[1]),{"week_news"})
            broken=dict(old,week_start="2026-11-09")
            self.assertFalse(weekend.update_packet(body,broken,changed)[1])
        with self.assertRaisesRegex(ValueError,"invalid_weekly_references"):
            report={"market":{"text":"本周行情"},"week_news":{"text":"没有对应依据","refs":["E1"]}}
            weekend.validate(report,{"W":{"W1":{}}},{"W":{}},{"W":{"missing_dates":[]}})

    def test_fixed_slots_use_beijing_clock_and_skip_nontrading_days(self):
        for slot in reading.SLOTS:
            at = datetime.fromisoformat(DAY+"T"+slot+":00+08:00")
            self.assertEqual(reading.due_slot(at, True, ""), slot)
            self.assertEqual(reading.due_slot(at, True, slot), "")
            self.assertEqual(reading.due_slot(at, False, ""), "")
        pre_open = datetime.fromisoformat(DAY+"T09:30:59+08:00")
        self.assertEqual(reading.due_slot(pre_open, True, ""), "")

    def test_weekend_headlines_cover_more_than_one_market_move(self):
        rows = [(2, NOW, str(i), {"title":title}) for i,title in enumerate((
            "纳斯达克中国金龙指数涨4%", "纳斯达克中国金龙指数涨3.5%",
            "财政部公布政策", "美国参议院通过临时拨款法案"))]
        self.assertCountEqual([r[2] for r in weekend.select_headlines(rows)],["0","2","3"])
        self.assertEqual(len(weekend.select_headlines(rows[:2])),1)

    def test_weekend_updates_are_independent_of_model_cooldown_and_editorial_clock(self):
        now = datetime.fromisoformat("2026-11-21T12:30:00+08:00")
        after = now - timedelta(hours=2)
        def article(name, delta=0, **rest):
            return {"title": name, "source":"新闻源", "credibility":"trusted",
                    "published_at":(now+timedelta(minutes=delta)).isoformat(), **rest}
        rows = [("n-1", article("财政部公布政策", -30, full_text="不内嵌全文", url="javascript:bad")),
                ("n-2", article("财政部 公布政策！", -45)), ("n-3", article("对外贸易统计", -65)),
                ("n-4", article("旧稿", -120)), ("n-5", article("稍后发布", 1)),
                ("n-6", article("传闻", credibility="rumor")),
                ("n-7", article("未核实", llm_analysis={"fact_status":"uncertain"})),
                ("n-8", article("此前已引用", -38))]
        day = now.date().isoformat()
        old = {"schema_version":1,"version":weekend.VERSION, "source":weekend.SOURCE,
               "week_start":"2026-11-16", "week_end":"2026-11-20", "market_through":"2026-11-20",
               "next_trade_day":"2026-11-23", "slot":weekend.time_bucket(after).isoformat(),
               "generated_at":after.isoformat(), "sections":{"weekend_news":{
                   "text":"原有内容", "news":[{"title":"此前已引用"}],
                   "announcements":{"count":0,"missing_dates":[day]}}}}
        with TemporaryDirectory() as folder:
            root=Path(folder)
            out=root/"quote-output"
            path=out/"weekend-brief.json"
            weekend.publish(path,old)
            weekend.publish(root/"news/weekend-brief-retry.json", {
                "version":weekend.VERSION, "slot":weekend.time_bucket(now).isoformat(),
                "due":(now+timedelta(hours=1)).isoformat()})
            weekend.publish(root/"news/announcements.json",{day:{"complete":True,
                "rows":[{"date":day,"published_at":"2026-11-20T17:18:22+08:00"},{"date":DAY}]}})
            digest=weekend.sha256(b"n-1").hexdigest()
            weekend.publish(root/"news-output/articles"/(digest+".json"),{"id":"n-1","full_text":"全文"})
            weekend.run(now,out,"test",model=lambda *_:self.fail("model must stay paused"),load_news=lambda _:rows)
            packet=json.loads(path.read_bytes())
            extra=packet.pop("activity")
            self.assertEqual(packet,old)
            self.assertEqual(extra["news_count"],2)
            self.assertEqual([x["id"] for x in extra["news"]],["n-1","n-3"])
            self.assertNotIn("url",extra["news"][0])
            self.assertNotIn("全文",json.dumps(extra,ensure_ascii=False))
            self.assertEqual(extra["news"][0]["article_text_url"],"./data/cloud-articles/"+digest+".json")
            self.assertEqual((extra["disclosed_through"],extra["announcement_count"]),(day,1))
            # No change to either clock on the next poll. Incomplete dates do not erase known totals.
            weekend.publish(root/"news/announcements.json",{day:{"complete":False, "rows":[]}})
            before=path.read_bytes()
            weekend.run(now+timedelta(seconds=10),out,"test",load_news=lambda _:rows)
            self.assertEqual(path.read_bytes(),before)
            weekend.run(now+timedelta(minutes=2),out,"test",load_news=lambda _:rows)
            self.assertEqual(json.loads(path.read_bytes())["activity"]["news_count"],3)

    def test_weekend_updates_keep_both_days_and_roll_off_on_monday(self):
        sunday = datetime.fromisoformat("2026-11-22T10:00:00+08:00")
        packet = {"source":weekend.SOURCE, "generated_at":"2026-11-21T12:00:00+08:00",
                  "evidence_through":"2026-11-21T11:00:00+08:00","week_start":"2026-11-16"}
        def rows(at):
            return [(str(at.day), {"title":"快讯"+str(at.day),"credibility":"official",
                    "published_at":at.replace(hour=11 if at.day==21 else 9,minute=30).isoformat()})]
        with TemporaryDirectory() as folder:
            out=Path(folder)
            weekend.refresh_activity(sunday,out,packet,rows)
            live = json.loads((out/"weekend-brief.json").read_bytes())
            self.assertEqual(live["activity"]["news_count"],2)
            self.assertEqual(live["activity"]["after"],packet["evidence_through"])
            weekend.refresh_activity(sunday+timedelta(days=1),out,live,lambda _: self.fail("old week"))

    def test_weekend_disclosures_keep_period_and_publication_time_distinct(self):
        now = datetime.fromisoformat("2026-11-22T01:30:00+08:00")
        dates = ["2026-11-20","2026-11-21"]
        saved = {}
        for day in dates:
            row = disclosures.normalized({
                "ann_date":day.replace("-",""),"ts_code":"600001.SH","name":"测试公司",
                "title":"关于重组进展的公告","url":"https://static.cninfo.com.cn/report.pdf",
                "rec_time":"2026-11-20 21:54:08",
            }, datetime.fromisoformat(day).date())
            saved[day] = {"rows":[row],"complete":True}
        def model(title, packet, key, prompt, validator, *, stage):
            supplied = packet[0]
            weekend = supplied["weekend_announcements"][0]
            self.assertEqual(weekend["published_at"],"2026-11-20T21:54:08+08:00")
            self.assertEqual(weekend["disclosed_on"],"2026-11-21")
            draft = {"market":{"text":"行情回顾"},"outlook":{"text":"下周观察"},
                     "week_news":{"announcement_text":"工作日披露重组进展","announcement_refs":["AE1","AW1"]},
                     "weekend_news":{"announcement_text":"周末披露重组进展","announcement_refs":["AW1","AE1"]}}
            return validator(draft)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"news").mkdir()
            (root/"news/announcements.json").write_text(json.dumps(saved))
            out = root/"quote-output"
            weekend.run(now,out,"test",model=model,load_news=lambda _:[])
            loaded = json.loads((out/"weekend-brief.json").read_bytes())["sections"]
        self.assertEqual([x["id"] for x in loaded["week_news"]["announcements"]["items"]],["AW1"])
        self.assertEqual([x["id"] for x in loaded["weekend_news"]["announcements"]["items"]],["AE1"])
        self.assertEqual(loaded["weekend_news"]["announcements"]["missing_dates"],["2026-11-22"])
        self.assertIsNone(disclosures.publication_time("2026-11-21",now.date()))

    def test_weekly_return_can_use_an_exactly_matched_trend_window(self):
        valid = {"as_of":"2026-11-20","windows":{"5":{"start_date":"2026-11-13","return_pct":-2.7}}}
        wrong = {**valid,"windows":{"5":{"start_date":"2026-11-12","return_pct":-10}}}
        trend = {"market":[{"id":"sh000001","name":"上证指数",**valid},
                           {"id":"sz399001","name":"深证成指",**wrong}],
                 "boards":[{"id":"801010.SI","name":"农林牧渔","group":"sw",**valid}]}
        rows = {"bars":{"sh000001":{"2026-11-20":{"close":3500}}}}
        view={}
        evidence = weekend.market_evidence(rows,trend,NOW.date()-timedelta(days=4),NOW.date(),detail=view)
        self.assertEqual(len(evidence["indices"]),1)
        self.assertEqual([(r["basis"],r["start_date"],r["as_of"]) for r in view["indices"]],
                         [("trend","2026-11-13","2026-11-20")])
        self.assertEqual(evidence["indices"][0]["weekly_return_pct"],-2.7)
        self.assertEqual(evidence["indices"][0]["close"],3500)
        self.assertEqual(evidence["industry_coverage"],1)
        self.assertEqual(reading.due_slot(NOW, True, "13:01"), "15:00")

    def test_weekly_evidence_freezes_the_right_horizons_and_recovers_an_old_issue_without_a_call(self):
        when=datetime.fromisoformat("2026-12-19T09:00:00+08:00")
        through=weekend.previous_trading_day(when.date())
        day,base=through.isoformat(),"2026-12-11"
        dates=[through]
        for _ in range(20):
            dates.insert(0,weekend.previous_trading_day(dates[0]))
        rows=[]
        for session in dates:
            amount,volume=(860e9,110e9) if session==through else (1e12,100e9)
            rows.append(dict(date=session.isoformat(),trading_amount=amount,trading_volume=volume,
                             sh_amount=amount/2,sz_amount=amount/2,sh_volume=volume/2,sz_volume=volume/2,
                             amount_basis="沪深",volume_basis="股"))
        turnover=turnover_signal(rows)
        wrong={**turnover,"amount_comparison":{**turnover["amount_comparison"],"median":1}}
        self.assertNotIn("amount_comparison",weekend.turnover_detail(wrong,through))
        self.assertIn("volume_comparison",weekend.turnover_detail(wrong,through))
        self.assertIsNone(weekend.turnover_detail(turnover,dates[-2]))
        def pair(name,first,last):
            return {base:{"close":first},day:{"name":name,"close":last,"change_pct":-99,
                    "provider":"stock_api","timestamp_quality":"daily_close","as_of":day+"T15:00:00+08:00"}}
        bars={"sz399006":pair("创业板指",1000,1009.25),"801770.SI":pair("通信",100,105)}
        bars.update({f"8010{i}0.SI":pair(str(i),100,104-i) for i in range(1,7)})
        etf=dict(as_of=day,previous_date="2026-12-17",coverage={"compared":500},counts={"increases":1,"decreases":1},
                 increases=[dict(code="510300.SH",name="沪深300ETF",delta_shares=2768e6,nav=2,estimated_net_amount=5536e6)],
                 decreases=[dict(code="515880.SH",name="通信设备ETF",delta_shares=-1726e6,nav=2,estimated_net_amount=12)])
        info=dict(indicator="cn_cpi",period="11月",at="2026-12-19T08:00:00+08:00",
                  release_data=dict(metrics=[dict(label="同比",value=.5,unit="%")],source_url="https://www.stats.gov.cn/cpi"))
        calls=[]
        def model(title,packet,key,prompt,validator,*,stage):
            calls.append(packet[0])
            return validator({"market":{"text":"本周通信领涨、创业板指+0.925%；周五量能较20日中位-14.0%。",
                               "etf_focus":[dict(code=r["code"],theme=r["name"]) for k in ("increases","decreases") for r in etf[k]]},
                              "outlook":{"text":"下周关注政策落地。"}})
        with TemporaryDirectory() as temp,patch.object(weekend,"read_settings",return_value={}):
            out=Path(temp)/"quote-output"
            path=out/"weekend-brief.json"
            weekend.publish(out/"daily-market.json",{"bars":bars})
            weekend.publish(out/"market-reading.json",dict(signals=[turnover],regime=dict(date=day,amount_vs20=-14)))
            weekend.publish(out/"etf-share-moves.json",etf)
            weekend.publish(out/"economic-calendar.json",dict(events=[info,{**info,"at":"2026-12-19T13:30:00+08:00"}]))
            def run(hours=0,minutes=0,news=()):
                at=when+timedelta(hours=hours,minutes=minutes)
                with patch.object(weekend,"shanghai_now",return_value=at+timedelta(seconds=8)):
                    weekend.run(at,out,"stub",model=model,load_news=lambda _:news)
                return json.loads(path.read_bytes())
            first=run()
            view=first["week_evidence"]["market"]
            self.assertEqual((view["origin"],view["previous_date"],len(view["sessions"])),("captured",base,5))
            self.assertEqual((view["indices"][0]["id"],view["indices"][0]["weekly_return_pct"]),("sz399006",.925))
            self.assertEqual((view["industry_coverage"],len(view["industries"]),view["industries"][0]["name"]),(7,6,"通信"))
            self.assertEqual([view["signals"][0][k+"_comparison"]["vs_median_pct"] for k in ("amount","volume")],[-14,10])
            self.assertEqual(view["etf"]["previous_date"],"2026-12-17")
            self.assertIn("12月18日，沪深300ETF（510300）增27.68亿份，通信设备ETF（515880）减17.26亿份。",view["text"])
            self.assertEqual(view["etf"]["funds"][0]["estimated_net_amount"],5536e6)
            self.assertNotIn("estimated_net_amount",view["etf"]["funds"][1])
            outlook=first["week_evidence"]["outlook"]
            self.assertEqual((outlook["cutoff"],outlook["next_trade_day"]),(when.isoformat(),"2026-12-21"))
            self.assertEqual([(r["at"],r["href"]) for r in outlook["indicators"]],[(info["at"],info["release_data"]["source_url"])])
            self.assertNotIn("week_evidence",calls[0])
            self.assertFalse(outlook["market_summary"])
            self.assertEqual((outlook["week_news_count"],outlook["week_announcement_count"]),(0,0))
            old={k:v for k,v in first.items() if k!="week_evidence"}
            weekend.publish(path,old)
            extra=[("n",dict(title="央行发布新消息",credibility="reliable",published_at="2026-12-19T09:01:00+08:00"))]
            matched=run(minutes=3,news=extra)
            self.assertEqual(matched["week_evidence"],{"market":{**view,"origin":"matched"}})
            self.assertEqual(matched["activity"]["news_count"],1)
            self.assertEqual(matched["generated_at"],first["generated_at"])
            self.assertEqual(run(minutes=4,news=extra),matched)
            refreshed=run(hours=3)
            self.assertEqual(refreshed["week_evidence"]["market"],matched["week_evidence"]["market"])
            self.assertTrue(refreshed["week_evidence"]["outlook"]["market_summary"])
            self.assertNotIn("week_news_count",refreshed["week_evidence"]["outlook"])
            self.assertNotIn("market",calls[-1])
            # Same printed sentence with a later correction cannot certify the original inputs.
            bars["sz399006"][day]["close"]=1019
            weekend.publish(out/"daily-market.json",{"bars":bars})
            weekend.publish(path,{k:v for k,v in refreshed.items() if k!="week_evidence"})
            changed=run(hours=3,minutes=2)["week_evidence"]
            self.assertEqual((changed["market"]["origin"],changed["market"]["indices"][0]["weekly_return_pct"]),("current",1.9))
            self.assertNotIn("outlook",changed)
            self.assertEqual(len(calls),2)

    def test_weekly_evidence_uses_short_trading_weeks_and_rejects_stale_or_partial_endpoints(self):
        day,base="2026-06-18","2026-06-12"
        end=datetime.fromisoformat(day).date()
        start=end-timedelta(days=3) # Friday was a holiday.
        sectors={"801010.SI":{base:{"close":100},day:{"name":"农林牧渔","close":102}}}
        detail={}
        week=weekend.market_evidence({"bars":sectors},{},start,end,detail=detail)
        self.assertEqual((len(detail["sessions"]),detail["sessions"][-1],detail["previous_date"]),(4,day,base))
        self.assertEqual(len(detail["industries"]),1)
        self.assertEqual(week["leading_industries"][0]["weekly_return_pct"],2)
        for bad in (dict(is_complete=False),dict(complete=False),dict(date=base),dict(quote_date=base),
                    dict(as_of=day+"T14:59:59+08:00"),dict(provider="stock_api",source="constituent_estimate")):
            with self.subTest(bad=bad):
                self.assertIsNone(weekend.dated_close({day:{"close":101,**bad}},end))
        holiday=datetime.fromisoformat("2026-02-16").date()
        detail={}
        week=weekend.market_evidence({}, {},holiday,weekend.previous_trading_day(holiday),detail=detail)
        self.assertFalse(week["expected_sessions"])
        self.assertFalse(detail)
        self.assertFalse(weekend.etfs_in_text("12月18日，宽基ETF（510300）增1亿份。",
                         dict(as_of="2026-02-18",increases=[dict(code="510300.SH",name="宽基ETF",delta_shares=1e8)],decreases=[])))

    def test_rapid_move_strict_threshold_rolling_window_and_rearm(self):
        now = datetime.fromisoformat(DAY+"T10:15:00+08:00")
        def at(minutes, value):
            return (now-timedelta(minutes=minutes),value)
        names = {"idx":"上证指数"}
        series = {"idx":[at(31,90),at(30,100),at(0,101)]}
        self.assertEqual(reading.scan_moves(now,series,names,[])[0],[])
        series["idx"][-1] = at(0,98.8)
        alerts, active = reading.scan_moves(now,series,names,[])
        self.assertEqual([r["change_pct"] for r in alerts],[-1.2])
        self.assertEqual(reading.scan_moves(now,series,names,active)[0],[])
        self.assertEqual(reading.scan_moves(now,{"idx":[at(30,100),at(0,99.9)]},names,active)[1],[])
        self.assertEqual(reading.scan_moves(now+timedelta(minutes=3),series,names,[])[0],[])

    def test_etf_share_evidence_is_dated_and_daily_reading_refreshes_once(self):
        shares = {"as_of": DAY, "previous_date": "2026-11-19", "coverage": {"compared": 20},
                  "counts": {"increases": 2, "decreases": 1},
                  "increases": [{"code": "A", "name": "宽基ETF", "delta_shares": 200_000_000},
                                {"code": "B", "name": "芯片ETF", "delta_shares": 100_000_000}],
                  "decreases": [{"code": "C", "name": "黄金ETF", "delta_shares": -12_000_000}]}
        earliest = NOW.date()-timedelta(days=1)
        evidence, signature = reading.etf_evidence(shares, earliest, NOW.date())
        self.assertEqual(reading.etf_evidence({**shares, "increases": list(reversed(shares["increases"])),
                         "generated_at": "later"}, earliest, NOW.date()), (evidence, signature))
        for invalid in ({**shares, "coverage": {"compared": 0}}, {**shares, "previous_date": "2026-11-18"},
                        {**shares, "as_of": "2026-11-23"}):
            self.assertIsNone(reading.etf_evidence(invalid, earliest, NOW.date())[0])

        calls = []
        def model(title, inputs, key, prompt, validator, *, stage):
            calls.append(inputs[0])
            return validator({"summary": "指数上涨，银行业表现居前。", "etf_focus": ["B", "nonexistent"]})

        with TemporaryDirectory() as folder:
            state = Path(folder)
            out = state/"quote-output"
            out.mkdir()
            (state/"minimax-key").write_text("test")
            source = state/"catalog.json"
            source.write_text(json.dumps({"market": [{"id": "idx", "name": "上证指数"}]}))
            (out/"daily-market.json").write_text(json.dumps({"bars": {"idx": {DAY: {"close": 3000, "change_pct": 1}}}}))
            (out/"market-reading.json").write_text(json.dumps({
                "trade_date": DAY, "status": "ready", "last_slot": "15:00", "summary_version": reading.SUMMARY_VERSION,
                "summary": "此前收盘摘要。", "seen_news": [], "active_moves": []}))
            with patch.multiple(reading, STATE=state, SOURCE=source), patch.object(reading, "shanghai_now", return_value=NOW), \
                 patch.object(reading, "eligible_news", return_value=[]), patch.object(reading, "ask", side_effect=model), \
                 patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(state)}):
                reading.main()
                (out/"etf-share-moves.json").write_text(json.dumps(shares))
                reading.main()
                (out/"etf-share-moves.json").write_text(json.dumps({**shares, "generated_at": "later"}))
                reading.main()
                result = json.loads((out/"market-reading.json").read_bytes())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["etf_share_moves"], evidence)
        self.assertEqual(result["triggers"], ["ETF份额更新"])
        self.assertEqual(result["etf_as_of"], DAY)
        self.assertIn("11月20日，芯片ETF增1亿份，黄金ETF减1200万份", result["summary"])

    def test_same_theme_etfs_keep_codes_and_opposite_changes(self):
        a = {"name": "华夏上证科创板半导体材料设备主题ETF", "code": "588170.SH", "delta_shares": 4_362_000_000}
        b = {"name": "国泰中证半导体材料设备主题ETF", "code": "159516.SZ", "delta_shares": -4_176_000_000}
        evidence = {"as_of": "2026-11-30", "increases": [a], "decreases": [b]}
        focus = [{"code": row["code"], "theme": "半导体材料设备"} for row in (a, b)]
        summary = reading.etf_summary("主要指数下跌，行业分化。", evidence, focus)
        self.assertIn("11月30日，两只半导体材料设备ETF份额分化，588170增43.62亿份，159516减41.76亿份。", summary)
        self.assertNotIn("光伏", reading.etf_summary("行业分化。", evidence, [{"code": "588170.SH", "theme": "光伏"}]))
        self.assertLessEqual(len(reading.etf_summary("主要指数下跌，行业分化。" * 12, evidence, focus)),100)

    def test_weekend_late_etf_disclosure_updates_current_bucket_once(self):
        saturday = NOW+timedelta(days=1)
        empty_moves = {"as_of": DAY, "previous_date": "2026-11-19", "coverage": {"compared": 20},
                       "counts": {"increases": 0, "decreases": 0}, "increases": [], "decreases": []}
        calls = []
        def model(title, inputs, key, prompt, validator, *, stage):
            calls.append(inputs[0])
            return validator({key: {"text": "本周行业表现分化。"} for key in weekend.KEYS})
        with TemporaryDirectory() as folder:
            out = Path(folder)/"quote-output"
            weekend.run(saturday, out, "test", model=model, load_news=lambda at: [])
            shares_path = out/"etf-share-moves.json"
            shares_path.write_text(json.dumps({**empty_moves, "as_of": "2026-11-13", "previous_date": "2026-11-12"}))
            weekend.run(saturday, out, "test", model=model, load_news=lambda at: [])
            shares_path.write_text(json.dumps(empty_moves))
            weekend.run(saturday, out, "test", model=model, load_news=lambda at: [])
            weekend.run(saturday, out, "test", model=model, load_news=lambda at: [])
            result = json.loads((out/"weekend-brief.json").read_bytes())
        self.assertEqual(len(calls), 2)
        self.assertNotIn("etf_share_moves", calls[0])
        self.assertEqual(calls[1]["etf_share_moves"]["compared"], 20)
        self.assertIn("11月20日可比ETF份额未见大幅增减", result["sections"]["market"]["text"])

    def test_market_news_gate_and_summary_limit(self):
        self.assertTrue(reading.major_world_news({"credibility":"trusted","title":"美联储宣布紧急降息50个基点"}))
        self.assertTrue(reading.major_world_news({"credibility":"official","title":"美国宣布新关税即日生效"}))
        self.assertFalse(reading.major_world_news({"credibility":"reliable","title":"交易员预计美联储可能会降息"}))
        self.assertFalse(reading.major_world_news({"credibility":"rumor","title":"美国宣布新关税即日生效"}))
        self.assertEqual(reading.validate({"summary":"主要指数走势分化，行业表现偏弱。","refs":["N1"]},{"N1":{}})["refs"],["N1"])
        complete = "主要指数震荡，成长板块回落，权重板块相对抗跌。板块表现分化，资金痕迹需要跟踪。"
        answer = reading.validate({"summary":complete+"不宜重复过多次要情况。" * 20,"refs":["N1","猜测"]},{"N1":{}})
        self.assertEqual(answer,{"summary":complete,"refs":["N1"]})
        self.assertEqual(len(reading.validate({"summary":"长"*120,"refs":[]},{})["summary"]),100)

    def test_us_release_times_convert_both_daylight_and_standard_time(self):
        page = calendar.SchedulePage("""<table>
          <tr><td>Friday, July 02, 2026</td><td>08:30 AM</td><td>Employment Situation for June 2026</td></tr>
          <tr><td>Thursday, December 10, 2026</td><td>08:30 AM</td><td>Consumer Price Index for November 2026</td></tr>
          </table>""")
        events = list(calendar.us_events(page,2026,"https://www.bls.gov",bls=True))
        self.assertEqual([r["at"] for r in events],["2026-07-02T20:30:00+08:00","2026-12-10T21:30:00+08:00"])
        self.assertEqual(events[1]["period"],"2026 年 11 月")

    def test_fomc_calendar_uses_decision_day_and_local_time_without_predicting_outcomes(self):
        raw = """<div class="panel">
          <div class="panel-heading"><h4>2026 FOMC Meetings</h4></div>
          <div class="fomc-meeting"><div class="fomc-meeting__month">June</div>
            <div class="fomc-meeting__date">16-17*</div></div>
          <div class="fomc-meeting"><div class="fomc-meeting__month">December</div>
            <div class="fomc-meeting__date">8-9*</div>
            <a href="/newsevents/pressreleases/monetary20261209a.htm">HTML</a></div></div>
          <div class="panel"><div class="panel-heading"><h4>2027 FOMC Meetings</h4></div>
          <div class="fomc-meeting"><div class="fomc-meeting__month">January</div>
            <div class="fomc-meeting__date">26-27</div></div>
          <div class="fomc-meeting"><div class="fomc-meeting__month">October</div>
            <div class="fomc-meeting__date">26-27</div><p>Monetary Policy Strategy Meeting</p></div></div>"""
        before = list(calendar.fomc_events(raw, datetime.fromisoformat("2026-12-10T02:59:00+08:00")))
        self.assertEqual([row["at"] for row in before],
                         ["2026-06-18T02:00:00+08:00", "2026-12-10T03:00:00+08:00", "2027-01-28T03:00:00+08:00"])
        self.assertNotIn("release_url",before[1])
        after = list(calendar.fomc_events(raw, datetime.fromisoformat("2026-12-10T03:01:00+08:00")))
        self.assertTrue(after[1]["release_url"].endswith("/monetary20261209a.htm"))
        self.assertNotIn("release_url",after[2])
        canceled = {**after[2],"at":"2027-12-09T03:00:00+08:00","period":"2027 年 12 月议息会议"}
        known_release = after[1]
        self.assertEqual(calendar.merge_fomc_schedule([known_release,canceled],[after[2]]),
                         [known_release,after[2]])

    def test_fomc_statement_preserves_range_and_direction(self):
        body = ("The Committee decided to raise the target range for the federal funds rate "
                "by 1/4 percentage point to 4 to 4-1/4 percent.")
        data = releases.fomc_points(body)
        self.assertEqual([(r["value"],r["unit"]) for r in data],[(4.0,"%"),(4.25,"%"),(25.0,"基点")])
        hold = ("The Committee decided to maintain the target range for the federal funds rate "
                "at 3-3/4 to 4 percent.")
        self.assertEqual([r["value"] for r in releases.fomc_points(hold)],[3.75,4.0,0.0])
        cut = body.replace("raise","lower").replace("1/4","1/2",1)
        self.assertEqual(releases.fomc_points(cut)[-1]["value"],-50)
        self.assertFalse(releases.fomc_points("A member preferred to raise rates by a quarter point."))
        row = {"indicator":"us_fed_rate","release_data":{"metrics": data,"source_url":"https://www.federalreserve.gov"}}
        releases.collect_release_levels([row])
        self.assertEqual([r["value"] for r in row["release_levels"]],[4.0,4.25])

    def test_calendar_keeps_past_releases_and_prefers_confirmed_dates(self):
        def release(indicator, period, day, confirmed=False):
            row = {"indicator":indicator,"period":period,"at":day+"T09:30:00+08:00",
                   "source_url":"https://www.stats.gov.cn/schedule"}
            if confirmed:
                row["release_url"] = "https://www.stats.gov.cn/release"
            return row

        confirmed = release("cn_cpi","2026 年 10 月","2026-11-09",True)
        ppi = release("cn_ppi","2026 年 10 月","2026-11-09")
        updated = release("cn_cpi","2026 年 11 月","2026-12-10")
        rows = [confirmed, ppi,
                release("cn_cpi","2026 年 11 月","2026-12-09"),
                release("cn_cpi","2026 年 10 月","2026-11-12"),
                release("cn_cpi","2025 年 9 月","2025-10-10"), updated]
        self.assertEqual(calendar.calendar_entries(NOW,rows),[confirmed,ppi,updated])

    def test_nbs_calendar_handles_merged_month_cells(self):
        tail = "".join(f"<td>{day}/五</td>" for day in range(22,31))
        page = calendar.SchedulePage(f"""<table>
          <tr><td>4</td><td>采购经理指数月度报告</td><td>31/六</td><td rowspan="2">……</td>
              <td>4/三 注5<br>31/二</td>{tail}</tr>
          <tr>{"<td>9:30</td>"*11}</tr>
          <tr><td>11</td><td>社会消费品零售总额月度报告</td><td>19/一</td><td rowspan="2">……</td>
              <td>16/一</td>{tail}</tr>
          <tr>{"<td>10:00</td>"*11}</tr></table>""")
        rows = list(calendar.nbs_events(page,2026,"https://www.stats.gov.cn/sj/fbrc/"))
        march = [(r["at"],r["period"]) for r in rows if r["at"].startswith("2026-03")]
        self.assertEqual(march,[("2026-03-04T09:30:00+08:00","2026 年 2 月"),
                                ("2026-03-31T09:30:00+08:00","2026 年 3 月"),
                                ("2026-03-16T10:00:00+08:00","2026 年 1–2 月")])

    def test_bea_full_schedule_preserves_published_links(self):
        page = calendar.SchedulePage("""<table>
          <tr><th>Year 2026</th><th></th><th>Release</th><th></th></tr>
          <tr><td>September 30 8:30 AM</td><td>N ews</td><td>GDP (Third Estimate), 2nd Quarter 2026</td>
              <td><a href="/news/2026/gdp">View</a></td></tr>
          <tr><td>November 25 8:30 AM</td><td>N ews</td><td>Personal Income and Outlays, October 2026</td><td></td></tr>
          </table>""")
        gdp, pce = calendar.us_events(page,2026,calendar.BEA_FULL)
        self.assertEqual((gdp["at"],gdp["period"],gdp["release_url"]),
                         ("2026-09-30T20:30:00+08:00","2026 年二季度 · 三次估计","https://www.bea.gov/news/2026/gdp"))
        self.assertEqual(pce["period"],"2026 年 10 月")
        self.assertNotIn("release_url",pce)

    def test_release_values_keep_frequency_and_release_period(self):
        cn = "2026年10月份，全国居民消费价格同比上涨0.7%。10月份，全国居民消费价格环比持平。"
        self.assertEqual(releases.chinese_points("cn_cpi","2026 年 10 月",cn)[:2],
                         [{"label":"同比","value":0.7,"unit":"%"},{"label":"环比","value":0.0,"unit":"%"}])
        ppi = "2026年3月份，全国工业生产者出厂价格同比由上月下降0.9%转为上涨0.5%；环比上涨1.0%。"
        self.assertEqual([m["value"] for m in releases.chinese_points("cn_ppi","2026 年 3 月",ppi)],[0.5,1.0])
        retail = "1—10月份，社会消费品零售总额416464亿元，同比增长1.0%。10月份，社会消费品零售总额46463亿元，同比增长0.4%。"
        self.assertEqual([m["value"] for m in releases.chinese_points("cn_retail","2026 年 10 月",retail)],[46463,0.4])
        self.assertFalse(releases.chinese_points("cn_retail","2026 年 8 月",retail))
        pce = ("From the preceding month, the PCE price index for September increased 0.5 percent. "
               "Excluding food and energy, the PCE price index increased 0.3 percent. "
               "From the same month one year ago, the PCE price index for September increased 3.6 percent. "
               "Excluding food and energy, the PCE price index increased 3.1 percent from one year ago.")
        self.assertEqual([m["value"] for m in releases.english_points("us_pce","2026 年 9 月",pce)],[0.5,3.6,0.3,3.1])

    def test_alfred_uses_published_vintage_and_omits_missing_comparison(self):
        def download(url):
            series = url.split("id=")[1].split("&")[0]
            return f"observation_date,{series}_20261110\n2026-09-01,100\n2026-10-01,100.4\n"
        with patch.object(releases,"download",side_effect=download):
            run_at = datetime.fromisoformat("2026-11-10T21:30:00+08:00")
            data = releases.alfred_result("us_cpi","2026 年 10 月",run_at)
        self.assertEqual([(m["label"],m["value"]) for m in data["metrics"]],
                         [("CPI 环比（季调）",0.4),("核心 CPI 环比（季调）",0.4)])
        self.assertIn("vintage_date=2026-11-10",data["source_url"])

    def test_levels_use_quarter_release_vintage_and_original_units(self):
        row = {"indicator":"us_gdp","period":"2026 年三季度 · 初值","at":"2026-10-29T20:30:00+08:00"}

        def download(url):
            self.assertIn("vintage_date=2026-10-29&cosd=2026-07-01&coed=2026-07-01",url)
            if "id=GDP&" in url:
                return "observation_date,GDP_20261029\n2026-07-01,33010.036\n"
            return "observation_date,GDPC1_20261125\n2026-07-01,24611.077\n"

        with patch.object(releases,"download",side_effect=download):
            levels = releases.us_release_levels(row)
        self.assertEqual([(m["label"],m["value"],m["unit"]) for m in levels],
                         [("名义 GDP",33010.036,"十亿美元")])

    def test_price_reference_levels_chain_months_and_do_not_fill_a_gap(self):
        rows = [{"indicator":"cn_ppi","period":period,"release_data":{
            "metrics":[{"label":"环比","value":change,"unit":"%"}],"source_url":"https://www.stats.gov.cn/"}}
                for period,change in (("2025 年 11 月",0.2),("2025 年 12 月",1),("2026 年 1 月",-1),("2026 年 3 月",2))]
        releases.collect_release_levels(rows)
        self.assertEqual(rows[0]["release_levels"][0]["value"],100)
        self.assertAlmostEqual(rows[2]["release_levels"][0]["value"],99.99)
        self.assertIn("估算",rows[2]["release_levels"][0]["basis"])
        self.assertNotIn("release_levels",rows[3])

    def test_release_analysis_can_use_only_the_news_for_its_own_record(self):
        source = {"id":"N1","url":"https://example.org/release","title":"消息"}
        inputs = {"R1":{"news":[source]},"R2":{"news":[]}}
        reading = {"summary":"核对本次数据的变化。","impact":"可能影响增长判断。","refs":["N1"]}
        value = {"items":{"R1":reading,"R2":{**reading,"refs":[]}}}
        self.assertEqual(calendar.validate_release_analysis(value,inputs)["items"]["R1"]["references"],[source])
        value["items"]["R2"]["refs"] = ["N1"]
        with self.assertRaises(ValueError):
            calendar.validate_release_analysis(value,inputs)

    def test_invalid_model_batch_is_split_and_valid_results_are_kept(self):
        events = [{"indicator":"cn_cpi","at":DAY+"T09:30:00+08:00","period":f"第{i}期",
                   "release_data":{"metrics":[{"label":"同比","value":i,"unit":"%"}]}} for i in (1,2)]
        output = {"events":events,"indicators":{"cn_cpi":{"country":"中国","name":"CPI"}}}
        sizes = []

        def ask(title, batch, key, prompt, validator, *, stage):
            self.assertEqual(stage,"economic_release")
            sizes.append(len(batch))
            if len(batch)>1:
                raise calendar.ModelFailure("invalid_analysis_invalid_json")
            return validator({"items":{batch[0]["id"]:{"summary":"本期消费价格小幅上升。",
                                                       "impact":"可继续观察分项变化。","refs":[]}}})

        with patch.object(calendar,"ask",side_effect=ask),patch.object(calendar,"news_for_release",return_value=[]), \
             patch.object(calendar,"publish"),patch("builtins.print"):
            calendar.update_release_analysis(output,[],"unused",NOW,Path("unused.json"))
        self.assertEqual(sizes,[2,1,1])
        self.assertTrue(all(row.get("release_analysis",{}).get("summary") for row in events))

    def test_current_index_close_and_verified_industry_estimate(self):
        catalog = {"market":[{"id":"sh000001","name":"上证指数"}],
                   "sectors":[{"id":"801780.SI","name":"银行","taxonomy":"SW2021"}]}
        daily = {"bars":{"sh000001":{DAY:{"change_pct":-1}}, "801780.SI":{"2026-11-19":{"change_pct":12}}}}
        live = {"market":[{"id":"sh000001","quote_timestamp":DAY+"T14:50:00+08:00","change_pct":2}]}
        stocks = {"board_estimates":[{"id":"801780.SI","quote_timestamp":DAY+"T15:00:00+08:00",
                                     "estimate_phase":"close","change_pct":3}]}
        data = insights.headline_inputs(NOW, daily, live, stocks, catalog)
        self.assertEqual((data["indices"][0]["change_pct"], data["indices"][0]["basis"]), (-1,"正式收盘"))
        self.assertEqual((data["industries"][0]["change_pct"], data["industries"][0]["basis"]), (3,"盘后权重股估算"))
        self.assertEqual(insights.breadth([{"change_pct": .0001},{"change_pct": 0},{"change_pct": -.015}]),
                         {"up":1,"down":1,"flat":1})
        daily["bars"]["801780.SI"][DAY] = {"change_pct":1}
        data = insights.headline_inputs(NOW, daily, live, stocks, catalog)
        self.assertEqual((data["industries"][0]["change_pct"], data["industries"][0]["basis"]), (1,"正式收盘"))

    def test_theme_payload_binds_each_impact_to_its_own_article(self):
        inputs = {"A1":("first", {"E0001":"生猪供应下降。"}, {}), "A2":("second", {"E0001":"区域降雨增加。"}, {})}
        names = {"885573.TI":"猪肉"}
        row = {"id":"A1","tone":"neutral","impacts":[{"code":"885573.TI","direction":"positive",
                "reason":"供应变化影响猪价。","evidence":["E0001"]}]}
        value = {"items":[row, {"id":"A2","tone":"neutral","impacts":[]}]}
        validated = insights.validate_themes(value, inputs, names)["items"]
        self.assertEqual(validated["A1"]["impacts"][0]["evidence"], ["生猪供应下降。"])
        self.assertEqual(validated["A2"]["impacts"], [])
        row["impacts"][0]["evidence"] = ["E0002"]
        with self.assertRaises(ValueError):
            insights.validate_themes(value, inputs, names)
        with self.assertRaises(ValueError):
            insights.validate_themes({"items": [value["items"][1]]}, inputs, names)

    def test_supplemental_queue_accepts_provider_ids_and_excludes_prior_days(self):
        with TemporaryDirectory() as folder:
            state = Path(folder)
            (state/"news").mkdir()
            with closing(sqlite3.connect(state/"news/news.sqlite3")) as db, db:
                db.execute("CREATE TABLE articles(id TEXT,day TEXT,published TEXT,payload TEXT)")
                entries = [
                    ("stock-api-news-2feb07a48c601f5ac777b8a9", DAY, "official", "14:50"),
                    ("story_yesterday", "2026-11-19", "official", "14:50"),
                    ("story_rumor", DAY, "rumor", "14:50"),
                    ("story_future", DAY, "reliable", "16:50"),
                ]
                for ident, day, source, clock in entries:
                    stamp = day + "T" + clock + ":00+08:00"
                    db.execute("INSERT INTO articles VALUES (?,?,?,?)",
                               (ident,day,stamp,json.dumps({"published_at":stamp,"credibility":source})))
            with patch.object(insights,"STATE",state):
                self.assertEqual([ident for ident,_ in insights.eligible_news(NOW)], [entries[0][0]])
