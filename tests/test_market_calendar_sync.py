"""The browser and scheduled workers should show the same local business date."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from pipeline.calendar import is_trading_day

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"deploy/tencent-preview"))
from global_indices import completed_bars, session


class CalendarParity(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"),"browser calendar requires node")
    def test_published_global_quote_keeps_actual_local_date_and_final_auction_time(self):
        text=(ROOT/"web/app.js").read_text()
        cases=[]
        for code,close in (("HSI","2026-12-24T12:10:00+08:00"),
                           ("HKTECH","2026-12-31T12:10:00+08:00"),
                           ("HSI","2026-12-18T16:10:00+08:00"),
                           ("SPX","2026-07-08T16:00:00-04:00"),
                           ("IXIC","2026-12-18T16:00:00-05:00"),
                           ("DJI","2026-12-24T13:00:00-05:00")):
            day=close[:10]
            now=datetime.fromisoformat(close)+timedelta(minutes=15)
            source=[{"ts_code":code,"trade_date":day,"close":20200,"pre_close":20000}]
            bar=completed_bars(source,code,now)[day]
            cases.append({"code":code,"now":now.isoformat(),"bar":bar,"date":day,"close":close})
        program=("const finite=Number.isFinite;\n"
                 +text[text.index("const chinaDate="):text.index("function selectedMarket(")]
                 +"\nconst samples="+json.dumps(cases)+""";
                 process.stdout.write(JSON.stringify(samples.map(sample=>{
                    const quote=displayQuote({id:sample.code,history:[sample.bar]},new Date(sample.now));
                    return [quote.day,quote.price,quote.time];
                 })));""")
        result=subprocess.run(["node","-"],text=True,input=program,capture_output=True,timeout=10,check=True)
        expected=[[x["date"],20200,int(datetime.fromisoformat(x["close"]).timestamp()*1000)] for x in cases]
        self.assertEqual(json.loads(result.stdout),expected)

    @unittest.skipUnless(shutil.which("node"),"browser calendar requires node")
    def test_market_sessions_at_local_open_and_close(self):
        text=(ROOT/"web/app.js").read_text()
        # Use the shipped Market Clock code directly in a different host timezone.
        program=("""
        const state={liveQuotes:{}};
        """+text[text.index("const indexMarketClocks="):text.index("let overviewIndexSessions;")]
            +text[text.index("function mainlandClosed("):text.index("function overviewPulse(")]
            +"""
        const outcome=[];
        for(const market of ['CN','HK','US']){
          if(expectedIndexSession(market,Date.UTC(2028,0,4,16))!==null)throw Error(market);
        }
        for(let dt=Date.UTC(2026,0,1);dt<Date.UTC(2028,0,1);dt+=86400000){
          const iso=new Date(dt).toISOString().slice(0,10);
          const expected=(market,h,m)=>expectedIndexSession(market,dt+(h*60+m)*60000);
          outcome.push([iso,expected('CN',1,30),expected('HK',1,30),expected('US',16,1),
            expected('CN',1,29),expected('HK',1,29),expected('US',12,0),priorMainlandSession(iso)]);
        }
        process.stdout.write(JSON.stringify(outcome));
        """)
        result=subprocess.run(["node","-"],text=True,input=program,capture_output=True,
                              timeout=10,check=True)
        rows=json.loads(result.stdout)
        self.assertEqual(len(rows),730)
        for market in ("HK","US"):
            self.assertFalse(session(market,date(2028,1,4)))
            self.assertFalse(session(market,date(2014,12,31)))

        prior=None
        for i,(key,cn,hk,us,*rest) in enumerate(rows):
            day=date(2026,1,1)+timedelta(days=i)
            self.assertEqual(key,day.isoformat())
            self.assertEqual(cn,key if is_trading_day(day) else None,key)
            self.assertEqual(hk,key if session("HK",day) else None,key)
            self.assertEqual(us,key if session("US",day) else None,key)
            self.assertEqual(rest[:3],[None,None,None],key)
            if prior:
                self.assertEqual(rest[-1],prior,key)
            if cn:
                prior=cn
