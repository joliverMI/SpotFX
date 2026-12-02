"""THE PLAYER'S TRANSITIONS, as SPECTRA publishes them
(spectra/services/player_wake.py).

What these tests hold down, in the order the module's own docstring claims
it:

  * The three edges are published, once each, at the instant the player
    moves — a play, a song change while playing, a settled pause.
  * The things that are deliberately NOT edges stay not-edges: a seek, a
    pause that did not hold, a pause/resume fidget, a track change under a
    paused player, a stale reader, a switched-off lane.
  * `observe()` is idempotent between samples, which is what lets several
    waiters drive it without multiplying edges.
  * The long-polled wait returns the instant the counter moves, answers
    with the current block on a timeout, and cannot be held past its cap.
"""
from __future__ import annotations

import asyncio

import pytest

from spectra import config as scfg
from spectra.services import player_clock as pc
from spectra.services import player_wake as pw
from spectra.services import room_controls as rc


@pytest.fixture(autouse=True)
def _room(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=True))


def _pos(pos_ms, *, mono, status="Playing", trackid="/com/spotify/track/AAA",
         len_ms=200000.0, **over):
    body = {"k": "pos", "mono": mono, "pos_ms": pos_ms, "status": status,
            "trackid": trackid, "len_ms": len_ms, "read_us": 500.0, "seq": 1,
            "boundary": False}
    body.update(over)
    return body


def _feed(pos_ms, *, at, **over):
    """One sample, ingested and then observed at the same instant — the
    shape the real lane runs in (a waiter observes between samples)."""
    pc.ingest(_pos(pos_ms, mono=at, **over), arrived_at=at)
    return pw.observe(at)


# ── the three edges ─────────────────────────────────────────────────────
def test_the_first_sample_is_a_baseline_and_not_an_edge():
    """Nothing has been heard before it, so there is nothing it could be a
    transition FROM. A first sample that published an edge would wake the
    other process on every SPECTRA restart."""
    assert _feed(10_000.0, at=100.0) is None
    assert pw.seq() == 0


def test_a_resume_publishes_one_play_edge():
    _feed(10_000.0, at=100.0, status="Paused")
    assert _feed(10_000.0, at=100.05) == pw.KIND_PLAY
    assert pw.seq() == 1
    # The same sample observed again is not a second edge.
    assert pw.observe(100.10) is None
    assert pw.seq() == 1


def test_a_song_change_while_playing_publishes_one_track_edge():
    _feed(199_000.0, at=100.0, trackid="/com/spotify/track/OLD")
    assert _feed(0.0, at=100.05, trackid="/com/spotify/track/NEW") == pw.KIND_TRACK
    assert pw.seq() == 1
    assert _feed(50.0, at=100.10, trackid="/com/spotify/track/NEW") is None
    assert pw.seq() == 1


def test_a_pause_is_published_only_once_it_has_held():
    _feed(10_000.0, at=100.0)
    # The moment it goes Paused: nothing yet — his player blips Paused
    # around a track change, and a blip is not a hand-back.
    assert _feed(10_000.0, at=100.05, status="Paused") is None
    assert pw.seq() == 0
    # Still inside the settle window, which is measured from the FIRST
    # Paused sample (100.05) and not from the last Playing one.
    assert _feed(10_000.0, at=100.05 + pw.PAUSE_SETTLE_S - 0.01,
                 status="Paused") is None
    assert pw.seq() == 0
    # Past it.
    assert _feed(10_000.0, at=100.05 + pw.PAUSE_SETTLE_S + 0.01,
                 status="Paused") == pw.KIND_PAUSE
    assert pw.seq() == 1


def test_a_pause_that_did_not_hold_publishes_nothing_at_all():
    """THE FIDGET. A Paused blip followed by Playing inside the settle
    window is the player, or his hand, changing nothing — so the counter
    must not move in EITHER direction, not even to say "play"."""
    _feed(10_000.0, at=100.0)
    _feed(10_000.0, at=100.05, status="Paused")
    _feed(10_000.0, at=100.10, status="Paused")
    assert _feed(10_000.0, at=100.15) is None
    assert pw.seq() == 0


def test_rapid_toggling_settles_to_one_edge_at_most():
    """Twenty pause/resume flips inside one settle window: the counter
    moves at most once, whatever order they arrive in."""
    _feed(10_000.0, at=100.0)
    t = 100.0
    for i in range(20):
        t += 0.02
        _feed(10_000.0, at=t, status=("Paused" if i % 2 else "Playing"))
    assert pw.seq() <= 1


# ── what is deliberately not an edge ────────────────────────────────────
def test_a_seek_is_not_an_edge():
    """Nothing in this module reads Position, which is what makes this
    true by construction — scrub 90 s backwards and forwards and the
    counter never moves."""
    _feed(10_000.0, at=100.0)
    assert _feed(100_000.0, at=100.05) is None
    assert _feed(2_000.0, at=100.10) is None
    assert pw.seq() == 0


def test_a_track_change_under_a_paused_player_is_not_an_edge():
    """No music starts, so there is nothing for the show to be late for —
    and a paused scrub through a playlist would otherwise publish an edge
    per song."""
    _feed(10_000.0, at=100.0, status="Paused")
    assert _feed(0.0, at=100.05, status="Paused",
                 trackid="/com/spotify/track/NEW") is None
    assert pw.seq() == 0


def test_the_resume_after_a_paused_skip_is_a_play_and_not_also_a_track():
    """Having kept up with the track id while paused, the resume publishes
    exactly one edge."""
    _feed(10_000.0, at=100.0, status="Paused")
    _feed(0.0, at=100.05, status="Paused", trackid="/com/spotify/track/NEW")
    assert _feed(100.0, at=100.10, trackid="/com/spotify/track/NEW") == pw.KIND_PLAY
    assert pw.seq() == 1


def test_a_stale_reader_is_not_a_pause():
    """A reader that has gone quiet published nothing, because we did not
    hear — not because he stopped the music."""
    _feed(10_000.0, at=100.0)
    # Far past MAX_EXTRAPOLATION_S with no new sample: the ladder is stale.
    assert pc.ladder_state(100.0 + pc.MAX_EXTRAPOLATION_S + 1.0) == pc.STATE_STALE
    assert pw.observe(100.0 + pc.MAX_EXTRAPOLATION_S + 1.0) is None
    assert pw.seq() == 0


def test_a_gap_in_the_reader_publishes_one_edge_for_what_changed():
    """The honest, bounded consequence of having no background ticker: the
    first observation after a gap compares against the state we held and
    publishes at most ONE edge, rather than pretending the gap did not
    happen or replaying it."""
    _feed(10_000.0, at=100.0, status="Paused")
    # Nothing observes for a minute; the reader keeps running and the next
    # sample we see says Playing.
    assert _feed(42_000.0, at=160.0) == pw.KIND_PLAY
    assert pw.seq() == 1


def test_the_lane_off_publishes_nothing_and_re_baselines_when_switched_on():
    """`player_clock_enabled` is the one switch. Off, there is no baseline
    at all — so switching it on learns where the player is instead of
    comparing against a state from before and firing a spurious edge."""
    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=False))
    _feed(10_000.0, at=100.0)
    assert _feed(10_000.0, at=100.05, status="Paused") is None
    assert pw.seq() == 0
    block = pw.state(100.05)
    assert block["enabled"] is False
    assert block["state"] == pc.STATE_DISABLED

    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=True))
    # The first observation after the switch is the new baseline, even
    # though the player is Paused and was Playing before it went off.
    assert _feed(10_000.0, at=100.10, status="Paused") is None
    assert pw.seq() == 0
    assert _feed(10_000.0, at=100.15) == pw.KIND_PLAY


# ── the block ───────────────────────────────────────────────────────────
def test_the_block_names_the_edge_its_age_and_the_player():
    pc.ingest({"k": "hello", "bus": "unix:x", "pid": 7,
               "device_name": "Serenity"}, arrived_at=99.0)
    _feed(10_000.0, at=100.0, status="Paused")
    _feed(10_000.0, at=100.05)
    block = pw.state(100.30)
    assert block["seq"] == 1
    assert block["kind"] == pw.KIND_PLAY
    assert block["age_ms"] == pytest.approx(250.0, abs=1.0)
    assert block["enabled"] is True
    assert block["state"] == pc.STATE_FRESH
    assert block["is_playing"] is True
    assert block["track_id"] == "AAA"
    assert block["player_device_name"] == "Serenity"
    assert block["pause_settle_ms"] == pytest.approx(500.0)


def test_the_block_with_nothing_heard_says_so_rather_than_guessing():
    block = pw.state(100.0)
    assert block["seq"] == 0
    assert block["kind"] == ""
    assert block["age_ms"] is None
    assert block["state"] == pc.STATE_DOWN
    assert block["is_playing"] is None
    assert block["track_id"] is None


# ── the long-polled wait ────────────────────────────────────────────────
def _virtual():
    """A clock and a sleep that advance only when the code under test
    sleeps, so these tests take no wall-clock time at all."""
    now = {"t": 1000.0}

    async def sleep(seconds):
        now["t"] += max(0.0, float(seconds))
        # Yields for real, so another task can act between the waiter's
        # ticks — a fake sleep that never yields would spin the waiter
        # through its whole budget before anything else ran.
        await asyncio.sleep(0)

    return now, sleep, (lambda: now["t"])


def test_the_wait_returns_the_instant_the_counter_moves():
    now, sleep, clock = _virtual()
    pc.ingest(_pos(10_000.0, mono=now["t"], status="Paused"), arrived_at=now["t"])
    pw.observe(now["t"])                       # the baseline

    async def drive():
        task = asyncio.ensure_future(
            pw.wait_for_transition(pw.seq(), 20.0, sleep=sleep, clock=clock))
        # Let the waiter tick a few times, then hand it a resume.
        for _ in range(3):
            await asyncio.sleep(0)
        pc.ingest(_pos(10_000.0, mono=now["t"], status="Playing"),
                  arrived_at=now["t"])
        return await task

    block = asyncio.run(drive())
    assert block["kind"] == pw.KIND_PLAY
    assert block["seq"] == 1
    # It did NOT sit out the 20 s budget.
    assert now["t"] - 1000.0 < 1.0


def test_a_timeout_answers_with_the_current_block_rather_than_an_error():
    now, sleep, clock = _virtual()
    pc.ingest(_pos(10_000.0, mono=now["t"]), arrived_at=now["t"])
    block = asyncio.run(pw.wait_for_transition(pw.seq(), 5.0,
                                               sleep=sleep, clock=clock))
    assert block["seq"] == 0
    assert block["kind"] == ""
    assert now["t"] - 1000.0 == pytest.approx(5.0, abs=pw.TICK_S + 1e-6)


def test_a_since_the_counter_never_reached_answers_at_once():
    """A SPECTRA that restarted under a long-lived reader: the counter is
    behind what the caller last saw. Answering immediately is what lets
    the caller resync, and its own age gate is what stops that answer
    being mistaken for a fresh edge."""
    now, sleep, clock = _virtual()
    pc.ingest(_pos(10_000.0, mono=now["t"]), arrived_at=now["t"])
    block = asyncio.run(pw.wait_for_transition(9999, 20.0,
                                               sleep=sleep, clock=clock))
    assert block["seq"] == 0
    assert now["t"] - 1000.0 == pytest.approx(0.0)


def test_the_wait_cannot_be_held_past_its_cap():
    now, sleep, clock = _virtual()
    asyncio.run(pw.wait_for_transition(pw.seq(), 3600.0,
                                       sleep=sleep, clock=clock))
    assert now["t"] - 1000.0 <= pw.MAX_WAIT_S + pw.TICK_S


def test_two_waiters_do_not_multiply_one_edge():
    """`observe()` is idempotent between samples, so a second waiter cannot
    turn one resume into two transitions."""
    now, sleep, clock = _virtual()
    pc.ingest(_pos(10_000.0, mono=now["t"], status="Paused"), arrived_at=now["t"])
    pw.observe(now["t"])

    async def drive():
        a = asyncio.ensure_future(
            pw.wait_for_transition(pw.seq(), 20.0, sleep=sleep, clock=clock))
        b = asyncio.ensure_future(
            pw.wait_for_transition(pw.seq(), 20.0, sleep=sleep, clock=clock))
        for _ in range(3):
            await asyncio.sleep(0)
        pc.ingest(_pos(10_000.0, mono=now["t"]), arrived_at=now["t"])
        return await a, await b

    first, second = asyncio.run(drive())
    assert first["seq"] == second["seq"] == 1
    assert pw.seq() == 1
