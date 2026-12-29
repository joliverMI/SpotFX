"""SONIC'S HOUSE COMMANDS ON THE NEW SYSTEM. While the new system holds the
lights (spectra/services/light_system.py) house lighting is the house
program's, not this process's, so every house operation in
house_console.OPERATIONS goes to the program instead
(spectra/services/house_program.py). Each function here has the same name
and arguments as its operation and keeps its rules:

  * names are never guessed: a mode, season, scene, colour set, category,
    fixture or Hue area resolves on an exact id or a case-insensitive name,
    from the program's own lists, else it is rejected with close matches;
  * every edit is checked with Disco Lights' own HouseMode and Season
    models first, which are the shapes the program keeps, and the program
    checks it again; a mode or season save sends only the fields it changed;
  * a mode or season pick is a person's (`source` "sonic").

Two operations are refused here, with the reason: set_house_energy and
set_house_voice_look. The program keeps the house settings Disco Lights
gives it with each copy and changes only its own on/off switch, so an
energy or voice change made here would not reach it.
"""
from __future__ import annotations

import functools
from typing import Any, Optional

from pydantic import ValidationError

from spectra.models.house_mode import HouseMode, HouseTarget, HueLook
from spectra.services import house_program
from spectra.services.house_console import (MODE_SETTINGS, POOL_CHOICES, POOL_MIX_CHOICES,
                                            _by_name, _close, _edit_hooks, _picks, _reject,
                                            _season_mode_key)

CLEAR_WORDS = ("", "none", "off", "clear")
SOURCE = "sonic"


class _Stop(Exception):
    """A rejection, carried out of a helper."""

    def __init__(self, rejection: dict) -> None:
        super().__init__(rejection.get("reason"))
        self.rejection = rejection


def _program_said(exc: Exception) -> dict:
    if isinstance(exc, house_program.Refused):
        extra = {"problems": exc.problems} if exc.problems else {}
        return _reject(f"the house program refused it: {exc.detail}", **extra)
    return _reject(f"the house program did not answer, so nothing changed: {exc}")


def _guarded(fn):
    @functools.wraps(fn)
    async def run(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except _Stop as stop:
            return stop.rejection
        except (house_program.Unreachable, house_program.Refused) as exc:
            return _program_said(exc)
    return run


def _invalid(exc: ValidationError) -> dict:
    return _reject("; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                             for e in exc.errors()))


# ── reading the program ─────────────────────────────────────────────────────

async def _modes() -> tuple[list[dict], Optional[str]]:
    found = await house_program.get("modes")
    return list(found.get("modes") or []), found.get("current_mode_id")


async def _mode(name_or_id: str) -> dict:
    modes, _current = await _modes()
    items = [(m["id"], m.get("name") or "") for m in modes]
    hit, err = _by_name(items, name_or_id or "", "house mode")
    if err:
        names = [n for _i, n in items]
        raise _Stop(_reject(f"no house mode called {name_or_id!r}",
                            close_matches=_close(name_or_id, names), known_modes=names))
    return next(m for m in modes if m["id"] == hit)


async def _seasons() -> dict:
    return await house_program.get("seasons")


async def _season(name_or_id: str) -> dict:
    seasons = list((await _seasons()).get("seasons") or [])
    items = [(x["id"], x.get("name") or "") for x in seasons]
    hit, err = _by_name(items, name_or_id or "", "season")
    if err:
        names = [n for _i, n in items]
        raise _Stop(_reject(f"no season called {name_or_id!r}",
                            close_matches=_close(name_or_id, names), known_seasons=names))
    return next(x for x in seasons if x["id"] == hit)


async def _targets() -> dict:
    return await house_program.get("targets")


def _named(entries: list[dict]) -> list[tuple[str, str]]:
    return [(e["id"], e.get("name") or e["id"]) for e in entries if e.get("id")]


async def _target(kind: str, name: Optional[str]) -> HouseTarget:
    if kind == "everything":
        return HouseTarget(kind="everything")
    if not name:
        raise _Stop(_reject(f"a {kind} target needs a name"))
    targets = await _targets()
    if kind == "category":
        cats = [c["name"] for c in targets.get("categories") or [] if c.get("name")]
        hit, err = _by_name([(c, c) for c in cats], name, "category")
        if err:
            raise _Stop(err)
        return HouseTarget(kind="category", id=hit)
    if not targets.get("live"):
        raise _Stop(_reject("the house program has no light list from its engine, so a "
                            "fixture name cannot be checked — use a category"))
    hit, err = _by_name(_named(targets.get("fixtures") or []), name, "fixture")
    if err:
        raise _Stop(err)
    return HouseTarget(kind="fixture", id=hit)


def _checked(raw: dict) -> HouseMode:
    try:
        return HouseMode(**raw)
    except ValidationError as exc:
        raise _Stop(_invalid(exc)) from None


async def _save_mode(mode_id: str, changes: dict) -> dict:
    return (await house_program.post("modes", {"id": mode_id, **changes})).get("mode") or {}


async def _save_season(season_id: str, changes: dict) -> dict:
    return (await house_program.post("seasons", {"id": season_id, **changes})).get("season") or {}


def _season_checked(raw: dict):
    from spectra.models.season import Season
    try:
        return Season(**raw)
    except ValidationError as exc:
        raise _Stop(_invalid(exc)) from None


# ── the operations ──────────────────────────────────────────────────────────

@_guarded
async def house_status() -> dict:
    return {**await house_program.read_status(), "system": "new"}


@_guarded
async def list_house_modes() -> dict:
    modes, current = await _modes()
    targets = await _targets()
    scenes = dict(_named(targets.get("scenes") or []))
    cards = dict(_named(targets.get("color_sets") or []))
    out = []
    for raw in modes:
        m = _checked(raw)
        out.append({"id": m.id, "name": m.name, "ha_aliases": m.ha_aliases,
                    "scenes": [{"name": scenes.get(p.scene_id, p.scene_id), "weight": p.weight}
                               for p in m.scenes],
                    "color_sets": [{"name": cards.get(p.card_id, p.card_id), "weight": p.weight}
                                   for p in m.color_sets],
                    "flow": m.flow.model_dump(), "transitions": m.transitions.model_dump(),
                    "fixtures": [h.model_dump() for h in m.fixtures],
                    "hue": [lk.model_dump() for lk in m.hue],
                    "music": m.music, "music_hue": m.music_hue})
    now = next((m["name"] for m in modes if m["id"] == current), None)
    return {"modes": out, "current": now, "system": "new"}


@_guarded
async def set_house_mode(mode: str) -> dict:
    if (mode or "").strip().lower() in CLEAR_WORDS:
        res = await house_program.post("mode", {"clear": True, "source": SOURCE})
        return {"status": "applied", "lighting": res.get("lighting"),
                "summary": "cleared the house program's mode — it holds until Home "
                           "Assistant's lighting mode next changes"}
    target = await _mode(mode)
    res = await house_program.post("mode", {"mode": target["id"], "source": SOURCE})
    word = "already in" if res.get("status") == "unchanged" else "switched the house program to"
    return {"status": "applied", "lighting": res.get("lighting"),
            "summary": f"{word} {target['name']} — it holds until Home Assistant's "
                       f"lighting mode next changes"}


@_guarded
async def create_house_mode(name: str, ha_aliases: Optional[list[str]] = None) -> dict:
    try:
        new = HouseMode(name=name, ha_aliases=list(ha_aliases or []))
    except ValidationError as exc:
        return _reject(str(exc.errors()[0]["msg"]))
    modes, _current = await _modes()
    taken = {(m.get("name") or "").strip().lower() for m in modes}
    taken |= {str(a).strip().lower() for m in modes for a in m.get("ha_aliases") or []}
    clash = [w for w in [new.name, *new.ha_aliases] if w.strip().lower() in taken]
    if clash:
        return _reject(f"{clash[0]!r} is already a house mode's name or Home Assistant word")
    saved = (await house_program.post("modes", {"name": new.name,
                                                "ha_aliases": new.ha_aliases})).get("mode") or {}
    return {"status": "applied", "mode_id": saved.get("id"),
            "summary": f"created the house mode {new.name!r} in the house program (empty — "
                       f"add scenes, colours and fixture settings to give it a look)"}


@_guarded
async def set_house_mode_setting(mode: str, key: str, value: Any) -> dict:
    raw = await _mode(mode)
    if key not in MODE_SETTINGS:
        return _reject(f"{key!r} is not a house-mode setting", known_settings=sorted(MODE_SETTINGS))
    path, _kind = MODE_SETTINGS[key]
    data = _checked(raw).model_dump()
    parts = path.split(".")
    node = data
    for p in parts[:-1]:
        node = node[p]
    before = node[parts[-1]]
    node[parts[-1]] = value
    _checked(data)
    # flow and transitions are changed one value at a time by the program.
    change = {parts[0]: {parts[1]: value}} if len(parts) == 2 else {parts[0]: value}
    saved = await _save_mode(raw["id"], change)
    return {"status": "applied", "before": before, "after": value,
            "summary": f"{saved.get('name') or raw['name']}: {key} {before!r} → {value!r}"}


@_guarded
async def set_house_fixture(mode: str, target_kind: str = "everything",
                            target_name: Optional[str] = None,
                            level: Optional[float] = None, motion: Optional[float] = None,
                            fps: Optional[int] = None, off: Optional[bool] = None,
                            music_level: Optional[float] = None, remove: bool = False) -> dict:
    raw = await _mode(mode)
    target = await _target(target_kind, target_name)
    m = _checked(raw)
    hooks, held = _edit_hooks([h.model_dump() for h in m.fixtures], target, remove,
                              level=level, motion=motion, fps=fps, off=off,
                              music_level=music_level)
    label = target.id or "everything"
    if hooks is None:
        return _reject(f"{m.name} has no fixture setting for {label}")
    _checked({**m.model_dump(), "fixtures": hooks})
    await _save_mode(m.id, {"fixtures": hooks})
    return {"status": "applied",
            "summary": (f"{m.name}: removed the fixture setting for {label}" if remove
                        else f"{m.name}: {label} — {held}")}


async def _area(area: str) -> str:
    if (area or "").strip().lower() in ("*", "every", "all", "everything", "every area"):
        return "*"
    areas = _named((await _targets()).get("hue_areas") or [])
    if not areas:
        raise _Stop(_reject("the house program lists no Hue area to check that name "
                            "against — use '*' for every area"))
    hit, err = _by_name(areas, area, "Hue area")
    if err:
        raise _Stop(err)
    return hit


@_guarded
async def set_house_hue(mode: str, area: str = "*", look: str = "hold",
                        kelvin: Optional[int] = None, color: Optional[str] = None,
                        brightness: Optional[float] = None) -> dict:
    raw = await _mode(mode)
    area_id = await _area(area)
    m = _checked(raw)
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
    _checked({**m.model_dump(), "hue": looks})
    await _save_mode(m.id, {"hue": looks})
    return {"status": "applied", "summary": summary}


async def _pool_items(pool: str) -> tuple[list[tuple[str, str]], str]:
    targets = await _targets()
    if pool == "scenes":
        return _named(targets.get("scenes") or []), "scene"
    return _named(targets.get("color_sets") or []), "colour set or group"


@_guarded
async def set_house_mode_pool(mode: str, pool: str, names: list[str],
                              weights: Optional[list[float]] = None) -> dict:
    raw = await _mode(mode)
    if pool not in POOL_CHOICES:
        return _reject(f"pool must be one of {list(POOL_CHOICES)}")
    if weights is not None and len(weights) != len(names):
        return _reject("give one weight per name, or none")
    items, what = await _pool_items(pool)
    picks, err = _picks(pool, items, names, weights, what)
    if err:
        return err
    m = _checked(raw)
    _checked({**m.model_dump(), pool: picks})
    await _save_mode(m.id, {pool: picks})
    label = "scenes" if pool == "scenes" else "colours"
    return {"status": "applied", "summary": f"{m.name}: {label} — " + (", ".join(names) or "none")}


@_guarded
async def list_seasons() -> dict:
    found = await _seasons()
    status = await house_program.read_status()
    return {"seasons": found.get("seasons") or [], "summary": found.get("summary"),
            "season_now": status.get("season"),
            "dates_enabled": bool(found.get("auto_enabled")), "system": "new"}


@_guarded
async def set_season(season: str) -> dict:
    if (season or "").strip().lower() in CLEAR_WORDS:
        res = await house_program.post("season", {"clear": True, "source": SOURCE})
        return {"status": "applied", "seasons": res.get("season"),
                "summary": "took the house program out of its season — the modes are back "
                           "to exactly what you authored"}
    target = await _season(season)
    res = await house_program.post("season", {"season": target["id"], "source": SOURCE})
    word = "already in" if res.get("status") == "unchanged" else "put the house program in"
    modes = ", ".join(sorted(target.get("modes") or {})) or "no modes"
    return {"status": "applied", "seasons": res.get("season"),
            "summary": f"{word} {target['name']} — it changes {modes}"}


@_guarded
async def set_season_dates_enabled(on: bool) -> dict:
    res = await house_program.post("season", {"auto": bool(on), "source": SOURCE})
    now = res.get("season") or {}
    where = (f"; today the dates say {now['clock_season']}"
             if on and now.get("clock_season") else "")
    return {"status": "applied", "seasons": now,
            "summary": f"the house program's season dates are now "
                       f"{'on' if res.get('auto_enabled', on) else 'off'}{where}"}


@_guarded
async def create_season(name: str, notes: str = "") -> dict:
    from spectra.models.season import Season
    try:
        new = Season(name=name, notes=notes)
    except ValidationError as exc:
        return _reject(str(exc.errors()[0]["msg"]))
    seasons = list((await _seasons()).get("seasons") or [])
    if any((x.get("name") or "").strip().lower() == new.name.strip().lower() for x in seasons):
        return _reject(f"a season called {new.name!r} already exists")
    saved = (await house_program.post("seasons", {"name": new.name,
                                                  "notes": new.notes})).get("season") or {}
    return {"status": "applied", "season_id": saved.get("id"),
            "summary": f"created the season {new.name!r} in the house program — empty, and "
                       f"with no dates, so nothing happens until you give it a scene or "
                       f"colour pool on a mode"}


@_guarded
async def set_season_pool(season: str, mode: str, pool: str, names: list[str],
                          weights: Optional[list[float]] = None,
                          mix: Optional[str] = None) -> dict:
    from spectra.models.season import ModeOverlay
    target = await _season(season)
    m = await _mode(mode)
    if pool not in POOL_CHOICES:
        return _reject(f"pool must be one of {list(POOL_CHOICES)}")
    if mix is not None and mix not in POOL_MIX_CHOICES:
        return _reject(f"mix must be one of {list(POOL_MIX_CHOICES)}")
    if weights is not None and len(weights) != len(names):
        return _reject("give one weight per name, or none")
    items, what = await _pool_items(pool)
    picks, err = _picks(pool, items, names, weights, what)
    if err:
        return err
    data = _season_checked(target).model_dump()
    key = _season_mode_key(data, m["name"])
    overlay = data["modes"].get(key) or ModeOverlay().model_dump()
    # An empty list stops overlaying this pool, which is not replacing it with nothing.
    overlay[pool] = picks or None
    if mix is not None:
        overlay["mix"] = mix
    data["modes"][key] = overlay
    _season_checked(data)
    await _save_season(target["id"], {"modes": data["modes"]})
    label = "scenes" if pool == "scenes" else "colours"
    if not picks:
        return {"status": "applied",
                "summary": f"{target['name']} on {m['name']}: {label} back to the mode's own"}
    return {"status": "applied",
            "summary": f"{target['name']} on {m['name']}: {label} "
                       f"{overlay.get('mix') or 'replace'} — " + ", ".join(names)}


@_guarded
async def set_season_fixture(season: str, mode: str, target_kind: str = "everything",
                             target_name: Optional[str] = None,
                             level: Optional[float] = None, motion: Optional[float] = None,
                             fps: Optional[int] = None, off: Optional[bool] = None,
                             music_level: Optional[float] = None, remove: bool = False) -> dict:
    from spectra.models.season import ModeOverlay
    target = await _season(season)
    m = await _mode(mode)
    hook_target = await _target(target_kind, target_name)
    data = _season_checked(target).model_dump()
    mode_key = _season_mode_key(data, m["name"])
    overlay = data["modes"].get(mode_key) or ModeOverlay().model_dump()
    hooks, held = _edit_hooks(list(overlay.get("fixtures") or []), hook_target, remove,
                              level=level, motion=motion, fps=fps, off=off,
                              music_level=music_level)
    label = hook_target.id or "everything"
    if hooks is None:
        return _reject(f"{target['name']} has no fixture setting for {label} on {m['name']}")
    overlay["fixtures"] = hooks
    data["modes"][mode_key] = overlay
    _season_checked(data)
    await _save_season(target["id"], {"modes": data["modes"]})
    return {"status": "applied",
            "summary": (f"{target['name']} on {m['name']}: removed the fixture setting for "
                        f"{label} — it goes back to the mode's own" if remove
                        else f"{target['name']} on {m['name']}: {label} — {held}")}


@_guarded
async def get_house_settings() -> dict:
    return {**await house_program.get("settings"), "system": "new"}


@_guarded
async def set_house_lighting_enabled(on: bool) -> dict:
    res = await house_program.set_enabled(on)
    lighting = res.get("lighting") or {}
    return {"status": "applied", "settings": {"enabled": bool(lighting.get("enabled", on))},
            "lighting": lighting,
            "summary": f"the house program's house lighting is now {'on' if on else 'off'}"}


_COPIED = ("on the new system the house program keeps the house settings Disco Lights "
           "gives it with each copy, and changes only its own on/off switch, so this "
           "change would not reach it")


async def set_house_energy(key: str, value: Any = None, target: Optional[str] = None) -> dict:
    return _reject(_COPIED)


async def set_house_voice_look(state: str, color: Optional[str] = None,
                               level: Optional[float] = None) -> dict:
    return _reject(_COPIED)
