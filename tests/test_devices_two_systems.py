"""The Devices page, AV Sync's per-light timing and Sonic's device commands
on the two systems.

Source: the ask for Disco Lights' pages on the two systems — "The Devices
page and the per-light timing in AV Sync say which system's lights are
being edited, and save to that system. The Hue area list is read from the
system that holds the lights, so it is not empty while the lights are
released." And the ask that followed it: while the new system holds the
lights, Sonic's device commands (rename, timing offset, grouping, settings)
read and save the new engine's lights as the Devices page does, and say
which system they changed; on today's system nothing changes.

The routes are called as the server calls them, against a stand-in of the
other engine (tests/engine_stand_in.py) that keeps lights as the engine
does; nothing here reaches a real engine or light. Sonic's commands go
through its one dispatcher, as both of its transports do.
"""
from __future__ import annotations

import asyncio
import inspect
import json

import pytest
from engine_stand_in import HOST, StandIn, until

from fx import device_model
from fx import light_ownership as lo
from spectra import config, engine_port
from spectra.engine_port import settings
from spectra.engine_port import messages as m
from spectra.engine_port.link import LinkDown
from spectra.services import device_settings

#: Two lights as the engine's GetLights lists them, under its own setting
#: names, which are not today's drivers' (`ip_address`, `group_name`).
LAMP = {"id": "lamp-1", "type": "hue", "name": "Lamp one",
        "config": {"name": "Lamp one", "pixel_count": 1, "refresh_rate": 50,
                   "bridge": "bridge-1", "area": "area-1",
                   "channels": [{"channel": 0, "bulb": "bulb-1", "name": "Lamp one"}]},
        "timing_offset_ms": -40, "online": True, "active": True,
        "virtuals": ["lamp-1"], "categories": {"lamp-1": ["Singles"]},
        "places": [], "grid": None}
STRIP = {"id": "strip-2", "type": "wled", "name": "Strip two",
         "config": {"name": "Strip two", "pixel_count": 150, "refresh_rate": 60,
                    "address": "192.0.2.20", "hardware_id": "strip-2-id"},
         "timing_offset_ms": 0, "online": True, "active": True,
         "virtuals": ["strip-2"], "categories": {"strip-2": ["Strips"]},
         "places": [], "grid": None}

#: Today's stored lights: a different set, so an answer says whose it is.
STORED = {"devices": [
    {"id": "porch-hue", "type": "hue",
     "config": {"name": "Porch Hue", "pixel_count": 1, "ip_address": "192.0.2.30",
                "group_name": "Porch"}},
    {"id": "desk-strip", "type": "wled",
     "config": {"name": "Desk strip", "pixel_count": 60, "ip_address": "192.0.2.40"}},
], "virtuals": []}

#: Today's categories, none of which the engine has.
STORED_CATEGORIES = {"cat-porch": {
    "id": "cat-porch", "name": "Porch", "parent_id": None, "virtuals": ["porch-hue"],
    "effects": [], "sort_order": 0, "role": None}}


@pytest.fixture(autouse=True)
def _stored_lights(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FX_LIVE_CONFIG_DIR", tmp_path / "fx-live")
    config.FX_LIVE_CONFIG_DIR.mkdir()
    (config.FX_LIVE_CONFIG_DIR / "config.json").write_text(json.dumps(STORED))
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")
    device_model.CATEGORIES_FILE.write_text(json.dumps(STORED_CATEGORIES))
    device_model.refresh()
    yield
    device_model.refresh()


def _todays_stores():
    """What today's system would take the lights back with."""
    return (json.loads((config.FX_LIVE_CONFIG_DIR / "config.json").read_text()),
            json.loads(device_model.CATEGORIES_FILE.read_text()),
            device_settings.load_all())


UNTOUCHED = (STORED, STORED_CATEGORIES, {})


def _on_new_system(scenario):
    """Run `scenario(engine)` with the ownership record naming the other
    engine and a stand-in answering for it."""
    async def main():
        engine = await StandIn(categories={"Singles": ["lamp-1"], "Strips": ["strip-2"]}).serve()
        engine.lights = {"lamp-1": json.loads(json.dumps(LAMP)),
                         "strip-2": json.loads(json.dumps(STRIP))}
        engine.light_delays_ms = {"strip-2": 40}
        settings.save(address=f"{HOST}:{engine.port}")
        lo._save(lo.OwnershipRecord(owner=lo.ENGINE))
        try:
            remote = engine_port.light_engine()
            assert await until(lambda: remote.connected)
            return await scenario(engine)
        finally:
            engine_port.close_links()
            await engine.close()
    return asyncio.run(main())


def _body(answer):
    if hasattr(answer, "body"):
        return answer.status_code, json.loads(answer.body)
    return 200, answer


def test_the_listing_is_the_new_engines_own_while_it_holds_the_lights():
    from spectra.api import devices

    async def scenario(engine):
        return await devices.get_devices()

    listing = _on_new_system(scenario)
    assert listing["system"] == "new"
    assert [d["id"] for d in listing["devices"]] == ["lamp-1", "strip-2"]
    assert {d["id"]: d["timing_offset_ms"] for d in listing["devices"]} == {
        "lamp-1": -40, "strip-2": 0}
    assert listing["timing"]["applied_delay_ms"] == {"strip-2": 40}
    # The driver fields are this process's, read off the vendored drivers.
    assert "hue" in listing["types"] and listing["fields"]["wled"]


def test_saves_land_in_the_new_engine_and_leave_todays_stores_alone():
    from spectra.api import devices

    async def scenario(engine):
        renamed = await devices.put_device("strip-2", devices.UpdateDeviceBody(
            config={"name": "Sofa strip"}))
        timed = await devices.put_timing("lamp-1", devices.TimingBody(timing_offset_ms=-80))
        grouped = await devices.put_categories("strip-2", devices.CategoriesBody(
            categories=["Strips", "Singles"]))
        sent = [r.message for r in engine.of(m.SaveLight, m.SetLightOffset,
                                              m.SetGroupCategories)]
        return renamed, timed, grouped, sent, engine.lights

    renamed, timed, grouped, sent, lights = _on_new_system(scenario)
    assert sent == [m.SaveLight({"name": "Sofa strip"}, light="strip-2"),
                    m.SetLightOffset("lamp-1", -80),
                    m.SetGroupCategories("strip-2", ("Strips", "Singles"))]
    assert lights["strip-2"]["name"] == "Sofa strip"
    assert lights["lamp-1"]["timing_offset_ms"] == -80
    # Listed in the engine's own order of categories, not the order sent.
    assert lights["strip-2"]["categories"] == {"strip-2": ["Singles", "Strips"]}
    assert {renamed["system"], timed["system"], grouped["system"]} == {"new"}
    assert timed["summary"] == ("lamp-1 now fires 80 ms earlier than the rest of the "
                                "room, on the new system")
    # Today's own offset store, which takes the lights back, kept nothing.
    assert device_settings.load_all() == {}


def test_a_refusal_from_the_new_engine_is_a_400_in_its_own_words():
    from spectra.api import devices

    async def scenario(engine):
        return await devices.put_timing("no-such-light",
                                        devices.TimingBody(timing_offset_ms=10))

    status, body = _body(_on_new_system(scenario))
    assert status == 400
    assert body["detail"] == ("the new system's engine did not set the light's timing: "
                              "the engine has no light named 'no-such-light'")


def test_on_todays_system_the_listing_and_saves_stay_todays():
    from spectra.api import devices

    async def main():
        listing = await devices.get_devices()
        timed = await devices.put_timing("porch-hue", devices.TimingBody(timing_offset_ms=25))
        return listing, timed

    listing, timed = asyncio.run(main())
    assert listing["system"] == "today" and listing["source"] == "stored"
    assert [d["id"] for d in listing["devices"]] == ["desk-strip", "porch-hue"]
    assert timed["system"] == "today"
    assert device_settings.load_all()["porch-hue"].timing_offset_ms == 25


def test_the_av_sync_proposal_reads_the_offsets_of_the_system_being_edited():
    from spectra.api import av_sync

    path = config.AV_SYNC_MEASUREMENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"measurements": [
        {"ok": True, "device_id": "lamp-1", "av_offset_ms": 120.0, "sigma_ms": 8.0,
         "at_iso": "2026-08-28T20:00:00+0000", "mode": "pattern", "applied_delay_ms": 0},
        {"ok": True, "device_id": "strip-2", "av_offset_ms": 40.0, "sigma_ms": 8.0,
         "at_iso": "2026-08-28T20:00:00+0000", "mode": "pattern", "applied_delay_ms": 0},
    ]}))

    async def scenario(engine):
        return await av_sync.get_device_proposal()

    body = _on_new_system(scenario)
    assert body["system"] == "new"
    rows = {row["device_id"]: row for row in body["proposals"]}
    assert rows["lamp-1"]["current_timing_offset_ms"] == -40
    assert rows["lamp-1"]["device_name"] == "Lamp one"


def test_the_hue_area_list_reads_the_stored_lights_while_they_are_released():
    from spectra.services import ambient
    from spectra.services.live_host import live

    assert lo.load().owner == lo.RELEASED and live.host is None
    assert asyncio.run(ambient.list_groups()) == [{"id": "porch-hue", "name": "Porch Hue"}]


def test_the_hue_area_list_reads_the_new_engine_while_it_holds_the_lights():
    from spectra.services import ambient

    async def scenario(engine):
        return await ambient.list_groups()

    assert _on_new_system(scenario) == [{"id": "lamp-1", "name": "Lamp one"}]


# ── Sonic's device commands ─────────────────────────────────────────────────

async def _sonic(operation, /, **arguments):
    from spectra.services import settings_agent
    return await settings_agent._dispatch(operation, arguments)


#: Every settings message that changes something in the engine.
SAVES = (m.SaveLight, m.SetLightOffset, m.SetGroupCategories, m.CreateCategory,
         m.RenameCategory, m.DeleteCategory)


def _saves(engine):
    return [r.message for r in engine.of(*SAVES)]


def test_every_device_command_has_its_new_system_version():
    """An operation added to today's console alone would fail only once the
    new system holds the lights."""
    from spectra.services import device_console, device_engine_console

    for name, op in device_console.OPERATIONS.items():
        ours = inspect.signature(getattr(device_engine_console, name)).parameters
        assert set(ours) == set(op.input_schema["properties"]), name


def test_sonic_reads_the_new_systems_lights_and_says_so():
    async def scenario(engine):
        return (await _sonic("list_devices"), await _sonic("get_device_params", device_type="hue"),
                await _sonic("get_device_params", device_type="ddp"))

    listing, hue, ddp = _on_new_system(scenario)
    assert listing["system"] == hue["system"] == "new"
    assert [(d["id"], d["timing_offset_ms"], d["categories"]) for d in listing["devices"]] == [
        ("lamp-1", -40, {"lamp-1": ["Singles"]}), ("strip-2", 0, {"strip-2": ["Strips"]})]
    assert listing["category_names"] == ["Singles", "Strips"]
    # The names its lights hold, not today's drivers'; the bulb table is
    # pairing's to write.
    assert [f["name"] for f in listing["fields"]["wled"]] == [
        "address", "hardware_id", "name", "pixel_count", "refresh_rate"]
    assert [f["name"] for f in hue["fields"]] == [
        "area", "bridge", "name", "pixel_count", "refresh_rate"]
    assert [f["name"] for f in ddp["fields"]] == ["name", "pixel_count", "refresh_rate"]


def test_sonics_light_saves_land_in_the_new_engine_and_leave_todays_stores_alone():
    async def scenario(engine):
        answers = [
            await _sonic("rename_device", device_id="strip-2", name="Sofa strip"),
            await _sonic("update_device", device_id="strip-2", config={"address": "192.0.2.21"}),
            await _sonic("set_device_timing_offset", device_id="lamp-1", timing_offset_ms=-80),
            await _sonic("set_device_categories", virtual_id="strip-2",
                         categories=["Strips", "Singles"]),
            await _sonic("create_device", type="wled", config={
                "name": "Shelf", "pixel_count": 30, "address": "192.0.2.22"})]
        return answers, _saves(engine), engine.lights

    answers, sent, lights = _on_new_system(scenario)
    assert sent == [m.SaveLight({"name": "Sofa strip"}, light="strip-2"),
                    m.SaveLight({"address": "192.0.2.21"}, light="strip-2"),
                    m.SetLightOffset("lamp-1", -80),
                    m.SetGroupCategories("strip-2", ("Strips", "Singles")),
                    m.SaveLight({"name": "Shelf", "pixel_count": 30, "address": "192.0.2.22"},
                                light_type="wled")]
    assert lights["strip-2"]["config"]["name"] == "Sofa strip"
    assert lights["strip-2"]["config"]["address"] == "192.0.2.21"
    assert lights["lamp-1"]["timing_offset_ms"] == -80
    assert lights["strip-2"]["categories"] == {"strip-2": ["Singles", "Strips"]}
    assert lights["shelf"]["type"] == "wled"
    assert [(a["status"], a["system"]) for a in answers] == [("applied", "new")] * 5
    assert all(a["summary"].endswith("on the new system") for a in answers), answers
    assert _todays_stores() == UNTOUCHED


def test_sonics_category_commands_change_the_new_engines_categories():
    async def scenario(engine):
        made = await _sonic("create_device_category", name="Shelves", virtuals=["strip-2"],
                            parent="strip")
        listed = await _sonic("list_device_categories")
        renamed = await _sonic("rename_device_category", name="shelve", new_name="Bookcase")
        deleted = await _sonic("delete_device_category", name="bookcase")
        return made, listed, renamed, deleted, _saves(engine), engine.categories

    made, listed, renamed, deleted, sent, categories = _on_new_system(scenario)
    # The engine matches a category by its exact name only, so the spoken
    # names go out as the engine spells them.
    assert sent == [m.CreateCategory("Shelves", groups=("strip-2",), parent="Strips"),
                    m.RenameCategory("Shelves", "Bookcase"), m.DeleteCategory("Bookcase")]
    assert {(c["name"], c["parent_id"], tuple(c["virtuals"])) for c in listed["categories"]} == {
        ("Singles", None, ("lamp-1",)), ("Strips", None, ("strip-2",)),
        ("Shelves", "id-of-Strips", ("strip-2",))}
    assert {a["system"] for a in (made, listed, renamed, deleted)} == {"new"}
    assert [a["summary"] for a in (made, renamed, deleted)] == [
        "created category 'Shelves' with strip-2 on the new system",
        "renamed 'Shelves' to 'Bookcase' on the new system",
        "deleted category 'Bookcase' (it held strip-2) on the new system"]
    assert categories == {"Singles": ["lamp-1"], "Strips": ["strip-2"]}
    assert _todays_stores() == UNTOUCHED


def test_a_setting_the_new_engine_does_not_use_is_refused_before_it_is_saved():
    """The engine stores any setting name it is given and uses only its own,
    so today's `ip_address` would read back as saved and move nothing."""
    async def scenario(engine):
        answers = [
            await _sonic("update_device", device_id="strip-2",
                         config={"ip_address": "192.0.2.21"}),
            await _sonic("update_device", device_id="lamp-1", config={"channels": []}),
            await _sonic("create_device", type="wled",
                         config={"name": "Shelf", "ip_address": "192.0.2.22"})]
        return answers, _saves(engine)

    answers, sent = _on_new_system(scenario)
    assert sent == []
    assert [a["status"] for a in answers] == ["rejected"] * 3
    assert answers[0]["reason"] == ("the new system's wled lights have no setting named "
                                    "ip_address, so nothing was saved")
    assert answers[0]["known_settings"] == ["address", "hardware_id", "name", "pixel_count",
                                            "refresh_rate"]


def test_sonic_passes_on_the_new_engines_refusals():
    async def scenario(engine):
        return [
            await _sonic("rename_device", device_id="porch-hue", name="Porch"),
            await _sonic("update_device", device_id="porch-hue", config={"pixel_count": 2}),
            await _sonic("set_device_timing_offset", device_id="porch-hue", timing_offset_ms=10),
            await _sonic("set_device_categories", virtual_id="strip-2", categories=["Porch"]),
            await _sonic("create_device_category", name="strips")]

    answers = _on_new_system(scenario)
    assert [a["status"] for a in answers] == ["rejected"] * 5
    unknown = "the engine has no light named 'porch-hue'"
    assert [a["reason"].removeprefix("the new system's engine did not ") for a in answers] == [
        f"save the light: {unknown}", f"save the light: {unknown}",
        f"set the light's timing: {unknown}",
        "set the groupings: there is no category named 'Porch'",
        "create the category: a category named 'strips' already exists"]
    assert _todays_stores() == UNTOUCHED


def test_an_engine_that_does_not_answer_is_a_refusal_never_todays_settings():
    calls = [("list_devices", {}), ("get_device_params", {"device_type": "wled"}),
             ("create_device", {"type": "wled", "config": {"name": "Shelf"}}),
             ("update_device", {"device_id": "desk-strip", "config": {"pixel_count": 61}}),
             ("rename_device", {"device_id": "desk-strip", "name": "Desk"}),
             ("set_device_timing_offset", {"device_id": "desk-strip", "timing_offset_ms": 5}),
             ("set_device_categories", {"virtual_id": "desk-strip", "categories": ["Porch"]}),
             ("list_device_categories", {}), ("create_device_category", {"name": "Shelves"}),
             ("rename_device_category", {"name": "Porch", "new_name": "Front"}),
             ("delete_device_category", {"name": "Porch"})]

    async def scenario(engine):
        await engine.close()
        assert await until(lambda: not engine_port.light_engine().connected)
        return [await _sonic(name, **arguments) for name, arguments in calls]

    for (name, _), answer in zip(calls, _on_new_system(scenario), strict=True):
        assert answer["status"] == "rejected", name
        assert answer["reason"].startswith("the new system's engine did not "), name
    assert _todays_stores() == UNTOUCHED


def test_the_new_systems_listing_never_borrows_todays_category_names(monkeypatch):
    """The port's catalogue read falls back to this process's own categories
    when the engine has not given one yet."""
    async def scenario(engine):
        remote = engine_port.light_engine()
        read = remote._read

        async def no_catalogue(msg, reply_cls):
            if isinstance(msg, m.GetCatalogue):
                raise LinkDown("the engine did not answer get-catalogue within 2.0 s")
            return await read(msg, reply_cls)

        monkeypatch.setattr(remote, "_read", no_catalogue)
        monkeypatch.setattr(remote, "_catalogue", None)
        return await _sonic("list_devices")

    assert _on_new_system(scenario)["category_names"] == ["Singles", "Strips"]


def test_a_switch_back_while_sonic_asks_changes_nothing(monkeypatch):
    """The record is read once to choose the system and again to reach its
    engine; a switch back in between must not save in today's stores what
    was asked of the new system's lights."""
    from spectra.services import light_system

    monkeypatch.setattr(light_system, "new_holds", lambda: True)
    assert lo.load().owner == lo.RELEASED
    answer = asyncio.run(_sonic("set_device_timing_offset", device_id="desk-strip",
                                timing_offset_ms=5))
    assert answer["status"] == "rejected"
    assert _todays_stores() == UNTOUCHED


def test_on_todays_system_sonics_device_commands_stay_todays():
    async def main():
        engine = await StandIn().serve()
        settings.save(address=f"{HOST}:{engine.port}")
        try:
            answers = {
                "list": await _sonic("list_devices"),
                "timing": await _sonic("set_device_timing_offset", device_id="desk-strip",
                                       timing_offset_ms=25),
                "rename": await _sonic("rename_device", device_id="desk-strip", name="Desk"),
                "group": await _sonic("set_device_categories", virtual_id="desk-strip",
                                      categories=["Porch"]),
                "categories": await _sonic("list_device_categories")}
            return answers, engine.records
        finally:
            engine_port.close_links()
            await engine.close()

    answers, asked = asyncio.run(main())
    assert asked == []
    assert not any("system" in answer for answer in answers.values())
    assert [d["id"] for d in answers["list"]["devices"]] == ["desk-strip", "porch-hue"]
    assert answers["timing"]["summary"] == ("desk-strip now fires 25 ms later than the rest "
                                            "of the room")
    assert [c["name"] for c in answers["categories"]["categories"]] == ["Porch"]
    stored, categories, offsets = _todays_stores()
    assert stored["devices"][1]["config"]["name"] == "Desk"
    assert categories["cat-porch"]["virtuals"] == ["porch-hue", "desk-strip"]
    assert offsets["desk-strip"].timing_offset_ms == 25
