"""ONE JOB, IN THE CHILD PROCESS: read the two files, call VLAD's
`produce` ONCE on the whole uncut recording, and write down what it said.

THE JOB DIRECTORY IS THE WHOLE PROTOCOL. The live process writes
`job.json` and spawns this module; this module writes `progress.json`
while it works, `result.json` when it is done, and `log.txt` throughout.
No pipe, no socket, no shared state: a job survives the live process
restarting under it, and a reader that arrives late still learns
everything (`spectra/services/recorder_runner.py` is the other half).

    job.json      written by the live process (inputs, out, thresholds)
    progress.json {step, label, updated_wall_s} — replaced, never appended
    result.json   the outcome, in `outcome.RESULT_VERSION`'s shape
    log.txt       every step, plus the package's ENTIRE JSON, for VLAD

ONE `produce` CALL, ON THE WHOLE RECORDING. Not the three-command chain:
`produce` moves its files to their names only after both the master and
the share copy have been MEASURED against the phone's own sound, so a
file that failed its check never exists where the page could pick it up
(interface 0.2.0, "produce or the three-command chain?"). The recording
is passed UNCUT — a rival placement outside a cut would go unseen, which
is exactly how a clip can be confidently placed in the wrong place
(VLAD's answer 4).

WHAT IS DELIBERATELY NOT ASKED FOR:

  * `--lights` / the light cross-check. Light matching placed an approved
    clip 0.99 s wrong and cannot place a clip at all (the plan's §4).
  * `--tap-early`. A measured offset ALREADY contains the 150 ms the
    recorded source runs ahead of the rooms; adding it again would move
    every finished video by 150 ms (interface 0.2.0, "The 150 ms
    correction").
  * `--force`. Every job has its own fresh directory, so an output that
    already exists means this job has already run — and that is worth a
    stated refusal rather than a silent overwrite.

HIS OWN PASS MARK IS A SECOND, STRICTER GATE. The package's mark of 2 is
fixed in the package; `mic_pass_mark` in his recorder settings can only
be STRICTER (interface 0.2.0, "How it decides"). When a produced clip
clears the package's mark but not his, this module DELETES the files the
package wrote and refuses — a file that did not meet the mark he set must
not be downloadable.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import traceback
from pathlib import Path
from typing import Any, Optional

from spectra.recorder_worker import outcome

#: The steps a job reports, from the one place both sides read them.
STEPS = outcome.JOB_STEPS

JOB_FILE = "job.json"
PROGRESS_FILE = "progress.json"
RESULT_FILE = "result.json"
LOG_FILE = "log.txt"

#: The master's name inside the job directory. The package writes
#: `<stem>_phonemic.m4a` and `<stem>_share.mp4` beside it.
MASTER_NAME = "synced.mp4"

#: THE ONLY BINARY THIS MODULE RUNS, enforced rather than described, the
#: same way the capture's own allowlist is
#: (`video_recorder.ALLOWED_EXTERNAL_COMMANDS`). The package runs ffmpeg
#: and ffprobe for itself; the worker's own single spawn is one duration
#: probe, and nothing else may ever be added here without this line
#: changing with it.
ALLOWED_EXTERNAL_COMMANDS = frozenset({"ffprobe"})


class JobError(Exception):
    """A reason code and a technical detail, raised where the job cannot
    go on. The code is one of `outcome.REASONS`."""

    def __init__(self, reason_code: str, detail: str):
        super().__init__(detail)
        self.reason_code = reason_code
        self.detail = detail


# ── the job directory ───────────────────────────────────────────────────────

def _write_json(path: Path, data: Any) -> None:
    """Replace, never half-write: a reader in the live process polls these
    files and must never see a truncated one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        # `default=str` is a NET, not a feature: everything written here is
        # built from plain numbers and strings, but a future package
        # version handing back a numpy scalar must not turn a job that
        # SUCCEEDED into "the worker stopped without saying why" because
        # its result would not serialise.
        json.dump(data, fh, indent=2, default=str)
    os.replace(tmp, path)


def write_progress(job_dir, step: str, *, now_wall_s: Optional[float] = None,
                   note: Optional[str] = None) -> dict:
    progress = {
        "step": step,
        "label": outcome.step_label(step),
        "steps": [{"key": k, "label": label} for k, label in STEPS],
        "note": note,
        "updated_wall_s": time.time() if now_wall_s is None else now_wall_s,
    }
    _write_json(Path(job_dir) / PROGRESS_FILE, progress)
    return progress


def log(job_dir, line: str) -> None:
    """Append one line of the job's own account. The package's ENTIRE JSON
    goes in here too (the plan's §6: every failure lands in the job's log
    with the full package output for VLAD)."""
    path = Path(job_dir) / LOG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{stamp} {line}\n")


def read_job(job_dir) -> dict:
    path = Path(job_dir) / JOB_FILE
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise JobError("input_missing", f"{path} is not there") from exc
    except (OSError, ValueError) as exc:
        raise JobError("bad_arguments", f"{path} could not be read: {exc}") from exc
    if not isinstance(data, dict):
        raise JobError("bad_arguments", f"{path} is not a job description")
    return data


# ── the package ─────────────────────────────────────────────────────────────

def load_package():
    """Import VLAD's package, or say plainly that it is not installed.
    THE ONLY import site, and it is inside this child — the live process
    never carries `vlad_capture_avsync` in `sys.modules`."""
    try:
        import vlad_capture_avsync as pkg
    except ImportError as exc:
        raise JobError("package_missing",
                       f"vlad_capture_avsync could not be imported: {exc}") from exc
    return pkg


def package_version() -> Optional[str]:
    try:
        from importlib.metadata import version

        return version("vlad-capture-avsync")
    except Exception:                                      # noqa: BLE001
        return None


# ── probing ─────────────────────────────────────────────────────────────────

def probe_duration_s(path, *, run=None) -> Optional[float]:
    """The clip's own length, for the short-clip note. A probe that cannot
    answer is NOT a failure: the job goes on without the note rather than
    refusing a clip over a missing number."""
    runner = run or subprocess.run
    argv = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path)]
    if argv[0] not in ALLOWED_EXTERNAL_COMMANDS:           # pragma: no cover
        raise JobError("bad_arguments",
                       f"the worker may not run {argv[0]!r}")
    try:
        done = runner(argv, capture_output=True, text=True, timeout=60)
    except Exception:                                      # noqa: BLE001
        return None
    if getattr(done, "returncode", 1) != 0:
        return None
    try:
        return round(float((done.stdout or "").strip()), 3)
    except (TypeError, ValueError):
        return None


# ── the job ─────────────────────────────────────────────────────────────────

def _number(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _unlink(path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def run(job_dir, *, produce=None, now_wall_s=None) -> dict:
    """Run one job in this process and return its result dict. Never
    raises for a bad clip, a missing package or a broken tool: every one
    of those is a result with a `reason_code` and a sentence."""
    job_dir = Path(job_dir)
    started = time.time() if now_wall_s is None else now_wall_s
    result: dict
    try:
        result = _run(job_dir, produce, started)
    except JobError as exc:
        log(job_dir, f"refused: {exc.reason_code}: {exc.detail}")
        result = _failure(exc.reason_code, exc.detail, started)
    except Exception as exc:                               # noqa: BLE001
        log(job_dir, "crashed:\n" + traceback.format_exc())
        result = _failure("package_crashed", f"{type(exc).__name__}: {exc}",
                          started)
    _write_json(job_dir / RESULT_FILE, result)
    return result


def _failure(reason_code: str, detail: str, started: float) -> dict:
    return {
        "ok": False,
        "result_version": outcome.RESULT_VERSION,
        "reason_code": reason_code,
        "reason": outcome.sentence(reason_code),
        "detail": detail,
        "step": "producing",
        "package_version": package_version(),
        "files": {},
        "finished_wall_s": time.time(),
        "elapsed_s": round(time.time() - started, 1),
    }


def _run(job_dir: Path, produce, started: float) -> dict:
    job = read_job(job_dir)
    video = job.get("video_path")
    recording = job.get("recording_path")
    if not video or not recording:
        raise JobError("bad_arguments",
                       "the job names no video or no recording")
    for path in (video, recording):
        if not Path(path).is_file():
            raise JobError("input_missing", f"{path} is not there")

    write_progress(job_dir, "reading")
    log(job_dir, f"job {job.get('rec_id')}/{job.get('video_id')}: "
                 f"video={Path(video).name} recording={Path(recording).name}")
    clip_s = probe_duration_s(video)
    # Explicit, not `or`: a tolerance of 0 is a real (if pointless) ask
    # and must not be silently read as the default 15 ms.
    tolerance_ms = _number(job.get("tolerance_ms"), 15.0)
    pass_mark = _number(job.get("pass_mark"), 0.0)
    keep_mic = bool(job.get("keep_mic"))

    if produce is None:
        produce = load_package().produce
    version = package_version()
    log(job_dir, f"vlad-capture-avsync {version or 'unknown version'}: one "
                 f"produce call on the WHOLE recording, tolerance "
                 f"{tolerance_ms:g} ms, no lights, no tap-early")

    write_progress(job_dir, "producing")
    master = job_dir / MASTER_NAME
    # ONE call. The recording goes in uncut; no hint is passed, because a
    # hint only saves time on clips of 40 s or more and cannot choose
    # between two playings of one song — and the whole-recording search is
    # what makes a rival placement visible at all.
    produced = produce(str(video), str(recording), str(master),
                       keep_mic=keep_mic, tolerance_s=tolerance_ms / 1000.0)
    package = produced.as_dict() if hasattr(produced, "as_dict") else dict(produced)
    log(job_dir, "package result:\n"
                 + json.dumps(package, indent=2, default=str))

    write_progress(job_dir, "finishing")
    numbers = outcome.numbers(package)
    files = {k: v for k, v in (package.get("files") or {}).items() if v}
    detail = package.get("message") or ""

    if not package.get("ok"):
        code = outcome.recorder_reason(package.get("reason_code")) or "package_crashed"
        for path in files.values():                # `produce` keeps none, but
            _unlink(path)                          # a future version might
        return {
            "ok": False,
            "result_version": outcome.RESULT_VERSION,
            "reason_code": code,
            "reason": outcome.sentence(code),
            "detail": detail,
            "step": "producing",
            "package_version": version,
            "clip_s": clip_s,
            "tolerance_ms": tolerance_ms,
            "pass_mark": pass_mark,
            "files": {},
            "finished_wall_s": time.time(),
            "elapsed_s": round(time.time() - started, 1),
            **numbers,
        }

    # HIS OWN MARK, applied on top of the package's fixed one.
    strength = numbers.get("strength")
    if pass_mark and isinstance(strength, (int, float)) and strength < pass_mark:
        log(job_dir, f"refused by the recorder's own pass mark: "
                     f"{strength:.2f} < {pass_mark:g}; deleting "
                     f"{len(files)} file(s) the package wrote")
        for path in files.values():
            _unlink(path)
        return {
            "ok": False,
            "result_version": outcome.RESULT_VERSION,
            "reason_code": "weak",
            "reason": outcome.sentence("weak"),
            "detail": (f"the match was {strength:.2f}x its nearest rival, "
                       f"under this recorder's own pass mark of {pass_mark:g}"),
            "step": "producing",
            "package_version": version,
            "clip_s": clip_s,
            "tolerance_ms": tolerance_ms,
            "pass_mark": pass_mark,
            "files": {},
            "finished_wall_s": time.time(),
            "elapsed_s": round(time.time() - started, 1),
            **numbers,
        }

    # `reason` is ALWAYS the sentence written for a person, success or
    # failure, so one field is what the page shows and `detail` stays the
    # technical account for the log and for VLAD.
    return {
        "ok": True,
        "result_version": outcome.RESULT_VERSION,
        "reason_code": None,
        "reason": (outcome.confidence_sentence(numbers)
                   or "The video was synced and checked."),
        "detail": detail,
        "step": "finishing",
        "package_version": version,
        "clip_s": clip_s,
        "tolerance_ms": tolerance_ms,
        "pass_mark": pass_mark,
        "short_clip_note": outcome.short_clip_note(clip_s),
        "drift_note": outcome.drift_note(numbers.get("drift_ppm")),
        "files": files,
        "finished_wall_s": time.time(),
        "elapsed_s": round(time.time() - started, 1),
        **numbers,
    }
