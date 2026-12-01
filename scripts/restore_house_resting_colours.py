#!/usr/bin/env python3
"""Put his RESTING colour pools back the way they were before the holiday
sets were wired in by hand — the deploy half of house seasons.

His words, 2026-12-01, asked on this exact question: "My old 'calm' color
sets and scenes should apply when no holiday is on", and on when: "restore
with phase 1".

WHAT HAPPENED, AND WHY THIS SCRIPT EXISTS. On 2026-11-30 at 22:32 his three
resting modes carried these colour pools:

    Standard   Calm
    Evening    Calm - Evening
    Dim        Night Light

By 2026-12-01 all three had been REPLACED by hand with holiday sets
(Standard: Christmas Classic / Candy Cane / Winter Frost; Evening: Christmas
Warm / Christmas Classic; Dim: Christmas Warm). That is a wholesale pool
swap, which leaves no undo path inside the product — the `Calm` references
exist nowhere in house_modes.json any more. They survive in one backup
written for an unrelated migration, and in this script.

Now that HOUSE SEASONS exist (spectra/services/seasons.py), the season owns
the holiday colours and his own pools go back underneath, so that taking
Christmas off shows his Calm sets again instead of leaving the house
Christmas in February.

    storage/spectra/house_modes.json, for the modes named by --modes:

      Standard   color_sets -> [ Calm ]
      Evening    color_sets -> [ Calm - Evening ]
      Dim        color_sets -> [ Night Light ]

ONLY `color_sets` ON THOSE THREE MODES. Not the scene pools, not a fixture
hook, not a flow number, not another mode — `_verify` below proves it by
putting the original pools back into the rewritten tree and requiring it to
reproduce the original byte for byte.

RAW-DICT EDIT, never house_store.put_mode (AGENTS.md: re-serialising a
stored model through its class can silently rewrite other fields into a
newer canonical shape). `updated_ms` is deliberately LEFT ALONE, which is
what keeps this invisible: the house layer re-enters a mode when its
`updated_ms` moves, so a bump here would spend a glide on a settings change.
The pools simply stand ready for the next time the mode is entered.

RESOLVED BY NAME, NEVER BY A HARDCODED ID. The three cards are looked up in
storage/color_sets.json by their names; a missing or ambiguous name REFUSES
the run rather than guessing an id.

IDEMPOTENT: a second run finds nothing to do and writes nothing.

BACKUP FIRST: storage/spectra/backups/house_modes-pre-colour-restore-
<stamp>.json. Undo = copy that file back over house_modes.json.

DRY RUN BY DEFAULT; --apply writes.

═══ THE ORDER AT DEPLOY ═══

This script makes the room's colours HIS again, which is only half of what
he asked for. Run it, then turn Christmas on, so the two land as one change
instead of leaving the house on Calm in December:

  1. python scripts/seed_seasons.py --apply        (writes seasons.json)
  2. python scripts/restore_house_resting_colours.py --apply   (this)
  3. turn Christmas on, through the LIVE process so its own state is
     written rather than a file underneath it:

       curl -sS -X POST http://127.0.0.1:8010/spectra/api/house/season \\
         -H 'content-type: application/json' \\
         -d '{"season": "Christmas", "source": "spectra"}'

     or just say it to Sonic: "put the house in Christmas".

Step 3 is a live write and belongs to whoever is deploying, not to this
script: house_state.json is held IN MEMORY by the running process
(house_store._state) and written through on every change, so a file edit
underneath it would simply be overwritten. The season routes are the
supported way in. This script never restarts anything and never touches a
live process.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent

#: mode name -> the colour card name its pool held on 2026-11-30 22:32,
#: read from storage/spectra/backups/house_modes-pre-media-lighting-
#: 20261130-223248.json. One card per mode, each at weight 1.0, which is
#: exactly the shape those pools had.
RESTORE = {
    "Standard": "Calm",
    "Evening": "Calm - Evening",
    "Dim": "Night Light",
}


class RestoreError(Exception):
    """Refuses the run — nothing is written."""


def _load_json(path: Path, what: str) -> tuple[str, dict]:
    if not path.exists():
        raise RestoreError(f"{path} does not exist")
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RestoreError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RestoreError(f"{path} is not {what}")
    return text, data


def card_ids(colour_path: Path, names: list[str]) -> dict[str, str]:
    """{card name: id}, resolved from his live colour-set file. A name that
    matches nothing, or more than one card, REFUSES the run."""
    _text, cards = _load_json(colour_path, "a colour-set file")
    by_name: dict[str, list[str]] = {}
    for cid, card in cards.items():
        if not isinstance(card, dict):
            continue
        nm = str(card.get("name", "")).strip().lower()
        if nm:
            by_name.setdefault(nm, []).append(cid)
    out: dict[str, str] = {}
    for name in names:
        hits = by_name.get(name.strip().lower(), [])
        if not hits:
            raise RestoreError(
                f"no colour set or group is named {name!r} in {colour_path} — "
                "check the live file rather than guessing an id")
        if len(hits) > 1:
            raise RestoreError(
                f"{len(hits)} colour cards are named {name!r} — refusing to "
                "guess which one his pool meant")
        out[name] = hits[0]
    return out


def plan(modes_path: Path, colour_path: Path,
         wanted: dict[str, str]) -> tuple[str, str, list[str], list[str]]:
    """(before, after, changed, already) — the file's text before and after,
    one line per mode changed and per mode already right."""
    before, data = _load_json(modes_path, "a house-mode library")
    if not isinstance(data.get("modes"), list):
        raise RestoreError(f"{modes_path} has no 'modes' list")
    ids = card_ids(colour_path, sorted(set(wanted.values())))
    seen: set[str] = set()
    changed: list[str] = []
    already: list[str] = []
    for mode in data["modes"]:
        if not isinstance(mode, dict):
            continue
        name = str(mode.get("name", "")).strip()
        target_name = next((v for k, v in wanted.items()
                            if k.strip().lower() == name.lower()), None)
        if target_name is None:
            continue
        seen.add(name.lower())
        target = [{"card_id": ids[target_name], "weight": 1.0}]
        current = mode.get("color_sets")
        if not isinstance(current, list):
            raise RestoreError(f"mode {name!r} has no 'color_sets' list — "
                               "check the live file rather than guessing")
        if current == target:
            already.append(f"{name}: already [{target_name}]")
            continue
        was = ", ".join(str(p.get("card_id", "?"))[:8] for p in current
                        if isinstance(p, dict)) or "(empty)"
        changed.append(f"{name}: color_sets [{was}] -> [{target_name}]")
        # RAW-DICT EDIT: this one key, in place. Nothing re-serialised,
        # `updated_ms` deliberately left alone.
        mode["color_sets"] = target
    missing = sorted(k for k in wanted if k.strip().lower() not in seen)
    if missing:
        raise RestoreError("no mode is named " + ", ".join(repr(m) for m in missing)
                           + " — check the live file rather than guessing")
    # The SAME serialisation house_store._write_json uses, so the only lines
    # in the diff are the ones this script means to change.
    after = json.dumps(data, indent=2)
    if before == after:
        after = before
    return before, after, changed, already


def _verify(before: str, after: str, wanted: dict[str, str]) -> None:
    """Prove nothing but `color_sets` on the named modes moved: put the
    ORIGINAL pools back into the `after` tree and require it to reproduce
    `before`'s parsed tree exactly."""
    old = json.loads(before)
    new = json.loads(after)
    names = {k.strip().lower() for k in wanted}
    old_by_id = {m.get("id"): m for m in old["modes"] if isinstance(m, dict)}
    for mode in new["modes"]:
        if not isinstance(mode, dict):
            continue
        if str(mode.get("name", "")).strip().lower() not in names:
            continue
        src = old_by_id.get(mode.get("id"))
        if src is None:
            raise RestoreError(f"mode {mode.get('name')!r} lost its id")
        if "color_sets" in src:
            mode["color_sets"] = src["color_sets"]
        else:
            mode.pop("color_sets", None)
    if new != old:
        raise RestoreError("the rewrite would change more than the colour pools "
                           "on the named modes — refusing")


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--root", type=Path, default=REPO,
                    help="the checkout whose storage/ is restored (default: this one)")
    ap.add_argument("--modes", default=",".join(RESTORE),
                    help="comma-separated mode names (default: %(default)s)")
    args = ap.parse_args(argv)
    names = [n.strip() for n in args.modes.split(",") if n.strip()]
    unknown = [n for n in names
               if n.lower() not in {k.lower() for k in RESTORE}]
    if unknown:
        print("REFUSED: this script only knows the pre-holiday pool for "
              + ", ".join(sorted(RESTORE))
              + f"; it has no recorded pool for {', '.join(repr(u) for u in unknown)}")
        return 2
    wanted = {k: v for k, v in RESTORE.items()
              if k.lower() in {n.lower() for n in names}}
    modes_path = args.root / "storage" / "spectra" / "house_modes.json"
    colour_path = args.root / "storage" / "color_sets.json"
    try:
        before, after, changed, already = plan(modes_path, colour_path, wanted)
        _verify(before, after, wanted)
    except RestoreError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for line in already:
        print(f"already right: {line}")
    for line in changed:
        print(f"change: {line}")
    if before == after:
        print("nothing to do — every named mode already carries its own "
              "resting colours")
        return 0
    print("".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"{modes_path} (before)", tofile=f"{modes_path} (after)", n=2)))
    if not args.apply:
        print("dry run — nothing written (pass --apply)")
        return 0
    if modes_path.read_text(encoding="utf-8") != before:
        print("REFUSED: the file changed while planning — run again")
        return 2
    backups = args.root / "storage" / "spectra" / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    dest = backups / ("house_modes-pre-colour-restore-"
                      + time.strftime("%Y%m%d-%H%M%S") + ".json")
    dest.write_text(before, encoding="utf-8")
    _write_atomic(modes_path, after)
    if modes_path.read_text(encoding="utf-8") != after:
        print("WROTE, BUT THE RE-READ DIFFERS — restore the backup:", dest)
        return 2
    print(f"backup: {dest}")
    print("written. `updated_ms` was left alone on purpose, so the running "
          "engine spends no glide on this; the pools stand ready for the "
          "next time each mode is entered.")
    print("NEXT: turn the season on through the LIVE process, so his own "
          "colours and the holiday ones change over as ONE glide —")
    print("  curl -sS -X POST http://127.0.0.1:8010/spectra/api/house/season \\")
    print("    -H 'content-type: application/json' \\")
    print("    -d '{\"season\": \"Christmas\", \"source\": \"spectra\"}'")
    print("  (or say \"put the house in Christmas\" to Sonic)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
