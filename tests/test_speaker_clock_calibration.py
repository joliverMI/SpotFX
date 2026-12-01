"""THE ONE-TIME CALIBRATION — the acceptance rules, the refusals, and the
guarantee the whole feature rests on.

THE GUARANTEE, asserted here as arithmetic rather than described: with the
calibration stored, the speaker clock IS today's clock at the moment it was
taken. The day his switch goes on the room does not move; what is gained is
the precision and the boundary.

Nothing here plays anything. The window is driven through the routine's own
`sleep`/`clock` seams, so a two-minute calibration takes no time at all.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from spectra import config as scfg
from spectra.services import known_buffer as kb
from spectra.services import player_clock as pc
from spectra.services import room_controls as rc
from spectra.services import speaker_clock as sc
from spectra.services import speaker_clock_calibration as cal


@pytest.fixture(autouse=True)
def _room(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    rc.save_room_controls(rc.RoomControlState(
        known_buffer_source_url="http://river",
        player_clock_enabled=True, av_sync_lead_ms=57))


class FakeBridge:
    def __init__(self, position=60_000, offset=-900, uri="spotify:track:AAA",
                 device="Serenity"):
        self.position = position
        self.offset = offset
        self.uri = uri
        self.device = device

    def track_uri(self):
        return self.uri

    def shape_offset_ms(self):
        return self.offset

    def device_name(self):
        return self.device

    def track_position_ms(self):
        return self.position


def _river(value=1000):
    kb.record({"effects_fire_later_by_ms": value,
               "t_ms": int(time.time() * 1000), "source": "measured",
               "epoch": 0, "floor_clamped": False, "governed": True,
               "floor_ms": 500})


def _snapcast():
    sc._snapcast = sc.parse_snapcast({"result": {"server": {
        "streams": [{"id": "Spotify", "uri": {"query": {"buffer": "1000"}}}],
        "groups": [{"clients": [{"config": {"name": "Effects Host",
                                            "latency": 150},
                                 "connected": True}]}]}}})


def _player(pos_ms, trackid="/com/spotify/track/AAA", device="Serenity",
            status="Playing"):
    now = time.monotonic()
    pc.ingest({"k": "hello", "bus": "x", "pid": 1, "device_name": device})
    pc.ingest({"k": "sink", "mono": now, "name": "spotify-out",
               "actual_us": 90_000.0, "configured_us": 200_000.0,
               "state": "RUNNING"}, arrived_at=now)
    pc.ingest({"k": "pos", "mono": now, "pos_ms": pos_ms, "status": status,
               "trackid": trackid, "len_ms": 300_000.0, "read_us": 500.0,
               "seq": 1, "boundary": False}, arrived_at=now)


def _sample(bias=120.0, total=2150.0, **over):
    body = {"eligible": True, "reason": "", "bias_ms": bias,
            "total_ms": total, "shape_offset_ms": -900,
            "sink_latency_ms": 90.0, "uri": "spotify:track:AAA",
            "player_position_ms": 60_120.0, "web_position_ms": 60_000.0}
    body.update(over)
    return body


# ── the acceptance rules, as pure arithmetic ────────────────────────────
def test_a_good_window_is_accepted_with_both_numbers():
    samples = [_sample(bias=120.0 + (i % 5), total=2150.0 + (i % 7))
               for i in range(240)]
    record = cal.evaluate(samples, seconds=120.0,
                          provenance={"av_sync_lead_ms": 57})
    assert record.ok is True
    assert record.reason == ""
    assert record.source_bias_ms == pytest.approx(122.0, abs=1.0)
    assert record.reference_path_delay_ms == pytest.approx(2153.0, abs=1.0)
    assert record.samples == 240
    assert record.av_sync_lead_ms == 57
    assert "Calibrated on 240 samples" in record.statement


def test_no_music_is_refused_and_names_the_gate():
    samples = [{"eligible": False, "reason": "not_playing"} for _ in range(10)]
    record = cal.evaluate(samples, seconds=120.0)
    assert record.ok is False
    assert record.reason == "no_music"
    assert "Play a song" in record.statement


def test_the_commonest_gate_is_the_one_named():
    samples = [{"eligible": False, "reason": sc.REASON_OFF_DEVICE}
               for _ in range(10)]
    record = cal.evaluate(samples, seconds=120.0)
    assert record.reason == sc.REASON_OFF_DEVICE


def test_too_short_is_refused():
    record = cal.evaluate([_sample()] * 200, seconds=5.0)
    assert (record.ok, record.reason) == (False, "too_short")


def test_not_enough_samples_is_refused():
    record = cal.evaluate([_sample()] * 10, seconds=120.0)
    assert (record.ok, record.reason) == (False, "not_enough_samples")


def test_an_unstable_bias_is_refused_and_stores_no_number():
    """If the two clocks' difference is not one number, there is nothing to
    store — and storing the mean anyway would apply a bias measured under
    conditions that no longer hold."""
    samples = [_sample(bias=120.0 + (0 if i % 2 else 2000.0))
               for i in range(200)]
    record = cal.evaluate(samples, seconds=120.0)
    assert (record.ok, record.reason) == (False, "bias_unstable")
    assert record.source_bias_ms is None
    assert record.source_bias_sd_ms is not None


def test_a_drain_mid_window_is_refused():
    """River's own measured peak-to-peak inside one song is 141 ms; an
    epoch change is up to 853 ms. A window containing one has no single
    reference to anchor on."""
    samples = [_sample(total=2150.0 if i < 100 else 2900.0)
               for i in range(200)]
    record = cal.evaluate(samples, seconds=120.0)
    assert (record.ok, record.reason) == (False, "delay_unstable")
    assert record.reference_path_delay_ms is None
    assert record.path_delay_spread_ms == pytest.approx(750.0)


# ── sampling through the real gates ─────────────────────────────────────
def test_sample_once_measures_the_bias_between_the_two_clocks():
    _snapcast()
    _river(1000)
    _player(60_120.0)
    out = cal.sample_once(FakeBridge(position=60_000))
    assert out["eligible"] is True
    assert out["bias_ms"] == pytest.approx(120.0, abs=5.0)
    assert out["total_ms"] == pytest.approx(2150.0)


def test_sample_once_refuses_the_same_gates_the_clock_refuses():
    _snapcast()
    _river(1000)
    _player(60_120.0, device="Serenity")
    assert cal.sample_once(FakeBridge(device="Kitchen"))["reason"] == \
        sc.REASON_OFF_DEVICE
    assert cal.sample_once(FakeBridge(uri="spotify:track:ZZZ"))["reason"] == \
        sc.REASON_TRACK_MISMATCH
    _player(60_120.0, status="Paused")
    assert cal.sample_once(FakeBridge())["reason"] == "not_playing"
    pc.reset_for_tests()
    assert cal.sample_once(FakeBridge())["reason"] == sc.REASON_NO_PLAYER


def test_sample_once_works_before_there_is_a_calibration():
    """`off` and `uncalibrated` are the apply switch and the stored
    calibration. Refusing on them would make the FIRST calibration
    impossible."""
    _snapcast()
    _river(1000)
    _player(60_120.0)
    assert sc.load_calibration() is None
    assert cal.sample_once(FakeBridge())["eligible"] is True


# ── the window, driven through its seams ────────────────────────────────
def test_run_stores_the_calibration_and_is_immediately_usable():
    _snapcast()
    _river(1000)
    bridge = FakeBridge(position=60_000)

    ticks = {"t": 0.0}

    def clock():
        return ticks["t"]

    async def sleep(seconds):
        ticks["t"] += seconds
        # The song advances, and the player's own clock reads a steady
        # 120 ms ahead of the Web API's — which is the bias being measured.
        bridge.position += 500
        _player(bridge.position + 120.0)

    _player(60_120.0)
    record = asyncio.run(cal.run(seconds=60.0, bridge_obj=bridge,
                                 sleep=sleep, clock=clock))
    assert record.ok is True, record.statement
    assert record.source_bias_ms == pytest.approx(120.0, abs=5.0)
    sc._calibration_loaded = False
    assert sc.load_calibration() is not None


def test_run_refuses_a_silent_room_and_stores_nothing_usable():
    _snapcast()
    _river(1000)
    ticks = {"t": 0.0}

    async def sleep(seconds):
        ticks["t"] += seconds

    record = asyncio.run(cal.run(seconds=60.0, bridge_obj=FakeBridge(),
                                 sleep=sleep, clock=lambda: ticks["t"]))
    assert record.ok is False
    sc._calibration_loaded = False
    assert sc.load_calibration() is None


# ── THE GUARANTEE ───────────────────────────────────────────────────────
def test_at_calibration_the_new_clock_is_the_old_clock():
    """The whole reason a calibration exists. `today` is what the show runs
    on now; `new` is what it runs on with the speaker clock applied. At the
    calibrated reference they are the SAME NUMBER."""
    rc.save_room_controls(rc.RoomControlState(
        known_buffer_source_url="http://river",
        player_clock_enabled=True, speaker_clock_apply=True,
        av_sync_lead_ms=57))
    _snapcast()
    _river(1000)
    bridge = FakeBridge(position=60_000, offset=-900)
    ticks = {"t": 0.0}

    async def sleep(seconds):
        ticks["t"] += seconds
        _player(bridge.position + 137.0)

    _player(60_137.0)
    record = asyncio.run(cal.run(seconds=60.0, bridge_obj=bridge,
                                 sleep=sleep, clock=lambda: ticks["t"]))
    assert record.ok is True, record.statement
    sc._calibration_loaded = False
    _player(60_137.0)
    today = bridge.track_position_ms() + bridge.shape_offset_ms()
    new = sc.compose(bridge).position_ms
    assert new == pytest.approx(today, abs=3.0)
