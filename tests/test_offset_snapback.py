"""The "recovered then snapped back" offset fault — data/offset-snapback/
report.md, 2026-12-04.

The Admiral: "audio offset is off the mark. On the debug page, it looked
like it recovered, and then snapped back to being wrong."

What the journal showed on Feint, Laura Brehm — We Won't Be Alone
(spotify:track:3AayefDdUFxivRs79bX7kV), played 20:06:14–20:09:30 EST: the
song loaded a 2026-08-09 baseline of +4903 ms, the sweep measured +7750 ms
from 43 s in, and the ACCUMULATED-EVIDENCE peak behind that measurement
passed the sweep's own disk gate four times (support 3 → 9, sanity r
0.89–0.92) — so each save landed on disk and pushed `shape_offset_updated`
to the Debug page, which showed it for a moment. The engine's in-song
drift cap then refused the very same value every time, because it judges a
snap on the sweep's per-window Q alone (0.63 < the 0.70 bypass) and the
jump was 2847 ms past the 2000 ms cap. The next 1 Hz `state` broadcast put
+4903 back on the page. Four recover/snap-back cycles, and the room ran
~2.85 s late for the whole play. The post-play whole-song check then agreed
with the refused value (33/36 windows, median r 0.89).

Two single-window far jumps in the same play — +20100 at Q 0.48 and +9125
at Q 0.52 — were refused and SHOULD stay refused: no accumulated peak
stood behind either one.

So: an accumulated peak with strong support and a sanity r at the
whole-song confirmation bar crosses the cap; everything else does not.
"""
from __future__ import annotations

import dataclasses

import pytest

from config import settings
from models.song_profile import SongProfile
from models.state import state
from services.trigger_engine import TriggerEngine

URI = "spotify:track:3AayefDdUFxivRs79bX7kV"

# Straight off the journal lines quoted in the report.
LOADED_MS = 4903          # load_profile: shape_offset_ms=+4903 Q=0.59
TRUTH_MS = 7750           # the sweep's accumulated peak, confirmed post-play
ACCUM_Q = 0.63            # max(0, best_quality) on every accum save this play
SANITY_R = 0.90           # landscape r at the peak (0.89–0.92 across the four)
SUPPORT = 4               # agreeing windows at 20:07:34 (3 → 9 over the play)


@pytest.fixture()
def clean_state():
    orig = {f.name: getattr(state, f.name) for f in dataclasses.fields(state)}
    state.current_track = None
    try:
        yield
    finally:
        for k, v in orig.items():
            setattr(state, k, v)


def _engine_mid_play() -> TriggerEngine:
    """An engine 43 s into We Won't Be Alone: the August baseline loaded,
    nothing accepted yet this play (every earlier sweep-window snap was
    refused, so `_play_best_quality` never left 0).

    `load_profile` derives both offsets from the song's sidecar, which the
    test suite deliberately cannot see (conftest points AUDIO_SHAPES_DIR at
    an empty tmp_path), so the loaded baseline is stamped here instead.
    """
    engine = TriggerEngine()
    engine.load_profile(
        SongProfile(spotify_uri=URI, title="We Won't Be Alone",
                    artist="Feint, Laura Brehm", duration_ms=234_000,
                    triggers=[]),
        track_uri=URI,
    )
    engine._shape_offset_ms = LOADED_MS
    engine._loaded_offset_ms = LOADED_MS
    assert engine._play_best_quality == 0.0
    return engine


# ── The save that should have been accepted ────────────────────────────────

def test_a_well_supported_accum_peak_crosses_the_drift_cap(clean_state):
    engine = _engine_mid_play()

    applied = engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-accum",
                                accum_support=SUPPORT, accum_sanity_r=SANITY_R)

    assert applied is True
    assert engine._shape_offset_ms == TRUTH_MS
    assert engine._held_snap is None, "nothing is being held — the snap landed"


def test_the_bypass_is_logged_with_the_evidence_that_earned_it(clean_state, caplog):
    engine = _engine_mid_play()

    with caplog.at_level("INFO", logger="services.trigger_engine"):
        engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-accum",
                          accum_support=SUPPORT, accum_sanity_r=SANITY_R)

    line = "\n".join(caplog.messages)
    assert "accum bypass" in line
    assert f"support={SUPPORT}" in line and "sanity_r=0.90" in line


# ── The refusals that were RIGHT and must survive ──────────────────────────

@pytest.mark.parametrize("offset_ms, quality", [(20100, 0.48), (9125, 0.52)])
def test_the_same_plays_single_window_far_jumps_stay_refused(
        clean_state, offset_ms, quality):
    """20:08:09 and 20:09:27 — no accumulated peak behind either, so the cap
    is the only thing standing between them and the room."""
    engine = _engine_mid_play()

    applied = engine.apply_save(URI, offset_ms, quality, source="sweep-window")

    assert applied is False
    assert engine._shape_offset_ms == LOADED_MS


def test_the_truth_offset_from_a_single_window_is_still_refused(clean_state):
    """The bypass is scoped to the EVIDENCE, not to the number. The same
    +7750 arriving as one window's guess has earned nothing."""
    engine = _engine_mid_play()

    applied = engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-window")

    assert applied is False
    assert engine._shape_offset_ms == LOADED_MS


@pytest.mark.parametrize("support, sanity_r, why", [
    (2, SANITY_R, "support below engine_accum_bypass_support"),
    (SUPPORT, 0.62, "sanity r below engine_accum_bypass_sanity_r"),
    (None, None, "the sweep reported no accumulated peak at all"),
])
def test_a_weak_accum_peak_does_not_cross_the_cap(clean_state, support, sanity_r, why):
    engine = _engine_mid_play()

    applied = engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-accum",
                                accum_support=support, accum_sanity_r=sanity_r)

    assert applied is False, why
    assert engine._shape_offset_ms == LOADED_MS


def test_the_cap_still_holds_inside_its_own_range(clean_state):
    """The bypass must not become a licence to ignore the cap: a snap that
    the cap would have ALLOWED anyway is unaffected, and one with no
    accumulated backing is still refused."""
    engine = _engine_mid_play()

    assert engine.apply_save(URI, LOADED_MS + 400, 0.40, source="sweep-window") is True
    assert engine._shape_offset_ms == LOADED_MS + 400


# ── The whole logged play, in order ────────────────────────────────────────

def test_the_logged_play_ends_on_the_offset_the_whole_song_check_confirmed(clean_state):
    """Every snap of the 20:06–20:09 play, in journal order. Before the fix
    the engine finished this sequence still on +4903 (grade F, lock_history
    `locked: false`); it must now finish on the accumulated peak the
    post-play whole-song vote agreed with."""
    engine = _engine_mid_play()
    landed: list[int] = []

    play = [
        # (offset, Q, source, support, sanity_r)
        (7750, 0.63, "sweep-window", None, None),    # 20:06:57
        (7748, 0.63, "sweep-accum", 3, 0.89),        # 20:07:27
        (7750, 0.63, "sweep-accum", 4, 0.90),        # 20:07:34
        (7751, 0.63, "sweep-accum", 6, 0.89),        # 20:07:46
        (20100, 0.48, "sweep-window", None, None),   # 20:08:09 — a false match
        (7752, 0.65, "sweep-accum", 9, 0.92),        # 20:08:04/:13
        (9125, 0.52, "sweep-window", None, None),    # 20:09:27 — a false match
    ]
    for offset, q, source, support, sanity_r in play:
        if engine.apply_save(URI, offset, q, source=source,
                             accum_support=support, accum_sanity_r=sanity_r):
            landed.append(offset)

    assert landed == [7748, 7752], (
        "the first accumulated peak lands, the next two repeat it at the same Q "
        "(the play-best gate holds them), the stronger Q 0.65 peak refines it, "
        "and neither far jump is ever applied"
    )
    assert engine._shape_offset_ms == 7752
    assert 20100 not in landed and 9125 not in landed


# ── finalize()'s own sweep-accum save carries no bypass evidence ──────────
# The per-window accum bypass needs a sanity_r (this window's
# landscape.r_at(peak)) that only exists while a window's landscape is in
# hand. SweepEvaluator.finalize() runs once, after the window loop ends,
# with no landscape — so its own sweep-accum branch cannot produce one. By
# design, not oversight: the save below still reaches disk, but the SAME
# accumulated peak that crosses the drift cap via the per-window path
# (test_a_well_supported_accum_peak_crosses_the_drift_cap) is held when it
# arrives through finalize() instead.

def _finalized_accum_peak():
    from services.xcorr_evidence import EvidenceAccumulator
    from services.xcorr_sweep import SweepConfig, SweepEvaluator

    cfg = SweepConfig(
        global_threshold=0.50, old_correlating_floor=0.50, old_correlating_margin=0.20,
        save_confirm_tol_ms=300, save_min_confirm=2.0, save_min_confirm_anti=1.5,
        save_min_quality=0.50, single_save_r=0.78, single_save_q=0.70,
        single_save_far_r=0.90, single_save_far_q=0.85, far_jump_ms=1000,
        engine_snap_far_jump_ms=1000, engine_snap_far_jump_q=0.85, lock_q=0.70,
        lock_agree_windows=3,
    )
    accumulator = EvidenceAccumulator(max_offset_ms=30_000)
    for _ in range(SUPPORT):
        accumulator.add_gaussian(center_ms=TRUTH_MS, mass=1.0)
    ev = SweepEvaluator(cfg, uri=URI, verification="auto_verified",
                        play_type="natural", seed_offset_ms=LOADED_MS,
                        accumulator=accumulator)
    ev.best_quality = ACCUM_Q
    return ev.finalize().disk_save


def test_finalize_sweep_accum_save_is_still_held_by_the_drift_cap(clean_state):
    disk_save = _finalized_accum_peak()
    assert disk_save is not None

    # The production end-of-play call site (services/auto_offset_service.py)
    # unpacks exactly these four values and forwards none of them as
    # accum_support/accum_sanity_r.
    offset_ms, quality, source, bypass = disk_save
    assert source == "sweep-accum"
    assert offset_ms == TRUTH_MS

    engine = _engine_mid_play()
    applied = engine.apply_save(URI, offset_ms, quality, source=source,
                                bypass_drift_cap=bypass)

    assert applied is False
    assert engine._shape_offset_ms == LOADED_MS


# ── What the Debug page is told ────────────────────────────────────────────

def test_a_refused_snap_is_published_for_the_page_to_show(clean_state):
    """Item 2 of the fix: the page must be able to say "measured +7750,
    engine +4903, held by the drift cap" instead of flashing the measured
    value and silently reverting. `shape_offset_held` is what lets it."""
    engine = _engine_mid_play()

    engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-window")

    held = engine._held_snap
    assert held is not None
    assert held["measured_ms"] == TRUTH_MS, "what the refused save measured"
    assert held["offset_ms"] == TRUTH_MS, "where the engine would have moved (trim 0 here)"
    assert held["loaded_ms"] == LOADED_MS
    assert held["drift_ms"] == TRUTH_MS - LOADED_MS
    assert held["cap_ms"] == int(settings.engine_in_song_drift_cap_ms)
    assert held["source"] == "sweep-window"
    assert held["reason"] == "drift cap"


def test_an_accepted_snap_clears_the_held_record(clean_state):
    engine = _engine_mid_play()
    engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-window")
    assert engine._held_snap is not None

    assert engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-accum",
                             accum_support=SUPPORT, accum_sanity_r=SANITY_R) is True
    assert engine._held_snap is None


def test_a_new_song_starts_with_nothing_held(clean_state):
    engine = _engine_mid_play()
    engine.apply_save(URI, TRUTH_MS, ACCUM_Q, source="sweep-window")
    assert engine._held_snap is not None

    engine.load_profile(
        SongProfile(spotify_uri="spotify:track:next", title="next", artist="x",
                    duration_ms=180_000, triggers=[]),
        track_uri="spotify:track:next",
    )

    assert engine._held_snap is None

# ── The systemic learner (item 3 of the fix scope) ─────────────────────────

def _meta():
    from models.audio_shape import AudioShapeMeta
    return AudioShapeMeta(
        spotify_uri=URI, title="We Won't Be Alone", artist="Feint, Laura Brehm",
        duration_ms=234_000, sample_interval_ms=23,
        npz_file="Feint, Laura Brehm - We Won't Be Alone.npz",
        timestamp_offset_ms=LOADED_MS, offset_quality=0.591,
        capture_complete=True,
    )


class _StubEngine:
    """`main.engine`, reduced to what `_save_offset` touches."""

    def __init__(self, applied: bool) -> None:
        self._applied = applied
        self.calls: list[dict] = []

    def systemic_residual_for(self, uri, raw_offset_ms):
        return int(raw_offset_ms) - LOADED_MS

    def apply_save(self, uri, raw_offset_ms, quality, source="sweep",
                   bypass_drift_cap=False, accum_support=None, accum_sanity_r=None):
        self.calls.append({"offset_ms": int(raw_offset_ms), "source": source,
                           "accum_support": accum_support,
                           "accum_sanity_r": accum_sanity_r})
        return self._applied


@pytest.fixture()
def save_rig(monkeypatch, tmp_path):
    """`_save_offset` with its disk write pointed at tmp_path, a stub engine,
    and every systemic-learner sample collected instead of recorded."""
    import main
    from models.state import state as app_state
    from services import auto_offset_service as mod
    from services import systemic_offset
    from services.websocket_manager import ws_manager

    recorded: list[tuple] = []
    # No running loop here, so `_save_offset`'s page broadcast cannot be
    # scheduled either way; a non-coroutine stand-in keeps it from leaving an
    # un-awaited coroutine behind (the create_task call raises, and
    # `_save_offset` already swallows that).
    monkeypatch.setattr(ws_manager, "broadcast", lambda _payload: None)
    monkeypatch.setattr(mod, "AUDIO_SHAPES_DIR", tmp_path)
    monkeypatch.setattr(mod, "load_audio_shape_meta", lambda _uri: _meta())
    monkeypatch.setattr(systemic_offset, "record",
                        lambda residual, quality: recorded.append((int(residual),
                                                                   round(float(quality), 3))))
    monkeypatch.setattr(app_state, "active_setlist_id", None)
    monkeypatch.setattr(app_state, "current_track", None)

    def run(applied: bool, **kwargs):
        engine = _StubEngine(applied)
        monkeypatch.setattr(main, "engine", engine, raising=False)
        mod._save_offset(URI, TRUTH_MS, ACCUM_Q, **kwargs)
        return engine, recorded

    return run


def test_a_residual_the_engine_refused_is_not_learned_from(save_rig):
    """20:07:27–20:08:04 fed the learner four near-duplicate +2.85 s
    residuals the engine had just declined to act on. A refused snap is not
    evidence of a systemic bias."""
    engine, recorded = save_rig(False, source="sweep-window")

    assert engine.calls, "the save still reaches the engine"
    assert recorded == []


def test_an_accepted_snaps_residual_is_still_learned_from(save_rig):
    _engine, recorded = save_rig(
        True, source="sweep-accum", accum_support=SUPPORT, accum_sanity_r=SANITY_R)

    assert recorded == [(TRUTH_MS - LOADED_MS, ACCUM_Q)]


def test_the_accumulated_evidence_reaches_the_engines_drift_cap(save_rig):
    """Item 1 needs the peak's support and sanity r to travel from the sweep
    through `_save_offset` into `apply_save` — the whole point of the new
    arguments."""
    engine, _recorded = save_rig(
        True, source="sweep-accum", accum_support=SUPPORT, accum_sanity_r=SANITY_R)

    assert engine.calls[0]["accum_support"] == SUPPORT
    assert engine.calls[0]["accum_sanity_r"] == SANITY_R


def test_a_whole_song_correction_still_never_feeds_the_learner(save_rig):
    from services import whole_song_check

    _engine, recorded = save_rig(True, source=whole_song_check.SOURCE)

    assert recorded == []
