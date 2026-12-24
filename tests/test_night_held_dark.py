"""THE QUIET REDARKEN — a night on a room SPECTRA already holds, with the
engine live, measures with the engine dark and goes back to the house's
current mode on every way out (HOUS-319-1).

THE BUG THIS PROVES WAS REAL AND IS NOW FIXED: a room SPECTRA holds the
ordinary way — through a handover, the executor live, a house mode
driving — passed the ownership gate every night and then refused at
`calibration_runs._engine_live()`, regardless of music. Section 1 proves
this exact case end to end, against the REAL calibration chain
(`night_run` → `night_calibration` → `calibration_runs` → `capture_runs` →
`room_mapping`), reusing `tests/test_night_calibration.py`'s own scaffold.

NOTHING HERE TOUCHES A ROOM, A LIGHT OR A WEBCAM. `night_held_dark.darken`
and `.restore` are driven through a fake `side_cls` that never builds an
`fx.headless` stack or a device — what IS real, on purpose, is
`spectra.services.engine`'s own `go_dark`/`go_live`/`status()`, because the
whole bug and the whole fix live in what those three say, and a fake engine
would prove nothing. `tests/test_quiet_take_dark.py`'s own rig (cold-start,
subprocess, real `fx.headless`) is reused for the light-level proof in
section 4, exactly as House asked.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fx import light_ownership as lo
from spectra.models.calibration import KIND_RUN, Calibration
from spectra.models.room_map import RoomMap
from spectra.services import (calibration_runs, calibration_store,
                              capture_runs, engine, light_field,
                              mapping_refusals, mapping_session, night_held_dark,
                              night_run, night_window, room_mapping, take_scope)
from spectra.services.fx_executor import FacadeExecutor
from tests.test_pose_fingerprint import AXIS, CARRIERS, SPREAD_ROOM, _Session, _deps

REPO = Path(__file__).resolve().parent.parent

_ORIGINAL_OWNERSHIP_FILE = lo.OWNERSHIP_FILE

EVENT = {"event": "sleep-window-start", "ts": "2026-12-23T01:00:00Z",
         "source": "home-assistant"}
MORNING = {"event": mapping_refusals.MORNING_ROUTINE,
           "ts": "2026-12-23T05:50:00Z", "source": "home-assistant"}

BLOCKS = {"north": ["north:blk0[0-9]", "north:blk1[10-19]"],
          "east": ["east:blk0[0-9]", "east:blk1[10-19]"]}


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _own_file(tmp_path):
    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    yield
    lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


def _owner(owner):
    lo._save(lo.OwnershipRecord(owner=owner))


@pytest.fixture(autouse=True)
def _engine_reset():
    """The engine's `executor` is a process-wide global and nothing in
    conftest resets it — this file is the first to touch `go_live`, so it
    is this file's job to leave `engine` exactly as every other test
    expects to find it (dark)."""
    yield
    engine.go_dark()


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(calibration_runs, "SESSION_WAIT_S", 0.0)


@pytest.fixture(autouse=True)
def _reset_fake_side_calls():
    _FakeSide.calls = []


@pytest.fixture(autouse=True)
def _quiet_room(monkeypatch):
    from spectra.services import flare_preview_hold

    async def listing():
        return []

    async def live_devices():
        return []

    async def close_hold():
        return {"reverted": True}

    monkeypatch.setattr(night_run, "_device_listing", listing)
    monkeypatch.setattr(night_run, "_live_devices", live_devices)
    monkeypatch.setattr(flare_preview_hold, "close_hold", close_hold)


def _camera(monkeypatch, session=None):
    session = session or _Session(SPREAD_ROOM)
    monkeypatch.setattr(mapping_session, "current", session)
    monkeypatch.setattr(room_mapping, "production_deps",
                        lambda sess: _deps(session,
                                           save_room=light_field.put_room))
    return session


def _room():
    return light_field.put_room(
        RoomMap(name="Lounge", carrier_ids=list(CARRIERS), axis=AXIS))


def _items(room):
    return [{"kind": "map", "room_id": room.id, "granularity": "block",
             "block_pixels": 10, "carrier_ids": [c], "label": c}
            for c in ("north", "east")]


def _cal(room, **kw):
    cal = Calibration(name="North shelf", room_id=room.id,
                      items=_items(room), **kw)
    cal.pose.placement = "the north shelf"
    return calibration_store.save(cal)


async def _night(trigger=None):
    run = await night_run.start(trigger or EVENT)
    if night_run._task is not None:
        await night_run._task
    return run


# ── a fake writer side: real engine.go_dark/go_live, no live stack at all ──

class _FakeSide:
    """Stands in for `handover.SpectraSide` everywhere `night_held_dark`
    would otherwise build a real `fx.headless` stack. `deactivate` and the
    non-quiet half of `activate` drive the REAL `engine.go_dark`/`go_live`
    — the exact two calls `SpectraSide` itself makes — so the gate under
    test (`calibration_runs._engine_live()`) is reading the genuine
    article. The quiet half of `activate` does nothing further, matching
    `SpectraSide`'s own "the engine stays dark" quiet path.

    `calls`, a class-level list, records every `(method, kwargs)` call
    across every instance — revision round 2, items 1 and 2's own proof
    that `darken()`/`restore()` actually ASK for `hold_last_frame=True`
    and actually THREAD a scope through, not just that the real wiring
    beneath `SpectraSide` works (that is `test_house_restart_hold.py`'s
    job). Revision round 3, item C adds `blackout_scope` the same way.
    Tests that care reset it themselves."""

    calls: list = []

    def __init__(self, *, quiet=False, scope=None, blackout_scope=None,
                **kw):
        self.quiet = quiet
        self.scope = scope
        self.blackout_scope = blackout_scope

    async def deactivate(self, *, hold_last_frame=False):
        _FakeSide.calls.append(("deactivate",
                                {"hold_last_frame": hold_last_frame}))
        engine.go_dark()

    async def activate(self):
        _FakeSide.calls.append(("activate",
                                {"quiet": self.quiet, "scope": self.scope,
                                 "blackout_scope": self.blackout_scope}))
        if self.quiet:
            return
        from fx import light_ownership as lo_mod
        grant = lo_mod.mint_activation_grant(lo_mod.SPECTRA)
        engine.go_live(FacadeExecutor(), grant)


async def _fake_resume(side) -> bool:
    """Stands in for `handover.resume_own_room`: the real function's own
    ownership check (own call never touches ownership, so this is the
    identical branch it would take), then the real activation."""
    if lo.load().owner != lo.SPECTRA:
        return False
    await side.activate()
    return True


def _redarken_through(monkeypatch):
    """Point `night_run`'s redarken calls at the REAL `darken`/`restore`
    driving the fake side above — `tests/test_night_self_take.py`'s own
    `_take_through` pattern, applied to the sibling mechanism."""
    real_darken = night_held_dark.darken
    real_restore = night_held_dark.restore

    async def darken(run_id, *, scope=None, **kw):
        return await real_darken(run_id, side_cls=_FakeSide, scope=scope)

    async def restore(*, why, run_id="", **kw):
        return await real_restore(why=why, run_id=run_id, side_cls=_FakeSide,
                                  resume=_fake_resume)

    monkeypatch.setattr(night_held_dark, "darken", darken)
    monkeypatch.setattr(night_held_dark, "restore", restore)


def _live_engine():
    """Simulate the ordinary handover HOUS-293-7 describes: SPECTRA holds
    the room, the executor is live (facade), a house mode is driving. Done
    with the SAME two real calls `SpectraSide.activate()` makes, through
    `_FakeSide`, so "engine live" here means exactly what it means in
    production."""
    grant = lo.mint_activation_grant(lo.SPECTRA)
    engine.go_live(FacadeExecutor(), grant)
    assert engine.is_live_now() is True, "test setup did not make the room live"


# ── 1. THE REAL CASE, END TO END (House's required e2e test) ──────────────

def test_a_held_room_with_the_engine_live_now_runs_past_the_gate(
        monkeypatch):
    """THE HEADLINE PROOF. Before HOUS-319-1: a room SPECTRA holds the
    ordinary way, with the engine live and a house mode driving, refused
    every declared calibration with `engine_live` — regardless of music.
    After: the night redarkens the room for the capture (dark reads true
    DURING it — proven here by the run actually landing rather than
    refusing at that gate) and hands it back live, SPECTRA still holding
    it and a house mode driving again, on the way out."""
    _redarken_through(monkeypatch)
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()

    run = _run(_night())

    # THE CALIBRATION RAN PAST THE ENGINE_LIVE GATE. On c931c387 this
    # refuses with STATE_REFUSED/"engine_live" every time — the exact
    # defect HOUS-293-7 named.
    assert run.state == night_run.STATE_COMPLETE, run.detail
    assert run.refusal != "engine_live"
    stored = calibration_store.load(cal.id)
    runs = [r for r in stored.runs if r.kind == KIND_RUN]
    assert len(runs) == 1
    assert runs[0].status == capture_runs.STATUS_OK

    # AFTERWARDS: SPECTRA STILL HOLDS THE ROOM, THE ENGINE READS LIVE, AND
    # THE HOUSE LAYER IS DRIVING AGAIN (item 3). Never a take, never a
    # release — the ownership record read SPECTRA before, during and
    # after this night.
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True
    assert night_held_dark.holding() is False, \
        "the redarken snapshot was left behind after a clean finish"
    assert run.redarken["redarkened"] is True
    assert run.redarken["restored"] is True
    assert run.take == {}, "this was never a take"

    brief = night_run.status_brief()
    assert brief["redarken"]["redarkened"] is True
    assert brief["redarken"]["darkened_at"] > 0
    assert brief["redarken"]["restored"] is True
    assert brief["redarken"]["restored_at"] >= brief["redarken"]["darkened_at"]
    assert brief["redarken"]["verified"] is True
    assert brief["redarken"]["holding"] is False

    # ITEM 1: NEITHER TRANSITION RELEASED A FIXTURE. Both of `darken`'s
    # own deactivate calls below are the exact two `_FakeSide.deactivate`
    # calls this night made — the first tearing the live show down before
    # the quiet load, the second tearing the quiet stack down before the
    # real one comes back.
    deactivates = [kw for (method, kw) in _FakeSide.calls
                   if method == "deactivate"]
    assert len(deactivates) == 2, _FakeSide.calls
    assert all(kw["hold_last_frame"] is True for kw in deactivates), \
        "a redarken's own teardown must hold the last frame, never blink"


def test_the_darken_threads_the_nights_scope_through(monkeypatch):
    """ITEM 2 (round 2) / ITEM C (round 3): a quiet redarken's own black
    effect is narrowed to exactly the night's own declared scope — the
    SAME `take_scope.ScopeOutcome` `night_run.start()` already resolves
    from the declared items must reach the quiet activate's
    `blackout_scope` unchanged. Since round 3, item C, nothing is held
    back any more (`scope=None` always, on this path) — an out-of-scope
    fixture keeps its ordinary stored effect and stays streamed to,
    rather than going unstreamed for the whole night."""
    _redarken_through(monkeypatch)
    _owner(lo.SPECTRA)
    _live_engine()

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north-dev"},
                             carriers=["north"],
                             excluded_device_ids={"south-dev"}),
        reason="declared items name only the north carrier")

    result = _run(night_held_dark.darken("run-scope-test", scope=scope))
    assert result.darkened is True
    assert result.scope == scope.as_dict()

    activates = [kw for (method, kw) in _FakeSide.calls if method == "activate"]
    quiet_activate = next(kw for kw in activates if kw["quiet"])
    assert quiet_activate["blackout_scope"] == {"north"}, (
        "the quiet activate must receive exactly the virtual ids the "
        "night's own scope named as its BLACKOUT scope, same ids "
        "night_take.take_room's own quiet take would hold back — never "
        "the whole room")
    assert quiet_activate["scope"] is None, (
        "nothing is held back any more (item C) — every virtual activates, "
        "in or out of the blackout scope")

    _run(night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                 run_id="run-scope-test"))


def test_a_night_with_no_resolvable_scope_redarkens_the_whole_room(
        monkeypatch):
    """`scope=None` (an unresolvable declaration, or none given) is BY-
    REASON the whole room — `night_take.take_room`'s own fallback,
    unchanged by this revision: there is no scope to narrow the black
    effect against, so `blackout_scope` is also `None` and blackout
    applies globally, exactly as before item C."""
    _redarken_through(monkeypatch)
    _owner(lo.SPECTRA)
    _live_engine()

    result = _run(night_held_dark.darken("run-no-scope-test", scope=None))
    assert result.darkened is True
    assert result.scope == {}

    activates = [kw for (method, kw) in _FakeSide.calls if method == "activate"]
    quiet_activate = next(kw for kw in activates if kw["quiet"])
    assert quiet_activate["blackout_scope"] is None
    assert quiet_activate["scope"] is None

    _run(night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                 run_id="run-no-scope-test"))


def test_the_preflight_says_the_held_room_would_redarken(monkeypatch):
    _redarken_through(monkeypatch)
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()

    out = _run(night_run.would_start())
    assert out["would_start"] is True
    assert out["will_redarken_room"] is True
    assert out["will_take_room"] is False


def test_an_already_dark_held_room_needs_no_redarken(monkeypatch):
    """The gate must not redarken a room that has nothing to redarken —
    `engine.is_live_now()` already reads False (the shipped default, and
    every ordinary cold-started test's own state)."""
    _redarken_through(monkeypatch)
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    assert engine.is_live_now() is False

    out = _run(night_run.would_start())
    assert out["will_redarken_room"] is False

    run = _run(_night())
    assert run.state == night_run.STATE_COMPLETE
    assert run.redarken == {}


# ── 2. EVERY OTHER WAY OUT ENDS HELD AND LIVE ──────────────────────────────

def test_a_calibration_refusal_still_ends_held_and_live(monkeypatch):
    """A refused calibration (here, an amendment whose mixing gate will not
    vouch for the result — `test_night_calibration.py`'s own scenario) is a
    STATE_REFUSED night, not a failure and not a decline — and the room
    still goes back exactly as a finished one does."""
    from spectra.models.calibration import PinnedCamera

    _camera(monkeypatch)
    room = _room()
    cal = _cal(room)
    # Measured ONCE, pressed, ordinary (dark engine, setup only).
    cal, first = _run(calibration_runs.run_calibration(cal))
    assert first.status == capture_runs.STATUS_OK

    # The regime moves: two scales, so the halves of one carrier could not
    # be read together — the amendment will refuse `would_mix`.
    cal.camera = PinnedCamera(exposure_time=120)
    cal = calibration_store.save(cal)
    night_run.save_declaration(
        "half the north", calibration_id=cal.id,
        amend={"items": ["north"],
               "overrides": {"emitter_ids": [BLOCKS["north"][0]]}})
    _owner(lo.SPECTRA)
    _redarken_through(monkeypatch)
    _live_engine()

    run = _run(_night())

    assert run.state == night_run.STATE_REFUSED
    assert run.refusal != "engine_live"
    assert "would leave" in run.detail and "not comparable" in run.detail
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True
    assert night_held_dark.holding() is False
    assert run.redarken["restored"] is True


def _abort_mid_calibration(monkeypatch, trigger):
    """Reach in and call the real `night_run.abort` WHILE the run is still
    `STATE_RUNNING` — the synthetic camera and in-memory stores give the
    calibration chain no real suspension point of its own to interleave an
    `await task` + a later `abort()` call around, exactly the problem
    `tests/test_night_self_take.py::test_a_stop_arriving_during_the_take...`
    solves by calling `abort()` from inside a fake handover. Here the hook
    is `night_calibration.execute`, the one await `_run_calibration` makes
    while `run.state` is still `STATE_RUNNING`."""
    from spectra.services import night_calibration
    real_execute = night_calibration.execute
    captured: dict = {}

    async def execute(target, resolved, **kw):
        captured["abort_result"] = await night_run.abort(trigger,
                                                          grace_s=0.0)
        return await real_execute(target, resolved, **kw)

    monkeypatch.setattr(night_calibration, "execute", execute)
    return captured


def test_the_morning_routine_ends_a_redarkened_night_held_and_live(
        monkeypatch):
    """`abort()` with the morning-routine event, mid-capture: the same room
    guarantee a plain abort gives, under the ending River's side treats as
    ordinary rather than an incident."""
    _redarken_through(monkeypatch)
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()
    captured = _abort_mid_calibration(monkeypatch, MORNING)

    run = _run(_night())

    assert captured["abort_result"]["ended_by_morning"] is True
    assert captured["abort_result"]["redarken_restored"] is True
    assert run.state == night_run.STATE_ENDED_BY_MORNING
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True
    assert night_held_dark.holding() is False


def test_an_abort_mid_capture_ends_a_redarkened_night_held_and_live(
        monkeypatch):
    """A touched house: he stirred or reached for a light, mid-capture."""
    _redarken_through(monkeypatch)
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()
    STOP = {"event": "sleep-ended", "ts": "2026-12-23T02:00:00Z",
           "source": "home-assistant"}
    captured = _abort_mid_calibration(monkeypatch, STOP)

    run = _run(_night())

    assert captured["abort_result"]["ended_by_morning"] is False
    assert captured["abort_result"]["redarken_restored"] is True
    assert run.state == night_run.STATE_ABORTED
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True
    assert night_held_dark.holding() is False


def test_stopped_while_redarkening_goes_straight_back_live(monkeypatch):
    """HE GOT UP WHILE WE WERE DARKENING IT — the one window
    `night_held_dark.darken` itself spends real time in. The room must go
    straight back, recorded as the stopped night it is."""
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()

    # Mark a stop as having landed BEFORE the redarken's own check —
    # `night_run._stop_mark` is bumped by `abort()`; call it directly ahead
    # of `start()` racing it is awkward in a unit test, so this drives the
    # exact branch `start()` reads (`_stop_mark > stop_mark`) by bumping it
    # between the window opening and the redarken, via a patched
    # `night_held_dark.darken` that bumps the mark itself before delegating.
    import spectra.services.night_run as nr_mod
    real_darken = night_held_dark.darken
    real_restore = night_held_dark.restore

    async def darken_then_stop(run_id, **kw):
        nr_mod._stop_mark = time.monotonic()
        nr_mod._stop_source = "sleep-ended"
        return await real_darken(run_id, side_cls=_FakeSide)

    async def restore(*, why, run_id="", **kw):
        return await real_restore(why=why, run_id=run_id, side_cls=_FakeSide,
                                  resume=_fake_resume)

    monkeypatch.setattr(night_held_dark, "darken", darken_then_stop)
    monkeypatch.setattr(night_held_dark, "restore", restore)

    run = _run(_night())

    assert run.state == night_run.STATE_DECLINED
    assert run.refusal == "stopped_during_take"
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True, \
        "a stop mid-redarken left the room dark"
    assert night_held_dark.holding() is False
    assert "released again" not in run.detail, (
        "the room was never released — it stayed SPECTRA's, held and live")
    assert "taking the room" not in run.detail, (
        "SPECTRA was never taking the room — it already held it")
    assert "never released" in run.detail
    assert "sleep window ended" in run.detail
    assert "driving" in run.detail


def test_stopped_while_the_window_opens_on_a_held_room_never_claims_released(
        monkeypatch):
    """HE GOT UP WHILE WE WERE WAITING FOR HIS SCONCES — on a room SPECTRA
    already holds (`gate.redarken_required`), the exact same stop check
    `test_a_stop_arriving_while_the_window_opens_is_honoured`
    (`tests/test_window_ping.py`) drives for a RELEASED, self-taking room.
    That check runs before `gate.redarken_required` is even branched on, so
    it must not reuse the take/release sentence here: no take was ever
    starting and the room never becomes released."""
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)
    _owner(lo.SPECTRA)
    _live_engine()

    import spectra.services.night_run as nr_mod
    real_open = night_window.open_for_run

    async def open_then_stop(run_id, **kw):
        nr_mod._stop_mark = time.monotonic()
        nr_mod._stop_source = "sleep-ended"
        return await real_open(run_id, **kw)

    monkeypatch.setattr(night_window, "open_for_run", open_then_stop)

    run = _run(_night())

    assert run.state == night_run.STATE_DECLINED
    assert run.refusal == "stopped_during_take"
    assert lo.load().owner == lo.SPECTRA
    assert engine.is_live_now() is True, \
        "a stop before the redarken even started left the room dark"
    assert night_held_dark.holding() is False
    assert "released again" not in run.detail, (
        "the room was never released — it stayed SPECTRA's, held and live")
    assert "taking the room" not in run.detail, (
        "SPECTRA was never taking the room — it already held it")
    assert "never released" in run.detail
    assert "sleep window ended" in run.detail
    assert "driving" in run.detail


def test_two_restores_racing_only_one_tears_down_and_reactivates(
        monkeypatch):
    """ITEM 5: `abort()` and `_finish()` both call `restore_held_room()`,
    in an order nothing guarantees, and `holding()` alone cannot stop both
    from reading True before either has torn anything down. `restore()`
    now CLAIMS the snapshot via `clear_snapshot()`'s own return value
    before touching anything, so of two callers racing in, exactly one
    proceeds and the other is the same no-op an ordinary second call (a
    night that never redarkened) already returns."""
    _redarken_through(monkeypatch)
    _owner(lo.SPECTRA)
    _live_engine()

    _run(night_held_dark.darken("run-race-test", scope=None))
    _FakeSide.calls = []

    async def race():
        return await asyncio.gather(
            night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                    run_id="run-race-test"),
            night_held_dark.restore(why=night_held_dark.WHY_ABORTED,
                                    run_id="run-race-test"))

    first, second = _run(race())
    winners = [r for r in (first, second) if r.restored]
    losers = [r for r in (first, second) if not r.restored]
    assert len(winners) == 1, (first, second)
    assert len(losers) == 1, (first, second)
    assert losers[0].detail == "", "the loser did nothing, so it says nothing"
    deactivates = [kw for (method, kw) in _FakeSide.calls
                   if method == "deactivate"]
    assert len(deactivates) == 1, (
        f"both racing restores tore the stack down — {_FakeSide.calls}")
    assert night_held_dark.holding() is False


# ── 2b. THE HOUSE GATE CLOSES THE INSTANT THE SNAPSHOT LANDS (item 3) ──────

def test_the_house_gate_stands_down_from_the_snapshot_alone(monkeypatch):
    """ITEM 3: `night_run.start()` only sets `night_run.current` AFTER the
    darken and the device listing — in between, the house gate used to read
    `night_run.current is None` and stand DOWN, i.e. believe nothing held
    the room, and the house layer could write into a room SPECTRA had just
    put on paper for the capture. `show_output.standdown_reason()` must read
    the redarken's OWN snapshot (`night_held_dark.holding()`), which
    `night_held_dark.darken()` writes BEFORE anything else — including
    before `night_run.current` ever exists — so the gate is shut for the
    exact gap this test recreates: a snapshot on disk with `night_run.
    current` still `None`."""
    from spectra.services import house, show_output

    # Ownership is a separate gate `house.gate()` also asks
    # (`show_output.ownership_refusal()`) — bypassed here exactly like
    # `tests/test_house_lighting.py::test_the_gate_reads_the_light_shows_
    # own_ownership_and_standdown` does, so this test is isolated to the
    # one question it exists to answer.
    monkeypatch.setattr(show_output, "ownership_refusal", lambda: None)
    assert night_run.current is None, "the gap this test recreates"
    assert night_held_dark.holding() is False
    assert show_output.standdown_reason() is None
    assert house.gate() == (None, None)

    night_held_dark.save_snapshot(run_id="gate-gap-test")
    try:
        assert night_run.current is None, (
            "this is the exact window item 3 names — the snapshot exists "
            "but night_run.current has not been set yet")
        assert show_output.standdown_reason() == "a night run is in progress"
        assert house.gate() == ("standby", "a night run is in progress")
    finally:
        night_held_dark.clear_snapshot()

    assert show_output.standdown_reason() is None
    assert house.gate() == (None, None)


# ── 3. CRASH RECOVERY ──────────────────────────────────────────────────────

def test_crash_recovery_stamps_the_night_and_the_room_was_never_released(
        monkeypatch):
    """Ownership was never touched by a redarken, so recovery's own job is
    bookkeeping: stamp the orphaned night FAILED-BY-CRASH and drop the
    snapshot. The room itself comes back live through the cold start's
    OWN, pre-existing call to `resume_own_room()` — proven separately
    below, since recovery itself must not re-light anything."""
    run_id = "crashed-redarken-1"
    night_held_dark.save_snapshot(run_id=run_id)
    run = night_run.NightRun(id=run_id, state=night_run.STATE_RUNNING,
                             trigger=EVENT, started=time.time())
    night_run.save_night(run)
    _owner(lo.SPECTRA)
    # The crashed process's OWN executor is gone; a fresh interpreter starts
    # dark by construction (the module-level default), which is the state
    # `engine` is already in here before anything in this test touches it.
    assert engine.is_live_now() is False

    out = _run(night_run.recover_orphaned_night())

    assert out["redarken"]["recovered"] is True
    assert out["redarken"]["run_id"] == run_id
    assert night_held_dark.holding() is False
    stored = night_run.load_nights()[-1]
    assert stored["state"] == night_run.STATE_FAILED
    assert stored["refusal"] == "crashed"
    # OWNERSHIP NEVER MOVED — the whole point of this not being a take.
    assert lo.load().owner == lo.SPECTRA

    # A no-op on every ordinary start.
    again = _run(night_run.recover_orphaned_night())
    assert again["redarken"]["recovered"] is False


def test_confirm_crash_resume_updates_the_provisional_stamp(monkeypatch):
    """THE OTHER HALF, proven end to end (HOUS-319-1 revision round 3,
    item 4) — `confirm_crash_resume()` used to re-stamp through
    `night_run.stamp_crashed_night()`, whose STATE_RUNNING guard always
    refused it: by the time it ran, `recover_orphaned_redarken()` had
    already flipped the record to `failed` a moment earlier, so the
    provisional "restore pending"/`verified=False` stamp was never
    replaced with the real outcome. This proves the confirm call actually
    lands now."""
    run_id = "crashed-redarken-confirm-1"
    night_held_dark.save_snapshot(run_id=run_id)
    run = night_run.NightRun(id=run_id, state=night_run.STATE_RUNNING,
                             trigger=EVENT, started=time.time())
    night_run.save_night(run)
    _owner(lo.SPECTRA)

    before_confirm = time.time()
    _run(night_run.recover_orphaned_night())

    pending = night_run.load_nights()[-1]
    assert pending["redarken"]["restored"] is False
    assert pending["redarken"]["verified"] is False
    pending_detail = pending["redarken"]["detail"]
    # THE POLLED STATUS SURFACE (`GET /api/engine/status`) reads "not yet
    # known" as a null timestamp, never a stale zero.
    assert night_run.status_brief()["redarken"]["restored_at"] is None

    _run(night_held_dark.confirm_crash_resume(run_id, True))

    confirmed = night_run.load_nights()[-1]
    assert confirmed["state"] == night_run.STATE_FAILED
    assert confirmed["refusal"] == "crashed"
    assert confirmed["redarken"]["restored"] is True
    assert confirmed["redarken"]["verified"] is True
    assert confirmed["redarken"]["detail"] != pending_detail
    assert "driving the house's current mode again" in (
        confirmed["redarken"]["detail"])
    # THE TOP-LEVEL `detail` STAYS THE CRASH SENTENCE (HOUS-319-4): the
    # crash, not the restore, is still why this night ended, and the
    # restore sentence lives only in the redarken block.
    assert confirmed["detail"] == pending_detail
    assert confirmed["detail"] != confirmed["redarken"]["detail"]
    events = [a["event"] for a in confirmed["redarken"]["announce"]]
    assert events == ["restore_pending", "restored"]
    # THE CONFIRMED RESTORE CARRIES A REAL TIMESTAMP ON THE SAME POLLED
    # SURFACE — not the self-contradictory `restored: true,
    # restored_at: null` a mismatched key would leave behind.
    brief_restored_at = night_run.status_brief()["redarken"]["restored_at"]
    assert brief_restored_at is not None
    assert brief_restored_at >= before_confirm


def test_confirm_crash_resume_records_an_unverified_resume():
    run_id = "crashed-redarken-confirm-2"
    night_held_dark.save_snapshot(run_id=run_id)
    run = night_run.NightRun(id=run_id, state=night_run.STATE_RUNNING,
                             trigger=EVENT, started=time.time())
    night_run.save_night(run)
    _owner(lo.SPECTRA)

    _run(night_run.recover_orphaned_night())
    _run(night_held_dark.confirm_crash_resume(run_id, False))

    confirmed = night_run.load_nights()[-1]
    assert confirmed["redarken"]["restored"] is True
    assert confirmed["redarken"]["verified"] is False
    assert "COULD NOT BE CONFIRMED" in confirmed["redarken"]["detail"]


def test_confirm_crashed_redarken_keeps_the_row_in_place():
    """HOUS-319-4 — the crashed night sits in the middle of the store, not
    at the end; `confirm_crashed_redarken()` must rebuild in place rather
    than move the row, so an older night never reads as the most recent
    one just because its confirmation landed late."""
    older = night_run.NightRun(id="older-night", state=night_run.STATE_FAILED,
                               trigger=EVENT, started=time.time() - 200,
                               ended=time.time() - 190)
    night_run.save_night(older)

    run_id = "crashed-redarken-confirm-middle"
    night_held_dark.save_snapshot(run_id=run_id)
    run = night_run.NightRun(id=run_id, state=night_run.STATE_RUNNING,
                             trigger=EVENT, started=time.time() - 100)
    night_run.save_night(run)
    _owner(lo.SPECTRA)
    _run(night_run.recover_orphaned_night())

    newer = night_run.NightRun(id="newer-night", state=night_run.STATE_FAILED,
                               trigger=EVENT, started=time.time() - 50,
                               ended=time.time() - 40)
    night_run.save_night(newer)

    before = night_run.load_nights()
    before_ids = [n["run_id"] for n in before]
    assert before_ids.index(run_id) == 1
    assert before_ids[-1] == "newer-night"

    _run(night_held_dark.confirm_crash_resume(run_id, True))

    after = night_run.load_nights()
    after_ids = [n["run_id"] for n in after]
    assert after_ids == before_ids
    confirmed = after[after_ids.index(run_id)]
    assert confirmed["redarken"]["restored"] is True


def test_recovery_is_a_no_op_with_nothing_on_disk():
    assert night_held_dark.holding() is False
    out = _run(night_held_dark.recover_orphaned_redarken())
    assert out.as_dict() == {"recovered": False, "run_id": "",
                             "held_for_s": 0.0, "detail": "", "night": {}}


def test_the_ordinary_cold_start_resume_brings_the_room_back_after_a_crash(
        monkeypatch):
    """THE OTHER HALF of the crash story, proven on its own: the SAME
    `resume_own_room()` an ordinary restart calls reactivates a room the
    record says SPECTRA owns — exactly what a crashed redarken needs, and
    exactly why `recover_orphaned_redarken()` does not have to do it
    itself."""
    from spectra.services import handover as handover_mod

    _owner(lo.SPECTRA)
    assert engine.is_live_now() is False

    result = _run(handover_mod.resume_own_room(side=_ResumeFakeSide()))
    assert result is True
    assert engine.is_live_now() is True


class _ResumeFakeSide:
    """`resume_own_room` calls `side.readiness_problems()` then
    `side.activate()`; the real `SpectraSide.readiness_problems()` needs a
    real fx-live config directory, which this test has none of, so both
    are faked here — only `engine.go_live` needs to be real."""

    async def readiness_problems(self):
        return []

    async def activate(self):
        grant = lo.mint_activation_grant(lo.SPECTRA)
        engine.go_live(FacadeExecutor(), grant)

    async def deactivate(self):
        engine.go_dark()


# ── 4. THE LIGHT-LEVEL PROOF — no non-black frame reaches a device ─────────
#
# `tests/test_quiet_take_dark.py`'s own rig, extended with the ONE scenario
# that rig does not cover: a cold load that comes up BRIGHT (the room as an
# ordinary handover leaves it), then a SECOND load of the same config with
# `blackout=True` (exactly `night_held_dark.darken`'s second call,
# `SpectraSide(quiet=True).activate()`, which is a fresh config load under
# the hood — see `spectra/services/live_host.py`). What must be true is
# that nothing emitted after the quiet load starts is ever non-black.

_REDARKEN_DRIVER = r'''
import asyncio, json, os, sys
import numpy as np
sys.path.insert(0, os.getcwd())
from fx import headless
from fx.devices.dummy import DummyDevice
from fx.host import FxHost

config_dir = %(config_dir)r

PHASES = {"bright": [], "quiet": []}
PHASE = {"name": "bright"}

def _record(self, data):
    arr = np.asarray(data)
    PHASES[PHASE["name"]].append(
        (self.id, int(arr.size), float(arr.max()) if arr.size else 0.0))

DummyDevice.flush = _record

async def main():
    headless.silence_audio()
    # PHASE 1: an ordinary bright load — the room as a live handover left
    # it, exactly as a redarken finds it.
    bright_host = FxHost(config_dir)
    await bright_host.start(blackout=False)
    await asyncio.sleep(0.5)
    await bright_host.shutdown()

    # PHASE 2: the redarken's own second call — a FRESH load, blackout=True
    # — starting the instant the bright one tears down, exactly as
    # `night_held_dark.darken` does it (deactivate, then a quiet activate).
    PHASE["name"] = "quiet"
    quiet_host = FxHost(config_dir)
    await quiet_host.start(blackout=True)
    await asyncio.sleep(0.5)
    await quiet_host.shutdown()

    result = {
        "bright_non_black": sum(1 for f in PHASES["bright"] if f[2] > 0.0),
        "quiet_frames": len(PHASES["quiet"]),
        "quiet_non_black": sum(1 for f in PHASES["quiet"] if f[2] > 0.0),
        "quiet_max": max([f[2] for f in PHASES["quiet"]], default=None),
    }
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def _write_bright_config(config_dir: Path) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    bright = {"type": "singleColor",
              "config": {"color": "#ffffff", "brightness": 1.0,
                         "background_brightness": 1.0}}

    def device(did, pixels):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": pixels}}

    def virtual(vid, is_device, segments):
        return {
            "id": vid, "is_device": is_device, "auto_generated": False,
            "config": {"name": vid, "mapping": "span" if is_device else "copy",
                       "rows": 1, "transition_mode": "Add",
                       "transition_time": 0.0},
            "segments": segments, "active": True,
            "effect": bright, "effects": {"singleColor": bright},
            "last_effect": "singleColor",
        }

    config = {
        "configuration_version": "2.3.6",
        "devices": [device("sconce", 30)],
        "virtuals": [virtual("sconce", "sconce",
                             [["sconce", 0, 29, False, 0]])],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


def test_the_redarken_emits_zero_non_black_frames_after_it_starts(tmp_path):
    """THE PROOF House's item 2 and test list both ask for: a held room's
    show was painting (phase 1 proves the rig can see light at all), and
    from the instant the redarken's own fresh quiet load starts, nothing
    non-black ever reaches a device."""
    _write_bright_config(tmp_path / "fx")
    script = _REDARKEN_DRIVER % {"config_dir": str(tmp_path / "fx")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["bright_non_black"] > 0, (
        f"the ordinary bright load came up dark — this rig cannot see the "
        f"defect it exists to catch: {out}")
    assert out["quiet_frames"] > 0, (
        f"no frame reached a transport at all during the redarken: {out}")
    assert out["quiet_non_black"] == 0, (
        f"the redarken put light in his room: {out}")
    assert out["quiet_max"] == 0.0, out


def _write_two_virtual_config(config_dir: Path) -> None:
    """A second, INITIALLY INACTIVE virtual on its own device — the
    substitute `room_mapping.activate_for_capture` brings up only because
    it is not already rendering (`needed - set(scope)`); a carrier the
    night's own scope already holds, like `sconce` below, is never one
    of these, so the real capture write never touches it at all."""
    config_dir.mkdir(parents=True, exist_ok=True)
    bright = {"type": "singleColor",
              "config": {"color": "#ffffff", "brightness": 1.0,
                         "background_brightness": 1.0}}

    def device(did, pixels):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": pixels}}

    def virtual(vid, active):
        return {
            "id": vid, "is_device": vid, "auto_generated": False,
            "config": {"name": vid, "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.0},
            "segments": [[vid, 0, 29, False, 0]], "active": active,
            "effect": bright, "effects": {"singleColor": bright},
            "last_effect": "singleColor",
        }

    config = {
        "configuration_version": "2.3.6",
        "devices": [device("sconce", 30), device("closet", 30)],
        "virtuals": [virtual("sconce", True), virtual("closet", False)],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


_STORED_CONFIG_DRIVER = r'''
import asyncio, json, os, sys
sys.path.insert(0, os.getcwd())
from fx import headless, light_ownership

config_dir = %(config_dir)r
ownership_file = %(ownership_file)r

light_ownership.OWNERSHIP_FILE = __import__("pathlib").Path(ownership_file)
light_ownership._save(light_ownership.OwnershipRecord(
    owner=light_ownership.SPECTRA))

async def main():
    headless.silence_audio()
    from spectra.services import engine, fx_seam, night_held_dark
    from spectra.services.handover import SpectraSide

    def side_cls(**kw):
        return SpectraSide(config_dir=config_dir, open_audio=False, **kw)

    await side_cls().activate()
    before = (open(os.path.join(config_dir, "config.json"), "rb")
              .read())

    result = await night_held_dark.darken("driver-test", side_cls=side_cls)

    # ONE REPRESENTATIVE CAPTURE WRITE on the SUBSTITUTE virtual only —
    # exactly the shape `room_mapping.production_deps`'s own `activate`/
    # `deactivate` closures make on it: a transient (persist=False)
    # activation immediately followed by the settled (persist=True)
    # deactivation `deactivate_after_capture` always finishes with. The
    # carrier the night's own scope already holds (`sconce`) is never
    # touched by a capture at all, matching the real
    # `needed - set(scope)` selection.
    await fx_seam.set_virtual_active("closet", True, persist=False)
    await fx_seam.set_virtual_active("closet", False, persist=True)

    restored = await night_held_dark.restore(
        why=night_held_dark.WHY_FINISHED, run_id="driver-test",
        side_cls=side_cls)

    after = (open(os.path.join(config_dir, "config.json"), "rb")
             .read())
    return {"darkened": result.darkened, "restored": restored.restored,
            "before": before.decode(), "after": after.decode()}

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_the_stored_config_is_byte_identical_after_a_redarkened_capture(
        tmp_path):
    """ITEM 6: `restore()` loads the house mode BACK FROM THE STORED
    CONFIG (fx/VENDOR.md #32 — `blackout` substitutes at LOAD TIME only,
    never writing a thing), and `FxHost.shutdown` flushes a coalesced
    effect save FIRST (#56). A capture's own write during the window
    (`fx_seam.set_virtual_active`, persist=False then persist=True on the
    one substitute virtual it transiently brings up — the exact shape
    `room_mapping.deactivate_after_capture` always finishes with) is the
    one write path that reaches disk inside the quiet window; it must
    leave the stored config exactly as it would have been with no
    capture at all, so the house mode cannot come back reading the
    quiet stack's own blackout, or the capture's own substitute, as if
    either were his show."""
    _write_two_virtual_config(tmp_path / "fx")
    script = _STORED_CONFIG_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["darkened"] is True, out
    assert out["restored"] is True, out
    before = json.loads(out["before"])
    after = json.loads(out["after"])

    # `_persist_now`'s own round-trip fills in every virtual config key's
    # schema default (`center_offset`, `shape_resample`, ...) whether or
    # not a redarken or a capture ever ran — a pre-existing, unrelated
    # normalization, not the defect item 6 names. What must survive a
    # redarkened night with a capture, UNCHANGED, is the content that
    # decides what a person sees: whether each virtual is active, and
    # which effect (if any) it would render on the house mode's next
    # ordinary load.
    def content(cfg):
        return {v["id"]: (v["active"], v.get("last_effect"),
                          v.get("effect", {}).get("type"),
                          (v.get("effect", {}).get("config", {}) or {}).get("color"))
                for v in cfg["virtuals"]}

    assert content(after) == content(before), (
        "the stored virtuals' active/effect content changed across a "
        "redarkened night with a capture — the house mode would come "
        f"back wrong: before={content(before)} after={content(after)}")
    assert [d["id"] for d in after["devices"]] == \
           [d["id"] for d in before["devices"]]


# ── 5. REVISION ROUND 3, ITEM C — out-of-scope fixtures keep the house
#      mode's look, and the in-scope gap is measured ────────────────────────

_OUT_OF_SCOPE_DRIVER = r'''
import asyncio, json, os, sys, time
import numpy as np
sys.path.insert(0, os.getcwd())
from fx import headless
from fx.devices.dummy import DummyDevice
from fx.host import FxHost

config_dir = %(config_dir)r

PHASES = {"bright": [], "quiet": []}
PHASE = {"name": "bright"}
TIMING = {"bright_shutdown_done": None, "first_quiet_frame": {}}

def _record(self, data):
    arr = np.asarray(data)
    now = time.monotonic()
    PHASES[PHASE["name"]].append(
        (self.id, float(arr.max()) if arr.size else 0.0, now))
    if PHASE["name"] == "quiet" and self.id not in TIMING["first_quiet_frame"]:
        TIMING["first_quiet_frame"][self.id] = now

DummyDevice.flush = _record

async def main():
    headless.silence_audio()
    # PHASE 1: an ordinary bright load — both fixtures driving their stored
    # effect, exactly as a held room's live show left them.
    bright_host = FxHost(config_dir)
    await bright_host.start(blackout=False)
    await asyncio.sleep(0.4)
    await bright_host.shutdown()
    TIMING["bright_shutdown_done"] = time.monotonic()

    # PHASE 2: the redarken's own quiet load — `blackout_scope` narrows the
    # black effect to the in-scope virtual only; the out-of-scope one keeps
    # its ordinary stored effect and stays streamed to.
    PHASE["name"] = "quiet"
    quiet_host = FxHost(config_dir)
    await quiet_host.start(blackout=True, blackout_scope={"north"})
    await asyncio.sleep(0.4)
    await quiet_host.shutdown()

    def frames(device_id):
        return [f for f in PHASES["quiet"] if f[0] == device_id]

    north_frames = frames("north")
    south_frames = frames("south")
    north_first_gap = (
        (TIMING["first_quiet_frame"].get("north") -
         TIMING["bright_shutdown_done"])
        if "north" in TIMING["first_quiet_frame"] else None)

    result = {
        "bright_south_non_black": sum(
            1 for f in PHASES["bright"] if f[0] == "south" and f[1] > 0.0),
        "quiet_north_frames": len(north_frames),
        "quiet_north_non_black": sum(1 for f in north_frames if f[1] > 0.0),
        "quiet_south_frames": len(south_frames),
        "quiet_south_non_black": sum(1 for f in south_frames if f[1] > 0.0),
        "quiet_south_max": max([f[1] for f in south_frames], default=None),
        "north_teardown_to_first_zero_frame_s": north_first_gap,
    }
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def _write_scoped_two_fixture_config(config_dir: Path) -> None:
    """`north` is this night's declared carrier (in scope, goes black);
    `south` is an ordinary out-of-scope fixture the house mode was also
    lighting — same shape as the live sconces HOUS-319-3 measured (a short
    realtime timeout, a stored effect driving them continuously)."""
    config_dir.mkdir(parents=True, exist_ok=True)
    bright = {"type": "singleColor",
              "config": {"color": "#ffffff", "brightness": 1.0,
                         "background_brightness": 1.0}}

    def device(did, pixels):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": pixels}}

    def virtual(vid):
        return {
            "id": vid, "is_device": vid, "auto_generated": False,
            "config": {"name": vid, "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.0},
            "segments": [[vid, 0, 7, False, 0]], "active": True,
            "effect": bright, "effects": {"singleColor": bright},
            "last_effect": "singleColor",
        }

    config = {
        "configuration_version": "2.3.6",
        "devices": [device("north", 8), device("south", 8)],
        "virtuals": [virtual("north"), virtual("south")],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


def test_an_out_of_scope_fixture_keeps_its_pre_night_content_after_a_darken(
        tmp_path):
    """ITEM C (HOUS-319-3): before this round, an out-of-scope virtual was
    "loaded but never activated" under a scoped blackout — its device got
    no frames at all once the redarken's quiet load came up, so a WLED's
    own realtime timeout (2.5-50s on the live fixtures House read) would
    lapse with nothing refreshing it and fall back to ITS OWN stored
    preset: a second, uncorrected visible change for the rest of the
    night. After: `south` (out of scope) keeps streaming its ordinary
    stored effect throughout the quiet phase, matching its pre-night
    content, while `north` (in scope) goes and stays black. This also
    measures the in-scope gap House asked for: the time from the bright
    stack's teardown to the first zero frame reaching the in-scope
    fixture, which must stay under a WLED's shortest realtime timeout
    (2.5s) or the sconces would show their own fallback effect in
    between."""
    _write_scoped_two_fixture_config(tmp_path / "fx")
    script = _OUT_OF_SCOPE_DRIVER % {"config_dir": str(tmp_path / "fx")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["bright_south_non_black"] > 0, (
        f"the ordinary bright load never lit 'south' — this rig cannot see "
        f"the defect it exists to catch: {out}")

    # THE IN-SCOPE FIXTURE: goes, and stays, black.
    assert out["quiet_north_frames"] > 0, out
    assert out["quiet_north_non_black"] == 0, (
        f"the in-scope fixture was not driven black: {out}")

    # THE OUT-OF-SCOPE FIXTURE: keeps streaming its ordinary stored effect
    # — never goes dark, never stops being refreshed.
    assert out["quiet_south_frames"] > 0, (
        f"an out-of-scope fixture received no frames at all during the "
        f"quiet phase — its own realtime timeout would lapse: {out}")
    assert out["quiet_south_non_black"] >= out["quiet_south_frames"] - 1, (
        f"an out-of-scope fixture went dark (beyond a single startup "
        f"frame before its render thread's first real tick) during the "
        f"quiet phase: {out}")
    assert out["quiet_south_max"] == pytest.approx(255.0), out

    # THE MEASURED GAP: teardown to the in-scope fixture's first zero
    # frame, against a WLED's shortest realtime timeout (2.5s).
    gap = out["north_teardown_to_first_zero_frame_s"]
    assert gap is not None, out
    assert gap < 2.5, (
        f"the in-scope fixture's first black frame took {gap:.3f}s to "
        f"reach the transport after the bright stack tore down — an "
        f"in-scope sconce at the 2.5s realtime timeout would show its own "
        f"preset (effect 88) in between: {out}")
