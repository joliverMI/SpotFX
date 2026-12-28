"""The engine port: the one interface the music program uses to reach any
lighting engine, as plain versioned messages (docs/agents/engine-port.md).

  messages     every request, reply and feed frame, and their JSON codec
  port         EnginePort, the typed protocol, and its request table
  in_process   InProcessEngine, the port over today's in-process calls

light_engine() is this process's engine, which callers reach the lights
through.
"""
from __future__ import annotations

from typing import Optional

from spectra.engine_port import messages
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.port import (FEEDS, REQUESTS, EnginePort, EngineReads, send,
                                      watch)

__all__ = ["messages", "EnginePort", "EngineReads", "InProcessEngine", "REQUESTS",
           "FEEDS", "apply_writes", "light_engine", "reset_light_engine", "send", "watch"]

_engine: Optional[InProcessEngine] = None


def light_engine() -> EnginePort:
    """The engine this process reaches its lights through. One per process,
    because an engine holds its planned writes."""
    global _engine
    if _engine is None:
        _engine = InProcessEngine()
    return _engine


def reset_light_engine() -> None:
    """Tests: forget this process's engine, so the next caller builds its own
    and no planned write, mark or song outlives the test that made it."""
    global _engine
    _engine = None


async def apply_writes(writes: list[dict], *, transition_ms: int = 0, cut: bool = False,
                       program: Optional[dict] = None,
                       background_fade_s: Optional[float] = None) -> None:
    """fx_seam.apply_writes' call, landing through light_engine(), for the
    callers that hold its write dicts. Raises what that call raises."""
    await light_engine().apply(messages.SetEffects(
        messages.group_writes(writes), transition_ms=int(transition_ms), cut=cut,
        program=messages.plain_copy(program), background_fade_s=background_fade_s))
