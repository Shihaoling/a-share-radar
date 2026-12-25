"""Aggregate Nginx visitor access logs into a private SQLite store and an admin-only snapshot.

Nginx writes one JSON line per public HTTPS request (see log_format visitor in nginx.conf).
This worker incrementally parses new lines, stores them in a dedicated database, and
publishes an atomic aggregate for the administration console. The console never opens
the database directly.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

ACCESS_LOG = Path("/var/lib/ashare-radar-preview-nginx/visitor-access.log")
STATE = Path("/var/lib/ashare-radar-preview/visitors")
DB = STATE / "visits.sqlite3"
OFFSET = STATE / "offset.json"
SNAPSHOT = STATE / "admin-visitors.json"
SHANGHAI = timezone(timedelta(hours=8))
RETENTION_DAYS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    epoch INTEGER NOT NULL,
    at TEXT NOT NULL,
    ip TEXT NOT NULL,
    host TEXT NOT NULL,
    path TEXT NOT NULL,
    status INTEGER NOT NULL,
    ua TEXT NOT NULL,
    page INTEGER NOT NULL DEFAULT 0,
    dedup TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS visits_epoch ON visits(epoch);
CREATE INDEX IF NOT EXISTS visits_ip ON visits(ip);
CREATE TABLE IF NOT EXISTS overview_times(
    sample TEXT PRIMARY KEY, epoch INTEGER NOT NULL, device TEXT NOT NULL, cached INTEGER NOT NULL,
    outcome TEXT NOT NULL, retried INTEGER NOT NULL, first_byte INTEGER NOT NULL,
    preview INTEGER NOT NULL, elapsed INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS overview_times_epoch ON overview_times(epoch);
CREATE TABLE IF NOT EXISTS arrival_bins(
    day TEXT NOT NULL, segment TEXT NOT NULL, metric TEXT NOT NULL,
    ms INTEGER NOT NULL, hits INTEGER NOT NULL,
    PRIMARY KEY(day,segment,metric,ms)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS arrival_offsets(
    day TEXT PRIMARY KEY, inode INTEGER NOT NULL, size INTEGER NOT NULL
) WITHOUT ROWID;
"""
STATIC = re.compile(r"\.(?:js|css|json|png|jpe?g|gif|svg|ico|woff2?|map|txt)$", re.I)
NOISE = ("/data/", "/api/", "/internal/")


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    return db


def is_page(path):
    return not path.startswith(NOISE) and not STATIC.search(path) and "/data/" not in path


def parse_line(raw):
    try:
        row = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(row, dict):
        return None
    if "timing" in row:
        sample = row.get("timing")
        if set(row) != {"at", "timing"} or not isinstance(sample, str) or not isinstance(row["at"], str):
            return None
        match = re.fullmatch(r"([sl])([hn])([rew])([01])\.([0-9]{1,4})\.([0-9]{1,4})\.([0-9]{1,4})", sample)
        if not match:
            return None
        try:
            moment = datetime.fromisoformat(row["at"])
            if not moment.tzinfo:
                return None
            epoch = int(moment.timestamp())
        except (ValueError, OverflowError, OSError):
            return None
        device, cached, outcome, retry = match.groups()[:4]
        byte, preview, elapsed = (int(v) * 10 for v in match.groups()[4:])
        if not (0 < byte <= elapsed <= 60000 and (not preview or byte <= preview <= elapsed)):
            return None
        return {"timing": (epoch, device, int(cached == "h"), outcome, int(retry), byte, preview, elapsed)}
    ip, path, at = row.get("ip"), row.get("path"), row.get("at")
    if not isinstance(ip, str) or not ip or not isinstance(path, str) or not isinstance(at, str):
        return None
    try:
        moment = datetime.fromisoformat(at)
    except ValueError:
        return None
    status = row.get("status")
    status = status if isinstance(status, int) and 0 <= status < 600 else 0
    ua = row.get("ua") if isinstance(row.get("ua"), str) else ""
    host = row.get("host") if isinstance(row.get("host"), str) else ""
    key = hashlib.sha256(f"{int(moment.timestamp())}|{ip}|{path}|{status}|{ua}".encode()).hexdigest()
    if path in ("/index.html", "/index.htm"):
        path = "/"
    return {"epoch": int(moment.timestamp()), "at": at, "ip": ip[:64], "host": host[:200],
            "path": path[:400], "status": status, "ua": ua[:300],
            "page": 1 if is_page(path) else 0, "dedup": key}


def _read_state(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def fh_read_all(path):
    with path.open("rb") as handle:
        return handle.read()


def collect(log=ACCESS_LOG, db_path=DB, state_path=OFFSET, now=None):
    """Ingest lines appended since the last run. Returns the number of new rows."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    stat = log.stat() if log.exists() else None
    size = stat.st_size if stat else 0
    saved = _read_state(state_path)
    offset = saved.get("size", 0)
    rotated = stat is not None and saved.get("ino") not in (None, stat.st_ino)
    if not isinstance(offset, int) or offset < 0 or offset > size or rotated:
        offset = 0  # log rotated (new inode) or truncated
    added = 0
    consumed = 0
    if size > offset:
        with log.open("rb") as fh:
            fh.seek(offset)
            data = fh.read()
        # If the saved offset lands mid-line (e.g. the file was replaced in place
        # with the same inode), fall back to reading from the beginning.
        if data and b"\n" in data and not data.startswith(b"{"):
            first_newline = data.index(b"\n") + 1
            if not data[:first_newline].lstrip().startswith(b"{"):
                offset, data = 0, fh_read_all(log)
        with closing(connect(db_path)) as db, db:
            db.executescript(SCHEMA)
            migrate(db)
            for raw in data.splitlines(keepends=True):
                if not raw.endswith(b"\n"):
                    break  # incomplete tail, retry on the next run
                consumed += len(raw)
                row = parse_line(raw)
                if not row:
                    continue
                if "timing" in row:
                    # File position makes replay idempotent without identifying the browser.
                    marker = hashlib.sha256(f"{stat.st_ino}:{offset+consumed}:".encode() + raw).hexdigest()
                    db.execute("INSERT OR IGNORE INTO overview_times VALUES(?,?,?,?,?,?,?,?,?)",
                               (marker, *row["timing"]))
                    continue
                cursor = db.execute("""INSERT OR IGNORE INTO visits
                    (epoch,at,ip,host,path,status,ua,page,dedup) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (row["epoch"], row["at"], row["ip"], row["host"], row["path"],
                     row["status"], row["ua"], row["page"], row["dedup"]))
                added += cursor.rowcount
    payload = {"size": offset + consumed, "ino": stat.st_ino if stat else None}
    fd, tmp = tempfile.mkstemp(prefix="visitor-offset-", dir=str(state_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, state_path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    purge(db_path, now=now)
    return added


def migrate(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(visits)")}
    if "page" not in columns:
        db.execute("ALTER TABLE visits ADD COLUMN page INTEGER NOT NULL DEFAULT 0")
        for row_id, path in db.execute("SELECT id, path FROM visits").fetchall():
            db.execute("UPDATE visits SET page=? WHERE id=?", (1 if is_page(path) else 0, row_id))


def arrival_bins(line):
    """Validate again after Nginx. The input has no date, URL, body or identifier."""
    if len(line)>20 or not re.fullmatch(rb"[qn][io](?:\.(?:x|0|[1-9][0-9]{0,3})){4}\n",line):
        return
    group,*values=line[:-1].split(b".")
    source,wait,read,paint=(None if part==b"x" else int(part) for part in values)
    max_wait=90 if group.startswith(b"n") else 60 if group==b"qi" else 360
    if wait is None or wait>=max_wait or read is None or read>=600 or paint is None or paint>=300:
        return
    news=group.startswith(b"n")
    if news:
        if source is not None and source>=8640:
            return
    elif source is None or source>=600:
        return
    # Keep only marginal histograms. The total is a separate observation, never
    # the sum of marginal percentiles. Bucket starts are rounded down.
    sample={"poll":wait*1000, "request":read*10, "paint":paint*10,
            "delivery":(wait+(read+paint)//100)*1000}
    if source is not None:
        sample["source"]=source*(10000 if news else 1000)
    return group.decode("ascii"),sample


def collect_arrivals(directory, db_path, now=None):
    """Consume separately rotated, whitelisted daily bins. No visit table join.

    The cursor is per daily file, committed with the counters. On unexpected
    replacement of the same day's file, rebuild that day instead of double-counting.
    """
    directory.mkdir(mode=0o700,exist_ok=True)
    today=(now or datetime.now(timezone.utc)).astimezone(SHANGHAI).date()
    for path in directory.glob("arrival-????-??-??.bins"):
        name=path.name[8:-5]
        try:
            day=date.fromisoformat(name)
        except ValueError:
            continue
        if name!=day.isoformat() or day>today or path.is_symlink() or not path.is_file():
            continue
        if day<today-timedelta(days=1):
            path.unlink(missing_ok=True)
            continue
        with path.open("rb") as stream, closing(connect(db_path)) as db, db:
            info=os.fstat(stream.fileno())
            if info.st_mode&0o077:
                os.fchmod(stream.fileno(),0o600)
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            pos=db.execute("SELECT inode,size FROM arrival_offsets WHERE day=?",(name,)).fetchone()
            start=0
            if pos and pos[0]==info.st_ino and pos[1]<=info.st_size:
                start=pos[1]
            elif pos:
                db.execute("DELETE FROM arrival_bins WHERE day=?",(name,))
            if start==info.st_size and pos==(info.st_ino,start):
                continue
            stream.seek(start)
            totals=Counter()
            while start<info.st_size:
                line=stream.readline(info.st_size-start)
                if not line.endswith(b"\n"):
                    break
                start+=len(line)
                row=arrival_bins(line)
                if row:
                    segment,sample=row
                    totals.update((segment,metric,bucket) for metric,bucket in sample.items())
            db.executemany("""INSERT INTO arrival_bins VALUES(?,?,?,?,?)
                ON CONFLICT(day,segment,metric,ms) DO UPDATE SET hits=hits+excluded.hits""",
                ((name,*key,n) for key,n in totals.items()))
            db.execute("INSERT OR REPLACE INTO arrival_offsets VALUES(?,?,?)",(name,info.st_ino,start))


def load_arrivals(db, now):
    """Small groups expose counts only. Day boundaries follow the Shanghai server."""
    today=now.astimezone(SHANGHAI).date()
    bins=defaultdict(lambda:defaultdict(list))
    for day,segment,metric,ms,hits in db.execute("""SELECT day,segment,metric,ms,hits
            FROM arrival_bins WHERE day BETWEEN ? AND ? ORDER BY day DESC,segment,metric,ms""",
            ((today-timedelta(days=6)).isoformat(),today.isoformat())):
        bins[day,segment][metric].append((ms,hits))
    def distribution(histogram):
        n=sum(count for _,count in histogram)
        result={"n":n}
        if n>=5:
            total=0
            for ms,count in histogram:
                total+=count
                for p in (50,90,95):
                    if 100*total>=n*p:
                        result.setdefault(f"p{p}_ms",ms)
        return result
    return [{"day":day,"kind":"quote" if segment[0]=="q" else "news",
             "session":"open" if segment[1]=="i" else "closed",
             **{metric:distribution(histogram) for metric,histogram in metrics.items()}}
            for (day,segment),metrics in bins.items()]


def purge(db_path, days=RETENTION_DAYS, now=None):
    cutoff = int((now or datetime.now(timezone.utc)).timestamp()) - days * 86400
    with closing(connect(db_path)) as db, db:
        db.executescript(SCHEMA)
        migrate(db)
        db.execute("DELETE FROM visits WHERE epoch < ?", (cutoff,))
        db.execute("DELETE FROM overview_times WHERE epoch < ?", (cutoff,))
        today=(now or datetime.now(timezone.utc)).astimezone(SHANGHAI).date()
        db.execute("DELETE FROM arrival_bins WHERE day<=?",((today-timedelta(days=days)).isoformat(),))
        db.execute("DELETE FROM arrival_offsets WHERE day<?",((today-timedelta(days=1)).isoformat(),))


def load_timings(db, current):
    """Report ready, still waiting after 15s, and early exits as separate groups."""
    records = db.execute("""SELECT device,cached,outcome,retried,first_byte,preview,elapsed
        FROM overview_times WHERE epoch BETWEEN ? AND ?""", (current - 86400, current)).fetchall()
    def percentile(values, p):
        data = sorted(x for x in values if x > 0)
        return data[(len(data)*p - 1)//100] if data else None
    groups = []
    for device in ("l","s"):
        for cached in (0,1):
            rows = [r for r in records if r[0]==device and r[1]==cached]
            completed = [r[6] for r in rows if r[2]=="r"]
            groups.append({"width":"narrow" if device=="s" else "wide", "cached":bool(cached),
                           "count":len(rows), "ready":len(completed), "retried":sum(r[3] for r in rows),
                           "waiting":sum(r[2]=="w" for r in rows), "left":sum(r[2]=="e" for r in rows),
                           "ttfb_ms":percentile((r[4] for r in rows),50),
                           "preview_ms":percentile((r[5] for r in rows),50),
                           "median_ms":percentile(completed,50), "p90_ms":percentile(completed,90)})
    return groups


def build_snapshot(db_path=DB, now=None, top=20, days=RETENTION_DAYS, recent=50):
    now = now or datetime.now(timezone.utc)
    current = int(now.timestamp())
    with closing(connect(db_path)) as db:
        db.executescript(SCHEMA)
        with db:
            migrate(db)
        timings = load_timings(db, current)
        arrivals = load_arrivals(db, now)
        def pair(since):
            return db.execute("SELECT count(*), count(DISTINCT ip) FROM visits WHERE epoch>=?",
                              (since,)).fetchone()
        all_req, all_ip = db.execute("SELECT count(*), count(DISTINCT ip) FROM visits").fetchone()
        day_req, day_ip = pair(current - 86400)
        week_req, week_ip = pair(current - 7 * 86400)
        hour_start = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
        hourly = []
        for back in range(23, -1, -1):
            start = hour_start - back * 3600
            requests, unique = db.execute(
                "SELECT count(*), count(DISTINCT ip) FROM visits WHERE epoch>=? AND epoch<?",
                (start, start + 3600)).fetchone()
            hourly.append({"hour": datetime.fromtimestamp(start, SHANGHAI).strftime("%m-%d %H:00"),
                           "requests": requests, "unique_ips": unique})
        since = current - 7 * 86400
        top_ips = []
        for ip, requests, pages, first, last in db.execute("""SELECT ip, count(*),
                sum(page), min(epoch), max(epoch)
                FROM visits WHERE epoch>=? GROUP BY ip ORDER BY count(*) DESC, ip LIMIT ?""",
                (since, top)):
            sample = db.execute("SELECT ua FROM visits WHERE ip=? ORDER BY epoch DESC LIMIT 1",
                                (ip,)).fetchone()
            top_ips.append({"ip": ip, "requests": requests, "page_views": pages or 0,
                            "first_seen": datetime.fromtimestamp(first, SHANGHAI).isoformat(),
                            "last_seen": datetime.fromtimestamp(last, SHANGHAI).isoformat(),
                            "ua_sample": (sample[0] if sample else "")[:140]})
        top_paths = [{"path": path, "requests": requests, "unique_ips": unique}
                     for path, requests, unique in db.execute("""SELECT path, count(*), count(DISTINCT ip)
                        FROM visits WHERE epoch>=? AND page=1
                        GROUP BY path ORDER BY count(*) DESC LIMIT ?""", (since, top))]
        latest = []
        for at, ip, path, status in db.execute(
                "SELECT at, ip, path, status FROM visits ORDER BY epoch DESC, id DESC LIMIT ?",
                (recent,)):
            try:
                shown = datetime.fromisoformat(at).astimezone(SHANGHAI).strftime("%m-%d %H:%M:%S")
            except ValueError:
                shown = at[:19]
            latest.append({"at": shown, "ip": ip, "path": path, "status": status})
    return {
        "schema_version": 1,
        "generated_at": now.astimezone(SHANGHAI).isoformat(),
        "retention_days": days,
        "totals": {
            "requests_24h": day_req, "unique_ips_24h": day_ip,
            "requests_7d": week_req, "unique_ips_7d": week_ip,
            "requests_all": all_req, "unique_ips_all": all_ip,
        },
        "hourly_24h": hourly,
        "overview_24h": timings,
        "arrivals_7d": arrivals,
        "top_ips": top_ips,
        "top_paths": top_paths,
        "recent": latest,
    }


def publish(db_path=DB, target=SNAPSHOT, now=None):
    data = build_snapshot(db_path, now=now)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="visitor-snapshot-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "publish", "run"))
    parser.add_argument("--log", type=Path, default=ACCESS_LOG)
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--offset", type=Path, default=OFFSET)
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    parser.add_argument("--arrivals", type=Path, help="Directory of dedicated daily timing bins")
    args = parser.parse_args()
    if args.action in ("collect", "run"):
        added = collect(args.log, args.db, args.offset)
        if args.log==ACCESS_LOG or args.arrivals is not None:
            try:
                collect_arrivals(args.arrivals or ACCESS_LOG.parent/"arrivals",args.db)
            except (OSError,sqlite3.Error):
                print("arrival bins temporarily unavailable",flush=True)
        print(f"visitor rows added: {added}", flush=True)
    if args.action in ("publish", "run"):
        data = publish(args.db, args.snapshot)
        print(f"visitor snapshot: {data['totals']['requests_all']} requests, "
              f"{data['totals']['unique_ips_all']} IPs", flush=True)


if __name__ == "__main__":
    main()
