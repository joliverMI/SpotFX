"""scripts/seed_holiday_color_sets.py — his holiday ambient palettes, written
as data.

  * Dry run writes nothing; --apply adds exactly the content and nothing
    else: every pre-existing entry is byte-identical afterwards, the
    whole-file diff only ADDS lines, and the file is backed up first.
  * Idempotent; an entry he edited after seeding is kept, not clobbered.
  * EVERY palette is kept out of the automatic music pools — proven through
    the real SceneV2 filter and the real colour-wheel/journey pool, not by
    reading the flag back.
  * The group is never an automatic destination either, and carries no
    override entries (the shared-member trap).
  * Every gradient parses, and every entry lands on the `holiday-strip`
    virtual by id rather than on a device category.

A synthetic root shaped like his storage; never his live files.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import scripts.seed_holiday_color_sets as seed


def _existing(cid: str, name: str) -> dict:
    """One pre-existing card, in the store's own canonical shape."""
    from models.color_set import ColorSetCard
    return json.loads(ColorSetCard(
        id=cid, name=name, color="#123456", kind="set",
        labels=["imported-colors"],
        entries=[{"scope": {"virtual_ids": [], "categories": ["Strips"], "roles": []},
                  "color_kind": "solid", "color_value": "#ff0000"}],
    ).model_dump_json())


@pytest.fixture
def root(tmp_path: Path) -> Path:
    cards = {"keep-me": _existing("keep-me", "Already Here"),
             "keep-me-2": _existing("keep-me-2", "Also Here")}
    (tmp_path / "storage" / "spectra").mkdir(parents=True)
    (tmp_path / "storage" / "color_sets.json").write_text(
        json.dumps(cards, indent=2), encoding="utf-8")
    return tmp_path


def _cards(root: Path) -> dict:
    return json.loads((root / "storage" / "color_sets.json").read_text(encoding="utf-8"))


def test_dry_run_writes_nothing(root):
    before = (root / "storage" / "color_sets.json").read_text(encoding="utf-8")
    assert seed.main(["--root", str(root)]) == 0
    assert (root / "storage" / "color_sets.json").read_text(encoding="utf-8") == before


def test_apply_adds_exactly_the_content_and_nothing_else(root):
    before = _cards(root)
    plans = seed.plan(root)
    assert not [ln for ln in plans[0].diff().splitlines()
                if ln.startswith("-") and not ln.startswith("---")], \
        "the whole-file diff must only add lines"
    backups = seed.apply(plans, root / "storage" / "spectra" / "backups")
    after = _cards(root)
    for k, v in before.items():
        assert json.dumps(after[k], indent=2) == json.dumps(v, indent=2), k
    added = {v["name"] for k, v in after.items() if k not in before}
    assert added == {p[0] for p in seed.PALETTES} | {seed.GROUP_NAME}
    assert len(added) == 13, "12 palettes and one group"
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") \
        == json.dumps(before, indent=2)


def test_a_second_run_changes_nothing(root):
    seed.apply(seed.plan(root), root / "b")
    assert not any(p.changed for p in seed.plan(root))


def test_an_entry_he_edited_since_seeding_is_kept(root):
    seed.apply(seed.plan(root), root / "b")
    path = root / "storage" / "color_sets.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    cid = seed._sid("color-set", "Candy Cane")
    cards[cid]["entries"][0]["background_brightness"] = 0.9
    path.write_text(json.dumps(cards, indent=2), encoding="utf-8")
    plans = seed.plan(root)
    assert plans[0].kept == ["Candy Cane"] and not plans[0].changed
    assert seed.plan(root, overwrite=True)[0].updated == ["Candy Cane"]


def test_a_card_of_the_same_name_under_another_id_is_refused(root):
    path = root / "storage" / "color_sets.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    cards["someone-elses"] = _existing("someone-elses", "Halloween")
    path.write_text(json.dumps(cards, indent=2), encoding="utf-8")
    with pytest.raises(seed.SeedError, match="already exists with a different id"):
        seed.plan(root)


def test_every_palette_is_kept_out_of_the_music_pools(root):
    """The real two-way SceneV2 filter, not the stored flag read back: a
    scene that accepts EVERY set must still refuse all twelve."""
    from models.scene_v2 import SceneV2
    from models.color_set import ColorSetCard
    cards = seed.colour_cards()
    scene = SceneV2(name="any", accept_all_sets=True)
    sets = [ColorSetCard(**c) for c in cards.values() if c["kind"] == "set"]
    assert len(sets) == len(seed.PALETTES)
    for card in sets:
        assert not scene.accepts_color_set(card), card.name


def test_spectras_own_filter_refuses_them_too(root):
    """SPECTRA carries its own SceneV2 and its own ColorSetCard projection;
    a field honoured in one and not the other is the documented trap."""
    from spectra.models.scene import SceneV2 as SpectraScene
    from spectra.services.color_sets import ColorSetCard as SpectraCard
    scene = SpectraScene(name="any", accept_all_sets=True)
    for raw in seed.colour_cards().values():
        if raw["kind"] != "set":
            continue
        card = SpectraCard(**raw)
        assert card.scene_v2_opt_out is True, card.name
        assert not scene.accepts_color_set(card), card.name


def test_neither_a_palette_nor_the_group_is_an_automatic_destination(root):
    """The colour journey travels to a wheel position; an opted-out set has
    no business in that pool and a group has no position at all."""
    from spectra.services import color_wheel
    from spectra.services.color_sets import ColorSetCard as SpectraCard
    cards = [SpectraCard(**c) for c in seed.colour_cards().values()]
    group = [c for c in cards if c.kind == "group"]
    assert len(group) == 1
    assert color_wheel.wheel_positions(cards).keys() == {c.id for c in cards
                                                         if c.kind == "set"}, \
        "a group is never given a wheel position"
    assert color_wheel.wheel_position(group[0]).position_deg is None


def test_the_group_names_every_palette_and_overrides_nothing(root):
    cards = seed.colour_cards()
    group = cards[seed._sid("color-set", seed.GROUP_NAME)]
    assert group["kind"] == "group"
    assert not group["entries"], \
        "override entries would change how each palette renders when fired by its own id"
    assert group["palette_sync"] is False
    members = [m["color_set_id"] for m in group["members"]]
    assert members == [seed._sid("color-set", p[0]) for p in seed.PALETTES]
    assert seed.check_members(seed.plan(root)[0]) == []


def test_the_group_contributes_no_overlay_to_a_member_fired_by_its_own_id(root, monkeypatch):
    """The 2026-08-19 broadening: an enclosing group's override entries
    follow a set fired by its own id, through every enclosing group. This
    group carries none, so a member must resolve to itself unchanged."""
    import json as _json
    from spectra.services import color_set_groups, color_sets as spectra_sets
    from spectra.services.color_sets import ColorSetCard as SpectraCard
    cards = [SpectraCard(**c) for c in seed.colour_cards().values()]
    monkeypatch.setattr(spectra_sets, "list_all", lambda: list(cards))
    member = next(c for c in cards
                  if c.id == seed._sid("color-set", "Christmas Classic"))
    resolved = color_set_groups.resolve_for_fire(member)
    assert resolved is not None
    assert _json.loads(resolved.model_dump_json()) == _json.loads(member.model_dump_json())


def test_every_gradient_parses_and_lands_on_the_new_strip_only(root):
    from fx.color import parse_gradient
    for raw in seed.colour_cards().values():
        if raw["kind"] != "set":
            continue
        assert len(raw["entries"]) == 1, raw["name"]
        entry = raw["entries"][0]
        assert entry["scope"]["virtual_ids"] == [seed.STRIP_VIRTUAL], raw["name"]
        assert entry["scope"]["categories"] == [], \
            f"{raw['name']}: a category scope would reach the music fixtures too"
        assert parse_gradient(entry["color_value"]) is not None, raw["name"]
        assert entry["bg_mode"] == "overwrite" and entry["bg_color"], raw["name"]


def test_nothing_outside_color_sets_json_is_planned(root):
    plans = seed.plan(root)
    assert [p.path for p in plans] == [root / "storage" / "color_sets.json"]
