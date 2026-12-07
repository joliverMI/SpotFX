"""RETRO CHASE — old-school Christmas lights, stuttering across in blocks.

SpotFX-authored (the holiday effects plan, data/holiday-effects-plan/
report.md §3.2). The Admiral asked for it beside the twinkle: "I want a retro
chase, similar to old school christmas lights", and then corrected the first
draft in the one sentence that is the whole specification: "It must not move
smoothly. It stutters across in blocks, slowly: discrete steps, block by
block."

HOW A REAL MULTIFUNCTION STRING WORKS, because it is not a block of bulbs
travelling along the wire. The string is wired in N INTERLEAVED CHANNELS —
bulbs 1, 5, 9... on channel A, 2, 6, 10... on channel B — and the controller
lights one channel at a time. So the lit set JUMPS A WHOLE BULB each step,
and every bulb has a FIXED COLOUR: the chase changes which bulbs are lit,
never what colour they are.

THE STEP IS A HARD STEP. `step = int(phase) % channels` and nothing is ever
interpolated between two steps. The first draft got this mechanism right and
the numbers wrong: 6 steps a second against a 90 ms incandescent tail is
167 ms per step, so the tail bridged most of the gap and it read as sliding.
At the default 2 steps a second the same mechanism stutters — 500 ms a step,
the tail covering under a fifth of it, and a real dark beat between jumps.
`rise_ms`/`decay_ms` must stay well under `1000 / step_hz` or it slides
again; that is what the regression test in tests/test_retro_chase.py holds.

THE COLOURS COME FROM THE COLOUR SET. His question — "set by the color set,
no?" — answered: yes, exactly like every other effect here. The chase samples
the active set's gradient across `color_repeat` bulbs and holds each bulb's
colour fixed, so the old multi-colour retro string is simply a multi-colour
COLOUR SET, not a feature. Christmas Classic's single green gives a
single-colour chase where only the motion moves.

THE CLOCK IS INTEGRATED, NEVER `time x rate` — see fx/effects/twinkle.py's
module docstring and fx/effects/melt.py's for the glide bug this avoids.

THE MOTION RANGE IS THE MOTION SCALE. House lighting maps a fixture's
`motion` hook linearly into `step_hz`'s registry min/max
(spectra/services/house.py::_apply_motion), and the holiday strip's Standard
hook is motion 0.8. 0..2.5 is chosen so 0.8 lands on exactly 2.0 steps a
second. A wider max would make his existing hook strobe; 0 is a legitimate
setting, a string of lights standing still.

NOT MUSIC-REACTIVE, STRUCTURALLY — same as the twinkle, same reason (see
fx.device_model.STRIP_PHASE_EXCEPTIONS, which names both and why).
"""
from __future__ import annotations

import numpy as np
import voluptuous as vol

from fx.effects import holiday_bulbs as bulbs
from fx.effects.gradient import GradientEffect

#: The holiday strip's Standard house hook (motion 0.8) lands on 2.0 steps a
#: second. Keep the pair in step with config/effect_params.json.
STEP_HZ_MIN, STEP_HZ_MAX = 0.0, 2.5


class RetroChase(GradientEffect):
    """A hard-stepping chase over interleaved channels of bulbs."""

    NAME = "Retro Chase"
    CATEGORY = "Atmospheric"
    HIDDEN_KEYS = ["gradient_roll", "color_blend"]

    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Optional(
                "step_hz",
                description=(
                    "Steps per second: the lit set jumps one whole bulb each "
                    "step. Slow on purpose - this is what makes it stutter "
                    "rather than slide"
                ),
                default=2.0,
            ): vol.All(vol.Coerce(float),
                       vol.Range(min=STEP_HZ_MIN, max=STEP_HZ_MAX)),
            vol.Optional(
                "channels",
                description=(
                    "Interleaved channels, as a real string is wired: one in "
                    "every this many bulbs is lit at a time"
                ),
                default=4.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=2.0, max=8.0)),
            vol.Optional(
                "groups_lit",
                description="How many channels are lit at once",
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=1.0, max=4.0)),
            vol.Optional(
                "color_repeat",
                description=(
                    "Bulbs before the colour set's gradient repeats "
                    "(1 = every bulb the same colour)"
                ),
                default=5.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=1.0, max=8.0)),
            vol.Optional(
                "rise_ms",
                description=(
                    "Filament warm-up: near-instant, so a step reads as a step"
                ),
                default=10.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=1.0, max=300.0)),
            vol.Optional(
                "decay_ms",
                description=(
                    "Incandescent switch-off tail. Keep it well under "
                    "1000/steps per second or the tail bridges the gap and "
                    "the stutter reads as a slide"
                ),
                default=90.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=5.0, max=600.0)),
            vol.Optional(
                "floor",
                description="The dull glow an unlit bulb keeps between steps",
                default=0.06,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=0.4)),
            vol.Optional(
                "incandescent",
                description="How far a bulb cools toward amber as it dies",
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
            vol.Optional(
                "reverse",
                description="Chase the other way along the strip",
                default=False,
            ): bool,
            **bulbs.clump_gap_fields(),
            vol.Optional(
                "color_blend",
                description="Restart effect on color change, for transitions",
                default=False,
            ): bool,
        }
    )

    def __init__(self, ledfx, config):
        # SET BEFORE super(): config_updated runs inside Effect.__init__.
        self._phase = 0.0
        #: the step index the last rendered frame was on — read by the
        #: stutter test, which asserts it only ever takes integer values and
        #: only changes at a step boundary
        self._step = 0
        self._shape = None
        self._nb = 0
        self._level = np.zeros(0)
        super().__init__(ledfx, config)

    def config_updated(self, config):
        # No super() call — Effect._apply_config runs GradientEffect's too.
        self._step_hz = float(config["step_hz"])
        self._channels = max(2, int(round(float(config["channels"]))))
        self._groups_lit = max(1, int(round(float(config["groups_lit"]))))
        self._repeat = max(1, int(round(float(config["color_repeat"]))))
        self._rise_s = float(config["rise_ms"]) / 1000.0
        self._decay_s = float(config["decay_ms"]) / 1000.0
        self._floor = float(config["floor"])
        self._incandescent = float(config["incandescent"])
        self._reverse = bool(config["reverse"])
        self._clump = float(config["clump_size"])
        self._gap = float(config["gap_size"])

    def on_activate(self, pixel_count):
        self._rebuild(pixel_count)

    # ── the string ──────────────────────────────────────────────────────────

    def _wanted_shape(self, pixel_count):
        return (int(pixel_count), max(1, int(round(self._clump))),
                max(0, int(round(self._gap))))

    def _rebuild(self, pixel_count):
        """Lay the bulbs out. Everything per-bulb is a function of the bulb
        INDEX (its channel, its gradient position), so a clump change or a
        strip resize keeps bulb 7's identity; the levels of the bulbs that
        survive are carried over so the chase does not flash, and the phase
        is never reset."""
        self._shape = self._wanted_shape(pixel_count)
        nb, self._bulb_of, self._is_bulb = bulbs.layout(
            pixel_count, self._clump, self._gap)
        self._nb = nb
        self._index = np.arange(nb)
        level = np.full(nb, self._floor)
        keep = min(nb, self._level.size)
        if keep:
            level[:keep] = self._level[:keep]
        self._level = level

    def _positions(self):
        """Each bulb's position in the colour set's gradient — recomputed per
        frame, never cached, so a colour-set change repaints immediately."""
        if self._repeat <= 1:
            return np.zeros(self._nb)
        return (self._index % self._repeat) / (self._repeat - 1)

    def render(self):
        if self._shape != self._wanted_shape(self.pixel_count):
            self._rebuild(self.pixel_count)
        if self._nb == 0:
            return

        self._phase += self._step_hz * self.passed       # INTEGRATED
        steps = int(np.floor(self._phase))
        self._step = (-steps if self._reverse else steps) % self._channels

        # A HARD STEP, never a lerp: the lit set is a function of the integer
        # step alone, so it is CONSTANT for the whole of a step's window.
        # The channel each bulb sits on is derived here rather than cached at
        # layout time, because `channels` can change on its own (a live write
        # that touches neither the clump nor the gap) and a cached array would
        # then describe a string with the wrong number of channels.
        chan = self._index % self._channels
        on = ((chan - self._step) % self._channels) < self._groups_lit

        # Only the brightness moves within a step - the filament's warm-up
        # and its thermal tail.
        target = np.where(on, 1.0, self._floor)
        tau = np.where(on, max(self._rise_s, 1e-4), max(self._decay_s, 1e-4))
        self._level += (target - self._level) * (
            1.0 - np.exp(-float(self.passed) / tau))

        rgb = self.get_gradient_color_vectorized1d(self._positions())
        rgb = rgb * self._level[:, None]                 # colour is FIXED
        rgb = bulbs.cool_like_incandescent(
            rgb, 1.0 - self._level, self._incandescent)
        self.pixels = bulbs.spread(rgb, self._bulb_of, self._is_bulb)
