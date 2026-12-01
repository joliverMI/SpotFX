"""HOUSE SEASONS' data model — a dated OVERLAY on his house-mode library
(the Admiral, 2026-12-01: "Same with the seasons mode, i do want that, but
let's build it in parallel and dive deep on how to do it", and on his
resting colours: "My old 'calm' color sets and scenes should apply when no
holiday is on").
Design: /home/javi/fleet-spotfx/data/seasons-mode-design/report.md §4.

A SEASON says what a house mode LOOKS LIKE while it is on. It never says
which mode is set — Home Assistant's clock still decides that. The two axes
are orthogonal, which is why there is no "Holiday Evening" mode:

    Home Assistant's clock  →  WHICH MODE          (Daytime → Standard)
    the season              →  WHAT THAT MODE SHOWS (its pools, hooks, flow)

AND IT NEVER WRITES HIS MODES. spectra/services/seasons.py lays the overlay
over a COPY at `house.current_mode()`; `house_modes.json` is read and never
touched, so turning a season off restores his authored look exactly, because
nothing ever changed it. That is the whole reason this is an overlay rather
than the pool swap the holiday-effects plan first proposed: a swap
(`set_house_mode_pool`) replaces his pool wholesale and leaves no undo path
— which is exactly what happened by hand on 2026-11-30, when Standard's
`Calm`, Evening's `Calm - Evening` and Dim's `Night Light` references were
replaced with holiday sets and survived only in one backup file.

Two stores, house lighting's own split:

  seasons.json       HIS LIBRARY. Only an explicit edit writes it.
  house_state.json   RUNTIME — which season is on, who set it, since when.
                     Shares the house's own runtime file, so persistence
                     across a restart comes free and there is no third file.

WHAT A SEASON MAY NEVER TOUCH, refused by name on write (`forbidden_keys`):
`music` / `music_hue` (a season must never be able to disarm the music
show), `ha_aliases` (the Home Assistant seam's identity — moving one is the
whole problem with a dedicated Holiday mode), `id` / `name` (what the UI,
the status and every other caller key off), and `transitions` (his tuned
glides; the boundary uses them rather than replacing them).

Every model is `extra="ignore"` with every field defaulted, so a file a
later phase writes still loads here.
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from spectra.models.house_mode import (ColorPick, ColourChange, FixtureHook, HueLook,
                                       ScenePick)

SCHEMA_VERSION = 1

#: How one end of a window is worked out for a given calendar year.
#:   fixed        a month and a day — "1 Oct", "6 Jan"
#:   nth_weekday  the n-th weekday of a month — Thanksgiving is the 4th
#:                Thursday of November; n < 0 counts back from the end
#:   easter       the Gregorian computus, which no month/day can express
AnchorKind = Literal["fixed", "nth_weekday", "easter"]

#: How a season's pools meet his own. REPLACE (the default, and his own
#: answer on 2026-12-01 — his Calm sets apply when no holiday is on, the
#: season's while one is) swaps them for the length of the season; ADD
#: appends the season's picks to his, changing the odds rather than the
#: look.
PoolMix = Literal["replace", "add"]

#: Monday = 0 … Sunday = 6, matching `datetime.date.weekday()`.
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                 "Saturday", "Sunday")

#: Fields of a HouseMode a season may never set. Each is refused BY NAME by
#: `spectra/api/house.py`'s validate_season rather than silently dropped.
FORBIDDEN_KEYS = {
    "music": "a season must never change what music does",
    "music_hue": "a season must never change what music does to the Hue bulbs",
    "ha_aliases": "Home Assistant's words belong to the mode, not the season",
    "id": "a season never changes which mode is set",
    "name": "a season never renames a mode",
    "transitions": "the mode's own glides are his; the season's boundary uses them",
}

_NAME_OK = re.compile(r"\S")


def _id() -> str:
    return uuid.uuid4().hex[:12]


def now_ms() -> int:
    return int(time.time() * 1000)


class DateAnchor(BaseModel):
    """One end of a season's window, resolved per calendar year.

    `offset_days` shifts the resolved date, which is what makes "the day
    AFTER Thanksgiving" expressible (`nth_weekday` Nov/Thu/4, `+1`) and
    "the week before Easter" (`easter`, `-7`)."""
    model_config = ConfigDict(extra="ignore")
    kind: AnchorKind = "fixed"
    month: Optional[int] = Field(default=None, ge=1, le=12)
    day: Optional[int] = Field(default=None, ge=1, le=31)
    #: Monday = 0 … Sunday = 6
    weekday: Optional[int] = Field(default=None, ge=0, le=6)
    #: 1..5 from the start of the month, -1..-5 from its end
    n: Optional[int] = Field(default=None, ge=-5, le=5)
    offset_days: int = Field(default=0, ge=-60, le=60)

    @model_validator(mode="after")
    def _needs_its_parts(self):
        if self.kind == "fixed":
            if self.month is None or self.day is None:
                raise ValueError("a fixed date needs a month and a day")
        elif self.kind == "nth_weekday":
            if self.month is None or self.weekday is None or not self.n:
                raise ValueError("an nth-weekday date needs a month, a weekday "
                                 "and a non-zero n")
        return self

    def words(self) -> str:
        """The anchor as a person would say it — the one place this is
        spelled, so the page, Sonic and the status cannot disagree."""
        if self.kind == "easter":
            base = "Easter"
        elif self.kind == "nth_weekday":
            from calendar import month_name
            which = (f"{abs(self.n)}{'st' if abs(self.n) == 1 else 'nd' if abs(self.n) == 2 else 'rd' if abs(self.n) == 3 else 'th'}")
            where = "from the end of" if (self.n or 0) < 0 else "of"
            base = (f"the {which} {WEEKDAY_NAMES[self.weekday]} {where} "
                    f"{month_name[self.month]}")
        else:
            from calendar import month_abbr
            base = f"{self.day} {month_abbr[self.month]}"
        if self.offset_days:
            n = abs(self.offset_days)
            day = "day" if n == 1 else "days"
            base += f" {'+' if self.offset_days > 0 else '-'} {n} {day}"
        return base


class SeasonWindow(BaseModel):
    """A date range in HOUSE time. An `end` that falls before `start` in the
    same year WRAPS New Year (Christmas: the day after Thanksgiving to 6
    Jan); spectra/services/season_clock.py resolves that without any special
    case for December."""
    model_config = ConfigDict(extra="ignore")
    start: DateAnchor = Field(default_factory=DateAnchor)
    end: DateAnchor = Field(default_factory=DateAnchor)


class FlowOverlay(BaseModel):
    """The six `HouseFlow` numbers a season may move, each optional — an
    absent field means HIS value stands. Bounds mirror HouseFlow's own, so
    an overlay can never produce a flow the mode editor could not save."""
    model_config = ConfigDict(extra="ignore")
    scene_every_min: Optional[float] = Field(default=None, ge=0.0, le=1440.0)
    journey_deg_per_min: Optional[float] = Field(default=None, ge=0.0, le=360.0)
    intensity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    colour_change: Optional[ColourChange] = None
    reroll_every_min: Optional[float] = Field(default=None, ge=0.0, le=1440.0)
    reroll_fade_s: Optional[float] = Field(default=None, ge=0.0, le=600.0)

    def patch(self) -> dict:
        """Only the fields this overlay actually sets."""
        return {k: v for k, v in self.model_dump().items() if v is not None}

    @property
    def moves_colour(self) -> bool:
        """Does this overlay introduce colour or scene MOVEMENT? Read by
        validate_season, which refuses exactly that on a mode he
        deliberately made static (Night light) — see
        spectra/services/seasons.py's QUIET MODES section.

        `colour_change: "reroll"` counts ON ITS OWN, with no interval set:
        `reroll_every_min` defaults to 3.0 on HouseFlow, and his stored
        modes carry no such key at all, so an overlay that only flips the
        switch would start a static mode re-rolling every three minutes."""
        return ((self.scene_every_min or 0) > 0
                or (self.journey_deg_per_min or 0) > 0
                or (self.reroll_every_min or 0) > 0
                or self.colour_change == "reroll")


class ModeOverlay(BaseModel):
    """What the season lays over ONE house mode.

    scenes / color_sets  None = his pool stands. A list REPLACES his
                         (`mix: "replace"`, the default) or is appended to
                         it (`mix: "add"`). An EMPTY list means something
                         different under each: under "replace" it is the
                         season showing nothing here; under "add" it adds
                         nothing to his pool, so it is the same no-op as
                         leaving the field unset (`is_empty`'s own
                         `_pool_is_set`).
    fixtures             merged into his BY TARGET — the season's hook wins
                         for the targets it names and his others are left
                         alone. This is what lets a season give Evening and
                         Dim a `holiday-strip` hook they do not have today
                         without re-stating the six hand-tuned hooks they
                         do.
    hue                  merged into his BY AREA, the same rule.
    flow                 field by field (FlowOverlay above)."""
    model_config = ConfigDict(extra="ignore")
    scenes: Optional[list[ScenePick]] = None
    color_sets: Optional[list[ColorPick]] = None
    mix: PoolMix = "replace"
    fixtures: list[FixtureHook] = Field(default_factory=list)
    hue: list[HueLook] = Field(default_factory=list)
    flow: Optional[FlowOverlay] = None
    notes: str = ""

    def _pool_is_set(self, pool: Optional[list]) -> bool:
        """`scenes`/`color_sets` are three-state (None = his pool stands,
        [] = the season shows nothing here, a list = replace/add) under
        `mix: "replace"`; under `mix: "add"` an empty list adds nothing to
        his own pool (`seasons._pool`'s `mine + theirs`), so it is a no-op
        and reads as unset rather than as a suppression."""
        if pool is None:
            return False
        return bool(pool) or self.mix == "replace"

    @property
    def is_empty(self) -> bool:
        """An overlay that would change nothing at all. `stamp()` treats a
        mode carrying one as untouched, so no glide is spent on it.

        `fixtures`/`hue` have no None state, so an empty list there
        genuinely is unset."""
        return not (self._pool_is_set(self.scenes) or self._pool_is_set(self.color_sets)
                    or self.fixtures or self.hue
                    or (self.flow and self.flow.patch()))

    @model_validator(mode="after")
    def _one_area_once(self):
        areas = [lk.area for lk in self.hue]
        if len(areas) != len(set(areas)):
            raise ValueError("a Hue area appears twice in one overlay")
        keys = [(h.target.kind, h.target.id) for h in self.fixtures]
        if len(keys) != len(set(keys)):
            raise ValueError("a fixture target appears twice in one overlay")
        return self


class Season(BaseModel):
    """One named season.

    auto      is this season a candidate for the DATE CLOCK at all. A
              season with `auto: false` and no windows (Hanukkah, whose
              dates are lunisolar and not computable; Winter, which Home
              Assistant turns on from the weather — the Admiral,
              2026-12-01: "use home assistant") is reached only by a
              person, by Sonic, or by Home Assistant's own POST.
    windows   when the clock would select it. Several are allowed; any one
              containing today selects the season.
    priority  overrides the ordinary tie-break, which is that the NARROWER
              window wins — that one gives New Year's Eve its three days
              inside Christmas with nothing authored (season_clock.pick).
              Every seeded season leaves it at 0; a non-zero value is the
              only way to make a WIDE season beat a narrow one.
    modes     mode NAME -> ModeOverlay. Name, not id: names are what Sonic
              and Home Assistant speak, `put_mode` already enforces that one
              name means one mode, and a mode deleted and rebuilt keeps its
              name while its id changes. validate_season warns about a name
              no mode has."""
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=_id)
    name: str
    notes: str = ""
    auto: bool = False
    windows: list[SeasonWindow] = Field(default_factory=list)
    priority: int = Field(default=0, ge=-100, le=100)
    modes: dict[str, ModeOverlay] = Field(default_factory=dict)
    created_ms: int = Field(default_factory=now_ms)
    updated_ms: int = Field(default_factory=now_ms)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = (v or "").strip()
        if not _NAME_OK.search(v):
            raise ValueError("a season needs a name")
        return v

    @field_validator("modes")
    @classmethod
    def _mode_names(cls, v: dict) -> dict:
        out: dict = {}
        for key, overlay in (v or {}).items():
            key = str(key or "").strip()
            if not key:
                raise ValueError("a season's mode overlay needs a mode name")
            if any(k.lower() == key.lower() for k in out):
                raise ValueError(f"mode {key!r} appears twice in this season")
            out[key] = overlay
        return out

    def overlay_for(self, mode_name: str) -> Optional[ModeOverlay]:
        """The overlay for a mode BY NAME, ignoring case. None when the
        season does not touch it — which is the common case and the reason
        Night light and Away are untouched by the seeded seasons."""
        low = (mode_name or "").strip().lower()
        if not low:
            return None
        for key, overlay in self.modes.items():
            if key.strip().lower() == low:
                return overlay
        return None

    @property
    def is_automatic(self) -> bool:
        return bool(self.auto and self.windows)


class SeasonLibrary(BaseModel):
    """HIS seasons.

    auto_enabled  THE DATE CLOCK's master switch (the Admiral, 2026-12-01,
                  on whether the dates run themselves: "On by default.
                  Toggleable in settings."). On, every tick resolves the
                  windows and selects a season; off, only a person's (or
                  Home Assistant's) pick ever changes it. It ships ON and
                  is inert until the seed writes some seasons, because an
                  empty library has nothing to select."""
    model_config = ConfigDict(extra="ignore")
    schema_version: int = SCHEMA_VERSION
    seasons: list[Season] = Field(default_factory=list)
    auto_enabled: bool = True
