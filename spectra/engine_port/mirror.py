"""MirroringEngine: today's engine keeps driving the lights, and a copy of
every write goes to the other engine. Behind a setting that is off by
default (settings.EngineLink.mirror).

A write waits for nothing here. After today's engine has taken it, the copy
is put on a bounded queue and the call returns; a full queue drops its
oldest copy and counts it. `Sender` is the only thing that touches the socket: it holds
a `music` offer for as long as the mirror is on (the other engine lets base
writes through only in an offer's turn, and today's engine writes the house
looks too), empties the queue in order, and when the other engine is
stopped or slow it is the sender that waits, never a write.

How far the other engine can fall behind is bounded by the queue: the
sender keeps no more than WINDOW lines unanswered, so a slow engine fills
the queue instead of a socket's buffer. A copy that is not sent as itself
still moves the kept state (show_state.ShowState), and that state goes out
whole before the next copy, so the other engine is late but is not left
showing what today's engine has moved on from:

  * a full queue drops its oldest copy (`dropped_full`) into the state
  * while the engine does not answer, every copy goes there
    (`not_sent_down`), and the state goes out when the mirror's turn
    starts again
  * a sender that is closed with copies still queued (the mirror turned
    off, or the lights moved to the other engine) puts them there too,
    under the same count

A flash and a planned write that are dropped are gone: the other engine
keeps a flash only for its moment, and a planned write only within the
turn it was sent in. A planned write that was sent joins the state at its
moment, and one still waiting when the sender's turn is over, or a new one
starts, is let go (show_state.ShowState).

The copy of MoveSettings and TellValues carries the values today's engine
wrote, the room's brightness dimmer applied once.

The looks today's engine is given to keep go to the other engine too, the
whole set on a connection of its own after each change and each time the
sender connects, a few looks a message, so neither a write's copy nor the
music program waits behind a hundred looks.

The time the mirror adds to each write is recorded (`Sender.costs`, in
nanoseconds, from just after today's engine answered to the return), and
`status()` gives its middle, its 99th of 100 and its longest.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import logging
import time
from collections import deque
from typing import Any, Callable, Optional

from spectra.engine_port import dimmer, link, port, settings
from spectra.engine_port import messages as m
from spectra.engine_port.link import Link, LinkDown
from spectra.engine_port.remote import (BASE_WRITES, LEASE_S, LOOKS_A_MESSAGE,
                                        LOOKS_TIMEOUT_S, RENEW_EVERY_S, RETRY_S, SHOW,
                                        _settings_connect)
from spectra.engine_port.show_state import ShowState

logger = logging.getLogger(__name__)

#: Copies waiting for the sender: over a minute of the busiest second in
#: the stored whole-song runs (24 writes).
QUEUE_SIZE = 2048
#: How many writes' costs and answers are kept for the percentiles.
SAMPLES_KEPT = 8192
#: The bar each write's mirror cost is held to, for 99 writes of 100.
COST_BAR_NS = 200_000
#: A sender that cannot hand the engine its lines for this long reconnects.
DRAIN_TIMEOUT_S = 5.0
#: Lines written between waits for the socket to take them.
DRAIN_EVERY = 32
#: Lines the sender leaves unanswered before it holds the rest in the queue.
#: The renewal of its offer waits behind them, so at 30 ms a line this is
#: half a second of a three-second lease.
WINDOW = 16
#: How long after the other engine did not keep the looks they are sent again.
LOOKS_RETRY_S = 10.0

_REPLY_WRITES = ("set_effects", "move_settings", "tell_values", "set_group_config",
                 "set_group_active", "create_effect", "set_output_state", "set_level",
                 "flash", "clear_output", "set_suspension", "set_steady_scale",
                 "set_pulse_mod", "clear_pulse_mods", "set_background_fade",
                 "set_gain_masks", "now_playing")


def _spread(samples, scale: float) -> Optional[dict]:
    if not samples:
        return None
    ordered = sorted(samples)
    last = len(ordered) - 1
    return {"p50": round(ordered[last // 2] / scale, 3),
            "p99": round(ordered[min(last, (len(ordered) * 99) // 100)] / scale, 3),
            "max": round(ordered[last] / scale, 3), "samples": len(ordered)}


def copy_of(msg: m.Message, written: Any = None, *,
            direct: bool = False) -> Optional[m.Message]:
    """The copy of a write today's engine has taken, as the other engine is
    sent it; None for a message that is no base write and for a settings
    write today's engine had nothing to write for. `written` is what the
    direct face returned for it."""
    if not isinstance(msg, BASE_WRITES):
        return None
    if isinstance(msg, (m.MoveSettings, m.TellValues)):
        if not direct:
            return dimmer.final(msg, dimmer.room_multiplier())
        if written is None:
            return None
        if isinstance(msg, m.MoveSettings):
            if written != msg.params:
                return dataclasses.replace(msg, params=written)
        elif written != msg.values:
            return dataclasses.replace(msg, values=written)
    return msg


class Sender:
    def __init__(self, *, connect: Optional[link.Connect] = None,
                 state: Optional[ShowState] = None,
                 clock: Callable[[], float] = time.monotonic,
                 queue_size: int = QUEUE_SIZE) -> None:
        self._connect = connect or _settings_connect
        if state is not None and state.clock is not clock:
            raise ValueError("the show state must read the sender's own clock, "
                             "or its planned writes land at other moments")
        self.state = state if state is not None else ShowState(clock=clock)
        self._clock = clock
        self._link = Link(self._connect)
        self._queue: deque[m.Message] = deque()
        self._queue_size = queue_size
        self._task: Optional[asyncio.Task] = None
        self._wake: Optional[asyncio.Event] = None
        self._state_turn: Optional[int] = None
        #: the engine was not sent a copy the state holds
        self._behind = False
        self._looks: dict[str, m.Look] = {}
        self._looks_changed: Optional[asyncio.Event] = None
        #: how many looks the other engine said it holds; None until it has
        self.looks_held: Optional[int] = None
        self.costs: deque[int] = deque(maxlen=SAMPLES_KEPT)
        self.round_trips: deque[int] = deque(maxlen=SAMPLES_KEPT)
        self.writes = 0
        self.over_bar = 0
        self.copies = 0
        self.sent = 0
        self.state_sends = 0
        self.dropped_full = 0
        self.not_sent_down = 0
        self.refused: dict[str, int] = {}
        self.connects = 0
        self.last_error: Optional[str] = None

    # ── the write's side: never waits ───────────────────────────────────────

    def copy(self, msg: m.Message, written: Any = None, *, direct: bool = False) -> None:
        """Queue a copy of a write today's engine has taken. `written` is
        what the direct face returned for it."""
        began = time.perf_counter_ns()
        copied = False
        try:
            msg = copy_of(msg, written, direct=direct)
            if msg is None:
                return
            copied = True
            self.copies += 1
            if len(self._queue) >= self._queue_size:
                # The oldest, so the state takes the copies in the order
                # they were made.
                self.state.note(self._queue.popleft(), sent=False)
                self.dropped_full += 1
                self._behind = True
            self._queue.append(msg)
            self.start()
            if self._wake is not None:
                self._wake.set()
        finally:
            self.writes += 1
            if copied:
                # Only what was copied: a message the mirror ignores does no
                # copying, so it would dilute the figure the bar is read from.
                cost = time.perf_counter_ns() - began
                self.costs.append(cost)
                if cost > COST_BAR_NS:
                    self.over_bar += 1

    def keep_looks(self, msg: m.KeepLooks) -> None:
        """Today's engine has kept `msg`: keep the same set here for the
        other engine. Never waits."""
        if msg.whole:
            self._looks = {}
        for key in msg.drop:
            self._looks.pop(key, None)
        for look in msg.looks:
            self._looks[look.key] = look
        self.start()
        if self._looks_changed is not None:
            self._looks_changed.set()

    # ── the sender ──────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._wake = asyncio.Event()
        self._looks_changed = asyncio.Event()
        self._task = loop.create_task(self._run(), name="engine-mirror")

    def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            try:
                task.cancel()
            except RuntimeError:
                # its event loop has closed
                pass
            self._link.close()
        # The state is what the next engine reached starts from: it has to
        # end at the look that is showing, not at the last copy sent.
        self._shelve()

    def _shelve(self) -> None:
        """Copies that will not be sent as themselves (the engine is not
        answering, or the sender is closing) still move the state the
        engine is sent at its next turn start."""
        while self._queue:
            self.state.note(self._queue.popleft(), sent=False)
            self.not_sent_down += 1

    async def _pause(self, seconds: float) -> None:
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    def _answered(self, kind: str, began: int, reply: "asyncio.Future") -> None:
        if reply.cancelled() or reply.exception() is not None:
            return
        self.round_trips.append(time.perf_counter_ns() - began)
        refusal = getattr(reply.result(), "refusal", None)
        if refusal is not None:
            self.refused[refusal.code] = self.refused.get(refusal.code, 0) + 1
            self.last_error = f"{kind} refused: {refusal.code}: {refusal.detail}"
        if self._wake is not None:
            self._wake.set()

    def _post(self, msg: m.Message) -> None:
        self._link.post(msg).add_done_callback(
            functools.partial(self._answered, msg.KIND, time.perf_counter_ns()))

    def _send_state(self) -> None:
        self._behind = False
        for msg in self.state.messages():
            self._post(msg)
        self.state_sends += 1

    async def _drain(self) -> None:
        try:
            await asyncio.wait_for(self._link.drain(), DRAIN_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise LinkDown(f"the engine took no line for {DRAIN_TIMEOUT_S} s") from None

    async def _turn(self, request: m.Message) -> None:
        """Offer or renew, and send the whole state when a turn starts."""
        reply = await self._link.request(request)
        if not isinstance(reply, m.BaseTurn) or not reply.ok:
            refusal = getattr(reply, "refusal", None)
            raise LinkDown(f"{request.KIND} was not taken: "
                           f"{refusal.detail if refusal else reply.KIND}")
        if not reply.yours or reply.turn != self._state_turn:
            # The engine lets a turn's planned writes go when it ends, and
            # starts the next from nothing the last holder left.
            self.state.drop_planned()
        if reply.yours and reply.turn != self._state_turn:
            # The queue holds only copies younger than the state, so they
            # follow it as themselves.
            self._send_state()
            self._state_turn = reply.turn
            await self._drain()

    async def _carry_looks(self) -> None:
        """The other engine's copy of the looks, on a connection of its
        own for as long as the sender's is up."""
        side = Link(self._connect)
        unsent = True
        try:
            while True:
                if not self._looks or not (unsent or self._looks_changed.is_set()):
                    await self._looks_changed.wait()
                    continue
                self._looks_changed.clear()
                looks = tuple(self._looks.values())
                try:
                    if not side.up:
                        await side.open()
                    for first in range(0, len(looks), LOOKS_A_MESSAGE):
                        reply = await side.request(
                            m.KeepLooks(looks=looks[first:first + LOOKS_A_MESSAGE],
                                        whole=first == 0), LOOKS_TIMEOUT_S)
                        if not (isinstance(reply, m.LooksHeld) and reply.ok):
                            refusal = getattr(reply, "refusal", None)
                            raise LinkDown("the looks were not kept: "
                                           f"{refusal.detail if refusal else reply.KIND}")
                except (OSError, asyncio.TimeoutError, m.MessageError) as exc:
                    self.looks_held = None
                    self.last_error = f"looks: {type(exc).__name__}: {exc}"
                    unsent = True
                    await asyncio.sleep(LOOKS_RETRY_S)
                    continue
                unsent = False
                self.looks_held = len(reply.versions)
        finally:
            side.close()

    async def _run(self) -> None:
        while True:
            looks: Optional[asyncio.Task] = None
            try:
                await self._link.open()
                self.connects += 1
                self._state_turn = None
                await self._turn(m.OfferBase(SHOW, LEASE_S))
                looks = asyncio.create_task(self._carry_looks(), name="engine-mirror-looks")
                self.last_error = None
                renew_at = self._clock() + RENEW_EVERY_S
                while self._link.up:
                    written = 0
                    if self._behind and self._link.unanswered < WINDOW:
                        self._send_state()
                    while self._queue and self._link.unanswered < WINDOW:
                        msg = self._queue.popleft()
                        self.state.note(msg)
                        self._post(msg)
                        self.sent += 1
                        written += 1
                        if written % DRAIN_EVERY == 0:
                            await self._drain()
                    await self._drain()
                    now = self._clock()
                    if now >= renew_at:
                        renew_at = now + RENEW_EVERY_S
                        await self._turn(m.RenewBase(SHOW))
                    if not self._queue or self._link.unanswered >= WINDOW:
                        # An answer, a copy or the time to renew ends it.
                        await self._pause(max(0.0, renew_at - self._clock()))
                self.last_error = "the engine closed the connection"
            except (OSError, asyncio.TimeoutError, m.MessageError) as exc:
                # LinkDown is an OSError.
                self.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                if looks is not None:
                    looks.cancel()
                self._link.close()
            until = self._clock() + RETRY_S
            while True:
                self._shelve()
                left = until - self._clock()
                if left <= 0:
                    break
                await self._pause(left)

    def status(self) -> dict:
        return {
            "address": settings.load().address, "connected": self._link.up,
            "queue": len(self._queue), "queue_size": self._queue_size,
            "unanswered": self._link.unanswered,
            "writes": self.writes, "copies": self.copies, "sent": self.sent,
            "dropped_full": self.dropped_full, "not_sent_down": self.not_sent_down,
            "state_sends": self.state_sends,
            "refused": dict(self.refused), "connects": self.connects,
            "last_error": self.last_error,
            "cost_us": _spread(self.costs, 1_000.0),
            "cost_over_200us": self.over_bar,
            "round_trip_ms": _spread(self.round_trips, 1_000_000.0),
            "looks": {"kept": len(self._looks), "engine_holds": self.looks_held},
        }


class MirroringEngine:
    """Today's engine, with `sender` given a copy of each write it takes
    and of the looks it keeps. Every read, take, release, light setting and
    feed is today's engine's own."""

    def __init__(self, local: Any, sender: Sender) -> None:
        self._local = local
        self.sender = sender

    def __getattr__(self, name: str) -> Any:
        return getattr(self._local, name)

    async def apply(self, msg: m.Message) -> Any:
        written = await self._local.apply(msg)
        self.sender.copy(msg, written, direct=True)
        return written

    def apply_now(self, msg: m.Message) -> Any:
        out = self._local.apply_now(msg)
        self.sender.copy(msg)
        return out

    def send_steady_scale(self, msg: m.SetSteadyScale) -> None:
        self._local.send_steady_scale(msg)
        self.sender.copy(msg)

    async def keep_looks(self, msg: m.KeepLooks) -> m.LooksHeld:
        reply = await self._local.keep_looks(msg)
        if reply.ok:
            self.sender.keep_looks(msg)
        return reply

    def facts(self) -> dict:
        # The sender's link state and count of connects sit at the top too:
        # house lighting's looks watch the engine's lives there (_engine_life).
        status = self.sender.status()
        return {**self._local.facts(), "kind": "mirror", "connected": status["connected"],
                "connects": status["connects"], "mirror": status}


def _mirrored(name: str):
    async def write(self, msg: m.Message) -> m.WriteResult:
        result = await getattr(self._local, name)(msg)
        if result.ok:
            self.sender.copy(msg)
        return result
    write.__name__ = name
    return write


def _own(name: str):
    def passed(self, *args, **kwargs):
        return getattr(self._local, name)(*args, **kwargs)
    passed.__name__ = name
    return passed


for _name in _REPLY_WRITES:
    setattr(MirroringEngine, _name, _mirrored(_name))
# The port's protocol is checked against the class, which __getattr__ does
# not answer for.
for _name in vars(port.EnginePort) | vars(port.EngineReads):
    if not _name.startswith("_") and _name not in vars(MirroringEngine):
        setattr(MirroringEngine, _name, _own(_name))
