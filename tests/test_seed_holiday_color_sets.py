"""scripts/seed_holiday_color_sets.py — his holiday ambient palettes, written
as data.

  * Dry run writes nothing; --apply adds exactly the content and nothing
    else: every pre-existing entry is byte-identical afterwards, the
    whole-file diff only ADDS lines, and the file is backed up first.
  * Idempotent; an entry he edited after seeding is kept, not clobbered.
  * EVERY palette is kept out of the automatic music pools — proven through
    the real SceneV2 filter and the real colour-wheel/journey pool, not by
    reading the flag back.
  * Neither group is an automatic destination, both are marked ambient
    only (not for music), and neither carries override entries (the
    shared-member trap).
  * Every gradient parses; each palette reaches the whole house (Matrix,
    Strips, Singles, Hue) with colours derived from its own gradient, and
    the `holiday-strip` entry comes LAST so the strip keeps exactly the
    proposed gradient — proven through the real compiler's per-virtual
    resolution, not by reading the entry order back.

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
    assert added == ({p[0] for p in seed.PALETTES}
                     | {seed.GROUP_NAME, seed.CHRISTMAS_GROUP_NAME})
    assert len(added) == 14, "12 palettes and two groups"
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


def test_neither_a_palette_nor_a_group_is_an_automatic_destination(root):
    """The colour journey travels to a wheel position; an opted-out set has
    no business in that pool and a group has no position at all."""
    from spectra.services import color_wheel
    from spectra.services.color_sets import ColorSetCard as SpectraCard
    cards = [SpectraCard(**c) for c in seed.colour_cards().values()]
    groups = [c for c in cards if c.kind == "group"]
    assert len(groups) == 2
    assert color_wheel.wheel_positions(cards).keys() == {c.id for c in cards
                                                         if c.kind == "set"}, \
        "a group is never given a wheel position"
    for group in groups:
        assert color_wheel.wheel_position(group).position_deg is None


def test_both_groups_name_the_right_palettes_and_override_nothing(root):
    cards = seed.colour_cards()
    expected = {seed.GROUP_NAME: [p[0] for p in seed.PALETTES],
                seed.CHRISTMAS_GROUP_NAME: ["Christmas Classic", "Christmas Warm",
                                            "Candy Cane", "Winter Frost"]}
    for name, member_names in expected.items():
        group = cards[seed._sid("color-set", name)]
        assert group["kind"] == "group"
        assert not group["entries"], \
            f"{name}: override entries would change how each palette renders " \
            f"when fired by its own id"
        assert group["palette_sync"] is False
        assert group["scene_v2_opt_out"] is True, f"{name}: ambient only"
        members = [m["color_set_id"] for m in group["members"]]
        assert members == [seed._sid("color-set", n) for n in member_names]
    assert seed.check_members(seed.plan(root)[0]) == []


def test_check_members_catches_a_group_that_lost_its_not_for_music_flag(root):
    """check_members is the installer's own gate, not decoration."""
    plan_ = seed.plan(root)[0]
    cards = json.loads(plan_.after)
    cards[seed._sid("color-set", seed.CHRISTMAS_GROUP_NAME)]["scene_v2_opt_out"] = False
    plan_.after = json.dumps(cards, indent=2)
    problems = seed.check_members(plan_)
    assert any("ambient only" in p and "Christmas" in p for p in problems), problems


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


def test_every_gradient_parses_and_every_palette_reaches_the_whole_house(root):
    """His answer: "whole house". Four categories plus the strip's own
    entry, every colour taken from the palette's own gradient."""
    from fx.color import parse_gradient
    for raw in seed.colour_cards().values():
        if raw["kind"] != "set":
            continue
        entries = raw["entries"]
        assert len(entries) == 5, raw["name"]
        scopes = [(tuple(e["scope"]["categories"]), tuple(e["scope"]["virtual_ids"]))
                  for e in entries]
        assert scopes == [(("Matrix",), ()), (("Strips",), ()),
                          (("Singles",), ()), (("Hue",), ()),
                          ((), (seed.STRIP_VIRTUAL,))], raw["name"]
        stops = seed.gradient_stops(entries[0]["color_value"])
        for multi in (entries[0], entries[1], entries[4]):
            assert parse_gradient(multi["color_value"]) is not None, raw["name"]
            assert multi["color_kind"] == "gradient"
            assert multi["bg_mode"] == "overwrite" and multi["bg_color"], raw["name"]
        for one, colour in ((entries[2], stops[0]), (entries[3], stops[-1])):
            assert one["color_kind"] == "solid", raw["name"]
            assert one["color_value"] == colour, raw["name"]
            # A one-colour fixture has no background — his "Night Light"
            # Singles entry's exact shape.
            assert one["bg_color"] is None and one["bg_mode"] is None, raw["name"]
            assert one["background_brightness"] is None, raw["name"]


@pytest.fixture
def his_categories(tmp_path, monkeypatch):
    """His live device categories, in shape (storage/device_categories.json,
    read 2026-11-30) — never his file. The strip IS in Strips, which is why
    entry order matters, and Hue is a second category over the same `hues`
    virtual the Singles category also carries."""
    from fx import device_model
    path = tmp_path / "device_categories.json"
    path.write_text(json.dumps({
        "matrix": {"id": "matrix", "name": "Matrix", "parent_id": None,
                   "virtuals": ["crystal-mapper"], "effects": [], "role": None},
        "strips": {"id": "strips", "name": "Strips", "parent_id": None,
                   "virtuals": ["radial-dummy", "tv-mapper", seed.STRIP_VIRTUAL],
                   "effects": [], "role": None},
        "singles": {"id": "singles", "name": "Singles", "parent_id": None,
                    "virtuals": ["single-color-effect", "hues"],
                    "effects": [], "role": "ambient"},
        "hue": {"id": "hue", "name": "Hue", "parent_id": None,
                "virtuals": ["hues"], "effects": [], "role": None},
    }), encoding="utf-8")
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", path)
    device_model.refresh()
    yield device_model
    device_model.refresh()


def test_the_strip_keeps_the_proposed_gradient_through_the_real_compiler(
        root, his_categories):
    """The strip is in the Strips category now, so the Strips entry covers
    it too — entry ORDER is what keeps the strip on its own authored
    gradient. Proven through scene_compiler's per-virtual resolution."""
    from spectra.services import scene_compiler
    from spectra.services.color_sets import ColorSetCard as SpectraCard
    device_model = his_categories
    raw = seed.colour_cards()[seed._sid("color-set", "Candy Cane")]
    # The strip's entry is deliberately last; give the Strips entry a
    # different colour and the strip must still wear its own.
    tampered = json.loads(json.dumps(raw))
    tampered["entries"][1]["color_value"] = \
        "linear-gradient(90deg, #000000 0.00%,#000000 100.00%)"
    card = SpectraCard(**tampered)
    by_vid = scene_compiler._set_entry_by_virtual(card)
    assert seed.STRIP_VIRTUAL in device_model.get_virtuals_for_category("Strips"), \
        "the strip is in the Strips category — that is why order matters here"
    assert by_vid[seed.STRIP_VIRTUAL].color_value == raw["entries"][4]["color_value"]
    # ...and the Hue entry wins over Singles on the bulbs, for the same reason.
    for vid in device_model.get_virtuals_for_category("Hue"):
        assert by_vid[vid].color_value == raw["entries"][3]["color_value"]


def test_nothing_outside_color_sets_json_is_planned(root):
    plans = seed.plan(root)
    assert [p.path for p in plans] == [root / "storage" / "color_sets.json"]
