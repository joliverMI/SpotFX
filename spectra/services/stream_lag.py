"""THE DELIVERED STREAM'S OWN LAG, MEASURED LIVE — the one loop both runs
that need it share.

`capture_settings` (section SIX) carries the whole argument for why this
measurement exists and `stream_lag_crossing` is its pure half: a settle
tuned for a fast stream reads as NOISE on a slow one, and no read-back can
tell the two apart, because the lag lives upstream of every control a
session can read. This module is the LIVE half — step one lamp black->lit
once, watch the delivered frames, and hand the series to that pure
function.

WHY IT IS ITS OWN MODULE. It was written for the LEVER SELF-TEST
(`lever_selftest._measure_stream_lag`, 2026-09-23) and the COMMISSIONING
READ needs exactly the same measurement at its own, much larger, frame size
(`docs/CAPTURE_CLIENT_HOST.md`, and House's HOUS-372-8 review: a
commissioning reading waited a fixed 0.6 s while this camera's lag was
often 1.1-1.5 s, so two sconce readings "completed" and stored a wrong
result). A second copy of the loop in `commissioning` would be a second
thing to keep in step with the first; a shared loop here is the same
discipline every other piece of this path keeps.

IT READS, IT NEVER GATHERS. `session.grids` is the same timestamped ring
`CameraNegotiation.observed_fps` and `MappingSession.gather` already read
from, so a plain read has no side effect on anything else watching this
session — where a poll loop built on `gather()` would compete for the same
frames with whatever runs next.

AND IT IS MEASURED AT WHATEVER SIZE THE STREAM IS CURRENTLY HELD AT. Every
arriving frame appends to that ring whatever the negotiated frame size is
(`mapping_session.MappingSession._on_frame`), so a caller that has already
switched the camera to its own read size measures THAT stream — which is
the whole of House's point that the lever's 320x180 answer does not
describe a 1920x1080 read.
"""
from __future__ import annotations

from typing import Any, Optional

import numpy as np

from spectra.services import capture_settings


#: The shortest sleep the pre-roll poll will take. Only reached on the last
#: step of the pre-roll, where the remaining time is under one poll; it
#: exists so a clock that has already arrived cannot be asked to sleep a
#: negative or zero duration.
_MIN_SLEEP_S = 0.001


def grid_mean(grids: list) -> float:
    """One scalar out of however many grids a moment delivered — the mean
    pixel value across all of them. Pure arithmetic; `0.0` for nothing at
    all, which is a real value a dark room can legitimately produce and is
    never mistaken for "could not measure" here (that judgement belongs to
    `capture_settings.stream_lag_crossing`, which reasons about the whole
    SERIES, not one moment)."""
    if not grids:
        return 0.0
    return float(np.mean([np.asarray(g, dtype=np.float64).mean()
                          for g in grids]))


async def measure(program: Any, deps: Any, *, dark_step: str, lit_step: str,
                  dark_settle_s: float, heartbeat_timeout_s: float,
                  max_duration_s: Optional[float] = None
                  ) -> tuple[Optional[float], bool, bool, bool]:
    """WITH THE ROOM PUT DARK BY THIS CALL'S OWN `dark_step` — the same
    first-open-of-the-hold moment every capture run has always had — step
    the program's lamp black->lit ONCE (`lit_step`) and measure how long the
    delivered stream takes to show it.

    `dark_settle_s` is how long the room is held dark BEFORE the baseline
    window is taken, and it is the caller's to choose for a reason worth
    stating: the baseline must not be read while the delivered stream still
    shows whatever was lit before this call. A caller that cannot rule that
    out waits as long as the longest lag the protocol would accept
    (`capture_settings.STREAM_LAG_REFUSAL_S`) rather than its own ordinary
    settle.

    A STOP IS HONOURED THROUGHOUT (`session.run_abort`, 2026-12-26). This
    call outlasts the 4 s `abort()` waits before it hands the room back, so
    a measurement that never looked would keep writing to a room that is no
    longer SPECTRA's: measured, a stop 0.5 s into a reading had the sconce
    go full white at 4.3 s and the room re-darkened from 5.8 s to 8.9 s,
    after the night gave it back at 4.5 s. The pre-roll is therefore polled
    rather than slept through, the window loop checks between polls, and
    both return at once with no number. THE CALLER RE-READS `run_abort` and
    ends its run; nothing here decides what a stop means.

    Returns `(lag_s, supported, had_signal, held)`:

      * `supported=False` means this session exposes no such ring (every
        real production session does; only a test double built before this
        existed would not) and NOTHING was measured or written — the caller
        must not refuse on that, the same "did not say" distinction
        `capture_source.serves_fresh_frames` already draws.
      * `held=False` means the ROOM could not be held and so nothing was
        written or measured either. Reported separately from the two
        no-number cases below because "the hold refused" has its own, far
        better sentence (`mapping_refusals.hold_refusal`) and must never be
        reported as a slow stream.
      * `supported=True, lag_s=None, had_signal=True` is a REAL measurement
        of a real transition that never finished crossing inside the window.
      * `supported=True, lag_s=None, had_signal=False` means the lamp NEVER
        showed any light above its own dark baseline, at all — which is
        indistinguishable from a dead lamp, not evidence the STREAM is slow.
        A STOP returns this shape too, which is why a caller that cares
        checks `run_abort` before it reads the triple.
        What a caller does with that distinction is its own: the lever
        self-test proceeds unwidened rather than misattributing a no-signal
        camera to a transport problem, where the commissioning read refuses
        because its next act is a reading that gets STORED."""
    sess = deps.session
    grids = getattr(sess, "grids", None)
    if grids is None:
        return None, False, False, False
    held = await deps.open_hold(program, 1.0, step=dark_step,
                                heartbeat_timeout_s=heartbeat_timeout_s,
                                max_duration_s=max_duration_s)
    if not (held or {}).get("held"):
        return None, True, False, False
    # THE DARK PRE-ROLL, IN POLLS RATHER THAN ONE LONG SLEEP, so a STOP
    # arriving during it is noticed while the room is still only dark —
    # before the lit step writes. See the `run_abort` note in the docstring.
    ready_at = (deps.clock() + dark_settle_s
                + capture_settings.STREAM_LAG_BASELINE_S)
    while deps.clock() < ready_at and not getattr(sess, "run_abort", None):
        await deps.sleep(min(capture_settings.STREAM_LAG_POLL_S,
                             max(_MIN_SLEEP_S, ready_at - deps.clock())))
    if getattr(sess, "run_abort", None):
        return None, True, False, True
    write_at = deps.clock()
    baseline_from = write_at - capture_settings.STREAM_LAG_BASELINE_S
    baseline = grid_mean([g.grid for g in list(grids)
                          if getattr(g, "at_s", None) is not None
                          and baseline_from <= g.at_s <= write_at])
    await deps.open_hold(program, 1.0, step=lit_step,
                         heartbeat_timeout_s=heartbeat_timeout_s,
                         max_duration_s=max_duration_s)
    deadline = write_at + capture_settings.STREAM_LAG_SAMPLE_WINDOW_S
    # EVERY POST-WRITE SAMPLE, KEPT AS IT ARRIVES, and the crossing read
    # from the series ONCE at the end. Both halves of that are the fix of
    # 2026-12-26 (House's HOUS-372-10 review) and neither works alone:
    #
    #   KEPT, because the ring is BOUNDED (`mapping_session.GRID_RING`, 120
    #   frames — only 4 s at 30 fps, against a 6 s window), so a series
    #   re-read from it at the end would be missing exactly the early
    #   samples the crossing is looked for among.
    #
    #   ONCE AT THE END, because `stream_lag_crossing` takes the PLATEAU
    #   from the samples it is given, and early in the window the only
    #   post-write samples are still of the DARK room. Their plateau is the
    #   dark level plus whatever noise the camera has, so halfway to it is a
    #   hair above the baseline and the first faintly-brighter frame answers
    #   with a near-zero lag — and the settle then is not widened at all.
    #   Breaking on the first non-None answer is what did that: measured on
    #   his own records, a 0.001 grey-level wobble took 35 of 40 readings of
    #   a true 1.339 s lag too short, and the lever check's own Dec 23 run
    #   read 0.191 s and 0.044 s thirty-seven seconds before it read
    #   1.533 s. Watching the whole window costs the window; it is the only
    #   thing that makes the number mean anything.
    seen: dict[float, float] = {}
    brightest: Optional[float] = None
    while deps.clock() < deadline and not getattr(sess, "run_abort", None):
        await deps.sleep(capture_settings.STREAM_LAG_POLL_S)
        for g in list(grids):
            at_s = getattr(g, "at_s", None)
            if at_s is None or at_s < write_at or at_s in seen:
                continue
            value = grid_mean([g.grid])
            seen[at_s] = value
            brightest = value if brightest is None else max(brightest, value)
    if getattr(sess, "run_abort", None):
        # STOPPED MID-WINDOW. The series is partial and nothing is claimed
        # from it: the caller re-reads `run_abort` and ends the run.
        return None, True, False, True
    had_signal = brightest is not None and brightest > baseline
    lag = capture_settings.stream_lag_crossing(sorted(seen.items()),
                                               write_at, baseline)
    return lag, True, had_signal, True
