"""Stepped mode: the drawing code run one frame at a time, the same way every
time.

Three things make a live run differ from the last one: the clock, chance, and
which render thread got there first. Stepped mode takes all three over, for a
whole process:

  install_clock()   every clock an effect reads (time.time, time.time_ns,
                    time.monotonic, time.perf_counter and
                    timeit.default_timer) is one Clock that moves only when
                    the StepLoop has nothing left to do;
  Chance            every generator draws from its own seeded stream;
  Threadless        no render thread, effect thread or timer starts; step()
                    renders every virtual once, in the order given.

It patches process-wide state and undoes none of it, so it runs in an
interpreter of its own, never in the live process. Call install_clock() and
Chance.install() before importing anything from fx or spectra, because some
modules bind a clock as a default argument when they are defined, and call
Chance.reseed() once every import is done.

Audio is pushed, not captured: feed an fx.audio_ingest.HubMelbankSource the
samples of each step before calling step().

Wire capture: Wire turns a device's frame into the bytes its real driver would
send, on a socket that only remembers them.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import os
import random
import selectors
import sys
import threading
import time
import timeit
from types import SimpleNamespace
from typing import Callable

SEED = 20261227


class Clock:
    """Integer nanoseconds, so that advancing it never accumulates float error."""

    def __init__(self) -> None:
        self.start = self.ns = 1_000 * 10**9

    def advance(self, seconds: float) -> None:
        self.ns += max(1, math.ceil(seconds * 1e9))

    def seconds(self) -> float:
        return self.ns / 1e9

    def ms(self) -> int:
        return round((self.ns - self.start) / 1e6)


def install_clock() -> Clock:
    clock = Clock()
    epoch_ns = 1_800_000_000 * 10**9
    time.monotonic = time.perf_counter = timeit.default_timer = clock.seconds
    time.monotonic_ns = time.perf_counter_ns = lambda: clock.ns
    time.time = lambda: (epoch_ns + clock.ns) / 1e9
    time.time_ns = lambda: epoch_ns + clock.ns
    return clock


class Chance:
    """Every generator gets its own stream, named by the module that asked for
    it and how many it asked for before. One shared stream would let a draw
    anywhere, such as a library's at import, change what every generator made
    after it draws, and so differ between machines."""

    #: modules that only pass a request on: the caller is above them
    PASSING = ("random", "secrets", "uuid", "numpy")

    def __init__(self, seed: int = SEED) -> None:
        self.seed = seed
        self.base = random.Random
        self.counts: dict[str, int] = {}
        self.entropy: dict = {}
        #: (kind, detail) of every generator made and every draw
        self.note = lambda kind, detail: None

    def seed_for(self, name: str) -> int:
        return int.from_bytes(hashlib.sha256(f"{self.seed}|{name}".encode()).digest()[:8], "big")

    def caller(self) -> tuple[str, str]:
        frame = sys._getframe(2)
        while frame.f_back and str(frame.f_globals.get("__name__")).split(".")[0] in self.PASSING:
            frame = frame.f_back
        name = str(frame.f_globals.get("__name__"))
        return name, f"{name}:{frame.f_lineno}"

    def urandom(self, n: int) -> bytes:
        name, where = self.caller()
        if name not in self.entropy:
            self.entropy[name] = self.base(self.seed_for(f"urandom|{name}"))
        drawn = self.entropy[name].randbytes(n)
        self.note("urandom", [where, drawn.hex()])
        return drawn

    def install(self) -> None:
        chance = self

        class Seeded(chance.base):
            def __init__(self, x=None):
                self.name = None
                if x is None:
                    name, where = chance.caller()
                    n = chance.counts[name] = chance.counts.get(name, 0) + 1
                    self.name = f"{name}#{n}"
                    x = chance.seed_for(f"Random|{self.name}")
                    chance.note("made", [self.name, where])
                super().__init__(x)

            def random(self):
                value = super().random()
                chance.note("draw", [self.name, chance.caller()[1], value])
                return value

            def getrandbits(self, k):
                value = super().getrandbits(k)
                chance.note("draw", [self.name, chance.caller()[1], value])
                return value

        random.Random = Seeded
        # Every operating-system draw ends in one of these two: os.urandom
        # serves uuid4, random._urandom serves SystemRandom and so all of
        # `secrets`, which is also where numpy seeds an unseeded generator.
        os.urandom = random._urandom = self.urandom
        self.reseed()

    def reseed(self) -> None:
        """The two process-wide generators, which anything may draw from while
        it is imported: called again once every import is done."""
        import numpy
        random.seed(self.seed)
        numpy.random.seed(self.seed)


class StepLoop(asyncio.SelectorEventLoop):
    """Time passes only when nothing is ready to run, and worker-thread jobs
    run inline, so the order of every callback depends on the clock alone."""

    def __init__(self, clock: Clock) -> None:
        selector = selectors.DefaultSelector()
        real_select = selector.select

        def select(timeout=None):
            if timeout is None:
                raise RuntimeError("stepped run stalled: nothing left to wake it")
            events = real_select(0)
            if not events and timeout > 0:
                clock.advance(timeout)
            return events

        selector.select = select
        super().__init__(selector)

    def run_in_executor(self, executor, func, *args):
        done = self.create_future()
        try:
            done.set_result(func(*args))
        except Exception as exc:
            done.set_exception(exc)
        return done


class Threadless:
    """Stands where the render loop's and the temporal effects' threads and
    the fallback timer would be, and runs them from step()."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._timers: list = []
        self._effects: dict = {}

    def install(self) -> None:
        """Call before any virtual is activated."""
        from fx import virtuals
        from fx.effects import temporal

        stepped = self

        class Thread:
            def __init__(self, name=None, target=None, **_):
                self.target = target

            def start(self):
                owner = self.target.__self__
                if isinstance(owner, temporal.TemporalEffect):
                    stepped._effects[owner] = stepped.clock.ns

            def join(self, timeout=None):
                stepped._effects.pop(self.target.__self__, None)

        class Timer:
            def __init__(self, interval, function, args=(), kwargs=None):
                self.interval, self.function = interval, function
                self.args, self.kwargs = args, kwargs or {}

            def start(self):
                self.due_ns = stepped.clock.ns + round(self.interval * 1e9)
                stepped._timers.append(self)

            def cancel(self):
                if self in stepped._timers:
                    stepped._timers.remove(self)

        virtuals.threading = SimpleNamespace(Thread=Thread, Timer=Timer, Lock=threading.Lock)
        temporal.Thread = Thread

        def refuse(thread):
            raise RuntimeError(f"stepped mode starts no thread: {thread.name}")

        threading.Thread.start = refuse

    def step(self, virtuals: list) -> None:
        """One frame: the timers and temporal effects that are due, then every
        active virtual in the order given. A virtual that reads another's
        frame goes after it."""
        now = self.clock.ns
        for timer in [t for t in self._timers if t.due_ns <= now]:
            self._timers.remove(timer)
            timer.function(*timer.args, **timer.kwargs)
        for effect, due in list(self._effects.items()):
            while due <= now and effect.is_active:
                due += max(1_000_000, round(effect.step_once() * 1e9))
            self._effects[effect] = due
        for virtual in virtuals:
            if virtual.active:
                virtual.render_once()


class _Socket:
    def __init__(self, sent: list) -> None:
        self.send_to = sent.append

    def sendto(self, data, _address):
        self.send_to(bytes(data))

    def send(self, data):
        self.send_to(bytes(data))


class Wire:
    """One device's driver, bound to a socket that only remembers. `kind` is
    "ddp" (a WLED strip) or "hue" (an entertainment stream, whose payload is
    what the driver hands to DTLS to encrypt)."""

    #: the Hue payload carries the area's id; a stand-in of the same length
    AREA_ID = "00000000-0000-0000-0000-000000000000"

    def __init__(self, kind: str) -> None:
        from fx.devices.ddp import DDPDevice
        from fx.devices.hue import HueDevice

        self.packets: list[bytes] = []
        cls = {"ddp": DDPDevice, "hue": HueDevice}[kind]
        # __init__ and activate() resolve an address and open a socket
        driver = cls.__new__(cls)
        driver._active = False
        driver._sock = _Socket(self.packets)
        if kind == "ddp":
            driver._destination = "stepped"
            driver.destination_port = 4048
            driver.destination_id = 1
            driver.frame_count = 0
            driver.connection_warning = False
        else:
            driver._frozen = False
            driver._stream_ready = True
            driver._config = {"entertainment_id": self.AREA_ID}
        self.flush: Callable = driver.flush

    def take(self) -> list[bytes]:
        sent = self.packets[:]
        self.packets.clear()
        return sent
