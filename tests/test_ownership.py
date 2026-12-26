"""Public disclosure guardrails: never turn a ranking, pass-through or interval into a trade."""
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy/tencent-preview"
sys.path.insert(0, str(DEPLOY))

import ownership as publish_cards
import ownership_collect as collect
import ownership_feeds as feeds
import ownership_indices as indices
import ownership_stocks as stocks
import research_ownership as answers
from research_assistant_skills import Published

TODAY = date(2026, 12, 26)
NOW = datetime(2026, 12, 26, 15, 30)
STOCK = "002146.SZ"
INDEX = "930050.CSI"


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def register(names):
    return stocks.register([{"name":name, "shares":shares, "pct":shares/100} for name,shares in names])


def history():
    return {
        "2026-09-30":{"notice":"2026-10-27","holders":register([
            ("甲公司",1800),("乙",1200),("香港中央结算有限公司",800),("丁",600)])},
        "2026-06-30":{"notice":"2026-08-22","holders":register([
            ("甲公司",1800),("丁",1300),("丙",950),("乙",900)])},
    }


class OwnershipData(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.out = self.root/"quote-output"
        self.cache = self.root/"private"
        self.cache.mkdir()
        self.store = Published(NOW,state=self.root,site=self.root)

    def table(self, key, rows):
        put(self.cache/(key+".json"),{"checked":str(TODAY),"rows":rows})

    def raw_events(self):
        self.table("trades",[
            dict(ts_code=STOCK,holder_name=person,begin_date="20261224",close_date="20261224",
                 change_vol=1499100,avg_price=0.45,in_de="IN",ann_date="20261225")
            for person in ("乙","丁","香港中央结算有限公司","甲公司子公司")])
        row = dict(zqdm="002146",jyrq="2026-12-24",ggxm="乙",gdxm="乙",gxlb="本人",
                   bdgs="149.91",bdjj=0.45,bdyy="竞价交易")
        self.table("sz",[row,dict(row,bdgs="-22",gxlb="配偶"),dict(row,bdgs=12,bdyy="股权激励")])
        return stocks.activities(self.cache,{STOCK},TODAY)

    def packet(self):
        events, checked = self.raw_events()
        return stocks.stock_packet(STOCK,"样本证券",history(),events,checked,{},[])

    def stock_chat(self):
        put(self.out/"ownership"/"stock"/(STOCK+".json"),self.packet())
        put(self.out/"equities/catalog.json",{"CN":[[STOCK,"样本证券"],["000001.SZ","平安银行"]]})
        put(self.out/"ownership/catalog.json",{"indices":[[INDEX,"中证A50",17],
            ["000510.SH","中证A500",41],["000001.SH","上证指数",9]]})

    def test_top_three_prior_match_not_limited_to_previous_three(self):
        p = self.packet()
        self.assertEqual(len(p["holders"]),3)
        self.assertEqual(p["concentration"],38)
        self.assertEqual(p["holders"][1]["previous_rank"],4)
        self.assertEqual(p["holders"][1]["delta"],300)
        self.assertTrue(p["holders"][2]["nominee"])
        self.assertNotIn("delta",p["holders"][2])
        self.assertEqual(len(p["events"]),1)
        self.assertEqual(p["events"][0]["name"],"乙")
        self.assertEqual(p["events"][0]["rank"],2)
        self.assertIn("2026-12-24",p["analysis"])

    def test_sz_in_10k_shares_merged_with_announced_volume(self):
        row, = self.packet()["events"]
        self.assertEqual(row["sources"],["sz","primary"])
        self.assertEqual(row["end"],"2026-12-24")
        self.assertEqual(row["notice"],"2026-12-25")
        self.assertTrue(row["daily"])
        self.assertEqual((row["change"],row["estimated"]),(1499100,674595.0))

    def test_directory_dates_are_trading_dates_not_recent_disclosure_dates(self):
        p=self.packet()
        event=p["events"][0]
        p["events"].extend([dict(event,start="2025-12-01",end="2025-12-01"),
                            dict(event,kind="rights"),dict(event,daily=False,start="2026-11-21"),
                            dict(event,kind="reported")])
        row,=list(publish_cards.daily_trades(p,TODAY))
        self.assertEqual((row["rank"],row["currency"],row["estimated"]),(2,"CNY",674595))
        self.assertEqual((row["date"],row["filed"]),("2026-12-24","2026-12-25"))
        self.assertFalse(list(publish_cards.daily_trades(p,date(2027,5,1))))

    def test_exchange_shares_not_lots_price_conflict_suppresses_money(self):
        record = dict(STOCK_TYPE="A股",CURRENCY_TYPE="人民币",NAME="张三",COMPANY_CODE="600001",
                      CHANGE_DATE="2026-12-10",FORM_DATE="2026-12-11",CHANGE_NUM="-5000",
                      CURRENT_AVG_PRICE="3.5",CHANGE_REASON="二级市场买卖")
        self.table("sh",[record,dict(record,CHANGE_REASON="股权激励"),dict(record,STOCK_TYPE="B股")])
        events,_ = stocks.activities(self.cache,{"600001.SH"},TODAY)
        row, = events["600001.SH","张三"]
        self.assertEqual(row["change"],-5000)
        self.assertEqual(stocks.combine([row],[])[0]["estimated"],17500)
        mismatch = dict(row,sources=["em"],price=4.5)
        combined, = stocks.combine([mismatch,row],[])
        self.assertTrue(combined["price_conflict"])
        self.assertNotIn("estimated",combined)

    def test_interval_not_distributed_nontrade_not_mislabelled(self):
        raw=dict(SECURITY_CODE="002146",HOLDER_NAME="乙",START_DATE="2026-11-25",END_DATE="2026-12-24",
                 NOTICE_DATE="2026-12-25",CHANGE_NUM_SYMBOL=-5.5425,DIRECTION="减持",MARKET="大宗交易",
                 TRADE_AVERAGE_PRICE=2.1)
        self.table("em",[raw,dict(raw,DIRECTION="增持"),dict(raw,START_DATE="2026-12-29")])
        events,_=stocks.activities(self.cache,{STOCK},TODAY)
        row,=events[STOCK,"乙"]
        interval,=stocks.combine([row],[])
        self.assertFalse(interval["daily"])
        self.assertEqual(interval["change"],-55425)
        self.assertEqual(interval["estimated"],116392.5)
        for title,kind in (("关于股东名称变更的公告","rename"),("关于国有股权无偿划转","transfer"),
                           ("关于回购注销部分股份的公告","capital")):
            item,=stocks.combine([dict(row,kind="reported",method="",sources=["primary"])],
                                 [{"date":row["notice"],"title":title}])
            self.assertEqual(item["kind"],kind)
            self.assertNotIn("estimated",item)
            if kind!="transfer":
                self.assertIsNone(item["change"])

    def test_report_conflicts_tied_third_and_unknown_register(self):
        self.assertFalse(register([("甲",5),("乙",4),(" 乙 ",3),("丙",2)]))
        self.assertFalse(register([("甲",7000),("乙",3000),("丙",500)]))
        same=register([("甲",5),("乙",4),("丙",3),("丁",3)])
        snap=stocks.snapshots({"2026-09-30":{"notice":"2026-10-25","holders":same}})
        self.assertTrue(snap["tie"])
        self.assertEqual(len(snap["holders"]),3)
        self.assertEqual(stocks.stock_packet(STOCK,"测试",{}, {},{},{},[])["holders"],[])

    def test_future_filing_or_other_reporting_period_never_leaks(self):
        def issuer(notice,day="20260930"):
            return [dict(ts_code=STOCK,holder_name=name,hold_amount=10-i,hold_ratio=2,end_date=day,ann_date=notice)
                    for i,name in enumerate(("甲","乙","丙"))]
        self.table("cn-20260930",issuer("20261227")+issuer("20261001","20260630"))
        self.assertFalse(stocks.registries(self.cache,{STOCK},TODAY))
        self.table("cn-20260930",issuer("20261020")+issuer("20261227"))
        self.assertEqual(stocks.registries(self.cache,{STOCK},TODAY)[STOCK]["2026-09-30"]["notice"],"2026-10-20")

    def test_issuer_match_and_rank_for_exceptional_listing(self):
        rows=[dict(SECUCODE=STOCK,REPORT_TYPE="首发上市",END_DATE="2026-10-18",NOTICE_DATE="2026-10-16",
                   HOLDER_NAME=s,HOLD_NUM=30-i,HOLD_RATIO=10,RANK=i+1) for i,s in enumerate("甲乙丙")]
        def read(*a):
            return {"result":{"data":rows}}
        args=STOCK,"2026-09-30","2026-10-18",TODAY,read
        self.assertTrue(stocks.verify_register(*args)["ipo"])
        rows[0]["RANK"]=3
        self.assertFalse(stocks.verify_register(*args))
        rows[0].update(RANK=1,SECUCODE="000001.SZ")
        self.assertFalse(stocks.verify_register(*args))

    def test_hk_disclosed_classes_and_unequal_denominators(self):
        one=dict(HOLDER_NAME="某机构",SHARES_TYPE="A类股份",TOTAL_SHARES=300,TOTAL_SHARES_RATIO=30)
        two=dict(one,SHARES_TYPE="B类股份",TOTAL_SHARES=200,TOTAL_SHARES_RATIO=20)
        parent=dict(one,HOLDER_NAME="某集团",TOTAL_SHARES=300)
        owners,_=stocks.hong_kong([one,two,parent,one])
        self.assertEqual(len(owners),2)
        self.assertEqual((owners[0]["shares"],owners[0]["pct"]),(500,50))
        a,_=stocks.hong_kong([one,dict(two,TOTAL_SHARES_RATIO=55)])
        self.assertIsNone(a[0]["pct"])
        self.assertFalse(stocks.hong_kong([one,dict(one,TOTAL_SHARES=100)])[0])
        packet=stocks.snapshots({"2026-09-30":{"notice":None,"holders":owners}},hk=True)
        self.assertIsNone(packet["concentration"])

    def test_hk_control_chain_and_verified_currency_only(self):
        rec=dict(SECUCODE="00177.HK",HOLDER_NAME="某机构",CHANGE_SHARES=3000,AFTER_HOLD_SHARES=13000,
                 POSITION_TYPE="L",ACT="你买入了股份",HOLDER_TYPE="实益拥有人",
                 EVENT_DATE="2026-12-10",EXCHANGE_AVERAGE_PRICE=8.2)
        self.table("di",[rec,dict(rec,HOLDER_NAME="某集团",HOLDER_TYPE="你所控制的法团的权益"),
                         dict(rec,POSITION_TYPE="S"),dict(rec,CHANGE_SHARES=-30)])
        def latest(name):
            events,_=stocks.activities(self.cache,{"00177.HK"},TODAY)
            item,=stocks.combine(events["00177.HK",name],[])
            return item
        self.assertEqual(latest("某集团")["kind"],"rights")
        self.assertNotIn("estimated",latest("某机构"))
        form=dict(code="00177.HK",event="2026-12-10",name="某机构",change=3000,after=13000,price=8.2,
                  table="NSForm2",filed="2026-12-12")
        put(self.cache/"hkex.json",{"forms":{"CS20261212E00100":form}})
        row=latest("某机构")
        self.assertEqual((row["estimated"],row["currency"],row["filed"]),(24600,"HKD","2026-12-12"))
        self.assertIn("di.hkex.com.hk",row["url"])
        self.assertNotIn("estimated",latest("某集团"))
        put(self.cache/"hkex.json",{"forms":{"CS20261212E00100":dict(form,price=9)}})
        self.assertNotIn("estimated",latest("某机构"))

    def test_hkex_notice_strict_checks(self):
        from bs4 import BeautifulSoup
        import ownership_hkex as di
        sid="DA20261223E00298"
        vals=[f'<a href="NSForm3A.aspx?fn={sid}&amp;lang=ZH">{sid}</a>',"23/12/2026","","蔡東晨",
              "1101(L)","28,772,000(L)","HKD 8.2737","123,000,000(L)","","",""]
        def row(v):
            return BeautifulSoup("<tr>"+''.join('<td class="tbCell">'+c+"</td>" for c in v)+"</tr>","html.parser").tr
        k,table,serial=di.match_row(row(vals))
        self.assertEqual((table,serial),("NSForm3A",sid))
        v=dict(SerialNo=sid,StockCode="01093",EventDate=vals[1],SignDate="24/12/2026",EvtPosition="好倉",
               EvtReason="1101你買入了股份",EvtCapAfter="2101實益擁有人",EvtCurrency="HKD",
               EvtShare="28,772,000",EvtAPrice="8.2737",ChiName="蔡东晨")
        def verify(**diff):
            d=BeautifulSoup("".join(f'<span id="lblD{a}">{b}</span>' for a,b in {**v,**diff}.items()),"html.parser")
            return di.verify(d,"01093.HK",k,serial)
        self.assertEqual(verify(),"2026-12-24")
        for diff in [dict(StockCode="09999"),dict(ChiName=""),dict(EvtCurrency="USD"),dict(EvtAPrice="9"),
                     dict(EvtCapAfter="2201"),dict(SignDate="22/12/2026"),dict(EvtShare="3,000")]:
            self.assertIsNone(verify(**diff))
        vals[4]="1101(S)"
        self.assertIsNone(di.match_row(row(vals)))

    def test_incremental_refresh_does_not_rewrite_on_network_error(self):
        old=dict(checked="2026-12-25",rows=[dict(NOTICE_DATE="2026-12-23",HOLDER_NAME="甲")])
        path=self.cache/"em.json"
        put(path,old)
        for failure in [TimeoutError(),[]]:
            with patch.object(feeds,"public_rows",side_effect=failure if failure else None,return_value=[]):
                with self.assertRaises((TimeoutError,ValueError)):
                    feeds.refresh_public(path,"em",NOW)
                self.assertEqual(feeds.read(path),old)
        with patch.object(feeds,"public_rows",return_value=[dict(NOTICE_DATE="2026-12-26",HOLDER_NAME="乙")]):
            feeds.refresh_public(path,"em",NOW)
        self.assertEqual(feeds.read(path)["rows"][0]["HOLDER_NAME"],"乙")

    def test_monthly_feed_deduplicates_by_date_and_issuer(self):
        item=dict(SECUCODE="00177.HK",REPORT_DATE="2026-09-30",NOTICE_DATE="2026-12-23",HOLDER_NAME="甲")
        self.table("hk",[])
        path=self.cache/"hk.json"
        put(path,dict(rows=[item,dict(item,SECUCODE="00700.HK")],month="2026-12",checked="2026-12-25"))
        with patch.object(feeds,"public_rows",return_value=[dict(item,HOLDER_NAME="乙")]) as read:
            feeds.refresh_public(path,"hk",NOW)
            read.assert_called_once_with("hk","2026-12-22","2026-12-26",notice=True)
        self.assertEqual([r["HOLDER_NAME"] for r in feeds.read(path)["rows"]],["乙","甲"])

    def test_duplicate_or_corrupt_pagination_stops(self):
        row = {"HOLDER_NAME":"甲","NOTICE_DATE":"2026-12-24"}
        def fetch(*a):
            return {"result":{"count":2,"data":[row]}}
        with self.assertRaises(ValueError):
            feeds.public_rows("em","2026-12-23","2026-12-24",fetch,lambda _:None)
        row["NOTICE_DATE"]="2026-12-25"
        with self.assertRaises(ValueError):
            feeds.public_rows("em","2026-12-23","2026-12-24",fetch,lambda _:None)

    def test_primary_avoids_repeated_archived_queries(self):
        for period in ("20260930","20260630"):
            put(self.cache/("cn-"+period+".json"),{"complete":True,"rows":[{}]})
        collect.registers(self.cache,TODAY,lambda *_:self.fail("unnecessary quarterly reread"))
        self.table("trades",[dict(ann_date="20261225")])
        with self.assertRaises(ValueError):
            collect.trades(self.cache,TODAY,get=lambda api,params:[])
        self.assertEqual(len(feeds.read(self.cache/"trades.json")["rows"]),1)

    def test_refresh_calls_use_separate_files_and_no_quote_calls(self):
        self.table("hk",[])
        self.table("cn-20260930",[])
        with patch.object(publish_cards,"trades") as trade, patch.object(publish_cards,"refresh_public") as refresh:
            self.assertTrue(publish_cards.update(self.cache,self.root,NOW))
        self.assertEqual(trade.call_count,1)
        self.assertEqual([c.args[1] for c in refresh.call_args_list],["em","di","sz","sh"])
        for c in refresh.call_args_list:
            self.assertEqual(c.args[0],self.cache/(c.args[1]+".json"))

    def test_daily_etf_strict_dates_nav_and_split(self):
        root=self.root/"fund-valuations/etf-moves"
        funds={str(510000+i)+".SH":{"name":"测试ETF"} for i in range(5)}
        def balance(day,n):
            rows=[dict(ts_code=code,trade_date=day.replace("-",""),total_share=n,
                       nav=2,nav_date=day if i!=1 else "20260103") for i,code in enumerate(funds)]
            put(root/("balances-"+day+".json"),{"rows":rows})
        balance("2026-12-22",5)
        balance("2026-12-24",10)
        balance("2026-12-25",11)
        put(root/"splits.json",dict(oldest="2026-12-01",checked_on="2026-12-25",events=[["510004","2026-12-25"]]))
        window,=list(indices.daily_windows(self.root,funds,TODAY))
        day,prev,rows=window
        self.assertEqual((day,prev),("2026-12-25","2026-12-24"))
        self.assertNotIn("510004.SH",rows)
        self.assertEqual(rows["510000.SH"]["estimated_net_amount"],20000)
        point=indices.summarize_day(funds,rows,day,prev)
        self.assertEqual((point["eligible"],point["compared"],point["priced"]),(5,4,3))
        self.assertEqual((point["estimated"],point["shares"]),(60000,40000))
        partial=indices.summarize_day({"510001.SH":{}},rows,day,prev)
        self.assertIsNone(partial["estimated"])
        self.assertIsNone(indices.summarize_day(funds,{},day,prev))

    def test_index_disclosures_exact_basket_distinct_codes_comparable_pairs(self):
        a=dict(code=STOCK,name="样本",holder="全国社保基金一一一组合",shares=300,group="social",table="shareholders")
        b=dict(a,holder="组合乙",shares=500)
        outside=dict(a,code="000008.SZ")
        period=dict(period="2026-09-30",rows=[a,b,outside],comparison={"prior_period":"2026-06-30",
            "matches":[dict(current_index=0,prior_index=0,status="up"),dict(current_index=1,prior_index=1,status="changed_capital"),
                       dict(current_index=2,prior_index=2,status="down")]})
        prior=dict(period="2026-06-30",rows=[dict(a,shares=200),dict(b,shares=600)])
        basket=dict(date="2026-09-30",codes=[STOCK,"000001.SZ"])
        full=indices.institutional(period,basket,{STOCK:["基金甲","基金乙"],"000001.SZ":["基金甲"]},prior)
        self.assertEqual(full["fund"]["fund_codes"],2)
        self.assertEqual(full["social"]["stocks"],1)
        self.assertEqual((full["social"]["up"],full["social"]["down"]),(1,0))
        self.assertEqual(len(full["positions"]),2)
        self.assertEqual(full["positions"][0]["delta"],100)
        self.assertNotIn("delta",full["positions"][1])
        self.assertNotIn("holders",full)

    def test_assistant_rank_context_chart_and_route(self):
        self.stock_chat()
        context={"page":"asset","subjects":[{"type":"stock","code":STOCK}]}
        text,refs,view,_=answers.answer(self.store,"这只股票的第二大股东有何动向？",context)
        self.assertIn("乙",text)
        self.assertNotIn("甲公司",text)
        self.assertIn("2026-12-24",text)
        self.assertIn("2026-12-25",text)
        self.assertIn("67.46万",text)
        self.assertEqual(view["charts"][0]["amounts"],[["第 2 名",300]])
        self.assertEqual(view["charts"][0]["unit"],"股")
        self.assertTrue(refs[0]["href"].endswith(STOCK+"#ownership"))
        self.assertIsNone(answers.answer(self.store,"大股东的动向说明什么，为什么？",context))
        self.assertIsNone(answers.answer(self.store,"大股东动向和估值对比",context))
        self.assertFalse(answers.reading(self.store,"stock","../../config"))
        self.assertFalse(answers.reading(self.store,"stock",[]))
        self.assertFalse(answers.reading(self.store,"fund",STOCK))
        self.assertEqual(answers.target(self.store,"中证a500的etf申赎",{}),("index","000510.SH"))
        self.assertIsNone(answers.target(self.store,"000001的大股东动向",{}))

    def test_assistant_card_has_visuals_without_remote_calls(self):
        import research_assistant as chat
        self.stock_chat()
        def question(q):
            events=[]
            chat.chat({"question":q,"page_context":{"page":"overview"}},"",
                      lambda kind,**payload:events.append((kind,payload)),snapshots=lambda _:self.store,
                      model=lambda *a,**kw:self.fail("unnecessary model request"))
            self.assertEqual(events[-1][0],"answer")
            result=events[-1][1]
            self.assertTrue(result["progress"]["visuals"]["charts"])
            return result["answer"]
        self.assertIn("67.46万",question("请分析 002146.SZ 的前三大股东动向，区分持股变化和实际买卖。"))
        daily=[dict(date=f"2026-12-{d}",estimated=1200000,shares=30000,compared=3,priced=2) for d in (25,24,23)]
        put(self.out/"ownership"/"index"/(INDEX+".json"),
            dict(kind="index",name="中证A50",code=INDEX,schema=1,daily=daily,products=[]))
        text=question("请分析 930050.CSI 的 ETF 申赎及公募、社保和养老持仓。")
        self.assertIn("120万",text)
        self.assertNotIn("股东",text)

    def test_assistant_chart_rescales_only_when_small_changes_remain_visible(self):
        data=self.packet()
        data["holders"][1]["delta"]=-132490000
        view=answers.shareholder(data,"大股东动向")[1][0]
        self.assertEqual(view["unit"],"亿股")
        self.assertAlmostEqual(view["amounts"][1][1],-1.3249)
        data["holders"][0]["delta"]=200
        self.assertEqual(answers.shareholder(data,"大股东动向")[1][0]["unit"],"万股")

    def test_compound_questions_keep_named_records_ahead_of_long_price_history(self):
        import research_toolbox as tools
        self.stock_chat()
        result=tools.lookup(self.store,{},"002146.SZ的大股东动向与估值变化","instrument",[STOCK],None)
        self.assertTrue(result.count)
        self.assertTrue(result.href.endswith("#ownership"))
        given=tools._trim(result.facts,2350)["instruments"][0]["ownership"]
        self.assertEqual(given["holders"][1]["name"],"乙")
        self.assertEqual(given["events"][0]["estimated"],674595)
        text=answers.answer(self.store,"002146.SZ的第二大股东最近有减持吗",{})[0]
        self.assertIn("未匹配到卖出记录",text)
        self.assertNotIn("67.46万",text)

    def test_asset_scripts_and_styles_only_loaded_once(self):
        html=(ROOT/"web/asset/index.html").read_text()
        self.assertEqual(html.count("ownership.js?v="),1)
        self.assertEqual(html.count("ownership.css?v="),1)
        self.assertEqual(html.count('id="ownership"'),1)

    def test_only_public_files_mounted_and_refresh_off_quote_loop(self):
        nginx=(DEPLOY/"nginx.conf").read_text()
        self.assertEqual(nginx.count("alias /var/lib/ashare-radar-preview/quote-output/ownership/$1.json;"),2)
        self.assertEqual(nginx.count("/data/ownership/(catalog|activity|stock/"),2)
        self.assertNotIn("asset-research/ownership/",nginx)
        service=(DEPLOY/"ashare-ownership.service").read_text()
        self.assertIn("NoNewPrivileges=yes",service)
        self.assertIn("ProtectSystem=strict",service)
        self.assertNotIn(" --cached",service)
        timer=(DEPLOY/"ashare-ownership.timer").read_text()
        self.assertEqual(timer.count("Asia/Shanghai"),5)


if __name__=="__main__":
    unittest.main()
