"""THE SYNCED VIDEO RECORDER'S JOBS (wave 1, row W1.3 of
`data/spectra-video-recorder-plan/report.md`) — the job's shape, the
plain-words failure table, and the ONE seam wave 3 fills in.

WHAT A JOB IS. He uploads the video he filmed on his phone; the job gives
it the house's own clean stereo sound, lined up to the picture, and checks
its own work before offering anything for download. Four steps, in this
order, each a line on the page (§5.3):

    reading    read both files and their own facts
    aligning   match the phone's own sound against the house recording
    muxing     write the synced video
    verifying  check the finished file and refuse to deliver a bad one

THE ARITHMETIC IS NOT SPECTRA'S AND NEVER WILL BE. Matching and muxing
belong to VLAD's `vlad-capture-avsync` package, run in a SEPARATE worker
process (`spectra/recorder_worker/`, wave 3) — never in this one, which is
the room's render loop and engine (`docs/SPECTRA_PROCESS_SPLIT.md`: the
9.7 s freeze lesson). Spectra will not copy the matching code into its own
tree either: one owner of the arithmetic.

WAVE 1 STOPS HERE, ON PURPOSE AND VISIBLY. `RUNNER` is `None`, so every
job refuses at once with `package_missing` and the sentence that names
what is absent. No job half-runs, no file is written, and nothing in this
process has ever imported the package.

HOW THE PACKAGE WILL ARRIVE (VLAD, 2026-12-07): as a WHEEL copied to
serenity and pinned BY HASH — not a git dependency. `vlad-capture` is
private and THIS REPOSITORY IS PUBLIC, so no wheel, no URL and no
credential for one may ever be committed here. Wave 3 adds a
`requirements-recorder.txt` naming the wheel by filename and hash, with
the file itself living outside the repository on the host.

THE FAILURE TABLE IS THE PRODUCT (§6). Every way this can fail has one
sentence written for a person, not a stack trace: what happened, and what
he could do differently. `REASONS` is that table; `sentence()` is the one
lookup; a code nobody wrote a sentence for still gets a sentence rather
than a blank card.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

#: The job's steps, in order, with the words the page shows.
JOB_STEPS = (
    ("reading", "Reading the video"),
    ("aligning", "Matching the phone's sound to the house recording"),
    ("muxing", "Writing the synced video"),
    ("verifying", "Checking the result"),
)

#: The states a video entry walks. `failed` and `done` are terminal.
VIDEO_STATES = ("uploaded", "aligning", "muxing", "verifying", "done", "failed")

#: What a finished job can offer for download. `raw` is the file he
#: uploaded, kept until the recording is pruned (§3.4), so a re-mux or a
#: later cross-check always has its input.
OUTPUT_KINDS = ("synced", "share", "phonemic", "raw")

#: The plan's §6 table: reason code → the sentence the page shows.
REASONS: dict[str, str] = {
    "weak": ("Could not sync this clip: the phone's sound did not match the "
             "house recording clearly enough. The room may have been too "
             "quiet or the phone too far from the speakers."),
    "ambiguous": ("Could not sync this clip: the music repeats too evenly to "
                  "tell one place from another. A clip with a vocal or a "
                  "change in the song works better."),
    "unstable": ("Could not sync this clip: different parts of the clip "
                 "disagree about where they belong. Was the phone's "
                 "recording paused or cut?"),
    "overlap": ("Could not sync this clip: the house recording does not cover "
                "the whole video. Start recording before you film and stop "
                "after."),
    "verify_failed": ("Synced video failed its check: the finished sound is "
                      "off by more than the allowed amount. It has not been "
                      "kept."),
    "verify_refused": ("The check could not confirm this video, so it has not "
                       "been delivered."),
    "no_audio_stream": ("This video has no sound track from the phone, so "
                        "there is nothing to match. Record with sound on."),
    "no_video_stream": ("This file has no picture, so there is nothing to sync "
                        "sound to. Upload the video your phone's camera app "
                        "recorded."),
    "too_short": ("This clip is too short to match. Film at least ten "
                  "seconds, and twenty is better."),
    "bad_format": ("This is not a video file the recorder can read. Upload the "
                   "file your phone's camera app recorded."),
    "recording_interrupted": ("This recording stopped early. Clips filmed "
                              "inside the recorded part can still be synced."),
    "house_silent": ("The house was silent for most of this recording; a clip "
                     "filmed then cannot be synced."),
    "package_missing": ("The sync package is not installed on serenity. "
                        "Nothing was changed; ask VLAD."),
    "tools_missing": ("The video tools are not installed on serenity, so this "
                      "file could not be read. The uploaded file is kept; ask "
                      "VLAD."),
    "tools_failed": ("The video tools failed. The uploaded file is kept; try "
                     "again or try another clip."),
    "timed_out": ("This took too long and was stopped. The uploaded file is "
                  "kept; try again or try another clip."),
    "interrupted": ("This job stopped when Spectra restarted. The uploaded "
                    "file is kept — run it again."),
    "disk_budget": ("Recordings are over their disk budget and the oldest "
                    "could not be removed; free space or raise the budget in "
                    "Settings."),
    "too_large": ("This file is larger than the recorder's upload limit. "
                  "Raise the limit in Settings or upload a shorter clip."),
    "upload_failed": ("The upload did not finish, so nothing was kept. Try "
                      "again."),
}

_FALLBACK = ("Could not sync this clip, and the reason was not one the "
             "recorder has words for yet. The uploaded file is kept; the "
             "job's own log has the detail.")


def sentence(reason_code: Optional[str], detail: Optional[str] = None) -> str:
    """The one lookup. An unknown code STILL gets a sentence — a blank
    failure card is the one outcome nobody can act on."""
    text = REASONS.get(reason_code or "", _FALLBACK)
    if detail:
        return f"{text} ({detail})"
    return text


def confidence_sentence(result: dict) -> Optional[str]:
    """ONE LINE A PERSON CAN ACT ON (§5.4), worded as VLAD asked on
    2026-12-07: THE CLEAN SOUND MATCHES YOUR PHONE'S OWN SOUND TO WITHIN
    N MS. Not "the offset is N ms", which says nothing about how well it
    is known, and never the flash calibration's own confidence figure —
    that reported 9.3 ms on the clip that turned out to be 0.99 s wrong.

    `within_ms` is computed by the worker (wave 3) from the package's own
    JSON as `max(|verify residual| + verify confidence, align
    confidence)`, rounded up to 5 ms. This function only words it."""
    within = (result or {}).get("within_ms")
    if not isinstance(within, (int, float)):
        return None
    return (f"The clean sound matches your phone's own sound to within "
            f"{within:g} ms, checked.")


def strength_sentence(result: dict) -> Optional[str]:
    """How much better the match was than its nearest rival (§5.4) — the
    figure that would have caught the 0.99 s-wrong clip."""
    strength = (result or {}).get("strength")
    if not isinstance(strength, (int, float)):
        return None
    return (f"The match was {strength:.1f}x stronger than its nearest rival.")


def failure_result(reason_code: str, *, detail: Optional[str] = None,
                   step: Optional[str] = None,
                   now_wall_s: Optional[float] = None) -> dict:
    """`reason` is THE SENTENCE and nothing else — the technical `detail`
    stays its own field, for the job's log and for VLAD. Folding the two
    together is how a card that was written for a person ends up with a
    parenthesised exception on the end of it."""
    return {
        "ok": False,
        "reason_code": reason_code,
        "reason": sentence(reason_code),
        "detail": detail,
        "step": step,
        "finished_wall_s": time.time() if now_wall_s is None else now_wall_s,
    }


#: WAVE 3 FILLS THIS IN — an async callable taking the recording id, the
#: video id and the manifest, returning a result dict. `None` means the
#: worker is not built and no package is installed, which is exactly the
#: truth in wave 1.
RUNNER: Optional[Callable[..., Any]] = None


async def run_job(rec_id: str, video_id: str, *,
                  store=None, runner: Any = "default") -> dict:
    """Run (or re-run) one video's job and record its outcome on the
    manifest. In wave 1 this always refuses with `package_missing`, which
    is the SAME shape a real refusal takes — so the page built on this in
    wave 2 renders a real failure, not a placeholder."""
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
                               detail="the recorder's worker process is not "
                                      "built yet (wave 3 of the plan)")
        video["state"] = "failed"
        video["result"] = result
        video["job_finished_wall_s"] = result["finished_wall_s"]
        store.write_manifest(rec_id, manifest)
        logger.info("recorder: job %s/%s refused — %s", rec_id, video_id,
                    result["reason_code"])
        return video

    video["state"] = "aligning"
    video["result"] = None
    store.write_manifest(rec_id, manifest)
    try:
        result = await active(rec_id, video_id, manifest)
    except Exception as exc:                               # noqa: BLE001
        logger.exception("recorder: job %s/%s crashed", rec_id, video_id)
        result = failure_result("tools_failed", detail=str(exc)[:200])
    manifest = store.read_manifest(rec_id) or manifest
    video = store.find_video(manifest, video_id) or video
    video["state"] = "done" if result.get("ok") else "failed"
    video["result"] = result
    video["job_finished_wall_s"] = result.get("finished_wall_s") or time.time()
    if isinstance(result.get("outputs"), dict):
        video["outputs"] = result["outputs"]
    store.write_manifest(rec_id, manifest)
    return video


def video_view(manifest: dict, video: dict) -> dict:
    """What the API hands the page for one video: its own entry plus the
    worded result, so the page never has to own the sentences."""
    result = video.get("result") or {}
    return {
        **video,
        "steps": [{"key": k, "label": label} for k, label in JOB_STEPS],
        "confidence_sentence": confidence_sentence(result),
        "strength_sentence": strength_sentence(result),
        "recording_state": manifest.get("state"),
    }
