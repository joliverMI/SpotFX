"""scripts/seed_holiday_effect_scenes.py — "Holiday Twinkle" and "Holiday
Chase", his starting content for the two new effects (holiday-effects-plan
§6 Phase 2+3), shaped exactly like his live "House Fish" scene.

  * Dry run writes nothing; --apply adds exactly the content and nothing
    else: every pre-existing entry in both files is byte-identical
    afterwards, and each changing file is backed up first.
  * Idempotent; a scene he edited after seeding is kept, not clobbered;
    a mode's scene pool already carrying one of the new scenes is left
    alone on a second run.
  * The Matrix/fish, Strips/melt and single-color-effect/gradient entries
    are copied VERBATIM off the live "House Fish" scene, never hardcoded.
  * The new holiday-strip entry carries clump_size 3 / gap_size 6 and no
    background_brightness override; no sequencer entry, no flare kinds,
    no responses.
  * Both scenes are added to every house mode whose scene pool already
    names "House Fish"; a mode that does not is untouched.
  * No colour-set file is touched.

A synthetic root shaped like his storage; never his live files.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.seed_holiday_effect_scenes as seed

HOUSE_FISH_ID = "3bf5672d-a233-5b06-9f37-01cf3f006d64"

FISH_DEVICE = {
    "id": "d1", "target_kind": "category", "target": "Matrix", "effect_type": "fish",
    "params": {"particle_count": 5, "blob_size": 6.0, "base_speed": 0.16},
    "color": {"mode": "set"},
}
MELT_DEVICE = {
    "id": "d2", "target_kind": "category", "target": "Strips", "effect_type": "melt",
    "params": {"speed": 0.08, "reactivity": 0.3, "blur": 1.0, "flip": False},
    "color": {"mode": "set"},
}
GRADIENT_DEVICE = {
    "id": "d3", "target_kind": "virtual", "target": "single-color-effect",
    "effect_type": "gradient",
    "params": {"modulate": True, "modulation_effect": "sine", "modulation_speed": 0.5,
               "speed": 2.0, "gradient_roll": 0},
    "color": {"mode": "set"},
}
HOUSE_FISH_SCENE = {
    "id": HOUSE_FISH_ID, "name": "House Fish", "labels": ["house"],
    "accept_all_sets": True,
    "devices": [FISH_DEVICE, MELT_DEVICE, GRADIENT_DEVICE],
    "flare_kinds": [], "responses": {},
}


@pytest.fixture
def root(tmp_path):
    from spectra.models.house_mode import HouseLibrary
    scenes = {HOUSE_FISH_ID: HOUSE_FISH_SCENE,
              "other": {"id": "other", "name": "House Star", "labels": ["house"],
                        "accept_all_sets": True, "devices": [], "flare_kinds": [],
                        "responses": {}}}
    # Already in the live app's own canonical (pydantic-dumped) layout, as
    # his real house_modes.json is — a seeder only ever ADDS to it.
    modes_raw = {
        "schema_version": 1,
        "modes": [
            {"id": "m-dim", "name": "Dim", "ha_aliases": [],
             "scenes": [{"scene_id": HOUSE_FISH_ID, "weight": 1.0}],
             "color_sets": [], "fixtures": [], "hue": []},
            {"id": "m-night", "name": "Night light", "ha_aliases": ["Bedtime"],
             "scenes": [{"scene_id": HOUSE_FISH_ID, "weight": 1.0}],
             "color_sets": [], "fixtures": [], "hue": []},
            {"id": "m-standard", "name": "Standard", "ha_aliases": ["Daytime"],
             "scenes": [{"scene_id": "other", "weight": 1.0}],
             "color_sets": [], "fixtures": [], "hue": []},
        ],
        "settings": {},
    }
    modes = json.loads(HouseLibrary(**modes_raw).model_dump_json())
    (tmp_path / "storage" / "spectra").mkdir(parents=True)
    (tmp_path / "storage" / "spectra" / "scenes.json").write_text(json.dumps(scenes, indent=2))
    (tmp_path / "storage" / "spectra" / "house_modes.json").write_text(json.dumps(modes, indent=2))
    return tmp_path


def _files(root: Path):
    return {p: (root / p).read_text() if (root / p).exists() else None
            for p in ("storage/spectra/scenes.json", "storage/spectra/house_modes.json")}


def test_a_dry_run_writes_nothing(root):
    before = _files(root)
    assert seed.main(["--root", str(root)]) == 0
    assert _files(root) == before


def test_apply_adds_exactly_the_content_and_nothing_else(root):
    before = _files(root)
    plans = seed.plan(root)
    # scenes.json: a pure addition, no pre-existing entry changes at all.
    scenes_plan = plans[0]
    assert not [ln for ln in scenes_plan.diff().splitlines()
                if ln.startswith("-") and not ln.startswith("---")], \
        f"{scenes_plan.path}: the whole-file diff must only add lines"
    # house_modes.json: the only removed lines are the touched modes' own
    # updated_ms (a legitimate edit, not a silent rewrite of something else).
    pool_plan = plans[1]
    removed = [ln for ln in pool_plan.diff().splitlines()
               if ln.startswith("-") and not ln.startswith("---")]
    assert removed and all("updated_ms" in ln for ln in removed), removed
    backups = seed.apply(plans, root / "storage" / "spectra" / "backups")
    after = _files(root)

    scenes_before = json.loads(before["storage/spectra/scenes.json"])
    scenes_after = json.loads(after["storage/spectra/scenes.json"])
    for k, v in scenes_before.items():
        assert json.dumps(scenes_after[k], indent=2) == json.dumps(v, indent=2), k
    added = {v["name"] for k, v in scenes_after.items() if k not in scenes_before}
    assert added == {"Holiday Twinkle", "Holiday Chase"}

    lib = json.loads(after["storage/spectra/house_modes.json"])
    by_name = {m["name"]: m for m in lib["modes"]}
    new_ids = {v["name"]: k for k, v in scenes_after.items() if k not in scenes_before}
    for mode_name in ("Dim", "Night light"):
        picked = {p["scene_id"] for p in by_name[mode_name]["scenes"]}
        assert new_ids["Holiday Twinkle"] in picked
        assert new_ids["Holiday Chase"] in picked
        assert HOUSE_FISH_ID in picked, "his House Fish pick is kept, not replaced"
    assert {p["scene_id"] for p in by_name["Standard"]["scenes"]} == {"other"}, \
        "a mode that never named House Fish is untouched"

    assert {b.name.split("-pre-")[0] for b in backups} == {"scenes", "house_modes"}
    for b in backups:
        assert b.read_text() in (before["storage/spectra/scenes.json"],
                                 before["storage/spectra/house_modes.json"])


def test_the_new_entries_are_copied_verbatim_off_house_fish(root):
    scenes = json.loads((root / "storage/spectra/scenes.json").read_text())
    new = seed.scene_entries(scenes)
    for s in new.values():
        matrix = next(d for d in s["devices"] if d["target_kind"] == "category"
                      and d["target"] == "Matrix")
        strips = next(d for d in s["devices"] if d["target_kind"] == "category"
                      and d["target"] == "Strips")
        single = next(d for d in s["devices"] if d["target_kind"] == "virtual"
                      and d["target"] == "single-color-effect")
        assert matrix["effect_type"] == "fish" and matrix["params"] == FISH_DEVICE["params"]
        assert strips["effect_type"] == "melt" and strips["params"] == MELT_DEVICE["params"]
        assert single["effect_type"] == "gradient" and single["params"] == GRADIENT_DEVICE["params"]
        assert s["labels"] == ["house"]
        assert s["accept_all_sets"] is True
        assert s["flare_kinds"] == [] and s["responses"] == {}, "nothing plays on them at rest"


def test_the_holiday_strip_entry_carries_his_tuned_defaults(root):
    scenes = json.loads((root / "storage/spectra/scenes.json").read_text())
    new = seed.scene_entries(scenes)
    twinkle = next(s for s in new.values() if s["name"] == "Holiday Twinkle")
    chase = next(s for s in new.values() if s["name"] == "Holiday Chase")
    for scene, effect in ((twinkle, "twinkle"), (chase, "retro_chase")):
        entry = next(d for d in scene["devices"] if d["target_kind"] == "virtual"
                     and d["target"] == "holiday-strip")
        assert entry["effect_type"] == effect
        assert entry["params"] == {"clump_size": 3.0, "gap_size": 6.0}
        assert entry["background_brightness"] is None, \
            "no override — his colour sets stay untouched"


def test_a_second_run_changes_nothing(root):
    seed.apply(seed.plan(root), root / "b")
    assert not any(p.changed for p in seed.plan(root))


def test_a_scene_he_edited_since_seeding_is_kept(root):
    seed.apply(seed.plan(root), root / "b")
    path = root / "storage" / "spectra" / "scenes.json"
    scenes = json.loads(path.read_text())
    nid = seed._sid("scene", seed.SCENE_TWINKLE)
    scenes[nid]["devices"][-1]["params"]["clump_size"] = 5.0
    path.write_text(json.dumps(scenes, indent=2))
    plans = seed.plan(root)
    assert plans[0].kept == ["Holiday Twinkle"] and not plans[0].changed
    plans = seed.plan(root, overwrite=True)
    assert plans[0].updated == ["Holiday Twinkle"]


def test_no_sequencer_entry_no_flares(root):
    """No entry = the music engine never draws a holiday scene."""
    seq = root / "storage" / "spectra" / "sequencer.json"
    seq.write_text(json.dumps({"entries": {}}, indent=2))
    before = seq.read_text()
    seed.apply(seed.plan(root), root / "b")
    assert seq.read_text() == before
    assert all(str(p.path).endswith(("scenes.json", "house_modes.json"))
               for p in seed.plan(root))


def test_no_colour_set_file_is_touched(root, tmp_path):
    colors_path = root / "storage" / "color_sets.json"
    colors_path.write_text(json.dumps({"c1": {"id": "c1", "name": "Untouched"}}, indent=2))
    before = colors_path.read_text()
    seed.apply(seed.plan(root), root / "b")
    assert colors_path.read_text() == before


def test_a_mode_with_no_house_fish_pick_is_never_touched(root):
    seed.apply(seed.plan(root), root / "b")
    lib = json.loads((root / "storage/spectra/house_modes.json").read_text())
    standard = next(m for m in lib["modes"] if m["name"] == "Standard")
    assert standard["scenes"] == [{"scene_id": "other", "weight": 1.0}]


def test_skip_mode_excludes_a_mode_from_the_pool_step_only(root):
    plans = seed.plan(root, skip_modes=frozenset({"Night light"}))
    pool_plan = plans[1]
    assert pool_plan.updated == ["Dim"], "the skipped mode is never touched"
    backups = seed.apply(plans, root / "b")
    after = _files(root)

    added = {v["name"] for k, v in json.loads(after["storage/spectra/scenes.json"]).items()
              if v["name"] in (seed.SCENE_TWINKLE, seed.SCENE_CHASE)}
    assert added == {seed.SCENE_TWINKLE, seed.SCENE_CHASE}, \
        "the two scenes are still seeded even though Night light is skipped"

    lib = json.loads(after["storage/spectra/house_modes.json"])
    by_name = {m["name"]: m for m in lib["modes"]}
    assert by_name["Night light"]["scenes"] == [{"scene_id": HOUSE_FISH_ID, "weight": 1.0}], \
        "the skipped mode's pool is untouched"
    dim_picked = {p["scene_id"] for p in by_name["Dim"]["scenes"]}
    assert {k for k, v in json.loads(after["storage/spectra/scenes.json"]).items()
            if v["name"] == seed.SCENE_TWINKLE}.pop() in dim_picked
    assert {k for k, v in json.loads(after["storage/spectra/scenes.json"]).items()
            if v["name"] == seed.SCENE_CHASE}.pop() in dim_picked


def test_skip_mode_via_cli_is_wired_through(root):
    assert seed.main(["--root", str(root), "--apply",
                      "--skip-mode", "Night light"]) == 0
    lib = json.loads((root / "storage/spectra/house_modes.json").read_text())
    by_name = {m["name"]: m for m in lib["modes"]}
    assert by_name["Night light"]["scenes"] == [{"scene_id": HOUSE_FISH_ID, "weight": 1.0}]
    assert len(by_name["Dim"]["scenes"]) == 3


def test_skip_mode_with_an_unknown_name_is_refused(root):
    with pytest.raises(seed.SeedError, match="Nite Light"):
        seed.plan(root, skip_modes=frozenset({"Nite Light"}))


def test_a_pool_that_already_has_the_new_scenes_is_left_alone_on_rerun(root):
    seed.apply(seed.plan(root), root / "b")
    path = root / "storage" / "spectra" / "house_modes.json"
    lib = json.loads(path.read_text())
    before_dim = next(m for m in lib["modes"] if m["name"] == "Dim")
    before_updated_ms = before_dim["updated_ms"]
    plans = seed.plan(root)
    assert not plans[1].changed
    after = json.loads(path.read_text())
    after_dim = next(m for m in after["modes"] if m["name"] == "Dim")
    assert after_dim["updated_ms"] == before_updated_ms


def test_it_refuses_when_house_fish_is_missing(tmp_path):
    (tmp_path / "storage" / "spectra").mkdir(parents=True)
    (tmp_path / "storage" / "spectra" / "scenes.json").write_text(json.dumps({}))
    with pytest.raises(seed.SeedError, match="House Fish"):
        seed.plan(tmp_path)


def test_a_typo_in_a_param_is_refused():
    bad = {"name": "X", "devices": [{"effect_type": "melt", "params": {"speedd": 1}}]}
    with pytest.raises(seed.SeedError, match="speedd"):
        seed._check_params(bad)


def test_the_scenes_validate_against_the_real_effect_schemas(root):
    """_check_params already runs inside scene_entries(); this proves the
    whole pipeline (model validation included) accepts what it builds."""
    scenes = json.loads((root / "storage/spectra/scenes.json").read_text())
    new = seed.scene_entries(scenes)
    assert {s["name"] for s in new.values()} == {"Holiday Twinkle", "Holiday Chase"}
