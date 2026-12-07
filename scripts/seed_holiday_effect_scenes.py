#!/usr/bin/env python3
"""Holiday effect scenes — "Holiday Twinkle" and "Holiday Chase" (holiday-
effects-plan, Phase 2+3: /home/javi/fleet-spotfx/data/holiday-effects-plan/
report.md §6). His tuned defaults, approved live 2026-12-06 ("Tune now",
"Chase", "Done", "Do whatever I just saw while tuning"): `twinkle` then
`retro_chase` on the `holiday-strip` virtual, clump_size 3 / gap_size 6,
every other param left at its shipped default, under the active colour
set's own background field — NO background_brightness override on the new
entry: his colour sets stay untouched, and the glow he asked about stays
exactly what he saw while tuning (nothing).

THIS IS HIS DATA. It writes exactly two files:

  storage/spectra/scenes.json       + 2 scenes ("Holiday Twinkle", "Holiday Chase")
  storage/spectra/house_modes.json  + the two scenes added to every house
                                       mode whose scene pool already names
                                       "House Fish" — the rotation he saw
                                       while tuning

THE SHAPE is copied VERBATIM off his LIVE "House Fish" scene, never
hardcoded: the category Matrix (`fish`) entry, the category Strips
(`melt`) entry — the dense strips stay on melt, which is what he saw while
tuning — and the virtual `single-color-effect` (`gradient`) entry. Reading
these off his live scene (rather than re-typing seed_house_lighting.py's
own stale defaults) is deliberate: House Fish is HIS OWN SAVED SCENE now
(5 fish, size 6, speed 0.16 — see .claude/skills/house-scenes), and a
hardcoded copy would silently diverge from what he actually tuned. Each
new scene then adds exactly ONE more entry: the `holiday-strip` virtual on
`twinkle` (Holiday Twinkle) or `retro_chase` (Holiday Chase), params
{clump_size: 3, gap_size: 6} only — no sequencer entry, no flare kinds, no
responses, so the music engine can never draw either scene
(selection_kernel.build_scene_candidates needs a sequencer entry, which
this never writes).

Modelled on scripts/seed_house_lighting.py's discipline: every pre-existing
entry is serialized before and after and compared byte for byte, each
changing file is backed up to storage/spectra/backups/ before being
replaced, the WHOLE-FILE diff is printed, ids are uuid5 (deterministic, a
re-run finds what it wrote), dry run by default (--apply writes), and an
entry he has edited since it was seeded is left alone (reported, not
overwritten) unless --overwrite. Adding the two scenes to a mode's scene
pool is additive and idempotent on its own terms: a mode that already
carries a pick for one of them is left alone, regardless of --overwrite.

NOTHING HERE TOUCHES storage/color_sets.json, config/effect_params.json or
any live device — those are already shipped (the effects: PR #569; their
defaults: his live tuning session, 2026-12-06) and are not this script's to
change.
"""
from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

NS = uuid.UUID("f3a9c1d0-6e21-5a9e-9d4a-2b1c7e0f8a33")

HOUSE_FISH = "House Fish"
SCENE_TWINKLE = "Holiday Twinkle"
SCENE_CHASE = "Holiday Chase"
HOLIDAY_STRIP = "holiday-strip"

#: his tuned defaults, approved live 2026-12-06 — every other param stays
#: at its shipped default (config/effect_params.json), and the entry
#: carries no background_brightness override at all.
HOLIDAY_PARAMS = {"clump_size": 3.0, "gap_size": 6.0}


def _sid(*parts: str) -> str:
    return str(uuid.uuid5(NS, ":".join(parts)))


class SeedError(RuntimeError):
    pass


# ── content ────────────────────────────────────────────────────────────────

def _by_name(store: dict, name: str) -> dict:
    hits = [v for v in store.values() if isinstance(v, dict)
            and (v.get("name") or "").strip().lower() == name.lower()]
    if len(hits) != 1:
        raise SeedError(f"expected exactly one scene named {name!r}, found {len(hits)}")
    return hits[0]


def _house_fish_devices(scenes: dict) -> tuple[dict, dict, dict]:
    """(Matrix/fish, Strips/melt, single-color-effect/gradient), each a
    verbatim deep copy of the live "House Fish" scene's own device dict."""
    fish = _by_name(scenes, HOUSE_FISH)
    devices = fish.get("devices") or []

    def _find(target_kind: str, target: str, effect_type: str) -> dict:
        hits = [d for d in devices if d.get("target_kind") == target_kind
                and d.get("target") == target and d.get("effect_type") == effect_type]
        if len(hits) != 1:
            raise SeedError(f"{HOUSE_FISH}: expected exactly one {target_kind} "
                            f"{target!r}/{effect_type!r} device entry, found {len(hits)}")
        return copy.deepcopy(hits[0])

    matrix = _find("category", "Matrix", "fish")
    strips = _find("category", "Strips", "melt")
    single = _find("virtual", "single-color-effect", "gradient")
    return matrix, strips, single


def _holiday_entry(effect_type: str) -> dict:
    return {"target_kind": "virtual", "target": HOLIDAY_STRIP,
            "effect_type": effect_type, "params": dict(HOLIDAY_PARAMS),
            "color": {"mode": "set"}}


def _check_params(scene: dict) -> None:
    """Every param must be a real key of the vendored effect's own schema —
    effect schemas allow extra keys, so a typo would otherwise land as an
    inert, unread key."""
    from fx import device_model
    for dev in scene["devices"]:
        cls = device_model._effect_class(dev["effect_type"])
        if cls is None:
            raise SeedError(f"{scene['name']}: no effect {dev['effect_type']!r}")
        keys = {str(getattr(k, "schema", k)) for k in cls.schema().schema}
        unknown = sorted(set(dev["params"]) - keys)
        if unknown:
            raise SeedError(f"{scene['name']}: {dev['effect_type']} has no param(s) {unknown}")


def scene_entries(scenes: dict) -> dict[str, dict]:
    """id -> canonical SceneV2 dict for the two holiday scenes, each shaped
    exactly like his live "House Fish" (see module docstring)."""
    from spectra.models.scene import SceneV2
    matrix, strips, single = _house_fish_devices(scenes)
    fish = _by_name(scenes, HOUSE_FISH)
    labels = list(fish.get("labels") or ["house"])
    accept_all_sets = fish.get("accept_all_sets", True)
    out: dict[str, dict] = {}
    for name, effect_type in ((SCENE_TWINKLE, "twinkle"), (SCENE_CHASE, "retro_chase")):
        raw = {
            "id": _sid("scene", name), "name": name, "labels": labels,
            "accept_all_sets": accept_all_sets,
            "devices": [copy.deepcopy(matrix), copy.deepcopy(strips),
                        copy.deepcopy(single), _holiday_entry(effect_type)],
        }
        for i, dev in enumerate(raw["devices"]):
            dev["id"] = _sid("scene-device", name, str(i))
        _check_params(raw)
        out[raw["id"]] = json.loads(SceneV2(**raw).model_dump_json())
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


def _plan_pools(path: Path, fish_id: str, new_scene_ids: dict[str, str],
                 skip_modes: frozenset[str] = frozenset()) -> FilePlan:
    """Add both new scenes to every house mode whose scene pool already
    names "House Fish" — the rotation he saw while tuning — except any mode
    named in skip_modes, left alone entirely. Idempotent: a mode that
    already carries a pick for one of them keeps it; nothing else about
    that mode, or any mode not naming House Fish, changes."""
    from spectra.models.house_mode import HouseLibrary, ScenePick, now_ms
    before = _read(path)
    if before is None:
        raise SeedError(f"{path} must exist")
    before_lib = HouseLibrary(**json.loads(before))
    before_by_id = {m.id: m for m in before_lib.modes}

    unknown = skip_modes - {m.name for m in before_lib.modes}
    if unknown:
        raise SeedError(f"--skip-mode names no such house mode: {sorted(unknown)}")

    lib = HouseLibrary(**json.loads(before))
    touched: list[str] = []
    for m in lib.modes:
        if m.name in skip_modes:
            continue
        if not any(p.scene_id == fish_id for p in m.scenes):
            continue
        present = {p.scene_id for p in m.scenes}
        missing = [sid for sid in new_scene_ids.values() if sid not in present]
        if not missing:
            continue
        for sid in missing:
            m.scenes.append(ScenePick(scene_id=sid, weight=1.0))
        m.updated_ms = now_ms()
        touched.append(m.name)

    after = json.dumps(lib.model_dump(), indent=2)
    if not touched:
        after = before

    after_lib = HouseLibrary(**json.loads(after))
    for m in after_lib.modes:
        if m.name in touched:
            continue
        b = before_by_id.get(m.id)
        if b is None or b.model_dump(exclude={"updated_ms"}) != m.model_dump(exclude={"updated_ms"}):
            raise SeedError(f"{path}: pre-existing mode {m.name!r} would change — aborting")
    return FilePlan(path, before, after, [], touched, [])


def plan(root: Path, *, overwrite: bool = False,
         skip_modes: frozenset[str] = frozenset()) -> list[FilePlan]:
    scenes_path = root / "storage" / "spectra" / "scenes.json"
    modes_path = root / "storage" / "spectra" / "house_modes.json"

    scenes_raw = _read(scenes_path)
    if scenes_raw is None:
        raise SeedError(f"{scenes_path} must exist")
    scenes = json.loads(scenes_raw)

    new_scenes = scene_entries(scenes)
    scenes_after, s_add, s_upd, s_kept = _upsert(scenes, new_scenes, overwrite, "scene")
    _assert_untouched(scenes, scenes_after, set(new_scenes) if overwrite else set(s_add), "scenes.json")

    if scenes_raw is not None and json.dumps(json.loads(scenes_raw), indent=2) != scenes_raw:
        raise SeedError(f"{scenes_path} is not in the store's own JSON layout — a rewrite "
                        "would reformat entries this script never touches; refusing")

    fish = _by_name(scenes, HOUSE_FISH)
    new_scene_ids = {v["name"]: k for k, v in new_scenes.items()}
    pools_plan = _plan_pools(modes_path, fish["id"], new_scene_ids, skip_modes)

    return [
        FilePlan(scenes_path, scenes_raw, json.dumps(scenes_after, indent=2), s_add, s_upd, s_kept),
        pools_plan,
    ]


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
    """Back every changing file up, then write them. Re-reads each file just
    before writing and refuses if it changed since the plan was made."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir.mkdir(parents=True, exist_ok=True)
    backups = []
    for p in plans:
        if not p.changed:
            continue
        if _read(p.path) != p.before:
            raise SeedError(f"{p.path} changed while planning — run again")
        if p.before is not None:
            dest = backup_dir / f"{p.path.stem}-pre-holiday-scenes-{stamp}.json"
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
                    help="replace a seeded scene he has edited since (default: keep his)")
    ap.add_argument("--skip-mode", dest="skip_modes", action="append", default=[],
                    metavar="NAME", help="exclude this house mode from the pool-addition "
                    "step only (repeatable; the two scenes are still seeded into "
                    "scenes.json either way)")
    ap.add_argument("--root", type=Path, default=REPO,
                    help="the checkout whose storage/ is seeded (default: this one)")
    args = ap.parse_args(argv)
    try:
        plans = plan(args.root, overwrite=args.overwrite,
                     skip_modes=frozenset(args.skip_modes))
    except SeedError as exc:
        print(f"REFUSED: {exc}")
        return 2
    for p in plans:
        print(f"== {p.path}")
        print(f"   added: {p.added or '-'}   updated: {p.updated or '-'}   "
              f"kept (edited since seeding): {p.kept or '-'}")
        if p.changed:
            print(p.diff())
        else:
            print("   no change")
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
    print("written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
