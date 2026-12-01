#!/usr/bin/env python3
"""Undo the whole-song corrections that came from a play which could not
testify — the data half of the Dopamine fix (2026-12-01).

WHAT WENT WRONG, AND WHAT THIS REPAIRS
--------------------------------------
On 2026-12-01T18:32:59Z, during a test playback of his blend (mix) playlist,
the end-of-play whole-song check corrected Dopamine
(spotify:track:7vFKcXQ39f74XNrZmXADIT) from -71 ms to -5850 ms in the "Auto
Playlist" Set List slot, with `replace_history=True`, on the strength of 18
of 19 windows at median r 0.96. The play had been SKIPPED mid-blend and never
locked (grade F, best Q 0.326). -5850 ms was a true measurement of that
play's CAPTURE CLOCK and a false offset for the song: his player holds
`Position = 0` for seconds after flipping track on a blended playlist while
the previous song's tail still renders, and nothing the sweep could see said
so. `services/whole_song_check.py`'s provenance gates are the code half and
stop it happening again; this script repairs what the one that already
happened left behind.

WHAT IT CHANGES — AND WHAT IT DELIBERATELY DOES NOT
----------------------------------------------------
For each correction it refuses, in the sidecar
(`storage/audio_shapes/<artist> - <title>.json`):

  * the poisoned history entry is REMOVED — the Set List slot's
    `history` entry whose `source` is "whole-song" at that offset and
    timestamp, and the matching `offset_history` entry at the top level. This
    is the entry that matters most: the next play loads the MEDIAN of that
    history (`auto_offset_service._median_offset`), so a bad entry keeps
    voting long after the value itself has been corrected.
  * the slot's CURRENT offset is restored to its pre-correction value ONLY
    when nothing healthy has landed since — i.e. when the slot still reads
    the bad correction. When later plays have re-locked the slot (Dopamine's
    had, twice, at about -2.35 s with quality 0.812 by 21:38Z), that newer
    measurement is his song's own, and putting the pre-correction value back
    over it would fight those locks with a number that predates them. Each
    row says which of the two it did.

Nothing else in the sidecar is touched. The edit is made on the RAW DICT and
the file is re-written with `json.dumps` — never re-serialised through
`AudioShapeMeta`, which would quietly rewrite every other field into the
model's current canonical shape (AGENTS.md).

WHICH CORRECTIONS IT REFUSES
----------------------------
`storage/whole_song_checks.json` is the visible record of every check. The
provenance the new gates read is recorded there only from this change
onwards, so for an older entry the play is reconstructed from
`storage/lock_history.json` (same song, within `--match-window` seconds) and
two gates can be re-decided honestly:

  * `blend_unverified` — the play was in a tracked (mix) Set List and never
    hard-locked, and nothing vouched for where its audio started. This is the
    one gate that reconstructs honestly from the old record, and it is the
    one that condemns Dopamine's play.
  * `short_play` and `clock_untrusted` — ONLY from provenance the check
    recorded itself (`play_span_ms`, `clock_skew_ms`), so only for entries
    written from this change onwards.

NEITHER OF THOSE TWO IS GUESSED FOR AN OLDER ENTRY, and the reason is a
measurement. `n_windows` does bound the capture from below ((n+1) x 5 s), and
on Dopamine that bound is 63% of the song — but the vote also SKIPS every
flat window, so a long quiet song can score few windows on a play that ran
to its end. Judged on that bound alone, this script would have proposed
undoing Rod Stewart's Young Turks (2026-11-19, 26/35 windows at r 0.81
against r 0.60 at the saved offset, an ordinary natural play that did not
lock) — a correction that looks right. The bound is therefore PRINTED as a
note beside a correction that stands, for a person to read, and never acted
on. His data is not changed on a guess (AGENTS.md).

A correction with NO lock-history entry to reconstruct from is reported and
left alone for the same reason.

Run (dry by default — it prints the table and writes nothing):

    .venv/bin/python scripts/repair_whole_song_corrections.py
    .venv/bin/python scripts/repair_whole_song_corrections.py --storage /home/javi/SpotFX/storage
    .venv/bin/python scripts/repair_whole_song_corrections.py --since 2026-11-01 --apply

`--apply` backs each sidecar up first (`storage/backups/<name>.json
.pre-whole-song-repair-<stamp>`) and is idempotent: a second run finds the
poisoned entries gone and reports nothing to do. The live `spotfx.service`
holds no in-memory copy of a sidecar (`load_audio_shape_meta` reads the file
per call), so no restart is needed — but a restored CURRENT offset only
reaches the engine when the song next plays and loads it, which is the moment
it is for.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

WHOLE_SONG = "whole-song"
#: Re-decided here, not imported, so this script's verdict is legible on its
#: own; `services/whole_song_check.WholeSongConfig` carries the shipped
#: defaults and `--min-play-fraction` overrides them.
DEFAULT_MIN_PLAY_FRACTION = 0.75
DEFAULT_MAX_CLOCK_SKEW_MS = 750
WINDOW_MS = 5000               # whole_song_check.WINDOW_MS / STEP_MS


def _load(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception as exc:                        # noqa: BLE001
        print(f"  ! {path} unreadable ({exc}) — treated as empty")
        return default


def _parse(iso: str) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(iso))
    except Exception:                               # noqa: BLE001
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


_INDEX: dict[Path, dict[str, Path]] = {}


def _sidecar_index(shapes_dir: Path) -> dict[str, Path]:
    """uri -> its ONE sidecar. Built once (his library is ~2 800 files, and
    every correction would otherwise re-read all of them). The
    `.librosa.json` sidecars carry the same uri, are a different file with a
    different job, and are never indexed or touched."""
    cached = _INDEX.get(shapes_dir)
    if cached is not None:
        return cached
    index: dict[str, Path] = {}
    for p in sorted(shapes_dir.glob("*.json")):
        if p.name.endswith(".librosa.json"):
            continue
        data = _load(p, None)
        uri = data.get("spotify_uri") if isinstance(data, dict) else None
        if isinstance(uri, str) and uri and uri not in index:
            index[uri] = p
    _INDEX[shapes_dir] = index
    return index


def _sidecar_for(shapes_dir: Path, uri: str) -> Optional[Path]:
    return _sidecar_index(shapes_dir).get(uri)


def _play_for(locks: list[dict], uri: str, at: dt.datetime,
              window_s: float) -> Optional[dict]:
    """The lock-history entry for the play this check was taken on."""
    best: Optional[tuple[float, dict]] = None
    for e in locks:
        if e.get("uri") != uri:
            continue
        t = _parse(e.get("at") or "")
        if t is None:
            continue
        gap = abs((t - at).total_seconds())
        if gap <= window_s and (best is None or gap < best[0]):
            best = (gap, e)
    return None if best is None else best[1]


def verdict(entry: dict, play: Optional[dict], duration_ms: Optional[int],
            *, min_play_fraction: float, max_clock_skew_ms: int) -> tuple[str, str]:
    """(gate, why) — the gate this correction would now be refused by, or
    ("", why) when it stands. See WHICH CORRECTIONS IT REFUSES above: only
    what the record can support, never a guess."""
    # Provenance the check recorded itself (entries from this change on).
    setlist_id = entry.get("setlist_id")
    locked = entry.get("play_locked")
    play_type = entry.get("play_type")
    grade = entry.get("play_grade")
    span_ms = entry.get("play_span_ms")
    duration = entry.get("song_duration_ms") or duration_ms
    skew = entry.get("clock_skew_ms")
    if play is not None:
        setlist_id = setlist_id or play.get("setlist_id")
        locked = play.get("locked") if locked is None else locked
        play_type = play_type or play.get("play_type")
        grade = grade or play.get("grade")

    if skew is not None and abs(int(skew)) >= int(max_clock_skew_ms):
        return ("clock_untrusted",
                f"the capture clock sat {int(skew):+d} ms from where the player "
                f"says the song's audio began")
    if (span_ms and duration
            and float(span_ms) < min_play_fraction * float(duration)):
        return ("short_play",
                f"the play covered {float(span_ms) / float(duration):.0%} of the "
                f"song, below {min_play_fraction:.0%}"
                + (f" ({play_type})" if play_type else ""))
    if setlist_id and not locked:
        return ("blend_unverified",
                "a mix Set List play that never locked"
                + (f" (grade {grade})" if grade else "")
                + (f", {play_type}" if play_type else ""))
    if play is None and entry.get("setlist_id") is None:
        return ("", "no lock-history entry for this play — left alone")
    return ("", "the play could testify — correction stands")


def coverage_note(entry: dict, duration_ms: Optional[int],
                  *, min_play_fraction: float) -> str:
    """The window-count lower bound on how much of the song the play heard —
    printed, never acted on (see NEITHER OF THOSE TWO above)."""
    duration = entry.get("song_duration_ms") or duration_ms
    if entry.get("play_span_ms") or not duration:
        return ""
    bound = (int(entry.get("n_windows") or 0) + 1) * WINDOW_MS
    frac = bound / float(duration)
    if frac >= min_play_fraction:
        return ""
    return (f" [note: its {entry.get('n_windows')} windows span at most "
            f"{frac:.0%} of the song — the play MAY have been cut short, which "
            f"this record cannot settle]")


def plan_for(data: dict, entry: dict, setlist_id: Optional[str]) -> dict:
    """What would change in this sidecar, computed from the raw dict."""
    bad = entry.get("new_offset_ms")
    at = str(entry.get("at") or "")
    before = entry.get("old_offset_ms")
    slot = None
    if setlist_id:
        slot = ((data.get("setlist_offsets") or {}).get(setlist_id)) or None
    hist = list((slot or {}).get("history") or [])
    drop_idx = [i for i, h in enumerate(hist)
                if h.get("source") == WHOLE_SONG and h.get("offset_ms") == bad
                and (not at or str(h.get("generated_at") or "")[:19] == at[:19])]
    root = list(data.get("offset_history") or [])
    drop_root = [i for i, h in enumerate(root)
                 if h.get("source") == WHOLE_SONG and h.get("offset_ms") == bad
                 and (not at or str(h.get("iso_timestamp") or "")[:19] == at[:19])]
    current = (slot or {}).get("timestamp_offset_ms") if slot else data.get(
        "timestamp_offset_ms")
    restore_value = (current == bad and before is not None)
    return {
        "slot_id": setlist_id, "slot": slot, "bad_offset_ms": bad,
        "pre_offset_ms": before, "current_offset_ms": current,
        "history": hist, "drop_slot": drop_idx, "drop_root": drop_root,
        "restore_value": restore_value,
        "nothing_to_do": not drop_idx and not drop_root and not restore_value,
    }


def apply_plan(data: dict, plan: dict, entry: dict) -> list[str]:
    """Mutate the RAW DICT only (never through AudioShapeMeta). Returns one
    line per change made."""
    did: list[str] = []
    bad = plan["bad_offset_ms"]
    slot = plan["slot"]
    if plan["drop_slot"] and slot is not None:
        keep = [h for i, h in enumerate(plan["history"]) if i not in set(plan["drop_slot"])]
        slot["history"] = keep
        did.append(f"dropped the {bad:+d} ms whole-song entry from the slot history "
                   f"({len(plan['history'])} -> {len(keep)} entries)")
    if plan["drop_root"]:
        root = list(data.get("offset_history") or [])
        data["offset_history"] = [h for i, h in enumerate(root)
                                  if i not in set(plan["drop_root"])]
        did.append(f"dropped the {bad:+d} ms whole-song entry from offset_history")
    if plan["restore_value"]:
        pre = int(plan["pre_offset_ms"])
        target = slot if slot is not None else data
        key = "timestamp_offset_ms"
        target[key] = pre
        if slot is not None and not (slot.get("history") or []):
            slot["history"] = [{
                "offset_ms": pre,
                "quality": float(slot.get("offset_quality") or 0.0),
                "generated_at": str(entry.get("at") or ""),
                "source": "restored-pre-whole-song",
            }]
            did.append(f"restored the slot to {pre:+d} ms and seeded its history "
                       f"with that one value (the correction had replaced it)")
        else:
            did.append(f"restored the current offset to {pre:+d} ms")
    return did


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--storage", type=Path, default=REPO / "storage",
                    help="storage directory to read (default: this checkout's)")
    ap.add_argument("--since", default="today",
                    help="earliest check to consider: 'today' (UTC, default), "
                         "'all', or an ISO date/time")
    ap.add_argument("--min-play-fraction", type=float, default=DEFAULT_MIN_PLAY_FRACTION)
    ap.add_argument("--max-clock-skew-ms", type=int, default=DEFAULT_MAX_CLOCK_SKEW_MS)
    ap.add_argument("--match-window", type=float, default=300.0,
                    help="seconds a lock-history entry may sit from the check "
                         "and still be that play (default 300)")
    ap.add_argument("--apply", action="store_true",
                    help="write the repairs (backs each sidecar up first)")
    args = ap.parse_args()

    storage: Path = args.storage
    shapes = storage / "audio_shapes"
    if not shapes.is_dir():
        print(f"no audio_shapes under {storage} — nothing to do")
        return 1
    checks = _load(storage / "whole_song_checks.json", [])
    locks = (_load(storage / "lock_history.json", {}) or {}).get("entries") or []
    if args.since == "all":
        since = None
    elif args.since == "today":
        since = dt.datetime.now(dt.timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0)
    else:
        since = _parse(args.since)
        if since is None:
            print(f"--since {args.since!r} is not a date I can read")
            return 1

    corrections = []
    older = 0
    for e in checks if isinstance(checks, list) else []:
        if e.get("action") != "corrected" or e.get("saved") is False:
            continue
        at = _parse(e.get("at") or "")
        if at is None:
            continue
        if since is not None and at < since:
            older += 1
            continue
        corrections.append((at, e))
    corrections.sort(key=lambda p: p[0])

    print(f"whole-song corrections in {storage} since "
          f"{'the beginning' if since is None else since.isoformat()}: "
          f"{len(corrections)}"
          + (f" ({older} older, see --since)" if older else ""))
    print(f"mode: {'APPLY — the sidecars will be written' if args.apply else 'DRY RUN — nothing is written'}")
    print()
    header = (f"{'when (UTC)':19}  {'song':28}  {'saved -> written':20}  "
              f"{'gate':17}  what")
    print(header)
    print("-" * len(header))

    repaired = touched = stood = unknown = 0
    for at, e in corrections:
        name = f"{(e.get('artist') or '')} - {(e.get('title') or '')}".strip(" -")[:28]
        moved = f"{e.get('old_offset_ms')} -> {e.get('new_offset_ms')}"
        side = _sidecar_for(shapes, str(e.get("uri") or ""))
        if side is None:
            print(f"{at.isoformat()[:19]}  {name:28}  {moved:20}  "
                  f"{'no sidecar':17}  nothing to repair (shape gone)")
            unknown += 1
            continue
        data = _load(side, None)
        if not isinstance(data, dict):
            print(f"{at.isoformat()[:19]}  {name:28}  {moved:20}  "
                  f"{'unreadable':17}  {side.name}")
            unknown += 1
            continue
        play = _play_for(locks, str(e.get("uri") or ""), at, args.match_window)
        gate, why = verdict(e, play, data.get("duration_ms"),
                            min_play_fraction=args.min_play_fraction,
                            max_clock_skew_ms=args.max_clock_skew_ms)
        if not gate:
            note = coverage_note(e, data.get("duration_ms"),
                                 min_play_fraction=args.min_play_fraction)
            print(f"{at.isoformat()[:19]}  {name:28}  {moved:20}  {'-':17}  "
                  f"{why}{note}")
            stood += 1
            continue
        slot_id = e.get("setlist_id") or (play or {}).get("setlist_id")
        plan = plan_for(data, e, slot_id)
        if plan["nothing_to_do"]:
            print(f"{at.isoformat()[:19]}  {name:28}  {moved:20}  {gate:17}  "
                  f"already repaired — nothing left to do")
            continue
        notes = []
        if plan["drop_slot"]:
            notes.append(f"drop {len(plan['drop_slot'])} slot-history entry")
        if plan["drop_root"]:
            notes.append(f"drop {len(plan['drop_root'])} offset_history entry")
        notes.append(f"restore current {plan['current_offset_ms']} -> {plan['pre_offset_ms']}"
                     if plan["restore_value"] else
                     f"keep current {plan['current_offset_ms']} (healthier, post-dates it)")
        print(f"{at.isoformat()[:19]}  {name:28}  {moved:20}  {gate:17}  "
              f"{why}; " + ", ".join(notes))
        touched += 1
        if not args.apply:
            continue
        backups = storage / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        bak = backups / f"{side.stem}.json.pre-whole-song-repair-{stamp}"
        shutil.copy2(side, bak)
        did = apply_plan(data, plan, e)
        side.write_text(json.dumps(data, indent=2), encoding="utf-8")
        repaired += 1
        for line in did:
            print(f"{'':19}  {'':28}  {'':20}  {'':17}  -> {line}")
        print(f"{'':19}  {'':28}  {'':20}  {'':17}  -> backup {bak}")

    print()
    print(f"{touched} correction(s) the guard now refuses, {stood} that stand, "
          f"{unknown} that could not be read"
          + (f", {repaired} repaired" if args.apply else
             " — re-run with --apply to repair"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
