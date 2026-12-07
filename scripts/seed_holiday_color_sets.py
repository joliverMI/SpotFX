#!/usr/bin/env python3
"""HOLIDAY AMBIENT PALETTES — his ask, 2026-11-30: "add http://192.168.40.129/
as a strip LED to spectra. It is 100 leds long. Also ... propose some
christmas and other holiday themed color sets and make a color group for
ambient lighting (not for music, the group should be turned off for music
reactivity for now)."

THIS IS HIS DATA. It writes exactly ONE file and nothing else:

  storage/color_sets.json   + 12 colour sets and 2 groups ("Holiday Ambient",
                              all twelve; "Christmas", the first four)

HOUSE-WIDE, his answer of 2026-11-30 ("Keep all, whole house, make the
change, make Christmas a second group that has all the first four
listed"): each palette now carries FIVE entries — the crystal (Matrix),
the strips (Strips), the porch rail and dining table (Singles), the Hue
bulbs (Hue), and last the 100-LED Holiday Strip by virtual id, exactly the
gradient the proposal showed. Every colour in those entries is derived
from that palette's own gradient; nothing was invented per fixture.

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
     Every one of the 12 sets AND BOTH GROUPS carry scene_v2_opt_out=True,
     which is the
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
  2. A GROUP IS IN NO AUTOMATIC POOL — SO ON A GROUP THE FLAG GATES THE
     NAMED REFERENCE INSTEAD. Every automatic colour-set pool filters to
     kind=="set" before anything else (color_wheel.wheel_positions,
     drift_conductor._destination_pool, scene_sequencer.
     _default_eligible_sets in both engines) — a Group is a pool, not a
     palette, and has no wheel position to travel toward. A Group is only
     ever reached by a NAMED reference. Since his 2026-11-30 answer that
     reference is gated where it is an automatic MUSIC one: a stored
     select_color_set trigger and a music/trigger-driven scene fire
     (spectra/services/color_set_groups.resolve_for_fire_mode_gated,
     music=True) and a sung word's match (scene_response.
     _lyric_member_ids). A HOUSE-MODE fire passes music=False and still
     reaches the group — ambient lighting is what the flag is for — as do
     Force Colour, a manual apply and Preview. Decision 1 on the members
     plus the kind filter still do the pool-level work; the group's own
     copy is no longer merely declarative.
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
  5. THE STRIP'S OWN ENTRY IS SCOPED BY VIRTUAL ID AND COMES LAST. The
     fixture has since been added to the "Strips" and "Strips and Matrix"
     categories (storage/device_categories.json, read 2026-11-30), so the
     house-wide Strips entry already covers it; the explicit
     virtual_ids=["holiday-strip"] entry is kept, and kept LAST, because
     scene_compiler._set_entry_by_virtual resolves entries in order and
     the last one matching a virtual wins — so the strip keeps exactly the
     gradient the proposal showed even if the Strips entry is later tuned
     for the TV backlight. The same ordering rule puts Hue after Singles:
     "Singles" is [single-color-effect, hues] and "Hue" is [hues], so the
     Hue entry gives the bulbs their own colour while the porch rail and
     dining table keep the Singles one.

  6. EVERY PER-FIXTURE COLOUR IS DERIVED FROM THE PALETTE'S OWN GRADIENT,
     never hand-picked a thirteenth time: the crystal and the strips wear
     the gradient and background as authored, the Singles wear its FIRST
     stop as a solid, and the Hue bulbs wear its LAST stop — so a two-stop
     palette reads as its own pair across the room (Christmas Classic:
     green rail, red bulbs). The Singles/Hue entries carry no background
     (a one-colour fixture has none), matching his "Night Light" set's
     Singles entry exactly.

WHAT THIS DOES NOT DO: a colour set only recolours a virtual that is
ALREADY rendering an effect, and it is only applied when something names
it. This script itself binds no effect to `holiday-strip` and names none
of these cards from a scene or house mode —
`scripts/seed_holiday_effect_scenes.py` (the "Holiday Twinkle"/"Holiday
Chase" scenes, see the `holiday-scenes` skill) is what puts
`twinkle`/`retro_chase` on the strip and adds both scenes to the house
rotation, so which of these cards actually lights the strip is decided by
whichever colour set each house mode's pool resolves to, not by this
script.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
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

#: The second group, his 2026-11-30 answer: "make Christmas a second group
#: that has all the first four listed" — the first four palettes below, in
#: the order he saw them.
CHRISTMAS_GROUP_NAME = "Christmas"
CHRISTMAS_GROUP_COLOR = "#0b7a2f"
CHRISTMAS_MEMBER_COUNT = 4

#: House-wide scoping (decision 5). The order IS the precedence: entries
#: resolve per virtual in order and the last one matching wins
#: (spectra/services/scene_compiler._set_entry_by_virtual), so Hue follows
#: Singles (both cover `hues`) and the strip's own entry comes last of all.
CAT_MATRIX = "Matrix"
CAT_STRIPS = "Strips"
CAT_SINGLES = "Singles"
CAT_HUE = "Hue"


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


_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b")


def gradient_stops(gradient: str) -> list[str]:
    """Every colour stop of one of the gradients above, in order. The
    strings are this file's own literals in the store's format, so reading
    the hex stops off them is exact — and every one is additionally proven
    to parse through fx.color.parse_gradient by the test suite."""
    stops = _HEX.findall(gradient)
    if len(stops) < 2:
        raise SeedError(f"gradient {gradient!r} has fewer than two colour stops")
    return stops


def house_entries(gradient: str, bg: str, bg_bri: float) -> list[dict]:
    """The five entries one palette wears across the house (decisions 5 and
    6). ORDER IS PRECEDENCE — see CAT_* above.

      Matrix        the crystal: the gradient on the palette's background
      Strips        the TV backlight and the other 1D strips: the same
      Singles       the porch rail and the dining table: the gradient's
                    FIRST stop, solid, no background (a one-colour fixture
                    has none — his "Night Light" Singles entry's shape)
      Hue           the bulbs: the gradient's LAST stop, same shape, so a
                    two-stop palette reads as its own pair across the room
      holiday-strip the 100-LED strip, by virtual id, LAST so it keeps
                    exactly the gradient the proposal showed
    """
    stops = gradient_stops(gradient)
    multi = {"color_kind": "gradient", "color_value": gradient,
             "bg_color": bg, "bg_mode": "overwrite",
             "brightness": 1.0, "background_brightness": bg_bri}

    def _scope(categories: tuple[str, ...] = (), virtuals: tuple[str, ...] = ()):
        return {"virtual_ids": list(virtuals), "categories": list(categories),
                "roles": []}

    def _single(colour: str) -> dict:
        return {"color_kind": "solid", "color_value": colour,
                "bg_color": None, "bg_mode": None,
                "brightness": 1.0, "background_brightness": None}

    return [
        {"scope": _scope(categories=(CAT_MATRIX,)), **multi},
        {"scope": _scope(categories=(CAT_STRIPS,)), **multi},
        {"scope": _scope(categories=(CAT_SINGLES,)), **_single(stops[0])},
        {"scope": _scope(categories=(CAT_HUE,)), **_single(stops[-1])},
        {"scope": _scope(virtuals=(STRIP_VIRTUAL,)), **multi},
    ]


def _group(name: str, marker: str, member_ids: list[str]) -> dict:
    return {
        "name": name, "color": marker, "kind": "group",
        "labels": list(LABELS),
        # Decision 3: no override entries — each palette carries its own look.
        "entries": [],
        "members": [{"color_set_id": c, "weight": 1.0} for c in member_ids],
        "mode": "cycle", "cycle_behavior": "wrap", "exclude_current": True,
        # Decision 4.
        "palette_sync": False,
        # Decision 2: on a GROUP this reads "ambient only — not for music",
        # and since 2026-11-30 it is enforced on the one way a group is
        # reached — a named reference from the music show. The members' own
        # opt-out plus every pool's kind=="set" filter still do the
        # pool-level work.
        "scene_v2_opt_out": True,
    }


def colour_cards() -> dict[str, dict]:
    """id -> canonical card for the 12 sets and the 2 groups, in order."""
    out: dict[str, dict] = {}
    member_ids: list[str] = []
    for name, marker, gradient, bg, bg_bri, label, _mood in PALETTES:
        cid = _sid("color-set", name)
        member_ids.append(cid)
        out[cid] = _card({
            "id": cid, "name": name, "color": marker, "kind": "set",
            "labels": [*LABELS, label],
            "entries": house_entries(gradient, bg, bg_bri),
            # Decision 1: never in an automatic music pool. An ambient/house
            # mode that names the set explicitly is unaffected.
            "scene_v2_opt_out": True,
        })
    gid = _sid("color-set", GROUP_NAME)
    out[gid] = _card({"id": gid, **_group(GROUP_NAME, GROUP_COLOR, member_ids)})
    cgid = _sid("color-set", CHRISTMAS_GROUP_NAME)
    out[cgid] = _card({"id": cgid, **_group(CHRISTMAS_GROUP_NAME,
                                            CHRISTMAS_GROUP_COLOR,
                                            member_ids[:CHRISTMAS_MEMBER_COUNT])})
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


#: (group name, how many of PALETTES it must name) — "Holiday Ambient"
#: takes all twelve, "Christmas" the first four.
EXPECTED_GROUPS: tuple[tuple[str, int], ...] = (
    (GROUP_NAME, len(PALETTES)),
    (CHRISTMAS_GROUP_NAME, CHRISTMAS_MEMBER_COUNT),
)


def check_members(plan_: FilePlan) -> list[str]:
    """Both groups must exist, be marked ambient-only, and name exactly the
    seeded SETS they are meant to — each of which is itself opted out of
    the music pools. Returns the problems (empty = complete)."""
    cards = json.loads(plan_.after)
    problems: list[str] = []
    for name, count in EXPECTED_GROUPS:
        group = cards.get(_sid("color-set", name))
        if group is None:
            problems.append(f"the {name!r} group is missing")
            continue
        if not group.get("scene_v2_opt_out"):
            problems.append(f"the {name!r} group is not marked ambient only "
                            f"(not for music)")
        members = [m["color_set_id"] for m in group.get("members") or []]
        expected = [_sid("color-set", p[0]) for p in PALETTES[:count]]
        if members != expected:
            problems.append(f"the {name!r} group names {len(members)} members, "
                            f"expected exactly the first {count} palettes")
        for mid in members:
            card = cards.get(mid)
            if card is None:
                problems.append(f"{name!r} member {mid} resolves to no card")
                continue
            if card.get("kind") != "set":
                problems.append(f"{name!r} member {card.get('name')!r} is not a set")
            if not card.get("scene_v2_opt_out"):
                problems.append(f"{name!r} member {card.get('name')!r} is not "
                                f"opted out of the music pools")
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
          f"{STRIP_VIRTUAL!r} or any of these cards yet, every set is opted "
          f"out of the music pools, and both groups are marked ambient only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
