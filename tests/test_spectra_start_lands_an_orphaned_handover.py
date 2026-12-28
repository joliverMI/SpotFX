"""Restarting Disco Lights lands a handover a crash left part way through.

docs/agents/spectra-service.md tells whoever finds the ownership record
stuck at `handing-over` that `restart spectra` is the way out: the room
verbs, `stand_down` and `come_back` all refuse while it stands, and the
restart is not refused. This holds that sentence to the REAL start-up
sequence, `spectra/app.py`'s `_standalone_lifespan` (the one
`python -m spectra` runs), on tests/test_night_take_crash_recovery.py's rig:
a headless dummy device, silenced audio, a temporary ownership record and a
music bridge pointed at a port nothing listens on.

Only a record older than `HANDOVER_STALE_S` is a crash orphan; a younger
one may be a handover another process is still running, and the start must
leave it alone.
"""
from __future__ import annotations

import asyncio
import functools
import json
import socket

import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Runs Disco Lights' own start-up against a temporary record and hands
    the check the record as it stands once the start-up has run."""
    from fx import headless, light_ownership as lo
    import spectra.app as spectra_app
    from spectra.services import engine, handover
    from spectra.services.live_host import live

    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    headless.silence_audio()
    config_dir = tmp_path / "fx-live"
    headless.write_headless_config(
        str(config_dir),
        initial_effect={"type": "singleColor", "config": {"color": "#ffffff"}})
    dead = _free_port()
    monkeypatch.setattr(engine.bridge, "ws_url", f"ws://127.0.0.1:{dead}/ws")
    monkeypatch.setattr(engine.bridge, "http_url", f"http://127.0.0.1:{dead}")
    monkeypatch.setattr(handover, "SpectraSide", functools.partial(
        handover.SpectraSide, config_dir=str(config_dir), open_audio=False))

    def run():
        seen = {}

        async def scenario():
            async with spectra_app._standalone_lifespan(None):
                seen["record"] = lo.load()
                seen["live"] = live.active

        asyncio.run(scenario())
        return seen

    return run


def _orphan(from_owner: str, age_s: float) -> None:
    """The record a crash leaves: a handover begun `age_s` seconds ago that
    nothing finished.  `begin_handover` stamps the present, so the age is
    written into the raw record afterwards."""
    from fx import light_ownership as lo

    if from_owner == lo.ENGINE:
        lo.yield_to_engine(1)
        lo.begin_handover(lo.SPECTRA, switch=1)
    else:
        lo.begin_handover(lo.SPECTRA)
    data = json.loads(lo.OWNERSHIP_FILE.read_text())
    data["handover"]["started_at"] -= age_s
    lo.OWNERSHIP_FILE.write_text(json.dumps(data))
    assert lo.load().owner == lo.HANDING_OVER, "the orphan was not planted"


# A room take starts from `released`; a come-back starts from `engine`.
@pytest.mark.parametrize("from_owner", ["released", "engine"])
def test_a_start_lands_an_orphan_older_than_two_minutes_at_its_old_owner(
        start, from_owner):
    from fx import light_ownership as lo

    _orphan(from_owner, lo.HANDOVER_STALE_S + 60)

    seen = start()

    assert seen["record"].owner == from_owner
    assert seen["record"].handover is None
    assert seen["record"].history[-1]["event"] == "handover_recovered"
    assert seen["live"] is False, "landing the orphan lit the room"


def test_a_start_leaves_a_handover_younger_than_two_minutes_in_flight(start):
    from fx import light_ownership as lo

    _orphan(lo.RELEASED, lo.HANDOVER_STALE_S - 60)

    seen = start()

    assert seen["record"].owner == lo.HANDING_OVER
    assert seen["record"].handover.from_world == lo.RELEASED
