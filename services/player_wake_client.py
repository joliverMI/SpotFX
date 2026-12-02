"""THE WAKE — SpotFX notices his music the instant the player moves, and
asks Spotify no more often than it already did.

THE ADMIRAL, 2026-12-01: "Can we improve music detection from pause and
idle with the new timing method? Maybe check the app state every second in
idle?" — and, the same day, the ceiling that bounds the answer: "make sure
we aren't polling the spotify api any more frequently than we do ... we
will get timed out if we poll too often."

WHAT WAS SLOW
-------------
This process asks the Spotify Web API what is playing every 5 s playing,
10 s paused, 30 s idle (`config.py`'s `poll_interval_*`). The Web API is
the authority for song, playlist, context and queue, and that does not
change here. What was wrong is only the WAITING: a resume after a quiet
evening could sit unnoticed for up to 30 s, and a pause for up to 10 s,
with the room running the wrong look for the whole gap.

HOW THIS IS FASTER WITHOUT BEING MORE
-------------------------------------
SPECTRA's player clock already reads his Spotify desktop player's MPRIS
status and track id 20 times a second, locally, with no credential
(`spectra/services/player_clock.py`). This module holds ONE long-polled
loopback read against SPECTRA's own port
(`GET /spectra/api/timing/player-transitions`), so a play, a pause or a
song change arrives here within about one 50 ms sample. It then does
exactly one thing with it: it CUTS THE WAIT SHORT. The poll that follows is
the poll that was already scheduled, moved earlier; its cadence timer
restarts from it like any other poll.

THE FLOOR, WHICH IS THE WHOLE SAFETY ARGUMENT
---------------------------------------------
A wake can never cause a Web API request within `min_gap_s()` — which IS
`settings.poll_interval_playing_ms`, the fastest cadence this process
sustains indefinitely — of the previous request. So:

* The wake path CANNOT produce two requests closer together than the
  ordinary playing cadence, and is therefore always slower than the 500 ms
  end-of-song burst this process already runs.
* Inside any window, the requests the wake adds replace scheduled ones
  rather than joining them: when it fires, the next scheduled poll is a
  full interval after the poll it caused, not after the one before it.
* During the end-of-song burst (500 ms) the floor is never reached, so the
  wake is inert exactly where the cadence is already fastest.
* A pause/resume fidget cannot multiply into requests: at most one per
  `min_gap_s()`, whatever the player does.

When a wake arrives inside the floor it is not thrown away — the wait is
DEFERRED to the earliest instant the floor allows (`"wake-floor"`), which
is the brief's "reset/defer the cadence timer" and is still never faster
than the playing cadence. `tests/test_spotify_poll_rate_unchanged.py`
drives event streams (including rapid toggling) through this and asserts
the floor holds.

THREE MORE ADMISSION RULES, EACH CLOSING A WAY TO WASTE A POLL
--------------------------------------------------------------
1. ONE WAKE PER TRANSITION. The transition counter SPECTRA publishes is
   the identity of an edge; a seq already seen is never acted on twice, and
   a pending wake that gets consumed is cleared.
2. THE EDGE MUST BE RECENT. `MAX_TRANSITION_AGE_S` throws out an edge from
   before we were listening — a SpotFX restart, a SPECTRA restart that
   reset the counter, a lane that was unreachable for a minute. This is why
   there is no separate "first contact" case: an old edge is just an old
   edge.
3. THE PLAYER MUST BE ONE OF OURS, AND MUST BE THE ONE PLAYING. The edge
   carries the player's own Spotify Connect name (the container's own
   `DEVICE_NAME`), matched against `settings.spotify_device_names`; and a
   wake is refused outright while the Web API's last answer says something
   else is actively playing (`state.on_target_device` False with a playing
   track — he cast to another device). That is the captain's stated limit:
   casting elsewhere falls back to ordinary polling.

WHY A SPURIOUS WAKE IS CHEAP, AND WHY THAT MATTERS
--------------------------------------------------
Everything a wake can do is make this process ask Spotify the question it
asks anyway, up to one interval early. The answer then goes through exactly
the same `fetch_current_track()` path, the same device gate, the same
broadcast. So a wrong wake costs one rate-capped request and changes
nothing else — which is what lets the gates above be cheap local checks
instead of a second cross-process negotiation about who is playing.

PAUSE HANDS THE ROOM BACK THROUGH THE PATH IT ALREADY USES
----------------------------------------------------------
Nothing new is invented for the hand-back. The faster poll writes
`state.current_track.is_playing = False` and broadcasts it, SPECTRA's
bridge reads that one signal exactly as it does today
(`spectra/services/bridge.py`'s `is_playing()`), and the Ambient
music-precedence gate and house lighting act on it on their own existing
rules. This module only makes the signal arrive sooner.

DEGRADATION IS TODAY'S BEHAVIOUR, EVERY TIME
--------------------------------------------
SPECTRA unreachable, SPECTRA older than this route, the lane answering
nonsense, `player_clock_enabled` off, the reader down, the sample stale,
the device not ours: the lane records why, keeps no pending wake, and the
polling loop sleeps the interval it would have slept before this module
existed. There is NO new switch — `player_clock_enabled` is the one switch,
it is his, and it takes effect without a restart of either process.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

import httpx

from config import settings
from models.state import state

logger = logging.getLogger(__name__)

#: How long each long-poll asks SPECTRA to hold. Long enough that an idle
#: evening is one connection rather than a poll loop; short enough that a
#: dead peer, a changed route or a flipped switch is re-learned promptly.
WAIT_MS = 20_000

#: The HTTP timeout: the hold plus headroom. A read timeout equal to the
#: hold would make every quiet round look like a failure.
REQUEST_TIMEOUT_S = WAIT_MS / 1000.0 + 5.0

#: An edge older than this is history, not news (see rule 2 above).
MAX_TRANSITION_AGE_S = 2.0

#: Reader-lane backoff while SPECTRA cannot be reached, same shape as
#: `player_clock`'s own supervisor.
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 30.0

#: How long to wait before asking again once SPECTRA has said the player
#: clock is switched off. Holding a 20 s connection open to be told "still
#: off" forever is pointless; this is slow enough to cost nothing and fast
#: enough that switching it on is live within half a minute.
IDLE_WHEN_OFF_S = 30.0

WAKE_KINDS = ("play", "track", "pause")

_pending: str = ""
_pending_kind_at: Optional[float] = None
_seen_seq: Optional[int] = None
_last_poll_mono: Optional[float] = None
_lane_up: bool = False
_last_error: str = ""
_admitted: int = 0
_quiet: int = 0
_refusals: dict[str, int] = {}
_woke: dict[str, int] = {}
_warned_no_device_name: bool = False
_wake_event: Optional[asyncio.Event] = None


def reset_for_tests() -> None:
    """Drop every module global. Colocated with the state it resets, the
    same discipline `spectra/services/player_clock.py` keeps — this module
    is reached from a production surface (the Spotify polling loop), so a
    pending wake left behind by one test would cut the next test's wait."""
    global _pending, _pending_kind_at, _seen_seq, _last_poll_mono, _lane_up
    global _last_error, _admitted, _quiet, _refusals, _woke
    global _warned_no_device_name, _wake_event
    _pending = ""
    _pending_kind_at = None
    _seen_seq = None
    _last_poll_mono = None
    _lane_up = False
    _last_error = ""
    _admitted = 0
    _quiet = 0
    _refusals = {}
    _woke = {}
    _warned_no_device_name = False
    _wake_event = None


# ── the floor ───────────────────────────────────────────────────────────
def min_gap_s() -> float:
    """THE SHORTEST GAP A WAKE MAY LEAVE BETWEEN TWO WEB API REQUESTS.

    Derived from `settings.poll_interval_playing_ms` rather than written as
    its own number, so the claim stays true by construction: the wake path
    never asks Spotify more often than this process's own ordinary playing
    cadence, whatever he sets that cadence to."""
    return max(0.0, float(settings.poll_interval_playing_ms) / 1000.0)


def note_poll(now: Optional[float] = None) -> None:
    """Stamp a Web API request. Called by the polling loop immediately
    after the request returns, for EVERY poll — scheduled or woken,
    successful or failed — because the thing the floor measures is requests
    made, not answers liked."""
    global _last_poll_mono
    _last_poll_mono = time.monotonic() if now is None else float(now)


def last_poll_mono() -> Optional[float]:
    return _last_poll_mono


def pending() -> str:
    """The kind of the wake waiting to be spent, or "" for none."""
    return _pending


def _event() -> asyncio.Event:
    """The nudge that lets a sleeping polling loop find out about a wake
    without ticking. Created lazily and never bound to a loop at import
    time; `_pending` is the authority, so a missed set costs at most one
    sleep round, never a lost wake."""
    global _wake_event
    if _wake_event is None:
        _wake_event = asyncio.Event()
    return _wake_event


def _refuse(reason: str) -> str:
    _refusals[reason] = _refusals.get(reason, 0) + 1
    logger.debug("player wake: refused (%s)", reason)
    return ""


def _device_is_ours(name: str) -> bool:
    global _warned_no_device_name
    wanted = [n.lower() for n in settings.spotify_device_names]
    text = (name or "").strip().lower()
    if not text:
        # The reader has not said hello, or his player image carries no
        # DEVICE_NAME. Refused rather than waved through — the captain's
        # limit is explicit — but SAID ONCE at warning level, because the
        # failure mode of a silent refusal here is a feature that looks
        # built and never fires.
        if not _warned_no_device_name:
            _warned_no_device_name = True
            logger.warning(
                "player wake: SPECTRA reports no player device name, so every "
                "wake is refused (expected one of %s) — the player clock's "
                "reader has not said hello yet, or its container sets no "
                "DEVICE_NAME", settings.spotify_device_names)
        return False
    return text in wanted


def _cast_elsewhere() -> bool:
    """Is the Web API's last answer that something OTHER than one of our
    devices is actively playing? `state.on_target_device` is the gate the
    rest of this process already uses for exactly that question
    (`api/spotify_client.py` sets it from the device name and the playing
    flag), so this reads it rather than inventing a second opinion."""
    track = state.current_track
    return bool(track is not None and track.is_playing
                and not state.on_target_device)


def consider(block: Any, now: Optional[float] = None) -> str:
    """Decide whether one transition block earns a wake, and arm it if so.
    Returns the kind armed, or "" with the refusal recorded.

    The pure half of this module: every admission rule in the docstring is
    here, and a test can drive the whole event stream through it without a
    socket, a clock or a loop."""
    global _pending, _pending_kind_at, _seen_seq, _admitted, _quiet
    moment = time.monotonic() if now is None else float(now)
    if not isinstance(block, dict):
        return _refuse("malformed")
    seq = block.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool):
        return _refuse("malformed")
    if seq == _seen_seq:
        # NOT A REFUSAL — the ordinary quiet round. A long poll that timed
        # out brings back the same counter, which is the overwhelmingly
        # common case; counting it beside the real refusals would bury the
        # one signal this record exists to give.
        _quiet += 1
        return ""
    _seen_seq = seq
    kind = str(block.get("kind") or "")
    if kind not in WAKE_KINDS:
        return _refuse("no-transition")
    if not block.get("enabled"):
        return _refuse("reader-off")
    if block.get("state") != "fresh":
        return _refuse("not-fresh")
    age_ms = block.get("age_ms")
    if not isinstance(age_ms, (int, float)) or isinstance(age_ms, bool):
        return _refuse("no-age")
    if float(age_ms) > MAX_TRANSITION_AGE_S * 1000.0:
        return _refuse("too-old")
    if not _device_is_ours(str(block.get("player_device_name") or "")):
        return _refuse("other-player")
    if _cast_elsewhere():
        return _refuse("cast-elsewhere")
    _pending = kind
    _pending_kind_at = moment
    _admitted += 1
    try:
        _event().set()
    except Exception:                                   # noqa: BLE001
        pass            # the nudge is optional; `_pending` is the authority
    logger.debug("player wake: %s armed (seq=%s)", kind, seq)
    return kind


def _spend(outcome: str) -> None:
    """Record what the armed wake actually bought, and clear it. The log
    line is written HERE and not where the wake was armed, because "armed"
    is not an outcome: inside the end-of-song burst a wake is routinely
    absorbed without moving a single request, and a line claiming
    otherwise would misreport the one thing this feature is judged on."""
    global _pending, _pending_kind_at
    _woke[outcome] = _woke.get(outcome, 0) + 1
    if outcome in ("wake", "wake-floor"):
        logger.info("player wake: %s — Spotify poll brought forward (%s)",
                    _pending or "?", outcome)
    else:
        logger.debug("player wake: %s absorbed by the cadence", _pending or "?")
    _pending = ""
    _pending_kind_at = None
    ev = _wake_event
    if ev is not None:
        ev.clear()


async def _default_waiter(timeout: float) -> None:
    try:
        await asyncio.wait_for(_event().wait(), timeout=max(0.0, timeout))
    except (asyncio.TimeoutError, TimeoutError):
        pass
    finally:
        ev = _wake_event
        if ev is not None:
            ev.clear()


async def sleep_until_next_poll(interval_s: float, *,
                                sleep: Any = None,
                                clock: Any = None,
                                waiter: Any = None) -> str:
    """WAIT THE CADENCE, UNLESS THE PLAYER MOVED — the one call the Spotify
    polling loop makes in place of `asyncio.sleep(interval)`.

    Returns what ended the wait:
        "scheduled"   the interval ran out, exactly as it does today.
        "wake"        a transition arrived and the floor was already clear.
        "wake-floor"  a transition arrived inside the floor, so the wait was
                      deferred to the earliest instant the floor allows.
        "absorbed"    a transition arrived whose floor lands after the
                      scheduled poll anyway — nothing to bring forward, so
                      it is spent and the cadence is left alone.

    The floor means this call can SHORTEN a wait but can never shorten the
    gap between two Web API requests below `min_gap_s()`.

    `sleep`, `clock` and `waiter` are the test seam — the default waiter is
    an `asyncio.Event` so an idle loop costs nothing at all, and a fake
    waiter lets a test drive the whole decision tree on a virtual clock."""
    sleeper = asyncio.sleep if sleep is None else sleep
    ticker = time.monotonic if clock is None else clock
    wait_for_wake = _default_waiter if waiter is None else waiter
    deadline = ticker() + max(0.0, float(interval_s))
    while True:
        now = ticker()
        remaining = deadline - now
        if remaining <= 0:
            return "scheduled"
        if _pending:
            floor = (_last_poll_mono if _last_poll_mono is not None
                     else now) + min_gap_s()
            if floor <= now:
                _spend("wake")
                return "wake"
            if floor < deadline:
                await sleeper(floor - now)
                _spend("wake-floor")
                return "wake-floor"
            _spend("absorbed")
            continue
        await wait_for_wake(remaining)


# ── the lane ────────────────────────────────────────────────────────────
def endpoint() -> str:
    """SPECTRA's own port, NOT `services/spectra_proxy.py` — a proxied read
    shares this process's event loop (see that module's docstring), so it
    would go blind exactly when this process is busy, which is when a wake
    matters most. Same reasoning, same address shape, as
    `services/player_boundary.py` and
    `services/spectra_liveness_reconciler.py`."""
    return (f"http://127.0.0.1:{settings.spectra_port}"
            f"/spectra/api/timing/player-transitions")


async def ask_once(client_factory: Any = None) -> Optional[dict]:
    """One long-polled read. None whenever nothing usable came back — an
    unreachable SPECTRA, a SPECTRA without this route, a timeout, a body
    that is not a dict. Never raises: a failing lane must never take the
    Spotify polling loop down with it."""
    global _last_error
    factory = client_factory
    params = {"since": _seen_seq if _seen_seq is not None else -1,
              "wait_ms": WAIT_MS}
    try:
        if factory is None:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S) as client:
                resp = await client.get(endpoint(), params=params)
        else:
            async with factory() as client:
                resp = await client.get(endpoint(), params=params)
        body = resp.json()
    except Exception as exc:                            # noqa: BLE001
        _last_error = f"{type(exc).__name__}: {exc}"[:200]
        logger.debug("player wake: could not reach SPECTRA (%r)", exc)
        return None
    if not isinstance(body, dict):
        _last_error = "non-dict body"
        return None
    _last_error = ""
    return body


async def run_supervised(*, sleep: Any = None, clock: Any = None,
                         client_factory: Any = None,
                         rounds: Optional[int] = None) -> None:
    """The lane: one long-polled read after another, forever.

    Bounded backoff while SPECTRA is unreachable and a slow recheck while
    the player clock is switched off, so neither a down peer nor a shipped
    default costs anything. `rounds` bounds the loop for tests."""
    global _lane_up
    sleeper = asyncio.sleep if sleep is None else sleep
    ticker = time.monotonic if clock is None else clock
    backoff = BACKOFF_MIN_S
    done = 0
    logger.info("player wake lane started (%s)", endpoint())
    while rounds is None or done < rounds:
        done += 1
        block = await ask_once(client_factory)
        if block is None:
            _lane_up = False
            await sleeper(backoff)
            backoff = min(backoff * 2.0, BACKOFF_MAX_S)
            continue
        if not isinstance(block.get("seq"), int) or \
                isinstance(block.get("seq"), bool):
            # A 200 with a body this lane cannot read — a SPECTRA whose
            # route answers something else entirely. Treated as a failed
            # round, backoff and all, because asking again immediately
            # would be a tight loop against a peer that cannot help.
            _lane_up = False
            consider(block, ticker())           # records the refusal
            await sleeper(backoff)
            backoff = min(backoff * 2.0, BACKOFF_MAX_S)
            continue
        _lane_up = True
        backoff = BACKOFF_MIN_S
        consider(block, ticker())
        if not block.get("enabled"):
            await sleeper(IDLE_WHEN_OFF_S)


def diagnostics() -> dict:
    """What this lane has actually done, for a log line or a test. Counts
    every refusal by reason, because the question a reader of this feature
    asks first is "why did it not fire", and a reason nobody counted is a
    question nobody can answer."""
    return {
        "lane_up": _lane_up,
        "endpoint": endpoint(),
        "min_gap_ms": round(min_gap_s() * 1000.0, 1),
        "seen_seq": _seen_seq,
        "pending": _pending,
        "pending_age_ms": (None if _pending_kind_at is None else
                           round((time.monotonic() - _pending_kind_at) * 1000.0, 1)),
        "admitted": _admitted,
        "quiet_rounds": _quiet,
        "refusals": dict(_refusals),
        "woke": dict(_woke),
        "last_error": _last_error,
        "last_poll_age_ms": (None if _last_poll_mono is None else
                             round((time.monotonic() - _last_poll_mono) * 1000.0, 1)),
    }
