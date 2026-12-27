"""HOUSE LIGHTING — the wire (spectra/services/house.py is the binding
statement for what a mode does; spectra/models/house_mode.py for its shape).

  GET    /api/house/modes          his modes + every Home Assistant alias
  POST   /api/house/modes          create / update one mode
  DELETE /api/house/modes/{id}
  GET    /api/house/mode           which mode, set by whom, what it is doing
                                   (the same payload as engine status's
                                   `lighting` key)
  POST   /api/house/mode           select a mode — THE call Home Assistant
  PUT    /api/house/mode           makes, on Spectra's own port 8010:
                                     {"ha_mode": "Evening", "source": "ha"}
                                   or by name/id: {"mode": "Evening"}
                                   or clear: {"clear": true}
  GET    /api/house/targets        fixtures, categories, Hue areas

PHASE 2 — the rest of the Home Assistant seam (docs/HOUSE_HA_SEAM.md has
every shape with examples; each call is RECORDED whatever the room's state
and ACTED ON only while a mode drives the room):

  GET    /api/house/heartbeat      one-word state for HA's fallback
  PUT    /api/house/fixture/{id}   {"state": "on"|"off"}, a HELD COLOUR
  POST                             {"color": "#rrggbb"|null} and/or
                                   {"lent_to": "hyperion"|null}. A field
                                   left out is left alone; null is not
                                   "left out" — {"color": null} drops just
                                   the colour, {"state": null} the whole
                                   override. A bad colour is a 422 naming
                                   the field and changes NOTHING
                                   (HOUS-413-1; docs/HOUSE_HA_SEAM.md's
                                   "Held colour" has the drop list and the
                                   read-back fields)
  GET    /api/house/fixtures       every override and what was applied,
                                   plus per fixture `color` (held),
                                   `color_showing` and `color_hidden_by`,
                                   so a panel never shows a colour that is
                                   not on the strip
  PUT    /api/house/tv-music       {"on": true|false} — OFF lends the TV strip
  POST                             to Hyperion, ON takes it back
  PUT    /api/house/tv-power       {"state": "<media_player state>"} — Home
  POST                             Assistant's own raw state for
                                   media_player.lg_webos_tv_oled83c4pua_3
                                   (post on every change, plus once at HA
                                   start). While it reads off/unavailable/
                                   standby, the TV strip is NEVER lent on the
                                   tv-music-off or media-active grounds alone
                                   — Spectra keeps it until the TV itself
                                   reads on again (fm/tv-off-spectra-owns).
  GET    /api/house/media-lighting the MEDIA LIGHTING flag
  POST                             {"on": true|false, "source": "ha"} —
  PUT                              Home Assistant's own
                                   input_boolean.media_lighting. ON (the
                                   default, until HA first reports) is
                                   today's behaviour; OFF disarms every
                                   automatic lighting change media and
                                   music make, EXCEPT the TV strip's loan
                                   to Hyperion, which is unaffected
  PUT    /api/house/media          {"source": "roku", "state": "playing" |
  POST                             "paused" | "idle" | "stopped"} — drives
                                   the TV mode and lends the TV strip
  POST   /api/house/voice          {"state": "listening" | "processing" |
                                   "responding" | "handed_off" | "idle"} —
                                   never waits; handed_off (solid red, 1s,
                                   no end call needed) is Spectra-timed
  POST   /api/house/recheck        {"fixtures": [...]} — "the mains are on"
  PUT    /api/house/mains          {"fixtures": [...], "on": false|true} —
  POST                             phase 3: mains off = no stream, no search
  GET    /api/house/settings       the seam's settings (TV strip, voice
  PUT                              fixtures and colours)
                                   and phase 4's CUTOVER SWITCH
                                   {"enabled": true|false} plus the Hue
                                   bulbs a mode leaves alone
                                   {"hue_excluded_lights": [...]}

HOUSE SEASONS — the dated overlay (spectra/services/seasons.py is the
binding statement; spectra/models/season.py the shape):

  GET    /api/house/seasons        his seasons, which is on, and what the
                                   date clock says
  POST   /api/house/seasons        create / update one season
  DELETE /api/house/seasons/{id}
  GET    /api/house/season         the season that is on, who set it, the
                                   window it is in, the next date change
  POST   /api/house/season         turn one on:  {"season": "Christmas"}
  PUT                              turn it off:  {"clear": true}
                                   the date clock: {"auto": true|false}

  ── FOR HOME ASSISTANT ──────────────────────────────────────────────────
  Two seasons ship with NO DATES on purpose and are Home Assistant's to
  drive: Winter (the Admiral, 2026-12-01: "use home assistant" — River's
  automation turns it on from the weather) and Hanukkah (lunisolar, so no
  window can compute it). Both are turned on and off with the same call a
  person's press makes, on Spectra's own port 8010:

    rest_command:
      spectra_season_on:
        url: "http://<spectra>:8010/spectra/api/house/season"
        method: POST
        content_type: "application/json"
        payload: '{"season": "Winter", "source": "ha"}'
      spectra_season_off:
        url: "http://<spectra>:8010/spectra/api/house/season"
        method: POST
        content_type: "application/json"
        payload: '{"clear": true, "source": "ha"}'

  Idempotent, so an automation may re-send the same season as a heartbeat.
  It never takes or releases the room and never writes a house mode. An
  unknown season NAME is 404 — a typo in a request, not a heartbeat. A
  payload naming NEITHER `season` NOR `clear` (a templated value that
  rendered empty, say) is 422 rather than a silent clear — it changes
  nothing he did not ask for. Read it back from GET /spectra/api/house/
  season, or from the `season` key of GET /spectra/api/engine/status's
  `lighting`.
  ─────────────────────────────────────────────────────────────────────────

Selecting a mode is idempotent (the same value again is a no-op, so HA's
5-minute re-assert is a cheap heartbeat) and always 200 with a `status`
word: applied / unchanged / held_manual / unmapped / cleared. An unknown
mode NAME is 404 — that is a typo in a request, not a heartbeat. Nothing
here takes or releases the room: a mode set while the room is not
SPECTRA's is recorded and applies when SPECTRA holds it.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from spectra.models.house_mode import HouseMode
from spectra.models.season import FORBIDDEN_KEYS, Season
from spectra.services import house, house_store, seasons, seasons_store

router = APIRouter(prefix="/api/house", tags=["spectra-house"])


class ModeRequest(BaseModel):
    mode: Optional[str] = None
    ha_mode: Optional[str] = None
    source: str = "spectra"
    glide_s: Optional[float] = None
    clear: bool = False


def validate_mode(mode: HouseMode) -> tuple[list[str], list[str]]:
    """(problems, warnings). A problem refuses the save: a scene, colour
    set or category that does not exist would make the mode silently do
    nothing. A fixture or Hue area the LIVE room does not show is only a
    warning — it may be outside today's take, or the room may be released."""
    from spectra.services import color_sets, scene_store
    problems: list[str] = []
    warnings: list[str] = []
    for p in mode.scenes:
        if scene_store.get_by_id(p.scene_id) is None:
            problems.append(f"no scene {p.scene_id!r}")
    for p in mode.color_sets:
        if color_sets.get_by_id(p.card_id) is None:
            problems.append(f"no colour set or group {p.card_id!r}")
    try:
        from fx import device_model
        cats = {c.get("name") for c in device_model.list_categories()
                if isinstance(c, dict)}
    except Exception:                                    # noqa: BLE001
        cats = None
    from spectra.services import show_output
    host = show_output._host()
    for i, h in enumerate(mode.fixtures, 1):
        if h.target.kind == "category" and cats is not None and h.target.id not in cats:
            problems.append(f"fixture setting {i}: no category {h.target.id!r}")
        if h.target.kind == "fixture" and host is not None and h.target.id not in host.devices:
            warnings.append(f"fixture setting {i}: {h.target.id!r} is not in the live room")
        if (h.level is None and h.motion is None and h.fps is None and not h.off):
            warnings.append(f"fixture setting {i} sets nothing")
    # COLOUR RE-ROLL (spectra/models/house_mode.py's HouseFlow): on with
    # nothing to draw from, or with a zero interval, is a setting that
    # silently does nothing; a scene clock faster than the re-roll interval
    # means a scene fire usually lands the colour instead. All three are
    # warnings, never refusals, because he may be part-way through
    # authoring the mode.
    if mode.flow.colour_change == "reroll":
        if not mode.color_sets:
            warnings.append("colour re-roll is on but the mode has no colour "
                            "sets to draw from")
        if mode.flow.reroll_every_min <= 0:
            warnings.append("colour re-roll is on with an interval of 0 "
                            "minutes, so the colours never re-roll")
        if 0 < mode.flow.scene_every_min < mode.flow.reroll_every_min:
            warnings.append(
                f"colour re-roll every {mode.flow.reroll_every_min:g} min "
                f"sits under a scene clock of {mode.flow.scene_every_min:g} "
                "min, and a scene fire lands its own colours, so the re-roll "
                "rarely gets the last word")
    areas = [lk.area for lk in mode.hue]
    if len(areas) != len(set(areas)):
        problems.append("a Hue area appears twice")
    if host is not None:
        hue_ids = {d for d in host.devices
                   if getattr(host.devices.get(d), "type", None) == "hue"}
        for a in areas:
            if a != "*" and a not in hue_ids:
                warnings.append(f"Hue area {a!r} is not in the live room")
    return problems, warnings


@router.get("/modes")
async def get_modes() -> dict:
    modes = house_store.list_modes()
    aliases = {a: m.name for m in modes for a in m.ha_aliases}
    return {"modes": [m.model_dump() for m in modes], "aliases": aliases,
            "current_mode_id": house_store.state().mode_id}


@router.post("/modes")
async def post_mode(body: dict):
    try:
        mode = HouseMode(**body)
    except ValidationError as exc:
        return JSONResponse(status_code=422, content={
            "detail": "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                                for e in exc.errors())})
    problems, warnings = validate_mode(mode)
    if problems:
        return JSONResponse(status_code=422, content={"detail": "; ".join(problems),
                                                      "problems": problems})
    try:
        saved = house_store.put_mode(mode)
    except house_store.ModeConflict as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc)})
    live_mode = house.current_mode()
    if saved.id in (house_store.state().mode_id,
                    live_mode.id if live_mode is not None else None):
        await house.tick()       # an edit to the live mode lands now
    return {"mode": saved.model_dump(), "warnings": warnings}


@router.delete("/modes/{mode_id}")
async def delete_mode(mode_id: str):
    was_current = house_store.state().mode_id == mode_id
    if not house_store.delete_mode(mode_id):
        return JSONResponse(status_code=404, content={"detail": "no such mode"})
    out: dict = {"deleted": mode_id}
    if was_current:
        res = await house.set_mode(clear=True, source="spectra")
        out["cleared"] = True
        out["lighting"] = res["lighting"]
    return out


@router.get("/mode")
async def get_mode() -> dict:
    return house.status()


async def _select(body: ModeRequest):
    res = await house.set_mode(mode=body.mode, ha_mode=body.ha_mode,
                               source=body.source, glide_s=body.glide_s,
                               clear=body.clear)
    if res.get("status") == "unknown_mode":
        return JSONResponse(status_code=404, content={"detail": res["reason"], **res})
    return res


@router.post("/mode")
async def post_select(body: ModeRequest):
    return await _select(body)


@router.put("/mode")
async def put_select(body: ModeRequest):
    return await _select(body)


# ── phase 2: the rest of the Home Assistant seam ──────────────────────────

class FixtureRequest(BaseModel):
    """One fixture's override. Every field is OPTIONAL and "sent as null" is
    not "left out": `{"color": null}` drops just the held colour, `{"state":
    null}` drops the whole override, and a field left out is left alone
    (`model_fields_set` below is what tells them apart)."""
    state: Optional[str] = None
    lent_to: Optional[str] = None
    #: THE HELD COLOUR (HOUS-413-1): "#rrggbb" or null. No brightness field
    #: and no list of colours — see docs/HOUSE_HA_SEAM.md's "Held colour".
    color: Optional[str] = None
    source: str = "ha"


class TvMusicRequest(BaseModel):
    on: bool
    source: str = "ha"


class TvPowerRequest(BaseModel):
    state: str
    source: str = "ha"


class MediaRequest(BaseModel):
    source: Optional[str] = None
    state: str
    origin: str = "ha"


class MediaLightingRequest(BaseModel):
    on: bool
    source: str = "ha"


class VoiceRequest(BaseModel):
    state: str
    source: str = "ha"


class RecheckRequest(BaseModel):
    fixtures: list[str]


@router.get("/heartbeat")
async def get_heartbeat() -> dict:
    return house.heartbeat()


@router.get("/fixtures")
async def get_fixtures() -> dict:
    from spectra.services import house_fixtures
    return house_fixtures.status()


async def _fixture(fixture_id: str, body: FixtureRequest):
    from spectra.services import house_fixtures
    sent = body.model_fields_set
    kw: dict = {"source": body.source}
    if "state" in sent:
        kw["power"] = body.state
    if "lent_to" in sent:
        kw["lent_to"] = body.lent_to
    if "color" in sent:
        kw["color"] = body.color
    if not ({"power", "lent_to", "color"} & set(kw)):
        return JSONResponse(status_code=422, content={
            "detail": "send \"state\" (\"on\"/\"off\"), \"color\" "
                      "(\"#rrggbb\") and/or \"lent_to\""})
    res = house_fixtures.set_fixture(fixture_id, **kw)
    if res["status"] == "unknown_fixture":
        return JSONResponse(status_code=404, content={"detail": res["reason"], **res})
    if res["status"] == "invalid":
        return JSONResponse(status_code=422, content={"detail": res["reason"], **res})
    res["acting"] = house.layer_active()
    if not res["acting"]:
        res["note"] = (f"recorded — not acted on: {house.inactive_reason()}")
    return res


@router.put("/fixture/{fixture_id}")
async def put_fixture(fixture_id: str, body: FixtureRequest):
    return await _fixture(fixture_id, body)


@router.post("/fixture/{fixture_id}")
async def post_fixture(fixture_id: str, body: FixtureRequest):
    return await _fixture(fixture_id, body)


async def _tv_music(body: TvMusicRequest):
    from spectra.services import house_fixtures
    return house_fixtures.set_tv_music(body.on, source=body.source)


@router.put("/tv-music")
async def put_tv_music(body: TvMusicRequest):
    return await _tv_music(body)


@router.post("/tv-music")
async def post_tv_music(body: TvMusicRequest):
    return await _tv_music(body)


async def _tv_power(body: TvPowerRequest):
    from spectra.services import house_fixtures
    return house_fixtures.set_tv_power(body.state, source=body.source)


@router.put("/tv-power")
async def put_tv_power(body: TvPowerRequest):
    return await _tv_power(body)


@router.post("/tv-power")
async def post_tv_power(body: TvPowerRequest):
    """Home Assistant's media_player.lg_webos_tv_oled83c4pua_3 — post on
    every state change, plus once at HA start. Idempotent and always 200.
    See house_fixtures.set_tv_power for the normalisation and
    house_fixtures.lend_reasons for what an "off" report changes."""
    return await _tv_power(body)


async def _media(body: MediaRequest):
    res = await house.set_media(source=body.source, state=body.state,
                                source_from=body.origin)
    if res.get("status") == "invalid":
        return JSONResponse(status_code=422, content={"detail": res["reason"], **res})
    return res


@router.put("/media")
async def put_media(body: MediaRequest):
    return await _media(body)


@router.post("/media")
async def post_media(body: MediaRequest):
    return await _media(body)


@router.get("/media-lighting")
async def get_media_lighting() -> dict:
    """The flag as last reported, plus whether it has ever been reported."""
    return {"media_lighting": house.media_lighting_status(),
            "lighting": house.status()}


async def _media_lighting(body: MediaLightingRequest):
    return await house.set_media_lighting(body.on, source=body.source)


@router.post("/media-lighting")
async def post_media_lighting(body: MediaLightingRequest):
    """Home Assistant reports input_boolean.media_lighting — on every change
    and at its own start (spectra/services/house.py's MEDIA LIGHTING
    section). Idempotent and always 200; it never takes or releases the room
    and never writes a mode."""
    return await _media_lighting(body)


@router.put("/media-lighting")
async def put_media_lighting(body: MediaLightingRequest):
    return await _media_lighting(body)


@router.post("/voice")
async def post_voice(body: VoiceRequest):
    """Never waits: the voice pipeline calls this and moves on."""
    from spectra.services import house_voice
    res = house_voice.set_voice(body.state, source=body.source)
    if res.get("status") == "invalid":
        return JSONResponse(status_code=422, content={"detail": res["reason"], **res})
    return res


@router.post("/recheck")
async def post_recheck(body: RecheckRequest):
    from spectra.services import house_fixtures
    res = house_fixtures.recheck(body.fixtures)
    if res.get("status") == "invalid":
        return JSONResponse(status_code=422, content={"detail": res["reason"], **res})
    return res


class MainsRequest(BaseModel):
    fixtures: list[str] = []
    on: bool
    source: str = "ha"


@router.put("/mains")
async def put_mains(body: MainsRequest):
    """Home Assistant reports a fixture's MAINS supply switched (the kitchen
    sconces on light.dimmer_kitchen_sconce). OFF: no stream and no search
    while a mode drives the room. ON: cleared, and the fixtures are re-found
    at once (the recheck). Spectra never switches the mains itself."""
    from spectra.services import house_fixtures
    res = house_fixtures.set_mains(body.fixtures, body.on, source=body.source)
    if res.get("status") == "invalid":
        code = 404 if res.get("unknown") else 422
        return JSONResponse(status_code=code, content={"detail": res.get("reason"), **res})
    if not res["acting"]:
        res["note"] = f"recorded — not acted on: {house.inactive_reason()}"
    return res


@router.post("/mains")
async def post_mains(body: MainsRequest):
    return await put_mains(body)


@router.get("/settings")
async def get_settings() -> dict:
    return {"settings": house_store.load_library().settings.model_dump()}


@router.put("/settings")
async def put_settings(body: dict):
    # The merge/apply logic itself lives in house.apply_settings_patch — the
    # ONE house-settings writer, shared with Sonic's house_console.py (the
    # Sonic coverage audit build, 2026-10-06) so the two can never diverge
    # on what a settings save does.
    try:
        return await house.apply_settings_patch(dict(body or {}))
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"detail": str(exc)})


# ── house seasons: the dated overlay ──────────────────────────────────────

class SeasonRequest(BaseModel):
    season: Optional[str] = None
    clear: bool = False
    auto: Optional[bool] = None
    source: str = "spectra"


def validate_season(season: Season) -> tuple[list[str], list[str]]:
    """(problems, warnings), the same split validate_mode uses: a problem
    REFUSES the save because the season would silently do nothing or do
    something it must never do; a warning is something he may be part-way
    through authoring.

    The refusals are the design's two hard rules
    (spectra/services/seasons.py): a season may not set `music`,
    `music_hue`, `ha_aliases`, `id`, `name` or `transitions` on a mode, and
    it may not give colour or scene MOVEMENT to a mode he deliberately made
    static — his Night light, which runs while the house sleeps."""
    from spectra.services import color_sets, scene_store
    problems: list[str] = []
    warnings: list[str] = []
    mode_names = {m.name.strip().lower(): m for m in house_store.list_modes()}
    if not season.modes:
        warnings.append("this season does not overlay any mode, so turning it "
                        "on changes nothing")
    for name, ov in season.modes.items():
        mode = mode_names.get(name.strip().lower())
        if mode is None:
            warnings.append(f"no house mode is called {name!r}, so this "
                            f"overlay does nothing")
        if ov.is_empty:
            warnings.append(f"the overlay on {name!r} sets nothing")
        for pick in (ov.scenes or []):
            if scene_store.get_by_id(pick.scene_id) is None:
                problems.append(f"{name}: no scene {pick.scene_id!r}")
        for pick in (ov.color_sets or []):
            if color_sets.get_by_id(pick.card_id) is None:
                problems.append(f"{name}: no colour set or group "
                                f"{pick.card_id!r}")
        # THE SLEEP CLAUSE, at authoring time (AGENTS.md: a new automated
        # path that can touch light checks the gate BEFORE acting). A mode
        # that ignores music and never moves on its own is one he made quiet
        # for a reason; a season may change how it LOOKS but never set it
        # moving.
        if mode is not None and ov.flow is not None and ov.flow.moves_colour:
            f = mode.flow
            static = (f.scene_every_min <= 0 and f.journey_deg_per_min <= 0
                      and (f.colour_change != "reroll" or f.reroll_every_min <= 0))
            if mode.music == "ignore" and static:
                problems.append(
                    f"{name}: this mode ignores music and never changes on its "
                    f"own, so a season may not give it a scene clock, a colour "
                    f"journey or a colour re-roll")
        if ov.flow is not None and ov.flow.reroll_every_min is not None \
                and ov.flow.reroll_every_min > 0 and mode is not None \
                and ov.color_sets is None and not mode.color_sets:
            warnings.append(f"{name}: the overlay re-rolls colours but neither "
                            f"it nor the mode has colour sets to draw from")
    for w in season.windows:
        from spectra.services import season_clock
        if season_clock.resolve_window(w, 2027) is None:
            problems.append(f"the window {season_clock.window_words(w)!r} cannot "
                            f"be worked out")
    if season.auto and not season.windows:
        warnings.append("this season follows the date clock but has no dates, "
                        "so the clock never selects it")
    return problems, warnings


@router.get("/seasons")
async def get_seasons() -> dict:
    return {"seasons": [s.model_dump() for s in seasons_store.list_seasons()],
            "summary": seasons.summary(),
            "auto_enabled": seasons_store.auto_enabled(),
            "active_season_id": house_store.state().season_id}


@router.post("/seasons")
async def post_season(body: dict):
    raw = dict(body or {})
    modes_raw = raw.get("modes")
    named = sorted(
        {k for ov in modes_raw.values() if isinstance(ov, dict) for k in ov}
        & set(FORBIDDEN_KEYS)) if isinstance(modes_raw, dict) else []
    if named:
        return JSONResponse(status_code=422, content={
            "detail": "; ".join(f"a season may not set {k!r}: {FORBIDDEN_KEYS[k]}"
                                for k in named)})
    try:
        season = Season(**raw)
    except ValidationError as exc:
        return JSONResponse(status_code=422, content={
            "detail": "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                                for e in exc.errors())})
    problems, warnings = validate_season(season)
    if problems:
        return JSONResponse(status_code=422, content={"detail": "; ".join(problems),
                                                      "problems": problems})
    try:
        saved = seasons_store.put_season(season)
    except seasons_store.SeasonConflict as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc)})
    if saved.id == house_store.state().season_id:
        await house.tick()       # an edit to the season that is ON lands now
    return {"season": saved.model_dump(), "warnings": warnings}


@router.delete("/seasons/{season_id}")
async def delete_season(season_id: str):
    was_on = house_store.state().season_id == season_id
    if not seasons_store.delete_season(season_id):
        return JSONResponse(status_code=404, content={"detail": "no such season"})
    out: dict = {"deleted": season_id}
    if was_on:
        res = await seasons.set_season(clear=True, source="spectra")
        out["cleared"] = True
        out["seasons"] = res["seasons"]
    return out


@router.get("/season")
async def get_season() -> dict:
    return {"season": seasons.status(), "summary": seasons.summary()}


async def _select_season(body: SeasonRequest):
    out: dict = {}
    if body.auto is not None:
        out = await seasons.set_auto_enabled(body.auto)
        if body.season is None and not body.clear:
            return out
    res = await seasons.set_season(season=body.season, clear=body.clear,
                                  source=body.source)
    if res.get("status") == "unknown_season":
        return JSONResponse(status_code=404,
                            content={"detail": res["reason"], **res})
    if res.get("status") == "no_season_given":
        return JSONResponse(status_code=422,
                            content={"detail": res["reason"], **res})
    if out:
        res["auto_enabled"] = out.get("auto_enabled")
    return res


@router.post("/season")
async def post_select_season(body: SeasonRequest):
    """Home Assistant's own call too — see this module's "FOR HOME
    ASSISTANT" block for the rest_command payload. Idempotent, always 200
    with a status word, and it never takes or releases the room."""
    return await _select_season(body)


@router.put("/season")
async def put_select_season(body: SeasonRequest):
    return await _select_season(body)


@router.get("/targets")
async def get_targets() -> dict:
    from spectra.services import ambient, show_output
    out = show_output.list_targets()
    try:
        out["hue_areas"] = await ambient.list_groups()
    except Exception:                                    # noqa: BLE001
        out["hue_areas"] = []
    return out
