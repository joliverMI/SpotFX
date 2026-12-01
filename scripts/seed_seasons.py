#!/usr/bin/env python3
"""Seed HOUSE SEASONS — the dated overlays on his resting modes
(spectra/services/seasons.py; design /home/javi/fleet-spotfx/data/
seasons-mode-design/report.md §8 and §10 phase 5).

The Admiral, 2026-12-01: "Same with the seasons mode, i do want that, but
let's build it in parallel and dive deep on how to do it", then "for house
seasons, go ahead and build", and on the dates: "On by default. Toggleable
in settings."

    storage/spectra/seasons.json — ten seasons, each overlaying the three
    resting modes he named ("yes, as described"): Standard, Evening, Dim.

═══ WHAT EACH SEASON CARRIES, AND WHAT IT DELIBERATELY DOES NOT ═══

EACH SEASON SETS A COLOUR POOL AND NOTHING ELSE. Every colour set and group
below already exists in his library — the twelve holiday cards he authored
on 2026-12-01 — and is resolved HERE BY NAME, never by a hardcoded id.

Deliberately NOT seeded, each for a stated reason rather than an oversight:

  * NO SCENE POOL. Leaving a season's `scenes` unset means HIS OWN scene
    pool stands (House Fish / House Star), which is what "use the existing
    scenes for now" means. THE HOOK FOR THE HOLIDAY SCENE: when the
    twinkle/retro-chase scene from data/holiday-effects-plan/report.md is
    built and he has tuned it live (docs/ADDING_EFFECTS.md's human tuning
    gate, which this script must not jump), one call adds it to Christmas
    and nothing else changes —

        "make Christmas use <the scene> on Standard"      (Sonic), or
        POST /api/house/seasons with
          modes.Standard.scenes = [{"scene_id": "<id>"}]

  * NO FIXTURE HOOKS. A season CAN carry per-fixture level / motion / fps
    (that is how Evening and Dim could get a `holiday-strip` hook they do
    not have today), but every number in his existing hooks was tuned live
    in his room, and a seeded guess at a motion or a level is exactly the
    kind of thing the tuning gate exists to prevent. Added later with
    `set_season_fixture` or the Seasons tab, per fixture, when he has
    looked at it.

  * NO `flow` OVERLAY. The re-roll interval, the scene clock and the colour
    journey stay his.

So this seed is purely additive and purely reversible: it writes one new
file and touches nothing he authored.

═══ THE DATES ═══

Seven seasons carry windows; THREE DO NOT, each for its own reason:

  Hanukkah   lunisolar — no month/day or weekday rule can compute it, and
             neither the stdlib nor dateutil has a Hebrew calendar. Turned
             on by hand or by Home Assistant.
  Winter     the Admiral, 2026-12-01: "use home assistant". River's
             automation turns it on from the weather through
             POST /api/house/season; SPECTRA deliberately has no weather
             condition of its own.

(The third no-dates case is simply any season he later adds by hand.)

Christmas's window WRAPS New Year — the day after Thanksgiving to 6 January
— and Christmas and New Year's Eve overlap on 30 Dec, 31 Dec and 1 Jan,
where the narrower window wins and New Year's Eve has those three days.
Both are the date clock's own business (spectra/services/season_clock.py);
nothing here encodes either.

THE DATE CLOCK SHIPS ON (`auto_enabled`, his "On by default") on a FRESH
seed — no existing seasons.json — so on the first tick after this file
exists the house enters whichever season today falls in. Once the file
exists, `auto_enabled` IS HIS: a bare re-run (no flag) never touches it,
whatever he has since set it to through the Seasons tab, Sonic, or Home
Assistant. Pass --dates-off or --dates-on to set it explicitly either way
— on a fresh seed or over an existing one, that flag IS him toggling it,
not the seed guessing.

IDEMPOTENT by name: a season this file already holds is left exactly as it
is unless --overwrite is given, and `auto_enabled` is left exactly as it is
unless --dates-off/--dates-on is given, so re-running never undoes an edit
he made on the Seasons tab.

BACKUP FIRST, when there is anything to back up:
storage/spectra/backups/seasons-pre-seed-<stamp>.json.

DRY RUN BY DEFAULT; --apply writes. It writes a FILE and never touches a
live process or restarts anything.

Pair with scripts/restore_house_resting_colours.py, which puts his own
resting colours back underneath these seasons — see that script's "THE
ORDER AT DEPLOY" section.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent

#: The three resting modes a season overlays (the Admiral, 2026-12-01: "yes,
#: as described"). Night light and Away are deliberately never named: one
#: runs while the house sleeps and the other switches everything off.
RESTING_MODES = ("Standard", "Evening", "Dim")

THANKSGIVING = {"kind": "nth_weekday", "month": 11, "weekday": 3, "n": 4}


def _fixed(month: int, day: int) -> dict:
    return {"kind": "fixed", "month": month, "day": day}


def _window(start: dict, end: dict) -> dict:
    return {"start": start, "end": end}


#: (name, colour card name, windows, notes). The card names are his own, in
#: storage/color_sets.json; this script resolves each to an id at seed time
#: and REFUSES rather than guessing if one is missing.
SEASONS: tuple[tuple[str, str, list, str], ...] = (
    ("Christmas", "Christmas",
     [_window({**THANKSGIVING, "offset_days": 1}, _fixed(1, 6))],
     "The day after Thanksgiving to Twelfth Night. Draws the Christmas "
     "GROUP, so its four sets rotate. The holiday twinkle/chase scene goes "
     "on this season's scene pool once it has been tuned live."),
    ("New Year's Eve", "New Year's Eve",
     [_window(_fixed(12, 30), _fixed(1, 1))],
     "Three days inside Christmas. The narrower window wins, so these three "
     "days are its own."),
    ("Winter", "Winter Frost",
     [],
     "NO DATES, by his own instruction: \"use home assistant\". River's "
     "automation turns this on and off from the weather with "
     "POST /api/house/season."),
    ("Valentine's", "Valentine's",
     [_window(_fixed(2, 7), _fixed(2, 15))], ""),
    ("St. Patrick's", "St. Patrick's",
     [_window(_fixed(3, 14), _fixed(3, 18))], ""),
    ("Easter", "Easter Pastels",
     [_window({"kind": "easter", "offset_days": -7},
              {"kind": "easter", "offset_days": 1})],
     "Holy Week into Easter Monday — a computed date, which is why the "
     "window language needs an Easter anchor at all."),
    ("Independence Day", "Independence Day",
     [_window(_fixed(6, 28), _fixed(7, 5))], ""),
    ("Halloween", "Halloween",
     [_window(_fixed(10, 1), _fixed(10, 31))], "The whole of October."),
    ("Thanksgiving", "Thanksgiving Harvest",
     [_window({**THANKSGIVING, "offset_days": -6}, dict(THANKSGIVING))],
     "The week up to and including Thanksgiving; Christmas opens the day "
     "after it ends."),
    ("Hanukkah", "Hanukkah",
     [],
     "NO DATES: lunisolar, so no month/day or weekday rule can compute it "
     "and the stdlib has no Hebrew calendar. Turned on by hand or by Home "
     "Assistant."),
)


class SeedError(Exception):
    """Refuses the run — nothing is written."""


def _load_json(path: Path, what: str) -> dict:
    if not path.exists():
        raise SeedError(f"{path} does not exist")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SeedError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SeedError(f"{path} is not {what}")
    return data


def card_ids(colour_path: Path, names: list[str]) -> dict[str, str]:
    """{card name: id} from his live colour-set file. A name matching
    nothing, or more than one card, REFUSES the run."""
    cards = _load_json(colour_path, "a colour-set file")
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
            raise SeedError(
                f"no colour set or group is named {name!r} in {colour_path} — "
                "check the live file rather than guessing an id")
        if len(hits) > 1:
            raise SeedError(f"{len(hits)} colour cards are named {name!r} — "
                            "refusing to guess which one a season meant")
        out[name] = hits[0]
    return out


def check_modes(modes_path: Path) -> list[str]:
    """The resting modes this seed names that his library does not have —
    a WARNING, not a refusal: the overlay simply does nothing for a mode
    that is not there, and he may rename one later."""
    data = _load_json(modes_path, "a house-mode library")
    have = {str(m.get("name", "")).strip().lower()
            for m in (data.get("modes") or []) if isinstance(m, dict)}
    return [m for m in RESTING_MODES if m.lower() not in have]


def build(ids: dict[str, str], *, dates_on: bool) -> dict:
    """The library this seed would write, from scratch."""
    from spectra.models.season import Season, SeasonLibrary
    seasons = []
    for name, card, windows, notes in SEASONS:
        overlay = {"color_sets": [{"card_id": ids[card], "weight": 1.0}],
                   "mix": "replace"}
        seasons.append(Season(
            name=name, notes=notes, auto=bool(windows), windows=windows,
            modes={m: dict(overlay) for m in RESTING_MODES}))
    return SeasonLibrary(seasons=seasons, auto_enabled=dates_on).model_dump()


def plan(seasons_path: Path, colour_path: Path, *, dates_on: Optional[bool],
         overwrite: bool) -> tuple[Optional[dict], list[str], list[str], bool]:
    """(the library to write or None, added, kept, what `auto_enabled` is or
    will be) — merged by NAME onto whatever is already there, so re-running
    never undoes his own edit.

    `dates_on` is tri-state: True/False is an explicit --dates-on/--dates-off
    (his own toggle, typed at deploy, which always wins); None is "no
    opinion" — a fresh seed still ships ON (his default), but a re-run over
    an EXISTING file leaves `auto_enabled` exactly as it already is, rather
    than the seed deciding it."""
    from spectra.models.season import Season, SeasonLibrary
    ids = card_ids(colour_path, sorted({card for _n, card, _w, _o in SEASONS}))
    fresh_dates_on = True if dates_on is None else dates_on
    fresh = build(ids, dates_on=fresh_dates_on)
    if not seasons_path.exists():
        return fresh, [s["name"] for s in fresh["seasons"]], [], fresh_dates_on
    try:
        existing = SeasonLibrary(**_load_json(seasons_path, "a season library"))
    except SeedError:
        raise
    except Exception as exc:                             # noqa: BLE001
        raise SeedError(f"{seasons_path} did not validate: {exc}") from exc

    out: list[Season] = list(existing.seasons)
    at = {s.name.strip().lower(): i for i, s in enumerate(out)}
    added: list[str] = []
    kept: list[str] = []
    for raw in fresh["seasons"]:
        low = raw["name"].strip().lower()
        i = at.get(low)
        if i is None:
            out.append(Season(**raw))
            at[low] = len(out) - 1
            added.append(raw["name"])
        elif overwrite:
            # KEEP ITS IDENTITY: a season that is ON is referenced by id in
            # house_state.json, so replacing its content must not give it a
            # new one and silently take the house out of its season.
            out[i] = Season(**{**raw, "id": out[i].id,
                               "created_ms": out[i].created_ms})
            added.append(f"{raw['name']} (overwritten)")
        else:
            kept.append(raw["name"])
    resolved_dates_on = existing.auto_enabled if dates_on is None else dates_on
    lib = SeasonLibrary(schema_version=existing.schema_version, seasons=out,
                        auto_enabled=resolved_dates_on)
    if not added and lib.auto_enabled == existing.auto_enabled:
        return None, added, kept, lib.auto_enabled
    return lib.model_dump(), added, kept, lib.auto_enabled


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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
    sys.path.insert(0, str(REPO))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--root", type=Path, default=REPO,
                    help="the checkout whose storage/ is seeded (default: this one)")
    dates_group = ap.add_mutually_exclusive_group()
    dates_group.add_argument(
        "--dates-off", action="store_true",
        help="turn the date clock OFF — on a fresh seed, instead of his "
             "default ON; over an existing file, force it off (default: "
             "no opinion — an existing file's value is left exactly as it "
             "is)")
    dates_group.add_argument(
        "--dates-on", action="store_true",
        help="turn the date clock ON explicitly — a fresh seed already "
             "defaults to this; over an existing file, force it back on")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace a season of the same name (default: keep his)")
    args = ap.parse_args(argv)
    dates_on: Optional[bool] = (False if args.dates_off
                               else True if args.dates_on else None)
    seasons_path = args.root / "storage" / "spectra" / "seasons.json"
    colour_path = args.root / "storage" / "color_sets.json"
    modes_path = args.root / "storage" / "spectra" / "house_modes.json"
    fresh_seed = not seasons_path.exists()
    try:
        lib, added, kept, dates_on_result = plan(
            seasons_path, colour_path, dates_on=dates_on,
            overwrite=args.overwrite)
        missing_modes = check_modes(modes_path) if modes_path.exists() else []
    except SeedError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for name in kept:
        print(f"kept his own: {name} (pass --overwrite to replace it)")
    for name in added:
        print(f"season: {name}")
    for name in missing_modes:
        print(f"warning: no house mode is named {name!r}, so every season's "
              f"overlay on it does nothing")
    if dates_on is None and not fresh_seed:
        print(f"the date clock is left as it is "
              f"({'ON' if dates_on_result else 'OFF'})")
    else:
        print(f"the date clock will be {'ON' if dates_on_result else 'OFF'}")
    if lib is None:
        print("nothing to do — every season is already seeded")
        return 0
    text = json.dumps(lib, indent=2)
    if not args.apply:
        print(f"\nwould write {seasons_path} "
              f"({len(lib['seasons'])} seasons, {len(text)} bytes)")
        print("dry run — nothing written (pass --apply)")
        return 0
    if seasons_path.exists():
        backups = args.root / "storage" / "spectra" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        dest = backups / ("seasons-pre-seed-"
                          + time.strftime("%Y%m%d-%H%M%S") + ".json")
        dest.write_text(seasons_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"backup: {dest}")
    _write_atomic(seasons_path, text)
    if json.loads(seasons_path.read_text(encoding="utf-8")) != lib:
        print("WROTE, BUT THE RE-READ DIFFERS — check the file")
        return 2
    print(f"written: {seasons_path}")
    print("His own modes were NOT touched: a season overlays a copy, so "
          "taking one off restores his look exactly.")
    if dates_on_result:
        print("The date clock is on, so the house enters whichever season "
              "today falls in on the next tick.")
    print("NEXT: scripts/restore_house_resting_colours.py puts his own "
          "resting colours back underneath these seasons.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
