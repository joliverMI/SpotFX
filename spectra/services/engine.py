"""The S2 evolution-engine runtime — the singletons, their wiring, and the
DARK discipline in one place.

What runs in production (shared process, started from the host lifespan):
  bridge     — read-only spot-effects feed (WS client + settings poll).
  conductor  — one drift leg every LEG_S seconds against the
               RecordingExecutor: legs, surges, and colour-journey walks
               are COMPUTED, RECORDED, and shown on the status surface, and
               the room's wheel state (SPECTRA's own storage) advances —
               but NO light write of any kind leaves this process. Live
               execution arrives at S3 by swapping the executor for the
               PortExecutor when SPECTRA owns the room; nothing else
               changes (proven today by the headless tests, which run the
               same engine against the facade on the dummy device).
  responses  — surges fed by the bridge's classified trigger fires.
  trigger_engine — THE MID-SONG CLOCK (spectra.services.trigger_engine):
               polls the bridge's streamed track position every TICK_S and
               fires the owner's SPECTRA-native per-song triggers at their
               moments. Legacy scene-change/flare events keep arriving via
               the bridge unchanged — two worlds coexist during migration.

Scene fires re-baseline the engine: scene_compiler.fire_scene (non-dry)
hands the ORIGINAL scene (bindings intact — re-rolls need them) plus the
resolved writes to on_scene_fired(). The sequencer's own picks and
SPECTRA-native fire_scene triggers both arrive through the same choke point
(scene_sequencer.fire_scene_by_id); response events (bridge-classified or
trigger-fired) both arrive through fire_response_event above.

Pulse releases: the spike must land a render frame before the release glide
starts (scene_response docstring); production schedules one release task per
responses.take_release_schedule() group — the entries ONE fire armed at ONE
chosen hold (hold_ms, default PULSE_HOLD_S), sleeping until the group's
ABSOLUTE due time (stamped when the spike write went out, NOT when on_event
returned — the old "sleep hold_s after the whole fire finished" shape is
what held his 500ms reverse for ~1.0s live; scene_response.py's module
docstring, "RELEASE OWNERSHIP", has the trace). The colour ROTATE-AND-BACK
flare (2026-08-20) schedules its own, separately-timed release the same way,
off responses.pending_color_rotate_holds() — see scene_response._color_rotate's
own docstring for why it can't share the param/gain queue above. The
parameter watchdog (spectra/services/param_watchdog.py, its own supervised
task in spectra/app.py — PR #186) backstops a release that never lands.

PER-FLARE TRIGGER MOMENT (2026-09-16): a THIRD schedule shares this same
shape — responses.take_kind_batch_schedule() hands back the kinds a fire
staggered to a later moment than the band's own anchor (scene_response.py's
module docstring, "PER-FLARE TRIGGER MOMENT") — only ever a via_trigger
fire_response_event, the one fire tick() already relocated by that anchor;
the bridge's flare and on_update fire their band atomically and queue no
batch. One task per batch, sleeping
until its own absolute due_at, then responses.run_kind_batch(batch). All
three schedules are spawned by ONE tail (_schedule_fire_tail), called after
on_event/on_update AND after every batch runs, so whatever a batch arms is
scheduled exactly like a fire's own. A woken batch re-checks the SAME gate
the fire that queued it passed (_response_gate/_update_gate) before it
writes; a refusal is recorded on responses.kind_batch_log and in
fire_history's "deferred" bucket, never silent.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Optional

from fx import light_ownership
from spectra.engine_port import engine_facts, light_engine
from spectra.engine_port import owner as port_owner
from spectra.engine_port import messages as port_messages
from spectra.models.scene import SceneV2
from spectra.services import av_sync_lead
# Safe at module scope: known_buffer constructs nothing at import time
# and reaches room_controls/the bridge only lazily, inside functions
# (AGENTS.md's light-mode cold-start rule). tests/
# test_light_mode_cold_start.py proves the cold start in a fresh
# interpreter, which is the only check that can speak to this.
from spectra.services import known_buffer
from spectra.services import pulse_feed
# Same cold-start reasoning as known_buffer above: speaker_clock builds
# nothing at import time and reaches room_controls / the bridge only
# lazily, inside functions.
from spectra.services import speaker_clock
from spectra.services.bridge import SpotEffectsBridge
from spectra.services.drift_conductor import DriftConductor
from spectra.services.fx_executor import RecordingExecutor
from spectra.services.scene_response import ResponseEngine
from spectra.services.trigger_engine import trigger_engine
from spectra.services.ws import ws_manager

logger = logging.getLogger(__name__)

executor = RecordingExecutor()

conductor = DriftConductor(
    executor=executor,
    intensity=lambda: bridge.intensity(),
    deferral=lambda: bridge.conductor_deferral(),
    broadcast=ws_manager.broadcast,
    genre_bucket=lambda: bridge.genre_bucket(),
    next_cue=lambda: trigger_engine.next_colour_cue(),
    house_journey=lambda: _house_journey(),
)


def _show_flare_blocked():
    """The Light Show's flares-off switches (spectra/services/show_mods.py).
    Lazy: built at import time, read per flare fire."""
    from spectra.services import show_mods
    return show_mods.blocked_virtuals()


def _house_journey():
    """HOUSE LIGHTING's colour pool and pace while a mode rests (spectra/
    services/house.py journey_override). Lazy: house imports this module."""
    from spectra.services import house
    return house.journey_override()

responses = ResponseEngine(
    conductor=conductor,
    executor=executor,
    genre_bucket=lambda: bridge.genre_bucket(),
    broadcast=ws_manager.broadcast,
    # THE LULL HAND-OFF HOOK's LullContext: which song, where in it. A
    # resolver (scene_response.install_lull_handoff_resolver — the
    # drop-scene-variety work's plug-in point, installed HERE once it
    # exists) reads it to find the drop sequence a lull belongs to.
    song_position=lambda: (bridge.track_uri(),
                           bridge.effective_position_ms()),
    flare_blocked=_show_flare_blocked,
    # THE PULSE-FLASH AND SHOCKWAVE FLOORS read Energy (spectra/services/
    # energy.py): the flash the present, the Shockwave — decided at a drop —
    # with the look-ahead, like every drop.
    room_energy=lambda: bridge.intensity(),
    drop_energy=lambda: bridge.intensity(look_ahead=True),
)

# THE DROP-LED SCENE SWITCH (spectra/services/drop_switch.py) supplies the
# lull hand-off hook's resolver — installed once, process-wide, so the
# sequence preview's scratch responders ask the same one.
from spectra.services import drop_switch as _drop_switch  # noqa: E402
from spectra.services import scene_response as _scene_response  # noqa: E402
_scene_response.install_lull_handoff_resolver(_drop_switch.lull_handoff_resolver)

# Two-dimensional drift gradient retarget hook (owner ask 2026-08-20) — wired
# explicitly here rather than left to a lazy default inside trigger_engine.py
# (see TriggerEngine.__init__'s own comment for why): this module already
# owns constructing conductor/responses as production singletons, so it also
# owns wiring the one other thing trigger_engine.py's real fires need to
# reach on this process's conductor.
trigger_engine._intensity_event = conductor.on_intensity_event
# The trigger-timed colour journey's "a cue just fired, pick the next
# horizon" hook — wired here for the same reason as the line above.
trigger_engine._colour_cue = conductor.on_colour_cue
# THE LIGHT SHOW's High/Low Triggers (spectra/services/show_arms.py): what
# the trigger clock watches each tick, and what runs when it crosses one.


def _show_cue_plan(uri):
    from spectra.services import show_arms
    return show_arms.cue_plan(uri)


async def _show_cue(level, cue_ms, ahead_ms):
    """Gated on house.confirmed_wrong_device() (the Admiral, 2026-10-09):
    cue crossings are otherwise independent of scene_change_mode/
    mode.music by design (AGENTS.md's drop-detection section), but a Light
    Show set arming on a High/Low Trigger is still music-driven automation
    — it must not fire from playback on a device he never authorised. The
    crossing's own _fired bookkeeping (trigger_engine._tick_show_cues)
    still consumes the mark either way, so a gated cue is skipped once,
    never retried or stuck."""
    from spectra.services import absorb_hold, house, show_arms
    if house.confirmed_wrong_device():
        return []
    if absorb_hold.active():
        # An Absorb window's songs are nobody's music: no arm fires on them.
        return []
    return await show_arms.on_cue(level, cue_ms, ahead_ms)


trigger_engine._show_cue_plan = _show_cue_plan
trigger_engine._show_cue = _show_cue


def _push_drop_played(record: dict) -> None:
    """A drop just fired (trigger_engine's DROP TESTING): tell every open
    page, fire-and-forget — the Home Drops panel moves that drop to the top
    while Testing is on. Never awaited on the fire path; the engine status
    poll's `triggers.last_drop` is the backstop."""
    try:
        asyncio.ensure_future(ws_manager.broadcast({"type": "drop_played", **record}))
    except Exception:                                    # noqa: BLE001
        logger.exception("drop played: could not schedule the push")


trigger_engine._drop_played = _push_drop_played


async def fire_analysed_color_event(selection_intensity: float,
                                    render_intensity: float,
                                    scene_id: Optional[str]) -> dict:
    """The ANALYSED COLOUR choke point (owner ask 2026-09-25):
    trigger_engine._fire_analysed_color calls this on every generated cue of
    a song with no authored trigger, after the cue's scene fire (or its
    deferral). The ramp is the requested scene's crossfade at render
    intensity — scene_transition_lead.crossfade_ms_for, the SAME length
    tick() aimed the cue's lead at — so the colour change's middle lands on
    the mark. Precedence and holds: responses.analysed_color_jump."""
    from spectra.services import (absorb_hold, fire_history, house, room_controls,
                                  scene_store, scene_transition_lead)
    if absorb_hold.active():
        absorb_hold.record_deferral("analysed_colour", {"scene_id": scene_id})
        return {"skipped": absorb_hold.REASON}
    house_reason = house.scene_deferral()
    if house_reason is not None:
        # A house mode that keeps its look owns the colours (house.py) —
        # put off, never silently: the show log names it, as it does a
        # scene change the house mode puts off (scene_sequencer).
        fire_history.record_fire("deferred", "analysed_colour", {
            "scene_id": scene_id, "reason": "house_mode",
            "detail": house_reason})
        return {"skipped": "house_mode", "reason": house_reason}
    scene = (scene_store.get_by_id(scene_id) if scene_id is not None
             else None) or conductor.scene
    ramp_ms = scene_transition_lead.crossfade_ms_for(
        scene, room_controls.load_room_controls(), render_intensity)
    record = await responses.analysed_color_jump(selection_intensity,
                                                 int(ramp_ms))
    jump = record.get("color_jump") or {}
    if jump.get("result") == "jumped":
        fire_history.record_fire("color_sets", jump["picked_id"], {
            "set_name": jump.get("set_name"), "via": "analysed_cue",
            "ramp_ms": ramp_ms})
    return record


trigger_engine._analysed_color = fire_analysed_color_event


async def fire_drop_colour_event(selection_intensity: float,
                                 pool_scene_id: Optional[str],
                                 ramp_ms: int = 0,
                                 moment: str = "drop",
                                 analysed: bool = True) -> dict:
    """THE DROP COLOUR CHANGE's choke point (predrop plan step 2 — spectra/
    services/drop_colour.py is the pick): trigger_engine calls this for
    every drop that fires — a drop sequence's (analysed=True, the tier its
    members fire on) or one of his own drop triggers (analysed=False) —
    before the drop-led cut and the drop's own response, or on the drop's
    pre-drop when one plays. The drop's OWN response gate first
    (_response_gate: a preview, Absorb, a house mode that ignores music,
    the scene-change tier — a drop that would not fire changes no colour),
    then a house mode that owns the room's colours (house.scene_deferral,
    the analysed colour moment's own hold), then responses.
    drop_color_change's precedence. A landed change counts in fire_history's
    colour sets. Returns the record the drop's show-log entry carries."""
    from spectra.services import absorb_hold, fire_history, house, scene_store
    gate = _response_gate(True, analysed)
    if gate is not None:
        if gate == absorb_hold.REASON:
            absorb_hold.record_deferral("drop_colour", {"moment": moment})
        return {"result": "held", "held_for": gate, "moment": moment}
    house_reason = house.scene_deferral()
    if house_reason is not None:
        fire_history.record_fire("deferred", "drop_colour", {
            "moment": moment, "reason": "house_mode", "detail": house_reason})
        return {"result": "held", "held_for": "house_mode",
                "reason": house_reason, "moment": moment}
    pool_scene = (scene_store.get_by_id(pool_scene_id)
                  if pool_scene_id is not None else None)
    record = await responses.drop_color_change(
        selection_intensity, pool_scene=pool_scene, ramp_ms=int(ramp_ms),
        moment=moment)
    jump = record.get("color_jump") or {}
    if jump.get("result") == "jumped":
        status = trigger_engine.status()
        fire_history.record_fire("color_sets", jump["picked_id"], {
            "set_name": jump.get("set_name"), "via": "drop_colour",
            "moment": moment, "ramp_ms": int(ramp_ms),
            "from_set_id": record.get("from_set_id"),
            "distance_deg": record.get("distance_deg"),
            "rung": jump.get("rung")},
            uri=status.get("track_uri"), position_ms=status.get("position_ms"))
    return record


trigger_engine._drop_colour = fire_drop_colour_event


async def fire_lyric_colour_event(action: Any, ramp_ms: int) -> dict:
    """WORD COLOURS (spectra/services/lyric_events.py): a word firing on its
    own, reached only from trigger_engine._tick_lyric_words, only on a show
    switched on. The gates any colour change takes: the response gate at the
    analysed tier (a preview, Absorb, a house mode that ignores music, a
    closed tier), a house mode that owns the room's colours, then
    responses.lyric_color_change's own precedence. A landed word counts in
    fire_history's colour sets, and sets or lifts the held colour: every word
    that lands ends the last one's hold, and a low-energy word starts its
    own. A momentary word schedules its own fade back."""
    from spectra.services import absorb_hold, fire_history, house, lyric_events
    hit = action.hit
    gate = _response_gate(True, True)
    if gate is not None:
        if gate == absorb_hold.REASON:
            absorb_hold.record_deferral("lyric_word", {"phrase": hit.phrase})
        return {"result": "held", "held_for": gate}
    house_reason = house.scene_deferral()
    if house_reason is not None:
        fire_history.record_fire("deferred", "lyric_word", {
            "phrase": hit.phrase, "reason": "house_mode", "detail": house_reason})
        return {"result": "held", "held_for": "house_mode", "reason": house_reason}
    energy = float(action.energy)
    record = await responses.lyric_color_change(
        hit.set_ids, intensity=energy, ramp_ms=int(ramp_ms), momentary=action.momentary,
        dwell_ms=lyric_events.moment_dwell_ms(hit),
        fade_ms=lyric_events.moment_fade_ms(action.transition_ms))
    jump = record.get("color_jump") or {}
    if jump.get("result") == "jumped":
        if action.momentary:
            conductor.release_lyric_hold()
            _schedule_lyric_release(record.pop("moment"))
        else:
            conductor.hold_for_lyric()
        status = trigger_engine.status()
        fire_history.record_fire("color_sets", jump["picked_id"], {
            "set_name": jump.get("set_name"), "via": "lyric_word",
            "phrase": hit.phrase, "momentary": action.momentary, "ramp_ms": int(ramp_ms)},
            uri=status.get("track_uri"), position_ms=status.get("position_ms"))
    return record


def lyric_shape_timing(energy: float, phrase_ms: float) -> tuple:
    """THE PLANNER'S SHAPE TIMING, with the room attached (W0.3 review,
    2026-11-16). `room_controls.word_shape_timing` is the one rule; what
    this adds is the SHOWING SCENE'S OWN live effect types, so the form the
    planner computes — which is also the LEAD, and therefore in practice
    the form the effect is told (the time left to the word) — is floored at
    what is actually on the panel rather than at the whole library's
    maximum. Without this, one effect declaring a 2.0 s minimum would
    stretch EVERY scene's shape to 2.0 s (fx.device_model.
    word_shape_form_min_s' own docstring).

    Wired onto trigger_engine._lyric_shape_timing below, the same way
    _lyric_colour is: a TriggerEngine with no room keeps its own fallback
    (the global maximum, since the room is then unknown). Never raises —
    TriggerEngine._room_shape_timing's own failure path is the model."""
    from spectra.services.room_controls import (load_room_controls,
                                                word_shape_timing)
    live = [st.effect_type for st in conductor.virtuals.values()]
    return word_shape_timing(energy, phrase_ms, load_room_controls(), live)


def lyric_can_draw(energy: float) -> bool:
    """Could the SHOWING scene draw a shape at this Energy? The planner's
    own question (W0.3 round-2 review, 2026-11-16), answered by
    scene_response.words_band_draws over conductor.scene.

    Why it is asked at PLAN time: a word reaching both a shape and a colour
    set has to pick one, and the pick decides its timing — a shape fires its
    form (0.5-0.9 s) early, a colour its own transition (0.15-3 s). Asked at
    the fire instead, the lead has already passed and a quiet colour that
    should glide in over 2-3 s would get whatever the shape's lead left it.
    So the planner plans the word it will really be.

    Never raises: unreadable state answers True, which plans the SHAPE —
    the same direction every other "unknowable" in this feature errs
    (fire_lyric_shape_event's own fallback then catches it)."""
    from spectra.services import scene_response
    try:
        return scene_response.words_band_draws(conductor.scene, float(energy))
    except Exception:                                    # noqa: BLE001
        logger.exception("word shapes: the showing scene's Words band could "
                         "not be read — planned as a shape")
        return True


async def fire_lyric_shape_event(action: Any, ramp_ms: int) -> dict:
    """WORD SHAPES (Word Shapes plan W0.3, 2026-11-15): a sung word drawing
    its shape, reached only from trigger_engine._tick_lyric_words, only on a
    show switched on. The gates, in this order:

      1. the response gate at the ANALYSED tier — a preview, Absorb, a
         house mode that ignores music, a closed tier — exactly the gate
         the word-colour path takes, because a shape is the same size of
         intervention in the room;
      2. a house mode that owns the room;
      3. P3 A (the Admiral's own default on the plan): A CHARGE, LULL OR
         DROP HAPPENING ON THE SHOWING SCENE SKIPS THE SHAPE, logged with
         `held_for: "phase"`. A shape forming into a build or out of a drop
         is the one case the plan's "it should hold momentarily" cannot
         survive — the phase owns the panel for its whole length and would
         either swallow the shape or be interrupted by it.

    Then the showing scene's Words section (responses.on_word_shape). THE
    FORM IS MADE EXACT HERE: the planner's form was the LEAD (how early to
    fire), and what the effect is actually told is the time LEFT to the word
    at the tick that fired — floored at the showing effects' own minimum
    (fx.device_model.word_shape_form_min_s), so an effect is never asked to
    assemble faster than it can. The hold and release are the planner's,
    unchanged: only the form has to land on a moment."""
    from dataclasses import replace

    from fx import device_model
    from spectra.services import absorb_hold, house
    hit = action.hit
    gate = _response_gate(True, True)
    if gate is not None:
        if gate == absorb_hold.REASON:
            absorb_hold.record_deferral("lyric_shape", {"phrase": hit.phrase})
        return {"result": "held", "held_for": gate}
    house_reason = house.scene_deferral()
    if house_reason is not None:
        return {"result": "held", "held_for": "house_mode", "reason": house_reason}
    phase = responses.phase_armed()
    if phase is not None:
        return {"result": "held", "held_for": "phase", "reason": phase}
    live = [st.effect_type for st in conductor.virtuals.values()]
    form_s = max(int(ramp_ms) / 1000.0, device_model.word_shape_form_min_s(live))
    told = replace(action, form_s=round(form_s, 4),
                   transition_ms=int(round(form_s * 1000.0)))
    return await responses.on_word_shape(told)


def _schedule_lyric_release(moment) -> None:
    """A momentary word's fade back, once its time is up. Best-effort: a
    failure leaves the word's colour on until the room's next change."""
    async def release() -> None:
        await asyncio.sleep(moment.release_after_s)
        try:
            await responses.release_lyric_moment(moment)
        except Exception:
            logger.exception("word colours: the momentary release failed")
    asyncio.ensure_future(release())


def pick_lyric_colour(set_ids, scene_id: Optional[str], intensity: float) -> dict:
    """A word imprinting on a scene change: the chooser, against that scene's
    own allowed list. Named `scene_disallows` when it allows none of them."""
    from spectra.services import scene_store
    scene = scene_store.get_by_id(scene_id) if scene_id is not None else conductor.scene
    return responses.lyric_pick(set_ids, scene, intensity)


def _push_word_colour(record: dict) -> None:
    """A word just fired on its own or imprinted on an event (trigger_engine
    ._push_lyric, lyric_events.fired_payload): tell every open page, fire-and-
    forget, so the song strip's marker flash and the next-event box can take
    the word's colour the moment it lands (the live pulse, 2026-11-12). The
    `drop_played` shape: never awaited on the fire path, and the show log's
    lyric:fire / lyric:imprint entries stay the record."""
    try:
        asyncio.ensure_future(ws_manager.broadcast({"type": "word_colour", **record}))
    except Exception:                                    # noqa: BLE001
        logger.exception("word colour: could not schedule the push")


trigger_engine._lyric_colour = fire_lyric_colour_event
trigger_engine._lyric_shape = fire_lyric_shape_event
trigger_engine._lyric_shape_timing = lyric_shape_timing
trigger_engine._lyric_can_draw = lyric_can_draw
trigger_engine._lyric_pick = pick_lyric_colour
trigger_engine._lyric_fired = _push_word_colour
trigger_engine._lyric_note_set = responses.note_lyric_set
trigger_engine._lyric_release_hold = conductor.release_lyric_hold


async def fire_response_event(event_class: str, intensity: float,
                              gap_ms: int | None = None,
                              via_trigger: bool = False,
                              analysed: bool = False,
                              pre_drop: Any = None) -> Optional[dict]:
    """The ONE response-fire choke point: the bridge's classified legacy
    trigger_fired events and SPECTRA-native fire_response triggers
    (spectra.services.trigger_engine) both call this — and, since
    "triggers_only" (2026-08-20, data/spectra-my-triggers-only-mode), the
    two callers need DIFFERENT gates, which is what via_trigger is for.
    Flares are the owner's authored material (scene response bands,
    hand-tuned per scene). Also gated by a live colour Preview
    (spectra/services/preview_pause.py) — checked first, ahead of the
    settings-tier gate, for both paths.

    via_trigger=False (the default — the bridge's own call site, UNCHANGED
    by this field): requires literally scene_change_mode=="full", same as
    before "triggers_only" existed. The bridge classifies EVERY
    trigger_fired broadcast on the shared /ws, which still includes root
    spot-effects' own legacy trigger engine firing regardless of light
    ownership (a separate, larger, un-fixed defect — see
    data/charge-lull-drop-timing-blends-and-a-sus-7fm2/report.md §1) —
    this path is never "his triggers," so "triggers_only" never opens it.

    via_trigger=True (trigger_engine's own call site, spectra.services.
    trigger_engine._default_fire_response): the caller already gated this
    crossing (it can only be source=="authored", and only ever reaches
    here on a song trigger_engine._effective_mode_for_song has already
    confirmed carries an authored trigger of its own) — allowed at "full"
    OR "triggers_only". This is what makes his own charge/lull/drop marks
    fire under "triggers_only" while the bridge-relayed duplicate that
    used to double them stays silent — the mechanism the linked report
    proved causes that doubling.

    gap_ms is the OVERRIDE BLEND charge/lull stretch input
    (scene_response._phase_ramp_ms): TriggerEngine._fire computes it from
    the real per-song trigger schedule — to the charge's or lull's own
    phase partner when it has one (spectra/services/phase_partner.py),
    honoring the SAME per-song effective mode _effective_mode_for_song
    resolves — see TriggerEngine._phase_partner_gap_ms) and passes it
    through; the
    bridge's own classified-event call (no SPECTRA trigger context) and a
    manual /api/engine/event test-fire both omit it, its documented
    default — an honest "unknown," not a zero.

    via_trigger is also what tells scene_response whether this fire was
    already relocated by its band's anchor: only trigger_engine.tick()
    moves a fire_response trigger's target by band_trigger_offset_ms, so
    only that caller's band staggers its kinds to their own moments; the
    bridge's band fires atomically (scene_response's "ONLY A FIRE ALREADY
    RELOCATED BY THE ANCHOR STAGGERS").

    analysed=True is the ANALYSED FLARE caller (2026-09-26,
    spectra/services/analysed_flares.py — a transition that did not make
    the density cut, fired as a flare): its tier is the analysed one, so
    "analysed" is admitted beside "full"/"triggers_only". trigger_engine
    has already applied the per-song rule before calling.

    pre_drop (a lull only) is the sequence's pre-drop that may play
    (spectra/services/pre_drop_play.PreDropCandidate) — decided against the
    scene showing in scene_response._drive_phase. RETURNS the response
    engine's record (its `phase.pre_drop` is that verdict, which the
    trigger clock reads to fade the drop's colour change across a pre-drop
    that plays), or None when the gate held the fire."""
    from spectra.services import absorb_hold, fire_history
    gate = _response_gate(via_trigger, analysed)
    if gate is not None:
        if gate == absorb_hold.REASON:
            absorb_hold.record_deferral(f"response:{event_class}", {
                "event_class": event_class, "intensity": intensity})
        return None
    # pre_drop rides only when there is one, so every caller and test
    # double of on_event without a pre-drop keeps the old call shape.
    extra = {} if pre_drop is None else {"pre_drop": pre_drop}
    record = await responses.on_event(event_class, intensity, gap_ms,
                                      anchor_relocated=via_trigger, **extra)
    # The 2D drift gradient's DROP kick (owner ask 2026-08-24, order item 2):
    # a drop jumps X a full extra leg-step, pushes the Y TARGET up by the
    # drop's own energy, and lands the resulting colour immediately — see
    # DriftConductor.on_drop_event. Wired HERE, inside the already
    # preview-/mode-gated choke point, so it rides exactly the path a real
    # drop drives; a strict no-op while no gradient is active. Direct call
    # (not an injectable like trigger_engine._intensity_event) because this
    # module already owns the conductor singleton — trigger_engine.py needed
    # the hook only because nothing there may reach this process's conductor.
    if event_class == "drop":
        try:
            await conductor.on_drop_event(intensity)
        except Exception:
            logger.exception("gradient drift: on_drop_event failed")
    fire_history.record_fire("responses", event_class,
                             {"event_class": event_class, "intensity": intensity})
    _schedule_fire_tail(lambda: _response_gate(via_trigger, analysed))
    return record


async def rearm_phase_event(event_class: str, progress: float,
                            remaining_ms: int) -> Optional[dict]:
    """THE DROP-LED SWITCH's mid-charge re-arm (drop_switch.py): after a cut
    riding a flare inside the charge, carry the build on on the new scene.
    Gated exactly like a drop-sequence member (the analysed tier, relocated
    by the trigger clock); a gated re-arm writes nothing and says why."""
    reason = _response_gate(True, True)
    if reason is not None:
        return {"skipped": reason}
    return await responses.rearm_phase(event_class, progress, remaining_ms)


def _response_gate(via_trigger: bool, analysed: bool = False) -> Optional[str]:
    """fire_response_event's gate, as a reason: "preview" (a live Preview
    holds the room), "scene_change_mode" (this caller's tier is closed —
    see fire_response_event's docstring for the via_trigger split), or
    None to fire. Also what a staggered batch from such a fire re-checks
    when it wakes."""
    from spectra.services import absorb_hold, house, preview_pause
    from spectra.services.room_controls import load_room_controls
    if preview_pause.active():
        return "preview"
    if absorb_hold.active():
        return absorb_hold.REASON
    if house.response_deferral() is not None:
        return "house_mode"
    mode = load_room_controls().scene_change_mode
    if analysed:
        allowed = mode in ("full", "triggers_only", "analysed")
    else:
        allowed = mode in ("full", "triggers_only") if via_trigger else mode == "full"
    return None if allowed else "scene_change_mode"


def _update_gate() -> Optional[str]:
    """fire_scene_update_event's gate, same shape as _response_gate.

    "analysed" ("Transitions + analysed") is allowed here too (Admiral
    order, 2026-09-26, data/scene-flare-flow-explainer/report.md candidate
    2): before this, a scene-change attempt (a stored fire_scene trigger,
    the automatic transition fire, or a live sequencer roll — every one of
    them funnels through scene_sequencer.fire_scene_by_id, the single
    caller of fire_scene_update_event's dwell branch) that landed inside
    the current scene's minimum dwell drew NOTHING under "analysed",
    while the SAME deferral under "triggers_only" already drew the
    current scene's flare band at double intensity. That asymmetry was a
    bug, not a design choice: "triggers_only" and "analysed" are MEANT to
    behave the same on a song with no authored triggers of its own (see
    trigger_engine._effective_mode_for_song's own docstring — a
    "triggers_only" song with none falls back to exactly "analysed"), and
    "triggers_only" was already unconditionally allowed here regardless of
    that per-song fallback — so widening this tuple is the only change
    needed; there is no separate per-song check to add on top of it,
    since nothing here differentiates "analysed" reached directly from
    "analysed" reached via the "triggers_only" fallback. "transitions"
    stays excluded — no generated trigger (or its own on_update deferral)
    ever reaches this gate under "transitions" at all, since
    trigger_engine._trigger_allowed never lets a non-authored trigger fire
    there, and this function's own docstring/behaviour for that mode is
    otherwise unchanged."""
    from spectra.services import absorb_hold, house, preview_pause
    from spectra.services.room_controls import load_room_controls
    if preview_pause.active():
        return "preview"
    if absorb_hold.active():
        return absorb_hold.REASON
    if house.response_deferral() is not None:
        return "house_mode"
    if load_room_controls().scene_change_mode not in ("full", "triggers_only", "analysed"):
        return "scene_change_mode"
    return None


def _schedule_fire_tail(gate: Callable[[], Optional[str]]) -> None:
    """Spawn everything a fire (or a staggered batch) just armed."""
    # One release task per ReleaseGroup this fire armed — owned by THIS
    # fire (fire_seq), sleeping until the group's ABSOLUTE due time, which
    # was stamped when the spike writes went out, not now: on_event's own
    # serial write burst (measured ~400ms on his live room) used to push
    # a 500ms hold out to ~1.0s (scene_response.py's module docstring,
    # "RELEASE OWNERSHIP").
    for group in responses.take_release_schedule():
        asyncio.create_task(_release_group(group))
    # The colour ROTATE-AND-BACK flare's own release queue (owner ask,
    # 2026-08-20) — its fade-back duration is intensity-scaled per fire, so
    # it can't share pending_hold_groups/_release_after_hold's fixed
    # PULSE_RELEASE_S (see scene_response._color_rotate's own docstring).
    # Same shape, separate queue, separate scheduling loop.
    for dwell_s in responses.pending_color_rotate_holds():
        asyncio.create_task(_release_color_rotate_after_dwell(dwell_s))
    # PER-FLARE TRIGGER MOMENT (2026-09-16): one task per kind batch this
    # fire staggered to a later moment than the band's own anchor — the
    # SAME shape as the release scheduling immediately above (sleep until
    # the batch's own absolute due time, then run it).
    for batch in responses.take_kind_batch_schedule():
        asyncio.create_task(_run_kind_batch(batch, gate))


async def _release_group(group) -> None:
    await asyncio.sleep(responses.seconds_until(group.due_at))
    await responses.flush_releases(group.hold_s, fire_seq=group.fire_seq,
                                   due_by=group.due_at)


async def _release_color_rotate_after_dwell(dwell_s: float) -> None:
    await asyncio.sleep(dwell_s)
    await responses.flush_color_rotates(dwell_s)


async def _run_kind_batch(batch, gate: Callable[[], Optional[str]]) -> None:
    """A staggered batch's own task: wake at its due time, re-check the
    gate the queuing fire passed, then run it and schedule what it armed.
    A gate refusal is recorded (kind_batch_log + fire_history "deferred")
    and writes nothing; a failure anywhere here is logged and recorded,
    never lost inside a detached task."""
    await asyncio.sleep(responses.seconds_until(batch.due_at))
    names = [k.name for k, _s in batch.kinds]
    try:
        refusal = gate()
        if refusal is not None:
            from spectra.services import fire_history
            responses.note_kind_batch(batch, f"skipped_{refusal}")
            fire_history.record_fire("deferred", "kind_batch", {
                "reason": refusal, "kind_names": names,
                "delay_ms": batch.delay_ms})
            return
    except Exception as exc:
        logger.exception("kind batch %s: gate check failed — not fired", names)
        responses.note_kind_batch(batch, "error",
                                  error=f"{type(exc).__name__}: {exc}")
        return
    entry = await responses.run_kind_batch(batch)
    if not entry["outcome"].startswith("skipped_"):
        _schedule_fire_tail(gate)


async def fire_scene_update_event(intensity: float) -> Optional[dict]:
    """The UPDATE choke point (data/spectra-trigger-migration-scoping
    RULING.md): a SPECTRA-native fire_scene_update trigger
    (spectra.services.trigger_engine) calls this — there is no legacy
    bridge-classified equivalent (update_scene/reset_scene never went
    through the bridge's flare/charge/lull/drop classification either),
    so unlike fire_response_event above there's only ever the one
    (trigger-driven, necessarily authored) caller from THAT path — no
    via_trigger split needed for it. Gated at "full" OR "triggers_only",
    same reasoning as fire_response_event's via_trigger=True path: a
    fire_scene_update trigger action only ever reaches here on a song
    trigger_engine._effective_mode_for_song has already confirmed carries
    an authored trigger of its own.

    responses.on_update() is now (2026-08-20, his ask: "make update scene
    act like a double intensity flare until we build it out specifically")
    a placeholder that fires the active scene's own ordinary "flare" band
    at 2x intensity — the SAME kind execution a genuine flare runs, so
    unlike the original permanent-only design it CAN land a momentary
    kind, a dice re-roll, or a colour rotate, each of which pends its own
    release. This mirrors fire_response_event's own scheduling immediately
    below, rather than skipping it — a real hold/release here now behaves
    exactly like a real flare's.

    A SECOND caller as of the dwell rebuild (2026-08-20,
    spectra.services.scene_sequencer.fire_scene_by_id's dwell gate,
    spectra/services/dwell.py): a scene-change request deferred by an
    active minimum dwell fires the current scene's own update effect
    INSTEAD of switching — this is the confirmed "Update effect" his dwell
    card meant. This caller is NOT limited to "full" OR "triggers_only" by
    anything of its own — the dwell gate itself already applies
    uniformly regardless of scene_change_mode (his own decision C) — it
    just happens to reach the SAME tier check below as the trigger-driven
    caller; on "transitions" (the one remaining tier _update_gate excludes)
    the update simply doesn't run and the deferral still degrades to
    fire_scene_by_id's own recorded hold, never raises. Since 2026-09-26
    (Admiral order, data/scene-flare-flow-explainer/report.md candidate 2)
    _update_gate also allows "analysed" — every deferred scene-change
    attempt (a mid-song generated trigger, the automatic song-start
    transition fire, or a live sequencer roll, ALL of which fire through
    fire_scene_by_id) now draws this flare under "Transitions + analysed"
    too, not just "triggers_only" — see _update_gate's own docstring for
    why the two are meant to behave the same on a song with no authored
    triggers and why widening that one tuple is sufficient. Returns the
    on_update() record (None on an early gate-out above) so a caller that
    needs to know what happened — dwell's own fire_history "deferred"
    record — can log it; the trigger-driven caller still discards it,
    unchanged."""
    gate = _update_gate()
    if gate is not None:
        from spectra.services import absorb_hold
        if gate == absorb_hold.REASON:
            absorb_hold.record_deferral("update", {"event_class": "update",
                                                   "intensity": intensity})
        return None
    record = await responses.on_update(intensity)
    _schedule_fire_tail(_update_gate)
    return record


_last_track_uri: str | None = None


async def _on_track_uri(uri) -> None:
    # The bridge relays every state message; change detection lives here.
    # A track change releases any armed charge/lull (the lifecycle guard
    # the original program kept — a build must not linger into the next
    # song) before the sequencer sees the transition.
    global _last_track_uri
    # THE SHOW PLAYLIST (spectra/services/show_playlists.py): on EVERY state,
    # FIRST — before anything here awaits — so a program activates on its
    # playlist and a new song's arms exist before the song's opening scene
    # change (the Admiral's answer to the plan's Q2: a "next scene change"
    # step counts the opening change too). Never allowed to break a state.
    try:
        from spectra.services import show_playlists
        show_playlists.on_state(uri, bridge.context_uri(), bridge.track_position_ms())
    except Exception:                                    # noqa: BLE001
        logger.exception("light show: playlist state hook failed")
    if uri != _last_track_uri:
        _last_track_uri = uri
        await responses.release_phases()
        if uri is not None:
            # THE PULSE FEED (spectra/services/pulse_feed.py): read the new
            # song's section table off the event loop now, so the scene this
            # change fires can already carry its intensity. Fire-and-forget,
            # like the auto-generation below; the feed's own tick catches up
            # if it is not ready in time.
            asyncio.create_task(pulse_feed.feed.prepare(uri))
            # Admiral ask, order 12: a song with no stored triggers gets
            # them generated automatically — see trigger_engine's
            # AUTO-GENERATION docstring section. Fire-and-forget; never
            # awaited here, so a slow/unanalyzed song can't delay the
            # scene_sequencer/trigger_engine transition work below.
            trigger_engine.maybe_auto_generate(uri)
            # THE DROP DETECTOR (drop-detection plan, phase 2): the same
            # first-play edge detects this song's charge/lull/drop
            # sequences, and re-detects when its stamp is stale — in a
            # worker thread, fire-and-forget, never raising into the
            # engine (spectra/services/drop_sequences.py).
            from spectra.services import drop_sequences
            drop_sequences.on_song_played(uri)
            # THE SHOW SEQUENCE (spectra/services/show_sequence.py): a song
            # starting counts for a "songs" / song-list Wait — never an
            # Absorb Music song (spectra/services/absorb_hold.py): nobody is
            # hearing it, and a counted song can fire a set.
            try:
                from spectra.services import absorb_hold, show_sequence
                if not absorb_hold.active():
                    show_sequence.on_track_change(uri)
            except Exception:                            # noqa: BLE001
                logger.exception("light show: sequence song hook failed")
    from spectra.services.scene_sequencer import scene_sequencer
    await scene_sequencer.on_track_state(uri)
    await trigger_engine.on_track_state(uri)
    # A playlist program's song-start steps fire only now, after the opening
    # scene change has gone through (show_playlists.after_track_state).
    try:
        from spectra.services import show_playlists
        show_playlists.after_track_state()
    except Exception:                                    # noqa: BLE001
        logger.exception("light show: playlist song-start hook failed")
    # Ambient's music-precedence gate (services/ambient_music_gate.py) —
    # every bridge broadcast re-evaluates whether Ambient should be
    # holding the room right now. Backgrounded, not awaited: a hold/
    # release can take several seconds (services.ambient's own read-back
    # retries), and this callback must not stall the WS message loop for
    # that long. The gate's own lock still serialises the actual work.
    from spectra.services import ambient_music_gate
    asyncio.create_task(ambient_music_gate.reconcile(_room_is_playing()))


def _room_is_playing() -> Optional[bool]:
    """bridge.is_playing() for the Ambient music gate — except while an
    Absorb Music window holds the lights, when it is UNKNOWN (None): the
    gate's own rule for an unknown read is to carry the current hold
    forward, so absorb's silent songs can neither release a held room nor
    start a hold (spectra/services/absorb_hold.py)."""
    from spectra.services import absorb_hold
    if absorb_hold.active():
        return None
    return bridge.is_playing()


bridge = SpotEffectsBridge(
    on_response_event=fire_response_event,
    on_track_uri=_on_track_uri,
)
# Word colours' repeat wrap (lyric_events.is_repeat_wrap): a song going from
# its end straight back to its start is a new play, which needs its length.
trigger_engine._track_duration_ms = bridge.track_duration_ms

_conductor_task: asyncio.Task | None = None
_trigger_task: asyncio.Task | None = None
_pulse_task: asyncio.Task | None = None


def pulse_fire_overlay(writes: list[dict]) -> list[dict]:
    """A live scene fire's writes with the feed's current values added for
    every energy-fed effect it installs (`fx.device_model.
    ENERGY_FED_EFFECTS`) — section intensity and tempo for a one-colour
    effect (Pulse), section intensity alone for an energy-only effect
    (radial/Star's star wave, `ENERGY_ONLY_EFFECTS`) — scene_compiler.
    fire_scene calls this, so the new instance starts where the song is
    (spectra/services/pulse_feed.py)."""
    return pulse_feed.feed.overlay(writes, bridge.track_uri(),
                                   bridge.effective_position_ms(),
                                   bridge.track_genres)


async def pulse_feed_step() -> int:
    """One pass of the Pulse feed against the live scene: the song position
    the trigger clock ticks on (before the A/V lead — the effect eases each
    value over 2 s, so a section edge needs no lead), standing down while
    the conductor is deferred."""
    return await pulse_feed.feed.tick(
        bridge.track_uri(), bridge.effective_position_ms(),
        conductor=conductor, deferral=bridge.conductor_deferral(),
        genres=bridge.track_genres)


async def _run_pulse_feed() -> None:
    """The Pulse feed's own loop, separate from the trigger clock so a push
    (one write per one-colour virtual, at a section edge) never delays a
    trigger crossing. Errors are logged and swallowed per pass."""
    while True:
        try:
            await pulse_feed_step()
        except Exception:
            logger.exception("pulse feed: pass failed")
        await asyncio.sleep(pulse_feed.TICK_S)


_last_show_clock_shift_ms = 0
_last_show_clock_source = "none"


def show_clock_shift_ms() -> int:
    """How far the trigger clock read AHEAD of bridge.effective_position_ms()
    on the last tick — recorded there, never recomputed, so the one
    application point stays the only one.

    WHAT IT CONTAINS depends on which source that tick used
    (`show_clock_source()`): on "bridge" it is the A/V lead minus River's
    buffer compensation; on "speaker" it is the whole difference between
    the player's own corrected clock and the bridge's, which also folds in
    the calibrated source bias and the measured path-delay delta. Either
    way it is exactly `show - effective`, which is what a marker needs.

    DISPLAY ONLY — GET /api/analysed-plan hands it to the debug page so a
    planned-event marker lands where the event will fire. 0 before the
    first tick."""
    return _last_show_clock_shift_ms


def _compose_show_clock(record: bool = False) -> tuple[Optional[int], Optional[int], str]:
    """THE ONE COMPOSITION SITE: which position the show runs on, and which
    buffer term goes with it. Returns
    `(bridge_effective_position_ms, show_clock_ms, source)`.

    `record` forwards to `speaker_clock.position_ms()`/`compose()`: the
    xcorr lock re-bases its reference on a `record=True` call, and that
    must happen on the SHOW's own tick and nowhere else — a status read
    that re-based it would quietly anchor his correction on whenever
    somebody last opened a page. Defaults to False so every caller here
    is a pure read unless it opts in; `_run_trigger_engine` is the one
    caller that passes `record=True`.

    TWO SOURCES, NEVER BOTH (the Admiral's plan, 2026-12-01 —
    spectra/services/speaker_clock.py owns the whole gate and sign law):

      "speaker"  the player's own MPRIS position, with the calibrated
                 source bias removed, the xcorr lock applied and the
                 measured path-delay DELTA subtracted. River's published
                 buffer is ALREADY INSIDE that delta, so
                 `known_buffer.compensation_ms()` is deliberately NOT
                 passed as well — doing both would subtract the same drift
                 twice.
      "bridge"   today's exact line, byte-identical to before this feature
                 existed: `bridge.effective_position_ms()` with the lead
                 and River's own reference-based compensation. This is what
                 every refusal in `speaker_clock.compose()` falls back to,
                 so losing the speaker clock costs the precision and
                 nothing else.

    `av_sync_lead.show_clock_ms` remains the single point where the lead
    reaches the show in both branches — this function chooses its inputs,
    it does not apply anything itself. Do NOT add a second chooser:
    `current_show_clock_ms` and `_run_trigger_engine` both read THIS one.

    The first element stays `bridge.effective_position_ms()` in both
    branches on purpose: `show_clock_shift_ms()` and the WS clock push
    describe the shift against that number, and changing what it means
    would silently move every marker drawn from it."""
    effective = bridge.effective_position_ms()
    lead = av_sync_lead.current_lead_ms()
    speaker = speaker_clock.position_ms(record=record)
    if speaker is not None:
        return effective, av_sync_lead.show_clock_ms(int(round(speaker)), lead, 0), "speaker"
    if effective is None:
        return None, None, "none"
    return effective, av_sync_lead.show_clock_ms(
        effective, lead, known_buffer.compensation_ms()), "bridge"


def show_clock_source() -> str:
    """Which of `_compose_show_clock`'s two sources the last tick used
    ("speaker" / "bridge" / "none"). DISPLAY ONLY."""
    return _last_show_clock_source


def current_show_clock_ms() -> Optional[int]:
    """THE ONE SHOW CLOCK, read fresh (never cached) for a status surface or
    a WS push — the exact number the trigger poll fires against right now
    (song-layout-plan, data/ui-layout-plan/report.md §4.1/§7). A second
    READER of `_compose_show_clock`, never a second computation of it —
    `_run_trigger_engine` still owns the only call that feeds
    `trigger_engine.tick()`. None with no track / bridge down, exactly
    like `bridge.effective_position_ms()`; never invented from a lead."""
    return _compose_show_clock()[1]


def current_energy(look_ahead: bool = False) -> Optional[float]:
    """ENERGY now (spectra/services/energy.py): the playing song's Energy at
    the show clock — the clock the trigger poll fires on — with the room's
    look-ahead for a drop or a scene change. None with no track, no clock
    or no analysis (callers hold 0.5 neutral). bridge.intensity() is this."""
    uri = bridge.track_uri()
    if uri is None:
        return None
    from spectra.services import energy
    return energy.energy_at(uri, current_show_clock_ms(), look_ahead=look_ahead)


def _bridge_status_with_clock() -> dict:
    """bridge.status(), with `show_clock_ms` folded into its `track` block
    (song-layout-plan §7) — the one surface GET /api/engine/status's own
    bridge key already carries, now also the show's own clock, not just
    the raw/effective positions. bridge.py stays one-directional/pure (it
    knows nothing of av_sync_lead/known_buffer); this is the one place
    that composes them onto its read."""
    body = bridge.status()
    track = body.get("track")
    if track is not None:
        track["show_clock_ms"] = current_show_clock_ms()
    return body


async def _run_trigger_engine() -> None:
    """The trigger clock — SPECTRA's own poll of the bridge's streamed
    track position (bridge already interpolates between broadcasts;
    TICK_S just needs to be short enough that a fast build doesn't skip a
    tightly-packed trigger cluster). Ticks on effective_position_ms(), not
    the raw position — the same xcorr-derived shape_offset_ms spot-effects'
    own trigger engine applies before comparing against a trigger's
    timestamp (bridge.py's module docstring has the full port rationale);
    without it every migrated trigger fires late/early by that song's own
    offset (measured live: one song at +7052ms) instead of at the moment
    it was authored against. His own measured A/V-sync lead
    (RoomControlState.av_sync_lead_ms, the /avsync Apply button's target)
    is layered on top of that here — this is its single application point.
    Errors are logged and swallowed per tick — one bad trigger must never
    stop the clock."""
    global _last_show_clock_shift_ms, _last_show_clock_source
    from spectra.services.trigger_engine import TICK_S
    while True:
        try:
            # THE ONE PLACE the A/V-sync lead reaches the show (owner ask
            # 2026-08-28). LEAD family, positive = fire EARLIER, layered on
            # top of the xcorr correction the bridge already applied; None
            # (never calibrated, the default) shifts nothing. Read fresh
            # every tick like scene_change_mode beside it, so his apply
            # takes effect without a restart. The sign law and the reason
            # this term exists at all are in av_sync_lead.py's docstring —
            # do NOT add a second application point.
            # The THIRD term, ruled 2026-09-17: River's published audio
            # buffer, SUBTRACTED because it is the opposite family from
            # the lead (positive = fire LATER). It is 0 unless the apply
            # gate is open AND this song has no xcorr lock — the lock taps
            # speaker time and already tracks the buffer, so a delta on
            # top of it would correct the same milliseconds twice. Read
            # fresh every tick, same as the lead; never raises.
            # THE FOURTH TERM, 2026-12-01: the player's own clock plus
            # the measured path-delay delta, when `speaker_clock` can
            # stand behind it — and TODAY'S EXACT LINE whenever it
            # cannot. `_compose_show_clock` owns that choice and the
            # reason River's compensation is not applied in the first
            # branch; it is also what `current_show_clock_ms` reads, so
            # the clock he is shown is the clock his lights use.
            # `record=True`: this tick is the SHOW's own read, the one
            # place the xcorr lock's reference is allowed to move.
            effective, show, source = _compose_show_clock(record=True)
            _last_show_clock_source = source
            if effective is not None and show is not None:
                _last_show_clock_shift_ms = show - effective
            await trigger_engine.tick(show)
        except Exception:
            logger.exception("trigger engine: tick failed")
        await asyncio.sleep(TICK_S)


CLOCK_PUSH_S = 1.0


async def run_clock_push_supervised() -> None:
    """THE ONE CLOCK's push (song-layout-plan §4.1/§7): once a second,
    broadcast `{"type": "clock", show_clock_ms, position_ms, is_playing,
    server_ms}` on the SPECTRA websocket, so every browser lane (the
    global song timeline, Home, the Timeline page's own strips) can anchor
    on the identical number the trigger poll fires against — the
    `useAmbientStatusPush` push-plus-poll-backstop shape, applied to the
    show clock instead of ambient phase. `GET /api/engine/status`'s own
    `bridge.track.show_clock_ms` (above) is the backstop a client falls
    back to before its first push lands or after a dropped connection.
    `position_ms` and `is_playing` ride along so a client can tell "no
    track" from "the clock paused" without a second poll. A missing track
    (no song, bridge down) still pushes — `show_clock_ms`/`position_ms`
    both None, `is_playing` False — so a client's clock honestly goes
    unknown rather than freezing on its last good value."""
    while True:
        try:
            effective = bridge.effective_position_ms()
            show = current_show_clock_ms()
            await ws_manager.broadcast({
                "type": "clock",
                "show_clock_ms": show,
                "position_ms": effective,
                "is_playing": bool(bridge.is_playing()),
                "server_ms": int(time.time() * 1000),
            })
        except Exception:
            logger.exception("clock push: failed")
        await asyncio.sleep(CLOCK_PUSH_S)


def on_scene_fired(scene: SceneV2, writes: list[dict],
                   color_set_id: str | None = None,
                   requested_scene_id: str | None = None) -> None:
    """Any real scene fire re-baselines the engine (drift's declared life
    restarts from the new initial conditions).

    requested_scene_id (2026-10-09, his report: a Light Show set armed on
    "next scene change" kept resetting its "Scene change at least: xx"
    readout and never fired) is the scene id the caller originally asked
    for, BEFORE Force Scene's pin (scene_sequencer.fire_scene_by_id)
    substituted the pinned scene in its place. Force Scene reasserts the
    SAME pinned scene on every automatic pick, so `scene.id` never moves
    and show_arms.on_scene_change's own previous-vs-new comparison always
    reads "no change" — even though dwell.note_fired() below (inside
    fire_scene_by_id) keeps re-latching, which is what was resetting the
    countdown the whole time. His ruling: the arm still fires AT THE
    MOMENT a scene change would have happened; the scene itself stays
    pinned. `None` (every caller but fire_scene_by_id) means "no
    substitution happened" and falls back to `scene.id`, so this is a
    no-op everywhere Force Scene isn't redirecting."""
    # THE LIGHT SHOW: "armed for the next scene change" means the next REAL
    # change to a DIFFERENT scene — read the scene showing BEFORE the
    # conductor takes the new one (spectra/services/show_arms.py).
    previous_id = conductor.scene.id if conductor.scene is not None else None
    conductor.on_scene_fire(scene, writes, color_set_id)
    try:
        from spectra.services import show_arms
        show_arms.on_scene_change(
            previous_id,
            requested_scene_id if requested_scene_id is not None else scene.id)
    except Exception:                                    # noqa: BLE001
        logger.exception("light show: scene-change arm hook failed")
    # THE LIGHT SHOW: a Level authored to last "until the next scene change"
    # ends here (spectra/services/show_output.py). Never allowed to break a
    # scene fire.
    try:
        from spectra.services import show_output
        show_output.on_scene_change()
    except Exception:                                    # noqa: BLE001
        logger.exception("light show: scene-change hook failed")
    if conductor._last_rebaseline is not None:
        asyncio.ensure_future(ws_manager.broadcast(
            {"type": "drift_rebaseline", **conductor._last_rebaseline}))


def go_live(live_executor, grant: light_ownership.ActivationGrant) -> None:
    """S3: swap the engine onto a real executor — the whole live delta the
    S2 docstrings promised. Orchestrator-only: requires an ActivationGrant
    valid against the ownership record RIGHT NOW, so no code path can point
    the engine at lights SPECTRA doesn't hold."""
    global executor
    light_ownership.require_grant(grant, light_ownership.SPECTRA,
                                  detail="engine go_live")
    executor = live_executor
    conductor.executor = live_executor
    responses.executor = live_executor
    logger.warning("SPECTRA engine LIVE (executor=%s)", live_executor.mode)


def go_remote(remote_executor=None) -> None:
    """The ownership record names another engine: point the conductor and
    the response engine at it through the port (fx_executor.RemoteExecutor).
    Refused unless the record names that engine right now; the engine in
    this process stays dark. spectra/services/engine_link.py calls this."""
    global executor
    if light_engine().owner() != port_messages.OWNER_ENGINE:
        raise light_ownership.OwnershipError(
            "engine go_remote: the ownership record does not name the other engine")
    from spectra.services.fx_executor import RemoteExecutor
    remote_executor = remote_executor or RemoteExecutor()
    executor = remote_executor
    conductor.executor = remote_executor
    responses.executor = remote_executor
    logger.warning("SPECTRA engine on the other engine (executor=%s)", remote_executor.mode)


def go_dark() -> None:
    """Return the engine to the recording executor (always safe — this is
    the shipped S2 state). The handover's quiesce/rollback path."""
    global executor
    dark = RecordingExecutor()
    executor = dark
    conductor.executor = dark
    responses.executor = dark
    logger.warning("SPECTRA engine dark (executor=recording)")


async def start() -> None:
    global _conductor_task, _trigger_task, _pulse_task
    # A handover orphaned by a crash leaves owner=handing-over — both worlds
    # refusing to write (safe but dark). Land it back at its from-world.
    # Age-gated so a live orchestrator in another process is never fought.
    light_engine().apply_now(port_messages.RecoverHandover())
    bridge.start()
    if _conductor_task is None or _conductor_task.done():
        _conductor_task = asyncio.create_task(conductor.run(),
                                              name="spectra-drift-conductor")
    if _trigger_task is None or _trigger_task.done():
        _trigger_task = asyncio.create_task(_run_trigger_engine(),
                                            name="spectra-trigger-engine")
    if _pulse_task is None or _pulse_task.done():
        _pulse_task = asyncio.create_task(_run_pulse_feed(),
                                          name="spectra-pulse-feed")
    logger.info("SPECTRA S2 engine started (executor=%s — dark against real "
                "lights until S3)", executor.mode)


async def stop() -> None:
    global _conductor_task, _trigger_task, _pulse_task
    await bridge.stop()
    for attr in ("_conductor_task", "_trigger_task", "_pulse_task"):
        task = globals()[attr]
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        globals()[attr] = None


def is_live_now() -> bool:
    """IS THE SHOW ENGINE ANIMATING HIS ROOM RIGHT NOW? The same question
    `calibration_runs._engine_live()` asks (read that function's own
    docstring for the finding that put it there), exposed here as a public
    predicate so a second caller — `night_held_dark.py`, which must darken
    a room SPECTRA already holds for exactly the same reason a calibration
    must not run underneath a moving show — does not have to reach into a
    calibration-only private function to ask it.

    `"dark"` is `executor.mode == "recording"` — false means a real executor
    is live and writing to real hardware. Unable to ask is NOT the same as
    live: a status call that fails is carried as `False`, never a fault."""
    try:
        return not bool(status().get("dark", True))
    except Exception:                                      # noqa: BLE001
        logger.debug("engine: could not read status() for is_live_now()",
                     exc_info=True)
        return False


def status() -> dict:
    from spectra.services import (ambient_music_gate, dark_fixture_watch,
                                   dark_light, night_run, param_watchdog)
    return {
        "increment": "S3",
        "dark": executor.mode == "recording",
        "light_ownership": port_owner(),
        # THE ENGINE THAT HOLDS THE LIGHTS (spectra/engine_port): which one
        # this process reaches them through and, when that is another
        # engine, its connection, the music show's offer and turn, and its
        # own last status.
        "engine": engine_facts(),
        "executor": {"mode": executor.mode,
                     "recent_writes": list(executor.writes)[-20:]},
        "conductor": conductor.status(),
        "responses": {"recent_surges": list(responses.surges)[-10:],
                      "recent_kind_batches": list(responses.kind_batch_log)[-10:]},
        "bridge": _bridge_status_with_clock(),
        # THE KNOWN AUDIO BUFFER (spectra/services/known_buffer.py), beside
        # `bridge` because it is the same question one layer out: bridge
        # says where the SONG is, this says how far the SOUND is running
        # behind. Read-only here — nothing in this block reaches the show
        # clock, and while the application gate is shut nothing does at
        # all.
        "known_buffer": known_buffer.state(),
        # THE PLAYER'S OWN CLOCK (the Admiral's plan, 2026-12-01), beside
        # the known buffer it widens: every delay term live, the apply
        # gate, and which of the two clocks the last tick actually ran on.
        "speaker_clock": speaker_clock.state(),
        "show_clock_source": _last_show_clock_source,
        "triggers": trigger_engine.status(),
        # THE PULSE FEED (spectra/services/pulse_feed.py): the section
        # intensity and tempo the Singles' Pulse effect is being fed, and
        # the last push — what to read while tuning it.
        "pulse_feed": pulse_feed.feed.status(),
        "ambient": ambient_music_gate.status(),
        # The Mode panel's amber badge, for a Dark or Light applied at a
        # turn start.
        "unknown_shield_categories": dark_light.unknown_shield_categories(),
        # The param orphan watchdog (spectra/services/param_watchdog.py):
        # restores, suspicions, give-ups — loud by design, see its docstring.
        "param_watchdog": param_watchdog.status(),
        # THE DARK FIXTURE WATCH (spectra/services/dark_fixture_watch.py):
        # every fixture this engine is streaming to that reads back dark or
        # unreachable. `executor.recent_writes` above proves a write LEFT
        # SPECTRA; this is the only thing here that says whether a light
        # came on at the other end.
        "dark_fixtures": dark_fixture_watch.status(),
        # THE NIGHT RUN (spectra/services/night_run.py): run_id, state and
        # timestamps, so his dashboards can show "measurement running" from
        # the surface Home Assistant already reads. Small on purpose — the
        # whole record is one route away at GET /api/night-run/fixtures.
        "night_run": night_run.status_brief(),
        # THE LIGHT SHOW (spectra/services/show_actions.py): how many
        # fixtures it holds, whether it changed settings, and why it is
        # standing down if it is.
        "light_show": _light_show_brief(),
        # HOUSE LIGHTING (spectra/services/house.py): which mode, set by
        # whom, what it is doing — the key Home Assistant's REST sensor
        # reads back (the HA seam's read half).
        "lighting": _lighting_brief(),
    }


def _lighting_brief() -> dict:
    try:
        from spectra.services import house
        return house.status()
    except Exception as exc:                             # noqa: BLE001
        return {"error": str(exc)}


def _light_show_brief() -> dict:
    try:
        from spectra.services import show_actions
        return show_actions.brief()
    except Exception as exc:                             # noqa: BLE001
        return {"error": str(exc)}
