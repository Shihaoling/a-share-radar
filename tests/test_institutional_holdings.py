import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/tencent-preview"))
import institutional_holdings as ih

PERIOD = "20260930"
NOW = datetime(2026, 12, 1, 12)
CODE = "600339.SH"
LISTINGS = [{"ts_code": CODE, "name": "中油工程", "list_date": "20000101", "delist_date": None}]
HOLDER = "中国石油天然气集团有限公司"


def raw(holder=HOLDER, *, shares=5, day="20261030", code=CODE):
    return dict(ts_code=code, end_date=PERIOD, ann_date=day, holder_name=holder,
                hold_amount=shares, hold_ratio=12.5)


def feed(totals, tradable):
    def request(api, params):
        if api == "anns_d":
            return []
        table = totals if api == "top10_holders" else tradable
        if params["period"] != PERIOD or params["offset"]:
            return []
        return table
    return request


class HoldingDisclosures(unittest.TestCase):
    def test_named_entities(self):
        self.assertEqual(ih.category("中信证券股份有限公司–社保基金划转三零零一组合"), "social")
        self.assertEqual(ih.category("基本养老保险基金八零二组合"), "pension")
        self.assertEqual(ih.category("中国石油天然气股份有限公司"), "petrochina")
        self.assertEqual(ih.category("中央汇金投资有限责任公司"), "huijin")
        self.assertEqual(ih.category("华夏基金－中央汇金资产管理有限责任公司－华夏基金－汇金资管单一资产管理计划"), "huijin")
        for decoy in ("中国石油天然气集团公司企业年金计划－中国工商银行股份有限公司",
                      "香港中央结算有限公司", "平安养老保险股份有限公司", "养老目标基金"):
            self.assertIsNone(ih.category(decoy))

    def test_no_double_count_and_ignore_superseded_records(self):
        pen = "基本养老保险基金八零二组合"
        social = "全国社保基金一零三组合"
        totals = [raw(shares=99, day="20261025"), raw(social, day="20261025"), raw(shares=12)]
        floaters = [raw(shares=7), raw(pen, shares=1)]
        packet = ih.refresh({}, feed(totals, floaters), LISTINGS, NOW)
        rows = packet["periods"][0]["rows"]
        self.assertEqual([(r["holder"], r["shares"], r["table"]) for r in rows],
                         [(pen, 1, "tradable"), (HOLDER, 12, "shareholders")])
        self.assertEqual(ih.refresh(packet, feed(totals, floaters), LISTINGS, NOW), packet)

    def test_original_report_links_are_exact_and_reused(self):
        urls = [("中油工程2026年第三季度报告", "https://static.cninfo.com.cn/test.pdf"),
                ("2026年第三季度报告摘要", "https://static.cninfo.com.cn/summary.pdf"),
                ("中油工程2026年第三季度报告", "https://elsewhere.test/report.pdf")]
        seen = []
        def request(api, params):
            if api != "anns_d":
                return feed([raw()], [raw()])(api, params)
            seen.append(params["offset"])
            return [] if params["offset"] else [dict(ann_date="20261030", name="中油工程", ts_code=CODE,
                  title=title, url=url, rec_time=None) for title, url in urls]
        first = ih.refresh({}, request, LISTINGS, NOW)
        self.assertEqual(first["periods"][0]["rows"][0]["report_url"], urls[0][1])
        self.assertEqual(seen, [0, 3])
        self.assertEqual(ih.refresh(first, request, LISTINGS, NOW), first)
        self.assertEqual(seen, [0, 3])

    def test_half_year_full_title_variants_from_official_filings(self):
        for title in ("中国平安2026年中期报告", "新天然气-2026半年度报告", "《中国软件2026年半年度报告》"):
            self.assertTrue(ih.full_report(title, "20260630", date(2026, 8, 26)))
        self.assertFalse(ih.full_report("《中国软件2026年半年度报告》摘要", "20260630", date(2026, 8, 26)))

    def test_surviving_new_table_disclosure_excludes_old_matches(self):
        rows = ih.summarize([("shareholders",[raw(day="20261015")]),
                             ("tradable",[raw("其他公司")])], PERIOD, {CODE:"中油工程"}, NOW.date())
        self.assertEqual(rows["rows"], [])

    def test_only_listed_at_period_end(self):
        names = ih.active_names(LISTINGS + [
            dict(ts_code="000765.SZ", name="旧股票", list_date="19980512", delist_date="20050704"),
            dict(ts_code="600002.SH", name="新股票", list_date="20261102", delist_date=None),
            dict(ts_code="600003.SH", name="当期股票", list_date="19900101", delist_date="20261002")], PERIOD)
        self.assertEqual(set(names), {CODE, "600003.SH"})
        packet = ih.refresh({}, feed([raw(), raw(code="000765.SZ")], [raw()]), LISTINGS, NOW)
        self.assertEqual(packet["periods"][0]["companies_scanned"], 1)

    def test_empty_or_repeated_page_never_replaces_known_holdings(self):
        packet = ih.refresh({}, feed([raw()], [raw()]), LISTINGS, NOW)
        for req in [feed([], []), feed([raw()], []), lambda *_:[raw()]]:
            with self.assertRaises(RuntimeError):
                ih.refresh(packet, req, LISTINGS, NOW)
        self.assertEqual(packet["periods"][0]["rows"][0]["shares"], 5)

    def test_fallback_after_quarter_end_and_ignore_future_disclosures(self):
        self.assertEqual(ih.recent_periods(date(2027, 1, 1))[:2], ["20261231", PERIOD])
        packet = ih.refresh({}, feed([raw(), raw(shares=100, day="20270301")], [raw()]), LISTINGS,
                            datetime(2027, 1, 2))
        self.assertEqual(packet["periods"][0]["period"], "2026-09-30")
        self.assertEqual(packet["periods"][0]["rows"][0]["shares"], 5)

    def test_quarter_changes_match_same_disclosure_and_capital(self):
        def q(period, entries):
            return {'period':period,'rows':[{'code':code,'holder':holder,'shares':qty,'table':table}
                    for code,holder,qty,table,capital in entries],
                    'securities':{code:{'total_shares_10k':capital} for code,holder,qty,table,capital in entries}}
        sample = [(str(i),'A',100,'shareholders',500) for i in range(8)]
        old = q('2026-06-30', sample)
        new = q('2026-09-30', [(str(i),'Ａ',qty,table,cap) for i,qty,table,cap in [
            (0,110,'shareholders',500), (1,98,'shareholders',500), (2,100,'shareholders',500),
            (3,90,'tradable',500), (4,200,'shareholders',1000), (5,50,'shareholders',None),
            (7,100,'shareholders',500), (8,90,'shareholders',500)]])
        self.assertEqual([i['status'] for i in ih.compare_quarters(new,old)['matches']],
                         ['up','down','flat','different_table','changed_capital','unknown_capital','only_prior','flat','only_current'])
        old['period'] = '2026-03-31'
        self.assertIsNone(ih.compare_quarters(new,old))

    def test_dates_industry_assignment_and_quote(self):
        industry = {'ts_code':CODE,'l1_name':'交通运输','in_date':'20260702','out_date':None}
        market = {'ts_code':CODE,'trade_date':PERIOD,'close':5.2,'total_share':9243}
        def request(api, p):
            if p['offset']: return []
            if api=='daily_basic': return [market, dict(market,trade_date='20260929',close=2.1)]
            return [industry] if p['is_new']=='Y' else [dict(industry,l1_name='石油石化',in_date='20200101',out_date='20260702')]
        history = ih.sector_history(request)
        packet = {'period':'2026-09-30','rows':[{'code':CODE},{'code':'000001.SZ'}]}
        ih.attach_market(packet,history,request)
        self.assertEqual(packet['securities'][CODE],{'sector':'交通运输','close':5.2,'total_shares_10k':9243})
        self.assertEqual(packet['securities']['000001.SZ'],{'sector':None})
        self.assertEqual(packet['quote_date'],'2026-09-30')
        history[CODE].add(('2025-01-01',None,'其他'))
        ih.attach_market(packet,history,request)
        self.assertIsNone(packet['securities'][CODE]['sector'])
        dropping = {CODE:{('2020-01-01','2026-09-30','旧行业'), ('2026-10-01','','新行业')}}
        ih.attach_market(packet,dropping,request)
        self.assertEqual(packet['securities'][CODE]['sector'],'旧行业')
        dropping[CODE].add(('2026-10-01','','冲突行业'))
        ih.attach_market(packet,dropping,request)
        self.assertIsNone(packet['securities'][CODE]['sector'])
        dropping[CODE] = {('2020-01-01','2026-09-30','旧行业'), ('2026-09-30','','当日新行业')}
        ih.attach_market(packet,dropping,request)
        self.assertEqual(packet['securities'][CODE]['sector'],'当日新行业')


if __name__ == "__main__":
    unittest.main()
