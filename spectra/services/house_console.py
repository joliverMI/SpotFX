"""SONIC'S HOUSE LIGHTING AUTHORITY (spectra/services/house.py; plan
/home/javi/fleet-spotfx/data/standard-lighting-plan/report.md §3.2: "every
field also reachable through Sonic — 'make Evening's crystal 10%'").

IN SCOPE: reading what the house is doing; listing the modes; switching to a
mode (or clearing it) — a person's pick, so it holds until Home Assistant's
word next changes, exactly like a press on the House page; creating a
brand-new mode by name (fresh id, a name clash REJECTED, never overwritten —
the Light Show console's own rule); and editing a mode's fields one at a
time: a named setting, one fixture setting (level / motion / frame-rate cap
/ off), one Hue area's look, or the scene / colour pools. Widened
2026-10-06 (the Sonic coverage audit build) to HOUSE-WIDE settings, not
just one mode's: reading every `HouseSettings` field, turning the
cutover switch on or off, and editing the energy block (resting fps,
park_idle, send_on_change, keepalive_s, audio_pause_after_s) or
Serenity's voice-state colours — see the "HOUSE-WIDE SETTINGS" comment
below for the mechanism.

WIDENED AGAIN 2026-12-01 TO HOUSE SEASONS (spectra/services/seasons.py's
dated overlays — the Admiral asked for the feature and for the date clock to
be "On by default. Toggleable in settings."): reading the seasons and which
is on, turning one on or off, switching the date clock, creating a season by
name, and editing one season's overlay on one mode — its scene or colour
pool, and one fixture setting. A season never changes WHICH mode is set and
can never reach `music`/`music_hue`/`ha_aliases`/`transitions`
(spectra/models/season.py's FORBIDDEN_KEYS), so widening Sonic here cannot
widen it into the music show.

EXCLUDED, BY NAME: deleting a mode (an irreversible act on his authored
library — the House page's button, his press); DELETING A SEASON, for
exactly the same reason, and the same button; a season's DATE WINDOWS (the
anchors are a small structured language, not a sentence — the page and
scripts/seed_seasons.py author them, and getting one wrong by voice would
move his whole house on the wrong day); taking or releasing the room
(no domain here has that authority; settings_agent.py's boundary argument);
anything that writes Home Assistant (River's side of the seam);
`hue_excluded_lights` (a safety fence around bulbs outside the room) and
the seam-wiring fields (`tv_strips`/`voice_fixtures`, set once at cutover
with River) — readable, never writable, from here. A WLED's master
brightness is no Spectra setting at all (Home Assistant's, 2026-10-12).

NAMES ARE NEVER GUESSED. A mode, scene, colour set, category, fixture or Hue
area named by a person resolves only on an exact id or case-insensitive
name; anything else is REJECTED with the closest spellings
(difflib.get_close_matches), the show console's own rule. Every write reply
carries a `summary` sentence saying plainly what changed.

EVERY EDIT GOES THROUGH THE MODEL'S OWN VALIDATION (HouseMode(**...)) and
house_store.put_mode — the same save the House page's POST makes — so a
Sonic edit can never be a shape the page could not have saved.

ON THE NEW SYSTEM every operation here goes to the house program instead
(spectra/services/house_program_console.py, same names and arguments),
because house lighting is then the program's: `_by_system` below picks
the side on each call from the ownership record
(spectra/services/light_system.py).
"""
from __future__ import annotations

import dataclasses
import difflib
import functools
from typing import Any, Optional

from pydantic import ValidationError

from spectra.models.house_mode import (VOICE_STATES, ColorPick, FixtureHook, HouseMode,
                                       HouseTarget, HueLook, ScenePick)
from spectra.services import house, house_store
from spectra.services.sonic_ops import SonicOperation

MUSIC_CHOICES = ("show", "calm", "ignore")
MUSIC_HUE_CHOICES = ("hold", "join", "room")
TARGET_KIND_CHOICES = ("everything", "category", "fixture")
HUE_LOOK_CHOICES = ("hold", "off", "show", "remove")
POOL_CHOICES = ("scenes", "color_sets")
#: A season's pool semantics (spectra/models/season.py's PoolMix).
POOL_MIX_CHOICES = ("replace", "add")
#: set_house_energy's own keys — resting_fps is keyed further by a
#: category/fixture `target` (see that op's own docstring); the other four
#: are plain HouseEnergy scalars.
ENERGY_KEYS = ("resting_fps", "park_idle", "send_on_change", "keepalive_s",
              "audio_pause_after_s")
#: flow.colour_change's two values (spectra/models/house_mode.py's
#: ColourChange) - the model refuses anything else.
COLOUR_CHANGE_CHOICES = ("drift", "reroll")

#: key -> (dotted path in HouseMode, kind). Bounds come from the model.
MODE_SETTINGS: dict[str, tuple[str, str]] = {
    "name": ("name", "text"),
    "notes": ("notes", "text"),
    "ha_aliases": ("ha_aliases", "list"),
    "music": ("music", "enum"),
    "music_hue": ("music_hue", "enum"),
    "scene_every_min": ("flow.scene_every_min", "number"),
    "journey_deg_per_min": ("flow.journey_deg_per_min", "number"),
    "colour_change": ("flow.colour_change", "enum"),
    "reroll_every_min": ("flow.reroll_every_min", "number"),
    "reroll_fade_s": ("flow.reroll_fade_s", "number"),
    "intensity": ("flow.intensity", "number"),
    "clock_glide_s": ("transitions.clock_glide_s", "number"),
    "button_glide_s": ("transitions.button_glide_s", "number"),
    "music_debounce_s": ("transitions.music_debounce_s", "number"),
    "music_return_glide_s": ("transitions.music_return_glide_s", "number"),
}


def _close(name: str, candidates: list[str]) -> list[str]:
    return difflib.get_close_matches(name or "", candidates, n=3, cutoff=0.4)


def _reject(reason: str, **extra) -> dict:
    return {"status": "rejected", "reason": reason, **extra}


def _resolve_mode(name_or_id: str):
    m = house_store.find_mode(name_or_id or "")
    if m is not None:
        return m, None
    names = [x.name for x in house_store.list_modes()]
    return None, _reject(f"no house mode called {name_or_id!r}",
                         close_matches=_close(name_or_id, names), known_modes=names)


def _by_name(items: list[tuple[str, str]], wanted: str, what: str):
    """items: (id, name). Exact id, then case-insensitive name."""
    hit = next((i for i, _n in items if i == wanted), None)
    if hit is not None:
        return hit, None
    low = (wanted or "").strip().lower()
    hit = next((i for i, n in items if (n or "").strip().lower() == low), None)
    if hit is not None:
        return hit, None
    names = [n for _i, n in items]
    return None, _reject(f"no {what} called {wanted!r}",
                         close_matches=_close(wanted, names))


def _save(mode: HouseMode, data: dict) -> tuple[Optional[HouseMode], Optional[dict]]:
    try:
        new = HouseMode(**data)
    except ValidationError as exc:
        return None, _reject("; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                                       for e in exc.errors()))
    try:
        return house_store.put_mode(new), None
    except house_store.ModeConflict as exc:
        return None, _reject(str(exc))


def _summary_of(m: HouseMode) -> dict:
    from spectra.services import color_sets, scene_store
    scenes = []
    for p in m.scenes:
        s = scene_store.get_by_id(p.scene_id)
        scenes.append({"name": s.name if s else p.scene_id, "weight": p.weight})
    cards = []
    for p in m.color_sets:
        c = color_sets.get_by_id(p.card_id)
        cards.append({"name": c.name if c else p.card_id, "weight": p.weight})
    return {"id": m.id, "name": m.name, "ha_aliases": m.ha_aliases,
            "scenes": scenes, "color_sets": cards,
            "flow": m.flow.model_dump(), "transitions": m.transitions.model_dump(),
            "fixtures": [h.model_dump() for h in m.fixtures],
            "hue": [lk.model_dump() for lk in m.hue],
            "music": m.music, "music_hue": m.music_hue}


def _edit_hooks(hooks: list[dict], target: HouseTarget, remove: bool, **fields: Any):
    """One target's fixture setting in `hooks`, changed in place: only the
    fields given change, or `remove` drops it. (hooks, the setting's words)
    — (None, None) when there is no setting to remove."""
    key = target.model_dump()
    idx = next((i for i, h in enumerate(hooks) if h["target"] == key), None)
    if remove:
        if idx is None:
            return None, None
        hooks.pop(idx)
        return hooks, None
    hook = hooks[idx] if idx is not None else FixtureHook(target=target).model_dump()
    for field_name, v in fields.items():
        if v is not None:
            hook[field_name] = v
    if idx is None:
        hooks.append(hook)
    else:
        hooks[idx] = hook
    bits = [f"{k} {hook[k]}" for k in ("level", "motion", "fps", "music_level")
            if hook.get(k) is not None]
    if hook.get("off"):
        bits.append("off")
    return hooks, ", ".join(bits) or "nothing set"


def _picks(pool: str, items: list[tuple[str, str]], names: list[str],
           weights: Optional[list[float]], what: str):
    """A scene or colour pool from exact names: (picks, None) or (None, rejection)."""
    picks = []
    for i, n in enumerate(names or []):
        hit, err = _by_name(items, n, what)
        if err:
            return None, err
        w = float(weights[i]) if weights is not None else 1.0
        picks.append(ScenePick(scene_id=hit, weight=w).model_dump() if pool == "scenes"
                     else ColorPick(card_id=hit, weight=w).model_dump())
    return picks, None


# ── handlers ───────────────────────────────────────────────────────────────

def _op_house_status() -> dict:
    return house.status_dict()


def _op_list_house_modes() -> dict:
    return {"modes": [_summary_of(m) for m in house_store.list_modes()],
            "current": (house.current_mode().name if house.current_mode() else None)}


async def _op_set_house_mode(mode: str) -> dict:
    if (mode or "").strip().lower() in ("", "none", "off", "clear"):
        res = await house.set_mode(clear=True, source="sonic")
        return {"status": "applied", "lighting": res["lighting"],
                "summary": "cleared the house mode — it holds until Home "
                           "Assistant's lighting mode next changes"}
    target, err = _resolve_mode(mode)
    if err:
        return err
    res = await house.set_mode(mode=target.id, source="sonic")
    word = "already in" if res["status"] == "unchanged" else "switched to"
    return {"status": "applied", "lighting": res["lighting"],
            "summary": f"{word} {target.name} — it holds until Home Assistant's "
                       f"lighting mode next changes"}


def _op_create_house_mode(name: str, ha_aliases: Optional[list[str]] = None) -> dict:
    try:
        new = HouseMode(name=name, ha_aliases=list(ha_aliases or []))
    except ValidationError as exc:
        return _reject(str(exc.errors()[0]["msg"]))
    try:
        saved = house_store.put_mode(new)
    except house_store.ModeConflict as exc:
        return _reject(str(exc))
    return {"status": "applied", "mode_id": saved.id,
            "summary": f"created the house mode {saved.name!r} (empty — add "
                       f"scenes, colours and fixture settings to give it a look)"}


async def _after_edit(saved: HouseMode) -> None:
    live_mode = house.current_mode()     # the media centre's, when one is on
    if saved.id in (house_store.state().mode_id,
                    live_mode.id if live_mode is not None else None):
        await house.tick()


async def _op_set_house_mode_setting(mode: str, key: str, value: Any) -> dict:
    target, err = _resolve_mode(mode)
    if err:
        return err
    if key not in MODE_SETTINGS:
        return _reject(f"{key!r} is not a house-mode setting",
                       known_settings=sorted(MODE_SETTINGS))
    path, _kind = MODE_SETTINGS[key]
    data = target.model_dump()
    node = data
    parts = path.split(".")
    for p in parts[:-1]:
        node = node[p]
    before = node[parts[-1]]
    node[parts[-1]] = value
    saved, err = _save(target, data)
    if err:
        return err
    await _after_edit(saved)
    return {"status": "applied", "before": before, "after": value,
            "summary": f"{saved.name}: {key} {before!r} → {value!r}"}


def _resolve_target(kind: str, name: Optional[str]):
    if kind == "everything":
        return HouseTarget(kind="everything"), None
    if not name:
        return None, _reject(f"a {kind} target needs a name")
    if kind == "category":
        from fx import device_model
        cats = [c.get("name") for c in device_model.list_categories() if isinstance(c, dict)]
        hit, err = _by_name([(c, c) for c in cats], name, "category")
        return (HouseTarget(kind="category", id=hit), None) if hit else (None, err)
    from spectra.services import show_output
    targets = show_output.list_targets()
    if not targets.get("live"):
        return None, _reject("the live room is down, so a fixture name cannot be "
                             "checked — use a category, or try when Disco Lights holds the room")
    hit, err = _by_name([(f["id"], f["name"]) for f in targets["fixtures"]], name, "fixture")
    return (HouseTarget(kind="fixture", id=hit), None) if hit else (None, err)


async def _op_set_house_fixture(mode: str, target_kind: str = "everything",
                                target_name: Optional[str] = None,
                                level: Optional[float] = None,
                                motion: Optional[float] = None,
                                fps: Optional[int] = None, off: Optional[bool] = None,
                                music_level: Optional[float] = None,
                                remove: bool = False) -> dict:
    m, err = _resolve_mode(mode)
    if err:
        return err
    target, err = _resolve_target(target_kind, target_name)
    if err:
        return err
    hooks, held = _edit_hooks([h.model_dump() for h in m.fixtures], target, remove,
                              level=level, motion=motion, fps=fps, off=off,
                              music_level=music_level)
    label = target.id or "everything"
    if hooks is None:
        return _reject(f"{m.name} has no fixture setting for {label}")
    summary = (f"{m.name}: removed the fixture setting for {label}" if remove
               else f"{m.name}: {label} — {held}")
    data = m.model_dump()
    data["fixtures"] = hooks
    saved, err = _save(m, data)
    if err:
        return err
    await _after_edit(saved)
    return {"status": "applied", "summary": summary}


async def _resolve_area(area: str):
    if (area or "").strip().lower() in ("*", "every", "all", "everything", "every area"):
        return "*", None
    from spectra.services import ambient
    groups = await ambient.list_groups()
    if not groups:
        return None, _reject("no live Hue area to check that name against — use '*' "
                             "for every area, or try when Disco Lights holds the room")
    return _by_name([(g["id"], g["name"]) for g in groups], area, "Hue area")


async def _op_set_house_hue(mode: str, area: str = "*", look: str = "hold",
                            kelvin: Optional[int] = None, color: Optional[str] = None,
                            brightness: Optional[float] = None) -> dict:
    m, err = _resolve_mode(mode)
    if err:
        return err
    area_id, err = await _resolve_area(area)
    if err:
        return err
    looks = [lk.model_dump() for lk in m.hue if lk.area != area_id]
    if look == "remove":
        summary = f"{m.name}: Hue area {area_id} no longer has a look"
    else:
        entry = {"area": area_id, "look": look, "kelvin": kelvin, "color": color,
                 "brightness": brightness if brightness is not None else 100.0}
        try:
            HueLook(**entry)
        except ValidationError as exc:
            return _reject(exc.errors()[0]["msg"])
        looks.append(entry)
        what = (f"{kelvin} K" if kelvin else color or look)
        summary = f"{m.name}: Hue area {area_id} — {look} {what} at {entry['brightness']:g}%"
    data = m.model_dump()
    data["hue"] = looks
    saved, err = _save(m, data)
    if err:
        return err
    await _after_edit(saved)
    return {"status": "applied", "summary": summary}


async def _op_set_house_mode_pool(mode: str, pool: str, names: list[str],
                                  weights: Optional[list[float]] = None) -> dict:
    from spectra.services import color_sets, scene_store
    m, err = _resolve_mode(mode)
    if err:
        return err
    if pool not in POOL_CHOICES:
        return _reject(f"pool must be one of {list(POOL_CHOICES)}")
    if weights is not None and len(weights) != len(names):
        return _reject("give one weight per name, or none")
    if pool == "scenes":
        items = [(s.id, s.name) for s in scene_store.list_all()]
        what = "scene"
    else:
        items = [(c.id, c.name) for c in color_sets.list_all()]
        what = "colour set or group"
    picks, err = _picks(pool, items, names, weights, what)
    if err:
        return err
    data = m.model_dump()
    data[pool] = picks
    saved, err = _save(m, data)
    if err:
        return err
    await _after_edit(saved)
    label = "scenes" if pool == "scenes" else "colours"
    return {"status": "applied",
            "summary": f"{m.name}: {label} — " + (", ".join(names) or "none")}


# ═══ HOUSE SEASONS (2026-12-01) — the dated overlay. Every write goes
# through the season model's own validation and seasons_store.put_season,
# the same save the Seasons tab's POST makes, so a Sonic edit can never be
# a shape the page could not have saved. ══════════════════════════════════

def _resolve_season(name_or_id: str):
    from spectra.services import seasons_store
    hit = seasons_store.find_season(name_or_id or "")
    if hit is not None:
        return hit, None
    names = [x.name for x in seasons_store.list_seasons()]
    return None, _reject(f"no season called {name_or_id!r}",
                         close_matches=_close(name_or_id, names),
                         known_seasons=names)


def _season_mode_key(data: dict, mode_name: str) -> str:
    """The existing key in a season's `modes` dict for `mode_name`, matched
    case-insensitively the way Season.overlay_for and the model's own
    `_mode_names` validator already do, or `mode_name` itself when the
    season does not yet have one for it — so an edit updates the key that
    is already there instead of adding a second, differently-cased one
    that `_mode_names`'s uniqueness check would then refuse."""
    low = mode_name.strip().lower()
    for key in data.get("modes") or {}:
        if key.strip().lower() == low:
            return key
    return mode_name


def _save_season(season, data: dict):
    """One season through its own model and store — the page's own save."""
    from spectra.models.season import Season
    from spectra.services import seasons_store
    try:
        new = Season(**data)
    except ValidationError as exc:
        return None, _reject("; ".join(
            f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()))
    try:
        return seasons_store.put_season(new), None
    except seasons_store.SeasonConflict as exc:
        return None, _reject(str(exc))


async def _after_season_edit(saved) -> None:
    if saved.id == house_store.state().season_id:
        await house.tick()


def _op_list_seasons() -> dict:
    from spectra.services import seasons, seasons_store
    return {"seasons": seasons.summary(),
            "season_now": seasons.status(),
            "dates_enabled": seasons_store.auto_enabled()}


async def _op_set_season(season: str) -> dict:
    from spectra.services import seasons
    if (season or "").strip().lower() in ("", "none", "off", "clear"):
        res = await seasons.set_season(clear=True, source="sonic")
        return {"status": "applied", "seasons": res["seasons"],
                "summary": "took the house out of its season — the modes are "
                           "back to exactly what you authored"}
    target, err = _resolve_season(season)
    if err:
        return err
    res = await seasons.set_season(season=target.id, source="sonic")
    word = "already in" if res["status"] == "unchanged" else "put the house in"
    modes = ", ".join(seasons.overlaid_mode_names()) or "no modes"
    return {"status": "applied", "seasons": res["seasons"],
            "summary": f"{word} {target.name} — it changes {modes}"}


async def _op_set_season_dates_enabled(on: bool) -> dict:
    from spectra.services import seasons
    res = await seasons.set_auto_enabled(on)
    now = res["seasons"]
    where = (f"; today the dates say {now['clock_season']}"
             if on and now.get("clock_season") else "")
    return {"status": "applied", "seasons": now,
            "summary": f"the season dates are now "
                       f"{'on' if res['auto_enabled'] else 'off'}{where}"}


def _op_create_season(name: str, notes: str = "") -> dict:
    from spectra.models.season import Season
    from spectra.services import seasons_store
    try:
        new = Season(name=name, notes=notes)
    except ValidationError as exc:
        return _reject(str(exc.errors()[0]["msg"]))
    try:
        saved = seasons_store.put_season(new)
    except seasons_store.SeasonConflict as exc:
        return _reject(str(exc))
    return {"status": "applied", "season_id": saved.id,
            "summary": f"created the season {saved.name!r} — empty, and with no "
                       f"dates, so nothing happens until you give it a scene or "
                       f"colour pool on a mode"}


async def _op_set_season_pool(season: str, mode: str, pool: str, names: list[str],
                              weights: Optional[list[float]] = None,
                              mix: Optional[str] = None) -> dict:
    from spectra.models.season import ModeOverlay
    from spectra.services import color_sets, scene_store
    target, err = _resolve_season(season)
    if err:
        return err
    m, err = _resolve_mode(mode)
    if err:
        return err
    if pool not in POOL_CHOICES:
        return _reject(f"pool must be one of {list(POOL_CHOICES)}")
    if mix is not None and mix not in POOL_MIX_CHOICES:
        return _reject(f"mix must be one of {list(POOL_MIX_CHOICES)}")
    if weights is not None and len(weights) != len(names):
        return _reject("give one weight per name, or none")
    if pool == "scenes":
        items = [(x.id, x.name) for x in scene_store.list_all()]
        what = "scene"
    else:
        items = [(c.id, c.name) for c in color_sets.list_all()]
        what = "colour set or group"
    picks, err = _picks(pool, items, names, weights, what)
    if err:
        return err
    data = target.model_dump()
    key = _season_mode_key(data, m.name)
    overlay = data["modes"].get(key) or ModeOverlay().model_dump()
    # An empty list means "stop overlaying this pool", which is a different
    # thing from replacing it with nothing: None hands the pool back to him.
    overlay[pool] = picks or None
    if mix is not None:
        overlay["mix"] = mix
    data["modes"][key] = overlay
    saved, err = _save_season(target, data)
    if err:
        return err
    await _after_season_edit(saved)
    label = "scenes" if pool == "scenes" else "colours"
    effective_mix = overlay.get("mix") or "replace"
    if not picks:
        return {"status": "applied",
                "summary": f"{saved.name} on {m.name}: {label} back to the "
                           f"mode's own"}
    return {"status": "applied",
            "summary": f"{saved.name} on {m.name}: {label} {effective_mix} — "
                       + ", ".join(names)}


async def _op_set_season_fixture(season: str, mode: str,
                                 target_kind: str = "everything",
                                 target_name: Optional[str] = None,
                                 level: Optional[float] = None,
                                 motion: Optional[float] = None,
                                 fps: Optional[int] = None,
                                 off: Optional[bool] = None,
                                 music_level: Optional[float] = None,
                                 remove: bool = False) -> dict:
    from spectra.models.season import ModeOverlay
    target, err = _resolve_season(season)
    if err:
        return err
    m, err = _resolve_mode(mode)
    if err:
        return err
    hook_target, err = _resolve_target(target_kind, target_name)
    if err:
        return err
    data = target.model_dump()
    mode_key = _season_mode_key(data, m.name)
    overlay = data["modes"].get(mode_key) or ModeOverlay().model_dump()
    hooks, held = _edit_hooks(list(overlay.get("fixtures") or []), hook_target, remove,
                              level=level, motion=motion, fps=fps, off=off,
                              music_level=music_level)
    label = hook_target.id or "everything"
    if hooks is None:
        return _reject(f"{target.name} has no fixture setting for {label} "
                       f"on {m.name}")
    summary = (f"{target.name} on {m.name}: removed the fixture setting for "
               f"{label} — it goes back to the mode's own" if remove
               else f"{target.name} on {m.name}: {label} — {held}")
    overlay["fixtures"] = hooks
    data["modes"][mode_key] = overlay
    saved, err = _save_season(target, data)
    if err:
        return err
    await _after_season_edit(saved)
    return {"status": "applied", "summary": summary}


# ═══ HOUSE-WIDE SETTINGS (Sonic coverage audit build, 2026-10-06) — read
# all of HouseSettings, and change the cutover switch, the energy knobs,
# and Serenity's voice-state colours. Deliberately NOT here, by name,
# same reasoning as force_scene_*/force_color_* staying out of the room
# settings registry plus its own safety note (docs/agents/house-lighting.md's
# "SONIC REACH WIDENED TO HOUSE-WIDE SETTINGS" section, "What should
# stay off-limits to Sonic" table): hue_excluded_lights — the Hue bulbs a
# mode never touches — a dropped name here could light or switch off a
# bulb nobody meant to touch; the list is empty by default (every bulb,
# Loft Ceiling Uplight and the three Ledge lights included, is an
# ordinary house-mode bulb) — tv_strips/voice_fixtures — seam wiring set
# once at cutover with River, not a standing setting. (own_brightness/
# owned_brightness were retired 2026-10-12: a WLED's master brightness is
# Home Assistant's.) All three stay READABLE via get_house_settings; none
# is writable from here. enabled is BOTH directions (his ruling,
# 2026-10-06: "both on and off") — unlike the audit's own cautious
# default, which only proposed "off". ═══════════════════════════════════

def _op_get_house_settings() -> dict:
    return {"settings": house_store.load_library().settings.model_dump()}


async def _op_set_house_lighting_enabled(on: bool) -> dict:
    try:
        result = await house.apply_settings_patch({"enabled": on})
    except ValueError as exc:
        return _reject(str(exc))
    out = {"status": "applied", "settings": result["settings"],
          "summary": f"house lighting is now {'on' if on else 'off'}"}
    if "lighting" in result:
        out["lighting"] = result["lighting"]
    return out


async def _op_set_house_energy(key: str, value: Any = None,
                               target: Optional[str] = None) -> dict:
    if key not in ENERGY_KEYS:
        return _reject(f"{key!r} is not a house energy setting", known_settings=list(ENERGY_KEYS))
    if key == "resting_fps":
        if not target:
            return _reject("resting_fps needs a target — a category or fixture name, "
                           "or null value to remove one")
        patch = {"resting_fps": {target: value}}
    else:
        patch = {key: value}
    try:
        result = await house.apply_settings_patch({"energy": patch})
    except ValueError as exc:
        return _reject(str(exc))
    saved_energy = result["settings"]["energy"]
    if key == "resting_fps":
        summary = (f"removed the resting frame-rate cap for {target}" if value is None
                  else f"set the resting frame-rate cap for {target} to {value} fps")
    else:
        summary = f"house energy: {key} = {value!r}"
    out = {"status": "applied", "energy": saved_energy, "summary": summary}
    if "lighting" in result:
        out["lighting"] = result["lighting"]
    return out


async def _op_set_house_voice_look(state: str, color: Optional[str] = None,
                                   level: Optional[float] = None) -> dict:
    if state not in VOICE_STATES:
        return _reject(f"{state!r} is not a voice state", known_states=list(VOICE_STATES))
    if color is None and level is None:
        return _reject("give a colour, a level, or both")
    patch: dict[str, Any] = {}
    if color is not None:
        patch["color"] = color
    if level is not None:
        patch["level"] = level
    try:
        result = await house.apply_settings_patch({"voice_looks": {state: patch}})
    except ValueError as exc:
        return _reject(str(exc))
    saved_look = result["settings"]["voice_looks"][state]
    bits = []
    if color is not None:
        bits.append(f"colour {color}")
    if level is not None:
        bits.append(f"level {level:g}%")
    out = {"status": "applied", "voice_look": saved_look,
          "summary": f"Serenity's {state} look — " + ", ".join(bits)}
    if "lighting" in result:
        out["lighting"] = result["lighting"]
    return out


_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}

OPERATIONS: dict[str, SonicOperation] = {
    "house_status": SonicOperation(
        name="house_status", domain="house", kind="read",
        summary="Which house lighting mode is set, by whom, and what it is "
                "doing right now (resting, music, standby, or inactive and why).",
        instructions="Call this first for anything about the house modes. "
                    "`phase` inactive with a reason means nothing is applied — "
                    "usually because Disco Lights does not hold the room yet. "
                    "An answer with `system` \"new\" comes from the house "
                    "program: the new system holds the lights, and every house "
                    "operation then reads and changes the program's modes, "
                    "seasons and switch.",
        input_schema=_EMPTY, handler=_op_house_status),
    "list_house_modes": SonicOperation(
        name="list_house_modes", domain="house", kind="read",
        summary="His house lighting modes with their scenes, colours, fixture "
                "settings, Hue looks and music behaviour.",
        instructions="Use the exact mode names from here; never guess one.",
        input_schema=_EMPTY, handler=_op_list_house_modes),
    "set_house_mode": SonicOperation(
        name="set_house_mode", domain="house", kind="write",
        summary="Switch the house to a mode (or 'none' to clear it).",
        instructions="A pick by him: it holds until Home Assistant's lighting "
                    "mode next changes (HA's 5-minute re-assert of the same "
                    "value does not undo it). Applies only while Disco Lights holds "
                    "the room; otherwise it is recorded and applies on take-back.",
        input_schema={"type": "object",
                      "properties": {"mode": {"type": "string"}},
                      "required": ["mode"], "additionalProperties": False},
        handler=_op_set_house_mode),
    "create_house_mode": SonicOperation(
        name="create_house_mode", domain="house", kind="write",
        summary="Create a brand-new, empty house mode by name, optionally with "
                "the Home Assistant lighting_mode words it answers to.",
        instructions="Always a NEW mode with a fresh id; an existing name or "
                    "alias is rejected, never overwritten.",
        input_schema={"type": "object",
                      "properties": {"name": {"type": "string"},
                                     "ha_aliases": {"type": "array", "items": {"type": "string"}}},
                      "required": ["name"], "additionalProperties": False},
        handler=_op_create_house_mode),
    "set_house_mode_setting": SonicOperation(
        name="set_house_mode_setting", domain="house", kind="write",
        summary="Change one setting of a house mode: name, notes, ha_aliases, "
                "music, music_hue, scene_every_min, journey_deg_per_min, "
                "colour_change, reroll_every_min, reroll_fade_s, "
                "intensity, clock_glide_s, button_glide_s, music_debounce_s, "
                "music_return_glide_s.",
        instructions="music: show | calm | ignore. music_hue: hold | join | "
                    "room. Glides and the debounce are seconds; "
                    "journey_deg_per_min is the colour drift pace; intensity "
                    "is 0..1. colour_change: drift (the colours blend "
                    "continuously at journey_deg_per_min, the default) | "
                    "reroll (they hold still and a different card from the "
                    "mode's pool is landed every reroll_every_min minutes "
                    "over a single reroll_fade_s fade - one discrete change, "
                    "no blending). Out-of-range values are rejected by the "
                    "model.",
        input_schema={"type": "object",
                      "properties": {"mode": {"type": "string"},
                                     "key": {"type": "string", "enum": sorted(MODE_SETTINGS)},
                                     "value": {}},
                      "required": ["mode", "key", "value"], "additionalProperties": False},
        handler=_op_set_house_mode_setting),
    "set_house_fixture": SonicOperation(
        name="set_house_fixture", domain="house", kind="write",
        summary="Set a mode's per-fixture setting — brightness level (%), "
                "resting motion (0..1), frame-rate cap (fps), off, or music "
                "level (% while the music show has the room) — for "
                "everything, a category, or one fixture. 'Make Evening's "
                "crystal 10%' is level 10 on the crystal's category or fixture; "
                "'the crystal at 40% during music in Evening' is music_level 40.",
        instructions="Only the fields you pass change; remove=true deletes "
                    "that target's setting. motion 0 is the effect's slowest, "
                    "1 its fastest. A fixture target needs the live room "
                    "(names are checked); a category never does.",
        input_schema={"type": "object",
                      "properties": {"mode": {"type": "string"},
                                     "target_kind": {"type": "string", "enum": list(TARGET_KIND_CHOICES)},
                                     "target_name": {"type": "string"},
                                     "level": {"type": "number", "minimum": 0, "maximum": 200},
                                     "motion": {"type": "number", "minimum": 0, "maximum": 1},
                                     "fps": {"type": "integer", "minimum": 1, "maximum": 60},
                                     "off": {"type": "boolean"},
                                     "music_level": {"type": "number", "minimum": 0, "maximum": 200},
                                     "remove": {"type": "boolean"}},
                      "required": ["mode"], "additionalProperties": False},
        handler=_op_set_house_fixture),
    "set_house_hue": SonicOperation(
        name="set_house_hue", domain="house", kind="write",
        summary="Set how one Hue area (or '*' for every area) is held in a "
                "mode: a colour temperature in kelvin or a colour, at a "
                "brightness; or off; or 'show' (follow the stream); or "
                "'remove'.",
        instructions="look: hold | off | show | remove. For hold give kelvin "
                    "(2000-6500) OR color (#rrggbb), not both. Held over the "
                    "bridge, never streamed.",
        input_schema={"type": "object",
                      "properties": {"mode": {"type": "string"},
                                     "area": {"type": "string"},
                                     "look": {"type": "string", "enum": list(HUE_LOOK_CHOICES)},
                                     "kelvin": {"type": "integer", "minimum": 2000, "maximum": 6500},
                                     "color": {"type": "string"},
                                     "brightness": {"type": "number", "minimum": 1, "maximum": 100}},
                      "required": ["mode"], "additionalProperties": False},
        handler=_op_set_house_hue),
    "set_house_mode_pool": SonicOperation(
        name="set_house_mode_pool", domain="house", kind="write",
        summary="Replace a mode's scene pool or colour pool with named "
                "scenes / colour sets or groups (optionally weighted).",
        instructions="pool: scenes | color_sets. names are exact names; an "
                    "unknown one is rejected with close matches. weights, if "
                    "given, is one number per name.",
        input_schema={"type": "object",
                      "properties": {"mode": {"type": "string"},
                                     "pool": {"type": "string", "enum": list(POOL_CHOICES)},
                                     "names": {"type": "array", "items": {"type": "string"}},
                                     "weights": {"type": "array", "items": {"type": "number"}}},
                      "required": ["mode", "pool", "names"], "additionalProperties": False},
        handler=_op_set_house_mode_pool),
    "list_seasons": SonicOperation(
        name="list_seasons", domain="house", kind="read",
        summary="The house SEASONS — every season, the dates each resolves "
                "to this year, which one is on, which modes it changes, and "
                "whether the season dates run themselves.",
        instructions="Call this before any other season operation: it is "
                    "where the exact season names come from. A season with no "
                    "windows is turned on by hand or by Home Assistant; "
                    "`season_now.clock_season` is what the dates say today, "
                    "which can differ from what is on when someone picked by "
                    "hand.",
        input_schema={"type": "object", "properties": {},
                      "additionalProperties": False},
        handler=_op_list_seasons),
    "set_season": SonicOperation(
        name="set_season", domain="house", kind="write",
        summary="Put the house in a season, or take it out of one — 'put the "
                "house in Christmas', 'take the house out of Christmas'. A "
                "season changes what the resting modes LOOK like; it never "
                "changes which mode is set.",
        instructions="Give an exact season name from list_seasons, or "
                    "'off'/'none' to clear it. This is a person's pick, so it "
                    "holds until the season dates next say something "
                    "different. His authored modes are never written: taking "
                    "a season off restores them exactly.",
        input_schema={"type": "object",
                      "properties": {"season": {"type": "string"}},
                      "required": ["season"], "additionalProperties": False},
        handler=_op_set_season),
    "set_season_dates_enabled": SonicOperation(
        name="set_season_dates_enabled", domain="house", kind="write",
        summary="Turn the season DATES on or off — whether seasons come and "
                "go by their own calendar, or only when someone picks one.",
        instructions="On is the default. Turning it off leaves whatever "
                    "season is on exactly where it is; turning it on lets "
                    "today's dates stand at once.",
        input_schema={"type": "object",
                      "properties": {"on": {"type": "boolean"}},
                      "required": ["on"], "additionalProperties": False},
        handler=_op_set_season_dates_enabled),
    "create_season": SonicOperation(
        name="create_season", domain="house", kind="write",
        summary="Create a new, empty season by name. A name that already "
                "exists is REJECTED, never overwritten.",
        instructions="The new season has no dates and overlays no mode, so "
                    "nothing happens until set_season_pool or "
                    "set_season_fixture gives it something to change. Date "
                    "windows are authored on the House page's Seasons tab, "
                    "not here.",
        input_schema={"type": "object",
                      "properties": {"name": {"type": "string"},
                                     "notes": {"type": "string"}},
                      "required": ["name"], "additionalProperties": False},
        handler=_op_create_season),
    "set_season_pool": SonicOperation(
        name="set_season_pool", domain="house", kind="write",
        summary="Set the scene pool or colour pool a season shows on ONE "
                "mode — 'make Christmas use the Christmas colours on "
                "Standard'.",
        instructions="pool: scenes | color_sets. names are exact names; an "
                    "unknown one is rejected with close matches. mix "
                    "'replace' swaps the mode's own pool for the length of "
                    "the season; 'add' appends to it. mix is SHARED between "
                    "the scenes and color_sets pools on one mode, so OMIT it "
                    "when you are not deciding it now — it then leaves "
                    "whatever is already stored (a brand-new overlay "
                    "defaults to 'replace') rather than silently resetting "
                    "the other pool's own choice. An EMPTY names list stops "
                    "the season overlaying that pool, so the mode's own "
                    "comes back.",
        input_schema={"type": "object",
                      "properties": {"season": {"type": "string"},
                                     "mode": {"type": "string"},
                                     "pool": {"type": "string", "enum": list(POOL_CHOICES)},
                                     "names": {"type": "array", "items": {"type": "string"}},
                                     "weights": {"type": "array", "items": {"type": "number"}},
                                     "mix": {"type": "string", "enum": list(POOL_MIX_CHOICES)}},
                      "required": ["season", "mode", "pool", "names"],
                      "additionalProperties": False},
        handler=_op_set_season_pool),
    "set_season_fixture": SonicOperation(
        name="set_season_fixture", domain="house", kind="write",
        summary="Set a season's own per-fixture setting on ONE mode — level "
                "(%), resting motion (0..1), frame-rate cap, off, or music "
                "level. It wins over the mode's setting for that fixture "
                "only while the season is on.",
        instructions="Only the fields you pass change; remove=true drops the "
                    "season's setting for that fixture so the mode's own "
                    "comes back. The mode's OTHER fixtures are untouched, "
                    "which is how a season gives one fixture a setting a mode "
                    "does not have. A fixture target needs the live room; a "
                    "category never does.",
        input_schema={"type": "object",
                      "properties": {"season": {"type": "string"},
                                     "mode": {"type": "string"},
                                     "target_kind": {"type": "string", "enum": list(TARGET_KIND_CHOICES)},
                                     "target_name": {"type": "string"},
                                     "level": {"type": "number", "minimum": 0, "maximum": 200},
                                     "motion": {"type": "number", "minimum": 0, "maximum": 1},
                                     "fps": {"type": "integer", "minimum": 1, "maximum": 60},
                                     "off": {"type": "boolean"},
                                     "music_level": {"type": "number", "minimum": 0, "maximum": 200},
                                     "remove": {"type": "boolean"}},
                      "required": ["season", "mode"], "additionalProperties": False},
        handler=_op_set_season_fixture),
    "get_house_settings": SonicOperation(
        name="get_house_settings", domain="house", kind="read",
        summary="Read the house-wide seam settings: the cutover switch, "
                "Hue bulbs a mode leaves alone, the TV strip/voice "
                "fixtures, and the energy block.",
        instructions="hue_excluded_lights/tv_strips/voice_fixtures are READ "
                    "ONLY here (seam wiring, or a safety fence around bulbs "
                    "outside the room) — use set_house_lighting_enabled/"
                    "set_house_energy/set_house_voice_look for what can "
                    "change. A WLED's master brightness is not a Disco Lights "
                    "setting at all: it is Home Assistant's (or the "
                    "fixture's own page's), and Disco Lights never writes it.",
        input_schema=_EMPTY, handler=_op_get_house_settings),
    "set_house_lighting_enabled": SonicOperation(
        name="set_house_lighting_enabled", domain="house", kind="write",
        summary="Turn house lighting on or off — THE cutover switch.",
        instructions=(
            "Off: house lighting applies nothing (a music take runs "
            "exactly as it did before house lighting existed); Home "
            "Assistant's lighting_mode is still recorded and mapped. On: "
            "a set mode drives the room whenever Disco Lights holds it. "
            "Applies immediately rather than waiting for the next tick."),
        input_schema={"type": "object", "properties": {"on": {"type": "boolean"}},
                      "required": ["on"], "additionalProperties": False},
        handler=_op_set_house_lighting_enabled),
    "set_house_energy": SonicOperation(
        name="set_house_energy", domain="house", kind="write",
        summary="Change one house energy/network setting: resting_fps "
                "(per category or fixture, or null to remove), "
                "park_idle, send_on_change, keepalive_s, "
                "audio_pause_after_s.",
        instructions=(
            "For key='resting_fps', target names a category or fixture "
            "and value is the fps cap (1-60) or null/omitted to remove "
            "that cap. For the other four keys, target is unused and "
            "value is the plain setting (park_idle/send_on_change are "
            "booleans; keepalive_s is 0.2-2.0 seconds; "
            "audio_pause_after_s is 0-3600 seconds, 0 = never pause). "
            "An energy change re-enters the current mode so a changed "
            "default lands now, not at the next mode switch."),
        input_schema={"type": "object",
                      "properties": {"key": {"type": "string", "enum": list(ENERGY_KEYS)},
                                     "value": {},
                                     "target": {"type": "string"}},
                      "required": ["key"], "additionalProperties": False},
        handler=_op_set_house_energy),
    "set_house_voice_look": SonicOperation(
        name="set_house_voice_look", domain="house", kind="write",
        summary="Change Serenity's colour and/or level for one voice "
                "state (listening, processing, responding).",
        instructions="level is a percent of the pixels' full colour "
                    "(1-200); a WLED's master brightness on top is Home "
                    "Assistant's. Give colour, level, or both. handed_off "
                    "(the solid red when a request is passed to River) is "
                    "a fixed look and is not one of these states.",
        input_schema={"type": "object",
                      "properties": {"state": {"type": "string", "enum": list(VOICE_STATES)},
                                     "color": {"type": "string"},
                                     "level": {"type": "number", "minimum": 1, "maximum": 200}},
                      "required": ["state"], "additionalProperties": False},
        handler=_op_set_house_voice_look),
}


def _by_system(today, name: str):
    """Today's handler while today's system holds the lights, else the house
    program's of the same name. Today's keeps its own signature and stays
    sync where it was.

    `run` itself is sync and returns a coroutine for an async handler, so
    inspect.iscoroutinefunction(op.handler) is False for every operation
    here: a caller awaits what a handler returns when it is awaitable, as
    settings_agent._dispatch does, never by asking the handler's kind."""
    @functools.wraps(today)
    def run(*args, **kwargs):
        from spectra.services import house_program_console, light_system
        if light_system.new_holds():
            return getattr(house_program_console, name)(*args, **kwargs)
        return today(*args, **kwargs)
    return run


OPERATIONS = {name: dataclasses.replace(op, handler=_by_system(op.handler, name))
              for name, op in OPERATIONS.items()}
