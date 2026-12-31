"""The preview renderer: draws a preview's pictures on the other lighting
engine's hold, from a process of its own (docs/agents/engine-port.md,
"Previews on the hold").

While the other engine holds the lights, Disco Lights opens the engine's
hold for a flare, transition, drop, room or colour preview, and starts this
program with `python -m preview_renderer`. It runs today's render pipeline
(fx) on dummy devices only, so it reaches no light itself: each held light's
frame is scaled by the level the house gives that light and sent to the
engine as a draw-hold, on a connection of its own. It is its own process
because the render pipeline keeps process-wide state (the facade's host,
the audio source), and so that the music program's event loop never carries
the pictures. It hears no sound: an effect that moves with the music draws
as it does in silence.

Disco Lights speaks to it one JSON object a line:

  stdin, first:  {"layout": {"devices", "virtuals"} the engine's own lights
                  and light groups (held_preview.engine_layout),
                  "groups": {group: {"type", "config"}} what each runs now,
                  "lights": {light: level, or [level of each pixel]},
                  "fps": frames a second}
  stdout:        {"ready": true} once those groups run here
  stdin:         {"hold": id, "engine": [host, port]}  drawing starts
  stdin:         {"writes": [...], "transition_ms", "cut", "program"}
  stdout:        {"ended": why, "code": the refusal's code}  the engine
                 refused a picture or the connection closed; then it exits
  stdin closed:  it exits
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

logger = logging.getLogger("preview_renderer")

#: How long the first picture waits for every held light's first frame, so
#: a light does not show black for a frame at the start.
FIRST_FRAMES_WAIT_S = 1.0
#: A draw is answered once its picture left for the lights, up to the
#: engine's draw wait (spectra/engine_port/remote.py DRAW_WAIT_S).
DRAW_TIMEOUT_S = 7.0


def scratch_config(layout: dict, groups: dict[str, dict]) -> dict:
    """An fx config holding only `groups`' virtuals, each running what it
    runs now, on dummy devices of the same ids and sizes: nothing built from
    it reaches a light."""
    from fx.consts import CONFIGURATION_VERSION
    from fx.virtuals import Virtual

    # The engine's group config is read from its own copy of the render
    # pipeline, which may name a setting this copy has no place for, and fx
    # refuses a virtual whose config names one.
    known = {str(key) for key in Virtual.CONFIG_SCHEMA.schema}
    sizes = {d.get("id"): int((d.get("config") or {}).get("pixel_count") or 0)
             for d in layout.get("devices") or []}
    virtuals, named = [], []
    for virtual in layout.get("virtuals") or []:
        group = virtual.get("id")
        if group not in groups:
            continue
        virtual = json.loads(json.dumps(virtual))
        virtual["config"] = {k: v for k, v in (virtual.get("config") or {}).items()
                             if k in known}
        virtual.setdefault("auto_generated", False)
        virtual.setdefault("is_device", None)
        effect = groups[group]
        if effect and effect.get("type"):
            virtual["effect"] = {"type": effect["type"],
                                 "config": dict(effect.get("config") or {})}
            virtual["active"] = True
        else:
            virtual.pop("effect", None)
        virtuals.append(virtual)
        named += [segment[0] for segment in virtual.get("segments") or []]
    devices = [{"id": device, "type": "dummy",
                "config": {"name": device, "pixel_count": max(1, sizes.get(device, 1))}}
               for device in dict.fromkeys(named)]
    return {"configuration_version": CONFIGURATION_VERSION,
            "devices": devices, "virtuals": virtuals}


def picture(frame: np.ndarray, level: Any) -> list:
    """One light's held picture: its frame at the house's level for it, one
    level for the light or one a pixel (engine_hold.house_levels)."""
    scale = np.asarray(level, dtype=float)
    if scale.ndim:
        scale = scale.reshape(-1, 1)
    scaled = np.clip(np.rint(np.asarray(frame, dtype=float) * scale), 0, 255)
    return scaled.astype(int).tolist()


class Renderer:
    def __init__(self, setup: dict, say: Callable[[dict], None]) -> None:
        self.layout: dict = dict(setup.get("layout") or {})
        self.groups: dict[str, dict] = dict(setup.get("groups") or {})
        self.levels: dict[str, Any] = dict(setup.get("lights") or {})
        self.period_s = 1.0 / max(1.0, float(setup.get("fps") or 30.0))
        self.say = say
        self.host = None
        self.frames: dict[str, np.ndarray] = {}
        self.fresh = False
        self._frames_lock = threading.Lock()
        self._drawing: Optional[asyncio.Task] = None
        self._folder = tempfile.TemporaryDirectory(prefix="preview-renderer-")
        self.done = asyncio.Event()

    async def start(self) -> None:
        from fx import facade, headless
        from fx import light_ownership as lo
        from fx.events import Event
        from fx.host import FxHost

        folder = Path(self._folder.name)
        # A record of this process's own: the write path it borrows asks the
        # record, and this process's host has only dummy devices.
        lo.OWNERSHIP_FILE = folder / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        (folder / "config.json").write_text(json.dumps(scratch_config(self.layout, self.groups)))
        headless.silence_audio()
        host = FxHost(str(folder))
        host.audio = headless.SyntheticAudioSource()
        await host.start()
        facade.set_host(host)
        self.host = host
        host.events.add_listener(self._frame, Event.DEVICE_UPDATE)

    def _frame(self, event: Any) -> None:
        if event.device_id not in self.levels:
            return
        with self._frames_lock:
            self.frames[event.device_id] = np.array(event.pixels, copy=True)
            self.fresh = True

    def draw_on(self, hold: str, engine: tuple[str, int]) -> None:
        if self._drawing is None:
            self._drawing = asyncio.create_task(self._draw(hold, engine))

    async def _draw(self, hold: str, engine: tuple[str, int]) -> None:
        from spectra.engine_port import link
        from spectra.engine_port import messages as m

        loop = asyncio.get_running_loop()
        to_engine = link.Link(link.tcp(*engine))
        try:
            await to_engine.open()
            sent = None
            started = loop.time()
            while len(self.frames) < len(self.levels) and \
                    loop.time() - started < FIRST_FRAMES_WAIT_S:
                await asyncio.sleep(0.01)
            while True:
                tick = loop.time()
                with self._frames_lock:
                    fresh, self.fresh = self.fresh, False
                    frames = dict(self.frames)
                pictures = ({light: picture(frame, self.levels[light])
                             for light, frame in frames.items()} if fresh else None)
                # The hold keeps showing the last picture, so an unchanged
                # one is not sent again.
                if pictures is not None and pictures != sent:
                    sent = pictures
                    reply = await to_engine.request(m.DrawHold(hold, pictures),
                                                    timeout_s=DRAW_TIMEOUT_S)
                    refusal = getattr(reply, "refusal", None)
                    if refusal is not None and refusal.code in ("lapsed", "invalid"):
                        self.say({"ended": refusal.detail, "code": refusal.code})
                        return
                    if refusal is not None:
                        logger.warning("preview renderer: a draw was refused: %s", refusal)
                await asyncio.sleep(max(0.0, self.period_s - (loop.time() - tick)))
        except (OSError, m.MessageError) as exc:
            # LinkDown is an OSError.
            self.say({"ended": f"the engine's connection closed: {exc}"})
        except Exception as exc:
            logger.exception("preview renderer: drawing failed")
            self.say({"ended": f"the preview renderer failed: {exc}"})
        finally:
            to_engine.close()
            self.done.set()

    async def apply(self, order: dict) -> None:
        from fx import facade
        from spectra.services import fx_seam

        writes = [w for w in order.get("writes") or []
                  if w.get("virtual_id") in self.groups]
        for w in writes:
            virtual = self.host.virtuals.get(w["virtual_id"])
            if virtual is not None and virtual.active_effect is None:
                # The effects PUT refuses a virtual with no effect.
                await facade.handle("POST", f"/api/virtuals/{w['virtual_id']}/effects",
                                    json={"type": w["effect_type"],
                                          "config": dict(w.get("config") or {})})
        await fx_seam.apply_on_scratch_host(
            writes, transition_ms=int(order.get("transition_ms") or 0),
            cut=bool(order.get("cut")), program=order.get("program"))

    async def stop(self) -> None:
        if self._drawing is not None:
            self._drawing.cancel()
        if self.host is not None:
            from fx import facade
            facade.set_host(None)
            await self.host.shutdown()
        self._folder.cleanup()


def _say(message: dict) -> None:
    # Encoded outside the try: its ValueError is a fault in the message.
    line = json.dumps(message) + "\n"
    try:
        sys.stdout.write(line)
        sys.stdout.flush()
    except (OSError, ValueError):
        # Disco Lights closed the pipe, or stdout itself is closed (the
        # ValueError); raising here would replace the failure being
        # reported.
        logger.warning("preview renderer: nothing is reading, so this was not said: %s",
                       message)


async def main() -> int:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=64 * 1024 * 1024)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    first = await reader.readline()
    if not first:
        return 0
    renderer = Renderer(json.loads(first), _say)
    try:
        await renderer.start()
        _say({"ready": True})
        while True:
            line = asyncio.ensure_future(reader.readline())
            ended = asyncio.ensure_future(renderer.done.wait())
            await asyncio.wait({line, ended}, return_when=asyncio.FIRST_COMPLETED)
            if ended.done():
                line.cancel()
                return 0
            ended.cancel()
            text = line.result()
            if not text:
                return 0
            order = json.loads(text)
            if "hold" in order:
                renderer.draw_on(str(order["hold"]), tuple(order["engine"]))
            elif "writes" in order:
                try:
                    await renderer.apply(order)
                except Exception as exc:
                    logger.warning("preview renderer: writes failed: %s", exc)
    finally:
        await renderer.stop()
