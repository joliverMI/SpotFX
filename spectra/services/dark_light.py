"""SPECTRA's global Default/Dark/Light room mode (day-one bar item,
SPECTRA_SPEC.md §9) — the room bar's three-way display-mode control
(room_controls.RoomControlState.display_mode).

THE DIRECT EQUIVALENT (D1 fidelity rule: exact where one exists). Legacy's
mechanism is services/display_mode.py + the LedFX-side `dark_lock` flag
(fx/virtuals.py CONFIG_SCHEMA, vendored verbatim — see fx/VENDOR.md): while a
virtual's `dark_lock` config is True, fx/effects/__init__.py's
Effect._apply_config hard-clamps background_color -> #000000 /
background_brightness -> 0 on EVERY write path that touches those keys, and
flipping the flag on immediately blacks whatever the virtual is showing
RIGHT NOW (fx/virtuals.py's update_config). This is the SAME vendored code
SPECTRA already writes through (spectra/services/fx_seam.py) — Dark mode
here is exactly that flag, toggled the same way legacy's own
services/display_mode.sync_dark_locks does, over fx_seam's ownership-routed
set_virtual_config (HTTP to the external LedFX pre-handover, in-process
facade once SPECTRA owns the lights — the same routing apply_writes uses).
The one exception is the new engine: while it holds the lights, fx_seam
reads nothing and a write shows only in the music show's turn, so
`reconcile()` takes the path in "WHILE THE NEW ENGINE HOLDS THE LIGHTS" at
the bottom of this file, which runs the same vendored flag on that engine.
Everything else here describes today's engine.

THREE-STATE REBUILD (2026-08-16, replacing the original bool): a scout
investigation (data/spectra-display-mode-three-state/report.md) found the
original two-state build was a mislabel, not a smaller-but-honest version —
`dark_mode_enabled=False` was called "Light" everywhere (code, API status
field, help text) but behaved as legacy's Default (nothing forced). Legacy's
actual Light — a configurable, always-on, immediately-repainted forced
background — was never built. This module now implements all three states
legacy has, keyed off `display_mode: "default" | "dark" | "light"`:

  "dark"    Exactly as before: dark_lock=True on every non-shielded
            virtual, hard-clamping background black at the LedFX layer.

  "light"   THE NEW HALF, and the priority one — his scenes all author dark
            colour sets, so without a forced Light state he has no
            before/after to test any of this against. Writes
            display_light_bg_color/_brightness (RoomControlState, legacy
            defaults #201830 @ 0.3) as background_color/background_
            brightness onto every non-shielded virtual's CURRENT live
            effect config, via fx_seam.get_virtuals() (read) + apply_writes
            (write, background fields merged into the read config — the
            running effect type and every foreground/other param are left
            untouched). UNCONDITIONAL — not gated on bridge.is_playing(),
            unlike the "default" repaint below. That gate exists because a
            *snapshot* replay is stale by the time it's forced back; a
            fresh "set background to X now" write is authoritative the
            instant it lands, the same reason Dark's own dark_lock push is
            never gated either. If Light were gated on playback he could
            never see it work while his music plays — which is the whole
            point of building it.

  "default" (his word "hybrid" — legacy's own Default: "leave backgrounds
            alone so the scene's own authored colour set shows through").
            dark_lock=False, and restores the pre-dark snapshot the SAME
            way the old bool's "off" did — see the snapshot section below.
            This is legacy's actual Default semantics, at legacy's actual
            name; nothing here changed behaviourally from what the original
            build's "off" state did, only the label and the API/help text
            calling it what it is.

  Snapshot-and-restore, not re-fire-the-last-Color-Set (default only).
  Legacy's own unlock is ALSO not self-restoring (services/display_mode.py:
  "Unlocking restores nothing by itself") — routers/control.py's POST
  /display-mode repaints by re-firing state.last_color_group_id/
  last_color_set_id at advance=0. SPECTRA has no equivalent "the room's
  last-fired Color Set, replayable without reshuffling" concept at the
  room-control layer (that idea belongs to the same retired per-node
  authoring world). What SPECTRA captures instead, right before locking
  dark, is the LIVE per-virtual effect (type + config) actually read back
  from fx_seam.get_virtuals() — closer to ground truth than "replay the
  last authored card" would be, since it's what was REALLY showing, not
  what was last intentionally fired. Persisted to DARK_LIGHT_SNAPSHOT_FILE
  (survives a SPECTRA restart while dark) and replayed via
  fx_seam.apply_writes() on the transition to "default" — itself the exact
  write path a normal scene fire already uses — BUT ONLY WHEN NOTHING LIVE
  IS ABOUT TO REPAINT IT ANYWAY: bridge.is_playing() (spectra/services/
  bridge.py) gates the repaint. The snapshot is a still frame from the
  moment dark was engaged — while music is actively playing, forcing that
  stale frame back is the same shape of mistake as Ambient holding the
  room static through a song: it imposes a frozen look on a room that
  should be tracking live music, right as the room's own automatic driver
  (scene_change_mode / trigger_engine / drift) is about to repaint it for
  real. dark_lock still clears either way (nothing stays forced black);
  only the STALE repaint is skipped, reported as
  `repaint_skipped: "music_playing"` in the reconcile result. With no
  music playing (or paused — the room-proof's own condition), there is no
  live driver about to repaint it, so the snapshot restore is the only way
  back and proceeds as before. bridge.is_playing() is Optional[bool]
  (shared with ambient_music_gate.py — None means no signal has arrived
  at all yet, e.g. a fresh bridge before the first broadcast); ONLY a
  confirmed True skips the repaint (`is bridge.is_playing() is True`,
  not a truthy check dressed up as one — None is falsy in Python too, so
  the effect is the same, but the intent is spelled out). Unlike
  ambient_music_gate's own fail-safe direction (an unknown read carries
  the existing hold forward, never acts), this repaint has no continuous
  state to carry forward — it fires once per transition to "default" — so
  an unresolved read defaults to PROCEEDING with the repaint, the choice
  that guarantees the room visually recovers from dark, rather than to
  caution. The pre-dark snapshot is cleared on every transition AWAY from
  "dark" (to "light" or "default" alike) — Light immediately overwrites
  the background with its own forced write, so the stale snapshot has
  nothing left to restore into once Light has run.

Shielded devices ARE ported verbatim, and apply to BOTH Dark and Light
(legacy's own semantics — a shielded device keeps its authored background
in either forced mode): dark_light_shield_categories (default ["Singles"],
legacy's own default) / dark_light_shield_virtuals on RoomControlState,
resolved the same way services/display_mode.shielded_virtuals() does
(category name -> member virtuals via the shared registry,
fx/device_model.get_virtuals_for_category — read-only, SPECTRA doesn't own
device_categories.json). A shielded virtual is walked on every reconcile
same as legacy's loop (not skipped outright) so it always lands dark_lock
False and is excluded from the Light write, regardless of the room's mode —
"keeps its own look regardless."

Orthogonal to Ambient, exactly like legacy (services/ambient_mode.py has
zero display_mode references, confirmed by grep) — and, since 2026-08-15,
composes with Ambient's own binary toggle and its separate music-pause
switch (ambient_enabled/ambient_on_music_pause, spectra/services/
ambient_music_gate.py).
Not a coincidence to preserve here: whenever a Hue device is ACTUALLY
frozen right now — "always" unconditionally, or "auto" while playback
reads confirmed-not-playing — that device's stream is driven by direct
bridge REST (spectra/services/ambient.py), bypassing LedFX/dark_lock
entirely, so toggling dark mode has no visible effect on it. The moment
that device ISN'T frozen ("off", or "auto" while confirmed playing), it's
LedFX-rendered like any other virtual and responds to dark_lock normally.
This module never reads Ambient's own state to decide any of this — the
orthogonality is a property of the write path (a frozen device never
reaches LedFX's effect config at all), not a rule either feature encodes
about the other, the same "compose for free by construction" shape
ambient_music_gate.py's own docstring found for the selection kernel. It
only ever shows on devices LedFX is actually rendering (WLED etc., or a
Hue device that isn't currently frozen).

Measurement note (mirrors docs/agents/spectra-engine-core.md's "Reading real Hue bulb state — don't
trust a raw CLIP light GET during a live entertainment stream" entry):
this module's own mechanism is LedFX-side — dark_lock + effect config on
/api/virtuals, read via fx_seam.get_virtuals() — never the Hue CLIP light
resource, which is Ambient's own instrument for a different subsystem
(REST-held bulbs, not a streamed scene). Verifying dark/light mode at the
bridges means reading LedFX's per-virtual state back, not the light
resource.

Verification is "read real state back," not "trust the POST" (the standing
lesson of every other partial-write defect this project has fixed — see
§51's Ambient confirmed-vs-attempted note): after pushing every dark_lock
change (and, in "light", every forced background write), one
fx_seam.get_virtuals() read confirms the ACTUAL resulting dark_lock per
virtual and, for Light, the actual background_color/background_brightness
landed on each written virtual; anything that doesn't match comes back
named in `unconfirmed`, never folded into a bigger "done" count.

HOUSE LIGHTING IS THE ONE EXCEPTION (2026-10-06, the Admiral's ruling:
"house lighting modes should override dark mode") — see `_house_driving()`'s
own docstring for the mechanism. While a house mode (spectra/services/
house.py) is actually governing the room's own look right now (not the
music "show" phase, not standby/off/refused), this module withholds every
active write it would otherwise make — the dark_lock push, Light's forced
background, and the "default"-mode stale-snapshot repaint — on EVERY
virtual, the same way it already withholds them on a shielded one. The
STORED display_mode setting is never changed by this; it simply doesn't
apply while a house mode drives, and house.py's own `_enter`/`_hand_in`/
`_go_inactive` hooks call `reconcile()` again, with the room's current
stored display_mode, every time its own driving state flips — which is
what makes dark_lock reassert itself the instant music takes the room
back from a resting mode, with no PUT required. Mirrors Force Colour's
`origin != "house"` exception one axis over (spectra/services/
force_color.py) — a "calm"/"ignore" house mode keeps its look through
music exactly like it keeps its scene (house.scene_deferral), so it
counts as driving even while music plays; a "show" mode only while it is
actually resting.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
from typing import Optional

from spectra import config, engine_port
from spectra.services import fx_seam

logger = logging.getLogger(__name__)


def _log_failure(message: str, *args) -> None:
    """Log the exception being handled. A seam refusal (the room released, or
    a handover in flight) is expected while the lights are not SPECTRA's, so
    it is logged as information, never as an ERROR with a traceback for each
    virtual; anything else keeps its traceback."""
    exc = sys.exc_info()[1]
    if isinstance(exc, (fx_seam.RoomReleased, fx_seam.HandoverInProgress)):
        logger.info(message + " — refused, the room is not SPECTRA's right now: %s",
                    *args, exc)
    else:
        logger.exception(message, *args)

_lock: Optional[asyncio.Lock] = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def _load_snapshot() -> dict:
    path = config.DARK_LIGHT_SNAPSHOT_FILE
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("dark/light: unreadable snapshot %s — treating as empty", path)
        return {}


def _save_snapshot(snapshot: dict) -> None:
    path = config.DARK_LIGHT_SNAPSHOT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _clear_snapshot() -> None:
    try:
        config.DARK_LIGHT_SNAPSHOT_FILE.unlink()
    except FileNotFoundError:
        pass


# ── THE PRE-LIGHT BACKGROUND (Light Show room proof D3, 2026-10-04) ─────────
#
# Light paints its forced background onto each virtual's live effect, and
# the pre-dark snapshot above never covered it — so leaving Light restored
# the SETTING and left the paint (End show reported "display mode
# restored" while the TV carrier still held #cd78db @ 0.3). Before the first
# Light write we remember each virtual's own background_color/
# background_brightness, and on the way back to "default" we put those two
# fields back onto the CURRENT live config — only where the background is
# still exactly what Light wrote (a scene fire since then authored its own,
# and that one wins). Two fields, never the whole config, so the restore is
# never a stale still frame and needs no playback gate.

_BG_KEYS = ("background_color", "background_brightness")
_BG_FALLBACK = {"background_color": "#000000", "background_brightness": 1.0}


def _light_snapshot_path():
    p = config.DARK_LIGHT_SNAPSHOT_FILE
    return p.with_name(p.stem + "_pre_light.json")


def _load_light_snapshot() -> dict:
    path = _light_snapshot_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("dark/light: unreadable pre-light snapshot %s", path)
        return {}


def _save_light_snapshot(snap: dict) -> None:
    path = _light_snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _clear_light_snapshot() -> None:
    try:
        _light_snapshot_path().unlink()
    except FileNotFoundError:
        pass


async def _set_dark_lock(virtual_id: str, locked: bool,
                         background_fade_s: Optional[float]) -> None:
    from spectra.engine_port import light_engine
    from spectra.engine_port import messages as port
    await light_engine().apply(port.SetGroupConfig(
        port.plain_copy(virtual_id), {"dark_lock": bool(locked)},
        background_fade_s=background_fade_s))


async def _restore_pre_light(virtual_ids: list[str], shielded: set[str],
                             background_fade_s: Optional[float] = None) -> list[str]:
    snap = _load_light_snapshot()
    if not snap:
        return []
    try:
        live = await fx_seam.get_virtuals()
    except Exception:
        _log_failure("dark/light: could not read live virtuals to undo Light")
        return []
    writes = []
    for vid, entry in snap.items():
        if vid not in virtual_ids or vid in shielded:
            continue
        effect = (live.get(vid) or {}).get("effect") or {}
        if not effect.get("type"):
            continue
        cfg = dict(effect.get("config") or {})
        painted = entry.get("painted") or {}
        if any(cfg.get(k) != painted.get(k) for k in _BG_KEYS):
            continue            # repainted since Light — that paint wins
        before = entry.get("before") or {}
        writes.append({"virtual_id": vid, "effect_type": effect["type"],
                       "config": {k: before.get(k, _BG_FALLBACK[k])
                                  for k in _BG_KEYS}})
    restored: list[str] = []
    if writes:
        try:
            await engine_port.apply_writes(writes,
                                           background_fade_s=background_fade_s)
            restored = [w["virtual_id"] for w in writes]
        except Exception:
            _log_failure("dark/light: putting back the pre-Light background failed")
            return []
    _clear_light_snapshot()
    return restored


def _shielded_set(shield_categories: list[str], shield_virtuals: list[str],
                  engine=None) -> set[str]:
    if engine is None:
        from spectra.engine_port import light_engine
        engine = light_engine()
    out = {str(v) for v in shield_virtuals}
    for name in shield_categories:
        out.update(engine.category_groups(str(name)))
    return out


def _house_driving() -> bool:
    """True while a house lighting mode currently governs the room's own
    look (spectra/services/house.py's `house_overrides_display`) — the
    Admiral's ruling, 2026-10-06: "house lighting modes should override
    dark mode." While this is True, every active write this module makes
    (the dark_lock push, Light's forced background) and every restore it
    would otherwise make (the "default" snapshot repaint) is withheld for
    EVERY virtual, exactly as if the whole room were shielded — a house
    mode's look is the room's authored content for as long as it drives,
    the same reasoning `bridge.is_playing()` already uses to skip a stale
    default-mode repaint below. The STORED display_mode setting is never
    touched by this — it simply doesn't apply while a house mode drives,
    and reasserts itself (dark_lock included) the instant house.py's own
    `_enter`/`_hand_in`/`_go_inactive` hooks call `reconcile()` again as
    its driving state flips. Lazy import, like every other cross-module
    reference in this file (see docs/agents/spectra-engine-core.md's light-mode-fix-import-crash
    entry) — house.py has no reciprocal import of this module at module
    scope either. Never raises: an unreadable house state is read as "not
    driving", so Dark/Light simply applies as it always has."""
    try:
        from spectra.services import house
        return house.house_overrides_display()
    except Exception:
        logger.exception("dark/light: could not read house state — not treating "
                         "it as driving")
        return False


async def reconcile(mode: str, shield_categories: list[str], shield_virtuals: list[str],
                    light_bg_color: str = "#201830",
                    light_bg_brightness: float = 0.3,
                    fade_s: Optional[float] = None) -> dict:
    """Drive the room's display_mode to `mode` ("default" | "dark" |
    "light"). Locked so rapid switches / a shield-list edit racing a mode
    flip can't interleave and fight over the same snapshot. Never raises —
    a mid-handover refusal or an unreachable LedFX still leaves the
    room-control save itself succeeding (state is the durable record even
    when nothing could be driven live), same posture as ambient.reconcile().

    THE BACKGROUND FADES (fx/background_fade.py): every background this
    call changes — Dark's clamp, Light's forced paint, the way back — lands
    as a colour-wheel fade on the fixture, over `fade_s` seconds (a Light
    Show Display-mode step's own length) or, when None, the room's
    background_fade_s. A switch arriving mid-fade picks up from the colour
    on the fixture right now."""
    from spectra.engine_port import light_engine
    async with _get_lock():
        try:
            engine = light_engine()
            impl = (_reconcile_on_engine if _on_other_engine(engine)
                    else _reconcile_impl)
            result = await impl(
                mode, shield_categories, shield_virtuals, light_bg_color,
                light_bg_brightness,
                background_fade_s=(None if fade_s is None
                                   else max(0.0, float(fade_s))))
            if result.get("status") in ("default", "dark", "light"):
                result["fade_s"] = (light_engine().background_fade_s()
                                    if fade_s is None else float(fade_s))
            return result
        except fx_seam.RoomReleased:
            logger.warning("dark/light: room released — state saved, no lights touched")
            return {"status": "released"}
        except fx_seam.HandoverInProgress:
            logger.warning("dark/light: handover in flight — state saved, no lights touched")
            return {"status": "handover-in-progress"}
        except Exception as exc:
            logger.exception("dark/light: reconcile failed")
            return {"status": "failed", "error": str(exc)}


async def _reconcile_impl(mode: str, shield_categories: list[str],
                          shield_virtuals: list[str], light_bg_color: str,
                          light_bg_brightness: float,
                          background_fade_s: Optional[float] = None) -> dict:
    from spectra.engine_port import light_engine
    virtual_ids = light_engine().all_groups()
    # A SCOPED TAKE (spectra/services/take_scope.py) brought up only some
    # virtuals; Dark/Light must not write the others — a write onto a held-
    # back virtual that still holds its stored effect can be "repaired"
    # into rendering by the facade (fx/facade.py _verify_effect_took).
    from spectra.services.live_host import live
    if live.scope is not None:
        virtual_ids = [v for v in virtual_ids if v in live.scope]
    if not virtual_ids:
        return {"status": "no-devices"}
    shielded = _shielded_set(shield_categories, shield_virtuals)
    # HOUSE LIGHTING OVERRIDE (2026-10-06) — see _house_driving()'s own
    # docstring. Treated exactly like an extra, dynamically-computed
    # shielded set for the duration of this one call.
    house_held = set(virtual_ids) if _house_driving() else set()

    snapshot: dict = {}
    if mode == "dark":
        snapshot = _load_snapshot()
        if not snapshot:
            live = await fx_seam.get_virtuals()
            snapshot = {
                vid: {"type": live[vid]["effect"]["type"],
                      "config": live[vid]["effect"]["config"]}
                for vid in virtual_ids
                if vid not in shielded and (live.get(vid) or {}).get("effect", {}).get("type")
            }
            if snapshot:
                _save_snapshot(snapshot)
    else:
        snapshot = _load_snapshot()

    for vid in virtual_ids:
        want = (mode == "dark") and vid not in shielded and vid not in house_held
        try:
            await _set_dark_lock(vid, want, background_fade_s)
        except Exception:
            _log_failure("dark/light: dark_lock push failed for '%s' (want %s)",
                         vid, want)

    restored: list[str] = []
    lit: list[str] = []
    repaint_skipped: Optional[str] = None

    if mode == "light":
        # THE forced state (see module docstring) — write the configured
        # background onto every non-shielded virtual's CURRENT live effect,
        # unconditionally. Not gated on bridge.is_playing(): a fresh
        # "set background to X now" write is authoritative the instant it
        # lands, unlike the stale snapshot the "default" branch below has
        # to gate.
        try:
            live = await fx_seam.get_virtuals()
        except Exception:
            _log_failure("dark/light: could not read live virtuals for the light write")
            live = {}
        writes = []
        pre_light = _load_light_snapshot()
        for vid in virtual_ids:
            if vid in shielded or vid in house_held:
                continue
            effect = (live.get(vid) or {}).get("effect") or {}
            effect_type = effect.get("type")
            if not effect_type:
                continue
            cfg = dict(effect.get("config") or {})
            # Remember what was there BEFORE the first Light paint (a second
            # Light write keeps the original "before", never Light's own).
            # Coming from Dark, the live config is CLAMPED black — the true
            # "before" is the pre-dark snapshot's.
            entry = pre_light.get(vid)
            source = ((snapshot.get(vid) or {}).get("config")
                      if snapshot.get(vid) else cfg)
            before = (entry or {}).get("before") if entry else \
                {k: source[k] for k in _BG_KEYS if k in source}
            cfg["background_color"] = light_bg_color
            cfg["background_brightness"] = light_bg_brightness
            pre_light[vid] = {"before": before,
                              "painted": {k: cfg[k] for k in _BG_KEYS}}
            # ONLY the two background keys: a write naming the effect's
            # other colour keys recreates it (the facade's colour-key
            # crossfade), which would swap the background's own wheel fade
            # for the virtual's stored crossfade.
            writes.append({"virtual_id": vid, "effect_type": effect_type,
                           "config": {k: cfg[k] for k in _BG_KEYS}})
        if writes:
            _save_light_snapshot(pre_light)
            try:
                await engine_port.apply_writes(writes,
                                               background_fade_s=background_fade_s)
                lit = [w["virtual_id"] for w in writes]
            except Exception:
                _log_failure("dark/light: forcing the light background failed")
        _clear_snapshot()
    elif mode == "default":
        if snapshot:
            from spectra.services.engine import bridge
            if house_held:
                # A house lighting mode governs the room right now — the
                # same "something live is about to repaint it anyway"
                # reasoning the music-playing check below already uses.
                # Forcing the stale pre-dark snapshot back would stomp the
                # house mode's own authored look with whatever was showing
                # before Dark was ever engaged.
                repaint_skipped = "house_mode"
                logger.info("dark/light: a house lighting mode governs the room — "
                           "skipping the stale pre-dark repaint, its own look stands")
            elif bridge.is_playing() is True:
                # Music is live right now — the snapshot is a still frame
                # from the moment dark was engaged, already stale. Forcing
                # it back is the same mistake as Ambient holding the room
                # static through a song: it imposes a frozen look on a room
                # that should be tracking live music. Leave it to the
                # room's own automatic driver (scene_change_mode /
                # trigger_engine / drift) to repaint it on its own next
                # fire — dark_lock is already cleared above, so nothing is
                # left forced black, just not yet repainted.
                repaint_skipped = "music_playing"
                logger.info("dark/light: music is playing — skipping the stale "
                           "pre-dark repaint, the room's own live show repaints "
                           "it on its next natural fire")
            else:
                # Dark only ever took the BACKGROUND. Where the effect still
                # showing is the one the snapshot caught, put back just
                # those two keys, so the way out of Dark is the same wheel
                # fade as the way in; where a different effect is showing,
                # the whole snapshot is replayed as before (an effect
                # switch rides the virtual's own crossfade).
                try:
                    live_now = await fx_seam.get_virtuals()
                except Exception:
                    _log_failure("dark/light: could not read live virtuals "
                                 "before the repaint — replaying whole configs")
                    live_now = {}
                writes = []
                for vid, snap in snapshot.items():
                    if vid not in virtual_ids or vid in shielded or vid in house_held:
                        continue
                    live_type = (((live_now.get(vid) or {}).get("effect") or {})
                                 .get("type"))
                    cfg = snap["config"] or {}
                    if live_type == snap["type"] and any(k in cfg for k in _BG_KEYS):
                        writes.append({"virtual_id": vid, "effect_type": snap["type"],
                                       "config": {k: cfg[k] for k in _BG_KEYS
                                                  if k in cfg}})
                    else:
                        writes.append({"virtual_id": vid, "effect_type": snap["type"],
                                       "config": snap["config"]})
                if writes:
                    try:
                        await engine_port.apply_writes(writes,
                                                       background_fade_s=background_fade_s)
                        restored = [w["virtual_id"] for w in writes]
                    except Exception:
                        _log_failure("dark/light: repaint after unlock failed")
            _clear_snapshot()
        # AFTER the pre-dark replay, which may itself carry Light's paint.
        restored_pre_light = await _restore_pre_light(virtual_ids, shielded | house_held,
                                                 background_fade_s)
        restored = sorted(set(restored) | set(restored_pre_light))

    # Verify at the bridge — read the ACTUAL resulting state back rather
    # than trusting the POSTs above landed.
    try:
        live_after = await fx_seam.get_virtuals()
    except Exception:
        _log_failure("dark/light: could not read back virtuals to confirm")
        live_after = {}
    locked: list[str] = []
    unconfirmed: set[str] = set()
    for vid in virtual_ids:
        want = (mode == "dark") and vid not in shielded and vid not in house_held
        actual = bool((live_after.get(vid) or {}).get("config", {}).get("dark_lock", False))
        if actual == want:
            if want:
                locked.append(vid)
        else:
            unconfirmed.add(vid)

    for vid in lit:
        cfg = ((live_after.get(vid) or {}).get("effect") or {}).get("config") or {}
        color_ok = cfg.get("background_color") == light_bg_color
        try:
            bright_ok = abs(float(cfg.get("background_brightness")) - light_bg_brightness) < 1e-6
        except (TypeError, ValueError):
            bright_ok = False
        if not (color_ok and bright_ok):
            unconfirmed.add(vid)

    result: dict = {
        "status": mode,
        "locked": sorted(locked),
        "shielded": sorted(shielded & set(virtual_ids)),
    }
    if house_held:
        result["house_overridden"] = sorted(house_held)
    if mode == "default":
        result["restored"] = sorted(restored)
        if repaint_skipped:
            result["repaint_skipped"] = repaint_skipped
    if mode == "light":
        result["lit"] = sorted(lit)
    if unconfirmed:
        result["unconfirmed"] = sorted(unconfirmed)
        logger.error("dark/light: %d virtual(s) not confirmed for mode=%s: %s",
                     len(unconfirmed), mode, sorted(unconfirmed))
    return result


# ── WHILE THE NEW ENGINE HOLDS THE LIGHTS ──────────────────────────────────
#
# While the ownership record names `engine`, light_engine() is the music
# show's program on the new engine (spectra/engine_port/remote.py). fx_seam
# refuses every read of the lights then, and the engine shows a base write
# only in the music show's turn, so this path never reads the lights. It
# plans from what the music program last told them (RemoteEngine.state, a
# ShowState) and writes through the port's reply face:
#
#   * a write made outside the music show's turn is kept in that state and
#     answered not-your-turn or not-ready: it shows when the turn starts. In
#     a quiet house nothing changes until music plays (his choice), and the
#     result names those groups in `waits_for_music`.
#   * the engine starts each turn from nothing the last holder left, and the
#     state goes out whole at each turn start, dark_lock with it.
#     turn_start_writes() runs just before (RemoteEngine's `standing`): it
#     puts the stored mode into the state, as house.py's resync applies it
#     again when music takes the room on today's engine, so a mode chosen
#     before the switch or before this process started shows too.
#   * Dark takes no pre-dark snapshot. The state keeps each effect's own
#     background (the engine's clamp never reaches it), so it is that
#     background that comes back at the next turn start, never a still
#     frame. Within the turn a background stays clamped black until the
#     show's next fire, as today's engine leaves it while music plays.
#   * a house mode's look is the house show's turn on that engine, so the
#     house override needs no check here: the music show has no turn then,
#     and what this path writes waits for it.
#   * the result is the engine's own answer to each write, in place of
#     today's read-back: `unconfirmed` names the groups whose write it
#     refused for any other reason.
#   * the shield's categories are the engine's catalogue's names. One it
#     does not know is named in `unknown_shield_categories` and spares the
#     groups this process's own device model lists under it (_engine_shield).
#   * a scoped take's `live.scope` is not consulted, as _reconcile_impl
#     does: it narrows this process's own render stack, which drives no
#     light while the other engine holds them.


def _on_other_engine(engine) -> bool:
    from spectra.engine_port.remote import RemoteEngine
    return isinstance(engine, RemoteEngine)


def _engine_shield(shield_categories: list[str], shield_virtuals: list[str],
                   engine) -> tuple[set[str], list[str]]:
    """The groups Dark and Light leave alone on the new engine, and the
    shield categories its catalogue does not know. Such a category, a
    Singles the engine names otherwise, keeps the groups this process's own
    device model lists under it: a name the two catalogues disagree on
    never darkens the lights it was set to spare."""
    known = {str(c.get("name")) for c in engine.categories()}
    unknown = [str(n) for n in shield_categories if str(n) not in known]
    shielded = _shielded_set(shield_categories, shield_virtuals, engine)
    for name in unknown:
        shielded.update(engine.own_category_groups(name))
    return shielded, unknown


def unknown_shield_categories() -> list[str]:
    """The shield categories the engine holding the lights does not know,
    for the stored Dark or Light: what a turn start applies without a Mode
    press to report it. Empty in Hybrid and on today's engine."""
    from spectra.engine_port import light_engine
    from spectra.services.room_controls import load_room_controls
    engine = light_engine()
    # Before the file read: the status poll asks this on today's engine too.
    if not _on_other_engine(engine):
        return []
    controls = load_room_controls()
    if controls.display_mode not in ("dark", "light"):
        return []
    return _engine_shield(controls.dark_light_shield_categories,
                          controls.dark_light_shield_virtuals, engine)[1]


def _lock_writes(engine, groups: list[str], want_locked: set[str],
                 background_fade_s: Optional[float],
                 only_changes: bool) -> tuple[list, list[str]]:
    """dark_lock for each group: every group when a mode is chosen, as
    today's path pushes it; at a turn start, only where the state does not
    already name the wanted value. A group the state names nothing for gets
    it too: the engine should start the turn unlocked, but a lock can
    outlive this process, as when it starts again in the middle of the
    music show's turn. Also returns the groups whose lock this lifts."""
    from spectra.engine_port import messages as port
    writes, lifted = [], []
    for group in groups:
        want = group in want_locked
        told = engine.state.group_config(group).get("dark_lock")
        if only_changes and told is not None and bool(told) == want:
            continue
        held = bool(told)
        writes.append(port.SetGroupConfig(port.plain_copy(group), {"dark_lock": want},
                                          background_fade_s=background_fade_s))
        if held and not want:
            lifted.append(group)
    return writes, lifted


def _light_paint(engine, groups: list[str], shielded: set[str], light_bg_color: str,
                 light_bg_brightness: float, only_changes: bool) -> list[dict]:
    """Light's background onto each unshielded group's effect in the state,
    the two background keys only (the same reason as today's path). The
    pre-Light background is remembered before the first paint, from the
    state, which Dark's clamp never reaches."""
    painted = {"background_color": light_bg_color,
               "background_brightness": light_bg_brightness}
    pre_light = _load_light_snapshot()
    writes = []
    for group in groups:
        if group in shielded:
            continue
        held = engine.state.effect(group)
        if held is None:
            continue
        effect_type, cfg = held
        if only_changes and all(cfg.get(k) == painted[k] for k in _BG_KEYS):
            continue
        entry = pre_light.get(group)
        before = (entry or {}).get("before") if entry else \
            {k: cfg[k] for k in _BG_KEYS if k in cfg}
        pre_light[group] = {"before": before, "painted": dict(painted)}
        writes.append({"virtual_id": group, "effect_type": effect_type,
                       "config": dict(painted)})
    if writes:
        _save_light_snapshot(pre_light)
    return writes


def _light_undo(engine, groups: list[str], shielded: set[str]) -> list[dict]:
    """The pre-Light background back onto each group whose effect in the
    state still wears Light's paint (a fire since then authored its own,
    and that one wins); the pre-Light record is let go."""
    snap = _load_light_snapshot()
    writes = []
    for group, entry in snap.items():
        if group not in groups or group in shielded:
            continue
        held = engine.state.effect(group)
        if held is None:
            continue
        effect_type, cfg = held
        painted = entry.get("painted") or {}
        if any(cfg.get(k) != painted.get(k) for k in _BG_KEYS):
            continue
        before = entry.get("before") or {}
        writes.append({"virtual_id": group, "effect_type": effect_type,
                       "config": {k: before.get(k, _BG_FALLBACK[k]) for k in _BG_KEYS}})
    _clear_light_snapshot()
    return writes


def turn_start_writes(engine) -> list:
    """What the stored display mode wants in the music show's state as its
    turn starts (RemoteEngine's `standing`): Dark's dark_lock and Light's
    background where the state does not hold them already. Nothing in Hybrid,
    as house.py's resync does nothing there. Synchronous, and never sent
    from here: the remote engine notes these in the state it is about to
    send."""
    from spectra.engine_port import messages as port
    from spectra.services.room_controls import load_room_controls
    controls = load_room_controls()
    mode = controls.display_mode
    if mode not in ("dark", "light"):
        return []
    groups = list(engine.all_groups())
    shielded, unknown = _engine_shield(controls.dark_light_shield_categories,
                                       controls.dark_light_shield_virtuals, engine)
    if unknown:
        logger.warning("dark/light: the new engine has no shield category named %s; "
                       "%s spares the groups this process lists under it",
                       ", ".join(unknown), mode)
    want_locked = {g for g in groups if g not in shielded} if mode == "dark" else set()
    out: list = []
    locks, _lifted = _lock_writes(engine, groups, want_locked, None, only_changes=True)
    out += locks
    if mode == "light":
        paint = _light_paint(engine, groups, shielded, controls.display_light_bg_color,
                             controls.display_light_bg_brightness, only_changes=True)
        if paint:
            out.append(port.SetEffects(port.group_writes(paint)))
    if out:
        logger.info("dark/light: the music show's turn starts; %s goes out with it "
                    "on %d write(s)", mode, len(out))
    return out


async def _reconcile_on_engine(mode: str, shield_categories: list[str],
                               shield_virtuals: list[str], light_bg_color: str,
                               light_bg_brightness: float,
                               background_fade_s: Optional[float] = None) -> dict:
    from spectra.engine_port import light_engine
    from spectra.engine_port import messages as port
    from spectra.engine_port.remote import KEPT_CODES
    engine = light_engine()
    groups = list(engine.all_groups())
    if not groups:
        return {"status": "no-devices"}
    shielded, unknown = _engine_shield(shield_categories, shield_virtuals, engine)
    want_locked = {g for g in groups if g not in shielded} if mode == "dark" else set()

    # Planned whole before anything is sent: a turn start between two
    # writes reads the same state.
    sends: list[tuple[str, object, list[str]]] = []
    locks, lifted = _lock_writes(engine, groups, want_locked, background_fade_s,
                                 only_changes=False)
    sends += [("lock", msg, [msg.group]) for msg in locks]
    paint: list[dict] = []
    if mode == "light":
        paint = _light_paint(engine, groups, shielded, light_bg_color,
                             light_bg_brightness, only_changes=False)
    elif mode == "default":
        paint = _light_undo(engine, groups, shielded)
    if paint:
        sends.append(("paint", port.SetEffects(port.group_writes(paint),
                                               background_fade_s=background_fade_s),
                      [w["virtual_id"] for w in paint]))
    if mode != "dark":
        # Leaving Dark: nothing on this engine replays a pre-dark snapshot,
        # and one left from today's engine would be a still frame later.
        _clear_snapshot()

    async def send(msg):
        if isinstance(msg, port.SetGroupConfig):
            return await engine.set_group_config(msg)
        return await engine.set_effects(msg)

    answers = await asyncio.gather(*(send(msg) for _what, msg, _g in sends),
                                   return_exceptions=True)
    shown: dict[str, set[str]] = {"lock": set(), "paint": set()}
    waiting: set[str] = set()
    refused: set[str] = set()
    for (what, _msg, names), answer in zip(sends, answers):
        if isinstance(answer, BaseException):
            logger.error("dark/light: the engine's answer to a %s write could not be "
                         "read: %s", what, answer)
            refused.update(names)
        elif answer.ok:
            shown[what].update(names)
        elif answer.refusal.code in KEPT_CODES:
            waiting.update(names)
        else:
            logger.error("dark/light: the engine refused a %s write for %s: %s: %s",
                         what, names, answer.refusal.code, answer.refusal.detail)
            refused.update(names)

    result: dict = {
        "status": mode,
        "locked": sorted(shown["lock"] & want_locked),
        "shielded": sorted(shielded & set(groups)),
    }
    if mode == "default":
        result["restored"] = sorted(shown["paint"])
        if set(lifted) & shown["lock"]:
            # Out of Dark in the music show's turn: the backgrounds stay
            # clamped black until its next fire, as on today's engine while
            # music plays.
            result["repaint_skipped"] = "music_playing"
    if mode == "light":
        result["lit"] = sorted(shown["paint"])
    if waiting:
        result["waits_for_music"] = sorted(waiting)
        logger.info("dark/light: %s waits for the music show's turn on %d group(s)",
                    mode, len(waiting))
    if refused:
        result["unconfirmed"] = sorted(refused)
        logger.error("dark/light: %d group(s) not confirmed for mode=%s: %s",
                     len(refused), mode, sorted(refused))
    if unknown:
        result["unknown_shield_categories"] = unknown
        logger.warning("dark/light: the new engine has no shield category named %s; "
                       "%s spares the groups this process lists under it",
                       ", ".join(unknown), mode)
    return result
