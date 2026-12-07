"""THE LIVE PROCESS'S HALF OF A JOB (wave 3, row W3.1 of
`data/spectra-video-recorder-plan/report.md`): prepare the job directory,
spawn the worker, wait with a timeout, and read back what it wrote.

THIS MODULE NEVER DOES THE WORK AND NEVER IMPORTS THE PACKAGE. It writes
`job.json`, spawns `python -m spectra.recorder_worker <job-dir>`, and
reads `result.json`. The alignment, the mux and the check happen in that
child, which is the whole point: the live process is the room's render
loop and engine, and an in-process whole-recording FFT plus two ffmpeg
passes would stall the room (`docs/SPECTRA_PROCESS_SPLIT.md`). It is also
how `vlad_capture_avsync` stays out of `sys.modules` here whether it is
installed or not.

THE CHILD IS HELD TO ONE EXACT COMMAND LINE. `worker_argv()` is the only
builder and `_assert_worker_argv()` checks it AT the spawn site: this
interpreter, `-m spectra.recorder_worker`, one job directory, nothing
else. Same shape as the capture's own runtime allowlist
(`video_recorder.ALLOWED_EXTERNAL_COMMANDS`) and for the same reason —
a limit that is only written in prose is one edit away from being gone.

IT IS NICED, THREAD-CAPPED, AND CANNOT OUTLIVE US BY MUCH. `nice 10` and
`OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=2` keep the render loop's cores
free (ffmpeg takes every core it is given). The child gets its own
session so a timeout can stop IT AND ITS OWN ffmpeg children by that
session's id — never a pattern match on an argv (`AGENTS.md`) — and
`PR_SET_PDEATHSIG` asks the kernel to end it if this process dies, so a
restart cannot leave an hour of ffmpeg running on his machine.

THE TIMEOUT IS DERIVED FROM VLAD'S OWN MEASUREMENTS, not guessed:
`produce` took 269 s for a 31 s clip and 181 s for a 22 s one on ONE
core, and writing the files dominates (the share copy of HDR video).
`timeout_s()` allows `TIMEOUT_BASE_S + TIMEOUT_PER_CLIP_S x clip
seconds`, which is roughly six times the measured cost, floored and
capped. A job that hits it is stopped and SAID so — "this took too long"
with the step it was on — never left as a card that will not move.

A RESTART MID-JOB IS NOT A LOST JOB. `recover_jobs()` runs at startup:
a video still in a running state gets adopted from its own `result.json`
if the child finished while we were down, and otherwise lands as
`interrupted` with the sentence that says the uploaded file is kept and
it can be run again.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from spectra import config as scfg
from spectra.recorder_worker import job as worker_job
from spectra.recorder_worker import outcome

logger = logging.getLogger(__name__)

#: The module the child runs. Named once, so the guard and the spawn can
#: never drift apart.
WORKER_MODULE = "spectra.recorder_worker"

#: `nice` value for the child: the room's render loop always wins.
WORKER_NICE = 10

#: Thread caps for the child's numpy/scipy and ffmpeg. Without these a
#: single job takes every core on the host the room is being rendered on.
THREAD_CAPS = {
    "OMP_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": "2",
    "MKL_NUM_THREADS": "2",
    "NUMEXPR_NUM_THREADS": "2",
}

#: The timeout, from VLAD's measured costs (see the module docstring).
TIMEOUT_BASE_S = 900.0
TIMEOUT_PER_CLIP_S = 25.0
TIMEOUT_MAX_S = 5400.0
#: What to assume a clip is worth when its length is not known. The
#: upload gate probes every file it accepts, so this is the rare
#: container `ffprobe` read without a duration — and it is read
#: GENEROUSLY, because a clip cut off by our own timeout costs him the
#: whole job, where an over-long limit costs only a late answer on a
#: job that was going to fail anyway.
TIMEOUT_UNKNOWN_CLIP_S = 60.0

#: How long a stopped child is given to die before it is killed outright.
STOP_GRACE_S = 10.0

PR_SET_PDEATHSIG = 1

#: The states a video entry is in while its job is running — what
#: `recover_jobs()` looks for after a restart.
RUNNING_STATES = ("queued", "reading", "producing", "finishing",
                  "aligning", "muxing", "verifying")


def timeout_s(clip_s: Optional[float]) -> float:
    """How long one job may take, for a clip of this length."""
    known = isinstance(clip_s, (int, float)) and not isinstance(clip_s, bool)
    length = (float(clip_s) if known and clip_s > 0
              else TIMEOUT_UNKNOWN_CLIP_S)
    return min(TIMEOUT_MAX_S, TIMEOUT_BASE_S + TIMEOUT_PER_CLIP_S * length)


def worker_argv(job_dir) -> list[str]:
    """THE one command line for a worker, in one place."""
    return [sys.executable, "-m", WORKER_MODULE, str(job_dir)]


def _assert_worker_argv(argv: list[str]) -> None:
    """Checked at the spawn site, not merely documented: this process
    spawns its own interpreter running its own worker module on one job
    directory, and nothing else ever."""
    if (len(argv) != 4 or argv[0] != sys.executable or argv[1] != "-m"
            or argv[2] != WORKER_MODULE):
        raise ValueError(
            f"refused to spawn {argv!r}: a recorder job is only ever "
            f"`{Path(sys.executable).name} -m {WORKER_MODULE} <job-dir>`")


def worker_env(base: Optional[dict] = None) -> dict:
    """The child's environment: ours, verbatim, plus the thread caps and
    the repository on `PYTHONPATH` so `-m` finds the worker whatever the
    live process's working directory happens to be."""
    env = dict(os.environ if base is None else base)
    env.update(THREAD_CAPS)
    root = str(scfg.REPO_ROOT)
    existing = env.get("PYTHONPATH") or ""
    if root not in existing.split(os.pathsep):
        env["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else root
    return env


def _load_libc():
    """Resolved HERE, at import, and deliberately not inside the child.
    `_child_setup()` runs after `fork()` in a process that is also running
    the room's render loop in other threads, and loading a shared library
    there would take the dynamic loader's lock a dead thread may hold.
    Everything the child does between fork and exec must already be
    resident."""
    try:
        import ctypes

        return ctypes.CDLL("libc.so.6", use_errno=True)
    except Exception:                                      # noqa: BLE001
        return None


_LIBC = _load_libc()


def _child_setup() -> None:                                # pragma: no cover
    """In the child, between fork and exec: be polite, and ask the kernel
    to end us if the live process dies. Nothing here imports, allocates
    through Python, or takes a lock — see `_load_libc()`."""
    try:
        os.nice(WORKER_NICE)
    except Exception:                                      # noqa: BLE001
        pass
    if _LIBC is not None:
        try:
            _LIBC.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
        except Exception:                                  # noqa: BLE001
            pass


# ── the job directory ───────────────────────────────────────────────────────

def _store():
    from spectra.services import recordings_store

    return recordings_store


def job_description(rec_id: str, video_id: str, manifest: dict, video: dict,
                    *, settings=None, store=None) -> dict:
    """`job.json`: everything the child needs, and nothing it must look
    up in a live service. Paths are absolute, because the child's working
    directory is not a contract."""
    store = store or _store()
    settings = settings or store.load_settings()
    rec_dir = store.dir_for(rec_id)
    probe = video.get("probe") or {}
    return {
        "job_version": outcome.RESULT_VERSION,
        "rec_id": rec_id,
        "video_id": video_id,
        "video_path": str(rec_dir / str(video.get("file") or "")),
        "recording_path": str(store.audio_path(rec_id)),
        "tolerance_ms": float(settings.verify_tolerance_ms),
        "pass_mark": float(settings.mic_pass_mark),
        "keep_mic": False,
        "clip_s": probe.get("duration_s"),
        "recording_state": manifest.get("state"),
    }


def prepare(rec_id: str, video_id: str, manifest: dict, video: dict,
            *, settings=None, store=None) -> tuple[Path, dict]:
    """Make the job directory and write `job.json` into it. A job that has
    already run keeps its directory: its `log.txt` is the account of every
    attempt, and the outputs of a previous attempt are removed so the
    package is never asked to overwrite one."""
    store = store or _store()
    job_dir = store.job_dir(rec_id, video_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    for name in (worker_job.RESULT_FILE, worker_job.PROGRESS_FILE):
        try:
            os.unlink(job_dir / name)
        except OSError:
            pass
    for existing in job_dir.glob("synced*"):
        try:
            os.unlink(existing)
        except OSError:
            pass
    description = job_description(rec_id, video_id, manifest, video,
                                  settings=settings, store=store)
    with open(job_dir / worker_job.JOB_FILE, "w", encoding="utf-8") as fh:
        json.dump(description, fh, indent=2)
    worker_job.write_progress(job_dir, "queued")
    return job_dir, description


def read_result(job_dir) -> Optional[dict]:
    try:
        with open(Path(job_dir) / worker_job.RESULT_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_progress(rec_id: str, video_id: str, *, store=None) -> Optional[dict]:
    """What the page shows while a job runs. `None` when there is no job
    directory yet — a video that has not been run."""
    store = store or _store()
    try:
        path = store.job_dir(rec_id, video_id) / worker_job.PROGRESS_FILE
    except ValueError:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


#: The package's own names for what it wrote -> the download kinds the
#: API serves (`recorder_jobs.OUTPUT_KINDS`). `raw` is not here: that is
#: the file HE uploaded, recorded at the upload and kept until the
#: recording is pruned.
OUTPUT_NAMES = {"master": "synced", "share": "share", "phone_mic": "phonemic"}


def outputs_for(rec_id: str, files: Any, *, store=None) -> dict:
    """Turn the absolute paths the child wrote into names relative to the
    recording's own directory — which is what the API resolves and
    what `prune()` deletes. A path that landed OUTSIDE that directory is
    dropped rather than recorded: the API would refuse to serve it anyway,
    and a manifest should not carry a name nothing will honour."""
    store = store or _store()
    base = store.dir_for(rec_id).resolve()
    out: dict[str, str] = {}
    for key, path in (files or {}).items():
        kind = OUTPUT_NAMES.get(key)
        if not kind or not path:
            continue
        try:
            resolved = Path(path).resolve()
            relative = resolved.relative_to(base)
        except (OSError, ValueError):
            logger.warning("recorder: the worker wrote %s outside %s; not "
                           "recording it", path, base)
            continue
        out[kind] = str(relative)
    return out


# ── running one ─────────────────────────────────────────────────────────────

async def _stop(proc, *, killpg=None) -> None:
    """Stop the child AND the ffmpeg it spawned, by its own session id —
    it was given one of its own precisely so this is possible without a
    pattern match on anybody's argv (`AGENTS.md`).

    `killpg` is injectable for ONE reason, and it is a safety reason, not
    a convenience: a test's fake child carries a made-up pid, and
    `os.killpg` on a made-up pid would signal whatever real process group
    happens to hold that number on this machine. A test passes its own
    recorder; nothing in production does."""
    kill_group = os.killpg if killpg is None else killpg
    pid = getattr(proc, "pid", None)
    for sig, grace in ((signal.SIGTERM, STOP_GRACE_S), (signal.SIGKILL, 5.0)):
        try:
            if pid is None:
                raise ProcessLookupError(pid)
            kill_group(pid, sig)
        except (ProcessLookupError, PermissionError, TypeError, OSError):
            try:
                proc.kill()
            except Exception:                              # noqa: BLE001
                pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=grace)
            return
        except Exception:                                  # noqa: BLE001
            continue


async def run_worker_job(rec_id: str, video_id: str, manifest: dict, *,
                         spawn=None, store=None, settings=None,
                         killpg=None) -> dict:
    """THE RUNNER `recorder_jobs.RUNNER` points at. Returns the job's
    result dict — never raises for a bad clip, a missing package, a dead
    tool or a timeout."""
    from spectra.services import recorder_jobs

    store = store or _store()
    video = store.find_video(manifest, video_id) or {}
    settings = settings or store.load_settings()

    if manifest.get("state") == "recording":
        return recorder_jobs.failure_result(
            "recording_running", step="reading",
            detail="the recording this clip belongs to is still running")
    recording_path = store.audio_path(rec_id)
    if not recording_path.exists():
        return recorder_jobs.failure_result(
            "recording_gone", step="reading",
            detail=f"{recording_path} is not on disk")

    job_dir, description = prepare(rec_id, video_id, manifest, video,
                                   settings=settings, store=store)
    argv = worker_argv(job_dir)
    _assert_worker_argv(argv)
    limit = timeout_s(description.get("clip_s"))
    spawn = spawn or asyncio.create_subprocess_exec

    try:
        proc = await spawn(
            *argv, cwd=str(scfg.REPO_ROOT), env=worker_env(),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True, preexec_fn=_child_setup)
    except FileNotFoundError as exc:
        return recorder_jobs.failure_result(
            "worker_unavailable", step="reading",
            detail=f"{argv[0]} could not be run: {exc}")
    except Exception as exc:                               # noqa: BLE001
        logger.exception("recorder: could not spawn the worker")
        return recorder_jobs.failure_result(
            "worker_unavailable", step="reading", detail=str(exc)[:200])

    logger.info("recorder: job %s/%s running as pid %s (timeout %.0f s)",
                rec_id, video_id, getattr(proc, "pid", "?"), limit)
    timed_out = False
    stderr = b""
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=limit)
    except asyncio.TimeoutError:
        timed_out = True
        await _stop(proc, killpg=killpg)
    except asyncio.CancelledError:
        await _stop(proc, killpg=killpg)
        raise

    result = read_result(job_dir)
    if timed_out:
        step = (read_progress(rec_id, video_id, store=store) or {}).get("step")
        return recorder_jobs.failure_result(
            "timed_out", step=step,
            detail=(f"the job was stopped after {limit / 60:.0f} minutes at "
                    f"the {step or 'producing'} step"))
    if result is None:
        tail = (stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return recorder_jobs.failure_result(
            "worker_crashed",
            detail=(f"the worker exited {getattr(proc, 'returncode', '?')} "
                    f"with no result: {tail[-1][:160] if tail else 'no output'}"))
    result["outputs"] = outputs_for(rec_id, result.get("files"), store=store)
    return result


# ── after a restart ─────────────────────────────────────────────────────────

def recover_jobs(*, store=None) -> list[str]:
    """Land every job that was running when this process died. A child
    that finished while we were down is ADOPTED from its own
    `result.json`; anything else becomes `interrupted` with the sentence
    that says the uploaded file is kept. Returns what it touched."""
    from spectra.services import recorder_jobs

    store = store or _store()
    touched: list[str] = []
    for manifest in store.list_manifests():
        # ONE RECORDING'S BAD MANIFEST MUST NOT STOP SPECTRA FROM
        # STARTING. This runs in the app's lifespan, before the room is
        # driven; a stored file this reads is only ever written by this
        # feature, but it is still a file on disk, and the engine coming
        # up matters more than landing one job's state.
        try:
            rec_id = manifest.get("id")
            if not store.valid_id(rec_id):
                continue
            changed = False
            for video in manifest.get("videos") or []:
                if not isinstance(video, dict):
                    continue
                if video.get("state") not in RUNNING_STATES:
                    continue
                video_id = video.get("id")
                result = None
                if store.valid_video_id(video_id):
                    result = read_result(store.job_dir(rec_id, video_id))
                    if result is not None:
                        result["outputs"] = outputs_for(
                            rec_id, result.get("files"), store=store)
                if result is None:
                    result = recorder_jobs.failure_result(
                        "interrupted",
                        detail="SPECTRA restarted while this job was running")
                recorder_jobs.land_result(manifest, video, result)
                changed = True
                touched.append(f"{rec_id}/{video_id}")
            if changed:
                store.write_manifest(rec_id, manifest)
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not land the jobs of %s",
                             manifest.get("id"))
    if touched:
        logger.info("recorder: landed %d job(s) left running by a restart: %s",
                    len(touched), ", ".join(touched))
    return touched
