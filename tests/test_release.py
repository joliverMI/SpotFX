"""THE OWNER'S PANIC HANDLE — offline proof. Same discipline as
test_handover.py: no live handover, no real device, no audio hardware
(silence_audio + fakes only).

The proofs:
  1. the state machine: release() sheds the write grant in one atomic step,
     is idempotent, and refuses only mid-handover.
  2. release_room() stops each device class on fakes:
       - spectra owns       → the real SpectraSide on the headless harness:
                              the live stack actually tears down (dummy
                              device deactivates, audio hub closes).
       - already released   → idempotent, no device-class cleanup re-run.
       - mid-handover        → refused, nothing touched.
  3. the WLED and Hue vendored drivers each get an EXPLICIT release call on
     deactivate() (not just "stop sending and let the device time out"):
     WLED via the JSON API's {"live": false}, Hue via the existing
     action:"stop" entertainment-session call.
  4. the way back is the SAME guarded handover: run_handover(SPECTRA, ...)
     from a released record skips the (vacuous) quiesce step, and an
     activation failure lands back at released with no from-side to
     "restore".
  5. the write seam refuses while released: fx_seam.apply_writes.
  6. the frame watchdog treats a released room as healthy-dark, not dead
     (and correctly flags a live stack that ignored the release as the same
     split-brain tripwire).
  7. the liveness endpoint reports the released state honestly.
  8. the API route: not armed-gated, idempotent, 409 only mid-handover.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import headless, light_ownership as lo
from tests.conftest import OTHER_WORLD


def _run(coro):
    return asyncio.run(coro)


def _own_file(tmp_path, owner: str = None) -> None:
    """Isolated record file, settled on a starting owner. Default SPECTRA —
    the only world there is — because release_room()'s cleanup only runs
    from a settled owner that is not already `released` (which is the
    shipped default, so it cannot be the default here)."""
    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    lo._save(lo.OwnershipRecord(owner=owner or lo.SPECTRA))


_ORIGINAL_OWNERSHIP_FILE = lo.OWNERSHIP_FILE


@pytest.fixture(autouse=True)
def _restore_ownership_file():
    """lo.OWNERSHIP_FILE is a module global; _own_file() repoints it per test
    but nothing else here restores it. Without this, whichever tmp_path this
    module last pointed it at (e.g. a HANDING_OVER record from a 409 test)
    leaks into every test file that runs afterward and doesn't call
    _own_file() itself — including ones outside this module entirely."""
    yield
    lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


# ── 1. the state machine ──────────────────────────────────────────────────


def test_release_sheds_the_write_grant_atomically(tmp_path):
    _own_file(tmp_path)
    record = lo.release("spec: panic press")
    assert record.owner == lo.RELEASED
    assert not lo.writes_allowed(lo.SPECTRA)
    with pytest.raises(lo.OwnershipError):
        lo.mint_activation_grant(lo.SPECTRA)


def test_release_is_idempotent(tmp_path):
    _own_file(tmp_path)
    lo.release("first press")
    record = lo.release("second press")  # must not raise
    assert record.owner == lo.RELEASED
    assert any(e["event"] == "release_repeat" for e in record.history)


def test_release_refuses_mid_handover(tmp_path):
    _own_file(tmp_path, lo.RELEASED)
    lo.begin_handover(lo.SPECTRA)
    with pytest.raises(lo.OwnershipError):
        lo.release("spec: cannot release mid-swap")
    assert lo.load().owner == lo.HANDING_OVER


def test_release_from_spectra_also_lands_released(tmp_path):
    _own_file(tmp_path, lo.RELEASED)
    h = lo.begin_handover(lo.SPECTRA)
    lo.mark_quiesced(h.token)
    lo.commit(h.token)
    assert lo.load().owner == lo.SPECTRA
    record = lo.release("spec: panic while spectra owns")
    assert record.owner == lo.RELEASED


# ── 2. release_room(): cleanup over the REAL seams ──────────────────────────
#
# Two defects fixed here (merge-scout two-writers report, 2026-08-13,
# judging PR #34 against that night's incident):
#   1. cleanup no longer branches on from_world — it runs every time a
#      settled owner presses release, so a rogue writer the record didn't
#      know about still gets addressed. (That night's rogue was a SECOND
#      world: the external LedFX program systemd's Wants= had resurrected
#      behind the record's back. That program is retired — the Admiral,
#      2026-12-24, "we don't ever use the old spotfx world or old ledfx,
#      only spectra" — so the proofs that release reached it over real
#      HTTP went with it, along with the direct client they proved.)
#   2. release_room() verifies by reading real state back afterward and
#      reports it in ReleaseResult.verified/.problems instead of just
#      claiming success.


# ── 2b. release_room(): spectra → the real live stack tears down ────────────


def test_release_room_deactivates_the_real_spectra_live_stack(tmp_path, monkeypatch):
    from spectra.services import engine
    from spectra.services.handover import SpectraSide
    from spectra.services.live_host import live
    from spectra.services import release as release_svc

    _own_file(tmp_path, lo.RELEASED)
    headless.silence_audio()
    config_dir = tmp_path / "fx-live"
    headless.write_headless_config(str(config_dir))

    async def main():
        try:
            h = lo.begin_handover(lo.SPECTRA)
            lo.mark_quiesced(h.token)
            grant = lo.mint_activation_grant(lo.SPECTRA)
            side = SpectraSide(config_dir=str(config_dir), open_audio=False)
            await side.activate()
            lo.commit(h.token)
            assert live.active

            result = await release_svc.release_room("spec: spectra release")
            assert result.record.owner == lo.RELEASED
            # The device layer actually tore down — dummy device deactivated,
            # host gone, engine dark — not just the ownership record moving.
            assert not live.active
            assert engine.executor.mode == "recording"
            assert result.verified, result.problems
        finally:
            engine.go_dark()
            from fx import facade
            facade.set_host(None)
            if live.active:
                await live.deactivate()

    _run(main())


# ── 2c. release_room(): the pre-release Hue fade (spectra-release-restores-
#        lights) — the defect this file's PR fixes: deactivate() alone
#        stopped the entertainment SESSION but never touched the BULB, so
#        Hue held whatever it last streamed indefinitely. Proven both at
#        the wiring level (fade runs, and runs before stream teardown) and
#        against a fake bridge (spectra/services/release_fade.py has its
#        own payload/ordering/multi-bridge proofs in test_release_fade.py).


class _FakeHueDevice:
    type = "hue"

    def __init__(self, ip: str, calls: list):
        self.config = {"ip_address": ip, "entertainment_id": f"ent-{ip}", "username": "u"}
        self.calls = calls
        self.frozen = None

    async def set_frozen(self, frozen: bool) -> None:
        self.calls.append(("set_frozen", frozen))
        self.frozen = frozen


class _FakeHost:
    def __init__(self, devices: dict):
        self.devices = devices

    async def shutdown(self) -> None:
        """Lets _release_spectra_devices()'s real live.deactivate() tear
        this fake host down cleanly after the fade, same as a real FxHost —
        this test isn't proving teardown fidelity (see
        test_release_room_deactivates_the_real_spectra_live_stack for
        that), just that the fade lands first."""


def _fake_hue_bridge(calls: list):
    """A light genuinely takes every write it 2xx's — GET reflects whatever
    the last PUT's `on.on` said, so release_fade.py's own read-back
    confirms off without needing a retry (that retry path is proven
    separately in tests/test_release_fade.py against a bridge built to lie
    about it)."""
    import httpx

    state = {"on": True}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(("REST", request.method, path))
        if path == "/clip/v2/resource/entertainment":
            return httpx.Response(200, json={"data": [{"id": "e1", "owner": {"rid": "d1"}}]})
        if path == "/clip/v2/resource/light":
            return httpx.Response(200, json={"data": [{"id": "l1", "owner": {"rid": "d1"}}]})
        if path.startswith("/clip/v2/resource/entertainment_configuration/"):
            return httpx.Response(200, json={"data": [{"channels": [{"members": [
                {"service": {"rtype": "entertainment", "rid": "e1"}}]}]}]})
        if path.startswith("/clip/v2/resource/light/"):
            if request.method == "PUT":
                import json as _json
                body = _json.loads(request.content or b"{}")
                if "on" in body:
                    state["on"] = body["on"]["on"]
                return httpx.Response(200, json={"data": []})
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"on": {"on": state["on"]}}]})
        raise AssertionError(f"unexpected request {request.method} {path}")

    def fake_bridge_client(cfg):
        return httpx.AsyncClient(base_url=f"https://{cfg['ip_address']}",
                                 transport=httpx.MockTransport(handler))
    return fake_bridge_client


def test_release_room_fades_hue_bulbs_before_stopping_the_stream(tmp_path, monkeypatch):
    """The actual defect: a live Hue device gets a bridge-side fade-to-off
    BEFORE the live stack (and its entertainment stream) tears down —
    proven against a fake bridge, no real hardware."""
    from spectra.services import release as release_svc, release_fade
    from spectra.services.live_host import live

    _own_file(tmp_path)   # settled on spectra, so from_world != RELEASED
                          # and the device-class cleanup actually runs
    calls: list = []
    dev = _FakeHueDevice("10.0.0.1", calls)
    monkeypatch.setattr(live, "host", _FakeHost({"hue-lights": dev}))
    monkeypatch.setattr(release_fade, "_bridge_client", _fake_hue_bridge(calls))
    monkeypatch.setattr(release_fade, "RELEASE_FADE_MS", 0)
    release_fade._light_cache.clear()

    async def main():
        try:
            result = await release_svc.release_room("spec: fade before release")
            assert result.record.owner == lo.RELEASED
            assert dev.frozen is True
            put_calls = [c for c in calls if c[:2] == ("REST", "PUT")]
            assert len(put_calls) == 2, "dim PUT + off PUT reached the fake bridge"
        finally:
            release_fade._light_cache.clear()
            monkeypatch.setattr(live, "host", None)

    _run(main())


def test_release_room_fade_runs_before_spectra_device_teardown(tmp_path, monkeypatch):
    """Ordering matters: freezing the stream (part of the fade) needs a
    stream that's still up to freeze — so the fade must run before
    _release_spectra_devices() tears the live stack down."""
    from spectra.services import release as release_svc

    _own_file(tmp_path)
    order: list = []

    async def fake_fade():
        order.append("fade")
        return {"devices": [], "failed": []}

    async def fake_devices():
        order.append("spectra_devices")

    monkeypatch.setattr(release_svc, "_fade_hue_before_release", fake_fade)
    monkeypatch.setattr(release_svc, "_release_spectra_devices", fake_devices)

    result = _run(release_svc.release_room("spec: ordering"))
    assert result.record.owner == lo.RELEASED
    assert order == ["fade", "spectra_devices"]


def test_release_room_fade_is_a_noop_when_spectra_does_not_own_the_live_stack(tmp_path, monkeypatch):
    """No live stack (dark, or released) — nothing to fade, and the step
    must not raise or block the rest of release."""
    from spectra.services import release as release_svc
    from spectra.services.live_host import live

    _own_file(tmp_path)
    monkeypatch.setattr(live, "host", None)

    result = _run(release_svc._fade_hue_before_release())
    assert result == {"devices": [], "failed": []}


def test_release_room_reports_unverified_when_a_hue_light_stays_on(tmp_path, monkeypatch):
    """spectra-audit-2xx-proof (2026-08-16): release_fade.py's own read-back
    can find a light that never confirmed off after the fade's off write —
    release_room() must fold that into verified/problems rather than
    reporting a clean 'released' just because every process-level check
    (live.active) passed."""
    from spectra.services import release as release_svc

    _own_file(tmp_path)

    async def fake_fade():
        return {"devices": ["hue-lights"], "failed": [],
                "still_on": ["Standing Lamp"]}

    async def fake_devices():
        pass

    monkeypatch.setattr(release_svc, "_fade_hue_before_release", fake_fade)
    monkeypatch.setattr(release_svc, "_release_spectra_devices", fake_devices)

    result = _run(release_svc.release_room("spec: hue light stuck on"))
    assert result.record.owner == lo.RELEASED   # released stands regardless
    assert result.verified is False
    assert any("Standing Lamp" in p for p in result.problems)


def test_release_room_already_released_skips_device_cleanup(tmp_path, monkeypatch):
    from spectra.services import release as release_svc

    _own_file(tmp_path)
    lo.release("first press")

    called = []

    async def must_not_be_called(*a, **kw):
        called.append(True)
        raise AssertionError("device-class cleanup must not re-run when "
                             "already released")

    monkeypatch.setattr(release_svc, "_release_spectra_devices", must_not_be_called)

    result = _run(release_svc.release_room("second press"))
    assert result.record.owner == lo.RELEASED
    assert called == []
    assert result.verified


def test_release_room_refuses_mid_handover(tmp_path, monkeypatch):
    from spectra.services import release as release_svc

    _own_file(tmp_path, lo.RELEASED)
    lo.begin_handover(lo.SPECTRA)

    called = []
    monkeypatch.setattr(release_svc, "_release_spectra_devices",
                        lambda: called.append(True))

    with pytest.raises(lo.OwnershipError):
        _run(release_svc.release_room("spec: refuse mid-handover"))
    assert lo.load().owner == lo.HANDING_OVER
    assert called == []


# ── 3. per-device-class explicit release ─────────────────────────────────────


def test_wled_release_realtime_posts_live_false(monkeypatch):
    """The protocol-level proof: WLED.release_realtime() sends the
    documented JSON API call, not a raw UDP timeout packet."""
    from fx import utils as fx_utils

    calls = []

    class FakeResponse:
        ok = True
        status_code = 200

        def json(self):
            return {}

    def fake_post(url, timeout=0.5, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr(fx_utils.requests, "post", fake_post)

    wled = fx_utils.WLED("10.0.0.5")
    _run(wled.release_realtime())

    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "http://10.0.0.5/json/state"
    assert kwargs["json"] == {"live": False}


def test_wled_device_deactivate_fires_the_explicit_release():
    """The wiring proof: WLEDDevice.deactivate() reaches
    WLED.release_realtime() — not just relies on the UDP timeout lapsing."""
    from fx.devices.wled import WLEDDevice

    calls = []

    class FakeWLED:
        async def release_realtime(self):
            calls.append("release_realtime")

    class FakeLedfx:
        def __init__(self, loop):
            self.loop = loop

    async def main():
        dev = WLEDDevice(FakeLedfx(asyncio.get_running_loop()),
                         {"name": "strip", "pixel_count": 1})
        dev.wled = FakeWLED()
        dev.deactivate()
        await asyncio.sleep(0.05)  # let the fire-and-forget task run

    _run(main())
    assert calls == ["release_realtime"]


def test_wled_device_deactivate_before_async_initialize_does_not_crash():
    """deactivate() can run before async_initialize() ever set self.wled
    (e.g. a handover abort mid-setup) — must not raise."""
    from fx.devices.wled import WLEDDevice

    class FakeLedfx:
        def __init__(self, loop):
            self.loop = loop

    async def main():
        dev = WLEDDevice(FakeLedfx(asyncio.get_running_loop()),
                         {"name": "strip", "pixel_count": 1})
        assert dev.wled is None
        dev.deactivate()  # must not raise
        await asyncio.sleep(0.01)

    _run(main())


def test_hue_device_deactivate_stops_the_entertainment_session():
    """The already-explicit Hue release (unchanged by this work, verified
    here on a fake bridge): deactivate() PUTs action:"stop", freeing the
    group for Home Assistant."""
    import concurrent.futures
    from fx.devices.hue import HueDevice

    calls = []

    class FakeLedfx:
        def __init__(self, loop):
            self.loop = loop
            self.thread_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    config = {
        "name": "hue-strip", "ip_address": "10.0.0.9", "group_name": "zone",
        "udp_port": 2100, "hue_application_id": "app-id",
        "clientkey": "00" * 16, "username": "user",
        "entertainment_id": "ent-1", "pixel_count": 1,
    }

    async def main():
        dev = HueDevice(FakeLedfx(asyncio.get_running_loop()), config)

        def fake_hue_request(method, endpoint, data=None, ssl=False):
            calls.append((method, endpoint, data, ssl))
            return {}, {}

        dev._hue_request = fake_hue_request
        dev.deactivate()
        await asyncio.sleep(0.05)

    _run(main())
    assert calls == [("PUT",
                      "/clip/v2/resource/entertainment_configuration/ent-1",
                      {"action": "stop"}, True)]


# ── 4. the way back: the normal guarded handover, from released ─────────────


def test_way_back_handover_from_released_skips_the_vacuous_quiesce(tmp_path):
    from spectra.services import engine
    from spectra.services.handover import SpectraSide, run_handover
    from spectra.services.live_host import live

    _own_file(tmp_path)
    headless.silence_audio()
    config_dir = tmp_path / "fx-live"
    headless.write_headless_config(str(config_dir))
    lo.release("spec: start from released")

    class NeverCalledSide:
        name = OTHER_WORLD

        async def readiness_problems(self):
            raise AssertionError("from_side must never be consulted coming "
                                 "from released")

        async def quiesce(self):
            raise AssertionError("nothing to quiesce coming from released")

        async def verify_quiesced(self):
            raise AssertionError

        async def activate(self):
            raise AssertionError("nothing to restore coming from released")

        async def verify_active(self):
            raise AssertionError

        async def deactivate(self):
            raise AssertionError

    sides = {OTHER_WORLD: NeverCalledSide(),
            lo.SPECTRA: SpectraSide(config_dir=str(config_dir), open_audio=False)}

    async def main():
        try:
            record = await run_handover(lo.SPECTRA, sides, grace_s=0)
            assert record.owner == lo.SPECTRA
            assert live.active
        finally:
            engine.go_dark()
            from fx import facade
            facade.set_host(None)
            if live.active:
                await live.deactivate()

    _run(main())


def test_way_back_activation_failure_lands_back_at_released(tmp_path):
    from spectra.services.handover import HandoverFailed, run_handover

    _own_file(tmp_path)
    lo.release("spec: start from released")

    class FailingSpectraSide:
        name = lo.SPECTRA

        async def readiness_problems(self):
            return []

        async def activate(self):
            raise RuntimeError("simulated activation failure")

        async def verify_active(self):
            return False

        async def deactivate(self):
            pass

    sides = {OTHER_WORLD: object(),  # never touched — proves from_released
            lo.SPECTRA: FailingSpectraSide()}

    async def main():
        with pytest.raises(HandoverFailed):
            await run_handover(lo.SPECTRA, sides, grace_s=0)

    _run(main())
    # No from-side to "restore" — released was already the safe landing.
    assert lo.load().owner == lo.RELEASED
    assert lo.load().handover is None


# ── 5. the write seam refuses while released ─────────────────────────────────


def test_fx_seam_refuses_while_released(tmp_path):
    from spectra.services import fx_seam

    _own_file(tmp_path)
    lo.release("spec: seam must refuse")
    with pytest.raises(fx_seam.RoomReleased):
        _run(fx_seam.apply_writes([]))


# ── 6. watchdogs: released is healthy-dark, not dead ─────────────────────────


def test_frame_watchdog_treats_released_and_dark_as_alive():
    from spectra.services.frame_watchdog import evaluate

    alive, reason = evaluate(lo.RELEASED, live_active=False, frames_fresh=False)
    assert alive and reason is None


def test_frame_watchdog_flags_a_live_stack_that_ignored_the_release():
    from spectra.services.frame_watchdog import evaluate

    alive, reason = evaluate(lo.RELEASED, live_active=True, frames_fresh=True)
    assert not alive
    assert "panic release did not take" in reason


# ── 7. the liveness endpoint reports released honestly ───────────────────────


def test_liveness_reports_released_state_when_dark(tmp_path):
    from spectra.api.ownership import get_liveness

    _own_file(tmp_path)
    lo.release("spec: liveness released")

    async def main():
        resp = await get_liveness()
        body = json.loads(bytes(resp.body))
        assert resp.status_code == 200
        assert body["healthy"] and body["state"] == "released"
        assert body["owner"] == lo.RELEASED

    _run(main())


def test_liveness_reports_split_brain_if_live_stack_survives_release(tmp_path, monkeypatch):
    from spectra.api.ownership import get_liveness
    from spectra.services.live_host import live

    class FakeHost:
        virtuals: dict = {}
        devices: dict = {}

    _own_file(tmp_path)
    lo.release("spec: liveness split-brain")
    monkeypatch.setattr(live, "host", FakeHost())  # live.active becomes True

    async def main():
        resp = await get_liveness()
        body = json.loads(bytes(resp.body))
        assert resp.status_code == 503
        assert not body["healthy"] and body["state"] == "split-brain"

    _run(main())


# ── 8. the API route: not armed-gated, idempotent, 409 only mid-handover ─────


def test_release_api_not_armed_gated(tmp_path, monkeypatch):
    from spectra.api.ownership import post_release

    _own_file(tmp_path)
    monkeypatch.delenv("SPECTRA_HANDOVER_ARMED", raising=False)

    async def main():
        result = await post_release()
        assert result["result"] == "released"
        assert result["owner"] == lo.RELEASED

    _run(main())


def test_release_api_is_idempotent(tmp_path, monkeypatch):
    from spectra.api.ownership import post_release

    _own_file(tmp_path)
    monkeypatch.delenv("SPECTRA_HANDOVER_ARMED", raising=False)

    async def main():
        await post_release()
        result = await post_release()  # second press — must not error
        assert result["owner"] == lo.RELEASED

    _run(main())


def test_release_api_reports_unverified_loudly(tmp_path, monkeypatch):
    """The API surface for defect 3: when verification can't confirm reality
    matches, the route must not report a clean "released". result flips to
    "released-unverified" at HTTP 207, carrying the specific problems so the
    UI can warn ("these lights may still be lit") instead of going quiet."""
    from spectra.api.ownership import post_release
    from spectra.services import release as release_svc
    from spectra.services.live_host import live

    class FakeHost:
        virtuals: dict = {}
        devices: dict = {}

    _own_file(tmp_path)
    monkeypatch.delenv("SPECTRA_HANDOVER_ARMED", raising=False)
    # The live stack survives the release: cleanup is a no-op and a host is
    # still installed, so _verify_released()'s read-back finds `live.active`
    # — a release the room did not actually take.
    async def _no_teardown():
        pass

    monkeypatch.setattr(release_svc, "_release_spectra_devices", _no_teardown)
    monkeypatch.setattr(live, "host", FakeHost())

    async def main():
        response = await post_release()
        assert response.status_code == 207
        body = json.loads(bytes(response.body))
        assert body["result"] == "released-unverified"
        assert body["owner"] == lo.RELEASED
        assert body["problems"]

    _run(main())


def test_release_api_409_mid_handover(tmp_path):
    from fastapi import HTTPException
    from spectra.api.ownership import post_release

    _own_file(tmp_path, lo.RELEASED)
    lo.begin_handover(lo.SPECTRA)

    async def main():
        with pytest.raises(HTTPException) as exc:
            await post_release()
        assert exc.value.status_code == 409
        assert lo.load().owner == lo.HANDING_OVER

    _run(main())


# ── offline guarantee ────────────────────────────────────────────────────────


def test_no_audio_hardware_was_touched():
    from fx.compat_sounddevice import _LazySounddevice

    assert _LazySounddevice._module is None
