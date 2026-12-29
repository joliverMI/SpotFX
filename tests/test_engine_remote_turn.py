"""RemoteEngine as the music show's program on an engine that gives the
lights to one base show at a time.

Intent (the request this part was built to): "the music program offers the
base show music while a song plays, sends its whole state again when its
turn starts, and lets the offer lapse when music stops, so house lighting
takes over. ... offer music on the same connection that writes, watch the
turn on another one, and expect every base write without a live offer to be
refused", and its check "a lapsed offer is followed by no further write".
The engine's reviewer's rules for a program that is not on the lights: a
write that is not shown is kept and sent at the next turn, never dropped;
not known is not stopped, and a pause counts only after half a second.
"It keeps the engine's copy of the looks current", without that costing
the music show its turn. From the review of pull request 661 (finding 6): a
planned write the engine has landed is part of the state a turn start
sends, or that turn start takes it back. From the review of this change
(finding 1, its option a): a planned write still waiting when its turn ends
is dropped, as the engine drops it, and one made outside the turn is
answered not kept and is not.

Every test runs against the recording stand-in (tests/engine_stand_in.py) on
a stepped clock; none opens a socket.
"""
from __future__ import annotations

import asyncio

from engine_stand_in import StandIn, run_stepped

from spectra.engine_port import messages as m
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.remote import RemoteEngine

# Orbits V2 as a scene fire sends it to the crystal and its strip, then the
# charge its drop sequence starts and a colour drift, from
# tests/fixtures/engine_writes/fina_analysed.log.
SONG = "spotify:track:4uLU6hMCjMI75M1A2tKUQC"
FIRE = m.SetEffects(writes=[
    m.GroupWrite("crystal-mapper", "orbits",
                 {"base_speed": 0.3, "blob_size": 2.5, "gradient": "#008aff"}),
    m.GroupWrite("tv-mapper", "orbits1d",
                 {"base_speed": 0.5, "blob_size": 2.0, "gradient": "#008aff"})], cut=True)
CHARGE = m.TellValues("crystal-mapper", "orbits", {"phase": "charge", "phase_progress": 0.0})
DRIFT = m.MoveSettings("crystal-mapper", "orbits", {"gradient": "#00ffac"}, glide_ms=20000)
STRIP_DRIFT = m.MoveSettings("tv-mapper", "orbits1d", {"gradient": "#00ffac"}, glide_ms=20000)
PLAYING = m.NowPlaying(song=SONG, scene="Orbits V2")


class Room:
    """The stand-in engine and a RemoteEngine whose song a test starts and
    stops."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.engine = StandIn(clock=clock.seconds)
        self.song_plays = True
        self.remote = RemoteEngine(InProcessEngine(), connect=self.engine.connect,
                                   playing=lambda: self.song_plays, clock=clock.seconds,
                                   multiplier=lambda: 1.0)

    async def start(self) -> None:
        self.remote.start()
        await asyncio.sleep(0.3)

    async def fire(self) -> None:
        await self.remote.apply(FIRE)
        await self.remote.apply(CHARGE)
        await self.remote.apply(DRIFT)

    def music_connection(self) -> int:
        return self.engine.of(m.OfferBase)[0].connection


def test_music_is_offered_on_the_connection_that_writes_and_watched_on_another():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.fire()
        await asyncio.sleep(0.1)
        return room, room.remote.facts()

    room, facts = run_stepped(scenario)
    offer = room.engine.of(m.OfferBase)[0]
    assert offer.message == m.OfferBase("music", 3.0)
    assert room.engine.writes() == [FIRE, CHARGE, DRIFT]
    assert {r.connection for r in room.engine.records if r.taken} == {offer.connection}
    assert room.engine.of(m.WatchTurn)[0].connection != offer.connection
    assert room.engine.refused() == []
    assert (facts["connected"], facts["offered"], facts["turn"]) == (True, True, True)


def test_a_lapsed_offer_is_followed_by_no_further_write():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.fire()
        await asyncio.sleep(2.0)
        room.song_plays = False
        stopped_at = clock.seconds()
        # The music program does not know: it goes on telling the lights.
        for _ in range(100):
            await room.remote.apply(STRIP_DRIFT)
            room.remote.apply_now(m.SetLevel(lights=["porch-rail"], level=0.4))
            await room.remote.now_playing(PLAYING)
            await asyncio.sleep(0.1)
        return room, stopped_at

    room, stopped_at = run_stepped(scenario)
    connection = room.music_connection()
    # A pause counts after half a second; one renewal in flight may land
    # within it. From then on the engine hears nothing on that connection.
    late = [r for r in room.engine.records
            if r.connection == connection and r.at_s > stopped_at + 0.75]
    assert late == []
    last_renewal = max(r.at_s for r in room.engine.of(m.OfferBase, m.RenewBase))
    lapse = [turn for turn in room.engine.turns if turn[2] is None]
    assert len(lapse) == 1
    assert lapse[0][0] - last_renewal == 3.0
    assert room.engine.of(m.DropBase) == []
    assert room.engine.holder is None
    assert room.engine.refused() == []


def test_a_write_made_without_the_lights_is_answered_not_shown_and_kept():
    async def scenario(clock):
        room = Room(clock)
        room.song_plays = False
        await room.start()
        answer = await room.remote.move_settings(DRIFT)
        written = await room.remote.apply(STRIP_DRIFT)
        await asyncio.sleep(1.0)
        return room, answer, written, room.remote.facts()

    room, answer, written, facts = run_stepped(scenario)
    assert (answer.ok, answer.refusal.code) == (False, "not-your-turn")
    assert "kept" in answer.refusal.detail
    # The direct face answers as an engine on paper does.
    assert written == {"gradient": "#00ffac"}
    assert room.engine.of(m.OfferBase) == []
    assert room.engine.writes() == [] and room.engine.refused() == []
    assert facts["not_shown"] == 2


def test_the_whole_state_goes_out_again_when_the_turn_starts():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.remote.now_playing(PLAYING)
        await room.fire()
        room.remote.apply_now(m.SetLevel(lights=["porch-rail"], level=0.4))
        await asyncio.sleep(1.0)
        room.song_plays = False
        await asyncio.sleep(5.0)
        assert room.engine.holder is None
        # Not shown: the strip's drift is asked for while the house has the
        # lights.
        await room.remote.apply(STRIP_DRIFT)
        before = len(room.engine.records)
        room.song_plays = True
        await asyncio.sleep(1.0)
        return room, before

    room, before = run_stepped(scenario)
    again = room.engine.records[before:]
    assert [type(r.message) for r in again][:1] == [m.OfferBase]
    sent = [r.message for r in again if r.taken or isinstance(r.message, m.NowPlaying)]
    assert sent == [
        PLAYING,
        m.SetEffects(writes=[
            m.GroupWrite("crystal-mapper", "orbits",
                         {"base_speed": 0.3, "blob_size": 2.5, "gradient": "#008aff"}),
            m.GroupWrite("tv-mapper", "orbits1d",
                         {"base_speed": 0.5, "blob_size": 2.0, "gradient": "#008aff"})]),
        m.TellValues("crystal-mapper", "orbits",
                     {"phase": "charge", "phase_progress": 0.0, "gradient": "#00ffac"}),
        m.TellValues("tv-mapper", "orbits1d", {"gradient": "#00ffac"}),
        m.SetLevel(lights=["porch-rail"], level=0.4),
    ]
    assert room.engine.refused() == []
    # The engine started the turn from nothing and now holds all of it.
    assert room.engine.groups["tv-mapper"]["effect"] == {
        "type": "orbits1d",
        "config": {"base_speed": 0.5, "blob_size": 2.0, "gradient": "#00ffac"}}
    assert room.engine.groups["crystal-mapper"]["effect"]["config"]["phase"] == "charge"


def test_a_planned_write_goes_out_again_when_the_turn_starts_once_its_moment_came():
    """A planned scene fire the engine landed goes out at the next turn
    start, untimed; one planned for a scene that no longer shows at its
    moment does not, as the engine refuses it then. A planned write made
    while the house has the lights, and a flash, are answered not kept, and
    neither goes out."""
    def at(scene=None):
        return m.Timing(song=SONG, delay_ms=500, scene=scene)

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.remote.now_playing(PLAYING)
        fired = await room.remote.set_effects(
            m.SetEffects(writes=FIRE.writes, cut=True, timing=at("Orbits V2")))
        gone = await room.remote.move_settings(
            m.MoveSettings("tv-mapper", "orbits1d", {"gradient": "#ff0000"}, timing=at("Fish")))
        await asyncio.sleep(1.0)
        room.song_plays = False
        await asyncio.sleep(5.0)
        assert room.engine.holder is None
        outside = await room.remote.tell_values(
            m.TellValues("crystal-mapper", "orbits", {"phase": "drop"}, timing=at()))
        flashed = await room.remote.flash(m.Flash(["porch-rail"], [255, 255, 255],
                                                  1.0, 0.05, 0.1, 0.4))
        await asyncio.sleep(1.0)
        before = len(room.engine.records)
        room.song_plays = True
        await asyncio.sleep(1.0)
        return room, before, (fired, gone, outside, flashed)

    room, before, (fired, gone, outside, flashed) = run_stepped(scenario)
    assert fired.ok and gone.ok
    assert (outside.ok, outside.refusal.code) == (False, "not-your-turn")
    assert "planned write the engine was not sent is not kept" in outside.refusal.detail
    assert (flashed.ok, flashed.refusal.code) == (False, "not-your-turn")
    assert "flash is of its moment, so it is not kept" in flashed.refusal.detail
    again = room.engine.records[before:]
    sent = [r.message for r in again if r.taken or isinstance(r.message, m.NowPlaying)]
    assert sent == [PLAYING, m.SetEffects(writes=FIRE.writes)]


def test_a_planned_write_whose_turn_ends_before_its_moment_is_not_sent_again():
    """The engine lets a planned write go when the turn it was sent in
    ends. Kept here, it would join the state at its moment unseen by the
    engine and go out, late, at whichever turn start came next."""
    drop = m.TellValues("crystal-mapper", "orbits", {"phase": "drop"},
                        timing=m.Timing(song=SONG, delay_ms=10_000))

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.remote.now_playing(PLAYING)
        await room.remote.apply(FIRE)
        planned = await room.remote.tell_values(drop)
        due = planned.due_steady_s
        starts = []
        # The first turn start comes before the write's moment, the second
        # after it.
        for _ in range(2):
            await asyncio.sleep(1.0)
            room.song_plays = False
            await asyncio.sleep(5.0)
            assert room.engine.holder is None
            before = len(room.engine.records)
            room.song_plays = True
            await asyncio.sleep(1.0)
            starts.append((clock.seconds(), room.engine.records[before:]))
        return room, planned, due, starts

    room, planned, due, starts = run_stepped(scenario)
    assert planned.ok
    assert starts[0][0] < due < starts[1][0]
    for _at, again in starts:
        sent = [r.message for r in again if r.taken or isinstance(r.message, m.NowPlaying)]
        assert sent == [PLAYING, m.SetEffects(writes=FIRE.writes)]
    assert [w for w in room.engine.writes() if isinstance(w, m.TellValues)] == [drop]


def test_both_halves_of_a_suspension_go_out_again_when_the_turn_starts():
    """The Light Show suspends per-light outputs and pulse changes in two
    messages, each leaving the other half as it is."""
    outputs = m.SetSuspension(True, lights=["porch-rail"], pulses=False)
    pulses = m.SetSuspension(True, groups=["hues"], outputs=False)

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        room.remote.apply_now(outputs)
        room.remote.apply_now(pulses)
        await asyncio.sleep(1.0)
        room.song_plays = False
        await asyncio.sleep(5.0)
        before = len(room.engine.records)
        room.song_plays = True
        await asyncio.sleep(1.0)
        return room, before

    room, before = run_stepped(scenario)
    assert [r.message for r in room.engine.records[before:] if r.taken] == [outputs, pulses]


def test_a_game_takes_the_lights_and_music_gets_them_back_with_its_state():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        reader, writer = await room.engine.connect()
        writer.write(m.encode(m.OfferBase("game", 15.0)).encode() + b"\n")
        assert m.decode(await reader.readline()).yours is True
        await asyncio.sleep(0.5)
        during = len(room.engine.records)
        shown = await room.remote.move_settings(STRIP_DRIFT)
        await asyncio.sleep(2.0)
        mid = room.engine.records[during:]
        writer.write(m.encode(m.DropBase("game")).encode() + b"\n")
        await reader.readline()
        await asyncio.sleep(0.5)
        return room, shown, mid, room.remote.facts()

    room, shown, mid, facts = run_stepped(scenario)
    assert shown.refusal.code == "not-your-turn"
    # While the game has the lights music keeps its offer and sends no write.
    assert {type(r.message) for r in mid} <= {m.RenewBase, m.GetStatus, m.GetGroups}
    assert room.engine.refused() == []
    assert [show for _at, _turn, show in room.engine.turns] == ["music", "game", "music"]
    assert room.engine.groups["tv-mapper"]["effect"]["config"]["gradient"] == "#00ffac"
    assert room.engine.groups["crystal-mapper"]["effect"]["type"] == "orbits"
    assert facts["state_sends"] == 2


def test_a_reading_that_is_not_known_or_a_short_pause_keeps_the_lights():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        room.song_plays = None
        await asyncio.sleep(6.0)
        room.song_plays = False
        await asyncio.sleep(0.4)
        room.song_plays = True
        await asyncio.sleep(6.0)
        await room.fire()
        await asyncio.sleep(0.1)
        return room

    room = run_stepped(scenario)
    assert [show for _at, _turn, show in room.engine.turns] == ["music"]
    assert len(room.engine.of(m.OfferBase)) == 1
    assert room.engine.writes() == [FIRE, CHARGE, DRIFT]


def test_an_engine_that_stops_answering_is_offered_again_and_sent_the_state():
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        await room.engine.stop()
        await asyncio.sleep(0.5)
        answer = await room.remote.move_settings(STRIP_DRIFT)
        await asyncio.sleep(5.0)
        before = len(room.engine.records)
        room.engine.resume()
        await asyncio.sleep(3.0)
        return room, answer, before, room.remote.facts()

    room, answer, before, facts = run_stepped(scenario)
    assert (answer.ok, answer.refusal.code) == (False, "not-ready")
    again = [r.message for r in room.engine.records[before:] if r.taken]
    assert again[0] == m.SetEffects(writes=FIRE.writes)
    assert m.TellValues("tv-mapper", "orbits1d", {"gradient": "#00ffac"}) in again
    assert facts["connects"] == 2


def test_what_the_groups_run_and_what_is_still_moving_can_be_read_back():
    """What the setting watchdog reads while this engine holds the lights:
    the engine's own word for a group's effect and settings, how old that
    word is, and which settings a glide this side sent is still moving."""
    async def scenario(clock):
        room = Room(clock)
        await room.start()
        before = (room.remote.group_settings("crystal-mapper"), room.remote.in_flight("tv-mapper"))
        await room.fire()
        await asyncio.sleep(1.5)
        held = room.remote.group_settings("crystal-mapper")
        fresh = room.remote.groups_age_s()
        moving = room.remote.in_flight("crystal-mapper")
        await asyncio.sleep(17.0)
        late = room.remote.in_flight("crystal-mapper")
        await asyncio.sleep(2.0)
        landed = room.remote.in_flight("crystal-mapper")
        await room.remote.apply(STRIP_DRIFT)
        strip = room.remote.in_flight("tv-mapper")
        await room.remote.apply(m.MoveSettings("tv-mapper", "orbits1d", {"gradient": "#ff0000"}))
        jumped = room.remote.in_flight("tv-mapper")
        await room.engine.stop()
        await asyncio.sleep(8.0)
        gone = (room.remote.group_settings("crystal-mapper"), room.remote.groups_age_s())
        return before, held, fresh, moving, late, landed, strip, jumped, gone

    before, held, fresh, moving, late, landed, strip, jumped, gone = run_stepped(scenario)
    assert before == (None, frozenset())
    assert held == ("orbits", {"base_speed": 0.3, "blob_size": 2.5, "gradient": "#00ffac",
                               "phase": "charge", "phase_progress": 0.0})
    assert fresh <= 1.0
    # DRIFT is a 20 s glide: still moving 18.5 s in, landed 20.5 s in.
    assert (moving, late, landed) == (frozenset({"gradient"}), frozenset({"gradient"}),
                                      frozenset())
    assert (strip, jumped) == (frozenset({"gradient"}), frozenset())
    # An engine that has stopped answering is not taken at its last word.
    assert gone == (None, None)


# ── the looks ───────────────────────────────────────────────────────────────

def _look(scene: str) -> m.Look:
    return m.Look(key=m.look_key(scene, "set-evening", 0.5, None), version="v1",
                  scene=scene, color_set="set-evening", energy=0.5,
                  writes=(m.GroupWrite("tv-mapper", "melt", {"gradient": "#ff8800",
                                                              "speed": 0.2}),),
                  scene_name=scene, color_set_name="Evening")


def test_looks_the_engine_is_slow_to_keep_do_not_cost_the_music_show_its_turn():
    """Forty looks on an engine that takes 2.5 s over each message of them,
    longer than a read is given (2 s): they arrive a few a message on a
    connection of their own, and the music show keeps its connections, its
    turn and its status read, once a second, throughout."""
    looks = [_look(f"house-scene-{n}") for n in range(40)]

    async def scenario(clock):
        room = Room(clock)
        await room.start()
        await room.fire()
        room.engine.slow["keep-looks"] = 2.5
        asked = len(room.engine.of(m.GetStatus))
        reply = await room.remote.keep_looks(m.KeepLooks(looks=looks, whole=True))
        return room, reply, len(room.engine.of(m.GetStatus)) - asked, room.remote.has_turn

    room, reply, statuses, has_turn = run_stepped(scenario)
    assert reply == m.LooksHeld(ok=True, versions={look.key: "v1" for look in looks})
    assert room.engine.looks == {look.key: look for look in looks}
    kept = room.engine.of(m.KeepLooks)
    assert [(len(r.message.looks), r.message.whole) for r in kept] == [
        (16, True), (16, False), (8, False)]
    theirs = {r.connection for r in kept}
    assert len(theirs) == 1 and theirs.isdisjoint(
        r.connection for r in room.engine.records if not isinstance(r.message, m.KeepLooks))
    assert has_turn and room.engine.holder == "music"
    assert (room.remote.connects, len(room.engine.of(m.OfferBase))) == (1, 1)
    # Three messages of looks take 7.5 s.
    assert statuses >= 6
