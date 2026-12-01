---
name: house-scenes
description: >
  House lighting's STARTING CONTENT (phase 4): the "House Star" and "House
  Fish" scenes, the "Calm - Evening" group and its three copies, the "Night
  Light" colour set, and the seven modes (Standard, Evening, Dim, Night
  light, Away, TV, TV paused) — all written by scripts/
  seed_house_lighting.py. Load before editing any of them, re-running the
  seeder, adding a mode, or mapping a new Home Assistant lighting word.
---

# House scenes and modes (phase 4)

`scripts/seed_house_lighting.py`'s module docstring is the binding
statement: what it writes, where every number came from (Home Assistant's
own scenes, read 2026-10-05), and the four decisions the
data encodes. The short list of traps:

1. **"Calm - Evening" is a group of COPIES.** A set fired by its own id
   wears EVERY enclosing group's overrides, alphabetically-last winning — a
   second group over Calm's own members would turn Standard (and every
   music show naming a Calm set) red. Never add Calm's originals to it.
2. **The house scenes have NO sequencer entry and no flares** — that is
   what keeps the music engine from ever drawing them
   (`selection_kernel.build_scene_candidates` builds from entries only).
   Adding one in the Sequencing tab puts a calm scene into music shows.
3. **The new sets are `scene_v2_opt_out`** (like the Calm members) so they
   never join a music colour pool; the house journey still travels them
   because the mode names them (drift_conductor's house pool).
4. **Breathing targets the `single-color-effect` VIRTUAL**, never the
   Singles category — that also holds `hues`, and the Hue bulbs are held
   over the bridge, never breathed.
5. **STANDARD is the one mode seeded with the COLOUR RE-ROLL on** (the
   Admiral, 2026-12-01: his three Calm colours had nothing moving between
   them, and he wants a discrete change, not a drift). Its `flow` carries
   `colour_change: "reroll"`, `reroll_every_min: 3.0`,
   `reroll_fade_s: 3.0` alongside `journey_deg_per_min: 0.0`; every other
   seeded mode stays on the model default `"drift"` at 0 °/min, i.e. still
   (see `spectra/services/house.py`'s `_reroll_colour`). The seeder only
   writes a mode that does not exist yet, so it never turns this on in his
   LIVE library — `scripts/enable_house_colour_reroll.py` is that opt-in
   (dry run by default, Standard alone, three `flow` keys, raw-dict edit).

## The modes

| Mode | HA words | Scene / colours | Crystal | Strips | Singles | Hue | Music |
|---|---|---|---|---|---|---|---|
| Standard | Daytime, Party | House Star / Calm (re-roll 3 min / 3 s) | 100% | 100% | 100% breathe | 3521 K full | show, Hue Hold switch |
| Evening | Evening | House Star / Calm - Evening | 100% | 100% | 100% | 2000 K / 2005 K full | show, switch |
| Dim | Dim | House Fish / Night Light | 100% | 100% | 100% | red-orange 50% / full | show, switch |
| Night light | Bedtime | House Fish / Night Light | 100% (fish only) | off | off | off | ignore |
| Away | Travel, Away | House Star / Calm | off | off | off | off | ignore |
| TV | TV | House Star / Calm - Evening | 100% | 100% (TV strip lent) | 100% | off | ignore |
| TV paused | TV paused | House Star / Calm - Evening | 100% | 100% | 100% | #ff9d31 29% / 2095 K 54% | ignore |

**Every WLED row's Level is 100% (D3a, 2026-10-12).** A WLED's master
brightness is Home Assistant's and Spectra never writes it, and a Level is
pixel brightness that MULTIPLIES with it. The first seed put HA's own WLED
preset brightnesses here (crystal 6/13/3/3/1.2/6%, strips 40/30/12/15/35%,
singles 100/100/50/30/60%) because Spectra owned the master brightness then;
those now belong to Home Assistant (per mode / time of day), and the two
are tuned together. `scripts/migrate_house_wled_levels_full.py` is the
one-time catch-up for his already-seeded library (dry run default,
`--apply` with `--spectra-url`, through `POST /api/house/modes`).

"unknown"/"unavailable" are deliberately unmapped (an HA restart keeps the
current mode). The seeder writes no Hue exclusion
(`HouseSettings.hue_excluded_lights` ships empty — every bulb, including
the Loft Ceiling Uplight and the three Ledge lights, is an ordinary
house-mode bulb; an earlier build seeded those four as excluded by
default, a wrong assumption corrected 2026-10-06). Seeding never switches
house lighting on (`HouseSettings.enabled`).

## House Fish's solo burst (2026-10-06)

His ask: "In house fish scene, give individual ones an occasional burst of
speed." The fish effect's `solo_burst_rate`/`_speed`/`_time` ship OFF
(rate 0), so this is HOUSE FISH's own data: `scripts/add_house_fish_
solo_burst.py` owns the values (4/min across the shoal, 2.5x, 0.8 s) and is
the narrow migration for his live scene — he saved House Fish himself
(5 fish, size 6, speed 0.16), so the seeder would leave it alone. It adds
the three keys to that one Matrix entry's params (raw-dict patch, backup,
dry run first) and KEEPS any value he already set. The seeder imports the
same values for a fresh seed. Sonic can retune them per scene with
`set_scene_entry_param` (scene "House Fish", target "Matrix"). The wall
the fish now anticipate (`wall_lookahead`) is the effect's own default and
needs no scene data — see the fish-effect skill.

## Re-running the seeder

Dry run first (prints whole-file diffs). It upserts by deterministic id;
an entry he edited since it was seeded is KEPT and reported unless
`--overwrite`. Run it in the live checkout with `--root /home/javi/SpotFX`
only after the code it needs (the `gradient` registry entry, the skip
looks, the switch) is deployed. Backups land in `storage/spectra/backups/`.

## Executable proofs

`tests/test_seed_house_lighting.py` (synthetic storage shaped like his);
the House Fish solo-burst migration and seeded params:
`tests/test_fish_wall.py`.
