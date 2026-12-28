"""THE QUIET REDARKEN — a night on a room SPECTRA already holds, with the
engine live, measures with the engine dark and goes back to the house's
current mode on every way out (HOUS-319-1).

THE BUG THIS PROVES WAS REAL AND IS NOW FIXED: a room SPECTRA holds the
ordinary way — through a handover, the executor live, a house mode
driving — passed the ownership gate every night and then refused at
`calibration_runs._engine_live()`, regardless of music. Section 1 proves
this exact case end to end, against the REAL calibration chain
(`night_run` -> `night_calibration` -> `calibration_runs` -> `capture_runs`
-> `room_mapping`), reusing `tests/test_night_calibration.py`'s own
scaffold.

OPTION 3 (HOUS-319-5/6/7/8, round 4): `night_held_dark.darken()`/
`.restore()` no longer tear a live stack down at all — they call the REAL
`engine.go_dark()`/`go_live()` and operate on `live_host.live.host`
directly (an in-memory effect swap plus a scoped output suspension), with
no live stack built at all where the test does not need one (sections 1-3
below never build one; `engine.go_dark()`/`go_live()` alone answer the
question those sections ask) and a REAL `fx.headless`-built `FxHost` with
`DummyDevice`s where it does (section 4, the option-3 build conditions)."""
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

pytestmark = pytest.mark.usefixtures("evening_planned_end")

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
def _reset_night_held_dark():
    """Option 3's own in-process bookkeeping (`_active`, `_redarken_run_id`)
    and the output layer's suspension/flush-tracking state are process-wide
    globals too — reset between tests exactly like the engine above."""
    yield
    night_held_dark._active = None
    night_held_dark._redarken_run_id = None
    from fx import device_output
    device_output.suspend(False)
    device_output.clear_flush_tracking()
    device_output.clear_withheld()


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


def _live_engine():
    """Simulate the ordinary handover HOUS-293-7 describes: SPECTRA holds
    the room, the executor is live (facade), a house mode is driving. The
    SAME two calls `SpectraSide.activate()` makes for its non-quiet half
    — `engine.go_live()` real, so "engine live" here means exactly what
    it means in production. No live stack is built: sections 1-3 below
    never need `live_host.live.host` to be anything but `None` — option
    3's own `darken()`/`restore()` are written to no-op safely on every
    step that would otherwise touch a host (nothing to black out, nothing
    to confirm, vacuously True), which is itself part of what this file
    proves (a redarken on a room with no live stack still clears the
    `_engine_live()` gate)."""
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


def test_the_darken_threads_the_nights_scope_through(monkeypatch):
    """ITEM 2 (round 2) / ITEM C (round 3): a quiet redarken's own black
    effect is narrowed to exactly the night's own declared scope — the
    SAME `take_scope.ScopeOutcome` `night_run.start()` already resolves
    from the declared items reaches `darken()` unchanged, and the result's
    own `.scope` carries it back."""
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
    assert night_held_dark.suspended_device_scope() == frozenset({"north-dev"})

    _run(night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                 run_id="run-scope-test"))
    # HOUS-319-10 item 1c: an EMPTY scope, not `None` — the redarken's
    # window stays open (so a stray whole-room hold cannot land in the gap
    # before this night's own terminal state is stamped) until something
    # calls `mark_night_terminal()`, which this test never does.
    assert night_held_dark.suspended_device_scope() == frozenset()
    night_held_dark.mark_night_terminal("run-scope-test")
    assert night_held_dark.suspended_device_scope() is None


def test_a_night_with_no_resolvable_scope_redarkens_the_whole_room(
        monkeypatch):
    """`scope=None` (an unresolvable declaration, or none given) is BY-
    REASON the whole room — `night_take.take_room`'s own fallback,
    unchanged by this revision: there is no scope to narrow against, so
    `.scope` reads `{}` and the output suspension's own scope reads
    `None` (whole room)."""
    _owner(lo.SPECTRA)
    _live_engine()

    result = _run(night_held_dark.darken("run-no-scope-test", scope=None))
    assert result.darkened is True
    assert result.scope == {}
    assert night_held_dark.suspended_device_scope() is None

    _run(night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                 run_id="run-no-scope-test"))


def test_the_preflight_says_the_held_room_would_redarken(monkeypatch):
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

    async def darken_then_stop(run_id, **kw):
        nr_mod._stop_mark = time.monotonic()
        nr_mod._stop_source = "sleep-ended"
        return await real_darken(run_id, **kw)

    monkeypatch.setattr(night_held_dark, "darken", darken_then_stop)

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


def test_two_restores_racing_only_one_wins(monkeypatch):
    """ITEM 5: `abort()` and `_finish()` both call `restore_held_room()`,
    in an order nothing guarantees, and `holding()` alone cannot stop both
    from reading True before either has acted. `restore()` now CLAIMS the
    snapshot via `clear_snapshot()`'s own return value before touching
    anything, so of two callers racing in, exactly one proceeds and the
    other is the same no-op an ordinary second call (a night that never
    redarkened) already returns."""
    _owner(lo.SPECTRA)
    _live_engine()

    _run(night_held_dark.darken("run-race-test", scope=None))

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
    assert engine.is_live_now() is True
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
    current` still `None`. Unaffected by option 3: `house.gate()`'s own
    standby stays global (the Admiral's correction), and this is the same
    snapshot-presence check as before."""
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
#
# A process crash takes the whole live stack down with it regardless of
# which redarken mechanism was running — option 3 changes nothing about
# recovery (see night_held_dark.py's own module docstring). Every test
# below is unchanged from before round 4.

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
    itself. Option 3 changes nothing here: a crash takes the whole live
    stack down with it, so cold start's own path is unaffected by which
    redarken mechanism had been running."""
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


# ── 4. OPTION 3'S OWN BUILD CONDITIONS, DRIVER-LEVEL (HOUS-319-7/8) ────────
#
# A real `fx.headless`-built `FxHost` with real `DummyDevice`s, started
# ONCE and never torn down — the whole point of option 3 being that there
# is no second (quiet) load to compare against. `night_held_dark.darken`/
# `.restore` operate on it exactly as they would on the real live stack
# (`live_host.live.host` is pointed at it for the duration of each test).

def _driver_env(tmp_path: Path) -> dict:
    """HOUS-372-3 item 3: every subprocess driver below builds its OWN
    `FxHost`, but never gets conftest's patched storage paths — `spectra.
    config`'s module-level constants (`NIGHT_RUNS_FILE`, `NIGHT_REDARKEN_
    FILE`, ...) read `SPECTRA_STORAGE_DIR` once at import time, so setting
    it in this subprocess's OWN environment is the only way to keep a
    `save_night()` or a redarken snapshot from landing in THIS CHECKOUT'S
    `storage/spectra/` — a real write into the live night record if this
    ever ran there, and a file three parallel workers would otherwise
    share and trip over each other on (`-n 3`)."""
    import os
    env = dict(os.environ)
    env["SPECTRA_STORAGE_DIR"] = str(tmp_path / "spectra-storage")
    return env


def _two_fixture_config(config_dir: Path, *, in_scope_level=1.0) -> None:
    """`north` is the night's declared (in-scope) carrier; `south` is an
    ordinary out-of-scope fixture the house mode is also lighting, at
    `in_scope_level`'s own brightness on `north` and full on `south` — the
    same shape as the live sconces HOUS-319-3 measured."""
    config_dir.mkdir(parents=True, exist_ok=True)

    def effect(level):
        return {"type": "singleColor",
                "config": {"color": "#ffffff", "brightness": level,
                           "background_brightness": level}}

    def device(did, pixels):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": pixels}}

    def virtual(vid, level):
        eff = effect(level)
        return {
            "id": vid, "is_device": vid, "auto_generated": False,
            "config": {"name": vid, "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.0},
            "segments": [[vid, 0, 7, False, 0]], "active": True,
            "effect": eff, "effects": {"singleColor": eff},
            "last_effect": "singleColor",
        }

    config = {
        "configuration_version": "2.3.6",
        "devices": [device("north", 8), device("south", 8)],
        "virtuals": [virtual("north", in_scope_level), virtual("south", 1.0)],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


_CONDITION_DRIVER_PREAMBLE = r'''
import asyncio, json, os, sys, time
import numpy as np
sys.path.insert(0, os.getcwd())
from fx import headless, light_ownership
from fx.devices.dummy import DummyDevice
from fx.host import FxHost

config_dir = %(config_dir)r
ownership_file = %(ownership_file)r

light_ownership.OWNERSHIP_FILE = __import__("pathlib").Path(ownership_file)
light_ownership._save(light_ownership.OwnershipRecord(
    owner=light_ownership.SPECTRA))

FRAMES = {"north": [], "south": []}

def _record(self, data):
    arr = np.asarray(data)
    if self.id in FRAMES:
        FRAMES[self.id].append(float(arr.max()) if arr.size else 0.0)

DummyDevice.flush = _record
'''


_CONDITIONS_1_2_5_6_DRIVER = _CONDITION_DRIVER_PREAMBLE + r'''
async def main():
    headless.silence_audio()
    from spectra.services import engine, night_held_dark, take_scope
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    config_path = os.path.join(config_dir, "config.json")
    before_bytes = open(config_path, "rb").read()
    before_mtime = os.stat(config_path).st_mtime_ns

    await asyncio.sleep(0.3)
    south_before = list(FRAMES["south"])

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                             carriers=["north"],
                             excluded_device_ids={"south"}),
        reason="declared items name only the north carrier")

    FRAMES["north"].clear(); FRAMES["south"].clear()
    darkened = await night_held_dark.darken("driver-test", scope=scope)
    # north must be black once darken() has returned. The render thread can
    # still be handing over a lit frame while darken() is running.
    FRAMES["north"].clear()
    await asyncio.sleep(0.3)
    north_during = list(FRAMES["north"])
    south_during = list(FRAMES["south"])

    restored = await night_held_dark.restore(
        why=night_held_dark.WHY_FINISHED, run_id="driver-test")
    await asyncio.sleep(0.3)
    south_after = list(FRAMES["south"])

    after_bytes = open(config_path, "rb").read()
    after_mtime = os.stat(config_path).st_mtime_ns

    result = {
        "darkened": darkened.darkened,
        "restored": restored.restored,
        "verified": restored.verified,
        "engine_live_during": None,  # filled below
        "north_during_max": max(north_during, default=None),
        "north_during_count": len(north_during),
        "south_before_max": max(south_before, default=None),
        "south_during_max": max(south_during, default=None),
        "south_during_count": len(south_during),
        "south_after_max": max(south_after, default=None),
        "config_bytes_equal": before_bytes == after_bytes,
        "config_mtime_equal": before_mtime == after_mtime,
    }
    await host.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_option3_never_touches_an_out_of_scope_fixture(tmp_path):
    """CONDITION 1: the out-of-scope fixture (`south`) keeps streaming its
    ordinary content, at its ordinary level, for the whole redarken — not
    suspended, not blacked, not stopped — because option 3 never touches
    anything outside the night's own scope at all. CONDITION 2: nothing
    this does ever reaches `config.json` — not its bytes, not even its
    mtime, across a full darken/restore cycle."""
    _two_fixture_config(tmp_path / "fx")
    script = _CONDITIONS_1_2_5_6_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["darkened"] is True, out
    assert out["restored"] is True, out
    assert out["verified"] is True, out

    # THE IN-SCOPE FIXTURE: goes, and stays, black during the redarken.
    assert out["north_during_count"] > 0, out
    assert out["north_during_max"] == 0.0, (
        f"the in-scope fixture was not driven black: {out}")

    # THE OUT-OF-SCOPE FIXTURE: never stops, never changes level, the
    # whole way through — before, during AND after the redarken.
    assert out["south_before_max"] == pytest.approx(255.0), out
    assert out["south_during_count"] > 0, (
        f"an out-of-scope fixture received no frames at all during the "
        f"redarken — it must never be touched at all under option 3: {out}")
    assert out["south_during_max"] == pytest.approx(255.0), (
        f"an out-of-scope fixture's level changed during the redarken: {out}")
    assert out["south_after_max"] == pytest.approx(255.0), out

    # CONDITION 2: the in-memory black-effect swap never reaches disk.
    assert out["config_bytes_equal"] is True, (
        f"the stored fx config changed across a redarkened night: {out}")
    assert out["config_mtime_equal"] is True, (
        f"something wrote config.json during the redarken even though its "
        f"bytes read the same after: {out}")


_CRASH_MID_NIGHT_DRIVER = _CONDITION_DRIVER_PREAMBLE + r'''
async def main():
    headless.silence_audio()
    from spectra.services import engine, night_held_dark, take_scope
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    config_path = os.path.join(config_dir, "config.json")
    before_bytes = open(config_path, "rb").read()

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                             carriers=["north"],
                             excluded_device_ids={"south"}),
        reason="declared items name only the north carrier")
    await night_held_dark.darken("driver-crash-test", scope=scope)

    # SIMULATE A CRASH: tear this process's OWN stack down WITHOUT calling
    # restore() — never writing anything — then a cold load of the SAME
    # config, exactly what a real crash-then-restart does.
    await host.shutdown()
    engine.go_dark()
    night_held_dark._active = None

    cold = FxHost(config_dir, live_grant=grant)
    await cold.start(blackout=False)

    after_bytes = open(config_path, "rb").read()
    north_effect = cold.virtuals.get("north").active_effect
    result = {
        "before_bytes_equal_after": before_bytes == after_bytes,
        "recovered_effect_is_black": (
            north_effect is not None
            and north_effect.config.get("brightness") == 0.0),
        "recovered_effect_brightness": (
            north_effect.config.get("brightness")
            if north_effect is not None else None),
    }
    await cold.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_a_crash_mid_night_recovers_the_pre_night_effect_never_black(
        tmp_path):
    """CONDITION 2's own sharpest form: a crash between `darken()` and
    `restore()` — the in-memory black effect is simply gone with the
    process, and a cold load of the SAME, UNTOUCHED config brings the
    in-scope virtual back on its PRE-night effect, never black. This is
    what makes "a crash mid-night can never bring the room back black"
    true under option 3."""
    _two_fixture_config(tmp_path / "fx")
    script = _CRASH_MID_NIGHT_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["before_bytes_equal_after"] is True, out
    assert out["recovered_effect_is_black"] is False, (
        f"cold start recovered a BLACK effect after a mid-night crash: {out}")
    assert out["recovered_effect_brightness"] == pytest.approx(1.0), out


_TIMEOUT_REFUSAL_DRIVER = _CONDITION_DRIVER_PREAMBLE + r'''
async def main():
    headless.silence_audio()
    from spectra.services import engine, night_held_dark, take_scope
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor
    from fx import device_output

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    # NEVER CONFIRM ZERO: a device whose flushed frame always reads
    # non-zero, no matter what effect is actually driving it — the
    # confirmation hook this device feeds must time out rather than
    # measure against it.
    real_apply = device_output.apply
    def lying_apply(device_id, frame):
        out = real_apply(device_id, frame)
        if device_id == "north":
            device_output._last_flush_zero[device_id] = False
        return out
    device_output.apply = lying_apply

    night_held_dark.BLACK_FRAME_TIMEOUT_S = 0.3
    night_held_dark.BLACK_FRAME_POLL_S = 0.02

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                             carriers=["north"],
                             excluded_device_ids={"south"}),
        reason="declared items name only the north carrier")
    result_obj = await night_held_dark.darken("driver-timeout-test",
                                               scope=scope)

    result = {
        "darkened": result_obj.darkened,
        "refusal": result_obj.refusal,
        "engine_live_after_refusal": engine.is_live_now(),
        "holding_after_refusal": night_held_dark.holding(),
    }
    await host.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_darken_refuses_the_night_on_an_unconfirmed_black_frame(tmp_path):
    """CONDITION 5: `darken()` waits for every in-scope device's own last
    flushed frame to confirm zero before returning — on a device that
    never confirms, within the time limit, it refuses the night (room
    given straight back, engine live, nothing measured) rather than
    proceeding to measure against a frame nobody confirmed went to
    zero."""
    _two_fixture_config(tmp_path / "fx")
    script = _TIMEOUT_REFUSAL_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["darkened"] is False, out
    assert out["refusal"] == "redarken_failed", out
    assert out["engine_live_after_refusal"] is True, (
        f"a refused darken left the engine dark: {out}")
    assert out["holding_after_refusal"] is False, (
        f"a refused darken left the snapshot behind: {out}")


_CONDITION_7_DRIVER = _CONDITION_DRIVER_PREAMBLE + r'''
async def main():
    headless.silence_audio()
    from spectra.services import engine, night_held_dark, take_scope, night_power
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor
    from fx import device_output

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                             carriers=["north"],
                             excluded_device_ids={"south"}),
        reason="declared items name only the north carrier")
    await night_held_dark.darken("driver-condition7-test", scope=scope)

    # night_power.owned()'s own restore calls this for every fixture it
    # is about to power back off — simulate that one call directly,
    # against a device actually in the redarken's own in-scope set.
    # `is_withheld()` reads False for an IN-SCOPE device while the output
    # layer is suspended for it (`fx/device_output.py`'s own rule: "a
    # capture must see every fixture it drives") — "north" is in scope
    # and this redarken IS suspended throughout, so the membership check
    # against the raw `withheld()` record, not `is_withheld()`, is what
    # proves the mark landed mid-redarken.
    acted = await night_held_dark.quiesce_in_scope_device_before_power_off(
        "north")

    # AN OUT-OF-SCOPE DEVICE: the same call is a no-op.
    acted_south = await night_held_dark.quiesce_in_scope_device_before_power_off(
        "south")

    result = {"acted": acted,
              "withheld_after": "north" in device_output.withheld(),
              "acted_out_of_scope": acted_south,
              "withheld_out_of_scope": "south" in device_output.withheld()}
    await night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                  run_id="driver-condition7-test")
    result["withheld_after_restore"] = device_output.is_withheld("north")
    await host.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_quiesce_before_power_off_withholds_only_the_in_scope_device(
        tmp_path):
    """CONDITION 7 (HOUS-319-8): the ONE place a stream-stop is still
    needed under option 3 — an in-scope fixture the mode means to power
    off gets withheld (no stream at all) before `night_power`'s own
    power-off write, and stays withheld through `restore()` (never lifted
    with the rest), so the restored live effect can never reach it in the
    gap before the house layer's own mode-off withholding takes over. A
    no-op for an out-of-scope device."""
    _two_fixture_config(tmp_path / "fx")
    script = _CONDITION_7_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["acted"] is True, out
    assert out["withheld_after"] is True, out
    assert out["acted_out_of_scope"] is False, out
    assert out["withheld_out_of_scope"] is False, out
    assert out["withheld_after_restore"] is True, (
        f"the in-scope mode-off device was un-withheld by restore() — a "
        f"window where its restored live effect could reach it: {out}")


def test_night_power_calls_the_quiesce_hook_before_the_power_off_write():
    """The wiring itself, at the unit level (no live stack, no real WLED):
    `night_power.owned()`'s own restore calls `night_held_dark.
    quiesce_in_scope_device_before_power_off` for every fixture it is
    about to power back off, strictly BEFORE the power-off write."""
    calls = []

    class _FakeHelper:
        def __init__(self):
            self.state = False

        async def get_power_state(self):
            return self.state

        async def set_power_state(self, on):
            calls.append(("power", on))
            self.state = on

    class _FakeWledDevice:
        id = "north"
        type = "wled"
        wled = _FakeHelper()

    import spectra.services.night_power as night_power

    async def fake_quiesce(device_id):
        calls.append(("quiesce", device_id))
        return True

    import spectra.services.night_held_dark as nhd
    original = nhd.quiesce_in_scope_device_before_power_off
    nhd.quiesce_in_scope_device_before_power_off = fake_quiesce
    try:
        async def drive():
            async with night_power.owned([_FakeWledDevice()]):
                pass
        asyncio.run(drive())
    finally:
        nhd.quiesce_in_scope_device_before_power_off = original

    kinds = [c[0] for c in calls]
    assert "quiesce" in kinds, calls
    # The FIRST "power" call is the capture's own power-ON (before the
    # body); the LAST is the restore's power-OFF — the one the quiesce
    # hook must land ahead of.
    power_off_index = len(kinds) - 1 - kinds[::-1].index("power")
    assert kinds.index("quiesce") < power_off_index, (
        f"the quiesce hook must run BEFORE the power-off write: {calls}")


# ── 5. HOUS-319-10: THE SCOPED HOLD MUST NOT WIDEN TO THE WHOLE ROOM ───────
#
# House's review of PR 583 at c246d5fb: `show_output.tick()` — not
# `darken()`/`restore()`'s own direct `device_output.suspend()` calls —
# decides what the output layer actually does on every supervisor pass,
# and until this fix it fell back to the WHOLE-ROOM hold (every device
# suspended, `is_withheld()` short-circuited False for everyone, raw
# frames pass straight through) at three moments: during the night's own
# capture (`capture_runs.current_run()` ranked above the redarken),
# during `darken()`'s own black-frame wait (`_active` not set yet), and
# after `restore()` before the night's own terminal state lands
# (`night_run.current` still non-terminal). These tests drive
# `show_output.tick()` itself, across all three windows plus a plain
# capture, against a REAL `FxHost` — the shape `test_option3_never_
# touches_an_out_of_scope_fixture` above does NOT: it never ticks the
# supervisor and never holds `capture_runs`' own lock, so it cannot see
# this bug at all.

def _scope_leak_config(config_dir: Path) -> None:
    """`north` is the night's in-scope carrier; `south_off` and
    `south_dim` are out-of-scope fixtures the house layer has already put
    somewhere else entirely — withheld (a mode-off fixture) and dimmed to
    a base level under 1 — before the night ever starts."""
    config_dir.mkdir(parents=True, exist_ok=True)

    def effect():
        return {"type": "singleColor",
                "config": {"color": "#ffffff", "brightness": 1.0,
                           "background_brightness": 1.0}}

    def device(did, pixels):
        return {"id": did, "type": "dummy",
                "config": {"name": did, "pixel_count": pixels}}

    def virtual(vid):
        eff = effect()
        return {
            "id": vid, "is_device": vid, "auto_generated": False,
            "config": {"name": vid, "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.0},
            "segments": [[vid, 0, 7, False, 0]], "active": True,
            "effect": eff, "effects": {"singleColor": eff},
            "last_effect": "singleColor",
        }

    config = {
        "configuration_version": "2.3.6",
        "devices": [device("north", 8), device("south_off", 8),
                   device("south_dim", 8)],
        "virtuals": [virtual("north"), virtual("south_off"),
                    virtual("south_dim")],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


_SCOPE_LEAK_DRIVER = _CONDITION_DRIVER_PREAMBLE.replace(
    'FRAMES = {"north": [], "south": []}',
    'FRAMES = {"north": [], "south_off": [], "south_dim": []}') + r'''
async def main():
    headless.silence_audio()
    from spectra.services import (engine, night_held_dark, take_scope,
                                  night_run, show_output, capture_runs)
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor
    from fx import device_output

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    # THE HOUSE LAYER'S OWN TREATMENT, PUSHED BEFORE THE NIGHT STARTS —
    # exactly what house.py's own supervisor would already have in force:
    # south_off withheld (a mode-off fixture), south_dim at a base level
    # under 1 (the house mode's own resting dim).
    device_output.set_withheld({"south_off": "house mode has it off"})
    show_output.set_base({"south_dim": 0.4}, {})
    await asyncio.sleep(0.1)
    # DISCARD EVERY FRAME RENDERED BEFORE THE BASE LEVEL TOOK EFFECT — the
    # render loop started with `host.start()`, ahead of the `set_base()`
    # call above, so the frame log already holds some full-brightness
    # history that has nothing to do with this test's own "before" window.
    FRAMES["south_off"].clear(); FRAMES["south_dim"].clear(); FRAMES["north"].clear()

    ticking = True
    async def supervisor():
        while ticking:
            show_output.tick()
            await asyncio.sleep(0.02)
    sup_task = asyncio.create_task(supervisor())

    async def snap():
        await asyncio.sleep(0.15)
        return {"off_frames": len(FRAMES["south_off"]),
                "dim_peak": max(FRAMES["south_dim"], default=None)}

    try:
        before = await snap()
        FRAMES["south_off"].clear(); FRAMES["south_dim"].clear(); FRAMES["north"].clear()

        scope = take_scope.ScopeOutcome(
            take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                                 carriers=["north"],
                                 excluded_device_ids={"south_off", "south_dim"}),
            reason="declared items name only the north carrier")

        # (b) DURING darken()'s OWN BLACK-FRAME WAIT: the supervisor keeps
        # ticking concurrently while darken() awaits _await_black() inside it.
        darkened = await night_held_dark.darken("driver-leak-test", scope=scope)
        during_darken = await snap()

        # (a) DURING THE NIGHT'S OWN CAPTURE: hold capture_runs' own lock,
        # exactly as capture_queue.run_queue/calibration_runs do.
        async with capture_runs._run_lock:
            capture_runs._begin("map", "driver", "room", "room")
            during_capture = await snap()

        restored = await night_held_dark.restore(
            why=night_held_dark.WHY_FINISHED, run_id="driver-leak-test")

        # (c) AFTER restore(), BEFORE THE NIGHT'S OWN TERMINAL STATE: fake a
        # still-running NightRun exactly as night_run.start() leaves one
        # until _finish()/abort() stamps it done. `mark_night_terminal`
        # does not exist on c246d5fb — guarded so a run against that
        # commit reports this window's own real frame leak instead of an
        # AttributeError, and never leaves a non-daemon render thread
        # running past the process exit (the un-joined `sup_task` /
        # un-shut-down `host` that an uncaught exception here would leave
        # behind hang the whole subprocess well past its own timeout).
        from dataclasses import dataclass
        @dataclass
        class _FakeRun:
            id: str
            state: str
        night_run.current = _FakeRun(id="driver-leak-test", state=night_run.STATE_RUNNING)
        during_gap = await snap()
        if hasattr(night_held_dark, "mark_night_terminal"):
            night_held_dark.mark_night_terminal("driver-leak-test")
        night_run.current = None
        after_terminal = await snap()

        # (d) AN ABORT WHOSE OWN CAPTURE OUTLASTS THE GRACE (HOUS-319-11
        # item 1): a fresh redarken, a fresh `night_run.abort()` call with
        # a short grace, and `capture_runs`' own "running" flag held PAST
        # that grace — exactly the long-exposure case House named. Before
        # the fix, `abort()` stamps `mark_night_terminal()` regardless of
        # whether the capture landed, closing the window the instant the
        # grace timer runs out even though the capture (and its hold on
        # `capture_runs.current_run()`) is still in flight; the window
        # must instead stay open — south_off/south_dim stay protected —
        # until the capture actually clears that flag.
        darkened2 = await night_held_dark.darken(
            "driver-leak-test-abort", scope=scope)
        # The REAL `NightRun` dataclass, not the gap test's lightweight
        # `_FakeRun` above — `abort()` runs it all the way through
        # `give_room_back`/`restore_held_room`/`close_night_window`,
        # which read fields (`.redarken`, `.take`, ...) `_FakeRun` does
        # not have.
        night_run.current = night_run.NightRun(
            id="driver-leak-test-abort", state=night_run.STATE_RUNNING)
        # HOLD `capture_runs._run_lock` for real — `running()` only ever
        # reads `_running` while the lock itself is locked (its own
        # docstring: "What is holding the run lock right now"), so a bare
        # `_begin()` with no lock held would make `running()` read None at
        # once and never actually exercise the grace-exceeded case.
        async with capture_runs._run_lock:
            capture_runs._begin("map", "driver", "room", "room")
            abort_task = asyncio.create_task(
                night_run.abort({"event": "driver-test-abort"},
                                grace_s=0.05))
            # Well past the 0.05s grace, with the capture's own lock
            # still held — the long-exposure case itself.
            await asyncio.sleep(0.3)
            during_abort_grace_exceeded = await snap()
            window_open_past_grace = (
                night_held_dark.is_redarken_window_active())
        abort_result = await abort_task
        after_abort_landed = bool(abort_result.get("run_landed_itself"))
        night_run.current = None
        await asyncio.sleep(0.15)
        after_abort = await snap()
    finally:
        ticking = False
        await sup_task
        await host.shutdown()

    return {
        "darkened": darkened.darkened, "restored": restored.restored,
        "before": before, "during_darken": during_darken,
        "during_capture": during_capture, "during_gap": during_gap,
        "after_terminal": after_terminal,
        "darkened2": darkened2.darkened,
        "during_abort_grace_exceeded": during_abort_grace_exceeded,
        "window_open_past_grace": window_open_past_grace,
        "after_abort_landed": after_abort_landed,
        "after_abort": after_abort,
    }

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def test_the_scoped_hold_never_widens_to_the_whole_room_across_a_night(
        tmp_path):
    """HOUS-319-10 item 1/2: an out-of-scope withheld fixture gets NO
    frame, and an out-of-scope dimmed fixture's flushed peak never jumps
    off its own base level, at every one of the three moments the review
    named: during `darken()`'s own black-frame wait (1b), during the
    night's own capture holding `capture_runs._run_lock` (1a), and in the
    gap after `restore()` before the night's own terminal state lands
    (1c) — all driven through the REAL `show_output.tick()`, which is what
    actually decides the output layer's suspension on every pass, not
    `darken()`/`restore()`'s own direct calls alone.

    FAILS ON c246d5fb: before HOUS-319-10's fix, each of those three
    windows reads `night_held_dark`'s own narrow scope as inapplicable
    (ranked below a camera run, or unset before `_active` lands, or
    expired the instant `restore()` clears the snapshot) and falls back
    to the whole-room hold, under which `south_off` gets frames again and
    `south_dim`'s level scaling is skipped entirely (raw, un-scaled
    frames).

    HOUS-319-11 item 1 adds a fourth window: an `abort()` whose own
    capture outlasts the short grace `abort()` waits for it to land. FAILS
    ON b790ff7b: `abort()` stamped `mark_night_terminal()` unconditionally
    once the grace ran out, closing the redarken window while
    `capture_runs`' own "running" flag was still set — `south_off`/
    `south_dim` leak exactly as in the other three windows, at the moment
    someone got up."""
    _scope_leak_config(tmp_path / "fx")
    script = _SCOPE_LEAK_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["darkened"] is True, out
    assert out["restored"] is True, out
    assert out["darkened2"] is True, out

    base_peak = out["before"]["dim_peak"]
    assert base_peak is not None and base_peak < 255.0, (
        f"south_dim's base level was not actually below full: {out}")

    for window in ("during_darken", "during_capture", "during_gap"):
        w = out[window]
        assert w["off_frames"] == 0, (
            f"south_off (withheld, out of scope) received frames during "
            f"{window} — the whole-room hold leaked in: {out}")
        assert w["dim_peak"] == pytest.approx(base_peak, abs=1.0), (
            f"south_dim (out of scope, dimmed) jumped off its own base "
            f"level during {window} — a raw, un-suspended frame got "
            f"through: {out}")

    after = out["after_terminal"]
    assert after["off_frames"] == 0, (
        f"south_off received frames after the night's terminal state "
        f"landed: {out}")
    assert after["dim_peak"] == pytest.approx(base_peak, abs=1.0), out

    # (d) HOUS-319-11 item 1 — an abort whose own capture outlasts the
    # grace. The capture never actually "landed" within the grace, so
    # `run_landed_itself` must read False, and the redarken window must
    # still have been open (and the fixtures protected) while the capture
    # flag was still set, past the grace deadline.
    assert out["after_abort_landed"] is False, (
        f"the capture should not have landed within the short grace: {out}")
    assert out["window_open_past_grace"] is True, (
        f"the redarken window closed while the capture was still in "
        f"flight, past abort()'s own grace: {out}")
    grace_window = out["during_abort_grace_exceeded"]
    assert grace_window["off_frames"] == 0, (
        f"south_off received frames during an abort whose capture "
        f"outlasted the grace — the window closed too early: {out}")
    assert grace_window["dim_peak"] == pytest.approx(base_peak, abs=1.0), (
        f"south_dim jumped off its own base level during an abort whose "
        f"capture outlasted the grace: {out}")
    after_abort = out["after_abort"]
    assert after_abort["off_frames"] == 0, (
        f"south_off received frames after the abort's own capture "
        f"finally cleared and the window closed: {out}")
    assert after_abort["dim_peak"] == pytest.approx(base_peak, abs=1.0), out


def test_redarken_never_touches_a_lent_fixtures_record(monkeypatch):
    """HOUS-319-10 item 2, the lent-strip setup: `house_fixtures.
    lend_reasons()` is house_fixtures' own fact, never written or read by
    `night_held_dark` at all — a fixture lent before a redarkened night
    stays lent, unchanged, all the way through, with no live stack and no
    capture needed to show it (this is a fact about which modules this
    file ever imports, not something that depends on a tick racing a
    capture the way the frame-level checks above do)."""
    from spectra.models.house_mode import FixtureOverride
    from spectra.services import house_fixtures, house_store

    _owner(lo.SPECTRA)
    _live_engine()

    st = house_store.state()
    st.fixtures["south-lent-dev"] = FixtureOverride(lent_to="hyperion-test")
    house_store.save_state()
    before = house_fixtures.lend_reasons()
    assert before.get("south-lent-dev") == "lent to hyperion-test", before

    scope = take_scope.ScopeOutcome(
        take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north-dev"},
                             carriers=["north"],
                             excluded_device_ids={"south-lent-dev"}),
        reason="declared items name only the north carrier")
    _run(night_held_dark.darken("run-lend-test", scope=scope))
    during = house_fixtures.lend_reasons()
    assert during.get("south-lent-dev") == "lent to hyperion-test", during

    _run(night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                 run_id="run-lend-test"))
    after = house_fixtures.lend_reasons()
    assert after.get("south-lent-dev") == "lent to hyperion-test", after


# ── 6. HOUS-319-10 item 3: condition 7's stream stop must stick ───────────

class _RequestLogWled:
    """A fake `.wled` helper that logs every call into a SHARED list, so a
    test can read the real ORDER `release_realtime()` and a power-off
    write land in, the same shape a live WLED request log would show."""
    def __init__(self, log: list) -> None:
        self._log = log

    async def release_realtime(self) -> None:
        self._log.append(("release_realtime",))

    async def set_power_state(self, on: bool) -> None:
        self._log.append(("power", on))


def test_quiesce_stops_the_stream_before_any_further_frame_reaches_it(
        tmp_path):
    """HOUS-319-10 item 3: `quiesce_in_scope_device_before_power_off()`
    marking a device withheld was not enough on its own — the device was
    STILL in the redarken's own suspended scope, so `is_withheld()` kept
    reading False for it and the very next render frame re-entered its
    realtime path, undoing the `release_realtime()` call. This drives a
    REAL `FxHost` with a real render loop and checks, at the TRANSPORT
    (`DummyDevice.flush()`'s own frame log): no frame reaches the device
    after `quiesce...()` returns, ever again this night, and the fake
    WLED request log shows `release_realtime` landing before the power-off
    write.

    HOUS-319-11 item 2: the original `frames_after_restore` check read the
    frame log right after `restore()` returned, with no render time and no
    supervisor tick in between — too early to ever see a re-entered frame
    even on a broken build. A real background `show_output.tick()`
    supervisor now runs throughout, and the post-restore window is given
    several ticks' worth of wall time BOTH before and after
    `mark_night_terminal()` lands (the same post-restore gap round 2's own
    scoped-hold test exercises), so a frame that slipped back in during
    either half of that gap would actually be caught."""
    _two_fixture_config(tmp_path / "fx")
    script = _CONDITION_DRIVER_PREAMBLE + r'''
async def main():
    headless.silence_audio()
    from spectra.services import (engine, night_held_dark, take_scope,
                                  night_run, show_output)
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor
    from fx import device_output

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    REQUESTS = []

    class _FakeWled:
        async def release_realtime(self):
            REQUESTS.append(("release_realtime",))
        async def set_power_state(self, on):
            REQUESTS.append(("power", on))

    host.devices.get("north").wled = _FakeWled()

    ticking = True
    async def supervisor():
        while ticking:
            show_output.tick()
            await asyncio.sleep(0.02)
    sup_task = asyncio.create_task(supervisor())

    try:
        scope = take_scope.ScopeOutcome(
            take_scope.TakeScope(virtual_ids={"north"}, device_ids={"north"},
                                 carriers=["north"],
                                 excluded_device_ids={"south"}),
            reason="declared items name only the north carrier")
        await night_held_dark.darken("driver-condition7-transport",
                                     scope=scope)
        await asyncio.sleep(0.2)

        acted = await night_held_dark.quiesce_in_scope_device_before_power_off(
            "north")
        FRAMES["north"].clear()
        await asyncio.sleep(0.3)
        frames_after_quiesce = len(FRAMES["north"])

        # THE POWER-OFF WRITE ITSELF, simulated directly (night_power.py's
        # own unit test already proves the WIRING calls the quiesce hook
        # first; this proves the STREAM actually stays stopped once it
        # does).
        await host.devices.get("north").wled.set_power_state(False)

        await night_held_dark.restore(why=night_held_dark.WHY_FINISHED,
                                      run_id="driver-condition7-transport")
        FRAMES["north"].clear()
        # THE POST-restore() GAP, BEFORE THE NIGHT'S TERMINAL STATE —
        # `_redarken_run_id` still names this run, so the real
        # `show_output.tick()` supervisor is running against the exact
        # window HOUS-319-10/11 care about, not a snapshot taken before
        # it ever gets a tick.
        await asyncio.sleep(0.15)
        frames_during_post_restore_gap = len(FRAMES["north"])

        from dataclasses import dataclass
        @dataclass
        class _FakeRun:
            id: str
            state: str
        night_run.current = _FakeRun(id="driver-condition7-transport",
                                     state=night_run.STATE_RUNNING)
        night_held_dark.mark_night_terminal("driver-condition7-transport")
        night_run.current = None
        await asyncio.sleep(0.15)
        frames_after_terminal = len(FRAMES["north"])
    finally:
        ticking = False
        await sup_task

    result = {"acted": acted, "requests": REQUESTS,
              "frames_after_quiesce": frames_after_quiesce,
              "frames_during_post_restore_gap": frames_during_post_restore_gap,
              "frames_after_terminal": frames_after_terminal}
    await host.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''
    script = script % {"config_dir": str(tmp_path / "fx"),
                       "ownership_file": str(tmp_path / "ownership.json")}
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=_driver_env(tmp_path),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])

    assert out["acted"] is True, out
    assert out["frames_after_quiesce"] == 0, (
        f"a frame reached the device after it was quiesced, ahead of its "
        f"power-off — this is the re-entry condition 7 was built to "
        f"prevent: {out}")
    assert out["frames_during_post_restore_gap"] == 0, (
        f"the quiesced device received a frame during the post-restore "
        f"gap, before the night's own terminal state landed — it must "
        f"stay withheld until the house layer's own mode-off withholding "
        f"takes it over: {out}")
    assert out["frames_after_terminal"] == 0, (
        f"the quiesced device received a frame after the night's own "
        f"terminal state landed: {out}")

    kinds = [r[0] for r in out["requests"]]
    assert kinds == ["release_realtime", "power"], (
        f"release_realtime must land strictly before the power-off "
        f"write: {out['requests']}")


# ─────────────────────────────────────────────────────────────────────────
# HOUS-372-3: the tv-backlight/tv-mapper/two-sconces layout — a device's
# active driver and a scope-named carrier are not the same virtual. Items 1
# and 2 both need this exact shape: three virtuals (a TV backlight, two
# kitchen sconces) stored `active: false` with their own effect, all three
# actually driven right now by a FOURTH, active carrier (`tv-mapper`) whose
# own segments span all three devices — the live config HOUS-372-3's own
# review read off the house just before this fix (tv-backlight,
# sconce-kitchen-left, sconce-kitchen-right: active false under an active
# tv-mapper).

def _tv_mapper_config(config_dir: Path) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)

    def black():
        return {"type": "singleColor",
                "config": {"color": "#000000", "brightness": 0.0,
                           "background_brightness": 0.0}}

    def blue():
        return {"type": "singleColor",
                "config": {"color": "#0000ff", "brightness": 1.0,
                           "background_brightness": 1.0}}

    def device(did):
        return {"id": did, "type": "dummy", "config": {"name": did, "pixel_count": 8}}

    def leaf(vid):
        eff = black()
        return {
            "id": vid, "is_device": vid, "auto_generated": False,
            "config": {"name": vid, "mapping": "span", "rows": 1,
                       "transition_mode": "Add", "transition_time": 0.0},
            "segments": [[vid, 0, 7, False, 0]], "active": False,
            "effect": eff, "effects": {"singleColor": eff},
            "last_effect": "singleColor",
        }

    leaves = ["tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right"]
    eff = blue()
    mapper = {
        "id": "tv-mapper", "is_device": False, "auto_generated": False,
        "config": {"name": "tv-mapper", "mapping": "copy", "rows": 1,
                   "transition_mode": "Add", "transition_time": 0.0},
        "segments": [[d, 0, 7, False, 0] for d in leaves], "active": True,
        "effect": eff, "effects": {"singleColor": eff},
        "last_effect": "singleColor",
    }
    config = {
        "configuration_version": "2.3.6",
        "devices": [device(d) for d in leaves],
        "virtuals": [leaf(v) for v in leaves] + [mapper],
        "audio": {}, "scenes": {}, "user_presets": {},
    }
    (config_dir / "config.json").write_text(json.dumps(config))


_CARRIER_DRIVEN_ELSEWHERE_DRIVER = _CONDITION_DRIVER_PREAMBLE + r'''
import os
carriers = %(carriers)r

async def main():
    headless.silence_audio()
    from spectra.services import engine, night_held_dark, take_scope
    from spectra.services.live_host import live
    from spectra.services.fx_executor import FacadeExecutor

    grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
    host = FxHost(config_dir, live_grant=grant)
    await host.start(blackout=False)
    live.host = host
    engine.go_live(FacadeExecutor(), grant)

    def state():
        out = {}
        for vid in ("tv-backlight", "tv-mapper",
                    "sconce-kitchen-left", "sconce-kitchen-right"):
            v = host.virtuals.get(vid)
            eff = v.active_effect
            out[vid] = {"active": bool(v.active),
                       "effect_type": eff.type if eff else None,
                       "brightness": (eff.config.get("brightness")
                                     if eff else None)}
        return out

    before = state()

    virtuals_cfg = {v["id"]: v for v in
                    json.load(open(os.path.join(config_dir, "config.json")))["virtuals"]}
    scope = take_scope.scope_for_carriers(carriers, virtuals_cfg)
    scope_outcome = take_scope.ScopeOutcome(
        scope, reason="declared items name " + ",".join(carriers))

    await asyncio.sleep(0.2)
    darkened = await night_held_dark.darken("driver-carrier-test", scope=scope_outcome)
    await asyncio.sleep(0.2)
    after_darken = state()
    engine_live_after_darken = engine.is_live_now()

    restored = None
    after_restore = after_darken
    if darkened.darkened:
        restored = await night_held_dark.restore(
            why=night_held_dark.WHY_FINISHED, run_id="driver-carrier-test")
        await asyncio.sleep(0.2)
        after_restore = state()

    result = {
        "darkened": darkened.darkened,
        "refusal": darkened.refusal,
        "detail": darkened.detail,
        "restored": restored.restored if restored else None,
        "verified": restored.verified if restored else None,
        "engine_live_after_darken": engine_live_after_darken,
        "before": before,
        "after_darken": after_darken,
        "after_restore": after_restore,
    }
    await host.shutdown()
    return result

out = asyncio.run(main())
sys.stdout.write("RESULT " + json.dumps(out) + "\n")
sys.stdout.flush(); sys.stderr.flush()
os._exit(0)
'''


def _run_carrier_driver(tmp_path: Path, carriers: list, hashseed: str) -> dict:
    _tv_mapper_config(tmp_path / "fx")
    script = _CARRIER_DRIVEN_ELSEWHERE_DRIVER % {
        "config_dir": str(tmp_path / "fx"),
        "ownership_file": str(tmp_path / "ownership.json"),
        "carriers": carriers}
    env = _driver_env(tmp_path)
    env["PYTHONHASHSEED"] = hashseed
    proc = subprocess.run([sys.executable, "-c", script], cwd=REPO,
                          env=env, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    line = next(ln for ln in proc.stdout.splitlines()
                if ln.startswith("RESULT "))
    return json.loads(line[len("RESULT "):])


@pytest.mark.parametrize("hashseed", ["0", "1"])
def test_naming_tv_mapper_darkens_and_restores_every_leaf_in_either_order(
        tmp_path, hashseed):
    """ITEM 1 (HOUS-372-3): `tv-mapper` itself is the declared carrier, so
    all four virtuals (it and its three stored-inactive leaves) are
    IN-scope — `darken()` must leave every leaf exactly as inactive as it
    found it (not woken by `set_effect()`'s own `activate=True` default),
    and `restore()` must put every one of the four back to its own prior
    `active` value and effect, REGARDLESS of which order `_black_out()`'s
    `frozenset` iteration happens to visit them in. `hashseed` 0 and 1 are
    chosen (empirically) to visit `tv-mapper` first and third respectively
    among the four — the two outcomes House's own review found split 3-of-8
    right, 2-of-8 falsely 'verified', 3-of-8 refused-with-bad-rollback on
    the pre-fix code."""
    out = _run_carrier_driver(tmp_path, ["tv-mapper"], hashseed)

    assert out["darkened"] is True, out
    assert out["restored"] is True, out
    assert out["verified"] is True, out
    assert out["engine_live_after_darken"] is False, out

    for vid in ("tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right"):
        assert out["after_darken"][vid]["active"] is False, (
            f"{vid} was woken (activated) by the darken, which also evicts "
            f"tv-mapper's own segments on that device (fx/VENDOR.md #29): "
            f"{out}")
        assert out["after_restore"][vid] == out["before"][vid], (
            f"{vid} did not come back to exactly its prior active value "
            f"and effect: {out}")
    assert out["after_darken"]["tv-mapper"]["active"] is True, (
        f"tv-mapper itself (the in-scope carrier) must stay active "
        f"through the darken: {out}")
    assert out["after_restore"]["tv-mapper"] == out["before"]["tv-mapper"], out


@pytest.mark.parametrize("hashseed", ["0", "1"])
def test_naming_only_the_sconces_refuses_rather_than_touch_tv_mapper(
        tmp_path, hashseed):
    """ITEM 2 (HOUS-372-3): the declared items name only the two sconces,
    whose own stored carrier is NOT their own virtual but `tv-mapper` (an
    out-of-scope virtual that is also driving the TV backlight). The
    Admiral's option 3 is 'only the measured lights go dark' — darkening
    the sconces' own virtuals would do nothing to the light actually
    reaching them (tv-mapper keeps streaming blue), so this refuses up
    front, naming `tv-mapper`, rather than either silently 'working' by
    leaving tv-mapper driving them anyway (the pre-fix behaviour) or
    widening the scope to tv-mapper's own larger footprint. NOTHING is
    touched: every virtual's `active` and effect reads identical to
    `before`, in either frozenset iteration order."""
    out = _run_carrier_driver(
        tmp_path, ["sconce-kitchen-left", "sconce-kitchen-right"], hashseed)

    assert out["darkened"] is False, out
    assert out["refusal"] == "carrier_driven_elsewhere", out
    assert "tv-mapper" in out["detail"], out
    assert out["engine_live_after_darken"] is True, (
        f"a refusal before anything starts must leave the engine exactly "
        f"as it found it: {out}")

    for vid in ("tv-backlight", "tv-mapper",
               "sconce-kitchen-left", "sconce-kitchen-right"):
        assert out["after_darken"][vid] == out["before"][vid], (
            f"{vid} changed even though the night refused before touching "
            f"anything: {out}")
