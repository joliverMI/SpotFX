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
                              night_run, room_mapping)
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
    `SpectraSide`'s own "the engine stays dark" quiet path."""

    def __init__(self, *, quiet=False, **kw):
        self.quiet = quiet

    async def deactivate(self):
        engine.go_dark()

    async def activate(self):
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

    async def darken(run_id, **kw):
        return await real_darken(run_id, side_cls=_FakeSide)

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
