"""THE PLAYER'S OWN CLOCK — SPECTRA reads the Spotify desktop client's MPRIS
`Position` directly, 20 times a second, instead of interpolating a 5 s Web
API poll (the Admiral's plan, 2026-12-01; study
`data/spotify-visual-timing/report.md`).

WHAT THIS REPLACES, AND WHAT IT DOES NOT
-----------------------------------------
The Web API stays the AUTHORITY for song identity, context, playlist and
queue — MPRIS knows none of those. This module owns exactly two things:

  POSITION   the playhead, 1 ms resolution, read in ~0.5 ms, measured on
             his live box at rate 0.9999991 with 0.51 ms residual SD over a
             whole song (2026-12-01, 2 892 samples). The number it replaces
             is `progress_ms` from a 5 s poll, extrapolated forward with
             `time.monotonic()` and biased early by the unmeasured HTTP hop
             the response was stamped after (`api/spotify_client.py`'s
             `t_fetched`).
  BOUNDARY   a change in `mpris:trackid`, seen within one 50 ms sample
             instead of inside the Web API's 500 ms end-of-song burst (and
             that burst only fires in the last 8 s — a mix playlist flips
             the URI earlier than that, which is the case his own
             `config.py:161-164` comment already names).

NO SPOTIFY WEB API REQUEST IS MADE OR ENABLED ANYWHERE IN THIS FILE, and
nothing here changes SpotFX's polling cadence. That cadence is a root
`config.py` value owned by the other process; `tests/
test_spotify_poll_rate_unchanged.py` pins it and asserts that nothing under
`spectra/` can reach the Web API at all. The Admiral's constraint is a
ceiling, and this feature's whole point is to need FEWER requests, never
more: it adds zero.

HOW IT READS — AND WHY THE LIVE PLAYER IS NEVER TOUCHED
--------------------------------------------------------
`spectra/services/player_clock_reader.py` is piped into
`docker exec -i <container> python3 -u -`, so there is nothing installed in
the image, nothing to clean up, and NO REBUILD OR RESTART of his live
Spotify client (the in-container bridge `mpris_to_ledfx.py` is COPY-ed into
that image, so editing it would have cost exactly that restart —
report §4 step 1). One long-lived reader, not one `docker exec` per sample:
an exec costs 100-300 ms and a process fork, so 20 of them a second would
be its own kind of harm.

THE BUS ADDRESS IS DISCOVERED, NEVER CONFIGURED. The reader scans
`/proc/*/environ` inside the container for `DBUS_SESSION_BUS_ADDRESS`
(verified live: a `docker exec` does NOT inherit it — the container's main
process is `dbus-run-session`, and the address exists only in the runtime
environment of what it started). Because discovery happens inside the
reader, a reconnect re-discovers for free, which is the mitigation the
study named for "the dbus address changes per container start".

THE CLOCKS ARE THE SAME CLOCK, AND IT IS CHECKED RATHER THAN ASSUMED.
Docker does not put a container in a time namespace by default, so
`time.monotonic()` inside the container is the host's own system-wide
CLOCK_MONOTONIC (verified live: `host_mono - mono` median 0.49 ms, max
5.7 ms — that difference IS the pipe delivery, not a clock offset). Every
line is nonetheless stamped with our own clock at arrival and the two are
compared: past `MONO_SKEW_LIMIT_S` the container's stamp is DISTRUSTED and
the arrival stamp is used instead, with the skew surfaced. A clock we
cannot vouch for must never silently become a timing authority.

THE FRESHNESS RULE — AND WHY IT REFUSES RATHER THAN EXTRAPOLATES
-----------------------------------------------------------------
A sample is worth using for `max_extrapolation_s` and no longer. Past that
`position_ms()` returns **None**, and the show clock falls back to exactly
what it does today (`bridge.effective_position_ms()` + the lead − River's
compensation). That is the whole degradation story: this feature can only
ever ADD precision, and losing it costs the precision and nothing else.
Extrapolating a stale MPRIS sample would reintroduce the one defect this
module exists to remove.

A POSITION IS NEVER SERVED FOR A SONG SPECTRA DOES NOT KNOW. `track_id()`
is the bare Spotify track id from `mpris:trackid`; the consumer
(`spectra/services/speaker_clock.py`) requires it to MATCH the track the
Web API has told the bridge about. Across a mix-playlist boundary the
player moves first and the Web API follows, so for those few hundred
milliseconds the gate is shut and today's path carries the clock —
deliberately, because a position from the new song applied to the old
song's trigger marks is far worse than a slightly stale one.

NOT PLAYING IS NOT A POSITION. While `PlaybackStatus` is anything but
`Playing`, the position is held at the reported value and never advanced.

NOTHING HERE CONTROLS HIS PLAYER. There is no Play, Pause, Next, Seek or
OpenUri call in this module or in the reader it pipes in, and there is no
setting that would enable one. Driving his player is an announced physical
act done by hand.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import pathlib
import time
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: The reader program, piped in on stdin. One copy, in this repo, linted and
#: tested like any other module (see its own docstring).
READER_PATH = pathlib.Path(__file__).with_name("player_clock_reader.py")

#: ~20 samples a second, the rate the Admiral's plan names. A CONSTANT and
#: not a setting: the measured cost is 0.5 ms per read against a 50 ms
#: period (1% of one lane's time), so there is no tuning decision here to
#: hand him — and a knob on a sample rate invites one.
POSITION_HZ = 20.0

#: How often the player's own output-sink latency is read. Slower on
#: purpose: it is a `pactl` subprocess (~10-30 ms), it runs on the reader's
#: own second thread so it cannot disturb the position cadence, and the
#: quantity is reported for diagnosis rather than applied (see
#: `speaker_clock.py`'s SINK section for the measurement that decided that).
SINK_PERIOD_S = 1.0

#: Past this, a sample is not a clock any more — `position_ms()` returns
#: None and today's path carries the show.
#:
#: CHOSEN FROM THE MEASUREMENT, not from a feeling: over 38 604 samples on
#: his live box (2026-12-01) the gap between consecutive samples was 50.0 ms
#: median, 57.9 ms at the 99.9th percentile and 65.9 ms at WORST — never
#: once above 200 ms. So this is about ten times the worst gap observed,
#: which rides out a descheduled container without flapping, and it is an
#: order of magnitude short of the 5 s Web API poll this replaces (holding
#: a sample longer than that would be strictly worse than the thing it
#: replaces).
MAX_EXTRAPOLATION_S = 0.5

#: How far the container's own monotonic stamp may differ from ours before
#: we stop believing it. Measured difference is sub-millisecond; a whole
#: second can only mean a time namespace or a clock we do not understand.
MONO_SKEW_LIMIT_S = 1.0

#: Reader restart backoff.
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 30.0

#: How many boundaries are kept for the diagnostics block.
BOUNDARY_KEEP = 20

STATE_DISABLED = "disabled"
STATE_DOWN = "down"
STATE_FRESH = "fresh"
STATE_STALE = "stale"


@dataclass
class Sample:
    """One position read, exactly as the reader reported it, plus how it
    reached us. `stamp` is the clock this process will do arithmetic
    against — the container's own midpoint-of-read when the two clocks
    agree, our arrival stamp when they do not."""
    stamp: float
    pos_ms: float
    status: str
    trackid: Optional[str]
    len_ms: Optional[float]
    read_us: float = 0.0
    seq: int = 0
    boundary: bool = False
    mono_skew_s: float = 0.0
    stamp_source: str = "container"

    def playing(self) -> bool:
        return self.status == "Playing"


@dataclass
class SinkReading:
    """The player's own output sink, as `pactl` reports it. `actual_us` is
    the live figure; `configured_us` is the target it oscillates under and
    is kept only so a reader of the diagnostics can see that the live
    number is NOT the configured one."""
    stamp: float
    name: str
    actual_ms: float
    configured_ms: Optional[float]
    state: str


@dataclass
class Boundary:
    """A `mpris:trackid` change, the instant the reader saw it — plus the
    instant the player actually STARTED RENDERING the new song, which on
    his blended playlist is not the same moment at all.

    MEASURED, 2026-12-01, 7 transitions on the playlist he gave for this:
    his player flips `mpris:trackid` and then reports `Position = 0` with
    `PlaybackStatus = Playing` for 0.20 s, 2.20 s and 6.90 s on three
    different transitions before the position starts advancing from 0.
    (One other transition did the opposite: it pinned the OLD track at
    exactly `mpris:length` for 2.00 s and then flipped straight to the new
    track already 8 697 ms in.) So `stamp` is when the player changed its
    mind about which song it is on, and `advanced_at` is when the song
    actually began — the second is the one a capture or a scene change
    wants, and it is knowable to within one 50 ms sample.

    `advanced_at` is None until it happens. Nothing GATES on this: the
    position served during a pin is exactly what the player says, which is
    also exactly what the Web API would say about the same player, only
    1.6-2.9 s later. It is recorded because it is the honest start of the
    song and because a clock that silently pretended otherwise would be
    the worse answer."""
    stamp: float
    previous: Optional[str]
    current: Optional[str]
    position_ms: float
    advanced_at: Optional[float] = None
    advanced_from_ms: Optional[float] = None

    def stall_ms(self) -> Optional[float]:
        """How long the player held its position after the flip, in ms."""
        if self.advanced_at is None:
            return None
        return max(0.0, (self.advanced_at - self.stamp) * 1000.0)

    def song_start(self) -> Optional[float]:
        """THE INSTANT THIS SONG'S AUDIO BEGAN, on this host's
        CLOCK_MONOTONIC: the sample where the position first moved, wound
        back by the position it moved from. None until the song actually
        started (see the class docstring — during a pin there is no honest
        answer and a guessed one would be the worse one).

        Monotonic is host-wide, not per-process, so this number is directly
        comparable with another process's own `time.monotonic()` on this box.
        That is what makes it usable by the root sweep's whole-song check
        across the process split (`services/player_boundary.py`), and it is
        the reason `state()` publishes the absolute stamps beside the ages."""
        if self.advanced_at is None:
            return None
        return float(self.advanced_at) - float(self.advanced_from_ms or 0.0) / 1000.0


# ── module state ────────────────────────────────────────────────────────
# In-memory only, like known_buffer's: a restart has heard nothing from the
# player, which is the honest answer and also the safe one (the gate is
# shut, today's path carries the clock).
_sample: Optional[Sample] = None
_sink: Optional[SinkReading] = None
_boundaries: list[Boundary] = []
_bus_address: str = ""
_device_name: str = ""
_reader_pid: Optional[int] = None
_reader_starts: int = 0
_samples_seen: int = 0
_last_error: str = ""
_reader_up: bool = False
_max_mono_skew_s: float = 0.0


def reset_for_tests() -> None:
    """Drop every module global. Colocated with the state it resets so a
    new global cannot be added without this being the obvious place to
    clear it (known_buffer's precedent — this module has no DI seam for
    its own state either)."""
    global _sample, _sink, _boundaries, _bus_address, _reader_pid
    global _reader_starts, _samples_seen, _last_error, _reader_up
    global _max_mono_skew_s, _device_name
    _sample = None
    _sink = None
    _boundaries = []
    _bus_address = ""
    _device_name = ""
    _reader_pid = None
    _reader_starts = 0
    _samples_seen = 0
    _last_error = ""
    _reader_up = False
    _max_mono_skew_s = 0.0


# ── settings ────────────────────────────────────────────────────────────
def _settings() -> Any:
    """His room-level tunables, read FRESH (no restart to take effect — the
    same discipline the trigger poll reads `scene_change_mode` with).
    Imported inside the function so this module stays importable from
    anywhere (AGENTS.md's light-mode cold-start rule)."""
    from spectra.services.room_controls import load_room_controls
    return load_room_controls()


def enabled(st: Any = None) -> bool:
    state_ = st if st is not None else _settings()
    return bool(getattr(state_, "player_clock_enabled", False))


def container(st: Any = None) -> str:
    state_ = st if st is not None else _settings()
    return str(getattr(state_, "player_clock_container", "") or "").strip()


def sink_name(st: Any = None) -> str:
    state_ = st if st is not None else _settings()
    return str(getattr(state_, "player_clock_sink", "") or "").strip()


def reader_argv(st: Any = None) -> list[str]:
    """The exact command the lane runs. Separated out so a test can assert
    the shape — in particular that it is ONE exec for the whole run and
    that no Player method name can appear in it."""
    state_ = st if st is not None else _settings()
    return [
        "docker", "exec", "-i", container(state_),
        "python3", "-u", "-",
        f"hz={POSITION_HZ}",
        f"sink={sink_name(state_)}",
        f"sink-period={SINK_PERIOD_S}",
    ]


# ── ingestion ───────────────────────────────────────────────────────────
def track_id_from(trackid: Optional[str]) -> Optional[str]:
    """`/com/spotify/track/6iWg7w...` -> `6iWg7w...`; None stays None.

    The BARE id, deliberately not reassembled into a `spotify:track:` URI:
    MPRIS does not say what kind of thing is playing (a local file and an
    ad both arrive here), and manufacturing a URI that looks like the Web
    API's would invite someone to treat it as identity. The consumer
    compares ids, not URIs."""
    if not trackid:
        return None
    text = str(trackid).strip()
    if not text:
        return None
    tail = text.rsplit("/", 1)[-1]
    return tail or None


def ingest(record: Any, arrived_at: Optional[float] = None) -> Optional[str]:
    """One parsed reader record. Returns the kind it was recorded as, or
    None when it was not usable.

    A malformed record RECORDS NOTHING and ages the last good sample —
    which is the honest outcome (we did not hear a new number) and the same
    rule known_buffer applies to a malformed River body."""
    global _sample, _sink, _bus_address, _reader_pid, _samples_seen
    global _last_error, _max_mono_skew_s, _device_name
    if not isinstance(record, dict):
        return None
    now = time.monotonic() if arrived_at is None else float(arrived_at)
    kind = record.get("k")

    if kind == "hello":
        _bus_address = str(record.get("bus") or "")
        _device_name = str(record.get("device_name") or "")
        pid = record.get("pid")
        _reader_pid = int(pid) if isinstance(pid, (int, float)) else None
        return "hello"

    if kind == "err":
        _last_error = f"reader/{record.get('where')}: {record.get('msg')}"[:200]
        return "err"

    if kind == "sink":
        actual = record.get("actual_us")
        if not isinstance(actual, (int, float)) or not math.isfinite(actual):
            return None
        configured = record.get("configured_us")
        _sink = SinkReading(
            stamp=_stamp(record, now)[0],
            name=str(record.get("name") or ""),
            actual_ms=float(actual) / 1000.0,
            configured_ms=(float(configured) / 1000.0
                           if isinstance(configured, (int, float)) else None),
            state=str(record.get("state") or ""),
        )
        return "sink"

    if kind != "pos":
        return None

    pos = record.get("pos_ms")
    if not isinstance(pos, (int, float)) or not math.isfinite(pos) or pos < 0:
        return None
    stamp, skew, source = _stamp(record, now)
    if abs(skew) > abs(_max_mono_skew_s):
        _max_mono_skew_s = skew
    trackid = record.get("trackid")
    trackid = str(trackid) if trackid is not None else None
    length = record.get("len_ms")
    sample = Sample(
        stamp=stamp,
        pos_ms=float(pos),
        status=str(record.get("status") or ""),
        trackid=trackid,
        len_ms=(float(length) if isinstance(length, (int, float)) else None),
        read_us=float(record.get("read_us") or 0.0),
        seq=int(record.get("seq") or 0),
        boundary=bool(record.get("boundary")),
        mono_skew_s=skew,
        stamp_source=source,
    )
    previous = _sample
    _sample = sample
    _samples_seen += 1
    if previous is not None and previous.trackid == sample.trackid and \
            _boundaries and _boundaries[-1].current == sample.trackid and \
            _boundaries[-1].advanced_at is None and \
            sample.playing() and sample.pos_ms > previous.pos_ms:
        # THE SONG ACTUALLY STARTED. Recorded once per boundary, on the
        # first sample where the position moved — see Boundary's docstring
        # for the measured pins this exists to make visible.
        _boundaries[-1].advanced_at = sample.stamp
        _boundaries[-1].advanced_from_ms = previous.pos_ms
    if previous is not None and previous.trackid != sample.trackid:
        # THE BOUNDARY, recorded at the instant the player moved — not when
        # the Web API catches up. The lag between the two is the thing this
        # record exists to make measurable.
        _boundaries.append(Boundary(stamp=sample.stamp,
                                    previous=previous.trackid,
                                    current=sample.trackid,
                                    position_ms=sample.pos_ms))
        del _boundaries[:-BOUNDARY_KEEP]
    return "pos"


def _stamp(record: dict, arrived_at: float) -> tuple[float, float, str]:
    """Which clock this record is pinned to, and the skew that decided it.

    The container's own midpoint-of-read stamp is used when it agrees with
    ours to within MONO_SKEW_LIMIT_S — that is the better stamp, because it
    is taken at the read rather than after the pipe. Past the limit the two
    clocks are not the same clock, and an unvouched-for clock never becomes
    a timing authority: the arrival stamp is used and the skew surfaced."""
    mono = record.get("mono")
    if not isinstance(mono, (int, float)) or not math.isfinite(mono):
        return arrived_at, 0.0, "arrival"
    skew = arrived_at - float(mono)
    if abs(skew) > MONO_SKEW_LIMIT_S:
        return arrived_at, skew, "arrival"
    return float(mono), skew, "container"


# ── the reading ─────────────────────────────────────────────────────────
def age_s(now: Optional[float] = None) -> Optional[float]:
    if _sample is None:
        return None
    return max(0.0, (time.monotonic() if now is None else now) - _sample.stamp)


def ladder_state(now: Optional[float] = None, st: Any = None) -> str:
    if not enabled(st):
        return STATE_DISABLED
    if _sample is None:
        return STATE_DOWN
    age = age_s(now) or 0.0
    return STATE_FRESH if age <= MAX_EXTRAPOLATION_S else STATE_STALE


def sample() -> Optional[Sample]:
    return _sample


def sink_latency_ms() -> Optional[float]:
    """The player's output-sink latency, live. Reported, not applied — see
    `speaker_clock.py`'s SINK section for the measurement that decided
    that, and never default this to the configured 200 ms."""
    return None if _sink is None else _sink.actual_ms


def device_name() -> str:
    """The Spotify Connect name of the player this lane is reading
    ("Serenity"), straight out of the container's own `DEVICE_NAME`. "" when
    the reader has not said hello yet.

    THE DEVICE GATE READS THIS, not a second setting: the question that
    matters is "is the music actually coming out of the player I am
    reading?", and the only answer that cannot disagree with the container
    is the container's own name (compared against the Connect device name
    Spotify's own playback API reports, which the bridge already carries as
    `device_name()`)."""
    return _device_name


def track_id() -> Optional[str]:
    """The bare Spotify track id the PLAYER is on right now, or None."""
    if _sample is None:
        return None
    return track_id_from(_sample.trackid)


def is_playing() -> Optional[bool]:
    """None when nothing has been heard from the player at all — never
    guessed."""
    return None if _sample is None else _sample.playing()


def stalled() -> bool:
    """Is the player reporting `Playing` while its position is NOT moving?
    True through the pin at a song's start and through the pin at
    `mpris:length` before a blended transition (both measured — see
    `Boundary`). Surfaced, never gated on."""
    boundary = last_boundary()
    current = _sample
    if current is None or not current.playing():
        return False
    if at_end():
        return True
    return bool(boundary is not None
                and boundary.current == current.trackid
                and boundary.advanced_at is None)


def at_end() -> bool:
    """Is the player sitting pinned at the song's own length while still
    reporting `Playing`? That is his player's BLENDED-TRANSITION state:
    the next song's audio is already playing and the trackid has not
    flipped yet (measured 2026-12-01 — see `position_ms`'s clamp). Nothing
    gates on it; it is surfaced so a reader of the diagnostics can tell a
    clamped position from a live one instead of wondering why the playhead
    stopped."""
    current = _sample
    if current is None or not current.playing() or not current.len_ms:
        return False
    return current.pos_ms >= float(current.len_ms)


def position_ms(now: Optional[float] = None, st: Any = None) -> Optional[float]:
    """THE PLAYER'S POSITION NOW, in ms, or None.

    None whenever we cannot stand behind it: the lane is off, nothing has
    been heard, or the last sample is older than MAX_EXTRAPOLATION_S. The
    caller's fallback is today's path, so None costs precision and nothing
    else.

    While the player is NOT `Playing` the reported value is returned
    unadvanced — a paused clock is paused, and the study measured it frozen
    byte-identically across eight reads, so there is nothing to interpolate.

    While playing, the elapsed time since the sample's own midpoint-of-read
    stamp is added at rate 1.0. That rate is measured, not assumed:
    0.9999991 over a whole song on his live box (−0.9 ppm, i.e. 0.9 ms per
    1 000 s), which is three orders of magnitude inside the budget this
    whole feature is aiming at. Nothing here corrects for it; a 0.9 ppm fit
    from one song would be fitting noise."""
    if not enabled(st):
        return None
    current = _sample
    if current is None:
        return None
    moment = time.monotonic() if now is None else float(now)
    age = moment - current.stamp
    if age > MAX_EXTRAPOLATION_S:
        return None
    if not current.playing():
        return current.pos_ms
    advanced = current.pos_ms + max(0.0, age) * 1000.0
    if current.len_ms and current.len_ms > 0:
        # CLAMPED TO THE SONG'S OWN LENGTH, for a measured reason. At a
        # BLENDED transition his player pins Position at exactly
        # `mpris:length` and holds it there while the next song's audio is
        # already playing underneath, flipping `mpris:trackid` only
        # afterwards (measured live 2026-12-01: frozen at 204 356 ms for
        # 2.00 s, then the new track appeared already 8 697 ms in).
        # Extrapolating through that pin would invent a position past the
        # end of the song — the same defect root's own
        # `interpolated_progress_ms()` clamps for.
        return min(advanced, float(current.len_ms))
    return advanced


def last_boundary() -> Optional[Boundary]:
    return _boundaries[-1] if _boundaries else None


def boundaries() -> list[Boundary]:
    return list(_boundaries)


# ── the reader lane ─────────────────────────────────────────────────────
async def run_reader_supervised(spawn: Any = None,
                                starts: Optional[int] = None) -> None:
    """ONE reader for as long as this process lives, restarted with bounded
    backoff.

    `spawn` is the injectable seam: tests hand in a factory returning an
    object with `.stdout` (an async line iterator) and `.wait()`, so the
    whole lane — discovery handoff, line framing, a dying reader, the
    backoff — is exercised without Docker, without dbus and without his
    player. Production uses `asyncio.create_subprocess_exec`.

    Never raises. A lane that died must cost the precision, never the
    process: `position_ms()` then returns None and the show clock falls
    back to exactly what it does today."""
    global _reader_up, _reader_starts, _last_error, _sample
    backoff = BACKOFF_MIN_S
    attempts = 0
    while starts is None or attempts < starts:
        attempts += 1
        st = None
        try:
            st = _settings()
        except Exception:
            pass
        if not enabled(st) or not container(st):
            # Off is not an error and is not retried tightly.
            if starts is not None and attempts >= starts:
                return
            await asyncio.sleep(BACKOFF_MAX_S)
            continue
        try:
            proc = await _spawn_reader(spawn, st)
            _reader_starts += 1
            _reader_up = True
            backoff = BACKOFF_MIN_S
            errors = asyncio.ensure_future(_drain_stderr(proc))
            try:
                await _consume(proc)
            finally:
                errors.cancel()
        except asyncio.CancelledError:
            _reader_up = False
            raise
        except Exception as exc:
            _last_error = f"reader: {type(exc).__name__}: {exc}"[:200]
            logger.debug("player clock: reader lane failed: %s", _last_error)
        _reader_up = False
        # A dead reader's last sample is not a clock. Dropping it here is
        # what makes the fallback immediate rather than MAX_EXTRAPOLATION_S
        # late — the gate must shut the moment we stop hearing the player.
        _sample = None
        if starts is not None and attempts >= starts:
            return
        await asyncio.sleep(backoff)
        backoff = min(BACKOFF_MAX_S, backoff * 2)


async def _drain_stderr(proc: Any) -> None:
    """Keep the reader's stderr moving and surface whatever it said.

    TWO REASONS, both real: an unread stderr pipe can FILL and block the
    reader (it writes there on a fatal startup error — no bus address, no
    dbus binding, a failed connect), and a feature whose whole degradation
    story is a silent fallback must be able to say WHY it fell back."""
    global _last_error
    stream = getattr(proc, "stderr", None)
    if stream is None:
        return
    try:
        while True:
            line = await stream.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").strip()
            if text:
                _last_error = f"reader: {text}"[:200]
                logger.debug("player clock: %s", _last_error)
    except asyncio.CancelledError:
        raise
    except Exception:
        return


async def _spawn_reader(spawn: Any, st: Any) -> Any:
    if spawn is not None:
        result = spawn(reader_argv(st))
        if asyncio.iscoroutine(result):
            result = await result
        return result
    source = READER_PATH.read_bytes()
    proc = await asyncio.create_subprocess_exec(
        *reader_argv(st),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    # python3 reads its whole program from stdin, so stdin MUST be closed
    # before the reader can start. Everything after this is one-way.
    assert proc.stdin is not None
    proc.stdin.write(source)
    await proc.stdin.drain()
    proc.stdin.close()
    return proc


async def _consume(proc: Any) -> None:
    """Read the reader's lines until it ends. One JSON object per line; a
    line we cannot parse is counted and skipped, never fatal."""
    global _last_error
    stdout = getattr(proc, "stdout", None)
    if stdout is None:
        return
    async for raw in stdout:
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        text = text.strip()
        if not text:
            continue
        try:
            record = json.loads(text)
        except Exception:
            _last_error = f"reader: unparsable line: {text[:120]}"
            continue
        ingest(record, arrived_at=time.monotonic())


# ── the diagnostics block ───────────────────────────────────────────────
def state(now: Optional[float] = None, st: Any = None) -> dict:
    """What SPECTRA currently believes about the player's own clock. One
    shape, folded into `GET /api/timing/speaker-clock` and read by nothing
    else — the show reads `position_ms()`, never this."""
    try:
        state_ = st if st is not None else _settings()
    except Exception:
        state_ = None
    lad = ladder_state(now, state_)
    current = _sample
    age = age_s(now)
    boundary = last_boundary()
    return {
        "state": lad,
        "enabled": enabled(state_) if state_ is not None else False,
        "container": container(state_) if state_ is not None else "",
        "sink": sink_name(state_) if state_ is not None else "",
        "hz": POSITION_HZ,
        "reader_up": _reader_up,
        "reader_starts": _reader_starts,
        "reader_pid_in_container": _reader_pid,
        "bus_address": _bus_address,
        "player_device_name": _device_name,
        "samples_seen": _samples_seen,
        "last_error": _last_error,
        "max_mono_skew_ms": round(_max_mono_skew_s * 1000.0, 3),
        "position_ms": position_ms(now, state_),
        "age_ms": (round(age * 1000.0, 1) if age is not None else None),
        "status": (current.status if current else None),
        "track_id": track_id(),
        "duration_ms": (current.len_ms if current else None),
        "read_us": (current.read_us if current else None),
        "stamp_source": (current.stamp_source if current else None),
        "at_end": at_end(),
        "sink_latency_ms": (round(_sink.actual_ms, 1) if _sink else None),
        "sink_configured_ms": (_sink.configured_ms if _sink else None),
        "sink_state": (_sink.state if _sink else None),
        "sink_age_ms": (round((((time.monotonic() if now is None else now)
                                - _sink.stamp) * 1000.0), 1)
                        if _sink else None),
        "stalled": stalled(),
        "last_boundary": ({
            "age_ms": round((((time.monotonic() if now is None else now)
                              - boundary.stamp) * 1000.0), 1),
            "from_track_id": track_id_from(boundary.previous),
            "to_track_id": track_id_from(boundary.current),
            "position_ms": boundary.position_ms,
            "stall_ms": (round(boundary.stall_ms(), 1)
                         if boundary.stall_ms() is not None else None),
            "advanced_from_ms": boundary.advanced_from_ms,
        } if boundary else None),
        "boundaries_seen": len(_boundaries),
        # EVERY boundary still kept, newest first. The last one alone cannot
        # answer "where did the song that just ENDED start", which is exactly
        # what the root sweep's whole-song check asks after a play (a
        # correction taken on a stalled start is the Dopamine defect,
        # 2026-12-01 — services/whole_song_check.py). `stamp_mono` and
        # `song_start_mono` are raw CLOCK_MONOTONIC values: host-wide, so
        # another process on this box can subtract its own clock from them.
        "boundaries": [{
            "stamp_mono": round(b.stamp, 6),
            "age_ms": round((((time.monotonic() if now is None else now)
                              - b.stamp) * 1000.0), 1),
            "from_track_id": track_id_from(b.previous),
            "to_track_id": track_id_from(b.current),
            "position_ms": b.position_ms,
            "stall_ms": (round(b.stall_ms(), 1) if b.stall_ms() is not None else None),
            "advanced_from_ms": b.advanced_from_ms,
            "song_start_mono": (round(b.song_start(), 6)
                                if b.song_start() is not None else None),
        } for b in reversed(_boundaries)],
    }
