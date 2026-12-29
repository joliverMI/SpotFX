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

A house program that stops answering leaves the last mode it gave in force,
and `status()` says so. One never reached gives no mode, so the music show
runs as it does with no house mode set.

"Hue during music" needs nothing from the music show here: the house
program holds the Hue areas itself for "hold" (set-house-hold), and the
music show streams every light it is given for "join". "Follow the Hue Hold
switch" ("room") acts as "join" on this engine until the house program
learns the switch (docs/agents/house-lighting.md names that work); `notes()`
says so.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
import os
import time
from typing import Any, Optional

from spectra.engine_port import settings

logger = logging.getLogger(__name__)

EVERY_S = 1.0
READ_TIMEOUT_S = 2.0
STATUS_PATH = "/api/house/mode"
#: The fade a change of the music levels gets while the music show has the
#: lights: house.py's own hand-in fade.
LEVEL_FADE_S = 2.0

POLICIES = ("show", "calm", "ignore")
HUES = ("hold", "join", "room")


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
    levels: dict
    read_ms: int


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
    if mode is None:
        return Word(None, None, enabled, None, None, None, None, media_lighting,
                    0.0, {}, read_ms)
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
    if (isinstance(debounce, bool) or not isinstance(debounce, (int, float))
            or not math.isfinite(debounce) or debounce < 0):
        raise BadAnswer(f"music.debounce_s is seconds, not {debounce!r}")
    levels = music.get("levels") or {}
    if not isinstance(levels, dict) or not all(
            isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) for k, v in levels.items()):
        raise BadAnswer("music.levels is {light: level}")
    return Word(mode["id"], str(mode.get("name") or mode["id"]), enabled, policy, hue,
                music.get("mode_policy"), music.get("mode_hue"), media_lighting,
                float(debounce), {k: float(v) for k, v in levels.items()}, read_ms)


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
ROOM_SAYS = ("Hue during music \"follow the Hue Hold switch\" acts as \"join "
             "the show\" while the other engine holds the lights: the house "
             "program does not follow the switch yet")


# ── what was heard ─────────────────────────────────────────────────────────

@dataclasses.dataclass
class _Heard:
    word: Optional[Word] = None
    #: None until the program was asked once while in charge.
    reachable: Optional[bool] = None
    error: Optional[str] = None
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
_record_seen: object = None
_record_names_engine = False
#: run_supervised is asking the house program.
_reading = False


def reset() -> None:
    """Tests: forget what was heard."""
    global _heard, _follow, _record_seen, _record_names_engine, _reading
    _heard = _Heard()
    _follow = _Follow()
    _record_seen = None
    _record_names_engine = False
    _reading = False


def in_charge() -> bool:
    """Whether the ownership record names the other engine, so the house
    program's mode governs. Asked on every deferral, so the record is read
    again only when its file has changed."""
    global _record_seen, _record_names_engine
    from fx import light_ownership
    path = light_ownership.OWNERSHIP_FILE
    try:
        stat = os.stat(path)
        seen = (str(path), stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    except OSError:
        seen = (str(path), None)
    if seen != _record_seen:
        _record_seen = seen
        try:
            _record_names_engine = light_ownership.load().owner == light_ownership.ENGINE
        except Exception:                                    # noqa: BLE001
            logger.exception("house program: ownership record unreadable")
            _record_names_engine = False
    return _record_names_engine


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

def _music_has_lights(word: Word, playing: Optional[bool], now: float) -> Optional[bool]:
    from spectra.services import house
    if music_part(word.policy) != "show":
        _follow.playing_seen = False
        _follow.quiet_since = None
        return False
    if playing is True:
        _follow.playing_seen = True
        _follow.quiet_since = None
        return True
    if not _follow.playing_seen:
        return None if playing is None else False
    if playing is None:
        return True
    if _follow.quiet_since is None:
        _follow.quiet_since = now
    if house.deps.music_device_mismatch() or now - _follow.quiet_since >= word.debounce_s:
        _follow.playing_seen = False
        _follow.quiet_since = None
        return False
    return True


def music_show_wanted() -> Optional[bool]:
    """The remote engine's question "should the music show have the
    lights": house.deps.playing() (a song on one of the house's own
    players) with no mode from the house program, the mode's answer while
    it has given one. None is not known and changes nothing, which is the
    answer while the reader runs and has not asked the house program yet:
    under a mode that ignores music, the music show must not take the
    lights for the first seconds after a switch or a restart. With no
    reader running, as in a harness that drives the remote engine alone,
    there is no answer to wait for."""
    from spectra.services import house
    playing = house.deps.playing()
    if _reading and in_charge() and _heard.reachable is None:
        return None
    word = acting_word()
    if word is None:
        _follow.playing_seen = False
        _follow.quiet_since = None
        return playing
    return _music_has_lights(word, playing, house.deps.clock())


# ── the deferrals, as house.py answers them for its own mode ───────────────

def _calm_or_ignore(word: Word) -> str:
    note = "" if word.media_lighting else " — media lighting is off"
    return f"house mode {word.mode_name!r} keeps its look while music plays ({word.policy}{note})"


def scene_deferral() -> Optional[str]:
    from spectra.services import house
    word = acting_word()
    if word is None:
        return None
    if music_part(word.policy) == "nothing":
        return _calm_or_ignore(word)
    if _music_has_lights(word, house.deps.playing(), house.deps.clock()) is not True:
        return f"house mode {word.mode_name!r} is resting — it owns the scene"
    return None


def response_deferral() -> Optional[str]:
    from spectra.services import house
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

async def fetch(host: str, port: int) -> Any:
    """The house program's status as JSON. Tests replace it."""
    import httpx
    async with httpx.AsyncClient(timeout=READ_TIMEOUT_S) as client:
        reply = await client.get(f"http://{host}:{port}{STATUS_PATH}")
        reply.raise_for_status()
        return reply.json()


def _now_ms() -> int:
    return int(time.time() * 1000)


async def step() -> None:
    """One look: ask the house program while the record names the other
    engine, then put the music levels in step with what it said. Out of
    charge the last answer is kept but counts as not asked, so a return to
    the other engine waits for a fresh one, or for its failure."""
    if not in_charge():
        _heard.reachable = None
        _heard.error = None
    else:
        link = settings.load()
        try:
            raw = await asyncio.wait_for(fetch(link.house_host, link.house_port),
                                         READ_TIMEOUT_S + 1.0)
            word = parse(raw, _now_ms())
        except Exception as exc:                             # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            if _heard.reachable is not False:
                logger.warning("house program at %s not answering (%s); %s",
                               link.house_address, error,
                               "keeping the mode it last gave" if _heard.word
                               else "no mode yet")
            _heard.reachable = False
            _heard.error = error
        else:
            if _heard.reachable is False:
                logger.info("house program at %s answering again", link.house_address)
            _heard.word = word
            _heard.reachable = True
            _heard.error = None
    sync_levels()


def sync_levels() -> None:
    """While in charge, the music show's base levels are the mode's music
    levels under a "show" mode, and none otherwise. On leaving charge, the
    levels this set go, unless house lighting has set the base since."""
    from spectra.engine_port import messages
    from spectra.services import show_output
    base = show_output.base_snapshot()
    if not in_charge():
        if _heard.pushed is not None:
            if _heard.pushed and base["levels"] == _heard.pushed:
                show_output.set_base({}, base["states"], colors=base["colors"])
            _heard.pushed = None
        return
    word = acting_word()
    want = word.levels if word is not None and music_part(word.policy) == "show" else {}
    # show_output keeps a level clamped, and none that is 1.0.
    kept = {d: max(0.0, min(messages.MAX_LEVEL, v)) for d, v in want.items() if v != 1.0}
    if base["levels"] != kept:
        show_output.set_base(want, base["states"], colors=base["colors"],
                             fade_s=LEVEL_FADE_S)
    _heard.pushed = kept


def start() -> "asyncio.Task":
    """Read the house program on the running event loop. From this call,
    the music show waits for the first answer before it takes the lights
    of the other engine (music_show_wanted)."""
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
        _reading = False


# ── what the status says ───────────────────────────────────────────────────

def problem() -> Optional[str]:
    """The sentence the house status shows while the house program governs
    and its mode is not current, else None."""
    if not in_charge() or _heard.reachable is not False:
        return None
    address = settings.load().house_address
    word = _heard.word
    if word is None:
        return (f"the house program at {address} is not answering, so the music "
                "show runs as with no house mode")
    if word.mode_id is None:
        return (f"the house program at {address} is not answering; it last gave "
                "no mode, so the music show runs as with no house mode")
    return (f"the house program at {address} is not answering; the music show "
            f"keeps to the mode it last gave, {word.mode_name!r}")


def notes() -> list[str]:
    """What the music does differently under the house program's mode on
    the other engine than under the same mode today."""
    word = acting_word()
    if word is None:
        return []
    out = []
    if word.policy == "calm":
        out.append(f"house mode {word.mode_name!r} (keep this look, flares only) {CALM_SAYS}")
    if word.hue == "room":
        out.append(ROOM_SAYS)
    return out


def status() -> dict:
    """The `house_program` part of house.status_dict()."""
    charge = in_charge()
    word = _heard.word
    out: dict = {"in_charge": charge, "address": settings.load().house_address,
                 "reachable": _heard.reachable if charge else None,
                 "error": _heard.error if charge else None,
                 "problem": problem(), "notes": notes(),
                 "read_ms": word.read_ms if word is not None else None,
                 "mode": ({"id": word.mode_id, "name": word.mode_name}
                          if word is not None and word.mode_id is not None else None)}
    if word is not None and word.mode_id is not None:
        out["enabled"] = word.enabled
        out["music"] = {"policy": word.policy, "hue": word.hue,
                        "mode_policy": word.mode_policy, "mode_hue": word.mode_hue,
                        "music_sends": music_part(word.policy),
                        "debounce_s": word.debounce_s, "levels": dict(word.levels),
                        "has_lights": (_follow.playing_seen if charge else None)}
    return out
