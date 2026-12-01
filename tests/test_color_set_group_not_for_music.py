"""AMBIENT ONLY — NOT FOR MUSIC, on a colour-set GROUP (the Admiral's ask,
2026-11-30: "make a color group for ambient lighting (not for music, the
group should be turned off for music reactivity for now)").

The flag is `ColorSetCard.scene_v2_opt_out`, the switch that already
existed — on a SET it filters the automatic POOLS, and on a GROUP, which no
pool ever held (every pool filters to kind=="set" first), it gates the one
way a group IS reached: a named reference. These specs pin which references
it blocks and, just as important, which it must NOT:

  blocked   a stored select_color_set trigger / a music- or trigger-driven
            scene fire naming the group (color_set_groups.
            resolve_for_fire_mode_gated, music=True), and a sung word whose
            match names it (scene_response._lyric_member_ids).
  allowed   a HOUSE-MODE fire (music=False) — ambient lighting is what the
            flag exists FOR — plus Force Colour and every manual
            apply/Preview, which call resolve_for_fire and never come
            through the gate at all.

It also must not leak into the three things `disabled` deliberately leaves
alone: the group's override entries, the group's likelihood curve, and the
members' own eligibility.

No live access: storage is a tmp file per test, isolated the way
tests/test_color_set_groups.py isolates it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import device_model
from spectra import config as scfg
from spectra.services import color_set_groups as csg
from spectra.services.color_sets import (ColorSetCard, ColorSetEntry, GroupMember,
                                         SetScope)

GREEN = "linear-gradient(90deg, #0b7a2f 0.00%,#d10f1f 100.00%)"


@pytest.fixture(autouse=True)
def _isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "SPECTRA_STORAGE", tmp_path)
    monkeypatch.setattr(scfg, "COLOR_SETS_FILE", tmp_path / "color_sets.json")
    monkeypatch.setattr(scfg, "ROOM_COLOR_FILE", tmp_path / "room_color.json")
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")
    monkeypatch.setattr(scfg, "SEQUENCER_FILE", tmp_path / "sequencer.json")
    monkeypatch.setattr(device_model, "CATEGORIES_FILE",
                        tmp_path / "device_categories.json")
    device_model.CATEGORIES_FILE.write_text(json.dumps({
        "strips": {"id": "strips", "name": "Strips", "parent_id": None,
                   "virtuals": ["v1"], "effects": [], "role": None},
    }))
    device_model.refresh()
    csg._cursor.clear()
    csg._cursor_dir.clear()
    yield
    csg._cursor.clear()
    csg._cursor_dir.clear()
    device_model.refresh()


def _write(*cards: ColorSetCard) -> None:
    scfg.COLOR_SETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    scfg.COLOR_SETS_FILE.write_text(json.dumps(
        {c.id: json.loads(c.model_dump_json()) for c in cards}))


def _entry(colour: str) -> ColorSetEntry:
    return ColorSetEntry(scope=SetScope(categories=["Strips"]),
                         color_kind="gradient", color_value=colour)


def _set(id_, **kw) -> ColorSetCard:
    kw.setdefault("entries", [_entry(GREEN)])
    return ColorSetCard(id=id_, name=id_, kind="set", **kw)


def _group(id_, member_ids, **kw) -> ColorSetCard:
    return ColorSetCard(id=id_, name=id_, kind="group",
                        members=[GroupMember(color_set_id=m) for m in member_ids],
                        **kw)


# ── the gate ───────────────────────────────────────────────────────────────

def test_the_show_never_reaches_an_ambient_only_group():
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    assert csg.resolve_for_fire_mode_gated(group, "default") is None


def test_a_house_fire_still_reaches_it():
    """music=False — the whole point of the flag. scene_sequencer.
    fire_scene_by_id passes it on an origin="house" fire."""
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    resolved = csg.resolve_for_fire_mode_gated(group, "default", music=False)
    assert resolved is not None and resolved.id == "holiday-red"


def test_an_explicit_apply_bypasses_the_gate_entirely():
    """Force Colour and every manual apply/Preview call resolve_for_fire,
    which has no gate — the "explicit human action" convention."""
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    resolved = csg.resolve_for_fire(group)
    assert resolved is not None and resolved.id == "holiday-red"


def test_a_group_without_the_flag_is_unaffected_by_music():
    """His eight real authored groups all carry scene_v2_opt_out=False
    (storage/color_sets.json, read 2026-11-30) — nothing changes for them."""
    member = _set("hype-1")
    group = _group("hype", ["hype-1"])
    _write(member, group)
    resolved = csg.resolve_for_fire_mode_gated(group, "default")
    assert resolved is not None and resolved.id == "hype-1"


def test_the_flag_on_a_SET_does_not_gate_a_named_reference():
    """A set's opt-out is a POOL filter; a scene or trigger that names the
    set directly has always fired it, and this change must not alter that
    — his house sets ("Night Light", the Calm members) are all opted out
    and are named explicitly by house modes."""
    card = _set("night-light", scene_v2_opt_out=True)
    _write(card)
    resolved = csg.resolve_for_fire_mode_gated(card, "default")
    assert resolved is not None and resolved.id == "night-light"


def test_disabled_still_wins_the_reason_over_the_music_flag():
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True, disabled=True)
    _write(member, group)
    # Both apply; disabled is the stronger statement and is checked first,
    # so a house fire (music=False) is still refused.
    assert csg.resolve_for_fire_mode_gated(group, "default") is None
    assert csg.resolve_for_fire_mode_gated(group, "default", music=False) is None


def test_mode_availability_still_applies_to_an_ambient_only_group():
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True,
                   display_availability="light")
    _write(member, group)
    assert csg.resolve_for_fire_mode_gated(group, "dark", music=False) is None


# ── what it must NOT touch ─────────────────────────────────────────────────

def test_it_does_not_strip_the_groups_overrides_from_a_member():
    """The same rule `disabled` states: overrides are a bulk-edit layer,
    not a choice, so marking the group must not silently change how an
    enabled member renders when fired by its own id."""
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True,
                   entries=[_entry("#123456")])
    _write(member, group)
    resolved = csg.resolve_for_fire_mode_gated(member, "default")
    assert resolved is not None
    assert [e.color_value for e in resolved.entries] == ["#123456"]


def test_it_says_nothing_about_the_members_own_eligibility():
    """A member set stays in the music pools unless it carries its own
    opt-out — a scene accepting everything must still accept it."""
    from spectra.models.scene import SceneV2
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    assert SceneV2(name="any", accept_all_sets=True).accepts_color_set(member)


def test_it_does_not_withdraw_the_groups_likelihood_curve():
    """group_ids_by_set feeds selection_kernel.group_curve_mult; like
    `disabled`, the flag is not a statement about an enabled member's
    authored weight."""
    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    assert csg.group_ids_by_set() == {"holiday-red": ["holiday"]}


# ── sung words ─────────────────────────────────────────────────────────────

class _Fake:
    """Only what _lyric_member_ids touches."""

    def __init__(self, cards):
        self._cards = {c.id: c for c in cards}

    def _set_card(self, sid):
        return self._cards.get(sid)


def test_a_sung_word_does_not_expand_an_ambient_only_group():
    from spectra.services.scene_response import ResponseEngine
    member, other = _set("holiday-red"), _set("hype-1")
    ambient = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    plain = _group("hype", ["hype-1"])
    fake = _Fake([member, other, ambient, plain])
    ids = ResponseEngine._lyric_member_ids(fake, ["holiday", "hype"])
    assert ids == ["hype-1"], "the ambient-only group contributes no member"
    # A set named in its own right is untouched.
    assert ResponseEngine._lyric_member_ids(fake, ["holiday-red"]) == ["holiday-red"]


# ── end to end through the real sequencer ──────────────────────────────────

def test_the_sequencer_blocks_the_show_and_lets_the_house_through(monkeypatch):
    """The wiring, not the gate: fire_scene_by_id passes music=origin !=
    "house". A show fire naming the ambient-only group must fall back to
    the room's active set (None here), a house fire must wear its member."""
    import asyncio

    from spectra.models.scene import SceneV2
    from spectra.services import dwell, scene_compiler, scene_store
    from spectra.services.scene_sequencer import fire_scene_by_id

    member = _set("holiday-red")
    group = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    _write(member, group)
    scene = SceneV2(name="S")
    scene_store.save(scene)

    worn: list = []

    async def fake_fire_scene(sc, *, intensity=0.5, color_set=None,
                              dry_run=True, rng=None, transition_ms=None,
                              display_mode=None):
        worn.append(color_set.id if color_set is not None else None)
        return {"dry_run": dry_run, "intensity": intensity, "writes": [],
                "resolved_bindings": {}, "dice_rolls": {}}

    monkeypatch.setattr(scene_compiler, "fire_scene", fake_fire_scene)

    asyncio.run(fire_scene_by_id(scene.id, color_set_id="holiday",
                                 intensity=0.7, origin="house"))
    assert worn[-1] == "holiday-red", "a house mode naming it still gets it"

    dwell.reset()
    asyncio.run(fire_scene_by_id(scene.id, color_set_id="holiday",
                                 intensity=0.7))
    assert worn[-1] is None, \
        "the show gets no colour from it — it falls back as an unusable group does"


def test_a_stored_colour_trigger_naming_it_is_skipped(monkeypatch):
    """A stored select_color_set trigger firing IS the show — he authored
    it earlier, he is not pressing a button now — so it is skipped, the
    same reasoning that makes `disabled` gate hard on this path."""
    import asyncio

    from spectra.services import engine, trigger_engine as te

    member = _set("holiday-red")
    ambient = _group("holiday", ["holiday-red"], scene_v2_opt_out=True)
    plain = _group("hype", ["holiday-red"])
    _write(member, ambient, plain)

    applied: list = []

    class _FakeConductor:
        async def apply_set_directly(self, card, *, forced_from=None):
            applied.append(card.id)
            return {"applied": card.id}

    monkeypatch.setattr(engine, "conductor", _FakeConductor())
    eng = te.TriggerEngine()

    asyncio.run(eng._default_select_color_set("holiday"))
    assert applied == [], "nothing was applied by the ambient-only group"

    asyncio.run(eng._default_select_color_set("hype"))
    assert applied == ["holiday-red"], "an ordinary group is unchanged"
