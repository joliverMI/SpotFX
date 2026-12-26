# Legacy cleanup — what went, what stayed, what is now a leftover

The Admiral, 2026-12-24, commenting on DJ's transition plan page, verbatim:

> let's clean up: we don't ever use the old spotfx world or old ledfx, only
> spectra.

Branch `fm/legacy-cleanup`, five commits, each independently revertible:

| # | Commit | What |
|---|---|---|
| 1 | `refactor: retire the separate LedFX program and the spot-effects world` | layer 1 — the external program's integration and the second ownership world |
| 2 | `docs(legacy-cleanup): removal inventory…` | `inventory.md`, written before layer 2 as the build asked |
| 3 | `refactor(web): remove the legacy SpotFX authoring UI` | layer 2 — the authoring pages and the program's last settings surface |
| 4 | `docs: retire the second world from the ownership docs and the ledger` | layer 3 — the documents that still described it as current |
| 5 | `test(scripts): repoint the executable specs at the one remaining world` | the three repo self-checks that asserted the old default |

---

## 1. Removed

### The separate LedFX program

* `spectra/services/ledfx_release.py` — the direct httpx client that
  deactivated the program's virtuals during a release.
* `handover.SpotEffectsSide` and its `_systemctl()` helper — the only code in
  this repository that could `systemctl --user start/stop ledfx`.
* `services/spectra_liveness_reconciler.py` — ran only while the retired world
  owned the room.
* `api/ledfx_song_client.py` and the `song_source` setting (both the
  `"ledfx"` branch in `main.py` and the field in `config.py` /
  `/api/settings` / the Settings page). **The Spotify container's song-info
  bridge itself is OUTSIDE this repository** (it lives in the Spotify stack as
  `mpris_to_ledfx.py`); what was removed is this repo's consumer of it.
  Nothing here reads it now — Spotify is the only song source.
* The LedFX-restart watchdog inside `api/ledfx_client.py`
  (`_ledfx_watchdog_tick`, `_restart_ledfx_service`,
  `_ledfx_restart_veto_reason`) — it could resurrect a quiesced program, which
  was merge-scout §4d's resurrect trap.
* `spectra/config.py::ledfx_url()` / `ledfx_ws_url()`; `fx_seam`'s HTTP
  transport and `_raise_for_failed_body`; `device_preview`'s LedFX WebSocket
  consumer and its `source: "ledfx"` value; the ownership reconciler's
  `ledfx.service is active` probe; the `LedFX: Restart Service` VS Code task;
  `deploy/spotfx.service`'s `After=snapclient.service ledfx.service`.
* `scripts/verify_dark_light_fixtures.py`'s `--ledfx-url` read.
* `scripts/seed_spectra_fx_live.py` no longer DEFAULTS `--source` to
  `~/.ledfx/config.json`: that snapshot predates every device change since,
  and re-running the seeder against it would overwrite SPECTRA's live device
  layer with stale definitions. **The file on disk is untouched.**

### The `spot-effects` light-ownership world

`fx/light_ownership.py`'s `WORLDS` holds SPECTRA alone and the shipped
default owner is now `released` — nobody drives the room until something
takes it. The record, its two-step handover and every gate are otherwise
UNCHANGED: the never-two-writers ordering is the Admiral's architecture
decision, and the offline proofs still exercise it by NAMING a second world
(`tests/conftest.py`'s `OTHER_WORLD`, `scripts/check_ownership.py`'s and
`scripts/check_process_split.py`'s own) rather than borrowing the retired one.

`services/write_plane_watchdog.py` is now a plain systemd process-liveness
ping. Every predicate it evaluated was about the legacy write plane; once the
record could never grant that process the room, each one was permanently
excused, so there was nothing left to judge.

### The legacy SpotFX authoring UI

The SpotFX app's pages: Events (its old home page), the Event editor and its
whole action tree, Profile Builder, Scenes, Set Lists, Triggerless, and the
world strip that existed only to tell the two worlds' pages apart. Now Playing
is the home page. Dead shared components were pruned by reachability from
`web/src/main.tsx`, not by eye.

### Help and docs

`spectra/web/src/help/helpContent.ts` (ownership, release, device strip,
the preview `source`), `web/src/help/helpContent.ts` (the removed pages'
sections and every concept/search entry that named one),
`docs/SPECTRA_HANDOVER.md` (rewritten; the go-day switch and the
rollback-to-spot-effects are kept under explicit HISTORY banners),
`docs/agents/devices-and-ownership.md`, `docs/agents/spectra-engine-core.md`,
`docs/agents/sonic-and-colour.md`, and `docs/SPECTRA_SPEC.md` §137.

## 2. Deliberately kept

**Every legacy ROUTER.** This is the finding that shaped the whole cleanup:
nothing under `spectra/` imports spot-effects internals
(`scripts/check_process_split.py` §1b enforces it), so the only coupling is
over a socket — and over that socket SPECTRA calls almost every legacy API
today: `/api/events` (its Test Bed's event pickers), `/api/profiles` +
`/api/profiles/triggers/{edit,provenance}`, `/api/palettes`, `/api/setlists`,
`/api/audio-shape/*`, `/api/lock-history/*`, `/api/timing-viz/dump`,
`/api/debug/*`, `/api/control/recapture`, `/api/color-sets`. The authoring UI
was dead; the APIs are load-bearing. Per-endpoint evidence: `inventory.md`.

**`services/trigger_engine.py`.** Its run loop fires nothing
(`legacy_trigger_engine_enabled` is False, retired 2026-08-20) but it still
refreshes the `state.timing` block the bridge relays to SPECTRA's own trigger
clock — and this build's own hard limit was to leave the music delay and every
timing path untouched.

**`api/ledfx_client.py` and its callers** (`ambient_mode`, `display_mode`,
`scene_absorb`, `color_set_absorb`, `scene_v2_compiler`, `source_watchdog`,
`morph_*`, `scene_sequencer`). The module is INERT as a writer:
`_spot_effects_owns()` returns `False` by construction, so every `_request`
sheds before it can send. It is kept because it is reached from routers above
(`debug_router`'s `ledfx-health`, which SPECTRA's own Debug page reads;
`device_manager`'s virtuals list; `shape_map_router`; `gif_assets_router`) and
because its heavy callers live inside the timing path above. See §4.

**`settings.ledfx_host` / `ledfx_port` / `ledfx_base_url` / `ledfx_url`** in
`config.py`, documented for what they now are: the base URL that inert
transport builds its httpx clients against, and the knob the test harness
repoints (`tests/conftest.py`'s `fresh_ledfx_client`) to stand a fake server
in front of it. There is no user-facing setting for them any more.

**`settings.ledfx_trigger_buffer_ms`** — a TIMING quantity (a lead), named in
`docs/SPECTRA_TIMING_CONVENTIONS.md`. Untouched, deliberately.

**`spectra/services/legacy_trigger_migration.py`** and every other reader of
his stored legacy data.

**`spectra/services/ownership_reconciler.py`'s WLED probe** — it survived
because it asks the fixture who is painting it rather than asking systemd who
is running, so it does not depend on the retired program. **CORRECTED
2026-12-26 (HOUS-372-18):** this paragraph originally said it "catches ANY
rogue process painting a strip". It does not. It is an ADDRESS check — it
catches a writer on ANOTHER MACHINE, and a second program on SPECTRA's OWN
computer is still missed, because it sends from this same host and the
fixture reports this host's address in `lip`. The 2026-08-13 incident's own
second writer was exactly that, so the probe would not have caught that
night. See `docs/agents/devices-and-ownership.md`'s two-writers block and the
module's own docstring.

## 3. Now unused-looking — candidates for his explicit delete word, NOT acted on

Nothing in this list was touched. Each needs his word.

| Thing | Size / state | Why it looks unused |
|---|---|---|
| `~/.config/systemd/user/ledfx.service` | 264 B, `inactive` + `disabled` (read-only check) | nothing in this repository starts, stops, orders against or names this unit any more |
| `/home/javi/ledfx` | 380 MB (the program's venv) | the program it runs is retired |
| `~/.ledfx` | 25 MB (its config + data) | nothing reads it; `seed_spectra_fx_live.py` no longer defaults to its `config.json`, and pointing anything back at it would be harmful (§1) |
| `storage/events.json`, `storage/profiles/*.json` (his hand triggers), the setlist and triggerless stores, `storage/fixed_event_overrides.json` | HIS DATA | **recommend keeping.** The APIs that read them are kept and SPECTRA calls them; his hand triggers are explicitly "stored but out of all future work", not "delete" |
| `storage/color_sets.json` | HIS DATA | **keep** — SPECTRA reads it live |

**Keep `/home/javi/ledfx-src`** (985 MB): it is the fork `fx/` is vendored
from, and the vendoring workflow still git-archives a pinned commit out of it.

## 4. Named NOT done, with the reason

**The `LEDFX_HOST` write plane itself (`api/ledfx_client.py`) is still in the
tree.** The Captain's intent names it, so this is the gap worth his word.

Why it is not removed here: its ~110 call sites are not in the authoring UI,
they are in the legacy ENGINE — 63 in `services/trigger_engine.py` alone, 19
in `services/ambient_mode.py` — and `trigger_engine.py` is the module that
still produces the `state.timing` block SPECTRA's trigger clock rides on. The
build's own hard limit was "keep the music delay (order 30) and every timing
path untouched", so the write plane cannot go without first lifting the timing
refresh out of a 7,251-line file. That is a real refactor of a live timing
path, not a deletion, and it should be a dispatched task of its own.

**What makes this safe to leave**: the plane cannot write. `_spot_effects_owns()`
is now a hardcoded `False`, so every `_request` sheds at the gate, and the
address it would have sent to has nothing listening. Its callers are inert in
the same way.

## 4b. THE SHIPPED DEFAULT OWNER — is it a live behaviour change? (DJ's ask)

Short answer: **no. Nobody's ownership of the room changes on deploy.**

**Required?** Yes. `spot-effects` stops being a valid owner the moment
`WORLDS` holds SPECTRA alone — a record naming it would be rejected as
unreadable — so the default constant HAD to become one of the two values
that remain.

**Which one, and why `released`.** On an absent or corrupt record master fell
back to `spot-effects`, whose practical meaning was *SPECTRA does not assume
it owns the room*. `released` keeps that direction exactly. `spectra` would
reverse it: a corrupt record would have SPECTRA believe it owns the lights
and start driving them with no take behind it. `released` is also what
`recover_stale_handover` already lands an abandoned handover on, so the two
agree.

**What the live room owner is today** — read with `cat`, nothing written.
The live units run from `/home/javi/SpotFX` (`systemctl --user show spectra
-p WorkingDirectory`), so the record is
`/home/javi/SpotFX/storage/spectra/ownership.json`:

```
"owner": "spectra",  "handover": null,  "updated_at": 1795105273.6   (2026-11-19)
```

its last history entry being `handover_commit — spectra owns the lights
(from released) — PARTIAL — 2 light(s) skipped` (the two kitchen sconces,
unreachable at activation).

**What a restart after deploy sets it to: the same, `spectra`.** `load()`
reads that file; the shipped default is consulted ONLY when the record is
missing or unreadable, and this one is present and valid. `spectra` is still
a member of `WORLDS`, so nothing in this record is rejected by the change.

**The behaviour change, stated exactly.** It is confined to the
absent-or-corrupt-record case. There, previously, the legacy write plane
could write and SPECTRA could not; now neither can. Strictly safer — and
that plane cannot write under any record now anyway (§4).

**One visible string changed**, and it is in code, not papered over in a
test: `GET /api/liveness` reports `state: "released"` where it reported
`"dark"` for a room nobody has taken. The key is informational; `healthy` is
untouched. `tests/test_param_watchdog.py` asserts the new value with that
reasoning written beside it.

**SPECTRA still takes and holds the room exactly as before.** The take path
the live record itself shows — `released` → `quiescing` → `activating` →
`commit` — is the one `tests/test_handover.py`, `test_release.py`,
`test_release_ping.py`, `test_take_back_partial.py`, `test_pretake_ping.py`,
`test_spectra_activation_truth.py`, `test_night_self_take.py`,
`test_take_scope.py` and `test_process_split.py` drive, plus
`scripts/check_ownership.py` and `scripts/check_process_split.py`. All pass.

## 5. Verification

* **The full suite is the authority here, and the targeted runs lied.** 20
  affected files passed while ~110 OTHER tests were broken by the shipped-
  default change (§4b): everything asking "is someone driving this room"
  reported dark, and every fire-path test had been riding the retired HTTP
  transport without once exercising SPECTRA's own facade. Fixed in
  `test: state the owned-room precondition the old default used to give
  away`, with the precondition NAMED per file (`owned_room`) rather than
  seeded globally — an autouse blanket would have hidden a real refusal
  regression. That commit's message carries the full account.
* **The whole suite, on the final tree: 17 failures, none of them this
  branch's.** Nine match a `git archive` baseline of `master` run in the
  same interpreter (`capture_doctor`, `device_console`, `house_phase4`,
  `legacy_trigger_migration`, `predrop_view`, `show_console` ×2,
  `spectra_engine`, `video_recorder`). Four more the full suite surfaced
  that the targeted runs never covered, each proven pre-existing against
  that same `master` tree:
  `test_house_restart_hold::test_after_resume_unfreezes_an_area_nothing_holds`
  fails IDENTICALLY on `master` run alone (same assertion, same
  "kept frozen" warning), and the three in
  `test_crystal_activation_verify` are a storage-isolation leak, not an
  ownership one — `live_host._restrict_to_genuinely_driven()` intersects
  the config's declared virtuals with
  `room_topology.genuinely_driven_virtual_ids()`, which reads the device
  models and scene store, so once an earlier file has seeded either, the
  intersection with this test's `chain-*` virtuals is empty and the
  expected-active set collapses. Running `tests/test_[abc]*.py` reproduces
  exactly those four on BOTH trees, so the cause predates this branch.
  The four in `test_shoal_burst.py`
  compare the tree against a `git archive` of the BRANCH'S MERGE-BASE and
  assert the two differ, while `git diff c931c387..HEAD` over
  `transition_cloud.py`, `fish.py`, `orbits.py`, the harness and the test
  itself is empty: it cannot pass on any branch whose merge-base already
  carries the feature, and in a tree with no `.git` it skips rather than
  passes, which is why a plain archive baseline does not show it.
* A real hazard closed on the way past: `fx.light_ownership.OWNERSHIP_FILE`
  points at the LIVE `storage/spectra/ownership.json`, so any test that did
  not repoint it was reading his live record. Every test now gets its own.
* Affected test families green: 20 files covering handover, release,
  release-ping, release-fade, the ownership reconciler, take-back/partial,
  take scope, pretake ping, the night run (all four files), activation truth,
  fx_seam, device preview, preview stream, the write-plane watchdog, the
  process split, the self-take E2E and commissioning — exit 0.
* Executable specs: `scripts/check_ownership.py` (ALL OWNERSHIP INVARIANTS
  HOLD), `scripts/check_process_split.py` (ALL CHECKS PASSED),
  `scripts/check_commissioning.py` (ALL COMMISSIONING CHECKS PASSED),
  `scripts/check_audio_shape_centered_playhead.mjs` (ALL OK — this is what
  proves the two timeline twins are still byte-identical after the Builder
  page came out).
* `scripts/check_spectra.py` has a PRE-EXISTING failure
  (`fx_seam._body({...})` with no `virtual_id`); the call site and
  `_compose_room_effect` are byte-identical to `master`'s, so it is not this
  branch's.
* Both frontends: `npx tsc --noEmit` clean and `npx vite build` clean, for
  `web/` and `spectra/web/`.
* Nothing live was touched: no restart, no deploy, no light, no sound. The
  only reads of his machine were `systemctl --user is-active/is-enabled ledfx`
  and `du`/`ls` on the paths in §3.

## 6. Deploy notes (DJ owns the deploy; this is the recipe, not permission)

**Expected visible change: NONE.** Nothing removed could act — the legacy write
plane sheds every call by construction, the LedFX program was already stopped
and its unit is inactive and disabled, and the authoring pages had no
server-side consumer.

| Change | Needs |
|---|---|
| Backend (`config.py`, `routers/settings_router.py`, `main.py`, `api/`, `services/`, `deploy/spotfx.service`) | `systemctl --user restart spotfx` |
| SPECTRA backend (`spectra/`, `fx/`) | `systemctl --user restart spectra` — **the restart hazard applies**: it re-activates the live room if SPECTRA owns it, and can fire a real scene in his room. Pick the moment. |
| SpotFX frontend | `cd web && npx vite build`, then refresh |
| SPECTRA frontend | `cd spectra/web && npx vite build`, then refresh |

`deploy/spotfx.service` changed (the `After=` line), so a `systemctl --user
daemon-reload` belongs with the `spotfx` restart.

Restarting `spotfx` while SPECTRA owns the room takes `/spectra/*` — including
his real remote path — unreachable for the length of the restart and drops the
music-state bridge until it reconnects (AGENTS.md's own safety rule). That is
the ordinary cost of any `spotfx` deploy, not something this change adds.
