"""Snapshot sources for a prod without a database the monitor can read: a local JSON-lines log.

A project whose prod runs on the same machine (or ships its log here) defines `snapshot(now)` in project.py and
builds its row from these helpers instead of SNAPSHOT_SQL; CHECKS entries may then be functions too.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Only the tail is read: a log that grows for weeks must not slow down the once-a-minute watchdog.
TAIL_BYTES = 1_000_000


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value)  # Python ≥ 3.11 reads a trailing "Z"
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def jsonl_tail(path: Path, limit: int = 20) -> list[dict[str, Any]]:
    """The last `limit` JSON objects of the log, oldest first. No file yet means no entries; a broken line is skipped."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except FileNotFoundError:
        return []
    if size > TAIL_BYTES:
        data = data.split(b"\n", 1)[-1]  # the first line may be cut in the middle
    entries: list[dict[str, Any]] = []
    for line in data.decode("utf-8", "replace").splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            entries.append(obj)
    return entries[-limit:] if limit else entries


def jsonl_since(path: Path, now: datetime, window: timedelta, ts_key: str = "ts") -> list[dict[str, Any]]:
    """Entries of the log whose `ts_key` time is within `window` before `now` (entries without a time are skipped)."""
    since = now - window
    return [e for e in jsonl_tail(path, limit=0) if (t := _when(e.get(ts_key))) is not None and since <= t <= now]
