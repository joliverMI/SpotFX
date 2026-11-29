"""DE-OVERLAP HIS DROP SEQUENCES (2026-11-29 — the Admiral: "For dj, song
don't be shy and others are showing overlapping drop sequences. I've seen
others where it seemed like they were all duplicated").

WHAT WENT WRONG, in one paragraph. A song's detection is a regenerable cache
re-run whenever its stamp goes stale, and the stamp carries the audio shape's
own first and last timestamp (`drop_sequences.song_inputs`): a fresh capture
that starts at a different point in the track shifts the song's WHOLE
timebase at once, so every drop is re-found a beat or more from where it was.
His overrides are keyed by the drop they were made against, and paired back
to the new detection within MATCH_BEATS (two beats) only — so each override
fell outside its own drop's new place, orphaned as a `detection_lost` row,
AND the same drop, found again, was listed beside it as a fresh detection.
One drop, two overlapping sequences, their charges and lulls on top of each
other. A single drop re-found a bar off does it once; a whole-song shift does
it to every drop of the song at once — his "they were all duplicated".

NOTHING WAS EVER STORED TWICE. The duplication lived entirely in the merged
view the Timeline and the Drops panel read: no song in his store holds two
overrides for one drop, and no detection holds two drops within two beats.
`MOVED_MATCH_BEATS` and `_pair_overrides`' MOVED pass (spectra/services/
drop_sequences.py) are the fix, and they remove the doubled row the moment
the code is live, without touching a byte of stored data.

SO WHAT IS LEFT FOR THIS SCRIPT. One piece of hygiene, and one audit:

  audit (always)  every song whose merged view lists one drop twice, and
                  every override of his that pairs with no detection at all.
                  Run it before and after the fix: before, it names the
                  affected songs; after, it should find nothing.
  re-key (--apply)  an override the MOVED pass pairs is re-keyed onto the
                  drop the detector now finds, so the store says plainly
                  what the read already works out and no longer leans on
                  the wider reach. HIS EDIT IS NOT CHANGED: every handle
                  time, part, pre-drop, state and the `detected` snapshot he
                  was looking at travel across byte for byte; only the key
                  moves, and `rekeyed_from` records where it was. Nothing is
                  deleted, nothing is merged, no drop of his is dropped.

HIS EDITS ARE AUTHORITATIVE AND THIS SCRIPT NEVER OVERRULES ONE. Where a
drop really is listed twice, the row that goes is the DETECTION — the
regenerable cache — never his override; that is `_stand_down_duplicates`'s
rule and this script only reports it. A DISMISSAL IS NEVER RE-KEYED: "not a
drop" is a statement about a place in the music, and his two-beat rule for
it stands (`_pair_overrides`' "A DISMISSAL NEVER TRAVELS").

DRY RUN BY DEFAULT: lists what it would do and writes nothing. `--apply`
copies the store to `drop_sequences.json.bak-dedupe-<stamp>` beside itself
first, then re-keys exactly what the dry run listed, one write of the file.

  .venv/bin/python scripts/dedupe_overlapping_drops.py \\
      [--file storage/spectra/drop_sequences.json] [--profiles storage/profiles] \\
      [--uri URI] [--json] [--apply]

`--file` names the store (default: the configured one); `--profiles` a song
profile folder to name songs by title; `--uri` limits it to one song.
Read-only unless `--apply`.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from spectra import config  # noqa: E402
from spectra.services import drop_sequences as ds  # noqa: E402


def _titles(folder: Path | None) -> dict:
    out: dict[str, str] = {}
    if folder is None or not folder.is_dir():
        return out
    for f in folder.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        uri = d.get("spotify_uri")
        if isinstance(uri, str):
            out[uri] = f"{d.get('artist') or '?'} — {d.get('title') or '?'}"
    return out


def _fmt(ms) -> str:
    if ms is None:
        return "?"
    m = int(ms) // 60000
    return f"{m}:{(int(ms) - m * 60000) / 1000:04.1f}"


def _song_report(uri: str, entry: dict) -> dict | None:
    """What this song needs, or None when it is clean. `rekey` is the
    MOVED-paired overrides (the hygiene `--apply` performs); `orphans` the
    overrides nothing pairs at all; `doubled` any drop the merged view would
    still list twice once the fix is live (there should be none)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("detected"), dict):
        return None
    beat = ds._beat_ms(entry)
    dets = ds._detected_list(entry)
    overrides = entry.get("overrides") or {}
    keys = ds._override_keys(overrides)

    paired = ds._pair_overrides(entry, beat)
    near = ds._pair_overrides(entry, beat, moved=False)
    by_okey = {o: i for i, o in paired.items()}

    rekey, orphans = [], []
    for k_ms, okey in keys:
        i = by_okey.get(okey)
        if i is None:
            orphans.append({"key": okey, "drop_ms": k_ms,
                            "state": (overrides[okey] or {}).get("state")})
            continue
        if okey in near.values():
            continue                                  # paired within two beats
        new_ms = int(dets[i]["drop_ms"])
        rekey.append({"key": okey, "drop_ms": k_ms, "to_key": dets[i]["key"],
                      "to_drop_ms": new_ms, "shift_ms": new_ms - k_ms,
                      "state": (overrides[okey] or {}).get("state")})

    # a drop the merged view would still list twice: an unpaired override of
    # his with a bare detection inside MATCH_BEATS of it
    unpaired = [int(s["drop_ms"]) for i, s in enumerate(dets) if i not in paired]
    doubled = [{**o, "detection_ms": d} for o in orphans
               if o["state"] != ds.STATE_DISMISSED
               for d in unpaired if abs(d - o["drop_ms"]) <= ds.MATCH_BEATS * beat]

    if not (rekey or orphans or doubled):
        return None
    return {"uri": uri, "beat_ms": round(beat, 1), "rekey": rekey,
            "orphans": orphans, "doubled": doubled}


def _atomic_write(path: Path, data: dict) -> None:
    """Write `data` as JSON to `path` the same way drop_sequences._write()
    does: a tempfile beside it, then `os.replace()` — so a concurrent reader
    (the live `spectra.service`, which reads this exact file on every
    `view()`/`stored()` call) never sees a partial file."""
    directory = str(path.parent) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".drop_sequences", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _rekey(entry: dict, rekey: list[dict]) -> int:
    """Move each override onto the key the detector now finds. His edit
    travels byte for byte; only the key moves. Returns how many moved."""
    overrides = entry.get("overrides")
    if not isinstance(overrides, dict):
        return 0
    moved = 0
    for r in rekey:
        ov = overrides.get(r["key"])
        if not isinstance(ov, dict) or r["to_key"] in overrides:
            continue
        rec = copy.deepcopy(ov)
        rec.setdefault("rekeyed_from", r["key"])
        overrides[r["to_key"]] = rec
        del overrides[r["key"]]
        moved += 1
    return moved


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path, default=None)
    ap.add_argument("--profiles", type=Path, default=None)
    ap.add_argument("--uri", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    path = args.file or config.DROP_SEQUENCES_FILE
    if not Path(path).is_file():
        print(f"no drop store at {path}", file=sys.stderr)
        return 2
    store = json.loads(Path(path).read_text(encoding="utf-8"))
    titles = _titles(args.profiles)

    reports = []
    for uri, entry in store.items():
        if args.uri and uri != args.uri:
            continue
        r = _song_report(uri, entry)
        if r is not None:
            r["title"] = titles.get(uri)
            reports.append(r)
    reports.sort(key=lambda r: (-len(r["rekey"]), r["uri"]))

    n_rekey = sum(len(r["rekey"]) for r in reports)
    n_doubled = sum(len(r["doubled"]) for r in reports)
    n_orphans = sum(len(r["orphans"]) for r in reports)

    applied = None
    if args.apply and n_rekey:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = Path(f"{path}.bak-dedupe-{stamp}")
        shutil.copy2(path, backup)
        moved = 0
        for r in reports:
            moved += _rekey(store[r["uri"]], r["rekey"])
        _atomic_write(Path(path), store)
        applied = {"backup": str(backup), "rekeyed": moved,
                   "songs": len([r for r in reports if r["rekey"]])}

    if args.json:
        print(json.dumps({"file": str(path), "songs": reports, "applied": applied,
                          "counts": {"songs": len(reports), "rekey": n_rekey,
                                     "orphans": n_orphans, "doubled": n_doubled}},
                         indent=2, ensure_ascii=False))
        return 0
    else:
        if not reports:
            print(f"{path}: nothing to do — every override of his pairs with the "
                  "drop the detector finds, and no drop is listed twice.")
        for r in reports:
            print(f"\n{r['title'] or r['uri']}  ({r['uri']}, beat {r['beat_ms']} ms)")
            for x in r["rekey"]:
                print(f"  re-key  {x['key']} -> {x['to_key']}   "
                      f"{_fmt(x['drop_ms'])} -> {_fmt(x['to_drop_ms'])} "
                      f"({x['shift_ms']:+d} ms, {x['state']})")
            for x in r["doubled"]:
                print(f"  DOUBLED his {x['key']} ({x['state']}) at {_fmt(x['drop_ms'])} "
                      f"beside a detection at {_fmt(x['detection_ms'])} — the fix "
                      "(MOVED_MATCH_BEATS) is what removes this row")
            for x in r["orphans"]:
                if any(d["key"] == x["key"] for d in r["doubled"]):
                    continue
                print(f"  orphan  {x['key']} ({x['state']}) at {_fmt(x['drop_ms'])} — "
                      "the analysis no longer finds this drop; it stays his, untouched")
        print(f"\n{len(reports)} song(s): {n_rekey} override(s) to re-key, "
              f"{n_doubled} drop(s) still listed twice, {n_orphans} orphan(s).")

    if not args.apply:
        if n_rekey:
            print("dry run — nothing written. Re-run with --apply to re-key.")
    elif applied is None:
        print("--apply: nothing to re-key.")
    else:
        print(f"backed up to {applied['backup']}\nre-keyed {applied['rekeyed']} "
              f"override(s) across {applied['songs']} song(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
