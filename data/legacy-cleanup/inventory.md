# Legacy cleanup — removal inventory

The Admiral, 2026-12-24: *"let's clean up: we don't ever use the old spotfx
world or old ledfx, only spectra."*

This file is written BEFORE the second layer of the cleanup (the legacy
SpotFX authoring world) and states, per item, the evidence that SPECTRA does
not use it — and, for everything kept, why. The first layer (the separate
LedFX program and the `spot-effects` light-ownership world) is already
committed; its own account is in `report.md`.

Method, and what counts as evidence:

* **Python imports.** Nothing under `spectra/` imports spot-effects runtime
  internals — `grep -rn 'from \(api\|services\|routers\|models\|config\)'
  spectra/` returns nothing, and `scripts/check_process_split.py` fails a
  branch that breaks that. So the ONLY way SPECTRA can depend on legacy code
  is over a socket.
* **HTTP/WS calls.** Two call sites: the engine's bridge
  (`spectra/services/bridge.py`, `http://127.0.0.1:8000`) and SPECTRA's own
  web app, whose `src/api/spotfx.ts` client prefixes `/api/...` on port 8000
  while `src/api/client.ts` reaches SPECTRA's own `/spectra/api/...`. Every
  `apiGet/apiPost/apiPut/apiDel` through `api/spotfx` is a legacy endpoint
  SPECTRA genuinely consumes.
* **The UI is not evidence of an API's death, and an API is not evidence of
  its UI's life.** They are separated below for that reason.

---

## 1. Removing: the legacy authoring UI (`web/src/`)

SPECTRA replaced every one of these with its own page. They are browser
surfaces only: nothing server-side serves them, nothing imports them, and
the data they authored is read through APIs this change keeps (section 3).

| Page / route | What it authored | Replaced by | Evidence it is not SPECTRA's |
|---|---|---|---|
| `/` — `components/EventList/` | the event list (the old home page) | SPECTRA's Home + Scenes | SPECTRA's app never loads `web/`; its own `index.html` is `spectra/web/` |
| `/event/:id` — `components/EventEditor/` | an event: actions, intensity/light-mode **choosers**, ramps | SceneV2 + the response engine (`spectra/services/scene_response.py`) | same; the chooser grammar has no SPECTRA reader |
| `/builder` — `web/src/builder/` | hand triggers on the waveform | SPECTRA's own Test Bed (`spectra/web/src/timeline/`) | the SPECTRA page is a separate implementation with its own canvas (`spectra/web/src/timeline/canvas/`) |
| `/setlists` — `web/src/setlists/` | setlist trigger overrides (the per-song chooser) | SPECTRA's per-song scene/intensity surfaces | — |
| `/triggerless` — `web/src/triggerless/TriggerlessPage.tsx` | triggerless-profile authoring (the no-trigger fallback) | SPECTRA's drift/response declarations, which run on every song | the page is one file with no SPECTRA counterpart; its API (`routers/triggerless.py`) is not among the endpoints SPECTRA calls (method above) |
| `/scenes` — `web/src/scenes/` | legacy SceneV2 authoring | SPECTRA's full tabbed scene editor | — |

Kept in `web/src/` (NOT authoring, still the only surface for what they do):
`nowplaying/`, `debug/`, `devices/`, `colorsets/`, `settings/`, `timingviz/`,
`help/`, and the shared `components/`, `api/`, `lib/`, `store/`, `styles/`
those depend on.

`web/src/help/helpContent.ts` loses the topics for the removed pages in the
same change (CLAUDE.md's help rule).

## 2. Removing: the external LedFX program's last settings surface

| Item | Evidence |
|---|---|
| `settings.ledfx_host` / `ledfx_port` / `ledfx_base_url` / `ledfx_url` (`config.py`), the `LEDFX_HOST`/`LEDFX_PORT`/`LEDFX_BASE_URL` env vars | the program they address is retired; after layer 1 the only readers left are `api/ledfx_client.py`'s own request path and the Settings page card below |
| the SpotFX Settings page's "LedFX" host/port card (`web/src/settings/SettingsPage.tsx`) and `ledfx_base_url` in `routers/settings_router.py`'s payload | it configures the address of a program that no longer runs |

## 3. KEEPING — and why (the "when in doubt, keep it" list)

**Every legacy router stays.** Each one below is called by SPECTRA itself,
over HTTP, today. This is the single biggest finding of this inventory: the
old app's *APIs* are load-bearing for SPECTRA's analysis, test-bed and
timing surfaces even though its *authoring UI* is dead.

| Legacy API | Who in SPECTRA calls it |
|---|---|
| `GET /api/events` (`routers/events.py`) | `spectra/web/src/api/queries.ts::useEvents()`, drawn by the Test Bed (`timeline/BuilderPage.tsx`) and its trigger pickers |
| `/api/profiles`, `/api/profiles/by-uri`, `/api/profiles/triggers/edit`, `/api/profiles/triggers/provenance` (`routers/profiles.py`) | `spectra/web/src/timeline/queries.ts`; `spectra/services/trigger_store` write-back; `services/spectra_trigger_sync_client.py` |
| `/api/palettes` (`routers/palettes_router.py`) | `timeline/components/PaletteCard.tsx` |
| `/api/setlists` (`routers/setlist_router.py`) | `timeline/queries.ts` |
| `/api/audio-shape/*` (`routers/audio_shape_router.py`) | the Test Bed's waveform, librosa and calibration panels; the Debug page's status/perception-trim |
| `/api/lock-history/*` (`routers/lock_history_router.py`) | `timingviz/LockHistoryPanel.tsx`, `WholeSongCheckPanel.tsx`, the engine's whole-song settings |
| `/api/timing-viz/dump` (`routers/timing_viz_router.py`) | `timingviz/TimingVizPage.tsx` |
| `/api/debug/*` (`routers/debug_router.py`) | `debug/useDebugFeeds.ts` (xcorr frames), `debug/DebugPage.tsx` |
| `/api/control/recapture` (`routers/control.py`) | `debug/DebugPage.tsx` |
| `/api/color-sets` (`routers/color_sets_router.py`) | `spectra/services/color_sets.py`, the Colour Sets page |
| `/api/settings`, `/api/spotify/*`, `/api/jukebox/*`, `/api/absorb/*` | the bridge and SPECTRA's own Jukebox/Absorb pages |
| `/api/sequencer/*`, `/api/effect-params`, `/api/gradients`, `/api/devices`, `/api/gif-assets`, `/api/shape-map`, `/api/scenes-v2`, `/api/auth` | the device page, effect-param registry, GIF assets, the scene sync and the login the above all need |

**Engines kept, with the reason each is not dead code:**

| Module | Why it stays |
|---|---|
| `services/trigger_engine.py` | the legacy run loop fires nothing (`legacy_trigger_engine_enabled` is False, retired 2026-08-20) but it still refreshes `state.timing` every tick, which is what the bridge relays to SPECTRA's own trigger clock. Removing the firing half is a 7k-line refactor across the one object SPECTRA's timing depends on — listed in `report.md` as a candidate for his word, not done here. |
| `services/embedded_trigger_service.py`, `services/analyzed_trigger_store.py`, `services/audio_shape_service.py`, `services/tune_scheduler.py` | the trigger SCORING pipeline, reached from `routers/ai_triggers_router.py` and from the analysis path SPECTRA reads (`storage/analyzed_triggers/`) |
| `services/selection_kernel.py`, `services/scene_sequencer.py` | reached from `routers/sequencer_router.py`, whose config/curves shape SPECTRA's own `/spectra/api/sequencer` mirrors |
| `services/uscore_planner.py` | reached from `services/auto_offset_service.py` — the xcorr/lock path, not authoring |
| `services/morph_*.py`, `services/scene_v2_compiler.py`, `services/scene_absorb.py`, `services/ambient_mode.py`, `services/display_mode.py`, `services/source_watchdog.py` | all callers of `api/ledfx_client.py`'s write plane. After layer 1 that plane can never write (`_spot_effects_owns()` returns False, so every `_request` sheds), so they are inert — but they are reached from routers kept above, and cutting them is the same multi-thousand-line refactor. Candidates in `report.md`. |
| `api/ledfx_client.py` | still the transport object `routers/debug_router.py`'s `ledfx-health` (read by SPECTRA's Debug page) and the modules above hold. Inert as a writer; kept as a module. |
| `services/setlist_runtime.py` | imported by `api/spotify_client.py`, which is the live Spotify feed |

**Stored data: nothing is deleted or rewritten.** `storage/events.json`,
`storage/profiles/*.json` (his hand triggers included),
`storage/fixed_event_overrides.json`, `storage/color_sets.json` and the
setlist/triggerless stores all stay exactly as they are, and so does every
reader of them — `spectra/services/legacy_trigger_migration.py` reads the
legacy corpus on purpose, and the profile store is still written through
`/api/profiles/triggers/edit` by SPECTRA itself.

**On-disk and unit files: untouched.** `~/.config/systemd/user/ledfx.service`,
`/home/javi/ledfx` (the venv), `~/.ledfx` and `/home/javi/ledfx-src` are not
this change's to delete; they are listed in `report.md` as candidates for his
explicit word.
