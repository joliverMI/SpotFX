"""Offline rig for the two holiday effects (fx/effects/twinkle.py,
fx/effects/retro_chase.py) and the bulb model they share.

Everything here runs on the REAL vendored render path — `Effect._render` ->
the effect's own `render()` -> `Virtual.assemble_frame` -> `get_pixels`, so
the base class's background field, brightness and clipping are all in the
measurement — against `fx/devices/dummy.py` on a hand-advanced clock. No
LedFX instance, no network, no audio: `headless.start_headless_host`
silences the audio source by construction (AGENTS.md's "No live access from
tests, ever").

THE TWO FIXTURES are his real ones, and the difference between them is the
whole reason these effects have a bulb model at all:

  STRING  the holiday strip: 200 LEDs (two strings since 2026-12-06),
          spaced every 4 inches (101.6 mm)
  DENSE   the TV backlight: 560 LEDs at 60/m (16.7 mm)

`lights()` counts SEPARATE LIGHTS IN PHYSICAL SPACE, not runs in the pixel
array: two lit LEDs are one light unless the dark gap between their emitting
faces is at least MERGE_MM. On the string a lit neighbour is 49.6 mm of
darkness away and reads as its own bulb; on the dense strip two LEDs with
two dark LEDs between them still blur into one. Counting array runs instead
would call a 560-px strip "140 lights" and a 200-LED string "100", and then
claim they match when they look nothing alike.
"""
from __future__ import annotations

import asyncio
import contextlib
import math
import sys
import tempfile
import timeit as _timeit
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fx import headless  # noqa: E402

#: his holiday strip, and his TV backlight
STRING = {"n": 200, "pitch_mm": 101.6, "emit_mm": 52.0}
DENSE = {"n": 560, "pitch_mm": 1000.0 / 60.0, "emit_mm": 21.0}

#: a pixel counts as LIT above this (of 255) — the same threshold the Melt
#: dark-floor work used, so these numbers sit beside strips he has judged
LIT_THRESHOLD = 20.0
#: two lit LEDs merge into one light below this much darkness between them
MERGE_MM = 25.0

BLACK_BG = {"background_color": "#000000", "background_brightness": 0.0}
#: one flat colour, so a measurement is about the pattern and not the palette
GREEN = "linear-gradient(90deg, #00ff00 0%, #00ff00 100%)"

TWINKLE = dict(rate=0.09, density=0.55, rate_spread=1.0, incandescent=1.0,
               color_jitter=1.0, clump_size=1.0, gap_size=0.0,
               brightness=1.0, gradient=GREEN, **BLACK_BG)
CHASE = dict(step_hz=2.0, channels=4.0, groups_lit=1.0, color_repeat=5.0,
             rise_ms=10.0, decay_ms=90.0, floor=0.06, incandescent=1.0,
             reverse=False, clump_size=1.0, gap_size=0.0,
             brightness=1.0, gradient=GREEN, **BLACK_BG)


class Clock:
    """A hand-advanced stand-in for `timeit.default_timer` — the clock behind
    `Effect.log_sec`, and so behind `self.passed`, every effect's dt."""

    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@contextlib.contextmanager
def installed(clock):
    """Install `clock` for exactly as long as we are rendering.

    SCOPED, never held open for the life of a run, and that is deliberate: a
    test that drives two runs used to leave two patches nested, and
    restoring them in creation order left a STALE clock installed. The next
    effect then read a timer that never advanced, so its `self.passed` was 0,
    nothing moved, and the frames were a frozen first frame that still looked
    plausible enough to measure. Patching only around the render makes the
    order of runs irrelevant.
    """
    real = _timeit.default_timer
    _timeit.default_timer = clock
    try:
        yield
    finally:
        _timeit.default_timer = real


class Run:
    """One frame-stepped run: its frames, plus the live effect and clock."""

    def __init__(self, effect, virtual, clock, dt):
        self.frames: list = []
        self.effect = effect
        self.virtual = virtual
        self.clock = clock
        self.dt = dt

    def _render(self, n: int) -> list:
        out = []
        with installed(self.clock):
            for _ in range(n):
                self.clock.advance(self.dt)
                frame = self.virtual.assemble_frame()
                self.virtual.flush(frame)
                out.append(np.array(frame, copy=True))
        return out

    def step(self, n: int = 1) -> list:
        """Advance n more frames and return them."""
        out = self._render(n)
        self.frames.extend(out)
        return out

    def age(self, seconds: float, coarse_dt: float = 1.0) -> None:
        """Run the effect's clock forward by `seconds` in coarse steps, to
        stand in for an instance that has been alight all evening.

        A real one accumulates the same integral at 60 fps; the step size is
        irrelevant to an INTEGRATED phase, which is the point — under the
        melt bug it was not, and the pattern's speed grew with uptime.
        """
        with installed(self.clock):
            for _ in range(max(1, int(seconds / coarse_dt))):
                self.clock.advance(coarse_dt)
                self.effect._render()

    def patch(self, **config) -> None:
        """A live config write, exactly as a scene / colour-set / Sonic write
        arrives — through the real validate-and-merge path."""
        with installed(self.clock):
            self.effect.update_config(config)


def drive(effect_type: str, config: dict, fixture: dict, *, seconds=8.0,
          fps=60.0, seed=1234, settle=2.0) -> Run:
    """Render `seconds` of `effect_type` on `fixture`, dropping the first
    `settle` seconds. The returned Run can be stepped further.

    `seed` pins the per-bulb dice, so a density or a light count is a fact
    rather than a sample of one run's luck.
    """
    headless.silence_audio()

    async def go():
        tag = (f"holiday-{effect_type}-" + str(
            abs(hash((tuple(sorted(map(str, config.items()))), fixture["n"],
                      seed))) % 10 ** 9))
        tmp = tempfile.mkdtemp(prefix="holiday-")
        host = await headless.start_headless_host(
            str(Path(tmp) / tag), pixel_count=fixture["n"], rows=1,
            device_id=tag)
        return host, host.virtuals.get(tag)

    host, virtual = asyncio.run(go())
    clock = Clock()
    with installed(clock):
        effect = headless.attach_effect(host, virtual, effect_type, config)
        if hasattr(effect, "_seed"):
            effect._seed = int(seed)
            effect._shape = None              # re-lay the string on the seed
    run = Run(effect, virtual, clock, 1.0 / fps)
    frames = run._render(int(seconds * fps))
    run.frames = frames[int(settle * fps):]
    return run


# ── measurements ────────────────────────────────────────────────────────────

def lit_share(frames) -> float:
    """Share of pixel-frames whose brightest channel is visibly lit."""
    peaks = np.concatenate([f.max(axis=1) for f in frames])
    return float((peaks > LIT_THRESHOLD).mean())


def luminance(frames) -> float:
    """Mean Rec.709 luminance, 0..1."""
    vals = [0.2126 * f[:, 0] + 0.7152 * f[:, 1] + 0.0722 * f[:, 2]
            for f in frames]
    return float(np.mean(np.concatenate(vals)) / 255.0)


def lights(frame, fixture) -> int:
    """Separate lights in physical space — see the module docstring."""
    on = np.flatnonzero(frame.max(axis=1) > LIT_THRESHOLD)
    if on.size == 0:
        return 0
    count = 1
    for a, b in zip(on[:-1], on[1:]):
        if (b - a) * fixture["pitch_mm"] - fixture["emit_mm"] >= MERGE_MM:
            count += 1
    return count


def mean_lights(frames, fixture) -> float:
    return float(np.mean([lights(f, fixture) for f in frames]))


def lights_per_metre(frames, fixture) -> float:
    span_m = fixture["n"] * fixture["pitch_mm"] / 1000.0
    return mean_lights(frames, fixture) / span_m


def frame_delta(a, b) -> float:
    """The biggest per-channel move between two frames (0..255)."""
    return float(np.abs(np.asarray(b, dtype=float)
                        - np.asarray(a, dtype=float)).max())


def trail_visible_s(decay_ms: float, floor: float) -> float:
    """How long a bulb that just switched off stays above LIT_THRESHOLD.

    The level approaches `floor` exponentially with tau = decay_ms, so the
    bulb is still VISIBLE for about 3.9 tau — not one tau, which is the trap:
    a 90 ms tail is seen for 354 ms. This is the number that decides whether
    a chase stutters or slides, and `1000/step_hz` is what it must stay
    under.
    """
    tau = decay_ms / 1000.0
    edge = LIT_THRESHOLD / 255.0
    if floor >= edge:
        return math.inf          # an unlit bulb never goes dark at all
    return tau * math.log((1.0 - floor) / (edge - floor))
