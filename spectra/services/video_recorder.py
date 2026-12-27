"""THE SYNCED VIDEO RECORDER (wave 1, row W1.1 of
`data/spectra-video-recorder-plan/report.md`) — one Start/Stop that makes
a READ-ONLY stereo recording of the house audio, so a video he films on
his phone can later be given the house's own clean sound, lined up to the
picture.

WHAT IT DOES, AND THE ONE THING IT TOUCHES
------------------------------------------
It spawns exactly one ordinary user capture per recording:

    pw-record --target snapcast.monitor --rate 48000 --channels 2
              --format s16 --latency 100ms
              -P { node.dont-reconnect = true }
              <recording dir>/tap.flac

and nothing else. That is the WHOLE of its contact with the audio graph.
It is a passive reader of the same monitor SPECTRA's own audio hub
already reads (the plan's §3.1 picked this over teaching the hub to
capture stereo, because every hub consumer — the melbank the room's
lights actually hear — assumes mono blocks, and because the hub is closed
whenever SPECTRA does not own the room or the house has been quiet for
two minutes, which would make a recording go silent mid-way).

RIVER'S LIMITS ARE THE SPEC, NOT A PREFERENCE (plan §3.2, and the inbox
message of 2026-12-07). Each one is asserted by a test in
`tests/test_video_recorder.py`:

  * ORDINARY USER CAPTURE, no latency request under ~40 ms and no forced
    quantum. The latency is fixed at the tool's own default, 100 ms;
    `MIN_LATENCY_MS` is the floor a test holds the argv against. No
    quantum argument and no environment override of any kind — the child
    INHERITS SPECTRA's environment verbatim and this module never
    constructs an env (which is also how it finds the user's PipeWire
    socket at all).
  * NEVER set a default, link, move or load anything. `ALLOWED_EXTERNAL_
    COMMANDS` (`pw-record` and `ffprobe`, nothing else) is enforced via
    `_assert_command_allowed()` at BOTH of this module's spawn sites — the
    capture in `_start_locked` and the probe in `ffprobe_json` — so a
    future edit that reaches for a graph control tool, a loopback or a
    metadata write is REFUSED at runtime, not merely kept out by review.
  * `--target snapcast.monitor` BY NAME, never by node id: ids change
    between boots, the name does not.
  * REFUSED RECONNECTION (River, 2026-12-07): `node.dont-reconnect = true`
    means that if the snapcast sink ever disappears, this capture STOPS.
    It must never be quietly re-linked onto whatever the default source
    happens to be — which on his box could be a microphone in the room.
    A capture that ends that way is an `interrupted` recording with a
    reason he can read, never a silently different recording.
  * A 2 HOUR CAP WITH AN AUTOMATIC STOP, and a stop if SPECTRA exits.
    Three independent belts, because a capture outliving the process that
    owns it is the one failure that writes to his disk unattended:
      1. `MAX_RECORDING_S` — an asyncio timer that stops the recording
         itself;
      2. `stop_for_shutdown()`, called from `spectra/app.py`'s lifespan
         after `yield`, beside `engine.stop()`;
      3. `PR_SET_PDEATHSIG` on the child, so even a crash of this process
         (no lifespan, no atexit) still ends the capture — plus an
         `atexit` hook as the synchronous last resort.
    And on the way back up, `recover_interrupted()` lands any manifest
    still saying `recording` back to `interrupted`, keeping its partial
    audio.
  * FILES IN SPECTRA'S OWN DATA DIR, PRUNED — `spectra/services/
    recordings_store.py` owns the layout, the manifest, the disk budget
    and the pruning; `storage/spectra/` is gitignored in full, so media
    can never reach this public repository.
  * ONE RECORDER AT A TIME — this module holds the one `Recorder`
    instance (`recorder`); a second Start is refused by name with the time
    the running one began.

A STOPPED CHILD IS KILLED BY ITS EXACT PID AND NOTHING ELSE. Never a
pattern match on an argv — `AGENTS.md`'s own rule, and here it would be
worse than usual: the live house has its own long-running readers of this
same monitor.

WHAT THE RECORDING RECORDS BESIDES SOUND
----------------------------------------
  * BOTH CLOCK PAIRS, wall and monotonic, read back to back at Start and
    again at Stop (`recordings_store.new_manifest`'s docstring says why,
    and what `clock_adjust_ms` means).
  * WHICH SONGS PLAYED, taken at Stop from the show log
    (`fire_history.load_show_log`) — zero new taps on anything.
  * WHETHER THE HOUSE WAS ACTUALLY MAKING A SOUND, from SPECTRA's own
    audio hub through `av_sync_audio_ref.AudioReference`, reused exactly
    as it is. Honest about not knowing: with no hub open the fraction is
    `null`, never `0.0`, because "SPECTRA was not driving the room" is a
    different fact from "the room was silent". A recording is NEVER
    refused for being silent — the check is a sentence on the page, so
    that the one thing he cannot tell from a waveform is told to him.

NOTHING HERE EVER TOUCHES A LIGHT, and no test in this repository runs
the real capture: every test injects a fake spawn. Order 18 (no Snapcast
reconfiguration) and order 35 (no live test) both hold by construction —
there is no code path in this module that writes to Snapcast, PipeWire or
any device.
"""
from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from spectra.services import recordings_store as store

logger = logging.getLogger(__name__)

#: The one external command this module runs.
CAPTURE_BINARY = "pw-record"
#: The house audio, by NAME (ids change between boots; the name does not).
CAPTURE_TARGET = "snapcast.monitor"
#: What the monitor itself runs (the plan's §1.2) and what the snapcast
#: streams are: 16-bit stereo. 48 kHz native — the hub's own 44.1 kHz is
#: a resample of this, not the other way round.
SAMPLE_RATE = 48000
CHANNELS = 2
SAMPLE_FORMAT = "s16"
#: The capture tool's OWN default latency, written out so it is visible and
#: pinned. Never lowered: River's floor is `MIN_LATENCY_MS`.
LATENCY = "100ms"
MIN_LATENCY_MS = 40.0
#: River, 2026-12-07: if the snapcast sink disappears, STOP — never let the
#: capture be re-linked onto the default source.
NODE_PROPERTIES = "{ node.dont-reconnect = true }"

#: River's limit ("never set a default, link, move or load anything"),
#: enforced at both of this module's spawn sites — not just documented in
#: prose. Nothing outside this set may ever be spawned, no matter how the
#: argv was built.
ALLOWED_EXTERNAL_COMMANDS = frozenset({CAPTURE_BINARY, "ffprobe"})

#: The 2 hour cap (River's limit). An automatic, clean stop.
MAX_RECORDING_S = 7200.0
#: How long a stop waits for the capture to finalise its file after the
#: first signal, before escalating.
STOP_GRACE_S = 10.0
#: How long STARTUP RECOVERY waits for an orphaned capture to confirm its
#: own exit after being signalled, before giving up and probing anyway.
#: Deliberately its OWN, much shorter constant than `STOP_GRACE_S`: this
#: runs on SPECTRA's own startup path, so every second here is a second
#: added to how long the room takes to come back after a deploy or a
#: crash. The trade is a probed duration that might be wrong in the rare
#: case the capture is still finalising its file, against a bounded delay
#: on every ordinary restart.
RECOVERY_ORPHAN_GRACE_S = 2.0
#: The poll interval within that grace period.
RECOVERY_ORPHAN_POLL_S = 0.1
#: How long Start waits to see whether the capture survived its own spawn.
#: A missing target or a missing PipeWire socket makes the tool exit
#: immediately, and that must be a REFUSAL at the press, not a recording
#: he finds empty an hour later.
SPAWN_SETTLE_S = 0.5
#: The house-audio watch's drain cadence. The reference ring holds 90 s, so
#: this cannot lose a frame; each frame is counted exactly once by its own
#: timestamp.
HOUSE_WATCH_POLL_S = 5.0
#: Below this, a frame of house audio counts as silence. A heuristic, named
#: here rather than buried: the reference's own floor is -90 dB and a room
#: playing music sits far above this.
HOUSE_SILENT_DB = -55.0
#: What `silent_fraction` must exceed before the page says the house was
#: silent for most of a recording (the plan's §6).
SILENT_RECORDING_FRACTION = 0.8

PR_SET_PDEATHSIG = 1


# ── refusals, each with the sentence the API hands on ───────────────────────

class RecorderError(Exception):
    """Base for a refusal that carries a sentence a person can act on."""

    status_code = 400
    reason_code = "recorder_error"


class RecorderBusy(RecorderError):
    status_code = 409
    reason_code = "already_recording"


class RecorderUnavailable(RecorderError):
    """The host cannot record right now — the capture tool is missing, or
    the house audio source is not there. Nothing was changed."""

    status_code = 503
    reason_code = "capture_unavailable"


class RecorderNoSpace(RecorderError):
    status_code = 507
    reason_code = "disk_budget"


class RecorderNotRecording(RecorderError):
    status_code = 409
    reason_code = "not_recording"


#: Why a recording ended before he asked it to, and the sentence the page
#: shows for it (the plan's §6 table).
INTERRUPT_SENTENCES = {
    "spectra_exit": ("This recording stopped early when Disco Lights shut down. "
                     "Clips filmed inside the recorded part can still be synced."),
    "spectra_restart": ("This recording stopped early when Disco Lights restarted. "
                        "Clips filmed inside the recorded part can still be synced."),
    "capture_stopped": ("This recording stopped early: the house audio source "
                        "went away, and the recorder is set never to follow it "
                        "onto a different source. Clips filmed inside the "
                        "recorded part can still be synced."),
}
DEFAULT_INTERRUPT_SENTENCE = ("This recording stopped early. Clips filmed inside "
                              "the recorded part can still be synced.")


def interrupted_sentence(manifest: dict) -> Optional[str]:
    """The page-facing sentence for a recording that ended on its own —
    `None` for one that ended the way he asked."""
    if (manifest or {}).get("state") != "interrupted":
        return None
    reason = (manifest or {}).get("interrupted_reason")
    return INTERRUPT_SENTENCES.get(reason, DEFAULT_INTERRUPT_SENTENCE)


def silent_sentence(manifest: dict) -> Optional[str]:
    """The plan's §6 silence sentence, or `None` — including when the
    fraction is unknown, which is NOT the same as silent."""
    fraction = ((manifest or {}).get("house_audio") or {}).get("silent_fraction")
    if not isinstance(fraction, (int, float)):
        return None
    if fraction <= SILENT_RECORDING_FRACTION:
        return None
    return ("The house was silent for most of this recording; a clip filmed "
            "then cannot be synced.")


# ── the argv ────────────────────────────────────────────────────────────────

def capture_argv(out_path) -> list[str]:
    """THE one command line, in one place, so the test that holds it to
    River's limits and the code that runs it can never drift apart."""
    return [
        CAPTURE_BINARY,
        "--target", CAPTURE_TARGET,
        "--rate", str(SAMPLE_RATE),
        "--channels", str(CHANNELS),
        "--format", SAMPLE_FORMAT,
        "--latency", LATENCY,
        "-P", NODE_PROPERTIES,
        str(out_path),
    ]


def _assert_command_allowed(program: Optional[str]) -> None:
    """River's limit, enforced rather than merely documented: refuse to
    spawn anything whose program name is not on `ALLOWED_EXTERNAL_COMMANDS`,
    even if a future edit to the argv builder reaches for a graph-control
    tool."""
    if program not in ALLOWED_EXTERNAL_COMMANDS:
        raise RecorderUnavailable(
            f"Refused to run `{program}`: it is not one of the commands "
            f"this recorder is allowed to run "
            f"({', '.join(sorted(ALLOWED_EXTERNAL_COMMANDS))}). Nothing was "
            f"changed.")


def latency_ms(latency: str = LATENCY) -> float:
    """Parse the latency request back into milliseconds, so a test can hold
    it against River's floor rather than trusting the string."""
    text = latency.strip().lower()
    if text.endswith("ms"):
        return float(text[:-2])
    if text.endswith("us"):
        return float(text[:-2]) / 1000.0
    if text.endswith("s"):
        return float(text[:-1]) * 1000.0
    # A bare number is a request in samples at the graph rate, which this
    # module never issues — reported as 0 so a test refuses it outright.
    return 0.0


def _pdeathsig() -> None:
    """Ask the kernel to signal the child if THIS process dies — the belt
    under a crash, where neither the lifespan stop nor `atexit` runs. Best
    effort by design: a kernel without it leaves the other two belts."""
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGINT, 0, 0, 0)
    except Exception:                                      # noqa: BLE001
        pass


# ── the house-audio watch ───────────────────────────────────────────────────

class HouseAudioWatch:
    """"Was the house actually making a sound while this recorded?" — read
    off SPECTRA's own audio hub through `av_sync_audio_ref.AudioReference`,
    unchanged, one frame counted exactly once by its own timestamp.

    It NEVER gates a recording. With no hub open (SPECTRA not driving the
    room, or the house quiet long enough for the stream to close) the
    answer is `null` with a stated reason — "I do not know" rather than a
    confident zero."""

    def __init__(self, *, reference=None, clock: Callable[[], float] = time.monotonic,
                 poll_s: float = HOUSE_WATCH_POLL_S) -> None:
        self._reference = reference
        self._clock = clock
        self._poll_s = poll_s
        self._task: Optional[asyncio.Task] = None
        self._last_t: Optional[float] = None
        self.frames = 0
        self.silent_frames = 0
        self.available = False
        self.reason: Optional[str] = None

    def _make_reference(self):
        if self._reference is not None:
            return self._reference
        from spectra.services.av_sync_audio_ref import AudioReference
        self._reference = AudioReference()
        return self._reference

    async def start(self) -> bool:
        reference = self._make_reference()
        started = False
        try:
            started = bool(reference.start())
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not start the house-audio watch")
            started = False
        self.available = started
        if not started:
            try:
                self.reason = reference.unavailable_reason()
            except Exception:                              # noqa: BLE001
                self.reason = "the house-audio reference could not be started"
            return False
        self._task = asyncio.create_task(self._pump(), name="spectra-recorder-house-audio")
        return True

    async def _pump(self) -> None:
        while True:
            await asyncio.sleep(self._poll_s)
            try:
                self.drain()
            except Exception:                              # noqa: BLE001
                logger.exception("recorder: house-audio watch drain failed")

    def drain(self) -> None:
        if self._reference is None:
            return
        series = self._reference.series()
        times = getattr(series, "t", None)
        values = getattr(series, "v", None)
        if times is None or values is None:
            return
        for t, v in zip(list(times), list(values)):
            t = float(t)
            if self._last_t is not None and t <= self._last_t:
                continue
            self._last_t = t
            self.frames += 1
            if float(v) < HOUSE_SILENT_DB:
                self.silent_frames += 1

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        try:
            self.drain()
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: final house-audio drain failed")
        if self._reference is not None:
            try:
                await self._reference.stop()
            except Exception:                              # noqa: BLE001
                logger.exception("recorder: could not stop the house-audio watch")

    def summary(self) -> dict:
        fraction = (round(self.silent_frames / self.frames, 4)
                    if self.frames else None)
        return {
            "hub_available": bool(self.available),
            "hub_frames_seen": self.frames,
            "silent_fraction": fraction,
            "reason": self.reason,
        }


# ── the songs that played ───────────────────────────────────────────────────

def songs_in_window(started_wall_s: float, stopped_wall_s: float,
                    load_show_log=None) -> list[dict]:
    """Which songs played inside the recording, read from the show log —
    one entry per uri with the first and last moment it was seen. No new
    tap on anything: the show log is already written on every scene,
    response, colour-set and trigger fire (`fire_history.py`).

    The bounds are the show log's own `wall_ms`, i.e. when SPECTRA fired
    something while that song was playing — NOT the song's own start and
    end, which this log does not record. Named here so nobody later reads
    `first_wall_ms` as a track boundary."""
    if load_show_log is None:
        from spectra.services.fire_history import load_show_log as loader
        load_show_log = loader
    start_ms = int(started_wall_s * 1000.0)
    stop_ms = int(stopped_wall_s * 1000.0)
    try:
        entries = load_show_log(since_ms=start_ms)
    except Exception:                                      # noqa: BLE001
        logger.exception("recorder: could not read the show log")
        return []
    out: dict[str, dict] = {}
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        uri = entry.get("uri")
        wall_ms = entry.get("wall_ms")
        if not uri or not isinstance(wall_ms, (int, float)):
            continue
        if wall_ms < start_ms or wall_ms > stop_ms:
            continue
        wall_ms = int(wall_ms)
        seen = out.get(uri)
        if seen is None:
            out[uri] = {"uri": uri, "first_wall_ms": wall_ms,
                        "last_wall_ms": wall_ms, "events": 1}
        else:
            seen["first_wall_ms"] = min(seen["first_wall_ms"], wall_ms)
            seen["last_wall_ms"] = max(seen["last_wall_ms"], wall_ms)
            seen["events"] += 1
    return sorted(out.values(), key=lambda s: s["first_wall_ms"])


# ── probing the recorded audio ──────────────────────────────────────────────

def _ffprobe_argv(path) -> list[str]:
    """THE one command line for a probe, in one place, same reason as
    `capture_argv()` — so the allowlist check holds this to the same
    seam the test for `capture_argv()` holds the capture to."""
    return ["ffprobe", "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path)]


async def ffprobe_json(path, *, spawn=None, timeout_s: float = 30.0
                      ) -> tuple[Optional[dict], Optional[str]]:
    """One `ffprobe -print_format json` read, shared by the audio probe and
    the uploaded-video gate. Returns `(data, None)` or `(None, reason)` —
    a missing or failing probe is a STATED reason, never an exception that
    reaches a press."""
    if spawn is None:
        if shutil.which("ffprobe") is None:
            return None, "ffprobe is not installed on this host"
        spawn = asyncio.create_subprocess_exec
    argv = _ffprobe_argv(path)
    try:
        _assert_command_allowed(argv[0] if argv else None)
    except RecorderUnavailable as exc:
        return None, str(exc)
    proc = None
    try:
        proc = await spawn(*argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        if getattr(proc, "returncode", 0) not in (0, None):
            first = (stderr or b"").decode("utf-8", "replace").strip().splitlines()
            return None, (first[0][:200] if first else
                          f"ffprobe exited {proc.returncode}")
        data = json.loads((stdout or b"").decode("utf-8", "replace"))
    except asyncio.TimeoutError as exc:
        if proc is not None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            except Exception:                              # noqa: BLE001
                pass
            try:
                await proc.wait()
            except Exception:                              # noqa: BLE001
                pass
        return None, f"ffprobe could not read the file ({exc})"
    except Exception as exc:                               # noqa: BLE001
        return None, f"ffprobe could not read the file ({exc})"
    return (data if isinstance(data, dict) else None,
            None if isinstance(data, dict) else "ffprobe gave no readable answer")


async def probe_video(path, *, spawn=None, timeout_s: float = 30.0) -> dict:
    """THE UPLOADED FILE'S GATE (§5.2): it must have a PICTURE and it must
    have the phone's own SOUND — the sound is the whole of what the match
    uses, so a silent clip can never be synced and must be refused at the
    upload rather than failing a job later. `creation_time` is read while
    we are here: wave 3 passes it to the package as a hint about where in
    the house recording to look."""
    data, reason = await ffprobe_json(path, spawn=spawn, timeout_s=timeout_s)
    out: dict[str, Any] = {"has_video": False, "has_audio": False,
                           "duration_s": None, "width": None, "height": None,
                           "creation_time": None, "reason": reason}
    try:
        out["bytes"] = int(os.path.getsize(path))
    except OSError:
        out["bytes"] = 0
    if data is None:
        return out
    for stream in data.get("streams") or []:
        if not isinstance(stream, dict):
            continue
        kind = stream.get("codec_type")
        if kind == "video" and not out["has_video"]:
            out["has_video"] = True
            out["width"] = stream.get("width")
            out["height"] = stream.get("height")
            out["video_codec"] = stream.get("codec_name")
        elif kind == "audio" and not out["has_audio"]:
            out["has_audio"] = True
            out["audio_codec"] = stream.get("codec_name")
    fmt = data.get("format") or {}
    try:
        out["duration_s"] = (round(float(fmt.get("duration")), 3)
                             if fmt.get("duration") is not None else None)
    except (TypeError, ValueError):
        out["duration_s"] = None
    tags = fmt.get("tags") or {}
    if isinstance(tags, dict):
        out["creation_time"] = tags.get("creation_time")
    return out


async def probe_audio(path, *, spawn=None, timeout_s: float = 20.0) -> dict:
    """What actually landed on disk: bytes always, and the stream's own
    facts when `ffprobe` is on the host. A missing or failing probe is NOT
    an error — the recording is still a recording, and the duration simply
    stays unknown."""
    out: dict[str, Any] = {"bytes": 0, "duration_s": None, "rate": None,
                           "channels": None, "format": None}
    try:
        out["bytes"] = int(os.path.getsize(path))
    except OSError:
        return out
    data, reason = await ffprobe_json(path, spawn=spawn, timeout_s=timeout_s)
    if data is None:
        out["probe_reason"] = reason
        return out
    streams = [s for s in (data.get("streams") or [])
               if isinstance(s, dict) and s.get("codec_type") == "audio"]
    if streams:
        first = streams[0]
        try:
            out["rate"] = int(first.get("sample_rate")) if first.get("sample_rate") else None
        except (TypeError, ValueError):
            out["rate"] = None
        channels = first.get("channels")
        out["channels"] = int(channels) if isinstance(channels, int) else None
        out["format"] = first.get("codec_name")
    duration = (data.get("format") or {}).get("duration")
    try:
        out["duration_s"] = round(float(duration), 3) if duration is not None else None
    except (TypeError, ValueError):
        out["duration_s"] = None
    return out


# ── the one recorder ────────────────────────────────────────────────────────

@dataclass
class RecorderDeps:
    """Every seam the recorder touches, all swappable — `TvFeedDeps`'s own
    shape. The production defaults are resolved lazily inside the methods,
    so importing this module pulls in no audio, no subprocess and no hub."""

    spawn: Optional[Callable[..., Any]] = None
    which: Callable[[str], Optional[str]] = shutil.which
    wall_clock: Callable[[], float] = time.time
    mono_clock: Callable[[], float] = time.monotonic
    #: The settle wait after a spawn. SEPARATE from `cap_sleep` on
    #: purpose: a test that wants the 2 hour cap to fire immediately must
    #: not also collapse the settle wait, which is what decides whether a
    #: capture survived its own spawn.
    sleep: Callable[[float], Any] = field(default=asyncio.sleep)
    cap_sleep: Callable[[float], Any] = field(default=asyncio.sleep)
    house_watch_factory: Optional[Callable[[], HouseAudioWatch]] = None
    probe: Optional[Callable[..., Any]] = None
    load_show_log: Optional[Callable[..., Any]] = None


class Recorder:
    """ONE recorder at a time, holding at most one capture child."""

    def __init__(self, deps: Optional[RecorderDeps] = None) -> None:
        self.deps = deps or RecorderDeps()
        self._lock = asyncio.Lock()
        self._proc = None
        self._rec_id: Optional[str] = None
        self._cap_task: Optional[asyncio.Task] = None
        self._watch_task: Optional[asyncio.Task] = None
        self._house: Optional[HouseAudioWatch] = None
        self._stopping = False

    # ── state ───────────────────────────────────────────────────────────
    @property
    def recording_id(self) -> Optional[str]:
        return self._rec_id

    @property
    def running(self) -> bool:
        return self._rec_id is not None and self._proc is not None

    def reset_for_tests(self) -> None:
        self._proc = None
        self._rec_id = None
        self._cap_task = None
        self._watch_task = None
        self._house = None
        self._stopping = False
        self._lock = asyncio.Lock()

    def status(self) -> dict:
        """What the page's status card reads. Cheap: one manifest read."""
        from spectra.services import recordings_store as st

        settings = st.load_settings()
        current = None
        if self._rec_id is not None:
            manifest = st.read_manifest(self._rec_id) or {}
            started = manifest.get("started_wall_s")
            elapsed = None
            if isinstance(started, (int, float)):
                elapsed = max(0.0, self.deps.wall_clock() - float(started))
            audio_bytes = 0
            try:
                audio_bytes = int(os.path.getsize(st.audio_path(self._rec_id)))
            except (OSError, ValueError):
                audio_bytes = 0
            current = {
                "id": self._rec_id,
                "state": manifest.get("state"),
                "started_wall_s": started,
                "elapsed_s": None if elapsed is None else round(elapsed, 1),
                "max_s": MAX_RECORDING_S,
                "audio_bytes": audio_bytes,
                "rate": SAMPLE_RATE,
                "channels": CHANNELS,
                "format": SAMPLE_FORMAT,
                "house_audio": (self._house.summary() if self._house
                                else {"hub_available": False, "hub_frames_seen": 0,
                                      "silent_fraction": None, "reason": None}),
            }
        return {
            "recording": current,
            "tools": {
                "capture_binary": CAPTURE_BINARY,
                "capture_available": self.deps.which(CAPTURE_BINARY) is not None,
                "ffprobe_available": self.deps.which("ffprobe") is not None,
            },
            "disk": st.disk_state(settings),
            "settings": settings.as_dict(),
        }

    # ── start ───────────────────────────────────────────────────────────
    async def start(self) -> dict:
        async with self._lock:
            return await self._start_locked()

    async def _start_locked(self) -> dict:
        from spectra.services import recordings_store as st

        if self._rec_id is not None:
            manifest = st.read_manifest(self._rec_id) or {}
            started = manifest.get("started_wall_s")
            when = (time.strftime("%H:%M", time.localtime(started))
                    if isinstance(started, (int, float)) else "earlier")
            raise RecorderBusy(f"A recording is already running since {when}; "
                               f"stop it first.")
        if self.deps.which(CAPTURE_BINARY) is None:
            raise RecorderUnavailable(
                f"The house-audio recorder is not available on this host: "
                f"`{CAPTURE_BINARY}` is not installed. Nothing was changed.")

        settings = st.load_settings()
        report = st.prune(settings=settings)
        if report.over_budget:
            raise RecorderNoSpace(
                f"Recordings are over their "
                f"{settings.recordings_budget_gb:g} GB budget and the oldest "
                f"could not be removed; free space or raise the budget in "
                f"Settings.")

        rec_id = st.new_id(self.deps.wall_clock())
        directory = st.dir_for(rec_id)
        (directory / st.UPLOADS_DIR).mkdir(parents=True, exist_ok=True)
        out_path = st.audio_path(rec_id)
        argv = capture_argv(out_path)
        try:
            _assert_command_allowed(argv[0] if argv else None)
        except RecorderUnavailable:
            self._cleanup_failed_start(rec_id)
            raise

        requested_wall_s = self.deps.wall_clock()
        log_path = st.capture_log_path(rec_id)
        spawn = self.deps.spawn or asyncio.create_subprocess_exec
        log_handle = None
        try:
            log_handle = open(log_path, "wb")
            # NO env= ANYWHERE: the child inherits SPECTRA's environment
            # verbatim. That is both how it finds the user's PipeWire
            # socket and how this module keeps its promise never to
            # override a graph setting. stderr goes to the recording's own
            # log file rather than a pipe nobody drains.
            started_wall_s = self.deps.wall_clock()
            started_mono_s = self.deps.mono_clock()
            proc = await spawn(*argv, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=log_handle,
                               preexec_fn=_pdeathsig)
        except FileNotFoundError as exc:
            if log_handle is not None:
                log_handle.close()
            self._cleanup_failed_start(rec_id)
            raise RecorderUnavailable(
                f"The house-audio recorder could not start: `{CAPTURE_BINARY}` "
                f"is not installed. Nothing was changed.") from exc
        except Exception as exc:                           # noqa: BLE001
            if log_handle is not None:
                log_handle.close()
            self._cleanup_failed_start(rec_id)
            raise RecorderUnavailable(
                f"The house-audio recorder could not start: {exc}. Nothing "
                f"was changed.") from exc
        finally:
            if log_handle is not None:
                log_handle.close()

        manifest = st.new_manifest(
            rec_id, started_wall_s=started_wall_s, started_mono_s=started_mono_s,
            argv=argv, pid=getattr(proc, "pid", None),
            requested_wall_s=requested_wall_s)
        manifest["audio"]["rate"] = SAMPLE_RATE
        manifest["audio"]["channels"] = CHANNELS
        manifest["audio"]["format"] = SAMPLE_FORMAT
        st.write_manifest(rec_id, manifest)

        # DID IT SURVIVE ITS OWN SPAWN? A missing target or a missing
        # PipeWire socket exits the tool immediately, and he must learn
        # that at the press rather than from an empty file an hour later.
        await self.deps.sleep(SPAWN_SETTLE_S)
        if getattr(proc, "returncode", None) is not None:
            detail = _first_log_line(log_path)
            self._cleanup_failed_start(rec_id)
            raise RecorderUnavailable(
                f"The house audio could not be recorded: the recorder stopped "
                f"immediately" + (f" — {detail}" if detail else "") +
                f". Is `{CAPTURE_TARGET}` playing? Nothing was changed.")

        self._proc = proc
        self._rec_id = rec_id
        self._stopping = False
        self._house = (self.deps.house_watch_factory or HouseAudioWatch)()
        await self._house.start()
        manifest["house_audio"] = self._house.summary()
        st.write_manifest(rec_id, manifest)

        self._cap_task = asyncio.create_task(self._run_cap(rec_id),
                                             name="spectra-recorder-cap")
        self._watch_task = asyncio.create_task(self._watch_child(rec_id, proc),
                                               name="spectra-recorder-child")
        _register_atexit(self)
        logger.info("recorder: recording %s started (pid %s)", rec_id,
                    getattr(proc, "pid", None))
        return st.read_manifest(rec_id) or manifest

    def _cleanup_failed_start(self, rec_id: str) -> None:
        """A recording that never began leaves nothing behind — not even an
        empty directory for the list to show him."""
        from spectra.services import recordings_store as st
        try:
            st.delete(rec_id)
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not clean up %s", rec_id)

    # ── the 2 hour cap ──────────────────────────────────────────────────
    async def _run_cap(self, rec_id: str) -> None:
        try:
            await self.deps.cap_sleep(MAX_RECORDING_S)
        except asyncio.CancelledError:
            return
        if self._rec_id != rec_id:
            return
        logger.warning("recorder: recording %s hit the %.0f s cap — stopping",
                       rec_id, MAX_RECORDING_S)
        try:
            await self.stop(stopped_by="cap")
        except RecorderNotRecording:
            pass
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: the cap stop failed for %s", rec_id)

    # ── the capture ending on its own ───────────────────────────────────
    async def _watch_child(self, rec_id: str, proc) -> None:
        """The capture is started with reconnection REFUSED, so the sink
        going away ends it. That is an `interrupted` recording with a
        reason, never a quiet re-link onto a different source."""
        try:
            await proc.wait()
        except asyncio.CancelledError:
            return
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not wait on the capture for %s", rec_id)
            return
        if self._stopping or self._rec_id != rec_id:
            return
        logger.warning("recorder: the capture for %s ended on its own (rc=%s)",
                       rec_id, getattr(proc, "returncode", None))
        try:
            await self._finish(rec_id, state="interrupted",
                               interrupted_reason="capture_stopped",
                               audio_complete=False, signalled=False)
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not finish %s after an early stop",
                             rec_id)

    # ── stop ────────────────────────────────────────────────────────────
    async def stop(self, *, stopped_by: str = "press") -> dict:
        async with self._lock:
            if self._rec_id is None:
                raise RecorderNotRecording("No recording is running.")
            rec_id = self._rec_id
            state = "stopped" if stopped_by in ("press", "cap") else "interrupted"
            reason = None if state == "stopped" else stopped_by
            return await self._finish(rec_id, state=state,
                                      interrupted_reason=reason,
                                      audio_complete=True, signalled=True,
                                      stopped_by=stopped_by)

    async def stop_for_shutdown(self) -> Optional[dict]:
        """Called from `spectra/app.py`'s lifespan after `yield`. A capture
        must never outlive the process that owns it (River's limit). Never
        raises — a shutdown path has nowhere to report to."""
        if self._rec_id is None:
            return None
        try:
            return await self.stop(stopped_by="spectra_exit")
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not stop the capture at shutdown")
            return None

    async def _finish(self, rec_id: str, *, state: str,
                      interrupted_reason: Optional[str],
                      audio_complete: bool, signalled: bool,
                      stopped_by: Optional[str] = None) -> dict:
        from spectra.services import recordings_store as st

        self._stopping = True
        proc, self._proc = self._proc, None
        self._rec_id = None
        current = asyncio.current_task()
        for task in (self._cap_task, self._watch_task):
            if task is not None and task is not current:
                task.cancel()
        self._cap_task = None
        self._watch_task = None

        if signalled and proc is not None:
            await _signal_and_wait(proc)

        stopped_wall_s = self.deps.wall_clock()
        stopped_mono_s = self.deps.mono_clock()

        house = self._house
        self._house = None
        if house is not None:
            await house.stop()

        manifest = st.read_manifest(rec_id) or {}
        manifest["state"] = state
        manifest["stopped_wall_s"] = stopped_wall_s
        manifest["stopped_mono_s"] = stopped_mono_s
        manifest["stopped_by"] = stopped_by or interrupted_reason
        manifest["interrupted_reason"] = interrupted_reason
        started_wall = manifest.get("started_wall_s")
        started_mono = manifest.get("started_mono_s")
        if isinstance(started_wall, (int, float)) and isinstance(started_mono, (int, float)):
            manifest["clock_adjust_ms"] = round(
                ((stopped_wall_s - stopped_mono_s)
                 - (float(started_wall) - float(started_mono))) * 1000.0, 3)
            manifest["songs"] = songs_in_window(
                float(started_wall), stopped_wall_s,
                load_show_log=self.deps.load_show_log)
        if house is not None:
            manifest["house_audio"] = house.summary()
        probe = self.deps.probe or probe_audio
        try:
            probed = await probe(st.audio_path(rec_id))
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not probe %s", rec_id)
            probed = {}
        audio = manifest.setdefault("audio", {})
        audio["path"] = st.AUDIO_NAME
        audio["complete"] = bool(audio_complete)
        for key in ("bytes", "duration_s", "rate", "channels", "format",
                    "probe_reason"):
            if key in probed and probed[key] is not None:
                audio[key] = probed[key]
        st.write_manifest(rec_id, manifest)
        self._stopping = False
        logger.info("recorder: recording %s %s (%s)", rec_id, state,
                    stopped_by or interrupted_reason)
        return manifest


async def _signal_and_wait(proc) -> None:
    """Stop the capture BY ITS EXACT PID, never by a pattern on an argv
    (`AGENTS.md`). SIGINT first: the capture tool finalises its file on
    SIGINT, so an interrupt is what makes the recording playable. Then
    SIGTERM, then SIGKILL — each only if the one before it was ignored."""
    if getattr(proc, "returncode", None) is not None:
        return
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            return
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not signal the capture")
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout=STOP_GRACE_S)
            return
        except asyncio.TimeoutError:
            logger.warning("recorder: the capture ignored %s — escalating",
                           getattr(sig, "name", sig))
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not wait on the capture")
            return


def _first_log_line(path) -> Optional[str]:
    try:
        text = open(path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:200]
    return None


# ── startup recovery ────────────────────────────────────────────────────────

def _is_our_capture(pid: int, rec_id: str) -> bool:
    """Is this pid STILL the capture that recording started? Read from
    `/proc/<pid>/cmdline` and matched on BOTH the capture binary and the
    recording's own id, because a pid is reused and because the live house
    has its own long-running readers of this same monitor. Nothing is ever
    signalled on a weaker match than this."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            parts = fh.read().split(b"\0")
    except OSError:
        return False
    argv = [p.decode("utf-8", "replace") for p in parts if p]
    if not argv:
        return False
    joined = " ".join(argv)
    return CAPTURE_BINARY in os.path.basename(argv[0]) and rec_id in joined


async def _wait_for_orphan_exit(pid: int, rec_id: str, *, grace_s: float,
                                sleep: Callable[[float], Any] = asyncio.sleep,
                                poll_s: float = RECOVERY_ORPHAN_POLL_S) -> bool:
    """Poll `/proc` for the orphan's own exit after it has been signalled —
    it is NOT a child of this process, so `os.waitpid` cannot be used on
    it. Stops as soon as the pid is gone OR has been reused by something
    that is no longer this recording's own capture (the same identity
    check the kill itself was gated on), so a reused pid ends the wait
    rather than extending it. Bounded by `grace_s`: a capture that
    outlives it must not block startup, so this gives up and reports the
    exit as unconfirmed rather than waiting longer."""
    elapsed = 0.0
    while True:
        if not _is_our_capture(pid, rec_id):
            return True
        if elapsed >= grace_s:
            return False
        await sleep(poll_s)
        elapsed += poll_s


async def recover_interrupted(*, probe=None, sleep=None) -> list[dict]:
    """THE COLD-START ENTRY POINT, called from `spectra/app.py`'s lifespan.

    A manifest still saying `recording` is proof the process that owned it
    died: nothing is managing that capture any more. Each one is landed to
    `interrupted` with its partial audio KEPT and probed — he filmed
    something during it, and the recorded part is still usable.

    An ORPHANED capture still alive from the dead process is stopped
    first, by its exact pid and only after `/proc` confirms it is that
    recording's own capture. Never a pattern match on an argv. Its actual
    exit is then polled for (`_wait_for_orphan_exit`), bounded by the
    short, startup-sensitive `RECOVERY_ORPHAN_GRACE_S` — SIGINT is what
    makes `pw-record` finalise its file, so probing before that can read
    a truncated trailer. A capture that outlives the grace does not block
    startup: the probe still runs, but `orphan_exit_confirmed` on the
    manifest says the duration it found should not be trusted the way a
    confirmed one would be.

    A no-op with nothing on disk, which is every ordinary start."""
    from spectra.services import recordings_store as st

    landed = []
    for manifest in st.list_manifests():
        if manifest.get("state") != "recording":
            continue
        rec_id = manifest.get("id")
        if not st.valid_id(rec_id):
            continue
        pid = (manifest.get("capture") or {}).get("pid")
        orphan_stopped = False
        orphan_exit_confirmed = None
        if isinstance(pid, int) and pid > 0 and _is_our_capture(pid, rec_id):
            try:
                os.kill(pid, signal.SIGINT)
                orphan_stopped = True
                logger.warning("recorder: stopped the orphaned capture %s "
                               "(pid %d) left by a dead process", rec_id, pid)
            except OSError:
                logger.exception("recorder: could not stop the orphaned "
                                 "capture for %s", rec_id)
            if orphan_stopped:
                orphan_exit_confirmed = await _wait_for_orphan_exit(
                    pid, rec_id, grace_s=RECOVERY_ORPHAN_GRACE_S,
                    sleep=sleep or asyncio.sleep)
                if not orphan_exit_confirmed:
                    logger.warning(
                        "recorder: the orphaned capture %s (pid %d) did not "
                        "confirm its exit within %.1fs — probing anyway",
                        rec_id, pid, RECOVERY_ORPHAN_GRACE_S)
        manifest["state"] = "interrupted"
        manifest["interrupted_reason"] = "spectra_restart"
        manifest["stopped_by"] = "spectra_restart"
        manifest["orphan_capture_stopped"] = orphan_stopped
        manifest["orphan_exit_confirmed"] = orphan_exit_confirmed
        if manifest.get("stopped_wall_s") is None:
            manifest["stopped_wall_s"] = time.time()
        try:
            probed = await (probe or probe_audio)(st.audio_path(rec_id))
        except Exception:                                  # noqa: BLE001
            logger.exception("recorder: could not probe the partial %s", rec_id)
            probed = {}
        audio = manifest.setdefault("audio", {})
        audio["complete"] = False
        for key in ("bytes", "duration_s", "rate", "channels", "format",
                    "probe_reason"):
            if key in probed and probed[key] is not None:
                audio[key] = probed[key]
        st.write_manifest(rec_id, manifest)
        landed.append(manifest)
    return landed


# ── the one instance ────────────────────────────────────────────────────────

recorder = Recorder()

_atexit_registered = False


def _register_atexit(instance: "Recorder") -> None:
    """The synchronous last resort: a process leaving without its lifespan
    (a bare `sys.exit` in a script, a non-ASGI entry) still ends the
    capture. Registered once, on the first Start, so merely importing this
    module installs nothing."""
    global _atexit_registered
    if _atexit_registered:
        return
    _atexit_registered = True

    def _stop_at_exit() -> None:
        proc = getattr(instance, "_proc", None)
        pid = getattr(proc, "pid", None)
        if proc is None or pid is None:
            return
        if getattr(proc, "returncode", None) is not None:
            return
        try:
            os.kill(int(pid), signal.SIGINT)
        except Exception:                                  # noqa: BLE001
            pass

    atexit.register(_stop_at_exit)
