from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import valuation_history as history
import valuation_hk_monthly as hk
import valuation_international as external
from relay_quotes import publish

PATH = "/content/dam/wpb/hsil/en_hk/monthly_roundup/content/20210601T000000.pdf"
LIST = ('{"value":"'+PATH+'"},"title":{"value":"Monthly Roundup (May 2021)"}').encode()
TABLE = """Index Name 1-Month 3-Month 12-Month YTD
Hang Seng Index 5.00% 0.75% -1.00% -2.0% 15.30 2.84%
Hang Seng TECH Index -1.00% 1.25% -1.00% -2.0% -18.56 0.40%
Hang Seng Stock Connect China AH (H) Index 0.25% 1.00% -1% -1.2% 9.30 3.50%
PE Ratio (Times) Dividend Yield"""
STAMP = "As of 28 May 2021. All information as at 31 May 2021"
PRICES = {k:{"2021-04-30":100.0, "2021-05-31":v}
          for k,v in zip(hk.NAMES,[105,99,100.25])}


class MonthlyReportTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)

    def sample(self):
        return hk.extract("2021-05",PATH,[STAMP,TABLE])

    def test_exchange_history_requires_matching_month_end_and_retains_issuer(self):
        prior,end,_=hk.periods("2015-01")
        self.assertIsNone(prior)
        self.assertEqual(str(end),"2015-01-30")
        with self.assertRaises(ValueError):
            hk.periods("2028-01")
        current={"2019-04-30":dict(date="2019-04-30",value=11.47,source_url="issuer")}
        result=hk.extend_hsi(current,"points")
        self.assertEqual((len(result),min(result),max(result)),(52,"2015-01-30","2019-04-30"))
        self.assertEqual(result["2015-01-30"]["value"],11.42)
        self.assertTrue(result["2015-01-30"]["source_url"].endswith("fb_2015.pdf#page=36"))
        self.assertEqual(result["2019-04-30"],current["2019-04-30"])
        self.assertEqual(hk.extend_hsi(current,"yields"),current)
        current["2019-04-30"]["value"]=3.34
        dividend=hk.extend_hsi(current,"yields")
        self.assertEqual(dividend["2018-12-31"]["value"],4.10)
        self.assertEqual(dividend["2015-01-30"]["value"],3.45)
        self.assertEqual(hk.extend_hsi({},"points"),{})
        self.assertIsNone(hk.book_link(2020))
        self.assertTrue(all(len(m)==12 for m in hk.BOOK_HSI.values()))

    def test_official_listing_host_and_month(self):
        self.assertEqual(hk.listing(LIST),{"2021-05":PATH})
        for wrong in (LIST.replace(b"May",b"June"),LIST.replace(b'"/content',b'"//somewhere/content'),
                      LIST.replace(b".pdf",b".pdf?link=q"),LIST+LIST.replace(b"0601",b"0602")):
            self.assertFalse(hk.listing(wrong))
        self.assertRaises(ValueError,hk.published,"2021-05","https://bad.com"+PATH)
        self.assertRaises(ValueError,hk.published,"2021-05",PATH.replace("0601","0730"))

    def test_multiple_rows_wrong_columns_or_wrong_date_fail(self):
        for pages in ([STAMP,TABLE,TABLE],[STAMP,TABLE.replace("TECH","TECH 2x")],
                      [STAMP,TABLE.replace("Ratio (Times)","Ratio")],[TABLE],
                      [STAMP.replace("31","28"),TABLE],[STAMP,TABLE.replace("0.40%","0.40")]):
            with self.assertRaises(ValueError):
                hk.extract("2021-05",PATH,pages)
        weekend = hk.extract("2021-07",PATH.replace("0601","0802"),
                             ["All information as at 31 Jul 2021",TABLE])
        self.assertEqual(weekend["date"],"2021-07-30")

    def test_monthly_return_match_requires_both_months_for_every_index(self):
        sample = self.sample()
        self.assertEqual(hk.checked("2021-05",sample,PRICES),sample)
        bad = dict(PRICES,HSI={"2021-04-30":100,"2021-05-31":104.95})
        self.assertRaises(ValueError,hk.checked,"2021-05",sample,bad)
        self.assertRaises(KeyError,hk.checked,"2021-05",sample,{})
        sample["rows"]["HSI"]["pe"] = float("nan")
        self.assertRaises(ValueError,hk.checked,"2021-05",sample,PRICES)

    @patch.object(hk,"benchmark_closes",return_value=PRICES)
    def test_merge_does_not_mask_recent_yield_or_backfill_holes(self,_):
        sample = self.sample()
        hk.update(self.cache,None,{"2021-05":sample},"2021-06-04")
        publish(self.cache/"disclosed-HSI.json",{
            "code":"HSI","source_url":external.URLS["HSI"],"checked_on":"2021-08-16",
            "points":{"2021-05-31":15.30,"2021-07-30":14.65}})
        self.assertEqual([p["value"] for p in external.series(self.cache,"HSI")],[15.30,14.65])
        yields = external.series(self.cache,"HSI","yields")
        self.assertEqual(yields,[dict(date="2021-05-31",value=2.84,source_url=hk.HOST+PATH+"#page=2")])
        merged = external.monthly_last(yields+[dict(date="2021-06-30",value=3),
                                              dict(date="2021-05-07",value=3.6)])
        self.assertEqual([p["value"] for p in merged],[2.84,3])
        self.assertEqual(external.series(self.cache,"HKTECH")[0]["value"],-18.56)
        sample["rows"]["HSI"]["pe"] = 25
        self.assertRaises(ValueError,hk.update,self.cache,None,{"2021-05":sample},"2021-06-04")
        self.assertEqual(hk.archive(self.cache)["2021-05"]["rows"]["HSI"]["pe"],15.30)

    def test_negative_disclosure_kept_on_plot_excluded_from_percentile(self):
        points = [{"date":f"2022-{i:02d}-01","value":v} for i,v in enumerate([8,10,12,-7,10],1)]
        m = history.historical_metric("pe",points,"2022-05-01","月报")
        self.assertEqual((m["percentile"],m["comparison_count"],m["count"]),(50,3,5))
        self.assertIsNone(history.historical_metric("pe",points[:-1],"2022-04-01","月报")["percentile"])

    @patch.object(hk,"benchmark_closes",return_value=PRICES)
    def test_collection_is_bounded_and_never_erases_last_good_history(self,_):
        urls = []
        def read(url):
            urls.append(url)
            return LIST if url==hk.LISTING else b"file"
        with patch.object(hk,"report",return_value=self.sample()):
            for _ in range(2):
                hk.collect(self.cache,None,"2021-06-01",read)
        self.assertEqual(urls,[hk.LISTING,hk.HOST+PATH])
        hk.collect(self.cache,None,"2021-06-02",read)
        self.assertEqual(urls[-1],hk.LISTING)
        hk.collect(self.cache,None,"2021-06-03",lambda _:b"unrecognized")
        self.assertEqual(len(hk.archive(self.cache)),1)
