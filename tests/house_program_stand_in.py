"""A stand-in for the house program that runs beside the other engine, for
the tests of spectra/services/house_program.py. It answers the one question
Disco Lights asks it, GET /api/house/mode, with a status in the house
program's own shape, written from a HouseMode as the house program would
show that mode, and it can be stopped, started again and slowed.

`fetch` is the stand-in without a socket, for a test whose clock is
stepped; `serve()` listens on a loopback port the system picks.
"""
from __future__ import annotations

import asyncio
import copy
import json
from typing import Optional

from spectra.models.house_mode import HouseMode

HOST = "127.0.0.1"

#: (host, port) of every stand-in listening now: the only addresses a test
#: may ask (tests/conftest.py).
SERVING: set[tuple[str, int]] = set()


def status_of(mode: Optional[HouseMode], *, levels: Optional[dict] = None,
              enabled: bool = True, media_lighting: bool = True,
              holder: Optional[str] = None, asleep: bool = False) -> dict:
    """The house program's status while `mode` is its mode. `levels` is
    {light: music_level / 100}, the lights each music level reaches. With
    no mode it has no music, colour or scene part at all, as the installed
    house program answers before its first switch."""
    out = {
        "mode": None if mode is None else {"id": mode.id, "name": mode.name},
        "enabled": enabled, "source": "spectra", "since_ms": 1_800_000_000_000,
        "manual": True, "ha_value": None, "ha_value_ms": None, "ha_mapped_mode": None,
        "clock_mode": None, "active": mode is not None and enabled,
        "phase": "resting" if mode is not None and enabled else "inactive",
        "reason": "", "problems": [], "recent": [], "holds_lights": True,
        "base_holder": holder, "look_waiting": None, "asleep": asleep,
        "media": {"source": None, "state": None, "since_ms": None, "active": False,
                  "mode": None, "words": []},
        "tv_music": None, "tv_power": None,
        "media_lighting": {"on": media_lighting, "reported": True, "since_ms": None,
                           "source": "ha"},
        "season": {"season": None, "manual": False, "auto_enabled": True,
                   "clock_season": None, "count": 0},
        "seam_active": mode is not None and enabled,
        "seam_reason": None, "tv_strip": None,
    }
    if mode is not None:
        out["music"] = {"playing": holder == "music",
                        "policy": mode.music if media_lighting else "ignore",
                        "hue": mode.music_hue if media_lighting else "hold",
                        "mode_policy": mode.music, "mode_hue": mode.music_hue,
                        "debounce_s": mode.transitions.music_debounce_s,
                        "levels": dict(levels or {})}
        out["colour"] = {"change": mode.flow.colour_change,
                         "drift_deg_per_min": mode.flow.journey_deg_per_min,
                         "reroll_every_min": mode.flow.reroll_every_min,
                         "paused_because": None, "wheel_position_deg": 0.0, "set": None}
    return out


class HouseStandIn:
    def __init__(self, status: dict) -> None:
        self.status = status
        self.stopped = False
        #: Seconds each answer takes; more than the reader waits is a
        #: house program that answers too late.
        self.delay_s = 0.0
        self.asked = 0
        self._server: Optional[asyncio.base_events.Server] = None
        self.port: Optional[int] = None

    async def fetch(self, host: str, port: int) -> object:
        self.asked += 1
        if self.stopped:
            raise ConnectionRefusedError(f"nothing listens on {host}:{port}")
        answer = copy.deepcopy(self.status)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return answer

    async def serve(self) -> "HouseStandIn":
        self._server = await asyncio.start_server(self._serve, HOST, 0)
        self.port = self._server.sockets[0].getsockname()[1]
        SERVING.add((HOST, self.port))
        return self

    async def close(self) -> None:
        SERVING.discard((HOST, self.port))
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _serve(self, reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter) -> None:
        try:
            request = (await reader.readline()).decode("latin-1").split()
            while (await reader.readline()) not in (b"\r\n", b"\n", b""):
                pass
            self.asked += 1
            if request[:2] == ["GET", "/api/house/mode"]:
                status, body = "200 OK", json.dumps(self.status).encode()
            else:
                status, body = "404 Not Found", b'{"error": "no such path"}'
            writer.write(f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                         .encode() + body)
            await writer.drain()
        finally:
            writer.close()
