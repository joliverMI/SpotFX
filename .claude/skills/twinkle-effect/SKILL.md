---
name: twinkle-effect
description: >
  fx/effects/twinkle.py (Strips, `Atmospheric`) — a FastLED TwinkleFox port
  for the holiday looks, plus the CLUMP/GAP bulb model it shares with the
  retro chase (fx/effects/holiday_bulbs.py). Load before touching the
  twinkle, before changing `clump_size`/`gap_size` on either effect, before
  widening the `rate` range (it is the house `motion` scale, not a free
  choice), or before anything that would let a holiday look react to music.
---

# Twinkle

A TwinkleFox port (FastLED, Mark Kriegsman, Dec 2015 — the thing WLED's
"Twinklefox" is itself a port of), written for the Admiral's ask of
2026-12-01: "a 'twinkle' effect for Christmas Classic and Christmas Warm. It
should be similar to the wled twinkle fox." Shipped **pre-tuning-gate**: the
effect and its registry entry exist, no scene has been seeded with it, and
its defaults are designed numbers, not his.

## It is a HOUSE look and cannot react to music — that is structural

His ask: "we won't use this for music, it should only be on for house modes,
like house fish." Held by MEMBERSHIP, not by a flag:

* not an `AudioReactiveEffect`, no `audio_data_updated`, so no audio reaches
  it even while a show is running;
* not a `StripPhase` member — `fx.device_model.STRIP_PHASE_EXCEPTIONS` names
  it with the reason, which is what `tests/test_strip_phase.py`'s guard
  requires of every registered 1-D effect. That membership is what hands an
  effect charge/lull/drop, the drop shockwave, the lull dark point and the
  flare punch, so staying out of it is the partition;
* no `phase`/`phase_progress` pair; in no `*_EFFECTS` set in
  `fx/device_model.py`; not in `morph.supported_effects`; no sequencer entry,
  so nothing auto-picks it.

`tests/test_twinkle.py::test_it_is_structurally_incapable_of_reacting_to_music`
holds all of it. **Adding it to any of those sets reverses his decision** —
do not do it as a side effect of some other change.

## `clump_size` and `gap_size` — his two fixture settings

`fx/effects/holiday_bulbs.py` is the one model, shared with
`retro_chase`; read its module docstring before changing either number's
meaning. The Admiral, 2026-12-06: "add two settings, 'clump size' and 'gap
size'. Defaults: clump = 3 consecutive LEDs, gap = 6 LEDs, so a dense strip
reads like a string of lights."

| | |
|---|---|
| `clump_size` | consecutive LEDs acting as ONE bulb. **Free in light** — measured mean luminance 0.193→0.199 across clump 1..12 on a 560-px strip, because grouping changes which LEDs share a state and never switches one off |
| `gap_size` | LEDs left dark between bulbs. **Costs light in proportion**: only `clump/(clump+gap)` of the strip can ever light, so clump 3 / gap 6 measured 0.0666 against 0.1962 at gap 0 |

His holiday strip is clump 1 / gap 0 — its LEDs are already 101.6 mm apart,
so each one is already a bulb. The registry defaults (3 and 6) are his words
and are shaped for a DENSE strip, so **a holiday-strip scene entry must
carry 1 and 0 explicitly**, or the string shows a bulb only every 914 mm.

Measured bulb pitch on a 60/m strip: gap 6 = 150 mm, gap 3 = 100 mm. The
string's own pitch is 101.6 mm, so **clump 3 / gap 3 is the setting that
actually matches the string** (4.92 separate lights per metre against the
string's 4.96, counted in physical space) and gap 6 is half again as wide
and a third as bright. That is a tuning-gate choice, not a bug — his stated
default ships, and the measurement is in `tests/test_twinkle.py` and the
registry note so the trade is visible.

## The `rate` range IS the house motion scale

House lighting maps a fixture's `motion` hook LINEARLY into the registry
min/max (`spectra/services/house.py::_apply_motion`: `lo + motion * (hi -
lo)`), and the holiday strip's own Standard hook is **motion 0.8**. `rate`'s
0..0.45 is chosen so 0.8 lands on 0.36 fades/second, the resting twinkle this
was designed around. **Widening the max speeds his whole string up** with no
scene edit anywhere, which is exactly the kind of change that looks harmless
in a diff. `tests/test_twinkle.py` holds the arithmetic.

## The phase is integrated, and the per-bulb dice are hashed, not stored

* `self._phase += rate * dt`, never `accumulated_time * rate` — the melt
  speed-glide bug (`fx/effects/melt.py`'s own note,
  `tests/test_melt_speed_glide.py`), which a house mode's 5 s motion glide
  triggers. A `rate` write moves the phase by exactly zero, at any uptime.
* every bulb's offset, rate multiplier and salt is a HASH OF ITS INDEX
  (`holiday_bulbs.hash01`), so a clump change or a strip resize re-lays the
  string without re-rolling it, and nothing per-bulb is built in `do_once`
  or `config_updated` (which re-run on every config write —
  `docs/ADDING_EFFECTS.md`).
* the density gate and the colour are drawn once per FADE from the cycle
  number, so a bulb never changes hue mid-fade. One exception worth knowing:
  RAISING `density` live admits bulbs that were sitting the fade out, and
  those pop in at wherever their own fade has reached. FastLED does the
  same; nothing automatic writes `density`.

## The background field is the base class's job, and the colour set outranks
the scene entry

The effect renders bulbs over black and sets no `no_background_color`, so
TwinkleFox's own background rule arrives for free through
`Effect.get_pixels`'s `background_mode: "overwrite"` branch — which both
holiday colour sets already carry. **The field is what decides whether the
gaps read as gaps**: at 0.07 a red field sits under the 20/255 visible
threshold and a 560-px strip still shows 34 separate lights; at the 0.8 his
colour sets carry for all of Strips it shows **one** continuous light.

The Admiral's answer (2026-12-06) is "the faint warm glow, at or under 0.07".
Verified against the real compiler and his real Christmas Classic card:
`background_brightness` on a per-virtual SCENE entry **loses** —
`scene_compiler._apply_set_colors` runs after `_entry_config` and overwrites
it with the colour set's 0.8. The lever that works is a per-virtual entry on
the colour set itself (scope `virtual_ids: ["holiday-strip"]`, same colour,
`background_brightness: 0.07`), which does win. That is a change to HIS
authored colour sets, so it belongs to the seeding step after his tuning,
with his say — not to a code change.

## Still owed (the tuning gate, `docs/ADDING_EFFECTS.md` Phase 3)

1. He tunes `rate`, `density`, `clump_size`/`gap_size`, `incandescent` and
   the field live; absorb the values into `config/effect_params.json`
   defaults.
2. Then `scripts/seed_holiday_effect_scenes.py` (not written yet) + a
   `holiday-scenes` skill: two scenes shaped like House Fish, `fish` on the
   crystal, the Singles unchanged, **no sequencer entry and no flare kinds**.
3. The holiday strip has NO `FixtureHook` in Evening / Dim / Night light, so
   a twinkle set there would run all night at bedtime (out of scope, flagged
   in `data/holiday-effects-plan/report.md` §7).

Deliberately NOT done: no sung label (`spectra/services/sung_labels.py`'s
`EFFECT_SEEDS`). A sung word must never be able to pick a holiday look
mid-song.
