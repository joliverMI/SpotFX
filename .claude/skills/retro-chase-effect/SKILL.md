---
name: retro-chase-effect
description: >
  fx/effects/retro_chase.py (Strips, `Atmospheric`) — old-school Christmas
  lights that STUTTER across in blocks, on the clump/gap bulb model
  (fx/effects/holiday_bulbs.py). Load before touching the chase, before
  changing `step_hz`'s range (it is the house `motion` scale), before
  changing `decay_ms` (the tail is what made the first draft read as a
  slide), or before anything that would let a holiday look react to music.
---

# Retro Chase

The shared bulb module, fx/effects/holiday_bulbs.py, now carries a FastLED MIT notice header after its module docstring (see fx/NOTICE.md).

The Admiral, 2026-12-01: "I want a retro chase, similar to old school
christmas lights." Then, on the first draft: **"It must not move smoothly. It
stutters across in blocks, slowly: discrete steps, block by block."** That
sentence is the specification. Shipped **pre-tuning-gate** — no scene is
seeded with it, and its defaults are designed numbers, not his.

## It is a HOUSE look and cannot react to music

Identical to the twinkle's, for the same reason and by the same mechanism —
read `.claude/skills/twinkle-effect/SKILL.md`'s section on it, and
`fx.device_model.STRIP_PHASE_EXCEPTIONS`, which names this effect with its
reason. `tests/test_retro_chase.py` holds it.

## How it works, and why each number is what it is

A real multifunction string is **not** a block of bulbs travelling along the
wire: it is wired in N interleaved channels (bulbs 1, 5, 9… on one), and the
controller lights one channel at a time. So:

| | |
|---|---|
| a bulb | `clump_size` LEDs, repeating every `clump_size + gap_size` — the shared model, see the twinkle skill |
| its channel | `bulb_index % channels` |
| what is lit | channels `step .. step + groups_lit - 1`, where **`step = int(phase) % channels`** — a HARD step, never a lerp |
| the stutter | each step the lit set jumps one whole bulb; nothing moves between steps |
| its colour | sampled from the COLOUR SET's gradient across `color_repeat` bulbs and then FIXED. His own question — "set by the color set, no?" — answered: a multi-colour retro string is simply a multi-colour colour set |

**`step_hz` 0..2.5 is the house motion scale**, exactly as the twinkle's
`rate` is: the holiday strip's Standard `motion` hook is 0.8, and 0..2.5 puts
it on exactly 2.0 steps a second. Widen the max and his existing house mode
strobes the string with no scene edit. `step_hz` 0 is legitimate — a string
of lights standing still.

**`decay_ms` is the number that decides stutter versus slide.** The
switch-off is an exponential approach to `floor`, so a bulb stays above the
visible threshold for about **3.9 × `decay_ms`**, not one — 90 ms is seen for
354 ms. The first draft's defect was 6 steps a second (167 ms a step) against
that 90 ms tail: the tail bridged the gap and it read as sliding. Keep
`3.9 × decay_ms` under `1000 / step_hz`; at 2 steps a second that is
`decay_ms < 128 ms`, and 150 ms already bridges.
`tests/test_retro_chase.py::test_the_incandescent_tail_dies_before_the_next_step_at_the_defaults`
holds both directions, so the guard cannot quietly stop being true. (On
screen a green bulb goes dark sooner still, because the amber cooling pulls
its peak channel down as well.)

**`channels` is also the brightness lever.** Measured mean luminance on the
200-LED string at `step_hz 2.0`, `decay_ms 90`: channels 2 = 0.428, 4 =
0.233, 6 = 0.168. His other strips sit at 0.082–0.130 (the Melt dark-floor
work's own scale), so **the default of 4 is brighter than anything else in
the room** — the first thing to settle at the tuning gate.

**`floor` 0.06 sits just under the 20/255 visible threshold** on purpose: it
warms the unlit bulbs the way a real filament does without counting as lit.
0 is true black between steps.

## The phase is integrated

`self._phase += step_hz * dt`, never `accumulated_time * step_hz` — the melt
speed-glide bug, which a house mode's motion glide triggers. On a HARD
stepping effect a rescaled phase would not merely sweep: the lit set would
teleport. A `step_hz` write moves the phase and the step index by exactly
zero.

A clump/gap change re-lays the string in `_rebuild`, carrying the surviving
bulbs' levels across so the strip does not blink, and never resetting the
phase.

## His answer on the dense strips (2026-12-06)

"The chase DOES run on the dense strips, treated differently: add two
settings, clump size and gap size." Treated differently means **two numbers
on the scene entry, not a second effect**: the cadence is identical and only
the bulbs' size and spacing change. With clump 3 / gap 6 on a 60/m strip
each lit bulb is 3 LEDs wide with 6 dark between, at a third of the light —
and `channels 4` on top of that leaves only 1 LED in 12 ever lit (measured
luminance 0.078 on the TV strip against 0.233 on the string). If he wants the
dense strips to read as bright as the string, `channels 2` or a smaller gap
is the lever. Tuning-gate material, measured in `tests/test_retro_chase.py`.

**`clump_size 3 / gap_size 6` on the holiday STRING itself is also his,
approved live 2026-12-06** — not only on the dense strips above. The
twinkle-effect skill's clump/gap section argued, from the string's own LED
pitch, that the physical holiday string should carry clump 1 / gap 0 or at
most 3/3; on his real tuning session he watched exactly 3/6 (groups of 3
lit, 6 dark) on the string itself, said "Chase", "Done", "Do whatever I just
saw while tuning", and `scripts/seed_holiday_effect_scenes.py` seeds that
3/6 onto both Holiday Twinkle's and Holiday Chase's `holiday-strip` entry
(see the `holiday-scenes` skill and the twinkle-effect skill's fuller
account). His word on the day is final — do not "fix" the seeded 3/6 back
to 1/0 (or 3/3) on the strength of the pitch math alone.

## Still owed

1. DONE 2026-12-06: his live tuning on the dense strips and the string.
2. DONE: `scripts/seed_holiday_effect_scenes.py` and the `holiday-scenes`
   skill now exist (see that skill).
3. STILL OPEN, same as the twinkle's: the holiday strip has no
   `FixtureHook` in any mode, so it would run all night in a mode like
   Night light until that is decided; the seeder's `--skip-mode NAME` is
   the interim, apply-time mitigation, not a fix for the missing hook.
4. STILL OPEN: the background field, which must come from a per-virtual
   COLOUR SET entry — a scene entry's own `background_brightness` is
   overwritten by the colour set. No sung label, on purpose.

## 2026-12-07 — the twinkle rate cut did NOT touch this effect

The Admiral's "they twinkle too often" / "change the code per your rec for
twinkle rate" ask dropped `twinkle`'s `rate` registry range and default to
1/4 of their old values (0..0.45 -> 0..0.1125, 0.36 -> 0.09) — see the
twinkle-effect skill. `tests/holiday_harness.py`'s shared `TWINKLE` fixture
dict changed its `rate` value for that reason; its separate `CHASE` dict,
and this effect's own `step_hz` range/default, are untouched. `step_hz`'s
motion mapping (0.8 -> 2.0 steps/s) still holds exactly as before.
