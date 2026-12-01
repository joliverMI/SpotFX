#!/usr/bin/env python3
"""Turn the COLOUR RE-ROLL on for a live house mode — the opt-in half of
the Admiral's 2026-12-01 ask.

His words: "I have 3 colors for 'Standard' lighting in house modes.
However, it seems like there is nothing that will cause them to change
between them. I don't want it to 'drift' because I don't want them to
blend. I want them to discretely change (though I do want a brief
fade/transition of about 3 seconds). So let's add an option to 'drift' as
we have it, but a separate setting for 're-roll frequency'. Default 3
minutes. Also add a fade time for when it rerolls."

The code half (spectra/models/house_mode.py's `HouseFlow.colour_change` /
`reroll_every_min` / `reroll_fade_s`, and spectra/services/house.py's
`_reroll_colour`) ships DEFAULTED TO "drift", so every stored mode keeps
doing exactly what it does today until this script runs. There is no
automatic migration on purpose: his modes are his data (AGENTS.md, "his
data is not yours to silently change"), and a mode's colour behaviour is
the most visible thing in the room.

  storage/spectra/house_modes.json, for the modes named by --modes
  (default Standard):

    flow.colour_change     -> "reroll"      the discrete change
    flow.reroll_every_min  -> 3.0           his "default 3 minutes"
    flow.reroll_fade_s     -> 3.0           his "about 3 seconds"

Only Standard by default, because Standard is the mode his sentence is
about — the one carrying the Calm group's three colours with
`journey_deg_per_min: 0.0`, i.e. the one where nothing ever changes them.
Evening, Dim, Night light, Away, TV and TV paused are left alone; name
them with --modes if he wants them too.

NOTHING ELSE IS TOUCHED — not `journey_deg_per_min` (kept as authored, so
flipping `colour_change` back to "drift" restores today's behaviour
exactly), not `scene_every_min`, not another mode.

RAW-DICT EDIT, never house_store.put_mode (AGENTS.md: re-serialising a
stored model through its class can silently rewrite other fields into a
newer canonical shape, and `updated_ms` moving would re-enter the mode on
the next tick — a visible glide in his room for a settings change).

IDEMPOTENT: a second run finds nothing to do and writes nothing.

BACKUP FIRST: storage/spectra/backups/house_modes-pre-colour-reroll-
<stamp>.json. Undo = copy that file back over house_modes.json.

DRY RUN BY DEFAULT; --apply writes. It writes a FILE, not a live process:
`systemctl --user restart spectra` (or the next restart) is what makes the
live engine read it, and that restart is the Admiral's call, never this
script's.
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
DEFAULT_MODES = ("Standard",)
#: the three `flow` keys this script owns, and the values his ask names.
TARGET = {"colour_change": "reroll", "reroll_every_min": 3.0,
          "reroll_fade_s": 3.0}


class MigrateError(Exception):
    """Refuses the run — nothing is written."""


def _load(path: Path) -> tuple[str, dict]:
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MigrateError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(data.get("modes"), list):
        raise MigrateError(f"{path} has no 'modes' list")
    return text, data


def plan(path: Path, names: list[str]) -> tuple[str, str, list[str], list[str]]:
    """(before, after, changed, already) — the file's text before and after,
    one line per key changed and per mode already at the target."""
    before, data = _load(path)
    wanted = {n.strip().lower() for n in names if n.strip()}
    seen: set[str] = set()
    changed: list[str] = []
    already: list[str] = []
    for mode in data["modes"]:
        if not isinstance(mode, dict):
            continue
        name = str(mode.get("name", "")).strip()
        if name.lower() not in wanted:
            continue
        seen.add(name.lower())
        flow = mode.get("flow")
        if not isinstance(flow, dict):
            raise MigrateError(f"mode {name!r} has no 'flow' object — "
                               "check the live file rather than guessing")
        moves = {k: v for k, v in TARGET.items() if flow.get(k) != v}
        if not moves:
            already.append(f"{name}: already re-rolling every "
                           f"{flow.get('reroll_every_min')} min over "
                           f"{flow.get('reroll_fade_s')} s")
            continue
        for key, value in moves.items():
            changed.append(f"{name}: flow.{key} {flow.get(key)!r} -> {value!r}")
            # RAW-DICT EDIT: these keys, in place. Nothing re-serialised,
            # `updated_ms` deliberately left alone.
            flow[key] = value
    missing = sorted(wanted - seen)
    if missing:
        raise MigrateError("no mode is named " + ", ".join(repr(m) for m in missing)
                           + " — check the live file rather than guessing")
    # The SAME serialisation house_store._write_json uses (json.dump with
    # indent=2, ensure_ascii default, no trailing newline), so the only
    # lines in the diff are the ones this script means to change.
    after = json.dumps(data, indent=2)
    if before == after:
        after = before
    return before, after, changed, already


def _verify(before: str, after: str, names: list[str]) -> None:
    """Prove nothing but this script's own three `flow` keys on the named
    modes moved: put the ORIGINAL values back into the `after` tree and
    require it to reproduce `before`'s parsed tree exactly."""
    old = json.loads(before)
    new = json.loads(after)
    wanted = {n.strip().lower() for n in names if n.strip()}
    old_by_id = {m.get("id"): m for m in old["modes"] if isinstance(m, dict)}
    for mode in new["modes"]:
        if not isinstance(mode, dict):
            continue
        if str(mode.get("name", "")).strip().lower() not in wanted:
            continue
        src = old_by_id.get(mode.get("id"))
        if src is None:
            raise MigrateError(f"mode {mode.get('name')!r} lost its id")
        src_flow = src.get("flow") or {}
        flow = mode.get("flow") or {}
        for key in TARGET:
            if key in src_flow:
                flow[key] = src_flow[key]
            else:
                flow.pop(key, None)
    if new != old:
        raise MigrateError("the rewrite would change more than the colour "
                           "re-roll keys on the named modes — refusing")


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
                    help="the checkout whose storage/ is migrated (default: this one)")
    ap.add_argument("--modes", default=",".join(DEFAULT_MODES),
                    help="comma-separated mode names (default: %(default)s)")
    args = ap.parse_args(argv)
    names = [n for n in args.modes.split(",") if n.strip()]
    path = args.root / "storage" / "spectra" / "house_modes.json"
    if not path.exists():
        print(f"REFUSED: {path} does not exist")
        return 2
    try:
        before, after, changed, already = plan(path, names)
        _verify(before, after, names)
    except MigrateError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for line in already:
        print(f"already right: {line}")
    for line in changed:
        print(f"change: {line}")
    if before == after:
        print("nothing to do — every named mode already re-rolls its colours")
        return 0
    print("".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"{path} (before)", tofile=f"{path} (after)", n=2)))
    if not args.apply:
        print("dry run — nothing written (pass --apply)")
        return 0
    if path.read_text(encoding="utf-8") != before:
        print("REFUSED: the file changed while planning — run again")
        return 2
    backups = args.root / "storage" / "spectra" / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    dest = backups / ("house_modes-pre-colour-reroll-"
                      + time.strftime("%Y%m%d-%H%M%S") + ".json")
    dest.write_text(before, encoding="utf-8")
    _write_atomic(path, after)
    reread = path.read_text(encoding="utf-8")
    if reread != after:
        print("WROTE, BUT THE RE-READ DIFFERS — restore the backup:", dest)
        return 2
    print(f"backup: {dest}")
    print("written. The live engine reads it on its next restart, which is "
          "the Admiral's call — this script never restarts anything.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
