"""Validate unambiguous, adjacent relative-return clauses in report summaries.

The archive of broker material and the stored model response stay intact.
Only a derived display copy changes, and it identifies the arithmetic as such.
"""
from decimal import Decimal
import re

BENCH=r"(?:沪深\s*300|中证\s*(?:500|1000|全指)|上证(?:综指|指数|综合指数|50)|深证成指|创业板指|万得全A|Wind全A)(?:指数)?"
CLAUSE=re.compile(
    r"(?P<subject>指数|板块|行业|概念|申万[\u4e00-\u9fff]{2,9})"
    r"(?P<left>上?涨|下?跌)(?:了|幅为)?\s*(?P<a>\d{1,3}(?:\.\d{1,4})?)\s*[%％]"
    r"\s*[，,、]\s*(?:而|同期)?(?P<benchmark>"+BENCH+r")"
    r"(?P<right>上?涨|下?跌)(?:了|幅为)?\s*(?P<b>\d{1,3}(?:\.\d{1,4})?)\s*[%％]"
    r"(?P<relative>\s*[，,]\s*(?:并称|前者|该板块|该行业)?(?P<word>跑赢|跑输|领先|落后)(?P<target>"+BENCH+r")?"
    r"(?:约|达)?\s*(?P<given>\d{1,3}(?:\.\d{1,4})?)\s*(?:个百分点|百分点|pct))"
    r"(?=[；;，,。！\s]|$)",re.I)


def checked_result(result):
    if not isinstance(result,dict) or not isinstance(result.get("text"),str):
        return result
    checks=[]
    def reconcile(match):
        key=lambda s:re.sub(r"\s+|指数$","",s).casefold()
        if match["target"] and key(match["target"])!=key(match["benchmark"]):
            return match[0]
        a=Decimal(match["a"])*(-1 if "跌" in match["left"] else 1)
        b=Decimal(match["b"])*(-1 if "跌" in match["right"] else 1)
        if min(a,b)<-100 or a==b:
            return match[0]
        diff=a-b
        given=Decimal(match["given"])
        # A different excess-return definition or interval cannot be inferred.
        # Correct a reversed sign only if the absolute arithmetic also matches.
        higher=match["word"] in ("跑赢","领先")
        if higher==(diff>0) or abs(diff)!=given:
            return match[0]
        direction="高出" if diff>0 else "低"
        checks.append({"kind":"relative_sign","a_pct":float(a),"b_pct":float(b),"delta_pp":float(diff)})
        return match[0][:match.start("relative")-match.start()]+f"。按所列涨跌幅计算，前者比{match['benchmark']}{direction}{given:f}个百分点"
    text=CLAUSE.sub(reconcile,result["text"])
    if not checks:
        return result
    return {**result,"text":text,"arithmetic_checks":checks}
