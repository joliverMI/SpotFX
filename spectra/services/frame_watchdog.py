"""SPECTRA's systemd watchdog — frame-flush freshness as the liveness gate
(detection Option B carried across the S3 process split, as the scoping
report §3 promised: "the liveness predicate just changes from gate
completions to render loop flushed frames to devices recently").

After the split the render/write plane lives in THIS process, so
spectra.service gets its own Type=notify/WatchdogSec pair (deploy/
spectra.service) and this task feeds it: sd_notify("WATCHDOG=1") every
TICK_S ONLY while the predicate holds. The predicate itself is sampled
every SAMPLE_S and a render stall must hold for a continuous STALE_RUN_S
before the pings stop (see SAMPLE_S/STALE_RUN_S — the 2026-12-25 kill);
the trip then NAMES the stale virtuals, their ages and the active count,
in the log and in fire_history's durable "watchdog" bucket.

The signal source is the LIVENESS CONTRACT's own freshness marks
(live_host.FrameFreshness, stamped by the render loop's VirtualUpdateEvent
after assemble+flush) — the real path, never a parallel health counter.

The predicate is process-liveness-shaped, NOT the liveness endpoint's
healthy bit verbatim, because a systemd restart must plausibly fix whatever
stops the pings:

  live stack up, spectra owns     alive iff every ACTIVE virtual flushed
                                  within STALE_AFTER_S — stale frames here
                                  mean wedged render threads or a dead loop,
                                  which a restart does fix.
  live stack up, released owns    NOT alive — split-brain: a live stack
                                  without ownership is a rogue writer, and a
                                  restart tears it down (the record's gates
                                  then keep the reborn process dark). A live
                                  stack that ignored the panic release is
                                  exactly as wrong as one that never had
                                  ownership.
  live stack up, engine owns      NOT alive — split-brain, as above: another
                                  engine holds the lights.
  live stack up, handing-over     alive — the activation step of a handover
                                  legitimately runs a live stack before the
                                  record commits; the orchestrator owns every
                                  failure landing, the watchdog must not race
                                  it.
  live stack down                 alive — a dark process is a healthy
                                  process, WHATEVER the owner field says
                                  (spectra dark-but-owned, `engine` holding the
                                  lights, or a deliberately released room — all the same
                                  healthy-dark shape). Dark-but-owned only
                                  persists when the startup resume (handover.
                                  resume_own_room) FAILED — devices
                                  unreachable, seed missing — and a restart
                                  would just fail the same way; the alarm is
                                  the liveness endpoint's 503, and the
                                  watchdog must not restart-loop the service
                                  over it.

sd_notify is stdlib-only and dark-compatible: without Type=notify in the
unit, $NOTIFY_SOCKET is unset and every call is a no-op. (Deliberately
self-contained: spectra/ imports no spot-effects runtime module, so the
~15-line notify sender is duplicated from services/write_plane_watchdog.py
rather than shared through it.)

THE MAPPING HOLD. A capture run holds the room dark and lights one emitter
at a time. Where it lights a fixture's own strip, the device layer takes the
carrier in front of that strip off the air until the capture puts it back.
The liveness contract's activation gaps would name that carrier for the
whole run, so the capture path declares here what it took off the air, and
`mapping_hold()` answers which of those gaps are the hold working as
intended. The excuse is narrow and it expires: a stall still reads as
sickness. The systemd predicate above needs none of it, because it only
reads ACTIVE virtuals.

THE LET-GO WINDOW. A release and a stand-down move the record first and take
the stack down a few seconds later, so for those seconds a live stack reads
as split-brain. Each declares that window with `letting_go(owner)`: while it
runs, for at most LETTING_GO_BUDGET_S, a split-brain verdict at the owner it
moved the record to logs one WARNING and keeps the pings going, with no trip
record. The rule itself is unchanged: `evaluate_detail` still answers
split-brain, a dead-man already tripped stays tripped, another owner is not
excused, and a step still up past its budget trips exactly as before.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional

from fx import light_ownership

logger = logging.getLogger(__name__)

TICK_S = 30.0                # WatchdogSec=90 allows 2 missed ticks

#: HYSTERESIS (2026-12-25 watchdog kill, report §8 item 5 —
#: data/spectra-watchdog-1225/report.md). The predicate used to be sampled
#: ONCE every TICK_S and a single stale sample withheld a ping, so a stall
#: as short as two seconds was one coin-flip away from the first withheld
#: ping and two such coin-flips killed the process — which is exactly what
#: happened: three trips in 82 minutes, two of them clearing on the very
#: next tick, the third killing a process whose render threads the core dump
#: shows alive and pacing. The plane is now sampled every SAMPLE_S and pings
#: are withheld only after a CONTINUOUS stale run of STALE_RUN_S; ONE fresh
#: sample resets the run. WatchdogSec (deploy/spectra.service: 90) and
#: live_host.STALE_AFTER_S (2.0) are deliberately untouched — the report's
#: one "explicitly not recommended" fix is raising either of them, because
#: both hide the bookkeeping fault instead of fixing it. The run is well
#: inside TICK_S, so a REAL render death still stops the pings inside the
#: same budget it always did.
SAMPLE_S = 1.0
STALE_RUN_S = 6.0

#: The render-plane stall is the only verdict the run requirement applies
#: to. An ownership fault (a live stack while the record says `released`,
#: or any other split-brain) is a rogue writer, not a blip: it stops the
#: pings on the FIRST sample, exactly as before.
RENDER_STALE = "render_stale"
SPLIT_BRAIN = "split_brain"

#: fire_history bucket the trip is recorded in, so the detail SURVIVES the
#: kill — the param orphan watchdog's own precedent (spectra/app.py).
FIRE_HISTORY_BUCKET = "watchdog"
FIRE_HISTORY_KEY = "render-plane-dead-man"

_alarmed = False             # episode latch for the CRITICAL line
_stale_since: Optional[float] = None   # start of the current stale run
_last_ping_at: Optional[float] = None  # monotonic time of the last WATCHDOG=1


def reset_state() -> None:
    """Forget the episode latch, the stale run, the ping clock and every
    let-go window. For test isolation: all four are process state, so one
    test's tripped dead-man would otherwise be read by the next, and one
    test's window would excuse the next one's split-brain."""
    global _alarmed, _stale_since, _last_ping_at
    _alarmed = False
    _stale_since = None
    _last_ping_at = None
    _letting_go.clear()


def tripped() -> bool:
    """Is the dead-man currently withholding pings?"""
    return _alarmed

#: Seconds a capture may go with no live preview hold before its off-air
#: carriers read as gaps again. The hold opens only after the stand-ins are
#: up, closes before they are put away, and closes and reopens between
#: commissioning passes. It is also the longest a restore may take.
MAPPING_HOLD_GRACE_S = 30.0


@dataclass(eq=False)
class CaptureHold:
    """What one capture declared it did to the room."""
    stand_ins: tuple[str, ...]    # brought up by the capture
    off_air: tuple[str, ...]      # taken off the air by bringing those up
    declared_at: float = field(default_factory=time.monotonic)
    releasing_at: Optional[float] = None


_captures: list[CaptureHold] = []


def declare_capture(stand_ins: Iterable[str],
                    off_air: Iterable[str]) -> CaptureHold:
    hold = CaptureHold(tuple(stand_ins), tuple(off_air))
    _captures.append(hold)
    return hold


def release_capture(hold: Optional[CaptureHold]) -> None:
    """The restore has started: stand-ins go down before carriers come back,
    so from here the stand-ins are no longer expected to render."""
    if hold is not None:
        hold.releasing_at = time.monotonic()


def end_capture(hold: Optional[CaptureHold]) -> None:
    if hold in _captures:
        _captures.remove(hold)


def reset_captures() -> None:
    """Forget every declared capture. For test isolation: the list is process
    state, so one test's entry would otherwise be read by the next."""
    _captures.clear()


def mapping_hold(rendering: set[str],
                 seconds_since_held: float) -> Optional[dict]:
    """The healthy mapping hold in force right now, or None.

    `rendering` is the virtuals that are active and flushing fresh frames;
    `seconds_since_held` is 0.0 while the preview hold is live. A capture
    counts only while every stand-in renders and the room is held (or was
    within the grace); during its restore, only for the grace."""
    now = time.monotonic()
    healthy = []
    for c in _captures:
        if c.releasing_at is not None:
            if now - c.releasing_at <= MAPPING_HOLD_GRACE_S:
                healthy.append(c)
        elif (rendering.issuperset(c.stand_ins)
              and min(seconds_since_held,
                      now - c.declared_at) <= MAPPING_HOLD_GRACE_S):
            healthy.append(c)
    if not healthy:
        return None
    return {"stand_ins": sorted({v for c in healthy for v in c.stand_ins}),
            "off_air": sorted({v for c in healthy for v in c.off_air})}


#: Seconds a release or a stand-down may keep a live stack up after the
#: record moved. About 2 s is the observed gap; the release's own steps
#: before the teardown are bounded by the Hue fade and River's 15 s read
#: timeout, so 30 s covers them and still catches a wedged teardown well
#: inside WatchdogSec.
LETTING_GO_BUDGET_S = 30.0


@dataclass(eq=False)
class LettingGo:
    """One release's or stand-down's declared window."""
    owner: str                    # the owner the step moved the record to
    until: float                  # monotonic end of the budget
    warned: bool = False


_letting_go: list[LettingGo] = []


@contextmanager
def letting_go(owner: str,
               budget_s: float = LETTING_GO_BUDGET_S) -> Iterator[LettingGo]:
    """Around a release's or a stand-down's record move and teardown."""
    window = LettingGo(owner, time.monotonic() + budget_s)
    _letting_go.append(window)
    try:
        yield window
    finally:
        # reset_state() may have forgotten the window already.
        if window in _letting_go:
            _letting_go.remove(window)


def _letting_go_for(owner: str, now: float) -> Optional[LettingGo]:
    return next((w for w in _letting_go
                 if w.owner == owner and now < w.until), None)


def sd_notify(state: str) -> bool:
    """One sd_notify datagram to $NOTIFY_SOCKET; silent no-op (False) when
    the socket is unset — i.e. whenever the unit is not Type=notify."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(state.encode())
        return True
    except OSError as exc:
        logger.debug("sd_notify(%r) failed: %r", state, exc)
        return False


@dataclass(frozen=True)
class Verdict:
    """One sample's answer. `kind` says WHICH fault it is, because only the
    render-plane stall gets the stale-run requirement (see STALE_RUN_S)."""
    alive: bool
    reason: Optional[str] = None
    kind: Optional[str] = None


def evaluate_detail(owner: str, live_active: bool,
                    frames_fresh: bool) -> Verdict:
    """Pure predicate. See the module docstring for the case-by-case
    rationale; the executable spec pins every row."""
    if not live_active:
        return Verdict(True)
    if owner == light_ownership.SPECTRA:
        if frames_fresh:
            return Verdict(True)
        return Verdict(False, ("render plane stale: live stack up but active "
                               "virtuals stopped flushing frames"),
                       RENDER_STALE)
    if owner == light_ownership.HANDING_OVER:
        return Verdict(True)
    if owner == light_ownership.RELEASED:
        return Verdict(False, ("live stack up while released — the panic "
                               "release did not take; restart tears the "
                               "rogue writer down"), SPLIT_BRAIN)
    return Verdict(False, (f"split-brain: live stack up while owner={owner!r}"
                           " — restart tears the rogue writer down"),
                   SPLIT_BRAIN)


def evaluate(owner: str, live_active: bool,
             frames_fresh: bool) -> tuple[bool, Optional[str]]:
    """(alive, reason-if-not) — the shape the executable spec pins, kept
    byte-identical for every caller and every row."""
    verdict = evaluate_detail(owner, live_active, frames_fresh)
    return verdict.alive, verdict.reason


def _record_trip(stall: Optional[dict], reason: Optional[str],
                 stale_run_s: float) -> None:
    """Write the trip where it SURVIVES THE KILL. The 2026-12-25 diagnosis
    needed an 827 MB core dump because the CRITICAL line named nothing and
    nothing durable was written; fire_history's "watchdog" bucket is the
    param orphan watchdog's own precedent for exactly this (spectra/app.py).
    Fire-and-forget: a broken record must never break the dead-man."""
    try:
        from spectra.services import fire_history
        detail = {"reason": reason, "stale_run_s": round(stale_run_s, 3),
                  "stale_run_required_s": STALE_RUN_S,
                  "sample_s": SAMPLE_S, "tick_s": TICK_S}
        detail.update(stall or {})
        fire_history.record_fire(FIRE_HISTORY_BUCKET, FIRE_HISTORY_KEY, detail)
    except Exception:                                    # noqa: BLE001
        logger.exception("frame watchdog: fire_history record failed")


def _tick() -> None:
    """ONE sample. Called every SAMPLE_S by run_supervised(); the ping
    itself still goes out at most every TICK_S, so systemd sees exactly the
    cadence its WatchdogSec was set against."""
    global _alarmed, _stale_since, _last_ping_at
    from spectra.services.live_host import live

    now = time.monotonic()
    # A dark process is a healthy process whatever the record says, so the
    # cheap check comes first and the record is not re-read every second
    # while SPECTRA drives nothing.
    if not live.active:
        owner = light_ownership.SPECTRA
        verdict = evaluate_detail(owner, False, True)
        stall = None
    else:
        stall = live.render_stall()
        owner = light_ownership.load().owner
        verdict = evaluate_detail(owner, True, stall is None)

    if verdict.alive:
        _stale_since = None
        if _alarmed:
            _alarmed = False
            logger.warning("frame watchdog: render plane healthy again")
        if _last_ping_at is None or (now - _last_ping_at) >= TICK_S:
            _last_ping_at = now
            sd_notify("WATCHDOG=1")
        return

    # Not alive. A RENDER STALL must hold for a continuous STALE_RUN_S
    # before it costs a ping (report §8 item 5); every other verdict — a
    # rogue writer holding his lights while the record says released — is
    # not a blip and acts at once.
    if verdict.kind == RENDER_STALE:
        if _stale_since is None:
            _stale_since = now
            logger.warning(
                "frame watchdog: render plane read stale — %s; holding the "
                "pings for up to %.0fs more to see whether it is a blip "
                "(%s)", verdict.reason, STALE_RUN_S,
                live.describe_stall(stall))
        run_s = now - _stale_since
        if run_s < STALE_RUN_S:
            # Still inside the run: keep the pings going. A blip costs
            # nothing, which is the whole point.
            if _last_ping_at is None or (now - _last_ping_at) >= TICK_S:
                _last_ping_at = now
                sd_notify("WATCHDOG=1")
            return
    else:
        window = (_letting_go_for(owner, now)
                  if verdict.kind == SPLIT_BRAIN and not _alarmed else None)
        if window is not None:
            _stale_since = None
            if not window.warned:
                window.warned = True
                logger.warning(
                    "frame watchdog: live stack up while owner=%s, inside "
                    "the declared let-go window; it trips if the stack is "
                    "still up %.0fs from now", owner, window.until - now)
            if _last_ping_at is None or (now - _last_ping_at) >= TICK_S:
                _last_ping_at = now
                sd_notify("WATCHDOG=1")
            return
        _stale_since = now
        run_s = 0.0

    if not _alarmed:
        _alarmed = True
        logger.critical(
            "RENDER PLANE DEAD-MAN TRIPPED — %s; stale for a continuous "
            "%.1fs (required %.0fs); %s; watchdog pings withheld — systemd "
            "restarts SPECTRA if WatchdogSec is armed",
            verdict.reason, run_s, STALE_RUN_S, live.describe_stall(stall))
        _record_trip(stall, verdict.reason, run_s)
    # No sd_notify while tripped: cessation IS the actuation signal.


async def run_supervised() -> None:
    """Own asyncio task (the 2026-08-12 lesson: monitoring must not die with
    the monitored). A crashing tick is logged and retried; a crash-looping
    tick never reaches sd_notify, so persistent breakage still stops the
    pings — the supervisor cannot mask real death.

    Samples every SAMPLE_S (2026-12-25: continuous sampling between ticks,
    report §8 item 5) and pings at most every TICK_S."""
    global _last_ping_at
    reset_state()
    sd_notify("READY=1")   # Type=notify startup handshake
    sd_notify("WATCHDOG=1")
    _last_ping_at = time.monotonic()
    while True:
        try:
            _tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("frame watchdog tick crashed (retrying): %r", exc)
        await asyncio.sleep(SAMPLE_S)
