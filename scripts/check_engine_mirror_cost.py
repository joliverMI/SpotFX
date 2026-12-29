#!/usr/bin/env python3
"""What the mirror costs a write, measured.

The mirror's promise (spectra/engine_port/mirror.py) is that a music write
never waits for the other engine, and that the time the mirror adds to a
write stays under 0.2 ms for 99 writes of 100. This script measures that
with the other engine in three states:

  stopped     nothing listens on its port
  slow        it takes 50 ms over every line
  answering   it answers at once

In each state a whole song's writes (the stored log of its dark run, over
and over) go through a MirroringEngine whose own engine does nothing, so
the time measured is the mirror's alone. The other engine is the recording
stand-in the tests use, on a loopback port the system picks: this script
reaches no real engine and no light.

    python scripts/check_engine_mirror_cost.py [--writes 10000] [--song NAME]

Prints one line a state and exits 1 if any state misses the bar. It times a
real clock, so it is run when the mirror's write path changes, not on every
change.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO), str(REPO / "tests")]

from engine_stand_in import HOST, StandIn, song_writes  # noqa: E402

from spectra.engine_port import link  # noqa: E402
from spectra.engine_port import messages as m  # noqa: E402
from spectra.engine_port.mirror import COST_BAR_NS, MirroringEngine, Sender  # noqa: E402

STATES = ("stopped", "slow", "answering")
SLOW_LINE_S = 0.05


class NoEngine:
    """An engine that takes a write and does nothing, answering as the
    engine in this process does."""

    async def apply(self, msg):
        return (msg.params if isinstance(msg, m.MoveSettings)
                else msg.values if isinstance(msg, m.TellValues) else None)


def _at(ordered: list[int], part: float) -> float:
    return ordered[min(len(ordered) - 1, int(len(ordered) * part))] / 1000.0


async def measure(state: str, writes: list[m.Message]) -> dict:
    engine = await StandIn().serve()
    if state == "stopped":
        await engine.stop()
    elif state == "slow":
        engine.delay_s = SLOW_LINE_S
    sender = Sender(connect=link.tcp(HOST, engine.port))
    sender.costs = deque()
    mirror = MirroringEngine(NoEngine(), sender)
    calls: list[int] = []
    try:
        sender.start()
        await asyncio.sleep(0.3)
        for msg in writes:
            began = time.perf_counter_ns()
            await mirror.apply(msg)
            calls.append(time.perf_counter_ns() - began)
            # The sender runs between writes, as it does in the app.
            await asyncio.sleep(0)
        status = sender.status()
    finally:
        sender.close()
        await engine.close()
    cost, call = sorted(sender.costs), sorted(calls)
    return {"state": state, "writes": len(cost),
            "p50_us": _at(cost, 0.50), "p99_us": _at(cost, 0.99), "max_us": cost[-1] / 1000.0,
            "over_bar": sum(1 for ns in cost if ns >= COST_BAR_NS),
            "call_p99_us": _at(call, 0.99),
            "sent": status["sent"], "dropped_full": status["dropped_full"],
            "not_sent_down": status["not_sent_down"], "queue": status["queue"],
            "connects": status["connects"], "taken": len(engine.writes())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--writes", type=int, default=10_000)
    parser.add_argument("--song", default="fina_analysed")
    args = parser.parse_args()
    song = [msg for _at_ms, msg in song_writes(args.song)]
    writes = [song[n % len(song)] for n in range(args.writes)]
    bar_us = COST_BAR_NS / 1000.0
    print(f"{args.writes} writes of {args.song} in each state; the bar is "
          f"under {bar_us:.0f} us for 99 writes of 100")
    missed = []
    for state in STATES:
        row = asyncio.run(measure(state, writes))
        ok = row["p99_us"] < bar_us
        if not ok:
            missed.append(state)
        print(f"{row['state']:<10} writes {row['writes']:>6}  mirror cost us: "
              f"p50 {row['p50_us']:.1f}  p99 {row['p99_us']:.1f}  max {row['max_us']:.1f}  "
              f"at or over the bar {row['over_bar']}  "
              f"whole call p99 {row['call_p99_us']:.1f}  |  sent {row['sent']}  "
              f"dropped (queue full) {row['dropped_full']}  "
              f"not sent (engine down) {row['not_sent_down']}  queued {row['queue']}  "
              f"connects {row['connects']}  engine took {row['taken']}  "
              f"{'ok' if ok else 'MISSED'}")
    if missed:
        print(f"MISSED the bar with the engine {', '.join(missed)}")
        return 1
    print("the mirror's cost is under the bar in every state")
    return 0


if __name__ == "__main__":
    sys.exit(main())
