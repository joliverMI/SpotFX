"""systemd watchdog gating for spotfx.service — the process-liveness ping.

sd_notify("WATCHDOG=1") is sent once per TICK_S from this module's own
asyncio task. With WatchdogSec=90 + Type=notify in the unit
(deploy/spotfx.service), a dead event loop or a dead alarm task stops the
pings and systemd restarts SpotFX with a permanent `watchdog timeout`
journal record. Without those unit lines (today's live unit),
$NOTIFY_SOCKET is unset and every sd_notify call is a harmless no-op — this
module ships dark-compatible.

WHAT THIS NO LONGER WATCHES. Until 2026-12-24 the ping was gated on a
composite liveness predicate over `api/ledfx_client.get_health()` — the
2026-08-12 write-plane starvation tripwire: a gate_reset counter advancing,
a request outliving the hard deadline, no completions for a minute. Every
signal in that predicate came from THIS process writing lights over HTTP to
a separate LedFX program, and the predicate already excused itself whenever
the light-ownership record did not grant this process the room. SPECTRA is
the only world now (the Admiral: "we don't ever use the old spotfx world or
old ledfx, only spectra"), so the record NEVER grants it — every signal was
permanently excused and the predicate could only ever read healthy. It is
gone rather than left as a condition that cannot fire; the room's own health
signal is SPECTRA's liveness endpoint, and SPECTRA's write plane has its own
watchdogs in her process.

Own asyncio task, not folded into another loop: the 2026-08-12 lesson is
that monitoring must not die with the monitored.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket

logger = logging.getLogger(__name__)

TICK_S = 30.0                     # WatchdogSec=90 allows 2 missed ticks


def sd_notify(state: str) -> bool:
    """Send one sd_notify datagram to $NOTIFY_SOCKET (stdlib only, no sdnotify
    dependency). Returns False as a silent no-op when the socket is unset —
    i.e. whenever the unit is not Type=notify, keeping this dark-compatible."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):          # abstract-namespace socket
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(state.encode())
        return True
    except OSError as exc:
        logger.debug("sd_notify(%r) failed: %r", state, exc)
        return False


def _tick() -> None:
    """One liveness ping. Reaching here at all is the signal."""
    sd_notify("WATCHDOG=1")


async def run_supervised() -> None:
    """The ping task body. A crashing tick is logged and retried next
    interval; a crash-looping tick never reaches sd_notify, so persistent
    breakage still stops the pings and systemd still restarts us — the
    supervisor cannot mask real death."""
    sd_notify("READY=1")   # Type=notify startup handshake; no-op without the unit change
    while True:
        try:
            _tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("write-plane watchdog tick crashed (retrying next tick): %r", exc)
        await asyncio.sleep(TICK_S)
