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

THREE ASSERTIONS, each closing a different way the rate could creep up:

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
    from spectra import config as scfg
    from spectra.services import player_clock as pc
    from spectra.services import speaker_clock as sc
    from spectra.services import speaker_clock_calibration as cal

    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")

    assert sc.snapcast_url().startswith("http://127.0.0.1")
    assert pc.reader_argv()[0] == "docker"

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
