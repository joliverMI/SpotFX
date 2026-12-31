"""Previews and the AV Sync flash on the other engine's hold.

Intent (the request this part was built to): "While the new engine holds
the lights, these use its hold: the flare, transition and drop previews,
the room and colour previews ... and the AV Sync flash", because that
engine "refuses every write outside a show's turn, so without this none of
them works when no song plays". "A preview keeps the house levels (rule
1.74) and holds 180 s at most. A refused hold says on the page who holds
the lights." Checks asked for: "against the stand-in engine each preview
opens one hold, renews it, and ends it on close, on a lost page and at its
end time; a second preview replaces the first; a scene fired by hand during
a preview is refused with the reason". The project's own rule: no test
reaches a real engine.

Every test runs against the recording stand-in (tests/engine_stand_in.py)
on a loopback port the system picks, with no song playing: no show has the
turn, so a write over the show would be refused. The effect previews run
the real preview renderer (preview_renderer/) as its own process.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os

import pytest
from engine_stand_in import HOST, StandIn, until
from fastapi import HTTPException

import preview_renderer
from fx import light_ownership as lo
from spectra import config, engine_port
from spectra.engine_port import messages as m
from spectra.engine_port import settings
from spectra.engine_port.remote import RemoteEngine
from spectra.services import (av_sync_pattern, engine_hold, flare_preview_hold, held_preview,
                              house_program, preview_pause, room_preview, scene_store)

#: The lights of the layout below the stand-in also knows, with their
#: pixels; the crystal's chain carries a dummy gap device, as a chain with a
#: gap in it does.
LIGHTS = {"crystal-mapper": 4, "porch-rail": 2, "tv-strip": 3}
RED = "#ff0000"


def _device(light: str, kind: str, pixels: int) -> dict:
    return {"id": light, "type": kind, "config": {"name": light, "pixel_count": pixels}}


def _virtual(group: str, segments: list) -> dict:
    return {"id": group, "is_device": None, "auto_generated": False,
            "config": {"name": group, "mapping": "span", "rows": 1}, "segments": segments}


def _write_layout(engine: StandIn, hue_area: bool = False) -> None:
    """The same lights and groups in this process's stored fx config and in
    the engine's own light settings, as its get-lights and get-settings list
    them, where a test has not set them otherwise; with `hue_area`, also a
    Hue area of three bulbs, one a pixel."""
    layout = {
        "devices": [_device("crystal-mapper", "wled", 4), _device("gap-crystal-mapper", "dummy", 2),
                    _device("tv-strip", "wled", 3), _device("porch-rail", "wled", 2)],
        "virtuals": [
            _virtual("crystal-mapper", [["crystal-mapper", 0, 1, False],
                                        ["gap-crystal-mapper", 0, 1, False],
                                        ["crystal-mapper", 2, 3, False]]),
            _virtual("tv-mapper", [["tv-strip", 0, 2, False]]),
            _virtual("single-color-effect", [["porch-rail", 0, 1, False]]),
        ],
    }
    if hue_area:
        layout["devices"].append(_device("hue-area", "hue", 3))
        layout["virtuals"].append(_virtual("hues", [["hue-area", 0, 2, False]]))
    config.FX_LIVE_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (config.FX_LIVE_CONFIG_DIR / "config.json").write_text(json.dumps(layout))
    for device in layout["devices"]:
        groups = [v["id"] for v in layout["virtuals"]
                  if any(segment[0] == device["id"] for segment in v["segments"])]
        engine.lights.setdefault(device["id"], {**device, "name": device["id"], "virtuals": groups})
    for virtual in layout["virtuals"]:
        engine.light_groups.setdefault(virtual["id"], {"config": virtual["config"],
                                                       "segments": virtual["segments"]})


@pytest.fixture(autouse=True)
def _quick_renewals(monkeypatch):
    monkeypatch.setattr(engine_hold, "RENEW_EVERY_S", 0.1)
    yield
    engine_hold.reset()
    flare_preview_hold._snapshot = None
    flare_preview_hold._deadline = None
    flare_preview_hold._session_started_at = None
    flare_preview_hold.clear_ceiling_lock()
    flare_preview_hold._held = None
    room_preview._snapshot = None
    room_preview._held = None
    preview_pause.clear()


async def _the_other_engine_holds_the_lights(engine: StandIn, *, house_look: bool = True,
                                             **layout) -> RemoteEngine:
    """With `house_look`, the house show's look is on the lights, as once
    it has written in its turn; the stand-in's `output` is what it wrote."""
    if house_look:
        engine.on_the_lights = "house"
    settings.save(address=f"{HOST}:{engine.port}")
    _write_layout(engine, **layout)
    lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
    remote = engine_port.light_engine()
    assert isinstance(remote, RemoteEngine)
    assert await until(lambda: remote.connected)
    return remote


async def _close(engine: StandIn) -> None:
    held = flare_preview_hold._held or room_preview._held
    if held is not None:
        await held.end("the test ended")
    engine_port.close_links()
    await engine.close()


def _holds(engine: StandIn, kind: type) -> list:
    return [r.message for r in engine.of(kind)]


def _scene_and_kind():
    from spectra.models.scene import FlareKind, ParamTarget, SceneDeviceConfig, SceneV2
    scene = SceneV2(
        name="Hold Check Scene",
        devices=[SceneDeviceConfig(id="dev1", target_kind="virtual", target="tv-mapper",
                                   effect_type="singleColor",
                                   params={"color": RED, "brightness": 1.0})])
    kind = FlareKind(name="steady-flare", type="momentary",
                     params={"brightness": ParamTarget(mode="absolute", value=1.0)})
    return scene, kind


def _colour_card():
    from spectra.services.color_sets import ColorSetCard, ColorSetEntry, SetScope
    entry = ColorSetEntry(scope=SetScope(virtual_ids=["tv-mapper"]), color_kind="solid",
                          color_value=RED, bg_color="#000000")
    return ColorSetCard(id="preview-set", name="preview-set", kind="set", entries=[entry])


# ── the AV Sync flash ───────────────────────────────────────────────────────

def test_the_av_sync_flash_holds_the_lights_flashes_them_and_ends_the_hold():
    async def main():
        engine = await StandIn().serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            driver = av_sync_pattern.PatternDriver()
            run = await driver.start(duration_s=1.0, seed=7)
            assert await until(lambda: run.done, timeout_s=5.0)
            await asyncio.sleep(0.05)
            return run, engine, driver.active
        finally:
            await _close(engine)

    run, engine, still_active = asyncio.run(main())
    opened = _holds(engine, m.OpenHold)
    assert opened == [m.OpenHold("preview", ["crystal-mapper", "porch-rail", "tv-strip"],
                                 seconds=1.0 + av_sync_pattern.PAUSE_MARGIN_S, lease_s=15.0)]
    hold = engine.holds_ended[0][1]
    assert len(_holds(engine, m.RenewHold)) >= 3
    assert all(r.hold == hold for r in _holds(engine, m.RenewHold))
    draws = _holds(engine, m.DrawHold)
    # One black picture first, then one each edge, all on the one hold.
    assert len(draws) == 1 + len(run.edges) and len(run.edges) >= 2
    assert draws[0].pictures == {}
    white = {light: [[217, 217, 217]] * pixels for light, pixels in LIGHTS.items()}
    for (_at, state), draw in zip(run.edges, draws[1:]):
        assert draw.pictures == (white if state else {})
    assert _holds(engine, m.EndHold) == [m.EndHold(hold)]
    assert engine.hold_now is None and not still_active and not run.aborted
    # Nothing was written over the show.
    assert engine.writes() == []


def test_an_av_sync_flash_stopped_early_ends_its_hold():
    async def main():
        engine = await StandIn().serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            driver = av_sync_pattern.PatternDriver()
            run = await driver.start(duration_s=10.0, seed=7)
            await asyncio.sleep(0.3)
            await driver.stop()
            return run, engine
        finally:
            await _close(engine)

    run, engine = asyncio.run(main())
    assert len(_holds(engine, m.OpenHold)) == 1
    assert len(_holds(engine, m.EndHold)) == 1 and engine.hold_now is None
    assert run.aborted


def test_an_av_sync_flash_whose_hold_a_camera_run_takes_stops_and_says_why():
    async def main():
        engine = await StandIn().serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            run = await av_sync_pattern.PatternDriver().start(duration_s=10.0, seed=7)
            await asyncio.sleep(0.3)
            engine._on_hold(m.OpenHold("camera", ["tv-strip"], seconds=42.0))
            assert await until(lambda: run.done, timeout_s=5.0)
            return run, engine
        finally:
            await _close(engine)

    run, engine = asyncio.run(main())
    assert run.aborted
    assert run.stopped_because == "That hold has ended: a camera run's hold replaced it."
    # The camera run's hold is left standing.
    assert _holds(engine, m.EndHold) == [] and engine.hold_now.holder == "camera"


def test_a_refused_hold_says_who_holds_the_lights():
    async def main():
        engine = await StandIn().serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            engine._on_hold(m.OpenHold("camera", ["tv-strip"], seconds=42.0))
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await av_sync_pattern.PatternDriver().start(duration_s=1.0)
            return str(refused.value), engine
        finally:
            await _close(engine)

    said, engine = asyncio.run(main())
    assert said == "A camera run holds the lights; its hold ends in at most 42 s."
    assert _holds(engine, m.OpenHold) == [] and engine.hold_now.holder == "camera"


def test_a_run_that_takes_the_lights_between_the_ask_and_the_open_keeps_them():
    """The engine refuses a preview's open while a camera or a night run
    holds the lights; the page then says who holds them, as above."""
    async def main():
        engine = await StandIn().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            asked = remote.get_hold

            async def a_camera_run_opens_after_the_answer(message):
                answer = await asked(message)
                engine._on_hold(m.OpenHold("camera", ["tv-strip"], seconds=42.0))
                return answer

            remote.get_hold = a_camera_run_opens_after_the_answer
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await engine_hold.open_preview("the colour preview", ["tv-strip"],
                                                house=engine_hold.house_now())
            return str(refused.value), engine
        finally:
            await _close(engine)

    said, engine = asyncio.run(main())
    assert said == "A camera run holds the lights; its hold ends in at most 42 s."
    assert [h.holder for h in _holds(engine, m.OpenHold)] == ["preview"]
    assert engine.hold_now.holder == "camera" and engine_hold.current() is None


def test_a_preview_leaves_out_the_lights_the_house_has_off_or_lent():
    """Rule 1.74: a preview keeps the house levels."""
    async def main():
        engine = StandIn()
        engine.output = {"crystal-mapper": {"state": "show", "level": 0.25},
                         "tv-strip": {"state": "dark", "level": 0.0}}
        engine.withheld = {"porch-rail": "lent"}
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            return await engine_hold.house_levels(remote, LIGHTS)
        finally:
            await _close(engine)

    assert asyncio.run(main()) == {"crystal-mapper": 0.25}


# ── a light whose level is gliding ──────────────────────────────────────────
# The review of the merged change, finding M1: a preview reads the levels once
# and holds up to 180 s, so it takes the lower of a light's `level` (now) and
# `level_target` (where its glide ends). The figures are the review's own.

def test_a_preview_started_during_a_glide_takes_the_dimmer_level():
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.output = {
            "tv-strip": {"state": "show", "level": 0.85, "level_target": 0.1},
            # Gliding up out of dim: the level it is leaving.
            "crystal-mapper": {"state": "show", "level": 0.25, "level_target": 1.0}}
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            levels = await engine_hold.house_levels(remote, LIGHTS)
            await room_preview.start(_colour_card(), hold=True)
            drawn = await until(lambda: engine.hold_now is not None and engine.hold_now.pictures
                                == {"tv-strip": [[26, 0, 0]] * 3}, timeout_s=5.0)
            return levels, drawn, engine.hold_now.pictures
        finally:
            await _close(engine)

    levels, drawn, pictures = asyncio.run(main())
    assert levels == {"crystal-mapper": 0.25, "porch-rail": 1.0, "tv-strip": 0.1}
    assert drawn, pictures


def test_the_av_sync_flash_leaves_out_a_light_that_is_going_dark():
    async def main():
        engine = StandIn()
        engine.output = {"porch-rail": {"state": "show", "level": 0.7, "level_target": 0.0}}
        await engine.serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            run = await av_sync_pattern.PatternDriver().start(duration_s=1.0, seed=7)
            assert await until(lambda: run.done, timeout_s=5.0)
            return engine
        finally:
            await _close(engine)

    engine = asyncio.run(main())
    assert [o.lights for o in _holds(engine, m.OpenHold)] == [("crystal-mapper", "tv-strip")]
    flashed = [d.pictures for d in _holds(engine, m.DrawHold) if d.pictures]
    assert flashed and all("porch-rail" not in pictures for pictures in flashed)


def test_a_preview_is_refused_until_the_engine_says_which_lights_the_house_leaves_on():
    """The review of this change, finding 1: before the new engine first
    reports its status, a preview refuses rather than take every light as
    fully on. The stand-in answers get-status as an engine still starting."""
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.refusing["get-status"] = m.Refusal("not-ready", "the engine is starting")
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            # The colour preview needs to know what its group runs.
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            said = []
            for start in (lambda: av_sync_pattern.PatternDriver().start(duration_s=1.0),
                          lambda: room_preview.start(_colour_card(), hold=False)):
                with pytest.raises(engine_hold.HoldRefused) as refused:
                    await start()
                said.append(str(refused.value))
            return said, engine
        finally:
            await _close(engine)

    said, engine = asyncio.run(main())
    assert said == ["The engine has not said which lights the house leaves on, so the "
                    "preview cannot start: the engine did not answer get-status: the "
                    "engine is starting."] * 2
    assert _holds(engine, m.OpenHold) == [] and engine.hold_now is None


def _a_hue_area_with_its_middle_bulb_off() -> StandIn:
    """The engine's own light settings give each bulb of the area a place,
    which the house holds under the place's name; the area is a gradient."""
    engine = StandIn()
    engine.pixels["hue-area"] = 3
    engine.lights = {"hue-area": {
        "id": "hue-area", "type": "hue", "config": {"name": "hue-area", "pixel_count": 3},
        "virtuals": ["hues"],
        "places": [{"spectra_id": f"hue-area/bulb-{n + 1}", "device": "hue-area", "channel": n}
                   for n in range(3)]}}
    engine.groups = {"hues": {"id": "hues", "active": True, "config": {},
                              "effect": {"type": "gradient", "config": {"gradient": "#0000ff"}}}}
    engine.output = {"hue-area/bulb-2": {"state": "dark", "level": 1.0}}
    return engine


def test_a_preview_is_refused_until_a_show_has_put_its_look_on_the_lights():
    """The second review of this change, finding N1: an engine that has
    just started answers get-status, but no show has written yet, so its
    status names no light's level. The engine itself says `starting` false
    then; it says `on_the_lights` none. A preview refuses rather than take
    every light as fully on, and starts once the house's look is on."""
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.output = {}
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine, house_look=False)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            said = []
            for starting, on_the_lights in ((False, None), (True, "house")):
                engine.starting, engine.on_the_lights = starting, on_the_lights
                for start in (lambda: av_sync_pattern.PatternDriver().start(duration_s=1.0),
                              lambda: room_preview.start(_colour_card(), hold=False)):
                    with pytest.raises(engine_hold.HoldRefused) as refused:
                        await start()
                    said.append(str(refused.value))
            opened_before = len(_holds(engine, m.OpenHold))
            engine.starting, engine.on_the_lights = False, None
            # The house show's first write in its turn puts its look on.
            reader, writer = await engine.connect()
            for message in (m.OfferBase("house", 15.0),
                            m.SetLevel(lights=("tv-strip",), level=0.5, fade_s=0.0)):
                writer.write(m.encode(message).encode() + b"\n")
                answer = m.decode(await reader.readline())
                assert getattr(answer, "yours", None) or getattr(answer, "ok", None)
            started = await room_preview.start(_colour_card(), hold=False)
            writer.close()
            return said, opened_before, started, engine
        finally:
            await _close(engine)

    said, opened_before, started, engine = asyncio.run(main())
    assert said == ["The engine has not said which lights the house leaves on, so the "
                    "preview cannot start: no show has its look on the lights."] * 4
    assert opened_before == 0
    assert started["applied"] and len(_holds(engine, m.OpenHold)) == 1


def test_a_preview_refused_while_the_house_program_is_down_says_so():
    """The review of the merged change, finding L1: with the house program
    down and no look left on the lights, previews stay refused until it is
    back, so the refusal names it rather than blame the engine's start."""
    async def main():
        engine = await StandIn().serve()
        try:
            await _the_other_engine_holds_the_lights(engine, house_look=False)
            # No house program listens: conftest refuses the connection.
            await house_program.step()
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await av_sync_pattern.PatternDriver().start(duration_s=1.0)
            return str(refused.value), engine
        finally:
            await _close(engine)

    said, engine = asyncio.run(main())
    assert said == ("The engine has not said which lights the house leaves on, so the "
                    "preview cannot start: the house program is not answering and no show "
                    "has its look on the lights.")
    assert _holds(engine, m.OpenHold) == []


def test_a_preview_keeps_a_bulb_the_house_has_off_dark():
    """Rule 1.74 on the new engine, whose house show turns single bulbs of a
    Hue area off: the bulb stays dark in a preview and in the AV Sync flash,
    and its area's other bulbs are drawn."""
    async def main():
        engine = await _a_hue_area_with_its_middle_bulb_off().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine, hue_area=True)
            assert await until(lambda: remote.group_settings("hues") is not None)
            levels = await engine_hold.house_levels(remote, {"hue-area": 3})
            card = _colour_card()
            card.entries[0].scope.virtual_ids = ["hues"]
            await room_preview.start(card, hold=True)
            drawn = await until(lambda: engine.hold_now is not None and engine.hold_now.pictures
                                == {"hue-area": [[255, 0, 0], [0, 0, 0], [255, 0, 0]]},
                                timeout_s=5.0)
            pictures = engine.hold_now.pictures if engine.hold_now else None
            await room_preview.release()
            run = await av_sync_pattern.PatternDriver().start(duration_s=1.0, seed=7,
                                                              device_id="hue-area")
            assert await until(lambda: run.done, timeout_s=5.0)
            return levels, drawn, pictures, run, engine
        finally:
            await _close(engine)

    levels, drawn, pictures, run, engine = asyncio.run(main())
    assert levels == {"hue-area": [1.0, 0.0, 1.0]}
    assert drawn, pictures
    flashed = [d.pictures for d in _holds(engine, m.DrawHold) if d.pictures][-1]
    white = [217, 217, 217]
    assert flashed == {"hue-area": [white, [0, 0, 0], white]}
    assert not run.aborted


def test_a_status_name_the_light_settings_do_not_place_is_logged(caplog):
    """The second review of this change, finding N2: a bulb the status
    names but the engine's light settings do not place cannot keep its
    level in a preview; the log names it rather than drop it in silence."""
    async def main():
        engine = _a_hue_area_with_its_middle_bulb_off()
        engine.output = {"hue-area/bulb-4": {"state": "dark", "level": 1.0}}
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine, hue_area=True)
            with caplog.at_level(logging.WARNING, logger=engine_hold.__name__):
                # Once a process, however many previews start.
                await engine_hold.house_levels(remote, {"hue-area": 3})
                return await engine_hold.house_levels(remote, {"hue-area": 3})
        finally:
            await _close(engine)

    assert asyncio.run(main()) == {"hue-area": 1.0}
    assert [r.getMessage() for r in caplog.records if r.name == engine_hold.__name__] == [
        "engine hold: the engine's status names hue-area/bulb-4, which its light settings "
        "neither list nor place, so no preview keeps its level"]


# ── the flare, transition and drop previews ─────────────────────────────────

async def _open_flare_preview(engine: StandIn, **how) -> dict:
    remote = await _the_other_engine_holds_the_lights(engine)
    assert await until(lambda: remote.group_settings("tv-mapper") is not None)
    scene, kind = _scene_and_kind()
    return await flare_preview_hold.open_hold(scene, kind, 1.0,
                                              heartbeat_timeout_s=how.get("heartbeat_s", 15.0))


def _showing_tv_mapper(effect: str = "singleColor", config: dict | None = None) -> StandIn:
    engine = StandIn()
    config = config or {"color": "#0000ff", "brightness": 1.0}
    engine.groups = {"tv-mapper": {"id": "tv-mapper", "active": True, "config": {},
                                   "effect": {"type": effect, "config": config}}}
    engine.output = {"tv-strip": {"state": "show", "level": 0.5}}
    return engine


def test_the_flare_preview_draws_on_the_hold_at_the_house_level_and_ends_it_on_close():
    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            opened = await _open_flare_preview(engine)
            # The scene's red, at the house's half level for the strip.
            drawn = await until(lambda: engine.hold_now is not None and engine.hold_now.pictures
                                == {"tv-strip": [[128, 0, 0]] * 3}, timeout_s=5.0)
            await asyncio.sleep(0.3)
            renewed = len(_holds(engine, m.RenewHold))
            process = flare_preview_hold._held.process
            closed = await flare_preview_hold.close_hold()
            await asyncio.wait_for(process.wait(), 5.0)
            return opened, drawn, renewed, closed, engine
        finally:
            await _close(engine)

    opened, drawn, renewed, closed, engine = asyncio.run(main())
    assert opened["held"] and opened["first_open"] and drawn
    assert _holds(engine, m.OpenHold) == [m.OpenHold("preview", ["tv-strip"], seconds=180.0,
                                                     lease_s=15.0)]
    assert renewed >= 2
    assert closed == {"reverted": True}
    assert len(_holds(engine, m.EndHold)) == 1 and engine.hold_now is None
    assert engine.writes() == [] and not flare_preview_hold.active()


def test_the_flare_preview_ends_its_hold_when_its_page_stops_answering():
    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            await _open_flare_preview(engine, heartbeat_s=0.2)
            await asyncio.sleep(0.3)
            swept = await flare_preview_hold.sweep_once()
            return swept, engine
        finally:
            await _close(engine)

    swept, engine = asyncio.run(main())
    assert swept and not flare_preview_hold.active()
    assert len(_holds(engine, m.EndHold)) == 1 and engine.hold_now is None


def test_the_flare_preview_ends_at_its_end_time(monkeypatch):
    monkeypatch.setattr(flare_preview_hold, "MAX_HOLD_DURATION_S", 0.5)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            await _open_flare_preview(engine)
            renderer = flare_preview_hold._held.process
            ended = await until(lambda: flare_preview_hold._snapshot is None, timeout_s=3.0)
            await asyncio.wait_for(renderer.wait(), 5.0)
            return ended, flare_preview_hold.locked_until_reopen(), engine
        finally:
            await _close(engine)

    ended, locked, engine = asyncio.run(main())
    assert _holds(engine, m.OpenHold)[0].seconds == 0.5
    assert ended and locked and engine.hold_now is None


# ── a house mode that changes during a preview ──────────────────────────────
# A bug in the previews on the hold (#675): a mode the house turns to while
# a preview holds the lights, Night light among them, waited up to 180 s for
# the preview. The engine refuses the house's writes while a hold stands, so
# its status keeps the old levels; the preview ends instead, at its first
# renewal after the house program says the house moved, and its page says
# why. The review of that fix (#678) found three ways the house could still
# move unseen: a new season or a lower music level inside one mode (F3), a
# house program that stops answering (F1), and a mode change while the
# preview opens (F2). The review of those (#680) found a preview opening
# only to end while the house program is silent (finding 1), ends with
# nothing moved in the room (findings 3 and 4), and an AV Sync flash cut
# short by a level it does not draw at (finding 5).

def _house_answer() -> dict:
    """The house program's status in its own shape, under Standard with no
    season on and no music level set."""
    return {"enabled": True, "mode": {"id": "standard", "name": "Standard"},
            "season": {"season": None, "manual": False, "auto_enabled": True,
                       "clock_season": None, "count": 10},
            "music": {"policy": "show", "hue": "join", "levels": {}}}


def _following(monkeypatch, said: dict) -> None:
    """The follower reads `said`; with `said["silent"]` the house program
    does not answer, as when nothing listens at its address."""
    import httpx

    async def fetch(host, port):
        if said.get("silent"):
            raise httpx.ConnectError("All connection attempts failed")
        return json.loads(json.dumps(said))

    monkeypatch.setattr(house_program, "fetch", fetch)


@pytest.mark.parametrize("change, why", [
    ({"mode": {"id": "night-light", "name": "Night light"}},
     "the house mode changed to Night light"),
    ({"enabled": False}, "house lighting was switched off"),
    ({"season": {"season": {"id": "season-winter", "name": "Winter"}, "manual": False,
                 "auto_enabled": True, "clock_season": "season-winter", "count": 10}},
     "the house season changed to Winter"),
    ({"music": {"policy": "show", "hue": "join", "levels": {"tv-strip": 0.02}}},
     "the house lowered the music level of tv-strip"),
    ({"silent": True}, "the house program stopped answering"),
])
def test_a_preview_ends_when_the_house_moves_under_it(monkeypatch, change, why):
    from spectra.api import preview as preview_api
    said = _house_answer()
    _following(monkeypatch, said)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            # The follower's read, which the app makes once a second.
            await house_program.step()
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            scene, kind = _scene_and_kind()
            await flare_preview_hold.open_hold(scene, kind, 1.0, heartbeat_timeout_s=15.0)
            assert await until(lambda: engine.hold_now is not None
                               and engine.hold_now.pictures, timeout_s=5.0)
            renderer = flare_preview_hold._held.process
            renewed = len(_holds(engine, m.RenewHold))
            for _ in range(3):
                await house_program.step()
                await asyncio.sleep(0.15)
            kept = (engine.hold_now is not None, len(_holds(engine, m.RenewHold)) - renewed)
            said.update(change)
            await house_program.step()
            ended = await until(flare_preview_hold.locked_until_reopen, timeout_s=1.0)
            if ended:
                await asyncio.wait_for(renderer.wait(), 5.0)
            return kept, ended, await preview_api.heartbeat_preview(), engine
        finally:
            await _close(engine)

    (held, renewals), ended, heartbeat, engine = asyncio.run(main())
    # The same answer read again keeps the preview going.
    assert held and renewals >= 3
    assert ended and engine.hold_now is None and len(_holds(engine, m.EndHold)) == 1
    assert heartbeat == {"active": False, "remaining_s": 0.0, "expired": True,
                         "reason": "engine_ended", "detail": why}


def test_a_preview_ends_when_the_house_changes_mode_while_it_opens(monkeypatch):
    """F2: the house turns to Night light after the preview's levels were
    read and before its hold opens, while its renderer starts."""
    said = _house_answer()
    _following(monkeypatch, said)
    read_levels = engine_hold.house_levels

    async def levels_then_the_house_moves(engine, lights):
        levels = await read_levels(engine, lights)
        said["mode"] = {"id": "night-light", "name": "Night light"}
        await house_program.step()
        return levels

    monkeypatch.setattr(engine_hold, "house_levels", levels_then_the_house_moves)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            await house_program.step()
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            scene, kind = _scene_and_kind()
            await flare_preview_hold.open_hold(scene, kind, 1.0, heartbeat_timeout_s=15.0)
            renderer = flare_preview_hold._held.process
            ended = await until(flare_preview_hold.locked_until_reopen, timeout_s=2.0)
            if ended:
                await asyncio.wait_for(renderer.wait(), 5.0)
            from spectra.api import preview as preview_api
            return ended, await preview_api.heartbeat_preview(), engine
        finally:
            await _close(engine)

    ended, heartbeat, engine = asyncio.run(main())
    assert ended and engine.hold_now is None and len(_holds(engine, m.OpenHold)) == 1
    assert heartbeat["detail"] == "the house mode changed to Night light"


def test_a_preview_is_refused_while_the_house_program_is_silent(monkeypatch):
    """#680 finding 1: with the house's look still on the lights, a preview
    asked for while the house program is not answering is refused, rather
    than opened only to end at its first renewal."""
    said = _house_answer()
    _following(monkeypatch, said)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            await house_program.step()
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            said["silent"] = True
            await house_program.step()
            refusals = []
            for start in (lambda: av_sync_pattern.PatternDriver().start(duration_s=1.0),
                          lambda: room_preview.start(_colour_card(), hold=False)):
                with pytest.raises(engine_hold.HoldRefused) as refused:
                    await start()
                refusals.append(str(refused.value))
            return refusals, engine
        finally:
            await _close(engine)

    refusals, engine = asyncio.run(main())
    assert refusals == ["The house program is not answering, so the preview cannot start "
                        "until it answers again."] * 2
    assert _holds(engine, m.OpenHold) == []


def test_a_preview_refused_while_the_house_program_is_silent_starts_no_renderer(monkeypatch):
    """The review of #681, finding 2: the refusal came only after the
    preview's renderer had started, which was then killed."""
    said = _house_answer()
    _following(monkeypatch, said)
    spawned = []

    async def spawn():
        spawned.append("renderer")
        raise AssertionError("a refused preview started its renderer")

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            await house_program.step()
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            said["silent"] = True
            await house_program.step()
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await held_preview.start("the colour preview", ["tv-mapper"], spawn=spawn)
            return str(refused.value), engine
        finally:
            await _close(engine)

    refusal, engine = asyncio.run(main())
    assert refusal == ("The house program is not answering, so the preview cannot start "
                       "until it answers again.")
    assert spawned == [] and _holds(engine, m.OpenHold) == []


async def _after_the_house_says(engine: StandIn, said: dict, change: dict, open_it) -> tuple:
    """Open a preview with `open_it`, let the house program say `change`,
    and give the hold four renewals to end. (ended, why, renewals since)."""
    remote = await _the_other_engine_holds_the_lights(engine)
    await house_program.step()
    assert await until(lambda: remote.group_settings("tv-mapper") is not None)
    await open_it()
    hold = engine_hold.current()
    assert hold is not None
    said.update(change)
    await house_program.step()
    renewed = len(_holds(engine, m.RenewHold))
    await asyncio.sleep(4 * engine_hold.RENEW_EVERY_S)
    return (hold.ended is not None, hold.ended,
            len(_holds(engine, m.RenewHold)) - renewed)


async def _open_the_flare_preview(engine: StandIn) -> None:
    scene, kind = _scene_and_kind()
    await flare_preview_hold.open_hold(scene, kind, 1.0, heartbeat_timeout_s=15.0)
    assert await until(lambda: engine.hold_now is not None and engine.hold_now.pictures,
                       timeout_s=5.0)


@pytest.mark.parametrize("before, after, why", [
    # Under "ignore" the show takes no music level, so none reaches a light.
    ({"policy": "ignore", "hue": "hold", "levels": {}},
     {"policy": "ignore", "hue": "hold", "levels": {"tv-strip": 0.5}}, None),
    # The same level, set before, reaches the light once the music takes it.
    ({"policy": "ignore", "hue": "hold", "levels": {"tv-strip": 0.02}},
     {"policy": "show", "hue": "join", "levels": {"tv-strip": 0.02}},
     "the house's music now takes tv-strip at a lower level"),
])
def test_a_preview_ends_on_a_music_level_only_when_the_show_takes_it(monkeypatch, before,
                                                                    after, why):
    """#680 finding 3: the show takes a mode's music levels only under a
    "show" policy (sync_levels), so only those end a preview. The review of
    #681, finding 6: a policy turned to "show" moved no level, so its reason
    does not say one was lowered."""
    said = _house_answer()
    said["music"] = before
    _following(monkeypatch, said)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            return await _after_the_house_says(
                engine, said, {"music": after}, lambda: _open_the_flare_preview(engine))
        finally:
            await _close(engine)

    ended, said_why, renewals = asyncio.run(main())
    assert said_why == why and ended is (why is not None)
    if why is None:
        assert renewals >= 2


def test_a_season_the_house_program_could_not_read_ends_no_preview(monkeypatch):
    """#680 finding 4: the house program leaves its season part out when its
    own season read fails. A preview opened then, with Winter on, is not
    ended when the season part comes back with Winter still on."""
    said = _house_answer()
    winter = {"season": {"id": "season-winter", "name": "Winter"}, "manual": False,
              "auto_enabled": True, "clock_season": "season-winter", "count": 10}
    del said["season"]
    _following(monkeypatch, said)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            return await _after_the_house_says(
                engine, said, {"season": winter}, lambda: _open_the_flare_preview(engine))
        finally:
            await _close(engine)

    ended, why, renewals = asyncio.run(main())
    assert not ended and why is None and renewals >= 2


def test_a_season_that_starts_while_the_season_read_fails_still_ends_a_preview(monkeypatch):
    """The review of #681, finding 4: a preview opened while the season could
    not be read took the next season read as its own, so a season that had
    just started went unseen."""
    said = _house_answer()
    _following(monkeypatch, said)
    winter = {"season": {"id": "season-winter", "name": "Winter"}, "manual": False,
              "auto_enabled": True, "clock_season": "season-winter", "count": 10}

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            # No season on, as read before the house's season read fails.
            await house_program.step()
            del said["season"]
            return await _after_the_house_says(
                engine, said, {"season": winter}, lambda: _open_the_flare_preview(engine))
        finally:
            await _close(engine)

    ended, why, _renewals = asyncio.run(main())
    assert ended and why == "the house season changed to Winter"


@pytest.mark.parametrize("level, why", [
    (0.5, None),
    (0.0, "the house lowered the music level of tv-strip"),
])
def test_the_av_sync_flash_ends_on_a_music_level_only_at_zero(monkeypatch, level, why):
    """#680 finding 5: the flash draws every light the house leaves lit at
    full, so a lower music level cuts it short only when it turns the light
    off."""
    said = _house_answer()
    _following(monkeypatch, said)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            return await _after_the_house_says(
                engine, said,
                {"music": {"policy": "show", "hue": "join", "levels": {"tv-strip": level}}},
                lambda: av_sync_pattern.PatternDriver().start(duration_s=5.0))
        finally:
            await _close(engine)

    ended, said_why, renewals = asyncio.run(main())
    assert said_why == why and ended is (why is not None)
    if why is None:
        assert renewals >= 2


def test_a_second_preview_replaces_the_first():
    from spectra.api import preview as preview_api

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            await _open_flare_preview(engine)
            first = engine.hold_now.id
            renderer = flare_preview_hold._held.process
            run = await av_sync_pattern.PatternDriver().start(duration_s=1.0, seed=3)
            flare_ended = await until(lambda: flare_preview_hold._snapshot is None)
            await asyncio.wait_for(renderer.wait(), 5.0)
            second = engine.hold_now.id
            # The flare page's next lap and heartbeat, while the flash runs.
            scene, kind = _scene_and_kind()
            next_lap = await flare_preview_hold.open_hold(scene, kind, 1.0, heartbeat_timeout_s=15.0)
            heartbeat = await preview_api.heartbeat_preview()
            assert await until(lambda: run.done, timeout_s=5.0)
            return first, second, flare_ended, next_lap, heartbeat, run, engine
        finally:
            await _close(engine)

    first, second, flare_ended, next_lap, heartbeat, run, engine = asyncio.run(main())
    assert first != second and flare_ended
    assert (first, "a preview's hold replaced it") in [(h, why) for _at, h, why in engine.holds_ended]
    # The replaced preview does not take the lights back.
    said = {"expired": True, "reason": "engine_ended", "detail": "the AV Sync flash replaced it"}
    assert next_lap == {"held": False, **said}
    assert heartbeat == {"active": False, "remaining_s": 0.0, **said}
    assert [o.holder for o in _holds(engine, m.OpenHold)] == ["preview", "preview"]
    assert not run.aborted


def test_a_scene_fired_by_hand_during_a_preview_is_refused_with_the_reason():
    from spectra.api import scenes as scenes_api

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            await _open_flare_preview(engine)
            scene, _kind = _scene_and_kind()
            scene_store.save(scene)
            with pytest.raises(HTTPException) as refused:
                await scenes_api.fire_scene(scene.id, scenes_api.FireRequest(dry_run=False))
            return refused.value, engine
        finally:
            await _close(engine)

    refused, engine = asyncio.run(main())
    assert refused.status_code == 409
    assert refused.detail == "A preview holds the lights; its hold ends in at most 180 s."
    assert engine.writes() == []


# ── the colour preview ──────────────────────────────────────────────────────

def test_the_colour_preview_holds_its_lights_and_ends_the_hold_on_release():
    async def main():
        # A colour set writes an effect's `gradient`; Gradient without roll or
        # modulation draws it as one steady colour.
        engine = await _showing_tv_mapper("gradient", {"gradient": "#0000ff"}).serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            started = await room_preview.start(_colour_card(), hold=False)
            drawn = await until(lambda: engine.hold_now is not None and engine.hold_now.pictures
                                == {"tv-strip": [[128, 0, 0]] * 3}, timeout_s=5.0)
            released = await room_preview.release()
            return started, drawn, released, engine
        finally:
            await _close(engine)

    started, drawn, released, engine = asyncio.run(main())
    assert started["applied"] and started["virtuals"] == ["tv-mapper"] and drawn
    assert _holds(engine, m.OpenHold) == [m.OpenHold("preview", ["tv-strip"],
                                                     seconds=room_preview.TAP_HOLD_S,
                                                     lease_s=15.0)]
    assert released == {"reverted": True}
    assert len(_holds(engine, m.EndHold)) == 1 and engine.hold_now is None
    assert engine.writes() == []


# ── a light changed on the new system ───────────────────────────────────────
# The ask: "While the new engine holds the lights, a preview names its
# lights, counts their pixels and lays out its groups as the engine's own
# light settings do, so a light changed on the new system's Devices page
# still previews." Here the engine's settings have the TV strip at five
# pixels and a deck rail added to its group, while this process's stored fx
# config still has the strip at three and no deck rail.

def _a_strip_lengthened_and_a_rail_added_on_the_engine(engine: StandIn) -> StandIn:
    engine.pixels.update({"tv-strip": 5, "deck-rail": 2})
    for light, pixels in (("tv-strip", 5), ("deck-rail", 2)):
        engine.lights[light] = {**_device(light, "wled", pixels), "name": light,
                                "virtuals": ["tv-mapper"]}
    engine.light_groups["tv-mapper"] = {
        "config": {"name": "tv-mapper", "mapping": "span", "rows": 1},
        "segments": [["tv-strip", 0, 4, False], ["deck-rail", 0, 1, False]]}
    return engine


def test_the_colour_preview_lays_out_its_lights_as_the_engine_settings_do():
    async def main():
        engine = _a_strip_lengthened_and_a_rail_added_on_the_engine(
            _showing_tv_mapper("gradient", {"gradient": "#0000ff"}))
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            await room_preview.start(_colour_card(), hold=False)
            # The strip at the house's half level; the rail the engine's
            # status says nothing of, at full.
            drawn = await until(lambda: engine.hold_now is not None and engine.hold_now.pictures
                                == {"tv-strip": [[128, 0, 0]] * 5,
                                    "deck-rail": [[255, 0, 0]] * 2}, timeout_s=5.0)
            await room_preview.release()
            return drawn, engine
        finally:
            await _close(engine)

    drawn, engine = asyncio.run(main())
    assert drawn
    assert [sorted(hold.lights) for hold in _holds(engine, m.OpenHold)] == [
        ["deck-rail", "tv-strip"]]


def test_the_av_sync_flash_holds_the_lights_as_the_engine_settings_do():
    async def main():
        engine = await _a_strip_lengthened_and_a_rail_added_on_the_engine(StandIn()).serve()
        try:
            await _the_other_engine_holds_the_lights(engine)
            run = await av_sync_pattern.PatternDriver().start(duration_s=1.0, seed=7)
            assert await until(lambda: run.done, timeout_s=5.0)
            return engine
        finally:
            await _close(engine)

    engine = asyncio.run(main())
    assert [sorted(hold.lights) for hold in _holds(engine, m.OpenHold)] == [
        ["crystal-mapper", "deck-rail", "porch-rail", "tv-strip"]]
    lit = [draw.pictures for draw in _holds(engine, m.DrawHold) if draw.pictures]
    assert lit and all({light: len(picture) for light, picture in pictures.items()}
                       == {"crystal-mapper": 4, "deck-rail": 2, "porch-rail": 2, "tv-strip": 5}
                       for pictures in lit)


@pytest.mark.parametrize("segments", [
    [[]], [["tv-strip"]], [["tv-strip", 0, 4, False], [7, 0, 1, False]], {"tv-strip": 1},
    # The review of #684: pixel places that are not numbers passed the check.
    [["tv-strip", "0", 4, False]], [["tv-strip", 0, "4", False]],
])
def test_a_segment_the_preview_cannot_read_refuses_it_before_any_hold(segments):
    """The review of #682, finding 1: a malformed segment in the engine's
    answer left the preview as an IndexError, a 500 on the page."""
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.light_groups["tv-mapper"] = {"config": {"name": "tv-mapper"},
                                            "segments": segments}
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            refusals = []
            for start in (lambda: room_preview.start(_colour_card(), hold=False),
                          lambda: av_sync_pattern.PatternDriver().start(duration_s=1.0)):
                with pytest.raises(engine_hold.HoldRefused) as refused:
                    await start()
                refusals.append(str(refused.value))
            return refusals, engine
        finally:
            await _close(engine)

    refusals, engine = asyncio.run(main())
    assert refusals == ["The new engine gave its light group tv-mapper a segment that "
                        "cannot be read, so this preview cannot be drawn."] * 2
    assert _holds(engine, m.OpenHold) == []


def test_a_preview_of_a_group_the_new_engine_does_not_have_says_so():
    """The review of #682, finding 2: a group renamed on the new system was
    refused with "The house has every light ... off or lent"."""
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            engine.light_groups["shelf"] = engine.light_groups.pop("tv-mapper")
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await room_preview.start(_colour_card(), hold=False)
            return str(refused.value), engine
        finally:
            await _close(engine)

    refusal, engine = asyncio.run(main())
    assert refusal == ("The new engine has no light group named tv-mapper, so this "
                       "preview cannot be drawn.")
    assert _holds(engine, m.OpenHold) == []


def test_a_group_the_new_engine_lacks_among_others_is_logged(caplog):
    """The review of #684, finding 3: a preview of several groups was drawn
    without the one the engine did not have, and nothing said so."""
    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            with caplog.at_level(logging.INFO, logger=held_preview.__name__):
                held = await held_preview.start("the colour preview",
                                                ["tv-mapper", "shelf"])
            await held.end()
        finally:
            await _close(engine)

    asyncio.run(main())
    assert [r.getMessage() for r in caplog.records if r.name == held_preview.__name__] == [
        "the colour preview is drawn without shelf: the new engine has no light group of that name"]


# ── a first picture that fails ──────────────────────────────────────────────
# The review of this change, finding 2: when the first picture of a preview
# fails, its hold is released, in the colour preview and in every other.

def _first_picture_fails(monkeypatch) -> list:
    failed = []

    async def apply(self, writes, **how):
        failed.append(self)
        raise engine_hold.HoldRefused("The preview renderer has stopped.")

    monkeypatch.setattr(held_preview.HeldPreview, "apply", apply)
    return failed


def test_a_colour_preview_whose_first_picture_fails_ends_its_hold(monkeypatch):
    failed = _first_picture_fails(monkeypatch)

    async def main():
        engine = await _showing_tv_mapper("gradient", {"gradient": "#0000ff"}).serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await room_preview.start(_colour_card(), hold=False)
            # Read before the test's own cleanup ends what is left open.
            return (str(refused.value), len(_holds(engine, m.EndHold)), engine.hold_now,
                    engine_hold.current(), room_preview.active(), engine)
        finally:
            await _close(engine)

    said, ends, standing, current, active, engine = asyncio.run(main())
    assert said == "The preview renderer has stopped."
    assert len(_holds(engine, m.OpenHold)) == 1
    assert ends == 1 and standing is None and current is None and not active
    assert failed[0].process.returncode is not None


def test_a_flare_preview_whose_first_picture_fails_ends_its_hold(monkeypatch):
    """The transition and drop previews open their hold on the same path."""
    failed = _first_picture_fails(monkeypatch)

    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            with pytest.raises(engine_hold.HoldRefused) as refused:
                await _open_flare_preview(engine)
            # Read before the test's own cleanup ends what is left open.
            return (str(refused.value), len(_holds(engine, m.EndHold)), engine.hold_now,
                    engine_hold.current(), flare_preview_hold._held, engine)
        finally:
            await _close(engine)

    said, ends, standing, current, session, engine = asyncio.run(main())
    assert said == "The preview renderer has stopped."
    assert len(_holds(engine, m.OpenHold)) == 1
    assert ends == 1 and standing is None and current is None and session is None
    assert not flare_preview_hold.active() and failed[0].process.returncode is not None


def test_a_first_picture_the_engine_refuses_ends_the_hold():
    """A draw the engine refuses as invalid leaves its hold standing on the
    engine until the hold's lease runs out (15 s), unless the preview ends
    it. The colour preview draws from its renderer; the AV Sync flash draws
    itself, and its first draw is a black picture."""
    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.refusing["draw-hold"] = m.Refusal(
            "invalid", "the picture of tv-strip has 4 pixels, and the light 3")
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            await room_preview.start(_colour_card(), hold=True)
            process = room_preview._held.process
            colour_ended = await until(lambda: engine.hold_now is None, timeout_s=5.0)
            await asyncio.wait_for(process.wait(), 5.0)
            run = await av_sync_pattern.PatternDriver().start(duration_s=1.0, seed=7)
            flash_ended = await until(lambda: run.done and engine.hold_now is None,
                                      timeout_s=5.0)
            return colour_ended, flash_ended, run, engine
        finally:
            await _close(engine)

    colour_ended, flash_ended, run, engine = asyncio.run(main())
    assert colour_ended and flash_ended
    opened = [r.hold for r in _holds(engine, m.DrawHold)]
    ended = [r.hold for r in _holds(engine, m.EndHold)]
    assert len(_holds(engine, m.OpenHold)) == 2 and ended == list(dict.fromkeys(opened))
    assert not room_preview.active() and engine_hold.current() is None
    assert run.aborted and run.stopped_because == (
        "The picture of tv-strip has 4 pixels, and the light 3.")


def test_a_picture_the_engine_refuses_as_lapsed_ends_the_preview_without_ending_the_hold_again():
    """The engine's own answer when a hold ends while its picture is on the
    way: the hold is already gone, so the preview says why and sends no
    EndHold for it."""
    lapsed = "the hold ended before the picture left: its time was up"

    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        engine.refusing["draw-hold"] = m.Refusal("lapsed", lapsed)
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            await room_preview.start(_colour_card(), hold=True)
            held = room_preview._held
            ended = await until(lambda: held.hold.ended is not None, timeout_s=5.0)
            await asyncio.wait_for(held.process.wait(), 5.0)
            return ended, held.hold.ended, len(_holds(engine, m.EndHold))
        finally:
            await _close(engine)

    ended, why, end_holds = asyncio.run(main())
    assert ended and why == lapsed
    assert end_holds == 0


def test_a_renderer_that_fails_to_draw_ends_the_preview_with_its_reason(monkeypatch):
    """The second review of this change, finding N3: a failure in the
    renderer's drawing, here a level list one pixel short of its light,
    ends the preview with that failure as its reason, not only "its renderer
    stopped"."""
    async def short_levels(_engine, lights):
        return {light: [1.0] * (count - 1) for light, count in lights.items()}

    monkeypatch.setattr(engine_hold, "house_levels", short_levels)

    async def main():
        engine = _showing_tv_mapper("gradient", {"gradient": "#0000ff"})
        await engine.serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            assert await until(lambda: remote.group_settings("tv-mapper") is not None)
            await room_preview.start(_colour_card(), hold=True)
            held = room_preview._held
            await asyncio.wait_for(held.process.wait(), 10.0)
            assert await until(lambda: held.hold.ended is not None)
            return held.hold.ended, len(_holds(engine, m.EndHold)), engine.hold_now
        finally:
            await _close(engine)

    why, ended, standing = asyncio.run(main())
    assert why.startswith("the preview renderer failed: ")
    assert ended == 1 and standing is None


def test_the_renderer_says_nothing_to_a_closed_pipe_without_raising(monkeypatch):
    """The review of the merged change, nit N5: the renderer reports a
    failure from its except clauses, and a pipe Disco Lights has closed must
    not raise out of them."""
    read, write = os.pipe()
    os.close(read)
    pipe = os.fdopen(write, "w")
    monkeypatch.setattr(preview_renderer.sys, "stdout", pipe)
    try:
        preview_renderer._say({"ended": "the preview renderer failed: no pixels"})
    finally:
        monkeypatch.undo()
        with pytest.raises(BrokenPipeError):
            pipe.close()


def test_the_renderer_says_nothing_to_a_closed_stdout_without_raising(monkeypatch):
    """The review of #675, R4: a stdout already closed raises ValueError,
    not OSError."""
    read, write = os.pipe()
    pipe = os.fdopen(write, "w")
    pipe.close()
    os.close(read)
    monkeypatch.setattr(preview_renderer.sys, "stdout", pipe)
    preview_renderer._say({"ended": "the preview renderer failed: no pixels"})


def test_the_renderer_does_not_call_a_message_it_cannot_encode_unread():
    """The review of #684, finding 2: a circular message was logged as
    nothing reading it."""
    message: dict = {}
    message["ended"] = message
    with pytest.raises(ValueError, match="Circular"):
        preview_renderer._say(message)


def test_the_renderer_only_draws_on_the_engine_this_process_holds_the_lights_on():
    """The renderer connects where the hold's own connection reached, so a
    test's renderer reaches the stand-in and nothing else."""
    async def main():
        engine = await _showing_tv_mapper().serve()
        try:
            remote = await _the_other_engine_holds_the_lights(engine)
            await remote.get_hold(m.GetHold())
            return remote.holds_peer(), engine.port
        finally:
            await _close(engine)

    peer, port = asyncio.run(main())
    assert peer[:2] == (HOST, port)


def test_held_preview_lights_leave_out_a_dummy_device():
    layout = {"devices": [_device("crystal-mapper", "wled", 4),
                          _device("gap-crystal-mapper", "dummy", 2),
                          _device("tv-strip", "wled", 3)],
              "virtuals": [_virtual("crystal-mapper", [["crystal-mapper", 0, 1, False],
                                                       ["gap-crystal-mapper", 0, 1, False],
                                                       ["crystal-mapper", 2, 3, False]]),
                           _virtual("tv-mapper", [["tv-strip", 0, 2, False]])]}
    assert held_preview.lights_for(layout, ["crystal-mapper"]) == {"crystal-mapper": 4}
