"""The setting watchdog (spectra/services/param_watchdog.py) while another
engine holds the lights.

Intent: the owner's ask the watchdog was built to, 2026-08-21 — "some kind
of watchdog system to make sure that parameters are set correctly" — holds
whichever engine holds the lights, and the request this part was built to
asks how it works with the other one: a setting left away from its resting
value with nothing holding it is put back after 30 s and the restore is
logged; a setting a glide is still moving is left alone; and the watchdog
stands down when what the lights hold is another show's, or not known.

The sweep runs on its production wiring (param_watchdog.production_deps)
against the recording stand-in (tests/engine_stand_in.py) on a loopback port
the system picks. Only the sweep's clock is stepped, to pass the 30 s.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging

import pytest
from engine_stand_in import HOST, StandIn, alone_of_the_house_program, until

from fx import light_ownership as lo
from spectra import config, engine_port
from spectra.engine_port import messages as m
from spectra.engine_port import remote as remote_engine
from spectra.engine_port import settings
from spectra.services import engine as music
from spectra.services import engine_link, house, room_controls
from spectra.services import param_watchdog as pw
from spectra.services.fx_executor import FacadeExecutor
from spectra.services.drift_conductor import VirtualState

GROUP = "crystal-mapper"
# Squiggles as a scene fire leaves it, at a room brightness of a half: the
# scene's own brightness is 0.8 and the lights were sent 0.4.
RESTING = {"reverse": False, "blob_size": 1.0, "brightness": 0.8}
FIRE = m.SetEffects(writes=[m.GroupWrite(
    GROUP, "squiggles", {"reverse": False, "blob_size": 1.0, "brightness": 0.4})])


@pytest.fixture(autouse=True)
def _a_fired_scene_in_a_half_bright_room(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=0.5))
    monkeypatch.setattr(music.conductor, "virtuals", {
        GROUP: VirtualState("squiggles", "", "set", dict(RESTING))})
    monkeypatch.setattr(music.conductor, "mechanisms", [])
    monkeypatch.setattr(house.deps, "playing", lambda: True)
    alone_of_the_house_program(monkeypatch.setattr)
    # The engine's groups are read every second; a test does not wait that long.
    monkeypatch.setattr(remote_engine, "COPIES_EVERY_S", 0.02)
    yield
    music.go_dark()
    engine_link.reset()


@contextlib.asynccontextmanager
async def _the_other_engine_holds_the_lights():
    engine = await StandIn().serve()
    settings.save(address=f"{HOST}:{engine.port}")
    lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
    engine_link.step()
    try:
        port = engine_port.light_engine()
        assert await until(lambda: port.has_turn)
        await port.apply(FIRE)
        assert await until(lambda: port.group_settings(GROUP) is not None)
        yield engine, port
    finally:
        engine_port.close_links()
        await engine.close()


def _held(port, key):
    return (port.group_settings(GROUP) or ("", {}))[1].get(key)


class _SweepClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_setting_nothing_holds_is_put_back_through_the_port_and_logged(caplog):
    """The stuck-reverse shape: `reverse` is spiked and its release never
    comes. The brightness, which reads 0.4 against a resting 0.8 only
    because the room is at a half, is not taken for a second orphan."""
    async def main():
        async with _the_other_engine_holds_the_lights() as (engine, port):
            await music.executor.jump(GROUP, "squiggles", {"reverse": True})
            assert await until(lambda: _held(port, "reverse") is True)
            clock = _SweepClock()
            deps = dataclasses.replace(pw.production_deps(), clock=clock)
            first = await pw.sweep_once(deps)
            clock.now += pw.ORPHAN_GRACE_S - 1.0
            early = await pw.sweep_once(deps)
            sent_before = len(engine.writes())
            clock.now += 2.0
            late = await pw.sweep_once(deps)
            assert await until(lambda: _held(port, "reverse") is False)
            after = await pw.sweep_once(deps)
            return first, early, late, after, engine.writes()[sent_before:]

    with caplog.at_level(logging.WARNING, logger=pw.logger.name):
        first, early, late, after, restores = asyncio.run(main())
    assert first["skipped"] is None
    assert (first["suspected"], first["restored"]) == (1, 0)
    assert (early["suspected"], early["restored"]) == (1, 0)
    assert late["restored"] == 1
    restore = late["restores"][0]
    assert (restore["virtual_id"], restore["param"], restore["found"],
            restore["restored_to"], restore["method"]) == (
        GROUP, "reverse", True, False, "jump")
    assert restores == [m.MoveSettings(GROUP, "squiggles", {"reverse": False})]
    assert (after["ok"], after["suspected"], after["restored"]) == (3, 0, 0)
    assert "PARAM ORPHAN RESTORED — crystal-mapper.reverse (squiggles) was True" \
        in caplog.text


def test_a_setting_inside_a_glide_this_side_sent_is_left_alone():
    async def main():
        async with _the_other_engine_holds_the_lights() as (engine, port):
            await music.executor.glide(GROUP, "squiggles", {"blob_size": 3.0}, 20000)
            assert await until(lambda: _held(port, "blob_size") == 3.0)
            clock = _SweepClock()
            deps = dataclasses.replace(pw.production_deps(), clock=clock)
            first = await pw.sweep_once(deps)
            clock.now += pw.ORPHAN_GRACE_S * 3
            later = await pw.sweep_once(deps)
            return first, later, engine.writes()

    first, later, written = asyncio.run(main())
    for sweep in (first, later):
        assert (sweep["skipped"], sweep["held"], sweep["suspected"], sweep["restored"]) == (
            None, 1, 0, 0)
    assert written == [FIRE, m.MoveSettings(GROUP, "squiggles", {"blob_size": 3.0},
                                            glide_ms=20000)]


def test_the_watchdog_stands_down_while_music_does_not_have_the_lights(monkeypatch):
    """Another show's settings are not this program's to judge: a suspicion
    held when the turn goes is dropped, and nothing is restored."""
    async def main():
        async with _the_other_engine_holds_the_lights() as (engine, port):
            await music.executor.jump(GROUP, "squiggles", {"reverse": True})
            assert await until(lambda: _held(port, "reverse") is True)
            clock = _SweepClock()
            deps = dataclasses.replace(pw.production_deps(), clock=clock)
            suspected = await pw.sweep_once(deps)
            monkeypatch.setattr(house.deps, "playing", lambda: False)
            assert await until(lambda: not port.has_turn)
            sent_before = len(engine.writes())
            clock.now += pw.ORPHAN_GRACE_S * 2
            without = await pw.sweep_once(deps)
            return suspected, without, engine.writes()[sent_before:], pw.status()

    suspected, without, written, status = asyncio.run(main())
    assert suspected["suspected"] == 1
    assert without["skipped"] == "the music show does not have the lights"
    assert written == [] and status["suspected"] == []


def test_the_watchdog_stands_down_until_the_music_program_is_on_the_other_engine():
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
        try:
            return pw._production_gate(), (await pw.sweep_once())["skipped"]
        finally:
            engine_port.close_links()
            await engine.close()

    assert asyncio.run(main()) == ("engine dark (recording executor)",) * 2


def test_the_watchdog_names_the_executor_it_is_on_in_the_handover_window(monkeypatch):
    """Intent: the review of pull request 661, finding 5. The record names the
    other engine before the music program's executor is moved, so the reason
    names the executor the engine is on, not always the recording one."""
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
        monkeypatch.setattr(music, "executor", FacadeExecutor())
        try:
            return pw._production_gate()
        finally:
            engine_port.close_links()
            await engine.close()

    assert asyncio.run(main()) == "engine dark (facade executor)"


def test_the_watchdog_stands_down_when_the_engines_word_is_old(monkeypatch):
    """An engine taking 0.4 s a line answers the two reads 0.8 s after they
    were asked; with the bound at 0.5 s its word is always too old."""
    monkeypatch.setattr(pw, "REMOTE_READ_STALE_S", 0.5)

    async def main():
        async with _the_other_engine_holds_the_lights() as (engine, port):
            fresh = pw._production_gate()
            engine.delay_s = 0.4
            assert await until(lambda: port.groups_age_s() > 0.5)
            return fresh, port.has_turn, pw._production_gate()

    fresh, turn, gate = asyncio.run(main())
    assert fresh is None
    assert (turn, gate) == (True, "the engine's settings have not been read")
