"""HOUSE LIGHTING's reach into the engine — each seam the resting layer
needs, proven where it lives, with the shipped (no-mode) behaviour as the
control:

  * the registry names ONE motion parameter per effect, numeric with a range
  * the colour journey walks only the mode's sets at the mode's pace, and a
    bearing chosen before the mode is dropped; with no override it is the
    journey it always was
  * apply_set_directly(glide_ms=...) GLIDES; without it, the old JUMP
  * scene_compiler.fire_scene(transition_ms=...) replaces the entry-ramp
    chain for that one fire; without it, the chain is unchanged
  * a calm/ignore mode defers the trigger engine's colour-set action and
    the analysed colour event, and the show log names each colour change it
    puts off (the stored colour trigger, the analysed, drop and word colours)
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


def _run(coro):
    return asyncio.run(coro)


# ── registry ───────────────────────────────────────────────────────────────

def test_each_effect_names_at_most_one_numeric_motion_param():
    from fx import device_model
    reg = device_model.registry()["effects"]
    tagged = {}
    for effect, entry in reg.items():
        motion = [p for p, meta in entry.get("params", {}).items() if meta.get("motion")]
        assert len(motion) <= 1, (effect, motion)
        for p in motion:
            meta = entry["params"][p]
            assert meta.get("type") == "numeric" and meta.get("min") is not None \
                and meta.get("max") is not None, (effect, p)
            tagged[effect] = p
    assert device_model.motion_param_for("fish") == "base_speed"
    assert device_model.motion_param_for("melt") == "speed"
    assert device_model.motion_param_for("radial") == "base_rotation"
    assert device_model.motion_param_for("power") is None
    assert len(tagged) >= 12


# ── the colour journey ─────────────────────────────────────────────────────

def _conductor(house_journey=None):
    from spectra.models.sequencer import SequencerConfig
    from spectra.services import color_journey
    from spectra.services.drift_conductor import DriftConductor
    from spectra.services.fx_executor import RecordingExecutor
    from spectra.services.room_controls import RoomControlState
    room = {"st": color_journey.RoomColorState(wheel_position_deg=0.0,
                                               active_set_id="a")}
    cards = [SimpleNamespace(id=x, name=x, kind="set", disabled=False,
                             scene_v2_opt_out=False) for x in "abcd"]
    positions = {"a": 0.0, "b": 60.0, "c": 120.0, "d": 240.0}
    cond = DriftConductor(
        executor=RecordingExecutor(room_controls_load=RoomControlState),
        room_load=lambda: room["st"],
        room_save=lambda st: room.__setitem__("st", st),
        set_position=positions.get, set_cards=lambda: cards,
        sequencer_config=SequencerConfig, curve_profiles=lambda: {},
        room_controls=RoomControlState, gradient_profiles=lambda: {},
        house_journey=house_journey)
    return cond, room


def test_the_journey_walks_only_the_modes_sets_at_its_pace():
    from spectra.services.house import JourneyOverride
    hj = JourneyOverride(set_ids=frozenset({"b", "c"}), deg_per_min=6.0, mode_name="Evening")
    cond, room = _conductor(lambda: hj)
    assert set(cond._destination_pool()) == {"b", "c"}
    rec = cond._journey_leg({}, 20000, [])
    assert rec["house_mode"] == "Evening" and rec["degrees_per_min"] == 6.0
    assert room["st"].destination.set_id in {"b", "c"}


def test_a_bearing_chosen_before_the_mode_is_dropped():
    from spectra.services import color_journey
    from spectra.services.house import JourneyOverride
    hj = JourneyOverride(set_ids=frozenset({"b"}), deg_per_min=6.0, mode_name="Evening")
    cond, room = _conductor(lambda: hj)
    room["st"] = room["st"].model_copy(update={"destination": color_journey.JourneyDestination(
        set_id="d", position_deg=240.0, pace_deg_per_min=30.0, from_deg=0.0)})
    cond._journey_leg({}, 20000, [])
    assert room["st"].destination.set_id == "b"


def test_an_empty_mode_pool_holds_the_walk():
    from spectra.services.house import JourneyOverride
    hj = JourneyOverride(set_ids=frozenset(), deg_per_min=6.0, mode_name="Night")
    cond, room = _conductor(lambda: hj)
    rec = cond._journey_leg({}, 20000, [])
    assert rec["paused"] is True and room["st"].destination is None


def test_control_no_override_is_the_journey_it_always_was():
    cond, room = _conductor()
    assert set(cond._destination_pool()) == {"a", "b", "c", "d"}
    rec = cond._journey_leg({}, 20000, [])
    assert "house_mode" not in rec and rec["degrees_per_min"] == 30.0


# ── glided colour apply ────────────────────────────────────────────────────

def test_apply_set_directly_glides_when_asked_and_jumps_otherwise(monkeypatch):
    from spectra.services import scene_compiler
    from spectra.services.drift_conductor import VirtualState
    cond, _room = _conductor()
    cond.virtuals = {"v": VirtualState("melt", "e1", "set", {"gradient": "#000000"})}
    entry = SimpleNamespace(color_value="#ff0000", bg_color=None, bg_mode=None,
                            brightness=None, background_brightness=None)
    monkeypatch.setattr(scene_compiler, "_set_entry_by_virtual", lambda card: {"v": entry})
    card = SimpleNamespace(id="a", name="A")
    _run(cond.apply_set_directly(card, glide_ms=5000))
    w = cond.executor.writes[-1]
    assert w["kind"] == "glide" and w["duration_ms"] == 5000
    _run(cond.apply_set_directly(card))
    assert cond.executor.writes[-1]["kind"] == "jump"


# ── fire_scene's glide override ────────────────────────────────────────────

def test_fire_scene_transition_ms_replaces_the_entry_ramp_chain(tmp_path, monkeypatch):
    from spectra import config as scfg
    from spectra.models.scene import SceneV2
    from spectra.services import engine, fx_seam, scene_compiler
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "rc.json")
    monkeypatch.setattr(scfg, "ROOM_COLOR_FILE", tmp_path / "room_color.json")
    seen = []

    async def fake_apply(writes, *, transition_ms=0):
        seen.append(transition_ms)
    monkeypatch.setattr(fx_seam, "apply_writes", fake_apply)
    monkeypatch.setattr(engine, "on_scene_fired", lambda *a, **k: None)
    scene = SceneV2(name="x")
    _run(scene_compiler.fire_scene(scene, dry_run=False, transition_ms=90_000))
    _run(scene_compiler.fire_scene(scene, dry_run=False))
    assert seen[0] == 90_000
    assert 0 < seen[1] < 1000, "no override: the intensity-scaled default ramp"


# ── calm/ignore defer the colour paths ─────────────────────────────────────

def test_a_holding_mode_defers_the_trigger_engines_colour_action(monkeypatch):
    from spectra.services import engine, force_color, house
    from spectra.services.trigger_engine import trigger_engine
    applied = []

    async def fake_apply(card, **kw):
        applied.append(card)
    monkeypatch.setattr(force_color, "pinned_card", lambda *a, **k: None)
    monkeypatch.setattr(engine.conductor, "apply_set_directly", fake_apply)
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    _run(trigger_engine._default_select_color_set("anything"))
    assert applied == []


def test_a_holding_mode_defers_the_analysed_colour_event(monkeypatch):
    from spectra.services import engine, house
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    res = _run(engine.fire_analysed_color_event(0.5, 0.5, None))
    assert res["skipped"] == "house_mode"


def test_a_colour_change_a_house_mode_puts_off_is_named_in_the_show_log(monkeypatch):
    """Every put-off scene change is logged, never silent — the interim-hold
    rule (docs/agents/sonic-and-colour.md, "NEVER SILENT"), which the
    Absorb hold of this same moment already keeps."""
    from spectra.services import engine, fire_history, house
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    _run(engine.fire_analysed_color_event(0.5, 0.5, "scene-7"))
    deferred = [e for e in fire_history.load_show_log() if e.get("bucket") == "deferred"]
    assert [(e["key"], e["detail"]) for e in deferred] == [
        ("analysed_colour", {"scene_id": "scene-7", "reason": "house_mode",
                             "detail": "house mode 'Night' keeps its look"})]
    assert fire_history.load_all()["deferred"]["analysed_colour"]["count"] == 1


def _put_off_entries():
    from spectra.services import fire_history
    return [(e["key"], e["detail"]) for e in fire_history.load_show_log()
            if e.get("bucket") == "deferred"]


def test_a_stored_colour_trigger_a_house_mode_puts_off_is_named_in_the_show_log(monkeypatch):
    """DJ's rule 1.46, the put-off clause, on a stored select_color_set
    trigger: an authored cue, so its put-off is named in the show log, as its
    fire_scene sibling's is, under the key its Absorb hold uses."""
    from spectra.services import fire_history, force_color, house
    from spectra.services.trigger_engine import trigger_engine
    monkeypatch.setattr(force_color, "pinned_card", lambda *a, **k: None)
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    _run(trigger_engine._default_select_color_set("cs-sunset"))
    assert _put_off_entries() == [
        ("select_color_set:cs-sunset", {"set_id": "cs-sunset", "reason": "house_mode",
                                        "detail": "house mode 'Night' keeps its look"})]
    assert fire_history.load_all()["deferred"]["select_color_set:cs-sunset"]["count"] == 1


def test_a_drop_colour_change_a_house_mode_puts_off_is_named_in_the_show_log(monkeypatch):
    """The drop colour change, put off by the same predicate as the
    analysed colour event, is named the same way (DJ, 2026-12-28)."""
    from spectra.services import engine, house
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    res = _run(engine.fire_drop_colour_event(0.8, None, moment="pre_drop"))
    assert res["held_for"] == "house_mode"
    assert _put_off_entries() == [
        ("drop_colour", {"moment": "pre_drop", "reason": "house_mode",
                         "detail": "house mode 'Night' keeps its look"})]


def test_a_word_colour_a_house_mode_puts_off_is_named_in_the_show_log(monkeypatch):
    """A sung word's colour change, put off by a house mode, is named too
    (DJ, 2026-12-28); a word's shape is not a scene or colour change and
    owes none."""
    from spectra.services import engine, house
    from spectra.services import lyric_events as le
    monkeypatch.setattr(house, "scene_deferral", lambda: "house mode 'Night' keeps its look")
    hit = le.WordHit(key="12-12", first_word=12, last_word=12, phrase="red", label="red",
                     line=3, ms=45_000.0, end_ms=45_400.0, emphasis=1.0, strength=1.0,
                     his=False, set_ids=("cs-red",))
    res = _run(engine.fire_lyric_colour_event(le.WordAction(hit, le.VERDICT_FIRE), 600))
    assert res["held_for"] == "house_mode"
    assert _put_off_entries() == [
        ("lyric_word", {"phrase": "red", "reason": "house_mode",
                        "detail": "house mode 'Night' keeps its look"})]


# ── the music-device gate reaches the Light Show's High/Low cue arms too ──
# (the Admiral, 2026-10-09; firstmate's confirmation: cue crossings must
# not arm a Light Show set from playback on a disallowed device, even
# though they are otherwise independent of scene_change_mode/mode.music
# by design.)

def test_show_cue_is_gated_by_confirmed_wrong_device(monkeypatch):
    from spectra.services import engine, house, show_arms
    called = []

    async def fake_on_cue(level, cue_ms, ahead_ms):
        called.append((level, cue_ms, ahead_ms))
        return ["arm-1"]
    monkeypatch.setattr(show_arms, "on_cue", fake_on_cue)
    monkeypatch.setattr(house, "confirmed_wrong_device", lambda: True)
    result = _run(engine._show_cue("high", 10000, 0))
    assert result == []
    assert called == [], \
        "a High/Low cue crossing must not arm a Light Show set while music " \
        "is confirmed playing on a device outside the allowed list"


def test_show_cue_fires_normally_when_the_device_is_allowed(monkeypatch):
    from spectra.services import engine, house, show_arms
    called = []

    async def fake_on_cue(level, cue_ms, ahead_ms):
        called.append((level, cue_ms, ahead_ms))
        return ["arm-1"]
    monkeypatch.setattr(show_arms, "on_cue", fake_on_cue)
    monkeypatch.setattr(house, "confirmed_wrong_device", lambda: False)
    result = _run(engine._show_cue("high", 10000, 0))
    assert result == ["arm-1"]
    assert called == [("high", 10000, 0)]
