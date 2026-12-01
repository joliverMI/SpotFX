#!/usr/bin/env python3
"""MELT'S PHASE ACROSS A `speed` CHANGE, measured (fx/effects/melt.py).

The Admiral, 2026-12-01: "The melt effect speeds up wildly during these
transitions for some reason, perhaps it is trying to blend. It happens when I
change house modes."

He was right, and it was a blend — the `speed` blend, not the colour one. A
house mode glides each hooked virtual's motion param over its `glide_s`
(spectra/services/house.py::_apply_motion, ~150 distinct values through the
tween; for melt that param is `speed`), the scene is KEPT across the mode
change, and melt renders its phase as the PRODUCT `timestep * speed` where
`timestep` is the whole accumulated clock since on_activate. Re-scaling that
clock mid-flight swept the pattern at

    uptime * d(speed)/dt * 5 / 65.536e9    cycles per second

i.e. proportional to how long the melt had been running: 183x the resting rate
after an hour, past the frame rate (a strobe) after eight. The fix re-anchors
the clock when `speed` changes so the phase is an INTEGRAL of speed.

This runs the real vendored render path (Effect._render -> _advance_tweens ->
Melt.render_hsv) on an fx.headless dummy strip with exactly the writes the
live executor logged for his 11:24:34 Standard->Evening flip, at uptimes from
1 minute to 8 hours, and holds melt to three rules:

  1. BYTE IDENTITY at constant speed — a melt whose speed never moves renders
     exactly what it rendered before the fix (the pre-fix melt is this module's
     `MeltPreFix`: today's render_hsv with the re-anchor neutralized, which is
     the pre-fix arithmetic verbatim).
  2. NO UPTIME DEPENDENCE — the phase rate during the glide is within
     MAX_GLIDE_RATIO of the resting rate even at 8 h of uptime.
  3. NO STROBE — the median consecutive-frame correlation stays >= MIN_CORR
     through the glide.

and checks the rig itself is measuring something: the pre-fix melt must still
show the uptime-dependent speed-up it was reported for.

Offline only: fx.headless dummy devices and a fake clock, no live access.

    .venv/bin/python scripts/check_melt_speed_glide.py
    .venv/bin/python scripts/check_melt_speed_glide.py --quick
"""
from __future__ import annotations

import argparse
import asyncio
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fx import headless  # noqa: E402
from fx.effects import melt as melt_module  # noqa: E402

CONV = 65.536e9      # fx/effects/hsv_effect.py:44 — ns per sawtooth at mod 1

# A glide may not sweep the pattern faster than this multiple of the resting
# rate. It was 183x at his real live uptime and 5184x at 8 h before the fix;
# 2.0 leaves room for the resting rate itself drifting with the speed target
# (0.12 -> 0.01 lowers the resting rate tenfold by the end of the glide, so
# the ratio against the START rate cannot be pinned at exactly 1).
MAX_GLIDE_RATIO = 2.0
# Median consecutive-frame correlation through the glide. A slow melt sits at
# 1.000; it fell to -0.11 before the fix, which is the definition of a strobe.
MIN_CORR = 0.99
# What the pre-fix melt must still show at 8 h, so a rig that measures nothing
# cannot pass this file.
MIN_PRE_FIX_RATIO = 50.0

LONG_UPTIME_S = 8 * 3600


class _NeverDifferent(float):
    """Compares equal to every speed, so the re-anchor branch never fires."""

    def __eq__(self, other):  # noqa: D105
        return True

    def __ne__(self, other):  # noqa: D105
        return False

    __hash__ = float.__hash__


class MeltPreFix(melt_module.Melt):
    """Melt as it was BEFORE the re-anchor fix. Neutralizing `_phase_speed`
    makes the re-anchor branch dead code, and the rest of render_hsv is the
    pre-fix body unchanged — so this renders the pre-fix melt exactly, for
    any input, without pinning a copy of the old source."""

    @property
    def _phase_speed(self):
        return _NeverDifferent(0.0)

    @_phase_speed.setter
    def _phase_speed(self, value):
        pass


class NsShim:
    """Stand in for melt.py's module-level `time` so Melt's own time.time_ns()
    marches with the harness FakeClock (which drives timeit.default_timer,
    i.e. Effect.passed and the param tween's elapsed). Without this the two
    clocks disagree and a run is not reproducible."""

    def __init__(self, clock):
        self._clock = clock

    def time_ns(self):
        return int(round(self._clock.now * 1e9))


def _spy_time(eff):
    """Record the UNWRAPPED phase the effect actually renders, whatever
    formula it uses: wrap HSVEffect.time and keep (modifier, timestep) of the
    first call each frame (melt's t1). Version agnostic, so a patched and an
    unpatched melt are measured identically, and unwrapped so the rate reads
    without frame-rate aliasing."""
    seen = []
    bound = eff.time

    def spy(modifier=1.0, timestep=None):
        value = bound(modifier, timestep)
        step = eff._dt if timestep is None else timestep
        seen.append(step * modifier / CONV)
        return value

    eff.time = spy
    return seen


def _flicker(frames):
    """Mean per-frame absolute pixel change, 0-255."""
    stack = np.stack(frames).astype(float)
    return float(np.abs(np.diff(stack, axis=0)).mean())


def _corr(frames):
    """Median correlation between consecutive frames. ~1 = a slow melt; near
    or below 0 = decorrelated frame to frame, i.e. the strip is strobing."""
    flat = np.stack(frames).astype(float).reshape(len(frames), -1)
    out = []
    for i in range(len(flat) - 1):
        a, b = flat[i], flat[i + 1]
        if a.std() < 1e-9 or b.std() < 1e-9:
            continue
        out.append(float(np.corrcoef(a, b)[0, 1]))
    return float(np.median(out)) if out else float("nan")


async def run_case(
    name,
    *,
    pixels,
    fps,
    uptime_s,
    speed_from,
    speed_to=None,
    glide_s=5.0,
    reactivity=0.3,
    pre_fix=False,
    measure_s=None,
    warm_dt=None,
    lows=None,
):
    """Age a melt instance to `uptime_s`, measure it at rest, then emit
    exactly the write _apply_motion emits (one numeric `speed` glide) and
    measure it through the glide. With `speed_to=None` nothing is written —
    the constant-speed control."""
    warm_dt = warm_dt if warm_dt is not None else max(0.5, uptime_s / 15000.0)
    measure_s = measure_s if measure_s is not None else glide_s + 2.0
    dt = 1.0 / fps
    tag = f"melt-{abs(hash((name, pre_fix))) % 10 ** 8}"
    with tempfile.TemporaryDirectory() as tmp:
        host = await headless.start_headless_host(
            str(Path(tmp) / tag), pixel_count=pixels, rows=1, device_id=tag)
        clock_cm = headless.fake_clock()
        clock = clock_cm.__enter__()
        real_time = melt_module.time
        melt_module.time = NsShim(clock)
        try:
            virtual = host.virtuals.get(tag)
            eff = headless.attach_effect(host, virtual, "melt", {
                "speed": speed_from, "reactivity": reactivity,
                "dark_floor": 0.0, "blur": 1, "flip": False,
                "brightness": 1.0,
            })
            if pre_fix:
                eff.__class__ = MeltPreFix

            def _bass(i):
                if lows is not None:
                    eff._lows_power = float(lows[i % len(lows)])

            # WARM-UP: age the instance. No tween in flight, so a coarse dt
            # accumulates the identical `timestep` while lows_power is 0.
            for i in range(max(1, int(uptime_s / warm_dt))):
                clock.advance(warm_dt)
                _bass(i)
                eff._render()
            aged_timestep = float(eff.timestep)

            # AT REST: the look he sees while the mode is settled.
            seen = _spy_time(eff)
            rest_phase, rest_frames = [], []
            for i in range(int(2.0 * fps)):
                clock.advance(dt)
                _bass(i)
                seen.clear()
                eff._render()
                rest_phase.append(seen[0])
                rest_frames.append(np.array(eff.pixels, copy=True))
            rest_rate = float(np.median(
                np.abs(np.diff(np.asarray(rest_phase))) / dt))

            # THE HOUSE-MODE WRITE.
            if speed_to is not None:
                eff.start_param_transitions(
                    {"speed": speed_to}, int(glide_s * 1000), "linear", "hue")
            phase, frames = [], []
            for i in range(int(measure_s * fps)):
                clock.advance(dt)
                _bass(i)
                seen.clear()
                eff._render()
                phase.append(seen[0])
                frames.append(np.array(eff.pixels, copy=True))
            rates = np.abs(np.diff(np.asarray(phase))) / dt
            glide_n = max(1, int(glide_s * fps) - 1)
            glide_rate = float(np.median(rates[:glide_n]))
            return {
                "name": name, "pre_fix": pre_fix, "pixels": pixels,
                "fps": fps, "uptime_s": uptime_s,
                "timestep_ns": aged_timestep, "glide_s": glide_s,
                "speed": (speed_from, speed_to),
                "rest_rate": rest_rate, "glide_rate": glide_rate,
                "ratio": glide_rate / rest_rate if rest_rate else math.inf,
                "rest_flicker": _flicker(rest_frames),
                "glide_flicker": _flicker(frames[:glide_n + 1]),
                "rest_corr": _corr(rest_frames),
                "glide_corr": _corr(frames[:glide_n + 1]),
                "frames": np.stack(frames),
            }
        finally:
            melt_module.time = real_time
            clock_cm.__exit__(None, None, None)
            await host.shutdown()


# His live melt virtuals and the writes the executor logged / would log.
# tv-mapper = tv-backlight(560) + sconce L(88) + sconce R(88), refresh
# min(30,62,62) = 30; the mode's resting fps cap lands AFTER the glide.
LIVE_CASES = (
    dict(name="tv-mapper      Standard->Evening (0.12->0.10/5s)",
         pixels=736, fps=30, speed_from=0.12, speed_to=0.10, glide_s=5.0),
    dict(name="tv-mapper      Standard->Dim     (0.12->0.01/5s)",
         pixels=736, fps=30, speed_from=0.12, speed_to=0.01, glide_s=5.0),
    dict(name="holiday-strip  house mode OFF    (0.8->0.08/2s)",
         pixels=100, fps=62, speed_from=0.8, speed_to=0.08, glide_s=2.0),
)


async def identity_frames(uptime_s, *, lows, pre_fix):
    """Constant-speed frames at `uptime_s`, with a deterministic bass series
    flowing so the reactivity term is exercised too."""
    res = await run_case(
        f"constant speed up={uptime_s}", pixels=736, fps=30,
        uptime_s=uptime_s, speed_from=0.12, speed_to=None, glide_s=5.0,
        pre_fix=pre_fix, lows=lows)
    return res["frames"]


def _fmt(r):
    return (f"  {r['name']:<46} up={r['uptime_s']:>6.0f}s  "
            f"rest {r['rest_rate']:8.4f} c/s  "
            f"glide {r['glide_rate']:9.3f} c/s "
            f"(x{r['ratio']:.0f})  flicker {r['rest_flicker']:5.2f}->"
            f"{r['glide_flicker']:6.2f}  corr {r['rest_corr']:.3f}->"
            f"{r['glide_corr']:.3f}")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true",
                        help="8 h of uptime only, one identity run")
    args = parser.parse_args()
    headless.silence_audio()
    ok = True

    uptimes = ([LONG_UPTIME_S] if args.quick
               else [60, 600, 3600, LONG_UPTIME_S])
    print("MELT THROUGH A HOUSE MODE'S `speed` GLIDE (today, with the "
          "re-anchor):")
    for case in LIVE_CASES:
        for up in uptimes:
            r = await run_case(uptime_s=up, **case)
            print(_fmt(r), flush=True)
            if r["ratio"] > MAX_GLIDE_RATIO:
                ok = False
                print(f"  FAIL glide sweeps x{r['ratio']:.0f} the resting "
                      f"rate, want <= x{MAX_GLIDE_RATIO}")
            if not r["glide_corr"] >= MIN_CORR:
                ok = False
                print(f"  FAIL frame correlation {r['glide_corr']:.3f} "
                      f"through the glide, want >= {MIN_CORR}")

    print("\nTHE SAME WRITES ON THE PRE-FIX MELT (what he reported — this "
          "is the rig proving it measures something):")
    for case in LIVE_CASES:
        r = await run_case(uptime_s=LONG_UPTIME_S, pre_fix=True, **case)
        print(_fmt(r), flush=True)
        if r["ratio"] < MIN_PRE_FIX_RATIO:
            ok = False
            print(f"  FAIL pre-fix melt only x{r['ratio']:.0f} at 8 h — the "
                  f"rig is not reproducing the bug it guards")

    print("\nBYTE IDENTITY AT CONSTANT SPEED (a melt whose speed never moves "
          "renders exactly what it did before the fix):")
    lows = np.random.default_rng(11).random(97) * 0.4
    for up in ([3600] if args.quick else [60, 600, 3600]):
        a = await identity_frames(up, lows=lows, pre_fix=False)
        b = await identity_frames(up, lows=lows, pre_fix=True)
        same = bool(np.array_equal(a, b))
        worst = float(np.abs(a.astype(float) - b.astype(float)).max())
        print(f"  uptime {up:>5}s  frames {a.shape[0]}  "
              f"max |diff| {worst:.3e} / 255  exact-equal {same}")
        if not same:
            ok = False
            print("  FAIL constant-speed output is not byte-identical")

    print("\nOK" if ok else "\nFAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
