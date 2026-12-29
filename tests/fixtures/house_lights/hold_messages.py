"""The messages of the one hold a preview, a camera run or a night run takes (engine/cover.py).

    open-hold  {holder: preview|camera|night, lights: [name], seconds?, lease_s?} -> hold-result
    renew-hold {hold}                                                              -> hold-result
    draw-hold  {hold, pictures: {light: [[r, g, b] for each of its pixels]}}       -> hold-result
    end-hold   {hold?}                                                             -> hold-result
    get-hold   {}                                                                  -> hold-result

A light is named as the light settings name it: a strip, one bulb of a Hue area, or a device's own id.
`end-hold` with no `hold` ends whatever is held, which is how a person's press ends one. A named light
that a draw leaves out is black. `open-hold` replaces the hold that stands, except that a `preview` is
refused while a `camera` or `night` one does, in the words every other write is refused with.
"""
import dataclasses
from typing import Any, Optional

from spectra.engine_port import messages as m

from engine.kinds import register as _kind

HOLDERS = ("preview", "camera", "night")
#: docs/dj-habits.md, rule 1.39.
DEFAULT_S = 180.0
MAX_S = 900.0
MAX_LEASE_S = 15.0
MIN_LEASE_S = 0.5
#: In the detail of every write and preview refused for a hold. A writer expects it and sends its write
#: again afterwards; a preview's page shows the detail as it is.
HELD_SAYS = "holds the lights"


@_kind("open-hold")
@dataclasses.dataclass(frozen=True)
class OpenHold(m.Message):
    holder: str
    lights: tuple[str, ...]
    seconds: float = DEFAULT_S
    lease_s: float = MAX_LEASE_S

    def _check(self):
        if self.holder not in HOLDERS:
            raise m.MessageError(f"OpenHold.holder: {self.holder!r} is not one of {', '.join(HOLDERS)}")
        if not self.lights:
            raise m.MessageError("OpenHold.lights: a hold names at least one light")
        if not 0.0 < self.seconds <= MAX_S:
            raise m.MessageError(f"OpenHold.seconds: a hold lasts up to {MAX_S:g} s")
        if not MIN_LEASE_S <= self.lease_s <= MAX_LEASE_S:
            raise m.MessageError(f"OpenHold.lease_s: {MIN_LEASE_S:g} to {MAX_LEASE_S:g} s")


@_kind("renew-hold")
@dataclasses.dataclass(frozen=True)
class RenewHold(m.Message):
    hold: str


@_kind("draw-hold")
@dataclasses.dataclass(frozen=True)
class DrawHold(m.Message):
    hold: str
    pictures: dict[str, Any]

    def _check(self):
        for name, picture in self.pictures.items():
            if not (isinstance(picture, (list, tuple)) and all(
                    isinstance(pixel, (list, tuple)) and len(pixel) == 3
                    and all(type(c) in (int, float) and 0 <= c <= 255 for c in pixel) for pixel in picture)):
                raise m.MessageError(f"DrawHold.pictures[{name}]: one [r, g, b] of 0 to 255 for each pixel")


@_kind("end-hold")
@dataclasses.dataclass(frozen=True)
class EndHold(m.Message):
    hold: Optional[str] = None


@_kind("get-hold")
@dataclasses.dataclass(frozen=True)
class GetHold(m.Message):
    pass


@_kind("hold-result")
@dataclasses.dataclass(frozen=True)
class HoldResult(m.Message):
    """`result` of a hold that stands: {"hold", "holder", "lights", "ends_in_s", "lapses_in_s",
    "warnings", and after a draw "sent_steady_s"}. `ended` is in the result of an end, and
    "held": false in that of a status with no hold."""
    ok: bool
    refusal: Optional[m.Refusal] = None
    result: Optional[dict[str, Any]] = None
