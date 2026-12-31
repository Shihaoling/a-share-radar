"""Cheap preflight for a completed history scan. No access to credentials or the network."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, time
import json
from pathlib import Path

SHANGHAI = timezone(timedelta(hours=8))
MAX_WAIT = 300
IDLE = frozenset(("up_to_date","waiting_for_missing_data"))


# The stock minute worker can otherwise hold the relay lock continuously
# for up to 20 minutes, including the two daily closing publications.
SECTOR_RELEASES = (time(19,22),time(21,8))
SECTOR_RECHECKS = (time(19,43),time(21,39),time(23,9))


def closing_probe(now):
    """Shanghai time of the existing stock publication check, if due this minute."""
    if now.hour==15 and now.minute in (12,32,52):
        return 37
    if 16<=now.hour<=18 and now.minute%10==4:
        return 36
    return None


def flow_waiting(now, gate):
    """Only yield to a running background repair. A killed job releases
    its turn no later than the existing 56-second paging budget.
    """
    if 8<=now.hour<15:
        return False
    try:
        hint=json.loads((Path(gate).parent/"capital-flows/history-slot.json").read_bytes())
        return 0<=now.timestamp()-hint["at"]<56
    except (OSError,ValueError,TypeError,KeyError):
        return False


@contextmanager
def history_turn(state, publish):
    """Tell background members and portfolio pages about an actual queued read.

    The cycle collector already serializes writers. Never acquire a relay
    lock here. Loss of an advisory file cannot prevent normal admission.
    """
    path=Path(state)/"relay/night-history-turn.json"
    sent=False
    def announce(now):
        nonlocal sent
        if sent or 7<=now.hour<22 or not 2<=now.second<40:
            return
        try:
            publish(path,{"at":now.timestamp()})
            sent=True
        except OSError:
            pass
    try:
        yield announce
    finally:
        if sent:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def night_wait(now, relay):
    """Short, advisory yield. Ignore a stuck worker after its own slot."""
    if 7<=now.hour<22:
        return 0
    seconds=now.second+now.microsecond/1_000_000
    def fresh(name,key,ttl):
        try:
            t=json.loads((Path(relay)/name).read_bytes())[key]
            return type(t) in (int,float) and 0<=now.timestamp()-t<ttl
        except (OSError,ValueError,TypeError,KeyError):
            return False
    if 2<=seconds<40 and fresh("night-history-turn.json","at",34):
        return min(3,40-seconds)
    if 42<=seconds<57 and fresh("sector-minute-window.json","pending_at",128):
        return min(3,57-seconds)
    return 0


def share_night_slot(gate,clock,pause,*,archive=False):
    """Let an ongoing moneyflow page finish between background holder pages.

    Never park a live or closing request, hold a relay lock while waiting, or
    modify a provider reservation. Limit even a stuck hint to one 56s turn.
    """
    for _ in range(28):
        when=clock()
        if (8<=when.hour<19 or not (flow_waiting(when,gate) or
                archive and night_wait(when,Path(gate).parent))):
            return
        pause(2)


def repair_turn(now, gate, gap=0, *, flows=False):
    """Defer background starts which would occupy a due closing repair.

    A membership query can wait for spacing *under* the shared lock, so
    consider its earliest send time, too. Never grant requests here. The
    collector must still acquire all ordinary locks and pass every limit.
    """
    if not 15<=now.hour<=18 or now.weekday()>=5:
        return False
    sec=now.second+now.microsecond/1e6
    def overlaps(turn, end):
        return sec<end and sec+max(0,gap)+6.25>=turn
    state=Path(gate).parent.parent
    if (not flows and now.minute%3==1 and (now.hour>15 or now.minute>=10)
            and overlaps(12,15)):
        try:
            progress=json.loads((state/"relay/capital-flows/history-progress.json").read_bytes())
            if (0<=progress["coverage"]["a"]<progress["goal"]==60 and
                    0<=(now-datetime.fromisoformat(progress["updated_at"])).total_seconds()<900):
                return True
        except (OSError,ValueError,TypeError,KeyError):
            pass
    probe=closing_probe(now)
    release=probe and overlaps(probe,probe+3.5)
    m=now.hour*60+now.minute
    spare=(902<=m<1125 and now.minute!=27 and m!=978 and overlaps(44,45.6))
    if not (release or spare):
        return False
    try:
        record=json.loads((state/"asset-research/spare-repair.json").read_bytes())
        if record.get("date")==now.date().isoformat():
            if record.get("published"):
                return False
            if spare and not release and record.get("pause",0)>now.timestamp() and not record.get("pending_check"):
                return False
            return True
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    # A fresh installation can have no file. Keep only the batch check.
    return bool(release)


def archive_interval(now, *, publishing=False):
    """Keep the open, scheduled evening gaps and daily publication windows clear."""
    t=now.time().replace(tzinfo=None)
    if publishing or time(8,30)<=t<time(19,30):
        return 6
    if now.hour in (19,20,21) and not 30<=now.minute<59:
        return 6
    return 3


def slow_history_feeds(now, reader, worker):
    """Yield a repeatedly timing-out overnight feed for up to four minutes.

    Use completed attempts from the same worker only. Leave the durable job
    queue, primary service limits, and the retry clocks of other workers alone.
    """
    if archive_interval(now)!=3:
        return set()
    try:
        recent=reader().get("usage",{}).get("recent",[])
        stamp=now.timestamp()
        attempts={}
        for event in reversed(recent):
            if event.get("worker")!=worker or event.get("route")!="primary":
                continue
            feed=event.get("api")
            if not feed or event.get("outcome")=="in_flight":
                continue
            series=attempts.setdefault(feed,[])
            if len(series)>=3:
                continue
            age=stamp-event["finished_at"]
            series.append(0<=age<(900 if series else 240)
                          and event.get("outcome")=="transport_error"
                          and event.get("transport") in ("open_timeout","read_timeout"))
        return {feed for feed,stalls in attempts.items() if len(stalls)==3 and all(stalls)}
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        # This hint never grants a slot. The primary gate still checks every request.
        return set()


def release_window_delay(now):
    """Yield outside the relay lock, including the normal inter-service gap.
    The release runs at second 03 and needs only one request slot.
    """
    for slot in SECTOR_RELEASES:
        start = datetime.combine(now.date(),slot,tzinfo=now.tzinfo)
        elapsed = (now-start).total_seconds()
        if -8 <= elapsed < 18:
            return 18-elapsed
    return 0


def idle_until(now, retry):
    stamp = now.timestamp()
    return min([stamp + MAX_WAIT] + [when for row in retry.values() for when in row.values()
                                     if type(when) in (int,float) and when>stamp])


def scheduled_idle(gate, now=None):
    """Skip only a recent, verified idle interval in the default systemd job.
    A stale/missing state, a publication or the next archive job always wakes it.
    """
    if not gate:
        return False
    now = now or datetime.now(SHANGHAI)
    if now.minute%5 == 2 or (now.hour,now.minute)==(17,10):
        return False
    state = Path(gate).parent.parent
    cache = state/"relay/market-fundamentals"
    archive = cache/"history"
    snapshots = state/"asset-research/valuation-history"
    try:
        path = archive/"status.json"
        written = path.stat().st_mtime_ns
        status = json.loads(path.read_bytes())
        if status.get("outcome") not in IDLE or status.get("target") is not None:
            return False
        if not 0 < status.get("idle_until",0)-now.timestamp() <= MAX_WAIT:
            return False
        if not str(status["updated_at"]).startswith(now.date().isoformat()):
            return False
        if not (snapshots/"index-daily/000001.SH.json").is_file():
            return False
        for file in (cache, archive/"rows.json", archive/"checkpoint.json", snapshots,
                     state/"quote-output/market-fundamentals.json"):
            if file.stat().st_mtime_ns > written:
                return False
        return True
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        return False
