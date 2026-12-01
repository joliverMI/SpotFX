"""THE SPEAKER CLOCK — the composition, the gate, the reference and the
sign law (the Admiral's plan, 2026-12-01, item 3).

READ `docs/SPECTRA_TIMING_CONVENTIONS.md` AND
`spectra/services/speaker_clock.py`'s docstring BEFORE CHANGING A SIGN
HERE. Two families with opposite conventions for "earlier" meet in that
file, and these tests are what stands between a swapped sign and his room.

The arithmetic assertions are deliberately worked BOTH DIRECTIONS with the
numbers spelled out, the `test_av_sync_lead_landing` precedent: a test that
only checks "it changed" cannot catch an inverted term.
"""
from __future__ import annotations

import time

import pytest

from spectra import config as scfg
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
        player_clock_enabled=True,
        speaker_clock_apply=True,
    ))


class FakeBridge:
    """The seam `compose()` takes. Only the three feeds it reads."""

    def __init__(self, uri="spotify:track:AAA", offset=-900,
                 device="Serenity"):
        self._uri = uri
        self._offset = offset
        self._device = device
        self.position = 60_000

    def track_uri(self):
        return self._uri

    def shape_offset_ms(self):
        return self._offset

    def device_name(self):
        return self._device

    def track_position_ms(self):
        return self.position


SNAPCAST_BODY = {"result": {"server": {
    "streams": [{"id": "Spotify", "status": "playing",
                 "uri": {"query": {"buffer": "1000", "codec": "flac"}}}],
    "groups": [{"clients": [
        {"config": {"name": "Kitchen", "latency": 40}, "connected": True},
        {"config": {"name": "Effects Host", "latency": 150}, "connected": True},
    ]}],
}}}


def _river(value=1000, **over):
    body = {"effects_fire_later_by_ms": value, "t_ms": int(time.time() * 1000),
            "source": "measured", "epoch": 0, "floor_clamped": False,
            "governed": True, "floor_ms": 500}
    body.update(over)
    return kb.record(body)


def _player(pos_ms=60_000.0, *, now=None, trackid="/com/spotify/track/AAA",
            device="Serenity", sink_us=88085.0):
    moment = time.monotonic() if now is None else now
    pc.ingest({"k": "hello", "bus": "unix:path=/tmp/x", "pid": 47,
               "device_name": device})
    pc.ingest({"k": "sink", "mono": moment, "name": "spotify-out",
               "actual_us": sink_us, "configured_us": 200000.0,
               "state": "RUNNING"}, arrived_at=moment)
    pc.ingest({"k": "pos", "mono": moment, "pos_ms": pos_ms,
               "status": "Playing", "trackid": trackid, "len_ms": 200_000.0,
               "read_us": 500.0, "seq": 1, "boundary": False},
              arrived_at=moment)
    return moment


def _snapcast(now=None, body=None):
    sc._snapcast = sc.parse_snapcast(body or SNAPCAST_BODY, now)
    return sc._snapcast


def _calibrated(bias=120.0, reference=2150.0, tmp_path=None):
    record = Calibration(ok=True, at_ms=1, at_iso="now", source_bias_ms=bias,
                         source_bias_sd_ms=3.0,
                         reference_path_delay_ms=reference, samples=240,
                         seconds=120.0)
    sc.save_calibration(record)
    return record


# ── the snapcast terms, read and never assumed ──────────────────────────
def test_parse_snapcast_reads_both_terms():
    terms = sc.parse_snapcast(SNAPCAST_BODY, now=10.0)
    assert terms.stream_buffer_ms == 1000.0
    assert terms.effects_host_latency_ms == 150.0
    assert terms.effects_host_connected is True
    assert terms.stream_status == "playing"


def test_parse_snapcast_absent_terms_stay_absent():
    """A field that is not there is never filled in from the documented
    constant — a guess that looks like a measurement is the thing this
    whole feature exists to remove."""
    terms = sc.parse_snapcast({"result": {"server": {}}})
    assert terms.stream_buffer_ms is None
    assert terms.effects_host_latency_ms is None
    assert sc.DOCUMENTED_SNAPSERVER_BUFFER_MS == 1000
    assert sc.DOCUMENTED_EFFECTS_HOST_LATENCY_MS == 150


# ── the composition ─────────────────────────────────────────────────────
def test_path_delay_sums_the_applied_terms_only():
    """river + snapserver + effects host. The player's own sink latency is
    READ and REPORTED but deliberately NOT summed — measured on his box
    it is a ~200 ms sawtooth his player's Position already accounts for
    (correlation -0.021), so adding it would inject that sawtooth into the
    show clock as pure error."""
    now = _player(sink_us=88085.0)
    _snapcast(now)
    _river(1000)
    terms = sc.path_delay_terms(now)
    assert terms.total_ms == pytest.approx(1000 + 1000 + 150)
    assert terms.sink_latency_ms == pytest.approx(88.085)
    assert terms.missing == []
    assert sc.path_delay_ms(now) == pytest.approx(2150.0)


def test_the_sink_sawtooth_never_moves_the_total():
    now = _player(sink_us=2_000.0)
    _snapcast(now)
    _river(1000)
    low = sc.path_delay_ms(now)
    pc.ingest({"k": "sink", "mono": now, "name": "spotify-out",
               "actual_us": 199_000.0, "configured_us": 200000.0,
               "state": "RUNNING"}, arrived_at=now)
    assert sc.path_delay_ms(now) == pytest.approx(low)


def test_a_missing_term_makes_the_total_unknown_not_a_guess():
    now = _player()
    _river(1000)
    assert sc.path_delay_ms(now) is None
    assert "snapcast" in sc.path_delay_terms(now).missing
    _snapcast(now)
    sc._snapcast.stamp = now - sc.SNAPCAST_STALE_S - 1
    assert sc.path_delay_ms(now) is None


def test_a_floor_clamped_river_reading_is_not_a_term():
    """River's bounding half not speaking means the published number is the
    contractual FLOOR, not a delay. The total goes unknown rather than
    letting a floor masquerade as a measurement."""
    now = _player()
    _snapcast(now)
    _river(500, floor_clamped=True, governed=False)
    terms = sc.path_delay_terms(now)
    assert terms.total_ms is None
    assert "river_floor_clamped" in terms.missing


# ── the gate ────────────────────────────────────────────────────────────
def test_off_by_default_changes_nothing():
    rc.save_room_controls(rc.RoomControlState(
        known_buffer_source_url="http://river", player_clock_enabled=True))
    now = _player()
    _snapcast(now)
    _river(1000)
    _calibrated()
    composed = sc.compose(FakeBridge(), now)
    assert composed.position_ms is None
    assert composed.reason == sc.REASON_OFF


def test_uncalibrated_is_refused_with_its_own_reason():
    now = _player()
    _snapcast(now)
    _river(1000)
    composed = sc.compose(FakeBridge(), now)
    assert composed.position_ms is None
    assert composed.reason == sc.REASON_UNCALIBRATED
    assert "never been calibrated" in sc.state(FakeBridge(), now)["sentence"]


def test_a_cast_elsewhere_is_not_believed():
    now = _player(device="Serenity")
    _snapcast(now)
    _river(1000)
    _calibrated()
    composed = sc.compose(FakeBridge(device="Kitchen"), now)
    assert composed.position_ms is None
    assert composed.reason == sc.REASON_OFF_DEVICE


def test_an_unknown_device_on_either_side_shuts_the_gate():
    now = _player(device="")
    _snapcast(now)
    _river(1000)
    _calibrated()
    assert sc.compose(FakeBridge(), now).reason == sc.REASON_OFF_DEVICE
    now = _player(device="Serenity")
    assert sc.compose(FakeBridge(device=None), now).reason == sc.REASON_OFF_DEVICE


def test_across_a_boundary_the_gate_shuts_on_purpose():
    """The player moves first on a blended transition (measured 1.6-2.9 s
    ahead of the Web API on his own playlist). For those few hundred
    milliseconds the new song's position must not be read against the old
    song's marks."""
    now = _player(trackid="/com/spotify/track/NEW")
    _snapcast(now)
    _river(1000)
    _calibrated()
    composed = sc.compose(FakeBridge(uri="spotify:track:AAA"), now)
    assert composed.position_ms is None
    assert composed.reason == sc.REASON_TRACK_MISMATCH
    assert composed.track_id == "NEW"
    assert composed.bridge_track_id == "AAA"


def test_a_stale_player_falls_back():
    now = _player()
    _snapcast(now)
    _river(1000)
    _calibrated()
    late = now + pc.MAX_EXTRAPOLATION_S + 0.5
    sc._snapcast.stamp = late
    assert sc.compose(FakeBridge(), late).reason == sc.REASON_NO_PLAYER


def test_unknown_terms_apply_nothing():
    now = _player()
    _calibrated()
    _river(1000)
    assert sc.compose(FakeBridge(), now).reason == sc.REASON_NO_TERMS


# ── the arithmetic, both directions, numbers spelled out ────────────────
def test_at_the_reference_the_clock_is_exactly_todays_clock():
    """THE GUARANTEE. With `source_bias` = the measured difference between
    the two clocks and the delay sitting at its reference, the speaker
    clock IS `web_position + shape_offset` — the day his switch goes on the
    room does not move."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    bridge = FakeBridge(offset=-900)
    bridge.position = 60_000
    composed = sc.compose(bridge, now)
    assert composed.delta_ms == 0
    assert composed.position_ms == pytest.approx(60_000 - 900)


def test_sound_further_behind_fires_the_lights_later():
    """POSITIVE delta = the sound is further behind than at the reference,
    so the lights must fire LATER, so the clock must read LESS far along.
    River at 1 100 against a 2 150 reference is +100.

    Worked on the NO-LOCK path, where the reference is the stored
    calibration — the one place a delta can be read against a number that
    was written down rather than one established in this same tick."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1100)
    _calibrated(bias=120.0, reference=2150.0)
    composed = sc.compose(FakeBridge(offset=None), now)
    assert composed.terms.total_ms == pytest.approx(2250.0)
    assert composed.reference_kind == "calibration"
    assert composed.delta_ms == 100
    assert composed.position_ms == pytest.approx(60_000 - 100)


def test_sound_less_behind_fires_the_lights_earlier():
    """NEGATIVE delta, the other direction: a drain means the sound is
    LESS behind, so the lights fire EARLIER and the clock reads FURTHER
    along."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(850)
    _calibrated(bias=120.0, reference=2150.0)
    composed = sc.compose(FakeBridge(offset=None), now)
    assert composed.delta_ms == -150
    assert composed.position_ms == pytest.approx(60_000 + 150)


def test_on_a_locked_song_the_delta_is_drift_the_lock_has_not_chased():
    """The same sign law on the LOCK path. The reference is the delay as it
    stood when the lock last spoke, so a drift AFTER that is applied at
    once instead of waiting for the lock's own chase (at most 2 recoveries
    per play) — which is the follow-up `known_buffer.py` named and left
    undone."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    bridge = FakeBridge(offset=-900)
    assert sc.compose(bridge, now).delta_ms == 0
    _river(1100)
    later = sc.compose(bridge, now)
    assert later.reference_kind == "lock"
    assert later.delta_ms == 100
    assert later.position_ms == pytest.approx(60_000 - 900 - 100)
    _river(850)
    earlier = sc.compose(bridge, now)
    assert earlier.delta_ms == -150
    assert earlier.position_ms == pytest.approx(60_000 - 900 + 150)


def test_the_lock_is_added_not_subtracted():
    """LEAD family, exactly as `bridge.effective_position_ms()` already
    applies it: a positive `shape_offset_ms` makes the song read further
    along."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    plus = sc.compose(FakeBridge(offset=+400), now).position_ms
    minus = sc.compose(FakeBridge(offset=-400), now).position_ms
    assert plus - minus == pytest.approx(800)


def test_the_delta_is_bounded_and_says_so():
    """A delta past the bound means a term went wrong, not that his show
    should move by a second. Holding at the bound and SAYING SO is the
    better answer."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=10_000.0)
    composed = sc.compose(FakeBridge(offset=None), now)
    assert composed.delta_bounded is True
    assert composed.delta_ms == -sc.DELTA_BOUND_MS


# ── the two references ──────────────────────────────────────────────────
def test_a_lock_change_re_bases_the_reference():
    """THE DOUBLE-CORRECTION ANSWER (the objection ratified 2026-09-17).
    The lock taps speaker time, so when its value changes it has just
    absorbed the drift up to that instant and the delta must start again
    from there."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    bridge = FakeBridge(offset=-900)
    assert sc.compose(bridge, now).delta_ms == 0
    _river(1200)                     # the sound drifts 200 ms further behind
    assert sc.compose(bridge, now).delta_ms == 200
    bridge._offset = -1100           # the lock chases it
    composed = sc.compose(bridge, now)
    assert composed.delta_ms == 0, "the lock just spoke; the delta restarts"
    assert composed.reference_kind == "lock"


def test_without_a_lock_the_calibration_is_the_reference():
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1250)
    _calibrated(bias=120.0, reference=2150.0)
    composed = sc.compose(FakeBridge(offset=None), now)
    assert composed.reference_kind == "calibration"
    assert composed.delta_ms == 250
    assert composed.position_ms == pytest.approx(60_000 - 250)


def test_a_new_song_re_bases_too():
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    first = FakeBridge(uri="spotify:track:AAA", offset=-900)
    assert sc.compose(first, now).delta_ms == 0
    _river(1300)
    assert sc.compose(first, now).delta_ms == 300
    now = _player(pos_ms=1_120.0, trackid="/com/spotify/track/BBB")
    _snapcast(now)
    second = FakeBridge(uri="spotify:track:BBB", offset=-900)
    assert sc.compose(second, now).delta_ms == 0


# ── the confirmation record ─────────────────────────────────────────────
def test_confirm_reports_what_the_audio_match_still_sees():
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _calibrated()
    bridge = FakeBridge(uri="spotify:track:AAA", offset=-900)
    # Two plays of one song whose lock moved by exactly the delay's move:
    # the lock's own spread is 200 ms and nothing is left once the measured
    # delay is accounted for.
    _river(1000)
    sc.compose(bridge, now)
    bridge._offset = -1100
    _river(1200)
    sc.compose(bridge, now)
    body = sc.confirm()
    assert body["observations"] == 2
    assert body["lock_spread_ms"] == 200.0
    assert body["explained_spread_ms"] == 0.0
    assert body["same_song_lock_spread_ms"] == 200.0
    assert body["same_song_explained_spread_ms"] == 0.0


def test_confirm_refuses_a_spread_it_cannot_stand_behind():
    assert sc.confirm()["lock_spread_ms"] is None


# ── the store ───────────────────────────────────────────────────────────
def test_a_refused_calibration_never_replaces_the_applied_one():
    good = _calibrated(bias=120.0, reference=2150.0)
    sc._calibration_loaded = False
    bad = Calibration(ok=False, reason="bias_unstable", at_ms=2, at_iso="later")
    sc.save_calibration(bad)
    sc._calibration_loaded = False
    loaded = sc.load_calibration()
    assert loaded is not None and loaded.source_bias_ms == good.source_bias_ms
    import json
    body = json.loads(open(str(sc.STORE_FILE)).read())
    assert body["last_refusal"]["reason"] == "bias_unstable"


def test_a_half_known_stored_record_is_not_a_calibration():
    import json
    sc.STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
    sc.STORE_FILE.write_text(json.dumps(
        {"calibration": {"ok": True, "source_bias_ms": 12.0,
                         "reference_path_delay_ms": None}}))
    sc._calibration_loaded = False
    assert sc.load_calibration() is None


def test_position_never_raises():
    class Exploding:
        def track_uri(self):
            raise RuntimeError("boom")

    assert sc.position_ms(Exploding()) is None


def test_a_read_surface_never_moves_the_reference():
    """The reference moves on the SHOW'S tick and nowhere else. A status
    endpoint that re-based it would quietly anchor his correction on
    whenever somebody last opened a page."""
    now = _player(pos_ms=60_120.0)
    _snapcast(now)
    _river(1000)
    _calibrated(bias=120.0, reference=2150.0)
    bridge = FakeBridge(offset=-900)
    assert sc.compose(bridge, now).delta_ms == 0      # the tick anchors it
    _river(1200)
    bridge._offset = -1100                            # the lock speaks
    before = sc._lock_reference
    for _ in range(5):
        sc.state(bridge, now)                         # five status reads
    assert sc._lock_reference == before, "a read moved the reference"
    assert sc.compose(bridge, now).delta_ms == 0      # the tick re-bases
    assert sc._lock_reference != before
