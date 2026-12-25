"""Project a short, private list of public instrument and report identifiers.

The existing dashboard publisher owns this file. Workers need no access to
identities, search terms, raw requests, account records or visitor histories.
Never put this projection in a dashboard, public directory or prompt.
"""
from pathlib import Path
import re
import sqlite3
import time

from public_snapshot_db import readonly, snapshot_query


STOCK = re.compile(r"[0-9]{6}\.(?:SH|SZ|BJ)")
SECTOR = re.compile(r"[0-9]{6}R?\.(?:SH|SZ|SI|TI)")
ITEM = re.compile(r"/data/reports/(?:items|guides)/([a-f0-9]{24})\.json")
SECTOR_NAME = re.compile(r"[\w +&·（）()/.-]{2,48}")


def _list(path, sql, params=()):
    if not path.is_file():
        return []
    def bounded(*args, **kwargs):
        db=readonly(*args, **kwargs)
        deadline=time.monotonic()+.06
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1500)
        return db
    try:
        return snapshot_query(path, sql, params, many=True, reader=bounded)
    except (OSError, sqlite3.Error):
        # A busy source must never hold up pricing or alter a model allowance.
        return []


def project(state, stamp):
    state=Path(state)
    account=state/"account/accounts.sqlite3"
    def saved(kind, pattern, limit):
        records=_list(account, """SELECT code FROM favorites WHERE kind=?
            GROUP BY code ORDER BY count(*) DESC,max(saved_at) DESC,code LIMIT ?""",(kind,limit))
        return [v for v, in records if isinstance(v,str) and pattern.fullmatch(v)]
    stocks=saved("stock",STOCK,160)
    sectors=saved("sector",SECTOR,80)
    names=[]
    if sectors:
        # The favorite label is editable. Only use the canonical catalogue.
        query=("SELECT DISTINCT name FROM assets WHERE kind='sector' AND code IN ("
               +",".join("?" for _ in sectors)+") ORDER BY name")
        names=[name for name, in _list(state/"asset-research/research.sqlite3",query,sectors)
               if isinstance(name,str) and SECTOR_NAME.fullmatch(name)]
    seen=_list(state/"visitors/visits.sqlite3",
        """SELECT path FROM visits WHERE epoch BETWEEN ? AND ? AND status IN (200,304)
           AND (path GLOB '/data/reports/items/*.json' OR path GLOB '/data/reports/guides/*.json')
           GROUP BY path ORDER BY max(epoch) DESC,path LIMIT 128""",(int(stamp)-3600,int(stamp)))
    reports=list(dict.fromkeys(m[1] for path, in seen if isinstance(path,str) and (m:=ITEM.fullmatch(path))))[:64]
    return dict(updated_at=int(stamp),stocks=stocks,sectors=sectors,sector_names=names,reports=reports)


def publish(state, stamp, writer):
    try:
        writer(Path(state)/"request-usage/disclosure-interest.json",project(state,stamp))
        return True
    except (OSError,ValueError,sqlite3.Error):
        return False
