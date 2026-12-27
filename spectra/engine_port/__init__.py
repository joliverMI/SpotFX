"""The engine port: the one interface the music program uses to reach any
lighting engine, as plain versioned messages (docs/agents/engine-port.md).

  messages     every request, reply and feed frame, and their JSON codec
  port         EnginePort, the typed protocol, and its request table
  in_process   InProcessEngine, the port over today's in-process calls

light_engine() is this process's engine, which callers reach the lights
through. Reads are routed through it; writes are not yet.
"""
from __future__ import annotations

from typing import Optional

from spectra.engine_port import messages
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.port import (FEEDS, REQUESTS, EnginePort, EngineReads, send,
                                      watch)

__all__ = ["messages", "EnginePort", "EngineReads", "InProcessEngine", "REQUESTS",
           "FEEDS", "light_engine", "send", "watch"]

_engine: Optional[InProcessEngine] = None


def light_engine() -> EnginePort:
    """The engine this process reaches its lights through. One per process,
    because an engine holds its planned writes."""
    global _engine
    if _engine is None:
        _engine = InProcessEngine()
    return _engine
