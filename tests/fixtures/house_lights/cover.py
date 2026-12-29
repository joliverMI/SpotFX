"""The one hold a preview, a camera run or a night run takes (messages: engine/hold_messages.py).

It is a cover over the lights it names, put on where each frame leaves for its light: after the base
show, the effects and the avatar, after the copied code's timing delay, so that nothing drawn before
the hold opened can leave after it, and before its send-on-change. The show's state is neither changed nor
stored, and nothing of a hold is written anywhere, so ending one only takes the cover off and a
restarted engine has none.

A light no group draws, or one parked or held back, gets no frame from the drawing, so the cover
sends it frames of its own. The pixels of a device that the hold does not name keep what the show
last drew; where nothing draws them they are black, or for a Hue area the house holds, its colour.

While a hold stands every other write is refused, warnings still show over it, and when it ends the
show's turn starts again, so that its program sends its whole state. A new hold replaces the one that
stands, but a preview never replaces a camera run's or a night run's.
"""
import asyncio
import functools
import logging
import secrets
import threading
import time
from collections import OrderedDict

import numpy as np

from spectra.engine_port import messages as m

from engine import datafolder, ownership
from engine.hold_messages import HELD_SAYS, HoldResult

logger = logging.getLogger(__name__)

#: How often a covered light that the drawing sends nothing is sent its picture again.
RESEND_S = 0.05
#: How long a draw waits for every named light to be sent its picture.
DRAW_WAIT_S = 5.0
ENDED_KEPT = 50
NAMES = {"preview": "a preview", "camera": "a camera run", "night": "a night run"}


class Hold:
    def __init__(self, holder, places, masks, now, seconds, lease_s):
        """`places` is {light: (device, pixels, or None for all)} as the map had it at the opening."""
        self.id = secrets.token_hex(6)
        self.holder, self.places, self.masks = holder, places, masks
        self.lights = tuple(places)
        self.ends = now + seconds
        self.lease_s = lease_s
        self.lapses = now + lease_s
        self.pictures = {device: np.zeros((len(mask), 3)) for device, mask in masks.items()}
        #: Rises with each picture; `sent` is the last one each device was sent.
        self.revision, self.sent = 1, dict.fromkeys(masks, 0)
        self.sent_s = None

    def over(self, now):
        """Why the hold has ended by the clock, or None while it stands."""
        if now >= self.ends:
            return "its time was up"
        return "it was not renewed" if now >= self.lapses else None


class Cover:
    def __init__(self, core):
        self.core = core
        self.hold = None
        #: {device: the last frame the drawing handed it}, which an end puts back at once.
        self.drawn = {}
        #: {device: the last picture a hold sent it}
        self.composed = {}
        self.sent_at = {}
        #: {hold id: why it ended}, the newest ENDED_KEPT of them.
        self.ended = OrderedDict()
        self.faults = 0
        # Frames leave on the drawing threads; holds change on the engine's loop.
        self.lock = threading.RLock()

    # ── where frames leave ──────────────────────────────────────────────────

    def wrap(self):
        """Put the cover between each device's timing delay and its sender. With no hold the frame
        goes on as it came."""
        for device in list(self.core.host.devices.values()):
            if "_emit_frame" not in device.__dict__:
                device._emit_frame = functools.partial(self._emit, device, device._emit_frame)

    def _emit(self, device, send, frame):
        # A copy: the drawing hands over its own buffer and writes the next frame into it.
        self.drawn[device.id] = np.array(frame)
        with self.lock:
            now = self.core.clock()
            # A hold past its time covers nothing more, however late the engine's loop ends it.
            if not self.covers(device.id) or self.hold.over(now):
                return send(frame)
            self._deliver(device, now)

    def covers(self, device_id):
        """Whether the light is held. True until the hold is ended, so that its last frame, the
        show's, still reaches a light that only a hold streams to."""
        hold = self.hold
        return hold is not None and device_id in hold.masks

    def _under(self, device, size):
        """What the pixels the hold does not name show, or None while a drawn device has had no
        frame to tell it."""
        from fx import device_output
        if device_output.is_withheld(device.id):
            said = self.core.house_hold.get(device.id)
            if said is None:
                return np.zeros((size, 3))
            return np.tile(np.asarray(said["color"], dtype=float) * min(1.0, said["level"]), (size, 1))
        # A strip that is switched off shows nothing of the show, though frames are drawn for it.
        if device.priority_virtual is None or getattr(self._sender(device), "off", False):
            return np.zeros((size, 3))
        frame = self.drawn.get(device.id)
        return None if frame is None or frame.shape != (size, 3) else frame

    def _compose(self, device_id, under, now):
        hold = self.hold
        mask = hold.masks[device_id][:, None]
        frame = np.where(mask, hold.pictures[device_id], under)
        plan = self.core.layers.mixer.plans.get(device_id)
        if plan is not None and plan.size == len(mask):
            for claim in plan.warnings:
                shows = claim.at(now)
                if isinstance(shows, np.ndarray):
                    frame = np.where(mask, frame + (claim.color - frame) * shows, frame)
        return frame

    def _deliver(self, device, now):
        hold = self.hold
        mask = hold.masks[device.id]
        under = self._under(device, len(mask))
        if under is None:
            if not mask.all():
                return
            under = np.zeros((len(mask), 3))
        picture = self._compose(device.id, under, now)
        if self._send(device, picture):
            self.composed[device.id] = picture
            self.sent_at[device.id] = now
            if hold.sent[device.id] < hold.revision:
                hold.sent[device.id] = hold.revision
                hold.sent_s = self.core.clock()

    def _sender(self, device):
        """The device's real sender, or None while its frames go to a virtual light. One the lights
        were let go from is still it, and sends nothing."""
        lights = self.core.lights
        return None if lights is None else lights.senders.get(device.id)

    def _send(self, device, frame):
        """Whether the frame left: a strip that is lost, or an area with no stream, sends nothing."""
        from fx.events import DeviceUpdateEvent
        sender = self._sender(device)
        before = None if sender is None else sender.frames
        try:
            device.flush(frame)
            self.core.host.events.fire_event(DeviceUpdateEvent(device.id, frame))
        except Exception:
            # One light's fault is that light's own (docs/dj-habits.md, rule 1.68).
            self.faults += 1
            if self.faults == 1:
                logger.exception("a covered light %s could not be sent its picture", device.id)
            return False
        return sender is None or sender.frames > before

    def pump(self):
        """Send each covered light what the drawing has not: a new picture at once, and the one it
        holds every RESEND_S."""
        with self.lock:
            hold, now = self.hold, self.core.clock()
            if hold is None:
                return
            for device_id in hold.masks:
                device = self.core.host.devices.get(device_id)
                if device is not None and (hold.sent[device_id] < hold.revision
                                           or now - self.sent_at.get(device_id, now - RESEND_S) >= RESEND_S):
                    self._deliver(device, now)

    def _uncover(self, devices):
        """Send each of `devices` the show's picture. Called while the hold still covers them, so
        that a strip switched off takes this last frame too."""
        for device_id in devices:
            device = self.core.host.devices.get(device_id)
            if device is None:
                continue
            size = len(self.hold.masks[device_id])
            under = self._under(device, size)
            self._send(device, np.zeros((size, 3)) if under is None else under)
            # The next frame drawn goes out even if it repeats the last one the drawing sent.
            device._sent_q = None

    # ── opening, drawing and ending ─────────────────────────────────────────

    def _masks(self, places):
        devices = self.core.settings.document["devices"]
        masks = {}
        for device, pixels in places.values():
            mask = masks.setdefault(device, np.zeros(devices[device]["config"]["pixel_count"], dtype=bool))
            mask[slice(None) if pixels is None else pixels] = True
        return masks

    def _cannot_reach(self, masks):
        """A refusal when a frame to one of these devices would not reach its light, or None."""
        lights = self.core.lights
        if lights is None or self.core.stepped is not None:
            return None
        record = lights.record.read()
        if not record.switch:
            # Never switched to the engine: every light is a virtual one.
            return None
        if not lights.may_send():
            code = "released" if record.owner == ownership.NOBODY else "ownership"
            return m.Refusal(code, "the engine does not hold the lights")
        devices = self.core.settings.document["devices"]
        missing = sorted(d for d in masks if devices[d]["type"] in ("wled", "hue") and d not in lights.senders)
        if missing:
            return m.Refusal("out-of-scope", f"the engine does not hold {', '.join(missing)}")
        return None

    def open(self, msg):
        found = self.core.layers.read_map()
        places = {name: found.device_of(name) for name in msg.lights}
        masks = self._masks(places)
        refusal = self._cannot_reach(masks)
        if refusal is not None:
            return HoldResult(ok=False, refusal=refusal)
        with self.lock:
            old, now = self.hold, self.core.clock()
            # A program's own look at get-hold is no guard: a run may open between its two messages.
            if msg.holder == "preview" and old is not None and old.holder != "preview" and not old.over(now):
                return HoldResult(ok=False, refusal=self._held_by(old, now))
            new = Hold(msg.holder, places, masks, now, msg.seconds, msg.lease_s)
            if old is not None:
                self._uncover([d for d in old.masks if d not in masks])
                self._note_end(old, f"{NAMES[msg.holder]}'s hold replaced it")
            self.hold, self.sent_at, self.composed = new, {}, {}
        self._changed()
        self.pump()
        return HoldResult(ok=True, result=self.describe())

    def renew(self, name):
        with self.lock:
            refusal = self._gone(name)
            if refusal is not None:
                return HoldResult(ok=False, refusal=refusal)
            self.hold.lapses = self.core.clock() + self.hold.lease_s
        return HoldResult(ok=True, result=self.describe())

    async def draw(self, msg):
        with self.lock:
            refusal = self._gone(msg.hold)
            if refusal is not None:
                return HoldResult(ok=False, refusal=refusal)
            hold = self.hold
            pictures = {device: np.zeros((len(mask), 3)) for device, mask in hold.masks.items()}
            for name, picture in msg.pictures.items():
                if name not in hold.places:
                    raise datafolder.Refused(f"the hold does not name {name!r}")
                device, pixels = hold.places[name]
                where = np.arange(len(hold.masks[device])) if pixels is None else pixels
                if len(picture) != len(where):
                    raise datafolder.Refused(f"{name} has {len(where)} pixels, and its picture {len(picture)}")
                pictures[device][where] = picture
            hold.pictures, hold.revision = pictures, hold.revision + 1
            revision = hold.revision
        deadline = time.monotonic() + DRAW_WAIT_S
        while True:
            self.tick()
            with self.lock:
                if self.hold is not hold:
                    return HoldResult(ok=False, refusal=m.Refusal(
                        "lapsed", f"the hold ended before the picture left: {self.ended[hold.id]}"))
                if hold.revision != revision:
                    return HoldResult(ok=False, refusal=m.Refusal(
                        "failed", "a newer picture replaced this one before it left"))
                unsent = sorted(d for d, sent in hold.sent.items() if sent < revision)
                if not unsent:
                    return HoldResult(ok=True, result={**self.describe(), "sent_steady_s": hold.sent_s})
            if time.monotonic() >= deadline:
                return HoldResult(ok=False, refusal=m.Refusal(
                    "failed", f"no frame could be sent to {', '.join(unsent)} in {DRAW_WAIT_S:g} s"))
            await asyncio.sleep(0.01)

    def _gone(self, name):
        """A refusal when `name` is not the hold that stands."""
        self.tick()
        if self.hold is not None and self.hold.id == name:
            return None
        why = self.ended.get(name)
        return m.Refusal("lapsed", f"that hold has ended: {why}" if why else "there is no such hold")

    def _note_end(self, hold, why):
        self.ended[hold.id] = why
        while len(self.ended) > ENDED_KEPT:
            self.ended.popitem(last=False)

    def end(self, why, name=None):
        """Take the cover off and have the show's turn start again. With `name`, only that hold.
        Returns whether one ended."""
        with self.lock:
            hold = self.hold
            if hold is None or name not in (None, hold.id):
                return False
            self._uncover(hold.masks)
            self.hold = None
            self._note_end(hold, why)
        self._changed()
        self.core.restart_turn_soon()
        return True

    def tick(self):
        """End a hold whose time is over, else send what it still owes."""
        hold = self.hold
        if hold is None:
            return
        why = hold.over(self.core.clock())
        if why is None:
            self.pump()
        else:
            self.end(why)

    def _changed(self):
        """A hold opened, was replaced or ended: the layers and the real lights look again."""
        layers = self.core.layers
        layers.changed.set()
        layers.refresh()
        self.core.hold_changed()

    # ── what is said ────────────────────────────────────────────────────────

    def refusal(self):
        """Why another write is refused now, or None (docs/dj-habits.md, rule 1.42)."""
        self.tick()
        hold = self.hold
        return None if hold is None else self._held_by(hold, self.core.clock())

    @staticmethod
    def _held_by(hold, now):
        return m.Refusal("not-your-turn", f"{NAMES[hold.holder]} {HELD_SAYS}; "
                         f"its hold ends in at most {hold.ends - now:.0f} s")

    def describe(self):
        with self.lock:
            hold, now = self.hold, self.core.clock()
            if hold is None:
                return {"held": False}
            return {"held": True, "hold": hold.id, "holder": hold.holder, "lights": list(hold.lights),
                    "ends_in_s": round(hold.ends - now, 3),
                    "lapses_in_s": round(min(hold.lapses, hold.ends) - now, 3),
                    "warnings": self._warnings(hold)}

    def _warnings(self, hold):
        """The claimed warnings that show over the held pixels."""
        sizes = {device: len(mask) for device, mask in hold.masks.items()}
        return sorted(
            name for name, claim in self.core.layers.warnings.items()
            if not claim.leaving and any(
                device in sizes and np.broadcast_to(weight, sizes[device])[hold.masks[device]].any()
                for device, weight in claim.weights.items()))


class Covered:
    """The engine's answers to the hold's messages."""

    async def _hold(self, call):
        try:
            out = call()
            return await out if asyncio.iscoroutine(out) else out
        except datafolder.Refused as refused:
            return HoldResult(ok=False, refusal=m.Refusal("invalid", str(refused)))

    async def _do_open_hold(self, msg):
        return await self._hold(lambda: self.cover.open(msg))

    async def _do_renew_hold(self, msg):
        return await self._hold(lambda: self.cover.renew(msg.hold))

    async def _do_draw_hold(self, msg):
        return await self._hold(lambda: self.cover.draw(msg))

    async def _do_end_hold(self, msg):
        ended = self.cover.end("it was ended", msg.hold)
        return HoldResult(ok=True, result={**self.cover.describe(), "ended": ended})

    async def _do_get_hold(self, msg):
        self.cover.tick()
        return HoldResult(ok=True, result=self.cover.describe())

    async def _run_cover(self):
        while True:
            await self._cover_opened.wait()
            try:
                self.cover.tick()
            except Exception:
                logger.exception("the hold did not move on cleanly")
            if self.cover.hold is None:
                self._cover_opened.clear()
            await asyncio.sleep(RESEND_S / 2.0)

    def _cover_up(self):
        from fx.events import Event
        self.cover = Cover(self)
        self.cover.wrap()
        self.host.events.add_listener(lambda event: self.cover.wrap(), Event.DEVICE_CREATED)
        self._cover_opened, self._turn_restarts = asyncio.Event(), set()
        self._cover_task = None
        if self.stepped is None:
            self._cover_task = asyncio.get_running_loop().create_task(self._run_cover())

    async def _cover_down(self):
        if self.cover is None:
            return
        # Before the lights are let go, so that they are left with the show's picture.
        self.cover.end("the engine stopped")
        for task in filter(None, [self._cover_task, *self._turn_restarts]):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def hold_ender(self, why):
        """What ends the hold from another thread and returns once it has ended: a hold changes on
        the engine's loop only."""
        loop = asyncio.get_running_loop()

        async def end():
            self.cover.end(why)

        return lambda: asyncio.run_coroutine_threadsafe(end(), loop).result()

    def hold_changed(self):
        self._cover_opened.set()
        if self.lights is not None and self.stepped is None:
            # An area that must stream for the hold, or go back after it, does not wait for the
            # keeper's next pass.
            self.lights.hurry()
            task = asyncio.get_running_loop().create_task(asyncio.to_thread(self.lights.keep_once))
            self._covers.add(task)
            task.add_done_callback(self._covers.discard)

    def restart_turn_soon(self):
        task = asyncio.get_running_loop().create_task(self.restart_turn())
        self._turn_restarts.add(task)
        task.add_done_callback(self._turn_restarts.discard)

    async def restart_turn(self):
        """Start the turn again, so that its program sends its whole state (rule 1.42)."""
        async with self.turn_lock:
            await self._settle()
            self.turn_number += 1
            self._cancel_planned()
            for watcher in self.turn_watchers:
                if watcher.show == self.turn_show:
                    watcher.waiting.put_nowait(self._turn_message(watcher.show, True))
