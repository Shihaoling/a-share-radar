"""Read public projections even when an idle WAL database is mounted read-only."""
from contextlib import closing
from pathlib import Path
import sqlite3
from time import time_ns


def readonly(path,immutable=False):
    uri = Path(path).resolve().as_uri()+"?mode=ro"+("&immutable=1" if immutable else "")
    return sqlite3.connect(uri,uri=True,timeout=1)


def file_version(path):
    stat = path.stat()
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns


def reusable_version(version):
    """Do not carry a file signature across rewrites in the same filesystem tick.

    A freshly written file is still read immediately. Its extracted value may
    be reused once the inode, size and both timestamps have settled. Never
    retain a cache hit for an in-place rewrite sharing the old timestamp.
    """
    return version if time_ns() - version[-1] >= 25_000_000 else None


def stable_main_file(path):
    if any(Path(str(path)+suffix).exists() for suffix in ("-wal","-shm","-journal")):
        return None
    return file_version(path)


def snapshot_query(path,query,params=(),*,many=False,reader=None):
    """Never bypass a live WAL. Discard immutable results if the file changed."""
    connect=reader or readonly

    def run(db):
        db.execute("PRAGMA query_only=ON")
        if many:
            db.execute("PRAGMA busy_timeout=60")
        cursor=db.execute(query,params)
        return cursor.fetchall() if many else cursor.fetchone()

    for _ in range(2):
        try:
            with closing(connect(path)) as db:
                return run(db)
        except sqlite3.OperationalError as error:
            if getattr(error,"sqlite_errorcode",0)&255 not in (sqlite3.SQLITE_READONLY,sqlite3.SQLITE_CANTOPEN):
                raise
            # A read-only mount cannot create the journal sidecars that SQLite
            # normally uses for a checkpointed database. Check before *and* after.
            version=stable_main_file(path)
            if version is not None:
                with closing(connect(path,immutable=True)) as db:
                    result=run(db)
                if stable_main_file(path)==version:
                    return result
    with closing(connect(path)) as db:
        return run(db)
