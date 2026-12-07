"""TWINKLE (fx/effects/twinkle.py) — the TwinkleFox port, measured.

The Admiral, 2026-12-01: "the goal will be to have a 'twinkle' effect for
Christmas Classic and Christmas Warm. It should be similar to the wled
twinkle fox. I am concerned that my string lights (the holiday strip, which
has leds spaced every 4") and the actual strips, which have higher density
lights will need different treatments."

Everything here runs on the real vendored render path against a dummy device
(tests/holiday_harness.py) — no LedFX, no network, no audio.

The bars that matter, in order of what they protect:

1. THE PARTITION. The effect is structurally incapable of reacting to music:
   not an AudioReactiveEffect, no phase pair, in none of the opt-in sets. If
   a later change opts it in, this fails.
2. THE PHASE IS INTEGRATED. A `rate` write moves the phase by nothing at all,
   at any uptime — the Melt speed-glide bug (tests/test_melt_speed_glide.py)
   written as a bar a new effect cannot silently break.
3. CLUMP IS FREE, GAP COSTS LIGHT. The measured property that makes his
   model the right one, and the cost his gap default deliberately pays.
4. THE TWO FIXTURES AGREE. The dense strip shows the same number of separate
   lights per metre as the string when its bulb pitch matches the string's.
5. THE FIELD FILLS THE GAPS. His own answer (a field at or under 0.07) is the
   difference between a string of lights and one continuous red line.
6. The TwinkleFox character itself: the density gate, the per-bulb clocks.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fx import device_model  # noqa: E402
from fx.effects import twinkle as twinkle_module  # noqa: E402
import holiday_harness as H  # noqa: E402

REGISTRY = json.loads((ROOT / "config" / "effect_params.json").read_text())
ENTRY = REGISTRY["effects"]["twinkle"]
SCHEMA = twinkle_module.Twinkle.schema()({})


# ── 1. the partition ────────────────────────────────────────────────────────

def test_it_is_structurally_incapable_of_reacting_to_music():
    """"we won't use this for music, it should only be on for house modes"
    — held by MEMBERSHIP, not by a flag a scene author could forget. Every
    music mechanism in this codebase is opt-in by effect type."""
    from fx.effects.audio import AudioReactiveEffect
    from fx.effects import strip_phase

    cls = twinkle_module.Twinkle
    assert not issubclass(cls, AudioReactiveEffect)
    assert not issubclass(cls, strip_phase.StripPhase)
    assert not hasattr(cls, "audio_data_updated")

    for name in ("STRIP_PHASE_EFFECTS", "PHASE_EFFECTS", "LULL_DARK_EFFECTS",
                 "FLARE_PUNCH_EFFECTS", "ONE_COLOUR_EFFECTS",
                 "ENERGY_FED_EFFECTS", "DROP_INTENSITY_EFFECTS"):
        assert "twinkle" not in getattr(device_model, name), name
    assert REGISTRY["morph"]["supported_effects"].count("twinkle") == 0
    # the charge/lull/drop pair rides only dedicated phase writes
    assert "phase" not in SCHEMA and "phase_progress" not in SCHEMA
    # and the reason it is out of the strip phase layer is written down
    assert device_model.STRIP_PHASE_EXCEPTIONS["twinkle"].strip()


# ── 2. the registry, and the motion scale ───────────────────────────────────

def test_every_setting_is_registered_and_mirrors_the_schema():
    params = ENTRY["params"]
    base_only = {"blur", "flip", "mirror", "diag", "advanced", "lattice_exact",
                 "gradient_roll", "color_blend"}
    assert set(params) == set(SCHEMA) - base_only, (
        set(params) ^ (set(SCHEMA) - base_only))
    for name, meta in params.items():
        assert meta.get("label"), name
        if meta.get("type") in ("numeric", "toggle"):
            assert meta["default"] == SCHEMA[name], name
            assert ENTRY["defaults"].get(name, meta["default"]) == meta["default"]
        if meta.get("type") == "numeric":
            assert meta["min"] is not None and meta["max"] is not None, name
            assert meta["min"] <= meta["default"] <= meta["max"], name


def test_exactly_one_param_carries_motion_and_it_is_the_rate():
    motion = [p for p, m in ENTRY["params"].items() if m.get("motion")]
    assert motion == ["rate"]
    assert device_model.motion_param_for("twinkle") == "rate"


def test_the_motion_range_is_the_motion_scale_his_hook_lands_on():
    """House lighting maps a fixture's `motion` hook LINEARLY into the
    registry min/max (spectra/services/house.py::_apply_motion:
    `lo + motion * (hi - lo)`), so the range is not a free choice. The
    holiday strip's Standard hook is motion 0.8; it must land on the resting
    rate this effect was designed around, or his existing house mode speeds
    the whole string up the moment the effect goes on."""
    meta = ENTRY["params"]["rate"]
    landed = meta["min"] + 0.8 * (meta["max"] - meta["min"])
    assert landed == pytest.approx(SCHEMA["rate"], rel=1e-9)
    assert (meta["min"], meta["max"]) == (twinkle_module.RATE_MIN,
                                          twinkle_module.RATE_MAX)


def test_the_new_ceiling_is_75_percent_below_the_old_one():
    """The Admiral, 2026-12-07: "they twinkle too often" / "lower it by 75%"
    / "change the code per your rec for twinkle rate". 0.36 was the old
    landed rate (max 0.45); 0.09 is 75% slower, and the new max (0.1125)
    is what makes motion 0.8 land there instead."""
    old_landed, new_landed = 0.36, 0.09
    assert new_landed == pytest.approx(old_landed * 0.25, rel=1e-9)
    assert SCHEMA["rate"] == pytest.approx(new_landed, rel=1e-9)
    assert ENTRY["params"]["rate"]["default"] == pytest.approx(new_landed, rel=1e-9)


def test_the_effect_schema_still_rejects_the_old_rate_outright():
    """Twinkle's own CONFIG_SCHEMA is NOT where a stored 0.36 gets handled —
    it stays a hard reject, same as radial's base_rotation Range
    (spectra/models/scene.py's RADIAL_BASE_ROTATION_MAX comment explains
    why: fx's `_apply_config(validate=True)` drops the whole write on a
    schema mismatch rather than clamping). The forgiving path is the scene
    model's load-time clamp, tested in test_seed_holiday_effect_scenes /
    spectra model tests, not here."""
    import voluptuous as vol
    with pytest.raises(vol.Invalid):
        twinkle_module.Twinkle.schema()({"rate": 0.36})
    # but the new max itself is accepted
    validated = twinkle_module.Twinkle.schema()({"rate": 0.1125})
    assert validated["rate"] == pytest.approx(0.1125, rel=1e-9)


def test_the_params_the_editor_shows_link_their_help_topics():
    """InitialSetTab.tsx draws `meta.help_topic && <HelpLink topic=...>`
    beside the slider, so a setting with no topic is a setting with no
    explanation (AGENTS.md's help-content rule)."""
    topics = {p: m.get("help_topic") for p, m in ENTRY["params"].items()}
    for p in ("rate", "density", "rate_spread", "incandescent", "color_jitter"):
        assert topics[p] == "holiday-twinkle", p
    for p in ("clump_size", "gap_size", "background_brightness"):
        assert topics[p] == "holiday-clump-gap", p


def test_sonic_reaches_every_new_setting_with_no_new_operation():
    """The plan's claim, held: `set_scene_entry_param` already addresses
    these by name (including by virtual name, which is how the string gets
    its own clump), so the holiday effects need no new Sonic operation —
    `.claude/skills/sonic-ops` only owes them an entry if that stops being
    true."""
    from spectra.services import scene_console as sc

    for effect in ("twinkle", "retro_chase"):
        meta = device_model.effect_params(effect)
        for name in ("clump_size", "gap_size"):
            info = sc.get_param_info(effect, name)
            assert info["type"] in sc._SIMPLE_PARAM_TYPES, (effect, name)
            assert sc._validate_param_value(name, meta[name], 3) == 3.0
        with pytest.raises(sc.SceneOpError):
            sc._validate_param_value("clump_size", meta["clump_size"], 99)


# ── 3. the phase is integrated ──────────────────────────────────────────────

@pytest.mark.parametrize("uptime_s", [0.0, 600.0])
def test_a_rate_change_moves_the_pattern_by_nothing_at_all(uptime_s):
    """THE MELT BUG, as a bar. Melt rendered `accumulated_clock * speed`, so
    a house mode's 5 s motion glide (~150 writes) re-scaled every nanosecond
    ever accumulated and the pattern swept at a rate proportional to UPTIME.
    Here the phase is an INTEGRAL of the rate, so a write moves it by zero at
    any uptime, and only the rate from here on changes."""
    slow, fast = 0.03, 0.09            # a tripling, inside the registry range
    run = H.drive("twinkle", dict(H.TWINKLE, rate=slow), H.STRING, seconds=3.0)
    if uptime_s:
        run.age(uptime_s)
    before = float(run.effect._phase)
    steady = max(H.frame_delta(a, b) for a, b in
                 zip(run.frames[-30:-1], run.frames[-29:]))

    run.patch(rate=fast)
    assert run.effect._config["rate"] == fast          # the write was accepted
    assert float(run.effect._phase) == before          # the write alone: zero

    last = np.array(run.effect.pixels, copy=True)
    nxt = run.step(1)[0]
    assert float(run.effect._phase) == pytest.approx(
        before + fast * run.dt, rel=1e-9)
    # and no jump on screen: three times the rate is at most a few times the
    # steady per-frame move, nowhere near a re-scrambled pattern
    assert H.frame_delta(last, nxt) <= max(4.0 * steady, 1.0)


def test_an_unrelated_config_patch_does_not_restart_the_string():
    """Per-bulb state lives in __init__/_rebuild, never in do_once or
    config_updated, which re-run on EVERY config write
    (docs/ADDING_EFFECTS.md). A density nudge mid-look must not re-roll the
    string."""
    run = H.drive("twinkle", dict(H.TWINKLE), H.STRING, seconds=3.0)
    phase, offsets = float(run.effect._phase), np.array(run.effect._off)
    steady = max(H.frame_delta(a, b) for a, b in
                 zip(run.frames[-30:-1], run.frames[-29:]))
    last = np.array(run.effect.pixels, copy=True)

    run.patch(density=0.9)
    assert float(run.effect._phase) == phase
    assert np.array_equal(run.effect._off, offsets)
    # Raising the density admits bulbs that were sitting this fade out, and
    # those DO pop in at wherever their own fade has got to — the same as
    # FastLED, whose gate is read per frame too. What must not happen is the
    # bulbs already alight moving: every pixel lit in both frames carries on
    # exactly as it was.
    nxt = run.step(1)[0]
    both = (last.max(axis=1) > H.LIT_THRESHOLD) & (nxt.max(axis=1) > H.LIT_THRESHOLD)
    assert both.sum() > 40
    assert H.frame_delta(last[both], nxt[both]) <= max(4.0 * steady, 1.0)


def test_a_strip_resize_relays_the_string_without_resetting_the_phase():
    run = H.drive("twinkle", dict(H.TWINKLE), H.STRING, seconds=2.0)
    phase, nb = float(run.effect._phase), run.effect._nb
    run.effect.pixels = np.zeros((100, 3))          # a virtual reconfigure
    run.step(1)
    assert run.effect._nb == 100 and nb == 200
    assert float(run.effect._phase) > phase         # kept running, not reset


# ── 4. clump is free, gap costs light ───────────────────────────────────────

@pytest.mark.parametrize("clump", [1.0, 2.0, 3.0, 6.0, 12.0])
def test_clump_size_changes_the_bulbs_not_the_light(clump):
    """The measured property that makes his model the right one: grouping
    changes which LEDs SHARE a state and never switches one off, so the
    light level is independent of it. (The plan's earlier `bulb_fill` idea
    reached the same look at half the luminance; this bar is what would have
    caught it.)

    SECONDS IS 4x THE OLD VALUE (24, not 6): the 2026-12-07 rate cut (0.36 ->
    0.09, the Admiral's 75% slowdown) means a bulb now needs ~4x as long to
    complete enough fade cycles for a time-average to converge independent
    of bulb count — at the old 6 s window most clump settings' bulbs
    completed a full cycle inside the measured span; at 0.09 they would not,
    and different clump counts (different nb, so a different HASH SAMPLE of
    per-bulb phase offsets) would then disagree by chance, not by clump."""
    base = H.drive("twinkle", dict(H.TWINKLE, clump_size=1.0, gap_size=0.0),
                   H.DENSE, seconds=24.0)
    run = H.drive("twinkle", dict(H.TWINKLE, clump_size=clump, gap_size=0.0),
                  H.DENSE, seconds=24.0)
    assert H.luminance(run.frames) == pytest.approx(H.luminance(base.frames),
                                                    rel=0.06)
    assert H.lit_share(run.frames) == pytest.approx(H.lit_share(base.frames),
                                                    rel=0.06)


@pytest.mark.parametrize("gap,share", [(0.0, 1.0), (3.0, 0.5), (6.0, 1 / 3),
                                       (9.0, 0.25)])
def test_gap_size_costs_light_in_proportion(gap, share):
    """The price of real darkness between bulbs: only clump/(clump+gap) of
    the strip can ever light. His default (clump 3 / gap 6) therefore runs at
    a third of the light — a deliberate trade for the string look, and the
    reason the background field matters so much here."""
    base = H.drive("twinkle", dict(H.TWINKLE, clump_size=3.0, gap_size=0.0),
                   H.DENSE, seconds=6.0)
    run = H.drive("twinkle", dict(H.TWINKLE, clump_size=3.0, gap_size=gap),
                  H.DENSE, seconds=6.0)
    assert H.luminance(run.frames) == pytest.approx(
        H.luminance(base.frames) * share, rel=0.08)


# ── 5. the two fixtures agree ───────────────────────────────────────────────

def test_the_dense_strip_shows_the_same_lights_per_metre_as_the_string():
    """His question answered in a number. Counted in PHYSICAL space (two lit
    LEDs are one light unless 25 mm of darkness separates them), the string
    at clump 1 / gap 0 and a 60/m strip at clump 3 / gap 3 — the setting
    whose 100 mm bulb pitch matches the string's own 101.6 mm — show the same
    number of separate lights per metre. His default gap of 6 is half again
    as wide, and measurably sparser; that is a tuning-gate choice, not a bug,
    so it is asserted as a direction rather than a target."""
    string = H.drive("twinkle", dict(H.TWINKLE, clump_size=1.0, gap_size=0.0),
                     H.STRING, seconds=6.0)
    matched = H.drive("twinkle", dict(H.TWINKLE, clump_size=3.0, gap_size=3.0),
                      H.DENSE, seconds=6.0)
    his = H.drive("twinkle", dict(H.TWINKLE, clump_size=3.0, gap_size=6.0),
                  H.DENSE, seconds=6.0)

    per_m_string = H.lights_per_metre(string.frames, H.STRING)
    assert per_m_string == pytest.approx(
        H.lights_per_metre(matched.frames, H.DENSE), rel=0.12)
    assert H.lights_per_metre(his.frames, H.DENSE) < per_m_string * 0.85
    # and an ungrouped dense strip is the look his model exists to avoid:
    # many more, much smaller lights than the string has
    plain = H.drive("twinkle", dict(H.TWINKLE, clump_size=1.0, gap_size=0.0),
                    H.DENSE, seconds=6.0)
    assert H.lights_per_metre(plain.frames, H.DENSE) > per_m_string * 1.4


# ── 6. the field fills the gaps ─────────────────────────────────────────────

@pytest.mark.parametrize("field,gaps_dark", [(0.0, True), (0.07, True),
                                             (0.8, False)])
def test_the_background_field_is_what_decides_whether_gaps_read_as_gaps(
        field, gaps_dark):
    """His answer to the plan's first open question, as a measurement: "the
    faint warm glow (at or under 0.07 so gaps stay below the 20/255
    threshold)". The field is the BASE class's `overwrite` stage, not this
    effect's code, and both his holiday colour sets already carry
    `bg_mode: overwrite` — with the 0.8 they also carry for all of Strips,
    a 560-px strip becomes ONE continuous light."""
    run = H.drive("twinkle",
                  dict(H.TWINKLE, clump_size=3.0, gap_size=6.0,
                       background_color="#ff0000", background_brightness=field,
                       background_mode="overwrite"),
                  H.DENSE, seconds=4.0)
    lights = H.mean_lights(run.frames, H.DENSE)
    if gaps_dark:
        assert lights > 20, (field, lights)
        assert H.lit_share(run.frames) < 0.25
    else:
        assert lights <= 1.5, (field, lights)
        assert H.lit_share(run.frames) > 0.99


# ── 6b. the TwinkleFox character ────────────────────────────────────────────

def test_the_density_gate_decides_how_many_bulbs_ever_light():
    dark = H.drive("twinkle", dict(H.TWINKLE, density=0.0), H.STRING,
                   seconds=4.0)
    assert H.lit_share(dark.frames) == 0.0
    assert float(np.max([f.max() for f in dark.frames])) == 0.0

    levels = []
    for density in (0.2, 0.55, 1.0):
        run = H.drive("twinkle", dict(H.TWINKLE, density=density), H.STRING,
                      seconds=6.0)
        levels.append(H.lit_share(run.frames))
    assert levels[0] < levels[1] < levels[2]


def test_every_bulb_runs_on_its_own_clock():
    """The thing that makes it a twinkle and not a pulse: no two bulbs are at
    the same point in their fade, and nothing sweeps along the strip."""
    run = H.drive("twinkle", dict(H.TWINKLE, density=1.0), H.STRING,
                  seconds=4.0)
    frame = run.frames[-1]
    levels = frame.max(axis=1)
    assert np.unique(np.round(levels, 3)).size > 50       # 200 bulbs, all apart
    # ... and with the spread turned off they share a rate but not a phase
    same = H.drive("twinkle", dict(H.TWINKLE, density=1.0, rate_spread=0.0),
                   H.STRING, seconds=4.0)
    assert np.unique(np.round(same.frames[-1].max(axis=1), 3)).size > 50


def test_a_bulb_holds_one_colour_for_a_whole_fade():
    """FastLED draws the colour once per fade from the same slow counter as
    the density gate, so a bulb never changes hue mid-fade. With a two-colour
    gradient and no incandescent cooling, every lit pixel's hue must sit at
    one end or the other of the ramp, never walking between frames."""
    run = H.drive("twinkle",
                  dict(H.TWINKLE, density=1.0, incandescent=0.0,
                       gradient="linear-gradient(90deg, #ff0000 0%, #00ff00 100%)"),
                  H.STRING, seconds=4.0)
    eff = run.effect
    hues = []
    for _ in range(40):
        frame = run.step(1)[0]
        lit = frame.max(axis=1) > H.LIT_THRESHOLD
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio = frame[:, 0] / np.maximum(frame.max(axis=1), 1e-9)
        hues.append(np.where(lit, ratio, np.nan))
    hues = np.asarray(hues)
    # a bulb that stayed lit across the window kept the same red/peak ratio
    held = ~np.isnan(hues).any(axis=0)
    assert held.sum() > 20
    assert float(np.nanmax(np.nanstd(hues[:, held], axis=0))) < 0.02


# ── 7. it never produces a bad frame ────────────────────────────────────────

def test_a_long_drive_stays_finite_and_in_range():
    run = H.drive("twinkle",
                  dict(H.TWINKLE, clump_size=3.0, gap_size=6.0,
                       background_color="#ff0000", background_brightness=0.07,
                       background_mode="overwrite"),
                  H.DENSE, seconds=60.0, settle=0.0)
    stack = np.stack(run.frames)
    assert np.isfinite(stack).all()
    assert stack.min() >= 0.0 and stack.max() <= 255.0


def test_a_colour_set_change_repaints_without_recreating_the_effect():
    """The colour set writes `gradient` on the live effect. `color_blend` is
    declared False so the write updates IN PLACE (fx/facade.py recreates the
    effect on a colour key otherwise, which would re-roll every bulb's
    clock), and nothing caches the sampled colours."""
    run = H.drive("twinkle",
                  dict(H.TWINKLE, density=1.0, incandescent=0.0,
                       gradient="linear-gradient(90deg, #00ff00 0%, #00ff00 100%)"),
                  H.STRING, seconds=3.0)
    assert run.effect._config["color_blend"] is False
    phase = float(run.effect._phase)
    green = run.frames[-1]
    assert green[:, 1].max() > 100 and green[:, 0].max() < 1

    run.patch(gradient="linear-gradient(90deg, #ff0000 0%, #ff0000 100%)")
    red = run.step(1)[0]
    assert red[:, 0].max() > 100 and red[:, 1].max() < 1
    assert float(run.effect._phase) > phase        # same instance, still running


# ── 8. a stored 0.36 is clamped on load, not rejected ───────────────────────
# (the Admiral, 2026-12-07: twinkle rate dropped to 1/4 of the old ceiling.
# Same mechanism, and same reason, as spectra/models/scene.py's
# RADIAL_BASE_ROTATION_MAX / test_radial_base_rotation.py.)

def test_a_scene_authored_above_the_old_ceiling_is_clamped_on_load():
    from spectra.models.scene import SceneV2, TWINKLE_RATE_MAX

    assert TWINKLE_RATE_MAX == 0.1125  # 0.45 before 2026-12-07
    scene = SceneV2(
        name="Old Holiday Twinkle backup",
        devices=[{
            "target_kind": "virtual",
            "target": "holiday-strip",
            "effect_type": "twinkle",
            "params": {"rate": 0.36, "density": 0.55},
        }],
    )
    dev = scene.devices[0]
    assert dev.params["rate"] == pytest.approx(TWINKLE_RATE_MAX, rel=1e-9)
    # an in-range value must survive untouched
    assert dev.params["density"] == 0.55


def test_an_effect_step_variant_above_the_old_ceiling_is_clamped_on_load():
    from spectra.models.scene import SceneV2, TWINKLE_RATE_MAX

    scene = SceneV2(
        name="Old Holiday Twinkle with a step",
        devices=[{
            "target_kind": "virtual",
            "target": "holiday-strip",
            "effect_type": "retro_chase",
            "params": {},
            "effect_steps": [{
                "threshold": 0.7,
                "effect_type": "twinkle",
                "params": {"rate": 0.36},
            }],
        }],
    )
    step = scene.devices[0].effect_steps[0]
    assert step.params["rate"] == pytest.approx(TWINKLE_RATE_MAX, rel=1e-9)
