"""Which of the two lighting systems holds the lights.

TODAY  this process draws the lights itself and runs house lighting
       (spectra/services/house.py). Its stores keep every light's settings,
       also while the lights are released or being handed over, because
       they are what this process takes the lights back with.
NEW    another engine draws the lights (spectra/engine_port/remote.py) and
       a separate house program runs house lighting
       (spectra/services/house_program.py). The ownership record names
       `engine` for exactly as long as this lasts.

The pages ask this to say which system's lights they edit, and the
light-settings and house calls ask it to reach the system that holds them.
"""
from __future__ import annotations

import dataclasses
import functools
from types import ModuleType
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from spectra.engine_port import EnginePort

TODAY = "today"
NEW = "new"


def holder() -> str:
    """Read from the ownership record through engine_holds(), not through
    light_engine(), so asking opens no connection to the other engine."""
    from spectra import engine_port
    return NEW if engine_port.engine_holds() else TODAY


def new_holds() -> bool:
    return holder() == NEW


def reach() -> tuple[str, EnginePort]:
    """The system that holds the lights and the engine that reaches it, from
    one read of the ownership record. For a caller that needs both: asking
    holder() and then light_engine() reads the record twice, and a switch in
    between gives one system's name with the other's engine."""
    from spectra import engine_port
    engine = engine_port.light_engine()
    return (NEW if isinstance(engine, engine_port.RemoteEngine) else TODAY), engine


def by_system(operations: dict, new_console: Callable[[], ModuleType]) -> dict:
    """Sonic operations that go to the system that holds the lights: each
    keeps its own handler while that is today's, else it runs the function
    of the operation's name in the module `new_console()` gives. The module
    is asked for on the call, not here, because it imports the console the
    operations come from."""
    def routed(name: str, today: Callable) -> Callable:
        # `run` is sync and returns a coroutine for an async handler, so
        # inspect.iscoroutinefunction(op.handler) is False for every routed
        # operation: a caller awaits what a handler returns when it is
        # awaitable, as settings_agent._dispatch does, never by asking the
        # handler's kind.
        @functools.wraps(today)
        def run(*args: Any, **kwargs: Any) -> Any:
            if new_holds():
                return getattr(new_console(), name)(*args, **kwargs)
            return today(*args, **kwargs)
        return run

    return {name: dataclasses.replace(op, handler=routed(name, op.handler))
            for name, op in operations.items()}
