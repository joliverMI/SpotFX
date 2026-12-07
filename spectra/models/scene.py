"""SPECTRA scene model — the SceneV2 port, grown per the accepted
editor/drift design (data/spectra-editor-drift-design/report.md §2.2, as
amended by decision-review-answers.md).

A scene = INITIAL CONDITIONS (every value fixed, ⚡-mapped, or 🎲-rolled)
plus DECLARED MECHANISMS:
  effect_steps — intensity-conditional EFFECT SELECTION (decision:
               star-fold-entry-growth): a device entry may resolve to a
               DIFFERENT EFFECT at different fire intensities — threshold
               steps mirroring the steps-binding shape, each step carrying
               its OWN effect + param set. Selection happens ONCE, at
               fire/compile time (never a blend, never a mid-hold switch);
               an empty list is the single-effect form and the plain
               default, so every existing scene loads unchanged.
  drift      — per-param creep/follow declarations (named profile with an
               inline one-off escape hatch, decision-4 pattern)
  flare_kinds — NAMED FLARE KINDS (the owner's item-8 shape, judged and
               accepted): each kind is one of ten types —
                 drift_jump  jumps the drift: the colour-set jump through
                             the shipped selector, or a 🎲 re-roll for shape
                 momentary   a parameter spike that RETURNS to where it was
                 permanent   the parameter lands and BECOMES the new
                             baseline drift carries from
                 color_rotate the foreground colour's hue spikes by an
                             intensity-scaled rotation and RETURNS to the
                             exact original — see FlareKind's own docstring
                 firework_burst an intensity-scaled count of payoff rockets
                             explode NOW on every live fireworks effect —
                             see FlareKind's own docstring
                 blob_rush   12 blobs appear at once, evenly spread, on
                             every live Black Hole, past its density cap —
                             see FlareKind's own docstring
                 pulse_flash the Singles' Pulse light jumps in brightness
                             and fades back in ~180 ms
                 pulse_flip  the Singles' Pulse colour turns 180° at once and
                             swings back round the wheel over 0.75 beat
                 big_fish    one really large fish crosses every live Fish
                             panel behind the others, its speed and
                             contrasting colour set by the intensity
                 sauron_surge every live Sauron eye's flames erupt toward
                             the crystal's edge and burn back in ~0.55 s
                 word_shape  a sung word's SHAPE forms, holds and releases
                             on every live effect that knows shapes — only
                             ever fired by a sung word, through the "word"
                             response class below (Word Shapes plan W0.3)
               Any kind may carry a min_intensity: it fires only ABOVE it
               (pulse_flip defaults to 0.4) — see FlareKind's own docstring.
               A momentary/permanent kind's params are ParamTarget
               expressions (absolute / offset-from-baseline / random-in-
               range — see ParamTarget); INTENSITY-DRIVEN strength is the
               band's own scale factor, orthogonal to the target mode.
               momentary also carries an optional hold_ms (CHOSEN HOLD
               before release; None = the fixed PULSE_HOLD_S default) —
               see scene_response.py.
  responses  — the five event classes (flare/charge/lull/drop/word), each
               an intensity-banded ResponseSpec whose bands SELECT AND SCALE
               the named kinds: band.kinds maps kind name → scale factor
               multiplying that kind's strength in that range. "word" is the
               Words section (Word Shapes plan W0.3, the Admiral's Q2 A: "a
               fifth response section, Words, with its own Energy bands and
               lanes"): ONLY a sung word fires it — no trigger may name it
               (models/trigger.py's FireResponseAction refuses it), and it
               never enters the charge/lull/drop phase machinery
               (scene_response.PHASE_RAMP_MS has no "word" key)
  color_journey — the room owns ONE continuous colour journey BY DEFAULT;
               a scene may OVERRIDE it outright as a first-class capability
               (owner's color-drift-scope answer). Transition semantics
               into/out of an override live in services/color_journey.py.

Loader-compatible with spot-effects' storage/scenes_v2.json: every current
value is a plain scalar and scalars remain legal everywhere; a legacy
`flare_bands` key becomes responses["flare"].bands on load. COMPATIBILITY
(binding): everything already authored — flare_bands, per-band param_patch
and gain envelopes, per-class reroll_dice / color_set_jump — loads
UNCHANGED as auto-named kinds (`_migrate_flare_kinds`); the engine executes
kinds ONLY. The S2 evolution engine consumes the declarations; S1 stores,
edits, resolves (test-fire) and dry-run compiles them.

Executable spec: scripts/check_spectra.py
"""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from spectra.models.binding import ValueBinding
from spectra.models.sequencer import CurvePoint, _validate_sorted_x

SceneParamScalar = bool | int | float | str
SceneParamValue = SceneParamScalar | ValueBinding

# THE RESPONSE CLASSES. "word" is the Words section (Word Shapes plan W0.3,
# 2026-11-15 — the Admiral's Q2 A): an ordinary ResponseSpec (bands over
# Energy, lanes, kinds) that ONLY a sung word fires. Two deliberate
# asymmetries, both proven by test rather than left to convention:
#   - a trigger can never name it (models/trigger.py's FireResponseAction
#     validator, and spectra/api/engine.py's own test-fire injector leaves
#     it out) — a sung word is the only way in;
#   - the phase machinery never sees it (scene_response.PHASE_RAMP_MS is
#     keyed by class and has no "word" entry), so a Words band arms no
#     charge/lull/drop choreography.
# THE BAND IS THE SWITCH (his Q6 A): a scene with no "word" band changes
# nothing, which is why this widening is byte-identical for his room today.
RESPONSE_CLASSES = ("flare", "charge", "lull", "drop", "word")
ResponseClass = Literal["flare", "charge", "lull", "drop", "word"]
# The four a TRIGGER may fire. Deliberately not RESPONSE_CLASSES: a sung
# word is the only thing that fires the Words section.
TRIGGER_RESPONSE_CLASSES = ("flare", "charge", "lull", "drop")


class SceneColorAssignment(BaseModel):
    # "set": active Color Set owns colors at fire time; "fixed": scene pins
    # them. Colour strings are the one un-bindable value on the Initial Set
    # page — palette variation is the colour-set system's job.
    mode:        Literal["set", "fixed"] = "set"
    color_kind:  Optional[Literal["gradient", "solid"]] = None
    color_value: str | None = None   # solid hex or linear-gradient string
    bg_color:    str | None = None
    bg_mode:     Optional[Literal["additive", "overwrite"]] = None


class CurveMapPoint(BaseModel):
    x: float = Field(ge=0.0, le=1.0)   # intensity axis
    y: float                            # parameter value (any range)


class DriftSpec(BaseModel):
    """One drift mechanism — the named-profile body.

    creep: bounded autonomous wander — next target = position + rate·leg,
    reflected ("bounce"), wrapped ("wrap"), or parked at the bound it
    reaches and left there ("hold") at [lo, hi]. lo/hi are also intersected
    against the target param's own registered legal range at drift-conductor
    resolve time (fx.device_model — see drift_conductor._registry_range) so
    a wide or default-ish spec can never wander a parameter past what the
    effect itself declares usable — the class-wide degeneracy floor/ceiling.
    follow: the value tracks the music's energy arc through a drawn
    intensity→value curve (points share the sequencer CurvePoint shape;
    y IS the parameter value here, not a likelihood), gliding over slew_s —
    the resolved target is intersected against the same registered range.
    """
    kind: Literal["creep", "follow"]
    # creep
    rate_per_min: float = 0.0
    lo: float = 0.0
    hi: float = 1.0
    motion: Literal["bounce", "wrap", "hold"] = "bounce"
    # follow — exactly one of curve_ref (named sequencer CurveProfile id) /
    # inline_points may be set; slew_s is the re-assert glide time.
    curve_ref: Optional[str] = None
    inline_points: Optional[list["CurveMapPoint"]] = None
    slew_s: float = Field(default=10.0, gt=0.0)

    @model_validator(mode="after")
    def _validate(self) -> "DriftSpec":
        if self.kind == "creep":
            if self.lo >= self.hi:
                raise ValueError(f"creep bounds need lo < hi (got {self.lo} >= {self.hi})")
        if self.curve_ref is not None and self.inline_points is not None:
            raise ValueError("follow may set curve_ref or inline_points, not both")
        return self


class DriftRef(BaseModel):
    """A scene's drift declaration for one param: a NAMED profile (one edit
    retunes every scene using it — "put Slow Wander on Orbits") or an inline
    one-off. Exactly one must be set."""
    profile: Optional[str] = None       # drift_profiles store id
    inline: Optional[DriftSpec] = None

    @model_validator(mode="after")
    def _one_of(self) -> "DriftRef":
        if (self.profile is None) == (self.inline is None):
            raise ValueError("drift declaration needs exactly one of profile / inline")
        return self


class EffectStep(BaseModel):
    """One rung of an entry's intensity-conditional effect selection: at or
    above `threshold` the entry resolves to THIS effect with THIS param set
    (params may bind, exactly like the base set). Same-effect-different-
    params rungs are a plain ⚡ steps binding's job — effect steps exist to
    change the EFFECT, so every variant's effect_type must be distinct."""
    threshold:   float = Field(gt=0.0, le=1.0)
    effect_type: str
    params:      dict[str, SceneParamValue] = Field(default_factory=dict)


class PreDropLooks(BaseModel):
    """THE PRE-DROP LOOK this entry plays, per kind (predrop plan 3.2; fx/
    effects/pre_drop.py). "auto" = the effect's own recommendation for the
    kind (its `pre_drop_looks` block in config/effect_params.json); a look
    name the effect declares = that look; "same" (the vocal intro only) =
    whatever the spike resolves to, which is how a scene combines the two
    kinds. Read only by an effect in fx.device_model.PRE_DROP_EFFECTS
    (Fireworks and Pulse since predrop step 6, Orbits and Black Hole
    since step 7, the Fish, Star and Sauron since step 8, the strips since
    step 9), resolved at the lull arm (pre_drop.resolve_look), so the told
    `pre_drop_look` is always a concrete name."""
    spike: str = "auto"
    intro: str = "auto"

    @model_validator(mode="after")
    def _shape(self) -> "PreDropLooks":
        if not self.spike or self.spike == "same":
            raise ValueError("the spike's look is \"auto\" or a look name — "
                             "\"same\" belongs to the vocal intro only")
        if not self.intro:
            raise ValueError("the vocal intro's look is \"auto\", \"same\" "
                             "or a look name")
        return self


class SceneDeviceConfig(BaseModel):
    # "all" targets every imported virtual (target stays empty); category
    # targets expand to member virtuals at compile time. Narrower entries
    # override wider ones: all < category < virtual.
    id:          str = Field(default_factory=lambda: str(uuid.uuid4()))
    target_kind: Literal["all", "category", "virtual"] = "category"
    target:      str = ""
    effect_type: str = ""
    params:      dict[str, SceneParamValue] = Field(default_factory=dict)
    # Intensity-conditional effect selection: the plain effect_type/params
    # pair is the entry BELOW the first threshold (and when the fire has no
    # intensity axis — the base is the fallback, mirroring a steps binding);
    # the last step whose threshold <= fire intensity wins, replacing effect
    # AND params wholesale. Resolved once per fire in
    # scene_compiler.resolve_scene; [] = the single-effect form (default).
    effect_steps: list[EffectStep] = Field(default_factory=list)
    color:       SceneColorAssignment = Field(default_factory=SceneColorAssignment)
    brightness:            float | ValueBinding | None = None  # None = leave alone
    background_brightness: float | ValueBinding | None = None
    # param name → drift declaration (creep / follow). The S2 conductor
    # executes these; S1 stores and edits them.
    drift: dict[str, DriftRef] = Field(default_factory=dict)
    # THE PRE-DROP LOOK per kind (PreDropLooks above; predrop plan step 5).
    pre_drop_looks: PreDropLooks = Field(default_factory=PreDropLooks)

    @model_validator(mode="after")
    def _validate_entry(self) -> "SceneDeviceConfig":
        for field in ("brightness", "background_brightness"):
            v = getattr(self, field)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if not 0.0 <= float(v) <= 1.0:
                    raise ValueError(f"{field} must be within [0, 1], got {v}")
        if self.effect_steps:
            # Canonical storage form: ascending thresholds (BindingStep rule).
            self.effect_steps.sort(key=lambda s: s.threshold)
            thresholds = [s.threshold for s in self.effect_steps]
            if len(set(thresholds)) != len(thresholds):
                raise ValueError(
                    f"effect steps need distinct thresholds (got {thresholds})")
            effects = [self.effect_type] + [s.effect_type
                                            for s in self.effect_steps]
            if "" in effects[1:]:
                raise ValueError("an effect step has no effect_type")
            if len(set(effects)) != len(effects):
                raise ValueError(
                    "effect steps must each name a DIFFERENT effect "
                    f"(got {effects}); same-effect variation over intensity "
                    "is a ⚡ steps binding on the param, not an effect step")
        step_params = {p for step in self.effect_steps for p in step.params}
        for pname in self.drift:
            if pname not in self.params and pname not in step_params \
                    and pname not in ("brightness", "background_brightness"):
                raise ValueError(
                    f"drift declared for '{pname}' but no variant of the "
                    "entry sets such a param")
        return self

    def select_variant(self, intensity: Optional[float]) -> tuple[
            str, dict[str, SceneParamValue]]:
        """The (effect_type, params) a fire at this intensity resolves to:
        the last step whose threshold <= intensity wins; below the first
        threshold — or with no intensity axis at all — the base pair is the
        answer (the base IS the fallback, the steps-binding rule)."""
        chosen: Optional[EffectStep] = None
        if intensity is not None:
            for step in self.effect_steps:   # validator keeps these ascending
                if intensity >= step.threshold:
                    chosen = step
        if chosen is None:
            return self.effect_type, self.params
        return chosen.effect_type, chosen.params

    def params_for_effect(self, effect_type: str) -> dict[str, SceneParamValue]:
        """The param set belonging to the variant a past fire selected,
        keyed by the entry's LIVE effect (unambiguous — variants must name
        distinct effects). Engine truth for surges: re-rolls re-resolve the
        selected variant's bindings, never another variant's. An unknown
        effect falls back to the base set (the registry gate then decides
        what actually lands)."""
        for step in self.effect_steps:
            if step.effect_type == effect_type:
                return step.params
        return self.params


class ParamTarget(BaseModel):
    """One param's target expression on a momentary/permanent flare kind —
    the owner's five-ways extension. Five ways to say where a param goes,
    two independent of this type:
      absolute  (default, legacy-compatible) value verbatim — a bare
                number in authored JSON coerces to this shape.
      offset    a signed delta FROM THE CARRIED BASELINE AT FIRE TIME (a
                creep's current wander position, the same truth
                _carried_value already reads for the release) — "star down
                by 1" is offset=-1.0, up is a positive offset. Unresolvable
                (no known baseline) skips the param, same as an unknown
                registry param — a name-broadcast kind never moves blind.
      random    a fresh uniform draw in [lo, hi], rolled ONCE per kind
                execution and broadcast to every landing virtual — the same
                one-declared-value-many-virtuals shape as absolute.
    The other two ways are orthogonal, not modes here: INTENSITY-DRIVEN is
    the band's existing scale factor (moves the resolved declared target to
    baseline + (declared − baseline)·scale — composes with every mode
    above); ABSOLUTE set value is this type's own default mode."""
    mode: Literal["absolute", "offset", "random", "random_other"] = "absolute"
    value:  Optional[float] = None   # absolute
    offset: Optional[float] = None   # offset — signed, up = positive
    lo:     Optional[float] = None   # random / random_other
    hi:     Optional[float] = None   # random / random_other
    # random_other (the star improve plan, 2026-11-12 — his "flares should
    # change the number of edges ... it should change until there is a new
    # scene update or flare"): a fresh uniform INTEGER draw in [lo, hi]
    # that is never the param's current carried value (never the same
    # twice in a row), rolled per landing virtual. For integer params such
    # as radial's `edges`; on a PERMANENT kind the pick carries, so it
    # holds until the next flare or update re-rolls it.

    @model_validator(mode="after")
    def _shape(self) -> "ParamTarget":
        if self.mode == "absolute" and self.value is None:
            raise ValueError("an absolute target needs a value")
        if self.mode == "offset" and self.offset is None:
            raise ValueError("an offset target needs an offset")
        if self.mode in ("random", "random_other"):
            if self.lo is None or self.hi is None:
                raise ValueError(f"a {self.mode} target needs lo and hi")
            if self.lo > self.hi:
                raise ValueError(f"{self.mode} target needs lo ({self.lo}) <= hi ({self.hi})")
            if self.mode == "random_other" and int(self.hi) - int(self.lo) < 1:
                raise ValueError("a random_other target needs at least two "
                                 "integers between lo and hi")
        return self


# A flare kind type's minimum intensity when none is authored (FlareKind.
# min_intensity). His goal 7: the colour flip "only at intensities greater
# than .4".
DEFAULT_MIN_INTENSITY: dict[str, float] = {"pulse_flip": 0.4}


class FlareKind(BaseModel):
    """One NAMED flare kind — a first-class concept the scene declares and
    its bands select. Eleven types, binding semantics:
      drift_jump  jump the drift — jump="color_set" rolls the shipped
                  colour-set selector and JUMPS to the pick; jump="dice"
                  re-rolls the scene's 🎲 bindings (fresh shape). Both
                  CARRY — a drift jump moves the story.
      momentary   params/gain spike and RETURN exactly to the carried
                  baseline (the release honors drift's current position).
      permanent   params/gain land and BECOME the new baseline drift
                  carries from (conductor.on_surge).
      color_rotate  the COLOUR ROTATE-AND-BACK flare (owner ask,
                  2026-08-20 — scripts/add_color_rotate_flares.py has his
                  verbatim spec): rotates the live FOREGROUND colour's hue
                  by an intensity-scaled amount, ramps in to land the full
                  rotation ON the trigger mark, dwells, then fades back to
                  the exact original — a spike-and-return like momentary,
                  but on the colour lane rather than an effect param, and
                  with every one of its four quantities (degrees, ramp,
                  dwell, fade) computed from the fire's own intensity
                  (spectra/services/scene_response.py's color_rotate_*
                  functions) rather than authored — this type carries no
                  jump/params/gain/hold_ms of its own (see _shape below).
      firework_burst  the FIREWORK BURST flare (owner ask, 2026-08-21 —
                  scripts/add_fireworks_burst_flare.py has his verbatim
                  spec): an intensity-scaled count of payoff rockets (3 at
                  intensity 0.0, 6 at 1.0, linear — scene_response.
                  firework_burst_rockets) explodes IMMEDIATELY on every
                  virtual whose live effect is a fireworks effect
                  (fx.device_model.FIREWORK_BURST_EFFECTS), via each
                  effect's own drop-payoff spawn shape (`burst_rockets`,
                  an instant self-resetting config key — never beat_burst,
                  which only launches on the NEXT beat and can't line up
                  with a trigger). Layered ON TOP of the scene's own
                  rockets, never restarting or interrupting them; nothing
                  to release, so no hold/return machinery. Like
                  color_rotate, the count is computed from the fire's own
                  intensity — this type carries no jump/params/gain/
                  hold_ms of its own (see _shape below).
      blob_rush   the BLOB RUSH flare (owner ask, 2026-08-24 —
                  scripts/add_blob_rush_flare.py has his verbatim spec):
                  BLOB_RUSH_BLOBS (12) blobs appear at once, spread
                  fairly evenly around the circle, on every virtual whose
                  live effect is a Black Hole (fx.device_model.
                  BLOB_RUSH_EFFECTS), via the effect's own `blob_rush`
                  key — an instant, self-resetting count, the same shape
                  firework_burst uses. They bypass the effect's max_blobs
                  density cap ("Override any max blob counts for this
                  generation") without disturbing anything already on
                  screen, and they arrive the way that mode's own blobs
                  do: from the hex boundary in infall, from the horizon
                  ring in reverse. A fixed count, not intensity-scaled —
                  his number, stated — so like color_rotate and
                  firework_burst this type carries no jump/params/gain/
                  hold_ms of its own (see _shape below), and like
                  firework_burst there is nothing to release.
      pulse_flash the FLASH flare (single-led-power plan, phase 3 — his goal
                  7: "brightness spikes, that jump in brightness and then
                  quickly fade to normal"): on every virtual whose live
                  effect is Pulse (fx.device_model.PULSE_FLARE_EFFECTS) the
                  light jumps by the effect's own flash_size (0.45, eye
                  scale) x a strength of 0.4 + 0.6 x the fire's intensity,
                  and falls back to a tenth in its flash_ms (180). Spent
                  from the effect's own flash budget (about three
                  full-depth flashes a second), so a run of flares can
                  never strobe. The size and fade are Pulse SETTINGS (tuned
                  with the rest of Pulse on the Initial Set tab), so this
                  type carries no jump/params/gain/hold_ms; nothing
                  carries and nothing releases — the effect decays it.
      pulse_flip  the COLOUR FLIP flare (same plan, goal 7: "a temporary
                  color rotation by 180 for the beat onset and fade out,
                  but only at intensities greater than .4"): Pulse's colour
                  turns its flip_degrees (180) at once, holds for its
                  flip_hold_s (0.5 s default), then swings back over its
                  flip_fade_s (1.0 s default) ROUND THE COLOUR WHEEL (a hue
                  rotation, never a straight line through grey, which a Hue
                  bulb shows as white). min_intensity defaults to 0.4 for
                  this type, so it never fires at or below 0.4. Like
                  pulse_flash: no jump/params/gain/hold_ms, nothing
                  carries, nothing releases.
      big_fish    the BIG FISH flare (2026-10-08, his words: "a really
                  large fish swims directly across the screen, in the
                  background of the others, and at 60% brightness
                  (tuneable). ... The speed it goes at is dependant on
                  intensity. the color should be the 120 to 180 degree
                  rotation of the central color of the scene"): on every
                  virtual whose live effect is Fish (fx.device_model.
                  BIG_FISH_EFFECTS) one big fish crosses the panel behind
                  the ordinary fish, faster at higher intensity, its colour
                  the gradient's centre turned 120 degrees (intensity 0.2
                  or less) to 180 (0.5 or more). Brightness, size and the
                  two crossing times are Fish's own settings
                  (big_fish_brightness/big_fish_size/big_fish_cross_slow_s/
                  big_fish_cross_fast_s), so like pulse_flash this type
                  carries no jump/params/gain/hold_ms; nothing carries and
                  nothing releases — the fish swims off on its own.
      sauron_surge the SAURON SURGE flare (2026-10-10, the Sauron eye plan
                  — his words: "Yes to the flaming surgers on the flares"):
                  on every virtual whose live effect is Sauron
                  (fx.device_model.SAURON_SURGE_EFFECTS) the eye's flames
                  ERUPT toward the crystal's edge (reach x1.6, heat x1.35,
                  ember sky x1.6, scroll x2.5 at a full fire) and burn back
                  over ~0.55 s, the eruption scaled by the fire's intensity.
                  The firework_burst / pulse_flash shape exactly: one
                  instant poke of the effect's own self-resetting `surge`
                  key, no jump/params/gain/hold_ms, nothing carries, nothing
                  releases, no lead (it erupts ON the mark).
      word_shape  the WORD SHAPE kind (Word Shapes plan W0.3, 2026-11-15 —
                  the Admiral: "It would operate like a flare in the scenes
                  panel, just only fire by sung word"): a sung word that
                  reaches a shape writes `fx/effects/word_shape_keys.py`'s
                  six told keys to every virtual whose live effect is in
                  fx.device_model.WORD_SHAPE_EFFECTS (the effects wave 1
                  has wired so far — a Words band writes to no fixture
                  unless one of them is showing), and the effect forms /
                  holds / releases the shape on its OWN clock. The
                  firework_burst shape exactly: one instant jump, no
                  jump/params/gain/hold_ms of its own, nothing carried,
                  nothing released. Its ONE lead is the form time (LEAD
                  family, positive = earlier — the engine fires the band
                  `form_s` early so the shape completes ON the word;
                  docs/SPECTRA_TIMING_CONVENTIONS.md). The five timings are
                  ROOM settings (word_shape_form_slow_s / _form_fast_s /
                  _hold_min_s / _hold_max_s / _release_ratio, Sonic-
                  tellable), so this type carries none of its own.
                  ONLY MEANINGFUL ON A "word" BAND: the model accepts it on
                  a flare/charge/lull/drop band (a drag into the Flares rack
                  must not be a validation error), but it is a NO-OP at fire
                  time — only on_word_shape carries a shape to write — and
                  scene_store.scene_warnings says so on every save.
    min_intensity (any type; None = no gate, except pulse_flip, which
    defaults to 0.4) — the kind fires only when the fire's intensity is
    strictly ABOVE it ("only at intensities greater than .4"). Gated where
    a band's kinds are picked (scene_response.resolve_lane_picks: a kind
    below its minimum leaves its lane's pool for this fire, like a
    disabled one, so a lane-mate fires instead) and again on the list that
    actually runs; the explicit single-kind preview (fire_kind) honours it
    too and says so, since the preview's intensity slider is there to show
    what a fire at that intensity does. The intensity compared is the
    fire's own, before any band scale.
    gain is a brightness-envelope multiplier around the carried baseline;
    params are ParamTarget expressions (absolute/offset/random — see that
    type), name-broadcast to every virtual whose live effect carries the
    param. A band attaches kinds with a scale factor: scale s moves a
    param's RESOLVED target to baseline + (resolved − baseline)·s and an
    envelope to 1 + (gain − 1)·s — ×1 lands the resolved target verbatim,
    ×0 is inert; scale is inert on a dice re-roll (a fresh roll has no
    magnitude) and steers the colour selector's intensity axis on a colour
    jump.
    hold_ms (momentary only; None = PULSE_HOLD_S, today's fixed 250 ms) is
    the CHOSEN HOLD before the release glide starts — the release itself is
    unchanged: it always glides to the baseline AS CARRIED AT RELEASE TIME,
    a creep's wander included (scene_response.flush_releases).
    trigger_offset_ms (owner ask, the flare scrubbing-preview timeline,
    data/timeline-preview-scrub-flares-and-drop-sequences — "help edit
    where the trigger should land with respect to the effect") is an
    AUTHORED reference point, tuned by dragging the preview's trigger-
    alignment marker — the marker's own position IS the offset, no second
    field. HIS SIGN CONVENTION (ruling 2026-08-21,
    data/preview-loops-and-fires-on-the-trigger — corrected a sign
    inversion in the original 2026-08-20 build, caught before any real
    value existed to migrate; every one of his 61 real flare kinds carried
    0 at the time, so nothing of his was flipped): NEGATIVE = fire
    earlier, POSITIVE = fire later. 0 = the animation starts exactly on
    the trigger mark (the default, matching every kind that predates this
    field). Dragging the marker to the RIGHT makes the offset MORE
    NEGATIVE — the animation must start earlier for its own landing point
    to still land on the mark. Concretely: trigger_mark_s = animation_
    anchor_s - trigger_offset_ms/1000 (spectra/services/flare_preview.
    trigger_mark_s — the one function both the scrub ruler's draw and the
    live preview's fire-loop schedule read, so the two can never disagree
    on what a given offset means). NO LONGER DESCRIPTIVE ONLY: the flare
    preview's live hold (spectra/services/flare_preview_hold.py) reads
    this to schedule when it actually fires each loop, landing the
    animation on the trigger mark the same way a real playhead crossing
    would — AND, since 2026-08-21 (his ask: "make the engine read the
    offset and work with the offset like we had in spot FX"), THE REAL
    FIRING PATH READS IT TOO: trigger_engine.tick() relocates a
    fire_response trigger's target by the offset of the band the active
    scene would fire (scene_response.band_trigger_offset_ms — that
    docstring has the multi-kind aggregation rule), composed with the
    automatic lead exactly the way #172 composes the trigger-level
    sibling field (target = timestamp + offset; fire_at = target -
    lead). Dragging the preview's marker therefore retimes his real
    show, not only the preview.

    PER-FLARE TRIGGER MOMENT (2026-09-16, his order: "build the offset
    independence for flares and implement it"): the band-wide relocation
    above is only HALF the story now — a band no longer fires every kind
    atomically. `scene_response.ResponseEngine._execute_band_locked`
    splits the band's attached kinds by `max(0, this kind's offset - the
    band's anchor)`, so a kind whose own offset differs from its
    band-mates fires at ITS OWN moment instead of dragging the whole band
    with it (the legacy MorphLane shape, ported). A band whose kinds all
    share one offset — including every one at the untouched default 0 —
    is unaffected."""
    name: str = Field(min_length=1)
    type: Literal["drift_jump", "momentary", "permanent", "color_rotate",
                  "firework_burst", "blob_rush", "pulse_flash", "pulse_flip",
                  "big_fish", "sauron_surge", "word_shape"]
    jump: Optional[Literal["color_set", "dice"]] = None
    params: dict[str, ParamTarget] = Field(default_factory=dict)
    gain: float = Field(default=1.0, ge=0.0)
    hold_ms: Optional[int] = Field(default=None, ge=0, le=60_000)
    trigger_offset_ms: int = Field(default=0, ge=-60_000, le=60_000)
    min_intensity: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    enabled: bool = True
    """Temporary disable for ONE flare kind (owner ask, 2026-08-27: "disable/
    enable flares" — the same plain, reversible, no-timer shape SceneV2.
    disabled and ColorSetCard.disabled already have, deliberately, so the
    three read as one idea; note the POLARITY is the opposite of those two
    — a kind is `enabled`, a scene/set is `disabled` — because the control
    is a POWER BUTTON, lit green when on). Default True, gained lazily
    (scene_store.save rewrites only the scene it is handed), so nothing in
    his room changed on deploy.

    A disabled kind is dropped from every AUTOMATIC path, each choke point
    checked individually rather than by family (three overlay bypasses were
    once found in exactly this area — AGENTS.md's §86 lesson):
      - resolve_lane_picks: never enters its lane's pool, so it can never
        win a fire-time roll. A lane whose members are ALL disabled fires
        NOTHING from that lane, and says so in the fire record's own
        lane_picks entry (picked=None, all_disabled=True).
      - _execute_band's attached list: dropped before ordering/execution.
      - the forward peeks (band_trigger_offset_ms,
        momentary_switch_would_glide, color_rotate_lead_ms): aggregate over
        ENABLED kinds only — a disabled kind's lead/offset must never steer
        a real fire's timing.
    An EXPLICIT press still works and NAMES the contradiction rather than
    silently succeeding (the Force-Scene / colour-set Preview precedent):
    ResponseEngine.fire_kind and the flare-preview surface both fire a
    disabled kind and report overrode_disabled=True."""

    @model_validator(mode="before")
    @classmethod
    def _coerce_bare_params(cls, data):
        if isinstance(data, dict) and isinstance(data.get("params"), dict):
            data = {**data, "params": {
                k: ({"mode": "absolute", "value": v}
                    if isinstance(v, (int, float)) and not isinstance(v, bool)
                    else v)
                for k, v in data["params"].items()}}
        return data

    def fires_at(self, intensity: float) -> bool:
        """True when a fire at `intensity` is above this kind's minimum
        intensity (always, with no minimum)."""
        return self.min_intensity is None or intensity > self.min_intensity

    @model_validator(mode="after")
    def _shape(self) -> "FlareKind":
        if self.type in DEFAULT_MIN_INTENSITY and self.min_intensity is None:
            self.min_intensity = DEFAULT_MIN_INTENSITY[self.type]
        if self.type in ("pulse_flash", "pulse_flip"):
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is {self.type} — jump belongs on a "
                    f"drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is {self.type} — its size, angle "
                    f"and timing are the Pulse effect's own settings "
                    f"(flash_size/flash_ms, "
                    f"flip_degrees/flip_hold_s/flip_fade_s — see "
                    f"FlareKind's own docstring); params/gain/hold_ms "
                    f"don't apply here and would silently do nothing")
            return self
        if self.type == "drift_jump":
            if self.jump is None:
                raise ValueError(
                    f"drift-jump kind '{self.name}' needs jump=color_set|dice")
            if self.params or self.gain != 1.0:
                raise ValueError(
                    f"drift-jump kind '{self.name}' jumps the drift — params/"
                    f"gain belong on a momentary or permanent kind")
            if self.hold_ms is not None:
                raise ValueError(
                    f"drift-jump kind '{self.name}' never releases — "
                    f"hold_ms belongs on a momentary kind")
        elif self.type == "color_rotate":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is color_rotate — jump belongs on "
                    f"a drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is color_rotate — rotation degrees, "
                    f"ramp-in, dwell, and fade-back all scale from the "
                    f"fire's own intensity (scene_response.color_rotate_* — "
                    f"see FlareKind's own docstring); params/gain/hold_ms "
                    f"don't apply here and would silently do nothing")
        elif self.type == "big_fish":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is big_fish — jump belongs on a "
                    f"drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is big_fish — its brightness, size "
                    f"and speed are the Fish effect's own settings "
                    f"(big_fish_brightness/big_fish_size/"
                    f"big_fish_cross_slow_s/big_fish_cross_fast_s — see "
                    f"FlareKind's own docstring); params/gain/hold_ms "
                    f"don't apply here and would silently do nothing")
        elif self.type == "sauron_surge":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is sauron_surge — jump belongs on a "
                    f"drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is sauron_surge — the eruption is "
                    f"the Sauron effect's own (scaled by the fire's "
                    f"intensity — see FlareKind's own docstring); params/"
                    f"gain/hold_ms don't apply here and would silently do "
                    f"nothing")
        elif self.type == "blob_rush":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is blob_rush — jump belongs on a "
                    f"drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is blob_rush — the blob count is "
                    f"fixed (scene_response.BLOB_RUSH_BLOBS — see "
                    f"FlareKind's own docstring); params/gain/hold_ms "
                    f"don't apply here and would silently do nothing")
        elif self.type == "word_shape":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is word_shape — jump belongs on a "
                    f"drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is word_shape — the shape's form, "
                    f"hold and release are the room's own word_shape_* "
                    f"settings, Energy-paced per word (see FlareKind's own "
                    f"docstring); params/gain/hold_ms don't apply here and "
                    f"would silently do nothing")
        elif self.type == "firework_burst":
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is firework_burst — jump belongs "
                    f"on a drift_jump kind")
            if self.params or self.gain != 1.0 or self.hold_ms is not None:
                raise ValueError(
                    f"kind '{self.name}' is firework_burst — the rocket "
                    f"count scales from the fire's own intensity "
                    f"(scene_response.firework_burst_rockets — see "
                    f"FlareKind's own docstring); params/gain/hold_ms "
                    f"don't apply here and would silently do nothing")
        else:
            if self.jump is not None:
                raise ValueError(
                    f"kind '{self.name}' is {self.type} — jump belongs on a "
                    f"drift_jump kind")
            if not self.params and self.gain == 1.0:
                raise ValueError(
                    f"kind '{self.name}' moves nothing — declare params "
                    f"and/or a gain ≠ 1")
            if self.hold_ms is not None and self.type != "momentary":
                raise ValueError(
                    f"kind '{self.name}' is permanent — it never releases, "
                    f"hold_ms belongs on a momentary kind")
        return self


class FlareBand(BaseModel):
    # One intensity window ([min, max)) that SELECTS AND SCALES the scene's
    # named kinds: kinds maps kind name → scale factor. The legacy fields
    # (curve/gain/param_patch) remain accepted input and are auto-named into
    # kinds on load (_migrate_flare_kinds) — post-validation they are always
    # neutral; the engine executes kinds only.
    #
    # LANES (owner ask, 2026-08-21 — his reversal of the §81-addendum
    # decision that declined this mechanism, driven by the colour-rotate
    # placement problem; his words: "all lanes fire together, but pick one
    # action within each lane... more similar to spotfx... randomly pick one
    # of them by some kind of weighting. For now, just even weights"):
    # kind_lanes maps kind name → lane name. Kinds sharing a lane name form
    # a POOL OF ALTERNATIVES — at fire time the engine picks exactly ONE
    # member per pool (even weights today; scene_response.resolve_lane_picks
    # is the single seam a future per-member weight/curve plugs into — he
    # deferred that himself: "later, we might use curves to handle the
    # weighting") and every lane's pick fires together, the legacy
    # MorphLane/_pick_morph_lanes shape (models/music_event.py,
    # services/trigger_engine.py) ported onto band attachments. A kind
    # ABSENT from this map is its own implicit one-member lane — a pick-one
    # over a pool of one is that one — so the empty default means every
    # pre-lanes band (all 28 of his real bands when this shipped, 25 of
    # them multi-kind) keeps firing ALL of its kinds exactly as before;
    # a pick only ever happens where he deliberately pools two kinds under
    # one lane name. Being a dict keyed by kind name, membership in two
    # lanes at once is structurally impossible, and execution order stays
    # `kinds`' own insertion order (the same-param precedence tie-break is
    # untouched — lanes decide WHO fires, never in what order).
    intensity_min: float = Field(default=0.0, ge=0.0, le=1.0)
    intensity_max: float = Field(default=1.0, ge=0.0, le=1.0)
    curve: Literal["linear", "ease_in", "ease_out", "pulse"] = "linear"
    gain:  float = Field(default=1.0, ge=0.0)
    param_patch: dict[str, float] = Field(default_factory=dict)
    kinds: dict[str, float] = Field(default_factory=dict)
    kind_lanes: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _band_ordered(self) -> "FlareBand":
        if self.intensity_min >= self.intensity_max:
            raise ValueError(
                f"band intensity_min ({self.intensity_min}) must be "
                f"< intensity_max ({self.intensity_max})")
        for name, scale in self.kinds.items():
            if scale < 0.0:
                raise ValueError(
                    f"kind '{name}' scale must be ≥ 0 (got {scale})")
        for name, lane in self.kind_lanes.items():
            if name not in self.kinds:
                raise ValueError(
                    f"kind_lanes entry '{name}' references a kind not "
                    f"attached to this band")
            if not lane or not lane.strip():
                raise ValueError(
                    f"kind '{name}' has an empty lane name — omit the "
                    f"entry for a kind in its own lane")
        return self


class ResponseSpec(BaseModel):
    """One event class's response: bands over the intensity axis, each
    selecting and scaling named kinds (band.kinds). The S2 engine picks the
    band containing the fire intensity and executes its kinds per type.
    reroll_dice / color_set_jump are the LEGACY per-class flags — accepted
    input, auto-named into drift-jump kinds on load; a legacy input missing
    reroll_dice keeps its historical default (True) via the migration, so
    the field default here is the canonical neutral False."""
    bands: list[FlareBand] = Field(default_factory=list)
    reroll_dice: bool = False
    color_set_jump: bool = False

    @model_validator(mode="after")
    def _no_overlap(self) -> "ResponseSpec":
        bands = sorted(self.bands, key=lambda b: b.intensity_min)
        for a, b in zip(bands, bands[1:]):
            if b.intensity_min < a.intensity_max:
                raise ValueError(
                    f"bands overlap: [{a.intensity_min}, {a.intensity_max}) "
                    f"and [{b.intensity_min}, {b.intensity_max})")
        return self


class ColorJourneySpec(BaseModel):
    """A DESTINATION-DRIVEN colour journey: the walk always has a target — a
    destination colour set picked by the shipped selector (curve × genre ×
    wheel-travel) — and travels toward it along the shortest arc; on arrival
    it selects the next destination and sets off again. Never aimless creep.

    degrees_per_min is the REFERENCE pace, and the destination fixes its own
    pace at selection: a destination 90° away travels at exactly this pace,
    nearer ones stroll (down to ×0.5), farther ones hurry (up to ×2.0) —
    services/color_journey.destination_pace. 0 holds the walk (no
    destinations picked). The owner's live room value is 30°/min — that is
    this default; a stored value always carries verbatim. Rainbow or
    achromatic palettes pause the walk (no wheel position — the binding
    exemption)."""
    degrees_per_min: float = 30.0


class SceneColorJourney(BaseModel):
    """The colour-journey field (owner's answer, refined): ROOM-LEVEL journey
    by default — inherit rides the room's walk, pace_factor scaling it
    (0 = hold while this scene shows). OVERRIDE is first-class: the scene's
    own journey replaces the room walk outright while the scene holds.
    Transition semantics (services/color_journey.py): an override takes
    CUSTODY of the room's wheel position, never a fork of it — entering seeds
    the override from the room's current position; leaving hands the position
    back and the room's own pace resumes from wherever the override left it.
    No snap in either direction."""
    mode: Literal["inherit", "override"] = "inherit"
    pace_factor: float = Field(default=1.0, ge=0.0)
    journey: Optional[ColorJourneySpec] = None

    @model_validator(mode="after")
    def _override_shape(self) -> "SceneColorJourney":
        if self.mode == "override" and self.journey is None:
            raise ValueError("override journey needs a journey spec")
        if self.mode == "inherit" and self.journey is not None:
            raise ValueError("inherit journey must not carry a journey spec")
        return self


class PreDropWindow(BaseModel):
    """THE PRE-DROP WINDOW, one per kind (predrop plan 3.2; the Admiral:
    "Each scene will define the minimum and maximum time duration required
    for the pre drop"): a pre-drop of this kind plays on this scene when
    `enabled` and its gap to its drop — the music's gap, pre-drop to drop —
    is within [min_ms, max_ms] (spectra/services/pre_drop_play.py is the
    one rule). Outside it, or off, the lull runs as before and the drop's
    colour change is instant. The two subclasses carry each kind's own
    bounds and defaults (his 350 ms minimum; the vocal intro reaches 4.3 s,
    so its window is wider)."""
    enabled: bool = True
    min_ms: int
    max_ms: int

    @model_validator(mode="after")
    def _ordered(self) -> "PreDropWindow":
        if self.min_ms >= self.max_ms:
            raise ValueError(f"a pre-drop window needs min < max "
                             f"(got {self.min_ms}-{self.max_ms} ms)")
        return self

    def admits(self, gap_ms: int) -> bool:
        return self.enabled and self.min_ms <= int(gap_ms) <= self.max_ms


class PreDropSpikeWindow(PreDropWindow):
    min_ms: int = Field(default=350, ge=250, le=3000)
    max_ms: int = Field(default=2000, ge=250, le=3000)


class PreDropIntroWindow(PreDropWindow):
    min_ms: int = Field(default=350, ge=350, le=4500)
    max_ms: int = Field(default=4000, ge=350, le=4500)


class PhaseChoreography(BaseModel):
    # anchor_frac: crossfade fraction where the payoff lands; the engine
    # fires the switch early by anchor_frac × transition_ms.
    enabled:         bool = False
    transition_ms:   int = Field(default=800, ge=0, le=20000)
    transition_mode: str = "Add"
    anchor_frac:     float = Field(default=0.45, ge=0.0, le=1.0)


# PhaseBlend (the charge/lull OVERRIDE BLEND equivalent) RETIRED 2026-08-20
# (`fm/spectra-lull-ramp-does-not-scale`, Admiral order "fix the lull ramp").
# It was a static, optional per-scene ramp number — a PORTING GAP, not a
# deliberate design choice: legacy dynamically stretched the charge/lull
# ramp to the gap to the next enabled trigger so a build always peaked
# exactly as the next moment hit; this field only ever carried the
# buildable-at-the-time half of that grammar (no forward trigger schedule
# existed yet to compute the gap against). Nobody chose the static number
# as the fix — a per-song trigger schedule (trigger_store) now exists, so
# scene_response._drive_phase computes the real dynamic stretch instead
# (his own spec: ramp to ~90% of the actual gap, hang the remaining ~10%).
# A static per-scene knob was deliberately NOT rebuilt alongside it — his
# own two real lull gaps on one song (6040ms, 900ms) prove a single
# constant can't satisfy both, so handing him a number to hand-tune per
# scene would hand back the exact problem this fix removes.


class CurveAttachment(BaseModel):
    """A pointer to a curve, the same two-way shape SelectorEntry's curve
    half already uses (spectra/models/sequencer.py) minus the parts that
    don't apply to a per-scene minimum dwell (no genre_mult, no the-now-
    retired dwell_weight — this field replaces that role entirely, see
    that module's own docstring). Exactly one of curve_ref (a shared named
    CurveProfile id, spectra/services/sequencer_store.py) / inline_points
    (a one-off, edited the same CurveAttachmentEditor.tsx way a sequencer
    entry's curve is) may be set; both None means "no override" — the
    caller supplies its own default (spectra/services/dwell.py's
    DEFAULT_DWELL_CURVE for SceneV2.dwell_curve), NOT flat 1.0 the way an
    unset SelectorEntry curve resolves — a per-scene minimum dwell must
    still mean something when nothing is authored."""
    curve_ref:     Optional[str] = None
    inline_points: Optional[list[CurvePoint]] = None

    @model_validator(mode="after")
    def _validate(self) -> "CurveAttachment":
        if self.curve_ref is not None and self.inline_points is not None:
            raise ValueError("attachment may set curve_ref or inline_points, not both")
        if self.inline_points is not None:
            _validate_sorted_x(self.inline_points, "inline curve")
        return self


def _as_dict(value) -> dict:
    return value.model_dump() if hasattr(value, "model_dump") else dict(value)


# Admiral order, 2026-10-06 ("reduce the maximum speed of rotation of Star
# by 20 percent"): Radial's `base_rotation` ceiling dropped from 2.0 to
# 1.6 rev/s, and halved again on 2026-11-18 ("slow the star rotation by 50%
# at all speeds", data/star-curve-study/report.md) to 0.8 rev/s — the
# ceiling is 2.0 x ROTATION_SPEED_SCALE and that scale went 0.8 -> 0.4
# (fx/effects/radial.py's own CONFIG_SCHEMA Range is the source
# of truth; config/effect_params.json's registry entry mirrors it for
# Sonic/UI). A stored value authored above the new ceiling would otherwise
# reach fx's `_apply_config(validate=True)`, which DROPS THE WHOLE WRITE on
# a schema mismatch rather than raising or clamping (see AGENTS.md's
# "spin_sign" entry for that mechanism) — silently reverting the whole
# entry's config to the effect's prior/default state, not just this one
# field. Clamped here, on load, instead: scalar values, `ValueBinding`
# map-mode bounds/fallback, `ValueBinding` steps values, and a flare kind's
# absolute/random `ParamTarget` on this param name are all capped at
# RADIAL_BASE_ROTATION_MAX. `offset`-mode ParamTargets are left alone —
# they are a signed delta off a runtime-carried baseline, not a value this
# clamp can evaluate at load time.
RADIAL_BASE_ROTATION_MAX = 0.8
_RADIAL_SPEED_PARAM = "base_rotation"


def _clamp_numeric(value, cap: float):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    return cap if value > cap else value


def _clamp_bound_scalar(value, cap: float):
    """Clamp one param value, whatever shape it's stored in: a plain
    scalar, or a `ValueBinding`-shaped dict (map mode's out_min/
    out_max/fallback, steps mode's per-step values)."""
    if isinstance(value, dict) and value.get("bind") == "signal":
        value = dict(value)
        for field in ("out_min", "out_max", "fallback"):
            if field in value:
                value[field] = _clamp_numeric(value[field], cap)
        steps = value.get("steps")
        if isinstance(steps, list):
            new_steps = []
            for step in steps:
                if isinstance(step, dict):
                    step = dict(step)
                    if "value" in step:
                        step["value"] = _clamp_numeric(step["value"], cap)
                new_steps.append(step)
            value["steps"] = new_steps
        return value
    return _clamp_numeric(value, cap)


def _clamp_param_in_params(params, param_name: str, cap: float):
    if not isinstance(params, dict) or param_name not in params:
        return params
    params = dict(params)
    params[param_name] = _clamp_bound_scalar(params[param_name], cap)
    return params


def _clamp_param_in_devices(data: dict, param_name: str, cap: float) -> dict:
    """Clamp `param_name` on every device entry's params, and every
    effect_steps variant's params, in a raw scene dict — down to `cap`.
    Shared by every per-param load-time clamp below; each caller owns its
    own cap constant and its own reason for needing one."""
    devices = data.get("devices")
    if isinstance(devices, list):
        new_devices = []
        for dev in devices:
            dev = _as_dict(dev) if dev is not None else dev
            if isinstance(dev, dict):
                if "params" in dev:
                    dev = {**dev, "params": _clamp_param_in_params(
                        dev.get("params"), param_name, cap)}
                steps = dev.get("effect_steps")
                if isinstance(steps, list):
                    new_steps = []
                    for step in steps:
                        step = _as_dict(step) if step is not None else step
                        if isinstance(step, dict) and "params" in step:
                            step = {**step, "params": _clamp_param_in_params(
                                step.get("params"), param_name, cap)}
                        new_steps.append(step)
                    dev = {**dev, "effect_steps": new_steps}
            new_devices.append(dev)
        data["devices"] = new_devices
    return data


def _clamp_radial_base_rotation(data: dict) -> dict:
    """Clamp every `base_rotation` value in a raw scene dict — device entry
    params, effect_steps variants, and flare-kind absolute/random
    ParamTargets — down to RADIAL_BASE_ROTATION_MAX. See that constant's
    own comment for why this runs on load instead of relying on fx's own
    schema validation."""
    cap = RADIAL_BASE_ROTATION_MAX
    data = _clamp_param_in_devices(data, _RADIAL_SPEED_PARAM, cap)

    kinds = data.get("flare_kinds")
    if isinstance(kinds, list):
        new_kinds = []
        for kind in kinds:
            kind = _as_dict(kind) if kind is not None else kind
            if isinstance(kind, dict):
                params = kind.get("params")
                if isinstance(params, dict) and _RADIAL_SPEED_PARAM in params:
                    raw_target = params[_RADIAL_SPEED_PARAM]
                    if isinstance(raw_target, dict) or hasattr(
                            raw_target, "model_dump"):
                        new_target = _as_dict(raw_target)
                        for field in ("value", "hi", "lo"):
                            if field in new_target:
                                new_target[field] = _clamp_numeric(
                                    new_target[field], cap)
                    else:
                        new_target = _clamp_numeric(raw_target, cap)
                    kind = {**kind, "params": {
                        **params, _RADIAL_SPEED_PARAM: new_target}}
            new_kinds.append(kind)
        data["flare_kinds"] = new_kinds
    return data


# 2026-12-07 (the Admiral: "they twinkle too often" / "change the code per
# your rec for twinkle rate"): Twinkle's `rate` ceiling dropped from 0.45 to
# 0.1125 (fx/effects/twinkle.py's own RATE_MAX is the source of truth;
# config/effect_params.json's registry entry mirrors it for Sonic/UI) so the
# holiday strip's Standard motion-0.8 hook lands on 0.09 instead of 0.36 — a
# scene-level `rate` override alone did not survive that hook, so the range
# itself moved. Same hazard as RADIAL_BASE_ROTATION_MAX above: a scene
# authored at the old 0.36 would otherwise reach fx's
# `_apply_config(validate=True)` and drop its whole device-entry write on
# load. Clamped here instead. Twinkle carries no flare kinds in any shipped
# scene (`.claude/skills/twinkle-effect`), so unlike radial's clamp this one
# covers only device entry params and effect_steps variants.
TWINKLE_RATE_MAX = 0.1125
_TWINKLE_RATE_PARAM = "rate"


def _clamp_twinkle_rate(data: dict) -> dict:
    """Clamp every `rate` value on a device entry or effect_steps variant in
    a raw scene dict down to TWINKLE_RATE_MAX. See that constant's own
    comment for why this runs on load instead of relying on fx's own schema
    validation."""
    return _clamp_param_in_devices(data, _TWINKLE_RATE_PARAM, TWINKLE_RATE_MAX)


def _migrate_flare_kinds(data: dict) -> dict:
    """AUTO-NAMED KINDS — the binding load-unchanged guarantee: everything
    already authored (per-band param_patch as a permanent kind, per-band
    gain as a momentary kind when curve="pulse" else permanent, per-class
    reroll_dice as a shared "Dice Re-roll" drift-jump, flare-class
    color_set_jump as "Colour Jump") converts to named kinds attached to
    its bands at scale ×1 — exactly the legacy execution. Legacy execution
    fields are then neutralized so exactly ONE execution surface exists.

    A LEGACY input (no "flare_kinds" key) keeps the historical reroll_dice
    default True; a CANONICAL input (key present) treats a missing flag as
    False. color_set_jump on a non-flare class was a legacy no-op and
    neutralizes without a kind. Deterministic and idempotent — a second
    pass converts nothing."""
    responses = data.get("responses")
    if not isinstance(responses, dict) or not responses:
        return data
    legacy = "flare_kinds" not in data
    kinds = [_as_dict(k) for k in (data.get("flare_kinds") or [])]
    by_name = {k.get("name"): k for k in kinds}

    def declare(name: str, body: dict) -> str:
        existing = by_name.get(name)
        if existing is not None:
            same = all(existing.get(f) == body.get(f)
                       for f in ("type", "jump", "params", "gain"))
            if same:
                return name
            n = 2
            while f"{name} ({n})" in by_name:
                n += 1
            name = f"{name} ({n})"
        entry = {"name": name, **body}
        kinds.append(entry)
        by_name[name] = entry
        return name

    new_responses: dict = {}
    for cls, spec in responses.items():
        spec = _as_dict(spec)
        bands = [_as_dict(b) for b in (spec.get("bands") or [])]
        reroll = bool(spec.get("reroll_dice", legacy))
        colour = bool(spec.get("color_set_jump", False)) and cls == "flare"
        dice_name = declare("Dice Re-roll", {
            "type": "drift_jump", "jump": "dice", "params": {}, "gain": 1.0,
        }) if reroll else None
        colour_name = declare("Colour Jump", {
            "type": "drift_jump", "jump": "color_set", "params": {},
            "gain": 1.0,
        }) if colour else None
        out_bands = []
        for band in bands:
            refs = dict(band.get("kinds") or {})
            lo = band.get("intensity_min", 0.0)
            hi = band.get("intensity_max", 1.0)
            patch = dict(band.get("param_patch") or {})
            gain = band.get("gain", 1.0)
            if patch:
                refs.setdefault(declare(
                    f"{cls.capitalize()} patch {lo:g}–{hi:g}",
                    {"type": "permanent", "jump": None, "params": patch,
                     "gain": 1.0}), 1.0)
            if gain != 1.0:
                momentary = band.get("curve", "linear") == "pulse"
                refs.setdefault(declare(
                    f"{cls.capitalize()} gain {lo:g}–{hi:g}",
                    {"type": "momentary" if momentary else "permanent",
                     "jump": None, "params": {}, "gain": gain}), 1.0)
            if dice_name is not None:
                refs.setdefault(dice_name, 1.0)
            if colour_name is not None:
                refs.setdefault(colour_name, 1.0)
            out_bands.append({**band, "param_patch": {}, "gain": 1.0,
                              "kinds": refs})
        new_responses[cls] = {**spec, "bands": out_bands,
                              "reroll_dice": False, "color_set_jump": False}
    data["responses"] = new_responses
    data["flare_kinds"] = kinds
    return data


class SceneV2(BaseModel):
    id:     str = Field(default_factory=lambda: str(uuid.uuid4()))
    name:   str
    labels: list[str] = Field(default_factory=list)
    devices: list[SceneDeviceConfig] = Field(default_factory=list)
    flare_kinds: list[FlareKind] = Field(default_factory=list)
    responses: dict[ResponseClass, ResponseSpec] = Field(default_factory=dict)
    # UPDATE (the owner's original words, 2026-08-14, spectra-trigger-
    # migration-scoping RULING.md): "a major change within the scene,
    # bigger than the flare, overriding the drift, going somewhere new on a
    # ramp-in transition." That original design — fire_scene_update always
    # executing THIS named kind directly, bypassing band selection — is
    # RETIRED at runtime (2026-08-20, his ask: "make update scene act like
    # a double intensity flare until we build it out specifically" —
    # scene_response.ResponseEngine.on_update now fires the scene's own
    # "flare" ResponseClass at 2x intensity instead; see its own docstring).
    # This field is UNREAD by that placeholder — kept, unvalidated-away,
    # reserved for whenever the real update effect described above actually
    # gets built; don't repurpose it for that build without a fresh ask.
    update_kind: Optional[str] = None
    color_journey: SceneColorJourney = Field(default_factory=SceneColorJourney)
    choreography: PhaseChoreography = Field(default_factory=PhaseChoreography)
    # OVERRIDE BLEND equivalent for scene entry (the thinner facet of the
    # same legacy flag — the dominant charge/lull facet is now the dynamic
    # gap-to-next-trigger stretch in scene_response._drive_phase, not a
    # per-scene field; see this model's retired-PhaseBlend note above):
    # blend the scene's compiled writes in over this ramp instead of an
    # instant jump when the scene fires, hue-arc for colour (fx_seam,
    # coherent with the flare colour-jump ramp-in — scene_response.
    # color_jump_ramp_ms, PR38 — and the destination journey's promised
    # no-snap custody transfer, services/color_journey.on_scene_enter). Only
    # blends params on a virtual whose ALREADY-ACTIVE effect matches this
    # scene's entry — a genuine effect-type switch still recreates instantly
    # (the vendored engine's own tween boundary, unchanged by this field;
    # see fx_executor's crossfade-branch note). 0 = today's unchanged
    # instant-jump behaviour.
    entry_ramp_ms: int = Field(default=0, ge=0, le=20000)
    # THE SCENE'S OWN AUTHORED TRIGGER OFFSET (2026-08-27,
    # fm/flare-preview-offsets-everywhere) — the scene-transition member of
    # the same family as FlareKind.trigger_offset_ms above and
    # SpectraTrigger.trigger_offset_ms (models/trigger.py): same unit, same
    # clamp, same sign law — NEGATIVE = fire EARLIER, positive = later,
    # 0 = land exactly on the mark. Authored the same way too: by dragging
    # the trigger-alignment marker in the TRANSITION scrubbing preview
    # (spectra/services/transition_preview.py, the scene-to-scene sibling
    # of the flare preview his own sequencing deferred — "start with the
    # flares, then we will do lull charge drop"), so the marker's own
    # position IS the offset and there is no second number to keep in sync.
    #
    # WHERE IT LANDS: trigger_engine.tick() adds it to a fire_scene
    # trigger's target alongside the TRIGGER's own offset, the same
    # trigger-plus-content sum a fire_response trigger already makes with
    # its band's flare-kind offset. Both are OFFSET family, so the sum is
    # ordinary arithmetic; it is the oppositely-signed LEAD that must never
    # be added to either (docs/SPECTRA_TIMING_CONVENTIONS.md).
    #
    # WHAT IT IS NOT: the transition's own automatic lead. That is
    # anchor_frac x crossfade (spectra/services/scene_transition_lead.py),
    # computed, never authored — it exists to land the crossfade's MIDDLE
    # on the mark. This field moves the mark itself. A scene with the
    # default 0 is byte-identical to every fire before this field existed.
    #
    # ONE HONEST BOUND, recorded rather than hidden: for a trigger that
    # NAMES its scene the offset is read at any distance, but 100% of his
    # real fire_scene triggers leave scene_id None and are resolved by
    # LOOKAHEAD's early pin — so on those the scene isn't known until the
    # pin commits, LOOKAHEAD_HORIZON_MS (5s) ahead of the target. An
    # authored offset inside that horizon lands normally; one more negative
    # than it degrades to firing at the un-relocated mark (late, never
    # wrong — the same posture _scene_transition_lead_ms's own "no lead
    # rather than a wrong one" rule takes). A ruler drag cannot reach that
    # far in practice; the clamp stays the family's own +/-60s rather than
    # inventing a second, narrower one.
    trigger_offset_ms: int = Field(default=0, ge=-60_000, le=60_000)
    # accept_all_sets=True: every set not globally opted out is eligible;
    # False narrows to accepted_set_ids.
    accept_all_sets:  bool = True
    accepted_set_ids: list[str] = Field(default_factory=list)
    # Per-scene mode AVAILABILITY (owner ask, 2026-08-17): "light" is
    # eligible while the room's global display_mode is light or
    # default/hybrid, skipped while dark; "dark" is eligible while dark or
    # default/hybrid, skipped while light; "default" is always eligible.
    # Consulted only by automatic selection (scene_sequencer's own roll,
    # trigger_engine's generated-trigger scene pick, and as a hard gate at
    # scene_sequencer.fire_scene_by_id — see spectra/services/
    # mode_availability.py). A Force Scene pin, or a manual test-fire,
    # bypasses this the same way both already bypass pause/dinner_party/
    # ambient deferral.
    display_availability: Literal["default", "dark", "light"] = "default"
    # Per-scene colour-set PREFERENCE (owner ask, 2026-08-17: "black hole
    # would prefer dark mode color sets... they don't run light mode color
    # sets unless the system is set to light mode") — a SECOND axis from
    # display_availability above, deliberately not the same field/control:
    # availability decides whether THIS SCENE plays at all in the current
    # room mode; preference decides WHICH COLOUR SETS it draws from once it
    # does play. "default" = no preference, unchanged behaviour (every set
    # accepts_color_set() already allows is eligible, same as before this
    # field existed). "dark"/"light" narrow the automatic colour-set roll to
    # sets marked the same way on their OWN display_availability (spectra/
    # services/color_sets.py) plus every unmarked ("default") set — his own
    # ask was additive, "you don't have to change any color sets", so a set
    # nobody has classified yet still plays with a preferring scene; only a
    # set explicitly marked the OPPOSITE mode is excluded. See
    # spectra/services/mode_availability.py's color_set_preferred() for the
    # room-mode-aware resolution (an explicit system Light/Dark always wins
    # over a scene's preference; the preference is consulted only in
    # Hybrid) and scene_sequencer._default_eligible_sets for the one
    # wired choke point (the sequencer's automatic colour-set roll — a
    # manual apply/preview/test-fire bypasses this the same way it already
    # bypasses display_availability).
    preferred_color_set_mode: Literal["default", "dark", "light"] = "default"
    # Temporary disable (owner ask, 2026-08-18: "add an ability to disable a
    # scene temporarily"): a manual, reversible toggle — NOT a timer/expiry,
    # he flips it back on when he wants the scene back. False = every
    # existing scene loads unaffected. STRONGER than display_availability
    # above: disabled means "don't use this scene, period," where
    # availability only narrows which room mode it plays in — so disabled is
    # checked first and wins regardless of the current display_mode. Gated
    # at the same choke points as display_availability (scene_sequencer's
    # own roll, trigger_engine's generated-trigger scene pick, and the hard
    # gate at scene_sequencer.fire_scene_by_id) so a disabled scene is
    # dropped from automatic candidate pools, not just vetoed after being
    # picked. A Force Scene pin, or a manual test-fire/Fire press, bypasses
    # this the same way both already bypass display_availability — an
    # explicit human action in the moment always wins — but a pin that
    # overrides a disabled scene is contradictory input worth naming: see
    # scene_sequencer.fire_scene_by_id's own docstring and
    # room_controls.reconcile_force_scene_if_changed's overrode_disabled
    # flag.
    disabled: bool = False
    # MINIMUM DWELL — his rebuild (2026-08-20, data/plan-make-dwell-
    # meaningful-under-the-rea-4p73/{report,HIS-DECISION}.md): a per-scene
    # floor on how long this scene must stay showing before ANY automatic
    # path (sequencer roll, trigger fire_scene, automatic transition) may
    # switch away from it — a CURVE OVER INTENSITY, reusing the same
    # curve-selector shape/UI the sequencer's own likelihood curves use
    # (CurveAttachmentEditor.tsx), not a parallel control. None = his exact
    # default (16s @ intensity 0, 4s @ intensity 1, linear —
    # spectra/services/dwell.py's DEFAULT_DWELL_CURVE), evaluated at the
    # intensity this scene ACTUALLY fired at, latched once at entry (his
    # answer B: never re-evaluated mid-dwell, so a moving intensity can't
    # shrink or stretch an in-progress hold). Gated entirely at
    # scene_sequencer.fire_scene_by_id — the manual editor Fire button
    # never reaches that choke point (exempt, same as disabled/mode
    # availability above); Force Scene still wins but the override is
    # NAMED (overrode_dwell=True), never silent. A deferred scene change
    # fires an UPDATE EFFECT instead (his answer D) — as of 2026-08-20 a
    # placeholder (his own ask) that fires this scene's own "flare"
    # response at double intensity rather than the original update_kind
    # design (see on_update's own docstring); recorded either way
    # (fire_history's "deferred" bucket), never silent. See
    # spectra/services/dwell.py for the full mechanism.
    dwell_curve: Optional[CurveAttachment] = None
    # THE DROP SHOCKWAVE, PER SCENE (2026-10-12, the Admiral: "Shockwave
    # should be a setting that can be toggled per scene, as well as
    # globally, as well as a global setting for minimum energy before it is
    # allowed to fire"). False = the crystal's drop Shockwave overlay
    # (fx/effects/phase_grammar.py) never paints while this scene drops;
    # the effect's own drop runs exactly as before. True (default) = it
    # paints when the room's own switch and energy floor allow it
    # (RoomControlState.drop_shock_enabled / drop_shock_min_energy). Read
    # once per drop arm by scene_response._drive_phase, which tells the
    # verdict to the effect as `drop_shock_on`. The Fish scene ships OFF
    # (scripts/set_fish_drop_shock_off.py, his "turn it off for fish to
    # test it at first"). Since 2026-10-12 the strips' own drop shockwave
    # (fx/effects/strip_phase.py) follows it too ("stip shockwave, yes").
    # STAR is the one exception to "the effect's own drop runs exactly as
    # before": Star never paints the shared overlay at all (the star plan,
    # 2026-10-13), but is told the same verdict — False swaps its own D3
    # bands-snap-back for the plain bloom, a real change to ITS drop.
    drop_shock_enabled: bool = True
    # THE DROP TIMING OFFSET, PER SCENE (2026-10-12): None (default) = the
    # room's RoomControlState.drop_timing_offset_ms governs this scene's
    # drops; a number = this scene's own drop offset instead (OFFSET family,
    # ms, NEGATIVE = earlier). The slot the drag of the drop mark
    # on this scene's drop-sequence preview writes; resolved by
    # spectra/services/drop_timing.resolve_offset_ms against the scene
    # showing when the drop fires (the same live peek the band's flare-kind
    # offset uses).
    drop_timing_offset_ms: Optional[int] = Field(default=None, ge=-2000, le=2000)
    # THE PRE-DROP WINDOWS, PER KIND (2026-10-26, predrop plan step 5;
    # PreDropWindow above): whether this scene plays a SPIKE / a VOCAL INTRO
    # pre-drop, and inside what pre-drop-to-drop gap. On for every scene at
    # ship (his answer 3) — only an effect with a pre-drop look changes, and
    # none has one until step 6. Read once per lull arm against the scene
    # showing (scene_response._drive_phase).
    pre_drop_spike: PreDropSpikeWindow = Field(default_factory=PreDropSpikeWindow)
    pre_drop_intro: PreDropIntroWindow = Field(default_factory=PreDropIntroWindow)

    def pre_drop_window(self, kind: str) -> Optional[PreDropWindow]:
        """This scene's window for a pre-drop `kind` ("spike" | "intro"),
        None for an unknown kind."""
        return {"spike": self.pre_drop_spike,
                "intro": self.pre_drop_intro}.get(kind)

    @model_validator(mode="before")
    @classmethod
    def _flare_bands_shim(cls, data):
        # Legacy spot-effects scenes carry flare_bands=[...]; it loads
        # unchanged as the flare class. Canonical form is `responses` — an
        # input carrying both keeps `responses` and drops the legacy key.
        if isinstance(data, dict) and "flare_bands" in data:
            data = dict(data)
            bands = data.pop("flare_bands")
            responses = dict(data.get("responses") or {})
            if bands and "flare" not in responses:
                responses["flare"] = {"bands": bands}
            data["responses"] = responses
        if isinstance(data, dict):
            data = _migrate_flare_kinds(dict(data))
        if isinstance(data, dict):
            data = _clamp_radial_base_rotation(dict(data))
        if isinstance(data, dict):
            data = _clamp_twinkle_rate(dict(data))
        return data

    @model_validator(mode="after")
    def _validate(self) -> "SceneV2":
        names = [k.name for k in self.flare_kinds]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate flare kind name(s): {sorted(dupes)}")
        declared = set(names)
        if self.update_kind is not None:
            if self.update_kind not in declared:
                raise ValueError(
                    f"update_kind '{self.update_kind}' references an "
                    f"undeclared kind")
            by_name = {k.name: k for k in self.flare_kinds}
            if by_name[self.update_kind].type != "permanent":
                raise ValueError(
                    f"update_kind '{self.update_kind}' must be a "
                    f"type=\"permanent\" kind (got "
                    f"'{by_name[self.update_kind].type}')")
        for cls, spec in self.responses.items():
            for band in spec.bands:
                missing = [n for n in band.kinds if n not in declared]
                if missing:
                    raise ValueError(
                        f"{cls} band [{band.intensity_min}, "
                        f"{band.intensity_max}) references undeclared "
                        f"kind(s): {missing}")
        seen: set[tuple[str, str]] = set()
        for dev in self.devices:
            if dev.target_kind == "all":
                if dev.target:
                    raise ValueError(
                        f"all-devices entry must not name a target (got '{dev.target}')")
            elif not dev.target:
                raise ValueError("device entry has an empty target")
            if not dev.effect_type:
                raise ValueError(f"device entry for '{dev.target}' has no effect_type")
            key = (dev.target_kind, dev.target)
            if key in seen:
                raise ValueError(f"duplicate device entry for {dev.target_kind} '{dev.target}'")
            seen.add(key)
        return self

    def accepts_color_set(self, card) -> bool:
        # Two-way filter (design answer 3): the set's global opt-out wins.
        if getattr(card, "scene_v2_opt_out", False):
            return False
        if self.accept_all_sets:
            return True
        return card.id in self.accepted_set_ids

    def dice_letters(self) -> list[str]:
        """Every dice letter used by the scene's 🎲 bindings, sorted."""
        letters: set[str] = set()
        for dev in self.devices:
            values = [*dev.params.values(), dev.brightness,
                      dev.background_brightness]
            for step in dev.effect_steps:
                values.extend(step.params.values())
            for value in values:
                if isinstance(value, ValueBinding) and value.dice:
                    letters.add(value.dice)
        return sorted(letters)


class ColorWheelPosition(BaseModel):
    # position_deg None: rainbow set (span > 180°) or achromatic.
    set_id:       str
    position_deg: float | None = None
    rainbow:      bool = False
    span_deg:     float = 0.0
    resultant:    float = 0.0
