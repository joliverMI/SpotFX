"""services/player_boundary.py — the root sweep's one read of SPECTRA's
player clock, and the Boundary.song_start() it reads.

The question under test is the one that explains the Dopamine defect
(2026-12-01): WHERE DID THIS SONG'S AUDIO BEGIN, as against where the sweep's
capture clock assumed it did. Nothing here touches the network: the pure half
(`check_from_state`) takes the published block, and the HTTP half is driven
against a local app so no test can reach the live SPECTRA on :8010.
"""
from __future__ import annotations

import asyncio
import socket
import time

import pytest
from fastapi import FastAPI, Request

from config import settings
from services import player_boundary as pb
from spectra.services import player_clock as pc


# ── The SPECTRA side: a boundary knows when the song actually started ───────

def test_a_boundary_reports_the_instant_the_song_started_not_the_flip():
    """His player flips `mpris:trackid` and then holds Position = 0 while the
    PREVIOUS song's tail plays — measured at 0.20 s, 2.20 s and 6.90 s on
    three transitions, 2026-12-01. The flip is not the song's start."""
    b = pc.Boundary(stamp=1000.0, previous="/com/spotify/track/a",
                    current="/com/spotify/track/b", position_ms=0.0,
                    advanced_at=1005.85, advanced_from_ms=0.0)
    assert b.stall_ms() == pytest.approx(5850.0)
    assert b.song_start() == pytest.approx(1005.85)
    # A flip straight into a song already playing: the start is wound BACK by
    # how far in it already was (the other shape the measurement found).
    mid = pc.Boundary(stamp=2000.0, previous="a", current="b", position_ms=8697.0,
                      advanced_at=2000.05, advanced_from_ms=8697.0)
    assert mid.song_start() == pytest.approx(2000.05 - 8.697)
    # Still pinned: there is no honest answer yet, so there is no answer.
    assert pc.Boundary(stamp=3000.0, previous="a", current="b",
                       position_ms=0.0).song_start() is None


def test_the_state_block_publishes_every_kept_boundary_newest_first():
    pc.reset_for_tests()
    try:
        now = time.monotonic()
        pc._boundaries.extend([
            pc.Boundary(stamp=now - 300.0, previous="/com/spotify/track/aaa",
                        current="/com/spotify/track/bbb",
                        position_ms=0.0, advanced_at=now - 294.15,
                        advanced_from_ms=0.0),
            pc.Boundary(stamp=now - 10.0, previous="/com/spotify/track/bbb",
                        current="/com/spotify/track/ccc",
                        position_ms=0.0, advanced_at=now - 9.8,
                        advanced_from_ms=0.0),
        ])
        rows = pc.state(now=now)["boundaries"]
        assert [r["to_track_id"] for r in rows] == ["ccc", "bbb"]
        assert rows[1]["stall_ms"] == pytest.approx(5850.0, abs=1.0)
        assert rows[1]["song_start_mono"] == pytest.approx(now - 294.15)
        assert rows[1]["age_ms"] == pytest.approx(300_000.0, abs=1.0)
    finally:
        pc.reset_for_tests()


# ── The SpotFX side: the skew the provenance gate reads ─────────────────────

def _block(*, enabled=True, boundaries=None):
    return {"enabled": enabled, "boundaries": list(boundaries or [])}


def _row(track="7vFKcXQ39f74XNrZmXADIT", *, song_start_mono=None, stall_ms=5850.0,
         age_ms=20_000.0, advanced_from_ms=0.0):
    return {"to_track_id": track, "from_track_id": "other",
            "position_ms": 0.0, "stall_ms": stall_ms,
            "advanced_from_ms": advanced_from_ms, "age_ms": age_ms,
            "song_start_mono": song_start_mono}


def test_a_start_stall_reads_as_a_negative_capture_clock_skew():
    """Dopamine's arithmetic. The capture clock's zero is the moment the Web
    API first reported progress 0; the song's audio began 5.85 s later, so the
    capture started BEFORE the song — the skew is -5850 ms, which is exactly
    the offset the whole-song check voted for and saved."""
    song_start = 10_005.85
    got = pb.check_from_state(
        _block(boundaries=[_row(song_start_mono=song_start)]),
        "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=10_000.0, now_mono=10_030.0)
    assert got is not None
    assert got.skew_ms == -5850 and got.stall_ms == 5850
    assert "player" in got.source


def test_a_capture_clock_that_agrees_reads_as_no_skew():
    got = pb.check_from_state(
        _block(boundaries=[_row(song_start_mono=500.12, stall_ms=120.0)]),
        "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=500.0, now_mono=560.0)
    assert got is not None and got.skew_ms == -120


@pytest.mark.parametrize("block,why", [
    (None, "SPECTRA unreachable"),
    ({}, "no player block"),
    (_block(enabled=False, boundaries=[_row(song_start_mono=1.0)]), "clock off"),
    (_block(boundaries=[]), "no boundary heard"),
    (_block(boundaries=[_row("someotherTrackId", song_start_mono=10_005.85)]),
     "a boundary into a different song"),
    (_block(boundaries=[_row(song_start_mono=None, stall_ms=None)]),
     "the song never started"),
])
def test_nothing_to_say_is_none_never_a_guess(block, why):
    assert pb.check_from_state(
        block, "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=10_000.0, now_mono=10_030.0) is None, why


def test_an_earlier_play_of_the_same_song_is_not_mistaken_for_this_one():
    """He replays songs inside one set, and 20 boundaries are kept. The
    nearest boundary wins, and one further away than a whole song is not
    this play at all."""
    rows = [_row(song_start_mono=10_005.85),          # this play
            _row(song_start_mono=9_400.0)]            # ten minutes ago
    got = pb.check_from_state(_block(boundaries=rows),
                              "spotify:track:7vFKcXQ39f74XNrZmXADIT",
                              song_start_mono=10_000.0, now_mono=10_030.0)
    assert got is not None and got.skew_ms == -5850
    far = pb.check_from_state(_block(boundaries=[rows[1]]),
                              "spotify:track:7vFKcXQ39f74XNrZmXADIT",
                              song_start_mono=10_000.0, now_mono=10_030.0)
    assert far is None


def test_an_older_spectra_without_the_absolute_stamp_still_answers():
    """The stamps were added for this consumer; the ages were already there.
    Falling back to age + our own clock is the same number, one round trip
    less precise, which at a seconds-scale skew changes nothing."""
    now = 10_030.0
    # boundary 30 s ago, stalled 5.85 s → the song started 24.15 s ago.
    got = pb.check_from_state(
        _block(boundaries=[_row(song_start_mono=None, age_ms=30_000.0,
                                stall_ms=5850.0)]),
        "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=now - 30.0, now_mono=now)
    assert got is not None and got.skew_ms == -5850


def test_a_bare_track_id_matches_as_well_as_a_uri():
    got = pb.check_from_state(_block(boundaries=[_row(song_start_mono=10_000.5)]),
                              "7vFKcXQ39f74XNrZmXADIT",
                              song_start_mono=10_000.0, now_mono=10_030.0)
    assert got is not None and got.skew_ms == -500


def test_describe_says_what_happened_or_that_nothing_did():
    assert "unvouched" in pb.describe(None)
    said = pb.describe(pb.CaptureClockCheck(skew_ms=-5850, stall_ms=5850))
    assert "-5850 ms" in said and "5850 ms at the flip" in said


# ── The HTTP half, against a local app (never the live :8010) ───────────────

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


def test_the_read_goes_to_spectras_own_timing_route(monkeypatch):
    """The real route path, served locally — never the live SPECTRA on
    :8010. One GET per finished play, and nothing else."""
    from spectra.api import timing
    app = FastAPI()
    app.include_router(timing.router, prefix="/spectra")

    async def scenario():
        port = _free_port()
        server, task = await _serve(app, port)
        monkeypatch.setattr(settings, "spectra_port", port)
        try:
            # The route is real, so the answer is the real (empty) player
            # state: nothing has been heard, so nothing is vouched for.
            assert await pb.capture_clock_check("spotify:track:x", 1.0) is None
            block = await pb._player_block()
            assert isinstance(block, dict) and "boundaries" in block
        finally:
            server.should_exit = True
            await task

    pc.reset_for_tests()
    asyncio.new_event_loop().run_until_complete(scenario())


def test_nothing_listening_is_not_an_error(monkeypatch):
    monkeypatch.setattr(settings, "spectra_port", _free_port())
    assert asyncio.run(pb.capture_clock_check("spotify:track:x", 1.0)) is None


def test_this_module_cannot_write_anything_anywhere(monkeypatch):
    """A read, and only a read: driving his player is an announced physical
    act done by hand, never by code. Proven behaviourally — a catch-all
    local app records every request's method and path, and the only one
    this module may ever cause is a single GET of SPECTRA's own
    speaker-clock route (never the live :8010)."""
    app = FastAPI()
    seen: list[tuple[str, str]] = []

    @app.api_route("/{full_path:path}",
                   methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def catch_all(full_path: str, request: Request):
        seen.append((request.method, request.url.path))
        return {"player": {"enabled": False, "boundaries": []}}

    async def scenario():
        port = _free_port()
        server, task = await _serve(app, port)
        monkeypatch.setattr(settings, "spectra_port", port)
        try:
            await pb.capture_clock_check("spotify:track:x", 1.0)
        finally:
            server.should_exit = True
            await task

    asyncio.new_event_loop().run_until_complete(scenario())
    assert seen == [("GET", "/spectra/api/timing/speaker-clock")]


def test_a_spectra_not_yet_restarted_still_answers_from_last_boundary():
    """Deploy order: SpotFX can ship this change before SPECTRA has been
    restarted with `boundaries`. The single `last_boundary` that SPECTRA
    already publishes answers whenever the boundary into this song is still
    the most recent one — and the two gates that need no clock hold
    regardless."""
    now = 10_030.0
    got = pb.check_from_state(
        {"enabled": True, "last_boundary": _row(song_start_mono=None,
                                                age_ms=30_000.0, stall_ms=5850.0)},
        "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=now - 30.0, now_mono=now)
    assert got is not None and got.skew_ms == -5850
    # And it is ignored once the real list is there (the list is the record).
    assert pb.check_from_state(
        {"enabled": True,
         "boundaries": [_row("otherTrackId", song_start_mono=1.0)],
         "last_boundary": _row(song_start_mono=now - 24.15)},
        "spotify:track:7vFKcXQ39f74XNrZmXADIT",
        song_start_mono=now - 30.0, now_mono=now) is None
