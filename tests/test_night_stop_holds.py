"""A STOP AT ANY MOMENT OF A NIGHT ENDS THAT NIGHT.

HOUS-372-12, House's review of the night code, and the defect it found
predates every current branch — the live 15feed82 and 6e0a95ee behave
identically. A night that runs a calibration walks several stages inside
ONE act: the lever self-test, then the pose check, then the queue's
readings. The only stop signal those stages shared was `mapping_session`'s
own `run_abort`, AND EVERY ONE OF THEM CLEARED IT WHEN IT STARTED. So:

  - `lever_selftest.run_selftest` never read it at all;
  - `pose_fingerprint.measure`, `room_mapping.run_mapping` and
    `commissioning.run_commission` each set `run_abort = None` at the top,
    wiping a stop that arrived in the stage before;
  - `capture_queue.new_run` reset `_stop` on the way into the queue, after
    the pose check, wiping `capture_queue.stop()` too;
  - and `run_calibration` never asked between the pose check and the queue.

House drove a whole calibration night on the synthetic camera, stopped it
with the real `night_run.abort(MORNING)`, and counted the hold writes after
`abort()` had ALREADY GIVEN THE ROOM BACK:

  stopped during the lever self-test -> the rest of the lever test, the
    whole pose check and both readings still lit and darkened the room, and
    both items were recorded `ok`;
  stopped during the pose check      -> both readings still ran, both items
    recorded `ok`.

THE REQUIREMENT, in his words: a stop at any moment of a night ends that
night — nothing is lit or darkened once the room is given back, and the
items not reached are recorded as stopped.

WHAT THIS FILE PROVES. The first test IS House's probe, copied in as he
asked and then turned from a printout into assertions, and extended across
the axes his own run did not cover: COMMISSION ITEMS as well as map items
(he read the reset in `run_commission` but drove only map items), and the
two watch-items he raised from the code without testing — that a stopped
lever self-test comes back UNPROVEN and is never cached as another
verdict, and that a stop from one night can never refuse a later one.

Nothing here touches a room, a light or a webcam: the camera is
`tests/test_pose_fingerprint.py`'s synthetic one, ownership is repointed
per test, every store is conftest's temporary one, and the night's device
layer is the same fake `tests/test_night_calibration.py` uses.
"""
from __future__ import annotations

import asyncio

import pytest

from spectra.models.calibration import Calibration
from spectra.services import (calibration_runs, calibration_store,
                              capture_queue, capture_runs, commissioning,
                              lever_selftest, mapping_refusals, night_run,
                              pose_fingerprint, room_mapping, run_stop)
from tests.test_night_calibration import (  # noqa: F401
    EVENT, MORNING, _camera, _cal, _items, _night, _no_waiting, _own_file,
    _quiet_room, _room, _run)

pytestmark = pytest.mark.usefixtures("evening_planned_end")

# A stop that never lands must fail the test, not hang the run: the racing
# stub waits for run_stop.stop, which an abort that broke would never call.
RACE_LATCH_TIMEOUT_S = 10.0

#: The three moments of a night a stop can land in, as House named them.
PHASES = ("lever self-test", "pose check", "first reading")

#: WHICH (phase, declared kind) PAIRS A NIGHT CAN BE DRIVEN THROUGH HERE.
#: Both kinds reach the lever self-test and the pose check — those stages
#: are the night's, not the item's — so both are driven through both. A
#: COMMISSION READING is not: it needs a resolvable stored composition and a
#: camera double that serves full frames, neither of which the pose
#: fingerprint's synthetic camera has, and faking them would be testing the
#: fake. That reading's own stop is proved at its own seam instead, on
#: `tests/test_commissioning.py`'s harness, which is the double built for it
#: — see `test_a_commission_run_refuses_before_any_light_when_the_night_stopped`
#: and, for a stop arriving mid-stack,
#: `test_commissioning.test_a_stop_during_the_lag_measurement_is_honoured_at_once`.
NIGHT_CASES = [(phase, kind)
               for kind in (capture_runs.KIND_MAP, capture_runs.KIND_COMMISSION)
               for phase in PHASES
               if not (kind == capture_runs.KIND_COMMISSION
                       and phase == "first reading")]


@pytest.fixture(autouse=True)
def _no_token_leaks():
    """EVERY TEST STARTS AND ENDS WITH NO RUN TOKEN INSTALLED.

    `run_stop.current` is process-global by design (`spectra/services/
    run_stop.py` says why), so a test that latched a stop and left its token
    behind would silently gate the next one — exactly the failure House's
    watch-item 1 is about, reproduced in the test suite instead of in his
    room. The teardown is the assertion as much as the cleanup."""
    run_stop.end()
    yield
    run_stop.end()


def _commission_items(room):
    """The same two-item declaration as `_items`, in the OTHER declared
    kind. `mapper_id` is named because this room has four carriers and a
    commissioning pass will not guess which composition it is about."""
    return [{"kind": capture_runs.KIND_COMMISSION, "room_id": room.id,
             "mapper_id": carrier, "label": carrier}
            for carrier in ("north", "east")]


def _cal_of(kind: str) -> Calibration:
    room = _room()
    if kind == capture_runs.KIND_MAP:
        return _cal(room)
    cal = Calibration(name="North shelf", room_id=room.id,
                      items=_commission_items(room))
    cal.pose.placement = "the north shelf"
    return calibration_store.save(cal)


class _Stopped:
    """One stopped night, and what it did to his room AFTERWARDS.

    This is House's probe with its printout replaced by what the printout
    was for. It wraps the three stages so the test knows which one is in
    flight, wraps `open_hold` so every write is counted AND ATTRIBUTED TO
    THE STAGE THAT MADE IT, and fires the REAL `night_run.abort(MORNING)`
    from inside a capture in the named stage — the morning routine, which
    is how every one of his nights actually ends.

    `after` is the whole point: the writes that happened once `abort()` had
    returned, which is the moment the promise "his dark room back within
    seconds" has been made and the hold has been closed."""

    def __init__(self, monkeypatch, phase: str, kind: str):
        self.phase, self.kind = phase, kind
        self.stage = ""
        self.stopped = False
        self.after: list[tuple[str, str]] = []
        self._monkeypatch = monkeypatch

    def _wrap_stage(self, module, name: str, label: str) -> None:
        real = getattr(module, name)

        async def staged(*args, **kwargs):
            previous, self.stage = self.stage, label
            try:
                return await real(*args, **kwargs)
            finally:
                self.stage = previous

        self._monkeypatch.setattr(module, name, staged)

    def run(self):
        monkeypatch = self._monkeypatch
        _camera(monkeypatch)
        cal = _cal_of(self.kind)
        if self.kind == capture_runs.KIND_MAP:
            # A POSE FIRST, from an ordinary unstopped run, so the night
            # under test takes the CHECK path (the one House's probe drove)
            # rather than establishing a pose. A commission declaration
            # cannot establish one here, so it stays on the
            # `POSE_UNESTABLISHED` path — which reaches the same stages.
            cal, _ = _run(calibration_runs.run_calibration(cal))
        session = _camera(monkeypatch)

        self._wrap_stage(lever_selftest, "run_selftest", "lever self-test")
        self._wrap_stage(pose_fingerprint, "measure", "pose check")
        self._wrap_stage(room_mapping, "run_mapping", "first reading")
        self._wrap_stage(commissioning, "run_commission", "first reading")

        build = room_mapping.production_deps

        def counting_deps(sess):
            deps = build(sess)
            opened = deps.open_hold

            async def open_hold(program, intensity, *, step="dark", **kwargs):
                if self.stopped:
                    self.after.append((self.stage, step))
                return await opened(program, intensity, step=step, **kwargs)

            deps.open_hold = open_hold
            return deps

        monkeypatch.setattr(room_mapping, "production_deps", counting_deps)

        gather = session.gather

        async def stopping_gather(seconds, min_frames=1):
            if self.stage == self.phase and not self.stopped:
                # THE REAL STOP, not a flag: `night_run.abort` is the one
                # stop endpoint and it is what gives the room back.
                await night_run.abort(MORNING, grace_s=0.0)
                self.stopped = True
            return await gather(seconds, min_frames=min_frames)

        session.gather = stopping_gather

        night_run.save_declaration("tonight", calibration_id=cal.id)
        self.night = _run(_night())
        self.entry = calibration_store.load(cal.id).runs[-1]
        return self


# ── 1. House's probe, as assertions, on both declared kinds ────────────────

@pytest.mark.parametrize("phase,kind", NIGHT_CASES)
def test_a_stop_in_any_stage_lights_nothing_after_the_room_is_given_back(
        monkeypatch, phase, kind):
    """NOTHING IS LIT OR DARKENED ONCE THE ROOM IS GIVEN BACK, whichever
    stage the stop lands in and whichever kind the night declared.

    ZERO writes, not "fewer": the hold is closed and the room is his by the
    time `abort()` returns, so every write after that reaches a room he is
    standing in. This is the assertion House's probe printed a count for,
    and on master it is 11, 9 and 1 writes for the three phases."""
    run = _Stopped(monkeypatch, phase, kind).run()
    assert run.stopped, f"the night never reached the {phase}"
    assert run.after == [], (
        f"stopped during the {phase} of a {kind} night, and his room was "
        f"still written to {len(run.after)} time(s) AFTER abort() gave it "
        f"back: {run.after}")


@pytest.mark.parametrize("phase,kind", NIGHT_CASES)
def test_the_items_a_stopped_night_never_reached_are_recorded_stopped(
        monkeypatch, phase, kind):
    """THE ITEMS NOT REACHED ARE RECORDED AS STOPPED — never `ok`, and
    never silently absent.

    On master a stop in the lever self-test or the pose check left BOTH
    items reading `ok`, because the night went on and measured them: the
    record said a stopped night had taken every measurement it declared,
    which is the half of this defect a morning read could not see."""
    run = _Stopped(monkeypatch, phase, kind).run()
    statuses = [item.status for item in run.entry.items]
    assert statuses, "a stopped night recorded no items at all"
    assert capture_runs.STATUS_OK not in statuses, (
        f"stopped during the {phase} of a {kind} night and the record still "
        f"claims a measurement landed: {statuses}")
    assert capture_queue.STATUS_STOPPED in statuses, statuses
    if phase != "first reading":
        # Nothing was reached at all, so every declared item is owed.
        assert set(statuses) == {capture_queue.STATUS_STOPPED}, statuses


@pytest.mark.parametrize("phase", PHASES)
def test_a_stopped_night_still_ends_by_morning_on_its_own_record(
        monkeypatch, phase):
    """The night's own outcome is unchanged by any of this: his morning
    routine is an ORDINARY ENDING and still reads as one."""
    run = _Stopped(monkeypatch, phase, capture_runs.KIND_MAP).run()
    assert run.night.state == night_run.STATE_ENDED_BY_MORNING, (
        run.night.state, run.night.detail)


def test_a_stop_that_beats_abort_to_the_stamp_still_reads_ended_by_morning(
        monkeypatch):
    """HOUS-372-12, ROUND 2. `_Stopped` above fires its stop by awaiting
    `night_run.abort()` to completion from INSIDE the stage's own capture,
    so `abort()` always finishes — and stamps — before the stage's own stop
    check ever runs: the opposite of a real Home-Assistant abort, which has
    several real awaits ahead of its own stamp (`close_hold`,
    `give_room_back`, `restore_held_room`, `close_night_window`) while a
    stage with nothing left to await can reach `_run_calibration`'s own
    check first.

    This drives that losing order for real: `abort()` runs as a genuinely
    concurrent task, `flare_preview_hold.close_hold` yields once (a real
    suspension, not a flag) so `abort()` is still short of its own stamp
    when the stage's stop check — `run_stop.stopped()` at THE GAP HOUSE
    NAMED — resolves first. The night's own record must still say his
    morning routine ended it, carrying `abort()`'s own detail, never
    `STATE_REFUSED` naming a calibration gate that was never asked."""
    from spectra.services import flare_preview_hold

    _camera(monkeypatch)
    cal = _cal(_room())

    stop_latched = asyncio.Event()
    real_stop = run_stop.stop

    def spying_stop(detail):
        result = real_stop(detail)
        stop_latched.set()
        return result

    monkeypatch.setattr(run_stop, "stop", spying_stop)

    async def yielding_close_hold():
        await asyncio.sleep(0)
        return {"reverted": True}

    monkeypatch.setattr(flare_preview_hold, "close_hold", yielding_close_hold)

    real_wait_for_session = capture_queue.wait_for_session

    async def racing_wait_for_session(wait_s, **kwargs):
        asyncio.create_task(night_run.abort(MORNING, grace_s=0.0))
        await asyncio.wait_for(stop_latched.wait(), RACE_LATCH_TIMEOUT_S)
        return await real_wait_for_session(wait_s, **kwargs)

    monkeypatch.setattr(capture_queue, "wait_for_session",
                        racing_wait_for_session)

    night_run.save_declaration("tonight", calibration_id=cal.id)
    run = _run(_night())
    entry = calibration_store.load(cal.id).runs[-1]

    assert run.state == night_run.STATE_ENDED_BY_MORNING, (
        run.state, run.detail)
    assert run.abort, (
        "abort() lost the race to its own stamp and never recorded its "
        "trigger/told_run/stopped_queue detail")
    assert run.abort["trigger"]["event"] == mapping_refusals.MORNING_ROUTINE
    assert entry.refusal == "stopped"
    assert [item.status for item in entry.items] == \
        [capture_queue.STATUS_STOPPED, capture_queue.STATUS_STOPPED], (
        [item.status for item in entry.items])


def test_a_night_that_races_ahead_of_abort_still_reads_ended_by_morning(
        monkeypatch):
    """HOUS-372-12, ROUND 4 — the OPPOSITE interleaving from the test just
    above. There, `abort()` got the head start into its own awaits and
    `_work()`'s task caught up; here, `_work()`'s task gets the head start
    PRODUCTION actually gives it — it resumes the instant its capture
    resolves, with no polling delay at all, while `abort()` is still stuck
    in its own grace-loop poll (`ABORT_POLL_S` granularity) with `close_hold`,
    `give_room_back`, `restore_held_room` and `close_night_window` still
    ahead of it. `_work()` can therefore reach `_finish()`'s own fallback
    stamp (`if run.state == STATE_RUNNING: run.state = STATE_COMPLETE`)
    before `abort()` ever touches `run.state` at all — unless `abort()`'s own
    terminal decision is staged before its first await, in the same breath
    as `run_stop.stop()`, so anything able to observe the stop has already
    ALSO landed it. The night must still read his morning routine ended it,
    not that it quietly completed."""
    stop_latched = asyncio.Event()
    real_stop = run_stop.stop

    def spying_stop(detail):
        result = real_stop(detail)
        stop_latched.set()
        return result

    monkeypatch.setattr(run_stop, "stop", spying_stop)

    _camera(monkeypatch)
    cal = _cal(_room())

    # A CAPTURE GENUINELY IN FLIGHT, from `abort()`'s own grace loop's point
    # of view — so the loop polls for real rather than exiting on its first
    # check — released only once it has polled at least twice, which is
    # already more than enough turns for `_work()`'s own task (woken by the
    # spy above, with nothing of its own left to await under this file's
    # fakes) to have run all the way through `_finish()`.
    still_capturing = {"value": True}
    monkeypatch.setattr(capture_runs, "running",
                        lambda: "lever-self-test" if still_capturing["value"]
                        else None)
    polls = {"n": 0}

    async def counted_sleep(seconds):
        polls["n"] += 1
        if polls["n"] >= 2:
            still_capturing["value"] = False
        await asyncio.sleep(0)

    real_wait_for_session = capture_queue.wait_for_session
    abort_task_box: dict = {}

    async def racing_wait_for_session(wait_s, **kwargs):
        abort_task_box["task"] = asyncio.create_task(
            night_run.abort(MORNING, sleep=counted_sleep))
        await asyncio.wait_for(stop_latched.wait(), RACE_LATCH_TIMEOUT_S)
        return await real_wait_for_session(wait_s, **kwargs)

    monkeypatch.setattr(capture_queue, "wait_for_session",
                        racing_wait_for_session)

    night_run.save_declaration("tonight", calibration_id=cal.id)

    async def _drive():
        run = await night_run.start(EVENT)
        if night_run._task is not None:
            await night_run._task
        if abort_task_box.get("task") is not None:
            await abort_task_box["task"]
        return run

    run = _run(_drive())
    entry = calibration_store.load(cal.id).runs[-1]

    assert run.state == night_run.STATE_ENDED_BY_MORNING, (
        run.state, run.detail)
    assert run.detail == mapping_refusals.night_ended_by_morning()
    assert run.abort, (
        "abort() never recorded its own trigger/told_run/stopped_queue "
        "detail — its terminal decision lost the race to _finish()'s "
        "fallback stamp")
    assert run.abort["trigger"]["event"] == mapping_refusals.MORNING_ROUTINE
    assert entry.refusal == "stopped"
    assert [item.status for item in entry.items] == \
        [capture_queue.STATUS_STOPPED, capture_queue.STATUS_STOPPED], (
        [item.status for item in entry.items])


# ── 2. the two watch-items House raised from the code ──────────────────────

def test_a_stopped_lever_selftest_is_unproven_and_is_never_cached(
        monkeypatch):
    """HOUSE'S WATCH-ITEM 2. A self-test that was stopped says nothing about
    his camera, so it comes back UNPROVEN — and UNPROVEN is the one verdict
    `ensure` does not cache, so a night stopped mid-test cannot leave a
    false verdict sitting on the session for every later item to inherit.

    The danger was real rather than theoretical: since #599 a stop during
    the lag measurement makes the test go on with UNWIDENED settles, so a
    slow camera stopped at the wrong moment could earn `not_connected` and
    keep it."""
    from spectra.services import light_field
    from tests.test_pose_fingerprint import _deps

    session = _camera(monkeypatch)
    room = _room()
    run_stop.begin()
    run_stop.stop(mapping_refusals.night_ended_by_morning())

    verdict = _run(lever_selftest.ensure(
        room, _deps(session, save_room=light_field.put_room)))

    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN, verdict.as_dict()
    assert session.lever_verdict is None, (
        "a stopped self-test was cached on the session, so every later item "
        "of this session would inherit a verdict nothing measured")
    assert not session.lit, "a stopped self-test still lit his room"


def test_a_stopped_lever_selftest_drives_nothing(monkeypatch):
    """And it refuses BEFORE the plan is resolved, so no substitute virtual
    is brought up and no hold is opened — the room is not touched at all."""
    from spectra.services import light_field
    from tests.test_pose_fingerprint import _deps

    session = _camera(monkeypatch)
    deps = _deps(session, save_room=light_field.put_room)
    opens: list[str] = []
    opened = deps.open_hold

    async def open_hold(program, intensity, *, step="dark", **kwargs):
        opens.append(step)
        return await opened(program, intensity, step=step, **kwargs)

    deps.open_hold = open_hold
    run_stop.begin()
    run_stop.stop("he reached for a light")

    verdict = _run(lever_selftest.run_selftest(_room(), deps))

    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert verdict.reason == "he reached for a light"
    assert opens == [], opens


def test_a_night_after_a_stopped_one_runs_normally(monkeypatch):
    """HOUSE'S WATCH-ITEM 1, and the reason the latch is a counter rather
    than a flag: "a stop from an earlier run could refuse every later run on
    that session".

    THE SAME SESSION OBJECT throughout, deliberately — a cached lever
    verdict skips `run_selftest`'s own reset, so a session-scoped stop
    would be exactly the thing that survives into the morning. The second
    night measures both of its items and the record says `ok`."""
    _camera(monkeypatch)
    cal = _cal(_room())
    cal, _ = _run(calibration_runs.run_calibration(cal))
    session = _camera(monkeypatch)

    # THE FIRST NIGHT, stopped at its very first capture — which is the
    # lever self-test's, the earliest moment a stop was forgotten.
    gather = session.gather
    state = {"stopped": False}

    async def stopping_gather(seconds, min_frames=1):
        if not state["stopped"]:
            await night_run.abort(MORNING, grace_s=0.0)
            state["stopped"] = True
        return await gather(seconds, min_frames=min_frames)

    session.gather = stopping_gather
    night_run.save_declaration("tonight", calibration_id=cal.id)
    first = _run(_night())
    assert state["stopped"]
    assert first.state == night_run.STATE_ENDED_BY_MORNING
    assert [i.status for i in calibration_store.load(cal.id).runs[-1].items] \
        == [capture_queue.STATUS_STOPPED, capture_queue.STATUS_STOPPED]

    # THE NEXT NIGHT, on the same session, with nothing stopping it.
    session.gather = gather
    night_run.save_declaration("tomorrow", calibration_id=cal.id)
    second = _run(_night())

    assert second.state == night_run.STATE_COMPLETE, (
        f"a night after a stopped one did not run: {second.state} — "
        f"{second.detail}")
    entry = calibration_store.load(cal.id).runs[-1]
    assert [i.status for i in entry.items] == [capture_runs.STATUS_OK,
                                               capture_runs.STATUS_OK], (
        f"a night after a stopped one measured nothing: "
        f"{[(i.name, i.status, i.detail) for i in entry.items]}")


# ── 3. the stages, each on its own ─────────────────────────────────────────

def test_a_commission_run_refuses_before_any_light_when_the_night_stopped():
    """THE OTHER DECLARED KIND, at its own seam. House read the reset at
    `commissioning.py`'s line ~1716 and said plainly that he had not driven
    commission items through a night; this is that reset's own proof, on
    `tests/test_commissioning.py`'s harness, which counts every hold step
    and every write the gray-code stack makes.

    Nothing is lit, nothing is activated, and the refusal is the queue's own
    word for it so the item lands on the record as STOPPED rather than as
    some commissioning pass that failed."""
    from tests.test_commissioning import _sixteen

    harness = _sixteen()
    run_stop.begin()
    run_stop.stop(mapping_refusals.night_ended_by_morning())

    result = harness.run(layout=harness.layout, instrument={})

    assert not result.ok
    assert result.refusal == "stopped", (result.refusal, result.reason)
    assert harness.holds == [], harness.holds
    assert harness.writes == [], harness.writes
    assert harness.activated == [], harness.activated


def test_a_mapping_run_refuses_before_any_light_when_the_night_stopped(
        monkeypatch):
    """The same, for a reading — the stage House measured four writes of
    after the room had gone back."""
    from spectra.services import light_field
    from tests.test_pose_fingerprint import _deps

    session = _camera(monkeypatch)
    deps = _deps(session, save_room=light_field.put_room)
    opens: list[str] = []
    opened = deps.open_hold

    async def open_hold(program, intensity, *, step="dark", **kwargs):
        opens.append(step)
        return await opened(program, intensity, step=step, **kwargs)

    deps.open_hold = open_hold
    run_stop.begin()
    run_stop.stop(mapping_refusals.night_ended_by_morning())

    result = _run(room_mapping.run_mapping(_room(), deps))

    assert not result.ok and not result.partial
    assert result.refusal == "stopped", (result.refusal, result.reason)
    assert opens == [], opens


def test_a_pose_check_refuses_before_any_light_when_the_night_stopped(
        monkeypatch):
    """And the pose check, which on master wiped a stop from the lever
    self-test and then drove every anchor."""
    from spectra.services import light_field
    from tests.test_pose_fingerprint import _deps

    session = _camera(monkeypatch)
    deps = _deps(session, save_room=light_field.put_room)
    opens: list[str] = []
    opened = deps.open_hold

    async def open_hold(program, intensity, *, step="dark", **kwargs):
        opens.append(step)
        return await opened(program, intensity, step=step, **kwargs)

    deps.open_hold = open_hold
    run_stop.begin()
    run_stop.stop(mapping_refusals.night_ended_by_morning())

    out = _run(pose_fingerprint.measure(_room(), deps))

    assert out.refusal == mapping_refusals.night_ended_by_morning()
    assert out.references == []
    assert opens == [], opens


def test_a_reading_stops_between_the_dark_reference_and_the_light(
        monkeypatch):
    """THE LAST LIGHT. A stop most often lands in the dark capture — it is
    the longest wait in an emitter's measurement — and until HOUS-372-12 the
    very next thing that happened was a WRITE THAT LIT HIS ROOM, because
    `_map_one` only read `run_abort` after the lit capture was already
    taken. The measurement is lost either way; the light was pure cost."""
    from spectra.services import light_field
    from tests.test_pose_fingerprint import _deps

    session = _camera(monkeypatch)
    deps = _deps(session, save_room=light_field.put_room)
    steps: list[str] = []
    opened = deps.open_hold

    async def open_hold(program, intensity, *, step="dark", **kwargs):
        steps.append(step)
        return await opened(program, intensity, step=step, **kwargs)

    deps.open_hold = open_hold
    gather = session.gather

    async def stopping_gather(seconds, min_frames=1):
        # The dark reference is being taken right now; he gets up.
        session.run_abort = mapping_refusals.night_ended_by_morning()
        return await gather(seconds, min_frames=min_frames)

    session.gather = stopping_gather

    result = _run(room_mapping.run_mapping(_room(), deps))

    assert "lit" not in steps, (
        f"his room was lit after the run had already been stopped: {steps}")
    assert not result.ok


# ── 4. the latch itself ────────────────────────────────────────────────────

def test_a_stage_reset_re_seeds_a_live_stop_instead_of_wiping_it():
    """`run_stop.seed` is the one-line replacement for the four bare
    `sess.run_abort = None` statements. It must do BOTH halves: clear the
    previous stage's stale flag, and carry a live stop forward — the stage's
    own in-flight checks are what then meet it at the next capture
    boundary."""
    session = type("S", (), {"run_abort": "the phone disconnected"})()
    run_stop.begin()

    run_stop.seed(session)
    assert session.run_abort is None, "a stale stage flag was not cleared"

    run_stop.stop("his morning routine ran")
    session.run_abort = None
    run_stop.seed(session)
    assert session.run_abort == "his morning routine ran", (
        "a stage reset wiped a live stop — the whole of HOUS-372-12")


def test_a_stop_cannot_reach_a_run_that_began_after_it():
    """The no-leak property, as arithmetic rather than hygiene: the latch is
    a counter that only goes up, and a token compares against the value it
    was minted at. So an act begun after a stop is clean even if the act
    before it never cleaned up."""
    before = run_stop.begin()
    run_stop.stop("he got up")
    assert before.stopped == "he got up"
    assert run_stop.stopped() == "he got up"

    after = run_stop.begin()
    assert after.stopped == ""
    assert run_stop.stopped() == ""
    # …and the older token still tells the truth about its own act.
    assert before.stopped == "he got up"


def test_nothing_is_gated_when_no_run_is_live():
    """With no token installed — a pressed map on the /rooms page, every
    test double written before this existed — `stopped()` is empty however
    many stops the process has latched. That is what keeps every non-night
    caller byte-identical."""
    run_stop.stop("a stop with nothing to stop")
    run_stop.end()
    assert run_stop.stopped() == ""
    assert run_stop.end() is False


def test_ending_one_act_cannot_clear_another():
    """A late `end` from an act that has already been superseded must not
    un-gate the live one."""
    old = run_stop.begin()
    live = run_stop.begin()
    assert run_stop.end(old) is False
    assert run_stop.current is live
    assert run_stop.end(live) is True
    assert run_stop.current is None


def test_a_start_that_throws_leaves_no_token_installed(monkeypatch):
    """HOUSE'S WATCH-ITEM 1, at the one seam that could still have leaked
    one. `night_run.start` mints the night's token before the first thing
    that can take time, and every ordinary way out of it releases that
    token — but its gates are only DESIGNED never to raise, and a token held
    by a start that threw would refuse every later run in the process. The
    thin `start` wrapper is what closes it."""
    from spectra.services import take_scope

    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)

    def explode(items):
        # The first call AFTER the token is minted. Anything here raising
        # is already a bug; the point is what it must not cost.
        raise RuntimeError("the scope resolver fell over")

    monkeypatch.setattr(take_scope, "resolve_for_items", explode)

    with pytest.raises(RuntimeError):
        _run(night_run.start({"event": "sleep-window-start",
                              "source": "home-assistant"}))

    assert run_stop.current is None, (
        "a start that threw left its stop token installed, so the next stop "
        "would refuse every run after it")
    # …and the proof that the token really had been minted by then: a stop
    # arriving now reaches nothing, which is the whole point.
    run_stop.stop("he got up")
    assert run_stop.stopped() == ""


def test_a_second_start_declining_does_not_un_gate_the_running_night(
        monkeypatch):
    """THE TRAP THIS FIX COULD HAVE WALKED INTO. A declined start releases
    the night's stop token — that is how a night that never got going stops
    gating later runs. But his house re-firing `start` while a night IS
    running declines with `already_running` through the SAME function, and
    releasing the token there would quietly un-gate the running night: a
    stop arriving a minute later would be forgotten again, which is the
    whole of HOUS-372-12 reintroduced through its own fix.

    So: the second start declines, the first night's token survives, and a
    stop still reaches it."""
    _camera(monkeypatch)
    cal = _cal(_room())
    night_run.save_declaration("tonight", calibration_id=cal.id)

    # A night is running, with its token minted.
    token = run_stop.begin()
    running = night_run.NightRun(id="running-night",
                                 state=night_run.STATE_RUNNING,
                                 trigger={}, started=0.0)
    monkeypatch.setattr(night_run, "current", running)

    declined = _run(night_run.start({"event": "sleep-window-start",
                                     "source": "home-assistant"}))

    assert declined.refusal == "already_running", declined.refusal
    assert run_stop.current is token, (
        "a decline released the RUNNING night's stop token")
    run_stop.stop("he got up")
    assert run_stop.stopped() == "he got up"
