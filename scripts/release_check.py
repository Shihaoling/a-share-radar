"""Test and fingerprint the Tencent workbench without deploying it.

prepare runs in the project checkout. inventory also works from stdin on
the installed host. verify compares hashes without opening a network socket.
Keep receipts and the build manifest outside the public web root.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = "deploy/tencent-preview"
DATA_CONFIG = ("relay-active.json", "quote-cadence.json", "economic-calendar-sources.json",
               "trend-brief-sources.json")
UNITS = ("ashare-*.service", "ashare-*.timer", "ashare-*.path", "ashare-*.service.d/*.conf")
WEB = ("*.js", "*.css", "*.html", "*/*.js", "*/*.css", "*/*.html",
       "reports/pdfjs-*/*.js", "reports/pdfjs-*/wasm/*.js", "reports/pdfjs-*/wasm/*.wasm",
       "reports/pdfjs-*/cmaps/*.bcmap", "reports/pdfjs-*/iccs/*.icc",
       "reports/pdfjs-*/standard_fonts/*.pfb", "reports/pdfjs-*/standard_fonts/*.ttf",
       "reports/pdfjs-*/LICENSE", "reports/pdfjs-*/*/LICENSE*")
ESSENTIAL = {
    "sessions": ("calendar","market_calendar_sync","closing_universe","cycle_issuer_history",
                 "valuation_hk_monthly"),
    "orders": ("index_orders","order_flows","order_h5","order_push","order_session","restore_index_minutes"),
    "close": ("index_turnover","market_endpoint_consistency","market_pulse","market_fundamentals","market_fundamentals_history","global_indices"),
    "recovery": ("market_gap_recovery","cloud_minute_recovery","closing_index_supplement","cloud_quote_recovery","cloud_quote_schedule",
                 "quote_cadence","intraday_chart","etf_liquidity","recovery_receipts","stock_minute_recovery"),
    "funds": ("funds","otc_funds","listed_directory","fund_nav_cache","fund_valuation","research_fund_lookup",
              "daily_valuations"),
    "assistant": ("research_assistant","research_compass","research_briefs_sources","research_reports","research_valuation",
                  "research_intraday","research_panel_reading","research_metric_answers","research_native","research_public_search","research_guide"),
    "news": ("cloud_news","news_incremental","document_queue","disclosure_queue",
             "disclosure_validation","model_plan"),
    "ui": ("frontend","workbench_build","admin_account_dom"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return digest(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())


def inventory(base, patterns, prefix, skip=()):
    """No account data, production logs, data views, links or macOS resource forks."""
    result = {}
    for pattern in patterns:
        for file in base.glob(pattern):
            relative=file.relative_to(base)
            if (relative.parts[0] in skip or any(s.startswith(".") for s in relative.parts)
                    or file.is_symlink() or not file.is_file() or file.resolve()!=file.absolute()):
                continue
            result[prefix+"/"+relative.as_posix()]=digest(file.read_bytes())
    return result


def components(deploy, pipeline, web, admin, units):
    files=inventory(deploy,("*.py","nginx*.conf",*DATA_CONFIG),DEPLOY)
    files.update(inventory(units,UNITS,"systemd"))
    # The GitHub Pages command pipeline/trend_snapshot.py is not a server module.
    files.update(inventory(pipeline,("*.py",),"pipeline",("trend_snapshot.py",)))
    files.update(inventory(web,WEB,"web",("data","admin","assets")))
    files.update(inventory(admin,("*.js","*.css","*.html"),"web/admin"))
    return files


def installed():
    app=Path("/opt/ashare-radar-preview")
    site=Path("/srv/ashare-radar-preview")
    web=site/"public"
    result=components(app/DEPLOY,app/"runtime/pipeline",web,site/"private-admin",Path("/etc/systemd/system"))
    result.update(inventory(web,("assets/workbench-*.js","assets/workbench-*.css",
                                 "assets/workbench-*.gz","assets/workbench-*.br"),"web"))
    return result


def sources(root):
    files=components(root/DEPLOY,root/"pipeline",root/"web",root/"web/admin",root/DEPLOY)
    tests=inventory(root/"tests",("test_*.py","*.js"),"tests")
    for names in ESSENTIAL.values():
        for name in names:
            if "tests/test_"+name+".py" not in tests:
                raise ValueError(f"Missing regression suite: {name}")
    scripts=inventory(root/"scripts",("build_workbench.py","release_check.py"),"scripts")
    return files, fingerprint({**files,**tests,**scripts})


def tests(root):
    # Run discovery in a clean Python process, without inheriting a staged
    # deployment tree or sharing its module cache. The receipt stores counts only.
    start=time.monotonic()
    proc=subprocess.run([sys.executable,"-B","-m","unittest","discover","-s","tests","-v"],
                        cwd=root,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"},
                        capture_output=True,text=True,timeout=600)
    if proc.returncode:
        sys.stderr.write(proc.stderr[-4500:])
        raise RuntimeError("Regression tests failed")
    counts={}
    for key,names in ESSENTIAL.items():
        counts[key]=0
        for suite in names:
            done=re.findall(r"\(test_"+re.escape(suite)+r"\.[^\n)]+\) .*?\bok$",proc.stderr,re.M)
            if not done:
                raise RuntimeError("No passing checks recorded for test_"+suite)
            counts[key]+=len(done)
    ran=re.search(r"^Ran (\d+) tests? in ",proc.stderr,re.M)
    if not ran:
        raise ValueError("Missing unittest result")
    skipped=len(re.findall(r"\.\.\. skipped ",proc.stderr))
    return dict(ran=int(ran[1]),skipped=skipped,essential=counts,seconds=round(time.monotonic()-start,2))


def revision(root):
    if not shutil.which("git"):
        return None
    def git(*args):
        return subprocess.run(["git",*args],cwd=root,capture_output=True,text=True,timeout=30)
    ref=git("rev-parse","--verify","HEAD")
    if ref.returncode:
        return None
    changes=git("status","--porcelain","--untracked-files=normal")
    return dict(head=ref.stdout.strip(),dirty=bool(changes.stdout) if not changes.returncode else None)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def built_files(built):
    """Match all entry points, every bundle and both encodings to their manifest."""
    manifest=json.loads((built/"manifest.json").read_bytes())
    if set(manifest["assets"])!={"style","early","main","sections","tools","insights","detailstyle","detailcore"}:
        raise ValueError("Incomplete workbench")
    expected={"web/index.html":manifest["index_sha256"],
              "web/reports/index.html":manifest["reader"]["sha256"]}
    if set(manifest.get("details",{}))!={"asset","sector"}:
        raise ValueError("Missing detail entry")
    for page,item in manifest["details"].items():
        if item["path"]!=f"{page}/index.html":
            raise ValueError("Invalid detail entry")
        expected["web/"+item["path"]]=item["sha256"]
    for key,item in manifest["assets"].items():
        streams=item.get("encoded",{})
        inline=key=="early" and item.get("embedded") is True
        if set(streams)!=(set() if inline else {"gz","br"}):
            raise ValueError("Missing compressed stream")
        name=item["path"]
        if not re.fullmatch(r"assets/workbench-"+key+r"\.[a-f0-9]{16}\.(js|css)",name):
            raise ValueError("Invalid bundle name")
        expected["web/"+name]=item["sha256"]
        for ext,encoded in streams.items():
            if encoded["path"]!=f"{name}.{ext}":
                raise ValueError("Inconsistent compressed stream")
            expected["web/"+encoded["path"]]=encoded["sha256"]
    published=inventory(built,("index.html","reports/index.html","sector/index.html","asset/index.html","assets/*"),"web")
    if published!=expected:
        raise ValueError("Release build failed integrity check")
    return published


def calendar_status(day=None):
    """Fail closed if this release would be using an unverified current year."""
    from datetime import date
    sys.path[:0]=[str(ROOT),str(ROOT/DEPLOY)]
    try:
        from pipeline.calendar import KNOWN_YEARS, shanghai_now
        from global_indices import CALENDAR_YEARS
    finally:
        del sys.path[:2]
    day=day or shanghai_now().date()
    markets={"CN":KNOWN_YEARS,**CALENDAR_YEARS}
    if any(day.year not in years for years in markets.values()):
        raise ValueError(f"Missing verified exchange calendar for {day.year}")
    end=min(max(years) for years in markets.values())
    remaining=(date(end,12,31)-day).days
    return dict(as_of=str(day),through={k:max(v) for k,v in markets.items()},
                remaining_days=remaining,update_due=remaining<=90)


def prepare(target):
    if not shutil.which("node"):
        raise RuntimeError("Node is required for the browser contract tests and compressed bundles")
    target=target.resolve()
    if target.is_relative_to((ROOT/"web").resolve()):
        raise ValueError("Choose a private output directory")
    target.mkdir(parents=True,exist_ok=True)
    files,source_hash=sources(ROOT)
    calendars=calendar_status()
    if calendars["update_due"]:
        print("Exchange calendar update due within 90 days",file=sys.stderr)
    start=utc()
    git=revision(ROOT)
    checked=tests(ROOT)
    with TemporaryDirectory(dir=target,prefix=".prepare-") as tmp:
        work=Path(tmp)
        built=work/"build"
        subprocess.run([sys.executable,"-B","scripts/build_workbench.py","--compress","--out",str(built)],
                       cwd=ROOT,check=True,timeout=120)
        if sources(ROOT)[1]!=source_hash or git!=revision(ROOT):
            raise ValueError("Release sources or revision changed during checks")
        files.update(built_files(built))
        receipt=dict(schema=1,started=start,finished=utc(),git=git,checks=checked,calendars=calendars,
                     source_sha256=source_hash,files=files)
        receipt["id"]=fingerprint(receipt)
        result=target/receipt["id"][:16]
        (work/"release.json").write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
        work.rename(result)
    return result


def verify(record,live):
    data={**record}
    if data.pop("id",None)!=fingerprint(data) or data.get("schema")!=1 or not data.get("files"):
        raise ValueError("Invalid release record")
    if not isinstance(live,dict) or not all(isinstance(s,str) and re.fullmatch("[0-9a-f]{64}",s)
                                            for s in live.values()):
        raise ValueError("Invalid installed inventory")
    expected=data["files"]
    if (not isinstance(expected,dict) or not all(isinstance(s,str) and re.fullmatch("[0-9a-f]{64}",s)
                                                for s in expected.values())):
        raise ValueError("Invalid release digests")
    changed=sorted(k for k,h in expected.items() if k in live and live[k]!=h)
    missing=sorted(expected.keys()-live.keys())
    return dict(id=record["id"],checked_at=utc(),checked=len(expected),
                matched=len(expected)-len(changed)-len(missing),changed=changed,missing=missing,
                extra_units=sorted(k for k in live.keys()-expected.keys() if k.startswith("systemd/")),
                ok=not (changed or missing))


def main():
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="action",required=True)
    pre=sub.add_parser("prepare")
    pre.add_argument("--out",type=Path,default=ROOT/".cache/releases")
    sub.add_parser("inventory")
    sub.add_parser("calendar")
    post=sub.add_parser("verify")
    post.add_argument("receipt",type=Path)
    post.add_argument("installed",type=Path)
    task=cli.parse_args()
    if task.action=="prepare":
        print(prepare(task.out)/"release.json")
    elif task.action=="inventory":
        print(json.dumps(installed(),sort_keys=True))
    elif task.action=="calendar":
        print(json.dumps(calendar_status(),sort_keys=True))
    else:
        result=verify(json.loads(task.receipt.read_bytes()),json.loads(task.installed.read_bytes()))
        print(json.dumps(result,indent=2,sort_keys=True))
        return int(not result["ok"])
    return 0


if __name__=="__main__":
    raise SystemExit(main())
