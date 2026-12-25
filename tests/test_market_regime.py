import copy
from datetime import datetime,timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"deploy/tencent-preview"),*sys.path]):
    import market_regime as regime
    from research_assistant import chat
    from research_assistant_skills import Published
    from research_fast import HISTORY_PROMPT
    from request_usage import opening_card
from pipeline.calendar import SHANGHAI, is_trading_day


class Analogues(TestCase):
    def setUp(self):
        self.now=datetime(2026,12,13,12,tzinfo=SHANGHAI)
        days=[self.now.date()-timedelta(days=i) for i in range(340)]
        self.days=[d.isoformat() for d in reversed(days) if is_trading_day(d)]
        self.prices=[[d,100.0] for d in self.days]
        self.rows=[dict(date=day,up_count=6,flat_count=2,down_count=2,advancing_pct=60,pe_ttm=12,
                        trading_amount=150,sh_amount=90,sz_amount=60,amount_basis="x") for day in self.days]
        self.through=self.days[-1]
        self.close=dict(date=self.through,sse_change_pct=-1.0,text="上证指数下跌")
        self.prices[-1][1]=99.0

    def build(self):
        return regime.build({"history":self.rows},{"source":"index_daily","series":{"000001.SH":self.prices}},self.close)

    def test_disjoint_windows_and_strict_as_of(self):
        self.rows[-1].update(trading_amount=162,sh_amount=102)
        result=self.build()
        self.assertEqual((result["amount_vs20"],result["majority_days"],result["divergent"]),(8,5,True))
        self.assertEqual(result["change_5d"],-1)
        samples=result["comparison"]["samples"]
        self.assertEqual(len(samples),5)
        idx=[self.days.index(r["date"]) for r in samples]
        self.assertTrue(all(abs(i-j)>20 for i in idx for j in idx if i!=j))
        self.assertTrue(all(s["later"]["20"]["through"]<result["from_5d"] for s in samples))
        self.prices.append(["2026-12-14",2000])
        self.rows.append({**self.rows[-1],"date":"2026-12-14"})
        self.assertEqual(result,self.build())
        self.assertNotIn("comparison",regime.observed(result,self.through))
        self.assertFalse(regime.observed(result,"2026-12-10"))
        first=samples[0]
        self.prices[idx[0]+1][1]=110
        changed=self.build()["comparison"]["samples"]
        self.assertEqual(first["date"],changed[0]["date"])
        self.assertEqual(changed[0]["later"]["1"]["change"],10)

    def test_gap_in_forward_window_is_not_interpolated(self):
        samples=self.build()["comparison"]["samples"]
        first=samples[0]
        idx=self.days.index(first["date"])
        self.prices[idx+3][1]=None
        updated=self.build()["comparison"]["samples"][0]
        self.assertEqual(first["date"],updated["date"])
        self.assertEqual(list(updated["later"]),["1"])

    def test_missing_sessions_disagreeing_basis_and_stale_prices(self):
        self.rows[-14]["sh_amount"]=1
        self.assertNotIn("comparison",self.build())
        self.rows[-14]["sh_amount"]=90
        self.rows[-14]["amount_basis"]="old"
        self.assertNotIn("comparison",self.build())
        self.rows[-14]["amount_basis"]="x"
        self.prices[-1][1]=105
        self.assertNotIn("comparison",self.build())
        self.prices[-1][1]=99
        self.rows.pop(-4)
        self.assertNotIn("comparison",self.build())
        self.rows[-1]["advancing_pct"]=35
        self.assertIsNone(self.build())

    def test_assistant_and_opening_card_use_same_observations(self):
        observation=self.build()
        snapshot=dict(schema_version=1,source="minimax_market_reading",signals=[],regime=observation,
                      trade_date="2026-12-13",status="closed",close_facts=self.close)
        card=opening_card("market-reading",snapshot,"2026-12-13")[1]
        self.assertEqual(card["regime"],observation)
        with TemporaryDirectory() as directory:
            root=Path(directory)
            store=Published(self.now,root,root)
            store.out.mkdir()
            (store.out/"market-reading.json").write_text(json.dumps(snapshot))
            events=[]
            chat({"question":HISTORY_PROMPT},"unused",lambda k,**d:events.append(d),now=self.now,
                 model=lambda *a,**k:self.fail("should not use a model"),snapshots=lambda _:store)
            answer=events[-1]["answer"]
            self.assertIn(observation["comparison"]["samples"][0]["date"],answer)
            self.assertIn("\n",answer)
            self.assertNotIn("\\n",answer)
            self.assertIn("不能据此",answer)
            self.assertNotIn("regime",store.compass(["历史对照"],"2026-12-09").facts)
