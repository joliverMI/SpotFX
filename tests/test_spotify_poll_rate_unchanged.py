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
  2. NOTHING UNDER `spectra/` CAN REACH THE WEB API. No spotipy import, no
     `api.spotify.com`, no `accounts.spotify.com`, no import of the root
     Spotify client.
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

import pathlib
import re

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


# ── 2. SPECTRA cannot reach the Web API at all ──────────────────────────
SPECTRA_ROOT = pathlib.Path(__file__).resolve().parent.parent / "spectra"

FORBIDDEN = (
    ("spotipy", re.compile(r"\bimport\s+spotipy\b|\bfrom\s+spotipy\b")),
    ("api.spotify.com", re.compile(r"api\.spotify\.com")),
    ("accounts.spotify.com", re.compile(r"accounts\.spotify\.com")),
    ("api.spotify_client", re.compile(
        r"from\s+api(\.spotify_client)?\s+import\s+[^\n]*spotify_client"
        r"|\bimport\s+api\.spotify_client\b")),
)


def test_nothing_under_spectra_can_call_the_spotify_web_api():
    offenders: list[str] = []
    for path in SPECTRA_ROOT.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in FORBIDDEN:
            if pattern.search(body):
                offenders.append(f"{path.relative_to(SPECTRA_ROOT.parent)}: {label}")
    assert offenders == [], offenders


def test_the_new_modules_make_no_outbound_request_but_to_loopback():
    """The two new lanes reach exactly three places, all of them local:
    `docker exec` into his player's container, River on loopback (through
    `known_buffer`, which already did), and snapserver on loopback."""
    from spectra.services import player_clock, speaker_clock
    for module in (player_clock, speaker_clock):
        body = pathlib.Path(module.__file__).read_text(encoding="utf-8")
        for host in ("api.spotify.com", "open.spotify.com", "spotipy"):
            assert host not in body, f"{module.__name__} mentions {host}"
    assert speaker_clock.snapcast_url().startswith("http://127.0.0.1")
    assert player_clock.reader_argv()[0] == "docker"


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
