"""THE TIMING READ — what SPECTRA currently believes about how far his
sound is running behind.

    GET /api/timing/effects-fire-later        the state block
    GET /api/timing/effects-fire-later/log    the raw series (drift picture)
    GET /api/timing/speaker-clock             every delay term live
    GET /api/timing/player-transitions        hold until the player moves
    POST /api/timing/speaker-clock/calibrate  take one calibration

THE READS ARE READS. THERE IS DELIBERATELY NO WRITE FOR RIVER'S NUMBER:
River pushes
nothing into SPECTRA — it PUBLISHES on its own loopback surface and SPECTRA
subscribes (one SSE subscriber for the steps, one 15 s poll for the ramp —
spectra/services/known_buffer.py). An inbound push route was in the first
plan for this and was DROPPED once River's surface was known; do not add
one back without a contract change on River's side, because a second way
in is a second thing that can disagree about the current reading.

The ONE write here is the speaker clock's calibration, which STARTS a
measurement and stores its own file — never a room control, never
`av_sync_lead_ms`, never anything of his.

Open, like every other read in this app. The two authenticated routes in
SPECTRA (`/api/night-run/{start,abort}`) carry a secret because they are
pushes that START something OUTSIDE this process; this one only watches
what is already playing and writes a file of its own.
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from spectra.services import known_buffer, player_wake, speaker_clock

router = APIRouter(prefix="/api/timing", tags=["spectra-timing"])


@router.get("/effects-fire-later")
def get_effects_fire_later() -> dict:
    """The state block — the same shape `GET /api/engine/status` carries
    as `known_buffer`, built by the same function so the two can never
    describe his room differently."""
    return known_buffer.state()


@router.get("/effects-fire-later/log")
def get_effects_fire_later_log(limit: int = 500) -> dict:
    """The tail of the raw series SPECTRA has logged, oldest first. This is
    what makes a slowly-ramping buffer and its drains visible over days;
    the state block above is only ever the current instant."""
    return {"readings": known_buffer.read_log(max(1, min(int(limit), 5000)))}


@router.get("/speaker-clock")
def get_speaker_clock() -> dict:
    """EVERY DELAY TERM LIVE — the diagnostics surface for the player's own
    clock (the Admiral's plan, 2026-12-01).

    The same shape `GET /api/engine/status` carries as `speaker_clock`,
    built by the same function so the two can never describe his room
    differently. It names, in one read: the player's position and how old
    it is, the song boundary and how long ago the player saw it, the
    player's own output-sink latency (read and reported, NOT applied — see
    `spectra/services/speaker_clock.py`'s SINK section), River's published
    buffer, the snapserver stream buffer, the Effects Host client latency,
    the composed total, the reference the applied delta is measured from,
    which of the two clocks the show is actually running on, and the stored
    calibration beside all of it.

    A read, like every other read in this app."""
    return speaker_clock.state()


@router.get("/player-transitions")
async def get_player_transitions(since: int = -1, wait_ms: int = 0) -> dict:
    """HOLD UNTIL THE PLAYER PLAYS, PAUSES OR CHANGES SONG — the one read
    SpotFX uses to notice his music without asking Spotify more often (the
    Admiral, 2026-12-01: "Can we improve music detection from pause and
    idle with the new timing method?").

    A LONG-POLLED READ, which is the whole point: the caller passes the
    transition counter it last saw and is held — up to
    `player_wake.MAX_WAIT_S` — until that counter moves, so a resume from
    idle reaches the other process within about one 50 ms sample on ONE
    idle loopback connection, instead of either process polling the other
    twenty times a second to find out. `wait_ms=0` answers immediately,
    which is what a diagnostic read wants.

    It is a READ, and it is this direction on purpose: SPECTRA owns the
    reader and SpotFX owns the Spotify polling, so SpotFX asks (the
    `services/player_boundary.py` direction) and nothing here pushes into
    the other process — see `spectra/services/player_wake.py`'s own
    docstring, and `spectra/services/bridge.py`'s one-directional contract
    for why a push would be the wrong shape.

    A timeout answers with the current block rather than an error: "nothing
    moved, and here is why nothing could have" (the lane off, the reader
    down, the sample stale) is the information the caller needs to fall
    back to its own cadence, and there is deliberately no second route to
    ask for it.

    Open, like every other read on this router. It cannot start, stop,
    skip or pause anything, and it reads no store of his."""
    return await player_wake.wait_for_transition(int(since), float(wait_ms) / 1000.0)


class CalibrateRequest(BaseModel):
    """How long to watch. The default is the routine's own
    `DEFAULT_SECONDS`; the bounds exist so a mistyped number cannot hold a
    request open for an hour."""
    seconds: float = Field(default=0.0, ge=0.0, le=600.0)


@router.post("/speaker-clock/calibrate")
async def post_speaker_clock_calibrate(body: CalibrateRequest | None = None) -> dict:
    """TAKE ONE CALIBRATION, while his music plays.

    THE ONLY WRITE ON THIS ROUTER, and it writes one file of its own
    (`storage/spectra/speaker_clock.json`) — never a room control, never
    `av_sync_lead_ms`, never anything of his. It is a POST because it
    STARTS something and stores a result; a read could not.

    The run observes whatever is already playing and REFUSES, with its own
    named reason, when the window was not usable — a refusal is stored as
    `last_refusal` and never replaces an applied calibration. It cannot
    play, pause or skip anything: see
    `spectra/services/speaker_clock_calibration.py`.

    Returns the record either way, plus the state block as it reads
    immediately afterwards, so a caller sees what the calibration changed."""
    from spectra.services import speaker_clock_calibration as calibration
    seconds = (body.seconds if body and body.seconds else
               calibration.DEFAULT_SECONDS)
    record = await calibration.run(seconds=seconds)
    return {"calibration": record.as_dict(), "state": speaker_clock.state()}
