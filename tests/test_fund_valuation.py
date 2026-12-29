"""Fund valuation regression checks for aligned dates, filing weights and units."""
from pathlib import Path
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"deploy/tencent-preview")]
from fund_history import publish, read
import fund_valuation as val
import fund_valuation_sources as sources


class FundValuationTests(unittest.TestCase):
    def test_validated_share_comparison_supplements_missing_morning_values(self):
        import etf_share_moves as moves
        listed="510300.SH"
        other="159001.SZ"
        stale="159002.SZ"
        day="2026-12-29"
        today="2026-12-30"
        codes=[listed,other,stale,"159004.SZ","159005.SZ","159006.SZ"]
        catalog={k:{"name":k}for k in codes}
        raw=[dict(ts_code=k,trade_date="20261229",total_share=100,nav=1.2) for k in codes]
        raw[2]["nav_trade_date"]="20261228"
        current=moves.clean_balances(raw,day)
        prior={k:(999900,1.2,None)for k in codes}
        report,compared=moves.snapshot(catalog,"2026-12-28",day,prior,current,
            dict(oldest="2026-11-01",checked_on=today,events=[("159006",day)]))
        report["updated_at"]=today+"T09:17:30+08:00"
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"valuation-input.json"
            moves.save_valuation_input(path,report,compared)
            receipt=read(path)
        self.assertNotIn("159006.SZ",receipt["items"])
        self.assertEqual(receipt["items"][listed],[1000000,1.2])
        navs={other:{day:3.6}}
        shares={other:{day:900000}}
        prices={k:{day:1.21}for k in (listed,other,stale)}
        self.assertEqual(val.apply_etf_receipt(receipt,report,today,catalog,navs,prices,shares),4)
        self.assertEqual(navs,{listed:{day:1.2},other:{day:3.6}})
        self.assertEqual(shares[other][day],900000)
        self.assertEqual(shares[stale][day],1000000)
        self.assertEqual(val.liquidity({day:(100,350)},shares[listed])["turnover_rate"]["value"],1)
        self.assertEqual(val.apply_etf_receipt(receipt,report,today,catalog,navs,prices,shares),0)

    def test_share_handoff_is_all_or_nothing_and_never_writes_prices(self):
        day="2026-12-29"
        a,b="510300.SH","159001.SZ"
        report=dict(schema_version=1,as_of=day,previous_date="2026-12-28",
                    updated_at="2026-12-30T08:47:50+08:00",coverage=dict(compared=2,eligible=2))
        receipt=dict(schema_version=1,unit="份",published_at=report["updated_at"],as_of=day,
                     previous_date=report["previous_date"],items={a:[999,1.3],b:[400,None]})
        cases=[(dict(receipt,unit="万份"),report),(dict(receipt,published_at="old"),report),
               (receipt,dict(report,as_of="2026-12-28")),(receipt,dict(report,coverage=dict(compared=2,eligible=3))),
               (dict(receipt,items={a:[999,1.3]}),report),(dict(receipt,items={a:[999,1.3],b:[True,3]}),report),
               (dict(receipt,items={a:[999,1.3],b:[200,float("nan")]}),report),
               (dict(receipt,items={a:[999,1.3],"159001.OF":[10,1]}),report)]
        catalog={a:{},b:{}}
        for record,summary in cases:
            prices={a:{day:1}}
            navs,shares={},{}
            self.assertEqual(val.apply_etf_receipt(record,summary,"2026-12-30",catalog,navs,prices,shares),0)
            self.assertEqual((navs,shares,prices),({},{},{a:{day:1}}))
        self.assertEqual(val.apply_etf_receipt(receipt,report,"2026-12-28",catalog,{},{},{}),0)

    def test_share_input_reaches_valuation_and_yields_to_official_pages(self):
        from etf_share_moves import save_valuation_input
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            cache=state/"fund-valuations/cache"
            output=state/"quote-output/fund-valuations"
            assets=state/"assets"
            (assets/"stock").mkdir(parents=True)
            publish(assets/"catalog.json",{"items":[]})
            etfs,otc=state/"etfs",state/"otc"
            code,d="510300.SH","2026-12-29"
            publish(etfs,{"funds":[dict(code=code,name="ETF",price=1.01,price_date=d)]})
            publish(otc,{"funds":[dict(code="000001.OF",name="场外基金")]})
            publish(cache/("fund_daily-"+d)/"0000000.json",{"rows":[
                dict(ts_code=code,trade_date="20261229",vol=100,amount=10.1,close=1.01)]})
            report=dict(schema_version=1,as_of=d,previous_date="2026-12-28",coverage=dict(compared=1,eligible=1),
                        updated_at="2026-12-30T09:17:29+08:00")
            publish(output.parent/"etf-share-moves.json",report)
            save_valuation_input(cache.parent/"etf-moves/valuation-input.json",report,
                                 {code:dict(current_shares=1000000,nav=1.0)})
            val.build(cache,assets,output,etfs,otc,today="2026-12-30")
            first=read(output/"00.json")["items"][code]
            self.assertAlmostEqual(first["metrics"][0]["value"],1.0)
            self.assertEqual(first["liquidity"]["turnover_rate"]["value"],1)
            self.assertEqual(read(output/"liquidity.json")["items"]["fund:"+code]["float_shares"],
                             dict(as_of=d,unit="份",value=1000000))
            self.assertFalse(list(output.parent.rglob("valuation-input.json")))
            self.assertFalse((cache/("etf_share_size-"+d)).exists())
            publish(cache/("etf_share_size-"+d)/"0000000.json",{"rows":[
                dict(ts_code=code,trade_date="20261229",total_share=200,nav=1.01,close=1.01)]})
            val.build(cache,assets,output,etfs,otc,today="2026-12-30")
            latest=read(output/"00.json")["items"][code]
            self.assertAlmostEqual(latest["metrics"][0]["value"],0)
            self.assertEqual(latest["liquidity"]["turnover_rate"]["value"],.5)

    def test_morning_task_only_builds_from_local_inputs(self):
        folder=ROOT/"deploy/tencent-preview"
        timers=(folder/"ashare-fund-valuation.timer").read_text()
        self.assertIn("OnCalendar=Mon..Sat *-*-* 09:19:41 Asia/Shanghai",timers.splitlines())
        self.assertIn("OnCalendar=*-*-* 06..08:26:41 Asia/Shanghai",timers.splitlines())
        service=(folder/"ashare-fund-valuation.service").read_text()
        self.assertIn("fund_valuation.py",service)
        self.assertNotIn("LoadCredential",service)

    def test_disclosures_start_at_foundation_but_trades_at_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)
            c="510123.SH"
            for d in ("2026-12-10","2026-12-11","2026-12-14","2026-12-15"):
                publish(cache/("fund_nav-"+d)/"0.json", {"rows":[
                    {"ts_code":c,"nav_date":d,"unit_nav":1.23,"ann_date":d}]})
                publish(cache/("fund_daily-"+d)/"0.json", {"rows":[
                    {"ts_code":c,"trade_date":d,"close":1.24}]})
            catalog={c:{"found_date":"2026-12-11","list_date":"2026-12-15",
                        "nav":.97,"nav_date":"2026-12-08",
                        "price_kind":"daily_close","price_date":"2026-12-09","price":1.21}}
            navs,prices,_,trades,_=val.collect_market(catalog,cache,"2026-12-20")
            self.assertEqual(sorted(navs[c]),["2026-12-11","2026-12-14","2026-12-15"])
            self.assertEqual(sorted(prices[c]),["2026-12-15"])
            self.assertEqual(sorted(trades[c]),["2026-12-15"])

    def test_recent_listed_nav_keeps_lagged_weekday_when_directory_moves_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)
            share="513730.SH"
            otc="000835.OF"
            dates=["2026-12-"+str(i) for i in (10,11,14,15,16,17,18)]
            for stamp in dates:
                publish(cache/("fund_nav-"+stamp)/"0.json", {"rows":[
                    {"ts_code":c,"nav_date":stamp,"unit_nav":0.9791,"ann_date":stamp}
                    for c in (share,otc)]})
                publish(cache/("fund_daily-"+stamp)/"0.json", {"rows":[
                    {"ts_code":share,"trade_date":stamp,"close":0.97}]})
            catalog={share:{"nav":.95,"nav_date":"2026-12-19"},otc:{}}
            navs,prices,*_=val.collect_market(catalog,cache,"2026-12-20")
            self.assertEqual(set(navs[share]),{*dates,"2026-12-19"})
            self.assertEqual(navs[share][dates[0]],0.9791)
            self.assertEqual(set(prices[share]),set(dates))
            self.assertEqual(set(navs[otc]),set(dates[1:]))

    def test_card_uses_public_fields_only_and_clears_removed_funds(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            catalogs = {"000835.OF": {"code":"000835.OF", "name":"A50", "nav":1.2, "internal":"private"},
                        "510035.SH": {"code":"510035.SH", "name":"ETF",
                                      "data_sources":{"nav_and_aum":"public", "extra":"private"}}}
            bucket = {code:{"kind":"fund", "code":code, "metrics":[{"value":3.16}]} for code in catalogs}
            val.publish_fund_details(output, "35", bucket, catalogs, {True:"2026-12-15",False:"2026-12-14"})
            fund = read(output/"835.json")["items"]["000835.OF"]
            self.assertEqual(fund["directory"], {"code":"000835.OF", "name":"A50", "nav":1.2})
            self.assertEqual(fund["metrics"], bucket["000835.OF"]["metrics"])
            self.assertEqual(fund["directory_at"], "2026-12-15")
            self.assertEqual(read(output/"035.json")["items"]["510035.SH"]["directory"]["data_sources"],
                             {"nav_and_aum":"public"})
            val.publish_fund_details(output, "35", {}, {}, {})
            self.assertEqual(read(output/"835.json")["items"], {})
            self.assertEqual(read(output/"035.json")["items"], {})

    def test_currency_follows_fund_share_suffix(self):
        self.assertEqual(val.nav_unit("000001.OF","某美元债基金-A"),"披露币种/份")
        self.assertEqual(val.nav_unit("000001.OF","某全球基金-A（美元现汇）"),"美元/份")
        self.assertEqual(val.nav_unit("000001.OF","某全球基金港元-C"),"港元/份")

    def test_weights_coverage_and_publication_dates(self):
        filings = {("2026-09-30","2026-10-27"):{"600000.SH":75,"600001.SH":25}}
        def profile(kind,code):
            vals = ({"2026-09-30":100,"2026-11-30":10,"2026-12-01":20} if code=="600000.SH"
                    else {"2026-09-30":40,"2026-11-30":30,"2026-12-01":40})
            return {"pe_ttm":("2026-12-01",vals),"pb":("2026-12-01",{} if code=="600000.SH" else vals)}
        pe,pb=val.holding_metrics(filings,profile)
        self.assertAlmostEqual(pe["value"],100/(75/20+25/40),places=4)
        self.assertEqual(pe["start_date"],"2026-11-30")
        self.assertEqual(pe["coverage_pct"],100)
        self.assertEqual(pb["coverage_pct"],25)
        self.assertIsNone(pb["value"])

    def test_supplemental_filing_reuses_prior_lines_only_after_disclosure(self):
        filings={("2026-06-30","2026-07-20"):{"600000.SH":75},
                 ("2026-06-30","2026-08-20"):{"600001.SH":25}}
        def profile(kind,stock):
            multiple=10 if stock=="600000.SH" else 20
            return {"pe_ttm":("2026-08-31",{"2026-07-31":multiple,"2026-08-31":multiple})}
        pe=val.holding_metrics(filings,profile)[0]
        self.assertEqual(pe["points"][0]["value"],10)
        self.assertEqual(pe["stock_count"],2)
        self.assertAlmostEqual(pe["value"],100/(75/10+25/20),places=4)

    def test_yield_contributions_follow_available_disclosures_never_expose_raw_amounts(self):
        filings={("2026-06-30","2026-07-20"):{"600001.SH":75000,"600002.SH":25000},
                 ("2026-06-30","2026-08-20"):{"600003.SH":3000}}
        def profile(kind,code):
            return {"dv_ttm":("2026-08-01",{"2026-08-01":2.5 if code=="600001.SH" else 0})}
        out={}
        row=val.holding_metrics(filings,profile,contributions=out)[0]
        self.assertEqual(row["value"],1.875)
        self.assertEqual(out,dict(as_of="2026-08-01",report_date="2026-06-30",ann_date="2026-07-20",
                                  parts={"600001.SH":[.75,2.5],"600002.SH":[.25,0]}))
        self.assertNotIn("parts",row)
        partial={}
        row=val.holding_metrics(filings,lambda kind,code:None if code=="600002.SH" else profile(kind,code),
                                contributions=partial)[0]
        self.assertEqual(row["value"],2.5)
        self.assertFalse(partial)

    def test_multiple_parts_only_for_full_positive_sample_on_actual_valuation_date(self):
        filings={("2026-06-30","2026-07-20"):{"600001.SH":75000,"600002.SH":25000}}
        def profile(kind,code):
            results={"pe_ttm":("2026-08-01",{"2026-08-01":10 if code=="600001.SH" else 20})}
            if code=="600001.SH":
                results["pb"]=("2026-08-01",{"2026-08-01":3})
            return results
        breakdown={}
        pe,pb=val.holding_metrics(filings,profile,multiples=breakdown)
        self.assertEqual(pe["value"],round(1/(.75/10+.25/20),4))
        self.assertEqual(pb["value"],3)
        self.assertEqual(set(breakdown),{"holding_pe_ttm"})
        self.assertEqual(breakdown["holding_pe_ttm"]["parts"],{"600001.SH":[.75,10],"600002.SH":[.25,20]})
        self.assertNotIn("parts",pe)
        self.assertNotIn("parts",pb)

    def test_previous_dates_only_and_equal_values_rank(self):
        m=val.metric("premium_pct",{"2026-01-01":-3,"2026-01-02":-1,"2026-01-03":0,"2026-01-04":-1},"2026-01-04","测试")
        self.assertEqual(m["percentile"],50)
        self.assertIsNone(val.metric("premium_pct",{"2026-11-30":1},"2026-12-01","测试")["value"])

    def test_hang_seng_valuation_has_own_label_date_and_no_name_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);assets=root/"assets";(assets/"stock").mkdir(parents=True)
            publish(assets/"catalog.json",{"items":[]})
            publish(assets/"index/HKTECH.json",dict(kind="index",code="HKTECH",
                    metrics=[dict(key="pe",as_of="2026-11-30",points=[dict(date="2026-11-30",value=19)]),
                             dict(key="disclosed_yield",as_of="2026-11-30",points=[dict(date="2026-11-30",value=1.13)])]))
            publish(root/"etfs",dict(funds=[dict(code="513180.SH",name="恒生科技甲",index_code="HSTECH.HI"),
                                            dict(code="513280.SH",name="恒生科技乙",index_code="OTHER.HI")]))
            publish(root/"otc",dict(funds=[dict(code="000001.OF",name="场外")]))
            val.build(root,assets,root/"out",root/"etfs",root/"otc",today="2026-12-21")
            items=read(root/"out/80.json")["items"]
            metrics={m["key"]:m for m in items["513180.SH"]["metrics"]}
            self.assertEqual(metrics["benchmark_pe"]["as_of"],"2026-11-30")
            self.assertEqual(metrics["benchmark_disclosed_yield"]["value"],1.13)
            self.assertNotIn("holding_pe_ttm",metrics)
            self.assertNotIn("benchmark_pe",[m["key"] for m in items["513280.SH"]["metrics"]])

    def test_cross_day_etf_do_not_mix_and_otc_quarter_share_stands_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);assets=root/"assets";(assets/"stock").mkdir(parents=True)
            publish(assets/"catalog.json",{"items":[]})
            etfs=root/"etfs";otc=root/"otc";code="510300.SH";otc_code="000001.OF"
            publish(etfs,{"funds":[{"code":code,"name":"ETF","price":10,"price_date":"2026-12-01"}]})
            publish(otc,{"funds":[{"code":otc_code,"name":"基金"}]})
            def partition(api,date,records):
                publish(root/(api+"-"+date)/"0000000.json",{"rows":records})
            partition("etf_share_size","2026-12-01",[{"ts_code":code,"trade_date":"20261201","close":10,
                "nav":9,"nav_trade_date":"20261130","total_share":100}])
            partition("fund_daily","2026-12-01",[{"ts_code":code,"trade_date":"20261201","vol":100,"amount":234}])
            partition("otc_share","2026-09-30",[{"ts_code":otc_code,"trade_date":"20260930","fd_share":456},
                {"ts_code":code,"trade_date":"20260930","fd_share":999999}])
            partition("quarter_nav","2026-09-30",[{"ts_code":otc_code,"nav_date":"20260930",
                "ann_date":"20261015","unit_nav":1.2,"net_asset":24000}])
            val.build(root,assets,root/"out",etfs,otc,today="2026-12-01")
            fund=read(root/"out/00.json")["items"][code]
            self.assertEqual(read(root/"out/300.json")["items"][code]["metrics"],fund["metrics"])
            self.assertIsNone(fund["metrics"][0]["value"])
            self.assertEqual(fund["liquidity"]["turnover_rate"]["value"],1)
            self.assertEqual(fund["liquidity"]["volume"]["value"],10000)
            self.assertEqual(fund["liquidity"]["amount"]["value"],234000)
            size=read(root/"out/liquidity.json")["items"]["fund:"+otc_code]
            self.assertEqual(size["float_shares"],dict(as_of="2026-09-30",unit="份",value=4560000))
            self.assertEqual(size["net_assets"]["value"],24000)
            self.assertNotIn("volume",size)

    def test_listed_day_commits_only_after_terminal_page_and_ignores_legacy_tail(self):
        from etf_share_moves import balances
        with tempfile.TemporaryDirectory() as name:
            cache = Path(name)
            path = cache/"etf_share_size-2026-12-29"
            old = [dict(ts_code=c,trade_date="20261229",total_share=3) for c in ("510300.SH","159919.SZ")]
            for i,r in enumerate(old):
                publish(path/f"{i:07d}.json",dict(rows=[r]))
            publish(path/"complete.json",dict(rows=len(old)))
            fresh = [dict(old[0],total_share=4,nav=None),old[1],dict(old[0],ts_code="501001.SH")]
            def serve(api,params):
                self.assertEqual(api,"etf_share_size")
                self.assertEqual(list(val.rows(path)),old)
                self.assertEqual(params["trade_date"],"20261229")
                return fresh[params["offset"]:params["offset"]+1]
            with patch.object(sources,"fetch",side_effect=serve) as fetch:
                self.assertTrue(sources.pages("etf_share_size",dict(trade_date="20261229"),path,5,size=2,refresh=True))
                self.assertEqual(fetch.call_count,4)
                self.assertEqual(list(val.rows(path)),fresh)
                self.assertEqual(balances(cache,"2026-12-29",cache/"own")["510300.SH"][0],40000)
                sources.pages("etf_share_size",dict(trade_date="20261229"),path,5,size=2)
                self.assertEqual(fetch.call_count,4)

    def test_old_empty_receipt_reopens_until_market_data_is_available(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/"fund_daily-2026-12-29"
            publish(path/"complete.json",dict(rows=0))
            row = dict(ts_code="510300.SH",trade_date="20261229",close=1)
            with patch.object(sources,"fetch",side_effect=[[],[row],[]]) as fetch:
                def update():
                    return sources.pages("fund_daily",dict(trade_date="20261229"),path,5)
                self.assertFalse(update())
                self.assertTrue(update())
                self.assertTrue(update())
                self.assertEqual(fetch.call_count,3)
                self.assertEqual(list(val.rows(path)),[row])

    def test_listed_sources_isolate_endpoint_failures_and_respect_shared_cooldown(self):
        days = ["2026-12-25","2026-12-28","2026-12-29"]
        with tempfile.TemporaryDirectory() as name, patch.object(sources,"target_days",return_value=days):
            for reason in ("api_denied","rate_limited","upstream_cooldown","budget_exhausted"):
                calls=[]
                def invoke(api,params,path,limit,refresh):
                    calls.append((api,params["trade_date"],refresh))
                    if api=="etf_share_size":
                        raise sources._Failure(reason)
                with patch.object(sources,"pages",side_effect=invoke):
                    sources.collect("etf",Path(name))
                self.assertEqual(calls[0],("etf_share_size","20261229",True))
                trades=[("fund_daily",d,d=="20261229") for d in ("20261229","20261228","20261225")]
                self.assertEqual(calls[1:],trades if reason=="api_denied" else [])

    def test_listed_market_keeps_prior_day_on_outage_repetition_and_partial_refresh(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/"fund_daily-2026-12-29"
            a = dict(ts_code="510300.SH",trade_date="20261229",close=1)
            b = dict(a,ts_code="159919.SZ")
            def run(pages,limit=5):
                with patch.object(sources,"fetch",side_effect=pages):
                    return sources.pages("fund_daily",dict(trade_date="20261229"),path,limit,size=2,refresh=True)
            self.assertFalse(run([[a]],limit=1))
            self.assertFalse((path/"complete.json").is_file())
            self.assertTrue(run([[a,b],[]]))
            raw=(path/"complete.json").read_bytes()
            for trial in ([[]],[[a],[]],[[a],[a]],[[a,b,a]],[[a,dict(b,trade_date="20261228")]],
                          [[a,dict(b,ts_code="000001.OF")]],[[a,dict(b,close=None)]],
                          [[a,dict(b,ts_code="159915.SZ")],[]],[[a,None]]):
                self.assertFalse(run(trial))
                self.assertEqual((path/"complete.json").read_bytes(),raw)
            with self.assertRaises(sources._Failure):
                run([[dict(a,close=2)],sources._Failure("transport_error")])
            self.assertEqual(list(val.rows(path)),[a,b])
            self.assertTrue(run([[dict(a,close=2),b],[]]))
            self.assertEqual(list(val.rows(path)),[dict(a,close=2),b])

    def test_empty_checkpoint_cannot_stall_a_portfolio_or_confirm_a_false_empty(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            p=dict(period="20260930",ts_code="000001.OF")
            row=dict(ts_code=p["ts_code"],end_date=p["period"],symbol="600000.SH")
            publish(path/"0000000.json",{"rows":[]})
            with patch.object(sources,"fetch",side_effect=[[],[row],[]]) as fetch:
                with self.assertRaises(ValueError):
                    sources.pages("fund_portfolio",p,path,2)
                self.assertFalse((path/"complete.json").is_file())
                sources.pages("fund_portfolio",p,path,2)
                self.assertEqual([call.args[1]["offset"] for call in fetch.call_args_list],[0,0,1])
                self.assertEqual(list(val.rows(path)),[row])
                self.assertEqual(read(path/"complete.json")["rows"],1)

    def test_missing_fund_groups_resume_before_bulk_and_keep_original_partition(self):
        with tempfile.TemporaryDirectory() as name:
            state=Path(name)
            cache=state/"cache"
            folder=cache/"batches-20260930"
            status=cache/"coverage-20260930.json"
            for kind,code in (("public-funds","510300.SH"),("public-otc-funds","000001.OF")):
                publish(state/"request-usage"/(kind+".json"),{"funds":[{"code":code}]})
            publish(folder/"groups.json",{"groups":[["000001.OF"]]})
            publish(folder/"00000/complete.json",{"rows":0})
            with patch.object(sources,"fetch",side_effect=sources._Failure("api_denied",3600,provider_reason="invalid_parameters")) as fetch:
                with self.assertRaises(sources._Failure):
                    sources.collect_portfolio("20260930",cache,state)
                self.assertEqual(fetch.call_count,1)
                self.assertEqual(fetch.call_args[0][1]["ts_code"],"510300.SH")
                self.assertEqual(read(status)["state"],"waiting")
                self.assertEqual(read(status)["remaining"],1)
            with patch.object(sources,"fetch",return_value=[]) as fetch:
                self.assertTrue(sources.collect_portfolio("20260930",cache,state))
                self.assertTrue(sources.collect_portfolio("20260930",cache,state))
                self.assertEqual(fetch.call_count,1)
            self.assertEqual(read(status)["complete"],2)
            self.assertEqual(read(folder/"groups.json")["groups"],[["000001.OF"],["510300.SH"]])
            self.assertNotIn("retry_at",read(status))

    def test_only_completed_fund_batches_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);batch=root/"batches-20260930"
            publish(batch/"groups.json",{"groups":[["000001.OF"],["000002.OF"]]})
            for n in range(2):
                rec={"ts_code":f"00000{n+1}.OF","end_date":"20260930","ann_date":"20261027","symbol":"600000.SH","mkv":10}
                publish(batch/f"{n:05d}"/"0000000.json",{"rows":[rec]})
            publish(batch/"00000/complete.json",{"rows":1})
            holdings=val.portfolios(root,{"000001.OF":{},"000002.OF":{}},"2026-12-01")
            self.assertEqual(list(holdings),["000001.OF"])
            self.assertEqual(holdings["000001.OF"][("2026-09-30","2026-10-27")],{"600000.SH":10})

    def test_publication_defers_visibility_and_preserves_unmodified_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            first,second,stable=(folder/name for name in ("one.json","two.json","stable.json"))
            publish(first,{"day":1})
            publish(stable,{"day":1})
            inode=stable.stat().st_ino
            with val.publication(folder) as put:
                put(first,{"day":2})
                put(second,{"day":2})
                put(stable,{"day":1})
                self.assertEqual(read(first),{"day":1})
                self.assertFalse(second.exists())
            self.assertEqual(read(first),read(second))
            self.assertEqual(read(first),{"day":2})
            self.assertEqual(inode,stable.stat().st_ino)
            self.assertFalse(list(folder.glob(".fund-batch-*")))

    def test_failure_in_staging_or_late_swap_retains_previous_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            first,second,last=(folder/name for name in ("old.json","new.json","catalog.json"))
            publish(first,{"day":1})
            publish(last,{"day":1})
            with self.assertRaises(ValueError),val.publication(folder) as put:
                put(first,{"day":2})
                put(last,{"day":float("nan")})
            self.assertEqual(read(first),{"day":1})
            original=Path.replace
            def fail(path,destination):
                if destination==last:
                    raise OSError("write interrupted")
                return original(path,destination)
            with self.assertRaises(OSError),patch.object(Path,"replace",fail),val.publication(folder) as put:
                put(first,{"day":2})
                put(second,{"day":2})
                put(last,{"day":2})
            self.assertEqual(read(first),{"day":1})
            self.assertEqual(read(last),{"day":1})
            self.assertFalse(second.exists())
            self.assertFalse(list(folder.glob(".fund-batch-*")))

    def test_shared_profile_and_late_filing_keep_latest_reporting_period(self):
        lookups=[]
        def profile(kind,code):
            lookups.append(code)
            value=10 if code=="a" else 20
            return dict(pe_ttm=("2026-11-03",{"2026-08-01":value,"2026-11-02":value}))
        holdings={("2026-06-30","2026-07-20"):{"a":5},
                  ("2026-09-30","2026-10-25"):{"b":5},
                  ("2026-06-30","2026-11-01"):{"a":10}}
        m,=val.holding_metrics(holdings,profile)
        self.assertEqual(lookups,["a","b"])
        self.assertEqual(m["report_date"],"2026-09-30")
        self.assertEqual(m["as_of"],"2026-11-03")
        self.assertIsNone(m["value"])
        self.assertEqual([p["value"] for p in m["points"]],[10,20])

    def test_simultaneous_publishers_read_inputs_after_previous_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            first_entered=threading.Event()
            release=threading.Event()
            second_entered=threading.Event()
            sequence=[]
            def projection(*args):
                label=args[-1]
                if label=="first":
                    first_entered.set()
                    release.wait(2)
                else:
                    second_entered.set()
                sequence.append(label)
            with patch.object(val,"_build",side_effect=projection),ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(val.build,output=path,today="first")
                self.assertTrue(first_entered.wait(2))
                second=pool.submit(val.build,output=path,today="second")
                try:
                    self.assertFalse(second_entered.wait(.12))
                finally:
                    release.set()
                first.result();second.result()
            self.assertEqual(sequence,["first","second"])

    def test_resumed_pages_only_new_requests_count_toward_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);publish(root/"0000000.json",{"rows":[{"n":1}]})
            with patch.object(sources,"fetch",return_value=[{"n":2}]) as fetch:
                sources.pages("fund_nav",{},root,1,2)
            self.assertEqual(fetch.call_args.args[1]["offset"],1)
            self.assertTrue((root/"0000001.json").exists())
            self.assertFalse((root/"complete.json").exists())
            with patch.object(sources,"fetch",return_value=[]):
                sources.pages("fund_nav",{},root,1,2)
            self.assertEqual(read(root/"complete.json")["rows"],2)
