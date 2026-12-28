"""THE SPEAKER CLOCK's wire and settings — the diagnostics read, the
calibration write, and the room controls.

The structural claims worth stating up front:

  * the diagnostics route returns the SAME shape `GET /api/engine/status`
    carries as `speaker_clock`, built by the same function, so the two can
    never describe his room differently;
  * the ONE write on this router writes one file of its own and NEVER a
    room control, never `av_sync_lead_ms`;
  * every setting ships OFF, so the routes answer honestly on a box where
    nothing has been turned on.
"""
from __future__ import annotations

import time

import pytest

from spectra import config as scfg
from spectra.services import known_buffer as kb
from spectra.services import player_clock as pc
from spectra.services import room_controls as rc
from spectra.services import speaker_clock as sc


@pytest.fixture(autouse=True)
def _room(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")


def _client():
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    return TestClient(create_app())


# ── the settings ────────────────────────────────────────────────────────
def test_every_setting_ships_off_or_at_its_live_address():
    fresh = rc.RoomControlState()
    assert fresh.player_clock_enabled is False
    assert fresh.speaker_clock_apply is False
    assert fresh.player_clock_container == "spotify"
    assert fresh.player_clock_sink == "spotify-out"
    assert fresh.speaker_clock_snapcast_url == "http://127.0.0.1:1780/jsonrpc"


def test_the_settings_round_trip_through_the_room_controls_route():
    client = _client()
    before = client.get("/api/room-controls")
    assert before.status_code == 200
    saved = client.put("/api/room-controls", json={
        "player_clock_enabled": True, "speaker_clock_apply": True})
    assert saved.status_code == 200, saved.text
    body = client.get("/api/room-controls").json()
    state = body.get("state", body)
    assert state["player_clock_enabled"] is True
    assert state["speaker_clock_apply"] is True


def test_the_timing_calibration_is_excluded_from_the_spoken_registry():
    """A measured calibration belongs to the instrument that measured it,
    not to a spoken command — `av_sync_lead_ms`'s own precedent."""
    from spectra.services.settings_console import SETTINGS_REGISTRY
    names = set(SETTINGS_REGISTRY)
    assert "known_buffer_floor_ms" not in names, \
        "the precedent this follows: River's five are excluded too"
    for excluded in ("player_clock_enabled", "speaker_clock_apply",
                     "player_clock_container", "player_clock_sink",
                     "speaker_clock_snapcast_url"):
        assert excluded not in names


# ── the diagnostics read ────────────────────────────────────────────────
def test_the_read_answers_honestly_on_an_untouched_box():
    body = _client().get("/api/timing/speaker-clock").json()
    assert body["applied"] is False
    assert body["reason"] == sc.REASON_OFF
    assert body["calibration"] is None
    assert body["player"]["state"] == pc.STATE_DISABLED
    assert "switched off" in body["sentence"]


def test_the_read_names_every_term():
    client = _client()
    kb.record({"effects_fire_later_by_ms": 1000, "t_ms": int(time.time() * 1000),
               "source": "measured", "epoch": 0, "floor_clamped": False,
               "governed": True, "floor_ms": 500})
    sc._snapcast = sc.parse_snapcast({"result": {"server": {
        "streams": [{"id": "Spotify", "uri": {"query": {"buffer": "1000"}}}],
        "groups": [{"clients": [{"config": {"name": "Effects Host",
                                            "latency": 150},
                                 "connected": True}]}]}}})
    body = client.get("/api/timing/speaker-clock").json()
    terms = body["terms"]
    for key in ("river_ms", "snapserver_buffer_ms", "effects_host_latency_ms",
                "sink_latency_ms", "total_ms", "missing", "sink_applied",
                "documented"):
        assert key in terms, key
    assert terms["sink_applied"] is False, \
        "the sink is reported, never applied — see speaker_clock.py's SINK"
    assert terms["documented"] == {"snapserver_buffer_ms": 1000,
                                   "effects_host_latency_ms": 150}
    for key in ("player", "calibration", "confirm", "sentence",
                "apply_enabled", "reference_kind", "delta_ms"):
        assert key in body, key


def test_the_read_and_the_engine_status_are_the_same_shape():
    client = _client()
    from spectra.services import engine
    wire = client.get("/api/timing/speaker-clock").json()
    folded = engine.status()["speaker_clock"]
    assert set(wire.keys()) == set(folded.keys())


# ── the one write ───────────────────────────────────────────────────────
def test_calibrating_a_silent_room_refuses_and_changes_nothing():
    client = _client()
    rc.save_room_controls(rc.RoomControlState(av_sync_lead_ms=57))
    body = client.post("/api/timing/speaker-clock/calibrate",
                       json={"seconds": 1.0}).json()
    assert body["calibration"]["ok"] is False
    assert body["state"]["calibration"] is None
    # His room's own alignment is untouched: this router never writes it.
    assert rc.load_room_controls().av_sync_lead_ms == 57


def test_the_calibration_window_is_bounded():
    client = _client()
    too_long = client.post("/api/timing/speaker-clock/calibrate",
                           json={"seconds": 9999})
    assert too_long.status_code == 422


def test_the_diagnostics_route_is_a_read_and_the_calibrate_route_is_not():
    """PROVED WITH THE CLIENT, not with a path set: an included router sits
    in `app.routes` as one opaque entry, so scanning paths reports a route
    that exists as missing (this repo has already been bitten by that —
    `docs/agents/ui-infra-and-tests.md`). The methods a path actually
    answers are the only honest evidence."""
    client = _client()
    assert client.get("/api/timing/speaker-clock").status_code == 200
    # A read cannot be written to, and a write cannot be read.
    assert client.post("/api/timing/speaker-clock", json={}).status_code in (404, 405)
    # A GET of the write route is not a route at all. With a web build the SPA
    # catch-all answers it with the app shell; without one it is a 404 whose
    # body is JSON.
    fallback = client.get("/api/timing/speaker-clock/calibrate")
    assert (fallback.status_code in (404, 405)
            or "application/json" not in fallback.headers.get("content-type", ""))


def test_the_calibrate_route_cannot_be_asked_to_drive_his_player():
    """A timing instrument that could start or stop his music would be a
    different and much more dangerous thing. The body it accepts has
    exactly one field, and it is a duration."""
    from spectra.api.timing import CalibrateRequest
    assert set(CalibrateRequest.model_fields) == {"seconds"}
    client = _client()
    sneaky = client.post("/api/timing/speaker-clock/calibrate",
                         json={"seconds": 1.0, "uri": "spotify:track:AAA",
                               "action": "play"})
    assert sneaky.status_code == 200
    # The extra keys were ignored, not acted on: a silent room still
    # refuses, which it could not do if anything had started playing.
    assert sneaky.json()["calibration"]["ok"] is False
