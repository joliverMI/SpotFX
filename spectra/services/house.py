"""HOUSE LIGHTING — the resting layer (phase 1 of /home/javi/fleet-spotfx/
data/standard-lighting-plan/report.md, §4; his ask 2026-10-04: "I'd like to
use spectra as my standard lighting engine, not just for music").

A HOUSE MODE (spectra/models/house_mode.py) is what the room looks like when
nothing more specific is happening. This module applies the one that is set.

═══ INERT UNLESS SPECTRA HOLDS THE ROOM AND A MODE IS SET ═══

Home Assistant still drives his lights until phase 2 (River's seam), so this
layer does NOTHING — no write of any kind, no cap, no Hue directive — unless
both are true: a mode is set (house_state.json) AND `show_output.
ownership_refusal()` is None (SPECTRA owns the lights, the live stack is up,
the engine is live). Setting a mode while the room is released only records
it; it applies the moment SPECTRA holds the room. It never takes or releases
the room and has no code that could.

PHASE 4 ADDED A THIRD CONDITION — THE CUTOVER SWITCH (HouseSettings.enabled,
default OFF). Once his modes exist, Home Assistant's lighting_mode maps to
one every five minutes, so without the switch his next music take would run
under a house mode (Hue held at the mode's look, WLED power switched,
Away silencing the music) before River has cut a single HA writer over.
Off, gate() answers ("off", ...): HA's word is still recorded and mapped,
the status still names the mode, and nothing reaches a fixture.

A preview, a camera run or a night run holding the room puts the layer on
STANDBY — and a NIGHT RUN IS ASKED ABOUT BEFORE OWNERSHIP IS (HOUS-372-7
item 1): a night's quiet redarken never takes the room, it puts the engine
on paper over a room SPECTRA keeps, so `ownership_refusal()` answers
"the engine is on paper" and the old order made this layer REFUSE and let
the whole mode go. See `gate()` and `show_output.night_redarken_active()`.
STANDBY (`show_output.standdown_reason()`): no writes at all, frame-rate caps
lifted, the per-device output layer suspended by the Light Show's supervisor
— except under a colour-set preview on its own, which keeps the base levels
and off fixtures in force so the preview shows the room at its own
brightness (`show_output.suspension_reason`). When the hold ends the mode is
re-asserted (its scene kept if it is still showing).

═══ PRECEDENCE — a higher layer wins; removing it shows the one below ═══

  Light Show holds/levels/flashes   show_output's own holds sit ABOVE the
                                    base layer this module pushes (base ×
                                    show Level; a show hold wins the state)
  Force Scene                       his pin: the mode does not fire a
                                    scene while a scene is pinned
  the music show                    see MUSIC below
  the mode                          this module

FORCE COLOUR IS THE ONE EXCEPTION (2026-10-05, the Admiral's ruling: "house
modes must ignore Force Colour and use their own colour sets") — it no
longer sits in this table at all. A resting mode picks its own colours
exactly as if nothing were pinned; see `_apply_scene_and_colour`'s own
docstring and `force_color.py`'s "HOUSE LIGHTING IS THE ONE EXCEPTION"
section for the mechanism. The pin keeps governing everything else
(music/trigger-driven colour selection, an explicit human press) — only a
resting house mode's own colours are unaffected by it.

SO IS THE GLOBAL DARK/LIGHT DISPLAY MODE (2026-10-06, the Admiral's
ruling: "house lighting modes should override dark mode") — not a layer
in this table either. While this module governs the room, it renders its
own look exactly as authored; `dark_light.py` does not dim it or force a
background onto it. See `house_overrides_display()`'s own docstring and
`dark_light.py`'s "HOUSE LIGHTING IS THE ONE EXCEPTION" section for the
mechanism.

The base layer is pushed into show_output (not fx/device_output directly):
the output layer keeps ONE target per device, so two writers would clobber
each other. End show therefore fades back to the mode, not to an undimmed
picture.

═══ WHAT A MODE DOES WHILE IT RESTS ═══

  * per-fixture LEVEL / OFF   show_output.set_base — faded over the glide
  * a HELD COLOUR             show_output.set_base's "steady" state, from a
                              fixture override's `color` (HOUS-413-1). It is
                              part of THIS layer, not an overlay above it,
                              which is what makes every precedence question
                              answer itself — see `held_colour_stamp()` and
                              `build_plan()`
  * frame-rate CAPS           fx/device_rate.py (VENDOR #43) — only lowers,
                              and only ONCE THE ENTRY'S GLIDE HAS FINISHED
                              (_enter's own "THE RESTING CAPS LAND AFTER THE
                              GLIDE": a resting energy ceiling must not
                              render the hand-over into or out of the mode)
  * MOTION                    the effect's registry-tagged motion param
                              (config/effect_params.json "motion": true),
                              written as a glide AND carried into the
                              conductor's baseline (on_surge), so drift and
                              the param watchdog agree with it
  * SCENES                    drawn from the mode's pool by weight through
                              scene_sequencer.fire_scene_by_id (origin
                              "house", the mode's glide as transition_ms) —
                              on entry, then every flow.scene_every_min.
                              A scene already showing that is in the new
                              mode's pool is KEPT, so two modes sharing a
                              scene change by a pure glide.
  * COLOURS                   DRIFT (flow.colour_change "drift", the
                              default): the colour journey walks ONLY the
                              mode's sets (groups expanded to members) at
                              the mode's pace (journey_override, read by
                              the conductor). RE-ROLL (the Admiral,
                              2026-12-01 — "I don't want it to drift
                              because I don't want them to blend. I want
                              them to discretely change"): the journey is
                              HELD (journey_override hands the conductor
                              0 deg/min, which is its own "the walk holds"
                              case) and `_reroll_colour` instead draws a
                              different card from the mode's own pool
                              every flow.reroll_every_min and lands it as
                              ONE fade of flow.reroll_fade_s. Either way,
                              on entry a set from the pool is landed as a
                              GLIDE unless one already shows.

                              A re-roll fires ONLY while the mode actually
                              rests with nothing else holding the room
                              (_reroll_pause_reason); while something does,
                              the clock SLIDES rather than banking a
                              backlog, so the room never bursts through
                              several re-rolls when the hold ends. The
                              clock is in-memory and restarts from the
                              entry, exactly like the scene flow clock, so
                              a Spectra restart waits a full interval
                              instead of re-rolling on its first tick.
  * THE SEASON                a dated OVERLAY on everything above
                              (spectra/services/seasons.py; the Admiral,
                              2026-12-01). While one is on, the mode this
                              module applies is his authored mode with the
                              season's scene pool, colour pool, fixture
                              hooks, Hue looks and flow numbers laid over a
                              COPY — `current_mode()` is the one place that
                              happens, and `house_modes.json` is never
                              written, so turning the season off restores
                              his look exactly. A season never changes WHICH
                              mode is set, never touches `music`/
                              `music_hue`/`ha_aliases`/`transitions`, and
                              never paints a mode he made quiet (that
                              module's "QUIET MODES" section).
  * HUE                       hue_directive — per-area colour temperature /
                              colour / off held over the bridge by
                              ambient_music_gate, never streamed; a mode
                              with no Hue looks leaves Hue to the Hue Hold
                              room setting exactly as before

═══ MUSIC ═══

`mode.music` decides what music does on top of the mode:

  show    the music show takes the room: on the first confirmed playing
          read the layer HANDS IN (levels go to each fixture's
          `music_level` — 100% where none is set — caps lifted, motion
          restored to what the scene authored, over HAND_IN_FADE_S) and the
          engine runs exactly as it always has. `music_level` is PIXEL
          brightness; it multiplies with each WLED's master brightness,
          which is Home Assistant's (Spectra never writes it, 2026-10-12).
          When music has stayed
          stopped for transitions.music_debounce_s the room HANDS OUT —
          the mode is re-entered over music_return_glide_s.
  calm    the mode keeps its scene, levels and colours; the music's scene
          and colour changes are deferred, its flares still play.
  ignore  nothing music-driven fires at all (scene changes, flares, update
          flares, analysed colour).

Deferral is checked live (`scene_deferral()`, `response_deferral()`) at the
choke points the music engine already funnels through — fire_scene_by_id,
engine's response/update gates, the analysed colour event, the trigger
engine's colour-set action. An UNKNOWN playback read (bridge down) never
hands in or out on its own.

THE MUSIC-DEVICE GATE (the Admiral, 2026-10-09) — "playing" above means
playing on a device named in `RoomControlState.music_device_allowlist`
(his real Spotify Connect device names, default ["Serenity", "Serenity
guest"]), not merely playing anywhere. `deps.playing`/`_default_playing`
is the function this is enforced in for the "show" hand-in/hand-out
specifically (see its own docstring) — music on any other device (his
phone, another speaker, the car) reads exactly like silence there: the
room never hands in, and a device switch AWAY from an allowed device
mid-song hands out immediately rather than waiting on `music_debounce_s`
(`deps.music_device_mismatch`).

THE SAME GATE ALSO SILENCES EVERYTHING ELSE MUSIC-DRIVEN, REGARDLESS OF
`mode.music` POLICY (firstmate's confirmation, same day: "no show frames,
scene changes, flares, drop sequences or Light Show trigger arms firing
from that playback"). `confirmed_wrong_device()` is the standalone
predicate both `response_deferral()` (flares, charge/lull/drop,
drop-sequence members, update flares — via `engine._response_gate`/
`_update_gate`) and `engine.py`'s own `_show_cue` wiring (the Light Show's
High/Low Trigger arms — otherwise independent of `scene_change_mode`/
`mode.music` by design) check. It fires regardless of whether the mode's
policy is "show", "calm" or "ignore" — a device he never authorised must
read the same as "ignored" even under "calm", which otherwise keeps
flares playing through a fixed resting scene. Scene changes and
analysed-colour jumps need no separate check: `scene_deferral()` already
covers them (a resting mode — including one resting because of a wrong
device, via `deps.playing`) owns the scene/colour, and every automatic
scene/colour choke point already calls it. An explicit human action
(the Fire button, Force Scene/Colour) is NEVER gated by any of this —
only automatic, music-driven firing is.

Deliberately NOT touched: `bridge.is_playing()` itself, which Ambient/
dark_light/house_restart each read independently for their own, broader
"is music playing at all" question that was never part of this ask.

═══ TRANSITIONS ═══

A mode entered because Home Assistant's clock moved glides over
transitions.clock_glide_s (90 s); one entered on a press over
button_glide_s (5 s). An effect-type switch still crossfades in at most the
virtual's own cap (fx/virtuals.py); everything else — levels, colour,
motion, Hue `dynamics.duration` — takes the whole glide.

═══ MEDIA — THE TV MODE (phase 2) ═══

Home Assistant reports the media centre (`set_media`: the Roku, the Switch,
the Blu-ray player; playing / paused / idle / stopped). While a source is on
and a clock mode is set, the EFFECTIVE mode is the one answering to the
media word — "TV" while playing, "TV paused" while paused or idle (a
source-specific alias such as "TV (switch)" wins over the plain one) — and
`current_mode()` returns it. It is an OVERLAY: the clock's (or his manual)
pick stays recorded underneath and is what returns when the source stops,
so a clock change during a film lands quietly and shows after it. A media
word no mode answers to changes nothing about the mode (the status says
so). Media changes glide over the target mode's button glide. Lending the
TV strip to Hyperion while a source is on is house_fixtures.py's half.

═══ MEDIA LIGHTING — THE ARMING FLAG (the Admiral, 2026-11-30) ═══

His ask, routed through River: "i want a button on my media dashboard that
toggles 'media lighting'. When it's on, the automatic lighting changes with
media, including when music plays on serenity, run as they do now ... When
it's toggled off, none of these change automatically."

Home Assistant's `input_boolean.media_lighting` is reported to POST
/api/house/media-lighting and kept in house_state.json. Never reported
reads as ON, so the endpoint shipping changes nothing. `media_lighting()`
is the one predicate; it ARMS two things and nothing else:

  * THE TV MODES — `media_mode()` answers None while the flag is off, so
    the media centre never overlays "TV" / "TV paused". The clock's mode
    stays and every fixture keeps its clock look. THE TV STRIP IS NOT PART
    OF THIS: house_fixtures.lend_reasons reads `media_active()` and
    `tv_music` directly, so Hyperion still gets the strip for the Roku,
    the Switch or the Blu-ray exactly as today.
  * THE PER-MODE MUSIC POLICY — `effective_music()` answers "ignore" and
    `effective_music_hue()` answers "hold" for EVERY mode while the flag
    is off, whatever the mode itself authored. Music on Serenity then
    reads like silence to the house: no hand-in, no scene changes, no
    flares, and Hue stays held at the mode's own look.

A FLIP APPLIES AT ONCE (`set_media_lighting`). OFF leaves a TV mode or a
music takeover and glides back to the clock mode over
MEDIA_LIGHTING_OFF_GLIDE_S (5 s, his own number). ON enters the TV mode or
hands the room to the music show on the very next tick if media or music is
live at that moment. The flag never takes or releases the room and changes
no mode's stored data — Party mode's own precedence is untouched (Home
Assistant stops sending media reports while Party is on).

AND SPECTRA PULLS IT BACK AT STARTUP (`pull_media_lighting`,
`run_media_lighting_pull_supervised`, wired into spectra/app.py's lifespan
as `spectra-media-lighting-pull`). Home Assistant POSTs the flag only on
change and at her own start, so a report she sends while SPECTRA is DOWN is
lost — which is what happened at the deploy: she had already said OFF before
the endpoint existed and SPECTRA came up on the never-reported default, ON.
The pull reads `input_boolean.media_lighting` back through ha_client and
adopts it (source "ha-pull"); HA wins over the persisted value, a later POST
wins over the pull, and every failure mode (no HA configured, HA down, a
non-2xx, the entity missing, a state word that is neither "on" nor "off")
keeps the stored value and logs once. Each function's own docstring is the
binding statement.

═══ ENERGY (phase 3) ═══

spectra/services/house_energy.py is the binding statement; the parts that
live here are the plan's own:

  * RESTING CAPS: every fixture gets the library's default resting frame
    rate for its category (settings.energy.resting_fps — Matrix 20, Strips
    20, Singles 10) before the mode's own fixture settings apply, so a calm
    mode is calm without anyone remembering to cap it. Lifted when the music
    show takes the room, like every mode cap.
  * OFF MEANS NO STREAM: a mode's `off` on a WLED fades the fixture to black
    over the glide, THEN house_fixtures.py switches it off and withholds it
    (no packet at all) — `mode_off_devices()` is what it reads. A fixture
    that is not a WLED (a Hue area, a dummy) keeps the dark state; Hue's
    off is the mode's Hue look.

═══ WHO SET IT ═══

`set_mode` takes a mode by id/name or Home Assistant's own lighting_mode
word (an alias, house_store.mode_for_ha). A pick by a PERSON (source other
than "ha") is MANUAL: it holds until Home Assistant's value next CHANGES,
so HA's 5-minute re-assert of the same value is a no-op rather than a
fight. Nothing here invents a clock — HA keeps it (decision B1).
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from pydantic import ValidationError

from spectra.models.house_mode import (EVERY_AREA, MEDIA_ACTIVE_STATES, MEDIA_STATES,
                                       SKIP_LOOK, HouseMode, now_ms)
from spectra.services import house_program, house_store

logger = logging.getLogger(__name__)

TICK_S = 1.0
#: mode → music: the layer lets go quickly; the show's own first fire leads.
HAND_IN_FADE_S = 2.0
#: a mode's own scene fire is an explicit act (a clock change, a press) —
#: never deferred by the music's minimum dwell. Recorded on the fire record
#: as dwell_tolerance_used_s, never silent.
HOUSE_DWELL_TOLERANCE_S = 24 * 3600.0
#: motion re-applied after someone else fired a scene under the mode.
MOTION_REAPPLY_GLIDE_S = 3.0
#: glide used when the mode is re-asserted after a standby (a preview etc.)
RESUME_GLIDE_S = 3.0
#: a mode's "off" switches a WLED off this long AFTER its fade to black is
#: done, so the last streamed frame it holds is black
OFF_AFTER_FADE_S = 0.5
#: MEDIA LIGHTING off: the glide back to the clock mode (the Admiral's
#: own number, 2026-11-30 — "returns the house to the clock lighting
#: right away, with a 5 s fade")
MEDIA_LIGHTING_OFF_GLIDE_S = 5.0
#: the Home Assistant entity the flag lives in, read back at startup
#: (`pull_media_lighting`) so a report sent while SPECTRA was down is
#: never lost.
MEDIA_LIGHTING_ENTITY = "input_boolean.media_lighting"
#: how often the startup pull tries again while Home Assistant is
#: unreachable — the "on reconnect" half. It stops for good the first time
#: she answers, so this is at most one small GET a minute while she is down.
MEDIA_LIGHTING_PULL_RETRY_S = 60.0
MAX_RECENT = 12
#: flow.colour_change's re-roll value, spelled once (the model owns the
#: Literal; this is just the name house.py compares against).
REROLL = "reroll"

PHASE_INACTIVE = "inactive"
PHASE_STANDBY = "standby"
PHASE_RESTING = "resting"
PHASE_MUSIC = "music"


# ── what other modules read ────────────────────────────────────────────────

@dataclass(frozen=True)
class JourneyOverride:
    """The colour journey's pool and pace while a mode rests."""
    set_ids: frozenset
    deg_per_min: float
    mode_name: str


@dataclass(frozen=True)
class HueDirective:
    """How ambient_music_gate holds Hue while a mode drives it. `looks` is
    hashable — the gate compares it to what last landed."""
    looks: tuple
    ramp_ms: int
    mode_name: str

    @property
    def holds_any(self) -> bool:
        return any(lk[1] in ("hold", "off") for lk in self.looks)


@dataclass
class Plan:
    """A mode's fixture hooks resolved against the live room."""
    levels: dict = field(default_factory=dict)     # device -> 0..2
    states: dict = field(default_factory=dict)     # device -> "dark"/"steady"
    colors: dict = field(default_factory=dict)     # device -> rgb ("steady")
    caps: dict = field(default_factory=dict)       # device -> fps
    motion: dict = field(default_factory=dict)     # virtual -> 0..1
    #: WLEDs the mode switches OFF (no stream) once their fade is done
    power_off: list = field(default_factory=list)
    problems: list = field(default_factory=list)


# ── seams (tests replace them; production imports lazily) ──────────────────

def _music_device_allowed(device_name: Optional[str]) -> bool:
    """THE MUSIC-DEVICE GATE (the Admiral, 2026-10-09: "When I'm playing
    music on devices that aren't Serenity or Serenity guest the system
    should not change from the standard house lighting to the music
    reactive lighting ... otherwise it should be ignored"). True iff
    `device_name` case-insensitively matches one of `RoomControlState.
    music_device_allowlist` — his two real device names by default (see
    that field's own docstring for where the name comes from and why it
    is never guessed). None/"" never matches: "we don't know the device"
    is not "it's an allowed one"."""
    if not device_name:
        return False
    try:
        from spectra.services.room_controls import load_room_controls
        allowlist = load_room_controls().music_device_allowlist
    except Exception:                                    # noqa: BLE001
        logger.exception("house: music device allowlist read failed — "
                         "treating the device as not allowed")
        return False
    name = device_name.strip().lower()
    return any(name == a.strip().lower() for a in allowlist
              if isinstance(a, str) and a.strip())


def _default_playing() -> Optional[bool]:
    """`deps.playing()` answers "is music the thing that should be
    driving the room right now", not merely "is spot-effects reporting a
    playing track" — a confirmed-playing read on a device NOT in the
    music-device allowlist above reads exactly as False here, so every
    caller below (the mode.music=="show" hand-in/hand-out, scene_deferral,
    response_deferral, house_overrides_display — ALL of which route
    through this one function via `deps.playing`, never `bridge.
    is_playing()` directly) treats music on his phone, another speaker, or
    the car precisely like silence: the house stays on its mode, no music
    show, no scene changes, no drop sequences. Deliberately scoped to
    house.py's own choke point only — Ambient/dark_light/Light Show
    arms/house_restart each read `bridge.is_playing()` independently for a
    broader "is music playing anywhere" question this ask never named, and
    stay untouched. None (bridge down, no signal yet) passes through
    unchanged. Music on an allowed device is unaffected — byte-identical
    to before this gate existed."""
    try:
        from spectra.services.engine import bridge
        is_playing = bridge.is_playing()
        if is_playing is not True:
            return is_playing
        if bridge.absorb_holds_lights():
            # ABSORB MUSIC (spectra/services/absorb_hold.py): its songs play
            # with the house silent, so they are not the room's music — a
            # "show" mode stays on its own look, exactly as for a device he
            # never authorised.
            return False
        return _music_device_allowed(bridge.device_name())
    except Exception:                                    # noqa: BLE001
        return None


def _default_music_device_mismatch() -> bool:
    """True iff spot-effects confirms a track IS playing right now but on
    a device outside the allowlist — a deliberate device switch, never a
    pause or an inter-song gap. `_tick_locked`'s hand-out branch reads this
    to skip `mode.transitions.music_debounce_s` (built for a genuine
    stop/brief gap, up to a minute by default) so switching speakers
    mid-song hands the room back to its house mode right away rather than
    waiting on a debounce timed for silence, not a device change."""
    try:
        from spectra.services.engine import bridge
        if bridge.is_playing() is not True:
            return False
        return not _music_device_allowed(bridge.device_name())
    except Exception:                                    # noqa: BLE001
        return False


async def _default_fire_scene(scene_id: str, **kw) -> dict:
    from spectra.services import scene_sequencer
    return await scene_sequencer.fire_scene_by_id(scene_id, **kw)


async def _default_apply_set(card, glide_ms: int) -> dict:
    # HOUSE LIGHTING (2026-10-06): a colour-only apply compiles as
    # display_mode="default" too (see apply_color_set's own docstring) —
    # the same reason _apply_scene_and_colour's scene fire passes
    # origin="house" into scene_compiler.fire_scene.
    from spectra.services import engine
    return await engine.conductor.apply_set_directly(
        card, glide_ms=glide_ms, display_mode="default")


def _default_conductor():
    from spectra.services import engine
    return engine.conductor


async def _default_sync_hue() -> Any:
    from spectra.services import ambient_music_gate
    return await ambient_music_gate.reconcile_now(wait=False)


def _default_room_active_set_id() -> Optional[str]:
    from spectra.services import color_journey
    return color_journey.load_room().active_set_id


@dataclass
class Deps:
    playing: Callable[[], Optional[bool]] = _default_playing
    music_device_mismatch: Callable[[], bool] = _default_music_device_mismatch
    fire_scene: Callable[..., Awaitable[dict]] = _default_fire_scene
    apply_set: Callable[[Any, int], Awaitable[dict]] = _default_apply_set
    conductor: Callable[[], Any] = _default_conductor
    sync_hue: Callable[[], Awaitable[Any]] = _default_sync_hue
    active_set_id: Callable[[], Optional[str]] = _default_room_active_set_id
    clock: Callable[[], float] = time.monotonic


deps = Deps()
_rng = random.Random()


# ── runtime ────────────────────────────────────────────────────────────────

@dataclass
class _Runtime:
    phase: str = PHASE_INACTIVE
    reason: str = "not started"
    applied_mode_id: Optional[str] = None
    applied_updated_ms: Optional[int] = None
    applied_glide_s: float = 0.0
    #: THE HELD COLOURS this layer last settled against (HOUS-413-1): a
    #: sorted (device, rgb) tuple, so an ordinary resting tick costs ONE
    #: dict read and no `build_plan` at all. None = not settled yet.
    held_colour_key: Optional[tuple] = None
    entered_at: Optional[float] = None
    last_scene_at: Optional[float] = None
    #: THE RE-ROLL CLOCK (flow.colour_change == "reroll"): when the colours
    #: last changed, why a re-roll is currently held back, and the set the
    #: last one landed — status only. In memory, like last_scene_at.
    last_reroll_at: Optional[float] = None
    reroll_paused: Optional[str] = None
    last_reroll_set: Optional[str] = None
    quiet_since: Optional[float] = None
    playing: Optional[bool] = None
    hue_ramp_ms: int = 0
    #: the directive's looks last handed to the Hue Hold gate — None at
    #: start, so a process that never sets a mode never pokes the gate
    hue_key: Any = None
    caps_pushed: bool = False
    #: THE RESTING CAPS WAIT FOR THE GLIDE (see _enter): the caps the mode
    #: asks for, and the clock they are pushed at — None once pushed (or
    #: once the layer stepped down and they are owed to nobody).
    caps_pending: Optional[dict] = None
    caps_due_at: Optional[float] = None
    base_pushed: bool = False
    #: (vid, param) -> the value the scene authored, captured before motion
    motion_authored: dict = field(default_factory=dict)
    motion_applied: dict = field(default_factory=dict)
    #: identity of the conductor re-baseline motion was applied against
    motion_key: Any = None
    recent: list = field(default_factory=list)
    last_problems: list = field(default_factory=list)
    #: the base pushed while the music show has the room (music_level hooks)
    music_levels: dict = field(default_factory=dict)
    music_mode_id: Optional[str] = None
    music_mode_updated_ms: Optional[int] = None
    #: phase 3: WLEDs the resting mode switches off, and when their fade to
    #: black is done (house_fixtures withholds and powers them down then)
    off_ready: dict = field(default_factory=dict)      # device -> clock
    #: HOUSE SEASONS: the season key (spectra/services/seasons.py's stamp)
    #: the showing mode was last entered under, and why a season flip is
    #: currently not being painted (the sleep clause) — status only.
    applied_season: str = ""
    season_deferred: Optional[str] = None


_rt = _Runtime()
_lock: Optional[asyncio.Lock] = None
_task: Optional[asyncio.Task] = None


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def reset() -> None:
    """Tests: forget the module's own memory (not the stores)."""
    global _rt, _lock, deps
    _rt = _Runtime()
    _lock = None
    deps = Deps()
    _pull_logged.clear()


# ── the gate ───────────────────────────────────────────────────────────────

def _season_stamp(mode: Optional[HouseMode] = None) -> str:
    """The active season's effect on `mode`, as a comparable key — what
    `_tick_locked` compares to decide a season flip is owed. Imported late
    for the same reason every other cross-service read here is: house.py is
    imported by the app before the season library exists."""
    from spectra.services import seasons
    return seasons.stamp(mode)


def clock_mode() -> Optional[HouseMode]:
    """The mode Home Assistant's clock (or his manual pick) set — what the
    room returns to when a media source stops."""
    return house_store.get_mode(house_store.state().mode_id)


def media_active(st=None) -> bool:
    st = st or house_store.state()
    return bool(st.media_source) and (st.media_state or "") in MEDIA_ACTIVE_STATES


def media_words(source: Optional[str], state: Optional[str]) -> list[str]:
    """The Home Assistant words a media state answers to, most specific
    first: "TV (roku)" then "TV" while playing; "TV paused (roku)" then "TV
    paused" while paused or idle."""
    if state not in MEDIA_ACTIVE_STATES:
        return []
    base = "TV" if state == "playing" else "TV paused"
    out = []
    if source:
        out.append(f"{base} ({source})")
    out.append(base)
    return out


def media_lighting(st=None) -> bool:
    """THE MEDIA LIGHTING FLAG (see this module's own "MEDIA LIGHTING"
    section) — Home Assistant's input_boolean.media_lighting as last
    reported. True when it has never been reported, so shipping the
    endpoint changes nothing about the room. Never raises: an unreadable
    state reads as ON, which is today's behaviour."""
    try:
        st = st or house_store.state()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: media-lighting state unreadable — reading as on")
        return True
    return True if st.media_lighting is None else bool(st.media_lighting)


def effective_music(mode: HouseMode, st=None) -> str:
    """`mode.music`, EXCEPT that media lighting off reads as "ignore" for
    every mode: his ask is that no automatic lighting change follows the
    music while the flag is down, whatever a mode authored. The mode's own
    stored policy is never altered — only what the engine acts on."""
    return mode.music if media_lighting(st) else "ignore"


def effective_music_hue(mode: HouseMode, st=None) -> str:
    """`mode.music_hue`, EXCEPT that media lighting off reads as "hold" —
    "the Hue lights hold the house look" (his answer, 2026-11-30). Pairs
    with `effective_music` above; the stored value is untouched."""
    return mode.music_hue if media_lighting(st) else "hold"


def media_mode(st=None) -> Optional[HouseMode]:
    """The mode the media centre selects right now, or None (no source on,
    no clock mode set, no mode answers to the media word, or MEDIA LIGHTING
    is off — the flag disarms the TV modes, never the TV strip's own
    loan to Hyperion, which house_fixtures.py decides for itself)."""
    st = st or house_store.state()
    if st.mode_id is None or not media_active(st):
        return None
    if not media_lighting(st):
        return None
    for word in media_words(st.media_source, st.media_state):
        hit = house_store.mode_for_ha(word)
        if hit is not None:
            return hit
    return None


#: DOES A TV / TV-PAUSED MEDIA OVERLAY DROP A HELD COLOUR? (HOUS-413-1,
#: data/fixture-color-plan/report.md §10 — the one taste call in the drop
#: list, answered by the Admiral on 2026-12-27: "Yes, your default".)
#:
#: True — the shipped answer — pins a held colour to the EFFECTIVE mode, so
#: a film starting or ending drops it along with every other part of the
#: resting look that the TV mode replaces. False pins it to the CLOCK mode
#: (his own pick / Home Assistant's clock) instead, so an amber dining table
#: survives a film and only a real mode change clears it. Flipping this one
#: name is the whole difference; nothing else in the feature reads the media
#: overlay.
HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY = True


def held_colour_stamp() -> Optional[str]:
    """The mode identity a held colour is pinned to (HOUS-413-1). A colour
    is dropped by `house_fixtures.drop_held_colors()` the moment this
    changes — and by nothing else, which is what keeps a restart, a mode
    edit, a season boundary, a resume after standby and the music hand-out
    from dropping it: every one of those re-enters the SAME mode.

    None when no mode is set at all. A colour recorded then is pinned to
    "no mode" and is dropped as soon as a mode takes the room — recorded
    while nothing was driving the room, never silently painted onto the
    next one."""
    mode = current_mode() if HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY else clock_mode()
    return mode.id if mode is not None else None


def music_has_the_room() -> bool:
    """Is the music show holding the room right now — the phase in which
    `_hand_in()` has taken the whole resting look off it (a held colour
    included) and the hand-out will bring it back."""
    return _rt.phase == PHASE_MUSIC


def current_mode() -> Optional[HouseMode]:
    """The EFFECTIVE mode: the media centre's while a source is on (and a
    mode answers to it), else the clock's / his manual pick — WITH THE
    ACTIVE SEASON LAID OVER IT.

    THE SEASON OVERLAY IS APPLIED HERE AND NOWHERE ELSE (the Admiral,
    2026-12-01; spectra/services/seasons.py is the binding statement). Every
    consumer of a house mode in this module already takes a `HouseMode` and
    already gets it from this function, so one line here makes the scene
    pool, the colour pool, the fixture levels, the motion, the frame-rate
    caps, the WLED power, the Hue hold, the flow clocks and the status
    seasonal at once, and none of them need to know a season exists.

    `seasons.overlay` returns a COPY and never raises: his authored mode
    comes back unchanged when no season is on, when the season does not name
    this mode, or when anything at all goes wrong. `house_modes.json` is
    never written by it, which is why turning a season off restores his look
    exactly. `clock_mode()` above stays deliberately RAW — it is the
    "Underneath: Evening returns when the film stops" label, and that should
    name his mode."""
    st = house_store.state()
    mode = media_mode(st) or house_store.get_mode(st.mode_id)
    from spectra.services import seasons
    return seasons.overlay(mode)


def layer_active() -> bool:
    """Is a mode driving the room RIGHT NOW (set, SPECTRA holds the room,
    nothing on standby)? The phase-2 seam's own gate: lend / power /
    brightness / voice act only while this is True."""
    try:
        if current_mode() is None:
            return False
        kind, _reason = gate()
        return kind is None
    except Exception:                                    # noqa: BLE001
        return False


def inactive_reason() -> Optional[str]:
    """Why the seam is not acting right now, or None when it is."""
    if current_mode() is None:
        st = house_store.state()
        return ("no house mode is set" if st.mode_id is None
                else "the set house mode no longer exists")
    kind, reason = gate()
    if kind == "off":
        return reason
    if kind == "refused":
        return reason or "the room is not Disco Lights'"
    if kind == "standby":
        return f"standing by — {reason}"
    return None


def house_enabled() -> bool:
    """The cutover switch (HouseSettings.enabled). Never raises: an
    unreadable library reads as OFF — the safe direction, nothing applied."""
    try:
        return bool(house_store.load_library().settings.enabled)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: settings unreadable — treating house lighting as off")
        return False


async def set_enabled(enabled: bool) -> dict:
    """Flip THE CUTOVER SWITCH — the same effect as `PUT /api/house/settings
    {"enabled": ...}` and the top-bar Mode chip's long press
    (`ModeChip.tsx`), factored out so a second caller (Light Show's own
    "Turn house lighting on/off" actions) can't diverge from what a human
    press does. Idempotent. Returns {"status": "unchanged"|"applied",
    "lighting": status_dict()}."""
    current = house_store.load_library().settings
    enabled = bool(enabled)
    if bool(current.enabled) == enabled:
        return {"status": "unchanged", "lighting": status_dict()}
    merged = current.model_copy(update={"enabled": enabled})
    house_store.put_settings(merged)
    try:
        from spectra.services import house_fixtures
        house_fixtures.kick()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: fixture kick after switch failed")
    _record("switched", {"enabled": merged.enabled,
                         "hue_excluded_lights": merged.hue_excluded_lights})
    await tick()
    return {"status": "applied", "lighting": status_dict()}


SWITCHED_OFF = ("house lighting is switched off — Home Assistant's mode is "
                "recorded, nothing is applied")
#: HOUS-261's crash lease, standby option — a LEASE-SCOPED render-time
#: override, never written to HouseSettings.enabled or disk. Reads exactly
#: like the cutover switch being off (motion restored, Hue released) so
#: every caller downstream of `gate()` needs no change, and reverts the
#: instant the lease ends by any path.
STANDBY_LEASE_HOLD = ("a Light Show lease is holding standby — the house "
                      "mode stays set underneath, unapplied")


def gate() -> tuple[Optional[str], Optional[str]]:
    """(kind, reason): ("off", why) while the cutover switch is off OR a
    Light Show lease is holding standby, ("refused", why) when the layer
    must do nothing at all, ("standby", why) when a preview/camera/night
    run holds the room, (None, None) when it may act. A mode must also be
    set — checked by the callers, which need the mode anyway. "off" is its
    own kind (not "refused") because the room may still be SPECTRA's:
    switching off (or a lease's standby) hands the look back — motion
    restored, Hue released to the room toggle — where a refusal (the room
    not ours) cannot write anything."""
    try:
        from spectra.services import show_lease
        if show_lease.standby_active():
            return "off", STANDBY_LEASE_HOLD
    except Exception:                                    # noqa: BLE001
        pass
    if not house_enabled():
        return "off", SWITCHED_OFF
    try:
        from spectra.services import show_output
        # A NIGHT RUN'S OWN REDARKEN IS ASKED ABOUT BEFORE OWNERSHIP
        # (HOUS-372-7 item 1, the 2026-12-25 rehearsal). The quiet
        # redarken never takes the room — it puts the engine on paper over
        # a room SPECTRA keeps — so `ownership_refusal()` answers
        # "SPECTRA's engine is on paper" for the length of the night. Read
        # in the old order that made the gate say REFUSED, and a refusal
        # runs `_tick_locked` -> `_go_inactive` -> `_let_go` ->
        # `set_base({}, {})`: every house-mode level and every switched-off
        # state in the house lifted, for a night that was only ever meant
        # to darken the fixtures it measures. A night is a STANDBY here,
        # and standby is the one branch that writes nothing AND keeps the
        # base installed. `show_output.night_redarken_active()` carries the
        # full finding.
        if show_output.night_redarken_active():
            return "standby", _house_words(show_output.NIGHT_STANDDOWN)
        refusal = show_output.ownership_refusal()
        if refusal:
            return "refused", _house_words(refusal)
        standdown = show_output.standdown_reason()
        if standdown:
            return "standby", _house_words(standdown)
    except Exception as exc:                             # noqa: BLE001
        return "refused", f"the room's state could not be read ({exc})"
    return None, None


def _room_writable() -> bool:
    try:
        from spectra.services import show_output
        return (show_output.ownership_refusal() is None
                and show_output.standdown_reason() is None)
    except Exception:                                    # noqa: BLE001
        return False


def _house_words(reason: str) -> str:
    """show_output's reasons are written for the Light Show ("The Light Show
    never takes the room…"); the house reads the same fact without that
    sentence and without a trailing full stop, so it sits inside one."""
    for tail in (" The Light Show never takes the room; take it back first.",
                 " The Light Show never takes the room."):
        reason = reason.replace(tail, "")
    return reason.strip().rstrip(".")


def _live_mode() -> Optional[HouseMode]:
    """The set mode, only while the layer may act (or is on standby — its
    look still stands during a preview). None otherwise."""
    mode = current_mode()
    if mode is None:
        return None
    kind, _reason = gate()
    if kind in ("refused", "off"):
        return None
    return mode


def _resting_now(mode: HouseMode, playing: Optional[bool]) -> bool:
    """Is the mode's look the room's look right now (live read, so the
    hooks are right before the supervisor's next tick)."""
    if effective_music(mode) != "show":
        return True
    if playing is True:
        return False
    return _rt.phase != PHASE_MUSIC


# ── hooks other modules call (sync, cheap, never raise) ────────────────────

def scene_deferral() -> Optional[str]:
    """Why an AUTOMATIC scene (or colour) pick must wait, or None. A
    resting mode owns the scene; a calm/ignore mode keeps it through
    music. While the other engine holds the lights the house program's
    mode answers (house_program.py)."""
    try:
        if house_program.in_charge():
            return house_program.scene_deferral()
        mode = _live_mode()
        if mode is None:
            return None
        policy = effective_music(mode)
        if policy in ("calm", "ignore"):
            return (f"house mode {mode.name!r} keeps its look while music "
                    f"plays ({policy}{'' if media_lighting() else ' — media lighting is off'})")
        if _resting_now(mode, deps.playing()):
            return f"house mode {mode.name!r} is resting — it owns the scene"
        return None
    except Exception:                                    # noqa: BLE001
        logger.exception("house: scene_deferral failed — not deferring")
        return None


def confirmed_wrong_device() -> bool:
    """True iff a house mode is active (`_live_mode()` is not None — the
    same precondition `scene_deferral()`/`response_deferral()` already
    require) AND spot-effects confirms a track IS playing right now on a
    device OUTSIDE `RoomControlState.music_device_allowlist`. Deliberately
    independent of `mode.music` — a device he never authorised must not
    drive a flare, a drop sequence, or a Light Show arm even under "calm",
    which otherwise keeps flares playing through a fixed scene; see
    `response_deferral()`'s own use of this. `deps.playing`/
    `_default_playing` above answers a narrower question (is the "show"
    policy's hand-in/out condition true) — this one applies regardless of
    policy, which is why it is a function of its own rather than folded
    into that one. While the other engine holds the lights, the house
    program's mode stands in for `_live_mode()` (house_program.py)."""
    try:
        if house_program.in_charge():
            if house_program.acting_word() is None:
                return False
        elif _live_mode() is None:
            return False
        from spectra.services.engine import bridge
        if bridge.is_playing() is not True:
            return False
        return not _music_device_allowed(bridge.device_name())
    except Exception:                                    # noqa: BLE001
        logger.exception("house: confirmed_wrong_device failed — not deferring")
        return False


def response_deferral() -> Optional[str]:
    """Why a music response (flare, charge/lull/drop, update flare, a
    drop-sequence member) must not fire, or None. An "ignore" mode
    silences them unconditionally; ANY mode also silences them while
    `confirmed_wrong_device()` — playback is real, just not on an allowed
    device, so it must read the same as "ignored" regardless of what the
    mode's own policy says about music otherwise (its own docstring).
    While the other engine holds the lights the house program's mode
    answers, and "calm" silences them too (house_program.music_part)."""
    try:
        if house_program.in_charge():
            return house_program.response_deferral()
        mode = _live_mode()
        if mode is None:
            return None
        if confirmed_wrong_device():
            return (f"house mode {mode.name!r} — playing on a device "
                    "outside the allowed list")
        if effective_music(mode) != "ignore":
            return None
        if not media_lighting():
            return "media lighting is off — music changes nothing automatically"
        return f"house mode {mode.name!r} ignores music"
    except Exception:                                    # noqa: BLE001
        logger.exception("house: response_deferral failed — not deferring")
        return None


def house_overrides_display() -> bool:
    """True while a house mode is actually governing the room's own look
    RIGHT NOW: the layer may act (gate() is None — not standby/off/refused)
    AND the mode isn't currently handed to a music "show" phase. The
    Admiral's ruling, 2026-10-06: "house lighting modes should override
    dark mode" — spectra/services/dark_light.py's global Default/Dark/
    Light display mode must not alter a house mode's own authored look
    while this is True, the same shape as Force Colour's `origin !=
    "house"` exception one axis over (spectra/services/force_color.py).
    Deliberately `layer_active()`, not `_live_mode()` — the latter also
    answers during standby (its own look still "stands" there, frozen,
    for a preview to judge against), which this predicate must NOT count
    as driving, per the ruling's own "not standby" wording; `scene_deferral`
    above intentionally differs here for that reason. A "calm"/"ignore"
    mode is driving even while music plays (it keeps its look through
    music exactly as `scene_deferral` already treats it); a "show" mode
    only while it is actually resting (`_resting_now`). Never raises — an
    unreadable state reads as "not overriding," so Dark/Light simply
    applies as it always has."""
    try:
        if not layer_active():
            return False
        mode = current_mode()
        if mode is None:
            return False
        return _resting_now(mode, deps.playing())
    except Exception:                                    # noqa: BLE001
        logger.exception("house: house_overrides_display failed — not overriding")
        return False


async def _resync_dark_light_override() -> None:
    """Called right as the house layer's own driving state (above) is
    about to flip — clears dark_lock/skips Light's forced write the
    instant a mode starts resting (_enter), and reasserts the room's
    STORED display_mode the instant music takes the room back (_hand_in)
    or the layer stops acting at all (_go_inactive) — "switching from
    house to music re-applies Dark," the Admiral's own acceptance line.
    `dark_light.reconcile()` already consults `house_overrides_display()`
    itself (spectra/services/dark_light.py's `_house_driving`), so simply
    re-running it with the room's own current settings is enough; this
    never touches the stored display_mode. A no-op while it's "default"
    — nothing for Dark/Light to apply or withhold either way. Never
    raises: a failed resync here must never abort the house tick that
    called it."""
    try:
        from spectra.services.room_controls import load_room_controls
        controls = load_room_controls()
        if controls.display_mode == "default":
            return
        from spectra.services import dark_light
        await dark_light.reconcile(controls.display_mode,
                                   controls.dark_light_shield_categories,
                                   controls.dark_light_shield_virtuals,
                                   controls.display_light_bg_color,
                                   controls.display_light_bg_brightness)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: dark/light resync failed")


def _expanded_set_ids(mode: HouseMode) -> frozenset:
    from spectra.services import color_sets
    out: set[str] = set()
    for pick in mode.color_sets:
        if pick.weight <= 0:
            continue
        card = color_sets.get_by_id(pick.card_id)
        if card is None or getattr(card, "disabled", False):
            continue
        if getattr(card, "kind", "set") == "group":
            out.update(m.color_set_id for m in getattr(card, "members", []) or [])
        else:
            out.add(card.id)
    return frozenset(out)


def journey_override() -> Optional[JourneyOverride]:
    """The colour journey's pool and pace while a mode rests, or None.

    RE-ROLL (flow.colour_change == "reroll") hands the conductor the mode's
    own pool at 0 deg/min — NOT None. The two are very different: None
    means "no house mode is resting", which puts the walk back on the
    global pool at the scene's own pace (and lets Force Colour hold it
    again); an override at 0 deg/min is the conductor's own documented
    "the walk holds" case (drift_conductor._journey_leg: `degrees_per_min
    <= 0.0` keeps the bearing and travels nothing), so the colours sit
    exactly where the last re-roll put them until the next one lands.
    `_reroll_colour` is what moves them."""
    try:
        mode = _live_mode()
        if mode is None or not mode.color_sets:
            return None
        if not _resting_now(mode, deps.playing()):
            return None
        deg = (0.0 if mode.flow.colour_change == REROLL
               else float(mode.flow.journey_deg_per_min))
        return JourneyOverride(set_ids=_expanded_set_ids(mode),
                               deg_per_min=deg,
                               mode_name=mode.name)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: journey_override failed — journey unchanged")
        return None


def _looks(mode: HouseMode) -> tuple:
    """The mode's per-area looks, plus one SKIP look per bulb the house
    leaves alone (HouseSettings.hue_excluded_lights) — "*/<bulb>", so the
    exclusion is part of what the Hue Hold gate compares and an edit to the
    list re-lands the hold."""
    looks = [(lk.area, lk.look, lk.mirek, lk.color, float(lk.brightness))
             for lk in mode.hue]
    try:
        excluded = house_store.load_library().settings.hue_excluded_lights
    except Exception:                                    # noqa: BLE001
        logger.exception("house: settings unreadable — no Hue bulb left alone")
        excluded = []
    looks += [(f"{EVERY_AREA}/{name}", SKIP_LOOK, None, None, 0.0) for name in excluded]
    return tuple(sorted(looks))


def hue_directive() -> Optional[HueDirective]:
    """How Hue is held right now, or None to leave it to the Hue Hold room
    setting (no mode, the room not ours, or a mode with no Hue looks)."""
    mode = _live_mode()
    if mode is None or not mode.hue:
        return None
    return _directive_for(mode)


def pending_hue_directive() -> Optional[HueDirective]:
    """The directive a set mode WILL hold Hue with, while SPECTRA owns the
    room but the layer may not act YET — the stack is still coming up (a
    restart's resume, a take before its commit) or the engine is on paper
    (a quiet take). None whenever hue_directive() already answers, house
    lighting is off, no mode is set, the mode holds no Hue, or the room is
    not SPECTRA's.

    The Hue Hold gate (ambient_music_gate.reconcile) reads this to HOLD
    BACK the room toggle instead of landing it: before it existed, a
    restart under Away landed the stored Hue Hold (#ffe392 at 100 %) on 13
    bulbs the mode holds off, for the ~20 s until the mode's own look took
    over (2026-10-06, every restart). Never raises."""
    try:
        if not house_enabled():
            return None
        mode = current_mode()
        if mode is None or not mode.hue:
            return None
        kind, _reason = gate()
        if kind != "refused":
            return None
        from fx import light_ownership
        if light_ownership.load().owner != light_ownership.SPECTRA:
            return None
        return _directive_for(mode)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: pending Hue directive unreadable")
        return None


def _directive_for(mode: HouseMode) -> Optional[HueDirective]:
    ramp = _rt.hue_ramp_ms or int(mode.transitions.clock_glide_s * 1000)
    if not _resting_now(mode, deps.playing()):
        hue_policy = effective_music_hue(mode)
        if hue_policy == "room":
            return None
        if hue_policy == "join":
            # Every area follows the show's stream: a directive that holds
            # nothing (released through the gate's own two-phase ease).
            return HueDirective(looks=(("*", "show", None, None, 100.0),),
                                ramp_ms=int(HAND_IN_FADE_S * 1000),
                                mode_name=mode.name)
    return HueDirective(looks=_looks(mode), ramp_ms=ramp, mode_name=mode.name)


def take_frozen_areas(config_dir=None) -> list[str]:
    """Hue areas (device ids) a house mode will hold the moment SPECTRA
    holds the room — named to fx/hue_freeze BEFORE an ordinary take brings
    the stack up (handover.SpectraSide.activate), so they come up frozen and
    are never streamed. Without it a take streamed the current scene to
    every bulb in the area for the seconds before the Hue Hold gate froze
    it, lighting any bulb a mode leaves alone (`hue_excluded_lights`, empty
    by default) and every bulb a Night light / Away mode holds off. Empty when house
    lighting is off, no mode is set, the mode holds no Hue, or music is
    playing under a show mode whose Hue does not stay held. Never raises."""
    try:
        if not house_enabled():
            return []
        mode = current_mode()
        if mode is None:
            return []
        if (effective_music(mode) == "show" and deps.playing() is True
                and effective_music_hue(mode) != "hold"):
            return []
        held = {lk.area for lk in mode.hue if lk.look in ("hold", "off")}
        if not held:
            return []
        if EVERY_AREA not in held:
            return sorted(held)
        from spectra import config as scfg
        path = Path(config_dir or scfg.FX_LIVE_CONFIG_DIR) / "config.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        return sorted(d.get("id") for d in cfg.get("devices") or []
                      if d.get("type") == "hue" and d.get("id"))
    except Exception:                                    # noqa: BLE001
        logger.exception("house: could not name the Hue areas to come up frozen")
        return []


# ── setting the mode ───────────────────────────────────────────────────────

def _record(kind: str, detail: dict) -> None:
    entry = {"at_ms": now_ms(), "kind": kind, **detail}
    _rt.recent.append(entry)
    del _rt.recent[:-MAX_RECENT]
    try:
        from spectra.services import fire_history
        fire_history.record_fire("house", kind, detail)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: fire-history write failed")


def _clamp_glide(v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    return max(0.0, min(600.0, float(v)))


async def set_mode(*, mode: Optional[str] = None, ha_mode: Optional[str] = None,
                   source: str = "spectra", glide_s: Optional[float] = None,
                   clear: bool = False) -> dict:
    """Select a mode by id/name (`mode`), by Home Assistant's own word
    (`ha_mode`), or clear it. Idempotent. Applies at once when the layer
    may act; otherwise it is recorded and applies when SPECTRA holds the
    room. Returns {"status", "lighting"} — status is one of applied /
    unchanged / held_manual / unmapped / unknown_mode / cleared."""
    st = house_store.state()
    source = (source or "spectra").strip() or "spectra"
    manual = source != "ha"
    glide_s = _clamp_glide(glide_s)
    status = "unchanged"
    target: Optional[HouseMode] = None

    if clear:
        if st.mode_id is not None or not st.manual:
            st.mode_id = None
            st.source = source
            st.since_ms = now_ms()
            st.manual = True
            st.glide_s = glide_s if glide_s is not None else 5.0
            status = "cleared"
            _record("cleared", {"source": source})
        house_store.save_state()
        await tick()
        return {"status": status, "lighting": status_dict()}

    if ha_mode is not None:
        value = ha_mode.strip()
        changed_ha = (st.ha_value or "").strip().lower() != value.lower()
        st.ha_value = value
        st.ha_value_ms = now_ms()
        target = house_store.mode_for_ha(value)
        if source == "ha" and changed_ha:
            st.manual = False   # HA moved on: a person's pick has had its time
        if source == "ha" and st.manual and not changed_ha:
            house_store.save_state()
            return {"status": "held_manual", "ha_value": value,
                    "lighting": status_dict()}
        if target is None:
            house_store.save_state()
            if changed_ha:
                _record("unmapped", {"ha_value": value, "source": source})
            return {"status": "unmapped", "ha_value": value,
                    "reason": f"no house mode answers to {value!r}",
                    "lighting": status_dict()}
    elif mode is not None:
        target = house_store.find_mode(mode)
        if target is None:
            return {"status": "unknown_mode", "mode": mode,
                    "reason": f"no house mode called {mode!r}",
                    "known": [m.name for m in house_store.list_modes()],
                    "lighting": status_dict()}
    else:
        return {"status": "unchanged", "reason": "nothing asked for",
                "lighting": status_dict()}

    if target.id == st.mode_id:
        if st.manual != manual:
            st.manual = manual
            st.source = source
        house_store.save_state()
        await tick()
        return {"status": "unchanged", "lighting": status_dict()}

    previous = st.mode_id
    st.mode_id = target.id
    st.source = source
    st.since_ms = now_ms()
    st.manual = manual
    st.glide_s = (glide_s if glide_s is not None else
                  target.transitions.button_glide_s if manual
                  else target.transitions.clock_glide_s)
    house_store.save_state()
    status = "applied"
    _record("mode", {"mode": target.name, "mode_id": target.id, "source": source,
                     "manual": manual, "glide_s": st.glide_s,
                     "previous_mode_id": previous})
    await tick()
    return {"status": status, "lighting": status_dict()}


async def set_media(*, source: Optional[str], state: str,
                    source_from: str = "ha") -> dict:
    """Record what the media centre is doing (Home Assistant's word, kept as
    given) and move the room if that changes the effective mode. Idempotent.
    Returns {"status", "lighting"} — status: applied / unchanged / recorded
    (a media word no mode answers to, or no clock mode set) / invalid."""
    state = (state or "").strip().lower()
    if state not in MEDIA_STATES:
        return {"status": "invalid",
                "reason": f"media state must be one of {list(MEDIA_STATES)}",
                "lighting": status_dict()}
    src = (source or "").strip().lower() or None
    st = house_store.state()
    before = current_mode()
    if state == "stopped":
        changed = st.media_source is not None or st.media_state not in (None, "stopped")
        new_source, new_state = None, "stopped"
    else:
        changed = (st.media_source != src) or (st.media_state != state)
        new_source, new_state = src, state
    if not changed:
        return {"status": "unchanged", "lighting": status_dict()}
    st.media_source = new_source
    st.media_state = new_state
    st.media_since_ms = now_ms()
    after = current_mode()
    status = "recorded"
    if (before.id if before else None) != (after.id if after else None):
        # The room changes mode on a person's act (a film starting): the
        # target mode's button glide, like a press.
        st.glide_s = after.transitions.button_glide_s if after is not None else 5.0
        status = "applied"
    house_store.save_state()
    _record("media", {"source": src, "state": state, "from": source_from,
                      "mode": after.name if after else None,
                      "previous_mode": before.name if before else None})
    try:
        from spectra.services import house_fixtures
        house_fixtures.kick()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: fixture kick after media failed")
    await tick()
    out = {"status": status, "lighting": status_dict()}
    if state in MEDIA_ACTIVE_STATES and media_mode(st) is None and st.mode_id is not None:
        out["note"] = (f"no house mode answers to "
                       f"{' or '.join(repr(w) for w in media_words(src, state))} "
                       f"— the clock's mode stays")
    elif state not in MEDIA_ACTIVE_STATES and state != "stopped" and st.mode_id is not None:
        out["note"] = f"{src or 'the media centre'} is {state} — not treated as media, no TV mode"
    return out


def media_lighting_status(st=None) -> dict:
    """What GET /api/house/media-lighting, the `lighting` payload and the
    House page all read. `reported` is False until Home Assistant has sent
    the flag even once — `on` is True there, which is today's behaviour."""
    st = st or house_store.state()
    return {"on": media_lighting(st),
            "reported": st.media_lighting is not None,
            "since_ms": st.media_lighting_ms,
            "source": st.media_lighting_source or None}


async def set_media_lighting(on: bool, *, source: str = "ha") -> dict:
    """Record Home Assistant's input_boolean.media_lighting and apply it NOW
    (his answer, 2026-11-30: OFF "returns the house to the clock lighting
    right away, with a 5 s fade"; ON "applies the media or music lighting
    right away"). Idempotent — the same value again is a no-op, so HA's
    report at every start is a cheap heartbeat. Returns {"status",
    "media_lighting", "lighting"} — status: applied (the room moved) /
    recorded (the flag changed, nothing was playing to move) / unchanged.

    This writes NOTHING to a mode: the flag only changes what the engine
    acts on (`effective_music`, `media_mode`), never his stored data."""
    on = bool(on)
    st = house_store.state()
    if st.media_lighting is not None and bool(st.media_lighting) == on:
        return {"status": "unchanged",
                "media_lighting": media_lighting_status(st),
                "lighting": status_dict()}
    before_mode = current_mode()
    before_phase = _rt.phase
    st.media_lighting = on
    st.media_lighting_ms = now_ms()
    st.media_lighting_source = source or ""
    if not on:
        # The glide back to the clock mode. Set whatever the room is doing:
        # a flag flipped down during a music takeover keeps the SAME mode id
        # (the clock's), so the mode-change test below cannot see it, and
        # _tick_locked's re-enter branch reads st.glide_s for both cases.
        st.glide_s = MEDIA_LIGHTING_OFF_GLIDE_S
    else:
        after = current_mode()
        if after is not None:
            st.glide_s = after.transitions.button_glide_s
    house_store.save_state()
    after_mode = current_mode()
    _record("media_lighting", {"on": on, "from": source,
                               "mode": after_mode.name if after_mode else None,
                               "previous_mode": before_mode.name if before_mode else None})
    try:
        from spectra.services import house_fixtures
        house_fixtures.kick()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: fixture kick after the media-lighting flag failed")
    await tick()
    moved = ((before_mode.id if before_mode else None)
             != (after_mode.id if after_mode else None)) or _rt.phase != before_phase
    out = {"status": "applied" if moved else "recorded",
           "media_lighting": media_lighting_status(),
           "lighting": status_dict()}
    if not moved:
        out["note"] = ("recorded — no media or music was driving the room, so "
                       "nothing moved")
    return out


#: logged at most once per process per reason, so a Home Assistant that is
#: down for an hour does not write sixty identical lines.
_pull_logged: set = set()


def _pull_log(key: str, message: str, *args) -> None:
    if key in _pull_logged:
        return
    _pull_logged.add(key)
    logger.warning(message, *args)


async def pull_media_lighting(*, client: Optional[Any] = None) -> dict:
    """READ `input_boolean.media_lighting` BACK FROM HOME ASSISTANT and adopt
    it (the Admiral, 2026-11-30, after the deploy showed the hole): HA POSTs
    the flag on every change and at her own start, but a report she sends
    while SPECTRA is down is simply lost — which is exactly what happened at
    the R18 deploy, where HA had already said OFF before the endpoint
    existed and SPECTRA came up on the never-reported default, ON.

    One `GET /api/states/input_boolean.media_lighting` through
    `ha_client.get_state` — the same outbound client, URL and token the
    Light Show's HA actions use. HA's answer WINS over the persisted value,
    because she is where the button lives; it is then persisted exactly as a
    POST would be, with `source` "ha-pull" so the House page and the record
    say where it came from. A later POST still wins over this, as today.

    NEVER RAISES, AND NEVER GUESSES. Unconfigured (no SPECTRA_HA_URL —
    `ha_client`'s own shipped state), unreachable, a non-2xx, the entity
    missing, or a `state` that is neither "on" nor "off" all leave the
    persisted value (default ON) exactly as it was and log ONCE. Returns
    {"status", "detail"}, plus {"on", "set", "media_lighting"} when a value
    was adopted — status: adopted / unconfigured / unreachable / missing /
    unreadable."""
    from spectra.services import ha_client
    res = await ha_client.get_state(MEDIA_LIGHTING_ENTITY, client=client)
    if res.status == ha_client.STATUS_UNCONFIGURED:
        # The shipped state on a host with no SPECTRA_HA_URL: nothing was
        # sent, and the persisted flag stands. Not a warning.
        logger.info("house: no Home Assistant URL is configured, so the media-"
                    "lighting flag was not pulled — the stored flag stands "
                    "(on=%s)", media_lighting())
        return {"status": "unconfigured", "detail": res.detail}
    if not res.ok:
        missing = res.http_status in (404, 400)
        kind = "missing" if missing else "unreachable"
        _pull_log(kind,
                  "house: the media-lighting flag could not be pulled from Home "
                  "Assistant (%s) — the stored flag stands (on=%s)",
                  kind, media_lighting())
        return {"status": kind, "detail": res.detail}
    word = (res.state or "").strip().lower()
    if word not in ("on", "off"):
        _pull_log("unreadable",
                  "house: Home Assistant answered %r for the media-lighting "
                  "flag, which is neither 'on' nor 'off' — the stored flag "
                  "stands (on=%s)", word, media_lighting())
        return {"status": "unreadable",
                "detail": f"Home Assistant's state for {MEDIA_LIGHTING_ENTITY} "
                          f"is {word!r}, neither 'on' nor 'off'"}
    _pull_logged.discard("unreachable")
    _pull_logged.discard("missing")
    out = await set_media_lighting(word == "on", source="ha-pull")
    logger.info("house: pulled the media-lighting flag from Home Assistant — "
                "on=%s (%s)", word == "on", out["status"])
    return {"status": "adopted", "on": word == "on", "set": out["status"],
            "detail": f"Home Assistant reports {MEDIA_LIGHTING_ENTITY} {word}",
            "media_lighting": out["media_lighting"]}


async def run_media_lighting_pull_supervised() -> None:
    """The startup pull, and its one retry lane. Pulls once as SPECTRA comes
    up; if Home Assistant was UNREACHABLE it tries again every
    MEDIA_LIGHTING_PULL_RETRY_S until she answers — that retry IS the "on
    reconnect" behaviour, since `ha_client` holds no connection to
    reconnect. Every other outcome (adopted, unconfigured, the entity
    missing, an unreadable state) ends the lane: none of them gets better by
    asking again inside one process. Cancelled with the rest of SPECTRA's
    tasks on the way down."""
    while True:
        try:
            out = await pull_media_lighting()
        except asyncio.CancelledError:
            raise
        except Exception:                                # noqa: BLE001
            logger.exception("house: pulling the media-lighting flag failed")
            return
        if out["status"] != "unreachable":
            return
        await asyncio.sleep(MEDIA_LIGHTING_PULL_RETRY_S)


# ── the supervisor ─────────────────────────────────────────────────────────

async def tick() -> None:
    """One pass (also called right after set_mode, so a change applies
    now). Errors are logged — one bad pass never stops the layer."""
    # THE SEASON DATE CLOCK, before the lock so this same pass already sees
    # whichever season today falls in (spectra/services/seasons.py's tick).
    # It writes only the house's runtime record, never a mode and never the
    # room, and it is a no-op while the clock is switched off.
    try:
        from spectra.services import seasons
        await seasons.tick()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: season clock pass failed")
    async with _get_lock():
        try:
            await _tick_locked()
        except Exception:                                # noqa: BLE001
            logger.exception("house: tick failed")
    try:
        from spectra.services import house_energy
        await house_energy.tick()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: energy pass failed")


async def _tick_locked() -> None:
    st = house_store.state()
    mode = current_mode()
    kind, reason = gate()
    if mode is None:
        why = ("no mode set" if st.mode_id is None
               else f"the set mode ({st.mode_id}) no longer exists")
        # Cleared while the room is ours: fade the look off over the glide
        # the clear asked for, restoring motion. Otherwise nothing to write.
        await _go_inactive(why, fade_s=st.glide_s or HAND_IN_FADE_S,
                           write_motion=kind is None)
        return
    if kind == "off":
        # Switched off: hand the look back over a press's glide. Motion is
        # written back only while the room is still SPECTRA's (a released
        # room cannot be written to).
        await _go_inactive(reason or SWITCHED_OFF,
                           fade_s=mode.transitions.button_glide_s or HAND_IN_FADE_S,
                           write_motion=_room_writable())
        return
    if kind == "refused":
        await _go_inactive(reason or "the room is not Disco Lights'",
                           fade_s=HAND_IN_FADE_S, write_motion=False)
        return
    if kind == "standby":
        _go_standby(reason or "something else holds the room")
        await _sync_hue()
        return

    # THE HELD COLOUR'S SELF-DROP (HOUS-413-1, data/fixture-color-plan/
    # report.md §5). Asked on every tick a mode is actually DRIVING the room
    # — after the off / refused / standby branches above have returned, so a
    # night, a preview, a release or the cutover switch can never drop his
    # colour — and BEFORE the entry below reads the overrides into a plan,
    # so a colour whose mode has gone is never painted for one entry first.
    # A no-op whenever every held colour still belongs to the mode showing,
    # which is every restart, mode edit, season boundary, standby resume and
    # music hand-out: all of them re-enter the same mode id.
    _drop_stale_held_colours()

    now = deps.clock()
    playing = deps.playing()
    _rt.playing = playing
    if playing is True:
        _rt.quiet_since = None
    elif playing is False and _rt.quiet_since is None:
        _rt.quiet_since = now

    # MEDIA LIGHTING off reads as "ignore" here too, so a flag flipped down
    # mid-show falls straight through to the re-enter branch below and the
    # room glides back to the clock mode over the flip's own 5 s glide.
    if effective_music(mode) == "show":
        if playing is True and _rt.phase != PHASE_MUSIC:
            await _hand_in(mode)
            await _sync_hue()
            return
        if _rt.phase == PHASE_MUSIC:
            quiet_for = (now - _rt.quiet_since) if _rt.quiet_since is not None else 0.0
            # A device switch mid-song (deps.music_device_mismatch —
            # confirmed STILL playing, just on a now-disallowed device)
            # hands out right away: music_debounce_s exists to ride out a
            # genuine stop/inter-song gap, not to keep the room reacting
            # to a device he deliberately moved off of.
            device_mismatch = deps.music_device_mismatch()
            if playing is False and (device_mismatch
                                     or quiet_for >= mode.transitions.music_debounce_s):
                why = ("playing on a device outside the allowed list"
                      if device_mismatch else "music stopped")
                await _enter(mode, mode.transitions.music_return_glide_s,
                             why=why, refire=True,
                             prefer_remembered=True)
            elif (_rt.music_mode_id != mode.id
                  or _rt.music_mode_updated_ms != mode.updated_ms):
                # The mode changed (or was edited) while the show has the
                # room: its music levels follow; the rest waits for the
                # hand-out.
                _push_music_levels(mode)
            await _sync_hue()
            return

    if _rt.phase == PHASE_STANDBY and _rt.applied_mode_id == mode.id:
        await _enter(mode, RESUME_GLIDE_S, why="resumed after standby")
    elif _rt.phase != PHASE_RESTING or _rt.applied_mode_id != mode.id:
        # The first pass of this process re-enters the mode it was in: the
        # remembered scene and colour, so a restart keeps the picture.
        first = _rt.reason == "not started"
        why = "restart" if first else "mode change"
        glide = st.glide_s
        if first:
            glide = max(glide, mode.transitions.button_glide_s)
        await _enter(mode, glide, why=why, prefer_remembered=True)
    elif _rt.applied_updated_ms != mode.updated_ms:
        await _enter(mode, mode.transitions.button_glide_s, why="mode edited")
    elif _rt.applied_season != _season_stamp(mode):
        # A SEASON CAME ON OR WENT OFF (spectra/services/seasons.py's own
        # "THE BOUNDARY"). The stamp is mode-aware, so this fires only when
        # the season actually changes what THIS mode shows; a person's flip
        # glides over the mode's button glide and the date clock's over its
        # clock glide, because a date change is a clock change. THE SLEEP
        # CLAUSE comes first: while the effective mode is one he made quiet
        # (ignores music and never moves) or one that switches everything
        # off, the flip is recorded and nothing is painted until the next
        # ordinary mode entry.
        from spectra.services import seasons
        quiet = seasons.quiet_mode_reason(mode)
        _rt.season_deferred = quiet
        if quiet is None:
            await _enter(mode, seasons.boundary_glide_s(mode),
                         why=f"season {seasons.active_name() or 'off'}")
        else:
            await _maintain(mode, now)
    else:
        _rt.season_deferred = None
        await _maintain(mode, now)
    await _sync_hue()


async def run_supervised() -> None:
    while True:
        await tick()
        await asyncio.sleep(TICK_S)


async def reapply() -> None:
    """The library's energy settings changed (phase 3): a RESTING mode's
    frame-rate caps are re-resolved and pushed now, nothing else moves. The
    energy pass picks up the rest on this same tick."""
    async with _get_lock():
        try:
            mode = current_mode()
            kind, _reason = gate()
            if mode is not None and kind is None and _rt.phase == PHASE_RESTING:
                caps = build_plan(mode).caps
                if _rt.caps_due_at is not None:
                    # An entry's glide is still running: the re-resolved
                    # caps replace what it deferred rather than landing on
                    # the transition the deferral exists to protect.
                    _rt.caps_pending = dict(caps)
                else:
                    from fx import device_rate
                    device_rate.set_caps(caps)
                    _rt.caps_pushed = bool(caps)
        except Exception:                                # noqa: BLE001
            logger.exception("house: re-applying the energy settings failed")
    await tick()


#: Settings that no longer exist, and why — a PUT naming one is refused by
#: name rather than silently ignored (HouseSettings is extra="ignore", so a
#: stored library carrying them still loads).
RETIRED_SETTINGS = {
    "own_brightness": ("retired 2026-10-12 — a WLED's master brightness is "
                       "Home Assistant's; Disco Lights never writes it and its "
                       "power follows the house mode"),
    "owned_brightness": ("retired 2026-10-12 — a WLED's master brightness is "
                         "Home Assistant's; Disco Lights never writes it"),
}


async def apply_settings_patch(body: dict) -> dict:
    """THE ONE HOUSE-SETTINGS WRITER — the exact merge PUT /api/house/
    settings has always done (spectra/api/house.py's own put_settings),
    factored out here (Sonic coverage audit build item 10) so the HTTP
    route and Sonic's house_console.py share one definition and can never
    diverge on what a settings save does: a partial `voice_looks` edit
    keeps every OTHER voice state as he set it; a partial `energy` edit
    (one keep-alive, one resting-fps entry) keeps everything else in that
    block as he set it, with a `None` resting_fps value REMOVING that
    key rather than storing a null; `enabled`/`hue_excluded_lights`
    moving re-applies immediately rather than waiting for the next
    supervisor tick; any OTHER `energy` edit re-enters the current mode
    so a changed default lands now.

    Raises ValueError (the pydantic errors, pre-joined into one message)
    on a body HouseSettings would reject — never persists a partial
    write. Returns the route's own response shape:
    {"settings": {...}, "lighting": {...}?} — `lighting` present only
    when enabled/hue_excluded_lights actually moved."""
    from spectra.models.house_mode import HouseSettings
    current = house_store.load_library().settings.model_dump()
    body = dict(body or {})
    retired = sorted(k for k in body if k in RETIRED_SETTINGS)
    if retired:
        raise ValueError("; ".join(f"{k}: {RETIRED_SETTINGS[k]}" for k in retired))
    if isinstance(body.get("voice_looks"), dict):
        looks = {k: dict(v) for k, v in current["voice_looks"].items()}
        for state, look in body["voice_looks"].items():
            looks[state] = {**looks.get(state, {}),
                            **(look if isinstance(look, dict) else {})}
        body["voice_looks"] = looks
    if isinstance(body.get("energy"), dict):
        energy = dict(current.get("energy") or {})
        patch = dict(body["energy"])
        if isinstance(patch.get("resting_fps"), dict):
            fps = dict(energy.get("resting_fps") or {})
            for k, v in patch["resting_fps"].items():
                if v is None:
                    fps.pop(k, None)
                else:
                    fps[k] = v
            patch["resting_fps"] = fps
        body["energy"] = {**energy, **patch}
    try:
        merged = HouseSettings(**{**current, **body})
    except ValidationError as exc:
        raise ValueError("; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                                   for e in exc.errors())) from exc
    saved = house_store.put_settings(merged)
    from spectra.services import house_fixtures
    house_fixtures.kick()
    if "energy" in body:
        await reapply()
    out: dict = {"settings": saved.model_dump()}
    if (current.get("enabled") != saved.enabled
            or current.get("hue_excluded_lights") != saved.hue_excluded_lights):
        _record("switched", {"enabled": saved.enabled,
                             "hue_excluded_lights": saved.hue_excluded_lights})
        await tick()
        out["lighting"] = status_dict()
    return out


# ── phases ─────────────────────────────────────────────────────────────────

def _drop_stale_held_colours() -> list:
    """Clear every held colour whose mode stamp is no longer the effective
    one. Never raises: a failure here must not stop a tick."""
    from spectra.services import house_fixtures
    try:
        return house_fixtures.drop_held_colors(held_colour_stamp())
    except Exception:                                    # noqa: BLE001
        logger.exception("house: dropping stale held fixture colours failed")
        return []


async def _go_inactive(why: str, *, fade_s: float, write_motion: bool) -> None:
    # The layer is stepping down (off/refused/no mode) — it is no longer
    # driving, so the room's stored display_mode governs again. Gated on
    # the same transition check as _let_go below: resync only on the edge
    # into inactive, never on every tick a lastingly-inactive layer is
    # re-confirmed as inactive.
    if (_rt.phase != PHASE_INACTIVE or _rt.base_pushed or _rt.caps_pushed
            or _rt.motion_applied):
        await _resync_dark_light_override()
        await _let_go(fade_s=fade_s, write_motion=write_motion)
        if _rt.phase != PHASE_INACTIVE:
            _record("inactive", {"reason": why})
    _rt.phase = PHASE_INACTIVE
    _rt.reason = why
    _rt.applied_mode_id = None
    _rt.applied_updated_ms = None
    _rt.off_ready = {}
    _rt.motion_authored = {}
    _rt.motion_applied = {}
    _rt.motion_key = None
    await _sync_hue()


def _go_standby(why: str) -> None:
    """No writes. Caps lifted (a capture wants fresh frames); the output
    layer is suspended by the Light Show's supervisor (not for a colour
    preview alone — show_output.suspension_reason), and the base stays
    installed either way."""
    if _rt.phase != PHASE_STANDBY:
        _record("standby", {"reason": why})
    _forget_pending_caps()
    if _rt.caps_pushed:
        from fx import device_rate
        device_rate.clear()
        _rt.caps_pushed = False
    if _rt.phase in (PHASE_RESTING, PHASE_STANDBY):
        _rt.phase = PHASE_STANDBY
    _rt.reason = why
    # Standby is one of the holds the re-roll waits out; the resume's own
    # _enter restarts the interval (see _reroll_colour).
    _rt.last_reroll_at = None
    _rt.reroll_paused = None


async def _let_go(*, fade_s: float, write_motion: bool) -> None:
    """Take the mode's look off the room: base levels faded back, caps
    lifted, motion restored to what the scene authored (only while that
    scene is still the one showing — a newer fire already authored its
    own)."""
    from fx import device_rate
    from spectra.services import show_output
    if _rt.base_pushed or show_output.base_snapshot()["levels"] \
            or show_output.base_snapshot()["states"]:
        show_output.set_base({}, {}, fade_s=fade_s)
        _rt.base_pushed = False
    _rt.music_levels = {}
    _rt.music_mode_id = None
    _rt.music_mode_updated_ms = None
    # The re-roll clock belongs to a RESTING mode: the layer is letting go,
    # so it is owed to nobody and the next _enter starts it afresh. Left
    # standing, `reroll_paused` would also go stale in the status.
    _rt.last_reroll_at = None
    _rt.reroll_paused = None
    # The way out lifts the caps at the START of the fade (the fade back is
    # the same hand-over as the way in and is owed the same full rate), and
    # anything an entry's glide still has deferred is dropped unpushed.
    _forget_pending_caps()
    if _rt.caps_pushed:
        device_rate.clear()
        _rt.caps_pushed = False
    if write_motion:
        await _restore_motion(fade_s)
    else:
        _rt.motion_applied = {}


def music_levels(mode: HouseMode) -> dict:
    """device -> 0..2 while the music show has the room (the hooks'
    `music_level`). Later hooks win; take scope respected by
    resolve_target."""
    from spectra.services import show_output
    out: dict = {}
    for hook in mode.fixtures:
        if hook.music_level is None:
            continue
        devices, _problems = show_output.resolve_target(hook.target.model_dump())
        for did in devices:
            out[did] = hook.music_level / 100.0
    return out


async def _hand_in(mode: HouseMode) -> None:
    # Music is taking the room back — the house mode is no longer
    # governing, so the room's stored display_mode (Dark/Light) resumes
    # before the show's own writes start landing.
    await _resync_dark_light_override()
    await _let_go(fade_s=HAND_IN_FADE_S, write_motion=True)
    # A resting look's "off" is the mode's, not the show's: every fixture is
    # powered and streamed for the music (house_fixtures reads this).
    _rt.off_ready = {}
    _push_music_levels(mode)
    _rt.phase = PHASE_MUSIC
    _rt.reason = "music is playing — the show has the room"
    _rt.hue_ramp_ms = int(HAND_IN_FADE_S * 1000)
    _record("music_in", {"mode": mode.name,
                         "music_levels": len(_rt.music_levels)})


def _push_music_levels(mode: HouseMode) -> None:
    from spectra.services import show_output
    levels = music_levels(mode)
    _rt.music_mode_id = mode.id
    _rt.music_mode_updated_ms = mode.updated_ms
    if levels == _rt.music_levels and _rt.base_pushed == bool(levels):
        return
    show_output.set_base(levels, {}, fade_s=HAND_IN_FADE_S)
    _rt.music_levels = levels
    _rt.base_pushed = bool(levels)


async def _enter(mode: HouseMode, glide_s: float, *, why: str,
                 refire: bool = False, prefer_remembered: bool = False) -> None:
    glide_s = max(0.0, float(glide_s))
    # The house mode is about to (re)paint its own look — clear the global
    # Dark/Light override BEFORE it fires, so its first write already
    # lands unclamped instead of flashing black/light-biased for one frame.
    await _resync_dark_light_override()
    plan = build_plan(mode)
    from fx import device_rate
    from spectra.services import show_output
    # A fixture already dark (the previous mode had it off too, or a restart
    # re-installed the snapshot) needs no fade before it is switched off.
    already_dark = {d for d, state in show_output.base_snapshot()["states"].items()
                    if state == "dark"}
    show_output.set_base(plan.levels, plan.states, colors=plan.colors,
                         fade_s=glide_s)
    _rt.base_pushed = bool(plan.levels or plan.states)
    _rt.music_levels = {}
    _rt.music_mode_id = None
    _rt.music_mode_updated_ms = None
    now = deps.clock()
    # THE RESTING CAPS LAND AFTER THE GLIDE, NOT ON ITS FIRST FRAME (the
    # Admiral, 2026-11-29: "when I change from house mode on to off and
    # vice versa, the 1d strips like TV Backlight get really flashy and
    # stroby... something wrong with how it transitions").
    #
    # A mode's per-fixture `fps` is an ENERGY ceiling for a mode AT REST
    # (house_energy.py's RESTING CAPS). Pushed here, at the instant the
    # entry begins, it governs the GLIDE itself: his Standard mode asks 10
    # fps of the porch rail and the dining table (measured 49 -> 8.5) and
    # 20 of the TV backlight's virtual (measured 25 -> 17.5), so the scene
    # crossfade, the base fade, the colour-set glide and the motion glide —
    # the hand-over he should see as one clean fade — were all rendered at
    # the resting rate from their very first frame, and the rate STEP
    # itself dumped each fixture's held timing frames in one burst
    # (fx/devices/__init__.py _release_due). The crystal never showed any
    # of it: its hook asks 60 of a device configured at 30, so no cap of
    # its own ever bites and its rate never moves — exactly the 1D-only
    # asymmetry he reported.
    #
    # So the room keeps its full rate for the length of the glide and the
    # caps are pushed once it has finished (_settle_caps, from _maintain on
    # the next tick). The saving lands a few seconds later, which costs
    # nothing the energy phase was measured for.
    device_rate.set_caps({})
    _rt.caps_pushed = False
    _rt.caps_pending = dict(plan.caps)
    _rt.caps_due_at = now + glide_s
    # OFF MEANS NO STREAM: the fade to black above runs first (capped by the
    # output layer's own longest fade); the switch-off waits for it.
    fade_done = now + min(glide_s, show_output.MAX_FADE_MS / 1000.0) + OFF_AFTER_FADE_S
    _rt.off_ready = {did: (now if did in already_dark else fade_done)
                     for did in plan.power_off}
    _rt.hue_ramp_ms = int(glide_s * 1000)
    look = await _apply_scene_and_colour(mode, glide_s, refire=refire,
                                         prefer_remembered=prefer_remembered)
    # Motion AFTER the scene: a fire re-baselines the conductor, and the
    # virtuals it writes motion onto are the new scene's.
    await _apply_motion(mode, glide_s)
    now = deps.clock()
    _rt.last_scene_at = now
    # The re-roll clock starts from the entry, like the scene flow clock:
    # the mode has just landed its colours (or deliberately kept the ones
    # showing), so the first re-roll is a full interval away. This is also
    # what makes a RESTART quiet — _rt is in memory, so the first tick of a
    # new process enters the mode and starts the interval here instead of
    # finding an ancient timestamp and firing a burst.
    _rt.last_reroll_at = now
    _rt.reroll_paused = None
    _rt.phase = PHASE_RESTING
    _rt.reason = why
    _rt.applied_mode_id = mode.id
    _rt.applied_updated_ms = mode.updated_ms
    _rt.applied_glide_s = glide_s
    _rt.applied_season = _season_stamp(mode)
    _rt.season_deferred = None
    _rt.entered_at = now
    _rt.last_problems = plan.problems + look.get("problems", [])
    _record("enter", {"mode": mode.name, "why": why, "glide_s": glide_s,
                      **{k: v for k, v in look.items() if k != "problems"},
                      "levels": len(plan.levels), "caps": len(plan.caps),
                      "off": len(plan.states), "problems": _rt.last_problems})


def _settle_caps() -> None:
    """Push the resting frame-rate caps the entry deferred, once its glide
    has finished (THE RESTING CAPS LAND AFTER THE GLIDE in `_enter`).
    Idempotent, and a no-op whenever nothing is owed — a mode with no caps
    at all never defers anything."""
    if _rt.caps_due_at is None:
        return
    if deps.clock() < _rt.caps_due_at:
        return
    from fx import device_rate
    caps = _rt.caps_pending or {}
    device_rate.set_caps(caps)
    _rt.caps_pushed = bool(caps)
    _rt.caps_pending = None
    _rt.caps_due_at = None


def _forget_pending_caps() -> None:
    """The layer is no longer driving (stepped down, handed the room to the
    music, on standby): caps deferred by an entry are owed to nobody."""
    _rt.caps_pending = None
    _rt.caps_due_at = None


async def _maintain(mode: HouseMode, now: float) -> None:
    """While resting: a held colour that arrived or went, the deferred
    resting caps, the flow clock, the colour re-roll clock, and motion
    re-applied if someone else fired a scene under the mode (a Light Show
    step, a pin)."""
    _settle_held_colours(mode)
    _settle_caps()
    every = mode.flow.scene_every_min
    if (every > 0 and _rt.last_scene_at is not None
            and now - _rt.last_scene_at >= every * 60.0):
        look = await _flow_scene(mode)
        _rt.last_scene_at = now
        if look.get("scene_fired"):
            # A scene fire lands its own colours: the re-roll interval
            # restarts from it rather than adding a second colour change
            # seconds later. ONLY on an actual fire - resetting it when
            # _flow_scene DECLINED (a pool holding nothing but the scene
            # already showing, a pinned Force Scene, a skipped fire)
            # starves every re-roll interval longer than the flow clock's
            # own, and his Standard is 1 min against 3.
            _rt.last_reroll_at = now
            _record("flow", {"mode": mode.name, **{k: v for k, v in look.items()
                                                  if k != "problems"}})
            await _apply_motion(mode, mode.transitions.clock_glide_s)
            return
    await _reroll_colour(mode, now)
    if _rebaseline_key() != _rt.motion_key:
        await _apply_motion(mode, MOTION_REAPPLY_GLIDE_S)


def _settle_held_colours(mode: HouseMode) -> None:
    """A HELD COLOUR THAT ARRIVED, CHANGED OR WENT MID-MODE (HOUS-413-1).
    `_enter` reads the overrides into every plan it builds, so a colour
    sent while the mode CHANGES needs nothing; this is the other case — the
    mode has not changed, the panel has — and it is the only reason the
    resting layer re-pushes its own base.

    Glided over the mode's button glide, the same glide a press gets. A
    no-op whenever the held colours have not changed since this layer last
    settled against them (`_rt.held_colour_key`), which is every ordinary
    tick — one dict read, no `build_plan`. When they HAVE changed, the base
    is re-pushed only if the PLAN's colours differ from what is installed,
    so a colour held on a fixture the mode switches off (never installed,
    by design — see `_apply_held_colours`) settles without painting
    anything. Never raises."""
    from spectra.services import house_fixtures, show_output
    try:
        held = house_fixtures.held_colors()
        key = tuple(sorted((d, tuple(c)) for d, c in held.items()))
        if key == _rt.held_colour_key:
            return
        installed = {d: tuple(c) for d, c in
                     show_output.base_snapshot()["colors"].items()}
        plan = build_plan(mode)
        if plan.colors != installed:
            show_output.set_base(plan.levels, plan.states, colors=plan.colors,
                                 fade_s=mode.transitions.button_glide_s)
            _rt.base_pushed = bool(plan.levels or plan.states)
            _record("held_colour", {"mode": mode.name, "colors": plan.colors})
        _rt.held_colour_key = key
    except Exception:                                    # noqa: BLE001
        logger.exception("house: re-pushing the base for a held colour failed")


async def _sync_hue() -> None:
    """Ask the Hue Hold gate to re-read the directive whenever it changed
    (it also re-reads on every bridge broadcast)."""
    try:
        d = hue_directive()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: hue directive failed")
        d = None
    key = d.looks if d is not None else None
    if key == _rt.hue_key:
        return
    _rt.hue_key = key
    try:
        await deps.sync_hue()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: Hue Hold sync failed")


# ── the plan ───────────────────────────────────────────────────────────────

def _virtuals_for(target: dict, live_vids: list[str]) -> list[str]:
    kind = target.get("kind", "everything")
    if kind == "everything":
        return list(live_vids)
    if kind == "category":
        from fx import device_model
        cat = set(device_model.get_virtuals_for_category(target.get("id") or ""))
        return [v for v in live_vids if v in cat]
    if kind == "fixture":
        from spectra.services import show_output
        host = show_output._host()
        if host is None:
            return []
        return [v for v in live_vids
                if target.get("id") in show_output._virtual_devices(host, v)]
    return []


def build_plan(mode: HouseMode) -> Plan:
    """Resolve the mode's fixture hooks against the live room. Hooks apply
    in order; a later hook wins a field an earlier one set. A target that
    resolves to nothing is a stated problem, never a guess. Take scope is
    respected by construction: show_output.resolve_target only ever returns
    fixtures the current take holds."""
    from spectra.services import show_output
    plan = Plan()
    plan.caps.update(resting_caps())
    for i, hook in enumerate(mode.fixtures, 1):
        target = hook.target.model_dump()
        wants_device = hook.level is not None or hook.off or hook.fps is not None
        if wants_device:
            devices, problems = show_output.resolve_target(target)
            if not devices:
                plan.problems.append(f"fixture setting {i}: "
                                     + ("; ".join(problems) or "reaches no fixture"))
            for did in devices:
                if hook.level is not None:
                    plan.levels[did] = hook.level / 100.0
                if hook.off:
                    plan.states[did] = "dark"
                if hook.fps is not None:
                    plan.caps[did] = int(hook.fps)
    _apply_held_colours(plan)
    # THE ONE-LINE TRAP (data/fixture-color-plan/report.md §4.2). Every key
    # of `states` used to be a fixture to switch OFF, which was exactly
    # right while "dark" was the only state there. With a held colour's
    # "steady" in the same dict, an unnarrowed line here would switch off
    # the very strip the colour is held on.
    plan.power_off = _switchable(sorted(d for d, st in plan.states.items()
                                        if st == "dark"))
    plan.motion = motion_targets(mode)
    return plan


def _apply_held_colours(plan: Plan) -> None:
    """Lay the held colours (HOUS-413-1) into a plan's base look, AFTER the
    mode's own hooks so the mode always wins:

      * a fixture the mode switches OFF keeps its "dark" — the colour is
        simply not in the plan, so it is never painted and `power_off`
        still names the fixture. This is the safety property House's whole
        question rests on: a held colour can only ever be seen on a fixture
        the current mode already leaves streamed and powered, and it cannot
        turn anything on (report §4.1);
      * a fixture with no `off` gets "steady" + its colour, at whatever
        level the mode set — the colour is the mode's picture for that
        fixture, scaled by the mode's own level and Home Assistant's
        brightness exactly like any other frame.

    Never raises: an unreadable override store leaves the plan as the
    mode authored it."""
    from spectra.services import house_fixtures
    try:
        held = house_fixtures.held_colors()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: reading the held fixture colours failed — "
                         "the mode's own look stands")
        return
    for did, rgb in held.items():
        if plan.states.get(did) == "dark":
            continue
        plan.states[did] = "steady"
        plan.colors[did] = rgb


def resting_caps() -> dict:
    """device -> fps: the library's default resting caps (settings.energy.
    resting_fps), resolved against the live room. Keys are a category or a
    fixture id; a fixture id wins over its category. A key that reaches no
    live fixture is skipped (it may be outside today's take)."""
    from spectra.services import show_output
    try:
        table = house_store.load_library().settings.energy.resting_fps
    except Exception:                                    # noqa: BLE001
        logger.exception("house: resting caps unreadable — none applied")
        return {}
    host = show_output._host()
    out: dict = {}
    fixtures: dict = {}
    for key, fps in table.items():
        if host is not None and key in host.devices:
            fixtures[key] = int(fps)
            continue
        devices, _problems = show_output.resolve_target({"kind": "category", "id": key})
        for did in devices:
            out[did] = min(int(fps), out.get(did, int(fps)))
    for did, fps in fixtures.items():
        devices, _problems = show_output.resolve_target({"kind": "fixture", "id": did})
        for d in devices:
            out[d] = fps
    return out


def _switchable(device_ids: list) -> list:
    """The WLEDs among these devices — the fixtures an "off" can switch off
    (a Hue area's off is its Hue look; a dummy has no switch)."""
    from spectra.services import show_output
    host = show_output._host()
    if host is None:
        return []
    out = []
    for did in device_ids:
        dev = host.devices.get(did)
        if str(getattr(dev, "type", "") or "").lower() == "wled":
            out.append(did)
    return out


def preinstall_off(device_ids) -> None:
    """A restart re-installs the WLEDs the mode had switched off BEFORE the
    first pass (house_restart.prepare_for_resume), already faded: the
    fixtures half then keeps them withheld instead of switching them back on
    for the second or two before the mode is re-entered."""
    if _rt.phase == PHASE_INACTIVE and _rt.reason == "not started":
        _rt.off_ready = {str(d): 0.0 for d in (device_ids or [])}


def switched_off_by_mode() -> list:
    """Every WLED the current mode switches off (faded or not) — the restart
    snapshot keeps it."""
    return sorted(_rt.off_ready)


def mode_off_devices() -> dict:
    """device -> the mode's name, for every WLED the RESTING mode switches
    off whose fade to black is done — what house_fixtures withholds and
    powers down. Empty while the music show has the room, on standby, or
    with no mode driving."""
    if _rt.phase in (PHASE_MUSIC, PHASE_STANDBY) or not _rt.off_ready:
        return {}
    now = deps.clock()
    mode = current_mode()
    name = mode.name if mode is not None else "the house mode"
    return {did: name for did, ready in _rt.off_ready.items() if now >= ready}


def mode_off_phase_active() -> bool:
    """Is the current phase one where `mode_off_devices()` could ever name
    a fixture — i.e. NOT `PHASE_MUSIC` or `PHASE_STANDBY`, where
    `_hand_in()`/`_go_standby()` keep every fixture powered and streamed
    for the music. `house_fixtures.desired()`'s pending-power-off branch
    (fed by `mode_power_off_scope()`, which deliberately ignores phase —
    see that function's own docstring) must defer to this the same way
    `mode_off_devices()` already does, or it can withhold a fixture the
    music phase guarantees is driven."""
    return _rt.phase not in (PHASE_MUSIC, PHASE_STANDBY)


def mode_power_off_scope() -> set[str]:
    """Every WLED the CURRENT mode's plan powers off, computed straight
    from the mode's own config — never from `_rt.off_ready`, which this
    module's own `_enter()` only populates once ITS supervisor tick has
    caught up with a fresh take. house_fixtures.py runs its own
    independent 1 s loop, so the room can become SPECTRA's and that
    loop's own default-everything-ON fallback can fire BEFORE `_enter()`
    has even started — `_rt.off_ready` is still `{}` at that instant, not
    merely unready. Found 2026-10-05 (the dining-table flash): a fixture
    the mode plan would shortly power off was switched ON first, because
    nothing told house_fixtures the mode's plan at all. This is that
    telling — a fixture named here gets NO action from house_fixtures
    until `mode_off_devices()` itself claims it (never guessed ON in the
    meantime; the night rule: never switch a fixture from off to on as a
    side effect). Empty with no mode or on a mode with nothing to power
    off."""
    mode = current_mode()
    if mode is None:
        return set()
    try:
        return set(build_plan(mode).power_off)
    except Exception:                                    # noqa: BLE001
        logger.exception("house: computing the power-off scope failed")
        return set()


def motion_targets(mode: HouseMode) -> dict:
    """virtual -> resting speed (0..1) for the virtuals the conductor
    tracks NOW (the scene showing). Later hooks win."""
    try:
        live_vids = list(deps.conductor().virtuals)
    except Exception:                                    # noqa: BLE001
        live_vids = []
    out: dict = {}
    for hook in mode.fixtures:
        if hook.motion is None:
            continue
        for vid in _virtuals_for(hook.target.model_dump(), live_vids):
            out[vid] = float(hook.motion)
    return out


# ── scenes and colours ─────────────────────────────────────────────────────

def _eligible_scenes(mode: HouseMode) -> list[tuple[Any, float]]:
    from spectra.services import mode_availability, scene_store
    from spectra.services.room_controls import load_room_controls
    room_mode = load_room_controls().display_mode
    out = []
    for pick in mode.scenes:
        if pick.weight <= 0:
            continue
        scene = scene_store.get_by_id(pick.scene_id)
        if scene is None or getattr(scene, "disabled", False):
            continue
        if not mode_availability.available_in_room_mode(
                getattr(scene, "display_availability", "default"), room_mode):
            continue
        out.append((scene, pick.weight))
    return out


def _eligible_cards(mode: HouseMode) -> list[tuple[Any, float]]:
    from spectra.services import color_sets
    out = []
    for pick in mode.color_sets:
        if pick.weight <= 0:
            continue
        card = color_sets.get_by_id(pick.card_id)
        if card is None or getattr(card, "disabled", False):
            continue
        out.append((card, pick.weight))
    return out


def _draw(items: list[tuple[Any, float]], exclude_id: Optional[str] = None):
    pool = [(x, w) for x, w in items if getattr(x, "id", None) != exclude_id] \
        if len(items) > 1 else list(items)
    if not pool:
        return None
    return _rng.choices([x for x, _ in pool], weights=[w for _, w in pool], k=1)[0]


def _current_scene_id() -> Optional[str]:
    try:
        scene = deps.conductor().scene
        return scene.id if scene is not None else None
    except Exception:                                    # noqa: BLE001
        return None


async def _apply_scene_and_colour(mode: HouseMode, glide_s: float, *,
                                  refire: bool, prefer_remembered: bool) -> dict:
    """Land the mode's scene and colour set. Returns what it did.

    FORCE COLOUR (2026-10-05, the Admiral's ruling: "house modes must
    ignore Force Colour and use their own colour sets") is deliberately
    NOT consulted here — a house mode picks its own card exactly as if
    nothing were pinned. The pin itself, and every OTHER choke point it
    governs (music/trigger-driven colour selection, an explicit human
    press), are untouched; `fire_scene_by_id`'s own Force Colour
    substitution is gated on `origin != "house"` for the same reason, so
    the card resolved here actually reaches the room instead of being
    replaced at fire time. Force SCENE is a separate pin and keeps its
    existing deferral below — the Admiral was not asked about it."""
    from spectra.services.room_controls import load_room_controls
    controls = load_room_controls()
    st = house_store.state()
    out: dict = {"problems": []}
    scenes = _eligible_scenes(mode)
    cards = _eligible_cards(mode)
    if mode.scenes and not scenes:
        out["problems"].append("none of the mode's scenes can fire "
                               "(missing, disabled, or not available in this display mode)")
    if mode.color_sets and not cards:
        out["problems"].append("none of the mode's colour sets exist or are enabled")
    pinned_scene = bool(controls.force_scene_enabled and controls.force_scene_scene_id)
    current = _current_scene_id()
    scene_ids = {s.id for s, _ in scenes}

    card = None
    if cards:
        active_id = deps.active_set_id()
        pool_ids = _expanded_set_ids(mode)
        if active_id is not None and active_id in pool_ids and not refire:
            card = None             # the room already wears one of the mode's sets
        else:
            remembered = next((c for c, _ in cards if c.id == st.color_card_id), None) \
                if prefer_remembered else None
            card = remembered or _draw(cards)

    scene = None
    if scenes and not pinned_scene:
        if current in scene_ids and not refire:
            scene = None            # keep it — a pure glide between modes
        else:
            remembered = next((s for s, _ in scenes if s.id == st.scene_id), None) \
                if prefer_remembered else None
            scene = remembered or _draw(scenes, exclude_id=None)
    elif scenes and pinned_scene:
        out["problems"].append("Force Scene is pinned — the mode's scenes wait")

    glide_ms = int(glide_s * 1000)
    if scene is not None:
        res = await deps.fire_scene(
            scene.id, color_set_id=(card.id if card is not None else None),
            intensity=mode.flow.intensity,
            dwell_tolerance_s=HOUSE_DWELL_TOLERANCE_S,
            transition_ms=glide_ms, origin="house")
        skipped = (res or {}).get("skipped")
        if skipped:
            out["problems"].append(f"scene {scene.name!r} did not fire ({skipped})")
        else:
            out["scene_fired"] = scene.name
            st.scene_id = scene.id
            if card is not None:
                out["colour_set"] = card.name
                st.color_card_id = card.id
            house_store.save_state()
            return out
    if card is not None:
        from spectra.services import color_set_groups
        try:
            resolved = color_set_groups.resolve_ref(card.id)
        except ValueError as exc:
            out["problems"].append(str(exc))
            return out
        await deps.apply_set(resolved, glide_ms)
        out["colour_set"] = card.name
        st.color_card_id = card.id
        house_store.save_state()
    if current is not None and current in scene_ids:
        out["scene_kept"] = current
    return out


async def _flow_scene(mode: HouseMode) -> dict:
    """The flow clock: a different scene from the pool (a one-scene pool
    never changes)."""
    from spectra.services.room_controls import load_room_controls
    controls = load_room_controls()
    if controls.force_scene_enabled and controls.force_scene_scene_id:
        return {}
    scenes = _eligible_scenes(mode)
    current = _current_scene_id()
    candidates = [(s, w) for s, w in scenes if s.id != current]
    if not candidates:
        return {}
    scene = _draw(candidates)
    res = await deps.fire_scene(
        scene.id, color_set_id=None, intensity=mode.flow.intensity,
        dwell_tolerance_s=HOUSE_DWELL_TOLERANCE_S,
        transition_ms=int(mode.transitions.clock_glide_s * 1000), origin="house")
    if (res or {}).get("skipped"):
        return {"problems": [f"scene {scene.name!r} did not fire ({res['skipped']})"]}
    st = house_store.state()
    st.scene_id = scene.id
    house_store.save_state()
    return {"scene_fired": scene.name}


# ── the colour re-roll ─────────────────────────────────────────────────────

def _reroll_pause_reason(mode: HouseMode) -> Optional[str]:
    """Why a re-roll must not fire this tick, or None.

    A re-roll is a visible change to the room's colours, so it only ever
    fires while the mode genuinely OWNS them. Three of the holds the ask
    names never reach here at all and are listed for the reader rather
    than re-checked: a preview, a camera run and a night run put the whole
    layer on STANDBY (`gate()` answers "standby", so `_tick_locked` never
    calls `_maintain`), house lighting switched off and a room that is not
    SPECTRA's answer "off"/"refused" the same way, and a `music: "show"`
    mode has already handed the room to the music show (PHASE_MUSIC)
    before this point. What is left to check is everything that can hold
    the room's colour while the mode is still, technically, resting:

      * MUSIC playing under a "calm" or "ignore" mode — the room keeps the
        mode's look by definition there, so the colours stay put too.
      * A MEDIA SOURCE on. With the Media Lighting flag armed this is
        already the TV mode's business; with it off the clock mode keeps
        driving, and a film is not the moment to re-roll his room.
      * FORCE COLOUR pinned. A resting mode ignores the pin when it picks
        its OWN card (the Admiral, 2026-10-05, `_apply_scene_and_colour`'s
        docstring) and that is untouched: the mode still wears its own
        colours. But the pin's whole meaning is "stop changing colour", so
        the re-roll CLOCK honours it and resumes when he unpins.
      * An ACTIVE 2D GRADIENT. It has replaced the wheel journey as the
        room's colour source (drift_conductor's "gradient drift"); landing
        a set over it would fight it.

    Never raises: an unreadable room-controls file pauses nothing, which
    leaves the re-roll behaving exactly as it does with no pin at all."""
    if _rt.playing is True:
        return "music is playing"
    if media_active():
        return "a media source is on"
    try:
        from spectra.services import force_color
        from spectra.services.room_controls import load_room_controls
        controls = load_room_controls()
        if force_color.active(controls):
            return "Force Colour is pinned"
        if getattr(controls, "active_gradient_id", None):
            return "a gradient is driving the room's colour"
    except Exception:                                    # noqa: BLE001
        logger.exception("house: re-roll pause check failed — not pausing")
    return None


async def _reroll_colour(mode: HouseMode, now: float) -> None:
    """THE RE-ROLL CLOCK (the Admiral, 2026-12-01: "a separate setting for
    re-roll frequency. Default 3 minutes. Also add a fade time for when it
    rerolls"). Every `flow.reroll_every_min` of resting, land a DIFFERENT
    card from the mode's own pool over `flow.reroll_fade_s` — one discrete
    change, never a blend; the journey itself is held still for the whole
    time (`journey_override`).

    While something else holds the room (`_reroll_pause_reason`) the clock
    SLIDES forward instead of banking a backlog, so the end of a film or a
    hand-out from music is followed by a full fresh interval rather than a
    burst of re-rolls."""
    flow = mode.flow
    if flow.colour_change != REROLL or flow.reroll_every_min <= 0.0:
        _rt.reroll_paused = None
        return
    why = _reroll_pause_reason(mode)
    _rt.reroll_paused = why
    if why is not None:
        _rt.last_reroll_at = now
        return
    if _rt.last_reroll_at is None:
        _rt.last_reroll_at = now
        return
    if now - _rt.last_reroll_at < flow.reroll_every_min * 60.0:
        return
    # The clock restarts whatever the draw decides — a pool with nothing
    # else to show must not re-check every single tick.
    _rt.last_reroll_at = now
    out = await _draw_colour(mode, flow.reroll_fade_s)
    if out:
        # Recorded, never folded into _rt.last_problems: that field is the
        # ENTRY's own report and a re-roll must not blank it.
        _record("reroll", {"mode": mode.name, "fade_s": flow.reroll_fade_s,
                           **{k: v for k, v in out.items() if k != "problems"},
                           "problems": out.get("problems", [])})


async def _draw_colour(mode: HouseMode, fade_s: float) -> dict:
    """Draw one card from the mode's pool and land it as a single fade.
    Returns what it did, or {} when there was nothing to change.

    THE POOL'S OWN DRAW RULES DO THE EXCLUDING. With more than one card
    the weighted draw skips the card showing (`_draw`'s own exclude_id,
    the same call `_apply_scene_and_colour` and `_flow_scene` make). With
    ONE card — his Standard mode's shape: a single "Calm" GROUP holding
    the three Calm sets — the card cannot be excluded, and must not be:
    the three colours he means live INSIDE it, and the group's authored
    rotation (`color_set_groups._pick_member`: cycle/wrap or weighted,
    Palette Sync, exclude_current) is exactly what picks a different one.
    Resolving it here is what advances that rotation. A pool that resolves
    to the set already showing (one lone colour set, or a one-member
    group) changes nothing and is NOT faded — a 3-second fade from a
    colour to itself is a visible nothing."""
    from spectra.services import color_set_groups
    cards = _eligible_cards(mode)
    if not cards:
        if not mode.color_sets:
            return {}
        return {"problems": ["none of the mode's colour sets exist or are "
                             "enabled"]}
    st = house_store.state()
    card = _draw(cards, exclude_id=st.color_card_id)
    if card is None:
        return {}
    try:
        resolved = color_set_groups.resolve_ref(card.id)
    except ValueError as exc:
        return {"problems": [str(exc)]}
    if resolved.id == deps.active_set_id():
        return {}
    await deps.apply_set(resolved, int(max(0.0, fade_s) * 1000))
    st.color_card_id = card.id
    house_store.save_state()
    _rt.last_reroll_set = resolved.name
    return {"colour_set": resolved.name, "from_card": card.name}


# ── motion ─────────────────────────────────────────────────────────────────

def _rebaseline_key():
    """Identity of the conductor's current re-baseline: a new scene fire
    replaces its `virtuals` dict wholesale (DriftConductor.on_scene_fire)."""
    try:
        c = deps.conductor()
        return (id(c.virtuals), c.scene.id if c.scene is not None else None)
    except Exception:                                    # noqa: BLE001
        return None


async def _apply_motion(mode: HouseMode, glide_s: float) -> None:
    """Write each hooked virtual's motion param to its resting speed (a
    position in the param's registry range) as a glide, and carry it into
    the conductor's baseline so drift and the param watchdog agree."""
    from fx import device_model
    key = _rebaseline_key()
    if key != _rt.motion_key:
        _rt.motion_authored = {}
        _rt.motion_applied = {}
    c = deps.conductor()
    changes: dict = {}
    glide_ms = max(1, int(glide_s * 1000))
    for vid, motion in sorted(motion_targets(mode).items()):
        vstate = c.virtuals.get(vid)
        if vstate is None:
            continue
        param = device_model.motion_param_for(vstate.effect_type)
        if not param:
            continue
        meta = device_model.get_param_meta(vstate.effect_type, param) or {}
        lo, hi = meta.get("min"), meta.get("max")
        if lo is None or hi is None:
            continue
        target = float(lo) + float(motion) * (float(hi) - float(lo))
        authored = vstate.param_baseline.get(param, meta.get("default"))
        _rt.motion_authored.setdefault((vid, param), authored)
        if _rt.motion_applied.get((vid, param)) == target:
            continue
        await c.executor.glide(vid, vstate.effect_type, {param: target}, glide_ms)
        changes[(vid, param)] = target
        _rt.motion_applied[(vid, param)] = target
    if changes:
        c.on_surge(changes)
    _rt.motion_key = key


async def _restore_motion(fade_s: float) -> None:
    if not _rt.motion_applied:
        return
    if _rebaseline_key() != _rt.motion_key:
        # A newer scene fire already authored its own params.
        _rt.motion_applied = {}
        _rt.motion_authored = {}
        return
    c = deps.conductor()
    changes = {}
    glide_ms = max(1, int(fade_s * 1000))
    for (vid, param), _value in sorted(_rt.motion_applied.items()):
        vstate = c.virtuals.get(vid)
        authored = _rt.motion_authored.get((vid, param))
        if vstate is None or authored is None:
            continue
        await c.executor.glide(vid, vstate.effect_type, {param: authored}, glide_ms)
        changes[(vid, param)] = authored
    if changes:
        c.on_surge(changes)
    _rt.motion_applied = {}


# ── status ─────────────────────────────────────────────────────────────────

def status_dict() -> dict:
    """The `lighting` key on GET /api/engine/status and GET /api/house/mode
    — what Home Assistant reads back."""
    st = house_store.state()
    mode = current_mode()
    mapped = (house_store.mode_for_ha(st.ha_value) if st.ha_value else None)
    out: dict = {
        "mode": ({"id": mode.id, "name": mode.name} if mode is not None else None),
        "enabled": house_enabled(),
        "source": st.source or None,
        "since_ms": st.since_ms,
        "manual": st.manual,
        "ha_value": st.ha_value,
        "ha_value_ms": st.ha_value_ms,
        "ha_mapped_mode": mapped.name if mapped is not None else None,
        "active": _rt.phase in (PHASE_RESTING, PHASE_MUSIC),
        "phase": _rt.phase,
        "reason": _rt.reason,
        "problems": list(_rt.last_problems),
        "recent": list(reversed(_rt.recent[-5:])),
    }
    if st.manual and st.ha_value:
        out["manual_until"] = (f"Home Assistant's value changes from {st.ha_value!r}")
    # While the other engine holds the lights the house program's mode is
    # the one the music follows (house_program.py): what it last said, a
    # problem when the music is not following a current answer, and notes
    # where the music does what it was built to do there but not what the
    # same mode does here.
    out["notes"] = []
    try:
        program = house_program.status()
        out["house_program"] = program
        for problem in (program["address_problem"], program["problem"]):
            if problem:
                out["problems"].append(problem)
        out["notes"] = list(program["notes"])
    except Exception:                                    # noqa: BLE001
        logger.exception("house: house program status failed")
    # ── phase 2: the Home Assistant seam ──
    clock = clock_mode()
    out["clock_mode"] = ({"id": clock.id, "name": clock.name}
                         if clock is not None else None)
    media_on = media_active(st)
    mm = media_mode(st)
    out["media"] = {
        "source": st.media_source, "state": st.media_state,
        "since_ms": st.media_since_ms, "active": media_on,
        "mode": mm.name if mm is not None else None,
        "words": media_words(st.media_source, st.media_state) if media_on else [],
    }
    out["tv_music"] = st.tv_music
    out["tv_power"] = st.tv_power
    out["media_lighting"] = media_lighting_status(st)
    out["seam_active"] = layer_active()
    out["seam_reason"] = inactive_reason()
    # Surfaced so the Mode button can say "not applied while a house mode
    # is driving" instead of silently disagreeing with what the lights
    # are actually doing (spectra/services/dark_light.py's own exception).
    out["overrides_display_mode"] = house_overrides_display()
    # HOUSE SEASONS: which dated overlay is on, what the date clock says,
    # and which modes it is changing (spectra/services/seasons.py's status).
    try:
        from spectra.services import seasons
        out["season"] = seasons.status()
        if _rt.season_deferred:
            out["season"]["deferred"] = _rt.season_deferred
    except Exception:                                    # noqa: BLE001
        logger.exception("house: season status failed")
    try:
        from spectra.services import house_fixtures
        out["fixtures_seam"] = house_fixtures.status()
        out["tv_strip"] = house_fixtures.tv_strip_status()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: fixture status failed")
    try:
        from spectra.services import house_voice
        out["voice"] = house_voice.status()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: voice status failed")
    if mode is not None:
        playing = _rt.playing
        returns_in = None
        if (_rt.phase == PHASE_MUSIC and playing is False
                and _rt.quiet_since is not None):
            returns_in = max(0.0, mode.transitions.music_debounce_s
                             - (deps.clock() - _rt.quiet_since))
        # Device gate visibility ("say so in status" — never guess at a
        # device the bridge hasn't reported). device/device_allowed read
        # LIVE so a status poll always reflects this instant, not the
        # tick's own cached _rt.playing above.
        device_name = None
        allowlist: list = []
        try:
            from spectra.services.engine import bridge
            device_name = bridge.device_name()
        except Exception:                                    # noqa: BLE001
            logger.exception("house: music device read failed for status")
        try:
            from spectra.services.room_controls import load_room_controls
            allowlist = list(load_room_controls().music_device_allowlist)
        except Exception:                                    # noqa: BLE001
            logger.exception("house: music device allowlist read failed for status")
        # `policy`/`hue` are what the engine ACTS ON (media lighting off
        # reads as ignore/hold for every mode); `mode_policy`/`mode_hue` are
        # what the mode itself authored, so the two are never confused.
        out["music"] = {"playing": playing,
                        "policy": effective_music(mode, st),
                        "hue": effective_music_hue(mode, st),
                        "mode_policy": mode.music, "mode_hue": mode.music_hue,
                        "returns_in_s": round(returns_in, 1) if returns_in is not None else None,
                        "device": device_name,
                        "device_allowed": (_music_device_allowed(device_name)
                                          if device_name else None),
                        "device_allowlist": allowlist}
        nxt = None
        if (_rt.phase == PHASE_RESTING and mode.flow.scene_every_min > 0
                and _rt.last_scene_at is not None):
            nxt = max(0.0, mode.flow.scene_every_min * 60.0
                      - (deps.clock() - _rt.last_scene_at))
        out["next_scene_in_s"] = round(nxt, 1) if nxt is not None else None
        # THE COLOUR RE-ROLL, honest about why nothing is moving: the mode
        # may be drifting instead, the interval may be 0, or something else
        # may be holding the room (reroll_paused).
        colour: dict = {"change": mode.flow.colour_change,
                        "drift_deg_per_min": mode.flow.journey_deg_per_min,
                        "reroll_every_min": mode.flow.reroll_every_min,
                        "reroll_fade_s": mode.flow.reroll_fade_s,
                        "paused_because": _rt.reroll_paused,
                        "last_set": _rt.last_reroll_set,
                        "next_reroll_in_s": None}
        if (mode.flow.colour_change == REROLL and _rt.phase == PHASE_RESTING
                and mode.flow.reroll_every_min > 0 and _rt.reroll_paused is None
                and _rt.last_reroll_at is not None):
            colour["next_reroll_in_s"] = round(max(
                0.0, mode.flow.reroll_every_min * 60.0
                - (deps.clock() - _rt.last_reroll_at)), 1)
        out["colour"] = colour
    try:
        c = deps.conductor()
        if c.scene is not None:
            out["scene"] = {"id": c.scene.id, "name": c.scene.name}
    except Exception:                                    # noqa: BLE001
        pass
    labels = fixture_labels()
    try:
        from fx import device_rate
        from spectra.services import show_output
        base = show_output.base_snapshot()
        out["fixtures"] = {
            "levels": {show_output_label(d, labels): round(v * 100, 1)
                       for d, v in base["levels"].items()},
            "off": [show_output_label(d, labels) for d in base["states"]],
            "caps": {show_output_label(d, labels): v
                     for d, v in device_rate.caps().items()},
        }
        if _rt.caps_due_at is not None:
            # Honest about WHY nothing is capped yet: the entry's glide is
            # still running and the resting caps are waiting for it.
            out["fixtures"]["caps_in_s"] = round(
                max(0.0, _rt.caps_due_at - deps.clock()), 1)
            out["fixtures"]["caps_waiting"] = {
                show_output_label(d, labels): v
                for d, v in (_rt.caps_pending or {}).items()}
    except Exception:                                    # noqa: BLE001
        pass
    if _rt.motion_applied:
        out["motion"] = [{"virtual": v, "param": p, "value": round(val, 3)}
                         for (v, p), val in sorted(_rt.motion_applied.items())]
    if _rt.off_ready:
        now = deps.clock()
        out.setdefault("fixtures", {})["switching_off"] = {
            show_output_label(d, labels): (round(max(0.0, ready - now), 1))
            for d, ready in sorted(_rt.off_ready.items())}
    try:
        from spectra.services import house_energy
        out["energy"] = house_energy.status()
    except Exception:                                    # noqa: BLE001
        logger.exception("house: energy status failed")
    try:
        d = hue_directive()
        out["hue"] = ({"looks": [{"area": a, "look": k, "mirek": m, "color": col,
                                  "brightness": b} for (a, k, m, col, b) in d.looks]}
                      if d is not None else None)
    except Exception:                                    # noqa: BLE001
        out["hue"] = None
    return out


def fixture_labels() -> dict:
    """device id -> a label UNIQUE in the live room: the fixture's name, or
    "name (id)" when several fixtures share it (four of his WLEDs are all
    called "WLED" — keyed by bare name, three of them vanished from every
    status dict). {} with the stack down."""
    from collections import Counter
    try:
        from spectra.services import show_output
        host = show_output._host()
        if host is None:
            return {}
        names = {str(d): show_output.device_label(d) for d in list(host.devices)}
    except Exception:                                    # noqa: BLE001
        return {}
    counts = Counter(names.values())
    return {d: (n if counts[n] == 1 or n == d else f"{n} ({d})")
            for d, n in names.items()}


def show_output_label(device_id: str, labels: Optional[dict] = None) -> str:
    """A fixture's unique status label (fixture_labels), its id when it has
    none."""
    if labels is None:
        labels = fixture_labels()
    return labels.get(device_id, device_id)


def status() -> dict:
    return status_dict()


_STARTED_AT = time.monotonic()

HEARTBEAT_DRIVING = "driving"


def heartbeat() -> dict:
    """The cheap read Home Assistant's fallback polls (GET
    /api/house/heartbeat). `state` is ONE word:

      driving    a mode drives the room — HA leaves every Spectra fixture alone
      standby    a preview / camera run / night run holds the room for now
      idle       SPECTRA holds the room but no mode drives it (none is
                 set, or house lighting is switched off — `house_enabled`)
      on_paper   SPECTRA holds the room with its engine not live (a quiet take)
      down       the record says SPECTRA owns but its light stack is not up
      released   nobody drives the room (his panic release, or not taken)
      not_owner  the new engine holds the lights, or a handover is in flight

    `lighting_ok` is True exactly when the house is lit by Spectra (driving
    or standby). Never raises — an unreadable fact reads as down."""
    out: dict = {"at_ms": now_ms(), "uptime_s": round(time.monotonic() - _STARTED_AT, 1)}
    try:
        import os

        from fx import device_output, light_ownership
        from spectra.services.live_host import live
        out["pid"] = os.getpid()
        owner = light_ownership.load().owner
        out["owner"] = owner
        if owner == light_ownership.RELEASED:
            state = "released"
        elif owner != light_ownership.SPECTRA:
            state = "not_owner"
        elif live.host is None:
            state = "down"
        else:
            from spectra.services import engine
            if getattr(engine.executor, "mode", "recording") == "recording":
                state = "on_paper"
            else:
                mode = current_mode()
                kind, _reason = gate()
                if mode is None or kind in ("off", "refused"):
                    state = "idle"
                elif kind == "standby":
                    state = "standby"
                else:
                    state = HEARTBEAT_DRIVING
        out["state"] = state
        out["lighting_ok"] = state in (HEARTBEAT_DRIVING, "standby")
        out["house_enabled"] = house_enabled()
        mode = current_mode()
        st = house_store.state()
        out["mode"] = mode.name if mode is not None else None
        clock = clock_mode()
        out["clock_mode"] = clock.name if clock is not None else None
        out["ha_value"] = st.ha_value
        out["phase"] = _rt.phase
        out["media"] = ({"source": st.media_source, "state": st.media_state}
                        if media_active(st) else None)
        out["tv_music"] = st.tv_music
        out["tv_power"] = st.tv_power
        out["media_lighting"] = media_lighting(st)
        out["withheld"] = device_output.withheld()
        out["mains_off"] = sorted(st.mains_off)
        try:
            from spectra.services import house_fixtures, house_voice
            tv_status = house_fixtures.tv_strip_status()
            voice_status = house_voice.status()
            out["tv_strip"] = tv_status["owner"]
            out["tv_strip_borrowed_by_voice"] = tv_status["borrowed_by_voice"]
            out["voice"] = voice_status["state"]
            out["voice_borrow"] = voice_status["borrow"]
        except Exception:                                # noqa: BLE001
            pass
    except Exception as exc:                             # noqa: BLE001
        out["state"] = "down"
        out["lighting_ok"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out
