#!/usr/bin/env python3
"""Let the music take the Hue lights in Evening — the one DATA change the
Media Lighting flag needs (the Admiral, 2026-11-30, routed through River).

His words: "When the flag is on, music takes the lights in Standard,
Evening and Dim. Evening currently holds the house lighting during music,
so it changes to letting the music take the room."

Standard and Dim ALREADY carried `music_hue: "room"` — their Hue lights
already followed the show while music played. Evening alone HELD them, and
that is the one thing out of step with his sentence. So this script changes
exactly ONE field on exactly ONE mode.

`music` IS NOT THIS SCRIPT'S BUSINESS. All three of those modes carry his
own tuned `music: "calm"` (keep the mode's scene, flares only). River's
accepted design is "flag on = exactly as today, except Evening's music_hue
hold -> room", so pushing `music` to `"show"` would hand the whole room's
scene to the music in three modes he never asked to change — his own
tuning, silently replaced (AGENTS.md: "his data is not yours to silently
change"). An earlier version of this script did exactly that; DJ caught it
at the 2026-11-30 deploy BEFORE it ran and applied Evening's `music_hue`
by hand, so the live file is already right and this script reports it as
already-right.

The code half (POST /api/house/media-lighting, the flag that arms the TV
modes and every mode's music policy, and the startup pull that reads
`input_boolean.media_lighting` back from Home Assistant) ships without
touching his stored modes at all. This script is the other half:

  storage/spectra/house_modes.json, for the modes named by --modes
  (default Evening):

    music_hue  "hold" -> "room"   so the Hue lights follow the show

NOTHING ELSE IS TOUCHED — not `music`, not another field, not another
mode. Night light and Away keep `music: "ignore"` / `music_hue: "hold"`
(his answer: they "still ignore music"), and so does every mode not named
on the command line, TV and TV paused included. A mode already at the
target value is reported as already-right and not rewritten.

RAW-DICT EDIT, never house_store.put_mode (AGENTS.md: re-serialising a
stored model through its class can silently rewrite other fields into a
newer canonical shape, and `updated_ms` moving would re-enter the mode on
the next tick). Exactly one key per named mode is replaced; the file is
re-read after the write and every other byte compared.

IDEMPOTENT: a second run finds nothing to do and writes nothing.

BACKUP FIRST: storage/spectra/backups/house_modes-pre-media-lighting-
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
DEFAULT_MODES = ("Evening",)
#: the ONE field this script owns, and the value his ask asks for. `music`
#: is deliberately absent — see the module docstring.
TARGET = {"music_hue": "room"}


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
    one line per mode changed and per mode already at the target."""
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
        moves = {k: v for k, v in TARGET.items() if mode.get(k) != v}
        if not moves:
            already.append(f"{name}: already music_hue="
                           f"{mode.get('music_hue')!r}")
            continue
        for key, value in moves.items():
            changed.append(f"{name}: {key} {mode.get(key)!r} -> {value!r}")
            # RAW-DICT EDIT: this one key, in place. Nothing re-serialised,
            # `updated_ms` deliberately left alone.
            mode[key] = value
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
    """Prove nothing but this script's own two keys on the named modes moved:
    put the ORIGINAL values back into the `after` tree and require it to
    reproduce `before`'s parsed tree exactly."""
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
        for key in TARGET:
            if key in src:
                mode[key] = src[key]
            else:
                mode.pop(key, None)
    if new != old:
        raise MigrateError("the rewrite would change more than music_hue on "
                           "the named modes — refusing")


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
        print("nothing to do — every named mode already lets the music "
              "take its Hue lights")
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
    dest = backups / ("house_modes-pre-media-lighting-"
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
