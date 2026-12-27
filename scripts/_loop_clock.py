"""The clock a check times a paced loop with: the time the loop was GIVEN,
never the time that went by. On elapsed time a busy computer looks like a slow
loop, because it gives the process too little time to tick in.

It adds up only what the loop itself can answer for:
  * the periods it slept, at the length it asked for (`sleep`);
  * the processor time this process used;
  * a BLOCKING `time.sleep` on the loop's own thread, at the length asked.

An AWAITED wait has no entry of its own. It is seen because the caller keeps
the event loop turning until the clock runs out, as below, and that uses
processor time for as long as the wait lasts.

NOT SEEN: a blocking wait on anything else, such as a lock, a disk or the
network. It uses no processor time, and from in here it looks the same as the
computer running something else. check_room_effect_wave.py has a limit of its
own for that, on elapsed time.

Usage:
    with LoopClock() as clock:          # starts at 0; patches time.sleep
        ...                             # clock=clock, sleep=clock.sleep
        while clock() < 2.0:
            await asyncio.sleep(0)
"""
from __future__ import annotations

import asyncio
import threading
import time


class LoopClock:
    def __enter__(self) -> "LoopClock":
        self._waited = 0.0
        self._real_sleep = time.sleep
        self._thread = threading.get_ident()
        time.sleep = self._blocking_sleep    # type: ignore[assignment]
        self._began = time.process_time()
        return self

    def __exit__(self, *exc) -> None:
        time.sleep = self._real_sleep        # type: ignore[assignment]

    def __call__(self) -> float:
        return self._waited + time.process_time() - self._began

    async def sleep(self, seconds: float) -> None:
        self._waited += seconds
        await asyncio.sleep(0)

    def _blocking_sleep(self, seconds: float) -> None:
        # Every lamp paints on a thread of its own that sleeps between frames.
        # Those sleeps hold nothing up and must stay real.
        if threading.get_ident() == self._thread:
            self._waited += seconds
        else:
            self._real_sleep(seconds)
