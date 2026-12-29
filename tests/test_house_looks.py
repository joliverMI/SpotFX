"""The look export: every house scene worked out as a finished look.

Intent (spectra/services/house_looks.py, docs/agents/engine-port.md "House
looks"): every scene in a house mode's or a season's pool, in every colour
card those pools can choose, is worked out through the house's own scene
fire and kept as a look, with no music state; a look's version follows its
scene, its colour cards and the code that built it, so saving one scene or
colour set rebuilds just the looks that use it; one look is built on request
for any scene, colour set and energy, and an unknown name is refused by name;
the engine is sent its copy through EnginePort; and nothing in the house
changes, because the export only records. From the review of pull request
625: a refresh runs on the loop that times the lights' triggers, so it
parses each store once, not once a look; the display mode the house fires at
is part of a version; and the watcher's first refresh waits one interval, so
it does not land while the process is starting. From the review of pull
request 628: a look built on request reads each store once too, and a
refresh gives the loop a turn between reading the stores and working out the
pools. From the request for the engine on a socket: Disco Lights keeps that
engine's copy of the looks current, while it holds the lights and while the
mirror copies to it.

His house content as the seed scripts write it (tests/house_world.py), in
tmp_path. Nothing here reaches a light, the live services or the network;
the engine on a socket is the recording stand-in (tests/engine_stand_in.py).
The frames a look shows are compared with the house fire's in
tests/test_house_look_frames.py.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from collections import Counter
from pathlib import Path

import pytest
from engine_stand_in import HOST, StandIn, until
from fastapi import FastAPI
from fastapi.testclient import TestClient

import house_world
from fx import light_ownership as lo
from spectra import config
from spectra.engine_port import light_engine
from spectra.engine_port import messages as m
from spectra.engine_port import remote as remote_engine
from spectra.engine_port import settings as engine_settings
from spectra.engine_port.in_process import InProcessEngine
from spectra.services import fx_seam, house_looks, scene_sequencer

STORES = ("SCENES_FILE", "COLOR_SETS_FILE", "HOUSE_MODES_FILE", "SEASONS_FILE")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """His scenes, colour sets, house modes and seasons, and a fresh engine."""
    import spectra.engine_port as engine_port
    from fx import device_model
    for name in STORES:
        monkeypatch.setattr(config, name, tmp_path / "storage" / f"{name.lower()}.json")
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")
    monkeypatch.setattr(engine_port, "_engine", InProcessEngine())
    written = house_world.write(config.SCENES_FILE, config.COLOR_SETS_FILE,
                                config.HOUSE_MODES_FILE, config.SEASONS_FILE,
                                device_model.CATEGORIES_FILE)
    written["modes"] = json.loads(config.HOUSE_MODES_FILE.read_text(encoding="utf-8"))
    return written


def _named(world, looks) -> set:
    """(scene, colour card, member) by name, for each look."""
    scenes, cards = world["scenes"], world["cards"]
    return {(scenes[lk.scene]["name"], cards[lk.color_set]["name"],
             cards[lk.member]["name"] if lk.member else None) for lk in looks}


def _save_one_field(path, record_id: str, field: list, value, *, rename: bool) -> None:
    """Save one stored record as a one-field save does: patch the one raw
    field. `rename` writes the file the way scene_store saves it (a new file
    renamed over the old); otherwise it is rewritten in place, the way
    spot-effects saves colour sets."""
    data = json.loads(path.read_text(encoding="utf-8"))
    node = data[record_id]
    for step in field[:-1]:
        node = node[step]
    node[field[-1]] = value
    text = json.dumps(data, indent=2)
    if rename:
        saving = path.with_name(path.name + ".saving")
        saving.write_text(text, encoding="utf-8")
        os.replace(saving, path)
    else:
        path.write_text(text, encoding="utf-8")


def _held() -> dict:
    """{key: version} of every look the engine holds."""
    looks = asyncio.run(light_engine().get_looks(m.GetLooks())).looks
    return {lk.key: lk.version for lk in looks}


def _versions() -> dict:
    return {lk.key: lk.version for lk in house_looks.looks()}


def _count_reads(monkeypatch) -> Counter:
    """How many times each file is read from here on."""
    reads: Counter = Counter()
    read_text = Path.read_text

    def counted(path, *args, **kwargs):
        reads[path] += 1
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    return reads


def test_every_pool_scene_gets_a_look_in_every_colour_its_pools_choose(world):
    asyncio.run(house_looks.refresh())
    looks = house_looks.looks()
    named = _named(world, looks)
    calm = ("Calm - Purple", "Calm - Green", "Calm - Cyan")
    # Standard: House Star in the Calm group, each member as the group wears
    # it and as a set named by its own id
    assert {("House Star", "Calm", member) for member in calm} <= named
    assert {("House Star", member, None) for member in calm} <= named
    # Dim: the house fish and both holiday scenes in Night Light
    dim = ("House Fish", "Holiday Twinkle", "Holiday Chase")
    assert {(scene, "Night Light", None) for scene in dim} <= named
    # seasons laid over the modes: Halloween over Dim, Winter over Standard
    assert {(scene, "Halloween", None) for scene in dim} <= named
    assert ("House Star", "Winter Frost", None) in named
    # only the pools' scenes, each at its mode's own energy
    assert {scene for scene, _, _ in named} == set(house_world.HOUSE_SCENES)
    assert {lk.energy for lk in looks} == {
        mode["flow"]["intensity"] for mode in world["modes"]["modes"]}
    assert _held() == _versions()


def test_a_pick_of_weight_zero_or_a_switched_off_scene_or_set_makes_no_look(world):
    night_light = house_world.by_name(world["cards"], "Night Light")
    modes = world["modes"]
    for mode in modes["modes"]:
        for pick in mode["color_sets"]:
            if pick["card_id"] == night_light:
                pick["weight"] = 0.0
    config.HOUSE_MODES_FILE.write_text(json.dumps(modes, indent=2), encoding="utf-8")
    _save_one_field(config.SCENES_FILE, house_world.by_name(world["scenes"], "House Fish"),
                    ["disabled"], True, rename=True)
    _save_one_field(config.COLOR_SETS_FILE, house_world.by_name(world["cards"], "Halloween"),
                    ["disabled"], True, rename=False)
    asyncio.run(house_looks.refresh())
    named = _named(world, house_looks.looks())
    assert not [n for n in named if "Night Light" in n or "Halloween" in n
                or n[0] == "House Fish"]
    assert ("Holiday Twinkle", "Hanukkah", None) in named


def test_saving_a_scene_changes_its_looks_versions_and_no_others(world):
    asyncio.run(house_looks.refresh())
    before = {lk.key: lk for lk in house_looks.looks()}
    star = house_world.by_name(world["scenes"], "House Star")
    radial = next(i for i, d in enumerate(world["scenes"][star]["devices"])
                  if d["effect_type"] == "radial")
    _save_one_field(config.SCENES_FILE, star, ["devices", radial, "params", "edges"], 7,
                    rename=True)
    done = asyncio.run(house_looks.refresh())
    after = {lk.key: lk for lk in house_looks.looks()}
    stars = sorted(key for key, lk in before.items() if lk.scene == star)
    assert stars and set(after) == set(before)
    assert sorted(done["built"]) == stars
    assert sorted(k for k in after if after[k].version != before[k].version) == stars
    assert {w.config["edges"] for key in stars for w in after[key].writes
            if w.effect_type == "radial"} == {7}
    assert _held() == _versions()


def test_saving_a_colour_set_changes_the_looks_that_wear_it_and_no_others(world):
    asyncio.run(house_looks.refresh())
    before = _versions()
    star = house_world.by_name(world["scenes"], "House Star")
    calm = house_world.by_name(world["cards"], "Calm")
    standard = next(md for md in world["modes"]["modes"] if md["name"] == "Standard")
    _save_one_field(config.COLOR_SETS_FILE, "g", ["entries", 0, "color_value"],
                    "linear-gradient(90deg, #00ff00 0.00%,#00ffff 100.00%)", rename=False)
    done = asyncio.run(house_looks.refresh())
    after = _versions()
    green = [m.look_key(star, calm, standard["flow"]["intensity"], "g"),
             m.look_key(star, "g", standard["flow"]["intensity"])]
    assert sorted(done["built"]) == sorted(green)
    assert sorted(k for k in after if after[k] != before[k]) == sorted(green)


def test_a_change_to_the_code_that_builds_looks_changes_every_version(world, tmp_path,
                                                                     monkeypatch):
    asyncio.run(house_looks.refresh())
    before = _versions()
    root = tmp_path / "repo"
    for rel in house_looks.CODE_FILES:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(config.REPO_ROOT / rel, root / rel)
    with (root / "spectra/services/scene_compiler.py").open("a", encoding="utf-8") as fh:
        fh.write("\n# a later version of the scene compiler\n")
    monkeypatch.setattr(config, "REPO_ROOT", root)
    house_looks.code_digest.cache_clear()
    done = asyncio.run(house_looks.refresh())
    after = _versions()
    assert sorted(done["built"]) == sorted(before)
    assert not [k for k in after if after[k] == before[k]]


def test_a_change_to_the_display_mode_the_house_fires_at_changes_every_version(
        world, monkeypatch):
    asyncio.run(house_looks.refresh())
    before = _versions()
    monkeypatch.setattr(scene_sequencer, "HOUSE_DISPLAY_MODE", "light")
    done = asyncio.run(house_looks.refresh())
    after = _versions()
    assert sorted(done["built"]) == sorted(before)
    assert not [k for k in after if after[k] == before[k]]


def test_a_refresh_reads_scenes_and_colour_sets_once_however_many_looks_it_builds(
        world, monkeypatch):
    reads = _count_reads(monkeypatch)
    done = asyncio.run(house_looks.refresh())
    assert len(done["built"]) > 1
    assert (reads[config.SCENES_FILE], reads[config.COLOR_SETS_FILE]) == (1, 1)


def test_a_look_on_request_reads_scenes_and_colour_sets_once(world, monkeypatch):
    """Asked for by name, in a colour group's member: the scene, the group
    and the member are all found in the one reading."""
    reads = _count_reads(monkeypatch)
    look = asyncio.run(house_looks.build_look("House Star", "Calm", 0.4,
                                              member="Calm - Cyan"))
    assert look.member == "c"
    assert (reads[config.SCENES_FILE], reads[config.COLOR_SETS_FILE]) == (1, 1)


def test_a_refresh_gives_the_loop_a_turn_between_the_stores_and_the_pools(
        world, monkeypatch):
    """A refresh runs on the loop that times the lights' triggers: whatever
    was waiting when the stores had been read runs before the pools are
    worked out, not after."""
    order: list[str] = []
    read, pools = house_looks._Snapshot.read, house_looks.pool_choices

    def read_and_leave_work_waiting():
        snapshot = read()
        order.append("stores read")
        asyncio.get_running_loop().call_soon(order.append, "the loop's turn")
        return snapshot

    def pools_noted(snapshot=None):
        order.append("pools worked out")
        return pools(snapshot)

    monkeypatch.setattr(house_looks._Snapshot, "read",
                        staticmethod(read_and_leave_work_waiting))
    monkeypatch.setattr(house_looks, "pool_choices", pools_noted)
    asyncio.run(house_looks.refresh())
    assert order == ["stores read", "the loop's turn", "pools worked out"]


def test_a_look_on_request_is_built_kept_and_sent_for_a_scene_outside_the_pools(world):
    hole = house_world.by_name(world["scenes"], "Black Hole V2")
    star = house_world.by_name(world["scenes"], "House Star")
    calm = house_world.by_name(world["cards"], "Calm")

    async def ask_both():
        return await asyncio.gather(
            house_looks.build_look("Black Hole V2", "Calm - Green", 0.7),
            house_looks.build_look(star, "calm", 0.4, member="Calm - Cyan"))

    looks = asyncio.run(ask_both())
    assert [(lk.key, lk.scene, lk.color_set, lk.member, lk.energy) for lk in looks] == [
        (m.look_key(hole, "g", 0.7), hole, "g", None, 0.7),
        (m.look_key(star, calm, 0.4, "c"), star, calm, "c", 0.4)]
    assert not {lk.key for lk in looks} & {c.key for c in house_looks.pool_choices()}
    # the black hole wears Calm - Green's own gradient on the crystal
    gradients = {w.group: w.config.get("gradient") for w in looks[0].writes}
    assert gradients["crystal-mapper"] == world["cards"]["g"]["entries"][0]["color_value"]
    asyncio.run(house_looks.refresh())
    assert {lk.key for lk in looks} <= set(_versions())
    assert _held() == _versions()


@pytest.mark.parametrize("ask, refusal, missing", [
    (("Sunrise", "Calm - Green", 0.5, None), "unknown scene 'Sunrise'", True),
    (("House Star", "Aurora", 0.5, None), "unknown colour set 'Aurora'", True),
    (("House Star", "Calm", 0.5, "Calm - Red"),
     "unknown member 'Calm - Red' of colour group 'Calm'", True),
    (("House Star", "Calm", 0.5, None), "colour group 'Calm' wears one member at a "
     "time; name one of: Calm - Purple, Calm - Green, Calm - Cyan", False),
    (("House Star", "Night Light", 0.5, "Calm - Green"),
     "colour set 'Night Light' is not a group; it has no members", False),
    (("House Star", "Night Light", 1.5, None), "energy 1.5 is not between 0 and 1", False),
    (("House Star", "Night Light", True, None), "energy True is not between 0 and 1", False),
])
def test_an_ask_no_look_can_answer_is_refused_by_name(world, ask, refusal, missing):
    with pytest.raises(house_looks.LookRefused) as refused:
        asyncio.run(house_looks.build_look(*ask))
    assert (str(refused.value), refused.value.missing) == (refusal, missing)
    assert house_looks.looks() == [] and _held() == {}


def test_the_house_page_asks_for_a_look_over_http(world):
    from spectra.api import house_looks as house_looks_api
    app = FastAPI()
    app.include_router(house_looks_api.router)
    client = TestClient(app)
    hole = house_world.by_name(world["scenes"], "Black Hole V2")
    made = client.post("/api/house/looks", json={
        "scene": "Black Hole V2", "color_set": "Calm - Green", "energy": 0.7})
    assert made.status_code == 200
    assert m.Look.from_dict(made.json()).key == m.look_key(hole, "g", 0.7)
    unknown = client.post("/api/house/looks", json={
        "scene": "Sunrise", "color_set": "Calm - Green", "energy": 0.7})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "unknown scene 'Sunrise'")
    group = client.post("/api/house/looks", json={
        "scene": "Black Hole V2", "color_set": "Night Light", "energy": 0.7,
        "member": "Calm - Green"})
    assert (group.status_code, group.json()["detail"]) == (
        422, "colour set 'Night Light' is not a group; it has no members")
    listed = client.get("/api/house/looks").json()
    assert [lk["key"] for lk in listed["looks"]] == [m.look_key(hole, "g", 0.7)]
    assert (listed["status"]["looks"], listed["status"]["engine_holds"]) == (1, 1)


def test_an_engine_that_lost_its_copy_is_sent_every_look_again(world, monkeypatch):
    import spectra.engine_port as engine_port
    asyncio.run(house_looks.refresh())
    # the engine restarts and holds nothing; then a scene is saved
    monkeypatch.setattr(engine_port, "_engine", InProcessEngine())
    star = house_world.by_name(world["scenes"], "House Star")
    _save_one_field(config.SCENES_FILE, star, ["entry_ramp_ms"], 1200, rename=True)
    asyncio.run(house_looks.refresh())
    assert _held() == _versions()
    assert house_looks.status()["engine_holds"] == len(_versions())


def _engine_holds(engine: StandIn) -> dict:
    return {key: look.version for key, look in engine.looks.items()}


def test_the_engine_on_a_socket_is_kept_the_looks_while_it_holds_the_lights(
        world, monkeypatch):
    """The whole set when the lights become that engine's, with no version
    changed because its light groups are laid out the same; then only what
    a save changed; and the whole set again once that engine has restarted
    and holds nothing."""
    monkeypatch.setattr(remote_engine, "RETRY_S", 0.05)
    monkeypatch.setattr(remote_engine, "COPIES_EVERY_S", 0.02)
    star = house_world.by_name(world["scenes"], "House Star")
    watcher = house_looks.Watcher()

    async def main():
        engine = await StandIn().serve()
        engine.catalogue = await light_engine().get_catalogue(m.GetCatalogue())
        engine_settings.save(address=f"{HOST}:{engine.port}")
        try:
            await watcher.step()
            todays = _versions()
            lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
            assert await until(lambda: light_engine().connected)
            # Its second status is asked once its catalogue has been read.
            assert await until(lambda: len(engine.of(m.GetStatus)) >= 2)
            first, idle = await watcher.step(), await watcher.step()
            whole = (engine.whole_look_sets, _engine_holds(engine), _versions())
            _save_one_field(config.SCENES_FILE, star, ["entry_ramp_ms"], 1200, rename=True)
            sent_before = len(engine.of(m.KeepLooks))
            saved = await watcher.step()
            change = [r.message for r in engine.of(m.KeepLooks)[sent_before:]]
            after_save = (engine.whole_look_sets, _engine_holds(engine), _versions())
            await engine.stop()
            engine.looks.clear()
            assert await until(lambda: not light_engine().connected)
            down = await watcher.step()
            await engine.serve()
            assert await until(lambda: light_engine().connected)
            back = await watcher.step()
            return (first, idle, saved, down, back), todays, whole, change, after_save, (
                engine.whole_look_sets, _engine_holds(engine), _versions())
        finally:
            await engine.close()

    steps, todays, whole, change, after_save, restarted = asyncio.run(main())
    assert steps == (True, False, True, False, True)
    assert whole[0] == 1 and whole[1] == whole[2] == todays and len(todays) > 1
    stars = sorted(lk.key for lk in house_looks.looks() if lk.scene == star)
    # Only what the save changed, in however many messages it went.
    assert change and not any(msg.whole or msg.drop for msg in change)
    assert sorted(lk.key for msg in change for lk in msg.looks) == stars
    assert after_save[0] == 1 and after_save[1] == after_save[2] != whole[2]
    assert restarted[0] == 2 and restarted[1] == restarted[2] == after_save[2]


def test_turning_the_mirror_on_sends_the_other_engine_every_look(world):
    watcher = house_looks.Watcher()

    async def main():
        engine = await StandIn().serve()
        engine_settings.save(address=f"{HOST}:{engine.port}")
        try:
            first, idle = await watcher.step(), await watcher.step()
            off = list(engine.records)
            engine_settings.save(mirror=True)
            on = await watcher.step()
            # The mirror's link is not up yet, so the watch waits for it: its
            # first connection is a new life of the engine, and the next step
            # sends the whole set.
            assert await until(lambda: light_engine().facts()["connected"])
            connected = await watcher.step()
            assert await until(lambda: len(engine.looks) == len(_versions()))
            todays = (await light_engine().get_looks(m.GetLooks())).looks
            return (first, idle, on, connected), off, _engine_holds(engine), {
                lk.key: lk.version for lk in todays}, _versions()
        finally:
            await engine.close()

    steps, off, theirs, todays, ours = asyncio.run(main())
    assert steps == (True, False, False, True) and off == []
    assert theirs == ours == todays and len(ours) > 1


def test_the_watcher_rebuilds_on_a_save_it_was_not_told_about(world):
    watcher = house_looks.Watcher()
    calm = house_world.by_name(world["cards"], "Calm")
    star = house_world.by_name(world["scenes"], "House Star")
    standard = next(md for md in world["modes"]["modes"] if md["name"] == "Standard")
    purple = m.look_key(star, calm, standard["flow"]["intensity"], "p")

    async def main():
        first, idle = await watcher.step(), await watcher.step()
        was = _versions()[purple]
        # a colour set saved from the other process, in place, a size longer
        _save_one_field(config.COLOR_SETS_FILE, "p", ["entries", 0, "color_value"],
                        "linear-gradient(90deg, #ff00b3 0.00%,#8000ff 50.00%,#0000ff 100.00%)",
                        rename=False)
        saved = await watcher.step()
        return first, idle, saved, was, _versions()[purple]

    first, idle, saved, was, now = asyncio.run(main())
    assert (first, idle, saved) == (True, False, True)
    assert now != was


def test_the_watcher_waits_one_interval_before_its_first_refresh(world, monkeypatch):
    async def refreshed_within_a_few_turns(interval: float) -> bool:
        monkeypatch.setattr(house_looks, "WATCH_EVERY_S", interval)
        task = asyncio.create_task(house_looks.run_supervised())
        for _ in range(1000):
            await asyncio.sleep(0)
        task.cancel()
        return house_looks.status()["refreshed_wall_s"] is not None

    assert not asyncio.run(refreshed_within_a_few_turns(3600.0))
    assert asyncio.run(refreshed_within_a_few_turns(0.0))


def test_building_looks_writes_no_store_and_sends_no_light(world, tmp_path, monkeypatch):
    sent = []

    async def apply_writes(writes, **kwargs):
        sent.append(writes)

    monkeypatch.setattr(fx_seam, "apply_writes", apply_writes)
    files = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    async def main():
        await house_looks.refresh()
        await house_looks.build_look("Black Hole V2", "Calm - Green", 0.7)

    asyncio.run(main())
    assert len(house_looks.looks()) > 1
    assert sent == []
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == files
