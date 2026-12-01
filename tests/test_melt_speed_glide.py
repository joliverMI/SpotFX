"""MELT'S PHASE ACROSS A `speed` CHANGE (fx/effects/melt.py).

The Admiral, 2026-12-01: "The melt effect speeds up wildly during these
transitions for some reason, perhaps it is trying to blend. It happens when I
change house modes."

It was a blend — the `speed` blend, not the colour one. A house mode glides
each hooked virtual's motion param over its `glide_s`
(spectra/services/house.py::_apply_motion; melt's motion param is `speed`,
~150 distinct values through the tween), the scene is KEPT so the melt
instance is not re-created, and melt rendered its phase as the PRODUCT
`timestep * speed` with `timestep` the whole accumulated clock since
on_activate. Re-scaling that clock mid-glide swept the pattern at
`uptime * d(speed)/dt * 5 / 65.536e9` cycles per second — proportional to
UPTIME: 183x the resting rate after an hour, past the frame rate (a strobe)
after eight.

What is proven here, on the real vendored render path (Effect._render ->
_advance_tweens -> Melt.render_hsv) with exactly the writes his live executor
logged, against `scripts/check_melt_speed_glide.py`'s rig:

- THE PHASE RATE NO LONGER DEPENDS ON UPTIME: through a glide at 8 h of
  uptime it is within MAX_GLIDE_RATIO of the resting rate, on every one of
  his live melt virtuals' writes.
- NO STROBE: the median consecutive-frame correlation stays >= MIN_CORR
  through those glides.
- THE RIG REPRODUCES THE BUG: the pre-fix melt still shows the uptime-
  dependent speed-up, so these bars cannot pass vacuously.
- BYTE IDENTITY: a melt whose `speed` never moves renders exactly what it
  rendered before the fix, with audio reactivity flowing.
- THE RE-ANCHOR IS EXACT AND BOUNDED: its modulus is a whole number of both
  t1's and t2's periods (so wrapping moves neither phase), and `timestep`
  stays bounded across many speed changes.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from fx import headless  # noqa: E402
from fx.effects import melt as melt_module  # noqa: E402

import check_melt_speed_glide as rig  # noqa: E402

# 8 h of uptime: the worst measured case (x5184 before the fix) and the one
# the house really reaches, since a melt-strip scene kept across mode changes
# accumulates for as long as spectra.service has been up.
LONG_UPTIME_S = rig.LONG_UPTIME_S


def _run(coro):
    headless.silence_audio()
    return asyncio.run(coro)


@pytest.fixture(scope="module")
def live_glides():
    """Each of his live melt writes, measured at 8 h of uptime."""
    async def go():
        return [await rig.run_case(uptime_s=LONG_UPTIME_S, **case)
                for case in rig.LIVE_CASES]
    return _run(go())


@pytest.fixture(scope="module")
def pre_fix_glides():
    async def go():
        return [await rig.run_case(uptime_s=LONG_UPTIME_S, pre_fix=True,
                                   **case)
                for case in rig.LIVE_CASES]
    return _run(go())


def test_a_mode_glide_does_not_sweep_faster_with_uptime(live_glides):
    """THE FIX: the glide's phase rate is the resting rate, at 8 h of
    uptime, for every live melt write."""
    for r in live_glides:
        assert r["ratio"] <= rig.MAX_GLIDE_RATIO, (
            f"{r['name']}: the glide sweeps x{r['ratio']:.0f} the resting "
            f"rate ({r['glide_rate']:.3f} vs {r['rest_rate']:.4f} c/s) at "
            f"{LONG_UPTIME_S}s of uptime")


def test_a_mode_glide_does_not_strobe(live_glides):
    """NO STROBE: consecutive frames stay correlated through the glide."""
    for r in live_glides:
        assert r["glide_corr"] >= rig.MIN_CORR, (
            f"{r['name']}: frame correlation {r['glide_corr']:.3f} through "
            f"the glide, want >= {rig.MIN_CORR}")
        assert r["glide_flicker"] <= max(1.0, r["rest_flicker"] * 3.0), (
            f"{r['name']}: per-frame pixel change rose "
            f"{r['rest_flicker']:.2f} -> {r['glide_flicker']:.2f}")


def test_the_pre_fix_melt_still_shows_what_he_reported(pre_fix_glides):
    """The rig is not measuring nothing: without the re-anchor the same
    writes still sweep the pattern hundreds of times too fast and
    decorrelate the frames."""
    for r in pre_fix_glides:
        assert r["ratio"] >= rig.MIN_PRE_FIX_RATIO, (
            f"{r['name']}: pre-fix melt only x{r['ratio']:.0f} at "
            f"{LONG_UPTIME_S}s — the rig no longer reproduces the bug")
        assert r["glide_corr"] < rig.MIN_CORR


@pytest.mark.parametrize("uptime_s", [60, 3600])
def test_a_melt_at_constant_speed_is_byte_identical(uptime_s):
    """HIS SETTLED LOOK IS UNTOUCHED: with `speed` never written, every
    rendered frame is exactly the pre-fix frame — bass flowing, so the
    reactivity term is exercised too."""
    lows = np.random.default_rng(11).random(97) * 0.4

    async def go():
        after = await rig.identity_frames(uptime_s, lows=lows, pre_fix=False)
        before = await rig.identity_frames(uptime_s, lows=lows, pre_fix=True)
        return after, before

    after, before = _run(go())
    worst = float(np.abs(after.astype(float) - before.astype(float)).max())
    assert np.array_equal(after, before), (
        f"constant-speed melt moved at {uptime_s}s of uptime: max |diff| "
        f"{worst:.3e} / 255")


@pytest.mark.parametrize("speed", [0.001, 0.01, 0.08, 0.12, 0.8, 1.0])
def test_the_re_anchor_modulus_moves_neither_phase(speed):
    """THE MODULUS IS EXACT, NOT A FUDGE: render_hsv wraps `timestep` at
    2 * _conversion_factor / speed, which is a whole number of both t1's
    (speed * 5) and t2's (speed * 6.5) periods — 10 and 13 — so wrapping
    there leaves both rendered phases where they are."""
    conv = melt_module.HSVEffect._conversion_factor
    wrap = 2.0 * conv / speed
    for modifier, expected in ((speed * 5.0, 10), (speed * 6.5, 13)):
        period = conv / modifier
        assert wrap / period == pytest.approx(expected, rel=1e-12)
        # ... and therefore the rendered phase is unchanged by the wrap.
        for timestep in (wrap * 0.37, wrap * 1.9, wrap * 123.4):
            assert (timestep % wrap) * modifier / conv % 1.0 == pytest.approx(
                timestep * modifier / conv % 1.0, abs=1e-9)


def test_many_speed_changes_leave_the_clock_bounded():
    """THE WRAP IS CLOSED UNDER THE RESCALE (L_prev * prev/speed == L_new),
    so a melt flipped between modes all day keeps `timestep` small enough
    for float64 to still see a nanosecond increment."""
    conv = melt_module.HSVEffect._conversion_factor
    timestep = 5523e9      # his real live uptime in ns
    prev = 0.12
    for speed in [0.1, 0.12, 0.01, 0.8, 0.08, 0.12] * 40:
        if speed != prev:
            timestep = (timestep * prev / speed) % (2.0 * conv / speed)
            prev = speed
        timestep += 33e6   # a frame at 30 fps
        assert timestep < 2.0 * conv / min(speed, prev) + 1e9
    # a 30 fps frame is still representable at this magnitude
    assert (timestep + 33e6) != timestep
