"""THE PLAYER'S TRANSITIONS, PUBLISHED FOR THE OTHER PROCESS — the Admiral,
2026-12-01: "Can we improve music detection from pause and idle with the new
timing method? Maybe check the app state every second in idle?"

Better than once a second, and without one extra Spotify Web API request.

WHAT THE PROBLEM ACTUALLY WAS
-----------------------------
SpotFX asks the Spotify Web API what is playing every 5 s while playing,
10 s paused and 30 s idle (root `config.py`'s `poll_interval_*`). So a
resume after a quiet evening could go unnoticed for up to 30 s, and a pause
for up to 10 s — the show kept running the old look either way. Asking
Spotify more often is the one thing not on the table (he set that ceiling
himself: "we will get timed out if we poll too often").

But the player's own clock already knows. `player_clock.py` reads MPRIS
`PlaybackStatus`, `Position` and `mpris:trackid` straight off his Spotify
desktop player 20 times a second, locally, with no credential and no
network. A play, a pause or a song change is therefore visible HERE within
one 50 ms sample. This module is the part that turns those samples into the
three EDGES another process can act on, and nothing more.

WHO DOES WHAT, AND WHY IT IS THIS WAY ROUND
-------------------------------------------
SPECTRA owns the reader; SpotFX owns the polling. So this side PUBLISHES a
transition and the other side READS it, exactly like every other seam
across the split: `spectra/services/bridge.py` is one-directional by
contract ("Spot-effects is not modified and never called with a mutation"),
and `services/player_boundary.py` is the precedent in this direction — one
loopback GET from root against SPECTRA's own port. Nothing here pushes, and
nothing here can make the other process do anything: all a transition can
cause is a Web API poll that was going to happen anyway, moved earlier.
The admission rules — the debounce, the floor under the request rate and
the device limit — live on the SpotFX side with the polling they govern
(`services/player_wake_client.py`).

THE THREE EDGES
---------------
    "play"    the player went from not-Playing (or unknown) to Playing.
    "track"   `mpris:trackid` changed WHILE playing — a song boundary, or
              a Next he pressed mid-song.
    "pause"   the player went from Playing to not-Playing, AND stayed
              there for `PAUSE_SETTLE_S`.

WHAT IS DELIBERATELY NOT AN EDGE
--------------------------------
* **A seek.** Nothing here reads `Position`; only the status and the track
  id. Scrubbing around inside a song publishes nothing.
* **A pause that did not hold.** His player produces brief `Paused` blips
  around a track change, and a pause/resume fidget is a human hand on a
  keyboard, not a change of mind about the room. A pause is published only
  after it has survived `PAUSE_SETTLE_S`; a resume inside that window
  cancels it and publishes nothing at all, so a burst of toggling settles
  to one edge or none.
* **A track change while paused.** No music starts, so there is nothing for
  the show to be late for; the paused cadence (10 s) catches it. This also
  keeps a paused scrub through a playlist from publishing an edge per song.
* **Staleness.** A reader that has gone quiet is not a pause. While
  `player_clock` is anything but `fresh` this module holds its last known
  state and publishes nothing; when the reader comes back, a state that
  differs from the held one publishes ONE edge rather than pretending the
  gap did not happen.

DEGRADATION IS THE DEFAULT, NOT A FALLBACK
------------------------------------------
`player_clock_enabled` off (the shipped default) means no samples, no
baseline and no edges, and the block says so. The reader down, the reader
stale, the player silent: no edges. Every one of those is a block the
other side reads as "nothing to act on", and SpotFX then polls on exactly
the cadence it polls on today. There is no new switch for any of this —
`player_clock_enabled` is the one switch, it is his, and it takes effect
without a restart.

NOBODY TICKS THIS BUT A WAITER
------------------------------
`observe()` is driven by `wait_for_transition()`, i.e. by whoever is
waiting. There is no background task: an edge nobody is listening for is
an edge nobody needed, and a second always-on 20 Hz lane in this process
would cost more than it could ever be worth. The consequence is honest and
bounded — while nothing waits, nothing is recorded, and the first
`observe()` after a gap publishes at most one edge for whatever changed
during it.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from spectra.services import player_clock

logger = logging.getLogger(__name__)

#: How long a pause must hold before it is published. CHOSEN AGAINST THE
#: MEASURED PLAYER, not from a feeling: the thing this has to ride out is
#: his player's brief `Paused` blip around a track change, and the pins
#: `player_clock.Boundary` measured live on 2026-12-01 are 0.20-6.90 s of
#: `Position = 0` WHILE PLAYING — a status blip, by contrast, is one or two
#: 50 ms samples. Half a second is ten samples: far past any blip, and
#: still twenty times faster than the 10 s paused cadence it replaces.
PAUSE_SETTLE_S = 0.5

#: How often a waiter re-reads the player's samples. The reader itself
#: produces 20 a second, so looking faster than that can only find the same
#: sample twice.
TICK_S = 0.05

#: The longest a waiter may be held, whatever it asks for.
MAX_WAIT_S = 30.0

KIND_PLAY = "play"
KIND_TRACK = "track"
KIND_PAUSE = "pause"
WAKE_KINDS = (KIND_PLAY, KIND_TRACK, KIND_PAUSE)

# ── module state ────────────────────────────────────────────────────────
# In-memory only, the same class as `player_clock`'s own: a restart has
# heard nothing from the player, and that is both the honest answer and the
# safe one (no baseline means no edge until one is established).
_seq: int = 0
_kind: str = ""
_at: Optional[float] = None
_known_playing: Optional[bool] = None
_known_track: Optional[str] = None
_have_baseline: bool = False
_pause_since: Optional[float] = None


def reset_for_tests() -> None:
    """Drop every module global. Colocated with the state it resets, the
    same discipline `player_clock.reset_for_tests()` keeps."""
    global _seq, _kind, _at, _known_playing, _known_track
    global _have_baseline, _pause_since
    _seq = 0
    _kind = ""
    _at = None
    _known_playing = None
    _known_track = None
    _have_baseline = False
    _pause_since = None


def _drop_baseline() -> None:
    global _have_baseline, _known_playing, _known_track, _pause_since
    _have_baseline = False
    _known_playing = None
    _known_track = None
    _pause_since = None


def _publish(kind: str, now: float) -> str:
    global _seq, _kind, _at
    _seq += 1
    _kind = kind
    _at = now
    logger.debug("player wake: %s (seq=%d)", kind, _seq)
    return kind


def settings_snapshot() -> Any:
    """His room controls, read once. Imported inside the function so this
    module stays importable from anywhere, the same cold-start discipline
    `player_clock._settings()` keeps."""
    from spectra.services.room_controls import load_room_controls
    return load_room_controls()


def seq() -> int:
    """The transition counter. Bumped once per published edge, never
    reset while the process lives — a reader compares it against what it
    last saw rather than trusting a timestamp."""
    return _seq


def observe(now: Optional[float] = None, st: Any = None) -> Optional[str]:
    """Read the player's current sample and publish an edge if there is
    one. Returns the kind published, or None.

    Idempotent between samples: called twice against the same sample the
    second call finds nothing changed and publishes nothing, which is what
    lets several waiters drive it without multiplying edges."""
    global _known_playing, _known_track, _have_baseline, _pause_since
    moment = time.monotonic() if now is None else float(now)

    if not player_clock.enabled(st):
        # The lane is OFF. Dropping the baseline means switching it on
        # re-learns where the player is instead of comparing against a
        # state from before it was off and firing a spurious edge.
        _drop_baseline()
        return None

    if player_clock.ladder_state(moment, st) != player_clock.STATE_FRESH:
        # Not a pause, not a play: we simply did not hear. Hold everything.
        return None

    playing = player_clock.is_playing()
    if playing is None:
        return None
    track = player_clock.track_id()

    if not _have_baseline:
        _have_baseline = True
        _known_playing = playing
        _known_track = track
        _pause_since = None
        return None

    if not playing:
        if _known_playing:
            if _pause_since is None:
                _pause_since = moment
                return None
            if moment - _pause_since < PAUSE_SETTLE_S:
                return None
            _known_playing = False
            _known_track = track
            _pause_since = None
            return _publish(KIND_PAUSE, moment)
        # Already known paused. A track id moving under a paused player is
        # not an edge (see the module docstring) — just keep up with it so
        # the resume does not read as a song change as well as a play.
        _known_track = track
        return None

    _pause_since = None          # a resume cancels an unsettled pause
    if not _known_playing:
        _known_playing = True
        _known_track = track
        return _publish(KIND_PLAY, moment)
    if track != _known_track:
        _known_track = track
        return _publish(KIND_TRACK, moment)
    return None


def state(now: Optional[float] = None, st: Any = None) -> dict:
    """The block the other process reads. Everything it needs to decide
    whether to act, and nothing it would have to guess at: what the last
    edge was, how long ago, whether the lane is even on, how fresh the
    sample behind it is, and which player this is."""
    moment = time.monotonic() if now is None else float(now)
    try:
        state_ = st if st is not None else settings_snapshot()
        enabled = player_clock.enabled(state_)
        ladder = player_clock.ladder_state(moment, state_)
    except Exception:                                   # noqa: BLE001
        enabled, ladder = False, player_clock.STATE_DISABLED
    return {
        "seq": _seq,
        "kind": _kind,
        "age_ms": (round((moment - _at) * 1000.0, 1) if _at is not None else None),
        "enabled": bool(enabled),
        "state": ladder,
        "is_playing": player_clock.is_playing(),
        "track_id": player_clock.track_id(),
        "player_device_name": player_clock.device_name(),
        "pause_settle_ms": round(PAUSE_SETTLE_S * 1000.0, 1),
        "tick_ms": round(TICK_S * 1000.0, 1),
    }


async def wait_for_transition(since: int, wait_s: float, *,
                              tick_s: float = TICK_S,
                              sleep: Any = None,
                              clock: Any = None,
                              st: Any = None) -> dict:
    """Hold until the transition counter leaves `since`, or `wait_s`
    expires — then answer with `state()` either way.

    A timeout is not an error and not an absence of information: the block
    it returns is the current truth about the player, which is how the
    reader notices that the lane went off or stale without a second route
    to ask. `sleep` and `clock` are the test seam; `since` outside the
    counter's own history (a SPECTRA that restarted under a long-lived
    reader) simply answers at once, and the reader's own age gate is what
    stops that answer being mistaken for a fresh edge."""
    sleeper = asyncio.sleep if sleep is None else sleep
    ticker = time.monotonic if clock is None else clock
    # ONE SETTINGS SNAPSHOT PER ROUND. `load_room_controls()` is an
    # uncached disk read plus migrations plus a model build, so reading it
    # on every 50 ms tick would be the most expensive thing in this lane by
    # orders of magnitude. The cost of snapshotting is that his switch is
    # seen at the start of the next round rather than mid-round — at most
    # one round's delay on a knob whose only effect is whether a poll that
    # was going to happen happens sooner.
    state_ = st if st is not None else settings_snapshot()
    budget = max(0.0, min(float(wait_s), MAX_WAIT_S))
    deadline = ticker() + budget
    step = max(0.001, float(tick_s))
    while True:
        observe(ticker(), state_)
        if _seq != since:
            return state(ticker(), state_)
        now = ticker()
        if now >= deadline:
            return state(now, state_)
        await sleeper(min(step, deadline - now))
