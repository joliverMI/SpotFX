# fx/ — vendored LedFX render pipeline

Source: the SpotFX LedFX fork at `/home/javi/ledfx-src`,
branch `wip/matrix-dancers-snapshot-20260812`, commit `149f4470`
("WIP snapshot: dancer/eye/shapemap/lattice matrix work as of 2026-08-12").
License: GPL-3.0 (`fx/LICENSE`, copied from the fork's `LICENSE.txt`).

This is Stage 1 of the approved Option C merge
(`/home/javi/fleet-spotfx/data/spotfx-ledfx-merge-scout/report.md` §3,
`decision-merge-architecture-choice.md`): the subset of `ledfx/` that
production actually uses, imported as `fx.*` inside SpotFX. The fork stays
installed and untouched; nothing here runs unless the in-process facade is
switched on (`settings.fx_in_process`, default off).

## What is vendored (verbatim except the deviations below)

- Core: `color.py`, `config.py`, `consts.py`, `events.py`, `shapemap.py`,
  `transitions.py`, `utils.py`, `virtuals.py`, `scenes.py`, `assets.py`
- Effects plumbing: `effects/__init__.py` (effect base + server-side tween
  engine), `twod.py`, `audio.py`, `melbank.py`, `mel.py`, `math.py`,
  `gradient.py`, `hsv_effect.py`, `modulate.py`, `temporal.py`, `gifbase.py`,
  `particle_handoff.py`, `lattice.py`, `oneshots/oneshot.py`,
  `utils/logsec_helper.py`, `utils/get_info.py`
- The effects production uses (the 19 in `config/effect_params.json` plus
  `singleColor`; `dancer` brings `dancer_moves` + `dancer_flames`):
  blackhole, blackhole1d, blender, concentric, dancer, equalizer2d, eye,
  fireworks, fireworks1d, gifplayer, keybeat2d, melt, noise2d, orbits,
  orbits1d, pacman, power, radial, squiggles, singleColor
- Devices: registry (`devices/__init__.py`), the three production driver
  families — `ddp.py`/`wled.py` (plus `e131.py`, `udp.py`, `packets.py` which
  `wled.py` imports), `hue.py` (the fork's hardened Hue entertainment driver,
  as-is), `dummy.py` — and nothing else (the other ~20 drivers are dropped)
- Support pulled by `utils.py`/`assets.py`: `libraries/cache.py`,
  `utilities/{gradient_extraction,image_utils,security_utils}.py`

SpotFX-authored modules living in `fx/` (NOT fork code, no upstream to
re-diff against): `headless.py`, `facade.py`, `host.py`, `light_ownership.py`,
`audio_ingest.py`, `device_model.py`, `device_schema.py`, `device_timing.py`,
`virtual_gain_mask.py`, `device_identity.py`, `stepped.py`, `second_account.py` (the second
Spotify account's lock — not a render module; it lives here because fx/ is the
one library SPECTRA, SpotFX and the capture lane may all import).

Dropped entirely (per report Option C): `core.py`, the aiohttp server and
`ledfx/api/*`, the LedFX frontend, zeroconf/mDNS, integrations, sentry, tray
icon, sendspin, nowplaying, presets library, playlists.

`effects/oneshots/` and `effects/utils/` have no `__init__.py` in the fork
(namespace packages); that is preserved here.

## Import rewrite

Mechanical rewrite in every vendored file — import statements only, plus the
three registry package-name strings (`"ledfx.effects"` → `"fx.effects"`,
`"ledfx.devices"` → `"fx.devices"`, `"ledfx.virtuals"` → `"fx.virtuals"`) and
`ledfx.api.websocket.` attribute references in `effects/audio.py`. Local
variables named `ledfx` (the core object handle) are untouched.

Licence notices for this directory: `fx/NOTICE.md`.

## Deviations from verbatim (complete list)

1. `effects/audio.py`: `import sounddevice as sd` →
   `from fx.compat_sounddevice import sd`. Importing sounddevice initializes
   PortAudio and scans audio hardware at import time; the proxy defers that
   to first use. See `fx/compat_sounddevice.py`.
2. `effects/utils/get_info.py`: module-scope `import aiohttp` moved into the
   two functions that use it. aiohttp belongs to the dropped web stack and is
   not a SpotFX dependency; the helper only runs in logsec diag mode.
3. `consts.py`: `import ledfx_assets` → `import fx.assets_builtin as
   ledfx_assets`. The fork's `ledfx_assets/` is 23 MB of media; the shim
   keeps `LEDFX_ASSETS_PATH` resolvable (builtin:// lookups find nothing —
   production GIFs live in the user asset store under the fx config dir).
4. New SpotFX-authored boundary stubs (not fork code): `api/websocket.py`
   (WEB_AUDIO_CLIENTS / WebAudioStream / ACTIVE_AUDIO_STREAM),
   `sendspin/{__init__,config,stream}.py` (SENDSPIN_AVAILABLE = False),
   `assets_builtin/`, `compat_sounddevice.py`.
5. `device_model.py` — SpotFX-authored (not fork code): the shared device
   model (categories/virtual topology, effect-param registry, scope
   resolution) the architecture decision places in the shared library.
   SPECTRA imports it; spot-effects keeps its own services until replaced.
6. `effects/blackhole.py`: the event-horizon glow and charge/drop halo no
   longer default to hardcoded `horizon_color` white — `horizon_follow_blobs`
   (new config key, default `True`) samples the live blob gradient each
   frame instead (`fx.effects.blackhole.Blackhole2d.draw`); set it `False`
   to restore the original literal-`horizon_color` behavior byte-for-byte.
   Not yet ported back to the fork source at `/home/javi/ledfx-src` — the
   fork and this file have drifted on this one effect until that happens.
7. `virtuals.py`: two `except` clauses broadened to `except Exception`
   (report gate "the crystal lazy-activation class", two-writers incident
   2026-08-13) — `Virtuals.create_from_config`'s per-virtual effect-restore
   (was `except (RuntimeError, ValueError)`) and `Virtual.activate`'s
   `activate_segments` call (was `except ValueError`). Any other exception
   type (a Hue handshake failure, a socket error) escaped both uncaught and
   could abort the whole per-virtual activation loop, stranding every
   virtual still to come in config order — the crystal-mapper darkfault.
   Behavior otherwise unchanged: still logged, still non-fatal to the
   virtual itself.

8. `utils.py`: new `WLED.get_info()` method (json/info GET, same
   `_wled_request` pattern as `get_state()`). Not in the fork — added so
   SPECTRA's device-liveness verification (`spectra/services/
   live_host.py::device_gaps()`) can read WLED's realtime "live" flag,
   which the device reports only under json/info, never under json/state
   (get_state()'s endpoint carries on/bri/ps/seg but no "live" key —
   verified against real WLED devices, 2026-08-14).
9. `devices/__init__.py`, `devices/hue.py`, `devices/wled.py`, and
   `fx/host.py` (SpotFX-authored, not vendored): stop-at-teardown fix
   (BEHAVIOUR CHANGE — spectra-hue-bridge/report.md, PR
   fm/spectra-hue-stop-fix). `Device.deactivate()` is synchronous and, on
   Hue/WLED, fires an unawaited device-stop coroutine
   (`async_fire_and_forget` — the bridge's `action: stop` PUT / WLED's
   `{"live": false}`) so it never blocks callers that must stay
   synchronous (render-thread/event-loop callers via `set_effect`,
   `check_and_deactivate_devices`, etc.). `FxHost.shutdown()` used to call
   that plain `deactivate()` and then immediately shut its
   `ThreadPoolExecutor` down with no intervening `await` — the scheduled
   stop coroutine never even started before its executor was gone
   (`RuntimeError: cannot schedule new futures after shutdown`, 100%
   reproducible on every SPECTRA↔spot-effects ownership handover quiesce).
   The Hue bridge, never told the entertainment session ended, held it
   open until its own idle timeout lapsed, and the *next* activation ate
   that as a DTLS handshake timeout — the intermittent "DTLS handshake to
   Hue bridge timed out" failures, worse on the second bridge in
   activation order (Dining Hues).

   Fix: `Device.deactivate()`'s subclasses (Hue, WLED) now dispatch their
   stop/release coroutine via `Device._dispatch_teardown_task()`, which
   remembers the resulting `Task` on the instance instead of letting it
   float free. `Device.async_deactivate()` (new; default no-op wrapper
   around `deactivate()` for device types with nothing pending) awaits
   that remembered task if one is pending; `Devices.
   async_deactivate_devices()` calls it per device; `FxHost.shutdown()`
   awaits that before shutting the executor down, on every deactivation
   path (handover quiesce, release, rollback, process shutdown). Tracking
   the task on the instance (rather than assuming the teardown-path
   deactivate() call is the one that dispatches it) matters because a
   virtual's own `check_and_deactivate_devices()` and the vendored
   `LEDFX_SHUTDOWN` event listener (`Devices.__init__`'s `on_shutdown`,
   itself deferred via `call_soon_threadsafe`) can each independently call
   plain `deactivate()` on the same device during one teardown — whichever
   runs first dispatches and is tracked; `Device._teardown_dispatched`
   (reset by `activate()`) makes every later `deactivate()` call this
   cycle a no-op instead of re-dispatching (and re-scheduling a callback
   that could itself land after the executor is gone). `FxHost.shutdown()`
   also now fires `LedFxShutdownEvent` (which triggers that listener)
   AFTER its own device teardown pass, not before, so the listener's
   redundant call always lands on an already-guarded device. Every other
   `deactivate()` caller is unchanged (still synchronous, still
   fire-and-forget) — only the teardown path that was provably dropping
   the stop was touched. Not yet ported back to the fork source at
   `/home/javi/ledfx-src`.

10. `effects/__init__.py`: `Effect.start_param_transitions` fix (BEHAVIOUR
    CHANGE — spectra-room-fault-diagnosis/report.md, PR
    fm/spectra-room-fault-fix). Retargeting a param key's in-flight tween
    from a gradient value to a colour/numeric value (or vice versa) before
    it completes raised `KeyError: 'current'`: the numeric/color branches
    (line ~699/705) unconditionally read `prior["current"]`, but a
    gradient-kind `prior` stores its progress under `current_curve`/
    `target_curve` instead, never `"current"`. This dropped SPECTRA's
    flare-driven colour-set jump mid-application (`scene_response.py.
    _color_jump`, reached via `bridge.py`'s per-message handler, which only
    logs and moves on — the whole event was silently lost). Fix: reuse
    `prior["current"]` only when `prior.get("kind") != "gradient"`,
    mirroring the existing `prior.get("kind") == "gradient"` guard already
    present in the gradient branch just below. Not yet ported back to the
    fork source at `/home/javi/ledfx-src`.

11. `devices/hue.py`: new read-only `frozen` property (SpotFX-authored, not
    fork code) exposing the existing private `_frozen` flag —
    `spectra/services/ambient.py`'s per-group ambient reconcile (Hue
    entertainment-area selection, PR fm/spectra-hue-entertainment-areas)
    needs to tell an already-frozen device from one ambient never touched,
    to avoid calling `set_frozen(False)` (which reconnects the entertainment
    stream, `_trigger_reconnect()`) on a device that was never frozen in the
    first place. No behaviour change — a plain accessor.

12. `effects/blackhole.py`: the infall-mode (`reverse=False`) spawn location
    (BEHAVIOUR CHANGE, two rounds).

    Round 1 (PR fm/spectra-blackhole-hex-spawn, 2026-08-17): moved from a
    fixed `(0.90, 1.05)` to a fixed `SPAWN_ANNULUS_MIN/MAX = (0.70, 0.85)`,
    in the same normalized-r units as `radius_scale` (r=1 = the panel's own
    rectangular edge). The effect has no knowledge of which addressable
    cells are real light vs a gap-mapped dummy device — it spawns purely in
    (r, theta) space and lets fx/virtuals.py's segment routing decide per
    pixel. On a hex-lattice matrix virtual (his real `crystal-mapper`:
    72x37 addressable, only 976/2664 = 36.6% real —
    `storage/device_profiles/crystal-mapper.json`) real-pixel density is a
    flat 50% out to r<=0.85 and collapses to ~20% by r=1.0, 0% past r=1.2 —
    the old annulus spawned almost entirely in that near-zero-density corner
    band, so a fresh blob was invisible until it had fallen most of the way
    to the horizon.

    Round 2 (PR fm/spectra-blackhole-spawn-at-edge, 2026-08-18): the round-1
    fix maximized real-pixel hit rate, which is a different objective from
    what he actually asked for — his live report was that blobs now spawn
    "several pixels" inside the visible edge instead of arriving from it.
    The hex silhouette's distance from center genuinely depends on
    direction (~0.87 normalized-r at a flat edge's own midpoint-normal,
    ~1.13 at a corner vertex — see `.claude/skills/crystal-hex-grid/
    SKILL.md`), so no single scalar can sit "at the boundary" in more than a
    few directions. `SPAWN_ANNULUS_MIN/MAX` are retired; the infall branch
    now computes the boundary per spawn angle via `HEX_SPAWN_VERTS` (the
    silhouette's true vertices, measured off the same device profile) and
    `_hex_spawn_edge_radius(theta)` (a closed-form convex-polygon support
    function, checked against the boundary measured directly off the
    profile to within ±0.06 normalized-r), then adds a small outward margin
    (`SPAWN_EDGE_MARGIN_MIN/MAX = 0.02-0.12`). Real-pixel hit rate for this
    mechanism (~5%) is LOWER than round 1's (~50%) by design — a spawn just
    past the true boundary starts dark and lights up the instant it falls
    back across its own local edge on the next inbound step, which is the
    arriving-from-outside look he asked for.

    Both rounds leave `radius_scale`/`sx`/`sy` (the effect's overall
    panel-filling scale, and the fall/travel distance from spawn to
    horizon/center) untouched — only where blobs *start* moved, not how
    much of the panel the effect uses. Evidence:
    `scripts/check_blackhole_hex_spawn.py` (real-density-by-radius, the
    per-angle formula checked against the device profile, and all three
    historical mechanisms' hit rates); frame-level proof:
    `tests/test_blackhole_spawn_radius.py`. Not yet ported back to the fork
    source at `/home/javi/ledfx-src` — this whole mechanism is tuned
    specifically against `crystal-mapper`'s measured hex silhouette and has
    no meaning for a genuinely full-rectangle matrix virtual, which SpotFX
    doesn't have one of today; revisit if one is ever added.

13. `effects/__init__.py`: `hue_tween_fields()` achromatic-endpoint fix
    (BEHAVIOUR CHANGE — docs/SPECTRA_SPEC.md §83/§84, PR
    fm/spectra-achromatic-saturation-fix). The function's own docstring
    already stated its intent: for an achromatic (black/grey/white)
    endpoint, adopt the OTHER end's hue "so the blend fades saturation in
    place instead of sweeping through arbitrary red." It did adopt the
    other end's hue, but still ramped SATURATION from 0 to the target's own
    value (`sat(t) = t * target_sat`) — producing a dim-AND-desaturated
    (grey) midpoint the plain RGB path it replaced never produced (`mix_colors`
    scales an RGB vector, which leaves its saturation ratio unchanged). Fix:
    also adopt the other end's SATURATION for an achromatic endpoint (since
    NARROWED to a BLACK endpoint — see the 2026-12-07 paragraph below), the
    same way hue already is, so only VALUE ramps — verified byte-identical
    to the plain RGB path in both directions (fade in from black, fade out
    to black) on real pairs from his library. Colour-to-colour crossings
    (neither endpoint achromatic) are untouched by construction — same
    formula as before for that branch, proven bit-identical, including the
    separately-filed muddy cream→blue crossing
    (`data/spectra-grey-midpoint-transition/brief.md`), whose own dip lives
    in `mix_colors` (the plain RGB path), not this function. Evidence:
    `scripts/check_hue_blend_achromatic_desaturation.py`; tests:
    `tests/test_hue_tween_achromatic_saturation.py`.

    **2026-12-07, PR fm/frost-blue-lingers — that rule NARROWED to black,
    and `_interp` now finalises on its target** (docs/SPECTRA_SPEC.md §83's
    second fix; the Admiral: "it seems to keep some of the winter frost blue
    on the strips and string. Not on the matrix"). Adopting the other end's
    saturation is right for BLACK, where value goes to 0 and saturation
    cannot be seen, and WRONG for a LIT white or grey: with hue adopted,
    saturation adopted and value already 1.0 at both ends, the HSV delta for
    a chromatic -> white pair was ALL ZEROS, so the tween held its start
    colour for the whole fade and never arrived. Candy Cane's Strips entry
    has a white background, so after Winter Frost the strips and the holiday
    string kept Winter Frost's blue — at Candy Cane's full background
    brightness, brighter than Winter Frost ever showed. Two changes:
    `hue_tween_fields` adopts saturation for BLACK only, so a lit white or
    grey end keeps its own and the path is a desaturation in place with the
    hue held (blue -> pale blue -> white) — the same rule
    `fx/background_fade.py::path`, a SpotFX-authored module (#68), already
    applied to the live background fade, so the two now agree; and
    `Effect._interp` returns the TARGET on a colour tween's final frame
    rather than a sample of the path, mirroring the gradient path's own
    `self._config[key] = target_str`. Black endpoints, chromatic->chromatic
    crossings and gradient-string targets are unchanged by construction.
    Tests: `tests/test_colour_tween_lands_on_white.py` (effect-level, on the
    real render path via `tests/holiday_harness.py`) and the white/grey half
    of `tests/test_hue_tween_achromatic_saturation.py`. Diagnosis:
    `/home/javi/fleet-spotfx/data/frost-blue-lingers/report.md`. Not yet
    ported back to the fork source at `/home/javi/ledfx-src` (neither half
    of this deviation is).

14. `effects/blackhole.py`: `_phase_burst()`/`draw()` — the drop-payoff
    explosion (BEHAVIOUR CHANGE, PR fm/spectra-blackhole-explosion-twice-as-
    fast). His ask, verbatim: "the timing is good on black hole, but the
    speed of the explosion after the implosion needs to be 2 times faster."
    New constant `PHASE_BURST_SPEED_MULT = 2.0` doubles the outward velocity
    of ONLY the drop-payoff burst's own particles (tagged `p_is_burst`) in
    `draw()`'s `out_mask` branch, paired with `_phase_burst()` halving those
    same particles' `p_out` outward-flight duration — same reach, half the
    time, not a bigger burst. `_erupt_burst`'s cross-effect handoff
    eruptions share the `out_mask`/`p_out` mechanism but are never tagged
    `p_is_burst`, so they are untouched. The pinch (implosion) and the
    post-burst horizon ease-back (`DROP_RESET_S`) are both untouched, so the
    burst still fires on the exact same frame relative to the trigger as
    before — evidence: `scripts/check_blackhole_explosion_speed.py`, tests:
    `tests/test_blackhole_explosion_speed.py`. Not yet ported back to the
    fork source at `/home/javi/ledfx-src`.

15. `effects/fireworks.py` + `effects/fireworks1d.py`: flare-driven payoff
    burst (NEW MECHANISM, PR fm/fireworks-burst-flare). New `burst_rockets`
    config key (int, 0–12, default 0, ADVANCED) on both effects — SpotFX's
    `firework_burst` flare kind writes an instant "explode N payoff rockets
    NOW" count; the effect edge-detects it in `config_updated` exactly like
    the phase key (a stale persisted value never fires on a fresh
    instance), consumes it in the next draw, and self-resets the key to 0
    via the same sanctioned in-render `_apply_config(validate=False,
    fire_event=False)` path the drop's own phase auto-reset uses, so an
    identical later write edges again. The spawn itself is the drop
    payoff's OWN shape, factored into `_payoff_burst_at()` and called by
    both `_rocket_payoff()` (unchanged behaviour) and the new
    `_flare_burst()`: fireworks1d's two staggered pairs per origin
    (PAYOFF_SPEED + the 0.6x stagger, PAYOFF_LIFE, bright 1.0,
    ignore_cap); fireworks' one giant burst per origin (burst_size*2.5
    min 24 particles, PAYOFF_SPEED, PAYOFF_LIFE, bright 1.0, ignore_cap)
    at the payoff's own near-center origin spread. Purely additive — live
    particles, lull rockets, and the phase machinery are untouched, and
    the burst deliberately still lands during a lull, exactly as the drop
    payoff itself does. Tests: `tests/test_firework_burst.py`. Not in the
    fork source at `/home/javi/ledfx-src` (SpotFX-authored mechanism).

16. `effects/fireworks.py`: drop/lull rockets launch RADIALLY EQUIDISTANT
    (owner ask, 2026-08-21, PR fm/fireworks-rocket-angles). `_launch_rockets`
    used to draw each of the LULL_ROCKETS start angles independently
    (`rng.uniform(0, 2*pi, k)`), so the six rockets clumped; the new
    `_rocket_start_angles(k)` is the ONE angular plan — even `2*pi/k`
    spacing, the whole ring randomly rotated per launch, each rocket
    nudged by at most `LULL_ROCKET_WIGGLE_FRAC` (1/6 of the step, +/-10
    degrees at six rockets — small enough that the ring still reads as a
    ring and no two rockets can ever swap order). `end_r` (0.36–0.76 past
    centre), the +/-0.5 rad end-angle jitter and LULL_ROCKETS=6 are
    deliberately unchanged (he praised them). `fireworks1d` needs no change:
    its two rockets leave from the fixed strip ends, equidistant by
    construction. Tests: `tests/test_fireworks_rocket_angles.py`. Not in
    the fork source at `/home/javi/ledfx-src`.

17. `effects/fireworks.py` + `effects/fireworks1d.py`: the DROP TAIL
    (BEHAVIOUR CHANGE, PR fm/fireworks-drop-tail; #16 is the concurrent
    rocket-angles PR). His ask, verbatim: "On the fireworks drop there need
    to be fireworks spawning continuously after the first big burst." Two
    mechanisms, both effects identically: (a) new constants `DROP_TAIL_RATE`
    (8 launches/s) / `DROP_TAIL_S` (2.5 s) beside the other choreography
    constants — after `_rocket_payoff()` fires on the drop edge, `_drop_
    tail_step()` runs a shower of ORDINARY fireworks (ordinary size/speed/
    life, never the payoff's PAYOFF_* shape) at a rate easing linearly
    from DROP_TAIL_RATE to 0 over DROP_TAIL_S — the charge's own linear
    ramp, mirrored on the way out — on its OWN clock (`_tail_t`), because
    the drop phase still self-resets at the untouched `DROP_SETTLE_S`
    (0.9 s) and the tail must outlive it. It is a launch RATE, not a
    `_pspawn` multiplier: his real Fireworks V2 entries run `spawn_rate=0`
    (beat bursts only), where any spawn_rate multiplier — including the
    charge's CHARGE_SPAWN_X — is inert. Tail launches pass `ignore_cap`
    like the payoff. (b) particles spawned past the density cap (payoff,
    flare burst, tail, lull rockets) are flagged `p_nocap`/`f_nocap` (new
    SoA member, compacted with the rest, carried in the native handoff
    snapshot) and NO LONGER OCCUPY `max_blobs`: `_capacity()` /
    `_spawn_firework`'s room count them out, so the ordinary show keeps
    launching underneath the payoff's afterglow. Measured pre-fix on the
    real pipeline: the payoff's ignore_cap particles held the live count
    over max_blobs for PAYOFF_LIFE x burst_life (~2.6 s at his crystal's
    burst_life 1.9, ~1.5 s at defaults) and EVERY ordinary launch — his
    beat bursts — was swallowed for that long; the firework_burst flare
    (#15) did the same after each flare. That silence, then the ordinary
    show popping back, was the cliff. LULL_ROCKETS, end_r, PAYOFF_*, the
    flare's counts, and DROP_SETTLE_S are unchanged. Evidence:
    `scripts/check_fireworks_drop_tail.py` (incl. his real spawn_rate=0 /
    beat-burst config), tests: `tests/test_fireworks_drop_tail.py`. Not
    in the fork source at `/home/javi/ledfx-src`.

18. `effects/blackhole.py`: the reverse RELEASE fall-back (BEHAVIOUR
    CHANGE, PR fm/blackhole-drop-suite). His ask, verbatim: "I like how on
    reverse, the event horizon immediately ejects blobs, but when it
    reverses back to normal, currently the blobs immediately change
    direction. I want them to accelerate back to the black hole, but not
    immediately change direction. Just start falling back using the
    acceleration value we have... The current setting is too jerky."
    `reverse` is a spawn-side flag that ALSO picks the sign in draw()'s
    `new_r = r ± v·dt`, so the momentary flare's release flipped the whole
    outbound population's direction in one frame. New per-particle SoA
    members `p_turn`/`p_vr` (compacted and carried in the native handoff
    snapshot like every other member) plus `REVERSE_FALLBACK_TURN_S = 0.5`:
    on the reverse True→False EDGE (`_reverse_edge`, armed in
    `config_updated` exactly like the phase key — never on an ordinary
    config write) every live blob enters a turnaround carrying the exact
    outward speed it already had, decelerates at 2·v(r)/TURN_S — the
    effect's OWN speed curve, so the turn takes TURN_S regardless of
    base_speed, radius or the live audio boost — passes continuously
    through zero and MERGES into ordinary infall the instant its velocity
    equals the curve's own speed for its radius (no step at either seam:
    unlike `p_out`'s expiry, which stalls to zero and hands the particle
    full-speed infall on the next frame). The False→True eject is
    deliberately untouched and still instant — his liked half. Second,
    smaller change in the same mechanism: a horizon captive is now PINNED
    to the ring only while it is within `REVERSE_FALLBACK_RING_TOL` (0.02)
    of it, so a captive the outflow carried off the ring falls back under
    ordinary physics instead of being teleported onto the ring on the
    flip-back frame — inert in ordinary infall, where a pinned orbiter sits
    exactly at `rh`. That teleport is the defect PR #179 correctly
    diagnosed and fixed by RELEASING every captive on every reversed frame;
    #179 was reverted the same day (#181, no reason recorded) and is NOT
    relanded here — releasing also evicts blobs the flare never moved
    (restarting their hold clock and horizon colour blend) and makes them
    immortal, since the infall alive-test retires captives by their hold
    clock and never free-fallers. Nothing is released by this change.
    `blackhole1d.py` is deliberately NOT mirrored: it has no capture
    mechanism, and his Strips entry authors `reverse: true` as its own
    baseline, so the flare's absolute `reverse=True` write is a no-op
    there. Evidence: `scripts/check_blackhole_reverse_fallback.py`; tests:
    `tests/test_blackhole_reverse_fallback.py`. Not in the fork source at
    `/home/javi/ledfx-src`.

19. `effects/blackhole.py`: the BLOB RUSH (NEW MECHANISM, PR
    fm/blackhole-rush-and-charge-lull). His ask, verbatim: "add a new
    effect that runs as a shape flare that randomly chooses between the
    momentary reverse and this one. This one is called 'blob rush' and it
    just generates 12 blobs all at once spread out fairly evenly. Override
    any max blob counts for this generation if that's easy, or remove the
    ones in the event horizon." New `blob_rush` config key (int, 0-64,
    default 0, ADVANCED) — SpotFX's `blob_rush` flare kind writes an
    instant "spawn this many blobs NOW" count; the effect edge-detects it
    in `config_updated` exactly like the phase key and fireworks'
    `burst_rockets` (#15) — a stale persisted value never fires on a fresh
    instance — consumes it in the next draw, and self-resets the key to 0
    via the same sanctioned in-render `_apply_config(validate=False,
    fire_event=False)` path. `_blob_rush()` places the blobs at even
    `2*pi/k` angles, the whole ring randomly rotated per rush, each nudged
    by at most `BLOB_RUSH_WIGGLE_FRAC` (1/6, fireworks' own wiggle from
    #16) of one step; `_spawn()` grew `theta=`/`ignore_cap=` keyword
    arguments so the rush reuses the ordinary spawn's own colour/placement
    logic — arriving just past the true per-direction hex boundary in
    infall (#12) and from the horizon ring in reverse — while bypassing
    `max_blobs` via the existing `p_is_burst` no-cap tag. His first
    override option was taken and his second ("remove the ones in the
    event horizon") deliberately was NOT: nothing already on screen is
    touched. Purely additive: no carry, no release, no lead. Deliberately
    NOT mirrored to `blackhole1d` — it is a 1px ring view with no hex
    boundary to arrive from, and his ask named Black Hole's own event
    horizon and max blob counts. Evidence: `scripts/check_blob_rush.py`
    (his real Black Hole V2 scene, read-only, at his crystal's 72x37
    shape); tests: `tests/test_blob_rush.py`. Not in the fork source at
    `/home/javi/ledfx-src` (SpotFX-authored mechanism).

20. `effects/blackhole.py` + `effects/blackhole1d.py`: the CHARGE/LULL
    rework (BEHAVIOUR CHANGE, PR fm/blackhole-rush-and-charge-lull; the
    DROP is deliberately untouched by it). His ask, verbatim: "on the drop
    sequence, for charge: instead of the black hole expanding, accelerate
    the number of blobs forming (up to 12/second, but not all at once),
    ignore max counts, accelerate their fall speed, and increase the
    thickness of the event horizon slowly. Then, on the lull, continue the
    fast blob falling but expand the event horizon until it fills the hex
    (i think it currently expands too far) at half way through the duration
    of the lull. So half of the lull should be dark. Then the drop can stay
    the same as it is now."

    CHARGE: `_horizon_radius` now returns the plain audio baseline for the
    whole build — the quadratic swallow to `r_max` is gone, and with it the
    black disc that trailed it by `CHARGE_HALO_LEAD` (retired; `_disc_radius`
    is now always the horizon itself). What builds instead: `_phase_halo`'s
    ring half-thickness grows `CHARGE_HALO_W_MIN`→`_MAX` (0.05→0.34);
    `_phase_spawn_rate()` forces blobs into being at
    `CHARGE_SPAWN_RATE_MAX * p**CHARGE_SPAWN_CURVE` (12/s at p=1, quadratic
    so it accelerates in rather than stepping up) through a per-frame
    accumulator, additive to the ordinary spawn and past `max_blobs` via
    `_spawn(ignore_cap=True)`; `_phase_speed_mult()` scales infall speed
    1.0→`CHARGE_FALL_SPEED_MAX` (2.0) linearly in p.

    LULL: the horizon expands from the baseline to `HEX_FILL_RADIUS`
    (+`LULL_FILL_MARGIN`) at `LULL_FILL_PROGRESS` (0.5) and HOLDS, and the
    halo stops painting once filled, so every REAL cell of his hex panel is
    black for the second half. `HEX_FILL_RADIUS` is the measured hex
    silhouette's own furthest vertex (1.128, computed from
    `HEX_SPAWN_VERTS` — see deviation #12 and `.claude/skills/
    crystal-hex-grid/SKILL.md`), NOT `r_max` (1.49 on his crystal, the
    addressable RECTANGLE's corner): that difference is his "it currently
    expands too far" — past the hex every further pixel of growth covers
    dead cells. The forced formation and the fast fall CONTINUE through the
    lull's first half; `_phase_spawn_paused` now pauses spawning only after
    the fill, never from lull entry, and no longer has a charge clause at
    all.

    A SECOND PARTICLE FLAG: `p_nocap` (compacted and carried in the native
    handoff snapshot like every other member) is now what the density-cap
    arithmetic reads. `p_is_burst` keeps its narrower meaning — "a
    drop-payoff particle", which additionally drives
    `PHASE_BURST_SPEED_MULT` — so the charge/lull's forced blobs and the
    blob rush (#19) bypass the cap without being mistaken for payoff
    particles by anything that measures the explosion. Same split
    `fireworks` made for the same reason (#17).

    `blackhole1d` mirrors exactly the two halves that translate: the
    accelerating formation (its own `_phase_spawn_rate`/`_phase_speed_mult`
    and an `ignore_cap` on `_spawn`) and the half-way-dark lull ("fills the
    hex" becomes "covers the strip" — it is a 1px ring view with no hex
    silhouette of its own), with its charge halo thickening in place on the
    sample ring instead of sweeping the strip away. Its pre-existing lull
    phosphor dot is kept, and its drop is untouched. TIMING HONESTY: SpotFX
    ramps `phase_progress` over ~90% of the real gap and then hangs at 1.0
    (`scene_response._phase_ramp_ms`), so p=0.5 lands at ~45% of the lull's
    true wall-clock duration — the closest an effect can get without being
    told the duration. Evidence:
    `scripts/check_blackhole_charge_lull.py` (darkness measured over
    crystal-mapper's REAL cells, not the dummy rectangle); tests:
    `tests/test_blackhole_charge_lull.py`, with
    `scripts/check_drop_visible_onset.py` and
    `tests/test_blackhole_orphan_drop_none_crash.py` re-run green for the
    untouched drop. Not in the fork source at `/home/javi/ledfx-src`.

21. `effects/fish.py`: an ENTIRELY NEW, SpotFX-authored effect (PR
    fm/fish-effect-and-scene, his ask 2026-08-25). Not in the fork source at
    `/home/javi/ledfx-src` and not derived from any fork effect line by
    line: it is Orbits' visual language (SoA particles, enter/leave
    lifecycle, audio impulse plumbing, trail buffer, the twod projection,
    the phase-key state machine, the particle-handoff protocol) carrying
    completely different kinematics — per-fish position/velocity/heading, a
    rate-limited turn built from a real turn RADIUS, a flapping spine
    rendered as a chain of splats along the heading, and an expanding
    ripple wake composited straight to the output instead of through the
    trail buffer. Orbits itself is UNTOUCHED.

    Mutual avoidance (`avoid_strength`, added 2026-08-28, PR
    fm/fish-collision-avoidance — his own deferral un-parked: "add the
    collision") is STEERING ONLY, by construction: it contributes one more
    weighted term to the desired-heading vector sum and is then bounded by
    the same turn-rate clamp as every other steer, so neither fish law can
    be broken — no reverse on the spot, no turn tighter than the radius, and
    never a written position. Only neighbours inside the forward arc count
    and the answer is a lateral SWERVE, not a point-away vector (pointing
    away from a fish dead ahead asks for a 180 the clamp then spends a whole
    arc serving, while the crossing happens anyway — measured: the
    point-away form RAISED crossings and clamp saturation). The separation
    radius is DERIVED from body length (`AVOID_SEP_BODIES`), never a second
    knob. Off entirely while a school is formed, and rushing fish neither
    steer nor count as neighbours: the charge's school moves "almost
    identically" and the lull's rush is deliberately chaotic — authored
    choreography, not crowds to fix. `avoid_strength=0` is byte-identical to
    the pre-feature effect (asserted, not claimed). Default 0.45, tuned at
    HIS live state (jiggle 0.5, roam_scale 0.75) —
    `scripts/check_fish_avoidance.py` prints the sweep.

    Two one-line supporting edits, both purely additive: `effects/radial.py`
    adds `"fish"` to the src whitelist its `_adopt_handoff` gate uses (no
    existing source's behaviour changes), and `fx/device_model.py`'s
    `PHASE_EFFECTS` gains `"fish"` so charge/lull/drop reach it. SPECTRA's
    own `services/transition_phases.py` adds fish to `_PARTICLES`; the
    legacy twin (`services/transition_phases.py` at the repo root) is
    deliberately NOT changed, because fish exists only in this vendored
    pipeline and never in the LedFX service that registry describes.

    THE POPULATION CAP: the `p_nocap` tag (the same flag #17/#20 established
    for fireworks and blackhole) is granted at exactly two scripted moments
    — the charge's school and the lull's rush — and never survives them.
    `CAP` is sized so both plus a full drop explosion fit at once
    (`tests/test_fish.py::test_buffer_headroom_holds_school_rush_and_explosion_at_once`).
    THE LUNGE (`LUNGE_*`, 2026-08-28, same PR — his own live diagnosis):
    the ripple correctly scales off real speed and flap, but the beat speed
    boost decayed within tens of milliseconds, so a big ring rode a tiny
    travel. A spike at or above `LUNGE_SPIKE_MIN` now arms a per-fish
    envelope that HOLDS the boost near full for `LUNGE_HOLD_S` (0.6 s)
    before releasing on `LUNGE_FALL_S`. Motion side ONLY — the wake is
    untouched and self-heals once the travel widens. Magnitude keeps riding
    `speed_jump` x the existing spike signal, so the menu gains no knob, and
    below the threshold nothing arms and nothing decays: quiet swimming is
    byte-identical (asserted). Measured, 4 seeds, distance covered in the
    1 s after a strong beat under a real music envelope: 2.98 -> 5.55 body
    lengths (+86%); the hold is what does it (hold 0 s -> 4.82).
    `scripts/check_fish_lunge.py` prints the sweep.

    Evidence: `scripts/check_fish.py` (eight measured sections on the real
    pipeline), `scripts/check_fish_avoidance.py`,
    `scripts/check_fish_lunge.py`, `tests/test_fish.py`.

22. `effects/radial.py`: a QUIET BASE ROTATION FLOOR (NEW PARAM +
    BEHAVIOUR, PR fm/radial-base-rotation). His ask, verbatim: "i like the
    current reactivity speed of the radial effect in the star scene, but I
    want there to be some minimum absolute value for the base speed the
    pattern rotates at. The Speed parameter in the scene definition seems
    to be related to reactive speed (like the current settings). I want to
    be able to define the quiet base speed of rotation as well." His
    reading of `spin`/Speed is exactly right and already documented:
    `docs/spectra-star-motion-audio-idle.md` — the vendored effect's ONLY
    motion source is `audio_data_updated`'s `spin_total += impulse * spin`,
    where `spin = nonlinear_log(spin_cfg, 2)/10` is a SQUARED GAIN on the
    live captured lows power. A gain can never produce motion in silence at
    any value; an additive term is the only thing that can.

    New config key `base_rotation` (float, `[0.0, 2.0]`, default **0.0** —
    every existing scene, his STAR included, renders byte-identically until
    he sets it; `scripts/check_radial_base_rotation.py` §1 asserts the
    frames match). It is declared on the EFFECT, not on one scene's
    instance, so any radial entry can carry it. UNITS ARE DELIBERATELY
    UNLIKE `spin`: `base_rotation` is LINEAR and ABSOLUTE, in REVOLUTIONS
    PER SECOND (0.05 = one turn per 20s), where `spin` is squared and then
    multiplied by live audio. `config/effect_params.json`'s own note and
    help topic `radial-base-rotation` both say so in as many words.

    SEMANTICS ARE A FLOOR, NOT A SUM — firstmate's pick, named rather than
    silent: `effective rev/s = max(base_rotation, reactive rev/s)`, so a
    base never adds anything at a peak and the existing reactivity is
    preserved exactly wherever the music's own drive is faster. (The
    alternative, a SUM, would speed every peak up slightly; the knob's
    semantics make either a one-line change in `_base_rotation_step`.)

    WHERE IT ADVANCES is load-bearing: the base rides the RENDER clock
    (`draw` → `_base_rotation_step(dt)`, `dt = self.passed`), never the
    audio callback. Audio callbacks stop entirely when the capture pipeline
    stalls or the effect is unsubscribed — a base term living there would
    stall in exactly the quiet case it exists for. `audio_data_updated`
    additionally accumulates its own advance into `_reactive_advance`,
    which `_base_rotation_step` drains (unconditionally, so it can never
    carry a stale frame across a base=0 stretch) to know how much of this
    frame's revolutions the audio already paid for.

    INTERACTIONS PRESERVED: direction comes from the same sign ladder the
    charge phase already used — `sign(spin)` (which is what the
    `spin_sign`/Flip sign-control write sets), else `sign(twist)`, else
    clockwise — so the base always follows the current direction and never
    fights a reverse flare; `spin_total` still stays in `[0, 1)` (the `%
    1.0` is applied on the base write too, and Python's float modulo
    returns a positive result for a negative operand); the charge phase's
    own `CHARGE_SPIN_REV_S` boost is unchanged and additive on top (the
    floor is measured against the AUDIO drive only — a deliberate,
    documented scope, since the charge is a brief authored accelerator, not
    the quiet case); and the particle-handoff snapshot's `spin_sign` read
    is untouched.

    Evidence: `scripts/check_radial_base_rotation.py` (real `fx.headless`
    pipeline — byte-identical frames at base=0, the measured rate in
    silence, and the reactive rate at a peak proven identical with and
    without a base) and `tests/test_radial_base_rotation.py`. Not in the
    fork source at `/home/javi/ledfx-src` (SpotFX-authored mechanism).

23. `effects/fish.py`: a WORLD FRAME AND A CAMERA WINDOW (NEW PARAM +
    NEW MECHANISM, PR fm/fish-camera-window, 2026-08-28). Owner ask: make
    the school's charge and lull TRAVEL visible by moving the VIEW through
    a larger body of water, with the ripples anchored to the water so they
    scroll past and away — "the window has its own speed distinct from fish
    speed", and it "moves ONLY during charge and lull".

    Fish positions and ripple centres are now WORLD coordinates and the
    render subtracts a camera origin (`cam_px`/`cam_py`, world px): screen
    = world - cam. AT REST THE MAPPING IS THE IDENTITY, so every expression
    it touches reduces to the one it replaced. New config key
    `camera_follow` (float `[0, 1]`, default **0.8**); at **0** the window
    never leaves the origin and the effect is byte-identical to master —
    proven by loading master's own `fish.py` out of git as a second
    registered effect and comparing 1,170-frame sequences across four
    seeds through a full swim/charge/lull/drop/swim script
    (`scripts/check_fish_camera.py` §1, `tests/test_fish_camera.py`).

    WHAT IT REPLACES, precisely: the charge already held the school on
    screen by SUBTRACTING the school's own velocity from every swimming
    fish and pushing the same amount through the ripples — that is a window
    locked RIGIDLY to the shoal, so the shoal could not move within it and
    the water streamed at exactly the swim speed. `camera_follow` is the
    fraction of that travel handed back to the fish as real world travel;
    `1 - camera_follow` stays in the old clamp, which is why 0 is master.
    The window then follows with a LAG (`CAM_TAU`), an eased velocity
    (`CAM_VEL_TAU`) and a hard speed cap (`CAM_MAX_SPEED_X` x cruise), so
    it has its own speed rather than the fish's.

    THE LULL had no window motion at all before this — its wake sat dead
    still on screen. It moves now, and its own centre-pull is deliberately
    left WHOLE (it is what satisfies his "the lone fish stays in the centre
    of view" within 4px, pinned by
    `tests/test_fish.py::test_lull_leaves_one_centred_fish_then_a_rush`);
    relaxing it as `camera_follow` rises is a design fork, not taken here.

    THE WINDOW IS THE POND. Everything that names the visible water — the
    pond bound, the home ring, "inward", the lull's centre pull, where new
    fish and the drop's burst appear, and which fish is "nearest the
    centre" — is measured from the window, not from a fixed world point.
    Without that, the school would simply circle inside a stationary pond
    and there would be no travel to follow. All of it is the same
    expression at rest.

    BOUNDS, all measured not asserted (`scripts/check_fish_camera.py`
    §3/§4): one per-frame step cap covers the pursuit AND the leash, so
    nothing can teleport; the window follows only the fish it can currently
    SEE, which makes "the school is never lost" structural (the target is
    inside the panel by construction) — worst centroid offset over four
    seeds x two phases is 0.24-0.82 of the panel's own half-extent,
    BETTER-centred than master's own 0.75-0.85 over the same sweep; and a
    ripple far off-window is CULLED, never wrapped (only while
    `camera_follow > 0`, so the ring buffer's contents at 0 are master's
    exactly).

    The camera rides the particle-handoff native snapshot: the SoA holds
    WORLD positions, so a successor that reset the window to zero would
    inherit a shoal parked wherever the window had got to.

    Evidence: `scripts/check_fish_camera.py` (byte-identity against
    master's real module, what moves during each phase with
    `camera_follow=0` as the control, the step cap across seeds and both
    phase->roam transitions, and the sweep the 0.8 default was picked from)
    and `tests/test_fish_camera.py`. Not in the fork source at
    `/home/javi/ledfx-src` (SpotFX-authored mechanism).

24. `devices/__init__.py`: THE PER-DEVICE TIMING SEAM (NEW MECHANISM,
    SpotFX-authored — owner ask 2026-08-28, "different devices seem to have
    different network and physical latencies... add an ability to tune the
    per device settings so that they are timed equally"). `Device.
    update_pixels`'s two inline statements — `self.flush(frame)` and the
    `DeviceUpdateEvent` fire — move into `_emit_frame()`, and the call site
    becomes `self._flush_timed(frame)`. `_flush_timed` reads this device's
    delay from `fx/device_timing.py` (a new SpotFX-authored module, not
    fork code) on every frame; at 0 — the shipped default for every device
    — it calls `_emit_frame` directly, so the path is byte-identical to the
    fork's. Above 0 the frame is COPIED (the fork's `assemble_frame` can
    hand back `self._pixels` itself, which the next frame overwrites in
    place) into a per-device deque and released on the arrival of a later
    frame once its deadline has passed — no timer, no thread added to the
    write path; the release granularity is one frame interval. A CHANGED
    delay drains everything already held first, so held frames can never be
    reordered by an edit, and the deque is bounded
    (`MAX_BUFFERED_FRAMES`), releasing the oldest on overflow.

    This is the ONE application point for the whole feature: `update_pixels`
    is the only live-path caller of `self.flush()`, so every driver's own
    transport is covered by it — Hue's entertainment DTLS stream
    (`devices/hue.py`), WLED via its DDP/UDP subdevice (`devices/wled.py` ->
    `devices/ddp.py` / `devices/udp.py`), e131, ddp, udp, dummy.
    `E131Device.deactivate()`'s direct `self.flush()` of a blackout frame is
    deliberately NOT routed through the seam: a teardown blackout must land
    immediately on a device that is about to stop.

    `timing_offset_ms` is OFFSET family (negative = earlier) and RELATIVE
    only — the arithmetic subtracts the smallest authored offset, so the
    earliest device is delayed by exactly nothing and no combination of
    values can shift the room. Evidence:
    `tests/test_device_timing_landing.py` (two devices on the real
    pipeline, both light edges measured AT THE TRANSPORT, byte-identity
    negative control, and a test that proves the harness goes red when the
    seam is bypassed) and `tests/test_device_settings_store.py`. Not in the
    fork source at `/home/javi/ledfx-src`.

25. `virtuals.py`: THE PER-VIRTUAL GAIN MASK (NEW MECHANISM,
    SpotFX-authored — the owner's own correction to the room light-field
    slice, 2026-08-31: "A single device that spans the direction of the
    wave should be able to show the effect. the tv mapper is wrapped around
    a tv. It should be able to run a dimness wave vertically"). One
    multiply added to `Virtual.assemble_frame`, immediately after the two
    the fork already does (`max_brightness`, then `global_brightness`): a
    float array from `fx/virtual_gain_mask.py` (a new SpotFX-authored
    module, not fork code) multiplied into the frame, one value per effect
    pixel. That is the layer the device driver reads AND the layer the
    device preview taps (`VirtualUpdateEvent` carries the same assembled
    frame), so a per-pixel gain is visible in exactly the places the light
    is.

    With no masks installed — the shipped default for every installation —
    `mask_for()` short-circuits on an empty dict and the branch is not
    taken: byte-identical to the fork. A mask whose length does not match
    the frame is SKIPPED and counted, never resampled (a stretched gain is
    a wave at the wrong wavelength, which is worse than no wave). Like
    `fx/device_timing.py`, the module is dependency-free and PUSHED to:
    `fx/` may not import `spectra/`, so SPECTRA owns what the numbers mean
    (`spectra/services/room_effects.py` derives them from measured
    footprints) and fx never pulls.

    Evidence: `scripts/check_room_effect_mask.py` (a wave measured running
    ALONG one wrapped device on the real pipeline, with the no-mask
    byte-identity control, an all-ones-mask identity check, and the
    wrong-length skip) and `tests/test_light_field_granularity.py`. Not in
    the fork source at `/home/javi/ledfx-src`.

26. `effects/pixelRange.py`: THE RANGE LAMP (NEW EFFECT, SpotFX-authored) —
    white over a configured inclusive pixel range of a virtual's own effect
    buffer, black elsewhere. It exists for ONE job: the room light-field
    mapping run has to light one SEGMENT of a device on its own so a camera
    can see where that segment's light lands (`spectra/services/
    room_mapping.py`). REGISTRY-EXEMPT, the same discipline as the phase
    keys, `burst_rockets` and `blob_rush` (`fx/device_model.py`'s own
    notes): it is absent from `config/effect_params.json`, so it never
    reaches the Initial Set tab, a band patch, Sonic's parameter catalogue
    or a colour set's accept list — it rides only the dedicated mapping
    write. An inverted or out-of-bounds range lights NOTHING rather than
    guessing. Evidence:
    `scripts/check_light_field_granularity.py` section one, on the real
    render pipeline. Not in the fork source at `/home/javi/ledfx-src`.

27. `utils.py`: `WLED.set_brightness` FIXED and `WLED.get_brightness` ADDED
    (`set_brightness` DELETED 2026-10-12 — see #78; the read stays)
    — the fixture's MASTER (firmware) brightness, json/state's `bri`, which
    scales everything the fixture emits INCLUDING a realtime stream.
    THE LIVE FINDING THAT NEEDED IT (2026-08-31): his fixture sat at ~10%
    firmware brightness through a whole mapping run, so every footprint in
    the stored map came out ~10x dim — the map was measuring his dimmer, not
    his room, and nothing said so. A mapping run now reads this at plan time
    (warns before the room ever goes dark), takes it to full for the
    capture, and puts his own level back afterwards
    (`spectra/services/fixture_brightness.py`).
    Upstream's `set_brightness` had NO caller anywhere in the fork and was
    broken three ways — a double `max` that forced every input to 255 (so a
    "restore" would silently set full), a form-encoded body where the JSON
    API needs JSON, and a leading slash producing `http://ip//json/state`.
    Fixed in place rather than reimplemented in `spectra/`, because this is
    the device transport and a second WLED call living in spectra/ is the
    drift `release_realtime` (deviation above) already avoided. The reader
    is new: a run that turns a fixture up has to know what to put back.
    Evidence: `scripts/check_fixture_brightness.py`,
    `tests/test_fixture_brightness.py`.

28. `effects/pixelPattern.py`: THE PATTERN LAMP (NEW EFFECT, SpotFX-authored)
    — lights EXACTLY the effect pixels a bitmask names ('1' lit, '0' dark,
    one character per pixel, index-aligned to the virtual's own buffer),
    black everywhere else. It exists for ONE job: the commissioning
    ground-truth test (`spectra/services/commissioning.py`) addresses a
    whole composition in GRAY-CODE patterns, so ~22 captures identify every
    pixel's camera position at once instead of 736 one-at-a-time captures —
    and a gray-code pattern is not a contiguous run, so its sibling
    instrument `pixelRange.py` cannot express one.
    THE LAMP KNOWS NOTHING ABOUT THE CODE, deliberately: all the gray-code
    arithmetic lives in `spectra/services/gray_code.py`, which is pure and
    offline-provable, so the lamp and the decoder cannot drift apart into
    two different ideas of which pixel is which. REGISTRY-EXEMPT, the same
    discipline as `pixelRange` and the phase keys.
    ONE THING WORTH COPYING: it renders in `on_activate` as well as in
    `effect_loop`, so its FIRST assembled frame is already correct. A
    temporal effect's loop runs on its own thread, and a capture that
    photographs black while believing it photographed a pattern is exactly
    the failure a measuring instrument must not have. Evidence:
    `scripts/check_commissioning.py` section one, on the real render
    pipeline. Not in the fork source at `/home/javi/ledfx-src`.

29. `virtuals.py` + `facade.py`: A CONFIG LOAD MUST NEVER FAIL QUIETLY, AND A
    WRITE THAT DID NOT TAKE MUST NEVER REPORT SUCCESS. His `tv-mapper` came
    up dark after every SPECTRA restart, deterministically, with nothing
    above INFO to show for it (2026-09-01; see
    `tests/test_cold_load_effect_restore.py` for the full trace).

    THE CAUSE IS LOAD ORDER, not any effect's schema.
    `Virtuals.create_from_config` restored a stored effect through
    `set_effect()`, which unconditionally ran `self.active = True` — even
    for a virtual whose stored `active` is FALSE, which the loop then set
    back two statements later. On its own that round-trip is a no-op; on a
    DEVICE virtual it is not, because activating registers segments and
    `Device.add_segments_batch` deactivates every EXTERNAL virtual streaming
    to a device whose own device-virtual is activating. `tv-mapper` (config
    idx 14) is an external copy-mapped virtual over `tv-backlight` + both
    sconces; `sconce-kitchen-left` (idx 22) and `sconce-kitchen-right`
    (idx 27) are device virtuals stored `active: false` WITH a stored
    effect, so each flickered active for the length of one restore, evicted
    tv-mapper, and went back down. Nothing brought it back. His journal
    names it outright: `Device sconce-kitchen-left: Device virtual
    'sconce-kitchen-left' activating - deactivating external virtuals:
    {'tv-mapper'}`.

    HOW A LATENT ORDERING BUG BECAME LIVE, which is worth knowing before
    touching the mapping feature: a device virtual with NO stored `effect`
    key never enters the restore branch at all, so it never activated and
    never evicted anything. His three — `tv-backlight`,
    `sconce-kitchen-left`, `sconce-kitchen-right` — now each hold
    `singleColor` at `#000000`, brightness 0.0, background_brightness 0.0,
    which is `room_mapping.MAP_EFFECT_TYPE` + `BLACK` + that module's own
    dark-lamp config verbatim, and their stored `effects` history contains
    `pixelRange`/`pixelPattern`, the map and commissioning lamps that exist
    nowhere else. `room_mapping`'s `activate_for_capture` writes an effect
    and raises the active flag through `fx_seam`, i.e. the facade's
    `_effects_post` + `_virtual_put_active`, and BOTH `save_config()` — so a
    capture run persists a stored effect onto a device virtual that had
    none, arming the eviction on every cold start after it. Those values
    are genuine residue of his own runs, not corruption; the load path was
    what was wrong to act on them this way, so NOTHING in his config was
    rewritten. (Deleting the `effect` key from those three entries would
    also stop the eviction, and is strictly weaker: the next mapping run
    re-armed it.) The persisted ACTIVE flag was the half this fix could
    not reach — a run interrupted before its own deactivate left a
    device-virtual stored activatable, and this restore honours whatever is
    stored — and is closed by deviation #37 (the transient activation
    stores an explicit `active: false` first; `scripts/
    repair_copy_carrier_active_flags.py` is the one-time catch-up for a
    config already carrying that residue).

    THE FIX IS THE `activate=` KEYWORD on `set_effect` — the restore honours
    the stored `active` flag instead of round-tripping through activation.
    The end state of the virtual itself is byte-identical to before; only
    the transient, and its effect on its NEIGHBOURS, is gone. An absent
    `active` key still activates (every pre-`active`-key config relied on
    that).

    LOUDNESS, the more important half by the captain's own ruling: every
    restore refusal now goes through `Virtuals._record_restore_failure` —
    ERROR, naming the virtual, the STORED EFFECT TYPE and the real
    exception/validation reason — and `_audit_restored_effects` READS THE
    END STATE BACK after the whole config is loaded, so a restore that
    succeeded on its own turn and was undone later by a virtual further
    down the config is named too. That audit is the catch-all: it does not
    need to know HOW a virtual was stopped. `Virtuals.restore_failures`
    carries the reason to SPECTRA's liveness surface
    (`spectra/services/live_host.activation_gaps`), which used to guess
    "effect restore failed silently at config load" — a guess that was
    wrong about this very defect.

    THE LYING REPAIR, and it is the reason `facade.py` is in this entry: an
    evicted virtual still HOLDS its effect object, it just runs no render
    thread. A same-type effects PUT therefore took `_effects_put`'s
    `use_tween` / in-place `update_config` branch, which never touches
    `virtual.active`, and returned success — the executor log filled with
    glide writes, the operator watched the repair "work", the fixture stayed
    dark. A TYPE-SWITCH write took the `set_effect()` branch instead, which
    activates, which is why only a type switch ever appeared to fix it; that
    asymmetry was the bug's own best clue. `_verify_effect_took` now READS
    THE LIVE INSTANCE BACK on every effects PUT (an effect object exists, is
    not a DummyEffect, is the written type, and the virtual is actually
    active), attempts ONE honest repair if the virtual is not active —
    exactly what the branch one `elif` over already did unconditionally —
    and reports 500 by name if it still did not take. A returning write call
    is never evidence.

    Evidence: `tests/test_cold_load_effect_restore.py` (cold start in a
    FRESH INTERPRETER — config load order is not something a warm pytest
    process can speak to honestly; 5 of its 7 tests proven RED against the
    unfixed code, including the lying repair coming out as literal
    `200/success` with the virtual still dark), plus
    `scripts/check_cold_load_effect_restore.py`, which cold-loads HIS OWN
    `fx-live/config.json` read-only with every device swapped for a dummy of
    the same pixel count: unfixed, exactly one virtual comes up dark and it
    is `tv-mapper`; fixed, all five declared-active virtuals drive.

30. `utils.py`: `WLED.set_power_state` FIXED and `WLED.get_power_state`
    FIXED — the same class of dead-and-broken as #27, found for the same
    reason: the night-run seam became their first caller.

    `grep` finds no caller of either in the fork, and both were broken:

      * `get_power_state` did `await self.get_state()["on"]` — subscripting
        the COROUTINE, so the first call raises TypeError. It now awaits,
        then reads `on`.
      * `set_power_state` carried BOTH of `set_brightness`'s transport bugs
        (#27): `data=power` form-encodes the body where WLED's JSON API
        needs a JSON one, and the endpoint's leading slash builds
        `http://ip//json/state`.

    Fixed here, not reimplemented in `spectra/`, for #27's own reason: this
    is the device transport and a second copy of a WLED call living in
    `spectra/` is exactly the drift `release_realtime` avoided.

    WHY THEY MATTER NOW: `spectra/services/night_power.py` turns a fixture
    on for an overnight capture and has to put HIS power state back — which
    means reading it first. A `get_power_state` that raises would have made
    every fixture read "unreadable" and a `set_power_state` that silently
    did nothing would have left his room dark for a run that then measured
    nothing, twice a night, with a plausible-looking record. Evidence:
    `tests/test_night_power.py`, which drives both against a fake WLED
    endpoint and asserts the request shape (JSON body, no double slash).

31. `effects/dancer.py`: THE FLAME GATE'S TOP OF RANGE NOW MEANS NEVER, and
    `burst_size` REACHES ZERO — the owner asked to turn the dancers' flames
    off, set both knobs to what reads as "off", and the room kept burning.

      * `burst_threshold = 1.0` fired. The gate was
        `over = self.impulse >= thr`, and `self.impulse` is an ExpFilter
        over a melbank power `audio.py` already clips to EXACTLY 1.0
        (`get_freq_power` -> the `np.minimum(freq_power_raw, 1)` in
        `_update_freq_power`). So a sustained loud passage drives the filter
        to exactly 1.0 within ~9 audio frames (~150 ms at 60 Hz) and the
        `>=` opens. NOT an overshoot past 1.0 — a SATURATION meeting a `>=`,
        which is why a clamp alone would have fixed nothing. The gate is now
        a clamped signal (defence in depth, a no-op against today's upstream
        clip, and the same `min(self.impulse, 1.0)` every other reader in
        the file already applies) plus an explicit `thr < 1.0`. It is
        deliberately NOT a switch to a strict `sig > thr`: `>` would also
        change the exact-equality case at every OTHER threshold, and a
        saturating signal reaches exact equality routinely, so his live 0.7
        could not then be claimed bit-identical. As written it is provably
        identical to the old line for every threshold below the top of the
        range, for every signal value — asserted frame-by-frame, not
        claimed.
      * `burst_size` could not reach 0 (schema `Range(min=3)`, mirrored in
        `config/effect_params.json`, the documented defined-twice trap), and
        at 0 it would still have drawn: a burst seeds its spray
        `"acc": 1.0` ("first puff now"), so `acc += rate * dt` with a rate
        of `count / dur == 0` leaves acc at 1.0, `int(1.0)` is 1, and one
        particle is emitted per spray per burst — the appears-to-succeed
        family, a zero that draws. Both emitters (`dancer_flames.emit` /
        `emit_points`) were already honest about a count of 0; only the
        spray seeding was not. `_flame_emission` now returns on a count of
        0, after driving any existing sprays so raising the size back
        mid-song resumes cleanly.

    WHY BOTH KNOBS. Four flame sources exist and the threshold gates only
    two: beat BURSTS and the EMBER trickle. The FLOURISH payoff burst
    (`_flourish_j`) and the six STUNT/impact moments (`_impact_flames`) are
    ungated — so the threshold alone can never silence the flames, however
    it is set. The ember trickle is the mirror: `embers` is a time
    accumulator `burst_size` never scales, so only the threshold silences
    it. Neither knob alone is "off"; together they are, and both proofs are
    in the suite.

    NO FLAME CODE WAS REMOVED OR STUBBED, and every value is restorable:
    `burst_threshold` 1.0 -> 0.7 and `burst_size` 0 -> 30 restores the
    flames exactly as they were.

    Evidence: `tests/test_dancer_flames_off.py` and its measured twin
    `scripts/check_dancer_flames_off.py` — the loudest possible signal
    firing nothing at 1.0, proven RED against the PINNED pre-change module
    loaded out of git beside the current one; 1,020 rendered frames
    byte-identical to that baseline at 0.7; the zero path proven at the
    emitter and RED against the baseline's spray leak.

32. `virtuals.py` + `host.py`: A BLACKOUT LOAD — every virtual comes up
    driving BLACK instead of restoring its stored effect.
    `Virtuals.create_from_config(..., blackout=True)`, reached through
    `FxHost.start(blackout=True)`, and it has exactly ONE caller: the
    SELF-TAKING NIGHT's quiet take (`spectra/services/night_take.py`).

    WHY IT IS NOT A CONFIG EDIT. The stored `virtual_cfg` is left exactly as
    it was read and only the EFFECT INSTANCE is substituted, so nothing
    persists: a `save_config()` firing later during the night (a capture
    run's own effects PUT does exactly that) still writes his stored effect
    for every virtual this load blacked out and never touched. Blacking the
    config out instead would come up dark tonight AND on every ordinary
    take-back afterwards.

    WHY NOT THE EXISTING `pause_all`. Pausing suppresses the FLUSH, so no
    frame is written at all — the fixture holds whatever it was last sent
    rather than being driven to black, and the per-virtual VIRTUAL_UPDATE
    freshness the S3 activation gate verifies against goes silent. "Held
    black" and "never written to" are different states and only one of them
    is provable at the light.

    Everything else about the load is unchanged, deliberately: the same
    segments, the same `activate=stored_active` semantics (deviation #29's
    ordering fix is untouched), the same render thread, the same restore
    audit. The substitution is reported on `Virtuals.blacked_out` — a load
    that silently blacked nothing out is worth being able to read.

    The write is the SAME shape `spectra/services/room_mapping.py` uses for
    its own dark step (`singleColor` #000000 at brightness 0), so "the room
    is dark" means one thing in this codebase rather than two.

    Evidence: `tests/test_quiet_take_dark.py` — every frame reaching a
    device's transport recorded across a real `fx.headless` load of a config
    whose stored effects are white at full brightness. The quiet load emits
    ZERO non-black frames; the ORDINARY load of the same config emits 94 at
    full value, which is the control that proves the rig can see the defect
    at all. Verified RED against a build with the substitution removed.

33. `devices/wled.py` + `device_identity.py` (NEW MODULE, SpotFX-authored):
    A WLED IS FOUND BY WHAT IT IS, NOT BY WHERE IT WAS.

    THE DEFECT, twice in one evening on 2026-09-04: every WLED is pinned by
    `ip_address` and nothing else, so when his kitchen sconce took a new
    DHCP lease the room could not tell a RELOCATED device from a DEAD one —
    the probe reported it dark, the take-back reported "Failed to connect",
    and both were true statements about an address that no longer meant
    anything. `utils.py::resolve_destination` cannot catch it: handed a
    literal IP it returns that IP verbatim, contacting nothing, so a stale
    pin still "resolves" perfectly and fails one layer later.

    `fx/device_identity.py` is the whole mechanism and the binding
    statement — the identity is the MAC (reported on every `json/info`,
    survives a lease/reboot/rename, and WLED's own default mDNS name is
    DERIVED from it, so one identity rather than two that can disagree),
    and the ladder is pinned -> mDNS -> a reachable sibling's `json/nodes`
    -> a bounded /24 sweep, with EVERY rung confirmed by reading the MAC
    back. A name that resolves is never trusted on its own: avahi caches,
    and a cached answer pointing at the wrong host is exactly the
    confident-wrong-answer this exists to end. It holds no sockets — I/O is
    injected — so every path is proven against loopback HTTP.

    `wled.py` gains: an optional `hardware_id` on `CONFIG_SCHEMA`;
    `learn_identity()` (stamped off the `json/info` that
    `async_initialize` already reads, the same way `name`/`pixel_count`/
    `rgbw_led` already are — LAZY, nothing rewrites his config);
    `reconcile_address()`/`adopt_address()` (the device config, the resolved
    destination, the JSON client AND the streaming subdevice all move, or
    frames keep going to the old address forever); and `_contact()`, which
    retries `get_config` at the reconciled address.
    `discover_peer_addresses()` and the two blocking probes (`read_info`,
    `read_node_addresses`) are the transport, run in an executor because
    `WLED._wled_request` is an `async def` calling `requests` directly and
    would park the render loop for its whole timeout.

    BACKWARD COMPATIBLE BY CONSTRUCTION: no `hardware_id` means no lookup,
    and the original error is re-raised verbatim rather than replaced — a
    genuinely-off fixture must not start reporting something different. A
    device whose pin is still right is confirmed as `via="pinned"` and
    changed in no way.

    SPECTRA's half is `spectra/services/device_relocation.py` (persistence,
    the sweep cooldown, and the recovery placement) and the seeder is
    `scripts/seed_wled_hardware_ids.py`. Evidence:
    `tests/test_device_identity.py`, `tests/test_device_relocation.py`,
    `scripts/check_device_relocation.py` (his own failure reproduced
    against real HTTP servers, then fixed with one field added).

34. `utils.py`: THE BRIGHTNESS PAIR RUNS AT A BUDGET THAT BINDS, not the
    transport's blanket 0.5s.

    THE DEFECT, live 2026-09-06 on the sconce commissioning: a run took
    `tv-backlight` (.236) to full for the capture and could NOT put the
    operator's 84% back — "could NOT be put back to 84% (ValueError) — set
    it on the fixture itself" — leaving it at 255 until it was restored by
    hand. The `(ValueError)` is `_wled_request`'s own wording for a
    `requests` timeout, and the restore had exactly ONE shot at it: at the
    END of a run that had just spent ~35s pouring its capture stream into a
    controller that saturates under precisely that (.236 is the fixture
    `spectra/services/dark_fixture_watch.py` was built for). The RAISE
    succeeded because it lands before the stream has been hammering.

    `WLED_BRIGHTNESS_TIMEOUT_S` (3.0, matching `dark_fixture_watch.
    HTTP_TIMEOUT_S`) is now the DEFAULT `timeout` of `set_brightness` and
    `get_brightness`, handed to `_wled_request` explicitly — the
    live_host lesson that an outer bound never decides reachability because
    the transport's default fires first. 0.5s is a discovery-shaped budget;
    a brightness call is a CONTROL write that has to land on a busy
    controller, and no caller in this fork wants it to fail fast. It is a
    default, not a forced value, and every OTHER WLED call keeps 0.5s
    exactly as before, so no existing behaviour moved.

    `get_brightness` also stops going through `get_state()` (which cannot
    carry a budget) and reads `json/state` directly. That matters twice:
    it is the READ-BACK that confirms a restore landed, over the same busy
    controller that just refused the write — and at 0.5s a saturated
    fixture ALSO read as `unreadable` at plan time, which
    `fixture_brightness.owned` correctly leaves completely alone, so the
    run would then measure his dim level with nothing but a "we could not
    ask" note.

    The retry/confirm POLICY is deliberately NOT here: fx/ owns the
    transport, spectra/ owns what to do when a fixture will not take a
    write (`spectra/services/fixture_brightness.py`, whose docstring is the
    binding statement). RETIRED 2026-10-12 along with `set_brightness`
    itself (#78) — a WLED's master brightness is Home Assistant's, so there
    is no longer a write to restore. The timeout this entry gave
    `set_brightness`/`get_brightness` still binds `get_brightness` (read
    only) and `house_fixtures`' power writes. Evidence:
    `tests/test_fixture_brightness.py`, `scripts/check_fixture_brightness.py`.

Everything else is byte-identical to the fork at 149f4470 modulo the import
rewrite and the deviations above. When updating vendored files, re-diff
against that commit.

35. `devices/__init__.py`: A DEVICE REMEMBERS WHETHER ANYTHING EVER STREAMED
    TO IT (NEW STATE, SpotFX-authored) — `Device._ever_activated`, set in
    `Device.activate()`, read through the new `ever_activated` property.
    Sticky, never cleared, and per object: device objects are built fresh by
    every `FxHost`, so it is session-scoped by construction.

    THE QUESTION IT ANSWERS, and `is_active()` cannot: "may this fixture be
    holding a frame of ours right now?" `is_active()` is about the present
    instant, and a fixture activated and later stood down — a capture run's
    substitute put back to sleep, a virtual deactivated mid-run — is no
    longer active and IS still holding whatever we last streamed at it.

    ITS ONE CALLER is `spectra/services/release_fade.py`, whose whole
    argument for powering a Hue bulb off is that the bulb holds SPECTRA's
    last streamed frame. A device that was never activated was never
    streamed to, holds nothing of ours, and switching it off is this app
    changing a light it never drove — the 2026-09-07 incident ("you turned
    off the bathroom light... be more selective about which lights you turn
    off").

    It is set BEFORE any driver's transport work, deliberately: an
    activation that started and then failed its handshake still counts as
    "we touched it", which is the fail-safe direction for that caller.
    Nothing else in the fork reads it and no behaviour changed.

36. `virtuals.py` + `host.py`: A SCOPED LOAD — a take may bring up only some
    of the config's virtuals (NEW PARAMETER, SpotFX-authored).
    `Virtuals.create_from_config(..., only_active=<set of virtual ids>)` and
    `FxHost.start(..., only_active=...)`. `None` — every caller but one — is
    byte-identical to before.

    Given a set, every virtual NOT in it is loaded exactly as a virtual
    whose stored `active` is false already loads: segments restored, stored
    effect instantiated, `set_effect(activate=False)`, no render thread. The
    consequence is the point: a device is activated ONLY by a virtual with
    segments on it activating (`Virtual.activate_segments`), so holding a
    virtual back is how a take reaches one fixture and PROVABLY not another.

    IT IS A LOAD-TIME DECISION, NOT A CONFIG EDIT — the same discipline as
    deviation #32's blackout. `virtual_cfg` is untouched, nothing persists,
    and a held-back virtual is resumed at any time by the ordinary
    `set_virtual_active(vid, True)` the capture path already uses to put a
    displaced carrier back (`reactivate`; its SUBSTITUTES go up with
    `persist=False`, deviation #37).

    Two bookkeeping details ride with it, both so that a scoped take is a
    READ rather than an inference: `Virtuals.held_back` names the virtuals
    the scope declined to activate (`blacked_out` deliberately does NOT
    include them — "came up black" and "did not come up" are different
    facts), and `_audit_restored_effects` skips them, since deviation #29's
    whole point is to SHOUT about a stored effect that is not driving and a
    scoped take's held-back virtuals are not driving on purpose.

    Its one caller is `spectra/services/take_scope.py` via
    `live_host.activate(scope=...)`, which is the binding statement for how
    the scope is chosen. Evidence: `tests/test_scoped_take_release.py`
    (the whole night measured at the emitted light and at the bridge, with
    the unscoped night as its red control), `tests/test_take_scope.py`.

37. `facade.py`: A TRANSIENT ACTIVATION IS STORED INACTIVE — the `persist`
    flag on `PUT /api/virtuals/{id}` (`_virtual_put_active`, SpotFX-authored).
    The body may carry `"persist": false` alongside `"active"`; it defaults
    True, so every SpotFX/LedFX caller is byte-identical to before.
    `persist=True` stores the LIVE active state (`virtual_cfg["active"] =
    virtual.active`, then `save_config`). `persist=False` raises/lowers the
    virtual's `active` flag LIVE exactly the same way but STORES it inactive
    — `virtual_cfg["active"] = False` and `save_config` — regardless of what
    the live flag became. The response carries both truths: `active` (live)
    and `stored_active` (what the config file now holds).

    WHY IT IS AN EXPLICIT FALSE AND NOT A SKIPPED WRITE. The config loader
    (`fx/virtuals.py create_from_config`) restores a stored effect with
    `activate=bool(virtual_cfg.get("active", True))` — an ABSENT `active`
    key beside a stored effect brings the virtual up. Every device-virtual
    the device layer creates omits the key. So a first-ever transient
    activation that merely withheld the flag write would leave the
    substitute's persisted black lamp beside no key, and the next load would
    activate it anyway.

    WHY IT EXISTS, and why the stored flag was the whole bug. A capture run
    (`spectra/services/room_mapping.py` production_deps `activate`) and a
    room effect (`spectra/services/room_effects.py` production_deps
    `activate`) each bring a copy-target device-virtual up only for their own
    duration and put it back afterwards. Persisting that transient
    `active: true` meant a run interrupted in its own window — a process
    kill, a restart, a hard abort between activate and its own deactivate —
    left the device-virtual stored active. On the NEXT config load it
    activates and evicts the copy-mapped carrier standing in front of it
    (deviation #29's eviction), so the room comes up with the carrier dark
    and a Living Room take rolls back to `released` (2026-09-08, his failing
    offset test). With `persist=False` the crash-window state on disk is
    safe: the substitute is stored `active: false` throughout, whatever its
    history, and the carrier survives every load.

    AND THE ORDER INSIDE ONE ACTIVATION IS PART OF THE GUARANTEE. The
    effects POST (`_effects_post`) persists the lamp with its own
    `save_config` before the flag PUT ever runs, so on a strip with no
    stored key a kill between the two would still leave effect-beside-no-key
    on disk. Both transient activations therefore run through ONE helper,
    `spectra/services/room_mapping.py::transient_activate`, which writes an
    explicit `active: false` FIRST (`set_virtual_active(vid, False)`,
    default persist — a live no-op on an idle strip), THEN sets the lamp,
    THEN raises the flag with `persist=False`: no snapshot the facade
    writes during an activation holds an effect the loader would bring up. Proven by
    capturing every `save_config` snapshot inside one `activate()` and
    holding the loader's own rule against each, with the pre-reorder
    sequence as the red control.

    The substitute's stored EFFECT is still persisted (the black lamp — a
    prior, harmless deviation: a device-virtual with a stored effect and an
    explicit `active: false` is attached, not activated, at load, so it
    evicts nothing). `persist=False` is meaningful only on the facade path;
    the external-LedFX HTTP PUT takes just `active`
    (`spectra/services/fx_seam.set_virtual_active`), which is the only
    transport a sub-device capture or a masked room effect ever uses. Its
    callers are the two transient activations above; each `deactivate`
    (substitute back to sleep) and the displaced-carrier `reactivate` keep
    the default persist=True, since those ARE the settled end-state.
    Evidence: `tests/test_capture_active_flag_not_persisted.py` (the
    crash-window persisted state, with and without a pre-existing `active`
    key, for both the capture and the room-effect door; the take after both
    a clean and an interrupted run; the pre-fix persisting activation and
    the effect-beside-no-key residue as its red controls),
    `tests/test_repair_copy_carrier_active_flags.py` +
    `scripts/repair_copy_carrier_active_flags.py` (the one-time catch-up for
    a config that already carries either residue shape).

38. `effects/blackhole.py`: THE CHARGE IS CALIBRATED TO A MEASURED
    VISIBLE-BLOB TARGET (TUNING CHANGE on top of deviation #20, PR
    fm/black-hole-charge-more-pronounced-steady; the DROP and the STRIP are
    both untouched). His ask, verbatim: "the black hole charge should be
    more pronounced. there should be a steady increase in particles
    following. it should be about 80 percent as bright in terms of blob
    count not in the event horizon (visible blobs) as the drop by the end
    of the charge. then, that rate continues as the lull reaches the point
    where the event horizon has fully taken the screen. then the drop is as
    before"

    `CHARGE_SPAWN_RATE_MAX` 12.0 → 45.0 and `CHARGE_SPAWN_CURVE` 2.0 → 1.2.
    Nothing else moved: the mechanism, the accumulator, the `ignore_cap`
    tag, the fall-speed ramp, the halo, the lull's own fill and hold, and
    every drop constant are #20's and are unchanged.

    THESE TWO NUMBERS ARE NOT FREE PARAMETERS. They are whatever lands the
    MEASURED count of visible blobs on his target, and the quantity is
    defined once: a live particle NOT captured by the horizon (`p_cap < 0`
    — his own "not in the event horizon"; a captive is pinned on the ring
    and blending to the horizon colour) and inside the panel's own light
    field (`r <= HEX_FILL_RADIUS`; past that bound his crystal has no real
    cells, so a particle there is not on screen). It is a COUNT, never a
    luminance — he said "in terms of blob count" twice. Spawn rate
    integrated over time is a DIFFERENT quantity: blobs are captured and
    retire, so the live population is Little's law — count ≈ rate × how
    long a blob stays visible — and the charge's own accelerating fall
    speed keeps shortening that time. Hence the rate had to rise far past
    the 12/s #20 records before the COUNT moved at all.

    THE DENOMINATOR IS THE DROP'S OWN PAYOFF, `PHASE_BURST_N` (48),
    measured at exactly 48 visible payoff blobs in every condition tested.
    It is deliberately NOT the drop's TOTAL visible peak: entering "drop"
    releases every captive (`_phase_step` sets `p_cap = -1` on the whole
    population), so that total is the 48-blob payoff PLUS everything the
    charge and lull just fed the horizon — measured at 81–118 before this
    change and 148–199 after, with the ratio pinned near 0.2 throughout. An
    80% target anchored on it is a divergent fixed point, not a target. The
    knock-on is real and is reported rather than hidden: a more pronounced
    charge hands the drop a bigger population to release, which is what
    "more pronounced" costs; whether the payoff should scale with it is his
    call and nothing here assumes it should.

    MEASURED, across his real `spawn_rate` binding (trigger_intensity →
    0.5–2.0, plus a loud-music proxy) and 2/4/8 s charges: charge-end
    30–43 visible blobs, ratio 0.62–0.90, mean 0.81 (rendered runs with a
    live rng, so they move a blob or two between runs — the spec asserts a
    band around the mean, never a figure). The build is monotone
    at every sampled point and its increments are even (a 4 s charge at his
    fallback steps 2 → 4 → 13 → 22 → 30 → 41), which is the "steady
    increase" half; at 12.0/2.0 the same measurement read
    `[15, 14, 14, 14, 15, 19]`, increments `[-1, 0, 0, 1, 4]` — a charge
    that delivered 4 of its 19 blobs in the last fifth and was otherwise
    flat. `CURVE` below 2.0 is what moves the build off the back of the
    charge; it is still above 1.0, so the rate still accelerates from ~0
    and never steps up ("not all at once", #20's own point). The low end of
    the ratio band is the SHORT charge and is inherent: a blob stays
    visible for about a second, so a 2 s charge only has time to build a
    population for its second half.

    THE LULL CLAUSE IS UNCHANGED AND VERIFIED, not rebuilt.
    `_phase_spawn_rate` already carried the charge's final rate across the
    phase seam and stopped at `LULL_FILL_PROGRESS`, which IS his "the point
    where the event horizon has fully taken the screen" (`_horizon_radius`
    reaches `HEX_FILL_RADIUS` there — measured 1.178 against the hex
    bound 1.128). Measured: 39/s at the charge's tail → 44/s through the
    lull's first half → 0 blobs formed after the fill. What the lull CANNOT
    do, stated rather than claimed away: keep the visible COUNT climbing. A
    free blob lives from the hex boundary down to the horizon, and the
    lull's expansion collapses that distance to zero, so the count reaches
    0 at the fill however hard the rate is driven (measured 37 → 27 → 14 →
    6 → 0). The RATE continuing — the horizon still swallowing blobs at the
    charge's full rate right up to the moment it closes — is the part that
    is real, and it is the rate that is asserted.

    SCOPED TO THE 2D MATRIX EFFECT. `effects/blackhole1d.py` keeps its own
    12.0/2.0: the strip has no event horizon and no capture at all (its
    blobs fall to the centre and die — there is no `p_cap`), so "blob count
    not in the event horizon" has no referent there, its visible population
    is whatever is crossing a 1 px sample ring rather than a field, its own
    drop payoff is separately scaled (`PHASE_BURST_N` = 12), and 45
    blobs/second on a 7–17 pixel strip is mush rather than a build.

    Evidence: `scripts/check_blackhole_charge_target.py` (the whole
    condition sweep, the denominator with its discrepancy spelled out, the
    steadiness, the lull seam, and a BEFORE/AFTER driving the same drop
    under 12.0/2.0 and under 45.0/1.2 — the payoff's blob count and the
    horizon's post-burst ease-back identical frame for frame) and
    `tests/test_blackhole_charge_target.py` (the same claims as
    assertions; the two calibration claims verified RED against the
    previous constants set back in the module source). #20's own spec
    `scripts/check_blackhole_charge_lull.py` still passes: two assertions
    there had hardcoded the 12/s scale and now read the constants instead —
    the per-frame accumulator bound is `CHARGE_SPAWN_RATE_MAX × DT_MAX`,
    and its §8 strip check was comparing the STRIP's measured rate against
    the 2D module's ceiling, a cross-module mistake this change exposed.

39. `effects/fish.py` (SpotFX-authored, #21): A FISH NEVER FADES OUT — IT
    DISPERSES, and the SWIM BURST level (PR
    fm/spotfx-fish-disperse-and-speed-flare; his card
    fish-effect-disperse-off-screen-instead--wyxr). A new swim mode, 4
    DISPERSING, replaces every brightness fade a fish had (`LEAVE_FADE_S`
    is gone; mode 2 now serves the drop's ejecta only): full brightness, a
    per-fish deadline (`p_dl`) its speed is derived from, retired only once
    the whole body is off the panel. The lull's first third becomes a swirl
    and a rank-ordered leak (the thirds themselves are unchanged). An
    outgoing crossfade into an effect with no blobs of its own scatters
    every fish inside `TRANSITION_EXIT_BY` of it, with the bodies
    compensated for an additive blend (as far as the virtual's clip at 255
    allows) and clipped hue-preserving, so a saturated colour keeps its hue; an incoming effect in `TRANSITION_ADOPTERS` (blackhole, orbits,
    fireworks, squiggles, eye, dancer, fish) takes the fish as its own
    particles and the shoal is left as before, and radial keeps its
    collapse. New config key `swim_burst` (bool, default False, registry
    toggle) — a level a momentary flare holds; the Fish Swim Burst kind
    fires it ON the trigger for 300 ms. Ordinary swimming with
    nothing dispersing and no burst is byte-identical to before
    (`tests/test_fish_camera.py`'s merge-base proof still passes). Two SoA
    arrays added (`p_dl`, `p_lk`, float64 on the effect clock). Proof:
    `scripts/check_fish_disperse.py` (red controls against the pre-change
    module), `tests/test_fish_disperse.py`.

40. `effects/fish.py` (SpotFX-authored, #21): THE BODY TRAILS ITS OWN SWUM
    PATH, and TAIL-STROKE THRUST (NEW PARAMS + NEW MECHANISM, PR
    fm/spotfx-fish-body-trails-head-tail-thrust, 2026-09-16/17). #21's
    spine "along the heading" now holds for the HEAD only (`SPINE_U<=0.5`);
    the rear half is walked back along a per-fish recorded path (three SoA
    arrays added: `p_trail_x`/`p_trail_y`, `CAP x BODY_TRAIL_LEN`, and
    `p_trail_acc`), and the wake deposit reads the same trail tail
    (`_trail_tail_point`). Speed is a floor plus a pulse on the flap phase,
    ordinary swimmers only. New config keys `min_drift_speed` (float
    `[0, 1]`, default **0.85**) and `stroke_speed_cap` (float `[0, 2]`,
    default **0.4**), both registry-declared; `1.0`/`0.0` restores the
    pre-thrust speed target and ease exactly, and the shipped pair is
    derived to keep the old MEAN speed. `DISPERSE_TAU` 0.07 -> 0.05 (a
    mitigation of #39's lull exit margin, not a structural fix). The
    binding statements are the module's BODY TRAIL / THRUST comment blocks
    and docs/agents/fx-effects.md's Fish item 8. #39's "byte-identical ordinary swimming"
    proof no longer holds for rendered frames (the trail is always live):
    `scripts/check_fish_camera.py` §1b / `tests/test_fish_camera.py` now
    compare KINEMATICS at the neutral dial against `THRUST_BASELINE_REF`.
    Proof: `tests/test_fish.py` (both dial endpoints, the mean-speed
    default, the trail and wake-tail tests), `scripts/check_fish_disperse.py`.
41. `devices/__init__.py` + new `device_output.py` (SpotFX-authored, not
    fork code): PER-DEVICE OUTPUT CONTROL — the Light Show's Dark / Steady /
    Freeze / Show states, timed Levels and Flash (PR fm/light-show-phase1,
    2026-10-04). ONE line in `Device.update_pixels`, between
    `assemble_frame()` and `_flush_timed()`: `frame =
    device_output.apply(self.id, frame)`. It is the first point where ONE
    fixture's frame exists on its own — scenes address categories and three
    of his four driven virtuals fan out to several fixtures, so nothing
    upstream can darken one sconce. With no target set anywhere `apply()`
    returns the SAME frame object (one dict check): byte-identical at the
    transport, asserted in `tests/test_device_output_landing.py`, which also
    proves a neighbour on the same virtual is untouched and goes red with
    the seam bypassed. Never in place (`assemble_frame` can return the
    device's own buffer). It composes: Level/Dark multiply a frame that
    already carries the room dimmer and any room-effect gain; Steady is
    scaled by a pushed provider (`set_scale_provider`). SPECTRA pushes
    targets in (`spectra/services/show_output.py`); `fx/` never imports
    `spectra/`. The module docstring is the binding statement.
42. `host.py` + `facade.py`: THE TAKE SCOPE IS A WRITE BOUNDARY, not only a
    load-time one (2026-10-04, the Light Show room proof's defect D4). #36
    decided what a scoped take brings UP; nothing stopped a later write
    bringing the rest up: a scene fire during a take scoped to the TV
    backlight wrote the house `hues` virtual, #29's activate-on-write repair
    ACTIVATED it, both Hue entertainment areas streamed the show for ~4
    minutes and the release fade flashed 25 house lights. `FxHost.start`
    now records `scope_virtual_ids` (= `only_active`, None for a whole-room
    host); `FxHost.virtual_in_scope(vid)` is True for a whole-room host, a
    scope member, or a virtual whose segments touch only the take's own
    devices (`scope_device_ids()`); `facade.handle` refuses (403,
    `out_of_scope`) any effects PUT/POST or `active: true` PUT on a virtual
    outside it, and `_verify_effect_took` never repairs one into life.
    Deactivating and reading stay allowed. SPECTRA's two write seams
    (`fx_seam._apply_via_facade`, `fx_executor.FacadeExecutor._put`) SKIP
    such writes via `facade.out_of_scope()` so a scene fire still lands its
    in-scope writes. Proof: `tests/test_scene_fire_scope.py` (real FxHost,
    red control with the gate removed).
43. `virtuals.py` + new `device_rate.py` (SpotFX-authored, not fork code):
    PER-DEVICE FRAME-RATE CAPS (2026-10-05, house lighting phase 1). A
    virtual's render loop sleeps to `device_rate.effective_rate(
    self.refresh_rate, its devices)` instead of `self.refresh_rate` — the
    lower of the configured rate and any runtime cap SPECTRA pushed for one
    of its devices (house lighting's calm modes: singles at 10 fps instead
    of 62). ONLY EVER LOWERS; `refresh_rate` itself (the cached property the
    transition-frame count and a device's priority-virtual election read) is
    untouched, so a cap changes nothing but the sleep. With no cap anywhere
    the branch is one dict check and the sleep is byte-identical. The cap is
    per VIRTUAL loop, so a virtual spanning several devices runs at the
    lowest cap among them (the sibling trade; per-device pacing is PR #58's
    idea). Proof: `tests/test_device_rate.py` (real FxHost render thread,
    frames counted at the transport, capped vs uncapped).
44. `device_output.py` + `devices/__init__.py` (SpotFX-authored, not fork
    code): WITHHELD — NO STREAM AT ALL (2026-10-05, house lighting phase 2).
    Dark still SENDS black; a fixture LENT to another controller (his TV
    strip while Hyperion drives it) or switched OFF must get no packet.
    `device_output.set_withheld({device: reason})` names them;
    `Device.update_pixels` asks `is_withheld()` before assembling the
    priority virtual's flush and returns without a transport write or a
    DeviceUpdateEvent (held timing frames are dropped so a stale picture
    cannot leak out on the way back). The virtual keeps rendering, so a
    sibling fixture is untouched and the fixture comes back in step. False
    while the layer is suspended (a capture must see every fixture). Idle:
    one truthiness check. Proof: `tests/test_house_withhold_landing.py`
    (real FxHost, frames counted at the transport, a red control with the
    seam bypassed).
45. `devices/__init__.py` + `devices/wled.py` + `host.py` (SpotFX-authored):
    HOLD THE LAST PICTURE. `FxHost.shutdown(release_realtime=False)` marks
    every device `_hold_last_frame` before the teardown; `WLEDDevice.
    deactivate` then skips its `{"live": false}` release, so a WLED keeps
    showing its last frame until the restarted stack's own first frame
    reaches it. `HueDevice.deactivate` never reads this flag — it always
    dispatches the bridge's `{"action": "stop"}` (HOUS-319-1 round 4, items
    B/E: revision round 3 made it read the flag too for the held room's
    quiet redarken's own teardown, which left an un-stopped bridge session
    open until its own idle timeout, eaten as a DTLS handshake failure by
    the NEXT activation — both the redarken's own restart and, worse,
    every PLANNED restart while a mode drives the room; reverted). Used by
    SPECTRA's planned stop while a house mode drives the room
    (`spectra/app.py`, `spectra/services/house_restart.py`); the default
    (every release, rollback and failed take) is byte-identical. The HELD
    ROOM'S QUIET REDARKEN (`spectra/services/night_held_dark.py`, HOUS-319-1
    option 3) no longer tears the stack down at all, so it no longer uses
    this flag. The E1.31 subdevice's own teardown blackout is not covered
    (his WLEDs stream DDP). Proof: `tests/test_house_restart_hold.py`.
46. new `hue_freeze.py` + `devices/hue.py` (SpotFX-authored): A HUE AREA
    COMES UP FROZEN. SPECTRA names the areas it held over the bridge when it
    last stopped (`hue_freeze.set_pending`) before the stack comes up;
    `HueDevice.activate` consumes the name (one-shot) and comes up frozen —
    no entertainment session, the bulbs keep their held look — instead of
    streaming the show until the Hue Hold gate re-freezes them. SPECTRA
    unfreezes any consumed area its gate does not hold after its startup
    pass (`house_restart.after_resume`). Proof:
    `tests/test_house_restart_hold.py`.
47. `device_rate.py` + `virtuals.py` (SpotFX-authored): PARKING, and a
    sleep below the vendored table (2026-10-05, house lighting phase 3). With
    parking switched on (`device_rate.set_park_idle`, SPECTRA's house layer
    while a mode drives the room) a virtual NONE of whose devices takes its
    frames — a dummy, a WITHHELD fixture (#44), a frozen Hue area, an
    inactive driver — renders at `PARKED_FPS` (2) instead of its full rate.
    Read LIVE per frame on the render thread (`device_rate.rate_for(rate,
    self._devices)` replaces #43's `effective_rate` call), so a fixture
    coming back un-parks its virtual on the next frame. Not zero: the
    render-plane dead-man needs a frame from every active virtual inside 2 s.
    ALSO: the vendored `fx/utils.py fps_to_sleep_interval` table starts at
    10 fps, so every rate at or below it slept one table step (91 ms, ~11
    fps) — a cap of 10 gave ~11 and a park at 2 would have given ~11 too. A
    rate this module LOWERED to 10 or below now sleeps `1/rate`
    (`device_rate.sleep_interval`); a configured rate and every rate above
    10 still use the table unchanged. Parking off and no cap: byte-identical.
    Proof: `tests/test_device_rate.py` (real FxHost render loop: a
    dummy-only virtual parks, an emitting sibling keeps the full rate, a
    withhold lifted mid-run un-parks on the next frame).
48. `device_output.py` + `devices/__init__.py` (SpotFX-authored): SEND ON
    CHANGE (2026-10-05, house lighting phase 3). With
    `device_output.set_send_on_change(keepalive_s)` in force,
    `Device._emit_frame` compares each frame — quantised exactly as the DDP
    transport quantises it (`astype(np.uint8)`, `devices/ddp.py`) — with the
    last one it sent and skips the transport write and the
    DeviceUpdateEvent while they are identical, sending one copy every
    `keepalive_s` (clamped 0.2-2.0 s, inside his sconces' 2.5 s realtime
    timeout). A changed frame goes out at once; the first frame after a
    withhold or an activation always goes out. Never for a Hue area
    (`SEND_ALWAYS_TYPES`), never while suspended (a capture). Every device
    also counts `_frames_sent` / `_frames_skipped` (read by SPECTRA's
    energy status). Off (None) is the shipped state: the two original
    statements plus a counter. Proof: `tests/test_send_on_change_landing.py`
    (real FxHost, frames counted at the transport, a red control with the
    comparison removed).
49. `effects/modulate.py`: THE BREATH KEEPS ITS PHASE THROUGH A GLIDE.
    `ModulateEffect.config_updated` reset the breathing counter, and
    `Effect._apply_config` runs every base's `config_updated` on EVERY
    write and on EVERY frame of a numeric/colour param tween. So a
    breathing `gradient` (house lighting's singles, the porch rail and the
    dining table) froze at one level for as long as any glide ran — a
    house mode's 90 s clock change, a colour landing, a motion hook. The
    counter is now reset only when `modulation_effect` changes (sine and
    breath count in different units). Proof:
    `tests/test_gradient_breathing.py` (the real pipeline, a numeric
    tween running throughout).
50. new `hue_scope.py` (SpotFX-authored, not fork code): THE ONE HUE REST
    WRITE AND ITS PER-BULB ALLOW-LIST (2026-10-05). Every Hue light write
    either process makes — SPECTRA's ambient.py and release_fade.py,
    spot-effects' legacy services/ambient_mode.py — goes through
    `hue_scope.put`, which refuses any endpoint that is not exactly one
    light (never grouped_light, a room, a zone or the v1 "all lights"
    group) and any light not on `storage/spectra/hue_scope.json` (his
    living-room and dining bulbs; `scripts/seed_hue_scope.py` writes it
    from the bridges). A missing file allows nothing. The entertainment
    STREAM (devices/hue.py) is not a REST light write; its session start
    is scoped separately by #52.
    Proof: `tests/test_hue_scope.py`.
51. `effects/pulse.py`: an ENTIRELY NEW, SpotFX-authored effect, registry
    id `pulse` (single-led-power plan, phase 1, 2026-10-06; the Admiral
    approved the plan "with all recommendations"). Not in the fork source at
    `/home/javi/ledfx-src`. A one-colour light for the Singles, where Power
    runs at ONE pixel and is mostly inert (no sparks, its bass overlay never
    fires, brightness only moving 0.64-0.71). Live hit detection against the
    music's own recent level (size and sharpness), a rise from 160 ms (soft)
    to one frame (sharp), a fade counted in beats from intensity, a resting
    level and pulse depth that scale with intensity, a smallest pulse, an
    eye-scale level converted by a `gamma` bulb curve, a flash budget of
    about three full-depth flashes a second (a luminance budget, with a red
    control in the tests), and NO background layer
    (`_refresh_bg_render_state` switches it off, so a colour set's Singles
    background never paints under it). `energy`, `beat_ms` and
    `phase`/`phase_progress` are hooks with safe defaults. Phase 2
    (2026-10-06) wires them from SPECTRA: `pulse` is in
    `device_model.PHASE_EFFECTS` and the new `ONE_COLOUR_EFFECTS`, its
    tunable params are in `config/effect_params.json`, and
    `spectra/services/pulse_feed.py` pushes `energy`/`beat_ms`; the effect
    module itself only had its docstring updated. Power is untouched and
    stays bound everywhere. Proof: `tests/test_pulse_effect.py` (the
    contract on the real class, plus Dopamine / Contra / Let It Be / Soy
    Peor from `tests/fixtures/pulse`), `scripts/check_pulse_effect.py` (the
    whole pipeline from his captured WAVs, and that the fixture-driven run
    lands on the same light frame by frame). Phase 3 (2026-10-06) adds, in
    the effect: the RAINBOW WALK (a gradient spanning > 180 degrees of hue
    is walked a seventh per solid hit and 2% a bar, `rainbow_walk`/
    `rainbow_step`/`rainbow_drift`); two flare POKE keys, `flash` and
    `flip`, edge-detected and self-resetting like #15's burst_rockets and
    likewise unregistered (written only by SpotFX's pulse_flash /
    pulse_flip flare kinds; their size/timing are the registered
    `flash_size`/`flash_ms`/`flip_degrees`/`flip_beats`); a colour flip that
    is a HUE ROTATION (saturation and value held — never through grey);
    the flash budget moved to the RENDER clock (a flare flash lands with
    no audio, and the window must still expire); and an OUTPUT GUARD
    (`_guard_output`) that holds the budget on the light actually
    delivered, which never engages on his four fixture songs without
    flares. Proof: `tests/test_pulse_rainbow_flares.py`. His first live
    tuning feedback (2026-10-06, same day) changed three things: (1)
    `hit_source` gained a third, now-default option "kick and bass" —
    AudioAnalysisSource's own beat/bass/mids/high bands weighted toward
    the kick/bass band and falling off above ~250 Hz (his report: "too
    reactive to higher frequencies and not reactive enough at low
    frequencies"); "bass weighted" (the original default) and "bass only"
    stay selectable. (2) `fade_beats_calm`/`fade_beats_intense` defaults
    raised 4x (1.6->6.4, 0.5->2.0 — "too strobey... longer decays by about
    four times"); the flash-rate limit is unchanged. (3) the colour flip's
    `flip_beats` field is RETIRED, replaced by `flip_hold_s` (0.5 s
    default) + `flip_fade_s` (1.0 s default) — fixed SECONDS, not
    beat-scaled, so a fast song can't shorten the flip to a strobe ("way
    too fast... at least half a second and then fade out"); the hold is
    flat, the fade is still eased (smoothstep) to exactly 0, never a snap.
    `tests/fixtures/pulse/` was regenerated (the new hit source needs
    per-band arrays `scripts/check_pulse_effect.py` now also captures:
    `beat`/`bass`/`mids`/`high`, alongside the original `lows`/`bmean`).
    Proof: `tests/test_pulse_effect.py`, `tests/test_pulse_rainbow_flares.py`,
    `scripts/check_pulse_effect.py`, `scripts/check_pulse_hit_source_bands.py`
    (the reactivity evidence, old default vs new against his songs' own
    onset marks).
52. `devices/hue.py` + `hue_scope.py`: A SESSION IS NEVER STARTED ON AN
    ENTERTAINMENT AREA HOLDING A BULB OFF THE ALLOW-LIST (2026-10-06). After
    a restart with house lighting and Hue Hold both off, the Loft Ceiling
    Uplight and the three Ledge bulbs came on from 18:28:07 — seventeen
    seconds before the DTLS handshake completed, i.e. before any frame:
    the bridge switches on every bulb of an area when a session STARTS.
    `_blocking_activate` now reads the area (entertainment_configuration,
    entertainment, light — three GETs) and raises `HueStreamRefused`
    before the `action: start` PUT when `hue_scope.stream_refusal` names a
    bulb off `hue_scope.json` (or one it cannot identify, or an unreadable
    area). The refusal is not retried by the activation loop; `flush()`
    re-reads at `SCOPE_RECHECK_INTERVAL` (60 s) instead of every 5 s, so
    fixing the area in the Hue app is picked up without a restart. It is
    said once at CRITICAL and exposed as `HueDevice.scope_refusal`. The
    DTLS socket setup moved into `_open_dtls()` unchanged. This is a
    GENERIC safety net, not a rule about the Loft/Ledge four specifically:
    carving them out of the allow-list was itself a wrong assumption,
    corrected 2026-10-06 (docs/agents/spectra-engine-core.md "THE FOUR BULBS ARE ORDINARY") — they
    are now allow-listed like every other bulb in the area, so this guard
    does not fire for his real Music Group. Proof:
    `tests/test_hue_stream_scope.py`.

53. `devices/wled.py`: A FRIENDLY NAME HE SET ALWAYS WINS (2026-10-06).
    `async_initialize()` used to copy the fixture's OWN reported `name`
    (its firmware default, literally "WLED" on every fixture he has never
    locally renamed on the WLED side) onto `self._config["name"]`
    unconditionally — and this method runs on every host start,
    re-activation (`FxHost.start()` → `async_initialize_devices()`) and
    activation-report recheck (`spectra/services/activation_report.py`),
    not just first contact. So a rename made through the device console
    (persisted correctly at the moment he made it) silently reverted to
    "WLED" on the next restart, because the live device object's own
    `.name` — what every live-reading surface (`device_console.
    list_devices`, `show_output.device_label`) actually shows — got
    overwritten in memory the moment the stack came back up. Fixed: the
    reported name now only fills in `self._config["name"]` when it is
    currently falsy; an already-set name (which is the ordinary case —
    every device is created with a name) is left untouched. Proof:
    `tests/test_device_friendly_name_persists.py`.

    THIS FIX ALONE DOES NOT RESTORE THE FOUR NAMES HE ALREADY RENAMED
    TODAY (`crystal`/`tv-backlight`/`dining-table`/`porch-rail`) — the
    bug above had every chance to already flush the clobbered "WLED"
    value back to `storage/spectra/fx-live/config.json` on his several
    restarts, and the new "already-set wins" rule cannot tell a
    corrupted "WLED" apart from one he genuinely wants. One-time,
    idempotent catch-up for the data side:
    `scripts/repair_stale_wled_device_names.py` (only rewrites a device's
    stored `config.name` when it is still exactly the stale "WLED").
    POST-DEPLOY STEP, in order: restart `spectra.service` first (so this
    fix is live before any name is re-asserted), then run the script —
    **against the live service, not the file, if it is running**:
    `.venv/bin/python scripts/repair_stale_wled_device_names.py
    --spectra-url http://127.0.0.1:8010 --apply`. Writing the file
    directly while the service is live would only be undone by its next
    ordinary effect write (`save_config(host.config, ...)` re-flushes the
    still-stale in-memory name) — the script's own module docstring has
    the full reasoning and the file-only `--apply` form for when the
    service is genuinely stopped.

54. `effects/radial.py` (SpotFX-authored mechanism, #22): THE ROTATION
    SPEED CEILING WAS CUT 20% (2026-10-06, Admiral order verbatim: "reduce
    the maximum speed of rotation of Star by 20 percent"). A single new
    constant, `ROTATION_SPEED_SCALE = 0.8`, is applied to every one of the
    three sources that can turn the pattern: `self.spin`'s own squared
    audio gain (so the reactive ceiling — spin config at its own unchanged
    max 1.0, full audio impulse — drops from 6 rev/s to 4.8), the
    `CHARGE_SPIN_REV_S` charge-phase spin-up (0.9 → 0.72 rev/s at full
    charge), and the CONFIG_SCHEMA `Range` on #22's own `base_rotation`
    param (max 2.0 → 1.6 rev/s — this schema `Range` is the source of
    truth; `config/effect_params.json`'s `base_rotation.max` and
    `spectra/models/scene.py`'s `RADIAL_BASE_ROTATION_MAX` mirror it by
    hand, there being no shared source across that JSON/Python boundary).
    **HALVED AGAIN 2026-11-18 to `ROTATION_SPEED_SCALE = 0.4` (#106):
    reactive ceiling 2.4 rev/s, charge spin-up 0.36, `base_rotation` max
    0.8 — every number in this entry follows that one constant, so read
    both entries together.**
    The scale is applied to each source's OUTPUT, never to `spin`'s own
    `[-1, 1]` input range, so a binding already set to spin's own "max"
    reaches the new, lower ceiling automatically with no change to how it
    gets there. Not in the fork source at `/home/javi/ledfx-src`
    (SpotFX-authored tuning on top of #22's own SpotFX-authored
    mechanism). Evidence: `scripts/check_radial_base_rotation.py`,
    `scripts/check_star_spin_motion.py`, `tests/test_radial_base_rotation.py`.
    Unverified against his live room (standing order 35, no live test
    without his word).
55. `effects/fish.py` (SpotFX-authored, #21): THE WALL IS A GLANCING
    LANDING, and a SOLO BURST (2026-10-06, his words: "the fish don't
    interact with the 'wall' naturally. Have them 'anticipate' the wall and
    start turning away. Do this on both fish scenes. In house fish scene,
    give individual ones an occasional burst of speed" — then, 2026-10-07,
    on what that first build did: "The fish now get stuck in the middle. I
    still want them to go right up to the edge of the wall, but i want them
    to start turning so their bodies sides touch the walls, more than their
    heads ... It's okay for light to bleed off the fixture, I'm more
    interested in a natural look"). The wall is read off the virtual's own
    segments (`_real_cell_mask`: a pixel on a gap device, by
    `fx.utils.is_gap_device`, is dark, mapped through Twod's own
    flip/mirror/rotate) and filled into the lit silhouette (`_silhouette` —
    the crystal's hexagon), cached as a signed distance field
    (`_wall_field`). An ordinary swimmer (not the charge's school, the rush,
    ejecta or a dispersing fish) swims on until the one circular arc that
    lands its middle `WALL_GRAZE` (0.3) half-widths in from the lit edge,
    parallel to the wall — `R = f * cot(theta / 2)` — has shrunk to the arc
    it wants (`_glance_radius`: the `R_nose` rule that keeps the nose's
    light no deeper past the wall than the flank's own landing, never
    tighter than the fish's own turn radius or `wall_lookahead` seconds of
    its own speed, over `wall_turn_strength`); it then flies that arc in,
    peels `WALL_PEEL` (12 deg) further alongside the wall and lets go
    (`_wall_steer`), so the flank brushes the wall and the fish curves back
    into the water instead of riding the rim. The landing line (`_landing`/
    `_landing_field`) is the lit silhouette inset `WALL_GRAZE` half-widths,
    its corners rounded to the glance radius (never past `WALL_ROUND_FIT`
    of the room inside it, so a long fish can still round a hexagon's tip);
    the pond (`roam_scale`) still bounds the middle, glanced the same way
    when it is smaller than the panel.
    `wall_lookahead = 0` is still the pre-wall pond-edge steer, kinematics
    bit for bit (proven against the merge-base). Boot placement re-draws a
    fish until its body fits (wall on only). The solo burst
    (`solo_burst_rate`, per minute, Poisson; `solo_burst_speed`;
    `solo_burst_time`; schema default rate 0 = never) multiplies one random
    ordinary swimmer's speed target through an attack/hold/ease envelope
    (`p_sb`, `p_sb_t`) and its stroke rate; never during a phase or a
    crossfade, never on a fish mid-glance. SoA arrays: `p_wsg`, `p_wurg`,
    `p_wcmd`, `p_wauth`, `p_sb`, `p_sb_t`, and, for the glance itself,
    `p_wr`/`p_wph`. `headless.py` (SpotFX-authored) gained `real_mask` so a
    rig can be his crystal's real/gap shape. Evidence:
    `scripts/check_fish_wall.py`, `tests/test_fish_wall.py`. Unverified
    against his live room.
56. `facade.py` + `host.py` (SpotFX-authored): AN EFFECT WRITE PERSISTS
    COALESCED, NOT INLINE (2026-10-07, his report: "flares and transitions
    don't work well in the preview, it seems to jump past them"). The
    fork's effects PUT saves the whole config on every write. In SPECTRA the
    facade runs on the ONE event loop that also sends the device preview
    stream, and his live fx-live config is ~1 MB (the crystal's 1,952
    segments, every virtual's effect history, his LedFX scenes): one save
    measured ~25 ms plus an fsync, so a flare's write burst (a spike, gain
    and colour write per virtual) or a scene change (a type switch per
    virtual plus the colour moment) held the loop 0.3-0.7 s. The render
    threads kept the lights right; the preview could send nothing until the
    burst ended, then sent the newest frame — the flare already over, most
    of the 0.5 s crossfade gone. Now `_effects_put` marks the config dirty
    and ONE save lands `PERSIST_QUIET_S` (1 s) after the last effect write,
    never more than `PERSIST_MAX_WAIT_S` (5 s) after the first. What is
    stored is unchanged — a save always writes the live `host.config` as it
    is then. Every other facade route still saves at once (`_persist_now`),
    which also covers and cancels a pending save; `set_host` replacing a
    host and `FxHost.shutdown` flush it; with no running loop the save is
    inline; `PERSIST_QUIET_S = 0` is the fork's behaviour exactly. The one
    cost: a process KILLED (not stopped) inside that window comes back with
    the effect stored a few seconds earlier. Evidence:
    `scripts/check_preview_flare_skip.py` (the preview against the lights,
    with the inline save as its own red control),
    `tests/test_facade_coalesced_save.py`, `tests/test_preview_flare_skip.py`.
57. `effects/lull_dark.py` (NEW, SpotFX-authored) + `effects/blackhole.py`,
    `effects/squiggles.py`, `effects/pulse.py` + `device_model.py`: THE
    LULL'S DARK POINT (2026-10-07, the Admiral: "set a max time for that
    portion to 3 seconds ... 17 seconds of expansion and 3 seconds of
    dark. Pulse should match"). One shared rule — dark for half the lull,
    never longer than SpotFX's `lull_dark_max_s` — replaces each effect's
    fixed dark fraction (Black Hole `LULL_FILL_PROGRESS` 0.5, Squiggles
    `CRT_SPLIT` 0.55, Pulse the ramp's end). SpotFX pushes two new config
    keys on the lull arm (`lull_ramp_s`, `lull_dark_s`, spliced into each
    schema by `lull_dark.schema_fields()`, never in the param registry),
    only to `device_model.LULL_DARK_EFFECTS`; told, an effect measures the
    lull on its OWN seconds-in-phase (a long lull's dark point sits inside
    the progress hang — see lull_dark.py). The watchdog workaround this
    entry first shipped (`lull_dark.watchdog_progress()`) was removed by
    #59, which fixed its cause for every phase effect. Squiggles also keeps
    spawning through a told lull until its dark point (`_lull_still_lit`).
    Untold writes are byte-identical to before. Evidence:
    `tests/test_lull_dark.py`. Unverified against his live room.
58. `devices/hue.py` (SpotFX-authored): A FREEZE ALWAYS WINS OVER A STREAM
    STILL STARTING (2026-10-07, his report: "dining hues are reacting even
    tho ambient is set for them"). A restart unfroze both Hue areas, the Hue
    Hold re-froze them a moment later, and the dining area's activation —
    still queued behind the class-wide `_activation_lock` — sent `action:
    start` AFTER the freeze's `action: stop`: the bridge streamed the show
    to the dining bulbs while Spectra reported them held. Now the freeze's
    stop takes `_activation_lock` (`_blocking_stop_ordered`), and
    `_blocking_activate` re-checks the freeze (or a deactivate) under that
    lock before `start` and again once the session is up — stopping it
    itself if a freeze overtook it (`_ActivationCancelled`, never retried).
    Whichever gets there first, the bridge's last action is `stop` and no
    frame is sent. `set_frozen(True)` no longer clears `_reconnecting`
    (that let a second activation start beside the first); a cancelled
    activation re-triggers itself if an unfreeze arrived while it stood
    down. Deactivate's stop is unchanged (not under the lock), but an
    activation it overtakes stands down the same way. Evidence:
    `tests/test_hue_hold_restart_race.py` (with the pre-fix driver as its
    red control).
59. `effects/__init__.py` (`Effect.start_param_transitions` +
    `_lands_next_frame`): A JUMP IS NOT UNDONE BY THE GLIDE WRITTEN RIGHT
    AFTER IT. A tween retargeted mid-flight restarted from the prior
    tween's CURRENT value — right for a glide, wrong for a jump (a 1 ms
    tween, spectra `fx_executor.JUMP_MS`) that has not rendered a frame
    yet, whose current value is still its START. SpotFX's phase arm is
    exactly that pair (jump `phase_progress` to 0, glide it to 1), so a
    lull after a completed charge — and a drop after a completed lull —
    glided 1.0 -> 1.0 on EVERY phase effect: it sat at its end state from
    its first frame and the shared orphan watchdog released a long lull
    `PHASE_GRACE_S` (12 s) in. A prior tween that would land by the next
    rendered frame anyway (remaining <= one frame of the virtual's own
    refresh rate, the shortest a frame can be) is now retargeted from its
    TARGET, the value that frame would show; a genuine mid-glide retarget
    still continues from where it is. Spectra-side only: the external
    LedFX fork's engine is untouched (the retired legacy engine drained
    its bus between the two writes for the same reason). Removes #57's
    `lull_dark.watchdog_progress()` workaround. Evidence:
    `tests/test_lull_after_charge.py` (all 12 phase effects on the real
    pipeline, plus the pre-fix retarget re-created as its red control).
    Unverified against his live room.

60. `effects/twod.py` (`Twod.render()`): A MATRIX EFFECT IN "overwrite"
    BACKGROUND MODE APPLIED THE BACKGROUND TWICE (pixel-brightness-chain
    report, §3/§9). `render()` used to pre-fill the whole 2D canvas with
    `_bg_color` before `draw()` runs whenever `background_mode=="overwrite"`
    — so an effect whose own `draw()` paints onto that canvas (rather than
    replacing it wholesale) left an unlit pixel's `self.pixels` already
    equal to the background by the time `effects/__init__.py`'s
    `Effect.get_pixels()` ran — but that base method's own overwrite blend
    (inherited unchanged from the 1D path, where there is no pre-fill) ran
    a SECOND time on top of it, computing `effect_alpha` from the
    already-background value and adding another `(1 - effect_alpha)`
    share: `v*(2 - v/255)` instead of `v`. On his real data, `#000080` at
    `background_brightness 0.4` (`_bg_color = (0, 0, 51.2)`) landed at
    `(0, 0, 92)`. **The fix is NOT to skip `get_pixels()`'s blend for 2D** —
    a first draft did exactly that and broke every Matrix effect (Squiggles
    among them) whose own `draw()` discards the Twod canvas entirely and
    rebuilds it from a fresh zeroed buffer: for those, `get_pixels()`'s
    blend was the ONLY place the background was ever applied, and a
    "skip it when BG was pre-filled" flag left them with none at all. The
    fix instead REMOVES the pre-fill: `render()` now always starts the
    canvas BLACK, in every `background_mode`, exactly like the 1D path
    (which never pre-filled either) — `get_pixels()`'s existing
    single-application blend is now the ONE place a 2D effect's background
    ever lands, uniformly, regardless of whether its `draw()` paints over
    the canvas or replaces it. Matrix backgrounds in overwrite mode now
    read dimmer than before this fix (e.g. the Hype group's authored 0.4
    reads as 0.4, not ~0.72). Evidence:
    `tests/test_matrix_overwrite_background_double_apply.py` (real
    `fx.headless` pipeline, a no-op "flat probe" `Twod` subclass proving
    the exact report numbers both pre- and post-fix, plus additive/1D/
    Squiggles-still-gets-a-background controls) and
    `tests/test_squiggles_colorset_widen.py` (the pre-existing proof that
    Squiggles' own background floods the frame — the red control the
    flag-based first draft broke, now green again).

61. `effects/blackhole.py` (`Blackhole2d.draw()`'s event-horizon disc) and
    `effects/eye.py` (`Eye2d.draw()`'s eyelid-covered region): A RESIDUAL
    CASE OF #60's EXACT DOUBLING SURVIVED THE `Twod.render()` PRE-FILL
    FIX. Both effects explicitly painted the LITERAL `_bg_color` value
    into part of their own canvas (the black hole's disc, `out[inside] =
    ...`; the eyelid's covered region, `out[covered] = bg`) — so for
    those pixels `self.pixels` entering `get_pixels()` was already
    non-black, and the single overwrite blend #60 left in place added
    another share of background on top of it, reproducing the same
    `v*(2 - v/255)` doubling, confined to the disc/eyelid region instead
    of the whole frame. Fixed the same way Squiggles already relies on:
    both regions now paint BLACK (`out[inside] = 0.0` / `out[covered] =
    0.0`) instead of `_bg_color`, so `get_pixels()` supplies the
    background there exactly once, same as everywhere else on the panel.
    Evidence: `tests/test_matrix_overwrite_background_double_apply.py`
    (`test_blackhole_disc_*`/`test_eye_eyelid_*`, real `fx.headless`
    pipeline, the report's exact numbers in the disc/lid region
    specifically, plus controls proving the disc/eyelid shape and the
    trail/iris rendering elsewhere on the panel are otherwise unchanged).

62. `effects/radial.py` (`Radial2d.draw()`): A THIRD SIBLING OF #60,
    DIFFERENT SHAPE. `draw()` always pastes a FULL, freshly-computed
    image over the whole matrix every frame (nothing is ever left for
    `Twod`'s pre-fill or `get_pixels()` to fill in) — but during a
    lull-implode/drop-bloom warp or a crossfade handoff, that image
    already blends in `self._bg_color` scaled by its own `bg_alpha`
    (0..1, the warp's own intentional fade) wherever the pattern doesn't
    cover. `get_pixels()` has no notion of `bg_alpha` — additive mode
    adds the FULL, unscaled `_bg_color` to every pixel unconditionally,
    overwrite mode adds a full share wherever the pixel is dark — so it
    was adding a second, un-scaled copy of the background on top of
    radial's own already-complete, already-correctly-faded pixel,
    overshooting well past a flat double at partial `bg_alpha` (additive:
    `bg*(1 + bg_alpha)`). Because the warp's own background contribution
    is a PER-PIXEL, edge-shaped value (not the single scalar
    `self._bg_color` `get_pixels()` can apply), it can't be fixed the
    #61 way — radial's own already-blended array IS the complete, final
    pixel for that frame, so `draw()` sets `self.bg_color_use = False`
    for the one frame the warp branch runs, stopping `get_pixels()` from
    touching it at all (the same per-effect override `effects/pulse.py`
    already uses to opt a whole effect out of the background layer, here
    scoped to just the warp frames). That override is only correct if
    something restores it once the warp ends: the base class's own
    `_advance_bg_fade()` already refreshes `bg_color_use` every frame,
    but it's a complete no-op once the background colour has settled (the
    common case, no fade in progress) — so without `draw()` restoring it
    itself, an instance that EVER ran one warp frame stayed permanently
    background-less on every later ordinary frame, until an unrelated
    config write happened to touch `background_color`/
    `background_brightness` again. Fixed by having `draw()` call
    `self._refresh_bg_render_state()` itself, unconditionally, at the top
    of every frame, before the warp logic runs — the warp branch's own
    override still applies on top of that for the one frame it's active.
    Evidence: `tests/test_matrix_overwrite_background_double_apply.py`
    (`test_radial_warp_background_applies_once_not_twice` proves the
    partial-`bg_alpha` case at the exact point on the ramp the pre-fix
    formula overshot hardest; `test_radial_background_recovers_after_a_
    warp_ends` renders one warp frame followed by several ordinary ones
    on the SAME instance and proves both `bg_color_use` and the rendered
    background return to normal, the sequence the sticky-False defect
    needed to show up in).
63. `virtuals.py` (`Virtual.set_effect(..., cut=False)`) + `facade.py`
    (`_effects_put` reads `"cut": true` off the body): THE ONE-CALL HARD
    CUT (2026-10-08, the drop-led scene switch — spectra/services/
    drop_switch.py; the Admiral: "just switch at the drop ... switching at
    the drop should be clean"). `set_effect` applies the VIRTUAL's own
    stored crossfade (`transition_mode`/`transition_time` — his matrices
    carry Add / 0.5 s) to every effect switch, whatever the write asked
    for, so a scene switch could never be a cut through the seam. `cut=True`
    skips that branch for THIS call only — the outgoing effect is cleared
    now, so its deactivate() leaves its particle snapshot and the incoming
    effect adopts it on its first draw (particle_handoff's existing
    no-transition path) — and leaves the stored transition untouched, so
    every later write blends exactly as before. Off by default: no caller
    but the drop-led switch (and its sequence preview) passes it, so every
    existing path is byte-identical. Evidence: `tests/
    test_drop_switch_cut.py` — on a frame-stepped 72x37 matrix the stored
    blend keeps a solid red outgoing effect for 26 frames where the cut
    leaves none from the first, Black Hole's own drop burst is live on the
    cut frame, the orbits snapshot reaches the registry only on the cut
    path, and through the real `fx_seam` an ordinary switch still blends
    before and after a cut.
64. `fireworks.py` (`_import_keepers`, `_release_keepers`, `KEEPER_*`, the
    `"keepers"` branch of `_adopt_handoff`, `_phase_step`'s keeper hold) +
    `fish.py`/`orbits.py` (`_handoff_snapshot`'s `"keepers"` flag) +
    `orbits.py` (the lull hand-off keys, `LULL_KEEP_RING`/`LULL_KEEP_ORBIT`,
    `_orbit_scale`) + `squiggles.py` (an adopted piece on a cut skips its
    fade-in): THE FIREWORKS MELDS (2026-10-08, drop-scene-variety plan
    phase 3 — spectra/services/drop_switch.py; his ask: "fish and orbits
    could have 3 'particles' remain instead of just 1 and then they could
    explode into fireworks on the drop"). A Fish/Orbits lull TOLD (fx/
    effects/lull_handoff.py's `lull_next`) that another effect is coming
    flags its `lull_keep` keepers in its particle snapshot; on the drop-led
    hard cut (#63) Fireworks holds each flagged keeper as a stationary
    rocket and the drop arm's `_rocket_payoff` explodes it where it stands
    (held keepers with no drop arm burst on their own after KEEPER_HOLD_S).
    Orbits opts into the hook: told `lull_keep` N > 1 it keeps N blobs on a
    spaced ring (geometry falls to LULL_KEEP_RING, each orbit shrinks to
    LULL_KEEP_ORBIT). Squiggles: a chain adopted from the REGISTRY snapshot
    (a cut — no outgoing frames to hide a fade-in) starts at
    `age = FADE_IN_S`, where before the panel went dark ~80 ms. Untold /
    unflagged everything is byte-identical: no flag is emitted unless the
    lull was told a different effect, and an untold orbits lull is the old
    `1 - 0.97 f` branch verbatim. Evidence: `tests/test_fireworks_melds.py`
    (each keeper's giant burst at its own position on the real pipeline;
    the untold orbits lull frame-for-frame and an unflagged fireworks adopt
    array-for-array against the PINNED pre-change modules; the Black Hole
    swallowing the cloud; Fish/Orbits/Squiggles lit on the cut frame).
65. `effects/fish.py` (SpotFX-authored, #21): THE BIG FISH FLARE
    (2026-10-08, his words: "add a flare to fish, where a really large fish
    swims directly across the screen, in the background of the others, and
    at 60% brightness (tuneable). ... The speed it goes at is dependant on
    intensity. the color should be the 120 to 180 degree rotation of the
    central color of the scene, so it contrasts. at .5 intensity or higher
    180 degrees, scale linearly to .2 insesity = 120 degrees (either
    direction)"). A new, unregistered, self-resetting poke key `big_fish`
    (the fire's intensity, floored at `BIG_FISH_POKE_FLOOR`; written ONLY by
    SpotFX's `big_fish` flare kind, `fx.device_model.BIG_FISH_EFFECTS`) is
    edge-detected in `config_updated` like fireworks' `burst_rockets`; each
    poke sends one large fish (`big_fish_size` of the panel width long)
    straight across in SCREEN space from fully off one side to fully off the
    other (side a coin flip, height near the middle), crossing in
    `big_fish_cross_s` (speed linear in intensity between
    `big_fish_cross_slow_s` and `_fast_s`), coloured by the gradient's
    centre turned `big_fish_hue_degrees` (120 at <=0.2, 180 at >=0.5) in a
    coin-flipped direction, at `big_fish_brightness` (0.6). It is NOT a
    particle (no SoA slot): `_big_fish_layer` draws it into its own buffer
    and hides it wherever the ordinary fish's body layer is lit (fully at
    `BIG_FISH_OCCLUDE_AT`), so it reads BEHIND them; the lull's dark
    multiplies it too. Composited at all three paths that write
    `self.matrix` (draw, `_fade_only`, `_draw_collapse`). At most
    `BIG_FISH_MAX` (3) at once. Phase 1 only — the ordinary fish did not
    avoid it yet (see PHASE 2 below). REWORKED the same day (his word on
    the first build: "the fish looks all wrong. it should be the same as
    the other fish in the effect, just bigger, in the background, and
    dimmer, with a dim but large ripple"): the first build's bespoke
    silhouette (a MAX over discs with a forked tail fin) is gone.
    `_draw_bodies`' spine wave and splat loop are factored into
    `_spine_wave`/`_splat_spines` (same arithmetic, ordinary
    frames bit for bit unchanged — proven against the pinned PR 381 module)
    and the big fish is drawn through them: an ordinary fish SCALED, each
    splat's whole reach (size + `_splat_many`'s 0.5 px) multiplied by its
    length over an ordinary fish's, the same spine (profile, throw, wave)
    resampled every `BIG_FISH_NODE_PX` with each node weighted spacing /
    reach so the level along it is an ordinary fish's (six splats magnified
    five times fall apart into beads), the ordinary flap rules read in body
    lengths a second, the ordinary audio brightness/size swell and the
    ordinary `trail_decay` smear, clipped to 255 keeping its colour, then
    `big_fish_brightness`. It lays its own wake into the shared wake buffer
    by the ordinary deposit rule at its size, in its own colour (two new
    params: `big_fish_ripple`, its level, 1 = that rule — large and dim on a
    big slow fish; `big_fish_ripple_size`, its width), so the main draw and
    `_fade_only` now call the layer BEFORE compositing `self.wake`; the
    collapse lays none. With no poke the layer is never built, so every
    existing render is unchanged. Evidence: `tests/test_fish_big_fish.py`,
    `scripts/render_fish_big_fish.py` (PR 381 | rework side by side).
    Unverified against his live room.
    PHASE 2 (2026-10-09, his approval: "Big fish looks right: build step 2 -
    the other fish steer around the big fish while it crosses"): while a
    big fish is crossing, the ordinary fish and the lull's keepers steer out
    of its way (the module's BIG_AVOID block; `_big_fish_threat` reads the
    big fish's drawn body's lit core, looks ahead, and searches for a spot
    inside the lit panel to make for). Two new registered params,
    `big_fish_avoid` (0 = off, the phase-1 crossing bit for bit) and
    `big_fish_avoid_margin` (px). `_wall_landing`/`_wall_run` gained a
    `free` argument (the soft pond left out for a threatened fish); the wall
    still keeps a fish it is late turning back. With no big fish crossing
    nothing runs and every frame is unchanged. Evidence:
    `tests/test_fish_big_fish_avoid.py`, `scripts/check_fish_big_fish_
    avoid.py`. Unverified against his live room.
66. `pulse_modulation.py` (NEW, SpotFX-authored) + `effects/pulse.py`
    (`render()` reads `pulse_modulation.get(<its virtual id>)` once a
    frame; `_react()` scales the hit term and the rainbow hit-step; the
    floor/ceiling clamp around `_guard_output`): THE LIGHT SHOW's PULSE
    MODULATION (2026-10-08; the Admiral: "modulate a few things on the
    'pulse' effect. 1. Overall reactivity ... 2. the brightness floor and
    ceiling"). A per-virtual side channel SPECTRA pushes (spectra/services/
    show_mods.py), never a config write — a config write would fight every
    scene fire, the Pulse feed and the param watchdog. With no entry for the
    virtual (every frame until a Light Show step asks) `get()` returns None
    and the effect renders byte-identically; an entry AT identity
    (reactivity 1, floor 0, ceiling 1) is byte-identical too. Suspended with
    the per-device output layer (preview / capture / night run). Evidence:
    `tests/test_pulse_modulation.py` (idle and identity bit-identical on
    the real class; reactivity linear on hits and hit-steps, flares/drop
    untouched; floor/ceiling through hits, a flash and a drop),
    `tests/test_show_flares_off.py::test_pulse_actions_reach_the_rendering_
    effect` (through the real Light Show action on the headless pipeline).
    2026-10-13: in a LULL the floor is scaled by the lull's own darkness
    (`_floor_gain`: fade, punch, breath-hold) so the lull still lands black
    before its drop (the Admiral: "goes dark at the end of the lull before
    the drop like it used to"); `tests/test_pulse_lull_dark_floor.py`.
67. `effects/sauron.py` (NEW, SpotFX-authored) + one-word additions to
    `effects/radial.py` (the `_adopt_handoff` src gate), `effects/
    dancer.py` (the reveal hold's src tuple) and `effects/fish.py`
    (`TRANSITION_ADOPTERS`): THE EYE OF SAURON (2026-10-10; the Admiral:
    "copy our current scene Effect called [Eye] and make it look a lot
    more like the eye of Sauron and incorporate the flaminess of that eye
    as a burning effect that uses the color set well"; the approved plan
    v2, /home/javi/fleet-spotfx/data/sauron-eye-plan/report.md). A COPY of
    `effects/eye.py` — gaze model, foreshortening, particle hand-off (src
    "sauron") and charge/lull/drop state machine verbatim, Eye itself
    untouched — with a new picture: a vertical slit pupil (beat dilates
    width and height 1 : 0.3), a white-hot rim, a heat-mapped iris of
    streaks, noise-field flames whose reach is a fraction of each pixel's
    own gap to the crystal's hex edge (ray-cast through blackhole.py's
    measured faces), and an ember sky. `palette_sort` re-orders the set's
    colours along the heat by overriding `_generate_gradient_curve`, so it
    runs only when GradientEffect regenerates its curve. The copied
    `snap_threshold` saturating `>=` is fixed here (dancer.py's shape; Eye
    keeps its own). A new unregistered, self-resetting poke key `surge`
    (written ONLY by SpotFX's `sauron_surge` flare kind, `fx.device_model.
    SAURON_SURGE_EFFECTS`) erupts the fire and burns back over SURGE_TAU.
    The three other modules now treat a "sauron" hand-off snapshot
    exactly as an "eye" one; with no Sauron on the panel nothing about
    them changes. Evidence: `scripts/check_sauron.py` (run by
    `tests/test_sauron.py`), `scripts/render_sauron.py`. Unverified
    against his live room.
68. `effects/strip_phase.py` (NEW, SpotFX-authored) + `effects/__init__.py`
    (`Effect._strip_phase`, `Effect.PASSIVE_CONFIG_KEYS`, three guarded
    call sites in `_apply_config`/`_render`/`get_pixels`) + `effects/
    melt.py` / `effects/power.py` (join it) + `effects/lull_dark.py`
    (`punch_envelope`): THE STRIP PHASE LAYER (2026-10-11, strip phase
    plan phase 1, revision 3 — the Admiral: "increase in brightness and
    activity during charge, dim and relax into black for most lulls, and
    big explosion of brightness and activity on the [drop]" and "i don't
    want to raise the white in the charge, or on the drop"). One mixin a
    1-D effect joins by putting `StripPhase` first in its bases: it reads
    the phase keys SpotFX already sends (plus `strip_phase_strength` and
    the self-resetting `flare_punch` poke) and, in the output stage after
    background and brightness and before blur, applies a hue-kept colour
    gain, a set-colour fill under the strip, the drop's set-colour
    shockwave painted over it, the lull's fade at the shared dark point
    (`lull_dark.lull_timing`), the flare punch (`lull_dark.
    punch_envelope`) and a white guard on charge and drop; its activity
    scales Melt's clock step. NON-MEMBERS ARE BYTE-IDENTICAL: all three
    base call sites are guarded by the class flag `_strip_phase` (False on
    Effect) and the passive-key branch by an empty frozenset. The passive
    branch exists because a phase ramp tweens `phase_progress` every
    frame, and running a gradient effect's whole config_updated chain
    every frame resets its audio filters and snaps its gradient roll; a
    write carrying ONLY layer-owned keys merges and calls
    `_passive_config_updated` instead. Evidence: `tests/
    test_strip_phase.py`, `scripts/check_strip_phase.py`. Unverified
    against his live room.
69. `effects/lattice.py` (`get_view`'s no-shape-map path, `_segment_key`,
    `_segment_mask`) + `effects/squiggles.py` (the lull) + `effects/eye.py`
    and `effects/sauron.py` (the lids): THE TRANSITIONS/DROP PLAN'S LULL
    SLICE (2026-10-11; the Admiral on the plan's options: "I like A. Use
    that one" for Squiggles, and for Eye/Sauron "i meant upside down. it's
    a simple 180 degree rotation").
    - Lattice: with no shape map, a virtual whose segments include a gap
      device now gets its real cells read off those segments (the render
      path's own gap rule, `fx.utils.is_gap_device`), through the same
      inverse transpose chain the shape-map path uses; before, it got the
      all-live rectangle, and Squiggles' drop fan — born at the panel
      centre and snapped to the DEAD parity — walked the dead sublattice
      (every ring move keeps a cell's (col + row) parity), lighting 0 real
      cells after a lull. A virtual with a shape map (his live
      crystal-mapper) or without gap segments is unchanged.
    - Squiggles' lull THINS OUT instead of the old-TV switch-off
      (`_phase_crt` removed; supersedes #57's `_lull_still_lit`): spawning
      eases out over `lull_entry_s`, chains fizzle one at a time on a
      population schedule ending before the dark point, head-on booms are
      held back to that schedule, the colour slides to the set's darkest
      stop, and the frame is black from the dark point. Four registered
      `lull_*` params. Outside the lull the effect is bit for bit the
      predecessor's.
    - Eye/Sauron: the lull's lids are drawn turned 180 degrees about the
      eye (`lull_lids_upside_down`, default on), held through the drop
      until open; off is bit for bit the predecessor.
    Evidence: `tests/test_squiggles_lull_thinning.py` (with the
    rectangle-fallback red control), `tests/test_eye_lull_lids_upside_down.py`,
    `tests/test_lull_dark.py`. Unverified against his live room.
70. `virtuals.py` (`Virtual.set_effect(..., program=None)` + `clear_effect`)
    + `effects/twod.py` (`Twod.render()`'s `_transition_program` hook) +
    `facade.py` (`_effects_put` reads `"program": {...}`) + NEW SpotFX-authored
    `effects/transition_program.py`: THE TRANSITION PROGRAM CLOCK
    (2026-10-11, transitions-drop plan phase 3; the Admiral: "Ideas for
    transitions should smoothly form into the particles and black hole,
    etc, and vice versa"). A registered (outgoing, incoming) effect-type
    switch — INFALL (orbits / fish / squiggles / fireworks -> blackhole),
    ERUPTION (blackhole -> orbits / fish / squiggles) — runs a program with
    its own clock instead of the stored crossfade: `set_effect(program=)`
    reads the outgoing effect's particles (`program.capture`) BEFORE it
    deactivates, lands the switch as a cut, and attaches the program to the
    incoming effect, which then composes the program's cloud onto its own
    matrix inside `Twod.render` (after `draw()`, before the pixel mapping)
    by MAX until the program hands over. A switch or a clear arriving
    mid-program finishes it first (the cloud is handed over, never
    dropped). `program=None` — every caller but the facade's program path —
    is byte-identical: the crossfade branch only gained `and program is
    None`, and the Twod hook is one attribute read. The facade honours the
    key only for a registered pair; any other switch, and every write
    without the key, takes the path it always did. With it ride the
    snapshot's new `vx`/`vy` (px/s) + `gesture` (blackhole, orbits —
    `p_vx`/`p_vy` SoA arrays, render untouched — fish, fireworks,
    squiggles), `_formation_points()` (orbits, fish, squiggles: the live
    pieces an eruption implodes onto), `blackhole._program_field_velocity`,
    and the two ADOPTION FIXES: `blackhole._adopt_handoff`'s cross-type
    path continues an inherited velocity (`p_ivx`/`p_ivy`,
    `_blend_inherited`, blended into the field over `handoff_ease`) instead
    of freezing and winding up from zero, and can APPEND (`snap["append"]`,
    the program's own hand-off); `fish._adopt_handoff`'s generic path keeps
    the inherited heading and speed instead of re-heading to the tangent.
    Evidence: `tests/test_transition_programs.py` (real pipeline, fake
    clock: infall hand-off velocity change 0.04 px/s median against a
    control that drops 30 -> 0.7 px/s; eruption pieces ON the moving
    targets with their velocity; no white cell on a solid set; the facade
    path and the untouched crossfade). Unverified against his live room.
71. `background_fade.py` (NEW, SpotFX-authored) + `effects/__init__.py`
    (`Effect._apply_config(bg_follow=)`, `_retarget_bg`,
    `_advance_bg_fade`, `_refresh_bg_render_state`, `_advance_tweens`):
    THE LIVE BACKGROUND FADES ROUND THE COLOUR WHEEL (2026-10-11; the
    Admiral: "when the live background changes due to a turning on or off
    of the light/dark mode, it should fade. The fade timing should be
    default 1s ... This fade should also apply for when we are in hybrid
    and the background changes ... colors should fade by rotation around
    wheel"). Before: the live background COLOUR eased exponentially in RGB
    over the virtual's transition_time while BRIGHTNESS was applied
    instantly — so Dark's clamp (colour black AND brightness 0) cut, and
    Light cut in. Now the RENDERED background (colour x brightness) walks a
    hue path (shortest arc; black adopts the other end's hue and
    saturation, grey/white only its hue) over `background_fade.
    duration_s()` — a per-task override (`fading()`, used by SpotFX's
    dark/light reconcile for a Light Show step's own fade) or the default
    SpotFX pushes from its `background_fade_s` room setting (1.0 s; 0 =
    instant). Linear, retargeted from the live colour (newest wins, no
    jump); an unchanged target never restarts a fade. A param tween of
    at least `FOLLOW_MIN_S` (a scene crossfade, a flare colour ramp) is
    FOLLOWED frame by frame instead of faded again; a 1 ms jump fades.
    Config values still change instantly — only the light travels.
    Evidence: `tests/test_background_fade.py` (assembled frames on
    `fx.headless`). Unverified against his live room.
72. `effects/blackhole1d.py` (+ `effects/strip_phase.py`'s two hooks
    `_strip_phase_lull` / `_strip_phase_on_punch`): THE BLACK HOLE STRIP
    JOINS THE STRIP PHASE LAYER (2026-10-11, strip phase plan phase 2,
    revision 3 — the Admiral's call 1: the strip's charge is a "tinted
    palette glow", no white flood; call 3: black at the room's dark point;
    and, binding, "i don't want to raise the white in the charge, or on the
    drop"). `Blackhole1d` puts `StripPhase` first in its bases and is in
    `fx.device_model.STRIP_PHASE_EFFECTS`, so the layer draws its phases.
    RETIRED from this module: `_phase_post` whole — the charge's white
    halo flood (a +235 grey added to every pixel near the ring, i.e. the
    whole strip), the lull's own mask at `LULL_FILL_PROGRESS` and its grey
    phosphor dot, and the drop's fade up from black over `DROP_RESET_S`
    (the burst fired on the mark and was hidden there); `CHARGE_HALO_W_*`,
    `LULL_FILL_PROGRESS` and the `phase`/`phase_progress` schema fields
    (the layer's schema carries them). KEPT, re-pointed: the forced
    formation (`CHARGE_SPAWN_RATE_MAX` 12 -> 24 blobs/s), tapering through
    the lull's approach and stopping — with the ambient spawn — at the
    layer's own dark point (`_strip_phase_lull`, never a progress fraction
    of its own); the drop burst on the phase's first frame, now sized by
    `drop_intensity` (`PHASE_BURST_N` 12 at 0 -> `PHASE_BURST_N_MAX` 36 at
    1, untold = full); NEW: a `PUNCH_BURST_N` (6) ring burst when a flare
    punches through the lull's dark. `STRIP_PHASE_ACTIVITY` scales
    spawn_rate/beat_burst/max_blobs and (0.6) base_speed. Two plumbing
    rules any effect with its own phase choreography needs to join:
    `_passive_config_updated` is overridden to run its own phase edge
    detection (every phase write is passive), and `config_updated` no
    longer calls super() (the bases loop already runs StripPhase's; a
    second pass would make a stale persisted phase a false edge). Off-phase
    frames are byte-identical to the module before this change (same seed —
    proven against the pinned pre-change file). Evidence: `scripts/
    check_blackhole_strip_phase.py` (run whole by `tests/
    test_blackhole_strip_phase.py`), `tests/test_blackhole_charge_lull.py`,
    `tests/test_drop_visible_onset.py` (with a red control on the old
    fade). Unverified against his live room.
73. `effects/phase_grammar.py` (NEW, SpotFX-authored) + `effects/twod.py`
    (`Twod.render` calls `_phase_grammar_post()` after `draw()` for an
    opted-in class; `DROP_SHOCK`/`SHOCK_DEBRIS_FATE`/`SHOCK_DEBRIS_BOOST`
    class attributes, `shock_rim()`, `_shock_begin()`) + opt-ins in
    `effects/{blackhole,orbits,sauron,eye,fish}.py`: THE DROP SHOCKWAVE
    and THE BREATH-HOLD (2026-10-11, the transitions-drop plan's phase 1,
    /home/javi/fleet-spotfx/data/transitions-drop-plan/report.md; the
    Admiral: the wave originates "from the permieter of the eye, not the
    center of the screen ... don't do the shockwave for fireworks", no
    white in the drop, and "a 0.4 s true black just before the drop, as a
    setting"). After the member's own draw, the base render max-composes a
    rim bloom, one wavefront born on the member's own eye (`shock_rim()`:
    Black Hole's horizon, Orbits' tether ring, the Fish's home ring,
    Sauron/Eye's iris), debris and a wall splash — all in the set's own
    colours — over the effect's frame, held dark ahead of the front
    (`drop_reveal`); and, in a lull told `lull_breath_at_s`/`lull_breath_s`,
    multiplies the frame to true black for the breath. Each member calls
    `_shock_begin()` where its own drop payoff fires (never on a silent
    watchdog release); Black Hole's payoff burst grows on a loud TOLD drop
    (`_burst_count`, never below PHASE_BURST_N; untold: PHASE_BURST_N).
    A class that does not opt in (`DROP_SHOCK = False`, Fireworks included)
    never reaches any of it; `drop_shock: 0` and no breath keys return
    before touching the frame. **Widened 2026-10-12** (the Admiral: a room
    switch, a per-scene switch and a minimum-energy floor, all SpotFX's —
    docs/agents/fx-effects.md "THREE SWITCHES DECIDE WHETHER A DROP PAINTS IT"): each
    opted-in class also registers `phase_grammar.shock_on_schema_fields()`
    and `SHOCK_ON_KEY` in `ADVANCED_KEYS`, and `Twod.render` gained a third
    way to skip the painter entirely — `phase_grammar.shock_on(self._config)`
    reading False — alongside `drop_shock: 0` and not opting in. Evidence:
    `scripts/check_drop_shockwave.py` (run by `tests/test_phase_grammar.py`),
    `tests/test_drop_shock_switches.py`. Unverified against his live room.
74. `effects/orbits1d.py`, `effects/fireworks1d.py`, `effects/blackhole1d.py`
    + `effects/strip_phase.py` (THE PARTICLE STRIPS' PLUMBING): THE ORBITS
    AND FIREWORKS STRIPS JOIN THE STRIP PHASE LAYER, AND THE THREE PARTICLE
    STRIPS' PHASE PLUMBING MOVES INTO IT (2026-10-11, strip phase plan
    phase 3, revision 3 — the Admiral's call 2: the Orbits strip's charge
    "swell and hold"; call 3: every lull black at the room's dark point
    except the Fireworks strip's rocket ember; and, binding, "i don't want
    to raise the white in the charge, or on the drop … more orbiting blobs,
    more fireworks, etc, to increase the perceived brightness"). Both
    strips put `StripPhase` first in their bases and are in
    `fx.device_model.STRIP_PHASE_EFFECTS`; their own `phase`/
    `phase_progress` schema fields are retired (the layer's carry them) and
    their `config_updated` no longer calls super(). THE FOLD: the edge
    detection, the orphan watchdog (`particle_handoff.phase_release_due`)
    and the drop's self-reset that each particle strip carried are gone
    from all three; the layer calls `_strip_phase_enter(phase, prev,
    released)` once per edge before render() (`released` = the watchdog let
    go of an orphaned build), and self-resets the phase key after the
    effect's own `STRIP_PHASE_DROP_S`. A member's own tunable defaults ride
    `STRIP_PHASE_DEFAULTS` + `strip_phase.tunable_fields()` /
    `registry_params(defaults)`. The Black Hole strip's looks did not
    change: at strip phase strength 0 it is byte-identical to the module
    before this change through a whole cycle and an orphaned lull's release;
    at strength 1 the charge's FIRST frame now gets that frame's activity
    (the old in-render edge rewrote its scaled counts for one frame).
    ORBITS STRIP: `CHARGE_PEAK_N` 10 -> 16 (particle_count's own max), the
    charge swells over `CHARGE_PEAK_AT` and HOLDS (it shed back to ONE blob
    by the charge's end); the lull's one blob collapses to the middle on the
    layer's own lull timing (`LULL_FALL_S`'s wall-clock fallback retired);
    the drop re-adds all 16 (each an implosion) and sheds back to his count
    when the drop settles; the fly-out runs on its own clock (`_fly`); a
    flare punch springs the collapsed blob back out along the punch's
    envelope with an own-colour implosion burst; on a phase the implosion
    pair is drawn from the SET (the set rotated by a third) instead of the
    hue wheel's ±120° — off-phase unchanged. ACTIVITY: base_speed 0.5,
    spin 0.5. FIREWORKS STRIP: `CHARGE_SLOW`/`CHARGE_SHORT` 0.55/0.4 -> 0;
    an UNCAPPED charge launch rate rising 0 -> `CHARGE_LAUNCH_RATE_MAX` (8/s)
    — his scene's max_blobs 6 clipped the ×6 launch multiplier to 3
    fireworks in flight; `DROP_TAIL_RATE` 8 -> 12 (the crystal's stays 8);
    `lull_ember` defaults to `LULL_EMBER` (0.12) on this effect, and the
    rockets' own dimming (`LULL_ROCKET_FADE`) is retired — the layer's fade
    is the one dimmer, so they cross the dark as 12% embers. A lull left any
    way but its drop now burns its rockets out (leaving it for a charge used
    to leave them stranded with an endless life). ACTIVITY: spawn_rate,
    beat_burst, burst_speed 0.3 — never max_blobs. Off-phase both strips are
    byte-identical to the modules before this change (same seeds). Evidence:
    `scripts/check_particle_strip_phase.py` (run whole by
    `tests/test_particle_strip_phase.py`; the pinned pre-change modules as
    red controls), `scripts/check_strip_phase.py`. Unverified against his
    live room.
75. `effects/orbits.py` (`p_om` SoA, the snapshot's `om`) + `effects/fish.py`
    (`PEEL_S`, `p_peel`, `_peel_age`, the curved backfill) +
    `effects/fireworks.py` (`_import_sparks`, `_program_field_velocity`) +
    `effects/sauron.py` / `effects/eye.py` (`program_rim`, `_lens_gain`,
    `_fade_up`, `snap["body_gain"]`) + NEW SpotFX-authored
    `effects/transition_cloud.py` (+ `transition_program.py`'s registry,
    stages and per-cell gain): THE PHASE-4 TRANSITION PROGRAMS (2026-10-11,
    transitions-drop plan phase 4) — LENSING / FOUNTAIN (Fireworks <-> Black
    Hole), FLAME LICK / IGNITION (Sauron or Eye <-> the particle effects),
    SHOAL BREAK / SHOALING (Fish <-> Orbits / Squiggles), UNRAVEL (Squiggles
    <-> Orbits / Fish) on #70's clock. The hooks are each inert outside a
    program: `p_om` is render-inert state; the PEEL engages only for a
    snapshot carrying `om`; `_import_sparks` only for a snapshot carrying
    `append` + `vx`; `_lens_gain` is 1.0 and `_fade_up` None unless a program
    set them; a snapshot without `body_gain` fades the eye's body up from
    0.25 exactly as before. Evidence: `tests/test_transition_programs_phase4.py`
    (real pipeline, fake clock: Lensing / Flame Lick hand-offs continuous
    into the Black Hole against a velocity-stripped control; Fountain sparks
    continuing in the Fireworks; the flame lick's exploding fraction; the
    Ignition rim rising with the fill and the eye fading up from the handed
    brightness; Shoal Break / Unravel ON the moving targets; Shoaling's fish
    starting on their blobs with the blobs' turning rate against a control
    without it; no white cell on a solid set). `effects/twod.py`'s #70
    hook now also calls `program.finish()` when a program raises, so a
    dropped program still puts back what it borrowed (IGNITION's slit
    width) and hands over at most once. Unverified against his live room.
76. `effects/blackhole.py` (`PUNCH_RUSH_N`, `_punch_step`, the punch reads
    in `_horizon_radius` / `_phase_halo` / `_phase_spawn_paused`, the
    swallowed-captive hold in the infall block) + `effects/squiggles.py`
    (`PUNCH_CHAINS`, `_punch_step`, `_spawn_punch`, `_lull_chain_count`,
    `_fizzle` choosing among the lull's own chains, the punch reads in
    `draw`) + `effects/pulse.py` (`_step_punch`, the lull branch of
    `_compose`) + `effects/lull_dark.py` (`FlarePunch`, `PUNCH_KEYS`,
    `PUNCH_TUNABLES`, `punch_schema_fields`, `punch_registry_params`) +
    `effects/strip_phase.py` (onto the shared `FlarePunch`, the poke's
    creation baseline now 0): A FLARE IN THE LULL'S DARK PUNCHES THROUGH ON
    THE CRYSTAL AND THE SINGLES (2026-10-11, strip phase plan phase 5 —
    `fx.device_model.FLARE_PUNCH_EFFECTS`). Every punch read is gated on an
    open punch (`_punch_level > 0`, only ever in a lull), and `_fizzle` draws
    the same random numbers when no punch chain exists, so with no punch the
    three render byte for byte what they did before. The strip layer's
    punch behaviour is unchanged (its tests pass untouched but for the two
    that pinned the strips-only SpotFX rule this phase widens); its creation
    baseline now remembers the poke as 0 (the key zeroed), so a stale
    persisted 1 can no longer swallow the next real poke. Evidence:
    `tests/test_flare_punch_crystal.py` (real pipeline, production
    ResponseEngine: all three light within the flare and are dark again
    ~1.4 s later, before the drop; "Flare punch" 0 and a strips-only SpotFX
    as red controls; a flare while darkening leaves the dark point; the
    no-punch lull byte-identical to the pinned pre-change modules) and
    `scripts/check_flare_punch_crystal.py` (the numbers). Unverified against
    his live room.
77. `effects/phase_grammar.py` (`breath_gain(..., floor=)`, the WHO
    BREATHES docstring section) + `effects/twod.py` (`BREATH_HOLD`,
    `BREATH_FLOOR`, read by `_phase_grammar_post`) + `effects/orbits.py`
    (`BREATH_FLOOR = BREATH_FLOOR_DIM`, 0.25) + `effects/fish.py`
    (`BREATH_HOLD = False`) + `effects/pulse.py` (the breath keys in its
    schema, `breath_gain` applied last in `_compose`'s lull branch) +
    `effects/orbits1d.py` (`LULL_EMBER` 0.2 as its own `lull_ember`
    default) + `effects/strip_phase.py` (`drop_shock_on` pushed and
    passive; the drop's wave and flood skipped when told False) +
    `device_model.py` (`DROP_SHOCK_TOLD_EFFECTS`, `BREATH_HOLD_EFFECTS`):
    THE ADMIRAL'S DROP FEEDBACK (2026-10-12) — "I want orbits and fish to
    specifically not go dark completely on the crystal or the strips. I do
    want it on pulse effect, though", "orbits should keep at least one dim
    blob", "stip shockwave, yes". Untold (no SpotFX) every key reads as
    before: no breath, `drop_shock_on` True. Behaviour that changes when
    told: the Fish no longer breathes, Orbits breathes to a dim floor,
    Pulse breathes to true black, the Orbits strip's lull dark is a 20%
    ember, and a strip told `drop_shock_on: False` draws no wave or flood
    (byte-identical to its drop at `drop_shockwave: 0`). Evidence:
    `tests/test_drop_feedback_1012.py` (real pipeline, production
    ResponseEngine, red controls), `tests/test_phase_grammar.py`
    (`scripts/check_drop_shockwave.breath_ok`),
    `tests/test_particle_strip_phase.py`. Unverified against his live room.
78. `utils.py` (`WLED._wled_request` refuses a json body carrying `bri`,
    `wled_brightness_refusal`, `WLEDBrightnessRefused`; `WLED.set_brightness`
    DELETED): A WLED'S MASTER BRIGHTNESS IS HOME ASSISTANT'S (2026-10-12, the
    Admiral: "Home assistant can set the WLED global brightness of any of
    these lights, and spectra doesn't touch that value";
    data/wled-bri-audit/report.md). `_wled_request` is the one transport
    every WLED JSON write in this fork goes through, so it refuses — before
    any request leaves — a body that would set `bri` at the top level or on
    a segment, raising `WLEDBrightnessRefused` (a ValueError, so every
    caller that already reads a transport failure as "not accepted" names
    it). `set_brightness` (#27, #34) had exactly one caller,
    `spectra/services/fixture_brightness.owned`, which took a dim fixture to
    full for a capture and put his level back; that module now only reads
    and warns. `get_brightness` stays (read only). Upstream LedFX never
    calls `set_brightness` either, so nothing upstream-shaped moved.
    `maxbri` ("Force max brightness", json/cfg `if.live.maxbri`) is refused
    the same way, anywhere in a json= or data= body: it stays off on his
    WLEDs (River's acceptance, 2026-10-12) so Home Assistant's brightness
    keeps scaling the realtime stream. That makes `flush_sync_settings`
    (which posts the whole read-back sync block, `maxbri` included) always
    refused — it already had no live caller (`set_wleds_sync_mode` is
    uncalled, `wled.py`'s flush is commented out as upstream's is), and
    `force_max_brightness` is never called.
    Evidence: `tests/test_wled_never_writes_bri.py` (the transport refusal,
    plus behavioural proofs through `flush_sync_settings` and the
    vendored, uncalled `Devices.set_wleds_sync_mode`, and through
    `house_fixtures`' real default transport).
79. `effects/radial.py` (`_lull_bands`, `_begin_snap`, `_drop_snap`,
    `splat_brighter`, `hue_gain`, `_shaped_radius`, `_shape_div`, the
    `_morph` state, `_refresh_palette` + `get_gradient_color_vectorized1d`,
    `_program_snapshot`, `_track_rotation`; schema: `lull_mode`,
    `lull_core_u`, `lull_piece_tau`, `drop_snap_gain`, `drop_snap_decay_s`,
    `shape_morph_s` and the told lull-dark / breath / drop-intensity /
    `drop_shock_on` keys) + `effects/transition_program.py` (`STAR_OUT`
    rows, `UNWIND`/`CLUSTER`, `ProgramSettings.bands_pieces` /
    `bands_hold_s` / `unwind`, and `capture` asking an outgoing effect's
    `_program_snapshot` before `_handoff_snapshot` and honouring a
    snapshot's own `rgb`) + `effects/transition_cloud.py` (`turn_about`,
    `UnwindProgram`, `ClusterProgram`, `ClusterFormer`) + `device_model.py`
    (radial in `LULL_DARK_EFFECTS`, `BREATH_HOLD_EFFECTS`,
    `DROP_INTENSITY_EFFECTS`, `DROP_SHOCK_TOLD_EFFECTS`): THE STAR PLAN
    (data/star-plan/report.md; the Admiral, 2026-10-13: "Use lull b, drop
    d 3", and on the transitions out of Star "great and approved"). A lull
    in `lull_mode` "bands" (the new default) cuts the picture from the rim
    inward and drops the passed cells as pieces into the core, black ON the
    shared dark point; the drop throws them back out with a hue-kept colour
    gain, withheld when SpotFX tells `drop_shock_on` False. An `edges`
    change on a live instance glides over `shape_morph_s`. A transition
    program out of Star releases its bands as pieces (`_program_snapshot`);
    the ordinary `_handoff_snapshot` is unchanged (empty pieces), so every
    crossfade adoption is byte-identical. Untold and outside a phase the
    frame is the vendored mapping byte for byte (`_star_phase_frame`
    returns it untouched); "implode" restores the vendored lull. Evidence:
    `tests/test_star_phases.py`, `tests/test_star_programs.py` (real
    pipeline: a real Melt strip under a real Radial,
    `tests/star_harness.py`), `scripts/check_star_phases.py` (the same rig,
    printed). Unverified against his live room.
80. `effects/radial.py` (`_program_bands`, `_program_theta`,
    `_program_polar`, `_program_band_u`, `_last_u`/`_last_angle` stored by
    `draw()`, `_implode_fade`, `_adopt_handoff` standing down while a
    program owns the arrival, `strip_phase.mark_radial_source` in `draw()`
    and `unmark_radial_source` in `deactivate()`; schema:
    `ring_reveal_front_s`) + `effects/transition_program.py` (`STAR_IN`,
    `STAR_FORM_AT`, `WIND`/`SPARK_RINGS`, FOUNTAIN's anchor into Star,
    `stages()` asking a class's `star_in_stage_fracs`) +
    `effects/transition_cloud.py` (`RingFormer`, `SparkRingsProgram`,
    `WindProgram`, `_Former.colour`, `CloudProgram.star_in_stage_fracs`,
    FOUNTAIN's post-spray flight) + `effects/strip_phase.py` (THE STRIP STAR
    READS: `mark_radial_source`/`unmark_radial_source`/`serving_radial`,
    `_sp_seen`/`_sp_skip`): INTO STAR (the Admiral, 2026-10-14: "Do rec on
    transitions"; "The strip used by the radial effect shouldn't do the
    lull, let the crystal mapping handle the lull, but the charge and drop
    should still happen"). Every particle effect into Star runs a program
    whose FORM is the RingFormer: the pieces glide onto Star's bands while
    a cell-paced front grows the star from the core, the last frame the
    plain star. A strip a Radial is reading skips its lull (no fade, no
    lull content, an ease back from the charge) and Star darkens its own
    lull on the dark point in both modes. A strip no Radial reads, and
    every switch with no program, are byte-identical to before. Evidence:
    `tests/test_star_into_programs.py`, `tests/test_star_strip_lull.py`
    (real pipeline, `tests/star_harness.py`). Unverified against his live
    room.
81. `effects/blackhole.py` (`Blackhole2d._spawn`): bh-infall-plan option D
    (2026-10-17, the Admiral: "just do option D"). `max_blobs` now gates
    only INFALLING blobs (`p_cap < 0` and not `p_nocap`) against the
    density cap — a horizon captive (`p_cap >= 0`) is already where it is
    going and no longer competes for `_spawn`'s room. Before, the captive
    queue alone (spawn rate × ~`horizon_hold + HORIZON_FADE_S` ≈ 3.6s
    hold+fade) could fill `max_blobs` under busy music, stalling fresh
    infall to zero for seconds — worst right after a scene transition INTO
    Black Hole, which lands the whole outgoing cloud onto the ring as
    captives in one frame (the `INFALL`/`ERUPTION` hand-off, deviation
    #70). `CAP` (1024) is unchanged as the hard buffer bound; the ring
    runs denser under busy music as a result (accepted trade-off, his own
    call — no separate captive budget was built). Evidence:
    `tests/test_blackhole_infall_through_transition.py` (a real Orbits→
    Black Hole transition and a steady-state run, both proven RED against
    the pre-fix accounting restored inline as the control).
82. `effects/transition_program.py` (`ProgramSettings`' six host-frame
    fields + `land_s`/`burst_open_s`/`graft_tau_s`, `turn_integrate`,
    `TransitionProgram.HOST_FRAME`/`OBJECT_CAP`/`_program_objects`/
    `raw_to_object`/`_birth_snapshot`/`_offer_birth`/`_birth_now`/
    `_birth_pids`, `begin()`'s birth offer, `program_class(settings)`,
    SHOALING's settings-aware anchor, `EruptionProgram._birth_hosts`/
    `_host_gather`) + `effects/transition_cloud.py` (`HostFormer`,
    `CloudProgram._host_frame` and its host-frame state, `_make_former`'s
    new branch, `_release_snapshot`'s `_rel_obj`, `ShoalBreakProgram`'s and
    `UnravelProgram`'s host frames, `ShoalBurstProgram`) +
    `effects/orbits.py` (`p_pid`/`p_resx`/`p_resy`/`p_resage`,
    `PARTICLE_MAX`, `_program_birth`/`_program_hosts`, the VELOCITY GRAFT
    in `draw()`, `_count_hold`, the pending-birth consumption) +
    `effects/fish.py` (`p_om` stored at the heading integration and
    published as the snapshot's `om`, `p_pid`, `_program_birth`/
    `_program_hosts`, `_count_hold`, the pending-birth consumption) +
    `effects/squiggles.py` (`_walk_span`/`_head_motion` and the
    `walk_vx`/`walk_vy`/`walk_om` snapshot keys BESIDE the unchanged
    `vx`/`vy`, `_step_smooth_head`/`_smooth_head`, `_program_birth`/
    `_program_hosts`, the pending-birth consumption): THE HOST FRAME, the
    shoal-burst plan (`/home/javi/fleet-spotfx/data/shoal-burst-plan/
    report.md`; the Admiral, 2026-10-17: "The burst particles continue
    generally moving as if the original object were still moving, like
    nothing happened, except it burst into particles ... Then, the new
    effect object matches initial conditions, and starts doing it's own
    motion, so it smoothly flows, and the particles recombine into the new
    object ... It should also match the particle count where applicable, so
    that 3 fish turn into 3 orbits"). In the SHOALING FAMILY a cloud piece
    is an OFFSET FROM A HOST — the incoming object its own parent became,
    born on that parent's position, velocity and turn rate — so its motion
    relative to what it is joining is bounded by the burst and the
    envelopes and has no term that grows with distance; the "zoom" of a
    Hermite to a stranger goes by construction. `HostFormer`'s docstring is
    the binding statement. Scope is the plan's TIER A plus the pair he
    named (his D1): fish/orbits/squiggles in any direction and the Black
    Hole's eruption into them; TIER B IS UNTOUCHED by his own ruling ("for
    scope, dont do B") and proven byte-identical against the branch's
    merge-base — every pair, the four out of Squiggles included, because
    the walk direction he asked to correct rides its own `walk_vx`/
    `walk_vy`/`walk_om` snapshot keys that only the host frame reads.
    `transition_burst_px = 0` reproduces today's
    orbits -> fish, and today's eruption, frame for frame. Measured against
    the merge-base in the same rig: the new objects are born 13.0 / 19.2 /
    13.3 px from the released ones -> 0.47 / 0.58 / 0.65 (fish -> orbits,
    squiggles -> orbits, squiggles -> fish), and into Squiggles there was
    nothing to be born on at all on the first frame -> 0.40-0.56; a piece's
    speed against the object it joins is 0.5-1.5 px/s, and the cloud turns
    104-178 degrees where it used to turn exactly 0. Evidence:
    `tests/test_shoal_burst.py` + `tests/shoal_burst_harness.py` +
    `tests/shoal_tier_b_driver.py` (real pipeline; a `git archive` of the
    merge-base as the before, a control run with the switch removed as the
    ground truth for what the parent was doing). Unverified against his
    live room.
83. `effects/fish.py` (SpotFX-authored, #21): THE WAKE'S COLOUR AND BLEND
    (2026-10-26; his report, "the fish scene gains a lot of white color,
    especially in rainbow effects when there is a lot going on. My guess is
    that the trails/ripples overlap and add to white. Perhaps add options
    to mix differently", and his answer to the plan, "I approve option A
    for the wake"; `/home/javi/fleet-spotfx/data/fish-swim-plan/
    report.md`, part 1). Two new registered schema keys. `wake_hue`
    (`own` default / `neighbour` / `opposite`, `WAKE_HUE_OFFSETS`) is how
    far along the gradient `_wake_palette` samples a real gradient's wake —
    the 2026-08-28 rule was always the half turn (`opposite`), which on a
    rainbow put the complementary colour under every fish; a solid palette
    is unchanged (own colour at `WAKE_SOLID_DIM`). `wake_blend` (`lighten`
    default / `under` / `add`, `WAKE_BLENDS`) is how the water (the wake
    plus the big fish) meets the bodies in the new `_composite`, now the
    ONE writer of `self.matrix` for the draw, `_fade_only` and
    `_draw_collapse`; the water goes in through `_hue_clip` for lighten
    and under. `opposite` + `add` is the old render bit for bit. Measured
    on his crystal's real cells with his real audio: busy rainbow arc white
    light 27.6% -> 12.2%, near-white drop cells (p90) 30 -> 4, 90.6% of the
    lit cells kept; calm arc 26.5% -> 8.0%; +0.004 ms a frame. Evidence:
    `scripts/check_fish_wake_blend.py` (the byte-identity against the
    pinned pre-change module over both arcs, and the acceptance bars) +
    `tests/test_fish_wake_blend.py`, `tests/fixtures/fish_wake/`.
    Unverified against his live room.
84. `effects/fish.py` (SpotFX-authored, #21): THE TAIL DRIVE (2026-10-26;
    his ask, "the fish could get more realism if their velocity bursts were
    more directly tied to their swimming motion, so a slow moving fish, or
    barely moving fish, would show it's tail swimming and that motion would
    visually propel the fish ... so we still get the good reactive
    movement, but also a more realistic swim", and the plan he approved,
    "tail-driven swimming with beats as strong as today";
    `/home/javi/fleet-spotfx/data/fish-swim-plan/report.md`, part 2). A new
    registered `tail_drive` (0..1, default 0) with `glide_drag` and
    `glide_below`, and five SoA arrays (`p_tamp`, `p_tf`, `p_tst`,
    `p_tph0`, `p_tkick`). With it on, the speed section's target WITHOUT
    the thrust pulse is an EFFORT; `_tail_drive_step` strokes or glides,
    eases the tail toward the stroke that effort asks for, pushes with the
    tail's current motion (thrust `K (A f)^2 2cos^2(tail tip)`, drag
    `d v^2 + l v`, `K flap_rate^2 = d + l`) and `_tail_drive_flap` draws
    that same size and rate. The swim burst, solo burst and big-fish flee
    keep their quickness (`TAIL_STIFF_MAX`). Scope is the thrust pulse's;
    no random numbers are drawn. `tail_drive = 0` enters none of it:
    kinematics and frames byte-identical to the pinned pre-change module
    over two real-audio arcs. Measured at 1: steady speed +0.04% / +0.05%
    (normal / loud), 60 s of Contra +0.69%; a beat's next-second distance
    +1.9% / +0.7% / +3.4% and peak +10.5-11.6% at three levels, the tail
    reaching half its rise 83-133 ms before the speed; at an effort of 0.5
    it glides 49.7% of the time with no speed rise starting in a glide; the
    swim burst's 300 ms dash -9.6% and on its trigger; the wall, burst
    bounds, avoidance, big-fish and searching-lull dispersal guards hold
    (the last re-runs `check_fish_disperse.py`'s own searching-lull
    measurement at `tail_drive=1`). Evidence:
    `scripts/check_fish_tail_drive.py` + `tests/test_fish_tail_drive.py`,
    `tests/fixtures/fish_swim/`. On for the music Fish scene only via
    `scripts/set_fish_tail_drive.py` (a deploy step). Unverified against
    his live room.
85. `effects/fish.py` (SpotFX-authored, #21): THE POND REST (2026-10-26;
    his ask, "at really low music levels, like when it's almost or
    completely quiet, the fish should almost come to a rest, with very
    sporadic short motions, like real fish in a pond", and the plan he
    approved, "a quiet pond rest with occasional darts", music Fish only,
    "'quiet' means the music's own level"; `/home/javi/fleet-spotfx/data/
    fish-swim-plan/report.md`, part 2b). A new registered `quiet_rest`
    (0..1, default 0) with `rest_calm_level` (0.66), `rest_full_level`
    (0.52) and `dart_every_s` (9), and three SoA arrays (`p_dart`, `p_dhd`,
    `p_dnext`). `audio_data_updated` records `volume()` (the absolute
    level, clipped to [0, 1]) and when; `rest_step` (a module function the
    library check shares) turns it into a rest level (a slow average
    enters, a fast one only wakes, no callback for 1 s is silence); a
    strong spike cuts it at once. At rest an ordinary swimmer's target
    falls to 3% of cruise (the lunge's share never scaled, nor a flee's,
    the swim burst's or a solo dash's: the rest runs after them), the tail
    drive's fins brake, the beat tracker's ticks are scaled by (1 - rest),
    and each fish keeps a dart clock on its own generator (spawned from the
    effect's, never drawn from it). Held at 0 through a charge, lull, drop, formed
    school, rush or crossfade. `quiet_rest = 0` enters none of it and never
    reads `volume()`: kinematics and frames byte-identical to the pinned
    pre-change module over two real-audio arcs at `tail_drive` 0 and 1.
    Measured on his crystal with his real audio (Contra's outro, 5 s of
    silence, Dopamine's opening; three seeds): through the fade's end and
    the gap 0.16-0.21x cruise (before: 1.01-1.02x), above 2x cruise 0.13-
    0.18 s after Dopamine's first hit, peaking 3.6-4.9x, the music before
    the fade unchanged; over 90 s of quiet a dart every 8.4 s per fish
    (never under 3 s), a 0.28 s push to 0.68x cruise, 0.78 body lengths,
    turning 38 degrees, resting at 0.02x between; a swim burst at full rest
    dashes 0.55 cruise-seconds (awake 0.81; resting its share too: 0.05) and
    a big fish finds no resting fish's middle on it (resting the flee too:
    219 and 158 frames); the tracker's 16 ticks in a drumless quiet passage
    lunge none (control: 16); 0.58% of song time at rest across 126 of his
    captured songs, inside the music in 2.
    Evidence: `scripts/check_fish_pond_rest.py` +
    `tests/test_fish_pond_rest.py`, `tests/fixtures/fish_swim/`. On for the
    music Fish scene only via `scripts/set_fish_pond_rest.py` (a deploy
    step). Unverified against his live room.
86. `effects/pre_drop.py` (NEW, SpotFX-authored) + `effects/phase_grammar.py`
    (`_breath_gain`): THE PRE-DROP (2026-10-26, predrop plan step 5,
    /home/javi/fleet-spotfx/data/predrop-plan/report.md §3.3-3.4). Some drops
    have a pre-drop (a spike or a vocal intro shortly before them); it is
    NOT a phase — it rides the LULL's own arm write as four told keys
    (`pre_drop_at_s`, `pre_drop_s`, `pre_drop_kind`, `pre_drop_look`), the
    lull_dark / lull_handoff / breath-hold way, told only to
    `fx.device_model.PRE_DROP_EFFECTS` members (empty at this step; step
    6, #87, adds Fireworks and Pulse; step 7, #88, Orbits and Black
    Hole; step 8, #89, the Fish, Star and Sauron; step 9, #90, the
    strips). The module
    holds the keys, their schema fields, `resolve_look` (an entry's "auto" /
    "same" / named choice against the effect's declared `pre_drop_looks`
    registry block) and `phase_clock`, one object per frame naming the
    phase's segment (`charge` / `approach` / `dark` / `breath` / `pre_drop`
    / `drop` / `none`) with its kind, look, fraction, first-frame edge and
    the time to the drop — read off keys effects already receive plus the
    four new ones, so adopting it changes nothing on its own. The one
    change to an existing module: a breath-hold black that ends exactly on
    a told pre-drop lifts ON it instead of holding `BREATH_OVERRUN_S` past
    its end (the pre-drop is on the effect's own clock and cannot be lost);
    with no pre-drop told the breath is byte-identical. Evidence:
    `tests/test_pre_drop_engine.py` (the helpers, the breath),
    `tests/test_pre_drop_arm_identity.py` (with the set empty every arm
    write over his 14 real scenes equals the pre-engine golden),
    `tests/test_pre_drop_watchdog.py` (every phase effect as a stub member:
    no orphan release before the drop). Unverified against his live room.
87. `effects/fireworks.py` + `effects/pulse.py` (SpotFX-authored, #86's
    first members): THE PRE-DROP LOOKS (2026-10-27, predrop plan step 6,
    report §3.5). `fx.device_model.PRE_DROP_EFFECTS` is `{fireworks,
    pulse}` and both declare `pre_drop_looks` in config/effect_params.json.
    FIREWORKS ("rockets", both kinds): a lull TOLD a pre-drop launches no
    rockets at its start, so it stays dark while what flew before it fades;
    on the breath's first frame every particle and the trail are cleared
    and a flare landing in the breath is swallowed (true black); on the
    pre-drop the SAME rocket ring (`_launch_rockets`) fires and flies the
    pre-drop-to-drop gap on the effect's own clock (`pre_drop.phase_clock`),
    losing `pre_drop_rocket_fade(gap)` of its brightness (0.3125/s, capped
    at `LULL_ROCKET_FADE`, so a long flight dims like today's), and
    `_rocket_payoff` bursts it on the drop unchanged. Fireworks is no
    breath-hold effect, so its schema also takes the breath keys, told only
    on a lull that plays a pre-drop. PULSE ("burst" for a spike, "swell"
    for a vocal intro): the lull's fade, dark point and breath are measured
    to the pre-drop (SpotFX's arm); on it the burst holds full for
    `PRE_DROP_PEAK_S` then fades fast to black, the swell rises to
    `PRE_DROP_SWELL_TOP`, and the DARK SPAN (`pre_drop_dark_s`: a quarter
    of the gap, 0.1-0.5 s) is held black the way the breath is, released
    `BREATH_OVERRUN_S` past the drop if it never comes; the rise spends the
    flash budget once a lull, like a hit, and the output guard still holds
    the delivered light. Every new branch returns before touching state
    when nothing is told, so an untold lull is today's. Evidence:
    `tests/test_pre_drop_looks.py` (both effects untold against their
    pinned pre-look modules frame for frame, the looks' timing on the real
    pipeline with the engine's own lull arm, flares and punches in the
    black, the flash budget; rig `tests/pre_drop_look_harness.py`),
    `tests/test_pre_drop_arm_identity.py` (members' arms are the golden
    plus the told keys), storyboards `scripts/render_predrop_storyboards.py`
    -> `docs/evidence/predrop-storyboards/`. Unverified against his live
    room.
88. `effects/orbits.py` + `effects/blackhole.py` (SpotFX-authored, #86's
    step-7 members): THE PRE-DROP LOOKS, continued (2026-10-27, predrop
    plan step 7, report §3.5; Orbits approved in step 6, shipped one PR
    later so each look stayed separately reviewable).
    `fx.device_model.PRE_DROP_EFFECTS` is `{fireworks, pulse, orbits,
    blackhole}`; both declare one look for both kinds in
    config/effect_params.json. ORBITS ("jitter", his "make it jitter like
    it's full of energy and is about to burst ... grow in size as it does
    slightly"): on a lull TOLD a pre-drop, `_pre_drop_gain` multiplies the
    output so that, with the base render's breath (`Twod.render`, floored
    at `BREATH_FLOOR`), the frame gain is ONE curve — smoothstepping from
    full to `BREATH_FLOOR_DIM` by the breath's start, held there through it
    (never black, never dimmed twice), full again on the pre-drop; on the
    pre-drop the blob skips the lull's shrink and grows
    `PRE_DROP_GROW_FROM` -> `PRE_DROP_GROW_TO` (2.0x -> 2.6x) over the gap
    while its render position jitters (a fresh `self._rng` offset every
    1/`PRE_DROP_JITTER_HZ` s, 0.4 -> 1.8 px, `frac ** 1.3`), its trail cut
    to `PRE_DROP_TRAIL_KEEP` each frame (a crisp twitch); kept blobs
    (`lull_keep`) share the offset. BLACK HOLE ("ring", idea 1, his "do
    idea 1 on the black hole"): the dark point and breath come from the
    arm (measured to the pre-drop), so the hex is dark and then black; on
    the pre-drop `_pre_drop_ring` max-composes a ring over the black disc,
    falling from the horizon's own fill top (`HEX_FILL_RADIUS +
    LULL_FILL_MARGIN`) to the centre on the drop, eased out
    (`1 - (1 - frac)^2`), `PRE_DROP_RING_W` wide, brightening from
    `PRE_DROP_RING_GAIN0` to full, coloured round the set by angle
    (`get_gradient_color_vectorized1d`, so the colour fade across the
    pre-drop shows in it); the drop's burst follows unchanged. Every new
    branch returns before touching state (or the rng) when nothing is
    told, so an untold lull is today's. Evidence:
    `tests/test_pre_drop_looks.py` (both untold against their modules at
    the step-7 base frame for frame; the one-curve gain, never black in
    the breath, the jitter's rise and cadence, the growth; black through
    the breath, the ring's fall from the hex edge to the centre, its
    colours, no white; the light over the lull: below today's for Black
    Hole at every gap and for Orbits at the plan's 0.8 s, Orbits +1% at a
    2 s spike and +14% at a 3.3 s vocal intro, named and bounded at
    +20%), storyboards `scripts/render_predrop_storyboards.py` ->
    `docs/evidence/predrop-storyboards/`. Unverified against his live
    room.
89. `effects/fish.py` + `effects/radial.py` + `effects/sauron.py`
    (SpotFX-authored, #86's step-8 members; `effects/orbits.py` reuses the
    frame's own `grow` for its jitter's gate, no change in behaviour): THE
    PRE-DROP LOOKS, continued (2026-10-27, predrop plan step 8, report §3.5,
    his approval "do all recs, except the star predrop should grow from the
    center as it spins"). `fx.device_model.PRE_DROP_EFFECTS` adds `fish`,
    `radial` and `sauron`, each declaring one look for both kinds in
    config/effect_params.json. FISH ("dart"): told a pre-drop, the searching
    lull is measured to it (`_lull_clock`: the keep mark is half the way to
    it, the search's legs end on it); on the pre-drop `_pre_drop_dart`
    overwrites the keepers' `_keep` targets — a dart to each keeper's place
    at the centre of view (speed sized to arrive in `PRE_DROP_DART_S`), then
    a tight coil round it (`PRE_DROP_COIL_*`), the head's look quivering
    harder toward the drop — and carries `turn`, by which draw() divides the
    keepers' turn clamp (no config write). Never dark (BREATH_HOLD False).
    STAR ("outline"): the dark point and breath come from the arm, so the
    panel is black before the pre-drop; on it `_pre_drop_outline` draws a
    band in Radial's own shape (`_shaped_radius`) at a shaped radius growing
    from 0 to `PRE_DROP_OUTLINE_R` x the panel height (`1 - (1 - frac)^2`),
    turning with Star plus its own spin-up (`PRE_DROP_SPIN_FROM` -> `_TO`),
    dim, coloured round the set by angle from the cached palette, composed
    brighter-wins; a falling lull piece keeps its palette position (`g`)
    and, after a pre-drop that played (`_pd_seen`), `_drop_snap` recolours
    the pieces from the live palette every frame (`_palette_full`,
    nearest_set_grad's own arithmetic) — the plan's 2.2, "Star re-samples
    its palette as the colour fades". WIDENED 2026-10-28 (the Admiral:
    "yes, the star should change color"): a drop with no pre-drop used to
    keep today's colours while every other light switched, because there
    is no pre-drop clock to tell Star the change landed — `fx/effects/
    drop_colour_resample.py` (`drop_color_landed`, told on every drop arm
    to `fx.device_model.DROP_COLOUR_RESAMPLE_EFFECTS`, radial only) carries
    `ResponseEngine.on_event`'s own drop-colour claim instead, so
    `_begin_snap` re-samples whenever EITHER signal says the colour moved.
    A held change never claims, so the told key reads False and the
    pieces keep their stored colours unchanged. SAURON ("glare"):
    on the pre-drop the lids part over `PRE_DROP_PART_S` to
    `PRE_DROP_LID_OPEN_TO` (Eye's lid pause, on the iris's edge), the
    flames' reach is held to `PRE_DROP_FLAMES` (`_flames(held=)`) and the
    sky skipped, the eye at `PRE_DROP_GLARE` (0.20 -> 0.36, the plan's
    "dimmer setting"; its prototype 0.35 -> 0.60), and a drop after the
    glare (`_pd_glare`) opens the lids from it without the half-open slam.
    Every new branch returns before touching state (or an rng) when nothing
    is told, so an untold lull is today's. Evidence:
    `tests/test_pre_drop_looks.py` (all three untold against their modules
    at the step-8 base frame for frame — Star through `star_run`, beside the
    strip it samples; the Fish's lull ending on the pre-drop, the dart, the
    coil, the quiver, never dark, its light within the plan's named +4%;
    Star black through the breath, the outline growing from a dot to full
    size while it spins up, the set's colours, no white, the drop's pieces
    in the new set with today's module as the red control; Sauron black
    through the breath, the lids parting and holding, the flames held down,
    brightening, the drop without a slam; Star's and Sauron's light below
    today's at every gap), storyboards `scripts/render_predrop_storyboards.py`
    -> `docs/evidence/predrop-storyboards/`. Unverified against his live
    room.
90. `effects/strip_phase.py` + `effects/fireworks1d.py` (SpotFX-authored,
    #86's step-9 members — every `STRIP_PHASE_EFFECTS` effect): THE PRE-DROP
    LOOKS, the strips (2026-10-27, predrop plan step 9, report §3.5, his
    approval "for the strips, do the twinkle, but make the twinkles max
    brightness match the effect brightness (don't dim, just use twinkle to
    "dim")"). `fx.device_model.PRE_DROP_EFFECTS` adds `STRIP_PHASE_EFFECTS`,
    each declaring one look for both kinds in config/effect_params.json. The
    LAYER takes the four told keys and the breath told with them as PUSHED
    (passive) keys and schema fields, runs a pre-drop clock on its own lull
    clock (`_sp_pd_clk`, `_strip_phase_pre_drop()`), and on a lull told its
    look `twinkle` (Melt, Power, the Black Hole and Orbits strips) draws THE
    TWINKLE from the pre-drop to the drop: per-pixel levels (`_sp_tw`) born
    at `PRE_DROP_TWINKLE_RATE` per pixel per second (0.4 -> 0.8, scaled by
    min(1, `strip_phase_strength`)) from its own generator, each starting at
    1 and fading over `PRE_DROP_TWINKLE_TAU_S`, painted after the lull's
    fade as the set's colours x the effect's own brightness, brighter-wins
    (`StripFrame.twinkle`; THE ORDER: ... -> x fade -> twinkle -> punch fill
    -> white guard). `_strip_phase_pre_drop_lift()` (default False) lets an
    effect lift the lull's fade for the gap. THE FIREWORKS STRIP
    ("rockets", the crystal's idea): a told lull launches no rockets at its
    start; `_pre_drop_step` makes the breath true black (particles and trail
    cleared on its first frame, a flare burst in it swallowed) and fires the
    two rockets from the strip's ends on the pre-drop, guided over the gap by
    the layer's clock and dimming by `pre_drop_rocket_fade` (the crystal's
    0.3125/s, capped at 0.75), the layer's 12% ember lifted for them; they
    burst on the drop (`_rocket_payoff`, unchanged). A strip the Radial
    reads skips its lull, so it gets neither — but, a member now, that
    skipped lull's ease back to neutral is measured to the pre-drop (Star's
    own dark point), which moves Melt's pattern under Star's told drop
    bloom. Every new branch returns before touching state (or an rng) when
    nothing is told, so an untold lull is today's. Evidence:
    `tests/test_pre_drop_looks.py` (every strip untold against itself AND
    the layer at the step-9 base, frame for frame — `load_pinned_strip`;
    a twinkle strip its own lull up to the pre-drop, each twinkle at the
    set's colour x the effect's brightness, sparse and thickening, never
    white, none at strength 0, none on the strip Star reads; the Fireworks
    strip dark until the pre-drop, black through the breath, its rockets
    from the ends, bright, bursting on the drop; every strip's light over
    the lull below today's at every gap), storyboards
    `scripts/render_predrop_storyboards.py` -> `docs/evidence/
    predrop-storyboards/strip_*`. Unverified against his live room.

91. `effects/radial.py` (SpotFX-authored on top of #22/#62): THE STAR IMPROVE
    PLAN (2026-11-12, data/star-improve-plan/plan.md; the Admiral: "spin
    from the beginning ... cap the max speed ... to 70% of what it is now,
    but it shouldn't slow down at lower speeds ... the amount of star should
    dynamically change with the music ... -.2 to +.4 ... I want it to go
    through 0"). `_govern_rotation` (draw) measures each frame's TOTAL
    advance — audio spin, base floor and charge spin-up together, summed
    exactly into `_frame_adv` by each writer as it adds its own signed
    revolutions, and drained (never reduced mod 1, so it reads correctly
    however large) once per governed frame — scales it by
    smoothstep(active_s / `spin_ease_in_s`) (new param, effect default 0 =
    byte-identical; STAR's entry 1.0) and clamps it at `ROTATION_CAP_REV_S`
    = 0.7 x 6.0 x ROTATION_SPEED_SCALE = 3.36 rev/s (identity below;
    re-expressed per rendered frame by the spin smooth plan and halved
    again by #106).
    `_star_wave_step` (draw) overrides `self.star` per frame with a cosine
    between `star_wave_lo`/`_hi` (new params; STAR -0.2..+0.4, through
    flat = 0; the SHAPE of that sway became a param in #106) whose period
    runs `star_wave_period_slow_s` -> `_fast_s` by
    the new pushed `energy` key (the pulse feed, `fx.device_model.
    ENERGY_FED_EFFECTS` / `ENERGY_ONLY_EFFECTS`); phase integrated, starting
    at the fired `star`; the stored `star` is never rewritten; `star_wave`
    off (the default) is today. No vendored line changed; the new code
    returns before touching state when its params are at their defaults.
    Evidence: `tests/test_star_improve.py`. The fire-time half of the ask
    is in `spectra/services/binding_resolver.py` (a sign flip is never
    applied to a param with `lo >= 0`).

92. `effects/melt.py` (vendored Melt, one addition): `dark_floor` (0..0.9,
    default 0 = byte-identical) — after the vendored sine chain, the value
    below the floor is cut to black and the rest re-stretched to 0..1,
    before the strip phase layer's output stage. The star improve plan's
    "more dark blobs" (STAR's Strips entry carries 0.5; measured 61% of a
    560-px strip lit -> 33%). Evidence: `tests/test_star_improve.py`.

93. `devices/__init__.py` (the base Device): `pixel_map` (CONFIG_SCHEMA,
    default []) — a per-LED lookup applied in `assemble_frame` after
    `center_offset`: physical LED i shows effect pixel pixel_map[i], for
    EVERY effect the device shows; a map of the wrong length or with an
    index out of range is ignored (one warning). Built for his TV
    backlight by `scripts/tv_ring_pixel_map.py` from the strip's real LED
    geometry (`config/tv_backlight_layout.json`, HyperHDR's layout read off
    the strip's Pi): each LED shows the strip pixel at its ANGLE about the
    screen centre, so the TV turns round like a copy-mapped sconce ring
    (the star improve plan; his "make it work more radially, like the
    other round strips"). Empty = today. Evidence: `tests/test_star_improve.py`.

94. `effects/radial.py` (SpotFX-authored on top of #91): THE SPIN SMOOTH
    PLAN (2026-11-12, data/star-spin-smooth/plan.md; the Admiral: "too
    jerky in it's spin especially on big bass hits. the burst speed is too
    fast and fades too fast ... hard to tell it moved. We need to cap the
    burst speed ... it shouldn't be jerky, but it should be dynamic";
    "snappier at higher energies and lazier at low energies. do 18 degrees
    per frame for now"). `ROTATION_CAP_REV_S` (3.36 rev/s) is replaced by
    `ROTATION_CAP_DEG_FRAME` = 18 deg per RENDERED frame, any dt — the
    crystal renders at 30 fps against a 60 Hz audio callback, so the rate
    cap was 40 deg per frame, past the 180/edges aliasing limit.
    `_govern_rotation` gains a release between the ease and the clamp: a
    unity-gain one-pole on the per-frame advance (total turn preserved),
    `tau` = new params `spin_release_low_s` at pushed `energy` 0 ->
    `spin_release_high_s` at 1, linear (`_spin_release_s`); state
    `_spin_lp`. Both default 0 = bypass, today to the frame (every other
    Radial scene byte-identical); STAR's entry carries 0.45 / 0.2
    (`scripts/star_spin_smooth_scene_data.py`). No vendored line changed.
    Evidence: `tests/test_star_spin_smooth.py`.


95. `effects/radial.py` (SpotFX-authored on top of #91/#94) + `effects/
    word_shapes.py` / `word_shape_keys.py` (NEW, SpotFX-authored, Word
    Shapes rows W0.1/W0.3): WORD SHAPES ON STAR (row W1.6, 2026-11-15; the
    Admiral: "STAR: change the radial shape so it matches the shape if
    possible", Q7 A "include — the outline morphs into the shape, the spin
    eases to a stop so the shape stands upright, resumes on release"). A
    sung word's shape is a THIRD angle DIVISOR in the harmonic blend the
    shape morph (#22's `shape_morph_s`) already ran: `div_shape(psi) =
    SIZE x polar(theta_n) / (max_radius x k(psi))`, read at the SCREEN
    angle so the polygon turns under it and the shape stands upright, with
    `SIZE` the new `word_shape_size` param (0.62, the only registered one;
    the six `word_shape_*` told keys ride only the Words band's write).
    `_word_shape_shaped` is the per-cell field (cached per shape and size),
    `_word_shape_div` the same law in angles, which `_shape_div(phi,
    theta)` feeds so a lull piece and a transition program ride the shape
    too. Because `u` keeps rising past the outline and the strip repeats, a
    soft CUT sweeps inward to `u = 1` (feather `WORD_SHAPE_EDGE_U` 0.09 u,
    about one cell pitch), paced by CELLS and falling GEOMETRICALLY —
    `u_cut` is the `share ** m` quantile of the frame's own `u` field (both
    halves measured: a radius-paced or an even-share cut spent 15-22% of
    the lit cells in one frame). `_govern_rotation` scales the whole
    governed advance by `1 - m` after the #94 release and before the clamp,
    so the turn is exactly zero through the hold and resumes from the music
    on the release — unless a phase is armed, which takes the governor
    back; `_star_wave_step` holds the wave by freezing `_wave_phase`; an
    `edges` change arriving mid-shape is deferred to the release
    (`_shape_edges_defer`). `fx.device_model.WORD_SHAPE_EFFECTS` gains
    `radial`. Untold (no keys, a cleared write, an older SpotFX, a LedFX UI
    scrub) every line returns before touching state and the effect renders
    byte for byte what it rendered before — proven against the PINNED
    module hosted beside today's on the same strip. No vendored line
    changed. Evidence: `scripts/check_star_word_shape.py`,
    `tests/test_star_word_shape.py`.

96. `effects/fireworks.py` (SpotFX-authored on top of #15/#17/#64/#87):
    WORD SHAPES ON FIREWORKS — THE SHAPED PAYOFF BURST (row W1.2,
    2026-11-16; the Admiral: "Fireworks: have a flare style firework (so
    the ones that are bigger) explode into the given shape and hang longer
    than the others. It should form a slightly more solid outline than the
    filling, but it also needs to still appear random", Q9 A "one big
    centred shaped burst per word, ~70% of sparks on the outline, hanging
    about twice as long, bigger at higher Energy"). ONE burst per told word
    off the SEQ edge (`burst_rockets`' own edge-detect and
    creation-baseline rules, #15), `word_shape_sparks_quiet`..`_loud` (60 to
    100) sparks by the word's Energy, `word_shape_outline_share` (0.70) of
    them aimed along `shape.at(s)` BY ARC LENGTH with +/- half a cell of
    radial jitter and the rest inside at a depth drawn uniformly BY AREA —
    nothing on a lattice, his own "it also needs to still appear random".
    **Every spark's launch velocity is SOLVED from this effect's own drag**:
    the draw integrates `x += v*dt` then `v *= 0.5**(dt/hl)`, so one unit of
    launch speed covers `dt*(1-decel**m)/(1-decel)` over `m` frames and
    dividing the target by it lands the spark on it the frame the form ends
    — the word (measured arrival error 0.000 cell pitches, every spark,
    both forms, all three shapes). A second damper (`WORD_SHAPE_HANG_HL_S`
    0.05 s, flagged sparks only) then holds them where they arrived, each
    twinkling off its OWN POSITION, and they fade spark by spark over the
    release on their own `p_life` (`p_wfade`, a new SoA array carrying both
    the flag and that spark's fade window, so a second word can never
    retime the first's fade-out). Uncapped (`p_nocap`) and purely additive:
    the scene's rockets, beat bursts and drop tail never pause and
    `_capacity()` is unchanged across the edge. The render is UNCHANGED —
    one pass over every particle, as always; see the note below on the one
    section-6 bar this row does not reach and why the per-frame composite
    is not the lever. Colours come off a 0.15 SLICE of the gradient read by
    the spark's angle from a per-burst random offset rather than the whole
    gradient, because sparks from opposite ends of a rainbow desaturate
    each other where they overlap at his blob size (the shape ALONE then
    lights no white cell at all, measured at Energy 1.0 for all three
    shapes). Four registered params
    (`word_shape_size` 0.62, `word_shape_outline_share` 0.70,
    `word_shape_sparks_quiet` 60, `word_shape_sparks_loud` 100 — **#101
    raised the two spark counts to 90/150, gave the effect a 2.0 s minimum
    form and made its launches HUSH around a told shape**); the six
    told keys ride only the Words band's write.
    `fx.device_model.WORD_SHAPE_EFFECTS` gains `fireworks` —
    `fireworks1d` deliberately gets NOTHING, there being nowhere to draw a
    shape on one line. Untold (no keys, a cleared write, an older SpotFX, a
    LedFX UI scrub) every branch returns before touching state and the
    single-pass render takes no mask at all, so the effect renders byte for
    byte what it rendered before — proven against the PINNED module hosted
    beside today's over 320 busy and 320 quiet frames on his real mask. No
    vendored line changed. Evidence:
    `scripts/check_fireworks_word_shape.py`,
    `tests/test_fireworks_word_shape.py`.

    ONE SECTION-6 BAR THIS ROW DOES NOT REACH, and what was measured about
    it. "No whiter than the effect's own busy frames today": the shape
    ALONE lights no white-ish cell, but over a LIVE show 1.74-2.01% of the
    lit cells read washed out at the worst frame against the room's own
    0.62% — about ten cells of 976 while the shape hangs. THE PER-FRAME
    COMPOSITE IS NOT THE CAUSE: summing, a per-channel `np.maximum` and a
    per-cell winner-takes-all over two frames (the shaped sparks' own and
    the room's) all give the heart the SAME 1.74% and differ by at most
    0.23 points on the diamond, so the two-pass version was measured and
    NOT kept (it cost +0.2-0.4 ms p50 for that). The cause is structural:
    `self.trail` is a channel-wise MAX over time, so a cell holding the
    shape's hue and a burst's hue from a neighbouring frame has all three
    channels high whatever the per-frame arithmetic. Nor is the trail
    length a lever in the other direction — shortening it (`trail_decay`
    0.27 -> 0.0) RAISES the share to 2.95-3.63%, because the room's own lit
    cells vanish from the denominator faster than the washed-out ones do.
    The remaining levers are the Admiral's, not a build row's: accept it
    (it is the comet trail doing to a standing shape what it already does
    wherever two of this effect's fireworks share a cell), or change how
    this effect trails, which is its look. Measured by
    `scripts/check_fireworks_word_shape.py`, pinned by
    `tests/test_fireworks_word_shape.py::
    test_the_live_show_white_is_recorded_above_the_plans_letter`.
97. `effects/orbits.py` (SpotFX-authored on top of #82/#88) + `effects/
    word_shapes.py` / `word_shape_keys.py` (NEW, SpotFX-authored, Word
    Shapes rows W0.1/W0.3): WORD SHAPES ON ORBITS (row W1.3, 2026-11-16;
    the Admiral: "Orbits: if there are few and they are large, they can
    change shape from circles to the shape. If there are a lot, they can
    move in a path together that forms the shape", and "for particles that
    flow to move in that shape, like fish and orbits, they need to smoothly
    accelerate and not have sudden velocity shifts"; Q10 A made the
    threshold a setting, P1 A decided the few-blob case — the tethers
    gather so the blobs trace ONE shape). TWO MODES, LATCHED at the edge
    from the live blob count (`_word_shape_latch`, `<= word_shape_few`) and
    held for the whole shape: his scene drives `particle_count` 1-8 by
    Energy, so without the latch a rising Energy would flip three blobs
    tracing one heart into eight beads on it mid-word. FEW blends each
    blob's position by the envelope between its ordinary point and
    `SIZE x at(walk + slot)` — the outline BY ARC LENGTH at the blob's own
    orbit rate — while the tether ring itself scales by `1 - m`; the walk
    is anchored at the edge to the blob's own EVEN slot (`p_ws0`, a new SoA
    array), without which three random spawn phases trace one third of the
    heart between them (58% of the outline against 85-99%, measured over
    five seeds). MANY blends slot `k`'s tether to `SIZE x at(ring_phase +
    k/n)`, so the beads circulate at the ring's own speed evenly spaced by
    the slots, each orbit shrunk to `word_shape_wobble` of itself and
    `tether_scatter` blended out. Both are POSITION blends on the
    envelope's smoothstep: Orbits is position-driven, so there is no
    velocity state to graft a shape onto (#82's VELOCITY GRAFT's own
    reason) and continuity is a property of the blend. `SIZE` is
    `word_shape_size / radius_scale` (`_word_shape_scale`) because this
    effect's `sx`/`sy` carry `radius_scale`, so 1.0 here is 1.8 panel
    half-heights — undivided, a heart at 0.62 drew at 1.12 of the panel and
    spilled off three sides. The comet trail's PER-FRAME DECAY (never its
    half-life, which the decay is hyperbolic in) is blended toward a
    `WORD_SHAPE_TRAIL_S` 0.9 s longer half-life, so the trails draw the
    outline's edge and come back to today's with no step. Three registered
    params (`word_shape_size` 0.62, `word_shape_few` 3,
    `word_shape_wobble` 0.15); the six `word_shape_*` told keys ride only
    the Words band's write. The blend is applied to the REST geometry
    before the phase math composes onto the same expressions, so the drop's
    ejecta, the drop Shockwave, the pre-drop's jitter and the lull's fall
    keep their precedence; a phase ARRIVING mid-shape releases the shape
    from its own fraction (`_inv_smoothstep`, which every edge uses so
    nothing snaps). `fx.device_model.WORD_SHAPE_EFFECTS` gains `orbits` —
    the 2-D Matrix effect only, since `orbits1d` has no outline to draw a
    shape on. Untold (no keys, a cleared write, an older SpotFX, a LedFX UI
    scrub) every branch returns before touching state and the effect
    renders byte for byte what it rendered before — proven against the
    PINNED module hosted beside today's over 300 frames of quiet and of
    busy audio. No vendored line changed. Evidence:
    `scripts/check_orbits_word_shape.py`,
    `tests/test_orbits_word_shape.py`.


98. `effects/blackhole.py` (SpotFX-authored on top of #12/#38/#61/#88):
    WORD SHAPES, THE EVENT HORIZON TAKES THE SHAPE (Word Shapes plan row
    W1.1, approved 2026-11-15; the Admiral: "Black hole: The event horizon
    shape changes to match the shape. The particles in the event horizon
    flow around in this shape, as the event horizon beats to the music").
    ONE change, and everything else reads it: the event-horizon radius
    becomes a RADIUS PER ANGLE. `_horizon_radius` splits into
    `_horizon_rest()` (the ring's baseline times the breathing, today's
    float) and `_horizon_phase(base)` (the charge/lull/drop math, expressed
    exactly as before so a scalar returns the identical float); the shaped
    path runs the SAME `_horizon_phase` on `_horizon_rest_at(theta)` =
    `(1 - m) * horizon_scale + m * word_shape_size * shape.polar(theta)`
    plus `_word_shape_breath()`, with `m` the form fraction from
    `fx/effects/word_shape_keys.py`'s envelope, LIFTED off whatever fraction
    the outline is already at so a second word mid-release does not snap.
    The capture pin (`_horizon_radius_at(th0)` per blob), the black disc and
    halo (`_horizon_radius_grid()`, a cached per-cell polar lookup), the
    ring's speed (`_horizon_ref_radius()`, with the angular rate scaled
    `ref / r(theta)` so the LINEAR speed round the outline is constant) and
    the eruption ring in `_spawn`/`_erupt_burst` all read it.
    Two MEASURED departures from the plan's wording, both because the row's
    own gates say the outline must BE the told shape: the breathing is
    ADDITIVE and capped at half a cell (a multiplier on a 3x radius is 3x
    the swell — the heart stood 12% wide of its size and the clarity bar
    measured almost nothing), and the black disc stops 1.5 cell pitches
    inside the outline (`WORD_SHAPE_DISC_PITCHES`) outside a phase, 0.01
    inside one (a 1.5-pitch inset at the lull's fill top leaves the hexagon's
    outermost vertices lit). `word_shape_size` (0.62, 0.3-0.9) is the one new
    registered param; the six told keys ride only the Word Shape kind's
    write. `blackhole1d` gets nothing — a shape has no meaning on a strip.
    Untold (`told()` None) the module renders byte for byte what it rendered
    at `5db75fe6`, proven against the pinned module over 320 frames of busy
    and of quiet audio. Evidence: `tests/test_blackhole_word_shape.py`,
    `scripts/check_blackhole_word_shape.py`;
    `.claude/skills/blackhole-effect/SKILL.md`'s "WORD SHAPES" section is
    the binding record of the measurements and the precedence table.

99. `effects/fish.py` (SpotFX-authored, #21, on top of #39/#40/#55/#65/#83/
    #84/#85) + `effects/word_shapes.py` / `word_shape_keys.py` (#95's, Word
    Shapes rows W0.1/W0.3): WORD SHAPES ON THE FISH (row W1.4, 2026-11-15;
    the Admiral: "Fish: similar to orbits", "they need to smoothly
    accelerate and not have sudden velocity shifts", and on the first
    design "the fish didn't seem to be sufficiently making the outline. We
    may need to boost the trail brightness and lower decay briefly to get
    it to show better. They also may need to more tightly flow"; P2 A
    approved: with FEW fish the water keeps a trace of the loop while the
    fish swim it). A sung word's shape becomes a PROCESSION along the
    outline: the fish turn onto it nose to tail, circle it for the phrase
    and peel away.
    It is a BLEND ON THE REST GEOMETRY, never a new mode — a shaped fish is
    an ordinary swimmer (mode < 2) with the loop's own steer (`WS_SEEK_W`)
    summed into the same desired-heading vector every other term lands in
    and bounded by the same turn clamp, so the two fish laws (#21's: no
    fish reverses on the spot, every about-face is an arc) still hold
    structurally. `_word_shape_step` is the whole per-frame state and every
    shape block in `draw()` is gated on it returning non-None.
    `word_shape_keys.envelope` paces the SPEED (`m`); `word_shape_grip` is
    the loop's own authority, full from the FIRST frame of the form and let
    go over the first half of the release (`WS_RELEASE_GRIP`), so the fish
    return to wandering with heading and speed intact. `word_shape_restart_t`
    / `word_shape_release_t` are closed-form inverses of that smoothstep,
    so a second word mid-shape restarts the form FROM the fraction standing
    and a clearing write releases from it.
    `word_shape_entries` hands each fish the outline point on its OWN
    bearing from the centre of view (so no two cross on the way in), opens
    a minimum gap of `WS_ENTRY_MIN_GAP / n` EXACTLY (pool-adjacent
    violators then a compression — relaxation passes halve the deficit and
    left a clump of eight 0.3% short), and eases the entries to even
    spacing over `WS_SPACE_EASE_S`. Holding station is SPLIT: the line's
    own phase follows the fish (`WS_PHASE_GAIN`) and each fish's speed
    fixes only its spacing (`WS_SPACING_GAIN`), because a fish and its
    place move at the same pace and correcting both with speed meant every
    fish sprinting after an absolute phase it could never reach. The target
    is anchored a short arc ahead of the fish's OWN place (`WS_REACH`):
    anchored to the marched station instead, a fish a tenth of the loop
    behind aimed right across the heart's cleft and swam the CHORD, 11 px
    inside the outline. On the approach it may run `dist / time_left` to
    `WS_DASH_X` (2.5) x cruise, eased to the procession's pace over the
    form's last stretch.
    `WS_TURN_X` tightens the turn ARC by `m` the way the pre-drop (#86, the
    PRE_DROP block) tightens the lull keepers' circle — the clamp still
    bounds every steering term, it is just a tighter circle while a shape
    runs — because every shape in the library turns 114-249 degrees inside
    ONE of his own turn radii. His two trail numbers are
    `_trail_half_life()` (up to `WS_TRAIL_HALF_LIFE_S`, the (FEW 0.6 s,
    MANY 1.0 s) pair — the trade only exists with many fish, since with few
    the water trace already carries the line, and it was measured on the
    band's share above 128/255 because an "above zero" share saturates on
    this effect) and `_trail_gain()`
    (up to `WS_TRAIL_GAIN`, through `_clip_body_layer`'s hue-preserving
    whole-pixel ceiling — asked for by a FLAG, `_ws_gain_clip`, because two
    check scripts wrap that method by its one-argument signature — so a
    brighter smear is never a whiter one);
    `trail_decay` and `ripple_life` themselves are NEVER written. With
    `n <= word_shape_few` the wake takes one deposit per fish per frame at
    the loop point its own place has reached and `_wake_half_life()` eases
    `ripple_life` up to `WS_RIPPLE_LIFE_S` (P2 A's water trace). The wall's
    authority, the big fish, a swim burst and the pond rest are HELD while
    a shape runs and resume after, one in flight finishing; the wall keeps
    any fish it is late turning back from a wall it is heading into (#55's
    "the pond gives way, the wall does not"). `_tail_drive_step` /
    `_tail_drive_flap` learn to take an ARRAY `weight` so the tail hands
    over per fish; `_glance_radius` reads an optional `(look-ahead, arc)`
    pair. `fx.device_model.WORD_SHAPE_EFFECTS` gains `fish`, and
    `WORD_SHAPE_FORM_MIN_S` gains its first entry, `fish: 2.0` — a
    procession has to SWIM there.
    Untold (no keys, a cleared write, an older SpotFX, a LedFX UI scrub)
    every line returns before touching state and the effect renders byte
    for byte what it rendered before — proven against the PINNED module
    hosted beside today's over both of his real-audio arcs, kinematics and
    pixels. No vendored line changed. Evidence:
    `scripts/check_fish_word_shape.py`, `tests/test_fish_word_shape.py`.

100. `effects/sauron.py` (NEW, SpotFX-authored, #67, on top of #75's
     `program_rim`/`_lens_gain` and #89's pre-drop) + `effects/word_shapes.py`
     / `word_shape_keys.py` (#95's, Word Shapes rows W0.1/W0.3): WORD SHAPES
     ON SAURON (row W1.5,
     2026-11-15; the Admiral: "Sauron: have it's pupil or something chagne
     into that shape"; his Q8 **C** — both the pupil AND the iris become the
     shape at once). Sauron already draws itself from two signed-distance
     fields — the iris boundary (`d = dist - iris_r`) and the slit lens
     (`sd`) — so a sung word's shape is one blend of EACH with the shape's
     own field, under the envelope `m`: `d = (1-m)(dist - iris_r) +
     m * shape_sdf(iris_r * word_shape_size)`, `sd = (1-m) * slit_sdf +
     m * shape_sdf(that * word_shape_pupil)`, both in the eye's own gazed,
     foreshortened coordinates. Everything downstream — the perimeter ring,
     the flames' root, the heat map, `radial_coord`'s colour bands, the
     inside test, the white-hot rim — reads those two fields, so one blend
     bends the whole picture and no phase code changed (a charge still
     grows `iris_r` and the shape with it, a surge still erupts the flames
     from the shaped edge, the lids and the pre-drop still hold it down).
     The shape inherits the EYE's own 1.7:1 aspect deliberately (both axes
     divided by `s_min`), so `word_shape_size` is a MULTIPLIER of the iris
     radius here, not the plan's fraction of the panel — his `iris_size`
     0.62 makes the two coincide, which is why the bars are measured there.
     `sdf_fast`'s far-field estimate is CLAMPED, not used raw
     (`SHAPE_FAST_LIMIT`, `_shape_field`): past its grid box it steps down
     by 0.055 eye units (a whole rendered pixel) right where the flames
     read it, so the field is evaluated at the box edge with the radial
     step added back — exact inside, continuous across, still one
     `sdf_fast` call. The pupil is drawn `PUPIL_BITE_PX` (0.5 px) fatter so
     a shape five real cells across reaches 100% fully dark rather than
     50-73%, and its size is floored by the shape's own inradius so
     `SLIT_MIN_DARK_PX`'s three-pixel core still holds. `_last_iris` /
     `program_rim` keep the circle, so a drop arriving on a standing shape
     reads as the eye snapping back round under the blast (P3 A means a
     shape is never told while a drop is armed, so this is the only way
     they meet) and a transition's ignition shows the pupil as the shape
     from the first open of the lens. Two registered params,
     `word_shape_size` (1.0, 0.6-1.3) and `word_shape_pupil` (0.40,
     0.2-0.6); the six told keys ride only the Words band's write.
     `fx.device_model.WORD_SHAPE_EFFECTS` gains `sauron`; no
     `WORD_SHAPE_FORM_MIN_S` entry (the approved Energy-paced 0.5-0.9 s
     form). Untold, the effect renders today's frames byte for byte —
     proven against the pinned pre-row module over 320 frames of busy and
     quiet audio. Evidence: `scripts/check_sauron_word_shape.py`,
     `tests/test_sauron_word_shape.py`;
     `.claude/skills/sauron-effect/SKILL.md`'s "WORD SHAPES" section is the
     binding record of the four non-obvious things and the measured bars.

101. `effects/fireworks.py` (SpotFX-authored on top of #96): W4.3 — A DARK
     CANVAS FOR THE SHAPE, HALF AGAIN AS MANY SPARKS, AND A 2.0 s FORM (his
     room verdict, 2026-11-17, verbatim: "Fireworks is too cluttered to
     visually identiy the shape. Let's have it plan to make sure no
     fireworks fire right before, or concurrently, so that it is on a
     mostly dark canvass. Also, increase the amount of blobs by 50% so it
     is more clearly visible, and have it hold 50% longer." The longer hold
     is the ROOM's — row W4.2 tells a longer `word_shape_hold_s` — and
     nothing here stretches it.) THE HUSH (`_word_shape_arm`,
     `_word_shape_clock`, the spawn block's first branch): from the SEQ edge
     to the END OF THE HOLD no ordinary launch of any kind — `spawn_rate`
     bursts, `_beat_pending` beat bursts and the DROP TAIL's shower all
     withheld with their accumulators CLEARED every hushed frame (nothing
     deferred, so the release does not open onto a pile), and a
     `burst_rockets` flare poke DROPPED rather than deferred (the pre-drop
     breath's own swallow; the key is still self-reset, so an identical
     later write edges again). What is already in the air is NOT killed:
     each ordinary particle's remaining life is capped at its own share of
     `WORD_SHAPE_HUSH_FADE_S` (0.7 s) over `WORD_SHAPE_HUSH_FADE_FRAC`
     (0.5..1.0) — ONE CONSTANT FOR ALL OF THEM WAS A CLIFF, 9.1% of his real
     cells winking out in one frame against the effect's own untold worst of
     3.7%, because every particle of a similar age reached zero on the same
     frame; lull rockets (`p_rocket`) are left alone, being a phase's
     choreography rather than the ordinary show. THE FLIGHT no longer leaves
     at the edge: the arm starts the clock and opens the hush, `draw`'s
     launch block fires the burst at `form − WORD_SHAPE_FLIGHT_S` (0.8 s,
     inside the 0.5-0.9 s Energy-paced form #96's look was measured at), and
     the flight handed to `_word_shape_burst` is the time LEFT to the word
     on the effect's own clock, so a frame of quantization cannot drift the
     arrival off it (still 0.000 cell pitches). `_ws_form` stays the whole
     TOLD form from the edge, so `_ws_frac` reaches 1.0 and `_ws_hang` flips
     ON the word (`WORD_SHAPE_CLOCK_EPS` is the float slack that keeps it on
     that frame); a told form shorter than the flight — impossible from the
     engine, which floors it — makes flight = form; a shaped spark's
     `p_life` is flight + hold + its own fade and still ends where #96's
     did. A CLEARING WRITE ENDS THE HUSH TOO (`config_updated`'s
     `told() is None` branch): it says no shape is standing, so launching
     resumes at once and a burst still in the barrel is dropped, while the
     clock is left alone and a spark already in the air keeps fading on its
     own exactly as #96 has it. A PHASE ARRIVING ENDS THE HUSH (one line in
     `_word_shape_clock`):
     P3 A means a shape is never told while a charge, lull or drop is armed,
     but one landing on a standing shape owns the panel — the drop payoff
     and its tail fire as today and the shaped sparks, additive, keep flying
     or hanging. `word_shape_sparks_quiet` 60 -> 90 and `_loud` 100 -> 150,
     in the module's CONFIG_SCHEMA and in `config/effect_params.json` (one
     test pins that they agree); uncapped (`p_nocap`), so a show saturating
     his `max_blobs` of 100 plus a loud burst's 150 is 250 of CAP's 1024 —
     asserted, the clamp provably unreachable in his room. The PLANNER half
     is `fx.device_model.WORD_SHAPE_FORM_MIN_S["fireworks"] = 2.0` (the
     Fish's own precedent, #99; the floor is HOW EARLY THE WRITE ARRIVES,
     which is all a hush needs, so there is deliberately no seventh told
     key) — which also means the band fires 2.0 s early, so a COLOUR kind
     pooled in a Fireworks Words band lands 2.0 s early too, and the room's
     release (1.5 x the form) becomes 3.0 s. Untold, every branch returns
     before touching state and the effect renders byte for byte what it
     rendered before — proven against the PINNED pre-#96 module over 320
     busy and 320 quiet frames on his real mask. No vendored line changed.
     Evidence: `scripts/check_fireworks_word_shape.py` (the canvas, the
     contrast, the graded ASCII), `tests/test_fireworks_word_shape.py`;
     `.claude/skills/fireworks-effect/SKILL.md`'s W4.3 section is the
     binding record of the measured bars.

     TWO BARS THIS ROW HAD TO RE-READ RATHER THAN MOVE, both of them
     measurement rather than tuning. (1) #96's CLARITY BAR is a share of the
     outline cells above a LIT threshold, and over a live show it read
     99-100% while his own eye called the panel too cluttered to read the
     shape on — the room's own bursts light the band too. W4.3 adds the Fish
     `band_contrast` pattern (#99): the band's own mean luminance against
     the rest of the panel, measured 6.0-11.5x against a bar of 3.0, plus a
     luminance-graded ASCII at the word and mid-hold. ANY WAVE-1 BAR STILL
     READ AS A BARE LIT SHARE SHOULD EXPECT THE SAME. (2) #96's "nothing
     jumps" bar is the frame-to-frame change in LIT CELLS as a share of the
     lit count; the hush drives that denominator to ZERO on purpose, so the
     burst's first spark is an unbounded relative change and the measured
     2300-3300% is about the threshold, not a jump. It is still printed, and
     the bar is asserted on the panel's own MEAN LIGHT over each of the
     shape's four stretches against the effect's own untold worst over the
     same SPAN (0.0022-0.0737 told against an own-worst of 0.0611-0.0737).
     The comparator is the span's worst and not each stretch's own because
     the hush MOVES when this effect's busiest frames happen. MEASURED, the
     row's headline: over 20 seeds at Energy 1.0 with a 120 bpm beat and his
     scene at its busiest (`beat_burst` 6 x `burst_size` 14, 1.9 s lives,
     `max_blobs` 100), the ordinary light left on the panel ON THE WORD is
     0.00% of his 976 real cells at 20/255 against 43.6% median / 60.6%
     worst on the same seeds untold, with zero `_spawn_burst` calls inside
     the hush in every seed; clarity 96.4-100% coverage (bar 70%) and
     0.41-0.57 fill (bar 0.70); white still NO cell at all for the shape
     alone at any Energy, and over a live show 0.97-2.17% against the room
     alone's 1.46% over the same frames (where #96 read 1.74-2.01% against
     0.62% — the WINDOW and the hush moved, not the sparks: the 2.0 s form
     makes the span two and a half times longer and catches more of the
     room's own beats). His 2026-11-17 ruling on the white stands: option A,
     ship as built. #96's own additive proof ("the ordinary particles are
     untouched across the edge") is RETIRED by this verdict and rewritten to
     the new rule — shortened, never killed; launches withheld; everything
     else additive and `_capacity()` unchanged across the edge. Cost +0.09
     ms p50 (bar 1.0).

102. `effects/orbits.py` (SpotFX-authored on top of #97): W4.4 — THE SHAPE IS
     RUN FAST ENOUGH FOR THE TRAIL TO CLOSE IT (his room verdict,
     2026-11-17, verbatim: "I can tell the fish and orbits are trying to do
     something, but it's not clear enough. They need to increase speed so
     they can pass the outline fast enough that their trail stays and it
     clearly forms the shape. Start with orbits and when we get that dialed
     in, we will do fish." plus his standing rule for the feature, "they
     need to smoothly accelerate and not have sudden velocity shifts").
     ONE new registered param, `word_shape_speed_x` (1.0-6.0, default 4.0,
     `WORD_SHAPE_SPEED_X`), resolved per frame by `_word_shape_speed_x()`
     as `1 + (x - 1) * m` and applied to exactly ONE rate per LATCHED mode:
     FEW's `omega` (its walk along the outline IS its orbit rate, by arc
     length — #97's own blend) and MANY's `ring_phase` advance (its
     circulation IS the ring's). Never both, because the position blend is
     multiplying the other one towards zero anyway. `WORD_SHAPE_TRAIL_S`
     0.9 -> 1.8, the row's SECOND lever and only as far as the bar needed;
     #97's decay-blend rule (the per-frame decay, never the half-life) is
     unchanged, and a new test pins the concavity that makes it the right
     formulation. Ramped by #95's envelope, so the acceleration is
     continuous, the speed leaves and returns to today's rate with no step,
     and it is back to today's by the release's end. UNTOLD IS BYTE FOR
     BYTE TODAY'S: both multipliers are exactly 1.0 with nothing told (and
     for the mode that is not latched), so the ring's multiply is an exact
     IEEE no-op and the `omega` array multiply is skipped outright — proven
     against the pinned pre-#97 module, as #97 was.
     THE W1.3 BAR WAS VACUOUS AND THAT IS THE ROW'S FIRST FINDING: it
     counted a cell LIT at 20/255, eight percent of full, and read 74-93%
     while the share of the SAME outline band over half of full read
     1-25% — the faint, broken line he saw. Carried over from the Fish
     review's `band_contrast` (#99), and #101 reached the same conclusion
     independently on Fireworks in the same wave.
     THE SWEEP THAT CHOSE THE NUMBERS (16 configurations of speed x trail
     over 24 (mode, count, shape, Energy) rows, `scripts/
     check_orbits_word_shape.py --speed-x ... --trail-s ...`): the WORST
     row's band share is the SPEED's and almost not the trail's at all —
     43% at speed 3 and 60-61% at speed 4 at EVERY trail from 0.9 to 5.0 —
     while the trail moves the MEDIAN and the hold's END and saturates by
     3.0. His own estimate of 3.0 leaves the ONE-blob rows (his
     quiet-Energy `particle_count` binding) and the FOUR-bead rows under
     the bar at any trail; 6.0 buys the worst row 8 more points and costs
     band/rest contrast. The ADAPTIVE rule the row's spec offered as an
     alternative was measured and REFUSED with numbers: its premise is that
     the revisit GAP binds, and the DEPOSIT does.
     ONE OPEN EXCEEDANCE, reported not hidden (the honest-bar rule, as #99's
     white tail): the spec's "90% of the band over 128/255" is above what
     this effect can DEPOSIT. The band is every real cell within ONE CELL
     PITCH of the outline, a pitch is two addressable columns, and `_splat`
     weights a cell `1 - dist / (blob_size + 0.5)` — so at his `blob_size`
     2.5 a cell a full pitch off the swept path takes 0.33 of the blob's
     brightness and `brightness_audio` 0.5 holds that at 0.775 of full:
     65 OF 255. The trail composes by `np.maximum`, so nothing exceeds what
     was deposited; with an UNDECAYING trail at speed 6 the over-128 share
     ceilings at 43-99% by row and 23 of 24 rows reach no speed in 1..6
     that meets it. The bar asserted is the share over 64/255, as #99's is.
     `blob_size` and `brightness_audio` are HIS authored params.
     THE HOLD-EDGE CONTINUITY BAR MOVED, and it is the trap for W4.6: a 4x
     arc-length walk on the ANISOTROPIC hex panel (a column is half a cell
     pitch, a row sqrt(3)/2) has a px speed that swings nearly 2x round the
     outline and changes abruptly at every corner, so a STANDING shape —
     envelope flat at 1.0 — makes one-frame speed changes up to 100 px/s
     against an untold quiet-Energy control's 98. Comparing a 4x outline
     walk with a 1x circle is not a like-for-like test of "sudden shifts",
     so at the hold's edges what is asserted is the DECOMPOSITION
     (`row_speed_bound` = the blend's own bound plus the multiplier's,
     39 of the measured 129); the plain speed-and-heading bar against the
     effect's own ordinary maximum STANDS at the form's start and the
     release's end, met with room to spare (2.8-11.7 px/s of 98-488).
     Measured at the shipped defaults, share of the outline band over
     64/255 at mid-hold 60-100% (bar 55%), ratios 1.53-11.97 against
     0.00-2.22 untold, the whole line standing 0.00-0.05 s after the word
     with three blobs or eight beads and 0.30-0.58 s with one; white 0 of
     976 cells (1 on many-diamond at Energy 0.8, as #97); cost +0.03 to
     +0.18 ms p50 (bar 1.0); the lit-cell jump 6.5-27.2% against this
     effect's own 16.7-33.3% untold. `orbits1d` is untouched — a strip has
     no outline to run. Evidence `scripts/check_orbits_word_shape.py`
     (`--only contrast`, `--needed`, `--ascii`), proofs
     `tests/test_orbits_word_shape.py`'s ROW W4.4 sections;
     `.claude/skills/orbits-effect/SKILL.md`'s ROW W4.4 section is the
     binding record.

103. `effects/word_shapes.py` (SpotFX-authored; #95 is this library's birth,
    alongside STAR's divisor): THE LIBRARY'S DEFAULT ORIENTATION IS A HALF
    TURN (row W5.7, his second room verdict 2026-11-18: "the shapes should
    be 'flipped' because they are visually upside-down on this device.
    Rotate 180 degrees, and make that the 'default' orientation"). One new
    constant, `PANEL_ROTATION_DEG` = 180, applied inside `build()` AFTER
    `_normalise_box` and `_orient`, to EVERY shape that goes through it —
    the library's default, not a per-shape or per-device option, because
    the crystal (`crystal-mapper`, 976 real hex cells) is the only fixture
    that draws a shape at all: the strips and singles have no shape code.
    A half turn about the centre is exactly `x -> -x, y -> -y`, so it is
    implemented as a plain negation rather than a rotation matrix (no
    `sin(pi)` epsilon skew in the unit box), and it preserves the shoelace
    sign so the counter-clockwise winding `_orient` enforces survives
    untouched — `build()` re-runs `_orient` after the turn and RAISES if
    either the winding or the area moved, and `_rotate_for_panel` raises
    for any angle but 180, which is the only angle the hex lattice is
    symmetric under.
    AND THE TURN KEEPS THE ARC-LENGTH ORIGIN WHERE IT WAS, WHEREVER IT
    CAN (the squadron leader's ruling on this row: "the flip is a rotation
    of the PICTURE and nothing else"). `at(s)` is a PHASE, not just a
    point — Orbits' bead hops, a walk's start and every arc-length number
    a test reads are measured from `at(0)` — so a bare half turn, leaving
    that origin half a perimeter from where it was, silently re-assigns
    them: measured, it cost Orbits' `many4 diamond @ Energy 0.8` contrast
    row 6 points of outline band (60% to 54% over 64/255 against its 55%
    bar, the line closing 0.63 s after the word instead of 0.53 s).
    A SHAPE THAT IS ITS OWN HALF TURN IS THEREFORE ROLLED, and comes back
    BYTE-IDENTICAL: the diamond's turned outline passes exactly through
    the origin's old place, the roll lands on it, and the points array is
    the very same array — the strongest proof the implementation is a pure
    rotation, and why all 24 of Orbits' contrast rows read exactly #102's
    W4.4 numbers.
    A SHAPE THAT IS NOT KEEPS `at(0)` ON ITS OWN MATERIAL POINT (the
    declared vertex, carried round by the turn), guarded by the one-line
    `_ORIGIN_LANDS_EPS`. For the heart and the star NO turned point sits
    on the origin's old place at all — the nearest is 0.249 and 0.339 unit
    lengths off — so rolling to it would preserve neither the physical nor
    the material phase, and measured it moved Orbits' `many4 heart @
    Energy 0.8` band/rest luminance ratio from 1.53 to 1.26 against a 1.4
    bar; left alone, every row is green. (The ruling's parenthetical named
    the nearest-point roll unconditionally and expected heart and star to
    land within 1e-9; that is geometrically impossible for a shape that is
    not its own half turn, so the guard is what makes the ruling's own
    goal sentence — `at(0)` on the same physical point — and its refusal
    of any red contract row both hold. Flagged for the review.)
    Either way the library's convention is untouched: `at(0) ==
    points[0]`, counter-clockwise.
    WHAT DOES MOVE, and why no effect module still had to change: for the
    heart and the star the flip lands the outline on a DIFFERENT set of
    real cells — the same 168 and 176 of them, since the lattice is
    centrally symmetric, but only 30 and 60 shared with the old set — so
    any measurement of the band ITSELF is of a new band and a heart's or
    star's W4 number must be re-measured rather than assumed. Nothing
    anchors to a shape BY INDEX (Orbits FEW anchors to each blob's own
    phase, Fish enters on each fish's bearing, Fireworks samples `at(s)`
    at random, STAR/Black Hole/Sauron read `polar` by angle).
    IN THE FRAME (y DOWN, row 0 the top tip) a star's and a diamond's own
    point now sits at MAXIMUM y and a heart's point at MINIMUM y with its
    cleft at the bottom; his panel shows that frame inverted, which is why
    this reads the right way up in his room and why an ASCII render of the
    frame now looks upside-down on purpose (`scripts/check_word_shapes.py
    --ascii` prints that line above every render).
    THE PINNED CELL COUNTS DID NOT MOVE, and that was asserted rather than
    re-pinned: the hex lattice is centrally symmetric about the panel's own
    centre (row r <-> row 36 - r keeps the half-column offset parity, 36
    being even), so a half turn maps real cells onto real cells. Re-measured
    at the plan's default SIZE 0.62 on his stored `crystal-mapper` profile,
    outline/inside/thinnest are heart 168/332/3, star 176/196/3, diamond
    119/191/3 — identical to #95's, every shape still star-shaped, the
    thinnest point still 3 cells against a bar of 2. Proofs
    `tests/test_word_shapes.py` (the flipped orientation test and the new
    `test_the_flip_is_a_rotation_of_the_picture_and_nothing_else`,
    `test_the_diamond_is_byte_identical_after_the_flip`,
    `test_a_shape_that_is_not_its_own_half_turn_keeps_its_material_origin`
    and `test_the_half_turn_is_the_default_for_any_shape_built_here`) plus
    every effect's own word-shape suite unchanged;
    `.claude/skills/word-shapes/SKILL.md`'s "What the library is" bullets
    are the binding record.

104. `effects/fireworks.py` (SpotFX-authored on top of #96/#101): W5.6 — DIM
     NOT DARK, A 60%-SLOWER BURST THAT NEVER QUITE STOPS, A GENTLE
     BREAK-APART, AND BACK TO 60/100 SPARKS (his SECOND room verdict,
     2026-11-18, verbatim: "I think we overtuned the fireworks last time.
     The background doesn't need to be clear of other fireworks, just they
     need to be dimmer, so fading out already. I think we can give it 80%
     less pre-fire darkness time. It also holds too long and fades too
     abruptly. And it's too well-defined. Let's turn back the increase in
     blob count, and at the end, the blobs should lightly break apart and
     fade out. Also, the burst is too fast. Slow the burst by 60% so we can
     see the blobs moving out to the outline, and then decelerating to
     almost a stop, but not quite a stop. The blobs should always be
     slightly drifting."). **THIS REVISES #101 RATHER THAN ADDING TO IT**:
     the hush's span, the flight's length and the spark counts are all
     superseded. Every number he gave is ONE module constant with his own
     sentence beside it: `WORD_SHAPE_HUSH_S` (0.25 s — the quiet is now
     only that, immediately before the LAUNCH, anchored to it rather than
     to the edge, where #101's ran from the SEQ edge to the END OF THE
     HOLD); `WORD_SHAPE_BACKGROUND_DIM` (0.40) + `WORD_SHAPE_DIM_RAMP_S`
     (0.25 s) — from the edge to the hold's end every ORDINARY spark is
     DRAWN at 0.40 of its brightness, ramped in over the quiet's own length
     and back out over the whole release, with launches carrying on through
     it at that lower light (a BRIGHTNESS on `p_shown` and nothing else: no
     particle is retimed, killed or moved, and a phase arrival or a
     clearing write ends the dim with the quiet, so a lull's rockets and a
     drop's payoff are never dimmed); `word_shape_sparks_quiet`/`_loud`
     90/150 -> **60/100**, back to #96's, in the CONFIG_SCHEMA and
     `config/effect_params.json`; `WORD_SHAPE_FLIGHT_S` 0.8 -> **2.0 s**
     ("slow the burst by 60%" read as a SPEED, x0.4 — the other reading,
     "60% LONGER" = 1.3 s, is stated in the skill beside the constant);
     `WORD_SHAPE_FLIGHT_HL_S` (**0.65 s**, NEW) — the shaped sparks' own
     velocity half-life during the flight, used by `_word_shape_burst`'s
     geometric solve AND by `draw`'s integration, because this effect's own
     `0.6 - 0.5*drag` (0.255 s at his drag 0.69) saturates in ~0.4 s and
     over a 2 s flight would land every spark in the first fifth of it and
     leave it sitting; `WORD_SHAPE_DRIFT_KEEP` (0.04),
     `WORD_SHAPE_DRIFT` (0.03 cell pitches/s) and `WORD_SHAPE_DRIFT_HL_S`
     (0.5 s) replacing #101's `WORD_SHAPE_HANG_HL_S` (0.05 s, a dead stop
     in three frames) — `_word_shape_drift` (NEW) takes 4% of each spark's
     own ARRIVAL speed on the arrival frame and then runs a MEAN-REVERTING
     walk `v -> (v - mean)*ou + mean + sigma*z` whose stationary spread is
     exactly `WORD_SHAPE_DRIFT` (plain additive jitter is a DIFFUSING walk,
     speed growing as sqrt(t), which would blur the outline off its line
     over a 3 s hold — that is what the half-life is for); and
     `WORD_SHAPE_BREAK_DRIFT` (0.30 cell pitches/s outward, the walk's
     spread growing to half of it, ramped linearly over the release),
     `WORD_SHAPE_FADE_POWER` 1.3 -> **1.0** (linear; 1.3 holds the
     brightness up and then drops it, which is the "abruptly") and
     `WORD_SHAPE_FADE_FRAC` (0.45, 1.0) -> **(0.6, 1.0)** (no spark gone
     before 60% of the release, the last exactly at its end). The PLANNER
     halves: `fx.device_model.WORD_SHAPE_FORM_MIN_S["fireworks"]` 2.0 ->
     **2.25** (asserted AS `WORD_SHAPE_HUSH_S + WORD_SHAPE_FLIGHT_S`, so
     neither half can move without it), and `fireworks` **LEFT**
     `WORD_SHAPE_HOLD_X` ("It also holds too long") while `radial` and
     `blackhole` keep their 1.5 — the 1.5 was originally Fireworks' own
     number. Untold, every branch returns before touching state and the
     effect renders byte for byte what it rendered before — proven against
     the PINNED pre-#96 module over 320 busy and 320 quiet frames on his
     real mask. No vendored line changed.

     TWO MEASURED CORRECTIONS THE SLOWER DEPARTURE FORCED, neither of them
     one of his numbers, both documented at the constant.
     `WORD_SHAPE_FADE_IN_FRAC` (**NEW**, 0.225 of the FLIGHT) replaces a
     fixed `WORD_SHAPE_FADE_IN_S` of 0.18 s: #96's reasoning for the
     fade-in is "by the time they are full bright they have flown over half
     of the way out", which is only true at ONE flight length — at 0.18 s
     into a 2 s flight the sparks are 20% of the way out instead of 44%,
     and 100 of them still stacked near their origins saturated TWO CELLS
     to white 0.1 s after the launch (4.88-6.12% of the lit cells at Energy
     1.0, against #101's "no white cell at all at any Energy"). 0.225 is
     exactly 0.18/0.8, so the geometry is what #101 measured and a later
     flight change carries it. `WORD_SHAPE_LAUNCH_PITCH` 1.0 -> **2.0**:
     with the fade-in fixed, ONE cell of the star's 73 lit ones still went
     white 0.27 s after the launch at Energy 1.0 (1.37%) — the trail is a
     channel-wise MAX over TIME, so a slow spark's track lingers in a cell
     far longer than a fast one's, and the scatter that sufficed at 17
     pitches/s does not at 7. At 2.0 all three shapes light no white cell
     at any Energy again and the coverage/fill ratio do not move at all
     between 1.0, 1.5 and 2.0.

     MEASURED (`scripts/check_fireworks_word_shape.py` prints all of it;
     `tests/test_fireworks_word_shape.py` pins it). THE DIM BAR REPLACES
     #101's DARK CANVAS, which is exactly what his verdict overturns: the
     ORDINARY light on the panel ON THE WORD against THE SAME SEED'S UNTOLD
     frame, bounded on BOTH sides (<= 45% of it, and > 0 — "dimmer" has a
     floor as well as a ceiling, and a one-sided bar cannot tell a dim from
     a blackout). Over 20 seeds at Energy 1.0, 120 bpm, his scene at its
     busiest (`beat_burst` 6 x `burst_size` 14, 1.9 s lives, `max_blobs`
     100): **39.7% of the untold light POOLED** (against the 0.40 dim),
     per-seed median 40.7%, least 25.1%, and the panel is still a show —
     57.8% of his 976 real cells lit at 20/255 against the same seeds
     untold's 80.3%, where #101 read 0.00%. ZERO ordinary launches inside
     the 0.25 s quiet, every seed. Light is the panel's MEAN LUMINANCE over
     his real cells and not a cell count, because a share of cells above a
     threshold cannot SEE a cell that merely went dimmer. **THE ONE NUMBER
     ABOVE THE ROW'S LETTER, reported rather than moved: the WORST single
     seed reads 53.8%** — the bar is asserted POOLED because one frame of
     one seed compares two shows whose last beat landed differently (the
     quiet withheld it on one of them), so a single seed's ratio is a noisy
     estimate of a multiplier rather than a measurement of it; the lever if
     he wants the worst frame under the letter is
     `WORD_SHAPE_BACKGROUND_DIM` at about 0.33, and the cost is a dimmer
     background than he asked for on the median frame. THE FLIGHT'S SPEED
     CURVE, mean cell pitches/s at 25/50/75% and the flight's last frame:
     heart 5.94/3.49/2.05/1.24, star 5.27/3.09/1.81/1.10, diamond
     4.58/2.69/1.58/0.96 — falling at every quarter, about three quarters
     of the way out at the halfway mark (a 0.255 s kernel would have had
     them at 98%), and 0.038-0.048 on the word after the 4% keep. THE
     RESIDUAL DRIFT over the hold, read on the SLOWEST spark of every
     frame: 0.000-0.002 cell pitches/s, **never exactly zero on any
     frame**, mean 0.035-0.040 — which is about a tenth of a cell of travel
     over a 0.8-2.0 s hold (a breath at the cell-pitch scale, stated rather
     than implied; `WORD_SHAPE_DRIFT` is the lever for more). THE
     BREAK-APART, read on the COMPLETE POPULATION because
     `WORD_SHAPE_FADE_FRAC`'s 0.6 floor guarantees no spark is gone before
     60% of the release: mean radius 8.288 -> 8.381 pitches (heart 0.8),
     7.300 -> 7.389 (star), 6.711 -> 6.815 (diamond), mean speed 0.040 ->
     0.131. At the release's END the radius reads 6.6-11.1 and THAT NUMBER
     IS NOISE, not a measurement — a handful of sparks are left and which
     ones is random; it is printed with the caveat beside it. CLARITY,
     the shape alone at SIZE 0.62 (bar >= 70% coverage, <= 0.70 fill):
     80.4-98.3% on the word, 70.8-97.5% at mid-hold, fill 0.28-0.48, with
     68 sparks at Energy 0.2 and 92 at 0.8 — lower than #101's 96.4-100%,
     which is his "it's too well-defined". CONTRAST 9.07-13.19x on the word
     and 9.93-13.61x at mid-hold (bar 3.0), up from #101's 6.0-11.5x with
     half again as many sparks, the W5.7 flip having moved the band onto a
     different set of real cells. ARRIVAL still **0.000 cell pitches**,
     every spark, all three shapes, at Energy 0.2/0.8/the floor and at a
     told form longer than the floor — which is the proof that the solve
     and the integration read the same half-life. WHITE: the shape alone
     lights NO white cell at any Energy; over a live show 1.40-1.45% at
     Energy 0.8 and 0.52% at Energy 1.0 against the room alone's 1.46% over
     the same frames, so every row sits at or below the room's own number
     (#101 read 0.97-2.17%) and his 2026-11-17 option-A ruling no longer
     has anything to cover. "NOTHING JUMPS" 0.0169-0.0451 told against an
     own-worst of 0.0736, every one of the four stretches under it (the
     first is now "the dim comes in" rather than "the hush empties").
     COST +0.10 ms p50 (0.48 -> 0.57 ms, bar 1.0). #101's additive proof is
     REWRITTEN AGAIN, to **"dimmed, never killed; launches withheld only in
     the 0.25 s quiet"** — and the dim is a brightness and ONLY a
     brightness: the same seed rendered told and untold has every ordinary
     particle's position, velocity, age and colour matching frame for
     frame, the light being this effect's own forward envelope times the
     dim factor, and ON THE EDGE FRAME ITSELF the dim is 0.0, so the frame
     the shape is told renders exactly as it would untold.
     `.claude/skills/fireworks-effect/SKILL.md`'s W5.6 section is the
     binding record of the measured bars.

105. `effects/fish.py` (SpotFX-authored on top of #99): W5.5 — THE LOOP IS RUN
     AND THE CORNERS ARE CORNERS (his second room verdict, 2026-11-18,
     verbatim: "Oribits is really good at showing shape, we need to get Fish
     to behave similarly. Ask me questions if it's hard to implement, but
     you might need to override some min turn radii to match the effect,
     especially on the star." — with W4's framing under it, "I think fish
     are going to have to override some of the motion rules to move sharply
     enough to form corners, like on the star" — plus his standing rule for
     the feature, "they need to smoothly accelerate and not have sudden
     velocity shifts"). FIVE levers moved, and only two of them were the
     ones the row expected.
     ONE new registered param, `word_shape_speed_x` (1.0-6.0, default 3.0,
     `WS_SPEED_X`), resolved per frame by `_word_shape_speed_x()` as
     `1 + (x - 1) * m` — Orbits' #102 shape — and applied to FOUR quantities
     together, because the procession's law stops being one law if they come
     apart: the LINE's own `march` (so the lap really is `loop_s / x`:
     5.5 s -> 1.83 s few, 7.0 -> 2.33 many), the procession's `pace`, the
     DASH CAP (`WS_DASH_X * cruise`, an ABSOLUTE px/s ceiling — left alone
     it binds at x3, the heart's pace going 21 -> 64 px/s against a 44 px/s
     cap, and the fish would chase a line it can never catch; scaled, it
     keeps exactly today's 2.04x headroom over the pace) and the PHASE EASE
     (`WS_PHASE_GAIN`, loop fractions a second, so a common-mode lag closes
     in the same number of LAPS at any speed). `WS_SPACING_GAIN` needs
     nothing: it is already a multiplier ON the pace.
     THE TURN CIRCLE WAS OVERRIDDEN AS HE ASKED — `WS_TURN_X` 0.25 -> 0.10,
     a 1.13 px circle down to 0.45 px, which is 0.23-0.39 of a cell pitch —
     AND THAT IS NOT WHAT BOUND THE CORNERS, which is the row's first
     finding and is measured: at x1, taking `WS_TURN_X` from 0.25 to 0.08
     moved a star's worst corner from 5.39 cell pitches to 5.45, no movement
     at all. What bound it was the AIM, in two terms. The heading GAIN
     (`WS_TURN_GAIN_X` 2.0 -> 12.0): a proportional steer needs a heading
     error to command a rate and the lag that error stands for gets worse
     the faster the line runs, so at x3 on the shaped circle a star's worst
     corner reads 3.88 cell pitches at x2, 1.40 at x6, 0.99 at x12 and 1.27
     at x24 (over-steer coming back), with the per-instant median distance
     1.31 -> 0.10 and the p90 2.92 -> 0.50. And the pursuit LEAD
     (`WS_TARGET_LEAD` and `WS_REACH` 0.015 -> 0.008 each, which are one
     quantity because the aim is their sum): a steer aimed `L` of arc ahead
     has a chord that passes a corner of exterior angle theta at
     `(L / 2) sin(theta / 2)` whatever it can turn — 1.7 px at the heart's
     cleft on the old lead, 0.9-1.5 cell pitches of a 1.0-pitch bar spent
     before the circle is ever consulted (swept: 0.99 cell pitches of worst
     corner at 0.030, 0.79 at 0.024, 0.37 at 0.016, 0.24 at 0.010 — and
     0.010 drops the worst band row to 83%, so 0.016 is where it bottoms out
     without paying for it). AND THE GAIN WAS LOAD-BEARING FOR THE CONTRAST
     BAR TOO, which the row did not expect: at the gain #99 shipped with,
     the worst row's share of the band over 64/255 reads 59% — under its own
     60% FEW bar — and 93% at x12, the same mechanism seen from the other
     side, since a fish that lags the line is not ON the band. The sweep's
     lap axis also says his own estimate of 3 was right: x4 COLLAPSES the
     band to 65-68% at the tighter circles.
     THE CLAMP IS STILL THE CLAMP, and it is what makes the high gain safe:
     every steering term is bounded by the same single
     `np.clip(omega, -omega_max, omega_max)` in `draw()`, on a tighter
     circle while a shape runs and his own to the bit at `m = 0`. #99's
     smoothness bar reads the clamp IN FORCE for exactly this reason and
     measures 100.0% of it (saturated at the cusps) against 1000% of the
     untightened circle, by design; the lit-cell jump is 1.6-2.1% of 8% and
     the worst per-frame speed change 8-10% of this effect's own maximum.
     THE WALL'S OWN FLOOR WENT WITH IT. `_glance_radius` floored its arc at
     the fish's OWN turn radius, and the wall is the one authority that
     still OVERRIDES the loop's steer while it runs — so near the pond's
     edge a glance planned on a 4.54 px circle rounds a star's notch wide of
     the line however tight the shape's circle is. `_ws_wall` is now a
     THREE-tuple (look-ahead, arc divisor, floor divisor), `WS_WALL_TURN_X`
     is `1 / WS_TURN_X` rather than a flat 2.0, and the floor takes the same
     `1 - (1 - WS_TURN_X) * m` factor the clamp uses. A new `own_floor=True`
     keeps the fish's own radius for the two callers that are NOT steering:
     `_landing`'s corner rounding (how a long BODY rounds a panel corner,
     and a per-frame rho would thrash `_landing_field`'s cache) and
     `_wall_steer`'s probe reach (only ever safer the wider it is). BOTH
     HALVES EARN THEIR PLACE, measured over three seeds of all six (mode,
     shape) rows: the arc divisor is what buys the CORNER (0.80 -> 0.49 cell
     pitches), and the floor is what buys the RECOVERY (3.19 -> 2.75 px of
     overshoot past the landing line, because a glance that can command the
     full shaped clamp comes back sooner). And the depth is measured on the
     right line — the LANDING LINE is the glance's own target, pulled
     `WALL_GRAZE` half-widths inside the lit edge with its corners rounded,
     so an ordinary fish crosses it routinely (untold over his real-audio
     arcs: 1.77 px FEW, 1.78 MANY), while the LIT SILHOUETTE is whether a
     middle is off the panel at all. No configuration puts one there: the
     deepest middle under a shape is 0.48 px INSIDE the lit edge. Section 9
     prints both depths beside the same seed untold and pins both.
     W1.4's TWO HALF-LIVES ARE NOW SMEAR LENGTHS RATHER THAN DURATIONS:
     `WS_RIPPLE_LIFE_S` is untouched at 3.0 and `WS_TRAIL_HALF_LIFE_S` is
     (0.6, 0.6), each DIVIDED BY THE LAP'S OWN SPEED-UP in
     `_trail_half_life` / `_wake_half_life`, so a fish's smear keeps the
     length that was measured instead of three times it. That division is
     also what pays for the clarity: at the unscaled duration the white
     share runs to 40.8% against 33.0% scaled, for four points of band share
     nobody needs. THE DIVISION GOES ON THE BLENDED VALUE, NOT THE TARGET —
     blending toward `want / x` makes the half-life non-monotonic in `m`
     (0.233 s at mid-ramp against 0.200 at the hold, because the target
     falls faster than the blend climbs), while blending first and dividing
     after makes the smear LENGTH follow #99's own ramp exactly. AND #99's
     (FEW, MANY) PAIR MEASURED AWAY: it existed because MANY had no water
     trace and the trail WAS how the band between the fish stayed lit, and
     at x3 MANY clears its 70% band bar by 16-30 points at the FEW end too
     (its revisit gap is 7.0 / (6 x 3) = 0.39 s) while the longer end costs
     4-5 points of white on exactly the rows where white is the open
     exceedance — the row's own instruction, speed first and the trail only
     as far as the bar needs. Kept as a TUPLE because the mode latch is
     still what would re-open it. `WS_TRAIL_GAIN` stays at 1.6 — lowering it
     costs band light and RAISES white, the non-monotonicity #99 already
     recorded. Both quantities still RISE while a shape holds (his "lower
     decay briefly") but by less than the x3 the slow lap needed, so the
     proof and the tests assert the arithmetic rather than a loose multiple.
     UNTOLD IS BYTE FOR BYTE TODAY'S, proven against the same pinned
     pre-#99 module over both of his real-audio arcs (1,320 frames each,
     pixels and kinematics): every lever is read only inside the
     shape-gated block, `_ws_wall` is `None` on an untold frame so
     `_glance_radius` evaluates exactly the expression it did, and
     `own_floor` changes nothing when it is.
     A NEW CORNER MEASURE (section 9 of `scripts/check_fish_word_shape.py`)
     and a NEW SWEEP (section 10, opt-in with `--only sweep`: loop x turn,
     trail, gain, aim). The corner measure is the distance from each outline
     VERTEX to the nearest fish PATH through the hold, in cell pitches,
     printed per corner — a path and not an instant, because a corner is
     drawn by a fish going round it at some point in the hold and smeared
     there for a trail half-life afterwards. Its vertex detector is VERIFIED
     rather than trusted (`CORNER_COUNTS` pins the heart's point and cleft,
     a star's five points and five notches and the diamond's four tips), and
     the turn circle's own minimal-arc depth is printed beside it as a
     REFERENCE, never asserted: a fish can come in either side of it, wider
     when its aim cuts the corner and CLOSER when it overshoots into a cusp
     and comes back (the heart's cleft, a 1.52-pitch arc depth against 0.04
     pitches of real path). Bar: 1.0 cell pitch on every corner of every
     shape in both modes AND EVERY SEED; measured worst 0.49 on the star,
     median seed 0.31. THE STATISTIC IS PER SEED, NEVER POOLED ACROSS THEM:
     the first version of this measure took each corner's BEST reading over
     the seeds and then the worst corner, which mixes runs that never
     happened together and read 0.32 against 0.49 per seed on the same three
     seeds. A shape fires once, on one seed.
     THE WHITE TAIL REMAINS THE OPEN EXCEEDANCE AND IT REMAINS HIS CALL. At
     the shipped levers it sits where his 2026-11-17 ruling left it (option
     A, ship as built, his to judge by eye) rather than better: a tighter
     procession puts more bodies on the same cells and overlapping bodies
     sum two gradient hues. The root fix is unchanged — narrow the gradient
     span a procession draws from, one colour for one drawn shape — and that
     is his authored colour behaviour, not a build row's to change.
     Proofs `scripts/check_fish_word_shape.py` (ten sections) and
     `tests/test_fish_word_shape.py` (four new contract tests: the
     registered speed and its envelope ramp, the lap and the dash cap, the
     turn circle in force, and the corner budget as arithmetic);
     `.claude/skills/fish-effect/SKILL.md`'s ROW W5.5 section and
     `.claude/skills/word-shapes/SKILL.md`'s ROW W5.5 bullets are the
     binding record.

106. `effects/radial.py` (SpotFX-authored tuning on top of #22/#54/#95):
     THE ROTATION HALVED AND THE SWAY GOT A CURVE (2026-11-18, Admiral
     order verbatim: "I think we need to cut the max angle/frame the star
     can rotate, but let's scale it all down by 50%. So slow the star
     rotation by 50% at all speeds, including the burst speeds, not just
     the static speed. Additionally, slow the 'star setting' drift by 75%,
     but keep the burst speeds. However, it seems like it currently
     linearly bounces between the limits. Instead, have it follow a curve
     so that it spends more time flat, and at the ends"; after the
     five-curve artifact, "D2 and all recs").

     TWO CONSTANTS CARRY THE ROTATION HALF. `ROTATION_SPEED_SCALE` 0.8 ->
     0.4 (#54's one scale, so the reactive ceiling 4.8 -> 2.4 rev/s, the
     charge spin-up 0.72 -> 0.36, and `base_rotation`'s schema max
     1.6 -> 0.8 all follow) and `ROTATION_CAP_DEG_FRAME` 18 -> 9 deg per
     rendered frame (0.75 rev/s at the crystal's 30 fps). BOTH are load
     bearing and neither is redundant: a bass-hit "burst" is not a separate
     quantity but the same squared-audio law at a high impulse, so the
     scale slows the static speed and the bursts together — while a loud
     fire's steady speed already SAT on the 18 deg clamp (data/star-spin-
     smooth/plan.md), so leaving the cap would have left exactly those
     frames at the old angle. The `spin` values a flare patches (0.25 /
     0.55) and the fire binding (0.4..1.0) are INPUTS to the squared law
     and needed no edit. `PRE_DROP_SPIN_FROM/_TO` (the pre-drop outline's
     own spin, never governed by the cap) was left alone by his choice and
     is now the fastest turn in the scene.

     THE SWAY'S SHAPE IS NOW A PARAM. `star_wave_curve`
     (`cosine|linear|smooth|plateau|steps`, effect default `cosine`) picks
     `_star_wave_u`, the phase -> value map, with `star_wave_dwell_flat`
     (0.161) and `star_wave_dwell_end` (0.089) as the plateau's hold shares
     of one cycle. It never was the linear bounce he described: the shipped
     cosine already eases at both LIMITS (37% of a cycle within 0.05 of
     one) and runs fastest through FLAT (11%) — the missing dwell was the
     one at flat. `plateau` (STAR's entry) holds four times a cycle — lo,
     flat, hi, flat — measuring 45% flat / 31% ends, each glide's time
     proportional to the value span it covers so every glide shares one
     peak rate and the short leg never lurches. THE HOLD IS AT THE VALUE 0,
     NOT THE MIDPOINT OF THE BOUNDS (with -0.2..+0.4 that is one third;
     the midpoint would hold a half-pointed +0.1), and bounds that never
     cross 0 give their flat time to the limits, so the param is safe on
     any bounds. `_star_wave_phase_for` keeps the `arccos` closed form for
     `cosine` — so the DEFAULT is bit-for-bit what shipped before, and
     every other Radial scene (House Star, the only one) is byte-identical
     — and inverts the rest from a 256-point table of the rising span,
     `searchsorted(side="left")` so a landed value on a hold starts at that
     hold's BEGINNING; measured round trip < 5e-4 star units.

     No vendored line changed. STAR's own five scene params
     (`scripts/star_curve_scene_data.py`: the curve, the two dwells, and
     the periods 28 s calm / 3 s loud kept) are HIS data, written with a
     backup and `--revert`. Evidence: `tests/test_star_curve.py`,
     `data/star-curve-study/report.md` and `seed_inverse_check.py`.
     `.claude/skills/radial-effect/SKILL.md` is the binding record.
     Unverified against his live room (standing order 35, no live test
     without his word).

107. `effects/fish.py` (SpotFX-authored on top of #99/#105): W6.1 — THE NOSE
     STOPS WAGGING, AND EVERY NUMBER IS RE-READ AT HIS CRYSTAL'S OWN 30 fps
     (his THIRD room verdict, 2026-11-18, verbatim: "Only thing left is the
     fish needs a little more tuning. Everything else was good. The shape
     outline needs to reach at least a moment where it is either filled with
     fish or trail. Right now, the fish seem to jitter out of the outline
     and so it isn't distinct enough. Also, if we did a highlight of the
     shape in orbits, do it on fish.").
     THE ROW'S FIRST ACT WAS TO MOVE THE RIG. His `crystal` WLED device's
     `refresh_rate` is 30 and a virtual renders at its slowest device, while
     `scripts/check_fish_word_shape.py` had `DT = 1 / 60` — so every #105
     number, including the sweep that chose the heading gain, was read at
     TWICE the live rate, and three separate things in this effect's shaped
     steering are functions of `dt`. Read at 30 fps on #105 as shipped: nose
     WAGS 18.57-27.71 per fish-second, the drawn HEAD's p95 distance from
     the outline band 2.75-8.18 cell pitches (its MIDDLE's p95 up to 7.44),
     the band FILLED over half of full at the best hold frame 44.0-88.2%,
     and — the one nobody had measured at his rate — fish up to 14.5 px OFF
     THE LIT PANEL against 0.00 px on the same seed untold. The smoothness
     bars and the corner bar both still hold at 30 fps (2.80% worst
     lit-cell change against 8%, worst corner 0.72 against 1.0).
     FOUR CAUSES, each arithmetic, each measured before it was changed.
     (1) THE PROPORTIONAL STEER OVERSHOOTS: `omega = d_hd * turn_gain` then
     `hd += omega * dt` corrects `turn_gain * dt` of the heading error per
     frame, which at the shaped 39 /s is 0.65 at 60 fps and 1.30 at 30 —
     past the target, the error alternating sign, re-excited by the marching
     aim and by a clamp that no longer binds. The shaped step is now the
     EXACT first-order form, `k = 1 - exp(-gain_ws * dt)` of the error
     commanded as `d_hd * k / dt` (0.73 at 30 fps, 0.48 at 60, never more
     than the error at any rate), BLENDED by `m_fish` so `m = 0` is
     `TURN_GAIN * 1.0 + (...) * 0.0` — his own expression in IEEE arithmetic
     and not only in algebra — and gated on `ws is not None` besides.
     `WS_TURN_GAIN_X` therefore names a SETTLING TIME rather than a
     per-frame fraction now, which is what makes 12.0 -> 24.0 safe.
     (2) THE CLAMP STOPPED MEANING AN ARC. `omega_max = speed /
     turn_radius_px / WS_TURN_X` is the right angular RATE for a 0.45 px
     circle, but a drawn frame gets `omega_max * dt`, which at the x3 pace
     is 4.7 to 7.2 RADIANS — more than a full turn. Measured: a fish on the
     loop with the wall's glance saturating the clamp (urgency 1.00, omega
     190-214 rad/s) corkscrewed a complete circle every frame and travelled
     20.5 px off the lit panel. NEW CONSTANT `WS_TURN_MAX_RAD_FRAME`
     (pi / 2) is a per-RENDERED-FRAME ceiling on that bound — STAR's own
     `ROTATION_CAP_DEG_FRAME` precedent (#54), a cap per frame whatever
     `dt` — applied as one `np.minimum` inside the existing shape block, so
     the structural guarantee is still the single `np.clip(omega,
     -omega_max, omega_max)` it always was. It cannot bind at `m = 0` by
     arithmetic: the ordinary clamp would need a fish at 214 px/s and this
     effect's own fastest ordinary fish is 4.2x cruise.
     (3) THE AIM WAS SHORTER THAN A FRAME'S TRAVEL, and this is the one that
     owns the wag. The aim is an ARC (`WS_REACH + WS_TARGET_LEAD`, 0.016 of
     the loop = 0.2-1.1 px) while a frame's travel is a LENGTH (1.5-2.4 px
     at 30 fps). Measured frame by frame on the diamond — whose own tangent
     never reverses, so every reversal read there is the effect's: at a
     corner the aim point jumps from one side of it to the other WITHIN one
     frame, the heading error arrives as 90 degrees in a single step, and
     the next three frames bring the fish back (-9, -13, -7 deg). NEW
     CONSTANT `WS_AIM_STEP_X` (1.5) floors the aim arc at that many of each
     fish's OWN frame steps, read per fish from its own speed and converted
     into loop fractions by the loop's measured length; the floor goes on
     the WHOLE aim and not on the lead alone, because a fish ahead of its
     station has `lag` negative and `-WS_REACH + WS_TARGET_LEAD` is exactly
     zero, which aims a fish at its own place. At 60 fps it barely binds
     (one step 0.7 px against the 0.96 px the aim already was), which is
     why #105 never saw it.
     (4) THE WANDER WAS THE ONE UNGATED STEERING TERM: `WANDER_W` 1.0
     against the loop's `WS_SEEK_W` 14 moved the DESIRED heading about 0.7
     degrees a frame, which the shaped gain then chased. It now eases out by
     `m_fish` exactly as the swirl and the beat's kicks already did.
     AND HIS "HIGHLIGHT" IS PERSISTENCE, NOT A HIGHLIGHT. `effects/
     orbits.py` carries exactly four `WORD_SHAPE_*` constants (#102: `FEW`,
     `MANY`, `TRAIL_S` 1.8, `SPEED_X` 4.0) and no shape-time brightness,
     glow or line lift at all — W4.4's option B was framed and never built,
     he settled option A. What makes Orbits' outline read whole is its trail
     OUTLIVING THE REVISIT GAP at x4. #105 had done the opposite here,
     reading both half-lives as smear LENGTHS divided by the pace: 0.20 s of
     trail against a 0.61 s gap (FEW heart) or 0.39 s (MANY), each smear at
     12% of itself when the next fish arrives. NEW CONSTANT
     `WS_TRAIL_GAP_X` (1.0) floors BOTH the body trail's half-life and the
     FEW water trace's at `WS_TRAIL_GAP_X` revisit gaps, the gap being the
     new `_word_shape_revisit_gap()` — the LATCHED lap over the LATCHED
     count at this frame's pace, so a fish leaving mid-shape cannot step it,
     and ZERO before the entries exist. The floor is RAMPED BY `m` like
     everything else here: applied flat it would step the half-life from
     0.165 s to 0.61 s on the form's first frame, which his standing rule
     forbids and Orbits' own W1.3 finding (a lingering trail's per-frame
     decay is hyperbolic in its half-life) says would be visible. Neither
     `trail_decay` nor `ripple_life` is ever written, so the release's end
     restores his values exactly, as before.
     AND THE ORDINARY WAKE EASES OUT OF THE WATER A SHAPED FISH SWIMS
     THROUGH: NEW CONSTANT `WS_WAKE_FADE` (0.0), applied to the ordinary
     per-fish tail deposit's amplitude by that fish's own `m_fish` — never
     to the TRACE's deposit, which IS the line, and never to
     `ripple_amount`, which stays his. Chosen by measurement: the row
     attributes the off-band light between the BODY layer (`eff.trail`) and
     the WATER layer (`eff.wake`) at the frame the bar is read at (FEW 15.2
     / 14.4, MANY 13.8 / 7.7), and easing the wake out costs the band
     NOTHING, lifts the band/off-band ratio 7.8x -> 10.5x and takes 2.8
     points OFF the white share.
     TWO MECHANISMS WERE BUILT AND ARE NOT SHIPPED, both recorded as
     constants that re-measure them rather than as prose alone.
     `WS_FLAP_X` (None): easing the drawn flap toward the tail drive's own
     GLIDE size under a shape lifts the ratio 7.8x -> 12.6x, so the
     attribution was right — but it costs SEVEN points of the band he asked
     for (77.8% -> 70.5% filled) and four of white, because the band is one
     cell pitch wide and the tail's throw lands IN it as often as beside it.
     `WS_TRACE_MANY` (False): extending the FEW-only water trace to MANY
     moved the band 0.0 points and cost five of white — with six fish the
     revisit gap is already 0.39 s and the floored trail covers it, so W1.4's
     scoping reason survives after all. A one-pole on the shaped turn
     command (STAR's `_govern_rotation` shape, state `p_om`, in rendered
     frames) was built and REMOVED: swept over 0 to 4 frames it barely
     touched the wag (6.00 -> 4.86) and took the worst corner 1.04 -> 10.73
     cell pitches and the band filled 75.6% -> 29.2%.
     `WS_TURN_X` was re-swept at 30 fps and KEPT at 0.10: 0.15 measured 0.75
     cell pitches of worst corner against 0.79, inside two seeds' noise, and
     would have broken the "a turn circle under half a cell pitch" sentence
     `tests/test_fish_word_shape.py` pins for nothing.
     MEASURED AT HIS OWN 30 fps, after: nose wags 0.43-6.57 per fish-second
     (from 18.57-27.71; many-diamond MEETS the plan's 0.5 bar, and the
     OUTLINE's own tangent-reversal floor is 1.29-1.64 on the heart and 0.00
     on the star and the diamond), the drawn HEAD's p95 2.07-3.40 cell
     pitches (from 2.75-8.18; a PERFECT fish's own p95 is 1.32-2.14, since
     his fish is 4.33 cell pitches long and its nose is half of that ahead,
     so the plan's 1.0-pitch bar is unreachable at his `blob_size` —
     arithmetic, not tuning), worst corner 0.79 cell pitches against the 1.0
     bar on the worst of three seeds, 0.46-0.50 px past the wall's own
     landing line and 0.00 px past the LIT silhouette (from 20.65 and
     13.76), and the smoothness bars at 2.80% / 11.4%. Both of the row's own
     new bars — 95% of the band over 128/255 at the fullest hold frame, and
     band/off-band 20x at that same frame — are MISSED and reported with the
     per-row numbers and the graded renders of the frame they are read at;
     white stays an open exceedance under his standing option A
     (2026-11-17, ship as built, his to judge by eye).
     No vendored line changed; `effects/fish.py` is SpotFX-authored (#21)
     throughout. Evidence: `scripts/check_fish_word_shape.py` (twelve
     sections, 30 fps by default with `--fps 60` as the cross-check; section
     1 reads IDENTICAL against the pinned pre-change module at BOTH rates)
     and `tests/test_fish_word_shape.py`.
     `.claude/skills/fish-effect/SKILL.md`'s ROW W6.1 section is the binding
     record. Unverified against his live room (standing order 35, no live
     test without his word — and his word on W5 stands, "just deploy when
     ready").

108. `effects/melt.py` (vendored Melt, on top of #92): THE PHASE IS
     RE-ANCHORED WHEN `speed` CHANGES (the Admiral, 2026-12-01: "the melt
     effect speeds up wildly during these transitions... It happens when I
     change house modes"). The vendored render reads `t1 = self.time(speed
     * 5, timestep=self.timestep)`, so the drawn phase is the PRODUCT
     `timestep * speed`, and a house mode's 5 s `speed` glide
     (`spectra/services/house.py::_apply_motion`/`_restore_motion`, ~150
     distinct values through the tween) re-scaled the WHOLE clock
     accumulated since `on_activate` on every tween frame — a sweep
     proportional to the instance's uptime (183x the resting rate at 1 h
     32 m, past the frame rate, i.e. a strobe, past 8 h). `render_hsv` now
     rescales `self.timestep` by `prev_speed / speed` whenever `speed`
     changes (tracked in the new class attribute `_phase_speed`), wrapped
     at `2 * _conversion_factor / speed` — a whole number of both `t1`'s
     (x5) and `t2`'s (x6.5) periods, so the wrap moves neither phase and
     `timestep` stays bounded across many changes. The phase is now an
     INTEGRAL of speed rather than a product with it; byte-identical
     whenever `speed` is steady. Evidence: `tests/test_melt_speed_glide.py`
     + `scripts/check_melt_speed_glide.py`. `.claude/skills/melt-effect/
     SKILL.md`'s "THE PHASE MUST STAY CONTINUOUS ACROSS A `speed` CHANGE"
     section is the binding record.

109. `devices/__init__.py` (the base Device, on top of #93): A LIVE
     `pixel_count` CHANGE ON AN ALREADY-ACTIVE DEVICE NOW RESIZES
     `self._pixels` ITSELF (the Admiral, 2026-12-06: growing the Holiday
     Strip, WLED/DDP, from 100 to 200 LEDs). `self._pixels` was otherwise
     only (re)sized in `activate()`, never called again on a device that
     is already active, so it stayed the OLD size forever once the room
     was up — his own live PUT to `/api/devices/{id}` returned 400,
     "could not broadcast input array from shape (200,3) into shape
     (100,3)", from `clear_virtual_segments`'s flush-on-deactivate
     zero-fill assigning a NEW-length array into the OLD-size buffer.
     `update_config` now resizes `self._pixels` to the new `pixel_count`
     right after config validation, before segment re-sync or any
     flush-on-deactivate zero-fill runs, keeping existing pixel values
     (truncated or zero-padded) rather than clearing them. `clear_virtual_
     segments` also now clips the range it zeroes to `self._pixels`'s
     actual bounds, sizing the zero-fill from that clipped range rather
     than the segment's own width, so the same crash can't recur
     regardless of which side — segment metadata or the pixel buffer —
     catches up to the new length first. Evidence:
     `tests/test_device_live_resize.py`.

110. `effects/twinkle.py`, `effects/retro_chase.py` (both ENTIRELY NEW,
     SpotFX-authored) + `effects/holiday_bulbs.py` (NEW, the clump/gap
     bulb model they share) + a two-entry addition to `device_model.py`
     (`STRIP_PHASE_EXCEPTIONS`): THE HOLIDAY LOOKS (the holiday effects
     plan, `data/holiday-effects-plan/report.md`; the Admiral, 2026-12-01:
     "a 'twinkle' effect for Christmas Classic and Christmas Warm ...
     similar to the wled twinkle fox ... In addition to twinkle, I want a
     retro chase, similar to old school christmas lights"). Not in the
     fork source at `/home/javi/ledfx-src`; shipped pre-tuning-gate
     (`docs/ADDING_EFFECTS.md`) and then cleared it live, 2026-12-06
     ("Tune now", "Chase", "Done") — every default he watched is what
     already shipped, unchanged, and
     `scripts/seed_holiday_effect_scenes.py` (the `holiday-scenes` skill)
     now seeds "Holiday Twinkle" and "Holiday Chase" with them, added to
     the house rotation the same way House Fish is.

     `holiday_bulbs.py` answers his own question — "I am concerned that my
     string lights [...] and the actual strips, which have higher density
     lights will need different treatments [...] do we need separate
     effect settings for strips and strings" — with two shared fixture
     settings rather than a second code path: `clump_size` (consecutive
     LEDs acting as one bulb — FREE in light, measured mean luminance
     0.193-0.199 across clump 1..12 on a 560-px strip) and `gap_size`
     (LEDs left dark between bulbs — COSTS light in proportion to
     `clump/(clump+gap)`), his own 2026-12-06 numbers ("clump = 3
     consecutive LEDs... gap = 6 LEDs, so a dense strip reads like a
     string of lights"). `layout()` turns them into a per-pixel bulb index
     and a lit/gap mask; `hash01` is a deterministic integer-avalanche
     hash (not `fract(sin(x) * large)`, which loses uniformity over the
     tens of thousands of fade-counter ticks an evening produces) behind
     every per-bulb die in both effects, so a clump/gap change or a live
     strip resize re-lays the string without re-rolling it.

     `twinkle.py` is a port of FastLED's TwinkleFox (Mark Kriegsman, Dec
     2015 — what WLED's own "Twinklefox" is itself a port of): every bulb
     on its own clock and rate (spread up to 2.9x), an attack-decay fade
     rather than a sine breath, a density gate drawn once per fade rather
     than per frame, and `coolLikeIncandescent` cooling a dying bulb
     toward amber (scaled up from FastLED's own ~3%/5% — too small to see
     — to `COOL_MAX` 0.55, a named deviation). `retro_chase.py` is the old
     multifunction string: N interleaved channels lit one at a time, a
     hard integer step with nothing interpolated between two steps, and a
     per-bulb colour fixed from the colour set's gradient rather than
     drawn per frame — the Admiral's own correction of the first draft
     ("It must not move smoothly. It stutters across in blocks, slowly:
     discrete steps, block by block") is the whole spec, held by keeping
     `rise_ms`/`decay_ms` well under `1000 / step_hz` so the incandescent
     tail never bridges one step into the next.

     Both effects integrate their own clock (`self._phase += rate * dt`,
     never `accumulated_time * rate`) to avoid the melt speed-glide bug
     (#108, `tests/test_melt_speed_glide.py`) under a house mode's motion
     glide, and both register their motion-scaled param (`rate` 0..0.45,
     `step_hz` 0..2.5) so the holiday strip's Standard `motion` hook of
     0.8 lands on the resting number they were designed around (0.36
     fades/s, 2.0 steps/s) — `spectra/services/house.py::_apply_motion`'s
     linear map, asserted in each effect's own test. Neither effect
     subscribes to audio, carries a `phase`/`phase_progress` pair, or
     joins `STRIP_PHASE_EFFECTS`/`morph.supported_effects`/the sequencer;
     `STRIP_PHASE_EXCEPTIONS` names both with the reason ("we won't use
     this for music, it should only be on for house modes") — the
     Admiral's own structural partition between the holiday looks and the
     music show. Evidence: `tests/test_holiday_bulbs.py`,
     `tests/test_twinkle.py`, `tests/test_retro_chase.py` (shared harness:
     `tests/holiday_harness.py`), `scripts/check_holiday_help_topics.mjs`.
     `.claude/skills/twinkle-effect/SKILL.md` and `.claude/skills/
     retro-chase-effect/SKILL.md` are the binding records. Verified
     against his live room, 2026-12-06, and seeded as "Holiday Twinkle"/
     "Holiday Chase" (`.claude/skills/holiday-scenes`).

111. `effects/twinkle.py` (SpotFX-authored on top of #110): THE RESTING
     RATE DROPPED 75% (the Admiral, 2026-12-07: "they twinkle too often" /
     "lower it by 75%", then "change the code per your rec for twinkle
     rate" once a scene-level `rate` override alone did not survive
     Standard house mode — Standard's own motion-0.8 hook kept overwriting
     it back to #110's 0.36). `RATE_MIN, RATE_MAX` 0..0.45 -> 0..0.1125 and
     the schema default 0.36 -> 0.09 (`config/effect_params.json`'s
     mirrored registry entry and scene default moved with it), so the
     holiday strip's Standard motion-0.8 hook now lands on 0.09 fades/s
     rather than 0.36 — #110's own landed numbers, superseded. A scene
     authored at the old 0.36 is CLAMPED ON LOAD rather than rejected
     (`spectra/models/scene.py`'s `TWINKLE_RATE_MAX`, same mechanism and
     reason as `RADIAL_BASE_ROTATION_MAX`, #106 — fx's own
     `_apply_config(validate=True)` drops the whole device-entry write on
     a schema mismatch, not just the one field). `retro_chase.py`'s
     `step_hz` range/default and every other effect's speed are untouched.
     Evidence: `tests/test_twinkle.py`'s new ceiling/clamp cases.
     `.claude/skills/twinkle-effect/SKILL.md` and `.claude/skills/
     retro-chase-effect/SKILL.md` are the binding records.
112. REMOVED (HOUS-319-1 round 4, option 3, 2026-12-24) — was: `virtuals.py`
     + `host.py` (SpotFX-authored, on top of #36), A SCOPED BLACKOUT LEAVES
     EVERYONE ELSE LIT (HOUS-319-1 revision round 3, item C).
     `Virtuals.create_from_config`'s `blackout_scope` (threaded through
     `FxHost.start`) narrowed `blackout` to a given set of virtual ids for
     the HELD ROOM'S QUIET REDARKEN's own quiet-stack rebuild. Round 4
     found the rebuild itself kept producing new visible-change defects
     (items D/E/F/G) one teardown consequence at a time; the redarken was
     rebuilt as an ENGINE STAND-DOWN that never tears the live stack down
     at all (`spectra/services/night_held_dark.py`'s own module docstring
     has the full reasoning), so there is no teardown left for a scoped
     blackout to narrow. `blackout_scope` and `Virtuals.
     kept_on_stored_effect` were removed end to end along with it; `#46`'s
     freeze-naming extension for a scoped activation (added here) was
     reverted too, with nothing left to protect against. This entry is
     kept, marked removed, rather than renumbered, so an earlier reference
     to "#112" in a commit message or another doc still resolves to
     something.
113. `virtuals.py` (`Virtual.set_effect`, vendored, on top of #29/#63/#68):
     A NONE EFFECT IS REFUSED BEFORE ANYTHING IS TOUCHED. The 2026-12-25
     watchdog kill (`data/spectra-watchdog-1225/report.md` §5.1 and §8
     item 4 — `spectra.service` SIGABRT-ed by its systemd watchdog with
     every render thread alive in the core dump) rests on a virtual that
     was `.active` with no rendering effect: the render thread keeps
     pacing, `thread_function`'s gate never assembles, no
     `VirtualUpdateEvent` is fired again, and SPECTRA's render-plane
     dead-man (`spectra/services/frame_watchdog.py`) withholds its pings
     until systemd kills the process. `set_effect(None)` is one reachable
     way into exactly that state, and `utils.py Registry.create()` answers
     None — with a warning and no raise — for any effect type not in the
     registry; three callers hand its result straight to `set_effect`
     (`facade.py`'s `_effects_put` type-switch and colour-key branches,
     `spectra/services/night_held_dark.py`'s `_black_out`/
     `_restore_effects`). The vendored method cleared the active effect,
     attached the None, logged `"No effect was set (effect is None).
     Skipping activation"` at WARNING and returned, so the virtual was
     left stranded. It now refuses at the TOP of the method, before the
     transition/clear branches run: nothing changes, the virtual keeps
     driving whatever it was driving, and the refusal is an ERROR naming
     the virtual. Deliberately NOT a raise: `set_fallback()` calls
     `set_effect` from the RENDER THREAD with no handler, so an exception
     here would kill the very thread the change exists to protect — and
     every API caller already reads the live instance back
     (`facade.py _verify_effect_took`) and reports a write that did not
     take. The dead inner None branch is gone with it. Evidence:
     `tests/test_render_dead_man.py`'s section 4 (a real headless `FxHost`
     over a vendored dummy device, in a fresh interpreter).
114. `virtuals.py` (vendored) and `effects/temporal.py` (vendored): one turn of
     each render loop is its own method, so stepped mode (`fx/stepped.py`,
     SpotFX-authored) can take the turns itself. `Virtual.render_once()` is the
     body of `thread_function`'s loop; `TemporalEffect.step_once()` runs
     `effect_loop` once and returns the seconds until the next. Both threads
     call them, so live behaviour is unchanged.
115. `devices/hue.py` (vendored): no entertainment session is scheduled or
     started while the light-ownership record names `engine`
     (`_trigger_reconnect`, `_activation_unwanted`). Starting a session
     switches on every bulb in the area, and the driver's own frame-driven
     retry would otherwise do that under the other engine. `devices/wled.py`
     (vendored): `reconcile_address` adopts no new address then, since that
     repoints a live sender at the light.
116. `devices/__init__.py`, `devices/e131.py` (vendored): while output is
     halted (`fx/device_output.halt`, a stand-down holding the last picture)
     `_emit_frame` hands a device nothing and `E131Device.deactivate` sends no
     blackout. `Devices.async_deactivate_devices` logs a device that fails to
     stop and goes on to the next, so one bad sender cannot leave the rest
     open.
117. `devices/hue.py` (vendored): `_do_handshake_with_timeout` sends what the
     DTLS buffer still holds before it waits for the bridge. mbedtls writes the
     last flight again when an answer is over 1 s late, but python-mbedtls
     sends from its buffer on a WantWrite error and never on the WantRead path
     where that flight lands, so one lost datagram failed the open. A send the
     socket refuses there (any OSError, not only a full buffer) is left for the
     next attempt, so a refusal of another kind ends as the timeout unnamed.
     Pinned by `tests/test_hue_dtls_handshake.py`.
