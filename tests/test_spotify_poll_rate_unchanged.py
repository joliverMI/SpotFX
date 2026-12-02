"""THE SPOTIFY WEB API RATE DID NOT GO UP — the Admiral's own constraint
(2026-12-01): "make sure we aren't polling the spotify api any more
frequently than we do ... we will get timed out if we poll too often."

THE ANSWER IS STRUCTURAL, NOT A BUDGET. The player's own clock and the
speaker clock live entirely in `spectra/`, which has no Spotify credential,
no Spotify client and no route to one: SPECTRA reads SpotFX's
already-polled state over the local bridge WebSocket and reads the player's
MPRIS position straight off the player. So the number of Web API requests
the feature adds is exactly zero, and these tests pin that rather than
asserting a rate nobody can count.

THE WAKE (2026-12-01) IS THE ONE PART THAT CAN MOVE A REQUEST, so it gets
its own section (4) below. It never ADDS one: a transition SPECTRA saw cuts
the polling loop's current wait short, the cadence timer restarts from the
poll that follows, and no wake-driven request may land within
`player_wake_client.min_gap_s()` — this process's own ordinary playing
cadence — of the previous request. Section 4 drives event streams, rapid
pause/resume toggling included, through the real decision code on a virtual
clock and counts the requests that come out.

FOUR ASSERTIONS, each closing a different way the rate could creep up:

  1. THE CADENCE IS UNCHANGED. The five numbers that decide how often
     SpotFX asks Spotify anything are pinned to the values in effect on
     2026-12-01. Lowering one is a deliberate, visible edit to this file;
     raising one fails.
  2. THE NEW LANES NEVER OPEN A CONNECTION BUT TO LOOPBACK. Every real
     socket connection attempt made while driving `speaker_clock`'s
     snapcast poll, `speaker_clock_calibration`'s window and
     `player_clock`'s reader-supervisor lane is intercepted and refused
     before it can leave the process (so this never actually touches
     anything live on the host, loopback included) and recorded; the
     recording is what proves none of them ever reaches for a real host.
  3. THE INTERVAL FUNCTION STILL RETURNS THE SAME INTERVALS for the same
     playback states, so nothing in this change moved the burst windows
     either.
  4. THE WAKE CANNOT RAISE THE RATE OVER AN EVENT STREAM. The real
     admission rules and the real interruptible wait are driven on a
     virtual clock through a resume from idle, 200 pause/resume toggles, a
     song boundary inside the end-of-song burst and a lane that is simply
     down — counting every request each time and comparing it against
     today's.

The deliberate non-goal, stated here so a later reader does not think it
was missed: SpotFX's end-of-song burst (500 ms through the last 8 000 ms)
is now REDUNDANT for boundary detection, because the player's own
`mpris:trackid` flips 1.6-2.9 s earlier than the Web API URI does on his
own blended playlist (measured 2026-12-01, 4 transitions). Removing that
burst would LOWER the request rate further — but it is root `config.py`, so
it only takes effect on a SpotFX restart, which this change is not
authorized to perform. It is left exactly as it is; see
`docs/agents/player-clock.md`.
"""
from __future__ import annotations

import asyncio
import socket

import pytest

from config import settings
from models.state import SpotifyTrackInfo, state


# ── 1. the cadence, pinned ──────────────────────────────────────────────
#: The intervals in effect on 2026-12-01, when the Admiral set the ceiling.
#: A LOWER number here (fewer requests) is a deliberate edit to this map; a
#: higher one is the thing he asked us not to do.
CADENCE_AS_OF_2026_12_01 = {
    "poll_interval_playing_ms": 5000,
    "poll_interval_paused_ms": 10000,
    "poll_interval_idle_ms": 30000,
    "poll_interval_end_song_ms": 500,
    "poll_end_song_burst_duration_ms": 3000,
    "poll_start_burst_duration_ms": 4000,
    "pretransition_burst_window_ms": 8000,
    "absorb_poll_interval_ms": 1000,
}


@pytest.mark.parametrize("name,expected", sorted(CADENCE_AS_OF_2026_12_01.items()))
def test_poll_cadence_is_not_faster_than_it_was(name, expected):
    """An INTERVAL may only grow (slower = fewer requests); a BURST WINDOW
    may only shrink (less time spent at the fast rate)."""
    actual = getattr(settings, name)
    if name.endswith("_interval_ms") or name.endswith("_interval_playing_ms"):
        assert actual >= expected, f"{name} got faster: {actual} < {expected}"
    elif "burst_duration" in name or "burst_window" in name:
        assert actual <= expected, f"{name} widened: {actual} > {expected}"
    else:
        assert actual >= expected, f"{name} got faster: {actual} < {expected}"


def test_the_whole_cadence_is_still_exactly_these_numbers():
    """Belt and braces on the row above: the exact shipped values, so a
    change to any of them has to come through this file and say why."""
    actual = {name: getattr(settings, name)
              for name in CADENCE_AS_OF_2026_12_01}
    assert actual == CADENCE_AS_OF_2026_12_01


# ── 2. the new lanes never reach past loopback ──────────────────────────
_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def test_the_new_lanes_attempt_no_connection_but_to_loopback(monkeypatch, tmp_path):
    """Drives the three reachable entry points the player's clock and the
    speaker clock added — `speaker_clock.poll_snapcast_once()`,
    `speaker_clock_calibration.run()` and
    `player_clock.run_reader_supervised()` — with every real socket
    connection and DNS resolution in the process intercepted and refused
    before it can leave the machine. Refusing EVERY attempt, including a
    genuinely loopback one, means this test can never actually reach
    anything running on the host (snapserver, SPECTRA, spot-effects or
    anything else) — it only records where each attempt was headed, which
    is what proves none of them ever reaches for a real host regardless of
    how the destination was spelled in the source."""
    from services import player_wake_client as pwc
    from spectra import config as scfg
    from spectra.services import player_clock as pc
    from spectra.services import speaker_clock as sc
    from spectra.services import speaker_clock_calibration as cal

    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")

    assert sc.snapcast_url().startswith("http://127.0.0.1")
    assert pc.reader_argv()[0] == "docker"
    assert pwc.endpoint().startswith("http://127.0.0.1")

    attempts: list = []

    def guarded_connect(self, address):
        attempts.append(address)
        raise ConnectionRefusedError(f"blocked for the test: {address!r}")

    def guarded_getaddrinfo(host, *args, **kwargs):
        attempts.append(host)
        raise socket.gaierror(f"blocked for the test: {host!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)

    asyncio.run(sc.poll_snapcast_once())

    class _FakeBridge:
        def track_uri(self):
            return None

        def shape_offset_ms(self):
            return None

        def device_name(self):
            return ""

        def track_position_ms(self):
            return None

    ticks = {"t": 0.0}

    async def fake_sleep(seconds):
        ticks["t"] += seconds

    asyncio.run(cal.run(seconds=0.1, bridge_obj=_FakeBridge(),
                        sleep=fake_sleep, clock=lambda: ticks["t"],
                        store_path=tmp_path / "speaker_clock_calibration.json"))

    class _FakeProc:
        @property
        def stdout(self):
            async def gen():
                for _ in ():
                    yield b""
            return gen()

    asyncio.run(pc.run_reader_supervised(spawn=lambda argv: _FakeProc(), starts=1))

    # THE WAKE's lane: one long-polled read against SPECTRA's own loopback
    # port, and no other destination it could reach for.
    async def _no_sleep(seconds):
        return None

    asyncio.run(pwc.run_supervised(sleep=_no_sleep, rounds=1))

    assert attempts, "expected at least one real connection attempt to inspect"
    for addr in attempts:
        host = addr[0] if isinstance(addr, tuple) else addr
        if isinstance(host, bytes):
            host = host.decode("utf-8", "replace")
        assert host in _LOOPBACK_HOSTS, f"non-loopback connection attempted: {addr!r}"


# ── 3. the interval function, state by state ────────────────────────────
def _track(**over):
    body = {"spotify_uri": "spotify:track:AAA", "title": "t", "artist": "a",
            "duration_ms": 200_000, "progress_ms": 10_000, "is_playing": True,
            "fetched_at": 0.0}
    body.update(over)
    return SpotifyTrackInfo(**body)


@pytest.fixture(autouse=True)
def _clean_state():
    before = (state.current_track, state.absorb_fast_poll,
              state.last_activity_time)
    yield
    (state.current_track, state.absorb_fast_poll,
     state.last_activity_time) = before


def test_interval_for_each_playback_state_is_unchanged(monkeypatch):
    import time as _time
    from api import spotify_client

    monkeypatch.setattr(spotify_client, "_burst_until", 0.0)
    state.absorb_fast_poll = False
    state.last_activity_time = _time.monotonic()

    state.current_track = None
    assert spotify_client._poll_interval_ms() == 5000

    state.current_track = _track(is_playing=False)
    assert spotify_client._poll_interval_ms() == 10000

    state.current_track = _track(progress_ms=10_000, fetched_at=_time.monotonic())
    assert spotify_client._poll_interval_ms() == 5000

    # Inside the pretransition window: the burst rate, unchanged at 500 ms
    # over the last 8 000 ms.
    state.current_track = _track(progress_ms=193_000,
                                 fetched_at=_time.monotonic())
    assert spotify_client._poll_interval_ms() == 500

    state.current_track = None
    state.last_activity_time = _time.monotonic() - 1200
    assert spotify_client._poll_interval_ms() == 30000


# ── 4. the wake cannot raise the rate, over an event stream ─────────────
#
# THE SIMULATOR BELOW IS THE PROOF. It runs the SHAPE of
# `api/spotify_client.polling_loop` — poll, stamp the request, wait the
# cadence — with the real `player_wake_client.sleep_until_next_poll()` and
# the real `consider()` admission rules in place, on a virtual clock, and
# records the monotonic instant of every request. A transition is handed to
# the lane at the instant the scenario says the player moved, exactly as a
# long-polled read would deliver it.
#
# What each scenario then asserts is the thing the Admiral asked for: not
# "the code looks careful" but "count the requests, and compare".
from services import player_wake_client as pwc


def _transition_block(seq, kind):
    """A transition block with every gate open — the one SPECTRA publishes
    when his own player moves on his own device."""
    return {"seq": seq, "kind": kind, "age_ms": 0.0, "enabled": True,
            "state": "fresh", "is_playing": kind != "pause",
            "track_id": "AAA", "player_device_name": "Serenity"}


def _requests(interval_ms, duration_s, moves, *, wake_lane_up=True):
    """Every Web API request the loop would make, in monotonic order.

    `moves` is [(when, kind), ...] — the instants the PLAYER moved.
    `wake_lane_up=False` is today's behaviour with this feature absent (or
    SPECTRA down, the clock off, the reader stale: every one of those is
    the same thing to this loop — no transition ever arrives)."""
    t = {"v": 0.0}
    made: list[float] = []
    queue = sorted(moves)
    seq = {"n": 0}

    async def sleep(seconds):
        t["v"] += max(0.0, float(seconds))

    async def waiter(timeout):
        """Stands in for the long-polled read: it returns early exactly
        when a transition the lane ACCEPTS arrives inside the window."""
        deadline = t["v"] + max(0.0, float(timeout))
        while queue and queue[0][0] <= deadline:
            when, kind = queue.pop(0)
            t["v"] = max(when, t["v"])
            if not wake_lane_up:
                continue
            seq["n"] += 1
            pwc.consider(_transition_block(seq["n"], kind), now=t["v"])
            if pwc.pending():
                return
        t["v"] = deadline

    async def run():
        while t["v"] <= duration_s:
            made.append(t["v"])
            pwc.note_poll(t["v"])
            await pwc.sleep_until_next_poll(interval_ms / 1000.0,
                                            sleep=sleep,
                                            clock=lambda: t["v"],
                                            waiter=waiter)

    asyncio.run(run())
    return made


def _gaps(made):
    return [b - a for a, b in zip(made, made[1:])]


def test_a_resume_from_idle_is_noticed_fast_and_costs_no_extra_request():
    """THE HEADLINE. Idle cadence, 30 s; he presses play 7 s in. Today the
    show finds out at t=30; with the wake it finds out at t=7 — and over
    the same two minutes the number of requests does not go up."""
    duration = 120.0
    before = _requests(settings.poll_interval_idle_ms, duration,
                       [(7.0, "play")], wake_lane_up=False)
    pwc.reset_for_tests()
    after = _requests(settings.poll_interval_idle_ms, duration,
                      [(7.0, "play")])
    assert 7.0 in after, "the resume did not bring a poll forward"
    assert len(after) <= len(before), (
        f"the wake added requests: {len(after)} > {len(before)}")


def test_two_hundred_pause_resume_toggles_cannot_outpace_the_playing_cadence():
    """THE FLAPPING CASE. A hand on the space bar: 200 transitions in two
    minutes, from the slowest cadence there is. Every gap still respects
    the floor, and the total stays under what this process already does
    while a song is simply playing."""
    duration = 120.0
    moves = [(0.5 + 0.6 * i, "pause" if i % 2 else "play") for i in range(200)]
    made = _requests(settings.poll_interval_idle_ms, duration, moves)
    floor = pwc.min_gap_s()
    assert min(_gaps(made)) >= floor - 1e-9, (
        f"two requests closer than the floor: {min(_gaps(made))} < {floor}")
    playing_cadence_count = int(duration / (settings.poll_interval_playing_ms
                                            / 1000.0)) + 1
    assert len(made) <= playing_cadence_count, (
        f"{len(made)} requests beats the playing cadence's "
        f"{playing_cadence_count}")


def test_inside_the_end_of_song_burst_the_wake_changes_nothing_at_all():
    """The cadence is already 500 ms there, so the floor is never reached:
    the request instants are IDENTICAL with the wake and without it, even
    with a song boundary and a pause landing in the middle."""
    duration = 10.0
    moves = [(2.3, "track"), (4.1, "pause"), (4.9, "play")]
    before = _requests(settings.poll_interval_end_song_ms, duration, moves,
                       wake_lane_up=False)
    pwc.reset_for_tests()
    after = _requests(settings.poll_interval_end_song_ms, duration, moves)
    assert after == before


def test_a_lane_that_is_down_is_byte_for_byte_todays_cadence():
    """SPECTRA unreachable, `player_clock_enabled` off, the reader stale,
    the player not one of ours: to this loop every one of those is the same
    thing — no transition ever arrives — and the request instants are
    exactly the ones the bare `asyncio.sleep(interval)` produced."""
    duration = 90.0
    moves = [(3.0, "play"), (40.0, "pause"), (41.0, "play")]
    made = _requests(settings.poll_interval_idle_ms, duration, moves,
                     wake_lane_up=False)
    step = settings.poll_interval_idle_ms / 1000.0
    expected = []
    t = 0.0
    while t <= duration:
        expected.append(t)
        t += step
    assert made == pytest.approx(expected)


def test_no_event_stream_can_beat_todays_own_fastest_rate():
    """THE CEILING, stated once over every cadence this process uses: a
    transition on every single sample the player can produce (20 a second,
    for a minute) still cannot put two requests closer together than
    today's own fastest poll."""
    fastest_today = settings.poll_interval_end_song_ms / 1000.0
    moves = [(0.05 * i, "pause" if i % 2 else "play") for i in range(1, 1200)]
    for interval_ms in (settings.poll_interval_idle_ms,
                        settings.poll_interval_paused_ms,
                        settings.poll_interval_playing_ms,
                        settings.poll_interval_end_song_ms):
        pwc.reset_for_tests()
        made = _requests(interval_ms, 60.0, list(moves))
        assert min(_gaps(made)) >= min(fastest_today,
                                       interval_ms / 1000.0) - 1e-9
