"""THE HOUSE'S SLEEP SIGNAL, AS THE LIGHT SHOW READS IT — Home Assistant's
`input_boolean.sleeping`, read every REFRESH_S by `run_supervised` (started
in spectra/app.py beside the Light Show's own supervisor) and kept here, so
a gate check (`show_output.night_holds_the_room`, asked from the show's
0.25 s tick and as a fire starts) never waits on the network.

WHY. A night run is only one way the house is asleep: it ends when its
captures finish, which can be 3 AM, and from that moment a held automatic
fire with a Home Assistant step would run into a sleeping house. AGENTS.md:
no automated sound or light action while the house is asleep (DJ's review
of PR 634, which asked for exactly this signal).

UNREADABLE IS ASLEEP. No reading yet, a failed read, a state that is
neither "on" nor "off", or a reading older than STALE_S all answer as
asleep — the precedent of SpotFX's Absorb capture lane
(services/absorb_lane.py), which stops on an unknown sleep flag. What it
costs is bounded: the rule 1.47 carve-out it feeds holds only an automatic
fire of a set with a Home Assistant step (show_actions.held_by_gate), never
a set of light steps alone and never a press. With SPECTRA_HA_URL unset
every read answers "not configured" and so reads as asleep, so such a fire
waits there — and its Home Assistant step could not run anyway.

READ ONLY: one `ha_client.get_state` a minute, which never raises.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

SLEEPING_ENTITY = "input_boolean.sleeping"
REFRESH_S = 60.0
STALE_S = 150.0
"""Two and a half refreshes: one slow or failed read is not yet stale."""

_clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Reading:
    sleeping: Optional[bool]
    detail: str
    at: float


_last: Optional[Reading] = None


def _parse(state: Any) -> Optional[bool]:
    return {"on": True, "off": False}.get(str(state).strip().lower())


async def refresh(*, read: Optional[Callable[[str], Awaitable[Any]]] = None) -> Reading:
    """Read the signal once and keep it. `read` is ha_client.get_state."""
    global _last
    if read is None:
        from spectra.services import ha_client
        read = ha_client.get_state
    st = await read(SLEEPING_ENTITY)
    if not st.ok:
        sleeping, detail = None, st.detail or "Home Assistant did not answer"
    else:
        sleeping = _parse(st.state)
        detail = "" if sleeping is not None else f"{SLEEPING_ENTITY} reads {st.state!r}"
    _last = Reading(sleeping=sleeping, detail=detail, at=_clock())
    return _last


def asleep() -> Optional[str]:
    """Why the house counts as asleep now, or None when its last reading,
    fresh, says awake."""
    r = _last
    if r is None:
        return "the house's sleep signal has not been read yet"
    if _clock() - r.at > STALE_S:
        return "the house's sleep signal has not been read lately"
    if r.sleeping is None:
        return f"the house's sleep signal cannot be read ({r.detail})"
    return "the house is asleep" if r.sleeping else None


async def run_supervised() -> None:
    while True:
        try:
            await refresh()
        except Exception:                                # noqa: BLE001
            logger.exception("house sleep: reading the signal failed")
        await asyncio.sleep(REFRESH_S)


def reset() -> None:
    """Tests."""
    global _last
    _last = None
