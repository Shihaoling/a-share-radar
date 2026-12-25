"""The auxiliary source cannot alter original coverage or borrow source trust."""
from contextlib import ExitStack
from datetime import datetime,timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import cloud_news as news
import news_context as ctx
from pipeline.stock_api import _Failure

NOW=datetime.fromisoformat("2026-12-13T16:04:34+08:00")


def record(text,when=NOW):
    return {"datetime":when.strftime("%Y-%m-%d %H:%M:%S"),"title":text,"content":text,"channels":""}


class Coverage(unittest.TestCase):
    def setUp(self):
        scope=ExitStack()
        self.addCleanup(scope.close)
        root=Path(scope.enter_context(tempfile.TemporaryDirectory()))
        scope.enter_context(patch.multiple(news,STATE=root,OUTPUT=root/"out"))
        self.db=news.db_open()
        self.addCleanup(self.db.close)
        with self.db:
            news.set_checkpoint(self.db,"coverage_end","2026-12-13T16:00:19+08:00")
        self.flag=root/"news"/"analyze.trigger"

    def test_classifier_policy_and_global_vs_issuer(self):
        for title,theme in [("中国人民银行公布货币政策执行报告，明确继续支持科技创新。","政策动向"),
                            ("美国上月非农就业人数增加20万人，前值略有修正。","经济数据"),
                            ("英伟达宣布下一代数据中心产品开始向客户批量交付。","产业动态"),
                            ("美国商务部正式公布新的半导体出口管制规则。","全球市场"),
                            ("欧英日央行，下周或集体加息，美国上月通胀同比2%。","全球市场"),
                            ("上交所网站披露，某企业拟举行科创板IPO网上路演。",None),
                            ("某公司股价连续十日低于面值，上交所发布终止上市风险提示。",None),
                            ("省委书记与企业负责人举行会谈，会上表示支持当地产业政策。",None),
                            ("指数盘中快讯，市场短线拉升，央行发布相关货币政策。",None)]:
            scored=ctx.classify({"title":title,"full_text":title})
            self.assertEqual(scored and scored[1],theme,title)

    def test_rotate_and_preserve_primary_trust_and_source(self):
        provider=Mock(return_value=[record("人民银行发布货币政策执行报告，明确融资政策支持条件。")])
        result=ctx.collect(self.db,NOW,provider,"")
        self.assertEqual(provider.call_count,1)
        self.assertEqual(result["added"],1)
        self.assertTrue(self.flag.exists())
        self.flag.unlink()
        item=ctx.current(self.db,"2026-12-13")[0]
        self.assertTrue(item["id"].startswith("channel-news-"))
        self.assertEqual(item["source_id"],"stock_api:10jqka")
        self.assertEqual(item["category"],"政策动向")
        projected=news.project_article(item["id"],json.dumps(item))
        self.assertEqual(projected["source"],"同花顺财经")
        self.assertEqual(projected["credibility"],"media")
        for i,next_name in enumerate(("wallstreetcn","sina","10jqka"),1):
            now=NOW+timedelta(minutes=i*10)
            self.assertEqual(ctx.collect(self.db,now,provider,"")["added"],0)
            self.assertEqual(provider.call_args.args[1]["src"],next_name)
            self.assertFalse(self.flag.exists())
        self.assertEqual(news.checkpoint(self.db,"coverage_end"),"2026-12-13T16:00:19+08:00")
        self.assertFalse(news.checkpoint(self.db,"collect_next_start"))

    def test_wrong_window_and_cooldowns_are_not_market_updates(self):
        rows=[record("央行发布货币政策报告，明确融资条件。",NOW+timedelta(minutes=1)),
              record("央行发布货币政策报告，明确融资条件。",NOW-timedelta(days=1)),{}]
        res=ctx.collect(self.db,NOW,lambda *args:rows,"")
        self.assertEqual(res["rejected"],3)
        self.assertFalse(news.checkpoint(self.db,"channel_ok:10jqka"))
        provider=Mock(side_effect=_Failure("rate_limited",900))
        self.assertEqual(ctx.collect(self.db,NOW,provider,"")["error"],"rate_limited")
        self.assertEqual(provider.call_count,1)
        self.assertTrue(news.checkpoint(self.db,"channel_retry:wallstreetcn"))
        self.assertEqual(news.checkpoint(self.db,"collect_retry"),"")
        self.assertFalse(self.flag.exists())
        book=Mock()
        book.should_defer.return_value=True
        self.assertTrue(ctx.collect(self.db,NOW,provider,"",book)["deferred"])
        self.assertEqual(provider.call_count,1)

    def test_more_frequent_rotation_keeps_one_call_and_four_stories_per_bucket(self):
        from model_progress import model_progress
        for minute,expected in ((1,2),(4,1),(7,1),(11,2)):
            now=NOW.replace(minute=minute)
            rows=[record(f"财政部发布财政政策第{minute*10+i}项，明确补贴政策的边界，惠及消费市场。",now-timedelta(minutes=45)) for i in range(6)]
            rows.append(record("中性消息，本次没有任何可用的主题。",now-timedelta(minutes=5)))
            provider=Mock(return_value=rows)
            result=ctx.collect(self.db,now,provider,"")
            provider.assert_called_once()
            self.assertEqual(result["added"],expected)
        self.assertEqual(len(ctx.current(self.db,"2026-12-13")),6)
        polls=model_progress(news.STATE,"2026-12-13")["news_polls"]
        self.assertEqual(len(polls),3)
        self.assertEqual(polls[0]["latest"],"2026-12-13T16:06:34+08:00")
        self.assertEqual((polls[0]["valid"],polls[0]["added"]),(7,2))
        self.assertNotIn("财政部",json.dumps(polls,ensure_ascii=False))

    def test_idle_places_go_to_earlier_channel_without_extra_calls_or_false_receipts(self):
        start=NOW.replace(minute=1)
        rows=[record(f"财政部发布财政政策第{i}项，明确补贴政策的边界，惠及消费市场。",start-timedelta(minutes=41)) for i in range(5)]
        provider=Mock(side_effect=[rows,[],[],[]])
        for minute,expected,carry in ((1,2,0),(5,1,1),(7,1,1),(11,1,1)):
            point=NOW.replace(minute=minute)
            with patch.object(ctx,"shanghai_now",return_value=point),patch.object(news,"shanghai_now",return_value=point):
                outcome=ctx.collect(self.db,point,provider,"")
            self.assertEqual((outcome["added"],outcome["from_waiting"]),(expected,carry))
        self.assertEqual(provider.call_count,4)
        items=ctx.current(self.db,"2026-12-13")
        self.assertEqual(len(items),5)
        self.assertTrue(all(item["source_id"]=="stock_api:10jqka" for item in items))
        self.assertEqual(json.loads(news.checkpoint(self.db,"poll_receipt:sina"))["added"],0)
        self.assertFalse(news.checkpoint(self.db,"context_waiting"))

    def test_late_source_can_use_an_idle_early_slot_without_a_second_request(self):
        at=NOW.replace(minute=47,second=22)
        earlier=at-timedelta(minutes=31)
        rows=[record(f"财政部发布政策第{i}项，明确补贴政策的边界，惠及消费市场。",earlier) for i in range(5)]
        source=Mock(side_effect=[rows,[],[]])
        with self.db:
            news.set_checkpoint(self.db,"context_spent",at.replace(minute=40,second=0).isoformat()+"|1")
        with patch.object(ctx,"next_channel",side_effect=["sina","10jqka","wallstreetcn"]), \
             patch.object(ctx,"intake_limit",return_value=4), \
             patch.object(ctx,"shanghai_now",return_value=at),patch.object(news,"shanghai_now",return_value=at):
            first=ctx.collect(self.db,at,source,"")
            self.assertEqual((first["added"],first["waiting"]),(3,2))
            self.assertEqual(len(ctx.current(self.db,at.date().isoformat())),3)
            self.assertEqual(len(self.db.execute("SELECT id FROM news_delivery WHERE admitted IS NULL").fetchall()),2)
            later=at+timedelta(minutes=4)
            with patch.object(news,"shanghai_now",return_value=later):
                second=ctx.collect(self.db,later,source,"")
            self.assertEqual((second["added"],second["from_waiting"]),(2,2))
            self.assertEqual(json.loads(news.checkpoint(self.db,"poll_receipt:10jqka"))["added"],0)
            self.assertEqual(self.db.execute("SELECT count(*) FROM news_delivery WHERE admitted-returned=240").fetchone()[0],2)
            self.assertFalse(ctx.collect(self.db,later+timedelta(minutes=4),source,"")["added"])
        self.assertEqual(source.call_count,3)
        self.assertEqual(len(ctx.current(self.db,at.date().isoformat())),5)
        self.assertFalse(news.checkpoint(self.db,"context_waiting"))

    def test_overflow_not_recopied_after_one_window_or_across_midnight(self):
        at=NOW.replace(minute=47,second=22)
        text="中国人民银行公布货币政策执行报告，明确继续支持科技创新。"
        pairs,_=ctx.candidates("sina",[record(text,at)],at-timedelta(hours=1),at,"")
        article=pairs[0][1]
        with self.db:
            news.observe_candidates(self.db,[article],at.timestamp())
        def saved(t):
            return ctx.carry_candidates(self.db,[article],t,t.replace(minute=t.minute//10*10,second=0).isoformat())
        self.assertTrue(saved(at))
        self.assertFalse(saved(at+timedelta(minutes=10)))
        self.assertFalse(saved(at.replace(hour=23,minute=57)))

    def test_priority_recency_and_intervening_duplicate(self):
        def rows(delta):
            return [record(f"财政部发布财政政策第{i}项，明确补贴政策的边界，惠及消费市场。",NOW-timedelta(minutes=delta)) for i in range(5)]
        other=record("美国商务部正式公布新的半导体出口管制规则。",NOW-timedelta(minutes=10))
        pairs,_=ctx.candidates("sina",rows(82)+[other],NOW.replace(hour=0),NOW,"")
        self.assertEqual(ctx.rank_candidates(pairs,[],[],NOW)[0]["category"],"全球市场")
        first=ctx.collect(self.db,NOW.replace(minute=1),lambda *args:rows(46),"")
        self.assertEqual(first["added"],2)
        record1=json.loads(news.checkpoint(self.db,"context_waiting"))
        article=record1["items"][0]
        with self.db:
            news.save_article(self.db,dict(article,id="already-collected",source_id="stock_api:cls"))
        ctx.collect(self.db,NOW.replace(minute=5),lambda *args:[],"")
        self.assertFalse(self.db.execute("SELECT 1 FROM articles WHERE id=?",(article["id"],)).fetchone())
        self.assertFalse(ctx.waiting_candidates(self.db,"2026-12-13T16:10:00+08:00"))
        self.assertEqual(news.checkpoint(self.db,"coverage_end"),"2026-12-13T16:00:19+08:00")

    def test_after_midnight_late_release_keeps_its_own_day(self):
        stamp=NOW.replace(hour=23,minute=39)
        now=stamp+timedelta(minutes=40)
        with self.db:
            news.set_checkpoint(self.db,"channel_ok:10jqka",stamp.isoformat())
        rows=[record("财政部印发有关消费补贴的新政策，明确补贴政策的边界，惠及消费市场。",stamp)]
        provider=Mock(return_value=rows)
        self.assertEqual(ctx.collect(self.db,now,provider,"")["added"],1)
        self.assertLessEqual(provider.call_args.args[1]["start_date"],"2026-12-13 23:39:34")
        self.assertEqual(len(ctx.current(self.db,"2026-12-13")),1)
        self.assertEqual(len(ctx.current(self.db,"2026-12-14")),0)
        self.assertEqual(news.checkpoint(self.db,"coverage_end"),"2026-12-13T16:00:19+08:00")

    def test_same_body_different_origins_and_numerical_revisions(self):
        news_text="央行发布货币政策，明确降低相关金融机构的融资成本，预计对市场长期资金供给产生积极作用。"
        one={"full_text":"财联社12月13日电，"+news_text+"新增30亿元。"}
        copy={"full_text":news_text+"新增30亿元。"}
        edited={"full_text":news_text+"新增31亿元。"}
        reversal={"full_text":news_text+"不新增30亿元。"}
        self.assertTrue(ctx.repeated(ctx.signature(one),ctx.signature(copy)))
        self.assertFalse(ctx.repeated(ctx.signature(one),ctx.signature(edited)))
        self.assertFalse(ctx.repeated(ctx.signature(one),ctx.signature(reversal)))

    def test_bounded_selection_does_not_overwrite_source(self):
        items=[record(f"财政部发布财政政策第{i}项，明确补贴政策的边界，惠及消费市场。") for i in range(7)]
        items.append(record("美国政府宣布将调整芯片关税政策，仍需具体方案出台。"))
        pool,rejected=ctx.candidates("sina",items,NOW.replace(hour=0),NOW,"")
        self.assertEqual(rejected,0)
        self.assertEqual(len(pool),8)
        selected=ctx.select(pool,[])
        self.assertEqual(len(selected),4)
        self.assertEqual({item["category"] for item in selected},{"全球市场","政策动向"})
        self.assertTrue(all(item["source"]=="新浪财经" for item in selected))
        self.assertTrue(all(item["full_text"] in [r["content"] for r in items] for item in selected))
