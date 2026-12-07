"""THE SYNCED VIDEO RECORDER'S JOBS (wave 1, row W1.3 of
`data/spectra-video-recorder-plan/report.md`) — the job's shape, the
plain-words failure table, and the ONE seam wave 3 fills in.

WHAT A JOB IS. He uploads the video he filmed on his phone; the job gives
it the house's own clean stereo sound, lined up to the picture, and checks
its own work before offering anything for download. The plan's §5.3 sketched
four steps, but wave 3 found the package reports no progress inside its one
`produce` call (its own gap 7), so there are three, each a line on the page:

    reading     read both files and their own facts
    producing   match the phone's own sound against the house recording,
                write the synced video, and check it
    finishing   put the finished video where he can download it

THE ARITHMETIC IS NOT SPECTRA'S AND NEVER WILL BE. Matching and muxing
belong to VLAD's `vlad-capture-avsync` package, run in a SEPARATE worker
process (`spectra/recorder_worker/`, wave 3) — never in this one, which is
the room's render loop and engine (`docs/SPECTRA_PROCESS_SPLIT.md`: the
9.7 s freeze lesson). Spectra will not copy the matching code into its own
tree either: one owner of the arithmetic.

WAVE 3 FILLS THE SEAM. `RUNNER` is `recorder_runner.run_worker_job`: it
writes a job directory, spawns `python -m spectra.recorder_worker`, and
reads back what the child wrote. Nothing in THIS process ever imports
`vlad_capture_avsync` either way — installed or missing, the package
lives in the child alone, and a missing one is still the stated
`package_missing` refusal rather than a crash
(`tests/test_recorder_worker.py` asserts both on `sys.modules` itself).

A JOB RUNS IN THE BACKGROUND, because a real one takes minutes: VLAD
measured 269 s for a 31 s clip on one core, and writing the share copy
dominates. `start_job()` dispatches and returns at once with the video in
its `queued` state, so an upload's own response never waits on an
alignment; `video_view()` then carries the child's live `progress` for
the page to poll. `run_job()` awaits the whole thing, and is what a
re-run, a test and `start_job()` itself all use.

HOW THE PACKAGE ARRIVES (VLAD, 2026-12-07): as a WHEEL copied to serenity
and pinned BY HASH — not a git dependency. `vlad-capture` is private and
THIS REPOSITORY IS PUBLIC, so no wheel, no URL and no credential for one
may ever be committed here. `requirements-recorder.txt` names the wheel
by hash at a path outside the repository, and
`scripts/check_recorder_deps.py` reports cleanly when it is absent.

THE FAILURE TABLE IS THE PRODUCT (§6). Every way this can fail has one
sentence written for a person, not a stack trace: what happened, and what
he could do differently. `REASONS` is that table; `sentence()` is the one
lookup; a code nobody wrote a sentence for still gets a sentence rather
than a blank card.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Optional

from spectra.recorder_worker import outcome
from spectra.services import recorder_runner

logger = logging.getLogger(__name__)

#: The job's steps, in order, with the words the page shows — defined in
#: `spectra/recorder_worker/outcome.py`, the one module BOTH the live
#: process and the worker child import. There are three and not the plan's
#: four, because the package matches, writes and checks inside ONE call
#: and reports no progress inside it (its own gap 7): a fourth label would
#: be a step the page could watch stand still.
JOB_STEPS = outcome.JOB_STEPS

#: The states a video entry walks. `failed` and `done` are terminal; in
#: practice the manifest's own `state` goes straight from `uploaded` to
#: `queued` and stays there for the job's entire run — `reading`,
#: `producing` and `finishing` are listed here but are never written back
#: to the manifest, because they are the worker child's own steps,
#: reported live through `progress` (`video_view()`) instead.
VIDEO_STATES = ("uploaded", "queued", "reading", "producing", "finishing",
                "done", "failed")

#: What a finished job can offer for download. `raw` is the file he
#: uploaded, kept until the recording is pruned (§3.4), so a re-mux or a
#: later cross-check always has its input.
OUTPUT_KINDS = ("synced", "share", "phonemic", "raw")

# THE FAILURE TABLE AND THE WORDS live in
# `spectra/recorder_worker/outcome.py` and are re-exported here, which is
# where the API and the page read them. They moved there because the
# worker child writes the sentence into its own `result.json` and must not
# import this process's service graph to do it; the table itself is
# unchanged and this is still the one copy of every sentence.
REASONS = outcome.REASONS
sentence = outcome.sentence
confidence_sentence = outcome.confidence_sentence
strength_sentence = outcome.strength_sentence
failure_result = outcome.failure_result


#: THE RUNNER. An async callable taking the recording id, the video id and
#: the manifest, and returning a result dict; it spawns the worker child
#: and reads back what the child wrote
#: (`spectra/services/recorder_runner.py`). Set to `None` by a test that
#: wants the "there is no worker at all" refusal; that path is kept
#: because it is the honest answer when a future deployment has the code
#: but not the means to run it.
DEFAULT_RUNNER: Callable[..., Any] = recorder_runner.run_worker_job
RUNNER: Optional[Callable[..., Any]] = DEFAULT_RUNNER

#: One job per video at a time, by `(rec_id, video_id)`. A second press of
#: Run while one is in flight joins the one already running rather than
#: starting a second worker on the same files.
_TASKS: "dict[tuple[str, str], asyncio.Task]" = {}


def is_running(rec_id: str, video_id: str) -> bool:
    task = _TASKS.get((rec_id, video_id))
    return task is not None and not task.done()


async def cancel_job(rec_id: str, video_id: str) -> None:
    """Cancel a running job and wait until it has actually stopped — not
    merely asked to. `run_worker_job()`'s own `CancelledError` handler
    stops the worker child by its session id before this task's
    cancellation completes, so a caller about to delete this video's
    files never races something still writing into them."""
    task = _TASKS.get((rec_id, video_id))
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:                                      # noqa: BLE001
        pass


def land_result(manifest: dict, video: dict, result: dict) -> dict:
    """Write one job's outcome onto its video entry. `outputs` is MERGED,
    never replaced: `raw` was put there by the upload and must survive a
    job that produced nothing, because the raw file is what a re-run and
    any later cross-check need."""
    video["state"] = "done" if result.get("ok") else "failed"
    video["result"] = result
    video["job_finished_wall_s"] = result.get("finished_wall_s") or time.time()
    outputs = result.get("outputs")
    if not result.get("ok"):
        # A FAILED JOB LEAVES NO DOWNLOAD BUT THE RAW UPLOAD. A re-run
        # removed the previous attempt's files before it started
        # (`recorder_runner.prepare`), so a `synced` name kept from then
        # would answer "that file is not on disk any more" where the page
        # should be showing him WHY this attempt failed.
        video["outputs"] = {k: v for k, v in (video.get("outputs") or {}).items()
                            if k == "raw"}
    elif isinstance(outputs, dict):
        merged = dict(video.get("outputs") or {})
        merged.update({k: v for k, v in outputs.items() if v})
        video["outputs"] = merged
    return video


def _prune_after_job(store) -> None:
    """The plan's §3.4: prune after every job as well as at every Start.
    A refusal to prune is NOT this job's failure — it is logged, and the
    disk line on the page is what says so."""
    try:
        report = store.prune()
    except Exception:                                      # noqa: BLE001
        logger.exception("recorder: pruning after a job failed")
        return
    if report.deleted or report.over_budget:
        logger.info("recorder: pruned %d recording(s) after a job; "
                    "over_budget=%s", len(report.deleted), report.over_budget)


async def run_job(rec_id: str, video_id: str, *,
                  store=None, runner: Any = "default") -> dict:
    """Run (or re-run) one video's job to completion and record its
    outcome on the manifest. This is the whole job: it returns when the
    worker child has finished, which for a real clip is minutes. An
    endpoint that must answer at once calls `start_job()` instead."""
    if store is None:
        from spectra.services import recordings_store as store

    manifest = store.read_manifest(rec_id)
    if manifest is None:
        raise KeyError(rec_id)
    video = store.find_video(manifest, video_id)
    if video is None:
        raise KeyError(video_id)

    active = RUNNER if runner == "default" else runner
    if active is None:
        result = failure_result("package_missing",
                               detail="this deployment has no recorder worker "
                                      "to run the job with")
        land_result(manifest, video, result)
        store.write_manifest(rec_id, manifest)
        logger.info("recorder: job %s/%s refused — %s", rec_id, video_id,
                    result["reason_code"])
        return video

    video["state"] = "queued"
    video["result"] = None
    video["job_finished_wall_s"] = None
    store.write_manifest(rec_id, manifest)
    try:
        result = await active(rec_id, video_id, manifest)
    except asyncio.CancelledError:
        manifest = store.read_manifest(rec_id) or manifest
        video = store.find_video(manifest, video_id) or video
        land_result(manifest, video, failure_result(
            "interrupted", detail="the job was cancelled while it was running"))
        store.write_manifest(rec_id, manifest)
        raise
    except Exception as exc:                               # noqa: BLE001
        logger.exception("recorder: job %s/%s crashed", rec_id, video_id)
        result = failure_result("worker_crashed", detail=str(exc)[:200])
    if not isinstance(result, dict):
        result = failure_result(
            "worker_crashed",
            detail=f"the runner returned {type(result).__name__}, not a result")

    # Re-read: the worker's own run took minutes, and the manifest may
    # have grown another video in the meantime.
    manifest = store.read_manifest(rec_id) or manifest
    video = store.find_video(manifest, video_id) or video
    land_result(manifest, video, result)
    store.write_manifest(rec_id, manifest)
    logger.info("recorder: job %s/%s %s", rec_id, video_id,
                "done" if result.get("ok") else
                f"failed — {result.get('reason_code')}")
    _prune_after_job(store)
    return video


async def start_job(rec_id: str, video_id: str, *,
                    store=None, runner: Any = "default") -> dict:
    """DISPATCH a job and come straight back, so an upload's response
    never waits on an alignment. The video is left in its `queued` state
    and the page polls `progress`; a second call while the same job is in
    flight starts nothing."""
    if store is None:
        from spectra.services import recordings_store as store

    manifest = store.read_manifest(rec_id)
    if manifest is None:
        raise KeyError(rec_id)
    video = store.find_video(manifest, video_id)
    if video is None:
        raise KeyError(video_id)

    if is_running(rec_id, video_id):
        return video

    video["state"] = "queued"
    video["result"] = None
    video["job_finished_wall_s"] = None
    store.write_manifest(rec_id, manifest)

    key = (rec_id, video_id)
    task = asyncio.ensure_future(
        run_job(rec_id, video_id, store=store, runner=runner))
    _TASKS[key] = task

    def _finished(done: "asyncio.Future") -> None:
        _TASKS.pop(key, None)
        if done.cancelled():
            return
        error = done.exception()
        if error is not None:                              # pragma: no cover
            logger.error("recorder: job %s/%s ended in %r", rec_id, video_id,
                         error)

    task.add_done_callback(_finished)
    return video


def video_view(manifest: dict, video: dict) -> dict:
    """What the API hands the page for one video: its own entry, the
    worded result, and — while a job is running — the step the worker
    child says it is on, read from that job's own `progress.json` rather
    than from anything this process remembers."""
    result = video.get("result") or {}
    rec_id = manifest.get("id")
    video_id = video.get("id")
    progress = None
    if isinstance(rec_id, str) and isinstance(video_id, str):
        progress = recorder_runner.read_progress(rec_id, video_id)
    return {
        **video,
        "steps": [{"key": k, "label": label} for k, label in JOB_STEPS],
        "progress": progress,
        "running": is_running(str(rec_id), str(video_id)),
        "confidence_sentence": confidence_sentence(result),
        "strength_sentence": strength_sentence(result),
        "recording_state": manifest.get("state"),
    }
