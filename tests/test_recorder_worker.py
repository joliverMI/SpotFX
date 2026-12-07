"""THE JOB RUNNER, AGAINST A FAKE PACKAGE — wave 3, row W3.1 of
`data/spectra-video-recorder-plan/report.md`, built to VLAD's
`vlad-capture-avsync` interface 0.2.0.

NOTHING HERE INSTALLS, IMPORTS OR NEEDS VLAD'S PACKAGE. Every job is run
with a fake `produce` that returns the JSON the interface document
specifies, so these tests state what the recorder DOES WITH an answer:
which refusal becomes which sentence, what the page's figure is, what
happens to files that failed their check, and what one of our own
stricter pass marks does. The real package is exercised once, on
generated media, in `tests/test_recorder_worker_real.py`.

NO SUBPROCESS IS EVER SPAWNED. `spawn` is injected everywhere the runner
would launch the worker child, and `tests/conftest.py` holds
`recorder_jobs.RUNNER` at `None` for the whole suite so no dispatched job
can reach a real one either."""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from spectra.recorder_worker import job as worker_job
from spectra.recorder_worker import outcome
from spectra.services import recorder_jobs, recorder_runner
from spectra.services import recordings_store as store

NOW = 1_796_167_501.0


# ── a fake package ──────────────────────────────────────────────────────────

def package_json(**over) -> dict:
    """The shape of `produce --json` on a GOOD clip (interface 0.2.0's
    "Quick start"), with the live clip-1 numbers VLAD measured."""
    base = {
        "ok": True, "verdict": "good", "reason_code": None,
        "message": "the clean sound matches the phone's own sound to within 1 ms",
        "files": {"master": "final.mp4", "phone_mic": "final_phonemic.m4a",
                  "share": "final_share.mp4"},
        "offset_s": -117.6444, "drift_ppm": 0.0, "peak_over_rival": 4.72,
        "check": {
            "master": {"ok": True, "in_sync": True, "measured": True,
                       "residual_ms": -0.5, "worst_residual_ms": -0.5,
                       "confidence_ms": 0.8, "peak_over_rival": 31.2},
            "share": {"ok": True, "in_sync": True, "measured": True,
                      "residual_ms": -0.4, "worst_residual_ms": -0.9,
                      "confidence_ms": 0.7, "peak_over_rival": 30.1},
        },
        "lights": {"status": "not supplied"},
        "mic_match": {"ok": True, "offset_s": -117.6444},
    }
    base.update(over)
    return base


def refusal_json(code: str, message: str = "cannot place this clip") -> dict:
    return {"ok": False, "verdict": "refused", "reason_code": code,
            "message": message, "files": {}, "offset_s": None,
            "drift_ppm": None, "peak_over_rival": 1.1, "check": {},
            "lights": {"status": "not supplied"}, "mic_match": None}


class _Produced:
    def __init__(self, data: dict) -> None:
        self._data = data

    def as_dict(self) -> dict:
        return dict(self._data)


class _FakeProduce:
    """Stands in for `vlad_capture_avsync.produce`, and remembers exactly
    how it was called — which is how the "one call, whole recording, no
    lights, no tap-early" invariants are asserted."""

    def __init__(self, data: dict, *, writes: bool = True) -> None:
        self.data = data
        self.writes = writes
        self.calls: list[tuple] = []

    def __call__(self, video, recording, out, **kwargs):
        self.calls.append((video, recording, out, kwargs))
        data = dict(self.data)
        if self.writes and data.get("files"):
            made = {}
            for key, name in data["files"].items():
                path = Path(out).with_name(f"{key}-{Path(name).name}")
                path.write_bytes(b"fake media")
                made[key] = str(path)
            data["files"] = made
        return _Produced(data)


def make_job(tmp_path, *, tolerance_ms=15.0, pass_mark=2.0, clip_s=31.0,
             video_name="v1.mp4") -> Path:
    job_dir = tmp_path / "job"
    job_dir.mkdir(parents=True, exist_ok=True)
    video = tmp_path / video_name
    video.write_bytes(b"fake video")
    recording = tmp_path / "tap.flac"
    recording.write_bytes(b"fake flac")
    (job_dir / worker_job.JOB_FILE).write_text(json.dumps({
        "job_version": 1, "rec_id": "20261207T231501Z-a1b2c3", "video_id": "v1",
        "video_path": str(video), "recording_path": str(recording),
        "tolerance_ms": tolerance_ms, "pass_mark": pass_mark,
        "keep_mic": False, "clip_s": clip_s, "recording_state": "stopped",
    }))
    return job_dir


@pytest.fixture(autouse=True)
def _no_ffprobe(monkeypatch):
    """The worker's own clip probe is a real `ffprobe` call. Faked here so
    these tests never run a binary, and so the short-clip note can be
    driven from a number."""
    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout="31.000\n", stderr="")
    monkeypatch.setattr(worker_job.subprocess, "run", fake_run)


# ── the page's figure ───────────────────────────────────────────────────────

def test_the_page_s_figure_is_the_worst_residual_rounded_up():
    """VLAD's answer 9: use `worst_residual_ms`, not `residual_ms`, since
    the END of a clip can be out while the whole reads well. It is the
    worst across BOTH checked files, and rounded UP to 5 ms so the number
    is never understated."""
    package = package_json()
    assert outcome.worst_residual_ms(package) == -0.9      # the share copy's
    assert outcome.within_ms(package) == 5.0

    package["check"]["master"]["worst_residual_ms"] = -31.0
    assert outcome.worst_residual_ms(package) == -31.0
    assert outcome.within_ms(package) == 35.0


def test_the_measurement_s_own_spread_is_reported_beside_it_not_added_in():
    package = package_json()
    package["check"]["master"]["confidence_ms"] = 9.0
    assert outcome.spread_ms(package) == 9.0
    # The headline is still the residual alone.
    assert outcome.within_ms(package) == 5.0


def test_a_whole_clip_residual_stands_in_when_no_worst_was_reported():
    package = package_json()
    for entry in package["check"].values():
        entry.pop("worst_residual_ms")
    assert outcome.worst_residual_ms(package) == -0.5


def test_nothing_measured_means_no_figure_at_all():
    assert outcome.within_ms(refusal_json("no_clear_match")) is None
    assert outcome.worst_residual_ms({"check": {}}) is None
    assert recorder_jobs.confidence_sentence({"within_ms": None}) is None


def test_a_short_clip_says_so_in_its_own_line():
    assert outcome.short_clip_note(31.0) is None
    note = outcome.short_clip_note(12.0)
    assert "12 seconds" in note and "20 seconds" in note


def test_a_fitted_drift_is_said_only_when_there_was_one():
    assert outcome.drift_note(0.0) is None
    assert outcome.drift_note(None) is None
    assert "12.0 ppm" in outcome.drift_note(12.0)
    assert "slow" in outcome.drift_note(-12.0)


# ── one job, in the worker ──────────────────────────────────────────────────

def test_a_good_clip_comes_back_with_its_files_and_the_vlad_wording(tmp_path):
    job_dir = make_job(tmp_path)
    produce = _FakeProduce(package_json())
    result = worker_job.run(job_dir, produce=produce)

    assert result["ok"] is True
    assert result["reason_code"] is None
    assert result["within_ms"] == 5.0
    assert result["worst_residual_ms"] == -0.9
    assert result["strength"] == 4.72
    assert result["offset_s"] == -117.6444
    assert set(result["files"]) == {"master", "phone_mic", "share"}
    # THE SENTENCE, worded VLAD's way and nowhere else.
    assert result["reason"] == ("The clean sound matches your phone's own "
                                "sound to within 5 ms, checked.")
    assert "picture" not in result["reason"] and "light" not in result["reason"]
    assert result["result_version"] == outcome.RESULT_VERSION


def test_it_makes_exactly_one_produce_call_on_the_whole_uncut_recording(tmp_path):
    """The interface's own advice (its "produce or the three-command
    chain?"), and VLAD's answer 4: never pre-cut the recording, because a
    rival placement outside the cut would go unseen."""
    job_dir = make_job(tmp_path, tolerance_ms=40.0)
    produce = _FakeProduce(package_json())
    worker_job.run(job_dir, produce=produce)

    assert len(produce.calls) == 1
    video, recording, out, kwargs = produce.calls[0]
    assert recording == str(tmp_path / "tap.flac")         # the file as it is
    assert Path(out).parent == job_dir
    assert kwargs == {"keep_mic": False, "tolerance_s": 0.040}
    # NOT asked for, each for a stated reason in the module docstring.
    for never in ("lights", "tap_start_s", "tap_early_s", "overwrite",
                  "hint_s"):
        assert never not in kwargs


def test_the_steps_and_the_package_s_whole_answer_are_written_down(tmp_path):
    job_dir = make_job(tmp_path)
    worker_job.run(job_dir, produce=_FakeProduce(package_json()))

    progress = json.loads((job_dir / worker_job.PROGRESS_FILE).read_text())
    assert progress["step"] == "finishing"
    assert [s["key"] for s in progress["steps"]] == [
        "reading", "producing", "finishing"]
    log = (job_dir / worker_job.LOG_FILE).read_text()
    # The plan's §6: the FULL package output lands in the job's log, for VLAD.
    assert '"peak_over_rival": 4.72' in log
    assert "vlad-capture-avsync" in log
    assert json.loads((job_dir / worker_job.RESULT_FILE).read_text())["ok"]


@pytest.mark.parametrize("package_code,ours", sorted(
    outcome.PACKAGE_REASONS.items()))
def test_every_vlad_reason_code_becomes_a_sentence_for_a_person(
        tmp_path, package_code, ours):
    job_dir = make_job(tmp_path)
    result = worker_job.run(
        job_dir, produce=_FakeProduce(refusal_json(package_code)))

    assert result["ok"] is False
    assert result["reason_code"] == ours
    text = result["reason"]
    assert text in recorder_jobs.REASONS.values()
    assert text[-1] in ".?" and len(text) > 30
    assert "Traceback" not in text and package_code not in text
    # The technical word VLAD used is kept, in its own field.
    assert result["package_reason_code"] == package_code


def test_a_bad_command_line_is_never_shown_as_could_not_sync_this_clip(tmp_path):
    """VLAD's answer 12 and his exit-code change: exit 64 means the
    recorder asked wrongly. Telling him his clip could not be synced
    would send him off to film it again for our bug."""
    job_dir = make_job(tmp_path)
    result = worker_job.run(
        job_dir, produce=_FakeProduce(refusal_json("bad_arguments")))

    assert result["reason_code"] == "bad_arguments"
    assert "Could not sync this clip" not in result["reason"]
    assert "the recorder's own fault" in result["reason"]


def test_a_file_measured_out_of_sync_is_refused_and_its_error_reported(tmp_path):
    """The 2026-12-01 clip-1 failure, in the shape the package now
    reports it: 0.99 s late, measured, and not delivered."""
    bad = refusal_json("out_of_sync",
                       "master file: the clean sound is 987 ms late (limit 15 ms)")
    bad["verdict"] = "failed"
    bad["check"] = {"master": {"ok": False, "in_sync": False, "measured": True,
                               "residual_ms": -987.0,
                               "worst_residual_ms": -990.0,
                               "confidence_ms": 9.3}}
    job_dir = make_job(tmp_path)
    result = worker_job.run(job_dir, produce=_FakeProduce(bad))

    assert result["reason_code"] == "verify_failed"
    assert result["files"] == {}
    assert result["worst_residual_ms"] == -990.0
    assert result["within_ms"] == 990.0
    assert "987 ms late" in result["detail"]


def test_a_clip_that_could_not_be_checked_is_its_own_sentence(tmp_path):
    job_dir = make_job(tmp_path)
    result = worker_job.run(
        job_dir, produce=_FakeProduce(refusal_json("not_checked")))
    assert result["reason_code"] == "verify_refused"
    assert "could not confirm" in result["reason"]


def test_his_own_stricter_pass_mark_refuses_and_deletes_what_was_written(tmp_path):
    """The package's mark of 2 is fixed in the package; `mic_pass_mark`
    can only be stricter (interface 0.2.0). A clip that cleared VLAD's
    mark but not his must not be downloadable, so the files the package
    wrote are removed."""
    job_dir = make_job(tmp_path, pass_mark=6.0)
    produce = _FakeProduce(package_json())            # peak_over_rival 4.72
    result = worker_job.run(job_dir, produce=produce)

    assert result["ok"] is False
    assert result["reason_code"] == "weak"
    assert result["files"] == {}
    assert "4.72" in result["detail"] and "6" in result["detail"]
    assert not list(job_dir.glob("master-*")), "a refused file was left behind"


def test_a_pass_mark_at_or_below_vlad_s_own_changes_nothing(tmp_path):
    job_dir = make_job(tmp_path, pass_mark=2.0)
    result = worker_job.run(job_dir, produce=_FakeProduce(package_json()))
    assert result["ok"] is True


def test_a_missing_package_is_a_sentence_and_not_a_crash(tmp_path):
    job_dir = make_job(tmp_path)

    def no_package():
        raise worker_job.JobError("package_missing",
                                  "vlad_capture_avsync could not be imported")

    original = worker_job.load_package
    worker_job.load_package = no_package
    try:
        result = worker_job.run(job_dir)
    finally:
        worker_job.load_package = original

    assert result["reason_code"] == "package_missing"
    assert result["reason"] == recorder_jobs.REASONS["package_missing"]
    assert "ask VLAD" in result["reason"]


def test_the_package_blowing_up_is_a_sentence_too_with_the_trace_in_the_log(tmp_path):
    job_dir = make_job(tmp_path)

    def explode(*args, **kwargs):
        raise RuntimeError("scipy said no")

    result = worker_job.run(job_dir, produce=explode)
    assert result["reason_code"] == "package_crashed"
    assert "Traceback" not in result["reason"]
    assert "RuntimeError" in result["detail"]
    assert "Traceback" in (job_dir / worker_job.LOG_FILE).read_text()


def test_an_input_that_is_gone_is_refused_before_any_work(tmp_path):
    job_dir = make_job(tmp_path)
    (tmp_path / "tap.flac").unlink()
    produce = _FakeProduce(package_json())
    result = worker_job.run(job_dir, produce=produce)
    assert result["reason_code"] == "input_missing"
    assert produce.calls == []


def test_a_tolerance_of_zero_is_not_silently_read_as_the_default(tmp_path):
    job_dir = make_job(tmp_path, tolerance_ms=0.0)
    produce = _FakeProduce(package_json())
    worker_job.run(job_dir, produce=produce)
    assert produce.calls[0][3]["tolerance_s"] == 0.0


def test_a_result_that_would_not_serialise_still_lands_as_a_result(tmp_path):
    """A future package version handing back something exotic must not
    turn a job that SUCCEEDED into "the worker stopped without saying
    why"."""
    class _Exotic(float):
        pass

    package = package_json()
    package["offset_s"] = _Exotic(-117.6444)
    package["mic_match"] = {"windows": object()}
    job_dir = make_job(tmp_path)
    result = worker_job.run(job_dir, produce=_FakeProduce(package))

    assert result["ok"] is True
    landed = json.loads((job_dir / worker_job.RESULT_FILE).read_text())
    assert landed["ok"] is True


def test_a_job_directory_with_no_job_file_says_so(tmp_path):
    job_dir = tmp_path / "empty"
    job_dir.mkdir()
    result = worker_job.run(job_dir)
    assert result["reason_code"] == "input_missing"
    assert (job_dir / worker_job.RESULT_FILE).exists()


def test_the_worker_calls_exactly_one_binary_and_it_is_ffprobe(tmp_path, monkeypatch):
    """The worker's own single spawn is a duration probe. The package runs
    ffmpeg and ffprobe for itself; nothing else of ours does, and the
    allowlist is enforced rather than described — the same shape as the
    capture's (`video_recorder.ALLOWED_EXTERNAL_COMMANDS`). Proved by
    actually running a job through each of the worker's own scenarios and
    watching what it hands `subprocess.run`, not by reading its source."""
    assert worker_job.ALLOWED_EXTERNAL_COMMANDS == frozenset({"ffprobe"})
    calls: list[list[str]] = []

    def spying_run(argv, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="31.000\n", stderr="")

    monkeypatch.setattr(worker_job.subprocess, "run", spying_run)

    def crashing_produce(*_a, **_kw):
        raise RuntimeError("boom")

    for produce, want_reason in (
        (_FakeProduce(package_json()), None),
        (_FakeProduce(refusal_json("no_clear_match")), "weak"),
        (crashing_produce, "package_crashed"),
    ):
        calls.clear()
        job_dir = make_job(tmp_path)
        result = worker_job.run(job_dir, produce=produce)
        assert [argv[0] for argv in calls] == ["ffprobe"], (result, calls)
        if want_reason is not None:
            assert result["reason_code"] == want_reason


def test_the_entry_point_takes_one_job_directory_and_nothing_else(tmp_path):
    from spectra.recorder_worker import __main__ as entry

    assert entry.main([]) == 64
    assert entry.main([str(tmp_path), "extra"]) == 64
    assert entry.main([str(tmp_path / "nope")]) == 64


# ── the live process's half ─────────────────────────────────────────────────

def _recording(video_file="uploads/v1.mp4", *, state="stopped") -> tuple[str, dict]:
    rec_id = store.new_id(NOW)
    manifest = store.new_manifest(rec_id, started_wall_s=NOW, started_mono_s=1.0,
                                  argv=["pw-record"], pid=1, requested_wall_s=NOW)
    manifest["state"] = state
    manifest["videos"] = [store.new_video("v1", file=video_file, bytes_=4096,
                                          uploaded_wall_s=NOW,
                                          probe={"duration_s": 31.0})]
    manifest["videos"][0]["outputs"] = {"raw": video_file}
    store.create(rec_id, manifest)
    store.audio_path(rec_id).write_bytes(b"FLaC")
    (store.uploads_dir(rec_id)).mkdir(parents=True, exist_ok=True)
    (store.dir_for(rec_id) / video_file).write_bytes(b"fake video")
    return rec_id, manifest


class _FakeChild:
    """A spawned worker that writes the result file it was going to write
    and exits, without a process anywhere."""

    def __init__(self, job_dir, result: dict | None, *, returncode=0,
                 stderr=b"", hang=False) -> None:
        self.job_dir = Path(job_dir)
        self.result = result
        self.returncode = returncode
        self.pid = 424242
        self._stderr = stderr
        self.hang = hang
        self.killed: list[int] = []

    async def communicate(self):
        if self.hang:
            await asyncio.sleep(3600)
        if self.result is not None:
            (self.job_dir / worker_job.RESULT_FILE).write_text(
                json.dumps(self.result))
        return b"", self._stderr

    async def wait(self):
        return self.returncode

    def kill(self):
        self.killed.append(9)


def _spawner(result, **kw):
    seen: dict = {}

    async def spawn(*argv, **kwargs):
        seen["argv"] = list(argv)
        seen["kwargs"] = kwargs
        return _FakeChild(argv[-1], result, **kw)

    return spawn, seen


def test_the_runner_writes_a_job_file_the_child_can_be_handed(tmp_path):
    rec_id, manifest = _recording()
    store.patch_settings({"verify_tolerance_ms": 25.0, "mic_pass_mark": 3.5})
    spawn, seen = _spawner({"ok": True, "files": {}})

    asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                               spawn=spawn))

    job_dir = store.job_dir(rec_id, "v1")
    written = json.loads((job_dir / worker_job.JOB_FILE).read_text())
    assert written["video_path"] == str(store.dir_for(rec_id) / "uploads/v1.mp4")
    assert written["recording_path"] == str(store.audio_path(rec_id))
    assert written["tolerance_ms"] == 25.0        # HIS settings, not a constant
    assert written["pass_mark"] == 3.5
    assert Path(written["video_path"]).is_absolute()


def test_the_child_is_held_to_one_exact_command_line(tmp_path):
    import sys

    rec_id, manifest = _recording()
    spawn, seen = _spawner({"ok": True, "files": {}})
    asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                               spawn=spawn))

    argv = seen["argv"]
    assert argv[:3] == [sys.executable, "-m", "spectra.recorder_worker"]
    assert argv[3] == str(store.job_dir(rec_id, "v1"))
    assert seen["kwargs"]["start_new_session"] is True
    env = seen["kwargs"]["env"]
    assert env["OMP_NUM_THREADS"] == "2" and env["OPENBLAS_NUM_THREADS"] == "2"

    # And anything else is refused AT the spawn site, not merely in prose.
    for bad in ([], ["python"], [sys.executable, "-c", "print(1)", "x"],
                [sys.executable, "-m", "pip", "install", "x"],
                ["/bin/sh", "-m", "spectra.recorder_worker", "/tmp"]):
        with pytest.raises(ValueError):
            recorder_runner._assert_worker_argv(bad)


def test_the_timeout_follows_the_clip_s_length_from_vlad_s_measurements():
    """VLAD measured `produce` at 269 s for a 31 s clip on one core, and
    warned that a clip of several minutes outgrows a 20 minute limit."""
    assert recorder_runner.timeout_s(None) == pytest.approx(
        900 + 25 * recorder_runner.TIMEOUT_UNKNOWN_CLIP_S)
    assert recorder_runner.timeout_s(31.0) == pytest.approx(900 + 25 * 31)
    assert recorder_runner.timeout_s(31.0) > 269 * 5
    assert recorder_runner.timeout_s(10_000.0) == recorder_runner.TIMEOUT_MAX_S


def test_the_child_s_files_become_downloads_named_relative_to_the_recording(tmp_path):
    rec_id, manifest = _recording()
    job_dir = store.job_dir(rec_id, "v1")
    result = {"ok": True, "within_ms": 5.0, "files": {
        "master": str(job_dir / "synced.mp4"),
        "share": str(job_dir / "synced_share.mp4"),
        "phone_mic": str(job_dir / "synced_phonemic.m4a")}}
    spawn, _ = _spawner(result)

    got = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                     spawn=spawn))
    assert got["outputs"] == {"synced": "jobs/v1/synced.mp4",
                              "share": "jobs/v1/synced_share.mp4",
                              "phonemic": "jobs/v1/synced_phonemic.m4a"}


def test_a_file_the_child_wrote_outside_the_recording_is_not_recorded(tmp_path):
    rec_id, manifest = _recording()
    spawn, _ = _spawner({"ok": True, "files": {"master": "/tmp/elsewhere.mp4"}})
    got = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                     spawn=spawn))
    assert got["outputs"] == {}


def test_the_raw_upload_survives_a_job_that_produced_nothing():
    rec_id, manifest = _recording()
    video = store.find_video(manifest, "v1")
    recorder_jobs.land_result(manifest, video,
                              recorder_jobs.failure_result("weak"))
    assert video["outputs"] == {"raw": "uploads/v1.mp4"}
    assert video["state"] == "failed"


def test_a_failed_rerun_leaves_no_download_from_the_attempt_before_it():
    """A re-run removes the previous attempt's files before it starts, so
    keeping its `synced` name would answer "that file is not on disk any
    more" where the page should be saying WHY this attempt failed."""
    rec_id, manifest = _recording()
    video = store.find_video(manifest, "v1")
    recorder_jobs.land_result(manifest, video, {
        "ok": True, "within_ms": 5.0,
        "outputs": {"synced": "jobs/v1/synced.mp4",
                    "share": "jobs/v1/synced_share.mp4"}})
    assert video["outputs"]["synced"] == "jobs/v1/synced.mp4"

    recorder_jobs.land_result(manifest, video,
                              recorder_jobs.failure_result("ambiguous"))
    assert video["outputs"] == {"raw": "uploads/v1.mp4"}


def test_a_job_that_runs_too_long_is_stopped_and_said_so(monkeypatch):
    """NOTE THE `killpg` INJECTION, and why it is not optional here: the
    fake child's pid is a made-up number, and a real `os.killpg` on a
    made-up number would signal whatever process group on this machine
    happens to hold it. The signals are recorded instead."""
    rec_id, manifest = _recording()
    monkeypatch.setattr(recorder_runner, "TIMEOUT_BASE_S", 0.01)
    monkeypatch.setattr(recorder_runner, "TIMEOUT_PER_CLIP_S", 0.0)
    monkeypatch.setattr(recorder_runner, "STOP_GRACE_S", 0.01)
    spawn, _ = _spawner(None, hang=True)
    signalled: list[tuple[int, int]] = []

    result = asyncio.run(recorder_runner.run_worker_job(
        rec_id, "v1", manifest, spawn=spawn,
        killpg=lambda pid, sig: signalled.append((pid, int(sig)))))
    assert result["reason_code"] == "timed_out"
    assert "too long" in result["reason"]
    assert result["step"] == "queued"
    # Stopped by the child's OWN session id, never a pattern on an argv.
    assert signalled and signalled[0][0] == 424242


def test_a_child_that_dies_without_a_result_is_not_called_a_refusal():
    rec_id, manifest = _recording()
    spawn, _ = _spawner(None, returncode=1, stderr=b"MemoryError\n")
    result = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                        spawn=spawn))
    assert result["reason_code"] == "worker_crashed"
    assert "MemoryError" in result["detail"]
    assert "Could not sync this clip" not in result["reason"]


def test_a_worker_that_cannot_be_started_at_all_says_that():
    rec_id, manifest = _recording()

    async def spawn(*argv, **kwargs):
        raise FileNotFoundError(2, "No such file", argv[0])

    result = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                        spawn=spawn))
    assert result["reason_code"] == "worker_unavailable"


def test_a_clip_is_never_matched_against_a_recording_still_running():
    rec_id, manifest = _recording(state="recording")

    async def spawn(*argv, **kwargs):            # pragma: no cover
        raise AssertionError("a job was started on a running recording")

    result = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                        spawn=spawn))
    assert result["reason_code"] == "recording_running"


def test_a_recording_whose_sound_is_gone_refuses_before_spawning_anything():
    rec_id, manifest = _recording()
    store.audio_path(rec_id).unlink()

    async def spawn(*argv, **kwargs):            # pragma: no cover
        raise AssertionError("a job was started with no recording")

    result = asyncio.run(recorder_runner.run_worker_job(rec_id, "v1", manifest,
                                                        spawn=spawn))
    assert result["reason_code"] == "recording_gone"


def test_a_rerun_clears_the_previous_attempt_s_outputs_and_result():
    rec_id, manifest = _recording()
    job_dir = store.job_dir(rec_id, "v1")
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / worker_job.RESULT_FILE).write_text('{"ok": true}')
    (job_dir / "synced.mp4").write_bytes(b"old")
    (job_dir / worker_job.LOG_FILE).write_text("the first attempt\n")

    video = store.find_video(manifest, "v1")
    recorder_runner.prepare(rec_id, "v1", manifest, video)

    assert not (job_dir / worker_job.RESULT_FILE).exists()
    assert not (job_dir / "synced.mp4").exists()
    # The log is the account of EVERY attempt and is never cleared.
    assert "the first attempt" in (job_dir / worker_job.LOG_FILE).read_text()


# ── after a restart ─────────────────────────────────────────────────────────

def test_a_job_the_child_finished_while_we_were_down_is_adopted():
    """The worker only ever writes a "files" key of absolute paths, never
    "outputs" — this fixture matches that real shape."""
    rec_id, manifest = _recording()
    video = store.find_video(manifest, "v1")
    video["state"] = "producing"
    store.write_manifest(rec_id, manifest)
    job_dir = store.job_dir(rec_id, "v1")
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / worker_job.RESULT_FILE).write_text(json.dumps(
        {"ok": True, "within_ms": 5.0, "reason": "good",
         "files": {"master": str(job_dir / "synced.mp4")}}))

    assert recorder_runner.recover_jobs() == [f"{rec_id}/v1"]
    landed = store.find_video(store.read_manifest(rec_id), "v1")
    assert landed["state"] == "done"
    assert landed["outputs"]["synced"] == "jobs/v1/synced.mp4"
    assert landed["outputs"]["raw"] == "uploads/v1.mp4"


def test_a_job_with_nothing_to_adopt_lands_as_interrupted():
    rec_id, manifest = _recording()
    video = store.find_video(manifest, "v1")
    video["state"] = "producing"
    store.write_manifest(rec_id, manifest)

    recorder_runner.recover_jobs()
    landed = store.find_video(store.read_manifest(rec_id), "v1")
    assert landed["state"] == "failed"
    assert landed["result"]["reason_code"] == "interrupted"
    assert "run it again" in landed["result"]["reason"]


def test_one_unreadable_recording_does_not_stop_the_others_landing():
    """`recover_jobs()` runs in the app's lifespan. The engine coming up
    matters more than landing one job's state."""
    broken, broken_manifest = _recording()
    broken_manifest["videos"] = ["not a video entry at all"]
    store.write_manifest(broken, broken_manifest)
    good, good_manifest = _recording()
    video = store.find_video(good_manifest, "v1")
    video["state"] = "producing"
    store.write_manifest(good, good_manifest)

    touched = recorder_runner.recover_jobs()

    assert touched == [f"{good}/v1"]
    assert store.find_video(store.read_manifest(good), "v1")["state"] == "failed"


def test_a_finished_video_is_left_alone_by_recovery():
    rec_id, manifest = _recording()
    video = store.find_video(manifest, "v1")
    recorder_jobs.land_result(manifest, video, {"ok": True, "within_ms": 5.0})
    store.write_manifest(rec_id, manifest)
    assert recorder_runner.recover_jobs() == []


# ── dispatch ────────────────────────────────────────────────────────────────

def test_a_dispatched_job_answers_at_once_and_lands_later():
    rec_id, _ = _recording()
    ran = asyncio.Event()

    async def runner(rec, vid, manifest):
        await asyncio.sleep(0)
        ran.set()
        return {"ok": True, "within_ms": 5.0, "files": {}}

    async def drive():
        entry = await recorder_jobs.start_job(rec_id, "v1", runner=runner)
        assert entry["state"] == "queued"      # the press is answered NOW
        assert recorder_jobs.is_running(rec_id, "v1")
        await asyncio.wait_for(ran.wait(), timeout=5)
        await asyncio.sleep(0)
        return store.find_video(store.read_manifest(rec_id), "v1")

    landed = asyncio.run(drive())
    assert landed["state"] == "done"


def test_a_second_press_joins_the_job_already_running_rather_than_doubling_it():
    rec_id, _ = _recording()
    starts = []
    release = asyncio.Event()

    async def runner(rec, vid, manifest):
        starts.append(1)
        await release.wait()
        return {"ok": True, "within_ms": 5.0, "files": {}}

    async def drive():
        await recorder_jobs.start_job(rec_id, "v1", runner=runner)
        await asyncio.sleep(0)
        await recorder_jobs.start_job(rec_id, "v1", runner=runner)
        await asyncio.sleep(0)
        release.set()
        task = recorder_jobs._TASKS.get((rec_id, "v1"))
        if task is not None:
            await task

    asyncio.run(drive())
    assert starts == [1]


def test_a_runner_that_hands_back_nonsense_is_a_stated_failure():
    rec_id, _ = _recording()

    async def runner(rec, vid, manifest):
        return "finished?"

    entry = asyncio.run(recorder_jobs.run_job(rec_id, "v1", runner=runner))
    assert entry["state"] == "failed"
    assert entry["result"]["reason_code"] == "worker_crashed"


def test_the_page_is_handed_the_child_s_own_progress():
    rec_id, manifest = _recording()
    job_dir = store.job_dir(rec_id, "v1")
    job_dir.mkdir(parents=True, exist_ok=True)
    worker_job.write_progress(job_dir, "producing")

    view = recorder_jobs.video_view(manifest, store.find_video(manifest, "v1"))
    assert view["progress"]["step"] == "producing"
    assert view["progress"]["label"].startswith("Matching the phone's sound")
    assert view["running"] is False


def test_a_video_that_never_ran_has_no_progress():
    rec_id, manifest = _recording()
    view = recorder_jobs.video_view(manifest, store.find_video(manifest, "v1"))
    assert view["progress"] is None


# ── the shape the page reads ────────────────────────────────────────────────

def test_the_result_shape_is_one_shape_for_success_and_failure(tmp_path):
    """Wave 2's page reads ONE shape. Both branches carry
    `result_version`, `reason_code`, `reason`, `detail`, `step` and
    `files`, so a card never has to guess which kind of result it has."""
    job_dir = make_job(tmp_path)
    good = worker_job.run(job_dir, produce=_FakeProduce(package_json()))
    job_dir2 = make_job(tmp_path / "second")
    bad = worker_job.run(job_dir2,
                         produce=_FakeProduce(refusal_json("ambiguous_match")))
    shared = {"ok", "result_version", "reason_code", "reason", "detail",
              "step", "files", "finished_wall_s", "within_ms",
              "worst_residual_ms", "strength", "offset_s"}
    assert shared <= set(good) and shared <= set(bad)
    assert set(recorder_jobs.failure_result("weak")) >= {
        "ok", "result_version", "reason_code", "reason", "detail", "step",
        "files", "finished_wall_s"}
