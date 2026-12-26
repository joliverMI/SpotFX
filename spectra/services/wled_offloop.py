"""EVERY WLED HTTP CALL OFF THE EVENT LOOP (HOUS-372-15, 2026-12-26).

`fx.utils.WLED`'s read and write methods are `async def` wrappers that
NEVER AWAIT: each one calls `requests` directly, so awaiting one parks the
whole SPECTRA event loop for that request's own timeout. The warning has
been written down twice already — `fx/devices/wled.py::read_info`'s
docstring ("every caller runs it in an executor, because
`WLED._wled_request` is an `async def` that calls `requests` directly and
would park the render loop for the whole timeout") and
`live_host.LiveLights.read_emission`'s "OFF THE EVENT LOOP, on purpose" —
and `spectra/services/house_fixtures.py` already carries its own private
copy of the executor hop. Three on-loop callers were left behind anyway
(the ownership reconciler, the night's honest exit, the night's power
seam), which is what this module exists to stop happening a fourth time.

WHAT A SILENT LIGHT COSTS, measured (HOUS-372-15's own figures, reproduced
offline in `tests/test_wled_reads_off_loop.py` against real sockets that
accept the connection and never answer): a fixture that is unpowered or off
the network costs about 0.5 s to connect and up to 0.5 s more to give up on
the answer, and the callers ask their fixtures ONE AFTER ANOTHER — five
silent lights held the loop for 2.51 s in the offline rig. For those
seconds this process answers no HTTP request, broadcasts no WebSocket
frame, runs no trigger tick and advances no timer, with every render thread
still drawing. A kitchen sconce going unpowered at bedtime is exactly that
silent light.

THE SHAPE, and why it is a worker THREAD rather than an async client: the
transport that actually reaches his fixtures is the vendored
`WLED._wled_request`, and a second, parallel HTTP client would be a second
definition of how this fork talks to a WLED — free to drift from the one
the driver itself uses. So the UNMODIFIED production call is driven on a
pool thread, exactly as `live_host._read_wled_blocking` already does it:
one (or a few) blocking `requests` calls on a throwaway loop, with the GIL
released for the whole socket wait.

`timeout_s` BOUNDS THE WAIT, NOT THE THREAD. `asyncio.wait_for` stops this
coroutine waiting; the pool thread keeps running until the transport's own
timeout fires. That is the same trade `read_emission` makes and it is safe
here for the same reason: every caller is on a 30 s (or once-a-night)
cadence, so a thread that outlives its budget is gone long before the next
one starts. It is a GUARD against a hung call, never the budget that
decides whether a fixture answered — that one belongs to the transport
(`WLED._wled_request(timeout=)`, 0.5 s by default).
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable

#: The outer wait ONE WLED call gets. The transport's own default budget is
#: 0.5 s and `requests` applies it to the connect and to the read
#: SEPARATELY, so a single call to a fixture that accepts the connection
#: and then goes silent can legitimately take ~1 s. 2 s is a guard above
#: that, not a second timeout competing with it.
BUDGET_S = 2.0


async def run(fn: Callable[..., Any], *args: Any,
              timeout_s: float = BUDGET_S) -> Any:
    """Run one BLOCKING callable on a worker thread. `fn` may itself drive
    several WLED calls (the reconciler's whole pass is one of these), which
    costs the loop exactly one hop however many fixtures it asks."""
    loop = asyncio.get_running_loop()
    return await asyncio.wait_for(
        loop.run_in_executor(None, fn, *args), timeout_s)


async def call(make_coro: Callable[[], Any], *,
               timeout_s: float = BUDGET_S) -> Any:
    """Run ONE of `fx.utils.WLED`'s blocking `async def` methods off the
    loop. `make_coro` is the method itself (or a lambda carrying its
    arguments) — never a coroutine, which would already have been created
    on this loop's thread:

        await wled_offloop.call(helper.get_power_state)
        await wled_offloop.call(lambda: helper.set_power_state(True))

    Raises whatever the call raises, and `TimeoutError` when the outer
    guard fires — every caller in this codebase already treats any
    exception from a fixture read as "could not be asked", which is the
    honest answer in both cases."""
    return await run(lambda: asyncio.run(make_coro()), timeout_s=timeout_s)
