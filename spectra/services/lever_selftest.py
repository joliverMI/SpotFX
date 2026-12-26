"""THE LEVER-IS-REAL SELF-TEST — "the setting is not the light", as a boot
check rather than a lesson somebody has to remember.

WHY IT EXISTS, and it is one evening's worth of evidence. On 2026-09-01 a
calibration session commanded three integration times through the browser
path — 10 ms, 60 ms and 200 ms, a factor of twenty end to end. Every one of
them was accepted. Every read-back agreed. And the measured light did not
move: footprint weights of 0.0, 0.0014 and 0.0051 against the
`light_field.UNSEEN_WEIGHT` of 1.0 an emitter must clear to count as seen
at all, while the camera's own converged regime wandered from 0.23 to 0.01
between two runs of the same thing. Nothing in the instrument could tell
the difference between that and a dark room, because everything in the
instrument was asking the DRIVER.

THE TWO CLAIMS, and why one cannot stand in for the other:

  * THE READ-BACK (`spectra/capture_client/camera.py`) proves the driver
    HOLDS the value. It is instant, it costs nothing, and it catches a
    control the camera never took. It cannot catch a control the camera
    took and ignored.
  * THIS (`run_selftest`) proves the SENSOR OBEYS it. It drives a known
    emitter — the run's own target machinery, nothing new acquired —
    commands two integration times a known factor apart, and watches the
    measured light. It costs about fifteen seconds of an already-dark room
    and it is the only thing in this codebase that can make the second
    claim.

Both run. Neither is a substitute for the other, and a run refused by
either says which.

THE MEASUREMENT IS THE MAP'S OWN, deliberately and completely:
`room_mapping._map_one` against a THROWAWAY room with no `save_room`, so
the number this judges is the same `lit - dark` footprint weight a real
capture produces and not a second idea of "how much light". That is
`exposure_test.py`'s own precedent, for the same reason: a second
implementation of "measure one emitter" would be a second thing to keep
true.

THREE CAPTURES, in this order, and the order is the design:

    A   the DIM regime   (commanded integration time E)
    B   the BRIGHT one   (commanded E x COMMANDED_FACTOR)
    B'  B again          (the SAME command, a second time)

A -> B answers "does more commanded time put more light in the frame".
B -> B' answers "does this camera hold still when nothing was asked to
change" — the invisible re-clamping his own eyes reported as "I can see
well, then it gets really dark". The repeat is taken at the BRIGHT regime
on purpose: a ratio between two near-noise readings is not a measurement of
anything.

THE TOLERANCES, and why each is where it is rather than tuned to pass:

  * SIGNAL: the bright regime must clear `light_field.UNSEEN_WEIGHT`, the
    same floor a real emitter must clear to be recorded as seen at all.
    Below it the readings are noise and no ratio between them means
    anything — which is precisely tonight's shape, and precisely why it is
    checked FIRST.
  * RESPONSE: the measured ratio must reach 1 + (F-1) x
    MIN_RESPONSE_FRACTION — a QUARTER of the commanded change. A sensor in
    its linear regime returns about F; ambient pedestal, black level and the
    lamp's own variation all pull that down, and clipping pulls it down
    hard. A quarter is loose enough that none of those can fail an honest
    camera and far tighter than the ~1.0 a disconnected lever produces.
  * REPEAT: within REPEAT_BAND either way. The map's own tie band for two
    readings of one regime is 10% (`exposure_test.TIE_FRACTION`), so 50% is
    five times looser than the instrument's known wobble — it cannot fire on
    ordinary noise, and the 23x wander that prompted this could not hide
    under it.
  * SATURATION IS EVIDENCE, NOT A FAILURE. A bright regime that CLIPS has
    demonstrated the lever works — you cannot clip a sensor by leaving its
    exposure alone — so a saturated B that measured more than A passes with
    a note rather than failing the ratio bar it can no longer meet.

WHERE IT MEASURES, SINCE 2026-09-09, AND WHY THAT IS NOT A RELAXATION.
Both commands are bounded by `short_exposure.ceiling_for` — the longest
integration time this camera can hold without dropping its own frame rate —
and `exposure_dynamic_framerate` is PINNED OFF for the three captures and
handed back afterwards. His kiosk Brio refused every commissioning run in
two different shapes depending on that one control (DRIFT with it on,
NO_RESPONSE with it off), and both refusals were correct: the camera is
honest in the short part of its range and is not honest above it.
`short_exposure.py`'s module docstring carries the evidence and the
derivation.

NOTHING IN THE JUDGEMENT MOVED. Two DIFFERENT commands, one of them
REPEATED, `COMMANDED_FACTOR`, `MIN_PROVABLE_FACTOR`, `MIN_RESPONSE_FRACTION`
and `REPEAT_BAND` are all exactly as they were, and `judge` is byte for byte
the function it was. A camera that drifts inside the short regime still
refuses; one that does not respond inside it still refuses. The test is if
anything HARDER to pass there — every reading has less light in it — which
is why the driven fixture's firmware brightness is read and, when it is
below full, NAMED in the notes (`fixture_brightness.measured_as_is`; Home
Assistant's, never written since 2026-10-12), and why a bright regime that
still cannot clear the floor is reported as what it is rather than passed.

WHAT IT NEVER DOES. It never writes a footprint (throwaway room, no
`save_room`). It never leaves the camera where it put it (the previous
request is restored in a `finally`, and that restore is also what un-pins
the frame-rate control and gives his own value back). It never acquires
anything: it drives the emitter inside the SAME held room every capture
uses, through the same program, and if the room is not ours it refuses on
the same ownership sentence every other run does.

AND IT IS NOT A WALL. A verdict of `unprovable` or `unproven` — a camera
whose range cannot span the factor, frames that never arrived, an
ownership state — is CARRIED and never refuses: "we could not check" is not
"we checked and it is broken", the same distinction `night_exit` draws
between DARK and UNKNOWN and `witness` between contaminated and
witness_unavailable. Refusing on a check that could not be made would
invent a fault. The verdicts in `mapping_refusals.LEVER_REFUSING` are
the ones that stop a run, and each of them is a MEASUREMENT.

WHERE IT RUNS. `spectra/services/capture_runs.py` — the one seam every
capture run passes through — calls `ensure()` before a map, a commissioning
pass or an exposure comparison whose session is the NATIVE client. The
verdict is cached ON THE SESSION OBJECT, which is what makes "at session
establishment, and after any reconnect" structural rather than remembered:
`mapping_session.open_session` builds a NEW session per WebSocket, so a
reconnect cannot inherit a verdict, and the cache key carries the pose id
as well, so a camera reopen inside one connection cannot either. A capture
client's `hello` on a session with no verdict sets an explicit `unproven`
(`untested`), so no surface fills the gap with the machine's older measurement
and refuses on it.

WHICH EMITTER IT DRIVES: one inside the run's own scope — the whole room
when the run names none. `Scope`, below, is that scope, handed down by
`capture_runs.run_map` (every other run kind passes none); it
decides which of the plan's emitters this test may light, the shape the
plan is enumerated at, and the fail-closed rule — a scoped run whose scope
resolves to nothing reports `unproven` and drives no light at all, never
some other fixture. Its docstring is the binding statement for that rule.
The scope is not part of the cache key above: the verdict is a fact about
the CAMERA, so a queue of differently-scoped items pays for it once.

BROWSER SESSIONS ARE UNTOUCHED by all of this — no demotion, no new
refusal, nothing asked of a page that has no way to answer it. That
boundary is a later, separate build and he is owed the sentence when it
comes.

ONE UNPRICED COST, STATED RATHER THAN HIDDEN: a night run pays for this
ONCE per session (the cache above), about fifteen seconds of dark room
before its first item, and `night_run.price_items` does not include it in
the estimate it checks against the 05:30 planned end. Fifteen seconds
against a multi-hour window is not worth a second pricing path today; if a
night ever runs right up to that bound, this is the fifteen seconds nobody
counted.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from spectra.models.room_map import RoomMap
from spectra.services import (capture_settings, capture_source,
                              fixture_brightness, light_field,
                              mapping_refusals, run_stop, short_exposure,
                              stream_lag)
from spectra.services import emitters as emitters_mod
from spectra.services import room_mapping

logger = logging.getLogger(__name__)

#: What the native capture client calls itself in `hello`. Re-exported from
#: `capture_source`, which owns the client-kind question outright since the
#: browser's demotion — this name stays because the callers and the proofs
#: that read it here read it here, not because there are two of them.
NATIVE_CLIENT = capture_source.NATIVE_CLIENT

#: HOW MUCH MORE TIME THE SECOND REGIME IS COMMANDED. Four is comfortably
#: past anything noise can fake and comfortably short of driving an
#: ordinary indoor exposure into the clip.
COMMANDED_FACTOR = 4.0
#: THE SMALLEST FACTOR THIS TEST CAN MAKE A CLAIM ON. A camera whose
#: declared exposure range cannot span this reports `unprovable` — see the
#: docstring on why that is carried and never refused.
MIN_PROVABLE_FACTOR = 2.0
#: The fraction of the commanded change the measured light must actually
#: show. See the docstring: a quarter.
MIN_RESPONSE_FRACTION = 0.25
#: The repeat band, either way, for two captures of the SAME command.
REPEAT_BAND = 1.5
#: A bright regime clipping this fraction of its frames has PROVED the
#: lever by itself. Two frames of a handful is enough to say so.
SATURATION_EVIDENCE = 0.02
#: The bright regime's commanded integration time when nothing else says
#: what to use: 1/50 s, a plainly ordinary indoor exposure.
DEFAULT_BRIGHT_EXPOSURE = 200


#: Is this the unattended capture client rather than a browser page? THE
#: ONE IMPLEMENTATION IS `capture_source.is_native` and this is that
#: function, not a copy of it: since the browser's demotion the same answer
#: decides whether this self-test is asked for at all AND whether a
#: calibration-grade run may go, and two functions agreeing today is not the
#: same as one function.
is_native = capture_source.is_native


def choose_regimes(lock: dict, requested: Optional[int] = None,
                   ceiling: "Optional[short_exposure.Ceiling]" = None
                   ) -> tuple[Optional[int], Optional[int], str]:
    """(dim, bright, why-not) — two commanded integration times a known
    factor apart, inside the range this camera can actually be trusted in.

    THE BRIGHT ONE IS THE RUN'S OWN, when the run named one: proving the
    lever at the regime the run is about to use is a stronger statement
    than proving it somewhere else and assuming. Failing that it is the
    camera's currently read-back exposure, and failing that a plainly
    ordinary indoor one.

    SINCE 2026-09-09 THE UPPER BOUND IS THE SHORT REGIME'S, not the
    camera's declared maximum: `short_exposure.ceiling_for` (its module
    docstring is the binding statement) is the longest integration a
    commissioning-grade run may command, because above it a UVC camera has
    to drop its own frame rate to deliver — and his kiosk Brio's readings
    above that line were measured, twice, in two different failure shapes.

    THIS MOVES WHERE THE TEST MEASURES AND NOTHING ELSE. `COMMANDED_FACTOR`,
    `MIN_PROVABLE_FACTOR`, `MIN_RESPONSE_FRACTION` and `REPEAT_BAND` are
    untouched: the two regimes are still a real factor apart, one is still
    repeated, and `judge` still refuses on drift and on no-response exactly
    as hard. A shorter pair of commands is a harder test to pass, not an
    easier one — there is less light in every reading.

    A camera whose usable range cannot span `MIN_PROVABLE_FACTOR` gets
    (None, None, reason) and the caller reports `unprovable` — this
    function never invents a factor it cannot ask for, and the reason names
    WHICH bound closed the range so a reader is not sent to the camera for
    a limit that is ours."""
    rng = lock.get("exposure_time_range") or []
    lo = float(rng[0]) if len(rng) == 2 else float(capture_settings.MIN_EXPOSURE_TIME)
    hi = float(rng[1]) if len(rng) == 2 else float(capture_settings.MAX_EXPOSURE_TIME)
    where = f"this camera's declared exposure range ({lo:g}..{hi:g})"
    why = ""
    if ceiling is not None and float(ceiling.units) < hi:
        hi = float(ceiling.units)
        where = f"the range this camera can hold steady ({lo:g}..{hi:g})"
        why = " " + ceiling.sentence()
    if hi <= lo:
        return None, None, (f"this camera can be commanded only "
                            f"{lo:g}..{hi:g}, which spans nothing.{why}")
    if hi / max(lo, 1.0) < MIN_PROVABLE_FACTOR:
        return None, None, (
            f"{where} spans less than the {MIN_PROVABLE_FACTOR:g}x this "
            f"test needs to make a claim, so the lever cannot be proven "
            f"either way here.{why}")
    want = requested
    if want is None:
        want = lock.get("exposure_time")
    try:
        bright = float(want) if want is not None else float(DEFAULT_BRIGHT_EXPOSURE)
    except (TypeError, ValueError):
        bright = float(DEFAULT_BRIGHT_EXPOSURE)
    bright = max(lo, min(hi, bright))
    dim = max(lo, bright / COMMANDED_FACTOR)
    if bright / max(dim, 1e-9) < MIN_PROVABLE_FACTOR:
        # The bright end sat on the floor. Push it up instead of giving up:
        # the range is wide enough (checked above), so a factor exists.
        bright = min(hi, dim * COMMANDED_FACTOR)
    if bright / max(dim, 1e-9) < MIN_PROVABLE_FACTOR:
        return None, None, (
            f"no two integration times {MIN_PROVABLE_FACTOR:g}x apart fit "
            f"inside {where}.{why}")
    return int(round(dim)), int(round(bright)), ""


@dataclass
class Reading:
    """ONE COMMANDED REGIME, and what the room actually measured in it."""
    label: str
    exposure_time: Optional[int] = None
    ok: bool = False
    reason: str = ""
    weight: float = 0.0
    saturated_fraction: float = 0.0
    dark_frames: int = 0
    lit_frames: int = 0
    #: How long this reading waited after commanding its integration time
    #: before it measured anything — `capture_settings.regime_settle_s`.
    #: Recorded because a reading taken too soon is indistinguishable from
    #: a broken lever, and the number is the difference.
    regime_settle_s: float = 0.0
    lock: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"label": self.label, "exposure_time": self.exposure_time,
                "ok": self.ok, "reason": self.reason,
                "weight": round(self.weight, 4),
                "saturated_fraction": self.saturated_fraction,
                "dark_frames": self.dark_frames, "lit_frames": self.lit_frames,
                "regime_settle_s": self.regime_settle_s,
                "lock": self.lock}


@dataclass
class Verdict:
    """WHAT THE SELF-TEST FOUND, in both registers: a word a program
    branches on and a sentence a person reads."""
    verdict: str = mapping_refusals.LEVER_UNPROVEN
    reason: str = ""
    #: The fingerprint this verdict was earned under — session, pose, and
    #: what the run asked the camera for. A cached verdict is only ever
    #: reused for the identical fingerprint, so a reconnect, a camera reopen
    #: or a different ask re-earns it rather than inheriting it. See
    #: `fingerprint` for why it is NOT derived from the read-back.
    fingerprint: str = ""
    session_id: str = ""
    pose_id: str = ""
    emitter_id: str = ""
    emitter_label: str = ""
    commanded_factor: float = 0.0
    response_ratio: Optional[float] = None
    repeat_ratio: Optional[float] = None
    signal_floor: float = light_field.UNSEEN_WEIGHT
    #: THE SHORT REGIME this verdict was earned inside
    #: (`short_exposure.Ceiling.as_dict`), or {} when none applied. It is on
    #: the verdict because a NO_SIGNAL refusal reads completely differently
    #: depending on it: at a capped exposure "the camera measured nothing"
    #: has a third explanation — not enough light for the time this camera
    #: can hold — and `mapping_refusals.lever_not_connected` names it from
    #: here rather than sending a reader to check the aim first.
    ceiling: dict = field(default_factory=dict)
    #: Did the client holding this camera promise that a frame it sent is
    #: the newest one it had? True / False / None — `capture_source.
    #: serves_fresh_frames` owns the three answers. Carried onto the
    #: refusal sentence, which names a stale transport as the FIRST thing
    #: to check when the readings disagree and this is False.
    fresh_frames: Optional[bool] = None
    #: THE DELIVERED STREAM'S OWN LAG, MEASURED — seconds from a black->lit
    #: lamp write to the delivered stream crossing halfway to its plateau
    #: (`capture_settings.stream_lag_crossing`; the live half is
    #: `_measure_stream_lag`, below). `None` means it could not be measured
    #: at all (no hold, or the camera never delivered a usable baseline).
    #: PERSISTED: `as_dict()` carries it onto the CalibrationRun record that
    #: quotes this verdict, so "how slow was the stream this camera was
    #: proven on" outlives the session.
    stream_lag_s: Optional[float] = None
    readings: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    seconds: float = 0.0
    at: float = field(default_factory=time.time)

    @property
    def proven(self) -> bool:
        """The levers were measured and they are real."""
        return self.verdict == mapping_refusals.LEVER_OK

    @property
    def refuses(self) -> bool:
        """Must a calibration-grade run stop on this? Only a MEASUREMENT
        says yes — see the module docstring on why `unprovable`/`unproven`
        never do."""
        return self.verdict in mapping_refusals.LEVER_REFUSING

    def as_dict(self) -> dict:
        return {"verdict": self.verdict, "reason": self.reason,
                "proven": self.proven, "refuses": self.refuses,
                "fingerprint": self.fingerprint,
                "session_id": self.session_id, "pose_id": self.pose_id,
                "emitter_id": self.emitter_id,
                "emitter_label": self.emitter_label,
                "commanded_factor": self.commanded_factor,
                "response_ratio": self.response_ratio,
                "repeat_ratio": self.repeat_ratio,
                "signal_floor": self.signal_floor,
                "ceiling": dict(self.ceiling),
                "fresh_frames": self.fresh_frames,
                "stream_lag_s": self.stream_lag_s,
                "min_response_ratio": min_response_ratio(),
                "repeat_band": REPEAT_BAND,
                "readings": [r.as_dict() for r in self.readings],
                "problems": list(self.problems), "notes": list(self.notes),
                "seconds": round(self.seconds, 2), "at": self.at}


def untested(session: Any) -> Verdict:
    """What a fresh connection holds. An explicit `unproven` rather than
    None, because `capture_health` reads None as "say what this machine last
    measured" and would refuse the new connection on an old refusal. Its
    empty fingerprint never matches `ensure`'s cache, so the test runs."""
    return Verdict(reason=mapping_refusals.lever_untested_on_connection(),
                   session_id=getattr(session, "id", ""),
                   pose_id=getattr(session, "pose_id", ""))


def min_response_ratio() -> float:
    """The measured ratio a connected lever must reach for a commanded
    factor of `COMMANDED_FACTOR` — a quarter of the commanded change."""
    return round(1.0 + (COMMANDED_FACTOR - 1.0) * MIN_RESPONSE_FRACTION, 4)


def fingerprint(session: Any, requested: Optional[int] = None) -> str:
    """WHAT A CACHED VERDICT IS ONLY EVER REUSED FOR: this session, this
    pose, and what the run asked the camera for.

    DELIBERATELY NOT THE RESOLVED REGIMES, and this is not a detail: the
    test COMMANDS an integration time, and a real V4L2 device keeps the last
    value it was given — so a fingerprint derived from the camera's current
    read-back would be different the moment the first self-test finished,
    and every later item in a queue would pay for another three captures of
    his dark room to re-learn the same fact. What identifies the context is
    the session, the pose and the ASK; the regimes are computed from it."""
    return (f"{getattr(session, 'id', '')}:{getattr(session, 'pose_id', '')}"
            f":{requested}")


def judge(readings: list, floor: float = light_field.UNSEEN_WEIGHT
          ) -> tuple[str, Optional[float], Optional[float], list]:
    """THE WHOLE DECISION, as a pure function of three readings.

    Pure so the word and the numbers can never disagree, and so the red,
    green and drift cases can be proven without a room. Returns
    (verdict, response_ratio, repeat_ratio, notes).

    ORDER IS THE ARGUMENT. Signal is checked before response because a
    ratio between two noise readings is not evidence of anything — tonight's
    own numbers are proportional to two significant figures and mean
    nothing. Response is checked before repeat because a lever that never
    moved has nothing to hold still."""
    notes: list[str] = []
    if len(readings) < 2 or not all(r.ok for r in readings[:2]):
        return mapping_refusals.LEVER_UNPROVEN, None, None, notes
    dim, bright = readings[0], readings[1]
    if bright.weight < floor:
        return mapping_refusals.LEVER_NO_SIGNAL, None, None, notes

    saturated = bright.saturated_fraction >= SATURATION_EVIDENCE
    if dim.weight < floor:
        # Nothing to something. That IS a response, and there is no honest
        # ratio to quote for it: a denominator under the floor is noise.
        notes.append(
            f"the dim regime measured {dim.weight:.3f}, under the {floor:g} "
            f"floor, and the bright one measured {bright.weight:.3f} — light "
            f"appeared where there was none, which is a response whatever "
            f"the ratio between them would have said")
        response = None
    else:
        response = round(bright.weight / dim.weight, 4)
        if response < min_response_ratio():
            if saturated and bright.weight > dim.weight:
                # A clipped bright regime cannot reach the ratio bar and has
                # already proved the point: you cannot clip a sensor by
                # leaving its exposure alone.
                notes.append(
                    f"the bright regime clipped "
                    f"{bright.saturated_fraction * 100:.1f}% of its frames, so "
                    f"its ratio ({response:g}x) is bounded by the sensor's "
                    f"own ceiling rather than by the lever — it measured "
                    f"more than the dim regime, which is the response this "
                    f"test is looking for")
            else:
                return (mapping_refusals.LEVER_NO_RESPONSE, response, None,
                        notes)

    if len(readings) < 3 or not readings[2].ok:
        notes.append("the repeat capture produced no reading, so this camera "
                     "was proven to respond but not to hold still")
        return mapping_refusals.LEVER_OK, response, None, notes
    repeat = readings[2]
    if repeat.weight < floor:
        return mapping_refusals.LEVER_DRIFT, response, 0.0, notes
    ratio = round(repeat.weight / bright.weight, 4)
    if ratio > REPEAT_BAND or ratio < 1.0 / REPEAT_BAND:
        return mapping_refusals.LEVER_DRIFT, response, ratio, notes
    return mapping_refusals.LEVER_OK, response, ratio, notes


# ── the run's scope ────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Scope:
    """WHAT THE RUN IS ABOUT TO MEASURE, handed to the self-test so the
    self-test measures the same thing.

    THE DEFECT THIS EXISTS TO CLOSE: the self-test used to resolve its own
    plan over the WHOLE room at whole granularity and drive `plan.emitters[0]`
    — the first carrier's whole emitter — however narrowly the run itself was
    scoped. On his Living Room that is one carrier, `tv-mapper`, whose 560-px
    strip spans the TV backlight AND both kitchen sconces as pixel ranges of
    one run: a run scoped to the TV backlight's blocks had its verdict earned
    by lighting the kitchen. The verdict is a claim about the CAMERA, but the
    LIGHT it drives is his room, and a run must not drive fixtures it was not
    asked to touch.

    TWO KINDS OF FIELD. `emitter_ids`/`carrier_ids` are WHAT is in scope;
    `granularity`/`block_pixels` are the SHAPE the run will enumerate at,
    carried verbatim from the run so this record says what the run chose.

    THE SHAPE FOLLOWS THE RUN ONLY WHEN THE SCOPE NAMES EMITTER IDS
    (`plan_granularity`/`plan_block_pixels`, the ONE place that decides).
    An emitter's id comes from the granularity that produced it
    (`emitters.py`), so a block-scoped id simply does not exist in a
    whole-granularity plan, and an emitter-scoped self-test has to enumerate
    at the run's own shape or it could never resolve. Nothing else needs the
    shape, and following it anywhere else is a defect: a CARRIER-ONLY scope
    at whole granularity is exactly one emitter per carrier — that emitter IS
    in scope, `within` still narrows to it, and it puts strictly MORE light in
    frame than any one of its blocks; an UNSCOPED run at whole granularity
    takes `plan.emitters[0]`, byte-identical to before this class existed.
    The alternative, found on his own Living Room, is an ordinary map at the
    room's default granularity ("auto", which is BLOCK on a single-segment
    strip such as his TV wrap) earning its verdict on one 30-px block at the
    far end of the wrap: out of shot while the strip as a whole is not, a
    NO-SIGNAL verdict that is then cached and refuses every later item.

    `within` IS THE WHOLE FAIL-CLOSED GUARANTEE, and it is structural rather
    than a check somebody remembered to write: it returns the plan's own list
    verbatim when nothing is scoped, and a subset of it otherwise. There is
    no third answer, so there is nothing for a scoped run to widen to."""

    #: Emitter ids this run will map. Empty is "not scoped by emitter".
    emitter_ids: tuple = ()
    #: Carrier ids this run will map. Empty is "not scoped by carrier".
    carrier_ids: tuple = ()
    granularity: str = "whole"
    block_pixels: int = emitters_mod.DEFAULT_BLOCK_PIXELS

    @classmethod
    def of(cls, *, emitter_ids=None, carrier_ids=None,
           granularity: Optional[str] = None,
           block_pixels: Optional[int] = None) -> "Scope":
        """Build one from a run's own arguments, which are `None`-or-list
        where this is a tuple. An UNSCOPED run building this lands on exactly
        the default, so it costs nothing and changes nothing."""
        return cls(
            emitter_ids=tuple(e for e in (emitter_ids or []) if e),
            carrier_ids=tuple(c for c in (carrier_ids or []) if c),
            granularity=granularity or "whole",
            block_pixels=(block_pixels if block_pixels
                          else emitters_mod.DEFAULT_BLOCK_PIXELS))

    @property
    def scoped(self) -> bool:
        return bool(self.emitter_ids or self.carrier_ids)

    @property
    def plan_granularity(self) -> str:
        """The granularity the self-test enumerates its plan at: the run's
        own when the scope names emitter ids (the only case an id's shape is
        load-bearing), whole otherwise."""
        return self.granularity if self.emitter_ids else "whole"

    @property
    def plan_block_pixels(self) -> int:
        return (self.block_pixels if self.emitter_ids
                else emitters_mod.DEFAULT_BLOCK_PIXELS)

    def within(self, plan_emitters: list) -> list:
        """The emitters of `plan_emitters` this self-test may drive, in the
        PLAN'S OWN ORDER — so "the first one" is deterministic and is always
        one the run itself is about to map."""
        if not self.scoped:
            return plan_emitters
        chosen = plan_emitters
        if self.carrier_ids:
            want = set(self.carrier_ids)
            chosen = [e for e in chosen if e.carrier_id in want]
        if self.emitter_ids:
            want = set(self.emitter_ids)
            chosen = [e for e in chosen if e.emitter_id in want]
        return chosen


# ── the run ────────────────────────────────────────────────────────────────

async def run_selftest(room: RoomMap, deps: "room_mapping.RunDeps", *,
                       scope: Optional[Scope] = None,
                       requested_exposure: Optional[int] = None,
                       ) -> Verdict:
    """Drive one emitter three times and say whether this camera's exposure
    lever reaches its sensor.

    `scope` is the RUN'S OWN SCOPE (`Scope`), and it decides which of the
    plan's emitters this test may drive — and, ONLY when it names emitter
    ids, the shape the plan is enumerated at (`Scope.plan_granularity`, the
    one definition). A carrier-only scope and an unscoped run both enumerate
    at whole granularity, whatever shape the run itself maps at: the whole
    room at whole granularity is what every run that scopes nothing has
    always got, and a carrier-only scope drives the whole carrier.

    Everything it touches, it puts back: a throwaway room (nothing stored),
    the previous camera request (restored in a `finally`), the hold (closed
    in the same `finally`), and any virtual it had to bring up — and it
    brings up only the substitute the ONE driven emitter needs, never every
    carrier's, so a scoped run touches no fixture it was not scoped to."""
    scope = scope or Scope()
    started = deps.clock()
    sess = deps.session
    out = Verdict(session_id=getattr(sess, "id", ""),
                  pose_id=getattr(sess, "pose_id", ""),
                  fresh_frames=capture_source.serves_fresh_frames(sess),
                  commanded_factor=COMMANDED_FACTOR)
    if out.fresh_frames is False:
        # A FACT, carried, never a refusal — see `stale_frame_pipeline`.
        # It is on the verdict BEFORE any capture so it is recorded even
        # when the run refuses on ownership two lines below.
        out.problems.append(mapping_refusals.stale_frame_pipeline(
            str((getattr(sess, "hello", None) or {}).get("host") or "")))

    refusal = sess.refusal()
    if refusal:
        out.verdict, out.reason = mapping_refusals.LEVER_UNPROVEN, refusal
        return out
    # THE RUN WAS ALREADY STOPPED (HOUS-372-12). This test is the FIRST
    # thing a calibration-grade item drives and the first thing a night's
    # pose check drives, and before this it never read a stop at all — so a
    # stop that arrived while the queue was waiting for its session went on
    # to light his room three more times. Checked here, before the plan is
    # resolved and before anything is activated, so nothing comes up.
    #
    # UNPROVEN, and that is deliberate (House's watch-item 2): a stopped
    # self-test is a test THAT DID NOT HAPPEN, not a finding about the
    # camera — and `ensure` caches every verdict but this one, so a night
    # stopped mid-test can never leave a false verdict behind for the rest
    # of the session.
    stopped = run_stop.stopped()
    if stopped:
        out.verdict, out.reason = mapping_refusals.LEVER_UNPROVEN, stopped
        return out
    if not room.carrier_ids:
        out.verdict = mapping_refusals.LEVER_UNPROVEN
        out.reason = "this room has no carriers assigned yet"
        return out

    lock_now = sess.camera_lock_view()
    # THE SHORT REGIME. Derived from what this camera reports about itself
    # — see `short_exposure.ceiling_for` — and applied as the UPPER BOUND on
    # both commands below. It never touches the bars `judge` applies.
    ceiling = short_exposure.ceiling_for(lock_now)
    out.ceiling = ceiling.as_dict()
    if ceiling.caps(requested_exposure):
        # THE RUN'S OWN REGIME IS OUTSIDE THE TRUSTED RANGE, and this test
        # no longer proves the lever AT it. Said, because the alternative is
        # a verdict quietly making a narrower claim than its own docstring
        # promises.
        out.notes.append(
            f"This run asked for an integration time of "
            f"{requested_exposure} x100 us, which is longer than this camera "
            f"can hold steady, so the lever was proven at {ceiling.units} "
            f"instead. {ceiling.sentence()}")
    dim, bright, why_not = choose_regimes(lock_now, requested_exposure,
                                          ceiling)
    out.fingerprint = fingerprint(sess, requested_exposure)
    if dim is None or bright is None:
        out.verdict, out.reason = mapping_refusals.LEVER_UNPROVABLE, why_not
        return out

    try:
        live = await room_mapping.live_virtual_ids(deps.get_virtuals)
        plan = await room_mapping.resolve_plan(room, deps, live,
                                               scope.plan_granularity,
                                               scope.plan_block_pixels)
    except Exception as exc:                           # noqa: BLE001
        named = mapping_refusals.ownership_refusal(exc)
        if named is None:
            raise
        out.verdict, out.reason = mapping_refusals.LEVER_UNPROVEN, named
        return out
    out.problems.extend(plan.problems)
    # THE ONE SELECTION, and there is deliberately no second one. `within`
    # hands back the plan's own list verbatim for an unscoped run and a
    # subset of it for a scoped one, so "drive something the run is about to
    # map" is a property of the LIST rather than a check somebody remembered
    # to write — and there is no `plan.emitters[0]` left for a scoped run
    # that resolves nothing to widen to.
    candidates = scope.within(plan.emitters)
    if not candidates:
        out.verdict = mapping_refusals.LEVER_UNPROVEN
        out.reason = (
            mapping_refusals.lever_scope_unresolved(
                list(scope.emitter_ids or scope.carrier_ids),
                [e.emitter_id for e in plan.emitters],
                scope.plan_granularity, scope.plan_block_pixels)
            if scope.scoped else
            "nothing to light for the self-test — no carrier of "
            "this room is rendering right now")
        return out
    emitter = candidates[0]
    out.emitter_id = emitter.emitter_id
    out.emitter_label = emitter.label or emitter.emitter_id

    # NOTHING IS STORED — `exposure_test.py`'s own shape, for its own
    # reason: two regimes in one store would be two incomparable
    # measurements wearing one pose id.
    scratch = RoomMap(name=room.name, carrier_ids=list(room.carrier_ids),
                      axis=room.axis)
    quiet = replace(deps, save_room=None)
    # BRING UP ONLY WHAT THE DRIVEN EMITTER NEEDS. Computed over the whole
    # plan this would activate — and persist a stored effect onto — the
    # substitute strip of every carrier in the room, fixtures the run never
    # asked for. Narrowing it cannot shrink the dark reference: the hold
    # below is built over all of `live`, so every virtual that can still
    # emit is darkened. `activate_for_capture` ADDS what it brought up and
    # REMOVES what bringing that up displaced — and a displaced virtual has
    # no render thread, so it emits nothing there is a reference to take.
    activation = await room_mapping.activate_for_capture(
        replace(plan, emitters=[emitter]), live, quiet)
    live = activation.scope
    out.problems.extend(activation.failed)
    program = room_mapping.MappingProgram(live)
    # NOT A BARE `= None` (HOUS-372-12): a stop belongs to the night, not
    # to the stage that happened to be in flight when it arrived.
    # `run_stop.seed` clears the previous stage's `run_abort` and re-seeds
    # a live stop, so the regimes below meet it at their own next capture
    # boundary.
    run_stop.seed(sess)
    before = sess.camera_request
    stream_lag_refused = False
    #: A stop reached this test. Its verdict is already UNPROVEN with the
    #: stop's own sentence, and `judge` must not be asked to read the
    #: readings it did or did not get — see the two branches below.
    stopped_mid_test = False
    try:
        # THE ONE DRIVEN FIXTURE'S OWN BRIGHTNESS, MEASURED AS IS — Home
        # Assistant's, never written (2026-10-12; until then this took it to
        # full and put his level back). A dim fixture collects less light in
        # the short regime and can turn a working camera into a NO_SIGNAL
        # refusal about nothing, so the notes name it: raise it in Home
        # Assistant and run again.
        #
        # SCOPED TO THE DRIVEN EMITTER'S OWN FIXTURES, never the room's: the
        # plan handed to `fixture_readings` is the same one-emitter plan the
        # activation above used, so this reads no fixture the self-test is
        # not lighting.
        one = replace(plan, emitters=[emitter])
        brightness_readings, fixtures = await room_mapping.fixture_readings(
            one, await room_mapping._chains(quiet), quiet)   # noqa: SLF001
        async with fixture_brightness.measured_as_is(
                fixtures, brightness_readings) as as_is:
            # THE STREAM'S OWN LAG, MEASURED, BEFORE ANY REGIME IS COMMANDED
            # — the 2026-09-23 kiosk fix
            # (`data/kiosk-exposure-lever-no-response/report.md`). This is
            # also what puts the room dark for the first time in this
            # run, on a session that supports it — its own "dark" step
            # opens the hold. See `_measure_stream_lag`.
            out.stream_lag_s, lag_supported, lag_had_signal = (
                await _measure_stream_lag(program, emitter, live, quiet))
            dark_settle, lit_settle = room_mapping.DARK_SETTLE_S, room_mapping.LIT_SETTLE_S
            if lag_supported and out.stream_lag_s is None and not lag_had_signal:
                # NO REAL SIGNAL AT ALL — not evidence the STREAM is slow,
                # only that this measurement cannot tell a slow stream from
                # a dead lever. Never refuse on a diagnosis this could not
                # support: proceed unwidened, exactly as before this
                # measurement existed, and let the ordinary three regimes
                # below judge it (most likely `no_signal`).
                out.stream_lag_s = None
            elif lag_supported and (
                    out.stream_lag_s is None
                    or out.stream_lag_s > capture_settings.STREAM_LAG_REFUSAL_S):
                out.verdict = mapping_refusals.LEVER_STREAM_LAG
                out.reason = mapping_refusals.stream_lag_too_high(
                    out.stream_lag_s)
                stream_lag_refused = True
            elif lag_supported:
                dark_settle = capture_settings.widen_settle(
                    room_mapping.DARK_SETTLE_S, out.stream_lag_s)
                lit_settle = capture_settings.widen_settle(
                    room_mapping.LIT_SETTLE_S, out.stream_lag_s)
                if (dark_settle, lit_settle) != (
                        room_mapping.DARK_SETTLE_S, room_mapping.LIT_SETTLE_S):
                    out.notes.append(
                        f"stream lag measured at {out.stream_lag_s:g}s "
                        f"— the dark/lit settles were widened to "
                        f"{dark_settle:g}s/{lit_settle:g}s to absorb it")
            # STOPPED WHILE THE LAG WAS BEING MEASURED (House's
            # watch-item 2). `stream_lag.measure` honours `run_abort` and
            # comes back with no number, and the branch above then reads
            # that as "no real signal" and goes on UNWIDENED — which is
            # how a late camera could earn a false verdict that then sits
            # in the session cache all night. A stop is not a lag
            # measurement: the test did not happen, so it is UNPROVEN and
            # nothing is cached.
            stopped = run_stop.stopped()
            if stopped and not stream_lag_refused:
                out.verdict = mapping_refusals.LEVER_UNPROVEN
                out.reason = stopped
                stopped_mid_test = True
            if not stream_lag_refused and not stopped:
                for label, exposure in (("dim", dim), ("bright", bright),
                                        ("repeat", bright)):
                    out.readings.append(await _one_regime(
                        label, exposure, scratch, program, emitter, live,
                        quiet, out, dark_settle=dark_settle,
                        lit_settle=lit_settle))
                    # A STOP ENDS THE TEST BETWEEN REGIMES TOO, so a stop
                    # arriving inside the dim regime does not spend the
                    # bright one and the repeat on his room as well.
                    stopped = run_stop.stopped()
                    if stopped:
                        out.verdict = mapping_refusals.LEVER_UNPROVEN
                        out.reason = stopped
                        stopped_mid_test = True
                        break
                    if not out.readings[-1].ok and label != "repeat":
                        break
        if as_is.note:
            out.notes.append(as_is.note)
    finally:
        # PUT THE CAMERA BACK. A self-test that left its own bright regime
        # running would silently retune the very run it just cleared.
        try:
            await sess.apply_camera(before)
        except Exception:                              # noqa: BLE001
            logger.warning("lever self-test: could not put the camera back",
                           exc_info=True)
        try:
            await quiet.close_hold()
        except Exception:                              # noqa: BLE001
            logger.warning("lever self-test: releasing the hold failed; the "
                           "hold sweep owns it from here", exc_info=True)
        restore = await room_mapping.deactivate_after_capture(activation, quiet)
        if restore.left_on:
            out.problems.append(
                f"left rendering after the self-test: "
                f"{', '.join(restore.left_on)}")
        if restore.not_restored:
            out.problems.append(
                mapping_refusals.carrier_not_restored(restore.not_restored))

    out.seconds = deps.clock() - started
    if stopped_mid_test:
        # THE TEST DID NOT HAPPEN. `out.verdict`/`out.reason` already carry
        # UNPROVEN and the stop's own sentence; judging the partial
        # readings a stopped test collected would turn "we stopped" into a
        # claim about his camera, and `ensure` would then cache it.
        return out
    if stream_lag_refused:
        # THE STREAM ITSELF REFUSED — no regime was commanded, because
        # commanding one at this lag would only have re-measured tonight's
        # `no_response` shape: the settles this test can widen a run TO are
        # what `judge()` needs, and a lag past the bound is longer than the
        # protocol can absorb at all. `out.verdict`/`out.reason` are already
        # set (the stream-lag branch above).
        return out
    # A CAMERA THAT WOULD NOT TAKE THE TEST'S OWN COMMANDS proves nothing
    # either way, so it is UNPROVABLE and never a refusal: the run may not
    # have asked for that lever at all, and if it did, its own
    # `camera_refusal` gate stops it by name with a better sentence than
    # this test could write.
    refused_lever = next((r for r in out.readings
                          if not r.ok and r.reason
                          and "did not take" in r.reason), None)
    if refused_lever is not None:
        out.verdict = mapping_refusals.LEVER_UNPROVABLE
        out.reason = (
            f"the lever self-test could not run: this camera would not take "
            f"the integration time it needs to command "
            f"({refused_lever.exposure_time} x100 us). {refused_lever.reason}")
        return out
    verdict, response, repeat, notes = judge(out.readings, out.signal_floor)
    out.verdict, out.response_ratio, out.repeat_ratio = verdict, response, repeat
    out.notes.extend(notes)
    if out.refuses:
        out.reason = mapping_refusals.lever_not_connected(out.as_dict())
    elif verdict == mapping_refusals.LEVER_UNPROVEN and not out.reason:
        out.reason = next((r.reason for r in out.readings if not r.ok),
                          "no regime produced a reading")
    elif out.proven:
        out.reason = (
            f"{out.emitter_label}: commanded {dim} then {bright} (x100 us) "
            f"and the measured light followed — "
            + (f"{response:g}x for a commanded {COMMANDED_FACTOR:g}x"
               if response is not None else "from nothing to a real reading")
            + (f", and a repeat of the same command landed within "
               f"{repeat:g}x" if repeat is not None else "")
            + ". This camera's exposure control reaches its sensor."
            + (f" (stream lag {out.stream_lag_s:g}s)"
               if out.stream_lag_s else ""))
    return out


async def _one_regime(label: str, exposure: int, scratch: RoomMap, program,
                      emitter, live: list, deps: "room_mapping.RunDeps",
                      out: Verdict, *,
                      dark_settle: float = room_mapping.DARK_SETTLE_S,
                      lit_settle: float = room_mapping.LIT_SETTLE_S
                      ) -> Reading:
    """Command this integration time, GATE ON THE READ-BACK, then take the
    map's own single-emitter measurement in it.

    `dark_settle`/`lit_settle` default to the map's own constants — every
    caller before the stream-lag measurement existed passes nothing and
    gets byte-identical behaviour. `run_selftest` widens both by the
    session's own measured `stream_lag_s` (`capture_settings.
    widen_settle`) before calling this, so a slow stream's "dark" reference
    is not taken while the frames still show the previous lit lamp."""
    sess = deps.session
    reading = Reading(label=label, exposure_time=exposure)
    # PIN THE FRAME-RATE CONTROL OFF FOR EVERY REGIME THIS TEST COMMANDS.
    # Bounding the integration time and leaving the camera free to
    # renegotiate its own frame rate underneath the measurement would have
    # bounded nothing — and it is the leaving-it-on half that measured DRIFT
    # on his kiosk Brio. Through `short_exposure.cap`, the ONE function, so
    # the pin's own "only a control this camera reported having" rule is not
    # written twice; the exposure is already inside the ceiling here, so the
    # clamp is a no-op and only the pin does anything. The client owns the
    # control and hands his own value back when the run un-pins
    # (`run_selftest`'s `finally` re-applies the request it saved, which
    # names it null).
    req, _ceiling, _note = short_exposure.cap(
        capture_settings.CameraRequest(
            frame_size=capture_settings.MAP_PROFILE, exposure_time=exposure),
        sess.camera_lock_view())
    await sess.apply_camera(req)
    await sess.await_frame_size(req.frame_size, room_mapping.FRAME_SWITCH_WAIT_S)
    # WAIT FOR THE CAMERA TO ANSWER THIS request, not the previous one —
    # `capture_settings.CameraNegotiation.await_camera` carries why.
    await sess.await_camera(room_mapping.FRAME_SWITCH_WAIT_S)
    reading.lock = sess.camera_lock_view()
    problem = sess.camera_refusal()
    if problem:
        reading.reason = problem
        return reading
    # AND THEN WAIT FOR THE SENSOR, not just the driver. `await_camera`
    # returns when the DRIVER has answered; the frames a sensor was still
    # integrating when the control landed are exposed under the OLD regime,
    # and averaging them is how two identical commands came back
    # ten-thousand-fold apart on 2026-09-02. See
    # `capture_settings.regime_settle_s` for the arithmetic — it is paid
    # once per commanded regime, so an ordinary map, whose exposure never
    # moves mid-run, pays nothing.
    fps = sess.observed_fps() or capture_settings.declared_fps(sess)
    reading.regime_settle_s = capture_settings.regime_settle_s(exposure, fps)
    await deps.sleep(reading.regime_settle_s)
    dark_c, lit_c, too_long, note = room_mapping.capture_windows(
        room_mapping.DARK_CAPTURE_S, room_mapping.LIT_CAPTURE_S, exposure,
        fps)
    if too_long:
        reading.reason = too_long
        return reading
    if note:
        out.notes.append(f"{label}: {note}")
    outcome = await room_mapping._map_one(                     # noqa: SLF001
        scratch, program, emitter,
        [v for v in emitter.virtual_ids if v in set(live)], deps,
        dark_settle, lit_settle, dark_c, lit_c,
        room_mapping.RUN_CEILING_FLOOR_S)
    reading.dark_frames, reading.lit_frames = outcome.dark_frames, outcome.lit_frames
    reading.saturated_fraction = outcome.saturated_fraction
    reading.weight = float(outcome.weight or 0.0)
    # AN UNSEEN EMITTER IS A REAL READING HERE, exactly as it is in the
    # exposure comparison: "this regime measured nothing" is the finding,
    # not a failed measurement — it is the whole of tonight's red case.
    reading.ok = outcome.mapped or outcome.unseen
    if not reading.ok:
        reading.reason = outcome.reason
    return reading


async def _measure_stream_lag(program, emitter, live: list,
                              deps: "room_mapping.RunDeps"
                              ) -> tuple[Optional[float], bool, bool]:
    """WITH THE ROOM ALREADY DARK — this call's own "dark" step is what
    makes it so, the same first-open-of-the-hold moment every capture run
    has always had — step the ONE driven emitter's lamp black->lit ONCE and
    measure how long the delivered stream takes to show it.

    THE ACTUAL FIX for the 2026-09-23 kiosk `no_response` refusal
    (`data/kiosk-exposure-lever-no-response/report.md`): a settle tuned for
    a fast stream reads as noise on a slow one, and no read-back — the
    lock's own exposure/gain/white-balance confirmation — can ever tell the
    two apart, because the lag lives entirely upstream of every control this
    test can read. This is the one thing that CAN: it watches the delivered
    stream itself, the same instrument `capture_settings.stream_lag_crossing`
    is written to judge (that function is the pure half; this is only the
    live measurement feeding it).

    Runs BEFORE any regime is commanded — at whatever exposure the session
    already holds — because the lag this measures is a property of the
    STREAM (its frame size, its own frame-rate mode), not of a particular
    integration time; the field report's own daylight runs found the same
    1.4-2.2 s lag across exposure, gain, brightness and contrast writes
    alike.

    THE LOOP ITSELF IS `stream_lag.measure`, shared with the commissioning
    read, which needs the same measurement at its own much larger frame
    size (House's HOUS-372-8 review). This function is the LEVER's half of
    it: which emitter to light, and this run's own settles and ceiling.
    That module carries why the measurement reads `session.grids` directly
    rather than calling `gather()`. Returns `(lag_s, supported,
    had_signal)`:

      * `supported=False` means this session exposes no such ring (every
        real production session does; only a test double built before this
        existed would not) and NOTHING was measured or asked of the
        camera — the caller must not refuse on that, the same "did not
        say" distinction `capture_source.serves_fresh_frames` already
        draws.
      * `supported=True, lag_s=None, had_signal=True` is a REAL
        measurement of a real transition that never finished crossing
        inside the window — the caller refuses on it.
      * `supported=True, lag_s=None, had_signal=False` means the lamp
        NEVER showed any light above its own dark baseline in this
        session's own exposure state, at all — which is indistinguishable
        from a dead lever, not evidence the STREAM is slow. Refusing here
        would misattribute a no-signal camera to a transport problem, so
        the caller does not: it proceeds unwidened and lets the ordinary
        three-regime judgement name what this actually is (most likely
        `no_signal`)."""
    # ASKED BEFORE THE PROGRAM IS TOUCHED, exactly as it was before this
    # loop moved into `stream_lag`: a session that cannot answer leaves the
    # program's own selection alone, so a double built before this
    # measurement existed is byte-identical to one that never had it.
    if getattr(deps.session, "grids", None) is None:
        return None, False, False
    lit_vids = [v for v in emitter.virtual_ids if v in set(live)]
    ranges = [r for r in emitter.ranges if r.virtual_id in set(lit_vids)]
    program.select(lit_vids, ranges)
    lag, supported, had_signal, _held = await stream_lag.measure(
        program, deps, dark_step="dark", lit_step="lit",
        dark_settle_s=room_mapping.DARK_SETTLE_S,
        heartbeat_timeout_s=room_mapping.HOLD_HEARTBEAT_S,
        max_duration_s=room_mapping.RUN_CEILING_FLOOR_S)
    # A REFUSED HOLD STAYS WHAT IT ALWAYS WAS HERE — "no number, no signal",
    # which this test proceeds unwidened on. It is the room's own refusal
    # and the three regimes below meet it again a moment later with their
    # own sentence; the commissioning read, whose next act is a reading that
    # gets stored, is the caller that distinguishes it.
    return lag, supported, had_signal


# ── the preflight ──────────────────────────────────────────────────────────

async def ensure(room: RoomMap, deps: "room_mapping.RunDeps", *,
                 requested_exposure: Optional[int] = None,
                 scope: Optional[Scope] = None) -> Verdict:
    """Run the self-test unless this session already earned the same verdict
    under the same fingerprint, and remember it on the session.

    THE CACHE IS THE SESSION OBJECT, which is what makes "at establishment,
    and after every reconnect" structural: `mapping_session.open_session`
    builds a new session per WebSocket, so a reconnect starts with nothing
    cached, and the fingerprint carries the pose id so a camera reopen
    inside one connection cannot inherit a verdict either.

    A verdict that REFUSES is cached like any other — re-driving the room
    three more times per queue item to re-learn the same fact would cost
    dark minutes and change nothing.

    THE CACHE KEY DELIBERATELY DOES NOT CARRY THE SCOPE. What this test
    proves is a fact about the CAMERA, not about the emitter it happened to
    light, so a queue of differently-scoped items pays for it once — which
    is the whole of "it is free after the first one". The scope decides
    which of his fixtures a self-test that actually RUNS may drive; it is
    not a second thing the verdict is about."""
    sess = deps.session
    # A STOPPED RUN ASKS FOR NOTHING (HOUS-372-12) — not even the cache.
    # Returning a held verdict here would let the item it gates go on to
    # its reading, and running the test would light his room after the
    # room was given back. UNPROVEN, so nothing is written to the cache
    # either (House's watch-item 2).
    stopped = run_stop.stopped()
    if stopped:
        verdict = Verdict(session_id=getattr(sess, "id", ""),
                          pose_id=getattr(sess, "pose_id", ""),
                          commanded_factor=COMMANDED_FACTOR)
        verdict.verdict, verdict.reason = mapping_refusals.LEVER_UNPROVEN, stopped
        return verdict
    want = fingerprint(sess, requested_exposure)
    held = getattr(sess, "lever_verdict", None)
    if isinstance(held, Verdict) and held.fingerprint == want and held.fingerprint:
        return held
    verdict = await run_selftest(room, deps, scope=scope,
                                 requested_exposure=requested_exposure)
    # An UNPROVEN verdict is never cached: it says nothing about the camera,
    # and the reason it could not run (ownership, no emitters, a lost
    # session) is exactly the kind of thing that clears on its own.
    if verdict.verdict != mapping_refusals.LEVER_UNPROVEN:
        try:
            sess.lever_verdict = verdict
        except Exception:                              # noqa: BLE001
            logger.debug("lever self-test: this session will not hold a "
                         "verdict", exc_info=True)
        # AND INTO THE CAMERA HOST'S OWN RECORD, so what this camera last
        # proved about its own lever outlives the connection that proved it
        # — the morning read of an overnight refusal is otherwise a session
        # object that no longer exists. Reporting only; it gates nothing,
        # and it never raises past here.
        try:
            from spectra.services import capture_health
            capture_health.note_session(sess, event="lever")
        except Exception:                              # noqa: BLE001
            logger.debug("lever self-test: the camera-host record refused "
                         "this verdict", exc_info=True)
    return verdict
