"""SPECTRA's room-control surface — agent-tellable room-wide switches that
don't belong to any one scene (spectra-kept-equivalents, the owner's KEPT
legacy picks: decision-legacy-retirement-picks.md):

  display_mode              the legacy global Default/Dark/Light display-mode
  display_light_bg_color/   toggle equivalent (services/display_mode.py in
  _brightness                legacy; day-one bar item, SPECTRA_SPEC.md §9 —
  dark_light_shield_         NOT the retired per-node Light Mode Chooser,
  categories/_virtuals       §36). THREE states, matching legacy exactly
                          (2026-08-16 rebuild — see the "three-state
                          rebuild" note below for why the original two-state
                          bool was a mislabel, not a smaller-but-honest
                          version). "default" is his word "hybrid" (defer to
                          whatever the scene authors — the closest
                          structural match to legacy's own Default, per his
                          standing ruling: use "default" internally, label
                          it "Hybrid" in the UI). Full reasoning for Dark and
                          the shielding mechanism lives in spectra/services/
                          dark_light.py's module docstring — read that
                          before touching this. Reconciled the same way
                          ambient is: reconcile_dark_light_if_changed below,
                          called from the PUT /api/room-controls handler.

    THREE-STATE REBUILD, MIGRATION IS LOAD-BEARING (2026-08-16): the
    original build collapsed legacy's three states into a bool
    (dark_mode_enabled) by mapping False to legacy's Default semantics
    ("nothing forced, whatever's authored shows") while calling it "Light"
    in the code, the API status field, and the help text — legacy's actual
    Light (a configurable, always-on, immediately-repainted forced
    background) was never built. A scout investigation
    (data/spectra-display-mode-three-state/report.md) established this is
    divergent, not a subset — see dark_light.py's docstring for the fixed
    Light mechanism. The migration this field replaced it with is the part
    that can hurt him, so it is spelled out here rather than left for a
    future agent to re-derive:
      dark_mode_enabled: true  -> display_mode: "dark"
      dark_mode_enabled: false -> display_mode: "default", NEVER "light".
    The field WAS called light and BEHAVED as default; mapping false->light
    would have silently changed what his room does on deploy. false->default
    preserves his current behaviour exactly — nobody's room changes when
    this migration runs. Light is a new third option he can choose, never
    something he is moved into. See load_room_controls's migration block
    below for the code.
  brightness_multiplier  the legacy Brightness Multiplier action equivalent
                          (models.music_event.BrightnessAction) — dims/undims
                          the WHOLE room uniformly, applied at the write
                          seams (fx_executor for engine glides/jumps,
                          scene_compiler for scene-fire writes), never the
                          conductor's own carried baseline: the authored
                          "look" stays intact, only the OUTPUT is scaled.
  ambient_enabled         the legacy ledfx_ambient action equivalent, and
  ambient_on_music_pause  since 2026-08-30 A PLAIN BINARY TOGGLE again (his
                          own ruling: "let's only ever toggle between Off
                          and On"), replacing the three-value ambient_mode
                          ("off"/"always"/"auto") this surface carried from
                          2026-08-15 to 2026-08-30:
                            ambient_enabled=True  — Hue is held lit at the
                                       ambient colour, music playing or not
                                       (the old "always"). Every non-Hue
                                       device is architecturally untouched
                                       by Ambient regardless (services/
                                       ambient.py's device filter is
                                       Hue-only), so this composes for free
                                       with scene selection — no code path
                                       in selection_kernel.py/
                                       scene_sequencer.py/trigger_engine.py
                                       even references ambient state
                                       (grep-confirmed).
                            ambient_enabled=False — Ambient does not hold,
                                       UNLESS ambient_on_music_pause is on.
                            ambient_on_music_pause — the old "auto"
                                       BEHAVIOUR, preserved in code and
                                       gated behind its own setting rather
                                       than deleted: while Ambient is off, a
                                       CONFIRMED not-playing read turns the
                                       hold on and a confirmed playing read
                                       releases it; an unresolved read never
                                       actively changes anything (see
                                       ambient_music_gate._desired_hold).
                                       SHIPS FALSE — his explicit "set it to
                                       false for now" — in EVERY migration
                                       case, including from "auto", so the
                                       automatic behaviour is disabled on
                                       deploy and he turns it back on
                                       deliberately if he wants it.
                          Migration (load_room_controls below): "always" ->
                          enabled True, "off"/"auto" -> enabled False, with
                          ambient_on_music_pause False either way. Nothing
                          else in the stored file is touched.
                          This state is the durable record; the live
                          takeover itself (freezing the room's Hue devices,
                          holding them at ambient_color over direct bridge
                          REST) is driven by services/ambient.py via
                          services/ambient_music_gate.py — which since the
                          same rework owns the CANCELLABLE transition task,
                          its generation counter, and the frozen intent/
                          phase contract River and Home Assistant read.
                          Reconciled from api/room_controls.py's PUT
                          handler whenever these fields change.
  ambient_brightness_note Brightness is DERIVED from whichever hex is in
                          effect (ambient_color or ambient_color_dark, via
                          effective_ambient_color below) — not a stored
                          field. Found live 2026-08-16: SPECTRA's own
                          ambient.py hard-coded full brightness
                          (AMBIENT_BRIGHTNESS_PCT=100) regardless of the hex,
                          because the bridge's xy chromaticity discards
                          luminance entirely (a darker shade of the same hue
                          is a ~0.01 xy shift — invisible on a real bulb),
                          so a "darker" colour could never dim anything, and
                          the read-back couldn't catch it either (it
                          confirmed against the same constant it had just
                          written). Legacy (services/ambient_mode.py) never
                          derived brightness from colour either — it kept a
                          wholly separate settings.ambient_brightness slider
                          — but the Admiral's own ruling on this fix
                          (2026-08-16, corr on spectra-ambient-brightness-
                          lost) overrides that for SPECTRA: "I want the
                          brightness of the color that I choose for both
                          ambient modes to be applied to the lights."
                          Derivation is HSV Value (the max RGB channel, his
                          own choice after comparing HSV Value/relative
                          luminance/CIE L*): relative luminance was rejected
                          because it double-counts a hue's intrinsic
                          dimness on top of the bulb's own chromaticity
                          render (a saturated blue computes to ~7% —
                          authoring a vivid colour and getting a bulb that's
                          effectively off is the exact "fights the picker"
                          failure this fix exists to prevent), and HSV Value
                          keeps his everyday cream ambient at ~96% (an
                          imperceptible ~4% dimmer than today) rather than
                          luminance's ~71% (a ~29% drop he never asked for
                          and would notice). See spectra/services/ambient.py
                          `_hsv_value_pct` for the implementation — the same
                          measure `_live_look`'s release catch-up ramp
                          already used for its own brightness proxy
                          (max(r,g,b)/255), so this is one formula, not two.
  ambient_color_dark      the SECOND ambient colour (2026-08-15, his ruling:
                          "dark mode during ambient should choose a
                          different color that I pick so we have one color
                          for regular ambient light mode or hybrid mode and
                          then one color for dark mode ... for now make them
                          the same but let me be able to pick it with the
                          color picker"). Authored the same way as
                          ambient_color — the same shipped LedFX colour
                          picker (PR #59), not a new control. `None` means
                          "not customized yet" — NOT a static copy of
                          ambient_color taken at some migration moment, so
                          the two stay identical by construction ("make them
                          the same, for now") until he explicitly picks a
                          different dark colour; see effective_ambient_color
                          below, the one place this fallback is resolved.
                          display_mode == "dark" (above) is the only switch
                          between the two — the ambient toggle/colour
                          don't change meaning, "normal ambient colour"
                          still covers both his non-dark ("default"/hybrid)
                          and "light" cases.
  global_transition_ms    the legacy ledfx_global_transition action
                          equivalent — a flat MANUAL override ramp new
                          scene-entry blends use when a scene doesn't
                          author its own entry_ramp_ms (SceneV2.
                          entry_ramp_ms == 0). Superseded as the DEFAULT
                          fallback by scene_transition_ms_gentle/_hard
                          below (2026-08-19) but still wins when he's
                          explicitly set it nonzero — see that pair's own
                          docstring for the full fallback chain.
  scene_transition_ms_    intensity-scaled scene-entry crossfade bounds
  gentle/_hard            (2026-08-19, his ask: two settings he named
                          "max scene transition time"/"min scene
                          transition time", 200ms and 300ms — scale
                          transition time by intensity, linearly). His
                          named numbers are INVERTED from what "max"/"min"
                          would suggest (200 < 300) — the physically
                          sensible reading, and the one this builds,
                          is low intensity gets the LONGER transition,
                          high intensity the SHORTER one. Named here by
                          what they represent instead of by his ambiguous
                          "max"/"min" labels (avoiding a field literally
                          named "max" holding the smaller number), matching
                          the SAME gentle/hard naming spectra/services/
                          scene_response.py already uses for every other
                          intensity-scaled ramp in this codebase
                          (COLOR_JUMP_RAMP_MS_GENTLE/_HARD — this is the
                          same shape again, not a new one):
                            scene_transition_ms_gentle  300ms @ intensity 0.0
                            scene_transition_ms_hard    200ms @ intensity 1.0
                          Both are plain settings (Sonic-editable via
                          settings_console.SETTINGS_REGISTRY, same as
                          global_transition_ms), swappable without a code
                          change either way he ultimately confirms.
                          scene_transition_ms() below is the shared linear
                          interpolation (same shape as scene_response.
                          _intensity_scaled_ramp_ms) — consulted by
                          scene_compiler.fire_scene as the new DEFAULT
                          fallback (global_transition_ms, when nonzero,
                          still wins — an explicit flat override he set in
                          the past keeps meaning exactly what it always
                          did) and, read-only, by trigger_engine's lead-time
                          peek so the predicted duration matches the one
                          the fire will actually use.
  scene_change_mode  the Admiral's binding settings model (decision-
                          mid-song-model.md + its 2026-08-14 framing
                          correction + the settings-model brief,
                          corr=c14a9bcee40e6df9), extended 2026-08-20
                          (data/spectra-my-triggers-only-mode) with a
                          fourth tier that is NOT part of the original
                          "+" ladder — see the MISLABEL FIX note below
                          before assuming the four values are a strict
                          cumulative ladder:
                            "transitions"   — a scene change on every song
                              transition only (the automatic kernel-picked
                              fire trigger_engine._fire_transition drives
                              on every genuine song-to-song change — see
                              its module docstring). Nothing else.
                            "analysed"      — transitions PLUS the analysed
                              mid-song moments midsong_generator seeds
                              (source="generated" triggers).
                            "triggers_only" — a PREFERENCE WITH A PER-SONG
                              FALLBACK, not an absolute (his 2026-08-20
                              correction below): on a song with at least
                              one stored "authored" trigger, ONLY his own
                              hand-authored triggers fire (fire_scene,
                              fire_response, select_color_set,
                              fire_scene_update) — transitions, generated
                              mid-song triggers, and response-engine
                              flares are all silenced for that song. On a
                              song with NO stored authored trigger, this
                              tier behaves exactly like "analysed" for
                              that song instead (transitions + generated
                              mid-song triggers fire; flares stay off,
                              same as "analysed" always has) — see the
                              PER-SONG FALLBACK entry below for why and
                              the exact rule.
                            "full"          — everything: transitions +
                              generated mid-song triggers + the owner's
                              own hand-authored triggers (source=
                              "authored") + response-engine flares (both
                              bridge-classified and trigger-driven —
                              services/engine.fire_response_event's own
                              gate). Default, and the closest match to
                              pre-existing behaviour (authored triggers and
                              flares had no gate at all before this field).
                          Checked by trigger_engine.tick() (generated vs.
                          authored gating), trigger_engine._fire_transition
                          (transitions gating), and engine.fire_response_event
                          /fire_scene_update_event (flare/update gating) —
                          the same seams the old bool switch used.
                          "transitions" and "analysed" are NOT redundant:
                          they differ in whether generated mid-song
                          triggers fire, exactly the old switch's two
                          states.

                          MISLABEL FIX (data/spectra-my-triggers-only-mode,
                          and the double-fire root cause proven
                          independently in data/charge-lull-drop-timing-
                          blends-and-a-sus-7fm2/report.md §1): "full" was
                          labelled "+ My triggers" in the room bar, read
                          by him as EXCLUSIVE ("only my triggers do
                          anything" — his words) when the code was
                          additive all along — the label and its own
                          tooltip contradicted each other on his screen.
                          "triggers_only" is the mode that actually
                          matches what he wanted; every remaining label
                          was reworded so none implies exclusivity it
                          doesn't have (RoomControlsBar.tsx: "Transitions
                          only" / "Transitions + analysed" / "My triggers
                          only" / "Everything").

                          PER-SONG FALLBACK, his own correction the same
                          day, verbatim: "if no triggers exist, use the
                          analyzed triggers" — a preference with a
                          fallback, not an absolute. Exact rule, stated so
                          it can't be misread: **"no triggers exist" means
                          zero triggers with source=="authored" currently
                          stored for the song's own URI** — checked fresh
                          from trigger_store on every tick/transition
                          (never cached), and independent of each
                          trigger's own `enabled` flag (a song with
                          authored triggers that are all currently
                          disabled still counts as "has authored
                          triggers" — matches how his own real-data count
                          below was taken, a raw storage scan, not a
                          live-gating simulation). PER-SONG, not
                          per-crossing/per-region within a song: a
                          region-level fallback would reintroduce the
                          exact doubling this mode exists to remove,
                          anywhere a generated and an authored trigger
                          landed close together within the same song.
                          His real data settled this rather than leaving
                          it a judgment call: of 853 songs with any
                          stored trigger record, only 313 (37%) have any
                          AUTHORED one — 540 (63%) have none, so the
                          fallback is the COMMON path, not an edge case,
                          and had to behave well rather than merely
                          exist. The sparse-song worry ("one trigger in
                          the first verse silences four minutes") is
                          real in shape but narrow in reach: of the 313
                          authored songs the median carries 29 authored
                          triggers, and only 4 songs in the entire
                          library have between 1 and 5 — his authored
                          songs are densely authored, so the "only his"
                          half of this tier rarely leaves a real gap.
                          Implemented in trigger_engine.py's
                          _effective_mode_for_song (tick()'s stored-
                          trigger gate) and _fire_transition's own check
                          (the automatic transition fire) — both resolve
                          the SAME per-song fallback independently since
                          they gate different mechanisms, not a shared
                          cached flag.

                          THE fire_response_event DUAL-PATH:
                          engine.fire_response_event has TWO callers that
                          share one signature with no source field: the S2
                          bridge's own classification of EVERY trigger_fired
                          broadcast on the shared /ws (which still includes
                          root spot-effects' original legacy trigger engine,
                          unconditionally broadcasting regardless of who
                          owns the lights — a SEPARATE, larger, un-fixed
                          defect, see that report's §1.2/§5 proposed fix #1,
                          out of scope here) and trigger_engine's own
                          fire_response action for a SPECTRA-native
                          authored trigger. "triggers_only" needs the
                          SECOND to fire and the FIRST to stay silent —
                          impossible to tell apart from event_class/
                          intensity alone, so fire_response_event grew an
                          explicit via_trigger=False default (the bridge's
                          existing call site, unchanged) vs. via_trigger=
                          True (trigger_engine's own call site): via_trigger
                          re-checks against ("full", "triggers_only");
                          the bridge path keeps requiring literally "full",
                          same as before this field existed. This also
                          means a bridge-relayed duplicate (the mechanism
                          the linked report proved causes his charge/lull/
                          drop marks to double-fire) is naturally excluded
                          under "triggers_only", without this field trying
                          to solve that larger, separate defect.
                          fire_scene_update_event has only ever had the one
                          (trigger-driven) caller, so its own gate simply
                          extended to ("full", "triggers_only") with no
                          via_trigger parameter needed.
  ambient_hue_group_ids   WHICH Hue entertainment areas Ambient reaches —
                          his own two-bridge room, "hue-lights" (10 bulbs)
                          vs. "dining-hues" (7), and he asked to choose
                          between them twice before this was built (the
                          hold, not a pending decision of his — our
                          failure). Ported from legacy's own per-group
                          picker (services/ambient_mode.py's
                          state.ambient_groups / resolve_groups /
                          set_groups, exposed via the long-press checkbox
                          picker on AmbientButton.tsx) rather than invented:
                          the unit of choice there was one Hue device id per
                          entertainment group/bridge — exactly what
                          services/ambient.py's live_host.live.host.devices
                          (type "hue") already enumerates one entry per, so
                          no new grouping concept was needed on this side.
                          `[]` (the default) means EVERY live Hue device —
                          today's unmodified behaviour, preserved on
                          purpose so deploying this changes nothing until
                          he picks a subset (legacy's own `want=None` ==
                          "all groups" semantics, ported as "empty list").
                          A non-empty list is the exact set of device ids
                          Ambient may hold; a group NOT in the list is never
                          frozen, never written to, and left running its
                          normal reactive show — the SPECTRA-side gap this
                          field closes (services/ambient.py's own docstring
                          used to say plainly "no device-category setting
                          to resolve a target from"). Unlike legacy, there
                          is no separate device-CATEGORY layer to pick a
                          target from first — SPECTRA has no LedFX device
                          categories, and every live Hue device already
                          picks itself as one candidate group, so this list
                          names devices directly. See services/ambient.py's
                          module docstring ("Hue entertainment-area
                          selection") for the reconcile-time mechanics
                          (holding a newly-selected group, releasing one
                          that falls out of scope while Ambient stays
                          engaged, and why an out-of-scope-but-never-frozen
                          device is left untouched rather than "released").
  force_scene_enabled/    the legacy Now Playing "Force Scene" control,
  force_scene_scene_id    ported verbatim (owner direction: reuse the old
                          system's design/behaviour, not reinvent it).
                          Legacy semantics (services/trigger_engine.py's
                          _forced_scene_event/_pick_scene_lanes): while
                          enabled, whenever a scene WOULD be picked
                          automatically, the forced scene fires instead - an
                          unconditional redirect, not a pause. Ported at the
                          single choke point every automatic SPECTRA scene
                          pick already funnels through, scene_sequencer.
                          fire_scene_by_id (sequencer rolls, trigger_engine's
                          fire_scene action, and its automatic transition
                          fire all call it) - one interception point, same
                          as legacy having one settings flag every pick site
                          checked. Only the SCENE is pinned; the caller's own
                          resolved colour set/intensity still applies, same
                          as legacy's "reassert with normal First/Rest."
                          force_scene_scene_id pointing at a missing scene is
                          treated as unset (silently falls through), same as
                          legacy's missing/non-scene event guard. SPECTRA has
                          no Scene Group concept yet, so the legacy group
                          member-rotation half of Force Scene has nothing to
                          port to - out of scope until groups exist. Editor
                          test-fires (POST /scenes/{id}/fire) bypass
                          fire_scene_by_id by design and are NOT redirected -
                          an explicit single fire is not "a scene being
                          picked."
  force_color_enabled/    FORCE COLOUR (owner ask 2026-08-27) - Force
  force_color_target_id   Scene's twin one axis over: the room's colour
                          stops changing and stays on his pick, a colour
                          SET or a colour GROUP. Every choke point it
                          gates, the SET-vs-GROUP reading, the precedence
                          rulings (it wins over an active 2D gradient;
                          composes for free with Ambient), and why a
                          disabled pin applies-and-is-named all live in
                          spectra/services/force_color.py's module
                          docstring - read that, not this line, before
                          touching any colour selection path. Reconciled
                          the same PUT-triggered way the three controls
                          above are: reconcile_force_color_if_changed.

Ambient is wired live (services/ambient.py) — the Dinner-Party half of the
room-MODES gap (gap report §3 row 5) is a separate, still-unbuilt mode;
ambient_enabled/_color here are Ambient's alone.

Storage: storage/spectra/room_controls.json — same atomic tmp+replace
discipline as color_journey.py's room_color.json.

FORCE SCENE IS PASSIVE BY CONSTRUCTION — IT MUST ALSO ACT (fixed
2026-08-18, his live report: "I'm trying to test black hole in light
mode... using [Force Scene] to do it and nothing is happening... there's
a song playing with no Triggers on it"). `fire_scene_by_id`'s redirect
only fires when SOMETHING ELSE was already about to pick a scene — and
enabling Force Scene also sets `bridge.sequencer_deferral()` to
"force_scene", stopping the sequencer's own rolls. On a song with no
triggers and no analysis, nothing was ever going to fire, so the redirect
never got a chance to run: the control looked dead, but the mechanism was
working exactly as ported — it was just never given an occasion to act.
`reconcile_force_scene_if_changed` below closes that gap the same way
`reconcile_ambient_if_changed`/`reconcile_dark_light_if_changed` already
do for their own controls: called from the PUT /api/room-controls handler
after the new state is saved, it fires the pinned scene IMMEDIATELY the
instant enabling the pin (or repinning a different scene while already
enabled) is the edit that changed — never on an unrelated field re-save
while an already-enabled pin stays put. A refusal (nothing pinned, or the
pinned id doesn't resolve to a real scene) is returned as a stated reason,
never a silent no-op — the silence is what read as broken in the first
place.

FORCE SCENE OVERRIDING A DISABLED SCENE IS NAMED, NOT SILENT (owner ask
2026-08-18, temporary scene disable — SceneV2.disabled). Pinning a scene
he's marked disabled is contradictory input from him in the moment — the
pin still wins (he pressed it, he means it, same as Force Scene already
overrides display_availability), but `fire_scene_by_id` marks the result
`overrode_disabled=True` and this function forwards it as
`force_scene_result.overrode_disabled` so the badge can say so, rather
than either silently refusing the pin or silently pretending the scene
was never disabled.

FORCE SCENE OVERRIDING AN ACTIVE MINIMUM DWELL IS NAMED, NOT SILENT (owner
ask 2026-08-20, spectra/services/dwell.py) — the identical pattern one
paragraph up: a pin lands even while the active scene hasn't cleared its
own minimum hold yet, and `fire_scene_by_id` marks the result
`overrode_dwell=True`, forwarded here as `force_scene_result.overrode_dwell`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import typing
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from spectra import config

SceneChangeMode = Literal["transitions", "analysed", "triggers_only", "full"]
DisplayMode = Literal["default", "dark", "light"]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class RoomControlState(BaseModel):
    # "default" is his word "hybrid" — defer to whatever the scene authors
    # (legacy's own Default semantics; labelled "Hybrid" in the UI, kept
    # "default" internally per his standing ruling). See the module
    # docstring's "THREE-STATE REBUILD" note for the load-bearing migration
    # off the old dark_mode_enabled bool.
    display_mode: DisplayMode = "default"
    # Legacy's configurable forced Light background (services.trigger_engine
    # settings.display_light_bg_color/_brightness) — defaults ported
    # verbatim. See dark_light.py's docstring for the write mechanism.
    display_light_bg_color: str = "#201830"
    display_light_bg_brightness: float = Field(default=0.3, ge=0.0, le=1.0)
    # Category/virtual exemptions — legacy's default shielded category
    # (config.py's display_shield_categories) is ["Singles"]; matched here
    # for exact fidelity, not re-guessed. Applies to BOTH Dark and Light —
    # a shielded device keeps its own authored background in either mode,
    # exactly as legacy.
    dark_light_shield_categories: list[str] = Field(default_factory=lambda: ["Singles"])
    dark_light_shield_virtuals: list[str] = Field(default_factory=list)
    brightness_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    # THE AMBIENT TOGGLE — binary since 2026-08-30 (his ruling, see the
    # module docstring's ambient_enabled/ambient_on_music_pause entry).
    # `ambient_enabled` is the whole toggle; `ambient_on_music_pause` is the
    # retired "auto" behaviour kept alive behind its own switch, shipped
    # False on every migration by his explicit word.
    ambient_enabled: bool = False
    ambient_on_music_pause: bool = False
    ambient_color: Optional[str] = None   # hex; None = no colour authored yet
    # Second colour, for dark mode (see the module docstring's ambient_color_dark
    # entry). None = defer to ambient_color, not a frozen copy of it.
    ambient_color_dark: Optional[str] = None
    # [] = every live Hue device (today's unmodified default — see the
    # ambient_hue_group_ids docstring entry above). A non-empty list names
    # exactly which Hue entertainment areas (device ids from
    # live_host.live.host.devices) Ambient may hold.
    ambient_hue_group_ids: list[str] = Field(default_factory=list)
    # 0 = no room default (today's unchanged instant-jump behaviour for any
    # scene that doesn't author its own entry_ramp_ms). >0 becomes the
    # FALLBACK ramp scene_compiler.fire_scene uses when a scene's own
    # entry_ramp_ms is 0 — the legacy ledfx_global_transition equivalent.
    global_transition_ms: int = Field(default=0, ge=0, le=20000)
    # intensity 0.0 / 1.0 crossfade bounds — see the module docstring's
    # "scene_transition_ms_gentle/_hard" entry for the naming/inversion
    # reasoning behind his 200ms/300ms.
    scene_transition_ms_gentle: int = Field(default=300, ge=0, le=20000)
    scene_transition_ms_hard: int = Field(default=200, ge=0, le=20000)
    scene_change_mode: SceneChangeMode = "full"
    # PHASE 2 of the music-analysis plan (2026-09-22, spectra/services/
    # beat_snap.py) — the Admiral's decision: "we are still using the old
    # transition detection, but we are pinning it to a beat for better
    # precision... go for it." Gates whether midsong_generator snaps a
    # generated cue's timestamp onto the nearest downbeat of a per-song
    # grid before storing it; default True per his own "go for it". Off
    # leaves generation at its pre-Phase-2 behaviour (a section's own raw
    # boundary time, unsnapped) — read live by candidate_moments on every
    # generation pass, so flipping it and regenerating takes effect
    # immediately, no restart.
    #
    # SUPERSEDED, NOT REPLACED, 2026-09-23: since the placement rule R3
    # fields immediately below shipped, this switch gates only STAGE 2 of
    # beat_snap.place_cue (the downbeat fallback) — stage 1, the rhythmic-
    # edge search, runs unconditionally. See transition_window_beats'
    # own docstring and beat_snap.py's PLACEMENT RULE R3 section.
    midsong_snap_to_beat: bool = True

    # THE PLACEMENT RULE R3 (2026-09-23, data/transition-alignment-plan/
    # report.md sections 3/5 task 3; the Admiral's rollout approval on
    # decision-rollout.md) — three knobs for spectra/services/beat_snap.py's
    # place_cue, the generator's own placement rule since this build. Read
    # live by midsong_generator.candidate_moments on every generation pass
    # (the same "no restart needed" shape midsong_snap_to_beat already
    # has), which composes with it as stage 2 (see beat_snap.py's own
    # PLACEMENT RULE R3 docstring section for the exact composition).
    #
    # Window (beats): how far a cue may move to reach a rhythmic edge —
    # the SAME knob rhythmic_edges.py's own window_beats param reads for
    # its gap-run-length threshold (that module's "THREE KNOBS" docstring
    # section explains why one knob governs both). Bounds match
    # rhythmic_edges.MIN_WINDOW_BEATS/MAX_WINDOW_BEATS.
    transition_window_beats: int = Field(default=8, ge=1, le=16)
    # Sensitivity: how big a bass-energy jump counts as an edge — the same
    # knob rhythmic_edges.py's own sensitivity param. Bounds match
    # rhythmic_edges.MIN_SENSITIVITY/MAX_SENSITIVITY.
    transition_edge_sensitivity: float = Field(default=0.5, ge=0.2, le=1.5)
    # Density, AS A RATE (2026-09-25, the Admiral's order: "instead of a
    # fixed transition count per song, do per minute. then calculate total
    # per song and use that number instead" — plus, same day, "and scale
    # the value with the mark percentage for that song"). REPLACES the
    # retired flat transition_max_per_song knob (6-40, default 12,
    # decision-rollout.md item 1's "emit about as many transitions as you
    # mark by hand"): the strongest candidate cues by bass-energy step
    # size are kept, BEFORE placement, up to `round(transitions_per_minute
    # * duration_minutes * effective_intensity_scale_factor(uri))` — see
    # midsong_generator.py's own DENSITY docstring section and
    # resolve_transition_count()/effective_intensity_scale_factor() for
    # the exact formula, the per-song intensity_scale factor it scales by
    # (automatic up to 125%, or a manual mark up to 200%), and
    # RESULT_CAP_PER_SONG's sanity ceiling. Default 8 (his own number);
    # bounds are on the RATE, not the resolved per-song total — a bare
    # per-song cap here would be exactly the fixed count this field
    # retires. Since 2026-10-04 the label he sees is "TOTAL ACTIONS PER
    # MINUTE" (the Admiral's rename; the key and his stored value are
    # unchanged — every reader and the wire keep `transitions_per_minute`).
    # A change reaches a song's stored cues the next time it plays (its
    # generator_stamp goes stale — midsong_generator's RE-ANALYSIS section)
    # or at once through Sonic's "refresh analysed triggers".
    transitions_per_minute: float = Field(default=8.0, ge=1.0, le=30.0)
    # SCENE CHANGES PER MINUTE — an optional CEILING on how many of those
    # actions the planner makes scene changes (2026-10-04, the Admiral's
    # "use all recommendations": "an optional scene-changes-per-minute
    # ceiling is a setting, OFF by default"). 0 = off: the strongest-first
    # fill (midsong_generator's SCENE-CHANGE PLANNER) then takes every
    # action the minimum dwell lets it. Resolved per song exactly like the
    # total: rate x minutes x the song's intensity-scale factor, at least 1.
    # It only ever lowers the count — the dwell already caps it near 3/min.
    scene_changes_per_minute: float = Field(default=0.0, ge=0.0, le=30.0)

    # THE DROP DETECTOR'S TWO TIERS (drop-detection plan, phase 2; the
    # Admiral's decision 2: "confident detections fire on songs that play
    # the analysed show, and suggestions wait for his confirm"). A detected
    # drop scoring at least drop_confident_score is CONFIDENT; at least
    # drop_suggested_score, SUGGESTED (spectra/services/drop_detector.py's
    # own docstring for what the score measures). Defaults are the plan's
    # measured operating points (1.0 / 0.7: on Contra, Dopamine, Pop Off
    # and 100 Millones, 9 of his 13 drops confident with nothing false on
    # the three EDM songs; 11 of 13 at suggested). Tuned by eye on the test
    # bed's Drops lane ("Use as room default"); a change re-detects each
    # song the next time it plays (drop_sequences.py's stamp). Inverted
    # values never hide a detection (drop_detector.tier_for).
    drop_confident_score: float = Field(default=1.0, ge=0.3, le=2.0)
    drop_suggested_score: float = Field(default=0.7, ge=0.3, le=2.0)

    # THE DROP FLOOR (the Admiral, 2026-10-06 ~18:00 EDT, verbatim: "add a
    # setting called drop floor and set it as a default to 0.95. drop
    # sequences only get generated if the final energy value for the post
    # drop or during drop section is at least the drop floor. so quiet
    # songs or sections don't accidentally get drops"). At 0.95 that
    # removed every one of his 13 real drops on the four reference songs.
    # Told so, his answer: "what about when we factor in the mark score?
    # i want to match to the energy in the top bar shown. if that still
    # needs 0.7 for my drops to land, do .7. otherwise, stay with .95 if
    # that fixes the issue." A mark-factored composite (intensity_scale.
    # combine_measured_and_scale over section_energy_at and the song's own
    # scale) was tried and measured: it structurally capped every one of
    # these songs' own ceiling at 0.40-0.44, so NEITHER 0.95 NOR 0.7 ever
    # let a real drop through on that measure — a default that would have
    # switched generated drops off, not what he asked for. Checking the
    # actual top-bar component (LiveEnergyReadout.tsx) settled it: it
    # renders `bridge.intensity()` (== section_energy_at) VERBATIM, with
    # no mark factored in anywhere — the "Mark" readout next to it is a
    # separate, un-multiplied number. His own final word: "match to the
    # energy in the top bar shown" — the DISPLAYED number.
    # `drop_detector.final_energy_at` therefore reads plain
    # `section_energy_at`, exactly as the top bar shows it, with no
    # scaling. Measured on that basis (scripts/check_drop_floor.py): at
    # 0.95, 0 of his 11 detector-found drops survive; at 0.7, 9 of 11 do.
    # His own fallback rule decides the default: 0.7, not 0.95, since 0.95
    # keeps none of them and 0.7 keeps nearly all. Gated ONLY in
    # drop_detector.detect() — a sequence he confirmed, edited or added
    # never goes away because of this floor (drop_sequences.py never
    # re-runs the detector over his own edits). A song with no section
    # energy yet (no librosa sections stored) is UNKNOWN, never gated —
    # "we can't tell" is not "below the floor". Folded into
    # drop_sequences.stamp_for's own stamp, so a change re-detects each
    # song the next time it plays.
    # 2026-10-28, ONE ENERGY (spectra/services/energy.py): the top bar's
    # number IS Energy now — song-normalized, with the Mark math (x 0.8 x the
    # song's scale, unmarked songs capped at 0.75) — and this floor reads it
    # with the look-ahead. The history above is why 0.7 on the new scale
    # would keep almost no drops on an unmarked song: the D5 re-set
    # (scripts/energy_parity.py) gives the value that keeps today's share,
    # applied on his word; the detection stamp re-detects every song then.
    drop_floor: float = Field(default=0.7, ge=0.0, le=1.0)

    # THE LULL'S DARK CAP (the Admiral, 2026-10-07, verbatim: "Instead of
    # always setting the dark point to half way through the lull, set a max
    # time for that portion to 3 seconds (make this something sonic can
    # change). So if we have a 20 second lull ... Now it would be 17 seconds
    # of expansion and 3 seconds of dark. Pulse should match"). A lull
    # effect (fx.device_model.LULL_DARK_EFFECTS — Black Hole, Squiggles,
    # Pulse and, since 2026-10-13 (the star plan), Star/Radial) holds dark
    # for half the lull, never longer than this many seconds; the rest of
    # the lull is its approach (the event horizon's expansion, Squiggles'
    # thinning chains, Pulse's fade, Star's bands still falling). The rule
    # itself is ONE function, fx/effects/lull_dark.py's dark_hold_s; SpotFX
    # applies it on every lull arm (scene_response._drive_phase), so a
    # change reaches the very next lull — nothing is re-planned. 0 = the
    # lull only goes dark on its drop.
    lull_dark_max_s: float = Field(default=3.0, ge=0.0, le=30.0)

    # THE STRIP PHASE LAYER's master (2026-10-11, strip phase plan phase 1 —
    # fx/effects/strip_phase.py is the binding statement): how strongly the
    # 1-D strip effects in fx.device_model.STRIP_PHASE_EFFECTS answer charge,
    # lull and drop — every quantity's distance from neutral (colour gain,
    # fill, shockwave, the lull's fade, activity) is multiplied by it. 0 =
    # the strips exactly as before the layer (the rollback lever), 1 = as
    # tuned, up to 1.5 = stronger. Pushed on every phase arm write
    # (scene_response._drive_phase), so a change reaches the next phase.
    # Sonic-tellable.
    strip_phase_strength: float = Field(default=1.0, ge=0.0, le=1.5)

    # THE BACKGROUND FADE (2026-10-11, the Admiral: "when the live
    # background changes due to a turning on or off of the light/dark
    # mode, it should fade. The fade timing should be default 1s ... This
    # fade should also apply for when we are in hybrid and the background
    # changes"). How long a live background change takes to land, walking
    # round the colour wheel — Dark switching on or off, Light's forced
    # background, and any background a scene/colour set writes instantly.
    # A change that already carries its own fade (a scene crossfade, a
    # flare's colour ramp) keeps its own timing. fx/background_fade.py is
    # the binding statement; this value is PUSHED there
    # (push_background_fade) on every save and when the live stack comes
    # up. A Light Show Display-mode step may name its own fade for that one
    # switch. 0 = instant.
    background_fade_s: float = Field(default=1.0, ge=0.0, le=10.0)

    # THE BREATH-HOLD (transitions-drop plan, his Q2: "a 0.4 s true black
    # just before the drop, as a setting"). Every breathing effect
    # (fx.device_model.BREATH_HOLD_EFFECTS — Black Hole, Sauron, Eye and,
    # since 2026-10-12, the Pulse singles, and since 2026-10-13 (the star
    # plan) Star/Radial) goes to TRUE BLACK for this many seconds right
    # before its drop mark, so the drop is born out of black.
    # Not the Fish, and Orbits only dims to one dim blob (the Admiral,
    # 2026-10-12: "I want orbits and fish to specifically not go dark
    # completely ... I do want it on pulse effect, though"). Always INSIDE
    # the lull's dark rule above (never longer than the dark hold that
    # lull_dark_max_s allows); applied on every lull arm
    # (scene_response._drive_phase, fx/effects/phase_grammar.breath_keys_for).
    # 0 = no breath-hold.
    lull_breath_hold_s: float = Field(default=0.4, ge=0.0, le=3.0)

    # THE DROP TIMING OFFSET (the Admiral, 2026-10-12: "Let's start by
    # shifting the drops so they fire 400ms earlier"). OFFSET family, ms,
    # NEGATIVE = every drop fires EARLIER than its mark. Applied once, by
    # trigger_engine.tick() to every fire_response drop (his stored drops and
    # the drop-sequence members); the drop arm, the drop-led cut, the
    # Shockwave and the strip drop all ride that one fire, and a charge/lull
    # building to the drop is told the gap to the shifted mark so its ramp
    # and the breath-hold end on it. A scene's own
    # SceneV2.drop_timing_offset_ms, when set, wins. spectra/services/
    # drop_timing.py is the binding statement. Sonic-tellable. 0 = on the
    # mark.
    drop_timing_offset_ms: int = Field(default=-400, ge=-2000, le=2000)

    # THE DROP SHOCKWAVE'S SWITCHES (2026-10-12, the Admiral: "Shockwave
    # should be a setting that can be toggled per scene, as well as
    # globally, as well as a global setting for minimum energy before it is
    # allowed to fire ... leave it on globally for drops over .7 energy").
    # The crystal's drop Shockwave overlay (fx/effects/phase_grammar.py,
    # every DROP_SHOCK_EFFECTS member) paints on a drop only while
    # drop_shock_enabled is on, the showing scene's own
    # SceneV2.drop_shock_enabled is on, AND the top bar's Energy at the
    # drop (bridge.intensity(look_ahead=True) — ENERGY since 2026-10-28,
    # spectra/services/energy.py; re-set by scripts/energy_parity.py) is at least
    # drop_shock_min_energy. An energy that cannot be read is never gated.
    # Off or skipped, the effect's own drop runs unchanged. Decided once per
    # drop arm (scene_response._drive_phase, phase_grammar.shock_allowed).
    # Since 2026-10-12 (the Admiral: "stip shockwave, yes") the strips' own
    # drop shockwave (fx/effects/strip_phase.py) obeys the same three
    # switches; skipped, a strip still gets its colour/activity burst. Star
    # (radial.py, the star plan, 2026-10-13) also obeys the same three
    # switches for its OWN drop — it never paints the shared overlay, but
    # told False its bands-snap-back is withheld and the drop IS the plain
    # bloom, not unchanged.
    drop_shock_enabled: bool = True
    drop_shock_min_energy: float = Field(default=0.7, ge=0.0, le=1.0)

    # DROP TESTING (2026-10-26, predrop plan step 1 — the Home Drops panel's
    # icon-only Testing toggle; the Admiral: "a toggle button for 'testing'
    # where all generated drops run, even if they aren't approved ... Don't
    # play ones that have been 'removed' or disabled, even in testing").
    # While on, a SUGGESTED detection (and a waiting part of any detection)
    # fires exactly where a confident one would — drop_firing.py's own
    # rule, so Testing lifts the approval, never the room's mode. A
    # dismissed detection, a part switched off and a drop switched off
    # never fire, on or off. Room-wide; stays on until he switches it off.
    # Sonic-tellable.
    drop_testing: bool = False

    # THE DROP COLOUR CHANGE (2026-10-26, predrop plan step 2 — the Admiral:
    # "I want it to change color cleanly so the drop comes in a new color
    # set ... It should be a big color change, but it can vary, just close
    # to 180 degrees"; at approval: "if we have a pre-drop, fade the color
    # throught the predrop, not an instant change. drops without them should
    # have an instant change"). Every drop that fires — a drop sequence's or
    # one of his own drop triggers — lands a colour set about opposite the
    # one showing: drop_colour_spread_deg either side of 180 degrees (150-
    # 210 at 30), the sets nearest 180 likeliest, through the automatic
    # pool's own gates. spectra/services/drop_colour.py is the pick,
    # scene_response.ResponseEngine.drop_color_change the precedence (a
    # preview, Force Colour, a house mode or a 2D gradient still wins, each
    # named). Both Sonic-tellable. Off = drops change no colour, exactly as
    # before this existed.
    drop_colour_change: bool = True
    drop_colour_spread_deg: float = Field(default=30.0, ge=5.0, le=90.0)

    # THE PULSE FLASH'S ENERGY FLOOR (2026-10-12, the Admiral: "The flash
    # flare on pulse should only happen on high energy, .8 or higher"): a
    # pulse_flash flare writes nothing unless the top bar's Energy
    # (bridge.intensity() — ENERGY since 2026-10-28, re-set by scripts/
    # energy_parity.py) is at least this.
    # In lulls and out of them; an unreadable energy is never gated.
    # scene_response.pulse_flash_allowed is the one rule. 0 = never gated.
    pulse_flash_min_energy: float = Field(default=0.8, ge=0.0, le=1.0)

    # THE WORD SHAPE TIMINGS (Word Shapes plan W0.3, 2026-11-15 — the
    # Admiral's Q4 A, and his words for the row: "The shapes should form
    # smoothly. ... Then once it reaches the shape, it should hold
    # momentarily, and then release back and smoothly. Generally, the
    # timing should be such that the trigger lands on where the shape is
    # first fully formed."). Five numbers, all his to tune through Sonic,
    # read ONCE per word by the one rule below (word_shape_timing):
    #   - the FORM paces with the word's Energy: word_shape_form_slow_s at
    #     Energy 0, down to word_shape_form_fast_s at lyric_events.
    #     FAST_AT_ENERGY (0.75) and above, linear between. It is also the
    #     LEAD — the band fires exactly this early so the shape completes
    #     ON the word (LEAD family, positive = earlier,
    #     docs/SPECTRA_TIMING_CONVENTIONS.md);
    #   - the HOLD is the sung phrase's own length, clamped to
    #     [word_shape_hold_min_s, word_shape_hold_max_s] ("hold through the
    #     sung phrase");
    #   - the RELEASE is word_shape_release_ratio x the form.
    # The effect runs all three on its own clock from one write
    # (fx/effects/word_shape_keys.py), so a change reaches the very next
    # shaped word and nothing is re-planned mid-song beyond the next replan.
    word_shape_form_slow_s: float = Field(default=0.9, ge=0.05, le=5.0)
    word_shape_form_fast_s: float = Field(default=0.5, ge=0.05, le=5.0)
    word_shape_hold_min_s: float = Field(default=0.8, ge=0.0, le=10.0)
    word_shape_hold_max_s: float = Field(default=2.0, ge=0.0, le=10.0)
    word_shape_release_ratio: float = Field(default=1.5, ge=0.0, le=5.0)

    # WORD TEST MODE (2026-11-17, the Admiral: "did we implement a system
    # to 'test' where all word flares (shape or color) fire, no matter the
    # confidence? how do i turn that on?", and on 2026-11-12 "an easy way
    # to make all words fire regardless of chance, a test mode". His own
    # two answers to where it lives and whether it expires, verbatim:
    # "Settings, no auto off").
    #
    # While ON, every word match's CHANCE is 1.0 on every play — colour
    # words and Word Shapes alike — so every matched word wins the roll
    # (lyric_events.chance_for, the ONE place the mapping lives; there is
    # no per-feature hack anywhere else). It is the ROLL ONLY:
    #   - a match he pinned to NEVER still never plays, and a deleted
    #     match is still deleted: test mode overrides a chance, never his
    #     explicit no;
    #   - nothing else changes — the minimum gap (LyricEventSettings.
    #     min_gap_s, 8 s by default) still holds, so two words inside it
    #     still cannot both act; a scene still needs Word colours allowed
    #     / a Words band for a shape; the form, hold and release timings
    #     above are untouched;
    #   - his stored pins and his "Keep this roll" seeds are not written
    #     to, and neither is any song's data: the switch is read, per
    #     plan, and nothing else.
    # Room-wide, durable, and it stays on until HE switches it off — there
    # is deliberately no auto-off (his answer above). It is visible on
    # Settings and the Test Bed; by his 2026-11-18 word there is no
    # top-bar banner for it (see the night-run doc's "why its own bar"
    # paragraph for the history). Sonic-tellable, exactly like
    # `drop_testing` above. Read by trigger_engine on each replan, so
    # flipping it reaches the very next plan without a restart.
    word_test_mode: bool = False

    # ENERGY'S LOOK-AHEAD (2026-10-28, the Energy plan's D2 — spectra/
    # services/energy.py is the binding statement): a drop or a scene
    # change within this many seconds of the next section edge reads the
    # NEXT section's Energy, higher or lower. Measured on his library
    # before it was chosen: a detected drop up to 2 s before an edge
    # usually lands in a clearly louder section, and the effect fades by
    # 4 s. 0 = always read the present.
    energy_lookahead_s: float = Field(default=2.0, ge=0.0, le=4.0)

    # THE DROP-LED SCENE SWITCH (2026-10-08, drop-scene-variety plan phase
    # 2 — spectra/services/drop_switch.py is the binding statement). A drop
    # sequence switches the scene with a HARD CUT ON ITS DROP when the
    # showing scene is stale; early in the charge only when the pair has no
    # good drop hand-off or the scene has already overstayed. The stale
    # rule's three thresholds are first guesses for his eye (the plan's own
    # words), all Sonic-tellable:
    #   - drop_switch_after_previous_drop: stale when the showing scene
    #     already played the previous drop sequence's drop without arriving
    #     on it (a scene installed BY a drop is fresh for the next one);
    #   - drop_switch_stale_margin_s: stale ("overstayed") once shown longer
    #     than its own minimum dwell plus this many seconds — the reason
    #     that switches EARLY, at the charge;
    #   - drop_switch_drops_in_a_row: stale once it has carried this many
    #     drops in a row (0 = off).
    # drop_switch_enabled off = every drop plays on whatever is showing,
    # exactly as before this existed.
    drop_switch_enabled: bool = True
    drop_switch_after_previous_drop: bool = True
    drop_switch_stale_margin_s: float = Field(default=10.0, ge=0.0, le=300.0)
    drop_switch_drops_in_a_row: int = Field(default=2, ge=0, le=16)
    # THE FIREWORKS MELDS (drop-scene-variety plan phase 3 — the same
    # module): when a stale Fireworks scene switches away it plays its OWN
    # drop first, then
    #   - drop_switch_swallow_delay_s: into the Black Hole, this many
    #     seconds after the drop mark (the Black Hole swallows the burst);
    #   - drop_switch_hit_threshold: into Fish / Orbits / Squiggles / STAR,
    #     on the next ANALYSED flare whose Energy is at least this (the
    #     "next big bass hit"), or at a deadline one bar past the sequence's
    #     tail. Re-set with the other Energy gates (scripts/energy_parity.py).
    drop_switch_swallow_delay_s: float = Field(default=1.0, ge=0.0, le=10.0)
    drop_switch_hit_threshold: float = Field(default=0.6, ge=0.0, le=1.0)

    # THE TRANSITION PROGRAMS (transitions-drop plan phase 3 — fx/effects/
    # transition_program.py is the binding statement). A scene change whose
    # Matrix effect-type switch has a registered program (INFALL: orbits /
    # fish / squiggles -> Black Hole; ERUPTION: Black Hole -> orbits / fish /
    # squiggles; phase 4 below widens the registry further) runs that
    # program instead of the virtual's stored 0.5 s crossfade: the outgoing
    # particles become a cloud that flies into the incoming form,
    # velocity-matched at the hand-off. His answer to Q4: "~1.4 s by
    # default (1.2-2.5 s), anchored on the mark" —
    # the trigger clock fires early so the program's payoff (the infall's
    # ignition, the eruption's bloom) lands on the trigger
    # (scene_transition_lead.program_lead_ms). All Sonic-tellable:
    #   - transition_programs_enabled: off = every switch rides the stored
    #     crossfade (and a drop-led cut stays a plain cut), as before;
    #   - transition_program_ms: how long a program takes;
    #   - transition_velocity_blend_ms: the infall's last stretch, over
    #     which every piece's velocity blends into the Black Hole's own;
    #   - transition_infall_spin: extra turns the infall's spiral makes;
    #   - transition_eruption_count / _speed: how many ejecta the eruption
    #     sprays and how fast, before they implode onto the incoming form
    #     (the speed also scales the Fountain's spray and the Flame Lick's
    #     shards).
    # Phase 4 (fx/effects/transition_cloud.py — Lensing / Fountain,
    # Flame Lick / Ignition, Shoal Break / Shoaling, Unravel) adds four:
    #   - transition_explode_frac: the Flame Lick's fraction of the eye's
    #     own lit cells that explode (the rest collapse into the black) —
    #     his "say half for now";
    #   - transition_lensing_pull: how hard the Lensing pull bends the
    #     Fireworks' sparks into the Black Hole (and how hard the Fountain
    #     sprays them out);
    #   - transition_ignition_turns: turns the Ignition's vortex makes onto
    #     the iris rim;
    #   - transition_scatter: how wide a shattered fish's dots and an
    #     unspooled chain's dots spread.
    # The star plan (2026-10-13, out of Star — fx/effects/transition_cloud.py
    # UNWIND / CLUSTER) adds three:
    #   - transition_bands_pieces: how many pieces Star's bands release into
    #     any program out of Star;
    #   - transition_bands_hold_ms: how long those pieces keep turning on
    #     their rings before they unwind;
    #   - transition_unwind: how hard they unwind outward (px/s^2) on their
    #     way to the Orbits (and, gentler, the Fish).
    # THE HOST FRAME (the shoal-burst plan, 2026-10-17 — the Admiral: "The
    # burst particles continue generally moving as if the original object
    # were still moving, like nothing happened, except it burst into
    # particles ... Then, the new effect object matches initial conditions,
    # and starts doing it's own motion, so it smoothly flows, and the
    # particles recombine into the new object") adds six, for the shoaling
    # family (fx/effects/transition_cloud.py's HostFormer is the binding
    # statement). A piece is an OFFSET FROM A HOST, so:
    #   - transition_burst_px: how far the cloud puffs out from its host.
    #     0 disables the burst for every pair — and for orbits -> fish it
    #     selects today's plain Shoaling, frame for frame;
    #   - transition_burst_ms: how fast that puff opens (the only moment a
    #     piece moves quickly against its host);
    #   - transition_land_at: the fraction of the program at which the
    #     gather back into the new object begins;
    #   - transition_graft_ms: how long a newly born object keeps the
    #     velocity it inherited before its own motion takes over;
    #   - transition_count_hold_ms: how long after the program ends the
    #     MATCHED count holds (3 fish -> 3 orbits, then the scene's own
    #     authored count a moment later — his D3);
    #   - transition_match_count: that count match itself.
    transition_programs_enabled: bool = True
    transition_program_ms: int = Field(default=1400, ge=600, le=2500)
    transition_velocity_blend_ms: int = Field(default=500, ge=100, le=1500)
    transition_infall_spin: float = Field(default=0.75, ge=0.0, le=3.0)
    transition_eruption_count: int = Field(default=60, ge=10, le=150)
    transition_eruption_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    transition_explode_frac: float = Field(default=0.5, ge=0.0, le=1.0)
    transition_lensing_pull: float = Field(default=1.0, ge=0.2, le=3.0)
    transition_ignition_turns: float = Field(default=0.6, ge=0.0, le=3.0)
    transition_scatter: float = Field(default=1.0, ge=0.0, le=2.0)
    transition_bands_pieces: int = Field(default=180, ge=60, le=220)
    transition_bands_hold_ms: int = Field(default=300, ge=0, le=800)
    transition_unwind: float = Field(default=14.0, ge=0.0, le=40.0)
    transition_burst_px: float = Field(default=7.0, ge=0.0, le=20.0)
    transition_burst_ms: int = Field(default=300, ge=80, le=700)
    transition_land_at: float = Field(default=0.45, ge=0.1, le=0.9)
    transition_graft_ms: int = Field(default=250, ge=60, le=800)
    transition_count_hold_ms: int = Field(default=400, ge=0, le=3000)
    transition_match_count: bool = True

    # THE A/V-SYNC LEAD (owner ask 2026-08-28) — LEAD family: positive =
    # fire EARLIER, negative = fire LATER. The value the /avsync
    # instrument's Apply button writes, and the ONLY authored term in
    # SPECTRA's fire clock. Applied at exactly one place (the trigger poll
    # in spectra/services/engine.py, via av_sync_lead.show_clock_ms); the
    # sign law, the add-don't-assign translation, and why the two
    # spot-effects numbers that look like candidates are DIFFERENT JOBS
    # rather than older values of this one all live in
    # spectra/services/av_sync_lead.py's module docstring — read it before
    # touching any of this.
    #
    # None (default) means NEVER CALIBRATED, deliberately not 0: nothing
    # about his show changes until his first apply, and the dialogue can
    # say "none yet" instead of a "0 ms" that would read like a measured
    # result. Both resolve to no shift at the clock.
    #
    # Excluded from the settings-console registry on force_scene_*'s own
    # precedent: a measured calibration belongs to the instrument that
    # measured it, not to a spoken command.
    av_sync_lead_ms: Optional[int] = Field(default=None, ge=-2000, le=2000)

    # THE KNOWN AUDIO BUFFER (card 1ylu, 2026-09-17; Admiral order 30) —
    # River publishes how far his sound is running behind, and SPECTRA
    # MIRRORS it. These five are the whole configuration surface; the
    # mechanism, the staleness ladder, the forbidden-zero rule and the
    # application gate live in spectra/services/known_buffer.py's module
    # docstring — read that before touching any of them.
    #
    # The name is the instruction and is never shortened: a LARGER
    # `effects_fire_later_by_ms` means the sound is FURTHER behind, so
    # effects fire that many ms LATER. Order 30: the audio lag is HIS
    # headroom — nothing here shortens a buffer, and none of this touches
    # av_sync_lead_ms above.
    #
    # Deliberately settings and NOT environment variables: env in this app
    # is for credentials and arming levers only (spectra/config.py's own
    # rule), and every one of these is a room tunable he may want changed
    # without a restart. Excluded from the settings-console registry on
    # av_sync_lead_ms's own precedent: a timing calibration belongs to the
    # instrument that measures it, and the URL is an opaque address.

    # River's base address — loopback only, same host. "" means
    # UNCONFIGURED, which the status reports as its own state: nobody has
    # been asked, which is NOT the same as having asked and heard nothing.
    # /offset (the 15 s ramp poll) and /events (the SSE step stream) are
    # derived from it; nothing is ever pushed into SPECTRA.
    known_buffer_source_url: str = "http://127.0.0.1:8097"

    # THE FLOOR IS HIS HEADROOM, NOT A TUNING PARAMETER. He proposed 500
    # with a question mark, so it is read from configuration from the
    # first commit rather than frozen as a constant. A published value
    # below it is never applied below it: the floor holds and below_floor
    # is flagged. It is also what the MISSING state falls back to — zero
    # is forbidden there, and so is every synonym for it.
    known_buffer_floor_ms: int = Field(default=500, ge=0, le=10000)

    # NOT A CLAMP. A variable buffer tracked accurately is allowed to pass
    # this; going over is flagged above_ceiling and surfaced, never
    # silently limited (the bounding that would hold it down is River's
    # separate, not-yet-live half).
    #
    # THE DEPENDENCY, for whoever tunes this next: a LOWER ceiling means
    # MORE FREQUENT DRAINS, which is only safe because the step is
    # push-driven — SPECTRA learns of a drain the instant River emits it
    # on /events. If those pushes ever become unreliable, the ceiling has
    # to RISE, because the 15 s poll alone would leave a drain unnoticed
    # for up to a whole period.
    known_buffer_ceiling_ms: int = Field(default=1500, ge=0, le=10000)

    # How often the slow ramp is polled. River publishes 15 s as its own
    # update period; this is SPECTRA's side of the same cadence.
    known_buffer_update_period_s: float = Field(default=15.0, gt=0.0, le=600.0)

    # The staleness ladder's width, as a MULTIPLE of the period and never
    # a number of seconds — so it survives the period ever changing.
    # FRESH: age <= 1 period. STALE: age <= this many periods (the value
    # is held AND its age surfaced). Past that it becomes MISSING and the
    # floor applies.
    known_buffer_stale_periods: float = Field(default=4.0, ge=1.0, le=100.0)

    # THE PLAYER'S OWN CLOCK and THE SPEAKER CLOCK (the Admiral's plan,
    # 2026-12-01; study data/spotify-visual-timing/report.md). SPECTRA
    # reads the Spotify desktop client's MPRIS Position ~20x a second
    # instead of interpolating a 5 s Web API poll, and composes every delay
    # between that position and his ears. The mechanism, the apply gate,
    # the sign law and the measurement that decided NOT to apply the
    # player's sink latency all live in
    # spectra/services/{player_clock,speaker_clock}.py's module
    # docstrings — read those before touching any of these.
    #
    # Excluded from the settings-console registry on av_sync_lead_ms's own
    # precedent: a timing calibration belongs to the instrument that
    # measures it, and the container/sink/URL are opaque addresses.
    #
    # NEITHER OF THESE ADDS A SPOTIFY WEB API REQUEST, and nothing here
    # changes SpotFX's polling cadence (a root config.py value owned by the
    # other process; tests/test_spotify_poll_rate_unchanged.py pins it).

    # The reader lane: off by default, so this feature's arrival changes
    # nothing. On, SPECTRA pipes a read-only program into
    # `docker exec -i <container> python3 -u -` and reads Position,
    # PlaybackStatus and mpris:trackid from it. NO REBUILD OR RESTART of
    # his live player is involved, and nothing in that program can play,
    # pause, seek or skip.
    player_clock_enabled: bool = False

    # The Docker container his player runs in ("spotify" on this host —
    # DEVICE_NAME=Serenity, the real desktop client, not librespot).
    player_clock_container: str = "spotify"

    # The player's own PulseAudio output sink, whose latency is READ and
    # REPORTED but deliberately NOT applied: measured on his live box it is
    # a ~200 ms sawtooth that his player's Position already accounts for
    # (correlation -0.021), so adding it would inject that sawtooth into
    # the show clock as pure error. See speaker_clock.py's SINK section.
    player_clock_sink: str = "spotify-out"

    # Whether the composed speaker clock reaches the SHOW. Separate from
    # the reader above on known_buffer's precedent: ingestion and
    # diagnostics run first and build the picture, and nothing touches his
    # lights until he says so. Inert without a stored calibration in any
    # case — there is no default source bias and a guessed one would move
    # his room by an unmeasured amount.
    speaker_clock_apply: bool = False

    # snapserver's control surface, loopback only, read for the two fixed
    # terms (the Spotify stream's 1000 ms buffer and the "Effects Host"
    # client's 150 ms latency). READ rather than hardcoded: they are
    # constants only until he changes one, and a constant that silently
    # disagrees with the room is worse than one that is read.
    speaker_clock_snapcast_url: str = "http://127.0.0.1:1780/jsonrpc"
    force_scene_enabled: bool = False
    force_scene_scene_id: Optional[str] = None   # id of the scene held while enabled

    # FORCE COLOUR (owner ask 2026-08-27, corr=dee5132bf1a25c35 item 3) —
    # Force Scene's twin one axis over: that pins WHICH SCENE plays, this
    # pins WHICH COLOURS it wears. The target is a ColorSetCard id, a SET
    # or a GROUP (a Group keeps its own rotation live — pinning a pool, not
    # freezing a member). Default off/None, so this field's arrival changes
    # nothing. Every gate, the precedence rulings (vs. the 2D gradient, vs.
    # Ambient), and why a disabled pin applies-and-is-named live in
    # spectra/services/force_color.py's module docstring — read that before
    # touching any colour choke point.
    force_color_enabled: bool = False
    force_color_target_id: Optional[str] = None  # colour SET or GROUP card id

    # Rainbow select (spectra/services/rainbow_select.py, owner ask
    # 2026-08-20): above this intensity, colour-set selection is restricted
    # to rainbow-marked cards only; at or below it, to single (non-rainbow)
    # cards only. His words: "Default it to .9."
    rainbow_select_limit: float = Field(default=0.9, ge=0.0, le=1.0)

    # The two-dimensional drift gradient (spectra/services/drift_conductor.py
    # _gradient_leg, spectra/models/gradient2d.py — owner ask 2026-08-20):
    # None (default) = off, the wheel-based colour journey drives the room's
    # colour exactly as before this feature. A gradient id here PAUSES the
    # journey (same "an alternate colour source takes over, the walk holds"
    # shape as a live rainbow palette) and drives set-mode virtuals' colour
    # from the gradient instead. gradient_x_period_s/_y_slew_s are state-only
    # tunables, not something he asked to configure per-gradient — kept here
    # (agent-tellable) rather than hardcoded so the pace can be retuned
    # without a redeploy.
    active_gradient_id: Optional[str] = None
    # (untriggered_gradient_enabled/_id, 2026-09-25, RETIRED 2026-09-26:
    # the trigger-timed colour journey replaces the gradient on songs
    # without his triggers — dropped on load below.)
    gradient_x_period_s: float = Field(default=300.0, gt=0.0)
    gradient_y_slew_s: float = Field(default=45.0, gt=0.0)

    # THE MUSIC-DEVICE GATE (the Admiral, 2026-10-09: "When I'm playing
    # music on devices that aren't Serenity or Serenity guest the system
    # should ... only [go music-reactive] when I am playing music on those
    # specific devices otherwise it should be ignored"). Names are matched
    # case-insensitively against the real Spotify Connect device name
    # spot-effects' own playback poll reports (api/spotify_client.py's
    # `device.name`, broadcast as `track.device_name` — spectra/services/
    # bridge.py's `device_name()` reads the identical field root's own
    # `on_target_device`/`settings.spotify_device_names` already match
    # against, so this is the real reported name, not a guess at one).
    # Gates ONLY house.py's own music-show hand-in (spectra/services/
    # house.py's `deps.playing`/`_default_playing` — see that module's
    # "THE MUSIC-DEVICE GATE" docstring entry) — never `bridge.is_playing()`
    # itself, which Ambient/dark_light/Light Show arms/house_restart all
    # read independently for a broader "is music playing at all" question
    # this ask never named. His two real device names are the default, so
    # nothing about an existing room changes until he edits this list.
    music_device_allowlist: list[str] = Field(
        default_factory=lambda: ["Serenity", "Serenity guest"])

    # THE LIGHT SHOW'S HOME ASSISTANT ACTIONS (the Admiral, 2026-10-11:
    # volume control of "the snap_volume in home assistant", relative and
    # absolute, plus activating an HA scene from a set). SPECTRA's own HA
    # client is `spectra/services/ha_client.py`; this field is its ONLY
    # per-room configuration — everything else (the URL, the bearer) lives
    # in the environment, `spectra/config.py`'s `ha_url()`/`ha_token()`,
    # River's to provision. There is deliberately NO scene allow-list
    # here: his own correction, 2026-10-11 ("I want to be able to
    # customize the scene in HA and trigger it as part of the light show")
    # — a hand-maintained list would never see a scene he makes later, so
    # the "Activate HA scene" step picks any scene.* entity, fetched live
    # from Home Assistant when configured (`GET /api/light-show/
    # ha-scenes`) or typed by its full entity id otherwise.
    #
    # `ha_volume_relative_entity` names the entity id of River's relative-
    # step script (its NAME is TBD by River at the time this shipped — the
    # absolute script, `script.music_volume_set`, is fixed and not a
    # setting, since Firstmate's spec named it directly). Split on its
    # first "." for the HA service call (`domain.service`), the same shape
    # a script's own auto-registered service always takes. Default is a
    # SENSIBLE GUESS, not a confirmed name — see show_actions.py's "ha"
    # group docstring for what it is called with.
    ha_volume_relative_entity: str = "script.music_volume_step"

    @field_validator("ambient_color", "ambient_color_dark", "display_light_bg_color")
    @classmethod
    def _validate_hex(cls, v: Optional[str]) -> Optional[str]:
        # Tightened for the settings-console agent (spectra/services/
        # settings_console.py): the field was previously an unvalidated
        # str, so ANY text round-tripped through the human colour-picker
        # path too. Real colour pickers only ever emit #rrggbb, so this
        # is not a behaviour change for the UI — it closes the gap for a
        # write path with no picker to constrain it.
        if v is not None and not _HEX_COLOR_RE.match(v):
            raise ValueError("must be a #rrggbb hex colour")
        return v


def field_bounds(name: str) -> tuple[Optional[float], Optional[float]]:
    """(ge, le) declared on a RoomControlState field, or (None, None) if the
    field carries no numeric bound (bool/enum/str fields). Single source of
    truth for the settings-console registry — it reads the SAME Field(ge=,
    le=) constraints this model enforces, so a range can't drift between
    what a human PUT accepts and what the agent is told is legal."""
    ge = le = None
    for constraint in RoomControlState.model_fields[name].metadata:
        if hasattr(constraint, "ge"):
            ge = constraint.ge
        if hasattr(constraint, "le"):
            le = constraint.le
    return ge, le


def field_choices(name: str) -> Optional[list[str]]:
    """Literal[...] choices declared on a RoomControlState field, or None."""
    args = typing.get_args(RoomControlState.model_fields[name].annotation)
    return list(args) if args and all(isinstance(a, str) for a in args) else None


def effective_ambient_color(state: RoomControlState) -> Optional[str]:
    """The colour Ambient should actually be holding right now — the one
    seam every ambient write/verify path (services/ambient_music_gate.py)
    must resolve through, rather than reading ambient_color directly.
    ambient_color_dark wins while display_mode == "dark" AND he's authored
    one; otherwise the normal/hybrid colour applies, same as before this
    field existed. Because ambient_color_dark defaults to None rather than a
    migration-time copy, this also correctly reports "nothing changed" for
    a display_mode flip into/out of "dark" before he's ever picked a dark
    colour — the two are identical by construction until he diverges them."""
    if state.display_mode == "dark" and state.ambient_color_dark is not None:
        return state.ambient_color_dark
    return state.ambient_color


def transition_program_request(room: "RoomControlState", *,
                               on_mark: bool = False) -> Optional[dict]:
    """The room's transition-program settings as the effect write carries
    them to fx/ (fx/effects/transition_program.ProgramSettings.from_request
    reads exactly these keys), or None when programs are switched off.
    on_mark=True is a drop-led cut: the program's payoff lands on its first
    frame instead of being led into the mark."""
    if not room.transition_programs_enabled:
        return None
    return {
        "duration_ms": int(room.transition_program_ms),
        "velocity_blend_ms": int(room.transition_velocity_blend_ms),
        "infall_spin": float(room.transition_infall_spin),
        "eruption_count": int(room.transition_eruption_count),
        "eruption_speed": float(room.transition_eruption_speed),
        "explode_frac": float(room.transition_explode_frac),
        "lensing_pull": float(room.transition_lensing_pull),
        "ignition_turns": float(room.transition_ignition_turns),
        "scatter": float(room.transition_scatter),
        "bands_pieces": int(room.transition_bands_pieces),
        "bands_hold_ms": int(room.transition_bands_hold_ms),
        "unwind": float(room.transition_unwind),
        "burst_px": float(room.transition_burst_px),
        "burst_ms": int(room.transition_burst_ms),
        "land_at": float(room.transition_land_at),
        "graft_ms": int(room.transition_graft_ms),
        "count_hold_ms": int(room.transition_count_hold_ms),
        "match_count": bool(room.transition_match_count),
        "on_mark": bool(on_mark),
    }


def scene_transition_ms(state: RoomControlState, intensity: float) -> int:
    """Linear interpolation between the gentle (intensity 0.0) and hard
    (intensity 1.0) crossfade bounds — same shape as scene_response.
    _intensity_scaled_ramp_ms, duplicated rather than imported to avoid a
    room_controls -> scene_response import (scene_response already reaches
    into room-level state indirectly via the engine singleton; this module
    stays a leaf). Clamped so an out-of-[0,1] intensity (shouldn't happen —
    SpectraTrigger.action.intensity is itself bounded — but a caller
    computing render_intensity could theoretically drift) never
    extrapolates past either bound."""
    frac = max(0.0, min(1.0, intensity))
    return int(round(state.scene_transition_ms_gentle
                     + (state.scene_transition_ms_hard
                        - state.scene_transition_ms_gentle) * frac))


def resolve_authored_bg_color(bg_color: str, display_mode: str,
                              light_bg_color: str) -> str:
    """A scene/colour-set entry's authored background is DATA, not the
    room's own Light background — but Light paints its forced background
    ONCE (dark_light.py's reconcile write) and never re-asserts it, while
    every later scene fire re-writes its own colour-set background on top.
    30 entries across 22 of his colour sets author literal #000000, which
    in overwrite mode clears whatever Light just painted, and it never
    comes back (his report: effects "start with a background color
    appropriately and then go dark"). His ruling (option three): in
    "light" mode only, an authored #000000 becomes the room's own Light
    colour instead of literal black. "default"/"dark": unchanged — an
    authored black keeps clearing a virtual's background exactly as it
    always has (the same black is what stops a PRIOR write's colour from
    bleeding into the next fire — see docs/agents/spectra-engine-core.md's "An authored black
    bg_color on a colour set is LOAD-BEARING in Hybrid mode" entry).

    A pure function, deliberately — every caller resolves display_mode/
    light_bg_color itself (fire_scene, ResponseEngine._room_controls(),
    DriftConductor._room_controls()) and passes plain values in here.
    This module MUST stay a leaf its callers can import at any scope
    (see this module's own "room_controls -> scene_response" note above)
    — the 2026-08-20 light-mode-fix crash (docs/agents/spectra-engine-core.md) was two independent
    constructors each binding a `room_controls` name of their own that
    then shadowed the OTHER meaning of the same name; the fix there is to
    never touch this module eagerly, not anything about this function."""
    if display_mode == "light" and bg_color == "#000000":
        return light_bg_color
    return bg_color


def apply_brightness(params: dict, multiplier: float) -> dict:
    """Scale brightness/background_brightness IN a params dict by the room
    multiplier, if present — the uniform write-seam scaling. Never mutates
    the input; returns it unchanged (same object) when neither key is
    present or the multiplier is a no-op (1.0), so callers can skip a copy
    on the common case."""
    if multiplier == 1.0:
        return params
    out = None
    for key in ("brightness", "background_brightness"):
        if key in params and isinstance(params[key], (int, float)):
            if out is None:
                out = dict(params)
            out[key] = max(0.0, min(1.0, params[key] * multiplier))
    return out if out is not None else params


def load_room_controls() -> RoomControlState:
    path = config.ROOM_CONTROLS_FILE
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return RoomControlState()
        # One-way migration from the retired midsong_triggers_enabled bool
        # (pre this settings model) — True mapped to "full" (the closest
        # match to its actual pre-existing behaviour: generated triggers on,
        # and authored triggers/flares always fired regardless of the old
        # switch), False to "transitions" (the owner had deliberately dialed
        # generated triggers off, so the pure baseline is the most faithful
        # read of that intent).
        if "scene_change_mode" not in raw and "midsong_triggers_enabled" in raw:
            raw["scene_change_mode"] = ("full" if raw.pop("midsong_triggers_enabled")
                                        else "transitions")
        else:
            raw.pop("midsong_triggers_enabled", None)
        # One-way migration from the three-setting ambient_mode
        # ("off"/"always"/"auto", 2026-08-15 to 2026-08-30) back to the
        # binary toggle plus its own separate music-pause switch — his
        # ruling, see the module docstring's ambient_enabled entry.
        #
        # "always" is the only mode that held the room regardless of
        # playback, so it is the only one that maps to enabled=True.
        # "auto" maps to enabled=False, NOT True: under "auto" the room was
        # held only while confirmed quiet, and its automatic half now lives
        # in ambient_on_music_pause — which he explicitly ordered shipped
        # FALSE ("set it to false for now"), so an "auto" room deploys
        # quiet in both halves rather than silently keeping an automatic
        # behaviour he is trying to stop being surprised by.
        #
        # The presence of "ambient_mode" is what identifies a pre-rework
        # file; such a file cannot carry either new key, so writing both
        # unconditionally here loses nothing. A file WITHOUT "ambient_mode"
        # is already the new shape and is left exactly as it is — note that
        # the key name "ambient_enabled" was also used, very briefly, by
        # §52's own pre-2026-08-15 bool (PR #73, never merged to master
        # under that name) where True meant what became "auto"; a file that
        # old is indistinguishable from a new one by shape alone, so the
        # forward reading wins and the old one is not chased.
        if "ambient_mode" in raw:
            raw["ambient_enabled"] = raw.pop("ambient_mode") == "always"
            raw["ambient_on_music_pause"] = False
        # One-way migration from the retired dark_mode_enabled bool (the
        # original two-state build) to the three-state display_mode — LOAD
        # BEARING, see the module docstring's "THREE-STATE REBUILD" note.
        # true -> "dark" (unchanged meaning). false -> "default", NEVER
        # "light": the old field was named "light" but behaved as legacy's
        # Default (nothing forced), so false->default is what preserves his
        # room's current behaviour exactly. Mapping false->light would
        # silently turn on a forced background nobody asked for.
        if "display_mode" not in raw and "dark_mode_enabled" in raw:
            raw["display_mode"] = "dark" if raw.pop("dark_mode_enabled") else "default"
        else:
            raw.pop("dark_mode_enabled", None)
        # One-way drop of the retired flat transition_max_per_song knob
        # (2026-09-25) — transitions_per_minute replaces it outright, not
        # a converted value: the two are different units (a per-song
        # count vs. a rate) with no faithful conversion between them, so
        # a stored file just falls through to the new field's own
        # default (8/min) the same way any other never-before-seen field
        # would. Never keep both — see the module docstring's own
        # transitions_per_minute entry.
        raw.pop("transition_max_per_song", None)
        # One-way drop of the retired untriggered-song gradient (2026-09-26,
        # the Admiral: the trigger-timed colour journey REPLACES it on songs
        # without his triggers). Nothing to convert: the journey needs no
        # setting, and a manually activated gradient (active_gradient_id)
        # is untouched.
        raw.pop("untriggered_gradient_enabled", None)
        raw.pop("untriggered_gradient_id", None)
        try:
            return RoomControlState(**raw)
        except Exception:
            return RoomControlState()
    return RoomControlState()


def save_room_controls(state: RoomControlState) -> None:
    path = config.ROOM_CONTROLS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(json.loads(state.model_dump_json()), fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ═══ THE MERGE: PUT /api/room-controls is a TRUE PARTIAL UPDATE ═══════════
#
# THE DEFECT THIS EXISTS FOR (established live, 2026-08-30): the PUT handler
# bound its request body straight to the full RoomControlState, so a body
# naming ONE field silently reset every field it did not name to that
# field's model default — and save_room_controls persisted the result. Two
# of the owner's own values were confirmed wiped in his real
# storage/spectra/room_controls.json this way: his av_sync_lead_ms
# calibration and his force_scene_scene_id pin.
#
# WHY THE MERGE IS THE FIX AND A PER-KEY PATCH IS NOT: the runtime log
# cannot attribute a PUT to a caller through the reverse-proxy hop
# (services/spectra_proxy.py), so the set of partial callers is
# structurally unknowable — Home Assistant scripts, curl operations,
# anything unenumerated. A per-key patch protects only the callers someone
# thought to enumerate; the merge protects every caller, including the ones
# nobody has written yet. Merge first, always.
#
# THE CONTRACT: only the keys a caller actually SENT are overlaid onto the
# CURRENT stored state; everything else is byte-preserved. The merged
# result is validated through RoomControlState.model_validate exactly as
# the whole-object bind used to be, so a bad value is still a 422 and
# nothing partially-valid is ever stored. A full-body PUT (the web UI's
# own shape, spectra/web/src/queries.ts useSaveRoomControls) overlays every
# key and is therefore byte-identical to the old behaviour.
#
# An unknown key is ignored, the same as before (the model's default
# extra="ignore"); the reconcilers still receive (previous, merged) exactly
# as they did, so their "did this actually change" detection still compares
# against the TRUE previous state.

#: The retired three-value ambient_mode ("off"/"always"/"auto", live from
#: 2026-08-15 to 2026-08-30) accepted as a COMPATIBILITY ALIAS on the PUT
#: path only — mapped onto the binary pair before validation, never stored.
#:
#: Note where this deliberately differs from load_room_controls's own
#: disk migration above: that migration forces ambient_on_music_pause False
#: for "auto" too, a ONE-TIME owner ruling about his STORED state ("set it
#: to false for now") — a statement about the file he already had, not
#: about what a caller explicitly asks for now. Here, "auto" IS the
#: music-pause behaviour: a caller sending it is asking for that behaviour
#: by name, so it maps to it.
#:
#: Each value maps ONLY the fields it actually names, so an alias never
#: writes a field the caller didn't ask about — the same discipline as the
#: merge itself.
AMBIENT_MODE_ALIAS: dict[str, dict[str, bool]] = {
    "always": {"ambient_enabled": True},
    "off": {"ambient_enabled": False},
    "auto": {"ambient_enabled": False, "ambient_on_music_pause": True},
}


class RoomControlsPatchError(ValueError):
    """A partial body that cannot be turned into a valid RoomControlState —
    raised for a non-object body, an unusable ambient_mode alias value, or a
    merged result the model rejects. The PUT handler turns this into a 422,
    the same status the whole-object bind used to return for a bad body."""


def resolve_ambient_mode_alias(patch: dict) -> tuple[dict, Optional[dict]]:
    """Translate a legacy `ambient_mode` key in an incoming PUT body onto
    the binary pair, returning (patch_without_alias, note_or_None).

    NEW KEY WINS on a conflict: a body carrying both `ambient_mode` and one
    of the new keys keeps the new key's value for that field and the note
    names what was ignored — a caller speaking both dialects in one breath
    is told which one was heard, never silently resolved.

    The alias is a PUT-path translation only; `ambient_mode` itself is
    never stored (RoomControlState has no such field)."""
    if "ambient_mode" not in patch:
        return patch, None
    patch = dict(patch)
    value = patch.pop("ambient_mode")
    mapped = AMBIENT_MODE_ALIAS.get(value if isinstance(value, str) else "")
    if mapped is None:
        raise RoomControlsPatchError(
            f"ambient_mode must be one of {sorted(AMBIENT_MODE_ALIAS)}, got {value!r}")
    overridden = sorted(k for k in mapped if k in patch)
    applied = {k: v for k, v in mapped.items() if k not in patch}
    patch.update(applied)
    note: dict = {"received": value, "applied": applied}
    if overridden:
        note["conflict"] = ("body carried both ambient_mode and "
                            + ", ".join(overridden)
                            + " — the new key wins")
        note["ignored_from_alias"] = overridden
    return patch, note


def merge_room_controls(previous: RoomControlState, body: object
                        ) -> tuple[RoomControlState, Optional[dict]]:
    """Overlay ONLY the keys `body` actually carries onto `previous` and
    validate the result — the whole partial-update contract, in one place
    so the PUT handler and any future writer share it. Returns
    (merged_state, ambient_mode_alias_note).

    Raises RoomControlsPatchError for anything the model would reject."""
    if not isinstance(body, dict):
        raise RoomControlsPatchError("body must be a JSON object")
    patch, alias_note = resolve_ambient_mode_alias(body)
    merged = {**previous.model_dump(), **patch}
    try:
        state = RoomControlState.model_validate(merged)
    except Exception as exc:
        raise RoomControlsPatchError(str(exc)) from exc
    return state, alias_note


async def reconcile_ambient_if_changed(previous: RoomControlState,
                                       new_state: RoomControlState,
                                       *, snap: bool = False) -> Optional[dict]:
    """The ambient-takeover half of a room-controls save, factored out so
    both the human PUT /api/room-controls handler (spectra/api/
    room_controls.py) and the settings-console agent's apply path
    (spectra/services/settings_console.py) drive the SAME reconcile on the
    SAME condition — one write choke point, so the agent can never diverge
    from what a human save does. Returns the ambient_result dict when the
    ambient fields actually changed, else None (no reconnect churn on an
    unrelated field's change).

    DOES NOT WAIT for the room to finish moving (2026-08-30). It STARTS the
    transition and returns the immediate {"status": "turning_on"/
    "turning_off", "intent", "phase"} shape instead — his whole complaint
    ("there is a lag between when i turn it on and when it finishes, so I
    don't know if it has started or not, and I keep accidentally toggling
    it multiple times") begins with this PUT having blocked for the entire
    15-22s sequence. The honest final outcome still reaches him: the gate
    pushes a status broadcast at every start/end/cancel and folds the same
    numbers into GET /api/engine/status's `ambient` key.

    Routes through services.ambient_music_gate rather than calling
    services.ambient directly — the music-pause branch must not freeze the
    room's Hue devices while music is playing (see that module's docstring);
    this is the manual-toggle path that rule has to cover too, not just the
    automatic one. A plain enabled=True is unconditional by design — the
    gate still owns the actual write, this is just the "did anything
    change" gate for whether to bother calling it at all.

    Compares effective_ambient_color (above), not the bare ambient_color
    field, so this one condition also covers: an ambient_color_dark edit
    while dark mode is on, and display_mode itself flipping while ambient
    is holding — both change what's ACTUALLY held even though
    ambient_enabled/ambient_color themselves didn't move. Editing the field
    that ISN'T currently in effect (e.g. the normal colour while dark mode
    is on and a dark colour is already authored) correctly reports no
    change — nothing live needs to move for that edit. Brightness is
    DERIVED from this same resolved hex (services.ambient's
    `_hsv_value_pct` — see the class docstring's ambient_brightness_note
    entry), so a same-hue-different-lightness edit is ALSO a resolved-colour
    change and correctly reaches this same condition.

    Also fires on an ambient_hue_group_ids edit while ambient is on —
    picking a different Hue area (or adding/dropping one) while Ambient is
    already engaged must reconcile immediately (release the deselected
    group, hold the newly-selected one), not wait for a colour/toggle edit
    that happens to touch this same PUT. Compared as sets so a reordered
    (but otherwise identical) list doesn't trigger a no-op reconcile.

    ambient_on_music_pause is its own trigger: turning it on while the room
    is quiet must engage the hold on that press, not on the next bridge
    broadcast."""
    changed = (
        previous.ambient_enabled != new_state.ambient_enabled
        or previous.ambient_on_music_pause != new_state.ambient_on_music_pause
        or (new_state.ambient_enabled and (
            effective_ambient_color(previous) != effective_ambient_color(new_state)
            or set(previous.ambient_hue_group_ids) != set(new_state.ambient_hue_group_ids)
        ))
    )
    if not changed:
        return None
    from spectra.services import ambient_music_gate
    if snap:
        # A Light Show Ambient action authored "snap": ramps dropped on this
        # press. Passed only when asked, so every existing caller (and every
        # test double of reconcile_now) keeps the exact old call shape.
        return await ambient_music_gate.reconcile_now(wait=False, snap=True)
    return await ambient_music_gate.reconcile_now(wait=False)


def push_background_fade(state: Optional[RoomControlState] = None) -> float:
    """Hand the room's background_fade_s to the render layer
    (fx/background_fade.py — fx/ may not import spectra/, so it is pushed,
    never pulled). Called on every room-controls save and when the live
    stack comes up. Never raises."""
    try:
        from spectra.engine_port import light_engine
        from spectra.engine_port import messages as port
        st = state if state is not None else load_room_controls()
        light_engine().apply_now(port.SetBackgroundFade(
            max(0.0, float(st.background_fade_s))))
        return light_engine().background_fade_s()
    except Exception:                                   # noqa: BLE001
        logging.getLogger(__name__).exception(
            "room controls: background fade not pushed to the render layer")
        return 0.0


async def reconcile_dark_light_if_changed(previous: RoomControlState,
                                          new_state: RoomControlState,
                                          *, fade_s: Optional[float] = None
                                          ) -> Optional[dict]:
    """The dark_lock/light-bg-sync half of a room-controls save — same
    one-choke-point shape as reconcile_ambient_if_changed above, so a human
    PUT and the settings-console agent's apply path can never diverge. Also
    re-reconciles on a shield-list edit while already dark OR light (mirrors
    legacy's services/display_mode.resync(), called when display_shield_*
    settings change) — a newly (un)shielded virtual should react
    immediately, not wait for the next full toggle. A light-bg colour/
    brightness edit while already in "light" is likewise a live-effecting
    change (Light is a forced, unconditional write — the whole point is
    that it's watchable the instant it's edited, not just on entry).
    Returns None (no live effect, nothing to report) when nothing here
    changed."""
    changed = (
        previous.display_mode != new_state.display_mode
        or (new_state.display_mode in ("dark", "light") and (
            previous.dark_light_shield_categories != new_state.dark_light_shield_categories
            or previous.dark_light_shield_virtuals != new_state.dark_light_shield_virtuals))
        or (new_state.display_mode == "light" and (
            previous.display_light_bg_color != new_state.display_light_bg_color
            or previous.display_light_bg_brightness != new_state.display_light_bg_brightness))
    )
    if not changed:
        return None
    from spectra.services import dark_light
    if fade_s is not None:
        # A Light Show Display-mode step's own fade length. Passed only when
        # one was authored, so every existing caller (and every test double
        # of dark_light.reconcile) keeps the exact old call shape.
        return await dark_light.reconcile(new_state.display_mode,
                                          new_state.dark_light_shield_categories,
                                          new_state.dark_light_shield_virtuals,
                                          new_state.display_light_bg_color,
                                          new_state.display_light_bg_brightness,
                                          fade_s=fade_s)
    return await dark_light.reconcile(new_state.display_mode,
                                      new_state.dark_light_shield_categories,
                                      new_state.dark_light_shield_virtuals,
                                      new_state.display_light_bg_color,
                                      new_state.display_light_bg_brightness)


async def reconcile_force_scene_if_changed(previous: RoomControlState,
                                            new_state: RoomControlState) -> Optional[dict]:
    """Force Scene's ACTIVE half of a room-controls save — same
    one-choke-point PUT-triggered shape as reconcile_ambient_if_changed/
    reconcile_dark_light_if_changed above. See the module docstring's
    "FORCE SCENE IS PASSIVE BY CONSTRUCTION" entry for why this exists:
    fire_scene_by_id's redirect only fires on a pick something else was
    already about to make, and enabling the pin also defers the
    sequencer — so a song with no triggers never gave the redirect an
    occasion to run. This fires the pinned scene directly, right here,
    the instant the pin's OWN edit is what changed.

    Fires only on: force_scene_enabled flipping False -> True, or
    force_scene_scene_id changing while already enabled. Re-saving an
    unrelated field while an already-enabled, unchanged pin stays put
    must NOT re-fire — same "only on an actual edit" discipline as the
    other two reconciles, and the same reason a scene shouldn't jump
    every time he nudges the brightness slider.

    Always returns a dict naming what happened — fired, or skipped/error
    with a stated reason — never None-on-refusal the way "nothing to
    reconcile" is signalled elsewhere, because a Force Scene edit is
    always an explicit act that deserves a visible outcome; None here
    means only "this edit wasn't a pin change at all."""
    became_enabled = new_state.force_scene_enabled and not previous.force_scene_enabled
    repinned_while_enabled = (
        new_state.force_scene_enabled and previous.force_scene_enabled
        and new_state.force_scene_scene_id != previous.force_scene_scene_id
    )
    if not (became_enabled or repinned_while_enabled):
        return None
    if not new_state.force_scene_scene_id:
        return {"status": "skipped", "reason": "no scene pinned"}
    from spectra.services import scene_store
    scene = scene_store.get_by_id(new_state.force_scene_scene_id)
    if scene is None:
        return {"status": "skipped", "reason": "pinned scene not found"}
    from spectra.services.engine import bridge
    from spectra.services.scene_sequencer import fire_scene_by_id
    intensity = bridge.intensity(look_ahead=True)
    if intensity is None:
        intensity = 0.5
    try:
        fire_result = await fire_scene_by_id(new_state.force_scene_scene_id,
                                             intensity=intensity)
    except Exception as exc:
        return {"status": "error", "reason": str(exc)}
    if fire_result.get("skipped"):
        return {"status": "skipped", "reason": fire_result["skipped"],
                "scene_id": new_state.force_scene_scene_id,
                "scene_name": fire_result.get("scene_name")}
    result = {"status": "fired", "scene_id": new_state.force_scene_scene_id,
              "scene_name": scene.name}
    if fire_result.get("overrode_disabled"):
        # The pin landed on a scene marked SceneV2.disabled — contradictory
        # input from him (he disabled it, then pinned it anyway), so the
        # pin is honoured (he pressed it, he means it) but the override is
        # NAMED rather than silently applied, same "always state a reason"
        # discipline as the skipped/error branches above.
        result["overrode_disabled"] = True
    if fire_result.get("overrode_dwell"):
        # Same pattern, dwell's own gate (spectra/services/dwell.py,
        # 2026-08-20): the currently-active scene hadn't cleared its own
        # minimum hold yet, but the pin fires anyway — named, not silent.
        result["overrode_dwell"] = True
    return result


async def reconcile_force_color_if_changed(previous: RoomControlState,
                                           new_state: RoomControlState) -> Optional[dict]:
    """Force Colour's ACTIVE half of a room-controls save — the exact
    reconcile_force_scene_if_changed shape one axis over (read that
    function first; this one deliberately mirrors it rather than inventing
    a second convention). See spectra/services/force_color.py's module
    docstring for the feature itself.

    THE PASSIVE-REDIRECT TRAP IS DOCUMENTED, SO IT IS NOT REPEATED HERE:
    every gate force_color installs is a redirect on a choice something
    else was already about to make. Enabling the pin while a quiet song
    plays — no triggers, no flares, the journey held — would leave the
    room wearing whatever it already wore, and the switch would look dead
    exactly the way Force Scene did in 2026-08-18. So the pin is APPLIED
    right here, immediately, the instant its own edit is what changed.

    Fires only on: force_color_enabled flipping False -> True, or
    force_color_target_id changing while already enabled. Re-saving an
    unrelated field (a brightness nudge) while an already-enabled,
    unchanged pin stays put must NOT re-apply — a re-apply would advance a
    pinned GROUP's rotation cursor, rolling his colours on an edit that
    had nothing to do with colour.

    RELEASE (True -> False) intentionally does nothing live: the room keeps
    the colours it is wearing and the next automatic change picks normally
    again — the same "never yank a live palette mid-paint" rule
    scene_compiler.room_active_set states for a disabled set.

    Always returns a dict naming what happened — applied, or skipped/error
    with a stated reason — never a silent no-op; None means only "this
    edit wasn't a pin change at all"."""
    became_enabled = new_state.force_color_enabled and not previous.force_color_enabled
    repinned_while_enabled = (
        new_state.force_color_enabled and previous.force_color_enabled
        and new_state.force_color_target_id != previous.force_color_target_id
    )
    if not (became_enabled or repinned_while_enabled):
        return None
    if not new_state.force_color_target_id:
        return {"status": "skipped", "reason": "no colour set pinned"}
    from spectra.services import color_sets, force_color
    referenced = color_sets.get_by_id(new_state.force_color_target_id)
    if referenced is None:
        return {"status": "skipped", "reason": "pinned colour set not found",
                "target_id": new_state.force_color_target_id}
    # HOUSE LIGHTING (owner ask 2026-10-05: "house modes must ignore Force
    # Colour and use their own colour sets") — checked BEFORE
    # force_color.pinned_card() below, so a pinned GROUP's rotation cursor
    # is never advanced for an apply that is about to be skipped.
    from spectra.services import house
    if house.journey_override() is not None:
        return {"status": "skipped",
                "reason": "a house mode owns the room's colour while it rests",
                "target_id": new_state.force_color_target_id,
                "target_name": referenced.name}
    # Resolved with the NEW state passed explicitly — the save has landed
    # on disk by the time the PUT handler calls this, but passing it keeps
    # the resolution honest against the state being reconciled rather than
    # whatever a re-read returns.
    card = force_color.pinned_card(new_state)
    if card is None:
        return {"status": "skipped",
                "reason": ("pinned colour group has no usable member "
                           "(empty, or every member disabled)"),
                "target_id": new_state.force_color_target_id,
                "target_name": referenced.name}
    from spectra.services import engine
    try:
        applied = await engine.conductor.apply_set_directly(card)
    except Exception as exc:
        return {"status": "error", "reason": str(exc),
                "target_id": new_state.force_color_target_id,
                "target_name": referenced.name}
    result = {"status": "applied",
              "target_id": new_state.force_color_target_id,
              "target_name": referenced.name,
              "target_kind": referenced.kind,
              "applied_set_id": applied.get("applied"),
              "applied_set_name": applied.get("set_name"),
              "virtuals": applied.get("virtuals")}
    if getattr(referenced, "disabled", False) or getattr(card, "disabled", False):
        # Same contradiction shape as Force Scene pinning a disabled scene
        # (and POST /room-color/apply applying a disabled card): he marked
        # it disabled, then pinned it anyway. The pin wins — he pressed it,
        # he means it — but the override is NAMED, never silent.
        result["overrode_disabled"] = True
    return result


#: The four fields the top bar's lock icons read (RoomControlsBar.tsx).
#: Compared directly against `previous`/`state` below rather than keyed off
#: reconcile_force_scene_if_changed/reconcile_force_color_if_changed's own
#: return value — both of those intentionally return None on a release
#: (True -> False, see each docstring's own "RELEASE... intentionally does
#: nothing live"), which is exactly the edit this broadcast must not miss.
FORCE_STATE_FIELDS = ("force_scene_enabled", "force_scene_scene_id",
                     "force_color_enabled", "force_color_target_id")


async def apply_patch(body: object, *, ambient_snap: bool = False,
                      display_fade_s: Optional[float] = None) -> dict:
    """THE ONE ROOM-CONTROLS WRITER: merge a partial body onto the stored
    state, save it, and run every reconciler a save owes — the body of
    PUT /api/room-controls, factored out so the human handler and the Light
    Show (spectra/services/show_actions.py) are the same write and can never
    diverge on which reconcilers a change runs. Raises RoomControlsPatchError
    on a body that does not validate (the handler maps it to 422).

    A Force Scene/Force Colour edit made HERE — by the human PUT handler,
    by the Light Show, or by Sonic (settings_console.apply_force_scene/
    apply_force_color both call this, never room_controls.save_room_
    controls directly) — is the ONE place all three writers agree a pin
    flipped. The top bar's lock icons (RoomControlsBar.tsx) read
    force_scene_enabled/force_color_enabled from a plain poll-free query
    (useRoomControls), so a browser that didn't make this PUT itself would
    otherwise never hear about the change (found live, 2026-10-08: a Light
    Show step turning Force Colour off left the top bar still showing the
    lock). Broadcasting here, rather than teaching the top bar to poll,
    keeps the fix at the one choke point every real writer already funnels
    through.

    Returns the response dict the PUT handler has always returned:
    {"status": "saved", **state, plus any *_result keys that fired}."""
    previous = load_room_controls()
    state, alias_note = merge_room_controls(previous, body)
    save_room_controls(state)
    response: dict = {"status": "saved", **state.model_dump()}
    if alias_note is not None:
        response["ambient_mode_alias"] = alias_note
    ambient_result = await reconcile_ambient_if_changed(previous, state,
                                                        snap=ambient_snap)
    if ambient_result is not None:
        response["ambient_result"] = ambient_result
    if previous.background_fade_s != state.background_fade_s:
        push_background_fade(state)
    if display_fade_s is not None:
        dark_light_result = await reconcile_dark_light_if_changed(
            previous, state, fade_s=display_fade_s)
    else:
        dark_light_result = await reconcile_dark_light_if_changed(previous, state)
    if dark_light_result is not None:
        response["dark_light_result"] = dark_light_result
    force_scene_result = await reconcile_force_scene_if_changed(previous, state)
    if force_scene_result is not None:
        response["force_scene_result"] = force_scene_result
    force_color_result = await reconcile_force_color_if_changed(previous, state)
    if force_color_result is not None:
        response["force_color_result"] = force_color_result
    if any(getattr(previous, f) != getattr(state, f) for f in FORCE_STATE_FIELDS):
        from spectra.services.ws import ws_manager
        await ws_manager.broadcast({
            "type": "room_controls_force",
            "force_scene_enabled": state.force_scene_enabled,
            "force_scene_scene_id": state.force_scene_scene_id,
            "force_color_enabled": state.force_color_enabled,
            "force_color_target_id": state.force_color_target_id,
        })
    # THE A/V LEAD APPLY RE-BASES THE KNOWN BUFFER's reference (spectra/
    # services/known_buffer.py). That measurement was taken with the buffer
    # AS IT STOOD, so it already absorbed whatever the buffer was at that
    # moment; leaving the old reference in place would make the next
    # compensation count the same milliseconds twice. Imported locally:
    # this module must stay a leaf its callers can import at any scope.
    # Never touches av_sync_lead_ms — this reads that it changed and
    # re-anchors its OWN delta.
    if previous.av_sync_lead_ms != state.av_sync_lead_ms:
        from spectra.services import known_buffer
        response["known_buffer_reference_ms"] = known_buffer.rebase_reference()
    return response


# ── THE WORD SHAPE TIMING (Word Shapes plan W0.3, section 2.4) ──────────────

# Energy at or above this forms as fast as the room allows. lyric_events'
# own constant, re-read rather than re-typed, so the word-colour transition
# and the word-shape form pace off ONE number.
def _fast_at_energy() -> float:
    from spectra.services.lyric_events import FAST_AT_ENERGY
    return FAST_AT_ENERGY


def word_shape_timing(energy: float, phrase_ms: float,
                      settings: RoomControlState,
                      effect_types=None) -> tuple[float, float, float]:
    """One sung word's (form_s, hold_s, release_s) — the ONE rule, so the
    Test Bed, the planner, the fire path and the preview can never disagree
    about how long a shape takes (the Admiral's Q4 A, 2026-11-15):

      form     linear from `word_shape_form_slow_s` at Energy 0 to
               `word_shape_form_fast_s` at FAST_AT_ENERGY (0.75) and above,
               then floored at the per-effect minimum
               (fx.device_model.word_shape_form_min_s — see that accessor's
               docstring for which half of the plan-time/fire-time split
               each number comes from). This IS the lead: the band fires
               `form_s` early so the shape completes ON the word.
      hold     the sung phrase's own length, clamped to
               [`word_shape_hold_min_s`, `word_shape_hold_max_s`], then
               MULTIPLIED by the per-effect hold stretch
               (fx.device_model.word_shape_hold_x — STAR and the Black
               Hole hold x1.5 since his room verdict of 2026-11-17, so
               their hold runs 1.2-3.0 s where every other effect's runs
               0.8-2.0 s. Fireworks was a third until row W5.6, his second
               verdict: "It also holds too long"). The stretch is applied AFTER the
               clamp on purpose: the maximum is meant to stretch with it,
               or his "half again as long" would be silently cut back to
               2.0 s on exactly the long phrases he was watching. With no
               effect types given the stretch is 1.0, NOT the global
               maximum — see that accessor's docstring for why the hold's
               no-room fallback is the opposite of the form floor's.
      release  `word_shape_release_ratio` x the form (the FORM, so the
               stretch does not reach it).

    Pure: every number comes from `settings` or the arguments, nothing is
    read off disk. An inverted pair (fast slower than slow, min above max)
    is honoured as written rather than silently re-ordered — both are his
    to set, and a surprise reorder would hide a typo instead of showing
    it — except that the clamp itself can't invert, so the max wins when
    they cross."""
    from fx import device_model
    e = max(0.0, min(1.0, float(energy)))
    fast_at = _fast_at_energy()
    slow, fast = float(settings.word_shape_form_slow_s), float(settings.word_shape_form_fast_s)
    frac = 1.0 if fast_at <= 0 else min(1.0, e / fast_at)
    form_s = slow + (fast - slow) * frac
    form_s = max(form_s, device_model.word_shape_form_min_s(effect_types))
    lo, hi = float(settings.word_shape_hold_min_s), float(settings.word_shape_hold_max_s)
    hold_s = max(0.0, float(phrase_ms or 0.0)) / 1000.0
    hold_s = min(max(hold_s, lo), hi) if hi >= lo else hi
    hold_s *= device_model.word_shape_hold_x(effect_types)
    release_s = max(0.0, form_s * float(settings.word_shape_release_ratio))
    return (round(form_s, 4), round(hold_s, 4), round(release_s, 4))
