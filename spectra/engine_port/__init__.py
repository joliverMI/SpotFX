"""The engine port: the one interface the music program uses to reach any
lighting engine, as plain versioned messages (docs/agents/engine-port.md).

  messages     every request, reply and feed frame, and their JSON codec
  port         EnginePort, the typed protocol, and its request table
  in_process   InProcessEngine, the port over today's in-process calls

Nothing in Spectra is routed through the port yet.
"""
from spectra.engine_port import messages
from spectra.engine_port.in_process import InProcessEngine
from spectra.engine_port.port import FEEDS, REQUESTS, EnginePort, send, watch

__all__ = ["messages", "EnginePort", "InProcessEngine", "REQUESTS", "FEEDS",
           "send", "watch"]
