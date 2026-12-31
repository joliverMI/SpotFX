# The engine port

The one interface the music program, the Light Show and the pages use to
reach a light engine. Today's engine is the vendored LedFX pipeline
(`fx/`) running inside the SPECTRA process, and SPECTRA reaches it by
importing `fx` directly from many files (46 today). `spectra/engine_port/` defines the
port, wraps today's engine in it, and holds the two ways to reach another
engine on a socket: `RemoteEngine`, used while the ownership record names
`engine`, and `MirroringEngine`, which copies today's engine's writes to it
behind a setting that is off by default ("The other engine" below).

**The music program's, the Light Show's and the pages' reads and light
writes go through `spectra.engine_port.light_engine()`.** What still reaches
`fx` directly is listed in "The import list" below: the engine's own side,
house lighting, files that only name contract constants, and camera, night
and room-effect work.

## What is where

| File | What it holds |
|---|---|
| `spectra/engine_port/messages.py` | Every message: plain, versioned, JSON-shaped frozen dataclasses. Imports nothing from `fx`. |
| `spectra/engine_port/port.py` | `EnginePort`, the typed protocol: one async method per request, one async iterator per feed. `REQUESTS` and `FEEDS` map each kind to its method and reply; `send()` and `watch()` dispatch a decoded message. |
| `spectra/engine_port/in_process.py` | `InProcessEngine`: the port over today's calls. The only file under `spectra/engine_port/` that imports `fx`. |
| `spectra/engine_port/link.py` | One connection to an engine's socket: one JSON message a line, replies in the order of the requests. `post()` writes at once and hands back the reply's future, for a caller that cannot await; `feed()` opens a connection of its own for a watch. |
| `spectra/engine_port/remote.py` | `RemoteEngine`: the port over the other engine's socket, with the music show's offer and turn. |
| `spectra/engine_port/mirror.py` | `MirroringEngine` and its `Sender`: today's engine, and a copy of every write to the other engine on a bounded queue. |
| `spectra/engine_port/show_state.py` | `ShowState`: what the music program last told the lights, sent whole when its turn starts. |
| `spectra/engine_port/dimmer.py` | The room's brightness dimmer, applied once to a settings write bound for a socket. |
| `spectra/engine_port/settings.py` | The other engine's address and the mirror switch, read from `config.ENGINE_LINK_FILE`. |
| `spectra/services/engine_hold.py` | A preview's hold on the other engine: opening it after asking who holds the lights, renewing it, ending it, the house levels it keeps, and the refusal of a scene or test event fired by hand while a hold stands. |
| `spectra/services/held_preview.py` | A flare, transition, drop or colour preview on that hold: the hold and the preview renderer drawing on it. |
| `preview_renderer/` | The preview renderer, a program of its own outside `spectra/`: today's render pipeline on dummy devices, drawing a preview's lights on the hold. It hears no sound. |
| `spectra/services/engine_link.py` | Twice a second: keeps the music program's executor on the engine the record names, keeps the connections up, and says a change of the engine's part on the live socket. |
| `spectra/engine_port/fx_imports_allowed.txt` | The files under `spectra/` allowed to import `fx` directly. It may only shrink. |
| `scripts/check_fx_imports.py` | The check that holds that list; `tests/test_fx_import_allowlist.py` runs it with the test gate. |
| `tests/test_engine_port_messages.py`, `tests/test_engine_port_in_process.py` | The message rules, and every in-process write, read and feed, offline: a headless host, a temporary ownership record and temporary settings files. |
| `tests/test_hold_messages_agree.py`, `tests/fixtures/house_lights/` | Fails when house-lights' record of the hold's kinds, fields, limits and sentences (`hold-messages-record.json`, its digest in `SOURCE.md`) disagrees with `messages.py`. The record is generated in house-lights (`tools/hold_record.py`) and holds no source from it. A change there reaches this check only once a new record is copied here. |
| `tests/engine_stand_in.py` | The recording stand-in for the other engine: its line protocol, one base show at a time with leases, and a record of every line it was sent and whether it took it. No test reaches an installed engine (`tests/conftest.py`, `_no_real_engine_socket`). |
| `tests/test_engine_remote*.py`, `tests/test_engine_mirror.py`, `tests/test_param_watchdog_remote.py` | `RemoteEngine`, the mirror and the orphan watchdog against the stand-in ("The other engine", "Checks"). |
| `tests/test_previews_on_hold.py` | The previews and the AV Sync flash on the stand-in's hold, with the preview renderer running ("The hold, and previews on it"). |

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
- **One message, two faces.** A request method (`set_level`, `release`, ...)
  is what a transport calls: a refusal comes back as a reply, never an
  exception. `WriteResult`, `OwnershipReply`, `ReleaseReply`,
  `SettingsResult` and `Groups` carry `ok` and a `Refusal(code, detail)`,
  with the code one of `REFUSAL_CODES`: `released`, `handing-over`,
  `not-ready`, `out-of-scope`, `ownership`, `not-armed`, `not-prepared`,
  `other-song`, `scene-gone`, `repeat-mark`, `invalid`, `failed`,
  `not-your-turn`, `lapsed`.
  `apply` and `apply_now` take the same messages for a caller that stands
  where the engine does: they make today's call and raise what it raises
  (`apply_now` for code that cannot await). Today's `FacadeExecutor` drops a
  write silently while the host is starting or the group is outside a scoped
  take; `apply` does the same, and the request methods check both first and
  answer `not-ready` or `out-of-scope`.
- **What only an engine in this process can give.** `prepare_take` answers a
  take's refusal and then runs it, so the ownership page can refuse before
  it starts the take in the background. `follow_steady_scale` hands the
  renderer the Light Show's own function, read each frame; `SetSteadyScale`
  is its message form, and `send_steady_scale` is how the Light Show gives
  it to whichever engine is in use (the table row "Steady scale" below).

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

Two settings, `brightness` and `background_brightness`, are dimmed by the
room's brightness multiplier (`room_controls.apply_brightness`). Who dims
them depends on the engine a `MoveSettings` or `TellValues` goes to:

- **The engine in this process takes the authored level.** It lands them
  through `FacadeExecutor.glide`/`jump`, which dim the two settings as they
  write, so a sender to it never dims them itself.
- **An engine on a socket applies the values as they arrive.** So
  `RemoteEngine` and the mirror dim before sending, each value once:
  `dimmer.final()` is the one place, and what it returns is never passed
  through it again. That covers the state sent again at a turn start, which
  is kept as it was sent. The mirror's copy is the value today's engine
  wrote.

`tests/test_engine_remote.py` and `tests/test_engine_mirror.py` hold this at
a room brightness of one half: a value authored at 0.8 arrives as 0.4, never
0.2 and never 0.8.

The running music engine's executor is `fx_executor.PortExecutor`, which
sends each glide, jump and told value as one of these two messages and
records what was written (`RemoteExecutor` while the record names the other
engine). `MoveSettings` with `glide_ms` 0 is a jump (a 1 ms tween);
`untweened` asks for no tween at all, which a glide of 0 s has always meant.
`SetEffects` is different: `fx_seam.apply_writes` does not dim, so its
sender sends the levels it wants lit, as `scene_compiler.py` does, and they
cross a socket unchanged.

### Writes as they are made, and planned writes

A write with no `timing` lands as it arrives. The music program sends each
write the moment it makes it, never batched; `engine_port.apply_writes` is
`fx_seam.apply_writes`' signature over `SetEffects`. A write with `timing` is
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

Once landed, a planned write is part of the look like any other: the state
the other engine is sent at a turn start or a switch (`ShowState`, "The
other engine" below) holds it, untimed, from its moment on, unless at its
moment its song was no longer playing or its scene no longer showing, which
the engine refuses then. Today's engine hands it to that state when it
lands; `RemoteEngine` and the mirror keep one they sent beside the state
until its moment. The other engine keeps a planned write only within the
turn it was sent in, so the state does too (that engine's own repository
holds the rule; `tests/engine_stand_in.py` does not model it): one still waiting when
`RemoteEngine` or the mirror hears that the turn is over, or that a new
one has started, is dropped (`ShowState.drop_planned`), and a planned
write the other engine was not sent is not kept at all (`RemoteEngine`
answers it so). A planned write the other engine refuses at its moment
for a reason the state does not check, such as a repeated mark or a
failed apply, still joins the state, as an untimed write noted before its
answer does. A flash is of its moment and is never kept.

This side can only drop what it hears about. While the link is down it does
not hear the turn end, so a planned write whose moment passes then still
lands in the state, and goes out at the reconnect's turn start unless the
song changed in between (`ShowState._still_showing`).

## Message map

Each message, the call it lands on in `InProcessEngine`, and who sends or
asks for it. A dash means the engine keeps it for a later part.

| Message | Lands on (today's call) | Callers |
|---|---|---|
| `SetEffects` | `fx_seam.apply_writes`, inside `background_fade.fading()` when `background_fade_s` is set | `engine_port.apply_writes`, called by `scene_compiler.py:500, 503`; `flare_preview_hold.py:398` (`_apply`, every write of a preview session on today's engine), `513, 1032`; `room_preview.py:186, 250, 280`; `av_sync_pattern.py:173, 533`; `dark_light.py:333, 518, 580`. The reply face's `set_effects` from `dark_light.py:822` while the new engine holds the lights |
| `MoveSettings` | `FacadeExecutor.glide` when `glide_ms` > 0 or `untweened`, else `jump` | `fx_executor.PortExecutor`, the executor `drift_conductor.py`, `scene_response.py`, `param_watchdog.py` and `house.py`'s drift glides write through |
| `TellValues` | `FacadeExecutor.jump`: the values effects are told each tick | `fx_executor.tell`, from `pulse_feed.py:333` and `scene_response.py:1877` (the flare punch) |
| `SetGroupConfig` | `fx_seam.set_virtual_config` | `dark_light.py:300`; the reply face's `set_group_config` from `dark_light.py:821` while the new engine holds the lights |
| `SetGroupActive` | `fx_seam.set_virtual_active` (`persist` false: on live, stored off) | - (room effects and room mapping call `fx_seam` and stay on today's engine) |
| `CreateEffect` | `fx_seam.set_virtual_effect` | - |
| `SetOutputState`, `SetLevel`, `Flash` | `device_output.set_state`, `set_level`, `flash` | `show_output.py:556, 563, 817` |
| `ClearOutput` | `device_output.clear`, `prune` (`settled_only`), `clear_all`; `clear_withheld` (`withheld`) | `show_output.py:568` |
| `SetSuspension` | `device_output.suspend` (`outputs`) and `pulse_modulation.suspend` (`pulses`) | `show_output.py:970`; `show_mods.py:302, 377` |
| `SetSteadyScale` | `device_output.set_scale_provider` with a lookup over the sent map | `show_output.py:541` (`send_steady_scale`, on each pass of the Light Show's supervisor); today's engine keeps it and draws by the function `show_output.py:1037, 1063` hand it (`follow_steady_scale`) |
| `SetPulseMod`, `ClearPulseMods` | `pulse_modulation.set_mod`, `clear`, `prune` | `show_mods.py:83, 89` |
| `SetBackgroundFade` | `background_fade.set_default_s` | `room_controls.py:1616` |
| `SetGainMasks` | `virtual_gain_mask.apply_masks` with fresh arrays | - (`room_effects.py:274, 924` call it and stay on today's engine) |
| `NowPlaying` | kept by the engine for the planned-write checks | - |
| `SetFrameCaps` | refused `invalid`: today's engine takes its frame caps from house lighting in its own process | - (the house show's program on the other engine) |
| `OfferBase`, `RenewBase`, `DropBase` → `BaseTurn` | refused `invalid`: today's engine has no base shows, the ownership record says who holds its lights | `remote.py` and `mirror.py`, on the other engine's socket |
| `OpenHold`, `RenewHold`, `DrawHold`, `EndHold`, `GetHold` → `HoldResult` | refused `invalid`: today's engine has no hold; a preview there writes over the show and puts it back itself | `engine_hold.py` (a preview's hold, `check_free`, `refuse_while_held`), `av_sync_pattern.py` (the flash's draws), `preview_renderer/` (a preview's draws), on the other engine's socket ("The hold, and previews on it" below) |
| `Take` | `handover.run_handover(to_owner, production_sides(...))`, refused `not-armed` unless the handover latch is armed | `api/ownership.py:469, 491` (`prepare_take`) |
| `Release` | `release.release_room` | `api/ownership.py:650` |
| `RecoverHandover` | `light_ownership.recover_stale_handover` | `engine.py:1184`; `api/ownership.py:666` |
| `GetLights` | `device_console.list_devices`, which also carries the light types and their fields (`device_schema`) and the applied delays | `api/devices.py`, `api/av_sync.py`, `api/rooms.py`, `av_sync_pattern.py` (the `lights` read) |
| `GetSettings` | `device_console.stored_settings`, today's stored groups with their config and segments | `held_preview.engine_layout` (a preview's layout on the hold), on the other engine's socket |
| `SaveLight` | `device_console.create_device` (`light_type`) or `update_device` (`light`) | `api/devices.py:103, 119`; `device_console.py:718, 726, 732` (Sonic's operations) |
| `SetLightOffset` | `device_console.set_timing_offset_ms` | `api/devices.py:114`; `device_console.py:738` |
| `SetGroupCategories` | `device_console.set_virtual_categories` | `api/devices.py:108`; `device_console.py:744` |
| `CreateCategory`, `RenameCategory`, `DeleteCategory` | `device_console.create_device_category`, `rename_device_category`, `delete_device_category` | `device_console.py:758, 765, 770` (Sonic's operations) |
| `GetCatalogue` | `device_model.list_categories`, `category_effect_options`, `effect_types`, `effect_params`, `pre_drop_looks` and the `*_EFFECTS` sets; each category's groups | `api/registry.py`; the category reads are immediate reads (below) |
| `GetGroups` | `fx_seam.get_virtuals` (each group's effect and config) | - (`room_preview.py`, `room_effects.py`, `commissioning.py` call `fx_seam`) |
| `GetFreshness` | `live.render_stall`, `live.liveness`; `RemoteEngine` answers it from this process too (below, "Immediate reads") | `api/ownership.py:674` |
| `GetStatus` | `light_ownership.load`, `device_output.snapshot`/`withheld`/`suspended`, `pulse_modulation.snapshot`, `device_timing.delays_ms`, `background_fade.default_s`, `virtual_gain_mask.stats`, `fx_seam.stats`, `activation_report.status`, `live.audio_status` | - (the callers use the immediate reads) |
| `WatchPreview` → `PreviewFrame` | a `VIRTUAL_UPDATE` listener on the live host, newest frame per group | - (`device_preview.py:563` listens itself) |
| `WatchSound` → `SoundFrame` | `live.hub.subscribe`, drained every `PUMP_INTERVAL_S` | - (`av_sync_audio_ref.py:170` subscribes itself) |
| `WatchTurn` → `BaseTurn` | ends at once: no turns to watch | `remote.py` (`_watch`), on the other engine's socket |
| `KeepLooks` → `LooksHeld` | the engine's own copy of the house looks, by key (below, "House looks") | `house_looks.py` (`_send`) |
| `GetLooks` → `Looks` | the same copy | none yet: the new house program reads it |

## Immediate reads

Many readers cannot await, so `EngineReads` (part of `EnginePort`) has plain
methods beside the messages. They return plain data and raise what today's
call raises. `RemoteEngine` answers the ones about the lights from the
copies it reads from the other engine every second (status, light groups,
catalogue) and falls back to this process's stores until the first read; the
ownership record's reads and the `lights` read stay with this process. The
Devices page does not use `lights` while the other engine holds the lights:
it asks that engine ("The pages on the two systems" below).
`facts()` says which engine this process reaches the lights through, for
engine status.
`GET /liveness` reads freshness with the `GetFreshness` message. It is this
process's own health answer, and its split-brain rule is about this
process's drawing stack, so `RemoteEngine` answers `GetFreshness` from this
process as well: while the other engine holds the lights and this stack is
down the answer is `dark` and healthy, whether or not that engine can be
reached. The registry page reads `GetCatalogue`: the other engine's
catalogue while it answers, else the last one it gave, else this process's
own, as the immediate category reads fall back.

| Read | Today's call |
|---|---|
| `owner`, `ownership_record`, `begin_refusal` | `light_ownership.load`, its `to_json`, `check_can_begin` |
| `categories`, `category_groups`, `all_groups`, `resolve_groups` | the same reads in `fx.device_model` |
| `lights` | `device_console.list_devices` (the Devices list) |
| `running_lights`, `running_effects` | each running device's type and online flag; each group's effect type |
| `light_delay_s`, `background_fade_s` | `device_timing.delay_s`, `background_fade.default_s` |
| `light_flashing` | whether the light's Light Show flash is still running |
| `take_targets` | the targets a take accepts, for the ownership page |
| `output_state`, `output_suspended`, `withheld_lights` | `device_output.snapshot`, `suspended`, `withheld` |
| `pulse_changes`, `gain_mask_stats` | `pulse_modulation.snapshot`, `virtual_gain_mask.stats` |

### Reads left where they are

| Reads | Why |
|---|---|
| The effect registry helpers of `fx.device_model`, `fx.device_schema` and the helpers in `fx/effects/*` (`scene_compiler.py`, `scene_response.py`, `scene_console.py`, `drift_conductor.py` and others) | They describe what an engine understands and hold no engine state; they wait for the shared contract module below. |
| `handover.py`, `release.py`, `release_fade.py`, `live_host.py`, `frame_watchdog.py`, `ownership_reconciler.py`, `device_relocation.py`, `activation_report.py`, `stand_down.py`, `dark_fixture_watch.py`'s device | The engine's own work, which an engine behind the port does for itself. |
| `fx_seam.py`, `fx_executor.py`, `device_console.py` | The port's writes and its Devices list land on them. |
| `param_watchdog.py`'s live effect | Needs the live object: it reads the effect's tweens in flight. While the other engine holds the lights it reads `RemoteEngine`'s copy instead ("The other engine"). |
| `device_preview.py`'s frame listener, `av_sync_audio_ref.py`'s hub | Needs the live object: `WatchPreview` and `WatchSound` deliver differently, so moving them is its own change. While the other engine holds the lights the sound reference fills from that engine's `WatchSound` feed. |
| `show_output.py`'s target resolution and labels, `show_mods.py`'s host | Needs the live object: house lighting calls the same functions with its own host. |
| `preview_layout.py`'s active flags | Reads the host `device_console` picks between live and stored. |
| `second_account.status`, `hue_scope`, `hue_freeze`, `fx.utils` address reads | Account and network settings, not engine state. |

## Uses that share a live object each frame

The four named for checking are the particle hand-off, pulse changes,
gain masks and the background fade. Each, and every other per-frame
sharing found, is written as a message. None is unsolved.

| Use | Where | What is shared today | On the port | Status |
|---|---|---|---|---|
| Particle hand-off | `spectra/services/phase_partner.py:69, 77` (reads `particle_handoff.PHASE_HOLD_MAX_S`); `scene_response.py` (the lull hand-off answer); `scene_compiler.py:500` (the cut) | Nothing crosses each frame. The outgoing effect leaves its particle snapshot in `fx/effects/particle_handoff.py`'s registry and the incoming effect adopts it on its first draw, both inside the engine. SPECTRA decides only the switch and the lull hand-off answer. | The switch is `SetEffects` with `cut` and `program`; the lull hand-off answer is told values (`TellValues`). The snapshot stays inside the engine. `PHASE_HOLD_MAX_S` is a constant and moves with the contract code (below). | Solved |
| Pulse changes | `spectra/services/show_mods.py:83-103` (`_set_pulse`, `_clear_pulses`) and `302, 377` (`SetSuspension`) | `fx/pulse_modulation.py`'s map, which effects read every frame; SPECTRA writes plain numbers into it. | `SetPulseMod`, `ClearPulseMods` (`settled_only` prunes), `SetSuspension.groups`, `EngineStatus.pulse_mods`. | Solved, routed |
| Gain masks | `spectra/services/room_effects.py:274, 924` (`apply_masks`), `989` (`stats`) | `virtual_gain_mask.apply_masks` keeps the numpy arrays it is handed (`np.asarray` copies nothing) and the renderer multiplies them into every frame. The room effect hands a fresh set each tick at `TICK_HZ` 15 (`room_effects.py:114`). | `SetGainMasks`: the whole set as plain floats, replacing the last set as today; the in-process engine builds fresh arrays nobody else holds. Room effects do not send it yet. `EngineStatus.gain_masks` gives `stats()`. A remote engine receives every mask 15 times a second while a room effect runs. | Solved, built |
| Background fade | `spectra/services/dark_light.py:300, 333, 821, 822` (the writes); `room_controls.py:1616` (the default) | `fading()` sets a context variable that the effects' background change reads on the same call stack, so it works only while the write and the render share a process. | `SetEffects.background_fade_s` and `SetGroupConfig.background_fade_s`: the engine applies the write inside its own `fading()`. `SetBackgroundFade` sets the default. | Solved, routed |
| Steady scale | `spectra/services/show_output.py:507` (`steady_scale`), `1037, 1063` (`follow_steady_scale`), `522, 535` (`steady_scales`, `send_steady_scale`) | A SPECTRA function the renderer calls per light per frame: the room dimmer times the room effect's gain. | `SetSteadyScale`: the whole map of light to scale; an empty map at default 1.0 removes it. In this process `follow_steady_scale` hands over the function itself, as today. On each pass (`SUPERVISOR_TICK_S` 0.25 s, also while this process's stack is down) the Light Show's supervisor builds the same scale as one picture, the dimmer as the default and each light a room effect's gain moves apart from it, and sends it when it changed (`EnginePort.send_steady_scale`): `RemoteEngine` sends it, or keeps it until the music show's turn; the mirror copies it; today's engine only keeps it for a switch. It is in the kept state, so a turn start and a switch send it again. | Solved, sent |
| Preview frames | `spectra/services/device_preview.py:563` (the `VIRTUAL_UPDATE` listener, its handler just above) | The listener receives each frame's numpy pixel array from the render thread. | `WatchPreview` → `PreviewFrame`: base64 RGB bytes, newest frame per group. | Solved, built |
| AV Sync's sound reference | `spectra/services/av_sync_audio_ref.py:170` (`hub.subscribe`), `81` (`live.hub`) | A subscription on the live audio hub, drained in the SPECTRA process. | `WatchSound` → `SoundFrame`: the block's centre moment, its energy in dB and its sample count. | Solved, built |
| The running effect | `spectra/services/param_watchdog.py:300, 308-309`; `show_actions.py:1059` | The watchdog reads `virtual.active_effect` off the live host on demand; `show_actions.py` reads it through the port's `running_effects`, which today's engine answers that way. | `GetGroups`: each group's effect and config, as data. | Solved, built |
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
  only the versions of the looks that use it. The layout is what every
  engine's catalogue carries of a category (id, name, parent, role, light
  groups), so a look keeps its version when the lights move to an engine
  with the same layout.
- **Kept current.** `run_supervised()` (started in `app._standalone_lifespan`)
  watches the four stores' file signatures, because colour sets are saved
  by spot-effects in another process and scripts write `scenes.json`
  directly; on a change it rebuilds only the looks whose version moved and
  sends the engine what changed, or the whole set when the engine's
  `LooksHeld` shows its copy differs (a restarted remote engine). The whole
  set also goes out when another engine starts being the one reached (the
  record names the other engine, or the mirror is turned on) and when its
  connection comes back, and again `RESEND_EVERY_S` after a refresh that
  engine did not keep. It first
  looks one `WATCH_EVERY_S` after the start. A refresh runs on the event
  loop, so it parses each store once, however many looks it builds
  (`color_sets.holding`; a look built on request does the same), gives the
  loop a turn between reading the stores and working out the pools, and
  gives it back between looks.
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
| The same-scene re-fire palette | `scene_compiler.py:470` (`refire_palette`) | Live only: a re-fire of the scene showing wears the palette the journey has turned it to. |
| A one-colour effect born at the song's intensity and tempo | `scene_compiler.py:476` (`pulse_fire_overlay`) | Live only, from the song position. A house fire has no song. |
| The room brightness multiplier | `scene_compiler.py:482` | Applied to the bytes sent, never to the writes. |
| The glide and entry ramp | `scene_compiler.py:486-488`; `house.py:2365-2369` (the house passes `transition_ms`) | Chosen at show time: the press glide or the clock glide. `Look.set_effects(glide_ms)` takes it. |
| Which member a group wears | `color_set_groups.py:177` (`_pick_member`: a cursor, and the palette-sync anchor at 192) | Chosen at fire time. There is one look per member; the house program picks. |
| Dice and random bindings | `scene_compiler.py:458` (`FireContext`) | Rolled again at every fire; a look holds one roll and says so (`Look.rolled`). No house look rolls today. |
| A flow-clock fire with no colour named | `house.py:2410-2413`; `scene_compiler.py:313` (`room_active_set`, the Force Colour pin at 358) | Wears whatever set the room wears then; the look of that set by its own id matches only while no Force Colour pin is set. |
| A colour-only change (the mode keeps its scene) | `house.py:2388` → `house.py:467` → `drift_conductor.py:817` (`apply_set_directly`) | Not a scene fire, so no look: it re-colours the writes the conductor already holds. |
| Gates: a disabled scene, mode availability, dwell, Force Scene | `scene_sequencer.py:124` (`fire_scene_by_id`); `house.py:2337` (Force Scene) | Decided at fire time; the export leaves disabled scenes and cards out and builds the rest. |
| A held colour: a light held on one colour by its fixture override | `house.py:2107` (`_apply_held_colours`); `show_output.py:763` (`set_base`, the "steady" state) | Part of the mode's own base layer, laid from the fixture overrides each time the mode is applied. It replaces the scene's picture on that light; the scene's writes do not know of it. |
| A thematic transition program between two effects | `scene_compiler.py:378` (`transition_program_for`), `493-494` | Chosen at fire time from the effects showing, and only for a fire with no `transition_ms`; a house fire always passes one, and so does `Look.set_effects(glide_ms)`. |
| House motion (a holiday look's speed) | `house.py:2561` (`_apply_motion`) | A glide sent after the fire from the mode's `motion` setting. |
| What the engine does after a fire | `engine.py:1083` (`on_scene_fired`): the conductor's baseline, the Light Show's scene-change hooks | Side effects of a real fire; showing a look triggers none of them. |

Output-side house behaviour (`house_fixtures.py` power, withheld lights,
`house_energy.py` frame caps, the Hue scope) acts on what is sent, not on
the scene's writes, and stays with the house program. So do a season's Hue
looks and fixture hooks (`seasons.py:163`, `build_overlay`): of a season's
overlay, looks take the scene pool, the colour pool and `flow.intensity`.

## The other engine

A second engine draws the same lights from its own process and listens on a
socket (one JSON message a line; `link.py`). It gives the lights to one
**base show** at a time: `game` over `music` over `house`. A program offers
its show under a short lease on the connection it also writes on, renews it
while it wants the lights, and may write only while its offer has the turn;
every other base write is refused `not-your-turn`.

**Which engine `light_engine()` answers with** is read on every reach, from
files, so a change takes effect on the next write with no restart:

| The ownership record | The mirror setting | `light_engine()` |
|---|---|---|
| names `spectra` or `released`, or is in a handover | off (the default) | `InProcessEngine`, as before; no connection is opened |
| the same | on | `MirroringEngine` over it |
| names `engine` | either | `RemoteEngine`; the mirror's sender stands down, since two connections cannot both offer `music` |

`engine_port.engine_holds()` answers the first column's question alone, from
the same stat-cached read, for a caller that only asks (house_program.py):
it opens no connection and lets go of nothing, which `light_engine()` does.
`engine_port.engine_switch()` gives the record's `switch` counter from the
same read while it names `engine` (None otherwise): each time the lights
come to the other engine has its own number, so a caller tells a switch
away and back that happened between two of its questions.

The address and the mirror switch are `storage/spectra/engine_link.json`
(`settings.py`): `{"address": "127.0.0.1:8739", "mirror": false}`, both keys
optional, no file meaning that default address and the mirror off.
`settings.save(mirror=True)` turns the mirror on and keeps the file's other
keys; a file that cannot be read as these settings leaves the mirror off
and the address at its default, and logs why. So one bad key also drops a
non-default address. Its `house` key, default `127.0.0.1:8738`, is where the house
program answers (docs/agents/house-lighting.md); a `house` value that cannot
be read leaves the default house address and the file's other settings, and
`house_problem` says why. An IPv6 host written without brackets is given
them; a host no request can be made to counts as unreadable. Its `house_page` key, the house program's page as a
browser reaches it, is read the same way (`house_page_problem`).

### RemoteEngine

`remote.py`'s docstring is the binding statement. In short:

- **Five connections.** One offers `music` and writes; one watches the
  turn (`WatchTurn`); one reads the engine's status, light groups and
  catalogue about once a second; the hold's messages go on a fifth, opened
  when a preview first asks ("The hold, and previews on it" below); the
  looks go on the fourth, opened when there are looks to send, `LOOKS_A_MESSAGE` 16 a message. A hundred looks
  can take the engine longer than a read is given (`link.REPLY_TIMEOUT_S`
  2 s), and a read that is not answered closes its connection: on their
  own one, neither a music write nor the status read waits behind the
  looks, and a slow answer costs only the looks, never the music show's
  turn.
- **The offer.** While a song plays on one of the house's own players
  and the house program's mode lets music have the lights
  (`house_program.music_show_wanted()`, docs/agents/house-lighting.md) it
  offers `music` for `LEASE_S` 3 s and renews every second. A reading that
  is not known changes nothing, and a stop shorter than `PAUSE_AFTER_S`
  0.5 s is still playing. Going down (`_down()`) forgets the last reading,
  so after a switch back nothing is offered on a reading from before it. When the song stops, and under the house
  program's mode once its quiet time (`music_debounce_s`) has passed, it
  stops renewing: the offer lapses, the house show has the lights within
  the lease, and from the moment it stops renewing this side sends no base
  write.
- **The turn.** Each time the music show's turn starts, the whole of what
  the music program last told the lights goes out again (`ShowState`):
  group configs, effects, then the values told to those effects in a write
  of their own, then the per-light and whole-room settings. A base write
  made outside the turn, or while the engine does not answer, is kept in
  that state and answered `not-your-turn` or `not-ready` ("not shown"),
  never dropped. A planned write sent in the turn joins that state at its
  moment, and one still waiting when the turn is over is dropped ("Writes
  as they are made, and planned writes"); a planned write or a flash that
  is not shown is answered so, and not kept.
- **The room's standing settings join the turn start.** Just before the
  state goes out, `RemoteEngine`'s `standing` (by default
  `dark_light.turn_start_writes`) notes in it what the stored display mode
  wants where the state does not name it already: in Dark and Light every
  group's `dark_lock` (unlocked ones too, so a lock that outlived this
  process cannot stay on) and Light's two background keys; nothing in
  Hybrid. So a mode chosen before
  the switch, or before this process started, shows from the turn's first
  frame, as `house.py`'s resync applies it again when music takes the room
  on today's engine. A `standing` that raises is logged and the state goes
  out without it. The display mode's own writes go through the reply face
  and are kept like any other (docs/agents/spectra-engine-core.md, "WHILE
  THE NEW ENGINE HOLDS THE LIGHTS"). The other engine has to let go of a
  group's `dark_lock` when another show takes the lights; while it keeps
  it, a Dark music show leaves the house show's backgrounds black.
- **One kept state, whichever engine was last told.** `RemoteEngine`, the
  mirror's sender and today's engine with neither in use all keep the same
  `ShowState` (`engine_port._state()`): `light_engine()` points
  `InProcessEngine.taken` at it while today's engine holds the lights
  unmirrored, which opens no connection. So the other engine, the old one
  and the other engine again, or the mirror on, off and on, starts from the
  look that is showing at the switch, not from the look the earlier stretch
  ended on.
- **Two faces, as everywhere.** `apply`/`apply_now` write the line and
  return without waiting for the answer, so a burst of music writes leaves
  in the order and at the moment it was made; a refusal that comes back is
  counted, logged and shown in `facts()`. The request methods wait for the
  answer and return it.
- **What stays with this process.** The ownership record (take, release
  and the record's reads), the freshness of this process's own drawing
  stack (`GetFreshness`, which `GET /liveness` answers from), and today's
  light settings, which the direct face writes. The Devices page and
  Sonic's device commands save to the other engine through the reply face
  while it holds the lights.
- **Today's own layers let go at the switch.** Once the record names the
  other engine every write goes there, the orders to let a light go among
  them: the supervisor's whole `ClearOutput` when the stack goes down,
  house lighting's empty base, a Pulse setting End show removes. So on the
  first reach that finds the other engine holding, `light_engine()` has
  today's engine forget its per-light and Pulse layers (`ClearOutput`,
  `ClearPulseMods`). A stand-down holds each light's last picture before it
  writes the record, so this lifts nothing on a light. On the way back the
  stores are installed again (`show_output.repush()` and house lighting's
  new base), and a light the earlier house mode had dimmed or dark is
  neither under the next one.

The music program's part is `spectra/services/engine_link.py`: while the
record names `engine` it puts the conductor and the response engine on
`fx_executor.RemoteExecutor` (`engine.go_remote()`), and takes them off
again (`engine.go_dark()`) once the record names anything else. Putting the
music program on this process's own engine stays the take's job.

**The orphan watchdog** (`param_watchdog.py`) keeps working there. Its read
of a group is the engine's own word (`RemoteEngine.group_settings`, from the
once-a-second read) and its "held by a tween" is `RemoteEngine.in_flight`:
the settings inside a glide this side sent, until the glide's end by this
side's clock. A setting away from its resting value that nothing holds for
30 s is put back through the port (a `MoveSettings`) and logged, as on
today's engine. It stands down, restoring nothing, while the music show
does not have the lights, until the music program is on the other engine,
and when the engine's word is older than `REMOTE_READ_STALE_S` 5 s.

### MirroringEngine

`mirror.py`'s docstring is the binding statement. Today's engine keeps
driving the lights and answers every call; after it has taken a write, a
copy goes on a queue of `QUEUE_SIZE` 2048 and the call returns. Only the
`Sender` touches the socket. It holds a `music` offer for as long as the
mirror is on and leaves at most `WINDOW` 16 lines unanswered, so a slow
engine fills the queue, never a write.

- A full queue drops its oldest copy and counts it (`dropped_full`). The
  dropped copy still moves the kept state, and that state goes out whole
  before the next copy, so the other engine is late but is not left showing
  what today's engine has moved on from. While the engine does not answer,
  every copy goes there (`not_sent_down`), and so do the copies still
  queued when the sender is closed (the mirror turned off, or the lights
  moved to the other engine). A dropped flash or planned write does not:
  it is gone.
- A write today's engine refused is not copied.
- **A held colour is dimmed on the other engine as on today's.** Today's
  engine multiplies a held colour by the steady scale (the room dimmer
  times a room effect's gain), which it reads each frame through
  `follow_steady_scale`; the other engine gets a copy of the
  `SetSteadyScale` picture the Light Show's supervisor sends when it
  changes, on its pass every 0.25 s. Today's engine reads the dimmer on
  that same pass but a room effect's gain every frame, so a change of gain
  reaches a held colour up to a pass later on the other engine. A room
  effect's own writes and gain masks do not reach the other engine (they
  do not go through the port), only its gain on a held colour does.
  Effects are not touched by the steady scale ("Room brightness" above).
- The looks today's engine is given to keep go to the other engine too, on
  a connection of their own, 16 a message.
- The time the mirror adds to each write it copies is recorded
  (`Sender.costs`; a message it does not copy adds no sample), and
  `facts()["mirror"]` gives its middle, its 99th of 100 and its longest
  beside the sent, dropped and queued counts. Engine status shows it.

### The feeds

Engine status (`engine.status()["engine"]`) and the live socket fill their
engine part from `engine_port.engine_facts()`, which reads without the reach
`light_engine()` makes, so a status read lets go of nothing: which engine
holds the lights and, for the other engine, its address and connection, the
music show's offer and turn, the counts of writes sent, not shown and
refused, and its own last status. The live socket says `{"type": "engine", ...}` when what a
page shows of it changes (`engine_link.SHOWN`); the counters are not
announced. A room controls save reaches the engine that holds the lights
through the port: the background fade as `SetBackgroundFade`, the brightness
dimmer in every settings write after it, and the port's read of the fade
answers that engine's value. The AV Sync sound reference fills from that
engine's `WatchSound` feed; an engine that hears nothing refuses the feed
and the reference says so. Its moments are on the engine host's steady
clock, so it is valid only while both programs run on one computer.

### The pages on the two systems

`spectra/services/light_system.py` names the system that holds the lights
from the ownership record alone: `new` while it names `engine`, `today`
otherwise (Disco Lights driving them, released, or mid-handover). It reads
the record through `engine_port.engine_holds()`, which, unlike
`light_engine()`, opens no connection and starts no mirror, and reads the
file again only when it has changed, so a page or Sonic can ask it on every
request.

- **Devices and AV Sync's per-light timing.** While the new system holds
  the lights, `GET /api/devices` is the other engine's own list
  (`GetLights`, through `device_console.engine_listing`), and every Devices
  save and AV Sync's Apply (`PUT /api/devices/{id}/timing`) goes to that
  engine through the reply face (`device_console.save_on_engine`:
  `SaveLight`, `SetLightOffset`, `SetGroupCategories`). The answer carries
  `system` (`today` or `new`), and a refusal is the page's error, naming
  the reason. This process's stores keep today's settings
  untouched for the way back. `GET /api/av-sync/device-proposal` reads the
  offsets and names from the same list. Measuring a light is unchanged.
- **The engine's setting names** have one list,
  `device_console.engine_fields`: the page's `fields` and Sonic's
  `get_device_params` are read from it, and `save_on_engine` refuses a
  `SaveLight` that names anything else, whoever asks. The engine stores any
  name it is given and uses only its own, which are not today's drivers' (a
  WLED's address is `address`, a Hue area's bridge `bridge`), so without
  that check a save answers "saved" and changes nothing. The engine has no
  list to ask for: the settings of every light and the ones that say where
  a WLED or a Hue area is are written there, so that the first light of a
  type can be given its address, and the rest are learnt from the lights
  that hold them. No name any of today's drivers uses is learnt, for the
  light's own type or another, because a light can carry one from a save
  made before the check: an `ip_address`, or a `universe` on a WLED, is
  refused. Nor is one that holds a list (a Hue area's bulbs) learnt, which
  pairing writes. So a setting the engine does use under a name today's
  drivers also use has to be written into `device_console` by hand.
- **A changed address waits.** The engine reads where a light is
  (`_ENGINE_WHERE`) when it starts on it and keeps that until its next
  start, so the summary of such a save says so (`_kept_until_start`).
- **A caller that needs both the system and its engine asks
  `light_system.reach()`**, which reads the record once. Asking `holder()`
  and then `light_engine()` reads it twice, and a switch in between gives
  today's engine to code written for the other one (an `AttributeError` on
  `own_catalogue`) or puts a save in today's stores that the answer says is
  on the new system.
- **Sonic's device commands** (`device_console.OPERATIONS`) keep their
  names and arguments; each runs its namesake in
  `device_engine_console.py` while the new system holds the lights
  (`light_system.by_system`, which Sonic's house commands use too), so a
  new operation needs its function there. Every one of them goes to the
  other engine through the reply face, the category commands included,
  answers with `system` `new` and a summary saying "on the new system", and
  writes none of this process's stores. On today's system the answers carry
  no `system`. Two rules are Sonic's own:
  - The engine matches a category by its exact name, so a spoken name is
    matched first against `RemoteEngine.own_catalogue()`: the engine's
    catalogue or `LinkDown`, never `get_catalogue()`'s fallback, which may
    be this process's own categories.
  - `by_system` has chosen the function by the time it fetches the engine,
    which reads the record again: a switch back in between is a refusal,
    never a save in today's stores.
- **The Hue area list** (`ambient.list_groups`, behind
  `GET /api/room-controls/ambient-groups`) is read from the system that
  holds the lights: the running room, the stored config while the lights
  are released or the room is starting, the other engine's Hue lights on
  the new system.
- **The house program** is a separate HTTP program (default
  `127.0.0.1:8738`, its API under `/api/house/`, its page at its root with
  a `#switch` tab). `spectra/services/house_program.py` is its one client:
  the music show's mode follower and the pages' and Sonic's requests open
  their connections in its `_client`, at the engine link settings' `house`
  address above. The same file's optional `house_page` is the page's
  address when the browser cannot reach it at the app's own host name and
  the house program's port.
  `GET /api/house-program` is the House chip's and the Status page's read:
  the system, the page's address and the program's status, asked only
  while the new system holds the lights (on today's system `reachable` and
  `status` are null and nothing is asked).
  `PUT /api/house-program/settings {"enabled"}` is the chip's switch on the
  new system, refused 409 on today's, where the chip keeps switching today's
  house lighting.
- **Sonic's house commands** (`house_console.OPERATIONS`) keep their names
  and arguments; each runs `house_program_console`'s version while the new
  system holds the lights, which reads and saves through the program's API
  (a partial save of just the changed fields). Energy and the voice looks
  are refused there: the program keeps the settings it is given with each
  copy and changes only its on/off switch.
- **The pages, pictured.** `scripts/render_two_systems.py` renders the
  real pages in a headless Chromium over the mocked API of
  `spectra/web/harness/twosystems.tsx` (build it with
  `npx vite build --config vite.harness.config.ts` first), on both
  systems, and presses each changed control: the Devices and AV Sync
  saves, the House chip's tap, hold and double tap. It fails on missing
  words or a missing link, an unmocked request, a page error, or a press
  that sends other than the one request expected. `--out` saves one
  picture per view; without it the script runs only the checks, which is
  what `tests/test_two_systems_pages.py` does on every full test run. With
  no harness build, a stale one or no Chromium the script exits
  `SKIPPED` (3), saying why; the test shows that as a skip, and in CI
  (`CI` set) as a failure, never as a pass. `--dist`
  serves another build of the pages (a before picture) and `--only` takes
  some views.

### The hold, and previews on it

The other engine takes a base write only in a show's turn, and no show has
a turn when no song plays, so a preview cannot write over the show there.
It takes the engine's **hold** instead (`messages.py`, "the hold"): one
hold at a time, opened by a `preview`, `camera` or `night` holder over the
lights it names, for `seconds` (180 by default, 900 at most), and ended
sooner when it is not renewed within its lease (15 s at most). While it
stands the engine draws the held lights with the pictures the holder sends
and refuses every other write `not-your-turn`, with a detail that names the
holder ("A preview holds the lights; its hold ends in at most 180 s").
When it ends the show's turn starts again, so the music program sends its
whole state. A new open replaces any hold that stands, except that the
engine refuses a preview's open `not-your-turn`, with the same detail,
while a camera run or a night run holds the lights. The engine does not
scale a held picture by the house levels; the holder does.

| What | Lights it holds | What it draws | What ends it |
|---|---|---|---|
| The flare, transition and drop previews (`flare_preview_hold.py`, the programs whose `on_engine_hold` is true) | each light backing a group the session may write: the held scene's writes and the program's `extra_snapshot_writes` | the session's writes, run on the preview renderer, each light's frame times its house level | close, a lost page (the heartbeat sweep), the session's ceiling, the engine ending the hold, another preview |
| The colour preview (`room_preview.py`) | each light backing a group the set's entries touch | the same | release, its timer (`TAP_HOLD_S` 5 s, `HOLD_HOLD_S` 60 s), the engine ending the hold, another preview |
| The AV Sync flash (`av_sync_pattern.py`) | each device backing a virtual the room drives, or the one device a narrowed run names | white at `PATTERN_BRIGHTNESS`, or black, at each edge, not scaled | its end, a stop, the engine ending the hold, another preview |

- **Today's engine keeps today's path.** `engine_hold.on_hold()` is true only
  while `light_engine()` is `RemoteEngine`; otherwise every preview writes
  over the show and puts it back as before, and the stored write and frame
  records stay equal (`tests/test_engine_write_golden.py`,
  `tests/test_engine_remote_golden.py`, `tests/test_stepped_scenes.py`).
  The mapping, commissioning and room effect programs never use the hold,
  and neither does the display mode (`dark_light.py`), which lasts longer
  than any hold.
- **One preview hold a process.** Opening one replaces the hold before it,
  and the older session ends. A flare, transition or drop session the
  engine ended stays locked until a fresh open, as at its ceiling, so its
  page's next lap does not take the lights back: `/fire` and `/heartbeat`
  answer `expired` with reason `engine_ended` and a `detail` such as "the
  AV Sync flash replaced it", which the page shows. A camera run's or a night run's
  hold is not replaced: `engine_hold.check_free` asks `GetHold` first and
  raises `HoldRefused` with the page's sentence, for example "A camera run
  holds the lights; its hold ends in at most 42 s." A run that opens
  between the ask and the open is not replaced either: the engine refuses
  the open, and `open_preview` raises the same sentence from its detail.
- **Renewed every `RENEW_EVERY_S` 3 s**, five times a lease. A session ends
  its hold at its own end time ("its time was up"), and a `lapsed` refusal
  of a renewal or a draw ends the session with the engine's reason (what
  follows `ENDED_SAYS`, or the whole detail of a draw the engine answers
  "the hold ended before the picture left: ...").
- **The house moving ends the hold.** The engine refuses the house's
  writes while a hold stands, so its status keeps the old levels until the
  hold ends, and a mode turned to during a preview, Night light among them,
  would wait up to its 180 s. Before each renewal
  `PreviewHold._house_moved` compares what the house program last said
  (`house_program.heard_word()`, read once a second) with what it said
  before the preview's levels were read (`engine_hold.house_now()`, which
  `held_preview.start` and the AV Sync flash take before `house_levels`
  and pass to `open_preview`, so a mode changed while the preview opens is
  seen too). It ends the hold when the mode changed or was cleared, house
  lighting was switched on or off, the season changed (a season lays its
  own levels over the mode), or a held light's music level went down ("the
  house mode changed to Night light", "the house season changed to
  Winter", "the house lowered the music level of tv-strip"). The music
  levels compared are `house_program.show_levels()`, the ones the show
  takes as its base: `music.levels` under a "show" policy, none under any
  other, and a light they do not name is at full. The AV Sync flash, which
  draws every light at full (`open_preview(at_full=True)`), ends on a
  music level only when it reaches 0. When the policy just turned to
  "show", the reason says the music now takes the light lower, since no
  level changed. A season part the house program left out or this cannot
  read is unknown, not over: `house_program` keeps the last one it read
  (`Word.season_said`), so a season that starts meanwhile still ends the
  preview. Before any has been read, it ends nothing, and the first one
  read becomes the hold's. It
  ends the hold also while the latest read of the house program got no
  answer it could read ("the house program stopped answering"), since a
  change would then go unheard; the follower keeps the last mode it heard,
  so the mode alone would never say so. That reason comes first, before
  any change it last heard. `_house_moved` reads both from one
  `house_program.hearing()`, because `in_charge()` forgets what was heard
  on a change of hands. A hold opened before the house program's first
  answer since the lights came to the engine takes that answer as its
  house. What the house program's status does not carry cannot end a hold.
  The preview froze the engine's output levels, which while no song plays
  are the mode's resting levels, while the levels compared are its music
  levels: a resting level edited in place, under the same mode, season
  and music levels, ends nothing.
- **A silent house program refuses a preview.** `open_preview` refuses,
  before it asks the engine for the hold, while `house_program.unanswered()`
  ("The house program is not answering, so the preview cannot start until
  it answers again."), since the hold would end at its first renewal. It
  asks after `house_levels`, whose own refusal names the house program when
  no show's look is on the lights; that sentence stays for that case.
  `held_preview.start` asks the same (`engine_hold.check_heard()`) after
  `house_levels` and before it starts the renderer, so a refused preview
  starts no renderer; `open_preview` keeps the check for every caller.
- **A first picture that fails ends the hold.** No session holds the hold
  until its first picture is drawn, so nothing else would end it before its
  end time: the colour preview ends it when its first `apply` fails, and
  `open_program_hold` reverts the flare, transition or drop session when
  its first step fails. A draw the engine refuses as `invalid`, the
  renderer's own connection closing, or a failure in its own drawing ends
  the hold on the engine with that reason (`HeldPreview._listen` sends
  `EndHold`); only a `lapsed` refusal, whose
  code the renderer passes on, means the engine has ended it already. The
  AV Sync flash draws its first picture in its own task, whose end ends
  the hold however it ends.
- **The lights and their layout are the engine's.** A preview holds each
  light a segment of one of its groups names, at the pixel count, and lays
  out its groups, as the engine's own light settings have them
  (`held_preview.engine_layout`: `GetLights` for the lights, `GetSettings`
  for the groups' config and segments, asked for each preview), never as
  this process's stored fx config does, so a light added, resized or
  regrouped on the new system's Devices page previews as it is now. The
  AV Sync flash holds each such light that backs a group the room drives
  (`device_usage`'s rule) or the one light asked for. An engine that does
  not list them refuses the preview before any hold opens ("The new engine
  did not list its lights, so this preview cannot be drawn: ...").
- **The house levels.** A preview keeps them (rule 1.74): it leaves out a
  light the engine's status shows lent (`withheld`) or off (`dark`, or level
  0), and draws the rest at the level the status gives
  (`engine_hold.house_levels`). A place the house holds under its own name,
  such as one bulb of a Hue area (the status names it `area/bulb`), keeps
  its own state on its own pixels, so that light's level is a list, one a
  pixel; the place's pixels come from the engine's own light settings
  (`GetLights`, each light's `places`), asked only when the status names
  something that is not one of the preview's lights; a name those settings
  neither list nor place is logged as a warning, since no preview can keep
  its level. It asks `GetStatus`
  for each preview and never reads `RemoteEngine`'s copy of the status:
  before the first copy there is none, and every light would read as fully
  on. An engine that does not answer refuses the preview before any hold
  opens ("The engine has not said which lights the house leaves on, so the
  preview cannot start: ..."), and so does one whose status says `starting`
  or names no show in `base.on_the_lights`. The engine says `starting`
  false once it answers at all; `on_the_lights` stays none from its start
  until a show's first write lands in its turn, and until then `output`
  names no light. It can also return to none later and stay there while
  the house program is down, so the refusal names a house program that does
  not answer. A light's level is read once for the whole hold, so it is the
  lower of the status's `level` (now) and `level_target` (where a glide
  ends): a mode gliding into Night light is not held at its earlier
  brightness, and a mode the house turns to later ends the hold (above).
  Once a show's look is on, a light the status names no level for is at
  full: the house program sends only the levels its mode
  changes, so a light the mode leaves at full is never named, and a
  preview cannot instead wait for a level for every light. The AV Sync
  flash leaves out the same lights and draws every pixel the house leaves
  lit at full, since it measures the lights as today's engine draws them.
  A dummy device reaches no light and is never held.
- **Nothing is written to the show,** so a session on the hold keeps no
  snapshot and stores nothing; after a restart there is nothing to land
  back, and the engine ends a hold nobody renews within its lease.
- **The preview renderer** (`preview_renderer/`, started by
  `held_preview.start` as `python -m preview_renderer`). A process of its
  own, so a preview's rendering never runs on the music program's event
  loop: today's render pipeline on a scratch host whose devices are dummy
  devices with each held light's id and pixel count, whose groups are the
  session's groups running what the engine last said they run, and whose
  ownership record lives in a temporary folder. It takes the engine's
  layout and the session's writes on its standard input, keeping of each
  group's config only the settings its own pipeline has a place for,
  and draws on the hold on a connection of its own to the address
  `RemoteEngine.holds_peer()` reached, at up to 30 pictures a second,
  sending one only when it changed. It hears no sound
  (`headless.silence_audio()`), so the parts of an effect that move with
  the music stand still in a preview. It ends when its standard input
  closes. `spectra/` never imports it, so it does not touch the import list.
- **The AV Sync flash's edge.** On today's engine an edge is the middle of
  its write and the write's half width is kept; on the hold it is the
  moment the picture was asked for, and `engine_wait_s` keeps how long the
  engine took to send it (the draw's `sent_steady_s` less the ask). If the
  hold is lost the run stops and `stopped_because` says why; the page shows
  it. Its sound reference comes from the engine that holds the lights ("The
  feeds" above).
- **A scene or a test event fired by hand** (`POST /api/scenes/{id}/fire`
  that is not a dry run, `POST /api/engine/event`) asks `GetHold` first and
  is refused 409 with the same sentence while any hold stands (rule 1.125,
  `engine_hold.refuse_while_held`).
- **A refused hold reaches the page.** The preview routes answer
  `HoldRefused` 409 with its sentence; the AV Sync page shows "pattern
  refused: " and the sentence.

### Checks

All against `tests/engine_stand_in.py`; the check against the real engine
lives in that engine's repository.

- **Whole songs** (`tests/test_engine_remote_golden.py`, through
  `tests/engine_run.py`): the five songs of the stored write logs run three
  more ways. The records the stand-in takes through `RemoteEngine` equal the
  writes today's engine is asked for through its port, in order, value and
  time, and this process's own light layers see only the let-go at the first
  reach; with the mirror on, today's engine is told the stored logs byte for
  byte and the copies equal the same records.
- **The stored logs fix more than the writes.** Where two engine tasks are
  due at one instant their order is the layout of asyncio's timer heap, and
  the nanosecond the stepped clock stops at is rounded from its last stop.
  One more timer in the loop moves both, and a write then lands a poll
  later. `engine_run._BesideLoop` therefore keeps the timers of the link,
  `RemoteEngine`, the mirror and the stand-in on a list of their own, so a
  run with another engine beside it stops the engine's own tasks exactly
  where a run without it does.
- **The mirror's cost** (`scripts/check_engine_mirror_cost.py`): 10,000
  writes each with the stand-in stopped, slow and answering; the bar is
  under 0.2 ms for 99 writes of 100 (`mirror.COST_BAR_NS`), and the script
  exits 1 over it.
- **The turn** (`tests/test_engine_remote_turn.py`): a lapsed offer is
  followed by no further write; the whole state at every turn start; a
  write outside the turn kept and answered not shown; a planned write the
  engine landed sent again at the next turn start, and one whose scene had
  gone at its moment not; a planned write whose turn ended before its
  moment never sent again, at that turn start or a later one, and a planned
  write or a flash outside the turn answered not kept; looks the engine is
  slow to keep cost the music show nothing.
- **Switching back and forth** (`tests/test_engine_remote.py`,
  `tests/test_engine_mirror.py`): after a stretch on today's engine, and
  after the mirror was off or was closed with copies queued, the state the
  other engine is sent is what today's engine was last told; a planned
  copy the other engine let go with its turn, or never had, does not go
  out with a later state.
- **The steady scale** (`tests/test_engine_remote.py`): with the mirror on
  and the room dimmer at a half, then with a room effect's gain as well, a
  held colour the stand-in draws is as bright as today's engine draws it;
  after the lights went to the other engine, the dimmer changed there and a
  game's turn started that engine from nothing, it still is once the lights
  are back; and each time the other engine gets the lights its turn starts
  with the dimmer today's engine was last given. The stand-in draws only
  this: a held colour times the steady scale.
- **The hold** (`tests/test_previews_on_hold.py`, with the preview
  renderer running): the AV Sync flash opens one hold over its lights,
  renews it, draws black and then each edge, and ends it, also when
  stopped early; when a camera run takes the lights the flash stops, says
  why and leaves that hold standing; a refused hold says who holds the
  lights; the house levels leave out lent and dark lights; the flare
  preview draws its scene at the house level, renews, and ends its hold on
  close, on a lost page and at its end time; a second preview replaces the
  first; a scene fired by hand during a preview is refused with the reason;
  the colour preview holds its lights and ends the hold on release; none
  of them writes over the show.
- **The way back** (`tests/test_engine_way_back.py`,
  `tests/test_engine_remote_feeds.py`): after a stand-down and a come-back
  into another base, a light that was dimmed or dark before is neither and
  a Pulse setting ended meanwhile is gone, with no frame sent while the
  other engine held; `GET /liveness` and `GET /api/registry` answer for
  this process while the other engine holds the lights, whether or not it
  answers.

## What the port leaves out, and why

- **The engine's own work**: starting and stopping the live host
  (`live_host.py`), the handover and release steps (`handover.py`,
  `release.py`, `release_fade.py`), the render-plane dead-man
  (`frame_watchdog.py`), the activation report (`activation_report.py`),
  `ownership_reconciler.py`, `device_relocation.py` and `stand_down.py`
  (which the switch's own route calls, not the port). An engine behind
  the port does these for itself; `Take`, `Release`, `RecoverHandover`,
  `GetFreshness` and `GetStatus` are their faces on the port.
- **House lighting** (`house*.py`, `ambient.py`, `api/house.py`): withheld
  lights, frame-rate caps, send-on-change, the Hue freeze and scope. It stays
  on today's engine; the house is not one of the three users this port
  serves. Only its looks cross the port (above, "House
  looks"). It calls `show_output.py`'s base and overlay functions, which
  write output state and levels through the port. `EngineStatus.withheld`
  shows the house's withheld lights, and `ClearOutput.withheld` covers the
  one place the Light Show clears them (`show_output.py`, when the room is
  released).
- **Camera, night and room-effect work** (`room_mapping.py`, `night_run.py`,
  `night_take.py`, `night_held_dark.py`, `sconce_wait.py`,
  `fixture_brightness.py`, `room_effects.py`): stays on today's engine.
  `night_held_dark.py` hands the room back to the music engine with a
  `PortExecutor`, as `handover.py` does.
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
| `spectra/services/show_output.py` | 352, 392, 423, 430, 439, 471 | Light Show | target resolution, light labels, which lights ambient holds, the target list: `host.devices` and `host.virtuals` |
| `spectra/services/show_mods.py` | 65, 96, 123 | Light Show | which groups and lights a Light Show target names: `host.virtuals` and `host.devices` |
| `spectra/services/param_watchdog.py` | 274 | music | each group's `active_effect` |
| `spectra/services/device_preview.py` | 540, 570 | music | the listener above, and which host it is attached to |
| `spectra/services/device_console.py` | 106-124, 367 | music | the running host for device reads and writes |
| `spectra/services/preview_layout.py` | 337 | music | whether each stored group is active on the running host |
| `spectra/services/av_sync_audio_ref.py` | 71 | music | the audio hub |
| `spectra/services/activation_report.py` | 223, 389, 399, 415 | music | a device's config and activation, for the report |
| `spectra/services/dark_fixture_watch.py` | 512 | music | a device, for the dark-fixture watch |
| `spectra/services/release.py` | 160, 162 | music | the host handed to the Hue release fade |
| `spectra/services/handover.py` | 606 | music | engine-side: the host handed to the facade |
| `spectra/services/ownership_reconciler.py` | 505, 511 | music | engine-side: the running devices |
| `spectra/services/stand_down.py` | 73, 106, 124, 149, 154, 161, 183-185 | music | engine-side: the devices and groups the stopping stack held, to stop them and report what is still open |
| `spectra/services/house.py` | 2063, 2149, 2170, 2803, 2859 | house | the house's own devices and host |
| `spectra/services/house_restart.py` | 73, 131, 291, 334 | house | the house's own devices and host |
| `spectra/services/house_energy.py` | 199, 259, 284, 310 | house | the house's own devices and host |
| `spectra/services/house_fixtures.py` | 268 | house | the house's own devices and host |
| `spectra/services/ambient.py` | 452, 656, 659, 943, 945, 1031, 1033, 1100, 1117, 1120, 1283, 1290, 1521, 1525, 1583, 1585 | house | the house's own devices and host |
| `spectra/api/house.py` | 168 | house | the house's own devices and host |
| `spectra/services/night_held_dark.py` | 342, 380, 452-456, 550, 679, 802 | camera and night | held dark's devices and running effects |

## The import list, and how it shrinks

`spectra/engine_port/fx_imports_allowed.txt` names every file under
`spectra/` that imports `fx` directly: the 46 catalogued below and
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

### What is still listed, and why

Every one of the 47 is in one of four groups. None starts a light write of
the music program, the Light Show or the pages that goes round the port.

**The engine's own side.** It stays behind the port as today's engine.

| File | Reason |
|---|---|
| `engine_port/in_process.py` | The port's own engine. |
| `services/fx_seam.py`, `services/fx_executor.py` | The calls the port's effect and settings writes land on. |
| `services/device_console.py` | The calls the port's light-settings messages land on; its Sonic operations send those messages (`601-653`). |
| `services/device_settings.py` | Hands the stored per-light offsets to the engine at its start (`live_host.py:460`) and after a port save (`160`). |
| `services/live_host.py`, `services/engine.py` | Start, stop and run the engine stack. `engine.py:1184` sends `RecoverHandover`. |
| `services/handover.py`, `services/release.py`, `services/release_fade.py` | The steps `Take` and `Release` land on. `handover.py:618` starts the engine with a `PortExecutor`. |
| `services/frame_watchdog.py`, `services/ownership_reconciler.py`, `services/param_watchdog.py` | The engine watching itself; `param_watchdog.py:513, 516` repairs through the engine's executor, which sends `MoveSettings`. |
| `services/device_relocation.py` | Follows a light to its new address and saves the engine's own config (`156`). |
| `services/device_preview.py` | Listens to rendered frames; writes no light. |

**House lighting.** House scenes move in their own parts.

| File | Reason |
|---|---|
| `services/house.py`, `services/house_energy.py`, `services/house_fixtures.py`, `services/house_restart.py`, `services/house_voice.py`, `services/house_console.py`, `services/ambient.py`, `api/house.py` | The house program's own lights, on today's engine. |

**Files that only name contract constants or read the effect registry.** No
engine state and write no light; they wait for the shared contract module.

| File | Reason |
|---|---|
| `services/drift_conductor.py`, `services/drop_switch.py`, `services/scene_compiler.py`, `services/scene_console.py`, `services/scene_response.py`, `services/scene_transition_lead.py` | Effect facts and told keys; their writes go through the port. |
| `services/flare_preview.py`, `services/flare_preview_hold.py`, `services/phase_preview.py`, `services/phase_partner.py`, `services/pre_drop_play.py`, `services/lyric_events.py` | Effect facts, keys and constants. |
| `services/pulse_feed.py`, `services/room_controls.py`, `services/settings_mcp_server.py`, `services/sung_labels.py` | Effect facts, keys and constants. |

`scene_response.py` also advances the word-shape sequence number
(`word_shape_keys.next_seq`), a counter it puts in the values it tells; the
told values themselves go through the port.

**Camera, night, room effects and an account setting.** Outside this port's
three users, or left on today's engine for now.

| File | Reason |
|---|---|
| `services/room_mapping.py`, `services/night_run.py`, `services/night_take.py`, `services/night_held_dark.py`, `services/sconce_wait.py`, `services/fixture_brightness.py` | Camera mapping and night runs. |
| `services/room_effects.py` | Room effects write their gain masks and effects to today's engine. |
| `api/second_account.py` | Stores an account setting that lives in `fx` (`56`); no light is written. |

### Renaming or splitting a listed file

The list is matched by path, so a new path is never added to it, and there
is no override.

- **Split:** the code that imports `fx` stays in the listed file. A new file
  split from it reaches the engine through the port.
- **Rename, or a split that moves the `fx` code:** first move that code onto
  the port in the same change, then take the old path off the list.


## Catalogue of direct fx uses

Every direct use of `fx` inside `spectra/`, by file. Line numbers are as of
the change that last edited that file's section; the check keeps the file
list current, not the line numbers.
`spectra/engine_port/in_process.py` is the port itself and is left out.

- **Kind**: *read* reads engine state or stored engine data; *write*
  changes engine state or stored engine data, or makes an engine object;
  *type only* names a constant, a state name, an exception or record
  class, or a type, and touches no state.
- **Program**: *music* is the music program and the pages that serve it
  (scenes, flares, drops, transitions, room effects over the show, the
  device, registry, ownership and AV Sync pages); *house* is house
  lighting; *camera and night* is
  room mapping and capture, the night run and take, held dark, the sconce
  wait and fixture brightness.

Totals: 400 uses (one `fx` name on one line) in 275 rows across 46
files; by kind 155 read, 63 write and 182 type only; by program 312 music,
54 house and 34 camera and night.

#### `spectra/api/house.py`

Imports at line 162.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 163 | `device_model.list_categories` | read | house |

#### `spectra/api/second_account.py`

Imports at line 39.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 51, 57 | `second_account.status` | read | music |
| 56 | `second_account.set_enabled` | write | music |

#### `spectra/services/ambient.py`

Imports at lines 295, 691, 704.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 470 | `light_ownership.load` | read | house |
| 483 | `light_ownership.RELEASED` | type only | house |
| 484 | `light_ownership.ENGINE` | type only | house |
| 692 | `hue_scope.put` | write | house |
| 707, 737 | `hue_scope.allowed_pairs` | read | house |

#### `spectra/services/device_console.py`

Imports at lines 81, 110, 373, 402, 445, 457, 498, 551.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 114 | `light_ownership.SPECTRA` | type only | music |
| 114 | `light_ownership.load` | read | music |
| 170 | `device_model.CATEGORIES_FILE` | read | music |
| 180 | `device_model.CATEGORIES_FILE` | write | music |
| 193 | `device_model.refresh` | write | music |
| 197, 202, 258 | `device_model.list_categories` | read | music |
| 374 | `facade.handle` | read | music |
| 404, 425, 437, 439, 593, 686, 703 | `device_schema.device_types` | read | music |
| 405 | `device_schema.all_fields` | read | music |
| 412, 557 | `device_timing.delays_ms` | read | music |
| 421 | `device_schema.validate_config` | read | music |
| 446, 499 | `facade.handle` | write | music |
| 458 | `utils.generate_id` | read | music |
| 590 | `device_schema.fields_for` | read | music |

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

Imports at lines 65, 392.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 407 | `device_model.word_shape_form_min_s` | read | music |
| 1128 | `light_ownership.ActivationGrant` | type only | music |
| 1134 | `light_ownership.SPECTRA` | type only | music |
| 1134 | `light_ownership.require_grant` | read | music |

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

Imports at line 238.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 357 | `effects.word_shape_keys.KEYS` | type only | music |
| 359 | `effects.word_shape_keys.NOT_TOLD` | type only | music |

#### `spectra/services/frame_watchdog.py`

Imports at line 90.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 286, 341 | `light_ownership.SPECTRA` | type only | music |
| 292 | `light_ownership.HANDING_OVER` | type only | music |
| 294 | `light_ownership.RELEASED` | type only | music |
| 346 | `light_ownership.load` | read | music |

#### `spectra/services/fx_executor.py`

Imports at line 128.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 136 | `facade.out_of_scope` | read | music |
| 150 | `facade` | read | music |
| 167, 171, 184 | `facade.handle` | write | music |

#### `spectra/services/fx_seam.py`

Imports at lines 44, 157, 253, 265, 295, 310, 425.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 159, 442 | `facade` | read | music |
| 177 | `light_ownership.load` | read | music |
| 178 | `light_ownership.SPECTRA` | type only | music |
| 184 | `light_ownership.RELEASED` | type only | music |
| 188 | `light_ownership.ENGINE` | type only | music |
| 254 | `facade.handle` | read | music |
| 266, 296, 311, 453, 459 | `facade.handle` | write | music |
| 361 | `device_model.round_int_params` | read | music |
| 432 | `facade.out_of_scope` | read | music |

#### `spectra/services/handover.py`

Imports at lines 121, 122, 566, 592, 703.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 247 | `device_output.halted` | read | music |
| 248, 252, 255 | `device_output.halt` | write | music |
| 250 | `light_ownership.yield_to_engine` | write | music |
| 251, 301, 313 | `light_ownership.OwnershipError` | type only | music |
| 284 | `light_ownership.OwnershipRecord` | type only | music |
| 298 | `light_ownership.check_can_begin` | read | music |
| 299 | `light_ownership.engine_holds` | read | music |
| 339, 456, 465, 502, 574, 739, 786 | `light_ownership.SPECTRA` | type only | music |
| 341 | `light_ownership.begin_handover` | write | music |
| 347 | `light_ownership.RELEASED` | type only | music |
| 348 | `light_ownership.ENGINE` | type only | music |
| 369, 432 | `light_ownership.abort` | write | music |
| 374 | `light_ownership.mark_quiesced` | write | music |
| 453 | `light_ownership.commit` | write | music |
| 553, 561 | `host.VENDORED_DEVICE_TYPES` | type only | music |
| 574 | `light_ownership.mint_activation_grant` | read | music |
| 596 | `hue_freeze.pending` | read | music |
| 596 | `hue_freeze.set_pending` | write | music |
| 606, 708 | `facade.set_host` | write | music |
| 785 | `light_ownership.load` | read | music |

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

Imports at lines 296, 303, 310, 1079, 1780, 1814, 1828.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 298, 305 | `utils.WLED` | read | house |
| 312 | `light_ownership.RELEASED` | type only | house |
| 312 | `light_ownership.load` | read | house |
| 1082 | `device_output.set_withheld` | write | house |
| 1787 | `device_output.suspended_scope` | read | house |
| 1788 | `device_output.suspended` | read | house |
| 1792, 1817, 1851 | `device_output.withheld` | read | house |
| 1802 | `device_output.STATE_DARK` | type only | house |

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

Imports at lines 44, 45, 46, 47, 542, 1249, 1258.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 247, 317, 1243 | `host.FxHost` | type only | music |
| 262 | `events.Event.VIRTUAL_UPDATE` | type only | music |
| 263 | `events.Event.VIRTUAL_PAUSE` | type only | music |
| 319, 395 | `audio_ingest.AudioIngestHub` | type only | music |
| 321, 1251 | `audio_ingest.HubMelbankSource` | type only | music |
| 391 | `light_ownership.ActivationGrant` | type only | music |
| 427 | `light_ownership.SPECTRA` | type only | music |
| 427 | `light_ownership.require_grant` | read | music |
| 431 | `device_output.halt` | write | music |
| 433 | `host.FxHost` | write | music |
| 481 | `audio_ingest.AudioIngestHub` | write | music |
| 484 | `audio_ingest.LiveDeviceSource` | write | music |
| 543 | `device_timing.clear` | write | music |
| 939, 1117 | `device_output.is_withheld` | read | music |
| 1250, 1251, 1259 | `effects.audio.AudioAnalysisSource` | write | music |
| 1252 | `audio_ingest.HubMelbankSource` | write | music |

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

Imports at lines 175, 502, 909.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 531 | `utils.get_local_ip` | read | music |
| 571 | `light_ownership.load` | read | music |
| 572 | `light_ownership.SPECTRA` | type only | music |
| 913 | `utils.WLED` | read | music |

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
| 278, 286, 312, 326 | `device_model.ENERGY_FED_EFFECTS` | type only | music |
| 297 | `device_model.ENERGY_ONLY_EFFECTS` | type only | music |

#### `spectra/services/release.py`

Imports at line 122.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 218 | `light_ownership.OwnershipRecord` | type only | music |
| 238 | `light_ownership.load` | read | music |
| 242 | `light_ownership.release` | write | music |
| 241, 246 | `light_ownership.RELEASED` | type only | music |

#### `spectra/services/release_fade.py`

Imports at lines 167, 215.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 168 | `hue_scope.put` | write | music |
| 216 | `hue_scope.allowed_pairs` | read | music |

#### `spectra/services/room_controls.py`

Imports at line 1956.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 1962 | `device_model.word_shape_form_min_s` | read | music |
| 1966 | `device_model.word_shape_hold_x` | read | music |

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
| 72 | `device_model.get_param_meta` | read | music |
| 102, 227 | `device_model.bg_color_blocked` | read | music |
| 118 | `device_model.accent_param_for` | read | music |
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

#### `spectra/services/sung_labels.py`

Imports at lines 74, 150.

| Lines | fx name | Kind | Program |
|---|---|---|---|
| 151 | `effects.word_shapes.SHAPES.values` | read | music |
| 311, 473 | `device_model.effect_types` | read | music |
