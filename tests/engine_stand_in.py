"""A recording stand-in for the other lighting engine, for the tests of
RemoteEngine and MirroringEngine and for the mirror's benchmark. It speaks
the engine's socket and keeps its rule of one base show at a time; it
reaches no light, and the only thing it draws is the colour of a light held
on a steady colour (`steady_color`).

What it keeps to, as the engine does:

  * one JSON message a line; a request is answered by one reply line, in
    the order the requests came; after watch-turn, watch-sound or
    watch-preview the connection is a feed until the watcher closes it
  * a base show is offered under a lease of 0.5 to 15 seconds, on the
    connection that will write. Game wins over music, music over house. An
    offer ends when it is dropped or its lease runs out; a connection that
    closes keeps its offer until the lease does, and a program that
    reconnects takes that offer over. A renewal with no offer to renew is
    refused `lapsed`
  * every change of the offer whose turn it is starts a new turn with the
    next number, and each turn watcher of the show that lost or gained the
    lights is told. A watch starts with where its show stands
  * every base write is refused `not-your-turn` unless the connection it
    came on holds the turn. now-playing is taken from anyone
  * a turn starts from nothing the last holder left
  * a light held on a steady colour is drawn in that colour times the
    steady scale SetSteadyScale last gave it (1 before any), each channel
    unrounded
  * one hold at a time, as the engine's cover keeps it: open-hold names
    lights from `pixels` and replaces any hold that stands, except that a
    preview's open is refused `not-your-turn`, with the detail below, while
    a camera run or a night run holds the lights; the hold ends at its end
    time, when not renewed within its lease,
    or on end-hold. While it stands every base write is refused
    `not-your-turn` with a detail that names the holder and says
    `HELD_SAYS`; when it ends the turn starts again with the next number,
    so the show sends its whole state. A draw names only held lights, one
    [r, g, b] per pixel, a held light it leaves out is black, and it is
    answered at once with `sent_steady_s` the stand-in's clock

`records` holds every message read, in order, with the stand-in's clock, the
connection it came on and how it was answered.

`serve()` listens on a loopback port the system picks; `connect` is the same
stand-in without a socket, for a test whose clock is stepped.

`alone_of_the_house_program()` is for a test that drives the other engine
with nothing reading the house program.

`song_writes()` gives a whole song's writes as port messages, from the
stored write logs of the music engine's dark runs.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fx.stepped import Clock, StepLoop
from spectra.engine_port import link
from spectra.engine_port import messages as m
from spectra.engine_port.remote import BASE_WRITES
from spectra.services import house_program

HOST = "127.0.0.1"
MIN_LEASE_S = 0.5
MAX_LEASE_S = 15.0

#: (host, port) of every stand-in listening now: the only addresses a test
#: may open (tests/conftest.py).
SERVING: set[tuple[str, int]] = set()

_FEEDS = (m.WatchTurn, m.WatchSound, m.WatchPreview)
_GATED = tuple(kind for kind in BASE_WRITES if kind is not m.NowPlaying) + (m.SetFrameCaps,)
_SETTINGS = (m.GetLights, m.GetSettings, m.SaveLight, m.SetLightOffset, m.SetGroupCategories,
             m.CreateCategory, m.RenameCategory, m.DeleteCategory)


@dataclasses.dataclass(frozen=True)
class Record:
    at_s: float
    connection: int
    message: m.Message
    #: None for a message that is not a write; else whether it was taken.
    taken: Optional[bool] = None
    refusal: Optional[str] = None


@dataclasses.dataclass(eq=False)
class _Offer:
    owner: Any
    lease_s: float
    until: float


@dataclasses.dataclass(eq=False)
class Hold:
    id: str
    holder: str
    lights: tuple[str, ...]
    ends: float
    lease_s: float
    lapses: float
    #: the last picture drawn, {light: [[r, g, b] for each pixel]}
    pictures: dict = dataclasses.field(default_factory=dict)
    draws: int = 0

    def over(self, now: float) -> Optional[str]:
        if now >= self.ends:
            return "its time was up"
        return "it was not renewed" if now >= self.lapses else None


class _End:
    """One end of a connection without a socket: as much of a StreamWriter
    as the link and the stand-in use."""

    def __init__(self, pipe: "_Pipe", to: asyncio.StreamReader) -> None:
        self._pipe = pipe
        self._to = to
        self.transport = self

    def write(self, data: bytes) -> None:
        if not self._pipe.closed:
            self._to.feed_data(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self._pipe.close()

    abort = close

    def is_closing(self) -> bool:
        return self._pipe.closed

    async def wait_closed(self) -> None:
        return None

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        return default


class _Pipe:
    def __init__(self, limit: int) -> None:
        self.closed = False
        self.readers = (asyncio.StreamReader(limit=limit), asyncio.StreamReader(limit=limit))

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            for reader in self.readers:
                reader.feed_eof()


class StandIn:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 categories: Optional[dict[str, list[str]]] = None,
                 limit: int = link.LINE_LIMIT) -> None:
        self.clock = clock
        self.limit = limit
        self.records: list[Record] = []
        #: (at_s, turn number, show or None) for every turn that started
        self.turns: list[tuple[float, int, Optional[str]]] = []
        #: {name: its groups}, as GetCatalogue lists them; the category
        #: messages read and change these as the engine does: one is matched
        #: by its exact name or id only, and a name is used once, whatever
        #: its capitals.
        self.categories = categories or {"Matrix": ["crystal-mapper"], "Strips": ["tv-mapper"],
                                         "Singles": ["hues", "single-color-effect"]}
        #: {name: the rest of its catalogue entry} where that is more than
        #: an id made from the name.
        self.category_details: dict[str, dict] = {}
        #: what each group was last told in the turn that is on
        self.groups: dict[str, dict] = {}
        #: each light's output state in the turn that is on
        self.outputs: dict[str, m.SetOutputState] = {}
        #: the steady scale in the turn that is on
        self.steady: Optional[m.SetSteadyScale] = None
        self.looks: dict[str, m.Look] = {}
        self.whole_look_sets = 0
        #: The catalogue this engine answers with; None for one worked out
        #: from `categories`.
        self.catalogue: Optional[m.Catalogue] = None
        self.light_delays_ms: dict[str, int] = {}
        self.audio: dict = {"source": "stand-in"}
        #: what get-status says of each light's output, and the lights it
        #: has lent: {light: why}
        self.output: dict = {}
        self.withheld: dict[str, str] = {}
        #: The show whose look is on the lights, as get-status's `base`
        #: names it: none from the engine's start until a show's first write
        #: lands in its turn. `starting` is what get-status says of it.
        self.on_the_lights: Optional[str] = None
        self.starting = False
        #: {message kind: Refusal} the stand-in answers that kind with
        self.refusing: dict[str, m.Refusal] = {}
        #: {light id: entry} the lights' settings, each entry shaped as the
        #: engine's GetLights lists it. The light-settings messages read and
        #: change these as the engine does: a change merges its config, an
        #: offset is held to +-1000 ms, an unknown light is refused.
        self.lights: dict[str, dict] = {}
        #: {group id: {"config", "segments"}} the light groups as get-settings
        #: lists them, segments [[light, first, last, reversed], ...]
        self.light_groups: dict[str, dict] = {}
        #: seconds it takes over each line
        self.delay_s = 0.0
        #: {message kind: seconds} it takes over a message of that kind
        self.slow: dict[str, float] = {}
        #: whether it listens to the room's sound; an engine that does not
        #: refuses watch-sound
        self.hears = True
        #: {light: pixels} the lights a hold may name
        self.pixels: dict[str, int] = {"crystal-mapper": 4, "tv-strip": 3, "porch-rail": 2,
                                       "hue-area/bulb-1": 1}
        #: the hold that stands, and (at_s, hold id, why) for each that ended
        self.hold_now: Optional[Hold] = None
        self.holds_ended: list[tuple[float, str, str]] = []
        self._holds = 0
        self.port: Optional[int] = None
        self._offers: dict[str, _Offer] = {}
        self._turn_show: Optional[str] = None
        self._turn_offer: Optional[_Offer] = None
        self.turn_number = 0
        self._watchers: list[tuple[type, Optional[str], asyncio.Queue]] = []
        self._connections = 0
        self._writers: set = set()
        self._serving: set[asyncio.Task] = set()
        self._server: Optional[asyncio.AbstractServer] = None
        self._lapses: Optional[asyncio.Task] = None
        self._changed: Optional[asyncio.Event] = None
        self._reading: Optional[asyncio.Event] = None
        self._stopped = False

    # ── reaching it ─────────────────────────────────────────────────────────

    async def serve(self) -> "StandIn":
        self._stopped = False
        self._server = await asyncio.start_server(self._serve, HOST, self.port or 0,
                                                  limit=self.limit)
        self.port = self._server.sockets[0].getsockname()[1]
        SERVING.add((HOST, self.port))
        return self

    async def connect(self) -> tuple:
        """A connection without a socket; a stand-in that is stopped refuses
        it as a closed port does."""
        if self._stopped:
            raise ConnectionRefusedError("the stand-in is stopped")
        pipe = _Pipe(self.limit)
        ours, theirs = pipe.readers
        task = asyncio.get_running_loop().create_task(self._serve(ours, _End(pipe, theirs)))
        self._serving.add(task)
        task.add_done_callback(self._serving.discard)
        return theirs, _End(pipe, ours)

    async def stop(self) -> None:
        """Stop answering: close the port and every connection. The offers
        stand until their leases end, as they do when a program's
        connection drops."""
        self._stopped = True
        SERVING.discard((HOST, self.port))
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for writer in list(self._writers):
            writer.close()
        if server is not None:
            await server.wait_closed()
        for task in list(self._serving):
            task.cancel()
        await asyncio.gather(*self._serving, return_exceptions=True)

    def resume(self) -> None:
        """Answer again after stop(), for connections without a socket; a
        stand-in that listens is started again with serve()."""
        self._stopped = False

    async def close(self) -> None:
        await self.stop()
        if self._lapses is not None:
            self._lapses.cancel()
            await asyncio.gather(self._lapses, return_exceptions=True)
            self._lapses = None

    def hold(self) -> None:
        """Answer nothing more until release(): an engine that has stalled."""
        self._gate().clear()

    def release(self) -> None:
        self._gate().set()

    def _gate(self) -> asyncio.Event:
        if self._reading is None:
            self._reading = asyncio.Event()
            self._reading.set()
        return self._reading

    # ── what a test reads ───────────────────────────────────────────────────

    @property
    def connections(self) -> int:
        """How many connections have been opened to it."""
        return self._connections

    def writes(self) -> list[m.Message]:
        """The base writes it took, in the order they came."""
        return [r.message for r in self.records if r.taken]

    def refused(self) -> list[Record]:
        return [r for r in self.records if r.taken is False]

    def of(self, *kinds: type) -> list[Record]:
        return [r for r in self.records if isinstance(r.message, kinds)]

    @property
    def holder(self) -> Optional[str]:
        self._settle()
        return self._turn_show

    def lease_left_s(self, show: str) -> Optional[float]:
        self._expire()
        held = self._offers.get(show)
        return None if held is None else held.until - self.clock()

    def push(self, frame: m.Message) -> None:
        """Send a sound or preview frame to every watcher of its feed."""
        feed = m.WatchSound if isinstance(frame, m.SoundFrame) else m.WatchPreview
        for kind, _show, queue in self._watchers:
            if kind is feed:
                queue.put_nowait(frame)

    @classmethod
    def shown(cls, writes: list) -> dict[str, dict]:
        """What each group runs on an engine that took `writes` in order
        in one turn."""
        engine = cls()
        for write in writes:
            engine._tell(write)
        return engine.groups

    def steady_color(self, light: str) -> Optional[tuple[float, ...]]:
        """The colour `light` is drawn in while it is held on a steady
        colour; None while it is not."""
        held = self.outputs.get(light)
        if held is None or held.state != "steady":
            return None
        scale = (1.0 if self.steady is None
                 else self.steady.scales.get(light, self.steady.default))
        return tuple(float(channel) * scale for channel in held.color)

    def watching(self, kind: type) -> int:
        return sum(1 for watched, _show, _queue in self._watchers if watched is kind)

    # ── the socket ──────────────────────────────────────────────────────────

    async def _serve(self, reader: asyncio.StreamReader, writer: Any) -> None:
        task = asyncio.current_task()
        self._serving.add(task)
        self._connections += 1
        connection = self._connections
        self._writers.add(writer)
        if self._lapses is None:
            self._changed = asyncio.Event()
            self._lapses = asyncio.get_running_loop().create_task(self._watch_lapses())
        try:
            while True:
                line = await reader.readline()
                if not line:
                    return
                await self._gate().wait()
                if self.delay_s:
                    await asyncio.sleep(self.delay_s)
                try:
                    message = m.decode(line)
                except m.MessageError as error:
                    await self._send(writer, _refused("invalid", str(error)))
                    continue
                if self.slow.get(message.KIND):
                    await asyncio.sleep(self.slow[message.KIND])
                if isinstance(message, m.WatchSound) and not self.hears:
                    self.records.append(Record(self.clock(), connection, message))
                    await self._send(writer, _refused(
                        "invalid", "this engine is not listening to any sound"))
                    continue
                if isinstance(message, _FEEDS):
                    self.records.append(Record(self.clock(), connection, message))
                    await self._feed(reader, writer, message)
                    return
                await self._send(writer, self._answer(writer, connection, message))
        except (ConnectionError, ValueError):
            pass
        finally:
            self._writers.discard(writer)
            self._serving.discard(task)
            writer.close()

    @staticmethod
    async def _send(writer: Any, message: m.Message) -> None:
        writer.write(m.encode(message).encode("utf-8") + b"\n")
        await writer.drain()

    async def _feed(self, reader: asyncio.StreamReader, writer: Any, request: m.Message) -> None:
        queue: asyncio.Queue = asyncio.Queue()
        show = getattr(request, "show", None)
        watcher = (type(request), show, queue)
        if isinstance(request, m.WatchTurn):
            self._settle()
            queue.put_nowait(self._turn_message(show, show == self._turn_show))
        self._watchers.append(watcher)

        async def send() -> None:
            while True:
                await self._send(writer, await queue.get())

        sender = asyncio.create_task(send())
        closed = asyncio.create_task(reader.read())
        try:
            await asyncio.wait({sender, closed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._watchers.remove(watcher)
            for task in (sender, closed):
                task.cancel()
            await asyncio.gather(sender, closed, return_exceptions=True)

    # ── whose turn it is ────────────────────────────────────────────────────

    def _expire(self) -> None:
        now = self.clock()
        for show in [s for s, offer in self._offers.items() if now >= offer.until]:
            del self._offers[show]

    def _holder(self) -> tuple[Optional[str], Optional[_Offer]]:
        self._expire()
        for show in m.BASE_SHOWS:
            if show in self._offers:
                return show, self._offers[show]
        return None, None

    def _settle(self) -> None:
        show, offer = self._holder()
        if offer is self._turn_offer:
            return
        was = self._turn_show
        self._turn_show, self._turn_offer = show, offer
        self.turn_number += 1
        self.turns.append((self.clock(), self.turn_number, show))
        if was != show:
            self.groups.clear()
            self.outputs.clear()
            self.steady = None
        for kind, watched, queue in self._watchers:
            if kind is m.WatchTurn and watched in (was, show):
                queue.put_nowait(self._turn_message(watched, watched == show))

    async def _watch_lapses(self) -> None:
        while True:
            self._changed.clear()
            self._expire()
            self._hold_tick()
            hold = self.hold_now
            lapse = min([offer.until for offer in self._offers.values()]
                        + ([min(hold.ends, hold.lapses)] if hold is not None else []),
                        default=None)
            wait = None if lapse is None else max(0.0, lapse - self.clock())
            try:
                await asyncio.wait_for(self._changed.wait(), wait)
            except asyncio.TimeoutError:
                pass
            self._settle()
            self._hold_tick()

    def _turn_message(self, show: str, yours: bool, refusal: Optional[m.Refusal] = None,
                      lease_s: Optional[float] = None) -> m.BaseTurn:
        return m.BaseTurn(ok=refusal is None, show=show, yours=yours, holder=self._turn_show,
                          turn=self.turn_number, lease_s=lease_s, refusal=refusal)

    def _offer(self, message: m.Message, owner: Any) -> m.BaseTurn:
        show = message.show
        self._expire()
        held = self._offers.get(show)
        theirs = held is not None and held.owner is not owner and not held.owner.is_closing()
        wrong = None
        if isinstance(message, m.OfferBase):
            if not MIN_LEASE_S <= message.lease_s <= MAX_LEASE_S:
                wrong = m.Refusal("invalid", f"a lease is {MIN_LEASE_S} to {MAX_LEASE_S} "
                                             f"seconds, not {message.lease_s!r}")
            elif theirs:
                wrong = m.Refusal("not-your-turn", f"another connection is offering {show}")
            elif held is not None and held.owner is owner:
                held.lease_s, held.until = message.lease_s, self.clock() + message.lease_s
            else:
                self._offers[show] = _Offer(owner, message.lease_s,
                                            self.clock() + message.lease_s)
        elif isinstance(message, m.RenewBase):
            if held is None or held.owner is not owner:
                wrong = m.Refusal("lapsed", f"this connection has no {show} offer to renew; "
                                            "offer it again")
            else:
                held.until = self.clock() + held.lease_s
        elif theirs:
            wrong = m.Refusal("not-your-turn", f"another connection is offering {show}")
        else:
            self._offers.pop(show, None)
        self._settle()
        offer = self._offers.get(show)
        mine = offer is not None and offer.owner is owner
        if self._changed is not None:
            self._changed.set()
        return self._turn_message(show, mine and offer is self._turn_offer, wrong,
                                  offer.lease_s if mine else None)

    # ── the hold ────────────────────────────────────────────────────────────

    def _restart_turn(self) -> None:
        """A turn that starts again with the next number, for the show that
        has it, so its program sends its whole state."""
        self._settle()
        self.turn_number += 1
        self.turns.append((self.clock(), self.turn_number, self._turn_show))
        for kind, watched, queue in self._watchers:
            if kind is m.WatchTurn and watched == self._turn_show:
                queue.put_nowait(self._turn_message(watched, True))

    def _end_hold(self, why: str) -> None:
        hold, self.hold_now = self.hold_now, None
        self.holds_ended.append((self.clock(), hold.id, why))
        self._restart_turn()

    def _hold_tick(self) -> None:
        hold = self.hold_now
        if hold is not None:
            why = hold.over(self.clock())
            if why is not None:
                self._end_hold(why)

    def _describe(self) -> dict:
        self._hold_tick()
        hold, now = self.hold_now, self.clock()
        if hold is None:
            return {"held": False}
        return {"held": True, "hold": hold.id, "holder": hold.holder,
                "lights": list(hold.lights), "ends_in_s": round(hold.ends - now, 3),
                "lapses_in_s": round(min(hold.lapses, hold.ends) - now, 3), "warnings": []}

    def _gone(self, name: str) -> Optional[m.Refusal]:
        self._hold_tick()
        if self.hold_now is not None and self.hold_now.id == name:
            return None
        why = next((w for _at, ended, w in self.holds_ended if ended == name), None)
        return m.Refusal("lapsed", m.ENDED_SAYS + why if why else "there is no such hold")

    def held_refusal(self) -> Optional[m.Refusal]:
        """Why a write is refused for the hold now, or None."""
        self._hold_tick()
        hold = self.hold_now
        if hold is None:
            return None
        return m.Refusal("not-your-turn",
                         f"{m.HOLDER_NAMES[hold.holder]} {m.HELD_SAYS}; its hold ends in "
                         f"at most {hold.ends - self.clock():.0f} s")

    def _on_hold(self, message: m.Message) -> m.HoldResult:
        now = self.clock()
        if isinstance(message, m.OpenHold):
            unknown = [light for light in message.lights if light not in self.pixels]
            if unknown:
                return m.HoldResult(ok=False, refusal=m.Refusal(
                    "invalid", f"the engine has no light {unknown[0]!r}"))
            self._hold_tick()
            old = self.hold_now
            if message.holder == "preview" and old is not None and old.holder != "preview":
                return m.HoldResult(ok=False, refusal=self.held_refusal())
            self._holds += 1
            self.hold_now = Hold(f"hold-{self._holds}", message.holder, message.lights,
                                 now + message.seconds, message.lease_s,
                                 now + message.lease_s)
            if old is not None:
                self.holds_ended.append(
                    (now, old.id, f"{m.HOLDER_NAMES[message.holder]}'s hold replaced it"))
            if self._changed is not None:
                self._changed.set()
            return m.HoldResult(ok=True, result=self._describe())
        if isinstance(message, m.RenewHold):
            refusal = self._gone(message.hold)
            if refusal is not None:
                return m.HoldResult(ok=False, refusal=refusal)
            self.hold_now.lapses = now + self.hold_now.lease_s
            if self._changed is not None:
                self._changed.set()
            return m.HoldResult(ok=True, result=self._describe())
        if isinstance(message, m.DrawHold):
            refusal = self._gone(message.hold)
            if refusal is not None:
                return m.HoldResult(ok=False, refusal=refusal)
            hold = self.hold_now
            pictures = {light: [[0, 0, 0]] * self.pixels[light] for light in hold.lights}
            for light, picture in message.pictures.items():
                if light not in hold.lights:
                    return m.HoldResult(ok=False, refusal=m.Refusal(
                        "invalid", f"the hold does not name {light!r}"))
                if len(picture) != self.pixels[light]:
                    return m.HoldResult(ok=False, refusal=m.Refusal(
                        "invalid", f"{light} has {self.pixels[light]} pixels, and its "
                                   f"picture {len(picture)}"))
                pictures[light] = [list(pixel) for pixel in picture]
            hold.pictures = pictures
            hold.draws += 1
            return m.HoldResult(ok=True, result={**self._describe(), "sent_steady_s": now})
        if isinstance(message, m.EndHold):
            self._hold_tick()
            hold = self.hold_now
            ended = hold is not None and message.hold in (None, hold.id)
            if ended:
                self._end_hold("it was ended")
            return m.HoldResult(ok=True, result={**self._describe(), "ended": ended})
        return m.HoldResult(ok=True, result=self._describe())

    # ── answers ─────────────────────────────────────────────────────────────

    def _answer(self, writer: Any, connection: int, message: m.Message) -> m.Message:
        now = self.clock()
        if isinstance(message, (m.OpenHold, m.RenewHold, m.DrawHold, m.EndHold, m.GetHold)):
            self.records.append(Record(now, connection, message))
            refusal = self.refusing.get(message.KIND)
            if refusal is not None:
                return m.HoldResult(ok=False, refusal=refusal)
            return self._on_hold(message)
        if isinstance(message, (m.OfferBase, m.RenewBase, m.DropBase)):
            reply = self._offer(message, writer)
            self.records.append(Record(now, connection, message))
            return reply
        if isinstance(message, _GATED):
            refusal = self._write_refusal(writer, message)
            self.records.append(Record(now, connection, message, refusal is None,
                                       refusal.code if refusal else None))
            if refusal is not None:
                return m.WriteResult(ok=False, refusal=refusal)
            self.on_the_lights = self._turn_show
            self._tell(message)
            timing = getattr(message, "timing", None)
            return m.WriteResult(
                ok=True, due_steady_s=None if timing is None else timing.due_steady_s(now))
        self.records.append(Record(now, connection, message))
        if isinstance(message, m.NowPlaying):
            return m.WriteResult(ok=True)
        if isinstance(message, m.GetStatus):
            refusal = self.refusing.get(message.KIND)
            if refusal is not None:
                return _refused(refusal.code, refusal.detail)
            return self._status()
        if isinstance(message, m.GetGroups):
            named = self.groups if message.groups is None else {
                g: self.groups[g] for g in message.groups if g in self.groups}
            return m.Groups(ok=True, groups=m.plain_copy(named))
        if isinstance(message, m.GetCatalogue):
            return self._catalogue()
        if isinstance(message, m.KeepLooks):
            if message.whole:
                self.looks.clear()
                self.whole_look_sets += 1
            for key in message.drop:
                self.looks.pop(key, None)
            for look in message.looks:
                self.looks[look.key] = look
            return m.LooksHeld(ok=True, versions={k: v.version for k, v in self.looks.items()})
        if isinstance(message, m.GetLooks):
            return m.Looks(looks=tuple(look for key, look in self.looks.items()
                                       if message.keys is None or key in message.keys))
        if isinstance(message, m.GetFreshness):
            return m.Freshness(live=True, fresh=True,
                               stale_after_s=message.stale_after_s or 2.0, groups={})
        if isinstance(message, _SETTINGS):
            return self._settings(message)
        return _refused("invalid", f"the engine does not answer {message.KIND} messages")

    def _settings(self, message: m.Message) -> m.SettingsResult:
        refusal = self.refusing.get(message.KIND)
        if refusal is not None:
            return m.SettingsResult(ok=False, refusal=refusal)
        try:
            result = self._light_settings(message)
        except LookupError as exc:
            return m.SettingsResult(ok=False, refusal=m.Refusal("invalid", str(exc.args[0])))
        return m.SettingsResult(ok=True, result=m.plain_copy(result))

    def _light_settings(self, message: m.Message) -> dict:
        if isinstance(message, m.GetLights):
            return {"source": "live", "devices": [self.lights[i] for i in sorted(self.lights)]}
        if isinstance(message, m.GetSettings):
            return {"bridges": {}, "roles": {}, "groups": [
                {"id": group, **self.light_groups[group]} for group in sorted(self.light_groups)]}
        if isinstance(message, m.SaveLight):
            if message.light is None:
                name = str(message.config.get("name") or "").strip()
                light = name.lower().replace(" ", "-")
                self.lights[light] = {
                    "id": light, "type": message.light_type, "config": dict(message.config),
                    "name": name, "timing_offset_ms": 0, "online": None, "active": None,
                    "virtuals": [light], "categories": {light: []}, "places": [], "grid": None}
            else:
                light = message.light
                entry = self._light(light)
                entry["config"] = {**entry["config"], **message.config}
                entry["name"] = entry["config"].get("name") or entry["name"]
            return {"status": "applied", "light": self.lights[light]}
        if isinstance(message, m.SetLightOffset):
            entry = self._light(message.light)
            entry["timing_offset_ms"] = max(-1000, min(1000, message.timing_offset_ms))
            return {"status": "applied", "light": message.light,
                    "timing_offset_ms": entry["timing_offset_ms"]}
        if isinstance(message, m.SetGroupCategories):
            if not any(message.group in entry["virtuals"] for entry in self.lights.values()):
                raise LookupError(f"the engine has no light group named {message.group!r}")
            wanted = [self._category(name) for name in message.categories]
            for name, groups in self.categories.items():
                self.categories[name] = [g for g in groups if g != message.group] + (
                    [message.group] if name in wanted else [])
            self._regroup()
            return {"status": "applied", "group": message.group,
                    "categories": list(message.categories)}
        return self._change_categories(message)

    def _change_categories(self, message: m.Message) -> dict:
        if isinstance(message, m.CreateCategory):
            name = self._free_name(message.name)
            category = self._category_id(name)
            self.category_details[name] = {
                "parent_id": self._category_id(self._category(message.parent))
                if message.parent else None,
                "role": message.role, "effects": list(message.effects or ())}
            self.categories[name] = list(message.groups or ())
        elif isinstance(message, m.RenameCategory):
            old = self._category(message.name)
            name, category = self._free_name(message.new_name, but=old), self._category_id(old)
            self.category_details[name] = {**self.category_details.pop(old, {}), "id": category}
            self.categories[name] = self.categories.pop(old)
        else:
            name = self._category(message.name)
            category = self._category_id(name)
            self.category_details.pop(name, None)
            del self.categories[name]
            for details in self.category_details.values():
                if details.get("parent_id") == category:
                    details["parent_id"] = None
        self._regroup()
        return {"status": "applied", "id": category, "name": name}

    def _category_id(self, name: str) -> str:
        return (self.category_details.get(name) or {}).get("id") or f"id-of-{name}"

    def _category(self, name: str) -> str:
        for known in self.categories:
            if name in (known, self._category_id(known)):
                return known
        raise LookupError(f"there is no category named {name!r}")

    def _free_name(self, name: str, but: Optional[str] = None) -> str:
        if any(known.lower() == name.lower() for known in self.categories if known != but):
            raise LookupError(f"a category named {name!r} already exists")
        return name

    def _regroup(self) -> None:
        for entry in self.lights.values():
            entry["categories"] = {
                group: [name for name, groups in self.categories.items() if group in groups]
                for group in entry["virtuals"]}

    def _light(self, light: str) -> dict:
        if light not in self.lights:
            raise LookupError(f"the engine has no light named {light!r}")
        return self.lights[light]

    def _write_refusal(self, writer: Any, message: m.Message) -> Optional[m.Refusal]:
        self._settle()
        show, offer = self._holder()
        if offer is None or offer.owner is not writer:
            why = (f"it is the {show} show's turn" if show
                   else "no base show is offered on this connection")
            return m.Refusal("not-your-turn",
                             f"{why}; offer a base show and write in its turn")
        if isinstance(message, m.SetFrameCaps) and show != "house":
            return m.Refusal("invalid", "only the house show caps frame rates")
        held = self.held_refusal()
        if held is not None:
            return held
        return self.refusing.get(message.KIND)

    def _tell(self, message: m.Message) -> None:
        if isinstance(message, m.SetEffects):
            for write in message.writes:
                self._told(write.group, write.effect_type, write.config)
        elif isinstance(message, m.MoveSettings):
            self._told(message.group, message.effect_type, message.params)
        elif isinstance(message, m.TellValues):
            self._told(message.group, message.effect_type, message.values)
        elif isinstance(message, m.SetOutputState):
            for light in message.lights:
                self.outputs[light] = message
        elif isinstance(message, m.ClearOutput):
            if message.lights is not None:
                for light in message.lights:
                    self.outputs.pop(light, None)
            elif message.settled_only:
                # A light shown as the effect again changes no pixel.
                for light in [k for k, v in self.outputs.items() if v.state == "show"]:
                    del self.outputs[light]
            else:
                self.outputs.clear()
        elif isinstance(message, m.SetSteadyScale):
            self.steady = message

    def _told(self, group: str, effect_type: str, values: dict) -> None:
        held = self.groups.setdefault(group, {"id": group, "active": True, "config": {},
                                              "effect": {"type": effect_type, "config": {}}})
        if held["effect"]["type"] != effect_type:
            held["effect"] = {"type": effect_type, "config": {}}
        held["effect"]["config"].update(m.plain_copy(values))

    def _status(self) -> m.EngineStatus:
        self._settle()
        now = self.clock()
        return m.EngineStatus(
            ownership=m.Ownership(owner="engine", updated_wall_s=0.0), live=True,
            starting=self.starting, scope=None, audio=dict(self.audio),
            output=m.plain_copy(self.output),
            withheld=dict(self.withheld),
            suspended=False, suspended_lights=None, pulse_mods={},
            light_delays_ms=dict(self.light_delays_ms), background_fade_s=1.0, gain_masks={},
            write_seam={"writes": len(self.writes())}, activation=None, song=None, scene=None,
            planned_writes=0, recent_refusals=(),
            base={"holder": self._turn_show, "turn": self.turn_number,
                  "on_the_lights": self.on_the_lights,
                  "offers": {show: round(max(0.0, offer.until - now), 3)
                             for show, offer in self._offers.items()}})

    def _catalogue(self) -> m.Catalogue:
        if self.catalogue is not None:
            return self.catalogue
        categories = {name: {"parent_id": None, "role": None, "effects": [],
                             **self.category_details.get(name, {}),
                             "id": self._category_id(name), "groups": list(groups),
                             "all_groups": list(groups)}
                      for name, groups in self.categories.items()}
        return m.Catalogue(categories=categories, effects={}, effect_sets={},
                           all_groups=tuple(g for groups in self.categories.values()
                                            for g in groups))


def _refused(code: str, sentence: str) -> m.WriteResult:
    return m.WriteResult(ok=False, refusal=m.Refusal(code, sentence))


def alone_of_the_house_program(setattr: Callable[..., None] = setattr) -> None:
    """While the record names the other engine, the app waits for the house
    program's first answer before music does anything. A harness with no
    house program ends that wait, which leaves music as after an answer with
    no mode; a test passes its monkeypatch.setattr."""
    setattr(house_program, "waiting", lambda: False)


def song_writes(song: str = "fina_analysed") -> list[tuple[int, m.Message]]:
    """(milliseconds into the run, message) for every write in the stored
    log of one song's dark run (tests/fixtures/engine_writes), in order: a
    scene fire's effect changes as one SetEffects, a glide as MoveSettings,
    a jump as TellValues."""
    log = Path(__file__).parent / "fixtures" / "engine_writes" / f"{song}.log"
    out: list[tuple[int, m.Message]] = []
    fire: Optional[tuple] = None
    for line in log.read_text().splitlines():
        at, who, what, rest = line.split(" ", 3)
        if who == "exec":
            call = json.loads(rest)
            out.append((int(at), m.MoveSettings(
                call["virtual_id"], call["effect_type"], call["params"],
                glide_ms=call["duration_ms"]) if what == "glide" else m.TellValues(
                call["virtual_id"], call["effect_type"], call["params"])))
            fire = None
            continue
        if what != "PUT":
            continue
        path, body = rest.split(" ", 1)
        put = json.loads(body)
        if "easing" in put:
            # the executor's own write, which the next line names
            continue
        write = m.GroupWrite(path.split("/")[3], put["type"], put["config"])
        how = (at, bool(put.get("cut")), json.dumps(put.get("program"), sort_keys=True))
        if fire == how and write.group not in {w.group for w in out[-1][1].writes}:
            out[-1] = (int(at), dataclasses.replace(
                out[-1][1], writes=out[-1][1].writes + (write,)))
        else:
            out.append((int(at), m.SetEffects(writes=(write,), cut=how[1],
                                              program=put.get("program"))))
            fire = how
    return out


async def until(check: Callable[[], Any], timeout_s: float = 10.0) -> bool:
    """Whether `check()` holds within `timeout_s`, for a test on a real
    clock that waits for the other side of a socket."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not check():
        if loop.time() > deadline:
            return False
        await asyncio.sleep(0.01)
    return True


class SteppedLoop(StepLoop):
    """An event loop whose time moves only when nothing is ready to run, so
    a lease of seconds passes at once and every wait ends in the same order
    each run. Its time is `clock`, which a test hands to the stand-in and
    the engine under test; the process's own clocks are left alone."""

    def __init__(self) -> None:
        self.clock = Clock()
        super().__init__(self.clock)

    def time(self) -> float:
        return self.clock.seconds()


def run_stepped(scenario: Callable[[Clock], Any]) -> Any:
    """Run `scenario(clock)`, a coroutine function, on a SteppedLoop."""
    loop = SteppedLoop()
    try:
        return loop.run_until_complete(scenario(loop.clock))
    finally:
        left = asyncio.all_tasks(loop)
        for task in left:
            task.cancel()
        loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
        loop.close()
