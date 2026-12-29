"""The SPECTRA app — its own FastAPI application, its own PROCESS
(python -m spectra, spectra.service). The S3 process split is DONE: the
spot-effects process no longer mounts or starts anything under spectra/ —
it serves /spectra/* through a thin reverse proxy (services/spectra_proxy)
so the owner's port-8000 addresses survive verbatim. The split exists
because one shared interpreter let spot-effects' 90 ms–5 s GIL bursts
freeze every render thread (the 2026-08-13 frame-rate diagnosis, verdict +
§c); process isolation is what made the old LedFX path smooth.

Runtime: the evolution engine (services/engine — bridge + drift conductor
+ response engine). The bridge reaches spot-effects over real sockets
(ws://127.0.0.1:$SPOTFX_PORT/ws) — the same URLs it used in the shared
process, which is why the split needed no bridge change. _standalone()
owns the engine start/stop pair (Starlette never runs a mounted sub-app's
lifespan, so the host has always owned it — the split changed which host,
nothing else).

S3: light ownership + the SPECTRA LIVENESS ENDPOINT CONTRACT live in
api/ownership.py — GET /spectra/api/liveness serves per-virtual frame-flush
freshness through the real render path (never delete or repoint without the
Admiral's word). /api/status stays the human status surface; the liveness
contract is the checker's.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from spectra import config
from spectra.api import lyric_events as lyric_events_api
from spectra.api import lyric_matches as lyric_matches_api
from spectra.api import sung_labels as sung_labels_api
from spectra.api import analysed_plan as analysed_plan_api
from spectra.api import upcoming as upcoming_api
from spectra.api import energy as energy_api
from spectra.api import drop_sequences as drop_sequences_api
from spectra.api import calibrations as calibrations_api
from spectra.api import capture_queue as capture_queue_api
from spectra.api import engine as engine_api
from spectra.api import night_run as night_run_api
from spectra.api import timing as timing_api
from spectra.api import light_show as light_show_api
from spectra.api import house as house_api
from spectra.api import house_program as house_program_api
from spectra.api import house_looks as house_looks_api
from spectra.api import house_audio as house_audio_api
from spectra.api import second_account as second_account_api
from spectra.api import house_plan as house_plan_api
from spectra.api import video_recorder as video_recorder_api
from spectra.api import (av_sync, device_preview, devices as devices_api,
                         feedback, fire_history,
                         flare_preview, gradient2d, intensity_scale, journey,
                         ownership, preview, registry, room_controls,
                         room_effects as room_effects_api, room_preview,
                         room_view as room_view_api, rooms,
                         scenes, sequencer, settings_console, show_review,
                         sonic_usage, spec, test_session, testbed, triggers,
                         tv_feed as tv_feed_api, tv_launch as tv_launch_api,
                         tv_probe as tv_probe_api)


class SPAStaticFiles(StaticFiles):
    """Serve the SPECTRA SPA with index.html fallback for client routes.

    Cache-Control: hashed files under /assets/ are content-addressed (a
    new build always produces a new filename), so they're safe to cache
    forever. index.html — and the SPA-fallback response served here for
    any unknown client route — is what NAMES those hashed files, so it
    must revalidate on every request; with no Cache-Control at all,
    browsers apply heuristic caching and can reuse a stale index.html
    without revalidating, pinning a phone to an old bundle indefinitely
    even though the new build is deployed and served correctly (see
    docs/agents/ui-infra-and-tests.md's "SPA index.html must never be heuristically cached").
    """

    async def get_response(self, path: str, scope):
        from starlette.exceptions import HTTPException as StarletteHTTPException
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as e:
            if e.status_code != 404:
                raise
            response = await super().get_response("index.html", scope)
            path = "index.html"
        if path.startswith("assets/"):
            response.headers["cache-control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["cache-control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    app = FastAPI(title="Disco Lights", version="0.1.0")

    # THE KIOSK VIEW's framing header (song-layout-plan, data/ui-layout-
    # plan/report.md's kiosk section): Home Assistant hosts `/?kiosk=1` in
    # a dashboard-tab iframe, which the browser refuses outright with no
    # `frame-ancestors` allow-list. Set unconditionally (not just for
    # kiosk requests) — the header only ever RELAXES framing for the
    # named origins and has no other effect, so a non-kiosk page carries
    # it for free rather than needing a second code path to decide when
    # to add it. See config.kiosk_frame_ancestors's own docstring for why
    # an HTTPS Home Assistant view (the phone app's remote access) is NOT
    # covered by this and is not expected to be.
    @app.middleware("http")
    async def _kiosk_frame_ancestors(request, call_next):
        response = await call_next(request)
        origins = config.kiosk_frame_ancestors()
        response.headers["Content-Security-Policy"] = (
            "frame-ancestors " + (" ".join(origins) if origins else "'none'"))
        return response

    app.include_router(scenes.router)
    app.include_router(sequencer.router)
    app.include_router(registry.router)
    app.include_router(journey.router)
    app.include_router(room_preview.router)
    app.include_router(flare_preview.router)
    app.include_router(preview.router)
    app.include_router(engine_api.router)
    app.include_router(ownership.router)
    app.include_router(room_controls.router)
    app.include_router(device_preview.router)
    app.include_router(devices_api.router)
    app.include_router(settings_console.router)
    app.include_router(triggers.router)
    app.include_router(fire_history.router)
    app.include_router(analysed_plan_api.router)
    app.include_router(upcoming_api.router)
    app.include_router(drop_sequences_api.router)
    app.include_router(feedback.router)
    app.include_router(show_review.router)
    app.include_router(intensity_scale.router)
    app.include_router(energy_api.router)
    app.include_router(sonic_usage.router)
    app.include_router(spec.router)
    app.include_router(gradient2d.router)
    app.include_router(av_sync.router)
    app.include_router(test_session.router)
    app.include_router(timing_api.router)
    app.include_router(testbed.router)
    app.include_router(sung_labels_api.router)
    app.include_router(lyric_matches_api.router)
    app.include_router(lyric_events_api.router)
    # TV display plan phase 0 (data/tv-display-plan/plan.html PR 0.1): the
    # probe page at /tv/probe. Registered BEFORE any future static mount a
    # later phase might add at "/tv" (the TV app shell, PR 1.1) — an
    # explicit route always wins over a later-registered Mount with the
    # same prefix, so this ordering is what keeps /tv/probe reachable once
    # that mount exists.
    app.include_router(tv_probe_api.router)
    # TV display plan phase 1 (PR 1.2): the TV app's one WebSocket feed.
    app.include_router(tv_feed_api.router)
    # TV display plan phase 1 (PR 1.6): "one tap" — put-on-tv + its config.
    app.include_router(tv_launch_api.router)
    # BEFORE rooms: `/rooms/capture-queue` must never be eaten by a
    # `/rooms/{room_id}` pattern.
    app.include_router(capture_queue_api.router)
    app.include_router(calibrations_api.router)
    app.include_router(night_run_api.router)
    app.include_router(rooms.router)
    app.include_router(room_view_api.router)
    app.include_router(house_plan_api.router)
    app.include_router(room_effects_api.router)
    app.include_router(light_show_api.router)
    app.include_router(house_api.router)
    app.include_router(house_program_api.router)
    app.include_router(house_looks_api.router)
    app.include_router(house_audio_api.router)
    app.include_router(second_account_api.router)
    app.include_router(video_recorder_api.router)

    @app.websocket("/api/ws")
    async def ws_endpoint(ws: WebSocket):
        from spectra.services.ws import ws_manager
        await ws_manager.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            ws_manager.disconnect(ws)

    @app.get("/api/status")
    async def status():
        import sys as _sys

        from spectra.engine_port import light_engine
        from spectra.services import (color_journey, engine, house_plan,
                                      scene_store, sequencer_store)
        room = color_journey.load_room()
        seq = sequencer_store.load_config()
        return {
            "app": "SPECTRA",
            "increment": "S3",
            # 0.001 in the standalone process (_standalone sets it — the
            # Stage-1 GIL mitigation); interpreter default elsewhere. The
            # process-split spec asserts this on the real child process.
            "switch_interval_s": _sys.getswitchinterval(),
            "scenes": len(scene_store.list_all()),
            "sequencer_enabled": seq.enabled,
            "bridge_connected": engine.bridge.connected,
            "engine_dark": engine.executor.mode == "recording",
            "light_ownership": light_engine().owner(),
            "house_plan_problem": house_plan.problem(),
            "room_journey_degrees_per_min": room.journey.degrees_per_min,
            "room_wheel_position_deg": room.wheel_position_deg,
        }

    # THE TV APP SHELL (PR 1.1) — registered BEFORE the catch-all "/" SPA
    # mount below: Starlette tries routes in registration order, and a "/"
    # Mount with html=True fallback matches every path, so it would eat
    # "/tv/*" before a later-registered "/tv" mount ever got a chance.
    # /tv/probe (phase 0's explicit route, registered earlier via
    # include_router) still wins over EITHER mount, since an explicit Route
    # is tried — and matches — before any Mount reaches it.
    if config.TV_DIST.exists():
        app.mount("/tv", SPAStaticFiles(directory=str(config.TV_DIST), html=True),
                  name="spectra-tv")

    if config.WEB_DIST.exists():
        app.mount("/", SPAStaticFiles(directory=str(config.WEB_DIST), html=True),
                  name="spectra-app")
    else:
        @app.get("/")
        async def no_ui():
            return RedirectResponse(url="/spectra/api/status")

    return app


@asynccontextmanager
async def _standalone_lifespan(app):
    """The SPECTRA process's startup/shutdown pair. Module-level so the
    lifecycle specs enter the REAL sequence, not a re-enactment."""
    import asyncio
    import logging
    import os

    logger = logging.getLogger("spectra")
    from spectra.services import (activation_report, ambient_music_gate,
                                   dark_fixture_watch, device_preview, engine,
                                   flare_preview_hold, frame_watchdog,
                                   handover, known_buffer, night_run,
                                   ownership_reconciler, param_watchdog)
    # THE HOUSE PROGRAM'S MODE (spectra/services/house_program.py): while
    # the record names the other engine, the house mode the music follows
    # is the house program's, read from it once a second. Started before
    # anything can reach the lights, because from here the music show
    # waits for its first answer before it takes them. Asks nothing while
    # this process holds the lights.
    from spectra.services import house_program
    house_program_task = house_program.start()
    await engine.start()
    await device_preview.start()
    # A SELF-TAKEN NIGHT ORPHANED BY A CRASH, and this MUST run before the
    # resume below. The self-taking night (spectra/services/night_take.py)
    # takes a released room itself and gives it back on every way out — but
    # a crash skips every exit path, leaving the ownership record saying
    # SPECTRA owns a room nobody asked for and the night's disk record
    # stuck at "running" with no terminal state for the house's own re-dark
    # to catch. Left to run first, `resume_own_room()` would re-activate
    # the stack and resume his SHOW: his house coming on at 2am, through a
    # door the quiet take itself never opens. So the orphan is found, the
    # night is stamped failed-by-crash and re-posted, and the room goes
    # back to `released` — after which the resume sees a released room and
    # takes its own unchanged early return. A no-op on every ordinary
    # start (nothing on disk, nothing to do).
    #
    # Its own `redarken` half (HOUS-319-1) stamps "not yet known" rather
    # than claiming the resume below already landed — `night_held_dark.
    # confirm_crash_resume()` a few lines down re-stamps it with the real
    # result once that resume has actually run.
    orphan_recovery = await night_run.recover_orphaned_night()
    # HOUSE LIGHTING keeps the last picture across a restart (spectra/
    # services/house_restart.py): the resting layer's levels, off fixtures,
    # rate caps, withheld (lent / off) fixtures and the Hue areas it held
    # are re-installed BEFORE the stack comes up, so the very first frame
    # already carries them. A no-op unless a mode is set and SPECTRA owns.
    from spectra.services import house_restart
    house_restart.prepare_for_resume()
    # Restart mid-reign: if the ownership record says spectra owns, the
    # live stack reactivates itself through the guarded activation path
    # (grant + readiness gate). Failure stays dark-but-owned and keeps
    # serving — liveness 503 is the alarm.
    resumed_ok = await handover.resume_own_room()
    # THE OTHER HALF of the redarken crash-recovery above: now that the
    # resume has actually run, tell its real result to the orphaned
    # night's record, if there was one (a no-op with an empty run_id).
    from spectra.services import night_held_dark
    await night_held_dark.confirm_crash_resume(
        str((orphan_recovery.get("redarken") or {}).get("run_id") or ""),
        bool(resumed_ok))
    # A flare preview's live hold (spectra/services/flare_preview_hold.py)
    # can't survive a restart on its own — its release deadline is
    # in-memory only, same as preview_pause's own `_until`, and dies with
    # the old process. Same shape as fx/light_ownership.py's own
    # recover_stale_handover(): a durable, timestamped record, landed back
    # to a known-safe state at startup because a restart is proof nothing
    # is still managing it. Must run AFTER resume_own_room() re-activates
    # the live stack — reverting is itself a real fx_seam write.
    await flare_preview_hold.recover_stale_hold()
    # Same shape for the AV-sync flash-pattern driver (spectra/services/
    # av_sync_pattern.py): a pre-pattern snapshot still on disk at startup
    # means the process died mid-pattern — land it back rather than leave
    # the room parked white. Bounded runs (≤30 s) make this rare; the file
    # makes it harmless.
    from spectra.services import av_sync_pattern
    await av_sync_pattern.recover_stale_pattern()
    # THE SYNCED VIDEO RECORDER (spectra/services/video_recorder.py): a
    # manifest still saying `recording` is proof the process that owned
    # that capture died. Land it to `interrupted` — partial audio kept and
    # probed — and stop any capture child orphaned by the dead process, by
    # its exact pid and only after /proc confirms it is that recording's
    # own. River's limit: a capture must never outlive Spectra. A no-op
    # with nothing on disk, which is every ordinary start.
    from spectra.services import video_recorder
    await video_recorder.recover_interrupted()
    # And the other half: a VIDEO JOB that was running when the process
    # died. Its worker child may well have finished while we were down
    # (its result is a file in the job's own directory), so adopt that;
    # anything else lands as `interrupted` with the sentence that says the
    # uploaded file is kept and it can be run again. Never a card that
    # sits at "Matching..." for ever.
    from spectra.services import recorder_runner
    recorder_runner.recover_jobs()
    # Freeze state is in-memory only on the fresh HueDevice objects
    # resume_own_room() just built (fx/devices/hue.py's own docstring) — a
    # restart while ambient was genuinely holding a quiet room would
    # otherwise silently drop the takeover while the room bar still shows
    # it ON. Routed through the gate (services/ambient_music_gate.py), NOT
    # a blind reconcile(True, ...): ambient_enabled holds immediately
    # regardless (unconditional by design), but the ambient_on_music_pause
    # branch needs a real playback read first — the bridge hasn't
    # connected yet at this exact point, so is_playing() reads unknown and
    # the gate correctly holds off rather than freezing a room that might
    # actually be mid-song; the first real bridge broadcast moments later
    # (engine.py's _on_track_uri) picks the hold back up automatically once
    # playback is confirmed quiet. This is also where a press made while
    # the room was RELEASED (phase "unavailable") finally lands — the
    # intent was stored, never dropped. No-ops fast when Ambient is off.
    await ambient_music_gate.reconcile_now()
    # A Hue area that came up frozen for the restart but that nothing holds
    # any more streams again (one-shot; house_restart.after_resume).
    await house_restart.after_resume()
    watchdog_task = asyncio.create_task(
        frame_watchdog.run_supervised(), name="spectra-frame-watchdog")
    # Record-vs-reality reconciler (report gate e3, 2026-08-13 two-writers
    # incident): while THIS process owns, no foreign realtime source may
    # hold her WLEDs. The second half of the original check — the retired
    # LedFX program's unit must be inactive — went with that program, and
    # so did the spot-effects-side reconciler that was its mirror.
    reconciler_task = asyncio.create_task(
        ownership_reconciler.run_supervised(), name="spectra-ownership-reconciler")
    # Ambient's own status-honesty verifier (2026-08-15 overnight defect —
    # ambient_music_gate.py's module docstring, "Status honesty"): a
    # claimed hold otherwise only ever gets re-checked by a state-changing
    # write, so under "always" mode it can go stale forever once genuinely
    # held. GET-only, own short cadence, independent of bridge broadcasts.
    ambient_verify_task = asyncio.create_task(
        ambient_music_gate.run_supervised(), name="spectra-ambient-verifier")
    # The flare preview hold's OWN safety mechanism (its module docstring:
    # "deadline-driven, not close-driven") — an always-on sweep checking
    # every SWEEP_INTERVAL_S whether a hold's deadline has lapsed and
    # reverting it if so. This is what actually protects a browser-closed/
    # connection-dropped session; recover_stale_hold() above only covers
    # the separate restart case.
    flare_preview_sweep_task = asyncio.create_task(
        flare_preview_hold.run_supervised(), name="spectra-flare-preview-sweep")
    # The param orphan watchdog (owner ask 2026-08-21, after an effect was
    # left stuck running backwards with nothing holding it there): every
    # SWEEP_INTERVAL_S, any engine-baselined effect param sitting away from
    # its baseline with no pending release, no drift mechanism and no tween
    # in flight for ORPHAN_GRACE_S gets restored — loudly (WARNING log,
    # fire_history "watchdog" bucket, a count on /api/liveness). Stands
    # down by itself while the engine is dark or a preview holds the room.
    param_watchdog_task = asyncio.create_task(
        param_watchdog.run_supervised(), name="spectra-param-watchdog")
    # The activation report's recheck (owner ruling 2026-08-21, spectra/
    # services/activation_report.py): a take-back/resume that had to skip
    # a light it could not reach is a snapshot — every RECHECK_INTERVAL_S
    # the still-dark lights are re-asked (same probe device_gaps uses),
    # marked recovered the moment they confirm, and a driver that never
    # resolved its address is re-initialized so a fixed light rejoins the
    # running show on its own. Idle-cheap when nothing was skipped.
    activation_recheck_task = asyncio.create_task(
        activation_report.run_supervised(), name="spectra-activation-recheck")
    # THE DARK FIXTURE WATCH (his tv-backlight reports, 2026-08-15 and
    # 2026-09-06 — spectra/services/dark_fixture_watch.py): every
    # SWEEP_INTERVAL_S, each fixture SPECTRA is actually pushing frames at
    # is asked what it is doing, and one that has read back dark or gone
    # for FAULT_AFTER_S is NAMED — CRITICAL log, and on every status
    # surface that reported healthy over exactly that state. The activation
    # recheck above only ever re-asks lights that were already dark at
    # activation, so a fixture that goes mid-show was invisible without
    # this. Read-only: it never writes to a fixture and never restarts
    # anything. Stands down by itself while SPECTRA is not driving the room.
    dark_fixture_task = asyncio.create_task(
        dark_fixture_watch.run_supervised(), name="spectra-dark-fixture-watch")
    # THE KNOWN AUDIO BUFFER (card 1ylu, 2026-09-17 — spectra/services/
    # known_buffer.py): River publishes how far his sound is running
    # behind on its own loopback surface, and SPECTRA MIRRORS it. TWO
    # feeds, one record: the SSE subscriber carries a STEP (a drain) the
    # instant River emits it, and the poll is the slow ramp's backstop on
    # his own known_buffer_update_period_s. Both are read-only HTTP to
    # 127.0.0.1 and neither touches a light; with the setting empty both
    # idle. Nothing they ingest reaches the show clock while the
    # application gate is shut (floor_clamped) — see that docstring.
    known_buffer_poll_task = asyncio.create_task(
        known_buffer.run_poll_supervised(), name="spectra-known-buffer-poll")
    known_buffer_sse_task = asyncio.create_task(
        known_buffer.run_sse_supervised(), name="spectra-known-buffer-events")
    # THE PLAYER'S OWN CLOCK and THE SPEAKER CLOCK (the Admiral's plan,
    # 2026-12-01 — spectra/services/{player_clock,speaker_clock}.py).
    # The first pipes a read-only program into `docker exec` and reads the
    # Spotify desktop client's MPRIS Position ~20x a second, so SPECTRA
    # stops interpolating a 5 s Web API poll and sees a song boundary
    # within one sample. The second reads the two fixed snapcast terms and
    # composes every delay between that position and his ears. BOTH IDLE
    # while `player_clock_enabled` is off (the shipped default), NEITHER
    # adds a Spotify Web API request, and nothing reaches the show clock
    # without `speaker_clock_apply` AND a stored calibration — see those
    # docstrings' APPLY GATE.
    from spectra.services import player_clock, speaker_clock
    player_clock_task = asyncio.create_task(
        player_clock.run_reader_supervised(), name="spectra-player-clock")
    speaker_clock_task = asyncio.create_task(
        speaker_clock.run_snapcast_supervised(), name="spectra-speaker-clock")
    # THE LIGHT SHOW's output supervisor (spectra/services/show_output.py):
    # ends timed Levels, prunes settled fixtures, suspends the per-device
    # output layer while a preview / camera run / night run has the room,
    # and re-pushes saved holds whenever the live stack comes up. Never
    # takes or releases the room.
    from spectra.services import show_output
    light_show_task = asyncio.create_task(
        show_output.run_supervised(), name="spectra-light-show-output")
    # THE LIGHT SHOW's crash lease (HOUS-261, spectra/services/
    # show_lease.py): past expires_at with no renew, runs End show on its
    # own. Gives a lease that survived a restart one fresh window before
    # its own first tick.
    from spectra.services import show_lease
    light_show_lease_task = asyncio.create_task(
        show_lease.run_supervised(), name="spectra-light-show-lease")
    # THE HOUSE'S SLEEP SIGNAL for the Light Show (spectra/services/
    # house_sleep.py): input_boolean.sleeping read once a minute, so a fire
    # nobody pressed holds its Home Assistant steps while the house sleeps
    # and the show stands down. Read only; inert without Home Assistant.
    from spectra.services import house_sleep
    house_sleep_task = asyncio.create_task(
        house_sleep.run_supervised(), name="spectra-house-sleep")
    # HOUSE LIGHTING's resting layer (spectra/services/house.py) — inert
    # unless SPECTRA holds the room AND a mode is set.
    from spectra.services import house
    house_task = asyncio.create_task(
        house.run_supervised(), name="spectra-house-lighting")
    # THE LOOK EXPORT (spectra/services/house_looks.py): works out every
    # house scene in every colour set its pools can choose as a look, keeps
    # each current as its scene or colour set is saved, and sends the
    # engine its copy. A dry run of the house fire: it lights nothing.
    from spectra.services import house_looks
    house_looks_task = asyncio.create_task(
        house_looks.run_supervised(), name="spectra-house-looks")
    # THE ENGINE THAT HOLDS THE LIGHTS (spectra/services/engine_link.py):
    # while the ownership record names the other engine, the music program
    # writes to it through the port; this keeps its executor and the port's
    # connections in step with the record.
    from spectra.services import engine_link
    engine_link_task = asyncio.create_task(
        engine_link.run_supervised(), name="spectra-engine-link")
    # THE MEDIA-LIGHTING FLAG, PULLED BACK FROM HOME ASSISTANT (the Admiral,
    # 2026-11-30, after the R18 deploy showed the hole): HA POSTs the flag on
    # every change and at her own start, so a report she sends while SPECTRA
    # is DOWN is lost — at the deploy she had already said OFF before the
    # endpoint existed, and SPECTRA came up on the never-reported default,
    # ON. This reads input_boolean.media_lighting once as we come up and
    # adopts it; unconfigured / unreachable / missing leaves the stored flag
    # alone and logs once, and a later POST from HA still wins.
    media_lighting_pull_task = asyncio.create_task(
        house.run_media_lighting_pull_supervised(),
        name="spectra-media-lighting-pull")
    # Its Home Assistant seam (phase 2, spectra/services/house_fixtures.py):
    # the TV strip lent to Hyperion, fixtures switched on/off, the owned
    # WLED brightness, the voice overlay's expiry, the restart snapshot.
    # Inert unless a mode drives the room.
    from spectra.services import house_fixtures
    house_fixtures_task = asyncio.create_task(
        house_fixtures.run_supervised(), name="spectra-house-fixtures")
    # THE ONE SHOW CLOCK's 1 Hz push (song-layout-plan, data/ui-layout-plan/
    # report.md §4.1): every browser lane anchors on the identical
    # `show_clock_ms` the trigger poll fires against, pushed on the
    # SPECTRA websocket, with `GET /api/engine/status`'s own
    # `bridge.track.show_clock_ms` as the poll backstop. Display only —
    # feeds nothing back into the fire path.
    clock_push_task = asyncio.create_task(
        engine.run_clock_push_supervised(), name="spectra-clock-push")
    # "ONE TAP"'s optional auto-open (data/tv-display-plan/plan.html PR
    # 1.6, spectra/services/tv_launch.py): an always-running poll,
    # independent of any connected TV, of SpotFX's own jukebox "running"
    # state — fires `put_on_tv()` on the rising edge, and ONLY while
    # `auto_open_enabled` is set (default False). Idle-cheap and inert
    # with no Home Assistant configured (ha_client's own "unset URL ==
    # inert" rule).
    from spectra.services import tv_launch
    tv_auto_open_task = asyncio.create_task(
        tv_launch.run_auto_open_supervised(), name="spectra-tv-auto-open")
    # Lyrics plan step 3: re-reads songs against the sung labels, one at a
    # time. Inert until he turns automatic reading on (off by default).
    from spectra.services import lyric_reading
    lyric_reading_task = asyncio.create_task(
        lyric_reading.run_supervised(), name="spectra-lyric-reading")
    logger.info("SPECTRA started — own process, pid %d", os.getpid())
    yield
    all_tasks = (watchdog_task, reconciler_task, ambient_verify_task,
                flare_preview_sweep_task, param_watchdog_task,
                activation_recheck_task, dark_fixture_task,
                known_buffer_poll_task, known_buffer_sse_task,
                player_clock_task, speaker_clock_task,
                light_show_task, light_show_lease_task, house_sleep_task, house_task,
                house_looks_task, engine_link_task, house_program_task,
                house_fixtures_task,
                media_lighting_pull_task,
                clock_push_task, tv_auto_open_task, lyric_reading_task)
    for task in all_tasks:
        task.cancel()
    for task in all_tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass
    # A HOUSE-AUDIO CAPTURE MUST NEVER OUTLIVE THIS PROCESS (River's
    # limit, spectra/services/video_recorder.py). Before anything else is
    # torn down: stop the capture by its exact pid and finalise its
    # manifest as `interrupted` with the reason he can read. Never raises.
    from spectra.services import video_recorder
    await video_recorder.recorder.stop_for_shutdown()
    await engine.stop()
    await device_preview.stop()
    # Release the room outputs cleanly on SIGTERM (deploy restarts): a
    # torn-down Hue DTLS session / DDP sender re-handshakes instantly on
    # the next activation, a killed one has to time out first (§4d).
    # No-op while dark. The ownership record is NOT touched — the next
    # start's resume_own_room() re-lights the room she still owns.
    #
    # While a HOUSE MODE drives the room the WLEDs are NOT told to let go:
    # each keeps its last frame for its own realtime timeout and the
    # restarted stack picks it back up — a deploy must not blink the house
    # (spectra/services/house_restart.py, fx/VENDOR.md #45). Decided BEFORE
    # go_dark(), which puts the engine on paper and closes the house gate.
    from spectra.services.live_host import live
    if live.active:
        hold = house_restart.hold_on_shutdown()
        if hold:
            house_restart.maybe_persist(force=True)
            logger.warning("SPECTRA stopping with a house mode driving the "
                           "room — holding the last picture on the fixtures")
        engine.go_dark()
        await live.deactivate(hold_last_frame=hold)
    from spectra.engine_port import close_links
    close_links()
    logger.info("SPECTRA shutdown complete.")


def _standalone() -> None:
    """The SPECTRA process entry. Serves the same /spectra URL space the
    shared process used to mount, so the frontend's absolute paths and the
    LIVENESS CONTRACT's path are identical whether a client arrives direct
    (port $SPECTRA_PORT) or through the spot-effects proxy (port 8000)."""
    import logging
    import os
    import sys

    import uvicorn

    # Stage 1's promised GIL mitigation (PR #18: "to be applied when the
    # facade ever goes live"; overdue per the 2026-08-13 diagnosis §D).
    # 0.001 s is the benchmarked value: under saturated pure-Python load
    # beside five 62 fps virtuals it restored ~57 fps for ~2 % extra compute.
    # It bounds COOPERATIVE bytecode holds only — this process's own API must
    # stay cheap (JSON reads), and C-level holds (large json parses) don't
    # yield regardless, which is exactly why the heavy spot-effects loop now
    # lives in another interpreter. The spot-effects process keeps the 5 ms
    # default: it has no render threads, so tightening it would only tax its
    # bursty pure-Python code.
    sys.setswitchinterval(0.001)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    root = FastAPI(title="Disco Lights host", lifespan=_standalone_lifespan)
    root.mount("/spectra", create_app())

    @root.get("/")
    async def to_app():
        return RedirectResponse(url="/spectra/")

    uvicorn.run(
        root,
        host=os.getenv("SPECTRA_HOST", "0.0.0.0"),
        port=int(os.getenv("SPECTRA_PORT", "8010")),
        # Same bound as main.py: SIGTERM must not wait forever on lingering
        # WebSockets (the proxy holds one open per browser tab).
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    _standalone()
