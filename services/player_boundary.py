"""WHERE DID THIS SONG'S AUDIO ACTUALLY BEGIN — the root sweep's one read of
SPECTRA's player clock (the Admiral, 2026-12-01: "shouldn't our new Spotify
timing solve a lot of the offset stuff?").

WHY THIS EXISTS
---------------
The sweep's capture clock is `song_start = fetched_at − progress_ms/1000`,
taken from a 5 s Spotify Web API poll and extrapolated forward
(`models/state.py`). On his blended playlist the player flips
`mpris:trackid` and then holds `Position = 0` with `PlaybackStatus = Playing`
for up to 6.9 s while the PREVIOUS song's tail is still rendering (measured
live, 2026-12-01 — `spectra/services/player_clock.py`'s `Boundary`
docstring). Through an interpolated poll that stall is invisible: every
frame timestamp of the capture is one stall too large, and the whole song
then agrees at −(the stall). On 2026-12-01T18:32:59Z that is exactly what
happened to Dopamine — the whole-song check voted −5850 ms over 18 of 19
windows at r 0.96 and saved it, and the correct offset was the −71 ms it
replaced.

MPRIS is the only clock that can see the stall, and it lives in the other
process. So this module asks SPECTRA, once, after a play has ended: when did
this song's audio really start? The answer is a monotonic instant, which is
directly comparable with the sweep's own `song_start` because
CLOCK_MONOTONIC is host-wide — SPECTRA publishes the raw stamps for exactly
this reason (`player_clock.Boundary.song_start`).

WHAT IT IS NOT
--------------
* NOT a clock, and never the show's clock. One HTTP GET per finished play,
  off the sweep's hot path, inside the whole-song check's own task.
* NOT a Spotify Web API request. It reads SPECTRA's own diagnostics read;
  nothing here adds a single request to the cadence his `config.py` caps.
* NOT a dependency. An unreachable, disabled or silent player clock returns
  None, every caller treats None as "nothing vouched for this play", and the
  whole-song check judges the play exactly as it did before this module
  existed (outside a mix Set List — `services/whole_song_check.py`'s
  provenance gates own that decision, not this file).
* NOT a write. There is no POST here, and nothing in this module can touch
  his player, his lights or his store.

Read directly against SPECTRA's own port, not through
`services/spectra_proxy.py`, for the reason that module's docstring gives:
a proxied read shares THIS process's event loop, so it would go blind
exactly when this process is busy — which, at the end of a play, it is.

DEPLOY ORDER, AND WHY IT IS NOT A GATE
---------------------------------------
The boundary LIST this reads was added to `player_clock.state()` in the same
change, so a SPECTRA that has not been restarted yet publishes only its
`last_boundary` — which answers whenever the boundary into the song is still
the most recent one, and otherwise answers nothing. Nothing breaks either
way: no reading means no clock gate, and the whole-song check's other two
gates (`short_play`, `blend_unverified`) need nothing from this module and
are what refuse the Dopamine play on the root process alone. Restarting
SPECTRA only ADDS the clock gate's precision.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

import httpx

from config import settings

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_S = 2.0

#: How far a boundary's own song-start may sit from the capture clock's zero
#: and still be accepted as describing THIS play. Generous on purpose: the
#: skew it exists to measure is seconds, and the only thing this bound has to
#: rule out is an EARLIER play of the same song still in the kept list (the
#: player keeps 20 boundaries, and he replays songs within one set). A whole
#: song is minutes; 60 s cannot confuse two plays of one track.
MATCH_WINDOW_S = 60.0


@dataclass(frozen=True)
class CaptureClockCheck:
    """What the player's own clock says about one play's capture clock.

    `skew_ms` is the capture clock's zero MINUS the instant the song's audio
    began. Negative means the capture started BEFORE the song did — a start
    stall, the previous song still playing — which is Dopamine's −5850 ms."""
    skew_ms: int
    stall_ms: Optional[int]
    source: str = "the player's own clock"


def _track_id(uri: str) -> str:
    """The bare Spotify track id MPRIS reports, from a `spotify:track:…`
    URI. Returns the input unchanged when it is already bare."""
    return uri.rsplit(":", 1)[-1].strip()


async def _player_block() -> Optional[dict]:
    url = (f"http://127.0.0.1:{settings.spectra_port}"
           f"/spectra/api/timing/speaker-clock")
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_S) as client:
            resp = await client.get(url)
        body = resp.json()
    except Exception as exc:                        # noqa: BLE001
        logger.debug("player boundary: could not reach SPECTRA (%r)", exc)
        return None
    player = body.get("player") if isinstance(body, dict) else None
    return player if isinstance(player, dict) else None


def check_from_state(player: Optional[dict], uri: str, song_start_mono: float,
                     *, now_mono: Optional[float] = None) -> Optional[CaptureClockCheck]:
    """Pure half: the player-clock block, the song, and the capture clock's
    zero in, one `CaptureClockCheck` or None out.

    None whenever nothing can be said — the clock is off, SPECTRA was
    unreachable, the reader heard no boundary into this song, or the song
    never actually started (a boundary still pinned has no honest start,
    which is the player clock's own rule and not ours to override).

    `song_start_mono` as SPECTRA publishes it is preferred because it is the
    same CLOCK_MONOTONIC our own `song_start` was taken on, so the two
    subtract exactly; the age-based reconstruction below it is only for a
    SPECTRA that does not publish it yet."""
    if not isinstance(player, dict) or not player.get("enabled"):
        return None
    want = _track_id(uri)
    if not want:
        return None
    now = time.monotonic() if now_mono is None else float(now_mono)
    # `boundaries` is the list this consumer was added for; `last_boundary`
    # alone is what a SPECTRA that has not been restarted with it still
    # publishes, and it answers whenever the boundary INTO this song happens
    # to still be the most recent one. Both are read so this module is not
    # blind between the two deploys.
    rows = list(player.get("boundaries") or [])
    last = player.get("last_boundary")
    if not rows and isinstance(last, dict):
        rows = [last]
    best: Optional[tuple[float, dict]] = None
    for b in rows:
        if not isinstance(b, dict) or str(b.get("to_track_id") or "") != want:
            continue
        start = b.get("song_start_mono")
        if not isinstance(start, (int, float)):
            # Published without the absolute stamp (an older SPECTRA): the
            # age plus our own clock is the same number, one round trip less
            # precise, which at a seconds-scale skew changes nothing.
            age = b.get("age_ms")
            stall = b.get("stall_ms")
            if not isinstance(age, (int, float)) or not isinstance(stall, (int, float)):
                continue
            advanced_from = b.get("advanced_from_ms") or 0.0
            start = (now - float(age) / 1000.0 + float(stall) / 1000.0
                     - float(advanced_from) / 1000.0)
        distance = abs(float(song_start_mono) - float(start))
        if distance > MATCH_WINDOW_S:
            continue
        if best is None or distance < best[0]:
            best = (distance, {**b, "song_start_mono": float(start)})
    if best is None:
        return None
    b = best[1]
    stall = b.get("stall_ms")
    return CaptureClockCheck(
        skew_ms=int(round((float(song_start_mono)
                           - float(b["song_start_mono"])) * 1000.0)),
        stall_ms=(int(round(float(stall))) if isinstance(stall, (int, float)) else None),
    )


async def capture_clock_check(uri: str, song_start_mono: float) -> Optional[CaptureClockCheck]:
    """Ask SPECTRA where this song's audio began and report how far the
    sweep's capture clock sat from it. Never raises; None means nothing
    vouched for this play's clock."""
    try:
        return check_from_state(await _player_block(), uri, song_start_mono)
    except Exception as exc:                        # noqa: BLE001
        logger.debug("player boundary: check failed for %s (%r)", uri, exc)
        return None


def describe(check: Optional[CaptureClockCheck]) -> str:
    """One short phrase for a log line. Every whole-song check says this, so
    the journal shows what the player's own clock contributed to each
    decision — including that it contributed nothing."""
    if check is None:
        return "capture clock unvouched (no player-clock boundary)"
    stall = "" if check.stall_ms is None else f", player stalled {check.stall_ms} ms at the flip"
    return f"capture clock {check.skew_ms:+d} ms from the song's own start{stall}"
