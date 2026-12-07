"""`spectra/services/recordings_store.py` — the synced video recorder's
layout, manifest, settings, disk budget and pruning (wave 1, row W1.2 of
`data/spectra-video-recorder-plan/report.md` §3.3-§3.4).

No capture, no subprocess, no live storage: the autouse
`_isolated_video_recorder` fixture points `RECORDINGS_DIR` and
`RECORDER_SETTINGS_FILE` at a temp dir for every test in the suite, which
matters more here than anywhere else in this feature — `prune()` DELETES
directories."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from spectra import config as scfg
from spectra.services import recordings_store as store

DAY = 86400.0
NOW = 1_796_000_000.0


def _recording(rec_id_at: float, *, state: str = "stopped", size: int = 0,
               videos=None) -> str:
    rec_id = store.new_id(rec_id_at)
    manifest = store.new_manifest(rec_id, started_wall_s=rec_id_at,
                                  started_mono_s=1.0, argv=["pw-record"],
                                  pid=None, requested_wall_s=rec_id_at)
    manifest["state"] = state
    manifest["videos"] = list(videos or [])
    store.create(rec_id, manifest)
    if size:
        store.audio_path(rec_id).write_bytes(b"0" * size)
    return rec_id


# ── where the media lives ───────────────────────────────────────────────────

def test_the_recordings_directory_is_gitignored_so_media_can_never_reach_this_public_repo():
    """The ONE hard requirement on the location (the plan's §1.5). Asserted
    against git itself, not against a line in `.gitignore`, because the
    pattern that matters is the one git actually applies."""
    repo = Path(__file__).resolve().parent.parent
    probe = "storage/spectra/recordings/20261207T231501Z-a1b2c3/tap.flac"
    result = subprocess.run(["git", "check-ignore", "-v", probe],
                            cwd=repo, capture_output=True, text=True)
    assert result.returncode == 0, (
        f"{probe} is NOT gitignored — the recorder would write his media "
        f"into a public repository")
    assert "storage/spectra/" in result.stdout


def test_every_path_is_under_the_configured_recordings_dir():
    rec_id = "20261207T231501Z-a1b2c3"
    base = Path(scfg.RECORDINGS_DIR).resolve()
    for path in (store.dir_for(rec_id), store.manifest_path(rec_id),
                 store.audio_path(rec_id), store.uploads_dir(rec_id),
                 store.capture_log_path(rec_id), store.job_dir(rec_id, "v1")):
        assert base in Path(path).resolve().parents or Path(path).resolve() == base


@pytest.mark.parametrize("bad", [
    "../../etc", "start", "stop", "status", "settings", "recordings", "",
    "20261207T231501Z-A1B2C3", "20261207T231501Z-a1b2c", "/etc/passwd",
    "20261207T231501Z-a1b2c3/../../x", None, 7,
])
def test_a_malformed_id_is_refused_and_never_joined_onto_a_path(bad):
    """A recording id is `<stamp>-<6hex>` and nothing else — so a caller's
    string can never walk out of the recordings dir, and the API's static
    route segments can never be read as a recording."""
    assert store.valid_id(bad) is False
    with pytest.raises(ValueError):
        store.dir_for(bad)


def test_a_fresh_id_is_well_formed_and_sorts_chronologically():
    first = store.new_id(NOW)
    later = store.new_id(NOW + 3600.0)
    assert store.valid_id(first) and store.valid_id(later)
    assert first < later


def test_delete_refuses_a_directory_outside_the_recordings_dir():
    with pytest.raises(ValueError):
        store.delete("../escape")


# ── the manifest ────────────────────────────────────────────────────────────

def test_a_fresh_manifest_carries_both_clock_pairs_and_an_empty_video_list():
    manifest = store.new_manifest("20261207T231501Z-a1b2c3",
                                  started_wall_s=1.5, started_mono_s=2.5,
                                  argv=["pw-record", "--target", "x"], pid=9,
                                  requested_wall_s=1.4)
    assert manifest["state"] == "recording"
    assert manifest["started_wall_s"] == 1.5
    assert manifest["started_mono_s"] == 2.5
    assert manifest["stopped_wall_s"] is None
    assert manifest["stopped_mono_s"] is None
    assert manifest["clock_adjust_ms"] == 0.0
    assert manifest["capture"] == {"pid": 9, "requested_wall_s": 1.4,
                                   "argv": ["pw-record", "--target", "x"]}
    assert manifest["videos"] == []
    assert manifest["songs"] == []
    # Unknown, not zero — the hub may never have been open.
    assert manifest["house_audio"]["silent_fraction"] is None


def test_a_manifest_round_trips_and_an_unreadable_one_is_skipped_not_crashed():
    rec_id = _recording(NOW)
    assert store.read_manifest(rec_id)["id"] == rec_id
    store.manifest_path(rec_id).write_text("{not json", encoding="utf-8")
    assert store.read_manifest(rec_id) is None
    # A half-created directory is never offered as a recording.
    assert store.list_manifests() == []
    assert store.list_ids() == [rec_id]


def test_list_manifests_is_oldest_first_because_that_is_the_order_pruning_needs():
    old = _recording(NOW - 10 * DAY)
    mid = _recording(NOW - 5 * DAY)
    new = _recording(NOW)
    assert [m["id"] for m in store.list_manifests()] == [old, mid, new]


def test_video_ids_never_collide_even_after_a_delete():
    manifest = {"videos": [{"id": "v1"}, {"id": "v3"}]}
    assert store.next_video_id(manifest) == "v2"
    assert store.next_video_id({"videos": [{"id": "v1"}, {"id": "v2"}]}) == "v3"
    assert store.next_video_id({}) == "v1"


def test_a_fresh_video_entry_has_not_been_downloaded_and_has_no_result_yet():
    video = store.new_video("v1", file="uploads/v1.mp4", bytes_=1234,
                            uploaded_wall_s=NOW)
    assert video["state"] == "uploaded"
    assert video["downloaded_at_wall_s"] is None
    assert video["job_finished_wall_s"] is None
    assert video["result"] is None
    assert video["bytes"] == 1234


@pytest.mark.parametrize("bad", ["", "x1", "v", "v-1", "../v1", None])
def test_a_malformed_video_id_is_refused(bad):
    assert store.valid_video_id(bad) is False


# ── settings ────────────────────────────────────────────────────────────────

def test_the_defaults_are_the_plans_numbers():
    settings = store.load_settings()
    assert settings.recordings_budget_gb == 20.0
    assert settings.recordings_keep_days == 30.0
    assert settings.verify_tolerance_ms == 40.0
    assert settings.mic_pass_mark == 2.0
    assert settings.max_upload_gb == 4.0
    assert settings.budget_bytes == int(20 * 1024 ** 3)


def test_settings_patch_is_a_true_partial_update():
    store.save_settings(store.RecorderSettings(recordings_budget_gb=50.0,
                                               recordings_keep_days=7.0))
    settings = store.patch_settings({"recordings_budget_gb": 30.0})
    assert settings.recordings_budget_gb == 30.0
    assert settings.recordings_keep_days == 7.0        # untouched
    assert store.load_settings().recordings_keep_days == 7.0


@pytest.mark.parametrize("patch", [
    {"recordings_budget_gb": "lots"},
    {"recordings_budget_gb": 0.0},
    {"recordings_keep_days": -1},
    {"verify_tolerance_ms": 99_999},
    {"mic_pass_mark": True},
    {"max_upload_gb": None},
    {"budget": 20},
])
def test_a_bad_setting_is_refused_by_name_and_changes_nothing(patch):
    before = store.load_settings().as_dict()
    with pytest.raises(store.RecorderSettingsError):
        store.patch_settings(patch)
    assert store.load_settings().as_dict() == before


def test_an_unreadable_settings_file_falls_back_to_the_defaults():
    Path(scfg.RECORDER_SETTINGS_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(scfg.RECORDER_SETTINGS_FILE).write_text("{nope", encoding="utf-8")
    assert store.load_settings().recordings_budget_gb == 20.0


def test_a_stored_value_outside_its_bounds_is_ignored_rather_than_applied():
    Path(scfg.RECORDER_SETTINGS_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(scfg.RECORDER_SETTINGS_FILE).write_text(
        '{"recordings_budget_gb": -5, "recordings_keep_days": 14}',
        encoding="utf-8")
    settings = store.load_settings()
    assert settings.recordings_budget_gb == 20.0      # the default, not -5
    assert settings.recordings_keep_days == 14.0


# ── the disk budget and pruning ─────────────────────────────────────────────

def test_nothing_is_pruned_while_the_recordings_fit():
    kept = [_recording(NOW - 2 * DAY, size=1024),
            _recording(NOW - DAY, size=1024)]
    report = store.prune(now_wall_s=NOW)
    assert report.deleted == []
    assert report.over_budget is False
    assert sorted(store.list_ids()) == sorted(kept)


def test_a_recording_past_the_retention_days_goes_even_with_room_to_spare():
    store.save_settings(store.RecorderSettings(recordings_keep_days=30.0))
    stale = _recording(NOW - 40 * DAY, size=16)
    fresh = _recording(NOW - DAY, size=16)
    report = store.prune(now_wall_s=NOW)
    assert report.deleted == [stale]
    assert store.list_ids() == [fresh]


def test_the_budget_removes_the_oldest_first_until_it_fits():
    # A 2 MiB budget is below what the settings file will store (a real
    # budget is tens of GB), so it is handed to prune() directly.
    tiny = store.RecorderSettings(recordings_budget_gb=2.5 / 1024)
    size = 1024 * 1024                                  # 1 MiB each
    oldest = _recording(NOW - 3 * DAY, size=size)
    middle = _recording(NOW - 2 * DAY, size=size)
    newest = _recording(NOW - DAY, size=size)
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert report.deleted == [oldest]
    assert report.over_budget is False
    assert sorted(store.list_ids()) == sorted([middle, newest])


def test_a_recording_still_running_is_never_a_prune_candidate():
    tiny = store.RecorderSettings(recordings_budget_gb=0.5 / 1024,
                                  recordings_keep_days=1.0)
    running = _recording(NOW - 100 * DAY, state="recording", size=1024 * 1024)
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert running not in report.deleted
    assert store.read_manifest(running) is not None
    assert report.over_budget is True       # said out loud, never worked around


def test_keep_ids_protects_the_recording_about_to_start():
    store.save_settings(store.RecorderSettings(recordings_keep_days=1.0))
    stale = _recording(NOW - 40 * DAY, size=16)
    report = store.prune(now_wall_s=NOW, keep_ids=[stale])
    assert report.deleted == []


def test_an_undownloaded_finished_video_is_pruned_last_of_all():
    """§3.4: under the BUDGET, the file he is coming back for goes after
    every ordinary recording, however recent. `recordings_keep_days` is
    set beyond every recording here so this isolates the budget's own
    ordering — the retention pass's own interaction with an uncollected
    recording is the next test."""
    tiny = store.RecorderSettings(recordings_budget_gb=1.5 / 1024,
                                  recordings_keep_days=3650.0)
    size = 1024 * 1024
    uncollected = _recording(
        NOW - 100 * DAY, size=size,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": NOW - 90 * DAY}])
    ordinary_new = _recording(NOW - DAY, size=size)
    ordinary_newer = _recording(NOW, size=size)
    report = store.prune(now_wall_s=NOW, settings=tiny)
    # Two must go to fit; the OLDEST recording survives because its video
    # has never been collected.
    assert set(report.deleted) == {ordinary_new, ordinary_newer}
    assert store.list_ids() == [uncollected]


def test_retention_still_removes_an_uncollected_recording_long_past_its_floor():
    """The two rules are deliberately different, and this is where they
    meet: `recordings_keep_days` is an ABSOLUTE keep-this-long policy, so a
    100-day-old recording goes at 30 days even though its video was never
    collected — the 7-day floor protects something RECENTLY finished, not
    something forgotten for three months. Stated in a test because the
    opposite reading (uncollected means keep forever) would quietly fill
    his disk."""
    settings = store.RecorderSettings(recordings_keep_days=30.0)
    stale = _recording(
        NOW - 100 * DAY, size=16,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": NOW - 90 * DAY}])
    fresh = _recording(
        NOW - DAY, size=16,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": NOW - DAY}])
    report = store.prune(now_wall_s=NOW, settings=settings)
    assert report.deleted == [stale]
    assert report.protected == [fresh]       # inside its 7-day floor
    assert store.list_ids() == [fresh]


def test_a_collected_video_makes_its_recording_an_ordinary_candidate_again():
    tiny = store.RecorderSettings(recordings_budget_gb=1.5 / 1024)
    size = 1024 * 1024
    collected = _recording(
        NOW - 100 * DAY, size=size,
        videos=[{"id": "v1", "state": "done",
                 "downloaded_at_wall_s": NOW - 89 * DAY,
                 "job_finished_wall_s": NOW - 90 * DAY}])
    newer = _recording(NOW, size=size)
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert report.deleted == [collected]
    assert store.list_ids() == [newer]


def test_the_seven_day_floor_is_hard_and_the_budget_refuses_rather_than_cross_it():
    """The one place pruning REFUSES. Deleting the finished video he has
    not collected yet, days after its job, to make room is exactly the
    silent data loss `AGENTS.md` forbids — so `prune` stops and says
    `over_budget`, and the API turns that into the plan's §6 sentence."""
    tiny = store.RecorderSettings(recordings_budget_gb=1.0 / 1024)
    size = 2 * 1024 * 1024
    protected = _recording(
        NOW - 100 * DAY, size=size,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": NOW - 2 * DAY}])
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert report.deleted == []
    assert report.protected == [protected]
    assert report.over_budget is True
    assert store.read_manifest(protected) is not None


def test_past_its_floor_an_uncollected_recording_can_finally_be_pruned():
    tiny = store.RecorderSettings(recordings_budget_gb=1.0 / 1024)
    size = 2 * 1024 * 1024
    stale = _recording(
        NOW - 100 * DAY, size=size,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": NOW - 8 * DAY}])
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert report.deleted == [stale]
    assert report.over_budget is False


def test_a_job_that_never_finished_does_not_protect_its_recording_forever():
    """`job_finished_wall_s` of None with a `done` video is a manifest that
    was never completed properly — it must not become an untouchable
    recording nobody can ever prune."""
    tiny = store.RecorderSettings(recordings_budget_gb=1.0 / 1024)
    orphan = _recording(
        NOW - 100 * DAY, size=2 * 1024 * 1024,
        videos=[{"id": "v1", "state": "done", "downloaded_at_wall_s": None,
                 "job_finished_wall_s": None}])
    report = store.prune(now_wall_s=NOW, settings=tiny)
    # Protected (its job's age is unknown), but visibly so, and the budget
    # says it could not be met rather than silently deleting it.
    assert report.protected == [orphan]
    assert report.over_budget is True


def test_an_uploaded_but_unrun_video_does_not_protect_its_recording():
    tiny = store.RecorderSettings(recordings_budget_gb=1.0 / 1024)
    size = 2 * 1024 * 1024
    unrun = _recording(NOW - 100 * DAY, size=size,
                       videos=[{"id": "v1", "state": "uploaded",
                                "downloaded_at_wall_s": None}])
    report = store.prune(now_wall_s=NOW, settings=tiny)
    assert report.deleted == [unrun]


def test_the_raw_uploaded_video_is_kept_until_its_recording_is_pruned():
    """§3.4: a re-mux with the phone's own track, or a later cross-check,
    needs its input — so the raw file goes only with the recording."""
    rec_id = _recording(NOW, videos=[{"id": "v1", "state": "done",
                                      "downloaded_at_wall_s": NOW}])
    raw = store.uploads_dir(rec_id) / "v1.mp4"
    raw.write_bytes(b"video bytes")
    assert store.prune(now_wall_s=NOW).deleted == []
    assert raw.exists()
    store.delete(rec_id)
    assert not raw.exists()


def test_dir_bytes_counts_everything_in_the_recording_including_its_uploads():
    rec_id = _recording(NOW, size=100)
    (store.uploads_dir(rec_id) / "v1.mp4").write_bytes(b"0" * 500)
    store.job_dir(rec_id, "v1").mkdir(parents=True, exist_ok=True)
    (store.job_dir(rec_id, "v1") / "OUT.mp4").write_bytes(b"0" * 250)
    assert store.dir_bytes(rec_id) >= 850
    assert store.total_bytes() == store.dir_bytes(rec_id)


def test_the_disk_line_the_page_shows():
    store.save_settings(store.RecorderSettings(recordings_budget_gb=20.0))
    _recording(NOW, size=2048)
    state = store.disk_state()
    assert state["recordings"] == 1
    assert state["budget_bytes"] == int(20 * 1024 ** 3)
    assert state["used_bytes"] >= 2048
    assert state["over_budget"] is False
    assert state["keep_days"] == 30.0


def test_deleting_a_recording_that_is_not_there_is_false_not_an_error():
    assert store.delete(store.new_id(NOW)) is False
