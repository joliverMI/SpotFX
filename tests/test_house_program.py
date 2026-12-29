"""The music show follows the house program's mode while the other engine
holds the lights (spectra/services/house_program.py).

Intent (the change this was built to): the music engine reads a house
mode's "When music plays" and "Hue during music" from this process's house
layer today. While the other engine holds the lights that mode lives in the
house program beside it, so the music engine reads them from the house
program's status then, and from house.py as before otherwise. Under "keep
this look (flares only)" the house keeps its look and the music sends
nothing under it on the other engine; "follow the Hue Hold switch" acts as
"join the show" there. A house program that cannot be reached leaves the
last mode it gave in force, and the status says so. Its checks:

  * on today's system nothing changes: the house program is never asked
  * against a stand-in house program, each choice of both controls gives
    the music show the part today's system gives it
  * a mode change during a song takes effect as it does today
  * with the house program stopped the music show goes on
  * the mode's music levels go out at each start of the music show's turn

DJ's review of the first version (H1, H2) added: until the house program
has answered since the lights came to the other engine, at a restart or a
switch, the music show offers nothing, so a mode that ignores music or a
sleeping house never sees the music take the lights; an answer from before
a switch does not count. A reading of the installed house program added
the answer it gives before its first switch: no mode, no music part,
asleep.

The other engine is the recording stand-in (tests/engine_stand_in.py) on a
stepped clock, the house program tests/house_program_stand_in.py, and
today's house layer runs in test_house_lighting.py's world.
"""
from __future__ import annotations

import asyncio

import pytest
from engine_stand_in import StandIn, run_stepped
from house_program_stand_in import HouseStandIn, status_of
from test_house_lighting import _mode, _run, world  # noqa: F401 -- today's house layer

from fx import light_ownership
from spectra.engine_port import messages as m
from spectra.engine_port import remote, settings
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.remote import RemoteEngine
from spectra.models.house_mode import FixtureHook, HouseTarget
from spectra.services import house, house_program, show_output

ENGINE = light_ownership.ENGINE
SPECTRA = light_ownership.SPECTRA

MATRIX = HouseTarget(kind="category", id="Matrix")
SINGLES = HouseTarget(kind="category", id="Singles")
#: The crystal at 40 and the porch rail at 70 while music plays; nothing
#: set for the house's own look, so every level the room shows here is the
#: music show's.
MUSIC_LEVELS = [FixtureHook(target=MATRIX, music_level=40),
                FixtureHook(target=SINGLES, music_level=70)]
#: test_house_lighting.py's world resolves Matrix to dev-crystal and
#: Singles to dev-porch.
LEVELS = {"dev-crystal": 0.4, "dev-porch": 0.7}

#: The longest a change of the house program's mode takes to reach the
#: lights: the next read, the remote engine's next look, its pause rule and
#: a renewal already sent running its lease out.
LAPSE_S = (house_program.EVERY_S + remote.TICK_S + remote.PAUSE_AFTER_S
           + remote.TICK_S + remote.LEASE_S)


def _record_names(owner: str) -> None:
    """As a switch records it: whoever records the other engine raises the
    switch counter (fx/light_ownership.py)."""
    switch = light_ownership.load().switch + (1 if owner == ENGINE else 0)
    light_ownership._save(light_ownership.OwnershipRecord(owner=owner, switch=switch))


def _engine_holds_the_lights() -> None:
    _record_names(ENGINE)


class Room:
    """The other engine, the house program beside it and the music show's
    remote engine, as the app runs them: the house program read once a
    second, the music levels landing through show_output."""

    def __init__(self, clock, world, monkeypatch, status: dict) -> None:
        self.clock = clock
        self.engine = StandIn(clock=clock.seconds)
        self.house_side = HouseStandIn(status)
        monkeypatch.setattr(house_program, "fetch", self.house_side.fetch)
        world.house.deps.clock = clock.seconds
        self.remote = RemoteEngine(InProcessEngine(), connect=self.engine.connect,
                                   clock=clock.seconds, multiplier=lambda: 1.0)
        monkeypatch.setattr(show_output, "light_engine", lambda: self.remote)
        _engine_holds_the_lights()

    async def start(self) -> None:
        house_program.start()
        self.remote.start()
        await asyncio.sleep(2.0)

    def music_has_lights(self) -> bool:
        return self.engine.holder == "music" and self.remote.has_turn

    def levels_taken(self, since_s: float = 0.0) -> dict:
        return {light: r.message.level for r in self.engine.records
                if r.taken and isinstance(r.message, m.SetLevel) and r.at_s >= since_s
                for light in r.message.lights}

    def music_turn_starts(self) -> list[float]:
        return [at for at, _number, holder in self.engine.turns if holder == "music"]

    def offers_since(self, at_s: float) -> list[float]:
        return [r.at_s for r in self.engine.records
                if isinstance(r.message, m.OfferBase) and r.at_s >= at_s]

    async def lights_leave_and_come_back(self, while_away) -> float:
        """The record names today's system, then the other engine again, as
        a switch and a switch back do; light_engine() closes the remote
        engine as the lights leave and starts it on the first reach after
        they come back. `while_away` runs while today's system holds them.
        Returns the moment they came back."""
        _record_names(SPECTRA)
        self.remote.close()
        await asyncio.sleep(2.0)
        while_away()
        _record_names(ENGINE)
        back = self.clock.seconds()
        self.remote.start()
        return back


def _part(music_has_lights: bool, levels: dict) -> dict:
    return {"music_has_lights": music_has_lights,
            "scene_picks": house.scene_deferral() is None,
            "responses": house.response_deferral() is None,
            "levels": levels}


#: What today's system gives the music show under each "When music plays"
#: while a song plays: the full show has the lights and sets its levels;
#: calm keeps the house's scene and lets the music's responses through;
#: ignore keeps everything.
TODAY = {
    "show": {"music_has_lights": True, "scene_picks": True, "responses": True,
             "levels": LEVELS},
    "calm": {"music_has_lights": False, "scene_picks": False, "responses": True,
             "levels": {}},
    "ignore": {"music_has_lights": False, "scene_picks": False, "responses": False,
               "levels": {}},
}


@pytest.mark.parametrize("hue", ["hold", "join", "room"])
@pytest.mark.parametrize("policy", ["show", "calm", "ignore"])
def test_each_choice_gives_the_music_show_todays_part(world, monkeypatch, policy, hue):
    """"Hue during music" decides which Hue areas the house holds off the
    stream (today the Hue bridge, on the other engine the house program's
    set-house-hold); the music show's part on the lights is the same for
    each. Calm is the one choice that differs, as decided: the house keeps
    its look and the music's responses do not fire."""
    evening = _mode(world, "Evening", music=policy, music_hue=hue, fixtures=MUSIC_LEVELS,
                    transitions={"music_debounce_s": 0})

    _run(world.house.set_mode(mode="Evening", source="spectra"))
    world.state["playing"] = True
    _run(world.house.tick())
    today = _part(world.house.status_dict()["phase"] == "music",
                  show_output.base_snapshot()["levels"])
    show_output.set_base({}, {})

    async def scenario(clock):
        room = Room(clock, world, monkeypatch, status_of(evening, levels=LEVELS))
        await room.start()
        return room, _part(room.music_has_lights(), room.levels_taken())

    _room, other = run_stepped(scenario)
    assert today == TODAY[policy]
    if policy == "calm":
        assert other == {**TODAY["calm"], "responses": False}
        assert "the music sends nothing under it" in house.response_deferral()
    else:
        assert other == TODAY[policy]


def test_the_status_says_plainly_what_calm_and_room_do_on_the_other_engine(world, monkeypatch):
    calm = _mode(world, "Evening", music="calm", music_hue="room")

    async def scenario(clock):
        room = Room(clock, world, monkeypatch, status_of(calm))
        await room.start()
        return world.house.status_dict()

    status = run_stepped(scenario)
    assert status["house_program"]["music"]["music_sends"] == "nothing"
    # Both are what was built, not faults (DJ's review, L4): notes, not problems.
    assert status["notes"] == [
        "house mode 'Evening' (keep this look, flares only) keeps its look; on the "
        "engine that holds the lights now the music sends nothing under it, flares "
        "included",
        'Hue during music "follow the Hue Hold switch" acts as "join the show" while '
        'the other engine holds the lights: the house program does not follow the '
        'switch yet']
    assert status["problems"] == []


def test_a_mode_change_during_a_song_takes_effect_as_today(world, monkeypatch):
    """Today (test_house_lighting.py): a change between two full-show modes
    moves the music levels and the show keeps the room; a change to a mode
    that ignores music gives the room back to the house at once; back to
    the full show, music takes it again."""
    standard = _mode(world, "Standard", fixtures=[FixtureHook(target=MATRIX, music_level=80)],
                     transitions={"music_debounce_s": 0})
    evening = _mode(world, "Evening", ha_aliases=["Evening"],
                    fixtures=[FixtureHook(target=MATRIX, music_level=30)],
                    transitions={"music_debounce_s": 0})
    tv = _mode(world, "TV", ha_aliases=["TV"], music="ignore")

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch,
                    status_of(standard, levels={"dev-crystal": 0.8}))
        await room.start()
        seen = {"standard": (room.music_has_lights(), room.levels_taken())}

        room.house_side.status = status_of(evening, levels={"dev-crystal": 0.3})
        at = clock.seconds()
        await asyncio.sleep(house_program.EVERY_S + 0.5)
        seen["evening"] = (room.music_has_lights(), room.levels_taken(at),
                           room.music_turn_starts())

        room.house_side.status = status_of(tv)
        at = clock.seconds()
        while room.engine.holder == "music" and clock.seconds() < at + 30:
            await asyncio.sleep(0.05)
        seen["tv"] = (clock.seconds() - at, room.engine.holder,
                      house.scene_deferral(), house.response_deferral())
        written = len(room.engine.records)
        await asyncio.sleep(5.0)
        seen["tv_writes"] = [r.message for r in room.engine.records[written:] if r.taken]

        room.house_side.status = status_of(standard, levels={"dev-crystal": 0.8})
        at = clock.seconds()
        await asyncio.sleep(house_program.EVERY_S + 1.0)
        seen["standard_again"] = (room.music_has_lights(), room.levels_taken(at))
        return seen

    seen = run_stepped(scenario)
    assert seen["standard"] == (True, {"dev-crystal": 0.8})
    has_lights, levels, turns = seen["evening"]
    assert (has_lights, levels, len(turns)) == (True, {"dev-crystal": 0.3}, 1)
    took_s, holder, scene, response = seen["tv"]
    assert took_s <= LAPSE_S and holder is None
    assert scene == "house mode 'TV' keeps its look while music plays (ignore)"
    assert response == "house mode 'TV' ignores music"
    assert seen["tv_writes"] == []
    assert seen["standard_again"] == (True, {"dev-crystal": 0.8})


def test_a_full_show_mode_keeps_the_music_show_through_its_debounce(world, monkeypatch):
    """Today the room goes back to the house only once music has been
    stopped for the mode's debounce, and at once when the song moves to a
    player outside the allowed list."""
    standard = _mode(world, "Standard", transitions={"music_debounce_s": 20})
    mismatch = {"now": False}
    world.house.deps.music_device_mismatch = lambda: mismatch["now"]

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(standard))
        await room.start()
        world.state["playing"] = False
        stopped = clock.seconds()
        await asyncio.sleep(15.0)
        within = room.music_has_lights()
        while room.engine.holder == "music" and clock.seconds() < stopped + 60:
            await asyncio.sleep(0.05)
        back_after = clock.seconds() - stopped

        world.state["playing"] = True
        await asyncio.sleep(2.0)
        again = room.music_has_lights()
        world.state["playing"] = False
        mismatch["now"] = True
        moved = clock.seconds()
        while room.engine.holder == "music" and clock.seconds() < moved + 60:
            await asyncio.sleep(0.05)
        return within, back_after, again, clock.seconds() - moved

    within, back_after, again, moved_after = run_stepped(scenario)
    assert within is True
    assert 20 <= back_after <= 20 + remote.PAUSE_AFTER_S + 2 * remote.TICK_S + remote.LEASE_S
    assert again is True
    assert moved_after <= remote.PAUSE_AFTER_S + 2 * remote.TICK_S + remote.LEASE_S


def test_with_the_house_program_stopped_the_music_show_goes_on(world, monkeypatch):
    standard = _mode(world, "Standard", fixtures=MUSIC_LEVELS,
                     transitions={"music_debounce_s": 0})

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(standard, levels=LEVELS))
        await room.start()
        room.house_side.stopped = True
        await asyncio.sleep(10.0)
        status = world.house.status_dict()
        playing_on = room.music_has_lights()
        # a song ends and the next one starts: the last mode still decides
        world.state["playing"] = False
        await asyncio.sleep(5.0)
        between = room.engine.holder
        world.state["playing"] = True
        at = clock.seconds()
        await asyncio.sleep(2.0)
        return (status, playing_on, between, room.music_has_lights(), room.levels_taken(at),
                room.house_side.asked)

    status, playing_on, between, next_song, levels, asked = run_stepped(scenario)
    assert playing_on is True
    assert between is None
    assert (next_song, levels) == (True, LEVELS)
    assert asked > 10
    program = status["house_program"]
    assert program["reachable"] is False and program["mode"]["name"] == "Standard"
    assert "ConnectionRefusedError" in program["error"]
    said = ("the house program at 127.0.0.1:8738 is not answering; the music show keeps "
            "to the mode it last gave, 'Standard'")
    assert program["problem"] == said and said in status["problems"]


def test_a_stopped_house_program_that_last_gave_ignore_keeps_the_music_off(world, monkeypatch):
    tv = _mode(world, "TV", music="ignore")

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(tv))
        await room.start()
        room.house_side.stopped = True
        await asyncio.sleep(10.0)
        return room.engine.of(m.OfferBase), house.response_deferral()

    offers, response = run_stepped(scenario)
    assert offers == []
    assert response == "house mode 'TV' ignores music"


@pytest.mark.parametrize("first_answer", ["ignore", "show"])
def test_until_the_house_program_answers_the_music_show_offers_nothing(world, monkeypatch,
                                                                       first_answer):
    """DJ's review, H1: a restart with the house program not answering, a
    song playing. Nothing is offered and music changes nothing until its
    first answer, late as it is; from then its mode decides."""
    tv = _mode(world, "TV", music="ignore")
    standard = _mode(world, "Standard", transitions={"music_debounce_s": 0})
    mode = tv if first_answer == "ignore" else standard

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(mode))
        room.house_side.stopped = True
        await room.start()
        await asyncio.sleep(8.0)
        before = (room.offers_since(0.0), house.scene_deferral(), house.response_deferral(),
                  world.house.status_dict())
        room.house_side.stopped = False
        answered = clock.seconds()
        await asyncio.sleep(house_program.EVERY_S + 3.0)
        return before, answered, room.offers_since(0.0), room.music_has_lights()

    before, answered, offers, music = run_stepped(scenario)
    offers_before, scene, response, status = before
    assert offers_before == []
    assert scene == response == house_program.WAITING_SAYS
    said = ("the house program at 127.0.0.1:8738 is not answering, so the music show "
            "offers nothing until it does")
    assert status["house_program"]["problem"] == said and said in status["problems"]
    if first_answer == "ignore":
        assert (offers, music) == ([], False)
    else:
        assert offers and min(offers) >= answered and music is True


def test_a_house_program_that_answers_too_late_never_lets_the_music_in_first(world,
                                                                          monkeypatch):
    """DJ's review, H2's second half: a first read that times out must not
    end the wait. Each answer takes longer than the reader waits; then the
    house program answers in time, with a mode that ignores music."""
    tv = _mode(world, "TV", music="ignore")

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(tv))
        room.house_side.delay_s = house_program.READ_TIMEOUT_S + 2.0
        await room.start()
        await asyncio.sleep(12.0)
        late = (room.offers_since(0.0), world.house.status_dict()["house_program"])
        room.house_side.delay_s = 0.0
        await asyncio.sleep(house_program.EVERY_S + 3.0)
        return late, room.offers_since(0.0), house.response_deferral()

    (offers_late, program), offers, response = run_stepped(scenario)
    assert offers_late == []
    assert program["reachable"] is False and program["error"] == "TimeoutError"
    assert program["waiting"] is True and program["mode"] is None
    assert offers == []
    assert response == "house mode 'TV' ignores music"


@pytest.mark.parametrize("answer_after_the_switch", ["ignore", "show"])
def test_after_a_switch_the_mode_from_before_does_not_count(world, monkeypatch,
                                                            answer_after_the_switch):
    """DJ's review, H2: the music show had the lights under a full-show
    mode; the lights went to today's system, the house program moved to a
    mode that ignores music and grew slow. On the switch back nothing is
    offered before its fresh answer, and the mode from before is not shown
    as the one in force."""
    standard = _mode(world, "Standard", transitions={"music_debounce_s": 0})
    tv = _mode(world, "TV", music="ignore")
    after = tv if answer_after_the_switch == "ignore" else standard

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(standard))
        await room.start()
        before = room.music_has_lights()

        def house_moves_on():
            room.house_side.status = status_of(after)
            room.house_side.delay_s = house_program.READ_TIMEOUT_S + 2.0

        back = await room.lights_leave_and_come_back(house_moves_on)
        await asyncio.sleep(0.5)
        at_once = (room.offers_since(back), house.scene_deferral(),
                   world.house.status_dict()["house_program"])
        await asyncio.sleep(8.0)
        slow = room.offers_since(back)
        room.house_side.delay_s = 0.0
        answered = clock.seconds()
        await asyncio.sleep(house_program.EVERY_S + 3.0)
        return before, at_once, slow, answered, room.offers_since(back)

    before, at_once, slow, answered, offers = run_stepped(scenario)
    assert before is True
    offers_at_once, scene, program = at_once
    assert offers_at_once == [] and slow == []
    assert scene == house_program.WAITING_SAYS
    assert program["mode"] is None and program["waiting"] is True
    if answer_after_the_switch == "ignore":
        assert offers == []
    else:
        assert offers and min(offers) >= answered


def test_a_read_under_way_across_a_switch_is_not_taken_as_an_answer(world, monkeypatch):
    """DJ's review, H2, the same rule for a read that was asked before the
    lights left and answers after they came back: it tells of the mode
    before the switch, so it does not count either."""
    standard = _mode(world, "Standard", transitions={"music_debounce_s": 0})
    tv = _mode(world, "TV", music="ignore")

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(standard))
        # Each answer takes 2.5 s, within what the reader waits: asked at
        # 0, 3.5 and 7 s, answered at 2.5, 6 and 9.5 s.
        room.house_side.delay_s = 2.5
        house_program.start()
        room.remote.start()
        await asyncio.sleep(4.0)
        # the read asked at 3.5 s, while Standard was the mode, is under way
        room.house_side.status = status_of(tv)
        _record_names(SPECTRA)
        room.remote.close()
        await asyncio.sleep(0.5)
        _record_names(ENGINE)
        back = clock.seconds()
        room.remote.start()
        await asyncio.sleep(2.5)
        after_the_old_read = (house_program.status()["mode"], room.offers_since(back))
        await asyncio.sleep(6.0)
        return after_the_old_read, room.offers_since(back), house.response_deferral()

    (mode, offers_then), offers, response = run_stepped(scenario)
    assert mode is None and offers_then == []
    assert offers == []
    assert response == "house mode 'TV' ignores music"


def test_the_answer_before_the_first_switch_runs_the_music_as_with_no_mode(world,
                                                                        monkeypatch):
    """A reading of the installed house program: before its
    first switch it answers with no mode, house lighting off, asleep, and
    no music, colour or scene part at all. With no mode the music show here
    follows the music whether or not the house sleeps (house.py has no
    sleep rule for it), so it does there too."""
    answer = status_of(None, enabled=False, media_lighting=False, asleep=True)
    assert {"music", "colour", "scene"}.isdisjoint(answer)

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, answer)
        await room.start()
        return (room.music_has_lights(), house.scene_deferral(), house.response_deferral(),
                world.house.status_dict())

    music, scene, response, status = run_stepped(scenario)
    assert music is True
    assert scene is None and response is None
    program = status["house_program"]
    assert (program["reachable"], program["waiting"], program["mode"], program["asleep"],
            program["problem"]) == (True, False, None, True, None)


def test_an_answer_with_no_music_quiet_time_keeps_todays_default(world, monkeypatch):
    """DJ's review, M1: an answer that gives no
    music.debounce_s falls back to the quiet time a mode has here when it
    sets none, and the status says so."""
    standard = _mode(world, "Standard")
    answer = status_of(standard)
    del answer["music"]["debounce_s"]
    default_s = standard.transitions.music_debounce_s

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, answer)
        await room.start()
        world.state["playing"] = False
        stopped = clock.seconds()
        await asyncio.sleep(default_s - 5.0)
        within = room.music_has_lights()
        while room.engine.holder == "music" and clock.seconds() < stopped + 2 * default_s:
            await asyncio.sleep(0.05)
        return within, clock.seconds() - stopped, world.house.status_dict()

    within, back_after, status = run_stepped(scenario)
    assert within is True
    assert default_s <= back_after <= (default_s + remote.PAUSE_AFTER_S + 2 * remote.TICK_S
                                       + remote.LEASE_S)
    assert status["house_program"]["music"]["debounce_said"] is False
    assert status["notes"] == [
        "the house program gives no music quiet time for house mode 'Standard', so the "
        f"music show keeps today's default of {default_s:g} s"]


def test_asking_whether_music_has_the_lights_moves_nothing(world, monkeypatch):
    """DJ's review, L1: only the remote engine's own look moves the music
    show's hold; a deferral asked any number of times does not."""
    standard = _mode(world, "Standard", transitions={"music_debounce_s": 20})
    house_side = HouseStandIn(status_of(standard))
    monkeypatch.setattr(house_program, "fetch", house_side.fetch)
    _engine_holds_the_lights()
    _run(house_program.step())
    world.state["playing"] = True
    for _ in range(5):
        assert house.scene_deferral() is None
    held_before = house_program.status()["music"]["has_lights"]
    assert house_program.music_show_wanted() is True
    assert (held_before, house_program.status()["music"]["has_lights"]) == (False, True)


def test_a_failing_level_write_is_logged_once(world, monkeypatch, caplog):
    """DJ's review, L2: a fault in setting the music levels is one log line,
    not one a second."""
    standard = _mode(world, "Standard", fixtures=MUSIC_LEVELS)
    house_side = HouseStandIn(status_of(standard, levels=LEVELS))
    monkeypatch.setattr(house_program, "fetch", house_side.fetch)

    def refuse(*_args, **_kwargs):
        raise RuntimeError("the base cannot be set")

    monkeypatch.setattr(show_output, "set_base", refuse)
    _engine_holds_the_lights()
    for _ in range(5):
        _run(house_program.step())
    failed = [r for r in caplog.records if "could not set the music levels" in r.getMessage()]
    assert len(failed) == 1


def test_an_unreadable_house_address_leaves_the_other_settings_alone(world):
    """DJ's review, L3: the house address is the one an operator writes by
    hand at the first switch; a typo in it keeps the engine's own address
    and the mirror, asks the house program at the default, and says so."""
    from spectra import config as spectra_config
    spectra_config.ENGINE_LINK_FILE.parent.mkdir(parents=True, exist_ok=True)
    spectra_config.ENGINE_LINK_FILE.write_text(
        '{"address": "127.0.0.1:9100", "mirror": true, "house": "127.0.0.1"}')
    link = settings.load()
    assert (link.address, link.mirror, link.house_address, link.problem) == (
        "127.0.0.1:9100", True, "127.0.0.1:8738", None)
    _engine_holds_the_lights()
    said = ('the engine link settings\' house address is "host:port", not \'127.0.0.1\', '
            'so the house program is asked at 127.0.0.1:8738')
    assert said in world.house.status_dict()["problems"]


def test_the_music_levels_go_out_at_each_start_of_the_music_turn(world, monkeypatch):
    """The house program's status says the music show sets these, as the
    house's writes wait for its own turn, and every turn starts from nothing
    the last holder left."""
    standard = _mode(world, "Standard", fixtures=MUSIC_LEVELS,
                     transitions={"music_debounce_s": 0})

    async def scenario(clock):
        world.state["playing"] = True
        room = Room(clock, world, monkeypatch, status_of(standard, levels=LEVELS))
        await room.start()
        first = room.levels_taken()
        world.state["playing"] = False
        await asyncio.sleep(6.0)
        lapsed = room.engine.holder
        world.state["playing"] = True
        await asyncio.sleep(2.0)
        starts = room.music_turn_starts()
        return first, lapsed, starts, room.levels_taken(starts[-1])

    first, lapsed, starts, second = run_stepped(scenario)
    assert first == LEVELS
    assert lapsed is None
    assert len(starts) == 2
    assert second == LEVELS


def test_on_todays_system_the_house_program_is_never_asked(world, monkeypatch):
    standard = _mode(world, "Standard", fixtures=MUSIC_LEVELS)
    house_side = HouseStandIn(status_of(standard, levels=LEVELS))
    monkeypatch.setattr(house_program, "fetch", house_side.fetch)
    _run(world.house.set_mode(mode="Standard", source="spectra"))
    world.state["playing"] = True
    _run(world.house.tick())
    base = show_output.base_snapshot()
    for _ in range(3):
        _run(house_program.step())
    assert house_side.asked == 0
    assert show_output.base_snapshot() == base
    assert house_program.music_show_wanted() is True
    world.state["playing"] = False
    assert house_program.music_show_wanted() is False
    assert world.house.status_dict()["house_program"]["in_charge"] is False


def test_the_answer_is_read_over_http_and_kept_when_the_program_stops(world):
    evening = _mode(world, "Evening", music="show", music_hue="join")
    _engine_holds_the_lights()

    async def scenario():
        house_side = await HouseStandIn(status_of(evening)).serve()
        settings.save(house=f"127.0.0.1:{house_side.port}")
        await house_program.step()
        answering = house_program.status()
        await house_side.close()
        await house_program.step()
        return house_side.port, answering, house_program.status()

    port, answering, stopped = asyncio.run(scenario())
    assert (answering["reachable"], answering["mode"], answering["music"]["policy"],
            answering["music"]["hue"]) == (True, {"id": evening.id, "name": "Evening"},
                                           "show", "join")
    assert stopped["reachable"] is False
    assert stopped["mode"] == {"id": evening.id, "name": "Evening"}
    assert stopped["problem"] == (
        f"the house program at 127.0.0.1:{port} is not answering; the music show keeps "
        "to the mode it last gave, 'Evening'")
