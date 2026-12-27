"""THE HOLIDAY BULB MODEL — one strip of LEDs read as a STRING OF BULBS.

SpotFX-authored (the holiday effects plan, data/holiday-effects-plan/
report.md). Shared by `fx/effects/twinkle.py` and `fx/effects/retro_chase.py`
so his two settings mean exactly the same thing on both, and so a change to
the geometry cannot drift between them.

WHY IT EXISTS. His holiday strip is a string: 200 LEDs spaced every 4
inches (101.6 mm). His other strips are dense: the TV backlight runs 60
LEDs/m (16.7 mm) and the kitchen sconces similar. An effect that lights one
LED per bulb reads as a string of lights on the string and as a continuous
glowing line on a dense strip — same code, two completely different looks.
That is the "do strips and strings need different settings" question, and
the answer is two numbers:

  CLUMP SIZE  consecutive LEDs that act as ONE bulb (the Admiral, 2026-12-06:
              "clump = 3 consecutive LEDs")
  GAP SIZE    LEDs left dark between one bulb and the next ("gap = 6 LEDs,
              so a dense strip reads like a string of lights")

So a bulb repeats every `clump + gap` LEDs. On the string he sets clump 1,
gap 0 — every LED is its own bulb, which is what it physically is. On a
dense strip clump 3 / gap 6 puts a 50 mm bulb every 150 mm, within sight of
the string's own 101.6 mm pitch.

WHAT EACH NUMBER COSTS, measured (report §3.4), because they are not
symmetric and the difference decides which one to reach for:

  * CLUMP SIZE IS FREE. Grouping changes which LEDs SHARE a state; it never
    switches one off. Across clump 1..12 on a 560-px strip the lit share
    stayed 49.1–51.1% and mean luminance held to three decimals. It buys
    bulb SIZE at no cost in light.
  * GAP SIZE COSTS LIGHT, in proportion: only `clump / (clump + gap)` of the
    strip can ever light, so clump 3 / gap 6 caps the strip at one third of
    its LEDs. That is the price of real darkness between bulbs, and his
    decision is to pay it ("so a dense strip reads like a string of
    lights"). It is also why a dim BACKGROUND FIELD matters more than usual
    here: the field fills the gaps, and above about 0.07 it fills them
    brightly enough (20/255) that the gaps stop reading as gaps and the
    string look collapses back into a line.

Neither number is the effect's MOTION param, and neither is tweened by
anything: they describe the fixture, so they are authored once per scene
entry (a per-virtual entry overrides the per-category one — report §4).
"""

# Third-party notice (FastLED, MIT). The FastLED functions attackDecayWave8 and coolLikeIncandescent are ported here.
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

#: The colour a cooling filament falls toward (FastLED's coolLikeIncandescent
#: pulls green and blue down as a twinkle dies; this is the same move stated
#: as a colour). Amber, never white: a dying bulb goes orange, not pale.
EMBER = np.array([255.0, 112.0, 26.0])

#: How far `incandescent` 1.0 blends toward EMBER at the very end of a fade.
#: FastLED's own amount is ~3% of green and ~5% of blue — nearly invisible —
#: so the port keeps its SHAPE (nothing in the rising half, growing through
#: the falling half) and scales the amount up. A named deviation, not an
#: accident: it is what makes a green bulb read as a cooling filament behind
#: green glass instead of an LED switching off (report §3.1).
COOL_MAX = 0.55

CLUMP_MIN, CLUMP_MAX = 1.0, 32.0
GAP_MIN, GAP_MAX = 0.0, 32.0

CLUMP_DEFAULT, GAP_DEFAULT = 3.0, 6.0


def clump_gap_fields(*, clump: float = CLUMP_DEFAULT,
                     gap: float = GAP_DEFAULT) -> dict:
    """The two fixture settings as voluptuous schema fields, so both effects
    declare them identically (`**holiday_bulbs.clump_gap_fields()`).

    FLOATS, not integers, deliberately: the tween engine lerps numerics and
    the int-coercion path has bitten this codebase before
    (`docs/ADDING_EFFECTS.md`, "prefer float params"). Rounding happens once,
    in `layout()`.
    """
    return {
        vol.Optional(
            "clump_size",
            description=(
                "Consecutive LEDs that act as one bulb: 1 on a string of "
                "lights, 3 on a dense strip"
            ),
            default=float(clump),
        ): vol.All(vol.Coerce(float), vol.Range(min=CLUMP_MIN, max=CLUMP_MAX)),
        vol.Optional(
            "gap_size",
            description=(
                "LEDs left dark between one bulb and the next: 0 on a string, "
                "6 on a dense strip so it reads like a string of lights"
            ),
            default=float(gap),
        ): vol.All(vol.Coerce(float), vol.Range(min=GAP_MIN, max=GAP_MAX)),
    }


def layout(pixel_count: int, clump_size: float, gap_size: float):
    """`(bulb_count, bulb_of_pixel, is_bulb_pixel)` for one strip.

    `bulb_of_pixel[i]` is the bulb pixel i belongs to and `is_bulb_pixel[i]`
    says whether it is one of that bulb's lit LEDs (False = a gap LED, which
    the effect leaves black and the background field fills). A bulb whose
    clump runs past the end of the strip is simply truncated — never wrapped
    round to the start, which would light the far end of the string from the
    near end's bulb.
    """
    clump = max(1, int(round(float(clump_size))))
    gap = max(0, int(round(float(gap_size))))
    period = clump + gap
    n = max(0, int(pixel_count))
    if n == 0:
        empty_i = np.zeros(0, dtype=np.intp)
        return 0, empty_i, np.zeros(0, dtype=bool)
    idx = np.arange(n)
    bulb_of_pixel = (idx // period).astype(np.intp)
    is_bulb_pixel = (idx % period) < clump
    return int(bulb_of_pixel[-1]) + 1, bulb_of_pixel, is_bulb_pixel


def spread(values: np.ndarray, bulb_of_pixel: np.ndarray,
           is_bulb_pixel: np.ndarray) -> np.ndarray:
    """Broadcast one value per bulb out to the pixels, gaps dark.

    `values` is (bulb_count,) or (bulb_count, 3); the result carries the
    pixel axis first, so it drops straight into `self.pixels`.
    """
    out = values[bulb_of_pixel]
    if out.ndim == 1:
        return out * is_bulb_pixel
    return out * is_bulb_pixel[:, None]


def hash01(a, b) -> np.ndarray:
    """A deterministic 0..1 hash of two integer arrays — the per-bulb dice.

    An integer avalanche rather than the usual `fract(sin(x) * 43758.5)`: the
    inputs here are FADE COUNTERS that climb for as long as the effect runs
    (a bulb at the fastest rate ticks about once a second, so tens of
    thousands over an evening), and the trig version loses its uniformity as
    its argument grows. This is exact in float64 for every input it will ever
    see, and reproducible across machines, which is what makes the tests able
    to assert a density.
    """
    x = (np.asarray(a, dtype=np.int64) * 374761393
         + np.asarray(b, dtype=np.int64) * 668265263) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 1274126177) & 0xFFFFFFFF
    x = x ^ (x >> 16)
    return x / 4294967296.0


def attack_decay(phase: np.ndarray) -> np.ndarray:
    """FastLED's `attackDecayWave8`, as 0..1 over a 0..1 fade.

    Up over the first third of the cycle, down over the remaining two — a
    BULB LIGHTING AND FADING, not a sine breathing. This single curve is most
    of what makes TwinkleFox read the way it does.
    """
    i = np.asarray(phase, dtype=float) * 256.0
    rising = i * 3.0
    j = i - 86.0
    falling = 255.0 - (j + j * 0.5)
    return np.clip(np.where(i < 86.0, rising, falling), 0.0, 255.0) / 255.0


def cool_like_incandescent(rgb: np.ndarray, phase: np.ndarray,
                           amount: float) -> np.ndarray:
    """Blend a dying bulb toward EMBER — FastLED's `coolLikeIncandescent`,
    scaled by COOL_MAX (see its note above).

    `phase` is 0..1 through the bulb's own fade; nothing happens over the
    first half, and the blend grows through the second. The ember target is
    scaled by the pixel's own current peak, so cooling NEVER brightens a
    pixel — a bulb that is already half dark cools to a half-dark ember.
    """
    amount = float(amount)
    if amount <= 0.0:
        return rgb
    m = np.clip((np.asarray(phase, dtype=float) * 256.0 - 128.0) / 127.0,
                0.0, 1.0) * amount * COOL_MAX
    peak = rgb.max(axis=-1, keepdims=True) / 255.0
    return rgb + (EMBER * peak - rgb) * m[..., None]
