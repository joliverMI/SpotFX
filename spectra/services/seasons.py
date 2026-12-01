"""HOUSE SEASONS — the overlay layer (spectra/models/season.py is the data
model and says why an overlay; spectra/services/season_clock.py is the date
language; spectra/services/house.py is what a mode does).
Design: /home/javi/fleet-spotfx/data/seasons-mode-design/report.md.

A SEASON is what a house mode LOOKS LIKE while it is on. Home Assistant's
clock still decides WHICH mode is set; a season decides what that mode
shows. This module is the whole mechanism, and it reaches the room through
exactly one line in house.py — `current_mode()` returns `overlay(mode)`.

═══ WHY THAT ONE PLACE IS ENOUGH ═══

Every consumer of a house mode already takes a `HouseMode` and already gets
it from `house.current_mode()`, so overlaying there makes all of them
seasonal at once and none of them need to know a season exists:

  the scene pool            house._eligible_scenes
  the colour pool           house._eligible_cards, _draw_colour
  the entry fire            house._apply_scene_and_colour
  the flow clock            house._flow_scene
  the re-roll clock         house._reroll_colour
  the colour journey        house._expanded_set_ids -> journey_override
  levels / dark / caps      house.build_plan
  resting speed             house.motion_targets
  WLED power                house.mode_off_devices, mode_power_off_scope
  the Hue hold              house._directive_for -> hue_directive
  the music levels          house.music_levels
  the fixtures seam         house_fixtures (its own house.current_mode read)
  the status                house.status_dict

═══ IT NEVER WRITES HIS MODES ═══

`overlay()` returns a `model_copy`. `house_modes.json` is read and never
touched, so turning a season off restores his authored look exactly —
because nothing ever changed it. Everything else in this module is about
being careful with that promise:

  * `overlay()` NEVER RAISES. On any trouble it returns the authored mode
    unchanged, the same safe direction house.media_lighting() and
    house.house_enabled() take. `model_copy(update=...)` does not
    re-validate, so a malformed season could otherwise produce a broken
    HouseMode; validation therefore belongs on the season's WRITE
    (spectra/api/house.py's validate_season), never here.
  * A mode the season does not name comes back untouched, by identity.
  * `music`, `music_hue`, `ha_aliases`, `id`, `name` and `transitions` are
    never in the update dict at all (season.FORBIDDEN_KEYS).

═══ THE BOUNDARY ═══

`stamp()` is the key house._tick_locked compares to decide a re-enter is
owed, beside the `updated_ms` comparison it already makes for his own
edits. It is MODE-AWARE: it names the season's effect on THIS mode, so a
flip of a season that does not touch the showing mode is not a change and
costs no glide. One flip is therefore exactly one `house._enter` — levels,
colour, scene, motion, Hue and caps moving together — over a glide number
he already tuned:

  a person's pick   mode.transitions.button_glide_s   (5 s live)
  the date clock    mode.transitions.clock_glide_s    (90 s live) — a date
                    change IS a clock change, exactly like 18:30

Two holds come free from where that comparison sits in `_tick_locked`: a
`music: "show"` mode that has handed the room to the music show returns
before it (so a season lands at the hand-out), and a layer that is off,
refused or on standby returns earlier still.

═══ QUIET MODES — THE SLEEP CLAUSE ═══

AGENTS.md: "No automated audio or light action while the house is asleep …
If you add a new automated path that can touch sound or light, it must
check that gate before acting, not after." An automatic date window is
exactly such a path, so `quiet_mode_reason()` is checked BEFORE the
boundary paints. It names, mechanically and with no mode names hardcoded,
the two shapes he gave the modes that run while the house sleeps or is
empty:

  * a mode that IGNORES music and whose flow is wholly static — nothing
    about it ever moves on its own. His Night light is that shape.
  * a mode that switches EVERYTHING off — it shows nothing to change. His
    Away is that shape.

While one of those is the effective mode the flip is recorded and nothing
is painted; the season's look lands at the next ordinary mode entry. The
seeded seasons overlay only Standard / Evening / Dim (the Admiral,
2026-12-01: "yes, as described"), so this is a fence around a future
season rather than a thing his house meets today — which is why it is
mechanical and not a name check.

═══ WHO PUT IT ON ═══

`set_season` records the source. A pick by a PERSON (or by Home Assistant)
is MANUAL: it holds until the DATE CLOCK's answer next CHANGES, exactly as
a manual mode pick holds until Home Assistant's lighting value changes.
`tick()` is what releases it. With `auto_enabled` off the clock never
speaks at all, so a manual pick simply stands until someone changes it.

HOME ASSISTANT CAN DRIVE A SEASON (the Admiral, 2026-12-01, on Winter: "use
home assistant"). Winter and Hanukkah ship with no windows, so the clock
never selects them; River's automation turns Winter on and off from the
weather with the same POST a person's press makes. See
spectra/api/house.py's own "FOR HOME ASSISTANT" block for the payload.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from spectra.models.house_mode import HouseMode
from spectra.models.season import FORBIDDEN_KEYS, ModeOverlay, Season, now_ms
from spectra.services import house_store, season_clock, seasons_store

logger = logging.getLogger(__name__)

#: `season_clock_answer` for "the clock said no season". Stored rather than
#: None so "a manual pick made while the clock said nothing" is a different,
#: recorded fact from "never recorded".
NO_SEASON = ""


# ── what is on ─────────────────────────────────────────────────────────────

def active_season() -> Optional[Season]:
    """The season that is on, or None. Never raises."""
    try:
        return seasons_store.get_season(house_store.state().season_id)
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: active season unreadable — reading as none")
        return None


def active_name() -> Optional[str]:
    season = active_season()
    return season.name if season is not None else None


# ── the overlay ────────────────────────────────────────────────────────────

def _merged_fixtures(mode: HouseMode, overlay: ModeOverlay) -> list:
    """His hooks with the season's merged in BY TARGET — the season wins
    for the targets it names, his others are left exactly as authored."""
    by_key = {(h.target.kind, h.target.id): h for h in mode.fixtures}
    for hook in overlay.fixtures:
        by_key[(hook.target.kind, hook.target.id)] = hook
    return list(by_key.values())


def _merged_hue(mode: HouseMode, overlay: ModeOverlay) -> list:
    """His Hue looks with the season's merged in BY AREA."""
    by_area = {lk.area: lk for lk in mode.hue}
    for look in overlay.hue:
        by_area[look.area] = look
    return list(by_area.values())


def _pool(mine: list, theirs: Optional[list], mix: str) -> Optional[list]:
    """His pool, the season's, or both. None means "leave his alone"."""
    if theirs is None:
        return None
    return list(mine) + list(theirs) if mix == "add" else list(theirs)


def build_overlay(mode: HouseMode, overlay: ModeOverlay) -> HouseMode:
    """His mode with one ModeOverlay laid over it. Pure; no store reads.

    The update dict can only ever carry `scenes`, `color_sets`, `fixtures`,
    `hue` and `flow` — season.FORBIDDEN_KEYS is never in it, which is what
    makes "a season cannot disarm the music show" structural rather than a
    rule someone has to remember."""
    update: dict = {}
    scenes = _pool(mode.scenes, overlay.scenes, overlay.mix)
    if scenes is not None:
        update["scenes"] = scenes
    cards = _pool(mode.color_sets, overlay.color_sets, overlay.mix)
    if cards is not None:
        update["color_sets"] = cards
    if overlay.fixtures:
        update["fixtures"] = _merged_fixtures(mode, overlay)
    if overlay.hue:
        update["hue"] = _merged_hue(mode, overlay)
    if overlay.flow is not None:
        patch = overlay.flow.patch()
        if patch:
            update["flow"] = mode.flow.model_copy(update=patch)
    assert not (set(update) & set(FORBIDDEN_KEYS)), "a season may not set these"
    return mode.model_copy(update=update) if update else mode


def overlay(mode: Optional[HouseMode]) -> Optional[HouseMode]:
    """THE ONE FUNCTION house.current_mode() calls.

    His authored mode with the active season's overlay for THAT MODE laid
    over a copy, or the mode exactly as given when no season is on, the
    season does not name it, or anything at all goes wrong. Never raises
    and never mutates."""
    if mode is None:
        return None
    try:
        season = active_season()
        if season is None:
            return mode
        per_mode = season.overlay_for(mode.name)
        if per_mode is None or per_mode.is_empty:
            return mode
        return build_overlay(mode, per_mode)
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: overlay failed — resting on his own mode")
        return mode


def overlaid_mode_names() -> list[str]:
    """The mode names the active season actually changes — what the status
    and the House page report, so "Christmas is on" always says which modes
    it is on."""
    season = active_season()
    if season is None:
        return []
    return [name for name, ov in season.modes.items() if not ov.is_empty]


# ── the boundary ───────────────────────────────────────────────────────────

def stamp(mode: Optional[HouseMode] = None) -> str:
    """The key house._tick_locked compares to decide a season flip is owed.

    MODE-AWARE: it names the active season's effect on THIS mode, so a
    season that does not touch the showing mode is not a change and the
    room spends no glide on it. Empty string means "no season is affecting
    this mode", which is also what it answers when anything is unreadable —
    the safe direction, since a stamp that cannot be read must not look
    like a flip."""
    try:
        season = active_season()
        if season is None:
            return ""
        if mode is None:
            return f"{season.id}:{season.updated_ms}"
        per_mode = season.overlay_for(mode.name)
        if per_mode is None or per_mode.is_empty:
            return ""
        return f"{season.id}:{season.updated_ms}"
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: stamp unreadable — reading as no season")
        return ""


def quiet_mode_reason(mode: Optional[HouseMode]) -> Optional[str]:
    """Why a season flip must not PAINT this mode right now, or None — THE
    SLEEP CLAUSE (this module's docstring).

    Mechanical, with no mode names hardcoded:
      * a mode that ignores music and whose flow is wholly static is one he
        deliberately made quiet (his Night light);
      * a mode that switches everything off shows nothing to change (his
        Away).
    Either way the flip is recorded and the look lands at the next ordinary
    mode entry. Never raises: an unreadable mode holds nothing back, which
    leaves the boundary behaving exactly as it would with no clause at all."""
    if mode is None:
        return None
    try:
        flow = mode.flow
        static = (flow.scene_every_min <= 0 and flow.journey_deg_per_min <= 0
                  and (flow.colour_change != "reroll" or flow.reroll_every_min <= 0))
        if mode.music == "ignore" and static:
            return (f"{mode.name} ignores music and never changes on its own — "
                    f"the season lands at the next mode change")
        hooks = mode.fixtures
        if hooks and all(h.off for h in hooks):
            return (f"{mode.name} switches every fixture off — the season lands "
                    f"at the next mode change")
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: quiet-mode check failed — not holding back")
    return None


def boundary_glide_s(mode: HouseMode) -> float:
    """The glide one season flip lands over: a press takes the mode's own
    button glide, the DATE CLOCK takes its clock glide, because a date
    change is a clock change exactly like 18:30."""
    try:
        by_clock = (house_store.state().season_source or "") == "auto"
    except Exception:                                    # noqa: BLE001
        by_clock = False
    t = mode.transitions
    return float(t.clock_glide_s if by_clock else t.button_glide_s)


# ── turning one on and off ─────────────────────────────────────────────────

def _clock_answer(day: Optional[date] = None) -> Optional[str]:
    """What the DATE CLOCK says right now: a Season.id, NO_SEASON for "no
    season", or None when the clock is switched off. Never raises."""
    try:
        if not seasons_store.auto_enabled():
            return None
        hit = season_clock.pick(seasons_store.list_seasons(),
                                day or season_clock.today_house())
        return hit[0].id if hit is not None else NO_SEASON
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: date clock unreadable — reading as off")
        return None


def clock_season(day: Optional[date] = None) -> Optional[Season]:
    """The season the date clock would select, whatever is actually on —
    what the status shows beside a manual pick so the two are never
    confused."""
    answer = _clock_answer(day)
    if not answer:
        return None
    return seasons_store.get_season(answer)


def _apply(season_id: Optional[str], *, source: str, manual: bool,
           clock_answer: Optional[str]) -> dict:
    """Record which season is on. Writes the house's runtime state only —
    it never takes or releases the room, never writes a mode, and never
    writes his season library."""
    st = house_store.state()
    before = st.season_id
    if before == season_id:
        # Idempotent, so Home Assistant may re-send the same word as a
        # heartbeat; the provenance of a repeat is still worth keeping.
        st.season_source = source or st.season_source
        st.season_manual = manual
        if clock_answer is not None:
            st.season_clock_answer = clock_answer
        house_store.save_state()
        return {"status": "unchanged", "season_id": season_id}
    st.season_id = season_id
    st.season_source = source
    st.season_since_ms = now_ms()
    st.season_manual = manual
    st.season_clock_answer = clock_answer
    house_store.save_state()
    return {"status": "applied", "season_id": season_id, "before": before}


#: The EXPLICIT off-words a person or Home Assistant may send. Deliberately
#: NOT "" — a missing or blank `season` is not a request to clear, it is no
#: request at all (a templated value that rendered empty, say), and must
#: never be read as one.
OFF_WORDS = ("none", "off", "clear")


async def set_season(*, season: Optional[str] = None, clear: bool = False,
                     source: str = "spectra") -> dict:
    """Put a season on, or take it off — a PERSON's act (or Home
    Assistant's), so it is MANUAL and holds until the date clock's answer
    next changes. Always returns a status word; an unknown name answers
    "unknown_season" rather than guessing, and a missing or blank name with
    `clear` not set answers "no_season_given" rather than silently taking
    the house out of its season."""
    given = (season or "").strip().lower()
    if clear or given in OFF_WORDS:
        res = _apply(None, source=source, manual=True,
                     clock_answer=_clock_answer() or NO_SEASON)
        res["season"] = None
    elif not given:
        return {"status": "no_season_given",
                "reason": "no season name was given, and clear was not set "
                          "— nothing changed"}
    else:
        hit = seasons_store.find_season(season or "")
        if hit is None:
            return {"status": "unknown_season",
                    "reason": f"no season called {season!r}",
                    "known_seasons": [s.name for s in seasons_store.list_seasons()]}
        res = _apply(hit.id, source=source, manual=True,
                     clock_answer=_clock_answer() or NO_SEASON)
        res["season"] = hit.name
    await _reapply_house()
    res["seasons"] = status()
    return res


async def set_auto_enabled(on: bool) -> dict:
    """THE DATE CLOCK's switch. Flipping it ON lets this tick's clock answer
    stand at once; flipping it OFF leaves whatever is on exactly where it
    is, because the last thing a switch labelled "automatic dates" should do
    is change the room."""
    before = seasons_store.auto_enabled()
    now = seasons_store.set_auto_enabled(on)
    if before != now and now:
        await tick()
    await _reapply_house()
    return {"status": "unchanged" if before == now else "applied",
            "auto_enabled": now, "seasons": status()}


async def _reapply_house() -> None:
    """Let the house layer notice. house.tick() is idempotent and is what
    every other "a setting changed" path here calls; a failure is logged
    and never raised, because the season record is already durable."""
    try:
        from spectra.services import house
        await house.tick()
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: house tick after a season change failed")


async def tick() -> dict:
    """THE DATE CLOCK, one pass. Called from house.tick()'s own supervisor,
    so it runs on the house's cadence and needs no second task.

    With the clock off, nothing here changes anything. With it on:
      * a season selected by the clock is applied (source "auto");
      * a MANUAL pick is left alone until the clock's answer DIFFERS from
        the answer recorded when that pick was made, which is the same rule
        a manual MODE pick follows against Home Assistant's value.
    Never raises."""
    try:
        answer = _clock_answer()
        if answer is None:
            return {"status": "clock_off"}
        st = house_store.state()
        if st.season_manual:
            if (st.season_clock_answer or NO_SEASON) == answer:
                return {"status": "held_manual", "clock_answer": answer or None}
            # The clock has moved on: his pick is released and the dates
            # govern again, exactly as a clock mode change releases a manual
            # mode pick.
            logger.info("seasons: the date clock moved on from %r — releasing "
                        "the manual pick", st.season_clock_answer)
        target = answer or None
        if st.season_id == target and not st.season_manual:
            return {"status": "unchanged", "clock_answer": answer or None}
        res = _apply(target, source="auto", manual=False, clock_answer=answer)
        res["clock_answer"] = answer or None
        return res
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: date clock pass failed")
        return {"status": "error"}


# ── what other modules read ────────────────────────────────────────────────

def status(day: Optional[date] = None) -> dict:
    """The `season` key on the house status — what the Mode chip, the House
    page and Home Assistant all read. Never raises."""
    out: dict = {
        "season": None, "source": None, "since_ms": None, "manual": False,
        "auto_enabled": True, "clock_season": None, "window": None,
        "next_change": None, "next_change_season": None,
        "overlaid_modes": [], "count": 0,
    }
    try:
        day = day or season_clock.today_house()
        seasons = seasons_store.list_seasons()
        out["count"] = len(seasons)
        out["auto_enabled"] = seasons_store.auto_enabled()
        st = house_store.state()
        season = seasons_store.get_season(st.season_id)
        if season is not None:
            out["season"] = {"id": season.id, "name": season.name}
            out["source"] = st.season_source or None
            out["since_ms"] = st.season_since_ms
            out["manual"] = bool(st.season_manual)
            out["overlaid_modes"] = overlaid_mode_names()
            span = season_clock.active_window(season, day)
            if span is not None:
                out["window"] = (f"{span[0].strftime('%-d %b')} → "
                                 f"{span[1].strftime('%-d %b')}")
            elif season.windows:
                out["window"] = season_clock.window_words(season.windows[0], day)
            elif not season.auto:
                out["window"] = "no dates — turned on by hand or by Home Assistant"
        if out["auto_enabled"]:
            hit = season_clock.pick(seasons, day)
            out["clock_season"] = hit[0].name if hit is not None else None
            nxt = season_clock.next_change(seasons, day)
            if nxt is not None:
                out["next_change"] = nxt[0].isoformat()
                out["next_change_season"] = nxt[1]
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: status failed")
    return out


def summary(day: Optional[date] = None) -> list[dict]:
    """Every season with the dates it resolves to — the House page's list
    and Sonic's `list_seasons`."""
    day = day or season_clock.today_house()
    try:
        active_id = house_store.state().season_id
    except Exception:                                    # noqa: BLE001
        active_id = None
    out = []
    for season in seasons_store.list_seasons():
        span = season_clock.active_window(season, day)
        out.append({
            "id": season.id, "name": season.name, "notes": season.notes,
            "auto": season.auto, "priority": season.priority,
            "active": season.id == active_id,
            "in_window": span is not None,
            "windows": [season_clock.window_words(w, day) for w in season.windows],
            "modes": sorted(name for name, ov in season.modes.items()
                            if not ov.is_empty),
        })
    return out
