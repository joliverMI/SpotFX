"""The way back from the other engine: what today's lights carry after a
stand-down and a come-back.

Intent (the ask this part serves: "flip back and forth between old and new
systems"; from the review of this part): a light that house lighting had
dimmed or dark at a stand-down is neither once the lights are back under
another house mode, a Pulse setting ended in between is gone, and letting
them go sends a light nothing while the other engine holds.

The real stand-down and come-back calls on tests/test_stand_down.py's rig: a
real FxHost and the real WLED, DDP and Hue drivers on fake lights, every
strip running one colour, #8040c0. No engine listens at the other end: what
this process tells it is not what is looked at here.
"""
from __future__ import annotations

from fx import device_output, pulse_modulation
from fx import light_ownership as lo
from spectra.services import handover as handover_svc
from spectra.services import show_mods, show_output
from spectra.services.live_host import live
from tests.test_engine_owner import river  # noqa: F401
from tests.test_stand_down import (AREA, STRIPS, _come_back, _more_frames, _room,
                                   _stand_down, _until, lights)  # noqa: F401

PIXELS = 8
#: A strip's picture of the rig's colour: as it is, at a quarter, at half.
FULL = bytes([0x80, 0x40, 0xc0]) * PIXELS
QUARTER = bytes([0x20, 0x10, 0x30]) * PIXELS
HALF = bytes([0x40, 0x20, 0x60]) * PIXELS
DARK = bytes(3 * PIXELS)


async def _showing(rig) -> dict[str, bytes]:
    """The picture each strip is sent once no group is fading in."""
    await _until(lambda: live.host is not None and all(
        group._transition_effect is None for group in live.host.virtuals.values()))
    await _more_frames(rig)
    return {strip: next(sent[2] for sent in reversed(rig.sent)
                        if sent[:2] == ("ddp", address))
            for strip, address in STRIPS.items()}


def test_a_light_dimmed_or_dark_at_a_stand_down_is_neither_after_the_come_back(
        lights, river, monkeypatch):
    real_deactivate = handover_svc.SpectraSide.deactivate
    real_yield = lo.yield_to_engine
    at_record: list[int] = []

    def noted_yield(switch):
        record = real_yield(switch)
        at_record.append(len(lights.sent))
        return record

    async def house_lets_go_first(self, **kwargs):
        # Only the stand-down's own stop passes an argument. What happens
        # under `engine` while the render threads still run: house lighting
        # lets its base go, End show ends the Pulse setting, and the
        # supervisor makes a pass.
        if kwargs:
            show_output.set_base({}, {})
            show_mods.release_all(0)
            show_output.tick()
            await _more_frames(lights)
        await real_deactivate(self, **kwargs)

    monkeypatch.setattr(lo, "yield_to_engine", noted_yield)
    monkeypatch.setattr(handover_svc.SpectraSide, "deactivate", house_lets_go_first)
    seen: dict = {}

    async def body():
        show_output.tick()
        seen["plain"] = await _showing(lights)
        show_output.set_base({"porch-rail": 0.25}, {"tv-backlight": "dark"})
        show_mods.add_pulse_mod(["crystal"], floor=0.5)
        seen["before"] = await _showing(lights)
        seen["pulse before"] = sorted(pulse_modulation.snapshot())

        seen["stood down"] = (await _stand_down(1))[0]
        seen["while held"] = lights.sent[at_record[0]:]
        # The supervisor's pass with the stack down.
        show_output.tick()

        back = len(lights.sent)
        seen["came back"] = (await _come_back(1))["result"]
        # Another house mode's base, and the supervisor's pass with the
        # stack up again.
        show_output.set_base({"crystal": 0.5}, {})
        show_output.tick()
        seen["after"] = await _showing(lights)
        seen["sent after"] = len(lights.sent) - back
        seen["layer after"] = {light: (held["state"], held["level"])
                               for light, held in device_output.snapshot().items()}
        seen["pulse after"] = sorted(pulse_modulation.snapshot())

    _room(lights, body)
    assert seen["plain"] == {"crystal": FULL, "porch-rail": FULL, "tv-backlight": FULL}
    assert seen["before"] == {"crystal": FULL, "porch-rail": QUARTER, "tv-backlight": DARK}
    assert seen["pulse before"] == ["crystal"]
    assert (seen["stood down"], seen["came back"]) == (200, "committed")
    assert seen["while held"] == [("hue", AREA, {"action": "stop"})]
    assert seen["sent after"] > 0
    assert seen["after"] == {"crystal": HALF, "porch-rail": FULL, "tv-backlight": FULL}
    assert seen["layer after"] == {"crystal": ("show", 0.5)}
    assert seen["pulse after"] == []
