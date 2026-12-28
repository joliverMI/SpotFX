"""THE OTHER ENGINE OWNS THE LIGHTS — `owner: engine` on the ownership record.

Intent (the ask this file proves): while the record names `engine`, Disco
Lights writes to no light and tells nobody it took or released them; the
way back is come-back, at the switch's current counter, and the handover
route takes nothing; a record deleted while it named `engine` gives no
writes.

Fake fixtures, a mock Hue bridge and a mock River only: every write and every
message lands in a list, and the list is what is asserted. The same fakes
record writes when the record names `spectra`, which is how each empty list is
known to be capable of being full.
"""
from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from fx import light_ownership as lo
from fx.devices import hue as hue_driver
from fx.devices import wled as wled_module
from spectra.api import ownership as ownership_api
from spectra.services import activation_report as ar
from spectra.services import (ambient, dark_fixture_watch, engine, fx_seam,
                              handover,
                              night_take, night_window, ownership_reconciler,
                              pretake_ping, show_actions, show_lease,
                              show_output)
from spectra.services.live_host import live
from tests.test_activation_report import (_FakeDevice, _FakeWled, _room,  # noqa: F401
                                          fake_live)
from tests.test_ambient import (FakeHost, FakeHueDevice,  # noqa: F401
                                _clear_light_cache, _fast_ambient_pacing,
                                _hue_handler, _install_bridge)
from tests.test_device_identity import (ACTUAL, LEFT_SCONCE_BARE,  # noqa: F401
                                        LEFT_SCONCE_MAC, PINNED, _device,
                                        _patch_network)
from tests.test_house_fixtures import _settle, seam  # noqa: F401


#: Taken at import, before any fixture stands in for it.
_real_ownership_refusal = show_output.ownership_refusal


def _run(coro):
    return asyncio.run(coro)


#: A test fixture, not his: the real token lives only in the service's
#: environment.
SWITCH_TOKEN = "a-test-switch-token-not-his"
SWITCH_AUTH = f"Bearer {SWITCH_TOKEN}"


def _engine(switch: int = 3) -> None:
    lo._save(lo.OwnershipRecord(owner=lo.ENGINE, switch=switch))


@pytest.fixture
def river(monkeypatch):
    """River, configured, over a mock transport: every event it is sent."""
    events: list[str] = []
    monkeypatch.setenv("SPECTRA_PRETAKE_URL", "http://river.invalid/pretake")
    monkeypatch.setenv("SPECTRA_PRETAKE_SETTLE_MS", "0")

    def handler(request):
        events.append(json.loads(request.content)["event"])
        return httpx.Response(200, json={"ok": True})

    real_client = httpx.AsyncClient

    def client(*a, **kw):
        kw.setdefault("transport", httpx.MockTransport(handler))
        return real_client(*a, **kw)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    pretake_ping.reset()
    yield events
    pretake_ping.reset()


class _Side:
    name = lo.SPECTRA

    def __init__(self, log, *, comes_up=True):
        self.log, self.comes_up = log, comes_up

    async def readiness_problems(self):
        return []

    async def quiesce(self):
        self.log.append("quiesce")

    async def verify_quiesced(self):
        return True

    async def activate(self):
        self.log.append("activate")

    async def verify_active(self):
        return self.comes_up

    async def deactivate(self):
        self.log.append("deactivate")


@pytest.fixture
def sides(monkeypatch):
    log: list[str] = []
    monkeypatch.setenv("SPECTRA_HANDOVER_ARMED", "1")
    monkeypatch.setenv("SPECTRA_SWITCH_TOKEN", SWITCH_TOKEN)
    monkeypatch.setattr(handover, "production_sides",
                        lambda **kw: {lo.SPECTRA: _Side(log)})

    async def ready(*a, **kw):
        return None

    monkeypatch.setattr(handover, "readiness_refusal", ready)
    monkeypatch.setattr(handover, "HUE_RELEASE_GRACE_S", 0.0)
    return log


def _post(**body):
    return _run(ownership_api.post_handover(ownership_api.HandoverRequest(**body)))


# ── the record ──────────────────────────────────────────────────────────────

def test_engine_is_a_settled_owner_that_grants_nothing():
    _engine(switch=7)
    record = lo.load()
    assert (record.owner, record.switch) == ("engine", 7)
    assert not lo.writes_allowed(lo.SPECTRA)
    with pytest.raises(lo.OwnershipError):
        lo.mint_activation_grant(lo.SPECTRA)
    with pytest.raises(fx_seam.HandoverInProgress, match="new engine"):
        _run(fx_seam.apply_writes([{"virtual_id": "crystal-mapper"}]))


def test_a_record_that_never_changed_engine_is_saved_with_todays_keys():
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    assert set(json.loads(lo.OWNERSHIP_FILE.read_text())) == {
        "owner", "handover", "updated_at", "history"}


# Intent: the pull request's review asked that the counter a way back needs
# can be read from the ownership answer.
def test_the_ownership_answer_reports_the_counter_the_way_back_needs():
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    assert _run(ownership_api.get_ownership())["switch"] == 0
    _engine(switch=3)
    assert _run(ownership_api.get_ownership())["switch"] == 3


def test_a_record_in_a_newer_format_drives_nothing():
    """Intent (the review's ask): the record carries a format version, so code
    that cannot read a newer one does not take the lights on it."""
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA, switch=3))
    saved = json.loads(lo.OWNERSHIP_FILE.read_text())
    assert saved["format"] == lo.RECORD_FORMAT
    lo.OWNERSHIP_FILE.write_text(json.dumps(
        {**saved, "format": lo.RECORD_FORMAT + 1}))
    record = lo.load()
    assert (record.owner, record.switch) == ("engine", 3)
    with pytest.raises(lo.OwnershipError):
        lo.mint_activation_grant(lo.SPECTRA)


def test_a_record_deleted_while_it_named_engine_drives_nothing(sides, river):
    _engine()
    lo.OWNERSHIP_FILE.unlink()
    assert lo.load().owner == "released"
    assert _run(handover.resume_own_room(_Side(sides))) is False
    with pytest.raises(lo.OwnershipError):
        lo.mint_activation_grant(lo.SPECTRA)
    with pytest.raises(fx_seam.RoomReleased):
        _run(fx_seam.apply_writes([{"virtual_id": "crystal-mapper"}]))
    assert (sides, river) == ([], [])


# ── the way back is come-back, and it needs the counter ─────────────────────

def _come_back(**body):
    return ownership_api.post_come_back(ownership_api.ComeBackRequest(
        other_side_stopped=True, **body), authorization=SWITCH_AUTH)


@pytest.mark.parametrize("wait", [True, False])
@pytest.mark.parametrize("switch", [2, 4])
def test_a_take_without_the_current_counter_is_refused_before_any_message(
        sides, river, wait, switch):
    _engine(switch=3)
    before = lo.OWNERSHIP_FILE.read_text()
    with pytest.raises(HTTPException) as refused:
        _run(_come_back(wait=wait, switch=switch))
    assert refused.value.status_code == 409
    assert (sides, river) == ([], [])
    assert lo.OWNERSHIP_FILE.read_text() == before


# Intent (the review of the stand-down change, section 5): the counter is on
# GET /ownership for anyone to read, so the handover route takes nothing from
# `engine`, even at the current counter, and names come-back instead.
@pytest.mark.parametrize("wait", [True, False])
def test_the_handover_route_takes_nothing_from_engine_at_its_counter(
        sides, river, wait):
    _engine(switch=3)
    before = lo.OWNERSHIP_FILE.read_text()
    with pytest.raises(HTTPException) as refused:
        _post(to="spectra", wait=wait, switch=3)
    assert refused.value.status_code == 409
    assert "/api/ownership/come-back" in refused.value.detail
    assert (sides, river) == ([], [])
    assert lo.OWNERSHIP_FILE.read_text() == before


def test_a_caller_over_http_cannot_claim_to_be_come_back(sides, river):
    from fastapi.testclient import TestClient
    from spectra.app import create_app

    _engine(switch=3)
    before = lo.OWNERSHIP_FILE.read_text()
    answer = TestClient(create_app()).post(
        "/api/ownership/handover?from_come_back=true",
        json={"to": "spectra", "switch": 3, "from_come_back": True})
    assert answer.status_code == 409
    assert "/api/ownership/come-back" in answer.json()["detail"]
    assert (sides, river) == ([], [])
    assert lo.OWNERSHIP_FILE.read_text() == before


@pytest.mark.parametrize("wait", [True, False])
def test_come_back_at_the_current_counter_runs_the_ordinary_take(
        sides, river, wait):
    _engine(switch=3)

    async def scenario():
        await _come_back(wait=wait, switch=3)
        await asyncio.gather(*ownership_api._BACKGROUND_HANDOVERS)

    _run(scenario())
    assert river == ["pre_take"]
    assert sides == ["activate"]
    assert (lo.load().owner, lo.load().switch) == ("spectra", 3)


def test_a_failed_take_back_lands_on_engine_with_its_counter(sides, river):
    _engine(switch=3)
    with pytest.raises(handover.HandoverFailed):
        _run(handover.run_handover(
            lo.SPECTRA, {lo.SPECTRA: _Side(sides, comes_up=False)},
            grace_s=0, switch=3))
    assert (lo.load().owner, lo.load().switch) == ("engine", 3)


# ── nothing is told it took or released ─────────────────────────────────────

def test_release_is_refused_and_tells_river_nothing(monkeypatch, river):
    from spectra.services import release as release_svc
    steps: list[str] = []

    async def step():
        steps.append("fixtures")

    monkeypatch.setattr(release_svc, "_fade_hue_before_release", step)
    monkeypatch.setattr(release_svc, "_release_spectra_devices", step)
    _engine()
    with pytest.raises(HTTPException) as refused:
        _run(ownership_api.post_release())
    assert refused.value.status_code == 409
    assert (steps, river) == ([], [])
    assert lo.load().owner == "engine"


def test_resume_at_start_up_leaves_the_other_engine_alone(sides, river):
    _engine()
    assert _run(handover.resume_own_room(_Side(sides))) is False
    assert (sides, river) == ([], [])


def test_the_night_take_is_refused_before_it_tells_river(sides, river):
    _engine()
    result = _run(night_take.take_room("night-1",
                                       sides={lo.SPECTRA: _Side(sides)}))
    assert not result.took and result.owner_before == "engine"
    assert (sides, river) == ([], [])


def test_a_window_left_open_is_closed_only_once_engine_is_gone(river):
    night_window.save_marker(run_id="night-1", room_id="all")
    _engine()
    assert _run(night_window.recover_orphaned_window()) == {}
    assert river == [] and night_window.holding()
    lo._save(lo.OwnershipRecord(owner=lo.RELEASED))
    _run(night_window.recover_orphaned_window())
    assert river == ["window_close"] and not night_window.holding()


# ── the house module ────────────────────────────────────────────────────────

@pytest.fixture
def stack_up(monkeypatch):
    """A live, facade-driven stack, so the record is the only thing that can
    refuse."""
    monkeypatch.setattr(live, "host", FakeHost({}))
    monkeypatch.setattr(engine, "executor", SimpleNamespace(mode="facade"))
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))


def test_the_house_tick_and_fixture_power_write_nothing(seam, stack_up,
                                                        monkeypatch):
    monkeypatch.setattr(show_output, "ownership_refusal",
                        _real_ownership_refusal)
    seam.set_mode()
    seam.hf.set_fixture("crystal", power="off")
    _run(_settle(seam.hf))
    assert "crystal" in [d for d, _ in seam.posts]
    seam.posts.clear()

    _engine()
    seam.hf.set_fixture("sconce-kitchen-left", power="off")
    seam.hf.set_fixture("crystal", power="on")
    _run(_settle(seam.hf))
    assert seam.posts == []


def test_the_houses_hue_hold_reaches_no_bulb(monkeypatch):
    calls: list = []
    _install_bridge(monkeypatch, _hue_handler(calls))
    device = FakeHueDevice("10.0.0.1", calls)
    monkeypatch.setattr(live, "host", FakeHost({"hue-lights": device}))
    looks = (("*", "hold", 284, None, 100.0),)

    _engine()
    _run(ambient.reconcile_looks(looks, 0))
    assert calls == []

    async def direct_write():
        async with ambient._bridge_client(device.config) as client:
            await ambient._hue_put(client, "/clip/v2/resource/light/l1", {})

    with pytest.raises(ambient.RoomNotOurs):
        _run(direct_write())
    assert calls == []

    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    _run(ambient.reconcile_looks(looks, 0))
    assert [c for c in calls if c[1] == "PUT"]


# ── the Light Show lease ────────────────────────────────────────────────────

def test_a_lapsing_show_lease_writes_nothing(monkeypatch, river):
    calls: list = []
    _install_bridge(monkeypatch, _hue_handler(calls))
    monkeypatch.setattr(live, "host", FakeHost(
        {"hue-lights": FakeHueDevice("10.0.0.1", calls)}))
    now = {"ms": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: now["ms"])
    ended: list = []
    real_end_show = show_actions.end_show

    async def end_show(*a, **kw):
        ended.append(await real_end_show(*a, **kw))

    monkeypatch.setattr(show_actions, "end_show", end_show)
    _engine()
    show_lease.start("lights-out", 15)
    now["ms"] += 20_000
    _run(show_lease._lapse_check())
    assert len(ended) == 1
    assert (calls, river) == ([], [])


# ── the watches ─────────────────────────────────────────────────────────────

def test_the_dark_light_watch_and_the_second_writer_check_read_nothing(
        stack_up, monkeypatch):
    assert dark_fixture_watch._production_gate() is None
    _engine()
    assert dark_fixture_watch._production_gate() is not None

    async def no_read():
        raise AssertionError("read a fixture while engine holds the lights")

    monkeypatch.setattr(ownership_reconciler, "_foreign_wled_sources", no_read)
    assert not _run(ownership_reconciler.check()).violated


def test_the_activation_retry_rebuilds_no_driver(fake_live):
    dark = _FakeDevice("dining-table", "Dining Table", "x.invalid",
                       destination=None, wled=_FakeWled(unreachable=True))
    _room(fake_live, dark)
    ar.record_from_live(ar.SOURCE_TAKE_BACK, {},
                        {"dining-table": "could not confirm live state"})
    _engine()
    _run(ar.recheck(probe_timeout_s=0.2))
    assert dark.init_calls == 0 and dark.activate_calls == 0


# ── the Hue driver's own reconnect loop ─────────────────────────────────────

class _Ledfx:
    def __init__(self, loop, executor):
        self.loop, self.thread_executor = loop, executor


def _hue_device(ledfx, requests):
    """A real HueDevice whose bridge calls and DTLS socket are recorded;
    __init__ is skipped, it probes a bridge."""
    device = hue_driver.HueDevice.__new__(hue_driver.HueDevice)
    device._ledfx = ledfx
    device._config = {"name": "Dining Hues", "ip_address": "192.0.2.1",
                      "entertainment_id": "ent", "udp_port": 2100}
    device._reconnect_lock = threading.Lock()
    device._reconnecting = False
    device._stream_ready = False
    device._last_reconnect_attempt = 0.0
    device._frozen = False
    device._scope_refusal = None
    device._sock = None
    device._active = True
    device.status = {}
    device._id = device._type = "hue"
    device._hue_request = lambda method, endpoint, data=None, **kw: \
        requests.append((method, data))
    device._area_scope_refusal = lambda: None

    def no_session():
        raise OSError("the bridge is not answering")

    device._open_dtls = no_session
    device._cleanup_socket = lambda: None
    device.deactivate = lambda: None        # Device.__del__ calls it
    return device


def _a_minute_of_frames(monkeypatch) -> list:
    requests: list = []
    clock = {"s": 1000.0}
    monkeypatch.setattr(hue_driver.time, "monotonic", lambda: clock["s"])

    async def scenario():
        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(1) as executor:
            device = _hue_device(_Ledfx(loop, executor), requests)
            attempts: list = []

            async def one_attempt():
                attempts.append(clock["s"])
                try:
                    await loop.run_in_executor(executor,
                                               device._blocking_activate)
                except (OSError, hue_driver._ActivationCancelled):
                    pass
                device._reconnecting = False

            device._async_activate_stream = one_attempt
            for _ in range(60):
                device.flush([])
                for _ in range(2):          # the thread-safe hand-off lands
                    await asyncio.sleep(0)
                await asyncio.gather(*(asyncio.all_tasks()
                                       - {asyncio.current_task()}))
                clock["s"] += 1.0

    _run(scenario())
    return requests


def test_the_hue_reconnect_loop_starts_no_session_for_a_minute(monkeypatch):
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    assert ("PUT", {"action": "start"}) in _a_minute_of_frames(monkeypatch)
    _engine()
    assert _a_minute_of_frames(monkeypatch) == []


def test_an_activation_already_queued_sends_no_start(monkeypatch):
    requests: list = []
    device = _hue_device(None, requests)
    _engine()
    with pytest.raises(hue_driver._ActivationCancelled):
        device._blocking_activate()
    assert requests == []


# ── what changes under a pass that is already running ───────────────────────

@pytest.fixture
def house_room(seam, stack_up, monkeypatch):
    """The house seam, with the ownership record as the thing that refuses and
    that says the room was released."""
    monkeypatch.setattr(show_output, "ownership_refusal",
                        _real_ownership_refusal)
    seam.hf.deps.released = seam.hf.Deps.__dataclass_fields__[
        "released"].default
    seam.set_mode()
    return seam


@pytest.mark.parametrize("by_way_of_engine", [False, True])
def test_a_record_deleted_after_naming_engine_hands_no_power_back(
        house_room, by_way_of_engine):
    house_room.hf.set_fixture("crystal", power="off")
    _run(_settle(house_room.hf))
    assert house_room.state["crystal"]["on"] is False
    if by_way_of_engine:
        _engine()
        _run(_settle(house_room.hf))
    lo.OWNERSHIP_FILE.unlink()

    async def released_pass():
        await house_room.hf.tick()
        if house_room.hf._rt.handback_task is not None:
            await house_room.hf._rt.handback_task

    _run(released_pass())
    # A release by way of no other engine does hand the power back.
    assert house_room.ip_posts == ([] if by_way_of_engine
                                   else [("crystal", {"on": True})])


def test_a_light_off_before_the_take_is_off_after_a_round_trip(house_room):
    """Intent (the review's ask of the `engine` owner): lights that were off
    before a take are off again after a round trip through the other engine."""
    house_room.state["porch-rail"].update({"on": False})

    async def released_pass():
        await house_room.hf.tick()
        if house_room.hf._rt.handback_task is not None:
            await house_room.hf._rt.handback_task

    _run(_settle(house_room.hf))
    assert house_room.state["porch-rail"]["on"] is True

    _engine(switch=3)
    _run(_settle(house_room.hf))
    house_room.state["crystal"]["on"] = False       # the other engine's doing
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA, switch=3))
    _run(_settle(house_room.hf))
    assert house_room.state["crystal"]["on"] is True
    assert house_room.ip_posts == []

    lo._save(lo.OwnershipRecord(owner=lo.RELEASED, switch=3))
    _run(released_pass())
    assert house_room.ip_posts == [("porch-rail", {"on": False})]


@pytest.mark.parametrize("passed_between", [False, True])
def test_a_repeated_stand_down_at_a_later_counter_keeps_the_off_state(
        house_room, passed_between):
    """Intent (the same ask): off before the take, off after the round trip,
    also when the switch stands down again at a later counter."""
    house_room.state["porch-rail"].update({"on": False})
    _run(_settle(house_room.hf))
    _engine(switch=3)
    _run(_settle(house_room.hf))
    _engine(switch=4)
    if passed_between:
        _run(_settle(house_room.hf))
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA, switch=4))
    _run(_settle(house_room.hf))
    lo._save(lo.OwnershipRecord(owner=lo.RELEASED, switch=4))

    async def released_pass():
        await house_room.hf.tick()
        if house_room.hf._rt.handback_task is not None:
            await house_room.hf._rt.handback_task

    _run(released_pass())
    assert house_room.ip_posts == [("porch-rail", {"on": False})]


def test_a_power_write_is_not_retried_once_engine_holds_the_lights(house_room):
    async def refuse_and_flip(dev, payload):
        house_room.posts.append((dev.id, dict(payload)))
        if "on" in payload:
            _engine()
            raise TimeoutError("no answer")

    house_room.hf.deps.post = refuse_and_flip
    house_room.hf.set_fixture("crystal", power="off")
    _run(_settle(house_room.hf))
    assert house_room.posts == [("crystal", {"live": False}),
                                ("crystal", {"on": False})]


@pytest.mark.parametrize("power", ["off", "on"])
def test_engine_arriving_during_the_first_read_leaves_nothing_posted(
        house_room, power):
    house_room.state["crystal"]["on"] = power == "off"
    read = house_room.hf.deps.get_state

    async def read_and_flip(dev):
        _engine()
        return await read(dev)

    house_room.hf.deps.get_state = read_and_flip
    house_room.hf.set_fixture("crystal", power=power)
    _run(_settle(house_room.hf))
    assert house_room.reads and house_room.posts == []


def test_a_driver_rebuilt_as_engine_arrives_is_not_started():
    device = _FakeDevice("dining-table", "Dining Table", "x.invalid",
                         destination=None)

    async def resolve_and_flip():
        device._destination = "192.0.2.7"
        _engine()

    device.async_initialize = resolve_and_flip
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    assert _run(ar._retry_driver_init(device)) is False
    assert device.activate_calls == 0


def test_a_light_found_elsewhere_as_engine_arrives_keeps_its_old_address(
        monkeypatch):
    _patch_network(monkeypatch, {ACTUAL: LEFT_SCONCE_BARE},
                   names={"wled-000001.local": ACTUAL})
    answer = wled_module.read_info

    def answer_and_flip(address, timeout):
        _engine()
        return answer(address, timeout)

    monkeypatch.setattr(wled_module, "read_info", answer_and_flip)
    device = _device(hardware_id=LEFT_SCONCE_MAC)
    device._destination = PINNED
    device.setup_subdevice()
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))

    assert _run(device.reconcile_address()) is None
    assert lo.load().owner == "engine"
    assert (device._config["ip_address"], device._destination,
            device.subdevice._destination) == (PINNED, PINNED, PINNED)
