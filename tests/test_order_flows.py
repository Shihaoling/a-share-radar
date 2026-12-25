import json
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"))
import order_flows as orders

DAY = "2026-12-23"


def when(t="10:22:17",day=DAY):
    return datetime.fromisoformat(day+"T"+t+"+08:00")


def quote(t="10:22:00", day=DAY):
    rows = []
    for market,code in [(1,"000001"),(0,"399001")]:
        row=dict(f12=code,f13=market,f124=int(when(t,day).timestamp()),f62=-50_000_000)
        for field,(buy,sell) in zip([64,70,76,82],[(10,45),(15,30),(37,25),(48,10)]):
            for i,v in enumerate([buy,sell,buy-sell]):
                row["f"+str(field+i)] = v*1_000_000
        rows.append(row)
    return {"total":2,"diff":rows}


def bars(*times):
    return dict(code="000001",market=1,klines=[t+",-100000000,76000000,24000000,-30000000,-70000000" for t in times])


def fail(url):
    raise OSError("offline")


class OrderFlowTests(unittest.TestCase):
    def test_snapshot_exchange_identity_time_and_legs(self):
        r=orders.snapshot(quote(),when())
        self.assertEqual(r["as_of"],"10:22:00")
        self.assertEqual(r["orders"]["main"],dict(buy=50000000,sell=150000000,net=-100000000))
        self.assertEqual([r["orders"][k]["net"] for k in orders.COLUMNS],
                         [-100000000,-70000000,-30000000,24000000,76000000])
        for change in (dict(f12="399001"),dict(f65="-"),dict(f64=-10),dict(f66=0),dict(f62=1),
                       dict(f76="Infinity"),dict(f124=int(when("10:12:00").timestamp()))):
            q=quote()
            q["diff"][0].update(change)
            with self.assertRaises(ValueError):
                orders.snapshot(q,when())
        for q in [quote(day="2026-12-22"),quote("11:00:00"),quote("09:29:00"),{"diff":quote()["diff"][:1]}]:
            with self.assertRaises(ValueError):
                orders.snapshot(q,when())
        self.assertEqual(orders.snapshot(quote("16:10:00"),when("16:30:00"))["as_of"],"15:00:00")

    def test_trading_clock_minute_order_and_non_additive_values(self):
        self.assertEqual(len(orders.CLOCK),240)
        data=bars(*(DAY+" "+hm for hm in orders.CLOCK))
        points=orders.nets(data,when("15:01:00"))
        self.assertEqual(points[-1],["15:00",-100000000,-70000000,-30000000,24000000,76000000])
        self.assertEqual(points[119][0],"11:30")
        self.assertEqual(points[120][0],"13:01")
        for t in ("2026-12-22 09:31",DAY+" 11:33",DAY+" 09:30",DAY+" 16:00",DAY+" 14:00"):
            with self.assertRaises(ValueError):
                orders.nets(bars(t),when())
        with self.assertRaises(ValueError):
            orders.nets(bars(DAY+" 09:32",DAY+" 09:31"),when())
        with self.assertRaises(ValueError):
            orders.nets(bars(DAY+" 09:31",DAY+" 09:31"),when())
        daily=orders.nets(bars("2026-12-22",DAY),when(),True)
        self.assertEqual([r[0] for r in daily],["2026-12-22"])
        opened=orders.nets(bars(DAY+" 10:22",DAY+" 10:23"),when())
        self.assertEqual([r[0] for r in opened],["10:22"])

    def test_post_close_reconciliation_and_archive_repair(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.MINUTES:bars(*(DAY+" "+hm for hm in orders.CLOCK)),
                    orders.SNAPSHOT:quote("15:00:00"),orders.DAILY:bars(DAY)}
            first=orders.collect(when("15:00:17"),output=root,fetch=values.__getitem__)
            archive=root/"intraday-archive"/(DAY+".json")
            archive.unlink()
            second=orders.collect(when("15:01:17"),output=root,fetch=fail)
            self.assertEqual(first,second)
            self.assertEqual(json.loads(archive.read_text()),first)
            for url in (orders.MINUTES,orders.DAILY):
                values[url]["klines"][-1]=values[url]["klines"][-1].replace(
                    "-100000000,76000000,24000000,-30000000","-101000000,77000000,24000000,-31000000")
            corrected=orders.collect(when("15:12:17"),output=root,fetch=values.__getitem__)
            for series in ("points","history"):
                self.assertEqual(corrected[series][-1][1],-101000000)
            self.assertEqual(json.loads(archive.read_text()),corrected)

    def test_keep_all_sessions_for_research_while_overview_stays_small(self):
        days=[DAY]
        for _ in range(120):
            days.insert(0,str(orders.previous_trading_day(days[0])))
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.MINUTES:bars(DAY+" 15:00"),orders.SNAPSHOT:quote("15:00:00"),orders.DAILY:bars(*days)}
            def step(t):
                return orders.collect(when(t),output=root,fetch=values.__getitem__)
            path=root/"order-history.json"
            one=step("15:00:17")
            self.assertEqual(len(one["history"]),20)
            self.assertEqual(len(json.loads(path.read_text())["history"]),120)
            self.assertNotEqual(json.loads(path.read_text())["date"],DAY)
            step("15:02:17")
            data=json.loads(path.read_text())
            self.assertEqual([r[0] for r in data["history"]],days)
            values[orders.DAILY]=bars(*days[-20:])
            step("15:12:17")
            self.assertEqual(json.loads(path.read_text()),data)
            self.assertEqual(len(json.loads((root/"intraday.json").read_text())["history"]),20)

    def test_clamped_clock_does_not_roll_back_one_exchange(self):
        def stamp(first,second):
            r=quote(first)
            r['diff'][1]['f124']=int(when(second).timestamp())
            return orders.snapshot(r,when('15:03:00'))
        first=stamp("15:00:09","15:00:03")
        next_pair=stamp("15:00:36","15:00:03")
        self.assertTrue(orders.advances(next_pair,first))
        self.assertFalse(orders.advances(first,next_pair))
        self.assertFalse(orders.advances(stamp("15:00:22","15:00:30"),next_pair))
        self.assertTrue(orders.advances(stamp("15:01:45","15:01:42"),next_pair))

    def test_closing_rechecks_even_if_240_minute_rows_present(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.MINUTES:bars(*(DAY+" "+hm for hm in orders.CLOCK)),
                    orders.SNAPSHOT:quote("15:00:00"),orders.DAILY:bars(DAY)}
            def step(t):
                return orders.collect(when(t),output=root,fetch=values.__getitem__)
            self.assertEqual(step("15:00:17")["closing"],"pending")
            final=bars(DAY+" 15:00")["klines"][0]
            values[orders.MINUTES]["klines"][-1]=final.replace(
                    "-100000000,76000000,24000000,-30000000","-101000000,77000000,24000000,-31000000")
            self.assertEqual(step("15:01:17")["closing"],"pending")
            values[orders.MINUTES]["klines"][-1]=final
            values[orders.SNAPSHOT]=quote("15:01:45")
            verified=step("15:02:17")
            self.assertEqual(verified["closing"],"confirmed")
            changed=quote("15:02:30")
            changed["diff"][1].update(f70=16_000_000,f72=-14_000_000,f62=-49_000_000)
            values[orders.SNAPSHOT]=changed
            self.assertEqual(step("15:02:47"),verified)
            self.assertEqual(json.loads((root/"intraday-archive"/(DAY+".json")).read_text()),verified)
            # A new correction confirmed by both independent net feeds is
            # still published, without mixing in a stale gross snapshot.
            for key in (orders.MINUTES,orders.DAILY):
                values[key]["klines"][-1]=values[key]["klines"][-1].replace(
                    "-100000000,76000000,24000000,-30000000","-101000000,77000000,24000000,-31000000")
            self.assertEqual(step("15:04:17")["closing"],"net")

    def test_retry_missing_previous_close_even_with_older_history(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.DAILY:bars("2026-12-21"),orders.SNAPSHOT:quote("09:30:08")}
            calls=[]
            def fetch(url):
                calls.append(url)
                return values[url]
            orders.collect(when("09:30:17"),output=root,fetch=fetch)
            self.assertNotIn(orders.MINUTES,calls)
            values[orders.DAILY]=bars("2026-12-22",DAY)
            packet=orders.collect(when("09:35:17"),output=root,fetch=fetch)
            self.assertEqual([r[0] for r in packet["history"]],["2026-12-21","2026-12-22"])
            orders.collect(when("09:40:17"),output=root,fetch=fetch)
            self.assertEqual(calls.count(orders.DAILY),2)

    def test_disruption_recovery_and_rollover(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.SNAPSHOT:quote(), orders.DAILY:bars("2026-12-22")}
            p=orders.collect(when(),output=root,fetch=values.__getitem__)
            self.assertEqual(p["points"],[])
            self.assertEqual(p["samples"][0][0],"10:22:00")
            values[orders.MINUTES]=bars(DAY+" 10:01",DAY+" 10:22")
            values[orders.SNAPSHOT]=quote("10:21:00")
            p=orders.collect(when(),output=root,fetch=values.__getitem__)
            self.assertEqual(p["snapshot"]["as_of"],"10:22:00")
            self.assertEqual(len(p["points"]),2)
            self.assertEqual(orders.collect(when("10:27:00"),output=root,fetch=fail),p)
            p=orders.collect(when("09:30:30","2026-12-24"),output=root,fetch=values.__getitem__)
            self.assertEqual(p["date"],"2026-12-24")
            self.assertNotIn("snapshot",p)
            self.assertNotIn("samples",p)
            self.assertEqual(p["points"],[])
            self.assertEqual(p,json.loads((root/"intraday.json").read_text()))

    def test_weekend_and_preopen_do_not_contact_provider(self):
        for ts in [when(day="2026-12-26"),when("09:29:59")]:
            calls=[]
            self.assertIsNone(orders.collect(ts,fetch=calls.append))
            self.assertFalse(calls)

    def test_a_failure_cannot_fabricate_a_cash_distribution(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            values={orders.MINUTES:bars(DAY+" 15:00"),orders.DAILY:bars(DAY)}
            p=orders.collect(when("15:01:00"),output=root,fetch=values.__getitem__)
            self.assertNotIn("snapshot",p)
            self.assertTrue((root/"intraday-archive"/(DAY+".json")).exists())
            self.assertEqual(p["points"][0][1],p["history"][0][1])
