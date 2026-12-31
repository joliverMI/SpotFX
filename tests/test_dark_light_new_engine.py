"""The room bar's Mode (Hybrid, Dark, Light) while the new engine holds the
lights.

Intent (the request this part was built to): a Dark, Light or Hybrid chosen
on the room bar while the new engine holds the lights reaches those lights
when the music show takes its turn, changes nothing in a quiet house (his
choice: nothing moves until music plays, and the show then starts in step
with the song), and gives the same result as on today's system. The defect
it fixes: the mode read the lights through fx_seam, which refuses while the
new engine holds them, so every choice answered "handover-in-progress" and
nothing applied it when music started.

Every test runs against the recording stand-in (tests/engine_stand_in.py)
on a stepped clock; none opens a socket. Its catalogue is the room's own
shape: the crystal (Matrix), the TV strip (Strips) and two Singles groups,
which the mode leaves alone by default (dark_light_shield_categories).
"""
from __future__ import annotations

import asyncio
import json

from engine_stand_in import StandIn, run_stepped

from spectra import engine_port
from spectra.engine_port import messages as m
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.remote import RemoteEngine
from spectra.services import dark_light
from spectra.services import engine as engine_service
from spectra.services.room_controls import RoomControlState, save_room_controls

SHIELDED_BY_DEFAULT = ["Singles"]
# Orbits V2 as a scene fire sends it to the crystal and its strip, the
# strip wearing its colour set's authored background, from
# tests/fixtures/engine_writes/fina_analysed.log and dopamine_full.log.
FIRE = m.SetEffects(writes=[
    m.GroupWrite("crystal-mapper", "orbits",
                 {"base_speed": 0.3, "blob_size": 2.5, "gradient": "#008aff"}),
    m.GroupWrite("tv-mapper", "orbits1d",
                 {"base_speed": 0.5, "blob_size": 2.0, "gradient": "#008aff",
                  "background_color": "#000000", "background_brightness": 0.6})],
    cut=True)
SINGLES = m.SetEffects(writes=[
    m.GroupWrite("hues", "pulse", {"beat_ms": 0.0, "energy": 0.5, "gradient": "#008aff"}),
    m.GroupWrite("single-color-effect", "pulse",
                 {"beat_ms": 0.0, "energy": 0.5, "gradient": "#008aff"})], cut=True)
# RoomControlState's own Light background.
LIGHT = {"background_color": "#201830", "background_brightness": 0.3}


class Room:
    """The stand-in engine and the music show's program on it, reached as
    light_engine() while the record names the new engine."""

    def __init__(self, clock, monkeypatch, categories=None) -> None:
        self.engine = StandIn(clock=clock.seconds, categories=categories)
        self.song_plays = False
        self.remote = RemoteEngine(InProcessEngine(), connect=self.engine.connect,
                                   playing=lambda: self.song_plays, clock=clock.seconds,
                                   multiplier=lambda: 1.0)
        monkeypatch.setattr(engine_port, "light_engine", lambda: self.remote)

    async def start(self) -> None:
        self.remote.start()
        await asyncio.sleep(1.5)

    async def fire(self) -> None:
        await self.remote.apply(FIRE)
        await self.remote.apply(SINGLES)

    def taken(self, since: int = 0) -> list[m.Message]:
        return self.engine.writes()[since:]


async def _mode(mode: str) -> dict:
    controls = RoomControlState(display_mode=mode)
    save_room_controls(controls)
    return await dark_light.reconcile(mode, controls.dark_light_shield_categories,
                                      controls.dark_light_shield_virtuals,
                                      controls.display_light_bg_color,
                                      controls.display_light_bg_brightness)


def _locks(writes: list[m.Message]) -> dict[str, bool]:
    return {w.group: w.patch["dark_lock"] for w in writes
            if isinstance(w, m.SetGroupConfig) and "dark_lock" in w.patch}


def _backgrounds(writes: list[m.Message]) -> dict[str, dict]:
    """What each group's effect was last told of its background."""
    out: dict[str, dict] = {}
    for write in writes:
        if isinstance(write, m.SetEffects):
            for one in write.writes:
                bg = {k: v for k, v in one.config.items() if k.startswith("background_")}
                if bg:
                    out.setdefault(one.group, {}).update(bg)
    return out


def test_dark_in_a_quiet_house_changes_nothing_until_the_music_show_has_the_lights(monkeypatch):
    async def scenario(clock):
        room = Room(clock, monkeypatch)
        await room.start()
        await room.fire()
        result = await _mode("dark")
        await asyncio.sleep(2.0)
        quiet = room.taken()
        room.song_plays = True
        await asyncio.sleep(1.5)
        return room, result, quiet

    room, result, quiet = run_stepped(scenario)
    assert result["status"] == "dark"
    assert result["locked"] == []
    assert result["waits_for_music"] == ["crystal-mapper", "hues", "single-color-effect",
                                         "tv-mapper"]
    assert result["shielded"] == ["hues", "single-color-effect"]
    assert "unconfirmed" not in result
    assert quiet == []
    assert room.engine.of(m.OfferBase)[0].at_s > 3.5
    # The turn starts with the locks, before the effects they clamp.
    turn = room.taken()
    assert _locks(turn) == {"crystal-mapper": True, "tv-mapper": True,
                            "hues": False, "single-color-effect": False}
    first_effect = next(i for i, w in enumerate(turn) if isinstance(w, m.SetEffects))
    assert all(i < first_effect for i, w in enumerate(turn)
               if isinstance(w, m.SetGroupConfig))
    assert room.engine.refused() == []


def test_dark_then_hybrid_in_the_music_turn_lock_and_unlock_at_once(monkeypatch):
    async def scenario(clock):
        room = Room(clock, monkeypatch)
        room.song_plays = True
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        before = len(room.taken())
        dark = await _mode("dark")
        dark_writes = room.taken(before)
        before = len(room.taken())
        hybrid = await _mode("default")
        hybrid_writes = room.taken(before)
        # The song stops and plays again: the next turn starts from nothing.
        room.song_plays = False
        await asyncio.sleep(4.0)
        before = len(room.taken())
        room.song_plays = True
        await asyncio.sleep(1.5)
        return dark, dark_writes, hybrid, hybrid_writes, room.taken(before)

    dark, dark_writes, hybrid, hybrid_writes, next_turn = run_stepped(scenario)
    assert dark["locked"] == ["crystal-mapper", "tv-mapper"]
    assert "waits_for_music" not in dark
    assert _locks(dark_writes) == {"crystal-mapper": True, "tv-mapper": True,
                                   "hues": False, "single-color-effect": False}
    assert hybrid["status"] == "default"
    assert hybrid["locked"] == [] and hybrid["restored"] == []
    # As on today's system while music plays: the clamped backgrounds stay
    # until the show's next fire.
    assert hybrid["repaint_skipped"] == "music_playing"
    assert _locks(hybrid_writes) == {"crystal-mapper": False, "tv-mapper": False,
                                     "hues": False, "single-color-effect": False}
    assert _backgrounds(hybrid_writes) == {}
    # The next turn carries the scene's own background, never Dark's clamp.
    assert _locks(next_turn) == {"crystal-mapper": False, "tv-mapper": False,
                                 "hues": False, "single-color-effect": False}
    assert _backgrounds(next_turn)["tv-mapper"] == {"background_color": "#000000",
                                                    "background_brightness": 0.6}


def test_light_paints_the_background_and_hybrid_puts_the_scene_own_back(monkeypatch):
    async def scenario(clock):
        room = Room(clock, monkeypatch)
        room.song_plays = True
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        before = len(room.taken())
        light = await _mode("light")
        light_writes = room.taken(before)
        before = len(room.taken())
        hybrid = await _mode("default")
        return light, light_writes, hybrid, room.taken(before)

    light, light_writes, hybrid, hybrid_writes = run_stepped(scenario)
    assert light["lit"] == ["crystal-mapper", "tv-mapper"]
    assert light["locked"] == []
    paint = [w for w in light_writes if isinstance(w, m.SetEffects)]
    assert len(paint) == 1
    # The two background keys only, on the effect each group runs.
    assert {(w.group, w.effect_type): w.config for w in paint[0].writes} == {
        ("crystal-mapper", "orbits"): LIGHT, ("tv-mapper", "orbits1d"): LIGHT}
    assert hybrid["restored"] == ["crystal-mapper", "tv-mapper"]
    assert "repaint_skipped" not in hybrid
    # The strip's colour set authored its own; the crystal's fire authored
    # none, so it gets today's fallback.
    assert _backgrounds(hybrid_writes) == {
        "tv-mapper": {"background_color": "#000000", "background_brightness": 0.6},
        "crystal-mapper": {"background_color": "#000000", "background_brightness": 1.0}}


def test_a_mode_stored_before_the_new_engine_took_the_lights_shows_at_the_turn_start(monkeypatch):
    """No reconcile ran on this engine: the mode was chosen on today's
    system, or before this process started, and the state is empty. The
    turn start names every group's dark_lock, unlocked ones too: a lock
    left from before this process started would otherwise stay on."""
    async def scenario(clock, mode):
        save_room_controls(RoomControlState(display_mode=mode))
        room = Room(clock, monkeypatch)
        await room.start()
        await room.fire()
        room.song_plays = True
        await asyncio.sleep(1.5)
        return room.taken()

    def locks_go_first(turn):
        first_effect = next(i for i, w in enumerate(turn) if isinstance(w, m.SetEffects))
        return all(i < first_effect for i, w in enumerate(turn)
                   if isinstance(w, m.SetGroupConfig))

    dark_turn = run_stepped(lambda clock: scenario(clock, "dark"))
    assert _locks(dark_turn) == {"crystal-mapper": True, "tv-mapper": True,
                                 "hues": False, "single-color-effect": False}
    assert locks_go_first(dark_turn)

    light_turn = run_stepped(lambda clock: scenario(clock, "light"))
    assert _locks(light_turn) == {"crystal-mapper": False, "tv-mapper": False,
                                  "hues": False, "single-color-effect": False}
    assert locks_go_first(light_turn)
    assert _backgrounds(light_turn) == {"crystal-mapper": LIGHT, "tv-mapper": LIGHT}

    # Hybrid adds nothing at the turn start, as house.py's resync does
    # nothing in Hybrid on today's engine.
    hybrid_turn = run_stepped(lambda clock: scenario(clock, "default"))
    assert _locks(hybrid_turn) == {}


def test_a_write_the_engine_refuses_is_named_unconfirmed(monkeypatch):
    async def scenario(clock):
        room = Room(clock, monkeypatch)
        room.song_plays = True
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        room.engine.refusing["set-group-config"] = m.Refusal(
            "failed", "the group's config did not save")
        return await _mode("dark")

    result = run_stepped(scenario)
    assert result["locked"] == []
    assert result["unconfirmed"] == ["crystal-mapper", "hues", "single-color-effect",
                                     "tv-mapper"]
    assert "waits_for_music" not in result


# Since the Mode reached the new engine (#677), the shield's categories are
# the engine's catalogue's names: a Singles the engine names otherwise left
# nothing shielded, and Dark clamped the singles. The ask: say so by name,
# and spare those lights.

def test_a_shield_category_the_engine_does_not_know_is_named_and_still_spared(
        monkeypatch, tmp_path):
    from fx import device_model
    # This process's own device model, as storage/device_categories.json
    # lists the room: the singles under Singles.
    own = tmp_path / "device_categories.json"
    own.write_text(json.dumps({"singles": {
        "id": "singles", "name": "Singles", "parent_id": None,
        "virtuals": ["hues", "single-color-effect"], "effects": ["pulse"],
        "sort_order": 3, "role": None}}), encoding="utf-8")
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", own)
    # The engine's catalogue calls them something else.
    renamed = {"Matrix": ["crystal-mapper"], "Strips": ["tv-mapper"],
               "Single lights": ["hues", "single-color-effect"]}

    async def pressed(clock):
        room = Room(clock, monkeypatch, categories=renamed)
        room.song_plays = True
        await room.start()
        await room.fire()
        await asyncio.sleep(0.5)
        before = len(room.taken())
        return await _mode("dark"), room.taken(before)

    async def stored(clock):
        save_room_controls(RoomControlState(display_mode="dark"))
        room = Room(clock, monkeypatch, categories=renamed)
        await room.start()
        await room.fire()
        room.song_plays = True
        await asyncio.sleep(1.5)
        # The review of #678, F4: no Mode press reports it here, so the
        # engine status the room bar polls does.
        named = engine_service.status()["unknown_shield_categories"]
        save_room_controls(RoomControlState(display_mode="default"))
        return room.taken(), (named, engine_service.status()["unknown_shield_categories"])

    result, writes = run_stepped(pressed)
    assert result["unknown_shield_categories"] == ["Singles"]
    assert result["shielded"] == ["hues", "single-color-effect"]
    assert result["locked"] == ["crystal-mapper", "tv-mapper"]
    assert _locks(writes) == {"crystal-mapper": True, "tv-mapper": True,
                              "hues": False, "single-color-effect": False}
    # A Dark stored before the turn starts spares them too.
    turn, named = run_stepped(stored)
    assert _locks(turn) == {"crystal-mapper": True, "tv-mapper": True,
                            "hues": False, "single-color-effect": False}
    assert named == (["Singles"], [])


def test_the_status_key_reads_no_settings_file_on_todays_engine(monkeypatch):
    """The review of #684, finding 4: every status poll read
    room_controls.json for an answer that is always empty there."""
    from spectra.services import room_controls
    reads = []
    monkeypatch.setattr(room_controls, "load_room_controls",
                        lambda: reads.append(1) or RoomControlState(display_mode="dark"))
    assert dark_light.unknown_shield_categories() == []
    assert reads == []
