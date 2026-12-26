"""THE QUIET REDARKEN — a night starting on a room SPECTRA ALREADY HOLDS,
with the show engine live, puts the show on paper for the capture and hands
it back to the house's current mode at the end. NEVER a take.

────────────────────────────────────────────────────────────────────────────
THE DEFECT THIS FIXES (HOUS-319-1, DJ's HOUS-293-7, 2026-12-23)
────────────────────────────────────────────────────────────────────────────

`evaluate_start()` sets `take_required` only for a RELEASED room with the
self-take lever armed (`night_take.py`). A room SPECTRA already holds the
ordinary way — through a handover, the executor live, a house mode
driving — passes the ownership gate every night and then refuses at
`calibration_runs.py`'s own `_engine_live()` gate: the executor is not the
recording one, so `run_calibration`/`run_amendment` refuse with
`calibration_engine_live()`, every single night, regardless of music. The
night is declared, the window opens, the room is never dark, and the
capture never runs. `night_take.give_back()` is no help here either: it
calls `release_room()`, which is the wrong direction entirely for a room
that was never released.

────────────────────────────────────────────────────────────────────────────
OPTION 3 — ENGINE STAND-DOWN, LIVE STACK KEPT (HOUS-319-5/6/7/8, the
Admiral's round-4 choice, 2026-12-24)
────────────────────────────────────────────────────────────────────────────

Rounds 1-3 of this fix tore the whole live stack down (`handover.
SpectraSide().deactivate()`) and loaded a fresh, quiet one
(`SpectraSide(quiet=True).activate()`) for the capture, then reversed that
at the end. Every one of rounds 2-4's review items (the Hue entertainment
session stopping and restarting, the out-of-scope fixtures' WLED realtime
timeout lapsing mid-teardown, the device-handshake wait at the next
activation, a Hue area the mode holds coming up frozen instead of simply
left alone) was a DIFFERENT consequence of that one teardown — never the
"no visible change outside the night's own scope" bar this task was set.

THIS MODULE NO LONGER TEARS ANYTHING DOWN. The live stack — the render
loop, the Hue entertainment stream, every WLED's realtime stream — stays up
and running, unchanged, for the whole night:

  1. `engine.go_dark()` — the SAME S2 quiesce the handover's own rollback
     uses. `calibration_runs._engine_live()` reads the executor's mode, so
     this alone satisfies the gate: no new item-scoped predicate anywhere
     in `calibration_runs.py`.
  2. Every IN-SCOPE virtual's active effect is swapped, IN MEMORY ONLY (the
     same write `fx.facade._effects_put` makes for an ordinary effect
     change, minus its `_persist_soon` call), for the same black
     `singleColor` effect `fx.virtuals.Virtuals.BLACKOUT_EFFECT_CONFIG`
     already names (deviation #32) — never a `config.json` write, so a
     crash mid-night recovers the PRE-night effect at cold start, never
     black (condition 2).
  3. The per-device output layer's suspension (`fx/device_output.py`) is
     narrowed to exactly those in-scope devices (`suspend(True,
     scope=...)`) — every OTHER device keeps applying the house layer's
     base level, its switched-off/lent state and any Light Show hold,
     because literally nothing about it changes tonight (condition 1).
     `house.gate()`'s own standby stays GLOBAL and UNSCOPED (the Admiral's
     one correction to House's own proposal): the house layer's writes
     already route through the SAME dark executor step 1 swapped, for
     every virtual, so narrowing its standby would only let it attempt
     writes that silently model-only — worse than today's honest refusal.
  4. The capture never starts on an UNCONFIRMED frame: `darken()` waits
     for every in-scope device's own last flushed frame
     (`fx.device_output.last_flush_zero`) to read `True` before returning,
     with a time limit that REFUSES the night (room given straight back)
     rather than measuring on a frame nobody confirmed went to zero
     (condition 5).

No Hue stream stops, so there is no VENDOR #9 idle-timeout/handshake
failure to retry (rounds 3-4's items B/E) and no "every planned restart"
regression (e376f629 is reverted — `HueDevice.deactivate()` goes back to
always stopping its stream; this module never calls it at all). No WLED's
realtime timeout is ever at risk of lapsing for an out-of-scope fixture,
because nothing about its stream changes (round-4 item D/C removed at the
root, not patched). No device-handshake wait exists to measure against
2.5s, because `async_initialize_devices()` never runs a second time
(round-4 item F, moot). `fx.virtuals.create_from_config`'s `blackout_scope`
parameter (deviation #112) and `handover.py`'s round-3 freeze-naming
extension are both removed outright — neither has a caller left: this
module no longer calls `create_from_config` or `SpectraSide.activate()` at
all.

────────────────────────────────────────────────────────────────────────────
WHY THIS IS NOT A TAKE, AND WHY THAT MATTERS (House's item 5)
────────────────────────────────────────────────────────────────────────────

`night_take.py`'s self-take moves the OWNERSHIP RECORD: a released room
becomes SPECTRA's, under one named lever
(`SPECTRA_NIGHT_SELF_TAKE`), and is released again on every way out. This
module touches NEITHER. The ownership record reads SPECTRA before, during
and after every redarken this module performs — `fx.light_ownership` is
never imported for a write here, only for a read (minting the fresh
`ActivationGrant` `engine.go_live()` requires at the restore — mintable
because she already owns outright, no record transition). SPECTRA already
owns the room; what changes is only whether the ENGINE is animating it or
writing to paper, exactly the distinction `engine.go_live()`/
`engine.go_dark()` were built to hold. `SPECTRA_NIGHT_SELF_TAKE` and
`SPECTRA_HANDOVER_ARMED` keep their existing meaning and are read nowhere
in this file; his take-back button (`POST /ownership/handover`) is
untouched by any of this and keeps working, during and after a redarkened
night, because the record never moved for it to fight over.

There is deliberately no arming lever of this module's own. Unlike the
self-take — which hands a sleeping house a capability (taking his room) it
never had before — this is a bug fix to a capability the night already had
every right to use (his room, already SPECTRA's, already supposed to be
measurable overnight) and could not reach because of a gate that did not
know the difference between "a live show is painting this room" and "a
live show is painting this room BECAUSE a night just woke it up".

────────────────────────────────────────────────────────────────────────────
WHAT A PERSON IN THE KITCHEN SEES (House's item 2, round-4 items D/E/F/G)
────────────────────────────────────────────────────────────────────────────

NOTHING CHANGES OUTSIDE THE NIGHT'S OWN SCOPE, for the whole night, because
nothing EVER TOUCHES an out-of-scope fixture: not its stream, not its
power, not its base level, not its lend state. The in-scope fixtures
themselves go from whatever they were showing to black over the SAME
realtime stream that was already driving them (no stream stop, no
teardown, no gap for a WLED's own realtime timeout to lapse into its
fallback preset) — the night start equivalent of "the light simply goes
out", never a blink, a flash or a fade through the stored effect on the
way. At the end, the in-scope fixtures' effects come back the same way:
in-memory, over the same still-open stream, suspension lifted only once
they are back, engine live only once that is done — no flash, no gap.

────────────────────────────────────────────────────────────────────────────
THE SNAPSHOT AND CRASH RECOVERY (House's item 6, HOUS-319-3 item A,
HOUS-319-4)
────────────────────────────────────────────────────────────────────────────

`NIGHT_REDARKEN_FILE` is written, atomically, BEFORE the engine goes dark —
a crash between this write and the darkening is still recoverable, and its
PRESENCE at a cold start is durable proof a held room was mid-redarken when
this process died, which an in-memory flag could never survive to say.

A PROCESS CRASH TAKES THE WHOLE LIVE STACK WITH IT (option 3 changes
nothing about this: the render loop, the facade host and this module's own
`_active` bookkeeping all live in this one process). So recovery is
UNCHANGED from rounds 1-3: ownership was never touched, and the cold
start's own, pre-existing `handover.resume_own_room()` call reactivates the
room from the UNTOUCHED stored config — which, under option 3, is doubly
true, because nothing this module does while alive ever reaches
`config.json` at all. `recover_orphaned_redarken()` only has bookkeeping
left: clear the snapshot and stamp the orphaned night's record FAILED-BY-
CRASH with its `redarken` block read "not yet known"
(`restored=False, verified=False`) until `confirm_crash_resume()` re-stamps
it with `resume_own_room()`'s real result a few lines later in the same
lifespan.

────────────────────────────────────────────────────────────────────────────
WHAT NEVER HAPPENS HERE
────────────────────────────────────────────────────────────────────────────

No pre-take ping, no pre-take settle, no `pretake_ping` import at all. A
held room was never released, so there is nothing of River's snapshot watch
to tell and nothing for her to photograph — `night_window.py`'s own window
(the sconce mains) still opens and closes around a redarkened night exactly
as it does around a self-taken or an unchanged one, independently, through
its own marker.

No announcement to River and no new field on the polled `take` surface.
House's own instruction: "River hears nothing new unless you judge it
needed," and a released ping (the one event that WOULD start her bedtime
restore) is never sent, because this room is never released. The night's
own record still carries what happened, under its own `redarken` key, for
the morning read — `night_run.NightRun.redarken` and this module's result
dataclasses below are the binding shape."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

from spectra import config as scfg
from spectra.services import mapping_refusals, wled_offloop

logger = logging.getLogger(__name__)

#: Why the redarkened room was restored — labels for a log line and a
#: record, never a branch. `night_take.WHY_*`'s own discipline, and the SAME
#: WORDS (so a reader never has to learn a second vocabulary for the same
#: four facts about how a night ended).
WHY_FINISHED = "finished"
WHY_ABORTED = "aborted"
WHY_MORNING = "morning-routine"
WHY_CRASH = "crash-recovery"

#: HOUS-319-7 condition 5: how long `darken()` waits for every in-scope
#: device's own last flushed frame to read confirmed-zero before refusing
#: the night rather than measuring on an unconfirmed one. Generous against
#: a render thread's own startup jitter; `app.py`'s own device-contact
#: timeouts run far longer than this and this wait never contacts a
#: device at all — it only reads this process's own render output.
BLACK_FRAME_TIMEOUT_S = 5.0
BLACK_FRAME_POLL_S = 0.05


def _snapshot_path(path=None):
    return path or scfg.NIGHT_REDARKEN_FILE


def _atomic_write(path, body: dict) -> None:
    os.makedirs(os.path.dirname(str(path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(path)) or ".",
                               prefix="night-redarken", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_snapshot(*, run_id: str, path=None) -> dict:
    """Record that a redarken is starting, BEFORE the engine goes dark — a
    crash between this write and the darkening is recoverable exactly like
    a crash mid-night."""
    body = {"run_id": run_id, "darkened_at": time.time()}
    _atomic_write(_snapshot_path(path), body)
    return body


def load_snapshot(path=None) -> Optional[dict]:
    p = _snapshot_path(path)
    try:
        if not os.path.exists(p):
            return None
        with open(p, "r", encoding="utf-8") as fh:
            body = json.load(fh)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: unreadable snapshot %s", p)
        return None
    return body or None


def clear_snapshot(path=None) -> bool:
    p = _snapshot_path(path)
    if not os.path.exists(p):
        return False
    os.unlink(p)
    return True


def holding(path=None) -> bool:
    """Whether a held room is being kept dark for a night RIGHT NOW,
    according to the durable record. A stat, not a parse —
    `night_take.holding()`'s own reason: this is read on every exit path and
    at cold start, and the presence of the file is the whole question
    there."""
    p = _snapshot_path(path)
    try:
        return os.stat(p).st_size > 0
    except OSError:
        return False


# ── option 3's own in-process state: what darken() blacked, so restore()
#    can put it back without re-reading anything from disk ─────────────────

@dataclass
class _ActiveRedarken:
    run_id: str
    #: None = the whole room (an unresolvable scope — round 2's own
    #: fallback, unchanged). Otherwise exactly the virtual/device ids the
    #: night's own `take_scope.ScopeOutcome` named.
    virtual_ids: Optional[frozenset] = None
    device_ids: Optional[frozenset] = None
    #: (virtual_id, prior effect type, prior effect config) for every
    #: in-scope virtual this darken actually blacked — the exact in-memory
    #: picture `restore()` puts back.
    snapshots: list = field(default_factory=list)
    #: condition 7 (HOUS-319-8): in-scope devices whose stream this module
    #: itself stopped (an in-scope fixture the mode means to power off, at
    #: the morning power-off) — kept withheld through the restore rather
    #: than lifted with everything else.
    stream_stopped: set = field(default_factory=set)


_active: Optional[_ActiveRedarken] = None

#: HOUS-319-10 item 1 — set at the SAME moment `_active` is (before
#: `darken()`'s own first `device_output.suspend()` call and its await), and
#: NOT cleared by `restore()`: it survives the gap between the room going
#: back and this night's own terminal state landing (`mark_night_terminal()`
#: below), so a camera run or a stray `night_run` standdown reached DURING
#: that gap — or during the night's own capture, or during `darken()`'s
#: black-frame wait — still defers to THIS redarken's own scope rather than
#: falling back to a whole-room hold. `None` whenever no redarken is open
#: for any run right now (the ordinary case).
_redarken_run_id: Optional[str] = None


def is_redarken_window_active() -> bool:
    """True from the moment `darken()` first suspends the output layer
    until this night's own terminal state lands — spanning the active hold
    AND the gap after `restore()` before `_finish()`/`abort()` stamps the
    night done. `show_output._standdown_source()` reads this BEFORE it
    checks for a camera run or a plain night run (HOUS-319-10 item 1): the
    night's own capture always takes `capture_runs._run_lock` too, so
    without this a redarkened night's OWN capture reads as some unrelated
    "camera run holding the room for some other purpose" and gets the
    whole-room hold that reasoning was never meant to cover here, and the
    post-restore gap reads as a plain, un-narrowed "night run"."""
    return _active is not None or _redarken_run_id is not None


def suspended_device_scope() -> Optional[frozenset]:
    """The in-scope device ids the current redarken's output suspension is
    narrowed to, minus any condition-7 stream-stopped device (HOUS-319-10
    item 3 — that one must get NO frame at all, not the raw-passthrough a
    merely-suspended in-scope device gets); `None` only when not holding
    and no redarken window is open, or when there is no live host to name
    a device against at all; an EMPTY `frozenset` during the post-
    `restore()` gap (HOUS-319-10 item 1c) — no device needs suspending at
    all once the effects are back, so every in-scope device goes straight
    to the house layer's own treatment with no further tick of raw frames.
    Read by `show_output.py`'s supervisor tick every pass.

    When the night's own scope could not be resolved (the whole-room
    fallback), this now names EVERY live host device minus any
    stream-stopped one (HOUS-319-11 minor point) rather than returning
    `None` outright: `None` would tell `device_output.suspend()` to treat
    a stream-stopped device as suspended too, which is harmless in effect
    (that device already gets no frames at all) but leaves condition 7's
    own guarantee — a quiesced device gets no frame, full stop, not merely
    a suspended one — not literally true in this one fallback case."""
    if _active is not None:
        if _active.device_ids is None:
            host = _host()
            if host is None:
                return None
            return frozenset(
                d for d in host.devices
                if not str(d).startswith("gap-")) - _active.stream_stopped
        return frozenset(_active.device_ids - _active.stream_stopped)
    if _redarken_run_id is not None:
        return frozenset()
    return None


def suspended_virtual_scope() -> Optional[frozenset]:
    """The virtual-id twin of `suspended_device_scope()`, for
    `fx.pulse_modulation`'s own suspension (HOUS-319-10's minor point) —
    same three cases, same reasoning, keyed on virtual ids because Pulse's
    floor/ceiling modulation is per-virtual, not per-device."""
    if _active is not None:
        return _active.virtual_ids
    if _redarken_run_id is not None:
        return frozenset()
    return None


def mark_night_terminal(run_id: str) -> None:
    """Close THIS night's redarken window (HOUS-319-10 item 1) — called
    once the night that may have redarkened reaches its own terminal state:
    `night_run._finish()` and `night_run.abort()` both call this right
    after they stamp and save that state, and the early "stopped while
    redarkening" decline in `night_run.start()` calls it right after its
    own direct `restore()` (that path never creates a `NightRun` at all, so
    no later terminal-state stamp would ever reach here otherwise). A no-op
    for a `run_id` that does not match the open window — defensive; only
    one night's redarken is ever open at a time, but a stale call must
    never close the WRONG one."""
    global _redarken_run_id
    if _redarken_run_id == run_id:
        _redarken_run_id = None


def _host():
    from spectra.services.live_host import live
    return live.host


def _resolve_ids(scope):
    """(virtual_ids, device_ids): `None` for either means the whole room —
    `scope.scope` itself is `None` for an unresolvable declaration, the
    SAME fallback round 2 always had."""
    narrowed = getattr(scope, "scope", None)
    if narrowed is None:
        return None, None
    return frozenset(narrowed.virtual_ids), frozenset(narrowed.device_ids)


def _target_virtual_ids(host, virtual_ids):
    if host is None:
        return []
    ids = virtual_ids if virtual_ids is not None else set(host.virtuals)
    return [vid for vid in ids if host.virtuals.get(vid) is not None]


def _carrier_driving_elsewhere(host, virtual_ids, device_ids):
    """HOUS-372-3 item 2: a declared scope's own fixtures can be lit right
    now by a DIFFERENT, out-of-scope virtual (`tv-mapper` streaming to the
    kitchen sconces) rather than by any virtual this scope would touch.
    Darkening only the in-scope virtuals would then leave that active
    out-of-scope carrier lighting them all night — exactly the fault
    item 1 fixes on the way IN, but there is no snapshot to fix it on the
    way out, because `_black_out()` never touches that carrier at all.

    Rather than widen the scope to that carrier's own footprint (the
    Admiral's option 3 is "only the measured lights go dark"), this names
    the offending carrier so the caller can refuse up front. `None` when
    every in-scope device is either undriven or driven by an in-scope
    virtual — including the whole-room fallback (`virtual_ids is None` or
    `device_ids is None`), where there is no narrower scope to compare
    against."""
    if host is None or virtual_ids is None or device_ids is None:
        return None
    for virtual in host.virtuals.values():
        vid = getattr(virtual, "id", None)
        if vid in virtual_ids or not getattr(virtual, "active", False):
            continue
        segments = getattr(virtual, "segments", None) or []
        driven = {seg[0] for seg in segments
                 if isinstance(seg, (list, tuple)) and seg}
        if driven & device_ids:
            return vid
    return None


def _black_out(host, virtual_ids, snapshots: list) -> None:
    """Swap every named virtual's active effect for the shared black
    effect (deviation #32), IN MEMORY ONLY — never `_persist_soon`, never
    a `config.json` write (condition 2). Appends each (virtual_id, prior
    type, prior config, prior `active`) `restore()` needs to the
    CALLER-OWNED `snapshots` list, one at a time, only once that virtual
    has actually been swapped to black — so a virtual with no live effect
    (not actually driving anything) is skipped, not snapshot as "nothing",
    and a mid-loop exception on a LATER virtual still leaves every earlier
    virtual's own snapshot visible to the caller (it mutated the caller's
    list, not a local one lost with the exception) for `_rollback()` to
    restore. Recording `active` BEFORE the swap and passing
    `activate=<that value>` to `set_effect()` (HOUS-372-3) keeps a virtual
    that was attached but inactive (a stored effect under `active: false`,
    e.g. a kitchen sconce or TV backlight held under another virtual's
    scene) from being woken by the blackout — `set_effect()`'s own
    `activate=True` default would otherwise activate it here, and
    `Device.add_segments_batch` then deactivates every OTHER virtual
    streaming to that device (fx/VENDOR.md #29)."""
    from fx.virtuals import Virtuals

    for vid in virtual_ids:
        virtual = host.virtuals.get(vid)
        if virtual is None or virtual.active_effect is None:
            continue
        prior_type = virtual.active_effect.type
        prior_config = dict(virtual.active_effect.config)
        prior_active = bool(virtual.active)
        snapshots.append((vid, prior_type, prior_config, prior_active))
        effect = host.effects.create(ledfx=host,
                                     type=Virtuals.BLACKOUT_EFFECT_TYPE,
                                     config=dict(Virtuals.BLACKOUT_EFFECT_CONFIG))
        virtual.set_effect(effect, cut=True, activate=prior_active)


def _restore_effects(host, snapshots) -> None:
    """The exact reverse of `_black_out()` — every virtual it actually
    blacked gets its OWN prior effect and `active` value back, in memory,
    never re-read from `config.json` (which may be stale against what was
    live a moment ago only in the sense that it was ALREADY stale the
    instant this module blacked the virtual — restoring from disk here
    would be reading past this module's own in-memory write, never the
    house's). Passing `activate=<the snapshot's prior value>` (HOUS-372-3)
    keeps a virtual restored to a stored-inactive effect from being woken
    here either — the same #29 hazard `_black_out()` now avoids on the way
    in."""
    if host is None:
        return
    for vid, effect_type, config, prior_active in snapshots:
        virtual = host.virtuals.get(vid)
        if virtual is None:
            continue
        try:
            effect = host.effects.create(ledfx=host, type=effect_type,
                                         config=dict(config))
            virtual.set_effect(effect, cut=True, activate=prior_active)
        except Exception:                                # noqa: BLE001
            logger.exception("night redarken: could not restore %s's "
                             "effect after the redarken", vid)


async def _await_black(device_ids) -> bool:
    """Condition 5: wait for every device in `device_ids` to confirm its
    own last flushed frame is all-zero (`fx.device_output.last_flush_zero`)
    before the capture may start. `True` at once when there is nothing to
    confirm (no live stack, or a scope with no device ids at all) — the
    SAME vacuous-true the end-to-end gate test exercises with no host
    built at all. `False` on timeout: the caller refuses the night rather
    than measuring against an unconfirmed frame."""
    from fx import device_output

    ids = list(device_ids or [])
    if not ids:
        return True
    for did in ids:
        device_output.clear_flush_tracking(did)
    deadline = time.monotonic() + BLACK_FRAME_TIMEOUT_S
    while True:
        if all(device_output.last_flush_zero(did) is True for did in ids):
            return True
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(BLACK_FRAME_POLL_S)


async def quiesce_in_scope_device_before_power_off(device_id: str) -> bool:
    """HOUS-319-8 condition 7 — called by `night_power.owned()`'s own
    restore, for EVERY fixture it is about to power back off, right before
    that write. A no-op for every fixture but an IN-SCOPE one under a live
    redarken: for that one, stop its realtime stream
    (`WLEDDevice.wled.release_realtime()`, the same call a planned deactivate
    makes) and mark it withheld, so `night_power`'s own power-off (which
    this module's own stream otherwise never touches) is not immediately
    overridden by the black stream still driving it — `night_power.py`'s
    own recorded evidence: "the off only sticks once the stream is gone".

    Kept withheld through `restore()` (never un-suspended with the rest):
    the house layer's own mode-off withholding (`house_fixtures.py`) takes
    it over, once it resumes ticking un-suspended, with no window in
    between where the restored live effect could reach a fixture the mode
    means to keep off.

    HOUS-319-10 item 3 — marking a device withheld is not enough on its
    own while it is STILL in the redarken's suspended scope: `is_withheld()`
    reads False for any device `_device_suspended()` says yes to ("a
    capture must see every fixture it drives"), so without also EXCLUDING
    this one device from that scope, the very next render frame would
    re-enter it over the still-registered-suspended path, re-triggering the
    WLED's own realtime mode the `release_realtime()` call above just
    asked it to drop. So this also re-applies the output suspension at
    once, narrowed by `suspended_device_scope()`'s own now-updated view
    (which already excludes `stream_stopped`) — closing the gap from this
    call's own return, not from whenever the next supervisor tick happens
    to land."""
    if _active is None:
        return False
    device_ids = _active.device_ids
    if device_ids is not None and device_id not in device_ids:
        return False
    host = _host()
    device = host.devices.get(device_id) if host is not None else None
    if device is None:
        return False
    try:
        from fx import device_output
        wled = getattr(device, "wled", None)
        if wled is not None:
            # OFF THE EVENT LOOP (HOUS-372-15): one more blocking
            # `requests.post` wearing an `async def`, on the same
            # night-stop path as `night_power`'s own restore, which calls
            # this immediately before putting his switch back.
            await wled_offloop.call(wled.release_realtime)
        current = dict(device_output.withheld())
        current[device_id] = "night-mode-off"
        device_output.set_withheld(current)
        _active.stream_stopped.add(device_id)
        if device_output.suspended():
            device_output.suspend(True, scope=suspended_device_scope())
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: could not quiesce %s's stream "
                         "before its power-off", device_id)
        return False
    return True


@dataclass
class RedarkenResult:
    """What the darken did, in the shape the night's record carries it."""
    darkened: bool = False
    darkened_at: float = 0.0
    detail: str = ""
    #: `mapping_refusals`' own sentence when the darken could not happen. A
    #: darken that refuses is a DECLINED night, never a half-dark room —
    #: `darken()` always tries to leave the room exactly as it found it on
    #: any failure, same as `night_take.take_room`'s own promise.
    refusal: str = ""
    #: `take_scope.ScopeOutcome.as_dict()` — which fixtures this redarken
    #: was allowed to touch at all, and why (HOUS-319-1 revision round 2,
    #: item 2). `{}` on a darken that could not see a scope at all (which
    #: resolves to the whole room, exactly like a self-take's own `{}`).
    scope: dict = field(default_factory=dict)
    #: Which declared-config virtuals came up driving black — `TakeResult`'s
    #: own `blacked_out` field, same meaning: every in-scope virtual this
    #: darken actually swapped onto the black effect.
    blacked_out: list = field(default_factory=list)
    #: Kept for every record this module has ever written — a redarken
    #: never holds anything back any more (round 3, item C): nothing is
    #: EVER "loaded but not activated" here, because nothing is reloaded
    #: at all under option 3. Always `[]`.
    held_back: list = field(default_factory=list)
    #: Which virtuals stayed on their ORDINARY effect instead of blacking
    #: out — every out-of-scope virtual, always, under option 3: nothing
    #: outside the night's own scope is ever touched, so there is nothing
    #: here to keep "kept" against — it was simply never approached.
    kept_on_stored_effect: list = field(default_factory=list)
    announce: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"redarkened": self.darkened, "darkened_at": self.darkened_at,
                "detail": self.detail, "refusal": self.refusal,
                "scope": dict(self.scope),
                "blacked_out": list(self.blacked_out),
                "held_back": list(self.held_back),
                "kept_on_stored_effect": list(self.kept_on_stored_effect),
                "announce": list(self.announce)}


async def _rollback(host, snapshots, device_ids) -> None:
    """Best-effort undo for a darken that could not complete (condition 5's
    timeout, or an exception blacking a virtual) — put back whatever was
    already blacked, lift whatever suspension was already applied, and
    bring the engine back live. Never raises: a rollback that itself fails
    is logged and nothing else, the same discipline the rest of this
    module keeps."""
    from fx import device_output
    from spectra.services import engine

    try:
        _restore_effects(host, snapshots)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: rollback could not restore effects")
    try:
        device_output.suspend(False)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: rollback could not lift suspension")
    try:
        from fx import light_ownership
        from spectra.services.fx_executor import FacadeExecutor
        grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
        engine.go_live(FacadeExecutor(), grant)
    except Exception:                                   # noqa: BLE001
        logger.critical("night redarken: rollback could not bring the "
                        "engine back live — it may be dark and unmeasured "
                        "until the next take-back", exc_info=True)


async def darken(run_id: str, *, scope=None) -> RedarkenResult:
    """PUT A HELD ROOM'S SHOW ON PAPER FOR THE NIGHT. Never raises: a darken
    that cannot happen comes back as a refusal with a sentence, and the
    caller declines the night — the room is left exactly as this call found
    it, live and driving.

    `scope` is a `take_scope.ScopeOutcome` (or `None`, the whole room) —
    the SAME object `night_run.start()` already resolved from the night's
    declared items before deciding whether a take or a redarken was needed,
    threaded through unchanged. A redarken with NO resolvable scope keeps
    round 2's own fallback: every virtual blacks out, exactly as a
    self-take's own blackout, since there is no scope to narrow against.

    OPTION 3 (HOUS-319-5/6/7, this module's own docstring has the full
    reasoning): never tears the live stack down. `engine.go_dark()`, an
    in-memory black-effect swap on the in-scope virtuals only, an
    output-suspension scope narrowed to the in-scope devices, and a wait
    for every in-scope device's own confirmed-zero frame before this
    returns.

    `_active` (and `_redarken_run_id`) are set BEFORE the first
    `device_output.suspend()` call and its own await (HOUS-319-10 item 1b),
    not after `_await_black()` returns: a concurrent supervisor tick during
    that wait reads `suspended_device_scope()` through `_active`, and a
    `None` there (no `_active` yet) is read as the documented whole-room
    fallback — which wrongly widens the hold for the whole black-frame wait
    if this is set any later. Cleared again on any failure in this same
    try, so a darken that refuses never leaves a stale window open for
    nothing to ever close."""
    global _active, _redarken_run_id

    virtual_ids, device_ids = _resolve_ids(scope)
    scope_record = scope.as_dict() if scope is not None else {}
    host = _host()
    elsewhere = _carrier_driving_elsewhere(host, virtual_ids, device_ids)
    if elsewhere is not None:
        # HOUS-372-3 item 2: refuse before anything is touched, including
        # the snapshot file — this is not a darken that started and had to
        # unwind, it never starts at all.
        return RedarkenResult(
            refusal="carrier_driven_elsewhere", scope=scope_record,
            detail=mapping_refusals.night_redarken_carrier_driven_elsewhere(
                elsewhere))
    save_snapshot(run_id=run_id)
    from spectra.services import engine
    snapshots: list = []
    try:
        engine.go_dark()
        targets = _target_virtual_ids(host, virtual_ids)
        if host is not None:
            _black_out(host, targets, snapshots)
        _active = _ActiveRedarken(run_id=run_id, virtual_ids=virtual_ids,
                                  device_ids=device_ids, snapshots=snapshots)
        _redarken_run_id = run_id
        from fx import device_output
        device_output.suspend(True, scope=device_ids)
        if host is None:
            # Nothing to confirm with no live stack built at all — the
            # vacuous-true case every gate-only test in this module's own
            # test file exercises (there is no device for ANY id, named or
            # not, to ever flush a frame for).
            confirm_ids = set()
        elif device_ids is not None:
            confirm_ids = {d for d in device_ids if d in host.devices}
        else:
            confirm_ids = {d for d in host.devices
                          if not str(d).startswith("gap-")}
        confirmed = await _await_black(confirm_ids)
        if not confirmed:
            raise RuntimeError(
                "timed out waiting for every in-scope device's own "
                f"flushed frame to confirm black (after {BLACK_FRAME_TIMEOUT_S:.0f}s)")
    except Exception as exc:                            # noqa: BLE001
        logger.exception("night redarken: could not darken the held room")
        _active = None
        _redarken_run_id = None
        await _rollback(host, snapshots, device_ids)
        clear_snapshot()
        return RedarkenResult(
            refusal="redarken_failed", scope=scope_record,
            detail=mapping_refusals.night_redarken_failed(exc))
    darkened_at = time.time()
    detail = mapping_refusals.night_redarkened_the_room()
    result = RedarkenResult(darkened=True, darkened_at=darkened_at,
                            detail=detail, scope=scope_record,
                            blacked_out=[vid for vid, _t, _c, _a in snapshots])
    result.announce.append({"event": "redarkened", "at": darkened_at,
                            "detail": detail})
    logger.warning("night redarken: held room put on paper for night %s",
                   run_id)
    return result


@dataclass
class RestoreResult:
    restored: bool = False
    at: float = 0.0
    why: str = ""
    detail: str = ""
    verified: bool = False
    announce: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"restored": self.restored, "restored_at": self.at,
                "why": self.why, "detail": self.detail,
                "verified": self.verified, "announce": list(self.announce)}


async def restore(*, why: str, run_id: str = "") -> RestoreResult:
    """GIVE THE SHOW BACK TO THE HOUSE'S CURRENT MODE. Gated on the
    snapshot, never on the current engine state: this restores exactly what
    this module darkened, and a night that ran on a room never redarkened
    (an ordinary take, or a room that was already dark) returns
    `restored=False` having done nothing.

    IDEMPOTENT, AND SINGLE-ENTRY (HOUS-319-1 revision round 2, item 5): the
    abort path and the run task's own finish both call this, in an order
    nothing guarantees, and the snapshot is CLAIMED here, by
    `clear_snapshot()`'s own return value, before anything is touched:
    `clear_snapshot()` runs with no `await` inside it, so on asyncio's
    single-threaded event loop no second caller can observe the file
    between the check and the unlink — exactly one caller's
    `clear_snapshot()` call can return `True` for a given snapshot, and
    that caller is the one and only one that proceeds. A second, losing
    caller sees `False` and returns the same no-op this function already
    returns for a night that never redarkened.

    OPTION 3's own restore ORDER (condition 6): the in-scope virtuals' own
    effects come back FIRST, in memory, from `_active`'s own snapshot;
    THEN the per-device output suspension lifts for those devices (never
    for a device condition 7 stream-stopped — that one stays withheld
    until the house layer's own mode-off withholding takes it over); THEN
    `engine.go_live()` mints a fresh grant. No in-scope device can ever see
    an old (black) frame after its suspension lifts but before its
    restored effect's own first frame, because the effect is already back
    before the suspension that was hiding the OLD black frame even lifts.

    Never raises. A grant that could not mint, or `engine.go_live` itself
    raising, is reported as `verified=False` rather than hidden — the
    house stays dark-but-owned exactly as a plain restart with a broken
    config would, and this says so instead of claiming a restore that did
    not land."""
    global _active

    if not holding():
        return RestoreResult(why=why)
    if not clear_snapshot():
        # LOST THE CLAIM: another caller's `clear_snapshot()` already won
        # between our `holding()` read above and this line. Its restore is
        # the room's one and only restore for this night; ours is a no-op.
        return RestoreResult(why=why)
    state, _active = _active, None
    at = time.time()
    verified = False
    from spectra.services import engine
    try:
        host = _host()
        if state is not None:
            _restore_effects(host, state.snapshots)
        from fx import device_output
        # Suspension lifts outright for every device — a device condition
        # 7 stream-stopped is `is_withheld()` now, which short-circuits
        # `Device.update_pixels` BEFORE `device_output.apply()` is ever
        # reached (fx/devices/__init__.py), so whatever this call leaves
        # `_suspended` reading is irrelevant for it: it gets no frame at
        # all regardless, until the house layer's own mode-off withholding
        # takes it over on its next un-suspended tick.
        device_output.suspend(False)
        from fx import light_ownership
        from spectra.services.fx_executor import FacadeExecutor
        grant = light_ownership.mint_activation_grant(light_ownership.SPECTRA)
        engine.go_live(FacadeExecutor(), grant)
        verified = True
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: restoring the held room raised")
        verified = False
    detail = mapping_refusals.night_redarken_restored(why, verified=verified)
    result = RestoreResult(restored=True, at=at, why=why, detail=detail,
                           verified=verified)
    result.announce.append({"event": "restored", "at": at, "why": why,
                            "verified": verified, "detail": detail})
    (logger.warning if verified else logger.critical)(
        "night redarken: held room restored (%s)%s", why,
        "" if verified else " — NOT VERIFIED (see the log above)")
    return result


def merge_announcement(redarken: dict, restored: dict) -> dict:
    """Fold a restore's result into a night's `redarken` block WITHOUT
    losing the darken's own announcement — `night_take.merge_announcement`'s
    exact shape, kept as a second copy rather than a shared import because
    `redarken` and `take` are different record keys and a generic version
    buys nothing a one-line duplicate doesn't."""
    out = dict(redarken or {})
    restored = dict(restored or {})
    incoming = restored.pop("announce", [])
    out.update(restored)
    out["announce"] = list(out.get("announce") or []) + list(incoming)
    return out


@dataclass
class RecoveryResult:
    recovered: bool = False
    run_id: str = ""
    held_for_s: float = 0.0
    detail: str = ""
    night: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"recovered": self.recovered, "run_id": self.run_id,
                "held_for_s": round(self.held_for_s, 1),
                "detail": self.detail, "night": dict(self.night)}


async def recover_orphaned_redarken(*, stamp=None) -> RecoveryResult:
    """CROSS-CRASH BOOKKEEPING, SPLIT IN TWO (HOUS-319-1 revision round 2,
    item 4) — the room itself is given back to the house's current mode by
    the cold start's own, pre-existing call to `handover.resume_own_room()`
    a few lines after this runs (`spectra/app.py`'s lifespan). A process
    crash takes the WHOLE live stack down with it regardless of which
    redarken mechanism was running (option 3 changes nothing here: the
    render loop and this module's own `_active` bookkeeping live in the
    same process), so ownership was never touched and `resume_own_room()`
    already reactivates any room the record says SPECTRA owns, from the
    config this module never wrote to while alive. THIS function runs
    BEFORE that call and therefore cannot yet know whether it will succeed
    — so it stamps the orphaned night's record FAILED-BY-CRASH with its
    `redarken` block read `restored=False, verified=False` (an honest
    "not yet known", never a claim of a restore that has not happened) and
    drops the snapshot. `confirm_crash_resume()` below is the other half:
    called AFTER `resume_own_room()` actually runs, with its real result,
    to re-stamp the SAME record with what in fact happened.

    Called from `night_run.recover_orphaned_night()`, which runs before
    `resume_own_room()` for the same reason `night_take.recover_orphaned_take()`
    does — this module's own bookkeeping belongs ahead of anything that
    might act on the record it is about to correct, even though, unlike the
    self-take, nothing here would be WRONG if the order were reversed (no
    ownership transfer, nothing re-lit by this call). A no-op with nothing
    on disk, which is every ordinary start."""
    global _active, _redarken_run_id
    _active = None
    # A fresh process starts with `_redarken_run_id` at its own default
    # (`None`) regardless — this is only defensive belt-and-braces, never
    # load-bearing: nothing survives a crash to make it anything else.
    _redarken_run_id = None
    if not holding():
        return RecoveryResult()
    snapshot = load_snapshot() or {}
    run_id = str(snapshot.get("run_id") or "")
    darkened_at = float(snapshot.get("darkened_at") or 0.0)
    held_for = max(0.0, time.time() - darkened_at) if darkened_at else 0.0
    detail = mapping_refusals.night_redarken_crashed(run_id, held_for)
    logger.critical("night redarken: ORPHANED HELD-ROOM REDARKEN found at "
                    "startup (run %s, dark %.0fs) — ownership was never "
                    "touched; the ordinary resume brings the show back",
                    run_id or "?", held_for)
    clear_snapshot()
    result = RecoveryResult(recovered=True, run_id=run_id,
                            held_for_s=held_for, detail=detail)
    from spectra.services import night_run
    stamp = stamp or night_run.stamp_crashed_night
    # NOT YET KNOWN. `resume_own_room()` has not run yet — see
    # `confirm_crash_resume()`, which re-stamps this with the real outcome
    # once it has.
    pending_announce = {"restored": False, "restored_at": 0.0,
                        "why": WHY_CRASH, "detail": detail,
                        "verified": False,
                        "announce": [{"event": "restore_pending",
                                     "at": time.time(), "why": WHY_CRASH,
                                     "detail": detail}]}
    try:
        result.night = stamp(run_id, detail, redarken=pending_announce) or {}
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: could not stamp the orphaned "
                         "night %s — the record is left as it was", run_id)
    return result


async def confirm_crash_resume(run_id: str, verified: bool, *,
                               stamp=None) -> None:
    """THE OTHER HALF of `recover_orphaned_redarken()`'s bookkeeping
    (HOUS-319-1 revision round 2, item 4) — called from `spectra/app.py`'s
    lifespan immediately AFTER `handover.resume_own_room()` has actually
    run, with its real boolean result, so the orphaned night's `redarken`
    block stops reading "not yet known" and reads what in fact happened.

    ROUTED THROUGH `night_run.confirm_crashed_redarken()`, NOT
    `stamp_crashed_night()` (round 3, item 4): by the time this runs, the
    record `recover_orphaned_redarken()` stamped moments earlier already
    reads `state=failed`, so `stamp_crashed_night()`'s own STATE_RUNNING
    guard would silently refuse this update every time — it is a dedicated
    update path for exactly this already-crashed, already-matched record.

    A no-op with an empty `run_id` — `recover_orphaned_redarken()` found
    nothing on disk, so there is no record to confirm. Never raises: a
    stamp failure here is logged and nothing else, the same discipline
    `recover_orphaned_redarken()` itself keeps — the room's own state
    (verified or not) is already final by the time this runs; only the
    PAPERWORK can still fail."""
    if not run_id:
        return
    at = time.time()
    detail = mapping_refusals.night_redarken_restored(WHY_CRASH,
                                                       verified=verified)
    restore_announce = {"restored": True, "restored_at": at,
                        "why": WHY_CRASH, "detail": detail,
                        "verified": verified,
                        "announce": [{"event": "restored", "at": at,
                                     "why": WHY_CRASH, "verified": verified,
                                     "detail": detail}]}
    from spectra.services import night_run
    stamp = stamp or night_run.confirm_crashed_redarken
    try:
        stamp(run_id, detail, restore_announce)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: could not confirm the orphaned "
                         "night %s's resume outcome — the record stays "
                         "at 'not yet known'", run_id)
