"""The house program's mode, as the music show follows it while the other
engine holds the lights.

While the ownership record names `engine`, house lighting runs in the house
program beside that engine, and the mode it drives, with its "When music
plays" and "Hue during music", lives there. This process's own house layer
is refused then (house.gate), so its store's mode says nothing about the
room. This module asks the house program for its mode (GET /api/house/mode,
at the `house` address of the engine link settings) once a second while the
record names `engine`, keeps the last answer, and from it:

  * house.scene_deferral, house.response_deferral and
    house.confirmed_wrong_device answer as they do for a mode of this
    process's own (they ask `in_charge()` first)
  * the remote engine offers the music show only while the mode lets music
    have the lights (`music_show_wanted`), and keeps offering through the
    mode's music debounce, which today's house layer rides out the same way
  * the mode's fixture music levels become the music show's base levels.
    The house program cannot set them, because its writes wait for its own
    turn; the remote engine keeps them and sends them at each start of the
    music show's turn.
  * a preview's hold on the other engine ends when the mode, the season or
    a held light's music level changes, or when the house program stops
    answering (engine_hold.PreviewHold._house_moved): the house's writes
    wait for the hold to end.

Until the house program has answered since the lights came to the other
engine, at a restart or at a switch, the music show offers nothing and
music changes nothing: an answer from before a switch does not count,
because the mode may have changed while this process held the lights, and
a mode that ignores music must never see the music show take them. The wait
holds also while nothing reads the house program. Once it has answered, a
house program that stops answering, or answers with something this module
cannot read, leaves the last mode it gave in force; a reader that stops
does not, and the wait begins again. `status()` says which.

An answer with no mode (the house program before its first switch) makes
the music show run as it does here with no house mode set. Its `asleep`
changes nothing: the music show here follows the music with no mode whether
or not the house sleeps, and so does it there.

"Hue during music" needs nothing from the music show here: the house
program holds the Hue areas itself (set-house-hold), for "hold" at the
mode's looks and for "follow the Hue Hold switch" ("room") at the switch's
colour while the switch is on, and the music show streams every light it is
given. `notes()` says what "room" does, and that a house program from before
it learned the switch lets those areas join.

THE PAGES AND SONIC reach the house program through here too, at the same
address, when someone asks: the House chip, the Status page and Sonic's
house commands while the new system holds the lights
(spectra/services/light_system.py, spectra/api/house_program.py,
spectra/services/house_program_console.py). `_client` is the one place a
connection to the house program is opened, for them and for the mode
follower above. What they use of it, under the paths Home Assistant calls:

  GET  mode       its status, the same answer the follower reads: the mode,
                  whether it is switched on, its phase and reason, the
                  season, the music state. The same shape as today's house
                  status, so the chip's words
                  (spectra/web/src/house/houseSummary.ts) read it as it is.
  GET  modes      {modes, current_mode_id}; the modes are Disco Lights' own
                  HouseMode records, copied over with each copy.
  GET  seasons    {seasons, auto_enabled, active_season_id, summary}
  GET  settings   {settings}
  GET  targets    the lights, categories, Hue areas, scenes and colour sets
                  a mode can name.
  POST mode       {mode | clear, source}; 404 for a mode it does not know.
  POST season     {season | clear | auto, source}
  POST modes      a mode's changed fields under its id, or a new mode with
                  no id; the program checks it and answers 4xx with
                  `detail` and `problems` when it does not take it.
  POST seasons    the same for a season.
  POST settings   {"enabled": bool} only: the program's own on/off switch.
                  Its other settings come from Disco Lights with each copy,
                  so it refuses any other key.

A write must be sent as JSON (the program refuses anything else with 415:
another site's page cannot send JSON without asking first). A 503 is the
program saying its engine does not answer.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import time
from typing import Any, Optional

import httpx

from spectra.engine_port import settings
from spectra.models.house_mode import HouseTransitions

logger = logging.getLogger(__name__)

EVERY_S = 1.0
READ_TIMEOUT_S = 2.0
STATUS_PATH = "/api/house/mode"
#: The fade a change of the music levels gets while the music show has the
#: lights: house.py's own hand-in fade.
LEVEL_FADE_S = 2.0

POLICIES = ("show", "calm", "ignore")
HUES = ("hold", "join", "room")
#: What a mode's music debounce is when it sets none, here and in the house
#: program; the one an answer without `music.debounce_s` falls back to.
DEFAULT_DEBOUNCE_S = HouseTransitions.model_fields["music_debounce_s"].default


class BadAnswer(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Word:
    """What the house program last said about its mode."""
    mode_id: Optional[str]
    mode_name: Optional[str]
    enabled: bool
    #: What the house program acts on: media lighting off reads as
    #: "ignore" and "hold" for every mode, as in house.effective_music.
    policy: Optional[str]
    hue: Optional[str]
    mode_policy: Optional[str]
    mode_hue: Optional[str]
    media_lighting: bool
    debounce_s: float
    #: False when the answer gave no music.debounce_s and DEFAULT_DEBOUNCE_S
    #: stands in.
    debounce_said: bool
    levels: dict
    #: The house's sleep signal as the house program read it; None when the
    #: answer did not say. Shown, never acted on (module docstring).
    asleep: Optional[bool]
    read_ms: int
    #: The season laid over the mode, as the answer's `season.season` names
    #: it; None when none is on or the answer does not say.
    season_id: Optional[str] = None
    season_name: Optional[str] = None
    #: False while no answer has had a season part this could read, which
    #: the house program leaves out when its own season read fails: the
    #: season is then unknown, not over. An answer without one, after one
    #: with, keeps the last season read (step).
    season_said: bool = False


def _season(raw: dict) -> dict:
    """The season fields of a Word. A season part this cannot read refuses
    nothing: the music follows the mode alone, and only a preview's hold
    reads the season (engine_hold)."""
    part = raw.get("season")
    if not isinstance(part, dict) or "season" not in part:
        return {"season_said": False}
    season = part["season"]
    if season is None:
        return {"season_said": True}
    if not isinstance(season, dict) or not isinstance(season.get("id"), str):
        return {"season_said": False}
    return {"season_id": season["id"], "season_name": str(season.get("name") or season["id"]),
            "season_said": True}


def parse(raw: object, read_ms: int) -> Word:
    """The house program's answer to GET /api/house/mode as a Word. Raises
    BadAnswer for anything else."""
    if not isinstance(raw, dict):
        raise BadAnswer("the answer is not a JSON object")
    mode = raw.get("mode")
    enabled = raw.get("enabled")
    if not isinstance(enabled, bool):
        raise BadAnswer(f"enabled is true or false, not {enabled!r}")
    lighting = raw.get("media_lighting")
    on = lighting.get("on") if isinstance(lighting, dict) else lighting
    media_lighting = on is not False
    asleep = raw.get("asleep")
    asleep = asleep if isinstance(asleep, bool) else None
    if mode is None:
        # The house program sends no music part at all with no mode set.
        return Word(None, None, enabled, None, None, None, None, media_lighting,
                    DEFAULT_DEBOUNCE_S, False, {}, asleep, read_ms, **_season(raw))
    if not isinstance(mode, dict) or not isinstance(mode.get("id"), str):
        raise BadAnswer(f"mode is an object with an id, not {mode!r}")
    music = raw.get("music")
    if not isinstance(music, dict):
        raise BadAnswer("a mode is set but the answer has no music part")
    policy, hue = music.get("policy"), music.get("hue")
    if policy not in POLICIES:
        raise BadAnswer(f"music.policy is one of {POLICIES}, not {policy!r}")
    if hue not in HUES:
        raise BadAnswer(f"music.hue is one of {HUES}, not {hue!r}")
    debounce = music.get("debounce_s")
    said = debounce is not None
    if not said:
        debounce = DEFAULT_DEBOUNCE_S
    elif (isinstance(debounce, bool) or not isinstance(debounce, (int, float))
            or not math.isfinite(debounce) or debounce < 0):
        raise BadAnswer(f"music.debounce_s is seconds, not {debounce!r}")
    levels = music.get("levels") or {}
    if not isinstance(levels, dict) or not all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) for k, v in levels.items()):
        raise BadAnswer("music.levels is {light: level}")
    return Word(mode["id"], str(mode.get("name") or mode["id"]), enabled, policy, hue,
                music.get("mode_policy"), music.get("mode_hue"), media_lighting,
                float(debounce), said, {k: float(v) for k, v in levels.items()}, asleep,
                read_ms, **_season(raw))


# ── calm, decided in one place ─────────────────────────────────────────────

def music_part(policy: str) -> str:
    """What the music show does under a mode's "When music plays" on this
    engine: "show" takes the lights while a song plays, "nothing" leaves the
    house its look and sends nothing.

    "Keep this look (flares only)" (calm) is "nothing". Today its music
    response is told into the house scene's own effects (charge, lull and
    drop, Star's section energy, the scene's flare bands): base writes,
    which the other engine takes only from the show whose turn it is, and
    the house keeps the turn under calm. So the house keeps its look and
    the music sends nothing under it. Carrying calm's response another way
    changes this function and the reasons below that name calm, nothing
    else."""
    return "show" if policy == "show" else "nothing"


CALM_SAYS = ("keeps its look; on the engine that holds the lights now the "
             "music sends nothing under it, flares included")
ROOM_SAYS = ("Hue during music \"follow the Hue Hold switch\": while the other "
             "engine holds the lights, the house program holds the Hue areas the "
             "switch names at its colour as long as music plays and Hue Hold is "
             "on, and they join the show while it is off (an older house program "
             "lets them join either way)")


# ── what was heard ─────────────────────────────────────────────────────────

@dataclasses.dataclass
class _Heard:
    word: Optional[Word] = None
    #: None until the program was asked once while in charge. False while
    #: the latest read gave no mode to act on, answered or not.
    reachable: Optional[bool] = None
    error: Optional[str] = None
    #: The latest read was answered, with an error status or a body parse()
    #: does not take.
    unreadable: bool = False
    #: The music show's levels this module last set as the base; None when
    #: it set none.
    pushed: Optional[dict] = None


@dataclasses.dataclass
class _Follow:
    """The music show's hold on the lights under a "show" mode, as today's
    house layer keeps it (house._tick_locked): from the first playing read
    until the mode's debounce has passed with nothing playing, or at once
    when the song moves to a player outside the allowed list."""
    playing_seen: bool = False
    quiet_since: Optional[float] = None


_heard = _Heard()
_follow = _Follow()
#: run_supervised is asking the house program. Only problem()'s words go by
#: it: the wait does not.
_reading = False
#: The record's switch counter at in_charge()'s last look, None while the
#: other engine did not hold the lights: each time the lights come to it has
#: a number of its own (engine_port.engine_switch).
_held_at: Optional[int] = None
#: sync_levels failed on the last look; logged once until it works again.
_levels_failing = False


def reset() -> None:
    """Tests: forget what was heard."""
    global _heard, _follow, _reading, _held_at, _levels_failing
    _heard = _Heard()
    _follow = _Follow()
    _reading = False
    _held_at = None
    _levels_failing = False


def _forget() -> None:
    """The lights changed hands: what the house program said before counts
    for nothing, so the music show waits for its next answer. The levels
    this module set stay known until sync_levels takes them back."""
    global _follow
    _heard.word = None
    _heard.reachable = None
    _heard.error = None
    _heard.unreadable = False
    _follow = _Follow()


def in_charge() -> bool:
    """Whether the ownership record names the other engine, so the house
    program's mode governs. Asked on every deferral and every look of the
    remote engine; the port reads the record again only when its file has
    changed. Each change of hands forgets what was heard (_forget), here
    rather than at the next read, which may come up to a second later; the
    switch counter tells a return of the lights from a stay, also when
    nobody asked while they were away.

    A request thread that asks between step()'s last check of the switch and
    its keeping the answer can forget just before the answer lands, which
    then stands until the next read, EVERY_S later."""
    global _held_at
    from spectra.engine_port import engine_switch
    switch = engine_switch()
    if switch != _held_at:
        _held_at = switch
        _forget()
    return switch is not None


def waiting() -> bool:
    """In charge with no answer from the house program since the lights came
    to the other engine, whether or not anything is reading it: the music
    show offers nothing and music changes nothing."""
    return in_charge() and _heard.word is None


def hearing() -> tuple[Optional[Word], bool]:
    """heard_word() and unanswered() from one in_charge(), which is not a
    pure read: a change of hands forgets what was heard."""
    charge = in_charge()
    return (_heard.word if charge else None), (charge and _heard.reachable is False)


def heard_word() -> Optional[Word]:
    """What the house program last said while it governs, with any mode or
    none and house lighting on or off; None until it has answered since the
    lights came to the other engine."""
    return hearing()[0]


def unanswered() -> bool:
    """In charge, and the latest read of the house program got no answer
    this module could read: a change of its mode would not be heard."""
    return hearing()[1]


def show_levels(word: Word) -> dict:
    """The music levels the show takes as its base under `word`: the mode's
    music levels while its music takes the lights, none otherwise."""
    return word.levels if music_part(word.policy) == "show" else {}


def acting_word() -> Optional[Word]:
    """The house program's mode while it governs and drives: in charge, a
    mode set and house lighting on. None otherwise, which defers nothing."""
    if not in_charge():
        return None
    word = _heard.word
    if word is None or word.mode_id is None or not word.enabled:
        return None
    return word


# ── the music show's hold on the lights ────────────────────────────────────

def _music_has_lights(word: Word, playing: Optional[bool], now: float, *,
                      advance: bool) -> Optional[bool]:
    """Whether the music show has the lights under `word`. Only the remote
    engine's own look (music_show_wanted) advances the hold (`advance`); a
    question asks a copy, so how often it is asked moves nothing."""
    from spectra.services import house
    global _follow
    follow = _follow if advance else dataclasses.replace(_follow)
    if music_part(word.policy) != "show":
        follow.playing_seen = False
        follow.quiet_since = None
        return False
    if playing is True:
        follow.playing_seen = True
        follow.quiet_since = None
        return True
    if not follow.playing_seen:
        return None if playing is None else False
    if playing is None:
        return True
    if follow.quiet_since is None:
        follow.quiet_since = now
    if house.deps.music_device_mismatch() or now - follow.quiet_since >= word.debounce_s:
        follow.playing_seen = False
        follow.quiet_since = None
        return False
    return True


def music_show_wanted() -> Optional[bool]:
    """The remote engine's question "should the music show have the
    lights": False while `waiting()`; house.deps.playing() (a song on one of
    the house's own players) while the house program gives no mode; the
    mode's answer while it gives one. False, not "not known", while
    waiting, so an offer still standing lapses too."""
    global _follow
    from spectra.services import house
    playing = house.deps.playing()
    if waiting():
        _follow = _Follow()
        return False
    word = acting_word()
    if word is None:
        _follow = _Follow()
        return playing
    return _music_has_lights(word, playing, house.deps.clock(), advance=True)


# ── the deferrals, as house.py answers them for its own mode ───────────────

def _calm_or_ignore(word: Word) -> str:
    note = "" if word.media_lighting else " — media lighting is off"
    return f"house mode {word.mode_name!r} keeps its look while music plays ({word.policy}{note})"


WAITING_SAYS = ("the house program has not answered since the other engine took the "
                "lights, so music changes nothing until it does")


def scene_deferral() -> Optional[str]:
    from spectra.services import house
    if waiting():
        return WAITING_SAYS
    word = acting_word()
    if word is None:
        return None
    if music_part(word.policy) == "nothing":
        return _calm_or_ignore(word)
    if _music_has_lights(word, house.deps.playing(), house.deps.clock(),
                         advance=False) is not True:
        return f"house mode {word.mode_name!r} is resting — it owns the scene"
    return None


def response_deferral() -> Optional[str]:
    from spectra.services import house
    if waiting():
        return WAITING_SAYS
    word = acting_word()
    if word is None:
        return None
    if house.confirmed_wrong_device():
        return (f"house mode {word.mode_name!r} — playing on a device "
                "outside the allowed list")
    if word.policy == "ignore":
        if not word.media_lighting:
            return "media lighting is off — music changes nothing automatically"
        return f"house mode {word.mode_name!r} ignores music"
    if music_part(word.policy) == "nothing":
        return f"house mode {word.mode_name!r} {CALM_SAYS}"
    return None


# ── reading the house program ──────────────────────────────────────────────

def _client(host: str, port: int, timeout_s: float) -> httpx.AsyncClient:
    """The one place a connection to the house program is opened, for the
    mode follower and for the pages' and Sonic's requests (tests/conftest.py
    lets a test open it only to a stand-in)."""
    return httpx.AsyncClient(base_url=f"http://{host}:{port}", timeout=timeout_s)


async def fetch(host: str, port: int) -> Any:
    """The house program's status as JSON. Tests replace it."""
    async with _client(host, port, READ_TIMEOUT_S) as client:
        reply = await client.get(STATUS_PATH)
        reply.raise_for_status()
        return reply.json()


def _now_ms() -> int:
    return int(time.time() * 1000)


async def step() -> None:
    """One look: ask the house program while the record names the other
    engine, then put the music levels in step with what it said. Out of
    charge it asks nothing; what it heard was forgotten as the lights left
    (in_charge)."""
    global _levels_failing
    if in_charge():
        link = settings.load()
        asked_at = _held_at
        try:
            raw = await asyncio.wait_for(fetch(link.house_host, link.house_port),
                                         READ_TIMEOUT_S + 1.0)
            word = parse(raw, _now_ms())
            if not in_charge() or _held_at != asked_at:
                return
        except Exception as exc:                             # noqa: BLE001
            if not in_charge() or _held_at != asked_at:
                return
            error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            if _heard.reachable is not False:
                logger.warning("house program at %s gave no mode to act on (%s); %s",
                               link.house_address, error,
                               "keeping the mode it last gave" if _heard.word
                               else "no mode yet")
            _heard.reachable = False
            _heard.error = error
            _heard.unreadable = isinstance(exc, (httpx.HTTPStatusError, ValueError))
        else:
            if _heard.reachable is False:
                logger.info("house program at %s answering again", link.house_address)
            last = _heard.word
            if not word.season_said and last is not None and last.season_said:
                # A preview opened now would otherwise have no season to
                # compare a later one with (engine_hold).
                word = dataclasses.replace(word, season_id=last.season_id,
                                           season_name=last.season_name, season_said=True)
            _heard.word = word
            _heard.reachable = True
            _heard.error = None
            _heard.unreadable = False
    try:
        sync_levels()
    except Exception:                                        # noqa: BLE001
        if not _levels_failing:
            logger.exception("house program: could not set the music levels")
        _levels_failing = True
    else:
        _levels_failing = False


def sync_levels() -> None:
    """While in charge, the music show's base levels are the mode's music
    levels under a "show" mode, and none otherwise. On leaving charge, the
    levels this set go, unless house lighting has set the base since."""
    from spectra.engine_port import messages
    from spectra.services import show_output
    charge = in_charge()
    if not charge and _heard.pushed is None:
        return
    base = show_output.base_snapshot()
    if not charge:
        if _heard.pushed is not None:
            if _heard.pushed and base["levels"] == _heard.pushed:
                show_output.set_base({}, base["states"], colors=base["colors"])
            _heard.pushed = None
        return
    word = acting_word()
    want = show_levels(word) if word is not None else {}
    # show_output keeps a level clamped, and none that is 1.0.
    kept = {d: max(0.0, min(messages.MAX_LEVEL, v)) for d, v in want.items() if v != 1.0}
    if base["levels"] != kept:
        show_output.set_base(want, base["states"], colors=base["colors"],
                             fade_s=LEVEL_FADE_S)
    _heard.pushed = kept


def start() -> "asyncio.Task":
    """Read the house program on the running event loop. From this call,
    the music show waits for an answer before it takes the lights of the
    other engine (waiting). The app starts it before anything can reach
    the lights."""
    global _reading
    _reading = True
    return asyncio.get_running_loop().create_task(run_supervised(),
                                                  name="spectra-house-program")


async def run_supervised() -> None:
    global _reading
    _reading = True
    try:
        while True:
            try:
                await step()
            except Exception:                                # noqa: BLE001
                logger.exception("house program: step failed")
            await asyncio.sleep(EVERY_S)
    finally:
        # Nothing hears a change of mode from here on, so the mode last heard
        # counts for nothing. The base levels pushed stay set: sync_levels runs
        # only from step(), which has stopped, and _forget keeps _heard.pushed
        # so a later sync_levels can still take them back.
        _reading = False
        _forget()


# ── what the status says ───────────────────────────────────────────────────

def problem() -> Optional[str]:
    """The sentence the house status shows while the house program governs
    and the music show is not following a current answer, else None."""
    if not in_charge():
        return None
    address = settings.load().house_address
    failing = ("answering with something this engine cannot read" if _heard.unreadable
               else "not answering")
    if waiting():
        if not _reading:
            return (f"nothing is reading the house program at {address}, so the music "
                    "show offers nothing")
        if _heard.reachable is False:
            until = "it can be read" if _heard.unreadable else "it does"
            return (f"the house program at {address} is {failing}, so the music "
                    f"show offers nothing until {until}")
        return (f"waiting for the house program at {address} to answer; the music "
                "show offers nothing until it does")
    if _heard.reachable is not False:
        return None
    word = _heard.word
    if word is None:
        return None
    if word.mode_id is None:
        return (f"the house program at {address} is {failing}; it last gave "
                "no mode, so the music show runs as with no house mode")
    return (f"the house program at {address} is {failing}; the music show "
            f"keeps to the mode it last gave, {word.mode_name!r}")


def notes() -> list[str]:
    """What to know about the music under the house program's mode on the
    other engine, beside its mode's own words."""
    word = acting_word()
    if word is None:
        return []
    out = []
    if word.policy == "calm":
        out.append(f"house mode {word.mode_name!r} (keep this look, flares only) {CALM_SAYS}")
    if word.hue == "room":
        out.append(ROOM_SAYS)
    if not word.debounce_said and music_part(word.policy) == "show":
        out.append(f"the house program gives no music quiet time for house mode "
                   f"{word.mode_name!r}, so the music show keeps today's default of "
                   f"{DEFAULT_DEBOUNCE_S:g} s")
    return out


def address_problem() -> Optional[str]:
    """Why the house program is asked at the default address, when the
    engine link settings name one that cannot be read; None otherwise."""
    link = settings.load()
    if link.house_problem is None:
        return None
    return (f"the engine link settings' {link.house_problem}, so the house program "
            f"is asked at {link.house_address}")


def status() -> dict:
    """The `house_program` part of house.status_dict(): what the follower last
    heard. A page's own read (read_status) asks now, so for up to EVERY_S
    after the lights come to the other engine it can show a mode while this
    still says the follower is waiting."""
    charge = in_charge()
    word = _heard.word
    out: dict = {"in_charge": charge, "address": settings.load().house_address,
                 "address_problem": address_problem() if charge else None,
                 "reachable": _heard.reachable if charge else None,
                 "error": _heard.error if charge else None,
                 "waiting": waiting(),
                 "problem": problem(), "notes": notes(),
                 "read_ms": word.read_ms if word is not None else None,
                 "asleep": word.asleep if word is not None else None,
                 "mode": ({"id": word.mode_id, "name": word.mode_name}
                          if word is not None and word.mode_id is not None else None)}
    if word is not None and word.mode_id is not None:
        out["enabled"] = word.enabled
        out["music"] = {"policy": word.policy, "hue": word.hue,
                        "mode_policy": word.mode_policy, "mode_hue": word.mode_hue,
                        "music_sends": music_part(word.policy),
                        "debounce_s": word.debounce_s,
                        "debounce_said": word.debounce_said,
                        "levels": dict(word.levels),
                        "has_lights": (_follow.playing_seen if charge else None)}
    return out


# ── the pages' and Sonic's requests ────────────────────────────────────────

PREFIX = "/api/house/"
#: The house program answers from memory; a slower answer means it is stuck.
REQUEST_TIMEOUT_S = 4.0


class Unreachable(Exception):
    """The house program did not answer, or answered that its engine does
    not."""


class Refused(Exception):
    """The house program answered and did not do it; `detail` is its own
    words."""

    def __init__(self, status: int, detail: str, problems: Optional[list] = None,
                 body: Optional[dict] = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.problems = list(problems or [])
        self.body = dict(body or {})


async def _request(method: str, path: str, body: Optional[dict] = None) -> dict:
    link = settings.load()
    try:
        async with _client(link.house_host, link.house_port, REQUEST_TIMEOUT_S) as client:
            if body is None:
                resp = await client.request(method, PREFIX + path)
            else:
                resp = await client.request(method, PREFIX + path, json=body)
    except (httpx.HTTPError, httpx.InvalidURL, OSError) as exc:
        raise Unreachable(f"the house program at {link.house_address} did not answer "
                          f"({type(exc).__name__}: {exc})") from None
    try:
        out = resp.json()
    except ValueError:
        out = {}
    if not isinstance(out, dict):
        out = {}
    detail = str(out.get("detail") or out.get("reason") or f"HTTP {resp.status_code}")
    if resp.status_code == 503:
        raise Unreachable(f"the house program answered that its engine does not: {detail}")
    if resp.status_code >= 400:
        raise Refused(resp.status_code, detail, out.get("problems"), out)
    return out


async def get(path: str) -> dict:
    return await _request("GET", path)


async def post(path: str, body: dict) -> dict:
    return await _request("POST", path, body)


async def read_status() -> dict:
    """The house program's status now, asked when someone asks; `status()`
    is instead what the mode follower last heard."""
    return await get("mode")


async def set_enabled(on: bool) -> dict:
    """The house program's own switch, as its `on` and `off` commands set
    it. Answers {"lighting": status}."""
    return await post("settings", {"enabled": bool(on)})


def summary_for_page(found: Optional[dict], error: Optional[str], *,
                     asked: bool = True) -> dict[str, Any]:
    """Where the house program and its page are, and what it answered.
    `asked` False: nobody asked it, so whether it answers is not known."""
    link = settings.load()
    problems = [p for p in (error, link.house_problem, link.house_page_problem) if p]
    return {"address": link.house_address, "port": link.house_port,
            "page_url": link.house_page, "reachable": (found is not None) if asked else None,
            "status": found, "error": "; ".join(problems) or None}
