"""THE MAPPING RUN — ONE CONTINUOUS DARK HOLD, one emitter at a time, on
the ONE held-room seam. Never a second hold system.

WHAT A RUN DOES. The room goes dark ONCE, at the start, and stays dark
until the run ends; then, per emitter:

  1. dark write               every live virtual to black (the room is
                              already dark — this re-asserts it, so a lit
                              neighbour can never survive into the next
                              reference by an ordering accident)
  2. settle DARK_SETTLE_S     the write has to actually land (WLED transport
                              plus whatever per-device timing delay is
                              applied) before the reference means anything,
                              and the PREVIOUS emitter's own fade is now the
                              only thing this has to outlast
  3. dark reference           DARK_CAPTURE_S of frames, averaged
  4. light ONE emitter        full white through the one write seam
  5. settle LIT_SETTLE_S      same reason as 2
  6. lit capture              LIT_CAPTURE_S of frames, averaged
  7. derive + store           footprint = lit - dark, clipped, downsampled
                              (spectra/services/light_field.py)

and the hold is released ONCE, when the run ends — however it ends.

WHY IT IS ONE HOLD NOW, AND WAS A CHAIN OF SHORT ONES BEFORE (2026-08-31,
fm/mapping-one-dark-hold). The chain was a real design answer to a real
constraint: `flare_preview_hold.MAX_HOLD_DURATION_S` caps ONE hold at three
minutes, so releasing between emitters kept a run of any length inside it
and made the room genuinely restored — not merely restorable — at every
link. Then the owner watched a twenty-two-emitter run and said it: "it seems
like it keeps releasing the lights to the music frequently... just stay dark
between tests." He was watching the mechanism work as designed, and it was
wrong twice over:

  * his show floods back through the fixtures between every capture, which
    is not what "mapping the room" should look like from the sofa; and,
    worse,
  * EVERY DARK REFERENCE AFTER THE FIRST WAS TAKEN MOMENTS AFTER A RESTORE.
    The show fading back out of the fixtures lands IN the dark frame, so the
    reference comes out too bright and subtracts the next emitter's own
    light away. The chain was contaminating the instrument it existed to
    protect — a plausible contributor to the depressed TV-ring weights in
    his real runs, on top of the firmware-brightness deficit.

THAT CONTAMINATION PATH IS NOW CLOSED BY CONSTRUCTION, not tuned away:
between two captures the room has been dark all along, so the only residual
a dark reference has to outlast is the PREVIOUS EMITTER's own fade — which
is exactly what DARK_SETTLE_S was always for and why it is unchanged.

RESTORABLE AT ANY INSTANT SURVIVES AS THE PROPERTY IT ALWAYS WAS. It was
never the chain that made it true — it is the hold: his Stop, a lapsed
heartbeat, the independent sweep, and restart recovery all still land the
snapshot within seconds. What changed is that STOPPING IS HIS ACT, never
something the run does to itself between emitters.

THE CEILING IS RUN-SCOPED (`run_ceiling_s` below). MAX_HOLD_DURATION_S is
untouched and still governs every preview; a mapping run declares its own on
the hold's first open, derived from the plan's own estimate with a stated
margin, floored and hard-capped. It is computed AT PLAN TIME and shown in
the plan response beside the emitter count — the check-before-the-cost
surface that already exists — and a run whose estimate is past the hard cap
REFUSES there, by name, with nothing written. It never quietly maps fewer
emitters, and it never adjusts his granularity or block size on his behalf:
those are his decisions, and the plan line's job is to price them, not to
correct them.

EVERYTHING HARD IS INHERITED, NOT REBUILT. flare_preview_hold.
open_program_hold owns the snapshot taken once per hold, the deadline that
lapses on its own, the independent sweep that reverts a hold nobody closed,
the ceiling, the persisted snapshot a service restart lands back, and the
1 ms tween-safe revert. This module supplies only what is new: which
virtuals are in scope, what each named step writes, and how long this
particular run is allowed to hold the room. A dropped phone, a closed tab
or a mid-run service restart therefore land in machinery that was already
proven the expensive way (see that module's own docstring).

WHY THE DARK STEP DARKENS EVERY LIVE VIRTUAL, not only the room's own
carriers: a footprint is what a CAMERA sees, so any other fixture still
playing the show lands in the frame and in the difference. The room's
`carrier_ids` decide which emitters get MAPPED (minus anything DESELECTED —
a member sitting out is skipped by the enumeration, so it is never lit and
never re-measured, while every other member's capture is unchanged); the
dark step covers the whole live room because that is what "with the room
dark" means to a camera. Everything it darkens is in the same snapshot and
comes back with it — the same scope av_sync_pattern.py's own default flash
already takes.

GRANULARITY IS A PER-CAPTURE CHOICE, and step 4 is the only thing that
changes with it. A whole-device emitter is lit exactly as before —
`singleColor` full white on every one of its virtuals. A PIXEL-RANGE
emitter is lit with `fx/effects/pixelRange.py`, the measuring instrument
that renders white over a configured range and black elsewhere, on the same
one write seam and inside the same held room. Everything else about the
protocol — the dark reference, the settles, the frame counts, the
derivation — is identical, which is the point: photographing a smaller lamp
is not a second protocol.

SUB-DEVICE CAPTURE NEEDS SPECTRA TO OWN THE LIGHTS, and the run says so
rather than failing at the seam. `pixelRange` is a vendored fx effect that
lives in THIS process; when spot-effects owns the room, writes go out as
HTTP PUTs to the external LedFX service, which has never heard of it. So a
sub-device run is refused by name up front, with nothing written.

WHAT THIS MODULE NEVER DOES: decide anything about fixture positions. It
turns one emitter on, photographs the room, and hands the difference to
light_field.py. A pixel RANGE is an addressing fact from the configuration,
never a position — spectra/services/emitters.py is the binding statement.
If a future change here starts computing where a strip is, it has left the
plan (spectra/models/room_map.py's docstring).
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

from spectra.models.room_map import CaptureContext, PixelRange, RoomMap
from spectra.models.scene import (SceneColorAssignment, SceneDeviceConfig,
                                  SceneV2)
from spectra.services import emitters as emitters_mod
from spectra.services import (capture_settings, fixture_brightness,
                              frame_watchdog,
                              flare_preview_hold, light_field,
                              mapping_refusals, mapping_session, run_stop)
from spectra.services.emitters import Emitter

logger = logging.getLogger(__name__)

#: The write primitive, shared with the AV instrument's flash pattern so
#: "full white through the one write seam" means the same thing in both
#: (av_sync_pattern.PATTERN_EFFECT_TYPE / PATTERN_COLOR).
MAP_EFFECT_TYPE = "singleColor"
#: The range lamp: fx/effects/pixelRange.py, white over a configured range
#: of one virtual's effect pixels and black elsewhere. Registry-exempt on
#: purpose (it is an instrument, not something to author with) — see that
#: module's docstring.
RANGE_EFFECT_TYPE = "pixelRange"
WHITE = "#ffffff"
BLACK = "#000000"
#: Full, not the flash pattern's 0.85: a footprint wants the fixture's real
#: reach, and any clipping it causes is REPORTED (capture.saturated_fraction)
#: rather than avoided by measuring a dimmer fixture than he owns.
LIT_BRIGHTNESS = 1.0
#: 1 ms is fx_executor's JUMP_MS convention — instant, but through the
#: tween-retarget branch, so a dangling glide from the show cannot resume
#: over the top of the write (flare_preview_hold.REVERT_TRANSITION_MS's own
#: reasoning, which applies identically here).
WRITE_TRANSITION_MS = 1

DARK_SETTLE_S = 0.7
DARK_CAPTURE_S = 0.5
LIT_SETTLE_S = 0.7
LIT_CAPTURE_S = 1.5
#: ALL FOUR PROTOCOL WAITS ARE PER-RUN ARGUMENTS WITH BOUNDS, not constants
#: a caller edits — the settles first (a slower run buys a cleaner
#: reference), and the two CAPTURE durations since 2026-08-31, for the
#: overnight speed sweep: a sweep that varies one knob at a time needs all
#: four as honest inputs, or "which of these actually costs the time" is not
#: answerable. The defaults above are unchanged, so an omitted override runs
#: exactly the protocol that shipped.
#:
#: AT A FIXED CAMERA RATE, LIT DWELL AND FRAMES-AVERAGED ARE ONE KNOB, NOT
#: TWO. The phone streams at roughly 5 fps and `mapping_session` averages
#: whatever ARRIVED in the window, so `lit_capture_s` buys frames at about
#: five a second and nothing else: 1.5 s is ~7 frames, 0.6 s is ~3, and
#: MIN_FRAMES (2) is the floor below which an emitter is reported unmapped
#: rather than averaged from one frame. So shortening the capture and
#: "averaging fewer frames" are the SAME change described two ways —
#: there is no second knob that keeps the dwell and drops the frames, and
#: anyone reading a sweep must not count them as independent variables.
#:
#: AND SINCE 2026-09-01 THAT CAMERA RATE IS ITSELF A RUN PARAMETER. A run
#: may ask for a MANUAL INTEGRATION TIME (`capture_settings.CameraRequest`,
#: the second lever beside the wire-frame size), and a sensor integrating
#: for E seconds delivers at most 1/E frames a second whatever the tap asks
#: for. So a 1/5 s integration halves what a 0.6 s window buys and a 1 s one
#: leaves it with a single frame and no average at all.
#:
#: THAT IS NOT ALLOWED TO BE SILENT, and `capture_windows` below is how:
#: the two CAPTURE windows are widened to whatever still buys MIN_FRAMES at
#: the requested exposure, `run_estimate_s` prices the WIDENED windows (so
#: the minutes he is shown before he presses are the minutes the room is
#: actually dark), and an integration time so long that no legal window can
#: average MIN_FRAMES refuses BY NAME
#: (`mapping_refusals.exposure_too_long`) rather than producing a run of
#: unmapped emitters. The two settles are untouched: a settle waits for
#: light to land, which the exposure does not change.
MIN_SETTLE_S = 0.1
MAX_SETTLE_S = 10.0
#: The capture window's own bounds. The floor is deliberately above one
#: frame interval at ~5 fps: below it MIN_FRAMES can never be met and every
#: emitter would come back unmapped, which is a broken run, not a fast one.
MIN_CAPTURE_S = 0.25
MAX_CAPTURE_S = 10.0
#: THE WEIGHT-ZERO RETRY (his own design, 2026-08-31). An emitter measured
#: at ~zero gets ONE more capture later in the same run with a dark settle
#: this many times longer, before it is recorded unseen.
#:
#: THE DATA BEHIND IT: the zero blocks in his first real map are SCATTERED
#: (blocks 2, 3, 5, 8 and 11, with SEEN neighbours either side) — not the
#: contiguous far side of a wrap, which is what "outside the frame" would
#: look like. A scattered zero next to a seen neighbour is far better
#: explained by the PREVIOUS emitter's WLED fade still dying away into this
#: emitter's dark reference: the reference comes out too bright, the
#: difference clips to nothing, and the emitter reads as invisible. A longer
#: dark settle is exactly the discriminating measurement — it removes that
#: one explanation and nothing else. Whichever way the retry lands, the
#: answer is now measured rather than assumed.
RETRY_DARK_SETTLE_X = 3.0
#: The hold's heartbeat window for a run. The run re-arms it on every step
#: it opens, and a single emitter's dark->lit->capture is ~3.5 s, so this
#: only ever has to outlast one emitter. If the run dies mid-emitter — a
#: crashed task, a killed process's successor, a phone that vanished — the
#: sweep reverts within this + flare_preview_hold.SWEEP_INTERVAL_S with
#: nothing else needing to have run. It is deliberately NOT the run's
#: ceiling: the ceiling bounds a HEALTHY run, this bounds an abandoned one.
HOLD_HEARTBEAT_S = 20.0
#: How long to wait for the client to start sending at the size this run
#: needs before refusing by name. A map asks for the size the session is
#: already on, so this is normally instant; it costs something only after a
#: commissioning pass has borrowed 1080p in the same session.
FRAME_SWITCH_WAIT_S = 4.0

# ── THE RUN-SCOPED HOLD CEILING ────────────────────────────────────────────
#
# flare_preview_hold.MAX_HOLD_DURATION_S (three minutes) is right for a
# preview — a person judging one flare — and wrong for a capture run, which
# is now ONE continuous hold and must not release his room half-way through
# a twenty-two-emitter sweep. So a run declares its own ceiling on the
# hold's first open. Three numbers, each doing a different job:
#
#: The margin over the plan's own estimate. A run is never exactly its
#: estimate: a WLED write can be slow, a frame can be late, and the
#: weight-zero retry pass (RETRY_DARK_SETTLE_X above) re-measures whatever
#: read as nothing, which the estimate does not include. 1.5x covers a
#: normal run with a handful of retries; a run in which nearly everything
#: retries can still reach the ceiling, and that is a NAMED, footprint-
#: keeping stop (mapping_refusals.HOLD_CEILING), never a silent one.
RUN_CEILING_MARGIN = 1.5
#: The floor. A two-emitter run estimates ~8 s, and holding it to 12 s would
#: make an ordinary hiccup fatal. Below this the ceiling is not the binding
#: constraint on anything, so it is simply the preview's own three minutes.
RUN_CEILING_FLOOR_S = 180.0
#: The hard cap on ONE continuous hold, whatever the estimate says. Fifteen
#: minutes is already a long time to stand still holding a phone, and a run
#: asking for more is a room to map in two passes, not a bigger number. A
#: plan past this REFUSES (`too_long_refusal`) rather than being truncated:
#: a run that quietly maps fewer emitters than it listed is worse than one
#: that will not start.
RUN_CEILING_HARD_CAP_S = 900.0


def run_ceiling_s(estimate_s: float) -> float:
    """How long ONE mapping run may hold the room, from its plan estimate.

    Computed at PLAN time (spectra/services/emitters.Plan) so it is shown
    beside the emitter count before he presses, and handed to the hold on
    its first open so the number he was shown is the number enforced."""
    try:
        est = float(estimate_s)
    except (TypeError, ValueError):
        est = 0.0
    if est != est or est < 0:                                      # NaN/junk
        est = 0.0
    return round(max(RUN_CEILING_FLOOR_S,
                     min(RUN_CEILING_HARD_CAP_S, est * RUN_CEILING_MARGIN)), 1)


def too_long_refusal(estimate_s: float) -> str:
    """The sentence for a plan past the hard cap, or "" when it fits.

    Checked at plan time AND at the top of a run, because a plan can be
    read on one device and a run started on another — and because a run
    that started must never be the first place he learns the cost."""
    try:
        est = float(estimate_s)
    except (TypeError, ValueError):
        return ""
    if est != est or est * RUN_CEILING_MARGIN <= RUN_CEILING_HARD_CAP_S:
        return ""
    return mapping_refusals.too_long_refusal(est, RUN_CEILING_HARD_CAP_S)
def clamp_seconds(value, default: float, lo: float, hi: float) -> float:
    """A caller's timing override, bounded. Anything unusable falls back to
    the shipped default rather than refusing a run over a stray number."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if v != v:                                          # NaN
        return default
    return max(lo, min(hi, v))


def clamp_settle(value, default: float) -> float:
    """A caller's SETTLE override, bounded."""
    return clamp_seconds(value, default, MIN_SETTLE_S, MAX_SETTLE_S)


def clamp_capture(value, default: float) -> float:
    """A caller's CAPTURE-WINDOW override, bounded. See the note above
    MIN_CAPTURE_S: this is the frame count, expressed in seconds."""
    return clamp_seconds(value, default, MIN_CAPTURE_S, MAX_CAPTURE_S)


def capture_windows(dark_capture: float, lit_capture: float,
                    exposure_time: Optional[int], tap_fps: float
                    ) -> tuple[float, float, Optional[str], str]:
    """This run's two CAPTURE windows, widened if the requested integration
    time cannot deliver MIN_FRAMES inside them — plus the refusal when no
    legal window can, and a note when they were widened.

    Returns (dark_capture, lit_capture, refusal, note). WITH NO MANUAL
    EXPOSURE ASKED FOR THIS IS AN EXACT PASS-THROUGH — both windows come
    back as handed in, the note is empty, and no refusal is possible. That
    is not an optimisation, it is the contract: every run before the levers
    existed, and every ordinary one after them, must be byte-for-byte the
    protocol that shipped. The widening exists for one thing only, which is
    a REQUESTED integration time silently halving the frame count.

    See the coupling note above MIN_CAPTURE_S — this is its acting half."""
    if not exposure_time:
        return dark_capture, lit_capture, None, ""
    fps = capture_settings.achievable_fps(tap_fps, exposure_time)
    need = capture_settings.min_capture_s(MIN_FRAMES, fps)
    if need > MAX_CAPTURE_S:
        return dark_capture, lit_capture, mapping_refusals.exposure_too_long(
            (exposure_time or 0) * capture_settings.EXPOSURE_UNIT_S, fps,
            MIN_FRAMES, MAX_CAPTURE_S), ""
    dark, lit = max(dark_capture, need), max(lit_capture, need)
    note = ""
    if (dark, lit) != (dark_capture, lit_capture):
        note = (f"The requested integration time "
                f"({(exposure_time or 0) * capture_settings.EXPOSURE_UNIT_S:.3g}s) "
                f"holds this camera to about {fps:.2f} frames a second, so "
                f"the capture windows were widened to {dark:g}s dark / "
                f"{lit:g}s lit to still average {MIN_FRAMES} frames each. "
                f"The estimate below prices the widened run, not the shipped "
                f"one.")
    return dark, lit, None, note


def run_estimate_s(emitter_count: int, dark_settle: float,
                   dark_capture: float, lit_settle: float,
                   lit_capture: float) -> float:
    """Roughly how long the room is dark for a run of this shape.

    ONE definition, called from both places that need it: the plan's own
    `seconds` (with the shipped defaults, which is what the page prices)
    and `run_mapping`, with the four values THIS run was actually given, so
    a sweep at half the dwell is bounded by a ceiling derived from the run
    it is about to do rather than the one it isn't."""
    per = (dark_settle + dark_capture + lit_settle + lit_capture
           + emitters_mod.STEP_OVERHEAD_S)
    return round(max(0, int(emitter_count)) * per
                 + emitters_mod.HOLD_OVERHEAD_S, 1)


#: Frames the average must actually have. Below this the emitter is reported
#: unmapped WITH ITS REASON — never a footprint built from one frame.
MIN_FRAMES = 2


def _entry(vid: str, color: str, brightness: float) -> SceneDeviceConfig:
    return SceneDeviceConfig(
        target_kind="virtual", target=vid, effect_type=MAP_EFFECT_TYPE,
        params={"color": color},
        # "fixed", never "set": a mapping write must not pick up the room's
        # active colour set, which is the whole point of writing white.
        color=SceneColorAssignment(mode="fixed"),
        brightness=brightness, background_brightness=0.0)


def dark_scene(virtual_ids: list[str]) -> SceneV2:
    """The synthetic scene the hold is built on: every in-scope virtual at
    black. Its compiled writes are what the hold snapshots against and what
    the "dark" step lands. Never stored, never named like a real scene."""
    return SceneV2(name="· room mapping (dark) ·",
                   devices=[_entry(v, BLACK, 0.0) for v in virtual_ids])


class MappingProgram(flare_preview_hold.PreviewProgram):
    """Two steps over the ONE hold: take the room dark, then light exactly
    one emitter — a whole virtual, or a range of one virtual's pixels.

    The "lit" step writes the dark set FIRST and the white set second in a
    single apply_scene payload, so a virtual can never be left lit from a
    previous emitter by an ordering accident — the payload is always the
    complete state of every in-scope virtual, not a delta.

    A RANGED emitter is the same step with a different lamp: the lit
    virtual is written `pixelRange` (white over its range, black outside)
    instead of `singleColor`. Every other virtual in scope is still written
    black, so exactly the intended pixels are lit and everything else in
    the room is off — which is what the dark reference is subtracted
    against."""

    steps = ("dark", "lit")

    def __init__(self, virtual_ids: list[str],
                 lit_virtual_ids: Optional[list[str]] = None,
                 ranges: Optional[list[PixelRange]] = None) -> None:
        self.virtual_ids = list(dict.fromkeys(virtual_ids))
        #: The scene the ONE hold is built on, and therefore what its
        #: snapshot covers: every in-scope virtual, for the whole run. It
        #: does not change as emitters go by — which is what lets one
        #: snapshot, taken once, give back everything the run ever touched.
        self.hold_scene = dark_scene(self.virtual_ids)
        self.lit_virtual_ids: list[str] = []
        #: virtual -> the one range lit on it. Absent = the whole virtual.
        self.ranges: dict[str, PixelRange] = {}
        self.select(lit_virtual_ids or [], ranges)

    def select(self, lit_virtual_ids: list[str],
               ranges: Optional[list[PixelRange]] = None) -> None:
        """Point the "lit" step at THIS emitter. One program serves the whole
        run — the room's scope is fixed, only which piece of it is lit
        changes — so selecting is the only thing that happens between two
        captures, and the hold is never disturbed."""
        in_scope = set(self.virtual_ids)
        self.lit_virtual_ids = [v for v in dict.fromkeys(lit_virtual_ids)
                                if v in in_scope]
        self.ranges = {r.virtual_id: r for r in (ranges or [])
                       if r.virtual_id in in_scope}

    def _lit_write(self, vid: str) -> dict:
        rng = self.ranges.get(vid)
        if rng is None:
            return {"virtual_id": vid, "effect_type": MAP_EFFECT_TYPE,
                    "config": {"color": WHITE, "brightness": LIT_BRIGHTNESS,
                               "background_brightness": 0.0}}
        return {"virtual_id": vid, "effect_type": RANGE_EFFECT_TYPE,
                "config": {"color": WHITE, "range_start": int(rng.start),
                           "range_end": int(rng.end),
                           "brightness": LIT_BRIGHTNESS,
                           "background_brightness": 0.0}}

    def lit_level(self) -> Optional[float]:
        """The effect brightness the lit step writes; None with nothing lit."""
        for v in self.lit_virtual_ids:
            return self._lit_write(v)["config"]["brightness"]
        return None

    def _writes(self, lit: bool) -> list[dict]:
        lit_set = set(self.lit_virtual_ids) if lit else set()
        out = []
        for v in self.virtual_ids:
            if v in lit_set:
                out.append(self._lit_write(v))
            else:
                out.append({"virtual_id": v, "effect_type": MAP_EFFECT_TYPE,
                            "config": {"color": BLACK, "brightness": 0.0,
                                       "background_brightness": 0.0}})
        return out

    async def execute(self, step: str, ctx) -> dict:
        if step not in self.steps:
            raise ValueError(f"unknown mapping step: {step!r}")
        lit = step == "lit"
        await ctx.apply_scene(writes=self._writes(lit),
                              transition_ms=WRITE_TRANSITION_MS)
        return {"result": step, "virtuals": len(self.virtual_ids),
                "lit": list(self.lit_virtual_ids) if lit else [],
                "ranges": [r.model_dump() for r in self.ranges.values()]
                          if lit else []}


# ── the run ────────────────────────────────────────────────────────────────

@dataclass
class EmitterResult:
    emitter_id: str
    mapped: bool
    reason: str = ""
    #: This emitter RAN and the camera saw nothing of its light from this
    #: pose. Not mapped, and not a failure either — a stored fact, kept in
    #: the room as a footprint-less record so "never ran" and "ran, not in
    #: shot" stop looking identical. `reason` carries the sentence.
    unseen: bool = False
    #: This emitter was measured TWICE — once in plan order, once again with
    #: an extended dark settle after its first capture came out at ~zero.
    #: True on the retry's own result whichever way it landed, so "it was
    #: given a second chance" is visible rather than inferred.
    retried: bool = False
    weight: float = 0.0
    dark_frames: int = 0
    lit_frames: int = 0
    saturated_fraction: float = 0.0
    seconds: float = 0.0
    carrier_id: str = ""
    label: str = ""
    ranges: list[dict] = field(default_factory=list)
    #: THE CAPTURE WINDOW in WALL time (not the monotonic run clock): what
    #: the contamination witness is asked about. Recorded whether or not a
    #: witness is configured, because a window nobody asked about is still
    #: the window somebody may ask about later.
    started_at: float = 0.0
    ended_at: float = 0.0
    #: The witness's verdict for that window — clean / contaminated /
    #: witness_unavailable (spectra/services/witness.py). Empty when no
    #: witness is wired, which is not the same as clean and never renders
    #: as it.
    witness: dict = field(default_factory=dict)


@dataclass
class MappingResult:
    room_id: str
    ok: bool
    reason: str = ""
    pose_id: str = ""
    emitters: list[EmitterResult] = field(default_factory=list)
    #: This run measured PART of the room — a calibration amendment naming
    #: one fixture, or a few ranges of one (`scope_plan`). False on every
    #: ordinary run, which is every run declared before amendments existed.
    scoped: bool = False
    #: The carriers this run left holding footprints from more than one run:
    #: it re-measured some of their emitters and deliberately kept the rest.
    #: Empty on an unscoped run by construction, since one drops each
    #: carrier whole. `spectra/services/amendment.py` owns whether mixing is
    #: honest; this records that it happened.
    mixed_carriers: list[str] = field(default_factory=list)
    seconds: float = 0.0
    granularity: str = emitters_mod.DEFAULT_GRANULARITY
    block_pixels: int = emitters_mod.DEFAULT_BLOCK_PIXELS
    #: The settles this run actually used, after bounding — reported, so a
    #: map taken at a slower quality level says so rather than looking like
    #: every other one.
    dark_settle_s: float = DARK_SETTLE_S
    lit_settle_s: float = LIT_SETTLE_S
    #: The capture WINDOWS this run used — at a fixed camera rate these are
    #: how many frames each average was built from, expressed in seconds
    #: (see the note above MIN_CAPTURE_S). Reported for the same reason as
    #: the settles: a map taken at a different quality level says so.
    dark_capture_s: float = DARK_CAPTURE_S
    lit_capture_s: float = LIT_CAPTURE_S
    #: What the camera was asked for and what it answered — the frame size
    #: this map read at, the manual levers if any, and the rate frames were
    #: actually arriving. A footprint is `lit - dark` in a camera's own byte
    #: scale, so the camera's settings belong in the record of the map.
    camera: dict = field(default_factory=dict)
    #: the granularity each carrier ACTUALLY got, after "auto" resolved
    per_carrier: dict = field(default_factory=dict)
    #: everything the enumeration declined to do, named rather than hidden
    problems: list[str] = field(default_factory=list)
    #: what this run DID that he may not have meant — today, a map that came
    #: out as one piece and therefore cannot show a wave travelling. Carried
    #: on the result as well as the plan, because a run started before the
    #: plan was read (or from a phone that never showed it) must still say so.
    warnings: list[str] = field(default_factory=list)
    #: how the run was carried out, when it was not the obvious way — today,
    #: that a carrier was mapped through its fixture's own strip.
    notes: list[str] = field(default_factory=list)
    #: How long this run was allowed to hold the room, in seconds — the
    #: SAME number the plan showed him before he pressed (run_ceiling_s of
    #: the plan's own estimate). Reported so a run that stopped at the
    #: ceiling can be read against the bound it was actually held to.
    hold_ceiling_s: float = 0.0
    #: WHICH named refusal ended this run, when one did ("ownership",
    #: "hold_ceiling", "aborted"). The page needs the sentence, not this —
    #: it exists so a caller can act on the KIND without matching prose.
    refusal: str = ""
    #: True when a refusal ended the run but footprints were kept — "some of
    #: it landed" is a different thing from both success and failure, and
    #: the page says which.
    partial: bool = False

    @property
    def mapped_count(self) -> int:
        return sum(1 for e in self.emitters if e.mapped)

    @property
    def unseen_count(self) -> int:
        """Emitters that RAN and whose light this pose could not see. Counted
        beside the mapped ones because "14 mapped, 8 unseen from this pose"
        is a complete account of a run and "14 mapped" is not."""
        return sum(1 for e in self.emitters if e.unseen)

    @property
    def retried_count(self) -> int:
        return sum(1 for e in self.emitters if e.retried)

    @property
    def recovered_count(self) -> int:
        """Emitters that measured ~zero first time and MAPPED on the retry —
        the count that says whether the extended dark settle is doing real
        work, which is the whole reason the retry is a measurement and not a
        guess."""
        return sum(1 for e in self.emitters if e.retried and e.mapped)

    @property
    def witness_counts(self) -> dict:
        """How the contamination witness judged this run's captures.

        `unclaimed` is the honest count: captures kept with NO clean claim
        made for them, whether because the witness could not be asked or
        because no witness is wired at all. It is deliberately not folded
        into `clean` — "we could not check" and "we checked and it was
        fine" are different facts, and only one of them is evidence."""
        from spectra.services import witness as witness_mod
        clean = contaminated = unclaimed = 0
        for e in self.emitters:
            status = (e.witness or {}).get("status")
            if status == witness_mod.VERDICT_CLEAN:
                clean += 1
            elif status == witness_mod.VERDICT_CONTAMINATED:
                contaminated += 1
            else:
                unclaimed += 1
        return {"clean": clean, "contaminated": contaminated,
                "unclaimed": unclaimed}

    @property
    def summary(self) -> str:
        parts = [f"{self.mapped_count} mapped"]
        if self.recovered_count:
            parts.append(f"{self.recovered_count} of them on a second, "
                         f"slower look")
        if self.unseen_count:
            parts.append(f"{self.unseen_count} unseen from this pose")
        failed = sum(1 for e in self.emitters if not e.mapped and not e.unseen)
        if failed:
            parts.append(f"{failed} could not be measured")
        counts = self.witness_counts
        if counts["contaminated"]:
            parts.append(f"{counts['contaminated']} still reading as taken "
                         f"while the house changed light")
        return ", ".join(parts)

    def as_dict(self) -> dict:
        return {"room_id": self.room_id, "ok": self.ok, "reason": self.reason,
                "mapped_count": self.mapped_count,
                "unseen_count": self.unseen_count, "summary": self.summary,
                "retried_count": self.retried_count,
                "recovered_count": self.recovered_count,
                "dark_settle_s": self.dark_settle_s,
                "lit_settle_s": self.lit_settle_s,
                "dark_capture_s": self.dark_capture_s,
                "lit_capture_s": self.lit_capture_s,
                "camera": self.camera,
                "hold_ceiling_s": self.hold_ceiling_s,
                "pose_id": self.pose_id, "seconds": round(self.seconds, 2),
                "granularity": self.granularity,
                "block_pixels": self.block_pixels,
                "per_carrier": self.per_carrier, "problems": self.problems,
                "scoped": self.scoped, "mixed_carriers": self.mixed_carriers,
                "warnings": self.warnings, "notes": self.notes,
                "refusal": self.refusal, "partial": self.partial,
                "witness": self.witness_counts,
                "emitters": [e.__dict__ for e in self.emitters]}


async def _no_carrier_devices() -> dict:
    return {}


async def _no_fixture_devices() -> list:
    return []


def spectra_owns_lights() -> bool:
    """Whether writes from this process reach the render pipeline IN this
    process. Sub-device capture needs it (`pixelRange` is a vendored effect
    the external LedFX service does not have) and so does a sub-device room
    effect (the gain mask is applied in this process's own frame assembly)."""
    from fx import light_ownership
    return light_ownership.load().owner == light_ownership.SPECTRA


@dataclass
class RunDeps:
    """Every seam one run touches. Production wires the real ones; the check
    script and the tests hand in fakes, so a run is provable end to end
    without a camera, a room, or a light."""
    session: Any                                     # MappingSession-shaped
    get_virtuals: Callable[[], Any]
    open_hold: Callable[..., Any] = flare_preview_hold.open_program_hold
    close_hold: Callable[[], Any] = flare_preview_hold.close_hold
    sleep: Callable[[float], Any] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    save_room: Optional[Callable[[RoomMap], Any]] = None
    #: carrier id -> the device entries its segments name. Two jobs, both
    #: at the CHAIN rather than at the carrier: the emits-light backstop,
    #: and "auto" granularity (a carrier that is all Hue bulbs is never
    #: split). Defaults to empty, which skips neither and resolves auto by
    #: what the virtual itself can do — never by guessing.
    carrier_devices: Callable[[], Any] = _no_carrier_devices
    #: Whether the in-process render path is the one being written. Only
    #: sub-device capture needs it; a whole-device run works either way.
    spectra_owns: Callable[[], bool] = spectra_owns_lights
    #: Bring a virtual up for the capture / put it back afterwards. Only a
    #: run that has to light a fixture's own idle strip uses these.
    activate: Callable[[str], Any] = None              # type: ignore[assignment]
    deactivate: Callable[[str], Any] = None            # type: ignore[assignment]
    #: RAISE A VIRTUAL'S ACTIVE FLAG AND NOTHING ELSE — the restore for a
    #: carrier this run's own activation DISPLACED (DISPLACEMENT, below).
    #: Deliberately not `activate`: that one writes the run's black lamp
    #: onto the virtual first, which is right for an idle strip with no
    #: effect at all and WRONG here, where the hold's revert has already
    #: put his own effect back and only the render thread is missing.
    reactivate: Callable[[str], Any] = None            # type: ignore[assignment]
    #: The LIVE driver objects for this room's fixtures, which is the only
    #: thing that can be asked its firmware brightness (a config entry
    #: cannot — see spectra/services/fixture_brightness.py). Defaults to
    #: none, which makes the whole brightness guard a stated no-op rather
    #: than a crash on a rig that has no driver layer.
    fixture_devices: Callable[[], Any] = _no_fixture_devices
    #: WALL time, for the capture windows the contamination witness is asked
    #: about. Separate from `clock` (monotonic, for durations) on purpose:
    #: an ISO instant on a wire and an elapsed measurement are different
    #: quantities and one clock cannot honestly be both.
    wall: Callable[[], float] = time.time
    #: THE CONTAMINATION WITNESS (spectra/services/witness.py), asked
    #: IMMEDIATELY after each capture window closes: did anything else in
    #: the house change light while we were photographing? Returns one
    #: verdict dict; never raises (an unreachable witness is a MARKED
    #: verdict, never a failed run). None — the default — means no witness
    #: is wired and every capture is recorded with an EMPTY verdict, which
    #: is not a clean claim.
    witness: Optional[Callable[[float, float], Any]] = None
    #: The SETTLED whole-run sweep: the same question asked ONCE more over
    #: the run's whole span at the end, so a row that arrived late still
    #: indicts the capture it overlaps. Takes (start, end) and returns
    #: `(rows, our_entity_tokens)` — the raw rows, judged per capture window
    #: by the caller through `witness.judge`, which is the SAME pure
    #: function the immediate per-window query uses. One fetch, N
    #: judgements, and one definition of the rule.
    witness_sweep: Optional[Callable[[float, float], Any]] = None


async def transient_activate(virtual_id: str) -> None:
    """Bring an idle strip up for a run's own duration — the ONE transient
    activation, shared by the capture (`production_deps().activate`) and a
    room effect (`room_effects.production_deps().activate`), each of which
    puts the strip back through its own deactivate.

    A copy-target device-virtual (`tv-backlight`, the kitchen sconces) whose
    stored config could bring it up on the next load — an `active: true`
    persisted here, or a stored effect beside NO `active` key, which the
    loader reads as active — then a crash or restart before the run's own
    deactivate, is exactly what evicts the copy-mapped carrier (`tv-mapper`)
    on the next config load and strands the Living Room take
    (fx/VENDOR.md #37). THE ORDER IS THE GUARANTEE:

    1. An explicit `active: false` is written to disk FIRST. The strip is
       idle (only a strip the run found asleep reaches here), so the live
       deactivate is a no-op; what lands is the stored flag, on a strip
       that may never have carried one.
    2. The run's own black singleColor (the same lamp the dark step writes)
       is set — an idle virtual may have no effect at all, and the effects
       PUT refuses that. This activates the strip live and persists the
       lamp BESIDE the false already on disk, so no snapshot ever holds an
       effect the loader would bring up.
    3. The flag is raised live with persist=False, which keeps the stored
       `active: false` whatever the live flag became.

    So a kill anywhere inside this call leaves the strip stored
    non-activating, and the lamp itself persists harmlessly (a stored
    effect with an explicit active:false is attached, not activated, at
    load — it evicts nothing). Proven snapshot by snapshot in
    tests/test_capture_active_flag_not_persisted.py."""
    from spectra.services import fx_seam
    await fx_seam.set_virtual_active(virtual_id, False, persist=True)
    await fx_seam.set_virtual_effect(
        virtual_id, MAP_EFFECT_TYPE,
        {"color": BLACK, "brightness": 0.0, "background_brightness": 0.0})
    await fx_seam.set_virtual_active(virtual_id, True, persist=False)


def production_deps(session) -> RunDeps:
    from spectra.services import fx_seam

    # ONE device listing per deps object: the chain is needed for every
    # carrier in the room, and device_console.list_devices() is a real read
    # of the live stack.
    cache: dict[str, list[dict]] = {}

    async def carrier_devices() -> dict[str, list[dict]]:
        if not cache:
            from spectra.services import carriers, device_console
            listing = await device_console.list_devices()
            cache.update(carriers.devices_by_carrier(
                listing.get("devices") or []))
        return cache

    async def activate(virtual_id: str) -> None:
        # Up only for the capture (`activate_for_capture` reaches here for
        # `needed - scope`) and put back by `deactivate_after_capture`. The
        # ordering that keeps the stored config safe lives in ONE place.
        await transient_activate(virtual_id)

    async def deactivate(virtual_id: str) -> None:
        # persist=True (the default): putting the substitute back to sleep
        # is the settled end-state and stores the live flag — which also
        # clears any stored `active: true` a run from before #37 may have
        # left on this device-virtual.
        await fx_seam.set_virtual_active(virtual_id, False)

    async def reactivate(virtual_id: str) -> None:
        # The flag ALONE. The virtual already holds the effect the hold's
        # revert put back; all that is missing is the render thread.
        await fx_seam.set_virtual_active(virtual_id, True)

    async def fixture_devices() -> list:
        # The live driver objects, not the config: only a driver that has
        # resolved its destination carries the WLED helper this reads
        # through (fx/devices/wled.py builds `.wled` at activation).
        from spectra.services.live_host import live
        host = getattr(live, "host", None)
        if host is None:
            return []
        return list(host.devices.values())

    # THE CONTAMINATION WITNESS, wired only when it is configured — an
    # unconfigured host runs exactly as it did before this existed, with
    # every capture recorded UNCLAIMED rather than falsely clean.
    from spectra.services import witness as witness_mod

    witness_fn = sweep_fn = None
    if witness_mod.configured():
        # The scope is read ONCE PER RUN and never cached across runs
        # (River's instruction): a stale scope silently stops indicting
        # whatever the house has gained since. It is not consulted for the
        # subtraction — that is our own exported fixture list — but reading
        # it is what makes "which entities are being watched" part of this
        # run's own record rather than an assumption.
        ours: set[str] = set()
        resolved = {"done": False}

        async def _own_tokens() -> set[str]:
            """WHOSE CHANGES ARE NOT CONTAMINATION — resolved once per deps
            object, which is once per run.

            A RUNNING NIGHT'S OWN EXPORTED FIXTURES are the right answer and
            the tightest one: they are exactly what this run drives, and
            they are the SAME list River's morning backstop is built
            against, so the two worlds cannot disagree about what "ours"
            means.

            Falling back to EVERY SPECTRA-driven fixture for a daytime run
            is deliberate and is the safe direction: a fixture SPECTRA
            drives is never a house light walking into the shot. It is
            slightly loose — a SPECTRA fixture something else drove during a
            capture would not be indicted — and that is a bounded, named
            gap rather than the alternative, which is a daytime run
            subtracting LAST night's fixture list and indicting the wrong
            things."""
            if resolved["done"]:
                return ours
            resolved["done"] = True
            from spectra.services import night_run
            night = night_run.last_night() or {}
            if night.get("state") == night_run.STATE_RUNNING:
                ours.update(witness_mod.own_entities(
                    night.get("fixtures") or []))
                return ours
            chain = await carrier_devices()
            ours.update(witness_mod.own_entities(
                [entry for entries in chain.values() for entry in entries]))
            return ours

        async def witness_fn(start_ts: float, end_ts: float) -> dict:  # noqa: F811
            verdict = await witness_mod.check_window(
                start_ts, end_ts, await _own_tokens())
            return verdict.as_dict()

        async def sweep_fn(start_ts: float, end_ts: float):  # noqa: F811
            """ONE settled query over the run's whole span. The caller
            judges each capture window against these rows with the same
            pure function the immediate query uses — nothing here re-asks
            per window, which would be N more round trips for rows already
            in hand."""
            try:
                rows = await witness_mod.fetch_changes(start_ts, end_ts)
            except witness_mod.WitnessUnavailable as exc:
                logger.info("room mapping: settled witness sweep "
                            "unavailable: %s", exc)
                return [], set()
            return rows, await _own_tokens()

    return RunDeps(session=session,
                   get_virtuals=fx_seam.get_virtuals,
                   carrier_devices=carrier_devices,
                   activate=activate, deactivate=deactivate,
                   reactivate=reactivate,
                   fixture_devices=fixture_devices,
                   witness=witness_fn, witness_sweep=sweep_fn,
                   save_room=light_field.put_room)


async def live_virtual_ids(get_virtuals: Callable[[], Any]) -> list[str]:
    """Every virtual that is ACTIVE with an effect right now — the same
    scope av_sync_pattern's whole-room flash takes. An inactive virtual is
    left alone: writing one would activate something the room was not
    running, and the revert could not put that back."""
    live = await get_virtuals() or {}
    out = []
    for vid, v in live.items():
        eff = (v or {}).get("effect") or {}
        if (v or {}).get("active", True) and eff.get("type"):
            out.append(vid)
    return sorted(out)


async def resolve_plan(room: RoomMap, deps: RunDeps, scope: list[str],
                       granularity: str, block_pixels: int):
    """The run's emitter list, resolved against what is LIVE right now.

    A carrier that is not rendering is not enumerated and says so by name.
    The carrier->devices chain comes from the device listing (the one
    definition of that mapping) and is what the emits-light backstop checks.

    SUBSTITUTES ARE RESOLVED AGAINST *ALL* VIRTUALS, not the live ones. His
    `tv-mapper` is copy-mapped and cannot be lit in parts; the fixture's own
    560-pixel span virtual `tv-backlight` can, and is INACTIVE — so looking
    only at what is currently rendering would find nothing and refuse the
    one route that works. The run brings it up for the capture and puts it
    back (ACTIVATION, in run_mapping)."""
    live = await deps.get_virtuals() or {}
    in_scope = set(scope)
    # Participation, not membership: a DESELECTED member is not enumerated,
    # so a run never lights it and never overwrites what it already measured.
    members = room.selected_carrier_ids()
    virtuals = {c: live[c] for c in members
                if c in live and c in in_scope}
    chain_failure = ""
    try:
        chains = await deps.carrier_devices()
    except Exception as exc:                           # noqa: BLE001
        logger.exception("room mapping: carrier chain lookup failed")
        chains = {}
        # SURFACED, not just logged: with no chain the emits-light backstop
        # cannot run, so this run is proceeding with one of its own checks
        # switched off. A human has to be told that, not the journal.
        chain_failure = (f"the device list could not be read ({exc}), so this "
                         f"run cannot check that each carrier's chain reaches "
                         f"a real light — it will map whatever is rendering")
    substitutes = {}
    for carrier_id, carrier in virtuals.items():
        found = emitters_mod.substitutes_for(carrier_id, carrier,
                                             chains.get(carrier_id) or [], live)
        if found:
            substitutes[carrier_id] = found
    plan = emitters_mod.plan_run(members, virtuals,
                                 {c: chains.get(c, []) for c in members
                                  if c in chains},
                                 substitutes=substitutes,
                                 granularity=granularity,
                                 block_pixels=block_pixels)
    if chain_failure:
        plan.problems.insert(0, chain_failure)
    # BEFORE THE COST: each fixture's own firmware brightness, read while
    # the room is still lit and nothing has been spent. A turned-down
    # fixture scales everything it emits, so a map taken like that measures
    # the dimmer — his first map's weights came out about ten times too
    # small for exactly this reason, and nothing told him. Spectra never
    # raises it (Home Assistant's, 2026-10-12): it warns and measures as is.
    readings, devices = await fixture_readings(plan, chains, deps)
    plan.brightness = [r.as_dict() for r in readings]
    warning = fixture_brightness.warning_for(readings)
    if warning:
        plan.warnings.insert(0, warning)
    for r in readings:
        if r.state == "unreadable":
            plan.problems.append(r.reason)
    return plan


async def _chains(deps: RunDeps) -> dict:
    try:
        return await deps.carrier_devices() or {}
    except Exception:                                  # noqa: BLE001
        return {}


async def fixture_readings(plan, chains: dict, deps: RunDeps):
    """(readings, live driver objects) for the fixtures THIS plan will
    light — never the whole house, so a lamp in another room is never
    read.

    Resolved through the carrier->devices chain the plan already uses, so
    there is no second idea anywhere of which fixtures a run touches."""
    wanted = set()
    for e in plan.emitters:
        for d in chains.get(e.carrier_id, []) or []:
            if d.get("id"):
                wanted.add(str(d["id"]))
    if not wanted:
        return [], []
    try:
        devices = [d for d in (await deps.fixture_devices() or [])
                   if str(getattr(d, "id", "") or "") in wanted]
    except Exception as exc:                           # noqa: BLE001
        logger.info("room mapping: no driver layer to read brightness: %s", exc)
        return [], []
    return await fixture_brightness.read_all(devices), devices


def _note_firmware_brightness(plan, chains: dict) -> None:
    """Give each emitter the plan's readings for the fixtures it lights.

    By LIT virtual: a copy carrier mapped through one fixture's own
    strip lights that fixture alone, while the carrier's chain names every
    fixture it copies to. So a lit virtual missing from the chains records
    nothing rather than borrowing the carrier's."""
    levels = {b["device_id"]: b["value"] for b in plan.brightness}

    def noted(e: Emitter) -> Emitter:
        devices = [d for v in e.virtual_ids for d in chains.get(v) or []]
        return replace(e, firmware_brightness={
            str(d["id"]): levels[str(d["id"])] for d in devices
            if str(d.get("id")) in levels})

    plan.emitters = [noted(e) for e in plan.emitters]


@dataclass
class CaptureActivation:
    """What this run did to the room's `active` flags, and what it therefore
    owes back — the record `deactivate_after_capture` needs to undo BOTH
    halves.

    Deliberately NOT a tuple, and deliberately not unpackable: the historic
    three-value return let a call site keep `activated` alone and hand that
    to the restore, which is exactly how the displaced carrier's half went
    missing for every path at once. A caller now either carries the whole
    record or fails loudly at the seam."""
    #: What this run may write to from here: the live scope with the
    #: newly-activated ids folded in and the DISPLACED ones taken out (they
    #: cannot render, and writing to one fights the substitute for the
    #: device — see `activate_for_capture`).
    scope: list[str] = field(default_factory=list)
    #: Brought up by this run — to be put back to sleep afterwards.
    activated: list[str] = field(default_factory=list)
    #: Could NOT be brought up, each with its reason.
    failed: list[str] = field(default_factory=list)
    #: Was rendering before this run's activation and is not any more —
    #: DISPLACEMENT (below). To be put back to RENDERING afterwards.
    displaced: list[str] = field(default_factory=list)
    #: What the liveness read was told about the two lists above.
    hold: Optional[frame_watchdog.CaptureHold] = None


@dataclass
class CaptureRestore:
    """What the restore could not put back, split by which direction it
    failed in. A fixture left rendering and a carrier left dark are two
    different changes to his room and read as two different sentences."""
    #: Brought up for the capture, still rendering — his room is lit.
    left_on: list[str] = field(default_factory=list)
    #: Displaced by the capture, still NOT rendering — writes to it land on
    #: nothing, which is the whole defect this record exists for.
    not_restored: list[str] = field(default_factory=list)


async def _rendering_now(deps: RunDeps) -> Optional[set[str]]:
    """The set of virtuals rendering right now, by the SAME predicate
    `live_virtual_ids` uses — or None when it could not be read.

    None, never an empty set: "nothing is rendering" and "I could not
    look" are different facts, and the caller must not treat the second as
    evidence that everything was displaced."""
    try:
        return set(await live_virtual_ids(deps.get_virtuals))
    except Exception:                                  # noqa: BLE001
        logger.warning("room mapping: could not read which virtuals are "
                       "rendering; this run cannot tell whether its own "
                       "activation displaced anything", exc_info=True)
        return None


async def activate_for_capture(plan, scope: list[str], deps: RunDeps
                               ) -> "CaptureActivation":
    """Bring up any virtual this run must light that is not rendering, and
    say what the run now owes the room back.

    ACTIVATION, and why the run owns it: a substitute strip
    (`resolve_plan`) is typically INACTIVE — that is why the carrier was
    standing in front of it in the first place. The run already holds the
    room and writes effects, so lighting one more virtual is the same act
    it is already performing; what it must not do is leave the room
    changed. The hold's snapshot covers the EFFECT on a virtual it can see,
    but it cannot restore an `active` flag it never observed as false — so
    the flag is this function's to remember and `deactivate_after_capture`
    below is what puts it back. Verified, not assumed:
    tests/test_capture_activation.py drives a real headless host and reads
    the flag after the run.

    DISPLACEMENT — the other half of the same act, and the half that was
    missing until 2026-09-06. Activating a virtual is not a private thing:
    `fx/devices/__init__.py::Device.add_segments_batch` deactivates every
    EXTERNAL virtual streaming to a device whose own device-virtual comes
    up. So bringing up his `tv-backlight` to light one block of it takes
    the copy-mapped `tv-mapper` standing in front of it OFF THE AIR, and
    putting the substitute back to sleep does not bring the carrier back:
    it is left holding its effect with no render thread, so every write to
    it lands on nothing (liveness `activation_gaps`, a fixture stuck on a
    static frame, and a lever self-test that finds no carrier rendering).

    It is MEASURED, never inferred from the device layer's rules: what was
    rendering is read before the activation and again after it, and the
    difference — minus what this run deliberately brought up — is what it
    displaced. A read that fails claims nothing rather than guessing, since
    the corrective act is itself a write to his room.

    A DISPLACED VIRTUAL LEAVES THE CAPTURE SCOPE for the rest of the run,
    and that is not tidiness — it is MEASURED
    (`tests/test_capture_carrier_restore.py`, and do not re-reason it from
    the source). It cannot render while its substitute holds the device, so
    it emits nothing and the dark step has nothing to darken on it. But it
    still HOLDS an effect, so a write to it takes `fx/facade.py`'s own
    repair branch (`_verify_effect_took`, deviation #29), which activates
    it to make the write real — and THAT knocks the substitute back off the
    air. The two then trade the device on every write, and with the
    carrier's black write last in the payload the LAMP IS INACTIVE at the
    moment the camera looks: the device measures 0.0 on every pass, every
    emitter, which is a run that maps nothing and cannot say why. Keeping
    it out of scope is what makes the substitute's own lamp the only thing
    driving that device for the whole run.

    Returns a `CaptureActivation`; the run's own `finally` hands the WHOLE
    record to `deactivate_after_capture`."""
    needed = {v for e in plan.emitters for v in e.virtual_ids}
    missing = sorted(needed - set(scope))
    if not missing:
        return CaptureActivation(
            scope=list(scope),
            hold=frame_watchdog.declare_capture((), ()))
    # What was rendering before this run touched anything. READ, so that a
    # virtual that stopped between the plan and here is not mistaken for
    # one this activation displaced; `scope` — which IS the caller's own
    # `live_virtual_ids` reading — is the fallback when the read fails, so
    # a momentary read failure costs accuracy, never the restore itself.
    before = await _rendering_now(deps)
    if before is None:
        before = set(scope)
    activated: list[str] = []
    failed: list[str] = []
    for vid in missing:
        if deps.activate is None:
            failed.append(f"{vid}: this run has no way to bring a virtual up")
            continue
        try:
            await deps.activate(vid)
        except Exception as exc:                       # noqa: BLE001
            logger.exception("room mapping: could not activate %s for the "
                             "capture", vid)
            from spectra.services import witness
            failed.append(witness.sconce_diagnostic(
                f"{vid}: could not be brought up for the capture "
                f"({type(exc).__name__}: {exc})",
                sconce_involved=witness.mentions_sconce(vid)))
            continue
        activated.append(vid)
    displaced: list[str] = []
    if activated:
        after = await _rendering_now(deps)
        # A read that FAILED claims nothing: the corrective act is itself a
        # write to his room, and "I could not look" is not evidence that
        # everything stopped rendering.
        if after is not None:
            displaced = sorted(before - after - set(activated))
            if displaced:
                logger.info("room mapping: bringing up %s took %s off the "
                            "air; it will be put back after the capture",
                            ", ".join(activated), ", ".join(displaced))
    return CaptureActivation(
        scope=sorted((set(scope) | set(activated)) - set(displaced)),
        activated=activated, failed=failed, displaced=displaced,
        hold=frame_watchdog.declare_capture(activated, displaced))


async def deactivate_after_capture(activation: "CaptureActivation",
                                   deps: RunDeps) -> "CaptureRestore":
    """Put the room's `active` flags back exactly as they were: what
    `activate_for_capture` brought up goes back to sleep, and what it
    DISPLACED goes back on the air. Never raises: this runs in a `finally`,
    and a room already handed back must not turn a finished map into a 500.

    THE ORDER IS THE SEMANTICS. The substitute is put to sleep FIRST, so
    that re-activating the carrier is not immediately undone by the device
    layer's own exclusion rule in the other direction, and so the carrier
    never briefly fights the strip for the same pixels.

    Returns what could not be put back, split by direction — a fixture left
    rendering and a carrier left dark are both REAL changes to his room and
    are the one thing that must never be only a log line."""
    frame_watchdog.release_capture(activation.hold)
    try:
        return await _restore_after_capture(activation, deps)
    finally:
        # A carrier still down from here is a real gap.
        frame_watchdog.end_capture(activation.hold)


async def _restore_after_capture(activation: "CaptureActivation",
                                 deps: RunDeps) -> "CaptureRestore":
    out = CaptureRestore()
    for vid in activation.activated:
        if deps.deactivate is None:
            out.left_on.append(vid)
            continue
        try:
            await deps.deactivate(vid)
        except Exception as exc:                       # noqa: BLE001
            logger.warning("room mapping: could not deactivate %s after the "
                           "capture — it is left rendering", vid,
                           exc_info=True)
            out.left_on.append(f"{vid} ({type(exc).__name__}: {exc})")
    if not activation.displaced:
        return out
    # Only what is STILL down: the hold's own revert can already have
    # repaired one on its way out (fx/facade.py's `_verify_effect_took`),
    # and re-activating a virtual that is rendering would join and respawn
    # its render thread for nothing.
    still = await _rendering_now(deps)
    for vid in activation.displaced:
        if still is not None and vid in still:
            continue
        if deps.reactivate is None:
            out.not_restored.append(
                f"{vid}: this run has no way to put a virtual back on the air")
            continue
        try:
            await deps.reactivate(vid)
        except Exception as exc:                       # noqa: BLE001
            logger.warning("room mapping: could not put %s back on the air "
                           "after the capture — writes to it will land on "
                           "nothing", vid, exc_info=True)
            out.not_restored.append(f"{vid} ({type(exc).__name__}: {exc})")
            continue
        logger.info("room mapping: put %s back on the air after the capture",
                    vid)
    return out


def scope_plan(room: RoomMap, plan, carrier_ids: Optional[list[str]],
               emitter_ids: Optional[list[str]]) -> tuple[str, list[str]]:
    """NARROW A RESOLVED PLAN to the named carriers or emitters, and answer
    the one question that needs the plan in hand: would leaving the
    unmeasured footprints in place put TWO GRANULARITIES on one carrier?

    Returns `(refusal_sentence, mixed_carrier_ids)` and MUTATES `plan.emitters`
    to the chosen subset. `("", [])` for an unscoped run — every caller
    before amendments existed passes None for both and this is a no-op.

    THE INVARIANT IT DEFENDS is `RoomMap.drop_carrier_footprints`' own: a
    carrier carries footprints from exactly ONE granularity, or the room
    effect drives the same pixels twice and dims that fixture twice. An
    amendment that re-measures three ranges of a wrapped TV is safe because
    the ranges it leaves behind are ranges THIS SAME PLAN would produce; one
    that re-measures a range of a carrier whose stored footprint is the
    WHOLE carrier is not, and it refuses BY NAME with the two ways out
    rather than mixing.

    A NAMED THING THAT DOES NOT RESOLVE IS A REFUSAL, never a silent
    narrowing: an amendment that asked for four emitters and measured three
    would report success while leaving the fourth at last month's reading,
    which is exactly the quiet lie the calibration record exists to end.
    `pose_fingerprint.measure` takes the other choice for its own anchors
    (a missing anchor is carried as an unreadable reference) and is right
    to — a fingerprint is a comparison whose whole job is to survive a
    changed room, where an amendment is a MEASUREMENT he asked for by
    name."""
    wanted_carriers = [c for c in (carrier_ids or []) if c]
    wanted_emitters = [e for e in (emitter_ids or []) if e]
    if not wanted_carriers and not wanted_emitters:
        return "", []

    producible: dict[str, set] = {}
    for e in plan.emitters:
        producible.setdefault(e.carrier_id, set()).add(e.emitter_id)

    chosen = list(plan.emitters)
    if wanted_carriers:
        missing = [c for c in wanted_carriers if c not in producible]
        if missing:
            return mapping_refusals.amendment_carrier_unresolved(
                missing, sorted(producible)), []
        chosen = [e for e in chosen if e.carrier_id in set(wanted_carriers)]
    if wanted_emitters:
        have = {e.emitter_id for e in chosen}
        missing = [w for w in wanted_emitters if w not in have]
        if missing:
            return mapping_refusals.amendment_emitter_unresolved(
                missing, plan.granularity, plan.block_pixels), []
        chosen = [e for e in chosen if e.emitter_id in set(wanted_emitters)]
    if not chosen:
        return mapping_refusals.amendment_scope_empty(), []
    if not wanted_emitters:
        # A CARRIER-SCOPED RUN RE-TAKES EACH CARRIER IT TOUCHES WHOLE, so
        # nothing of theirs is left behind and nothing mixes — the caller
        # drops them wholesale exactly as an unscoped run does. That is what
        # makes "amend one fixture" the common, ungated case, and it is also
        # what lets an amendment CHANGE a carrier's granularity: the stored
        # footprints of the old shape go with the drop rather than being
        # stranded beside the new ones.
        plan.emitters = chosen
        return "", []

    taking = {e.emitter_id for e in chosen}
    mixed: list[str] = []
    for carrier_id in sorted({e.carrier_id for e in chosen}):
        kept = [f for f in room.emitters_for_carrier(carrier_id)
                if f.emitter_id not in taking]
        if not kept:
            continue
        stray = sorted(f.emitter_id for f in kept
                       if f.emitter_id not in producible.get(carrier_id, set()))
        if stray:
            return mapping_refusals.amendment_granularity_conflict(
                carrier_id, stray, plan.granularity), []
        mixed.append(carrier_id)
    plan.emitters = chosen
    return "", mixed


async def run_mapping(room: RoomMap, deps: RunDeps, *,
                      granularity: str = emitters_mod.DEFAULT_GRANULARITY,
                      block_pixels: int = emitters_mod.DEFAULT_BLOCK_PIXELS,
                      carrier_ids: Optional[list[str]] = None,
                      emitter_ids: Optional[list[str]] = None,
                      dark_settle_s: Optional[float] = None,
                      lit_settle_s: Optional[float] = None,
                      dark_capture_s: Optional[float] = None,
                      lit_capture_s: Optional[float] = None,
                      camera: Optional["capture_settings.CameraRequest"] = None,
                      ) -> MappingResult:
    """Map every emitter in `room` at the chosen granularity, one short
    held-room hold each.

    REFUSES BEFORE TOUCHING A LIGHT when the camera is not locked — the
    whole instrument's honesty (spectra/services/mapping_session.py's
    docstring). The refusal names the phone and the capability; nothing is
    written, nothing is stored, and the room never goes dark for a run that
    could not have produced a comparable map anyway.

    REFUSES THE SAME WAY when a sub-device granularity is asked for while
    spot-effects owns the lights: the range lamp is a vendored effect in
    THIS process and the external LedFX service has never heard of it, so
    the write would fail at the seam half-way through a dark room.

    THE CAMERA STAYS AT THE MAP'S OWN 320x180 (2026-09-01). A footprint is
    a 64x36 grid and more pixels buy it nothing, so the wire-frame raise is
    the COMMISSIONING read's alone and night runs cost exactly what they
    always did — this run ASSERTS that size rather than assuming it, since
    a commissioning pass earlier in the same session borrowed 1080p.

    `carrier_ids` / `emitter_ids` SCOPE THE RUN to part of the room — how a
    calibration amendment re-measures one fixture, or a few ranges of one,
    without spending the room's dark time on everything else. Both default
    None, which is every carrier of the room: a run declared before these
    existed does exactly what it always did. `spectra/services/amendment.py`
    is the binding statement for when the RESULT of a scoped run may be
    mixed with what the map already holds; what is enforced HERE is the one
    invariant that needs the plan in hand — see `scope_plan`.

    `camera` is this run's optional levers (`capture_settings.CameraRequest`
    — manual integration time and gain). None means the shipped behaviour
    exactly: converge-then-freeze, nothing asked for, nothing changed. A
    lever the camera did not TAKE refuses by name on the read-back, and a
    long integration widens the capture windows so MIN_FRAMES is still
    averaged (`capture_windows`)."""
    started = deps.clock()
    sess = deps.session
    dark_settle = clamp_settle(dark_settle_s, DARK_SETTLE_S)
    lit_settle = clamp_settle(lit_settle_s, LIT_SETTLE_S)
    dark_capture = clamp_capture(dark_capture_s, DARK_CAPTURE_S)
    lit_capture = clamp_capture(lit_capture_s, LIT_CAPTURE_S)
    # THE MAP READS AT ITS OWN FRAME SIZE, asserted rather than assumed: a
    # commissioning pass earlier in this session borrowed 1080p, and a
    # footprint gains nothing from it while costing 36x the bandwidth.
    req = capture_settings.CameraRequest(
        frame_size=(camera.frame_size if camera and camera.frame_size
                    else capture_settings.MAP_PROFILE),
        exposure_time=camera.exposure_time if camera else None,
        gain=camera.gain if camera else None,
        white_balance=camera.white_balance if camera else None,
        focus=camera.focus if camera else None,
        notes=list(camera.notes) if camera else [])
    dark_capture, lit_capture, exposure_refusal, window_note = capture_windows(
        dark_capture, lit_capture, req.exposure_time,
        sess.observed_fps() or mapping_session.FRAME_FPS)
    result = MappingResult(room_id=room.id, ok=False,
                           pose_id=getattr(sess, "pose_id", ""),
                           granularity=granularity, block_pixels=block_pixels,
                           dark_settle_s=dark_settle, lit_settle_s=lit_settle,
                           dark_capture_s=dark_capture,
                           lit_capture_s=lit_capture)
    result.notes.extend(req.notes)
    if window_note:
        result.notes.append(window_note)
    refusal = sess.refusal()
    if refusal:
        result.reason = refusal
        return result
    if exposure_refusal:
        result.reason, result.refusal = exposure_refusal, "exposure"
        return result
    if not room.carrier_ids:
        result.reason = "this room has no carriers assigned yet"
        return result
    if not room.selected_carrier_ids():
        result.reason = ("every carrier in this room is deselected — select "
                         "at least one to map")
        return result
    # THE RUN WAS ALREADY STOPPED (HOUS-372-12). A reading is the LAST
    # stage of a night, so by the time one starts the stop may have arrived
    # during the lever self-test, the pose check, or the gap between the
    # pose check and the queue — and the reset below used to wipe all
    # three. Refused before the camera is commanded and before the room
    # goes dark, so nothing is lit for a night that is already over.
    #
    # `refusal="stopped"` is the queue's own word for it, so the item lands
    # on the record as stopped rather than as some reading that failed.
    stopped = run_stop.stopped()
    if stopped:
        result.reason, result.refusal = stopped, "stopped"
        return result
    # NOT A BARE `= None` (HOUS-372-12): a stop belongs to the night, not
    # to the stage in flight when it arrived. This clears the previous
    # stage's `run_abort` and re-seeds a live stop, which is what the
    # per-emitter checks below (`_map_one`'s own caller) already read.
    run_stop.seed(sess)

    # ASK THE CAMERA, THEN READ IT BACK, BEFORE THE ROOM GOES DARK. The
    # request is a request; `sess.lock` is what the device said, and the two
    # gates below read only the second. A run that asked for nothing (every
    # run before 2026-09-01, and every ordinary one after it) passes both
    # trivially — `camera_refusal` returns None when nothing manual was
    # asked for, and the frame size is the one the session already runs at.
    await sess.apply_camera(req)
    got = await sess.await_frame_size(req.frame_size, FRAME_SWITCH_WAIT_S)
    # AND WAIT FOR THE CAMERA TO ANSWER, not just for a frame: a size that
    # was already right returns from the line above instantly, and the
    # manual gate would then read the PREVIOUS request's read-back. See
    # `capture_settings.CameraNegotiation.await_camera`.
    await sess.await_camera(FRAME_SWITCH_WAIT_S)
    result.camera = {"requested": req.as_wire(),
                     "frame_size": {"width": got[0], "height": got[1]},
                     "source_size": {"width": sess.source_size[0],
                                     "height": sess.source_size[1]},
                     "lock": sess.camera_lock_view(),
                     "observed_fps": sess.observed_fps()}
    problem = sess.frame_refusal(req.frame_size) or sess.camera_refusal()
    if problem:
        result.reason, result.refusal = problem, "camera"
        return result

    try:
        scope = await live_virtual_ids(deps.get_virtuals)
    except Exception as exc:                           # noqa: BLE001
        # An ownership state is EXPECTED here (his room is one press from
        # released) and gets its own sentence; anything else is a real bug
        # and still raises, because inventing a sentence for it would lie.
        named = mapping_refusals.ownership_refusal(exc)
        if named is None:
            raise
        result.reason = named
        result.refusal = "ownership"
        return result
    if not scope:
        result.reason = ("no virtual is rendering anything right now — is "
                         "Disco Lights driving the room?")
        return result

    try:
        plan = await resolve_plan(room, deps, scope, granularity, block_pixels)
    except Exception as exc:                           # noqa: BLE001
        named = mapping_refusals.ownership_refusal(exc)
        if named is None:
            raise
        result.reason = named
        result.refusal = "ownership"
        return result
    result.per_carrier = dict(plan.per_carrier)
    result.problems = list(plan.problems)
    result.warnings = list(plan.warnings)
    # EXTEND, never assign: the camera request's own clamp notes and the
    # capture-window widening note are already on the result by here, and
    # an assignment would silently drop the one thing that explains why
    # this run is longer than the plan quoted.
    result.notes.extend(plan.notes)
    scope_refusal, mixed = scope_plan(room, plan, carrier_ids, emitter_ids)
    if scope_refusal:
        result.reason, result.refusal = scope_refusal, "scope"
        return result
    result.scoped = bool(carrier_ids or emitter_ids)
    result.mixed_carriers = mixed
    if not plan.emitters:
        result.reason = ("nothing to map: " + "; ".join(plan.problems)
                         if plan.problems else
                         "nothing to map — no carrier of this room is "
                         "rendering right now")
        return result
    # BEFORE THE COST, AND BEFORE THE ROOM GOES DARK: one continuous hold has
    # a hard cap, and a plan past it refuses BY NAME rather than being
    # quietly truncated to whatever fits. Nothing here touches his
    # granularity or block size — the plan prices his decision, it never
    # corrects it.
    # Priced with THIS run's own four waits, not the shipped defaults the
    # plan page quotes — a sweep at half the dwell must be bounded by the
    # run it is about to do.
    estimate_s = run_estimate_s(len(plan.emitters), dark_settle, dark_capture,
                                lit_settle, lit_capture)
    result.hold_ceiling_s = run_ceiling_s(estimate_s)
    too_long = too_long_refusal(estimate_s)
    if too_long:
        result.reason = too_long
        result.refusal = "too_long"
        return result
    if any(not e.whole_carrier for e in plan.emitters) and not deps.spectra_owns():
        result.reason = (
            "mapping below whole-device granularity needs Disco Lights to be "
            "driving the lights: the range lamp is an effect inside this "
            "process, and the external LedFX service does not have it. Take "
            "the room back, or map at 'Whole device' granularity.")
        return result

    # A carrier carries footprints from exactly ONE granularity: re-mapping
    # a TV per segment must not leave last week's whole-carrier footprint
    # beside the new ranges, where the room effect would drive both and dim
    # the fixture twice.
    #
    # A CARRIER THIS RUN ONLY PARTLY RE-MEASURES IS NOT DROPPED — that is
    # amend-in-part, and it is safe here only because `scope_plan` has
    # already proven every footprint being LEFT BEHIND is one this same plan
    # would produce, i.e. the same granularity. `put_footprint` replaces the
    # re-measured ones by id as it goes, so exactly the amended emitters
    # change and the rest keep the run that took them.
    for carrier_id in {e.carrier_id for e in plan.emitters}:
        if carrier_id in mixed:
            continue
        room.drop_carrier_footprints(carrier_id)

    activation = await activate_for_capture(plan, scope, deps)
    scope = activation.scope
    for problem in activation.failed:
        result.problems.append(problem)
    if activation.activated:
        result.notes.append(
            f"Brought up {', '.join(activation.activated)} for the capture "
            f"and put {'it' if len(activation.activated) == 1 else 'them'} "
            f"back afterwards.")
    if activation.displaced:
        result.notes.append(
            f"{', '.join(activation.displaced)} was off the air for the "
            f"capture (the fixture's own strip held the device) and was put "
            f"back on it afterwards.")
    try:
        # THE FIXTURE'S OWN BRIGHTNESS IS MEASURED AS IS — Home Assistant's,
        # never written (2026-10-12). The plan already read it and warned;
        # the run's notes say which fixtures were captured below full.
        readings = [fixture_brightness.FixtureBrightness(**{
            "device_id": b["device_id"], "state": b["state"],
            "value": b["value"], "reason": b["reason"]})
            for b in (getattr(plan, "brightness", None) or [])]
        chains = await _chains(deps)
        _, fixtures = await fixture_readings(plan, chains, deps)
        _note_firmware_brightness(plan, chains)
        async with fixture_brightness.measured_as_is(fixtures, readings) as as_is:
            await _capture_all(room, plan, scope, deps, result,
                               dark_settle, lit_settle,
                               dark_capture, lit_capture)
        if as_is.note:
            result.notes.append(as_is.note)
    finally:
        # THE ONE RELEASE. The room was taken dark once and comes back once,
        # here, whatever ended the run — a finished sweep, his Stop, an
        # ownership loss, the ceiling, or a bug. Letting this raise would
        # turn a stated partial back into a 500, and the hold's own sweep
        # owns the room from here if it does fail.
        try:
            await deps.close_hold()
        except Exception:                              # noqa: BLE001
            logger.warning("room mapping: releasing the hold at the end of "
                           "the run failed; the hold sweep owns it from here",
                           exc_info=True)
        restore = await deactivate_after_capture(activation, deps)
        if restore.left_on:
            result.problems.append(
                f"left rendering after the capture (they were idle before "
                f"it): {', '.join(restore.left_on)} — turn them off on the "
                f"devices page, or run the map again")
        if restore.not_restored:
            result.problems.append(
                mapping_refusals.carrier_not_restored(restore.not_restored))

    result.seconds = deps.clock() - started
    mapped = [e for e in result.emitters if e.mapped]
    result.partial = bool(mapped) and bool(result.refusal or sess.run_abort)
    # A run that STOPPED is never "ok", however much it managed first — but
    # what it managed is kept, and `partial` is how the page says both.
    result.ok = bool(mapped) and not sess.run_abort and not result.refusal
    if sess.run_abort and not result.refusal:
        result.refusal = "aborted"
    if not result.reason and not mapped:
        result.reason = (
            "nothing in this room was visible from where the phone was "
            "standing — every emitter lit, and none of its light landed in "
            "the frame. Move to somewhere that can see them and map again."
            if result.unseen_count and result.unseen_count == len(result.emitters)
            else "no emitter produced a footprint — see each one's reason")
    return result


async def _capture_all(room: RoomMap, plan, scope: list[str], deps: RunDeps,
                       result: "MappingResult", dark_settle: float,
                       lit_settle: float, dark_capture: float,
                       lit_capture: float) -> None:
    """Every emitter in plan order, under ONE continuous dark hold, followed
    by ONE retry pass over whatever measured ~zero, with an extended dark
    settle. The hold is opened by the first emitter's own dark step and is
    released by `run_mapping`'s finally — never here, and never between two
    emitters.

    ONE PROGRAM FOR THE WHOLE RUN: the scope is the room, which does not
    change as emitters go by, so only which piece is lit is re-selected.
    That is what keeps the hold's snapshot a single read of the show, taken
    before anything was written.

    WHY THE RETRY IS A SECOND PASS AND NOT AN IMMEDIATE RE-TAKE: it is a
    DISCRIMINATING measurement, and it re-measures with real time and other
    emitters in between rather than on the spot. Its original leading
    hypothesis — the previous emitter's fade bleeding into this emitter's
    dark reference — is now largely closed by construction (the room no
    longer comes back between captures at all; see the module docstring), so
    the retry stands as cheap insurance against a genuinely contaminated
    reference rather than as an explanation of anything.

    ONE retry, never a loop: a second failure is an answer ("this pose
    cannot see it"), not a reason to keep the room dark longer."""
    program = MappingProgram(scope)
    stopped = await _capture_pass(room, program, plan.emitters, scope, deps,
                                  result, dark_settle, lit_settle,
                                  dark_capture, lit_capture)
    if stopped:
        return
    retry = [e for e in plan.emitters
             if any(r.emitter_id == e.emitter_id and r.unseen
                    for r in result.emitters)]
    if not retry:
        # No unseen emitters is not the end of the run: the contamination
        # sweep is a separate question and still has to be asked.
        await _retake_contaminated(room, program, plan, scope, deps, result,
                                   dark_settle, lit_settle, dark_capture,
                                   lit_capture)
        return
    logger.info("room mapping: %d emitter(s) measured ~zero; one retry with "
                "a %.1fx dark settle", len(retry), RETRY_DARK_SETTLE_X)
    # SAID, not silent: the run is now longer than the plan's estimate, and
    # a piece that ends up mapped was mapped on a second look. Both are
    # things he would otherwise have to infer from a clock.
    result.notes.append(
        f"{len(retry)} piece{'' if len(retry) == 1 else 's'} measured no "
        f"light first time, so {'it was' if len(retry) == 1 else 'they were'} "
        f"looked at once more with the room left dark "
        f"{RETRY_DARK_SETTLE_X:g}x as long — that adds about "
        f"{len(retry) * (dark_capture + lit_capture + lit_settle + dark_settle * RETRY_DARK_SETTLE_X):.0f}s "
        f"to this run.")
    await _capture_pass(room, program, retry, scope, deps, result,
                        dark_settle * RETRY_DARK_SETTLE_X, lit_settle,
                        dark_capture, lit_capture, retry_pass=True)
    await _retake_contaminated(room, program, plan, scope, deps, result,
                               dark_settle, lit_settle, dark_capture,
                               lit_capture)


async def _retake_contaminated(room: RoomMap, program: "MappingProgram", plan,
                               scope: list[str], deps: RunDeps,
                               result: "MappingResult", dark_settle: float,
                               lit_settle: float, dark_capture: float,
                               lit_capture: float) -> None:
    """THE CONTAMINATION RE-TAKE — the last pass of a run, over exactly the
    captures the house walked into.

    A footprint is `lit - dark` in one camera's scale. A house light coming
    on between those two frames is measured as the fixture's own light, and
    nothing downstream can tell the difference — the same class of failure
    the exposure lock and the firmware-brightness guard each refuse, arriving
    by a door this instrument could not see through until River's witness
    existed.

    TWO QUESTIONS, ONE PASS. Each capture was already asked about
    IMMEDIATELY as it closed (`_capture_pass`), which catches everything the
    witness had recorded by then; this adds ONE SETTLED SWEEP over the run's
    whole span, so a row that arrived late still indicts the capture it
    overlaps. Both verdicts feed the same single re-take, and a window is
    contaminated if EITHER says so.

    ONE RE-TAKE, NEVER A LOOP — the unseen retry's own rule, for the same
    reason: a second contamination is an answer about the evening (somebody
    is up, or an automation is running), not a reason to keep his room dark
    until it stops. The re-take's own immediate verdict is recorded and
    stands.

    WITNESS-UNAVAILABLE NEVER TRIGGERS A RE-TAKE and never ends a run
    (River's instruction): the capture is KEPT, stamped, and NO CLEAN CLAIM
    is made for it. "We could not check" is a third thing, exactly as DARK /
    EMITTING / UNKNOWN is in `night_exit` and `read` / `unreadable` is in
    `fixture_brightness`."""
    from spectra.services import witness as witness_mod

    if deps.witness is None:
        return

    if deps.witness_sweep is not None:
        windows = [r for r in result.emitters if r.ended_at > 0.0]
        if windows:
            span = (min(r.started_at for r in windows),
                    max(r.ended_at for r in windows))
            try:
                rows, tokens = await deps.witness_sweep(*span)
            except Exception:                          # noqa: BLE001
                logger.exception("room mapping: the settled witness sweep "
                                 "failed — per-capture verdicts stand")
                rows, tokens = [], set()
            for row in windows:
                # A LATE ROW ONLY EVER ADDS. The immediate verdict already
                # stands; this can turn a clean window contaminated, never
                # the other way round — the sweep sees strictly more rows,
                # so a window it calls clean is one it simply has no new
                # evidence about.
                verdict = witness_mod.judge(rows, tokens, row.started_at,
                                            row.ended_at)
                if verdict.contaminated:
                    row.witness = verdict.as_dict()

    dirty = {r.emitter_id for r in result.emitters
             if (r.witness or {}).get("status")
             == witness_mod.VERDICT_CONTAMINATED}
    if not dirty:
        return
    retake = [e for e in plan.emitters if e.emitter_id in dirty]
    logger.warning("room mapping: %d capture(s) were contaminated by the "
                   "house; taking them again", len(retake))
    result.notes.append(
        f"{len(retake)} capture{'' if len(retake) == 1 else 's'} happened "
        f"while something else in the house changed light, so "
        f"{'it was' if len(retake) == 1 else 'they were'} discarded and "
        f"taken again — a light coming on mid-capture is measured as the "
        f"fixture's own.")
    await _capture_pass(room, program, retake, scope, deps, result,
                        dark_settle, lit_settle, dark_capture, lit_capture,
                        retry_pass=True)


async def _capture_pass(room: RoomMap, program: "MappingProgram", emitters,
                        scope: list[str], deps: RunDeps,
                        result: "MappingResult",
                        dark_settle: float, lit_settle: float,
                        dark_capture: float, lit_capture: float, *,
                        retry_pass: bool = False) -> bool:
    """One sweep over `emitters`, inside the run's ONE hold. Returns True
    when the run STOPPED (abort, ownership loss, hold ceiling) — a stopped
    run never goes on to a retry pass, since every retry would be refused
    identically.

    On the retry pass an emitter's result REPLACES its first one rather than
    being appended: an emitter measured twice is still one emitter, and a
    duplicate row would double it in every count."""
    sess = deps.session
    for emitter in emitters:
        if sess.run_abort:
            result.reason = sess.run_abort
            return True
        t0 = deps.clock()
        w0 = deps.wall()
        in_scope = [v for v in emitter.virtual_ids if v in set(scope)]
        if not in_scope:
            from spectra.services import witness
            _record(result, EmitterResult(
                emitter.emitter_id, False,
                witness.sconce_diagnostic(
                    "no virtual of this emitter is rendering right now — "
                    "nothing to light, so nothing to photograph",
                    sconce_involved=witness.mentions_sconce(
                        emitter.emitter_id, emitter.label,
                        emitter.carrier_id)),
                retried=retry_pass,
                carrier_id=emitter.carrier_id, label=emitter.label))
            continue
        lost = ""
        try:
            outcome = await _map_one(room, program, emitter, in_scope, deps,
                                     dark_settle, lit_settle, dark_capture,
                                     lit_capture, result.hold_ceiling_s,
                                     retry_pass=retry_pass)
        except Exception as exc:                       # noqa: BLE001
            if mapping_refusals.ownership_refusal(exc) is not None:
                # He released the room (or a handover started) mid-run. That
                # ends the run with a STATED partial — every later emitter
                # would fail identically, and a stack of identical failures
                # reads as a broken instrument rather than a room that
                # changed hands.
                logger.info("room mapping: ownership lost mid-run at %s",
                            emitter.emitter_id)
                lost = mapping_refusals.MID_RUN_LOSS
                outcome = EmitterResult(emitter.emitter_id, False, lost,
                                        retried=retry_pass,
                                        carrier_id=emitter.carrier_id,
                                        label=emitter.label)
            else:
                logger.exception("room mapping: emitter %s failed",
                                 emitter.emitter_id)
                outcome = EmitterResult(
                    emitter.emitter_id, False,
                    mapping_refusals.capture_refusal(
                        emitter.label or emitter.emitter_id, exc),
                    retried=retry_pass,
                    carrier_id=emitter.carrier_id, label=emitter.label)
        # NOTHING IS RELEASED HERE. The room stays dark between two captures
        # — that is the whole point of this rework — and `run_mapping`'s own
        # finally is the ONE place the hold is closed, on every path out of
        # the run. See the module docstring for what the old per-emitter
        # release was doing to the dark references.
        outcome.seconds = round(deps.clock() - t0, 2)
        outcome.started_at, outcome.ended_at = w0, deps.wall()
        if deps.witness is not None:
            # IMMEDIATELY, and with NO ADDED SETTLE — River's binding
            # instruction: the dark time stays flat. This round trip
            # overlaps the next emitter's own dark settle rather than
            # extending anything, and it can never fail the run: an
            # unreachable witness comes back as a MARKED verdict.
            try:
                outcome.witness = await deps.witness(outcome.started_at,
                                                     outcome.ended_at)
            except Exception:                          # noqa: BLE001
                logger.exception("room mapping: the witness query failed for "
                                 "%s — the capture is kept and unclaimed",
                                 emitter.emitter_id)
                outcome.witness = {}
        _record(result, outcome)
        if lost:
            result.reason = lost
            result.refusal = "ownership"
            return True
        if outcome.reason == mapping_refusals.HOLD_CEILING:
            # The ceiling is not this emitter's problem, it is the run's:
            # every remaining emitter would be refused identically, and a
            # column of the same sentence reads as a broken instrument.
            result.reason = outcome.reason
            result.refusal = "hold_ceiling"
            return True
    return False


def _record(result: "MappingResult", outcome: EmitterResult) -> None:
    """One row per emitter, however many times it was measured. The retry
    pass overwrites IN PLACE (keeping plan order), so every count on the
    result reads emitters, not attempts."""
    for i, existing in enumerate(result.emitters):
        if existing.emitter_id == outcome.emitter_id:
            result.emitters[i] = outcome
            return
    result.emitters.append(outcome)


async def _persist(room: RoomMap, deps: RunDeps) -> None:
    """Land the room after an emitter — a MAPPED one or an UNSEEN one. Both
    are results worth surviving a run that stops half-way."""
    if deps.save_room is None:
        return
    maybe = deps.save_room(room)
    if asyncio.iscoroutine(maybe):
        await maybe


async def _map_one(room: RoomMap, program: "MappingProgram",
                   emitter: Emitter, lit_vids: list[str], deps: RunDeps,
                   dark_settle: float, lit_settle: float,
                   dark_capture: float, lit_capture: float,
                   hold_ceiling_s: float, *,
                   retry_pass: bool = False) -> EmitterResult:
    """One emitter, inside the run's ONE hold.

    The FIRST call of a run is what opens that hold (and takes its single
    snapshot of the show); every call after it re-arms the same hold's
    deadline and re-asserts the same dark room. `hold_ceiling_s` is read
    only on that first open — it is the run-scoped ceiling the plan already
    showed him — and is ignored, by the hold, on every call after it.

    The DARK step still runs per emitter even though the room is already
    dark: it costs one write, and it is what guarantees the previous
    emitter's white is off before this one's reference is taken, rather
    than trusting an ordering."""
    sess = deps.session
    ranges = [r for r in emitter.ranges if r.virtual_id in set(lit_vids)]
    program.select(lit_vids, ranges)

    held = await deps.open_hold(program, 1.0, step="dark",
                                heartbeat_timeout_s=HOLD_HEARTBEAT_S,
                                max_duration_s=hold_ceiling_s)
    if not (held or {}).get("held"):
        return EmitterResult(
            emitter.emitter_id, False,
            mapping_refusals.hold_refusal(
                str((held or {}).get("reason") or "no writes")),
            retried=retry_pass,
            carrier_id=emitter.carrier_id, label=emitter.label)
    await deps.sleep(dark_settle)
    dark_grids, _dark_max = await sess.gather(dark_capture, min_frames=MIN_FRAMES)

    # STOPPED BETWEEN THE DARK REFERENCE AND THE LIGHT (HOUS-372-12). The
    # dark capture is the longest wait in an emitter's measurement, so it is
    # where a stop most often lands — and until this check the next thing
    # that happened was A WRITE THAT LIT HIS ROOM, after `abort()` had
    # already closed the hold and given the room back. The check below, at
    # the end, has always caught this and reported it honestly; it just
    # caught it one light too late.
    #
    # THE MEASUREMENT IS LOST EITHER WAY — a lit reading with no light in
    # it is not a footprint — so nothing is given up by stopping here, and
    # the result carries the same sentence it would have carried below.
    if sess.run_abort:
        return EmitterResult(emitter.emitter_id, False, sess.run_abort,
                             retried=retry_pass,
                             dark_frames=len(dark_grids), lit_frames=0,
                             carrier_id=emitter.carrier_id,
                             label=emitter.label)

    await deps.open_hold(program, 1.0, step="lit",
                         heartbeat_timeout_s=HOLD_HEARTBEAT_S,
                         max_duration_s=hold_ceiling_s)
    await deps.sleep(lit_settle)
    lit_grids, lit_max = await sess.gather(lit_capture, min_frames=MIN_FRAMES)

    if sess.run_abort:
        return EmitterResult(emitter.emitter_id, False, sess.run_abort,
                             retried=retry_pass,
                             dark_frames=len(dark_grids), lit_frames=len(lit_grids),
                             carrier_id=emitter.carrier_id, label=emitter.label)
    if len(dark_grids) < MIN_FRAMES or len(lit_grids) < MIN_FRAMES:
        return EmitterResult(
            emitter.emitter_id, False,
            f"not enough frames arrived ({len(dark_grids)} dark, "
            f"{len(lit_grids)} lit; each needs {MIN_FRAMES}) — is the camera "
            f"running and the phone still connected?",
            retried=retry_pass,
            dark_frames=len(dark_grids), lit_frames=len(lit_grids),
            carrier_id=emitter.carrier_id, label=emitter.label)

    capture = CaptureContext(
        pose_id=getattr(sess, "pose_id", ""),
        exposure_locked=sess.lock.exposure_locked,
        white_balance_locked=sess.lock.white_balance_locked,
        exposure_mode=sess.lock.exposure_mode,
        white_balance_mode=sess.lock.white_balance_mode,
        level_sent=program.lit_level(),
        firmware_brightness=emitter.firmware_brightness,
        exposure_time=getattr(sess.lock, "exposure_time", None),
        white_balance=getattr(sess.lock, "white_balance", None))
    footprint = light_field.footprint_from_frames(
        emitter_id=emitter.emitter_id, virtual_ids=lit_vids,
        dark_frames=dark_grids, lit_frames=lit_grids,
        axis=room.axis, capture=capture, label=emitter.label or emitter.emitter_id)
    footprint.carrier_id = emitter.carrier_id
    footprint.ranges = ranges
    # The saturation figure belongs to the RAW frames, which the session
    # already reduced — recompute it from the maxima it handed back rather
    # than keeping frames alive just to measure clipping.
    hot = sum(1 for m in lit_max if m >= light_field.SATURATION_LEVEL)
    footprint.capture.saturated_fraction = round(
        hot / len(lit_max), 5) if lit_max else 0.0

    if footprint.weight < light_field.UNSEEN_WEIGHT:
        # RAN, AND THE CAMERA SAW NOTHING. Keep the record: a footprint-less
        # entry with the reason on it, so this emitter is visibly "unseen
        # from this pose" instead of silently absent from the store (his
        # first real map: 22 ran, 14 stored, 8 vanished). Not an error — a
        # second pose can see it — so nothing here is worded as one.
        note = mapping_refusals.unseen_note(
            emitter.label or emitter.emitter_id, getattr(sess, "pose_id", ""),
            retried=retry_pass)
        footprint.grid = []
        footprint.axis_profile = []
        footprint.unseen = True
        footprint.retried = retry_pass
        footprint.note = note
        room.put_footprint(footprint)
        await _persist(room, deps)
        return EmitterResult(
            emitter.emitter_id, False, note, unseen=True, retried=retry_pass,
            weight=round(footprint.weight, 4),
            dark_frames=len(dark_grids), lit_frames=len(lit_grids),
            saturated_fraction=footprint.capture.saturated_fraction,
            carrier_id=emitter.carrier_id, label=emitter.label,
            ranges=[r.model_dump() for r in ranges])

    footprint.retried = retry_pass
    # A retry that FOUND light replaces this emitter's unseen record — the
    # store never keeps both readings of one emitter.
    room.put_footprint(footprint)
    await _persist(room, deps)
    return EmitterResult(emitter.emitter_id, True, "", retried=retry_pass,
                         weight=round(footprint.weight, 4),
                         dark_frames=len(dark_grids), lit_frames=len(lit_grids),
                         saturated_fraction=footprint.capture.saturated_fraction,
                         carrier_id=emitter.carrier_id, label=emitter.label,
                         ranges=[r.model_dump() for r in ranges])
