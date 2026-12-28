"""THE RENDER-PLANE DEAD-MAN, after the 2026-12-25 watchdog kill.

What happened (`data/spectra-watchdog-1225/report.md`, read-only diagnosis,
live commit `15feed82`): `spectra.service` was SIGABRT-ed by its systemd
watchdog at 21:48 EST on 2026-12-25 after the render-plane dead-man
withheld two consecutive pings; the same dead-man had tripped twice before
that in the same process (20:25, 21:24), each time clearing on the very
next 30 s tick. The core dump of the killed process shows every render
thread alive and pacing in `time.sleep()`, the asyncio loop idle, the
executor pool idle, nothing in `sendto` and no lock pile-up. So the render
plane was RUNNING while the dead-man said it had stopped, and the only
thing the kill actually proved is that `live.fresh()` read False at two
instants 30 s apart.

Five defects that made that possible, one test section each:

  1. THE TRIP LOG NAMED NOTHING. `frame_watchdog._tick`'s CRITICAL line
     carried `evaluate()`'s generic sentence — no virtual id, no age, no
     active count — and nothing survived the kill. Diagnosing it needed an
     827 MB core dump.
  2. THE DEAD-MAN AND THE LIVENESS ENDPOINT MUST NOT DISAGREE in the
     dangerous direction: whatever state the dead-man treats as fatal,
     `GET /api/liveness` must not call healthy. (The report reads §5.2 as
     "liveness reports healthy over exactly that state" by comparing
     `fresh()` against `activation_gaps()` alone; master's `healthy` bit
     also requires every ACTIVE virtual fresh, so the two already agreed on
     the freshness term. What was missing is that the identity was neither
     documented nor pinned, and the endpoint never showed the dead-man's
     own view. Both are fixed here, and the grace window below is exactly
     the kind of edit that would have broken the identity silently.)
  3. "NEVER STAMPED" WAS SCORED `inf`. `ages.get(vid, float("inf"))` gives
     a virtual that has not stamped since the stack came up zero grace and
     no name, and `Virtual.activate()` marks `_active` True BEFORE its
     render thread exists — so every activation opens a window in which
     `fresh()` is false for a virtual that is perfectly healthy.
     "Stamped and then stopped" keeps the old, strict 2 s limit.
  4. A SOURCE, AT ITS SOURCE. `Virtual.set_effect(None)` left an ACTIVE
     virtual holding no effect at all: the render thread keeps pacing, the
     gate at `fx/virtuals.py` never assembles, no `VirtualUpdateEvent` is
     ever fired again, and the dead-man kills the process ~30-90 s later
     with a nameless line. `Registry.create()` returns None (warning only)
     for an effect type that is not registered, and three callers hand its
     result straight to `set_effect` — `fx/facade.py`'s effect write and
     `night_held_dark._black_out`/`_restore_effects`. This is a PROVEN
     REACHABLE source of exactly the fault shape; it is NOT proven to be
     the one that fired on 2026-12-25.
  5. HYSTERESIS. The predicate was sampled ONCE every 30 s and a single
     stale sample withheld a ping, so a 2-second blip was one coin-flip
     away from restarting his house at bedtime. The plane is now sampled
     every second and pings are withheld only after a CONTINUOUS stale run
     — `WatchdogSec` and `STALE_AFTER_S` are untouched, exactly as the
     report's "explicitly not recommended" says.

No live access: a fake host for the bookkeeping proofs, a real headless
`FxHost` over vendored dummy devices for the `set_effect` proof, and
`tests/conftest.py`'s autouse isolation for the ownership record and the
fire history.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import light_ownership as lo
from spectra.services import frame_watchdog
from spectra.services.live_host import LiveLights


# ── a fake render plane: just enough shape for the bookkeeping ─────────────

class FakeEffect:
    def __init__(self, type_="melt", is_active=True):
        self.type = type_
        self.is_active = is_active
        self.pixels = None


class FakeVirtual:
    def __init__(self, vid, active=True, effect=None, paused=False,
                 thread_alive=True):
        self.id = vid
        self._active = active
        self._active_effect = effect
        self._paused = paused
        self._thread = _FakeThread(thread_alive)

    @property
    def active(self):
        return self._active

    @property
    def active_effect(self):
        return self._active_effect


class _FakeThread:
    def __init__(self, alive):
        self._alive = alive

    def is_alive(self):
        return self._alive


class FakeEvents:
    """The two listeners `FrameFreshness.attach` registers, driven by hand —
    `fire` takes the same event objects fx's own render loop fires."""

    def __init__(self):
        self.listeners: dict[str, list] = {}

    def add_listener(self, callback, event_type):
        self.listeners.setdefault(event_type, []).append(callback)
        return lambda: self.listeners[event_type].remove(callback)

    def fire(self, event):
        for callback in list(self.listeners.get(event.event_type, [])):
            callback(event)


class FakeRegistry(dict):
    """The vendored registries answer `.values()`, `.get()` and iteration;
    `restore_failures` is read off the virtuals registry by
    `activation_gaps()`."""
    restore_failures: dict = {}


def _stack(virtuals, marks=None, expected=None, clock=None):
    """A LiveLights wired to a fake host, with its own injected clock so
    ages are exact instead of racing the wall."""
    stack = LiveLights()
    stack.host = type("FakeHost", (), {
        "virtuals": FakeRegistry({v.id: v for v in virtuals}),
        "devices": FakeRegistry(),
    })()
    if clock is not None:
        stack.freshness._clock = clock
    stack.freshness.marks = dict(marks or {})
    stack.expected_active_ids = set(
        expected if expected is not None else [v.id for v in virtuals])
    return stack


class Clock:
    """One fake clock for BOTH the freshness stamps and the watchdog's own
    `time.monotonic()`, so a test can drive a continuous stale run without
    sleeping through it."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def monotonic(self):
        return self.now


def _drive_watchdog(monkeypatch, stack, clock, owner=lo.SPECTRA, *,
                    tmp_path=None):
    """Point the watchdog at this fake stack and this fake clock, and hand
    back the list every sd_notify lands in."""
    from spectra.services import live_host

    if tmp_path is not None:
        monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
        lo._save(lo.OwnershipRecord(owner=owner))
    monkeypatch.setattr(live_host, "live", stack)
    monkeypatch.setattr(frame_watchdog.time, "monotonic", clock.monotonic,
                        raising=True)
    frame_watchdog.reset_state()
    pings: list[str] = []
    monkeypatch.setattr(frame_watchdog, "sd_notify",
                        lambda state: pings.append(state) or True)
    return pings


def _run_out_the_stale_run(clock, stack=None, keep_fresh=(), samples=None):
    """Sample the predicate across a CONTINUOUS stale run long enough to
    trip, advancing the fake clock by one SAMPLE_S each time. `keep_fresh`
    names the virtuals a healthy render loop would keep re-stamping while
    the sick one does not — without that a fixture's healthy virtual simply
    ages out too and every virtual reads stale."""
    if samples is None:
        samples = int(frame_watchdog.STALE_RUN_S
                      / frame_watchdog.SAMPLE_S) + 1
    for _ in range(samples):
        for vid in keep_fresh:
            stack.freshness.marks[vid] = clock.now
        frame_watchdog._tick()
        clock.now += frame_watchdog.SAMPLE_S


# ── 0. THE SOURCE: a re-activated virtual carried its OLD, stale mark ─────

def test_a_reactivated_virtual_does_not_carry_its_old_stale_mark():
    """THE FAULT THE HOUSE'S OWN RECORD POINTS AT (HOUS-372-14, Home
    Assistant's log of the three trips): trip 1 came six seconds after the
    porch rail, both kitchen sconces and the crystal went unavailable and
    back; trip 3 nine seconds after Bedtime switched the sconce dimmer off;
    trip 2 had no visible trigger at all, which SPECTRA's own scene and
    colour writes explain — all three are the churn that DEACTIVATES and
    RE-ACTIVATES virtuals.

    Nothing per-virtual ever cleared a freshness mark, so a virtual that
    went down and came back carried a mark from its PREVIOUS activation.
    `fresh()` read that as "stamped and then stopped" — fatally stale, no
    grace, no name — for the whole window between `Virtual.activate()`
    setting `_active` True and the first new frame. That window is not
    short: `activate()` marks the virtual active before
    `activate_segments()` has brought a single device's driver up, and the
    render thread starts after that.

    Now fx's own VIRTUAL_PAUSE event drops the mark, so the virtual is
    "never stamped SINCE IT CAME UP" — the one case the bounded grace
    exists for."""
    from fx.events import VirtualPauseEvent, VirtualUpdateEvent
    from spectra.services.live_host import FrameFreshness

    clock = Clock()
    freshness = FrameFreshness(clock)
    events = FakeEvents()
    freshness.attach(type("FakeHost", (), {"events": events})())

    events.fire(VirtualUpdateEvent("porch-rail", None))
    assert freshness.marks["porch-rail"] == clock.now

    # it drops off the network: fx deactivates it
    clock.now += 1.0
    events.fire(VirtualPauseEvent("porch-rail", True))
    assert "porch-rail" not in freshness.marks, (
        "a mark from a previous activation is not evidence about the next")
    assert "porch-rail" not in freshness.activations

    # it comes back 3 s later — longer than STALE_AFTER_S — and fx
    # re-activates it before its render thread has drawn anything
    clock.now += 3.0
    events.fire(VirtualPauseEvent("porch-rail", False))
    assert freshness.activations["porch-rail"] == clock.now
    assert "porch-rail" not in freshness.marks
    assert freshness.ages() == {}


def test_a_virtual_up_but_not_drawing_yet_costs_no_ping(tmp_path, monkeypatch):
    """The same fault end to end, through the predicate the dead-man reads:
    a virtual that fx has just re-activated and that has not drawn yet is
    INSIDE the start-up grace, so no ping is withheld and the house is not
    restarted. Before this branch it was instantly, fatally stale."""
    from fx.events import VirtualPauseEvent

    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper"), FakeVirtual("porch-rail")],
                   marks={"crystal-mapper": clock.now - 0.1,
                          "porch-rail": clock.now - 3.0},
                   clock=clock)
    events = FakeEvents()
    stack.freshness.attach(type("FakeHost", (), {"events": events})())

    assert stack.fresh() is False, "the stale OLD mark is fatal, as before"
    events.fire(VirtualPauseEvent("porch-rail", False))     # fx re-activates
    assert stack.fresh() is True, (
        "a virtual that came up a moment ago and has not drawn yet must not "
        "withhold a ping")
    warming = stack.render_warming()
    assert [w["virtual_id"] for w in warming] == ["porch-rail"]

    # and it is still BOUNDED: one that never draws at all still trips.
    clock.now += stack.NEVER_STAMPED_GRACE_S + 1.0
    stack.freshness.marks["crystal-mapper"] = clock.now - 0.1
    assert stack.fresh() is False


def test_the_grace_runs_from_the_activation_not_from_each_sample():
    """The window must not be re-armed by sampling: it runs from the moment
    fx reported the activation, so a virtual that never draws trips a FIXED
    time after it came up however often the predicate is read."""
    from fx.events import VirtualPauseEvent

    clock = Clock()
    stack = _stack([FakeVirtual("porch-rail")], marks={}, clock=clock)
    events = FakeEvents()
    stack.freshness.attach(type("FakeHost", (), {"events": events})())
    events.fire(VirtualPauseEvent("porch-rail", False))
    activated_at = clock.now

    clock.now = activated_at + stack.NEVER_STAMPED_GRACE_S - 1.0
    assert stack.fresh() is True
    for _ in range(5):                       # sampling must not re-arm it
        clock.now += 0.1
        stack.fresh()
    clock.now = activated_at + stack.NEVER_STAMPED_GRACE_S + 0.1
    assert stack.fresh() is False
    entry = stack.render_stall()["stale"][0]
    assert entry["never_stamped"] is True
    assert entry["unstamped_for_s"] >= stack.NEVER_STAMPED_GRACE_S

    # AND a FRESH activation re-arms it: the window must be read off the
    # latest activation, never pinned to a previous one.
    clock.now += 60.0
    events.fire(VirtualPauseEvent("porch-rail", False))
    assert stack.fresh() is True
    clock.now += stack.NEVER_STAMPED_GRACE_S + 0.1
    assert stack.fresh() is False


# ── 1. the trip log and the durable record NAME what they saw ─────────────

def test_the_stall_report_names_every_stale_virtual_its_age_and_the_count():
    clock = Clock()
    stack = _stack(
        [FakeVirtual("crystal-mapper"), FakeVirtual("tv-mapper"),
         FakeVirtual("hues")],
        marks={"crystal-mapper": clock.now - 0.1,
               "tv-mapper": clock.now - 9.0},
        clock=clock)

    # grace_s=0 so BOTH shapes are named here; the grace window itself has
    # its own test below.
    stall = stack.render_stall(grace_s=0.0)
    assert stall is not None, "a 9 s old stamp is a stall"
    assert stall["active_count"] == 3
    named = {s["virtual_id"]: s for s in stall["stale"]}
    assert set(named) == {"tv-mapper", "hues"}
    assert named["tv-mapper"]["age_s"] == pytest.approx(9.0, abs=0.01)
    assert named["tv-mapper"]["never_stamped"] is False
    # the one that never stamped at all is named, not scored `inf`
    assert named["hues"]["age_s"] is None
    assert named["hues"]["never_stamped"] is True
    text = stack.describe_stall(stall)
    for token in ("tv-mapper", "hues", "3 active virtual(s)", "2 stale"):
        assert token in text, text
    assert "crystal-mapper" not in text, "only the STALE ones are named"


def test_the_critical_line_names_the_virtuals_and_the_trip_is_recorded(
        tmp_path, monkeypatch, caplog):
    """Item 1: the CRITICAL line names the stale ids, their ages and the
    active count, and the SAME detail lands in fire_history's durable
    "watchdog" bucket (`spectra/app.py`'s param-orphan precedent) so it
    survives the kill. The 2026-12-25 trip log carried `evaluate()`'s
    generic sentence and nothing else, which is why diagnosing it needed an
    827 MB core dump."""
    import logging

    from spectra.services import fire_history

    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper"), FakeVirtual("tv-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1,
                          "tv-mapper": clock.now - 44.0},
                   clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)

    with caplog.at_level(logging.CRITICAL):
        _run_out_the_stale_run(clock, stack, keep_fresh=["crystal-mapper"])

    critical = [r.getMessage() for r in caplog.records
                if r.levelno >= logging.CRITICAL]
    assert critical, "the dead-man must still SHOUT when it trips"
    line = critical[0]
    assert "tv-mapper" in line, line
    assert "2 active virtual(s)" in line, line
    assert "1 stale" in line, line
    assert "last flush" in line, line
    assert "crystal-mapper" not in line, "only the STALE ones are named"
    assert frame_watchdog.tripped() is True
    pings.clear()
    frame_watchdog._tick()
    assert pings == [], "a tripped dead-man sends nothing"

    log = fire_history.load_show_log()
    trips = [e for e in log if e.get("bucket") == "watchdog"
             and e.get("key") == frame_watchdog.FIRE_HISTORY_KEY]
    assert trips, f"the trip must survive the kill, got {log}"
    detail = trips[-1]["detail"]
    assert detail["active_count"] == 2
    assert [row["virtual_id"] for row in detail["stale"]] == ["tv-mapper"]
    assert detail["stale"][0]["age_s"] >= 44.0
    assert detail["stale"][0]["never_stamped"] is False
    assert detail["stale"][0]["reason"]
    assert detail["stale_run_required_s"] == frame_watchdog.STALE_RUN_S
    assert detail["stale_run_s"] >= frame_watchdog.STALE_RUN_S


def test_a_named_reason_is_carried_for_every_stall_shape():
    """The reason is read off the live virtual, so the next recurrence says
    WHICH of §5.1's shapes it was instead of needing a core dump."""
    clock = Clock()
    cases = {
        "no-effect": FakeVirtual("no-effect", effect=None),
        "dead-effect": FakeVirtual("dead-effect",
                                   effect=FakeEffect(is_active=False)),
        "paused": FakeVirtual("paused", effect=FakeEffect(), paused=True),
        "thread-gone": FakeVirtual("thread-gone", effect=FakeEffect(),
                                   thread_alive=False),
        "stopped": FakeVirtual("stopped", effect=FakeEffect()),
    }
    stack = _stack(list(cases.values()),
                   marks={vid: clock.now - 30.0 for vid in cases},
                   clock=clock)
    reasons = {s["virtual_id"]: s["reason"]
               for s in stack.render_stall()["stale"]}
    assert "no effect" in reasons["no-effect"]
    assert "DEACTIVATED effect" in reasons["dead-effect"]
    assert "PAUSED" in reasons["paused"]
    assert "render thread is GONE" in reasons["thread-gone"]
    assert reasons["stopped"]


# ── 2. the dead-man must never be STRICTER than the liveness endpoint ─────

def _liveness_body(stack, tmp_path, monkeypatch, owner=lo.SPECTRA):
    from fastapi.testclient import TestClient

    from spectra.app import create_app
    from spectra.services import live_host
    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    lo._save(lo.OwnershipRecord(owner=owner))
    monkeypatch.setattr(live_host, "live", stack)
    client = TestClient(create_app())
    return client.get("/api/liveness")


def test_liveness_never_reports_healthy_over_a_dead_man_fatal_state(
        tmp_path, monkeypatch):
    """Item 2, the one direction that matters: a state the dead-man would
    kill the process over can NEVER answer 200/healthy."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper"), FakeVirtual("tv-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1,
                          "tv-mapper": clock.now - 44.0},
                   clock=clock)
    assert stack.fresh() is False

    response = _liveness_body(stack, tmp_path, monkeypatch)
    body = response.json()
    assert body["healthy"] is False and response.status_code == 503
    # and it SHOWS the dead-man's own view, named — the endpoint was the one
    # surface that could have diagnosed this live and said nothing.
    stall = body["render_stall"]
    assert stall is not None
    assert [s["virtual_id"] for s in stall["stale"]] == ["tv-mapper"]
    assert body["never_stamped_grace_s"] == stack.NEVER_STAMPED_GRACE_S


def test_a_healthy_plane_carries_a_null_stall(tmp_path, monkeypatch):
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1}, clock=clock)
    body = _liveness_body(stack, tmp_path, monkeypatch).json()
    assert body["render_stall"] is None
    assert body["healthy"] is True


def test_liveness_reads_its_gaps_from_the_same_stack_as_the_rest_of_the_answer(
        tmp_path, monkeypatch):
    """Intent: review of pull request 621, N1 (liveness reads the live stack
    through two references). Only the stack itself is replaced here."""
    from fastapi.testclient import TestClient

    from spectra.app import create_app
    from spectra.services import live_host

    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1},
                   expected={"crystal-mapper", "porch-rail"}, clock=clock)
    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    monkeypatch.setattr(live_host, "live", stack)

    response = TestClient(create_app()).get("/api/liveness")
    body = response.json()

    assert "porch-rail" in body["activation_gaps"]
    assert body["healthy"] is False and response.status_code == 503


def test_the_two_virtual_sets_and_their_deliberate_difference_are_pinned():
    """`fresh()` reads `active_virtual_ids()` (what claims to be driving
    lights NOW); `activation_gaps()` reads `expected_active_ids` (what the
    config wanted at activation time). The difference is DELIBERATE and
    one-directional: a config-declared virtual that never came up is a gap
    the endpoint reports and the dead-man ignores (a restart does not
    reliably fix a light that would not rise, and restart-looping the
    service over one is worse than the gap) — but nothing the DEAD-MAN
    treats as fatal may be missing from the endpoint's own unhealthy
    answer. That is what `liveness_stall_virtual_ids()` guarantees."""
    clock = Clock()
    # declared active, never came up: a gap, NOT a dead-man trip
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1},
                   expected={"crystal-mapper", "porch-rail"}, clock=clock)
    assert "porch-rail" in stack.activation_gaps()
    assert stack.fresh() is True
    assert stack.render_stall() is None

    # active but NOT config-declared, and stale: a dead-man trip, and the
    # endpoint must see it too
    stack = _stack([FakeVirtual("crystal-mapper"), FakeVirtual("porch-rail")],
                   marks={"crystal-mapper": clock.now - 0.1,
                          "porch-rail": clock.now - 44.0},
                   expected={"crystal-mapper"}, clock=clock)
    assert stack.fresh() is False
    assert "porch-rail" not in stack.activation_gaps()
    assert "porch-rail" in stack.liveness_stall_virtual_ids()


# ── 3. "never stamped" gets a bounded grace; "stopped" keeps 2 s ──────────

def test_a_never_stamped_virtual_gets_a_bounded_grace_not_infinity():
    """Item 3. `Virtual.activate()` sets `_active` True before its render
    thread exists, so a just-activated virtual is legitimately unstamped
    for a moment. It gets a BOUNDED window and a loud named log — never
    `float('inf')`, and never forever."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper"), FakeVirtual("porch-rail")],
                   marks={"crystal-mapper": clock.now - 0.1}, clock=clock)

    assert stack.fresh() is True, "within grace: no ping is withheld"
    warming = stack.render_warming()
    assert [w["virtual_id"] for w in warming] == ["porch-rail"]

    clock.now += stack.NEVER_STAMPED_GRACE_S + 1.0
    stack.freshness.marks["crystal-mapper"] = clock.now - 0.1
    assert stack.fresh() is False, "past grace it is fatal, as before"
    named = {s["virtual_id"]: s for s in stack.render_stall()["stale"]}
    assert named["porch-rail"]["never_stamped"] is True
    assert named["porch-rail"]["unstamped_for_s"] >= (
        stack.NEVER_STAMPED_GRACE_S)


def test_the_grace_is_bounded_well_inside_two_watchdog_ticks():
    """It must not become a way to hide a real death: a plane that never
    stamps at all still trips, and does so inside the window the unit's
    own WatchdogSec allows."""
    assert 0 < LiveLights.NEVER_STAMPED_GRACE_S <= frame_watchdog.TICK_S


def test_a_stamped_then_stopped_virtual_keeps_todays_limit():
    """Item 3's other half, explicitly: the grace is ONLY for a virtual
    that has never stamped. One that stamped and stopped is fatal at
    STALE_AFTER_S exactly as before — no softening."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 2.5}, clock=clock)
    assert stack.fresh() is False
    stack.freshness.marks["crystal-mapper"] = clock.now - 1.5
    assert stack.fresh() is True


def test_wait_fresh_still_demands_a_real_stamp():
    """The ACTIVATION gate must not inherit the grace: a handover commits
    only on a virtual that actually flushed a frame."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")], marks={}, clock=clock)
    assert asyncio.run(stack.wait_fresh(timeout_s=0.1)) is False


# ── 4. the source: an ACTIVE virtual with no rendering effect ─────────────
#
# Run in a FRESH INTERPRETER (subprocess), per tests/test_cold_load_effect_
# restore.py's precedent: a real FxHost's effects spawn non-daemon threads a
# pytest process never joins, so the proof exits with `os._exit`.

_SOURCE_PROBE = r'''
import asyncio, json, os, sys
sys.path.insert(0, os.getcwd())
from fx import headless
from fx.events import Event
from fx.host import FxHost
from spectra.services.live_host import LiveLights

config_dir = %(config_dir)r

async def main():
    headless.silence_audio()
    host = FxHost(config_dir)
    await host.start()
    virtual = host.virtuals.get("dummy")
    out = {"start_active": bool(virtual.active),
           "start_effect": getattr(virtual.active_effect, "type", None)}

    stamps = []
    host.events.add_listener(lambda e: stamps.append(e.virtual_id),
                             Event.VIRTUAL_UPDATE)
    await asyncio.sleep(0.4)
    out["healthy_loop_stamps"] = bool(stamps)

    # (a) THE FIX: an effect type that is not registered makes
    # Registry.create() answer None (warning only), and the facade and
    # night_held_dark hand that straight to set_effect.
    out["create_returns_none"] = host.effects.create(
        ledfx=host, type="no-such-effect-type") is None
    before = virtual.active_effect
    virtual.set_effect(None)
    out["after_none_active"] = bool(virtual.active)
    out["after_none_same_effect"] = virtual.active_effect is before
    out["after_none_effect"] = getattr(virtual.active_effect, "type", None)
    stamps.clear()
    await asyncio.sleep(0.4)
    out["stamps_after_set_effect_none"] = bool(stamps)

    # (b) THE INVARIANT behind it: strand the virtual by hand, the way the
    # old set_effect(None) did, and prove the render loop really does go
    # silent — and that the diagnosis NAMES the state.
    with virtual.lock:
        virtual._active_effect = None
    stamps.clear()
    await asyncio.sleep(0.4)
    out["stranded_silent"] = not stamps
    out["stranded_active"] = bool(virtual.active)
    out["stranded_reason"] = LiveLights.virtual_stall_reason(virtual)

    await host.shutdown()
    return out

try:
    out = asyncio.run(main())
except BaseException as exc:                 # noqa: BLE001
    import traceback
    out = {"error": f"{type(exc).__name__}: {exc}",
           "traceback": traceback.format_exc()}
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
# `os._exit` per AGENTS.md: a real FxHost's effects spawn non-daemon
# threads a harness never joins, so a plain exit — INCLUDING an
# exception reaching the top — would hang here instead of reporting.
os._exit(0)
'''


def _source_probe(tmp_path):
    import json
    import subprocess

    config_dir = tmp_path / "fx"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({
        "configuration_version": "2.3.6",
        "devices": [{"id": "dummy", "type": "dummy",
                     "config": {"name": "dummy", "pixel_count": 32}}],
        "virtuals": [{
            "id": "dummy", "is_device": "dummy", "auto_generated": False,
            "config": {"name": "dummy", "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.4},
            "segments": [["dummy", 0, 31, False, 0]],
            "active": True,
            "effect": {"type": "singleColor", "config": {"color": "#102030"}},
            "effects": {"singleColor": {"type": "singleColor",
                                        "config": {"color": "#102030"}}},
            "last_effect": "singleColor",
        }],
        "audio": {}, "scenes": {}, "user_presets": {},
    }))
    script = _SOURCE_PROBE % {"config_dir": str(config_dir)}
    repo = Path(__file__).resolve().parent.parent
    proc = subprocess.run([sys.executable, "-c", script], cwd=repo,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    result = json.loads(line[len("RESULT "):])
    assert "error" not in result, result.get("traceback", result)
    return result


@pytest.fixture(scope="module")
def source_probe(tmp_path_factory):
    return _source_probe(tmp_path_factory.mktemp("deadman-source"))


def test_set_effect_none_never_strands_an_active_virtual(source_probe):
    """THE SOURCE FIX. `Registry.create()` answers None (a warning, no
    raise) for an effect type that is not registered, and `fx/facade.py`
    and `night_held_dark` hand that straight to `set_effect`. Before the
    fix that cleared the active effect and returned — leaving the virtual
    `.active` with nothing to render, no `VirtualUpdateEvent` ever again,
    and a process the dead-man kills a minute later. Now it changes
    NOTHING: the virtual keeps driving what it was driving."""
    assert source_probe["start_active"] is True
    assert source_probe["healthy_loop_stamps"] is True
    assert source_probe["create_returns_none"] is True
    assert source_probe["after_none_active"] is True
    assert source_probe["after_none_same_effect"] is True, (
        "set_effect(None) must not take the effect off a live virtual")
    assert source_probe["after_none_effect"] == "singleColor"
    assert source_probe["stamps_after_set_effect_none"] is True, (
        "the virtual must keep flushing frames after the refused write")


def test_an_active_virtual_with_no_effect_is_silent_and_named(source_probe):
    """The invariant behind the fix, stated as the report does: a virtual
    that is `.active` with no rendering effect either should not be active
    or should emit a frame. The render loop really does go silent in that
    state (so the fix above is load-bearing, not cosmetic), and the
    diagnosis NAMES it instead of leaving an anonymous `inf`."""
    assert source_probe["stranded_active"] is True
    assert source_probe["stranded_silent"] is True, (
        "an active virtual with no effect renders nothing and stamps nothing")
    assert "no effect" in source_probe["stranded_reason"], source_probe


# ── 5. hysteresis: one blip must not withhold a ping ──────────────────────

def test_a_single_stale_sample_does_not_withhold_a_ping(tmp_path, monkeypatch):
    """Item 5. The whole 2026-12-25 kill rests on two INSTANTANEOUS samples
    30 s apart; the plane was fresh in between (the liveness poll at
    21:47:51 answered 200, nineteen seconds into the fatal window). One blip
    must cost nothing."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 44.0}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)

    frame_watchdog._tick()                      # the blip
    assert frame_watchdog.tripped() is False
    assert pings == ["WATCHDOG=1"], "a blip must not stop the pings"

    clock.now += frame_watchdog.SAMPLE_S
    stack.freshness.marks["crystal-mapper"] = clock.now - 0.1
    frame_watchdog._tick()                      # fresh again: run resets
    assert frame_watchdog.tripped() is False

    # and a SECOND blip, a long way later, must not inherit the first one
    clock.now += frame_watchdog.TICK_S * 2
    stack.freshness.marks["crystal-mapper"] = clock.now - 44.0
    frame_watchdog._tick()
    assert frame_watchdog.tripped() is False
    assert pings[-1] == "WATCHDOG=1"


def test_a_continuous_stale_run_still_withholds_the_pings(
        tmp_path, monkeypatch):
    """And the dead-man must still DIE on a real stall — the hysteresis is a
    run requirement, not a longer leash. `WatchdogSec` and `STALE_AFTER_S`
    are untouched (the report's "explicitly not recommended")."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 44.0}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)

    _run_out_the_stale_run(clock, stack)
    assert frame_watchdog.tripped() is True
    pings.clear()
    frame_watchdog._tick()
    assert pings == [], "cessation IS the actuation signal"

    # and it recovers, loudly, the moment the plane comes back
    clock.now += frame_watchdog.TICK_S
    stack.freshness.marks["crystal-mapper"] = clock.now - 0.1
    frame_watchdog._tick()
    assert frame_watchdog.tripped() is False
    assert pings == ["WATCHDOG=1"]

    # the whole run fits inside what the unit's own WatchdogSec allows, so a
    # real death is still detected without touching the unit file
    assert frame_watchdog.STALE_RUN_S < frame_watchdog.TICK_S


def test_the_unit_budget_is_untouched():
    """No unit-file change and no softened limit: the ping cadence and the
    staleness limit are exactly what they were."""
    from spectra.services.live_host import STALE_AFTER_S
    assert frame_watchdog.TICK_S == 30.0
    assert STALE_AFTER_S == 2.0
    unit = (Path(__file__).resolve().parent.parent
            / "deploy" / "spectra.service").read_text()
    assert "WatchdogSec=90" in unit, (
        "raising WatchdogSec is the report's one explicitly-not-recommended "
        "fix; this branch must not touch the unit file")


def test_an_ownership_fault_is_never_softened_by_the_hysteresis(
        tmp_path, monkeypatch):
    """A live stack while the record says `released` is a rogue writer, not
    a blip: it must stop the pings on the FIRST sample, exactly as before.
    The run requirement is for render staleness alone."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, owner=lo.RELEASED,
                            tmp_path=tmp_path)
    frame_watchdog._tick()
    assert pings == []
    assert frame_watchdog.tripped() is True


# ── 6. the three checks the house asked for (HOUS-372-14) ─────────────────

def test_a_render_thread_that_really_stopped_still_trips_the_dead_man(
        tmp_path, monkeypatch):
    """House's first check. The hysteresis must not be a longer leash: a
    plane that has genuinely stopped still withholds the pings and still
    ends in a restart."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper", effect=FakeEffect(),
                                thread_alive=False)],
                   marks={"crystal-mapper": clock.now - 5.0}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)

    _run_out_the_stale_run(clock, stack)
    assert frame_watchdog.tripped() is True
    pings.clear()
    for _ in range(5):
        clock.now += frame_watchdog.TICK_S
        frame_watchdog._tick()
    assert pings == [], (
        "the pings must stay withheld for as long as the plane is dead — "
        "that cessation is what makes systemd restart the service")
    stall = stack.render_stall()
    assert "render thread is GONE" in stall["stale"][0]["reason"]


def test_a_real_stall_is_caught_SOONER_than_before_not_later():
    """House's first check, the "how much later than today" half — the
    answer is NOT later, it is sooner.

      before: ONE sample every TICK_S (30 s). A stall beginning just after
              a sample went unseen for up to TICK_S before the first ping
              was withheld.
      now:    a sample every SAMPLE_S (1 s), pings withheld after a
              continuous STALE_RUN_S (6 s) — at most SAMPLE_S + STALE_RUN_S
              from the moment the plane goes stale.

    So the worst-case detection latency falls from 30 s to 7 s, and
    WatchdogSec (90 s) is untouched: the kill still lands within one
    WatchdogSec of the last ping. What the change removes is only the
    ability of a BLIP to cost a ping."""
    worst_case_now = frame_watchdog.SAMPLE_S + frame_watchdog.STALE_RUN_S
    assert worst_case_now < frame_watchdog.TICK_S, (
        "the run requirement must not push real detection past what a "
        "single 30 s sample already cost")
    assert worst_case_now <= 7.0


def _watchdog_sec() -> float:
    """`WatchdogSec` straight out of the unit file `test_the_unit_budget_is_
    untouched` already pins — read, never a literal, so this test and that
    one can never disagree about what systemd was actually told."""
    unit = (Path(__file__).resolve().parent.parent
            / "deploy" / "spectra.service").read_text()
    for line in unit.splitlines():
        if line.strip().startswith("WatchdogSec="):
            return float(line.strip().split("=", 1)[1])
    raise AssertionError("deploy/spectra.service has no WatchdogSec=")


def _last_ping_before_a_permanent_stall(
        monkeypatch, tmp_path, stall_start: float,
        horizon_s: float) -> float | None:
    """DRIVE `_tick()` for real, once per `SAMPLE_S` across `horizon_s` of
    simulated time, re-stamping the one virtual's freshness mark every
    sample up to and including `stall_start` and never again — the render
    thread's last good frame. Returns the simulated-clock instant of the
    LAST `WATCHDOG=1` ping `_tick()` actually emits before the plane stops
    pinging for good, or None if it never pings at all."""
    clock = Clock(now=0.0)
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": 0.0}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)

    last_ping_at = None
    seen = 0
    samples = int(horizon_s / frame_watchdog.SAMPLE_S) + 1
    for _ in range(samples):
        if clock.now <= stall_start:
            stack.freshness.marks["crystal-mapper"] = clock.now
        frame_watchdog._tick()
        if len(pings) > seen:
            seen = len(pings)
            last_ping_at = clock.now
        clock.now += frame_watchdog.SAMPLE_S
    return last_ping_at


def test_the_restart_window_a_real_stall_now_falls_in(tmp_path, monkeypatch):
    """HOUS-372-15's reading of this branch, which "sooner" alone does not
    say: the ALARM comes sooner and the RESTART lands LATER. Proved by
    DRIVING the real `_tick()` over a real continuous stall — never by
    reimplementing its withholding logic as a formula, which could share
    the very off-by-one it claims to catch.

    For every candidate stall start across one full TICK_S, a fixed clock
    drives `_tick()` every SAMPLE_S with the virtual's freshness mark
    stamped up to the stall and never after, and the LAST `WATCHDOG=1`
    `_tick()` actually emits — not a derived instant — is what the restart
    (that ping plus the unit's own `WatchdogSec`) is counted from.
    `STALE_RUN_S` monkeypatched to 0 stands in for "before": a single stale
    sample withholds the ping at once, exactly as it did before this
    branch, driven through the same real `_tick()` rather than a second
    formula."""
    tick = frame_watchdog.TICK_S
    run = frame_watchdog.STALE_RUN_S
    watchdog_sec = _watchdog_sec()
    horizon_s = 2 * tick + run + frame_watchdog.SAMPLE_S
    starts = [i * frame_watchdog.SAMPLE_S
             for i in range(int(tick / frame_watchdog.SAMPLE_S))]

    now_windows = []
    for start in starts:
        last_ping = _last_ping_before_a_permanent_stall(
            monkeypatch, tmp_path, start, horizon_s)
        assert last_ping is not None, (
            f"a stall starting at {start}s never pinged even once")
        now_windows.append(last_ping + watchdog_sec - start)

    monkeypatch.setattr(frame_watchdog, "STALE_RUN_S", 0.0)
    before_windows = []
    for start in starts:
        last_ping = _last_ping_before_a_permanent_stall(
            monkeypatch, tmp_path, start, horizon_s)
        assert last_ping is not None, (
            f"a stall starting at {start}s never pinged even once "
            f"(STALE_RUN_S=0)")
        before_windows.append(last_ping + watchdog_sec - start)

    assert (round(min(before_windows)), round(max(before_windows))) == (63, 92)
    assert (round(min(now_windows)), round(max(now_windows))) == (69, 98)
    assert min(now_windows) > min(before_windows), (
        "the point of the run requirement: the SHORTEST stall that can end "
        "the process gets longer, so a two-second blip stops being one "
        "coin-flip from restarting his house")
    assert max(now_windows) - max(before_windows) <= run, (
        "and the cost is bounded by the run itself — a real stall is never "
        "more than STALE_RUN_S later than it used to be")


def test_the_stall_sentence_says_since_the_virtual_came_up():
    """HOUS-372-15's wording slip. `FrameFreshness` now DROPS a mark on
    VIRTUAL_PAUSE, so "never stamped" means since this virtual's own
    re-activation — on a stack that has been up for hours, saying "since the
    stack came up" sends the next reader looking at the wrong event."""
    clock = Clock()
    stack = _stack([FakeVirtual("tv-mapper", effect=FakeEffect())],
                   marks={}, clock=clock)
    stack.freshness.activations["tv-mapper"] = clock.now - 30.0
    sentence = LiveLights.describe_stall(stack.render_stall())
    assert "never stamped since the virtual came up" in sentence
    assert "since the stack came up" not in sentence


def test_an_active_never_drawing_virtual_is_named_before_it_counts(
        tmp_path, monkeypatch, caplog):
    """House's second check, answered exactly as the captain's item 3
    specifies — and the one place this branch does NOT do what House
    expected, stated openly:

      * a virtual that is active and has not drawn is NAMED at WARNING and
        withholds NOTHING for the whole grace window (House's "named in the
        log and does not end in a restart" — for the window);
      * past the window it DOES count, because the captain's item 3 asks
        for "a bounded grace window and a loud named log", and a virtual
        that is active and permanently drawing nothing means part of the
        room is genuinely dark — which a restart does fix, unlike a
        switched-off fixture (contrast `dark_fixture_watch`, which is
        deliberately never part of `healthy`).
    """
    import logging
    from fx.events import VirtualPauseEvent

    clock = Clock()
    stack = _stack([FakeVirtual("porch-rail", effect=None)], marks={},
                   clock=clock)
    events = FakeEvents()
    stack.freshness.attach(type("FakeHost", (), {"events": events})())
    pings = _drive_watchdog(monkeypatch, stack, clock, tmp_path=tmp_path)
    events.fire(VirtualPauseEvent("porch-rail", False))

    with caplog.at_level(logging.WARNING):
        frame_watchdog._tick()
    assert frame_watchdog.tripped() is False
    assert pings == ["WATCHDOG=1"], "no ping is withheld inside the window"
    warming = stack.render_warming()
    assert [w["virtual_id"] for w in warming] == ["porch-rail"]
    assert "no effect instance" in warming[0]["reason"]

    clock.now += stack.NEVER_STAMPED_GRACE_S + 1.0
    with caplog.at_level(logging.WARNING):
        frame_watchdog._tick()
    named = [r.getMessage() for r in caplog.records
             if "porch-rail" in r.getMessage()]
    assert named, "it must be NAMED the moment it starts counting"
    assert any("no effect instance" in line for line in named), named


def test_liveness_and_the_dead_man_answer_the_same_room_the_same_way(
        tmp_path, monkeypatch):
    """House's third check. `healthy`'s freshness term IS
    `live.render_stall() is None`, which IS `live.fresh()` — one predicate,
    one answer. The endpoint's only extra condition is `activation_gaps`,
    which can make it stricter and never laxer."""
    rows = []
    for name, marks, expected in (
            ("all fresh", {"crystal-mapper": -0.1, "tv-mapper": -0.1},
             {"crystal-mapper", "tv-mapper"}),
            ("one stopped", {"crystal-mapper": -0.1, "tv-mapper": -44.0},
             {"crystal-mapper", "tv-mapper"}),
            ("both stopped", {"crystal-mapper": -9.0, "tv-mapper": -44.0},
             {"crystal-mapper", "tv-mapper"}),
            ("a declared virtual that never came up",
             {"crystal-mapper": -0.1, "tv-mapper": -0.1},
             {"crystal-mapper", "tv-mapper", "porch-rail"}),
    ):
        clock = Clock()
        stack = _stack(
            [FakeVirtual("crystal-mapper"), FakeVirtual("tv-mapper")],
            marks={vid: clock.now + delta for vid, delta in marks.items()},
            expected=expected, clock=clock)
        dead_man = stack.fresh()
        body = _liveness_body(stack, tmp_path, monkeypatch).json()
        rows.append((name, dead_man, body["healthy"],
                     body["render_stall"] is None))

    for name, dead_man, healthy, no_stall in rows:
        assert dead_man == no_stall, (
            f"{name}: the endpoint must publish the dead-man's own predicate")
        if not dead_man:
            assert healthy is False, (
                f"{name}: liveness may never be laxer than the dead-man")
    # and the deliberate one-way difference is real, not vacuous
    assert rows[-1][1] is True and rows[-1][2] is False, rows[-1]



# ── 7. THE TWO HOUS-372-14 SEQUENCES ──────────────────────────────────────
#
# Home Assistant's record of the four trips puts a kitchen-sconce event
# 1-6 s before three of them: trip 1 (both sconces + the crystal went
# UNAVAILABLE at 20:25:25, trip 20:25:31), trip 3 (both sconces went
# UNPOWERED at 21:46:56, trip 21:47:02) and trip 4 (sconces unpowered
# 23:18:19, trip 23:18:20, in a process that started at 21:48 and never ran
# the 2026-12-25 rehearsal). Trip 2 has no such event at all.
#
# So: does either sconce event reach the deactivate/re-activate path this
# branch fixes? These run the REAL seams on a real headless FxHost over the
# live `tv-mapper` shape — ONE external virtual spanning the TV backlight
# and both sconces — because that is the virtual a sconce event can touch.
# Fresh interpreter, same reason as section 4.
#
#   (a) MAINS OFF is `house_fixtures._push_withheld` ->
#       `device_output.set_withheld` plus `house_energy`'s parking, and
#       NOTHING else: `_transition(TARGET_UNPOWERED)` writes to no device
#       ("the withheld set, pushed this pass, IS the act") and no code path
#       off it touches a virtual's `.active`.
#   (b) UNAVAILABLE is the device driver going inactive — what
#       `activation_report._retry_init`'s `device.activate()` reverses.
#
# Neither is the fix's path, and these two tests say so by passing on
# master unchanged. They are a DISPROOF, deliberately kept: they are the
# evidence behind this branch's honest claim that the source is not fully
# found, and they fail the moment either seam starts deactivating a
# virtual. (c) is the eviction that IS the path, and is red on master.

_SEQUENCE_PROBE = r'''
import asyncio, json, os, sys, time
sys.path.insert(0, os.getcwd())
from fx import device_output, device_rate, headless
from fx.events import Event
from fx.host import FxHost
from spectra.services.live_host import LiveLights

config_dir = %(config_dir)r
STALE_AFTER_S = 2.0


async def watch(stack, seconds):
    """Worst age across every ACTIVE virtual, and whether the dead-man's
    own predicate ever read false, over `seconds` of real rendering."""
    worst, stale = 0.0, 0
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        ages = stack.freshness.ages()
        for vid in stack.active_virtual_ids():
            worst = max(worst, ages.get(vid, 9e9))
        if not stack.fresh():
            stale += 1
        await asyncio.sleep(0.05)
    return {"worst_age_s": round(worst, 3), "stale_samples": stale,
            "fresh": stack.fresh(),
            "active": sorted(stack.active_virtual_ids())}


async def main():
    headless.silence_audio()
    device_output.clear_withheld()
    device_rate.clear()
    host = FxHost(config_dir)
    await host.start()
    stack = LiveLights()
    stack.host = host
    stack.freshness.attach(host)
    stack.expected_active_ids = {"tv-mapper"}

    pauses = []
    host.events.add_listener(
        lambda e: pauses.append([e.virtual_id, bool(e.paused)]),
        Event.VIRTUAL_PAUSE)

    out = {"active_at_start": sorted(stack.active_virtual_ids())}
    await asyncio.sleep(0.5)
    out["baseline"] = await watch(stack, 1.0)

    # (a) SCONCE MAINS OFF — withheld + parked, nothing else.
    pauses.clear()
    device_rate.set_park_idle(True)
    device_output.set_withheld({"tv-backlight": "lent: hyperion",
                                "sconce-left": "mains off",
                                "sconce-right": "mains off"})
    out["mains_off"] = await watch(stack, 3.0)
    out["mains_off_pauses"] = list(pauses)
    out["mains_off_virtual_active"] = bool(host.virtuals.get("tv-mapper").active)
    device_output.clear_withheld()
    device_rate.clear()
    await asyncio.sleep(0.5)

    # (b) A SCONCE GOING UNAVAILABLE — the device driver goes inactive.
    pauses.clear()
    host.devices.get("sconce-left").deactivate()
    out["unavailable"] = await watch(stack, 3.0)
    out["unavailable_pauses"] = list(pauses)
    out["unavailable_virtual_active"] = bool(
        host.virtuals.get("tv-mapper").active)
    host.devices.get("sconce-left").activate()
    await asyncio.sleep(0.3)

    # (c) THE EVICTION THAT IS THE PATH — a write that activates the
    # sconce's OWN device virtual evicts every external virtual on that
    # device (Device.add_segments_batch). A real deactivate, and the one
    # route by which a virtual on these fixtures goes down and comes back.
    pauses.clear()
    sconce_v = host.virtuals.get("sconce-left")
    sconce_v.set_effect(host.effects.create(
        ledfx=host, type="singleColor", config={"color": "#102030"}),
        activate=True)
    await asyncio.sleep(0.3)
    out["eviction_pauses"] = list(pauses)
    out["tv_mapper_active_after_eviction"] = bool(
        host.virtuals.get("tv-mapper").active)
    out["mark_kept_after_eviction"] = "tv-mapper" in stack.freshness.marks

    # Let the evicted virtual's old mark age past the limit, then bring it
    # back the way an fx write-repair does.
    await asyncio.sleep(STALE_AFTER_S + 1.0)
    ages = stack.freshness.ages()
    out["old_mark_age_s"] = round(ages.get("tv-mapper", -1.0), 3)
    host.virtuals.get("tv-mapper").active = True
    out["fresh_on_the_first_sample_back"] = stack.fresh()
    out["active_on_the_first_sample_back"] = sorted(stack.active_virtual_ids())
    await asyncio.sleep(0.5)
    out["fresh_once_it_draws"] = stack.fresh()

    await host.shutdown()
    return out

try:
    out = asyncio.run(main())
except BaseException as exc:                 # noqa: BLE001
    import traceback
    out = {"error": f"{type(exc).__name__}: {exc}",
           "traceback": traceback.format_exc()}
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def _sequence_config(config_dir):
    import json

    def device(did, px):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": px}}

    def virtual(vid, is_device, segments, active):
        eff = {"type": "singleColor", "config": {"color": "#102030"}}
        return {"id": vid, "is_device": is_device, "auto_generated": False,
                "config": {"name": vid,
                           "mapping": "span" if is_device else "copy",
                           "rows": 1, "transition_mode": "Add",
                           "transition_time": 0.4},
                "segments": segments, "active": active, "effect": eff,
                "effects": {"singleColor": eff}, "last_effect": "singleColor"}

    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({
        "configuration_version": "2.3.6",
        "devices": [device("tv-backlight", 60), device("sconce-left", 30),
                    device("sconce-right", 30)],
        "virtuals": [
            # tv-mapper's live shape: one external virtual spanning the TV
            # backlight and both kitchen sconces.
            virtual("tv-mapper", False,
                    [["tv-backlight", 0, 59, False, 0],
                     ["sconce-left", 0, 29, False, 0],
                     ["sconce-right", 0, 29, False, 0]], True),
            virtual("sconce-left", "sconce-left",
                    [["sconce-left", 0, 29, False, 0]], False),
        ],
        "audio": {}, "scenes": {}, "user_presets": {},
    }))


@pytest.fixture(scope="module")
def sequence_probe(tmp_path_factory):
    import json
    import subprocess

    config_dir = tmp_path_factory.mktemp("deadman-sequences") / "fx"
    _sequence_config(config_dir)
    script = _SEQUENCE_PROBE % {"config_dir": str(config_dir)}
    repo = Path(__file__).resolve().parent.parent
    proc = subprocess.run([sys.executable, "-c", script], cwd=repo,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    result = json.loads(line[len("RESULT "):])
    assert "error" not in result, result.get("traceback", result)
    return result


def test_the_sequences_run_against_the_live_tv_mapper_shape(sequence_probe):
    """Guard on the probe itself: one external virtual spanning the TV
    backlight and both sconces, rendering, fresh, before anything moves."""
    assert sequence_probe["active_at_start"] == ["tv-mapper"]
    base = sequence_probe["baseline"]
    assert base["fresh"] is True and base["stale_samples"] == 0
    assert base["worst_age_s"] < 2.0


def test_sconce_mains_off_does_not_reach_the_deactivate_path(sequence_probe):
    """HOUS-372-14 (a): both kitchen sconces going UNPOWERED, run as the
    house layer really runs it — `device_output.set_withheld` plus
    `house_energy`'s parking. The virtual stays ACTIVE, keeps flushing at
    the parked cadence, fires NO VirtualPauseEvent, and the dead-man's own
    predicate never reads false.

    PASSES ON MASTER TOO, and that is the point: mains-off does not reach
    the stale-mark fault this branch fixes, so the 2026-12-25 source is
    NOT fully accounted for by that fix. Kept as the standing disproof —
    it fails the day the mains seam starts taking a virtual down."""
    seq = sequence_probe["mains_off"]
    assert sequence_probe["mains_off_virtual_active"] is True
    assert sequence_probe["mains_off_pauses"] == [], (
        "mains-off must not deactivate or re-activate a virtual")
    assert seq["active"] == ["tv-mapper"]
    assert seq["stale_samples"] == 0
    assert seq["fresh"] is True
    # Parked at PARKED_FPS, so one frame every ~0.5 s — comfortably inside
    # STALE_AFTER_S, which is what fx/device_rate.py's floor is for.
    assert seq["worst_age_s"] < 2.0


def test_a_sconce_going_unavailable_does_not_reach_that_path_either(
        sequence_probe):
    """HOUS-372-14 (b): a sconce dropping off the network, as fx sees it —
    the device driver goes inactive (what `activation_report`'s re-init and
    `device.activate()` reverse). The external virtual spanning it stays
    active and keeps flushing: a dead device does not stop the render loop,
    it only stops one segment's packets.

    PASSES ON MASTER TOO, same standing disproof as mains-off above."""
    seq = sequence_probe["unavailable"]
    assert sequence_probe["unavailable_virtual_active"] is True
    assert sequence_probe["unavailable_pauses"] == [], (
        "a device going inactive must not deactivate a virtual")
    assert seq["active"] == ["tv-mapper"]
    assert seq["stale_samples"] == 0
    assert seq["fresh"] is True
    assert seq["worst_age_s"] < 2.0


def test_a_write_to_a_sconces_own_virtual_evicts_and_restores_it_cleanly(
        sequence_probe):
    """HOUS-372-14 (c): the one route by which a virtual on these fixtures
    really does go down and come back — a write that activates the
    sconce's OWN device virtual evicts every external virtual on that
    device (`Device.add_segments_batch`, SpotFX deviation #29). That is a
    genuine deactivate, and before this branch the evicted virtual's
    freshness mark SURVIVED it: nothing per-virtual ever cleared
    `FrameFreshness.marks`, so when the virtual came back it carried a mark
    from its previous activation and read 'stamped and then stopped' —
    fatally stale, no grace, no name — on its very first sample back,
    while its render thread was still starting.

    RED ON MASTER: there the mark is kept and `fresh()` is False the
    instant the virtual is active again."""
    assert sequence_probe["eviction_pauses"][0] == ["tv-mapper", True], (
        "activating the device virtual must evict the external virtual")
    assert sequence_probe["tv_mapper_active_after_eviction"] is False
    assert sequence_probe["mark_kept_after_eviction"] is False, (
        "a deactivated virtual must not keep a freshness mark it can carry "
        "into its next activation")
    assert sequence_probe["old_mark_age_s"] == -1.0, (
        "no stale mark may outlive the deactivation it belongs to")
    # Symmetric: tv-mapper adding its segments back evicts the device
    # virtual in turn, so the room is back to exactly the one virtual that
    # drives these three fixtures.
    assert sequence_probe["active_on_the_first_sample_back"] == ["tv-mapper"]
    assert sequence_probe["fresh_on_the_first_sample_back"] is True, (
        "a virtual that has just come back owes its first frame, not a "
        "withheld watchdog ping")
    assert sequence_probe["fresh_once_it_draws"] is True


# ── 8. the let-go window: a release or stand-down tearing its own stack down ─
#
# Intent (the review of the stand-down change, section 7): a release and a
# stand-down move the record before the stack comes down, so the dead-man
# read their own teardown as split-brain: a CRITICAL line and a trip record
# on every ordinary release. Each now declares a narrow, expiring let-go
# window under which that verdict logs one WARNING and keeps pinging; the
# split-brain rule itself is not relaxed.

def _split_brain(tmp_path, monkeypatch, owner):
    """A live, fresh stack while the record names `owner`."""
    clock = Clock()
    stack = _stack([FakeVirtual("crystal-mapper")],
                   marks={"crystal-mapper": clock.now - 0.1}, clock=clock)
    pings = _drive_watchdog(monkeypatch, stack, clock, owner=owner,
                            tmp_path=tmp_path)
    return clock, stack, pings


def _trips():
    from spectra.services import fire_history
    return [e for e in fire_history.load_show_log()
            if e.get("bucket") == frame_watchdog.FIRE_HISTORY_BUCKET]


def _lines(caplog, level):
    return [r.getMessage() for r in caplog.records
            if r.name == frame_watchdog.logger.name and r.levelno == level]


@pytest.mark.parametrize("owner", [lo.RELEASED, lo.ENGINE])
def test_inside_its_window_a_teardown_warns_once_and_keeps_pinging(
        tmp_path, monkeypatch, caplog, owner):
    import logging

    clock, stack, pings = _split_brain(tmp_path, monkeypatch, owner)
    # A budget past one ping interval, so the window can be seen to keep the
    # pings' own cadence.
    with caplog.at_level(logging.WARNING), frame_watchdog.letting_go(
            owner, budget_s=2 * frame_watchdog.TICK_S):
        for _ in range(int(frame_watchdog.TICK_S
                           / frame_watchdog.SAMPLE_S) + 1):
            frame_watchdog._tick()
            clock.now += frame_watchdog.SAMPLE_S
    assert frame_watchdog.tripped() is False
    assert pings == ["WATCHDOG=1", "WATCHDOG=1"]
    assert _lines(caplog, logging.CRITICAL) == []
    assert len(_lines(caplog, logging.WARNING)) == 1
    assert f"owner={owner}" in _lines(caplog, logging.WARNING)[0]
    assert _trips() == []


def test_a_teardown_still_up_past_its_budget_trips_as_before(
        tmp_path, monkeypatch, caplog):
    import logging

    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.RELEASED)
    with caplog.at_level(logging.WARNING), \
            frame_watchdog.letting_go(lo.RELEASED, budget_s=5.0):
        frame_watchdog._tick()
        clock.now += 5.0
        pings.clear()
        frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    assert pings == []
    assert len(_lines(caplog, logging.CRITICAL)) == 1
    assert len(_trips()) == 1


def test_a_window_excuses_only_the_owner_it_names(tmp_path, monkeypatch):
    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.ENGINE)
    with frame_watchdog.letting_go(lo.RELEASED):
        frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    assert pings == []


def test_a_window_ends_with_its_step(tmp_path, monkeypatch):
    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.RELEASED)
    with frame_watchdog.letting_go(lo.RELEASED):
        pass
    frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    assert pings == []


def test_a_window_does_not_untrip_a_dead_man_already_tripped(
        tmp_path, monkeypatch):
    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.RELEASED)
    frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    with frame_watchdog.letting_go(lo.RELEASED):
        clock.now += frame_watchdog.SAMPLE_S
        frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    assert pings == []


# Intent (the review of the let-go window, non-blocking item 2): reset_state()
# forgets every window too, so a window one test left open cannot excuse the
# next test's split-brain.
def test_reset_state_forgets_an_open_window(tmp_path, monkeypatch):
    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.RELEASED)
    with frame_watchdog.letting_go(lo.RELEASED):
        frame_watchdog.reset_state()
        frame_watchdog._tick()
    assert frame_watchdog.tripped() is True
    assert pings == []


def _sample_at_teardown(stack, seen):
    """What the dead-man says at the last moment the stack is still up,
    then the stack comes down."""
    frame_watchdog._tick()
    seen.append((lo.load().owner, frame_watchdog.tripped()))
    stack.host = None


def test_a_release_declares_its_window_until_the_stack_comes_down(
        tmp_path, monkeypatch, caplog):
    import logging

    from spectra.services import release

    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.SPECTRA)
    seen: list[tuple] = []

    async def teardown():
        _sample_at_teardown(stack, seen)

    monkeypatch.setattr(release, "_release_spectra_devices", teardown)
    with caplog.at_level(logging.WARNING):
        asyncio.run(release.release_room("spec: the let-go window"))
    assert seen == [(lo.RELEASED, False)]
    assert pings == ["WATCHDOG=1"]
    assert _lines(caplog, logging.CRITICAL) == []
    assert _trips() == []


def test_a_stand_down_declares_its_window_until_the_stack_comes_down(
        tmp_path, monkeypatch, caplog):
    import logging

    from spectra.services import handover, stand_down

    clock, stack, pings = _split_brain(tmp_path, monkeypatch, lo.SPECTRA)
    seen: list[tuple] = []

    async def deactivate(self, **kwargs):
        _sample_at_teardown(stack, seen)

    monkeypatch.setattr(handover.SpectraSide, "deactivate", deactivate)
    with caplog.at_level(logging.WARNING):
        asyncio.run(stand_down.stand_down(1))
    assert seen == [(lo.ENGINE, False)]
    assert pings == ["WATCHDOG=1"]
    assert _lines(caplog, logging.CRITICAL) == []
    assert _trips() == []
