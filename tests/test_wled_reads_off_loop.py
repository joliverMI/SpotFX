"""NO WLED HTTP ON THE EVENT LOOP — HOUS-372-15, 2026-12-26.

House's review of PR 600 found a second, independent defect of the same
family as the 2026-12-25 watchdog kill and asked for it before the one
restart: `ownership_reconciler._foreign_wled_sources()` runs every 30 s and
awaits `wled.get_state()` for each WLED IN TURN, and that call ends in
`WLED._wled_request` — an `async def` that calls `requests.get` directly,
on the event loop. `fx/devices/wled.py::read_info`'s own docstring warns of
exactly this. The same blocking call sits on the loop in
`night_exit._read_wled` and in `night_power`'s read and set, where a silent
light delays a STOP during a night.

WHAT THESE TESTS MEASURE, against real sockets that accept the connection
and never answer (no live access, no fixture, no fake transport — the
unmodified vendored `WLED._wled_request` really does connect and really
does time out):

  * the EVENT LOOP KEEPS RUNNING while the call is in flight. The probe is
    an on-loop sampler ticking every 10 ms; on master it takes ZERO samples
    for the whole hold and its longest gap is the hold itself. That gap is
    the measurement that matters: for those seconds this process answers no
    HTTP request, broadcasts no WebSocket frame and runs no trigger tick,
    with every render thread still drawing.
  * the FRESHNESS MARKS keep advancing, read by an OFF-LOOP observer at
    wall-clock time. This reproduces House's own table: five silent lights,
    2.51 s held and 10 stale reads on master, 0 after the fix.

AN HONEST LIMIT, measured here and stated rather than implied: an ON-LOOP
reader of `live.fresh()` — which is what `frame_watchdog` and `GET
/api/liveness` both are — does NOT see those stale marks. The render
thread's `VirtualUpdateEvent`s pile up in `loop._ready` during the hold
(`fx/events.py::Events.fire_event` dispatches them with
`call_soon_threadsafe`) and CPython drains that queue before the expired
timer that resumes the sampler, so the marks read fresh again by the time
anything on the loop looks. So this hold is a proven, measured loop freeze
— it is NOT proof that it is what tripped the dead-man on 2026-12-25, and
`docs/agents/devices-and-ownership.md` says so in the same words.
"""
from __future__ import annotations

import asyncio
import json
import socket
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import light_ownership as lo
from fx.utils import WLED
from spectra.services.live_host import STALE_AFTER_S, LiveLights

#: Deliberately BELOW what one silent read costs (~0.5-1.0 s) and far
#: above what a healthy loop costs: a loop that never waits on HTTP ticks
#: its 10 ms sampler within a few milliseconds, so only a real hold comes
#: anywhere near this. On master every test below reports seconds.
MAX_ACCEPTABLE_LOOP_GAP_S = 0.5


# ── fixtures that do not answer ────────────────────────────────────────────

class SilentLight:
    """A light that ACCEPTS the connection and never answers — House's own
    reproduction shape, and the honest model of a WLED that is unpowered or
    saturated rather than absent. A listening socket nobody ever `accept`s
    completes the TCP handshake inside the kernel's accept queue, so the
    connect succeeds immediately and the caller then waits out its whole
    read timeout."""

    def __init__(self) -> None:
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self.address = f"127.0.0.1:{self._sock.getsockname()[1]}"

    def close(self) -> None:
        self._sock.close()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):          # keep pytest's output readable
        pass

    def _send(self, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.endswith("json/info"):
            self._send(dict(self.server.info))
        else:
            self._send(dict(self.server.state))

    def do_POST(self):
        if self.server.silent_on_write:
            # Took the connection, will never answer: the exact shape of a
            # controller that accepts a power write and stops talking.
            time.sleep(30)
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        self.server.writes.append(body)
        self.server.state.update(body)
        self._send(dict(self.server.state))


class AnsweringLight:
    """A real WLED-shaped HTTP endpoint. `silent_on_write` makes it answer
    every READ and then go silent on the power WRITE — which is how the set
    half of `night_power` gets exercised at all: a fixture that will not
    answer the read is never written to in the first place."""

    def __init__(self, *, on: bool = False, live: bool = False,
                 silent_on_write: bool = False) -> None:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.state = {"on": on, "bri": 128}
        self._server.info = {"live": live, "lip": ""}
        self._server.silent_on_write = silent_on_write
        self._server.writes = []
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        daemon=True)
        self._thread.start()
        self.address = "127.0.0.1:%d" % self._server.server_address[1]

    @property
    def writes(self) -> list:
        return self._server.writes

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def lights():
    """Hands out silent and answering lights and closes every one."""
    opened: list = []

    class Factory:
        def silent(self, count: int = 1):
            made = [SilentLight() for _ in range(count)]
            opened.extend(made)
            return made

        def answering(self, **kwargs):
            made = AnsweringLight(**kwargs)
            opened.append(made)
            return made

    yield Factory()
    for light in opened:
        light.close()


# ── the probe: what the loop and the freshness marks did ───────────────────

class FakeVirtual:
    def __init__(self, vid: str) -> None:
        self.id = vid
        self._active = True
        self._paused = False
        self._active_effect = type(
            "FakeEffect", (), {"type": "melt", "is_active": True,
                               "pixels": None})()
        self._thread = type("FakeThread", (),
                            {"is_alive": staticmethod(lambda: True)})()

    @property
    def active(self):
        return self._active

    @property
    def active_effect(self):
        return self._active_effect


@dataclass
class Measurement:
    """What happened to the loop while the call under test was in flight."""
    result: object = None
    wall_s: float = 0.0
    loop_samples: int = 0
    max_loop_gap_s: float = 0.0
    stale_reads: int = 0
    off_loop_samples: int = 0

    def __str__(self) -> str:
        return (f"{self.wall_s:.2f}s wall, loop sampled {self.loop_samples}x "
                f"(longest gap {self.max_loop_gap_s:.2f}s), "
                f"{self.stale_reads} stale freshness read(s) of "
                f"{self.off_loop_samples}")


class FakeDevice:
    def __init__(self, device_id: str, address: str | None,
                 type_: str = "wled") -> None:
        self.id = device_id
        self.type = type_
        self.wled = WLED(address) if address is not None else None


def _stack(device_ids_to_addresses: dict) -> LiveLights:
    """A LiveLights over a fake host whose WLED devices point at the given
    addresses — the real vendored `WLED` helper, so every read really goes
    over HTTP."""
    stack = LiveLights()
    virtuals = {vid: FakeVirtual(vid) for vid in ("crystal-mapper",
                                                 "tv-mapper")}
    devices = {did: FakeDevice(did, address)
               for did, address in device_ids_to_addresses.items()}
    registry = dict(virtuals)
    registry_devices = dict(devices)
    stack.host = type("FakeHost", (), {"virtuals": registry,
                                       "devices": registry_devices})()
    stack.expected_active_ids = set(virtuals)
    now = time.monotonic()
    stack.freshness.marks = {vid: now for vid in virtuals}
    return stack


async def measure(make_coro, stack: LiveLights, *,
                  settle_s: float = 0.2) -> Measurement:
    """Run `make_coro()` on this loop with a render plane behind it, and
    report what the loop and the freshness marks did meanwhile.

    The render thread stamps through `loop.call_soon_threadsafe`, which is
    how `fx/events.py::Events.fire_event` really dispatches every
    `VirtualUpdateEvent` — so the marks advance only while the loop is free
    to run callbacks, exactly as they do in the live process."""
    loop = asyncio.get_running_loop()
    stop = threading.Event()
    vids = list(stack.host.virtuals)
    measurement = Measurement()

    def stamp(vid: str) -> None:
        stack.freshness.marks[vid] = stack.freshness.now()

    def render() -> None:
        while not stop.is_set():
            for vid in vids:
                loop.call_soon_threadsafe(stamp, vid)
            time.sleep(0.02)                     # ~50 fps, as fx's own loop

    def observe() -> None:
        """The freshness marks at WALL-CLOCK time, read from outside the
        loop — the only vantage point from which a loop freeze is visible
        at all (see this module's docstring)."""
        while not stop.is_set():
            measurement.off_loop_samples += 1
            if not stack.fresh(STALE_AFTER_S):
                measurement.stale_reads += 1
            time.sleep(0.05)

    async def sample() -> None:
        last = time.monotonic()
        while not stop.is_set():
            await asyncio.sleep(0.01)
            now = time.monotonic()
            measurement.max_loop_gap_s = max(measurement.max_loop_gap_s,
                                             now - last)
            last = now
            measurement.loop_samples += 1

    threads = [threading.Thread(target=render, daemon=True),
               threading.Thread(target=observe, daemon=True)]
    for thread in threads:
        thread.start()
    sampler = asyncio.ensure_future(sample())
    try:
        await asyncio.sleep(settle_s)            # let the plane settle
        measurement.loop_samples = 0
        measurement.max_loop_gap_s = 0.0
        measurement.stale_reads = 0
        measurement.off_loop_samples = 0
        started = time.monotonic()
        measurement.result = await make_coro()
        measurement.wall_s = time.monotonic() - started
        # One more turn of the sampler, so the gap a hold opened is
        # recorded by the first sample that lands AFTER it.
        await asyncio.sleep(0.05)
    finally:
        stop.set()
        sampler.cancel()
        for thread in threads:
            thread.join(timeout=2.0)
    return measurement


def assert_loop_kept_running(measurement: Measurement, what: str) -> None:
    assert measurement.loop_samples >= 20, (
        f"{what} let the event loop run only {measurement.loop_samples} "
        f"times while it was in flight — it is holding the loop on WLED "
        f"HTTP ({measurement})")
    assert measurement.max_loop_gap_s < MAX_ACCEPTABLE_LOOP_GAP_S, (
        f"{what} held the event loop for "
        f"{measurement.max_loop_gap_s:.2f}s ({measurement}). Nothing on "
        f"this loop ran for that long: no HTTP answer, no WebSocket frame, "
        f"no trigger tick.")
    assert measurement.stale_reads == 0, (
        f"{what} left {measurement.stale_reads} of "
        f"{measurement.off_loop_samples} freshness reads stale "
        f"({measurement}) — every virtual looked stopped while every "
        f"render thread was still drawing")


# ── 1. the ownership reconciler (HOUS-372-15's own finding) ────────────────

def test_the_ownership_check_never_holds_the_loop_on_a_silent_light(
        tmp_path, monkeypatch):
    """ONE silent light must not cost the loop its half-second."""
    from spectra.services import ownership_reconciler as recon
    import spectra.services.live_host as live_host_module

    light = SilentLight()
    try:
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        stack = _stack({"crystal": light.address})
        monkeypatch.setattr(live_host_module, "live", stack)

        measurement = asyncio.run(measure(recon.check, stack))
    finally:
        light.close()

    assert_loop_kept_running(measurement, "the ownership reconciler's check()")
    assert measurement.result.violated is False, (
        "a light that cannot be reached cannot be painting anything — the "
        "reconciler proves a violation, it never assumes one")


def test_five_silent_lights_cost_the_loop_nothing_and_no_stale_read(
        tmp_path, monkeypatch):
    """HOUS-372-15's own table row: `master | 5 silent | 2.60 s held | 10
    stale reads | 1 trip` against `check moved to a worker thread | 5 silent
    | 0.00 s | 0 | 0`. The lights are asked one after another, so their
    costs ADD — which is how a 0.5 s fixture read reaches past the 2 s
    staleness limit."""
    from spectra.services import ownership_reconciler as recon
    import spectra.services.live_host as live_host_module

    silent = [SilentLight() for _ in range(5)]
    try:
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        stack = _stack({f"sconce-{i}": light.address
                        for i, light in enumerate(silent)})
        monkeypatch.setattr(live_host_module, "live", stack)

        measurement = asyncio.run(measure(recon.check, stack))
    finally:
        for light in silent:
            light.close()

    assert_loop_kept_running(
        measurement, "the ownership reconciler's check() over five silent "
                     "lights")
    assert measurement.result.violated is False


def test_the_reconciler_still_names_a_foreign_writer_from_a_worker_thread(
        tmp_path, monkeypatch):
    """Moving the read off the loop must not move the JUDGEMENT: a fixture
    answering `live` from somebody else's IP is still a violation, and this
    host's own IP still is not."""
    from spectra.services import ownership_reconciler as recon
    import spectra.services.live_host as live_host_module
    import fx.utils as fx_utils

    rogue = AnsweringLight(on=True, live=True)
    rogue._server.state["live"] = True
    rogue._server.state["lip"] = "192.168.1.50"
    mine = AnsweringLight(on=True, live=True)
    mine._server.state["live"] = True
    mine._server.state["lip"] = "10.0.0.5"
    try:
        monkeypatch.setattr(fx_utils, "get_local_ip", lambda: "10.0.0.5")
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        stack = _stack({"rogue": rogue.address, "mine": mine.address})
        monkeypatch.setattr(live_host_module, "live", stack)

        result = asyncio.run(recon.check())
    finally:
        rogue.close()
        mine.close()

    assert result.violated is True
    assert "rogue (lip=192.168.1.50)" in result.reasons[0]
    assert "mine" not in result.reasons[0]


# ── 2. the night's honest exit ─────────────────────────────────────────────

def test_the_night_exit_read_never_holds_the_loop(monkeypatch):
    """`night_exit._read_wled` asks json/state and json/info in turn. A
    silent fixture during a night's exit delays the whole report, and the
    exit runs at the END of a run — the moment the house is being handed
    back."""
    from spectra.services import night_exit

    light = SilentLight()
    try:
        stack = _stack({"sconce": light.address})
        device = stack.host.devices["sconce"]
        measurement = asyncio.run(
            measure(lambda: night_exit._read_wled(device), stack))
    finally:
        light.close()

    assert_loop_kept_running(measurement, "night_exit._read_wled")
    verdict, why, readback = measurement.result
    assert verdict == night_exit.VERDICT_UNKNOWN
    assert "did not answer" in why
    assert readback == {}


def test_the_night_exit_read_still_judges_a_fixture_it_can_reach():
    """The same read against a fixture that answers: the verdict, the
    sentence and the raw readback are unchanged by the thread hop."""
    from spectra.services import night_exit

    light = AnsweringLight(on=True, live=True)
    light._server.info = {"live": True, "lip": "10.0.0.5"}
    try:
        stack = _stack({"sconce": light.address})
        verdict, why, readback = asyncio.run(
            night_exit._read_wled(stack.host.devices["sconce"]))
    finally:
        light.close()

    assert verdict == night_exit.VERDICT_EMITTING
    assert readback == {"on": True, "bri": 128, "live": True,
                        "lip": "10.0.0.5"}
    assert "still taking a realtime stream from 10.0.0.5" in why


# ── 3. the night's power seam, read AND set ────────────────────────────────

def test_the_night_power_read_never_holds_the_loop():
    """`night_power.read_one` runs before a night's captures and again on
    the way out."""
    from spectra.services import night_power

    light = SilentLight()
    try:
        stack = _stack({"sconce": light.address})
        device = stack.host.devices["sconce"]
        measurement = asyncio.run(
            measure(lambda: night_power.read_one(device), stack))
    finally:
        light.close()

    assert_loop_kept_running(measurement, "night_power.read_one")
    reading = measurement.result
    assert reading.state == night_power.STATE_UNREADABLE
    assert reading.on is None


def test_the_night_power_set_never_holds_the_loop(monkeypatch):
    """THE SET HALF, and it is the one that matters most: `owned()`'s
    `finally` is what puts his switch back, and a fixture that takes the
    connection and never answers the write delays a STOP during a night."""
    from spectra.services import night_power

    # Answers every read (found switched OFF, so the run turns it on) and
    # then goes silent on the write.
    light = AnsweringLight(on=False, silent_on_write=True)
    try:
        stack = _stack({"sconce": light.address})
        device = stack.host.devices["sconce"]
        monkeypatch.setattr(night_power, "_is_tv_strip", lambda did: False)

        async def drive():
            async with night_power.owned([device]) as result:
                pass
            return result

        measurement = asyncio.run(measure(drive, stack))
    finally:
        light.close()

    assert_loop_kept_running(measurement, "night_power.owned()")
    result = measurement.result
    assert result.actions["sconce"] == "failed"
    assert any("could NOT be turned on" in p for p in result.problems)


def test_the_night_power_round_trip_still_reads_back_its_own_write():
    """Unchanged behaviour against a fixture that answers: found off,
    turned on, CONFIRMED by a read-back, and the switch put back."""
    from spectra.services import night_power

    light = AnsweringLight(on=False)
    try:
        stack = _stack({"sconce": light.address})
        device = stack.host.devices["sconce"]

        async def drive():
            async with night_power.owned([device]) as result:
                assert light._server.state["on"] is True
            return result

        result = asyncio.run(drive())
    finally:
        writes = list(light.writes)
        light.close()

    assert result.actions["sconce"] == "turned_on"
    assert result.restored == ["sconce"]
    assert writes == [{"on": True}, {"on": False}]


# ── 4. the night redarken's own stream stop ────────────────────────────────

def test_the_redarken_quiesce_never_holds_the_loop(monkeypatch):
    """`night_held_dark.quiesce_in_scope_device_before_power_off` POSTs
    `{"live": false}` to the fixture before `night_power` switches it off —
    the same blocking transport, on the same night-stop path."""
    from spectra.services import night_held_dark

    light = SilentLight()
    try:
        stack = _stack({"sconce": light.address})
        monkeypatch.setattr(night_held_dark, "_host", lambda: stack.host)
        monkeypatch.setattr(
            night_held_dark, "_active",
            type("FakeActive", (), {"device_ids": {"sconce"},
                                    "stream_stopped": set()})(),
            raising=False)

        measurement = asyncio.run(measure(
            lambda: night_held_dark
            .quiesce_in_scope_device_before_power_off("sconce"), stack))
    finally:
        light.close()

    assert_loop_kept_running(measurement, "the redarken's stream stop")


# ── 5. the rule, pinned ────────────────────────────────────────────────────

def test_no_spectra_service_awaits_a_blocking_wled_call_on_the_loop():
    """THE RULE, not just today's four callers. Every `fx.utils.WLED`
    method is a blocking `requests` call wearing an `async def`, so
    `await <helper>.<method>()` anywhere under `spectra/` is this defect
    again. The sanctioned shapes are `wled_offloop.call/run`,
    `live_host.read_emission` and `house_fixtures`' own executor hop — all
    of which drive the SAME vendored transport from a worker thread."""
    import re

    blocking = ("get_state", "get_info", "get_config", "get_nodes",
                "get_segments", "get_power_state", "set_power_state",
                "get_brightness", "release_realtime", "flush_sync_settings",
                "get_sync_settings", "reboot")
    #: Matched on the RECEIVER as well as the method, because `get_state`
    #: is also Home Assistant's (`ha_client.get_state`) and
    #: `house_fixtures`' own already-off-loop injection seam
    #: (`deps.get_state`) — neither of which is a WLED helper. The naming
    #: convention this leans on is the one every caller in this codebase
    #: already follows: the helper is `wled`, `helper`, or an attribute
    #: reached as `<something>.wled`.
    patterns = [
        re.compile(r"await\s+(?:[A-Za-z_][\w.]*\.)?(?:wled|helper)\.(?:"
                   + "|".join(blocking) + r")\s*\("),
        re.compile(r"await\s+[A-Za-z_][\w.]*\._wled_request\s*\("),
    ]
    root = Path(__file__).resolve().parent.parent / "spectra"
    offenders = []
    for path in sorted(root.rglob("*.py")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if any(p.search(line) for p in patterns):
                offenders.append(f"{path.relative_to(root.parent)}:{number}: "
                                 f"{line.strip()}")
    assert offenders == [], (
        "these await a blocking WLED call directly on the event loop — run "
        "it through spectra/services/wled_offloop.py instead:\n  "
        + "\n  ".join(offenders))
