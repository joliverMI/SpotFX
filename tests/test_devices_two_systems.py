"""The Devices page and AV Sync's per-light timing on the two systems.

Source: the ask for Disco Lights' pages on the two systems — "The Devices
page and the per-light timing in AV Sync say which system's lights are
being edited, and save to that system. The Hue area list is read from the
system that holds the lights, so it is not empty while the lights are
released."

The routes are called as the server calls them, against a stand-in of the
other engine (tests/engine_stand_in.py) that keeps lights as the engine
does; nothing here reaches a real engine or light.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from engine_stand_in import HOST, StandIn, until

from fx import light_ownership as lo
from spectra import config, engine_port
from spectra.engine_port import settings
from spectra.engine_port import messages as m
from spectra.services import device_settings

#: Two lights as the engine's GetLights lists them.
LAMP = {"id": "lamp-1", "type": "hue", "name": "Lamp one",
        "config": {"name": "Lamp one", "pixel_count": 1, "refresh_rate": 50,
                   "ip_address": "192.0.2.10", "group_name": "Lamp one"},
        "timing_offset_ms": -40, "online": True, "active": True,
        "virtuals": ["lamp-1"], "categories": {"lamp-1": ["Singles"]},
        "places": [], "grid": None}
STRIP = {"id": "strip-2", "type": "wled", "name": "Strip two",
         "config": {"name": "Strip two", "pixel_count": 150, "refresh_rate": 60,
                    "ip_address": "192.0.2.20"},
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


@pytest.fixture(autouse=True)
def _stored_lights(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FX_LIVE_CONFIG_DIR", tmp_path / "fx-live")
    config.FX_LIVE_CONFIG_DIR.mkdir()
    (config.FX_LIVE_CONFIG_DIR / "config.json").write_text(json.dumps(STORED))


def _on_new_system(scenario):
    """Run `scenario(engine)` with the ownership record naming the other
    engine and a stand-in answering for it."""
    async def main():
        engine = await StandIn().serve()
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
    assert lights["strip-2"]["categories"] == {"strip-2": ["Strips", "Singles"]}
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
