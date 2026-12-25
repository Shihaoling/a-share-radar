"""A smaller, lossless opening read of the public exchange-fund snapshot."""
from datetime import datetime
import json
import re


def directory_path(output):
    return output.with_name(output.stem + "-list.json")


def _column(rows, key):
    # Distinguish false, 0, null and an absent property. In particular a missing
    # NAV is different from a field the upstream did not supply for this share.
    indexes, values, ids = {}, [], []
    for row in rows:
        if key not in row:
            ids.append(-1)
            continue
        value = row[key]
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if text not in indexes:
            indexes[text] = len(values)
            values.append(value)
        ids.append(indexes[text])
    if -1 not in ids and len(values) * 3 >= len(rows):
        return [row[key] for row in rows]
    return {"ids": ids, "values": values}


def build_directory(packet):
    rows = packet["funds"]
    if (packet.get("schema_version") != 1 or not isinstance(rows, list) or not 1 <= len(rows) <= 50_000
            or packet.get("fund_count", len(rows)) != len(rows)
            or not datetime.fromisoformat(packet["generated_at"]).tzinfo):
        raise ValueError("invalid fund directory header")
    seen, fields = set(), {}
    for row in rows:
        code = row["code"]
        if (not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", code) or code in seen
                or not isinstance(row["name"], str) or not row["name"].strip()):
            raise ValueError("invalid listed share")
        seen.add(code)
        fields.update(row)
    if len(fields) > 96 or any(not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", key)
                               or key in {"constructor", "prototype"} for key in fields):
        raise ValueError("invalid fund field")
    return {"kind": "listed_columns_v1", "count": len(rows), "width": len(fields),
            "meta": {k: v for k, v in packet.items() if k != "funds"},
            "columns": {key: _column(rows, key) for key in fields}}


def publish_directory(output, packet, publish):
    """Never leave yesterday's quick read in front of today's original.

    There is one scheduled writer. Invalidate the optional view first, then
    publish the complete public file even if encoding the quick read fails.
    Interrupted writes and unknown formats fall back to the original URL.
    """
    path = directory_path(output)
    if path.exists():
        try:
            publish(path, {"status": "refreshing"})
        except OSError:
            path.unlink(missing_ok=True)
    publish(output, packet)
    try:
        publish(path, build_directory(packet))
        return "ready"
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return "fallback:" + type(exc).__name__
