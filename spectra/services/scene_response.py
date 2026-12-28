"""The response engine — surges (report §2.4). Retires the "bands carried
but not evaluated" placeholder: all four event classes (flare / charge /
lull / drop) now EXECUTE against the active scene's responses block.

Per event, fed by the bridge with the fire's intensity:

  0. CHARGE/LULL/DROP DRIVE THE REAL PHASE MACHINERY FIRST (the owner's
     five-updates item 2). The build/suspend/release grammar lives IN the
     vendored effects (fx/effects — the fork's charge/lull/drop handling:
     phase + phase_progress config keys, edge-detected, per-family
     choreography, shared orphan watchdog); this engine drives it exactly
     the way the original SpotFX program did (trigger_engine._fire_phase):
     an instant {"phase": <class>, "phase_progress": 0.0} arm per
     phase-capable virtual (the 0.0 reset re-arms the edge), then a glide
     of phase_progress → 1.0 over the class's ramp — charge/lull DYNAMICALLY
     stretch to ~90% of the real gap to where the build ends, when it's
     known (_phase_ramp_ms, the OVERRIDE BLEND equivalent; the gap itself
     is the PHASE PARTNER rule, spectra/services/phase_partner.py — a
     charge's own lull or drop, a lull's own drop, else the next trigger),
     else the flat 4000 ms/2500 ms tuned default; drop always stays the
     fixed 400 ms snap. The drive fires for EVERY charge/lull/drop event,
     band or no band — exactly as the original fired the phase for every
     phase event, with the per-scene
     band riding on top as the scene's colouring. Per-family grammar:
     docs/SPECTRA_RESPONSES.md. Phase keys ride ONLY these dedicated
     writes (the registry gate keeps them out of band patches; the
     editor/compiler never carries them) — a re-sent stale "charge" would
     spuriously re-fire the choreography with no drop coming.
  1. Select the band containing the intensity ([min, max); the top band is
     inclusive at exactly 1.0 so a full-scale fire always matches). No band
     → the class's BAND extras stay silent at that intensity — bands are
     the response's WHEN along the axis (the phase drive above is not
     band-gated).
  2. THE BAND SELECTS AND SCALES NAMED KINDS (the owner's item-8 shape):
     band.kinds maps kind name → scale factor. LANES first (owner ask,
     2026-08-21, the legacy MorphLane shape): band.kind_lanes pools
     attached kinds into named lanes of alternatives — resolve_lane_picks
     rolls ONE member per pool (even weights, re-resolved every fire) and
     every lane's pick fires together; a kind in no pool always fires, so
     a band with no kind_lanes runs all of its kinds exactly as it always
     did. Each surviving kind then executes per its
     type, in a fixed order so the carry interplay is deterministic —
     dice drift-jumps, permanent param moves, momentary param moves,
     permanent gains, momentary gains, colour drift-jumps (the legacy
     reroll → patch → gain → colour order, generalized):
       drift_jump/dice      — the scene's 🎲 (signal="random") bindings
                  re-resolve with fresh dice. A re-rolled value the param
                  registry marks smooth (a genuine continuous numeric —
                  e.g. STAR's `star`) GLIDES to the new value over
                  DICE_REROLL_GLIDE_MS instead of snapping (owner report,
                  2026-08-17: re-rolling every ordinary flare read as a
                  strobe). Anything not smooth (toggle / string / integer
                  — e.g. STAR's `edges`, itself already sticky and
                  excluded above) still JUMPS; it can't be meaningfully
                  interpolated. The rolls CARRY either way. Scale is
                  inert (a roll has no magnitude — stated).
       momentary/permanent params — absolute targets, name-broadcast: a
                  key lands on every virtual whose live effect carries the
                  param (shared registry truth). Scale s moves the target
                  to baseline + (declared − baseline)·s against the
                  carried-now baseline, clamped to the param's registry
                  range; ×1 lands the declared value verbatim. Landing
                  respects the SAME registry smooth gate as a dice re-roll
                  (fixed 2026-08-17, _move_params): a registry-smooth
                  param glides over DICE_REROLL_GLIDE_MS, anything else
                  still jumps — a patch on a smooth param used to always
                  jump regardless, e.g. STAR's "Flare patch 0.7–1" setting
                  `star` (smooth=true) to 0.0 every high-intensity flare.
                  PERMANENT carries — the landed value is the new baseline
                  drift resumes from. MOMENTARY schedules a return: the
                  release glides back to the baseline AS CARRIED AT FLUSH
                  TIME (a creep's current wander position, or the tracked
                  param baseline) — the spike never moves the baseline;
                  the release itself was already an unconditional glide
                  (flush_releases, PULSE_RELEASE_S) before this fix and is
                  unaffected by it.
                     A SIGN-CONTROL target (registry `sign_control: true`
                  on the AUTHORED param, e.g. radial's `spin_sign`/"Flip")
                  is the one exception to both rules above (2026-08-20,
                  STAR's own reverse flares, owner ask: "use the flip
                  control for star"). The write never lands on the
                  authored key itself — LedFX has no bool to receive it,
                  the same reason legacy's own services/morph_compiler.py
                  ::_sign_control_patch never wrote it either — it's
                  redirected onto the REAL param (`maps_to`, e.g. `spin`)
                  with only its SIGN changed, magnitude preserved from
                  that param's own current carried value. Both the spike
                  AND the release are FORCED INSTANT (executor.jump, never
                  glide) regardless of the real param's own registry
                  `smooth` tag: `spin` is smooth=true (a genuine continuous
                  register — nonlinear_log is continuous through zero), so
                  the ORDINARY smooth-gate glide above would tween straight
                  through zero on a sign flip, which is the exact
                  freeze-then-continue his flare was built to fix
                  (gliding +0.55→−0.55 passes through a real zero-speed
                  moment). A flip is a discontinuous, one-frame direction
                  change, not a continuous quantity change, so it can never
                  be allowed to glide — on departure OR on return. See
                  _compute_param_moves/_move_params/flush_releases.
       momentary/permanent gain — the brightness envelope around the
                  carried baseline at effective gain 1 + (gain − 1)·s:
                  MOMENTARY spikes to baseline×effective and glides back
                  (release scheduled after the spike holds a beat);
                  PERMANENT glides to baseline×effective and HOLDS — the
                  landed level becomes the new baseline.
       drift_jump/color_set — roll the shipped colour-set selector
                  (curve × genre × wheel-travel) against the scene's
                  eligible sets and the ROOM wheel position at the
                  scale-steered intensity (clamped ×s), and land the pick
                  with the intensity-scaled RAMP-IN (the owner's
                  refinement of jump-not-blend: gentle flares ease in over
                  COLOR_JUMP_RAMP_MS_GENTLE, full-scale flares land hard
                  near COLOR_JUMP_RAMP_MS_HARD, hue-arc blend — never
                  through grey, never a crossfade re-creation); the
                  terminal rung KEEPS the current colours (decision 3 —
                  never forced churn). A chromatic pick moves the room's
                  wheel position at selection, and the room journey
                  RESUMES FROM THE NEW POINT — the jump moves the story,
                  the walk carries on.
       color_rotate — the ROTATE-AND-BACK flare (owner ask, 2026-08-20):
                  rotates the live foreground colour's hue by an
                  intensity-scaled amount, ramps in to land the full
                  rotation ON the trigger mark, dwells, then fades back to
                  the exact original — see _color_rotate's own docstring.
                  MOMENTARY in spirit (spike-and-return) but never carries
                  and never touches the jumps/glides dicts the param/gain
                  kinds above share, so it composes freely alongside a
                  shape-targeting kind in the same band.
       firework_burst — the FIREWORK BURST flare (owner ask, 2026-08-21):
                  an intensity-scaled count of payoff rockets (3 at 0.0,
                  6 at 1.0, linear — firework_burst_rockets) explodes
                  IMMEDIATELY on every virtual whose live effect is a
                  fireworks effect, layered ON TOP of the scene's own
                  rockets — see _firework_burst's own docstring. Nothing
                  carries, nothing releases, and the write never enters
                  the jumps/glides dicts (burst_rockets is deliberately
                  unregistered, like the phase keys), so it composes
                  freely alongside every other kind in the same band.
       blob_rush — the BLOB RUSH flare (owner ask, 2026-08-24): a FIXED
                  BLOB_RUSH_BLOBS (12) blobs appear at once, spread
                  fairly evenly around the circle, on every virtual whose
                  live effect is a Black Hole — past its max_blobs
                  density cap, without disturbing anything already on
                  screen (see _blob_rush's own docstring). Same shape as
                  firework_burst in every structural respect: an instant,
                  self-resetting, deliberately-unregistered count key, no
                  carry, no release, no lead.
       big_fish — the BIG FISH flare (2026-10-08): one really large fish
                  crosses every live Fish panel behind the others, its
                  speed and contrasting colour set by the fire's intensity
                  — Fish's own `big_fish` poke key, the firework_burst
                  shape exactly: instant, self-resetting, unregistered, no
                  carry, no release, no lead — see _big_fish.
       sauron_surge — the SAURON SURGE flare (2026-10-10): every live
                  Sauron eye's flames erupt toward the crystal's edge and
                  burn back over ~0.55 s, scaled by the fire's intensity —
                  Sauron's own `surge` poke key, the firework_burst shape
                  exactly: instant, self-resetting, unregistered, no carry,
                  no release, no lead — see _sauron_surge.
       pulse_flash / pulse_flip — the Singles' PULSE flares (single-led-
                  power plan, phase 3): on every virtual whose live effect
                  is Pulse, a FLASH (the light jumps by the effect's own
                  flash_size x a strength of 0.4 + 0.6 x intensity, back to
                  a tenth in its flash_ms) or a COLOUR FLIP (the hue turns
                  flip_degrees at once, holds for flip_hold_s, and swings
                  back round the wheel over flip_fade_s). Same shape as
                  firework_burst in every
                  structural respect — an instant, self-resetting,
                  deliberately-unregistered poke key, no carry, no release,
                  no lead — see _pulse_flash/_pulse_flip. A FLASH fires only
                  while the top bar's Energy is at least the room's
                  pulse_flash_min_energy (0.8, pulse_flash_allowed).
       word_shape — the WORD SHAPE kind (Word Shapes plan W0.3,
                  2026-11-15): a sung word that reaches a shape fires the
                  showing scene's "word" response section (on_word_shape,
                  the fifth class — only a sung word ever reaches it), and
                  this kind writes fx/effects/word_shape_keys.py's six told
                  keys to every virtual whose live effect is in
                  fx.device_model.WORD_SHAPE_EFFECTS. The firework_burst
                  shape in every structural respect — one instant jump of
                  deliberately-unregistered keys, no carry, no release —
                  with ONE difference: it has a LEAD, the form time, so the
                  shape completes ON the word (the trigger clock fires the
                  band `form_s` early; kind_lead_ms reports it for the
                  preview). A Words band writes to no fixture unless
                  something showing is one of the WORD_SHAPE_EFFECTS wave 1
                  has wired. See _word_shape.
  MINIMUM INTENSITY (FlareKind.min_intensity, any type; pulse_flip defaults
  to 0.4): a kind fires only ABOVE its minimum. Below it the kind leaves its
  lane's pool for that fire, exactly as a disabled kind does
  (resolve_lane_picks — a lane-mate fires instead, and a lane left empty
  says so), and the list that actually runs is filtered again on its own.
  The intensity compared is the fire's own, before any band scale.
  Stepped-effect entries (SceneDeviceConfig.effect_steps) and surges — the
  stated interplay, simple on purpose: EFFECT SELECTION IS FIRE-TIME ONLY.
  A surge never switches an entry's effect; dice re-rolls re-resolve the
  params of the variant the FIRE selected (the entry's live effect — the
  same registry gate that already scopes param moves), param moves
  broadcast by name against the live effects as always, and the next FIRE
  re-selects and re-baselines honestly (conductor.on_scene_fire seeds from
  the fire's writes, which carry the selected effect).

  3. CARRY (the owner's words): re-rolls, permanent moves, held gains, and
     colour jumps permanently move the baseline drift resumes from
     (conductor.on_surge); momentary moves never do. A surge on a followed
     param is an impulse the follow re-asserts from smoothly over slew_s —
     no bookkeeping needed, the next leg does it by construction.

  Legacy flare_bands / param_patch / per-class flags are auto-named into
  kinds at load (models/scene._migrate_flare_kinds) — this engine executes
  kinds ONLY; post-validation scenes carry no live legacy fields.

Pulse releases are two-phase on purpose: the spike must LAND (at least one
render frame) before the release glide starts, or the tween engine would
retarget from the pre-spike value and the peak would never show. Production
schedules one release task per take_release_schedule() group — a group is
(fire_seq, hold_s, due_at): the entries ONE fire armed at ONE chosen hold,
due at an ABSOLUTE responder-clock time — sleeping until due_at and then
calling flush_releases(hold_s, fire_seq=...); the executable specs call
flush_releases() directly (hold_s=None drains every group) for determinism.

RELEASE OWNERSHIP + WHEN THE HOLD CLOCK STARTS (2026-08-21, his report:
"if shape flares are too close together the momentary reverse gets tripped
up and then it gets stuck in Reverse"; the same build finally pinned his
"Reverse Momentarily (500ms)" flare's live 967-1905ms measured hold):
  * A PendingRelease is ARMED — armed_at/due_at stamped — the moment its
    spike write is ISSUED (_arm_pending, called right before _execute_band/
    fire_kind's jump/glide loops; _gain stamps its own as it writes), and
    the engine's timer sleeps until due_at, NOT "hold_s after on_event
    returns". The old shape — one task per distinct hold_s created only
    after on_event had finished its ENTIRE serial write burst (spike jumps,
    gain jumps, colour-jump glides: 13 writes at ~30ms each on his live
    room, ~400ms) — measured the hold from the END of that burst, so a
    500ms hold released ~1.0s after the spike. That was the whole overrun;
    read straight off his live executor log (seq 164 spike → seq 181
    release, 1.02s apart, with the burst's 16 writes in between). Nothing
    about the tween, the record_fire cost, or the lead system.
  * A release is OWNED by the fire that created it (fire_seq): one fire's
    timer never drains another fire's entries — the old by-hold_s drain let
    the FIRST of two 500ms flares release the SECOND one mid-hold. The seq
    is captured ONCE when a fire begins (_begin_fire) and handed down to
    every _push_release/_arm_pending it makes, never re-read off the shared
    counter mid-fire, and while a fire is still IN FLIGHT no other fire may
    arm or schedule its entries (_fires_in_flight): since staggered kind
    batches run as their own tasks, a fire and a batch routinely overlap,
    and a blanket sweep by one would start the other's hold before its
    spike had landed.
  * A later spike on the SAME (virtual, param) SUPERSEDES an earlier
    pending release: the param returns to baseline when the LAST spike's
    hold matures, never when the first one's does (overlapping holds
    extend, they never cut each other short).
  * A TOGGLE-type param's release (and its spike) is FORCED INSTANT
    (executor.jump, never a PULSE_RELEASE_S glide) — the same rule
    sign-control params already had and for the same reason: there is no
    continuum between on and off to travel. (Both tween engines — the
    vendored fx/ and the external LedFX fork — already classify a bool
    target as "instant", so the LIGHT never glided a toggle; what changes
    is that the engine no longer ASKS for a 1.5s tween it can't have, so
    the executor log and the scrubbing preview's ruler stop describing a
    1.5s glide-back that never existed.)
  * A momentary spike on a param with NO tracked baseline (the scene entry
    never authored it — e.g. Orbits V2 / Squiggles V2's Strips run
    orbits1d, which registers `reverse`, without authoring it) used to
    land and NEVER release (flush skipped a None target) — stranded until
    an effect-TYPE switch rebuilt the instance. Every entry now carries a
    `return_to` resolved at spike time (_resting_value: the carried
    baseline, else fx.device_model.resting_default — the effect's own
    schema default, the value nothing-holds-it rests at); the release
    still prefers the baseline AS CARRIED AT FLUSH TIME and uses
    return_to only when there is none.
  * One virtual's failed release write no longer loses the others'
    (per-virtual try/except, logged); the parameter watchdog
    (spectra/services/param_watchdog.py, PR #186) is the backstop for a
    release that genuinely never lands — it reads release_target()/
    pending_release_keys() off this engine (below) so "expected" and
    "held" can never drift from what a release itself would do.

PER-FLARE TRIGGER MOMENT (2026-09-16, his order: "build the offset
independence for flares and implement it" — the exact authorisation
band_trigger_offset_ms's own docstring said was required before this
existed): a band used to fire ATOMICALLY — one _execute_band_locked burst,
so a single FlareKind.trigger_offset_ms had to speak for every kind
attached to the band, which is why an authored lead on one kind (e.g. a
100ms head start) used to drag every band-mate the same amount early.
Ported from legacy services/trigger_engine.py's MorphLane shape (the exact
mechanism, not a redesign): `_band_anchor_ms` is what
band_trigger_offset_ms always computed — min over the band's declared,
enabled kinds' trigger_offset_ms, ZERO INCLUDED (fixed 2026-09-16,
spotfx-zero-offset-fires-on-mark — see that function's own docstring;
before the fix it filtered zero out first, "min over nonzero", which
anchored an all-positive band on its positive value instead of 0 and fired
every untouched-0 kind late) — that anchor still governs the ONE
tick-level relocation of the whole fire (trigger_engine.tick(), unaffected
by this). What is new here is INSIDE the fire: _execute_band_locked splits
its already-picked, already-enabled `attached` kinds by
`delay_ms = max(0, kind.trigger_offset_ms - anchor_ms)` — always >= 0,
legacy's own invariant, and structurally so now: the anchor is the true
min over every declared kind's offset (possibility-set-wide, a superset of
any one fire's lane-picked `attached`), so no kind's own offset can ever
fall below it and the `max(0, ...)` never actually clamps a live value —
kept as the defensive floor anyway, never removed on a proof of
"can't happen this way." The delay-0 group runs _run_kinds INLINE,
synchronously, unchanged from what
_execute_band_locked always did (byte-identical whenever every attached
kind sits at 0, since anchor_ms is then 0 too and every delay is 0) — a
band with no authored offsets at all never sees a PendingKindBatch. Every
OTHER delay value is queued as a PendingKindBatch and picked up by
services/engine.py's own scheduled-task loop (take_kind_batch_schedule /
run_kind_batch), the identical shape take_release_schedule/_release_group
already established for momentary releases — reused, not reinvented, per
the plan's own precedent note. _run_kinds is the SAME fixed dice ->
permanent -> momentary -> gain -> colour pipeline _execute_band_locked
always ran, factored out so a later batch can run it again, unchanged,
against whatever the room's LIVE carried state is at ITS OWN fire moment
(the correct behaviour: a batch fired 100ms after another already-landed
one reads the carried baseline THAT one just set, not a stale snapshot).
The ordering rule two kinds targeting one param rely on
(dice -> permanent -> momentary -> gain -> colour) still governs
WITHIN one batch; two kinds staggered into DIFFERENT batches are
deliberately reordered in real time — that IS the feature, and it is also
why the per-fire singletons (one dice roll, one colour-set jump, one
rotation, one burst, one rush) are now one PER BATCH.

ONLY A FIRE ALREADY RELOCATED BY THE ANCHOR STAGGERS (on_event's
`anchor_relocated`, default False). Every delay above is measured FROM the
anchor, so it is only honest on a fire whose start was already moved to
that anchor: trigger_engine.tick()'s fire_response dispatch
(engine.fire_response_event with via_trigger=True) and the drop-sequence
preview that draws and fires exactly that relocation (phase_preview).
Every other path runs the band at its own moment with nothing moved — a
bridge-classified flare (via_trigger=False), on_update (dwell's deferral
and the fire_scene_update trigger action alike), POST /api/engine/event —
and there the band fires ATOMICALLY, exactly as before this feature
existed: one _run_kinds over every attached kind, no anchor, no
PendingKindBatch, whatever offsets its kinds carry. Measuring from the
anchor on those paths would hold every 0-offset band-mate of a -100 kind
100ms behind a mark nothing relocated, and would make paths that never
honoured an authored offset start acting on one.

THE ANCHOR ALSO TIMES A CHARGE/LULL/DROP'S PHASE CHOREOGRAPHY. on_event
runs _drive_phase at the fire's start, BEFORE any per-kind stagger, and
tick() moved that start to the band's anchor — so for a phase class the
anchor decides when the choreography begins, not only when kinds land.
Since the anchor includes zero (2026-09-16, spotfx-zero-offset-fires-on-
mark), DELAYING A CLASS'S PHASE CHOREOGRAPHY REQUIRES EVERY ENABLED KIND IN
THAT BAND (POOLED ALTERNATIVES INCLUDED) TO CARRY A POSITIVE OFFSET; a
single untouched-0 kind left in the band anchors the phase drive on the
mark regardless of what any sibling authors. Before the fix, +X on one kind
beside an untouched-0 kind dragged the whole charge X later. Accepted, not
narrowed (firstmate's ruling under the captain's "yes fix"): the nonzero-
only anchor was the special case and zero counting is the general rule, so
exempting phase bands would invent a new special case (zeros count for
flare bands but not phase bands) that nobody could explain later; and
starting on the mark honours this codebase's settled rule that a drop
anchors its START to the trigger mark, which a sibling's positive offset
used to violate. Inert when it shipped: 0 of his 83 real flare kinds,
across every response class, carried a nonzero trigger_offset_ms.

A batch's `due_at` is measured from the fire's START (the clock read at
the top of on_event/on_update, before _drive_phase and before the inline
group's writes) — the RELEASE OWNERSHIP rule above, applied to the
stagger: a -100/0 band's 0-kinds land 100ms after the -100 kind, never
100ms plus however long the inline burst took to write.

A batch is its own fire in miniature when it runs: run_kind_batch takes
its own _fire_seq (so a momentary spike it lands owns its param against
the earlier group's release, exactly like a later fire's would), and
whoever runs it schedules what it armed — every place that drives
on_event/on_update drains take_kind_batch_schedule too
(services/engine.py's fire_response_event/fire_scene_update_event,
flare_preview_hold.open_program_hold, POST /api/engine/event). A batch
never writes onto a room that has moved on: run_kind_batch SKIPS one
whose scene is no longer the conductor's (a permanent kind's carry would
otherwise move the NEW scene's baseline with the OLD scene's content —
late but never wrong, the lookahead pin's trade), and engine.py re-checks
the SAME preview/scene_change_mode gate the original fire passed before
it wakes a batch. Its kind_records/carried/result are NOT folded back into
the original on_event() record, which has already returned and broadcast
by the time a staggered batch lands (the release/colour-rotate precedent);
instead the original record names what it queued (`deferred_kinds`) and
every batch's outcome — landed, skipped (stale scene / a show gate) or
error — lands in `kind_batch_log`, so a held room and a broken one never
look the same.

THE LULL HAND-OFF HOOK (2026-10-08, fish-lull plan phase 1;
fx/effects/lull_handoff.py is the binding statement for the KEYS). Every
lull arm tells each fx.device_model.LULL_HANDOFF_EFFECTS virtual how many
pieces to leave at the lull's half-way mark (`lull_keep`), which effect the
drop will land on (`lull_next`) and the lull's real length (`lull_s`); every
drop arm tells each DROP_INTENSITY_EFFECTS virtual the fire's intensity
(`drop_intensity`). WHO DECIDES is a RESOLVER: `LullHandoffResolver`, called
with a `LullContext` (the scene, the fire's intensity, the gap, every
virtual's current effect, the song and position when known) and answering a
`LullHandoff` (keep, a per-virtual next-effect map, lull_s). Four rules for
anyone supplying one (the drop-scene-variety work is the intended
consumer — dsv drop-led switching and the fireworks melds plug in HERE
rather than building a second hook):
  - INSTALL IT ONCE, PROCESS-WIDE: install_lull_handoff_resolver(fn), from
    spectra/services/engine.py beside the other wiring. It is module-level
    on purpose, so the scrubbing sequence preview's scratch responders
    (phase_preview / flare_preview._scratch_engine) ask the SAME resolver
    the room does — a per-instance attribute (`ResponseEngine.
    lull_handoff_resolver`) overrides it for tests only.
  - PURE AND CHEAP: the preview runs it per lap.
  - IT NEVER RAISES INTO THE FIRE: an exception is logged and the default
    hand-off is used (keep DEFAULT_KEEP, no next effect, lull_s = the gap).
  - The answer is RECORDED: the phase record carries `lull_handoff`
    ({keep, next, lull_s, resolver}) and, on a drop, `drop_intensity`, so
    the fire log, the sequence preview and the Review page can say why a
    lull kept three fish.
With no resolver installed the default answer is the Admiral's own ("one is
left at the half way mark"): keep 1, same effect, the real gap.

Executable specs: scripts/check_spectra.py, tests/test_spectra_engine.py,
tests/test_lull_handoff.py.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from random import Random
from typing import Any, Awaitable, Callable, Mapping, NamedTuple, Optional

from fx import device_model
from fx.effects import drop_colour_resample, lull_dark, lull_handoff, \
    phase_grammar, strip_phase, word_shape_keys
from fx.effects import pre_drop as fx_pre_drop
from spectra.models.binding import ValueBinding
from spectra.models.scene import (FlareBand, FlareKind, ParamTarget,
                                  ResponseClass, SceneV2)
from spectra.models.sequencer import CurvePoint, SelectorEntry
from spectra.services import binding_resolver, color_journey, color_rotate
from spectra.services import selection_kernel as kernel
from spectra.services import drop_colour, fx_executor, lyric_events, pre_drop_play
from spectra.services.binding_resolver import FireContext

logger = logging.getLogger(__name__)

PULSE_HOLD_S = 0.25      # the spike shows for a couple of frames, then releases
PULSE_RELEASE_S = 1.5    # glide back to baseline
GAIN_GLIDE_S = 0.8       # linear/ease_* land over this, then hold (carried)
SURGE_LOG_LIMIT = 50


@dataclass
class PendingRelease:
    """One momentary spike awaiting its return (module docstring, "RELEASE
    OWNERSHIP"): (virtual_id, param) spiked by fire `fire_seq` at chosen
    hold `hold_s`; `instant` forces the return through executor.jump
    (toggle + sign-control params); `armed_at`/`due_at` are stamped on the
    responder clock when the spike write is ISSUED (None until then —
    _arm_pending); `return_to` is the resting value resolved at spike time,
    used only when no baseline is carried at flush; `scheduled` marks the
    entry as claimed by an engine release task (take_release_schedule)."""
    virtual_id: str
    param: str
    hold_s: float
    instant: bool
    fire_seq: int
    armed_at: Optional[float] = None
    due_at: Optional[float] = None
    return_to: Any = None
    scheduled: bool = False
    # True from the moment a flush selects the entry until its write has
    # landed (or been given up on): still HELD as far as pending_release_
    # keys is concerned, but never re-selected by a concurrent flush —
    # release tasks for the same fire wake ~one write apart, and the
    # earlier one is usually still mid-write when the next one runs.
    flushing: bool = False


class ReleaseGroup(NamedTuple):
    """One engine release task's worth of pending entries: every entry one
    fire armed at one chosen hold, due at one absolute clock time."""
    fire_seq: int
    hold_s: float
    due_at: float


@dataclass
class PendingKindBatch:
    """PER-FLARE TRIGGER MOMENT (module docstring, above): one subset of a
    single fire's already lane-picked, enabled kinds that shares one
    stagger delay relative to the band's own anchor (_band_anchor_ms) —
    everything at delay 0 runs INLINE inside _execute_band_locked instead
    of becoming one of these; a batch only exists for a kind whose own
    FlareKind.trigger_offset_ms genuinely differs from the anchor.
    `due_at` is an ABSOLUTE responder-clock time — the fire's START plus
    `delay_ms` — so services/engine.py sleeps until it via seconds_until()
    and then calls run_kind_batch(), the identical shape
    take_release_schedule/_release_group already established. `fire_seq`
    is the QUEUING fire's counter, carried into kind_batch_log so a batch's
    outcome can be traced back to the fire that queued it; the batch takes
    its own counter when it runs (run_kind_batch). `scene` is the scene the
    conductor was on at queue time — run_kind_batch skips the batch if the
    conductor has moved on."""
    scene: SceneV2
    kinds: list[tuple[FlareKind, float]]
    intensity: float
    due_at: float
    fire_seq: int
    delay_ms: int = 0
    # THE FLARE PUNCH: False for a batch a charge/lull/drop event's own band
    # queued (_PUNCH_OK), so it never punches the lull it belongs to.
    punch: bool = True
    # THE DROP COLOUR CHANGE: True for a batch a drop queued after its
    # colour already moved (_DROP_COLOUR_DONE) — its colour jump skips.
    drop_colour_done: bool = False
    # WORD COLOURS (spectra/services/lyric_events.py): the word imprinting on
    # this fire, when its colour jump sits in a staggered batch.
    lyric: Optional[lyric_events.Imprint] = None

# A dice re-roll's own eased landing (registry "smooth": true params only —
# see _reroll). Live-measured ordinary flare cadence during active music is
# roughly 0.6-1.2s apart (2026-08-17); this is short enough to still read
# as a flare accent and comfortably settles before the next re-roll, long
# enough to erase the visible snap. Not intensity-scaled like the colour
# jump's ramp — a dice roll carries no magnitude to key a ramp off of
# (stated above), so one fixed duration for every re-roll.
DICE_REROLL_GLIDE_MS = 220

# Flare colour-jump RAMP-IN (owner refinement of jump-not-blend, not its
# reversal): the ramp length scales INVERSELY with the fire's intensity —
# a gentle flare eases its new colours in noticeably, a full-scale flare
# still lands hard, close to the old immediate jump. Linear between the
# ends; the blend rides the tween engine's hue arc (never through grey),
# and the room journey resumes from the landed colour exactly as before.
COLOR_JUMP_RAMP_MS_GENTLE = 2500   # intensity 0.0 — the felt ease-in
COLOR_JUMP_RAMP_MS_HARD = 150      # intensity 1.0 — lands hard


def _intensity_scaled(intensity: float, at0: float, at1: float) -> float:
    """Shared linear-interpolation shape behind every intensity-scaled
    quantity in this module: at0 at intensity 0.0, at1 at intensity 1.0,
    clamped first so an out-of-range fire intensity never extrapolates past
    either named endpoint. A future change to the interpolation itself
    (easing, clamp behaviour) only needs to happen here, not once per
    family."""
    frac = max(0.0, min(1.0, intensity))
    return at0 + (at1 - at0) * frac


def _intensity_scaled_ramp_ms(intensity: float, gentle_ms: int, hard_ms: int) -> int:
    """Same shape as _intensity_scaled, rounded to whole milliseconds —
    every ramp-duration family in this module (colour jump, colour rotate's
    ramp/dwell/fade) shares this rounding."""
    return int(round(_intensity_scaled(intensity, gentle_ms, hard_ms)))


def color_jump_ramp_ms(intensity: float) -> int:
    return _intensity_scaled_ramp_ms(
        intensity, COLOR_JUMP_RAMP_MS_GENTLE, COLOR_JUMP_RAMP_MS_HARD)


# COLOUR ROTATE-AND-BACK FLARE (owner ask, 2026-08-20 — verbatim spec in
# scripts/add_color_rotate_flares.py's own docstring): rotate the live
# FOREGROUND colour's hue by an intensity-scaled amount, ramp in so the
# full rotation lands ON THE TRIGGER MARK (the flare anchor rule — see
# color_rotate_lead_ms/trigger_engine._response_switch_lead_ms), dwell,
# then fade back to the exact original over 1.5x the (already-scaled)
# ramp. All four numbers are his own, exact; they scale from the SAME
# effective intensity as one mechanism — no per-kind authored knobs
# (FlareKind.type="color_rotate" carries none, see its own docstring).
COLOR_ROTATE_DEG_GENTLE = 60.0       # intensity 0.0
COLOR_ROTATE_DEG_HARD = 180.0        # intensity 1.0
COLOR_ROTATE_RAMP_MS_GENTLE = 1000   # intensity 0.0 — ramp-IN duration
COLOR_ROTATE_RAMP_MS_HARD = 250      # intensity 1.0
COLOR_ROTATE_DWELL_MS_GENTLE = 1000  # intensity 0.0
COLOR_ROTATE_DWELL_MS_HARD = 400     # intensity 1.0
COLOR_ROTATE_FADE_FACTOR = 1.5       # fade-back = 1.5x the ramp, itself scaled


def color_rotate_degrees(intensity: float) -> float:
    return _intensity_scaled(intensity, COLOR_ROTATE_DEG_GENTLE, COLOR_ROTATE_DEG_HARD)


def color_rotate_ramp_ms(intensity: float) -> int:
    return _intensity_scaled_ramp_ms(
        intensity, COLOR_ROTATE_RAMP_MS_GENTLE, COLOR_ROTATE_RAMP_MS_HARD)


def color_rotate_dwell_ms(intensity: float) -> int:
    return _intensity_scaled_ramp_ms(
        intensity, COLOR_ROTATE_DWELL_MS_GENTLE, COLOR_ROTATE_DWELL_MS_HARD)


def color_rotate_fade_ms(intensity: float) -> int:
    return int(round(color_rotate_ramp_ms(intensity) * COLOR_ROTATE_FADE_FACTOR))


# FIREWORK BURST FLARE (owner ask, 2026-08-21 — verbatim spec in
# scripts/add_fireworks_burst_flare.py's own docstring): explode an
# intensity-scaled count of payoff rockets IMMEDIATELY on every live
# fireworks effect (fx.device_model.FIREWORK_BURST_EFFECTS), via each
# effect's own drop-payoff spawn shape (`burst_rockets`, an instant
# self-resetting config key — deliberately NOT beat_burst, which only
# launches on the NEXT beat and so can't line up with a trigger mark).
# His numbers, exact; the count is the rockets THIS FLARE ADDS on top of
# whatever the scene is already doing (the color_rotate precedent: the
# endpoints are the quantity the flare itself produces, never a total it
# forces the scene to). No authored knobs — the count scales from the
# fire's own effective intensity like every color_rotate quantity
# (FlareKind.type="firework_burst" carries none, see its own docstring).
FIREWORK_BURST_ROCKETS_GENTLE = 3.0   # intensity 0.0
FIREWORK_BURST_ROCKETS_HARD = 6.0     # intensity 1.0


def firework_burst_rockets(intensity: float) -> int:
    """Whole rockets — same int(round(...)) convention as every ramp-ms
    family in this module. The write itself is an instant jump (the spawn
    happens on the effect's next rendered frame), so unlike color_rotate
    this kind contributes NO lead — the burst STARTS on the mark, the
    drop/explosion anchor family's own rule."""
    return int(round(_intensity_scaled(
        intensity, FIREWORK_BURST_ROCKETS_GENTLE, FIREWORK_BURST_ROCKETS_HARD)))


# PULSE FLASH (single-led-power plan, phase 3): the strength a flash flare
# hands Pulse, 0.4 at intensity 0 to 1.0 at intensity 1 — the plan
# prototype's own curve (evidence/proto.py: flash_gain x (0.4 + 0.6 x
# intensity)), so a quiet flare still flashes faintly. The size it is a
# fraction of (flash_size, 0.45) and the fade (flash_ms, 180) are Pulse's own
# settings, tuned with the rest of the effect.
PULSE_FLASH_STRENGTH_GENTLE = 0.4   # intensity 0.0
PULSE_FLASH_STRENGTH_HARD = 1.0     # intensity 1.0


def pulse_flash_strength(intensity: float) -> float:
    return round(_intensity_scaled(
        intensity, PULSE_FLASH_STRENGTH_GENTLE, PULSE_FLASH_STRENGTH_HARD), 4)


# THE PULSE FLASH'S ENERGY FLOOR (2026-10-12, the Admiral: "The flash flare
# on pulse should only happen on high energy, .8 or higher"): a pulse_flash
# flare writes nothing unless the TOP BAR'S Energy (bridge.intensity() —
# the same number the drop Shockwave's floor reads) is at least the room's
# RoomControlState.pulse_flash_min_energy. Inside a lull and outside it
# alike: a gated flash writes nothing, so it cannot punch a lull open
# either. An energy that cannot be read is never gated (the drop floor's
# and the Shockwave's own rule) — named in the record.
DEFAULT_PULSE_FLASH_MIN_ENERGY = 0.8
PULSE_FLASH_ALLOWED = "allowed"
PULSE_FLASH_BELOW_ENERGY = "below_energy"
PULSE_FLASH_ENERGY_UNKNOWN = "energy_unknown"   # allowed: never gated


def pulse_flash_allowed(energy: Optional[float],
                        min_energy: float) -> tuple[bool, str]:
    """THE rule: may a pulse_flash fire now, and why (`energy >=
    min_energy`; a floor of 0 never gates; an unknown energy never gates)."""
    if energy is None:
        return True, PULSE_FLASH_ENERGY_UNKNOWN
    try:
        floor = float(min_energy)
    except (TypeError, ValueError):
        floor = DEFAULT_PULSE_FLASH_MIN_ENERGY
    if float(energy) < floor:
        return False, PULSE_FLASH_BELOW_ENERGY
    return True, PULSE_FLASH_ALLOWED


# BLOB RUSH: his number, verbatim and fixed — "it just generates 12 blobs
# all at once spread out fairly evenly". Deliberately NOT intensity-scaled
# (unlike firework_burst's rocket count): he named one count, so there is
# no second knob to invent. Written to every live Black Hole's own
# `blob_rush` key (fx.device_model.BLOB_RUSH_EFFECTS).
BLOB_RUSH_BLOBS = 12


def color_rotate_lead_ms(scene: SceneV2, event_class: ResponseClass,
                         intensity: float, virtuals: dict) -> int:
    """Read-only peek for trigger_engine's lead-time alignment — the colour
    ROTATE-AND-BACK flare's own contribution, alongside
    momentary_switch_would_glide's fixed-duration one (see
    trigger_engine._response_switch_lead_ms, which takes the max of both).
    A separate function rather than folded into momentary_switch_would_glide
    because this kind's ramp-in has a real, INTENSITY-SCALED duration
    (color_rotate_ramp_ms), not that function's single fixed
    DICE_REROLL_GLIDE_MS — it can't share that function's boolean-then-
    constant shape. His own words apply the same rule momentary flares
    already use: 'It should reach the full rotation at the trigger point' —
    the ramp must finish ON the mark, so the fire itself must move earlier
    by exactly the ramp's own duration. 0 when no color_rotate kind is
    attached to the band at this intensity (true of every scene this build
    ships against — declared, never attached; see
    scripts/add_color_rotate_flares.py).

    LANES: iterates every attached kind, including pooled alternatives that
    may lose the fire-time per-lane roll (resolve_lane_picks) —
    deliberately the max over the POSSIBILITY SET, since the pick is random
    and re-resolved at fire time, so no forward peek can know the winner. A
    losing pool member can contribute a lead the winner doesn't need — the
    fire lands a hair early, the same accepted trade _response_switch_
    lead_ms's own max-of-contributors rule already documents ("shorter ones
    bloom a hair early"), never late. Same note applies to momentary_
    switch_would_glide and band_trigger_offset_ms below."""
    spec = scene.responses.get(event_class)
    band = select_band(spec.bands, intensity) if spec else None
    if band is None:
        return 0
    declared = {k.name: k for k in scene.flare_kinds}
    lead = 0
    for name, scale in band.kinds.items():
        kind = declared.get(name)
        if kind is not None and kind.enabled and kind.type == "color_rotate":
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            lead = max(lead, color_rotate_ramp_ms(sel_intensity))
    return lead

# phase_progress ramp per class — the original program's tuned durations
# (config.py phase_*_ramp_ms defaults): "Drop stays short — it's the snap."
# This is now the UNKNOWN-GAP fallback for charge/lull (see _phase_ramp_ms
# below), not the universal default it used to be — it still IS the whole
# story for drop, which is never stretched.
PHASE_RAMP_MS = {"charge": 4000, "lull": 2500, "drop": 400}

# OVERRIDE BLEND — the dynamic half (owner order 2026-08-20, "fix the lull
# ramp"). Legacy (root services/trigger_engine.py's _phase_blend_ramp_ms/
# _blend_factor_for) stretched a charge/lull ramp to the gap to the next
# enabled trigger, so a build always peaked exactly as the next musical
# moment hit. SPECTRA's original port carried only a STATIC half of that
# grammar (models.scene.PhaseBlend, a per-scene optional number) — a
# PORTING GAP, not a deliberate simplification: at the time it was built,
# SPECTRA had no forward trigger schedule to compute a gap against, so the
# dynamic half was left for later. trigger_store now gives it exactly that
# schedule (TriggerEngine._phase_partner_gap_ms), so this closes the actual
# gap instead of leaving the placeholder. Measured on his own room (Dopamine
# repeat capture, 2026-08-20): one lull ran 6040ms, another 900ms, on the
# SAME song — PHASE_RAMP_MS["lull"]=2500 idled for 3.5s on the long one and
# got cut off at 36% on the short one. No single constant can satisfy both,
# so a per-scene static number was RETIRED rather than kept alongside the
# dynamic stretch — see PhaseBlend's own retirement note in
# spectra/models/scene.py for why a knob was deliberately not rebuilt here.
#
# WHAT THE GAP RUNS TO (2026-10-06, drop-detection plan phase 1): a charge's
# gap runs to its own next lull or drop and a lull's to its own next drop,
# whatever flare, scene change or colour change sits between — the PHASE
# PARTNER rule, spectra/services/phase_partner.py. Before it the gap ran to
# the next trigger of any kind, so 35 of his sequence charges peaked at a
# flare inside the build. With no partner ahead the gap is still the next
# trigger of any kind, exactly as before.
#
# His spec, verbatim: "the single blob waiting in lull should reach the
# center just and hang for just a moment, maybe 10% of the lull time,
# before the explosion" — ramp to ~90% of the real gap, then HANG at
# phase_progress=1.0 for the remaining ~10%. The hang is free: nothing
# writes phase_progress again until the next phase event fires, so a ramp
# that finishes early just sits at 1.0 until then.
PHASE_RAMP_HANG_FRACTION = 0.10
PHASE_RAMP_STRETCH_CLASSES = ("charge", "lull")   # drop is never stretched
# Floor on the stretched ramp itself (legacy used the same 200ms floor
# value on its own, differently-shaped gap-120 formula) — guards a gap so
# small that 90% of it would be a near-zero, visually-degenerate glide.
PHASE_RAMP_MIN_MS = 200


def _phase_ramp_ms(event_class: str, gap_ms: Optional[int]) -> int:
    """The class's phase ramp for one fire. gap_ms is the live distance
    (from TriggerEngine._phase_partner_gap_ms) to where this build ends:
    the charge's or lull's own phase partner when it has one, else the
    next trigger this song will actually fire (spectra/services/
    phase_partner.py) — None means the gap is UNKNOWABLE, not merely
    unset: either there's no next trigger for this song (this fire is the
    last one, or nothing is playing), or the event arrived with no SPECTRA
    trigger-schedule context at all (a bridge-classified legacy
    trigger_fired event, or a manual /api/engine/event test-fire — both
    call fire_response_event with no gap_ms, its documented default).
    Falling back to the flat, hand-tuned class default in that case is a
    DOCUMENTED degradation — the honest "nothing to stretch toward" answer
    — never a silent reintroduction of the constant this feature exists to
    replace for the common case.

    NOT the same "gap" minimum dwell reasons about (spectra/services/
    dwell.py, landed the same week) — that module's own docstring has the
    full comparison and the one real interaction between the two (a ramp
    that stretches toward a fire_scene trigger dwell then defers into an
    update effect instead of the switch the build promised); checked
    deliberately, not assumed, since both features touch trigger timing."""
    if (event_class in PHASE_RAMP_STRETCH_CLASSES
            and gap_ms is not None and gap_ms > 0):
        return max(PHASE_RAMP_MIN_MS,
                   round(gap_ms * (1.0 - PHASE_RAMP_HANG_FRACTION)))
    return PHASE_RAMP_MS[event_class]


def _lull_dark_keys(ramp_ms: int, gap_ms: Optional[int],
                    max_dark_s: float) -> dict:
    """THE LULL'S DARK POINT (2026-10-07, the Admiral: "set a max time for
    that portion to 3 seconds ... 17 seconds of expansion and 3 seconds of
    dark"). The two keys a lull-dark effect (fx.device_model.
    LULL_DARK_EFFECTS) is told on its lull arm so it can hold dark for half
    the lull, never longer than `max_dark_s` — the rule itself is
    fx/effects/lull_dark.py's, never re-derived here. The lull's length is
    the real gap to its drop when known; with the gap UNKNOWABLE (see
    _phase_ramp_ms) the flat ramp is all the lull there is, so the dark
    point lands at half of it — exactly where it sat before the rule."""
    if gap_ms is not None and gap_ms > 0:
        lull_s = gap_ms / 1000.0
    else:
        lull_s = ramp_ms / 1000.0
    return lull_dark.keys_for(lull_s, ramp_ms / 1000.0, max_dark_s)


# ── THE LULL HAND-OFF HOOK (module docstring) ─────────────────────────────

@dataclass(frozen=True)
class LullContext:
    """Everything a lull hand-off resolver may read. `virtuals` maps every
    virtual the conductor tracks to the effect type currently showing on
    it; `uri`/`position_ms` are the live song when known (None from a
    preview's scratch responder or a manual test-fire)."""
    scene: Optional[SceneV2]
    intensity: Optional[float]
    gap_ms: Optional[int]
    lull_s: float
    virtuals: Mapping[str, str]
    uri: Optional[str] = None
    position_ms: Optional[int] = None


@dataclass(frozen=True)
class LullHandoff:
    """What a lull is told (fx/effects/lull_handoff.py): `keep` pieces left
    at the half-way mark, `next_effect` per virtual id (absent = the same
    effect / unknown), and the lull's real length in seconds."""
    keep: int = lull_handoff.DEFAULT_KEEP
    next_effect: Mapping[str, str] = field(default_factory=dict)
    lull_s: float = 0.0


LullHandoffResolver = Callable[[LullContext], LullHandoff]

# The process-wide resolver (module docstring: install once, from engine.py,
# so the sequence preview's scratch responders ask the same one).
_installed_resolver: Optional[LullHandoffResolver] = None


def install_lull_handoff_resolver(
        resolver: Optional[LullHandoffResolver]) -> None:
    """Install (or, with None, remove) the process-wide lull hand-off
    resolver. The drop-scene-variety work's plug-in point."""
    global _installed_resolver
    _installed_resolver = resolver


def installed_lull_handoff_resolver() -> Optional[LullHandoffResolver]:
    return _installed_resolver


def _lull_seconds(ramp_ms: int, gap_ms: Optional[int]) -> float:
    """The lull's real length: the gap to its drop when known, else the flat
    ramp — the same reading _lull_dark_keys makes."""
    if gap_ms is not None and gap_ms > 0:
        return gap_ms / 1000.0
    return ramp_ms / 1000.0


def default_lull_handoff(ctx: LullContext) -> LullHandoff:
    """The hand-off with no resolver installed: the Admiral's own "one is
    left at the half way mark", the same effect, the real lull length."""
    return LullHandoff(keep=lull_handoff.DEFAULT_KEEP, next_effect={},
                       lull_s=ctx.lull_s)


# THE FLARE PUNCH's write tap (_punch_lull): the virtuals one flare batch
# actually wrote to, collected by ResponseEngine._jump/_glide while
# _run_kinds runs (a ContextVar, so a concurrent fire's writes never land in
# another batch's set). None outside a batch.
_BATCH_WRITES: ContextVar[Optional[set]] = ContextVar(
    "spectra_flare_batch_writes", default=None)
# ... and whether this batch may punch at all: False while a charge/lull/
# drop event runs its own band (on_event) — the lull's own kinds must not
# hold its own start lit — and carried on a PendingKindBatch it queues.
_PUNCH_OK: ContextVar[bool] = ContextVar("spectra_flare_punch_ok",
                                         default=True)
# ... and whether this batch belongs to a DROP whose colour the drop colour
# change already moved (drop_color_change): its own colour-jump kind then
# skips, named, so a drop lands ONE colour change. Set by on_event for a
# "drop" that took the claim, carried on a PendingKindBatch it queues.
_DROP_COLOUR_DONE: ContextVar[bool] = ContextVar("spectra_drop_colour_done",
                                                 default=False)

# WORD SHAPES (spectra/services/lyric_events.py, plan W0.3): the shape
# action one on_word_shape call is running, so the `word_shape` kind's own
# executor can read the shape id and its form/hold/release without a second
# argument threaded through _execute_band/_run_kinds_inner (the
# lyric_events.ACTIVE pattern, for the same reason: the kind pipeline is
# shared by five classes and must not grow a per-class parameter). None
# outside on_word_shape — and a `word_shape` kind that finds it None writes
# nothing, which is exactly what makes the kind a no-op on a flare band.
WORD_SHAPE_ACTIVE: ContextVar[Optional[Any]] = ContextVar(
    "spectra_word_shape_action", default=None)


def active_word_shape():
    return WORD_SHAPE_ACTIVE.get()


# The shape a PREVIEW draws when nothing names one (the W2.1 picker will).
# "heart" is the plan's own first shape and the one his starting labels
# reach; fx/effects/word_shapes.py owns the id.
PREVIEW_SHAPE = "heart"


@dataclass(frozen=True)
class PreviewWordShape:
    """THE PREVIEW'S SYNTHETIC SHAPE ACTION. A word_shape kind previewed in
    isolation (ResponseEngine.fire_kind, the flare scrubbing preview and its
    live room hold) has no sung word behind it, so there is nothing to read
    a shape id or an envelope off — this stands in, carrying exactly the
    fields _word_shape and on_word_shape read from a real
    lyric_events.WordAction and nothing else. Deliberately NOT a WordAction
    with a fabricated WordHit: a preview must never be mistakable for a
    word that was really sung (a fabricated hit would flow into the show
    log and the live pulse looking real)."""
    shape_id: str
    energy: float
    form_s: float
    hold_s: float
    release_s: float
    # THE ROOM'S LONGEST HOLD (row W4.1) — `word_shape_hold_max_s`, carried
    # so the preview's own sentence can say that the hold it is showing is
    # the room's SHORTEST one. A preview passes `phrase_ms=0.0`, so its
    # `hold_s` is always the clamp's FLOOR (`word_shape_hold_min_s`, 0.8 s)
    # while a real sung phrase holds up to this. The ruler was truthful but
    # silent about that, which is the W4.1 diagnosis's fourth finding. Read
    # off the server like every other number on that ruler
    # (PreviewRuler.tsx's rule: the frontend computes no time of its own).
    #
    # IT CARRIES THE PER-EFFECT HOLD STRETCH TOO (row W4.2): both numbers in
    # that sentence have to come from the same rule, or a Black Hole scene
    # would show a 1.2 s hold and claim a real word holds "up to 2000 ms"
    # when its real ceiling is 3000 ms. `hold_s` is already stretched — it
    # comes straight out of `word_shape_timing` — so the maximum is
    # stretched by the same `device_model.word_shape_hold_x(types)`.
    hold_max_s: float = word_shape_keys.DEFAULT_HOLD_MAX_S


def preview_word_shape(intensity: float, shape: Optional[str] = None,
                       virtuals: Optional[dict] = None,
                       phrase_ms: float = 0.0) -> PreviewWordShape:
    """The synthetic action for a previewed shape at `intensity`, on the
    room's own timing (word_shape_lead_ms' same read, so the preview's
    ruler and its write can never disagree)."""
    types = (None if virtuals is None
             else [st.effect_type for st in virtuals.values()])
    hold_max_s = word_shape_keys.DEFAULT_HOLD_MAX_S
    try:
        from spectra.services.room_controls import (load_room_controls,
                                                    word_shape_timing)
        from fx import device_model
        room = load_room_controls()
        form_s, hold_s, release_s = word_shape_timing(
            intensity, phrase_ms, room, types)
        # The SAME stretch `word_shape_timing` just applied to `hold_s`, so
        # the two numbers the preview's sentence prints can never disagree
        # (row W4.2; `tests/test_word_shape_contract.py` pins this against
        # the one rule's own saturated ceiling rather than against a second
        # hand-written multiply).
        hold_max_s = (float(room.word_shape_hold_max_s)
                      * device_model.word_shape_hold_x(types))
    except Exception:                                    # noqa: BLE001
        logger.exception("word shapes: room controls unreadable — the "
                         "plan's default timing for this preview")
        # DELIBERATELY UNSTRETCHED HERE: this fallback's `hold_s` comes from
        # `default_shape_timing`, which is room-less and does not stretch
        # either, so stretching only the maximum would make the sentence
        # claim a ceiling the shape on screen is not being held to.
        form_s, hold_s, release_s = lyric_events.default_shape_timing(
            intensity, phrase_ms)
    return PreviewWordShape(shape_id=str(shape or PREVIEW_SHAPE),
                            energy=max(0.0, min(1.0, float(intensity))),
                            form_s=form_s, hold_s=hold_s, release_s=release_s,
                            hold_max_s=hold_max_s)


# WORD COLOURS (spectra/services/lyric_events.py): how a word's colour is named
# on its jump, and what a momentary word's release needs. `virtuals` is the
# conductor's own dict at the landing, which a scene fire replaces.
LYRIC_WORD_RUNG = "lyric_word"
LYRIC_IMPRINT_RUNG = "lyric_imprint"


@dataclass(frozen=True)
class LyricMoment:
    virtuals: dict
    originals: list
    active_set_id: Optional[str]
    fade_ms: int
    release_after_s: float


def _is_colour_jump(kind: FlareKind) -> bool:
    return kind.type == "drift_jump" and kind.jump == "color_set"


# How long a drop colour change's claim waits for its drop's own response
# (on_event), past the change's own ramp: the drop follows its colour
# change in the same trigger-clock call (or, after a fade across a
# pre-drop, on the drop's own tick), so a second covers a late tick with
# margin and lets a claim whose drop never fired (a gated response) lapse
# long before the next drop could take it.
DROP_COLOUR_CLAIM_S = 1.0


# The phase effects held back while a house mode's resting look owns the
# room (_drive_phase / rearm_phase): the one-colour Singles (a lull takes
# them to true black) and every strip phase member (the Admiral's call 4,
# 2026-10-11: "hold strip phases back under a house mode" — Melt on House
# Star / House Fish never charges or goes dark under a calm mode).
HOUSE_HELD_PHASE_EFFECTS = (device_model.ONE_COLOUR_EFFECTS
                            | device_model.STRIP_PHASE_EFFECTS)


def _house_owns_the_look() -> Optional[str]:
    """Why a house mode's resting look owns the room right now (so this is
    not a music show), or None. house.scene_deferral is the one statement
    of it — the same predicate that keeps automatic scene picks off a
    resting room. Lazy: house reaches the engine. Never raises; an
    unreadable house reads as no mode, which is today's behaviour."""
    try:
        from spectra.services import house
        return house.scene_deferral()
    except Exception:                                    # noqa: BLE001
        logger.exception("phase drive: house state unreadable — driving")
        return None


def select_band(bands: list[FlareBand], intensity: float) -> Optional[FlareBand]:
    for band in bands:
        if band.intensity_min <= intensity < band.intensity_max:
            return band
        if intensity == band.intensity_max == 1.0:
            return band
    return None


def resolve_lane_picks(band: FlareBand,
                       rng: Random,
                       declared: Optional[dict[str, FlareKind]] = None,
                       intensity: Optional[float] = None,
                       ) -> tuple[list[str], list[dict]]:
    """LANES (owner ask, 2026-08-21): which of a fired band's attached kinds
    actually run THIS fire. band.kind_lanes (models/scene.py FlareBand — its
    field comment has his verbatim words and the zero-migration default)
    groups attached kinds into pools of alternatives; each pool picks
    exactly ONE member per fire, EVEN WEIGHTS (rng.choice — this call is
    the single seam a future per-member weight/curve steers, per his own
    deferral: "later, we might use curves to handle the weighting"), and
    every pool's pick fires together — the legacy _pick_morph_lanes shape
    (services/trigger_engine.py: one weighted pick per lane, all picks
    fire concurrently), re-resolved fresh on every fire exactly like the
    legacy pick, never baked into the scene.

    A kind with no kind_lanes entry is its own one-member pool, so a band
    with an empty kind_lanes (every band predating this field) returns ALL
    of its kinds — byte-identical to the pre-lanes engine. Returns
    (picked kind names IN band.kinds' own insertion order — lanes decide
    WHO fires, never the execution order the same-param precedence
    tie-break reads; pick records for every genuine >1-member pool, for
    the fire record/show log so "why didn't my other colour flare run"
    is a log lookup, not a mystery).

    MINIMUM INTENSITY: with `intensity` given, a kind whose min_intensity
    the fire does not exceed (FlareKind.fires_at) leaves its pool for this
    fire exactly as a disabled one does; the record names it
    (`below_min_intensity`) so "why didn't the flip fire" is a lookup too.
    A solo kind gated this way gets a record of its own."""
    pools: dict[str, list[str]] = {}
    for name in band.kinds:
        lane = band.kind_lanes.get(name)
        # \x00 can't appear in a stored lane name — a collision-proof key
        # for the implicit solo pools.
        pools.setdefault(lane if lane is not None else f"\x00solo:{name}",
                         []).append(name)

    def _enabled(name: str) -> bool:
        if declared is None:
            return True
        kind = declared.get(name)
        return kind is None or kind.enabled

    def _above_min(name: str) -> bool:
        if declared is None or intensity is None:
            return True
        kind = declared.get(name)
        return kind is None or kind.fires_at(intensity)

    picked: set[str] = set()
    records: list[dict] = []
    for lane_key, members in pools.items():
        enabled = [n for n in members if _enabled(n)]
        live = [n for n in enabled if _above_min(n)]
        gated = [n for n in enabled if n not in live]
        if gated:
            records.append({"lane": lane_key, "below_min_intensity": gated,
                            "intensity": round(float(intensity), 4)})
        if not live and gated:
            continue
        if not live:
            # EVERY member of this lane is disabled: the lane fires nothing
            # this time — never a silent substitution of a disabled member,
            # and never a silent nothing either (the record says so, so
            # "why did that lane go quiet" is a log lookup).
            records.append({"lane": lane_key, "picked": None,
                            "pool": list(members), "all_disabled": True})
            continue
        choice = live[0] if len(live) == 1 else rng.choice(live)
        picked.add(choice)
        if len(members) > 1:
            records.append({"lane": lane_key, "picked": choice,
                            "pool": list(members),
                            **({"eligible": live} if len(live) != len(members) else {})})
    return [n for n in band.kinds if n in picked], records


def _kind_would_glide(kind: FlareKind, virtuals: dict) -> bool:
    """Per-KIND core of momentary_switch_would_glide's own smooth gate,
    extracted so the flare scrubbing-preview's live fire schedule
    (spectra/services/flare_preview.kind_lead_ms below — a single kind
    fired in isolation, bypassing band selection entirely, so there is no
    band to loop over) can ask the identical question production asks per
    kind inside a band, without re-approximating the check. True iff `kind`
    is momentary with params AND at least one of those params targets a
    registry-smooth numeric on some live virtual — i.e. _move_params would
    put it in `glides` (a DICE_REROLL_GLIDE_MS ease) rather than `jumps`
    (instant, already finishes at fire time with no lead needed). A
    momentary GAIN's spike is always an instant jump (see _gain) and never
    needs this — only param moves can glide."""
    if kind.type != "momentary" or not kind.params:
        return False
    for pname in kind.params:
        for state in virtuals.values():
            meta = device_model.get_param_meta(state.effect_type, pname)
            mkind, _lo, _hi = binding_resolver.kind_for_meta(meta)
            if (mkind == binding_resolver.KIND_NUMERIC and meta is not None
                    and meta.get("smooth")):
                return True
    return False


def momentary_switch_would_glide(scene: SceneV2, event_class: ResponseClass,
                                 intensity: float, virtuals: dict) -> bool:
    """Read-only peek for trigger_engine's lead-time alignment (his ask: a
    momentary flare's FIRST SWITCH must FINISH on the trigger, then the
    hold, then the flip back after). True iff firing this response class at
    this intensity would land at least one MOMENTARY kind's param on a
    registry-smooth target (see _kind_would_glide, above, for the per-kind
    check this loops). Loops ALL attached kinds, pooled lane alternatives
    included — the possibility-set bound; see color_rotate_lead_ms's own
    LANES note for why that's deliberate."""
    spec = scene.responses.get(event_class)
    band = select_band(spec.bands, intensity) if spec else None
    if band is None:
        return False
    declared = {k.name: k for k in scene.flare_kinds}
    for name in band.kinds:
        kind = declared.get(name)
        if kind is not None and kind.enabled and _kind_would_glide(kind, virtuals):
            return True
    return False


def _band_anchor_ms(band: FlareBand, declared: dict[str, FlareKind]) -> int:
    """The ONE anchor computation both band_trigger_offset_ms (below — the
    tick-level relocation of the whole fire) and _execute_band_locked's own
    PER-KIND stagger (module docstring, "PER-FLARE TRIGGER MOMENT") read —
    factored out so the two can never silently compute two different
    anchors for the same band. The EARLIEST requested moment among the
    band's declared, enabled kinds wins — min over EVERY one of their
    trigger_offset_ms values, ZERO INCLUDED, possibility-set-wide (every
    declared member, pooled lane alternatives included — the possibility-
    set bound, see color_rotate_lead_ms's own LANES note), mirroring
    legacy's own MorphLane min-over-all and _response_switch_lead_ms's
    documented max-lead rule ("the dominant transition lands on the
    trigger, shorter ones bloom a hair early"). A band with no authored
    offset at all — every kind still at the field's untouched default (0)
    — is 0, byte-identical to pre-offset behaviour (every one of his 61
    real flare kinds, re-verified live the day this shipped).

    FIXED 2026-09-16 (spotfx-zero-offset-fires-on-mark): this used to
    filter 0 OUT before taking the min ("min over nonzero"), so a band
    whose only authored offsets were POSITIVE (e.g. [0, +50]) anchored on
    the positive value instead of 0 — tick() delayed the whole fire by
    that amount, and the untouched-0 kind, clamped to delay 0 in
    _execute_band_locked, rode along at that already-delayed moment
    instead of firing on the mark, while its own flare preview kept
    drawing it exactly on the mark (trigger_mark_s never went through this
    function — see flare_preview.trigger_mark_s's own docstring). Zero is
    an ordinary requested moment like any other; excluding it from the min
    only ever made sense when every OTHER candidate was more negative
    (earlier) than it, which the filter got right by accident and broke
    the instant every other candidate was more positive (later). The same
    anchor is where a charge/lull/drop's _drive_phase begins, so a phase
    band starts late only when every enabled kind in it carries a positive
    offset (module docstring, "THE ANCHOR ALSO TIMES A CHARGE/LULL/DROP'S
    PHASE CHOREOGRAPHY")."""
    offsets = [declared[n].trigger_offset_ms for n in band.kinds
               if n in declared and declared[n].enabled]
    return min(offsets) if offsets else 0


def band_trigger_offset_ms(scene: SceneV2, event_class: ResponseClass,
                           intensity: float) -> int:
    """Read-only peek for trigger_engine's FLARE-KIND TRIGGER OFFSET (his
    ask, 2026-08-21 — "make the engine read the offset and work with the
    offset like we had in spot FX"): the authored FlareKind.trigger_offset_ms
    the band this response class would fire at this intensity carries, in
    HIS sign convention (negative = fire earlier, positive = fire later,
    0 = unchanged — see that field's own docstring, models/scene.py).
    tick() relocates a fire_response trigger's target by this value the
    same way #172 relocates a fire_scene trigger's by the trigger's OWN
    trigger_offset_ms field (target = timestamp + offset, lead applied to
    the relocated target) — the same authored number the flare
    scrubbing-preview timeline (flare_preview.trigger_mark_s) already reads
    to place its drawn mark, so dragging that mark retimes the real show
    and the preview identically.

    AGGREGATION when a band attaches more than one kind: this is the ONE
    band-wide relocation the tick-level fire uses (unchanged by PER-FLARE
    TRIGGER MOMENT, module docstring, above — that build only changed what
    happens INSIDE the fire once it lands: see _execute_band_locked). See
    _band_anchor_ms, above, for the exact rule this delegates to. Unlike
    the lead's own drop rule (_response_switch_lead_ms's unconditional
    lead=0 for drops), a DROP band's authored offset IS honoured: that
    rule pins the AUTOMATIC anchor-family lead, not his explicit hand on
    the preview's marker — the preview honours the offset for any kind,
    and the firing path matching the preview is the point of this field
    existing."""
    spec = scene.responses.get(event_class)
    band = select_band(spec.bands, intensity) if spec else None
    if band is None:
        return 0
    declared = {k.name: k for k in scene.flare_kinds}
    return _band_anchor_ms(band, declared)


def kind_lead_ms(kind: FlareKind, intensity: float, virtuals: dict) -> int:
    """The lead ONE kind, fired in isolation (bypassing band selection —
    scale=1.0, matching ResponseEngine.fire_kind's own contract), would need
    if it were the sole contributor to trigger_engine._response_switch_
    lead_ms's own max-of-two-contributors computation. Reused, not
    reapproximated, by the flare scrubbing-preview's live fire loop
    (spectra/services/flare_preview.py) so a previewed kind's own automatic
    lead matches exactly what a real trigger fire would compute for it —
    same DICE_REROLL_GLIDE_MS constant, same color_rotate_ramp_ms function,
    same registry-smoothness check (_kind_would_glide), never a hardcoded
    number or an independently-tuned approximation. Drop's unconditional
    lead=0 branch in _response_switch_lead_ms has no analogue here — a
    flare kind previewed in isolation is never a drop/explosion, only ever
    the momentary/permanent/dice/gain/color_rotate family."""
    lead = 0
    if kind.type == "color_rotate":
        lead = max(lead, color_rotate_ramp_ms(intensity))
    if kind.type == "word_shape":
        # WORD SHAPES (W0.3): the form time IS the lead — the shape must be
        # complete ON the word ("the trigger lands on where the shape is
        # first fully formed"). The real fire's lead comes from the
        # PLANNER (WordAction.transition_ms, which is the same number for
        # the same Energy), not from here: a sung word is the only thing
        # that fires this kind, and it arrives with its own timing already
        # worked out. This branch exists for the PREVIEW, which fires the
        # kind in isolation with no word, and so has to ask the room.
        lead = max(lead, word_shape_lead_ms(intensity, virtuals))
    if _kind_would_glide(kind, virtuals):
        lead = max(lead, DICE_REROLL_GLIDE_MS)
    return lead


def words_band_draws(scene: Optional[SceneV2], intensity: float) -> bool:
    """Could a sung word at this Energy actually DRAW a shape on this scene?
    Read-only peek for the PLANNER (W0.3 round-2 review, 2026-11-16): True
    when the scene's Words section has a band covering `intensity` that
    attaches an enabled `word_shape` kind which fires at that intensity.

    WHY THE PLANNER ASKS AT ALL. A word that reaches a shape and a colour
    set has to choose one, and the choice decides its TIMING — a shape
    fires `form_s` (0.5-0.9 s) early, a colour its own `transition_ms_for`
    (0.15-3 s). Deciding at the fire is too late: the lead has already
    passed, and the colour would have to make do with whatever the shape's
    lead left it. So the planner asks here, and a word that cannot be drawn
    is planned as the ordinary colour word it is (lyric_events.plan_words).

    THE POSSIBILITY SET, like every other forward peek in this module
    (color_rotate_lead_ms' own note): a shape kind POOLED in a lane may
    lose the fire-time roll, and this still answers True — the pick is
    random and re-resolved at fire time, so no peek can know the winner.
    A word that then loses the roll does whatever its lane-mate does, which
    is the Words band's own behaviour and what he chose by pooling them.
    The min_intensity and `enabled` gates ARE applied, because those are
    static facts about the kind rather than a roll."""
    spec = None if scene is None else (scene.responses or {}).get("word")
    band = select_band(spec.bands, intensity) if spec else None
    if band is None:
        return False
    declared = {k.name: k for k in scene.flare_kinds}
    return any(
        kind is not None and kind.type == "word_shape" and kind.enabled
        and kind.fires_at(intensity)
        for kind in (declared.get(name) for name in band.kinds))


def word_shape_lead_ms(intensity: float, virtuals: Optional[dict] = None,
                       phrase_ms: float = 0.0) -> int:
    """The form time, in ms, for a word at `intensity` Energy on the room's
    own settings — the LEAD a word_shape kind takes (positive = earlier).
    `virtuals` narrows the per-effect minimum to what is actually showing
    (fx.device_model.word_shape_form_min_s); None asks for the conservative
    global maximum. Never raises: unreadable room controls fall back to the
    plan's own defaults, exactly as every other room read here does."""
    types = (None if virtuals is None
             else [st.effect_type for st in virtuals.values()])
    try:
        from spectra.services.room_controls import load_room_controls, word_shape_timing
        form_s, _hold_s, _release_s = word_shape_timing(
            intensity, phrase_ms, load_room_controls(), types)
    except Exception:                                    # noqa: BLE001
        logger.exception("word shapes: room controls unreadable — the "
                         "plan's default form")
        form_s, _hold_s, _release_s = lyric_events.default_shape_timing(
            intensity, phrase_ms)
    return int(round(form_s * 1000.0))


# The three anchor families (his ruling, settled 2026-08-20, data/drops-
# still-fire-early-star-does-not-explode — never reinvented, only applied):
# a MOMENTARY FLARE anchors its first switch's END to the mark; a SCENE
# TRANSITION anchors its MIDDLE; a DROP/explosion anchors its START and
# therefore takes NO lead at all. These are the names this codebase uses
# for them wherever a surface has to report which one is in force.
ANCHOR_SWITCH_END = "switch_end"
ANCHOR_TRANSITION_MIDDLE = "transition_middle"
ANCHOR_DROP_START = "drop_start"


def kind_attached_classes(scene: SceneV2, kind_name: str) -> set[str]:
    """Every response class whose bands attach `kind_name`. A kind is
    declared once per scene (scene.flare_kinds) and attached to any number
    of bands across any number of classes, so "which anchor rule governs
    this kind" is a question about its ATTACHMENTS, never about its own
    `type` — see kind_anchor_rule below for why that distinction is
    load-bearing rather than pedantic. Empty means declared but attached
    nowhere (his data's common case: a script declares a kind, a human
    attaches it later from the lane rack)."""
    classes: set[str] = set()
    for event_class, spec in (scene.responses or {}).items():
        for band in (spec.bands if spec else []):
            if kind_name in band.kinds:
                classes.add(event_class)
    return classes


def kind_anchor_rule(scene: SceneV2, kind: FlareKind) -> str:
    """Which of the anchor families above governs a fire of THIS kind, from
    the classes its bands actually attach it to.

    The distinction this exists to make: trigger_engine._response_switch_
    lead_ms decides the anchor from the EVENT CLASS of the fire
    (`event_class == "drop"` returns 0 unconditionally, ahead of every
    other branch), while kind_lead_ms above is class-BLIND — it answers
    "what would this kind need if the momentary END-anchor rule applied."
    kind_lead_ms's own docstring justified that with "a flare kind
    previewed in isolation is never a drop/explosion, only ever the
    momentary/permanent/dice/gain/color_rotate family" — true of the kind's
    TYPE and irrelevant to the question, because a momentary kind attached
    to a DROP band fires under the drop rule. Before 2026-08-27 the flare
    scrubbing-preview took kind_lead_ms unconditionally, so such a kind
    previewed as firing DICE_REROLL_GLIDE_MS early while production fired
    it with zero lead: the preview lying about when his flare lands, which
    is the one thing the preview exists not to do. Latent rather than
    live in his stored data (no real drop band attaches a qualifying kind
    today) — closed here for the same reason _response_switch_lead_ms made
    its own drop branch unconditional rather than resting on that fact.

    ONLY-drop attachments take the drop rule; any non-drop attachment (and
    "attached nowhere", the isolated case) keeps the momentary END-anchor
    rule, which is the conservative reading: a mixed kind really does fire
    early under its flare/charge/lull bands, and reporting the lead it
    takes there is honest as long as the drop exception is named alongside
    it (spectra/services/flare_preview.py reports both fields)."""
    classes = kind_attached_classes(scene, kind.name)
    if classes and classes == {"drop"}:
        return ANCHOR_DROP_START
    return ANCHOR_SWITCH_END


class ResponseEngine:
    def __init__(
        self, *,
        conductor,
        executor,
        rng: Random | None = None,
        clock: Callable[[], float] = time.monotonic,
        broadcast: Callable[[dict], Awaitable[None]] | None = None,
        genre_bucket: Callable[[], Optional[str]] | None = None,
        sequencer_config: Callable[[], Any] | None = None,
        curve_profiles: Callable[[], dict] | None = None,
        eligible_sets: Callable[[SceneV2, float], dict[str, Optional[float]]] | None = None,
        set_card: Callable[[str], Any] | None = None,
        room_load: Callable[[], color_journey.RoomColorState] | None = None,
        room_save: Callable[[color_journey.RoomColorState], None] | None = None,
        room_controls: Callable[[], Any] | None = None,
        song_position: Callable[[], tuple[Optional[str], Optional[int]]] | None = None,
        flare_blocked: Callable[[], frozenset] | None = None,
        room_energy: Callable[[], Optional[float]] | None = None,
        drop_energy: Callable[[], Optional[float]] | None = None,
        drop_colour_pool: Callable[[SceneV2, float], dict] | None = None,
        set_wheel: Callable[[str], Any] | None = None,
        group_ids_by_set: Callable[[], dict] | None = None,
    ) -> None:
        self.conductor = conductor
        # THE DROP COLOUR CHANGE (drop_color_change; spectra/services/
        # drop_colour.py is the pick): the automatic pool for a scene at an
        # intensity ({set_id: ColorWheelPosition}), one set's wheel position
        # (the set showing may be outside the pool), and the reverse group
        # lookup the selector's group curves read. Lazy defaults, like every
        # other injectable here; `_drop_colour_claim_until` is the "one
        # colour change per drop" claim (_take_drop_colour_claim).
        self._drop_colour_pool = drop_colour_pool or self._default_drop_colour_pool
        self._set_wheel = set_wheel or self._default_set_wheel
        self._group_ids_by_set = group_ids_by_set or self._default_group_ids_by_set
        self._drop_colour_claim_until: Optional[float] = None
        # WORD COLOURS: the last set a word used, which the chooser avoids.
        self._last_lyric_set_id: Optional[str] = None
        # THE PULSE-FLASH AND SHOCKWAVE FLOORS read Energy right now
        # (spectra/services/energy.py; engine.py wires bridge.intensity()):
        # the flash the present, the Shockwave — decided at a drop — with
        # the look-ahead (`drop_energy`, falling back to `room_energy`).
        # None — scratch engines, the previews — is "unknown", which is
        # never gated (_drop_shock_keys).
        self._room_energy = room_energy or (lambda: None)
        self._drop_energy = drop_energy
        # FLARES OFF (the Light Show, spectra/services/show_mods.py): the
        # virtuals no flare kind may write to right now. engine.py and the
        # live preview hold (flare_preview_hold) wire the show's switches;
        # None — an engine that drives no real light, such as the preview's
        # dark timeline — = none.
        self._flare_blocked = flare_blocked or (lambda: frozenset())
        # THE LULL HAND-OFF HOOK: the live song for a resolver's LullContext
        # (engine.py wires the bridge); a per-instance resolver override for
        # tests (production installs one process-wide —
        # install_lull_handoff_resolver).
        self._song_position = song_position or (lambda: (None, None))
        self.lull_handoff_resolver: Optional[LullHandoffResolver] = None
        self.executor = executor
        self._rng = rng or Random()
        self._clock = clock
        self._broadcast = broadcast or self._no_broadcast
        self._genre_bucket = genre_bucket or (lambda: None)
        self._sequencer_config = sequencer_config or self._default_sequencer_config
        self._curve_profiles = curve_profiles or self._default_curve_profiles
        self._eligible_sets = eligible_sets or self._default_eligible_sets
        self._set_card = set_card or self._default_set_card
        self._room_load = room_load or color_journey.load_room
        self._room_save = room_save or color_journey.save_room
        # Lazy on purpose (never a module-level `room_controls` import in
        # this file): `room_controls` above is a constructor PARAMETER, so
        # any reference to that name inside __init__ is this parameter, not
        # a module. `self._room_controls()` only imports the real module
        # the first time it's actually CALLED (_default_room_controls,
        # below) — same shape as DriftConductor's own `_room_controls`.
        # ResponseEngine is itself built at spectra/services/engine.py's
        # MODULE IMPORT TIME (`responses = ResponseEngine(...)`), which is
        # exactly the constraint that broke the reverted PR #142: it bound
        # `self._room_controls_load = room_controls_load or
        # room_controls.load_room_controls` — a real module attribute
        # access — inside __init__ itself, so the eager access ran at
        # import time. AGENTS.md's light-mode-fix-import-crash entry has
        # the full incident writeup.
        self._room_controls = room_controls or self._default_room_controls

        self.surges: deque[dict] = deque(maxlen=SURGE_LOG_LIMIT)
        # PendingRelease entries (see the dataclass) — every momentary spike
        # awaiting its return to the carried baseline. hold_s is the CHOSEN
        # HOLD (kind.hold_ms or the PULSE_HOLD_S default) so different kinds
        # in the same surge can hold for different lengths; fire_seq makes
        # each release owned by the fire that created it; instant=True
        # (toggle AND sign-control params — module docstring, "RELEASE
        # OWNERSHIP") forces flush_releases to JUMP the entry back rather
        # than glide it; every other entry glides over PULSE_RELEASE_S.
        self._pending_releases: list[PendingRelease] = []
        # Monotonic per-engine fire counter — stamped onto every entry a
        # fire arms (ownership), bumped by _begin_fire at the top of
        # _execute_band/fire_kind/run_kind_batch.
        self._fire_seq = 0
        # The fires whose writes are still going out — their entries belong
        # to them alone until _end_fire (module docstring, "RELEASE
        # OWNERSHIP").
        self._fires_in_flight: set[int] = set()
        # (virtual_id, original_gradient, dwell_s, fade_ms) — the colour
        # ROTATE-AND-BACK flare's OWN release queue, separate from
        # _pending_releases: its fade-back duration is itself
        # intensity-scaled per fire (color_rotate_fade_ms), where every
        # other momentary kind's release shares one fixed PULSE_RELEASE_S
        # — the two can't share flush_releases' hardcoded duration. See
        # _color_rotate's own docstring.
        self._pending_color_rotates: list[tuple[str, str, float, int]] = []
        self._phase_armed: Optional[str] = None  # "charge"|"lull" awaiting payoff
        # WORD SHAPES (W0.3): the LAST seq this engine wrote — a record for
        # the fire record, never the source. The counter itself is
        # word_shape_keys.next_seq(), ONE clock-seeded source for the whole
        # process (row W4.1): a per-engine counter made the preview's fresh
        # scratch engine write 1 on every lap, so only its first lap ever
        # edged, and a persisted 1 swallowed the first sung word after a
        # restart. 0 means this engine has written none.
        self._last_word_shape_seq = 0
        # ... and when the last DROP this engine armed stops counting as
        # "a drop is happening" for P3 A's skip (phase_armed below). A drop
        # arms no phase of its own (_drive_phase sets _phase_armed only for
        # charge/lull — a drop is one-shot), so its own window is stamped
        # here instead of inferred.
        self._drop_armed_until = 0.0
        # The virtuals the armed LULL actually reached (a house-withheld or
        # flares-off virtual is not among them) — where a flare may punch
        # through the lull's dark (_punch_lull).
        self._lull_vids: frozenset = frozenset()
        # PER-FLARE TRIGGER MOMENT (module docstring, above): kind batches a
        # fire staggered to a later moment than the band's own anchor —
        # claimed and cleared in one call (take_kind_batch_schedule), same
        # "claim once" shape as take_release_schedule.
        self._pending_kind_batches: list[PendingKindBatch] = []
        # Every batch's OUTCOME (landed / skipped_* / error), bounded like
        # `surges` — note_kind_batch is the one writer.
        self.kind_batch_log: deque[dict] = deque(maxlen=SURGE_LOG_LIMIT)

    # ── the event ────────────────────────────────────────────────────────────

    async def on_event(self, event_class: ResponseClass,
                       intensity: float, gap_ms: Optional[int] = None, *,
                       anchor_relocated: bool = False,
                       pre_drop: Optional[pre_drop_play.PreDropCandidate] = None
                       ) -> dict:
        """`pre_drop` (a lull only): the sequence's pre-drop that may play
        (spectra/services/pre_drop_play.py) — decided in _drive_phase
        against the scene showing, named in the record's
        `phase.pre_drop`.

        `anchor_relocated` is True only for a fire whose start the caller
        already moved to the band's anchor (module docstring, "ONLY A FIRE
        ALREADY RELOCATED BY THE ANCHOR STAGGERS") — the one path whose
        kinds each land at their own moment. False fires the band
        atomically.

        _drive_phase runs first, at this fire's start — which on a
        relocated fire is the band's anchor — so a charge/lull/drop's
        choreography begins late only when EVERY enabled kind in the band
        (pooled alternatives included) carries a positive offset; one
        untouched-0 kind anchors it on the mark (module docstring, "THE
        ANCHOR ALSO TIMES A CHARGE/LULL/DROP'S PHASE CHOREOGRAPHY")."""
        scene = self.conductor.scene
        started_at = self._clock()
        record: dict[str, Any] = {
            "at": started_at, "class": event_class,
            "intensity": round(intensity, 4),
        }
        # THE DROP COLOUR CHANGE already moved this drop's colour: taken by
        # every drop, band or not, so a claim never outlives its own drop;
        # the band's colour jump then skips (one colour change per drop).
        colour_done = event_class == "drop" and self._take_drop_colour_claim()
        if colour_done:
            record["drop_colour_done"] = True
        if scene is None:
            record["result"] = "no_active_scene"
            self.surges.append(record)
            return record
        phase_driven = False
        if event_class in PHASE_RAMP_MS:
            record["phase"] = await self._drive_phase(event_class, gap_ms,
                                                      intensity,
                                                      pre_drop=pre_drop,
                                                      colour_landed=colour_done)
            phase_driven = bool(record["phase"]["targets"])
        spec = scene.responses.get(event_class)
        band = select_band(spec.bands, intensity) if spec else None
        if spec is None or band is None:
            record["result"] = ("phase_only" if phase_driven
                                else "no_class" if spec is None
                                else "no_band")
            self.surges.append(record)
            if phase_driven:
                await self._broadcast({"type": "surge", **record})
            return record
        record["band"] = {"intensity_min": band.intensity_min,
                          "intensity_max": band.intensity_max}
        punch_token = _PUNCH_OK.set(event_class not in PHASE_RAMP_MS)
        colour_token = _DROP_COLOUR_DONE.set(colour_done)
        try:
            await self._execute_band(scene, band, intensity, record,
                                     started_at=started_at,
                                     anchor_relocated=anchor_relocated)
        finally:
            _DROP_COLOUR_DONE.reset(colour_token)
            _PUNCH_OK.reset(punch_token)
        self.surges.append(record)
        await self._broadcast({"type": "surge", **record})
        return record

    async def on_word_shape(self, action) -> dict:
        """THE WORDS SECTION (Word Shapes plan W0.3, 2026-11-15 — the
        Admiral's Q2 A: "a fifth response section, Words, with its own
        Energy bands and lanes; only a sung word fires it"). Runs the
        showing scene's `responses["word"]` at the sung word's own Energy
        exactly as on_event runs any class: band by intensity, lanes
        resolved, every picked kind executed through _run_kinds_inner. A
        colour kind pooled in the band therefore fires as it would
        anywhere, which is how a shape word recolours the room (his Q5 A:
        "a colour kind may be pooled beside the shape").

        THREE DELIBERATE DIFFERENCES from on_event, each because a word is
        not a phase:
          * no _drive_phase and no PHASE_RAMP_MS lookup — the phase
            machinery never sees "word" (models/scene.py's own note), so a
            Words band arms no charge/lull/drop choreography;
          * no drop-colour claim — a word is not a drop;
          * the flare PUNCH stays ALLOWED (_PUNCH_OK True, set explicitly
            rather than left to the default). The reason on_event suppresses
            it for a charge/lull/drop — "a phase's own band must not hold
            its own start lit" — simply does not apply to a word. In
            practice it is unreachable today: P3 A skips a shape word
            outright while a charge, lull or drop is armed
            (engine.fire_lyric_shape_event), so a shape never lands inside
            a lull's dark to punch through it. Allowed-but-unreachable is
            the honest state, and the one to revisit if P3 A is ever
            relaxed.
        THE FIRE RUNS ATOMICALLY (anchor_relocated False), and that is a
        STATED LIMIT, not an oversight (W0.3 review, 2026-11-16): the
        trigger clock relocates the whole word by its form, so the band's
        kinds all land together on the word and A KIND'S OWN
        `trigger_offset_ms` IS NOT APPLIED HERE. A word has one moment —
        the sung word — and the one lead that matters is the form, which
        has to land the shape on it; a per-kind stagger would move a kind
        off the word it exists to coincide with. The preview is kept
        consistent (flare_preview.build_timeline draws a word_shape kind's
        mark at offset 0) and scene_store.scene_warnings names a non-zero
        offset on a Words band, so the field is never silently inert.

        THE SHAPE RIDES A CONTEXTVAR (WORD_SHAPE_ACTIVE, the
        lyric_events.ACTIVE pattern) rather than a parameter: _run_kinds_
        inner is shared by five classes and must not grow a per-class
        argument. _word_shape reads it; a `word_shape` kind reached from
        any other class finds it unset and writes nothing.

        `action` is a lyric_events.WordAction with VERDICT_SHAPE (the real
        path) or the preview's synthetic equivalent — anything carrying
        shape_id / energy / form_s / hold_s / release_s."""
        scene = self.conductor.scene
        started_at = self._clock()
        intensity = max(0.0, min(1.0, float(getattr(action, "energy", 0.0))))
        shape = getattr(action, "shape_id", None)
        record: dict[str, Any] = {
            "at": started_at, "class": "word", "intensity": round(intensity, 4),
            "shape": shape}
        if scene is None:
            record["result"] = "no_active_scene"
            self.surges.append(record)
            return record
        spec = scene.responses.get("word")
        band = select_band(spec.bands, intensity) if spec else None
        if spec is None or band is None:
            record["result"] = "no_class" if spec is None else "no_band"
            self.surges.append(record)
            return record
        record["band"] = {"intensity_min": band.intensity_min,
                          "intensity_max": band.intensity_max}
        shape_token = WORD_SHAPE_ACTIVE.set(action)
        punch_token = _PUNCH_OK.set(True)
        try:
            await self._execute_band(scene, band, intensity, record,
                                     started_at=started_at)
        finally:
            _PUNCH_OK.reset(punch_token)
            WORD_SHAPE_ACTIVE.reset(shape_token)
        self.surges.append(record)
        await self._broadcast({"type": "surge", **record})
        return record

    async def _execute_band(self, scene: SceneV2, band: FlareBand,
                            intensity: float, record: dict[str, Any], *,
                            started_at: Optional[float] = None,
                            anchor_relocated: bool = False) -> None:
        """Run every kind attached to an already-selected band at `intensity`
        and fold the results into `record` — the shared tail of on_event
        (a genuine flare/charge/lull/drop) and on_update's placeholder
        double-intensity flare (below), factored out so the two can never
        drift into two different executions of "what a band does".

        "Run every kind" is post-LANE-PICK since 2026-08-21: resolve_lane_
        picks (above) first drops every pooled alternative that lost this
        fire's per-lane roll — a band with no kind_lanes pools is
        unaffected (all attached kinds survive the resolve, the pre-lanes
        behaviour, byte-identical for every band that predates the field).

        `started_at` is the fire's START on this engine's clock — what every
        staggered batch's due_at is measured from (None = now).
        `anchor_relocated` decides whether the band staggers at all (see
        _execute_band_locked)."""
        if started_at is None:
            started_at = self._clock()
        fire_seq = self._begin_fire()
        try:
            await self._execute_band_locked(scene, band, intensity, record,
                                            started_at, fire_seq,
                                            anchor_relocated)
        finally:
            self._end_fire(fire_seq)

    def _begin_fire(self) -> int:
        """A new fire's own seq, marked in flight until _end_fire."""
        self._fire_seq += 1
        self._fires_in_flight.add(self._fire_seq)
        return self._fire_seq

    def _end_fire(self, fire_seq: int) -> None:
        """Safety net (nothing this fire pushed stays unstamped), then hand
        its entries to take_release_schedule."""
        self._arm_pending(fire_seq=fire_seq)
        self._fires_in_flight.discard(fire_seq)

    async def _execute_band_locked(self, scene: SceneV2, band: FlareBand,
                                   intensity: float, record: dict[str, Any],
                                   started_at: float, fire_seq: int,
                                   anchor_relocated: bool = False) -> None:
        """PER-FLARE TRIGGER MOMENT (module docstring, "PER-FLARE TRIGGER
        MOMENT"): on a fire NOT already relocated by the band's anchor
        (`anchor_relocated` False — every path but trigger_engine.tick()'s
        fire_response dispatch and its drop-sequence preview) the band
        fires atomically, one _run_kinds over every attached kind, exactly
        as before the stagger existed. On a relocated fire it splits the
        band's already lane-picked, enabled kinds by
        each one's own delay relative to the band's anchor
        (_band_anchor_ms — the SAME value band_trigger_offset_ms already
        used to relocate the whole fire at tick() time, so the two never
        disagree). The delay-0 group — every kind whose own
        trigger_offset_ms sits AT the anchor, which is every kind whenever
        none of them authored one — runs _run_kinds INLINE, folding
        straight onto `record` exactly as this method always did; any
        OTHER delay is queued as a PendingKindBatch for services/engine.py
        to schedule later, off the SAME shape take_release_schedule
        already established for momentary releases, due at `started_at`
        plus its delay (never measured from the end of the inline burst)
        and named on `record["deferred_kinds"]`.

        What this now promises (fixed 2026-09-16,
        spotfx-zero-offset-fires-on-mark): every kind's real moment
        relative to the nominal trigger equals its own trigger_offset_ms,
        because _band_anchor_ms's min is taken over EVERY declared offset,
        zero included — an all-positive band (e.g. [0, +50]) anchors on 0,
        not on its positive value, so an untouched-0 kind's delay is
        genuinely 0 relative to the (unrelocated) mark rather than 0
        relative to an already-delayed moment. Before the fix, filtering
        zero out of the min ("min over nonzero") anchored an all-positive
        band on its positive value instead, and a 0-offset kind — clamped
        by max(0, ...) — rode that later moment while its own flare
        preview still drew it exactly on the mark."""
        declared = {k.name: k for k in scene.flare_kinds}
        picked_names, lane_picks = resolve_lane_picks(band, self._rng, declared,
                                                      intensity)
        if lane_picks:
            record["lane_picks"] = lane_picks
        # Second, independent gate: resolve_lane_picks already dropped every
        # disabled kind (and every kind below its minimum intensity) from
        # its pool, but this list is what actually runs — checked here on
        # its own rather than trusted to the pick above (the "check each
        # choke point individually, never by family" rule).
        attached = [(declared[n], band.kinds[n]) for n in picked_names
                    if declared[n].enabled and declared[n].fires_at(intensity)]
        if not anchor_relocated:
            record.update(await self._run_kinds(scene, attached, intensity,
                                                fire_seq))
            return
        anchor_ms = _band_anchor_ms(band, declared)
        now_kinds: list[tuple[FlareKind, float]] = []
        deferred: dict[int, list[tuple[FlareKind, float]]] = {}
        for kind, scale in attached:
            # anchor_ms is the min over EVERY declared kind's offset (zero
            # included, _band_anchor_ms's own docstring), so no attached
            # kind's own offset can fall below it — delay_ms is always >= 0
            # by construction; max(0, ...) is a defensive floor, not a live
            # clamp.
            delay_ms = max(0, kind.trigger_offset_ms - anchor_ms)
            if delay_ms == 0:
                now_kinds.append((kind, scale))
            else:
                deferred.setdefault(delay_ms, []).append((kind, scale))

        record.update(await self._run_kinds(scene, now_kinds, intensity,
                                            fire_seq))

        lyric = lyric_events.active()
        if lyric is not None and lyric.result is None and any(
                _is_colour_jump(kind) for kinds in deferred.values() for kind, _s in kinds):
            lyric.result = lyric_events.RESULT_STAGGERED
        if deferred:
            record["deferred_kinds"] = [
                {"name": kind.name, "type": kind.type, "delay_ms": delay_ms}
                for delay_ms, kinds in sorted(deferred.items())
                for kind, _scale in kinds]
        for delay_ms, kinds in sorted(deferred.items()):
            self._pending_kind_batches.append(PendingKindBatch(
                scene=scene, kinds=kinds, intensity=intensity,
                due_at=started_at + delay_ms / 1000.0,
                fire_seq=fire_seq, delay_ms=delay_ms,
                punch=_PUNCH_OK.get(),
                drop_colour_done=_DROP_COLOUR_DONE.get(),
                lyric=lyric_events.active()))

    async def _jump(self, vid: str, effect_type: str, params: dict):
        """Every write this engine makes goes through here (or _glide): the
        executor's own jump, noted for THE FLARE PUNCH's write tap."""
        writes = _BATCH_WRITES.get()
        if writes is not None:
            writes.add(vid)
        return await self.executor.jump(vid, effect_type, params)

    async def _glide(self, vid: str, effect_type: str, params: dict,
                     *args, **kwargs):
        writes = _BATCH_WRITES.get()
        if writes is not None:
            writes.add(vid)
        return await self.executor.glide(vid, effect_type, params,
                                         *args, **kwargs)

    async def _run_kinds(self, scene: SceneV2,
                         attached: list[tuple[FlareKind, float]],
                         intensity: float, fire_seq: int) -> dict[str, Any]:
        """One flare batch (_run_kinds_inner), then THE FLARE PUNCH: a strip
        the batch actually wrote to punches through a running lull's dark
        (_punch_lull). Every batch — inline, a staggered PendingKindBatch,
        the dwell deferral's update flare, the preview — runs through
        here, so they all punch alike."""
        token = _BATCH_WRITES.set(set())
        try:
            result = await self._run_kinds_inner(scene, attached, intensity,
                                                 fire_seq)
            written = set(_BATCH_WRITES.get() or ())
        finally:
            _BATCH_WRITES.reset(token)
        punch = (await self._punch_lull(written, attached)
                 if _PUNCH_OK.get() else None)
        if punch:
            result["flare_punch"] = punch
        return result

    async def _punch_lull(self, written: set,
                          attached: list[tuple[FlareKind, float]]
                          ) -> Optional[dict]:
        """A FLARE IN THE LULL'S DARK PUNCHES THROUGH (the Admiral's answer
        5, 2026-10-11; fx/effects/lull_dark.py's flare punch section is the
        binding statement). While the room's armed phase is a lull, every
        FLARE_PUNCH_EFFECTS virtual the batch WROTE TO — and that the lull
        actually reached (not house-withheld, not flares off) — gets one
        instant poke: `flare_punch` (self-resetting, the burst_rockets
        shape) and `flare_punch_hold_s`, the longest momentary hold among
        the batch's kinds (PULSE_HOLD_S when none). The members are every
        strip phase effect and, since the strip phase plan's phase 5, the
        crystal's Black Hole and Squiggles and the Pulse singles — so one
        flare lights every dark fixture it touched together. A batch that
        wrote nothing to a member (a Big Fish, a Sauron surge) punches
        nothing; a Pulse flash/flip punches only the Singles it wrote to.
        Never in the param registry."""
        if self._phase_armed != "lull" or not written:
            return None
        targets = []
        states = self._flare_states()
        for vid in sorted(written & self._lull_vids):
            state = states.get(vid)
            if (state is not None and state.effect_type
                    in device_model.FLARE_PUNCH_EFFECTS):
                targets.append((vid, state.effect_type))
        if not targets:
            return None
        holds = [k.hold_ms / 1000.0 if k.hold_ms else PULSE_HOLD_S
                 for k, _s in attached if k.type == "momentary"]
        hold_s = round(max(holds) if holds else PULSE_HOLD_S, 3)
        for vid, effect_type in targets:
            await fx_executor.tell(self.executor, vid, effect_type,
                                   {lull_dark.PUNCH_KEY: 1,
                                    lull_dark.PUNCH_HOLD_KEY: hold_s})
        return {"virtuals": [vid for vid, _et in targets], "hold_s": hold_s}

    async def _run_kinds_inner(self, scene: SceneV2,
                               attached: list[tuple[FlareKind, float]],
                               intensity: float, fire_seq: int
                               ) -> dict[str, Any]:
        """The fixed dice -> permanent -> momentary -> gain -> colour
        pipeline (the legacy reroll -> patch -> gain -> colour pass,
        generalized) over exactly `attached` — already lane-picked, already
        enabled kinds sharing one delay relative to the band's own anchor.
        Returns the fields _execute_band_locked folds onto its outer
        record; a PendingKindBatch's own deferred run (run_kind_batch,
        below) calls this again, unchanged, for its own later subset.
        Ordering here governs collisions WITHIN one call only — two kinds
        the caller staggered into DIFFERENT calls are deliberately
        reordered in real time (module docstring, "PER-FLARE TRIGGER
        MOMENT"), which is the whole point of giving them independent
        moments."""
        # Fixed execution order (the legacy reroll → patch → gain → colour
        # pass, generalized): dice first so explicit param kinds override
        # same-key rolls; permanent params before momentary so a spike on
        # the same param returns to the just-carried point; gains read the
        # carried brightness; colour jump then colour rotate last so a
        # rotate (if ever attached alongside a jump) has the last word on
        # `gradient` — rotate never conflicts with any of the param/gain
        # kinds above it (gradient is never a device_model registry param,
        # so it never enters their shared jumps/glides dicts — see
        # _color_rotate's own docstring on shape/colour concurrency).
        dice = [(k, s) for k, s in attached
                if k.type == "drift_jump" and k.jump == "dice"]
        moves = sorted(((k, s) for k, s in attached if k.params),
                       key=lambda ks: ks[0].type != "permanent")
        gains = sorted(((k, s) for k, s in attached
                        if k.type in ("momentary", "permanent")
                        and k.gain != 1.0),
                       key=lambda ks: ks[0].type != "permanent")
        colours = [(k, s) for k, s in attached
                   if k.type == "drift_jump" and k.jump == "color_set"]
        rotates = [(k, s) for k, s in attached if k.type == "color_rotate"]
        bursts = [(k, s) for k, s in attached if k.type == "firework_burst"]
        rushes = [(k, s) for k, s in attached if k.type == "blob_rush"]
        flashes = [(k, s) for k, s in attached if k.type == "pulse_flash"]
        flips = [(k, s) for k, s in attached if k.type == "pulse_flip"]
        bigs = [(k, s) for k, s in attached if k.type == "big_fish"]
        surges = [(k, s) for k, s in attached if k.type == "sauron_surge"]
        shapes = [(k, s) for k, s in attached if k.type == "word_shape"]

        carry: dict[tuple[str, str], Any] = {}
        jumps: dict[str, dict[str, Any]] = {}    # vid → params, instant
        glides: dict[str, dict[str, Any]] = {}   # vid → params, eased (registry smooth params — dice re-rolls and explicit patches alike)
        kind_records: list[dict] = []
        result: dict[str, Any] = {}

        if dice:   # one fresh roll per batch, however many dice kinds share it
            kind, scale = dice[0]
            kind_records.append({
                "name": kind.name, "type": kind.type, "jump": "dice",
                "scale": scale,
                "rolled": self._reroll(scene, intensity, jumps, glides, carry)})
        for kind, scale in moves:
            kind_records.append({
                "name": kind.name, "type": kind.type, "scale": scale,
                "moved": self._move_params(kind, scale, jumps, glides, carry,
                                           fire_seq)})
        # An explicit param-patch kind (moves, above — the legacy
        # reroll→patch precedence) targeting the same param on the same
        # event must still win over a dice re-roll: since _move_params now
        # sorts into jumps/glides by the same smooth verdict dice used for
        # that param, the patch's dict.update() naturally overwrites dice's
        # value in whichever dict both land in (no cross-dict race is
        # possible — smooth is a static per-param registry lookup, so dice
        # and a patch on the same param always agree which dict it's in).
        # This cleanup is now a defensive no-op kept for exactly the case
        # that invariant breaks: any pname that landed in jumps can't also
        # be a live glide target.
        for vid, patched in jumps.items():
            for pname in patched:
                glides.get(vid, {}).pop(pname, None)
        # The hold clock for each spiked (virtual, param) starts the moment
        # ITS OWN write has gone out (_arm_pending right after each write)
        # — never when on_event returns (module docstring, "RELEASE
        # OWNERSHIP"): in a serial burst a later virtual's spike lands
        # later, and its hold must be measured from there.
        for vid, params in glides.items():
            state = self.conductor.virtuals.get(vid)
            if state is not None and params:
                await self._glide(
                    vid, state.effect_type, params, DICE_REROLL_GLIDE_MS)
                self._arm_pending(vid, params, fire_seq=fire_seq)
        for vid, params in jumps.items():
            state = self.conductor.virtuals.get(vid)
            if state is not None:
                await self._jump(vid, state.effect_type, params)
                self._arm_pending(vid, params, fire_seq=fire_seq)

        for kind, scale in gains:
            kind_records.append({
                "name": kind.name, "type": kind.type, "scale": scale,
                "gain_envelope": await self._gain(kind, scale, carry,
                                                  fire_seq)})

        if colours and _DROP_COLOUR_DONE.get():
            # THE DROP COLOUR CHANGE already gave this drop its new set
            # (drop_color_change): a second jump would undo it. Named.
            kind, scale = colours[0]
            kind_records.append({
                "name": kind.name, "type": kind.type, "jump": "color_set",
                "scale": scale, "result": "skipped",
                "skipped": "drop_colour_change"})
        elif colours:   # one selector roll per batch — a jump is a jump
            kind, scale = colours[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            # WORD COLOURS: a word imprinting on this flare or update gives
            # the jump its colour; nothing allowed leaves the jump as it was.
            picked = self._lyric_pick_active(scene, sel_intensity)
            result["color_jump"] = await self._color_jump(
                scene, sel_intensity, carry,
                **({} if picked is None
                   else {"picked_id": picked, "rung": LYRIC_IMPRINT_RUNG}))
            self._lyric_note_jump(picked, result["color_jump"])
            kind_records.append({
                "name": kind.name, "type": kind.type, "jump": "color_set",
                "scale": scale, **result["color_jump"]})

        if rotates:   # one rotation per batch — a spike is a spike
            kind, scale = rotates[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["color_rotate"] = await self._color_rotate(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["color_rotate"]})

        if bursts:   # one burst per batch — the count already scales
            kind, scale = bursts[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["firework_burst"] = await self._firework_burst(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["firework_burst"]})

        if rushes:   # one rush per batch — a rush is a rush (fixed count)
            kind, scale = rushes[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["blob_rush"] = await self._blob_rush(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["blob_rush"]})

        if flashes:   # one flash per batch — a flash is a flash
            kind, scale = flashes[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["pulse_flash"] = await self._pulse_flash(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["pulse_flash"]})

        if flips:   # one flip per batch — a flip is a flip
            kind, scale = flips[0]
            result["pulse_flip"] = await self._pulse_flip(intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["pulse_flip"]})

        if bigs:   # one big fish per batch — the intensity sets its swim
            kind, scale = bigs[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["big_fish"] = await self._big_fish(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["big_fish"]})

        if surges:   # one eruption per batch — the intensity sizes it
            kind, scale = surges[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["sauron_surge"] = await self._sauron_surge(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["sauron_surge"]})

        if shapes:   # one shape per batch — a word has one shape
            kind, scale = shapes[0]
            sel_intensity = max(0.0, min(1.0, intensity * scale))
            result["word_shape"] = await self._word_shape(sel_intensity)
            kind_records.append({
                "name": kind.name, "type": kind.type,
                "scale": scale, **result["word_shape"]})

        result["kinds"] = kind_records
        self.conductor.on_surge(carry)
        result["carried"] = [{"virtual_id": vid, "param": p}
                             for (vid, p) in carry]
        result["result"] = "applied"
        return result

    def take_kind_batch_schedule(self) -> list[PendingKindBatch]:
        """The per-kind-staggered batches services/engine.py must spawn
        tasks for — claimed and cleared in one call (a batch is created
        once per fire and taken once, unlike a PendingRelease which can
        persist across fires and needs its own `scheduled` flag)."""
        batches, self._pending_kind_batches = self._pending_kind_batches, []
        return batches

    async def run_kind_batch(self, batch: PendingKindBatch) -> dict[str, Any]:
        """Execute one scheduled PendingKindBatch's own subset of kinds, at
        its own later moment — the deferred half of _execute_band_locked's
        per-kind stagger. A fire in miniature: it takes its own _fire_seq
        and mirrors _execute_band's try/finally safety net, and the CALLER
        schedules whatever it armed (take_release_schedule/
        pending_color_rotate_holds/take_kind_batch_schedule), exactly as
        after on_event. Its result is never folded back into the
        ALREADY-RETURNED outer surge record.

        SKIPS, never fires, when the conductor is no longer on the scene
        fire the batch was queued under (identity, not id: every scene fire
        re-baselines the conductor, so even a re-fire of the same scene is
        a new fire the batch was not part of). Every outcome — landed,
        skipped_stale_scene, error — is recorded via note_kind_batch and
        returned; an exception inside the kinds is logged, never swallowed
        silently, and never raised into a detached task."""
        current = self.conductor.scene
        if current is not batch.scene:
            return self.note_kind_batch(
                batch, "skipped_stale_scene",
                current_scene_id=current.id if current is not None else None)
        fire_seq = self._begin_fire()
        punch_token = _PUNCH_OK.set(batch.punch)
        colour_token = _DROP_COLOUR_DONE.set(batch.drop_colour_done)
        lyric_token = lyric_events.ACTIVE.set(batch.lyric)
        try:
            result = await self._run_kinds(batch.scene, batch.kinds,
                                           batch.intensity, fire_seq)
        except Exception as exc:
            logger.exception(
                "kind batch failed: %s (delay %dms, queued by fire %d)",
                [k.name for k, _s in batch.kinds], batch.delay_ms,
                batch.fire_seq)
            return self.note_kind_batch(
                batch, "error", error=f"{type(exc).__name__}: {exc}")
        finally:
            lyric_events.ACTIVE.reset(lyric_token)
            _DROP_COLOUR_DONE.reset(colour_token)
            _PUNCH_OK.reset(punch_token)
            self._end_fire(fire_seq)
        return self.note_kind_batch(batch, "landed", kinds=result["kinds"],
                                    carried=result["carried"])

    def note_kind_batch(self, batch: PendingKindBatch, outcome: str,
                        **detail: Any) -> dict[str, Any]:
        """The one writer of kind_batch_log: what happened to a staggered
        batch. `outcome` is "landed", "error", or "skipped_<why>" — a
        skipped batch (stale scene, a show gate holding the room) and a
        broken one are different words, never the same silence."""
        entry: dict[str, Any] = {
            "at": self._clock(), "outcome": outcome,
            "kind_names": [k.name for k, _s in batch.kinds],
            "delay_ms": batch.delay_ms, "queued_by_fire": batch.fire_seq,
            "scene_id": batch.scene.id, **detail}
        self.kind_batch_log.append(entry)
        if outcome.startswith("skipped_"):
            logger.info("kind batch %s skipped (%s), delay %dms",
                        entry["kind_names"], outcome, batch.delay_ms)
        return entry

    async def fire_kind(self, kind: FlareKind, intensity: float,
                        shape: Optional[str] = None) -> dict:
        """Fire ONE declared kind in isolation, bypassing band selection
        entirely — the scrubbing flare-preview timeline's execution entry
        point (spectra/services/flare_preview.py, his ask: "bring up a
        timeline... so I can see it's evolution and help edit where the
        trigger should land with respect to the effect"). Mirrors on_event's
        own fixed dice -> moves -> gain -> colour order for exactly this one
        kind, at scale=1.0 — a kind previewed alone carries its own declared
        magnitude; there is no band in play to scale it. Momentary releases
        still go through the normal _pending_releases/pending_hold_groups/
        flush_releases path — the preview service drives those against its
        own fake clock so the recorded release write lands at its real
        hold_s offset instead of coinciding with the spike."""
        scene = self.conductor.scene
        record: dict[str, Any] = {
            "at": self._clock(), "kind": kind.name, "type": kind.type,
            "intensity": round(intensity, 4)}
        if not kind.enabled:
            # An explicit press always wins (the Force-Scene / colour-set
            # Preview precedent) — but the contradiction is NAMED, never
            # silently honoured: he is previewing a kind his own bands will
            # not fire.
            record["overrode_disabled"] = True
        if scene is None:
            record["result"] = "no_active_scene"
            return record
        if not kind.fires_at(intensity):
            # The preview's intensity slider is there to show what a fire
            # at that intensity does — below its minimum, this kind does
            # nothing, and the preview says so rather than firing it.
            record["result"] = "below_min_intensity"
            record["min_intensity"] = kind.min_intensity
            return record
        # WORD SHAPES (W0.3): a previewed shape has no sung word, so one is
        # synthesised here — ONCE, around the whole isolated fire — and the
        # kind's own executor reads it off the same ContextVar a real word
        # sets (on_word_shape). `shape` names which shape; None previews
        # PREVIEW_SHAPE. Set for every type, not only word_shape, so a
        # pooled shape kind inside a previewed band would see it too.
        shape_token = None
        if kind.type == "word_shape" and WORD_SHAPE_ACTIVE.get() is None:
            action = preview_word_shape(intensity, shape, self.conductor.virtuals)
            record["word_shape_preview"] = {
                "shape": action.shape_id, "form_s": action.form_s,
                "hold_s": action.hold_s, "release_s": action.release_s,
                # the room's LONGEST hold too (row W4.1), so the overlay's
                # sentence can say the hold it is showing is the room's
                # shortest without computing a second of time itself
                "hold_max_s": action.hold_max_s}
            shape_token = WORD_SHAPE_ACTIVE.set(action)
        fire_seq = self._begin_fire()
        try:
            return await self._fire_kind_locked(scene, kind, intensity, record,
                                                fire_seq)
        finally:
            self._end_fire(fire_seq)
            if shape_token is not None:
                WORD_SHAPE_ACTIVE.reset(shape_token)

    async def _fire_kind_locked(self, scene: SceneV2, kind: FlareKind,
                                intensity: float, record: dict[str, Any],
                                fire_seq: int) -> dict:
        carry: dict[tuple[str, str], Any] = {}
        jumps: dict[str, dict[str, Any]] = {}
        glides: dict[str, dict[str, Any]] = {}
        if kind.type == "drift_jump" and kind.jump == "dice":
            record["rolled"] = self._reroll(scene, intensity, jumps, glides, carry)
        if kind.params:
            record["moved"] = self._move_params(kind, 1.0, jumps, glides, carry,
                                                fire_seq)
        for vid, patched in jumps.items():
            for pname in patched:
                glides.get(vid, {}).pop(pname, None)
        for vid, params in glides.items():
            state = self.conductor.virtuals.get(vid)
            if state is not None and params:
                await self._glide(
                    vid, state.effect_type, params, DICE_REROLL_GLIDE_MS)
                self._arm_pending(vid, params, fire_seq=fire_seq)   # hold clock starts as the spike lands
        for vid, params in jumps.items():
            state = self.conductor.virtuals.get(vid)
            if state is not None:
                await self._jump(vid, state.effect_type, params)
                self._arm_pending(vid, params, fire_seq=fire_seq)
        if kind.gain != 1.0:
            record["gain_envelope"] = await self._gain(kind, 1.0, carry,
                                                       fire_seq)
        if kind.type == "drift_jump" and kind.jump == "color_set":
            record["color_jump"] = await self._color_jump(scene, intensity, carry)
        if kind.type == "color_rotate":
            record["color_rotate"] = await self._color_rotate(intensity)
        if kind.type == "firework_burst":
            record["firework_burst"] = await self._firework_burst(intensity)
        if kind.type == "blob_rush":
            record["blob_rush"] = await self._blob_rush(intensity)
        if kind.type == "pulse_flash":
            record["pulse_flash"] = await self._pulse_flash(intensity)
        if kind.type == "pulse_flip":
            record["pulse_flip"] = await self._pulse_flip(intensity)
        if kind.type == "big_fish":
            record["big_fish"] = await self._big_fish(intensity)
        if kind.type == "sauron_surge":
            record["sauron_surge"] = await self._sauron_surge(intensity)
        if kind.type == "word_shape":
            record["word_shape"] = await self._word_shape(intensity)
        self.conductor.on_surge(carry)
        record["carried"] = [{"virtual_id": vid, "param": p} for (vid, p) in carry]
        record["result"] = "applied"
        return record

    # ── batched actions ──────────────────────────────────────────────────────

    def _flare_states(self) -> dict:
        """The virtuals a FLARE KIND — or the charge/lull/drop choreography —
        may write to: every conductor virtual except those the Light Show
        has flares switched off on (the Admiral, 2026-10-08: "turning off
        flares should also turn off drop effect. so it shouldn't get dark on
        a drop, or burst"). Every flare kind's loop and _drive_phase/
        rearm_phase read this instead of conductor.virtuals; releases (of a
        spike or a phase already landed) and the analysed scene-cue colour
        moment do not."""
        try:
            blocked = self._flare_blocked()
        except Exception:                                # noqa: BLE001
            logger.exception("flare switches could not be read — flares go out")
            blocked = frozenset()
        if not blocked:
            return self.conductor.virtuals
        return {vid: st for vid, st in self.conductor.virtuals.items()
                if vid not in blocked}

    def _reroll(self, scene: SceneV2, intensity: float,
                jumps: dict, glides: dict, carry: dict) -> list[dict]:
        """Fresh dice: every signal="random" binding re-resolves in one new
        FireContext (correlated letters stay correlated — one roll per
        letter) and the changed params land on the entry's winning
        virtuals. Stepped-effect entries re-roll the variant the FIRE
        selected (keyed by the entry's live effect) — a surge re-rolls
        dice, it never re-selects the effect. STICKY bindings (ValueBinding.
        sticky, e.g. STAR's edges — decision: OQ-6, docs/SPECTRA_SPEC.md
        §54) are skipped here on purpose: they still roll fresh at fire time
        (resolve_scene doesn't check this flag), the initial pick just holds
        for the rest of that scene's run instead of moving on every flare.

        A landed value goes to `glides` (eased, see DICE_REROLL_GLIDE_MS)
        when the registry marks the param genuinely smooth — a continuous
        numeric, never a toggle/string/integer that can't be meaningfully
        interpolated (fx/device_model's `config/effect_params.json`
        already carries this per param, e.g. star: smooth=true,
        edges: smooth=false — it just went unread by any jump/glide
        choice until now). An unregistered param (meta is None) has no
        smooth verdict and stays in `jumps`, the previously-unconditional
        behaviour. brightness/background_brightness are always genuine
        floats and always glide, matching how every other brightness
        write in this module already lands (_gain, colour jump, release)."""
        ctx = FireContext(intensity, rng=self._rng)
        entry_vids: dict[str, list[str]] = {}
        for vid, state in self._flare_states().items():
            entry_vids.setdefault(state.entry_id, []).append(vid)
        rolled: list[dict] = []
        for dev in scene.devices:
            vids = entry_vids.get(dev.id, [])
            if not vids:
                continue
            live_effect = self.conductor.virtuals[vids[0]].effect_type
            targets: dict[str, Any] = {}
            eased: dict[str, Any] = {}
            for pname, value in dev.params_for_effect(live_effect).items():
                if (isinstance(value, ValueBinding) and value.signal == "random"
                        and not value.sticky):
                    meta = device_model.get_param_meta(live_effect, pname)
                    kind, lo, hi = binding_resolver.kind_for_meta(meta)
                    out = binding_resolver.apply_binding(value, ctx, kind, lo, hi)
                    if out is None:
                        continue
                    if (kind == binding_resolver.KIND_NUMERIC
                            and meta is not None and meta.get("smooth")):
                        eased[pname] = out
                    else:
                        targets[pname] = out
            for field in ("brightness", "background_brightness"):
                value = getattr(dev, field)
                if (isinstance(value, ValueBinding) and value.signal == "random"
                        and not value.sticky):
                    out = binding_resolver.apply_binding(
                        value, ctx, binding_resolver.KIND_NUMERIC, 0.0, 1.0)
                    if out is not None:
                        eased[field] = out
            for vid in vids:
                jumps.setdefault(vid, {}).update(targets)
                glides.setdefault(vid, {}).update(eased)
                for pname, out in {**targets, **eased}.items():
                    carry[(vid, pname)] = out
            rolled.extend({"param": p, "value": v, "eased": False}
                          for p, v in targets.items())
            rolled.extend({"param": p, "value": v, "eased": True}
                          for p, v in eased.items())
        return rolled

    def _carried_value(self, vid: str, state, pname: str,
                       carry: dict) -> Optional[float | bool]:
        """The baseline a scale excursion measures from and a momentary
        move returns to: same-surge carry first, then brightness's own
        baseline, a creep's current wander position, or the tracked param
        baseline. None = unknown (scale falls back to the declared value).
        A toggle param's baseline is a bool, returned as-is (not coerced to
        float) — a creep never drives a toggle, so only the carry/tracked-
        baseline branches can ever produce one."""
        if (vid, pname) in carry:
            v = carry[(vid, pname)]
            if isinstance(v, bool):
                return v
            return float(v) if isinstance(v, (int, float)) else None
        if pname == "brightness":
            return float(state.brightness_baseline)
        for mech in self.conductor.mechanisms:
            if mech.vid == vid and mech.param == pname \
                    and mech.kind == "creep":
                return float(mech.position)
        v = state.param_baseline.get(pname)
        if isinstance(v, bool):
            return v
        return float(v) if isinstance(v, (int, float)) else None

    def _resolve_target(self, target: ParamTarget, base: Optional[float],
                        rolled: dict[str, float], pname: str) -> Optional[float]:
        """The DECLARED target a ParamTarget expression resolves to, before
        the band's scale steers it — the same declared/base split the scale
        formula below has always used, generalized past a bare absolute
        float. offset needs a known baseline (a creep's current wander
        position or the tracked param baseline) — unresolvable skips the
        param, same as an unknown registry param (a name-broadcast kind
        never moves blind)."""
        if target.mode == "absolute":
            return target.value
        if target.mode == "offset":
            return None if base is None else base + target.offset
        # random — pre-rolled once, broadcast to all; random_other is rolled
        # per virtual by the caller (_roll_other) and arrives in `rolled`
        # under the param's name only for that virtual's pass
        return rolled.get(pname)

    def _roll_other(self, target: ParamTarget, current) -> Optional[int]:
        """random_other (ParamTarget): a uniform integer in [lo, hi] that is
        not `current` (the param's carried value, or its registry default).
        None when the range leaves no other choice."""
        lo, hi = int(round(target.lo)), int(round(target.hi))
        choices = list(range(lo, hi + 1))
        if current is not None:
            try:
                cur = int(round(float(current)))
            except (TypeError, ValueError):
                cur = None
            choices = [c for c in choices if c != cur]
        if not choices:
            return None
        return int(self._rng.choice(choices))

    def _compute_param_moves(
        self, kind: FlareKind, scale: float, carry: dict, fire_seq: int,
    ) -> tuple[dict[str, dict[str, float]], set[tuple[str, str]]]:
        """Per-virtual param moves for one kind at this scale — the pure
        declared/scale/clamp computation. Split out of _move_params so any
        future caller needing this same math (carry/hold bookkeeping
        included) doesn't have to re-derive it. Name-broadcast
        targeting: each key lands on every virtual whose live effect has
        that param (registry truth). Each param's ParamTarget resolves to a
        declared target (absolute value / baseline + offset / a fresh
        random draw — random rolls ONCE per kind execution, broadcast like
        an absolute value); scale ×1 then lands it VERBATIM (legacy
        parity), any other scale moves it to baseline + (declared −
        baseline)·scale, clamped to the param's registry range. PERMANENT
        enters the carry; MOMENTARY schedules the return at its CHOSEN HOLD
        (kind.hold_ms, default PULSE_HOLD_S) instead.

        Returns (moves_by_vid, forced_instant) — forced_instant is the set
        of (vid, real_pname) pairs a SIGN-CONTROL param resolved (below):
        _move_params/flush_releases must land these via executor.jump()
        regardless of the real param's own registry `smooth` tag.

        A TOGGLE-type param (registry KIND_TOGGLE — e.g. `reverse`) can
        never be meaningfully scaled or offset (ParamTarget.value is a
        float, so an authored True/False arrives here as 1.0/0.0): its
        declared target is landed as a real Python bool at scale 1, or a
        0.5-threshold blend of the (bool) baseline and declared target at
        any other scale — never a bare float, which the effect's own
        CONFIG_SCHEMA (`bool` exactly, no coercion) would silently reject
        (fx/effects/__init__.py::_apply_config, validate=True logs and
        drops the whole write rather than raising).

        A SIGN-CONTROL param (registry `sign_control: true`, e.g. radial's
        `spin_sign`/"Flip", `maps_to: "spin"`) is likewise never
        meaningfully scaled — a sign is binary, not a magnitude to
        interpolate against a baseline — so it too always lands verbatim,
        the same "can't be meaningfully scaled" convention TOGGLE already
        uses. It targets NO real config key of its own: fx/effects/
        radial.py's CONFIG_SCHEMA has no `spin_sign` key (confirmed —
        that's why this translation exists rather than a bare write, same
        as legacy's own services/morph_compiler.py::_sign_control_patch,
        never ported here until now). Instead: resolve the declared target
        as a tri-state (declared >= 0.5 → positive/"On", same coercion
        TOGGLE uses), read the REAL param's current carried magnitude
        (abs(), falling back to its registry default if never carried),
        and land signed magnitude on the REAL param — `real_pname`, not
        `pname` — in `moves`, `carry`, and `_pending_releases` alike, so
        every downstream consumer (carry/param_baseline/flush_releases)
        sees an ordinary `spin` write and needs no sign-control awareness
        of its own. A current magnitude of 0 stays 0 (sign is meaningless),
        matching legacy's own documented convention exactly."""
        rolled = {pname: self._rng.uniform(target.lo, target.hi)
                  for pname, target in kind.params.items()
                  if target.mode == "random"}
        hold_s = (kind.hold_ms / 1000.0 if kind.hold_ms is not None
                  else PULSE_HOLD_S)
        out: dict[str, dict[str, float]] = {}
        forced_instant: set[tuple[str, str]] = set()
        for vid, state in self._flare_states().items():
            moves: dict[str, float] = {}
            for pname, target in kind.params.items():
                meta = device_model.get_param_meta(state.effect_type, pname)
                if meta is None:
                    continue
                if meta.get("sign_control"):
                    real_pname = meta.get("maps_to") or pname
                    real_meta = device_model.get_param_meta(
                        state.effect_type, real_pname)
                    if real_meta is None:
                        continue
                    declared = self._resolve_target(target, None, rolled, pname)
                    if declared is None:
                        continue
                    cur = self._carried_value(vid, state, real_pname, carry)
                    magnitude = (abs(float(cur)) if cur is not None
                                else abs(float(real_meta.get("default") or 0.0)))
                    value = magnitude if bool(declared) else -magnitude
                    moves[real_pname] = value
                    forced_instant.add((vid, real_pname))
                    if kind.type == "permanent":
                        carry[(vid, real_pname)] = value
                    else:
                        self._push_release(
                            vid, real_pname, hold_s, instant=True,
                            return_to=self._resting_value(
                                vid, state, real_pname, carry),
                            fire_seq=fire_seq)
                    continue
                mkind, lo, hi = binding_resolver.kind_for_meta(meta)
                base = None
                if target.mode == "offset" or scale != 1.0 \
                        or mkind == binding_resolver.KIND_TOGGLE:
                    base = self._carried_value(vid, state, pname, carry)
                if target.mode == "random_other":
                    # never the same twice in a row: roll against THIS
                    # virtual's carried value (its registry default when
                    # nothing has carried yet), and land it verbatim — an
                    # integer pick is not a magnitude to scale
                    cur = self._carried_value(vid, state, pname, carry)
                    if cur is None:
                        cur = meta.get("default")
                    picked = self._roll_other(target, cur)
                    if picked is None:
                        continue
                    moves[pname] = picked
                    if kind.type == "permanent":
                        carry[(vid, pname)] = picked
                    else:
                        self._push_release(
                            vid, pname, hold_s, instant=True,
                            return_to=self._resting_value(vid, state, pname, carry),
                            fire_seq=fire_seq)
                    continue
                declared = self._resolve_target(target, base, rolled, pname)
                if declared is None:
                    continue
                if mkind == binding_resolver.KIND_TOGGLE:
                    if scale != 1.0 and base is not None:
                        value = (float(base) + (declared - float(base)) * scale) >= 0.5
                    else:
                        value = bool(declared)
                else:
                    value = declared
                    if scale != 1.0:
                        b = base if base is not None else declared
                        value = b + (declared - b) * scale
                        if mkind == binding_resolver.KIND_NUMERIC:
                            if lo is not None:
                                value = max(float(lo), value)
                            if hi is not None:
                                value = min(float(hi), value)
                moves[pname] = value
                if kind.type == "permanent":
                    carry[(vid, pname)] = value
                else:
                    # A toggle's return is INSTANT, like its departure and
                    # like a sign flip's — no continuum to glide across
                    # (module docstring, "RELEASE OWNERSHIP").
                    self._push_release(
                        vid, pname, hold_s,
                        instant=(mkind == binding_resolver.KIND_TOGGLE),
                        return_to=self._resting_value(vid, state, pname, carry),
                        fire_seq=fire_seq)
            if moves:
                out[vid] = moves
        return out, forced_instant

    def _move_params(self, kind: FlareKind, scale: float,
                     jumps: dict, glides: dict, carry: dict,
                     fire_seq: int) -> list[dict]:
        """The band-driven path (on_event): collects this kind's moves into
        the shared `jumps`/`glides` dicts, split by the SAME registry
        smooth gate _reroll already applies to dice re-rolls (fixed
        2026-08-17: an explicit param-patch kind targeting a registry-smooth
        param — e.g. STAR's "Flare patch 0.7–1" setting `star` to 0.0 — was
        landing an instant jump unconditionally; the smooth gate only ever
        covered dice re-rolls, not this path, so `star` kept snapping on
        every flare in that band even after the dice-reroll fix, exactly as
        scripts/check_spectra.py's own "unchanged by the smoothing fix"
        assertion documented). A non-smooth target on the same kind (e.g.
        the same patch's `spin`) still jumps — the split is per-param, not
        per-kind. Because a param's smooth verdict is a static registry
        lookup, dice and a patch targeting the SAME param always agree on
        which dict it lands in — precedence (patch overrides dice) falls
        out of plain dict.update() ordering (moves execute after dice),
        with no risk of a value landing in both. A sign-control kind's move
        (forced_instant, from _compute_param_moves) always lands in
        `jumps` regardless of the real target param's own registry smooth
        tag — a sign flip is never allowed to glide, see that function's
        and the module's own docstring for why."""
        landed: list[dict] = []
        moves_by_vid, forced_instant = self._compute_param_moves(
            kind, scale, carry, fire_seq)
        for vid, moves in moves_by_vid.items():
            state = self.conductor.virtuals.get(vid)
            instant: dict[str, Any] = {}
            eased: dict[str, Any] = {}
            for pname, value in moves.items():
                if (vid, pname) in forced_instant:
                    instant[pname] = value
                    continue
                meta = (device_model.get_param_meta(state.effect_type, pname)
                        if state is not None else None)
                mkind, _lo, _hi = binding_resolver.kind_for_meta(meta)
                if mkind == binding_resolver.KIND_NUMERIC and meta is not None \
                        and meta.get("smooth"):
                    eased[pname] = value
                else:
                    instant[pname] = value
            if instant:
                jumps.setdefault(vid, {}).update(instant)
            if eased:
                glides.setdefault(vid, {}).update(eased)
            landed.append({"virtual_id": vid, "params": moves})
        return landed

    async def _color_rotate(self, intensity: float) -> dict:
        """The COLOUR ROTATE-AND-BACK flare (owner ask, 2026-08-20, his
        verbatim spec in scripts/add_color_rotate_flares.py): rotate every
        set-mode virtual's live FOREGROUND colour (state.gradient — his own
        word; the background is a deliberately different target, untouched
        here, unlike the colour journey's own rotation in drift_conductor.py
        which moves both together) by an intensity-scaled number of
        degrees, RAMPING IN so the full rotation lands ON THE TRIGGER MARK
        (the flare anchor rule, not the drop rule — see
        color_rotate_lead_ms/trigger_engine._response_switch_lead_ms),
        DWELLING at the rotated colour, then FADING BACK to the exact
        original value over 1.5x the ramp. All four quantities (degrees,
        ramp-in, dwell, fade-back) scale together from this one effective
        intensity — one mechanism, no fifth knob, matching his own
        instruction.

        MOMENTARY, never carried: unlike the flare colour JUMP (which picks
        a fresh set and moves the room's story forward), a rotation is a
        spike-and-return around the CURRENT colour — state.gradient itself
        is left untouched at spike time (mirrors _compute_param_moves'
        momentary branch, which never writes into `carry`/param_baseline
        either), so a concurrent read of "the room's current colour" during
        the dwell still sees the pre-rotation truth. The fade-back glide
        therefore targets its own CAPTURED original, not a live baseline
        lookup — gradient isn't a device_model registry param, so
        _carried_value's generic machinery doesn't apply to it.

        Releases through its OWN queue (_pending_color_rotates /
        pending_color_rotate_holds / flush_color_rotates), never
        _pending_releases/flush_releases: this kind's fade-back duration is
        itself intensity-scaled per fire, where every existing momentary
        kind's release shares one fixed PULSE_RELEASE_S — the two can't
        share one queue without one of them losing its own duration.

        COLOUR/SHAPE CONCURRENCY (his requirement, not a preference —
        "should concur with some shape flares"): this method only ever
        writes `gradient` via its own direct executor.glide call, entirely
        outside the jumps/glides dicts _move_params/_reroll build from the
        device_model PARAM REGISTRY (gradient is a scene colour assignment,
        never a registered per-effect param) — so a shape-targeting
        momentary/permanent kind attached to the SAME band still executes
        its own jump/glide calls independently, in the same on_event pass,
        never gated on or overwritten by this one. Proven, not assumed:
        tests/test_color_rotate.py's concurrency proof fires a band
        carrying both a color_rotate kind and a shape param-move kind and
        asserts both land as separate executor writes.

        A virtual with no live gradient (achromatic/rainbow, or not
        currently set-mode) has nothing to rotate and is silently skipped,
        matching every other colour write's "nothing to move" convention in
        this module. A rotation that lands back on its own starting colour
        (delta a multiple of 360°, or an unparseable/None value
        color_rotate.rotate_color_value passes through unchanged) is also
        skipped — nothing visible would happen and nothing should be
        queued for release."""
        degrees = color_rotate_degrees(intensity)
        ramp_ms = color_rotate_ramp_ms(intensity)
        dwell_ms = color_rotate_dwell_ms(intensity)
        fade_ms = color_rotate_fade_ms(intensity)
        dwell_s = dwell_ms / 1000.0
        rotated_count = 0
        for vid, state in self._flare_states().items():
            if not state.set_mode or not state.gradient:
                continue
            original = state.gradient
            rotated = color_rotate.rotate_color_value(original, degrees)
            if rotated == original:
                continue
            await self._glide(vid, state.effect_type,
                                      {"gradient": rotated}, ramp_ms)
            self._pending_color_rotates.append((vid, original, dwell_s, fade_ms))
            rotated_count += 1
        return {"degrees": round(degrees, 2), "ramp_ms": ramp_ms,
                "dwell_ms": dwell_ms, "fade_ms": fade_ms,
                "virtuals": rotated_count}

    async def _firework_burst(self, intensity: float) -> dict:
        """The FIREWORK BURST flare (owner ask, 2026-08-21, his verbatim
        spec in scripts/add_fireworks_burst_flare.py): explode an
        intensity-scaled count of payoff rockets NOW — 3 at intensity 0.0,
        6 at 1.0, linear (firework_burst_rockets) — on every virtual whose
        live effect is a fireworks effect (fx.device_model.
        FIREWORK_BURST_EFFECTS, the same membership-gate shape _drive_phase
        uses for the phase keys). The write is one instant jump of the
        effect's own `burst_rockets` config key; the effect edge-detects
        it, spawns via its OWN drop-payoff spawn shape (_flare_burst —
        fireworks1d's two staggered pairs per rocket, fireworks' giant
        near-center burst per rocket, both ignore_cap so the density cap
        can never silently swallow his burst), and self-resets the key to
        0 so the next fire edges again. Deliberately NOT beat_burst: that
        param only launches on the NEXT beat, up to a beat-period after
        the trigger — "meant to line up" rules it out.

        ADDS, never replaces: the spawn is purely additive on top of the
        scene's own live particles — nothing is restarted, reset, or
        interrupted (proven against the real vendored effects in
        tests/test_firework_burst.py, not assumed).

        Nothing carries and nothing releases — the particles age out
        inside the effect on their own PAYOFF_LIFE clock, so unlike
        color_rotate there is NO release queue to drain anywhere (none of
        the four drain points apply). And like the phase keys,
        burst_rockets is deliberately absent from the effect-parameter
        registry, so it can never enter the param/gain kinds' shared
        jumps/glides dicts or a band patch — concurrency with every other
        kind in the same band is structural.

        LEAD: none, on purpose. The write is instant and the burst is an
        explosion — the drop anchor family's rule (START on the mark), so
        kind_lead_ms/_response_switch_lead_ms need no branch for it. The
        one composition caveat is pre-existing and documented: a band
        attaching this alongside a lead-carrying kind (e.g. color_rotate)
        fires the whole band early by the max lead — "shorter ones bloom
        a hair early" — so the burst would land early by that lead too;
        no band of his does this today."""
        rockets = firework_burst_rockets(intensity)
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.FIREWORK_BURST_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"burst_rockets": rockets})
            targets += 1
        return {"rockets": rockets, "virtuals": targets}

    async def _blob_rush(self, intensity: float) -> dict:
        """The BLOB RUSH flare (owner ask, 2026-08-24, his verbatim spec in
        scripts/add_blob_rush_flare.py): "it just generates 12 blobs all at
        once spread out fairly evenly. Override any max blob counts for
        this generation if that's easy, or remove the ones in the event
        horizon." A FIXED BLOB_RUSH_BLOBS — he named one count, so nothing
        here scales with intensity (the one structural difference from
        firework_burst, whose rocket count he did scale). `intensity` is
        accepted for symmetry with every other kind executor and recorded,
        not consulted.

        The write is one instant jump of the effect's own `blob_rush` key,
        on every virtual whose live effect is in fx.device_model.
        BLOB_RUSH_EFFECTS — the same membership-gate shape _drive_phase and
        _firework_burst use. The effect edge-detects it, spawns that many
        blobs at even angles (fx/effects/blackhole.py::_blob_rush) past
        max_blobs via its own no-cap tag, and self-resets the key so the
        next fire edges again. His first option was taken and his second
        ("remove the ones in the event horizon") deliberately was not:
        nothing already on screen is touched, so a rush never empties the
        ring it arrives at.

        Nothing carries and nothing releases — the blobs fall in (or fly
        out, in reverse) and retire on the effect's own clock, so like
        firework_burst there is NO release queue to drain at any of the
        four drain points. And like the phase keys, `blob_rush` is
        deliberately absent from the effect-parameter registry, so it can
        never enter the param/gain kinds' shared jumps/glides dicts or a
        band patch — concurrency with every other kind in the same band is
        structural. LEAD: none, same reasoning as firework_burst — the
        write is instant and the arrival is the animation."""
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.BLOB_RUSH_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"blob_rush": BLOB_RUSH_BLOBS})
            targets += 1
        return {"blobs": BLOB_RUSH_BLOBS, "virtuals": targets}

    async def _pulse_flash(self, intensity: float) -> dict:
        """The PULSE FLASH flare (single-led-power plan, phase 3, his goal 7:
        "brightness spikes, that jump in brightness and then quickly fade to
        normal"): one instant jump of Pulse's own `flash` poke key, carrying
        a strength of 0.4 + 0.6 x intensity (pulse_flash_strength), on every
        virtual whose live effect is in fx.device_model.PULSE_FLARE_EFFECTS
        — the membership-gate shape _firework_burst uses. The effect
        edge-detects it, lifts its level by its own flash_size x strength
        on the frame it lands, spends that rise from its own flash budget
        (about three full-depth flashes a second; a flash that would
        overspend is shrunk), fades it back to a tenth in its flash_ms, and
        self-resets the key so the next fire edges again.

        Nothing carries and nothing releases — the effect decays the flash
        itself, so like firework_burst there is NO release queue for any of
        the four drain points. `flash` is deliberately absent from the
        effect-parameter registry, so it never enters the param/gain kinds'
        jumps/glides dicts: it composes with every other kind in the band.
        LEAD: none — the write is instant and the jump IS the animation.

        THE ENERGY FLOOR (pulse_flash_allowed, 2026-10-12): below the room's
        pulse_flash_min_energy on the top bar's Energy nothing is written
        (so nothing punches a lull open either); the record names it
        (`skipped: "below_energy"`, the energy and the floor)."""
        on, reason, energy, floor = self._pulse_flash_gate()
        gate = {"energy": None if energy is None else round(energy, 4),
                "min_energy": round(floor, 4), "reason": reason}
        if not on:
            return {"strength": 0.0, "virtuals": 0,
                    "skipped": PULSE_FLASH_BELOW_ENERGY, **gate}
        strength = pulse_flash_strength(intensity)
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.PULSE_FLARE_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"flash": strength})
            targets += 1
        return {"strength": strength, "virtuals": targets, **gate}

    def _pulse_flash_gate(self) -> tuple[bool, str, Optional[float], float]:
        """The Pulse flash's energy floor: (on, reason, energy, floor).
        Never raises — an unreadable room reads as the shipped 0.8, an
        unreadable energy as unknown (never gated)."""
        floor = DEFAULT_PULSE_FLASH_MIN_ENERGY
        try:
            floor = float(getattr(self._room_controls(),
                                  "pulse_flash_min_energy", floor))
        except Exception:                                # noqa: BLE001
            logger.exception("pulse flash: room controls unreadable — the "
                             "energy floor at its default")
        energy: Optional[float] = None
        try:
            raw = self._room_energy()
            energy = None if raw is None else float(raw)
        except Exception:                                # noqa: BLE001
            logger.exception("pulse flash: energy unreadable — the flash "
                             "is not energy-gated this time")
        on, reason = pulse_flash_allowed(energy, floor)
        return on, reason, energy, floor

    async def _pulse_flip(self, intensity: float) -> dict:
        """The PULSE COLOUR FLIP flare (same plan, his goal 7: "a temporary
        color rotation by 180 for the beat onset and fade out, but only at
        intensities greater than .4"): one instant jump of Pulse's own
        `flip` poke key on every Pulse virtual. The effect edge-detects it,
        turns the shown colour's hue by its own flip_degrees (180) on the
        frame it lands, holds it for flip_hold_s (0.5 s default), then
        swings it back over flip_fade_s (1.0 s default) as a HUE ROTATION
        — saturation and value held, so the return goes
        round the colour wheel and never through grey or white. The ">.4"
        is the kind's own min_intensity (0.4 by default for this type),
        applied before this runs; `intensity` is recorded, not consulted.
        Same structural shape as _pulse_flash: no carry, no release, no
        lead, unregistered key."""
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.PULSE_FLARE_EFFECTS:
                continue
            await self._jump(vid, state.effect_type, {"flip": 1})
            targets += 1
        return {"intensity": round(intensity, 4), "virtuals": targets}

    async def _big_fish(self, intensity: float) -> dict:
        """The BIG FISH flare (2026-10-08, his words in FlareKind's own
        docstring): one instant jump of Fish's own `big_fish` poke key,
        carrying the fire's intensity (floored at fish.BIG_FISH_POKE_FLOOR
        so a fire at 0 still edges), on every virtual whose live effect is
        in fx.device_model.BIG_FISH_EFFECTS — the membership-gate shape
        _firework_burst uses. The effect edge-detects it, sends one really
        large fish across the panel behind the ordinary ones — faster at
        higher intensity, its colour the gradient's centre turned 120
        degrees (intensity 0.2 or less) to 180 (0.5 or more) — and
        self-resets the key so the next fire edges again.

        Nothing carries and nothing releases — the fish swims off the far
        side on its own, so like firework_burst there is NO release queue
        for any of the four drain points. `big_fish` is deliberately absent
        from the effect-parameter registry, so it never enters the param/
        gain kinds' jumps/glides dicts: it composes with every other kind in
        the band. LEAD: none — it ENTERS on the mark (the write is instant
        and the crossing is the animation, the drop family's START rule)."""
        from fx.effects.fish import BIG_FISH_POKE_FLOOR
        strength = round(max(float(intensity), BIG_FISH_POKE_FLOOR), 4)
        targets = 0
        for vid, state in self.conductor.virtuals.items():
            if state.effect_type not in device_model.BIG_FISH_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"big_fish": strength})
            targets += 1
        return {"intensity": strength, "virtuals": targets}

    async def _sauron_surge(self, intensity: float) -> dict:
        """The SAURON SURGE flare (2026-10-10, the Sauron eye plan — his
        words: "Yes to the flaming surgers on the flares"): one instant jump
        of Sauron's own `surge` poke key, carrying the fire's intensity
        (floored at sauron.SURGE_POKE_FLOOR so a fire at 0 still edges), on
        every virtual whose live effect is in fx.device_model.
        SAURON_SURGE_EFFECTS — the membership-gate shape _firework_burst
        uses, over _flare_states() so a Light Show "flares off" target gets
        none. The effect edge-detects it, raises its surge envelope to that
        value — the flames erupt toward the crystal's edge, the iris and
        the ember sky flare — and self-resets the key so the next fire
        edges again; the envelope burns back on its own (SURGE_TAU).

        Nothing carries and nothing releases, so like firework_burst there
        is NO release queue for any of the four drain points. `surge` is
        deliberately absent from the effect-parameter registry, so it never
        enters the param/gain kinds' jumps/glides dicts: it composes with
        every other kind in the band. LEAD: none — it erupts ON the mark
        (the drop family's START rule; the plan rejected a heat-buffer fire
        for landing 150-250 ms late)."""
        from fx.effects.sauron import SURGE_POKE_FLOOR
        strength = round(max(float(intensity), SURGE_POKE_FLOOR), 4)
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.SAURON_SURGE_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"surge": strength})
            targets += 1
        return {"intensity": strength, "virtuals": targets}

    async def _word_shape(self, intensity: float) -> dict:
        """The WORD SHAPE kind (Word Shapes plan W0.3, 2026-11-15 — the
        Admiral: "It would operate like a flare in the scenes panel, just
        only fire by sung word"): ONE instant jump of
        fx/effects/word_shape_keys.py's six told keys on every virtual whose
        live effect is in fx.device_model.WORD_SHAPE_EFFECTS — the
        membership-gate shape _firework_burst uses, over _flare_states() so
        a Light Show "flares off" target gets none. The effect edge-detects
        the SEQ, forms the shape over `word_shape_form_s`, holds it, releases
        it and resets itself: SpotFX writes once and says nothing more.

        WHERE EACH NUMBER COMES FROM. The shape id and the whole envelope
        ride on the action this fire is running (WORD_SHAPE_ACTIVE, set by
        on_word_shape) — the planner's, except the FORM, which the fire path
        makes exact (the time LEFT to the word at the tick that fires,
        floored at the showing effects' own minimum — see
        fx.device_model.word_shape_form_min_s and engine.fire_lyric_shape_
        event). `intensity` is the word's own Energy, and goes out as
        `word_shape_level` so an effect can size the shape by the room's
        loudness; it is NOT the form's input here, which is already decided.

        NO ACTION, NO WRITE. A `word_shape` kind attached to a flare,
        charge, lull or drop band is reached with WORD_SHAPE_ACTIVE unset
        and writes nothing, named — that is what makes the kind accepted by
        the model but a no-op anywhere but a Words band (FlareKind's own
        docstring, and scene_store.scene_warnings says so on save).

        THE SEQ IS THE PROCESS'S, NOT THIS ENGINE'S (row W4.1). An effect
        edges on the SEQ CHANGING against the value it holds, so the counter
        has to be unique against every other engine in this process and
        against a persisted config from an earlier process life —
        word_shape_keys.next_seq() is that one clock-seeded source, and
        `self._last_word_shape_seq` is only a record of what this engine
        last wrote. A per-engine 1, 2, 3 is what made every preview lap
        after the first draw nothing at all.

        The six keys are deliberately absent from the effect-parameter
        registry, so they never enter the param/gain kinds' jumps/glides
        dicts: a shape composes with every other kind in the band, exactly
        as a surge does. Nothing carries and nothing releases — there is no
        release queue for any of the four drain points."""
        from fx.effects import word_shape_keys as wsk
        action = WORD_SHAPE_ACTIVE.get()
        shape = None if action is None else getattr(action, "shape_id", None)
        if not shape:
            return {"result": "no_word", "shape": None, "virtuals": 0}
        seq = wsk.next_seq()
        self._last_word_shape_seq = seq
        keys = wsk.keys_for(shape, seq,
                            float(action.form_s), float(action.hold_s),
                            float(action.release_s), float(intensity))
        targets = 0
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.WORD_SHAPE_EFFECTS:
                continue
            await self._jump(vid, state.effect_type, dict(keys))
            targets += 1
        return {"shape": shape, "seq": seq,
                "form_s": keys[wsk.FORM_KEY], "hold_s": keys[wsk.HOLD_KEY],
                "release_s": keys[wsk.RELEASE_KEY],
                "level": keys[wsk.LEVEL_KEY], "virtuals": targets}

    def pending_color_rotate_holds(self) -> list[float]:
        """Distinct DWELLS still pending for the colour rotate-and-back
        flare — mirrors pending_hold_groups()'s shape for this kind's own,
        separately-timed release queue (see _color_rotate's own docstring
        for why the two can't share one)."""
        return sorted({dwell_s for _, _, dwell_s, _ in self._pending_color_rotates})

    async def flush_color_rotates(self, dwell_s: Optional[float] = None) -> int:
        """Fade every pending colour rotation back to its captured ORIGINAL
        value, over ITS OWN intensity-scaled fade_ms (captured at spike
        time — recomputing it now would need the original fire's
        intensity, which this queue doesn't otherwise carry). dwell_s=None
        drains every pending rotation regardless of its own dwell (test/
        preview convenience, mirrors flush_releases); a specific dwell_s
        drains only that dwell's group, leaving other dwells' entries
        pending for their own release."""
        if dwell_s is None:
            pending, self._pending_color_rotates = self._pending_color_rotates, []
        else:
            due, keep = [], []
            for entry in self._pending_color_rotates:
                (due if entry[2] == dwell_s else keep).append(entry)
            pending, self._pending_color_rotates = due, keep
        count = 0
        for vid, original, _dwell_s, fade_ms in pending:
            state = self.conductor.virtuals.get(vid)
            if state is None:
                continue
            await self._glide(vid, state.effect_type,
                                      {"gradient": original}, fade_ms)
            count += 1
        return count

    async def _gain(self, kind: FlareKind, scale: float,
                    carry: dict, fire_seq: int) -> list[dict]:
        """One kind's brightness envelope around the carried baseline, at
        effective gain 1 + (gain − 1)·scale — neutral stays neutral, a duck
        scales into a deeper duck. MOMENTARY: spike to baseline×effective,
        release back (the baseline stays). PERMANENT: glide to
        baseline×effective and hold over the default GAIN_GLIDE_S — CARRIED."""
        effective = 1.0 + (kind.gain - 1.0) * scale
        hold_s = (kind.hold_ms / 1000.0 if kind.hold_ms is not None
                  else PULSE_HOLD_S)
        out: list[dict] = []
        for vid, state in self._flare_states().items():
            baseline = carry.get((vid, "brightness"),
                                 state.brightness_baseline)
            peak = max(0.0, min(1.0, float(baseline) * effective))
            if kind.type == "momentary":
                await self._jump(vid, state.effect_type,
                                         {"brightness": peak})
                self._push_release(vid, "brightness", hold_s, instant=False,
                                   return_to=float(baseline), arm_now=True,
                                   fire_seq=fire_seq)
                out.append({"virtual_id": vid, "peak": round(peak, 4),
                            "returns_to": round(float(baseline), 4)})
            else:
                await self._glide(vid, state.effect_type,
                                          {"brightness": peak},
                                          int(GAIN_GLIDE_S * 1000))
                carry[(vid, "brightness")] = peak
                out.append({"virtual_id": vid, "lands": round(peak, 4),
                            "held": True})
        return out

    # ── UPDATE (placeholder, 2026-08-20 — see on_update's own docstring) ──

    async def on_update(self, intensity: float) -> dict:
        """PLACEHOLDER (his words: "make update scene act like a double
        intensity flare until we build it out specifically"). This is a
        full replacement of the original UPDATE design (data/spectra-
        trigger-migration-scoping/RULING.md), not an extension of it: that
        design fired the active scene's OWN designated kind
        (SceneV2.update_kind) directly, bypassing intensity-band selection,
        restricted to a single type="permanent" kind — but 8 of his 9 real
        scenes have no update_kind authored, so the minimum-dwell rebuild's
        own deferral (engine.fire_scene_update_event) was landing on
        nothing for almost every hold. Confirmed reading, approved as-is:
        fire the active scene's own ordinary "flare" ResponseClass — the
        SAME band-selection + kind-execution on_event runs for a genuine
        flare (_execute_band, shared with on_event above) — at 2x
        `intensity`, clamped to 1.0 (his own accepted ceiling: "double" and
        "full" read identical from intensity 0.5 up; a deliberately
        accepted consequence, not a gap to fill with a second gain or a
        rescale). No permanent-only restriction and nothing new to author —
        whatever kinds the doubled intensity's own band already has
        attached fire exactly as a real flare would, on every scene he
        already has; a scene with no "flare" response/bands declared at
        all still holds silently, same "nothing declared → nothing
        happens" convention on_event's own "no band" already follows.
        SceneV2.update_kind is untouched by this and simply unread by this
        path now — a future, deliberately-designed update effect is its
        own build, not this placeholder; don't repurpose update_kind for
        it without a fresh ask."""
        scene = self.conductor.scene
        doubled = min(1.0, intensity * 2.0)
        started_at = self._clock()
        record: dict[str, Any] = {"at": started_at, "class": "update",
                                  "intensity": round(intensity, 4),
                                  "doubled_intensity": round(doubled, 4)}
        if scene is None:
            record["result"] = "no_active_scene"
            self.surges.append(record)
            return record
        spec = scene.responses.get("flare")
        band = select_band(spec.bands, doubled) if spec else None
        if spec is None or band is None:
            record["result"] = "no_class" if spec is None else "no_band"
            self.surges.append(record)
            return record
        record["band"] = {"intensity_min": band.intensity_min,
                          "intensity_max": band.intensity_max}
        await self._execute_band(scene, band, doubled, record,
                                 started_at=started_at)
        self.surges.append(record)
        await self._broadcast({"type": "surge", **record})
        return record

    def pending_hold_groups(self) -> list[float]:
        """Distinct CHOSEN HOLDS still pending — the fake-clock drain shape
        (flare_preview.build_timeline: advance_to(hold_s) then
        flush_releases(hold_s)) and the specs' determinism hook. The
        engine's own scheduling uses take_release_schedule() instead, which
        is per FIRE and carries each group's absolute due time."""
        return sorted({e.hold_s for e in self._pending_releases})

    def pending_release_keys(self) -> set[tuple[str, str]]:
        """Every (virtual_id, param) a momentary kind has spiked and not yet
        released — read by the param orphan watchdog (spectra/services/
        param_watchdog.py) as holder #1 of its "nothing holding it" check:
        a key in here is legitimately away from baseline, however long its
        release task takes to run. Read-only; the queue itself is owned by
        flush_releases."""
        return {(e.virtual_id, e.param) for e in self._pending_releases}

    def release_target(self, vid: str, pname: str) -> Optional[float | bool]:
        """The value a momentary release of (vid, pname) would return it to
        RIGHT NOW — _carried_value with an empty same-surge carry, i.e.
        exactly what flush_releases resolves for that entry (a creep's
        current wander position, brightness's own baseline, or the tracked
        param baseline; None = unknown, which the watchdog never acts on —
        flush_releases itself then falls back to the entry's own
        spike-time `return_to`, the effect's resting default for a param
        nothing ever authored a baseline for, a case the watchdog
        deliberately keeps no opinion on). The one definition of
        "baseline" the param orphan watchdog restores to, so it can never
        disagree with a real release."""
        state = self.conductor.virtuals.get(vid)
        if state is None:
            return None
        return self._carried_value(vid, state, pname, {})

    # ── release bookkeeping (module docstring, "RELEASE OWNERSHIP") ─────────

    def _push_release(self, vid: str, pname: str, hold_s: float, *,
                      instant: bool, return_to: Any, fire_seq: int,
                      arm_now: bool = False) -> None:
        entry = PendingRelease(vid, pname, hold_s, instant, fire_seq,
                               return_to=return_to)
        if arm_now:
            entry.armed_at = self._clock()
            entry.due_at = entry.armed_at + hold_s
        self._pending_releases.append(entry)

    def _arm_pending(self, vid: Optional[str] = None,
                     params: Any = None, *, fire_seq: int) -> None:
        """Stamp armed_at/due_at on fire `fire_seq`'s not-yet-armed entries
        — for `vid` (and, if given, only the params in `params`) right after
        that write has gone out, so each spike's hold is measured from ITS
        OWN landing, never from the end of the fire's whole write burst. No
        vid = every unarmed entry of that fire (its own safety net). Never
        touches another fire's entries."""
        now = self._clock()
        for e in self._pending_releases:
            if e.armed_at is not None or e.fire_seq != fire_seq:
                continue
            if vid is not None and e.virtual_id != vid:
                continue
            if params is not None and e.param not in params:
                continue
            e.armed_at = now
            e.due_at = now + e.hold_s

    def _resting_value(self, vid: str, state, pname: str, carry: dict) -> Any:
        """Where `pname` sits when nothing holds it: the baseline as carried
        (same-surge carry, brightness baseline, a creep's wander position,
        the tracked param baseline — _carried_value), else the effect's own
        resting default (fx.device_model.resting_default — schema default,
        registry default as fallback), coerced to the registry kind (bool
        for a toggle, float for a numeric). None only when neither source
        knows the param at all."""
        v = self._carried_value(vid, state, pname, carry)
        if v is not None:
            return v
        meta = device_model.get_param_meta(state.effect_type, pname)
        if meta is None:
            return None
        d = device_model.resting_default(state.effect_type, pname)
        if d is None:
            return None
        mkind, _lo, _hi = binding_resolver.kind_for_meta(meta)
        if mkind == binding_resolver.KIND_TOGGLE:
            return bool(d)
        if mkind == binding_resolver.KIND_NUMERIC:
            return float(d) if isinstance(d, (int, float)) else None
        return None

    def take_release_schedule(self) -> list[ReleaseGroup]:
        """The release tasks the engine must spawn for entries not yet
        claimed by one: one ReleaseGroup per distinct (fire_seq, hold_s,
        due_at) among unscheduled entries, each marked scheduled. Entries a
        fire armed share the fire's arm instant, so a fire with one chosen
        hold yields exactly one group — the old one-task-per-hold shape,
        now owned by the fire and due at an absolute time. An entry that is
        somehow still unarmed (no write ever went out for it) is armed now
        rather than never scheduled. A fire still IN FLIGHT is left alone
        entirely — its spikes may not have landed yet, so arming them here
        would start their holds early; its own caller schedules them once it
        ends (module docstring, "RELEASE OWNERSHIP")."""
        now = self._clock()
        groups: dict[ReleaseGroup, None] = {}
        for e in self._pending_releases:
            if e.scheduled or e.fire_seq in self._fires_in_flight:
                continue
            if e.armed_at is None:
                e.armed_at = now
                e.due_at = now + e.hold_s
            e.scheduled = True
            groups.setdefault(ReleaseGroup(e.fire_seq, e.hold_s, e.due_at), None)
        return sorted(groups, key=lambda g: (g.due_at, g.fire_seq, g.hold_s))

    def seconds_until(self, due_at: float) -> float:
        """How long a release task should sleep before flushing its group —
        on THIS engine's clock (the same one the entries were armed on),
        never below zero."""
        return max(0.0, float(due_at) - self._clock())

    async def flush_releases(self, hold_s: Optional[float] = None, *,
                             fire_seq: Optional[int] = None,
                             due_by: Optional[float] = None) -> int:
        """Issue pending momentary releases — every spiked (virtual, param)
        returns to its baseline AS CARRIED NOW (a colour jump or permanent
        kind in the same surge may have moved it; a creep kept wandering —
        the release honors the carry, never a stale snapshot), falling back
        to the entry's own spike-time `return_to` only when nothing carries
        a baseline for it (a never-authored param used to be stranded
        here). hold_s=None drains EVERY pending release regardless of its
        authored hold or owning fire (test/preview convenience and a final
        drain point — the /api/engine/event dark injector uses this to
        settle immediately); a specific hold_s drains only that hold's
        group; fire_seq additionally restricts the drain to the entries
        that ONE fire created (production: engine's per-ReleaseGroup task),
        leaving every other fire's entries pending for their own timer;
        due_by (production: the group's own due_at) further restricts it
        to entries due by that clock time — a later-landed spike of the
        same fire/hold keeps its own full hold. Production schedules each
        group at its own absolute due time (take_release_schedule/
        seconds_until — services/engine.py); specs call it directly once
        the spike has provably landed.

        SUPERSESSION: a (virtual, param) being drained here is SKIPPED —
        entry dropped, no write — when a pending entry for the same
        (virtual, param) from a DIFFERENT fire (or a later-due entry of
        this fire) is still outstanding: the later spike owns the param
        now and its own release returns it. Overlapping holds extend; they
        never cut each other short (module docstring, "RELEASE
        OWNERSHIP").

        Every release GLIDES back over PULSE_RELEASE_S, EXCEPT an entry
        flagged instant=True — a TOGGLE param (e.g. `reverse`) or a
        sign-control param (STAR's own "Flip" reverse): that one JUMPS,
        same reasoning as its own departure in _move_params — there is no
        continuum between the two states to travel, and for the real
        target of a sign flip (e.g. `spin`, a genuine numeric register) an
        ordinary glide back would tween continuously through zero exactly
        like the bug this flare exists to avoid, on the way BACK this time.
        Entries stay listed until their write has been ISSUED (so the
        watchdog still sees them as held mid-flush); one virtual's failed
        write is logged and dropped without losing the others'. Returns
        virtuals released (union of both groups)."""
        def selected(e: PendingRelease) -> bool:
            if e.flushing:
                return False
            if hold_s is not None and e.hold_s != hold_s:
                return False
            if fire_seq is not None and e.fire_seq != fire_seq:
                return False
            if due_by is not None and (e.due_at is None
                                       or e.due_at > due_by + 1e-6):
                return False
            return True

        due = [e for e in self._pending_releases if selected(e)]
        keep = [e for e in self._pending_releases if e not in due]
        if not due:
            return 0
        for e in due:
            e.flushing = True
        # Supersession: (vid, param) pairs a still-pending LATER entry owns.
        superseded: set[tuple[str, str]] = set()
        for e in due:
            for other in keep:
                if (other.virtual_id, other.param) != (e.virtual_id, e.param):
                    continue
                if other.fire_seq != e.fire_seq or (
                        other.due_at is not None and e.due_at is not None
                        and other.due_at > e.due_at):
                    superseded.add((e.virtual_id, e.param))
                    break
        jump_by_vid: dict[str, dict[str, Any]] = {}
        glide_by_vid: dict[str, dict[str, Any]] = {}
        # Latest entry per (vid, param) wins its return_to/instant verdict.
        latest: dict[tuple[str, str], PendingRelease] = {}
        for e in due:
            latest[(e.virtual_id, e.param)] = e
        for (vid, pname), e in latest.items():
            if (vid, pname) in superseded:
                continue
            state = self.conductor.virtuals.get(vid)
            if state is None:
                continue
            target = self._carried_value(vid, state, pname, {})
            if target is None:
                target = e.return_to
            if target is None:
                logger.warning("flush_releases: %s.%s has no baseline and no "
                               "resting value — release skipped", vid, pname)
                continue
            dest = jump_by_vid if e.instant else glide_by_vid
            dest.setdefault(vid, {})[pname] = target
        released: set[str] = set()
        # Written in the order the spikes were issued (latest preserves
        # pending-list order), so a serial burst's releases re-stagger the
        # same way its spikes did — every virtual's hold comes out equal.
        ordered_vids = list(dict.fromkeys(
            vid for (vid, _p) in latest if vid in jump_by_vid or vid in glide_by_vid))
        for vid in ordered_vids:
            state = self.conductor.virtuals[vid]
            try:
                if vid in jump_by_vid:
                    await self._jump(vid, state.effect_type,
                                             jump_by_vid[vid])
                if vid in glide_by_vid:
                    await self._glide(vid, state.effect_type,
                                              glide_by_vid[vid],
                                              int(PULSE_RELEASE_S * 1000))
                released.add(vid)
            except Exception:
                logger.exception("flush_releases: release write failed for "
                                 "%s (%s) — dropped; the parameter watchdog "
                                 "is the backstop", vid, state.effect_type)
            finally:
                # Landed (or given up on): this virtual's drained entries
                # leave the pending list now, not before.
                done = {id(e) for e in due if e.virtual_id == vid}
                self._pending_releases = [
                    e for e in self._pending_releases if id(e) not in done]
        # Entries drained without a write (superseded / unknown virtual /
        # no target) leave the list too.
        drained = {id(e) for e in due}
        self._pending_releases = [e for e in self._pending_releases
                                  if id(e) not in drained]
        return len(released)

    async def _drive_phase(self, event_class: str,
                           gap_ms: Optional[int] = None,
                           intensity: Optional[float] = None,
                           pre_drop: Optional[pre_drop_play.PreDropCandidate]
                           = None,
                           colour_landed: bool = False) -> dict:
        """Arm + ramp the vendored phase machinery on every phase-capable
        virtual — the exact drive the original program used: the instant
        arm write must land before the ramp (jump, then glide — in-process
        the calls are ordered by construction; the legacy path needed an
        explicit bus drain). The choreography itself — blackhole's swallow,
        orbits' collapse, fireworks' rockets, the eye's lids — is the
        effects' own vendored code, not re-invented here.

        OVERRIDE BLEND equivalent (see _phase_ramp_ms/PHASE_RAMP_MS above):
        charge/lull ramps stretch to ~90% of the real gap_ms when it's
        known, hanging the remaining ~10% at phase_progress=1.0; drop is
        never stretched, it stays the fixed snap.

        TRUE BLACK ONLY DURING A MUSIC SHOW: a one-colour effect's lull
        (Pulse, fx.device_model.ONE_COLOUR_EFFECTS) fades it to true black.
        While a house mode's resting look owns the room (house.
        scene_deferral — a calm/ignore mode, or a show mode resting while
        no music plays) the choreography is withheld from those virtuals
        and NAMED in the record; every other phase effect is driven as
        before. The house layer's levels, Hue Hold and off rules sit
        downstream of every effect and keep winning either way. The STRIP
        PHASE members (fx.device_model.STRIP_PHASE_EFFECTS — Melt on House
        Star / House Fish) are held back the same way (the Admiral's call
        4, 2026-10-11; HOUSE_HELD_PHASE_EFFECTS).

        THE STRIP PHASE LAYER (fx/effects/strip_phase.py): every strip
        member's arm also carries the room's `strip_phase_strength`, and a
        lull arm records the virtuals it reached (`_lull_vids`) — where a
        flare may punch through the dark (_punch_lull).

        THE LULL HAND-OFF HOOK (module docstring): a lull arm also tells
        every LULL_HANDOFF_EFFECTS virtual what the resolver decided
        (`lull_keep`/`lull_next`/`lull_s` — every key, every arm, even at
        the default), and a drop arm tells every DROP_INTENSITY_EFFECTS
        virtual the fire's `intensity`. Both are named in the record.

        THE BREATH-HOLD (fx/effects/phase_grammar.py): a lull arm also tells
        every BREATH_HOLD_EFFECTS virtual when its short true black before
        the drop starts and how long it is (`lull_breath_at_s`,
        `lull_breath_s` — the room's lull_breath_hold_s, never longer than
        the lull's dark hold; 0 when the gap is unknowable). Since
        2026-10-12 that is the Shockwave members WITHOUT the Fish, plus
        Pulse; Orbits breathes only down to a dim blob (its BREATH_FLOOR).

        THE DROP COLOUR RE-SAMPLE (fx/effects/drop_colour_resample.py is
        the binding statement): `colour_landed` — on_event's own
        drop-colour claim, already computed before this call — a drop arm
        also tells every DROP_COLOUR_RESAMPLE_EFFECTS virtual (Star only)
        whether a colour change landed on THIS drop, so its thrown-back
        pieces re-sample their palette positions exactly when the set
        moved, not just when the change faded across a told pre-drop.

        THE SHOCKWAVE'S SWITCHES (_drop_shock_keys): a drop arm also tells
        every DROP_SHOCK_TOLD_EFFECTS virtual — the crystal's Shockwave
        members and every strip phase member — whether its drop shockwave
        may paint (`drop_shock_on` — the room's switch, the scene's, and the
        top-bar Energy against the room's floor), named in the record as
        `drop_shock`. The effect's own drop (and a strip's colour and
        activity burst) is driven exactly the same either way.

        THE PRE-DROP (fx/effects/pre_drop.py; spectra/services/
        pre_drop_play.py is the one rule): a lull arm handed a `pre_drop`
        candidate decides, against the scene showing, whether it plays
        (named in the record's `pre_drop`, which the trigger clock reads to
        fade the drop's colour change across it). Every PRE_DROP_EFFECTS
        virtual is then told the four pre-drop keys — the pre-drop's when
        it plays, NOT_TOLD's zeros when it does not — and, when it plays,
        its lull measured to the pre-drop instead of the drop: its progress
        ramp, its dark point (a LULL_DARK member) and its breath-hold
        (always told to a member, so `lull_breath_at_s + lull_breath_s ==
        pre_drop_at_s`; zeros for a member that is no breath-hold effect
        when its pre-drop does not play). Every other virtual's arm is
        exactly what it was — with the set empty (predrop step 5) every
        arm write is byte-identical to before the engine existed."""
        ramp_ms = _phase_ramp_ms(event_class, gap_ms)
        lull_keys: dict = {}
        if event_class == "lull" and any(
                st.effect_type in device_model.LULL_DARK_EFFECTS
                for st in self.conductor.virtuals.values()):
            lull_keys = _lull_dark_keys(ramp_ms, gap_ms,
                                        self._lull_dark_max_s())
        breath_keys: dict = {}
        if event_class == "lull" and any(
                st.effect_type in device_model.BREATH_HOLD_EFFECTS
                for st in self.conductor.virtuals.values()):
            breath_keys = phase_grammar.breath_keys_for(
                gap_ms / 1000.0 if gap_ms is not None and gap_ms > 0
                else None,
                self._lull_breath_hold_s(), self._lull_dark_max_s())
        handoff: Optional[LullHandoff] = None
        handoff_by: Optional[str] = None
        if event_class == "lull" and any(
                st.effect_type in device_model.LULL_HANDOFF_EFFECTS
                for st in self.conductor.virtuals.values()):
            handoff, handoff_by = self._resolve_lull_handoff(
                ramp_ms, gap_ms, intensity)
        drop_keys: dict = {}
        if event_class == "drop" and intensity is not None:
            drop_keys = lull_handoff.drop_keys_for(intensity)
        colour_resample_keys: dict = {}
        if event_class == "drop" and any(
                st.effect_type in device_model.DROP_COLOUR_RESAMPLE_EFFECTS
                for st in self.conductor.virtuals.values()):
            colour_resample_keys = drop_colour_resample.key_for(colour_landed)
        shock_keys: dict = {}
        shock_verdict: Optional[dict] = None
        if event_class == "drop" and any(
                st.effect_type in device_model.DROP_SHOCK_TOLD_EFFECTS
                for st in self.conductor.virtuals.values()):
            shock_keys, shock_verdict = self._drop_shock_keys()
        verdict: Optional[pre_drop_play.Verdict] = None
        if event_class == "lull" and pre_drop is not None:
            verdict = pre_drop_play.decide(self.conductor.scene, pre_drop)
        member = self._pre_drop_member_lull(event_class, verdict, gap_ms,
                                            ramp_ms, lull_keys)
        pre_told: list[str] = []
        targets: list[str] = []
        withheld: list[str] = []
        house_reason: Optional[str] = None
        if any(st.effect_type in HOUSE_HELD_PHASE_EFFECTS
               for st in self.conductor.virtuals.values()):
            house_reason = _house_owns_the_look()
        strip_keys: dict = {}
        if any(st.effect_type in device_model.STRIP_PHASE_EFFECTS
               for st in self.conductor.virtuals.values()):
            strip_keys = {strip_phase.STRENGTH_KEY: self._strip_phase_strength()}
        allowed = self._flare_states()
        flares_off: list[str] = []
        for vid, state in self.conductor.virtuals.items():
            if state.effect_type not in device_model.PHASE_EFFECTS:
                continue
            if vid not in allowed:
                # FLARES OFF (the Light Show): this virtual keeps its normal
                # look through the whole sequence — no charge climb, no
                # lull darkness, no drop burst.
                flares_off.append(vid)
                continue
            if (house_reason is not None
                    and state.effect_type in HOUSE_HELD_PHASE_EFFECTS):
                withheld.append(vid)
                continue
            arm = {"phase": event_class, "phase_progress": 0.0}
            if (strip_keys and state.effect_type
                    in device_model.STRIP_PHASE_EFFECTS):
                arm.update(strip_keys)
            if (lull_keys
                    and state.effect_type in device_model.LULL_DARK_EFFECTS):
                arm.update(lull_keys)
            if (breath_keys and state.effect_type
                    in device_model.BREATH_HOLD_EFFECTS):
                arm.update(breath_keys)
            if (handoff is not None and state.effect_type
                    in device_model.LULL_HANDOFF_EFFECTS):
                arm.update(lull_handoff.keys_for(
                    handoff.keep, handoff.next_effect.get(vid, ""),
                    handoff.lull_s))
            if (drop_keys and state.effect_type
                    in device_model.DROP_INTENSITY_EFFECTS):
                arm.update(drop_keys)
            if (colour_resample_keys and state.effect_type
                    in device_model.DROP_COLOUR_RESAMPLE_EFFECTS):
                arm.update(colour_resample_keys)
            if (shock_keys and state.effect_type
                    in device_model.DROP_SHOCK_TOLD_EFFECTS):
                arm.update(shock_keys)
            vid_ramp_ms = ramp_ms
            if (member is not None
                    and state.effect_type in device_model.PRE_DROP_EFFECTS):
                vid_ramp_ms = self._tell_pre_drop(arm, state, member, verdict)
                if verdict is not None and verdict.plays:
                    pre_told.append(vid)
            await self._jump(vid, state.effect_type, arm)
            await self._glide(
                vid, state.effect_type, {"phase_progress": 1.0}, vid_ramp_ms)
            targets.append(vid)
        if targets:
            self._phase_armed = (event_class
                                 if event_class in ("charge", "lull")
                                 else None)
            if event_class == "drop":
                # WORD SHAPES (W0.3, P3 A): how long a drop counts as "a
                # drop is happening" for a shape word's skip — its own
                # phase ramp, the only length a drop has (PHASE_RAMP_MS,
                # never stretched for a drop). Nothing else reads this.
                self._drop_armed_until = (self._clock()
                                          + PHASE_RAMP_MS["drop"] / 1000.0)
            self._lull_vids = (frozenset(targets) if event_class == "lull"
                               else frozenset())
        record = {"targets": targets, "ramp_ms": ramp_ms, "gap_ms": gap_ms}
        if strip_keys:
            record["strip_phase_strength"] = strip_keys[strip_phase.STRENGTH_KEY]
        if lull_keys:
            record["lull_dark_s"] = lull_keys[lull_dark.DARK_KEY]
        if breath_keys:
            record["lull_breath_s"] = breath_keys[phase_grammar.BREATH_KEY]
        if handoff is not None:
            record["lull_handoff"] = {
                "keep": lull_handoff.clamp_keep(handoff.keep),
                "next": {vid: eff for vid, eff in handoff.next_effect.items()
                         if eff},
                "lull_s": round(max(0.0, float(handoff.lull_s)), 3),
                "resolver": handoff_by,
            }
        if drop_keys and any(
                st.effect_type in device_model.DROP_INTENSITY_EFFECTS
                for st in self.conductor.virtuals.values()):
            record["drop_intensity"] = drop_keys[lull_handoff.DROP_KEY]
        if colour_resample_keys:
            record["drop_colour_resample"] = colour_resample_keys[
                drop_colour_resample.KEY]
        if shock_verdict is not None:
            record["drop_shock"] = shock_verdict
        if withheld:
            record["withheld"] = {"virtuals": withheld, "reason": house_reason}
        if flares_off:
            record["flares_off"] = flares_off
        if verdict is not None:
            told = verdict.as_dict()
            told["told"] = pre_told
            if member is not None and verdict.plays:
                told["member_lull"] = {
                    "ramp_ms": member["ramp_ms"],
                    "breath_at_s": member["breath"][phase_grammar.BREATH_AT_KEY],
                    "breath_s": member["breath"][phase_grammar.BREATH_KEY]}
            record["pre_drop"] = told
        return record

    def _pre_drop_member_lull(self, event_class: str,
                              verdict: Optional[pre_drop_play.Verdict],
                              gap_ms: Optional[int], ramp_ms: int,
                              lull_keys: dict) -> Optional[dict]:
        """THE PRE-DROP's member lull (the _drive_phase docstring): None
        unless this is a lull arm and a PRE_DROP_EFFECTS virtual is among
        the conductor's virtuals. Otherwise the ramp, dark keys and breath
        keys a member is told — measured to the pre-drop when it plays,
        the lull's own (zeros for the breath when the member is no
        breath-hold effect, decided per virtual in _tell_pre_drop) when it
        does not."""
        if event_class != "lull" or not any(
                st.effect_type in device_model.PRE_DROP_EFFECTS
                for st in self.conductor.virtuals.values()):
            return None
        max_dark = self._lull_dark_max_s()
        if verdict is not None and verdict.plays:
            to_pre_ms = int(verdict.at_ms)
            m_ramp = _phase_ramp_ms("lull", to_pre_ms)
            return {"ramp_ms": m_ramp,
                    "dark": _lull_dark_keys(m_ramp, to_pre_ms, max_dark),
                    "breath": phase_grammar.breath_keys_for(
                        to_pre_ms / 1000.0, self._lull_breath_hold_s(),
                        max_dark),
                    "plays": True}
        return {"ramp_ms": ramp_ms,
                "dark": (lull_keys or _lull_dark_keys(ramp_ms, gap_ms,
                                                      max_dark)),
                "breath": phase_grammar.breath_keys_for(
                    gap_ms / 1000.0 if gap_ms is not None and gap_ms > 0
                    else None, self._lull_breath_hold_s(), max_dark),
                "plays": False}

    def _tell_pre_drop(self, arm: dict, state, member: dict,
                       verdict: Optional[pre_drop_play.Verdict]) -> int:
        """Fold one PRE_DROP_EFFECTS virtual's pre-drop keys into its lull
        `arm` (every key, every lull arm — fx/effects/pre_drop.py's rule 2)
        and return the ramp its phase_progress glides over."""
        et = state.effect_type
        if et in device_model.LULL_DARK_EFFECTS:
            arm.update(member["dark"])
        if member["plays"]:
            arm.update(member["breath"])
            look = pre_drop_play.look_for(self.conductor.scene,
                                          getattr(state, "entry_id", ""),
                                          et, verdict.kind)
            arm.update(fx_pre_drop.keys_for(
                verdict.at_ms / 1000.0, verdict.gap_ms / 1000.0,
                verdict.kind, look))
        else:
            arm.update(member["breath"] if et in device_model.BREATH_HOLD_EFFECTS
                       else {phase_grammar.BREATH_AT_KEY: 0.0,
                             phase_grammar.BREATH_KEY: 0.0})
            arm.update(fx_pre_drop.NOT_TOLD)
        return int(member["ramp_ms"])

    async def rearm_phase(self, event_class: str, progress: float,
                          remaining_ms: int) -> dict:
        """THE DROP-LED SWITCH's mid-charge re-arm (spectra/services/
        drop_switch.py, a cut riding a flare inside the charge): after the
        hard cut installs the new scene, drive its phase effects into
        `event_class` at the charge's CURRENT `progress` and glide the rest
        over `remaining_ms`, so the build carries on on the scene that will
        drop instead of idling. The new effects were born with no phase (the
        creation baseline), so this arm is a genuine edge. House-withheld
        one-colour virtuals are skipped exactly as _drive_phase skips them."""
        progress = min(1.0, max(0.0, float(progress)))
        targets: list[str] = []
        house_reason: Optional[str] = None
        if any(st.effect_type in HOUSE_HELD_PHASE_EFFECTS
               for st in self.conductor.virtuals.values()):
            house_reason = _house_owns_the_look()
        strength: Optional[float] = None
        for vid, state in self._flare_states().items():
            if state.effect_type not in device_model.PHASE_EFFECTS:
                continue
            if (house_reason is not None
                    and state.effect_type in HOUSE_HELD_PHASE_EFFECTS):
                continue
            arm = {"phase": event_class, "phase_progress": progress}
            if state.effect_type in device_model.STRIP_PHASE_EFFECTS:
                if strength is None:
                    strength = self._strip_phase_strength()
                arm[strip_phase.STRENGTH_KEY] = strength
            await self._jump(vid, state.effect_type, arm)
            if remaining_ms > 0 and progress < 1.0:
                await self._glide(vid, state.effect_type,
                                          {"phase_progress": 1.0},
                                          int(remaining_ms))
            targets.append(vid)
        if targets and event_class in ("charge", "lull"):
            self._phase_armed = event_class
            self._lull_vids = (frozenset(targets) if event_class == "lull"
                               else frozenset())
        return {"targets": targets, "event_class": event_class,
                "progress": round(progress, 4),
                "remaining_ms": int(remaining_ms)}

    def _resolve_lull_handoff(self, ramp_ms: int, gap_ms: Optional[int],
                              intensity: Optional[float]
                              ) -> tuple[LullHandoff, str]:
        """Ask the resolver what this lull is told (module docstring, "THE
        LULL HAND-OFF HOOK"): the instance override, else the process-wide
        install, else the default. Never raises into the fire — a resolver
        that throws (or answers something that is not a LullHandoff) is
        logged and the default is used, NAMED as such in the record."""
        lull_s = _lull_seconds(ramp_ms, gap_ms)
        try:
            uri, position_ms = self._song_position()
        except Exception:                                # noqa: BLE001
            uri, position_ms = None, None
        ctx = LullContext(
            scene=getattr(self.conductor, "scene", None),
            intensity=intensity,
            gap_ms=gap_ms,
            lull_s=lull_s,
            virtuals={vid: st.effect_type
                      for vid, st in self.conductor.virtuals.items()},
            uri=uri,
            position_ms=position_ms,
        )
        resolver = self.lull_handoff_resolver or _installed_resolver
        if resolver is None:
            return default_lull_handoff(ctx), "default"
        try:
            answer = resolver(ctx)
            if not isinstance(answer, LullHandoff):
                raise TypeError(f"resolver answered {type(answer).__name__},"
                                " not a LullHandoff")
            return answer, getattr(resolver, "__name__", "resolver")
        except Exception:                                # noqa: BLE001
            logger.exception("lull hand-off: resolver failed — the lull "
                             "gets the default hand-off")
            return default_lull_handoff(ctx), "default (resolver failed)"

    def _drop_shock_keys(self) -> tuple[dict, dict]:
        """THE DROP SHOCKWAVE'S SWITCHES (fx/effects/phase_grammar.py,
        "WHETHER IT MAY PAINT AT ALL"): the room's drop_shock_enabled, the
        showing scene's own drop_shock_enabled, and the room's
        drop_shock_min_energy against the top bar's Energy right now —
        decided by phase_grammar.shock_allowed and told to every
        DROP_SHOCK_EFFECTS member's drop arm as `drop_shock_on`. Returns
        (the arm keys, the record's verdict). Never raises: an unreadable
        room reads as the shipped defaults (on, 0.7), an unreadable energy
        as unknown (never gated)."""
        room_on = True
        floor = phase_grammar.DEFAULT_SHOCK_MIN_ENERGY
        try:
            room = self._room_controls()
            room_on = bool(getattr(room, "drop_shock_enabled", True))
            floor = float(getattr(room, "drop_shock_min_energy", floor))
        except Exception:                                # noqa: BLE001
            logger.exception("phase drive: room controls unreadable — "
                             "drop Shockwave at its defaults")
        scene = self.conductor.scene
        scene_on = bool(getattr(scene, "drop_shock_enabled", True))
        energy: Optional[float] = None
        try:
            raw = (self._drop_energy or self._room_energy)()
            energy = None if raw is None else float(raw)
        except Exception:                                # noqa: BLE001
            logger.exception("phase drive: energy unreadable — the drop "
                             "Shockwave is not energy-gated this drop")
        on, reason = phase_grammar.shock_allowed(room_on, scene_on, energy,
                                                 floor)
        verdict = {"on": on, "reason": reason,
                   "energy": None if energy is None else round(energy, 4),
                   "min_energy": round(floor, 4)}
        return {phase_grammar.SHOCK_ON_KEY: on}, verdict

    def _lull_breath_hold_s(self) -> float:
        """The room's breath-hold before a drop (RoomControlState.
        lull_breath_hold_s, fx/effects/phase_grammar.py). Never raises: an
        unreadable room reads as the shipped default."""
        try:
            return float(getattr(self._room_controls(), "lull_breath_hold_s",
                                 phase_grammar.DEFAULT_BREATH_S))
        except Exception:                                # noqa: BLE001
            logger.exception("phase drive: room controls unreadable — "
                             "breath-hold at its default")
            return phase_grammar.DEFAULT_BREATH_S

    def _lull_dark_max_s(self) -> float:
        """The room's lull darkness cap (RoomControlState.lull_dark_max_s).
        Never raises: an unreadable room reads as the shipped default."""
        try:
            return float(getattr(self._room_controls(), "lull_dark_max_s",
                                 lull_dark.DEFAULT_MAX_DARK_S))
        except Exception:                                # noqa: BLE001
            logger.exception("phase drive: room controls unreadable — "
                             "lull dark cap at its default")
            return lull_dark.DEFAULT_MAX_DARK_S

    def _strip_phase_strength(self) -> float:
        """The room's strip phase strength (RoomControlState.
        strip_phase_strength — fx/effects/strip_phase.py's master, 0 = the
        strips exactly as before the layer). Never raises: an unreadable
        room reads as the shipped default."""
        try:
            v = float(getattr(self._room_controls(), "strip_phase_strength",
                              strip_phase.DEFAULT_STRENGTH))
        except Exception:                                # noqa: BLE001
            logger.exception("phase drive: room controls unreadable — "
                             "strip phase strength at its default")
            return strip_phase.DEFAULT_STRENGTH
        return min(strip_phase.MAX_STRENGTH, max(0.0, v))

    def phase_armed(self) -> Optional[str]:
        """Which charge/lull/drop is happening RIGHT NOW on the showing
        scene, or None — the one question a shape word asks before it
        draws (Word Shapes plan W0.3, the Admiral's P3 A: "a shape word
        landing inside a charge, lull or drop is skipped and logged").

        A charge or lull is armed until its payoff or release
        (`_phase_armed`, the lifecycle flag release_phases already owns);
        a DROP arms nothing — it is one-shot — so it counts for its own
        ramp length from the moment it was driven (`_drop_armed_until`).
        Read-only, no clock side effects, safe to call on the fire path."""
        if self._phase_armed is not None:
            return self._phase_armed
        if self._drop_armed_until > self._clock():
            return "drop"
        return None

    async def release_phases(self, *, force: bool = False) -> int:
        """The lifecycle guard carried from the original program
        (trigger_engine cleared _phase_armed on track change): a charge or
        lull armed mid-song must not linger into the next track — release
        every phase-capable virtual with an instant phase "none" write.
        The effects would eventually free themselves anyway (the shared
        orphan watchdog: 12 s grace / 60 s cap) — this is the deliberate
        release, not the safety net.

        force=True skips the armed guard (2026-08-27, the drop-sequence
        scrubbing preview — spectra/services/phase_preview.py). Two reasons
        that guard cannot serve a preview's own per-lap release, neither of
        them a defect in it: a preview step runs on a FRESH scratch
        conductor/responder pair every call (flare_preview._scratch_engine,
        so an intensity change re-seeds cleanly), so no _phase_armed state
        survives from the step that armed it; and a DROP deliberately arms
        nothing (_drive_phase sets _phase_armed only for charge/lull —
        a drop is one-shot), so the end of a sequence is precisely when the
        guard says there is nothing to release. Every PRODUCTION call site
        is unchanged and still guarded."""
        if self._phase_armed is None and not force:
            return 0
        self._phase_armed = None
        self._lull_vids = frozenset()
        count = 0
        for vid, state in self.conductor.virtuals.items():
            if state.effect_type not in device_model.PHASE_EFFECTS:
                continue
            await self._jump(
                vid, state.effect_type,
                {"phase": "none", "phase_progress": 0.0})
            count += 1
        return count

    async def release_phase_on(self, virtual_ids) -> list[str]:
        """Flares were just switched OFF on these virtuals (the Light Show):
        a charge or lull already under way there lets go now, so they return
        to their normal look rather than finishing the climb or going dark.
        Nothing to do when no charge/lull is armed (a drop is one-shot)."""
        if self._phase_armed is None:
            return []
        out = []
        for vid in virtual_ids:
            state = self.conductor.virtuals.get(vid)
            if state is None or state.effect_type not in device_model.PHASE_EFFECTS:
                continue
            await self._jump(vid, state.effect_type,
                                     {"phase": "none", "phase_progress": 0.0})
            out.append(vid)
        return out

    async def analysed_color_jump(self, intensity: float,
                                  ramp_ms: int) -> dict:
        """ANALYSED COLOUR (owner ask 2026-09-25, "colour jump on every
        analysed moment"): the colour moment a generated cue on a song with
        no authored trigger carries — trigger_engine._fire_analysed_color is
        the only caller, through engine.fire_analysed_color_event. It is the
        EXISTING flare Colour Jump (_color_jump: the shipped selector, curve
        x genre x wheel-travel, current set excluded, at `intensity` — the
        cue's section energy) landed over `ramp_ms`, the cue's own scene
        crossfade, so the change sits on the mark with the scene fire.

        PRECEDENCE, first match wins, each one NAMED in the record:
          1. conductor deferral (preview / pause / dinner party / ambient)
             — nothing moves, the same holds that stop the drift leg;
          2. FORCE COLOUR — a pin holds; this jump never rolls a pinned
             group's next member (unlike a flare's jump, which does);
          3. an ACTIVE GRADIENT (active_gradient_id) — the gradient's own
             kick (X one leg-step, colour at the Y target trigger_engine
             just retargeted) REPLACES the set jump: a set jump would be
             overwritten on the next leg anyway;
          4. a RAINBOW palette live (the active set has no wheel position)
             — held, the journey's own rainbow hold: rainbow sets are the
             sequencer's high-energy pick and already move every hue;
          5. the TRIGGER-TIMED JOURNEY was heading for this cue
             (conductor.cue_destination) — the jump and the arrival AGREE,
             never two different sets at one moment: if the walk arrived
             (its set is already the room's, so the scene fire just wore
             it) nothing jumps — the arrival IS this cue's colour moment,
             the least jarring option; if it could not arrive in time (the
             pace bound), the jump lands THAT set, completing the walk over
             the cue's crossfade instead of drawing a different one;
          6. otherwise the set jump (a fresh selector draw)."""
        from spectra.services import force_color
        record: dict[str, Any] = {"at": self._clock(), "kind": "analysed_cue",
                                  "intensity": round(intensity, 4),
                                  "ramp_ms": ramp_ms}
        deferred_by = self.conductor._deferral()
        if deferred_by is not None:
            record["held_for"] = deferred_by
            return record
        controls = self._room_controls()
        if force_color.active(controls):
            record["held_for"] = force_color.HELD_FOR
            return record
        if self.conductor.effective_gradient_id(controls) is not None:
            record["held_for"] = "gradient_drift"
            record["gradient"] = await self.conductor.on_analysed_cue(
                intensity, ramp_ms)
            return record
        room = self._room_load()
        if (room.active_set_id is not None
                and self.conductor._set_position(room.active_set_id) is None):
            record["held_for"] = "rainbow_palette"
            return record
        scene = self.conductor.scene
        if scene is None:
            record["result"] = "no_active_scene"
            return record
        timed = self.conductor.cue_destination()
        if timed is not None and room.active_set_id == timed.set_id:
            record["held_for"] = "journey_arrived"
            record["set_id"] = timed.set_id
            return record
        carry: dict[tuple[str, str], Any] = {}
        record["color_jump"] = await self._color_jump(
            scene, intensity, carry, ramp_ms=ramp_ms,
            picked_id=timed.set_id if timed is not None else None,
            flare=False)
        self.conductor.on_surge(carry)
        record["result"] = record["color_jump"].get("result")
        return record

    async def drop_color_change(self, intensity: float, *,
                                pool_scene: Optional[SceneV2] = None,
                                ramp_ms: int = 0,
                                moment: str = "drop") -> dict:
        """THE DROP COLOUR CHANGE (predrop plan step 2; spectra/services/
        drop_colour.py is the pick and its binding statement): a drop
        arrives in a colour set about opposite the one showing.
        trigger_engine's drop path is the caller, through engine.
        fire_drop_colour_event (which applies the house, Absorb and
        response gates first).

        `intensity` is the drop's own selection intensity (the pool's
        rainbow limit and his selector curves read it); `pool_scene` the
        scene whose pool the set must come from — the INCOMING scene when
        the drop switches the scene, else the one showing; `ramp_ms` 0 is
        the instant switch on the drop, anything longer the fade across a
        pre-drop that lands on the drop; `moment` ("drop" / "pre_drop")
        names which in the record.

        PRECEDENCE, first match wins, each NAMED in the record:
          1. the room setting off (drop_colour_change) — nothing moves;
          2. a conductor deferral (preview / pause / dinner party / Hue
             Hold / Absorb) — nothing moves, the holds that stop the drift;
          3. FORCE COLOUR — a pinned SET stays; a pinned GROUP rolls its
             next member, as a flare's colour jump does (_color_jump's own
             forced branch);
          4. an ACTIVE 2D GRADIENT — held: the gradient's own drop kick
             (DriftConductor.on_drop_event, fired with the drop's response)
             IS the drop's colour change;
          5. a WORD IMPRINTING on this drop (lyrics plan step 4; spectra/
             services/lyric_events.py, docs/agents/testbed-and-drops.md's
             "Word colours and imprints") — the pick is the word's colour,
             the 180 rule set aside for this one drop only;
          6. otherwise the pick (drop_colour.pick over the automatic pool,
             weighted by his selector) lands through _color_jump's picked_id
             path with flare=False (a colour change, not a flare: a Light
             Show "flares off" target changes colour too), the room's active
             set and wheel move to it and the journey's bearing clears.

        A landed change CLAIMS the drop (_claim_drop_colour): the drop's own
        band then skips any colour-jump kind it carries, so one drop makes
        one colour change."""
        from spectra.services import force_color
        record: dict[str, Any] = {"at": self._clock(), "kind": "drop_colour",
                                  "moment": moment,
                                  "intensity": round(intensity, 4),
                                  "ramp_ms": int(ramp_ms)}
        controls = self._room_controls()
        if not getattr(controls, "drop_colour_change", True):
            record["result"] = "off"
            return record
        deferred_by = self.conductor._deferral()
        if deferred_by is not None:
            record.update(result="held", held_for=deferred_by)
            return record
        scene = self.conductor.scene
        if force_color.active(controls):
            record["forced_color"] = force_color.pinned_id(controls)
            if not self._pinned_is_group(controls) or scene is None:
                record.update(result="held", held_for=force_color.HELD_FOR)
                return record
            # a pinned POOL: the drop rolls the pin's next member
            carry: dict[tuple[str, str], Any] = {}
            record["color_jump"] = await self._color_jump(
                scene, intensity, carry, ramp_ms=int(ramp_ms), flare=False)
            self.conductor.on_surge(carry)
            record.update(result=record["color_jump"].get("result"),
                          rung="pinned_group")
            if record["result"] == "jumped":
                self._claim_drop_colour(ramp_ms)
            return record
        if self.conductor.effective_gradient_id(controls) is not None:
            record.update(result="held", held_for="gradient_drift")
            return record
        if scene is None:
            record["result"] = "no_active_scene"
            return record
        pool_scene = pool_scene or scene
        record["pool_scene"] = pool_scene.name
        config = self._sequencer_config()
        if not config.color_set_entries:
            record["result"] = "selector_unconfigured"
            return record
        pool = self._drop_colour_pool(pool_scene, intensity)
        # WORD COLOURS (spectra/services/lyric_events.py): a word imprinting
        # on this drop gives it the word's colour, and the 180 rule stands
        # aside. Nothing allowed: no imprint, and the 180 rule below.
        lyric_pick = self._lyric_pick_active(pool_scene, intensity, pool=pool,
                                             config=config)
        if lyric_pick is not None:
            carry = {}
            record["color_jump"] = await self._color_jump(
                scene, intensity, carry, ramp_ms=int(ramp_ms),
                picked_id=lyric_pick, flare=False, rung=LYRIC_IMPRINT_RUNG)
            self.conductor.on_surge(carry)
            record.update(result=record["color_jump"].get("result"),
                          rung=LYRIC_IMPRINT_RUNG, lyric_imprint=True)
            self._lyric_note_jump(lyric_pick, record["color_jump"])
            if record["result"] == "jumped":
                self._claim_drop_colour(ramp_ms)
            return record
        options = self._drop_colour_options(config, pool, intensity)
        room = self._room_load()
        current_id = room.active_set_id
        wheel = self._set_wheel(current_id) if current_id else None
        current_rainbow = bool(wheel is not None and wheel.rainbow)
        current_deg = None if current_rainbow else room.wheel_position_deg
        if current_deg is None and wheel is not None and not current_rainbow:
            current_deg = wheel.position_deg
        pick = drop_colour.pick(
            current_id, current_deg, options,
            spread_deg=getattr(controls, "drop_colour_spread_deg",
                               drop_colour.DEFAULT_SPREAD_DEG),
            rng=self._rng, current_rainbow=current_rainbow)
        record.update(from_set_id=current_id,
                      from_wheel_deg=(round(current_deg, 1)
                                      if current_deg is not None else None),
                      from_rainbow=current_rainbow, pool_size=len(options),
                      pick=pick.as_dict(), rung=pick.rung,
                      distance_deg=pick.as_dict()["distance_deg"],
                      spread_deg=pick.spread_deg)
        if pick.set_id is None:
            record["result"] = "kept_current"
            return record
        carry = {}
        record["color_jump"] = await self._color_jump(
            scene, intensity, carry, ramp_ms=int(ramp_ms),
            picked_id=pick.set_id, flare=False, rung=pick.rung)
        self.conductor.on_surge(carry)
        record["result"] = record["color_jump"].get("result")
        if record["result"] == "jumped":
            self._claim_drop_colour(ramp_ms)
        return record

    def _drop_colour_options(self, config, pool: dict,
                             intensity: float) -> list:
        """The pool as drop_colour Options, each with his own selector
        weight here: curve x genre x group (no wheel-travel factor — the
        pick's closeness to 180 degrees takes its place). Only sets with a
        selector entry are candidates, as in every colour pick; a set his
        own curve zeroes at this intensity is vetoed outright."""
        candidates = kernel.build_color_set_candidates(
            config.color_set_entries, self._curve_profiles(),
            genre_bucket=self._genre_bucket(), room_deg=None,
            set_positions={sid: w.position_deg for sid, w in pool.items()},
            wheel_points=[CurvePoint(x=0.0, y=1.0)],
            group_ids_by_set=self._group_ids_by_set())
        options: list = []
        for c in candidates:
            curve_y = kernel.curve_eval(c.points, intensity)
            if curve_y <= 0.0:
                continue
            weight = (kernel.compose(curve_y, c.genre_mult, 1.0)
                      * kernel.group_curve_mult(c.group_points, intensity))
            w = pool[c.id]
            options.append(drop_colour.Option(
                set_id=c.id, position_deg=w.position_deg,
                rainbow=bool(w.rainbow), weight=weight))
        return options

    # ── word colours (spectra/services/lyric_events.py) ──────────────────────

    def lyric_pick(self, set_ids, scene: Optional[SceneV2], intensity: float,
                   *, pool: Optional[dict] = None, config=None) -> dict:
        """THE EXISTING CHOOSER over one word's strongest matches: the sets
        they reach that the scene's automatic pool allows, by the same
        selector every colour pick uses (curve x genre x wheel-travel x
        group, the colour ladder, the current set excluded), avoiding the
        last set a word used while another is allowed. {"set_id"...} or
        {"result": why not}: "scene_disallows" when nothing is allowed."""
        if scene is None:
            return {"result": "no_active_scene"}
        if config is None:
            config = self._sequencer_config()
        if pool is None:
            pool = self._drop_colour_pool(scene, intensity)
        allowed: dict[str, Any] = {}
        for sid in self._lyric_member_ids(set_ids):
            if sid in pool:
                allowed[sid] = pool[sid]
        if not allowed:
            return {"result": lyric_events.RESULT_SCENE_DISALLOWS}
        if len(allowed) > 1:
            allowed.pop(self._last_lyric_set_id, None)
        positions = {sid: w.position_deg for sid, w in allowed.items()}
        entries = {sid: e for sid, e in config.color_set_entries.items() if sid in positions}
        if not config.color_set_entries:
            entries = {sid: SelectorEntry() for sid in positions}
        if not entries:
            return {"result": lyric_events.RESULT_NOT_IN_SELECTOR}
        room = self._room_load()
        curves = self._curve_profiles()
        wheel_profile = (curves.get(config.wheel_travel_curve)
                         if config.wheel_travel_curve else None)
        candidates = kernel.build_color_set_candidates(
            entries, curves, genre_bucket=self._genre_bucket(),
            room_deg=room.wheel_position_deg, set_positions=positions,
            wheel_points=(wheel_profile.points if wheel_profile
                          else [CurvePoint(x=0.0, y=1.0)]),
            group_ids_by_set=self._group_ids_by_set())
        pick = kernel.select_color_set(candidates, intensity=intensity, rng=self._rng,
                                       current_id=room.active_set_id)
        if pick.picked_id is None:
            return {"result": "kept_current", "rung": pick.rung}
        return {"set_id": pick.picked_id, "rung": pick.rung}

    def _lyric_member_ids(self, set_ids) -> list[str]:
        """A colour GROUP on a match stands for its member sets — EXCEPT a
        group marked "ambient only — not for music" (his ask 2026-11-30,
        models/color_set.py's ColorSetCard.scene_v2_opt_out), which a sung
        word never reaches: a word firing mid-song is the music show, and
        the ask was that these palettes stay out of it. The word then has
        one fewer match and the ordinary "scene_disallows"/no-match path
        in lyric_pick handles it — nothing is silently substituted.
        Members named on the match in their OWN right are unaffected; a
        member's own pool opt-out is what keeps it out, as before."""
        out: list[str] = []
        for sid in set_ids:
            card = self._set_card(sid)
            if getattr(card, "kind", "set") == "group":
                if getattr(card, "scene_v2_opt_out", False):
                    continue
                out.extend(m.color_set_id for m in getattr(card, "members", ()))
            else:
                out.append(sid)
        return list(dict.fromkeys(out))

    def _lyric_pick_active(self, scene: Optional[SceneV2], intensity: float,
                           *, pool: Optional[dict] = None,
                           config=None) -> Optional[str]:
        """The set the word imprinting on the event firing now would give
        it, or None: nothing is imprinting, or it said why not (the event's
        own colour then stands)."""
        lyric = lyric_events.active()
        if lyric is None:
            return None
        got = self.lyric_pick(lyric.set_ids, scene, intensity, pool=pool, config=config)
        if "set_id" in got:
            return got["set_id"]
        lyric.result = got.get("result")
        return None

    def _lyric_note_jump(self, picked: Optional[str], jump: dict) -> None:
        """A colour jump given by a word: tell the word how it went."""
        lyric = lyric_events.active()
        if lyric is None or picked is None:
            return
        if jump.get("result") == "jumped" and not jump.get("forced_color"):
            self._last_lyric_set_id = picked
            lyric.note_landed(picked, jump.get("set_name"), jump.get("rung"))
        else:
            lyric.result = lyric_events.RESULT_CANNOT_CARRY

    def note_lyric_set(self, set_id: Optional[str]) -> None:
        """A scene fire wore a word's colour: the chooser avoids it next."""
        if set_id is not None:
            self._last_lyric_set_id = set_id

    async def lyric_color_change(self, set_ids, *, intensity: float, ramp_ms: int,
                                 momentary: bool, dwell_ms: int = 0,
                                 fade_ms: int = 0) -> dict:
        """A WORD FIRING ON ITS OWN (lyric_events.py): the colour lands over
        `ramp_ms`. Precedence, first match wins, each NAMED in the record:
          1. a conductor deferral (preview / pause / dinner party / Hue Hold
             / Absorb) — nothing moves, the holds that stop the drift;
          2. FORCE COLOUR — a pin holds; a word never rolls a pinned group;
          3. an ACTIVE 2D GRADIENT — held, a different colour source owns the
             room (the same hold the journey takes);
          4. the pick (lyric_pick) over the scene showing — nothing allowed,
             nothing fires;
          5. the jump through _color_jump, flare=False (a colour change, not
             a flare).
        A momentary change leaves the room's story alone (no active set, no
        wheel) and returns `moment`, which engine.fire_lyric_colour_event
        releases through release_lyric_moment."""
        from spectra.services import force_color
        record: dict[str, Any] = {"at": self._clock(), "kind": "lyric_word",
                                  "intensity": round(intensity, 4),
                                  "ramp_ms": int(ramp_ms), "momentary": bool(momentary)}
        deferred_by = self.conductor._deferral()
        if deferred_by is not None:
            record.update(result="held", held_for=deferred_by)
            return record
        controls = self._room_controls()
        if force_color.active(controls):
            record.update(result="held", held_for=force_color.HELD_FOR)
            return record
        if self.conductor.effective_gradient_id(controls) is not None:
            record.update(result="held", held_for="gradient_drift")
            return record
        scene = self.conductor.scene
        if scene is None:
            record["result"] = "no_active_scene"
            return record
        got = self.lyric_pick(set_ids, scene, intensity)
        if "set_id" not in got:
            record.update(result=got.get("result"), rung=got.get("rung"))
            return record
        carry: dict[tuple[str, str], Any] = {}
        jump = await self._color_jump(scene, intensity, carry, ramp_ms=int(ramp_ms),
                                      picked_id=got["set_id"], flare=False,
                                      rung=LYRIC_WORD_RUNG, momentary=momentary)
        record["color_jump"] = jump
        record["result"] = jump.get("result")
        record["rung"] = got.get("rung")
        if jump.get("result") != "jumped":
            return record
        self._last_lyric_set_id = got["set_id"]
        if momentary:
            record["moment"] = LyricMoment(
                virtuals=self.conductor.virtuals, originals=jump["originals"],
                active_set_id=self._room_load().active_set_id, fade_ms=int(fade_ms),
                release_after_s=(int(ramp_ms) + int(dwell_ms)) / 1000.0)
        else:
            self.conductor.on_surge(carry)
        return record

    async def release_lyric_moment(self, moment: "LyricMoment") -> dict:
        """The fade back from a momentary word. A scene fire or a colour
        change since it landed took over and its colours stay; a hold on the
        room stands. Each named."""
        if self.conductor.virtuals is not moment.virtuals:
            return {"result": "stale", "why": "scene_changed"}
        deferred_by = self.conductor._deferral()
        if deferred_by is not None:
            return {"result": "held", "held_for": deferred_by}
        if self._room_load().active_set_id != moment.active_set_id:
            return {"result": "stale", "why": "colour_changed"}
        count = 0
        for vid, back in moment.originals:
            state = self.conductor.virtuals.get(vid)
            if state is None:
                continue
            await self._glide(vid, state.effect_type, dict(back), moment.fade_ms)
            count += 1
        return {"result": "released", "virtuals": count, "fade_ms": moment.fade_ms}

    def _claim_drop_colour(self, ramp_ms: int) -> None:
        """This drop's colour has changed: its own response, when it fires
        within the change's ramp plus DROP_COLOUR_CLAIM_S, takes the claim
        (on_event) and skips its band's colour jump."""
        self._drop_colour_claim_until = (self._clock() + max(0, ramp_ms) / 1000.0
                                         + DROP_COLOUR_CLAIM_S)

    def _take_drop_colour_claim(self) -> bool:
        until, self._drop_colour_claim_until = self._drop_colour_claim_until, None
        return until is not None and self._clock() <= until

    @staticmethod
    def _pinned_is_group(controls) -> bool:
        """Is the Force Colour pin a GROUP? Read off the stored card, never
        force_color.pinned_card() — resolving a group advances its rotation
        cursor, which only the landing itself may do."""
        from spectra.services import color_sets, force_color
        card = color_sets.get_by_id(force_color.pinned_id(controls) or "")
        return getattr(card, "kind", None) == "group"

    async def _color_jump(self, scene: SceneV2, intensity: float,
                          carry: dict, *,
                          ramp_ms: Optional[int] = None,
                          picked_id: Optional[str] = None,
                          flare: bool = True,
                          rung: Optional[str] = None,
                          momentary: bool = False) -> dict:
        """The flare colour jump: the shipped selector picks (curve × genre
        × wheel-travel, terminal KEEP), the pick lands on set-mode virtuals
        with the intensity-scaled RAMP-IN (color_jump_ramp_ms — a hue-arc
        glide, gentle flares ease in, big flares land hard), a chromatic
        pick moves the room's wheel AT SELECTION — and the journey resumes
        from the new point on the conductor's next leg. The carry records
        the landed targets, so releases and palette rotation measure from
        where the ramp finishes, never a mid-blend snapshot. ramp_ms
        overrides the intensity-scaled ramp (analysed_color_jump's cue
        crossfade); None keeps it. picked_id lands THAT set instead of a
        selector draw (analysed_color_jump: the set the trigger-timed walk
        was heading for); force colour still wins over it. `rung` names
        why picked_id was chosen (drop_color_change: the drop colour pick's
        own rung); None keeps "journey_destination". A ramp of 0 lands
        each virtual's entry with a JUMP (the executor's own 1 ms jump,
        which also retargets any glide still in flight), never a
        zero-length glide — the drop colour change's instant switch.
        momentary (a high-energy word, lyric_color_change) lands the set's
        colours only and leaves the room's story alone: no active set, no
        wheel, and the result's `originals` are what to glide back to."""
        config = self._sequencer_config()
        room = self._room_load()
        # FORCE COLOUR (owner ask 2026-08-27, spectra/services/
        # force_color.py): a flare's colour jump is an AUTOMATIC pick, so
        # it DRAWS FROM THE PIN — the selector never runs. Checked before
        # the selector-unconfigured guard on purpose: a pin must govern
        # even on a room whose sequencer has no colour entries authored at
        # all, which is exactly the "nothing was ever going to pick, so
        # the redirect never got an occasion" shape Force Scene's own
        # passive-redirect gap was.
        #
        # A SET pin re-asserts the same colours over this flare's own
        # intensity-scaled ramp (visually a no-op, structurally correct —
        # the carry still records where the ramp lands). A GROUP pin rolls
        # its next member: a colour jump IS a colour change, and rotating
        # within the pinned pool is precisely what pinning a pool means.
        from spectra.services import force_color
        forced = None
        forced_id = force_color.pinned_id(self._room_controls())
        if forced_id is not None:
            forced = force_color.pinned_card(self._room_controls())
        timed_card = (self._set_card(picked_id)
                      if forced is None and picked_id is not None else None)
        if forced is None and timed_card is None and not config.color_set_entries:
            return {"result": "selector_unconfigured"}
        if timed_card is not None:
            card = timed_card
            rung = rung or "journey_destination"
            eligible = {picked_id: self.conductor._set_position(picked_id)}
        elif forced is not None:
            card = forced
            picked_id = forced.id
            rung = force_color.HELD_FOR
            from spectra.services import color_wheel
            eligible = {forced.id: color_wheel.wheel_position(forced).position_deg}
        else:
            eligible = self._eligible_sets(scene, intensity)
            curves = self._curve_profiles()
            wheel_profile = (curves.get(config.wheel_travel_curve)
                             if config.wheel_travel_curve else None)
            candidates = kernel.build_color_set_candidates(
                config.color_set_entries, curves,
                genre_bucket=self._genre_bucket(),
                room_deg=room.wheel_position_deg,
                set_positions=eligible,
                wheel_points=(wheel_profile.points if wheel_profile
                              else [CurvePoint(x=0.0, y=1.0)]))
            pick = kernel.select_color_set(candidates, intensity=intensity,
                                           rng=self._rng,
                                           current_id=room.active_set_id)
            if pick.picked_id is None:
                return {"result": "kept_current", "rung": pick.rung}
            picked_id = pick.picked_id
            rung = pick.rung
            card = self._set_card(picked_id)
            if card is None:
                return {"result": "missing_set", "picked_id": picked_id}
        from spectra.services import scene_compiler
        from spectra.services.room_controls import resolve_authored_bg_color
        by_vid = scene_compiler.set_entries_for(
            card, {vid: st.effect_type
                   for vid, st in self.conductor.virtuals.items()})
        controls = self._room_controls()
        if ramp_ms is None:
            ramp_ms = color_jump_ramp_ms(intensity)
        landed = 0
        originals: list[tuple[str, dict[str, str]]] = []
        # A flare's jump skips virtuals the Light Show has flares off on;
        # the analysed scene-cue colour moment (flare=False) is no flare.
        states = self._flare_states() if flare else self.conductor.virtuals
        for vid, state in states.items():
            if not state.set_mode:
                continue
            entry = by_vid.get(vid)
            if entry is None:
                continue
            params: dict[str, Any] = {}
            if entry.color_value:
                params["gradient"] = entry.color_value
                carry[(vid, "gradient")] = entry.color_value
            if entry.bg_color and not device_model.bg_color_blocked(
                    state.effect_type):
                bg_color = resolve_authored_bg_color(
                    entry.bg_color, controls.display_mode,
                    controls.display_light_bg_color)
                params["background_color"] = bg_color
                carry[(vid, "background_color")] = bg_color
            if entry.bg_mode:
                params["background_mode"] = entry.bg_mode
            if entry.brightness is not None:
                params["brightness"] = entry.brightness
                carry[(vid, "brightness")] = entry.brightness
            if entry.background_brightness is not None:
                params["background_brightness"] = entry.background_brightness
            if momentary:
                # Only what can be put back: the colours this virtual is
                # showing now, nothing with no known original.
                back = {name: value for name, value in
                        (("gradient", state.gradient),
                         ("background_color", state.background_color))
                        if name in params and value}
                params = {name: params[name] for name in back}
                if back:
                    originals.append((vid, back))
            if params:
                if ramp_ms > 0:
                    await self._glide(vid, state.effect_type, params,
                                      ramp_ms)
                else:
                    await self._jump(vid, state.effect_type, params)
                landed += 1
        if momentary:
            return {"result": "jumped", "picked_id": picked_id,
                    "set_name": getattr(card, "name", picked_id),
                    "rung": rung, "virtuals": landed, "ramp_ms": ramp_ms,
                    "momentary": True, "originals": originals}
        position = eligible.get(picked_id)
        update: dict[str, Any] = {"active_set_id": picked_id}
        if position is not None:   # rainbow/achromatic never move the wheel
            update["wheel_position_deg"] = position
            # A teleport invalidates the journey's bearing — the conductor
            # reselects a destination from the new point next leg.
            update["destination"] = None
        self._room_save(room.model_copy(update=update))
        result = {"result": "jumped", "picked_id": picked_id,
                  "set_name": getattr(card, "name", picked_id),
                  "rung": rung, "virtuals": landed,
                  "ramp_ms": ramp_ms, "wheel_position_deg": position}
        if forced is not None:
            # NAMED, not silent: this jump landed the pin, not a selection.
            result["forced_color"] = forced_id
        return result

    # ── production defaults (lazy imports; specs inject fakes) ───────────────

    @staticmethod
    def _default_sequencer_config():
        from spectra.services import sequencer_store
        return sequencer_store.load_config()

    @staticmethod
    def _default_curve_profiles() -> dict:
        from spectra.services import sequencer_store
        return sequencer_store.load_curves()

    @staticmethod
    def _default_eligible_sets(scene: SceneV2, intensity: float) -> dict[str, Optional[float]]:
        from spectra.services import color_sets, color_wheel, rainbow_select
        from spectra.services.room_controls import load_room_controls
        limit = load_room_controls().rainbow_select_limit
        out: dict[str, Optional[float]] = {}
        for card in color_sets.list_all():
            if card.kind != "set" or not scene.accepts_color_set(card):
                continue
            # DISABLED (owner ask 2026-08-25, models/color_set.py's
            # ColorSetCard.disabled): a flare's colour jump is an
            # AUTOMATIC pick, so a disabled set is dropped from its pool
            # too. Checked HERE specifically — this pool is a separate
            # function from the sequencer's own (it deliberately does NOT
            # apply mode_availability, never applied here — out of scope
            # for the rainbow-limit fix — but DOES now apply
            # rainbow_select, owner ask 2026-11-11: flare colour jumps
            # were bypassing the rainbow limit entirely, the
            # three-overlay-bypass lesson, docs/SPECTRA_SPEC.md §86).
            if getattr(card, "disabled", False):
                continue
            if not rainbow_select.eligible(card.is_rainbow, intensity, limit):
                continue
            out[card.id] = color_wheel.wheel_position(card).position_deg
        return out

    @staticmethod
    def _default_drop_colour_pool(scene: SceneV2, intensity: float) -> dict:
        """The drop colour change's pool: the AUTOMATIC one (scene_sequencer.
        automatic_pool_cards, the sequencer's own gate chain) for `scene`
        at the drop's intensity, as each set's wheel position."""
        from spectra.services import color_wheel, scene_sequencer
        from spectra.services.room_controls import load_room_controls
        return {card.id: color_wheel.wheel_position(card)
                for card in scene_sequencer.automatic_pool_cards(
                    scene, load_room_controls(), intensity)}

    @staticmethod
    def _default_set_wheel(set_id: str):
        from spectra.services import color_sets, color_wheel
        card = color_sets.get_by_id(set_id)
        return color_wheel.wheel_position(card) if card is not None else None

    @staticmethod
    def _default_group_ids_by_set() -> dict:
        from spectra.services import color_set_groups
        return color_set_groups.group_ids_by_set()

    @staticmethod
    def _default_room_controls():
        from spectra.services.room_controls import load_room_controls
        return load_room_controls()

    @staticmethod
    def _default_set_card(set_id: str):
        """Found missing 2026-08-19 (same audit as scene_compiler.
        room_active_set): the flare colour jump picked from
        _default_eligible_sets (kind="set" only, never a group id) and
        rendered the RAW card — no enclosing group's override entries.
        resolve_for_fire's set-branch chains them, matching every other
        rendering choke point."""
        from spectra.services import color_set_groups, color_sets
        card = color_sets.get_by_id(set_id)
        if card is None:
            return None
        return color_set_groups.resolve_for_fire(card)

    @staticmethod
    async def _no_broadcast(payload: dict) -> None:
        pass
