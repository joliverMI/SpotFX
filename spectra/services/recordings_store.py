"""THE SYNCED VIDEO RECORDER'S STORAGE (wave 1, row W1.2 of
`data/spectra-video-recorder-plan/report.md`) — the directory layout, the
manifest, the disk budget and the pruning.

ONE DIRECTORY PER RECORDING, under `spectra/config.RECORDINGS_DIR`
(`storage/spectra/recordings/`):

    <YYYYMMDDTHHMMSSZ>-<6hex>/
        manifest.json          this module's one durable record
        tap.flac               the read-only stereo tap of the house audio
        tap.log                whatever the capture process said on stderr
        uploads/v1.mp4         the raw video he filmed, kept until the
                               recording is pruned
        jobs/v1/…              a job's own outputs (wave 3)

WHY HERE AND NOWHERE ELSE: `storage/spectra/` is gitignored in full
(`.gitignore`), so media written here can never reach this PUBLIC
repository — the one hard requirement on the location (the plan's §1.5).
`SPECTRA_STORAGE_DIR` repoints the whole tree, so tests and rehearsals
never touch his real recordings.

THE MANIFEST is the recording's whole truth and the only thing a reader
needs: its state, BOTH clock pairs (wall and monotonic, read back to back
— VLAD's `vlad-capture-avsync` interface spells out the conversion), the
audio file's own facts, which songs played inside the window, whether the
house was actually making a sound, and one entry per video he uploaded.
Written with the same tmp+replace discipline as
`fire_history._atomic_write_json`, because a half-written manifest would
orphan a recording nobody can list.

THE BUDGET IS A CEILING, NOT A QUOTA: `recordings_budget_gb` (20) and
`recordings_keep_days` (30) are what `prune()` enforces, oldest first.
Two protections sit on top of plain age order, both from the plan's §3.4:

  * A recording whose finished video he has NEVER DOWNLOADED is pruned
    LAST — after every ordinary recording, however old it is.
  * That same recording is never pruned at all within
    `UNDOWNLOADED_FLOOR_DAYS` (7) of its job finishing. A hard floor: if
    the budget cannot be met without crossing it, `prune()` REFUSES and
    says so (`over_budget`), and the API turns that into the plan's §6
    sentence rather than quietly deleting the one file he was coming back
    for.

A recording that is still RECORDING is never a prune candidate under any
rule.

NOTHING IN THIS MODULE SPAWNS, SIGNALS OR TALKS TO ANYTHING. It is paths,
JSON and `shutil.rmtree` of a directory under `RECORDINGS_DIR` — the
capture process itself is `spectra/services/video_recorder.py`, and the
jobs are `spectra/services/recorder_jobs.py`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from spectra import config as scfg

logger = logging.getLogger(__name__)

#: A recording id is `<YYYYMMDDTHHMMSSZ>-<6hex>` and nothing else. Every
#: path this module builds goes through `valid_id()` first, so a caller's
#: `rec_id` can never walk out of `RECORDINGS_DIR` — and so a static
#: route segment such as `start` can never be mistaken for a recording.
ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
VIDEO_ID_RE = re.compile(r"^v[0-9]{1,6}$")

MANIFEST_NAME = "manifest.json"
AUDIO_NAME = "tap.flac"
CAPTURE_LOG_NAME = "tap.log"
UPLOADS_DIR = "uploads"
JOBS_DIR = "jobs"

#: The states a recording's manifest can be in. `interrupted` means the
#: capture stopped before anyone asked it to — SPECTRA died under it, or
#: the house audio source went away (the capture is started with
#: reconnection refused on purpose, so that is a STOP and never a quiet
#: re-link onto some other microphone).
STATES = ("recording", "stopped", "interrupted")

#: §3.4's hard floor: a finished-but-never-downloaded video is untouchable
#: for this long after its job, budget or no budget.
UNDOWNLOADED_FLOOR_DAYS = 7.0

GB = 1024.0 ** 3


# ── settings ────────────────────────────────────────────────────────────────

@dataclass
class RecorderSettings:
    """The four numbers the plan names, plus the upload ceiling. Stored in
    `RECORDER_SETTINGS_FILE` — its OWN small file, never a
    `RoomControlState` field (that model is the room's lighting) and never
    a `HouseSettings` field, exactly as `tv_launch.TvLaunchConfig` is its
    own file for the same reason."""

    #: Total bytes every recording may occupy, in GB (plan §3.4).
    recordings_budget_gb: float = 20.0
    #: Age at which an ordinary recording becomes a prune candidate.
    recordings_keep_days: float = 30.0
    #: How far a finished video's own check may still be off before the
    #: job refuses to deliver it (plan §5.3 step 5). Wave 3 reads it.
    verify_tolerance_ms: float = 40.0
    #: The pass mark on "how much stronger than its nearest rival was the
    #: match" (plan §5.4). A setting so it can move without a release.
    mic_pass_mark: float = 2.0
    #: Largest single uploaded video, in GB (plan §5.2).
    max_upload_gb: float = 4.0

    def as_dict(self) -> dict:
        return {
            "recordings_budget_gb": self.recordings_budget_gb,
            "recordings_keep_days": self.recordings_keep_days,
            "verify_tolerance_ms": self.verify_tolerance_ms,
            "mic_pass_mark": self.mic_pass_mark,
            "max_upload_gb": self.max_upload_gb,
        }

    @property
    def budget_bytes(self) -> int:
        return int(self.recordings_budget_gb * GB)

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_gb * GB)


class RecorderSettingsError(ValueError):
    """A malformed or out-of-range field — the API layer turns this into
    422 by name rather than guessing a value."""


_FIELD_BOUNDS = {
    "recordings_budget_gb": (0.5, 2000.0),
    "recordings_keep_days": (1.0, 3650.0),
    "verify_tolerance_ms": (1.0, 2000.0),
    "mic_pass_mark": (1.0, 100.0),
    "max_upload_gb": (0.1, 200.0),
}


def _coerce_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise RecorderSettingsError(f"{name}: expected a number, got {value!r}")
    try:
        number = float(value)
    except ValueError as exc:
        raise RecorderSettingsError(
            f"{name}: expected a number, got {value!r}") from exc
    low, high = _FIELD_BOUNDS[name]
    if not (low <= number <= high):
        raise RecorderSettingsError(
            f"{name}: must be between {low:g} and {high:g}, got {number:g}")
    return number


def _settings_path(path=None) -> Path:
    return Path(path) if path is not None else Path(scfg.RECORDER_SETTINGS_FILE)


def load_settings(path=None) -> RecorderSettings:
    p = _settings_path(path)
    out = RecorderSettings()
    try:
        if not p.exists():
            return out
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:                                      # noqa: BLE001
        logger.exception("recorder: unreadable settings %s", p)
        return out
    if not isinstance(raw, dict):
        return out
    for name in _FIELD_BOUNDS:
        if name in raw:
            try:
                setattr(out, name, _coerce_number(name, raw[name]))
            except RecorderSettingsError:
                logger.warning("recorder: ignoring stored %s=%r", name, raw[name])
    return out


def save_settings(settings: RecorderSettings, path=None) -> None:
    _atomic_write_json(_settings_path(path), settings.as_dict())


def patch_settings(patch: dict, path=None) -> RecorderSettings:
    """A TRUE PARTIAL UPDATE — only the keys actually present change, the
    rest are byte-preserved (`room_controls.merge_room_controls`'s own
    precedent for why a PUT body must never be bound as a whole model)."""
    settings = load_settings(path)
    if not isinstance(patch, dict):
        raise RecorderSettingsError("expected an object of setting names")
    unknown = sorted(set(patch) - set(_FIELD_BOUNDS))
    if unknown:
        raise RecorderSettingsError(f"unknown setting(s): {', '.join(unknown)}")
    for name in _FIELD_BOUNDS:
        if name in patch:
            setattr(settings, name, _coerce_number(name, patch[name]))
    save_settings(settings, path)
    return settings


# ── paths and ids ───────────────────────────────────────────────────────────

def root() -> Path:
    """Read fresh on every call, never captured at import: tests repoint
    `config.RECORDINGS_DIR`, and so does `SPECTRA_STORAGE_DIR`."""
    return Path(scfg.RECORDINGS_DIR)


def valid_id(rec_id: Any) -> bool:
    return isinstance(rec_id, str) and bool(ID_RE.match(rec_id))


def valid_video_id(video_id: Any) -> bool:
    return isinstance(video_id, str) and bool(VIDEO_ID_RE.match(video_id))


def new_id(now_wall_s: Optional[float] = None) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ",
                          time.gmtime(time.time() if now_wall_s is None
                                      else now_wall_s))
    return f"{stamp}-{secrets.token_hex(3)}"


def dir_for(rec_id: str) -> Path:
    """The recording's directory. Raises on anything that is not a
    well-formed id, so no caller-supplied string can ever be joined onto
    `root()` unchecked."""
    if not valid_id(rec_id):
        raise ValueError(f"not a recording id: {rec_id!r}")
    return root() / rec_id


def manifest_path(rec_id: str) -> Path:
    return dir_for(rec_id) / MANIFEST_NAME


def audio_path(rec_id: str) -> Path:
    return dir_for(rec_id) / AUDIO_NAME


def capture_log_path(rec_id: str) -> Path:
    return dir_for(rec_id) / CAPTURE_LOG_NAME


def uploads_dir(rec_id: str) -> Path:
    return dir_for(rec_id) / UPLOADS_DIR


def job_dir(rec_id: str, video_id: str) -> Path:
    if not valid_video_id(video_id):
        raise ValueError(f"not a video id: {video_id!r}")
    return dir_for(rec_id) / JOBS_DIR / video_id


# ── the manifest ────────────────────────────────────────────────────────────

def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name,
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def new_manifest(rec_id: str, *, started_wall_s: float, started_mono_s: float,
                 argv: Iterable[str], pid: Optional[int],
                 requested_wall_s: float) -> dict:
    """The manifest a fresh recording starts life with (plan §3.3).

    `started_wall_s`/`started_mono_s` are read BACK TO BACK the instant
    before the capture is spawned; the pair at Stop is read the same way.
    Their difference is `clock_adjust_ms` — how far the wall clock moved
    relative to the monotonic one across the recording — because the only
    honest way to convert one of SPECTRA's monotonic stamps into wall time
    is with a pair measured near it, and a clock step in between is a fact
    a later reader must be told rather than left to average away.

    `requested_wall_s` is stamped BEFORE the spawn returned; the first
    sample actually captured is later than it by an amount nobody has
    measured (VLAD's own gap 11). It is recorded, not pretended away: the
    phone-sound match does not use it at all, and any later light
    cross-check must treat it as an upper bound on the start, not the
    start.
    """
    return {
        "id": rec_id,
        "state": "recording",
        "started_wall_s": started_wall_s,
        "started_mono_s": started_mono_s,
        "stopped_wall_s": None,
        "stopped_mono_s": None,
        "stopped_by": None,
        "clock_adjust_ms": 0.0,
        "capture": {
            "pid": pid,
            "argv": list(argv),
            "requested_wall_s": requested_wall_s,
        },
        "audio": {
            "path": AUDIO_NAME,
            "rate": None,
            "channels": None,
            "format": None,
            "bytes": 0,
            "duration_s": None,
        },
        "songs": [],
        "house_audio": {
            "hub_available": False,
            "hub_frames_seen": 0,
            "silent_fraction": None,
            "reason": None,
        },
        "videos": [],
    }


def write_manifest(rec_id: str, manifest: dict) -> None:
    _atomic_write_json(manifest_path(rec_id), manifest)


def read_manifest(rec_id: str) -> Optional[dict]:
    try:
        path = manifest_path(rec_id)
    except ValueError:
        return None
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                      # noqa: BLE001
        logger.exception("recorder: unreadable manifest %s", path)
        return None
    return raw if isinstance(raw, dict) else None


def create(rec_id: str, manifest: dict) -> Path:
    directory = dir_for(rec_id)
    (directory / UPLOADS_DIR).mkdir(parents=True, exist_ok=True)
    write_manifest(rec_id, manifest)
    return directory


def list_ids() -> list[str]:
    """Every well-formed recording id on disk, OLDEST FIRST — the id's own
    leading UTC stamp sorts chronologically as a string, so this needs no
    manifest read at all."""
    base = root()
    if not base.exists():
        return []
    try:
        names = [p.name for p in base.iterdir() if p.is_dir() and valid_id(p.name)]
    except OSError:
        logger.exception("recorder: cannot list %s", base)
        return []
    return sorted(names)


def list_manifests() -> list[dict]:
    """Oldest first, skipping any directory whose manifest is missing or
    unreadable — a half-created directory is never offered as a recording."""
    out = []
    for rec_id in list_ids():
        manifest = read_manifest(rec_id)
        if manifest is not None:
            out.append(manifest)
    return out


def dir_bytes(rec_id: str) -> int:
    total = 0
    try:
        directory = dir_for(rec_id)
    except ValueError:
        return 0
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def total_bytes() -> int:
    return sum(dir_bytes(rec_id) for rec_id in list_ids())


def delete(rec_id: str) -> bool:
    """Remove one recording's whole directory. Refuses anything that is
    not a well-formed id under `root()` — the one deletion in this feature,
    and it never takes a path from a caller."""
    directory = dir_for(rec_id)
    if not directory.exists():
        return False
    resolved = directory.resolve()
    base = root().resolve()
    if resolved.parent != base:
        raise ValueError(f"refusing to delete outside {base}: {resolved}")
    shutil.rmtree(resolved)
    return True


# ── videos inside a manifest ────────────────────────────────────────────────

def next_video_id(manifest: dict) -> str:
    used = {v.get("id") for v in manifest.get("videos") or []}
    n = 1
    while f"v{n}" in used:
        n += 1
    return f"v{n}"


def find_video(manifest: dict, video_id: str) -> Optional[dict]:
    for video in manifest.get("videos") or []:
        if video.get("id") == video_id:
            return video
    return None


def new_video(video_id: str, *, file: str, bytes_: int,
              uploaded_wall_s: float, probe: Optional[dict] = None) -> dict:
    """One entry in the manifest's `videos` list. `state` walks
    uploaded → queued → done | failed (it stays `queued` for a job's
    whole run; the live step is read from the worker's own `progress`
    instead — see `recorder_jobs.VIDEO_STATES`); `result` carries the
    job's own outcome (wave 3) and `downloaded_at_wall_s` is what
    `prune()` reads to know whether he has actually collected the
    finished video yet."""
    return {
        "id": video_id,
        "file": file,
        "bytes": int(bytes_),
        "state": "uploaded",
        "uploaded_wall_s": uploaded_wall_s,
        "probe": probe or {},
        "job_finished_wall_s": None,
        "downloaded_at_wall_s": None,
        "outputs": {},
        "result": None,
    }


# ── pruning ─────────────────────────────────────────────────────────────────

@dataclass
class PruneReport:
    deleted: list[str]
    freed_bytes: int
    total_bytes_after: int
    budget_bytes: int
    over_budget: bool
    protected: list[str]

    def as_dict(self) -> dict:
        return {
            "deleted": list(self.deleted),
            "freed_bytes": self.freed_bytes,
            "total_bytes_after": self.total_bytes_after,
            "budget_bytes": self.budget_bytes,
            "over_budget": self.over_budget,
            "protected": list(self.protected),
        }


def _has_undownloaded_output(manifest: dict) -> bool:
    """True when some video of this recording FINISHED a job and nothing
    has been downloaded from it yet — the file he is coming back for."""
    for video in manifest.get("videos") or []:
        if video.get("state") == "done" and not video.get("downloaded_at_wall_s"):
            return True
    return False


def _last_job_finished(manifest: dict) -> Optional[float]:
    stamps = [v.get("job_finished_wall_s") for v in manifest.get("videos") or []
              if isinstance(v.get("job_finished_wall_s"), (int, float))]
    return max(stamps) if stamps else None


def prune(*, now_wall_s: Optional[float] = None,
          settings: Optional[RecorderSettings] = None,
          keep_ids: Iterable[str] = ()) -> PruneReport:
    """Enforce `recordings_keep_days` then `recordings_budget_gb`, oldest
    first, obeying §3.4's two protections. Called at every Start and after
    every job.

    ORDER IS DELIBERATE. Age first (a 40-day-old recording goes whether or
    not the disk is tight), then the budget. Inside each pass the
    candidates are ordered `(undownloaded?, started)` — so every ordinary
    recording, however recent, is removed before the first recording whose
    finished video he has not collected, and one inside its 7-day floor is
    not a candidate at all.

    `over_budget` True means the budget could not be met WITHOUT crossing
    that floor: nothing further was deleted and the caller says so out
    loud (the plan's §6 disk-budget sentence).
    """
    now = time.time() if now_wall_s is None else now_wall_s
    settings = settings or load_settings()
    keep = set(keep_ids)

    entries = []
    for manifest in list_manifests():
        rec_id = manifest.get("id")
        if not valid_id(rec_id) or rec_id in keep:
            continue
        if manifest.get("state") == "recording":
            continue                       # never a candidate, under any rule
        entries.append((rec_id, manifest, dir_bytes(rec_id)))

    protected: list[str] = []
    candidates = []
    for rec_id, manifest, size in entries:
        undownloaded = _has_undownloaded_output(manifest)
        if undownloaded:
            finished = _last_job_finished(manifest)
            if finished is None or (now - finished) < UNDOWNLOADED_FLOOR_DAYS * 86400.0:
                protected.append(rec_id)
                continue
        started = manifest.get("started_wall_s")
        started = float(started) if isinstance(started, (int, float)) else 0.0
        candidates.append({"id": rec_id, "bytes": size, "started": started,
                           "undownloaded": undownloaded})
    candidates.sort(key=lambda c: (c["undownloaded"], c["started"]))

    deleted: list[str] = []
    freed = 0

    def _remove(candidate) -> None:
        nonlocal freed
        try:
            delete(candidate["id"])
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not prune %s", candidate["id"])
            return
        deleted.append(candidate["id"])
        freed += candidate["bytes"]

    keep_cutoff = now - settings.recordings_keep_days * 86400.0
    for candidate in list(candidates):
        if candidate["started"] and candidate["started"] < keep_cutoff:
            _remove(candidate)
            candidates.remove(candidate)

    total = total_bytes()
    budget = settings.budget_bytes
    while total > budget and candidates:
        candidate = candidates.pop(0)
        before = candidate["bytes"]
        _remove(candidate)
        total -= before

    return PruneReport(deleted=deleted, freed_bytes=freed,
                       total_bytes_after=total_bytes(), budget_bytes=budget,
                       over_budget=total_bytes() > budget, protected=protected)


def disk_state(settings: Optional[RecorderSettings] = None) -> dict:
    settings = settings or load_settings()
    used = total_bytes()
    budget = settings.budget_bytes
    return {
        "used_bytes": used,
        "budget_bytes": budget,
        "over_budget": used > budget,
        "recordings": len(list_ids()),
        "keep_days": settings.recordings_keep_days,
    }
