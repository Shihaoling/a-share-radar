"""Offline exercises of the two digest paths, the evidence and delivery ledger."""
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

if sys.platform == "win32":
    raise unittest.SkipTest("Cloud workers require POSIX locks")

with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"),*sys.path]):
    import cloud_news as news
    import company_announcements as announcements
    import news_context as context
    import news_health as health
    from news_signals import urgent

NOW = datetime.fromisoformat("2026-12-19T12:05:00+08:00")
DAY = NOW.date().isoformat()


def wire(ident, title=None, *, at=NOW, source="cls", body=None):
    title = title or "市场动态第"+ident+"条"
    return dict(id=ident,title=title,source_id="stock_api:"+source,source="快讯来源",provider="stock_api",
                full_text=body or (title+"。本次披露的适用范围限于首批试点。"),
                published_at=at.isoformat(),first_seen_at=at.isoformat())


def filing(ident, title=None, code=None):
    return dict(id=ident,code=code or "600001.SH",name="样例公司",date=DAY,
                title=title or "第"+ident+"次会议决议公告",url="https://www.sse.com.cn/"+ident)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        self.now = NOW
        stack.enter_context(patch.multiple(news,STATE=self.root,OUTPUT=self.root/"out",secret=lambda _: "local"))
        for module in (news,context,announcements):
            stack.enter_context(patch.object(module,"shanghai_now",side_effect=lambda:self.now))
        self.db = news.db_open()
        self.addCleanup(self.db.close)

    def stored(self):
        return json.loads(self.db.execute("SELECT payload FROM digests WHERE day=?",(DAY,)).fetchone()[0])

    def summary(self):
        return health.delivery_summary(self.root,DAY)

    def admit(self, item, *, repair=False):
        with self.db:
            news.observe_candidates(self.db,[item],self.now.timestamp(),repair=repair)
            self.assertEqual(news.admit(self.db,item),1)

    def checked(self, article, config, key, **args):
        self.assertEqual(args["stage"],"news_digest")
        guide = article["digest_articles"][0]
        ref = (guide["new_ids"] or guide["allow_news"])[0]
        return args["validator"]({"summary":"本期以公布的最新信息为准。",
            "global_events":[{"text":"本期已确认试点范围。","article_ids":[ref]}],
            "positives":[],"risks":[],"watch":[],"policy_refs":guide["allow_policies"][:1]})

    def test_only_new_material_and_current_evidence_are_sent(self):
        for i in range(24):
            at = NOW-timedelta(days=int(i>=12),hours=-5 if i>=12 else 0,minutes=i%12)
            self.admit(wire(str(i),f"美联储公布第{i}批会议材料和详细记录",at=at))
        docs = [dict(date=DAY,title=f"政策 {i}",stage="征求意见",source="主管部门",excerpt="附条件的政策节选。"*12,
                     url="https://gov.example.test/"+str(i)) for i in range(8)]
        with patch.object(news,"official_policy_context",return_value=docs), \
             patch.object(news,"infer_article",side_effect=self.checked) as infer:
            news.update_digest(self.db,"",DAY)
            first = self.stored()
            self.assertEqual(first["policy_sources"],docs[:1])
            self.assertEqual(len(first["article_ids"]),24)
            self.assertEqual(first["article_count"],12)
            cited = first["global_events"][0]["article_ids"][0]
            self.now += timedelta(minutes=2)
            # Neither elapsed time nor a source returning the same record is new material.
            self.assertEqual(news.save_article(self.db,wire("0")),0)
            news.update_digest(self.db,"",DAY)
            self.assertEqual(self.stored(),first)
            self.assertEqual(infer.call_count,1)
            docs[4] = {**docs[4],"stage":"正式实施"}
            addition = wire("latest","美联储更正利率决议，利率维持不变",at=self.now)
            self.admit(addition)
            news.update_digest(self.db,"",DAY)
            sent = infer.call_args.args[0]
            rows = sent["digest_articles"]
            guide = rows[0]
            self.assertNotIn("gov.example",sent["full_text"])
            self.assertEqual(guide["allow_policies"],["P1","P5"])
            self.assertEqual([r["summary"] for r in rows[1:]],[addition["full_text"]])
            self.assertEqual([r["id"] for r in rows[1:]],guide["new_ids"])
            self.assertLessEqual(len(guide["background"]),3)
            self.assertEqual({row[1][:10] for row in guide["background"]},{"2026-12-18",DAY})
            self.assertIn(guide["global_events"][0]["article_ids"][0],guide["allow_news"])
            second = self.stored()
            self.assertEqual(second["global_events"][0]["article_ids"],["latest"])
            self.assertIn(cited,second["article_ids"])
            self.assertEqual(second["article_count"],13)
            self.assertLess(len(second["article_ids"]),len(first["article_ids"]))
            sizes = self.db.execute("SELECT original_chars,sent_chars FROM news_digest_cost ORDER BY stamp").fetchall()
            self.assertLess(sizes[-1][1],sizes[-1][0]//2)
            self.assertEqual(self.summary()["brief"]["updates"],2)
            self.assertEqual(self.summary()["brief"]["fresh"],13)
            with self.assertRaisesRegex(ValueError,"ungrounded_policy"):
                infer.call_args.kwargs["validator"]({"policy_refs":["P2"]})
            with self.assertRaisesRegex(ValueError,"ungrounded_evidence"):
                infer.call_args.kwargs["validator"]({"watch":[{"text":"越界","article_ids":["N25"]}]})
            # A prior citation which is no longer verifiable cannot support the lead.
            with self.db:
                self.db.execute("DELETE FROM articles WHERE id='latest'")
            self.now += timedelta(minutes=2)
            self.admit(wire("another",at=self.now))
            news.update_digest(self.db,"",DAY)
            self.assertIsNone(infer.call_args.args[0]["digest_articles"][0]["previous_summary"])

    def test_routine_digest_effort_never_covers_policy_changes_or_important_releases(self):
        docs=[]
        with patch.object(news,"official_policy_context",return_value=docs), \
             patch.object(news,"infer_article",side_effect=self.checked) as infer:
            for n,light in enumerate((False,True,False,False)):
                self.now+=timedelta(minutes=1)
                if n==3:
                    docs.append(dict(title="财政部发布办法",stage="正式实施",url="https://example.test/a"))
                self.admit(wire(str(n),"中国人民银行宣布降准并实施新的政策" if n==2 else None,at=self.now))
                news.update_digest(self.db,"",DAY)
                self.assertEqual(infer.call_count,n+1)
                self.assertEqual(infer.call_args.args[1]["routine_digest"],light,n)
                self.assertEqual(self.stored()["article_count"],n+1)

    def test_failure_never_moves_success_watermark_and_concurrent_arrival_is_not_lost(self):
        self.admit(wire("initial"))
        with patch.object(news,"infer_article",side_effect=self.checked):
            news.update_digest(self.db,"",DAY)
        self.now += timedelta(minutes=1)
        self.admit(wire("second",at=self.now))
        before = self.stored(),news.checkpoint(self.db,"digest_context:"+DAY),self.summary()["brief"]
        with patch.object(news,"infer_article",side_effect=news.ModelFailure("http_429",60)):
            with self.assertRaises(news.ModelFailure):
                news.update_digest(self.db,"",DAY)
        self.assertEqual((self.stored(),news.checkpoint(self.db,"digest_context:"+DAY),self.summary()["brief"]),before)
        def during(*args,**kwargs):
            self.now += timedelta(seconds=1)
            self.admit(wire("arriving",at=self.now))
            return self.checked(*args,**kwargs)
        with patch.object(news,"infer_article",side_effect=during):
            news.update_digest(self.db,"",DAY)
        self.assertEqual(self.stored()["article_count"],2)
        self.assertEqual(list(news.digest_inputs(self.db,DAY,self.now.isoformat())[1]),["arriving"])

    def test_late_overnight_burst_is_drained_first_without_rewriting_prior_day(self):
        self.admit(wire("earlier"))
        with patch.object(news,"infer_article",side_effect=self.checked) as infer:
            news.update_digest(self.db,"",DAY)
            self.now += timedelta(minutes=10)
            yesterday = NOW-timedelta(hours=13)
            self.admit(wire("repaired","美国商务部公布出口管制规则",at=yesterday),repair=True)
            self.assertIsNone(news.pending_digest_day(self.db,DAY,self.now.isoformat()))
            for i in range(13):
                self.admit(wire(f"late{i:02}","美国商务部公布第"+str(i)+"批出口管制规则",at=yesterday))
            self.assertEqual(news.pending_digest_day(self.db,DAY,self.now.isoformat()),DAY)
            self.assertTrue(news.analyze(self.db,self.now,4))
            self.assertEqual(infer.call_count,2)
            self.assertEqual(len(infer.call_args.args[0]["digest_articles"][0]["new_ids"]),12)
            self.now += timedelta(minutes=1)
            self.assertTrue(news.analyze(self.db,self.now,4))
            self.assertEqual(len(infer.call_args.args[0]["digest_articles"][0]["new_ids"]),1)
            self.assertEqual(self.stored()["article_count"],1)
            self.assertEqual(self.db.execute("SELECT count(*) FROM news_delivery WHERE included IS NOT NULL").fetchone()[0],14)
            self.assertIsNone(news.pending_digest_day(self.db,DAY,self.now.isoformat()))
            self.assertFalse(self.db.execute("SELECT day FROM digest_members WHERE day<?",(DAY,)).fetchall())

    def test_important_decision_beats_an_ordinary_full_queue_and_backfill(self):
        for i in range(28):
            self.admit(wire(str(i),at=NOW-timedelta(minutes=i+1)))
        self.admit(wire("archive",at=NOW-timedelta(days=1))|{"llm_analysis":{"status":"ready"}})
        self.admit(wire("urgent","人民银行公布降准实施方案"))
        news.set_checkpoint(self.db,"last_digest_day",DAY)
        self.db.commit()
        with patch.object(news,"infer_article",side_effect=self.checked) as infer:
            self.assertTrue(news.analyze(self.db,self.now,4))
            self.assertEqual(infer.call_count,1)
            self.assertEqual(self.stored()["global_events"][0]["article_ids"],["urgent"])
            self.assertEqual(self.stored()["article_count"],24)
        self.assertFalse(urgent(wire("x","机构预计下周美联储或将降息")))
        self.assertTrue(urgent(wire("x","美联储否认下周降息传闻")))
        self.assertTrue(urgent(wire("x","英伟达CEO谈出口管制")))
        self.assertFalse(self.db.execute("SELECT analyzed FROM articles WHERE id='urgent'").fetchone()[0])

    def test_alerts_require_two_successful_rounds_and_clear_on_delivery(self):
        source = "10jqka"
        published = wire("sensitive-id",source=source,at=NOW-timedelta(minutes=33))
        waiting = wire("private-id",source=source,at=NOW-timedelta(minutes=32))
        self.admit(published)
        with self.db:
            news.observe_candidates(self.db,[waiting],NOW.timestamp())
        def poll(delta):
            self.now = NOW+timedelta(minutes=delta)
            with self.db:
                health.round_completed(self.db,source,self.now,self.now.timestamp()+1,1,0,[waiting])
        poll(0)
        poll(0)
        self.assertEqual(self.summary()["alerts"],[])
        with self.db:
            news.poll_receipt(self.db,source,NOW+timedelta(minutes=1),None,0,0,failed=True)
        poll(10)
        alerts = self.summary()["alerts"]
        self.assertEqual([(a["kind"],a["rounds"]) for a in alerts],[("queue",2)])
        poll(20)
        self.assertEqual([(a["kind"],a["rounds"]) for a in self.summary()["alerts"]],[("file",2),("queue",3)])
        with self.db:
            news.admit(self.db,waiting)
        news.publish_news(self.db)
        data = self.summary()
        self.assertEqual(data["alerts"],[])
        self.assertNotIn("private-id",json.dumps(data))
        stats = data["by_session"][0]
        self.assertEqual((stats["polls"],stats["projected"],stats["session"]),(3,2,"weekend"))
        self.assertEqual(stats["arrival"],{"n":2,"median":1950,"p90":1980})
        self.assertEqual(stats["admission"]["p90"],1200)
        self.assertEqual(stats["file"]["p90"],1200)
        self.assertEqual(stats["digest"],{"n":0,"median":None,"p90":None})

    def test_legacy_database_reports_measured_sessions_only(self):
        self.assertEqual(self.summary(),{})
        with self.db:
            for table in ("news_rounds","news_digest_cost","news_waiting_delivery"):
                self.db.execute("DROP TABLE "+table)
        for i,hours in enumerate((2,18,26,29)):
            self.now = NOW-timedelta(hours=hours)
            self.admit(wire(str(i),at=self.now),repair=i==3)
        rows = self.summary()["by_session"]
        self.assertEqual({r["session"] for r in rows},{"trading","weekend","off_hours"})
        self.assertTrue(all(r["polls"] is None and r["admitted"]==1 for r in rows))
        with TemporaryDirectory() as folder:
            self.assertEqual(health.delivery_summary(folder,DAY),{})
            self.assertFalse(list(Path(folder).iterdir()))

    def test_prior_date_source_receipt_uses_same_window_as_file_alarm(self):
        # Received on the 16th, released on the 15th, outside the latest 400 on the 19th.
        self.now=NOW.replace(day=16,hour=1,minute=0)
        self.admit(wire("overnight",at=self.now-timedelta(hours=19)))
        self.admit(wire("repair",at=self.now-timedelta(hours=20)),repair=True)
        with self.db:
            for k in (1,2):
                current=self.now+timedelta(minutes=k)
                health.round_completed(self.db,"cls",current,current.timestamp()+1,1,0)
            for i in range(400):
                news.save_article(self.db,wire("fresh"+str(i),at=NOW-timedelta(seconds=i)))
        self.assertEqual(self.summary()["alerts"][0]["pending"],1)
        def previously_received():
            news.publish_news(self.db)
            packet=json.loads((self.root/"out/news.json").read_bytes())
            return {r["id"]:r["published_at"][:10] for r in packet["recent_articles"]}
        self.now=NOW.replace(hour=23,minute=57)
        self.assertEqual(previously_received(),{"overnight":"2026-12-15"})
        self.assertFalse(self.summary()["alerts"])
        self.now+=timedelta(minutes=4)
        items=previously_received()
        self.assertEqual(items["overnight"],"2026-12-15")
        self.assertNotIn("repair",items)
        self.now+=timedelta(minutes=7)
        self.assertNotIn("overnight",previously_received())

    def test_late_arrivals_get_a_real_file_window_but_only_confirmed_inputs_get_a_badge(self):
        with self.db:
            for i in range(402):
                item = wire("newer"+str(i),at=NOW-timedelta(seconds=i))
                news.save_article(self.db,{**item,"full_text":""})
        self.admit(wire("delayed",at=NOW-timedelta(hours=2)))
        self.admit(wire("yesterday",at=NOW-timedelta(hours=13)))
        def published():
            news.publish_news(self.db)
            data = json.loads((self.root/"out/news.json").read_bytes())
            rows = data["articles"]+data["recent_articles"]
            self.assertEqual(len({r["id"] for r in rows}),len(rows))
            stamps = [r["published_at"] for r in rows]
            self.assertEqual(stamps,sorted(stamps,reverse=True))
            return {r["id"]:r for r in rows}
        first = published()
        self.assertEqual(len(first),402)
        self.assertIn("delayed",first)
        self.assertIn("yesterday",first)
        self.assertFalse(any("in_digest" in r for r in first.values()))
        self.assertEqual(self.summary()["by_session"][0]["projected"],2)
        self.now += timedelta(minutes=2)
        with patch.object(news,"infer_article",side_effect=self.checked) as infer:
            news.update_digest(self.db,"",DAY)
            second = published()
            self.assertTrue(second["delayed"]["in_digest"])
            self.assertNotIn("in_digest",second["yesterday"])
            self.now += timedelta(minutes=9)
            third = published()
            self.assertNotIn("yesterday",third)
            self.assertTrue(third["delayed"]["in_digest"])  # Citation outlives the extra ten minutes.
            news.update_digest(self.db,"",DAY)
            self.assertEqual(infer.call_count,1)

    def test_policy_releases_have_priority_even_during_a_single_topic_burst(self):
        important = [wire(f"r{i}",f"央行宣布第{i}次降准，适用于分支机构存款准备金。") for i in range(6)]
        ordinary = wire("normal","美国公布第2批次进出口总值1亿元，同比增长5%。")
        for item in [*important,ordinary]:
            score,item["category"] = context.classify(item)
        ranked = context.rank_candidates([(9,i) for i in important]+[(10,ordinary)],[],[],NOW)
        self.assertEqual([i["id"] for i in ranked[:6]],[i["id"] for i in important])
        self.assertTrue(all(urgent(i) for i in important))
        self.assertTrue(urgent(wire("fx","国家外汇管理局发布跨境贸易政策新规")))
        self.assertIsNone(context.classify(wire("rumor","未经证实的消息称央行宣布降息")))

    def test_budget_is_shared_across_channels_and_falls_back_on_pressure(self):
        at = NOW.timestamp()
        normal = {"fresh":True,"interval":{"start":at-12000,"end":at+6000,"remaining":85}}
        for plan,slots,expected in [
                (None,{},4),({"fresh":False},{},4),({**normal,"weekly":{"remaining":20}},{"stream":True},4),
                ({**normal,"recent":{"drop":12}},{"stream":True},4),
                (normal,{"digest":True,"briefs":True},6),
                (normal,{"digest":True,"stream":True},8),
                (normal,{"digest":True,"stream":True,"batch":True},12)]:
            with patch.object(context,"read_plan",return_value=plan),patch.object(context,"allowance",return_value=slots):
                self.assertEqual(context.intake_limit(NOW),expected)
        self.assertEqual(context.capacity(4,9,8,[wire("urgent","美联储加息决议")]),0)
        self.assertEqual(context.capacity(12,0,1,[]),6)
        self.assertEqual(context.capacity(12,7,5,[wire("u","白宫宣布关税")]*5),5)
        rows = [dict(title=f"财政部发布财政政策第{i}项，明确补贴政策的边界，惠及消费市场。",
                     content=f"财政部发布财政政策第{i}项，明确补贴政策的边界，惠及消费市场。",
                     datetime=NOW.strftime("%Y-%m-%d %H:%M:%S")) for i in range(16)]
        provider = Mock(return_value=rows)
        with patch.object(context,"intake_limit",side_effect=[12,4]):
            self.assertEqual(context.collect(self.db,NOW,provider,"")["added"],9)
            self.now += timedelta(minutes=2)
            self.assertEqual(context.collect(self.db,self.now,provider,"")["added"],0)
        self.assertEqual(provider.call_count,2)
        self.assertEqual(news.checkpoint(self.db,"context_spent").split("|")[1],"9")
        earlier = wire("first","美国商务部公布出口规则")
        for title in ("更正，美国商务部尚未公布出口规则","美国商务部公布第3轮出口规则"):
            self.assertFalse(context.repeated(context.signature(earlier),context.signature({**earlier,"title":title})))


class DisclosureTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.state = {}
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(announcements,"shanghai_now",side_effect=lambda:self.now))
        self.infer = stack.enter_context(patch.object(announcements,"infer_article",side_effect=self.checked))

    def checked(self, article, config, key, *, prompt, stage, validator):
        self.assertEqual(stage,"announcement_digest")
        self.assertEqual(article["input_scope"],"selected_announcement_titles")
        self.assertFalse(any("url" in r or "full_text" in r for r in article["digest_articles"]))
        ref = article["digest_articles"][0]["id"]
        return validator({"summary":"本期披露有更新。","items":[{"text":"相关事项已有披露。","ids":[ref]}]})

    def refresh(self, items):
        self.state["rows"] = items
        return announcements.refresh_digest(DAY,items,"",self.now,self.state)

    def test_title_digest_tracks_delta_revisions_and_evidence_separately(self):
        old = [filing(str(i)) for i in range(50)]
        first = self.refresh(old)
        self.assertEqual((first["input_count"],first["new_count"],first["sampled_new"]),(45,50,45))
        self.assertEqual(len(self.state["digest_seen_ids"]),50)
        self.assertEqual(len(self.state["digest_input_ids"]),45)
        public = announcements.make_public({DAY:self.state},DAY,NOW)
        self.assertNotIn("digest_title_keys",public)
        self.assertEqual(sum(row.get("in_digest",False) for row in public["announcements"]),45)
        self.assertFalse(public["announcements"][-1].get("in_digest"))
        self.now += timedelta(minutes=10)
        mirror = filing("duplicate",old[0]["title"])
        old[2]["published_at"] = self.now.isoformat()
        old = [mirror,*reversed(old)]
        self.assertEqual(self.refresh(old),first)
        self.assertEqual(self.infer.call_count,1)
        self.assertIn("duplicate",self.state["digest_seen_ids"])
        self.assertNotIn("duplicate",self.state["digest_input_ids"])
        addition = filing("new","终止本次重大资产重组")
        current = [*old,addition,filing("co",mirror["title"],"600002.SH")]
        second = self.refresh(current)
        sample = self.infer.call_args.args[0]["digest_articles"]
        self.assertEqual([r["id"] for r in sample],["new","co","0"])
        self.assertEqual(sample[-1]["role"],"背景")
        self.assertEqual((second["input_count"],second["new_count"],second["covered_count"]),(3,2,47))
        self.assertEqual(second["generated_at"],self.now.isoformat())
        with self.assertRaisesRegex(ValueError,"invalid_announcement_references"):
            self.infer.call_args.kwargs["validator"]({"summary":"越界","items":[{"text":"未发送","ids":["48"]}]})
        addition["title"] = "更正，重大资产重组仍在筹划中"
        self.now += timedelta(minutes=10)
        self.infer.side_effect = announcements.ModelFailure("http_429",60)
        self.assertEqual(self.refresh(current),second)
        self.assertIsNone(announcements.make_public({DAY:self.state},DAY,self.now)["digest"])
        self.assertEqual(self.refresh(current),second)
        self.assertEqual(self.infer.call_count,3)
        self.now += timedelta(minutes=1)
        self.infer.side_effect = self.checked
        third = self.refresh(current)
        self.assertEqual((third["input_count"],third["new_count"],third["covered_count"]),(1,1,47))
        self.assertEqual(self.infer.call_args.args[0]["digest_articles"][0]["title"],addition["title"])

    def test_disclosures_between_request_and_commit_are_kept_for_next_update(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            private = root/"announcements.json"
            public = root/"public.json"
            (root/"minimax-key").write_text("local")
            private.write_text(json.dumps({DAY:{"rows":[filing("first")],"checked_at":NOW.timestamp()}}))
            def on_arrival(*args,**kwargs):
                data = json.loads(private.read_bytes())
                data[DAY]["rows"].append(filing("late","披露当期业绩预告"))
                private.write_text(json.dumps(data))
                return self.checked(*args,**kwargs)
            self.infer.side_effect = on_arrival
            announcements.summarize_announcements(private,public,root,NOW)
            snapshot = json.loads(private.read_bytes())[DAY]
            self.assertEqual((len(snapshot["rows"]),snapshot["digest_input_ids"]),(2,["first"]))
            self.assertEqual(json.loads(public.read_bytes())["announcement_count"],2)
            self.infer.side_effect = self.checked
            self.now += timedelta(minutes=1)
            announcements.summarize_announcements(private,public,root,self.now)
            self.assertEqual(json.loads(private.read_bytes())[DAY]["digest_input_ids"],["first","late"])
            self.assertEqual(self.infer.call_args.args[0]["digest_articles"][0]["id"],"late")
            announcements.summarize_announcements(private,public,root,self.now)
            self.assertEqual(self.infer.call_count,2)
            # A revision to an input while the model is running invalidates this response.
            data = json.loads(private.read_bytes())
            data[DAY]["rows"].append(filing("third"))
            private.write_text(json.dumps(data))
            def corrected(*args,**kwargs):
                data[DAY]["rows"][-1]["title"] = "更正，当期业绩预告取消"
                private.write_text(json.dumps(data))
                return self.checked(*args,**kwargs)
            self.infer.side_effect = corrected
            announcements.summarize_announcements(private,public,root,self.now)
            self.assertEqual(json.loads(private.read_bytes())[DAY],data[DAY])
            self.infer.side_effect = self.checked
            announcements.summarize_announcements(private,public,root,self.now)
            self.assertEqual(self.infer.call_args.args[0]["digest_articles"][0]["title"],"更正，当期业绩预告取消")

    def test_migration_with_citations_trusts_only_verifiable_sample(self):
        self.state = {"digest":{"date":DAY,"generated_at":NOW.isoformat(),"input_count":45,
                     "summary":"旧摘要","items":[{"text":"证据","ids":["1"]}]},"digest_seen_ids":["1","2"]}
        self.refresh([filing("1"),filing("2"),filing("3")])
        self.assertEqual(self.state["digest_input_ids"],["1","3"])
        self.assertEqual(self.state["digest"]["covered_count"],2)
        self.assertEqual(self.state["digest"]["new_count"],1)


if __name__ == "__main__":
    unittest.main()
