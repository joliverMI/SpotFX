"""THE SYNCED VIDEO RECORDER'S API (wave 1, row W1.3 of
`data/spectra-video-recorder-plan/report.md`, §5.2). The service modules'
own docstrings are the binding statements —
`spectra/services/video_recorder.py` for the capture and River's limits,
`recordings_store.py` for the layout and the disk budget,
`recorder_jobs.py` for the job and the §6 failure table.

THE CONTRACT WAVE 2'S PAGE IS BUILT ON (every path under `/spectra/api`
when served by the live mount):

    GET    /api/record/status                    the status card
    POST   /api/record/start                     one big button
    POST   /api/record/stop                      the other half of it
    GET    /api/record/settings                  the budget and thresholds
    PUT    /api/record/settings                  a TRUE partial update
    GET    /api/record/recordings                the list + the disk line
    GET    /api/record/{rec}                     one recording
    DELETE /api/record/{rec}                     remove it and its media
    GET    /api/record/{rec}/audio               download the house recording
    POST   /api/record/{rec}/videos              upload one filmed video
    GET    /api/record/{rec}/videos/{v}          one video and its job
    POST   /api/record/{rec}/videos/{v}/run      run (or re-run) the job
    DELETE /api/record/{rec}/videos/{v}          remove one video
    GET    /api/record/{rec}/videos/{v}/download/{kind}
                                                 synced | share | phonemic | raw

THE STATIC PATHS ARE DECLARED FIRST and a recording id must match
`recordings_store.ID_RE` — so `start`, `stop`, `status`, `settings` and
`recordings` can never be read as a recording id, whatever FastAPI's
matching order happens to be. An id that does not match is a 404 with a
sentence, never a path join.

EVERY REFUSAL CARRIES A SENTENCE WRITTEN FOR A PERSON. The HTTP status is
for the page's logic; `detail` is what he reads. The failure table is
`recorder_jobs.REASONS` (the plan's §6) and nothing here writes a second
copy of a sentence.

THE UPLOAD IS STREAMED TO DISK IN CHUNKS and never read whole — a phone
clip is hundreds of megabytes and 4 K is gigabytes, and `await
file.read()` on one of those is the live process's memory. The ceiling is
`max_upload_gb`; crossing it mid-stream deletes the partial file and
refuses. Reached by his usual https address the upload goes straight to
this process and does NOT cross spot-effects' reverse proxy (the plan's
§1.5) — only an upload addressed to port 8000 would, where that proxy's
own read timeout applies.

A JOB IS DISPATCHED, NOT AWAITED (wave 3). The upload and
`POST .../run` both return at once with the video `queued`, because a
real job is minutes of matching plus two ffmpeg passes and no phone would
hold the request open that long. The page polls
`GET .../videos/{v}`, whose `progress` is read from the worker child's
own `progress.json` — not from anything this process remembers, so a
restart mid-job does not lose the account of where it got to. An outcome,
good or refused, arrives as a NORMAL 200 carrying the job's own state:
a refusal is the job's honest answer, not an HTTP error.
"""
from __future__ import annotations

import os
import shutil
from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from spectra.services import recorder_jobs
from spectra.services import recordings_store as store
from spectra.services import video_recorder
from spectra.services.recordings_store import RecorderSettingsError
from spectra.services.video_recorder import RecorderError, recorder

router = APIRouter(prefix="/api/record", tags=["spectra-video-recorder"])

#: Streamed to disk in pieces this size — large enough that a gigabyte
#: clip is a few hundred writes, small enough that the ceiling check
#: catches an oversized upload long before it fills the disk.
UPLOAD_CHUNK_BYTES = 1024 * 1024

#: What a phone's camera app actually produces. The extension is the cheap
#: gate; `ffprobe` is the real one, run on the finished file.
ALLOWED_EXTENSIONS = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp")

#: The shortest clip the match can work with (§5.2).
MIN_VIDEO_SECONDS = 10.0


def _recording_or_404(rec_id: str) -> dict:
    if not store.valid_id(rec_id):
        raise HTTPException(404, f"There is no recording called {rec_id!r}.")
    manifest = store.read_manifest(rec_id)
    if manifest is None:
        raise HTTPException(404, "That recording is not on disk any more — it "
                                 "may have been pruned to stay inside the "
                                 "disk budget.")
    return manifest


def _video_or_404(manifest: dict, video_id: str) -> dict:
    if not store.valid_video_id(video_id):
        raise HTTPException(404, f"There is no video called {video_id!r}.")
    video = store.find_video(manifest, video_id)
    if video is None:
        raise HTTPException(404, "That video is not part of this recording.")
    return video


def _recording_view(manifest: dict) -> dict:
    """One recording as the page reads it: the manifest, its own size, and
    the two sentences only this layer can word — why it stopped early, and
    whether the house was actually making a sound."""
    rec_id = manifest.get("id")
    return {
        **manifest,
        "bytes": store.dir_bytes(rec_id) if store.valid_id(rec_id) else 0,
        "interrupted_sentence": video_recorder.interrupted_sentence(manifest),
        "silent_sentence": video_recorder.silent_sentence(manifest),
        "videos": [recorder_jobs.video_view(manifest, v)
                   for v in manifest.get("videos") or []],
    }


# ── status and the two presses ───────────────────────────────────────────────

@router.get("/status")
async def get_status() -> dict:
    return recorder.status()


@router.post("/start")
async def post_start() -> dict:
    """One big button. Every refusal is a sentence: a recording already
    running, the capture tool missing, the house audio source not there,
    or the disk budget exhausted."""
    try:
        manifest = await recorder.start()
    except RecorderError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return _recording_view(manifest)


@router.post("/stop")
async def post_stop() -> dict:
    try:
        manifest = await recorder.stop()
    except RecorderError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    return _recording_view(manifest)


# ── settings ────────────────────────────────────────────────────────────────

@router.get("/settings")
async def get_settings() -> dict:
    return store.load_settings().as_dict()


@router.put("/settings")
async def put_settings(body: dict[str, Any] = Body(default={})) -> dict:
    try:
        settings = store.patch_settings(body)
    except RecorderSettingsError as exc:
        raise HTTPException(422, str(exc)) from exc
    return settings.as_dict()


# ── the list ────────────────────────────────────────────────────────────────

@router.get("/recordings")
async def get_recordings() -> dict:
    """Newest first — the page's list reads top-down, while the store's own
    order is oldest-first because that is the order pruning needs."""
    manifests = store.list_manifests()
    return {
        "recordings": [_recording_view(m) for m in reversed(manifests)],
        "disk": store.disk_state(),
        "running_id": recorder.recording_id,
    }


@router.get("/{rec_id}")
async def get_recording(rec_id: str) -> dict:
    return _recording_view(_recording_or_404(rec_id))


@router.delete("/{rec_id}")
async def delete_recording(rec_id: str) -> dict:
    manifest = _recording_or_404(rec_id)
    if recorder.recording_id == rec_id:
        raise HTTPException(409, "That recording is still running. Stop it "
                                 "before deleting it.")
    for video in manifest.get("videos") or []:
        video_id = video.get("id")
        if isinstance(video_id, str) and recorder_jobs.is_running(rec_id, video_id):
            raise HTTPException(409, f"The video {video_id!r} in this "
                                     "recording is still being synced — "
                                     "wait for it to finish, then delete.")
    store.delete(rec_id)
    return {"deleted": rec_id, "disk": store.disk_state()}


@router.get("/{rec_id}/audio")
async def get_recording_audio(rec_id: str):
    """The house's own recording, for VLAD and for anything offline. A
    recording still running is refused: the file is not finalised yet."""
    _recording_or_404(rec_id)
    if recorder.recording_id == rec_id:
        raise HTTPException(409, "That recording is still running — stop it "
                                 "first, so the sound file is finished.")
    path = store.audio_path(rec_id)
    if not path.exists():
        raise HTTPException(404, "This recording has no sound file on disk.")
    return FileResponse(str(path), media_type="audio/flac",
                        filename=f"{rec_id}.flac")


# ── uploading a filmed video ────────────────────────────────────────────────

@router.post("/{rec_id}/videos")
async def post_video(rec_id: str, file: UploadFile = File(...)) -> dict:
    manifest = _recording_or_404(rec_id)
    if manifest.get("state") == "recording":
        raise HTTPException(409, "This recording is still running. Press Stop "
                                 "first — the whole recording is what the "
                                 "clip is matched against.")
    settings = store.load_settings()

    name = os.path.basename(file.filename or "video")
    extension = os.path.splitext(name)[1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(415, recorder_jobs.sentence(
            "bad_format", detail=f"{extension or name!r} is not one of "
                                 f"{', '.join(ALLOWED_EXTENSIONS)}"))

    disk = store.disk_state(settings)
    if disk["over_budget"]:
        raise HTTPException(507, recorder_jobs.sentence("disk_budget"))

    video_id = store.next_video_id(manifest)
    target = store.uploads_dir(rec_id) / f"{video_id}{extension}"
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    ceiling = settings.max_upload_bytes
    try:
        import aiofiles

        async with aiofiles.open(target, "wb") as out:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > ceiling:
                    raise _TooLarge()
                await out.write(chunk)
    except _TooLarge as exc:
        _unlink(target)
        raise HTTPException(413, recorder_jobs.sentence(
            "too_large", detail=f"the limit is "
                                f"{settings.max_upload_gb:g} GB")) from exc
    except Exception as exc:                               # noqa: BLE001
        _unlink(target)
        raise HTTPException(500, recorder_jobs.sentence(
            "upload_failed", detail=str(exc)[:200])) from exc

    probe = await video_recorder.probe_video(target)
    if probe.get("reason") and not (probe.get("has_video") or probe.get("has_audio")):
        _unlink(target)
        code = ("tools_missing" if "not installed" in str(probe["reason"])
                else "tools_failed")
        raise HTTPException(503 if code == "tools_missing" else 422,
                            recorder_jobs.sentence(code, detail=str(probe["reason"])))
    if not probe.get("has_video"):
        _unlink(target)
        raise HTTPException(422, recorder_jobs.sentence("no_video_stream"))
    if not probe.get("has_audio"):
        _unlink(target)
        raise HTTPException(422, recorder_jobs.sentence("no_audio_stream"))
    duration = probe.get("duration_s")
    if isinstance(duration, (int, float)) and duration < MIN_VIDEO_SECONDS:
        _unlink(target)
        raise HTTPException(422, recorder_jobs.sentence(
            "too_short", detail=f"this clip is {duration:.1f} s"))

    manifest = store.read_manifest(rec_id) or manifest
    video = store.new_video(
        video_id,
        file=f"{store.UPLOADS_DIR}/{target.name}",
        bytes_=written,
        uploaded_wall_s=video_recorder.recorder.deps.wall_clock(),
        probe=probe)
    video["outputs"] = {"raw": f"{store.UPLOADS_DIR}/{target.name}"}
    manifest.setdefault("videos", []).append(video)
    store.write_manifest(rec_id, manifest)

    # THE JOB STARTS BY ITSELF on a finished upload (§5.2) and this
    # response does NOT wait for it: a real job is minutes of matching and
    # two ffmpeg passes (VLAD measured 269 s for a 31 s clip), and a POST
    # that held his phone open for that long would time out somewhere
    # between the two. The video comes back `queued`; the page polls
    # `GET .../videos/{v}` and reads the worker's own `progress`.
    entry = await recorder_jobs.start_job(rec_id, video_id)
    manifest = store.read_manifest(rec_id) or manifest
    return {"video": recorder_jobs.video_view(manifest, entry),
            "disk": store.disk_state()}


class _TooLarge(Exception):
    pass


def _inside(rec_id: str, relative: Any):
    """Resolve a manifest-supplied relative name INSIDE the recording's own
    directory, or `None`. The manifest is written by this feature alone,
    but it is still a JSON file on disk: a name that resolves outside its
    recording is refused rather than opened or unlinked."""
    if not relative:
        return None
    base = store.dir_for(rec_id).resolve()
    try:
        candidate = (base / str(relative)).resolve()
    except OSError:
        return None
    if candidate != base and base not in candidate.parents:
        return None
    return candidate


def _unlink(path) -> None:
    if path is None:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


# ── one video and its job ───────────────────────────────────────────────────

@router.get("/{rec_id}/videos/{video_id}")
async def get_video(rec_id: str, video_id: str) -> dict:
    manifest = _recording_or_404(rec_id)
    video = _video_or_404(manifest, video_id)
    return recorder_jobs.video_view(manifest, video)


@router.post("/{rec_id}/videos/{video_id}/run")
async def post_run_job(rec_id: str, video_id: str) -> dict:
    """Run, or run again — dispatched, not awaited (see the upload). The
    video comes back `queued` and the page polls it. A press while the
    same job is already in flight starts nothing and says so by handing
    back the same running entry; a real refusal later arrives as a NORMAL
    200 carrying the job's own failed state, never an HTTP error, because
    a refusal is the job's honest outcome."""
    manifest = _recording_or_404(rec_id)
    _video_or_404(manifest, video_id)
    entry = await recorder_jobs.start_job(rec_id, video_id)
    manifest = store.read_manifest(rec_id) or manifest
    return recorder_jobs.video_view(manifest, entry)


@router.delete("/{rec_id}/videos/{video_id}")
async def delete_video(rec_id: str, video_id: str) -> dict:
    manifest = _recording_or_404(rec_id)
    video = _video_or_404(manifest, video_id)
    await recorder_jobs.cancel_job(rec_id, video_id)
    manifest = store.read_manifest(rec_id) or manifest
    video = store.find_video(manifest, video_id) or video
    for relative in list((video.get("outputs") or {}).values()):
        _unlink(_inside(rec_id, relative))
    _unlink(_inside(rec_id, video.get("file")))
    shutil.rmtree(store.job_dir(rec_id, video_id), ignore_errors=True)
    manifest["videos"] = [v for v in manifest.get("videos") or []
                          if v.get("id") != video_id]
    store.write_manifest(rec_id, manifest)
    return {"deleted": video_id, "disk": store.disk_state()}


@router.get("/{rec_id}/videos/{video_id}/download/{kind}")
async def get_download(rec_id: str, video_id: str, kind: str):
    """Serve one of a job's outputs. Downloading the SYNCED video is also
    what tells the pruner he has collected it — until then the recording
    is pruned last and never inside its 7-day floor
    (`recordings_store.prune`)."""
    manifest = _recording_or_404(rec_id)
    video = _video_or_404(manifest, video_id)
    if kind not in recorder_jobs.OUTPUT_KINDS:
        raise HTTPException(404, f"There is no {kind!r} download; it is one of "
                                 f"{', '.join(recorder_jobs.OUTPUT_KINDS)}.")
    relative = (video.get("outputs") or {}).get(kind)
    if not relative:
        result = video.get("result") or {}
        raise HTTPException(404, result.get("reason")
                            or "That file has not been made yet.")
    path = _inside(rec_id, relative)
    if path is None or not path.exists():
        raise HTTPException(404, "That file is not on disk any more.")
    if kind == "synced" and not video.get("downloaded_at_wall_s"):
        video["downloaded_at_wall_s"] = video_recorder.recorder.deps.wall_clock()
        store.write_manifest(rec_id, manifest)
    media_type = ("audio/mp4" if kind == "phonemic" else "video/mp4")
    return FileResponse(str(path), media_type=media_type,
                        filename=f"{rec_id}-{video_id}-{kind}{path.suffix}")
