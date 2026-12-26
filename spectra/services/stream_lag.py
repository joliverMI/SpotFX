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
    await deps.sleep(dark_settle_s)
    await deps.sleep(capture_settings.STREAM_LAG_BASELINE_S)
    write_at = deps.clock()
    baseline_from = write_at - capture_settings.STREAM_LAG_BASELINE_S
    baseline = grid_mean([g.grid for g in list(grids)
                          if getattr(g, "at_s", None) is not None
                          and baseline_from <= g.at_s <= write_at])
    await deps.open_hold(program, 1.0, step=lit_step,
                         heartbeat_timeout_s=heartbeat_timeout_s,
                         max_duration_s=max_duration_s)
    deadline = write_at + capture_settings.STREAM_LAG_SAMPLE_WINDOW_S
    lag: Optional[float] = None
    had_signal = False
    while deps.clock() < deadline:
        await deps.sleep(capture_settings.STREAM_LAG_POLL_S)
        samples = [(g.at_s, grid_mean([g.grid])) for g in list(grids)
                   if getattr(g, "at_s", None) is not None]
        after = [v for t, v in samples if t >= write_at]
        had_signal = bool(after) and max(after) > baseline
        lag = capture_settings.stream_lag_crossing(samples, write_at, baseline)
        if lag is not None:
            break
    return lag, True, had_signal, True
