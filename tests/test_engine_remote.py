"""RemoteEngine in Disco Lights: which engine a reach for the lights gets,
where the other engine is found, and what its writes carry.

Intent (the request this part was built to): "RemoteEngine implements
EnginePort over the new engine's socket. Disco Lights uses it while its
ownership record names engine, and its in-process engine then stays dark",
"Disco Lights reads the engine's address from its settings" with the
installed engine's port, 8739, as the default, and "RemoteEngine and the
mirror scale before sending, each value once ... prove it with a test at a
room brightness other than full". Being able "to flip back and forth
between old and new systems": the other engine's turn starts from the look
that is showing, whichever engine was last told it. The steady scale: "a
held colour there follows the room dimmer and a room effect's gain as it
does on today's engine", kept "so a turn start and a flip back resend it",
checked as "on the stand-in engine, a held colour with the dimmer below
full gets the same brightness as today's engine draws, also after a flip to
today's engine and back". The project's own rule: no test reaches a real
engine.

Every test runs against the recording stand-in (tests/engine_stand_in.py)
on a loopback port the system picks.
"""
from __future__ import annotations

import asyncio

import numpy as np
import pytest
from engine_stand_in import HOST, StandIn, alone_of_the_house_program, until

from fx import device_output, facade, headless
from fx import light_ownership as lo
from fx.host import FxHost
from spectra import config, engine_port
from spectra.engine_port import link, port, settings
from spectra.engine_port import messages as m
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.remote import RemoteEngine
from spectra.services import engine as music
from spectra.services import (engine_link, flare_preview_hold, house, live_host,
                              room_controls, room_effects, show_output)
from spectra.services.fx_executor import FacadeExecutor

GROUP = headless.DEFAULT_VIRTUAL_ID
LIGHT = headless.DEFAULT_DEVICE_ID
BLUE = {"type": "singleColor", "config": {"color": "#000080", "brightness": 0.9}}


def _record_names(owner: str) -> None:
    lo._save(lo.OwnershipRecord(owner=owner))


async def _headless_host(tmp_path) -> FxHost:
    config_dir = str(tmp_path / "fx")
    headless.write_headless_config(config_dir, initial_effect=BLUE)
    headless.silence_audio()
    host = FxHost(config_dir)
    host.audio = headless.SyntheticAudioSource()
    await host.start()
    facade.set_host(host)
    return host


@pytest.fixture
def song_playing(monkeypatch):
    """A song plays on one of the house's own players."""
    monkeypatch.setattr(house.deps, "playing", lambda: True)


@pytest.fixture(autouse=True)
def _music_program_starts_dark(monkeypatch):
    alone_of_the_house_program(monkeypatch.setattr)
    yield
    music.go_dark()
    engine_link.reset()


# ── where the other engine is ───────────────────────────────────────────────

def test_the_address_comes_from_the_settings_and_defaults_to_the_installed_port():
    assert settings.load() == settings.EngineLink("127.0.0.1", 8739, mirror=False)
    settings.save(address="127.0.0.1:9100")
    assert settings.load() == settings.EngineLink("127.0.0.1", 9100, mirror=False)
    assert settings.load().address == "127.0.0.1:9100"
    settings.save(mirror=True)
    assert settings.load() == settings.EngineLink("127.0.0.1", 9100, mirror=True)


@pytest.mark.parametrize("text, problem", [
    ("{not json", "Expecting property name"),
    ('{"address": "8739"}', 'address is "host:port", not \'8739\''),
    ('{"address": "127.0.0.1:0"}', 'address is "host:port", not \'127.0.0.1:0\''),
    ('{"mirror": "yes"}', "mirror is true or false, not 'yes'"),
    ("[]", "the file is not a JSON object"),
])
def test_a_settings_file_that_cannot_be_read_leaves_the_default_and_the_mirror_off(
        text, problem):
    config.ENGINE_LINK_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.ENGINE_LINK_FILE.write_text(text, encoding="utf-8")
    loaded = settings.load()
    assert (loaded.address, loaded.mirror) == ("127.0.0.1:8739", False)
    assert problem in loaded.problem
    assert type(engine_port.light_engine()) is InProcessEngine


def test_no_test_can_reach_an_installed_engine():
    """AGENTS.md: no live access from tests, ever. The default address is
    where an installed engine listens on the machine that runs the tests."""
    with pytest.raises(ConnectionRefusedError, match="only to a stand-in engine"):
        asyncio.run(link.open_tcp("127.0.0.1", 8739))


# ── which engine a reach for the lights gets ────────────────────────────────

def test_the_other_engine_is_used_while_the_record_names_it(tmp_path, song_playing):
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        host = await _headless_host(tmp_path)
        _record_names(lo.SPECTRA)
        try:
            ours = engine_port.light_engine()
            await asyncio.sleep(0.2)
            quiet = list(engine.records)
            _record_names(lo.ENGINE)
            theirs = engine_port.light_engine()
            assert await until(lambda: theirs.has_turn)
            await theirs.apply(m.SetEffects(writes=[m.GroupWrite(
                GROUP, "power", {"gradient": "#00ff00", "brightness": 0.7})]))
            assert await until(lambda: len(engine.writes()) == 1)
            running = host.virtuals.get(GROUP).active_effect.type
            _record_names(lo.SPECTRA)
            back = engine_port.light_engine()
            return ours, quiet, theirs, engine.writes(), running, back, theirs.connected
        finally:
            engine_port.close_links()
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    ours, quiet, theirs, written, running, back, still_connected = asyncio.run(main())
    assert type(ours) is InProcessEngine and quiet == []
    assert isinstance(theirs, RemoteEngine) and isinstance(theirs, port.EnginePort)
    assert written == [m.SetEffects(writes=[m.GroupWrite(
        GROUP, "power", {"gradient": "#00ff00", "brightness": 0.7})])]
    # The engine in this process stayed dark: its light group still runs
    # what it ran before.
    assert running == "singleColor"
    assert back is ours and still_connected is False


def test_a_status_read_while_the_record_names_the_other_engine_reaches_nothing(tmp_path, song_playing):
    """Intent: the review of pull request 661, finding 3. The status read must
    not let go of a light, open a connection or start a mirror: only a write
    reaches the other engine."""
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        host = await _headless_host(tmp_path)
        _record_names(lo.ENGINE)
        try:
            owner = engine_port.owner()
            facts = engine_port.engine_facts()
            await asyncio.sleep(0.2)
            return owner, facts, engine_port._let_go, engine_port._mirror, engine.writes()
        finally:
            engine_port.close_links()
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    owner, facts, let_go, mirror_port, written = asyncio.run(main())
    assert owner == lo.ENGINE
    assert facts["kind"] == "remote" and facts["connected"] is False
    assert let_go is False and mirror_port is None and written == []


def test_the_other_engine_starts_from_what_todays_engine_was_told_in_between(
        tmp_path, song_playing):
    """The other engine, today's engine, the other engine again: the state
    sent when the music show's turn starts there is what today's engine was
    last told, by each of its three ways in, and not the look the other
    engine showed before. Today's engine opens no connection to keep it."""
    green = m.SetEffects(writes=[m.GroupWrite(
        GROUP, "power", {"gradient": "#00ff00", "brightness": 0.7})])

    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        host = await _headless_host(tmp_path)
        _record_names(lo.ENGINE)
        try:
            theirs = engine_port.light_engine()
            assert await until(lambda: theirs.has_turn)
            await theirs.apply(green)
            assert await until(lambda: len(engine.writes()) == 1)
            _record_names(lo.SPECTRA)
            ours = engine_port.light_engine()
            opened = engine.connections
            await ours.apply(m.SetEffects(writes=[m.GroupWrite(
                GROUP, "singleColor", {"color": "#ff0000", "brightness": 0.5})]))
            answer = await ours.tell_values(
                m.TellValues(GROUP, "singleColor", {"brightness": 0.25}))
            ours.apply_now(m.SetLevel(lights=["lamp-1"], level=0.3))
            opened = engine.connections - opened
            _record_names(lo.ENGINE)
            again = engine_port.light_engine()
            assert await until(lambda: len(engine.writes()) == 4)
            return type(ours), answer, opened, again is theirs, engine.writes()
        finally:
            engine_port.close_links()
            device_output.clear_all()
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    ours, answer, opened, same_program, written = asyncio.run(main())
    assert ours is InProcessEngine and answer == m.WriteResult(ok=True)
    assert opened == 0 and same_program
    assert written == [
        green,
        m.SetEffects(writes=[m.GroupWrite(
            GROUP, "singleColor", {"color": "#ff0000", "brightness": 0.5})]),
        m.TellValues(GROUP, "singleColor", {"brightness": 0.25}),
        m.SetLevel(lights=["lamp-1"], level=0.3),
    ]


def test_the_music_program_follows_the_record_onto_the_other_engine_and_back(song_playing):
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        try:
            _record_names(lo.SPECTRA)
            with pytest.raises(lo.OwnershipError):
                music.go_remote()
            engine_link.step()
            dark = music.executor.mode
            _record_names(lo.ENGINE)
            engine_link.step()
            remote = music.executor.mode
            assert await until(lambda: engine_port.light_engine().has_turn)
            await music.executor.glide(
                "crystal-mapper", "orbits", {"gradient": "#00ffac"}, 20000)
            assert await until(lambda: len(engine.writes()) == 1)
            written = music.executor.writes[-1]
            status = music.status()
            _record_names(lo.SPECTRA)
            engine_link.step()
            return dark, remote, written, engine.writes(), status, music.executor.mode
        finally:
            engine_port.close_links()
            await engine.close()

    dark, remote, written, taken, status, after = asyncio.run(main())
    assert (dark, remote, after) == ("recording", "remote", "recording")
    assert (written["kind"], written["virtual_id"], written["params"]) == (
        "glide", "crystal-mapper", {"gradient": "#00ffac"})
    assert taken == [m.MoveSettings("crystal-mapper", "orbits", {"gradient": "#00ffac"},
                                    glide_ms=20000)]
    assert status["dark"] is False and status["executor"]["mode"] == "remote"


# ── room brightness: each value once ────────────────────────────────────────

@pytest.mark.parametrize("message, face", [
    (m.MoveSettings("hues", "pulse", {"brightness": 0.8, "gradient": "#008aff"},
                    glide_ms=2000), "apply"),
    (m.TellValues("hues", "pulse", {"brightness": 0.8, "background_brightness": 0.6,
                                    "energy": 0.5}), "apply"),
    (m.MoveSettings("hues", "pulse", {"brightness": 0.8, "gradient": "#008aff"}),
     "move_settings"),
    (m.TellValues("hues", "pulse", {"brightness": 0.8, "background_brightness": 0.6,
                                    "energy": 0.5}), "tell_values"),
], ids=["glide", "told", "jump by reply", "told by reply"])
def test_a_settings_write_leaves_with_the_room_brightness_applied_once(
        tmp_path, monkeypatch, song_playing, message, face):
    """At a room brightness of a half, 0.8 arrives at the other engine as
    0.4: not 0.8, and not 0.2. A value that is not a brightness is not
    touched."""
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=0.5))

    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        _record_names(lo.ENGINE)
        try:
            remote = engine_port.light_engine()
            assert await until(lambda: remote.has_turn)
            answer = await getattr(remote, face)(message)
            assert await until(lambda: len(engine.writes()) == 1)
            return answer, engine.writes()[0]
        finally:
            engine_port.close_links()
            await engine.close()

    answer, sent = asyncio.run(main())
    dimmed = {"brightness": 0.4}
    if isinstance(message, m.MoveSettings):
        assert sent.params == {**message.params, **dimmed}
    else:
        assert sent.values == {**message.values, **dimmed, "background_brightness": 0.3}
    if face == "apply":
        # The direct face answers with the values as written, as today's does.
        assert answer == (sent.params if isinstance(sent, m.MoveSettings) else sent.values)
    else:
        assert answer == m.WriteResult(ok=True)


def test_the_state_sent_at_a_turn_start_is_not_dimmed_a_second_time(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=0.5))
    plays = {"song": False}
    monkeypatch.setattr(house.deps, "playing", lambda: plays["song"])

    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        _record_names(lo.ENGINE)
        try:
            remote = engine_port.light_engine()
            assert await until(lambda: remote.connected)
            # Asked for while the house has the lights: kept, and shown
            # when the song starts.
            await remote.apply(m.TellValues("hues", "pulse", {"brightness": 0.8}))
            plays["song"] = True
            assert await until(lambda: len(engine.writes()) == 1)
            return engine.writes()
        finally:
            engine_port.close_links()
            await engine.close()

    assert asyncio.run(main()) == [m.TellValues("hues", "pulse", {"brightness": 0.4})]


# ── the steady scale ────────────────────────────────────────────────────────

AMBER = (200, 100, 40)


def _dim(multiplier: float) -> None:
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=multiplier))


def _drawn_today(host: FxHost) -> tuple:
    """The colour today's engine sends the light: its per-frame output hook
    run over a frame of the effect's, every pixel black."""
    pixels = host.devices.get(LIGHT).pixel_count
    return tuple(float(c) for c in device_output.apply(LIGHT, np.zeros((pixels, 3)))[0])


def test_a_held_colour_on_the_other_engine_is_as_bright_as_today_draws_it(
        tmp_path, monkeypatch):
    """With the mirror on, the Light Show holds a light on amber at a room
    dimmer of a half, then with a room effect at 0.4 on its light group.
    The lights go to the other engine, the dimmer goes to a quarter there,
    a game takes the lights from music, and the lights come back to today's
    engine. Each time the other engine draws the held colour it is as
    bright as today's engine draws it."""
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    plays = {"song": True}
    monkeypatch.setattr(house.deps, "playing", lambda: plays["song"])
    _dim(0.5)

    def today_holds_the_lights(host: FxHost) -> None:
        live_host.live.host = host
        _record_names(lo.SPECTRA)
        music.go_live(FacadeExecutor(), lo.mint_activation_grant(lo.SPECTRA))

    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}", mirror=True)
        host = await _headless_host(tmp_path)
        monkeypatch.setattr(live_host.live, "host", None)
        seen = {}
        try:
            today_holds_the_lights(host)
            engine_port.light_engine().follow_steady_scale(show_output.steady_scale)
            show_output.set_state([LIGHT], "steady", color=AMBER)
            show_output.tick()
            assert await until(lambda: engine.steady_color(LIGHT) is not None
                               and engine.steady is not None)
            seen["dimmed"] = _drawn_today(host), engine.steady_color(LIGHT)

            # A wave's running state as it leaves it between its ticks.
            wave = room_effects._State(running=True, gains={GROUP: 0.4})
            monkeypatch.setattr(room_effects, "_state", wave)
            monkeypatch.setattr(flare_preview_hold, "active", lambda: True)
            show_output.tick()
            assert await until(lambda: engine.steady.scales)
            seen["wave"] = _drawn_today(host), engine.steady_color(LIGHT)
            monkeypatch.setattr(room_effects, "_state", room_effects._State())
            monkeypatch.setattr(flare_preview_hold, "active", lambda: False)

            # The lights go to the other engine; this process's stack is down.
            live_host.live.host = None
            music.go_dark()
            _record_names(lo.ENGINE)
            remote = engine_port.light_engine()
            show_output.tick()
            _dim(0.25)
            show_output.tick()
            assert await until(lambda: remote.has_turn and engine.steady is not None
                               and engine.steady.default == 0.25)
            seen["there"] = engine.steady

            reader, writer = await engine.connect()
            writer.write(m.encode(m.OfferBase("game", 15.0)).encode() + b"\n")
            assert m.decode(await reader.readline()).yours is True
            seen["game"] = engine.steady, engine.steady_color(LIGHT)

            today_holds_the_lights(host)
            assert type(engine_port.light_engine()).__name__ == "MirroringEngine"
            show_output.tick()
            writer.write(m.encode(m.DropBase("game")).encode() + b"\n")
            await reader.readline()
            assert await until(lambda: engine.steady_color(LIGHT) is not None)
            seen["back"] = _drawn_today(host), engine.steady_color(LIGHT)
            return seen
        finally:
            engine_port.close_links()
            device_output.clear_all()
            live_host.live.host = None
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    seen = asyncio.run(main())
    today, there = seen["dimmed"]
    assert today == pytest.approx((100, 50, 20)) and there == today
    today, there = seen["wave"]
    assert today == pytest.approx((40, 20, 8)) and there == today
    assert seen["there"] == m.SetSteadyScale({}, default=0.25)
    # The game's turn started from nothing music had left.
    assert seen["game"] == (None, None)
    today, there = seen["back"]
    assert today == pytest.approx((50, 25, 10)) and there == today


def test_the_steady_scale_today_was_last_given_goes_out_when_the_other_engine_holds(
        tmp_path, monkeypatch, song_playing):
    """The other engine, today's engine and the other engine again: each time
    the other engine gets the lights, its turn starts with the room dimmer
    today's engine was last given, with nothing sent in between."""
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")

    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        given = []
        try:
            for dimmer in (0.5, 0.75):
                _record_names(lo.SPECTRA)
                assert type(engine_port.light_engine()) is InProcessEngine
                _dim(dimmer)
                show_output.tick()
                _record_names(lo.ENGINE)
                remote = engine_port.light_engine()
                assert await until(lambda: remote.has_turn and engine.steady is not None
                                   and engine.steady.default == dimmer)
                given.append(engine.steady)
            return given
        finally:
            engine_port.close_links()
            await engine.close()

    assert asyncio.run(main()) == [m.SetSteadyScale({}, default=0.5),
                                   m.SetSteadyScale({}, default=0.75)]
