"""
SpotFX — Debug API router.

Endpoints used exclusively by the Advanced-Mode-only /debug.html page.
Kept separate from audio_shape_router so removing the page (or hiding it
in non-advanced installs) is a one-import change in main.py.
"""
from fastapi import APIRouter, Query

from api import ledfx_client
from services import player_wake_client
from services.auto_offset_service import auto_offset_service

router = APIRouter(prefix="/api/debug", tags=["debug"])


@router.get("/ledfx-health")
async def ledfx_health():
    """LedFX load-governor state: circuit-breaker status, counters, and the
    recent load-shed event ring buffer (frames held by the semaphore, breaker
    trips, recoveries). The buffer lives server-side so the Debug page shows
    the last several events even if it wasn't open when they happened."""
    return ledfx_client.get_health()


@router.get("/player-wake")
async def player_wake():
    """THE WAKE's own record (services/player_wake_client.py): is the lane
    up, which transition counter it has seen, how long since the last
    Spotify request, and — the field this read exists for — every refusal
    counted BY REASON.

    The first question anyone asks about this feature is "why did it not
    fire", and a reason nobody counted is a question nobody can answer:
    `reader-off`, `not-fresh`, `other-player`, `cast-elsewhere`, `too-old`,
    `no-transition`, `malformed`. A repeated seq is a QUIET ROUND, not a
    refusal — it is counted separately as `quiet_rounds`, since burying it
    beside the real refusals would hide them. A read, and it can arm
    nothing — it only reports."""
    return player_wake_client.diagnostics()


@router.get("/xcorr-frames")
async def xcorr_frames(uri: str = Query(...)):
    """Return the most recent xcorr-captured frames for `uri`. Empty arrays
    when xcorr is not currently watching this URI (the matcher has gone idle
    after lock-and-stop, or no xcorr task is running). The Debug page polls
    this every ~1.5s to render the live shape overlay."""
    return auto_offset_service.get_live_frames(uri)
