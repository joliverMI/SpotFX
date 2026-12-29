"""Disco Lights' shared feeds while another engine holds the lights.

Intent (the request this part was built to): "Disco Lights' three shared
feeds (engine status, room controls, its live socket) and the AV Sync sound
reference fill their engine part from the engine that holds the lights."
From the review of this part: the health answer and the registry answer for
this process while the other engine holds the lights, whether or not that
engine answers, as they did before there was another engine.

The app's own routes and socket are asked, in the process that also runs
the recording stand-in (tests/engine_stand_in.py) on a loopback port the
system picks. The sound frames are 512-sample blocks at 44.1 kHz, as the
engine's listener stamps them.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from engine_stand_in import HOST, StandIn, alone_of_the_house_program, until

from fx import device_model
from fx import light_ownership as lo
from spectra import config, engine_port
from spectra.app import create_app
from spectra.engine_port import messages as m
from spectra.engine_port import settings
from spectra.services import engine as music
from spectra.services import engine_link, house, room_controls
from spectra.services.av_sync_audio_ref import AudioReference

BLOCK_S = 512 / 44100
FRAMES = [m.SoundFrame(centre_steady_s=5120.25 + n * BLOCK_S, energy_db=db, samples=512)
          for n, db in enumerate((-42.7, -18.3, -90.0))]


class Room:
    """The app, the stand-in engine and the follower the app runs."""

    def __init__(self) -> None:
        self.app = create_app()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                      base_url="http://disco-lights")
        self.engine = StandIn()
        self.heard: list[dict] = []
        self._tasks: list[asyncio.Task] = []
        self._hung_up = asyncio.Event()

    async def __aenter__(self) -> "Room":
        await self.engine.serve()
        settings.save(address=f"{HOST}:{self.engine.port}")
        self._tasks.append(asyncio.create_task(engine_link.run_supervised()))
        return self

    async def __aexit__(self, *exc) -> None:
        self._hung_up.set()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.http.aclose()
        engine_port.close_links()
        await self.engine.close()

    async def listen(self) -> None:
        """Open the app's live socket and keep what it says in `heard`."""
        connected = False

        async def receive() -> dict:
            nonlocal connected
            if not connected:
                connected = True
                return {"type": "websocket.connect"}
            await self._hung_up.wait()
            return {"type": "websocket.disconnect", "code": 1000}

        async def send(message: dict) -> None:
            if message["type"] == "websocket.send":
                self.heard.append(json.loads(message["text"]))

        scope = {"type": "websocket", "asgi": {"version": "3.0"}, "scheme": "ws",
                 "path": "/api/ws", "raw_path": b"/api/ws", "query_string": b"",
                 "root_path": "", "headers": [], "subprotocols": [],
                 "client": ("disco-lights-page", 50000), "server": ("disco-lights", 80)}
        self._tasks.append(asyncio.create_task(self.app(scope, receive, send)))
        from spectra.services.ws import ws_manager
        assert await until(lambda: ws_manager.client_count() == 1)

    async def status(self) -> dict:
        return (await self.http.get("/api/engine/status")).json()

    def said(self, since: int = 0, **facts) -> bool:
        """Whether the live socket has said the engine stands like this,
        in what it said from its `since`th message on."""
        return any(note.get("type") == "engine"
                   and all(note.get(key) == value for key, value in facts.items())
                   for note in self.heard[since:])


@pytest.fixture(autouse=True)
def _a_quick_follower(monkeypatch):
    monkeypatch.setattr(engine_link, "EVERY_S", 0.02)
    alone_of_the_house_program(monkeypatch.setattr)
    yield
    music.go_dark()
    engine_link.reset()


@pytest.fixture
def song(monkeypatch):
    """Whether a song plays on one of the house's own players."""
    plays = {"now": True}
    monkeypatch.setattr(house.deps, "playing", lambda: plays["now"])
    return plays


def _record_names(owner: str) -> None:
    lo._save(lo.OwnershipRecord(owner=owner))


def test_engine_status_names_the_engine_that_holds_the_lights(song):
    async def main():
        async with Room() as room:
            _record_names(lo.SPECTRA)
            ours = await room.status()
            _record_names(lo.ENGINE)
            assert await until(lambda: engine_port.light_engine().facts()["turn"])
            assert await until(lambda: music.executor.mode == "remote")
            await music.executor.glide("crystal-mapper", "orbits",
                                       {"gradient": "#00ffac"}, 20000)
            assert await until(lambda: len(room.engine.writes()) == 1)
            # its own status, which it is asked for every second
            assert await until(
                lambda: (engine_port.light_engine().facts()["engine"] or {}).get(
                    "base", {}).get("holder") == "music")
            return ours, await room.status(), room.engine

    ours, theirs, engine = asyncio.run(main())
    assert ours["engine"] == {"kind": "in-process", "live": False, "starting": False}
    assert (ours["dark"], ours["light_ownership"]) == (True, "spectra")
    told = theirs["engine"]
    assert (told["kind"], told["address"]) == ("remote", f"{HOST}:{engine.port}")
    assert (told["connected"], told["song_plays"], told["offered"], told["turn"]) == (
        True, True, True, True)
    assert (told["holder"], told["sent"], told["not_shown"], told["refused"]) == (
        "music", 1, 0, 0)
    assert told["engine"]["base"]["holder"] == "music"
    assert told["engine"]["base"]["turn"] == engine.turn_number
    assert (theirs["dark"], theirs["light_ownership"], theirs["executor"]["mode"]) == (
        False, "engine", "remote")


def test_a_room_controls_save_reaches_the_engine_that_holds_the_lights(
        song, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")

    async def main():
        async with Room() as room:
            _record_names(lo.ENGINE)
            assert await until(lambda: music.executor.mode == "remote")
            assert await until(lambda: engine_port.light_engine().has_turn)
            saved = (await room.http.put("/api/room-controls", json={
                "background_fade_s": 2.5, "brightness_multiplier": 0.5})).json()
            await music.executor.glide("hues", "pulse", {"brightness": 0.8}, 2000)
            assert await until(lambda: len(room.engine.writes()) == 2)
            read = (await room.http.get("/api/room-controls")).json()
            return saved, read, room.engine.writes(), \
                engine_port.light_engine().background_fade_s()

    saved, read, taken, fade_s = asyncio.run(main())
    assert (saved["status"], saved["background_fade_s"], saved["brightness_multiplier"]) == (
        "saved", 2.5, 0.5)
    assert (read["background_fade_s"], read["brightness_multiplier"]) == (2.5, 0.5)
    assert taken == [m.SetBackgroundFade(2.5),
                     m.MoveSettings("hues", "pulse", {"brightness": 0.4}, glide_ms=2000)]
    assert fade_s == 2.5
    assert room_controls.load_room_controls().background_fade_s == 2.5


def test_the_live_socket_says_when_the_engine_part_changes(song):
    async def main():
        async with Room() as room:
            _record_names(lo.SPECTRA)
            await room.listen()
            _record_names(lo.ENGINE)
            assert await until(lambda: room.said(kind="remote", turn=True, holder="music"))
            stopped = len(room.heard)
            song["now"] = False
            assert await until(lambda: room.said(stopped, kind="remote", song_plays=False,
                                                 offered=False, turn=False))
            _record_names(lo.SPECTRA)
            assert await until(lambda: room.said(stopped, kind="in-process"))
            return room.heard, f"{HOST}:{room.engine.port}"

    heard, address = asyncio.run(main())
    assert heard[-1] == {"type": "engine", "kind": "in-process", "live": False,
                         "starting": False}
    remote = next(note for note in heard if note.get("kind") == "remote")
    assert remote["type"] == "engine" and remote["address"] == address
    assert set(remote) == {"type", "kind", "address", "connected", "song_plays", "offered",
                           "turn", "holder", "last_error"}


def test_the_av_sync_sound_reference_fills_from_the_engine_that_holds_the_lights(song):
    async def main():
        async with Room() as room:
            reference = AudioReference()
            _record_names(lo.SPECTRA)
            without = (reference.available(), reference.start())
            _record_names(lo.ENGINE)
            assert await until(lambda: engine_port.light_engine().connected)
            started = (reference.available(), reference.start())
            try:
                assert await until(lambda: room.engine.watching(m.WatchSound) == 1)
                for frame in FRAMES:
                    room.engine.push(frame)
                assert await until(lambda: reference.frames_seen == len(FRAMES))
                return without, started, reference.series(), reference.stats()
            finally:
                await reference.stop()

    without, started, series, stats = asyncio.run(main())
    assert without == (False, False)
    assert started == (True, True)
    assert list(series.t) == [frame.centre_steady_s for frame in FRAMES]
    assert list(series.v) == [-42.7, -18.3, -90.0]
    assert (stats["available"], stats["source"], stats["reason"]) == (
        True, "engine feed", None)


def test_the_av_sync_sound_reference_says_when_that_engine_hears_nothing(song):
    async def main():
        async with Room() as room:
            room.engine.hears = False
            reference = AudioReference()
            _record_names(lo.ENGINE)
            assert await until(lambda: engine_port.light_engine().connected)
            assert reference.start() is True
            try:
                assert await until(lambda: not reference.available())
                return reference.unavailable_reason(), reference.frames_seen
            finally:
                await reference.stop()

    reason, frames = asyncio.run(main())
    assert reason == ("no server audio reference: the engine that holds the lights gives "
                      "no sound feed (this engine is not listening to any sound)")
    assert frames == 0


# ── the reads that answer for this process ──────────────────────────────────

@pytest.mark.parametrize("answering", [True, False])
def test_the_health_answer_is_this_processs_own_while_the_other_engine_holds_the_lights(
        song, answering):
    """The stand-in answers a freshness read as an engine that is drawing;
    this process draws nothing."""
    async def main():
        async with Room() as room:
            if not answering:
                await room.engine.close()
            _record_names(lo.ENGINE)
            if answering:
                assert await until(lambda: engine_port.light_engine().connected)
            return await room.http.get("/api/liveness")

    health = asyncio.run(main())
    said = health.json()
    assert health.status_code == 200
    assert (said["owner"], said["state"], said["healthy"], said["virtuals"]) == (
        "engine", "dark", True, {})


@pytest.mark.parametrize("engine, categories", [
    ("answering", ["Matrix", "Strips", "Singles"]),
    ("answered once", ["Matrix", "Strips", "Singles"]),
    ("never reached", None),
])
def test_the_registry_answers_whether_or_not_the_other_engine_does(
        song, engine, categories, monkeypatch, tmp_path):
    """`categories` is what the stand-in's catalogue names; None for this
    process's own registry, as it answers while it holds the lights."""
    # This process's own categories are none, whatever a checkout keeps.
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")

    async def main():
        async with Room() as room:
            _record_names(lo.SPECTRA)
            ours = (await room.http.get("/api/registry")).json()
            if engine == "never reached":
                await room.engine.close()
            _record_names(lo.ENGINE)
            if engine != "never reached":
                assert await until(lambda: engine_port.light_engine().categories())
            if engine == "answered once":
                await room.engine.close()
                assert await until(lambda: not engine_port.light_engine().connected)
            return ours, await room.http.get("/api/registry")

    ours, registry = asyncio.run(main())
    assert registry.status_code == 200
    assert "pulse" in ours["effects"] and ours["categories"] == {}
    if categories is None:
        assert registry.json() == ours
    else:
        assert list(registry.json()["categories"]) == categories
        assert registry.json()["categories"]["Singles"]["virtuals"] == [
            "hues", "single-color-effect"]
