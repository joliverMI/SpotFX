"""The room's brightness dimmer, applied to a settings write before it
leaves this process.

An engine on a socket applies the values of MoveSettings and TellValues as
they arrive. The engine in this process takes the authored values and
applies the dimmer itself as it writes. So a sender to another engine
applies it first, each value once: `final()` is that one place, and what it
returns is never passed through it again.
"""
from __future__ import annotations

import dataclasses

from spectra.engine_port import messages as m


def room_multiplier() -> float:
    from spectra.services import room_controls
    return float(room_controls.load_room_controls().brightness_multiplier)


def final(msg: m.Message, multiplier: float) -> m.Message:
    """`msg` as another engine is to apply it. Only MoveSettings and
    TellValues carry dimmed values; every other message is returned as it
    is, and so is one the dimmer leaves unchanged."""
    from spectra.services import room_controls
    if isinstance(msg, m.MoveSettings):
        scaled = room_controls.apply_brightness(msg.params, multiplier)
        return msg if scaled is msg.params else dataclasses.replace(msg, params=scaled)
    if isinstance(msg, m.TellValues):
        scaled = room_controls.apply_brightness(msg.values, multiplier)
        return msg if scaled is msg.values else dataclasses.replace(msg, values=scaled)
    return msg
