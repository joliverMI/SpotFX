"""Shared test plumbing: a fake LedFX API server + per-test isolation of the
api.ledfx_client module globals.

No live access anywhere: every test talks to an in-process asyncio server on an
ephemeral loopback port. The topology payloads are recorded from the production
LedFX (2026-08-12) — the same shapes ambient-mode group discovery reads live.

The repo has no test infrastructure beyond this; tests are plain pytest
functions that drive their own event loop via asyncio.run(), so no
pytest-asyncio plugin is needed. Run with:  pip install -r requirements-dev.txt
&& python -m pytest
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_tempdir  # noqa: E402,F401  (first: every temporary file follows it)
import checkout_guard  # noqa: E402  (before any import: it moves storage)
import steady_random  # noqa: E402

checkout_guard.repoint_fixed_paths()

# Recorded from the live LedFX API (GET /api/virtuals, /api/devices/{id}) —
# trimmed to the fields ambient-mode discovery actually reads.
LIVE_VIRTUALS = {
    "hue-lights": {
        "active": False, "effect": {},
        "segments": [["hue-lights", 0, 9, False, 0]],
    },
    "dining-hues": {
        "active": False, "effect": {},
        "segments": [["dining-hues", 0, 6, False, 0]],
    },
    # The virtual that actually drives the bulbs during music: spans both Hue
    # devices per-pixel. Present so discovery must cope with segment refs.
    "hues": {
        "active": True, "effect": {"type": "power", "config": {}},
        "segments": [["hue-lights", 0, 0, False, 0], ["dining-hues", 0, 0, False, 0]],
    },
    "tv-mapper": {
        "active": True, "effect": {"type": "blackhole1d", "config": {}},
        "segments": [["tv-backlight", 0, 559, False, 0]],
    },
}

LIVE_DEVICES = {
    "hue-lights": {
        "type": "hue",
        "config": {
            "name": "Hue Lights", "ip_address": "192.168.40.201",
            "username": "test-app-key", "entertainment_id": "ent-1",
            "pixel_count": 10,
        },
    },
    "dining-hues": {
        "type": "hue",
        "config": {
            "name": "Dining Hues", "ip_address": "192.168.40.202",
            "username": "test-app-key", "entertainment_id": "ent-2",
            "pixel_count": 7,
        },
    },
    "tv-backlight": {
        "type": "wled",
        "config": {"name": "TV Backlight", "ip_address": "192.168.40.203"},
    },
}

# The live device-category record the ambient target points at.
LIVE_CATEGORY_ID = "2a86489e-1d99-43e6-b4cf-46756b027dc5"
LIVE_CATEGORIES = {
    LIVE_CATEGORY_ID: {
        "id": LIVE_CATEGORY_ID,
        "name": "Hue",
        "parent_id": None,
        "virtuals": ["hue-lights", "dining-hues"],
        "effects": ["power"],
        "sort_order": 3,
        "role": None,
    }
}


class FakeLedFX:
    """Minimal HTTP/1.1 LedFX stand-in. mode: 'ok' answers instantly;
    'stall' accepts + reads the request but never responds (the live outage's
    initiating LedFX behavior); 'lie' answers PUT /api/virtuals/{id} with
    {"status": "success"} WITHOUT actually flipping the virtual's active
    state — a command that claims success without it being true, the exact
    shape a read-back verification must catch."""

    def __init__(self, virtuals=None, devices=None):
        self.mode = "ok"
        self.virtuals = dict(LIVE_VIRTUALS if virtuals is None else virtuals)
        self.devices = dict(LIVE_DEVICES if devices is None else devices)
        self.requests: list[str] = []
        self.calls: list[tuple[str, str]] = []   # (method, path), method+state-aware
        self._server = None
        self.base_url = ""

    async def __aenter__(self):
        import asyncio
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *exc):
        # close() only; wait_closed() would block on stalled handler tasks
        # (3.12 waits for handlers) — asyncio.run() reaps them at loop teardown.
        self._server.close()

    def _route(self, method: str, path: str, body: bytes = b""):
        if path == "/api/virtuals":
            return {"virtuals": self.virtuals}
        if path.startswith("/api/devices/") and path.endswith("/freeze"):
            did = path.split("/")[3]
            return {"id": did, "frozen": False}
        if path.startswith("/api/devices/"):
            did = path.split("/")[3]
            return self.devices.get(did)
        if path.startswith("/api/virtuals/"):
            vid = path.split("/")[3]
            v = self.virtuals.get(vid)
            if v is None:
                return None
            if method == "PUT" and body:
                # Mutates real state (not just echoes the request) so a
                # caller's own follow-up GET proves the write actually
                # landed — the release-verification proof needs this.
                try:
                    data = json.loads(body)
                except ValueError:
                    data = {}
                if "active" in data and self.mode != "lie":
                    v["active"] = bool(data["active"])
                return {"status": "success"}
            return {vid: v}
        return {"status": "ok"}

    async def _handle(self, reader, writer):
        import asyncio
        try:
            while True:
                header = await reader.readuntil(b"\r\n\r\n")
                request_line = header.split(b"\r\n", 1)[0].decode()
                method, path = request_line.split(" ")[0], request_line.split(" ")[1]
                clen = 0
                for line in header.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        clen = int(line.split(b":", 1)[1])
                body = b""
                if clen:
                    body = await reader.readexactly(clen)
                self.requests.append(path)
                self.calls.append((method, path))
                if self.mode == "stall":
                    await asyncio.sleep(3600)
                    return
                payload = self._route(method, path, body)
                if payload is None:
                    writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                else:
                    body = json.dumps(payload).encode()
                    writer.write(
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        b"Content-Length: %d\r\n\r\n%s" % (len(body), body)
                    )
                await writer.drain()
        except Exception:
            try:
                writer.close()
            except Exception:
                pass


# ── THE INSTRUMENT GATE'S ONE STUB ─────────────────────────────────────────
#
# `night_run.evaluate_start` asks `capture_runs.session_view()` whether
# anything can measure tonight (the seam's addendum 10, item 1: a room must
# never be TAKEN for a night that cannot measure, and by the same argument
# never HELD DARK for one). Every night spec that wants a night to actually
# run has to say that a camera is there.
#
# ONE DEFINITION, imported by every night spec, on purpose. Four copies of
# "what a measuring session looks like" is four things to update the day
# that view grows a field, and three of them would be updated late.

MEASURING_SESSION = {
    "present": True, "locked": True, "session_id": "sess-test",
    "pose_id": "pose-test", "refusal": "", "unable": "",
    "native": True, "source": "native", "calibration_grade": True,
    "calibration_refusal": "", "aiming": True,
    "measured_by": "the capture client", "client": {}, "lever": {},
    "host": {"state": "present"},
}


def measuring_session(monkeypatch, **overrides):
    """Point `capture_runs.session_view` at a camera that can measure.

    Patched at `night_run`'s own import of `capture_runs`, which is the
    module attribute the gate actually reads — patch the object, never a
    second copy of the answer."""
    from spectra.services import capture_runs
    view = {**MEASURING_SESSION, **overrides}
    monkeypatch.setattr(capture_runs, "session_view", lambda: dict(view))
    return view


@pytest.fixture()
def evening_planned_end(monkeypatch):
    """A night a test starts has the hours left a night started at 20:00
    house time has, whatever the real clock reads.

    `night_run.planned_end_at` measures the hard 05:30 house time end
    against the real wall clock, so without this a test that starts a night
    is refused as not fitting when it runs in the minutes before 05:30.
    `seconds_until_planned_end` and the night's own record both read it, so
    it is the one patch."""
    import time
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from spectra.services import night_run
    evening = datetime(2026, 12, 22, 20, 0,
                       tzinfo=ZoneInfo(night_run.HOUSE_TZ)).timestamp()
    left = night_run.planned_end_at(evening) - evening
    monkeypatch.setattr(
        night_run, "planned_end_at",
        lambda now=None: (time.time() if now is None else now) + left)
    return left


#: Set while `legacy_plane_may_write` is active, so `fresh_ledfx_client`'s
#: module reload does not undo it. A list, not a bool, because the fixture
#: and the factory live in the same module and this needs no `global`.
_LEGACY_PLANE_OPEN: list[bool] = []


@pytest.fixture()
def fresh_ledfx_client():
    """Reload api.ledfx_client so each test gets pristine module globals
    (semaphore, client, counters) unbound from any previous test's event loop.
    Returns a `make(base_url)` callable."""

    def make(base_url: str):
        import api.ledfx_client as lc
        importlib.reload(lc)
        object.__setattr__(lc.settings, "ledfx_base_url", base_url)
        if _LEGACY_PLANE_OPEN:
            # The reload threw away legacy_plane_may_write's patch — re-apply
            # it, or a test that opens the gate and THEN asks for a fresh
            # client silently gets the shedding one back.
            lc._spot_effects_owns = lambda: True
        return lc

    yield make


@pytest.fixture(autouse=True)
def _isolated_spectra_storage(tmp_path_factory, monkeypatch):
    """Every test gets its own copy of every SPECTRA store, so none reads
    what an earlier one wrote. A path another fixture has already repointed is
    left alone, so the order the two run in does not matter."""
    from spectra import config as scfg
    shared = checkout_guard.SPECTRA_TEMP
    own = tmp_path_factory.mktemp("spectra-storage")
    for name, value in list(vars(scfg).items()):
        if isinstance(value, Path) and (value == shared or shared in value.parents):
            monkeypatch.setattr(scfg, name, own / value.relative_to(shared))


@pytest.fixture(autouse=True)
def _checkout_storage_untouched():
    """Fails the test that tried, also when its code swallowed the refusal."""
    seen = len(checkout_guard.refused)
    yield
    assert not checkout_guard.refused[seen:], checkout_guard.refused[seen:]


def pytest_sessionfinish(session):
    """A write attempted outside any test (at import, or on a late thread)
    still fails the run."""
    if checkout_guard.refused:
        print("\nwrites into the checkout's storage were attempted:",
              checkout_guard.refused)
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def _steady_random(monkeypatch):
    """Every test draws the same random numbers every time, whatever ran
    before it (tests/steady_random.py)."""
    steady_random.reseed()
    monkeypatch.setattr(np.random, "default_rng", steady_random.default_rng)


@pytest.fixture(autouse=True)
def _no_carried_particles():
    """A matrix effect leaves its particles behind for the next effect on the
    same virtual to adopt, in a process-wide store that judges age by the
    clock. Fake clocks restart at the same instant, so without this a test
    adopts an earlier test's particles from any room that shared its id."""
    from fx.effects import particle_handoff
    steady_random.keep_finalizers_from_handing_off()
    particle_handoff._store.clear()


@pytest.fixture(autouse=True)
def _own_light_engine():
    """Each test gets its own engine behind the port (review of pull request
    621, N4): planned writes, marks and the song it was told live on the
    object."""
    from spectra.engine_port import reset_light_engine
    reset_light_engine()
    yield
    reset_light_engine()


@pytest.fixture(autouse=True)
def _no_real_engine_socket(monkeypatch):
    """NO TEST REACHES A REAL ENGINE. The remote engine and the mirror
    connect to the address in the engine link settings, a loopback port
    where an installed engine may be listening on the machine that runs the
    tests. The one function that opens that connection refuses every
    address but a stand-in's own (tests/engine_stand_in.py), which listens
    on a port the system picked."""
    import engine_stand_in
    from spectra.engine_port import link
    real = link.open_tcp

    async def only_a_stand_in(host, port):
        if (host, port) not in engine_stand_in.SERVING:
            raise ConnectionRefusedError(
                f"a test may not connect to {host}:{port}: only to a stand-in engine")
        return await real(host, port)

    monkeypatch.setattr(link, "open_tcp", only_a_stand_in)


@pytest.fixture(autouse=True)
def _no_real_house_program(monkeypatch):
    """NO TEST REACHES A REAL HOUSE PROGRAM. spectra/services/house_program.py
    asks a loopback port where an installed house program may be listening
    on the machine that runs the tests: its mode follower while the
    ownership record names the other engine, and the pages and Sonic when
    someone asks. The one function that opens that connection refuses
    every address but a stand-in's own (tests/house_program_stand_in.py),
    which listens on a port the system picked."""
    import house_program_stand_in
    from spectra.services import house_program
    real = house_program._client

    def only_a_stand_in(host, port, timeout_s):
        if (host, port) not in house_program_stand_in.SERVING:
            raise ConnectionRefusedError(
                f"a test may not reach {host}:{port}: only a stand-in house program")
        return real(host, port, timeout_s)

    monkeypatch.setattr(house_program, "_client", only_a_stand_in)


@pytest.fixture(autouse=True)
def _no_real_anthropic_key(tmp_path, monkeypatch):
    """HIS REAL API KEY IS OFF LIMITS TO THE TEST SUITE. Every Claude-calling
    feature now reads the key through config.settings_agent_api_key(), which
    falls back to the FILE at config.anthropic_api_key_file() —
    ~/.config/anthropic/api-key, which genuinely exists on his machine. Without
    this fixture, a test that proves "no key configured" by deleting
    ANTHROPIC_API_KEY from the environment would quietly find the real key on
    disk instead and either fail here or, far worse, pass while making a real
    billed call. Autouse, pointing the override env var at a path inside
    tmp_path that is never created, so the fallback resolves to "" for every
    test in the suite. A test that wants a key sets ANTHROPIC_API_KEY (which
    wins) or writes its own file and points this var at it."""
    monkeypatch.setenv("SPECTRA_ANTHROPIC_API_KEY_FILE",
                       str(tmp_path / "no-such-anthropic-api-key"))


@pytest.fixture(autouse=True)
def _isolated_capture_health(tmp_path, monkeypatch):
    """The camera-host presence record (spectra/services/capture_health.py)
    is written from inside `mapping_session`'s own hello/close and from the
    lever self-test's verdict cache — no DI seam, same class as
    _isolated_fire_history below. Any test that opens a mapping session (and
    every check that drives the real capture client does) would otherwise
    write the repo's real `storage/spectra/capture_health.json`. Autouse so
    no individual test needs to know this store exists."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "CAPTURE_HEALTH_FILE",
                        tmp_path / "capture_health.json")


@pytest.fixture(autouse=True)
def _isolated_house_plan(tmp_path, monkeypatch):
    """The House plan's two files (spectra/services/house_plan.py) — module
    globals with no DI seam, read by the app's /api/status too. Without this a
    test reads, or writes, the real house map and his real changes."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "HOUSE_PLAN_MAP_FILE", tmp_path / "house_plan_map.json")
    monkeypatch.setattr(scfg, "HOUSE_PLAN_CHANGES_FILE", tmp_path / "house_plan_changes.json")


@pytest.fixture(autouse=True)
def _isolated_tv_probe(tmp_path, monkeypatch):
    """The TV probe's stored results (spectra/services/tv_probe.py,
    data/tv-display-plan/plan.html PR 0.1) — no DI seam, module-level
    config path read on every save/load. Autouse so a test that drives the
    real `/api/tv/probe/*` routes never writes the repo's real
    `storage/spectra/tv_probe_results.json`."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "TV_PROBE_FILE", tmp_path / "tv_probe_results.json")


@pytest.fixture(autouse=True)
def _isolated_tv_launch(tmp_path, monkeypatch):
    """"One tap"'s config (spectra/services/tv_launch.py, data/
    tv-display-plan/plan.html PR 1.6) — same class as _isolated_tv_probe
    above: no DI seam, module-level config path read on every load/save."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "TV_LAUNCH_FILE", tmp_path / "tv_launch.json")


@pytest.fixture(autouse=True)
def _isolated_video_recorder(tmp_path, monkeypatch):
    """THE SYNCED VIDEO RECORDER (spectra/services/video_recorder.py +
    recordings_store.py) — same class as _isolated_tv_launch above: module-
    level config paths read on every load/save, and reached from a
    production surface (`GET /api/record/status` lists the directory and
    reads the settings). Without this, a test that starts a (faked)
    recording writes a directory into the repo's real
    `storage/spectra/recordings/` — HIS recordings, with his media in
    them — and `prune()` would then be free to DELETE them.

    The single `recorder` instance is reset both sides, because one test's
    fake capture child would otherwise still be "the recording that is
    running" in the next (and a second Start is refused by design)."""
    from spectra import config as scfg
    from spectra.services import recorder_jobs, video_recorder
    monkeypatch.setattr(scfg, "RECORDINGS_DIR", tmp_path / "recordings")
    monkeypatch.setattr(scfg, "RECORDER_SETTINGS_FILE", tmp_path / "recorder.json")
    # NO TEST EVER SPAWNS A WORKER CHILD BY ACCIDENT. Since wave 3
    # `recorder_jobs.RUNNER` is the real runner, and an upload or a
    # `/run` press DISPATCHES it in the background — so without this a
    # test that uploads a 4 KB fake clip would launch a real
    # `python -m spectra.recorder_worker` behind its own back. `None` is
    # the module's own "there is no worker here" path, which refuses at
    # once; a test that wants the real one passes `runner=` or patches
    # `recorder_jobs.RUNNER` itself (`DEFAULT_RUNNER` is still the real
    # one, so the default can be asserted without reloading anything).
    monkeypatch.setattr(recorder_jobs, "RUNNER", None)
    recorder_jobs._TASKS.clear()
    video_recorder.recorder.reset_for_tests()
    yield
    for task in list(recorder_jobs._TASKS.values()):
        task.cancel()
    recorder_jobs._TASKS.clear()
    video_recorder.recorder.reset_for_tests()


@pytest.fixture(autouse=True)
def _isolated_known_buffer(tmp_path, monkeypatch):
    """THE KNOWN AUDIO BUFFER (spectra/services/known_buffer.py) — same
    class as _isolated_fire_history below: no DI seam, module globals, and
    reached from a production surface (`engine.status()` calls state() on
    every poll, which reads room_controls and can log). Without this a test
    that records a reading writes the repo's real
    storage/spectra/known_buffer_log.jsonl, and a reading recorded in one
    test is still the "current" one in the next."""
    from spectra import config as scfg
    from spectra.services import known_buffer
    monkeypatch.setattr(scfg, "KNOWN_BUFFER_LOG_FILE",
                        tmp_path / "known_buffer_log.jsonl")
    known_buffer.reset_for_tests()
    yield
    known_buffer.reset_for_tests()


@pytest.fixture(autouse=True)
def _isolated_player_clock(tmp_path, monkeypatch):
    """THE PLAYER'S OWN CLOCK and THE SPEAKER CLOCK
    (spectra/services/{player_clock,speaker_clock}.py) — the same class as
    _isolated_known_buffer above: module globals, no DI seam for their own
    state, and reached from a production surface (`engine.status()` calls
    `speaker_clock.state()`, and the trigger poll calls
    `speaker_clock.position_ms()` on every tick).

    Without this, a sample ingested in one test is still "the player's
    current position" in the next, and a calibration saved in one test
    writes the repo's real storage/spectra/speaker_clock.json and is then
    applied to every later test's show clock.

    THE WAKE's two halves are reset here too, for the same reason and in
    the same breath: spectra/services/player_wake.py holds the edge
    baseline and the transition counter, and services/player_wake_client.py
    holds the pending wake the Spotify polling loop spends — a wake armed
    in one test would otherwise cut the next test's cadence wait short."""
    from services import player_wake_client
    from spectra.services import player_clock, player_wake, speaker_clock
    monkeypatch.setattr(speaker_clock, "STORE_FILE",
                        tmp_path / "speaker_clock.json")
    player_clock.reset_for_tests()
    player_wake.reset_for_tests()
    speaker_clock.reset_for_tests()
    player_wake_client.reset_for_tests()
    yield
    player_clock.reset_for_tests()
    player_wake.reset_for_tests()
    speaker_clock.reset_for_tests()
    player_wake_client.reset_for_tests()


@pytest.fixture(autouse=True)
def _isolated_light_show(tmp_path, monkeypatch):
    """The Light Show's two stores (spectra/services/show_store.py) plus the
    process-global per-device output layer (fx/device_output.py) and the
    show's in-memory runs. Reached from production surfaces with no DI seam
    — engine.on_scene_fired ends scene-change Levels, release_room drops
    holds, engine.status() reads the brief — so every test gets its own
    empty show and an idle output layer."""
    from fx import device_output
    from spectra import config as scfg
    from spectra.services import show_actions, show_output, show_store
    monkeypatch.setattr(scfg, "LIGHT_SHOW_SETS_FILE", tmp_path / "light_show_sets.json")
    monkeypatch.setattr(scfg, "LIGHT_SHOW_STATE_FILE", tmp_path / "light_show_state.json")
    monkeypatch.setattr(scfg, "LIGHT_SHOW_SEQUENCES_FILE", tmp_path / "light_show_sequences.json")
    monkeypatch.setattr(scfg, "LIGHT_SHOW_PLAYLISTS_FILE", tmp_path / "light_show_playlists.json")
    monkeypatch.setattr(scfg, "SHOW_CUES_FILE", tmp_path / "show_cues.json")
    from spectra.services import show_arms, show_cues, show_lease
    show_store.reset_memory()
    show_output.reset()
    show_actions.reset()
    show_cues.reset()
    show_arms.reset()
    show_lease.reset()
    from spectra.services import show_playlists, show_sequence, song_library, spotify_context
    show_sequence.reset()
    show_playlists.reset()
    song_library.reset()
    spotify_context.reset()
    from spectra.services import ha_volume_ease, house_sleep
    ha_volume_ease.reset()
    house_sleep.reset()
    yield
    show_store.reset_memory()
    show_output.reset()
    show_actions.reset()
    show_cues.reset()
    show_arms.reset()
    show_lease.reset()
    show_sequence.reset()
    show_playlists.reset()
    song_library.reset()
    spotify_context.reset()
    ha_volume_ease.reset()
    house_sleep.reset()
    device_output.reset_clock()
    device_output.halt(False)


@pytest.fixture
def house_awake():
    """The house's sleep signal read once as awake (spectra/services/
    house_sleep.py), through its own refresh, with Home Assistant's answer
    for input_boolean.sleeping as ha_client returns it. Without this the
    signal is unread, which the Light Show treats as asleep."""
    import asyncio
    from spectra.services import ha_client, house_sleep

    async def read(entity_id):
        assert entity_id == house_sleep.SLEEPING_ENTITY
        return ha_client.HAEntityState(status=ha_client.STATUS_SENT,
                                       http_status=200, state="off")
    asyncio.run(house_sleep.refresh(read=read))


@pytest.fixture(autouse=True)
def _fresh_energy():
    """Energy (spectra/services/energy.py) reuses a song's timeline and its
    scale for a second; every test starts with none of another test's."""
    from spectra.services import energy
    energy.forget()
    yield
    energy.forget()


@pytest.fixture(autouse=True)
def _no_declared_captures():
    """The liveness read's declared captures (spectra/services/
    frame_watchdog.py) are process state; a test that declares one and never
    ends it must not change the next test's health answer."""
    from spectra.services import frame_watchdog
    frame_watchdog.reset_captures()
    yield
    frame_watchdog.reset_captures()


@pytest.fixture(autouse=True)
def _isolated_drop_sequences(tmp_path, monkeypatch):
    """The drop detector's store (spectra/services/drop_sequences.py) is
    reached with no DI seam from services/engine.py's song-change edge, so
    every test gets its own empty file and a cold analysis memo."""
    from spectra import config as scfg
    from spectra.services import drop_detector, drop_edit_log, drop_sequences
    monkeypatch.setattr(scfg, "DROP_SEQUENCES_FILE", tmp_path / "drop_sequences.json")
    monkeypatch.setattr(scfg, "DROP_EDIT_LOG_FILE", tmp_path / "drop_edit_log.json")
    drop_sequences.reset()
    drop_detector.reset_memo()
    drop_edit_log.reset()
    yield
    drop_sequences.reset()
    drop_detector.reset_memo()
    drop_edit_log.reset()


@pytest.fixture(autouse=True)
def _permissive_hue_scope(tmp_path_factory, monkeypatch):
    """fx/hue_scope.py's allow-list ships CLOSED (no file = no Hue write).
    Suites that are not about the scope run as they did before it existed:
    every light allowed, and the scope file pointed at a temp dir so no
    test ever reads his. tests/test_hue_scope.py swaps the real reader back
    (`hue_scope.read_allowed_file`)."""
    from fx import hue_scope

    class _Every(dict):
        def __contains__(self, key):
            return True
    monkeypatch.setattr(hue_scope, "SCOPE_FILE",
                        tmp_path_factory.mktemp("hue-scope") / "hue_scope.json")
    monkeypatch.setattr(hue_scope, "load_allowed", lambda: _Every())


@pytest.fixture(autouse=True)
def _isolated_house(tmp_path_factory, monkeypatch):
    """House lighting's two stores (spectra/services/house_store.py), its
    in-memory runtime and the process-global frame-rate caps (fx/
    device_rate.py). The layer's hooks are read from production choke
    points (fire_scene_by_id, the engine's response gates, the conductor's
    journey, the Hue Hold gate) with no DI seam, so every test starts with
    no mode set — the shipped, inert state."""
    from fx import device_rate
    from spectra import config as scfg
    from spectra.services import house, house_store
    # Its own temp dir, not the test's tmp_path: the library is WRITTEN
    # below (the switch), and tests that list their tmp_path must not see it.
    house_dir = tmp_path_factory.mktemp("house")
    monkeypatch.setattr(scfg, "HOUSE_MODES_FILE", house_dir / "house_modes.json")
    monkeypatch.setattr(scfg, "HOUSE_STATE_FILE", house_dir / "house_state.json")
    monkeypatch.setattr(scfg, "HOUSE_RESTART_FILE", house_dir / "house_restart.json")
    # house.tick() unconditionally calls seasons.tick(), which reads
    # SEASONS_FILE — without this a test would read his real, live
    # storage/spectra/seasons.json (AGENTS.md: "No live access from tests,
    # ever").
    monkeypatch.setattr(scfg, "SEASONS_FILE", house_dir / "seasons.json")
    from spectra.services import (house_energy, house_fixtures, house_program,
                                  house_restart, house_voice, season_clock)
    from fx import device_output
    from fx import hue_freeze
    house_store.reset_memory()
    house.reset()
    house_program.reset()
    house_fixtures.reset()
    house_voice.reset()
    house_restart.reset()
    house_energy.reset()
    season_clock.reset_memo()
    device_rate.clear()             # caps AND parking (phase 3)
    device_output.clear_withheld()
    device_output.set_send_on_change(None)
    hue_freeze.clear()
    # The CUTOVER SWITCH (phase 4, HouseSettings.enabled) ships OFF; the
    # house suites prove what a mode does once it is on, so each test starts
    # switched ON with no mode set. tests/test_house_phase4.py proves the
    # shipped OFF default itself, on a library written without this.
    from spectra.models.house_mode import HouseLibrary, HouseSettings
    house_store.save_library(HouseLibrary(settings=HouseSettings(enabled=True)))
    yield
    house_store.reset_memory()
    house.reset()
    house_program.reset()
    house_fixtures.reset()
    house_voice.reset()
    house_restart.reset()
    house_energy.reset()
    season_clock.reset_memo()
    device_rate.clear()
    device_output.clear_withheld()
    device_output.set_send_on_change(None)
    hue_freeze.clear()


@pytest.fixture(autouse=True)
def _drop_timing_on_the_mark(request, monkeypatch):
    """THE DROP TIMING OFFSET (spectra/services/drop_timing.py) ships at
    -400 ms — every drop fires early. The suites that prove OTHER timing
    (the drop's zero lead, the phase-partner gaps, the drop-led cut, the
    sequence preview's ruler) were written against drops on their mark and
    read real room controls with no DI seam, so each test starts with the
    offset at 0 — the house switch's own shape above. A test about the
    offset itself opts back into the real resolution with
    @pytest.mark.drop_timing_live (tests/test_drop_timing.py)."""
    if request.node.get_closest_marker("drop_timing_live") is not None:
        yield
        return
    from spectra.services import drop_timing
    monkeypatch.setattr(drop_timing, "resolve_offset_ms",
                        lambda room=None, scene=None: 0)
    yield


@pytest.fixture(autouse=True)
def _isolated_fire_history(tmp_path, monkeypatch):
    """SPECTRA's fire-history counter/show-log (spectra/services/
    fire_history.py) is written from inside production choke points
    (scene_sequencer.fire_scene_by_id, engine.fire_response_event,
    drift_conductor.apply_set_directly, trigger_engine._fire) with no DI
    seam of its own — unlike every other SPECTRA store, tests that build
    those objects with fully injected/in-memory dependencies (e.g.
    test_trigger_engine.py's real DriftConductor with in-memory room
    load/save) would otherwise still hit real repo storage. Autouse so no
    individual test needs to know this store exists.
    """
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "FIRE_HISTORY_FILE", tmp_path / "fire_history.json")
    monkeypatch.setattr(scfg, "SHOW_LOG_FILE", tmp_path / "show_log.json")


@pytest.fixture(autouse=True)
def _isolated_absorb_silence(tmp_path, monkeypatch):
    """Absorb Music's silence snapshot (services/absorb_silence.py) is the
    restore contract for a house volume absorb lowered — read at startup by
    recover_orphaned_run() and the production guard. A test must never read
    (or leave) one in the real storage/."""
    from services import absorb_silence
    monkeypatch.setattr(absorb_silence, "SNAPSHOT_FILE",
                        tmp_path / "absorb_silence.json")


@pytest.fixture(autouse=True)
def _isolated_absorb_stores(tmp_path, monkeypatch):
    """Absorb Music's own stores (services/absorb_store.py) and the
    schedule's in-memory copy of its own (services/absorb_schedule.py). The
    schedule ticks inside absorb's supervisor and reads his windows; a test
    must never read his real config, open a window from it, or leave a
    marker that stops a later test's occurrence from opening."""
    from services import absorb_schedule, absorb_store
    monkeypatch.setattr(absorb_store, "CONFIG_FILE", tmp_path / "absorb.json")
    monkeypatch.setattr(absorb_store, "RUN_FILE", tmp_path / "absorb_run.json")
    monkeypatch.setattr(absorb_store, "LEDGER_FILE", tmp_path / "absorb_ledger.json")
    monkeypatch.setattr(absorb_store, "SCHEDULE_FILE", tmp_path / "absorb_schedule.json")
    monkeypatch.setattr(absorb_schedule, "scheduler", absorb_schedule.Scheduler())


@pytest.fixture(autouse=True)
def _isolated_spotify_auth_age(tmp_path, monkeypatch):
    """SpotFX's Spotify sign-in record (services/spotify_auth_age.py) and
    the token cache it reads: the OAuth callback writes one and every poll
    may, so a test must never read or write his real storage/ — and the
    in-process "a refusal was noted" flag starts clear."""
    from services import spotify_auth_age
    monkeypatch.setattr(spotify_auth_age, "RECORD_FILE", tmp_path / "spotify_auth.json")
    monkeypatch.setattr(spotify_auth_age, "TOKEN_CACHE", tmp_path / ".spotify_token_cache")
    monkeypatch.setattr(spotify_auth_age, "_failure_noted", False)


@pytest.fixture(autouse=True)
def _isolated_spotify_capture(tmp_path, monkeypatch):
    """The capture account's sign-in (api/spotify_capture.py): its token, its
    record, and the main token it READS — never his real storage/."""
    from api import spotify_capture
    monkeypatch.setattr(spotify_capture, "TOKEN_CACHE", tmp_path / ".spotify_token_cache_capture")
    monkeypatch.setattr(spotify_capture, "RECORD_FILE", tmp_path / "spotify_capture_auth.json")
    monkeypatch.setattr(spotify_capture, "MAIN_TOKEN_CACHE", tmp_path / ".spotify_token_cache")
    monkeypatch.setattr(spotify_capture, "_states", {})


@pytest.fixture(autouse=True)
def _isolated_second_account(tmp_path_factory, monkeypatch):
    """The second Spotify account's lock (fx/second_account.py) ships OFF —
    no record, nothing touches the account. Suites that are not about the
    lock run as they did before it existed: its record (and the record of
    what the system started) point at a temp dir, never his storage/, and
    the record says ON — the house-lighting `enabled` precedent.
    tests/test_second_account_lock.py proves the OFF default by taking the
    record away."""
    from fx import second_account
    # its own temp dir, not the test's tmp_path (some tests need that empty)
    d = tmp_path_factory.mktemp("second-account")
    monkeypatch.setattr(second_account, "LOCK_FILE", d / "second_account.json")
    monkeypatch.setattr(second_account, "STARTED_FILE", d / "second_account_started.json")
    (d / "second_account.json").write_text('{"enabled": true, "changed_by": "tests/conftest.py"}')


@pytest.fixture(autouse=True)
def _isolated_jukebox(tmp_path, monkeypatch):
    """The Jukebox's stores (services/jukebox/store.py), its one
    process-wide runner (services/jukebox/night.py), and tonight's guests
    (services/jukebox/guests.py) plus the guest app's key. Absorb's gate
    asks the runner whether a night is running, so every test gets a fresh,
    idle one reading from tmp_path — never his real storage/jukebox*.json."""
    from services.jukebox import ledger, night, store
    monkeypatch.setattr(ledger, "LEDGER_DIR", tmp_path / "jukebox_ledger")
    monkeypatch.setattr(store, "CONFIG_FILE", tmp_path / "jukebox.json")
    monkeypatch.setattr(store, "NIGHT_FILE", tmp_path / "jukebox_night.json")
    monkeypatch.setattr(store, "SHOW_FILE", tmp_path / "jukebox_show.json")
    monkeypatch.setattr(store, "GUEST_LINK_FILE", tmp_path / "jukebox_guest_link.json")
    monkeypatch.setattr(store, "GUESTS_FILE", tmp_path / "jukebox_guests.json")
    monkeypatch.setattr(store, "BONUS_FILE", tmp_path / "jukebox_bonus_codes.json")
    monkeypatch.setattr(store, "SHOWS_FILE", tmp_path / "jukebox_shows.json")
    monkeypatch.setattr(night, "runner", night.JukeboxRunner())
    # tonight's phones (services/jukebox/guests.py) and the guest app's key
    from services.jukebox import guests
    from routers import jukebox_guest_router
    monkeypatch.setattr(guests, "book", guests.Guests())
    monkeypatch.setattr(jukebox_guest_router, "KEY_FILE", tmp_path / "jukebox_guest_key")
    monkeypatch.setattr(jukebox_guest_router, "_key_cache", {})
    # The guest link publishes a port on the internet through Tailscale
    # Funnel. No test may ever run `tailscale`: the real command runner is
    # replaced by one that fails loudly; a test that needs one injects a fake.
    from services.jukebox import guest_link

    def _no_tailscale(argv, timeout):
        raise AssertionError(f"a test tried to run {argv!r} — tests never run tailscale")
    monkeypatch.setattr(guest_link, "run_command", _no_tailscale)
    monkeypatch.setattr(guest_link, "controller", guest_link.GuestLink())


@pytest.fixture(autouse=True)
def _isolated_absorb_hold():
    """SPECTRA's light stand-down rides the engine bridge singleton's last
    `absorb` state (spectra/services/absorb_hold.py) — a held window left by
    one test would hold every later test's show. Reset only when the engine
    is already imported: importing it here would load it for every test."""
    def reset():
        engine = sys.modules.get("spectra.services.engine")
        if engine is not None:
            b = engine.bridge
            b._absorb, b._absorb_at, b._absorb_held_seen = None, None, False
    reset()
    yield
    reset()


@pytest.fixture(autouse=True)
def _isolated_night_run(tmp_path, monkeypatch):
    """The NIGHT RUN's declaration and its per-night records
    (spectra/services/night_run.py) are plain module-level file reads and
    writes with no DI seam — same class as _isolated_fire_history above,
    and reached from a production surface: `engine.status()` now reads both
    on every call, and any test that drives `night_run.start()`/`abort()`
    would otherwise write his real `storage/spectra/`. The module also
    keeps ONE live night in a module global, which has to be cleared or a
    started night leaks into the next test's `last_night()`."""
    from spectra import config as scfg
    from spectra.services import night_run
    monkeypatch.setattr(scfg, "NIGHT_QUEUE_FILE", tmp_path / "night_queue.json")
    monkeypatch.setattr(scfg, "NIGHT_RUNS_FILE", tmp_path / "night_runs.json")
    # THE SELF-TAKING NIGHT's pre-take snapshot (spectra/services/
    # night_take.py) is the same class of store and is reached from the same
    # production surfaces: `status_brief()` asks whether a room is being held
    # RIGHT NOW on every `engine.status()` poll, and any test driving a take
    # or a give-back would otherwise write his real storage/spectra/.
    monkeypatch.setattr(scfg, "NIGHT_TAKE_FILE", tmp_path / "night_take.json")
    # THE WINDOW MARKER (spectra/services/night_window.py) is the same class
    # of store and is reached from the same production surfaces: every
    # night's start writes it and every exit path stats it, and the cold
    # start's own recovery reads it — so a test driving a night would
    # otherwise write his real storage/spectra/ and, worse, leave a marker
    # that makes the NEXT test's start believe a window is already open.
    monkeypatch.setattr(scfg, "NIGHT_WINDOW_FILE",
                        tmp_path / "night_window.json")
    # THE REDARKEN SNAPSHOT (spectra/services/night_held_dark.py) is the
    # same class of store and is reached from the same production
    # surfaces: `show_output.standdown_reason()` (and so `house.gate()`)
    # reads it on every call now too — so a test driving a redarken, or
    # one that fails mid-test before its own cleanup runs, would otherwise
    # write his real storage/spectra/ and leave a marker that makes a
    # LATER, unrelated test's `standdown_reason()` read "a night run is in
    # progress".
    monkeypatch.setattr(scfg, "NIGHT_REDARKEN_FILE",
                        tmp_path / "night_redarken.json")
    night_run.current = None
    night_run._task = None
    night_run._stop_mark = 0.0
    night_run._stop_source = ""
    night_run._disk_cache.update({"key": None, "night": None})
    yield
    night_run.current = None
    night_run._task = None
    night_run._stop_mark = 0.0
    night_run._stop_source = ""
    night_run._disk_cache.update({"key": None, "night": None})


@pytest.fixture(autouse=True)
def _isolated_drop_switch():
    """spectra/services/drop_switch.py keeps its decisions in a process-wide
    registry (the Timeline and Sonic read it) — reset per test."""
    from spectra.services import drop_switch
    drop_switch.forget()
    yield
    drop_switch.forget()


@pytest.fixture(autouse=True)
def _isolated_dwell():
    """spectra/services/dwell.py (minimum dwell, 2026-08-20) tracks the
    active scene's own latched entry time/seconds as bare module globals —
    same no-DI-seam shape as _isolated_ambient_music_gate above, and fed
    from the same no-DI-seam choke point _isolated_fire_history exists
    for (scene_sequencer.fire_scene_by_id). Any test that fires a scene
    for real would otherwise leak a latched dwell window into the next
    test — a later fire in a DIFFERENT test can get silently deferred by
    a still-running "minimum hold" from a fire the previous test made.
    Autouse so no individual test needs to know this store exists."""
    from spectra.services import dwell
    dwell.reset()
    yield
    dwell.reset()


@pytest.fixture(autouse=True)
def _isolated_preview_pause():
    """spectra/services/preview_pause.py (the flare/colour-set preview's
    global pause deadline) is a bare module global (_until) with no DI
    seam — same no-DI-seam shape as dwell.py above. scene_sequencer.
    fire_scene_by_id now reads it too (2026-08-21,
    fm/preview-must-hold-scene-changes), on top of the pre-existing
    room_preview.py/flare_preview.py callers — a leaked active pause from
    one test would now silently defer a scene fire in a completely
    unrelated test that never touches preview_pause itself. Autouse so no
    individual test needs to know this store exists."""
    from spectra.services import preview_pause
    preview_pause.clear()
    yield
    preview_pause.clear()


@pytest.fixture(autouse=True)
def _isolated_pulse_feed():
    """spectra/services/pulse_feed.py's `feed` singleton caches the current
    song's section table and its last computed values; a table cached by one
    test's fake analysis would otherwise be read by a later test using the
    same uri. Autouse, the param-watchdog shape below."""
    from spectra.services import pulse_feed
    pulse_feed.feed.reset()
    yield
    pulse_feed.feed.reset()


@pytest.fixture(autouse=True)
def _isolated_background_fade():
    """fx/background_fade.py's process default is a bare module global that
    SPECTRA PUSHES (room_controls.push_background_fade, on a save and when
    the live stack comes up). A test that saves background_fade_s=0 would
    otherwise leave every later test's backgrounds landing instantly."""
    from fx import background_fade
    background_fade.set_default_s(background_fade.DEFAULT_S)
    yield
    background_fade.set_default_s(background_fade.DEFAULT_S)


@pytest.fixture(autouse=True)
def _isolated_param_watchdog():
    """spectra/services/param_watchdog.py (the param orphan watchdog,
    2026-08-21) keeps its suspicion clocks / restore counts / give-ups as
    bare module globals — same no-DI-seam shape as dwell.py / preview_pause
    above. A suspicion started by one test's sweep would otherwise age into
    a restore inside an unrelated later test that happens to build the
    same virtual id. Autouse so no individual test needs to know this
    store exists."""
    from spectra.services import param_watchdog
    param_watchdog.reset()
    yield
    param_watchdog.reset()


@pytest.fixture(autouse=True)
def _isolated_dark_fixture_watch():
    """spectra/services/dark_fixture_watch.py (the dark fixture watch,
    2026-09-06) is module-global state with no DI seam — same shape as
    param_watchdog / activation_report above. A suspicion started by one
    test's sweep would otherwise ripen into a NAMED FAULT inside an
    unrelated later test that happens to sweep the same device id, and a
    fault count leaks straight onto the liveness payload every API test
    reads. Autouse so no individual test needs to know."""
    from spectra.services import dark_fixture_watch
    dark_fixture_watch.reset()
    yield
    dark_fixture_watch.reset()


@pytest.fixture(autouse=True)
def _isolated_ownership_reconciler():
    """spectra/services/ownership_reconciler.py (the second-writer warning,
    repaired HOUS-372-18) is module-global state with no DI seam — same
    shape as dark_fixture_watch above. A suspicion started by one test's
    pass would otherwise ripen into a NAMED warning inside an unrelated
    later test, and a warning count leaks straight onto the ownership and
    liveness payloads every API test reads. Autouse so no individual test
    needs to know."""
    from spectra.services import ownership_reconciler
    ownership_reconciler.reset()
    yield
    ownership_reconciler.reset()


@pytest.fixture(autouse=True)
def _isolated_activation_report():
    """spectra/services/activation_report.py (the take-back/resume
    activation report, 2026-08-21) is module-global state with no DI seam
    — same shape as param_watchdog above. A partial report recorded by one
    test's handover would otherwise show up as that test file's neighbour's
    "skipped light". Autouse so no individual test needs to know."""
    from spectra.services import activation_report
    activation_report.reset()
    yield
    activation_report.reset()


@pytest.fixture(autouse=True)
def _isolated_test_session(tmp_path, monkeypatch):
    """spectra/services/test_session.py (the TESTING IN PROGRESS declared-
    take record) is a plain module-level file store with no DI seam — same
    class as fire_history/sonic_usage above. A test that declares a take
    would otherwise write into the real repo's storage/spectra/ and, worse,
    leave his live bar claiming a test is running. Autouse so no individual
    test needs to know this store exists."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "TEST_SESSION_FILE", tmp_path / "test_session.json")


@pytest.fixture(autouse=True)
def _isolated_sonic_usage(tmp_path, monkeypatch):
    """spectra/services/sonic_usage.py (Sonic's durable per-call token-usage
    record, review page) is written from inside settings_agent.run_turn /
    settings_agent_cli.run_turn with no DI seam of its own — same class of
    risk as fire_history.py above. Autouse so no individual test needs to
    know this store exists."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "SONIC_USAGE_FILE", tmp_path / "sonic_usage.json")


@pytest.fixture(autouse=True)
def _isolated_lyric_labels(tmp_path, monkeypatch):
    """The sung-label store and each song's word matches (lyrics plan step 3):
    written with no DI seam, like fire_history above, and the automatic
    reader's pacing is module state. Autouse so no test can write his labels
    or edits."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "SUNG_LABELS_FILE", tmp_path / "sung_labels.json")
    monkeypatch.setattr(scfg, "LYRIC_MATCHES_DIR", tmp_path / "lyric_matches")
    monkeypatch.setattr(scfg, "LYRIC_EVENTS_FILE", tmp_path / "lyric_events.json")
    monkeypatch.setattr(scfg, "LYRIC_PLAYS_FILE", tmp_path / "lyric_plays.json")
    from spectra.services import lyric_reading
    lyric_reading.reset()


@pytest.fixture(autouse=True)
def _isolated_house_looks():
    """The look export's kept looks are module state, filled by the
    process lifespan's watcher: without this, one test's looks would be
    the next test's starting copy."""
    from spectra.services import house_looks
    house_looks.reset()
    yield
    house_looks.reset()


@pytest.fixture(autouse=True)
def _isolated_room_light_field(tmp_path, monkeypatch):
    """The room light-field map store, the room-effects spec store, AND the
    room-effects layer's process-global running state.

    Two no-DI-seam globals in one fixture, the _isolated_fire_history /
    _isolated_param_watchdog pattern: light_field.put_room and
    room_effects.put_effect write config paths directly, and
    room_effects._state is module-global (its gains are read from
    fx_seam.apply_writes and param_watchdog.sweep_once, so a run leaking
    out of one test would silently scale another test's writes). Autouse so
    no individual test needs to know either exists."""
    from spectra import config as scfg
    from spectra.services import room_effects
    monkeypatch.setattr(scfg, "ROOM_MAPS_FILE", tmp_path / "room_maps.json")
    monkeypatch.setattr(scfg, "ROOM_EFFECTS_FILE", tmp_path / "room_effects.json")
    monkeypatch.setattr(scfg, "ROOM_VIEW_FILE", tmp_path / "room_view.json")
    room_effects.reset()
    yield
    room_effects.reset()


@pytest.fixture(autouse=True)
def _isolated_calibrations(tmp_path, monkeypatch):
    """The CALIBRATION RECORD's store (spectra/services/calibration_store.py).

    A DIRECTORY rather than a file, and repointed for the same reason every
    other store here is: `calibration_store.save` writes
    `config.CALIBRATIONS_DIR` directly with no DI seam, and a calibration is
    the one artefact whose whole point is that it is never pruned — a test
    leaking one into the real `storage/spectra/calibrations/` would leave it
    there for good."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "CALIBRATIONS_DIR", tmp_path / "calibrations")
    yield


@pytest.fixture(autouse=True)
def _isolated_capture_queue(tmp_path, monkeypatch):
    """The unattended capture queue's store AND its module-global live run.

    Same class as _isolated_fire_history: `capture_queue` has no DI seam —
    `current`/`_stop` are process-global because there is one queue at a
    time by design, and `save_queue` writes `config.CAPTURE_QUEUE_FILE`
    directly. A queue left `current` by one test makes the next one's
    `running()` true, which is exactly the kind of leak nobody can find."""
    from spectra import config as scfg
    from spectra.services import capture_queue
    monkeypatch.setattr(scfg, "CAPTURE_QUEUE_FILE",
                        tmp_path / "capture_queue.json")
    capture_queue.current = None
    capture_queue._stop = False                        # noqa: SLF001
    yield
    capture_queue.current = None
    capture_queue._stop = False                        # noqa: SLF001


@pytest.fixture(autouse=True)
def _isolated_run_stop():
    """spectra/services/run_stop.py's one-night latch token (`current`) is a
    bare module global with no DI seam — same shape as capture_queue.current
    above. A test that mints a token via `night_run.start()` and then calls
    `abort()` directly, without ever awaiting the background task that would
    normally call `_finish()`/`run_stop.end()` (every dependency on that path
    is a plain async function with no real suspension, so the task never
    gets scheduled before teardown — see tests/test_night_self_take.py),
    leaves a token installed that the same test's own `abort()` has already
    made `.stopped`-truthy. A night left `current` by one test would make
    `run_stop.stopped()` read true in a later, unrelated test — including a
    bare `lever_selftest.run_selftest`, `pose_fingerprint.measure`,
    `room_mapping.run_mapping`, `commissioning.run_commission`, or
    `calibration_runs.run_calibration`/`run_amendment` call outside of any
    night — which is exactly the kind of leak nobody can find. Autouse so no
    individual test needs to know this latch exists."""
    from spectra.services import run_stop
    run_stop.end()
    yield
    run_stop.end()


@pytest.fixture(autouse=True)
def _isolated_device_timing(tmp_path, monkeypatch):
    """Two no-DI-seam globals in one fixture, same class as
    _isolated_fire_history: the per-device settings STORE
    (config.DEVICE_SETTINGS_FILE, a real write path under storage/spectra/)
    and fx.device_timing's process-global delay map + clock, which the
    device flush layer reads on every rendered frame. A leaked delay map
    would silently change the pacing of a later test's render, and a leaked
    fake clock would freeze it."""
    from fx import device_timing
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "DEVICE_SETTINGS_FILE",
                        tmp_path / "device_settings.json")
    # FX_LIVE_CONFIG_DIR is a READ path here, but a load-bearing one: with
    # the stack down, device_settings.resolve_offsets takes the room's
    # roster from that config, so a real fx-live config left in a worktree
    # would silently put his device ids into the delay map mid-test.
    monkeypatch.setattr(scfg, "FX_LIVE_CONFIG_DIR", tmp_path / "fx-live")
    device_timing.clear()
    device_timing.set_clock(None)
    yield
    device_timing.clear()
    device_timing.set_clock(None)


@pytest.fixture(autouse=True)
def _isolated_ambient_music_gate():
    """spectra/services/ambient_music_gate.py keeps the live hold, its looks
    and its in-flight transition as bare module globals, with no
    constructor seam, so without its own full reset one test's hold decides
    what a later test's restart check sees. Autouse so no individual test
    needs to know this exists."""
    from spectra.services import ambient_music_gate as gate
    gate.reset_state()
    yield
    gate.reset_state()


@pytest.fixture(autouse=True)
def _isolated_intensity_scale(tmp_path, monkeypatch):
    """spectra/services/intensity_scale.py (the per-song genre+bass render
    scale) has no DI seam either — its own module-level feature cache
    (_features) persists across tests, and its cache FILE
    (config.INTENSITY_SCALE_CACHE_FILE) is a real write path under
    storage/spectra/, same class of risk as fire_history above. Also
    repoints the read-only source dirs it (via analysis_reader) reads —
    AUDIO_SHAPES_DIR / TRAINING_PROFILES_FILE — to an empty tmp_path so a
    test exercising a production render_intensity default never sweeps the
    real (possibly very large) library, and repoints
    INTENSITY_SCALE_MARKS_FILE (intensity_scale_marks.py, the 2026-08-15
    per-track manual mark) — a real write path, same class of risk.
    Autouse so no individual test needs to know this exists."""
    from spectra import config as scfg
    from spectra.services import analysis_reader, intensity_scale
    monkeypatch.setattr(scfg, "INTENSITY_SCALE_CACHE_FILE",
                        tmp_path / "intensity_scale_features.json")
    monkeypatch.setattr(scfg, "INTENSITY_SCALE_MARKS_FILE",
                        tmp_path / "intensity_scale_marks.json")
    monkeypatch.setattr(scfg, "AUDIO_SHAPES_DIR", tmp_path / "audio_shapes")
    monkeypatch.setattr(scfg, "TRAINING_PROFILES_FILE",
                        tmp_path / "training_profiles.json")
    intensity_scale.invalidate_cache()
    analysis_reader._shape_index = {}
    analysis_reader._index_built = False
    yield
    intensity_scale.invalidate_cache()
    analysis_reader._shape_index = {}
    analysis_reader._index_built = False


@pytest.fixture(autouse=True)
def _isolated_analyzed_triggers(tmp_path, monkeypatch):
    """config.ANALYZED_TRIGGERS_DIR is a read-only spot-effects storage
    dir (services/analyzed_trigger_store.py's cache, one file per
    track_id) that spectra/services/testbed_marks.py globs over for the
    whole corpus. Repoint it to an empty tmp_path so a test never sweeps
    the real, possibly-large library of cached analyzed triggers — same
    class of risk as TRAINING_PROFILES_FILE/AUDIO_SHAPES_DIR above.
    Autouse so no individual test needs to know this exists."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "ANALYZED_TRIGGERS_DIR", tmp_path / "analyzed_triggers")


@pytest.fixture()
def ambient_env(tmp_path, monkeypatch, fresh_ledfx_client):
    """Ambient discovery against the recorded live topology: category file on
    tmp disk, target category configured, ambient_mode module state reset."""
    import services.device_category_service as dcs
    import services.ambient_mode as am

    cat_file = tmp_path / "device_categories.json"
    cat_file.write_text(json.dumps(LIVE_CATEGORIES), encoding="utf-8")
    monkeypatch.setattr(dcs, "CATEGORIES_FILE", cat_file)
    monkeypatch.setattr(am, "_groups_cache", None)
    monkeypatch.setattr(am, "_lock", None)
    am._light_cache.clear()
    object.__setattr__(am.settings, "ambient_target_category", LIVE_CATEGORY_ID)
    return am


#: A SECOND light-ownership world, for the offline proofs of the generic
#: two-step handover machinery (fx/light_ownership.py, spectra/services/
#: handover.py). SPECTRA is the only real world — the one this record used
#: to arbitrate against, `spot-effects`, is retired with the separate LedFX
#: program it drove (the Admiral, 2026-12-24: "we don't ever use the old
#: spotfx world or old ledfx, only spectra") — but the never-two-writers
#: ordering is the Admiral's architecture decision and its state machine
#: stays generic over `WORLDS`. A test that must prove quiesce-before-
#: activate, a lying quiesce, bus exclusivity or a failure landing needs a
#: from-world to land back on, so it names one here.
OTHER_WORLD = "other-world"


@pytest.fixture()
def two_worlds(monkeypatch):
    """Add OTHER_WORLD to fx.light_ownership.WORLDS for one test. Every
    gate and transition reads WORLDS (or `_settled_owners()`) at call time,
    so this is enough to make the record accept and arbitrate it."""
    from fx import light_ownership as lo
    monkeypatch.setattr(lo, "WORLDS", (lo.SPECTRA, OTHER_WORLD))
    return OTHER_WORLD


@pytest.fixture(autouse=True)
def _isolated_ownership_record(tmp_path_factory, monkeypatch):
    """EVERY test gets its OWN light-ownership record file. Nothing else.

    `fx.light_ownership.OWNERSHIP_FILE` points at the real
    `storage/spectra/ownership.json`. Until now a test that did not
    monkeypatch it READ HIS LIVE RECORD, and one that wrote would have
    WRITTEN it — a worktree isolates the filesystem, not this path
    (AGENTS.md). It only looked harmless because the ~45 files with an
    ownership story of their own all repoint it, and the rest never wrote.

    This fixture deliberately does NOT seed an owner: a fresh record reads
    the shipped default, `released`, exactly as a fresh machine would, so a
    test that needs SPECTRA to be driving the room asks for `owned_room`
    and says so. Hiding that precondition globally would also hide a real
    refusal regression.
    """
    import sys

    from fx import light_ownership as lo
    monkeypatch.setattr(
        lo, "OWNERSHIP_FILE",
        tmp_path_factory.mktemp("ownership") / "ownership.json")
    # AND THE ENGINE STARTS DARK. `spectra.services.engine.executor` is a
    # module global that `go_live()` swaps for the facade executor; a test
    # that takes the room genuinely goes live and the NEXT test inherits it
    # (tests/test_night_self_take.py's "a quiet take never switches the
    # engine live" is the one that notices). Only touched when the engine is
    # already imported AND already live, so an ordinary test pays nothing
    # and nothing imports the engine for this.
    engine_mod = sys.modules.get("spectra.services.engine")
    if engine_mod is not None and engine_mod.executor.mode != "recording":
        engine_mod.go_dark()
    yield


@pytest.fixture(autouse=True)
def _restored_device_categories(monkeypatch):
    """Whatever a test points `fx.device_model.CATEGORIES_FILE` at, the next
    test finds it where it was, including after a plain assignment.

    A category file left behind decides which virtuals count as driven
    (spectra/services/room_topology.py), so a later activation test sees its
    own virtuals left out and reads "no gaps" from a broken chain. Setting
    the path to its own value is what makes monkeypatch's undo put it back.
    """
    from fx import device_model
    monkeypatch.setattr(device_model, "CATEGORIES_FILE",
                        device_model.CATEGORIES_FILE)


@pytest.fixture()
def owned_room():
    """SPECTRA owns the lights for this test — the precondition, stated.

    Every production path that drives the room runs with the record already
    committed to SPECTRA (the live record has read `owner: spectra` since
    2026-11-19), and a great deal of behaviour asks: `room_available()` and
    the ambient hold, the house Hue hold, the crystal activation verify,
    `fx_seam`'s routing. Those tests used to get a yes for free, because the
    shipped default named the OTHER world and everything asking merely
    "is someone driving" (`owner != RELEASED`) was satisfied by it — while
    `fx_seam`, reading the same default, sent their writes down the
    spot-effects HTTP transport that no longer exists. With SPECTRA the only
    world (the Admiral, 2026-12-24) the default is `released`, so the
    precondition has to be named by the tests that rely on it.
    """
    from fx import light_ownership as lo
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    return lo.SPECTRA


@pytest.fixture(autouse=True)
def conductor_left_as_found(monkeypatch):
    """The engine's shared drift conductor goes back to how each test found it.

    A live scene fire (`scene_compiler.fire_scene`) hands its scene to
    `spectra.services.engine.conductor`, a module global the whole run
    shares. Left there, it is the scene showing for whatever test runs
    next: a later dwell hold plays its update on it, so the show log names
    an update that test never caused (tests/test_review_show_log_rows.py).
    Every test is held to this, so none has to ask. The test still fires on
    the conductor production wires to the response engine and the trigger
    engine; setting each attribute to its own value is what makes
    monkeypatch's undo put it back.

    The snapshot is total because the conductor sets every attribute in its
    __init__; an attribute first set in a method would not be restored.
    Only a conductor already built is snapshotted, so an ordinary test does
    not import the engine. A test that imports it for the first time, and
    fires a scene, is not restored: import the engine at module level there.
    """
    engine = sys.modules.get("spectra.services.engine")
    if engine is not None:
        for name, value in list(vars(engine.conductor).items()):
            monkeypatch.setattr(engine.conductor, name, value)
    yield


@pytest.fixture()
def facade_writes_nowhere(monkeypatch, owned_room):
    """SPECTRA's write seam, routed to a facade that accepts and discards.

    For a test that fires a scene and cares about the DECISION (did the gate
    skip it, did the arm release, which set did it fall back to) rather than
    the pixels. `fx_seam` refuses unless the room is owned AND a facade host
    is installed, so this fixture brings both: `owned_room` for the record,
    and the facade below. The conductor is restored for every test, so the
    next one does not find the scene this one fired still showing.

    Before SPECTRA was the only world these tests got this for free and
    wrongly: the shipped default named the other world, so `_require_owner`
    sent their writes down the spot-effects HTTP transport and the fake-LedFX
    harness answered. They were never exercising SPECTRA's own path. This
    fixture is that missing half, stated.
    """
    from types import SimpleNamespace

    from fx import facade
    from spectra.services import fx_seam

    sent: list[tuple[str, str, dict]] = []

    async def handle(method: str, path: str, **kwargs):
        sent.append((method, path, kwargs))
        return SimpleNamespace(status_code=200,
                               raise_for_status=lambda: None,
                               json=lambda: {"virtuals": {}})

    monkeypatch.setattr(facade, "handle", handle)
    monkeypatch.setattr(fx_seam, "facade_host_ready", lambda: True)
    return sent


@pytest.fixture()
def legacy_plane_may_write(monkeypatch):
    """Let `api/ledfx_client.py`'s write plane past its ownership gate.

    That gate is now a hardcoded False: the world it served is retired (the
    Admiral, 2026-12-24) and the plane runs in the spot-effects process with
    its OWN facade instance, so letting it write while SPECTRA drives the
    room is the 2026-08-13 two-writers incident by another road. It sheds
    every call by construction, and that is the safety property — not an
    oversight to be tested away.

    What this fixture is for is the plane's TRANSPORT MECHANICS, which some
    tests still prove: the 2026-08-12 starvation outage's bounded gate, its
    reset, the slot-leak class (tests/test_ledfx_gate.py) and the legacy
    SceneV2 compiler's facade write (tests/test_fx_headless.py). Those
    proofs are kept deliberately — the plane is dead but PRESENT, so if a
    later change ever revives it they are the guard that it still cannot
    hang. They prove mechanics, not reachability: nothing in production can
    open this gate.
    """
    from api import ledfx_client
    monkeypatch.setattr(ledfx_client, "_spot_effects_owns", lambda: True)
    _LEGACY_PLANE_OPEN.append(True)
    try:
        yield
    finally:
        _LEGACY_PLANE_OPEN.clear()
