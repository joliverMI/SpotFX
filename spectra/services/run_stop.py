"""THE STOP THAT OUTLIVES A STAGE — one night, one latch.

WHY THIS EXISTS (HOUS-372-12, House's review of the night code, and it
predates every current branch: live 15feed82 does the same). A night that
runs a calibration walks several stages inside ONE act — the lever
self-test, the pose check, then the queue's readings — and the only stop
signal those stages shared was `mapping_session`'s own `run_abort`, which
EVERY ONE OF THEM CLEARED WHEN IT STARTED. So a stop arriving in the lever
self-test was wiped by the pose check, a stop in the pose check was wiped
by the first reading, and `capture_queue.new_run` wiped `capture_queue.
stop()` on its way into the queue. House drove it on the synthetic camera
and counted the writes after `night_run.abort(MORNING)` had already given
the room back: the rest of the lever test, the whole pose check and both
readings still lit and darkened the room, and the items nobody reached were
recorded `ok`.

THE FIX IS A SECOND SIGNAL WITH A DIFFERENT LIFETIME, not a fifth place
that remembers to check the first one. `run_abort` stays exactly what it
was — A STAGE'S OWN in-flight flag, cleared by the stage that is about to
use it — and this module owns the one fact a stage may not clear: THIS
RUN WAS STOPPED.

HOW IT CANNOT LEAK INTO A LATER RUN (House's watch-item 1: "a stop from an
earlier run could refuse every later run on that session"). The latch is
not a boolean anybody has to remember to reset. It is a COUNTER that only
ever goes up, plus a token naming the count a run began at — so "was I
stopped" is `the counter moved since I began`, which is false for every
run that began afterwards by arithmetic rather than by hygiene. A run
mints its token at its start (`begin`), and the token is the live one until
the next `begin` or an `end`.

WITH NO TOKEN INSTALLED NOTHING IS GATED. `stopped()` returns "" when no
run is live, so every caller that is not inside a run — a pressed map on
the /rooms page, every existing test double — behaves exactly as it did
before this module existed.

Who writes it: `night_run.abort()`, THE ONE STOP ENDPOINT, which already
owns `session.run_abort` and `capture_queue.stop()`; this is its third
limb and it is set in the same breath as the other two.

Who mints a token: `night_run.start()`, ONCE per night, the only act this
latch protects. A pressed calibration started outside a night (`POST
/calibrations/{cal_id}/run`, `calibration_runs._run_declared`) mints no
token of its own — it is scoped to his captain's requirement, a stop
during a NIGHT, not a general-purpose latch for every caller of the stages
below, so a pressed calibration's stages run exactly as before this
module existed: `stopped()` reads "" with no token installed.

Who reads it: the stages that light his room — `lever_selftest`,
`pose_fingerprint`, `room_mapping`, `commissioning` — before they start and
between their own steps, `capture_queue.run_queue` before every item, and
`calibration_runs` between the pose check and the queue. Every one of
those reads is live for a pressed calibration too, but harmless without a
token: "" comes back whether or not a night is running, same as before.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

#: HOW MANY STOPS HAVE REACHED THE CAPTURE SIDE, ever, in this process.
#: Monotonic, never reset — which is the whole mechanism: a token compares
#: against the value it was minted at, so a stop can only ever be "mine" to
#: a run that was already going when it arrived.
_count: int = 0
#: …and the sentence the last one carried, in `mapping_refusals`' own words
#: (his morning routine reads differently from a touched light). Meaningless
#: without `_count`; read only through a token.
_detail: str = ""

#: THE ONE LIVE RUN'S TOKEN — `mapping_session.current` /
#: `capture_queue.current` / `night_run.current`'s own idiom, for the same
#: reason: the stages that need it are several calls deep and threading it
#: through every signature would make "did somebody remember to pass it"
#: the thing that keeps his room dark.
current: Optional["Token"] = None


@dataclass(frozen=True)
class Token:
    """One run's claim on the stop latch: the count it began at."""

    count: int

    @property
    def stopped(self) -> str:
        """The stop's own sentence if one arrived since this run began,
        otherwise "". Truthy exactly when this run has been stopped."""
        return _detail if _count > self.count else ""


def stop(detail: str) -> int:
    """A STOP REACHED THE CAPTURE SIDE. Called by `night_run.abort()`
    beside `session.run_abort` and `capture_queue.stop()`, and never
    conditionally: a stop with no night to stop still has to be recorded,
    because the night it would have stopped may be seconds from starting.

    Returns the new count, for a caller that wants to log it."""
    global _count, _detail
    _count += 1
    _detail = str(detail or "the run was stopped")
    logger.warning("run stop: latched (#%d) — %s", _count, _detail)
    return _count


def begin() -> Token:
    """Mint and install this run's token. Called ONCE per night, at its
    start, by `night_run.start()` — the only act this latch protects. A
    pressed calibration started outside a night never calls this, so it
    mints no token and is not latch-protected: `stopped()` reads "" for it,
    same as before this module existed.

    It overwrites whatever was installed, which is the second half of the
    no-leak property: even a night that forgot to `end` cannot refuse the
    next one."""
    global current
    current = Token(count=_count)
    return current


def end(token: Optional[Token] = None) -> bool:
    """This act is over; nothing is gated until the next `begin`.

    `token` names which act is ending, so a late `end` from an act that has
    already been superseded cannot clear the live one. Omitted, it clears
    whatever is installed — which is what a decline path, where no act ever
    really started, wants."""
    global current
    if current is None:
        return False
    if token is not None and current is not token:
        return False
    current = None
    return True


def stopped() -> str:
    """The live run's stop sentence, or "" — including when no run is
    live, which is what keeps every non-run caller unchanged."""
    return current.stopped if current is not None else ""


def seed(sess) -> None:
    """A STAGE IS STARTING: clear the last stage's `run_abort`, EXCEPT a
    stop, which is the run's and not the stage's to forget.

    This is the one-line replacement for the four bare `sess.run_abort =
    None` statements House found (`lever_selftest.run_selftest`,
    `pose_fingerprint.measure`, `room_mapping.run_mapping`,
    `commissioning.run_commission`). Each of them is right about what it
    was for — a stale "the phone disconnected" from a stage that has since
    recovered must not refuse this one — and wrong only about a stop, so
    the fix is to re-seed rather than to delete the reset: the stage's own
    in-flight checks then meet the stop at its next capture boundary, with
    no second code path to keep in step."""
    if sess is None:
        return
    try:
        sess.run_abort = stopped() or None
    except Exception:                                  # noqa: BLE001
        logger.debug("run stop: this session will not hold run_abort",
                     exc_info=True)
