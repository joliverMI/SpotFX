"""THE PER-EDIT LOG — one record per drop edit of his, before and after.

WHY IT EXISTS. The drop store (spectra/services/drop_sequences.py) keeps
only the LAST state of each override plus one `at` timestamp that every
later op overwrites, so "what did he change, and from what" is only
recoverable for the FIRST edit of a sequence (the `detected` snapshot) and
nothing in between. The drop-edits inventory
(/home/javi/fleet-spotfx/data/drop-edits-inventory/report.md, section 2)
named that the one thing standing between the store and an honest training
set: no edit history, one ad-hoc backup, and a bulk script that restamped
8 overrides' `at` so 8 of a day's 30 "edits" were not his. The Admiral
approved adding this log FIRST (2026-11-29, proposal 3: "Add a per-edit log
first — record each of his drop edits going forward"), so the NEXT training
pass measures forward against real history rather than inferring it.

WHAT IT RECORDS. `drop_sequences.apply_edit` is the one choke point every
edit goes through (the Timeline, Sonic's drop console and Home's Drops
panel all call it) and it already returns HIS EDITS before and after as one
pair (`EditResult`). This module diffs that pair and appends one entry per
override or added sequence the edit actually changed:

  at         ms epoch of the edit
  uri        the song
  op         the `apply_edit` op name ("confirm", "handles", "parts", ...)
  key        the override key ("drop:<ms>", "mine:<id>") or the added id
  kind       "override" | "added"
  action     "created" | "changed" | "removed"
  changed    the field names whose values differ, sorted
  before     the override/added record as it was (None when created)
  after      the record as it is (None when removed)

The `detected` snapshot each override already carries rides along inside
`before`/`after`, so an entry is self-contained: what the detector had
proposed and what he made of it, without re-reading the store.

WHAT IT IS NOT. Not undo (that is `EditResult` and `restore_edits`, in
memory and exact), not a surface — nothing renders this log today. Not a
decision record either: an entry says a field changed, never why.

NEVER FAILS AN EDIT. Every write is wrapped: a log that cannot be written
is logged and dropped, because losing the audit trail of an edit is a far
smaller harm than refusing the edit itself. The file is bounded to
MAX_ENTRIES oldest-first, written atomically (temp file + replace), under
this module's own lock.

HIS DATA. The log only ever records what an edit ALREADY did; it never
writes to the store, never changes an override, and nothing reads it back
into the store. It is the one safe place to keep history for the training
pass, which is read-only over it.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from typing import Any, Optional

from spectra import config

logger = logging.getLogger(__name__)

MAX_ENTRIES = 20_000
"""Bounded like SETTINGS_LOG: ~260 edits in the store's first seven weeks,
so this holds years of his editing before the oldest entry is dropped."""

ACTION_CREATED = "created"
ACTION_CHANGED = "changed"
ACTION_REMOVED = "removed"

KIND_OVERRIDE = "override"
KIND_ADDED = "added"

_lock = threading.Lock()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _read() -> list[dict]:
    path = config.DROP_EDIT_LOG_FILE
    try:
        if not path.exists():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        logger.exception("drop edit log: unreadable %s", path)
        return []
    return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []


def _write(entries: list[dict]) -> None:
    path = str(config.DROP_EDIT_LOG_FILE)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".",
                               prefix=".drop_edit_log", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _added_index(added: Any) -> dict[str, dict]:
    """An added list by its records' own ids; a record with no id is keyed
    by its position so a diff still sees it change."""
    out: dict[str, dict] = {}
    if not isinstance(added, list):
        return out
    for i, rec in enumerate(added):
        if not isinstance(rec, dict):
            continue
        out[str(rec.get("id") or f"added#{i}")] = rec
    return out


def _overrides(edits: Any) -> dict[str, dict]:
    ovs = (edits or {}).get("overrides") if isinstance(edits, dict) else None
    if not isinstance(ovs, dict):
        return {}
    return {str(k): v for k, v in ovs.items() if isinstance(v, dict)}


def _changed_fields(before: Optional[dict], after: Optional[dict]) -> list[str]:
    keys = set(before or {}) | set(after or {})
    return sorted(k for k in keys if (before or {}).get(k) != (after or {}).get(k))


def diff(before: Any, after: Any) -> list[dict]:
    """The entries one edit's before/after pair earns, without the `at`,
    `uri` and `op` the caller adds. Pure: the training harness scores the
    same shape it would have recorded."""
    out: list[dict] = []
    for kind, b_map, a_map in (
            (KIND_OVERRIDE, _overrides(before), _overrides(after)),
            (KIND_ADDED, _added_index((before or {}).get("added")),
             _added_index((after or {}).get("added")))):
        for key in sorted(set(b_map) | set(a_map)):
            b, a = b_map.get(key), a_map.get(key)
            if b == a:
                continue
            action = (ACTION_CREATED if b is None
                      else ACTION_REMOVED if a is None else ACTION_CHANGED)
            out.append({"key": key, "kind": kind, "action": action,
                        "changed": _changed_fields(b, a), "before": b, "after": a})
    return out


def record(uri: str, op: str, before: Any, after: Any, *,
           at_ms: Optional[int] = None) -> int:
    """Append the entries for one applied edit; returns how many were
    written (0 when the edit changed nothing of his). NEVER RAISES: a
    failure here must not fail an edit that already happened."""
    try:
        changes = diff(before, after)
        if not changes:
            return 0
        at = int(at_ms if at_ms is not None else _now_ms())
        entries = [{"at": at, "uri": str(uri), "op": str(op), **c} for c in changes]
        with _lock:
            log = _read()
            log.extend(entries)
            if len(log) > MAX_ENTRIES:
                del log[:len(log) - MAX_ENTRIES]
            _write(log)
        return len(entries)
    except Exception:                                    # noqa: BLE001
        logger.exception("drop edit log: could not record %s on %s", op, uri)
        return 0


def all_entries() -> list[dict]:
    """The whole log, oldest first. Read-only; the training harness's own
    source of forward history."""
    with _lock:
        return _read()


def load(limit: int = 50) -> list[dict]:
    """Most-recent-first, the shape a surface would show."""
    return list(reversed(all_entries()))[:max(0, int(limit))]


def for_uri(uri: str) -> list[dict]:
    """One song's entries, oldest first."""
    return [e for e in all_entries() if e.get("uri") == uri]


def summary() -> dict:
    """What the log holds: how many entries, over how many songs, and the
    window they span."""
    entries = all_entries()
    ats = [int(e.get("at") or 0) for e in entries if e.get("at")]
    return {"entries": len(entries),
            "songs": len({e.get("uri") for e in entries if e.get("uri")}),
            "first_at": min(ats) if ats else None,
            "last_at": max(ats) if ats else None}


def reset() -> None:
    """Tests: forget nothing (there is no cache) and delete the file."""
    with _lock:
        try:
            config.DROP_EDIT_LOG_FILE.unlink()
        except OSError:
            pass
