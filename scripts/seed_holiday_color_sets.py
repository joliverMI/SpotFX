#!/usr/bin/env python3
"""HOLIDAY AMBIENT PALETTES — his ask, 2026-11-30: "add http://192.168.40.129/
as a strip LED to spectra. It is 100 leds long. Also ... propose some
christmas and other holiday themed color sets and make a color group for
ambient lighting (not for music, the group should be turned off for music
reactivity for now)."

THIS IS HIS DATA. It writes exactly ONE file and nothing else:

  storage/color_sets.json   + 12 colour sets and 1 group ("Holiday Ambient")

The fixture itself is NOT seeded here: "Holiday Strip" (the WLED at
192.168.40.129, 100 LEDs, pixels 0-99, DDP) was added through SPECTRA's own
supported create path (POST /api/devices -> spectra/services/device_console.
create_device), which wrote it into the running room and into
storage/spectra/fx-live/config.json in one call. Nothing here touches that
file, any scene, any house mode, or any device category.

Every pre-existing entry is serialized before and after and compared byte
for byte — any difference aborts before the write (scripts/
seed_house_lighting.py's rule, which this script follows throughout). The
file is backed up to storage/spectra/backups/ first and the WHOLE-FILE diff
is printed. Dry run by default; --apply writes.

IDS ARE DETERMINISTIC (uuid5) so a re-run finds what it wrote. AN ENTRY HE
HAS EDITED SINCE IT WAS SEEDED IS LEFT ALONE (reported, not overwritten)
unless --overwrite is passed — a starting point must never clobber his
tuning.

FIVE DECISIONS THE DATA ENCODES, each found reading the live code and his
own live data (storage/color_sets.json, read 2026-11-30: 54 sets, 8 groups):

  1. "NOT FOR MUSIC" IS `scene_v2_opt_out`, THE SWITCH THAT ALREADY EXISTS.
     Every one of the 12 sets carries scene_v2_opt_out=True, which is the
     one established "keep this out of the automatic music pools" flag:
     SceneV2.accepts_color_set (spectra/models/scene.py, models/scene_v2.py),
     scene_response._default_eligible_sets (the flare colour-jump pool),
     drift_conductor._destination_pool (the colour journey) and both
     sequencers' eligible-set pools all drop an opted-out set, in SPECTRA
     and in the legacy engine alike. It is the same switch his own house
     sets use (the Calm members and "Night Light" are all opted out) and
     the same one the Colour Sets filter shows as "🚫 opted out". A house
     or ambient mode NAMES its sets explicitly, which the opt-out
     deliberately does not affect (drift_conductor's house branch), so
     ambient lighting keeps working. No new flag was invented for this.
  2. THE GROUP IS NEVER AUTO-PICKED BY EITHER ENGINE ANYWAY. Every
     automatic colour-set pool filters to kind=="set" before anything else
     (color_wheel.wheel_positions, drift_conductor._destination_pool,
     scene_sequencer._default_eligible_sets in both engines) — a Group is
     a pool, not a palette, and has no wheel position to travel toward. A
     Group is only ever reached by an explicit author choice (a
     select_color_set action, a FireSceneAction's color_set_id, a house
     mode's pick, POST /room-color/apply). The group's own
     scene_v2_opt_out=True below is therefore DECLARATIVE: it records his
     instruction and is honoured anywhere a card's opt-out is consulted,
     but nothing today reads a GROUP's copy of it. The enforcement that
     actually keeps these palettes out of music shows is decision 1 on the
     members, plus the kind filter.
  3. THE GROUP CARRIES NO OVERRIDE `entries`. A group's own entries are a
     live overlay applied per virtual on top of the picked member — and
     since 2026-08-19 (his explicit ask) they also apply to a member fired
     by its OWN id, through every enclosing group. Authoring overrides here
     would silently change how each holiday set renders wherever it is
     named directly, which is exactly the shared-member trap
     seed_house_lighting.py's "Calm - Evening" exists to avoid. Each
     palette carries its whole look itself.
  4. PALETTE SYNC IS OFF. Synced groups start their pick from the member
     nearest the room's current palette hue; for a holiday rotation that
     would pick "whichever holiday is closest to the current colour"
     instead of the next holiday. His 8 existing groups are all synced
     because they are hue families; these are not.
  5. EVERY ENTRY IS SCOPED TO THE `holiday-strip` VIRTUAL BY ID, not to a
     device category. The new fixture is in no category (storage/
     device_categories.json, read 2026-11-30), and adding it to "Strips"
     would hand it to every Strips-scoped colour set and every scene's
     Strips entry — including the music shows. Scoping by virtual_ids keeps
     these palettes on the one strip they were asked for. House-wide
     holiday colour (a second entry per set scoped to Matrix/Strips/
     Singles) is a deliberate follow-up, not something to assume.

WHAT THIS DOES NOT DO, and what the strip still needs before it lights: a
colour set only recolours a virtual that is already rendering an effect.
Nothing binds an effect to `holiday-strip` yet — no scene has a device entry
for it and no house mode names it — so seeding these palettes lights nothing
by itself. Wiring the strip into an ambient scene and a house mode is his
call and a separate change.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

#: Same namespace seed_house_lighting.py uses, so "color-set:<name>" ids
#: stay stable and a re-run finds what it wrote.
NS = uuid.UUID("3c0f4f1e-6c1a-5d4e-9a7b-6f0e2b1d9a55")

#: The virtual the new 100-LED strip renders onto (created with the device,
#: id == device id). Every entry below is scoped to exactly this one.
STRIP_VIRTUAL = "holiday-strip"

GROUP_NAME = "Holiday Ambient"
GROUP_COLOR = "#c2300f"
LABELS = ("holiday", "ambient")


class SeedError(RuntimeError):
    pass


def _sid(*parts: str) -> str:
    return str(uuid.uuid5(NS, ":".join(parts)))


# ── the palettes ───────────────────────────────────────────────────────────
#
# (name, marker colour, foreground gradient, background, bg brightness,
#  extra label, mood). The gradient strings are the store's own format and
#  every one of them parses through fx.color.parse_gradient. `brightness`
#  is left at 1.0 and the background brightness carries the dimming, the
#  same shape his "Night Light" set uses — a WLED's master brightness is
#  Home Assistant's and Spectra never writes it.

PALETTES: tuple[tuple[str, str, str, str, float, str, str], ...] = (
    ("Christmas Classic", "#0b7a2f",
     "linear-gradient(90deg, #0b7a2f 0.00%,#d10f1f 100.00%)",
     "#03140a", 0.35, "christmas",
     "Tree green running into ribbon red — the traditional pairing, crisp and saturated."),
    ("Christmas Warm", "#ffb24a",
     "linear-gradient(90deg, #ffb24a 0.00%,#e05a1e 55.00%,#c2300f 100.00%)",
     "#1a0a02", 0.30, "christmas",
     "Old incandescent bulbs and firelight — amber into deep red, low and cosy."),
    ("Candy Cane", "#d10f1f",
     "linear-gradient(90deg, #d10f1f 0.00%,#d10f1f 25.00%,#ffffff 25.00%,"
     "#ffffff 50.00%,#d10f1f 50.00%,#d10f1f 75.00%,#ffffff 75.00%,#ffffff 100.00%)",
     "#140000", 0.20, "christmas",
     "Hard-edged peppermint stripes — four bands of red and white, playful and graphic."),
    ("Winter Frost", "#9fe8ff",
     "linear-gradient(90deg, #9fe8ff 0.00%,#ffffff 50.00%,#5ec8f0 100.00%)",
     "#041726", 0.30, "winter",
     "Snow-light and frost — pale blue through white, cool and completely still."),
    ("Hanukkah", "#0b4ecf",
     "linear-gradient(90deg, #0b4ecf 0.00%,#7fb2ff 55.00%,#e8f3ff 100.00%)",
     "#020a1c", 0.30, "hanukkah",
     "Candle blue lifting into silver-white — calm, bright, unmistakably blue and silver."),
    ("New Year's Eve", "#ffd24a",
     "linear-gradient(90deg, #ffd24a 0.00%,#fff6d0 50.00%,#c89a1e 100.00%)",
     "#0a0800", 0.18, "new-year",
     "Champagne gold on near-black — celebratory without going anywhere near red or green."),
    ("Valentine's", "#ff2d6f",
     "linear-gradient(90deg, #ff2d6f 0.00%,#ffb3c8 100.00%)",
     "#1a0310", 0.30, "valentines",
     "Rose red softening into blush — warm, close, and the only pink palette here."),
    ("St. Patrick's", "#0bbf4a",
     "linear-gradient(90deg, #0bbf4a 0.00%,#9ae84a 60.00%,#ffd24a 100.00%)",
     "#02140a", 0.28, "st-patricks",
     "Clover green with a gold edge — brighter and yellower than the Christmas green."),
    ("Easter Pastels", "#d8b4ff",
     "linear-gradient(90deg, #d8b4ff 0.00%,#a8f0c8 50.00%,#fff3a8 100.00%)",
     "#120d1a", 0.25, "easter",
     "Spring pastels — lilac, mint and butter yellow, light and airy."),
    ("Independence Day", "#e01b2e",
     "linear-gradient(90deg, #e01b2e 0.00%,#ffffff 50.00%,#1b47e0 100.00%)",
     "#030312", 0.25, "july-4",
     "Flag colours at full strength — red, white and blue in three clear thirds."),
    ("Halloween", "#ff6a00",
     "linear-gradient(90deg, #ff6a00 0.00%,#b33a00 45.00%,#7a1fd1 100.00%)",
     "#0d0205", 0.22, "halloween",
     "Pumpkin orange cut with witch violet — warm at one end, uneasy at the other."),
    ("Thanksgiving Harvest", "#c2410c",
     "linear-gradient(90deg, #ffae2b 0.00%,#c2410c 55.00%,#7a1708 100.00%)",
     "#140600", 0.25, "thanksgiving",
     "Harvest amber through rust into oxblood — autumn, warm and low."),
)


def _card(raw: dict) -> dict:
    """Validate through SpotFX's own ColorSetCard and return the canonical
    dict color_set_store.save() would write."""
    from models.color_set import ColorSetCard
    return json.loads(ColorSetCard(**raw).model_dump_json())


def colour_cards() -> dict[str, dict]:
    """id -> canonical card for the 12 sets and the group, in order."""
    out: dict[str, dict] = {}
    member_ids: list[str] = []
    for name, marker, gradient, bg, bg_bri, label, _mood in PALETTES:
        cid = _sid("color-set", name)
        member_ids.append(cid)
        out[cid] = _card({
            "id": cid, "name": name, "color": marker, "kind": "set",
            "labels": [*LABELS, label],
            "entries": [{
                "scope": {"virtual_ids": [STRIP_VIRTUAL], "categories": [], "roles": []},
                "color_kind": "gradient", "color_value": gradient,
                "bg_color": bg, "bg_mode": "overwrite",
                "brightness": 1.0, "background_brightness": bg_bri,
            }],
            # Decision 1: never in an automatic music pool. An ambient/house
            # mode that names the set explicitly is unaffected.
            "scene_v2_opt_out": True,
        })
    gid = _sid("color-set", GROUP_NAME)
    out[gid] = _card({
        "id": gid, "name": GROUP_NAME, "color": GROUP_COLOR, "kind": "group",
        "labels": list(LABELS),
        # Decision 3: no override entries — each palette carries its own look.
        "entries": [],
        "members": [{"color_set_id": c, "weight": 1.0} for c in member_ids],
        "mode": "cycle", "cycle_behavior": "wrap", "exclude_current": True,
        # Decision 4.
        "palette_sync": False,
        # Decision 2: declarative on a group; the members' own opt-out plus
        # every pool's kind=="set" filter are what actually enforce it.
        "scene_v2_opt_out": True,
    })
    return out


# ── planning ───────────────────────────────────────────────────────────────

class FilePlan:
    def __init__(self, path: Path, before: Optional[str], after: str,
                 added: list[str], updated: list[str], kept: list[str]):
        self.path, self.before, self.after = path, before, after
        self.added, self.updated, self.kept = added, updated, kept

    @property
    def changed(self) -> bool:
        return self.before != self.after

    def diff(self) -> str:
        return "".join(difflib.unified_diff(
            (self.before or "").splitlines(keepends=True),
            self.after.splitlines(keepends=True),
            fromfile=f"{self.path} (before)", tofile=f"{self.path} (after)", n=2))


def _upsert(store: dict, new: dict[str, dict], overwrite: bool, label: str):
    """Add or update entries by id. One he EDITED since it was seeded (it
    exists and differs) is kept unless overwrite. Pre-existing entries are
    never touched otherwise."""
    added, updated, kept = [], [], []
    out = dict(store)
    for nid, entry in new.items():
        name = entry.get("name")
        clash = [v for k, v in store.items() if k != nid and isinstance(v, dict)
                 and (v.get("name") or "").strip().lower() == name.lower()]
        if clash:
            raise SeedError(f"a {label} called {name!r} already exists with a different "
                            f"id — refusing to make a second")
        if nid not in store:
            out[nid] = entry
            added.append(name)
        elif store[nid] == entry:
            pass
        elif overwrite:
            out[nid] = entry
            updated.append(name)
        else:
            kept.append(name)
    return out, added, updated, kept


def _assert_untouched(before: dict, after: dict, touched: set, label: str) -> None:
    for k, v in before.items():
        if k in touched:
            continue
        if json.dumps(after.get(k), indent=2) != json.dumps(v, indent=2):
            raise SeedError(f"{label}: pre-existing entry {k} would change — aborting")


def _read(path: Path) -> Optional[str]:
    return path.read_text(encoding="utf-8") if path.exists() else None


def plan(root: Path, *, overwrite: bool = False) -> list[FilePlan]:
    colors_path = root / "storage" / "color_sets.json"
    colors_raw = _read(colors_path)
    if colors_raw is None:
        raise SeedError(f"{colors_path} must exist")
    colors = json.loads(colors_raw)

    new_cards = colour_cards()
    colors_after, added, updated, kept = _upsert(colors, new_cards, overwrite, "colour set")
    _assert_untouched(colors, colors_after,
                      set(new_cards) if overwrite else set(added),
                      "color_sets.json")

    plan_ = FilePlan(colors_path, colors_raw, json.dumps(colors_after, indent=2),
                     added, updated, kept)
    if plan_.before is not None and \
            json.dumps(json.loads(plan_.before), indent=2) != plan_.before:
        raise SeedError(f"{colors_path} is not in the store's own JSON layout — a "
                        "rewrite would reformat entries this script never touches; "
                        "refusing")
    return [plan_]


def check_members(plan_: FilePlan) -> list[str]:
    """Every member id the group names must resolve to a seeded SET that is
    opted out of the music pools, and the group must name all twelve.
    Returns the problems (empty = complete)."""
    cards = json.loads(plan_.after)
    gid = _sid("color-set", GROUP_NAME)
    group = cards.get(gid)
    problems: list[str] = []
    if group is None:
        return [f"the {GROUP_NAME!r} group is missing"]
    members = [m["color_set_id"] for m in group.get("members") or []]
    if len(members) != len(PALETTES):
        problems.append(f"the group names {len(members)} members, expected {len(PALETTES)}")
    for mid in members:
        card = cards.get(mid)
        if card is None:
            problems.append(f"member {mid} resolves to no card")
            continue
        if card.get("kind") != "set":
            problems.append(f"member {card.get('name')!r} is not a set")
        if not card.get("scene_v2_opt_out"):
            problems.append(f"member {card.get('name')!r} is not opted out of the music pools")
    return problems


# ── writing ────────────────────────────────────────────────────────────────

def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def apply(plans: list[FilePlan], backup_dir: Path) -> list[Path]:
    """Back the changing file up, then write it. Re-reads it just before
    writing and refuses if it changed since the plan was made."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir.mkdir(parents=True, exist_ok=True)
    backups = []
    for p in plans:
        if not p.changed:
            continue
        if _read(p.path) != p.before:
            raise SeedError(f"{p.path} changed while planning — run again")
        if p.before is not None:
            dest = backup_dir / f"{p.path.stem}-pre-holiday-{stamp}.json"
            dest.write_text(p.before, encoding="utf-8")
            backups.append(dest)
    for p in plans:
        if p.changed:
            _write_atomic(p.path, p.after)
    return backups


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace seeded entries he has edited since (default: keep his)")
    ap.add_argument("--root", type=Path, default=REPO,
                    help="the checkout whose storage/ is seeded (default: this one)")
    args = ap.parse_args(argv)
    try:
        plans = plan(args.root, overwrite=args.overwrite)
    except SeedError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for p in plans:
        print(f"== {p.path}")
        print(f"   added: {p.added or '-'}   updated: {p.updated or '-'}   "
              f"kept (edited since seeding): {p.kept or '-'}")
        print(p.diff() if p.changed else "   no change")
    problems = check_members(plans[0])
    for prob in problems:
        print(f"MEMBERS: {prob}")
    if problems:
        return 3
    if not args.apply:
        print("dry run — nothing written (pass --apply)")
        return 0
    try:
        backups = apply(plans, args.root / "storage" / "spectra" / "backups")
    except SeedError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for b in backups:
        print(f"backup: {b}")
    print(f"written. Nothing lights up: no scene or house mode names "
          f"{STRIP_VIRTUAL!r} yet, and every set is opted out of the music pools.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
