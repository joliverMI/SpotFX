"""THE SPEAKER CLOCK — the player's own position, plus every delay between
it and his ears, each one applied the moment it changes (the Admiral's
plan, 2026-12-01, item 3; study `data/spotify-visual-timing/report.md`).

READ `docs/SPECTRA_TIMING_CONVENTIONS.md` BEFORE TOUCHING ANY SIGN HERE.
Two families with opposite conventions for "earlier" meet in this file, and
getting one backwards is this fleet's single most repeated failure.

    show_position_ms = player_position_ms          (player_clock.py)
                     - source_bias_ms              (calibrated, see below)
                     + shape_offset_ms             (the xcorr lock, LEAD)
                     - path_delay_delta_ms         (OFFSET-like, this file)

    show_clock_ms    = show_position_ms + av_sync_lead_ms
                       (spectra/services/engine.py, the ONE application
                        point, through av_sync_lead.show_clock_ms)

WHY A DELTA AND NOT THE ABSOLUTE DELAY — the one idea in this file
------------------------------------------------------------------
The study's own conclusion: "constants calibrate out, drift does not, and
everything that drifts is already instrumented."

The absolute delay from the player's reported position to the Effects
Host's ear is about 2.1-2.3 s, and we can compose it from published
numbers. But the trigger marks SPECTRA fires against do NOT live in true
song time — they live in the frame of each song's own stored audio shape,
which was captured at the ear and labelled with the player's position at
capture, so every song carries its own constant offset between the two
frames. That per-song constant is what the xcorr lock measures (measured
live the same day: `shape_offset_ms` -920 ms on one song while the
composed path delay was 2 232 ms — the two are not the same quantity and
one can never be substituted for the other).

So the lock stays, and this module does the one thing the lock cannot:
it applies the CHANGE in the path delay the moment it happens, instead of
waiting for the lock's own slow chase (the mismatch monitor's 2 s interval
x 3 confirms, at most 2 recoveries per play — the follow-up
`known_buffer.py` named and deliberately left undone). The reference is
re-based the instant the lock moves, so the lock's own correction and this
delta can never correct the same milliseconds twice. That is the
DOUBLE-CORRECTION objection ratified on 2026-09-17 ("on a locked song
every drain would then be corrected twice for as long as the lock chases
it") answered by construction rather than by refusing to apply anything:
the delta measures only drift the lock has not yet spoken about.

Two references, because the authority differs:

  LOCK PRESENT     reference = the path delay at the moment the lock last
                   changed (or the song loaded). The lock is the absolute
                   authority; this adds only what it has not chased.
  NO LOCK          reference = the CALIBRATED path delay (persisted). The
                   calibration is the absolute authority; the delta is
                   drift since it was taken. This is the same shape
                   `known_buffer.compensation_ms()` already applies today,
                   widened from River's term alone to the whole chain.

THE TERMS, AND WHICH ONES ARE APPLIED
--------------------------------------
    river_ms                 `effects_fire_later_by_ms`, the governor's
                             held delay + kernel pipe + parec buffer.
                             APPLIED. Published and already mirrored
                             (known_buffer.py); its own doc states the
                             scope, and it is the one term that drifts
                             (median 929 ms, 141 ms peak-to-peak inside a
                             single song, 3 epochs in 7 days).
    snapserver_buffer_ms     the Spotify stream's `buffer` (1000).
                             APPLIED, and READ LIVE from snapserver
                             rather than hardcoded — it is a constant only
                             until he changes it, and a constant that
                             silently disagrees with the room is worse
                             than one that is read.
    effects_host_latency_ms  the "Effects Host" snapclient's own latency
                             (150). APPLIED, read live, same reasoning.
    sink_latency_ms          the player's own output-sink latency.
                             **MEASURED AND REPORTED, NOT APPLIED** — see
                             THE SINK below. This is a deliberate,
                             measured departure from the plan's item 3
                             list and it is stated as one.

A missing APPLIED term means the total is unknown, and an unknown total
applies NOTHING (the delta holds at 0) rather than guessing. The named
constants are never substituted for a failed read: a guess that looks like
a measurement is the thing this whole feature exists to remove.

THE SINK — WHY THE PLAN'S "ONE UN-INSTRUMENTED DELAY" IS NOT A DELAY
---------------------------------------------------------------------
The plan named the player's PulseAudio sink latency as the one
un-instrumented delay between MPRIS position and the governor, measured
24-164 ms and wandering. It is instrumented now, and the instrument says
it must not be added. Measured on his live box, 2026-12-01, one song,
3 303 paired samples:

    sink latency           SD 56.4 ms (a ~200 ms peak-to-peak sawtooth,
                           0-199 ms, against a configured 200 ms)
    MPRIS position residual SD 0.19 ms
    correlation of the two  -0.021   (slope -0.0001 ms per ms)

`spotify-out` is a NULL sink: it renders on its own timer at real time and
its reported latency is how far AHEAD the player has written, not how late
the audio is. His player reports Position from the audio clock, so Position
already corresponds to what the sink is rendering — which is exactly what
the monitor hands the governor. Adding the sink latency would inject that
whole 200 ms sawtooth into the show clock as pure error, an order of
magnitude worse than the budget this feature is aiming at.

The reading is kept, surfaced on the diagnostics with its correlation, and
not applied. If that is ever to change it should change on a measurement,
not on a reading of this docstring.

THE SOURCE BIAS — WHY SUBSTITUTING A BETTER CLOCK NEEDS A CALIBRATION
----------------------------------------------------------------------
The Web API position this replaces is biased EARLY: `progress_ms` is
measured at Spotify's server and stamped after the HTTP response came back
(`api/spotify_client.py`'s `t_fetched`), so interpolation runs behind by
about one network hop. MPRIS has no hop. Substituting it therefore makes
the clock read FURTHER ALONG by that bias and would fire his whole room
that much earlier — an unmeasured change to a calibrated room.

So the bias is MEASURED (both numbers are readable at the same instant)
and subtracted back out: `source_bias_ms` is its calibrated mean. The day
this goes live the clock is where it already was, and what is gained is the
precision (0.19-0.51 ms residual instead of up-to-5 s extrapolation) and
the boundary (within 50 ms instead of 1.6-24 s later — both measured).

THE APPLY GATE — nothing reaches the show without a calibration
----------------------------------------------------------------
`compose()` returns a position ONLY when all of:

  * `speaker_clock_apply` is on (his switch, default OFF);
  * a stored calibration exists (there is no default bias, and a guessed
    one would move his room by an unmeasured amount);
  * `player_clock.position_ms()` is fresh;
  * the player is on the TARGET DEVICE (`bridge.device_name()` matches
    the container's own `DEVICE_NAME`) — if he casts elsewhere, MPRIS on
    this box is silent or stale and must not be believed (the study's own
    named risk);
  * the player's own `mpris:trackid` MATCHES the track the Web API has
    told the bridge about. Across a blended boundary the player moves
    first, so for those few hundred milliseconds this is shut on purpose:
    the new song's position applied to the old song's marks is far worse
    than a slightly stale clock.

Any of those failing returns None and the engine uses TODAY'S EXACT LINE.
That is the whole degradation story — this feature can only add precision,
and losing it costs the precision and nothing else.

WHEN THIS IS APPLIED, `known_buffer.compensation_ms()` IS NOT
--------------------------------------------------------------
River's term is INSIDE `path_delay_ms` here. Passing it to
`av_sync_lead.show_clock_ms` as well would subtract the same drift twice.
`spectra/services/engine.py` chooses one or the other and never both; that
choice is the only place it is made, and `tests/test_speaker_clock_seam.py`
pins it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from spectra import config as scfg
from spectra.services import known_buffer, player_clock

logger = logging.getLogger(__name__)

#: Where the calibration lives. A MEASUREMENT, not a room control — the
#: av_sync_measurements precedent: the instrument that measured it owns it.
STORE_FILE = scfg.SPECTRA_STORAGE / "speaker_clock.json"

#: How often the two snapcast terms are re-read. Slow on purpose: they move
#: only when he changes something, and holding the last good read is the
#: right answer for a momentary failure.
SNAPCAST_PERIOD_S = 60.0
SNAPCAST_TIMEOUT_S = 4.0

#: The documented values of the two snapcast terms, used ONLY to say in the
#: diagnostics what the live read is being compared against. They are never
#: substituted for a failed read (see the module docstring).
DOCUMENTED_SNAPSERVER_BUFFER_MS = 1000
DOCUMENTED_EFFECTS_HOST_LATENCY_MS = 150

#: A snapcast read older than this is not a term any more.
SNAPCAST_STALE_S = 10 * 60.0

#: How many lock observations the confirmation ring keeps. In memory only,
#: deliberately: a restart has confirmed nothing, which is the honest
#: answer (known_buffer's own reading is in-memory for the same reason).
#: The durable evidence is a measurement run — see
#: `scripts/measure_player_clock.py`.
CONFIRM_KEEP = 200

#: How far the applied delta may ever move the clock. Not a tuning knob:
#: the whole chain's wander is measured in the low hundreds of ms, so a
#: delta past this means a term went wrong (an epoch change nobody flagged,
#: a snapserver reconfigured mid-song) and holding at the bound is better
#: than moving his show by a second on a bad read. Surfaced when hit.
DELTA_BOUND_MS = 1500

REASON_OK = ""
REASON_OFF = "off"
REASON_UNCALIBRATED = "uncalibrated"
REASON_NO_PLAYER = "no_player_position"
REASON_OFF_DEVICE = "not_on_target_device"
REASON_TRACK_MISMATCH = "track_mismatch"
REASON_NO_TERMS = "terms_unknown"


@dataclass
class SnapcastTerms:
    """The two snapcast numbers, exactly as snapserver reports them."""
    stamp: float
    stream_buffer_ms: Optional[float]
    effects_host_latency_ms: Optional[float]
    effects_host_connected: bool = False
    stream_status: str = ""


@dataclass
class Calibration:
    """One calibration run's result. `ok` False carries the refusal's own
    reason forward and NOTHING is stored as a usable calibration — the
    av_sync_lead.proposal() discipline: a refused measurement never
    becomes a guess."""
    ok: bool
    reason: str = ""
    at_ms: int = 0
    at_iso: str = ""
    source_bias_ms: Optional[float] = None
    source_bias_sd_ms: Optional[float] = None
    reference_path_delay_ms: Optional[float] = None
    path_delay_spread_ms: Optional[float] = None
    samples: int = 0
    seconds: float = 0.0
    track_uri: str = ""
    lock_offset_ms: Optional[int] = None
    sink_latency_mean_ms: Optional[float] = None
    #: His room's own alignment at the moment of calibration, recorded as
    #: PROVENANCE so the lineage is on the record. Nothing reads it back:
    #: `av_sync_lead_ms` is the /avsync Apply button's alone
    #: (spectra/services/av_sync_lead.py).
    av_sync_lead_ms: Optional[int] = None
    statement: str = ""

    def as_dict(self) -> dict:
        return {
            "ok": self.ok, "reason": self.reason,
            "at_ms": self.at_ms, "at_iso": self.at_iso,
            "source_bias_ms": self.source_bias_ms,
            "source_bias_sd_ms": self.source_bias_sd_ms,
            "reference_path_delay_ms": self.reference_path_delay_ms,
            "path_delay_spread_ms": self.path_delay_spread_ms,
            "samples": self.samples, "seconds": self.seconds,
            "track_uri": self.track_uri, "lock_offset_ms": self.lock_offset_ms,
            "sink_latency_mean_ms": self.sink_latency_mean_ms,
            "av_sync_lead_ms": self.av_sync_lead_ms,
            "statement": self.statement,
        }


# ── module state ────────────────────────────────────────────────────────
_snapcast: Optional[SnapcastTerms] = None
_calibration: Optional[Calibration] = None
_calibration_loaded = False
_lock_reference: Optional[tuple[Optional[int], Optional[str], float]] = None
_last_error: str = ""
_snapcast_failures: int = 0
#: How many ticks have actually run on the player's own clock since this
#: process started. The ONLY thing worth caching off `compose()`, because
#: it is a count over time and cannot be read from one call. Everything
#: else a surface needs, `compose()` returns fresh — a cached copy of a
#: live decision is state that can only go stale.
_applied_count: int = 0
_confirm: list = []


def reset_for_tests() -> None:
    """Drop every module global, including the lazily-loaded calibration.
    Colocated with the state it resets (known_buffer's precedent)."""
    global _snapcast, _calibration, _calibration_loaded, _lock_reference
    global _last_error, _snapcast_failures, _applied_count, _confirm
    _confirm = []
    _snapcast = None
    _calibration = None
    _calibration_loaded = False
    _lock_reference = None
    _last_error = ""
    _snapcast_failures = 0
    _applied_count = 0


# ── settings ────────────────────────────────────────────────────────────
def _settings() -> Any:
    from spectra.services.room_controls import load_room_controls
    return load_room_controls()


def apply_enabled(st: Any = None) -> bool:
    state_ = st if st is not None else _settings()
    return bool(getattr(state_, "speaker_clock_apply", False))


def snapcast_url(st: Any = None) -> str:
    state_ = st if st is not None else _settings()
    return str(getattr(state_, "speaker_clock_snapcast_url", "") or "").strip()


# ── the calibration store ───────────────────────────────────────────────
def _store_path(path: Optional[os.PathLike] = None):
    return path if path is not None else STORE_FILE


def load_calibration(path: Optional[os.PathLike] = None) -> Optional[Calibration]:
    """The stored calibration, or None. Cached after the first read and
    re-read whenever `save_calibration` replaces it — the trigger poll must
    not do a file read per tick."""
    global _calibration, _calibration_loaded
    if _calibration_loaded and path is None:
        return _calibration
    target = _store_path(path)
    record: Optional[Calibration] = None
    try:
        with open(str(target), "r", encoding="utf-8") as handle:
            body = json.load(handle)
        payload = (body or {}).get("calibration")
        if isinstance(payload, dict) and payload.get("ok"):
            record = Calibration(**{k: v for k, v in payload.items()
                                    if k in Calibration.__dataclass_fields__})
            if record.source_bias_ms is None or \
                    record.reference_path_delay_ms is None:
                # A stored record missing either number is not a
                # calibration; treating it as one would apply a half-known
                # correction.
                record = None
    except FileNotFoundError:
        record = None
    except Exception as exc:
        logger.warning("speaker clock: calibration unreadable: %s", exc)
        record = None
    if path is None:
        _calibration = record
        _calibration_loaded = True
    return record


def save_calibration(record: Calibration,
                     path: Optional[os.PathLike] = None) -> None:
    """Atomic tmp+replace, the store convention across `spectra/`. A
    REFUSED run is written to `last_refusal` and never to `calibration`:
    his applied correction is never silently replaced by a run that did not
    stand behind a number."""
    global _calibration, _calibration_loaded
    target = _store_path(path)
    existing: dict = {}
    try:
        with open(str(target), "r", encoding="utf-8") as handle:
            existing = json.load(handle) or {}
    except Exception:
        existing = {}
    if record.ok:
        existing["calibration"] = record.as_dict()
        history = list(existing.get("history") or [])
        history.append(record.as_dict())
        existing["history"] = history[-20:]
    else:
        existing["last_refusal"] = record.as_dict()
    os.makedirs(os.path.dirname(str(target)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(target)) or ".",
                               prefix="speaker_clock", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(existing, handle, indent=2)
        os.replace(tmp, str(target))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if path is None:
        _calibration = record if record.ok else _calibration
        _calibration_loaded = True


# ── the snapcast terms ──────────────────────────────────────────────────
def parse_snapcast(payload: Any, now: Optional[float] = None) -> SnapcastTerms:
    """`Server.GetStatus` -> the two terms. Pure, so the whole shape is
    testable without snapserver. A field that is absent stays None; it is
    never filled in from the documented constant."""
    stamp = time.monotonic() if now is None else float(now)
    terms = SnapcastTerms(stamp=stamp, stream_buffer_ms=None,
                          effects_host_latency_ms=None)
    server = ((payload or {}).get("result") or {}).get("server") or {}
    for stream in server.get("streams") or []:
        if not isinstance(stream, dict) or stream.get("id") != "Spotify":
            continue
        terms.stream_status = str(stream.get("status") or "")
        query = (stream.get("uri") or {}).get("query") or {}
        try:
            terms.stream_buffer_ms = float(query.get("buffer"))
        except (TypeError, ValueError):
            terms.stream_buffer_ms = None
    for group in server.get("groups") or []:
        for client in (group or {}).get("clients") or []:
            cfg = (client or {}).get("config") or {}
            host = (client or {}).get("host") or {}
            name = cfg.get("name") or host.get("name")
            if name != "Effects Host":
                continue
            latency = cfg.get("latency")
            if isinstance(latency, (int, float)) and not isinstance(latency, bool):
                terms.effects_host_latency_ms = float(latency)
            terms.effects_host_connected = bool(client.get("connected"))
    return terms


async def poll_snapcast_once(client_factory: Optional[Callable[[], Any]] = None
                             ) -> Optional[SnapcastTerms]:
    """One `Server.GetStatus`. A failed read RECORDS NOTHING and the last
    good terms age — the known_buffer rule, for the same reason."""
    global _snapcast, _last_error, _snapcast_failures
    url = snapcast_url()
    if not url:
        return None
    try:
        import httpx
        factory = client_factory or (
            lambda: httpx.AsyncClient(timeout=httpx.Timeout(SNAPCAST_TIMEOUT_S)))
        async with factory() as client:
            resp = await client.post(url, json={"id": 1, "jsonrpc": "2.0",
                                                "method": "Server.GetStatus"})
            resp.raise_for_status()
            payload = resp.json()
        terms = parse_snapcast(payload)
        _snapcast = terms
        return terms
    except Exception as exc:
        _snapcast_failures += 1
        _last_error = f"snapcast: {type(exc).__name__}: {exc}"[:200]
        logger.debug("speaker clock: snapcast read failed: %s", _last_error)
        return None


async def run_snapcast_supervised(client_factory: Optional[Callable[[], Any]] = None,
                                  iterations: Optional[int] = None) -> None:
    """The two snapcast terms, on a slow lap. Never raises."""
    count = 0
    while iterations is None or count < iterations:
        count += 1
        try:
            await poll_snapcast_once(client_factory)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("speaker clock: snapcast lap failed")
        if iterations is not None and count >= iterations:
            return
        await asyncio.sleep(SNAPCAST_PERIOD_S)


# ── the composed delay ──────────────────────────────────────────────────
@dataclass
class Terms:
    """Every delay between the player's reported position and his ears, in
    ms, with `total_ms` None whenever an APPLIED term is unknown."""
    river_ms: Optional[float] = None
    river_state: str = ""
    river_gate_open: bool = False
    snapserver_buffer_ms: Optional[float] = None
    effects_host_latency_ms: Optional[float] = None
    snapcast_age_s: Optional[float] = None
    sink_latency_ms: Optional[float] = None
    total_ms: Optional[float] = None
    missing: list = field(default_factory=list)


def path_delay_terms(now: Optional[float] = None, st: Any = None) -> Terms:
    """THE COMPOSITION, as one function — read by the clock AND by the
    diagnostics, so the number he is shown is the number his lights use.

    River's term is taken through `known_buffer`'s own accessors
    (`ladder_state`, `effective_value_ms`), never re-derived: the staleness
    ladder, the floor and the forbidden zero are that module's rulings and
    this one does not get a second opinion on them.

    THE SINK IS READ AND REPORTED, NOT SUMMED. See the module docstring's
    SINK section for the measurement."""
    moment = time.monotonic() if now is None else float(now)
    try:
        state_ = st if st is not None else _settings()
    except Exception:
        state_ = None
    terms = Terms()
    terms.sink_latency_ms = player_clock.sink_latency_ms()

    reading = known_buffer.current_reading()
    if state_ is not None:
        lad = known_buffer.ladder_state(reading, state_)
        terms.river_state = lad
        if reading is not None and lad in (known_buffer.STATE_FRESH,
                                           known_buffer.STATE_STALE):
            terms.river_gate_open = reading.gate_open()
            if terms.river_gate_open:
                terms.river_ms = float(
                    known_buffer.effective_value_ms(reading, state_))
            else:
                # A floor-clamped reading is not a measurement (River's
                # bounding half is not speaking), so it is not a term. The
                # whole total goes unknown rather than letting a
                # contractual floor masquerade as a delay.
                terms.missing.append("river_floor_clamped")
        else:
            terms.missing.append("river")
    else:
        terms.missing.append("river")

    snap = _snapcast
    if snap is not None:
        terms.snapcast_age_s = max(0.0, moment - snap.stamp)
    if snap is None or (terms.snapcast_age_s or 0.0) > SNAPCAST_STALE_S:
        terms.missing.append("snapcast")
    else:
        terms.snapserver_buffer_ms = snap.stream_buffer_ms
        terms.effects_host_latency_ms = snap.effects_host_latency_ms
        if snap.stream_buffer_ms is None:
            terms.missing.append("snapserver_buffer_ms")
        if snap.effects_host_latency_ms is None:
            terms.missing.append("effects_host_latency_ms")

    if not terms.missing:
        terms.total_ms = (float(terms.river_ms or 0.0)
                          + float(terms.snapserver_buffer_ms or 0.0)
                          + float(terms.effects_host_latency_ms or 0.0))
    return terms


def path_delay_ms(now: Optional[float] = None, st: Any = None) -> Optional[float]:
    """The composed, APPLIED total, or None when any applied term is
    unknown. None means "apply nothing", never "apply the constants"."""
    return path_delay_terms(now, st).total_ms


# ── the reference, and the one place it moves ───────────────────────────
def _note_lock(lock_offset_ms: Optional[int], track_uri: Optional[str],
               total_ms: Optional[float]) -> None:
    """RE-BASE ON EVERY LOCK MOVE. The lock taps speaker time, so when its
    value changes it has just absorbed the drift up to that instant; the
    delta must start again from there or the same milliseconds are
    corrected twice (the objection ratified 2026-09-17, answered here
    rather than by refusing to apply anything).

    A track change re-bases for the same reason — a new song's lock is a
    new absolute statement."""
    global _lock_reference
    if total_ms is None:
        return
    previous = _lock_reference
    if previous is None or previous[0] != lock_offset_ms or \
            previous[1] != track_uri:
        _lock_reference = (lock_offset_ms, track_uri, float(total_ms))
        if lock_offset_ms is not None:
            # THE CONFIRMATION RECORD (the plan's item 4: "then the audio
            # match only confirms"). Every time the lock speaks, keep what
            # it said BESIDE the composed delay at that instant. The lock's
            # own spread is the error we have today; the spread of
            # `lock + total` is what is left once the measured delays are
            # accounted for. That comparison is the error budget, measured
            # rather than argued — `confirm()` below computes it.
            _confirm.append({
                "at_ms": int(time.time() * 1000),
                "uri": track_uri or "",
                "lock_offset_ms": int(lock_offset_ms),
                "total_ms": round(float(total_ms), 1),
                "sum_ms": round(float(lock_offset_ms) + float(total_ms), 1),
            })
            del _confirm[:-CONFIRM_KEEP]


def reference_ms(lock_offset_ms: Optional[int],
                 track_uri: Optional[str]) -> tuple[Optional[float], str]:
    """Which reference applies right now, and which one it is.

    `lock` when the xcorr lock is present: the path delay as it stood when
    that lock last spoke. `calibration` otherwise: the path delay measured
    at calibration time."""
    if lock_offset_ms is not None:
        ref = _lock_reference
        if ref is not None and ref[0] == lock_offset_ms and ref[1] == track_uri:
            return ref[2], "lock"
        return None, "lock_pending"
    record = load_calibration()
    if record is None:
        return None, "none"
    return record.reference_path_delay_ms, "calibration"


def confirm_log() -> list:
    """The raw confirmation observations, oldest first."""
    return list(_confirm)


def _spread(values: list) -> Optional[float]:
    if len(values) < 2:
        return None
    return round(max(values) - min(values), 1)


def confirm() -> dict:
    """WHAT THE AUDIO MATCH STILL SEES, once the measured delays are
    accounted for — the plan's item 4 reduced to two numbers.

    `lock_spread_ms` is the spread of the xcorr lock's own offsets across
    the observations held; `explained_spread_ms` is the spread of
    `lock + composed delay`. If the composed delay really is what the lock
    was chasing, the second is SMALLER than the first, and the difference
    is the error this feature removes. Same-song rows are reported
    separately, because a spread across DIFFERENT songs also contains each
    song's own per-song constant and is not a budget.

    None rather than a number wherever there is not enough to stand
    behind — two observations is the minimum for a spread, and fewer is
    reported as fewer, never as zero."""
    rows = list(_confirm)
    locks = [r["lock_offset_ms"] for r in rows]
    sums = [r["sum_ms"] for r in rows]
    per_uri: dict = {}
    for row in rows:
        per_uri.setdefault(row["uri"], []).append(row)
    same_song_lock: list = []
    same_song_sum: list = []
    for uri, group in per_uri.items():
        if len(group) < 2:
            continue
        lock_spread = _spread([r["lock_offset_ms"] for r in group])
        sum_spread = _spread([r["sum_ms"] for r in group])
        if lock_spread is not None:
            same_song_lock.append(lock_spread)
        if sum_spread is not None:
            same_song_sum.append(sum_spread)
    return {
        "observations": len(rows),
        "songs": len(per_uri),
        "lock_spread_ms": _spread(locks),
        "explained_spread_ms": _spread(sums),
        "same_song_lock_spread_ms": (round(sum(same_song_lock) / len(same_song_lock), 1)
                                     if same_song_lock else None),
        "same_song_explained_spread_ms": (round(sum(same_song_sum) / len(same_song_sum), 1)
                                          if same_song_sum else None),
        "songs_with_repeats": len(same_song_lock),
    }


# ── the clock ───────────────────────────────────────────────────────────
@dataclass
class Composed:
    """What `compose()` decided, in full, so the diagnostics and the engine
    read the identical object rather than two similar numbers."""
    position_ms: Optional[float] = None
    reason: str = REASON_OFF
    player_position_ms: Optional[float] = None
    source_bias_ms: Optional[float] = None
    shape_offset_ms: Optional[int] = None
    delta_ms: int = 0
    delta_bounded: bool = False
    reference_ms: Optional[float] = None
    reference_kind: str = ""
    terms: Terms = field(default_factory=Terms)
    track_id: Optional[str] = None
    bridge_track_id: Optional[str] = None
    device_name: Optional[str] = None
    player_device_name: str = ""

    def as_dict(self) -> dict:
        return {
            "position_ms": (round(self.position_ms, 1)
                            if self.position_ms is not None else None),
            "reason": self.reason,
            "applied": self.position_ms is not None,
            "player_position_ms": (round(self.player_position_ms, 1)
                                   if self.player_position_ms is not None else None),
            "source_bias_ms": self.source_bias_ms,
            "shape_offset_ms": self.shape_offset_ms,
            "delta_ms": self.delta_ms,
            "delta_bounded": self.delta_bounded,
            "reference_ms": self.reference_ms,
            "reference_kind": self.reference_kind,
            "track_id": self.track_id,
            "bridge_track_id": self.bridge_track_id,
            "device_name": self.device_name,
            "player_device_name": self.player_device_name,
            "terms": {
                "river_ms": self.terms.river_ms,
                "river_state": self.terms.river_state,
                "river_gate_open": self.terms.river_gate_open,
                "snapserver_buffer_ms": self.terms.snapserver_buffer_ms,
                "effects_host_latency_ms": self.terms.effects_host_latency_ms,
                "snapcast_age_s": (round(self.terms.snapcast_age_s, 1)
                                   if self.terms.snapcast_age_s is not None else None),
                "sink_latency_ms": (round(self.terms.sink_latency_ms, 1)
                                    if self.terms.sink_latency_ms is not None else None),
                "sink_applied": False,
                "total_ms": self.terms.total_ms,
                "missing": list(self.terms.missing),
                "documented": {
                    "snapserver_buffer_ms": DOCUMENTED_SNAPSERVER_BUFFER_MS,
                    "effects_host_latency_ms": DOCUMENTED_EFFECTS_HOST_LATENCY_MS,
                },
            },
        }


def compose(bridge_obj: Any = None, now: Optional[float] = None,
            st: Any = None, record: bool = True) -> Composed:
    """THE GATE AND THE ARITHMETIC, in one place.

    Returns a `Composed` whose `position_ms` is None whenever SPECTRA
    cannot stand behind it — see the module docstring's APPLY GATE. The
    engine treats None as "use today's line", so every refusal here is a
    fallback and never a stall.

    `bridge_obj` is the injectable seam: tests hand in a fake with
    `track_uri()`, `shape_offset_ms()` and `device_name()`.

    `record=False` makes this a PURE READ. The reference moves on a lock
    change, and that must happen on the SHOW's tick and nowhere else — a
    status endpoint that re-based it would quietly anchor his correction on
    whenever somebody last opened a page."""
    global _applied_count
    try:
        state_ = st if st is not None else _settings()
    except Exception:
        state_ = None
    out = Composed()
    if bridge_obj is None:
        # THE ENGINE'S BRIDGE INSTANCE, not the module that defines the
        # class — `known_buffer.lock_present()` reaches for the same object
        # the same way, and for the same reason: the module has no feeds on
        # it, so importing it instead silently returns None for everything
        # and the gate reads as shut forever.
        from spectra.services.engine import bridge as live_bridge
        bridge_obj = live_bridge

    out.track_id = player_clock.track_id()
    out.player_device_name = player_clock.device_name()
    uri = bridge_obj.track_uri()
    out.bridge_track_id = uri.rsplit(":", 1)[-1] if uri else None
    out.device_name = bridge_obj.device_name()
    out.shape_offset_ms = bridge_obj.shape_offset_ms()
    out.terms = path_delay_terms(now, state_)

    # The reference moves on a lock change whether or not anything is
    # applied, so the day his switch goes on the delta is already 0 rather
    # than being whatever had accumulated since the process started. Only
    # the show's own read does this — see `record` above.
    if record:
        _note_lock(out.shape_offset_ms, uri, out.terms.total_ms)
    out.reference_ms, out.reference_kind = reference_ms(out.shape_offset_ms, uri)

    if state_ is None or not apply_enabled(state_):
        out.reason = REASON_OFF
        return out
    calibration = load_calibration()
    if calibration is None or calibration.source_bias_ms is None:
        out.reason = REASON_UNCALIBRATED
        return out
    out.source_bias_ms = calibration.source_bias_ms

    out.player_position_ms = player_clock.position_ms(now, state_)
    if out.player_position_ms is None:
        out.reason = REASON_NO_PLAYER
        return out

    # THE DEVICE GATE. The player's own Connect name (from the container's
    # DEVICE_NAME) against the one Spotify's playback API reports as
    # active. Unknown on either side is a SHUT gate, never an open one: if
    # he has cast to another speaker, MPRIS on this box is stale and must
    # not be believed (the study's own named risk).
    if not out.player_device_name or not out.device_name or \
            out.device_name.strip().lower() != out.player_device_name.strip().lower():
        out.reason = REASON_OFF_DEVICE
        return out

    if not out.track_id or not out.bridge_track_id or \
            out.track_id != out.bridge_track_id:
        out.reason = REASON_TRACK_MISMATCH
        return out

    if out.terms.total_ms is None or out.reference_ms is None:
        out.reason = REASON_NO_TERMS
        return out

    raw_delta = out.terms.total_ms - float(out.reference_ms)
    if abs(raw_delta) > DELTA_BOUND_MS:
        out.delta_bounded = True
        raw_delta = max(-float(DELTA_BOUND_MS), min(float(DELTA_BOUND_MS), raw_delta))
    out.delta_ms = int(round(raw_delta))

    # THE ONE LINE. Families, left to right: the player's position; the
    # calibrated source bias SUBTRACTED so substituting a better clock does
    # not move his room; the xcorr lock ADDED (LEAD family, exactly as
    # bridge.effective_position_ms() already does); the path-delay delta
    # SUBTRACTED (positive = the sound is now further behind, so the lights
    # must fire LATER, so the clock must read LESS far along — the same
    # family and the same sign as known_buffer's term).
    out.position_ms = (float(out.player_position_ms)
                       - float(out.source_bias_ms)
                       + float(out.shape_offset_ms or 0)
                       - float(out.delta_ms))
    out.reason = REASON_OK
    _applied_count += 1
    return out


def position_ms(bridge_obj: Any = None, now: Optional[float] = None,
                st: Any = None, record: bool = True) -> Optional[float]:
    """The speaker clock's position, or None to use today's line. Never
    raises: a fault in this whole feature must cost the precision, never
    the clock.

    `record` forwards to `compose()` — see its own docstring. Defaults to
    True to match `compose()`'s own default; callers that are a pure read
    rather than the show's own tick must pass `record=False` explicitly."""
    try:
        return compose(bridge_obj, now, st, record=record).position_ms
    except Exception:
        logger.debug("speaker clock: unavailable", exc_info=True)
        return None


# ── the diagnostics block ───────────────────────────────────────────────
def state(bridge_obj: Any = None, now: Optional[float] = None) -> dict:
    """THE ONE SHAPE `GET /api/timing/speaker-clock` returns — every delay
    term live, the gate, the reference, and the calibration beside them, so
    a number that looks wrong can be traced to the term that made it
    without reading a log."""
    try:
        st = _settings()
    except Exception:
        st = None
    try:
        composed = compose(bridge_obj, now, st, record=False)
    except Exception as exc:
        composed = Composed(reason=f"error: {type(exc).__name__}")
        logger.debug("speaker clock: state compose failed: %s", exc)
    record = load_calibration()
    body = composed.as_dict()
    body["player"] = player_clock.state(now, st)
    body["calibration"] = record.as_dict() if record else None
    body["apply_enabled"] = apply_enabled(st) if st is not None else False
    body["snapcast_url"] = snapcast_url(st) if st is not None else ""
    body["snapcast_failures"] = _snapcast_failures
    body["applied_count"] = _applied_count
    body["last_error"] = _last_error or player_clock.state(now, st).get("last_error", "")
    body["confirm"] = confirm()
    body["sentence"] = _sentence(composed, record)
    return body


def _sentence(composed: Composed, record: Optional[Calibration]) -> str:
    """One plain sentence, SAYING WHICH answer this is in words — never a
    bare number he has to interpret, and never a claim the gate does not
    support (known_buffer's `_sentence` precedent)."""
    if composed.reason == REASON_OFF:
        return ("The player's own clock is not driving the show — the "
                "speaker clock is switched off, so the lights run on "
                "Spotify's web position exactly as before.")
    if composed.reason == REASON_UNCALIBRATED:
        return ("The player's own clock is read but not applied: it has "
                "never been calibrated, and applying it uncalibrated would "
                "move the whole room by an unmeasured amount.")
    if composed.reason == REASON_NO_PLAYER:
        return ("Nothing fresh from the player right now, so the lights run "
                "on Spotify's web position exactly as before.")
    if composed.reason == REASON_OFF_DEVICE:
        where = composed.device_name or "nowhere Spotify has named"
        mine = composed.player_device_name or "the player on this box"
        return (f"Music is playing on {where}, not {mine}, so that player's "
                "clock is not believed and the lights run on Spotify's web "
                "position exactly as before.")
    if composed.reason == REASON_TRACK_MISMATCH:
        return ("The player has already moved to the next song and Spotify's "
                "web data has not caught up yet — holding the previous clock "
                "for the moment rather than reading the new song's position "
                "against the old song's marks.")
    if composed.reason == REASON_NO_TERMS:
        missing = ", ".join(composed.terms.missing) or "a delay"
        return (f"The player's clock is fresh but {missing} is unknown, so "
                "nothing is applied from it.")
    direction = "later" if composed.delta_ms > 0 else "earlier"
    if composed.delta_ms == 0:
        tail = ("the same as when this was last calibrated, so nothing is "
                "added")
    else:
        tail = (f"{abs(composed.delta_ms)} ms {direction} than when this "
                "reference was taken, and the lights follow")
    total = composed.terms.total_ms
    return (f"The lights are running on the player's own clock. His sound is "
            f"{int(total) if total is not None else '?'} ms behind it — {tail}.")
