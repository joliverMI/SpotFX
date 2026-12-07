"""
SpotFX — xcorr per-play decision state machine (pure logic, no I/O).

Extracted from the inline gate cascade in
`auto_offset_service._detect_loop_xcorr` so the offline bench harness can
drive the EXACT production decision logic. All numeric gates, ordering, and
log lines are transcribed verbatim from the original loop; the service (or
the harness) performs the side effects described by each `WindowOutcome`
(engine snap, disk save, WS broadcast) and then calls `lock_and_stop()` with
the engine's post-snap play-best quality — that ordering matters, because the
original loop read `engine._play_best_quality` *after* this window's
apply_save had already run.

State owned here: global best (offset/quality/difficulty), confirmation
shifts (difficulty-weighted votes incl. anchor votes), OLD r samples and the
anti-correlated-baseline streak, and the measurement count. The post-loop
cluster-override + final save gates live in `finalize()`.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

# Report rec. 4: a NEW find counts as "stronger" than the OLD test point only
# when it beats it by at least this much r (a coin-flip tie is not evidence).
STRONGER_MIN_R_GAIN = 0.05


@dataclass
class SweepConfig:
    """Snapshot of every settings.* knob the decision cascade reads.
    Built once per play via `from_settings` — the live loop re-read settings
    each window, but they only change via the settings UI mid-play (rare and
    benign), so a per-play snapshot is behaviorally equivalent.
    """
    global_threshold: float
    old_correlating_floor: float
    old_correlating_margin: float
    save_confirm_tol_ms: int
    save_min_confirm: float
    save_min_confirm_anti: float
    save_min_quality: float
    single_save_r: float
    single_save_q: float
    single_save_far_r: float
    single_save_far_q: float
    far_jump_ms: int
    engine_snap_far_jump_ms: int
    engine_snap_far_jump_q: float
    lock_q: float
    lock_agree_windows: int
    # Phase 3: evidence accumulation (active only when an accumulator is
    # attached to the evaluator).
    accum_lock_mass: float = 1.6
    accum_dominance: float = 0.5
    # Report rec. 4 (the Ponle Dembow path): a save is withheld when this many
    # windows found one OTHER offset beating it on r. 0 = off.
    withhold_resave_min_repeats: int = 0

    @classmethod
    def from_settings(cls, settings) -> "SweepConfig":
        return cls(
            global_threshold=float(settings.xcorr_global_threshold),
            old_correlating_floor=float(getattr(settings, "xcorr_old_correlating_floor", 0.50)),
            old_correlating_margin=float(getattr(settings, "xcorr_old_correlating_margin", 0.20)),
            save_confirm_tol_ms=int(getattr(settings, "xcorr_save_confirm_tol_ms", 300)),
            save_min_confirm=float(getattr(settings, "xcorr_save_min_confirm", 2)),
            save_min_confirm_anti=float(getattr(settings, "xcorr_save_min_confirm_anti", 1.5)),
            save_min_quality=float(getattr(settings, "xcorr_save_min_quality", 0.50)),
            single_save_r=float(getattr(settings, "xcorr_single_window_save_r", 0.78)),
            single_save_q=float(getattr(settings, "xcorr_single_window_save_q", 0.70)),
            single_save_far_r=float(getattr(settings, "xcorr_single_window_save_far_r", 0.90)),
            single_save_far_q=float(getattr(settings, "xcorr_single_window_save_far_q", 0.85)),
            far_jump_ms=int(getattr(settings, "xcorr_far_jump_ms", 1000)),
            engine_snap_far_jump_ms=int(getattr(settings, "engine_snap_far_jump_ms", 1000)),
            engine_snap_far_jump_q=float(getattr(settings, "engine_snap_far_jump_q", 0.85)),
            lock_q=float(getattr(settings, "xcorr_lock_q", 0.75)),
            lock_agree_windows=int(getattr(settings, "xcorr_lock_agree_windows", 3)),
            accum_lock_mass=float(getattr(settings, "xcorr_accum_lock_mass", 1.6)),
            accum_dominance=float(getattr(settings, "xcorr_accum_dominance", 0.5)),
            withhold_resave_min_repeats=int(
                getattr(settings, "xcorr_withhold_resave_min_repeats", 0)),
        )


@dataclass
class SearchStage:
    name: str               # narrow | wide | global
    center_offset_ms: int   # OFFSET-domain center
    span_ms: int            # half-width

    @property
    def shift_bounds(self) -> tuple[int, int]:
        """Shift-domain (lo, hi) for xcorr_window_fft_full: offset range
        [c−span, c+span] ⇔ shift range [−c−span, −c+span]."""
        return (-self.center_offset_ms - self.span_ms,
                -self.center_offset_ms + self.span_ms)


class SearchLadder:
    """Phase 4 search escalation: narrow → wide → global. Starts narrow when
    the slot has history (centered on it + any observed cut-in), else wide.
    Escalates after N consecutive windows with no accepted NEW measurement,
    or immediately when the baseline is flagged anti-correlated. Never
    de-escalates within a play."""

    def __init__(self, *, history_center_ms: Optional[int],
                 wide_span_ms: int, narrow_span_ms: int,
                 global_span_ms: int, duration_ms: int,
                 escalate_after: int = 2) -> None:
        g_span = min(int(global_span_ms), max(int(duration_ms), int(wide_span_ms)))
        stages = []
        if history_center_ms is not None:
            stages.append(SearchStage("narrow", int(history_center_ms), int(narrow_span_ms)))
        stages.append(SearchStage("wide", int(history_center_ms or 0), int(wide_span_ms)))
        stages.append(SearchStage("global", 0, g_span))
        self.stages = stages
        self._idx = 0
        self._empty_streak = 0
        self.escalate_after = int(escalate_after)

    @property
    def current(self) -> SearchStage:
        return self.stages[self._idx]

    def note_window(self, found: bool) -> Optional[SearchStage]:
        """Record a window result. Returns the new stage when escalating."""
        if found:
            self._empty_streak = 0
            return None
        self._empty_streak += 1
        if (self._empty_streak >= self.escalate_after
                and self._idx < len(self.stages) - 1):
            self._idx += 1
            self._empty_streak = 0
            return self.current
        return None

    def escalate(self) -> Optional[SearchStage]:
        """Advance one stage manually (Phase 5 mismatch recovery: position
        re-syncs are small — the next stage almost always contains the
        truth, while global is where twins live)."""
        if self._idx < len(self.stages) - 1:
            self._idx += 1
            self._empty_streak = 0
            return self.current
        return None

    def escalate_to_global(self) -> Optional[SearchStage]:
        if self._idx < len(self.stages) - 1:
            self._idx = len(self.stages) - 1
            self._empty_streak = 0
            return self.current
        return None


@dataclass
class MonitorConfig:
    """Phase 5: continuous mismatch monitor knobs (sibling of SweepConfig —
    kept separate so the decision-differential selftest's SweepConfig
    transcription stays untouched)."""
    interval_ms: int = 2000
    span_ms: int = 4000
    min_r: float = 0.20
    confirm_checks: int = 2
    max_recoveries: int = 2
    spike_lookback_ms: int = 15000
    spike_halfwin_ms: int = 2500
    demote_q: float = 0.40
    accum_decay: float = 0.5

    @classmethod
    def from_settings(cls, settings) -> "MonitorConfig":
        return cls(
            interval_ms=int(getattr(settings, "xcorr_monitor_interval_ms", 2000)),
            span_ms=int(getattr(settings, "xcorr_monitor_span_ms", 4000)),
            min_r=float(getattr(settings, "xcorr_monitor_min_r", 0.20)),
            confirm_checks=int(getattr(settings, "xcorr_monitor_confirm_checks", 2)),
            max_recoveries=int(getattr(settings, "xcorr_monitor_max_recoveries", 2)),
            spike_lookback_ms=int(getattr(settings, "xcorr_monitor_spike_lookback_ms", 15000)),
            spike_halfwin_ms=int(getattr(settings, "xcorr_monitor_spike_halfwin_ms", 2500)),
            demote_q=float(getattr(settings, "xcorr_monitor_demote_q", 0.40)),
            accum_decay=float(getattr(settings, "xcorr_monitor_accum_decay", 0.5)),
        )


class MismatchMonitor:
    """Phase 5 wrong-lock detector. States: ok → suspect (1..K−1 consecutive
    low checks) → confirmed (returns 'confirmed' once, capped per play).

    Rules: a None rolling_r (flat/quiet span) is NEUTRAL — no increment, no
    reset (silence can't hide a wrong lock); an unlocked engine
    (play_best ≤ 0) resets (not-locked is not mismatch); recoveries are
    capped per play — after the cap the monitor keeps reporting state but
    never confirms again.
    """

    def __init__(self, cfg: MonitorConfig) -> None:
        self.cfg = cfg
        self.low_streak = 0
        self.recoveries = 0
        self.state = "ok"            # ok | suspect | recovering
        self.last_r: Optional[float] = None

    def note_check(self, rolling_r: Optional[float],
                   engine_play_best: float) -> str:
        """Returns 'none' or 'confirmed'."""
        self.last_r = rolling_r
        if rolling_r is None:
            return "none"
        if engine_play_best <= 0.0:
            self.low_streak = 0
            self.state = "ok"
            return "none"
        if rolling_r < self.cfg.min_r:
            self.low_streak += 1
            if (self.low_streak >= self.cfg.confirm_checks
                    and self.recoveries < self.cfg.max_recoveries):
                self.low_streak = 0
                self.recoveries += 1
                self.state = "recovering"
                return "confirmed"
            self.state = "suspect"
        else:
            self.low_streak = 0
            self.state = "ok"
        return "none"

    def recovery_done(self) -> None:
        self.state = "ok"


KEEP_SEARCHING_NOTHING_TO_FIND = "nothing_to_find"
KEEP_SEARCHING_NO_TIME_LEFT = "no_time_left"
KEEP_SEARCHING_USER_VERIFIED = "user_verified"
KEEP_SEARCHING_NOTHING_ADMISSIBLE = "nothing_admissible"


@dataclass
class KeepSearchingConfig:
    """Knobs for `KeepSearching`. `end_buffer_ms` is the planners' own
    no-window tail (`auto_offset_service._XCORR_END_BUFFER_MS`,
    `uscore_planner._END_BUFFER_MS`) and `max_overlap_ms` the U-Score
    planner's `_MAX_OVERLAP_MS` — handed in / mirrored rather than tuned
    separately, so a continued window lives by the same rules a planned one
    does. `tests/test_keep_searching.py` asserts both still agree."""
    enabled: bool = True
    interval_ms: int = 5000
    give_up_ms: int = 45000
    end_buffer_ms: int = 30000
    max_overlap_ms: int = 1000

    @classmethod
    def from_settings(cls, settings, *, end_buffer_ms: int) -> "KeepSearchingConfig":
        return cls(
            enabled=bool(getattr(settings, "xcorr_keep_searching_enabled", True)),
            interval_ms=int(getattr(settings, "xcorr_keep_searching_interval_ms", 5000)),
            give_up_ms=int(getattr(settings, "xcorr_keep_searching_give_up_ms", 45000)),
            end_buffer_ms=int(end_buffer_ms),
        )


class KeepSearching:
    """Continued search after the planned windows ran out WITHOUT a hard lock.

    WHY (2026-09-15, the Admiral: "if it has low confidence, it should keep
    spike detection on to try to get better"): a song's planned windows can
    all sit near its start (the U-Score planner mandates four before 40s and
    fills the rest only from windows that pass its uniqueness gates), and the
    sweep used to end the moment that queue drained. MAYDAY,
    2026-09-08: four windows in the first ~30s, `final offset=+1325ms
    Q=0.39`, a far jump distrusted for want of prior agreement, grade F —
    then `no reachable windows (pos=32611ms, dur=247339ms)` and silence for
    the remaining three and a half minutes.

    WHEN IT RUNS: only from the one exit where a play drains its planned
    queue and has NOT hard-locked (`_locked_via_stop` False). A play that
    locked — early, or after a drift-monitor recovery — never reaches it, so
    the lock path and the post-lock drift monitor are untouched.

    WHAT IT DOES: every `interval_ms` of song it asks for ONE spike-targeted
    window — `xcorr_core.mismatch_spike`, the same placement the drift
    monitor's recovery windows use — and the caller runs it through the
    sweep's ordinary per-window evaluation. Every gate (winner pick, envelope
    clip, snap stickiness, save gates, lock-and-stop) applies unchanged, so
    "adopting a better lock" is exactly the engine's own strictly-better-Q
    snap, and a hard lock hands the play to the normal post-lock path. Nothing
    here touches an offset or a threshold: it decides WHEN to measure and
    WHEN TO STOP, never what a measurement means.

    THE ENVELOPE CLIP HAS TO BE GIVEN TO A CONTINUED WINDOW, because the clip
    reads its envelope out of the planner's stored windows by exact bounds and
    a spike-placed window is never one of them — without it the clip would be
    a silent no-op, and continued windows land exactly where the planner
    found the song too self-similar to place one. So each accepted window is
    handed the envelope the U-Score planner assigns a window at that exact
    position (`uscore_planner.window_envelope`, the planner's own function,
    over its own full-song bands and beats built once when this search
    engages — `auto_offset_service.ContinuedEnvelopes`), registered in the
    evaluator's lookup under the window's bounds before it is evaluated. The
    clip itself is unchanged, including its cold-start skip.

    THAT ENVELOPE IS FLOORED ONLY WHERE THE PLANNER'S OWN GATE FAILED
    (`auto_offset_service._floored_envelope`). An envelope totalling under
    `uscore_planner._MIN_TOTAL_ENVELOPE_MS` (100ms) — a width the planner
    itself refuses as ineligible, and the one its FORCE-PICKED windows carry
    past that gate — is widened to the sweep's own agreement tolerance
    (`SweepConfig.save_confirm_tol_ms`, ±300ms). Every other envelope is used
    VERBATIM, on both sides: a side the planner measured narrower than 300ms
    is a twin it found 125-400ms away, and widening it would admit exactly
    that twin. Planned windows keep their stored envelopes untouched. Measured
    on his library (2026-09-16, read-only): 124 of 563 uscore-v8 songs carry a
    ZERO-WIDTH (0, 0) envelope on every planned window, zero-width is the
    most common width there is, and MAYDAY is one of them. Unfloored, such a
    song admits only a measurement equal to the engine's offset to the
    millisecond, and window measurements sit on a 25ms grid while progressive
    and anchor snaps do not — so after the first snap every continued window
    was clipped and the search could neither confirm nor correct. On those
    windows alone the floor RESTORES a bound that never worked rather than
    weakening one the planner measured, and 300ms stays under a one-beat twin
    at 120bpm (500ms), so a beat twin is still refused.

    THE CLIP HOLDS AT EVERY LADDER STAGE FOR A CONTINUED WINDOW
    (`auto_offset_service._envelope_exempt`). The ladder's global stage skips
    the clip for planned and drift-recovery windows, as it always did, but
    never for a continued one: the ladder reaches global without any clip
    firing — continued windows that find nothing count empty, the planned
    run may already have escalated, an anti-correlated baseline goes straight
    there — and with ~35 continued windows a song, an exempt global stage
    would hand the twin every one of them. THE TRADE-OFF, accepted knowingly:
    once the engine has snapped, a continued window can no longer make a
    LARGE correction the envelope rejects at its position. It only ever
    refuses an offset the planner deems unsafe THERE; a cold start still gets
    its big correction (the clip skips while the engine's play-best is 0);
    corrections and saves inside the envelope are untouched. It refuses
    probably-wrong locks, not better ones.

    A CLIPPED CONTINUED WINDOW LEAVES NO OTHER TRACE, because two consumers
    downstream of the clip would otherwise carry the twin past it:
      - the SEARCH LADDER does not hear it (`auto_offset_service.
        _ladder_hears`). Counted as an empty window, as a clipped planned one
        is, a run of them walks the ladder into the global stage, where
        every later continued window searches ±30s and a drift-recovery
        window after a lock is exempt from the clip;
      - the EVIDENCE ACCUMULATOR does not ingest its landscape
        (`SweepEvaluator.process_window(continued_window=True)`). The clip
        only nulls the discrete NEW, so the curve would still pile twin mass
        into the accumulator's own save and lock-and-stop, neither of which
        reads the envelope.
    Both are scoped to continued windows: a planned or drift-recovery window
    is handled exactly as it always was. Beyond the clip and those two,
    a continued window CHOOSES AND SAVES exactly like a planned one — its
    votes, snaps, per-window saves, the final save and lock-and-stop all
    count, by the owner's ruling ("it should save also").

    ANCHORS STAY A SECOND ADOPTION PATH, by decision. The sweep's per-frame
    anchor match (on whenever the Set List slot is not coarse-locked) keeps
    running while this search does, exactly as it does during post-lock
    monitoring: a candidate whose horizon passes after the planned windows
    ran out can still match, save through `_save_offset_from_anchor` (the
    engine's same strictly-better-Q gate, with the anchor's own quality
    boost) and add its vote to the evaluator — and a continued window that
    agrees with it can then hard-lock. This search neither adds nor gates
    that path.

    A play that engaged this search can end because its song changed, when
    `app_state` already describes the next song, so its end-of-play writes
    use the context the play started under (`auto_offset_service.
    PlayContext`); a play that never engaged it keeps reading live state.

    A window must not re-measure audio an earlier window of this play already
    measured (more than `max_overlap_ms` of overlap, the U-Score planner's own
    cap): the same seconds scored twice would cast the same vote twice and
    could manufacture agreement out of one measurement.

    It is admitted like a planned window: the caller dispatches it once the
    live clock passes its end plus the sweep's margin — the planned queue's
    own readiness rule, compared the same way, with no offset applied.

    IT TERMINATES, and each ending is a named give-up reason:
      nothing_to_find — `give_up_ms` of song passed since the search started
                        (or since its last usable measurement) without a
                        single continued window casting a confirmation vote.
                        A genuinely unlockable song lands here.
      no_time_left    — the song reached its last `end_buffer_ms`, where no
                        planned window is ever placed either.
      user_verified   — the stored offset is pinned by the user, so the sweep
                        can never move the engine: no better lock is
                        reachable, and searching would only burn work.
      nothing_admissible — consecutive continued windows, all CLIPPED
                        against the SAME engine offset, have spanned
                        `give_up_ms` of song — the same budget
                        `nothing_to_find` spends. A clipped window is not
                        nothing to find: it found something the envelope will
                        not let it adopt, and the OLD measurement at the
                        engine's offset still casts votes, so without this
                        rule `nothing_to_find` never arrives and such a play
                        measures a window every interval to `no_time_left`.
                        It is not faster than that budget because a clip is a
                        property of the STRETCH — continued windows sit where
                        the planner already judged the song too self-similar,
                        and a clearer section later can still measure the
                        truth inside the envelope and lock — and because a
                        clipped window has not learned nothing: its OLD vote
                        still feeds the sweep's agreement, `lock_and_stop`
                        and the final cluster save. An unclipped window, or
                        the engine's offset moving, starts the run again; a
                        window discarded unmeasured leaves it alone.
    A song that keeps producing usable measurements without ever locking
    keeps trying until `no_time_left` — that is the ask, "keep trying across
    the rest of the song", bounded by the song itself.
    """

    def __init__(self, cfg: KeepSearchingConfig, *, verification: str,
                 started_ms: int, duration_ms: int,
                 evaluated: list[tuple[int, int]]) -> None:
        self.cfg = cfg
        self.verification = verification
        self.started_ms = int(started_ms)
        self.duration_ms = int(duration_ms or 0)
        self.evaluated: list[tuple[int, int]] = [(int(s), int(e)) for s, e in evaluated]
        self.last_evidence_ms = self.started_ms
        self.next_attempt_ms = self.started_ms + int(cfg.interval_ms)
        self.pending: Optional[tuple[int, int]] = None
        self.attempts = 0
        self.windows_run = 0
        self.clip_streak_started_ms: Optional[int] = None
        self.clip_streak_last_ms: Optional[int] = None
        self.clip_engine_offset_ms: Optional[int] = None

    def give_up_reason(self, t_now_ms: int) -> Optional[str]:
        if self.verification == "user_verified":
            return KEEP_SEARCHING_USER_VERIFIED
        if t_now_ms >= self.duration_ms - self.cfg.end_buffer_ms:
            return KEEP_SEARCHING_NO_TIME_LEFT
        if self.clips_exhausted():
            return KEEP_SEARCHING_NOTHING_ADMISSIBLE
        if t_now_ms - self.last_evidence_ms >= self.cfg.give_up_ms:
            return KEEP_SEARCHING_NOTHING_TO_FIND
        return None

    def clips_exhausted(self) -> bool:
        """The current run of clipped windows against one engine offset has
        spanned the give-up budget of song."""
        if self.clip_streak_started_ms is None or self.clip_streak_last_ms is None:
            return False
        return self.clip_streak_last_ms - self.clip_streak_started_ms >= int(self.cfg.give_up_ms)

    def wants_window(self, t_now_ms: int) -> bool:
        """True when it is time to place the next window."""
        return self.pending is None and t_now_ms >= self.next_attempt_ms

    def admits(self, win_start: int, win_end: int) -> bool:
        if win_end <= win_start:
            return False
        for s, e in self.evaluated:
            if min(win_end, e) - max(win_start, s) > self.cfg.max_overlap_ms:
                return False
        return True

    def offer(self, t_now_ms: int, window: Optional[tuple[int, int]]) -> bool:
        """One placement attempt. `window` is the spike-targeted candidate,
        or None when the recent span had nothing to aim at. Returns True when
        it was accepted and is now pending."""
        self.attempts += 1
        self.next_attempt_ms = int(t_now_ms) + int(self.cfg.interval_ms)
        if window is None or not self.admits(int(window[0]), int(window[1])):
            return False
        self.pending = (int(window[0]), int(window[1]))
        return True

    def take_ready(self, t_now_ms: int, margin_ms: int) -> Optional[tuple[int, int]]:
        """The pending window once the live clock has passed its end plus the
        margin — the planned queue's readiness rule — else None."""
        if self.pending is None or t_now_ms < self.pending[1] + margin_ms:
            return None
        ready, self.pending = self.pending, None
        return ready

    def note_window(self, t_now_ms: int, window: tuple[int, int], *,
                    evidence: bool, clipped: Optional[bool] = None,
                    engine_offset_ms: Optional[int] = None) -> None:
        """A continued window was evaluated. `evidence` = it cast at least one
        confirmation vote (a measurement cleared the global r threshold).
        `clipped` = the envelope clip refused its NEW measurement, against
        `engine_offset_ms`; None = it was discarded without a measurement."""
        self.evaluated.append((int(window[0]), int(window[1])))
        self.windows_run += 1
        if evidence:
            self.last_evidence_ms = int(t_now_ms)
        if clipped is None:
            return
        if not clipped:
            self.clip_streak_started_ms = None
            self.clip_streak_last_ms = None
            self.clip_engine_offset_ms = None
            return
        offset = None if engine_offset_ms is None else int(engine_offset_ms)
        if self.clip_streak_started_ms is None or offset != self.clip_engine_offset_ms:
            self.clip_streak_started_ms = int(t_now_ms)
            self.clip_engine_offset_ms = offset
        self.clip_streak_last_ms = int(t_now_ms)


@dataclass
class WindowOutcome:
    """Everything the caller needs to perform this window's side effects."""
    win_start: int
    win_end: int
    # Winner
    win_offset: int
    win_quality: float
    win_r: float
    is_new: bool
    is_global_best: bool
    displacement_threshold: float
    # NEW candidate after the envelope clip (None when rejected/absent)
    new_result: Optional[tuple[int, float]]
    new_offset_ms: int
    new_r: float
    new_quality: float
    envelope_clipped: bool
    # OLD candidate
    old_offset_ms: int
    old_r: float
    old_quality: float
    difficulty: float
    # Side effects for the caller
    engine_snap: Optional[tuple[int, float, bool]]   # (offset, quality, bypass_drift_cap)
    disk_save: Optional[tuple[int, float, str, bool]]  # (offset, quality, source, bypass)
    # Diagnostics
    agree_now: float
    baseline_anti_corr: bool
    # The accumulated-evidence peak behind a "sweep-accum" `disk_save`: how
    # many windows agree, and this window's r at that peak. The engine's
    # drift cap reads them as its second opinion when the peak's own Q is
    # low (services/trigger_engine.py's accum bypass). None for every other
    # disk_save source, and None when no save was decided.
    accum_support: Optional[int] = None
    accum_sanity_r: Optional[float] = None


@dataclass
class FinalDecision:
    """Post-loop result: what to persist and report."""
    best_offset: int
    best_quality: float
    best_difficulty: float
    n_measurements: int
    disk_save: Optional[tuple[int, float, str, bool]]  # (offset, quality, source, bypass)
    is_drifting: Optional[bool]   # None = not enough meaningful OLD samples
    baseline_anti_corr: bool


class SweepEvaluator:
    """Per-play xcorr decision state machine. See module docstring."""

    def __init__(
        self,
        cfg: SweepConfig,
        *,
        uri: str,
        verification: str,
        play_type: str,
        seed_offset_ms: int,
        envelope_lookup: Optional[dict[tuple[int, int], tuple[int, int]]] = None,
        accumulator=None,   # services.xcorr_evidence.EvidenceAccumulator | None
    ) -> None:
        self.cfg = cfg
        self.uri = uri
        self.verification = verification
        self.play_type = play_type
        self.envelope_lookup = envelope_lookup or {}
        # Phase 3: when an accumulator is attached, disk saves and
        # lock-and-stop read the accumulated evidence function instead of
        # the discrete confirmation clusters. None = legacy behavior.
        self.accumulator = accumulator
        self._last_accum_save_offset: Optional[int] = None

        self.best_quality: float = -1.0
        # Seed best_offset with the stored offset for this slot so the post-loop
        # save defaults to "no change" if nothing convincingly displaces it.
        # (best_quality stays at -1.0 — we don't seed it, otherwise legitimate
        # corrections at lower Q than the historical lock could never displace.)
        self.best_offset: int = int(seed_offset_ms)
        self.best_difficulty: float = 0.0
        self.n_measurements: int = 0
        # (shift_ms, weight) pairs from windows where r >= xcorr_global_threshold.
        # Weight is the window's `difficulty` (intrinsic uniqueness). Both NEW
        # and OLD candidates are tracked when above threshold — even when a
        # candidate loses the per-window displacement gate, it still counts
        # toward cluster detection.
        self.confirmation_shifts: list[tuple[int, float]] = []
        # Per-window OLD r values — drives the "OLD is broken" detector.
        self.old_r_samples: list[float] = []
        self.baseline_anti_corr: bool = False
        self._anti_neg_streak: int = 0
        self._last_agree_now: float = 0.0
        # Report rec. 4: per window, a NEW measurement that scored higher r
        # than the OLD test point at a DIFFERENT offset — whether or not the
        # gates let it win (displacement floor, envelope clip, drift cap).
        # (new_offset, new_r, old_offset, old_r). See stronger_elsewhere().
        self.stronger_measurements: list[tuple[int, float, int, float]] = []
        self.withheld_save: Optional[dict] = None

    # ── Anchor / progressive votes ────────────────────────────────────────────
    def add_anchor_vote(self, offset_ms: int, weight: float) -> None:
        """The anchor's offset becomes a vote in the sweep's cluster gate.
        Weight = match_r × eligible_count (cross-validation strength)."""
        self.confirmation_shifts.append((int(offset_ms), float(weight)))
        if self.accumulator is not None:
            self.accumulator.add_gaussian(int(offset_ms), float(weight))

    def add_progressive_vote(self, offset_ms: int, weight: float) -> None:
        """A progressive early-match vote (same dual bookkeeping as anchor)."""
        self.confirmation_shifts.append((int(offset_ms), float(weight)))
        if self.accumulator is not None:
            self.accumulator.add_gaussian(int(offset_ms), float(weight))

    def note_mismatch_confirmed(self, decay: float = 0.5) -> None:
        """Phase 5: a confirmed live mismatch means this play's converged
        state is suspect. Haircut best_quality so corrective windows can
        become global-best again, and decay accumulated evidence so the
        wrong peak can be out-voted by fresh measurements. Deliberately
        does NOT set baseline_anti_corr — that would relax save gates and
        bypass drift caps on a possibly-false confirmation (e.g. a DJ
        edit); the dynamic window's OLD eval feeds the anti-corr streak
        organically instead. That non-relaxation is the disk-damage
        firewall."""
        if self.best_quality > 0:
            self.best_quality *= float(decay)
        if self.accumulator is not None:
            self.accumulator.decay(float(decay))
        self._last_accum_save_offset = None

    # ── Per-window evaluation ─────────────────────────────────────────────────
    def process_window(
        self,
        win_start: int,
        win_end: int,
        *,
        difficulty: float,
        new_result: Optional[tuple[int, float]],
        old_r: Optional[float],
        stored_offset_ms: int,
        stored_quality: float,
        engine_current_offset_ms: int,
        engine_play_best_quality: float,
        landscape=None,   # xcorr_core.Landscape | None (FFT path, Phase 3)
        envelope_exempt: bool = False,   # global-stage search (Phase 4): the
                                         # U-Score envelopes were vetted only
                                         # over ±12 beats — skip the clip
        continued_window: bool = False,  # placed by KeepSearching, not planned
    ) -> WindowOutcome:
        """Evaluate one completed window. `stored_offset_ms` is the OLD test
        point (the engine's runtime offset, or the disk median fallback);
        `stored_quality` is the slot's stored quality used for the
        displacement threshold. `landscape` feeds the evidence accumulator
        when one is attached — except a `continued_window` whose NEW the
        envelope clipped: that window sits where the planner found the song
        too self-similar to place one, so its landscape is not evidence."""
        cfg = self.cfg

        if old_r is not None:
            old_quality = round(old_r * difficulty, 3)
        else:
            old_r, old_quality = 0.0, 0.0
        self.old_r_samples.append(float(old_r))
        # Track consecutive negative-OLD-r windows. When this hits 3+, the
        # loaded baseline is provably wrong for this play and the downstream
        # gates relax to allow a corrective save.
        if old_r is not None and old_r < -0.05:
            self._anti_neg_streak += 1
            if self._anti_neg_streak >= 3 and not self.baseline_anti_corr:
                self.baseline_anti_corr = True
                logger.info(
                    "Auto-offset xcorr: baseline flagged anti-correlated for %s "
                    "(%d consecutive windows with OLD r<0) — relaxing save gates",
                    self.uri, self._anti_neg_streak,
                )
        else:
            self._anti_neg_streak = 0

        if new_result is not None:
            new_offset_ms, new_r = new_result
            new_quality = round(new_r * difficulty, 3)
        else:
            new_offset_ms, new_r, new_quality = 0, 0.0, 0.0
        # Recorded BEFORE the envelope clip: a clipped find is still a
        # measurement the play made (El Efecto's +12 s finds were all clipped).
        if (new_result is not None
                and new_r >= cfg.global_threshold
                and new_r > old_r + STRONGER_MIN_R_GAIN
                and abs(int(new_offset_ms) - int(stored_offset_ms)) > cfg.save_confirm_tol_ms):
            self.stronger_measurements.append(
                (int(new_offset_ms), float(new_r), int(stored_offset_ms), float(old_r)))

        # Round 9.5: envelope clip. Each window has a precomputed safe-shift
        # range — outside it, the matcher's peak likely landed on a twin
        # rather than the truth. Reject the NEW measurement when it falls
        # outside `engine_current ± envelope`. Skip the clip during cold-start
        # (engine has not snapped yet this play) so a far-from-loaded truth
        # can still be discovered.
        envelope_clipped = False
        if new_result is not None and engine_play_best_quality > 0.0 and not envelope_exempt:
            env = self.envelope_lookup.get((win_start, win_end))
            if env is not None:
                _safe_neg, _safe_pos = env
                _rel = new_offset_ms - engine_current_offset_ms
                if _rel < _safe_neg or _rel > _safe_pos:
                    logger.info(
                        "xcorr reject: window [%d–%d]ms envelope clip — NEW %+dms "
                        "(%+dms from engine %+dms) outside [%+d, %+d] for %s",
                        win_start, win_end, new_offset_ms, _rel, engine_current_offset_ms,
                        _safe_neg, _safe_pos, self.uri,
                    )
                    envelope_clipped = True
                    new_result = None
                    new_offset_ms, new_r, new_quality = 0, 0.0, 0.0

        # ── Pick winner for this window ───────────────────────────────────
        # NEW must beat OLD's r by displacement_threshold to displace.
        base_threshold = stored_quality / 10.0
        displacement_threshold = base_threshold * (1.5 if self.play_type == "skip" else 1.0)
        displacement_threshold = min(displacement_threshold, 0.10)
        # Round 8 — OLD-aware displacement floor. When OLD is positively
        # correlating, a NEW measurement at a DIFFERENT offset only deserves
        # to displace if it beats OLD by a wide margin.
        if old_r >= cfg.old_correlating_floor:
            displacement_threshold = max(displacement_threshold, cfg.old_correlating_margin)
        if new_result is not None and new_r > old_r + displacement_threshold:
            win_offset, win_quality, win_r, is_new = new_offset_ms, new_quality, new_r, True
        else:
            win_offset, win_quality, win_r, is_new = stored_offset_ms, old_quality, old_r, False

        is_global_best = win_quality > self.best_quality
        if is_global_best:
            self.best_quality = win_quality
            self.best_offset = win_offset
            self.best_difficulty = difficulty

        # Multi-window confirmation: record BOTH the per-window winner AND any
        # losing candidate that cleared the global threshold.
        seen: set[int] = set()
        _prev_shifts_len = len(self.confirmation_shifts)  # round 9: snapshot for engine-snap stickiness gate
        if win_r >= cfg.global_threshold:
            self.confirmation_shifts.append((win_offset, float(difficulty)))
            seen.add(win_offset)
        if (new_result is not None
                and new_r >= cfg.global_threshold
                and new_offset_ms not in seen):
            self.confirmation_shifts.append((new_offset_ms, float(difficulty)))
            seen.add(new_offset_ms)
        if (old_r >= cfg.global_threshold
                and stored_offset_ms not in seen):
            self.confirmation_shifts.append((stored_offset_ms, float(difficulty)))

        self.n_measurements += 1

        # Phase 3: feed the full landscape into the evidence accumulator
        # (offset domain = −shift), weighted by window difficulty. The
        # envelope clip above only nulls the discrete NEW result — the curve
        # itself is still evidence.
        if (self.accumulator is not None and landscape is not None
                and not (continued_window and envelope_clipped)):
            self.accumulator.add_curve(
                -np.asarray(landscape.shifts_ms, dtype=float),
                landscape.r, float(difficulty),
            )

        # ── Engine snap decision (round 9 stickiness gate) ─────────────────
        engine_snap: Optional[tuple[int, float, bool]] = None
        if self.verification != "user_verified" and win_r >= cfg.global_threshold:
            displacement = abs(int(win_offset) - engine_current_offset_ms)
            skip_snap = False
            if displacement > cfg.engine_snap_far_jump_ms:
                agreeing = sum(
                    1 for s, _w in self.confirmation_shifts[:_prev_shifts_len]
                    if abs(s - win_offset) <= cfg.save_confirm_tol_ms
                )
                cold_start = engine_play_best_quality == 0.0
                allow = (
                    agreeing >= 1
                    or win_quality >= cfg.engine_snap_far_jump_q
                    or (cold_start and self.baseline_anti_corr)
                )
                if not allow:
                    logger.info(
                        "Engine: skip snap — far jump %+dms (Δ=%dms, Q=%.2f) without prior agreement for %s",
                        int(win_offset), displacement, float(win_quality), self.uri,
                    )
                    skip_snap = True
            if not skip_snap:
                engine_snap = (int(win_offset), float(win_quality), self.baseline_anti_corr)

        # ── Per-window DISK save decision ───────────────────────────────────
        if self.baseline_anti_corr:
            _save_min_confirm = cfg.save_min_confirm_anti
        else:
            _save_min_confirm = cfg.save_min_confirm
        _agree_now = sum(
            w for s, w in self.confirmation_shifts
            if abs(s - self.best_offset) <= cfg.save_confirm_tol_ms
        )
        self._last_agree_now = _agree_now
        # Single-window high-r escape hatch, tiered by distance from the
        # sweep's current best offset (round 8).
        if self.best_quality > 0.5:
            is_far_jump = abs(win_offset - self.best_offset) > cfg.far_jump_ms
        else:
            is_far_jump = False
        if is_far_jump:
            eff_r, eff_q = cfg.single_save_far_r, cfg.single_save_far_q
        else:
            eff_r, eff_q = cfg.single_save_r, cfg.single_save_q

        disk_save: Optional[tuple[int, float, str, bool]] = None
        accum_support: Optional[int] = None
        accum_sanity_r: Optional[float] = None
        single_escape = (is_global_best and self.verification != "user_verified"
                         and win_r >= eff_r and win_quality >= eff_q)
        if self.accumulator is not None:
            # Phase 3: the accumulated-evidence peak replaces the discrete
            # cluster vote. The single-window high-r escape survives as an
            # explicit special case (one great window can't reach the mass
            # bar alone). Repeat saves of the same peak are suppressed.
            peak = self.accumulator.dominant()
            sanity_r = (landscape.r_at(-peak.offset_ms)
                        if (peak is not None and landscape is not None) else None)
            if (peak is not None
                    and self.verification != "user_verified"
                    and peak.mass >= cfg.accum_lock_mass
                    and peak.dominance >= cfg.accum_dominance
                    and peak.support >= 2
                    and sanity_r is not None
                    and sanity_r >= cfg.global_threshold
                    and peak.offset_ms != self._last_accum_save_offset):
                logger.info(
                    "Auto-offset xcorr: SAVING accumulated-evidence peak — %+dms mass=%.2f dom=%.2f support=%d sanity_r=%.2f for %s",
                    peak.offset_ms, peak.mass, peak.dominance, peak.support,
                    sanity_r, self.uri,
                )
                disk_save = (peak.offset_ms, max(0.0, self.best_quality),
                             "sweep-accum", self.baseline_anti_corr)
                accum_support = int(peak.support)
                accum_sanity_r = float(sanity_r)
                self._last_accum_save_offset = peak.offset_ms
            elif single_escape:
                tag = "far-jump" if is_far_jump else "near"
                logger.info(
                    "Auto-offset xcorr: SAVING single-window high-r [%s] — %+dms r=%.2f Q=%.2f (accum %s, but r≥%.2f & Q≥%.2f)",
                    tag, win_offset, win_r, win_quality,
                    f"mass={peak.mass:.2f}" if peak else "empty", eff_r, eff_q,
                )
                disk_save = (win_offset, win_quality, "sweep-single", self.baseline_anti_corr)
        elif (is_global_best
                and self.verification != "user_verified"
                and _agree_now >= _save_min_confirm):
            disk_save = (self.best_offset, self.best_quality, "sweep", self.baseline_anti_corr)
        elif single_escape:
            tag = "far-jump" if is_far_jump else "near"
            logger.info(
                "Auto-offset xcorr: SAVING single-window high-r [%s] — %+dms r=%.2f Q=%.2f (cluster %.2f<%.1f, but r≥%.2f & Q≥%.2f)",
                tag, win_offset, win_r, win_quality, _agree_now, _save_min_confirm,
                eff_r, eff_q,
            )
            disk_save = (win_offset, win_quality, "sweep-single", self.baseline_anti_corr)
        elif is_global_best and self.verification != "user_verified":
            logger.info(
                "Auto-offset xcorr: per-window save deferred — %+dms only weighted=%.2f/%.1f within ±%dms (r=%.2f<%.2f or Q=%.2f<%.2f for single-win)",
                self.best_offset, _agree_now, _save_min_confirm, cfg.save_confirm_tol_ms,
                win_r, cfg.single_save_r, win_quality, cfg.single_save_q,
            )

        if disk_save is not None:
            _held = self.stronger_elsewhere(int(disk_save[0]))
            if _held is not None:
                self._log_withheld(int(disk_save[0]), _held, "per-window")
                if disk_save[2] == "sweep-accum":
                    self._last_accum_save_offset = None
                disk_save = None
                accum_support = None
                accum_sanity_r = None

        return WindowOutcome(
            win_start=win_start, win_end=win_end,
            win_offset=win_offset, win_quality=win_quality, win_r=win_r,
            is_new=is_new, is_global_best=is_global_best,
            displacement_threshold=displacement_threshold,
            new_result=new_result, new_offset_ms=new_offset_ms,
            new_r=new_r, new_quality=new_quality,
            envelope_clipped=envelope_clipped,
            old_offset_ms=stored_offset_ms, old_r=old_r, old_quality=old_quality,
            difficulty=difficulty,
            engine_snap=engine_snap, disk_save=disk_save,
            agree_now=_agree_now, baseline_anti_corr=self.baseline_anti_corr,
            accum_support=accum_support, accum_sanity_r=accum_sanity_r,
        )

    # ── Lock-and-stop (call AFTER applying this window's engine snap) ─────────
    def lock_and_stop(self, engine_play_best_quality: float) -> bool:
        """True when the engine has snapped at high Q AND the evidence agrees
        on the offset — the marginal value of trailing windows is nil."""
        if self.accumulator is not None:
            peak = self.accumulator.dominant()
            if (engine_play_best_quality >= self.cfg.lock_q
                    and peak is not None
                    and peak.mass >= self.cfg.accum_lock_mass
                    and peak.dominance >= self.cfg.accum_dominance):
                logger.info(
                    "Auto-offset xcorr: lock-and-stop at Q=%.2f — accum peak %+dms mass=%.2f dom=%.2f for %s",
                    engine_play_best_quality, peak.offset_ms, peak.mass,
                    peak.dominance, self.uri,
                )
                return True
            return False
        if (engine_play_best_quality >= self.cfg.lock_q
                and self._last_agree_now >= self.cfg.lock_agree_windows):
            logger.info(
                "Auto-offset xcorr: lock-and-stop at Q=%.2f after %.1f agreeing weight (≥%d) for %s",
                engine_play_best_quality, self._last_agree_now,
                self.cfg.lock_agree_windows, self.uri,
            )
            return True
        return False

    def _finalize_cluster(self, cfg: SweepConfig) -> Optional[tuple[int, float, str, bool]]:
        """Legacy weighted-cluster save gate (pre-Phase-3) — the final
        authority when no accumulator is attached, and the Phase-5 fallback
        when a post-recovery accumulator hasn't rebuilt enough mass.
        Save guard: don't pollute the stored offset with weak or
        one-window-only measurements. Cluster confirmation_shifts within
        ±tol and prefer the most-agreed cluster when it beats
        best_offset's agreement."""
        if self.baseline_anti_corr:
            min_confirm = cfg.save_min_confirm_anti
        else:
            min_confirm = cfg.save_min_confirm

        def _agree_weight(target: int) -> float:
            return sum(w for s, w in self.confirmation_shifts
                       if abs(s - target) <= cfg.save_confirm_tol_ms)

        cluster_weights: dict[int, float] = {}
        for s, _w in self.confirmation_shifts:
            cluster_weights[s] = _agree_weight(s)
        best_cluster_centre = (max(cluster_weights, key=cluster_weights.get)
                               if cluster_weights else self.best_offset)
        best_cluster_weight = cluster_weights.get(best_cluster_centre, 0.0)
        best_offset_agree = _agree_weight(self.best_offset)

        # Prefer cluster centre when its weighted agreement strictly beats
        # the single-best-Q offset's.
        if best_cluster_weight > best_offset_agree and best_cluster_weight >= min_confirm:
            cluster_members = [s for s, _w in self.confirmation_shifts
                               if abs(s - best_cluster_centre) <= cfg.save_confirm_tol_ms]
            save_offset = int(round(sum(cluster_members) / len(cluster_members)))
            save_quality = self.best_quality
            logger.info(
                "Auto-offset xcorr: cluster override — saving %+dms (cluster weight=%.2f) "
                "instead of single-best %+dms (weight=%.2f)",
                save_offset, best_cluster_weight, self.best_offset, best_offset_agree,
            )
        else:
            save_offset = self.best_offset
            save_quality = self.best_quality

        agree = _agree_weight(save_offset)

        if save_quality < cfg.save_min_quality:
            logger.info(
                "Auto-offset xcorr: NOT saving — best Q=%.2f < min %.2f "
                "(measured=%+dms, stored offset unchanged)",
                save_quality, cfg.save_min_quality, save_offset,
            )
            return None
        if agree < min_confirm:
            logger.info(
                "Auto-offset xcorr: NOT saving — weighted %.2f confirmed "
                "%+dms within ±%dms (need %.1f) "
                "(measured Q=%.2f, stored offset unchanged)",
                agree, save_offset, cfg.save_confirm_tol_ms, min_confirm, save_quality,
            )
            return None
        return (save_offset, save_quality, "sweep", self.baseline_anti_corr)

    # ── Report rec. 4: never re-save a capped value over a stronger one ──────
    def stronger_elsewhere(self, save_offset_ms: int) -> Optional[dict]:
        """A repeated measurement that beat `save_offset_ms` on r, or None.

        Counts only windows whose OLD test point WAS (within the confirm
        tolerance) the offset about to be saved — so an early window that
        merely beat a stale loaded offset on the way to this very save never
        counts against it — and whose NEW landed elsewhere. When at least
        `withhold_resave_min_repeats` of those NEW finds agree with one
        another (±tolerance), the play repeatedly measured something better
        than what it is about to save, and the sweep's own gates (displacement
        floor, envelope, drift cap) kept it from moving there: Ponle Dembow
        re-saving +1,225 ms while seven windows found +6,225 at r 0.77-0.84.
        Saving then would only re-confirm the capped value; the save is
        withheld and the stored offset left to the whole-song check
        (services/whole_song_check.py)."""
        n_min = int(self.cfg.withhold_resave_min_repeats)
        if n_min <= 0:
            return None
        tol = int(self.cfg.save_confirm_tol_ms)
        rel = [(no, nr, orr) for no, nr, oo, orr in self.stronger_measurements
               if abs(oo - save_offset_ms) <= tol and abs(no - save_offset_ms) > tol]
        if len(rel) < n_min:
            return None
        best: list[tuple[int, float, float]] = []
        for centre, _nr, _orr in rel:
            members = [m for m in rel if abs(m[0] - centre) <= tol]
            if len(members) > len(best):
                best = members
        if len(best) < n_min:
            return None
        return {
            "offset_ms": int(np.median([m[0] for m in best])),
            "count": len(best),
            "median_new_r": float(np.median([m[1] for m in best])),
            "median_old_r": float(np.median([m[2] for m in best])),
        }

    def _log_withheld(self, save_offset_ms: int, held: dict, where: str) -> None:
        self.withheld_save = {"save_offset_ms": int(save_offset_ms), **held}
        logger.warning(
            "Auto-offset xcorr: NOT saving %+dms (%s) — %d window(s) measured %+dms "
            "at median r %.2f against %.2f at %+dms and the sweep's gates kept it there; "
            "stored offset left for the whole-song check for %s",
            save_offset_ms, where, held["count"], held["offset_ms"],
            held["median_new_r"], held["median_old_r"], save_offset_ms, self.uri,
        )

    # ── Post-loop finalization ────────────────────────────────────────────────
    def finalize(self) -> FinalDecision:
        """Cluster-override + final save gates (the post-loop logic)."""
        cfg = self.cfg

        # OLD-anti-correlated detector: majority of meaningful OLD samples
        # negative → the stored baseline doesn't fit this play.
        is_drifting: Optional[bool] = None
        if self.old_r_samples:
            meaningful = [r for r in self.old_r_samples if abs(r) > 0.05]
            neg_count = sum(1 for r in meaningful if r < -0.10)
            if meaningful:
                is_drifting = neg_count >= max(2, len(meaningful) // 2)

        disk_save: Optional[tuple[int, float, str, bool]] = None
        if self.verification == "user_verified":
            logger.info(
                "Auto-offset xcorr: user_verified — NOT saving "
                "(measured=%+dms Q=%.2f, stored offset unchanged)",
                self.best_offset, self.best_quality,
            )
        elif self.accumulator is not None:
            # Phase 3: final save reads the accumulated evidence function.
            # No drift-cap bypass evidence here, by design, not oversight:
            # the bypass (services/trigger_engine.py's apply_save) needs a
            # sanity_r — this window's landscape.r_at(-peak.offset_ms), a
            # property of the LAST window's landscape, which process_window
            # only receives as a per-call argument and this evaluator never
            # retains. Recomputing it post-loop would mean re-running a
            # cross-correlation, and a stale or substitute r would weaken
            # the very gate that keeps the correct refusals (e.g. a late
            # far-jump at low Q) refused. This save still reaches disk and
            # shapes the next play's baseline — the part that matters once
            # the play has ended — it just does so with the engine's
            # in-song drift cap in force, same as any other sweep-window
            # save mid-play.
            peak = self.accumulator.dominant()
            if (peak is not None
                    and peak.mass >= cfg.accum_lock_mass
                    and peak.dominance >= cfg.accum_dominance
                    and peak.support >= 2
                    and self.best_quality >= cfg.save_min_quality):
                disk_save = (peak.offset_ms, self.best_quality,
                             "sweep-accum", self.baseline_anti_corr)
            else:
                logger.info(
                    "Auto-offset xcorr: accum peak below save gates %s (need mass≥%.1f dom≥%.1f support≥2, Q=%.2f≥%.2f) — trying cluster fallback",
                    (f"{peak.offset_ms:+d}ms mass={peak.mass:.2f} dom={peak.dominance:.2f} "
                     f"support={peak.support}") if peak else "empty",
                    cfg.accum_lock_mass, cfg.accum_dominance,
                    self.best_quality, cfg.save_min_quality,
                )
                # Phase 5: cluster fallback. After a mismatch recovery the
                # accumulator's mass was deliberately decayed — the few
                # post-recovery windows may not rebuild it past the mass bar
                # even when they clearly agree. The pre-Phase-3 weighted
                # cluster gate (≥2.0 within ±300ms) is the battle-tested
                # arbiter for exactly that "few but agreeing" situation.
                disk_save = self._finalize_cluster(cfg)
        else:
            disk_save = self._finalize_cluster(cfg)

        if disk_save is not None:
            _held = self.stronger_elsewhere(int(disk_save[0]))
            if _held is not None:
                self._log_withheld(int(disk_save[0]), _held, "final")
                disk_save = None

        return FinalDecision(
            best_offset=self.best_offset,
            best_quality=self.best_quality,
            best_difficulty=self.best_difficulty,
            n_measurements=self.n_measurements,
            disk_save=disk_save,
            is_drifting=is_drifting,
            baseline_anti_corr=self.baseline_anti_corr,
        )
