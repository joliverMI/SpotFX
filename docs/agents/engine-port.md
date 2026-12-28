# The engine port

The one interface the music program, the Light Show and the pages use to
reach a light engine. Today the only engine is the vendored LedFX pipeline
(`fx/`) running inside the SPECTRA process, and SPECTRA reaches it by
importing `fx` directly from many files (50 today). `spectra/engine_port/` defines the
port and wraps today's engine in it.

**Reads are routed; writes are not yet.** The music program, the Light Show
and the pages read who holds the lights, the light list and what the engine
is doing through `spectra.engine_port.light_engine()`. Later parts move the
writes, and take each moved file off the import list in the same change.

## What is where

| File | What it holds |
|---|---|
| `spectra/engine_port/messages.py` | Every message: plain, versioned, JSON-shaped frozen dataclasses. Imports nothing from `fx`. |
| `spectra/engine_port/port.py` | `EnginePort`, the typed protocol: one async method per request, one async iterator per feed. `REQUESTS` and `FEEDS` map each kind to its method and reply; `send()` and `watch()` dispatch a decoded message. |
| `spectra/engine_port/in_process.py` | `InProcessEngine`: the port over today's calls. The only file under `spectra/engine_port/` that imports `fx`. |
| `spectra/engine_port/fx_imports_allowed.txt` | The files under `spectra/` allowed to import `fx` directly. It may only shrink. |
| `scripts/check_fx_imports.py` | The check that holds that list; `tests/test_fx_import_allowlist.py` runs it with the test gate. |
| `tests/test_engine_port_messages.py`, `tests/test_engine_port_in_process.py` | The message rules, and every in-process write, read and feed, offline: a headless host, a temporary ownership record and temporary settings files. |

## The rules every message follows

- **Plain and versioned.** On the wire a message is
  `{"v": 1, "kind": "<kind>", ...fields}`. `decode()` refuses another
  version (`WrongVersion`) and an unknown kind (`UnknownKind`). A reader
  keeps the fields it does not know (`extra`) and writes them back out, so
  adding a field keeps the version; changing what a field means bumps
  `PROTOCOL_VERSION`.
- **No live object crosses.** Construction checks every field against its
  annotation and deep-copies its containers: an `fx` object, a numpy array
  or a callable is refused by field name, and a sender that keeps changing
  its own dict or list never changes a message already made.
- **A badly shaped value is refused by name.** `MessageError` names the
  field (`SetLevel.level`, `Timing.delay_ms`, ...). A yes/no field takes
  only `true` or `false`, never `1` or `"yes"`.
- **A settings message changes only the fields it carries.**
  `MoveSettings.params`, `TellValues.values`, `SetGroupConfig.patch` and
  `SaveLight.config` are partial and merge into what the engine holds.
  `SetSteadyScale` and `SetGainMasks` are the exceptions by design: each
  carries the whole picture, as today's calls do.
- **One definition per shape.** `Timing`, `Refusal`, `GroupWrite`,
  `Ownership` and `HandoverState` are defined once and reused.
- **A refusal comes back as a reply, never an exception.** `WriteResult`,
  `OwnershipReply`, `ReleaseReply`, `SettingsResult` and `Groups` carry
  `ok` and a `Refusal(code, detail)`, with the code one of
  `REFUSAL_CODES`: `released`, `handing-over`, `not-ready`,
  `out-of-scope`, `ownership`, `not-armed`, `not-prepared`, `other-song`,
  `scene-gone`, `repeat-mark`, `invalid`, `failed`. Today's
  `FacadeExecutor` drops a write silently while the host is starting or
  the group is outside a scoped take; the in-process engine checks both
  first and answers `not-ready` or `out-of-scope` instead.

### Time values

Each time value names its unit in its field name (`_ms`, `_s`) and is one
of three things; `messages.py`'s docstring is the authority and
`docs/SPECTRA_TIMING_CONVENTIONS.md` carries the row.

- A **duration** (`transition_ms`, `glide_ms`, `fade_s`, `attack_s`,
  `hold_s`, `decay_s`, `delay_ms`, `background_fade_s`, `stale_after_s`):
  never negative.
- A **moment**, whose name also names its clock: `_steady_s` is seconds on
  the engine host's steady clock (`time.monotonic()`, the clock
  `fx.device_output` and the audio hub already stamp with); `_wall_s` is
  wall-clock seconds, used only for the ownership record's own times.
- The one **offset**, `SetLightOffset.timing_offset_ms`: the OFFSET family,
  negative fires that light earlier, the same field as
  `DeviceSettings.timing_offset_ms`. No message carries a LEAD, so nothing
  on the port adds a lead to an offset.

### Room brightness

`MoveSettings` and `TellValues` carry the authored level. The in-process
engine lands them through `FacadeExecutor.glide`/`jump`, which scale
`brightness` and `background_brightness` by the room's brightness multiplier
as they do for today's callers, so a sender never scales them itself.
`SetEffects` is different: `fx_seam.apply_writes` does not scale, so its
sender sends the levels it wants lit, as `scene_compiler.py` does today.

### Writes as they are made, and planned writes

A write with no `timing` lands as it arrives. The music program sends each
write the moment it makes it, never batched. A write with `timing` is
planned:

- It names `Timing.at_steady_s` (a moment) or `Timing.delay_ms` (from when
  the engine receives it), exactly one. `Timing.due_steady_s()` is the one
  place a delay becomes a moment.
- `Timing.song` names its song (the Light Show names its show). The engine
  refuses a planned write for any song other than the one `NowPlaying`
  last named (`other-song`), including after `NowPlaying` named none.
- `Timing.scene`, when set, must still be showing, checked when the write
  arrives and again just before it lands (`scene-gone`).
- `Timing.mark`, when set, lands at most once per engine (`repeat-mark`
  while one is waiting or after one landed). A write refused or cancelled
  before it lands frees its mark, so it can be sent again. The engine
  remembers the newest 4096 landed marks.
- A moment already past lands at once: late rather than never.
- The reply to a planned write says it was accepted and when it is due
  (`WriteResult.due_steady_s`). A refusal at the moment it lands can no
  longer answer the sender, so the engine logs it and keeps the newest 50
  in `EngineStatus.recent_refusals`.

Until something sends `NowPlaying`, the engine has not been told a song or
scene and lands planned writes without those two checks.

## Message map

Each message, the call it lands on in `InProcessEngine`, and today's
callers that would send it once they move onto the port.

| Message | Lands on (today's call) | Today's callers |
|---|---|---|
| `SetEffects` | `fx_seam.apply_writes`, inside `background_fade.fading()` when `background_fade_s` is set | `scene_compiler.py:500, 503`; `flare_preview_hold.py:353, 361, 457, 699, 701, 932`; `room_preview.py:145, 194, 224`; `av_sync_pattern.py:144, 374`; `room_effects.py:767, 813, 935`; `dark_light.py:370` |
| `MoveSettings` | `FacadeExecutor.glide` when `glide_ms` > 0, else `jump` | `drift_conductor.py:562, 810, 813, 1315`; `scene_response.py:1814, 1821, 1877`; `param_watchdog.py:476, 479` |
| `TellValues` | `FacadeExecutor.jump`: the values effects are told each tick | `pulse_feed.py:332`; `scene_response.py:2421` (the flare punch) |
| `SetGroupConfig` | `fx_seam.set_virtual_config` | `dark_light.py:427` |
| `SetGroupActive` | `fx_seam.set_virtual_active` (`persist` false: on live, stored off) | `room_effects.py:415, 418`; `room_mapping.py:764, 768` (`transient_activate`, which `room_effects.py:411` calls) |
| `CreateEffect` | `fx_seam.set_virtual_effect` | `room_mapping.py:765` (`transient_activate`) |
| `SetOutputState`, `SetLevel`, `Flash` | `device_output.set_state`, `set_level`, `flash` | `show_output.py:504, 530, 572, 587, 749, 764, 781, 860, 867` |
| `ClearOutput` | `device_output.clear`, `prune` (`settled_only`), `clear_all`; `clear_withheld` (`withheld`) | `show_output.py:794, 795, 939, 949, 977, 978` |
| `SetSuspension` | `device_output.suspend` and `pulse_modulation.suspend` | `show_output.py:911, 914, 979`; `show_mods.py:280, 354` |
| `SetSteadyScale` | `device_output.set_scale_provider` with a lookup over the sent map | `show_output.py:958, 984` |
| `SetPulseMod`, `ClearPulseMods` | `pulse_modulation.set_mod`, `clear`, `prune` | `show_mods.py:135, 289, 320, 323, 335, 343, 353` |
| `SetBackgroundFade` | `background_fade.set_default_s` | `room_controls.py:1615` |
| `SetGainMasks` | `virtual_gain_mask.apply_masks` with fresh arrays | `room_effects.py:273, 923` |
| `NowPlaying` | kept by the engine for the planned-write checks | none yet |
| `Take` | `handover.run_handover(SPECTRA, production_sides(...))`, refused `not-armed` unless the handover latch is armed | `api/ownership.py:355, 438` |
| `Release` | `release.release_room` | `api/ownership.py:494` |
| `RecoverHandover` | `light_ownership.recover_stale_handover` | `app.py:289`; `engine.py:1156`; `api/ownership.py:509`; `flare_preview_hold.py:116` |
| `GetLights` | `device_console.list_devices`, which also carries the light types and their fields (`device_schema`) and the applied delays | `api/devices.py:66`; `api/av_sync.py:140`; `api/rooms.py:391`; `av_sync_pattern.py:312`; `device_console.py:574` |
| `SaveLight` | `device_console.create_device` (`light_type`) or `update_device` (`light`) | `api/devices.py:74, 99`; `device_console.py:588, 593` |
| `SetLightOffset` | `device_console.set_timing_offset_ms` | `api/devices.py:90`; `device_console.py:603` |
| `SetGroupCategories` | `device_console.set_virtual_categories` | `api/devices.py:82`; `device_console.py:608` |
| `CreateCategory`, `RenameCategory`, `DeleteCategory` | `device_console.create_device_category`, `rename_device_category`, `delete_device_category` | `device_console.py:621, 627, 632` (Sonic's operations) |
| `GetCatalogue` | `device_model.list_categories`, `category_effect_options`, `effect_types`, `effect_params`, `pre_drop_looks` and the `*_EFFECTS` sets; each category's groups | `api/registry.py:32-41`; the category reads (`list_categories`, `get_virtuals_for_category`, `get_all_virtual_ids`, `resolve_scope`) in `scene_compiler.py`, `color_set_groups.py`, `drop_switch.py`, `dark_light.py`, `show_output.py` and `show_mods.py` |
| `GetGroups` | `fx_seam.get_virtuals` (each group's effect and config) | `room_preview.py`, `room_effects.py`, `commissioning.py`; the `active_effect` reads at `param_watchdog.py:280` and `show_actions.py:1053` |
| `GetFreshness` | `live.render_stall`, `live.liveness` | `api/ownership.py:516, 534` |
| `GetStatus` | `light_ownership.load`, `device_output.snapshot`/`withheld`/`suspended`, `pulse_modulation.snapshot`, `device_timing.delays_ms`, `background_fade.default_s`, `virtual_gain_mask.stats`, `fx_seam.stats`, `activation_report.status`, `live.audio_status` | `app.py:203`; `api/ownership.py:228, 617`; `show_output.py:113, 1009`; `show_mods.py:375`; `room_effects.py:422, 988`; `av_sync_session.py:402` (one light's applied delay, `device_timing.delay_s`); the `light_ownership.load` rows below |
| `WatchPreview` → `PreviewFrame` | a `VIRTUAL_UPDATE` listener on the live host, newest frame per group | `device_preview.py:562` |
| `WatchSound` → `SoundFrame` | `live.hub.subscribe`, drained every `PUMP_INTERVAL_S` | `av_sync_audio_ref.py:132` |
| `KeepLooks` → `LooksHeld` | the engine's own copy of the house looks, by key (below, "House looks") | `house_looks.py` (`_send`) |
| `GetLooks` → `Looks` | the same copy | none yet: the new house program reads it |

## Immediate reads

Many readers cannot await, so `EngineReads` (part of `EnginePort`) has plain
methods beside the messages. They return plain data and raise what today's
call raises. An engine in another process answers them from its own copy.
`GET /liveness` reads freshness with the `GetFreshness` message and the
registry page reads `GetCatalogue`.

| Read | Today's call |
|---|---|
| `owner`, `ownership_record`, `begin_refusal` | `light_ownership.load`, its `to_json`, `check_can_begin` |
| `categories`, `category_groups`, `all_groups`, `resolve_groups` | the same reads in `fx.device_model` |
| `lights` | `device_console.list_devices` (the Devices list) |
| `running_lights`, `running_effects` | each running device's type and online flag; each group's effect type |
| `light_delay_s`, `background_fade_s` | `device_timing.delay_s`, `background_fade.default_s` |
| `output_state`, `output_suspended`, `withheld_lights` | `device_output.snapshot`, `suspended`, `withheld` |
| `pulse_changes`, `gain_mask_stats` | `pulse_modulation.snapshot`, `virtual_gain_mask.stats` |

### Reads left where they are

| Reads | Why |
|---|---|
| The effect registry helpers of `fx.device_model`, `fx.device_schema` and the helpers in `fx/effects/*` (`scene_compiler.py`, `scene_response.py`, `scene_console.py`, `drift_conductor.py` and others) | They describe what an engine understands and hold no engine state; they wait for the shared contract module below. |
| `handover.py`, `release.py`, `release_fade.py`, `live_host.py`, `frame_watchdog.py`, `ownership_reconciler.py`, `device_relocation.py`, `activation_report.py`, `dark_fixture_watch.py`'s device | The engine's own work, which an engine behind the port does for itself. |
| `fx_seam.py`, `fx_executor.py`, `device_console.py` | The port's writes and its Devices list land on them. |
| `param_watchdog.py`'s live effect | Needs the live object: it reads the effect's tweens in flight. |
| `device_preview.py`'s frame listener, `av_sync_audio_ref.py`'s hub | Needs the live object: `WatchPreview` and `WatchSound` deliver differently, so moving them is its own change. |
| `show_output.py`'s target resolution and labels, `show_mods.py`'s host | Needs the live object: house lighting calls the same functions with its own host. |
| `preview_layout.py`'s active flags | Reads the host `device_console` picks between live and stored. |
| `second_account.status`, `hue_scope`, `hue_freeze`, `fx.utils` address reads | Account and network settings, not engine state. |

## Uses that share a live object each frame

The four named for checking are the particle hand-off, pulse changes,
gain masks and the background fade. Each, and every other per-frame
sharing found, is written as a message. None is unsolved.

| Use | Where | What is shared today | On the port | Status |
|---|---|---|---|---|
| Particle hand-off | `spectra/services/phase_partner.py:69, 77` (reads `particle_handoff.PHASE_HOLD_MAX_S`); `scene_response.py:3687` (the lull hand-off answer); `scene_compiler.py:500` (the cut) | Nothing crosses each frame. The outgoing effect leaves its particle snapshot in `fx/effects/particle_handoff.py`'s registry and the incoming effect adopts it on its first draw, both inside the engine. SPECTRA decides only the switch and the lull hand-off answer. | The switch is `SetEffects` with `cut` and `program`; the lull hand-off answer is told values (`TellValues`). The snapshot stays inside the engine. `PHASE_HOLD_MAX_S` is a constant and moves with the contract code (below). | Solved |
| Pulse changes | `spectra/services/show_mods.py:135, 320, 335` (`set_mod`), `323, 343, 353` (`clear`), `280, 354` (`suspend`), `289` (`prune`), `375` (`snapshot`); `show_output.py:914` (`suspend`) | `fx/pulse_modulation.py`'s map, which effects read every frame; SPECTRA writes plain numbers into it. | `SetPulseMod`, `ClearPulseMods` (`settled_only` prunes), `SetSuspension.groups`, `EngineStatus.pulse_mods`. | Solved, built |
| Gain masks | `spectra/services/room_effects.py:273, 923` (`apply_masks`), `988` (`stats`) | `virtual_gain_mask.apply_masks` keeps the numpy arrays it is handed (`np.asarray` copies nothing) and the renderer multiplies them into every frame. The room effect hands a fresh set each tick at `TICK_HZ` 15 (`room_effects.py:114`). | `SetGainMasks`: the whole set as plain floats, replacing the last set as today; the in-process engine builds fresh arrays nobody else holds. `EngineStatus.gain_masks` gives `stats()`. A remote engine receives every mask 15 times a second while a room effect runs. | Solved, built |
| Background fade | `spectra/services/dark_light.py:370` (`with background_fade.fading(fade_s)`); `room_controls.py:1615` (`set_default_s`) | `fading()` sets a context variable that the effects' background change reads on the same call stack, so it works only while the write and the render share a process. | `SetEffects.background_fade_s`: the engine applies the writes inside its own `fading()`. `SetBackgroundFade` sets the default. | Solved, built |
| Steady scale | `spectra/services/show_output.py:481` (`steady_scale`), `958, 984` (`set_scale_provider`) | A SPECTRA function the renderer calls per light per frame: the room dimmer times the room effect's gain. | `SetSteadyScale`: the whole map of light to scale, sent whenever it changes; an empty map at default 1.0 removes it. While a room effect runs the map changes 15 times a second, and a remote engine receives it at that rate. | Solved, built |
| Preview frames | `spectra/services/device_preview.py:562` (the `VIRTUAL_UPDATE` listener, handler at 540-560) | The listener receives each frame's numpy pixel array from the render thread. | `WatchPreview` → `PreviewFrame`: base64 RGB bytes, newest frame per group. | Solved, built |
| AV Sync's sound reference | `spectra/services/av_sync_audio_ref.py:132` (`hub.subscribe`), `71` (`live.hub`) | A subscription on the live audio hub, drained in the SPECTRA process. | `WatchSound` → `SoundFrame`: the block's centre moment, its energy in dB and its sample count. | Solved, built |
| The running effect | `spectra/services/param_watchdog.py:272, 280-281`; `show_actions.py:1053` | Each reads `virtual.active_effect` off the live host on demand. | `GetGroups`: each group's effect and config, as data. | Solved, built |
| Freshness | `spectra/services/live_host.py:262-263` (listeners that stamp each group's last frame) | Engine-internal: the listeners stay with the engine. | `GetFreshness`: live, fresh, each group's age and any render stall. | Solved, built |

## House looks

House lighting shows a scene through the music program's own fire path
(`house._apply_scene_and_colour` → `scene_sequencer.fire_scene_by_id(origin="house")`
→ `scene_compiler.fire_scene`), so a separate house program cannot show a
scene by itself. `spectra/services/house_looks.py` works each house scene
out ahead of time as a **look**: the ordered base writes that show one scene
in one colour card at one energy, with no music state, kept in the engine
through `KeepLooks`. Its module docstring is the binding statement; in short:

- **Which looks.** Every scene in a house mode's pool, and in each mode
  with each season's overlay laid over it, by every colour card in the
  pool, at the mode's `flow.intensity`. A group card gives one look per
  member as the group wears it (the member overlaid by the group's own
  entries, `color_set_groups.resolve_group_member`) and one of each member
  named by its own id. Picks of weight 0 and disabled or missing scenes and
  cards make none. `build_look()` (and `POST /api/house/looks`) builds one
  more on request for any scene, colour card (and member) and energy; an
  unknown name is refused by name.
- **How.** `scene_compiler.fire_scene(dry_run=True)` with the house's own
  arguments: the energy as intensity, the colour card resolved as the fire
  resolves it, `display_mode=scene_sequencer.HOUSE_DISPLAY_MODE`. A dry run
  shares every step with the real fire up to the write seam and returns the
  writes the seam would get, so it is the recorder; nothing is sent and no
  store is written. A look shows by sending its writes as one `SetEffects`
  (`Look.set_effects(glide_ms)`).
- **Version.** A SHA-256 of the scene as stored, the colour cards it wears
  (including every group whose entries overlay a set named by its own id),
  the energy, the display mode the house fires at, the light-group layout
  and the code in `CODE_FILES`. Saving one scene or colour card changes
  only the versions of the looks that use it.
- **Kept current.** `run_supervised()` (started in `app._standalone_lifespan`)
  watches the four stores' file signatures, because colour sets are saved
  by spot-effects in another process and scripts write `scenes.json`
  directly; on a change it rebuilds only the looks whose version moved and
  sends the engine what changed, or the whole set when the engine's
  `LooksHeld` shows its copy differs (a restarted remote engine). It first
  looks one `WATCH_EVERY_S` after the start. A refresh runs on the event
  loop, so it parses each store once, however many looks it builds
  (`color_sets.holding`), and gives the loop back between looks.
- **Proof.** `tests/test_house_look_frames.py` (via `tests/house_look_run.py`)
  replays looks on virtual lights in stepped mode against today's house fire
  of the same scene and card: 0 frames differ for House Star, House Fish,
  Holiday Twinkle and Holiday Chase in three cards each and for one look on
  request. `tests/test_house_looks.py` holds the pools, the versions, the
  refusals and the engine's copy.

### What a look cannot carry

A look is the fire's own writes. These are worked out at fire time from
room state, or re-worked by the engine after the fire, so a program that
shows a look must do them itself or leave them out:

| What | Where | Why a look does not hold it |
|---|---|---|
| The colour journey: the wheel walks the room's palette every leg, at the house mode's own pace | `drift_conductor.py:508` (`tick`), `564` (`_colour_leg`), `980` (`_journey_leg`, the house pace at 999-1002), `163` (`LEG_S`); `house.py:1036` (`journey_override`); `color_journey.py:163` (`active_journey`) | Re-worked every 20 s from the room's wheel position; the look holds the palette as fired. |
| Gradient drift: the 2D drift gradient, when one is active, replaces the wheel journey as the room's colour source | `drift_conductor.py:605-613` (`_colour_leg`), `1173` (`effective_gradient_id`), `1326` (`_gradient_leg`); `house.py:2448` (the re-roll waits for it) | Re-worked every leg from the stored gradient; the look holds the palette as fired, and showing it over an active gradient fights it. |
| Declared drift (creep, follow) | `drift_conductor.py:508` (`tick`), `219` (`Mechanism`) | Re-worked every leg. None of the house or holiday scenes declares drift today. |
| The same-scene re-fire palette | `scene_compiler.py:469` (`refire_palette`) | Live only: a re-fire of the scene showing wears the palette the journey has turned it to. |
| A one-colour effect born at the song's intensity and tempo | `scene_compiler.py:475` (`pulse_fire_overlay`) | Live only, from the song position. A house fire has no song. |
| The room brightness multiplier | `scene_compiler.py:481` | Applied to the bytes sent, never to the writes. |
| The glide and entry ramp | `scene_compiler.py:485-487`; `house.py:2365-2369` (the house passes `transition_ms`) | Chosen at show time: the press glide or the clock glide. `Look.set_effects(glide_ms)` takes it. |
| Which member a group wears | `color_set_groups.py:177` (`_pick_member`: a cursor, and the palette-sync anchor at 192) | Chosen at fire time. There is one look per member; the house program picks. |
| Dice and random bindings | `scene_compiler.py:457` (`FireContext`) | Rolled again at every fire; a look holds one roll and says so (`Look.rolled`). No house look rolls today. |
| A flow-clock fire with no colour named | `house.py:2410-2413`; `scene_compiler.py:312` (`room_active_set`, the Force Colour pin at 357) | Wears whatever set the room wears then; the look of that set by its own id matches only while no Force Colour pin is set. |
| A colour-only change (the mode keeps its scene) | `house.py:2388` → `house.py:467` → `drift_conductor.py:817` (`apply_set_directly`) | Not a scene fire, so no look: it re-colours the writes the conductor already holds. |
| Gates: a disabled scene, mode availability, dwell, Force Scene | `scene_sequencer.py:124` (`fire_scene_by_id`); `house.py:2337` (Force Scene) | Decided at fire time; the export leaves disabled scenes and cards out and builds the rest. |
| A held colour: a light held on one colour by its fixture override | `house.py:2107` (`_apply_held_colours`); `show_output.py:694` (`set_base`, the "steady" state) | Part of the mode's own base layer, laid from the fixture overrides each time the mode is applied. It replaces the scene's picture on that light; the scene's writes do not know of it. |
| A thematic transition program between two effects | `scene_compiler.py:377` (`transition_program_for`), `492-493` | Chosen at fire time from the effects showing, and only for a fire with no `transition_ms`; a house fire always passes one, and so does `Look.set_effects(glide_ms)`. |
| House motion (a holiday look's speed) | `house.py:2561` (`_apply_motion`) | A glide sent after the fire from the mode's `motion` setting. |
| What the engine does after a fire | `engine.py:1082` (`on_scene_fired`): the conductor's baseline, the Light Show's scene-change hooks | Side effects of a real fire; showing a look triggers none of them. |

Output-side house behaviour (`house_fixtures.py` power, withheld lights,
`house_energy.py` frame caps, the Hue scope) acts on what is sent, not on
the scene's writes, and stays with the house program. So do a season's Hue
looks and fixture hooks (`seasons.py:163`, `build_overlay`): of a season's
overlay, looks take the scene pool, the colour pool and `flow.intensity`.

## What the port leaves out, and why

- **The engine's own work**: starting and stopping the live host
  (`live_host.py`), the handover and release steps (`handover.py`,
  `release.py`, `release_fade.py`), the render-plane dead-man
  (`frame_watchdog.py`), the activation report (`activation_report.py`),
  `ownership_reconciler.py` and `device_relocation.py`. An engine behind
  the port does these for itself; `Take`, `Release`, `RecoverHandover`,
  `GetFreshness` and `GetStatus` are their faces on the port.
- **House lighting** (`house*.py`, `ambient.py`, `api/house.py` and
  `show_output.py`'s base and overlay functions): withheld lights,
  frame-rate caps, send-on-change, the Hue freeze and scope. It stays on
  today's engine; the house is not one of the three users this port
  serves. Only its looks cross the port (above, "House looks"). `EngineStatus.withheld` shows the house's withheld lights, and
  `ClearOutput.withheld` covers the one place the Light Show clears them
  (`show_output.py:795`, when the room is released).
- **Camera and night work** (`room_mapping.py`, `night_run.py`,
  `night_take.py`, `night_held_dark.py`, `sconce_wait.py`,
  `fixture_brightness.py`): stays on today's engine.
- **The second account switch** (`api/second_account.py`): a stored
  account setting that lives in `fx`, not an engine concern.
- **Contract code that holds no engine state**: the effect sets and the
  helpers over the effect registry in `fx/device_model.py`
  (`get_param_meta`, `param_catalogue`, `accent_param_for`,
  `bg_color_blocked`, `round_int_params`, the word-shape timings), the
  told-key constants and key helpers in `fx/effects/*`,
  `transition_program`, `particle_handoff.PHASE_HOLD_MAX_S` and the
  `word_shape_keys.next_seq` counter. They describe what an engine
  understands, so they belong in a shared contract module both sides
  import. Until a later part makes one, their files stay on the list.

## Reaching fx through the live host

These uses reach `fx` objects through `live_host.live.host` (or a helper
returning it) without importing `fx`, so the import check cannot see
them. They are direct uses all the same, and a file is not off the engine
until these are gone too. Line numbers are as of this change.

| File | Lines | Program | What it reads or does |
|---|---|---|---|
| `spectra/services/show_output.py` | 351, 391, 422, 429, 436, 466 | Light Show | target resolution, light labels, which lights ambient holds, the target list: `host.devices` and `host.virtuals` |
| `spectra/services/show_mods.py` | 64, 86 | Light Show | which groups and lights a Light Show target names: `host.virtuals` and `host.devices` |
| `spectra/services/param_watchdog.py` | 274 | music | each group's `active_effect` |
| `spectra/services/device_preview.py` | 539, 569 | music | the listener above, and which host it is attached to |
| `spectra/services/device_console.py` | 104-122, 365 | music | the running host for device reads and writes |
| `spectra/services/preview_layout.py` | 333 | music | whether each stored group is active on the running host |
| `spectra/services/av_sync_audio_ref.py` | 71 | music | the audio hub |
| `spectra/services/activation_report.py` | 223, 381, 391, 407 | music | a device's config and activation, for the report |
| `spectra/services/dark_fixture_watch.py` | 512 | music | a device, for the dark-fixture watch |
| `spectra/services/release.py` | 159, 161 | music | the host handed to the Hue release fade |
| `spectra/services/handover.py` | 530 | music | engine-side: the host handed to the facade |
| `spectra/services/ownership_reconciler.py` | 505, 511 | music | engine-side: the running devices |
| `spectra/services/house.py` | 2063, 2149, 2170, 2803, 2859 | house | the house's own devices and host |
| `spectra/services/house_restart.py` | 73, 131, 291, 334 | house | the house's own devices and host |
| `spectra/services/house_energy.py` | 199, 259, 284, 310 | house | the house's own devices and host |
| `spectra/services/house_fixtures.py` | 265 | house | the house's own devices and host |
| `spectra/services/ambient.py` | 452, 654, 657, 941, 943, 1029, 1031, 1098, 1115, 1118, 1281, 1288, 1519, 1523, 1581, 1583 | house | the house's own devices and host |
| `spectra/api/house.py` | 168 | house | the house's own devices and host |
| `spectra/services/night_held_dark.py` | 338, 380, 453-456, 549, 679, 802 | camera and night | held dark's devices and running effects |

## The import list, and how it shrinks

`spectra/engine_port/fx_imports_allowed.txt` names every file under
`spectra/` that imports `fx` directly: the 50 catalogued below and
`spectra/engine_port/in_process.py`, the port's own engine.
`scripts/check_fx_imports.py` (run by `tests/test_fx_import_allowlist.py`,
or by hand with `python scripts/check_fx_imports.py`) fails when:

- a file under `spectra/` imports `fx` (`import fx...`, `from fx...`, or
  `importlib.import_module`/`__import__` with a literal `fx` name) and is
  not on the list: reach the engine through `spectra/engine_port` instead;
- a listed file no longer exists or no longer imports `fx`: take it off
  the list in the same change;
- `spectra/` imports a module outside `spectra/` and `fx/` that imports
  `fx`, directly or through further modules, so code cannot leave the list
  by moving out of `spectra/`;
- a file it has to read is not UTF-8 or does not parse;
- the list names a file the list at the merge-base with the default branch
  did not: the list may only shrink, so there is no way to add one;
- the list at the merge-base cannot be read.

Where the list does not exist at the merge-base yet, the check says so and
skips only the growth comparison.

### Renaming or splitting a listed file

The list is matched by path, so a new path is never added to it, and there
is no override.

- **Split:** the code that imports `fx` stays in the listed file. A new file
  split from it reaches the engine through the port.
- **Rename, or a split that moves the `fx` code:** first move that code onto
  the port in the same change, then take the old path off the list.


## Catalogue of direct fx uses

Every direct use of `fx` inside `spectra/`, by file. Line numbers are as of
this change; the check keeps the file list current, not the line numbers.
`spectra/engine_port/in_process.py` is the port itself and is left out.

- **Kind**: *read* reads engine state or stored engine data; *write*
  changes engine state or stored engine data, or makes an engine object;
  *type only* names a constant, a state name, an exception or record
  class, or a type, and touches no state.
- **Program**: *music* is the music program and the pages that serve it
  (scenes, flares, drops, transitions, room effects over the show, the
  device, registry, ownership and AV Sync pages); *house* is house
  lighting; *Light Show* is `/show` (`show_output.py` except its house
  base and overlay functions, and `show_mods.py`); *camera and night* is
  room mapping and capture, the night run and take, held dark, the sconce
  wait and fixture brightness.

Totals: 454 uses (one `fx` name on one line) in 301 rows across 50
files; by kind 154 read, 96 write and 204 type only; by program 315
music, 37 Light Show, 68 house and 34 camera and night.

#### `spectra/api/house.py`

Imports at line 162.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 163 | `device_model.list_categories` | read | house |

#### `spectra/api/ownership.py`

Imports at line 147.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 278, 290, 397, 541, 552 | `light_ownership.SPECTRA` | type only | music |
| 356, 417, 439, 495 | `light_ownership.OwnershipError` | type only | music |
| 376, 377 | `light_ownership.WORLDS` | type only | music |
| 509 | `light_ownership.recover_stale_handover` | write | music |
| 571 | `light_ownership.HANDING_OVER` | type only | music |
| 574 | `light_ownership.RELEASED` | type only | music |

#### `spectra/api/second_account.py`

Imports at line 39.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 51, 57 | `second_account.status` | read | music |
| 56 | `second_account.set_enabled` | write | music |

#### `spectra/services/ambient.py`

Imports at lines 295, 689, 702.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 470 | `light_ownership.load` | read | house |
| 482 | `light_ownership.RELEASED` | type only | house |
| 690 | `hue_scope.put` | write | house |
| 705, 735 | `hue_scope.allowed_pairs` | read | house |

#### `spectra/services/dark_light.py`

Imports at lines 315, 367, 391.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 370 | `background_fade.fading` | write | music |

#### `spectra/services/device_console.py`

Imports at lines 81, 108, 371, 400, 443, 455, 496, 541.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 112 | `light_ownership.SPECTRA` | type only | music |
| 112 | `light_ownership.load` | read | music |
| 168 | `device_model.CATEGORIES_FILE` | read | music |
| 178 | `device_model.CATEGORIES_FILE` | write | music |
| 191 | `device_model.refresh` | write | music |
| 195, 200, 256 | `device_model.list_categories` | read | music |
| 372 | `facade.handle` | read | music |
| 402, 423, 435, 437, 583, 665, 682 | `device_schema.device_types` | read | music |
| 403 | `device_schema.all_fields` | read | music |
| 410, 547 | `device_timing.delays_ms` | read | music |
| 419 | `device_schema.validate_config` | read | music |
| 444, 497 | `facade.handle` | write | music |
| 456 | `utils.generate_id` | read | music |
| 580 | `device_schema.fields_for` | read | music |

#### `spectra/services/device_preview.py`

Imports at lines 290, 536.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 294 | `light_ownership.SPECTRA` | type only | music |
| 562 | `events.Event.VIRTUAL_UPDATE` | type only | music |

#### `spectra/services/device_relocation.py`

Imports at lines 111, 155.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 116 | `devices.wled.discover_peer_addresses` | read | music |
| 156 | `config.save_config` | write | music |

#### `spectra/services/device_settings.py`

Imports at line 159.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 160 | `device_timing.apply_offsets` | write | music |

#### `spectra/services/drift_conductor.py`

Imports at lines 209, 777.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 210 | `device_model.get_param_meta` | read | music |
| 794 | `device_model.bg_color_blocked` | read | music |

#### `spectra/services/drop_switch.py`

Imports at lines 181, 182.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 230, 242, 282 | `device_model.CENTRE_BURST_EFFECTS` | type only | music |
| 231, 284 | `device_model.DROP_FIREWORKS_EFFECTS` | type only | music |
| 232, 233, 712 | `device_model.DROP_SWITCH_EFFECTS` | type only | music |
| 236 | `device_model.LULL_HANDOFF_EFFECTS` | type only | music |
| 246, 252, 263, 534 | `effects.transition_program.program_name` | read | music |
| 276, 753, 761 | `effects.lull_handoff.DEFAULT_KEEP` | type only | music |
| 485 | `effects.transition_program.INFALL` | type only | music |
| 487 | `effects.transition_program.ERUPTION` | type only | music |
| 489 | `effects.transition_program.LENSING` | type only | music |
| 491, 503 | `effects.transition_program.FOUNTAIN` | type only | music |
| 493, 505 | `effects.transition_program.SHOAL_BREAK` | type only | music |
| 495 | `effects.transition_program.SHOALING` | type only | music |
| 497, 507 | `effects.transition_program.UNRAVEL` | type only | music |
| 509 | `effects.transition_program.WIND` | type only | music |

#### `spectra/services/engine.py`

Imports at lines 65, 390.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 405 | `device_model.word_shape_form_min_s` | read | music |
| 1126 | `light_ownership.ActivationGrant` | type only | music |
| 1132 | `light_ownership.SPECTRA` | type only | music |
| 1132 | `light_ownership.require_grant` | read | music |
| 1156 | `light_ownership.recover_stale_handover` | write | music |

#### `spectra/services/fixture_brightness.py`

Imports at line 52.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 132 | `utils.WLED_BRIGHTNESS_TIMEOUT_S` | type only | camera and night |

#### `spectra/services/flare_preview.py`

Imports at lines 248, 249, 273, 274, 297, 298.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 250 | `effects.pulse.PulseAudioEffect.schema` | read | music |
| 253 | `device_model.PULSE_FLARE_EFFECTS` | type only | music |
| 275 | `effects.fish.Fish2d.schema` | read | music |
| 278 | `device_model.BIG_FISH_EFFECTS` | type only | music |
| 281 | `effects.fish.big_fish_cross_s` | read | music |
| 282 | `effects.fish.BIG_FISH_POKE_FLOOR` | type only | music |
| 299 | `device_model.SAURON_SURGE_EFFECTS` | type only | music |
| 302 | `effects.sauron.surge_visible_s` | read | music |

#### `spectra/services/flare_preview_hold.py`

Imports at line 221.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 331 | `effects.word_shape_keys.KEYS` | type only | music |
| 333 | `effects.word_shape_keys.NOT_TOLD` | type only | music |

#### `spectra/services/frame_watchdog.py`

Imports at line 78.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 234, 289 | `light_ownership.SPECTRA` | type only | music |
| 240 | `light_ownership.HANDING_OVER` | type only | music |
| 242 | `light_ownership.RELEASED` | type only | music |
| 293 | `light_ownership.load` | read | music |

#### `spectra/services/fx_executor.py`

Imports at line 117.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 125 | `facade.out_of_scope` | read | music |
| 139 | `facade` | read | music |
| 156, 160 | `facade.handle` | write | music |

#### `spectra/services/fx_seam.py`

Imports at lines 43, 156, 232, 244, 274, 289, 404.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 158, 421 | `facade` | read | music |
| 176 | `light_ownership.load` | read | music |
| 177 | `light_ownership.SPECTRA` | type only | music |
| 183 | `light_ownership.RELEASED` | type only | music |
| 233 | `facade.handle` | read | music |
| 245, 275, 290, 432, 438 | `facade.handle` | write | music |
| 340 | `device_model.round_int_params` | read | music |
| 411 | `facade.out_of_scope` | read | music |

#### `spectra/services/handover.py`

Imports at lines 118, 119, 490, 516, 627.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 232 | `light_ownership.OwnershipRecord` | type only | music |
| 246 | `light_ownership.check_can_begin` | read | music |
| 270, 384, 393, 430, 498, 660, 707 | `light_ownership.SPECTRA` | type only | music |
| 272 | `light_ownership.begin_handover` | write | music |
| 277, 280 | `light_ownership.RELEASED` | type only | music |
| 298, 360 | `light_ownership.abort` | write | music |
| 303 | `light_ownership.mark_quiesced` | write | music |
| 381 | `light_ownership.commit` | write | music |
| 477, 485 | `host.VENDORED_DEVICE_TYPES` | type only | music |
| 498 | `light_ownership.mint_activation_grant` | read | music |
| 520 | `hue_freeze.pending` | read | music |
| 520 | `hue_freeze.set_pending` | write | music |
| 530, 632 | `facade.set_host` | write | music |
| 706 | `light_ownership.load` | read | music |

#### `spectra/services/house.py`

Imports at lines 1111, 1645, 1773, 1790, 1869, 1954, 2058, 2565, 2752, 2850.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 1112, 2857 | `light_ownership.SPECTRA` | type only | house |
| 1112, 2853 | `light_ownership.load` | read | house |
| 1646, 1905, 1956 | `device_rate.set_caps` | write | house |
| 1774, 1809 | `device_rate.clear` | write | house |
| 2059 | `device_model.get_virtuals_for_category` | read | house |
| 2577 | `device_model.motion_param_for` | read | house |
| 2580 | `device_model.get_param_meta` | read | house |
| 2760 | `device_rate.caps` | read | house |
| 2855 | `light_ownership.RELEASED` | type only | house |
| 2889 | `device_output.withheld` | read | house |

#### `spectra/services/house_console.py`

Imports at line 238.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 239 | `device_model.list_categories` | read | house |

#### `spectra/services/house_energy.py`

Imports at lines 186, 308, 327.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 189 | `device_rate.set_park_idle` | write | house |
| 193 | `device_output.set_send_on_change` | write | house |
| 311, 344 | `device_rate.park_idle` | read | house |
| 318 | `device_rate.idle` | read | house |
| 346 | `device_output.send_on_change_setting` | read | house |

#### `spectra/services/house_fixtures.py`

Imports at lines 293, 300, 307, 1057, 1694, 1728, 1742.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 295, 302 | `utils.WLED` | read | house |
| 309 | `light_ownership.RELEASED` | type only | house |
| 309 | `light_ownership.load` | read | house |
| 1060 | `device_output.set_withheld` | write | house |
| 1701 | `device_output.suspended_scope` | read | house |
| 1702 | `device_output.suspended` | read | house |
| 1706, 1731, 1765 | `device_output.withheld` | read | house |
| 1716 | `device_output.STATE_DARK` | type only | house |

#### `spectra/services/house_restart.py`

Imports at lines 84, 161, 330.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 90 | `device_rate.caps` | read | house |
| 91 | `device_output.withheld` | read | house |
| 166 | `light_ownership.SPECTRA` | type only | house |
| 166 | `light_ownership.load` | read | house |
| 178 | `device_rate.set_caps` | write | house |
| 179 | `device_output.set_withheld` | write | house |
| 180 | `hue_freeze.set_pending` | write | house |
| 332 | `hue_freeze.take_consumed` | write | house |
| 333 | `hue_freeze.clear` | write | house |

#### `spectra/services/house_voice.py`

Imports at lines 219, 241, 277.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 221, 246 | `device_output.withheld` | read | house |
| 224, 251 | `device_output.set_withheld` | write | house |
| 315 | `device_output.is_withheld` | read | house |

#### `spectra/services/live_host.py`

Imports at lines 44, 45, 46, 47, 541, 1248, 1257.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 247, 317, 1242 | `host.FxHost` | type only | music |
| 262 | `events.Event.VIRTUAL_UPDATE` | type only | music |
| 263 | `events.Event.VIRTUAL_PAUSE` | type only | music |
| 319, 395 | `audio_ingest.AudioIngestHub` | type only | music |
| 321, 1250 | `audio_ingest.HubMelbankSource` | type only | music |
| 391 | `light_ownership.ActivationGrant` | type only | music |
| 427 | `light_ownership.SPECTRA` | type only | music |
| 427 | `light_ownership.require_grant` | read | music |
| 432 | `host.FxHost` | write | music |
| 480 | `audio_ingest.AudioIngestHub` | write | music |
| 483 | `audio_ingest.LiveDeviceSource` | write | music |
| 542 | `device_timing.clear` | write | music |
| 938, 1116 | `device_output.is_withheld` | read | music |
| 1249, 1250, 1258 | `effects.audio.AudioAnalysisSource` | write | music |
| 1251 | `audio_ingest.HubMelbankSource` | write | music |

#### `spectra/services/lyric_events.py`

Imports at line 722.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 725 | `effects.word_shape_keys.DEFAULT_FORM_S` | type only | music |
| 727 | `effects.word_shape_keys.DEFAULT_HOLD_MAX_S` | type only | music |
| 727 | `effects.word_shape_keys.DEFAULT_HOLD_S` | type only | music |
| 729 | `effects.word_shape_keys.release_s_for` | read | music |

#### `spectra/services/night_held_dark.py`

Imports at lines 449, 499, 554, 624, 636, 700, 805, 814.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 460 | `virtuals.Virtuals.BLACKOUT_EFFECT_TYPE` | type only | camera and night |
| 461 | `virtuals.Virtuals.BLACKOUT_EFFECT_CONFIG` | type only | camera and night |
| 505 | `device_output.clear_flush_tracking` | write | camera and night |
| 508 | `device_output.last_flush_zero` | read | camera and night |
| 562 | `device_output.withheld` | read | camera and night |
| 564 | `device_output.set_withheld` | write | camera and night |
| 566 | `device_output.suspended` | read | camera and night |
| 567, 632, 701, 813 | `device_output.suspend` | write | camera and night |
| 638, 816 | `light_ownership.SPECTRA` | type only | camera and night |
| 638, 816 | `light_ownership.mint_activation_grant` | read | camera and night |

#### `spectra/services/night_run.py`

Imports at lines 618, 623, 1141.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 619 | `light_ownership.load` | read | camera and night |
| 624 | `light_ownership.SPECTRA` | type only | camera and night |
| 1161 | `light_ownership.RELEASED` | type only | camera and night |

#### `spectra/services/night_take.py`

Imports at lines 359, 487.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 370, 488, 518 | `light_ownership.load` | read | camera and night |
| 371, 514 | `light_ownership.RELEASED` | type only | camera and night |
| 403, 490 | `light_ownership.SPECTRA` | type only | camera and night |

#### `spectra/services/ownership_reconciler.py`

Imports at lines 175, 502.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 531 | `utils.get_local_ip` | read | music |
| 571 | `light_ownership.load` | read | music |
| 572 | `light_ownership.SPECTRA` | type only | music |

#### `spectra/services/param_watchdog.py`

Imports at line 272.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 281 | `effects.DummyEffect` | type only | music |

#### `spectra/services/phase_partner.py`

Imports at line 69.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 77 | `effects.particle_handoff.PHASE_HOLD_MAX_S` | type only | music |

#### `spectra/services/phase_preview.py`

Imports at lines 431, 453, 454, 480, 512.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 433 | `effects.pre_drop.KINDS` | type only | music |
| 467 | `device_model.PRE_DROP_EFFECTS` | type only | music |
| 468, 514 | `device_model.PHASE_EFFECTS` | type only | music |
| 481 | `effects.phase_grammar.DEFAULT_BREATH_S` | type only | music |
| 482 | `effects.lull_dark.DEFAULT_MAX_DARK_S` | type only | music |
| 483 | `effects.phase_grammar.breath_keys_for` | read | music |
| 487 | `effects.phase_grammar.BREATH_AT_KEY` | type only | music |
| 488 | `effects.phase_grammar.BREATH_KEY` | type only | music |

#### `spectra/services/pre_drop_play.py`

Imports at lines 47, 155.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 51, 184 | `effects.pre_drop.KIND_SPIKE` | type only | music |
| 52, 185 | `effects.pre_drop.KIND_INTRO` | type only | music |
| 110 | `effects.pre_drop.KINDS` | type only | music |
| 156 | `device_model.pre_drop_looks` | read | music |
| 164 | `effects.pre_drop.resolve_look` | read | music |

#### `spectra/services/pulse_feed.py`

Imports at line 66.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 277, 285, 311, 325 | `device_model.ENERGY_FED_EFFECTS` | type only | music |
| 296 | `device_model.ENERGY_ONLY_EFFECTS` | type only | music |

#### `spectra/services/release.py`

Imports at line 121.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 217 | `light_ownership.OwnershipRecord` | type only | music |
| 235 | `light_ownership.load` | read | music |
| 236 | `light_ownership.release` | write | music |
| 240 | `light_ownership.RELEASED` | type only | music |

#### `spectra/services/release_fade.py`

Imports at lines 167, 215.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 168 | `hue_scope.put` | write | music |
| 216 | `hue_scope.allowed_pairs` | read | music |

#### `spectra/services/room_controls.py`

Imports at lines 1613, 1954.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 1615 | `background_fade.set_default_s` | write | music |
| 1960 | `device_model.word_shape_form_min_s` | read | music |
| 1964 | `device_model.word_shape_hold_x` | read | music |

#### `spectra/services/room_effects.py`

Imports at line 101.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 273, 923 | `virtual_gain_mask.apply_masks` | write | music |

#### `spectra/services/room_mapping.py`

Imports at line 667.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 668 | `light_ownership.SPECTRA` | type only | camera and night |
| 668 | `light_ownership.load` | read | camera and night |

#### `spectra/services/scene_compiler.py`

Imports at lines 43, 386.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 70 | `device_model.get_param_meta` | read | music |
| 100, 227 | `device_model.bg_color_blocked` | read | music |
| 116 | `device_model.accent_param_for` | read | music |
| 189 | `device_model.ONE_COLOUR_EFFECTS` | type only | music |
| 392 | `effects.transition_program.program_name` | read | music |

#### `spectra/services/scene_console.py`

Imports at lines 137, 848.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 635, 774 | `device_model.effect_params` | read | music |
| 647, 736, 803 | `device_model.param_catalogue` | read | music |
| 648, 651 | `device_model.effect_types` | read | music |
| 770 | `device_model.get_param_meta` | read | music |
| 851, 874 | `device_model.pre_drop_looks` | read | music |
| 857 | `effects.pre_drop.resolve_look` | read | music |

#### `spectra/services/scene_response.py`

Imports at lines 427, 428, 430, 954, 2865, 2896, 2948.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 804 | `effects.lull_dark.keys_for` | read | music |
| 829, 864 | `effects.lull_handoff.DEFAULT_KEEP` | type only | music |
| 939, 950 | `effects.word_shape_keys.DEFAULT_HOLD_MAX_S` | type only | music |
| 964 | `device_model.word_shape_hold_x` | read | music |
| 1014 | `device_model.ONE_COLOUR_EFFECTS` | type only | music |
| 1015, 3462, 3482, 3646 | `device_model.STRIP_PHASE_EFFECTS` | type only | music |
| 1137, 2314, 2463, 2468, 2583, 3163 | `device_model.get_param_meta` | read | music |
| 1869 | `device_model.FLARE_PUNCH_EFFECTS` | type only | music |
| 1878 | `effects.lull_dark.PUNCH_KEY` | type only | music |
| 1879 | `effects.lull_dark.PUNCH_HOLD_KEY` | type only | music |
| 2716 | `device_model.FIREWORK_BURST_EFFECTS` | type only | music |
| 2756 | `device_model.BLOB_RUSH_EFFECTS` | type only | music |
| 2796, 2840 | `device_model.PULSE_FLARE_EFFECTS` | type only | music |
| 2866 | `effects.fish.BIG_FISH_POKE_FLOOR` | type only | music |
| 2869 | `device_model.BIG_FISH_EFFECTS` | type only | music |
| 2897 | `effects.sauron.SURGE_POKE_FLOOR` | type only | music |
| 2900 | `device_model.SAURON_SURGE_EFFECTS` | type only | music |
| 2953 | `effects.word_shape_keys.next_seq` | write | music |
| 2955 | `effects.word_shape_keys.keys_for` | read | music |
| 2960 | `device_model.WORD_SHAPE_EFFECTS` | type only | music |
| 2965 | `effects.word_shape_keys.FORM_KEY` | type only | music |
| 2965 | `effects.word_shape_keys.HOLD_KEY` | type only | music |
| 2966 | `effects.word_shape_keys.RELEASE_KEY` | type only | music |
| 2967 | `effects.word_shape_keys.LEVEL_KEY` | type only | music |
| 3166 | `device_model.resting_default` | read | music |
| 3416, 3485, 3605 | `device_model.LULL_DARK_EFFECTS` | type only | music |
| 3422, 3488, 3616 | `device_model.BREATH_HOLD_EFFECTS` | type only | music |
| 3424, 3587, 3594 | `effects.phase_grammar.breath_keys_for` | read | music |
| 3431, 3491 | `device_model.LULL_HANDOFF_EFFECTS` | type only | music |
| 3437 | `effects.lull_handoff.drop_keys_for` | read | music |
| 3440, 3499 | `device_model.DROP_COLOUR_RESAMPLE_EFFECTS` | type only | music |
| 3442 | `effects.drop_colour_resample.key_for` | read | music |
| 3446, 3502 | `device_model.DROP_SHOCK_TOLD_EFFECTS` | type only | music |
| 3464, 3529, 3649 | `effects.strip_phase.STRENGTH_KEY` | type only | music |
| 3468, 3640, 3816, 3834 | `device_model.PHASE_EFFECTS` | type only | music |
| 3492 | `effects.lull_handoff.keys_for` | read | music |
| 3496, 3543 | `device_model.DROP_INTENSITY_EFFECTS` | type only | music |
| 3506, 3578 | `device_model.PRE_DROP_EFFECTS` | type only | music |
| 3531 | `effects.lull_dark.DARK_KEY` | type only | music |
| 3533, 3562, 3618 | `effects.phase_grammar.BREATH_KEY` | type only | music |
| 3536 | `effects.lull_handoff.clamp_keep` | read | music |
| 3545 | `effects.lull_handoff.DROP_KEY` | type only | music |
| 3548 | `effects.drop_colour_resample.KEY` | type only | music |
| 3561, 3617 | `effects.phase_grammar.BREATH_AT_KEY` | type only | music |
| 3612 | `effects.pre_drop.keys_for` | read | music |
| 3619 | `effects.pre_drop.NOT_TOLD` | type only | music |
| 3712 | `effects.phase_grammar.DEFAULT_SHOCK_MIN_ENERGY` | type only | music |
| 3729 | `effects.phase_grammar.shock_allowed` | read | music |
| 3734 | `effects.phase_grammar.SHOCK_ON_KEY` | type only | music |
| 3742, 3746 | `effects.phase_grammar.DEFAULT_BREATH_S` | type only | music |
| 3753, 3757 | `effects.lull_dark.DEFAULT_MAX_DARK_S` | type only | music |
| 3766, 3770 | `effects.strip_phase.DEFAULT_STRENGTH` | type only | music |
| 3771 | `effects.strip_phase.MAX_STRENGTH` | type only | music |
| 4377 | `device_model.bg_color_blocked` | read | music |

#### `spectra/services/scene_transition_lead.py`

Imports at lines 119, 146.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 124, 151 | `effects.transition_program.ProgramSettings.from_request` | read | music |
| 128, 155 | `effects.transition_program.program_name` | read | music |
| 130, 158 | `effects.transition_program.lead_ms` | read | music |
| 167 | `effects.transition_program.stages` | read | music |

#### `spectra/services/sconce_wait.py`

Imports at lines 212, 217, 246.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 213 | `devices.wled.read_info` | read | camera and night |
| 218 | `devices.wled.read_node_addresses` | read | camera and night |
| 249, 264 | `device_identity.mac_from_info` | read | camera and night |
| 252 | `device_identity.locate` | read | camera and night |
| 265 | `device_identity.Location` | type only | camera and night |

#### `spectra/services/settings_mcp_server.py`

Imports at line 109.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 122 | `device_schema.device_types` | read | music |

#### `spectra/services/show_mods.py`

Imports at lines 49, 88, 272.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 117, 128 | `pulse_modulation.Mod` | type only | Light Show |
| 135, 320, 335 | `pulse_modulation.set_mod` | write | Light Show |
| 280, 354 | `pulse_modulation.suspend` | write | Light Show |
| 289 | `pulse_modulation.prune` | write | Light Show |
| 323, 343, 353 | `pulse_modulation.clear` | write | Light Show |

#### `spectra/services/show_output.py`

Imports at lines 80, 406, 445, 913.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 116 | `light_ownership.RELEASED` | type only | Light Show |
| 119 | `light_ownership.SPECTRA` | type only | Light Show |
| 504, 860 | `device_output.set_state` | write | Light Show |
| 517 | `device_output.STATE_SHOW` | type only | Light Show |
| 530, 572, 587, 764, 781, 867 | `device_output.set_level` | write | Light Show |
| 543, 548 | `device_output.MAX_LEVEL` | type only | Light Show |
| 597 | `device_output.STATE_SHOW` | type only | house |
| 609, 618, 640 | `device_output.set_state` | write | house |
| 618, 640, 720 | `device_output.STATE_STEADY` | type only | house |
| 636, 709 | `device_output.MAX_LEVEL` | type only | house |
| 642, 662, 731 | `device_output.set_level` | write | house |
| 675 | `device_output.target` | read | house |
| 676 | `device_output.now` | read | house |
| 718 | `device_output.STATE_DARK` | type only | house |
| 749 | `device_output.flash` | write | Light Show |
| 794, 939, 977 | `device_output.clear_all` | write | Light Show |
| 795, 978 | `device_output.clear_withheld` | write | Light Show |
| 860 | `device_output.STATE_STEADY` | type only | Light Show |
| 911, 979 | `device_output.suspend` | write | Light Show |
| 914 | `pulse_modulation.suspend` | write | Light Show |
| 949 | `device_output.prune` | write | Light Show |
| 958, 984 | `device_output.set_scale_provider` | write | Light Show |

#### `spectra/services/sung_labels.py`

Imports at lines 74, 150.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 151 | `effects.word_shapes.SHAPES.values` | read | music |
| 311, 473 | `device_model.effect_types` | read | music |
