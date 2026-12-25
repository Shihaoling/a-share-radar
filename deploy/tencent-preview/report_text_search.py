"""Private, incremental PDF phrase index. This directory is never served by nginx."""
from contextlib import closing
from hashlib import sha256
import json
import os
import re
import sqlite3
import time
import unicodedata

from report_reading import folded, is_contents

INDEX = "body-search-v1.sqlite3"
_STOP = frozenset("研报 报告 研究报告 研报正文 原文 正文 公司 行业 证券 风险 风险提示 主要风险 近期 本周 最新 "
                  "市场 什么 相关 分析 总结 研究 情况 数据 披露 内容 主要 观点 投资 投资评级 目标价".split())
_LITERAL = re.compile(r"[a-z0-9\u3400-\u9fff][a-z0-9\u3400-\u9fff.+-]{1,39}")
_ASK = re.compile(r"(?:请问|请|帮我|请帮我)?(?:最近|近期)?(?:有?哪些研报(?:的?正文|原文)?(?:里|中)?"
                  r"(?:提及|提到|包含|出现|讨论)(?:过|了)?|(?:搜一?下|搜索|查找|搜|查)研报(?:正文|原文)[：:]?)"
                  r"\s*(?:[「“\"《](?P<quoted>[^」”\"》]{2,48})[」”\"》]|(?P<bare>[A-Za-z0-9\u3400-\u9fff.+-]{2,20}))[?？。]?")
_SKIP = re.compile(r"^(?:免责声明|法律声明|分析师声明|投资评级说明|重要声明|评级说明|风险等级说明)")
_ID = re.compile(r"[0-9a-f]{24}")


def lookup_terms(words):
    terms = []
    for word in words:
        if not isinstance(word, str) or not 2 <= len(word) <= 70:
            continue
        term = folded(word)
        if (not _LITERAL.fullmatch(term) or term in _STOP or _ID.fullmatch(term)
                or not re.search(r"[a-z\u3400-\u9fff]", term)
                or re.fullmatch(r"\d{5,8}(?:\.[a-z]{2,4})?", term)):
            continue
        if term not in terms:
            terms.append(term)
        if len(terms) == 3:
            break
    return terms


def library_question(question):
    """Only route a literal bibliography lookup. Analysis still goes through the planner."""
    match = _ASK.fullmatch(unicodedata.normalize("NFKC", question).strip())
    if not match:
        return None
    word = (match["quoted"] or match["bare"]).strip()
    if not match["quoted"] and (len(word) > 12 or re.search(
            "哪些|影响|如何|怎么|原因|为什么|总结|解释|分析|对比|比较|本周|昨天|今天|上周|今年|和|以及|并|的", word)):
        return None
    return word if lookup_terms([word]) else None


def searchable(page):
    if not isinstance(page, dict) or type(page.get("page")) is not int or not 1 <= page["page"] <= 10000:
        return ""
    text = page.get("text")
    if not isinstance(text, str):
        return ""
    compact = folded(text[:9000]).replace("\x00", "")
    return "" if is_contents(compact) or _SKIP.search(compact) else compact


def _tokens(text):
    # The trigram tokenizer otherwise misses two-character phrases such as 算力.
    # Inserting one space between adjacent characters gives them three code points.
    return " ".join(text)


def _stamp(path):
    stat = path.stat()
    return [stat.st_ino, stat.st_size, stat.st_mtime_ns]


def signature(key, stamp):
    return key + "/" + "/".join(map(str, stamp))


def _schema(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS docs (seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,"
                 "day TEXT NOT NULL, stamp TEXT NOT NULL)")
    # No stored text on SQLite 3.43+. Older installations can use a private FTS table.
    params = ",content='',contentless_delete=1" if sqlite3.sqlite_version_info >= (3, 43, 0) else ""
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS body USING fts5(words,tokenize='trigram'" + params + ")")


def _delete(conn, seq):
    conn.execute("DELETE FROM body WHERE rowid=?", (seq,))
    conn.execute("DELETE FROM docs WHERE seq=?", (seq,))


def build(private, catalog, ledger, *, seconds=25, monotonic=time.monotonic):
    """Only the existing page worker writes this index. Commit in small, resumable batches."""
    stop = monotonic() + seconds
    path = private / INDEX
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    targets = {}
    for ident, day, url in catalog:
        if not isinstance(ident, str) or not _ID.fullmatch(ident) or not isinstance(url, str):
            continue
        entry = ledger.get(ident) or {}
        if (entry.get("indexed") and entry.get("version") and entry.get("key") == sha256(url.encode()).hexdigest()
                and isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)):
            targets[ident] = (day, url, signature(entry["key"], entry["version"]))
    updated = removed = 0
    with closing(sqlite3.connect(path, timeout=1)) as conn:
        conn.execute("PRAGMA cache_size=-8192")
        _schema(conn)
        rows = {i: (seq, day, sig) for seq, i, day, sig in conn.execute("SELECT seq,id,day,stamp FROM docs")}
        with conn:
            for ident in rows.keys() - targets.keys():
                _delete(conn, rows[ident][0])
                removed += 1
        for ident, (day, url, stamp) in targets.items():
            old = rows.get(ident)
            if old and old[1:] == (day, stamp):
                continue
            if monotonic() >= stop:
                break
            file = private / "evidence" / (ident + ".json")
            try:
                if _stamp(file) != ledger[ident]["version"] or file.stat().st_size > 4_000_000:
                    continue
                original = json.loads(file.read_bytes())
                if (not isinstance(original, dict) or original.get("id") != ident or original.get("url") != url
                        or _stamp(file) != ledger[ident]["version"] or not isinstance(original.get("pages"), list)):
                    continue
                # Two separators prevent both cross-page phrases and empty-page joins.
                document = "\n\n".join(_tokens(t) for row in original["pages"] if (t := searchable(row)))
            except (OSError, ValueError):
                continue
            if old:
                _delete(conn, old[0])
            seq = conn.execute("INSERT INTO docs(id,day,stamp) VALUES(?,?,?)", (ident, day, stamp)).lastrowid
            conn.execute("INSERT INTO body(rowid,words) VALUES(?,?)", (seq, document))
            updated += 1
            if updated % 12 == 0:
                conn.commit()
        conn.commit()
        ready = sum(ident in targets and (day, stamp) == (targets[ident][0], targets[ident][2])
                    for ident, day, stamp in conn.execute("SELECT id,day,stamp FROM docs"))
    return {"ready": ready, "eligible": len(targets), "updated": updated, "removed": removed}


def candidates(private, words, today, requested=None):
    """Find candidate documents only. An unavailable index is distinct from a miss."""
    terms = lookup_terms(words)
    if not terms:
        return [], None
    try:
        path = (private / INDEX).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(path, uri=True, timeout=0.08)) as conn:
            conn.execute("PRAGMA query_only=ON")
            deadline = time.monotonic() + .22
            conn.set_progress_handler(lambda: time.monotonic() >= deadline, 2500)
            size = conn.execute("SELECT count(*) FROM docs WHERE day<=? AND (? IS NULL OR day=?)",
                                (today, requested, requested)).fetchone()[0]
            records = {}
            for term in terms:
                phrase = '"' + _tokens(term) + '"'
                rows = conn.execute("SELECT d.id,d.day,d.stamp FROM body JOIN docs d ON d.seq=body.rowid "
                                    "WHERE body MATCH ? AND d.day<=? AND (? IS NULL OR d.day=?) "
                                    "ORDER BY d.day DESC,d.id LIMIT 36", (phrase, today, requested, requested))
                for ident, day, stamp in rows:
                    if isinstance(ident, str) and _ID.fullmatch(ident):
                        records.setdefault((ident, day, stamp), []).append(term)
        ranked = sorted(records.items(), key=lambda item: (len(item[1]), item[0][1]), reverse=True)
        return ranked[:18], size
    except (OSError, sqlite3.Error, ValueError):
        return [], None


def verify(private, report, stamp, pages, terms):
    """Re-read the identified edition and check exact boundaries before citing a page."""
    ident = report.get("id")
    url = report.get("url")
    if (not isinstance(ident, str) or not _ID.fullmatch(ident) or not isinstance(url, str)
            or not isinstance(pages, list)):
        return []
    try:
        current = _stamp(private / "evidence" / (ident + ".json"))
    except OSError:
        return []
    if signature(sha256(url.encode()).hexdigest(), current) != stamp:
        return []
    patterns = []
    for term in lookup_terms(terms):
        prefix = r"(?<![a-z])" if term[0].isascii() and term[0].isalpha() else ""
        suffix = r"(?![a-z])" if term[-1].isascii() and term[-1].isalpha() else ""
        patterns.append((term, re.compile(prefix + re.escape(term) + suffix)))
    scored = []
    for row in pages:
        text = searchable(row)
        if not text:
            continue
        found = [(term, m.start()) for term, pattern in patterns if term in text and (m := pattern.search(text))]
        if found:
            pos = min(p for _, p in found)
            scored.append((len(found), sum(min(4, text.count(t)) for t, _ in found), -row["page"], pos, row))
    excerpts = []
    for _, _, _, pos, row in sorted(scored, key=lambda r: r[:3], reverse=True)[:2]:
        # Extract around the occurrence, retaining punctuation, spaces, units and decimal points.
        text = unicodedata.normalize("NFKC", row["text"][:9000]).replace("\x00", "")
        offsets = [i for i, char in enumerate(text) if not char.isspace() for _ in char.casefold()]
        if pos >= len(offsets):
            continue
        start = max(0, offsets[pos] - 145)
        excerpt = text[start:start + 490].strip()
        compact = folded(excerpt)
        found = [word for word, pattern in patterns if pattern.search(compact)]
        if found:
            excerpts.append({"page": row["page"], "text": excerpt, "matched_terms": found})
    return excerpts
