"""TWINKLE — a string of Christmas bulbs, each on its own clock.

SpotFX-authored (the holiday effects plan, data/holiday-effects-plan/
report.md §3.1). A port of FastLED's TwinkleFox (Mark Kriegsman, Dec 2015 —
the thing WLED's "Twinklefox" is itself a port of), which is what the Admiral
asked for: "a 'twinkle' effect for Christmas Classic and Christmas Warm. It
should be similar to the wled twinkle fox."

WHAT MAKES TWINKLEFOX LOOK LIKE TWINKLEFOX — four decisions, all kept here:

1. EVERY BULB HAS ITS OWN CLOCK, at its own offset and its own rate (FastLED
   spreads the rate 1.0x-2.9x). No two bulbs fade together, and nothing ever
   sweeps along the strip.
2. A FAST ATTACK AND A SLOW DECAY (`attackDecayWave8`), not a sine: up over
   the first third of the cycle, down over the remaining two. A bulb LIGHTING
   AND FADING, not breathing (fx/effects/holiday_bulbs.attack_decay).
3. A DENSITY GATE PER FADE, NOT PER FRAME: a bulb either lights for this
   whole cycle or sits it out, and the colour it wears is drawn once for the
   cycle — so a bulb never changes hue mid-fade.
4. `coolLikeIncandescent`: a dying bulb cools toward amber. This is the
   ingredient that reads as a filament rather than an LED switching off
   (holiday_bulbs.cool_like_incandescent, and its note on the one deliberate
   deviation — FastLED's own amount is about 3%, too small to see).

THE CLOCK IS INTEGRATED, NEVER `time x rate`. `self._phase += rate * dt` is
the whole point: a house mode GLIDES this effect's motion param over several
seconds (spectra/services/house.py::_apply_motion writes ~150 distinct
values through the tween), and an effect that renders `accumulated_time *
rate` has its pattern RESCALED by every one of those writes — the melt
speed-glide bug, which cost a visible strobe in his room
(fx/effects/melt.py's own note, tests/test_melt_speed_glide.py). With the
phase integrated, a rate change changes the rate and nothing else.

THE MOTION RANGE IS THE MOTION SCALE. `rate`'s registry min/max is not a
free choice: house lighting maps a fixture's `motion` hook LINEARLY into it
(`house.py::_apply_motion`: `lo + motion * (hi - lo)`), and the holiday
strip's own Standard hook is motion 0.8. 0..0.1125 is chosen so that 0.8
lands on 0.09 fades/second — the resting twinkle this was designed around.
Widen the max and his existing hook silently speeds the whole string up.

2026-12-07 (the Admiral: "they twinkle too often" / "change the code per
your rec for twinkle rate"): the range was 0..0.45 (0.8 -> 0.36) until a
scene-level override of `rate` alone did not survive Standard house mode —
Standard's own motion-0.8 hook kept overwriting it back to whatever this
range landed on. Shrinking the range itself, not the scene, is what makes
the slowdown hold everywhere, Standard included. A scene authored at the
old 0.36 is clamped to the new max on load, not rejected — see
`spectra/models/scene.py`'s `TWINKLE_RATE_MAX`.

NO BACKGROUND CODE HERE, on purpose. TwinkleFox's own background rule (a
field showing wherever the twinkles are dark) is exactly what the base class
already does better, in `Effect.get_pixels`'s `background_mode: "overwrite"`
branch — and both holiday colour sets already carry `bg_mode: "overwrite"`.
So this effect renders twinkles over black and the colour set's
`background_color` / `background_brightness` land for free. `brightness`,
`blur`, `flip` and `mirror` are likewise the base's.

NOT MUSIC-REACTIVE, STRUCTURALLY. It is not an AudioReactiveEffect, carries
no `phase`/`phase_progress` pair, and is in none of the opt-in sets in
`fx/device_model.py` (see STRIP_PHASE_EXCEPTIONS, which names it and why).
That is the partition the Admiral asked for — "we won't use this for music,
it should only be on for house modes" — and it costs nothing to hold,
because every music mechanism in this codebase is opt-in by effect type.
"""

# Third-party notice (FastLED, MIT). This file ports the TwinkleFox effect from the example named below.
# Upstream: FastLED's TwinkleFox example, examples/TwinkleFox/TwinkleFox.ino
# (Mark Kriegsman, December 2015), in the FastLED library, which is MIT licensed.
# The MIT License text follows, as FastLED's LICENSE file gives it:
#
# The MIT License (MIT)
#
# Copyright (c) 2013 FastLED
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of
# this software and associated documentation files (the "Software"), to deal in
# the Software without restriction, including without limitation the rights to
# use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
# the Software, and to permit persons to whom the Software is furnished to do so,
# subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
# FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
# COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
# IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
from __future__ import annotations

import numpy as np
import voluptuous as vol

from fx.effects import holiday_bulbs as bulbs
from fx.effects.gradient import GradientEffect

#: FastLED's per-pixel rate spread: 8/8 to 23/8 of the base rate.
RATE_SPREAD_MAX = 1.875

#: The holiday strip's Standard house hook (motion 0.8) lands here. Keep the
#: pair in step with config/effect_params.json's min/max for `rate`.
RATE_MIN, RATE_MAX = 0.0, 0.1125


class Twinkle(GradientEffect):
    """TwinkleFox on a string of bulbs — see the module docstring."""

    NAME = "Twinkle"
    CATEGORY = "Atmospheric"
    # gradient_roll: this effect draws each bulb's colour from the gradient
    # itself, so rolling it would fight the per-bulb draw. color_blend:
    # colours must update IN PLACE — recreating the effect on a colour write
    # would re-roll every bulb's clock mid-look (fx/facade.py's own branch
    # defaults it to True when the key is absent, so it is declared, not
    # merely hidden).
    HIDDEN_KEYS = ["gradient_roll", "color_blend"]

    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Optional(
                "rate",
                description="Fades per second for an average bulb",
                default=0.09,
            ): vol.All(vol.Coerce(float),
                       vol.Range(min=RATE_MIN, max=RATE_MAX)),
            vol.Optional(
                "density",
                description="Share of its cycles a bulb lights at all",
                default=0.55,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
            vol.Optional(
                "rate_spread",
                description=(
                    "How much bulbs differ in speed (1 = FastLED's 1.0x-2.9x "
                    "spread, 0 = every bulb at the same rate)"
                ),
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
            vol.Optional(
                "incandescent",
                description="How far a dying bulb cools toward amber",
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
            vol.Optional(
                "color_jitter",
                description=(
                    "How widely bulbs draw from the colour set's gradient "
                    "(0 = every bulb its first colour)"
                ),
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
            **bulbs.clump_gap_fields(),
            vol.Optional(
                "color_blend",
                description="Restart effect on color change, for transitions",
                default=False,
            ): bool,
        }
    )

    def __init__(self, ledfx, config):
        # SET BEFORE super(): Effect.__init__ -> update_config ->
        # config_updated runs on this instance before super() returns, and
        # these are what it reads/writes. Nothing per-bulb is built in
        # config_updated or do_once — those re-run on EVERY config patch, and
        # rebuilding the world there would re-roll the string mid-look
        # (docs/ADDING_EFFECTS.md).
        self._phase = 0.0
        self._seed = int(np.random.default_rng().integers(1, 2 ** 31 - 1))
        self._shape = None      # (pixel_count, clump, gap) the layout is for
        self._nb = 0
        super().__init__(ledfx, config)

    def config_updated(self, config):
        # No super() call: Effect._apply_config runs every direct base's own
        # config_updated (GradientEffect's, which invalidates the gradient
        # curve) as well as this one.
        self._rate = float(config["rate"])
        self._density = float(config["density"])
        self._rate_spread = float(config["rate_spread"])
        self._incandescent = float(config["incandescent"])
        self._jitter = float(config["color_jitter"])
        self._clump = float(config["clump_size"])
        self._gap = float(config["gap_size"])

    def on_activate(self, pixel_count):
        self._rebuild(pixel_count)

    # ── the string ──────────────────────────────────────────────────────────

    def _wanted_shape(self, pixel_count):
        return (int(pixel_count), max(1, int(round(self._clump))),
                max(0, int(round(self._gap))))

    def _rebuild(self, pixel_count):
        """Lay the bulbs out and draw each one's dice.

        The per-bulb offset, rate multiplier and salt are HASHED FROM THE
        BULB INDEX, not stored draws, so bulb 7 is the same bulb before and
        after a clump change or a strip resize — only bulbs that did not
        exist before are new. The phase is deliberately NOT reset: a layout
        change must not restart the string.
        """
        self._shape = self._wanted_shape(pixel_count)
        nb, self._bulb_of, self._is_bulb = bulbs.layout(
            pixel_count, self._clump, self._gap)
        self._nb = nb
        b = np.arange(nb)
        self._off = bulbs.hash01(b, self._seed)
        self._mult = 1.0 + RATE_SPREAD_MAX * bulbs.hash01(b, self._seed + 7919)
        # The salt is what makes two bulbs on the same cycle number draw
        # different density/colour dice (FastLED's own per-pixel salt).
        self._salt = (b * 2654435761 + self._seed) & 0x7FFFFFFF

    def render(self):
        if self._shape != self._wanted_shape(self.pixel_count):
            self._rebuild(self.pixel_count)
        if self._nb == 0:
            return

        self._phase += self._rate * self.passed          # INTEGRATED
        mult = 1.0 + (self._mult - 1.0) * self._rate_spread
        clock = self._phase * mult + self._off
        cycle = np.floor(clock)
        within = clock - cycle
        cycle_i = cycle.astype(np.int64)

        # The density gate and the colour are drawn ONCE PER FADE from the
        # cycle number, so a bulb keeps both for the whole fade.
        lit = bulbs.hash01(cycle_i, self._salt) < self._density
        env = bulbs.attack_decay(within) * lit
        hue = bulbs.hash01(cycle_i * 7 + 1, self._salt) * self._jitter

        rgb = self.get_gradient_color_vectorized1d(hue) * env[:, None]
        rgb = bulbs.cool_like_incandescent(rgb, within, self._incandescent)
        self.pixels = bulbs.spread(rgb, self._bulb_of, self._is_bulb)
