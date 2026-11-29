#!/usr/bin/env python3
"""RE-DETECT THE SONGS HE HAS NOT EDITED, at the retuned rules. DRY RUN BY
DEFAULT.

The Admiral, 2026-11-29: "implement the changes on unedited songs and make a
Playlist of the qualifying songs" — and, standing since 2026-11-10, his
edited sequences count as approved IN FULL. So this script's first rule is
the one it can never break:

  A SONG WITH ANY EDIT OF HIS IS NEVER TOUCHED. The predicate is
  `drop_training.has_his_edits` — ANY override (a confirm, a dismissal, a
  dragged handle, a part switched on or off, a `mine:` pre-drop of one of
  his own drops, a half-edit with no state) or ANY added sequence. Not
  "any label", which is narrower: a `mine:` override carries no training
  label but is still a song he has touched. Every skipped song is counted
  and the count is printed, so "zero edited songs changed" is something the
  run states rather than something a reader assumes.

TWO DIFFERENT "CHANGED" SETS, and the difference matters. A stored
detection can be out of date for reasons that have NOTHING to do with the
retune — most of his were written under `drop_floor` 0.1 while his room now
says 0.0, and some songs have been re-captured since. So this script
computes each unedited song's detection TWICE, at `drop_tuning.BASELINE`
and at `drop_tuning.TUNED`, and reports:

  CHANGED VS STORED   stored != retuned. This is what `--apply` writes, and
                      it is right to write: the store should hold today's
                      detection at today's settings.
  CHANGED BY THE RETUNE   baseline != retuned. ONLY these songs sound
                      different BECAUSE OF the retune, so these — and not
                      the wider set — are the "qualifying songs" his
                      playlist is of ("the unedited songs whose drop
                      sequences changed under the retune"). `--json`
                      carries both lists; `changed_by_retune` is the
                      playlist's.

WHAT IT CHANGES, when `--apply` is given: the `detected` block (and its
stamp) of unedited songs whose retuned detection DIFFERS from what is
stored. `detected` is a regenerable cache by the store's own contract
(spectra/services/drop_sequences.py's docstring) — nothing about it is his
— and re-detection never reads or writes `overrides`/`added` anywhere in
this repo. A song whose detection is unchanged is left byte-identical,
stamp included.

WHY WRITE IT AT ALL, since a stamp bump re-detects every song on its next
play? Because "its next play" is the point: 1,200 songs would re-detect one
at a time, over months, and he asked for a playlist of the ones that
changed NOW, to listen to and judge. Writing them is what makes that
playlist possible and what makes the retune audible on a song before he
happens to play it twice.

SAFETY

  * Dry run by default: prints what WOULD change and writes nothing.
  * `--apply` requires `--backup DIR`, writes a timestamped copy of the
    whole store there FIRST, and refuses to continue if that copy cannot be
    read back and parsed.
  * The retuned detection is computed in an ISOLATED temp tree
    (scripts/_drop_offline.py) — his audio shapes and profiles are read,
    never written — and merged into his store THROUGH THE STORE'S OWN
    WRITER (`drop_sequences._mutate`, hence `_write`): one locked atomic
    read-modify-write per song, in the file's own `indent=1` format, so a
    run of this script leaves a diff of only the songs it changed and
    never a whole-file reformat.
  * Nothing here restarts a unit, changes a setting, or touches a light.
    The live `spectra.service` keeps running the code it was started with;
    a deploy is a separate, separately-approved step.

Run from repo root:
  .venv/bin/python scripts/apply_retuned_drops.py                 # dry run
  .venv/bin/python scripts/apply_retuned_drops.py --json out.json
  .venv/bin/python scripts/apply_retuned_drops.py --apply \\
      --backup /home/javi/fleet-spotfx/data/drop-training/backups
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _drop_offline as offline           # noqa: E402

COMPARE_FIELDS = ("drop_ms", "lull_ms", "charge_ms", "tier", "score")
"""What "this song's sequences changed" means, for the report and for the
playlist: the times, the tier and the score of each sequence. A changed
`notes` list or a re-rounded `break_beats` is not a change he can hear."""


def sequence_view(det: dict) -> list[tuple]:
    """A detection's sequences as comparable tuples, in time order, with
    the pre-drop's own moment and kind — everything that decides what
    plays."""
    out = []
    for s in sorted(det.get("sequences") or [], key=lambda q: q.get("drop_ms") or 0):
        pre = s.get("pre_drop") if isinstance(s.get("pre_drop"), dict) else None
        out.append(tuple(s.get(f) for f in COMPARE_FIELDS)
                   + (pre.get("ms") if pre else None, pre.get("kind") if pre else None))
    return out


def describe(before: list[tuple], after: list[tuple]) -> list[str]:
    """Plain lines naming what moved — what the report prints per song."""
    lines = []
    if len(before) != len(after):
        lines.append(f"{len(before)} sequence(s) → {len(after)}")
    names = COMPARE_FIELDS + ("pre_drop_ms", "pre_drop_kind")
    for i, (b, a) in enumerate(zip(before, after)):
        for name, bv, av in zip(names, b, a):
            if bv != av:
                lines.append(f"seq {i + 1}: {name} {bv} → {av}")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-root", default="/home/javi/SpotFX")
    ap.add_argument("--apply", action="store_true",
                    help="write the retuned detections (needs --backup)")
    ap.add_argument("--backup", help="directory for the timestamped store copy")
    ap.add_argument("--json", help="write the whole result here")
    ap.add_argument("--limit", type=int, default=0,
                    help="only look at this many unedited songs (a smoke test)")
    args = ap.parse_args()

    live_root = Path(args.live_root)
    store_file = offline.store_path(live_root)
    store = offline.read_store(live_root)

    from spectra.services import drop_training
    edited = [u for u, e in store.items() if drop_training.has_his_edits(e)]
    unedited = [u for u in store if u not in set(edited)]
    if args.limit:
        unedited = sorted(unedited)[:args.limit]

    print("# Applying the retuned detection to the songs he has NOT edited\n")
    print(f"- store: `{store_file}`")
    print(f"- songs in the store: **{len(store)}**")
    print(f"- songs with ANY edit of his — NEVER TOUCHED: **{len(edited)}**")
    print(f"- unedited songs this run considers: **{len(unedited)}**")
    print(f"- mode: **{'APPLY' if args.apply else 'DRY RUN'}**\n")

    backup_path = None
    if args.apply:
        if not args.backup:
            print("REFUSED: --apply needs --backup DIR (the store is backed up first)",
                  file=sys.stderr)
            return 2
        bdir = Path(args.backup)
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        backup_path = bdir / f"drop_sequences.json.bak-retune-{stamp}"
        shutil.copyfile(store_file, backup_path)
        try:
            check = json.loads(backup_path.read_text(encoding="utf-8"))
            if not isinstance(check, dict) or len(check) != len(store):
                raise ValueError(f"backup holds {len(check)} songs, store has {len(store)}")
        except Exception as exc:                         # noqa: BLE001
            print(f"REFUSED: the backup at {backup_path} did not read back ({exc})",
                  file=sys.stderr)
            return 2
        print(f"- backup: `{backup_path}` ({backup_path.stat().st_size} bytes, "
              f"{len(check)} songs, read back and parsed)\n")

    tmp = Path(tempfile.mkdtemp(prefix="apply_retuned_drops_"))
    changed: dict[str, dict] = {}
    by_retune: dict[str, dict] = {}
    unavailable: list[tuple[str, str]] = []
    same = 0
    try:
        have = offline.isolate(live_root, tmp, unedited)
        offline.hold_every_analysis(2)    # both tunings share one analysis
        from spectra.services import drop_detector, drop_sequences, drop_tuning
        confident, suggested, floor = offline.room_thresholds()
        print(f"- thresholds (his room's): confident {confident}, suggested "
              f"{suggested}, energy floor {floor}")
        print(f"- detector version {drop_detector.DETECTOR_VERSION}, tuning "
              f"`{drop_tuning.TUNED.name}`: "
              f"`{drop_tuning.TUNED.differs_from(drop_tuning.BASELINE)}`\n")
        for uri in unedited:
            if uri not in have:
                unavailable.append((uri, "no captured audio shape or beat analysis"))
                continue
            try:
                analysis = drop_detector.analyse(uri)
                kw = dict(confident_score=confident, suggested_score=suggested,
                          drop_floor=floor)
                det = drop_detector.detect(analysis, **kw, tuning=drop_tuning.TUNED)
                base = drop_detector.detect(analysis, **kw, tuning=drop_tuning.BASELINE)
            except drop_detector.Unavailable as exc:
                unavailable.append((uri, str(exc)))
                continue
            except Exception as exc:                     # noqa: BLE001
                unavailable.append((uri, f"detection failed: {exc}"))
                continue
            stored_det = (store.get(uri) or {}).get("detected") or {}
            before = sequence_view(stored_det)
            after = sequence_view(det.as_dict())
            baseline = sequence_view(base.as_dict())
            if baseline != after:
                # ONLY these sound different BECAUSE OF the retune — the
                # playlist's own set (this script's docstring)
                by_retune[uri] = {"lines": describe(baseline, after),
                                  "sequences": len(after)}
            if before == after:
                same += 1
                continue
            changed[uri] = {
                "before": before, "after": after, "lines": describe(before, after),
                "retune_lines": by_retune.get(uri, {}).get("lines") or [],
                "detected": det.as_dict(),
                "stamp": drop_sequences.stamp_for(uri),
                "sequences_before": len(before), "sequences_after": len(after),
            }
        print("## Result\n")
        print(f"- stored detection already matches the retuned one: **{same}**")
        print(f"- CHANGED VS STORED — what `--apply` writes: **{len(changed)}**")
        print(f"- CHANGED BY THE RETUNE — the playlist's songs: "
              f"**{len(by_retune)}**")
        print(f"- could not be detected (no audio / no beats): "
              f"**{len(unavailable)}**\n")
        print(f"The gap between those two counts is songs whose STORED "
              f"detection was simply out of date — most of his were written "
              f"under a different energy floor — and which the retune itself "
              f"does not change. They are written (the store should hold "
              f"today's detection) and they are NOT in the playlist.\n")
        if by_retune:
            print("### Changed by the retune — the qualifying songs\n")
            print("| song | sequences | what the retune changed |")
            print("|---|---|---|")
            for uri in sorted(by_retune):
                c = by_retune[uri]
                lines = "; ".join(c["lines"][:4])
                if len(c["lines"]) > 4:
                    lines += f" (+{len(c['lines']) - 4} more)"
                print(f"| `{uri}` | {c['sequences']} | {lines} |")
            print()
        if changed:
            print("### Changed vs stored — what would be written\n")
            print("| song | sequences | what moved | the retune's share |")
            print("|---|---|---|---|")
            for uri in sorted(changed):
                c = changed[uri]
                lines = "; ".join(c["lines"][:3])
                if len(c["lines"]) > 3:
                    lines += f" (+{len(c['lines']) - 3} more)"
                share = (f"{len(c['retune_lines'])} of {len(c['lines'])}"
                         if c["retune_lines"] else "none — stale stamp only")
                print(f"| `{uri}` | {c['sequences_before']} → "
                      f"{c['sequences_after']} | {lines} | {share} |")
            print()

        wrote = 0
        if args.apply and changed:
            # ONE atomic read-modify-write of HIS store, through the store's
            # own writer, with the config paths put back first so the writer
            # writes his file and not the temp copy.
            from spectra import config as scfg
            scfg.DROP_SEQUENCES_FILE = store_file
            drop_sequences.reset()
            refused = []
            for uri, c in changed.items():
                def write(e, _c=c, _uri=uri):
                    # THE ONE RULE, checked HERE and not against the scan's
                    # snapshot: `e` is the entry the store's own lock just
                    # read, so a song he edited WHILE this run was scanning
                    # (the scan takes minutes) is still caught. Returning
                    # False leaves the entry exactly as it was.
                    if drop_training.has_his_edits(e):
                        refused.append(_uri)
                        return False
                    e["detected"] = dict(_c["detected"],
                                         stamp=_c["stamp"],
                                         detected_at=int(time.time() * 1000))
                    return True
                # the store's own locked writer: its format (indent=1) and
                # its atomic temp-file replace, never a hand-rolled dump
                if drop_sequences._mutate(uri, write):
                    wrote += 1
            if refused:
                print(f"- SKIPPED **{len(refused)}** song(s) that gained an edit "
                      f"of his while this run was scanning: "
                      f"{', '.join(sorted(refused))}\n")
            print(f"- WROTE **{wrote}** songs' detections into `{store_file}`\n")
            after_store = offline.read_store(live_root)
            still_edited = [u for u in edited
                            if drop_training.has_his_edits(after_store.get(u))]
            same_edits = all(
                (after_store.get(u) or {}).get("overrides") == (store.get(u) or {}).get("overrides")
                and (after_store.get(u) or {}).get("added") == (store.get(u) or {}).get("added")
                for u in store)
            print(f"- verification: his edits unchanged on every song: "
                  f"**{same_edits}**; songs with his edits still "
                  f"**{len(still_edited)}** of {len(edited)}")
            if not same_edits or len(still_edited) != len(edited):
                print("FAILED: an edit of his changed — restore the backup "
                      f"at {backup_path}", file=sys.stderr)
                return 1

        out = {
            "mode": "apply" if args.apply else "dry-run",
            "store": str(store_file), "backup": str(backup_path) if backup_path else None,
            "songs": len(store), "edited_untouched": len(edited),
            "unedited_considered": len(unedited), "unchanged": same,
            "changed": {u: {"lines": c["lines"],
                            "retune_lines": c["retune_lines"],
                            "sequences_before": c["sequences_before"],
                            "sequences_after": c["sequences_after"]}
                        for u, c in changed.items()},
            "changed_uris": sorted(changed),
            # THE PLAYLIST'S OWN SET: songs the retune itself changes
            "changed_by_retune": {u: c["lines"] for u, c in by_retune.items()},
            "changed_by_retune_uris": sorted(by_retune),
            "unavailable": [{"uri": u, "why": w} for u, w in unavailable],
            "wrote": wrote,
            "thresholds": {"confident": confident, "suggested": suggested,
                           "floor": floor},
        }
        if args.json:
            Path(args.json).write_text(json.dumps(out, indent=1, default=str),
                                       encoding="utf-8")
            print(f"\nwrote {args.json}")
        if not args.apply:
            print("\nDRY RUN: nothing was written. Re-run with --apply "
                  "--backup DIR to write these detections.")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
