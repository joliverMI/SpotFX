"""Stand-down and come-back: the two calls the engine switch uses.

Intent (the ask for these calls): stand-down records `engine` at the switch's
counter first, then holds a look and stops; no light held off or dimmed comes
up in between; the report is read from real state; a sender that will not
close makes it false with the record still naming `engine`; come-back runs the
ordinary take, at the current counter only, once the other side has stopped;
an older counter is refused. From the review of the `engine` owner: come-back
checks the Hue bridges for another writer, not only the caller's word. From
its review (section 4): come-back reads `live`, `lm`, `lip` and `leds.fps` off
each strip and reports them, with a warning naming any strip that still looks
written, and never refuses on them, so the picture they hold does not lapse
before the take. Hue areas already held over the bridge stay as they are.

A real FxHost and the real WLED, DDP and Hue drivers on fake lights: every
byte bound for a light lands in one list instead of a socket.
"""
from __future__ import annotations

import asyncio
import collections
import functools
import json

import httpx
import pytest
from fastapi import HTTPException

from fx import device_output, headless, light_ownership as lo
from fx import utils as fx_utils
from fx.consts import CONFIGURATION_VERSION
from fx.devices import Device
from fx.devices import ddp as ddp_driver
from fx.devices import e131 as e131_driver
from fx.devices import hue as hue_driver
from spectra import config as scfg
from spectra.api import ownership as api
from spectra.services import handover as handover_svc
from spectra.services import ownership_reconciler
from spectra.services import stand_down as stand_down_svc
from spectra.services.live_host import LiveLights, live
from tests.test_ambient import _install_bridge
from tests.test_engine_owner import SWITCH_AUTH, SWITCH_TOKEN
from tests.test_engine_owner import river  # noqa: F401

STRIPS = {"crystal": "127.0.0.21", "porch-rail": "127.0.0.22",
          "tv-backlight": "127.0.0.23"}
AREA = "area-dining"
APP = "app-id-ours"


class Lights:
    """What the fake lights were sent, and what the fake bridge says."""

    def __init__(self):
        self.sent: list[tuple] = []
        self.streamer = None
        #: a bridge that answers a stop and keeps the session
        self.ignores_stop = False
        #: status reads for which the bridge still shows someone streaming
        self.busy_reads = 0
        self.frames: collections.Counter = collections.Counter()
        #: per strip address: what its `json/info` says instead of the
        #: default, a strip holding Disco Lights' last picture
        self.info: dict[str, dict] = {}
        #: strip addresses that do not answer
        self.silent: set[str] = set()
        #: (address, the record's owner) for each `json/info` read
        self.info_reads: list[tuple[str, str]] = []

    def hue_request(self, device, method, endpoint, data=None, ssl=False):
        if method == "PUT":
            self.sent.append(("hue", endpoint.rsplit("/", 1)[-1], data))
            if data == {"action": "start"}:
                self.streamer = APP
            elif not self.ignores_stop:
                self.streamer = None
        if endpoint == "api/config":
            return {"swversion": "1999999999"}, {}
        area = {"id": AREA, "name": "Dining", "id_v1": "/groups/200",
                "channels": [{"channel_id": 0,
                              "position": {"x": 0, "y": 0, "z": 0}}]}
        return {"data": [area]}, {}

    def bridge(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            self.sent.append(("bridge", request.url.path,
                              json.loads(request.content)))
        area = {"status": "inactive"}
        if self.streamer or self.busy_reads:
            self.busy_reads = max(0, self.busy_reads - 1)
            area = {"status": "active",
                    "active_streamer": {"rid": self.streamer}}
        return httpx.Response(200, json={"data": [area]})


class _Dtls:
    def __init__(self, sent):
        self.sent = sent

    def send(self, data):
        self.sent.append(("stream", "hue", bytes(data)))

    def close(self):
        pass


@pytest.fixture
def lights(tmp_path, monkeypatch):
    rig = Lights()

    async def wled_request(method, ip_address, endpoint, timeout=None,
                           **kwargs):
        if method is not fx_utils.requests.get:
            rig.sent.append(("http", ip_address, endpoint, kwargs.get("json")))
        if ip_address in rig.silent:
            raise ValueError(f"WLED {ip_address}: Failed to connect")
        body = {"brand": "WLED", "live": True, "lm": "DDP",
                "lip": "127.0.0.1", "vid": 2405180, "name": "strip", "mac": "",
                "leds": {"count": 8, "rgbw": False, "fps": 0},
                "if": {"sync": {}}}
        if endpoint == "json/info":
            rig.info_reads.append((ip_address, lo.load().owner))
            body.update(rig.info.get(ip_address, {}))
        return httpx.Response(200, json=body)

    def send_out(sock, dest, port, data, *args, **kwargs):
        rig.sent.append(("ddp", dest, bytes(data.astype("uint8"))))

    monkeypatch.setattr(fx_utils.WLED, "_wled_request",
                        staticmethod(wled_request))
    monkeypatch.setattr(ddp_driver.DDPDevice, "send_out",
                        staticmethod(send_out))
    hue = hue_driver.HueDevice
    monkeypatch.setattr(hue, "_hue_request",
                        lambda self, *a, **kw: rig.hue_request(self, *a, **kw))
    monkeypatch.setattr(hue, "_hue_register", lambda self: None)
    monkeypatch.setattr(hue, "_area_scope_refusal", lambda self: None)
    monkeypatch.setattr(hue, "_open_dtls", lambda self: _Dtls(rig.sent))
    _install_bridge(monkeypatch, rig.bridge)

    real_update = Device.update_pixels

    def counted(self, virtual_id, data):
        real_update(self, virtual_id, data)
        rig.frames[self.id] += 1

    monkeypatch.setattr(Device, "update_pixels", counted)

    from spectra.services import room_topology
    monkeypatch.setattr(room_topology, "genuinely_driven_virtual_ids",
                        lambda: set())
    monkeypatch.setattr(live, "device_gaps", functools.partial(
        LiveLights.device_gaps, live,
        timeout_s=0.5, deadline_s=2.0, poll_interval_s=0.05))

    config_dir = tmp_path / "fx-live"
    _write_room(config_dir)
    monkeypatch.setattr(scfg, "FX_LIVE_CONFIG_DIR", config_dir)
    headless.silence_audio()
    monkeypatch.setenv("SPECTRA_HANDOVER_ARMED", "1")
    monkeypatch.setenv("SPECTRA_SWITCH_TOKEN", SWITCH_TOKEN)
    monkeypatch.setattr(
        handover_svc, "production_sides",
        lambda **kw: {lo.SPECTRA: handover_svc.SpectraSide(open_audio=False)})
    monkeypatch.setattr(handover_svc, "run_handover", functools.partial(
        handover_svc.run_handover, grace_s=0))
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    return rig


def _write_room(config_dir) -> None:
    devices, virtuals = [], []
    for did, address in STRIPS.items():
        devices.append({"id": did, "type": "wled", "config": {
            "name": did, "ip_address": address, "pixel_count": 8,
            "refresh_rate": 62, "sync_mode": "DDP", "timeout": 1,
            "icon_name": "wled", "center_offset": 0,
            "create_segments": False, "rgbw_led": False}})
    devices.append({"id": "dining-hue", "type": "hue", "config": {
        "name": "Dining Hues", "ip_address": "192.0.2.1",
        "group_name": "Dining", "udp_port": 2100, "username": "u",
        "clientkey": "00" * 16, "hue_application_id": APP,
        "entertainment_id": AREA, "pixel_count": 1, "refresh_rate": 30}})
    for device in devices:
        did = device["id"]
        virtuals.append({
            "id": did, "is_device": did, "auto_generated": False,
            "config": {"name": did, "mapping": "span"},
            "segments": [[did, 0, device["config"]["pixel_count"] - 1, False]],
            "effect": {"type": "singleColor", "config": {"color": "#8040c0"}}})
    config_dir.mkdir(parents=True)
    (config_dir / "config.json").write_text(json.dumps({
        "configuration_version": CONFIGURATION_VERSION,
        "devices": devices, "virtuals": virtuals}))


async def _until(condition) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def _more_frames(rig) -> None:
    """Every device is handed several more composed frames."""
    goal = {d: rig.frames[d] + 5 for d in [*STRIPS, "dining-hue"]}
    await _until(lambda: all(rig.frames[d] >= n for d, n in goal.items()))


async def _driving(rig) -> None:
    """The drawing stack up and streaming to every light."""
    await handover_svc.SpectraSide(open_audio=False).activate()
    await _until(lambda: {s[1] for s in rig.sent if s[0] in ("ddp", "stream")}
                 >= {*STRIPS.values(), "hue"})


def _room(rig, body):
    async def main():
        try:
            await _driving(rig)
            await body()
        finally:
            await handover_svc.SpectraSide().deactivate()

    asyncio.run(main())


async def _stand_down(switch: int):
    response = await api.post_stand_down(api.StandDownRequest(switch=switch),
                                         authorization=SWITCH_AUTH)
    return response.status_code, json.loads(bytes(response.body))


async def _come_back(switch: int, stopped: bool = True, wait: bool = True):
    return await api.post_come_back(api.ComeBackRequest(
        switch=switch, other_side_stopped=stopped, wait=wait),
        authorization=SWITCH_AUTH)


async def _refused(call) -> int:
    with pytest.raises(HTTPException) as refusal:
        await call
    return refusal.value.status_code


def test_no_light_comes_up_once_the_record_names_engine(lights, monkeypatch):
    real_deactivate = handover_svc.SpectraSide.deactivate
    at_record: list[int] = []
    real_yield = lo.yield_to_engine

    def noted_yield(switch):
        record = real_yield(switch)
        at_record.append(len(lights.sent))
        return record

    async def house_lets_go_first(self, **kwargs):
        # What the house layers do on their next pass under `engine`, while
        # the render threads are still running.
        if kwargs:
            device_output.clear_withheld()
            device_output.clear_all()
            await _more_frames(lights)
        await real_deactivate(self, **kwargs)

    monkeypatch.setattr(lo, "yield_to_engine", noted_yield)
    monkeypatch.setattr(handover_svc.SpectraSide, "deactivate",
                        house_lets_go_first)

    async def body():
        device_output.set_withheld({"porch-rail": "held off"})
        device_output.set_level("tv-backlight", 0.1)
        await _more_frames(lights)
        status, answer = await _stand_down(1)
        # No frame, black or otherwise, and no release, power or preset
        # request: only the Hue session's own stop, and no bulb write.
        assert lights.sent[at_record[0]:] == [
            ("hue", AREA, {"action": "stop"})]
        assert status == 200
        assert answer == {
            "result": "stood-down", "owner": "engine", "switch": 1,
            "report": {
                "ok": True, "drawing_stack_down": True, "render_threads": [],
                "senders_closed": True, "open_senders": [],
                "no_hue_session_open": True,
                "hue_areas": {"dining-hue": "inactive"}}}
        assert lo.load().owner == lo.ENGINE and lo.load().switch == 1

    _room(lights, body)


def test_a_sender_that_will_not_close_reports_false(lights, monkeypatch):
    async def body():
        stuck = live.host.devices.get("crystal")
        close = stuck.subdevice.deactivate

        def refuses():
            raise OSError("sender would not close")

        monkeypatch.setattr(stuck.subdevice, "deactivate", refuses)
        status, answer = await _stand_down(1)
        assert status == 207 and answer["result"] == "stood-down-unverified"
        assert answer["report"]["ok"] is False
        assert answer["report"]["open_senders"] == ["crystal"]
        assert lo.load().owner == lo.ENGINE
        # The one that failed did not keep the rest open.
        assert live.host is None
        assert answer["report"]["hue_areas"] == {"dining-hue": "inactive"}

        monkeypatch.setattr(stuck.subdevice, "deactivate", close)
        status, answer = await _stand_down(1)
        assert status == 200 and answer["report"]["open_senders"] == []

    _room(lights, body)


def test_a_render_thread_that_keeps_running_reports_false(lights, monkeypatch):
    async def body():
        virtuals = list(live.host.virtuals.values())
        stuck = live.host.virtuals.get("crystal")
        stop = stuck.deactivate

        def refuses():
            raise RuntimeError("virtual would not stop")

        monkeypatch.setattr(stuck, "deactivate", refuses)
        status, answer = await _stand_down(1)
        assert status == 207
        assert answer["report"]["drawing_stack_down"] is False
        assert answer["report"]["render_threads"] == ["crystal"]
        assert lo.load().owner == lo.ENGINE

        monkeypatch.setattr(stuck, "deactivate", stop)
        status, answer = await _stand_down(1)
        assert status == 200 and answer["report"]["render_threads"] == []
        # The refusal also broke the host's own effect cleanup off part way.
        for virtual in virtuals:
            virtual.clear_transition_effect()
            virtual.clear_active_effect()

    _room(lights, body)


def test_the_bridge_is_asked_only_after_a_session_start_in_flight(lights):
    async def body():
        lock = hue_driver.HueDevice._activation_lock
        assert lock.acquire(timeout=5)
        try:
            answer = asyncio.create_task(_stand_down(1))
            await _until(lambda: live.host is None)
            # A start still being sent: the report has to wait for it.
            lights.streamer = APP
            await asyncio.sleep(0.2)
            assert not answer.done()
            lights.streamer = None
        finally:
            lock.release()
        assert (await answer)[0] == 200

    _room(lights, body)


@pytest.mark.parametrize("streamer", [APP, "someone-else"])
def test_a_bridge_still_streaming_reports_false(lights, monkeypatch, streamer):
    monkeypatch.setattr(stand_down_svc, "HUE_STATUS_GAP_S", 0.0)

    async def body():
        lights.ignores_stop = True
        lights.streamer = streamer
        status, answer = await _stand_down(1)
        assert status == 207
        assert answer["report"]["no_hue_session_open"] is False
        assert answer["report"]["hue_areas"] == {"dining-hue": "active"}
        assert lo.load().owner == lo.ENGINE

        # Asking again stops our own session, never anybody else's.
        lights.ignores_stop = False
        before = len(lights.sent)
        status, answer = await _stand_down(1)
        stops = [("hue", AREA, {"action": "stop"})] if streamer == APP else []
        assert lights.sent[before:] == stops
        assert status == (200 if streamer == APP else 207)

    _room(lights, body)


def test_old_counters_are_refused_and_come_back_runs_the_take(lights, river):
    async def body():
        assert (await _stand_down(4))[0] == 200
        silent = len(lights.sent)
        assert await _refused(_stand_down(3)) == 409
        assert (await _come_back(3)).status_code == 409
        assert (await _come_back(5)).status_code == 409
        assert await _refused(_come_back(4, stopped=False)) == 409
        assert lo.load().owner == lo.ENGINE and lo.load().switch == 4
        assert lights.sent[silent:] == [] and river == []

        answer = await _come_back(4)
        assert answer["result"] == "committed"
        assert lo.load().owner == lo.SPECTRA
        assert river == ["pre_take"]
        await _until(lambda: {s[1] for s in lights.sent[silent:]
                              if s[0] in ("ddp", "stream")}
                     == {*STRIPS.values(), "hue"})
        # A late or repeated stand-down order changes nothing.
        assert await _refused(_stand_down(4)) == 409
        assert lo.load().owner == lo.SPECTRA and live.active
        # Come-back is the way back from `engine` only.
        lo._save(lo.OwnershipRecord(owner=lo.RELEASED, switch=4))
        assert await _refused(_come_back(4)) == 409
        assert lo.load().owner == lo.RELEASED and river == ["pre_take"]

    _room(lights, body)


def test_come_back_is_refused_while_a_hue_area_still_has_a_writer(
        lights, river, monkeypatch):
    monkeypatch.setattr(stand_down_svc, "HUE_STATUS_GAP_S", 0.0)

    async def body():
        assert (await _stand_down(1))[0] == 200
        silent = len(lights.sent)
        lights.streamer = "someone-else"
        refusal = await _come_back(1)
        assert refusal.status_code == 409
        answer = json.loads(bytes(refusal.body))
        assert answer["result"] == "refused-other-engine-writing"
        assert "dining-hue" in answer["error"]
        assert lo.load().owner == lo.ENGINE
        assert lights.sent[silent:] == [] and river == []

    _room(lights, body)


def test_come_back_goes_ahead_while_strips_still_hold_the_last_picture(
        lights, river):
    """The fake strips answer `live` true, as a strip holding its picture
    does."""
    async def body():
        assert (await _stand_down(1))[0] == 200
        silent = len(lights.sent)
        assert (await _come_back(1))["result"] == "committed"
        await _until(lambda: {s[1] for s in lights.sent[silent:]
                              if s[0] == "ddp"} == set(STRIPS.values()))
        since = lights.sent[silent:]
        # Nothing lets a strip go, switches it off or blacks it out.
        requests = [s[3] or {} for s in since if s[0] == "http"]
        assert not [r for r in requests
                    if r.get("live") is False or r.get("on") is False]
        assert all(any(frame[2]) for frame in since if frame[0] == "ddp")

    _room(lights, body)


#: The review's own readings off his strips (section 4): another engine
#: animating the crystal, the porch rail holding a picture, the TV backlight
#: painted by the reader it is lent to.
OTHER_ENGINE = {"live": True, "lm": "DDP", "lip": "192.0.2.50",
                "leds": {"count": 8, "rgbw": False, "fps": 29}}
HELD = {"live": True, "lm": "DDP", "lip": "127.0.0.1",
        "leds": {"count": 8, "rgbw": False, "fps": 0}}
LENT_READER = {"live": True, "lm": "DDP", "lip": "192.0.2.60",
               "leds": {"count": 8, "rgbw": False, "fps": 21}}
TV_LEND = "lent — TV Music is off — Hyperion drives the strip"
#: How come-back reports those readings.
READ_BACK = {
    "crystal": {"answered": True, "live": True, "lm": "DDP",
                "lip": "192.0.2.50", "fps": 29, "looks_written": True},
    "porch-rail": {"answered": True, "live": True, "lm": "DDP",
                   "lip": "127.0.0.1", "fps": 0, "looks_written": False},
    "tv-backlight": {"answered": True, "live": True, "lm": "DDP",
                     "lip": "192.0.2.60", "fps": 21, "looks_written": True,
                     "lent": TV_LEND},
}
WARNING_NAMES = f"crystal, tv-backlight ({TV_LEND}) still look written"


def _the_reviews_readings(lights, monkeypatch) -> None:
    lights.info = {STRIPS["crystal"]: OTHER_ENGINE,
                   STRIPS["porch-rail"]: HELD,
                   STRIPS["tv-backlight"]: LENT_READER}
    monkeypatch.setattr(ownership_reconciler, "lent_fixtures",
                        lambda: {"tv-backlight": TV_LEND})


def test_come_back_reports_each_strip_and_names_one_still_written(
        lights, river, monkeypatch, caplog):
    _the_reviews_readings(lights, monkeypatch)

    async def body():
        assert (await _stand_down(1))[0] == 200
        lights.info_reads.clear()
        with caplog.at_level("WARNING"):
            answer = await _come_back(1)
        # Each strip was read while the record still named `engine`.
        assert {ip for ip, owner in lights.info_reads
                if owner == lo.ENGINE} == set(STRIPS.values())
        assert answer["result"] == "committed"
        assert answer["strips"] == READ_BACK
        warning = answer["strip_warning"]
        assert warning.startswith(WARNING_NAMES)
        assert "porch-rail" not in warning
        assert [r.getMessage() for r in caplog.records
                if r.name == stand_down_svc.logger.name
                and r.levelname == "WARNING"] == [f"come-back: {warning}"]

    _room(lights, body)


# Intent (the review of the strip read, non-blocking item 3): a come-back
# that answers 409 once it has read the strips carries those readings, beside
# the refusal's own words, and the record stays `engine`.
@pytest.mark.parametrize("refusal", [
    "an old counter", "an old counter without waiting",
    "a Hue area still streaming"])
def test_a_409_come_back_carries_the_strips_it_read(
        lights, river, monkeypatch, refusal):
    _the_reviews_readings(lights, monkeypatch)
    monkeypatch.setattr(stand_down_svc, "HUE_STATUS_GAP_S", 0.0)

    async def body():
        assert (await _stand_down(2))[0] == 200
        if refusal == "a Hue area still streaming":
            lights.streamer = "someone-else"
            answer = await _come_back(2)
        else:
            answer = await _come_back(
                1, wait=refusal == "an old counter")
        assert answer.status_code == 409
        carried = json.loads(bytes(answer.body))
        if refusal == "a Hue area still streaming":
            assert carried["result"] == "refused-other-engine-writing"
        else:
            assert "current counter" in carried["detail"]
        assert carried["strips"] == READ_BACK
        assert carried["strip_warning"].startswith(WARNING_NAMES)
        assert (lo.load().owner, lo.load().switch) == (lo.ENGINE, 2)
        assert river == []

    _room(lights, body)


def test_a_strip_that_does_not_answer_is_reported_and_warns_of_nothing(
        lights, river):
    lights.silent = {STRIPS["tv-backlight"]}
    lights.info = {STRIPS["crystal"]: HELD, STRIPS["porch-rail"]: HELD}
    report = asyncio.run(stand_down_svc.strips_before_come_back())
    assert report["strip_warning"] is None
    assert report["strips"]["tv-backlight"]["answered"] is False
    assert "Failed to connect" in report["strips"]["tv-backlight"]["error"]
    assert [report["strips"][d]["looks_written"]
            for d in ("crystal", "porch-rail")] == [False, False]


def test_a_stand_down_that_begins_during_the_check_stops_the_come_back(
        lights, river):
    async def body():
        assert (await _stand_down(1))[0] == 200
        lights.busy_reads = 3
        come_back = asyncio.create_task(_come_back(1))
        await _until(lambda: lights.busy_reads < 3)
        with handover_svc.standing_down():
            assert (await come_back).status_code == 409
        assert lo.load().owner == lo.ENGINE and river == []

    _room(lights, body)


def test_a_hue_area_held_over_the_bridge_stays_as_it_is(lights):
    async def body():
        dining = live.host.devices.get("dining-hue")
        await dining.set_frozen(True)
        before = len(lights.sent)
        status, answer = await _stand_down(1)
        # No light write and no new session: at most the stop it already had.
        assert [s for s in lights.sent[before:]
                if s[0] in ("bridge", "hue", "stream")
                and s != ("hue", AREA, {"action": "stop"})] == []
        assert status == 200
        assert answer["report"]["hue_areas"] == {"dining-hue": "inactive"}

    _room(lights, body)


def test_nothing_takes_the_lights_back_while_the_stack_is_closing(
        lights, monkeypatch):
    real_deactivate = handover_svc.SpectraSide.deactivate
    seen: list = []

    async def take_back_mid_teardown(self, **kwargs):
        if kwargs:
            seen.append((await _come_back(1)).status_code)
            seen.append(await _refused(_stand_down(1)))
        await real_deactivate(self, **kwargs)

    monkeypatch.setattr(handover_svc.SpectraSide, "deactivate",
                        take_back_mid_teardown)

    async def body():
        assert (await _stand_down(1))[0] == 200
        assert seen == [409, 409]
        assert lo.load().owner == lo.ENGINE

    _room(lights, body)


@pytest.mark.parametrize("why", ["not armed", "stack still coming up",
                                 "handover in flight"])
def test_a_refused_stand_down_leaves_the_lights_being_drawn(
        lights, monkeypatch, why):
    async def body():
        if why == "not armed":
            monkeypatch.delenv("SPECTRA_HANDOVER_ARMED")
        elif why == "stack still coming up":
            monkeypatch.setattr(live, "assembling", True)
        else:
            lo._save(lo.OwnershipRecord(
                owner=lo.HANDING_OVER, handover=lo.Handover(
                    lo.RELEASED, lo.SPECTRA, lo.STEP_ACTIVATING, 0.0, "t")))
        before = lo.load().to_json()
        assert await _refused(_stand_down(1)) == (
            403 if why == "not armed" else 409)
        assert lo.load().to_json() == before
        assert not device_output.halted()
        assert live.active

    _room(lights, body)


def test_a_released_room_with_no_stack_stands_down(lights):
    lo._save(lo.OwnershipRecord(owner=lo.RELEASED))

    async def main():
        status, answer = await _stand_down(1)
        assert status == 200
        assert answer["report"]["hue_areas"] == {"dining-hue": "inactive"}
        assert lo.load().owner == lo.ENGINE
        assert lights.sent == []

    asyncio.run(main())


@pytest.mark.parametrize("held, frames", [(False, 1), (True, 0)])
def test_an_e131_strip_is_not_blacked_out_while_held(held, frames):
    device = e131_driver.E131Device.__new__(e131_driver.E131Device)
    sent: list = []
    device._config = {"name": "e131", "channel_count": 3}
    device._sacn = type("Sacn", (), {"stop": lambda self: None})()
    device.device_lock = __import__("threading").Lock()
    device.flush = sent.append
    device_output.halt(held)
    device.deactivate()
    assert len(sent) == frames
