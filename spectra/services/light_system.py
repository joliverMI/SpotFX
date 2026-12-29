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

TODAY = "today"
NEW = "new"


def holder() -> str:
    """Read from the ownership record through engine_holds(), not through
    light_engine(), so asking opens no connection to the other engine."""
    from spectra import engine_port
    return NEW if engine_port.engine_holds() else TODAY


def new_holds() -> bool:
    return holder() == NEW
