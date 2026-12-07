"""THE JOB RUNNER AGAINST THE REAL PACKAGE, ON MEDIA IT MAKES ITSELF —
wave 3, row W3.2 of `data/spectra-video-recorder-plan/report.md`.

IT SKIPS unless `vlad-capture-avsync` is importable and `ffmpeg`/`ffprobe`
are on PATH, because the package is a private wheel pinned by hash
outside this PUBLIC repository (`requirements-recorder.txt`) and is not
installed on an ordinary machine. Nothing here is a substitute for
`tests/test_recorder_worker.py`, which states the recorder's behaviour
against a fake; this file answers the one question a fake cannot: does
the recorder read what the REAL package actually returns?

THE MEDIA IS GENERATED, EVERY TIME, FROM VLAD's OWN `make_example.py`
RECIPE (interface 0.2.0, "Proven example"): noise bursts at irregular
times as the house recording, a slice of the same noise 150 ms earlier
as the phone's mic, and a grey 30 fps picture over it — with a KNOWN
answer, `mux offset -1.35 s`. No fixture media is committed, and nothing
reads a real recording: his own clips are private footage and never enter
this repository, a test, or a log.

Three things are proved here, and the third is the one that matters most:

  1. A clip that IS in the recording is placed, delivered and checked,
     and the recorder reads the offset, the strength and the page's
     figure out of the real JSON.
  2. A clip that is NOT in the recording is REFUSED, with no number
     invented.
  3. A finished file that is SECONDS OUT is caught by the check and
     mapped to "it has not been kept" — the 2026-12-01 failure, where a
     delivered clip's clean audio was 0.99 s late and every check of the
     day passed it.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from spectra.recorder_worker import job as worker_job
from spectra.recorder_worker import outcome

HAVE_PACKAGE = importlib.util.find_spec("vlad_capture_avsync") is not None
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

pytestmark = pytest.mark.skipif(
    not (HAVE_PACKAGE and HAVE_FFMPEG),
    reason=("needs VLAD's vlad-capture-avsync (a hash-pinned private wheel, "
            "see requirements-recorder.txt) plus ffmpeg and ffprobe"))

#: VLAD's recipe: the clip starts 1.5 s into the recording, and the
#: recording's ear is 150 ms EARLY, so the mux offset is -1.35 s.
TRUTH_OFFSET_S = -1.35
RATE = 48000
CLIP_S = 18
RECORDING_S = 24
#: A deliberately wrong offset, chosen as VLAD's own example does, so the
#: finished file is just under a second out.
WRONG_OFFSET_S = -0.363


def _wav(path: Path, samples, rate: int = RATE) -> None:
    import numpy as np

    handle = wave.open(str(path), "wb")
    handle.setparams((1, 2, rate, 0, "NONE", ""))
    handle.writeframes((np.clip(samples, -1, 1) * 32000).astype("<i2").tobytes())
    handle.close()


def _noise_recording(seed: int, seconds: int):
    """Noise bursts at irregular times — music-like enough to place, and
    unlike any other seed's."""
    import numpy as np

    rng = np.random.default_rng(seed)
    track = np.zeros(seconds * RATE)
    for start in np.cumsum(rng.uniform(0.12, 0.6, seconds * 3)):
        index = int(start * RATE)
        count = min(9600, len(track) - index)
        if count > 0:
            track[index:index + count] += (
                rng.normal(size=count) * np.exp(-np.arange(count) / 1500)
                * rng.uniform(0.2, 0.6))
    return track


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    """clip.mp4 + recording.flac with a known answer, and a second
    recording the clip is NOT in."""
    import numpy as np

    rng = np.random.default_rng(11)
    out = tmp_path_factory.mktemp("avsync-example")
    house = _noise_recording(7, RECORDING_S)
    _wav(out / "recording.wav", house)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i",
                    str(out / "recording.wav"), str(out / "recording.flac")],
                   check=True)

    # The phone's mic: the same sound 1.5 s in, heard 150 ms LATER than
    # the recording's own ear, with its own noise on top.
    skip = int(round((1.5 - 0.150) * RATE))
    mic = (house[skip:skip + CLIP_S * RATE] * 0.5
           + rng.normal(size=CLIP_S * RATE) * 0.01)
    _wav(out / "mic.wav", mic)

    frames = np.repeat(
        np.clip(60 + rng.normal(0, 0.3, CLIP_S * 30), 0, 255).astype(np.uint8),
        64 * 48 * 3).tobytes()
    subprocess.run(
        "ffmpeg -y -v error -f rawvideo -pix_fmt rgb24 -s 64x48 -r 30 -i - "
        f"-i {out / 'mic.wav'} -c:v libx264 -pix_fmt yuv420p -c:a aac "
        f"-shortest {out / 'clip.mp4'}".split(), input=frames, check=True)

    # A recording of something else entirely, for the refusal.
    _wav(out / "elsewhere.wav", _noise_recording(99, RECORDING_S))
    return out


def _job(tmp_path: Path, example: Path, *, recording="recording.flac",
         tolerance_ms=15.0, pass_mark=2.0) -> Path:
    job_dir = tmp_path / "job"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / worker_job.JOB_FILE).write_text(json.dumps({
        "job_version": 1, "rec_id": "20261207T231501Z-a1b2c3", "video_id": "v1",
        "video_path": str(example / "clip.mp4"),
        "recording_path": str(example / recording),
        "tolerance_ms": tolerance_ms, "pass_mark": pass_mark,
        "keep_mic": False, "clip_s": float(CLIP_S), "recording_state": "stopped",
    }))
    return job_dir


def _streams(path: Path) -> list[dict]:
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
         str(path)], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)["streams"]


# ── 1. a clip that is in the recording ──────────────────────────────────────

def test_the_worker_syncs_a_real_clip_and_reads_the_real_json(tmp_path, example):
    job_dir = _job(tmp_path, example)
    result = worker_job.run(job_dir)

    assert result["ok"] is True, result
    assert result["reason_code"] is None
    # The package's own measured offset, against the recipe's known answer.
    assert result["offset_s"] == pytest.approx(TRUTH_OFFSET_S, abs=0.015)
    # It cleared VLAD's provisional pass mark of 2 with room to spare.
    assert result["strength"] >= 2.0
    # The page's figure is the worst residual, rounded up to 5 ms.
    assert abs(result["worst_residual_ms"]) <= 15.0
    assert result["within_ms"] == outcome.within_ms(
        {"check": {"master": {"worst_residual_ms": result["worst_residual_ms"]}}})
    assert result["reason"].startswith(
        "The clean sound matches your phone's own sound to within")
    assert result["package_version"] is not None

    # THREE FILES, each what the plan says it is.
    files = {k: Path(v) for k, v in result["files"].items()}
    assert set(files) == {"master", "phone_mic", "share"}
    for path in files.values():
        assert path.exists() and path.stat().st_size > 0
    master = _streams(files["master"])
    assert [s["codec_type"] for s in master].count("video") == 1
    assert [s["codec_type"] for s in master].count("audio") == 1
    assert any(s["codec_type"] == "video" for s in _streams(files["share"]))
    assert all(s["codec_type"] == "audio" for s in _streams(files["phone_mic"]))

    # And the job's own account, for VLAD.
    log = (job_dir / worker_job.LOG_FILE).read_text()
    assert "peak_over_rival" in log and "produce call on the WHOLE recording" in log
    progress = json.loads((job_dir / worker_job.PROGRESS_FILE).read_text())
    assert progress["step"] == "finishing"


def test_a_stricter_pass_mark_of_his_own_refuses_and_leaves_no_file(
        tmp_path, example):
    job_dir = _job(tmp_path, example, pass_mark=1000.0)
    result = worker_job.run(job_dir)

    assert result["ok"] is False
    assert result["reason_code"] == "weak"
    assert result["files"] == {}
    assert not list(job_dir.glob("synced*")), "a refused file was left behind"


# ── 2. a clip that is not in the recording ──────────────────────────────────

def test_a_clip_that_is_not_in_the_recording_is_refused_with_no_number(
        tmp_path, example):
    job_dir = _job(tmp_path, example, recording="elsewhere.wav")
    result = worker_job.run(job_dir)

    assert result["ok"] is False
    # Either refusal is correct here; both mean "no placement".
    assert result["reason_code"] in ("weak", "ambiguous")
    assert result["package_reason_code"] in ("no_clear_match", "ambiguous_match")
    assert result["offset_s"] is None
    assert result["within_ms"] is None
    assert result["files"] == {}
    assert "Could not sync this clip" in result["reason"]


# ── 3. the 2026-12-01 failure: a finished file that is seconds out ──────────

def test_a_finished_file_a_second_out_is_measured_and_refused(tmp_path, example):
    """THE FAULT THAT CHANGED THE PLAN. On 2026-12-01 a clip was delivered
    with its clean audio 0.99 s late and every check of the day passed it;
    the light matcher even reported 9 ms of agreement. The package's check
    now searches the whole clip, so a file that is seconds out is
    MEASURED, and the recorder's own words for that are "it has not been
    kept"."""
    from vlad_capture_avsync import check_finished, mux

    bad = tmp_path / "wrong.mp4"
    mux(str(example / "clip.mp4"), str(example / "recording.flac"), str(bad),
        WRONG_OFFSET_S)
    assert bad.exists()

    check = check_finished(str(example / "clip.mp4"), str(bad))
    assert check.in_sync is False
    assert check.measured is True, "a file this wrong must be measured, not missed"
    off_by_ms = abs(check.as_dict()["worst_residual_ms"])
    assert 900.0 <= off_by_ms <= 1100.0, off_by_ms
    assert check.reason_code == "out_of_sync"

    # ... and that is what the page says about it.
    ours = outcome.recorder_reason(check.reason_code)
    assert ours == "verify_failed"
    assert "has not been kept" in outcome.sentence(ours)
    # The figure is never silently dropped: a 990 ms error is reported.
    package = {"check": {"master": check.as_dict()}}
    assert outcome.within_ms(package) >= 900.0


def test_the_same_fault_run_as_a_whole_job_delivers_nothing(tmp_path, example):
    """And end to end: when the package's own check fails, `produce`
    leaves NOTHING at an output name — so the page can never pick up a
    file that did not pass. Forced by a tolerance no real clip can meet."""
    job_dir = _job(tmp_path, example, tolerance_ms=0.0001)
    result = worker_job.run(job_dir)

    assert result["ok"] is False
    assert result["reason_code"] in ("verify_failed", "verify_refused")
    assert result["files"] == {}
    assert not list(job_dir.glob("synced*"))
