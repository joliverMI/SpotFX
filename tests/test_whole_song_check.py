"""The end-of-play whole-song check (services/whole_song_check.py) and the
re-save withholding (xcorr_sweep.SweepEvaluator.stronger_elsewhere) —
data/lock-investigation/report.md §5.4, §8 recs 1 and 4.

Fixtures: tests/whole_song_world.py (his two failing songs' real stored
shapes, a live capture synthesised the way the report's §5.4 vote measured
it). Nothing here touches live storage or a live process."""
from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from services import whole_song_check as wsc
from services.xcorr_sweep import SweepConfig, SweepEvaluator
from tests import whole_song_world as W

CFG = wsc.WholeSongConfig()


@pytest.fixture(autouse=True)
def _isolated_log(tmp_path, monkeypatch):
    monkeypatch.setattr(wsc, "_STORE_PATH", tmp_path / "whole_song_checks.json")


def _vote(song, *, truth=None, saved=None, seed=0, **live_kw):
    name, _title, true_ms, twin_ms = song
    ts, sq, raw = W.load_fixture(name)
    frames = W.live_frames(ts, raw, true_ms if truth is None else truth, seed=seed, **live_kw)
    return wsc.whole_song_vote(ts, sq, frames,
                               saved_offset_ms=twin_ms if saved is None else saved)


# ── 1. The two songs the engine could not correct ────────────────────────────

@pytest.mark.parametrize("song", [W.EL_EFECTO, W.PONLE_DEMBOW], ids=lambda s: s[1])
def test_the_whole_song_corrects_the_twin_the_engine_kept_resaving(song):
    _n, _t, true_ms, twin_ms = song
    vote = _vote(song)
    d = wsc.decide(vote, CFG)
    assert d.action == wsc.CORRECTED, d.reason
    assert d.offset_ms == true_ms
    assert vote.winner_bin_ms == true_ms
    assert vote.vote_fraction >= 0.9
    assert vote.median_r_winner >= 0.85
    # The twin he was stuck on scores like the report measured it (0.53-0.56).
    assert vote.median_r_saved < 0.65
    assert str(twin_ms) in d.reason.replace("+", "")


# ── 2. A song already right is never moved ───────────────────────────────────

@pytest.mark.parametrize("song", [W.EL_EFECTO, W.PONLE_DEMBOW], ids=lambda s: s[1])
@pytest.mark.parametrize("jitter", [0, -200, 150, 500])
@pytest.mark.parametrize("seed", [1, 2])
def test_a_song_already_right_is_never_moved(song, jitter, seed):
    _n, _t, true_ms, _twin = song
    vote = _vote(song, saved=true_ms + jitter, seed=seed)
    d = wsc.decide(vote, CFG)
    assert d.action in (wsc.AGREES, wsc.SMALL_MOVE), d.reason
    assert d.offset_ms is None


def test_a_saved_offset_that_scores_as_well_as_the_winner_is_not_replaced():
    vote = _vote(W.EL_EFECTO)
    # Pretend the saved offset scored as well as the winner: no lead, no move.
    vote.median_r_saved = vote.median_r_winner - 0.05
    assert wsc.decide(vote, CFG).action == wsc.NOT_AHEAD


# ── 3. A twin-ambiguous vote changes nothing ─────────────────────────────────

@pytest.mark.parametrize("seed", [0, 1, 2])
def test_a_twin_ambiguous_song_splits_its_vote_and_is_left_alone(seed):
    ts, sq, raw = W.periodic_shape()
    frames = W.live_frames(ts, raw, 1000, seed=seed)
    vote = wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=-3000)
    d = wsc.decide(vote, CFG)
    assert d.action == wsc.NO_CLEAR_MAJORITY, d.reason
    assert d.offset_ms is None
    assert vote.vote_fraction < 0.5


def test_red_control_without_the_majority_gate_the_twin_song_would_move():
    """The harness can fail: with the majority gate collapsed, the same
    ambiguous vote WOULD rewrite the offset — so the gate is what holds."""
    ts, sq, raw = W.periodic_shape()
    vote = wsc.whole_song_vote(ts, sq, W.live_frames(ts, raw, 1000, seed=0),
                               saved_offset_ms=-3000)
    loose = wsc.WholeSongConfig(min_vote_fraction=0.0, min_median_r=0.0, min_r_margin=-1.0)
    assert wsc.decide(vote, loose).action == wsc.CORRECTED


# ── 4. Other refusals ─────────────────────────────────────────────────────────

def test_a_play_skipped_early_cannot_testify_about_the_whole_song():
    vote = _vote(W.EL_EFECTO, until_ms=50_000)
    assert wsc.decide(vote, CFG).action == wsc.TOO_FEW_WINDOWS


def test_a_noisy_room_below_the_strength_floor_is_left_alone():
    vote = _vote(W.PONLE_DEMBOW, noise=3.0, seed=4)
    d = wsc.decide(vote, CFG)
    assert d.action != wsc.CORRECTED, d.reason


def test_a_user_verified_offset_is_reported_never_saved():
    d = wsc.decide(_vote(W.EL_EFECTO), CFG, verification="user_verified")
    assert d.action == wsc.USER_VERIFIED
    assert d.offset_ms is None


def test_no_frames_is_no_vote():
    ts, sq, _raw = W.load_fixture("el_efecto")
    assert wsc.whole_song_vote(ts, sq, [], saved_offset_ms=0) is None


# ── 5. Cadence ────────────────────────────────────────────────────────────────

def test_cadence_every_unlocked_play_and_every_nth_locked_one():
    assert wsc.should_check(locked=False, locked_plays_since_check=0, cfg=CFG)
    assert not wsc.should_check(locked=True, locked_plays_since_check=3, cfg=CFG)
    assert wsc.should_check(locked=True, locked_plays_since_check=4, cfg=CFG)
    never = wsc.WholeSongConfig(locked_every=0)
    assert not wsc.should_check(locked=True, locked_plays_since_check=99, cfg=never)
    off = wsc.WholeSongConfig(enabled=False)
    assert not wsc.should_check(locked=False, locked_plays_since_check=0, cfg=off)


# ── 6. Settings ───────────────────────────────────────────────────────────────

def test_every_setting_is_a_real_config_field_with_its_shipped_default():
    from config import Settings
    fields = Settings.model_fields
    for key in wsc.SETTINGS:
        assert key in fields, key
    s = Settings()
    cfg = wsc.WholeSongConfig.from_settings(s)
    assert cfg == wsc.WholeSongConfig()
    assert s.xcorr_withhold_resave_min_repeats == 3
    assert SweepConfig.from_settings(s).withhold_resave_min_repeats == 3


@pytest.mark.parametrize("patch", [
    {"nope": 1},
    {"xcorr_whole_song_enabled": "yes"},
    {"xcorr_whole_song_min_r": 1.5},
    {"xcorr_whole_song_min_windows": 2.5},
    {"xcorr_whole_song_locked_every": -1},
    {"xcorr_whole_song_min_vote_fraction": True},
    {},
])
def test_bad_settings_are_refused_by_name(patch):
    with pytest.raises(wsc.SettingRejected):
        wsc.validate_patch(patch)


def test_good_settings_are_coerced():
    assert wsc.validate_patch({"xcorr_whole_song_min_windows": 20.0,
                               "xcorr_whole_song_min_r": 0.75,
                               "xcorr_whole_song_enabled": False}) == {
        "xcorr_whole_song_min_windows": 20, "xcorr_whole_song_min_r": 0.75,
        "xcorr_whole_song_enabled": False}


def test_settings_route_round_trip_persists_and_refuses(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from fastapi import FastAPI
    from config import settings
    from routers import lock_history_router, settings_router
    monkeypatch.setattr(settings_router, "SETTINGS_FILE", tmp_path / "settings.json")
    for k in wsc.SETTINGS:
        monkeypatch.setattr(settings, k, getattr(settings, k))
    app = FastAPI()
    app.include_router(lock_history_router.router)
    c = TestClient(app)
    r = c.put("/api/lock-history/whole-song/settings",
              json={"xcorr_whole_song_locked_every": 2})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["xcorr_whole_song_locked_every"] == 2
    assert settings.xcorr_whole_song_locked_every == 2
    assert json.loads((tmp_path / "settings.json").read_text())[
        "xcorr_whole_song_locked_every"] == 2
    bad = c.put("/api/lock-history/whole-song/settings", json={"xcorr_whole_song_min_r": 9})
    assert bad.status_code == 422 and "xcorr_whole_song_min_r" in bad.text
    got = c.get("/api/lock-history/whole-song").json()
    assert got["entries"] == [] and got["settings"]["xcorr_whole_song_locked_every"] == 2


# ── 7. The service: the correction actually lands where the next play loads ──

def _service_world(tmp_path, monkeypatch, *, verification="auto_verified",
                   setlist_history=None):
    import services.auto_offset_service as aos
    from models.audio_shape import AudioShapeMeta
    side = tmp_path / "song.json"
    meta = {
        "spotify_uri": "spotify:track:elefecto", "title": "El Efecto",
        "artist": "Rauw Alejandro", "npz_file": "song.npz", "duration_ms": 217142,
        "capture_complete": True, "timestamp_offset_ms": 325,
        "offset_quality": 0.4, "offset_verification": verification,
        "sample_interval_ms": 12,
    }
    if setlist_history is not None:
        meta["setlist_offsets"] = {"sl1": {
            "timestamp_offset_ms": setlist_history[0],
            "history": [{"offset_ms": o} for o in setlist_history]}}
    try:
        AudioShapeMeta(**meta)
    except Exception as exc:   # pragma: no cover — schema drift guard
        pytest.fail(f"sidecar fixture no longer matches AudioShapeMeta: {exc}")
    side.write_text(json.dumps(meta), encoding="utf-8")
    monkeypatch.setattr(aos, "AUDIO_SHAPES_DIR", tmp_path)
    monkeypatch.setattr(aos, "load_audio_shape_meta",
                        lambda _u: AudioShapeMeta(**json.loads(side.read_text())))
    applied = []
    engine = SimpleNamespace(
        apply_save=lambda *a, **k: applied.append((a, k)) or False,
        systemic_residual_for=lambda *a, **k: pytest.fail("whole-song must not feed the learner"),
    )
    monkeypatch.setitem(sys.modules, "main", SimpleNamespace(engine=engine))
    return aos, side, applied


def _run(aos, *, frames, setlist_id=None, locked=False, **kw):
    ts, sq, _raw = W.load_fixture("el_efecto")
    svc = aos.AutoOffsetService()
    ctx = aos.PlayContext(setlist_id=setlist_id, polled_duration_ms=217142, track=None)
    return asyncio.run(svc._run_whole_song_check(
        uri="spotify:track:elefecto", title="El Efecto", artist="Rauw Alejandro",
        locked=locked, frames=frames, stored_ts=ts, stored_bands=sq,
        play_context=ctx, cfg=wsc.WholeSongConfig(), **kw))


def _frames(truth=11750, seed=0):
    ts, _sq, raw = W.load_fixture("el_efecto")
    return W.live_frames(ts, raw, truth, seed=seed)


def test_the_service_saves_the_correction_the_next_play_loads(tmp_path, monkeypatch):
    aos, side, applied = _service_world(tmp_path, monkeypatch)
    d = _run(aos, frames=_frames())
    assert d.action == wsc.CORRECTED
    stored = json.loads(side.read_text())
    assert stored["timestamp_offset_ms"] == 11750
    assert stored["offset_history"][0]["source"] == wsc.SOURCE
    # The next play loads exactly this (trigger_engine's default-path base).
    from models.audio_shape import AudioShapeMeta
    assert aos._stored_base_offset(AudioShapeMeta(**stored), None) == 11750
    log = wsc.recent()
    assert log[0]["action"] == wsc.CORRECTED and log[0]["saved"] is True
    assert (log[0]["old_offset_ms"], log[0]["new_offset_ms"]) == (325, 11750)
    assert log[0]["wins"] >= 0.9 * log[0]["n_windows"]


def test_a_set_list_slot_history_is_replaced_so_the_median_moves(tmp_path, monkeypatch):
    aos, side, _ = _service_world(tmp_path, monkeypatch,
                                  setlist_history=[325, 300, 350, 325, 550])
    # A mix Set List correction needs the play's own start corroborated —
    # here, an in-play hard lock (wsc.BLEND_UNVERIFIED otherwise; §12).
    d = _run(aos, frames=_frames(), setlist_id="sl1", locked=True)
    assert d.action == wsc.CORRECTED
    slot = json.loads(side.read_text())["setlist_offsets"]["sl1"]
    assert [h["offset_ms"] for h in slot["history"]] == [11750]
    from models.audio_shape import AudioShapeMeta
    assert aos._stored_base_offset(AudioShapeMeta(**json.loads(side.read_text())), "sl1") == 11750


def test_stored_base_offset_mirrors_resolve_shape_offsets_setlist_bias_fallback(monkeypatch):
    """A Set List that is active but has never seen this track falls back
    to the track's own default offset plus that Set List's recent-deltas
    bias — services/trigger_engine.py's _resolve_shape_offset third branch,
    lines 218-225. _stored_base_offset must mirror it exactly (base only,
    no systemic bias or perception trim layered on top)."""
    import services.auto_offset_service as aos
    from services import setlist_store, trigger_engine
    from models.audio_shape import AudioShapeMeta
    from models.setlist import Setlist

    monkeypatch.setattr(
        setlist_store, "get_by_id",
        lambda sid: Setlist(id=sid, recent_offset_deltas=[500, 700, 600]))

    meta = AudioShapeMeta(
        spotify_uri="spotify:track:unseen", title="Unseen", artist="Someone",
        npz_file="song.npz", duration_ms=200000, capture_complete=True,
        timestamp_offset_ms=325, offset_quality=0.4,
        offset_verification="auto_verified", sample_interval_ms=12,
        perception_trim_ms=50,
    )

    expected_bias = trigger_engine._setlist_delta_bias("sl-unseen")
    assert expected_bias == 600  # median of [500, 600, 700]
    assert aos._stored_base_offset(meta, "sl-unseen") == 325 + expected_bias

    # Perception trim must NOT be layered in here — only in
    # trigger_engine._resolve_shape_offset's own return.
    assert aos._stored_base_offset(meta, "sl-unseen") == 925

    # No Set List history at all (recent_offset_deltas has fewer than 2
    # entries) means zero bias — falls back to the plain track default.
    monkeypatch.setattr(
        setlist_store, "get_by_id",
        lambda sid: Setlist(id=sid, recent_offset_deltas=[500]))
    assert aos._stored_base_offset(meta, "sl-unseen") == 325


def test_the_service_leaves_a_right_song_untouched(tmp_path, monkeypatch):
    aos, side, applied = _service_world(tmp_path, monkeypatch)
    before = side.read_text()
    d = _run(aos, frames=_frames(truth=325))
    assert d.action == wsc.AGREES
    assert side.read_text() == before and applied == []
    assert wsc.recent()[0]["action"] == wsc.AGREES and wsc.recent()[0]["saved"] is None


def test_the_service_never_saves_over_a_user_verified_offset(tmp_path, monkeypatch):
    aos, side, applied = _service_world(tmp_path, monkeypatch, verification="user_verified")
    before = side.read_text()
    d = _run(aos, frames=_frames())
    assert d.action == wsc.USER_VERIFIED
    assert side.read_text() == before and applied == []


def test_schedule_skips_a_play_too_short_to_judge_and_counts_locked_plays(tmp_path, monkeypatch):
    aos, _side, _ = _service_world(tmp_path, monkeypatch)
    svc = aos.AutoOffsetService()
    ran = []

    async def fake_run(self, **kw):
        ran.append(kw)

    monkeypatch.setattr(aos.AutoOffsetService, "_run_whole_song_check", fake_run)
    ts, sq, _raw = W.load_fixture("el_efecto")
    meta = SimpleNamespace(title="El Efecto", artist="x")
    ctx = aos.PlayContext(setlist_id=None, polled_duration_ms=0, track=None)
    long_frames = _frames()
    short_frames = [f for f in long_frames if f[0] < 40_000]

    async def go():
        out = []
        for locked, fr in [(False, short_frames), (False, long_frames),
                           (True, long_frames), (True, long_frames), (True, long_frames),
                           (True, long_frames)]:
            t = svc._schedule_whole_song_check(
                uri="u", meta=meta, locked=locked, frames=fr,
                stored_ts=ts, stored_bands=sq, play_context=ctx)
            if t is not None:
                await t
            out.append(t is not None)
        return out

    assert asyncio.run(go()) == [False, True, False, False, False, True]
    assert all(kw["play_context"] is ctx for kw in ran)


# ── 8. The sweep schedules it after its own final save ───────────────────────

def test_the_real_sweep_schedules_the_check_after_its_final_save(monkeypatch, tmp_path):
    from tests import sweep_world_driver as D
    mod = D.current_module()
    seen = []

    def record(self, **kw):
        seen.append(dict(kw, saves_before=len(trace_holder[0].saves)
                         if trace_holder else None))

    trace_holder: list = []
    real_trace_init = D.Trace.__init__

    def keep(self, *a, **k):
        real_trace_init(self, *a, **k)
        trace_holder.append(self)

    monkeypatch.setattr(D.Trace, "__init__", keep)
    monkeypatch.setattr(mod.AutoOffsetService, "_schedule_whole_song_check", record)
    trace = D.run_world(mod, D.mayday_world(), monkeypatch, tmp_path,
                        settings_over={"xcorr_whole_song_enabled": True})
    assert len(seen) == 1
    call = seen[0]
    assert call["uri"] == D.URI
    assert call["saves_before"] == len(trace.saves)       # after the final save
    assert call["frames"] and call["frames"][-1][0] > 200_000   # the whole play
    assert call["play_context"].setlist_id is None
    # The provenance the gates need comes from the real sweep, not from a
    # test fixture: the capture clock's own zero and how the play graded.
    assert isinstance(call["song_start_mono"], float)
    assert call["play_type"] == "first"
    assert call["best_quality"] > 0.0


# ── 9. Rec. 4: never re-save a capped value over a stronger repeated find ────

def _evaluator(min_repeats=3):
    cfg = SweepConfig(
        global_threshold=0.50, old_correlating_floor=0.50, old_correlating_margin=0.20,
        save_confirm_tol_ms=300, save_min_confirm=2.0, save_min_confirm_anti=1.5,
        save_min_quality=0.50, single_save_r=0.78, single_save_q=0.70,
        single_save_far_r=0.90, single_save_far_q=0.85, far_jump_ms=1000,
        engine_snap_far_jump_ms=1000, engine_snap_far_jump_q=0.85, lock_q=0.70,
        lock_agree_windows=3, withhold_resave_min_repeats=min_repeats)
    return SweepEvaluator(cfg, uri="u", verification="auto_verified",
                          play_type="natural", seed_offset_ms=1525)


def _ponle_play(ev):
    """Ponle Dembow 18:42: the engine sat on +1,225 (OLD r 0.60-0.70) while
    seven windows found +6,225 at r 0.77-0.84 — never 0.20 ahead of OLD, so
    OLD won every window and the cluster fallback re-saved +1,225."""
    for i, (old_r, new_r) in enumerate([(0.70, 0.78), (0.62, 0.80), (0.66, 0.81),
                                        (0.60, 0.77), (0.65, 0.84), (0.68, 0.82),
                                        (0.64, 0.79)]):
        ev.process_window(
            40_000 + i * 6000, 45_000 + i * 6000, difficulty=0.9,
            new_result=(6225, new_r), old_r=old_r, stored_offset_ms=1225,
            stored_quality=0.6, engine_current_offset_ms=1225,
            engine_play_best_quality=0.6, envelope_exempt=True)
    return ev.finalize()


def test_red_control_without_withholding_the_capped_value_is_resaved():
    assert _ponle_play(_evaluator(min_repeats=0)).disk_save[0] == 1225


def test_the_capped_value_is_not_resaved_over_a_stronger_repeated_find():
    ev = _evaluator()
    final = _ponle_play(ev)
    assert final.disk_save is None
    assert ev.withheld_save["offset_ms"] == 6225
    assert ev.withheld_save["count"] == 7
    assert ev.withheld_save["save_offset_ms"] == 1225


def test_a_clean_lock_still_saves():
    ev = _evaluator()
    for i in range(5):
        ev.process_window(
            40_000 + i * 6000, 45_000 + i * 6000, difficulty=0.9,
            new_result=(1225, 0.90), old_r=0.89, stored_offset_ms=1225,
            stored_quality=0.6, engine_current_offset_ms=1225,
            engine_play_best_quality=0.6)
    assert ev.finalize().disk_save[0] == 1225


def test_finds_that_merely_beat_a_stale_loaded_offset_never_count_against_the_save():
    """Early windows beating the stale LOADED offset on the way to this very
    lock are not evidence against saving the lock."""
    ev = _evaluator()
    for i in range(4):     # engine still on the stale loaded +1525
        ev.process_window(
            10_000 + i * 6000, 15_000 + i * 6000, difficulty=0.9,
            new_result=(6225, 0.85), old_r=0.30, stored_offset_ms=1525,
            stored_quality=0.6, engine_current_offset_ms=1525,
            engine_play_best_quality=0.0)
    for i in range(4):     # then locked on +6225
        ev.process_window(
            40_000 + i * 6000, 45_000 + i * 6000, difficulty=0.9,
            new_result=(6225, 0.88), old_r=0.87, stored_offset_ms=6225,
            stored_quality=0.6, engine_current_offset_ms=6225,
            engine_play_best_quality=0.8)
    assert ev.finalize().disk_save[0] == 6225
    assert ev.withheld_save is None


# ── 10. The executable spec runs green ───────────────────────────────────────

def test_the_executable_spec_passes():
    import subprocess
    from pathlib import Path
    repo = Path(__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, str(repo / "scripts" / "check_whole_song_check.py")],
                         cwd=repo, capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
    assert "ALL CHECKS PASSED" in out.stdout


# ── 11. A seek or a pause is not a new offset ────────────────────────────────

def test_timeline_watch_breaks_on_a_seek_a_pause_and_a_song_change():
    tw = wsc.TimelineWatch()
    for ms in range(0, 30_000, 1000):
        tw.note(ms, ms + 400.0, same_song_playing=True)       # steady 400 ms drift
    assert tw.break_ms is None
    tw.note(31_000, 31_000 + 400.0 + 10_000, same_song_playing=True)   # 10 s scrub
    assert tw.break_ms == 31_000 and tw.reason.startswith("seek")
    paused = wsc.TimelineWatch()
    paused.note(5_000, 5_400.0, same_song_playing=True)
    paused.note(6_000, None, same_song_playing=False)
    assert paused.break_ms == 6_000
    frames = [(t, 0.0, 0.0, 0.0, 0.0) for t in range(0, 40_000, 500)]
    assert max(f[0] for f in tw.trim(frames)) < 30_000


def test_a_scrubbed_play_would_vote_for_the_scrub_without_the_watch():
    """RED CONTROL for the guard: scrub 3 s forward 30 s into El Efecto and
    the frames after the scrub vote for truth + 3 s. Trimmed at the break,
    the first 30 s are too short to judge — nothing is changed."""
    ts, sq, raw = W.load_fixture("el_efecto")
    pre = [f for f in W.live_frames(ts, raw, 11750) if f[0] < 30_000]
    post = [(t - 3_000, *rest) for t, *rest in W.live_frames(ts, raw, 11750, seed=3)
            if t >= 33_000]
    scrubbed = pre + post
    bad = wsc.decide(wsc.whole_song_vote(ts, sq, scrubbed, saved_offset_ms=11750), CFG)
    assert bad.action == wsc.CORRECTED and bad.offset_ms == 11750 + 3_000
    tw = wsc.TimelineWatch()
    for f in scrubbed[::86]:
        progress = f[0] + 400.0 + (3_000 if f[0] >= 30_000 else 0)
        tw.note(f[0], progress, same_song_playing=True)
    kept = tw.trim(scrubbed)
    assert kept[-1][0] < 30_000
    assert wsc.decide(wsc.whole_song_vote(ts, sq, kept, saved_offset_ms=11750),
                      CFG).action == wsc.TOO_FEW_WINDOWS


# ── 12. The provenance gates: a strong vote on a play that cannot testify ────
# Dopamine, 2026-12-01T18:32:59Z. The play was in his blend (mix) Set List,
# was skipped mid-blend, never locked (grade F, best Q 0.326) — and the whole
# song still voted -5850 ms over 18 of 19 windows at median r 0.96 against
# r 0.004 at the saved -71 ms, so every statistical gate passed and the check
# saved it with replace_history. -5850 ms was a 5.85 s Spotify start stall
# (the player pinned at Position = 0 while the previous song's tail played),
# and -71 ms was right all along.

DOPAMINE_URI = "spotify:track:7vFKcXQ39f74XNrZmXADIT"
DOPAMINE_SETLIST = "b203c291-ae6f-47ea-a9ab-f8f91a229272"
DOPAMINE_SAVED_MS = -71
DOPAMINE_VOTE_MS = -5850          # the stall, measured as if it were an offset
PLAYER = "the player's own clock"


def _dopamine_vote(saved=DOPAMINE_SAVED_MS, **live_kw):
    """That play's vote: a capture clock sitting 5.85 s before the song."""
    ts, sq, raw = W.load_fixture("el_efecto")
    frames = W.live_frames(ts, raw, DOPAMINE_VOTE_MS, **live_kw)
    return frames, wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=saved)


def _dopamine_evidence(frames, **over):
    ev = dict(locked=False, grade="F", play_type="skip",
              play_span_ms=int(frames[-1][0] - frames[0][0]),
              duration_ms=217142, setlist_id=DOPAMINE_SETLIST,
              clock_skew_ms=DOPAMINE_VOTE_MS, clock_source=PLAYER)
    ev.update(over)
    return wsc.PlayEvidence(**ev)


def test_red_control_without_the_gates_dopamines_play_corrects_again():
    """RED CONTROL: the statistics alone still say "correct it" — which is
    why the gates are about the PLAY and not about the vote."""
    _frames_, vote = _dopamine_vote()
    d = wsc.decide(vote, CFG)
    assert d.action == wsc.CORRECTED and d.offset_ms == DOPAMINE_VOTE_MS


def test_a_start_stall_the_player_clock_measured_is_never_saved():
    frames, vote = _dopamine_vote()
    d = wsc.decide(vote, CFG, evidence=_dopamine_evidence(frames))
    assert d.action == wsc.CLOCK_UNTRUSTED and d.offset_ms is None
    # The refusal names the measured skew, who measured it, and that the
    # saved offset plus the skew IS the vote — the whole diagnosis in a line.
    assert "-5850 ms" in d.reason and PLAYER in d.reason
    assert "plus the skew IS the vote" in d.reason


def test_the_gate_holds_with_no_player_clock_at_all_because_the_play_was_short():
    """SPECTRA down, or the player clock off: nothing vouches for the clock,
    and the play that was skipped mid-blend is still refused — Dopamine
    covered ~105 s of a 159 s song."""
    frames, vote = _dopamine_vote(until_ms=105_000)
    ev = _dopamine_evidence(frames, duration_ms=158_896,
                            clock_skew_ms=None, clock_source="")
    d = wsc.decide(vote, CFG, evidence=ev)
    assert d.action == wsc.SHORT_PLAY and d.offset_ms is None
    assert "62% of the song" in d.reason and "(skip)" in d.reason


def test_a_blended_play_that_never_locked_is_left_to_the_per_play_sweep():
    """The third gate on its own: a full-length play, nothing wrong with the
    clock reading because there is none, but it is a mix Set List slot and
    this play never locked."""
    frames, vote = _dopamine_vote()
    ev = _dopamine_evidence(frames, clock_skew_ms=None, clock_source="")
    d = wsc.decide(vote, CFG, evidence=ev)
    assert d.action == wsc.BLEND_UNVERIFIED and d.offset_ms is None
    assert "grade F" in d.reason


@pytest.mark.parametrize("over", [
    {"locked": True},                                  # the play locked in-play
    {"clock_skew_ms": 120, "clock_source": PLAYER},    # the clock was vouched for
])
def test_a_blended_play_may_correct_once_its_start_is_corroborated(over):
    frames, vote = _dopamine_vote()
    ev = _dopamine_evidence(frames, **{"clock_skew_ms": None, "clock_source": "", **over})
    assert wsc.decide(vote, CFG, evidence=ev).action == wsc.CORRECTED


def test_an_ordinary_unlocked_play_outside_a_set_list_still_corrects():
    """Every correction in the shipped log came from an un-skipped, non-Set-
    List play that did NOT lock (DISPO, Moscow Mule, Young Turks, El Efecto).
    The gates must not turn the feature off."""
    frames = _frames()
    ts, sq, _raw = W.load_fixture("el_efecto")
    vote = wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=325)
    ev = wsc.PlayEvidence(locked=False, grade="F", play_type="first",
                          play_span_ms=int(frames[-1][0] - frames[0][0]),
                          duration_ms=217142, setlist_id=None)
    d = wsc.decide(vote, CFG, evidence=ev)
    assert d.action == wsc.CORRECTED and d.offset_ms == 11750


def test_a_skew_under_the_smallest_correction_is_not_a_refusal():
    """max_clock_skew_ms is min_move_ms on purpose: a skew that cannot
    explain any correction this check makes is not a reason to refuse one."""
    ts, sq, raw = W.load_fixture("el_efecto")
    fr = W.live_frames(ts, raw, 11750)
    ok = wsc.whole_song_vote(ts, sq, fr, saved_offset_ms=325)
    assert CFG.max_clock_skew_ms == CFG.min_move_ms
    for skew in (0, 400, -749):
        ev = wsc.PlayEvidence(locked=False, play_span_ms=int(fr[-1][0] - fr[0][0]),
                              duration_ms=217142, clock_skew_ms=skew,
                              clock_source=PLAYER)
        assert wsc.decide(ok, CFG, evidence=ev).action == wsc.CORRECTED, skew
    ev = wsc.PlayEvidence(locked=False, play_span_ms=int(fr[-1][0] - fr[0][0]),
                          duration_ms=217142, clock_skew_ms=-750,
                          clock_source=PLAYER)
    assert wsc.decide(ok, CFG, evidence=ev).action == wsc.CLOCK_UNTRUSTED


def test_an_evidence_free_call_is_judged_exactly_as_before():
    """The pure default: `decide()` without evidence is the function the
    executable spec and the vote's own tests call."""
    _fr, vote = _dopamine_vote()
    assert wsc.decide(vote, CFG, evidence=None).action == wsc.CORRECTED


def test_the_gates_can_be_turned_off_one_at_a_time():
    frames, vote = _dopamine_vote()
    ev = _dopamine_evidence(frames)
    loose = wsc.WholeSongConfig(max_clock_skew_ms=10_000, min_play_fraction=0.0,
                                blend_requires_lock=False)
    assert wsc.decide(vote, loose, evidence=ev).action == wsc.CORRECTED


# ── 13. Dropping the overlap seconds instead of the whole play ───────────────

def test_the_vote_can_be_narrowed_to_the_capture_that_holds_one_song():
    """The two songs of a blend overlap in the capture; narrowing the usable
    span drops those seconds, and the rest of the play still votes."""
    ts, sq, raw = W.load_fixture("el_efecto")
    frames = W.live_frames(ts, raw, 11750)
    whole = wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=325)
    narrowed = wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=325,
                                   live_lo_ms=30_000, live_hi_ms=150_000)
    assert narrowed is not None
    assert narrowed.winner_offset_ms == whole.winner_offset_ms == 11750
    assert 0 < narrowed.n_windows < whole.n_windows


def test_narrowing_past_every_window_is_no_vote_not_a_wrong_one():
    ts, sq, raw = W.load_fixture("el_efecto")
    frames = W.live_frames(ts, raw, 11750)
    v = wsc.whole_song_vote(ts, sq, frames, saved_offset_ms=325,
                            live_lo_ms=100_000, live_hi_ms=101_000)
    assert v is not None and v.n_windows == 0 and v.winner_offset_ms is None
    assert wsc.decide(v, CFG).action == wsc.TOO_FEW_WINDOWS


def test_the_live_span_drops_a_late_start_and_a_blends_tail():
    import services.auto_offset_service as aos
    from services.player_boundary import CaptureClockCheck
    frames = [(0, 0.0, 0.0, 0.0, 0.0), (200_000, 0.0, 0.0, 0.0, 0.0)]
    stall = CaptureClockCheck(skew_ms=-5850, stall_ms=5850)
    ev = wsc.PlayEvidence(setlist_id=DOPAMINE_SETLIST)
    lo, hi = aos._whole_song_live_span(frames, ev, stall)
    # Exactly the measured overlap at the head — the player clock is good to
    # one 50 ms sample, so no guard is added to it.
    assert lo == 5850
    assert hi == 200_000 - wsc.OVERLAP_GUARD_MS
    # No Set List and no measured late start: the whole capture is usable.
    assert aos._whole_song_live_span(frames, wsc.PlayEvidence(), None) == (None, None)
    # A capture that started AFTER the song (a positive skew) has no
    # previous-song head to drop.
    assert aos._whole_song_live_span(
        frames, wsc.PlayEvidence(),
        CaptureClockCheck(skew_ms=2000, stall_ms=None))[0] is None
    # An overlap under one window is less than the vote can score: cutting it
    # would cost the early windows their reach for nothing.
    assert aos._whole_song_live_span(
        frames, wsc.PlayEvidence(),
        CaptureClockCheck(skew_ms=-120, stall_ms=120))[0] is None
    assert aos._whole_song_live_span(
        frames, wsc.PlayEvidence(),
        CaptureClockCheck(skew_ms=-wsc.OVERLAP_GUARD_MS, stall_ms=None))[0] == \
        wsc.OVERLAP_GUARD_MS
    assert aos._whole_song_live_span([], ev, stall) == (None, None)


# ── 14. The service: Dopamine's play writes nothing, and says why ────────────

def test_the_service_refuses_dopamines_play_and_changes_nothing(tmp_path, monkeypatch):
    """END-TO-END REGRESSION for 2026-12-01T18:32:59Z. The same play, through
    the same method that saved -5850 ms into his store: the sidecar is
    untouched, the slot history keeps what it had, and the visible log records
    the refusal with the measured skew."""
    import services.player_boundary as pb
    aos, side, applied = _service_world(tmp_path, monkeypatch,
                                        setlist_history=[DOPAMINE_SAVED_MS])
    before = side.read_text()

    async def stalled(uri, song_start_mono):
        assert song_start_mono == 1234.5
        return pb.CaptureClockCheck(skew_ms=DOPAMINE_VOTE_MS, stall_ms=5850)

    monkeypatch.setattr(pb, "capture_clock_check", stalled)
    frames, _vote = _dopamine_vote(saved=DOPAMINE_SAVED_MS)
    d = _run(aos, frames=frames, setlist_id="sl1", locked=False,
             song_start_mono=1234.5)
    assert d.action == wsc.CLOCK_UNTRUSTED and d.offset_ms is None
    assert side.read_text() == before, "the store must not be touched"
    assert applied == [], "nothing may reach the live engine either"
    entry = wsc.recent()[0]
    assert entry["action"] == wsc.CLOCK_UNTRUSTED and entry["saved"] is None
    assert entry["new_offset_ms"] is None
    # The log now names the play, not just the vote — this is what
    # scripts/repair_whole_song_corrections.py reads to find a damaged slot.
    assert entry["setlist_id"] == "sl1"
    assert entry["clock_skew_ms"] == DOPAMINE_VOTE_MS
    assert entry["clock_source"] == PLAYER
    assert entry["play_span_ms"] > 0 and entry["song_duration_ms"] == 217142


def test_the_service_gates_a_blended_play_even_without_the_player_clock(tmp_path,
                                                                       monkeypatch):
    """No song_start_mono at all (an older sweep path, or SPECTRA down): the
    inner method still builds its own evidence, so the blend gate holds."""
    aos, side, _ = _service_world(tmp_path, monkeypatch,
                                  setlist_history=[DOPAMINE_SAVED_MS])
    before = side.read_text()
    frames, _vote = _dopamine_vote(saved=DOPAMINE_SAVED_MS)
    d = _run(aos, frames=frames, setlist_id="sl1", locked=False)
    assert d.action == wsc.BLEND_UNVERIFIED
    assert side.read_text() == before


def test_a_player_clock_that_cannot_answer_never_breaks_the_check(tmp_path,
                                                                  monkeypatch):
    import services.player_boundary as pb
    aos, side, _ = _service_world(tmp_path, monkeypatch)

    async def down():
        raise RuntimeError("SPECTRA is down")

    monkeypatch.setattr(pb, "_player_block", down)
    d = _run(aos, frames=_frames(), song_start_mono=99.0)
    assert d.action == wsc.CORRECTED, "an unreachable player clock is not a gate"
    assert json.loads(side.read_text())["timestamp_offset_ms"] == 11750


def test_the_three_new_settings_round_trip_through_the_route_and_sonic(tmp_path,
                                                                      monkeypatch):
    """They are real settings, so they are editable where the others are —
    the Timing page's own route and Sonic's `lock` domain — and loosening one
    is what re-enables the Dopamine correction, so the ranges are checked."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from config import settings
    from routers import lock_history_router, settings_router
    from spectra.services.lock_console import KEYS

    for k in ("xcorr_whole_song_max_clock_skew_ms",
              "xcorr_whole_song_min_play_fraction",
              "xcorr_whole_song_blend_requires_lock"):
        assert hasattr(settings, k) and k in wsc.SETTINGS and k in KEYS, k
        monkeypatch.setattr(settings, k, getattr(settings, k))
    monkeypatch.setattr(settings_router, "SETTINGS_FILE", tmp_path / "settings.json")
    app = FastAPI()
    app.include_router(lock_history_router.router)
    c = TestClient(app)
    r = c.put("/api/lock-history/whole-song/settings",
              json={"xcorr_whole_song_min_play_fraction": 0.5})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["xcorr_whole_song_min_play_fraction"] == 0.5
    assert wsc.WholeSongConfig.from_settings(settings).min_play_fraction == 0.5
    for bad in ({"xcorr_whole_song_max_clock_skew_ms": 50},
                {"xcorr_whole_song_min_play_fraction": 1.5},
                {"xcorr_whole_song_blend_requires_lock": 1}):
        out = c.put("/api/lock-history/whole-song/settings", json=bad)
        assert out.status_code == 422, (bad, out.text)
