---
name: house-lighting
description: >
  The house lighting ENGINE — spectra/services/house.py (modes, the gate,
  tick/reapply, the settings writer), house_fixtures.py (per-fixture
  power — never a WLED's brightness, which is Home Assistant's),
  house_energy.py (frame-rate caps, parking,
  send-on-change, audio pause), house_voice.py (Serenity's colours), and
  the Home Assistant seam (spectra/api/house.py), and HOUSE SEASONS
  (seasons.py, seasons_store.py, season_clock.py, models/season.py — the
  dated OVERLAY on a mode). Load before touching any of these modules,
  the House page's settings panel or Seasons tab, or Sonic's
  house_console.py. For the SEEDED CONTENT (the modes/scenes/colour sets
  scripts/seed_house_lighting.py writes), load house-scenes instead —
  that skill covers the data, this one covers the engine that runs it.
---

# House lighting engine

`spectra/services/house.py`'s module docstring (and docs/agents/house-lighting.md's "HOUSE
LIGHTING" sections, phases 1-4) are the binding statements. Fifteen things
worth knowing cold:

1. **INERT UNLESS THREE THINGS ARE ALL TRUE**: a mode is set, SPECTRA
   holds the room, and `HouseSettings.enabled` is True (the CUTOVER
   SWITCH, phase 4 — ships OFF, so adding house lighting never silently
   changed a music take before someone turned it on). `house.gate()`
   answers this in one call; check it before assuming anything here
   acts. **The order it asks its questions in is load-bearing**: a night
   run's redarken (`show_output.night_redarken_active()`) is asked about
   BEFORE ownership, because a redarken puts the engine on paper and
   ownership would answer REFUSED — and refused lifts every house-mode
   level and off-state through `set_base({}, {})` (HOUS-372-7 item 1,
   measured on the real lights). STANDBY is the only right answer for a
   hold that never takes the room.
2. **ONE SETTINGS WRITER FOR A FULL PATCH**: `house.apply_settings_patch(body)`
   is the exact merge `PUT /api/house/settings` has always done
   (voice_looks and energy sub-merges keep every OTHER field as he set
   it; `enabled`/`hue_excluded_lights` moving re-applies immediately).
   The HTTP route and Sonic's `house_console.py` (`set_house_lighting_
   enabled`/`set_house_energy`/`set_house_voice_look`) BOTH call this one
   function — never build a second merge beside it. `house.set_enabled
   (bool)` is the ONE exception: a narrower, in-process toggle of just
   the cutover switch (no body to merge), used by Light Show's "Turn
   house lighting on/off" actions — same end effect as the PUT, separate
   code path because Light Show runs in-process and has no body to PATCH.
3. **TWO THINGS NEVER MOVE BY VOICE**: `hue_excluded_lights` (a safety
   fence for a bulb a mode should never touch — empty by default; every
   bulb in his Spectra home, loft uplight and ledge lights included, is
   an ordinary house-mode bulb, and carving those four out as Home
   Assistant's was a wrong assumption, corrected 2026-10-06) and the
   seam-wiring fields (`tv_strips`, `voice_fixtures`, set once at cutover
   with River). All three stay readable through `get_house_settings`; none is in
   `house_console.ENERGY_KEYS` or any other write op. Don't add a write
   path for them without going back to the Admiral. The 2026-10-06
   correction only fixed what a FRESH `scripts/seed_hue_scope.py`/
   `scripts/seed_house_lighting.py` run writes — a room that already ran
   the old defaults needs the one-time
   `scripts/fix_loft_ledge_bulb_scope.py` (dry-run default, `--apply`
   with a required `--spectra-url`) to move the four bulbs out of
   `hue_scope.json`'s `"excluded"` map and clear them from the live
   `hue_excluded_lights` through this exact `apply_settings_patch` path.
4. **A MODE IS A PERSON'S PICK; HOME ASSISTANT'S WORD IS A CLOCK.**
   `house.set_mode(mode=..., source="sonic")` behaves exactly like a
   House page press — it holds until HA's own `lighting_mode` next
   changes, not until the next tick. `house_console.set_house_mode`
   already resolves a mode by name (exact, then close match) — reuse that
   pattern, don't add id-based lookup.
5. **A RESTING CAP WAITS FOR THE GLIDE** (2026-11-29, his report: "when I
   change from house mode on to off and vice versa, the 1d strips like TV
   Backlight get really flashy and stroby"). `house._enter` pushes NO caps
   and records what the mode wants (`_rt.caps_pending`/`caps_due_at`);
   `_settle_caps` (from `_maintain`) pushes them once the glide is over,
   and `_forget_pending_caps` drops them unpushed when the layer steps
   down, hands in to the music or goes on standby inside the glide. Don't
   "fix" a cap that isn't in force yet by pushing it in `_enter` again:
   the hand-over into and out of a mode is owed the room's FULL rate, and
   a 1D strip whose cap is below its configured rate (his 10 fps singles,
   20 fps TV-backlight virtual against 62/30) shows a capped transition as
   a flicker. The second half of that fix is in `fx/devices/__init__.py`
   (`_release_due`: a frame-rate change may not burst the per-device
   timing buffer) — see `docs/agents/devices-and-ownership.md`.
6. **THE ENERGY BLOCK ACTS ONLY WHILE THE LAYER IS ACTIVE** (same gate as
   #1) — `resting_fps`/`park_idle`/`send_on_change`/`keepalive_s`/
   `audio_pause_after_s` are real-time knobs over `fx/device_rate.py` and
   `fx/device_output.py`; an energy edit re-enters the current mode
   (`house.reapply()`) so a changed default lands now, not at the next
   mode switch.
7. **"PLAYING" MEANS PLAYING ON AN ALLOWED DEVICE (the Admiral,
   2026-10-09)** — `house.deps.playing`/`_default_playing` (NOT
   `bridge.is_playing()` directly) is the choke point `mode.music ==
   "show"`'s hand-in/hand-out, `scene_deferral()` and
   `house_overrides_display()` route through; it reads False unless
   `bridge.device_name()` matches `RoomControlState.
   music_device_allowlist` — a FIELD ON THE SETTINGS-CONSOLE ROOM MODEL
   (`spectra/services/room_controls.py`), not `HouseSettings`, so it's
   edited through `RoomControlsBar.tsx`'s "Music devices" field or
   Sonic's `get_music_device_allowlist`/`set_music_device_allowlist`
   (settings domain, NOT this module's `house_console.py`). A device
   switch mid-song hands out immediately (`deps.music_device_mismatch`),
   skipping `music_debounce_s`, which still governs a genuine stop.
   **`house.confirmed_wrong_device()` is a SEPARATE, standalone
   predicate** (mode active AND confirmed playing AND device not
   allowed) that `response_deferral()` checks UNCONDITIONALLY — flares/
   charge/lull/drop/drop-sequence members/update flares are silenced by
   a disallowed device even under "calm" (whose own policy otherwise
   keeps them playing through music regardless of resting). The SAME
   predicate gates the Light Show's High/Low cue arms at `engine.py`'s
   `_show_cue` wiring — those are otherwise deliberately independent of
   `scene_change_mode`/`mode.music`, so don't assume a change to
   `response_deferral()` alone reaches them; both call sites must be
   checked. A manual Fire button / scene-change arm is never gated by
   any of this. See `house.py`'s own "THE MUSIC-DEVICE GATE" docstring
   section. **An Absorb Music window's songs read as NOT playing here too**
   (`_default_playing` returns False while `bridge.absorb_holds_lights()`,
   2026-10-20): they play with the house silent, so a "show" mode never
   hands in to them; the rest of the stand-down is
   `spectra/services/absorb_hold.py`.

8. **A WLED'S BRIGHTNESS IS HOME ASSISTANT'S (the Admiral, 2026-10-12,
   `data/wled-bri-audit/report.md`)** — `house_fixtures.py`'s "BRIGHTNESS
   IS HOME ASSISTANT'S" / "POWER FOLLOWS THE MODE" docstring sections are
   the binding statement. No payload anywhere carries `bri` (or `maxbri`):
   `fx/utils.py::WLED._wled_request` refuses one and
   `tests/test_wled_never_writes_bri.py` drives that transport and its
   real callers and asserts the refusal fires. Power writes
   are exactly `{"on": true|false}`, due only when the EFFECTIVE mode or a
   fixture's target changes (`HouseState.power_applied`, durable — a
   restart under the same mode writes nothing); there is NO drift check,
   so an HA "off" stands until the next mode change. `own_brightness`/
   `owned_brightness` are retired (a PUT naming either is refused by name,
   `house.RETIRED_SETTINGS`). Mode `level`/`music_level` are pixel
   brightness and MULTIPLY with HA's brightness. Don't add a brightness
   write back to "fix" a dim fixture — ask HA (River) instead.
9. **A TV STRIP'S POWER IS HOME ASSISTANT'S TOO (2026-11-12,
   fm/tv-handback-no-off)** — the one exception to "power follows the
   mode": a TV strip (`HouseSettings.tv_strips`,
   `house_fixtures.is_tv_strip`) is never sent `{"on": ...}` by any path
   (mode off list, override, mode power-on, post-release hand-back,
   `night_power.owned()`). Lent: `{"live": false}` only. Not lent: just
   streamed. The 2026-10-05 "switch a mode-off strip off unless Hyperion is
   confirmed streaming" gate is retired — it darkened the strip under a
   playing Roku. `tests/test_house_fixtures.py::
   test_no_path_ever_writes_power_to_the_tv_strip` holds it.
10. **MEDIA LIGHTING ARMS THE WHOLE AUTOMATIC SIDE (the Admiral,
   2026-11-30, routed through River)** — Home Assistant's
   `input_boolean.media_lighting`, POSTed to `/house/media-lighting`.
   `house.media_lighting()` is the predicate (never reported = ON). While
   it is OFF, `media_mode()` answers None (no TV / TV paused overlay — the
   clock mode and every fixture's clock look stay) and
   `effective_music()` / `effective_music_hue()` answer `"ignore"` /
   `"hold"` for EVERY mode. **READ THOSE TWO FUNCTIONS, NEVER
   `mode.music` / `mode.music_hue` DIRECTLY** — a new direct reader
   silently ignores the flag, which is the one way to break this feature
   without failing a test you thought to write. The TV strip's loan to
   Hyperion is deliberately OUTSIDE the flag
   (`house_fixtures.lend_reasons` reads `media_active()`/`tv_music`/
   `tv_power` itself) — and only while the LG TV itself reads on; off,
   Spectra keeps the strip regardless of the flag, TV Music or media
   (fm/tv-off-spectra-owns, 2026-12-03). A flip applies at once, OFF over
   `MEDIA_LIGHTING_OFF_GLIDE_S` (5 s). No stored mode is written: the one
   data change (Evening's `music_hue` `hold` -> `room`, and NOTHING else —
   **never `music`**, which carries his own tuned `"calm"` on Standard,
   Evening and Dim) is `scripts/migrate_media_lighting_modes.py`, run at
   deploy, `--modes` defaulting to Evening alone.
   **SPECTRA ALSO PULLS THE FLAG BACK AT STARTUP** — HA POSTs it only on
   change, so a report sent while SPECTRA is down was lost (it was, at the
   deploy). `house.pull_media_lighting()` reads
   `input_boolean.media_lighting` through `ha_client.get_state` and adopts
   it (`source` `"ha-pull"`); HA wins over the persisted value, a later
   POST wins over the pull, and unconfigured/unreachable/missing/
   unreadable keep the stored value and log once.
   `house.run_media_lighting_pull_supervised()` retries every 60 s ONLY
   while HA was unreachable. `tests/test_house_media_lighting.py` holds
   all of it.
11. **A RESTING MODE'S COLOURS EITHER DRIFT OR RE-ROLL — NEVER BOTH (the
   Admiral, 2026-12-01: "I don't want it to 'drift' because I don't want
   them to blend. I want them to discretely change")** —
   `HouseFlow.colour_change` picks which. `"drift"` (the model default, so
   every stored mode keeps today's behaviour) is the colour journey at
   `journey_deg_per_min`, untouched. `"reroll"` HOLDS the journey and
   `house._reroll_colour` lands a different card from the mode's own pool
   every `reroll_every_min` over ONE fade of `reroll_fade_s`.
   Four things are easy to get wrong here:
   * **`journey_override()` returns 0 °/min under re-roll, NEVER None.**
     None means "no house mode is resting" — the walk goes back to the
     GLOBAL set pool at the scene's pace and Force Colour can hold it
     again. 0 °/min is `drift_conductor._journey_leg`'s own documented
     "the walk holds" case over the mode's own pool.
   * **The POOL'S own draw rules do the excluding.** With >1 card,
     `_draw(exclude_id=...)` skips the card showing; with ONE card — his
     Standard's shape, a single `"Calm"` GROUP over three sets — the
     group's authored rotation (`color_set_groups._pick_member`:
     cycle/wrap or weighted, Palette Sync, exclude_current) is what picks
     the next member, and resolving it is what advances that rotation.
     Don't add a second exclusion layer. A pool that resolves to the set
     already showing is left alone (no fade from a colour to itself).
   * **The clock SLIDES while anything holds the room**
     (`_reroll_pause_reason`: music playing, a media source on, Force
     Colour pinned, an active gradient; standby/off/refused never reach
     `_maintain` at all). It is in-memory and restarts from every
     `_enter`, so a Spectra restart or a resume waits a full interval
     instead of bursting. Status reports `colour.paused_because` /
     `next_reroll_in_s`.
   * **The re-roll clock resets ONLY when the flow clock's scene actually
     FIRED, never merely because the flow clock came due (fixed
     2026-12-01).** `_flow_scene` returns `{}` without firing when the
     pool holds nothing but the scene already showing, Force Scene is
     pinned, or the fire is skipped; stamping `last_reroll_at` outside
     `scene_fired` starves every re-roll interval longer than the flow
     clock's own — his live Standard (`scene_every_min` 1.0 against
     `reroll_every_min` 3.0) could never reach 3 minutes.
     `tests/test_house_lighting.py::
     test_a_flow_clock_that_fires_nothing_does_not_starve_the_reroll` holds
     it. `spectra/api/house.py::validate_mode` also warns when
     `0 < scene_every_min < reroll_every_min`, since even fixed, a faster
     scene clock means a scene fire usually lands the colour instead of
     the re-roll.
   His LIVE modes are turned on by
   `scripts/enable_house_colour_reroll.py` (dry run by default, Standard
   alone) — never by an automatic migration. `tests/test_house_lighting.py`
   §9 and `tests/test_enable_house_colour_reroll.py` hold it.

12. **A SEASON IS AN OVERLAY, APPLIED AT `current_mode()` AND NOWHERE
    ELSE** (2026-12-01; `spectra/services/seasons.py` is the binding
    statement). `house.current_mode()` returns
    `seasons.overlay(mode)` — his authored mode with the active season's
    scene pool, colour pool, fixture hooks, Hue looks and flow numbers laid
    over a `model_copy`. Every consumer in this module already takes a
    `HouseMode` from that one function, so all thirteen of them
    (`_eligible_scenes`, `_eligible_cards`, `_apply_scene_and_colour`,
    `_flow_scene`, `_reroll_colour`, `journey_override`, `build_plan`,
    `motion_targets`, `mode_off_devices`, `hue_directive`, `music_levels`,
    `house_fixtures`, `status_dict`) are seasonal at once and none of them
    knows a season exists. Things that are easy to get wrong here:

    * **`house_modes.json` IS NEVER WRITTEN BY IT.** Turning a season off
      restores his look exactly because nothing ever changed it. Do not add
      a path that "applies" a season by editing a mode — that is the pool
      swap this design exists to replace, and it leaves no undo.
    * **`overlay()` NEVER RAISES** and `model_copy(update=...)` does NOT
      re-validate, so validation belongs on the season's WRITE
      (`api/house.py::validate_season`), never at overlay time. On any
      trouble his authored mode comes back unchanged — `media_lighting()`'s
      own safe direction.
    * **`music`, `music_hue`, `ha_aliases`, `id`, `name` and `transitions`
      are structurally unreachable** (`models/season.py::FORBIDDEN_KEYS`;
      `build_overlay` asserts they are never in the update dict). A season
      cannot disarm the music show.
    * **The boundary is ONE `_enter`**, compared in `_tick_locked` beside
      the `updated_ms` check, keyed on `seasons.stamp(mode)`. The stamp is
      MODE-AWARE, so a season that does not name the showing mode costs no
      glide. A press takes `button_glide_s`, the date clock
      `clock_glide_s`. A `music: "show"` mode returns earlier in
      `_tick_locked`, so a flip mid-song lands at the hand-out for free.
    * **THE SLEEP CLAUSE** (AGENTS.md's "no automated light action while the
      house is asleep", and the date clock is a new automated path):
      `seasons.quiet_mode_reason()` holds the paint back while the
      effective mode ignores music and never moves (his Night light) or
      switches everything off (his Away); `validate_season` REFUSES a flow
      overlay on the first shape at authoring time. Both are mechanical —
      no mode name is hardcoded anywhere.
    * **The date clock** (`season_clock.py`, pure, no I/O) runs from
      `house.tick()` before the lock. `auto_enabled` ships ON (his own
      answer) and is inert until `scripts/seed_seasons.py` writes some
      seasons. A person's pick is MANUAL and holds until the clock's answer
      DIFFERS from the one recorded when the pick was made. Two seasons
      claiming one day: the higher `priority`, then the NARROWER window —
      which gives New Year's Eve its three days inside Christmas with
      nothing authored. Windows wrap New Year with no December special
      case. Winter and Hanukkah ship with NO windows, so Home Assistant and
      a person drive them.
    * **The deploy pair**, both dry-run by default and neither ever
      touching a live process: `scripts/seed_seasons.py` (ten seasons,
      colour pools only — no scene pool, no fixture hook, no flow, each
      left to him for a stated reason) and
      `scripts/restore_house_resting_colours.py` (his 2026-11-30 pools
      back under them, `updated_ms` deliberately untouched so the running
      engine spends no glide).

13. **`handed_off` IS A FOURTH VOICE STATE, FIXED AND SPECTRA-TIMED
    (2026-12-13)** — `house_voice.py`'s solid red in place of River's
    spoken "Passing along to River". It is deliberately NOT in
    `VOICE_STATES`/`DEFAULT_VOICE_LOOKS`/`HouseSettings.voice_looks`
    (`spectra/models/house_mode.py`): those three stay the rollback-safety
    boundary `HouseSettings._states` enforces (an unknown `voice_looks` key
    is refused outright), so `handed_off`'s colour
    (`house_voice.HANDED_OFF_COLOR`/`HANDED_OFF_LEVEL`) lives as a plain
    constant instead — never user-editable, never saved into the library.
    Home Assistant sends no end call: `set_voice("handed_off")` starts an
    `asyncio` loop timer (`HANDED_OFF_HOLD_S`, 1 s) that fades it out over
    `HANDED_OFF_FADE_S` (0.3 s); `expire()`'s matching check is the
    backstop when no loop is running (every ordinary test) or the timer is
    lost. While the red shows, `processing`/`responding`/`idle` are a
    no-op skip — never repainted, never shortened, never replayed once it
    lets go; `listening` cuts in at once and cancels the timer; a second
    `handed_off` restarts it. See `docs/agents/house-lighting.md`'s
    matching bullet and `docs/HOUSE_HA_SEAM.md`'s Voice (R8) section.
14. **A HELD COLOUR IS PART OF THE BASE, NOT AN OVERLAY ABOVE IT
    (HOUS-413-1, 2026-12-27)** — `FixtureOverride.color` ("#rrggbb") is
    read by `build_plan()` into `show_output.set_base`'s second legal
    state, `"steady"`, with the rgb in its parallel `colors` map. That one
    choice is the whole design: a Light Show hold and the voice already sit
    above the base, the music hand-in's `set_base({}, {})` already takes
    the resting look off the room and the hand-out already re-derives it,
    the #598 standby already keeps the base installed for a night, and a
    mode's own `off` already wins inside the same dict — so a held colour
    can never light a fixture a mode switches off. **TWO TRAPS.** (a)
    `plan.power_off` must stay narrowed to `state == "dark"`; every key of
    `states` used to be a fixture to switch off, and an unnarrowed line
    there switches off the very strip the colour is held on. (b) Spectra
    drops the colour ITSELF on an effective-mode change
    (`house_fixtures.drop_held_colors(held_colour_stamp())`, asked from
    `_tick_locked` only on a tick a mode is driving the room) — never rely
    on Home Assistant's null, whose failure mode for a colour is an amber
    dining table standing for days. Whether a TV / TV-paused overlay drops
    it is the one named constant `HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY`
    (True; the Admiral, 2026-12-27). A colour arriving MID-mode re-pushes
    the base through `_settle_held_colours()`, the only reason the resting
    layer re-pushes its own base. Read-back:
    `color`/`color_showing`/`color_hidden_by` on every fixture row, so a
    panel can never show a colour that is not on the strip. See
    `docs/HOUSE_HA_SEAM.md`'s "Held colour" section,
    `data/fixture-color-plan/report.md` §§4-8 and
    `tests/test_house_held_colour.py`. **A BARE `{"state": null}` DROPS THE
    WHOLE OVERRIDE, COLOUR INCLUDED** (2026-12-27): `set_fixture` fills in
    `color`/`lent_to` as None whenever `power is None` and the caller named
    neither, because the seam document calls that body a hand-back of the
    whole fixture, not of its power alone. A field sent in the same body
    still wins. When you touch this, test the body the panel really sends —
    passing `color=None` alongside only ever proves the colour-null path.
15. **WHILE THE OTHER ENGINE HOLDS THE LIGHTS, THE MODE IS THE HOUSE
    PROGRAM'S** — `gate()` is refused then, so `scene_deferral()`,
    `response_deferral()` and `confirmed_wrong_device()` ask
    `house_program.in_charge()` first and answer from the house program's
    mode, read from its `GET /api/house/mode` once a second
    (`spectra/services/house_program.py`); the remote engine offers the
    music show from `house_program.music_show_wanted()`, which keeps
    house.py's debounce. Calm sends nothing on that engine (`music_part()`
    is the one place that decides it), under `room` the house program
    holds the Hue Hold switch's areas itself (from its commit `789571d`),
    and the mode's music levels are the music show's base levels. Until
    the house program answers after a restart or a switch, or while nothing
    reads it (`waiting()`, keyed on the record's `switch` counter) the music show offers nothing
    and music changes nothing; an answer with no mode runs the music as
    with no mode, `asleep` or not. A new music-driven path that reads a
    mode needs the same `in_charge()` and `waiting()` questions.
    docs/agents/house-lighting.md's last section.

## Sonic reach

`spectra/services/house_console.py`, domain `"house"`. Inside a mode:
`house_status`, `list_house_modes`, `set_house_mode`, `create_house_mode`,
`set_house_mode_setting` (its `MODE_SETTINGS` map gained `colour_change`,
`reroll_every_min`, `reroll_fade_s` on 2026-12-01), `set_house_fixture`,
`set_house_hue`,
`set_house_mode_pool` (all pre-existing). HOUSE SEASONS, added 2026-12-01:
`list_seasons`, `set_season`, `set_season_dates_enabled`, `create_season`,
`set_season_pool`, `set_season_fixture`. House-wide, added 2026-10-06:
`get_house_settings` (reads everything, including the read-only fields),
`set_house_lighting_enabled` (his ruling: BOTH directions by voice),
`set_house_energy`, `set_house_voice_look`. Deleting a mode, and anything
that writes Home Assistant's own facts (mains, TV Music, media, voice
state) stay out — River's side of the seam, or an irreversible act on his
authored library. DELETING A SEASON stays out for the same reason, and so
do a season's DATE WINDOWS — the anchors are a small structured language
rather than a sentence, and one got wrong by voice would move the whole
house on the wrong day; the Seasons tab authors them. The MEDIA LIGHTING
flag (2026-11-30) is one of those
Home Assistant facts: it has no Sonic op, since his own control for it is
the media dashboard's button. `house_status` reports it.

ON THE NEW SYSTEM (the ownership record's owner is `engine`) every one of
these operations goes to the house program instead of `house_store`:
`light_system.by_system` wraps each `OPERATIONS` handler and calls the
same-named handler in `spectra/services/house_program_console.py`, which
reads and writes the house program over its HTTP API
(`spectra/services/house_program.py`, the one client, which also follows
the house program's mode for the music show). Same names, same
input schemas, so Sonic's tool list does not change with the system.
`set_house_energy` and `set_house_voice_look` are refused there, with the
reason: the house program takes those only with each copy from Disco
Lights. `tests/test_house_program.py` holds the routing.
`docs/agents/engine-port.md`'s "The pages on the two systems" has the
rest.

Build item C13's own discipline: every `HouseSettings` field must be
either reachable through a write op or on a named read-only list —
`tests/test_house_console.py::
test_every_house_settings_field_is_settable_or_read_only` holds that by
walking the real model.

## Proofs

`tests/test_house_engine_hooks.py`, `tests/test_house_fixtures.py`,
`tests/test_house_energy.py`, `tests/test_house_voice.py`,
`tests/test_house_console.py`, `tests/test_house_seam_api.py`,
`tests/test_house_media_lighting.py`, `tests/test_house_lighting.py`,
`tests/test_house_program.py`,
`tests/test_enable_house_colour_reroll.py`,
`tests/test_seasons_window.py`, `tests/test_seasons_overlay.py`,
`tests/test_seasons_api.py`, `tests/test_season_console.py`,
`tests/test_seed_seasons.py`, `tests/test_season_types_contract.py`,
`scripts/check_house_summary.mjs`, `scripts/check_mode_chip_hold.mjs`,
`scripts/check_season_types_contract.mjs`.
