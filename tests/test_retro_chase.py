"""RETRO CHASE (fx/effects/retro_chase.py) — it must stutter, not slide.

The Admiral, 2026-12-01: "In addition to twinkle, I want a retro chase,
similar to old school christmas lights." Then, on the first draft,
2026-12-01: "It must not move smoothly. It stutters across in blocks,
slowly: discrete steps, block by block." And on the dense strips,
2026-12-06: "The chase DOES run on the dense strips, treated differently."

THE STUTTER IS THE SPECIFICATION, so it is the first thing held here, twice
over: once white-box on the step counter, and once black-box on the pixels
alone — the lit set may only take integer positions, hold still for a whole
step, and then jump by exactly one bulb.

The second bar is the one the first draft failed on: THE TAIL MUST NOT REACH
THE NEXT STEP. The switch-off is an exponential approach to the dull glow, so
a bulb is still visible for about 3.9x `decay_ms`, not one — a 90 ms tail is
seen for 354 ms. At the default 2 steps a second that leaves a real dark
beat; at 150 ms it bridges, and the stutter reads as a slide. Both directions
are asserted, so the guard cannot quietly stop being true.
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
from fx.effects import retro_chase as chase_module  # noqa: E402
import holiday_harness as H  # noqa: E402

REGISTRY = json.loads((ROOT / "config" / "effect_params.json").read_text())
ENTRY = REGISTRY["effects"]["retro_chase"]
SCHEMA = chase_module.RetroChase.schema()({})

FULL = 0.95 * 255.0


def _steps_and_frames(run, n):
    """n more frames, with the effect's own step counter beside each."""
    steps, frames = [], []
    for _ in range(n):
        frames.append(run.step(1)[0])
        steps.append(int(run.effect._step))
    return np.array(steps), frames


def _brightest(frame):
    """The index of the brightest pixel — where the light IS, with no
    threshold to argue about. Ties go to the lower index, so at the one frame
    where a rising bulb has not yet passed the bulb it replaced this reads as
    the old position: a consistent one-frame lag, never a half-bulb move."""
    return int(np.argmax(frame.max(axis=1)))


# ── the partition ───────────────────────────────────────────────────────────

def test_it_is_structurally_incapable_of_reacting_to_music():
    from fx.effects.audio import AudioReactiveEffect
    from fx.effects import strip_phase

    cls = chase_module.RetroChase
    assert not issubclass(cls, AudioReactiveEffect)
    assert not issubclass(cls, strip_phase.StripPhase)
    assert not hasattr(cls, "audio_data_updated")
    for name in ("STRIP_PHASE_EFFECTS", "PHASE_EFFECTS", "LULL_DARK_EFFECTS",
                 "FLARE_PUNCH_EFFECTS", "ONE_COLOUR_EFFECTS",
                 "ENERGY_FED_EFFECTS", "DROP_INTENSITY_EFFECTS"):
        assert "retro_chase" not in getattr(device_model, name), name
    assert REGISTRY["morph"]["supported_effects"].count("retro_chase") == 0
    assert "phase" not in SCHEMA and "phase_progress" not in SCHEMA
    assert device_model.STRIP_PHASE_EXCEPTIONS["retro_chase"].strip()


# ── the registry, and the motion scale ──────────────────────────────────────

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
        if meta.get("type") == "numeric":
            assert meta["min"] <= meta["default"] <= meta["max"], name


def test_exactly_one_param_carries_motion_and_his_hook_lands_on_two_steps():
    """The holiday strip's Standard house hook is motion 0.8, and house
    lighting maps it linearly into this param's registry range
    (spectra/services/house.py::_apply_motion). 0..2.5 puts that hook on
    exactly 2.0 steps a second — the pace his correction asked for. A wider
    max would make his existing mode strobe without anyone editing a scene."""
    motion = [p for p, m in ENTRY["params"].items() if m.get("motion")]
    assert motion == ["step_hz"]
    assert device_model.motion_param_for("retro_chase") == "step_hz"
    meta = ENTRY["params"]["step_hz"]
    assert meta["min"] + 0.8 * (meta["max"] - meta["min"]) == pytest.approx(
        2.0, rel=1e-9)
    assert (meta["min"], meta["max"]) == (chase_module.STEP_HZ_MIN,
                                          chase_module.STEP_HZ_MAX)


def test_the_params_the_editor_shows_link_their_help_topics():
    topics = {p: m.get("help_topic") for p, m in ENTRY["params"].items()}
    for p in ("step_hz", "channels", "groups_lit", "color_repeat", "rise_ms",
              "decay_ms", "floor", "incandescent"):
        assert topics[p] == "holiday-retro-chase", p
    for p in ("clump_size", "gap_size", "background_brightness"):
        assert topics[p] == "holiday-clump-gap", p


# ── THE STUTTER ─────────────────────────────────────────────────────────────

def test_the_step_counter_only_ever_takes_whole_positions():
    """White-box: `int(phase) % channels`, never a lerp between two steps."""
    run = H.drive("retro_chase", dict(H.CHASE), H.STRING, seconds=3.0)
    steps, _ = _steps_and_frames(run, 360)               # 6 s at 60 fps
    assert sorted(set(steps.tolist())) == [0, 1, 2, 3]
    changes = np.flatnonzero(np.diff(steps) != 0)
    # one change every 1/step_hz, and every change is one block forward
    assert sorted(set(np.diff(changes).tolist())) == [30]
    assert set(((steps[changes + 1] - steps[changes]) % 4).tolist()) == {1}


def test_the_lit_set_holds_still_for_a_whole_step_and_then_jumps_one_bulb():
    """Black-box, on the pixels alone — the bar his correction asks for. The
    brightest bulb's position takes only whole-bulb values, holds for the
    whole of each step, and moves exactly one bulb at the boundary. Nothing
    anywhere moves by part of a bulb."""
    run = H.drive("retro_chase", dict(H.CHASE), H.STRING, seconds=3.0)
    _, frames = _steps_and_frames(run, 360)
    pos = np.array([_brightest(f) for f in frames])
    assert sorted(set(pos.tolist())) == [0, 1, 2, 3]     # whole bulbs only
    changes = np.flatnonzero(np.diff(pos) != 0)
    assert sorted(set(np.diff(changes).tolist())) == [30]
    assert set(((pos[changes + 1] - pos[changes]) % 4).tolist()) == {1}
    # and between two boundaries the light does not move at all
    for a, b in zip(changes[:-1], changes[1:]):
        assert len(set(pos[a + 1:b + 1].tolist())) == 1


def test_reverse_walks_the_other_way_and_stutters_just_the_same():
    run = H.drive("retro_chase", dict(H.CHASE, reverse=True), H.STRING,
                  seconds=2.0)
    steps, frames = _steps_and_frames(run, 240)
    changes = np.flatnonzero(np.diff(steps) != 0)
    assert sorted(set(np.diff(changes).tolist())) == [30]
    assert set(((steps[changes + 1] - steps[changes]) % 4).tolist()) == {3}


@pytest.mark.parametrize("step_hz,frames_per_step", [(1.0, 60), (2.0, 30)])
def test_the_step_rate_is_the_step_rate(step_hz, frames_per_step):
    run = H.drive("retro_chase", dict(H.CHASE, step_hz=step_hz), H.STRING,
                  seconds=2.0)
    steps, _ = _steps_and_frames(run, frames_per_step * 6)
    changes = np.flatnonzero(np.diff(steps) != 0)
    assert sorted(set(np.diff(changes).tolist())) == [frames_per_step]


def test_standing_still_is_a_legitimate_setting():
    """step 0 is a string of lights that does not chase — what a calm house
    mode's own motion hook of 0 asks for, and it must not divide by zero or
    drift."""
    run = H.drive("retro_chase", dict(H.CHASE, step_hz=0.0), H.STRING,
                  seconds=2.0)
    steps, frames = _steps_and_frames(run, 180)
    assert set(steps.tolist()) == {0}
    assert H.frame_delta(frames[30], frames[-1]) < 1.0


# ── THE TAIL MUST NOT REACH THE NEXT STEP ───────────────────────────────────

def _trail_frames(run):
    """How many frames a bulb's LEVEL stays above the visible threshold after
    its channel switches off, measured from a settled step boundary.

    The level, not the pixel: what is on screen dims faster still, because
    the amber cooling pulls a green bulb's peak channel down as it dies. The
    level is the mechanism `decay_ms` controls, and the one the registry note
    and the help page quote a formula for.
    """
    edge = H.LIT_THRESHOLD / 255.0
    prev, changes, bulb = int(run.effect._step), 0, None
    while changes < 2 and run.effect._phase < 1e4:
        run.step(1)
        now = int(run.effect._step)
        if now != prev:
            changes += 1
            if changes == 2:
                # with clump 1 bulb i is on channel i % channels, so the bulb
                # at the index of the step just left is one that was lit
                bulb = prev
            prev = now
    assert bulb is not None
    count = 0
    while float(run.effect._level[bulb]) > edge and count < 600:
        run.step(1)
        count += 1
    return count


@pytest.mark.parametrize("decay_ms,bridges", [(30.0, False), (90.0, False),
                                              (150.0, True)])
def test_the_incandescent_tail_dies_before_the_next_step_at_the_defaults(
        decay_ms, bridges):
    """The defect he reported, as a bar in both directions. The tail is an
    exponential approach to the dull glow, so a bulb stays above the visible
    threshold for about 3.9 x decay_ms, not one: 90 ms for 354 ms, which fits
    inside a 500 ms step with a dark beat to spare, while 150 ms lasts 590 ms
    and is still alight when the next step arrives — the slide."""
    run = H.drive("retro_chase", dict(H.CHASE, decay_ms=decay_ms), H.STRING,
                  seconds=3.0)
    seen = _trail_frames(run)
    step_frames = 30                               # 2.0 steps/s at 60 fps
    assert (seen >= step_frames) is bridges, (decay_ms, seen)
    # ... and the formula the registry note and the help page quote agrees
    # with what the render actually does, within a frame
    predicted = H.trail_visible_s(decay_ms, H.CHASE["floor"]) * 60.0
    assert abs(seen - predicted) <= 2.0, (seen, predicted)


def test_at_the_defaults_there_is_a_visible_dark_beat_between_steps():
    """What the eye gets at `step 2.0 / tail 90 ms`: the bulb that just
    switched off is visibly out well before the next step, so the chase reads
    as a jump, a trail, then darkness — not a smear. (On screen it goes dark
    sooner than the level does, because the amber cooling pulls the peak
    channel down too.)"""
    run = H.drive("retro_chase", dict(H.CHASE), H.STRING, seconds=3.0)
    steps, frames = _steps_and_frames(run, 240)
    changes = np.flatnonzero(np.diff(steps) != 0)
    boundary = int(changes[1]) + 1
    bulb = _brightest(frames[boundary - 1])
    window = [f[bulb].max() for f in frames[boundary:boundary + 30]]
    dark = [v for v in window if v <= H.LIT_THRESHOLD]
    assert len(dark) >= 10, window          # a third of the step, at least
    assert window[-1] <= H.LIT_THRESHOLD    # out before the next step


# ── what a chase looks like ─────────────────────────────────────────────────

@pytest.mark.parametrize("channels,share", [(2.0, 0.5), (4.0, 0.25),
                                            (8.0, 0.125)])
def test_one_bulb_in_every_channels_is_lit_at_a_time(channels, share):
    run = H.drive("retro_chase", dict(H.CHASE, channels=channels), H.STRING,
                  seconds=3.0)
    _, frames = _steps_and_frames(run, 120)
    full = np.mean([(f.max(axis=1) >= FULL).mean() for f in frames])
    assert full == pytest.approx(share, abs=0.02)


def test_changing_channels_live_takes_effect_in_both_directions():
    """A regression: each bulb's channel used to be worked out once when the
    string was laid out, and `channels` can change on its own — a write that
    touches neither the clump nor the gap. RAISING it then did nothing at all
    (the string kept the old, denser channel count) while lowering it
    happened to be caught. He tunes this slider live at the gate, so it has
    to answer both ways."""
    run = H.drive("retro_chase", dict(H.CHASE, channels=4.0), H.STRING,
                  seconds=3.0)
    for channels, share in ((8.0, 0.125), (2.0, 0.5), (4.0, 0.25)):
        run.patch(channels=channels)
        frame = run.step(20)[-1]
        assert float(np.mean(frame.max(axis=1) >= FULL)) == pytest.approx(
            share, abs=0.02), channels


def test_the_dull_glow_stays_under_the_visible_threshold_and_zero_is_black():
    """0.06 warms the string between steps without counting as lit (20/255);
    0 is true black, for a scene that wants the gaps gone."""
    glow = H.drive("retro_chase", dict(H.CHASE, floor=0.06), H.STRING,
                   seconds=3.0)
    _, frames = _steps_and_frames(glow, 60)
    unlit = [f.max(axis=1)[f.max(axis=1) < FULL] for f in frames]
    settled = np.concatenate(unlit)
    assert settled.min() > 0.0                       # not black
    assert np.percentile(settled, 50) < H.LIT_THRESHOLD

    dark = H.drive("retro_chase", dict(H.CHASE, floor=0.0), H.STRING,
                   seconds=3.0)
    _, frames = _steps_and_frames(dark, 60)
    # at the end of a step the unlit bulbs have reached black — an
    # exponential approach, so "black" is below one 8-bit level, not a
    # literal 0.0
    tail = frames[-1].max(axis=1)
    assert float(tail[tail < FULL].min()) < 0.5


def test_a_bulbs_colour_is_fixed_and_comes_from_the_colour_set():
    """His own question answered — "set by the color set, no?" — and the
    mechanism: the chase samples the active set's gradient across
    `color_repeat` bulbs and holds each bulb's colour. A bulb's hue never
    changes; only which bulbs are lit does."""
    run = H.drive("retro_chase",
                  dict(H.CHASE, incandescent=0.0, color_repeat=2.0,
                       gradient="linear-gradient(90deg, #ff0000 0%, #00ff00 100%)"),
                  H.STRING, seconds=3.0)
    _, frames = _steps_and_frames(run, 120)
    # bulb 0 is the gradient's first colour and bulb 1 its last, always
    reds, greens = [], []
    for frame in frames:
        # the COLOUR, not the level: a bulb's level moves (it warms up and
        # it dies), and what must never move is which colour it wears
        if frame[0].max() >= FULL:
            reds.append(frame[0] / frame[0].max())
        if frame[1].max() >= FULL:
            greens.append(frame[1] / frame[1].max())
    assert reds and greens
    assert np.allclose(np.std(np.stack(reds), axis=0), 0.0, atol=1e-6)
    assert np.allclose(np.std(np.stack(greens), axis=0), 0.0, atol=1e-6)
    assert reds[0][0] == 1.0 and reds[0][1] == 0.0        # red stayed red
    assert greens[0][1] == 1.0 and greens[0][0] == 0.0    # green stayed green


def test_one_colour_repeat_is_a_single_colour_chase():
    """Christmas Classic is one solid green, and that is a legitimate retro
    string: only the motion moves."""
    run = H.drive("retro_chase",
                  dict(H.CHASE, incandescent=0.0, color_repeat=1.0,
                       gradient="linear-gradient(90deg, #ff0000 0%, #00ff00 100%)"),
                  H.STRING, seconds=3.0)
    frame = run.step(10)[-1]
    lit = frame[frame.max(axis=1) >= FULL]
    assert lit.size
    direction = lit / lit.max(axis=1, keepdims=True)
    assert np.allclose(direction.std(axis=0), 0.0, atol=1e-6)


def test_a_colour_set_change_repaints_without_recreating_the_effect():
    run = H.drive("retro_chase",
                  dict(H.CHASE, incandescent=0.0, color_repeat=1.0,
                       gradient="linear-gradient(90deg, #00ff00 0%, #00ff00 100%)"),
                  H.STRING, seconds=3.0)
    assert run.effect._config["color_blend"] is False
    phase = float(run.effect._phase)
    assert run.frames[-1][:, 1].max() > 100
    run.patch(gradient="linear-gradient(90deg, #ff0000 0%, #ff0000 100%)")
    red = run.step(1)[0]
    assert red[:, 0].max() > 100 and red[:, 1].max() < 1
    assert float(run.effect._phase) > phase


# ── the phase is integrated ─────────────────────────────────────────────────

def test_a_step_rate_change_moves_the_pattern_by_nothing_at_all():
    """The Melt speed-glide bug as a bar: a house mode glides this param, so
    a write must change the rate from here on and nothing else. On a HARD
    stepping effect a rescaled phase would not merely sweep — it would
    teleport the lit set."""
    run = H.drive("retro_chase", dict(H.CHASE, step_hz=0.5), H.STRING,
                  seconds=4.0)
    before, step_before = float(run.effect._phase), int(run.effect._step)
    run.patch(step_hz=2.0)
    assert run.effect._config["step_hz"] == 2.0
    assert float(run.effect._phase) == before
    assert int(run.effect._step) == step_before       # no teleport
    run.step(1)
    assert float(run.effect._phase) == pytest.approx(before + 2.0 * run.dt,
                                                     rel=1e-9)


def test_a_clump_change_keeps_the_phase_and_does_not_flash():
    """Re-laying the string on a live settings change must not restart the
    chase: the phase runs on, the bulbs that survive keep their levels, and
    the strip does not blink."""
    run = H.drive("retro_chase", dict(H.CHASE, clump_size=1.0, gap_size=0.0),
                  H.DENSE, seconds=3.0)
    eff = run.effect
    phase, nb = float(eff._phase), eff._nb
    before = np.array(eff._level, copy=True)

    # the carry-over itself: a re-lay keeps every surviving bulb's level
    # rather than dropping the string back to the dull glow
    eff._clump, eff._gap = 3.0, 6.0
    eff._rebuild(eff.pixel_count)
    assert eff._nb < nb
    assert np.array_equal(eff._level, before[:eff._nb])
    assert float(eff._phase) == phase

    # ... and through the real write path the strip keeps running, no blink
    run.patch(clump_size=3.0, gap_size=6.0)
    frame = run.step(1)[0]
    assert float(eff._phase) > phase
    # the re-laid bulbs are mid-ramp, not dark: no blink to black
    assert float(frame.max()) > 0.5 * 255.0


# ── his answer: the chase runs on the dense strips too ──────────────────────

def test_the_dense_strips_run_the_same_chase_through_the_bulb_model():
    """2026-12-06: "The chase DOES run on the dense strips, treated
    differently: add two settings, clump size and gap size." Treated
    differently means two numbers on the scene entry, NOT a second effect:
    the cadence is identical and only the bulbs change size and spacing."""
    string = H.drive("retro_chase", dict(H.CHASE, clump_size=1.0, gap_size=0.0),
                     H.STRING, seconds=3.0)
    dense = H.drive("retro_chase", dict(H.CHASE, clump_size=3.0, gap_size=6.0),
                    H.DENSE, seconds=3.0)
    s_steps, s_frames = _steps_and_frames(string, 240)
    d_steps, d_frames = _steps_and_frames(dense, 240)
    assert np.array_equal(s_steps, d_steps)           # the same stutter
    # one bulb in four is lit on both, and on the dense strip a lit bulb is
    # three LEDs wide with six dark between bulbs
    lit = d_frames[-1].max(axis=1) >= FULL
    runs = np.diff(np.flatnonzero(np.diff(np.r_[0, lit.view(np.int8), 0])))
    assert set(runs[::2].tolist()) == {3}             # three LEDs per bulb
    assert H.lights_per_metre(d_frames, H.DENSE) < H.lights_per_metre(
        s_frames, H.STRING)


def test_the_gap_costs_light_on_the_chase_too():
    base = H.drive("retro_chase", dict(H.CHASE, clump_size=3.0, gap_size=0.0),
                   H.DENSE, seconds=3.0)
    gapped = H.drive("retro_chase", dict(H.CHASE, clump_size=3.0, gap_size=6.0),
                     H.DENSE, seconds=3.0)
    assert H.luminance(gapped.frames) == pytest.approx(
        H.luminance(base.frames) / 3.0, rel=0.08)


# ── it never produces a bad frame ───────────────────────────────────────────

def test_a_long_drive_stays_finite_and_in_range():
    run = H.drive("retro_chase",
                  dict(H.CHASE, clump_size=3.0, gap_size=6.0,
                       background_color="#ff0000", background_brightness=0.07,
                       background_mode="overwrite"),
                  H.DENSE, seconds=60.0, settle=0.0)
    stack = np.stack(run.frames)
    assert np.isfinite(stack).all()
    assert stack.min() >= 0.0 and stack.max() <= 255.0
