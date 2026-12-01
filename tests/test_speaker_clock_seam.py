"""THE SEAM — which clock the show runs on, and the one place that is
decided (`spectra/services/engine.py::_compose_show_clock`).

THE TWO THINGS THIS FILE EXISTS TO PIN:

  1. River's published buffer is INSIDE the speaker clock's own delta, so
     `known_buffer.compensation_ms()` must NOT also be passed to
     `av_sync_lead.show_clock_ms` on that branch. Doing both would
     subtract the same drift twice — the exact double correction ruled
     against on 2026-09-17, in the other direction.
  2. Every refusal falls back to TODAY'S EXACT LINE, byte-identical to
     before this feature existed. That is the whole degradation story:
     this can only add precision, and losing it costs the precision and
     nothing else.
"""
from __future__ import annotations

import time

import pytest

from spectra import config as scfg
from spectra.services import av_sync_lead
from spectra.services import engine
from spectra.services import known_buffer as kb
from spectra.services import player_clock as pc
from spectra.services import room_controls as rc
from spectra.services import speaker_clock as sc
from spectra.services.speaker_clock import Calibration


@pytest.fixture(autouse=True)
def _room(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    rc.save_room_controls(rc.RoomControlState(
        known_buffer_source_url="http://river",
        player_clock_enabled=True, speaker_clock_apply=True,
        av_sync_lead_ms=57))


@pytest.fixture
def calls(monkeypatch):
    """Record every call to the ONE application point, so what is passed
    for the buffer term is visible rather than inferred."""
    seen: list[tuple] = []
    original = av_sync_lead.show_clock_ms

    def spy(position, lead, known_buffer_ms=0):
        seen.append((position, lead, known_buffer_ms))
        return original(position, lead, known_buffer_ms)

    monkeypatch.setattr(engine.av_sync_lead, "show_clock_ms", spy)
    return seen


def _river(value=1000, **over):
    body = {"effects_fire_later_by_ms": value, "t_ms": int(time.time() * 1000),
            "source": "measured", "epoch": 0, "floor_clamped": False,
            "governed": True, "floor_ms": 500}
    body.update(over)
    return kb.record(body)


def _snapcast():
    sc._snapcast = sc.parse_snapcast({"result": {"server": {
        "streams": [{"id": "Spotify", "uri": {"query": {"buffer": "1000"}}}],
        "groups": [{"clients": [{"config": {"name": "Effects Host",
                                            "latency": 150},
                                 "connected": True}]}]}}})


def _player(pos_ms, trackid="/com/spotify/track/AAA", device="Serenity"):
    now = time.monotonic()
    pc.ingest({"k": "hello", "bus": "x", "pid": 1, "device_name": device})
    pc.ingest({"k": "pos", "mono": now, "pos_ms": pos_ms, "status": "Playing",
               "trackid": trackid, "len_ms": 300_000.0, "read_us": 500.0,
               "seq": 1, "boundary": False}, arrived_at=now)


def _bridge(monkeypatch, *, position=60_000, offset=-900,
            uri="spotify:track:AAA", device="Serenity"):
    monkeypatch.setattr(engine.bridge, "effective_position_ms",
                        lambda: None if position is None else position + (offset or 0))
    monkeypatch.setattr(engine.bridge, "track_position_ms", lambda: position)
    monkeypatch.setattr(engine.bridge, "shape_offset_ms", lambda: offset)
    monkeypatch.setattr(engine.bridge, "track_uri", lambda: uri)
    monkeypatch.setattr(engine.bridge, "device_name", lambda: device)


def _calibrate(bias=120.0, reference=2150.0):
    sc.save_calibration(Calibration(
        ok=True, at_ms=1, at_iso="now", source_bias_ms=bias,
        source_bias_sd_ms=2.0, reference_path_delay_ms=reference,
        samples=240, seconds=120.0))


# ── the speaker branch ──────────────────────────────────────────────────
def test_speaker_branch_passes_zero_for_the_buffer_term(monkeypatch, calls):
    """River's number is already inside the delta. Passing it again would
    subtract the same drift twice."""
    _snapcast()
    _river(1200)                      # 200 ms further behind than the reference
    _player(60_120.0)
    _calibrate(bias=120.0, reference=2150.0)
    # No lock on this song, so the reference is the stored calibration and
    # the 200 ms drift is a real, visible delta rather than one the lock
    # has already absorbed.
    _bridge(monkeypatch, offset=None)
    effective, show, source = engine._compose_show_clock()
    assert source == "speaker"
    assert calls == [(59_800, 57, 0)], "the buffer term must be 0 on this branch"
    assert show == 59_800 + 57
    # effective stays the BRIDGE's number in both branches, so the shift
    # readout and the WS clock push keep meaning what they meant.
    assert effective == 60_000


def test_the_shift_readout_and_the_status_name_the_source(monkeypatch):
    _snapcast()
    _river(1000)
    _player(60_120.0)
    _calibrate()
    _bridge(monkeypatch)
    import asyncio

    async def one_tick():
        from spectra.services import trigger_engine
        monkeypatch.setattr(trigger_engine.trigger_engine, "tick",
                            _async_noop)
        await _run_one_tick(monkeypatch)

    asyncio.run(one_tick())
    assert engine.show_clock_source() == "speaker"


async def _async_noop(*args, **kwargs):
    return None


async def _run_one_tick(monkeypatch):
    """Drive `_run_trigger_engine` for exactly one lap."""
    import asyncio
    task = asyncio.ensure_future(engine._run_trigger_engine())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# ── every refusal is today's line ───────────────────────────────────────
@pytest.mark.parametrize("make,expected_source", [
    ("off", "bridge"),
    ("uncalibrated", "bridge"),
    ("no_player", "bridge"),
    ("off_device", "bridge"),
    ("track_mismatch", "bridge"),
    ("no_terms", "bridge"),
])
def test_every_refusal_falls_back_to_todays_exact_line(monkeypatch, calls,
                                                        make, expected_source):
    _snapcast()
    _river(1200)
    _player(60_120.0)
    _calibrate()
    _bridge(monkeypatch)
    if make == "off":
        rc.save_room_controls(rc.RoomControlState(
            known_buffer_source_url="http://river",
            player_clock_enabled=True, av_sync_lead_ms=57))
    elif make == "uncalibrated":
        sc.STORE_FILE.unlink(missing_ok=True)
        sc._calibration = None
        sc._calibration_loaded = False
    elif make == "no_player":
        pc.reset_for_tests()
    elif make == "off_device":
        _bridge(monkeypatch, device="Kitchen")
    elif make == "track_mismatch":
        _bridge(monkeypatch, uri="spotify:track:ZZZ")
    elif make == "no_terms":
        sc._snapcast = None
    effective, show, source = engine._compose_show_clock()
    assert source == expected_source
    expected_buffer = kb.compensation_ms()
    assert calls == [(60_000 - 900, 57, expected_buffer)]
    assert show == 60_000 - 900 + 57 - expected_buffer


def test_no_track_is_still_no_clock(monkeypatch, calls):
    _bridge(monkeypatch, position=None)
    monkeypatch.setattr(engine.bridge, "effective_position_ms", lambda: None)
    pc.reset_for_tests()
    effective, show, source = engine._compose_show_clock()
    assert (effective, show, source) == (None, None, "none")
    assert calls == []


def test_current_show_clock_is_the_same_reader(monkeypatch):
    """`current_show_clock_ms` must be a second READER of the one
    composition, never a second computation of it."""
    _snapcast()
    _river(1200)
    _player(60_120.0)
    _calibrate()
    _bridge(monkeypatch)
    # Within a couple of milliseconds, not exactly equal: both read the
    # player's position against the real monotonic clock, which advances
    # between the two calls. What matters is that there is ONE composition
    # and both go through it — a second computation would differ by the
    # whole delta, not by a tick.
    assert engine.current_show_clock_ms() == pytest.approx(
        engine._compose_show_clock()[1], abs=5)


def test_engine_status_carries_the_terms(monkeypatch):
    _snapcast()
    _river(1000)
    _player(60_120.0)
    _calibrate()
    _bridge(monkeypatch)
    body = engine.status()
    assert "speaker_clock" in body
    assert body["speaker_clock"]["terms"]["snapserver_buffer_ms"] == 1000.0
    assert body["speaker_clock"]["terms"]["sink_applied"] is False
    assert "show_clock_source" in body
