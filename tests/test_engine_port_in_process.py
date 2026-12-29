"""InProcessEngine: the engine port over today's in-process calls.

Intent: "Add InProcessEngine, which implements the port over today's
calls" (docs/agents/engine-port.md), with each write landing through the
same seam Spectra uses today and each refusal coming back as a reply
instead of an exception. The planned-write tests carry the review rules
for timing collected for this port: a planned write names its song and is
refused for another song; before it lands, its scene must still show; a
mark fires once; a moment already past lands late rather than never.

Offline throughout: a headless fx host in tmp_path, a tmp ownership
record, isolated category and settings files. Nothing here reaches a real
light, the live services or the network.
"""
from __future__ import annotations

import asyncio
import base64
import json

import numpy as np
import pytest

from fx import background_fade, device_output, headless, pulse_modulation, virtual_gain_mask
from fx import light_ownership as lo
from fx.host import FxHost
from spectra import config, engine_port
from spectra.engine_port import messages as m
from spectra.engine_port import port
from spectra.engine_port.in_process import InProcessEngine
from spectra.services import device_console, fx_seam, room_controls

GROUP = headless.DEFAULT_VIRTUAL_ID
SONG = "spotify:track:4uLU6hMCjMI75M1A2tKUQC"


@pytest.fixture(autouse=True)
def _isolated_engine_state(tmp_path, monkeypatch):
    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    fade_default = background_fade.default_s()
    yield
    device_output.clear_all()
    device_output.clear_withheld()
    device_output.set_scale_provider(None)
    device_output.suspend(False)
    pulse_modulation.clear(None)
    pulse_modulation.suspend(False)
    background_fade.set_default_s(fade_default)
    virtual_gain_mask.clear()


def _own(owner: str = lo.SPECTRA) -> None:
    lo._save(lo.OwnershipRecord(owner=owner))


async def _headless_host(tmp_path) -> FxHost:
    from fx import facade
    config_dir = str(tmp_path / "fx")
    headless.write_headless_config(
        config_dir, initial_effect={"type": "singleColor",
                                    "config": {"color": "#000080", "brightness": 0.9}})
    headless.silence_audio()
    host = FxHost(config_dir)
    host.audio = headless.SyntheticAudioSource()
    await host.start()
    facade.set_host(host)
    return host


async def _stop(host: FxHost) -> None:
    from fx import facade
    facade.set_host(None)
    await host.shutdown()


async def _rendered(check, timeout_s: float = 10.0) -> bool:
    """Whether `check` holds within `timeout_s` of render frames."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not check():
        if loop.time() > deadline:
            return False
        await asyncio.sleep(0.02)
    return True


class _SteadyClock:
    """A steady clock the planned-write tests move by hand: the engine's
    wait advances it, so a planned write lands exactly when due."""

    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_the_in_process_engine_is_an_engine_port():
    assert isinstance(InProcessEngine(), port.EnginePort)


# ── base writes land through today's seams ──────────────────────────────────

def test_set_effects_switches_a_group_through_the_scene_fire_seam(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own()
        try:
            reply = await port.send(InProcessEngine(), m.SetEffects(
                writes=[m.GroupWrite(GROUP, "power", {"gradient": "#00ff00",
                                                      "brightness": 0.7})],
                transition_ms=400))
            assert reply == m.WriteResult(ok=True)
            assert host.virtuals.get(GROUP).active_effect.type == "power"
        finally:
            await _stop(host)

    asyncio.run(main())


def test_set_effects_on_a_released_room_is_refused_and_lands_nothing(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own(lo.RELEASED)
        try:
            reply = await InProcessEngine().set_effects(m.SetEffects(
                writes=[m.GroupWrite(GROUP, "power", {"gradient": "#00ff00"})]))
            assert not reply.ok and reply.refusal.code == "released"
            assert host.virtuals.get(GROUP).active_effect.type == "singleColor"
        finally:
            await _stop(host)

    asyncio.run(main())


def test_a_transient_activation_runs_live_but_stays_stored_off(tmp_path):
    def stored_active():
        stored = json.loads((tmp_path / "fx" / "config.json").read_text())
        return [v.get("active") for v in stored["virtuals"] if v["id"] == GROUP]

    async def main():
        host = await _headless_host(tmp_path)
        _own()
        engine = InProcessEngine()
        try:
            assert (await engine.set_group_active(m.SetGroupActive(GROUP, False))).ok
            assert host.virtuals.get(GROUP).active is False
            assert stored_active() == [False]

            assert (await engine.set_group_active(
                m.SetGroupActive(GROUP, True, persist=False))).ok
            assert host.virtuals.get(GROUP).active is True
            assert stored_active() == [False]

            assert (await engine.set_group_active(m.SetGroupActive(GROUP, True))).ok
            assert stored_active() == [True]
        finally:
            await _stop(host)

    asyncio.run(main())


def test_create_effect_puts_a_new_effect_on_the_group(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own()
        try:
            reply = await InProcessEngine().create_effect(
                m.CreateEffect(GROUP, "power", {"gradient": "#00ff00"}))
            assert reply.ok
            assert host.virtuals.get(GROUP).active_effect.type == "power"
        finally:
            await _stop(host)

    asyncio.run(main())


def test_set_effects_rides_its_own_background_fade(monkeypatch):
    from spectra.services import fx_seam
    seen = []

    async def apply_writes(writes, *, transition_ms=0, cut=False, program=None):
        seen.append(background_fade.duration_s())

    monkeypatch.setattr(fx_seam, "apply_writes", apply_writes)
    background_fade.set_default_s(1.0)
    reply = asyncio.run(InProcessEngine().set_effects(m.SetEffects(
        writes=[m.GroupWrite(GROUP, "power", {})], background_fade_s=3.5)))
    assert reply.ok and seen == [3.5]
    assert background_fade.duration_s() == 1.0


def test_move_settings_changes_only_the_setting_it_names(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own()
        try:
            reply = await InProcessEngine().move_settings(m.MoveSettings(
                GROUP, "singleColor", {"brightness": 0.4}))
            assert reply.ok
            effect = host.virtuals.get(GROUP).active_effect
            # A jump is a 1 ms tween: it lands on the next rendered frame.
            assert await _rendered(lambda: effect.config["brightness"] == pytest.approx(0.4))
            assert effect.config["color"] == "#000080"
        finally:
            await _stop(host)

    asyncio.run(main())


@pytest.mark.parametrize("message", [
    m.MoveSettings(GROUP, "singleColor", {"brightness": 0.8}),
    m.MoveSettings(GROUP, "singleColor", {"brightness": 0.8}, glide_ms=100),
    m.TellValues(GROUP, "singleColor", {"brightness": 0.8}),
], ids=["jump", "glide", "told"])
def test_a_settings_write_is_scaled_by_the_room_brightness(tmp_path, monkeypatch, message):
    """Intent: the port "writes through a private call that skips room
    brightness scaling" (review of the engine port); it must dim as the
    executor's own glide and jump do."""
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=0.5))

    async def main():
        host = await _headless_host(tmp_path)
        _own()
        try:
            assert (await port.send(InProcessEngine(), message)).ok
            effect = host.virtuals.get(GROUP).active_effect
            assert await _rendered(lambda: effect.config["brightness"] == pytest.approx(0.4))
        finally:
            await _stop(host)

    asyncio.run(main())


def test_a_settings_move_with_no_live_stack_is_refused_not_dropped():
    reply = asyncio.run(InProcessEngine().tell_values(m.TellValues(
        GROUP, "pulse", {"energy": 0.6})))
    assert not reply.ok and reply.refusal.code == "not-ready"


def test_output_state_level_and_flash_land_on_the_per_light_layer():
    engine = InProcessEngine()

    async def main():
        await engine.set_output_state(m.SetOutputState(["lamp-1"], "steady",
                                                       color=[200, 100, 40]))
        await engine.set_level(m.SetLevel(["lamp-1"], 0.5))
        await engine.flash(m.Flash(["strip-2"], [255, 255, 255], 1.0, 0.05, 0.1, 0.4))

    asyncio.run(main())
    snap = device_output.snapshot()
    assert snap["lamp-1"]["state"] == "steady"
    assert snap["lamp-1"]["color"] == [200.0, 100.0, 40.0]
    assert snap["lamp-1"]["level_target"] == 0.5
    assert snap["strip-2"]["flashing"] is True
    asyncio.run(engine.clear_output(m.ClearOutput(lights=["lamp-1"])))
    assert set(device_output.snapshot()) == {"strip-2"}

    device_output.set_withheld({"lamp-3": "house off"})
    asyncio.run(engine.clear_output(m.ClearOutput()))
    assert device_output.snapshot() == {}
    assert device_output.withheld() == {"lamp-3": "house off"}
    asyncio.run(engine.clear_output(m.ClearOutput(withheld=True)))
    assert device_output.withheld() == {}


def test_a_steady_scale_map_scales_steady_colours_as_they_render():
    engine = InProcessEngine()
    frame = np.zeros((4, 3))

    async def main():
        await engine.set_output_state(m.SetOutputState(["lamp-1", "lamp-2"], "steady",
                                                       color=[200, 100, 40]))
        await engine.set_steady_scale(m.SetSteadyScale({"lamp-1": 0.5}, default=0.8))

    asyncio.run(main())
    assert device_output.apply("lamp-1", frame)[0].tolist() == [100.0, 50.0, 20.0]
    assert device_output.apply("lamp-2", frame)[0].tolist() == [160.0, 80.0, 32.0]
    asyncio.run(engine.set_steady_scale(m.SetSteadyScale({})))
    assert device_output.apply("lamp-1", frame)[0].tolist() == [200.0, 100.0, 40.0]


def test_pulse_changes_and_their_suspension():
    engine = InProcessEngine()
    asyncio.run(engine.set_pulse_mod(m.SetPulseMod("singles", 0.3, 0.1, 0.9)))
    assert pulse_modulation.snapshot()["singles"] == {"reactivity": 0.3,
                                                       "floor": 0.1, "ceiling": 0.9}
    asyncio.run(engine.set_suspension(m.SetSuspension(True, groups=["singles"])))
    assert pulse_modulation.get("singles") is None
    asyncio.run(engine.set_suspension(m.SetSuspension(False)))
    assert pulse_modulation.get("singles") is not None
    asyncio.run(engine.clear_pulse_mods(m.ClearPulseMods()))
    assert pulse_modulation.snapshot() == {}


def test_the_default_background_fade_is_set():
    asyncio.run(InProcessEngine().set_background_fade(m.SetBackgroundFade(2.5)))
    assert background_fade.default_s() == 2.5


def test_gain_masks_replace_the_whole_set_and_an_empty_map_removes_them():
    engine = InProcessEngine()
    asyncio.run(engine.set_gain_masks(m.SetGainMasks(
        {"strips": [1.0, 0.75, 0.5], "crystal-mapper": [0.25] * 4})))
    assert virtual_gain_mask.mask_for("strips").tolist() == [1.0, 0.75, 0.5]
    assert virtual_gain_mask.lengths() == {"strips": 3, "crystal-mapper": 4}

    asyncio.run(engine.set_gain_masks(m.SetGainMasks({"strips": [0.5, 0.5, 0.5]})))
    assert virtual_gain_mask.lengths() == {"strips": 3}
    status = asyncio.run(engine.get_status(m.GetStatus()))
    assert status.gain_masks["lengths"] == {"strips": 3}

    asyncio.run(engine.set_gain_masks(m.SetGainMasks({})))
    assert virtual_gain_mask.mask_for("strips") is None


# ── planned writes ──────────────────────────────────────────────────────────

def test_a_planned_write_lands_when_due_and_not_before():
    clock = _SteadyClock(5123.0)
    engine = InProcessEngine(clock=clock, sleep=clock.sleep)

    async def main():
        reply = await engine.set_level(m.SetLevel(
            ["lamp-1"], 0.25, timing=m.Timing(song=SONG, delay_ms=250)))
        assert reply == m.WriteResult(ok=True, due_steady_s=5123.25)
        assert device_output.target("lamp-1") is None
        assert await engine.wait_planned() == [m.WriteResult(ok=True)]
        assert clock.now == 5123.25

    asyncio.run(main())
    assert device_output.snapshot()["lamp-1"]["level_target"] == 0.25


def test_a_moment_already_past_lands_late_rather_than_never():
    clock = _SteadyClock(5123.0)
    engine = InProcessEngine(clock=clock, sleep=clock.sleep)

    async def main():
        reply = await engine.set_level(m.SetLevel(
            ["lamp-1"], 0.25, timing=m.Timing(song=SONG, at_steady_s=5122.0)))
        assert reply.ok and reply.due_steady_s == 5122.0
        assert await engine.wait_planned() == [m.WriteResult(ok=True)]

    asyncio.run(main())
    assert device_output.snapshot()["lamp-1"]["level_target"] == 0.25


def test_a_planned_write_for_another_song_is_refused_on_arrival():
    engine = InProcessEngine()

    async def main():
        await engine.now_playing(m.NowPlaying(song=SONG, scene="STAR"))
        reply = await engine.set_level(m.SetLevel(
            ["lamp-1"], 0.25, timing=m.Timing(song="spotify:track:other", delay_ms=0)))
        assert not reply.ok and reply.refusal.code == "other-song"
        await engine.now_playing(m.NowPlaying(song=None))
        reply = await engine.set_level(m.SetLevel(
            ["lamp-1"], 0.25, timing=m.Timing(song=SONG, delay_ms=0)))
        assert not reply.ok and reply.refusal.code == "other-song"

    asyncio.run(main())
    assert device_output.target("lamp-1") is None


def test_a_planned_write_whose_scene_has_gone_is_refused_at_its_moment():
    clock = _SteadyClock(5123.0)
    engine = InProcessEngine(clock=clock, sleep=clock.sleep)

    async def main():
        await engine.now_playing(m.NowPlaying(song=SONG, scene="STAR"))
        reply = await engine.flash(m.Flash(
            ["strip-2"], [255, 255, 255], 1.0, 0.05, 0.1, 0.4,
            timing=m.Timing(song=SONG, delay_ms=400, scene="STAR", mark="drop-1")))
        assert reply.ok
        await engine.now_playing(m.NowPlaying(song=SONG, scene="Fish"))
        [landed] = await engine.wait_planned()
        assert not landed.ok and landed.refusal.code == "scene-gone"
        status = await engine.get_status(m.GetStatus())
        assert [(r["code"], r["mark"], r["due_steady_s"])
                for r in status.recent_refusals] == [("scene-gone", "drop-1", 5123.4)]

    asyncio.run(main())
    assert device_output.target("strip-2") is None


def test_a_planned_write_is_kept_for_a_switch_once_it_lands():
    """From the review of pull request 661 (finding 6): the state the other
    engine starts from at a switch holds a planned write today's engine has
    landed, untimed, from the moment it landed, and not one refused at its
    moment."""
    clock = _SteadyClock(5123.0)
    engine = InProcessEngine(clock=clock, sleep=clock.sleep)
    kept: list = []
    engine.taken = lambda msg, written=None, direct=False: kept.append(msg)
    star = m.NowPlaying(song=SONG, scene="STAR")
    fish = m.NowPlaying(song=SONG, scene="Fish")

    def cue(level: float) -> m.SetLevel:
        return m.SetLevel(["lamp-1"], level, timing=m.Timing(
            song=SONG, delay_ms=400, scene="STAR"))

    async def main():
        await engine.now_playing(star)
        assert (await engine.set_level(cue(0.25))).ok
        waiting = list(kept)
        assert await engine.wait_planned() == [m.WriteResult(ok=True)]
        assert (await engine.set_level(cue(0.9))).ok
        await engine.now_playing(fish)
        [refused] = await engine.wait_planned()
        return waiting, refused

    waiting, refused = asyncio.run(main())
    assert waiting == [star]
    assert refused.refusal.code == "scene-gone"
    assert kept == [star, m.SetLevel(["lamp-1"], 0.25), fish]


def test_a_mark_fires_once():
    engine = InProcessEngine()

    async def main():
        timing = m.Timing(song=SONG, delay_ms=0, mark="drop-1")
        first = await engine.set_level(m.SetLevel(["lamp-1"], 0.25, timing=timing))
        again = await engine.set_level(m.SetLevel(["lamp-1"], 0.9, timing=timing))
        assert first.ok
        assert not again.ok and again.refusal.code == "repeat-mark"
        await engine.wait_planned()

    asyncio.run(main())
    assert device_output.snapshot()["lamp-1"]["level_target"] == 0.25


def test_a_planned_write_that_did_not_land_leaves_its_mark_free():
    """Intent: "a planned write spends its mark before it lands" (review of
    the engine port); only a landed write spends it."""
    clock = _SteadyClock(5123.0)
    engine = InProcessEngine(clock=clock, sleep=clock.sleep)

    def cue(level: float, scene: str) -> m.SetLevel:
        return m.SetLevel(["lamp-1"], level, timing=m.Timing(
            song=SONG, delay_ms=400, scene=scene, mark="drop-1"))

    async def main():
        await engine.now_playing(m.NowPlaying(song=SONG, scene="STAR"))
        assert (await engine.set_level(cue(0.9, "STAR"))).ok
        waiting = await engine.set_level(cue(0.9, "STAR"))
        assert waiting.refusal.code == "repeat-mark"
        await engine.close()                         # cancelled before it ran
        assert (await engine.set_level(cue(0.9, "STAR"))).ok
        await engine.now_playing(m.NowPlaying(song=SONG, scene="Fish"))
        [refused] = await engine.wait_planned()      # refused at its moment
        assert refused.refusal.code == "scene-gone"
        assert (await engine.set_level(cue(0.25, "Fish"))).ok
        await engine.wait_planned()
        spent = await engine.set_level(cue(0.9, "Fish"))
        assert spent.refusal.code == "repeat-mark"

    asyncio.run(main())
    assert device_output.snapshot()["lamp-1"]["level_target"] == 0.25


# ── immediate reads ─────────────────────────────────────────────────────────

def test_immediate_reads_answer_from_the_running_engine(tmp_path, monkeypatch):
    """Intent: "route every read the catalogue lists ... through EnginePort,
    with no behaviour change": who holds the lights, the groups of the light
    list and what is running."""
    from fx import device_model
    from spectra.services.live_host import live

    categories = tmp_path / "device_categories.json"
    categories.write_text(json.dumps({"c1": {
        "id": "c1", "name": "Strips", "parent_id": None,
        "virtuals": [GROUP], "effects": [], "sort_order": 1, "role": None}}))
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", categories)

    async def main():
        engine = InProcessEngine()
        assert engine.running_effects() is None and engine.running_lights() is None
        host = await _headless_host(tmp_path)
        _own()
        monkeypatch.setattr(live, "host", host)
        try:
            assert engine.owner() == "spectra"
            assert engine.ownership_record()["owner"] == "spectra"
            assert engine.begin_refusal(lo.SPECTRA) == "spectra already owns the lights"
            assert engine.all_groups() == [GROUP]
            assert engine.category_groups("Strips") == [GROUP]
            assert engine.resolve_groups([], ["Strips"], []) == [GROUP]
            assert engine.running_effects()[GROUP] == "singleColor"
        finally:
            await _stop(host)

    asyncio.run(main())


def test_the_ports_owner_names_are_the_records_own():
    """Intent: a caller off the import list compares the owner with the
    port's names, so they must be the ones the record writes."""
    assert (m.OWNER_SPECTRA, m.OWNER_HANDING_OVER, m.OWNER_RELEASED) == (
        lo.SPECTRA, lo.HANDING_OVER, lo.RELEASED)


# ── take, recover and settings ──────────────────────────────────────────────

def test_a_take_while_the_handover_latch_is_off_is_refused_before_anything_moves(
        monkeypatch):
    monkeypatch.delenv("SPECTRA_HANDOVER_ARMED", raising=False)
    _own(lo.RELEASED)
    reply = asyncio.run(InProcessEngine().take(m.Take()))
    assert not reply.ok and reply.refusal.code == "not-armed"
    assert reply.ownership.owner == lo.RELEASED
    assert lo.load().owner == lo.RELEASED


def test_recovering_a_stale_handover_lands_it_back_at_its_from_owner():
    lo._save(lo.OwnershipRecord(owner=lo.HANDING_OVER, handover=lo.Handover(
        from_world=lo.RELEASED, to_world=lo.SPECTRA, step=lo.STEP_ACTIVATING,
        started_at=1.0, token="t")))
    reply = asyncio.run(InProcessEngine().recover_handover(m.RecoverHandover()))
    assert reply.ok and reply.changed
    assert reply.ownership.owner == lo.RELEASED and reply.ownership.handover is None


def test_group_categories_are_set_through_the_devices_page_functions(tmp_path, monkeypatch):
    from fx import device_model
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "SPECTRA_STORAGE", tmp_path)
    monkeypatch.setattr(scfg, "FX_LIVE_CONFIG_DIR", tmp_path / "fx-live")
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")
    device_model.CATEGORIES_FILE.write_text(json.dumps({
        "cat-strips": {"id": "cat-strips", "name": "Strips", "parent_id": None,
                       "virtuals": [], "effects": [], "sort_order": 0, "role": None}}))
    device_model.refresh()
    engine = InProcessEngine()
    try:
        done = asyncio.run(engine.set_group_categories(
            m.SetGroupCategories("strip-2", ["Strips"])))
        assert done.ok and done.result["categories"] == ["Strips"]
        refused = asyncio.run(engine.set_group_categories(
            m.SetGroupCategories("strip-2", ["Strip"])))
        assert not refused.ok and refused.refusal.code == "invalid"
        assert "Strip" in refused.refusal.detail
    finally:
        device_model.refresh()


# ── the direct write face, for callers inside this process ──────────────────
#
# Intent: "no behaviour change". A caller that moved onto the port meets the
# same exception it met calling today's function, where a transport's caller
# gets a reply.

def test_a_direct_write_on_a_released_room_raises_as_the_seam_does(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own(lo.RELEASED)
        try:
            with pytest.raises(fx_seam.RoomReleased):
                await InProcessEngine().apply(m.SetEffects(
                    writes=[m.GroupWrite(GROUP, "power", {"gradient": "#00ff00"})]))
            assert host.virtuals.get(GROUP).active_effect.type == "singleColor"
        finally:
            await _stop(host)

    asyncio.run(main())


def test_a_direct_settings_call_raises_the_devices_pages_own_error(tmp_path, monkeypatch):
    from fx import device_model
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")
    device_model.CATEGORIES_FILE.write_text(json.dumps({
        "cat-strips": {"id": "cat-strips", "name": "Strips", "parent_id": None,
                       "virtuals": [], "effects": [], "sort_order": 0, "role": None}}))
    device_model.refresh()
    try:
        with pytest.raises(device_console.DeviceOpError, match="Chandelier"):
            InProcessEngine().apply_now(m.DeleteCategory("Chandelier"))
    finally:
        device_model.refresh()


def test_reset_gives_the_next_caller_an_engine_that_was_told_nothing():
    """Intent: review of pull request 621, N4 (the engine singleton has a
    reset for tests)."""
    def planned_for_another_song():
        return engine_port.light_engine().set_level(m.SetLevel(
            ["strip-2"], 1.0,
            timing=m.Timing(delay_ms=0, song="spotify:track:other")))

    async def told_then_asked():
        await engine_port.light_engine().now_playing(m.NowPlaying(song=SONG))
        return await planned_for_another_song()

    refused = asyncio.run(told_then_asked())
    assert refused.refusal.code == "other-song"
    engine_port.reset_light_engine()
    assert asyncio.run(planned_for_another_song()).ok


# ── reads and feeds carry plain values only ─────────────────────────────────

def test_status_groups_and_catalogue_read_the_running_engine_as_plain_messages(tmp_path):
    async def main():
        host = await _headless_host(tmp_path)
        _own()
        engine = InProcessEngine()
        try:
            await engine.set_level(m.SetLevel(["lamp-1"], 0.5))
            groups = await engine.get_groups(m.GetGroups([GROUP]))
            status = await engine.get_status(m.GetStatus())
            catalogue = await engine.get_catalogue(m.GetCatalogue())
        finally:
            await _stop(host)
        return groups, status, catalogue

    groups, status, catalogue = asyncio.run(main())
    assert groups.ok and groups.groups[GROUP]["effect"]["type"] == "singleColor"
    assert status.ownership.owner == lo.SPECTRA
    assert status.output["lamp-1"]["level_target"] == 0.5
    assert "power" in catalogue.effects
    assert "pulse" in catalogue.effect_sets["ONE_COLOUR_EFFECTS"]
    for reply in (groups, status, catalogue):
        assert m.decode(m.encode(reply)) == reply


def test_the_preview_feed_streams_a_groups_frames(tmp_path):
    from spectra.services.live_host import live

    async def main():
        host = await _headless_host(tmp_path)
        live.host = host
        try:
            feed = InProcessEngine().watch_preview(m.WatchPreview([GROUP]))
            frame = await asyncio.wait_for(feed.__anext__(), 10.0)
            await feed.aclose()
        finally:
            live.host = None
            await _stop(host)
        return frame

    frame = asyncio.run(main())
    # The headless config lays its 64 pixels out as an 8-row matrix.
    assert frame.group == GROUP and frame.rows == 8 and frame.pixels == 64
    assert len(base64.b64decode(frame.rgb_b64)) == 64 * 3


def test_the_sound_feed_is_the_reference_av_sync_reads():
    from fx.audio_ingest import AudioIngestHub
    from spectra.services.live_host import live
    rate = 44100
    # Five whole periods, so the block's mean square is exactly the sine's own.
    block = (0.25 * np.sin(2 * np.pi * 5 * np.arange(512) / 512)).astype(np.float32)

    async def main():
        hub = AudioIngestHub(sample_rate=rate)
        live.hub = hub
        try:
            feed = InProcessEngine().watch_sound(m.WatchSound())
            first = asyncio.ensure_future(feed.__anext__())
            await asyncio.sleep(0)
            hub.push(block, timestamp=5123.0)
            frame = await asyncio.wait_for(first, 5.0)
            await feed.aclose()
        finally:
            live.hub = None
        return frame

    frame = asyncio.run(main())
    assert frame.samples == 512
    assert frame.centre_steady_s == pytest.approx(5123.0 - 0.5 * 512 / rate)
    # A sine of amplitude 0.25 has a mean square of 0.25**2 / 2: -15.05 dB.
    assert frame.energy_db == pytest.approx(-15.05, abs=0.05)


# ── house looks ─────────────────────────────────────────────────────────────

def _look(scene: str, color_set: str, version: str, effect: str) -> m.Look:
    return m.Look(key=m.look_key(scene, color_set, 0.25), version=version,
                  scene=scene, color_set=color_set, energy=0.25,
                  writes=[m.GroupWrite("crystal-mapper", effect, {"brightness": 0.85})])


def test_the_engine_keeps_the_looks_it_is_sent_until_told_otherwise():
    engine = InProcessEngine()
    # House Star and House Fish in Night Light, by their stored ids
    star = _look("18a7dc94-b968-56fb-9267-e169c3f28036",
                 "b3f9093d-f653-546a-b224-614ad5b1fee5", "a1", "radial")
    fish = _look("3bf5672d-a233-5b06-9f37-01cf3f006d64",
                 "b3f9093d-f653-546a-b224-614ad5b1fee5", "b1", "fish")
    star_saved = m.Look.from_dict({**star.to_dict(), "version": "a2"})

    async def main():
        return (await engine.keep_looks(m.KeepLooks(looks=[star, fish], whole=True)),
                await engine.keep_looks(m.KeepLooks(looks=[star_saved], drop=[fish.key])),
                await engine.get_looks(m.GetLooks(keys=[fish.key, star.key])),
                await engine.keep_looks(m.KeepLooks(looks=[fish], whole=True)),
                await engine.get_looks(m.GetLooks()))

    first, saved, asked, whole, every = asyncio.run(main())
    assert first.versions == {star.key: "a1", fish.key: "b1"}
    assert saved.versions == {star.key: "a2"}
    assert asked.looks == (star_saved,)
    assert whole.versions == {fish.key: "b1"}
    assert every.looks == (fish,)
