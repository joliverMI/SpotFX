"""Previews on the other engine's hold (docs/agents/engine-port.md, "Previews
on the hold").

While the ownership record names `engine`, the other engine takes a base
write only in a show's turn, and no show has a turn when no song plays. A
preview there does not write over the show: it opens the engine's one hold
on the lights it lights, draws their pictures, renews the hold while it
runs, and ends it. The show underneath is never changed, so nothing has to
be put back, and the engine ends a hold this process stops renewing within
its lease.

One preview hold at a time in this process. Opening one ends the one
before it (the engine replaces it), and the older session is told so. A
camera run's or a night run's hold is never replaced: opening a preview
then is refused with a sentence that says who holds the lights. A preview
ends when the house program says the house moved under it, or stops
answering, and none opens while it is silent, since the house's writes
wait for the hold to end.

Today's engine has no hold; callers ask `on_hold()` and keep today's path
when it answers False.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import time
from typing import Any, Callable, Optional

from spectra.engine_port import light_engine
from spectra.engine_port import messages as m
from spectra.engine_port.remote import RemoteEngine
from spectra.services import house_program

logger = logging.getLogger(__name__)

#: A preview holds the lights 180 s at most, the hold's own default.
PREVIEW_MAX_S = m.HOLD_DEFAULT_S
#: The engine ends a hold not renewed within this long.
LEASE_S = m.HOLD_MAX_LEASE_S
#: Five renewals a lease, so a renewal the engine is slow to answer does
#: not let the hold lapse.
RENEW_EVERY_S = 3.0
#: The refusal while the house program is not answering: a hold would not
#: hear the house move under it.
HOUSE_SILENT_SAYS = ("The house program is not answering, so the preview cannot start "
                     "until it answers again.")


#: Status names already logged as placed nowhere in the light settings.
_unplaced_logged: set[str] = set()


class HoldRefused(RuntimeError):
    """The engine would not give a preview the lights. The text is a
    sentence for the page that says why, naming who holds them."""


def on_hold() -> bool:
    """Whether a preview in this process draws on the other engine's hold."""
    return isinstance(light_engine(), RemoteEngine)


def _sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return text
    text = text[0].upper() + text[1:]
    return text if text.endswith(".") else text + "."


def who_holds(described: dict) -> str:
    """The page's sentence for a hold that stands, from get-hold's result."""
    holder = described.get("holder")
    name = m.HOLDER_NAMES.get(holder, f"another program ({holder})")
    ends_in = float(described.get("ends_in_s") or 0.0)
    return _sentence(f"{name} {m.HELD_SAYS}; its hold ends in at most "
                     f"{math.ceil(max(0.0, ends_in)):.0f} s")


def why_ended(detail: str) -> str:
    """The engine's reason a hold ended, from its `lapsed` refusal."""
    return detail[len(m.ENDED_SAYS):] if detail.startswith(m.ENDED_SAYS) else detail


def refused(refusal: Optional[m.Refusal], doing: str) -> str:
    """The page's sentence for a hold message the engine refused."""
    if refusal is None:
        return _sentence(f"the engine refused to {doing}")
    if refusal.code == "not-ready":
        return _sentence(f"the engine did not answer, so it could not {doing}: "
                         f"{refusal.detail}")
    return _sentence(refusal.detail)


async def house_levels(engine: RemoteEngine, lights: dict[str, int]) -> dict[str, Any]:
    """Rule 1.74, a preview keeps the house levels: of `lights`, {light:
    pixel count}, each the house leaves lit, with the level the house gives
    it. A light the house has lent, or has off (dark, or at level 0), is
    left out; a light the engine's status says nothing of is at full level.
    A place of a light the house holds on its own, such as one bulb of a Hue
    area, keeps its own level on its own pixels: that light's level is then
    a list, one a pixel. The engine draws a held picture as it is given it,
    so a preview scales its pictures by these. The levels are read once for
    the whole hold, so a light still gliding takes the lower of the level it
    is at and the level it glides to (`level_target`): a preview may be
    dimmer than the room, never brighter than where the house is taking it.
    A glide the house starts later cannot reach the lights while the hold
    stands, so the house program's word that the house moved ends the hold
    instead (PreviewHold._house_moved), measured from the word taken before
    these levels are read (house_now).

    The levels are asked of the engine for each preview, never read from
    RemoteEngine's copy of its status: before the first copy there is none,
    and every light would read as fully on. An engine that does not answer
    raises HoldRefused, and the preview opens no hold. So does one that says
    it is starting, or whose status names no show's look on the lights
    (`base.on_the_lights`): from its start until a show's first write it
    names no light's level, and a light it names no level for would read as
    fully on."""
    try:
        status = await engine.get_status(m.GetStatus())
    except (OSError, m.MessageError) as exc:
        # LinkDown is an OSError.
        raise HoldRefused(_sentence(
            f"the engine has not said which lights the house leaves on, so the "
            f"preview cannot start: {exc}")) from None
    if status.starting or not (status.base or {}).get("on_the_lights"):
        # With the house program down this can last until it is back, so
        # the sentence names it.
        down = ("" if house_program.status()["reachable"] is not False
                else "the house program is not answering and ")
        raise HoldRefused(_sentence(
            "the engine has not said which lights the house leaves on, so the "
            f"preview cannot start: {down}no show has its look on the lights"))
    # The status's output also carries counters that are not lights.
    held = {name: state for name, state in status.output.items()
            if isinstance(state, dict) and "state" in state}
    lent = set(status.withheld)

    def level_of(name: str, otherwise: float) -> float:
        if name in lent:
            return 0.0
        state = held.get(name)
        if state is None:
            return otherwise
        said = [float(state[key]) for key in ("level", "level_target")
                if state.get(key) is not None]
        level = min(said, default=1.0)
        return 0.0 if state.get("state") == "dark" or level <= 0.0 else min(1.0, level)

    others = [name for name in [*held, *lent] if name not in lights]
    places, known = await _places(engine) if others else ({}, set())
    unplaced = sorted(name for name in others
                      if name not in known and name not in _unplaced_logged)
    if unplaced:
        _unplaced_logged.update(unplaced)
        logger.warning("engine hold: the engine's status names %s, which its light settings "
                       "neither list nor place, so no preview keeps its level",
                       ", ".join(unplaced))
    levels: dict[str, Any] = {}
    for light, count in lights.items():
        if light in lent:
            continue
        whole = level_of(light, 1.0)
        each = [whole] * count
        for name, first, last in places.get(light, ()):
            if name in held or name in lent:
                own = level_of(name, whole)
                for pixel in range(max(0, first), min(count, last + 1)):
                    each[pixel] = own
        if not any(each):
            continue
        levels[light] = whole if all(level == whole for level in each) else each
    return levels


async def _places(
        engine: RemoteEngine) -> tuple[dict[str, list[tuple[str, int, int]]], set[str]]:
    """{light: [(place, first pixel, last pixel)]} from the engine's own
    light settings, and every light and place name they hold: the house
    holds a place, such as one bulb of a Hue area, under its own name."""
    answer = await engine.get_lights(m.GetLights())
    if not answer.ok:
        detail = answer.refusal.detail if answer.refusal is not None else "no reason given"
        raise HoldRefused(_sentence(
            f"the engine did not list its lights, so the preview cannot keep the house "
            f"levels: {detail}"))
    places: dict[str, list[tuple[str, int, int]]] = {}
    known: set[str] = set()
    for device in (answer.result or {}).get("devices") or []:
        known.add(device.get("id"))
        for place in device.get("places") or []:
            name, light = place.get("spectra_id"), place.get("device") or device.get("id")
            where = place.get("pixels")
            first, last = where if where else (place.get("channel"),) * 2
            if name and light and isinstance(first, int) and isinstance(last, int):
                places.setdefault(light, []).append((name, first, last))
                known.add(name)
    return places, known


def house_now() -> Optional[house_program.Word]:
    """The house program's word a preview is opened under, or None before
    its first answer. Take it before the preview's levels are read: a word
    taken after them could already name a mode the levels are not from, and
    the hold would then never see that mode change
    (PreviewHold._house_moved)."""
    return house_program.heard_word()


def check_heard() -> None:
    """Raises HoldRefused while the house program is not answering, under
    which a hold would open and end at its first renewal
    (PreviewHold._house_moved). Asked after house_levels, whose own refusal
    names the house program when no show's look is on the lights."""
    if house_program.unanswered():
        raise HoldRefused(HOUSE_SILENT_SAYS)


def pixel_levels(level: Any, count: int) -> list[float]:
    """A light's level from house_levels, one a pixel."""
    return [float(x) for x in level] if isinstance(level, list) else [float(level)] * count


class PreviewHold:
    """One hold this process opened for a preview: its lights, its end
    time and whether it has ended, and why."""

    def __init__(self, engine: RemoteEngine, what: str, hold: str, lights: tuple[str, ...],
                 seconds: float, clock: Callable[[], float],
                 house: Optional[house_program.Word], at_full: bool = False) -> None:
        self.engine = engine
        self.what = what
        self.id = hold
        self.lights = lights
        self._clock = clock
        self.ends_at = clock() + seconds
        self.ended: Optional[str] = None
        self.draws = 0
        self._told: list[Callable[[str], Any]] = []
        self._renewer: Optional[asyncio.Task] = None
        self._house = house
        #: Draws every light it holds at full, using the house levels only to
        #: leave out a light the house has off: a lower level matters to it
        #: only at 0.
        self.at_full = at_full

    @property
    def active(self) -> bool:
        return self.ended is None

    def when_ended(self, callback: Callable[[str], Any]) -> None:
        """Call `callback(why)` once when this hold ends, however it ends."""
        if self.ended is not None:
            callback(self.ended)
        else:
            self._told.append(callback)

    async def draw(self, pictures: dict[str, list]) -> m.HoldResult:
        """Draw one picture a light on the held lights; a held light left
        out is black. A hold that has ended draws nothing: its answer is
        a `lapsed` refusal, and the session ends with the engine's reason."""
        if self.ended is not None:
            return m.HoldResult(ok=False, refusal=m.Refusal("lapsed", m.ENDED_SAYS + self.ended))
        reply = await self.engine.draw_hold(m.DrawHold(self.id, pictures))
        if reply.ok:
            self.draws += 1
        elif reply.refusal is not None and reply.refusal.code == "lapsed":
            self._close(why_ended(reply.refusal.detail))
        return reply

    async def end(self, why: str = "it was closed") -> None:
        """End the hold: the engine shows the lights' show again."""
        if self.ended is not None:
            return
        self._close(why)
        reply = await self.engine.end_hold(m.EndHold(self.id))
        if not reply.ok:
            # A hold that is not ended here lapses on its own within its
            # lease, since nothing renews it any more.
            logger.warning("engine hold: ending %s (%s) was refused: %s",
                           self.id, self.what, reply.refusal)

    def _close(self, why: str) -> None:
        global _current
        if self.ended is not None:
            return
        self.ended = why
        if _current is self:
            _current = None
        renewer = self._renewer
        if renewer is not None and renewer is not asyncio.current_task():
            renewer.cancel()
        for callback in self._told:
            try:
                callback(why)
            except Exception:
                logger.exception("engine hold: an end callback of %s failed", self.what)
        self._told.clear()

    def _house_moved(self) -> Optional[str]:
        """Why this hold ends because the house moved since its levels were
        read, or None. The engine refuses the house's writes while the hold
        stands, so its status keeps the old levels until the hold ends: the
        house program is the only one that says the house moved. It says so
        by a new mode, house lighting switched on or off, a new season,
        which lays its own levels over the mode, or a lower music level for
        a held light. A house program that stops answering could say none
        of these."""
        now, unanswered = house_program.hearing()
        if unanswered:
            return "the house program stopped answering"
        if now is None:
            return None
        was = self._house
        if was is None:
            # Opened before the house program's first answer since the lights
            # came to the engine, which comes within house_program.EVERY_S:
            # that answer is the house the preview was opened under.
            self._house = now
            return None
        if now.enabled != was.enabled:
            return f"house lighting was switched {'on' if now.enabled else 'off'}"
        if now.mode_id != was.mode_id:
            return ("the house mode was cleared" if now.mode_id is None
                    else f"the house mode changed to {now.mode_name}")
        if now.season_said and not was.season_said:
            # The season was unknown when the hold opened: the first season
            # read since is the one the preview was opened under.
            self._house = was = dataclasses.replace(
                was, season_id=now.season_id, season_name=now.season_name, season_said=True)
        elif now.season_said and now.season_id != was.season_id:
            return ("the house season ended" if now.season_id is None
                    else f"the house season changed to {now.season_name}")
        # A light no music level names is at full. The levels compared are
        # the mode's music levels, which the show takes only under a "show"
        # policy; what the preview froze is the engine's output, which while
        # no song plays is the mode's resting level, a level the house
        # program's answer does not carry.
        was_levels, now_levels = house_program.show_levels(was), house_program.show_levels(now)
        lowered = [light for light in self.lights
                   if now_levels.get(light, 1.0) < was_levels.get(light, 1.0)
                   and (not self.at_full or now_levels.get(light, 1.0) <= 0.0)]
        if lowered:
            if house_program.music_part(was.policy) != "show":
                # The policy turned to "show"; no level need have moved.
                return (f"the house's music now takes {', '.join(lowered)} "
                        f"at a lower level")
            return f"the house lowered the music level of {', '.join(lowered)}"
        return None

    async def _renew(self, sleep: Callable[[float], Any]) -> None:
        while self.ended is None:
            left = self.ends_at - self._clock()
            if left <= 0:
                await self.end("its time was up")
                return
            await sleep(min(RENEW_EVERY_S, left))
            if self.ended is not None:
                return
            if self._clock() >= self.ends_at:
                await self.end("its time was up")
                return
            moved = self._house_moved()
            if moved is not None:
                await self.end(moved)
                return
            reply = await self.engine.renew_hold(m.RenewHold(self.id))
            if reply.ok:
                continue
            if reply.refusal is not None and reply.refusal.code == "lapsed":
                self._close(why_ended(reply.refusal.detail))
                return
            # Not answered: try again within the lease.
            logger.warning("engine hold: renewing %s (%s) failed: %s",
                           self.id, self.what, reply.refusal)


_current: Optional[PreviewHold] = None
_opening: Optional[asyncio.Lock] = None


async def check_free(engine: RemoteEngine) -> None:
    """Raise HoldRefused, saying who holds the lights, unless they are free
    or a preview holds them: a preview replaces a preview (rule 1.43), but
    never a camera run's or a night run's hold."""
    standing = await engine.get_hold(m.GetHold())
    if not standing.ok:
        raise HoldRefused(refused(standing.refusal, "say who holds the lights"))
    described = standing.result or {}
    if described.get("held") and described.get("holder") != "preview":
        raise HoldRefused(who_holds(described))


def current() -> Optional[PreviewHold]:
    """The preview hold this process has open, or None."""
    return _current if _current is not None and _current.active else None


async def open_preview(what: str, lights: list[str], *, house: Optional[house_program.Word],
                       at_full: bool = False,
                       seconds: float = PREVIEW_MAX_S,
                       engine: Optional[RemoteEngine] = None,
                       clock: Callable[[], float] = time.monotonic,
                       sleep: Callable[[float], Any] = asyncio.sleep) -> PreviewHold:
    """Hold `lights` for the preview `what` for `seconds`, 180 at most,
    under `house`, the word house_now() gave before their levels were read;
    `at_full` as PreviewHold has it. Ends this process's open preview hold
    first. Raises HoldRefused, with the sentence for the page, when a camera
    or a night run holds the lights, the house program is not answering, or
    the engine refuses."""
    global _current, _opening
    engine = engine if engine is not None else light_engine()
    if not isinstance(engine, RemoteEngine):
        raise HoldRefused("Today's engine has no hold.")
    lights = list(dict.fromkeys(lights))
    if not lights:
        raise HoldRefused("The house has every light this preview would light off or lent.")
    seconds = min(float(seconds), PREVIEW_MAX_S)
    if _opening is None:
        _opening = asyncio.Lock()
    async with _opening:
        await check_free(engine)
        check_heard()
        reply = await engine.open_hold(m.OpenHold("preview", lights, seconds=seconds,
                                                  lease_s=LEASE_S))
        if not reply.ok:
            raise HoldRefused(refused(reply.refusal, "hold the lights"))
        hold = PreviewHold(engine, what, str((reply.result or {})["hold"]), tuple(lights),
                           seconds, clock, house, at_full)
        before, _current = _current, hold
        if before is not None:
            # The engine has replaced it already: nothing to end there.
            before._close(f"{hold.what} replaced it")
        hold._renewer = asyncio.create_task(hold._renew(sleep),
                                            name=f"preview-hold-{hold.id}")
        return hold


async def refuse_while_held() -> None:
    """Rule 1.125: a scene or a test event fired by hand passes the hold
    check. While a hold stands on the other engine it raises HoldRefused,
    saying who holds the lights. An engine that does not answer lets it
    through: the engine refuses every write the hold covers anyway."""
    engine = light_engine()
    if not isinstance(engine, RemoteEngine):
        return
    standing = await engine.get_hold(m.GetHold())
    if standing.ok and (standing.result or {}).get("held"):
        raise HoldRefused(who_holds(standing.result))


async def end_current(why: str = "it was closed") -> None:
    hold = current()
    if hold is not None:
        await hold.end(why)


def reset() -> None:
    """Tests: forget this process's preview hold without a message."""
    global _current, _opening
    if _current is not None and _current._renewer is not None:
        _current._renewer.cancel()
    _current = None
    _opening = None
    _unplaced_logged.clear()
