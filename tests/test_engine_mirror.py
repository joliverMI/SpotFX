"""MirroringEngine: today's engine keeps driving the lights and the other
engine gets a copy of every write.

Intent (the request this part was built to): "MirroringEngine, behind a
setting that is off by default: today's engine keeps driving the lights and
a copy of every write goes to the new engine on a bounded queue that never
blocks; a full queue drops and counts, and the time the mirror costs each
write is recorded", its check "with the mirror on and the stand-in stopped
or slow, no music write waits", and "RemoteEngine and the mirror scale
before sending, each value once ... prove it with a test at a room
brightness other than full". Being able "to flip back and forth between old
and new systems": the other engine starts from the look that is showing,
whether the mirror was off in between or was closed with copies waiting.
From the review of the change that keeps planned writes (finding 1, its
option a): the other engine keeps a planned write only within the turn it
was sent in, so the state the mirror sends never brings one back later.

The writes are a whole song's, from the stored log of its dark run. Every
test runs against the recording stand-in (tests/engine_stand_in.py); the
queue tests run on a stepped clock, where a write that waited for anything
would move the clock.
"""
from __future__ import annotations

import asyncio

import pytest
from engine_stand_in import HOST, StandIn, run_stepped, song_writes, until

from fx import headless
from fx import light_ownership as lo
from fx.host import FxHost
from spectra import config, engine_port
from spectra.engine_port import link, mirror, port, settings
from spectra.engine_port import messages as m
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.mirror import MirroringEngine, Sender
from spectra.engine_port.remote import RemoteEngine
from spectra.engine_port.show_state import ShowState
from spectra.services import room_controls

SONG = [message for _at, message in song_writes("fina_analysed")]
PORCH = m.SetLevel(lights=["porch-rail"], level=0.4)
PULSE = m.SetPulseMod("hues", reactivity=0.6, floor=0.1, ceiling=0.9)


class TodaysEngine:
    """Today's engine as the mirror meets it: it takes each write, in
    order, and answers as the engine in this process does."""

    def __init__(self) -> None:
        self.taken: list[m.Message] = []

    async def apply(self, msg):
        self.taken.append(msg)
        return (dict(msg.params) if isinstance(msg, m.MoveSettings)
                else dict(msg.values) if isinstance(msg, m.TellValues) else None)

    def apply_now(self, msg):
        self.taken.append(msg)

    async def set_pulse_mod(self, msg):
        self.taken.append(msg)
        return m.WriteResult(ok=True)

    async def keep_looks(self, msg):
        return m.LooksHeld(ok=True, versions={look.key: look.version for look in msg.looks})

    def facts(self):
        return {"kind": "in-process"}


class Room:
    def __init__(self, clock, queue_size: int = mirror.QUEUE_SIZE) -> None:
        self.clock = clock
        self.engine = StandIn(clock=clock.seconds)
        self.today = TodaysEngine()
        self.sender = Sender(connect=self.engine.connect, clock=clock.seconds,
                             queue_size=queue_size)
        self.mirror = MirroringEngine(self.today, self.sender)

    async def start(self) -> None:
        self.sender.start()
        await asyncio.sleep(0.3)

    async def write(self, msg: m.Message) -> float:
        """Make one write as the music program does; how long the stepped
        clock moved while the call was out."""
        before = self.clock.seconds()
        await self.mirror.apply(msg)
        return self.clock.seconds() - before

    def accounted(self) -> tuple[int, int]:
        """(copies made, copies sent or dropped or set aside or queued)."""
        status = self.sender.status()
        return status["copies"], (status["sent"] + status["dropped_full"]
                                  + status["not_sent_down"] + status["queue"])


def test_a_copy_of_every_write_reaches_the_other_engine_in_order():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        for msg in SONG[:200]:
            await room.write(msg)
        room.mirror.apply_now(PORCH)
        answer = await room.mirror.set_pulse_mod(PULSE)
        await asyncio.sleep(0.5)
        return room, answer, room.sender.status()

    room, answer, status = run_stepped(scenario)
    made = SONG[:200] + [PORCH, PULSE]
    assert room.today.taken == made
    assert answer == m.WriteResult(ok=True)
    offer = room.engine.of(m.OfferBase)[0]
    assert offer.message == m.OfferBase("music", 3.0)
    assert room.engine.writes() == made
    assert {r.connection for r in room.engine.records if r.taken} == {offer.connection}
    assert room.engine.refused() == []
    # The cost of each write is on record.
    assert (status["writes"], status["cost_us"]["samples"]) == (202, 202)
    assert (status["copies"], status["sent"], status["dropped_full"]) == (202, 202, 0)


def test_no_write_waits_while_the_other_engine_is_stopped():
    async def scenario(clock):
        room = Room(clock)
        await room.engine.stop()
        await room.start()
        waited = []
        for msg in SONG:
            waited.append(await room.write(msg))
            await asyncio.sleep(0.005)
        down = room.sender.status()
        room.engine.resume()
        await asyncio.sleep(3.0)
        return room, waited, down, room.sender.status()

    room, waited, down, up = run_stepped(scenario)
    assert max(waited) == 0.0
    assert room.today.taken == SONG
    assert (down["connected"], down["sent"], down["dropped_full"]) == (False, 0, 0)
    assert down["not_sent_down"] + down["queue"] == len(SONG)
    # Once it answers, the other engine is sent where the show stands.
    assert up["connected"] is True and up["state_sends"] == 1
    assert room.engine.groups == StandIn.shown(SONG)


def test_a_full_queue_drops_its_oldest_copy_and_counts_it():
    async def scenario(clock):
        room = Room(clock, queue_size=100)
        await room.start()
        room.engine.hold()
        waited = []
        for msg in SONG[:300]:
            waited.append(await room.write(msg))
            await asyncio.sleep(0.002)
        full = room.sender.status()
        room.engine.release()
        await asyncio.sleep(1.0)
        return room, waited, full, room.sender.status()

    room, waited, full, after = run_stepped(scenario)
    assert max(waited) == 0.0
    assert room.today.taken == SONG[:300]
    # The other engine answers nothing: the sender stops at its window, the
    # queue fills, and every copy past both is dropped and counted.
    assert (full["copies"], full["unanswered"], full["queue"]) == (300, mirror.WINDOW, 100)
    assert full["dropped_full"] == 300 - 100 - mirror.WINDOW
    assert full["sent"] == mirror.WINDOW
    # Late, not wrong: the copies it did get came in the order they were
    # made, and it ends where today's engine is.
    taken = room.engine.writes()
    assert taken[:mirror.WINDOW] == SONG[:mirror.WINDOW]
    assert taken[-100:] == SONG[200:300]
    assert after["state_sends"] == 2 and after["queue"] == 0
    assert room.engine.groups == StandIn.shown(SONG[:300])
    assert room.accounted() == (300, 300)


def test_a_mirror_closed_with_copies_waiting_keeps_what_they_said():
    """The mirror is turned off, or the lights move to the other engine,
    while a hundred copies wait behind an engine that has stalled: the kept
    state, which the next engine reached starts from, ends where today's
    engine is."""
    async def scenario(clock):
        room = Room(clock, queue_size=100)
        await room.start()
        room.engine.hold()
        for msg in SONG[:300]:
            await room.write(msg)
            await asyncio.sleep(0.002)
        waiting = room.sender.status()
        room.sender.close()
        return room, waiting, room.sender.status()

    room, waiting, closed = run_stepped(scenario)
    assert (waiting["queue"], waiting["not_sent_down"]) == (100, 0)
    assert (closed["queue"], closed["not_sent_down"]) == (0, 100)
    assert StandIn.shown(room.sender.state.messages()) == StandIn.shown(SONG[:300])
    assert room.accounted() == (300, 300)


def test_a_planned_copy_the_other_engine_lets_go_never_goes_out_again():
    """One planned copy is sent, and the connection drops before its
    moment, so the other engine lets it go with that turn; another is made
    while the connection is down, so the other engine never had it, and
    its moment passes before the sender is back. Neither goes out with the
    state then, nor at a later reconnect after both moments, where a kept
    copy would have landed."""
    def planned(group, effect_type, phase, delay_ms):
        return m.TellValues(group, effect_type, {"phase": phase},
                            timing=m.Timing(song="spotify:track:4uLU6hMCjMI75M1A2tKUQC",
                                            delay_ms=delay_ms))
    sent = planned("crystal-mapper", "orbits", "drop", 3_000)
    set_aside = planned("tv-mapper", "orbits1d", "lull", 200)

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        room.sender.copy(sent)
        await asyncio.sleep(0.5)
        await room.engine.stop()
        room.sender.copy(set_aside)
        await asyncio.sleep(0.5)
        room.engine.resume()
        await asyncio.sleep(10.0)
        await room.engine.stop()
        room.engine.resume()
        await asyncio.sleep(3.0)
        return room, room.sender.status()

    room, status = run_stepped(scenario)
    assert room.engine.writes() == [sent]
    assert status["connected"] is True
    assert (status["connects"], status["state_sends"]) == (3, 3)
    assert room.sender.state.messages() == []


def test_a_kept_state_on_another_clock_than_its_owner_is_refused():
    """From the same review (its fourth note): a state on another clock than
    the engine or sender it is given to would land planned writes at other
    moments than theirs."""
    def stepped() -> float:
        return 0.0

    with pytest.raises(ValueError):
        RemoteEngine(InProcessEngine(), state=ShowState(), clock=stepped)
    with pytest.raises(ValueError):
        Sender(state=ShowState(), clock=stepped)
    same = ShowState(clock=stepped)
    assert Sender(state=same, clock=stepped).state is same


def test_no_write_waits_on_an_engine_that_takes_fifty_milliseconds_a_line():
    async def scenario(clock):
        room = Room(clock, queue_size=100)
        await room.start()
        room.engine.delay_s = 0.05
        waited = []
        for msg in SONG:
            waited.append(await room.write(msg))
            await asyncio.sleep(0.005)
        slow = room.sender.status()
        room.engine.delay_s = 0.0
        await asyncio.sleep(10.0)
        return room, waited, slow

    room, waited, slow = run_stepped(scenario)
    assert max(waited) == 0.0
    assert room.today.taken == SONG
    assert slow["dropped_full"] > 0
    assert room.accounted() == (len(SONG), len(SONG))
    assert room.engine.groups == StandIn.shown(SONG)


def test_a_refused_write_is_not_copied():
    class Refusing(TodaysEngine):
        async def set_pulse_mod(self, msg):
            return m.WriteResult(ok=False, refusal=m.Refusal(
                "released", "nobody holds the lights"))

    async def scenario(clock):
        room = Room(clock)
        room.today = Refusing()
        room.mirror = MirroringEngine(room.today, room.sender)
        await room.start()
        answer = await room.mirror.set_pulse_mod(PULSE)
        await asyncio.sleep(0.5)
        return room, answer

    room, answer = run_stepped(scenario)
    assert answer.refusal.code == "released"
    assert room.engine.writes() == []


# ── room brightness: each value once ────────────────────────────────────────

GROUP = headless.DEFAULT_VIRTUAL_ID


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


@pytest.mark.parametrize("message, face", [
    (m.MoveSettings(GROUP, "singleColor", {"brightness": 0.8, "color": "#102030"},
                    glide_ms=100), "apply"),
    (m.TellValues(GROUP, "singleColor", {"brightness": 0.8, "color": "#102030"}), "apply"),
    (m.MoveSettings(GROUP, "singleColor", {"brightness": 0.8, "color": "#102030"}),
     "move_settings"),
    (m.TellValues(GROUP, "singleColor", {"brightness": 0.8, "color": "#102030"}),
     "tell_values"),
], ids=["glide", "told", "jump by reply", "told by reply"])
def test_the_copy_carries_the_room_brightness_once(tmp_path, monkeypatch, message, face):
    """At a room brightness of a half, 0.8 is written as 0.4 by today's
    engine and arrives as 0.4 at the other one: not 0.8, and not 0.2."""
    monkeypatch.setattr(config, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    room_controls.save_room_controls(room_controls.RoomControlState(
        brightness_multiplier=0.5))

    async def main():
        from fx import facade
        engine = await StandIn().serve()
        host = await _headless_host(tmp_path)
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        sender = Sender(connect=link.tcp(HOST, engine.port))
        mirrored = MirroringEngine(InProcessEngine(), sender)
        try:
            await getattr(mirrored, face)(message)
            effect = host.virtuals.get(GROUP).active_effect
            assert await until(lambda: effect.config["brightness"] == pytest.approx(0.4))
            assert await until(lambda: len(engine.writes()) == 1)
            return engine.writes()[0]
        finally:
            sender.close()
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    copy = asyncio.run(main())
    values = copy.params if isinstance(copy, m.MoveSettings) else copy.values
    assert type(copy) is type(message)
    assert values == {"brightness": 0.4, "color": "#102030"}


# ── the setting ─────────────────────────────────────────────────────────────

def test_the_mirror_is_off_until_its_setting_is_turned_on():
    async def main():
        engine = await StandIn().serve()
        try:
            settings.save(address=f"{HOST}:{engine.port}")
            off = engine_port.light_engine()
            await asyncio.sleep(0.2)
            quiet = (engine.connections, list(engine.records))
            settings.save(mirror=True)
            on = engine_port.light_engine()
            assert await until(lambda: engine.holder == "music")
            settings.save(mirror=False)
            back = engine_port.light_engine()
            return off, quiet, on, back, on.sender.running
        finally:
            engine_port.close_links()
            await engine.close()

    off, quiet, on, back, still_sending = asyncio.run(main())
    assert type(off) is InProcessEngine and quiet == (0, [])
    assert isinstance(on, MirroringEngine) and isinstance(on, port.EnginePort)
    assert back is off and still_sending is False


def test_a_mirror_turned_on_again_starts_from_what_todays_engine_was_told_meanwhile(
        tmp_path):
    """Mirror on, off, on: the state the other engine is sent when the
    mirror's turn starts again is what today's engine was told while the
    mirror was off, by each of its three ways in, and not the look the
    first mirrored stretch ended on. Off, it opens no connection."""
    green = m.SetEffects(writes=[m.GroupWrite(
        GROUP, "power", {"gradient": "#00ff00", "brightness": 0.7})])

    async def main():
        from fx import device_output, facade
        engine = await StandIn().serve()
        host = await _headless_host(tmp_path)
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        try:
            settings.save(address=f"{HOST}:{engine.port}", mirror=True)
            await engine_port.light_engine().apply(green)
            assert await until(lambda: len(engine.writes()) == 1)
            settings.save(mirror=False)
            off = engine_port.light_engine()
            opened = engine.connections
            await off.apply(m.SetEffects(writes=[m.GroupWrite(
                GROUP, "singleColor", {"color": "#ff0000", "brightness": 0.5})]))
            await off.tell_values(m.TellValues(GROUP, "singleColor", {"brightness": 0.25}))
            off.apply_now(m.SetLevel(lights=["lamp-1"], level=0.3))
            opened = engine.connections - opened
            settings.save(mirror=True)
            engine_port.light_engine()
            assert await until(lambda: len(engine.writes()) == 4)
            return type(off), opened, engine.writes()
        finally:
            engine_port.close_links()
            device_output.clear_all()
            facade.set_host(None)
            await host.shutdown()
            await engine.close()

    off, opened, written = asyncio.run(main())
    assert off is InProcessEngine and opened == 0
    assert written == [
        green,
        m.SetEffects(writes=[m.GroupWrite(
            GROUP, "singleColor", {"color": "#ff0000", "brightness": 0.5})]),
        m.TellValues(GROUP, "singleColor", {"brightness": 0.25}),
        m.SetLevel(lights=["lamp-1"], level=0.3),
    ]


def test_the_mirror_stands_down_while_the_other_engine_holds_the_lights():
    """Two connections cannot both offer the music show: once the record
    names the other engine, the remote engine is its only program here."""
    async def main():
        engine = await StandIn().serve()
        try:
            settings.save(address=f"{HOST}:{engine.port}", mirror=True)
            mirrored = engine_port.light_engine()
            assert await until(lambda: engine.holder == "music")
            lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
            remote = engine_port.light_engine()
            return mirrored, remote, mirrored.sender.running
        finally:
            engine_port.close_links()
            await engine.close()

    mirrored, remote, still_sending = asyncio.run(main())
    assert isinstance(mirrored, MirroringEngine)
    assert isinstance(remote, RemoteEngine) and still_sending is False


# ── the looks ───────────────────────────────────────────────────────────────

def _look(scene: str, version: str, energy: float = 0.5) -> m.Look:
    return m.Look(key=m.look_key(scene, "set-evening", energy, None), version=version,
                  scene=scene, color_set="set-evening", energy=energy,
                  writes=(m.GroupWrite("tv-mapper", "melt", {"gradient": "#ff8800",
                                                              "speed": 0.2}),),
                  scene_name=scene, color_set_name="Evening")


def test_the_other_engine_is_kept_the_looks_todays_engine_keeps():
    looks = [_look(f"house-scene-{n}", "v1") for n in range(40)]

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.mirror.keep_looks(m.KeepLooks(looks=looks, whole=True))
        await asyncio.sleep(1.0)
        first = dict(room.engine.looks)
        changed = _look("house-scene-3", "v2")
        await room.mirror.keep_looks(m.KeepLooks(looks=[changed], drop=[looks[5].key]))
        await asyncio.sleep(1.0)
        second = dict(room.engine.looks)
        await room.engine.stop()
        room.engine.looks.clear()
        await asyncio.sleep(2.0)
        room.engine.resume()
        await asyncio.sleep(3.0)
        return room, first, changed, second, room.sender.status()

    room, first, changed, second, status = run_stepped(scenario)
    assert first == {look.key: look for look in looks}
    ours = {look.key: look for look in looks if look.key != looks[5].key}
    ours[changed.key] = changed
    assert second == ours
    # An engine that started again holds nothing until it is sent the set.
    assert room.engine.looks == ours
    assert status["looks"] == {"kept": 39, "engine_holds": 39}
    writing = room.engine.of(m.OfferBase)[0].connection
    assert writing not in {r.connection for r in room.engine.of(m.KeepLooks)}
    assert max(len(r.message.looks) for r in room.engine.of(m.KeepLooks)) == 16


def test_a_message_the_mirror_ignores_adds_no_cost_sample():
    """Intent: the review of pull request 661, finding 8. The cost the status
    reports is the cost of the writes the mirror copied, not of every message
    it was offered."""
    sender = Sender(state=ShowState())
    sender.copy(m.GetStatus())
    assert sender.writes == 1 and sender.copies == 0
    assert len(sender.costs) == 0 and sender.status()["cost_us"] is None
    sender.copy(PORCH)
    assert sender.copies == 1 and len(sender.costs) == 1


def test_the_mirrors_facts_show_the_link_at_the_top_for_the_looks_to_watch(monkeypatch):
    """Intent: the review of pull request 661, finding 4. The looks watch an
    engine's lives at the top of its facts (house_looks._engine_life), so the
    mirror's link must be there, and a reconnect must be a new life."""
    from spectra.services import house_looks

    async def main():
        engine = await StandIn().serve()
        sender = Sender(connect=engine.connect)
        port = MirroringEngine(TodaysEngine(), sender)
        monkeypatch.setattr(engine_port, "light_engine", lambda: port)
        try:
            before = house_looks._engine_life()
            sender.start()
            assert await until(lambda: sender.status()["connected"])
            return before, house_looks._engine_life(), port.facts()["connects"]
        finally:
            sender.close()
            await engine.close()

    before, life, connects = asyncio.run(main())
    assert before is None
    assert life == ("mirror", 1) and connects == 1

