"""Regression cases for per-index cumulative quotes and effective-date membership."""
from datetime import datetime, timedelta
import json
import gzip
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy/tencent-preview"))
import index_turnover as it
from capital_flows import aggregate, reconciled, regular_amounts
from asset_research import intraday_liquidity
from research_assistant_skills import Published, turnover_fields
from research_panel_reading import _index_field
from market_opening import market_opening

DAY = "2026-12-18"
NOW = datetime.fromisoformat(DAY + "T10:00:00+08:00")
CODE = "399006.SZ"
ID = "sz399006"


def symbol(code):
    return code + (".SH" if code.startswith("6") else ".SZ")


def reference(code=CODE):
    dropped = [symbol(s) for s in it.CHANGES[code][1]]
    other = [f"30{9000+i:04}.SZ" for i in range(it.COMPONENTS[code] - len(dropped))]
    return dict(code=code, method="index_weight", status="ready", as_of="2026-11-30",
                members=[{"code": s} for s in dropped + other])


def quote(code, at=NOW):
    return dict(id=code, provider="stock_api", price=50, previous_close=49, quote_timestamp=at.isoformat(),
                quote_date=at.date().isoformat(), volume=500, amount=25000, volume_unit="share",
                timestamp_quality="source_reported")


def daily(day=DAY):
    return dict(kind="index", code=CODE, liquidity={
        key: dict(as_of=day, value=value, unit=unit, source="index_daily")
        for key, value, unit in (("amount", 2500333, "元"), ("volume", 50000.00000001, "股"))})


class IndexTurnover(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.roster = it.effective_roster(reference(), CODE, DAY)
        self.quotes = {r["code"]: quote(r["code"]) for r in self.roster["members"]}
        self.ids = list(self.quotes)
        self.tick = dict(quote(ID), amount=99999999, volume_unit="unknown")

    def save(self, key, obj):
        file = self.root / key
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(obj))

    def test_first_effective_day_and_later_weights(self):
        for code, n in zip(("399001.SZ", CODE, "000300.SH", "000905.SH", "000688.SH"), (30, 7, 30, 50, 5)):
            before = reference(code)
            today = it.effective_roster(before, code, "2026-12-14")
            self.assertIs(before, it.effective_roster(before, code, "2026-12-11"))
            self.assertEqual("2026-11-30", before["as_of"])
            self.assertEqual("2026-12-14", today["as_of"])
            self.assertEqual(len(before["members"]), len(today["members"]))
            self.assertEqual(n, len([r for r in today["members"] if r not in before["members"]]))
            self.assertTrue(all(dict(code=symbol(k)) in today["members"] for k in it.CHANGES[code][0]))
            newer = dict(before, as_of="2026-12-17")
            self.assertIs(newer, it.effective_roster(newer, code, DAY))

    def test_corrupt_stale_or_unrelated_list(self):
        pack = reference()
        for item in (dict(pack, as_of="2026-12-19"), dict(pack, as_of="2026-11-29"), dict(pack, code="399001.SZ"),
                     dict(pack, members=pack["members"][1:]), dict(pack, members=[pack["members"][0]]*100),
                     dict(pack, members=[{"code": "600000.SH"}]+pack["members"][1:]),
                     dict(pack, members=[{"code": "301100.SZ"}]+pack["members"][1:])):
            self.assertFalse(it.effective_roster(item, CODE, DAY))
        self.assertFalse(it.effective_roster(pack, CODE, "2027-02-01"))
        self.assertIs(pack, it.effective_roster(pack, "000001.SH", DAY))

    def test_partial_sum_does_not_multiply_or_mix_clocks(self):
        self.quotes.pop(self.ids[0])
        self.quotes[self.ids[1]] = quote(self.ids[1], NOW - timedelta(seconds=120))
        snap = it.constituent_sample(self.roster, self.quotes, NOW)
        self.assertEqual((99*25000, 99*500), (snap["amount"], snap["volume"]))
        self.assertIn("99/100", snap["turnover_basis"])
        self.assertIn("09:58:00", snap["turnover_at"])
        self.assertEqual(snap["turnover_until"], NOW.isoformat())
        self.assertEqual(self.tick["quote_timestamp"], it.attach(self.tick, {ID:snap})["quote_timestamp"])

    def test_bad_times_units_other_names_and_dates(self):
        self.quotes.pop(self.ids[0])
        self.quotes[self.ids[1]]["volume_unit"] = "unknown"
        for invalid in (quote(self.ids[2], NOW - timedelta(seconds=121)), quote(self.ids[2], NOW - timedelta(days=1)),
                        quote(self.ids[3]), dict(quote(self.ids[2]), amount=float("nan")),
                        quote(self.ids[2], NOW + timedelta(seconds=1)), dict(quote(self.ids[2]),provider="other")):
            self.quotes[self.ids[2]] = invalid
            self.assertFalse(it.constituent_sample(self.roster, self.quotes, NOW))

    def test_market_totals_cannot_escape_even_on_cold_start(self):
        unready = it.attach(self.tick, {})
        self.assertNotIn("amount", unready)
        self.assertNotIn("volume", unready)
        self.assertEqual(99999999, self.tick["amount"])
        sh = dict(self.tick, id="sh000001")
        self.assertIs(sh, it.attach(sh, {}))
        self.assertFalse(turnover_fields(self.tick, live=True))
        self.assertFalse(intraday_liquidity(self.tick, NOW))

    def test_first_paint_preserves_units_and_rejects_raw_totals(self):
        def render(tick):
            feed = {"live-quotes":{"market":[tick]}}
            return next(q for q in market_opening(feed,NOW)["market"] if q["id"] == ID)
        self.assertNotIn("amount", render(self.tick))
        snap = it.constituent_sample(self.roster, self.quotes, NOW)
        tick = it.attach(self.tick, {ID:snap})
        self.assertEqual(render(tick)["amount"], snap["amount"])
        self.assertEqual(render(tick)["volume_unit"], "share")
        self.assertNotIn("turnover_basis",render(dict(tick, turnover_basis="成分估算 · 1/100 只")))
        self.assertNotIn("volume",render(dict(tick, turnover_at=DAY+"T11:00:00+08:00")))
        self.assertNotIn("volume",render(dict(tick, turnover_basis="成分日线",turnover_at=DAY)))

    def test_formal_has_priority_and_other_day_cannot_attach(self):
        snapshot = it.constituent_sample(self.roster, self.quotes, NOW)
        proof = it.closed(daily(), CODE, DAY)
        self.assertEqual(proof["volume"], 50000)
        self.assertTrue(it.accept(snapshot, proof))
        self.assertFalse(it.accept(proof, snapshot))
        self.assertFalse(it.accept(snapshot, dict(snapshot, turnover_at=DAY+"T09:58:00+08:00")))
        self.assertFalse(it.closed(daily(), CODE, "2026-12-17"))
        wrong = daily()
        wrong["liquidity"]["amount"]["unit"] = "千元"
        self.assertFalse(it.closed(wrong, CODE, DAY))
        self.assertNotIn("amount", it.attach(dict(self.tick, quote_date="2026-12-21"), {ID:proof}))

    def test_weekend_restart_and_day_switch(self):
        self.save(f"relay/capital-flows/index-{CODE}.json", reference())
        self.save(f"quote-output/valuation-history/index/{CODE}.json", daily())
        quotes = {ID:self.tick}
        snap = it.readings(self.root, self.quotes, quotes, NOW)[ID]
        self.assertIn("估算", snap["turnover_basis"])
        latest = it.readings(self.root, self.quotes, quotes, NOW + timedelta(days=2))[ID]
        self.assertEqual(latest["amount"], 2500333)
        self.assertEqual(latest["turnover_at"], DAY)
        tomorrow = NOW + timedelta(days=3)
        self.assertNotIn(ID, it.readings(self.root, self.quotes, {ID:quote(ID, tomorrow)}, tomorrow))

    def test_assistant_detail_and_overview_agree(self):
        store = Published(NOW, self.root, self.root)
        feed = dict(source="sxdata_relay", trade_date=DAY, market=[self.tick])
        store.cache[store.out,"live-quotes.json"] = feed
        field = lambda data: _index_field(store, data, CODE, ID, "amount", DAY)
        self.assertFalse(field({}))
        snap = it.constituent_sample(self.roster, self.quotes, NOW)
        tick = it.attach(self.tick, {ID: snap})
        feed["market"] = [tick]
        self.assertEqual(field({})["value"], snap["amount"])
        self.assertIn("估算", field({})["basis"])
        self.assertEqual(field(daily())["value"], 2500333)
        self.assertIn("估算", intraday_liquidity(tick, NOW)["amount"]["label"])
        self.assertEqual(turnover_fields(tick, live=True)["turnover_at"], NOW.isoformat())

    def test_moneyflow_uses_adjusted_members_and_checks_both_legs(self):
        row = dict(key="trade", currency="CNY", basis="分档", as_of=DAY, inflow=25000, outflow=25001)
        packet = dict(day=DAY, items={c:[row] for c in self.ids})
        result = aggregate(CODE, reference(), packet)
        self.assertEqual(result[0]["inflow"], 2500000)
        self.assertEqual(result[0]["coverage"]["roster_as_of"], "2026-12-14")
        self.save(f"valuation-history/index/{CODE}.json", daily())
        self.assertTrue(reconciled(CODE, result, self.root))
        for key in ("inflow","outflow"):
            self.assertFalse(reconciled(CODE, [{**result[0], key:1000}], self.root))

    def test_verify_membership_before_permitting_distinct_order_flow_scope(self):
        self.save(f"valuation-history/index/{CODE}.json", daily())
        amounts = {c: 25003.33 for c in self.ids}
        trade = dict(key="trade", as_of=DAY, coverage=dict(matched=100),
                     basis="分档", inflow=2520500, outflow=2520430)
        self.assertFalse(reconciled(CODE, [trade], self.root, reference(), {}))
        ok = reconciled(CODE, [trade], self.root, reference(), amounts)
        self.assertIn("范围有差异", ok[0]["basis"])
        self.assertEqual(trade["inflow"], ok[0]["inflow"])
        self.assertFalse(reconciled(CODE, [dict(trade,coverage=dict(matched=99))], self.root,reference(),amounts))
        self.assertFalse(reconciled(CODE, [dict(trade,inflow=2900000,outflow=2900000)], self.root,reference(),amounts))
        amounts.pop(self.ids[0])
        self.assertFalse(reconciled(CODE, [trade], self.root, reference(), amounts))

    def test_regular_amount_archive_validates_provenance_and_units(self):
        file = self.root / "research/equity/daily/20261218.json.gz"
        file.parent.mkdir(parents=True)
        row = dict(ts_code="300001.SZ",trade_date=DAY,amount=2.513,amount_unit="CNY_1000")
        data = dict(complete=True,trade_date=DAY,row_count=1,source="stock_api",rows=[row])
        def read(**changes):
            file.write_bytes(gzip.compress(json.dumps(dict(data, **changes)).encode()))
            return regular_amounts(self.root, DAY)
        self.assertEqual(read(), {"300001.SZ":2513})
        self.assertFalse(read(complete=False))
        self.assertFalse(read(trade_date="2026-12-17"))
        self.assertFalse(read(rows=[dict(row,amount_unit="CNY")]))
        self.assertFalse(read(row_count=2,rows=[row,row]))
        file.write_bytes(b'broken')
        self.assertFalse(regular_amounts(self.root,DAY))
