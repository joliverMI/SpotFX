---
name: holiday-scenes
description: >
  The "Holiday Twinkle" and "Holiday Chase" SPECTRA scenes (holiday-effects
  plan, Phase 2+3) — each shaped exactly like "House Fish" (Matrix `fish`,
  Strips `melt`, `single-color-effect` `gradient`) plus one more entry: the
  `holiday-strip` virtual on `twinkle` or `retro_chase`, clump_size 3 /
  gap_size 6, his tuned defaults approved live 2026-12-06. Written by
  scripts/seed_holiday_effect_scenes.py, which also adds both scenes to
  every house mode whose scene pool already names House Fish (skippable
  per mode with --skip-mode). Load before editing either scene, re-running
  the seeder, or reasoning about which house modes show them.
---

# Holiday Twinkle and Holiday Chase (phase 2+3)

`scripts/seed_holiday_effect_scenes.py`'s module docstring is the binding
statement: exactly which two files it writes, and why the Matrix/Strips/
gradient entries are copied VERBATIM off the live "House Fish" scene rather
than hardcoded. The short list of what matters reading it cold:

1. **Shaped exactly like House Fish, plus one entry.** Each scene carries
   House Fish's own Matrix (`fish`), Strips (`melt`) and
   `single-color-effect` (`gradient`) entries, read live off his saved
   scene rather than re-typed — House Fish is HIS data (5 fish, size 6,
   speed 0.16), and a hardcoded copy would silently diverge from what he
   tuned. The one new entry is the `holiday-strip` virtual: `twinkle` for
   Holiday Twinkle, `retro_chase` for Holiday Chase.
2. **`clump_size: 3.0, gap_size: 6.0` on the holiday-strip entry are HIS,
   approved live, overriding the effects' own pre-tuning note.** Both the
   twinkle-effect and retro-chase-effect skills' clump/gap sections had
   argued, from the fixture's native LED pitch, that the physical holiday
   string should carry clump 1 / gap 0 (or at most 3/3). The Admiral's
   actual 2026-12-06 tuning session ("Chase", "Done", "Do whatever I just
   saw while tuning") watched exactly 3-lit/6-dark groups on the real
   string and approved it as shown — his word on the day supersedes the
   pre-tuning math. Do not "fix" these two numbers back to 1/0 (or 3/3) on
   the strength of that math alone.
3. **No sequencer entry, no flare kinds, no responses, no
   `background_brightness` override** — exactly like House Fish, so the
   music engine never draws either scene (`selection_kernel.
   build_scene_candidates` needs a sequencer entry) and the colour set's
   own background field (his Christmas Classic card, red at 0.8) is what
   actually shows behind the string, untouched by this seeder.
4. **Added to every house mode whose scene pool already names "House
   Fish"** — not a hardcoded mode list — except any mode passed to
   `--skip-mode NAME` (repeatable), which is left alone entirely for that
   step only; the two scenes are still seeded into `scenes.json` either
   way. `--skip-mode` exists because the holiday strip has no `FixtureHook`
   in any mode yet, so whether it should run all night is undecided —
   pass e.g. `--skip-mode "Night light"` at apply time until that is
   settled. The flag works for any mode name, not only Night light, and an
   unrecognized name is refused rather than silently doing nothing.
5. **Idempotent and non-destructive**, same discipline as
   `seed_house_lighting.py`: dry run by default, deterministic (uuid5) ids
   so a re-run finds what it wrote, a scene or pool entry he has edited
   since seeding is KEPT (reported, not overwritten) unless `--overwrite`,
   every pre-existing entry is byte-compared before and after, and each
   changing file is backed up first.

## Re-running the seeder

Dry run first (prints whole-file diffs for both `scenes.json` and
`house_modes.json`). Decide which modes to skip (see point 4) before
passing `--apply` in the live checkout. Backups land in
`storage/spectra/backups/`.

## Executable proofs

`tests/test_seed_holiday_effect_scenes.py` (synthetic storage shaped like
his): the verbatim House Fish copy, the tuned `clump_size`/`gap_size`
defaults and missing `background_brightness`, the pool-addition rule, the
`--skip-mode` exclusion (direct and via the CLI, plus the unknown-name
refusal), idempotency, and the his-edit-is-kept rule.
