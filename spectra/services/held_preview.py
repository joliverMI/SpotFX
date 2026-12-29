"""A flare, transition, drop, room or colour preview drawn on the other
engine's hold (docs/agents/engine-port.md, "Previews on the hold").

On today's engine a preview writes its effects over the show and puts the
show back after. While the other engine holds the lights it cannot: that
engine takes no write outside a show's turn. There the preview runs the
same writes on the preview renderer (preview_renderer/, a process of its
own with today's render pipeline on dummy devices), which draws each held
light's frame on the hold this module opens through engine_hold. Nothing is
written to the show, so closing the preview only ends the hold.

The hold covers each light that backs one of the preview's groups, except
a dummy device, which reaches no light, and a light the house has off or
lent; the renderer scales each picture by the level the house gives the
light (rule 1.74).
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from spectra import config
from spectra.engine_port import light_engine
from spectra.engine_port.remote import RemoteEngine
from spectra.services import engine_hold
from spectra.services.engine_hold import HoldRefused

logger = logging.getLogger(__name__)

#: How often the renderer draws, at most.
FPS = 30
#: Importing the render pipeline and starting its host.
READY_TIMEOUT_S = 30.0
#: How long the renderer has to leave once told to.
STOP_WAIT_S = 3.0
REPO = Path(__file__).resolve().parents[2]


def lights_for(listing: dict, groups: list[str]) -> dict[str, int]:
    """{light: pixel count} of each device that backs one of `groups`. A
    dummy device reaches no light."""
    wanted = set(groups)
    pixels: dict[str, int] = {}
    for entry in listing.get("devices") or []:
        light = entry.get("id")
        if not light or entry.get("type") == "dummy":
            continue
        if not wanted.intersection(entry.get("virtuals") or []):
            continue
        count = int((entry.get("config") or {}).get("pixel_count") or 0)
        if count > 0:
            pixels[light] = count
    return pixels


async def _spawn() -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        sys.executable, "-m", "preview_renderer", cwd=str(REPO),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        limit=1024 * 1024)


class HeldPreview:
    """One preview on the hold: the hold and the renderer drawing on it."""

    def __init__(self, hold: engine_hold.PreviewHold,
                 process: asyncio.subprocess.Process) -> None:
        self.hold = hold
        self.process = process
        self._listening: Optional[asyncio.Task] = None

    @property
    def active(self) -> bool:
        return self.hold.active and self.process.returncode is None

    def _send(self, order: dict) -> None:
        stdin = self.process.stdin
        if stdin is None or stdin.is_closing():
            raise HoldRefused("The preview renderer has stopped.")
        stdin.write((json.dumps(order) + "\n").encode())

    async def apply(self, writes: list[dict], *, transition_ms: int = 0, cut: bool = False,
                    program: Optional[dict] = None, **_: Any) -> None:
        """Run `writes` on the renderer, as engine_port.apply_writes would
        on the lights."""
        if not self.active:
            raise HoldRefused(f"The preview's hold has ended: {self.hold.ended or 'its renderer stopped'}.")
        self._send({"writes": writes, "transition_ms": int(transition_ms), "cut": bool(cut),
                    "program": program})
        await self.process.stdin.drain()

    async def end(self, why: str = "it was closed") -> None:
        await self.hold.end(why)
        await self._stop()

    async def _stop(self) -> None:
        process = self.process
        if process.returncode is None:
            if process.stdin is not None and not process.stdin.is_closing():
                process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), STOP_WAIT_S)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        listening = self._listening
        if listening is not None and listening is not asyncio.current_task():
            listening.cancel()

    async def _listen(self) -> None:
        """The renderer's word that the engine ended the hold, or that it
        stopped."""
        stdout = self.process.stdout
        while True:
            line = await stdout.readline()
            if not line:
                break
            try:
                said = json.loads(line)
            except ValueError:
                continue
            if "ended" in said:
                why = str(said["ended"])
                if said.get("code") == "lapsed":
                    self.hold._close(engine_hold.why_ended(why))
                else:
                    # A picture refused as invalid, or the renderer's own
                    # connection closed: the hold still stands on the engine.
                    await self.hold.end(why)
                break
        if self.hold.active:
            await self.hold.end("its renderer stopped")
        await self._stop()


async def start(what: str, groups: list[str], *, seconds: float = engine_hold.PREVIEW_MAX_S,
                engine: Optional[RemoteEngine] = None, layout: Optional[Path] = None,
                spawn: Callable[[], Any] = _spawn) -> HeldPreview:
    """Hold the lights of `groups` for the preview `what` and start drawing
    what they run now. Raises HoldRefused with the page's sentence."""
    engine = engine if engine is not None else light_engine()
    if not isinstance(engine, RemoteEngine):
        raise HoldRefused("Today's engine has no hold.")
    await engine_hold.check_free(engine)
    house = engine_hold.house_now()
    pixels = lights_for(await engine.lights(), groups)
    levels = await engine_hold.house_levels(engine, pixels)
    if not levels:
        raise HoldRefused("The house has every light this preview would light off or lent.")
    running = {}
    for group in groups:
        settings = engine.group_settings(group)
        running[group] = None if settings is None else {"type": settings[0],
                                                        "config": settings[1]}
    process = await spawn()
    hold: Optional[engine_hold.PreviewHold] = None
    try:
        process.stdin.write((json.dumps({
            "layout": str(layout or config.FX_LIVE_CONFIG_DIR / "config.json"),
            "groups": running, "lights": levels, "fps": FPS}) + "\n").encode())
        await process.stdin.drain()
        try:
            ready = await asyncio.wait_for(process.stdout.readline(), READY_TIMEOUT_S)
        except asyncio.TimeoutError:
            ready = b""
        if not ready or not json.loads(ready).get("ready"):
            raise HoldRefused("The preview renderer did not start.")
        hold = await engine_hold.open_preview(what, list(levels), house=house,
                                              seconds=seconds, engine=engine)
        peer = engine.holds_peer()
        if peer is None:
            raise HoldRefused("The engine's hold connection has no address to draw on.")
        preview = HeldPreview(hold, process)
        preview._send({"hold": hold.id, "engine": [peer[0], peer[1]]})
        await process.stdin.drain()
    except BaseException:
        if hold is not None:
            await hold.end("its renderer did not start")
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    preview._listening = asyncio.create_task(preview._listen(),
                                             name=f"held-preview-{hold.id}")
    hold.when_ended(lambda _why: asyncio.get_running_loop().create_task(preview._stop()))
    return preview
