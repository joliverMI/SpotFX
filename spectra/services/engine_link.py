"""Keeps the music program on the engine that holds the lights.

`light_engine()` answers with the right engine on every reach (the engine
in this process, that engine mirrored, or the other engine while the
ownership record names it). What is left, twice a second:

  * while the record names the other engine, put the music program's
    executor on it (engine.go_remote), and take it off again once the
    record names anything else. Putting the music program on this
    process's own engine stays the take's job; this never does it.
  * reach the port, so the other engine's connections are up on the app's
    event loop before the first write needs them.
  * say on the live socket when the engine's part of the status changed:
    {"type": "engine", ...brief()}.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from spectra.engine_port import RemoteEngine, light_engine

logger = logging.getLogger(__name__)

EVERY_S = 0.5
#: The facts a page shows about the engine that holds the lights. A change
#: in any of them is announced; the counters beside them are not.
SHOWN = ("kind", "live", "starting", "address", "connected", "song_plays", "offered",
         "turn", "holder", "last_error")

_announced: Optional[dict] = None


def brief() -> dict:
    facts = light_engine().facts()
    out = {key: facts[key] for key in SHOWN if key in facts}
    mirror = facts.get("mirror")
    if mirror is not None:
        out["mirror"] = {"address": mirror["address"], "connected": mirror["connected"],
                         "last_error": mirror["last_error"]}
    return out


def step() -> Optional[dict]:
    """One look. The brief, when it differs from the one last announced."""
    global _announced
    from spectra.services import engine
    port = light_engine()
    if isinstance(port, RemoteEngine):
        if engine.executor.mode == "recording":
            engine.go_remote()
    elif engine.executor.mode == "remote":
        engine.go_dark()
    now = brief()
    if now == _announced:
        return None
    _announced = now
    return now


async def run_supervised() -> None:
    from spectra.services.ws import ws_manager
    while True:
        try:
            changed = step()
            if changed is not None:
                await ws_manager.broadcast({"type": "engine", **changed})
        except Exception:                                # noqa: BLE001
            logger.exception("engine link: step failed")
        await asyncio.sleep(EVERY_S)


def reset() -> None:
    """Tests: forget what was announced."""
    global _announced
    _announced = None
