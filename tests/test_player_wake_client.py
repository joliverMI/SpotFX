"""THE WAKE, on the SpotFX side (services/player_wake_client.py).

The module's whole safety argument is THE FLOOR: a wake can shorten the
polling loop's wait, but it can never put a Spotify Web API request within
one ordinary playing interval of the previous request. These tests hold
that down, each admission rule that keeps a wasted poll from happening at
all, and the promise that every failure path is exactly today's behaviour.

`tests/test_spotify_poll_rate_unchanged.py` drives whole event streams
through the same code and counts the requests; this file is the unit half.
"""
from __future__ import annotations

import asyncio
import socket

import pytest
from fastapi import FastAPI, Request

from config import settings
from models.state import SpotifyTrackInfo, state
from services import player_wake_client as pwc


def _block(**over):
    """A transition block as SPECTRA publishes it, with every gate open."""
    body = {"seq": 1, "kind": "play", "age_ms": 40.0, "enabled": True,
            "state": "fresh", "is_playing": True, "track_id": "AAA",
            "player_device_name": "Serenity",
            "pause_settle_ms": 500.0, "tick_ms": 50.0}
    body.update(over)
    return body


def _track(**over):
    body = {"spotify_uri": "spotify:track:AAA", "title": "t", "artist": "a",
            "duration_ms": 200_000, "progress_ms": 10_000, "is_playing": True,
            "fetched_at": 0.0}
    body.update(over)
    return SpotifyTrackInfo(**body)


@pytest.fixture(autouse=True)
def _clean_state():
    before = (state.current_track, state.on_target_device)
    state.current_track, state.on_target_device = None, False
    yield
    state.current_track, state.on_target_device = before


# ── the admission rules ─────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["play", "track", "pause"])
def test_each_of_the_three_edges_arms_a_wake(kind):
    assert pwc.consider(_block(kind=kind), now=10.0) == kind
    assert pwc.pending() == kind


def test_one_wake_per_transition_and_never_the_same_seq_twice():
    assert pwc.consider(_block(seq=4), now=10.0) == "play"
    pwc._spend("wake")                      # the polling loop spent it
    assert pwc.consider(_block(seq=4, kind="pause"), now=11.0) == ""
    assert pwc.pending() == ""
    # A counter that has not moved is a QUIET ROUND, not a refusal — a
    # timed-out long poll brings back the same seq every time, and counting
    # that beside the real refusals would bury them.
    assert pwc.diagnostics()["quiet_rounds"] == 1
    assert "already-seen" not in pwc.diagnostics()["refusals"]
    # A NEW seq is news again.
    assert pwc.consider(_block(seq=5, kind="pause"), now=12.0) == "pause"


def test_a_block_with_no_transition_in_it_arms_nothing():
    assert pwc.consider(_block(seq=0, kind=""), now=10.0) == ""
    assert pwc.diagnostics()["refusals"]["no-transition"] == 1


@pytest.mark.parametrize("over,reason", [
    ({"enabled": False}, "reader-off"),
    ({"state": "stale"}, "not-fresh"),
    ({"state": "down"}, "not-fresh"),
    ({"state": "disabled"}, "not-fresh"),
    ({"age_ms": None}, "no-age"),
    ({"age_ms": 5000.0}, "too-old"),
    ({"player_device_name": "Kitchen speaker"}, "other-player"),
    ({"player_device_name": ""}, "other-player"),
])
def test_every_gate_refuses_with_its_own_named_reason(over, reason):
    assert pwc.consider(_block(**over), now=10.0) == ""
    assert pwc.pending() == ""
    assert pwc.diagnostics()["refusals"][reason] == 1


def test_a_malformed_block_is_refused_and_does_not_move_the_seen_counter():
    for bad in (None, "nope", [], {}, {"seq": "4"}, {"seq": True}):
        assert pwc.consider(bad, now=10.0) == ""
    assert pwc.diagnostics()["seen_seq"] is None
    assert pwc.diagnostics()["refusals"]["malformed"] == 6


def test_casting_elsewhere_falls_back_to_ordinary_polling():
    """The captain's stated limit. The Web API's last answer says something
    is actively playing that is NOT one of our devices — so the player we
    read is not the one making the sound, and the cadence carries it."""
    state.current_track = _track(is_playing=True, device_name="Phone")
    state.on_target_device = False
    assert pwc.consider(_block(), now=10.0) == ""
    assert pwc.diagnostics()["refusals"]["cast-elsewhere"] == 1


def test_an_idle_account_is_not_casting_elsewhere():
    """The case the whole feature exists for: nothing playing anywhere as
    far as the Web API knows, and the player itself has just started."""
    state.current_track = None
    state.on_target_device = False
    assert pwc.consider(_block(), now=10.0) == "play"


def test_a_paused_track_on_our_own_device_is_not_casting_elsewhere():
    state.current_track = _track(is_playing=False, device_name="Serenity")
    state.on_target_device = False          # on_target_device needs playing
    assert pwc.consider(_block(kind="play"), now=10.0) == "play"


# ── the floor ───────────────────────────────────────────────────────────
def _virtual(start=1000.0):
    now = {"t": start}

    async def sleep(seconds):
        now["t"] += max(0.0, float(seconds))
        await asyncio.sleep(0)

    return now, sleep, (lambda: now["t"])


async def _never(timeout):
    """A waiter that is never nudged: it sleeps out whatever it is given.
    Used with a virtual clock, so a 30 s wait costs nothing."""
    await asyncio.sleep(0)


def test_with_no_wake_the_wait_is_exactly_the_interval():
    now, sleep, clock = _virtual()

    async def waiter(timeout):
        now["t"] += max(0.0, float(timeout))
        await asyncio.sleep(0)

    out = asyncio.run(pwc.sleep_until_next_poll(
        30.0, sleep=sleep, clock=clock, waiter=waiter))
    assert out == "scheduled"
    assert now["t"] - 1000.0 == pytest.approx(30.0)


def test_a_wake_outside_the_floor_cuts_the_wait_immediately():
    """The headline case: idle, 30 s to wait, he presses play. The floor is
    long clear because the last request was 12 s ago."""
    now, sleep, clock = _virtual()
    pwc.note_poll(now["t"] - 12.0)
    pwc.consider(_block(), now=now["t"])
    out = asyncio.run(pwc.sleep_until_next_poll(
        30.0, sleep=sleep, clock=clock, waiter=_never))
    assert out == "wake"
    assert now["t"] - 1000.0 == pytest.approx(0.0)
    assert pwc.pending() == ""


def test_a_wake_inside_the_floor_defers_to_the_floor_and_no_sooner():
    """He presses play 1 s after a poll. The wait is brought forward to the
    earliest instant the floor allows — `min_gap_s()` after that poll — and
    not one millisecond earlier."""
    now, sleep, clock = _virtual()
    pwc.note_poll(now["t"] - 1.0)
    pwc.consider(_block(), now=now["t"])
    out = asyncio.run(pwc.sleep_until_next_poll(
        30.0, sleep=sleep, clock=clock, waiter=_never))
    assert out == "wake-floor"
    assert now["t"] - 1000.0 == pytest.approx(pwc.min_gap_s() - 1.0)
    assert pwc.pending() == ""


def test_a_wake_whose_floor_lands_after_the_scheduled_poll_changes_nothing():
    """Inside the end-of-song burst the cadence is already 500 ms, so the
    floor can never be reached — the wake is spent, the cadence is left
    exactly alone, and no request is added."""
    now, sleep, clock = _virtual()
    pwc.note_poll(now["t"])
    pwc.consider(_block(), now=now["t"])

    async def waiter(timeout):
        now["t"] += max(0.0, float(timeout))
        await asyncio.sleep(0)

    out = asyncio.run(pwc.sleep_until_next_poll(
        0.5, sleep=sleep, clock=clock, waiter=waiter))
    assert out == "scheduled"
    assert now["t"] - 1000.0 == pytest.approx(0.5)
    assert pwc.diagnostics()["woke"]["absorbed"] == 1


def test_the_floor_is_the_ordinary_playing_cadence_by_construction(monkeypatch):
    """Not its own number: raise his playing interval and the floor rises
    with it, so "never faster than this process already polls" stays true
    without anyone remembering to edit a constant."""
    assert pwc.min_gap_s() == settings.poll_interval_playing_ms / 1000.0
    monkeypatch.setattr(settings, "poll_interval_playing_ms", 9000)
    assert pwc.min_gap_s() == 9.0


def test_a_wake_with_no_poll_ever_taken_still_respects_a_full_floor():
    """Nothing has been stamped yet (a fresh process). The floor is
    measured from NOW, which is the conservative direction — later, never
    earlier."""
    now, sleep, clock = _virtual()
    assert pwc.last_poll_mono() is None
    pwc.consider(_block(), now=now["t"])
    out = asyncio.run(pwc.sleep_until_next_poll(
        30.0, sleep=sleep, clock=clock, waiter=_never))
    assert out == "wake-floor"
    assert now["t"] - 1000.0 == pytest.approx(pwc.min_gap_s())


def test_a_zero_interval_never_waits_and_never_spends_a_wake():
    now, sleep, clock = _virtual()
    pwc.note_poll(now["t"] - 99.0)
    pwc.consider(_block(), now=now["t"])
    out = asyncio.run(pwc.sleep_until_next_poll(
        0.0, sleep=sleep, clock=clock, waiter=_never))
    assert out == "scheduled"
    assert pwc.pending() == "play"       # still armed for the next wait


# ── the lane ────────────────────────────────────────────────────────────
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _serve(app, port: int):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    return server, task


def test_the_read_is_one_loopback_get_of_spectras_own_route(monkeypatch):
    """A read, and only a read, against SPECTRA's own port — never the
    proxy, never the live :8010, and never anything but GET. Proven
    behaviourally against a catch-all local app."""
    app = FastAPI()
    seen: list[tuple[str, str, str]] = []

    @app.api_route("/{full_path:path}",
                   methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def catch_all(full_path: str, request: Request):
        seen.append((request.method, request.url.path, request.url.query))
        return _block(seq=0, kind="")

    async def scenario():
        port = _free_port()
        server, task = await _serve(app, port)
        monkeypatch.setattr(settings, "spectra_port", port)
        try:
            assert isinstance(await pwc.ask_once(), dict)
        finally:
            server.should_exit = True
            await task

    asyncio.new_event_loop().run_until_complete(scenario())
    assert [row[:2] for row in seen] == [
        ("GET", "/spectra/api/timing/player-transitions")]
    assert "since=-1" in seen[0][2] and f"wait_ms={pwc.WAIT_MS}" in seen[0][2]
    assert pwc.endpoint().startswith("http://127.0.0.1:")


def test_the_lane_reaches_the_real_route_and_reads_the_real_block(monkeypatch):
    """Against SPECTRA's own router, served locally: the route exists, the
    shape is the one `consider()` parses, and a player nothing has been
    heard from arms nothing."""
    from spectra.api import timing
    app = FastAPI()
    app.include_router(timing.router, prefix="/spectra")

    async def scenario():
        port = _free_port()
        server, task = await _serve(app, port)
        monkeypatch.setattr(settings, "spectra_port", port)
        try:
            return await pwc.ask_once()
        finally:
            server.should_exit = True
            await task

    block = asyncio.new_event_loop().run_until_complete(scenario())
    assert isinstance(block, dict)
    assert block["enabled"] is False and block["kind"] == ""
    assert pwc.consider(block, now=10.0) == ""


def test_nothing_listening_is_not_an_error_and_arms_nothing(monkeypatch):
    monkeypatch.setattr(settings, "spectra_port", _free_port())
    assert asyncio.run(pwc.ask_once()) is None
    assert pwc.pending() == ""
    assert pwc.diagnostics()["last_error"]


def test_an_unreachable_spectra_backs_off_instead_of_hammering(monkeypatch):
    monkeypatch.setattr(settings, "spectra_port", _free_port())
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(float(seconds))

    asyncio.run(pwc.run_supervised(sleep=sleep, rounds=4))
    assert slept == [pwc.BACKOFF_MIN_S, 2.0, 4.0, 8.0]
    assert pwc.diagnostics()["lane_up"] is False


def test_a_switched_off_player_clock_is_rechecked_slowly(monkeypatch):
    """The shipped default. Holding a 20 s connection open forever to be
    told "still off" is pointless, so the lane waits instead — and arms
    nothing while it does."""
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(float(seconds))

    async def fake_ask(_factory=None):
        return _block(seq=0, kind="", enabled=False, state="disabled")

    monkeypatch.setattr(pwc, "ask_once", fake_ask)
    asyncio.run(pwc.run_supervised(sleep=sleep, rounds=2))
    assert slept == [pwc.IDLE_WHEN_OFF_S, pwc.IDLE_WHEN_OFF_S]
    assert pwc.pending() == ""


def test_the_lane_arms_a_wake_from_a_live_round(monkeypatch):
    """The whole lane, end to end on fakes: a round that brings back a play
    edge leaves exactly one wake armed and no sleep."""
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(float(seconds))

    async def fake_ask(_factory=None):
        return _block(seq=7, kind="play")

    monkeypatch.setattr(pwc, "ask_once", fake_ask)
    asyncio.run(pwc.run_supervised(sleep=sleep, rounds=1))
    assert slept == []
    assert pwc.pending() == "play"
    assert pwc.diagnostics()["lane_up"] is True
    assert pwc.diagnostics()["admitted"] == 1


def test_a_two_hundred_with_an_unreadable_body_backs_off_instead_of_looping(
        monkeypatch):
    """A SPECTRA whose route answers something else entirely. Asking again
    immediately would be a tight loop against a peer that cannot help, so
    it is treated as a failed round — backoff and all."""
    slept: list[float] = []

    async def sleep(seconds):
        slept.append(float(seconds))

    async def fake_ask(_factory=None):
        return {"detail": "Not Found"}

    monkeypatch.setattr(pwc, "ask_once", fake_ask)
    asyncio.run(pwc.run_supervised(sleep=sleep, rounds=3))
    assert slept == [pwc.BACKOFF_MIN_S, 2.0, 4.0]
    assert pwc.pending() == ""
    assert pwc.diagnostics()["refusals"]["malformed"] == 3


def test_the_debug_read_reports_the_lane_and_arms_nothing():
    """`/api/debug/player-wake` is how "why did it not fire" gets answered
    — every refusal counted by reason — and it is a read: calling it cannot
    arm, spend or change a wake."""
    from fastapi.testclient import TestClient

    from routers import debug_router

    app = FastAPI()
    app.include_router(debug_router.router)
    pwc.consider(_block(player_device_name="Kitchen speaker"), now=10.0)
    body = TestClient(app).get("/api/debug/player-wake").json()
    assert body["refusals"]["other-player"] == 1
    assert body["pending"] == ""
    assert body["min_gap_ms"] == settings.poll_interval_playing_ms
    assert body["endpoint"].startswith("http://127.0.0.1:")
    assert pwc.pending() == ""
